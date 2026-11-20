"""The notices for other people's code, the logo, and the documents written for strangers.

1. THIRD_PARTY.md lists every file below gazewake/web/vendor/ with its licence and its sha512. This test recomputes the hashes and fails when a file there is
   changed, added or removed without a change to the table (shown on planted copies in a temporary folder: the real tree is never touched). A hash is taken of the
   file with every CRLF turned into LF, because git may write a file with Windows line ends into one working folder and with Unix line ends into another; the
   second hash column (the file as the npm package published it) must be the hash of the same file in one of the two line-end forms. The licence text in THIRD_PARTY.md
   must be the text of each LICENSE file.
2. assets/ holds text (the logo and the overview are SVG files) and, as the one kind of binary file, the PNG screenshots of made-up data in assets/screenshots/ that
   assets/screenshots/MANIFEST.txt lists with their sha256, size and dimensions: each is judged by the rule of the commit hook (tools/check_staged.py, rule 4), every
   listed picture must exist, and any other picture, font or binary file below assets/ is found. The pictures made from the logo (tools/make_logo_images.py) go to the
   git-ignored folder assets/build/. Each SVG has a title, a description, a viewBox, a background shape that covers it (so that it reads on a light and on
   a dark page) and no script, event handler, picture, link or outside reference. The release builder ships nothing from assets/.
3. The documents for strangers exist, every link in them points to a file that exists (the one GitHub address that is written relative to the repository, the
   issue chooser, is allowed in the README and nowhere else), the README claims nothing that the documents of the project contradict (the phrases of the roadmap's
   exit criterion are not used), shows no picture but the two SVG files, the listed screenshots and badge images from img.shields.io, has a table of contents whose every link reaches a
   heading, links the donate address that .github/FUNDING.yml holds, and names none of the guides that are for the repository only (the release zip holds the
   README; tests/test_release.py checks that); docs/README.md lists every document of docs/ and stays out of the release zip; every template warns not to attach
   real data, and the workflow file of GitHub Actions uses only the two official actions. None of it replaces a person reading the README and the consent
   wording before the repository is made public (and nobody has seen a badge drawn: they are pictures that a web service makes from the address).

All data here is made up (copies of the repository's own files). Run:  python -I -B -X utf8 tests/test_third_party.py"""
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import check_staged  # noqa: E402

VENDOR = "gazewake/web/vendor"
NOTICE = "THIRD_PARTY.md"
ROW = re.compile(r"^\|\s*`(?P<path>gazewake/web/vendor/[^`]+)`\s*\|(?P<rest>.*)\|\s*$")
HEX128 = re.compile(r"^[0-9a-f]{128}$")
PICTURE_SUFFIXES = {".png", ".ico", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".avif", ".tif", ".tiff", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".pdf", ".psd", ".icns"}


README_SVG_FILES = {"logo.svg": 10_000, "overview.svg": 12_000}                  # the SVG pictures of assets/ and the most characters each may have


def lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def crlf(data: bytes) -> bytes:
    return lf(data).replace(b"\n", b"\r\n")


def sha512(data: bytes) -> str:
    return hashlib.sha512(data).hexdigest()


def vendored_files(root: Path) -> list[str]:
    base = root / VENDOR
    if not base.is_dir():
        return []
    return [p.relative_to(root).as_posix() for p in sorted(base.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]


def table(text: str) -> tuple[dict[str, list[str]], list[str]]:
    """(path -> its cells after the path, paths that have more than one row) of the rows of the vendored-files table."""
    rows: dict[str, list[str]] = {}
    twice: list[str] = []
    for line in text.splitlines():
        m = ROW.match(line)
        if not m:
            continue
        if m["path"] in rows:
            twice.append(m["path"])
        rows[m["path"]] = [c.strip().strip("`").strip() for c in m["rest"].split("|")]
    return rows, twice


def check(root: Path) -> list[str]:
    """Plain sentences for everything in `root` that does not agree with THIRD_PARTY.md (empty list: all agrees)."""
    notice = root / NOTICE
    if not notice.is_file():
        return [f"{NOTICE} is missing"]
    text = lf(notice.read_bytes()).decode("utf-8")
    rows, twice = table(text)
    problems = [f"{NOTICE} has two rows for {p}" for p in twice]
    files = vendored_files(root)
    for rel in files:
        data = (root / rel).read_bytes()
        if b"\0" in data[:4096]:
            problems.append(f"{rel}: a binary file below vendor/ (text only; the commit hook refuses binary files)")
        if rel not in rows:
            problems.append(f"{rel}: no entry in {NOTICE} (add a row with its licence and its hashes)")
            continue
        cells = rows[rel]
        if len(cells) != 4:
            problems.append(f"{rel}: the row in {NOTICE} must have the cells what / licence / sha512 with LF line ends / sha512 as published")
            continue
        _what, licence, own, published = cells
        if not licence:
            problems.append(f"{rel}: the row in {NOTICE} names no licence")
        if not HEX128.match(own):
            problems.append(f"{rel}: the sha512 in {NOTICE} is not 128 hexadecimal characters")
        elif sha512(lf(data)) != own:
            problems.append(f"{rel}: the file was changed (its sha512 is not the one in {NOTICE}); if the change is meant, update the row and the vendor README")
        if published != "-":
            if not HEX128.match(published):
                problems.append(f"{rel}: the 'as published' sha512 in {NOTICE} is not 128 hexadecimal characters (or - for a file of this project)")
            elif published not in (sha512(lf(data)), sha512(crlf(data))):
                problems.append(f"{rel}: the 'as published' sha512 in {NOTICE} is not the hash of this file with LF or with CRLF line ends")
    problems += [f"{NOTICE} lists {rel}, which does not exist" for rel in rows if rel not in files]
    base = root / VENDOR
    if base.is_dir():
        for p in sorted(base.iterdir()):
            if p.is_file():
                problems.append(f"{p.relative_to(root).as_posix()}: lies directly in vendor/ (every library has a folder of its own with its LICENSE)")
            elif not (p / "LICENSE").is_file():
                problems.append(f"{p.relative_to(root).as_posix()}: a library folder without a LICENSE file")
            else:
                licence_text = lf((p / "LICENSE").read_bytes()).decode("utf-8", "replace").strip()
                if licence_text not in text:
                    problems.append(f"{NOTICE} does not hold the licence text of {p.name} word for word (it must be the text of {p.relative_to(root).as_posix()}/LICENSE)")
    if "no other third-party code" not in text.lower():
        problems.append(f"{NOTICE} no longer says that no other third-party code is copied into the repository")
    return problems


def screenshot_manifest(root: Path) -> dict:
    """What assets/screenshots/MANIFEST.txt lists (file name -> (sha256, width, height, bytes)); nothing when it is not there or is a link."""
    path = root / "assets" / "screenshots" / "MANIFEST.txt"
    if not path.is_file() or path.is_symlink():
        return {}
    return check_staged.parse_manifest(path.read_bytes().decode("utf-8", "replace"))[0]


def check_assets(root: Path) -> list[str]:
    """assets/ may hold text and, as the one binary kind, the PNG pictures of assets/screenshots/ that the manifest there lists: each is judged by the rule of the commit hook
    (tools/check_staged.py check_file, rule 4: a real, plain PNG of at most 3000 pixels and 300 KB, with exactly the listed sha256, size and dimensions), every listed
    picture must be there, and a symbolic link is refused. Any other picture, font or binary file is found. assets/build/ (the pictures that a script makes) is git-ignored and is not looked at."""
    problems = []
    base = root / "assets"
    if not base.is_dir():
        return ["assets/ is missing"]
    manifest = screenshot_manifest(root)
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if rel.startswith("assets/build/") or not (p.is_file() or p.is_symlink()):
            continue
        if p.is_symlink():
            problems.append(f"{rel}: a symbolic link")
            continue
        data = p.read_bytes()
        if rel.startswith(check_staged.SCREENSHOT_DIR) and p.suffix.lower() == ".png":
            problems += check_staged.check_file(rel, lambda d=data: d, len(data), (), manifest)
            continue
        if rel == check_staged.SCREENSHOT_MANIFEST:
            problems += check_staged.check_file(rel, lambda d=data: d, len(data), (), manifest)
        if p.suffix.lower() in PICTURE_SUFFIXES:
            problems.append(f"{rel}: a picture or font file that is not a listed PNG in {check_staged.SCREENSHOT_DIR}; the commit hook refuses it (the logo pictures are made by tools/make_logo_images.py into assets/build/)")
            continue
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: not UTF-8 text")
            continue
        if b"\0" in data:
            problems.append(f"{rel}: a binary file")
    problems += [f"{check_staged.SCREENSHOT_MANIFEST} lists {name}, which is not there" for name in sorted(manifest) if not (base / "screenshots" / name).is_file()]
    return problems


def check_svg(root: Path, name: str, limit: int) -> list[str]:
    """One of the pictures of the repository (assets/<name>): a plain SVG text with a title, a description, a viewBox and a background shape that covers it (so that it reads on a light and on a dark page), and no script, no picture, no link and no outside reference."""
    path = root / "assets" / name
    label = f"assets/{name}"
    if not path.is_file():
        return [f"{label} is missing"]
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return [f"{label} is not UTF-8 text"]
    problems = []
    box = re.search(r'viewBox="0 0 (\d+) (\d+)"', text)
    if not text.lstrip().startswith("<svg") or not box:
        problems.append(f"{label} is not an <svg> element with a viewBox")
    if len(text) > limit:
        problems.append(f"{label} is larger than {limit:,} characters: a picture of a few shapes does not need that")
    for label_of, rx in (("a script", r"<script"), ("an event handler", r"\bon[a-z]+\s*="), ("an embedded picture or page", r"<(image|foreignObject|iframe|object|embed)\b"),
                         ("a link (href)", r"href\s*="), ("a data: address", r"data:"), ("an @import", r"@import"), ("a style sheet", r"<style")):
        if re.search(rx, text, re.I):
            problems.append(f"{label} holds {label_of}")
    outside = [m for m in re.findall(r"https?://[^\s\"'<>)]+", text) if m != "http://www.w3.org/2000/svg"]
    if outside:
        problems.append(f"{label} names an outside address (only the SVG name space is allowed)")
    if [u for u in re.findall(r"url\(([^)]*)\)", text) if not u.strip("'\" ").startswith("#")]:
        problems.append(f"{label} has a url(...) that is not a reference inside the file")
    if not re.search(r"<title[ >]", text) or not re.search(r"<desc[ >]", text):
        problems.append(f"{label} has no <title> and <desc> (the words a screen reader says)")
    first_shape = re.search(r"<rect\b[^>]*>", text)
    if box and not (first_shape and re.search(rf'\bwidth="{box.group(1)}"', first_shape.group(0)) and re.search(rf'\bheight="{box.group(2)}"', first_shape.group(0))):
        problems.append(f"{label}: the first shape must be a background rectangle as large as the viewBox, so that the picture reads on a light and on a dark page")
    return problems


def check_logo(root: Path) -> list[str]:
    return check_svg(root, "logo.svg", 10_000)


class Notices(unittest.TestCase):
    def test_the_repository_agrees_with_its_notice(self):
        self.assertEqual(check(ROOT), [])

    def test_every_file_below_vendor_is_listed_and_the_known_ones_are_there(self):
        files = vendored_files(ROOT)
        rows, twice = table((ROOT / NOTICE).read_text(encoding="utf-8"))
        self.assertEqual(twice, [])
        self.assertEqual(sorted(rows), sorted(files))
        for name in ("leaflet.js", "leaflet.css", "LICENSE", "README.md"):
            self.assertIn(f"{VENDOR}/leaflet/{name}", rows)
        self.assertEqual({rows[f"{VENDOR}/leaflet/{n}"][1] for n in ("leaflet.js", "leaflet.css", "LICENSE")}, {"BSD-2-Clause"})
        self.assertIn("1.9.4", (ROOT / VENDOR / "leaflet" / "leaflet.js").read_text(encoding="utf-8")[:400])

    def test_the_hashes_of_the_published_files_are_the_ones_the_vendor_readme_pins(self):
        """The table of the vendor README is older: its numbers must say the same as the 'as published' column."""
        rows, _ = table((ROOT / NOTICE).read_text(encoding="utf-8"))
        readme = (ROOT / VENDOR / "leaflet" / "README.md").read_text(encoding="utf-8")
        for name in ("leaflet.js", "leaflet.css", "LICENSE"):
            m = re.search(rf"\|\s*`?{re.escape(name)}`?\s*\|\s*(\d+)\s*\|\s*`?([0-9a-f]{{128}})`?\s*\|", readme)
            self.assertIsNotNone(m, name)
            self.assertEqual(m.group(2), rows[f"{VENDOR}/leaflet/{name}"][3], name)


class Planted(unittest.TestCase):
    """The check must fail on a copy that was changed on purpose (and stay quiet when only the line ends differ)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw_third_party_", ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.tree = Path(self.tmp.name) / "tree"
        (self.tree / "gazewake" / "web").mkdir(parents=True)
        shutil.copytree(ROOT / VENDOR, self.tree / VENDOR)
        shutil.copy2(ROOT / NOTICE, self.tree / NOTICE)
        self.js = self.tree / VENDOR / "leaflet" / "leaflet.js"
        self.assertEqual(check(self.tree), [], "the copy must start clean, or the planted changes prove nothing")

    def said(self, needle):
        problems = check(self.tree)
        self.assertTrue(any(needle in p for p in problems), problems)
        return problems

    def test_one_changed_byte_fails(self):
        data = bytearray(self.js.read_bytes())
        data[len(data) // 2] ^= 1
        self.js.write_bytes(bytes(data))
        self.said("leaflet.js: the file was changed")

    def test_a_changed_licence_file_fails(self):
        lic = self.tree / VENDOR / "leaflet" / "LICENSE"
        lic.write_bytes(lic.read_bytes().replace(b"Agafonkin", b"Somebody Else"))
        problems = self.said("LICENSE: the file was changed")
        self.assertTrue(any("licence text" in p for p in problems), problems)

    def test_a_new_file_without_an_entry_fails(self):
        (self.tree / VENDOR / "leaflet" / "extra.js").write_text("// made up\n", encoding="utf-8")
        self.said("extra.js: no entry")

    def test_a_new_library_without_an_entry_and_without_a_licence_fails(self):
        (self.tree / VENDOR / "other").mkdir()
        (self.tree / VENDOR / "other" / "other.js").write_text("// made up\n", encoding="utf-8")
        problems = self.said("other.js: no entry")
        self.assertTrue(any("without a LICENSE" in p for p in problems), problems)

    def test_a_binary_file_below_vendor_fails(self):
        (self.tree / VENDOR / "leaflet" / "marker.dat").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        self.said("a binary file")

    def test_a_missing_file_fails(self):
        (self.tree / VENDOR / "leaflet" / "leaflet.css").unlink()
        self.said("lists gazewake/web/vendor/leaflet/leaflet.css, which does not exist")

    def test_a_row_that_was_deleted_fails(self):
        notice = self.tree / NOTICE
        kept = [ln for ln in notice.read_text(encoding="utf-8").splitlines(keepends=True) if "leaflet/leaflet.css`" not in ln]
        notice.write_text("".join(kept), encoding="utf-8")
        self.said("leaflet.css: no entry")

    def test_a_row_twice_fails(self):
        notice = self.tree / NOTICE
        lines = notice.read_text(encoding="utf-8").splitlines(keepends=True)
        row = next(ln for ln in lines if "leaflet/leaflet.css`" in ln)
        notice.write_text("".join(lines) + row, encoding="utf-8")
        self.said("two rows")

    def test_a_wrong_hash_in_the_notice_fails(self):
        notice = self.tree / NOTICE
        text = notice.read_text(encoding="utf-8")
        own = table(text)[0][f"{VENDOR}/leaflet/leaflet.js"][2]
        notice.write_text(text.replace(own, ("1" if own[0] != "1" else "2") + own[1:], 1), encoding="utf-8")
        self.said("leaflet.js: the file was changed")

    def test_a_wrong_published_hash_in_the_notice_fails(self):
        notice = self.tree / NOTICE
        text = notice.read_text(encoding="utf-8")
        published = table(text)[0][f"{VENDOR}/leaflet/leaflet.css"][3]
        notice.write_text(text.replace(published, ("1" if published[0] != "1" else "2") + published[1:], 1), encoding="utf-8")
        self.said("leaflet.css: the 'as published' sha512")

    def test_a_changed_licence_text_in_the_notice_fails(self):
        notice = self.tree / NOTICE
        notice.write_text(notice.read_text(encoding="utf-8").replace("Volodymyr Agafonkin", "Somebody Else"), encoding="utf-8")
        self.said("does not hold the licence text of leaflet")

    def test_a_notice_that_dropped_its_promise_fails(self):
        notice = self.tree / NOTICE
        notice.write_text(notice.read_text(encoding="utf-8").replace("No other third-party code", "Some other code"), encoding="utf-8")
        self.said("no longer says")

    def test_a_missing_notice_fails(self):
        (self.tree / NOTICE).unlink()
        self.assertEqual(check(self.tree), [f"{NOTICE} is missing"])

    def test_line_ends_alone_are_not_a_change(self):
        for convert in (crlf, lf):
            for p in (self.tree / VENDOR).rglob("*"):
                if p.is_file():
                    p.write_bytes(convert(p.read_bytes()))
            self.assertEqual(check(self.tree), [], convert.__name__)


class Assets(unittest.TestCase):
    def test_the_only_binary_files_below_assets_are_manifest_listed_pngs_in_the_screenshot_folder(self):
        self.assertEqual(check_assets(ROOT), [])
        binary = []
        for p in sorted((ROOT / "assets").rglob("*")):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_file() and not rel.startswith("assets/build/") and (p.suffix.lower() in PICTURE_SUFFIXES or b"\0" in p.read_bytes()):
                binary.append(rel)
        manifest = screenshot_manifest(ROOT)
        for rel in binary:
            self.assertRegex(rel, r"^assets/screenshots/[A-Za-z0-9][A-Za-z0-9_-]*\.png$", f"{rel} is a binary file that is not a screenshot")
            self.assertIn(rel.rsplit("/", 1)[-1], manifest, f"{rel} is not listed in assets/screenshots/MANIFEST.txt")
        self.assertEqual(sorted(r.rsplit("/", 1)[-1] for r in binary), sorted(n for n in manifest if (ROOT / "assets" / "screenshots" / n).is_file()), "every listed picture is a file and every picture is listed")

    def test_every_tracked_picture_of_the_screenshot_folder_is_listed_and_every_listing_is_tracked(self):
        try:
            r = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "assets"], cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git is not available")
        if r.returncode != 0:
            self.skipTest("this folder is not a git working folder")
        names = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n and (ROOT / n).is_file()]
        pictures = sorted(n.rsplit("/", 1)[-1] for n in names if n.startswith("assets/screenshots/") and n.lower().endswith(".png"))
        self.assertEqual(pictures, sorted(n for n in screenshot_manifest(ROOT) if (ROOT / "assets" / "screenshots" / n).is_file()))
        stray = [n for n in names if n.lower().endswith(tuple(PICTURE_SUFFIXES)) and not (n.startswith("assets/screenshots/") and n.lower().endswith(".png"))]
        self.assertEqual(stray, [], "a picture or font file below assets/ outside the screenshot folder")

    def test_the_release_builder_ships_nothing_from_assets(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("gw_make_release_for_assets", ROOT / "tools" / "make_release.py")
        release = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = release
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(release)
        self.assertEqual([n for n in release.FIXED_FILES if n.startswith("assets/") or n.lower().endswith(".png")], [])
        self.assertEqual(release.PACKAGE, "gazewake")                                                              # the one folder that is walked
        self.assertNotIn(".png", release.PACKAGE_SUFFIXES)
        with tempfile.TemporaryDirectory(prefix="gw_rel_assets_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "gazewake").mkdir()
            (root / "gazewake" / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00")
            (root / "assets" / "screenshots").mkdir(parents=True)
            (root / "assets" / "screenshots" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00")
            for name in release.FIXED_FILES:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("x\n", encoding="utf-8")
            with self.assertRaises(release.ReleaseError):                                                         # a picture inside the program is a refusal, not a file to pack
                release.collect(root)
            (root / "gazewake" / "x.png").unlink()
            files, _left_out = release.collect(root)
            self.assertEqual([n for n in files if n.startswith("assets/")], [], "a picture of assets/screenshots/ must not go into the release")

    def test_the_logo_is_plain_and_safe(self):
        self.assertEqual(check_logo(ROOT), [])
        self.assertTrue((ROOT / "assets" / "logo.svg").is_file())

    def test_every_svg_picture_is_plain_and_safe(self):
        for name, limit in README_SVG_FILES.items():
            self.assertEqual(check_svg(ROOT, name, limit), [], name)
        self.assertEqual(sorted(p.name for p in (ROOT / "assets").glob("*.svg")), sorted(README_SVG_FILES), "every SVG in assets/ is checked above")

    def test_an_svg_without_title_or_background_or_with_a_style_sheet_is_found(self):
        good = (ROOT / "assets" / "overview.svg").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="gw_svg_", ignore_cleanup_errors=True) as tmp:
            tree = Path(tmp)
            (tree / "assets").mkdir()
            for label, bad in (("no title", re.sub(r"<title[^>]*>.*?</title>", "", good, flags=re.S)),
                               ("no description", re.sub(r"<desc[^>]*>.*?</desc>", "", good, flags=re.S)),
                               ("no background", good.replace('<rect width="1000" height="530" rx="24" fill="url(#bg)"/>', "", 1)),
                               ("small background", good.replace('<rect width="1000" height="530"', '<rect width="900" height="530"', 1)),
                               ("style sheet", good.replace("</defs>", "<style>text{fill:red}</style></defs>", 1)),
                               ("link", good.replace("</svg>", '<a href="https://example.invalid/"></a></svg>')),
                               ("raster", good.replace("</svg>", '<image width="1" height="1"/></svg>'))):
                self.assertNotEqual(bad, good, f"{label}: the change did not change the picture, so it proves nothing")
                (tree / "assets" / "overview.svg").write_text(bad, encoding="utf-8")
                self.assertNotEqual(check_svg(tree, "overview.svg", README_SVG_FILES["overview.svg"]), [], label)
            (tree / "assets" / "overview.svg").write_text(good, encoding="utf-8")
            self.assertEqual(check_svg(tree, "overview.svg", README_SVG_FILES["overview.svg"]), [])

    def test_the_built_pictures_are_ignored_by_git(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("assets/build/", [ln.strip() for ln in lines])
        for name in ("logo_1024.png", "favicon.ico", "social_preview.png"):
            try:
                r = subprocess.run(["git", "check-ignore", "-q", f"assets/build/{name}"], cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
            except (OSError, subprocess.SubprocessError):
                self.skipTest("git is not available")
            if r.returncode == 128:
                self.skipTest("this folder is not a git working folder")
            self.assertEqual(r.returncode, 0, f"git does not ignore assets/build/{name}, which tools/make_logo_images.py makes")

    def test_a_picture_below_assets_is_found(self):
        with tempfile.TemporaryDirectory(prefix="gw_assets_", ignore_cleanup_errors=True) as tmp:
            tree = Path(tmp)
            (tree / "assets" / "build").mkdir(parents=True)
            shutil.copy2(ROOT / "assets" / "logo.svg", tree / "assets" / "logo.svg")
            (tree / "assets" / "build" / "logo_1024.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00")          # the folder of built pictures is not looked at
            self.assertEqual(check_assets(tree), [])
            (tree / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00")
            (tree / "assets" / "notes.txt").write_bytes(b"ok\x00\x01")
            problems = check_assets(tree)
            self.assertEqual(len(problems), 2, problems)
            self.assertTrue(any("logo.png" in p for p in problems) and any("notes.txt" in p for p in problems), problems)

    def test_a_listed_screenshot_is_allowed_and_everything_else_that_is_binary_is_found(self):
        png = make_png(8, 6, lambda x, y: (x * 20, y * 30, 7, 255))
        other = make_png(8, 6, lambda x, y: (x * 20, y * 30, 9, 255))
        line = f"{hashlib.sha256(png).hexdigest()}  main_view.png  8x6  {len(png)}\n"
        with tempfile.TemporaryDirectory(prefix="gw_shots_", ignore_cleanup_errors=True) as tmp:
            tree = Path(tmp)
            shots = tree / "assets" / "screenshots"
            shots.mkdir(parents=True)
            shutil.copy2(ROOT / "assets" / "logo.svg", tree / "assets" / "logo.svg")
            (shots / "MANIFEST.txt").write_text("# made-up demo data only\n" + line, encoding="utf-8")
            (shots / "main_view.png").write_bytes(png)
            self.assertEqual(check_assets(tree), [])
            cases = {"an unlisted picture": ("assets/screenshots/other.png", png), "a changed picture": ("assets/screenshots/main_view.png", other),
                     "a picture in a subfolder": ("assets/screenshots/sub/main_view.png", png), "a picture beside the logo": ("assets/main_view.png", png),
                     "a picture with metadata": ("assets/screenshots/main_view.png", with_text_chunk(png)),
                     "a jpeg in the screenshot folder": ("assets/screenshots/shot.jpg", b"\xff\xd8\xff\xe0\0\x10JFIF"), "a font": ("assets/screenshots/f.woff2", b"wOF2\0\0")}
            for label, (rel, data) in cases.items():
                with self.subTest(label):
                    path = tree / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    original = path.read_bytes() if path.exists() else None
                    path.write_bytes(data)
                    self.assertTrue(check_assets(tree), label)
                    if original is None:
                        path.unlink()
                    else:
                        path.write_bytes(original)
                    self.assertEqual(check_assets(tree), [], f"{label}: the tree did not go back to good")
            (shots / "MANIFEST.txt").write_text("# made-up demo data only\n" + line + line.replace("main_view", "gone").replace(hashlib.sha256(png).hexdigest(), hashlib.sha256(other).hexdigest()), encoding="utf-8")
            self.assertTrue(any("gone.png" in p and "not there" in p for p in check_assets(tree)), "a listed picture that is not a file is found")
            (shots / "MANIFEST.txt").write_text("this is not a manifest line\n" + line, encoding="utf-8")
            self.assertTrue(any("line 1" in p for p in check_assets(tree)), "a line of the manifest that cannot be read is found")

    def test_a_symbolic_link_below_assets_is_found(self):
        with tempfile.TemporaryDirectory(prefix="gw_assets_link_", ignore_cleanup_errors=True) as tmp:
            tree = Path(tmp)
            (tree / "assets").mkdir()
            shutil.copy2(ROOT / "assets" / "logo.svg", tree / "assets" / "logo.svg")
            try:
                (tree / "assets" / "again.svg").symlink_to(tree / "assets" / "logo.svg")
            except (OSError, NotImplementedError):
                self.skipTest("this PC does not let a program make a symbolic link")
            self.assertTrue(any("again.svg" in p and "symbolic link" in p for p in check_assets(tree)))

    def test_a_logo_with_a_script_or_an_outside_reference_is_found(self):
        good = (ROOT / "assets" / "logo.svg").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="gw_logo_", ignore_cleanup_errors=True) as tmp:
            tree = Path(tmp)
            (tree / "assets").mkdir()
            for label, bad in (("script", good.replace("</svg>", "<script>1</script></svg>")),
                               ("handler", good.replace("<rect ", '<rect onload="x()" ', 1)),
                               ("href", good.replace("</svg>", '<a href="x"></a></svg>')),
                               ("outside", good.replace("<defs>", '<defs><!-- https://example.invalid/x -->', 1)),
                               ("url", good.replace("url(#bg)", "url(https://example.invalid/bg)", 1)),
                               ("no viewBox", good.replace('viewBox="0 0 256 256"', "")),
                               ("image", good.replace("</svg>", '<image width="1" height="1"/></svg>'))):
                (tree / "assets" / "logo.svg").write_text(bad, encoding="utf-8")
                self.assertNotEqual(check_logo(tree), [], label)
            (tree / "assets" / "logo.svg").write_text(good, encoding="utf-8")
            self.assertEqual(check_logo(tree), [])


def make_png(width: int, height: int, pixel, filters=(0,), rgb: bool = False) -> bytes:
    """An 8-bit RGBA PNG (RGB without alpha when `rgb`) whose pixel (x, y) is pixel(x, y); row y is written with the row filter filters[y % len(filters)] (0 none, 1 sub, 2 up, 3 average, 4 Paeth)."""
    import struct
    import zlib
    step = 3 if rgb else 4
    rows = [bytes(v for x in range(width) for v in pixel(x, y)[:step]) for y in range(height)]
    out = bytearray()
    for y, row in enumerate(rows):
        kind = filters[y % len(filters)]
        prev = rows[y - 1] if y else bytes(len(row))
        out.append(kind)
        for i, value in enumerate(row):
            left = row[i - step] if i >= step else 0
            up = prev[i]
            upleft = prev[i - step] if i >= step else 0
            if kind == 0:
                guess = 0
            elif kind == 1:
                guess = left
            elif kind == 2:
                guess = up
            elif kind == 3:
                guess = (left + up) // 2
            else:
                p0 = left + up - upleft
                distances = (abs(p0 - left), abs(p0 - up), abs(p0 - upleft))
                guess = (left, up, upleft)[distances.index(min(distances))]
            out.append((value - guess) & 255)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2 if rgb else 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(out))) + chunk(b"IEND", b"")


def with_text_chunk(png: bytes) -> bytes:
    """The same PNG with a tEXt chunk (a comment, with the right checksum) before its end chunk."""
    import struct
    import zlib
    body = b"Comment\0written by a person"
    chunk = struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body))
    return png[:-12] + chunk + png[-12:]


def rounded(width: int, height: int):
    """A picture with transparent corners and an opaque middle (the shape of the logo's pictures)."""
    def pixel(x, y):
        corner = (x < 20 or x >= width - 20) and (y < 20 or y >= height - 20)
        return (0, 0, 0, 0) if corner else (30, 60, 110, 255)
    return pixel


class LogoTool(unittest.TestCase):
    """tools/make_logo_images.py: the parts that need no browser (the picture reader, the ICO file, the checks, the lock) on hand-made bytes."""

    @classmethod
    def setUpClass(cls):
        import make_logo_images
        cls.tool = make_logo_images

    def test_the_png_reader_undoes_every_row_filter(self):
        def pixel(x, y):
            return ((x * 37 + y * 11) % 256, (x * 5 + y * 91) % 256, (x * y * 13 + 7) % 256, (200 + x * 3 - y * 7) % 256)
        wanted = [(x, y) for x in range(7) for y in range(10)]
        for filters in ((0,), (1,), (2,), (3,), (4,), (0, 1, 2, 3, 4), (4, 3, 2, 1, 0, 4)):
            png = make_png(7, 10, pixel, filters)
            self.assertEqual(self.tool.png_header(png), (7, 10))
            self.assertEqual(self.tool.png_pixels(png, wanted), [pixel(x, y) for x, y in wanted], filters)

    def test_the_png_reader_reads_a_picture_without_an_alpha_channel_as_opaque(self):
        def pixel(x, y):
            return ((x * 37 + y * 11) % 256, (x * 5 + y * 91) % 256, (x * y * 13 + 7) % 256, 0)
        wanted = [(x, y) for x in range(7) for y in range(10)]
        for filters in ((0,), (1,), (2,), (3,), (4,), (0, 1, 2, 3, 4)):
            png = make_png(7, 10, pixel, filters, rgb=True)
            self.assertEqual(self.tool.png_pixels(png, wanted), [(*pixel(x, y)[:3], 255) for x, y in wanted], filters)

    def test_the_png_reader_refuses_what_it_cannot_read(self):
        with self.assertRaises(self.tool.LogoError):
            self.tool.png_header(b"not a picture at all, not a picture at all")
        png = make_png(4, 4, lambda x, y: (0, 0, 0, 255))
        with self.assertRaises(self.tool.LogoError):
            self.tool.png_pixels(png, [(4, 0)])
        with self.assertRaises(self.tool.LogoError):
            self.tool.png_pixels(png, [(0, 4)])
        grey = bytearray(png)
        grey[25] = 0                                                   # colour type 0 (grey) instead of 6
        with self.assertRaisesRegex(self.tool.LogoError, "colour type 0"):
            self.tool.png_header(bytes(grey))
        with self.assertRaises(self.tool.LogoError):
            self.tool.png_header(bytes(grey))

    def test_the_ico_file_has_the_right_directory_and_reads_back(self):
        import struct
        pictures = {size: make_png(size, size, lambda x, y: (1, 2, 3, 255)) for size in self.tool.ICON_SIZES}
        ico = self.tool.pack_ico(pictures)
        self.assertEqual(struct.unpack("<HHH", ico[:6]), (0, 1, 4))
        widths = [ico[6 + 16 * i] for i in range(4)]
        self.assertEqual(widths, [16, 32, 48, 0])                      # 256 is written as 0
        for i, size in enumerate(sorted(pictures)):
            w, h, colours, reserved, planes, bits, length, offset = struct.unpack("<BBBBHHII", ico[6 + 16 * i:22 + 16 * i])
            self.assertEqual((w, h, colours, reserved, planes, bits), (size & 255, size & 255, 0, 0, 1, 32))
            self.assertEqual(ico[offset:offset + length], pictures[size])
        self.assertEqual(self.tool.read_ico(ico), pictures)
        for bad in (0, 257):
            with self.assertRaises(self.tool.LogoError):
                self.tool.pack_ico({bad: b"x"})

    def good_set(self):
        logos = {size: make_png(size, size, rounded(size, size)) for size in self.tool.LOGO_SIZES}
        ico = self.tool.pack_ico({size: make_png(size, size, rounded(size, size)) for size in self.tool.ICON_SIZES})
        social = make_png(*self.tool.SOCIAL, lambda x, y: (10, 19, 34, 255))
        return logos, ico, social

    def test_the_checks_accept_good_pictures_and_find_bad_ones(self):
        logos, ico, social = self.good_set()
        self.assertEqual(self.tool.check_pictures(logos, ico, social), [])
        opaque = dict(logos)
        opaque[1024] = make_png(1024, 1024, lambda x, y: (30, 60, 110, 255))                    # no transparent corners
        self.assertTrue(any("logo_1024.png" in p and "alpha" in p for p in self.tool.check_pictures(opaque, ico, social)))
        wrong = dict(logos)
        wrong[512] = make_png(256, 256, rounded(256, 256))
        self.assertTrue(any("logo_512.png is not 512" in p for p in self.tool.check_pictures(wrong, ico, social)))
        short_ico = self.tool.pack_ico({size: make_png(size, size, rounded(size, size)) for size in (16, 32, 48)})
        self.assertTrue(any("favicon.ico holds the sizes" in p for p in self.tool.check_pictures(logos, short_ico, social)))
        self.assertTrue(any("social_preview.png is not" in p for p in self.tool.check_pictures(logos, ico, make_png(640, 320, lambda x, y: (10, 19, 34, 255)))))
        self.assertTrue(any("dark-blue" in p for p in self.tool.check_pictures(logos, ico, make_png(*self.tool.SOCIAL, lambda x, y: (250, 250, 250, 255)))))

    def test_the_pages_hold_the_logo_and_refuse_a_script(self):
        svg = (ROOT / "assets" / "logo.svg").read_text(encoding="utf-8")
        page = self.tool.logo_page(svg, 128)
        self.assertIn("<svg", page)
        self.assertIn("width:128px", page)
        social = self.tool.social_page(svg)
        self.assertIn(">GazeWake<", social)
        self.assertIn(self.tool.TAGLINE, social)
        self.assertFalse(hasattr(self.tool, "FOOTER"), "the card holds the logo, the name and the tagline only")
        self.assertNotIn('id="foot"', social)
        for word in ("preview", "validated", "affiliat", "real recordings"):
            self.assertNotIn(word, social.lower(), word)
        self.assertEqual(social.count("<div"), 3, "the box of the logo, the box of the texts, the tagline: nothing else is on the card")
        for bad in ("<svg><script>1</script></svg>", "no svg here"):
            with self.assertRaises(self.tool.LogoError):
                self.tool.logo_page(bad, 128)

    def test_the_lock_folder_is_held_while_the_block_runs_and_removed_after_an_error(self):
        with tempfile.TemporaryDirectory(prefix="gw_lock_", ignore_cleanup_errors=True) as tmp:
            lock = str(Path(tmp) / "edge.lock")
            with self.tool.edge_lock(lock):
                self.assertTrue(Path(lock).is_dir())
                with self.assertRaises(self.tool.LogoError):                  # a second run finds the lock and gives up after its tries
                    with self.tool.edge_lock(lock, wait_s=0.01, tries=2):
                        self.fail("the lock was not held")
                self.assertTrue(Path(lock).is_dir(), "the second run must not remove the first run's lock")
            self.assertFalse(Path(lock).exists())
            with self.assertRaises(RuntimeError):
                with self.tool.edge_lock(lock):
                    raise RuntimeError("the run failed")
            self.assertFalse(Path(lock).exists())
            with self.tool.edge_lock(None):
                pass

    def test_the_memory_reading_is_a_number_or_nothing(self):
        free = self.tool.free_memory_gb()
        self.assertTrue(free is None or free > 0)


PUBLIC_DOCS = ("README.md", "docs/README.md", "SECURITY.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "THIRD_PARTY.md", ".github/PULL_REQUEST_TEMPLATE.md",
               ".github/ISSUE_TEMPLATE/bug_report.md", ".github/ISSUE_TEMPLATE/feature_request.md")
GITHUB_RELATIVE_LINKS = {"README.md": {"../../issues/new/choose"}}                 # written relative to the repository page so that no repository name is in the file; GitHub resolves it, a folder on disk does not
SHIELDS = "https://img.shields.io/badge/"                                           # the only outside address that a picture of the README may come from
LINK = re.compile(r"""\]\(\s*<?([^)\s>]+)>?[^)]*\)|(?:href|src)\s*=\s*["']([^"']+)["']""")
REPOSITORY_ONLY_GUIDES = ("STIMULUS.md", "LIVE_INPUT.md", "VOICE.md", "FACE.md")        # the README is in the release zip; the release test refuses a mention of the first, second and fourth
SENTENCES_THE_ROADMAP_CHECKS_FOR = ("does not record", "runs no surveys", "no face", "no voice")
OLD_STATEMENTS = ("private repository", "not been tried on another pc", "has not been tried on another pc", "works end to end")


def links_of(doc: Path) -> list[str]:
    out = []
    for m in LINK.finditer(doc.read_text(encoding="utf-8")):
        target = (m.group(1) or m.group(2) or "").strip()
        if target and not re.match(r"(?i)^([a-z][a-z0-9+.-]*:|#|//)", target):
            out.append(target.split("#", 1)[0])
    return [t for t in out if t]


class PublicDocuments(unittest.TestCase):
    def text(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def test_the_documents_for_strangers_exist(self):
        for name in PUBLIC_DOCS + (".github/workflows/tests.yml", ".github/ISSUE_TEMPLATE/config.yml", ".github/FUNDING.yml", "assets/overview.svg"):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_every_link_points_to_a_file_that_exists(self):
        for name in PUBLIC_DOCS:
            here = (ROOT / name).parent
            for target in links_of(ROOT / name):
                if target in GITHUB_RELATIVE_LINKS.get(name, ()):
                    continue
                self.assertTrue((here / target).exists(), f"{name} links to {target}, which does not exist")

    def test_only_the_readme_may_use_a_github_relative_link_and_only_the_listed_ones(self):
        for name in PUBLIC_DOCS:
            outside = [t for t in links_of(ROOT / name) if t.startswith("../") and not (ROOT / name).parent.joinpath(t).exists()]
            self.assertEqual(sorted(set(outside) - GITHUB_RELATIVE_LINKS.get(name, set())), [], name)
        self.assertIn("../../issues/new/choose", links_of(ROOT / "README.md"), "the README links the issue chooser")

    def test_the_readme_links_the_documents_a_stranger_needs(self):
        targets = set(links_of(ROOT / "README.md"))
        for needed in ("assets/logo.svg", "assets/overview.svg", "LICENSE", "THIRD_PARTY.md", "SECURITY.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "docs/USER_GUIDE.md",
                       "docs/DATA_POLICY.md", "docs/README.md"):
            self.assertIn(needed, targets)

    def test_the_readme_says_what_a_stranger_must_know_first(self):
        text = self.text("README.md")
        low = text.lower()
        for needle in ("MIT", "not validated", "Pupil Labs", "made-up", "Windows 11", "Python 3.11", "OpenStreetMap", "--data-root", "--zip",
                       "run_gazewake.py", "Start_GazeWake.bat", "tools/run_tests.py"):
            self.assertIn(needle.lower(), low, needle)
        self.assertTrue(text.lstrip().startswith("<div align=\"center\">") and "assets/logo.svg" in text.split("\n# GazeWake", 1)[0], "the header is centred and the logo is above the name")
        header = text.split("\n</div>", 1)[0]
        self.assertIn("\n# GazeWake\n", header, "the name is a heading inside the centred header")
        for needle in ("#install-and-start", "docs/USER_GUIDE.md", "../../issues/new/choose", "Donate with PayPal", "optional", "is free"):
            self.assertIn(needle, header, f"the buttons of the header: {needle}")
        for needle in ("MIT", "Python 3.11", "Windows 11", "standard library"):
            self.assertIn(needle.lower(), header.lower(), f"the badges of the header: {needle}")

    def test_the_readme_uses_no_sentence_that_a_shipped_feature_contradicts(self):
        low = self.text("README.md").lower()
        for phrase in SENTENCES_THE_ROADMAP_CHECKS_FOR + OLD_STATEMENTS:
            self.assertNotIn(phrase, low, phrase)

    def test_the_readme_names_no_guide_that_is_for_the_repository_only(self):
        text = self.text("README.md")
        for name in REPOSITORY_ONLY_GUIDES:
            self.assertNotIn(name, text, name)

    def test_the_readme_shows_the_two_svg_files_the_listed_screenshots_and_badges_and_no_other_picture(self):
        text = self.text("README.md")
        pictures = [a or b for a, b in re.findall(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)|<img[^>]*\bsrc=\"([^\"]+)\"", text)]
        local = [p for p in pictures if not re.match(r"(?i)^[a-z][a-z0-9+.-]*:", p)]
        remote = [p for p in pictures if p not in local]
        shots = [p for p in local if p.startswith("assets/screenshots/")]
        self.assertEqual(sorted(p for p in local if p not in shots), ["assets/logo.svg", "assets/overview.svg"], "the only other pictures from the repository are the two SVG files, each once")
        self.assertEqual(len(shots), len(set(shots)), "each screenshot is shown once")
        manifest = screenshot_manifest(ROOT)
        for p in shots:
            self.assertRegex(p, r"^assets/screenshots/[A-Za-z0-9][A-Za-z0-9_-]*\.png$", p)
            self.assertIn(p.rsplit("/", 1)[-1], manifest, f"{p} is shown in the README but not listed in assets/screenshots/MANIFEST.txt")
            self.assertTrue((ROOT / p).is_file(), p)
        self.assertTrue(remote, "the badges")
        for url in remote:
            self.assertTrue(url.startswith(SHIELDS), f"a picture that does not come from the badge service: {url[:60]}")
            self.assertNotIn("data:", url)
            self.assertNotRegex(url.split("?", 1)[0], r"(?i)\.(png|jpe?g|gif|webp|bmp|ico)$")
            self.assertNotRegex(url, r"[()\s]", "a badge address with a bracket or a space breaks the Markdown link")
        for p in local:
            if p not in shots:
                self.assertTrue(p.endswith(".svg") and (ROOT / p).is_file(), p)
        self.assertNotRegex(text, r"(?i)<(script|iframe|video|audio|object|embed|picture|source)\b", "the README holds no script or media element")

    def test_the_readme_shows_every_listed_screenshot_once_in_its_gallery_with_the_made_up_sentence(self):
        """The hero picture (the viewer) comes right after the one-sentence introduction and before the contents; the other listed pictures are in the table below the heading
        'See it in action', which is the first entry of the contents and the first section; every picture there links to its own full-size file; one sentence says that all show made-up data."""
        text = self.text("README.md")
        manifest = set(screenshot_manifest(ROOT))
        self.assertTrue(manifest, "the manifest lists pictures")
        shown = re.findall(r'<img[^>]*\bsrc="assets/screenshots/([^"]+)"', text)
        self.assertEqual(sorted(shown), sorted(manifest), "the README shows exactly the pictures that the manifest lists, each once")
        for name in manifest:
            self.assertIn(f'<a href="assets/screenshots/{name}" title="Open the full-size picture"><img src="assets/screenshots/{name}"', text, f"{name} links to itself at full size")
        hero, rest = text.split("\n## Contents\n", 1)
        self.assertEqual(re.findall(r'<img[^>]*\bsrc="assets/screenshots/([^"]+)"', hero), ["viewer.png"], "the hero picture is the viewer, above the contents")
        self.assertIn('It is free and licensed under the [MIT licence](LICENSE).\n\n<p align="center">\n  <a href="assets/screenshots/viewer.png"', hero, "the hero follows the introduction")
        self.assertIn('width="900"', hero)
        contents, body = rest.split("\n## ", 1)
        self.assertTrue(contents.lstrip().startswith("- [See it in action](#see-it-in-action)"), "the first entry of the contents")
        self.assertTrue(body.startswith("See it in action\n"), "the first section is the gallery")
        gallery = body.split("\n## ", 1)[0]
        self.assertIn("All screenshots show made-up demo data (no real recording, person or place).", gallery)
        self.assertEqual(gallery.count("All screenshots show"), 1, "one sentence")
        self.assertEqual(len(re.findall(r"<img\b", gallery)), len(manifest) - 1, "every other picture is in the gallery")
        self.assertIn("<table>", gallery)
        self.assertNotRegex(gallery, r"(?i)\b\d+(?:[.,]\d+)?\s?(?:%|bpm|m/s|min\b|ms\b)", "the captions quote no number of a picture")

    def test_the_readme_has_no_preview_banner_and_no_statement_about_who_it_is_not_affiliated_with(self):
        """The owner asked (2026-11-20) for the Preview part to go and said that no statement of non-affiliation is wanted. What stays are the facts: the status table, the
        words about what was and was not checked (in the introduction of the status section), the Face and scene-video wording, the map-tile sentence, consent, one shared clock."""
        text = self.text("README.md")
        low = text.lower()
        self.assertNotRegex(low, r"(?m)^#{1,6}\s+preview\b")
        self.assertNotIn("(#preview)", low)
        for phrase in ("is a preview", "a public preview", "this preview", "status: preview", "**preview", "preview. not validated", "preview, not validated"):
            self.assertNotIn(phrase, low, f"the README does not call the project a preview ({phrase})")
        self.assertNotRegex(low, r"\b(?:is|as|a|the|public)\s+preview\s*[.:,;(*]", "the README does not call the project a preview (a product feature such as a stimulus or import preview may use the word)")
        self.assertNotIn("status-preview", low)
        for word in ("affiliat", "endorsed by", "sponsored by", "independent project"):
            self.assertNotIn(word, low, word)
        for name in ("THIRD_PARTY.md", "CONTRIBUTING.md", "SECURITY.md", "docs/HAND_OVER.md", "assets/overview.svg", "tools/make_logo_images.py"):
            doc = self.text(name).lower()
            self.assertNotIn("affiliat", doc, name)
            self.assertNotRegex(re.sub(r"social[ _-]preview", "", doc), r"\bpreview\b", f"{name} does not call the project a preview (GitHub's social preview picture is a feature of the host, not a status)")
        self.assertIn("names of their owners, used to say which files GazeWake reads", text)
        self.assertIn("names of other people's products, used here only to say what GazeWake reads or works with.", self.text("THIRD_PARTY.md"))
        status = text.split("## Status of each feature", 1)[1].split("\n## ", 1)[0]
        for needle in ("Everything was built and tested on made-up data and is not validated on real recordings", "No row below has been confirmed on a real recording",
                       "nobody has checked on a real recording that the gaze marks sit on the right things", "not compared with the manufacturer's cloud software or with commercial analysis platforms",
                       "Do not rely on a number from GazeWake", "a few aggregate counts", "no real recording, no picture from one and no data row of one is in this repository"):
            self.assertIn(needle, status, needle)
        self.assertIn("| Feature | Built and tested on | Still needs |", status, "the honest status table stays")
        self.assertGreaterEqual(status.count("\n| "), 12, "a row for each feature")
        for needle in ("the eye tracker's own streams (video, gaze, events) share one exact clock", "one shared timeline", "a byte-identical copy of it is refused, but a re-encoded copy is not recognised", "tile.openstreetmap.org",
                       "GazeWake cannot check consent"):
            self.assertIn(needle, text, needle)

    def test_every_picture_of_the_readme_has_a_description(self):
        text = self.text("README.md")
        for tag in re.findall(r"<img\b[^>]*>", text):
            self.assertRegex(tag, r'\balt="[^"]{8,}"', tag[:80])
        for alt in re.findall(r"!\[([^\]]*)\]\(", text):
            self.assertGreaterEqual(len(alt), 8, alt)

    def test_the_text_of_every_badge_can_be_read_on_its_fill(self):
        """The badge service writes white text on a fill with a brightness of 0.69 or less and dark text on a lighter one. Both must reach a contrast of 4.5 to 1 (the owner's own
        buttons use fills that are dark enough); the brighter orange and teal of the logo are for the logo."""
        def luminance(hex6):
            r, g, b = (int(hex6[i:i + 2], 16) / 255 for i in (0, 2, 4))
            f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)

        def contrast(a, b):
            hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
            return (hi + 0.05) / (lo + 0.05)

        fills = re.findall(r"img\.shields\.io/badge/[^\s\"')]*?-([0-9A-Fa-f]{6})(?:\?|\b)", self.text("README.md"))
        self.assertGreaterEqual(len(fills), 8, "the buttons and the badges")
        for fill in fills:
            r, g, b = (int(fill[i:i + 2], 16) for i in (0, 2, 4))
            white_text = (0.299 * r + 0.587 * g + 0.114 * b) / 255 <= 0.69
            self.assertGreaterEqual(contrast(fill, "FFFFFF" if white_text else "333333"), 4.5, f"the text on the fill {fill} is hard to read")

    def test_every_link_inside_the_readme_reaches_a_heading(self):
        text = self.text("README.md")
        slugs = set()
        for m in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.sub(r"(?s)```.*?```", "", text), re.M):
            slug = re.sub(r"[^\w\- ]", "", re.sub(r"<[^>]+>|[*_`]", "", m.group(1)).lower()).strip().replace(" ", "-")
            slugs.add(slug)
        anchors = re.findall(r"\]\(#([^)\s]+)\)|href=\"#([^\"]+)\"", text)
        anchors = [a or b for a, b in anchors]
        self.assertGreaterEqual(len(anchors), 12, "the table of contents and the button")
        for a in anchors:
            self.assertIn(a, slugs, f"the README links to #{a}, which is not a heading (GitHub writes a heading in lower case with hyphens)")

    def test_the_donate_address_of_the_readme_is_the_one_of_the_funding_file(self):
        funding = self.text(".github/FUNDING.yml")
        lines = [ln for ln in funding.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertEqual(len(lines), 1, "the funding file has one setting")
        urls = re.findall(r'^custom:\s*\[\s*"(https://[^"\s]+)"\s*\]\s*$', lines[0])
        self.assertEqual(len(urls), 1, lines[0])
        self.assertTrue(urls[0].startswith("https://paypal.me/"), "the owner's donate address is a PayPal.Me address")
        readme = self.text("README.md")
        donate = set(re.findall(r'href="(https://paypal\.me/[^"]+)"', readme))
        self.assertEqual(donate, {urls[0]}, "every donate button of the README leads to the address of the funding file")
        self.assertEqual(len(re.findall(r'alt="Donate with PayPal[^"]*optional[^"]*"', readme)), 2, "the header and the Support section each have one button, and each says that the donation is optional")
        self.assertIn("optional", readme.lower())
        for name in ("tools/make_release.py",):
            self.assertNotIn("paypal", self.text(name).lower(), "the release builder does not know the donate address")

    def test_the_docs_index_lists_every_document_and_is_not_in_the_release_zip(self):
        index = self.text("docs/README.md")
        listed = set(links_of(ROOT / "docs" / "README.md"))
        for doc in sorted(p.name for p in (ROOT / "docs").glob("*.md") if p.name != "README.md"):
            self.assertIn(doc, listed, f"docs/README.md does not list {doc}")
        self.assertIn("repository only", index.lower())
        make_release = self.text("tools/make_release.py")
        fixed = re.search(r"FIXED_FILES = \(([^)]*)\)", make_release, re.S).group(1)
        self.assertNotIn("docs/README.md", fixed)
        self.assertEqual(len(re.findall(r'"docs/[A-Za-z_]+\.md"', fixed)), 3, "the release holds three guides")

    def test_every_template_warns_not_to_attach_real_data(self):
        for name in (".github/PULL_REQUEST_TEMPLATE.md", ".github/ISSUE_TEMPLATE/bug_report.md", ".github/ISSUE_TEMPLATE/feature_request.md"):
            low = self.text(name).lower()
            self.assertIn("do not attach", low, name)
            self.assertIn("real", low, name)
            self.assertTrue("recording" in low and "screenshot" in low, name)

    def test_the_contributing_guide_tells_the_rules(self):
        text = self.text("CONTRIBUTING.md")
        for needle in ("synthetic", "core.hooksPath", "tools/run_tests.py", "--browser", "standard library", "SECURITY.md", "CODE_OF_CONDUCT.md", "THIRD_PARTY.md"):
            self.assertIn(needle, text, needle)

    def test_the_workflow_is_marked_untested_and_uses_only_the_two_official_actions(self):
        text = self.text(".github/workflows/tests.yml")
        self.assertIn("untested", text.lower())
        for needle in ("windows-latest", '"3.11"', "3.x", "tools/run_tests.py", "tests/test_stdlib_guard.py", "permissions:", "contents: read", "timeout-minutes:"):
            self.assertIn(needle, text, needle)
        runs = [ln.split("#", 1)[0] for ln in text.splitlines() if "run_tests.py" in ln.split("#", 1)[0]]
        self.assertTrue(runs, "the workflow must run tools/run_tests.py")
        for ln in runs:
            self.assertNotIn("--browser", ln, "the browser suite stays local")
        uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.M)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"^actions/(checkout|setup-python)@v\d+$", u)
        self.assertNotIn("secrets.", text)

    def test_the_documents_pass_the_data_check_of_the_commit_hook(self):
        for name in PUBLIC_DOCS + (".github/workflows/tests.yml", ".github/ISSUE_TEMPLATE/config.yml", ".github/FUNDING.yml", "assets/logo.svg", "assets/overview.svg",
                                   "tools/make_logo_images.py", "tests/test_third_party.py"):
            blob = (ROOT / name).read_bytes()
            self.assertEqual(check_staged.check_file(name, lambda b=blob: b, len(blob)), [], name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
