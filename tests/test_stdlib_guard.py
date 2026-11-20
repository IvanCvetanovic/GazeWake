"""GazeWake uses the Python standard library only: every program file (gazewake/**/*.py and run_gazewake.py) imports nothing but the standard library
and gazewake itself, so a PC with a plain Python install runs it and nothing has to be installed. The check reads the source with `ast` (nothing is
imported or run), so it also sees an import that sits inside a function, inside try/except ImportError, or in importlib.import_module("name") (also
imported under another name, assigned to a variable, or with name="..."), __import__("name") and importlib.util.find_spec("name").
What it cannot judge is a module name that is computed (features.py imports the program's own list of modules that way) and code that is built or run at
run time: exec, eval, runpy and importlib's loaders are refused outright (DYNAMIC_CODE_FILES lists the files that may use them: none).

The one exception is a LAZY ADAPTER: a file named in LAZY_ADAPTERS may import the listed outside packages, and only inside a function, so that merely
starting GazeWake never needs them. The one that exists is gazewake/live_adapters.py (Phase 7, the optional Live feature: thin shims over packages that its owner installs). The list is part of the review of a change: an entry says "this file may use that package".
The guard also has to be proven to bite: a copy of the tree with a planted outside import must fail it (the real folder is never changed).
Run:  python -I -B -X utf8 tests/test_stdlib_guard.py"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

# repository-relative path (with /) -> the outside packages (top-level names) that file may import, inside functions only.
# live_adapters.py: the four optional sensor kinds of the Live feature (lsl, pupil_realtime, serial, ble). Each package is imported only inside open() of its
# source, through importlib.import_module with a literal name, and only when the owner has started a source of that kind (never installed by GazeWake).
LAZY_ADAPTERS: dict[str, frozenset[str]] = {"gazewake/live_adapters.py": frozenset({"pylsl", "pupil_labs", "serial", "bleak"})}

# Files that may build or run code the guard cannot read (exec, eval, runpy, importlib's loaders). Empty: none does.
DYNAMIC_CODE_FILES: frozenset[str] = frozenset()

TREE = Path(os.environ.get("GAZEWAKE_GUARD_TREE") or ROOT)               # only the child process of the test below may set it, to point the real check at a planted copy
STDLIB = frozenset(sys.stdlib_module_names)                             # Python 3.10 and newer; the program needs 3.11
OWN_PACKAGE = "gazewake"


class Hit(NamedTuple):
    path: str
    line: int
    module: str
    why: str

    def __str__(self):
        return f"{self.path}:{self.line}: {self.why}: '{self.module}'"


IMPORTERS = frozenset({"import_module", "__import__", "find_spec"})       # called with the name of a module (first argument, or name=)
UNREADABLE = frozenset({"exec", "eval", "module_from_spec", "exec_module", "load_module", "spec_from_file_location", "spec_from_loader", "run_module", "run_path",
                        "SourceFileLoader", "SourcelessFileLoader", "ExtensionFileLoader"})        # build or run code that is not in the file
WATCHED = IMPORTERS | UNREADABLE


class _Imports(ast.NodeVisitor):
    """Collects (line, imported module name, level of a relative import, inside a function?) of one file, and the lines that run code the guard cannot read."""

    def __init__(self):
        self.found: list[tuple[int, str, int, bool]] = []
        self.dynamic: list[tuple[int, str]] = []
        self.alias: dict[str, str] = {}                                 # a name that stands for one of the WATCHED functions: `from importlib import import_module as im`, `x = importlib.import_module`
        self.depth = 0

    def _function(self, node):
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def visit_Import(self, node):
        for alias in node.names:
            self.found.append((node.lineno, alias.name, 0, self.depth > 0))

    def visit_ImportFrom(self, node):
        self.found.append((node.lineno, node.module or "", node.level, self.depth > 0))
        for alias in node.names:
            if alias.asname and alias.name in WATCHED:
                self.alias[alias.asname] = alias.name

    def visit_Assign(self, node):                                        # x = importlib.import_module
        called = node.value.attr if isinstance(node.value, ast.Attribute) else getattr(node.value, "id", "")
        called = self.alias.get(called, called)
        if called in WATCHED:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.alias[target.id] = called
        self.generic_visit(node)

    def visit_Call(self, node):                                          # importlib.import_module("x"), __import__("x"), find_spec("x"): only a written-out name can be judged
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if isinstance(func, ast.Name):
            name = self.alias.get(name, name)
        if name in IMPORTERS:
            arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), None)
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self.found.append((node.lineno, arg.value, 0, self.depth > 0))
        elif name in UNREADABLE and (isinstance(func, ast.Name) or name not in ("exec", "eval")):          # `x.eval(...)` is some other object's method
            self.dynamic.append((node.lineno, name))
        self.generic_visit(node)


def program_files(root: Path) -> list[Path]:
    files = sorted(p for p in (root / OWN_PACKAGE).rglob("*.py") if "__pycache__" not in p.parts)
    return files + ([root / "run_gazewake.py"] if (root / "run_gazewake.py").is_file() else [])


def scan(root: Path, allow=None, dynamic_ok=None) -> list[Hit]:
    """Every import in the program files below `root` that is not the standard library, not gazewake itself and not an allowed lazy one; and every use of
    exec, eval, runpy or importlib's loaders outside DYNAMIC_CODE_FILES."""
    allow = LAZY_ADAPTERS if allow is None else allow
    dynamic_ok = DYNAMIC_CODE_FILES if dynamic_ok is None else dynamic_ok
    hits: list[Hit] = []
    for path in program_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_bytes(), filename=rel)
        except (SyntaxError, ValueError) as e:                           # a file that cannot be read cannot be vouched for
            hits.append(Hit(rel, getattr(e, "lineno", None) or 0, "", f"cannot be read as Python ({type(e).__name__})"))
            continue
        finder = _Imports()
        finder.visit(tree)
        outside_levels = len(Path(rel).parts) - 1                         # how many dots a relative import may have and still stay inside the package
        if rel not in dynamic_ok:
            hits.extend(Hit(rel, line, name, "builds or runs code that this check cannot read") for line, name in finder.dynamic)
        for line, module, level, lazy in finder.found:
            top = module.split(".")[0]
            if level:
                if level > outside_levels:
                    hits.append(Hit(rel, line, "." * level + module, "a relative import that leaves the program"))
                continue
            if top in STDLIB or top == OWN_PACKAGE:
                continue
            if top in allow.get(rel, ()):
                if not lazy:
                    hits.append(Hit(rel, line, module, "an allowed adapter package, but imported when the file loads (it must be inside a function)"))
                continue
            hits.append(Hit(rel, line, module, "not the standard library"))
    return hits


def write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


class RealTree(unittest.TestCase):
    def test_every_program_file_imports_only_the_standard_library_and_gazewake(self):
        files = program_files(TREE)
        self.assertGreater(len(files), 10, "the guard found hardly any program file: wrong folder?")
        self.assertEqual([str(h) for h in scan(TREE)], [], "install nothing: use the standard library, or list a lazy adapter in LAZY_ADAPTERS with the reason")

    def test_the_guard_looks_at_this_very_tree(self):
        """A GAZEWAKE_GUARD_TREE left in the developer's environment would point the real check at another folder (a clean copy, an old one) and a third-party
        import in this tree would go unseen. Only the child process started by GuardBites below may set it; a stale value is loud here."""
        self.assertEqual(TREE.resolve(), ROOT.resolve(), "GAZEWAKE_GUARD_TREE is set: remove it (it exists only for the child process of the planted-copy test)")

    def test_the_list_of_files_that_may_run_unreadable_code_names_files_that_exist(self):
        for rel in DYNAMIC_CODE_FILES:
            self.assertTrue((TREE / rel).is_file(), rel)

    def test_the_list_of_lazy_adapters_names_files_that_exist_and_packages_that_are_not_standard(self):
        for rel, packages in LAZY_ADAPTERS.items():
            self.assertTrue((TREE / rel).is_file(), rel)
            self.assertTrue(rel.startswith(OWN_PACKAGE + "/") and packages, rel)
            self.assertFalse(set(packages) & STDLIB, "an entry for a standard module is pointless: " + rel)


class GuardBites(unittest.TestCase):
    """The guard on small made-up files and on a COPY of the real tree: it must fail where it should and stay quiet where it should."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_guard_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cases = 0

    def hits(self, source: str, allow=None, rel="gazewake/sample.py", dynamic_ok=frozenset()):
        """What the guard says about one made-up file (each call gets a tree of its own)."""
        self.cases += 1
        tree = self.root / f"case{self.cases}"
        write(tree, rel, source)
        return scan(tree, allow or {}, dynamic_ok)

    def test_the_standard_library_gazewake_itself_and_relative_imports_pass(self):
        source = ("from __future__ import annotations\nimport os.path\nimport xml.etree.ElementTree as ET\nfrom tkinter import filedialog\nimport tomllib\n"
                  "import gazewake.routes\nfrom gazewake import features\nfrom . import timeutil\nfrom .routes import route\nimport importlib\n"
                  "def f(name):\n    import sqlite3\n    return importlib.import_module(name), importlib.import_module('gazewake.api_x'), __import__('json')\n"
                  "import importlib.util\nfrom importlib.util import find_spec as fs\nok = importlib.util.find_spec('json'), fs(name='gazewake.routes'), fs('sqlite3')\n"
                  "import re, ast\npattern = re.compile('x')\nvalue = ast.literal_eval('1')\ncursor.execute('x')\nobj.eval('x')\n")
        self.assertEqual(self.hits(source), [])

    def test_an_outside_package_is_found_at_the_top_inside_a_function_in_try_except_and_in_every_form(self):
        cases = {"import numpy as np": "numpy", "from PIL import Image": "PIL", "import requests.adapters": "requests", "def f():\n    import yaml": "yaml",
                 "try:\n    import serial\nexcept ImportError:\n    serial = None": "serial", "class C:\n    def m(self):\n        from scipy import stats": "scipy",
                 "import importlib\nm = importlib.import_module('cv2')": "cv2", "x = __import__('pandas')": "pandas", "import gazewake_extra": "gazewake_extra",
                 "if True:\n    import os, flask": "flask", "async def g():\n    import aiohttp": "aiohttp",
                 # the other ways of writing the same thing
                 "from importlib import import_module as im\nim('numpy')": "numpy", "from importlib import import_module as im\nim(name='numpy')": "numpy",
                 "import importlib\nimportlib.import_module(name='numpy')": "numpy", "import importlib\nload = importlib.import_module\nload('cv2')": "cv2",
                 "import importlib\nfirst = importlib.import_module\nsecond = first\nsecond('cv2')": "cv2", "__import__(name='pandas')": "pandas",
                 "import importlib.util\nif importlib.util.find_spec('numpy') is None:\n    pass": "numpy", "import importlib.util as iu\niu.find_spec('serial')": "serial",
                 "from importlib.util import find_spec as fs\nfs(name='yaml')": "yaml", "from importlib.util import find_spec\nfind_spec('bleak')": "bleak"}
        for source, package in cases.items():
            with self.subTest(package):
                found = self.hits(source + "\n")
                self.assertEqual([h.module.split(".")[0] for h in found], [package], found)
                self.assertEqual(found[0].path, "gazewake/sample.py")

    def test_code_that_is_built_or_run_at_run_time_cannot_be_read_by_the_guard_and_is_refused(self):
        cases = {"exec('import numpy')": "exec", "eval('1')": "eval", "import runpy\nrunpy.run_module('numpy')": "run_module", "import runpy\nrunpy.run_path('x.py')": "run_path",
                 "import importlib.util\nspec = importlib.util.spec_from_file_location('x', 'x.py')": "spec_from_file_location",
                 "import importlib.util\nm = importlib.util.module_from_spec(spec)": "module_from_spec", "spec.loader.exec_module(m)": "exec_module",
                 "import importlib.machinery\nimportlib.machinery.SourceFileLoader('x', 'x.py').load_module()": "SourceFileLoader",
                 "from runpy import run_module as go\ngo('numpy')": "run_module", "run = exec\nrun('import numpy')": "exec"}
        for source, name in cases.items():
            with self.subTest(source):
                found = self.hits(source + "\n")
                self.assertIn(name, [h.module for h in found], found)
                self.assertTrue(all("cannot read" in h.why for h in found if h.module == name), found)
        self.assertEqual(self.hits("exec('x')\n", dynamic_ok=frozenset({"gazewake/sample.py"})), [], "a file on the list may")
        self.assertEqual(len(self.hits("exec('x')\n", dynamic_ok=frozenset({"gazewake/other.py"}))), 1)

    def test_a_relative_import_that_leaves_the_program_and_a_file_that_is_no_python_are_found(self):
        self.assertEqual([h.module for h in self.hits("from .. import tools\n")], [".."])
        self.assertEqual([h.module for h in self.hits("from . import x\n", rel="run_gazewake.py")], ["."])           # a file outside the package has no package
        found = self.hits("def broken(:\n")
        self.assertEqual(len(found), 1)
        self.assertIn("cannot be read as Python", found[0].why)

    def test_a_lazy_adapter_may_use_its_package_inside_a_function_and_nowhere_else(self):
        rel = "gazewake/adapter_x.py"
        allow = {rel: frozenset({"serial"})}
        self.assertEqual(self.hits("def open_port():\n    import serial\n    return serial\n", allow, rel), [])
        self.assertEqual(len(self.hits("import serial\n", allow, rel)), 1)                                       # at the top: needed when the file loads
        self.assertEqual(len(self.hits("def f():\n    import serial\n    import usb\n", allow, rel)), 1)          # another package
        self.assertEqual(len(self.hits("def f():\n    import serial\n", allow, "gazewake/other.py")), 1)         # the same package in another file

    def test_a_copy_of_the_real_tree_is_clean_and_fails_with_a_planted_outside_import(self):
        copy = self.root / "copy"
        shutil.copytree(ROOT / OWN_PACKAGE, copy / OWN_PACKAGE, ignore=shutil.ignore_patterns("web", "__pycache__", "*.pyc"))
        shutil.copy2(ROOT / "run_gazewake.py", copy / "run_gazewake.py")
        self.assertEqual([str(h) for h in scan(copy)], [])
        planted = {"gazewake/planted_top.py": "import numpy\n", "gazewake/planted_lazy.py": "def f():\n    import requests\n    return requests\n",
                   "gazewake/planted_try.py": "try:\n    import yaml\nexcept ImportError:\n    yaml = None\n",
                   "gazewake/planted_alias.py": "from importlib import import_module as im\n\n\ndef f():\n    return im(name='scipy')\n",
                   "gazewake/planted_spec.py": "import importlib.util\nAVAILABLE = importlib.util.find_spec('serial') is not None\n",
                   "gazewake/planted_exec.py": "exec('import pandas')\n"}
        for rel, source in planted.items():
            write(copy, rel, source)
        found = scan(copy)
        self.assertEqual(sorted((h.path, h.module) for h in found),
                         [("gazewake/planted_alias.py", "scipy"), ("gazewake/planted_exec.py", "exec"), ("gazewake/planted_lazy.py", "requests"),
                          ("gazewake/planted_spec.py", "serial"), ("gazewake/planted_top.py", "numpy"), ("gazewake/planted_try.py", "yaml")])
        self.assertEqual(sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / OWN_PACKAGE).rglob("planted_*")), [], "the real tree was touched")

    def test_the_real_check_itself_fails_when_it_is_pointed_at_the_planted_copy(self):
        copy = self.root / "copy"
        shutil.copytree(ROOT / OWN_PACKAGE, copy / OWN_PACKAGE, ignore=shutil.ignore_patterns("web", "__pycache__", "*.pyc"))
        shutil.copy2(ROOT / "run_gazewake.py", copy / "run_gazewake.py")
        write(copy, "gazewake/planted_lazy.py", "def f():\n    import numpy\n")

        def run(tree: Path):
            return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "RealTree.test_every_program_file_imports_only_the_standard_library_and_gazewake"],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120,
                                  env={**os.environ, "GAZEWAKE_GUARD_TREE": str(tree)})
        clean = run(ROOT)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        planted = run(copy)
        self.assertNotEqual(planted.returncode, 0)
        self.assertIn("planted_lazy.py:2", planted.stderr + planted.stdout)
        self.assertIn("numpy", planted.stderr + planted.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
