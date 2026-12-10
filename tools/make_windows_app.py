"""Build the GazeWake Windows installer: dist/GazeWake-<version>-Setup.exe (one file; no Python needed on the PC that installs it).

    python -I -B -X utf8 tools/make_windows_app.py                     # check, stage and compile the installer into dist/
    python -I -B -X utf8 tools/make_windows_app.py --plan              # show what would go in and which files are downloaded; downloads nothing
    python -I -B -X utf8 tools/make_windows_app.py --stage-only        # stop before the compile: dist/winapp-stage/ holds the app as it would be installed
    python -I -B -X utf8 tools/make_windows_app.py --offline           # never download: use only what is in the cache
    python -I -B -X utf8 tools/make_windows_app.py --iscc PATH         # the ISCC.exe of Inno Setup 7 (else: environment variable ISCC, else the usual places)
    python -I -B -X utf8 tools/make_windows_app.py --out FOLDER --cache FOLDER --root FOLDER

What the installer holds (details: docs/WINDOWS_APP.md): the signed embeddable CPython of python.org, the Tcl/Tk pieces from python.org's own tcltk.msi (so that the
small GazeWake window works), the unchanged GazeWake program (the files of the release zip without Start_GazeWake.bat, the hand-over guide and the README, plus
docs/WINDOWS_APP.md), the licence texts of what is bundled and the icon. This tool builds NO program of its own: every .exe, .dll and .pyd in the installer was built and
signed by the Python Software Foundation or by Microsoft, and the build checks that. Only Setup.exe (and the uninstaller that Inno writes) is unsigned, unless the owner
hands in a signing command (--sign-command or the environment variable GAZEWAKE_SIGN_COMMAND: it is only passed to Inno Setup, never run by this tool).

Standard library only. It drives dev-time tools (Windows PowerShell for the signature check, msiexec for the unpack, Inno Setup 7 for the compile); none of them is imported by
gazewake/ and none is a dependency of the program. PowerShell and msiexec are started by their full path in the Windows folder, never found through PATH or the current folder
(Windows looks in the current folder first). It downloads only over HTTPS and only the pinned files below, and checks the size and the SHA-256 of every one; every later step
(signature check, unpack, licence texts) works on a copy that was checked after it was copied, so a change of the cache file after the check changes nothing. It writes only into
dist/ (or --out), into the cache (assets/build/winapp-cache, git-ignored) and into a scratch folder (assets/build/winapp-work, removed at the end: it holds those copies, the
unpacked msi and the small files of the signature checks).
The data check of tools/check_staged.py (the same one the commit hook and tools/make_release.py run) is applied to every text file that goes in; recordings, databases,
features.txt, live.json, local_blocklist files and the like stop the build. A binary stays out of git: nothing here is ever committed.
Exit code 0 = built, 1 = refused (nothing was written into the output folder), 2 = bad command line."""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Iterable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# ------------------------------------------------------------------------------------------------------------------------------ the one block of constants
# tests/test_windows_app.py checks tools/windows_app/gazewake.iss and the documents against these. Builder A's gazewake/desktop.py uses the same names.
APP_NAME = "GazeWake"
APP_ID = "GazeWake.Windows.App"                                              # a plain string, not a GUID (rule 8 of the data check); Inno names the uninstall entry "<AppId>_is1"
UNINSTALL_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + APP_ID + "_is1"      # below HKEY_CURRENT_USER
AUMID = "GazeWake.Viewer"                                                    # the Windows application id of the window and of the shortcuts
MUTEX = "GazeWakeApp"                                                        # held by the running app; Setup refuses to run over it
WINDOW_TITLE = "GazeWake"                                                    # the title of the control window
WINDOW_CLASS = "TkTopLevel"                                                  # the Windows class of a Tk main window
LAUNCH_ARGS = "-B -X utf8 -m gazewake.desktop"                               # what the shortcuts hand to pythonw.exe
CHOOSE_ARGS = LAUNCH_ARGS + " --choose-folder"
ICON_NAME = "GazeWake.ico"
HOME_FOLDER_NAME = "GazeWake"                                                # the notes folder in %LOCALAPPDATA%: never touched by the installer or the uninstaller
DELETE_FOLDERS = ("app", "python")                                           # the only two folders the installer and the uninstaller delete inside the install folder
PY_VERSION = "3.13.17"
PY_TAG = "313"                                                               # python313.dll, python313.zip, python313._pth
TCLTK_VERSION = "8.6.15"
INNO_VERSION = "7.1.1"
ISS_FILE = HERE / "windows_app" / "gazewake.iss"
SELFCHECK_FILE = HERE / "windows_app" / "selfcheck.py"
STAGE_NAME = "winapp-stage"
APP_DROPPED = ("Start_GazeWake.bat", "docs/HAND_OVER.md", "README.md")        # files of the release zip that do not go into the app (they describe the zip route)
APP_DOC = "docs/WINDOWS_APP.md"                                               # the one document that goes in besides the two guides of the zip
SETUP_NAME = "GazeWake-{version}-Setup.exe"
PTH_NAME = f"python{PY_TAG}._pth"
# Isolated mode without -E or -I: the zip of the standard library, the folder of python.exe (for tkinter and the .pyd files), and the program folder ..\app (relative to the ._pth file).
PTH_TEXT = f"python{PY_TAG}.zip\r\n.\r\n..\\app\r\n"


class BuildError(Exception):
    """The installer was not built. The message is plain words and says what to do."""


# ------------------------------------------------------------------------------------------------------------------------------ pinned inputs
@dataclasses.dataclass(frozen=True)
class Pin:
    key: str
    file: str            # the name in the cache
    url: str             # https only
    size: int
    sha256: str
    what: str
    signer_cn: str | None = None     # an Authenticode signature by this publisher is also required (the file is a Windows installer package)


_PY_FTP = f"https://www.python.org/ftp/python/{PY_VERSION}"
PINS: dict[str, Pin] = {p.key: p for p in (
    Pin("embed", f"python-{PY_VERSION}-embed-amd64.zip", f"{_PY_FTP}/python-{PY_VERSION}-embed-amd64.zip", 11441267,
        "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
        "the embeddable CPython of python.org (hash compared with the release page by hand)"),
    Pin("tcltk", "tcltk.msi", f"{_PY_FTP}/amd64/tcltk.msi", 3293184,
        "ae3e5f9dd998b36d14655cd3444d0af906c1849c60aee40994eeb1e460a3cabf",
        "the Tcl/Tk pieces of python.org (no published hash was compared: pinned on first fetch, and its signature by the Python Software Foundation is required)",
        signer_cn="Python Software Foundation"),
    Pin("cpython-license", "cpython-license.rst", f"https://raw.githubusercontent.com/python/cpython/v{PY_VERSION}/Doc/license.rst", 58181,
        "952ac05720d7f1dcb63589b35eb0931b1442eb250230a4ad31198eddf0ad6abc", "CPython's list of the licences of the software incorporated into it (tag v" + PY_VERSION + ")"),
    Pin("crt-license", "crtlicense.txt", f"https://raw.githubusercontent.com/python/cpython/v{PY_VERSION}/PC/crtlicense.txt", 1738,
        "3c71b3ae243121f6f227374cd1ef7c59ed07b1969b330d0e947f91a3a1b3fd73", "the conditions of the Microsoft runtime in Windows builds of CPython (tag v" + PY_VERSION + ")"),
    Pin("tcl-license", "tcl-license.terms", f"https://raw.githubusercontent.com/tcltk/tcl/core-{TCLTK_VERSION.replace('.', '-')}/license.terms", 2255,
        "c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16", "the Tcl licence (tag core-" + TCLTK_VERSION.replace(".", "-") + ")"),
    Pin("tk-license", "tk-license.terms", f"https://raw.githubusercontent.com/tcltk/tk/core-{TCLTK_VERSION.replace('.', '-')}/license.terms", 2267,
        "2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198", "the Tk licence (tag core-" + TCLTK_VERSION.replace(".", "-") + "); the msi holds the same text"),
)}
# Inno Setup is NOT installed by this tool: the build only finds ISCC.exe. This is what to get, and how to check it.
INNO_PIN = Pin("inno", f"innosetup-{INNO_VERSION}-x64.exe", f"https://github.com/jrsoftware/issrc/releases/download/is-{INNO_VERSION.replace('.', '_')}/innosetup-{INNO_VERSION}-x64.exe",
               14336568, "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0", "the Inno Setup 7 installer (the official release of the project; matches the digest GitHub shows)")
INNO_LICENSE_SHA256 = "2e5346868c2a18434489824e11d65c3031620f792fefc415d05f19cd441abf5c"     # license.txt next to ISCC.exe in Inno Setup 7.1.1 (CRLF); a new text must be read before it is pinned
# Who may have signed what (exact common name AND organisation; compared after the Windows signature check says Valid).
BINARY_SIGNERS = (("Python Software Foundation", "Python Software Foundation"), ("Microsoft Windows", "Microsoft Corporation"), ("Microsoft Corporation", "Microsoft Corporation"))
TOOL_SIGNERS = (("Pyrsys B.V.", "Pyrsys B.V."),)                                 # the publisher of Inno Setup's own programs, as seen on ISCC.exe of 7.1.1 (not a claim about who they are)
SIGNED_SUFFIXES = {".exe", ".dll", ".pyd"}                                        # every one of these in the stage must carry a valid signature by BINARY_SIGNERS
BINARY_SUFFIXES = SIGNED_SUFFIXES | {".cat", ".msi", ".zip", ".ico", ".lib", ".sys", ".ocx", ".bin", ".so", ".obj"}     # every one of these must belong to a component of COMPONENTS below


# ------------------------------------------------------------------------------------------------------------------------------ components and licences
@dataclasses.dataclass(frozen=True)
class Component:
    key: str
    name: str
    version: str
    licence: str                      # the name of the licence
    texts: tuple[str, ...]            # the files in licenses/ that hold its text ("" when the licence needs no text)
    note: str = ""


LICENSE_FILES = {                      # name in the installed licenses/ folder -> (what it is, where the text comes from)
    "python-LICENSE.txt": "the LICENSE.txt of the embeddable CPython (PSF licence and the texts of bzip2, libffi and OpenSSL's Apache licence)",
    "cpython-incorporated-software.txt": "CPython's list of incorporated software with its licences (expat, zlib, libmpdec and others)",
    "microsoft-crt-license.txt": "the conditions of the Microsoft runtime",
    "tcl-license.txt": "the Tcl licence",
    "tk-license.txt": "the Tk licence",
    "inno-setup-license.txt": "the Inno Setup licence (Setup.exe and the uninstaller hold Inno Setup code)",
}
COMPONENTS: dict[str, Component] = {c.key: c for c in (
    Component("cpython", "CPython", PY_VERSION, "Python Software Foundation License 2.0", ("python-LICENSE.txt", "cpython-incorporated-software.txt"), "the interpreter and its standard library (python.exe, pythonw.exe, python313.dll, the .pyd files, tkinter)"),
    Component("openssl", "OpenSSL", "the build inside CPython " + PY_VERSION, "Apache-2.0", ("python-LICENSE.txt",), "libcrypto-3.dll, libssl-3.dll and the _ssl and _hashlib modules"),
    Component("libffi", "libffi", "the build inside CPython " + PY_VERSION, "MIT", ("python-LICENSE.txt",), "libffi-8.dll and the _ctypes module"),
    Component("bzip2", "bzip2", "the build inside CPython " + PY_VERSION, "bzip2 licence (BSD-style)", ("python-LICENSE.txt",), "the _bz2 module"),
    Component("xz", "xz / liblzma", "the build inside CPython " + PY_VERSION, "public domain", (), "the _lzma module; the code is in the public domain, so there is no text to ship"),
    Component("mpdecimal", "mpdecimal (libmpdec)", "the build inside CPython " + PY_VERSION, "BSD-2-Clause", ("cpython-incorporated-software.txt",), "the _decimal module"),
    Component("sqlite", "SQLite", "the build inside CPython " + PY_VERSION, "public domain", (), "sqlite3.dll and the _sqlite3 module; the code is in the public domain, so there is no text to ship"),
    Component("expat", "Expat", "the build inside CPython " + PY_VERSION, "MIT", ("cpython-incorporated-software.txt",), "the pyexpat and _elementtree modules"),
    Component("zlib", "zlib", "the build inside the Tcl/Tk pieces", "zlib licence", ("cpython-incorporated-software.txt",), "zlib1.dll next to the Tcl and Tk libraries"),
    Component("tcl", "Tcl", TCLTK_VERSION, "Tcl licence (BSD-style)", ("tcl-license.txt",), "tcl86t.dll, the registry and dde packages and the Tcl script library"),
    Component("tk", "Tk", TCLTK_VERSION, "Tcl licence (BSD-style)", ("tk-license.txt",), "tk86t.dll and the Tk script library"),
    Component("msvcrt", "Microsoft Visual C++ runtime", "the files of the python.org build", "Microsoft distributable code (conditions in the Python licence text)", ("python-LICENSE.txt", "microsoft-crt-license.txt"), "vcruntime140.dll and vcruntime140_1.dll"),
    Component("inno", "Inno Setup", INNO_VERSION, "Inno Setup License", ("inno-setup-license.txt",), "the code of Setup.exe and of the uninstaller (the tool is not part of the installed app)"),
    Component("gazewake", "GazeWake", "", "MIT", (), "the program, its icon and its documents: the licence is the file LICENSE next to the program"),
)}
_EXACT_BINARIES = {                    # name below python/ (lower case) -> component; an executable that is not named here stops the build
    "cpython": ["python.exe", "pythonw.exe", f"python{PY_TAG}.dll", "python3.dll", "python.cat", f"python{PY_TAG}.zip", "_asyncio.pyd", "_multiprocessing.pyd", "_overlapped.pyd", "_queue.pyd",
                "_socket.pyd", "_uuid.pyd", "_wmi.pyd", "_zoneinfo.pyd", "select.pyd", "unicodedata.pyd", "winsound.pyd", "_tkinter.pyd"],
    "openssl": ["libcrypto-3.dll", "libssl-3.dll", "_ssl.pyd", "_hashlib.pyd"],
    "libffi": ["libffi-8.dll", "_ctypes.pyd"],
    "bzip2": ["_bz2.pyd"],
    "xz": ["_lzma.pyd"],
    "mpdecimal": ["_decimal.pyd"],
    "sqlite": ["sqlite3.dll", "_sqlite3.pyd"],
    "expat": ["pyexpat.pyd", "_elementtree.pyd"],
    "zlib": ["zlib1.dll"],
    "tcl": ["tcl86t.dll", "tcl/dde1.4/tcldde14.dll", "tcl/reg1.3/tclreg13.dll"],
    "tk": ["tk86t.dll"],
    "msvcrt": ["vcruntime140.dll", "vcruntime140_1.dll"],
}
BINARY_COMPONENT = {name: key for key, names in _EXACT_BINARIES.items() for name in names}


def component_of(rel: str) -> str | None:
    """The component (a key of COMPONENTS) that a file of the stage belongs to, or None when it belongs to none. `rel` is the name inside the stage: python/..., app/..., licenses/..., GazeWake.ico."""
    low = rel.lower().replace("\\", "/")
    if low.startswith("app/") or low == ICON_NAME.lower():
        return "gazewake"
    if low.startswith("licenses/"):
        return "gazewake"
    if not low.startswith("python/"):
        return None
    inner = low[len("python/"):]
    if inner in BINARY_COMPONENT:
        return BINARY_COMPONENT[inner]
    if inner.startswith("tcl/tk8.6/"):
        return "tk"
    if inner.startswith("tcl/"):
        return "tcl"
    if inner.startswith("tkinter/") or inner in ("license.txt", PTH_NAME.lower()):
        return "cpython"
    return None


def unmapped_binaries(rels: Iterable[str]) -> list[str]:
    """The files of the stage with a binary type (executable, library, catalogue, archive, icon) that belong to no component: a bundled binary with no licence entry stops the build."""
    return sorted(r for r in rels if Path(r).suffix.lower() in BINARY_SUFFIXES and component_of(r) is None)


def licence_files_needed() -> list[str]:
    return sorted({t for c in COMPONENTS.values() for t in c.texts})


# ------------------------------------------------------------------------------------------------------------------------------ small helpers
def load_module(path: Path, name: str):
    """A script of this folder, loaded by path (under python -I the tools folder is not importable)."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None or not path.is_file():
        raise BuildError(f"{path.name} is missing from the tools folder, so the installer is not built.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def release_module():
    return load_module(HERE / "make_release.py", "gazewake_make_release_for_app")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def short_problems(problems: list[str], limit: int = 30) -> str:
    shown = "\n".join("  - " + p for p in problems[:limit])
    return shown + (f"\n  ... and {len(problems) - limit} more" if len(problems) > limit else "")


def safe_member_name(name: str) -> str:
    """The name of a member of a zip, checked: no absolute path, no drive, no colon anywhere (on NTFS 'file:stream' names a hidden data stream), no '..', no backslash tricks.
    Returns it with forward slashes, without a trailing slash."""
    clean = name.replace("\\", "/")
    parts = clean.split("/")
    if clean.startswith("/") or ":" in clean or ".." in parts or "\x00" in clean:
        raise BuildError(f"The archive holds a file with an unsafe name ({name!r}). Nothing was unpacked.")
    return clean.rstrip("/")


# ------------------------------------------------------------------------------------------------------------------------------ downloads
def verify_file(path: Path, pin: Pin) -> bool:
    return path.is_file() and path.stat().st_size == pin.size and sha256_file(path) == pin.sha256


def default_open(url: str):
    return urllib.request.urlopen(url, timeout=90)          # no User-Agent of ours: the default of urllib says nothing about this project


def fetch(pin: Pin, cache: Path, offline: bool = False, opener: Callable = default_open, log: Callable[[str], None] = print) -> Path:
    """The pinned file in the cache folder: reused when its size and SHA-256 are right, else downloaded (HTTPS only) and checked before it is kept."""
    target = cache / pin.file
    if verify_file(target, pin):
        return target
    if target.exists():
        if offline:
            raise BuildError(f"{pin.file} in the cache does not match its pinned SHA-256, and --offline forbids a new download. Delete it ({target}) and run once without --offline.")
        log(f"  {pin.file}: the copy in the cache does not match the pinned SHA-256; it is replaced.")
        target.unlink()
    if offline:
        raise BuildError(f"{pin.file} is not in the cache ({cache}), and --offline forbids a download. Run once without --offline, or put the file there by hand "
                         f"(its SHA-256 must be {pin.sha256}).")
    if not pin.url.startswith("https://"):
        raise BuildError(f"{pin.file}: the address is not HTTPS, so it is not downloaded.")
    log(f"  downloading {pin.file} ({pin.size / 1e6:.1f} MB) from {pin.url.split('/')[2]} ...")
    part = cache / f".{pin.file}.partial"
    try:
        cache.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        total = 0
        with opener(pin.url) as resp:
            final = getattr(resp, "geturl", lambda: pin.url)()
            if not str(final).startswith("https://"):
                raise BuildError(f"{pin.file}: the download was sent on to an address that is not HTTPS. Nothing was kept.")
            with open(part, "wb") as out:
                for chunk in iter(lambda: resp.read(1 << 20), b""):
                    total += len(chunk)
                    if total > pin.size:
                        raise BuildError(f"{pin.file}: the download is larger than the pinned {pin.size} bytes. Nothing was kept.")
                    h.update(chunk)
                    out.write(chunk)
        if total != pin.size or h.hexdigest() != pin.sha256:
            raise BuildError(f"{pin.file}: the download does not match its pinned size and SHA-256 (got {total} bytes, {h.hexdigest()}). Nothing was kept. "
                             "If python.org or the other site changed the file on purpose, a person must check it and update the pin in tools/make_windows_app.py.")
        os.replace(part, target)
    except (OSError, urllib.error.URLError) as e:
        raise BuildError(f"{pin.file} could not be downloaded ({e.__class__.__name__}). Is the PC online? You can put the file into {cache} by hand (its SHA-256 must be {pin.sha256}).") from None
    finally:
        with contextlib.suppress(OSError):
            part.unlink()
    return target


def verified_copy(cached: Path, pin: Pin, folder: Path) -> Path:
    """A copy of the cache file in `folder` (same file name) that was checked against the pin AFTER it was copied. The signature check, msiexec, the unzip and the licence texts open the
    copy and never the cache file, so a change of the cache file after this check changes nothing that is staged."""
    folder.mkdir(parents=True, exist_ok=True)
    copy = folder / pin.file
    try:
        shutil.copyfile(cached, copy)
    except OSError as e:
        raise BuildError(f"{pin.file} could not be copied out of the cache ({e.__class__.__name__}). Nothing was staged.") from None
    if not verify_file(copy, pin):
        with contextlib.suppress(OSError):
            copy.unlink()
        raise BuildError(f"{pin.file} in the cache changed after it was checked: its copy does not match the pinned size and SHA-256. Nothing was staged. "
                         f"Delete it ({cached}) and run again.")
    return copy


# ------------------------------------------------------------------------------------------------------------------------------ signatures (Windows PowerShell, built in)
POWERSHELL_SCRIPT = (
    "$ErrorActionPreference = 'Stop'\n"
    "$list = [System.IO.File]::ReadAllLines($env:GW_SIGLIST, [System.Text.Encoding]::UTF8)\n"
    "$out = @()\n"
    "for ($i = 0; $i -lt $list.Count; $i++) {\n"
    "  $s = Get-AuthenticodeSignature -LiteralPath $list[$i]\n"
    "  $subject = ''\n"
    "  if ($s.SignerCertificate) { $subject = $s.SignerCertificate.Subject }\n"
    "  $out += [pscustomobject]@{ Index = $i; Status = [string]$s.Status; Subject = $subject }\n"
    "}\n"
    "$json = ConvertTo-Json -InputObject @($out) -Compress\n"
    "[System.IO.File]::WriteAllText($env:GW_SIGOUT, $json, (New-Object System.Text.UTF8Encoding($false)))\n"
)


@dataclasses.dataclass(frozen=True)
class Signature:
    path: str
    status: str
    subject: str


def parse_dn(subject: str) -> list[tuple[str, str]]:
    """The parts of a certificate subject such as 'CN=Name, O="Firm, Inc", C=US' as (KEY, value) pairs (quoted values may hold commas)."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(subject)
    while i < n:
        while i < n and subject[i] in ", ":
            i += 1
        j = subject.find("=", i)
        if j < 0:
            break
        key = subject[i:j].strip()
        i = j + 1
        if i < n and subject[i] == '"':
            i += 1
            chars: list[str] = []
            while i < n:
                if subject[i] == '"':
                    if i + 1 < n and subject[i + 1] == '"':
                        chars.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                chars.append(subject[i])
                i += 1
            value = "".join(chars)
            while i < n and subject[i] != ",":
                i += 1
        else:
            k = i
            while k < n and subject[k] != ",":
                k += 1
            value, i = subject[i:k].strip(), k
        out.append((key.upper(), value))
    return out


def signer_ok(subject: str, allowed: Iterable[tuple[str, str]]) -> bool:
    """True when the exact common name AND organisation of the certificate subject is one of `allowed` (a name that merely contains the words does not count)."""
    pairs = parse_dn(subject)
    cn = next((v for k, v in pairs if k == "CN"), None)
    org = next((v for k, v in pairs if k == "O"), None)
    return (cn, org) in set(allowed)


def parse_signatures(text: str, paths: list[str]) -> list[Signature]:
    """The answer of POWERSHELL_SCRIPT (a JSON list of Index / Status / Subject) as Signature objects in the order of `paths`. Raises BuildError for an answer that cannot be read or is incomplete."""
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except ValueError:
        raise BuildError("The Windows signature check gave an answer that cannot be read, so the signatures could not be checked.") from None
    if isinstance(data, dict):
        data = [data]
    by_index: dict[int, dict] = {}
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and isinstance(item.get("Index"), int):
            by_index[item["Index"]] = item
    if sorted(by_index) != list(range(len(paths))):
        raise BuildError(f"The Windows signature check answered for {len(by_index)} of {len(paths)} files, so the signatures could not be checked.")
    return [Signature(paths[i], str(by_index[i].get("Status") or ""), str(by_index[i].get("Subject") or "")) for i in range(len(paths))]


def signature_problems(sigs: list[Signature], allowed: Iterable[tuple[str, str]] = BINARY_SIGNERS) -> list[str]:
    allowed = tuple(allowed)
    problems = []
    for s in sigs:
        if s.status != "Valid":
            problems.append(f"{s.path}: the Windows signature check says {s.status or 'nothing'}, not Valid (every program file in the app must be signed by the Python Software Foundation or Microsoft)")
        elif not signer_ok(s.subject, allowed):
            problems.append(f"{s.path}: signed by someone who is not on the list of publishers ({s.subject.split(',')[0]})")
    return problems


def pin_signers(pin: Pin) -> tuple[tuple[str, str], ...]:
    """Who may have signed this pinned file: the entries of BINARY_SIGNERS whose common name is the pin's signer_cn (for tcltk.msi: the Python Software Foundation only, not Microsoft).
    A pin that names no signer allows nobody; it never falls back to the wider list."""
    if not pin.signer_cn:
        return ()
    return tuple(s for s in BINARY_SIGNERS if s[0] == pin.signer_cn)


POWERSHELL_PARTS = ("System32", "WindowsPowerShell", "v1.0", "powershell.exe")
MSIEXEC_PARTS = ("System32", "msiexec.exe")


def windows_tool(*parts: str, env: dict | None = None) -> str | None:
    """The full path of a program of Windows itself (below the Windows folder, for example System32/msiexec.exe), or None when it is not there. It is never looked for in PATH or in the
    current folder: Windows searches the current folder first, so a stray program of the same name there could be run instead."""
    env = os.environ if env is None else env
    root = Path(env.get("SystemRoot") or "C:/Windows")
    if not root.is_absolute():
        root = Path("C:/Windows")
    found = root.joinpath(*parts)
    return str(found) if found.is_file() else None


def powershell_exe(env: dict | None = None) -> str | None:
    return windows_tool(*POWERSHELL_PARTS, env=env)


def powershell_env(**extra: str) -> dict:
    """The environment for Windows PowerShell: ours without PSModulePath. A caller that runs PowerShell 7 (the hosted runners of GitHub do) hands down the module folders of PowerShell 7,
    which Windows PowerShell 5.1 cannot load ("the module Microsoft.PowerShell.Security could not be loaded"); and a PSModulePath that somebody pointed at a folder of their own would let that
    folder stand in for the module that answers the signature question. Without the variable, Windows PowerShell uses the module folders of Windows itself."""
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    env.update(extra)
    return env


def windows_signatures(paths: list[Path], scratch: Path) -> list[Signature]:
    """Ask Windows (Get-AuthenticodeSignature in Windows PowerShell, which every Windows 11 PC has) about the signature of each file. The two small files of the check (the list and the
    answer) are made in a short-lived folder inside `scratch` (the scratch folder of the build), which is removed straight after."""
    exe = powershell_exe()
    if os.name != "nt" or exe is None:
        raise BuildError("The signatures can only be checked on Windows with Windows PowerShell. This PC has none, so the installer is not built.")
    if not paths:
        return []
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gw_sig_", dir=scratch, ignore_cleanup_errors=True) as tmp:
        listing, answer = Path(tmp) / "list.txt", Path(tmp) / "answer.json"
        listing.write_text("\n".join(str(p) for p in paths) + "\n", encoding="utf-8")
        env = powershell_env(GW_SIGLIST=str(listing), GW_SIGOUT=str(answer))
        try:
            r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", POWERSHELL_SCRIPT], capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=600)
        except (OSError, subprocess.SubprocessError) as e:
            raise BuildError(f"Windows PowerShell could not be run for the signature check ({e.__class__.__name__}).") from None
        if r.returncode != 0 or not answer.is_file():
            said = " ".join((r.stderr or b"").decode("utf-8", "replace").split())[:400]
            raise BuildError("Windows PowerShell could not check the signatures (it may be locked down on this PC). The installer is not built."
                             + (f" PowerShell said: {said}" if said else f" PowerShell exited with {r.returncode} and said nothing."))
        return parse_signatures(answer.read_text(encoding="utf-8"), [str(p) for p in paths])


# ------------------------------------------------------------------------------------------------------------------------------ the names of the whole stage (the data check for files that are not text)
EXTRA_BLOCKED_SUFFIXES = {".csv", ".tsv", ".dat", ".ndjson", ".jsonl", ".sqlite", ".sqlite3", ".db", ".gpx", ".mp4", ".pickle", ".pkl", ".parquet", ".npy", ".npz"}
OWNER_NAMES = {"features.txt", "live.json", "engine.json", "settings.json", "local_settings.json", ".env", "gazewake.lock"}
NOTES_FILE = re.compile(r"^annotations_.*\.json$")                     # the notes file of a person: annotations_<key>.json
STAGE_ALLOWED_ARCHIVES = {f"python/python{PY_TAG}.zip"}                     # the one archive of the stage: the standard library of the embeddable CPython


def name_problems(rels: Iterable[str], checker, release, blocklist=()) -> list[str]:
    """Plain sentences for every file NAME of the stage that stands for personal or owner-only data: recordings, tracks, databases, tables, sound, face files, the owner's switch files,
    settings, secrets, and the private word list. A name is judged by its type (so sqlite3.dll is fine and x.sqlite is not), never by a part of the word."""
    problems = []
    for rel in sorted(rels):
        low = rel.lower().replace("\\", "/")
        base = low.rsplit("/", 1)[-1]
        suffix = Path(base).suffix
        parts = low.split("/")
        if rel in STAGE_ALLOWED_ARCHIVES:
            continue
        reason = None
        if base in OWNER_NAMES or base in release.OWNER_FILES or base in release.FACE_FILES or base.startswith(".env"):
            reason = "a file that only the owner of a PC writes (a switch file, a settings or secrets file)"
        elif NOTES_FILE.match(base):
            reason = "a notes file of a person (annotations_<key>.json)"
        elif checker.LOCAL_ONLY_NAME.match(base):
            reason = "a local word list or a copy of one (it holds the private words of one PC)"
        elif checker.SECRET_NAME.match(base):
            reason = "a file that looks like a secret"
        elif suffix in release.SOUND_SUFFIXES:
            reason = "a sound file"
        elif {p for p in parts[:-1]} & (set(release.OWNER_FOLDERS) | set(release.FACE_FOLDERS)):
            reason = "a folder of voice or face files"
        elif suffix in checker.BLOCKED_EXT or suffix in EXTRA_BLOCKED_SUFFIXES or checker.hidden_type(low):
            reason = "a file type that holds recordings, tracks, databases, tables or archives"
        else:
            for entry in blocklist:
                if entry[1] == "term" and entry[2] in rel.casefold():
                    reason = f"a name that matches entry {entry[0]} of the local word list (the entry is not shown)"
                    break
        if reason:
            problems.append(f"{rel}: {reason}")
    return problems


# ------------------------------------------------------------------------------------------------------------------------------ the program files
def app_selection(root: Path, release=None) -> tuple[dict[str, Path], list[str]]:
    """(name inside the app folder -> file, names left out on purpose): the files of the release zip, minus the three that describe the zip route, plus docs/WINDOWS_APP.md."""
    release = release or release_module()
    try:
        files, left_out = release.collect(root)
    except release.ReleaseError as e:
        raise BuildError(str(e)) from None
    chosen = {n: p for n, p in files.items() if n not in APP_DROPPED}
    doc = root / APP_DOC
    if not doc.is_file():
        raise BuildError(f"{APP_DOC} is missing, so the installer is not built (it is the one guide that explains the app).")
    chosen[APP_DOC] = doc
    return chosen, left_out


def data_check(texts: dict[str, bytes], checker, release) -> None:
    """Every text file that goes into the installer passes the data check of tools/check_staged.py (as in tools/make_release.py). Raises BuildError and names the files."""
    try:
        blocklist = checker.load_blocklist()
    except checker.BlocklistError as e:
        raise BuildError(f"The data check cannot use the local word list: {e}. Nothing was written.") from None
    problems: list[str] = []
    for name in sorted(texts):
        problems += checker.check_file(name, lambda n=name: texts[n], len(texts[name]), blocklist)
    if problems:
        raise BuildError("The data check found things that look like personal data or real identifiers in files that would go into the installer:\n" + short_problems(problems) +
                         "\nNothing was written. Remove them (test values must be made up and kept out of the program files), then build again.")


# ------------------------------------------------------------------------------------------------------------------------------ the python folder
@dataclasses.dataclass
class Staged:
    rel: str            # the name below the stage folder
    source: str         # embed / tcltk / generated / app / licence / icon
    ref: str            # the member of the archive, the path inside the unpacked msi, or ''
    sha256: str


def unpack_embed(embed_zip: Path, python_dir: Path) -> list[Staged]:
    """The embeddable CPython into python/, member by member (names checked), and the ._pth rewritten to three lines."""
    out: list[Staged] = []
    try:
        zf = zipfile.ZipFile(embed_zip)
    except (OSError, zipfile.BadZipFile):
        raise BuildError(f"{embed_zip.name} is not a zip file that can be read.") from None
    with zf:
        members = [(info, safe_member_name(info.filename)) for info in zf.infolist() if not info.is_dir()]          # every name is checked before anything is written
        for info, name in members:
            if name.lower() == PTH_NAME.lower():
                continue                                                  # replaced below
            data = zf.read(info)
            dest = python_dir / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            out.append(Staged("python/" + name, "embed", name, sha256_bytes(data)))
    if not any(s.rel == f"python/python{PY_TAG}.dll" for s in out) or not any(s.rel == "python/pythonw.exe" for s in out):
        raise BuildError(f"{embed_zip.name} does not hold python{PY_TAG}.dll and pythonw.exe: it is not the pinned embeddable CPython.")
    data = PTH_TEXT.encode("ascii")
    (python_dir / PTH_NAME).write_bytes(data)
    out.append(Staged("python/" + PTH_NAME, "generated", "", sha256_bytes(data)))
    return out


TK_TOP_LEVEL = {"dlls", "lib", "libs", "tcl", "tcltk.msi"}
TK_DLLS = ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "zlib1.dll")
TK_REQUIRED = ("tkinter/__init__.py", "tcl/tcl8.6/init.tcl", "tcl/tk8.6/tk.tcl", "tcl/tk8.6/license.terms")
TK_EXCLUDED_SUFFIXES = {".lib", ".sh"}                                   # build files for compilers
TK_EXCLUDED_DIRS = ("tcl/nmake/", "tcl/tk8.6/demos/")                      # nmake holds an unsigned build helper program; demos are examples
TK_EXCLUDED_LIB = ("lib/idlelib/", "lib/turtledemo/")                      # not needed, and the program does not use them


def tk_selection(unpacked: Path) -> tuple[dict[str, Path], list[str]]:
    """(name below python/ -> file in the unpacked tcltk.msi, names left out on purpose). Refuses a msi with a top-level entry that is not expected, and one that lacks a needed file."""
    files: dict[str, Path] = {}
    left_out: list[str] = []
    for entry in sorted(unpacked.iterdir()):
        if entry.name.lower() not in TK_TOP_LEVEL:
            raise BuildError(f"tcltk.msi holds something unexpected at its top level ({entry.name}): it is not the pinned file, or Python changed its layout. Nothing was staged.")
    for p in sorted(unpacked.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(unpacked).as_posix()
        low = rel.lower()
        parts = low.split("/")
        if "__pycache__" in parts:
            continue
        if low.startswith("dlls/"):
            if "/" in low[len("dlls/"):] or p.name.lower() not in TK_DLLS:
                left_out.append(rel)
                continue
            files[p.name] = p
        elif low.startswith("lib/"):
            if low.startswith(TK_EXCLUDED_LIB) or not low.startswith("lib/tkinter/") or "test" in parts[2:-1]:
                left_out.append(rel)
                continue
            files[rel[len("Lib/"):]] = p
        elif low.startswith("tcl/"):
            if p.suffix.lower() in TK_EXCLUDED_SUFFIXES or low.startswith(TK_EXCLUDED_DIRS):
                left_out.append(rel)
                continue
            files[rel] = p
        else:
            left_out.append(rel)
    missing = [n for n in list(TK_DLLS) + list(TK_REQUIRED) if n not in files]
    if missing:
        raise BuildError("tcltk.msi does not hold what the app needs (" + ", ".join(missing) + "), so it is not the pinned file. Nothing was staged.")
    return files, left_out


def stage_tk(unpacked: Path, python_dir: Path, staged: list[Staged]) -> list[str]:
    """Copy the Tk pieces into python/. A file that the embeddable CPython already holds must be byte for byte the same, else the build stops."""
    files, left_out = tk_selection(unpacked)
    existing = {s.rel[len("python/"):]: s for s in staged}
    for name, src in sorted(files.items()):
        data = src.read_bytes()
        have = existing.get(name)
        if have is not None and have.sha256 != sha256_bytes(data):
            raise BuildError(f"{name} is in the embeddable CPython and in tcltk.msi with different content, so the build cannot tell which one is right. Nothing was staged.")
        dest = python_dir / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        if have is None:
            staged.append(Staged("python/" + name, "tcltk", src.relative_to(unpacked).as_posix(), sha256_bytes(data)))
    return left_out


def audit_python(stage: Path, staged: list[Staged], embed_zip: Path, unpacked: Path) -> list[str]:
    """Every file below python/ must be a member of the pinned embeddable zip, a file of the pinned tcltk.msi, or the ._pth that this tool wrote, with exactly that content; nothing else may be there."""
    problems: list[str] = []
    expected = {s.rel: s for s in staged if s.rel.startswith("python/")}
    on_disk = {p.relative_to(stage).as_posix(): p for p in (stage / "python").rglob("*") if p.is_file()}
    for rel in sorted(set(on_disk) - set(expected)):
        problems.append(f"{rel}: a file that neither the pinned embeddable CPython nor the pinned tcltk.msi holds")
    for rel in sorted(set(expected) - set(on_disk)):
        problems.append(f"{rel}: missing from the stage")
    with zipfile.ZipFile(embed_zip) as zf:
        members = {safe_member_name(i.filename): i for i in zf.infolist() if not i.is_dir()}
        for rel, s in sorted(expected.items()):
            path = on_disk.get(rel)
            if path is None:
                continue
            data = path.read_bytes()
            if s.source == "embed":
                member = members.get(s.ref)
                if member is None or sha256_bytes(zf.read(member)) != sha256_bytes(data):
                    problems.append(f"{rel}: is not the member of the pinned embeddable zip")
            elif s.source == "tcltk":
                src = unpacked / s.ref
                if not src.is_file() or sha256_bytes(src.read_bytes()) != sha256_bytes(data):
                    problems.append(f"{rel}: is not the file of the pinned tcltk.msi")
            elif s.source == "generated":
                if data != PTH_TEXT.encode("ascii"):
                    problems.append(f"{rel}: is not the three-line text that this tool writes")
            else:
                problems.append(f"{rel}: has an unknown source")
    return problems


# ------------------------------------------------------------------------------------------------------------------------------ the icon
def check_icon(root: Path) -> tuple[Path, list[str]]:
    """The icon is made from assets/logo.svg by tools/make_logo_images.py (it needs Edge, so this build never starts it): it must exist, hold 16, 32, 48 and 256 pixels and not be older than the logo."""
    ico = root / "assets" / "build" / "favicon.ico"
    svg = root / "assets" / "logo.svg"
    logo_tool = load_module(HERE / "make_logo_images.py", "gazewake_make_logo_images_for_app")
    how = ("Make it with:  python -I -B -X utf8 tools/make_logo_images.py  (it needs Microsoft Edge; close other heavy programs first). "
           "This build never starts Edge by itself.")
    if not ico.is_file():
        return ico, [f"The icon assets/build/favicon.ico does not exist. {how}"]
    problems = []
    try:
        sizes = set(logo_tool.read_ico(ico.read_bytes()))
    except Exception:                                                    # a damaged file: the reader raises its own error type
        return ico, [f"assets/build/favicon.ico cannot be read as an icon file. {how}"]
    if sizes != set(logo_tool.ICON_SIZES):
        problems.append(f"assets/build/favicon.ico holds the sizes {sorted(sizes)}, not {sorted(logo_tool.ICON_SIZES)}. {how}")
    if svg.is_file() and ico.stat().st_mtime + 2 < svg.stat().st_mtime:
        problems.append(f"assets/build/favicon.ico is older than assets/logo.svg, so it may show an old logo. {how}")
    return ico, problems


# ------------------------------------------------------------------------------------------------------------------------------ Inno Setup
def iscc_candidates(explicit: str | None, env: dict) -> list[Path]:
    """The places where ISCC.exe of Inno Setup 7 is looked for, in this order: --iscc, the environment variable ISCC, then the per-user and the Program Files installs."""
    out: list[Path] = []
    for given in (explicit, env.get("ISCC")):
        if given:
            out.append(Path(given))
    local = env.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "Programs" / "Inno Setup 7" / "ISCC.exe")
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = env.get(var)
        if base:
            out.append(Path(base) / "Inno Setup 7" / "ISCC.exe")
    return out


def find_iscc(explicit: str | None = None, env: dict | None = None) -> Path | None:
    env = os.environ if env is None else env
    return next((p for p in iscc_candidates(explicit, dict(env)) if p.is_file()), None)


def how_to_get_inno() -> str:
    return (f"Inno Setup {INNO_VERSION[0]} was not found. It is the tool that writes Setup.exe; get it once:\n"
            f"  1. Download {INNO_PIN.file} from {INNO_PIN.url}\n"
            f"  2. Check its SHA-256 (certutil -hashfile {INNO_PIN.file} SHA256): it must be {INNO_PIN.sha256}\n"
            f"  3. Install it for yourself only, without administrator rights:  {INNO_PIN.file} /CURRENTUSER /SILENT\n"
            "     (it goes to the Programs folder in your AppData\\Local folder), or unpack it into any folder you like.\n"
            "  4. Run this tool again. It finds ISCC.exe there by itself, or give --iscc PATH (or set the environment variable ISCC).\n"
            "This tool never installs Inno Setup for you.")


def iscc_command(iscc: Path, iss: Path, version: str, stage: Path, out_dir: Path, sign_command: str | None = None) -> list[str]:
    """The command line for ISCC (a list: no shell, so a space or an accented letter in a path is safe)."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise BuildError(f"The version {version!r} is not three numbers.")
    cmd = [str(iscc), f"--define=Version={version}", f"--define=StageDir={stage}", f"--define=OutDir={out_dir}"]
    if sign_command:
        cmd += ["--define=SignCommand=1", f"--signtool=gazewake={sign_command}"]
    cmd.append(str(iss))
    return cmd


def run_capture(cmd: list[str], timeout: int) -> tuple[int, str]:
    """Run a program (no shell), collect its output as text, kill it when it takes longer than `timeout` seconds."""
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} seconds"
    except OSError as e:
        return 126, f"could not be started ({e.__class__.__name__})"
    return r.returncode, (r.stdout + b"\n" + r.stderr).decode("utf-8", "replace")


def msiexec_command(exe: str, msi: Path, target: Path) -> str:
    """The command line of the unpack: msiexec's administrative mode copies the files out, installs nothing and needs no administrator rights. A string, not a list, because msiexec wants
    TARGETDIR="path" with the quotes around the path only; `exe` is the full path from windows_tool."""
    return f'"{exe}" /a "{msi}" /qn TARGETDIR="{target}"'


# ------------------------------------------------------------------------------------------------------------------------------ the tools of the build (replaced in the tests)
class Tools:
    """Everything that touches the outside world: downloads, the msi unpack, Windows signatures, Inno Setup, memory. The tests replace these methods."""

    def __init__(self, log: Callable[[str], None] = print, offline: bool = False):
        self.log, self.offline = log, offline

    def fetch(self, pin: Pin, cache: Path) -> Path:
        return fetch(pin, cache, self.offline, log=self.log)

    def extract_msi(self, msi: Path, target: Path) -> None:
        exe = windows_tool(*MSIEXEC_PARTS) if os.name == "nt" else None
        if exe is None:
            raise BuildError("The Tcl/Tk package can only be unpacked on Windows with msiexec (a program of Windows). This PC has none, so the installer is not built.")
        target.mkdir(parents=True, exist_ok=True)
        cmd = msiexec_command(exe, msi, target)
        try:
            r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
        except (OSError, subprocess.SubprocessError) as e:
            raise BuildError(f"msiexec could not unpack tcltk.msi ({e.__class__.__name__}).") from None
        if r.returncode != 0:
            raise BuildError(f"msiexec could not unpack tcltk.msi (exit code {r.returncode}).")

    def signatures(self, paths: list[Path], scratch: Path) -> list[Signature]:
        return windows_signatures(paths, scratch)

    def free_gb(self) -> float | None:
        return load_module(HERE / "make_logo_images.py", "gazewake_make_logo_images_for_app").free_memory_gb()

    def find_iscc(self, explicit: str | None) -> Path | None:
        return find_iscc(explicit)

    def iscc_version(self, iscc: Path) -> str:
        rc, text = run_capture([str(iscc), "--version"], 60)
        return text.strip().splitlines()[0].strip() if rc == 0 and text.strip() else ""

    def run_iscc(self, cmd: list[str]) -> tuple[int, str]:
        return run_capture(cmd, 1800)


# ------------------------------------------------------------------------------------------------------------------------------ the build
class Result:
    def __init__(self, version: str, stage: Path, setup: Path | None, setup_sha256: str | None, files: list[tuple[str, str]], notes: list[str]):
        self.version, self.stage, self.setup, self.setup_sha256, self.files, self.notes = version, stage, setup, setup_sha256, files, notes


def manifest_text(entries: list[tuple[str, str]]) -> str:
    """'<sha256>  <path>' lines (the format of sha256sum), the path relative to the install folder with forward slashes, sorted."""
    return "".join(f"{h}  {p}\n" for p, h in sorted(entries))


def tree_entries(stage: Path) -> list[tuple[str, str]]:
    return [(p.relative_to(stage).as_posix(), sha256_file(p)) for p in sorted(stage.rglob("*")) if p.is_file()]


def stage_licences(licence_dir: Path, embed_license: bytes, pin_files: dict[str, Path], inno_text: bytes, tk_in_msi: bytes) -> dict[str, bytes]:
    """The licence texts for licenses/: all taken from the pinned sources (nothing is written from memory)."""
    tk_text = pin_files["tk-license"].read_bytes()
    if lf(tk_in_msi) != lf(tk_text):
        raise BuildError("The Tk licence text inside tcltk.msi is not the text of the pinned upstream file. A person must read both and decide. Nothing was staged.")
    out = {
        "python-LICENSE.txt": embed_license,
        "cpython-incorporated-software.txt": pin_files["cpython-license"].read_bytes(),
        "microsoft-crt-license.txt": pin_files["crt-license"].read_bytes(),
        "tcl-license.txt": pin_files["tcl-license"].read_bytes(),
        "tk-license.txt": tk_text,
        "inno-setup-license.txt": inno_text,
    }
    if sorted(out) != sorted(LICENSE_FILES) or sorted(out) != licence_files_needed():
        raise BuildError("The list of licence texts and the list of components do not agree (tools/make_windows_app.py).")
    licence_dir.mkdir(parents=True, exist_ok=True)
    for name, data in out.items():
        (licence_dir / name).write_bytes(data)
    return out


def build(root: Path = ROOT, out_dir: Path | None = None, cache_dir: Path | None = None, *, tools: Tools | None = None, pins: dict[str, Pin] | None = None,
          iscc: str | None = None, sign_command: str | None = None, stage_only: bool = False, min_free_gb: float = 3.0, log: Callable[[str], None] = print,
          inno_license_sha256: str = INNO_LICENSE_SHA256, iss: Path = ISS_FILE) -> Result:
    """Check, stage and (unless `stage_only`) compile. Raises BuildError and writes nothing into `out_dir` when a check fails before the stage is put in place."""
    root = Path(root)
    out_dir = Path(out_dir) if out_dir is not None else root / "dist"
    cache_dir = Path(cache_dir) if cache_dir is not None else root / "assets" / "build" / "winapp-cache"
    pins = pins or PINS
    tools = tools or Tools(log)
    release = release_module()
    checker = release.load_checker()
    version = release.read_version(root)
    notes: list[str] = []
    out_dir_was_there = out_dir.exists()
    work = root / "assets" / "build" / "winapp-work"
    partial = out_dir / f".{STAGE_NAME}.partial"
    final_stage = out_dir / STAGE_NAME
    try:
        # 1. everything that is cheap to find out comes first, so that a missing tool costs no download
        log(f"GazeWake {version}: checking the program files ...")
        chosen, _left_out = app_selection(root, release)
        texts = {name: release.unix_line_ends(name, p.read_bytes()) for name, p in chosen.items()}   # the same bytes as the zip: those of a clean checkout (LF)
        for name, data in texts.items():
            if name.endswith(".bat"):
                raise BuildError(f"{name} would go into the app, but a .bat file belongs to the zip route only.")
        packed = {name: data for name, data in texts.items()}
        gaps = release.missing_references(root, packed)
        if gaps:
            raise BuildError("The app would be broken:\n" + short_problems(gaps) + "\nNothing was written.")
        iss_data = iss.read_bytes() if iss.is_file() else None
        if iss_data is None:
            raise BuildError(f"{iss.name} (the installer definition) is missing from tools/windows_app/.")
        try:
            iss_data.decode("ascii")
        except UnicodeDecodeError:
            raise BuildError(f"{iss.name} is not plain ASCII; it must stay readable everywhere.") from None
        data_check({**texts, "tools/windows_app/" + iss.name: iss_data}, checker, release)
        ico, icon_problems = check_icon(root)
        if icon_problems:
            raise BuildError("\n".join(icon_problems))
        free = tools.free_gb()
        if min_free_gb and free is not None and free < min_free_gb:
            raise BuildError(f"Only {free:.1f} GB of memory is free; the build wants at least {min_free_gb:g} GB (close other programs, or lower --min-free-gb). Nothing was started.")
        # the scratch folder: the checked copies of the pinned files, the unpacked msi and the small files of the signature checks all live in it; it is removed at the end
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        iscc_path = None
        inno_text = b""
        if not stage_only:
            iscc_path = tools.find_iscc(iscc)
            if iscc_path is None:
                raise BuildError(how_to_get_inno())
            # Windows vouches for ISCC.exe first; only then is it run (it is asked for its version)
            problems = signature_problems(tools.signatures([iscc_path], work), TOOL_SIGNERS)
            if problems:
                raise BuildError("The Inno Setup compiler does not carry the signature that was expected:\n" + short_problems(problems))
            version_found = tools.iscc_version(iscc_path)
            if version_found != INNO_VERSION:
                raise BuildError(f"{iscc_path} reports version {version_found or 'nothing'}, not {INNO_VERSION}. Use Inno Setup {INNO_VERSION} (this build is only checked with it).")
            inno_license = iscc_path.parent / "license.txt"
            inno_text = inno_license.read_bytes() if inno_license.is_file() else b""         # read once: the bytes that are checked are the bytes that go into the stage
            if not inno_text or sha256_bytes(inno_text) != inno_license_sha256:
                raise BuildError("The licence text of this Inno Setup is not the one that THIRD_PARTY.md and this tool were written for. Read the new text, then update INNO_LICENSE_SHA256 and THIRD_PARTY.md.")

        # 2. the pinned downloads (HTTPS, size and SHA-256 checked); nothing else is fetched. Every later step works on a copy that was checked after it was copied, never on the cache file.
        log("Fetching the pinned inputs (kept in the cache folder):")
        cached = {key: tools.fetch(pin, cache_dir) for key, pin in pins.items()}
        copies = {key: verified_copy(cached[key], pin, work / "verified") for key, pin in pins.items()}
        msi_signers = pin_signers(pins["tcltk"])
        if not msi_signers:
            raise BuildError("The pin of tcltk.msi names no signer, so its signature cannot be judged. Nothing was staged.")
        msi_problems = signature_problems(tools.signatures([copies["tcltk"]], work), msi_signers)
        if msi_problems:
            raise BuildError(f"tcltk.msi does not carry a valid signature of {pins['tcltk'].signer_cn}:\n" + short_problems(msi_problems))

        # 3. the stage, built beside its final place and moved there only when every check passed
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        unpacked = work / "tcltk"
        log("Unpacking the Tcl/Tk package ...")
        tools.extract_msi(copies["tcltk"], unpacked)
        staged: list[Staged] = []
        log("Staging python/ ...")
        python_dir = partial / "python"
        staged += unpack_embed(copies["embed"], python_dir)
        left_out_tk = stage_tk(unpacked, python_dir, staged)
        problems = audit_python(partial, staged, copies["embed"], unpacked)
        if problems:
            raise BuildError("The python folder does not match the pinned sources:\n" + short_problems(problems))
        log("Staging app/ ...")
        for name, data in sorted(texts.items()):
            dest = partial / "app" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            staged.append(Staged("app/" + name, "app", name, sha256_bytes(data)))
        log("Staging licenses/ ...")
        embed_license = (python_dir / "LICENSE.txt").read_bytes() if (python_dir / "LICENSE.txt").is_file() else b""
        if not embed_license:
            raise BuildError("The embeddable CPython has no LICENSE.txt, so its licence cannot be shipped.")
        if stage_only and not inno_text:
            inno_text = b"(The Inno Setup licence text is added when the installer is compiled; this stage was made with --stage-only.)\n"
        tk_in_msi = (unpacked / "tcl" / "tk8.6" / "license.terms").read_bytes()
        licences = stage_licences(partial / "licenses", embed_license, copies, inno_text, tk_in_msi)
        for name, data in licences.items():
            staged.append(Staged("licenses/" + name, "licence", name, sha256_bytes(data)))
        data_check({"licenses/" + n: d for n, d in licences.items() if not (stage_only and n == "inno-setup-license.txt")}, checker, release)
        (partial / ICON_NAME).write_bytes(ico.read_bytes())
        staged.append(Staged(ICON_NAME, "icon", "", sha256_file(partial / ICON_NAME)))

        # 4. the checks of the whole stage
        log("Checking the whole stage (names, licences, signatures) ...")
        rels = [p.relative_to(partial).as_posix() for p in partial.rglob("*") if p.is_file()]
        try:
            blocklist = checker.load_blocklist()
        except checker.BlocklistError as e:
            raise BuildError(f"The data check cannot use the local word list: {e}. Nothing was written.") from None
        problems = name_problems(rels, checker, release, blocklist)
        if problems:
            raise BuildError("Files that stand for personal or owner-only data are in the stage:\n" + short_problems(problems) + "\nNothing was written.")
        loose = unmapped_binaries(rels)
        if loose:
            raise BuildError("These bundled files belong to no component with a licence entry (add them to COMPONENTS in tools/make_windows_app.py and to THIRD_PARTY.md):\n" + short_problems(loose))
        targets = sorted(partial / r for r in rels if Path(r).suffix.lower() in SIGNED_SUFFIXES)
        problems = signature_problems(tools.signatures(targets, work), BINARY_SIGNERS)
        if problems:
            raise BuildError("Program files without a valid signature of the Python Software Foundation or Microsoft:\n" + short_problems(problems) + "\nNothing was written.")
        notes.append(f"{len(targets)} program files (.exe, .dll, .pyd) checked: all have a valid signature by the Python Software Foundation or Microsoft.")
        notes.append(f"Left out of tcltk.msi on purpose: {len(left_out_tk)} files (compiler files, demos, idle, turtle demo and an unsigned build helper).")

        # 5. in place
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            if final_stage.exists():
                shutil.rmtree(final_stage)
            os.replace(partial, final_stage)
        except OSError as e:
            raise BuildError(f"The stage folder {final_stage} could not be replaced ({e.__class__.__name__}). Is a program from the old stage still running, or a file of it open?") from None
        entries = tree_entries(final_stage)
        if stage_only:
            return Result(version, final_stage, None, None, entries, notes)

        # 6. compile
        log("Compiling the installer with Inno Setup (this takes a minute) ...")
        compile_out = work / "iscc-out"
        compile_out.mkdir()
        cmd = iscc_command(iscc_path, iss, version, final_stage, compile_out, sign_command)
        rc, text = tools.run_iscc(cmd)
        setup_name = SETUP_NAME.format(version=version)
        built = compile_out / setup_name
        if rc != 0 or not built.is_file():
            tail = "\n".join(text.strip().splitlines()[-25:])
            raise BuildError(f"Inno Setup did not build the installer (exit code {rc}). The stage is in {final_stage}. Its last lines:\n{tail}")
        setup_hash = sha256_file(built)
        target = out_dir / setup_name
        shutil.move(str(built), str(target))                                   # the scratch folder may be on another drive than the output folder
        (out_dir / f"{setup_name}.sha256.txt").write_text(f"{setup_hash}  {setup_name}\n", encoding="utf-8")
        (out_dir / f"GazeWake-{version}-files.sha256.txt").write_text(manifest_text(entries), encoding="utf-8")
        if sign_command:
            notes.append("A signing command was handed to Inno Setup. This tool did not run it and did not check the result: look at the signature of Setup.exe yourself.")
        else:
            notes.append("Setup.exe is NOT signed (no signing command was given). Windows may show 'Windows protected your PC', and Smart App Control or an application-control policy may block it.")
        return Result(version, final_stage, target, setup_hash, entries, notes)
    except BaseException:
        if not out_dir_was_there:
            with contextlib.suppress(OSError):
                shutil.rmtree(partial, ignore_errors=True)
                out_dir.rmdir()
        raise
    finally:
        shutil.rmtree(partial, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------------------------------------------------------------------ plan and command line
def plan_text(root: Path) -> str:
    """What the build would do, without downloading or writing anything."""
    release = release_module()
    chosen, left_out = app_selection(root, release)
    lines = [f"GazeWake {release.read_version(root)}: what the installer would hold.", "", "Downloaded (HTTPS only, size and SHA-256 checked, kept in assets/build/winapp-cache):"]
    for pin in PINS.values():
        lines.append(f"  {pin.file}  {pin.size} bytes  {pin.sha256}\n      {pin.url}\n      {pin.what}")
    lines += ["", f"Needed on this PC but NOT downloaded or installed by this tool: Inno Setup {INNO_VERSION} (ISCC.exe). {INNO_PIN.url}  SHA-256 {INNO_PIN.sha256}", "",
              f"Program files (app/): {len(chosen)} from the release zip rules minus {', '.join(APP_DROPPED)}, plus {APP_DOC}; {len(left_out)} developer files left out as in the zip.",
              "Components with a licence entry: " + ", ".join(c.name for c in COMPONENTS.values())]
    return "\n".join(lines)


def hand_over_words(r: Result) -> str:
    name = r.setup.name if r.setup else ""
    return "\n".join([
        "What to do next:",
        f"  1. Try the installer once yourself on this PC (python -I -B -X utf8 tools/verify_windows_app.py --installer dist/{name}), and once on another PC, ideally one without Python.",
        f"  2. Give people the one file {name}, and the SHA-256 in a separate message (certutil -hashfile {name} SHA256).",
        "  3. Tell them it is not signed, and what Windows may show (docs/WINDOWS_APP.md). The zip route stays the fallback for locked-down PCs.",
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the GazeWake Windows installer (dist/GazeWake-<version>-Setup.exe).")
    ap.add_argument("--root", type=Path, default=ROOT, help="the program folder (default: this repository)")
    ap.add_argument("--out", type=Path, help="the folder for the installer (default: dist/ inside the program folder)")
    ap.add_argument("--cache", type=Path, help="the folder for the downloaded inputs (default: assets/build/winapp-cache, which git ignores)")
    ap.add_argument("--iscc", help="the path of ISCC.exe of Inno Setup 7 (default: the environment variable ISCC, then the usual places)")
    ap.add_argument("--offline", action="store_true", help="never download: use only what is in the cache")
    ap.add_argument("--stage-only", action="store_true", help="stop before the compile: the app as it would be installed is in <out>/" + STAGE_NAME)
    ap.add_argument("--plan", action="store_true", help="show what would go in and what is downloaded; download and write nothing")
    ap.add_argument("--sign-command", default=os.environ.get("GAZEWAKE_SIGN_COMMAND"), metavar="COMMAND",
                    help="a signing command for Inno Setup's --signtool (default: the environment variable GAZEWAKE_SIGN_COMMAND); it is only handed over, never run by this tool")
    ap.add_argument("--min-free-gb", type=float, default=3.0, help="stop before the work when less memory than this is free (default 3; 0 = no check)")
    args = ap.parse_args(argv)
    if args.plan:
        try:
            print(plan_text(args.root))
        except BuildError as e:
            print(f"\nNo plan.\n{e}", file=sys.stderr)
            return 1
        return 0
    if os.name != "nt":
        print("\nThe installer was NOT built.\nThis tool needs Windows (PowerShell for the signature check, msiexec for the Tcl/Tk package, Inno Setup for the compile).", file=sys.stderr)
        return 1
    try:
        r = build(args.root, args.out, args.cache, tools=Tools(print, args.offline), iscc=args.iscc, sign_command=args.sign_command or None, stage_only=args.stage_only, min_free_gb=args.min_free_gb)
    except BuildError as e:
        print(f"\nThe installer was NOT built.\n{e}", file=sys.stderr)
        return 1
    print(f"\nGazeWake {r.version}: " + ("stage built (no installer: --stage-only)." if r.setup is None else "installer built."))
    if r.setup is not None:
        print(f"  File:    {r.setup}")
        print(f"  Size:    {r.setup.stat().st_size / 1e6:.1f} MB")
        print(f"  SHA-256: {r.setup_sha256}")
    print(f"  Stage:   {r.stage}  ({len(r.files)} files)")
    for note in r.notes:
        print("  " + note)
    if r.setup is not None:
        print()
        print(hand_over_words(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
