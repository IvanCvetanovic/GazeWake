"""Build the release zip: the one file you hand to somebody who only wants to USE GazeWake.

    python -I -B -X utf8 tools/make_release.py                 # writes dist/GazeWake-<version>.zip
    python -I -B -X utf8 tools/make_release.py --out <folder>  # ... into another folder
    python -I -B -X utf8 tools/make_release.py --root <folder> # ... from another copy of the program folder (used by the tests)

The zip has one top-level folder, GazeWake/, and holds exactly the files a user needs to RUN the program, taken from an allowlist: Start_GazeWake.bat,
run_gazewake.py, LICENSE, README.md, the whole gazewake/ package (without caches, without the developer self-test pages web/selftest/ and without the
technical check page web/spike.*) and three guides: docs/USER_GUIDE.md, docs/HAND_OVER.md, docs/DATA_POLICY.md. No tests, no tools, no other docs.

Safety: every file that would go into the zip is first run through tools/check_staged.py (the same data check as the commit hook: no recordings, no
identifiers, no personal paths, no tables of numbers). If it finds anything the zip is NOT written. A file in gazewake/ of a type that is not on the
allowlist also stops the build (add its type to PACKAGE_SUFFIXES if the program really needs it). So does a page that points to a file the zip lacks, a features.txt or live.json, a sound file or
a folder called voice, and a folder called face_camera, face_engines or face_tmp or a file called engine.json (a participant's face recording and the programs that read one are the owner's, never the program's).

Reproducible: the files are written in sorted order with a fixed time stamp and fixed attributes, the bytes of every file are copied as they are, except that CRLF in a text file
becomes LF, as in a clean checkout (the .bat file stays ASCII with Windows line ends, and the build refuses a .bat that is not). The same files give the same zip, byte for byte, whichever Python builds
it: the files are STORED, not compressed (compressing would give another result with another zlib version; the zip is only about 1 MB anyway). The program
prints the number of files, the size and the SHA-256.
Exit code 0 = built, 1 = refused (nothing written), 2 = bad command line.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import os
import posixpath
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOP = "GazeWake"                                                # the folder inside the zip
FIXED_FILES = ("Start_GazeWake.bat", "run_gazewake.py", "LICENSE", "README.md",
               "docs/USER_GUIDE.md", "docs/HAND_OVER.md", "docs/DATA_POLICY.md")
PACKAGE = "gazewake"
PACKAGE_SUFFIXES = {".py", ".js", ".css", ".html", ".md", ".json", ".svg", ".txt"}      # text only: the data check refuses binary files anyway
PACKAGE_NAMES = {"LICENSE"}                                      # files without a suffix that belong in the package (the vendored map library's licence)
CACHE_DIRS = {"__pycache__"}
CACHE_SUFFIXES = {".pyc", ".pyo"}
JUNK_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}              # files that Windows or a Mac adds to a folder by itself
# Files that only the owner of a PC writes, in GazeWake's own folder (never in the program): features.txt switches optional features on, live.json lists the devices of live input. One of them
# in the program folder would be handed to a person who must get everything switched off, so it stops the build (it is not left out silently).
OWNER_FILES = {"features.txt", "live.json"}
# A participant's sound file belongs in a folder called voice NEXT TO A RECORDING on the owner's PC, never in the program: a sound file, or a folder called voice, anywhere in the package stops the build
# (the allowlist of types would stop a sound file as well, but with a sentence that does not say why; a folder called voice with only text in it would pass the allowlist).
SOUND_SUFFIXES = {".wav", ".wave", ".aif", ".aiff", ".flac", ".m4a", ".mp3", ".aac", ".ogg", ".oga", ".opus", ".wma", ".webm"}
OWNER_FOLDERS = {"voice"}
# A participant's face recording (a folder called face_camera NEXT TO A RECORDING) and a program that reads one (a folder called face_engines in GazeWake's own folder, with its engine.json) belong on the
# owner's PC, never in the program: GazeWake ships no face program, no model and no face media. A folder of that name anywhere in the package, or a file called engine.json, stops the build. (The
# allowlist of types would stop a video or a table too, but a folder with only text in it, or an engine.json, would pass it.) The scratch folder of a reading, face_tmp, is never part of the program either.
FACE_FOLDERS = {"face_camera", "face_engines", "face_tmp"}
FACE_FILES = {"engine.json"}
APP_PAGES = {"index.html", "compare.html"}                      # the only pages directly in gazewake/web/ that a user opens
SELFTEST_DIR = "gazewake/web/selftest"                           # developer self-test pages: they act on the real recording, the server answers 404 for them anyway
TECHNICAL_PAGE_STEMS = {"spike"}                                 # gazewake/web/spike.html / spike.js: the technical video check page
# The one reference from the app into the self-test folder: main.js loads it only with ?e2e=1 AND a server started in self-test mode (tools/e2e.py).
ALLOWED_DEV_ONLY = {("gazewake/web/js/main.js", "gazewake/web/selftest/e2e.js")}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)                               # the earliest time a zip can hold
VERSION_RE = re.compile(r'^__version__\s*=\s*"(\d+\.\d+\.\d+)"\s*$', re.M)


class ReleaseError(Exception):
    """The release was not built. The message is plain words and says what to do."""


def read_version(root: Path) -> str:
    try:
        text = (root / PACKAGE / "__init__.py").read_text(encoding="utf-8")
    except OSError as e:
        raise ReleaseError(f"Cannot read {PACKAGE}/__init__.py to find the version ({e.__class__.__name__}).") from None
    m = VERSION_RE.search(text)
    if not m:
        raise ReleaseError(f'{PACKAGE}/__init__.py has no line  __version__ = "1.2.3"  (three numbers).')
    return m.group(1)


def load_checker():
    """tools/check_staged.py, loaded by path (under python -I the tools folder is not importable)."""
    path = HERE / "check_staged.py"
    spec = importlib.util.spec_from_file_location("gazewake_check_staged", path)
    if spec is None or spec.loader is None or not path.is_file():
        raise ReleaseError("tools/check_staged.py is missing, so the data check cannot run. The release is not built.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def collect(root: Path) -> tuple[dict[str, Path], list[str]]:
    """(repository-relative name -> file, names of the files left out on purpose). Raises ReleaseError for a missing or unexpected file."""
    files: dict[str, Path] = {}
    left_out: list[str] = []
    for name in FIXED_FILES:
        p = root / name
        if not p.is_file():
            raise ReleaseError(f"{name} is missing, so the release is not built." + (" Write the one-page guide first." if name.endswith("HAND_OVER.md") else ""))
        files[name] = p
    package = root / PACKAGE
    if not package.is_dir():
        raise ReleaseError(f"The folder {PACKAGE}/ is missing.")
    for p in sorted(package.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        parts = rel.split("/")
        if CACHE_DIRS & set(parts) or p.suffix.lower() in CACHE_SUFFIXES or p.name.lower() in JUNK_NAMES:
            continue                                                      # caches and folder junk are never listed: they are not part of the program
        if p.name.lower() in OWNER_FILES:
            raise ReleaseError(f"{rel}: {p.name} is a file that only the owner of a PC writes (in GazeWake's own folder, not in the program). It must not be in the release. Remove it. The release is not built.")
        if p.suffix.lower() in SOUND_SUFFIXES or OWNER_FOLDERS & {part.lower() for part in parts[:-1]}:
            raise ReleaseError(f"{rel}: a sound file, or a folder called voice, belongs next to a recording on the owner's PC and never in the program. It must not be in the release. Remove it. The release is not built.")
        if FACE_FOLDERS & {part.lower() for part in parts[:-1]} or p.name.lower() in FACE_FILES:
            raise ReleaseError(f"{rel}: a face recording (a folder called face_camera), or a program that reads one (a folder called face_engines, an engine.json), belongs on the owner's PC and is never part of "
                               "the program. It must not be in the release. Remove it. The release is not built.")
        if rel.startswith(SELFTEST_DIR + "/"):
            left_out.append(rel)
            continue
        if len(parts) == 3 and parts[:2] == [PACKAGE, "web"] and (p.suffix.lower() == ".html" and parts[2] not in APP_PAGES or p.stem in TECHNICAL_PAGE_STEMS):
            left_out.append(rel)
            continue
        if p.suffix.lower() not in PACKAGE_SUFFIXES and p.name not in PACKAGE_NAMES:
            raise ReleaseError(f"{rel}: a file of this type is not on the list of what a release may hold. If the program needs it, add its type to PACKAGE_SUFFIXES "
                               "in tools/make_release.py; otherwise remove the file. The release is not built.")
        files[rel] = p
    return files, left_out


def check_bat(name: str, data: bytes) -> None:
    """A .bat file is read by cmd.exe: plain ASCII with Windows line ends, else it breaks on a PC with another code page."""
    try:
        data.decode("ascii")
    except UnicodeDecodeError:
        raise ReleaseError(f"{name} is not plain ASCII; cmd.exe would misread it. The release is not built.") from None
    if not data.endswith(b"\r\n") or data.count(b"\n") != data.count(b"\r\n") or data.count(b"\r") != data.count(b"\r\n"):
        raise ReleaseError(f"{name} does not have Windows line ends (CRLF) throughout. The release is not built.")


def unix_line_ends(name: str, data: bytes) -> bytes:
    """The bytes to pack for a file: the same as a clean checkout holds. The repository keeps every text file with plain LF line ends (.gitattributes), but a copy on a Windows PC can
    have CRLF (an editor, a tool, Python's text mode, a git setting), and the zip, and the installer built from the same files, would then differ from one PC to the next. So a text file
    that is valid UTF-8 is packed with CRLF turned into LF. A .bat file is the exception (it must keep CRLF: check_bat), and so is anything that is not UTF-8 text, for example a picture."""
    if name.endswith(".bat"):
        return data
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    return data.replace(b"\r\n", b"\n")


# ---- references between the files of the page (so that the zip cannot lack a file the page asks for)
_SPEC_JS = re.compile(r"""["'`](\.{1,2}/[A-Za-z0-9_./-]+\.(?:js|mjs|css))["'`]""")
_SPEC_HTML = re.compile(r"""(?:href|src)\s*=\s*["']static/([^"'#?]+)["']""")
# A page in a sub-folder of web/ (the stimulus presenter, gazewake/web/stimulus/present.html) names its files relative to ITSELF: "present.js", "../css/x.css". The two app pages use
# static/... (above); every other value that is a plain relative file name is followed from the folder of the page. Addresses with a scheme (data:, https:), absolute ones (/...,
# //...) and #fragments are not files of the program.
_SPEC_HTML_RELATIVE = re.compile(r"""(?:href|src)\s*=\s*["'](?!static/)(?![A-Za-z][A-Za-z0-9+.-]*:)(?![/#])([^"'#?]+\.(?:js|mjs|css|html|json|svg|txt))(?:[?#][^"']*)?["']""")
_SPEC_CSS = re.compile(r"""(?:@import\s+(?:url\(\s*)?|url\(\s*)["']?([^"')\s]+)["']?""")


def references(name: str, data: bytes) -> list[str]:
    """Repository-relative names of the files this page / module / style sheet points to (only local files)."""
    text = data.decode("utf-8", "replace")
    out: list[str] = []
    here = posixpath.dirname(name)
    if name.endswith(".html"):
        out = ["gazewake/web/" + m for m in _SPEC_HTML.findall(text)]
        out += [posixpath.normpath(posixpath.join(here, m)) for m in _SPEC_HTML_RELATIVE.findall(text)]
    elif name.endswith((".js", ".mjs")):
        out = [posixpath.normpath(posixpath.join(here, m)) for m in _SPEC_JS.findall(text)]
    elif name.endswith(".css"):
        out = [posixpath.normpath(posixpath.join(here, m)) for m in _SPEC_CSS.findall(text) if not re.match(r"(?i)(data:|https?:|//|/|#)", m)]
    return out


def missing_references(root: Path, packed: dict[str, bytes]) -> list[str]:
    """Plain sentences about references into files that exist in the program folder but are not in the release. A reference to a file that does not
    exist in the program folder either is an older fault of the program (not of the zip) and is not reported here."""
    problems = []
    for name in sorted(packed):
        if not name.startswith(PACKAGE + "/web/"):
            continue
        for ref in references(name, packed[name]):
            if ref in packed or (name, ref) in ALLOWED_DEV_ONLY or not (root / ref).is_file():
                continue
            problems.append(f"{name} points to {ref}, which the release does not hold.")
    return problems


def make_zip_bytes(packed: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in sorted(packed):
            zi = zipfile.ZipInfo(f"{TOP}/{name}", date_time=FIXED_TIME)
            zi.create_system = 3
            zi.external_attr = 0o100644 << 16
            zi.compress_type = zipfile.ZIP_STORED
            zf.writestr(zi, packed[name], compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


class Result:
    def __init__(self, path: Path, version: str, names: list[str], size: int, sha256: str, left_out: list[str]):
        self.path, self.version, self.names, self.size, self.sha256, self.left_out = path, version, names, size, sha256, left_out


def build(root: Path = ROOT, out_dir: Path | None = None) -> Result:
    """Build dist/GazeWake-<version>.zip (or into `out_dir`). Raises ReleaseError and writes nothing when anything is wrong."""
    root = Path(root)
    out_dir = Path(out_dir) if out_dir is not None else root / "dist"
    version = read_version(root)
    files, left_out = collect(root)
    packed = {name: unix_line_ends(name, p.read_bytes()) for name, p in files.items()}
    for name, data in packed.items():
        if name.endswith(".bat"):
            check_bat(name, data)
    checker = load_checker()
    try:
        blocklist = checker.load_blocklist()                              # the owner's optional private list (tools/local_blocklist.txt); absent = the public rules only
    except checker.BlocklistError as e:
        raise ReleaseError(f"The data check cannot use the local blocklist: {e}. Nothing was written.") from None
    problems: list[str] = []
    for name in sorted(packed):
        problems += checker.check_file(name, lambda n=name: packed[n], len(packed[name]), blocklist)
    if problems:
        shown = "\n".join("  - " + p for p in problems[:30]) + (f"\n  ... and {len(problems) - 30} more" if len(problems) > 30 else "")
        raise ReleaseError("The data check found things that look like personal data or real identifiers in files that would go into the release:\n" + shown +
                           "\nNothing was written. Remove them (test values must be made up and kept out of the program files), then build again.")
    gaps = missing_references(root, packed)
    if gaps:
        raise ReleaseError("The release would be broken:\n" + "\n".join("  - " + g for g in gaps) + "\nNothing was written.")
    blob = make_zip_bytes(packed)
    target = out_dir / f"{TOP}-{version}.zip"
    part = out_dir / f".{target.name}.partial"
    expected = [f"{TOP}/{n}" for n in sorted(packed)]
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        part.write_bytes(blob)
        with zipfile.ZipFile(part) as zf:                              # read it back: it must be a sound zip with exactly the files meant
            bad = zf.testzip()
            names = zf.namelist()
        if bad is not None or names != expected:
            raise ReleaseError("The zip that was just written does not read back correctly. It was deleted.")
        os.replace(part, target)
    except OSError as e:
        raise ReleaseError(f"The zip could not be written into {out_dir} ({e.__class__.__name__}). Is a file of that name open in another program, or is the folder protected?") from None
    finally:
        if part.exists():
            part.unlink()
    return Result(target, version, expected, len(blob), hashlib.sha256(blob).hexdigest(), left_out)


def hand_over_words(r: Result) -> str:
    name = r.path.name
    return "\n".join([
        "How to hand it over:",
        f"  1. Give the person this one file: {name}. A USB stick or a shared folder will do.",
        "     It holds the program and three guides. It holds NO recordings and no personal data. Never put recordings into it or send them with it.",
        f"  2. Tell them to open the guide first: right-click the zip, Extract All, change the folder to C:\\ ; then read C:\\{TOP}\\docs\\HAND_OVER.md.",
        "  3. Send the SHA-256 above in a separate message. They can check the file on their PC with this command in a command window:",
        f"       certutil -hashfile {name} SHA256",
        "  4. A zip that comes by e-mail or cloud download may show a blue 'Windows protected your PC' window when Start_GazeWake.bat is started.",
        "     Test this once yourself with the very file you send (download it the way they will), and tell them about it in your message.",
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the GazeWake release zip.")
    ap.add_argument("--root", type=Path, default=ROOT, help="the program folder to pack (default: this repository)")
    ap.add_argument("--out", type=Path, help="the folder for the zip (default: dist/ inside the program folder)")
    args = ap.parse_args(argv)
    try:
        r = build(args.root, args.out)
    except ReleaseError as e:
        print(f"\nThe release was NOT built.\n{e}", file=sys.stderr)
        return 1
    print(f"GazeWake {r.version}: release zip built.")
    print(f"  File:    {r.path}")
    print(f"  Files:   {len(r.names)}")
    print(f"  Size:    {r.size / 1024:.0f} KB ({r.size} bytes)")
    print(f"  SHA-256: {r.sha256}")
    print(f"  Left out on purpose: {len(r.left_out)} developer files (self-test pages and the technical check page); tests, tools and other documents are not part of the release.")
    print()
    print(hand_over_words(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
