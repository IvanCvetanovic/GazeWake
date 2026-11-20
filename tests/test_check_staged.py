"""Tests for tools/check_staged.py in a throw-away git repository (nothing here touches the real repository or any real data).
Run:  python -I -B -X utf8 tests/test_check_staged.py
Every "bad" value below is made up and carries the marker synthetic-ok so that the guard does not trip on this file itself."""
import hashlib
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "tools" / "check_staged.py"
sys.path.insert(0, str(ROOT / "tools"))
import check_staged  # noqa: E402  (the rules themselves are tested directly below, without git)


def run(*args, cwd, check=True):
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=check)


class CheckStaged(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gw_check_"))
        run("git", "init", "-q", cwd=self.tmp)
        run("git", "config", "user.email", "test@example.invalid", cwd=self.tmp)
        run("git", "config", "user.name", "test", cwd=self.tmp)
        (self.tmp / "tools").mkdir()
        shutil.copy(CHECK, self.tmp / "tools" / "check_staged.py")

    def tearDown(self):
        def onerr(func, path, exc):
            os.chmod(path, 0o700)
            func(path)
        shutil.rmtree(self.tmp, onerror=onerr)

    def stage(self, rel, content, force=False):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        run("git", "add", *(["-f"] if force else []), rel, cwd=self.tmp)

    def check(self):
        return run(sys.executable, "-I", "-B", "-X", "utf8", "tools/check_staged.py", cwd=self.tmp, check=False)

    def assertBlocked(self, needle):
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stdout)

    def test_plain_code_passes(self):
        self.stage("a.py", "print('hello')\n")
        self.stage("docs/x.md", "# Notes\nGaze data at 200 Hz.\n")
        self.assertEqual(self.check().returncode, 0)

    def test_nothing_staged_passes(self):
        self.assertEqual(self.check().returncode, 0)

    def test_video_zip_gpx_blocked_even_when_forced(self):
        for name in ("scene.mp4", "Timeseries.zip", "walk.gpx", "x.sqlite", "t.parquet"):
            self.stage(name, "x", force=True)
        r = self.check()
        self.assertEqual(r.returncode, 1)
        for name in ("scene.mp4", "Timeseries.zip", "walk.gpx", "x.sqlite", "t.parquet"):
            self.assertIn(name, r.stdout)

    def test_data_folder_blocked(self):
        self.stage("data/notes.txt", "x", force=True)
        self.assertBlocked("data/notes.txt")

    def test_large_file_blocked_but_vendor_allowed_up_to_2mb(self):
        self.stage("big.txt", "a" * 400_000)
        self.assertBlocked("big.txt")
        run("git", "reset", "-q", cwd=self.tmp)
        (self.tmp / "big.txt").unlink()
        self.stage("web/vendor/lib.js", "var a;\n" * 200_000)           # about 1.4 MB
        self.assertEqual(self.check().returncode, 0)

    def test_identifier_patterns_blocked(self):
        self.stage("a.md", "wearer 9999-9-9-99999999\n")                      # synthetic-ok
        self.assertBlocked("Empatica participant id")
        run("git", "reset", "-q", cwd=self.tmp)
        self.stage("b.md", "id 123e4567-e89b-12d3-a456-426614174000\n")      # synthetic-ok
        self.assertBlocked("UUID")
        run("git", "reset", "-q", cwd=self.tmp)
        self.stage("c.md", "see C:" + "\\Users\\someone\\Desktop\n")           # synthetic-ok
        self.assertBlocked("user-folder path")

    def test_marker_exempts_a_line(self):
        self.stage("a.md", "fake id 9999-9-9-99999999  synthetic-ok\n")
        self.assertEqual(self.check().returncode, 0)

    def test_binary_blocked(self):
        self.stage("pic.png", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(100))
        self.assertBlocked("binary file")

    def test_scan_mode_checks_a_plain_folder_without_git(self):
        d = Path(tempfile.mkdtemp(prefix="gw_scan_"))
        try:
            (d / "ok.py").write_text("print(1)\n", encoding="utf-8")
            r = run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--scan", str(d), cwd=d, check=False)
            self.assertEqual(r.returncode, 0, r.stdout)
            (d / "bad.mp4").write_bytes(b"x")
            (d / "sub").mkdir()
            (d / "sub" / "t.md").write_text("id 123e4567-e89b-12d3-a456-426614174000\n", encoding="utf-8")        # synthetic-ok
            r = run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--scan", str(d), cwd=d, check=False)
            self.assertEqual(r.returncode, 1)
            self.assertIn("bad.mp4", r.stdout)
            self.assertIn("sub/t.md", r.stdout)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_hook_script_runs_the_check(self):
        hook = ROOT / ".githooks" / "pre-commit"
        self.assertTrue(hook.exists())
        text = hook.read_text(encoding="utf-8")
        self.assertIn("check_staged.py", text)
        self.assertNotIn("\r", text)                                         # a hook with CRLF line ends does not run under sh


def rules(name, content, with_size=True):
    """The problems check_staged finds in a file of this name and content (no git involved)."""
    data = content.encode("utf-8") if isinstance(content, str) else content
    return check_staged.check_file(name, lambda: data, len(data) if with_size else None)


class Rules(unittest.TestCase):
    """SEC-12: the guard recognises more of the formats in which personal data would be exported - and stays quiet about the repository itself."""

    def test_spreadsheets_tracks_archives_and_dumps_are_blocked_whatever_their_content(self):
        for name in ("t.xlsx", "t.xls", "t.ods", "a.kml", "a.kmz", "a.geojson", "b.tcx", "c.fit", "z.tgz", "z.rar", "m.mat", "d.pkl", "d.h5", "l.lnk", "x.mp3", "docs/Walk.GPX"):
            with self.subTest(name):
                self.assertTrue(rules(name, "x"), name)

    def test_names_that_hide_the_type_are_blocked(self):
        for name in ("walk.gpx.bak", "Walk.GPX.BAK", "scene.mp4.old", "export.zip.001", "export.zip.1", "data.sqlite-wal", "data.sqlite-shm", "x.db-journal", "thing.sqlite~",
                     "sub/dir/track.kml.orig", "a.parquet.tmp"):
            with self.subTest(name):
                self.assertTrue(rules(name, "x"), name)

    def test_ordinary_names_are_not_taken_for_data(self):
        for name in ("notes.mp4.md", "test.db_helper.py", "gpx_reader.py", "zip_tools.py", "docs/data_format.md", "a.json", "readme.txt", "x.py.bak", "database/steps.py",
                     "tests/test_gpx.py", "web/vendor/leaflet/leaflet.js"):
            with self.subTest(name):
                self.assertEqual(rules(name, "x = 1\n"), [], name)

    def test_secret_files_are_blocked_and_their_examples_are_not(self):
        for name in (".env", ".env.local", "config/.env", ".env.production", "key.pem", "cert.pfx", "id_rsa", "id_ed25519", ".netrc", ".npmrc", ".DS_Store", ".ssh/known_hosts",
                     "credentials.json"):
            with self.subTest(name):
                self.assertTrue(rules(name, "x"), name)
        for name in (".env.example", ".env.sample", ".gitignore", ".gitattributes", ".githooks/pre-commit", "docs/environment.md", "tools/keys.py"):
            with self.subTest(name):
                self.assertEqual(rules(name, "x\n"), [], name)

    def test_a_table_of_numbers_is_blocked_a_small_example_is_not(self):
        table = "t,x,y\n" + "".join(f"{i},{i * 0.5},{i * 0.25}\n" for i in range(60))
        self.assertIn("table of 61 lines", rules("export.csv", table)[0])
        self.assertTrue(rules("walk.tsv", table.replace(",", "\t")))
        self.assertTrue(rules("big.csv", "a,b\n" + "x" * 25_000 + "\n"))                       # few lines but big
        self.assertEqual(rules("small.csv", "t,x\n1,2\n3,4\n"), [])
        self.assertEqual(rules("notes.md", table), [])                                          # a document may quote a table; only data files are judged by rows

    def test_a_row_of_many_numbers_in_a_data_file(self):
        row = ", ".join(str(i * 7 % 101) for i in range(50))
        self.assertIn("row of 40 or more numbers", rules("series.json", "[" + row + "]")[0])
        self.assertTrue(rules("series.txt", row))
        self.assertEqual(rules("series.json", "[" + ", ".join(["1", "2", "3"]) + "]"), [])
        self.assertEqual(rules("code.py", "DATA = [" + row + "]\n"), [])                         # code is not judged by this rule (tests have lists of numbers)
        self.assertEqual(rules("series.json", "[" + row + "]  synthetic-ok"), [])               # the marker exempts the line

    def test_base64_runs_in_any_text(self):
        blob = "QUJD" * 70
        self.assertIn("base64", rules("icon.svg", f'<image href="data:image/png;base64,{blob}"/>')[0])
        self.assertTrue(rules("x.py", f"PICTURE = '{blob}'"))
        self.assertEqual(rules("x.py", f"PICTURE = '{blob}'  # synthetic-ok"), [])
        self.assertEqual(rules("x.py", "NAME = '" + "QUJD" * 20 + "'"), [])                    # a short token is fine
        self.assertEqual(rules("x.md", "a" * 150), [])

    def test_the_public_rules_name_no_place_and_hold_no_coordinates(self):
        """The public source knows no walking area and no city: a place can only come from the owner's local blocklist (class LocalBlocklist below)."""
        self.assertEqual([label for label, _ in check_staged.PATTERNS], ["Empatica participant id", "UUID (recording / section / wearer id)", "user-folder path"])
        self.assertFalse(hasattr(check_staged, "DATA_PATTERNS"))
        source = (ROOT / "tools" / "check_staged.py").read_text(encoding="utf-8")
        self.assertIsNone(check_staged.DECIMAL_NUMBER.search(source), "a coordinate-like number stands in the public source of the check")
        pair = "10.12345,20.54321"                                                              # a made-up position; without a blocklist nothing about it is known
        self.assertEqual(rules("points.csv", "lat,lon\n" + pair + "\n"), [])
        self.assertEqual(rules("track.json", '{"p": [' + pair + ']}'), [])

    def test_the_existing_rules_still_hold(self):
        self.assertTrue(rules("a.md", "id 123e4567-e89b-12d3-a456-426614174000"))               # synthetic-ok
        self.assertEqual(rules("a.md", "id 123e4567-e89b-12d3-a456-426614174000  synthetic-ok"), [])
        self.assertTrue(rules("data/x.txt", "x"))
        self.assertTrue(rules("p.png", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(100)))

    def test_the_size_is_judged_before_the_content_is_read(self):
        def reader():
            raise AssertionError("a file this big must not be read")
        self.assertTrue(check_staged.check_file("huge.txt", reader, 5_000_000))
        self.assertEqual(check_staged.check_file("web/vendor/lib.js", lambda: b"var a;", 1_500_000), [])
        self.assertTrue(check_staged.check_file("web/vendor/lib.js", lambda: b"var a;", 2_500_000))

    def test_the_folder_of_six_export_formats_from_the_review_is_blocked(self):                  # SEC-12: all six used to be reported as 'look fine'
        d = Path(tempfile.mkdtemp(prefix="gw_six_"))
        try:
            files = {"table_export.csv": "minute,hr,temp\n" + "".join(f"{i},{60 + i % 40},{20 + i % 7}.5\n" for i in range(200)),
                     "points.json": '{"p": [' + ", ".join(str(i * 7 % 101) for i in range(50)) + ']}', "walk.geojson": "{}", "track.kml": "<kml/>",
                     "icon.svg": '<svg><image href="data:image/jpeg;base64,' + "QUJD" * 100 + '"/></svg>', "blob.txt": "QUJD" * 100 + "\n"}
            for name, text in files.items():
                (d / name).write_text(text, encoding="utf-8")
            r = run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--scan", str(d), cwd=d, check=False)
            self.assertEqual(r.returncode, 1, r.stdout)
            for name in files:
                self.assertIn(name, r.stdout)
            self.assertNotIn("look fine", r.stdout)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_repository_itself_passes(self):
        # What git would commit: tracked files plus new files that are not ignored. Ignored folders (the release zip in dist/, local data) are
        # ignored on purpose and would fail every scan after tools/make_release.py has run.
        listed = run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=ROOT).stdout.split("\0")
        names = sorted({n for n in listed if n and (ROOT / n).is_file()})
        self.assertGreater(len(names), 50)
        d = Path(tempfile.mkdtemp(prefix="gw_repo_"))
        try:
            for n in names:
                (d / n).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / n, d / n)
            r = run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--scan", str(d), cwd=d, check=False)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("look fine", r.stdout)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_install_hook_switches_the_check_on_in_a_repository(self):
        tmp = Path(tempfile.mkdtemp(prefix="gw_hook_"))
        try:
            run("git", "init", "-q", cwd=tmp)
            r = run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--install-hook", cwd=tmp, check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(run("git", "config", "core.hooksPath", cwd=tmp).stdout.strip(), ".githooks")
            outside = Path(tempfile.mkdtemp(prefix="gw_nogit_"))
            try:
                r = run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--install-hook", cwd=outside, check=False)
                self.assertEqual(r.returncode, 2)                                               # not a repository: said in words, no traceback
                self.assertNotIn("Traceback", r.stdout + r.stderr)
            finally:
                shutil.rmtree(outside, ignore_errors=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


TERM = "quokka bureau"                       # a made-up word for the tests of the owner's private list: nothing real is ever written in this file
BOXES = "box: 10.0 10.5 20.0 20.5\nbox-data: 30.0 30.5 40.0 40.5\nbox-any: -5.0 -4.5 60.0 60.5\n"        # made-up areas (the lines of the list that the tests write)


class LocalBlocklist(unittest.TestCase):
    """Rule 9: the optional private list of the owner of a PC (tools/local_blocklist.txt). Everything here is made up and the list is written into a throw-away folder."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gw_block_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def entries(self, text):
        path = self.tmp / "list.txt"
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        return check_staged.load_blocklist(path)

    def problems(self, name, content, text):
        data = content.encode("utf-8")
        return check_staged.check_file(name, lambda: data, len(data), self.entries(text))

    def test_no_file_means_the_public_rules_only(self):
        self.assertEqual(check_staged.load_blocklist(self.tmp / "nothing_here.txt"), [])
        self.assertEqual(rules("a.md", f"the {TERM} wrote this\n"), [])
        self.assertTrue(rules("a.md", "id 123e4567-e89b-12d3-a456-426614174000"))                                 # synthetic-ok

    def test_the_default_place_of_the_file_is_next_to_the_script(self):
        self.assertEqual(check_staged.BLOCKLIST_FILE, ROOT / "tools" / "local_blocklist.txt")

    def test_comments_blank_lines_a_byte_order_mark_and_windows_line_ends_are_understood(self):
        text = "﻿# my list\r\n\r\n" + TERM + "\r\n   \r\nbox: 10.0 10.5 20.0 20.5\r\n#" + "box: 1 2 3 4\r\n"
        entries = self.entries(text)
        self.assertEqual([(e[0], e[1]) for e in entries], [(3, "term"), (5, "box")])                              # the numbers are the LINES of the file
        self.assertEqual(entries[0][2], TERM)

    def test_a_word_matches_in_any_letter_case_and_the_marker_does_not_excuse_it(self):
        listed = TERM.upper() + "\n"
        found = self.problems("docs/a.md", f"nothing here\nthe {TERM.title()} wrote this  synthetic-ok\n", listed)
        self.assertEqual(len(found), 1)
        self.assertIn("docs/a.md, line 2", found[0])
        self.assertIn("entry 1", found[0])
        self.assertNotIn(TERM.lower(), found[0].lower())                                                          # the entry itself is never shown
        self.assertEqual(self.problems("docs/a.md", "nothing here\n", listed), [])
        self.assertEqual(self.problems("docs/a.md", "quokka\nbureau\n", listed), [])                              # a phrase must be there as a whole

    def test_a_word_in_a_file_name_is_found_too(self):
        found = self.problems("docs/The_Quokka_Bureau_notes.md", "plain text\n", "quokka_bureau\n")
        self.assertEqual(len(found), 1)
        self.assertIn("file name", found[0])
        self.assertNotIn("quokka_bureau", found[0].split(": ", 1)[1].lower())                                    # the file's own name is shown, the entry is not

    def test_a_box_wants_a_latitude_and_a_longitude_inside_both_ranges_on_one_line(self):
        found = self.problems("notes.md", "a\nlat,lon: 10.12345, 20.4500\n20.12345 and 10.4999\n20.45 and 10.4999\n", "box: 10.0 10.5 20.0 20.5\n")
        self.assertEqual([("line 2" in f, "line 3" in f) for f in found], [(True, False), (False, True)])           # in either order, 4 decimals are enough; "20.45" has two and counts for nothing (line 4)
        self.assertEqual(self.problems("notes.md", "10.12345 only\n20.12345 only\n", "box: 10.0 10.5 20.0 20.5\n"), [])
        self.assertEqual(self.problems("notes.md", "10.123 and 20.123\n", "box: 10.0 10.5 20.0 20.5\n"), [])        # three decimals: not a coordinate
        self.assertEqual(self.problems("notes.md", "10.6001 and 20.1234\n", "box: 10.0 10.5 20.0 20.5\n"), [])    # outside the first range
        self.assertEqual(self.problems("notes.md", "v1.10.1234 and x20.1234 and 5.10.1234\n", "box: 10.0 10.5 20.0 20.5\n"), [])    # pieces of other numbers and names are not coordinates
        self.assertEqual(len(self.problems("notes.md", "(-10.1234, 20.1234)\n", "box: -10.5 -10.0 20.0 20.5\n")), 1)    # negative numbers work

    def test_the_marker_excuses_a_box_but_not_a_word(self):
        self.assertEqual(self.problems("notes.md", "10.12345 20.34321  synthetic-ok\n", "box: 10.0 10.5 20.0 20.5\n"), [])
        self.assertEqual(len(self.problems("notes.md", "10.12345 20.34321 " + TERM + "  synthetic-ok\n", "box: 10.0 10.5 20.0 20.5\n" + TERM + "\n")), 1)

    def test_box_data_judges_data_files_only_and_box_any_wants_one_number(self):
        line = "lat,lon\n30.12345,40.12345\n"
        self.assertEqual(len(self.problems("points.csv", line, "box-data: 30.0 30.5 40.0 40.5\n")), 1)
        self.assertEqual(len(self.problems("t.json", "[30.12345, 40.12345]", "box-data: 30.0 30.5 40.0 40.5\n")), 1)
        self.assertEqual(self.problems("tests/test_x.py", "P = (30.12345, 40.12345)\n", "box-data: 30.0 30.5 40.0 40.5\n"), [])    # code with made-up positions is left alone
        self.assertEqual(self.problems("notes.md", line, "box-data: 30.0 30.5 40.0 40.5\n"), [])
        self.assertEqual(len(self.problems("notes.md", "x = -4.7123\n", "box-any: -5.0 -4.5 60.0 60.5\n")), 1)         # a latitude alone
        self.assertEqual(len(self.problems("notes.md", "x = 60.2123\n", "box-any: -5.0 -4.5 60.0 60.5\n")), 1)        # a longitude alone
        self.assertEqual(self.problems("notes.md", "x = 61.2123\n", "box-any: -5.0 -4.5 60.0 60.5\n"), [])

    def test_a_list_that_cannot_be_understood_stops_the_check_and_never_repeats_a_line(self):
        canary = "canaryline"
        for bad in (f"{TERM}\nbox: 1 2 3\n", f"box: 10 5 20 21 {canary}\n", "box: 95 96 20 21\n", "box: 1 2 -181 5\n", "box-data: a b c d\n", "ab\n", "box-any: nan 1 2 3\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(check_staged.BlocklistError) as cm:
                    self.entries(bad)
                message = str(cm.exception)
                self.assertRegex(message, r"line \d+")
                self.assertNotIn(canary, message)
                self.assertNotIn(TERM, message)
        with self.assertRaises(check_staged.BlocklistError):
            self.entries(b"\xff\xfe\x00 not utf-8 \x80\n")
        with self.assertRaises(check_staged.BlocklistError):                                                      # a folder in the place of the file is a file that cannot be read
            check_staged.load_blocklist(self.tmp)

    def test_the_file_and_anything_named_like_it_is_never_staged(self):
        for name in ("tools/local_blocklist.txt", "local_blocklist.txt.bak", "Local-Blocklist.TXT", "sub/local blocklist.md", "tools/localblocklist.json", "tools/local_blocklist.example", "tools/local.blocklist"):
            with self.subTest(name):
                found = rules(name, "nothing\n")
                self.assertTrue(found, name)
                self.assertIn("blocklist", found[0])
        for name in ("tools/check_staged.py", "tests/test_check_staged.py", "docs/blocklist.md", "tests/test_local_blocklist_notes.py", "tools/not_local.txt"):
            with self.subTest(name):
                self.assertEqual(rules(name, "x = 1\n"), [], name)

    def test_the_list_is_ignored_by_git(self):
        if not (ROOT / ".git").exists() or shutil.which("git") is None:
            self.skipTest("not a git checkout")
        r = run("git", "check-ignore", "-q", "tools/local_blocklist.txt", cwd=ROOT, check=False)
        self.assertEqual(r.returncode, 0, ".gitignore does not list tools/local_blocklist.txt")

    def hook_repository(self, listed):
        repo = self.tmp / "repo"
        repo.mkdir()
        run("git", "init", "-q", cwd=repo)
        (repo / "tools").mkdir()
        shutil.copy(CHECK, repo / "tools" / "check_staged.py")
        if listed is not None:
            (repo / "tools" / "local_blocklist.txt").write_bytes(listed.encode("utf-8"))
        return repo

    def hook(self, repo):
        return run(sys.executable, "-I", "-B", "-X", "utf8", "tools/check_staged.py", cwd=repo, check=False)

    def test_the_commit_check_reads_the_list_next_to_the_script_and_refuses_what_it_names(self):
        repo = self.hook_repository("# private\n" + TERM + "\n" + BOXES)
        (repo / "notes.md").write_text(f"written by the {TERM}\n", encoding="utf-8")
        (repo / "ok.md").write_text("fine\n", encoding="utf-8")
        run("git", "add", "notes.md", "ok.md", cwd=repo)
        r = self.hook(repo)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("notes.md, line 1", r.stdout)
        self.assertIn("entry 2", r.stdout)                                                                        # the list's own line number
        self.assertNotIn("ok.md", r.stdout)
        self.assertNotIn(TERM, r.stdout + r.stderr)
        run("git", "reset", "-q", cwd=repo)
        (repo / "p.csv").write_text("lat,lon\n10.12345,20.34321\n", encoding="utf-8")
        run("git", "add", "p.csv", cwd=repo)
        r = self.hook(repo)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("p.csv, line 2", r.stdout)
        self.assertNotIn("10.12345", r.stdout)

    def test_the_commit_check_refuses_to_stage_the_list_itself_even_when_forced(self):
        repo = self.hook_repository(TERM + "\n")
        run("git", "add", "-f", "tools/local_blocklist.txt", cwd=repo)
        r = self.hook(repo)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("tools/local_blocklist.txt", r.stdout)
        self.assertNotIn(TERM, r.stdout + r.stderr)

    def test_without_the_file_the_same_commit_passes(self):
        repo = self.hook_repository(None)
        (repo / "notes.md").write_text(f"written by the {TERM}\n", encoding="utf-8")
        run("git", "add", "notes.md", cwd=repo)
        self.assertEqual(self.hook(repo).returncode, 0)

    def test_a_list_with_a_bad_line_refuses_the_commit_with_exit_2_and_says_which_line(self):
        repo = self.hook_repository(TERM + "\nbox: 1 2 3\n")
        (repo / "ok.md").write_text("fine\n", encoding="utf-8")
        run("git", "add", "ok.md", cwd=repo)
        r = self.hook(repo)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("line 2", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertNotIn(TERM, r.stdout + r.stderr)

    def test_scan_mode_uses_the_list_too(self):
        repo = self.hook_repository(TERM + "\n")
        folder = self.tmp / "delivery"
        folder.mkdir()
        (folder / "a.txt").write_text("plain\n", encoding="utf-8")
        (folder / "b.txt").write_text(f"the {TERM}\n", encoding="utf-8")
        r = run(sys.executable, "-I", "-B", "-X", "utf8", str(repo / "tools" / "check_staged.py"), "--scan", str(folder), cwd=repo, check=False)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("b.txt, line 1", r.stdout)
        self.assertNotIn("a.txt", r.stdout)
        self.assertNotIn(TERM, r.stdout)
        self.assertEqual(check_staged.scan_folder(folder, []), 0)                                                  # an explicit empty list: the public rules only


# ------------------------------------------------------------------------------------------------------------ rule 4: the pictures of assets/screenshots/
PICTURES = "assets/screenshots/"
MANIFEST = PICTURES + "MANIFEST.txt"
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_chunk(kind: bytes, body: bytes = b"", crc: int | None = None) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) if crc is None else crc)


def pattern_raw(width=8, height=6, seed=0, colour=2, depth=8) -> bytes:
    """The unpacked picture data of a PNG of this size, worked out here (not with the code that is tested): every row is a filter byte 0 and a pattern."""
    row = (width * depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour, 3) + 7) // 8
    return b"".join(b"\0" + bytes((x * 37 + y * 11 + seed) % 256 for x in range(row)) for y in range(height))


def png_bytes(width=8, height=6, seed=0, before=(), after=(), tail=b"", signature=SIGNATURE, skip=(), idat=None, colour=2, depth=8, ihdr_first=True, raw=None, interlace=0) -> bytes:
    """A real small PNG, built here at run time (nothing in this file is a picture). `before` / `after`: extra chunks (kind, body) between IHDR and IDAT / between IDAT and IEND;
    `tail`: bytes after IEND; `skip`: chunks to leave out (b"IDAT", b"IEND"); `idat`: the body of the picture-data chunk when it must be something else; `raw`: the unpacked
    picture data when it must be something else than the pattern."""
    raw = pattern_raw(width, height, seed, colour, depth) if raw is None else raw
    header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlace))
    parts = [signature, header] if ihdr_first else [signature]
    parts += [png_chunk(k, b) for k, b in before]
    if not ihdr_first:
        parts.append(header)
    if b"IDAT" not in skip:
        parts.append(png_chunk(b"IDAT", zlib.compress(raw) if idat is None else idat))
    parts += [png_chunk(k, b) for k, b in after]
    if b"IEND" not in skip:
        parts.append(png_chunk(b"IEND"))
    return b"".join(parts) + tail


def listing(name: str, data: bytes, width=8, height=6, size=None) -> dict:
    """What the manifest says about one picture, worked out here with hashlib (not with the code that is tested)."""
    return {name: (hashlib.sha256(data).hexdigest(), width, height, len(data) if size is None else size)}


def line_of(name: str, data: bytes, width=8, height=6) -> str:
    return f"{hashlib.sha256(data).hexdigest()}  {name}  {width}x{height}  {len(data)}"


def noisy_png(rows: int) -> bytes:
    """A real PNG of 1000 pixels width and `rows` rows of random pixels, stored without compression: about 3 KB per row."""
    return png_bytes(
        width=1000, height=rows, idat=zlib.compress(b"".join(b"\0" + random.Random(y).randbytes(3000) for y in range(rows)), 0))


def picture(rel: str, data: bytes, manifest="listed", blocklist=(), dims=(8, 6)) -> list[str]:
    """The problems check_staged finds in a file `rel` with these bytes; `manifest` "listed" = a manifest that lists exactly this picture under its own name (`dims` = its size)."""
    if manifest == "listed":
        manifest = listing(rel.rsplit("/", 1)[-1], data, *dims)
    return check_staged.check_file(rel, lambda: data, len(data), blocklist, manifest)


class Pictures(unittest.TestCase):
    """Rule 4 without git: a picture of made-up data is allowed only as assets/screenshots/<name>.png, only if it is a real, plain PNG, and only if the manifest lists exactly it."""
    NAME = PICTURES + "main_view.png"

    def setUp(self):
        self.png = png_bytes()

    def test_a_listed_picture_is_allowed(self):
        self.assertEqual(picture(self.NAME, self.png), [])
        self.assertEqual(picture(PICTURES + "A-1_b.png", self.png), [])
        self.assertEqual(picture(PICTURES + "x" * 60 + ".png", self.png), [])
        for chunks in ((b"sRGB", b"\0"), (b"gAMA", struct.pack(">I", 45455)), (b"pHYs", struct.pack(">IIB", 2835, 2835, 1)), (b"cHRM", bytes(32))):
            with self.subTest(chunk=chunks[0]):
                data = png_bytes(before=[chunks])
                self.assertEqual(picture(self.NAME, data), [])
        palette = png_bytes(colour=3, before=[(b"PLTE", bytes(range(12))), (b"tRNS", b"\xff\x80")])                  # a picture with a palette and a transparency table
        self.assertEqual(picture(self.NAME, palette), [])

    def test_the_text_rules_do_not_read_the_bytes_of_an_accepted_picture(self):
        # bytes that would look like a long base64 run or an identifier as text are not judged as text
        pixels = b"QUJD" * 100 + b"9999-9-9-99999999" + b"123e4567-e89b-12d3-a456-426614174000"         # synthetic-ok
        noise = png_bytes(
            width=300, height=1, idat=zlib.compress(b"\0" + pixels + b"A" * (900 - len(pixels)), 0))                               # the pixels of a 300 x 1 picture, stored, so the text is in the file as it is
        self.assertIn(b"QUJD" * 100, noise)
        self.assertTrue(check_staged.BASE64_RUN.search(noise.decode("latin-1")))
        self.assertEqual(picture(self.NAME, noise, dims=(300, 1)), [])

    def test_a_picture_is_refused_when_nothing_is_listed(self):
        for manifest in (None, {}):
            with self.subTest(manifest=manifest):
                found = picture(self.NAME, self.png, manifest)
                self.assertEqual(len(found), 1)
                self.assertIn("not listed", found[0])
        self.assertTrue(check_staged.check_file(self.NAME, lambda: self.png, len(self.png)))                          # the call that tools/make_release.py makes: the default lists nothing

    def test_a_picture_that_is_not_listed_is_refused(self):
        found = picture(self.NAME, self.png, listing("other.png", self.png))
        self.assertEqual(len(found), 1)
        self.assertIn("not listed", found[0])
        self.assertIn(MANIFEST, found[0])

    def test_a_changed_byte_is_refused_even_when_the_file_is_still_a_real_png(self):
        listed = listing("main_view.png", self.png)
        other = png_bytes(seed=1)                                                                                         # same size and shape, other pixels
        self.assertEqual(len(other), len(self.png))
        found = picture(self.NAME, other, listed)
        self.assertEqual(len(found), 1)
        self.assertIn("sha256", found[0])
        self.assertNotIn("size in bytes", found[0])
        self.assertIn("looked at again", found[0])

    def test_a_manifest_with_another_size_or_other_dimensions_does_not_list_the_picture(self):
        for label, listed in (("bytes", listing("main_view.png", self.png, size=len(self.png) + 1)), ("width", listing("main_view.png", self.png, width=9)),
                              ("height", listing("main_view.png", self.png, height=7))):
            with self.subTest(label):
                found = picture(self.NAME, self.png, listed)
                self.assertEqual(len(found), 1)
                self.assertIn("size in bytes" if label == "bytes" else "width and height", found[0])
                self.assertNotIn("sha256", found[0])

    def test_another_folder_is_refused_however_the_picture_is_listed(self):
        for rel in ("assets/main_view.png", "docs/main_view.png", "main_view.png", "assets/build/main_view.png", "assets/screenshot/main_view.png", "assets/screenshots2/main_view.png",
                    "tools/assets/screenshots/main_view.png", "Assets/Screenshots/main_view.png", "assets/Screenshots/main_view.png", "assets/screenshots/sub/main_view.png",
                    "assets/screenshots/../main_view.png", "assets/screenshots/..\\main_view.png", "assets/screenshots/./main_view.png", "assets\\screenshots\\main_view.png",
                    "gazewake/web/main_view.png"):
            with self.subTest(rel):
                found = picture(rel, self.png, listing("main_view.png", self.png) | listing("sub/main_view.png", self.png) | listing("../main_view.png", self.png))
                self.assertEqual(len(found), 1, found)
                self.assertTrue("binary file" in found[0] or "plain file name" in found[0], found[0])

    def test_a_name_with_a_path_part_or_a_trick_is_refused(self):
        for tail in ("a b.png", ".png", ".hidden.png", "main.view.png", "main_view.PNG", "main_view.Png", "main_view.png ", "main_view.png.", "main_view.png:stream", "main_view.png::$DATA",
                     "main_view", "main_view.png.txt", "-.png.png", "x" * 70 + ".png", "maïn.png", "main/view.png", "..\\view.png", "a\tb.png"):
            with self.subTest(tail):
                found = picture(PICTURES + tail, self.png, listing(tail, self.png))
                self.assertTrue(found, tail)

    def test_the_picture_is_refused_for_every_chunk_that_can_carry_text_or_metadata(self):
        text = b"Comment\0written by a person on a PC"
        for kind, body in ((b"tEXt", text), (b"iTXt", b"Comment\0\0\0\0\0hello"), (b"zTXt", b"Comment\0\0" + zlib.compress(b"hello")), (b"eXIf", b"MM\0*\0\0\0\x08"),
                           (b"iCCP", b"profile\0\0" + zlib.compress(b"x")), (b"tIME", bytes(7)), (b"bKGD", bytes(6)), (b"sBIT", bytes(3)), (b"hIST", b"\0\0"), (b"sPLT", b"p\0\x08"),
                           (b"prVt", b"private"), (b"dSIG", b"x")):
            for place in ("before", "after"):
                with self.subTest(chunk=kind, place=place):
                    data = png_bytes(**{place: [(kind, body)]})
                    found = picture(self.NAME, data)                                                                      # the manifest lists exactly these bytes
                    self.assertEqual(len(found), 1, found)
                    self.assertIn(kind.decode(), found[0])
                    self.assertIn("not allowed", found[0])

    def test_the_signature_must_be_the_png_signature(self):
        for label, data in (("a flipped byte", b"\x88" + self.png[1:]), ("the signature of another system", b"\x89PNG\r\n\x1a\r" + self.png[8:]), ("no signature", self.png[8:]),
                            ("text", b"just some text in a file called .png\n"), ("empty", b""), ("a jpeg", b"\xff\xd8\xff\xe0\0\x10JFIF\0\x01" + bytes(200)),
                            ("a gif", b"GIF89a" + bytes(200))):
            with self.subTest(label):
                found = picture(self.NAME, data)
                self.assertEqual(len(found), 1, found)
                self.assertIn("signature", found[0])

    def test_nothing_may_follow_the_end_chunk(self):
        for label, tail in (("one byte", b"\0"), ("a second picture", self.png), ("text", b"hidden notes " * 5), ("an end chunk again", png_chunk(b"IEND"))):
            with self.subTest(label):
                found = picture(self.NAME, png_bytes(tail=tail))
                self.assertEqual(len(found), 1, found)
                self.assertIn("follow the IEND", found[0])

    def test_a_png_that_is_cut_short_or_has_a_wrong_checksum_or_the_wrong_order_is_refused(self):
        cases = {"no end chunk": png_bytes(skip=(b"IEND",)), "cut inside the end chunk": self.png[:-5], "cut inside a chunk header": self.png[:30],
                 "only the signature": SIGNATURE, "no picture data": png_bytes(skip=(b"IDAT",)),
                 "a wrong checksum": self.png[:-1] + bytes([self.png[-1] ^ 1]), "the header is not first": png_bytes(ihdr_first=False, before=[(b"pHYs", bytes(9))]),
                 "a second header": png_bytes(before=[(b"IHDR", struct.pack(">IIBBBBB", 8, 6, 8, 2, 0, 0, 0))]),
                 "a length beyond the file": self.png[:8] + struct.pack(">I", 9999) + self.png[12:],
                 "a header of the wrong length": SIGNATURE + png_chunk(b"IHDR", bytes(12)) + png_chunk(b"IEND"),
                 "an end chunk that is not empty": png_bytes(skip=(b"IEND",)) + png_chunk(b"IEND", b"x"),
                 "a bit depth that does not exist": png_bytes(depth=5), "a colour type that does not exist": png_bytes(colour=5), "a size of zero": png_bytes(width=0)}
        for label, data in cases.items():
            with self.subTest(label):
                found = picture(self.NAME, data)
                self.assertEqual(len(found), 1, found)
                self.assertIn("not an acceptable PNG", found[0])

    def test_the_bytes_of_a_chunk_are_checked_against_its_checksum(self):
        data = bytearray(self.png)
        data[40] ^= 1                                                                                                      # a byte inside the picture data: the checksum no longer fits
        found = picture(self.NAME, bytes(data))
        self.assertEqual(len(found), 1)
        self.assertIn("checksum", found[0])

    # ---- what a chunk may hold: no room for text in an allowed chunk
    WORDS = b"notes of a person who looked at this picture on a PC, free text"                                          # 63 bytes of text

    def test_a_chunk_that_is_not_the_size_of_its_type_cannot_carry_text(self):
        for kind, body in ((b"sRGB", b""), (b"sRGB", b"\0\0"), (b"sRGB", self.WORDS), (b"sRGB", self.WORDS * 80), (b"gAMA", bytes(3)), (b"gAMA", bytes(5)), (b"gAMA", self.WORDS),
                           (b"gAMA", self.WORDS * 80), (b"cHRM", bytes(31)), (b"cHRM", bytes(33)), (b"cHRM", self.WORDS), (b"cHRM", self.WORDS * 80), (b"pHYs", bytes(8)), (b"pHYs", bytes(10)),
                           (b"pHYs", self.WORDS), (b"pHYs", self.WORDS * 80)):
            with self.subTest(chunk=kind, size=len(body)):
                found = picture(self.NAME, png_bytes(before=[(kind, body)]))                                              # the manifest lists exactly these bytes
                self.assertEqual(len(found), 1, found)
                self.assertIn(f"the chunk {kind.decode()} is {len(body)} bytes long", found[0])

    def test_a_value_that_the_png_standard_does_not_know_is_refused(self):
        for label, chunk in (("a rendering intent of 4", (b"sRGB", b"\x04")), ("a unit of 2", (b"pHYs", struct.pack(">IIB", 2835, 2835, 2)))):
            with self.subTest(label):
                found = picture(self.NAME, png_bytes(before=[chunk]))
                self.assertEqual(len(found), 1, found)
                self.assertIn("does not know", found[0])

    def test_a_palette_is_only_for_a_picture_with_a_palette_and_tRNS_follows_the_colour_type(self):
        cases = {"a palette in a true-colour picture": png_bytes(before=[(b"PLTE", self.WORDS[:48])]), "a palette in a grey picture": png_bytes(colour=0, before=[(b"PLTE", bytes(3))]),
                 "a palette of 4 bytes": png_bytes(colour=3, before=[(b"PLTE", bytes(4))]), "an empty palette": png_bytes(colour=3, before=[(b"PLTE", b"")]),
                 "a palette of 257 colours": png_bytes(colour=3, before=[(b"PLTE", bytes(771))]),
                 "a palette of 5 colours at 2 bits": png_bytes(colour=3, depth=2, before=[(b"PLTE", bytes(15))]),
                 "no palette in a picture with a palette": png_bytes(colour=3),
                 "tRNS in a picture with an alpha channel": png_bytes(colour=6, before=[(b"tRNS", bytes(2))]), "tRNS in a grey picture with alpha": png_bytes(colour=4, before=[(b"tRNS", bytes(2))]),
                 "tRNS of 4 bytes in a grey picture": png_bytes(colour=0, before=[(b"tRNS", bytes(4))]), "tRNS of 2 bytes in a true-colour picture": png_bytes(before=[(b"tRNS", bytes(2))]),
                 "tRNS of text in a true-colour picture": png_bytes(before=[(b"tRNS", self.WORDS)]),
                 "tRNS with more entries than the palette": png_bytes(colour=3, before=[(b"PLTE", bytes(6)), (b"tRNS", bytes(3))]),
                 "tRNS before its palette": png_bytes(colour=3, before=[(b"tRNS", bytes(1)), (b"PLTE", bytes(6))]),
                 "an empty tRNS": png_bytes(colour=3, before=[(b"PLTE", bytes(6)), (b"tRNS", b"")])}
        for label, data in cases.items():
            with self.subTest(label):
                found = picture(self.NAME, data)
                self.assertEqual(len(found), 1, found)
                self.assertIn("not an acceptable PNG", found[0])
        self.assertEqual(picture(self.NAME, png_bytes(colour=3, depth=2, before=[(b"PLTE", bytes(12)), (b"tRNS", bytes(4))])), [])                  # 4 colours at 2 bits, all of them with a transparency
        self.assertEqual(picture(self.NAME, png_bytes(colour=0, before=[(b"tRNS", bytes(2))])), [])
        self.assertEqual(picture(self.NAME, png_bytes(before=[(b"tRNS", bytes(6))])), [])

    def test_every_colour_type_and_bit_depth_of_the_standard_is_accepted(self):
        for colour, depths in {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}.items():
            for depth in depths:
                with self.subTest(colour=colour, depth=depth):
                    data = png_bytes(width=13, height=5, colour=colour, depth=depth, before=[(b"PLTE", bytes(3))] if colour == 3 else [])
                    self.assertEqual(picture(self.NAME, data, dims=(13, 5)), [])

    def test_a_chunk_that_may_come_once_comes_once_and_before_the_picture_data(self):
        for label, data in (("sRGB twice", png_bytes(before=[(b"sRGB", b"\0"), (b"sRGB", b"\0")])), ("gAMA twice", png_bytes(before=[(b"gAMA", bytes(4))] * 2)),
                            ("gAMA after the picture data", png_bytes(after=[(b"gAMA", bytes(4))])), ("pHYs after the picture data", png_bytes(after=[(b"pHYs", bytes(9))])),
                            ("a second palette", png_bytes(colour=3, before=[(b"PLTE", bytes(6))] * 2))):
            with self.subTest(label):
                found = picture(self.NAME, data)
                self.assertEqual(len(found), 1, found)
                self.assertTrue("more than once" in found[0] or "after the picture data" in found[0], found)

    def test_the_picture_data_may_be_cut_into_chunks_but_only_one_after_the_other(self):
        packed = zlib.compress(pattern_raw())
        self.assertEqual(picture(self.NAME, png_bytes(idat=packed[:20], after=[(b"IDAT", packed[20:40]), (b"IDAT", packed[40:])])), [])          # three IDAT chunks in a row
        found = picture(self.NAME, png_bytes(idat=packed[:20], after=[(b"pHYs", bytes(9)), (b"IDAT", packed[20:])]))                              # a chunk in between
        self.assertEqual(len(found), 1, found)
        self.assertIn("not in one piece", found[0])

    def test_the_picture_data_must_unpack_to_exactly_the_rows_of_the_size(self):
        good = pattern_raw()
        self.assertEqual(len(good), 150)                                                                                  # 6 rows of 1 + 8 x 3 bytes
        packed = zlib.compress(good)
        cases = {"text instead of a zlib stream": b"hidden notes of a person " * 40, "nothing": b"", "a stream that is cut short": packed[:-6], "a stream without its checksum": packed[:-4],
                 "text behind the stream": packed + b"a note of a person " * 40, "one byte behind the stream": packed + b"\0", "a row too few": zlib.compress(good[:-25]),
                 "a row too many": zlib.compress(good + good[:25]), "one byte too many": zlib.compress(good + b"\0"), "one byte too few": zlib.compress(good[:-1]),
                 "a filter byte of 5": zlib.compress(b"\5" + good[1:]), "a filter byte of 255 in the last row": zlib.compress(good[:-25] + b"\xff" + good[-24:]),
                 "a wrong zlib checksum": packed[:-1] + bytes([packed[-1] ^ 1]), "a text of the same size": zlib.compress(self.WORDS + bytes(150 - len(self.WORDS)), 0)}
        for label, body in cases.items():
            with self.subTest(label):
                found = picture(self.NAME, png_bytes(idat=body))
                self.assertEqual(len(found), 1, found)
                self.assertIn("not an acceptable PNG", found[0])
                self.assertIn("picture data", found[0])
        self.assertEqual(picture(self.NAME, png_bytes(idat=zlib.compress(good, 0))), [])                                 # the same rows, stored: still a picture
        self.assertEqual(picture(self.NAME, png_bytes(idat=zlib.compress(b"".join(b"\4" + row[1:] for row in (good[i:i + 25] for i in range(0, 150, 25)))))), [])         # filter bytes 0 to 4 are all right

    def test_a_small_file_that_would_unpack_to_a_huge_picture_is_refused_without_unpacking_it(self):
        packer = zlib.compressobj(9)
        body = b"".join(packer.compress(bytes(1 << 20)) for _ in range(40)) + packer.flush()                              # 40 MB of zeros in about 40 KB
        self.assertLess(len(body), 100_000)
        found = picture(self.NAME, png_bytes(idat=body))
        self.assertEqual(len(found), 1, found)
        self.assertIn("more bytes than the size", found[0])

    def test_interlaced_picture_data_is_read_pass_by_pass(self):
        rows = [4, 4, 7, 7, 7, 13, 13, 13, 13, 25, 25, 25]                                                               # an 8 x 6 true-colour picture in the seven Adam7 passes, counted by hand
        good = b"".join(b"\0" + bytes(n - 1) for n in rows)
        self.assertEqual(len(good), 156)
        self.assertEqual(picture(self.NAME, png_bytes(interlace=1, raw=good)), [])
        for label, body in (("the data of a picture that is not interlaced", pattern_raw()), ("one row too few", good[:-25]), ("one byte too many", good + b"\0")):
            with self.subTest(label):
                found = picture(self.NAME, png_bytes(interlace=1, raw=body))
                self.assertEqual(len(found), 1, found)
                self.assertIn("picture data", found[0])
        self.assertEqual(picture(self.NAME, png_bytes(width=1, height=1, interlace=1, raw=b"\0\0\0\0"), dims=(1, 1)), [])               # a 1 x 1 picture has the first pass only
        self.assertEqual(picture(self.NAME, png_bytes(width=3000, height=1, raw=b"\0" + bytes(9000)), dims=(3000, 1)), [])

    def test_a_side_of_more_than_3000_pixels_is_refused(self):
        self.assertEqual(picture(self.NAME, png_bytes(width=3000, height=2), listing("main_view.png", png_bytes(width=3000, height=2), 3000, 2)), [])
        for width, height in ((3001, 1), (1, 3001), (6000, 2)):
            with self.subTest(width=width, height=height):
                data = png_bytes(width=width, height=height)
                found = picture(self.NAME, data, listing("main_view.png", data, width, height))
                self.assertEqual(len(found), 1, found)
                self.assertIn("at most 3000", found[0])

    def test_the_size_limit_of_rule_3_still_holds_for_a_listed_picture(self):
        big = png_bytes(idat=zlib.compress(random.Random(3).randbytes(310_000), 0))
        self.assertGreater(len(big), check_staged.MAX_BYTES)
        found = picture(self.NAME, big)
        self.assertEqual(len(found), 1)
        self.assertIn("larger than the allowed 300 KB", found[0])
        found = check_staged.check_file(self.NAME, lambda: self.fail("a file this big must not be read"), len(big), (), listing("main_view.png", big))
        self.assertIn("larger than the allowed", found[0])
        just_under = noisy_png(96)                                                                                         # a real picture of about 288 KB
        self.assertLess(len(just_under), check_staged.MAX_BYTES)
        self.assertGreater(len(just_under), 280_000)
        self.assertEqual(picture(self.NAME, just_under, dims=(1000, 96)), [])
        over = noisy_png(101)                                                                                              # a real picture of about 303 KB
        self.assertGreater(len(over), check_staged.MAX_BYTES)
        self.assertIn("larger than the allowed", picture(self.NAME, over, dims=(1000, 101))[0])

    def test_a_picture_is_judged_by_its_name_first(self):
        found = picture(self.NAME, self.png, blocklist=check_staged.load_blocklist(self.write_list("main_view\n")))
        self.assertEqual(len(found), 1)
        self.assertIn("blocklist", found[0])

    def write_list(self, text):
        tmp = Path(tempfile.mkdtemp(prefix="gw_pics_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "list.txt").write_text(text, encoding="utf-8")
        return tmp / "list.txt"

    def test_any_other_binary_file_is_still_refused_also_in_the_picture_folder(self):
        blobs = {"jpg": b"\xff\xd8\xff\xe0\0\x10JFIF\0\x01" + bytes(200), "gif": b"GIF89a\x01\0\x01\0" + bytes(40), "webp": b"RIFF\x24\0\0\0WEBPVP8 " + bytes(40), "bmp": b"BM" + bytes(60),
                 "ico": b"\0\0\x01\0\x01\0" + bytes(30), "pdf": b"%PDF-1.4\n\0" + bytes(40), "svgz": b"\x1f\x8b\x08\0" + bytes(40), "dat": bytes(range(256))}
        for suffix, blob in blobs.items():
            for folder in (PICTURES, "assets/", "docs/"):
                with self.subTest(suffix=suffix, folder=folder):
                    found = picture(f"{folder}shot.{suffix}", blob, listing(f"shot.{suffix}", blob))
                    self.assertEqual(len(found), 1, found)
                    self.assertIn("binary file", found[0])
        found = picture(PICTURES + "shot.png.jpg", blobs["jpg"])                                                           # a PNG name on a JPEG does not make it a picture either
        self.assertIn("binary file", found[0])
        self.assertTrue(picture(PICTURES + "shot.png.zip", self.png))                                                      # rule 1 still names an archive that wears a picture's name
        self.assertTrue(picture("assets/shot.png.zip", self.png))
        self.assertEqual(picture(PICTURES + "notes.txt", b"a plain text file is still a text file\n"), [])

    def test_a_png_anywhere_else_is_a_binary_file_also_when_it_holds_only_text(self):
        for rel in ("a.png", "docs/shot.png", "gazewake/web/vendor/leaflet/images/marker.png"):
            for data in (self.png, b"this is only text\n"):
                with self.subTest(rel=rel, text=data[:4]):
                    found = picture(rel, data)
                    self.assertEqual(len(found), 1)
                    self.assertIn("binary file", found[0])
                    self.assertIn(MANIFEST, found[0])

    # ---- the manifest as a file and as a list
    def test_the_manifest_is_a_text_file_whose_lines_must_be_readable(self):
        good = "# a comment\n\n" + line_of("a.png", self.png) + "\n  " + line_of("b.png", png_bytes(seed=2)) + "  \n"
        self.assertEqual(check_staged.check_file(MANIFEST, lambda: good.encode(), len(good)), [])
        fresh = line_of("c.png", self.png)                                                                                  # a name that the good lines do not list: a bad line must be a problem for its own sake
        for label, line in (("a short hash", "abc  c.png  8x6  69"), ("a capital hex digit", fresh[:64].upper() + fresh[64:]), ("a missing field", fresh.rsplit("  ", 1)[0]),
                            ("a path as a name", line_of("sub/c.png", self.png)), ("a name that is not a png", line_of("c.jpg", self.png)), ("an extra field", fresh + "  more"),
                            ("dimensions with a letter", fresh.replace("8x6", "8xsix")), ("free text", "these are my pictures")):
            with self.subTest(label):
                text = good + line + "\n"
                found = check_staged.check_file(MANIFEST, lambda t=text: t.encode(), len(text))
                self.assertEqual(len(found), 1, found)
                self.assertIn(f"line {text.count(chr(10))}", found[0])

    def test_a_name_listed_twice_lists_no_picture_at_all(self):
        text = line_of("a.png", self.png) + "\n" + line_of("a.png", png_bytes(seed=1)) + "\n" + line_of("b.png", self.png) + "\n"
        entries, problems = check_staged.parse_manifest(text)
        self.assertEqual(sorted(entries), ["b.png"])
        self.assertEqual([n for n, _ in problems], [2])
        self.assertIn("twice", problems[0][1])
        self.assertTrue(check_staged.check_file(MANIFEST, lambda: text.encode(), len(text)))
        three = text + line_of("a.png", self.png) + "\n"
        self.assertEqual(sorted(check_staged.parse_manifest(three)[0]), ["b.png"])                                        # a third line does not bring the name back

    def test_the_text_rules_apply_to_the_manifest_too(self):
        for label, comment in (("a base64 run", "# " + "QUJD" * 70), ("a user folder", "# see C:" + "\\Users\\someone\\Desktop"), ("a recording id", "# 123e4567-e89b-12d3-a456-426614174000")):      # synthetic-ok
            with self.subTest(label):
                text = comment + "\n" + line_of("a.png", self.png) + "\n"
                self.assertTrue(check_staged.check_file(MANIFEST, lambda t=text: t.encode(), len(text)))

    def test_the_manifest_that_the_tool_writes_is_accepted_and_names_what_it_stands_for(self):
        pics = {"b.png": png_bytes(seed=3), "a.png": self.png}
        text = check_staged.manifest_text(pics)
        self.assertEqual(check_staged.check_file(MANIFEST, lambda: text.encode(), len(text)), [])
        self.assertTrue(text.endswith("\n") and "\r" not in text)
        header = [ln for ln in text.splitlines() if ln.startswith("#")]
        joined = " ".join(header)
        for needle in ("MADE-UP", "tools/make_screenshots.py", "looked at by the maintainer", "<sha256 hex of the file>  <file name>  <width>x<height>  <bytes>"):
            self.assertIn(needle, joined)
        body = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
        self.assertEqual(body, [line_of("a.png", self.png), line_of("b.png", pics["b.png"])])                                  # name order; worked out here with hashlib
        entries, problems = check_staged.parse_manifest(text)
        self.assertEqual((problems, entries), ([], listing("a.png", self.png) | listing("b.png", pics["b.png"])))
        self.assertEqual(picture(PICTURES + "a.png", self.png, entries), [])
        with self.assertRaises(ValueError):
            check_staged.manifest_line("c.png", png_bytes(tail=b"x"))
        with self.assertRaises(ValueError):
            check_staged.manifest_line("sub/c.png", self.png)

    def test_the_rules_are_written_down_in_the_script_itself(self):
        doc = check_staged.__doc__
        for needle in ("assets/screenshots/<name>.png", "assets/screenshots/MANIFEST.txt", "sha256", "3000", "IHDR", "tEXt", "index", "symbolic link", "MADE-UP"):
            self.assertIn(needle, doc)
        self.assertEqual(check_staged.PNG_CHUNKS, (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"sRGB", b"gAMA", b"cHRM", b"pHYs"))
        self.assertEqual((check_staged.MAX_PICTURE_SIDE, check_staged.MAX_BYTES, check_staged.SCREENSHOT_DIR), (3000, 300_000, PICTURES))


class PicturesInGit(unittest.TestCase):
    """Rule 4 in a throw-away git repository: what the commit hook sees. The manifest is read from the INDEX, the pictures from the index, a symbolic link is refused."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gw_pics_git_"))
        self.addCleanup(self.rmtree, self.tmp)
        run("git", "init", "-q", cwd=self.tmp)
        run("git", "config", "user.email", "test@example.invalid", cwd=self.tmp)
        run("git", "config", "user.name", "test", cwd=self.tmp)
        run("git", "config", "core.autocrlf", "false", cwd=self.tmp)
        (self.tmp / "tools").mkdir()
        shutil.copy(CHECK, self.tmp / "tools" / "check_staged.py")
        self.png = png_bytes()

    @staticmethod
    def rmtree(path):
        def onerr(func, p, exc):
            os.chmod(p, 0o700)
            func(p)
        shutil.rmtree(path, onerror=onerr)

    def put(self, rel, content, add=True):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        if add:
            run("git", "add", rel, cwd=self.tmp)

    def put_entry(self, rel, content, mode):
        """Put an entry straight into the index with this mode, whatever the OS and the settings of git do with the working folder (a link is a blob with the mode 120000; no
        privilege of the OS is needed to make the entry, and where links are not supported git would turn a changed link back into a changed plain file)."""
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.tmp, input=content, capture_output=True, check=True).stdout.decode().strip()
        run("git", "update-index", "--add", "--cacheinfo", f"{mode},{blob},{rel}", cwd=self.tmp)

    def put_link(self, rel, content):
        """Stage `rel` as a symbolic link whose 'target' is `content`."""
        self.put_entry(rel, content, "120000")

    def check(self):
        return run(sys.executable, "-I", "-B", "-X", "utf8", "tools/check_staged.py", cwd=self.tmp, check=False)

    def assertAllowed(self):
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def assertRefused(self, needle):
        r = self.check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r

    def test_a_listed_picture_and_its_manifest_in_one_commit_pass(self):
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.put(PICTURES + "main_view.png", self.png)
        self.assertAllowed()

    def test_a_picture_without_a_manifest_is_refused(self):
        self.put(PICTURES + "main_view.png", self.png)
        self.assertRefused("not listed")

    def test_a_picture_that_the_manifest_does_not_list_is_refused(self):
        self.put(MANIFEST, check_staged.manifest_text({"other.png": png_bytes(seed=5)}))
        self.put(PICTURES + "main_view.png", self.png)
        self.assertRefused("not listed")

    def test_a_changed_picture_is_refused_after_the_manifest_was_committed(self):
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.put(PICTURES + "main_view.png", self.png)
        self.assertAllowed()
        run("git", "commit", "-q", "-m", "pictures", cwd=self.tmp)
        self.put(PICTURES + "main_view.png", png_bytes(seed=9))                                                           # another picture under the same name
        self.assertRefused("not the picture that")
        self.put(PICTURES + "main_view.png", self.png)                                                                    # back to the listed one: nothing is staged
        self.assertAllowed()

    def test_a_manifest_from_an_earlier_commit_lists_a_picture_of_a_later_one(self):
        self.put(MANIFEST, check_staged.manifest_text({"one.png": self.png, "two.png": png_bytes(seed=4)}))
        self.put(PICTURES + "one.png", self.png)
        run("git", "commit", "-q", "-m", "first", cwd=self.tmp)
        self.put(PICTURES + "two.png", png_bytes(seed=4))
        self.assertAllowed()

    def test_the_manifest_in_the_working_folder_does_not_count_only_the_one_in_the_index(self):
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}), add=False)                           # written, not staged
        self.put(PICTURES + "main_view.png", self.png)
        self.assertRefused("not listed")
        run("git", "add", MANIFEST, cwd=self.tmp)
        self.assertAllowed()
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": png_bytes(seed=8)}), add=False)                  # the working copy now lists another picture
        self.assertAllowed()                                                                                               # the index still lists this one: that is what is committed
        run("git", "rm", "-q", "--cached", "-f", MANIFEST, cwd=self.tmp)                                                   # the staged manifest is gone, the changed file stays on disk
        self.assertRefused("not listed")

    def test_a_picture_in_another_folder_or_with_metadata_or_too_big_is_refused(self):
        listed = check_staged.manifest_text({"main_view.png": self.png})
        self.put(MANIFEST, listed)
        self.put("docs/main_view.png", self.png)
        r = self.assertRefused("docs/main_view.png")
        self.assertIn("binary file", r.stdout)
        run("git", "rm", "-q", "--cached", "docs/main_view.png", cwd=self.tmp)
        noted = png_bytes(before=[(b"tEXt", b"Comment\0from a person")])
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": png_bytes()}) + line_of("noted.png", noted) + "\n")
        self.put(PICTURES + "noted.png", noted)
        self.assertRefused("tEXt")
        run("git", "rm", "-q", "--cached", PICTURES + "noted.png", cwd=self.tmp)
        self.put(PICTURES + "huge.png", png_bytes(idat=zlib.compress(random.Random(1).randbytes(320_000), 0)))
        self.assertRefused("larger than the allowed")

    def test_a_symbolic_link_is_refused_even_when_its_text_is_a_listed_picture(self):
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.put_link(PICTURES + "main_view.png", self.png)                                                                # an index entry of the kind that a link makes
        self.assertRefused("symbolic link")

    def test_a_committed_picture_that_becomes_a_symbolic_link_is_not_missed(self):
        """git calls this change a 'type change' (T), not an addition or a modification: a hook that looks only at A, C, M and R never sees it."""
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.put(PICTURES + "main_view.png", self.png)
        self.assertAllowed()
        run("git", "commit", "-q", "-m", "pictures", cwd=self.tmp)
        self.put_link(PICTURES + "main_view.png", self.png)
        self.assertEqual(run("git", "diff", "--cached", "--name-status", cwd=self.tmp).stdout.split()[0], "T")
        self.assertRefused("symbolic link")

    def test_a_committed_text_file_that_becomes_a_symbolic_link_is_refused_and_the_other_way_round_is_judged_as_text(self):
        self.put("docs/notes.txt", "plain text\n")
        run("git", "commit", "-q", "-m", "notes", cwd=self.tmp)
        self.put_link("docs/notes.txt", b"plain.txt")
        self.assertRefused("symbolic link")
        run("git", "commit", "-q", "-m", "a link", cwd=self.tmp)
        self.put_entry("docs/notes.txt", ("QUJD" * 100 + "\n").encode(), "100644")                                       # the link becomes a file again: a type change too, and the text rules read it
        self.assertEqual(run("git", "diff", "--cached", "--name-status", cwd=self.tmp).stdout.split()[0], "T")
        self.assertRefused("base64")

    def test_a_manifest_that_is_a_symbolic_link_lists_nothing(self):
        self.put_link(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}).encode())
        self.put(PICTURES + "main_view.png", self.png)
        r = self.assertRefused("not listed")
        self.assertIn("symbolic link", r.stdout)

    def test_a_manifest_with_a_bad_line_stops_the_commit(self):
        self.put(MANIFEST, "# header\nthis is not a line of the manifest\n")
        self.assertRefused("line 2")

    def test_a_forced_picture_outside_the_folder_stays_refused(self):
        self.put("assets/build/logo_1024.png", self.png)
        self.assertRefused("binary file")


class PicturesInAFolder(unittest.TestCase):
    """Rule 4 for --scan (deliveries, the release check): the manifest is the one inside the scanned folder."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="gw_pics_scan_"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.png = png_bytes()

    def put(self, rel, content):
        p = self.folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def scan(self):
        return run(sys.executable, "-I", "-B", "-X", "utf8", str(CHECK), "--scan", str(self.folder), cwd=self.folder, check=False)

    def test_a_listed_picture_passes_and_is_counted(self):
        self.put("README.md", "# hello\n")
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.put(PICTURES + "main_view.png", self.png)
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("3 files", r.stdout)
        self.assertEqual(check_staged.scan_folder(self.folder, []), 0)

    def test_every_refusal_of_the_hook_holds_for_a_folder_too(self):
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        cases = {"unlisted": (PICTURES + "other.png", self.png), "another folder": ("docs/main_view.png", self.png), "a subfolder": (PICTURES + "sub/main_view.png", self.png),
                 "a changed picture": (PICTURES + "main_view.png", png_bytes(seed=1)), "metadata": (PICTURES + "main_view.png", png_bytes(before=[(b"iTXt", b"k\0\0\0\0\0v")])),
                 "trailing bytes": (PICTURES + "main_view.png", png_bytes(tail=b"x")), "another binary": (PICTURES + "main_view.jpg", b"\xff\xd8\xff\xe0\0\x10JFIF\0" + bytes(50)),
                 "too big": (PICTURES + "main_view.png", png_bytes(idat=zlib.compress(random.Random(2).randbytes(320_000), 0)))}
        for label, (rel, data) in cases.items():
            with self.subTest(label):
                self.put(rel, data)
                r = self.scan()
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(rel, r.stdout)
                (self.folder / rel).unlink()
        self.assertEqual(self.scan().returncode, 0)

    def test_without_the_manifest_in_the_folder_no_picture_passes(self):
        self.put(PICTURES + "main_view.png", self.png)
        self.assertEqual(self.scan().returncode, 1)
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.assertEqual(self.scan().returncode, 0)

    def test_a_symbolic_link_is_refused(self):
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        outside = Path(tempfile.mkdtemp(prefix="gw_pics_out_"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (outside / "real.png").write_bytes(self.png)
        (self.folder / "assets" / "screenshots").mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(outside / "real.png", self.folder / PICTURES / "main_view.png")
        except (OSError, NotImplementedError):
            self.skipTest("this PC does not let a program make a symbolic link (the hook's refusal in the index is tested in PicturesInGit)")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("symbolic link", r.stdout)

    def test_a_symbolic_link_is_refused_without_making_one(self):
        import contextlib
        import io
        from unittest import mock
        self.put(MANIFEST, check_staged.manifest_text({"main_view.png": self.png}))
        self.put(PICTURES + "main_view.png", self.png)
        self.assertEqual(check_staged.scan_folder(self.folder, []), 0)
        real = Path.is_symlink
        out = io.StringIO()
        with mock.patch.object(Path, "is_symlink", lambda self_: self_.name == "main_view.png" or real(self_)), contextlib.redirect_stdout(out):          # the OS says: this one is a link
            rc = check_staged.scan_folder(self.folder, [])
        self.assertEqual(rc, 1)
        self.assertIn("main_view.png: a symbolic link", out.getvalue())

    def test_the_release_check_lets_no_picture_through(self):
        """tools/make_release.py asks check_file for every file it would pack, with no manifest: a picture in the package would stop the build."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("gw_release_under_test", ROOT / "tools" / "make_release.py")
        release = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = release
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(release)
        checker = release.load_checker()
        self.assertTrue(checker.check_file("gazewake/web/shot.png", lambda: self.png, len(self.png), []))
        self.assertTrue(checker.check_file(PICTURES + "main_view.png", lambda: self.png, len(self.png), []))
        self.assertNotIn(".png", release.PACKAGE_SUFFIXES)


if __name__ == "__main__":
    unittest.main(verbosity=2)
