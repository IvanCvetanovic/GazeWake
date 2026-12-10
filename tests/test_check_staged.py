"""Tests for tools/check_staged.py in a throw-away git repository (nothing here touches the real repository or any real data).
Run:  python -I -B -X utf8 tests/test_check_staged.py
Every "bad" value below is made up and carries the marker synthetic-ok so that the guard does not trip on this file itself."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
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

    def test_a_table_under_a_name_that_dresses_it_up_is_judged_like_the_table(self):
        table = "t,x,y\n" + "".join(f"{i},{i * 0.5},{i * 0.25}\n" for i in range(60))
        row = ", ".join(str(i * 7 % 101) for i in range(50))
        for name in ("export.csv.bak", "export.csv.1", "export.csv~", "export.csv.old", "dir/export.tsv.txt", "walk.CSV.Bak"):
            with self.subTest(name):
                self.assertIn("table of 61 lines", rules(name, table)[0], name)
        self.assertTrue(rules("big.csv.bak", "a,b\n" + "x" * 25_000 + "\n"))                  # few lines but big
        self.assertTrue(rules("series.csv.bak", row))                                          # a row of many numbers, in a name that is not data-like by itself
        self.assertEqual(rules("small.csv.bak", "t,x\n1,2\n3,4\n"), [])                       # a small example stays allowed
        self.assertEqual(rules("notes.md", table), [])                                          # unchanged: a document may quote a table
        self.assertEqual(rules("export.csv.md", table), [])                                     # the last extension is a document, not a dress-up
        self.assertEqual(rules("report.bak", table), [])                                        # a backup of something that is not a table
        self.assertEqual(rules("series.csv.bak", row + "  synthetic-ok"), [])                   # the marker exempts the line rule as before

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
