"""GazeWake as a Windows app: what the shortcut of the installer starts (`pythonw.exe -B -X utf8 -m gazewake.desktop`, no console window).

It is the same program as `Start_GazeWake.bat` / `run_gazewake.py` (cli.main does all the work); this file only replaces what a console gives you:
  * a small window (GazeWake in the taskbar, with the buttons Open GazeWake / Open in my browser instead / Check this PC / Stop GazeWake) instead of
    "close the black window"; closing it stops GazeWake in an orderly way (server, face program, then cli's own clean-up);
  * errors that cli prints (already running, no folder, no recordings, no free port, a network folder) in one Windows message box, with the secret part of
    the address hidden and the console wording ("that black window", "--choose-folder") put into words that fit the app;
  * a second start raises the window that is already open (and says so in one box when it was given a folder, a recording or --choose-folder, which that
    window cannot take over);
  * the viewer opens in an Edge (else Chrome) app window without tabs and address bar; the default browser is the fallback, and the environment variable
    GAZEWAKE_BROWSER=default switches the app window off.
cli.py is not changed. Nothing here is imported by the zip route. Standard library only; tkinter, winreg and ctypes are used inside functions, so the module
can be imported (and its pure parts tested) on any Python. The only program this file ever starts is the browser (an argument list, no shell).
Run it:  python -m gazewake.desktop [the options of Start_GazeWake.bat]
"""
from __future__ import annotations

import collections
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from . import __version__, cli, doctor

WINDOW_TITLE = "GazeWake"                         # the title of the control window: also how a second start finds it
WINDOW_CLASS = "TkTopLevel"                       # the Windows class of a Tk main window
APP_ID = "GazeWake.Viewer"                        # AppUserModelID: the shortcut of the installer names the same, so the taskbar groups the window with it
MUTEX_NAME = "GazeWakeApp"                        # held for as long as the app runs; the installer (AppMutex) asks for it before it replaces files
ICON_NAME = "GazeWake.ico"                        # next to the python folder of the installed app
BROWSER_ENV = "GAZEWAKE_BROWSER"                  # "default": no app window, only the default browser
APP_WINDOW_SIZE = "--window-size=1400,900"
RUNNING_TEXT = "GazeWake is running. Everything stays on this PC."
STOPPING_TEXT = "Stopping..."
HIDDEN = "<hidden>"
KEEP_LINES = 200                                  # lines the in-memory sink keeps (never written to disk)
MAX_LINE = 2000                                   # characters of one kept line
BOX_CHARS = 2500                                  # characters of the sink that go into one message box (the end of it)
FACE_WAIT_S = 20.0                                # how long Stop waits for a running face program
STOP_LIMIT_S = 30.0                               # after this long the window closes whatever the worker is doing (the process ends right after)
POLL_MS = 100
ALREADY_RUNNING = "GazeWake is already running"   # the start of cli.already_running_text (a test pins it)
CHECK_NOTE = ("Note: this check runs inside the GazeWake window that is open now. 'Running now' (another GazeWake is running) and a used network port "
              "(usually 8750) describe this very window, so they are expected here.")
FALLBACK_TEXT = "GazeWake is running. Yes = open the viewer again, No = stop GazeWake."
SERVER_GONE_TEXT = "GazeWake stopped working. Close this window and start it again."
REPORT_FAILED_TEXT = "GazeWake could not show the result of the check."

# console wording of cli.py (and doctor.py) -> wording that fits the app. A test pins that every left-hand text still exists in cli.py or doctor.py.
PHRASES: tuple[tuple[str, str], ...] = (
    ("the full address is shown in that black window", "if GazeWake is still starting, wait a moment and look for its window in the taskbar"),
    ("close the other black GazeWake window", "close the other GazeWake window"),
    ('Start GazeWake with --data-root "<folder>" instead.', "Drag the folder with your recordings onto the GazeWake icon."),
    ("start GazeWake with --choose-folder", 'start "GazeWake - choose data folder" from the Start menu'),
    ("onto Start_GazeWake.bat", "onto the GazeWake icon"),
    (", or start with --port <number>", ""),
)
_TOKEN = re.compile(r"(?<=/t/)[A-Za-z0-9_-]{6,}")        # the secret of the address: /t/<token>/


def scrub(text: str) -> str:
    """The text with the secret part of every GazeWake address (/t/<token>/) hidden."""
    return _TOKEN.sub(HIDDEN, text)


def friendly(text: str) -> str:
    """The text with the console wording of PHRASES put into words that fit the app."""
    for old, new in PHRASES:
        text = text.replace(old, new)
    return text


# ------------------------------------------------------------------------------------------------ what a console would show
class Sink:
    """A stand-in for sys.stdout / sys.stderr when there is none (pythonw): keeps the last KEEP_LINES lines in memory, never on disk. The secret part of the
    address is hidden in every line before it is kept (a line is judged whole, so a token that arrives in two writes is found too)."""

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, keep: int = KEEP_LINES):
        self._lines: collections.deque[str] = collections.deque(maxlen=keep)
        self._part = ""
        self._lock = threading.Lock()

    def _keep(self, line: str) -> None:
        line = scrub(line)
        self._lines.append(line if len(line) <= MAX_LINE else line[:MAX_LINE] + "...")

    def write(self, text) -> int:
        text = text if isinstance(text, str) else str(text)
        with self._lock:
            self._part += text
            *whole, self._part = self._part.split("\n")
            for line in whole:
                self._keep(line)
            if len(self._part) > 4 * MAX_LINE:                 # a line that never ends: file all but its end, and never cut inside an address
                cut = len(self._part) - 128
                found = self._part.rfind("/t/", max(0, cut - 64), cut + 3)
                cut = found if found >= 0 else cut
                head, self._part = self._part[:cut], self._part[cut:]
                self._keep(head)
        return len(text)

    def writelines(self, lines) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def text(self) -> str:
        with self._lock:
            lines = list(self._lines)
            part = scrub(self._part)
        return "\n".join(lines + ([part] if part else []))


def box_text(text: str) -> str:
    """What goes into a message box: the end of the text, the console wording replaced, no blank lines around it."""
    text = friendly(text.strip("\r\n \t"))
    return text if len(text) <= BOX_CHARS else "..." + text[-BOX_CHARS:]


# ------------------------------------------------------------------------------------------------ Windows
def _dll(name: str):
    """A private ctypes handle of a Windows library (its own prototypes: nobody else's settings are changed), or None where there is none."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return ctypes.WinDLL(name, use_last_error=True)
    except (OSError, AttributeError, ImportError):
        return None


def set_dpi_awareness(shcore=None) -> bool:
    lib = shcore if shcore is not None else _dll("shcore")
    try:
        lib.SetProcessDpiAwareness(1)                          # the whole process is aware of the screen's scale (sharp text): before the first window
        return True
    except Exception:                                          # noqa: BLE001 - already set, or an old Windows: not a reason to stop
        return False


def set_app_id(shell32=None, app_id: str = APP_ID) -> bool:
    lib = shell32 if shell32 is not None else _dll("shell32")
    try:
        import ctypes
        lib.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
        lib.SetCurrentProcessExplicitAppUserModelID(app_id)
        return True
    except Exception:                                          # noqa: BLE001
        return False


_mutexes: list = []                                            # the handles stay open for the life of the process: that is what the installer looks for


def hold_mutex(kernel32=None, name: str | None = None) -> bool:
    lib = kernel32 if kernel32 is not None else _dll("kernel32")
    try:
        import ctypes
        lib.CreateMutexW.restype = ctypes.c_void_p
        lib.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        handle = lib.CreateMutexW(None, 0, name or MUTEX_NAME)
        if handle:
            _mutexes.append(handle)
        return bool(handle)
    except Exception:                                          # noqa: BLE001
        return False


def setup_process() -> None:
    """Before anything else: the process's scale awareness, its AppUserModelID and the mutex of the installer. Each one may fail without harm."""
    set_dpi_awareness()
    set_app_id()
    hold_mutex()


def find_window(title: str = WINDOW_TITLE, class_name: str = WINDOW_CLASS, user32=None) -> int:
    """The window handle of the window with this class and title (0 when there is none)."""
    lib = user32 if user32 is not None else _dll("user32")
    try:
        import ctypes
        lib.FindWindowW.restype = ctypes.c_void_p
        lib.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        return int(lib.FindWindowW(class_name, title) or 0)
    except Exception:                                          # noqa: BLE001
        return 0


def raise_window(title: str = WINDOW_TITLE, class_name: str = WINDOW_CLASS, user32=None) -> bool:
    """Bring the window of an app that is already running to the front (restoring it when it is minimised). False when no such window exists."""
    lib = user32 if user32 is not None else _dll("user32")
    hwnd = find_window(title, class_name, lib)
    if not hwnd:
        return False
    try:
        import ctypes
        for name in ("IsIconic", "ShowWindow", "SetForegroundWindow"):
            getattr(lib, name).argtypes = [ctypes.c_void_p] + ([ctypes.c_int] if name == "ShowWindow" else [])
        if lib.IsIconic(hwnd):
            lib.ShowWindow(hwnd, 9)                            # SW_RESTORE
        lib.SetForegroundWindow(hwnd)
    except Exception:                                          # noqa: BLE001 - the window exists; that it could not be raised is not worth a box
        pass
    return True


def message_box(text: str, *, kind: str = "error", user32=None) -> bool:
    """One Windows message box titled GazeWake, on top of everything. kind: "error" or "info" (an OK button), "yesno" (returns True for Yes)."""
    lib = user32 if user32 is not None else _dll("user32")
    flags = {"error": 0x10, "info": 0x40, "yesno": 0x24}[kind] | 0x40000 | 0x10000          # icon (+ Yes/No), topmost, foreground
    try:
        import ctypes
        lib.MessageBoxW.restype = ctypes.c_int
        lib.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        return lib.MessageBoxW(None, text, WINDOW_TITLE, flags) == (6 if kind == "yesno" else 1)          # IDYES / IDOK
    except Exception:                                          # noqa: BLE001
        return False


def icon_path(executable: str | None = None) -> Path | None:
    """GazeWake.ico of the installed app (one folder above python.exe), or None when there is none (a run from the source folder)."""
    try:
        path = Path(executable or sys.executable).resolve().parent.parent / ICON_NAME
        return path if path.is_file() else None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ the browser
_remembered: dict[str, str | None] = {"url": None}              # the address that was last given to open_viewer, for the Open button (memory only)


def _registry_app_path(exe_name: str) -> str | None:
    """The program that Windows has registered under App Paths for `exe_name` (machine-wide first, then this user), or None."""
    try:
        import winreg
    except ImportError:
        return None
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe_name
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, key) as k:
                value, kind = winreg.QueryValueEx(k, "")
        except OSError:
            continue
        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str) and value.strip():
            return os.path.expandvars(value.strip().strip('"'))
    return None


def find_app_browser(registry=_registry_app_path, isfile=os.path.isfile, expand=os.path.expandvars) -> str | None:
    """The program file of Microsoft Edge, else Google Chrome: App Paths of Windows first, then the usual folders of doctor.BROWSERS. Only a file that is
    really called msedge.exe (chrome.exe) is taken, whatever a registry value says."""
    for exe_name, product in (("msedge.exe", "Edge"), ("chrome.exe", "Chrome")):
        found = [registry(exe_name)] + [expand(template) for name, template in doctor.BROWSERS if product in name]
        for path in found:
            if path and "%" not in path and os.path.basename(path).lower() == exe_name and isfile(path):
                return path
    return None


def open_viewer(url: str, *, environ=None, finder=None, popen=None, fallback=None) -> bool:
    """The browser hook of cli.main: the viewer in an Edge (else Chrome) app window; otherwise, or when that cannot be started, in the default browser.
    The hand-over to a running Edge ends the new process at once, so success means only "it was started"."""
    _remembered["url"] = url
    environment = os.environ if environ is None else environ
    if environment.get(BROWSER_ENV, "").strip().lower() != "default":
        exe = (finder or find_app_browser)()
        if exe:
            try:
                (popen or subprocess.Popen)([exe, "--app=" + url, APP_WINDOW_SIZE], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            close_fds=True)
                return True
            except (OSError, ValueError):
                pass
    return bool((fallback or webbrowser.open)(url))


# ------------------------------------------------------------------------------------------------ stopping
def busy_text() -> str | None:
    """A plain sentence when work that would be lost is clearly running, else None. Only what the program already has is asked, and only of modules that
    are loaded (the optional features are never imported here, and nothing is made): the face program (face_engine.active), the voice analysis (api_voice's
    job) and a live recording (the services api_live already has; a source that runs without a recording is not asked about: stopping it loses nothing)."""
    found = []
    try:
        module = sys.modules.get("gazewake.face_engine")
        if module is not None and module.active() is not None:
            found.append("a face analysis")
    except Exception:                                          # noqa: BLE001 - a question that fails never stops Stop
        pass
    try:
        module = sys.modules.get("gazewake.api_voice")
        if module is not None and module.current().jobs.current() is not None:
            found.append("a voice analysis")
    except Exception:                                          # noqa: BLE001
        pass
    try:
        module = sys.modules.get("gazewake.api_live")
        if module is not None and any(service.rec is not None for service in list(module._SERVICES.values())):
            found.append("a live recording")
    except Exception:                                          # noqa: BLE001
        pass
    if not found:
        return None
    what = found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1]
    return f"GazeWake is still busy with {what}. If you stop GazeWake now, that work is cancelled."


def stop_server(srv, face_wait_s: float = FACE_WAIT_S) -> None:
    """What Stop does (in a worker thread): the server leaves its loop, then a running face program is stopped. cli's own clean-up follows when run() returns."""
    try:
        srv.shutdown()
    except Exception:                                          # noqa: BLE001
        pass
    try:
        module = sys.modules.get("gazewake.face_engine")
        if module is not None:
            module.shutdown(face_wait_s)
    except Exception:                                          # noqa: BLE001
        pass


def run_doctor_text() -> str:
    lines: list[str] = []
    doctor.run(out=lines.append)
    return friendly("\n".join(lines + ["", CHECK_NOTE]))


# ------------------------------------------------------------------------------------------------ the window
class ControlWindow:
    """The small window of the running app. Only the main thread touches the widgets: the workers (stopping, the PC check) hand their results over in a queue
    that the window reads every POLL_MS. Everything that reaches outside is a parameter, so a test can run the window without a browser or a dialog."""

    def __init__(self, srv, *, url=None, open_app=None, open_browser=None, check_pc=None, show_report=None, busy=None, confirm=None, stopper=None,
                 icon=None, stop_limit_s: float = STOP_LIMIT_S, root=None):
        import tkinter as tk
        from tkinter import ttk
        self.srv = srv
        self._url = url
        self._open_app = open_viewer if open_app is None else open_app
        self._open_browser = webbrowser.open if open_browser is None else open_browser
        self._check_pc = run_doctor_text if check_pc is None else check_pc
        self._show_report = self._report_window if show_report is None else show_report
        self._busy = busy_text if busy is None else busy
        self._confirm = self._ask_yes_no if confirm is None else confirm
        self._stopper = stop_server if stopper is None else stopper
        self._stop_limit_s = stop_limit_s
        self._events: queue.Queue = queue.Queue()
        self._after_id = None
        self._stop_started = 0.0
        self.stopping = self.closed = self._asking = self._checking = self._server_gone = False
        self.server_thread = None                              # the thread of the server (run_with_window gives it): the loop watches that it is still alive
        self.report_window = None
        self.root = root if root is not None else tk.Tk()
        try:
            self._build(tk, ttk, icon_path() if icon is None else (icon or None))
        except BaseException:
            self._destroy()
            raise

    # ---- building
    def _build(self, tk, ttk, icon) -> None:
        root = self.root
        root.title(WINDOW_TITLE)
        root.resizable(False, False)
        if icon:
            try:
                root.iconbitmap(default=str(icon))
            except Exception:                                  # noqa: BLE001 - a missing or damaged icon is not worth a failed start
                pass
        root.protocol("WM_DELETE_WINDOW", self.request_stop)
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"GazeWake {__version__}", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        self.status = tk.StringVar(value=RUNNING_TEXT)
        self.note = tk.StringVar(value="")
        ttk.Label(frame, textvariable=self.status, wraplength="3.6i", justify="left").pack(anchor="w", pady=(6, 2))
        ttk.Label(frame, textvariable=self.note, wraplength="3.6i", justify="left").pack(anchor="w", pady=(0, 8))
        self.open_button = ttk.Button(frame, text="Open GazeWake", command=self.open_app)
        self.browser_button = ttk.Button(frame, text="Open in my browser instead", command=self.open_in_browser)
        self.check_button = ttk.Button(frame, text="Check this PC", command=self.check_this_pc)
        self.stop_button = ttk.Button(frame, text="Stop GazeWake", command=self.request_stop)
        self.buttons = (self.open_button, self.browser_button, self.check_button, self.stop_button)
        for button in self.buttons:
            button.pack(fill="x", pady=3, ipady=3)
        self._after_id = root.after(POLL_MS, self._tick)

    # ---- the buttons
    def url(self) -> str:
        """The address to open: the one the browser hook was given (it may name one recording), else the plain address of the server (--no-browser)."""
        return self._url or _remembered["url"] or self.srv.url

    def _open(self, opener, what: str) -> None:
        if self.stopping or self.closed:
            return
        try:
            opened = opener(self.url())
        except Exception:                                      # noqa: BLE001
            opened = False
        self.note.set("" if opened else f"GazeWake could not open {what}. Check that Microsoft Edge, Chrome or another browser is installed.")

    def open_app(self) -> None:
        self._open(self._open_app, "the viewer")

    def open_in_browser(self) -> None:
        self._open(self._open_browser, "your browser")

    def check_this_pc(self) -> None:
        if self.stopping or self.closed or self._checking:
            return
        self._checking = True
        self.check_button.state(["disabled"])
        self.note.set("Checking this PC ...")
        threading.Thread(target=self._check_worker, name="gazewake-check", daemon=True).start()

    def _check_worker(self) -> None:
        try:
            text = self._check_pc()
        except Exception as e:                                 # noqa: BLE001
            text = f"The check could not be completed ({type(e).__name__})."
        self._events.put(("report", text))

    def request_stop(self) -> None:
        """The Stop button and the close button of the window (also what Windows sends at shutdown or when the installer replaces the program)."""
        if self.stopping or self._asking or self.closed:
            return
        try:
            reason = self._busy()
        except Exception:                                      # noqa: BLE001
            reason = None
        if reason:
            self._asking = True
            try:
                go = bool(self._confirm(f"{reason}\n\nStop GazeWake anyway?"))
            except Exception:                                  # noqa: BLE001
                go = True
            finally:
                self._asking = False
            if not go or self.stopping or self.closed:
                return
        self.stopping = True
        self.status.set(STOPPING_TEXT)
        self.note.set("")
        for button in self.buttons:
            button.state(["disabled"])
        self._stop_started = time.monotonic()
        threading.Thread(target=self._stop_worker, name="gazewake-stop", daemon=True).start()

    def _stop_worker(self) -> None:
        try:
            self._stopper(self.srv)
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            self._events.put(("stopped", None))

    # ---- the main thread's loop
    def _tick(self) -> None:
        """Every POLL_MS. Whatever one event or one check does, the loop goes on or the window is destroyed: a loop that ends would never receive the
        'stopped' event of Stop, and the window would sit on Stopping for ever."""
        self._after_id = None
        try:
            if self._handle_events():
                return                                         # the window is gone
            if self.stopping and time.monotonic() - self._stop_started > self._stop_limit_s:
                self._destroy()                                # the worker is stuck: leave anyway, the process ends and cli's clean-up runs
                return
            self._watch_server()
        except Exception:                                      # noqa: BLE001
            pass
        if not self.closed:
            try:
                self._after_id = self.root.after(POLL_MS, self._tick)
            except Exception:                                  # noqa: BLE001 - Tk itself is gone
                self._destroy()

    def _handle_events(self) -> bool:
        """What the workers have queued, each one on its own: one that fails does not keep the next from being handled. True when the window was destroyed."""
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                return False
            if kind == "stopped":
                self._destroy()
                return True
            try:
                if kind == "report":
                    self._on_report(payload)
            except Exception:                                  # noqa: BLE001
                pass

    def _on_report(self, text) -> None:
        self._checking = False
        if self.stopping:
            return
        self.check_button.state(["!disabled"])                 # first: whatever happens next, the check can be asked for again
        self.note.set("")
        try:
            self._show_report(text)
        except Exception:                                      # noqa: BLE001 - no window for the report: say so instead of showing nothing
            self.note.set(REPORT_FAILED_TEXT)

    def _watch_server(self) -> None:
        """When the thread of the server has ended although nobody pressed Stop, the status line says so (once): the window would show 'running' for ever."""
        thread = self.server_thread
        if thread is None or self.stopping or self._server_gone or thread.is_alive():
            return
        self._server_gone = True
        self.status.set(SERVER_GONE_TEXT)
        self.note.set("")
        for button in (self.open_button, self.browser_button):
            button.state(["disabled"])                         # there is nothing to open any more; the check and Stop stay

    def _destroy(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if self._after_id is not None:
                self.root.after_cancel(self._after_id)
            self._after_id = None
            self.root.destroy()
        except Exception:                                      # noqa: BLE001
            pass

    def mainloop(self) -> None:
        if not self.closed:
            self.root.mainloop()

    # ---- the two dialogs
    def _ask_yes_no(self, text: str) -> bool:
        from tkinter import messagebox
        return bool(messagebox.askyesno(WINDOW_TITLE, text, icon="warning", default="no", parent=self.root))

    def _report_window(self, text: str) -> None:
        import tkinter as tk
        from tkinter import ttk
        top = tk.Toplevel(self.root)
        top.title("GazeWake - check of this PC")
        frame = ttk.Frame(top, padding=12)
        frame.pack(fill="both", expand=True)
        view = tk.Text(frame, width=100, height=24, wrap="word", font=("Consolas", 10))
        view.insert("1.0", text)
        view.configure(state="disabled")
        view.pack(fill="both", expand=True)
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(8, 0))
        done = tk.StringVar(value="")

        def copy() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            done.set("Copied.")
        ttk.Button(bar, text="Copy", command=copy).pack(side="left")
        ttk.Label(bar, textvariable=done).pack(side="left", padx=8)
        ttk.Button(bar, text="Close", command=top.destroy).pack(side="right")
        self.report_window = top


def run_with_message_box(srv, *, box=None, opener=None, stopper=None) -> None:
    """The run hook when no window can be made (tkinter or Tcl is missing): a Yes/No message box that keeps GazeWake alive until it is answered with No."""
    box = box or message_box
    opener = opener or open_viewer
    srv.start_in_thread()
    while box(FALLBACK_TEXT, kind="yesno"):
        try:
            opener(_remembered["url"] or srv.url)
        except Exception:                                      # noqa: BLE001
            pass
    (stopper or stop_server)(srv)


def run_with_window(srv, *, window_factory=None, fallback=None) -> None:
    """The run hook of cli.main: the server runs in a thread, the window on the main thread. Returns when GazeWake has been stopped (cli then closes the
    server and gives the notes folder back). Without a usable tkinter the Yes/No box takes over."""
    try:
        window = (window_factory or ControlWindow)(srv)
    except Exception:                                          # noqa: BLE001 - ImportError (no tkinter), TclError (no Tcl files, no screen)
        (fallback or run_with_message_box)(srv)
        return
    try:
        thread = srv.start_in_thread()
    except BaseException:
        window._destroy()
        raise
    window.server_thread = thread                              # (a stand-in server that returns nothing: nothing to watch)
    window.mainloop()


# ------------------------------------------------------------------------------------------------ the start
def second_start_note(argv: list[str] | None) -> str | None:
    """What to tell a person whose second start carried a folder, a recording (a bare path, as a drop gives it) or --choose-folder: the GazeWake that is already
    running cannot take it over, and without a word the person would believe it did. None when the start carried nothing of the kind. Read with cli's own
    parser (it has no effect when the arguments are right, and they were: cli.main has taken them just before)."""
    try:
        args = cli.parse_args(argv)
    except (SystemExit, Exception):                            # noqa: BLE001 - not understood now: say nothing rather than the wrong thing
        return None
    if args.paths:
        what = "the folder or recording you gave was not used"
    elif args.choose_folder:
        what = "it could not ask you for another data folder"
    else:
        return None
    return f"GazeWake is already running, so {what}.\n\nStop GazeWake first (press Stop GazeWake in its window), then start it again the same way."


def _exit_code(code) -> int:
    if code is None:
        return 0
    return code if isinstance(code, int) else 1


def main(argv: list[str] | None = None, *, picker=None, browser=None, run=None, box=None, raise_existing=None, setup=None, cli_main=None) -> int:
    """Returns the exit code of cli.main. Everything that reaches outside is a parameter (tests): the process set-up, the hooks of cli.main, the message box,
    the window raiser of a second start."""
    (setup or setup_process)()
    out, err = sys.stdout, sys.stderr
    sinks = (Sink() if out is None else None, Sink() if err is None else None)
    if sinks[0] is not None:
        sys.stdout = sinks[0]
    if sinks[1] is not None:
        sys.stderr = sinks[1]
    shown = sinks[1] if sinks[1] is not None else sinks[0]            # the sink of the error text: cli prints its errors to stderr
    note = None
    try:
        try:
            code = (cli_main or cli.main)(argv, picker=picker or cli.ask_for_folder, browser=browser or open_viewer, run=run or run_with_window)
        except SystemExit as e:                                       # a wrong option or --help: argparse has printed its text
            code = _exit_code(e.code)
            note = "info" if code == 0 else "error"
        except Exception:                                             # noqa: BLE001 - never a bare traceback in a window that has no console
            if shown is not None:
                shown.write("GazeWake stopped because of an unexpected problem:\n" + traceback.format_exc())
            code, note = 1, "error"
        if sinks == (None, None):
            return code                                               # a console is there: it has shown everything
        text = ((sinks[1].text() if sinks[1] is not None else "") or (sinks[0].text() if sinks[0] is not None else "")).strip()
        if code != 0 and ALREADY_RUNNING in text and (raise_existing or raise_window)():
            wish = second_start_note(argv)                            # the window that is open now has been brought to the front: nothing went wrong,
            if wish:                                                  # but a folder that was given has not been taken: say so
                (box or message_box)(wish, kind="info")
            return 0
        if code != 0 or note == "info":
            kind = "info" if note == "info" else "error"
            (box or message_box)(box_text(text) or f"GazeWake stopped (code {code}) and gave no reason.", kind=kind)
        return code
    finally:
        if sinks[0] is not None:
            sys.stdout = out
        if sinks[1] is not None:
            sys.stderr = err


if __name__ == "__main__":
    sys.exit(main())
