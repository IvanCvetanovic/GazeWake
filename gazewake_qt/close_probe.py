"""A small program for the tests of tests/test_qt_close_real.py: it opens the Qt Multimedia player on the REAL platform plugin (no window is ever shown: a
QGuiApplication only), does one named thing with it and prints one line that starts with "RESULT " and holds a JSON object. It runs in a child process of the test, never
inside it, because the thing it checks is a hang: the parent gives it a hard time limit and kills it (and its children) by its process id when it overruns.

    python -m gazewake_qt.close_probe platform
    python -m gazewake_qt.close_probe case CASE --zip EXPORT.zip [--cycles N] [--hardware default|software] [--audio off|muted] [--package-root DIR]

`platform` prints {"platform": QGuiApplication.platformName()}: the test skips when that is "offscreen" or the program cannot start (no interactive session).
CASE (every case ends the process with exit code 0 when it worked; the printed object says what happened):
    open_close      open, close at once (before a picture exists), `--cycles` times in this process
    seek_close      open, seek to a picture, wait for it, close
    play_close      open, play, wait for a few pictures, close
    pending_close   open, wait for the first picture, ask for a seek and a step and close in the same turn (requests still pending)
    close_twice     open, wait for a picture, close, close again
    quit_close      open, wait for a picture, do NOT close: quit the application (the player closes itself on aboutToQuit); the exit code is the one of exec()
    factory         the player made by player_factory.make_player("qtmm", rec), seek, close
    audio_close     open with the audio output that is muted (the real platform has audio endpoints), play, close
    unclosed        open, wait for a picture, end the program WITHOUT close() (what a crashed window would leave): the process must still end by itself
    dropped         open, wait for a picture, drop the last reference WITHOUT close(), collect, end the program
    window          the main window (gazewake_qt.window.MainWindow, controller, video view, timeline ...) on the Qt Multimedia player, made with Qt.WA_DontShowOnScreen so that
                    nothing appears on the desktop, plays a few pictures, and is closed: the path of a person who closes the window
    cut_zip         (any platform: `--platform offscreen` is allowed) the zip is copied, loaded, then CUT to a third of the video; a late picture is asked for, must be answered
                    `unavailable`, and close() must return (the committed code never returned: Qt's demux thread called the device in a tight loop at the end of the file)
`--platform offscreen` runs the case on Qt's offscreen platform (only for the cases that do not depend on the real one).
`--package-root` puts another copy of the gazewake_qt package in front of the repository's (the mutation proof of the test runs the committed code that way).
The waits below only bound a failure (10 seconds each); a hang is ended by the parent. Python's faulthandler writes the stacks of all threads to stderr after 20 s without
ending the process (ending it from inside could itself hang: the exit of a process whose loader lock is held never returns).
"""
from __future__ import annotations

import argparse
import faulthandler
import gc
import json
import os
import shutil
import sys
import tempfile
import time

WAIT_S = 10.0


def _wait(condition, timeout: float = WAIT_S) -> bool:
    from PySide6.QtCore import QEventLoop, QTimer
    if condition():
        return True
    loop, poll, limit = QEventLoop(), QTimer(), QTimer()
    poll.setInterval(2)
    limit.setSingleShot(True)
    poll.timeout.connect(lambda: condition() and loop.quit())
    limit.timeout.connect(loop.quit)
    poll.start()
    limit.start(int(timeout * 1000))
    loop.exec()
    poll.stop()
    limit.stop()
    return bool(condition())


class _Run:
    """One player and what it showed; `cycle` makes it, `close` closes it and notes how long that took and whether everything was released."""

    def __init__(self, args, rec):
        self.args, self.rec = args, rec
        self.player = None
        self.pictures: list[int] = []
        self.closes: list[dict] = []

    def make(self):
        audio = "muted" if self.args.audio == "muted" else "off"
        hardware = None if self.args.hardware == "default" else False
        if self.args.case == "factory":
            from gazewake_qt import player_factory
            self.player = player_factory.make_player("qtmm", self.rec, hardware_decoding=hardware)
        else:
            from gazewake_qt.qt_player import QtMultimediaPlayer
            self.player = QtMultimediaPlayer.from_recording(self.rec, audio=audio, hardware_decoding=hardware)
        self.pictures = []
        self.player.frameReady.connect(lambda i, img, ms, sink=self.pictures: sink.append(i))
        return self.player

    def picture(self, n: int = 1) -> bool:
        return _wait(lambda: len(self.pictures) >= n)

    def close(self) -> None:
        t0 = time.perf_counter()
        self.player.close()
        self.closes.append({"seconds": round(time.perf_counter() - t0, 4), "released": bool(self.player.isReleased)})


def _cycle(case: str, run: _Run, k: int) -> bool:
    """One open-do-close cycle of `case`; True when what it waits for happened."""
    p = run.make()
    ok = True
    if case == "open_close":
        pass
    elif case == "seek_close":
        p.seekToFrame(5 + k % 20)
        ok = run.picture()
    elif case == "play_close":
        p.play()
        ok = run.picture(4)
    elif case == "pending_close":
        ok = _wait(lambda: p.ready)
        p.seekToFrame(60)
        p.step(1)
        p.step(-1)
    elif case == "close_twice":
        p.seekToFrame(3)
        ok = run.picture()
        run.close()
    elif case == "factory":
        p.seekToFrame(4)
        ok = run.picture()
    elif case == "audio_close":
        p.play()
        ok = run.picture(3)
    else:
        raise SystemExit(f"unknown case {case}")
    run.close()
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="gazewake_qt.close_probe")
    ap.add_argument("what", choices=("platform", "case"))
    ap.add_argument("case", nargs="?", default="")
    ap.add_argument("--zip", default="")
    ap.add_argument("--cycles", type=int, default=1)
    ap.add_argument("--hardware", choices=("default", "software"), default="default")
    ap.add_argument("--audio", choices=("off", "muted"), default="off")
    ap.add_argument("--platform", choices=("real", "offscreen"), default="real")
    ap.add_argument("--package-root", default="")
    args = ap.parse_args(argv)
    if args.platform == "offscreen":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    else:
        os.environ.pop("QT_QPA_PLATFORM", None)                          # the real platform plugin of this PC: that is the point
    if args.hardware == "software":
        os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = "none"
    else:
        os.environ.pop("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", None)
    if args.package_root:
        sys.path.insert(0, args.package_root)
    faulthandler.dump_traceback_later(20.0, exit=False, file=sys.stderr)
    t_start = time.perf_counter()
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication
    if args.what == "case" and args.case == "window":
        from gazewake_qt import appearance
        app = appearance.make_app(["close_probe"])                       # widgets need a QApplication (and the style the window is made for)
    else:
        app = QGuiApplication(["close_probe"])
    out: dict = {"platform": app.platformName()}
    if args.what == "platform":
        print("RESULT " + json.dumps(out), flush=True)
        return 0
    from gazewake_qt import data, qt_player
    out["package"] = os.path.dirname(os.path.abspath(qt_player.__file__))
    case = args.case
    zip_path, scratch = args.zip, ""
    if case == "cut_zip":
        data.require_local_zip(args.zip)                                 # a zip on a network is refused before it is copied (LoadError, as data.load says it)
        scratch = tempfile.mkdtemp(prefix="gw_cut_")
        zip_path = os.path.join(scratch, "cut.zip")
        shutil.copy(args.zip, zip_path)
    rec = data.load(zip_path)
    if case == "cut_zip":
        with open(zip_path, "r+b") as f:                                 # the file ends a third of the way into the video, after the recording was loaded
            f.truncate(rec.video.offset + rec.video.size // 3)
    run = _Run(args, rec)
    out.update(case=case, hardware=args.hardware, audio=args.audio, platform_asked=args.platform)
    if case == "cut_zip":
        qt_player.WATCHDOG_MS = 500                                      # (the player now knows from the index that the picture is lost and answers at once; a package of an older commit, given by
                                                                         # --package-root, tries four times for 8 seconds: that request would be answered after half a minute)
        player = run.make()
        answers: list = []
        player.unavailable.connect(lambda i, sink=answers: sink.append(("unavailable", i)))
        player.settled.connect(lambda i, sink=answers: sink.append(("settled", i)))
        player.seekToFrame(player.frameCount - 1)
        out["answered"] = _wait(lambda: any(a[0] == "unavailable" for a in answers))
        out["answers"] = answers[:4]
        run.close()
        shutil.rmtree(scratch, ignore_errors=True)
    elif case == "window":
        from PySide6.QtCore import Qt
        from gazewake_qt import appearance
        from gazewake_qt.window import MainWindow
        scratch = tempfile.mkdtemp(prefix="gw_win_")
        win = MainWindow(rec, appearance.ThemeManager(app, "light"), settings_path=os.path.join(scratch, "layout.ini"), player_kind="qtmm")
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)   # the window is laid out and painted into memory; nothing appears on any screen
        win.show()
        ctl, shown = win.ctl, []
        ctl.frameShown.connect(lambda i, img, ms, sink=shown: sink.append(i))
        out["picture"] = _wait(lambda: ctl.current is not None)
        ctl.play()
        out["played"] = _wait(lambda: len(shown) >= 5)
        out["player_kind"] = ctl.player.kind
        player = ctl.player
        t0 = time.perf_counter()
        win.close()
        run.closes.append({"seconds": round(time.perf_counter() - t0, 4), "released": bool(player.isReleased)})
        shutil.rmtree(scratch, ignore_errors=True)
    elif case in ("quit_close", "unclosed", "dropped"):
        run.make()
        run.player.seekToFrame(6)
        out["picture"] = run.picture()
        if case == "quit_close":
            player = run.player
            QTimer.singleShot(0, app.quit)
            code = app.exec()
            out.update(exec_code=code, released=bool(player.isReleased))
        elif case == "dropped":
            run.player = None
            gc.collect()
            out["dropped"] = True
        else:
            out["left_open"] = True
    else:
        out["cycles_ok"] = 0
        for k in range(max(1, args.cycles)):
            if _cycle(case, run, k):
                out["cycles_ok"] += 1
        out["cycles"] = max(1, args.cycles)
    if run.closes:
        out["closes"] = len(run.closes)
        out["all_released"] = all(c["released"] for c in run.closes)
        out["max_close_seconds"] = max(c["seconds"] for c in run.closes)
    out["seconds"] = round(time.perf_counter() - t_start, 3)
    print("RESULT " + json.dumps(out), flush=True)
    return 0


if __name__ == "__main__":
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if here not in sys.path:
        sys.path.insert(0, here)
    sys.exit(main())
