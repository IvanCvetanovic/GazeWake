"""Tests of the window of the Windows app (gazewake/desktop.py: ControlWindow, run_with_window) with a stand-in for the server and a real Tk. Every window is
hidden at once, every dialog and every opener is replaced, no browser is started; nothing here shows a box that waits for a click. The file skips itself where
Tk cannot open a window (no screen, no Tcl files).   Run:  python -I -B -X utf8 tests/test_app_window.py"""
import contextlib
import http.client
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_library import make_zip  # noqa: E402  (only this name: importing the test classes would run them twice)
from gazewake import annotations, desktop  # noqa: E402


def tk_works() -> bool:
    try:
        import tkinter
        tkinter.Tk().destroy()
        return True
    except Exception:                                          # noqa: BLE001 - ImportError, TclError: no Tk here
        return False


TK = tk_works()


class FakeServer:
    """What the window needs of the server: an address, start_in_thread() and shutdown(). `hold` makes shutdown() wait until the test lets it go."""
    url = "http://127.0.0.1:8750/t/SECRETtokenSECRET0123456789/"

    def __init__(self, hold: threading.Event | None = None, fail: bool = False):
        self.calls, self.hold, self.fail = [], hold, fail

    def start_in_thread(self):
        self.calls.append("start")

    def shutdown(self):
        self.calls.append("shutdown")
        if self.hold is not None:
            self.hold.wait(30)
        if self.fail:
            raise RuntimeError("no loop")


@unittest.skipUnless(TK, "Tk cannot open a window here")
class WindowCase(unittest.TestCase):
    def setUp(self):
        desktop._remembered["url"] = None
        self.addCleanup(desktop._remembered.update, {"url": None})
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.opened: list[tuple[str, str]] = []

    def make(self, srv=None, **kw):
        kw.setdefault("icon", False)
        kw.setdefault("open_app", lambda url: self.opened.append(("app", url)) or True)
        kw.setdefault("open_browser", lambda url: self.opened.append(("browser", url)) or True)
        kw.setdefault("busy", lambda: None)
        win = desktop.ControlWindow(srv or FakeServer(), **kw)
        win.root.withdraw()
        self.addCleanup(win._destroy)
        return win

    def pump(self, win, until, timeout=15.0) -> bool:
        """Run the window's events (as mainloop would) until `until()` is true. False after `timeout` seconds."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if until():
                return True
            try:
                win.root.update()
            except Exception:                                  # noqa: BLE001 - the window was destroyed (TclError)
                return until()
            time.sleep(0.01)
        return until()

    def disabled(self, win) -> list[bool]:
        return [b.instate(["disabled"]) for b in win.buttons]

    def close_button_of_the_frame(self, win):
        """What Windows does when the window is closed: the command that is registered for WM_DELETE_WINDOW."""
        win.root.tk.call(win.root.protocol("WM_DELETE_WINDOW"))


class Appearance(WindowCase):
    def test_the_window_says_what_it_is_and_what_the_buttons_do(self):
        win = self.make()
        self.assertEqual(win.root.title(), "GazeWake")
        self.assertEqual(win.status.get(), "GazeWake is running. Everything stays on this PC.")
        self.assertEqual([b.cget("text") for b in win.buttons], ["Open GazeWake", "Open in my browser instead", "Check this PC", "Stop GazeWake"])
        self.assertEqual(self.disabled(win), [False] * 4)

    def test_the_window_is_found_by_the_class_and_title_that_a_second_start_looks_for(self):
        import ctypes
        win = self.make()
        win.root.update()
        hwnd = int(win.root.wm_frame(), 16)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        cls, title = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        user32.GetWindowTextW(hwnd, title, 64)
        self.assertEqual((cls.value, title.value), (desktop.WINDOW_CLASS, desktop.WINDOW_TITLE))
        unique = f"GazeWakeTest{os.getpid()}"                  # (another GazeWake that is open now must not be the one that is found)
        win.root.title(unique)
        win.root.update()
        self.assertEqual(desktop.find_window(unique), hwnd)
        self.assertTrue(desktop.raise_window(unique))

    def test_a_missing_or_damaged_icon_does_not_stop_the_window(self):
        bad = self.d / "GazeWake.ico"
        bad.write_bytes(b"this is not an icon")
        for icon in (self.d / "nowhere.ico", bad, str(bad)):
            self.make(icon=icon)

    def test_a_window_that_fails_to_build_gives_its_root_back_and_raises(self):
        import tkinter
        made = []
        real = tkinter.Tk

        def tk_that_is_counted(*a, **k):
            made.append(real(*a, **k))
            return made[-1]
        with mock.patch.object(tkinter, "Tk", tk_that_is_counted), mock.patch.object(desktop.ControlWindow, "_build", side_effect=RuntimeError("no widgets")):
            with self.assertRaises(RuntimeError):
                desktop.ControlWindow(FakeServer(), icon=False)
        with self.assertRaises(tkinter.TclError):
            made[0].winfo_exists()                             # the root was destroyed: "application has been destroyed"


class OpenButtons(WindowCase):
    def test_both_open_buttons_give_their_opener_the_address(self):
        win = self.make()
        win.open_button.invoke()
        win.browser_button.invoke()
        self.assertEqual(self.opened, [("app", FakeServer.url), ("browser", FakeServer.url)])

    def test_the_address_that_the_browser_hook_got_is_used_and_it_wins_over_the_plain_one(self):
        desktop._remembered["url"] = FakeServer.url + "?rid=r1"
        win = self.make()
        win.open_button.invoke()
        self.assertEqual(self.opened, [("app", FakeServer.url + "?rid=r1")])

    def test_an_explicit_address_wins(self):
        win = self.make(url="http://127.0.0.1:9/t/x/")
        desktop._remembered["url"] = "http://127.0.0.1:1/t/y/"
        win.open_button.invoke()
        self.assertEqual(self.opened, [("app", "http://127.0.0.1:9/t/x/")])

    def test_with_no_browser_at_start_the_button_still_has_an_address(self):
        """cli.main gives the browser hook the address only when the browser is to be opened (--no-browser leaves it out): the window falls back to the server's."""
        self.assertIsNone(desktop._remembered["url"])
        win = self.make()
        self.assertEqual(win.url(), FakeServer.url)

    def test_an_opener_that_fails_says_so_and_a_later_success_clears_it(self):
        results = iter([RuntimeError("blocked"), False, True])

        def opener(url):
            r = next(results)
            if isinstance(r, Exception):
                raise r
            return r
        win = self.make(open_app=opener)
        win.open_app()                                          # raises: the note says so and nothing escapes
        self.assertIn("could not open the viewer", win.note.get())
        win.note.set("")
        win.open_app()                                          # returns False
        self.assertIn("could not open the viewer", win.note.get())
        win.open_app()                                          # works
        self.assertEqual(win.note.get(), "")


class Stopping(WindowCase):
    def test_stop_shuts_the_server_down_once_shows_stopping_disables_the_buttons_and_closes(self):
        hold = threading.Event()
        self.addCleanup(hold.set)
        srv = FakeServer(hold=hold)
        win = self.make(srv, stopper=desktop.stop_server)
        win.stop_button.invoke()
        self.assertEqual(win.status.get(), "Stopping...")
        self.assertEqual(self.disabled(win), [True] * 4)
        self.assertTrue(self.pump(win, lambda: "shutdown" in srv.calls))
        for _ in range(3):                                      # more clicks and a close while it stops change nothing
            win.stop_button.invoke()
            self.close_button_of_the_frame(win)
        win.open_button.invoke()
        win.check_button.invoke()
        self.assertEqual((win.closed, self.opened), (False, []))
        hold.set()
        self.assertTrue(self.pump(win, lambda: win.closed))
        self.assertEqual(srv.calls, ["shutdown"])

    def test_closing_the_window_is_the_same_as_stop(self):
        srv = FakeServer()
        win = self.make(srv, stopper=desktop.stop_server)
        self.close_button_of_the_frame(win)
        self.assertEqual(win.status.get(), "Stopping...")
        self.assertTrue(self.pump(win, lambda: win.closed))
        self.assertEqual(srv.calls, ["shutdown"])

    def test_the_stopper_gets_the_server(self):
        got = []
        win = self.make(stopper=got.append)
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed))
        self.assertEqual(len(got), 1)
        self.assertIs(got[0], win.srv)

    def test_a_stopper_that_fails_still_ends_the_window(self):
        def stopper(srv):
            raise RuntimeError("cannot stop")
        win = self.make(stopper=stopper)
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed))

    def test_a_stopper_that_never_returns_does_not_keep_the_window_open_for_ever(self):
        hold = threading.Event()
        self.addCleanup(hold.set)
        win = self.make(stopper=lambda srv: hold.wait(30), stop_limit_s=0.3)
        started = time.monotonic()
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed, timeout=10))
        self.assertLess(time.monotonic() - started, 8)

    def test_a_destroyed_window_ignores_everything(self):
        got = []
        win = self.make(stopper=got.append)
        win._destroy()
        win._destroy()
        win.request_stop()
        win.mainloop()                                          # returns at once: there is nothing to run
        self.assertEqual((win.closed, win.stopping, got), (True, False, []))


class BusyConfirmation(WindowCase):
    def test_nothing_is_asked_when_nothing_is_busy(self):
        asked = []
        win = self.make(stopper=lambda srv: None, confirm=lambda text: asked.append(text) or False)
        win.stop_button.invoke()
        self.assertEqual(asked, [])
        self.assertTrue(self.pump(win, lambda: win.closed))

    def test_a_no_keeps_everything_as_it_was(self):
        asked, stopped = [], []
        win = self.make(busy=lambda: "GazeWake is still busy with a face analysis.", confirm=lambda text: asked.append(text) or False, stopper=stopped.append)
        win.stop_button.invoke()
        self.close_button_of_the_frame(win)
        self.pump(win, lambda: False, timeout=0.3)
        self.assertEqual(len(asked), 2)
        self.assertIn("GazeWake is still busy with a face analysis.", asked[0])
        self.assertIn("Stop GazeWake anyway?", asked[0])
        self.assertEqual((stopped, win.closed, win.stopping, win.status.get(), self.disabled(win)), ([], False, False, desktop.RUNNING_TEXT, [False] * 4))

    def test_a_yes_stops(self):
        stopped = []
        win = self.make(busy=lambda: "busy", confirm=lambda text: True, stopper=stopped.append)
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed))
        self.assertEqual(len(stopped), 1)

    def test_a_second_close_while_the_question_is_open_does_not_ask_again(self):
        asked, holder = [], []

        def confirm(text):
            asked.append(text)
            holder[0].request_stop()                            # the person closes the window again while the question is shown
            holder[0].request_stop()
            return False
        win = self.make(busy=lambda: "busy", confirm=confirm, stopper=lambda srv: None)
        holder.append(win)
        win.stop_button.invoke()
        self.assertEqual(len(asked), 1)

    def test_a_question_that_fails_does_not_keep_the_window_from_stopping(self):
        def broken():
            raise RuntimeError("x")
        win = self.make(busy=broken, stopper=lambda srv: None)
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed))
        win = self.make(busy=lambda: "busy", confirm=broken, stopper=lambda srv: None)
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed))


class CheckThisPc(WindowCase):
    def test_the_report_is_made_in_a_worker_and_shown_by_the_window_and_the_button_comes_back(self):
        release, reports, calls = threading.Event(), [], []
        self.addCleanup(release.set)

        def check():
            calls.append(threading.current_thread().name)
            release.wait(30)
            return "REPORT TEXT"
        win = self.make(check_pc=check, show_report=reports.append)
        win.check_button.invoke()
        win.check_button.invoke()                               # a second click while it runs does nothing (the button is disabled)
        win.check_this_pc()                                     # and neither does the method itself
        self.assertTrue(win.check_button.instate(["disabled"]))
        self.assertEqual(win.note.get(), "Checking this PC ...")
        self.assertTrue(self.pump(win, lambda: calls))
        self.assertNotEqual(calls[0], threading.main_thread().name)
        self.assertEqual(reports, [])
        release.set()
        self.assertTrue(self.pump(win, lambda: reports))
        self.assertEqual((reports, len(calls), win.check_button.instate(["disabled"]), win.note.get()), (["REPORT TEXT"], 1, False, ""))

    def test_a_check_that_fails_is_reported_in_words(self):
        def check():
            raise RuntimeError("secret detail")
        reports = []
        win = self.make(check_pc=check, show_report=reports.append)
        win.check_button.invoke()
        self.assertTrue(self.pump(win, lambda: reports))
        self.assertEqual(reports, ["The check could not be completed (RuntimeError)."])

    def test_a_report_that_arrives_while_stopping_is_not_shown(self):
        check, stop, reports = threading.Event(), threading.Event(), []
        self.addCleanup(check.set)
        self.addCleanup(stop.set)
        win = self.make(check_pc=lambda: check.wait(30) and "late", show_report=reports.append, stopper=lambda srv: stop.wait(30))
        win.check_button.invoke()
        win.stop_button.invoke()                                # stopping has begun and goes on (the stopper waits) ...
        check.set()                                             # ... when the report arrives
        self.pump(win, lambda: False, timeout=0.6)
        self.assertEqual((reports, win.closed), ([], False))
        stop.set()
        self.assertTrue(self.pump(win, lambda: win.closed))
        self.assertEqual(reports, [])

    def test_the_real_report_window_shows_the_text_and_copies_it(self):
        win = self.make()
        text = "[OK     ] Python  Python 3.13.17\nResult: everything GazeWake needs is in place."
        win._report_window(text)
        top = win.report_window
        top.withdraw()
        self.addCleanup(top.destroy)
        found = {}

        def walk(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == "Text":
                    found["text"] = child.get("1.0", "end-1c")
                    found["state"] = str(child.cget("state"))
                if child.winfo_class() == "TButton":
                    found[child.cget("text")] = child
                walk(child)
        walk(top)
        self.assertEqual((found["text"], found["state"]), (text, "disabled"))
        found["Copy"].invoke()
        self.assertEqual(win.root.clipboard_get(), text)
        found["Close"].invoke()
        self.assertEqual(top.winfo_exists(), 0)

    def test_a_report_window_that_cannot_be_made_does_not_end_the_loop_and_stop_still_closes(self):
        """The poll loop is what receives the 'stopped' event of Stop: if a failing report window killed it, the window would sit on Stopping for ever."""
        escaped, shown = [], []

        def broken(text):
            shown.append(text)
            raise RuntimeError("cannot make a window")
        win = self.make(check_pc=lambda: "REPORT", show_report=broken, stopper=lambda srv: None)
        win.root.report_callback_exception = lambda *exc: escaped.append(exc)          # what escapes the loop would end up here
        win.check_button.invoke()
        self.assertTrue(self.pump(win, lambda: shown, timeout=5))
        self.pump(win, lambda: False, timeout=0.4)                                   # a few more rounds of the loop
        self.assertEqual((escaped, win.closed, win._after_id is not None), ([], False, True))
        self.assertFalse(win.check_button.instate(["disabled"]))                     # the check can be asked for again
        self.assertIn("could not show", win.note.get())
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed, timeout=5))

    def test_a_failing_report_does_not_keep_a_stopped_event_in_the_same_round_from_being_handled(self):
        def broken(text):
            raise RuntimeError("cannot make a window")
        win = self.make(show_report=broken)
        win.root.report_callback_exception = lambda *exc: None
        win._events.put(("report", "x"))
        win._events.put(("report", "y"))
        win._events.put(("stopped", None))
        self.assertTrue(self.pump(win, lambda: win.closed, timeout=5))

    def test_the_default_check_is_the_doctor_with_one_explanatory_line_and_app_words(self):
        from gazewake import doctor
        with mock.patch.object(doctor, "run", side_effect=lambda out=print, root=None: [out("one line"), out("drag the folder onto Start_GazeWake.bat.")] and 0):
            text = desktop.run_doctor_text()
        self.assertEqual(text.split("\n")[:2], ["one line", "drag the folder onto the GazeWake icon."])
        self.assertTrue(text.endswith(desktop.CHECK_NOTE))
        self.assertIn("'Running now'", desktop.CHECK_NOTE)
        self.assertIn("8750", desktop.CHECK_NOTE)


class ServerThread(WindowCase):
    """run_with_window keeps the thread of the server; when it has ended without Stop, the window says so instead of showing 'running' for ever."""
    GONE = "GazeWake stopped working. Close this window and start it again."

    def ended_thread(self) -> threading.Thread:
        t = threading.Thread(target=lambda: None)
        t.start()
        t.join()
        return t

    def run_window(self, srv, win, until, timeout=5.0) -> None:
        """run_with_window with this window, its main loop being the pump (until `until()`)."""
        win.mainloop = lambda: self.pump(win, until, timeout)
        desktop.run_with_window(srv, window_factory=lambda s: win)

    def test_a_server_thread_that_has_ended_is_said_in_the_status_line_and_stop_still_works(self):
        srv = FakeServer()
        srv.start_in_thread = self.ended_thread
        win = self.make(srv, stopper=lambda s: None)
        self.run_window(srv, win, lambda: win.status.get() != desktop.RUNNING_TEXT)
        self.assertEqual(win.status.get(), self.GONE)
        self.assertEqual(self.disabled(win), [True, True, False, False])                 # nothing to open any more; the check and Stop remain
        win.stop_button.invoke()
        self.assertTrue(self.pump(win, lambda: win.closed, timeout=5))

    def test_a_server_thread_that_is_running_leaves_the_status_alone_until_it_ends(self):
        release = threading.Event()
        self.addCleanup(release.set)
        srv = FakeServer()
        thread = threading.Thread(target=lambda: release.wait(30), daemon=True)
        srv.start_in_thread = lambda: thread.start() or thread
        win = self.make(srv)
        self.run_window(srv, win, lambda: False, timeout=0.4)
        self.assertEqual((win.status.get(), self.disabled(win)), (desktop.RUNNING_TEXT, [False] * 4))
        release.set()
        thread.join(5)
        self.assertTrue(self.pump(win, lambda: win.status.get() != desktop.RUNNING_TEXT, timeout=5))
        self.assertEqual(win.status.get(), self.GONE)

    def test_a_stop_that_ends_the_server_thread_is_not_reported_as_a_failure(self):
        release, seen = threading.Event(), []
        self.addCleanup(release.set)
        srv = FakeServer()
        thread = threading.Thread(target=lambda: release.wait(30), daemon=True)
        srv.start_in_thread = lambda: thread.start() or thread

        def stopper(s):
            release.set()                                                              # what Stop does: the server leaves its loop
            thread.join(5)
            time.sleep(0.4)                                                            # ... and the window goes on polling, with the thread gone, while Stop is not done
        win = self.make(srv, stopper=stopper)
        win.status.trace_add("write", lambda *a: seen.append(win.status.get()))
        win.root.after(50, win.stop_button.invoke)
        self.run_window(srv, win, lambda: win.closed)
        self.assertTrue(win.closed)
        self.assertNotIn(self.GONE, seen)
        self.assertEqual(seen, [desktop.STOPPING_TEXT])

    def test_no_thread_and_a_thread_that_cannot_be_asked_change_nothing_and_never_end_the_loop(self):
        def boom():
            raise RuntimeError("no such thing")
        for thread in (None, SimpleNamespace(is_alive=boom), object()):
            srv = FakeServer()
            srv.start_in_thread = lambda t=thread: t
            win = self.make(srv, stopper=lambda s: None)
            win.root.report_callback_exception = lambda *exc: None
            self.run_window(srv, win, lambda: False, timeout=0.3)
            self.assertEqual((win.status.get(), win.closed, win._after_id is not None), (desktop.RUNNING_TEXT, False, True))
            win.stop_button.invoke()
            self.assertTrue(self.pump(win, lambda: win.closed, timeout=5))


class Running(WindowCase):
    def test_a_real_run_answers_on_loopback_stops_with_the_button_and_leaves_nothing_behind(self):
        """desktop.main -> cli.main -> a real server on a made-up folder -> the real window; the Stop button is pressed from inside the window's own loop."""
        data = self.d / "data"
        make_zip(data / "SampleWalks" / "270720" / "P01" / "eyetracker" / "a.zip")
        home = self.d / "home"
        seen = {"errors": []}
        unique = f"GazeWakeTest{os.getpid()}"                  # (another GazeWake that is open now must not be the window that the second start finds)

        def raise_ours() -> bool:
            seen["raised"] = desktop.raise_window(unique)
            return seen["raised"]

        def factory(srv):
            win = desktop.ControlWindow(srv, icon=False, busy=lambda: None)
            win.root.withdraw()
            win.root.title(unique)
            win.root.update()

            def step():
                try:
                    port = srv.server_address[1]
                    seen["host"] = srv.server_address[0]
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    c.request("GET", f"/t/{srv.token}/api/library", headers={"Host": f"127.0.0.1:{port}"})
                    r = c.getresponse()
                    seen["status"], seen["library"] = r.status, json.loads(r.read())
                    c.close()
                    seen["port"] = port
                    with NoStreams():                           # a second start (as with pythonw): finds this very window and raises it, no box
                        boxes = []
                        seen["second"] = (desktop.main(["--data-root", str(data), "--no-browser"], setup=lambda: None, raise_existing=raise_ours,
                                                       box=lambda t, kind="error": boxes.append(t)), boxes)
                except BaseException as e:                      # noqa: BLE001 - the stop button below must be pressed whatever happened
                    seen["errors"].append(repr(e))
                finally:
                    win.stop_button.invoke()
            win.root.after(300, step)
            win.root.after(30000, win._destroy)                # a watchdog: the test cannot hang
            return win

        out = io.StringIO()
        with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(home)}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            started = time.monotonic()
            code = desktop.main(["--data-root", str(data), "--no-browser"], setup=lambda: None, run=lambda srv: desktop.run_with_window(srv, window_factory=factory))
            took = time.monotonic() - started
            lock = annotations.InstanceLock(annotations.prepare_folder(annotations.default_folder()))
            free = lock.acquire()
            lock.release()
        self.assertEqual(seen["errors"], [])
        self.assertEqual((code, seen["host"], seen["status"], [e["label"] for e in seen["library"]]), (0, "127.0.0.1", 200, ["P01 - 20 Jul 2027"]), out.getvalue())
        self.assertEqual(seen["second"], (0, []))
        self.assertIs(seen.get("raised"), True)                 # it was this run's own window (by its unique title) that was found and raised
        self.assertIn("GazeWake stopped.", out.getvalue())
        self.assertLess(took, 25)
        self.assertTrue(free, "the notes folder is given back")
        s = socket.socket()
        s.settimeout(5)
        self.assertNotEqual(s.connect_ex(("127.0.0.1", seen["port"])), 0, "the port is closed")
        s.close()


class NoStreams:
    def __enter__(self):
        self.saved = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = None

    def __exit__(self, *exc):
        sys.stdout, sys.stderr = self.saved


if __name__ == "__main__":
    unittest.main(verbosity=1)
