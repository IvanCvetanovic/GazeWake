"""Tests of the command line (gazewake/cli.py), run_gazewake.py and Start_GazeWake.bat. Synthetic folder trees only; the folder window and the browser are
replaced by stand-ins, and everything GazeWake remembers goes to a throw-away GAZEWAKE_HOME.   Run:  python -I -B -X utf8 tests/test_cli.py"""
import contextlib
import http.client
import io
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_library import make_zip  # noqa: E402  (only this name: importing the test classes would run them twice)
from gazewake import annotations, cli, library, server  # noqa: E402

BAT = ROOT / "Start_GazeWake.bat"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.home = self.d / "home"
        patch = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.data = self.d / "data"
        make_zip(self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip")
        make_zip(self.data / "SampleWalks" / "270720" / "P02" / "eyetracker" / "b.zip")
        self.settings = self.home / "settings.json"

    def run_main(self, argv, picker=None, browser=None, run=None):
        """(exit code, stdout, stderr, calls) - calls: picked / opened urls / served servers."""
        calls = {"picker": 0, "urls": [], "servers": []}

        def default_picker():
            calls["picker"] += 1
            return picker() if callable(picker) else picker

        def default_browser(url):
            calls["urls"].append(url)
            return browser if browser is not None else True

        def default_run(srv):
            calls["servers"].append(srv)
            if run:
                run(srv)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv, picker=default_picker, browser=default_browser, run=default_run)
        self.assertNotIn("Traceback", out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue(), calls


class FirstRunAndRememberedFolder(Base):
    def test_first_run_asks_for_the_folder_remembers_it_and_serves(self):
        seen = {}

        def look(srv):
            srv.start_in_thread()
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request("GET", f"/t/{srv.token}/api/library", headers={"Host": f"127.0.0.1:{srv.server_address[1]}"})
            seen["library"] = json.loads(c.getresponse().read())
            c.close()
            srv.shutdown()
        code, out, err, calls = self.run_main(["--no-browser"], picker=str(self.data), run=look)
        self.assertEqual((code, calls["picker"], err), (0, 1, ""))
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), {"version": 1, "data_root": os.path.normpath(str(self.data))})
        self.assertIn("2 recordings found.", out)
        self.assertRegex(out, r"GazeWake is running at http://127\.0\.0\.1:\d+/t/[A-Za-z0-9_-]+/\n")
        self.assertIn("Close this window to stop GazeWake.", out)
        self.assertTrue(out.rstrip().endswith("GazeWake stopped."))
        self.assertEqual([e["label"] for e in seen["library"]], ["P01 - 20 Jul 2027", "P02 - 20 Jul 2027"])
        self.assertEqual(calls["servers"][0].fileno(), -1)                                   # the server was closed afterwards
        self.assertTrue((self.home / "annotations").is_dir())

    def test_a_later_run_reuses_the_folder_and_says_how_to_change_it(self):
        self.run_main(["--no-browser"], picker=str(self.data))
        code, out, err, calls = self.run_main(["--no-browser"], picker=lambda: self.fail("the folder window must not open again"))
        self.assertEqual((code, calls["picker"]), (0, 0))
        self.assertIn("Using the data folder you chose before", out)
        self.assertIn("--choose-folder", out)

    def test_choose_folder_asks_again_and_remembers_the_new_choice(self):
        self.run_main(["--no-browser"], picker=str(self.data))
        other = self.d / "other"
        make_zip(other / "walk" / "c.zip")
        code, out, err, calls = self.run_main(["--no-browser", "--choose-folder"], picker=str(other))
        self.assertEqual((code, calls["picker"], "1 recording found." in out), (0, 1, True))
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["data_root"], os.path.normpath(str(other)))

    def test_a_remembered_folder_that_is_gone_is_said_and_asked_again(self):
        self.run_main(["--no-browser"], picker=str(self.data))
        shutil.rmtree(self.data)
        make_zip(self.d / "moved" / "w" / "a.zip")
        code, out, err, calls = self.run_main(["--no-browser"], picker=str(self.d / "moved"))
        self.assertEqual((code, calls["picker"]), (0, 1))
        self.assertIn("not available now", out)

    def test_cancelling_the_folder_window_ends_with_a_plain_message_and_remembers_nothing(self):
        code, out, err, calls = self.run_main(["--no-browser"], picker=None)
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("No folder was chosen", err)
        self.assertFalse(self.settings.exists())

    def test_a_folder_window_that_cannot_open_is_a_plain_message(self):
        def broken():
            raise cli.CliError("The folder window could not be opened. Start GazeWake with --data-root \"<folder>\" instead.")
        code, out, err, calls = self.run_main(["--no-browser"], picker=broken)
        self.assertEqual(code, 1)
        self.assertIn("--data-root", err)

    def test_a_folder_without_recordings_is_not_remembered_and_the_reasons_are_shown(self):
        empty = self.d / "empty"
        make_zip(empty / "x" / "notes.zip", names=("notes.txt",))
        code, out, err, calls = self.run_main(["--no-browser"], picker=str(empty))
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("No eye-tracker recordings were found", err)
        self.assertIn("not an eye-tracker export", err)
        self.assertIn("--choose-folder", err)
        self.assertFalse(self.settings.exists())

    def test_an_unwritable_settings_place_does_not_stop_the_program(self):
        blocker = self.d / "blocker"
        blocker.write_text("a file where the home folder should be")
        with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(blocker / "inside")}):
            code, out, err, calls = self.run_main(["--no-browser", "--annotations-dir", str(self.d / "ann")], picker=str(self.data))
        self.assertEqual(code, 0)
        self.assertIn("could not remember this folder", out)

    def test_damaged_settings_are_ignored(self):
        self.home.mkdir()
        for content in (b"not json", b"[]", b'{"data_root": 5}', b'{"data_root": ""}', b"\xff\xfe"):
            self.settings.write_bytes(content)
            code, out, err, calls = self.run_main(["--no-browser"], picker=str(self.data))
            self.assertEqual((code, calls["picker"]), (0, 1), content)


class Sources(Base):
    def test_data_root_is_used_without_the_window_and_not_remembered(self):
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)], picker=lambda: self.fail("no window"))
        self.assertEqual((code, calls["picker"]), (0, 0))
        self.assertFalse(self.settings.exists())

    def test_zip_can_be_given_several_times_and_combined_with_a_folder(self):
        a = self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip"
        extra = self.d / "extra" / "c.zip"
        make_zip(extra)
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(a), "--zip", str(extra)], picker=lambda: self.fail("no window"))
        self.assertEqual(code, 0)
        self.assertEqual(sorted(e.label for e in calls["servers"][0].registry.entries.values()), ["P01 - 20 Jul 2027", "extra"])
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(a), "--data-root", str(self.data)])
        self.assertEqual(len(calls["servers"][0].registry.entries), 2)                       # a.zip is not listed twice

    def test_bad_zip_arguments_are_plain_messages(self):
        notzip = self.d / "x.zip"
        notzip.write_text("not a zip")
        foreign = self.d / "y.zip"
        make_zip(foreign, names=("a.txt",))
        for arg, text in ((str(self.d / "missing.zip"), "was not found"), (str(notzip), "not a readable zip"), (str(foreign), "not an eye-tracker export")):
            with self.subTest(arg=arg):
                code, out, err, calls = self.run_main(["--no-browser", "--zip", arg])
                self.assertEqual((code, calls["servers"]), (1, []))
                self.assertIn(text, err)

    def test_a_missing_data_root_is_a_plain_message(self):
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.d / "nope")])
        self.assertEqual(code, 1)
        self.assertIn("The folder was not found", err)

    def test_the_database(self):
        db = self.d / "urban_heat.sqlite"
        db.write_bytes(b"made-up")
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--db", str(db)])
        self.assertTrue(all(e.db_path == str(db) for e in calls["servers"][0].registry.entries.values()))
        self.assertIn("Urban Heat database was found", out)
        a = self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip"
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(a), "--db", str(db)])
        self.assertEqual(next(iter(calls["servers"][0].registry.entries.values())).db_path, str(db))
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--db", str(self.d / "nope.sqlite")])
        self.assertEqual(code, 1)
        self.assertIn("database file was not found", err)
        code, out, err, calls = self.run_main(["--no-browser", "--zip", str(a), "--db", str(self.d / "nope.sqlite")])
        self.assertEqual(code, 1)

    def test_the_database_next_to_the_data_folder_is_found_by_itself(self):
        sibling = self.d / "database" / "build" / library.DB_NAME
        sibling.parent.mkdir(parents=True)
        sibling.write_bytes(b"made-up")
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)])
        self.assertTrue(all(e.db_path == str(sibling) for e in calls["servers"][0].registry.entries.values()))

    def test_gpx_and_time_zone_arguments(self):
        gpx = self.d / "walk.gpx"
        gpx.write_text("<gpx/>")
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--gpx", str(gpx), "--tz", "UTC"])
        self.assertEqual(code, 0)
        self.assertIn("used for every recording", out)                                       # two recordings, one GPS track
        self.assertEqual(self.run_main(["--no-browser", "--data-root", str(self.data), "--gpx", str(self.d / "nope.gpx")])[0], 1)
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--tz", "Mars/Olympus"])
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("Mars/Olympus", err)

    def test_the_default_session_factory_hands_gpx_and_zone_to_the_session(self):
        opened = []

        class Session:
            @classmethod
            def open(cls, zip_path, **kw):
                opened.append((zip_path, kw))
                s = cls()
                s.rid = kw["rid"]                                  # the real Session takes the id as an argument and keeps it
                return s
        fake = type(sys)("gazewake.session")
        fake.Session = Session
        gpx = self.d / "walk.gpx"
        gpx.write_text("<gpx/>")
        with mock.patch.dict(sys.modules, {"gazewake.session": fake}), mock.patch.object(sys.modules["gazewake"], "session", fake, create=True):
            code, out, err, calls = self.run_main(["--no-browser", "--zip", str(self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip"),
                                                   "--gpx", str(gpx), "--tz", "Europe/London"])
            srv = calls["servers"][0]
            entry = next(iter(srv.registry.entries.values()))
            session = srv.registry.session(entry.rid)
        self.assertEqual(opened[0][1], {"db_path": None, "gpx_path": str(gpx), "tz": "Europe/London", "label": entry.label, "rid": entry.rid})
        self.assertEqual(session.rid, entry.rid)                                             # the id of api/library is the session's id

    def test_the_annotations_folder(self):
        ann = self.d / "my notes"
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--annotations-dir", str(ann)])
        self.assertEqual(code, 0)
        self.assertTrue(ann.is_dir())
        self.assertEqual(calls["servers"][0].registry.annotations_dir, ann)
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--annotations-dir", str(ROOT / "annotations")])
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("must not be inside the GazeWake program folder", err)
        self.assertFalse((ROOT / "annotations").exists())


class BrowserAndPort(Base):
    def test_the_browser_gets_the_address_with_the_id_only_for_a_single_recording(self):
        a = self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip"
        code, out, err, calls = self.run_main(["--zip", str(a)])
        srv = calls["servers"][0]
        rid = next(iter(srv.registry.entries))
        self.assertEqual(calls["urls"], [f"{srv.url}?rid={rid}"])
        code, out, err, calls = self.run_main(["--data-root", str(self.data)])
        self.assertEqual(calls["urls"], [calls["servers"][0].url])

    def test_no_browser_means_no_browser(self):
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)])
        self.assertEqual(calls["urls"], [])

    def test_a_browser_that_cannot_be_started_is_a_plain_hint(self):
        for result in (False, "raise"):
            with self.subTest(result=result):
                def browser(url, result=result):
                    if result == "raise":
                        raise OSError("no browser")
                    return result
                calls = {"servers": []}
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = cli.main(["--data-root", str(self.data)], picker=None, browser=browser, run=lambda s: calls["servers"].append(s))
                self.assertEqual(code, 0)
                self.assertIn("could not open your browser by itself", out.getvalue())
                self.assertIn("GazeWake is running at", out.getvalue())

    def test_the_server_listens_on_loopback_and_a_free_port_is_found(self):
        holder = socket.socket()
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        busy = holder.getsockname()[1]
        self.addCleanup(holder.close)
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--port", str(busy)])
        srv = calls["servers"][0]
        self.assertEqual(srv.server_address[0], "127.0.0.1")
        self.assertGreater(srv.server_address[1], busy)
        self.assertIn(f"Port {busy} is busy; using port {srv.server_address[1]} instead.", out)

    def test_the_default_port_is_tried_first(self):
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)])
        port = calls["servers"][0].server_address[1]
        self.assertTrue(cli.DEFAULT_PORT <= port < cli.DEFAULT_PORT + cli.PORT_TRIES, port)

    def test_port_zero_lets_windows_choose(self):
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--port", "0"])
        self.assertEqual(code, 0)
        self.assertNotEqual(calls["servers"][0].server_address[1], 0)

    def test_no_free_port_is_a_plain_message(self):
        busy = OSError(10048, "address in use", None, 10048)
        with mock.patch.object(server, "GazeWakeServer", side_effect=busy):
            code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data), "--port", "9000"])
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("No free port was found from 9000 to 9049", err)
        self.assertIn("--port", err)

    def test_another_network_problem_is_a_plain_message(self):
        with mock.patch.object(server, "GazeWakeServer", side_effect=OSError(0, "the network is down", None, 10050)):
            code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)])
        self.assertEqual((code, calls["servers"]), (1, []))
        self.assertIn("could not open a network port", err)

    def test_a_bad_port_number_is_refused_by_the_argument_parser(self):
        for bad in ("abc", "-1", "70000", "1.5"):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                cli.parse_args(["--port", bad])
            self.assertEqual(cm.exception.code, 2)

    def test_ctrl_c_stops_cleanly_while_serving_and_while_starting(self):
        def press_ctrl_c(srv):
            raise KeyboardInterrupt
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)], run=press_ctrl_c)
        self.assertEqual((code, calls["servers"][0].fileno()), (0, -1))                      # stopped and the port was given back
        self.assertTrue(out.rstrip().endswith("GazeWake stopped."))
        with mock.patch.object(library, "scan", side_effect=KeyboardInterrupt):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["--no-browser", "--data-root", str(self.data)], picker=None, browser=None, run=None), 0)
            self.assertIn("GazeWake stopped.", out.getvalue())

    def test_selftest_results_are_printed_for_a_driver_program(self):
        out_seen = {}

        def post(srv):
            srv.start_in_thread()
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request("POST", f"/t/{srv.token}/api/selftest", body=b'{"ok": true, "n": 3}',
                      headers={"Host": f"127.0.0.1:{srv.server_address[1]}", "Content-Type": "application/json"})
            out_seen["status"] = c.getresponse().status
            c.close()
            srv.shutdown()
        code, out, err, calls = self.run_main(["--no-browser", "--selftest", "--data-root", str(self.data)], run=post)
        self.assertEqual(out_seen["status"], 204)
        self.assertIn('SELFTEST_RESULT {"ok":true,"n":3}', out)
        code, out, err, calls = self.run_main(["--no-browser", "--data-root", str(self.data)])
        self.assertFalse(calls["servers"][0].selftest)


class RunTestsTool(unittest.TestCase):
    """tools/run_tests.py on a throw-away folder of tiny test files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        good = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\nunittest.main()\n"
        (self.dir / "test_good.py").write_text(good)
        (self.dir / "test_bad.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.fail('this one fails on purpose')\nunittest.main()\n")
        (self.dir / "test_other.py").write_text(good)
        (self.dir / "test_e2e_pages.py").write_text("import sys\nprint('browser env:', __import__('os').environ.get('GAZEWAKE_BROWSER'))\n")
        (self.dir / "test_marked.py").write_text("# needs-browser\nraise SystemExit(0)\n")
        (self.dir / "helper.py").write_text("raise SystemExit(1)\n")

    def run_tool(self, *args, env=None):
        return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "run_tests.py"), "--tests-dir", str(self.dir), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env or dict(os.environ), timeout=120)

    def test_one_line_per_file_a_summary_and_the_exit_code(self):
        r = self.run_tool()
        self.assertEqual(r.returncode, 1)
        lines = r.stdout.splitlines()
        self.assertRegex(lines[0], r"^FAILED\s+test_bad\.py\s+\(1 tests, [\d.]+ s\)")
        self.assertTrue(any("this one fails on purpose" in line and line.startswith("    ") for line in lines))      # the end of the output is shown, indented
        self.assertRegex(r.stdout, r"(?m)^ok\s+test_good\.py\s+\(2 tests, [\d.]+ s\)")
        self.assertRegex(r.stdout, r"(?m)^skipped\s+test_e2e_pages\.py\s+\(needs a browser; use --browser\)")
        self.assertRegex(r.stdout, r"(?m)^skipped\s+test_marked\.py")
        self.assertNotIn("helper.py", r.stdout)                                                   # only test_*.py files
        self.assertIn("5 test files: 2 ok, 1 failed, 2 skipped (browser)", r.stdout)

    def test_exit_code_zero_when_everything_passes_and_words_select_files(self):
        r = self.run_tool("good", "other")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("2 test files: 2 ok, 0 failed", r.stdout)
        self.assertNotIn("skipped", r.stdout)

    def test_browser_tests_run_with_the_flag_and_every_file_gets_the_environment_variable(self):
        r = self.run_tool("e2e", "--browser")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertRegex(r.stdout, r"(?m)^ok\s+test_e2e_pages\.py")
        (self.dir / "test_envcheck.py").write_text("import os, sys\nsys.exit(int(os.environ.get('GAZEWAKE_BROWSER', '0')))\n")      # exit code 1 when the variable is 1
        self.assertEqual(self.run_tool("envcheck", "--browser").returncode, 1)
        self.assertEqual(self.run_tool("envcheck").returncode, 0)
        self.assertEqual(self.run_tool("envcheck", env=dict(os.environ, GAZEWAKE_BROWSER="1")).returncode, 0)     # without the flag a stale value is removed

    def test_a_test_file_that_hangs_is_reported_as_failed(self):
        (self.dir / "test_hang.py").write_text("import time\ntime.sleep(60)\n")
        r = self.run_tool("hang", "--timeout", "2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("timed out after 2 seconds", r.stdout)

    def test_no_test_files_is_a_failure_with_a_message(self):
        r = self.run_tool("nothing_matches_this")
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "No test files found."))


class FolderWindow(unittest.TestCase):
    def test_the_windows_folder_dialog_is_asked_for_an_existing_folder(self):
        from tkinter import filedialog
        with mock.patch.object(filedialog, "askdirectory", return_value="C:/some/where") as ask:
            try:
                chosen = cli.ask_for_folder()
            except cli.CliError:
                self.skipTest("no window can be opened in this session")
        self.assertEqual(chosen, "C:/some/where")
        self.assertTrue(ask.call_args.kwargs["mustexist"])
        self.assertIn("eye-tracker recordings", ask.call_args.kwargs["title"])
        with mock.patch.object(filedialog, "askdirectory", return_value=""):
            self.assertIsNone(cli.ask_for_folder())                                          # closed without a choice

    def test_a_missing_tkinter_is_a_plain_message(self):
        with mock.patch.dict(sys.modules, {"tkinter": None}), self.assertRaises(cli.CliError) as cm:
            cli.ask_for_folder()
        self.assertIn("--data-root", str(cm.exception))


class Scripts(Base):
    def run_py(self, *args, cwd=None):
        env = dict(os.environ)
        return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, cwd=cwd or self.d, env=env, timeout=120)

    def test_run_gazewake_works_from_any_folder_without_the_repository_on_the_path(self):
        r = self.run_py(str(ROOT / "run_gazewake.py"), "--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("usage: GazeWake", r.stdout)

    def test_run_gazewake_reports_problems_in_plain_words(self):
        r = self.run_py(str(ROOT / "run_gazewake.py"), "--no-browser", "--zip", str(self.d / "missing.zip"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("The zip file was not found", r.stderr)
        self.assertNotIn("Traceback", r.stderr + r.stdout)
        r = self.run_py(str(ROOT / "run_gazewake.py"), "--no-such-option")
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage: GazeWake", r.stderr)

    def test_a_console_that_cannot_show_a_letter_shows_a_question_mark_instead_of_failing(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        r = subprocess.run([sys.executable, "-B", "-X", "utf8=0", str(ROOT / "run_gazewake.py"), "--no-browser", "--zip", "\u03a9mega\u2192.zip"], capture_output=True, text=True,
                           encoding="ascii", errors="replace", stdin=subprocess.DEVNULL, cwd=self.d, env=dict(env, PYTHONIOENCODING="ascii"), timeout=120)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("The zip file was not found", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_an_old_python_is_told_what_to_do(self):
        err = io.StringIO()
        with mock.patch.object(sys, "version_info", (3, 10, 0, "final", 0)), contextlib.redirect_stdout(err), self.assertRaises(SystemExit) as cm:
            runpy.run_path(str(ROOT / "run_gazewake.py"), run_name="not_main")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("needs Python 3.11 or newer; this is Python 3.10", err.getvalue())
        self.assertIn("python.org", err.getvalue())
        self.assertIn("Add python.exe to PATH", err.getvalue())

    def test_damaged_program_files_are_told_in_plain_words(self):
        copy = self.d / "copy"
        copy.mkdir()
        shutil.copy(ROOT / "run_gazewake.py", copy / "run_gazewake.py")
        r = self.run_py(str(copy / "run_gazewake.py"), "--help")
        self.assertEqual(r.returncode, 1)
        self.assertIn("incomplete or damaged", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)


class BatchFile(Base):
    def test_bytes_are_plain_ascii_with_windows_line_ends(self):
        data = BAT.read_bytes()
        data.decode("ascii")                                                                 # raises if any non-ASCII byte is there
        self.assertTrue(data.endswith(b"\r\n"))
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), "a line ends with a bare LF")
        self.assertEqual(data.count(b"\r"), data.count(b"\r\n"), "a bare CR is in the file")
        self.assertNotIn(b"\t", data)
        self.assertNotIn(b"\x00", data)
        self.assertLess(max(len(line) for line in data.split(b"\r\n")), 200)
        self.assertTrue(data.startswith(b"@echo off\r\n"))

    def test_it_follows_the_pattern_of_the_database_launcher(self):
        text = BAT.read_text(encoding="ascii")
        for part in ("setlocal", 'set "ROOT=%~dp0"', "chcp 65001 >nul", 'chcp %OLDCP% >nul', "GAZEWAKE_NO_PAUSE", "GAZEWAKE_PYTHON", 'set "CAND=py"', 'set "CARG=-3"',
                     'set "CAND=python"', "-E -B -X utf8", '"%ROOT%run_gazewake.py" %*', "sys.version_info >= (3, 11)", "python.org", "Add python.exe to PATH", "exit /b %RC%"):
            self.assertIn(part, text)
        self.assertLess(text.index('set "CAND=py"'), text.index('set "CAND=python"'))          # py -3 first, then python

    def program_copy(self, name):
        """A copy of the program (code only) in a folder with a nasty name, to see that the launcher copes with it."""
        dest = self.d / name
        dest.mkdir()
        shutil.copy(BAT, dest / BAT.name)
        shutil.copy(ROOT / "run_gazewake.py", dest / "run_gazewake.py")
        shutil.copytree(ROOT / "gazewake", dest / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "web"))
        return dest

    def run_bat(self, folder, *args, env_extra=None, pause=False, bat=None):
        env = dict(os.environ)
        env.pop("GAZEWAKE_NO_PAUSE", None)
        if not pause:
            env["GAZEWAKE_NO_PAUSE"] = "1"
        env.update(env_extra or {})
        return subprocess.run([str(bat or folder / BAT.name), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, cwd=self.d, env=env, timeout=120)

    def test_it_starts_the_program_from_a_folder_with_difficult_characters(self):
        for name in ("plain", "with spaces", "caf\u00e9 \u00fcber", "a & b", "(brackets) [and] {braces}", "caret ^ bang ! tilde ~ and 100%", "equals = comma , semicolon ;"):
            with self.subTest(name=name):
                folder = self.program_copy(name)
                r = self.run_bat(folder, "--help")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("usage: GazeWake", r.stdout)

    def test_arguments_with_difficult_characters_reach_the_program(self):
        folder = self.program_copy("prog")
        r = self.run_bat(folder, "--no-browser", "--zip", str(self.d / "caf\u00e9 & (x) ^ 100%.zip"))
        self.assertEqual(r.returncode, 1)
        shown = r.stdout + r.stderr                                                          # both streams end up in the window
        self.assertIn("The zip file was not found", shown)
        self.assertIn("caf\u00e9 & (x) ^ 100%.zip", shown)
        self.assertNotIn("Traceback", shown)

    def test_a_real_start_through_the_launcher_and_the_window_is_left_as_it_was(self):
        folder = self.program_copy("prog")
        before = subprocess.run("cmd /d /c chcp", capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
        # the launcher runs, the program finds no folder to show and stops; afterwards the code page is the old one again
        r = subprocess.run(f'cmd /d /s /c ""{folder / BAT.name}" --no-browser --zip nothing.zip & chcp"', capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, cwd=self.d, env=dict(os.environ, GAZEWAKE_NO_PAUSE="1"), timeout=120)
        self.assertIn("The zip file was not found", r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], before.splitlines()[-1])

    def test_it_waits_for_a_key_at_the_end_unless_told_not_to_and_never_hangs_on_a_closed_stdin(self):
        folder = self.program_copy("prog")
        r = self.run_bat(folder, "--help", pause=True)
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout, r"(?i)press any key|taste|key")
        r = self.run_bat(folder, "--help")
        self.assertNotRegex(r.stdout, r"(?i)press any key")

    def test_the_exit_code_of_the_program_is_the_exit_code_of_the_launcher(self):
        folder = self.program_copy("prog")
        self.assertEqual(self.run_bat(folder, "--no-such-option").returncode, 2)
        self.assertEqual(self.run_bat(folder, "--no-browser", "--zip", "nothing.zip").returncode, 1)

    def test_a_named_python_that_does_not_exist_is_a_plain_message(self):
        folder = self.program_copy("prog")
        r = self.run_bat(folder, env_extra={"GAZEWAKE_PYTHON": str(self.d / "no" / "python.exe")})
        self.assertEqual(r.returncode, 1)
        self.assertIn("GAZEWAKE_PYTHON does not exist", r.stdout)

    def test_a_named_python_that_is_not_python_is_treated_as_no_python(self):
        folder = self.program_copy("prog")
        r = self.run_bat(folder, env_extra={"GAZEWAKE_PYTHON": str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "where.exe")})
        self.assertEqual(r.returncode, 1)
        self.assertIn("no Python was found", r.stdout)

    def test_a_named_python_is_used(self):
        folder = self.program_copy("prog")
        r = self.run_bat(folder, "--help", env_extra={"GAZEWAKE_PYTHON": sys.executable})
        self.assertEqual(r.returncode, 0)
        self.assertIn("usage: GazeWake", r.stdout)

    def edited_copy(self, old, new):
        folder = self.program_copy("edited")
        text = (folder / BAT.name).read_bytes().decode("ascii")
        self.assertIn(old, text)
        (folder / BAT.name).write_bytes(text.replace(old, new).encode("ascii"))
        return folder

    def test_no_python_on_the_pc_gives_the_install_instructions(self):
        folder = self.edited_copy('set "CAND=py"', 'set "CAND=no_such_launcher_here"')
        text = (folder / BAT.name).read_bytes().decode("ascii").replace('set "CAND=python"', 'set "CAND=no_such_python_here"')
        (folder / BAT.name).write_bytes(text.encode("ascii"))
        r = self.run_bat(folder, "--help")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no Python was found on this PC", r.stdout)
        self.assertIn("python.org", r.stdout)
        self.assertIn('"Add python.exe to PATH"', r.stdout)
        self.assertNotIn("usage: GazeWake", r.stdout)

    def test_a_python_that_is_too_old_is_told_so(self):
        folder = self.edited_copy("sys.version_info >= (3, 11)", "sys.version_info >= (9, 0)")
        r = self.run_bat(folder, "--help")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Python 3.11 or newer, but the Python on this PC is older", r.stdout)
        self.assertIn("python.org", r.stdout)
        self.assertNotIn("usage: GazeWake", r.stdout)

    def test_a_folder_that_is_too_deep_is_told_so(self):
        deep = self.d
        while len(str(deep)) < 170:
            deep = deep / ("deep_folder_" + "x" * 20)
        deep = deep / ("x" * (215 - len(str(deep)) - 1))                                     # 215 characters: too deep for the launcher, still a usable path
        deep.mkdir(parents=True)
        shutil.copy(BAT, deep / BAT.name)
        r = self.run_bat(deep, bat=deep / BAT.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn("too deep inside other folders", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
