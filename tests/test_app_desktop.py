"""Tests of the Windows app's start (gazewake/desktop.py): the parts that need no window. Made-up data only; no browser is started, no message box is shown,
no mutex or other process-wide setting is touched except where a test says so (a mutex with a name of its own), and everything GazeWake remembers goes to a
throw-away GAZEWAKE_HOME.   Run:  python -I -B -X utf8 tests/test_app_desktop.py"""
import ast
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_library import make_zip  # noqa: E402  (only this name: importing the test classes would run them twice)
from gazewake import annotations, cli, desktop, doctor  # noqa: E402

TOKEN = "SECRETtokenSECRET0123456789"                      # a made-up secret of the address
ACCENT_FOLDER = "Br\u00f6wser M\u00fcller"                 # a folder name with a space and an accented letter


def leaks(text: str) -> bool:
    """True when any piece of the made-up secret (six characters or more, from anywhere in it) is in the text."""
    return any(TOKEN[i:i + 6] in text for i in range(len(TOKEN) - 5))


class NoStreams:
    """sys.stdout and sys.stderr are None, as in pythonw. They are put back afterwards, whatever happens."""

    def __enter__(self):
        self.saved = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = None

    def __exit__(self, *exc):
        sys.stdout, sys.stderr = self.saved


class Home(unittest.TestCase):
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


# =====================================================================================================================
# the contract: the names that the installer (tools/windows_app/gazewake.iss) and a second start rely on
# =====================================================================================================================
class Contract(unittest.TestCase):
    def test_the_names_that_the_installer_relies_on(self):
        self.assertEqual((desktop.WINDOW_TITLE, desktop.WINDOW_CLASS, desktop.APP_ID, desktop.MUTEX_NAME, desktop.ICON_NAME, desktop.BROWSER_ENV),
                         ("GazeWake", "TkTopLevel", "GazeWake.Viewer", "GazeWakeApp", "GazeWake.ico", "GAZEWAKE_BROWSER"))

    def test_the_text_that_marks_a_second_start_is_the_text_of_cli(self):
        self.assertTrue(cli.already_running_text({"port": 8750, "started": "10:15"}).startswith(desktop.ALREADY_RUNNING))

    def test_a_fresh_start_of_the_module_imports_no_window_toolkit_and_no_optional_feature(self):
        code = ("import sys; sys.path.insert(0, %r); import gazewake.desktop\n"
                "bad = sorted(m for m in ('tkinter', 'gazewake.face_engine', 'gazewake.api_face', 'gazewake.api_voice', 'gazewake.api_live', 'gazewake.api_stimulus') if m in sys.modules)\n"
                "print('clean' if not bad else bad)" % str(ROOT))
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "clean"), done.stderr)

    def test_a_console_run_shows_no_message_box_and_keeps_its_streams(self):
        """With a console (stdout and stderr exist) the text goes there and a box would only wait for a click: --help and a wrong option run in a fresh process."""
        for argv, code, where, text in ((["--help"], 0, "stdout", "usage:"), (["--port", "x"], 2, "stderr", "the port must be a number")):
            script = f"import sys; sys.path.insert(0, {str(ROOT)!r}); from gazewake import desktop; sys.exit(desktop.main({argv!r}, setup=lambda: None))"
            done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
                                  env={k: v for k, v in os.environ.items() if not k.upper().startswith(("GAZEWAKE_", "PYTHON"))})
            self.assertEqual(done.returncode, code, done.stderr)
            self.assertIn(text, done.stdout if where == "stdout" else done.stderr)


# =====================================================================================================================
# the secret of the address and the in-memory sink
# =====================================================================================================================
class Secret(unittest.TestCase):
    def test_the_secret_part_of_an_address_is_hidden(self):
        self.assertEqual(desktop.scrub(f"GazeWake is running at http://127.0.0.1:8750/t/{TOKEN}/\nand http://127.0.0.1:8751/t/{TOKEN}/api/x"),
                         "GazeWake is running at http://127.0.0.1:8750/t/<hidden>/\nand http://127.0.0.1:8751/t/<hidden>/api/x")
        self.assertEqual(desktop.scrub("nothing to hide at /t/ or /about/t"), "nothing to hide at /t/ or /about/t")

    def test_the_sink_keeps_text_and_hides_the_secret_even_when_it_arrives_in_pieces(self):
        sink = desktop.Sink()
        sink.write("GazeWake is running at http://127.0.0.1:8750/t/" + TOKEN[:9])
        self.assertNotIn(TOKEN[:9], sink.text())                       # the first piece alone (a line that is not finished) is hidden too
        sink.write(TOKEN[9:] + "/\nsecond line")
        text = sink.text()
        self.assertEqual(text, "GazeWake is running at http://127.0.0.1:8750/t/<hidden>/\nsecond line")
        self.assertNotIn(TOKEN[:6], text)
        sink.write("\nhalf a line /t/" + TOKEN)                       # not finished: the text asked for now must not show it either
        self.assertNotIn(TOKEN[:6], sink.text())
        self.assertTrue(sink.text().endswith("half a line /t/<hidden>"))

    def test_a_traceback_that_names_the_address_is_scrubbed_in_the_sink(self):
        sink = desktop.Sink()
        try:
            raise RuntimeError(f"could not reach http://127.0.0.1:8750/t/{TOKEN}/api/library")
        except RuntimeError:
            traceback.print_exc(file=sink)
        self.assertIn("RuntimeError: could not reach http://127.0.0.1:8750/t/<hidden>/api/library", sink.text())
        self.assertNotIn(TOKEN[:6], sink.text())

    def test_the_sink_is_bounded_in_lines_and_in_the_length_of_a_line(self):
        sink = desktop.Sink()
        for i in range(1000):
            sink.write(f"line {i}\n")
        lines = sink.text().split("\n")
        self.assertEqual((len(lines), lines[0], lines[-1]), (desktop.KEEP_LINES, "line 800", "line 999"))
        sink = desktop.Sink()
        sink.write("x" * (desktop.MAX_LINE * 3) + "\n")
        self.assertLessEqual(len(sink.text()), desktop.MAX_LINE + 3)
        sink = desktop.Sink()
        for _ in range(50):                                           # a line that never ends is filed in pieces: memory stays small, an address is never cut open
            sink.write("y" * 5000)
        sink.write(f" /t/{TOKEN}/")
        self.assertLess(len(sink.text()), desktop.KEEP_LINES * desktop.MAX_LINE)
        self.assertFalse(leaks(sink.text()))
        for gap in range(0, 140, 4):                                  # the end of the line is cut where the address begins, wherever that is
            sink = desktop.Sink()
            sink.write("z" * (4 * desktop.MAX_LINE - 3 - gap) + f"/t/{TOKEN}/" + "w" * gap + "q" * 20)
            self.assertFalse(leaks(sink.text()), gap)

    def test_the_sink_writes_nothing_to_disk(self):
        with mock.patch("builtins.open", side_effect=AssertionError("opened a file")), mock.patch("os.open", side_effect=AssertionError("opened a file")):
            sink = desktop.Sink()
            sink.write("a\nb\n")
            sink.flush()
            self.assertEqual((sink.text(), sink.isatty(), hasattr(sink, "fileno")), ("a\nb", False, False))

    def test_the_end_of_a_long_text_goes_into_the_box_with_the_console_words_replaced(self):
        text = desktop.box_text("\n\n" + "a" * 5000 + " close the other black GazeWake window\n")
        self.assertEqual((len(text), text.startswith("..."), text.endswith("close the other GazeWake window")), (desktop.BOX_CHARS + 3, True, True))
        self.assertEqual(desktop.box_text("\n  short  \n"), "short")


# =====================================================================================================================
# console wording -> app wording
# =====================================================================================================================
def _constants(path: Path) -> list[str]:
    return [n.value for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


class Wording(Home):
    def test_every_console_phrase_that_is_mapped_still_exists_in_cli_or_doctor(self):
        """If cli.py or doctor.py changes one of these sentences, the app would show the console wording again: this test says so."""
        seen = _constants(ROOT / "gazewake" / "cli.py") + _constants(ROOT / "gazewake" / "doctor.py")
        for old, new in desktop.PHRASES:
            self.assertTrue(any(old in c for c in seen), f"{old!r} is not in cli.py or doctor.py any more: change gazewake/desktop.py PHRASES")
            self.assertNotIn(old, new)

    def test_the_mapped_wording_has_no_console_words_left(self):
        text = desktop.friendly(cli.already_running_text({"port": 8750, "started": "10:15"}))
        self.assertIn("the browser tab it opened; if GazeWake is still starting, wait a moment and look for its window in the taskbar.", text)
        self.assertNotIn("the GazeWake window is in the taskbar", text)          # no window may be there yet: the text must not promise one
        self.assertIn("close the other GazeWake window and start GazeWake again", text)
        self.assertNotIn("black", text)
        self.assertEqual(desktop.friendly(text), text)

    def test_the_text_of_the_real_folder_window_failure_is_mapped(self):
        with mock.patch.dict(sys.modules, {"tkinter": None}):         # `import tkinter` raises ImportError
            with self.assertRaises(cli.CliError) as caught:
                cli.ask_for_folder()
        text = desktop.friendly(str(caught.exception))
        self.assertEqual(text, "The folder window could not be opened on this PC. Drag the folder with your recordings onto the GazeWake icon.")

    def test_the_text_of_the_other_console_sentences_is_mapped(self):
        for raw, wanted in (("To choose another one, start GazeWake with --choose-folder.", 'To choose another one, start "GazeWake - choose data folder" from the Start menu.'),
                            ("You can drag a folder or a zip file onto Start_GazeWake.bat.", "You can drag a folder or a zip file onto the GazeWake icon."),
                            ("Close the other programs that use these ports, or start with --port <number>.", "Close the other programs that use these ports.")):
            self.assertEqual(desktop.friendly(raw), wanted)


# =====================================================================================================================
# main(): cli.main with the app's hooks, the box, the second start
# =====================================================================================================================
class Boxes:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def __call__(self, text, *, kind="error"):
        self.calls.append((kind, text))
        return True


class Main(Home):
    def run_main(self, argv, *, picker=None, browser=None, run=None, raise_existing=None, streams="none", setup=None):
        box = Boxes()
        setups = []
        hooks = dict(picker=picker or (lambda: None), browser=browser or (lambda url: True), run=run or (lambda srv: None), box=box,
                     raise_existing=raise_existing or (lambda: False), setup=setup or (lambda: setups.append("setup")))
        if streams == "none":
            with NoStreams():
                code = desktop.main(argv, **hooks)
                self.assertEqual((sys.stdout, sys.stderr), (None, None))
        else:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = desktop.main(argv, **hooks)
            box.streams = (out.getvalue(), err.getvalue())
        box.setups = setups
        return code, box

    def test_a_normal_run_ends_with_code_0_and_no_box_and_the_setup_ran_first(self):
        order = []
        code, box = self.run_main(["--data-root", str(self.data), "--no-browser"], setup=lambda: order.append("setup"),
                                  run=lambda srv: order.append("run"))
        self.assertEqual((code, box.calls, order), (0, [], ["setup", "run"]))

    def test_the_streams_are_put_back_even_when_the_start_fails_badly(self):
        with NoStreams():
            with self.assertRaises(KeyboardInterrupt):
                desktop.main([], setup=lambda: None, cli_main=mock.Mock(side_effect=KeyboardInterrupt), box=Boxes())
            self.assertEqual((sys.stdout, sys.stderr), (None, None))

    def test_no_folder_chosen_is_one_error_box_in_app_words(self):
        code, box = self.run_main([], picker=lambda: None)
        self.assertEqual((code, len(box.calls), box.calls[0][0]), (1, 1, "error"))
        self.assertIn("No folder was chosen, so there is nothing to show.", box.calls[0][1])
        self.assertNotIn("Please choose the folder", box.calls[0][1])           # what cli said on stdout is not part of the error

    def test_a_folder_without_recordings_names_the_start_menu_item_not_the_option(self):
        empty = self.d / "empty"
        empty.mkdir()
        code, box = self.run_main(["--data-root", str(empty)])
        text = box.calls[0][1]
        self.assertEqual(code, 1)
        self.assertIn("No eye-tracker recordings were found in this folder", text)
        self.assertIn('start "GazeWake - choose data folder" from the Start menu', text)
        self.assertNotIn("--choose-folder", text)

    def test_a_network_folder_is_refused_in_a_box_without_asking_the_network(self):
        code, box = self.run_main(["--data-root", "\\\\server\\share\\walks"])
        self.assertEqual((code, len(box.calls)), (1, 1))
        self.assertIn("is on a network", box.calls[0][1])

    def test_a_wrong_option_is_a_box_with_the_message_of_argparse_and_its_code(self):
        code, box = self.run_main(["--port", "x"])
        self.assertEqual((code, len(box.calls), box.calls[0][0]), (2, 1, "error"))
        self.assertIn("the port must be a number", box.calls[0][1])

    def test_help_is_shown_in_an_information_box_not_as_an_error(self):
        code, box = self.run_main(["--help"])
        self.assertEqual((code, len(box.calls), box.calls[0][0]), (0, 1, "info"))
        self.assertIn("--data-root", box.calls[0][1])

    def test_an_exception_that_escapes_is_a_box_without_the_secret_and_the_code_is_1(self):
        seen = {}

        def run(srv):
            seen["token"] = srv.token
            raise RuntimeError(f"fell over at {srv.url}")
        code, box = self.run_main(["--data-root", str(self.data), "--no-browser"], run=run)
        self.assertEqual((code, len(box.calls), box.calls[0][0]), (1, 1, "error"))
        text = box.calls[0][1]
        self.assertIn("GazeWake stopped because of an unexpected problem", text)
        self.assertIn("RuntimeError: fell over at http://127.0.0.1:", text)
        self.assertIn("/t/<hidden>/", text)
        self.assertNotIn(seen["token"], text)

    def test_the_secret_is_hidden_in_text_that_cli_printed_to_stdout(self):
        cli_main = mock.Mock(side_effect=lambda *a, **k: (print(f"GazeWake is running at http://127.0.0.1:8750/t/{TOKEN}/\nthen it broke"), 1)[1])
        box = Boxes()
        with NoStreams():
            code = desktop.main([], setup=lambda: None, cli_main=cli_main, box=box)
        self.assertEqual(code, 1)
        self.assertEqual(box.calls, [("error", "GazeWake is running at http://127.0.0.1:8750/t/<hidden>/\nthen it broke")])

    def test_the_error_text_is_taken_from_stderr_when_stdout_has_more(self):
        def noisy(*a, **k):
            print("an ordinary line on stdout")
            print("the error itself", file=sys.stderr)
            return 1
        box = Boxes()
        with NoStreams():
            desktop.main([], setup=lambda: None, cli_main=noisy, box=box)
        self.assertEqual(box.calls, [("error", "the error itself")])

    def test_a_failure_without_any_text_still_says_something(self):
        box = Boxes()
        with NoStreams():
            self.assertEqual(desktop.main([], setup=lambda: None, cli_main=lambda *a, **k: 7, box=box), 7)
        self.assertEqual(box.calls, [("error", "GazeWake stopped (code 7) and gave no reason.")])

    def test_with_a_console_nothing_is_replaced_and_no_box_appears(self):
        code, box = self.run_main(["--port", "x"], streams="console")
        self.assertEqual((code, box.calls), (2, []))
        self.assertIn("the port must be a number", box.streams[1])

    def test_only_a_missing_stream_is_replaced(self):
        out, saved = io.StringIO(), (sys.stdout, sys.stderr)
        box = Boxes()
        try:
            sys.stdout, sys.stderr = out, None
            desktop.main(["--port", "x"], setup=lambda: None, box=box)
            self.assertIs(sys.stdout, out)
        finally:
            sys.stdout, sys.stderr = saved
        self.assertEqual(out.getvalue(), "")                                    # argparse wrote to the sink that took the place of stderr
        self.assertIn("the port must be a number", box.calls[0][1])

    # ---- a second start
    def hold_the_notes_folder(self):
        lock = annotations.InstanceLock(annotations.prepare_folder(annotations.default_folder()))
        self.assertTrue(lock.acquire())
        lock.publish(8750)
        self.addCleanup(lock.release)

    def test_a_second_start_raises_the_open_window_and_shows_no_box(self):
        self.hold_the_notes_folder()
        raised = []
        code, box = self.run_main(["--data-root", str(self.data)], raise_existing=lambda: raised.append(1) or True)
        self.assertEqual((code, box.calls, raised), (0, [], [1]))

    def test_a_second_start_without_a_window_says_it_in_app_words(self):
        self.hold_the_notes_folder()
        code, box = self.run_main(["--data-root", str(self.data)], raise_existing=lambda: False)
        self.assertEqual((code, len(box.calls), box.calls[0][0]), (1, 1, "error"))
        text = box.calls[0][1]
        self.assertIn("GazeWake is already running on this PC", text)
        self.assertIn("port 8750", text)
        self.assertIn("if GazeWake is still starting, wait a moment and look for its window in the taskbar", text)
        self.assertNotIn("the GazeWake window is in the taskbar", text)
        self.assertNotIn("black", text)

    def test_a_second_start_that_carries_a_folder_or_a_choice_says_it_was_not_used(self):
        """The window is raised, and one information box says that the folder (or the wish to choose one) did not count: otherwise the person believes it did."""
        self.hold_the_notes_folder()
        zip_file = str(self.data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip")
        gave, choose = "the folder or recording you gave was not used", "it could not ask you for another data folder"
        for argv, wanted in (([str(self.data)], gave), ([zip_file], gave), (["--choose-folder"], choose), (["--no-browser", "--choose-folder"], choose)):
            raised = []
            code, box = self.run_main(argv, raise_existing=lambda: raised.append(1) or True)
            self.assertEqual((code, raised, len(box.calls), box.calls[0][0]), (0, [1], 1, "info"), argv)
            text = box.calls[0][1]
            self.assertIn("GazeWake is already running", text)
            self.assertIn(wanted, text)
            self.assertIn("Stop GazeWake", text)
            self.assertNotIn("--choose-folder", text)

    def test_a_second_start_with_only_options_stays_silent(self):
        self.hold_the_notes_folder()
        for argv in ([], ["--no-browser"], ["--data-root", str(self.data)], ["--port", "8760", "--no-browser"]):
            code, box = self.run_main(argv, raise_existing=lambda: True)
            self.assertEqual((code, box.calls), (0, []), argv)

    def test_the_old_error_box_stays_when_no_window_was_found_even_with_a_folder(self):
        self.hold_the_notes_folder()
        code, box = self.run_main([str(self.data)], raise_existing=lambda: False)
        self.assertEqual((code, len(box.calls), box.calls[0][0]), (1, 1, "error"))
        self.assertIn("GazeWake is already running on this PC", box.calls[0][1])

    def test_what_a_second_start_carried_is_read_with_the_parser_of_cli(self):
        gave, choose = "the folder or recording you gave was not used", "it could not ask you for another data folder"
        for argv, wanted in (([], None), (["--no-browser"], None), (["--data-root", "x", "--zip", "y"], None), (["--port", "x"], None), (["--help"], None),
                             (["folder"], gave), (["--no-browser", "folder"], gave), (["a", "--tz", "UTC", "b"], gave), (["--choose-folder"], choose)):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                text = desktop.second_start_note(argv)
            self.assertEqual(text is None, wanted is None, argv)
            if wanted:
                self.assertIn(wanted, text)

    def test_the_window_is_only_looked_for_after_that_particular_failure(self):
        looked = []
        code, box = self.run_main(["--port", "x"], raise_existing=lambda: looked.append(1) or True)
        self.assertEqual((code, looked, len(box.calls)), (2, [], 1))


# =====================================================================================================================
# Windows calls, with stand-ins for the libraries
# =====================================================================================================================
class Fn:
    """A stand-in for one function of a Windows library: remembers its calls, can be told what to return or to fail."""

    def __init__(self, result=0, fail=False):
        self.result, self.fail, self.calls = result, fail, []

    def __call__(self, *args):
        self.calls.append(args)
        if self.fail:
            raise OSError("no such function")
        return self.result


class Setup(unittest.TestCase):
    def test_the_scale_awareness_the_app_id_and_the_mutex_are_set_with_the_agreed_values(self):
        shcore, shell32, kernel32 = SimpleNamespace(SetProcessDpiAwareness=Fn()), SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=Fn()), SimpleNamespace(CreateMutexW=Fn(1234))
        before = len(desktop._mutexes)
        self.assertEqual((desktop.set_dpi_awareness(shcore), desktop.set_app_id(shell32), desktop.hold_mutex(kernel32)), (True, True, True))
        self.assertEqual(shcore.SetProcessDpiAwareness.calls, [(1,)])
        self.assertEqual(shell32.SetCurrentProcessExplicitAppUserModelID.calls, [("GazeWake.Viewer",)])
        self.assertEqual(kernel32.CreateMutexW.calls, [(None, 0, "GazeWakeApp")])
        self.assertEqual(desktop._mutexes[before:], [1234])                      # kept for the life of the process
        del desktop._mutexes[before:]

    def test_a_setting_that_fails_is_not_a_reason_to_stop(self):
        self.assertEqual((desktop.set_dpi_awareness(SimpleNamespace(SetProcessDpiAwareness=Fn(fail=True))),
                          desktop.set_app_id(SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=Fn(fail=True))),
                          desktop.hold_mutex(SimpleNamespace(CreateMutexW=Fn(fail=True))),
                          desktop.hold_mutex(SimpleNamespace(CreateMutexW=Fn(0)))), (False, False, False, False))
        with mock.patch.object(desktop, "_dll", return_value=None):              # no Windows library at all (another system)
            self.assertEqual((desktop.set_dpi_awareness(), desktop.set_app_id(), desktop.hold_mutex(), desktop.find_window(), desktop.raise_window(), desktop.message_box("x")),
                             (False, False, False, 0, False, False))

    def test_setup_process_does_the_three_in_order(self):
        calls = []
        with mock.patch.object(desktop, "set_dpi_awareness", lambda: calls.append("dpi")), mock.patch.object(desktop, "set_app_id", lambda: calls.append("id")), \
                mock.patch.object(desktop, "hold_mutex", lambda: calls.append("mutex")):
            desktop.setup_process()
        self.assertEqual(calls, ["dpi", "id", "mutex"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_mutex_really_exists_under_its_name(self):
        """A mutex with a name of this test's own (the real name belongs to the running app and to the installer)."""
        import ctypes
        name = f"GazeWakeTest{os.getpid()}"
        before = len(desktop._mutexes)
        self.assertTrue(desktop.hold_mutex(name=name))
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenMutexW.restype = ctypes.c_void_p
        kernel32.OpenMutexW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenMutexW(0x00100000, 0, name)                        # SYNCHRONIZE: what an installer asks for
        self.assertTrue(handle)
        kernel32.CloseHandle(handle)
        self.assertEqual(len(desktop._mutexes), before + 1)
        self.assertEqual(kernel32.OpenMutexW(0x00100000, 0, name + "x"), None)   # another name is not there


class Windows(unittest.TestCase):
    def user32(self, found=1234, iconic=False):
        return SimpleNamespace(FindWindowW=Fn(found), IsIconic=Fn(int(iconic)), ShowWindow=Fn(1), SetForegroundWindow=Fn(1), MessageBoxW=Fn(1))

    def test_a_window_is_looked_for_by_class_and_title(self):
        lib = self.user32()
        self.assertEqual(desktop.find_window(user32=lib), 1234)
        self.assertEqual(lib.FindWindowW.calls, [("TkTopLevel", "GazeWake")])
        self.assertEqual(desktop.find_window(user32=self.user32(found=None)), 0)

    def test_a_minimised_window_is_restored_and_then_raised(self):
        lib = self.user32(iconic=True)
        self.assertTrue(desktop.raise_window(user32=lib))
        self.assertEqual((lib.ShowWindow.calls, lib.SetForegroundWindow.calls), ([(1234, 9)], [(1234,)]))

    def test_a_window_that_is_not_minimised_is_only_raised(self):
        lib = self.user32(iconic=False)
        self.assertTrue(desktop.raise_window(user32=lib))
        self.assertEqual((lib.ShowWindow.calls, lib.SetForegroundWindow.calls), ([], [(1234,)]))

    def test_no_window_means_false_and_nothing_is_touched(self):
        lib = self.user32(found=0)
        self.assertFalse(desktop.raise_window(user32=lib))
        self.assertEqual((lib.ShowWindow.calls, lib.SetForegroundWindow.calls), ([], []))

    def test_a_window_that_cannot_be_raised_is_still_found(self):
        lib = self.user32()
        lib.SetForegroundWindow = Fn(fail=True)
        self.assertTrue(desktop.raise_window(user32=lib))

    def test_the_message_box_is_titled_and_on_top_and_tells_what_was_pressed(self):
        for kind, icon, pressed, wanted in (("error", 0x10, 1, True), ("info", 0x40, 1, True), ("yesno", 0x24, 6, True), ("yesno", 0x24, 7, False)):
            lib = self.user32()
            lib.MessageBoxW = Fn(pressed)
            self.assertEqual(desktop.message_box("hello", kind=kind, user32=lib), wanted)
            (owner, text, title, flags), = lib.MessageBoxW.calls
            self.assertEqual((owner, text, title), (None, "hello", "GazeWake"))
            self.assertEqual(flags, icon | 0x40000 | 0x10000)

    def test_the_icon_is_one_folder_above_python_and_a_missing_one_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / ACCENT_FOLDER
            (app / "python").mkdir(parents=True)
            exe = str(app / "python" / "pythonw.exe")
            self.assertIsNone(desktop.icon_path(exe))
            (app / "GazeWake.ico").write_bytes(b"not really an icon")
            self.assertEqual(desktop.icon_path(exe), (app / "GazeWake.ico").resolve())
            self.assertIsNone(desktop.icon_path(str(Path(tmp) / "nowhere" / "x" / "python.exe")))


# =====================================================================================================================
# the browser
# =====================================================================================================================
EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"
CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
URL = f"http://127.0.0.1:8750/t/{TOKEN}/?rid=r1"


def expand(template: str) -> str:
    return (template.replace("%ProgramFiles(x86)%", "C:\\Program Files (x86)").replace("%ProgramFiles%", "C:\\Program Files")
            .replace("%LOCALAPPDATA%", "C:\\LocalApp"))


class Finder(unittest.TestCase):
    def find(self, existing, registry=None):
        return desktop.find_app_browser(registry=lambda name: (registry or {}).get(name), isfile=lambda p: p in existing, expand=expand)

    def test_edge_from_the_registry_comes_first_whatever_the_folder_is_called(self):
        odd = "D:\\Programme\\" + ACCENT_FOLDER + "\\msedge.exe"
        self.assertEqual(self.find({odd, EDGE, CHROME}, {"msedge.exe": odd, "chrome.exe": CHROME}), odd)

    def test_edge_in_its_usual_folder_comes_before_chrome(self):
        self.assertEqual(self.find({EDGE, CHROME}), EDGE)
        self.assertEqual(self.find({"C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe", CHROME}), "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe")

    def test_chrome_is_taken_when_there_is_no_edge(self):
        self.assertEqual(self.find({CHROME}), CHROME)
        self.assertEqual(self.find({"C:\\LocalApp\\Google\\Chrome\\Application\\chrome.exe"}), "C:\\LocalApp\\Google\\Chrome\\Application\\chrome.exe")
        self.assertEqual(self.find({CHROME}, {"chrome.exe": CHROME}), CHROME)

    def test_a_registry_value_that_is_not_the_browser_is_ignored(self):
        evil = "C:\\Tools\\other.exe"
        self.assertIsNone(self.find({evil}, {"msedge.exe": evil}))
        self.assertIsNone(self.find({"%USERPROFILE%\\msedge.exe"}, {"msedge.exe": "%USERPROFILE%\\msedge.exe"}))
        self.assertIsNone(self.find(set()))

    def test_the_real_registry_reader_gives_a_string_or_none(self):
        for name in ("msedge.exe", "chrome.exe", "no-such-program.exe"):
            self.assertIn(type(desktop._registry_app_path(name)), (str, type(None)))
        self.assertIsNone(desktop._registry_app_path("no-such-program.exe"))


class OpenViewer(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("GAZEWAKE_BROWSER", None)
        desktop._remembered["url"] = None
        self.addCleanup(desktop._remembered.update, {"url": None})
        self.started, self.opened = [], []

    def popen(self, argv, **kwargs):
        self.started.append((argv, kwargs))

    def open(self, exe=EDGE, url=URL, **kw):
        return desktop.open_viewer(url, finder=lambda: exe, popen=self.popen, fallback=lambda u: self.opened.append(u) or True, **kw)

    def test_the_viewer_opens_in_an_app_window_started_from_an_argument_list(self):
        self.assertTrue(self.open())
        (argv, kwargs), = self.started
        self.assertEqual(argv, [EDGE, "--app=" + URL, "--window-size=1400,900"])
        self.assertIsInstance(argv, list)
        self.assertFalse(kwargs.get("shell"))
        self.assertEqual((kwargs["stdin"], kwargs["stdout"], kwargs["stderr"]), (subprocess.DEVNULL,) * 3)
        self.assertEqual(self.opened, [])

    def test_a_path_with_spaces_and_an_accented_letter_stays_one_argument(self):
        odd = "D:\\Programme (x86)\\" + ACCENT_FOLDER + "\\msedge.exe"
        self.open(exe=odd)
        self.assertEqual(self.started[0][0][0], odd)
        self.assertEqual(len(self.started[0][0]), 3)

    def test_the_address_is_remembered_for_the_open_button(self):
        self.open()
        self.assertEqual(desktop._remembered["url"], URL)

    def test_a_browser_that_cannot_be_started_falls_back_to_the_default_browser(self):
        def failing(argv, **kwargs):
            raise OSError("blocked")
        self.assertTrue(desktop.open_viewer(URL, finder=lambda: EDGE, popen=failing, fallback=lambda u: self.opened.append(u) or True))
        self.assertEqual(self.opened, [URL])

    def test_no_edge_and_no_chrome_means_the_default_browser(self):
        self.assertTrue(self.open(exe=None))
        self.assertEqual((self.started, self.opened), ([], [URL]))

    def test_the_answer_of_the_default_browser_is_passed_on(self):
        self.assertFalse(desktop.open_viewer(URL, finder=lambda: None, fallback=lambda u: False))

    def test_the_variable_switches_the_app_window_off(self):
        def never():
            raise AssertionError("the browser must not even be looked for")
        for value in ("default", " DEFAULT ", "Default"):
            self.started.clear()
            self.opened.clear()
            self.assertTrue(desktop.open_viewer(URL, environ={"GAZEWAKE_BROWSER": value}, finder=never, popen=self.popen, fallback=lambda u: self.opened.append(u) or True))
            self.assertEqual((self.started, self.opened), ([], [URL]), value)

    def test_other_values_of_the_variable_do_not_switch_it_off(self):
        """tools/run_tests.py --browser sets GAZEWAKE_BROWSER=1 for every test file: that must not change what the app does."""
        for value in ("1", "", "edge", "defaults"):
            self.started.clear()
            self.assertTrue(self.open(environ={"GAZEWAKE_BROWSER": value}))
            self.assertEqual(len(self.started), 1, value)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_real_process_gets_the_arguments_whole_from_a_folder_with_a_space_and_an_accent(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ACCENT_FOLDER
            folder.mkdir()
            (folder / "msedge.cmd").write_text('@echo off\r\n>"%~dp0args.txt" echo [%*]\r\n', encoding="ascii")
            started = []

            def popen(argv, **kwargs):
                started.append(subprocess.Popen(argv, **kwargs))             # the real Popen; kept so that the test can wait for the process
            with mock.patch.object(desktop, "find_app_browser", return_value=str(folder / "msedge.cmd")):
                self.assertTrue(desktop.open_viewer("http://127.0.0.1:1/t/abcdef/", popen=popen, fallback=lambda u: False))
            self.assertEqual(started[0].wait(30), 0)
            out = folder / "args.txt"
            self.assertEqual(out.read_text(encoding="ascii", errors="replace").strip(), "[--app=http://127.0.0.1:1/t/abcdef/ --window-size=1400,900]")


# =====================================================================================================================
# stopping
# =====================================================================================================================
class FakeServer:
    url = f"http://127.0.0.1:8750/t/{TOKEN}/"

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def shutdown(self):
        self.calls.append("shutdown")
        if self.fail:
            raise RuntimeError("no loop")


NO_LIVE = {"gazewake.api_live": None}                       # not loaded (whatever an earlier test imported): the stand-in tests below must not depend on it


def live(*recording) -> SimpleNamespace:
    """A stand-in for gazewake.api_live: one service per argument, recording (True) or not (False). Its `busy` is true for a running source too: it must not be used."""
    return SimpleNamespace(_SERVICES={i: SimpleNamespace(rec=object() if r else None, busy=lambda: True) for i, r in enumerate(recording)})


class Stopping(unittest.TestCase):
    def test_nothing_is_busy_when_no_optional_feature_is_loaded(self):
        with mock.patch.dict(sys.modules):
            for name in ("gazewake.face_engine", "gazewake.api_voice", "gazewake.api_live"):
                sys.modules.pop(name, None)
            self.assertIsNone(desktop.busy_text())

    def test_a_running_face_program_and_a_running_voice_analysis_are_named(self):
        face = SimpleNamespace(active=lambda: object())
        voice = SimpleNamespace(current=lambda: SimpleNamespace(jobs=SimpleNamespace(current=lambda: object())))
        idle_voice = SimpleNamespace(current=lambda: SimpleNamespace(jobs=SimpleNamespace(current=lambda: None)))
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": face, "gazewake.api_voice": idle_voice, **NO_LIVE}):
            self.assertRegex(desktop.busy_text(), r"busy with a face analysis\. If you stop GazeWake now, that work is cancelled\.")
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": SimpleNamespace(active=lambda: None), "gazewake.api_voice": voice, **NO_LIVE}):
            self.assertRegex(desktop.busy_text(), r"busy with a voice analysis\.")
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": face, "gazewake.api_voice": voice, **NO_LIVE}):
            self.assertRegex(desktop.busy_text(), r"busy with a face analysis and a voice analysis\.")
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": SimpleNamespace(active=lambda: None), "gazewake.api_voice": idle_voice, **NO_LIVE}):
            self.assertIsNone(desktop.busy_text())

    def test_a_running_live_recording_is_named_and_a_source_without_a_recording_is_not(self):
        face = SimpleNamespace(active=lambda: object())
        voice = SimpleNamespace(current=lambda: SimpleNamespace(jobs=SimpleNamespace(current=lambda: object())))
        idle_voice = SimpleNamespace(current=lambda: SimpleNamespace(jobs=SimpleNamespace(current=lambda: None)))
        idle = {"gazewake.face_engine": SimpleNamespace(active=lambda: None), "gazewake.api_voice": idle_voice}
        with mock.patch.dict(sys.modules, {**idle, "gazewake.api_live": live(True)}):
            self.assertRegex(desktop.busy_text(), r"busy with a live recording\. If you stop GazeWake now, that work is cancelled\.")
        with mock.patch.dict(sys.modules, {**idle, "gazewake.api_live": live(False, True)}):
            self.assertIn("a live recording", desktop.busy_text())
        with mock.patch.dict(sys.modules, {**idle, "gazewake.api_live": live(False, False)}):         # a source may run without a recording: nothing is lost
            self.assertIsNone(desktop.busy_text())
        with mock.patch.dict(sys.modules, {**idle, "gazewake.api_live": live()}):
            self.assertIsNone(desktop.busy_text())
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": face, "gazewake.api_voice": idle_voice, "gazewake.api_live": live(True)}):
            self.assertRegex(desktop.busy_text(), r"busy with a face analysis and a live recording\.")
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": face, "gazewake.api_voice": voice, "gazewake.api_live": live(True)}):
            self.assertRegex(desktop.busy_text(), r"busy with a face analysis, a voice analysis and a live recording\.")

    def test_asking_about_a_live_recording_never_makes_a_service(self):
        made = []
        module = SimpleNamespace(_SERVICES={}, current=lambda: made.append(1))
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": None, "gazewake.api_voice": None, "gazewake.api_live": module}):
            self.assertIsNone(desktop.busy_text())
        self.assertEqual(made, [])

    def test_a_question_that_fails_never_blocks_stop(self):
        def boom():
            raise RuntimeError("broken")
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": SimpleNamespace(active=boom), "gazewake.api_voice": SimpleNamespace(current=boom),
                                           "gazewake.api_live": SimpleNamespace(_SERVICES=None)}):
            self.assertIsNone(desktop.busy_text())
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": None, "gazewake.api_voice": None, "gazewake.api_live": SimpleNamespace(_SERVICES={1: SimpleNamespace()})}):
            self.assertIsNone(desktop.busy_text())                     # a service without the attribute: a rename, not a reason to block Stop

    def test_the_questions_still_exist_in_the_real_modules(self):
        """busy_text asks face_engine.active(), api_voice.current().jobs.current() and the `rec` of every service in api_live._SERVICES: a rename in those files must
        show up here, not as a silent 'not busy'."""
        from gazewake import api_live, api_voice, face_engine
        self.addCleanup(api_voice.close_all)
        self.addCleanup(api_live.close_all)
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"GAZEWAKE_HOME": home}), \
                mock.patch.dict(sys.modules, {"gazewake.face_engine": face_engine, "gazewake.api_voice": api_voice, "gazewake.api_live": api_live}):
            self.assertIsNone(desktop.busy_text())
            with mock.patch.object(face_engine, "active", return_value=object()):
                self.assertIn("a face analysis", desktop.busy_text())
            service = api_voice.current()
            with mock.patch.object(service.jobs, "current", return_value=object()):
                self.assertIn("a voice analysis", desktop.busy_text())
            self.assertEqual(api_live._SERVICES, {})                  # asking made no live service
            live_service = api_live.current()
            self.assertIsNone(desktop.busy_text())
            with mock.patch.object(live_service, "rec", object()):
                self.assertIn("a live recording", desktop.busy_text())
            self.assertIsNone(desktop.busy_text())
            api_live.close_all()                                      # (before the home folder is removed)

    def test_stop_ends_the_server_first_and_then_waits_for_the_face_program(self):
        order = []
        srv = FakeServer()
        srv.shutdown = lambda: order.append("server")
        face = SimpleNamespace(shutdown=lambda wait: order.append(("face", wait)) or True)
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": face}):
            desktop.stop_server(srv)
        self.assertEqual(order, ["server", ("face", 20.0)])

    def test_a_server_that_cannot_be_stopped_does_not_keep_the_face_program_running(self):
        calls = []
        face = SimpleNamespace(shutdown=lambda wait: calls.append(wait) or True)
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": face}):
            desktop.stop_server(FakeServer(fail=True))
        self.assertEqual(calls, [20.0])

    def test_a_stop_without_the_face_module_and_with_a_face_module_that_fails(self):
        with mock.patch.dict(sys.modules):
            sys.modules.pop("gazewake.face_engine", None)
            desktop.stop_server(FakeServer())

        def boom(wait):
            raise RuntimeError("x")
        with mock.patch.dict(sys.modules, {"gazewake.face_engine": SimpleNamespace(shutdown=boom)}):
            desktop.stop_server(FakeServer())


class Fallback(unittest.TestCase):
    def test_the_yes_no_box_opens_the_viewer_again_until_it_is_answered_with_no(self):
        answers = iter([True, True, False])
        shown, opened, stopped = [], [], []

        def box(text, *, kind):
            shown.append((text, kind))
            return next(answers)

        class Srv(FakeServer):
            def start_in_thread(self):
                self.calls.append("start")
        srv = Srv()
        desktop._remembered["url"] = None
        desktop.run_with_message_box(srv, box=box, opener=opened.append, stopper=stopped.append)
        self.assertEqual(shown, [("GazeWake is running. Yes = open the viewer again, No = stop GazeWake.", "yesno")] * 3)
        self.assertEqual((srv.calls, opened, stopped), (["start"], [srv.url, srv.url], [srv]))

    def test_the_server_thread_is_started_before_the_loop_and_the_loop_ends_with_the_window(self):
        order = []

        class Win:
            def __init__(self, srv):
                order.append("window")

            def mainloop(self):
                order.append("loop")
        srv = FakeServer()
        srv.start_in_thread = lambda: order.append("server thread")
        desktop.run_with_window(srv, window_factory=Win)
        self.assertEqual(order, ["window", "server thread", "loop"])

    def test_the_thread_of_the_server_is_handed_to_the_window(self):
        seen, thread = [], object()

        class Win:
            def __init__(self, srv):
                pass

            def mainloop(self):
                seen.append(self.server_thread)
        srv = FakeServer()
        srv.start_in_thread = lambda: thread
        desktop.run_with_window(srv, window_factory=Win)
        self.assertEqual(seen, [thread])

    def test_a_server_thread_that_cannot_start_closes_the_window_and_raises(self):
        closed = []

        class Win:
            def __init__(self, srv):
                pass

            def _destroy(self):
                closed.append(1)

            def mainloop(self):
                raise AssertionError("must not run")
        srv = FakeServer()
        srv.start_in_thread = mock.Mock(side_effect=RuntimeError("cannot start new thread"))
        with self.assertRaises(RuntimeError):
            desktop.run_with_window(srv, window_factory=Win)
        self.assertEqual(closed, [1])

    def test_without_a_usable_window_toolkit_the_box_takes_over(self):
        seen = []

        def broken(srv):
            raise ImportError("no tkinter")
        desktop.run_with_window(FakeServer(), window_factory=broken, fallback=seen.append)
        self.assertEqual(len(seen), 1)

    def test_a_window_that_cannot_be_made_for_another_reason_also_falls_back(self):
        seen = []
        desktop.run_with_window(FakeServer(), window_factory=mock.Mock(side_effect=RuntimeError("no screen")), fallback=seen.append)
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
