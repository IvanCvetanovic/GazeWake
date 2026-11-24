"""Child process of tests/test_qt_display.py: the real MainWindow on an invisible screen of a given size and scale, measured the way the start path makes it.

It is not a test (its name does not start with test_) and never shows anything on the desktop: the platform is `offscreen` (a QPA plugin that draws into memory), whose
screens are given by a JSON file (`QT_QPA_PLATFORM=offscreen:configfile=<name>`, the name relative to the working directory because the platform string is split at every
colon) and whose scale is QT_SCALE_FACTOR. The parent starts it with a hard time limit and kills it by process id when it overruns.

    python qt_display_probe.py <export.zip> <out.json> <what> [<cells.json>]

what: "start"   fit_to_screen(), restore_startup(), show(), as Launcher._opened does, then measure
      "reset"   the same, then Reset layout (reset_layout()), then measure again
      "grid"    <cells.json> = {"cells": [[w, h], ...]}: for every cell a NEW window on a fake screen whose AVAILABLE area is w x h logical pixels (the task bar of 48 pixels is
                added to the screen's height), started as above and measured; the result is a list with one entry per cell (an exception in one cell is recorded, not raised)
A Windows task bar is imitated: the available area of the screen is 48 logical pixels less high than the screen (the offscreen platform has none). The frame of a window is
taken as 16 x 40 pixels (a title bar and the borders of Windows 10 / 11), the offscreen platform's own 2 pixels are too small to prove anything. The package under test is the
one in the folder named by GAZEWAKE_QT_PACKAGE_ROOT (a copy of the committed code, for the proof that the test fails there), else the repository's: only what the committed code
has is used for the numbers that every mode reports, so the same probe runs against both. Every folder it makes is removed when it ends.
"""
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("GAZEWAKE_QT_PACKAGE_ROOT") or HERE.parent)
sys.path.insert(0, str(HERE.parent))                            # `gazewake` (the shipped program) always comes from the repository
sys.path.insert(0, str(ROOT))                                   # `gazewake_qt` from the copy when there is one
sys.path.insert(0, str(HERE))
os.environ.pop("GAZEWAKE_QT_SCREEN", None)                      # the real (configured) screen, not a virtual one
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts"))

TASKBAR = 48
FRAME_W, FRAME_H = 16, 40


def main(zip_path: str, out: str, what: str, cells_path: str = "") -> None:
    with tempfile.TemporaryDirectory(prefix="gw_probe_", ignore_cleanup_errors=True) as scratch:         # removed when the probe ends (it used to leak one folder per run)
        run(zip_path, out, what, scratch, cells_path)


def run(zip_path: str, out: str, what: str, scratch: str, cells_path: str) -> None:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QGuiApplication

    from gazewake_qt import appearance, data
    from gazewake_qt.controller import Controller
    from gazewake_qt.window import MainWindow
    import qt_long_helpers as helpers

    app = appearance.make_app()
    assert app.platformName() == "offscreen", app.platformName()      # never a real window on a real desktop
    tm = appearance.ThemeManager(app, "light")
    loaded = data.load_all(zip_path)
    counter = [0]

    def make_window(provider=None, ini=None):
        counter[0] += 1
        ctl = Controller(loaded.rec, player=helpers.FakePlayer(loaded.rec.frame_ms, auto=True), tracks=loaded.tracks)
        win = MainWindow(loaded.rec, tm, settings_path=str(Path(scratch) / (ini or f"s{counter[0]}.ini")), controller=ctl)
        win.setAnimated(False)
        if provider is not None and hasattr(win, "screens_provider"):
            win.screens_provider = provider
        return win, ctl

    def settle():
        helpers.drain(app, 6)
        helpers.wait_until(app, None, 0.15)
        helpers.drain(app, 3)

    def box(w):
        p = w.mapToGlobal(QPoint(0, 0))
        return [p.x(), p.y(), w.width(), w.height()]

    def measure(win) -> dict:
        geo = win.geometry()
        outer = [geo.x() - FRAME_W // 2, geo.y() - FRAME_H + FRAME_W // 2, geo.width() + FRAME_W, geo.height() + FRAME_H]       # the frame a real window has
        mh = win.minimumSizeHint()
        rows = win.timeline.rows()                                  # the timeline's own rows: the content that has to fit inside the widget, not only the widget inside the screen
        return {
            "timeline_rows": [[r[0], round(r[2], 1), round(r[3], 1)] for r in rows], "timeline_rows_bottom": round(max([r[2] + r[3] for r in rows] or [0.0]), 1),
            "mode": getattr(win, "_layout_mode", ""), "outer": outer, "geometry": [geo.x(), geo.y(), geo.width(), geo.height()], "min_hint": [mh.width(), mh.height()],
            "video": box(win.video_view), "timeline": box(win.timeline), "playback": box(win.playback),
            "playback_min_h": win.playback.minimumSizeHint().height(), "playback_min_w": win.playback.minimumSizeHint().width(),
            "visible": {k: bool(d.isVisible()) for k, d in win.docks.items()}, "toolbar_visible": bool(win.toolbar.isVisible()),
            "video_view_min": [win.video_view.minimumSize().width(), win.video_view.minimumSize().height()],
        }

    if what == "two_screens":
        win, ctl = make_window()
        two_screens(app, win, ctl, out, helpers)
        return
    scr = QGuiApplication.primaryScreen()
    g = scr.availableGeometry()
    avail = QRect(g.x(), g.y(), g.width(), g.height() - TASKBAR)

    def own_provider():                                               # the new code: this screen's list, with the task bar
        from gazewake_qt import screens
        return [screens.ScreenInfo(scr.name(), screens.Rect(scr.geometry().x(), scr.geometry().y(), scr.geometry().width(), scr.geometry().height()),
                                   screens.Rect(avail.x(), avail.y(), avail.width(), avail.height()), float(scr.devicePixelRatio()), True)]

    if what == "grid":
        grid(app, make_window, settle, measure, helpers, out, cells_path)
        return
    result = {"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "screen": [scr.geometry().width(), scr.geometry().height()], "avail": [avail.x(), avail.y(), avail.width(), avail.height()],
              "avail_screen": [g.x(), g.y(), g.width(), g.height()], "platform": app.platformName(), "dpr": scr.devicePixelRatio()}
    win, ctl = make_window(own_provider)
    win.fit_to_screen()
    win.restore_startup()
    win.show()
    settle()
    result["start"] = measure(win)
    if os.environ.get("GAZEWAKE_PROBE_SHOT"):                       # (a picture of the window made in memory, for a person to look at; the tests do not set this)
        win.grab().save(os.environ["GAZEWAKE_PROBE_SHOT"])
    if what == "reset":
        win.reset_layout()
        settle()
        result["reset"] = measure(win)
    win.close()
    ctl.close()
    Path(out).write_text(json.dumps(result), encoding="utf-8")
    print("ok")


def grid(app, make_window, settle, measure, helpers, out, cells_path) -> None:
    """One new window per cell on a fake screen with the given AVAILABLE area (logical pixels), started as the program starts it. Each cell is measured; the parent judges."""
    from gazewake_qt import screens
    cells = json.loads(Path(cells_path).read_text(encoding="utf-8"))["cells"]
    scale = float(os.environ.get("QT_SCALE_FACTOR", "1") or 1.0)
    result = {"scale": scale, "platform": app.platformName(), "cells": []}
    for w, h in cells:
        entry = {"w": w, "h": h}
        win = ctl = None
        try:
            infos = [screens.ScreenInfo("grid", screens.Rect(0, 0, w, h + TASKBAR), screens.Rect(0, 0, w, h), scale, True)]
            win, ctl = make_window(lambda infos=infos: list(infos))
            win.fit_to_screen()
            win.restore_startup()
            win.show()
            settle_fast(helpers, app)
            entry.update(measure(win))
            entry["layout_fits"] = bool(win.layout_fits(infos[0].available)) if hasattr(win, "layout_fits") else None
        except Exception:                                           # noqa: BLE001 - recorded: the parent fails the test with the text
            entry["error"] = traceback.format_exc()[-1500:]
        finally:
            try:
                if win is not None:
                    win.close()
                if ctl is not None:
                    ctl.close()
                if win is not None:
                    win.deleteLater()
                helpers.drain(app, 2)
            except Exception:                                       # noqa: BLE001
                pass
        result["cells"].append(entry)
    Path(out).write_text(json.dumps(result), encoding="utf-8")
    print("ok", len(cells))


def settle_fast(helpers, app) -> None:
    """What a window needs after show() to have its layout, its default sizes (a zero-length timer) and its screen check: queued events only, no waiting."""
    helpers.drain(app, 8)


def two_screens(app, win, ctl, out, helpers) -> None:
    """Two real offscreen screens (named in the JSON): the menu, the placement of a new video window and of a floating panel, the removal of the screen the windows are on,
    full screen. The screens' own available areas are used (no task bar is imitated here)."""
    from PySide6.QtGui import QGuiApplication

    from gazewake_qt.window import margins_of, real_screen_infos

    def settle():
        helpers.drain(app, 6)
        helpers.wait_until(app, None, 0.1)
        helpers.drain(app, 3)

    def outer(w):
        m = margins_of(w)
        g = w.geometry()
        return [g.x() - m.left, g.y() - m.top, g.width() + m.width, g.height() + m.height]

    infos = real_screen_infos()
    result = {"screens": [[i.name, list(i.geometry.as_tuple()), list(i.available.as_tuple()), i.dpr, i.primary] for i in infos], "platform": app.platformName()}
    win.fit_to_screen()
    win.restore_startup()
    win.show()
    settle()
    result["menu_visible"] = bool(win.menu_screens.menuAction().isVisible())
    result["menu_entries"] = [a.text() for a in win.menu_screens.actions()]
    w2 = win.new_video_window()
    settle()
    result["new_window"] = outer(w2)
    d = win.show_second_video_dock()
    settle()
    result["floating_dock"] = [d.x(), d.y(), d.width(), d.height()]
    a, b = infos[0].available, infos[1].available
    win.menu_screens.actions()[0].trigger()
    settle()
    on_a = infos[0].available.contains(__import__("gazewake_qt.screens", fromlist=["Rect"]).Rect(*outer(w2)))
    win.menu_screens.actions()[1].trigger()
    settle()
    on_b = infos[1].available.contains(__import__("gazewake_qt.screens", fromlist=["Rect"]).Rect(*outer(w2)))
    result["menu_entry_moved_window_to_b"] = bool(on_a and on_b)
    win.setGeometry(b.x + 100, b.y + 100, 800, 500)
    w2.setGeometry(b.x + 200, b.y + 150, 700, 500)
    d.setGeometry(b.x + 300, b.y + 200, 520, 420)
    settle()
    result["before_remove"] = {"main": outer(win), "new_window": outer(w2), "dock": [d.x(), d.y(), d.width(), d.height()]}
    QGuiApplication.instance().screenRemoved.emit(QGuiApplication.screens()[1])        # B goes (the platform still lists it: the window ignores it by name)
    result["main_after_remove"] = outer(win)                                                # (no settle: the move happens AT ONCE, inside the signal)
    result["new_window_after_remove"] = outer(w2)
    result["floating_dock_after_remove"] = [d.x(), d.y(), d.width(), d.height()]
    settle()
    result["fullscreen"] = [None, None]
    win.toggle_full_screen()
    settle()
    result["fullscreen"][0] = bool(win.isFullScreen())
    win.toggle_full_screen()
    settle()
    result["fullscreen"][1] = bool(win.isFullScreen())
    win.close()
    ctl.close()
    Path(out).write_text(json.dumps(result), encoding="utf-8")
    print("ok")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "start", sys.argv[4] if len(sys.argv) > 4 else "")
