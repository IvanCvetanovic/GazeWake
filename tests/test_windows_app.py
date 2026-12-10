"""Tests of the Windows installer tooling: tools/make_windows_app.py, tools/windows_app/gazewake.iss, tools/windows_app/selfcheck.py, tools/verify_windows_app.py (pure parts),
and the documents that describe the app. Offline: nothing is downloaded, no Inno Setup, no Edge and no installer is needed or run; every file here is made up and lives in a
throw-away folder (the real tree is only read). Tests that need a Windows tool (Windows PowerShell, git, or an Inno Setup that is already installed) skip themselves when it is absent.

What is pinned:
  * the pins (HTTPS addresses, sizes, SHA-256) and the versions that must agree with each other, the licence entry of every bundled component and its row in THIRD_PARTY.md;
  * the installer script: per user, no [Code], no GUID, fixed folder, the one mutex, the one application id, the exact launch arguments, the two folders it may delete;
  * the file selection (the files of the release zip minus the three that describe the zip route, plus docs/WINDOWS_APP.md), the refusals (owner files, recordings, sound, face files,
    identifiers, a binary without a licence entry or without a valid signature, a folder that does not match the pinned archives), and that a refusal writes nothing;
  * the signature check against canned PowerShell answers (and, where Windows PowerShell exists, against two real files), who may have signed which file (the msi: the Python Software
    Foundation only), and that Inno Setup is only run after its signature was checked;
  * that the pinned downloads are used through copies that were checked after they were copied, that PowerShell, msiexec and taskkill come from the Windows folder and never from the
    current folder, and that the verifier never stops itself and never removes a scratch folder that held something;
  * that no binary is tracked by git, that the ignore rules hold the new binary types, and that nothing of the build tooling is imported by the program.
Run:  python -I -B -X utf8 tests/test_windows_app.py"""
from __future__ import annotations

import ast
import contextlib
import dataclasses
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mwa = load(TOOLS / "make_windows_app.py", "gw_test_make_windows_app")
verify = load(TOOLS / "verify_windows_app.py", "gw_test_verify_windows_app")
release = mwa.release_module()
checker = release.load_checker()
logo_tool = load(TOOLS / "make_logo_images.py", "gw_test_logo_tool")

ISS = ROOT / "tools" / "windows_app" / "gazewake.iss"
PSF = "CN=Python Software Foundation, O=Python Software Foundation, L=Beaverton, S=Oregon, C=US"
MS = "CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"
INNO_SIGNER = "CN=Pyrsys B.V., O=Pyrsys B.V., S=Noord-Holland, C=NL"
UUID_TEXT = "12345678-" + "1234-1234-1234-" + "123456789abc"                 # built from pieces so that this file does not trip the data check itself
USER_PATH = "C:" + "\\Users\\" + "somebody" + "\\Desktop"
REAL_EMBED_BINARIES = ("_asyncio.pyd _bz2.pyd _ctypes.pyd _decimal.pyd _elementtree.pyd _hashlib.pyd _lzma.pyd _multiprocessing.pyd _overlapped.pyd _queue.pyd _socket.pyd _sqlite3.pyd "
                       "_ssl.pyd _uuid.pyd _wmi.pyd _zoneinfo.pyd libcrypto-3.dll libffi-8.dll libssl-3.dll pyexpat.pyd python.cat python.exe python3.dll python313.dll python313.zip "
                       "pythonw.exe select.pyd sqlite3.dll unicodedata.pyd vcruntime140.dll vcruntime140_1.dll winsound.pyd").split()       # the files of python-3.13.17-embed-amd64.zip that are binaries


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


WINDOWS_PROGRAMS = ("System32/WindowsPowerShell/v1.0/powershell.exe", "System32/msiexec.exe", "System32/taskkill.exe")


def fake_windows(test: unittest.TestCase, programs=WINDOWS_PROGRAMS) -> Path:
    """A made-up Windows folder that holds the given (fake, never run) programs; removed after the test."""
    tmp = tempfile.TemporaryDirectory(prefix="gw_win_", ignore_cleanup_errors=True)
    test.addCleanup(tmp.cleanup)
    win = Path(tmp.name) / "Windows"
    win.mkdir()
    for rel in programs:
        write(win / rel, b"MZ a made-up program of the Windows folder")
    return win


# ---------------------------------------------------------------------------------------------------------------- a made-up program folder, a made-up cache, made-up tools
def make_program(root: Path, version: str = "9.8.7") -> Path:
    write(root / "gazewake" / "__init__.py", f'__version__ = "{version}"\n')
    write(root / "gazewake" / "web" / "index.html", '<html><body><script src="static/js/main.js"></script></body></html>\n')
    write(root / "gazewake" / "web" / "compare.html", '<html><body><script src="static/js/main.js"></script></body></html>\n')
    write(root / "gazewake" / "web" / "js" / "main.js", "// made up\n")
    write(root / "Start_GazeWake.bat", b"@echo off\r\n")
    write(root / "run_gazewake.py", "print('made up')\n")
    write(root / "LICENSE", "MIT made up\n")
    write(root / "README.md", "# Made up\n")
    for name in ("USER_GUIDE.md", "HAND_OVER.md", "DATA_POLICY.md", "WINDOWS_APP.md"):
        write(root / "docs" / name, f"# {name} made up\n")
    write(root / "assets" / "logo.svg", "<svg/>\n")
    png = b"\x89PNG\r\n\x1a\n" + b"made-up picture"
    write(root / "assets" / "build" / "favicon.ico", logo_tool.pack_ico({s: png for s in logo_tool.ICON_SIZES}))
    return root


MSI_FILES = {
    "DLLs/_tkinter.pyd": b"tkinter pyd", "DLLs/tcl86t.dll": b"tcl dll", "DLLs/tk86t.dll": b"tk dll", "DLLs/zlib1.dll": b"zlib dll",
    "Lib/tkinter/__init__.py": b"# tkinter\n", "Lib/tkinter/ttk.py": b"# ttk\n", "Lib/idlelib/idle.py": b"# idle\n", "Lib/turtledemo/demo.py": b"# demo\n",
    "libs/_tkinter.lib": b"lib", "tcl/tcl8.6/init.tcl": b"# init\n", "tcl/tcl8.6/tzdata/Europe/Vienna": b"tz", "tcl/tk8.6/tk.tcl": b"# tk\n",
    "tcl/tk8.6/demos/hello.tcl": b"# demo\n", "tcl/tk8.6/images/logo.gif": b"GIF89a", "tcl/nmake/helper.exe": b"unsigned build helper", "tcl/tclConfig.sh": b"# sh\n",
    "tcl/tcl86t.lib": b"lib", "tcl/dde1.4/tcldde14.dll": b"dde dll", "tcl/dde1.4/pkgIndex.tcl": b"# pkg\n", "tcl/reg1.3/tclreg13.dll": b"reg dll", "tcltk.msi": b"msi copy",
}
EMBED_FILES = {"python.exe": b"python exe", "pythonw.exe": b"pythonw exe", "python313.dll": b"python dll", "python3.dll": b"python3 dll", "python313.zip": b"stdlib zip",
               "python313._pth": b"python313.zip\r\n.\r\n#import site\r\n", "LICENSE.txt": b"PSF licence made up\r\n", "python.cat": b"cat", "vcruntime140.dll": b"vc", "vcruntime140_1.dll": b"vc1",
               "_socket.pyd": b"socket", "_ssl.pyd": b"ssl", "libcrypto-3.dll": b"crypto"}
LICENCE_TEXTS = {"cpython-license": b"incorporated software made up\n", "crt-license": b"crt made up\n", "tcl-license": b"Tcl licence made up\n", "tk-license": b"Tk licence made up\n"}
INNO_LICENSE = b"Inno licence made up\r\n"


def make_cache(cache: Path, embed: dict[str, bytes] | None = None) -> dict[str, "mwa.Pin"]:
    """Made-up pinned files in `cache` and the pins that describe them (the real pins' keys and file names)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in (embed or EMBED_FILES).items():
            zf.writestr(name, data)
    blobs = {"embed": buf.getvalue(), "tcltk": b"msi made up", **{k: v for k, v in LICENCE_TEXTS.items()}}
    pins = {}
    for key, real in mwa.PINS.items():
        blob = blobs[key]
        write(cache / real.file, blob)
        pins[key] = dataclasses.replace(real, size=len(blob), sha256=sha(blob), url="https://example.invalid/" + real.file)
    return pins


class FakeTools(mwa.Tools):
    """The outside world, made up: the msi unpack writes MSI_FILES, signatures are Valid unless named in `bad`, ISCC writes a made-up Setup.exe."""

    def __init__(self, iscc: Path | None = None, free: float | None = 8.0, bad: dict[str, str] | None = None, msi_files: dict[str, bytes] | None = None, version: str = "7.1.1",
                 subjects: dict[str, str] | None = None):
        super().__init__(lambda text: None, offline=True)
        self.iscc, self.free, self.bad, self.msi_files, self.version = iscc, free, bad or {}, MSI_FILES if msi_files is None else msi_files, version
        self.subjects = subjects or {}                    # file name -> the certificate subject that Windows "answers" for it (else the usual signer)
        self.commands: list[list[str]] = []
        self.signature_calls = 0
        self.events: list[str] = []                       # "signatures" / "version" in the order they happened
        self.signed: list[Path] = []                      # every path that was handed to the signature check
        self.scratches: list[Path] = []                   # the scratch folder that came with each signature check
        self.msi_seen: list[Path] = []                    # the msi file that was handed to the unpack
        self.after_copies = None                          # a function to run when the unpack starts (the copies of the pinned files exist by then)

    def extract_msi(self, msi, target):
        self.msi_seen.append(Path(msi))
        if self.after_copies:
            self.after_copies()
        target.mkdir(parents=True, exist_ok=True)
        for name, data in self.msi_files.items():
            write(target / name, data)
        write(target / "tcl" / "tk8.6" / "license.terms", LICENCE_TEXTS["tk-license"].replace(b"\n", b"\r\n"))

    def signatures(self, paths, scratch):
        self.signature_calls += 1
        self.events.append("signatures")
        self.scratches.append(Path(scratch))
        out = []
        for p in paths:
            self.signed.append(Path(p))
            name = Path(p).name
            status = self.bad.get(name, "Valid")
            subject = self.subjects.get(name) or (INNO_SIGNER if name.lower() == "iscc.exe" else (MS if name.startswith("vcruntime") else PSF))
            out.append(mwa.Signature(str(p), status, subject if status == "Valid" else ""))
        return out

    def free_gb(self):
        return self.free

    def find_iscc(self, explicit):
        return self.iscc

    def iscc_version(self, iscc):
        self.events.append("version")
        return self.version

    def run_iscc(self, cmd):
        self.commands.append(cmd)
        out_dir = next(Path(a.split("=", 2)[2]) for a in cmd if a.startswith("--define=OutDir="))
        version = next(a.split("=", 2)[2] for a in cmd if a.startswith("--define=Version="))
        write(out_dir / f"GazeWake-{version}-Setup.exe", b"MZ made-up installer")
        return 0, "Successful compile"


class World:
    """A made-up program folder, cache, output folder and Inno folder in one throw-away folder."""

    def __init__(self, test: unittest.TestCase, embed=None, **tool_options):
        tmp = tempfile.TemporaryDirectory(prefix="gw_winapp_", ignore_cleanup_errors=True)
        test.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = make_program(self.base / "program")
        self.cache = self.base / "cache"
        self.out = self.base / "out"
        self.pins = make_cache(self.cache, embed)
        inno = self.base / "inno"
        write(inno / "ISCC.exe", b"MZ iscc")
        write(inno / "license.txt", INNO_LICENSE)
        self.tools = FakeTools(iscc=inno / "ISCC.exe", **tool_options)

    def build(self, **kw):
        options = dict(tools=self.tools, pins=self.pins, log=lambda text: None, inno_license_sha256=sha(INNO_LICENSE))
        options.update(kw)
        return mwa.build(self.root, self.out, self.cache, **options)

    def snapshot(self) -> set[str]:
        return {p.relative_to(self.base).as_posix() for p in self.base.rglob("*") if p.is_file()}


# ---------------------------------------------------------------------------------------------------------------- the pins and the constants
class Pins(unittest.TestCase):
    def test_every_pin_is_https_from_a_known_host_with_a_size_and_a_sha256(self):
        hosts = {"www.python.org", "raw.githubusercontent.com", "github.com"}
        for pin in (*mwa.PINS.values(), mwa.INNO_PIN):
            self.assertTrue(pin.url.startswith("https://"), pin.key)
            self.assertIn(pin.url.split("/")[2], hosts, pin.key)
            self.assertRegex(pin.sha256, r"^[0-9a-f]{64}$", pin.key)
            self.assertGreater(pin.size, 0, pin.key)
            self.assertTrue(pin.url.endswith(pin.file) or pin.key.endswith("license"), pin.key)
        self.assertRegex(mwa.INNO_LICENSE_SHA256, r"^[0-9a-f]{64}$")

    def test_the_versions_agree_with_each_other(self):
        major, minor, _patch = mwa.PY_VERSION.split(".")
        self.assertEqual(mwa.PY_TAG, major + minor)
        self.assertIn(f"/python/{mwa.PY_VERSION}/", mwa.PINS["embed"].url)
        self.assertIn(f"python-{mwa.PY_VERSION}-embed-amd64.zip", mwa.PINS["embed"].file)
        self.assertIn(f"/python/{mwa.PY_VERSION}/amd64/tcltk.msi", mwa.PINS["tcltk"].url)
        self.assertEqual(mwa.PINS["tcltk"].signer_cn, "Python Software Foundation")
        for key in ("tcl-license", "tk-license"):
            self.assertIn("core-" + mwa.TCLTK_VERSION.replace(".", "-"), mwa.PINS[key].url)
        for key in ("cpython-license", "crt-license"):
            self.assertIn(f"/v{mwa.PY_VERSION}/", mwa.PINS[key].url)
        self.assertIn(f"is-{mwa.INNO_VERSION.replace('.', '_')}", mwa.INNO_PIN.url)
        self.assertIn(mwa.INNO_VERSION, mwa.INNO_PIN.file)
        self.assertEqual(sorted(mwa.PINS), ["cpython-license", "crt-license", "embed", "tcl-license", "tcltk", "tk-license"])

    def test_the_selfcheck_expects_the_same_tcl_tk_version(self):
        text = (ROOT / "tools" / "windows_app" / "selfcheck.py").read_text(encoding="utf-8")
        self.assertIn(f'EXPECTED_TK = "{mwa.TCLTK_VERSION}"', text)

    def test_the_pth_text_is_exactly_three_lines_and_no_import_site(self):
        self.assertEqual(mwa.PTH_TEXT, "python313.zip\r\n.\r\n..\\app\r\n")
        self.assertEqual(mwa.PTH_TEXT.splitlines(), [f"python{mwa.PY_TAG}.zip", ".", "..\\app"])
        self.assertNotIn("site", mwa.PTH_TEXT)
        self.assertEqual(mwa.PTH_NAME, "python313._pth")

    def test_the_uninstall_key_is_derived_from_the_application_id(self):
        self.assertEqual(mwa.UNINSTALL_KEY, "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + mwa.APP_ID + "_is1")
        self.assertNotRegex(mwa.APP_ID, r"[{}]")
        self.assertEqual(checker.PATTERNS[1][1].findall(mwa.APP_ID), [], "the application id is not a UUID")

    def test_the_app_names_of_builder_a_agree(self):
        """gazewake/desktop.py names the same window, class, application id, mutex, icon and switch (read from its source, not imported)."""
        path = ROOT / "gazewake" / "desktop.py"
        if not path.is_file():
            self.skipTest("gazewake/desktop.py does not exist")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant):
                found[node.targets[0].id] = node.value.value
        self.assertEqual(found.get("WINDOW_TITLE"), mwa.WINDOW_TITLE)
        self.assertEqual(found.get("WINDOW_CLASS"), mwa.WINDOW_CLASS)
        self.assertEqual(found.get("APP_ID"), mwa.AUMID)
        self.assertEqual(found.get("MUTEX_NAME"), mwa.MUTEX)
        self.assertEqual(found.get("ICON_NAME"), mwa.ICON_NAME)


# ---------------------------------------------------------------------------------------------------------------- the installer script
class InstallerScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = ISS.read_bytes()
        cls.text = cls.raw.decode("ascii")
        cls.lines = [ln for ln in cls.text.splitlines() if ln.strip() and not ln.lstrip().startswith(";")]
        cls.sections: dict[str, list[str]] = {}
        current = None
        for ln in cls.lines:
            m = re.match(r"^\[([A-Za-z]+)\]$", ln.strip())
            if m:
                current = m.group(1)
                cls.sections[current] = []
            elif current and not ln.lstrip().startswith("#"):
                cls.sections[current].append(ln)

    def setting(self, name):
        for ln in self.sections["Setup"]:
            if ln.startswith(name + "="):
                return ln.split("=", 1)[1]
        return None

    def test_the_script_is_ascii_text_with_no_code_section_and_no_guid(self):
        self.assertNotIn(b"\r\r", self.raw)
        self.assertNotIn("[Code]", self.text)
        self.assertEqual(checker.PATTERNS[1][1].findall(self.text), [], "a UUID in committed text is refused by the data check")
        self.assertEqual(sorted(self.sections), ["Files", "Icons", "InstallDelete", "Messages", "Run", "Setup", "Tasks", "UninstallDelete"])

    def test_it_installs_per_user_into_a_fixed_folder_without_administrator_rights(self):
        self.assertEqual(self.setting("PrivilegesRequired"), "lowest")
        self.assertNotIn("PrivilegesRequiredOverridesAllowed", self.text)
        self.assertEqual(self.setting("DefaultDirName"), "{autopf}\\GazeWake")
        self.assertEqual(self.setting("DisableDirPage"), "yes")
        self.assertEqual(self.setting("DisableProgramGroupPage"), "yes")
        self.assertEqual(self.setting("ArchitecturesAllowed"), "x64compatible")
        self.assertEqual(self.setting("MinVersion"), "10.0")
        self.assertEqual(self.setting("AppName"), "GazeWake")

    def test_the_names_agree_with_the_constants_of_the_build_tool(self):
        self.assertEqual(self.setting("AppId"), mwa.APP_ID)
        self.assertEqual(self.setting("AppMutex"), mwa.MUTEX)
        self.assertEqual(self.setting("OutputBaseFilename"), mwa.SETUP_NAME.format(version="{#Version}").removesuffix(".exe"))
        self.assertEqual(self.setting("SetupIconFile"), mwa.ICON_NAME)
        self.assertEqual(self.setting("UninstallDisplayIcon"), "{app}\\" + mwa.ICON_NAME)
        self.assertEqual(self.setting("SourceDir"), "{#StageDir}")
        self.assertEqual(self.setting("OutputDir"), "{#OutDir}")
        self.assertEqual(self.setting("AppVersion"), "{#Version}")
        self.assertEqual(self.setting("CloseApplications"), "yes")

    def test_every_shortcut_starts_pythonw_with_the_exact_arguments_and_the_application_id(self):
        icons = self.sections["Icons"]
        self.assertEqual(len(icons), 4)
        starters = [ln for ln in icons if "pythonw.exe" in ln]
        self.assertEqual(len(starters), 3)
        seen = []
        for ln in starters:
            self.assertIn('Filename: "{app}\\python\\pythonw.exe"', ln)
            self.assertIn(f'AppUserModelID: "{mwa.AUMID}"', ln)
            self.assertIn('WorkingDir: "{app}"', ln)
            self.assertIn('IconFilename: "{app}\\GazeWake.ico"', ln)
            seen.append(re.search(r'Parameters: "([^"]*)"', ln).group(1))
        self.assertEqual(sorted(seen), sorted([mwa.LAUNCH_ARGS, mwa.LAUNCH_ARGS, mwa.CHOOSE_ARGS]))
        self.assertEqual(mwa.LAUNCH_ARGS, "-B -X utf8 -m gazewake.desktop")
        self.assertTrue(any(ln.startswith('Name: "{autodesktop}\\GazeWake"') and "Tasks: desktopicon" in ln for ln in icons))
        self.assertTrue(any("{uninstallexe}" in ln for ln in icons))
        run = self.sections["Run"]
        self.assertEqual(len(run), 1)
        self.assertIn(f'Parameters: "{mwa.LAUNCH_ARGS}"', run[0])
        for needed in ("postinstall", "nowait", "skipifsilent"):
            self.assertIn(needed, run[0])

    def test_the_desktop_shortcut_is_a_task_that_is_ticked_by_default(self):
        tasks = self.sections["Tasks"]
        self.assertEqual(len(tasks), 1)
        self.assertIn('Name: "desktopicon"', tasks[0])
        self.assertNotIn("unchecked", tasks[0])

    def test_install_and_uninstall_delete_only_the_two_own_folders(self):
        for section in ("InstallDelete", "UninstallDelete"):
            names = []
            for ln in self.sections[section]:
                self.assertIn("Type: filesandordirs", ln)
                names.append(re.search(r'Name: "([^"]*)"', ln).group(1))
            self.assertEqual(sorted(names), sorted("{app}\\" + f for f in mwa.DELETE_FOLDERS), section)
        self.assertEqual(mwa.DELETE_FOLDERS, ("app", "python"))
        low = self.text.lower()
        for forbidden in ("{localappdata}", "{userappdata}", "{userdocs}", "{commonappdata}", "%localappdata%", "{app}\\*", "deletevalue", "deletekey", "[registry]"):
            self.assertNotIn(forbidden, low, forbidden)

    def test_the_files_come_from_the_four_stage_names_and_nothing_else(self):
        sources = [re.search(r'Source: "([^"]*)"', ln).group(1) for ln in self.sections["Files"]]
        self.assertEqual(sorted(sources), sorted(["python\\*", "app\\*", "licenses\\*", mwa.ICON_NAME]))
        for ln in self.sections["Files"]:
            self.assertIn("ignoreversion", ln)
            self.assertTrue(re.search(r'DestDir: "\{app\}(\\[a-z]+)?"', ln), ln)

    def test_the_sign_block_exists_only_when_a_command_is_defined(self):
        index = self.text.index("SignTool=gazewake")
        before = self.text[:index]
        self.assertGreater(before.rfind("#ifdef SignCommand"), before.rfind("#endif"))
        self.assertEqual(self.text.count("SignTool="), 1)
        self.assertIn("SignedUninstaller=yes", self.text)

    def test_the_uninstaller_says_that_the_notes_are_kept(self):
        message = [ln for ln in self.sections["Messages"] if ln.startswith("UninstalledAll=")]
        self.assertEqual(len(message), 1)
        self.assertIn("left in place", message[0])
        self.assertIn(mwa.HOME_FOLDER_NAME, message[0])

    def test_the_script_is_pure_enough_for_the_data_check(self):
        for name in ("tools/windows_app/gazewake.iss", "tools/windows_app/selfcheck.py", "tools/make_windows_app.py", "tools/verify_windows_app.py", "docs/WINDOWS_APP.md",
                     "tests/test_windows_app.py"):
            blob = (ROOT / name).read_bytes()
            for blocklist in ((), checker.load_blocklist()):
                self.assertEqual(checker.check_file(name, lambda b=blob: b, len(blob), blocklist), [], name)

    def test_the_real_script_compiles_when_inno_setup_is_installed(self):
        iscc = mwa.find_iscc()
        if iscc is None or os.name != "nt":
            self.skipTest("no Inno Setup 7 found (set the environment variable ISCC to try it)")
        with tempfile.TemporaryDirectory(prefix="gw_iss_t\u00e9st ", ignore_cleanup_errors=True) as tmp:
            stage, out = Path(tmp) / "stage", Path(tmp) / "out"
            for name, data in (("python/pythonw.exe", b"x"), ("app/gazewake/__init__.py", b"x"), ("licenses/a.txt", b"x"), (mwa.ICON_NAME, b"")):
                write(stage / name, data)
            shutil.copy2(ROOT / "assets" / "build" / "favicon.ico", stage / mwa.ICON_NAME) if (ROOT / "assets" / "build" / "favicon.ico").is_file() else self.skipTest("no icon was made")
            cmd = mwa.iscc_command(iscc, ISS, "9.9.9", stage, out)
            cmd.insert(1, "--no-compression")
            rc, text = mwa.run_capture(cmd, 300)
            self.assertEqual(rc, 0, text[-600:])
            self.assertTrue((out / "GazeWake-9.9.9-Setup.exe").is_file())


# ---------------------------------------------------------------------------------------------------------------- components, licences, THIRD_PARTY.md
class Licences(unittest.TestCase):
    def test_every_binary_of_the_embeddable_python_belongs_to_a_component(self):
        for name in REAL_EMBED_BINARIES:
            self.assertIsNotNone(mwa.component_of("python/" + name), name)
        self.assertEqual(mwa.unmapped_binaries("python/" + n for n in REAL_EMBED_BINARIES), [])
        for name in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "zlib1.dll", "tcl/dde1.4/tcldde14.dll", "tcl/reg1.3/tclreg13.dll"):
            self.assertIsNotNone(mwa.component_of("python/" + name), name)

    def test_an_unknown_binary_belongs_to_no_component_and_is_found(self):
        rels = ["python/python.exe", "python/evil.dll", "python/sub/x.pyd", "python/new.cat", "app/gazewake/cli.py", "GazeWake.ico", "python/readme.txt"]
        self.assertEqual(mwa.unmapped_binaries(rels), ["python/evil.dll", "python/new.cat", "python/sub/x.pyd"])

    def test_files_below_the_tcl_folders_and_the_program_have_a_component(self):
        self.assertEqual(mwa.component_of("python/tcl/tk8.6/images/logo.gif"), "tk")
        self.assertEqual(mwa.component_of("python/tcl/tcl8.6/init.tcl"), "tcl")
        self.assertEqual(mwa.component_of("python/tkinter/__init__.py"), "cpython")
        self.assertEqual(mwa.component_of("app/gazewake/cli.py"), "gazewake")
        self.assertEqual(mwa.component_of("GazeWake.ico"), "gazewake")
        self.assertIsNone(mwa.component_of("python/mystery.bin"))

    def test_every_component_names_licence_texts_that_the_build_ships(self):
        self.assertEqual(sorted(mwa.LICENSE_FILES), mwa.licence_files_needed())
        for c in mwa.COMPONENTS.values():
            self.assertTrue(c.licence, c.key)
            for text in c.texts:
                self.assertIn(text, mwa.LICENSE_FILES, c.key)
        for key in set(mwa.BINARY_COMPONENT.values()):
            self.assertIn(key, mwa.COMPONENTS)

    def test_third_party_md_lists_every_component_its_licence_and_every_text(self):
        text = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
        low = text.lower()
        for c in mwa.COMPONENTS.values():
            self.assertIn(c.name.lower(), low, f"THIRD_PARTY.md does not name {c.name}")
            self.assertIn(c.licence.split(" (")[0].lower(), low, f"THIRD_PARTY.md does not name the licence of {c.name}")
        for name in mwa.LICENSE_FILES:
            self.assertIn(name, text, f"THIRD_PARTY.md does not name the shipped text {name}")
        for pin in mwa.PINS.values():
            self.assertIn(pin.sha256, text, f"THIRD_PARTY.md does not hold the SHA-256 of {pin.file}")
        self.assertIn(mwa.INNO_LICENSE_SHA256, text)
        self.assertIn("no other third-party code", low)
        self.assertIn("not in the repository", low)
        for word in ("preview", "affiliat"):
            self.assertNotIn(word, low)

    def test_the_licence_texts_are_assembled_from_the_pinned_files_and_the_tk_texts_must_agree(self):
        with tempfile.TemporaryDirectory(prefix="gw_lic_", ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            pins = {k: write(tmp / k, v) for k, v in LICENCE_TEXTS.items()}
            out = mwa.stage_licences(tmp / "licenses", b"python licence", pins, b"inno licence", LICENCE_TEXTS["tk-license"].replace(b"\n", b"\r\n"))
            self.assertEqual(sorted(out), sorted(mwa.LICENSE_FILES))
            self.assertEqual((tmp / "licenses" / "tk-license.txt").read_bytes(), LICENCE_TEXTS["tk-license"])
            with self.assertRaises(mwa.BuildError):
                mwa.stage_licences(tmp / "again", b"python licence", pins, b"inno licence", b"a different Tk text\n")


# ---------------------------------------------------------------------------------------------------------------- signatures
class Signatures(unittest.TestCase):
    def test_a_certificate_subject_is_read_with_quotes_and_commas(self):
        self.assertEqual(mwa.parse_dn(PSF)[:2], [("CN", "Python Software Foundation"), ("O", "Python Software Foundation")])
        self.assertEqual(mwa.parse_dn('CN="A, B", O=X'), [("CN", "A, B"), ("O", "X")])
        self.assertEqual(mwa.parse_dn(""), [])

    def test_only_the_exact_publishers_are_accepted(self):
        for ok in (PSF, MS, "CN=Microsoft Corporation, O=Microsoft Corporation, C=US"):
            self.assertTrue(mwa.signer_ok(ok, mwa.BINARY_SIGNERS), ok)
        for bad in ("CN=Python Software Foundation Evil, O=Python Software Foundation", "CN=Python Software Foundation, O=Somebody Else", "CN=Microsoft, O=Microsoft Corporation",
                    "O=Python Software Foundation", "CN=Python Software Foundation", "", "CN=Microsoft Windows Fake, O=Microsoft Corporation"):
            self.assertFalse(mwa.signer_ok(bad, mwa.BINARY_SIGNERS), bad)
        self.assertTrue(mwa.signer_ok(INNO_SIGNER, mwa.TOOL_SIGNERS))
        self.assertFalse(mwa.signer_ok(INNO_SIGNER, mwa.BINARY_SIGNERS))

    def answer(self, *items):
        return json.dumps([{"Index": i, "Status": s, "Subject": sub} for i, (s, sub) in enumerate(items)])

    def test_canned_powershell_answers_are_read_and_judged(self):
        paths = ["a.dll", "b.exe", "c.pyd", "d.dll"]
        sigs = mwa.parse_signatures(self.answer(("Valid", PSF), ("Valid", MS), ("NotSigned", ""), ("Valid", "CN=Somebody, O=Somebody")), paths)
        self.assertEqual([s.path for s in sigs], paths)
        problems = mwa.signature_problems(sigs)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("c.pyd", problems[0])
        self.assertIn("NotSigned", problems[0])
        self.assertIn("d.dll", problems[1])
        self.assertEqual(mwa.signature_problems(sigs[:2]), [])
        self.assertTrue(mwa.signature_problems(mwa.parse_signatures(self.answer(("HashMismatch", PSF)), ["x.dll"])))
        self.assertTrue(mwa.signature_problems(mwa.parse_signatures(self.answer(("UnknownError", "")), ["x.dll"])))

    def test_a_single_object_a_bom_and_bad_answers(self):
        one = json.dumps({"Index": 0, "Status": "Valid", "Subject": PSF})
        self.assertEqual(len(mwa.parse_signatures("\ufeff" + one, ["x.dll"])), 1)
        for bad in ("", "not json", "[]", self.answer(("Valid", PSF)), json.dumps([{"Index": 1, "Status": "Valid"}])):
            with self.assertRaises(mwa.BuildError, msg=bad):
                mwa.parse_signatures(bad, ["a.dll", "b.dll"])

    def test_the_msi_may_only_be_signed_by_the_publisher_named_in_its_pin(self):
        allowed = mwa.pin_signers(mwa.PINS["tcltk"])
        self.assertEqual(allowed, (("Python Software Foundation", "Python Software Foundation"),))
        self.assertEqual(mwa.signature_problems(mwa.parse_signatures(self.answer(("Valid", PSF)), ["tcltk.msi"]), allowed), [])
        for other in (MS, "CN=Microsoft Corporation, O=Microsoft Corporation, C=US", "CN=Python Software Foundation, O=Somebody Else", INNO_SIGNER):
            problems = mwa.signature_problems(mwa.parse_signatures(self.answer(("Valid", other)), ["tcltk.msi"]), allowed)
            self.assertEqual(len(problems), 1, other)
            self.assertIn("not on the list of publishers", problems[0])
        self.assertTrue(mwa.signature_problems(mwa.parse_signatures(self.answer(("NotSigned", "")), ["tcltk.msi"]), allowed))
        # the same Microsoft answer is fine for the program files, which BINARY_SIGNERS covers
        self.assertEqual(mwa.signature_problems(mwa.parse_signatures(self.answer(("Valid", MS)), ["vcruntime140.dll"]), mwa.BINARY_SIGNERS), [])

    def test_a_pin_that_names_no_signer_allows_nobody_and_never_the_wider_list(self):
        self.assertEqual(mwa.pin_signers(mwa.PINS["embed"]), ())
        self.assertEqual(mwa.pin_signers(dataclasses.replace(mwa.PINS["tcltk"], signer_cn="Somebody Else")), ())
        self.assertEqual(mwa.pin_signers(dataclasses.replace(mwa.PINS["tcltk"], signer_cn="Microsoft Windows")), (("Microsoft Windows", "Microsoft Corporation"),))
        sigs = mwa.parse_signatures(self.answer(("Valid", PSF)), ["x.msi"])
        self.assertEqual(len(mwa.signature_problems(sigs, ())), 1)

    @unittest.skipUnless(os.name == "nt", "the signature check needs Windows")
    def test_windows_powershell_gets_no_module_path_of_the_caller(self):
        """On a hosted runner PSModulePath holds the module folders of PowerShell 7, which Windows PowerShell 5.1 cannot load: it must not be handed down (found by the first run on GitHub)."""
        win = fake_windows(self)
        with tempfile.TemporaryDirectory(prefix="gw_psmod_", ignore_cleanup_errors=True) as tmp:
            seen = {}

            def fake_run(cmd, **kw):
                seen["env"] = dict(kw["env"])
                raise OSError("stop here")

            env_in = {"SystemRoot": str(win), "PSModulePath": "C:/Program Files/PowerShell/7/Modules", "psmodulepath": "x"}
            with mock.patch.dict(os.environ, env_in), mock.patch.object(subprocess, "run", fake_run), self.assertRaises(mwa.BuildError):
                mwa.windows_signatures([Path("a.dll")], Path(tmp) / "work")
            self.assertNotIn("PSMODULEPATH", {k.upper() for k in seen["env"]})
            self.assertIn("GW_SIGLIST", seen["env"])
            self.assertEqual(mwa.powershell_env(GW_X="1")["GW_X"], "1")
            with mock.patch.dict(os.environ, {"PSModulePath": "x"}):
                self.assertNotIn("PSMODULEPATH", {k.upper() for k in mwa.powershell_env()})
                self.assertIn("PATH", {k.upper() for k in mwa.powershell_env()})

    @unittest.skipUnless(os.name == "nt", "the signature check needs Windows")
    def test_the_verifier_gives_windows_powershell_no_module_path_either(self):
        win = fake_windows(self)
        seen = {}

        def fake_run(cmd, **kw):
            seen["env"] = dict(kw["env"])
            raise OSError("stop here")

        with mock.patch.dict(os.environ, {"SystemRoot": str(win), "PSModulePath": "C:/pwsh7/Modules"}), mock.patch.object(subprocess, "run", fake_run):
            self.assertIsNone(verify.powershell("1", {"GW_EXTRA": "1"}))
        self.assertNotIn("PSMODULEPATH", {k.upper() for k in seen["env"]})
        self.assertIn("GW_OUT", seen["env"])
        self.assertEqual(seen["env"]["GW_EXTRA"], "1")

    @unittest.skipUnless(os.name == "nt", "the signature check needs Windows")
    def test_the_signature_check_keeps_its_two_files_in_the_scratch_folder_and_removes_them(self):
        win = fake_windows(self)
        with tempfile.TemporaryDirectory(prefix="gw_sigscratch_", ignore_cleanup_errors=True) as tmp:
            scratch, seen = Path(tmp) / "work", {}

            def fake_run(cmd, **kw):
                seen["list"], seen["answer"] = Path(kw["env"]["GW_SIGLIST"]), Path(kw["env"]["GW_SIGOUT"])
                seen["list_existed"] = seen["list"].is_file()
                raise OSError("stop here")

            with mock.patch.dict(os.environ, {"SystemRoot": str(win)}), mock.patch.object(subprocess, "run", fake_run), self.assertRaises(mwa.BuildError):
                mwa.windows_signatures([Path("a.dll")], scratch)
            self.assertTrue(seen["list_existed"])
            for key in ("list", "answer"):
                self.assertIn(scratch, seen[key].parents, key)
            self.assertEqual(list(scratch.iterdir()), [], "the short-lived folder is removed straight after")

    def test_the_real_powershell_check_tells_a_signed_file_from_an_unsigned_one(self):
        windir = os.environ.get("SystemRoot")
        if os.name != "nt" or not windir or mwa.powershell_exe() is None:
            self.skipTest("needs Windows PowerShell")
        signed = Path(windir) / "System32" / "notepad.exe"
        if not signed.is_file():
            self.skipTest("notepad.exe not found")
        with tempfile.TemporaryDirectory(prefix="gw_sig_t\u00e9st ", ignore_cleanup_errors=True) as tmp:
            plain = write(Path(tmp) / "plain.dll", b"MZ not a real program")
            sigs = mwa.windows_signatures([signed, plain], Path(tmp) / "scratch")
            self.assertEqual(list((Path(tmp) / "scratch").iterdir()), [], "the short-lived folder of the check is removed straight after")
        self.assertEqual(sigs[0].status, "Valid")
        self.assertIn("Microsoft", sigs[0].subject)
        self.assertNotEqual(sigs[1].status, "Valid")
        self.assertEqual(mwa.windows_signatures([], Path(tmp) / "unused"), [])


# ---------------------------------------------------------------------------------------------------------------- names of the stage
class StageNames(unittest.TestCase):
    def problems(self, names, blocklist=()):
        return mwa.name_problems(names, checker, release, blocklist)

    def test_files_that_stand_for_owner_or_personal_data_are_found(self):
        planted = ["app/features.txt", "app/live.json", "app/gazewake/local_blocklist.txt", "app/Local_Blocklist_old.txt", "app/engine.json", "app/settings.json", "app/.env", "python/walk.gpx",
                   "python/data.sqlite", "python/x.db", "app/scene.mp4", "app/voice/readme.txt", "app/face_camera/x.txt", "app/gazewake/face_engines/a.txt", "app/take.wav", "app/table.csv",
                   "app/export.zip", "app/walk.gpx.bak", "app/id_rsa", "app/key.pem", "app/gazewake.lock", "app/a.parquet", "app/local_settings.json", "python/Local_Settings.JSON",
                   "app/annotations_0123456789abcdef.json", "app/gazewake/Annotations_x.json", "python/annotations_.json"]
        found = self.problems(planted)
        self.assertEqual(len(found), len(planted), found)
        for name in planted:
            self.assertTrue(any(p.startswith(name + ":") for p in found), name)

    def test_the_legitimate_names_of_the_stage_pass(self):
        fine = ["python/sqlite3.dll", "python/_sqlite3.pyd", f"python/python{mwa.PY_TAG}.zip", "python/tcl/tcl8.6/tzdata/Asia/Tokyo", "python/tcl/tk8.6/images/logo.gif", "python/LICENSE.txt",
                "app/gazewake/web/index.html", "app/docs/WINDOWS_APP.md", "licenses/tk-license.txt", "GazeWake.ico", "python/tcl/tcl8.6/msgs/de.msg", "python/tcl/tcl8.6/encoding/cp1252.enc",
                "app/gazewake/annotations.py", "app/gazewake/web/js/annotations_view.js", "app/docs/annotations_guide.md", "app/gazewake/annotations.json.py"]
        self.assertEqual(self.problems(fine), [])

    def test_a_zip_of_another_name_inside_python_is_refused(self):
        self.assertEqual(len(self.problems(["python/other.zip"])), 1)
        self.assertEqual(self.problems([f"python/python{mwa.PY_TAG}.zip"]), [])

    def test_a_word_of_the_private_list_in_a_name_is_found_and_never_shown(self):
        found = self.problems(["app/gazewake/Secretword_notes.md"], [(3, "term", "secretword")])
        self.assertEqual(len(found), 1)
        self.assertIn("entry 3", found[0])
        self.assertNotIn("secretword", found[0].lower().split(":", 1)[1])


# ---------------------------------------------------------------------------------------------------------------- the pieces of the stage
class Pieces(unittest.TestCase):
    def tmp(self):
        t = tempfile.TemporaryDirectory(prefix="gw_pieces_", ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        return Path(t.name)

    def test_the_embeddable_python_is_unpacked_and_its_pth_is_replaced_by_three_lines(self):
        tmp = self.tmp()
        make_cache(tmp / "cache")
        staged = mwa.unpack_embed(tmp / "cache" / mwa.PINS["embed"].file, tmp / "python")
        pth = (tmp / "python" / mwa.PTH_NAME).read_bytes()
        self.assertEqual(pth, mwa.PTH_TEXT.encode("ascii"))
        self.assertEqual(sorted(s.rel for s in staged), sorted("python/" + n for n in EMBED_FILES))
        self.assertEqual({s.rel: s.source for s in staged}[f"python/{mwa.PTH_NAME}"], "generated")
        self.assertEqual((tmp / "python" / "python.exe").read_bytes(), EMBED_FILES["python.exe"])

    def test_unsafe_archive_names_are_refused_and_nothing_is_unpacked(self):
        for bad in ("../evil.dll", "/abs.dll", "C:/x.dll", "a/../../b.dll", "a\\..\\b.dll", "python.exe:hidden", "a/b.dll:stream:$DATA", "x:y", "python313.dll:evil"):
            tmp = self.tmp()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("pythonw.exe", b"x")
                zf.writestr(bad, b"x")
            archive = write(tmp / "e.zip", buf.getvalue())
            with self.assertRaises(mwa.BuildError, msg=bad):
                mwa.unpack_embed(archive, tmp / "python")
            self.assertFalse((tmp.parent / "evil.dll").exists())
            self.assertFalse((tmp / "python").exists(), f"nothing is unpacked when one name is unsafe: {bad}")

    def test_a_colon_in_a_member_name_is_refused_and_a_plain_name_is_kept(self):
        for bad in ("file.txt:stream", "dir/file:stream", ":x", "a:b/c"):
            with self.assertRaises(mwa.BuildError, msg=bad):
                mwa.safe_member_name(bad)
        self.assertEqual(mwa.safe_member_name("tcl/tcl8.6/tzdata/Asia/Tokyo"), "tcl/tcl8.6/tzdata/Asia/Tokyo")
        self.assertEqual(mwa.safe_member_name("dir\\file.pyd"), "dir/file.pyd")
        self.assertEqual(mwa.safe_member_name("dir/"), "dir")

    def test_a_verified_copy_is_a_separate_file_so_a_swap_in_the_cache_afterwards_changes_nothing(self):
        tmp = self.tmp()
        pin = make_cache(tmp / "cache")["embed"]
        cached = tmp / "cache" / pin.file
        original = cached.read_bytes()
        copy = mwa.verified_copy(cached, pin, tmp / "work" / "verified")
        self.assertEqual(copy, tmp / "work" / "verified" / pin.file)
        self.assertEqual(copy.read_bytes(), original)
        cached.write_bytes(b"swapped after the check")
        self.assertEqual(copy.read_bytes(), original)
        staged = mwa.unpack_embed(copy, tmp / "python")                          # what is staged comes from the copy
        self.assertEqual((tmp / "python" / "python.exe").read_bytes(), EMBED_FILES["python.exe"])
        self.assertTrue(staged)

    def test_a_cache_file_that_is_not_the_pinned_one_gives_no_copy(self):
        tmp = self.tmp()
        pin = make_cache(tmp / "cache")["embed"]
        cached = tmp / "cache" / pin.file
        cached.write_bytes(bytes(pin.size))                                      # the right size, other bytes
        with self.assertRaises(mwa.BuildError) as cm:
            mwa.verified_copy(cached, pin, tmp / "work" / "verified")
        self.assertIn("changed after it was checked", str(cm.exception))
        self.assertFalse((tmp / "work" / "verified" / pin.file).exists(), "a copy that does not match is not left behind")
        with self.assertRaises(mwa.BuildError):
            mwa.verified_copy(tmp / "cache" / "missing.bin", pin, tmp / "work" / "other")

    def test_an_archive_that_is_not_the_embeddable_python_is_refused(self):
        tmp = self.tmp()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("readme.txt", b"x")
        with self.assertRaises(mwa.BuildError):
            mwa.unpack_embed(write(tmp / "e.zip", buf.getvalue()), tmp / "python")
        with self.assertRaises(mwa.BuildError):
            mwa.unpack_embed(write(tmp / "bad.zip", b"not a zip"), tmp / "python2")

    def unpacked(self, extra=None, drop=()):
        tmp = self.tmp()
        for name, data in {**MSI_FILES, **(extra or {})}.items():
            if name not in drop:
                write(tmp / name, data)
        write(tmp / "tcl" / "tk8.6" / "license.terms", b"licence")
        return tmp

    def test_only_the_tk_pieces_are_chosen_from_the_msi(self):
        files, left = mwa.tk_selection(self.unpacked())
        self.assertEqual({n for n in files if "/" not in n}, {"_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "zlib1.dll"})
        self.assertIn("tkinter/__init__.py", files)
        self.assertIn("tcl/tcl8.6/tzdata/Europe/Vienna", files)
        self.assertIn("tcl/dde1.4/tcldde14.dll", files)
        self.assertIn("tcl/tk8.6/images/logo.gif", files)
        for out in ("Lib/idlelib/idle.py", "Lib/turtledemo/demo.py", "libs/_tkinter.lib", "tcl/tk8.6/demos/hello.tcl", "tcl/nmake/helper.exe", "tcl/tclConfig.sh", "tcl/tcl86t.lib", "tcltk.msi"):
            self.assertIn(out, left)
            self.assertFalse(any(n.lower() == out.lower() for n in files), out)
        self.assertFalse([n for n in files if n.lower().startswith(("lib/", "libs/", "tcl/nmake", "tcl/tk8.6/demos"))])

    def test_an_unexpected_top_level_entry_or_a_missing_file_stops_the_stage(self):
        with self.assertRaises(mwa.BuildError):
            mwa.tk_selection(self.unpacked({"Scripts/pip.exe": b"x"}))
        with self.assertRaises(mwa.BuildError):
            mwa.tk_selection(self.unpacked(drop=("DLLs/tk86t.dll",)))
        with self.assertRaises(mwa.BuildError):
            mwa.tk_selection(self.unpacked(drop=("tcl/tcl8.6/init.tcl",)))

    def test_a_file_that_both_archives_hold_must_be_the_same(self):
        for content, fine in ((b"zlib dll", True), (b"another zlib dll", False)):
            tmp = self.tmp()
            make_cache(tmp / "cache", embed={**EMBED_FILES, "zlib1.dll": content})
            python_dir = tmp / "python"
            staged = mwa.unpack_embed(tmp / "cache" / mwa.PINS["embed"].file, python_dir)
            unpacked = self.unpacked()
            if fine:
                mwa.stage_tk(unpacked, python_dir, staged)
                self.assertEqual([s.rel for s in staged].count("python/zlib1.dll"), 1)
            else:
                with self.assertRaises(mwa.BuildError):
                    mwa.stage_tk(unpacked, python_dir, staged)

    def test_the_audit_finds_a_stray_file_a_changed_file_and_a_missing_file(self):
        tmp = self.tmp()
        make_cache(tmp / "cache")
        embed = tmp / "cache" / mwa.PINS["embed"].file
        unpacked = self.unpacked()
        stage = tmp / "stage"
        staged = mwa.unpack_embed(embed, stage / "python")
        mwa.stage_tk(unpacked, stage / "python", staged)
        self.assertEqual(mwa.audit_python(stage, staged, embed, unpacked), [])
        write(stage / "python" / "stray.dll", b"x")
        (stage / "python" / "python.exe").write_bytes(b"changed")
        (stage / "python" / "tk86t.dll").unlink()
        write(stage / "python" / "tkinter" / "__init__.py", b"# changed\n")
        found = "\n".join(mwa.audit_python(stage, staged, embed, unpacked))
        for needle in ("stray.dll: a file that neither", "python.exe: is not the member", "tk86t.dll: missing", "tkinter/__init__.py: is not the file of the pinned tcltk.msi"):
            self.assertIn(needle, found)

    def test_the_selection_of_program_files_is_the_zip_without_three_files_plus_the_guide(self):
        tmp = self.tmp()
        root = make_program(tmp / "p")
        files, left_out = mwa.app_selection(root)
        zip_files, zip_left = release.collect(root)
        self.assertEqual(set(files), (set(zip_files) - set(mwa.APP_DROPPED)) | {mwa.APP_DOC})
        for gone in ("Start_GazeWake.bat", "docs/HAND_OVER.md", "README.md"):
            self.assertNotIn(gone, files)
        for kept in ("run_gazewake.py", "LICENSE", "docs/USER_GUIDE.md", "docs/DATA_POLICY.md", "docs/WINDOWS_APP.md", "gazewake/__init__.py"):
            self.assertIn(kept, files)
        self.assertEqual(left_out, zip_left)
        self.assertNotIn("docs/WINDOWS_APP.md", release.FIXED_FILES, "the zip holds exactly three guides")
        (root / "docs" / "WINDOWS_APP.md").unlink()
        with self.assertRaises(mwa.BuildError):
            mwa.app_selection(root)

    def test_the_real_program_is_selected_the_same_way(self):
        files, _left = mwa.app_selection(ROOT)
        zip_files, _ = release.collect(ROOT)
        self.assertEqual(set(files), (set(zip_files) - set(mwa.APP_DROPPED)) | {mwa.APP_DOC})
        self.assertIn("gazewake/cli.py", files)
        self.assertFalse([n for n in files if n.endswith((".exe", ".dll", ".pyd", ".ico", ".msi", ".bat", ".cmd", ".lnk"))])

    def test_the_manifest_is_sorted_sha256sum_lines(self):
        text = mwa.manifest_text([("b/x.py", "b" * 64), ("a.txt", "a" * 64)])
        self.assertEqual(text, "a" * 64 + "  a.txt\n" + "b" * 64 + "  b/x.py\n")
        self.assertEqual(verify.parse_manifest(text), {"a.txt": "a" * 64, "b/x.py": "b" * 64})
        with self.assertRaises(ValueError):
            verify.parse_manifest("not a line\n")


# ---------------------------------------------------------------------------------------------------------------- downloads
class FakeResponse:
    def __init__(self, data: bytes, url: str = "https://example.invalid/x"):
        self.stream, self.url = io.BytesIO(data), url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self.stream.read(n)

    def geturl(self):
        return self.url


class Downloads(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="gw_fetch_", ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.cache = Path(t.name) / "cache"
        self.data = b"pinned content " * 100
        self.pin = mwa.Pin("x", "x.bin", "https://example.invalid/x.bin", len(self.data), sha(self.data), "made up")
        self.calls = []

    def opener(self, data=None, final_url=None):
        def open_it(url):
            self.calls.append(url)
            return FakeResponse(self.data if data is None else data, final_url or url)
        return open_it

    def test_a_good_download_is_kept_and_reused_without_a_second_download(self):
        path = mwa.fetch(self.pin, self.cache, opener=self.opener(), log=lambda t: None)
        self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(mwa.fetch(self.pin, self.cache, opener=self.opener(), log=lambda t: None), path)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([p.name for p in self.cache.iterdir()], ["x.bin"], "no partial file is left")

    def test_a_wrong_hash_a_wrong_size_and_an_oversize_download_keep_nothing(self):
        same_size_other_bytes = bytes(len(self.data))
        for data in (same_size_other_bytes, self.data[:-1], self.data + b"x"):
            with self.assertRaises(mwa.BuildError, msg=len(data)):
                mwa.fetch(self.pin, self.cache, opener=self.opener(data), log=lambda t: None)
            self.assertEqual(list(self.cache.iterdir()), [])

    def test_a_download_that_is_sent_to_plain_http_is_refused(self):
        with self.assertRaises(mwa.BuildError):
            mwa.fetch(self.pin, self.cache, opener=self.opener(final_url="http://example.invalid/x.bin"), log=lambda t: None)
        self.assertEqual(list(self.cache.iterdir()), [])
        plain = dataclasses.replace(self.pin, url="http://example.invalid/x.bin")
        with self.assertRaises(mwa.BuildError):
            mwa.fetch(plain, self.cache, opener=self.opener(), log=lambda t: None)
        self.assertEqual(self.calls, [self.pin.url])

    def test_offline_uses_the_cache_and_refuses_when_it_is_empty_or_wrong(self):
        with self.assertRaises(mwa.BuildError):
            mwa.fetch(self.pin, self.cache, offline=True, opener=self.opener(), log=lambda t: None)
        write(self.cache / "x.bin", b"tampered")
        with self.assertRaises(mwa.BuildError):
            mwa.fetch(self.pin, self.cache, offline=True, opener=self.opener(), log=lambda t: None)
        self.assertEqual(self.calls, [])
        write(self.cache / "x.bin", self.data)
        self.assertEqual(mwa.fetch(self.pin, self.cache, offline=True, opener=self.opener(), log=lambda t: None).read_bytes(), self.data)

    def test_a_tampered_cache_file_is_replaced_by_a_new_download(self):
        write(self.cache / "x.bin", b"tampered")
        self.assertEqual(mwa.fetch(self.pin, self.cache, opener=self.opener(), log=lambda t: None).read_bytes(), self.data)
        self.assertEqual(len(self.calls), 1)

    def test_a_network_error_is_a_plain_sentence(self):
        def broken(url):
            raise OSError("no network")
        with self.assertRaises(mwa.BuildError) as cm:
            mwa.fetch(self.pin, self.cache, opener=broken, log=lambda t: None)
        self.assertIn("online", str(cm.exception))


# ---------------------------------------------------------------------------------------------------------------- Inno Setup
class InnoSetup(unittest.TestCase):
    def test_the_command_line_is_a_list_with_the_defines_and_one_argument_per_path(self):
        stage, out = Path("C:/a b/t\u00e9st stage"), Path("C:/o u/t")
        cmd = mwa.iscc_command(Path("C:/inno/ISCC.exe"), ISS, "1.2.3", stage, out)
        self.assertEqual(cmd[0], str(Path("C:/inno/ISCC.exe")))
        self.assertIn("--define=Version=1.2.3", cmd)
        self.assertIn(f"--define=StageDir={stage}", cmd)
        self.assertIn(f"--define=OutDir={out}", cmd)
        self.assertEqual(cmd[-1], str(ISS))
        self.assertFalse([a for a in cmd if "--signtool" in a or "SignCommand" in a])
        for bad in ("1.2", "1.2.3.4", "x.y.z", ""):
            with self.assertRaises(mwa.BuildError):
                mwa.iscc_command(Path("ISCC.exe"), ISS, bad, stage, out)

    def test_a_signing_command_is_only_handed_over(self):
        cmd = mwa.iscc_command(Path("ISCC.exe"), ISS, "1.2.3", Path("s"), Path("o"), "signer.exe $f")
        self.assertIn("--define=SignCommand=1", cmd)
        self.assertIn("--signtool=gazewake=signer.exe $f", cmd)

    def test_the_places_where_iscc_is_looked_for_come_in_this_order(self):
        env = {"ISCC": "D:/env/ISCC.exe", "LOCALAPPDATA": "C:/L", "ProgramFiles": "C:/P", "ProgramFiles(x86)": "C:/P86"}
        places = [p.as_posix() for p in mwa.iscc_candidates("E:/given/ISCC.exe", env)]
        self.assertEqual(places, ["E:/given/ISCC.exe", "D:/env/ISCC.exe", "C:/L/Programs/Inno Setup 7/ISCC.exe", "C:/P/Inno Setup 7/ISCC.exe", "C:/P86/Inno Setup 7/ISCC.exe"])
        self.assertIsNone(mwa.find_iscc("Z:/nowhere/ISCC.exe", {}))

    def test_the_words_for_a_missing_tool_say_where_to_get_it_and_how_to_check_it(self):
        words = mwa.how_to_get_inno()
        for needle in (mwa.INNO_PIN.url, mwa.INNO_PIN.sha256, "/CURRENTUSER", "--iscc", "never installs"):
            self.assertIn(needle, words)


# ---------------------------------------------------------------------------------------------------------------- the whole build with made-up tools
class Build(unittest.TestCase):
    def test_a_stage_is_built_and_is_what_the_installer_will_hold(self):
        w = World(self)
        r = w.build(stage_only=True)
        stage = w.out / mwa.STAGE_NAME
        self.assertEqual(r.stage, stage)
        self.assertIsNone(r.setup)
        self.assertEqual(sorted(p.name for p in stage.iterdir()), ["GazeWake.ico", "app", "licenses", "python"])
        self.assertEqual((stage / "python" / mwa.PTH_NAME).read_bytes(), mwa.PTH_TEXT.encode("ascii"))
        self.assertEqual((stage / "python" / "tkinter" / "__init__.py").read_bytes(), MSI_FILES["Lib/tkinter/__init__.py"])
        self.assertTrue((stage / "python" / "tcl" / "tk8.6" / "tk.tcl").is_file())
        self.assertTrue((stage / "python" / "tcl" / "dde1.4" / "tcldde14.dll").is_file())
        for gone in ("python/idlelib", "python/turtledemo", "python/tcl/nmake", "python/tcl/tk8.6/demos", "python/tcl/tclConfig.sh", "python/tcl/tcl86t.lib"):
            self.assertFalse((stage / gone).exists(), gone)
        app = {p.relative_to(stage / "app").as_posix() for p in (stage / "app").rglob("*") if p.is_file()}
        self.assertEqual(app, {"run_gazewake.py", "LICENSE", "docs/USER_GUIDE.md", "docs/DATA_POLICY.md", "docs/WINDOWS_APP.md", "gazewake/__init__.py", "gazewake/web/index.html",
                               "gazewake/web/compare.html", "gazewake/web/js/main.js"})
        self.assertEqual(sorted(p.name for p in (stage / "licenses").iterdir()), sorted(mwa.LICENSE_FILES))
        self.assertEqual((stage / "licenses" / "tk-license.txt").read_bytes(), LICENCE_TEXTS["tk-license"])
        self.assertEqual((stage / "licenses" / "python-LICENSE.txt").read_bytes(), EMBED_FILES["LICENSE.txt"])
        self.assertEqual(sorted(p for p, _h in r.files), sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()))
        self.assertFalse([p for p in stage.rglob("*") if p.name in ("__pycache__", "unins000.exe")])
        self.assertFalse(w.out.joinpath(f".{mwa.STAGE_NAME}.partial").exists())
        self.assertFalse((w.root / "assets" / "build" / "winapp-work").exists(), "the scratch folder is removed")

    def test_a_full_build_writes_the_installer_and_its_two_hash_files_and_nothing_else(self):
        w = World(self)
        before = w.snapshot()
        r = w.build()
        self.assertEqual(sorted(p.name for p in w.out.iterdir()), ["GazeWake-9.8.7-Setup.exe", "GazeWake-9.8.7-Setup.exe.sha256.txt", "GazeWake-9.8.7-files.sha256.txt", mwa.STAGE_NAME])
        data = (w.out / "GazeWake-9.8.7-Setup.exe").read_bytes()
        self.assertEqual(r.setup_sha256, sha(data))
        self.assertEqual((w.out / "GazeWake-9.8.7-Setup.exe.sha256.txt").read_text(encoding="utf-8"), f"{sha(data)}  GazeWake-9.8.7-Setup.exe\n")
        manifest = verify.parse_manifest((w.out / "GazeWake-9.8.7-files.sha256.txt").read_text(encoding="utf-8"))
        stage = w.out / mwa.STAGE_NAME
        self.assertEqual(manifest, verify.tree_hashes(stage))
        self.assertIn("python/python.exe", manifest)
        self.assertEqual(len(w.tools.commands), 1)
        cmd = w.tools.commands[0]
        self.assertIn("--define=Version=9.8.7", cmd)
        self.assertIn(f"--define=StageDir={stage}", cmd)
        self.assertFalse([a for a in cmd if "signtool" in a])
        self.assertTrue(any("NOT signed" in n for n in r.notes))
        self.assertEqual([p for p in w.snapshot() - before if not p.startswith("out/")], [], "a file was written outside the output folder (the cache and assets/build hold nothing new)")

    def test_a_stage_only_build_writes_only_below_the_output_folder_and_assets_build(self):
        w = World(self)
        before = w.snapshot()
        w.build(stage_only=True)
        new = w.snapshot() - before
        self.assertTrue(new)
        for name in new:
            self.assertTrue(name.startswith(("out/", "program/assets/build/")), name)

    def test_the_sign_command_is_handed_over_and_the_note_says_it_was_not_run(self):
        w = World(self)
        r = w.build(sign_command="signer.exe $f")
        cmd = w.tools.commands[0]
        self.assertIn("--define=SignCommand=1", cmd)
        self.assertIn("--signtool=gazewake=signer.exe $f", cmd)
        self.assertTrue(any("did not run it" in n for n in r.notes))

    def refused(self, w, needle, **kw):
        with self.assertRaises(mwa.BuildError) as cm:
            w.build(**kw)
        self.assertIn(needle.lower(), str(cm.exception).lower(), str(cm.exception)[:400])
        self.assertFalse(w.out.exists() and any(w.out.iterdir()), f"a refused build must write nothing into the output folder: {list(w.out.iterdir()) if w.out.exists() else ''}")
        self.assertFalse((w.root / "assets" / "build" / "winapp-work").exists())
        return str(cm.exception)

    def test_owner_files_recordings_sound_and_face_files_in_the_program_stop_the_build(self):
        plants = {"features.txt": "stimulus\n", "live.json": "{}\n", "engine.json": "{}\n", "voice/take.txt": "made up\n", "face_camera/x.txt": "made up\n", "face_engines/x.txt": "made up\n",
                  "take.wav": "made up\n", "walk.gpx": "made up\n", "recording.zip": "made up\n", "walk.mp4": "made up\n", "data.sqlite": "made up\n"}
        for name, text in plants.items():
            w = World(self)
            write(w.root / "gazewake" / name, text)
            self.refused(w, "must not be in the release" if name in ("features.txt", "live.json", "engine.json", "voice/take.txt", "take.wav", "face_camera/x.txt", "face_engines/x.txt")
                         else "not on the list")

    def test_program_files_with_windows_line_ends_are_staged_like_a_clean_checkout(self):
        w = World(self)
        write(w.root / "gazewake" / "web" / "js" / "main.js", b"// made up\r\nlet a = 1;\r\n")
        write(w.root / "docs" / "WINDOWS_APP.md", b"# made up\r\nsecond line\r\n")
        w.build(stage_only=True)
        app = w.out / mwa.STAGE_NAME / "app"
        self.assertEqual((app / "gazewake" / "web" / "js" / "main.js").read_bytes(), b"// made up\nlet a = 1;\n")
        self.assertEqual((app / "docs" / "WINDOWS_APP.md").read_bytes(), b"# made up\nsecond line\n")

    def test_a_local_word_list_in_the_program_stops_the_build(self):
        w = World(self)
        write(w.root / "gazewake" / "local_blocklist.txt", "words\n")
        self.refused(w, "local blocklist")

    def test_an_identifier_or_a_user_folder_path_in_a_program_file_or_in_the_guide_stops_the_build(self):
        for rel, text in (("gazewake/ids.py", f'ID = "{UUID_TEXT}"\n'), ("gazewake/paths.py", f'P = r"{USER_PATH}"\n'), ("docs/WINDOWS_APP.md", f"see {UUID_TEXT}\n"),
                          ("docs/USER_GUIDE.md", f"in {USER_PATH}\n"), ("gazewake/web/js/main.js", f"// {UUID_TEXT}\n")):
            w = World(self)
            write(w.root / rel, text)
            message = self.refused(w, "data check")
            self.assertIn(rel, message)

    def test_a_missing_guide_a_page_that_points_to_a_file_the_app_lacks_or_an_unknown_file_type_stops_the_build(self):
        w = World(self)
        (w.root / "docs" / "WINDOWS_APP.md").unlink()
        self.refused(w, "WINDOWS_APP.md")
        w = World(self)
        write(w.root / "gazewake" / "web" / "selftest" / "e2e.js", "// a developer page: left out of the app on purpose\n")
        write(w.root / "gazewake" / "web" / "index.html", '<script src="static/selftest/e2e.js"></script>\n')
        self.refused(w, "would be broken")
        w = World(self)
        write(w.root / "gazewake" / "tool.exe", "x")
        self.refused(w, "not on the list")

    def test_a_missing_icon_an_old_icon_and_an_icon_with_the_wrong_sizes_stop_the_build(self):
        w = World(self)
        (w.root / "assets" / "build" / "favicon.ico").unlink()
        self.refused(w, "favicon.ico")
        w = World(self)
        ico = w.root / "assets" / "build" / "favicon.ico"
        os.utime(ico, (1_000_000_000, 1_000_000_000))
        self.refused(w, "older than assets/logo.svg")
        w = World(self)
        png = b"\x89PNG\r\n\x1a\n" + b"x"
        write(w.root / "assets" / "build" / "favicon.ico", logo_tool.pack_ico({16: png, 32: png}))
        self.refused(w, "holds the sizes")
        w = World(self)
        write(w.root / "assets" / "build" / "favicon.ico", b"not an icon at all")
        self.refused(w, "cannot be read")

    def test_inno_setup_missing_in_the_wrong_version_or_with_another_licence_stops_the_build_before_any_download(self):
        w = World(self)
        w.tools.iscc = None
        shutil.rmtree(w.cache)                                              # nothing must be fetched before the missing tool is reported
        message = self.refused(w, "Inno Setup")
        self.assertIn(mwa.INNO_PIN.sha256, message)
        self.assertFalse(w.cache.exists())
        w = World(self, version="6.4.3")
        self.refused(w, "reports version 6.4.3")
        w = World(self)
        self.refused(w, "licence text of this Inno Setup", inno_license_sha256="0" * 64)
        w = World(self, bad={"ISCC.exe": "NotSigned"})
        self.refused(w, "signature that was expected")

    def test_the_stage_only_build_needs_no_inno_setup(self):
        w = World(self)
        w.tools.iscc = None
        w.build(stage_only=True)
        self.assertTrue((w.out / mwa.STAGE_NAME / "python" / "pythonw.exe").is_file())

    def test_too_little_memory_stops_the_build_before_anything_is_started(self):
        w = World(self, free=1.5)
        self.refused(w, "1.5 GB of memory")
        w = World(self, free=1.5)
        w.build(min_free_gb=0, stage_only=True)

    def test_a_program_file_without_a_valid_signature_or_with_another_signer_stops_the_build(self):
        for status in ("NotSigned", "HashMismatch", "UnknownError"):
            w = World(self, bad={"python313.dll": status})
            message = self.refused(w, "without a valid signature")
            self.assertIn("python313.dll", message)
        w = World(self, bad={"tcltk.msi": "NotSigned"})
        self.refused(w, "tcltk.msi")

    def test_a_bundled_binary_without_a_licence_entry_stops_the_build(self):
        w = World(self, embed={**EMBED_FILES, "mystery.dll": b"x"})
        message = self.refused(w, "licence entry")
        self.assertIn("python/mystery.dll", message)

    def test_a_pinned_archive_that_holds_owner_files_or_a_recording_stops_the_build(self):
        for name in ("features.txt", "walk.gpx", "scene.mp4", "local_settings.json", "annotations_0123456789abcdef.json"):
            w = World(self, embed={**EMBED_FILES, name: b"x"})
            message = self.refused(w, "personal or owner-only data")
            self.assertIn(name, message)

    def test_a_msi_that_is_not_the_pinned_one_stops_the_build(self):
        w = World(self, msi_files={**MSI_FILES, "Scripts/pip.exe": b"x"})
        self.refused(w, "unexpected")
        files = {k: v for k, v in MSI_FILES.items() if k != "DLLs/tk86t.dll"}
        w = World(self, msi_files=files)
        self.refused(w, "does not hold what the app needs")

    def test_a_msi_signed_by_microsoft_is_refused_only_the_python_software_foundation_may_sign_it(self):
        w = World(self, subjects={"tcltk.msi": MS})
        message = self.refused(w, "tcltk.msi does not carry a valid signature")
        self.assertIn("Python Software Foundation", message)
        w = World(self, subjects={"tcltk.msi": PSF})
        w.build(stage_only=True)
        w = World(self)
        w.pins["tcltk"] = dataclasses.replace(w.pins["tcltk"], signer_cn=None)
        self.refused(w, "names no signer")

    def test_inno_setup_is_not_run_before_windows_has_vouched_for_its_signature(self):
        w = World(self, bad={"ISCC.exe": "NotSigned"})
        self.refused(w, "signature that was expected")
        self.assertEqual(w.tools.events, ["signatures"], "ISCC.exe was asked for its version although its signature is not good")
        w = World(self, version="6.4.3")
        self.refused(w, "reports version 6.4.3")
        self.assertEqual(w.tools.events, ["signatures", "version"])
        w = World(self)
        w.build()
        self.assertEqual(w.tools.events[:2], ["signatures", "version"])
        self.assertEqual(w.tools.signed[0].name, "ISCC.exe")

    def test_the_stage_is_made_from_checked_copies_so_a_swap_in_the_cache_changes_nothing(self):
        w = World(self)
        work = w.root / "assets" / "build" / "winapp-work"

        def swap():                                                          # the unpack of the msi starts after the copies were checked
            for pin in w.pins.values():
                (w.cache / pin.file).write_bytes(b"swapped after the check")

        w.tools.after_copies = swap
        w.build(stage_only=True)
        for pin in w.pins.values():
            self.assertEqual((w.cache / pin.file).read_bytes(), b"swapped after the check", "the swap did happen")
        stage = w.out / mwa.STAGE_NAME
        for name, data in EMBED_FILES.items():
            if name != f"python{mwa.PY_TAG}._pth":
                self.assertEqual((stage / "python" / name).read_bytes(), data, name)
        self.assertEqual((stage / "licenses" / "tcl-license.txt").read_bytes(), LICENCE_TEXTS["tcl-license"])
        self.assertEqual((stage / "licenses" / "microsoft-crt-license.txt").read_bytes(), LICENCE_TEXTS["crt-license"])
        self.assertEqual((stage / "licenses" / "cpython-incorporated-software.txt").read_bytes(), LICENCE_TEXTS["cpython-license"])
        self.assertEqual(w.tools.msi_seen, [work / "verified" / "tcltk.msi"], "the msi is unpacked from the checked copy, not from the cache")
        self.assertEqual(w.tools.signed[0], work / "verified" / "tcltk.msi", "its signature is checked on the same copy")
        self.assertNotIn(w.cache, [*w.tools.msi_seen[0].parents, *w.tools.signed[0].parents])

    def test_a_cache_file_swapped_between_its_check_and_its_copy_stops_the_build(self):
        w = World(self)
        real_fetch = w.tools.fetch

        def fetch_then_swap(pin, cache):
            path = real_fetch(pin, cache)
            if pin.key == "embed":
                path.write_bytes(bytes(pin.size))                            # the same size, other bytes
            return path

        w.tools.fetch = fetch_then_swap
        message = self.refused(w, "changed after it was checked")
        self.assertIn(mwa.PINS["embed"].file, message)

    def test_every_signature_check_gets_the_scratch_folder_of_the_build(self):
        w = World(self)
        w.build()
        work = w.root / "assets" / "build" / "winapp-work"
        self.assertGreaterEqual(len(w.tools.scratches), 3)
        self.assertEqual(set(w.tools.scratches), {work})
        self.assertFalse(work.exists(), "and it is removed at the end")

    def test_offline_with_an_empty_cache_stops_the_build(self):
        w = World(self)
        shutil.rmtree(w.cache)
        self.refused(w, "--offline")

    def test_a_failed_compile_keeps_the_stage_and_says_where_and_why(self):
        w = World(self)
        w.tools.run_iscc = lambda cmd: (1, "line 1\nError on line 7: something")
        with self.assertRaises(mwa.BuildError) as cm:
            w.build()
        self.assertIn("Error on line 7", str(cm.exception))
        self.assertTrue((w.out / mwa.STAGE_NAME).is_dir())
        self.assertFalse(list(w.out.glob("*.exe")))

    def test_an_older_stage_is_replaced_and_a_refused_build_leaves_it_alone(self):
        w = World(self)
        w.build(stage_only=True)
        write(w.out / mwa.STAGE_NAME / "python" / "old-stray.dll", b"stray")
        w.build(stage_only=True)
        self.assertFalse((w.out / mwa.STAGE_NAME / "python" / "old-stray.dll").exists())
        write(w.out / mwa.STAGE_NAME / "keep.txt", b"keep")
        write(w.root / "gazewake" / "features.txt", "stimulus\n")
        with self.assertRaises(mwa.BuildError):
            w.build(stage_only=True)
        self.assertTrue((w.out / mwa.STAGE_NAME / "keep.txt").is_file())
        self.assertFalse(w.out.joinpath(f".{mwa.STAGE_NAME}.partial").exists())

    def test_the_plan_and_the_command_line(self):
        out = io.StringIO()
        from contextlib import redirect_stdout
        with redirect_stdout(out):
            self.assertEqual(mwa.main(["--plan"]), 0)
        self.assertIn("NOT downloaded or installed", out.getvalue())
        for pin in mwa.PINS.values():
            self.assertIn(pin.sha256, out.getvalue())
        with self.assertRaises(SystemExit) as cm:
            with redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                mwa.main(["--no-such-option"])
        self.assertEqual(cm.exception.code, 2)


# ---------------------------------------------------------------------------------------------------------------- the programs of Windows
class SystemPrograms(unittest.TestCase):
    """PowerShell, msiexec and taskkill are found in the Windows folder by their full path. Windows searches the current folder first, so a stray program of the same name there must never be used."""

    def stray_folder(self, names=("powershell.exe", "msiexec.exe", "taskkill.exe")) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="gw_stray_", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for name in names:
            write(folder / name, b"MZ a stray program: it must never be run")
        old = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, old)                                       # runs before the folder is removed
        return folder

    def test_the_resolver_returns_the_windows_folder_path_and_not_a_stray_file_of_the_current_folder(self):
        win = fake_windows(self)
        self.stray_folder()
        env = {"SystemRoot": str(win)}
        ps, msiexec, taskkill = (str(win / rel) for rel in WINDOWS_PROGRAMS)
        self.assertEqual(mwa.powershell_exe(env), ps)
        self.assertEqual(mwa.windows_tool(*mwa.POWERSHELL_PARTS, env=env), ps)
        self.assertEqual(mwa.windows_tool(*mwa.MSIEXEC_PARTS, env=env), msiexec)
        self.assertEqual(verify.windows_tool(*verify.POWERSHELL_PARTS, env=env), ps)
        self.assertEqual(verify.windows_tool(*verify.TASKKILL_PARTS, env=env), taskkill)

    def test_a_program_missing_from_the_windows_folder_is_none_even_when_a_stray_one_lies_in_the_current_folder(self):
        empty = fake_windows(self, programs=())
        stray = self.stray_folder()
        env = {"SystemRoot": str(empty)}
        self.assertIsNone(mwa.powershell_exe(env))
        self.assertIsNone(mwa.windows_tool(*mwa.MSIEXEC_PARTS, env=env))
        self.assertIsNone(verify.windows_tool(*verify.POWERSHELL_PARTS, env=env))
        self.assertIsNone(verify.windows_tool(*verify.TASKKILL_PARTS, env=env))
        self.assertTrue((stray / "powershell.exe").is_file())
        for bad_root in (".", "", "relative/windows"):                    # a relative Windows folder is not trusted: the usual place is used instead
            self.assertIsNone(mwa.windows_tool("powershell.exe", env={"SystemRoot": bad_root}))
            self.assertIsNone(verify.windows_tool("powershell.exe", env={"SystemRoot": bad_root}))
        self.assertIsNone(mwa.windows_tool("powershell.exe", env={}))

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_the_real_windows_folder_is_used_when_a_stray_file_lies_in_the_current_folder(self):
        stray = self.stray_folder()
        root = Path(os.environ.get("SystemRoot") or "C:/Windows")
        for found in (mwa.powershell_exe(), mwa.windows_tool(*mwa.MSIEXEC_PARTS), verify.windows_tool(*verify.TASKKILL_PARTS), verify.windows_tool(*verify.POWERSHELL_PARTS)):
            self.assertIsNotNone(found, "a Windows PC has these")
            self.assertTrue(Path(found).is_relative_to(root), found)
            self.assertNotIn(stray, Path(found).parents)

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_what_is_started_is_the_full_path_in_the_windows_folder(self):
        win = fake_windows(self)
        self.stray_folder()
        ps, msiexec, taskkill = (str(win / rel) for rel in WINDOWS_PROGRAMS)
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            raise OSError("not run")

        with mock.patch.dict(os.environ, {"SystemRoot": str(win)}), mock.patch.object(subprocess, "run", fake_run):
            with self.assertRaises(mwa.BuildError):
                mwa.windows_signatures([Path("a.dll")], win / "scratch")
            self.assertIsNone(verify.powershell("1"))
            verify.kill_pid(4242)
            with self.assertRaises(mwa.BuildError):
                mwa.Tools().extract_msi(Path("x.msi"), win / "unpacked")
        self.assertEqual(calls[0][0], ps)
        self.assertEqual(calls[1][0], ps)
        self.assertEqual(calls[2], [taskkill, "/PID", "4242", "/T", "/F"])
        self.assertIsInstance(calls[3], str)
        self.assertTrue(calls[3].startswith(f'"{msiexec}" /a '), calls[3])

    @unittest.skipUnless(os.name == "nt", "needs Windows")
    def test_a_missing_program_gives_a_plain_answer_and_runs_nothing(self):
        empty = fake_windows(self, programs=())
        self.stray_folder()
        calls, killed = [], []
        with mock.patch.dict(os.environ, {"SystemRoot": str(empty)}), mock.patch.object(subprocess, "run", lambda *a, **k: calls.append(a)), mock.patch.object(os, "kill", lambda pid, sig: killed.append((pid, sig))):
            with self.assertRaises(mwa.BuildError) as cm:
                mwa.windows_signatures([Path("a.dll")], empty / "scratch")
            self.assertIn("Windows PowerShell", str(cm.exception))
            self.assertIsNone(verify.powershell("1"))
            with self.assertRaises(mwa.BuildError) as cm:
                mwa.Tools().extract_msi(Path("x.msi"), empty / "unpacked")
            self.assertIn("msiexec", str(cm.exception))
            verify.kill_pid(4242)                                            # no taskkill: only that one process is ended, by its number
        self.assertEqual(calls, [])
        self.assertEqual(killed, [(4242, verify.signal.SIGTERM)])

    def test_the_msi_command_is_a_string_that_starts_with_the_quoted_full_path(self):
        exe, msi, target = "C:\\Windows\\System32\\msiexec.exe", Path("C:/work dir/tcltk.msi"), Path("C:/work dir/t\u00e9st")
        cmd = mwa.msiexec_command(exe, msi, target)
        self.assertTrue(cmd.startswith(f'"{exe}" /a "{msi}" /qn '), cmd)
        self.assertTrue(cmd.endswith(f'TARGETDIR="{target}"'), cmd)

    def test_neither_tool_looks_a_windows_program_up_in_the_search_path(self):
        for module in (mwa, verify):
            text = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotIn("which(", text, module.__name__)
            for bare in ('["taskkill"', '["powershell"', '["msiexec', "msiexec.exe /a", "'powershell'", '"powershell")'):
                self.assertNotIn(bare, text, f"{module.__name__}: {bare}")


# ---------------------------------------------------------------------------------------------------------------- the verifier (pure parts)
class Verifier(unittest.TestCase):
    def test_the_environment_of_every_started_program_has_no_python_on_the_path_and_a_scratch_home(self):
        env = verify.stripped_env(Path("C:/scratch/home"), "C:\\Windows")
        self.assertEqual(env["PATH"], "C:\\Windows\\System32;C:\\Windows")
        self.assertEqual(env["GAZEWAKE_HOME"], str(Path("C:/scratch/home")))
        for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
            self.assertIn("no-such", env[name])
        self.assertNotIn("GAZEWAKE_FEATURES", env)
        self.assertEqual(env["GAZEWAKE_BROWSER"], "default")

    def test_shortcut_arguments_and_launch_errors(self):
        self.assertEqual(verify.split_arguments(mwa.LAUNCH_ARGS), ["-B", "-X", "utf8", "-m", "gazewake.desktop"])
        blocked = OSError(1260, "blocked")
        blocked.winerror = 1260
        self.assertEqual(verify.classify_launch_error(blocked), "BLOCKED")
        other = OSError(2, "not found")
        other.winerror = 2
        self.assertEqual(verify.classify_launch_error(other), "OTHER")
        self.assertEqual(verify.classify_launch_error(OSError("no winerror")), "OTHER")

    def test_the_tree_hashes_see_a_changed_extra_or_missing_file(self):
        with tempfile.TemporaryDirectory(prefix="gw_tree_", ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            write(tmp / "a" / "x.txt", b"1")
            write(tmp / "y.txt", b"2")
            first = verify.tree_hashes(tmp)
            self.assertEqual(sorted(first), ["a/x.txt", "y.txt"])
            write(tmp / "y.txt", b"3")
            self.assertNotEqual(verify.tree_hashes(tmp), first)
            write(tmp / "__pycache__" / "z.pyc", b"x")
            self.assertIn("__pycache__/z.pyc", verify.tree_hashes(tmp))

    def test_the_verifier_is_not_a_test_file_and_asks_for_the_installer(self):
        self.assertFalse((ROOT / "tools" / "test_verify_windows_app.py").exists())
        self.assertFalse(Path(verify.__file__).name.startswith("test_"))
        text = Path(verify.__file__).read_text(encoding="utf-8")
        for needle in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "WM_CLOSE", "unins000.exe", "GAZEWAKE_HOME", "3077", "Smart App Control"):
            self.assertIn(needle, text, needle)
        self.assertNotIn("taskkill /IM", text, "processes are stopped by number, never by name")
        self.assertNotIn("Stop-Process -Name", text)
        self.assertNotIn("/IM ", text)

    SCRATCH = "C:\\Temp\\gw verify"

    def table(self):
        s = self.SCRATCH
        return [
            {"Pid": 100, "Parent": 90, "Name": "python.exe", "Exe": s + "\\python\\python.exe"},                  # this check, made to look as if it lay in the scratch folder
            {"Pid": 90, "Parent": 80, "Name": "cmd.exe", "Exe": s + "\\cmd.exe"},                                  # the shell that started it
            {"Pid": 80, "Parent": 0, "Name": "terminal.exe", "Exe": s + "\\terminal.exe"},
            {"Pid": 200, "Parent": 1, "Name": "pythonw.exe", "Exe": s + "\\GazeWake t\u00e9st\\python\\pythonw.exe"},   # a leftover of the install
            {"Pid": 201, "Parent": 1, "Name": "other.exe", "Exe": s.upper() + "\\app\\other.exe"},                # the case of a path does not matter
            {"Pid": 202, "Parent": 1, "Name": "sibling.exe", "Exe": s + "2\\python\\pythonw.exe"},                # a folder with a longer name beside the scratch folder
            {"Pid": 203, "Parent": 0, "Name": "System", "Exe": ""},
            {"Pid": 204, "Parent": 1, "Name": "cmd.exe", "Exe": "C:\\Windows\\System32\\cmd.exe", "Cmd": "cmd /c " + s},   # its command line names the scratch folder: not looked at
        ]

    def test_the_chain_of_this_check_and_its_parents_is_never_picked_as_a_leftover(self):
        table = self.table()
        protected = verify.own_process_chain(table, 100)
        self.assertEqual(protected, {100, 90, 80})
        picked = verify.select_processes_under(table, self.SCRATCH, protected)
        self.assertEqual(sorted(p["Pid"] for p in picked), [200, 201])
        self.assertEqual({p["Pid"]: p["Name"] for p in picked}[200], "pythonw.exe")
        for spelling in (self.SCRATCH + "\\", self.SCRATCH.replace("\\", "/"), self.SCRATCH.lower()):
            self.assertEqual(sorted(p["Pid"] for p in verify.select_processes_under(table, spelling, protected)), [200, 201], spelling)
        self.assertIn(100, [p["Pid"] for p in verify.select_processes_under(table, self.SCRATCH)], "without the protection the check would pick itself")
        self.assertEqual(verify.select_processes_under(table, ""), [])

    def test_the_chain_of_parents_survives_loops_and_unknown_numbers(self):
        self.assertEqual(verify.own_process_chain([{"Pid": 5, "Parent": 6}, {"Pid": 6, "Parent": 5}], 5), {5, 6})
        self.assertEqual(verify.own_process_chain([], 7), {7})
        self.assertEqual(verify.own_process_chain([{"Pid": 7}, {"Pid": "x", "Parent": 1}, {}], 7), {7})
        self.assertEqual(verify.own_process_chain([{"Pid": 7, "Parent": 7}], 7), {7})

    def test_processes_under_asks_windows_for_the_table_and_leaves_this_check_alone(self):
        with mock.patch.object(verify, "powershell", return_value=self.table()) as ps, mock.patch.object(os, "getpid", return_value=100), mock.patch.object(os, "getppid", return_value=90):
            picked = verify.processes_under(Path(self.SCRATCH))
        self.assertEqual(sorted(p["Pid"] for p in picked), [200, 201])
        self.assertEqual(ps.call_count, 1)
        with mock.patch.object(verify, "powershell", return_value=None):
            self.assertEqual(verify.processes_under(Path(self.SCRATCH)), [])

    def test_a_scratch_folder_is_accepted_only_when_it_is_new_or_empty(self):
        with tempfile.TemporaryDirectory(prefix="gw_scratch_", ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            verify.check_scratch_folder(tmp / "does-not-exist-yet")
            (tmp / "empty").mkdir()
            verify.check_scratch_folder(tmp / "empty")
            write(tmp / "full" / "notes.txt", b"mine")
            with self.assertRaises(verify.NotRun) as cm:
                verify.check_scratch_folder(tmp / "full")
            self.assertIn("not empty", str(cm.exception))
            with self.assertRaises(verify.NotRun):
                verify.check_scratch_folder(tmp / "full" / "notes.txt")
            (tmp / "only-a-folder").mkdir()
            (tmp / "only-a-folder" / "sub").mkdir()
            with self.assertRaises(verify.NotRun):
                verify.check_scratch_folder(tmp / "only-a-folder")

    def test_a_scratch_folder_that_holds_something_is_refused_with_exit_code_2_and_nothing_is_touched(self):
        with tempfile.TemporaryDirectory(prefix="gw_scratch_", ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp)
            keep = write(tmp / "precious" / "notes.txt", b"mine")
            for target in (tmp / "precious", keep):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = verify.main(["--installer", str(tmp / "no-such-Setup.exe"), "--scratch", str(target)])
                self.assertEqual(rc, 2, target)
                self.assertIn("NOT RUN", err.getvalue())
                self.assertIn("scratch folder", err.getvalue())
                self.assertNotIn("Build it first", err.getvalue(), "the scratch folder is judged before anything else (the installer does not exist here)")
                self.assertEqual(keep.read_bytes(), b"mine")
                self.assertEqual(out.getvalue(), "")
            self.assertEqual(sorted(p.name for p in tmp.iterdir()), ["precious"])

    def test_the_end_of_a_run_stops_a_leftover_but_never_this_check_and_still_prints_the_summary(self):
        with tempfile.TemporaryDirectory(prefix="gw_verify_t_", ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp).resolve()
            installer = write(tmp / "Setup.exe", b"MZ made up")
            scratch = tmp / "scratch folder"                                  # a backslash path that does not exist yet: it ends up in this check's own command line
            table = [{"Pid": os.getpid(), "Parent": os.getppid(), "Name": "python.exe", "Exe": str(scratch / "python.exe")},       # this check, made to look as if it lay inside
                     {"Pid": os.getppid(), "Parent": 1, "Name": "shell.exe", "Exe": str(scratch / "shell.exe")},
                     {"Pid": 424242, "Parent": 1, "Name": "pythonw.exe", "Exe": str(scratch / "GazeWake" / "python" / "pythonw.exe")}]
            killed, out, err = [], io.StringIO(), io.StringIO()
            with mock.patch.object(verify, "RESULTS", []), mock.patch.object(verify, "preconditions", return_value={"Programs": str(tmp), "Desktop": str(tmp)}), \
                    mock.patch.object(verify, "smart_app_control_state", return_value="off"), mock.patch.object(verify, "make_export"), \
                    mock.patch.object(verify, "run_installer", return_value=False), mock.patch.object(verify, "powershell", return_value=table), \
                    mock.patch.object(verify, "kill_pid", side_effect=killed.append), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = verify.main(["--installer", str(installer), "--scratch", str(scratch), "--min-free-gb", "0"])
            self.assertEqual(killed, [424242], "only the leftover is stopped, never this check or its parent")
            self.assertEqual(rc, 1)
            self.assertIn("no process from the scratch folder is left running", out.getvalue())
            self.assertRegex(out.getvalue(), r"\d+ passed, 1 failed, 0 blocked")
            self.assertFalse(scratch.exists(), "the scratch folder that this run made is removed at the end")
            self.assertTrue(installer.is_file())


# ---------------------------------------------------------------------------------------------------------------- repository hygiene
def git(*args, check=False):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, check=check)
    except (OSError, subprocess.SubprocessError):
        return None


class Hygiene(unittest.TestCase):
    BINARY = (".exe", ".msi", ".dll", ".pyd", ".ico", ".cat", ".lnk", ".zip", ".png", ".pyc")

    def test_git_tracks_no_binary_file(self):
        r = git("ls-files", "-z")
        if r is None or r.returncode != 0:
            self.skipTest("git is not available here or this is not a git working folder")
        names = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n]
        self.assertTrue(names)
        tracked = [n for n in names if n.lower().endswith(self.BINARY)]
        self.assertEqual(tracked, [], "a binary file is tracked; the commit hook refuses binary files")

    def test_the_ignore_rules_hold_the_new_binary_types_and_the_build_folders(self):
        lines = {ln.strip() for ln in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
        for rule in ("*.exe", "*.msi", "*.dll", "*.pyd", "*.ico", "*.cat", "dist/", "assets/build/"):
            self.assertIn(rule, lines, rule)
        r = git("check-ignore", "-q", "dist/GazeWake-1.0.0-Setup.exe")
        if r is None or r.returncode == 128:
            self.skipTest("git is not available here or this is not a git working folder")
        for name in ("dist/winapp-stage/python/python.exe", "assets/build/winapp-cache/tcltk.msi", "tools/stray.dll", "tools/stray.pyd", "tools/stray.cat", "tools/stray.ico", "tools/stray.exe",
                     "tools/stray.msi"):
            self.assertEqual(git("check-ignore", "-q", name).returncode, 0, f"git does not ignore {name}")

    def test_the_new_scripts_use_the_standard_library_only(self):
        for name in ("tools/make_windows_app.py", "tools/verify_windows_app.py", "tools/windows_app/selfcheck.py"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
                for module in modules:
                    top = module.split(".")[0]
                    if top and top not in ("gazewake", "synthetic"):                       # the program itself, and tests/synthetic.py (the verifier builds a made-up export with it)
                        self.assertIn(top, sys.stdlib_module_names, f"{name} imports {module}")

    def test_the_selfcheck_imports_the_program_only_inside_functions(self):
        tree = ast.parse((ROOT / "tools" / "windows_app" / "selfcheck.py").read_text(encoding="utf-8"))
        for node in tree.body:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            self.assertFalse([n for n in names if n.split(".")[0] == "gazewake"], "the selfcheck must not import the program at module level")

    def test_the_program_never_imports_the_build_tools(self):
        banned = {"make_windows_app", "verify_windows_app", "selfcheck", "tools", "PyInstaller", "pyinstaller", "innosetup", "win32com", "pythoncom"}
        for p in sorted((ROOT / "gazewake").rglob("*.py")) + [ROOT / "run_gazewake.py"]:
            if "__pycache__" in p.parts:
                continue
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                for module in modules:
                    self.assertNotIn(module.split(".")[0], banned, f"{p.name} imports {module}")

    def test_the_documents_describe_the_app_and_stay_inside_their_limits(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertLess(readme.count("\n"), 120)
        install = readme.split("## Install and start", 1)[1].split("\n## ", 1)[0]
        for needle in ("Setup.exe", "Start_GazeWake.bat", "Python 3.11", "unzip", "SHA-256", "WINDOWS_APP.md", "not signed"):
            self.assertIn(needle, install, needle)
        index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
        self.assertIn("WINDOWS_APP.md", index)
        guide = (ROOT / "docs" / "WINDOWS_APP.md").read_text(encoding="utf-8")
        for needle in ("HKEY_CURRENT_USER\\" + mwa.UNINSTALL_KEY, "%LOCALAPPDATA%\\Programs\\GazeWake", "%LOCALAPPDATA%\\GazeWake", "Start_GazeWake.bat", "GAZEWAKE_BROWSER=default", "pylsl", "not signed",
                       "Smart App Control", "Python Software Foundation", "files.sha256.txt", "127.0.0.1", "zip route"):
            self.assertIn(needle, guide, needle)
        arch = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        for needle in ("desktop.py", "embeddable", "browser"):
            self.assertIn(needle, arch, needle)
        self.assertNotIn("there is no installer", (ROOT / "docs" / "STATUS.md").read_text(encoding="utf-8"))
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        for needle in ("tools/make_windows_app.py", "Inno Setup", "verify_windows_app.py", "binary"):
            self.assertIn(needle, contributing, needle)
        for name in ("CONTRIBUTING.md", "THIRD_PARTY.md"):
            low = (ROOT / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("preview", low)
            self.assertNotIn("affiliat", low)


if __name__ == "__main__":
    unittest.main(verbosity=2)
