"""The self test of the Qt prototype (`python -m gazewake_qt --zip FILE --selftest`): runs headless (the offscreen platform), builds the main window with a recording,
checks the behaviour that the prototype claims, measures the speed of the timeline, saves screenshots and writes `selftest.json`. Exit code 0 when every check
passed, 1 when one failed, 2 when the file named with --settings is there already (nothing is written then). Screenshots go to `<out_dir>/shots` (made-up or any
recording you give it); apart from the output folder only a settings file named with --settings, which must be a new one, is written.

What it asserts (each is a line of the report):
  * the picture on screen is the frame of the table for the playhead time (and equals an independent sequential decode of that frame);
  * two video views (a floating dock and a separate window) show the same frame, from one decoder (one worker thread, one conversion per seek);
  * floating a dock makes it a separate top-level window, docking it again makes it a child;
  * saveState then restoreState reproduces the layout, also from the settings file;
  * switching the theme changes the style sheet, the palette and the pixels;
  * the keys (Space, arrows, Shift+arrows) work in the main window, in a floating panel and in a second window;
  * the timeline's gestures (scrub, zoom about the pointer, pan, show or hide tracks) and its speed;
  * the map: the empty state, and (with --gpx FILE) the route read on a worker thread, painted in both themes, a click that seeks, the marker that follows the clock, the wheel, a double click.
Not exercised headless: dropping a dragged panel onto another one (Qt's own drop targets; the offscreen platform did not complete the drop), a real screen, high DPI and a
second monitor, and the operating system's own colour scheme (the offscreen platform cannot report one).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

__all__ = ["run", "pump", "composite", "Report", "PLAYER_THREADS", "player_threads"]

PLAYER_THREADS = ("gazewake-player", "gazewake-convert")                   # the worker thread of the PyAV player (a Python thread) and the name of the converter thread of the Qt Multimedia player


def player_threads(player) -> list:
    """The worker threads of `player` that still run: the Python thread of the PyAV player, or the converter QThread of the Qt Multimedia player (a QThread is not in
    threading.enumerate(), so it is asked through the player's `_thread`)."""
    found = [th for th in threading.enumerate() if th.name in PLAYER_THREADS]
    qt_thread = getattr(player, "_thread", None)
    try:
        if qt_thread is not None and hasattr(qt_thread, "isRunning") and qt_thread.isRunning():
            found.append(qt_thread)
    except RuntimeError:                                                   # the C++ object is already gone: the thread is not running
        pass
    return found


def pump(app, condition=None, timeout: float = 5.0, step: float = 0.004) -> bool:
    """Run the Qt event loop until `condition()` is true or `timeout` seconds are up (frames come from a worker thread: never assert right after asking). True when it
    held. The loop is woken by Qt timers; nothing sleeps. With no condition there is nothing to wait for: everything that is queued is delivered (a few trips through
    the loop: posted events, queued signals, layout requests, zero-length timers) and True is returned at once."""
    from PySide6.QtCore import QEventLoop, QTimer

    def settle(rounds: int = 4) -> None:
        for _ in range(rounds):
            loop = QEventLoop()
            QTimer.singleShot(0, loop.quit)
            loop.exec()
        app.processEvents()
    if condition is None:
        settle()
        return True
    if condition():
        return True
    loop = QEventLoop()
    poll, limit = QTimer(), QTimer()
    poll.setInterval(max(1, int(step * 1000)))
    limit.setSingleShot(True)
    poll.timeout.connect(lambda: condition() and loop.quit())
    limit.timeout.connect(loop.quit)
    poll.start()
    limit.start(max(1, int(timeout * 1000)))
    loop.exec()
    poll.stop()
    limit.stop()
    settle(1)
    return bool(condition())


class Report:
    def __init__(self, log=print):
        self.checks: list[dict] = []
        self.numbers: dict = {}
        self.shots: list[str] = []
        self.log = log

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        self.log(f"  [{'ok  ' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
        return bool(ok)

    @property
    def failed(self) -> list[dict]:
        return [c for c in self.checks if not c["ok"]]


def composite(app, windows, path, desktop: str = "#20252d", margin: int = 24) -> bool:
    """One picture of several top-level windows at their places on a plain 'desktop' (a window's own grab leaves out the floating panels and other windows)."""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QColor, QImage, QPainter
    wins = [w for w in windows if w is not None and w.isVisible()]
    if not wins:
        return False
    rects = [QRect(w.mapToGlobal(QPoint(0, 0)), w.size()) for w in wins]
    union = rects[0]
    for r in rects[1:]:
        union = union.united(r)
    union = union.adjusted(-margin, -margin, margin, margin)
    img = QImage(union.size(), QImage.Format.Format_RGB32)
    img.fill(QColor(desktop))
    p = QPainter(img)
    for w, r in zip(wins, rects):
        p.drawPixmap(r.topLeft() - union.topLeft(), w.grab())
    p.end()
    return img.save(str(path))


def _independent_frame(rec, index: int):
    """The pixels of frame `index` by plain sequential decoding from the start of the video (no seeking, no cache): bytes of the RGB picture, rows without padding.
    Needs PyAV (the oracle); returns None when it is not installed."""
    try:
        import av
    except ImportError:
        return None
    from .player import open_source
    container = av.open(open_source(rec.video))
    try:
        stream = container.streams.video[0]
        frames = []
        for fr in container.decode(stream):
            frames.append(fr)
            if len(frames) >= index + 24:                              # B-frames: later pictures may come out before earlier ones
                break
        frames.sort(key=lambda f: f.pts)
        rgb = frames[index].reformat(format="rgb24")
        plane, row = rgb.planes[0], rgb.width * 3
        view = memoryview(plane)
        return b"".join(view[y * plane.line_size:y * plane.line_size + row] for y in range(rgb.height))
    finally:
        container.close()


def _image_bytes(img) -> bytes:
    from PySide6.QtGui import QImage
    if img.format() != QImage.Format.Format_RGB888:                    # the Qt Multimedia player hands over RGB32 pictures
        img = img.convertToFormat(QImage.Format.Format_RGB888)
    row = img.width() * 3
    bits = memoryview(img.constBits())
    return b"".join(bits[y * img.bytesPerLine():y * img.bytesPerLine() + row] for y in range(img.height()))


def check_marks(rep, win, app, shot_dir=None, shots: bool = True, log=print) -> None:
    """The hand marks of a window (marks.py, marks_panel.py, the marks rows of the timeline): the keys, the mouse on the timeline, the file that the browser viewer reads,
    the CSV, a change made by another program, both themes and the layout. Works on any MainWindow whose marks folder is a throw-away one (the self test gives it
    `<out>/marks`); it adds a few marks to what is there and leaves them in the file."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from gazewake import annotations
    from gazewake import server as web_server

    from . import theme

    marks, ctl, tl, rec = win.marks, win.ctl, win.timeline, win.rec
    log("   the hand marks")

    def send(kind: str, x: float, y: float) -> None:
        pos = QPointF(x, y)
        glob = QPointF(tl.mapToGlobal(pos.toPoint()))
        if kind == "move":
            ev = QMouseEvent(QEvent.Type.MouseMove, pos, glob, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        elif kind == "press":
            ev = QMouseEvent(QEvent.Type.MouseButtonPress, pos, glob, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        else:
            ev = QMouseEvent(QEvent.Type.MouseButtonRelease, pos, glob, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(tl, ev)

    win.activateWindow()
    win.raise_()
    pump(app, lambda: QApplication.activeWindow() is win, 1.0)
    win.docks["marks"].show()
    win.docks["marks"].raise_()
    pump(app, None, 0.1)
    rep.check("the hand marks are on, and their file is in the marks folder of the window", marks.enabled and marks.path is not None and marks.path.parent == marks.folder,
              str(marks.path))
    n0 = marks.count
    t = float(rec.frame_ms[min(rec.n_frames - 1, max(1, rec.n_frames // 5))]) + 0.4
    ctl.seek_time(t)
    pump(app, None, 0.05)
    QTest.keyClick(win, Qt.Key.Key_A)
    ok_a = marks.count == n0 + 1 and marks.get(marks.selected) is not None and marks.get(marks.selected)["t0_ms"] == t and marks.get(marks.selected)["t1_ms"] is None
    rep.check("the key A marks the playhead (a point at exactly its time) and selects it", ok_a, f"{marks.count - n0} new, at {t:.3f} ms")
    mine = marks.selected
    QTest.keyClick(win, Qt.Key.Key_1)
    rep.check("the key 1 gives the selected mark the label of key 1", marks.get(mine) is not None and marks.get(mine)["label"] == marks.presets()[0], str(marks.get(mine) and marks.get(mine)["label"]))
    ctl.seek_time(min(rec.duration_ms - 5000.0, t + 6000.0))
    pump(app, None, 0.05)
    QTest.keyClick(win, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier)
    span = marks.get(marks.selected)
    rep.check("Shift+A marks a stretch of 3 seconds", span is not None and span["t1_ms"] is not None and abs((span["t1_ms"] - span["t0_ms"]) - 3000.0) < 1e-6 and marks.count == n0 + 2,
              str(span and (span["t0_ms"], span["t1_ms"])))
    panel = win.marks_panel
    pump(app, None, 0.1)
    panel.label_edit.setFocus()
    was = panel.label_edit.text()
    panel.label_edit.selectAll()
    QTest.keyClicks(panel.label_edit, "a1")
    typed = panel.label_edit.text()
    panel.label_edit.setText(was)
    rep.check("a text field keeps its letters and digits (typing 'a1' in the label makes no mark and labels none)", typed == "a1" and marks.count == n0 + 2, f"{typed!r}, {marks.count - n0} new")
    win.setFocus()
    # the mouse on the timeline: drag the stretch to the right
    row = next((r for r in tl._mark_rows()), None)
    moved_ok = False
    if row is not None and span is not None:
        y = row[2] + row[3] / 2.0
        x0 = (tl.x_at(span["t0_ms"]) + tl.x_at(span["t1_ms"])) / 2.0
        before = (span["t0_ms"], span["t1_ms"])
        send("press", x0, y)
        for k in range(1, 7):
            send("move", x0 + 12.0 * k, y)
        send("release", x0 + 72.0, y)
        now = marks.get(span["id"])
        moved_ok = now is not None and now["t0_ms"] > before[0] and abs((now["t1_ms"] - now["t0_ms"]) - 3000.0) < 1e-6
        rep.check("dragging a stretch on the timeline moves it and keeps its length (one undo step)", moved_ok, f"{before[0]:.0f} -> {now['t0_ms']:.0f} ms" if now else "gone")
        QTest.keyClick(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        back = marks.get(span["id"])
        rep.check("Ctrl+Z puts the dragged stretch back", back is not None and (back["t0_ms"], back["t1_ms"]) == before)
    n_before_delete = marks.count
    marks.select(span["id"] if span else None)
    QTest.keyClick(win, Qt.Key.Key_Delete)
    deleted = marks.count == n_before_delete - 1
    QTest.keyClick(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    rep.check("Delete removes the selected mark and Ctrl+Z brings it back", deleted and marks.count == n_before_delete)
    rep.check("everything is written to the file (flush)", marks.flush() and marks.state == "saved", marks.state_text)
    shipped = annotations.AnnotationStore(marks.folder, annotations.store_key(web_server.store_key_source(rec.session)))
    rep.check("the file is read back by the shipped store of the browser viewer: same marks, same revision", shipped.items() == marks.items() and shipped.revision == marks.revision,
              f"{len(shipped.items())} marks, revision {shipped.revision}")
    rep.check("the CSV is the one the browser viewer makes", marks.csv_bytes() == shipped.to_csv(rec.session.tz, rec.start_ns))
    first = marks.get(mine)
    import csv
    import io
    import math
    rows = list(csv.reader(io.StringIO(marks.csv_bytes().decode("utf-8-sig"), newline="")))[1:]
    want = f"{math.floor(t) // 1000}.{math.floor(t) % 1000:03d}"
    rep.check("a mark made at the video time X is in the CSV at X (milliseconds cut off) and on frame_index_at(X)",
              first is not None and any(r[2] == want for r in rows) and rec.frame_index_at(first["t0_ms"]) == rec.frame_index_at(t), f"X = {t:.3f} ms -> {want}, frame {rec.frame_index_at(t)}")
    other = [*shipped.items(), {"id": "selftest-from-elsewhere", "lane": "Annotation", "label": "from the browser", "t0_ms": 1000.0, "t1_ms": None, "note": "", "created": "2026-01-01T00:00:00.000Z"}]
    shipped.replace(other, shipped.revision)
    took = marks.refresh_from_disk()
    rep.check("a mark that another program saved is taken over when the window looks again", took and marks.get("selftest-from-elsewhere") is not None)
    drawn = {}
    for choice in ("light", "dark"):
        win.thememgr.set_choice(choice)
        pump(app, None, 0.15)
        marks.select(None)
        pump(app, None, 0.05)
        img = tl.grab().toImage()
        x = int(tl.x_at(t))
        rows_ = tl._mark_rows()
        yy = int(rows_[0][2] + rows_[0][3] / 2) - 3 if rows_ else 0
        empty = img.pixelColor(int(tl.x_at(rec.duration_ms * 0.97)), yy)
        mark = img.pixelColor(x, yy)
        drawn[choice] = sum(abs(a - b) for a, b in zip((mark.red(), mark.green(), mark.blue()), (empty.red(), empty.green(), empty.blue())))
        if shots and shot_dir is not None:
            from pathlib import Path
            win.marks_panel.grab().save(str(Path(shot_dir) / f"13_{choice}_marks_panel.png"))
            tl.grab().save(str(Path(shot_dir) / f"13b_{choice}_marks_timeline.png"))
    win.thememgr.set_choice("light")
    rep.check("the marks are drawn in a colour that differs from the row's background, in the light and in the dark theme", min(drawn.values()) > 30, str(drawn))
    rep.check("the colours of the mark rows have a contrast of at least 3 to the row, in both themes",
              all(theme.contrast_ratio(tok.series[slot], tok.sunken) >= 3.0 for tok in (theme.LIGHT, theme.DARK) for slot in (1, 5, 3, 4)))
    kept = marks.get(mine)
    if kept is not None:                                                      # text typed and not confirmed (no Enter) goes into the mark when the window asks for it (what close does)
        marks.select(mine)
        panel.refresh()
        pump(app, None, 0.05)
        panel.label_edit.setText("typed in the self test")
        took_it = panel.apply_form() and marks.get(mine)["label"] == "typed in the self test"
        marks.undo()
        rep.check("a label typed into the form and not confirmed is taken into the mark when the window closes (one undo step)", took_it and marks.get(mine)["label"] == kept["label"])
    marks.flush()
    rep.check("the save lock leaves nothing but the notes in the marks folder", marks.folder is not None and not [p.name for p in marks.folder.iterdir() if p.name.endswith(".lock")],
              str(sorted(p.name for p in marks.folder.iterdir())) if marks.folder is not None else "")
    win.reset_layout()
    pump(app, None, 0.2)
    rep.check("Reset layout keeps the Marks panel (a tab beside the signals list)", not win.docks["marks"].isHidden() and "dock_marks" in [x.objectName() for x in win.tabifiedDockWidgets(win.docks["signals"])])


def run(zip_path, out_dir, settings_path=None, log=print, app=None, shots: bool = True, player_kind: str = "auto", gpx_path=None, screen: str | None = None) -> int:
    """Run the whole self test with the video player `player_kind` ("auto", "pyav" or "qtmm"). Returns 0 when every check passed, 1 when one failed.
    `gpx_path`: a GPS route file for the map checks (without it only the empty map is checked). `screen`: the virtual screen that the windows (and so the
    screenshots) are fitted to, as "2560x1440" or "1366x768@1.5" (default: the environment variable GAZEWAKE_QT_SCREEN, else appearance.SELFTEST_SCREEN, a big
    one, because the self test opens windows of 1480 x 940); ignored when the caller gives its own `app` (the screen of that process was chosen already).
    `settings_path`: a settings file for the self test to write, which must not be there yet: when something of that name is there (a file, a folder), nothing
    is written, the reason is printed and 2 is returned. Without it the self test uses its own file, selftest-settings.ini in `out_dir`, which it removes and
    makes anew."""
    named = Path(settings_path) if settings_path else None                    # as it will be used: a Path drops a separator at the end of a name
    if named is not None and os.path.lexists(named):                          # a file that the person named is never deleted or changed
        print(f"--settings: {settings_path} is there already. The self test never deletes or changes a settings file that you name. "
              "Name a file that is not there yet, or leave out --settings (the self test then makes its own file in its output folder).", file=sys.stderr)
        return 2
    from . import appearance
    if app is None:
        appearance.prepare_offscreen(appearance.selftest_screen(screen))                                    # the self test names its screen itself
    import array
    import math
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QToolTip

    from . import data, icons, theme
    from .controller import Controller
    from .scale import TrackData
    from .window import LayoutSettings, MainWindow

    out = Path(out_dir)
    shot_dir = out / "shots"
    shot_dir.mkdir(parents=True, exist_ok=True)
    rep = Report(log)
    app = app or appearance.make_app()
    app.setQuitOnLastWindowClosed(False)
    if named is not None:
        settings_path = named                                                 # not there yet (see above)
    else:
        settings_path = out / "selftest-settings.ini"                         # the self test's own file: made anew
        if settings_path.exists():
            settings_path.unlink()
    tm = appearance.ThemeManager(app, "light")
    rec = data.load(zip_path)
    log(f"recording: {rec.n_frames} frames, {rec.duration_ms / 1000:.1f} s, {rec.width}x{rec.height}, {len(rec.tracks)} tracks, "
        f"{len(rec.fixations.t0_ms)} fixations, {len(rec.saccades.t0_ms)} saccades, {len(rec.blinks.t0_ms)} blinks")
    win = MainWindow(rec, tm, settings_path=settings_path, player_kind=player_kind, marks_dir=out / "marks")        # the hand marks of the self test go into the output folder
    win.setAnimated(False)
    win.show()
    ctl: Controller = win.ctl
    pump(app, lambda: ctl.current is not None)
    pump(app, None, 0.3)

    def shot(name: str, windows=None, desktop: str | None = None) -> None:
        if not shots:
            return
        path = shot_dir / name
        wins = windows if windows is not None else [win]
        if len(wins) == 1:
            ok = wins[0].grab().save(str(path))
        else:
            ok = composite(app, wins, path, desktop or ("#20252d" if tm.name == "dark" else "#c4cad4"))
        name_out = str(path).replace("\\", "/")
        if ok and name_out not in rep.shots:
            rep.shots.append(name_out)

    def at(frac: float) -> float:
        """A time between two frames at a fraction of the recording (so 'the latest frame not later than the time' is tested, not only exact frame times)."""
        k = max(1, min(rec.n_frames - 2, int(frac * rec.n_frames)))
        return float(rec.frame_ms[k]) + 0.4 * float(rec.frame_ms[k + 1] - rec.frame_ms[k])

    # ------------------------------------------------------------------------------------------------------------ 1. the frame on screen is the frame of the table
    log("1. the picture on screen is the frame of the table for the playhead time")
    ok_all, detail = True, []
    for frac in (0.04, 0.31, 0.62, 0.97):
        t = at(frac)
        want = rec.frame_index_at(t)
        ctl.seek_time(t)
        pump(app, lambda: ctl.frame_index == want)
        got = win.video_view.frame_index
        shown_ms = win.video_view.time_ms
        ok = got == want and ctl.frame_index == want and abs(shown_ms - rec.frame_ms[want]) < 1e-6 and abs(ctl.playhead_ms - t) < 1e-9 and \
            win.playback.frame_label.text().startswith(f"frame {want:,}")
        ok_all &= ok
        detail.append(f"t={t:.1f}ms -> {got}/{want}")
    rep.check("the displayed frame index equals the frame table for the playhead time (4 times, between frames)", ok_all, "; ".join(detail))
    # pixels against an independent decode (a frame near the start keeps the sequential decode short)
    k = min(rec.n_frames - 1, 60)
    ctl.seek_frame(k)
    pump(app, lambda: ctl.frame_index == k)
    kind = getattr(ctl.player, "kind", "other")
    log(f"   video player: {kind}")
    oracle = _independent_frame(rec, k)
    if oracle is None:
        log("   (PyAV is not installed: the picture is not compared with an independent decode)")
    else:
        mine = _image_bytes(ctl.current[1])
        if kind == "pyav":
            same, how = mine == oracle, "equals"
        else:                                                           # Qt converts the colours by its own path: close, not byte for byte
            diff = sum(abs(a - b) for a, b in zip(mine[::97], oracle[::97])) / max(1, len(mine[::97]))
            same, how = len(mine) == len(oracle) and diff < 12.0, f"is within {diff:.1f} of 255 (mean) of"
        rep.check(f"the picture of frame {k} {how} an independent sequential decode of that frame", same)

    # ------------------------------------------------------------------------------------------------------------ 2. one decoder, many views
    log("2. two windows on one decoder")
    shot("01_light_default.png")
    d2 = win.show_second_video_dock()
    win2 = win.new_video_window()
    pump(app, None, 0.3)
    views = win.video_views()
    converted0, emitted0 = ctl.player.core.stats.converted, ctl.player.emitted
    t = at(0.5)
    want = rec.frame_index_at(t)
    ctl.seek_time(t)
    pump(app, lambda: all(v.frame_index == want for v in views))
    converted, emitted = ctl.player.core.stats.converted - converted0, ctl.player.emitted - emitted0
    keys = {v.image.cacheKey() for v in views if v.image is not None}
    workers = player_threads(ctl.player)
    rep.check("the second dock and the second window show the same frame as the first view", all(v.frame_index == want for v in views),
              f"{len(views)} views, frame {want}")
    rep.check("they share one picture object (no second decode or copy)", len(keys) == 1, f"{len(keys)} distinct picture objects")
    rep.check("one decoder: one worker thread, one picture handed out for the seek (whatever the number of views)",
              len(workers) == 1 and emitted == 1 and (converted == 1 or kind != "pyav"), f"{len(workers)} threads, {emitted} pictures, {converted} conversions")
    rep.check("the second window is a separate top-level window", win2.isWindow() and win2.isVisible() and win2.parent() is None)
    rep.check("the second dock is floating (its own top-level window)", d2.isFloating() and d2.isWindow())
    pump(app, None, 0.2)
    shot("05_light_two_windows.png", [win, d2, win2])
    tm.set_choice("dark")
    pump(app, None, 0.2)
    shot("06_dark_two_windows.png", [win, d2, win2])
    win2.close()
    pump(app, None, 0.1)
    win.docks["video2"].setFloating(False)
    win.docks["video2"].hide()
    pump(app, None, 0.1)
    tm.set_choice("light")

    # ------------------------------------------------------------------------------------------------------------ 3. docking
    log("3. docking: float, tab, save and restore")
    vd = win.docks["video"]
    before = vd.isWindow()
    vd.setFloating(True)
    vd.resize(560, 440)
    vd.move(QPoint(120, 140))                                            # the headless screen is 800 x 800: a floating panel outside it is moved back by Qt
    pump(app, lambda: vd.isFloating())
    pump(app, None, 0.3)
    rep.check("floating a dock makes it a separate top-level window", (not before) and vd.isFloating() and vd.isWindow() and vd.isVisible(), f"was window: {before}")
    shot("03_light_video_floating.png", [win, vd])
    vd.setFloating(False)
    pump(app, None, 0.2)
    rep.check("docking it again makes it a child of the main window", (not vd.isFloating()) and (not vd.isWindow()) and vd.parent() is win)
    mp = win.docks["map"]                                                # drag a panel's title bar with real mouse events: it floats
    bar = mp.titleBarWidget()
    start = QPoint(40, 12)
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for i in range(1, 12):
        QTest.mouseMove(bar, start + QPoint(i * 12, i * 12))
        app.processEvents()
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(140, 140))
    pump(app, lambda: mp.isFloating(), 1.0)
    rep.check("dragging a panel's title bar pulls it out of the window as its own top-level window", mp.isFloating() and mp.isWindow())
    bar.float_btn.click()                                                # the undock button on the bar puts it back
    pump(app, lambda: not mp.isFloating(), 1.0)
    sg = win.docks["signals"]
    QTest.mouseDClick(sg.titleBarWidget(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(40, 12))
    pump(app, lambda: sg.isFloating(), 1.0)
    rep.check("a double click on the title bar floats the panel, the float button docks it again", sg.isFloating() and sg.isWindow())
    sg.titleBarWidget().float_btn.click()
    pump(app, lambda: not sg.isFloating(), 1.0)
    rep.check("the panels are docked again after the button", (not mp.isFloating()) and (not sg.isFloating()) and mp.parent() is win and sg.parent() is win)
    win.tabifyDockWidget(win.docks["signals"], win.docks["map"])
    win.docks["signals"].raise_()
    pump(app, None, 0.3)
    tabbed = sorted(x.objectName() for x in win.tabifiedDockWidgets(win.docks["signals"]))
    rep.check("tabifying puts two panels into one tab group (the Marks panel is a tab beside the signals list from the start)", tabbed == ["dock_map", "dock_marks"], str(tabbed))
    tm.set_choice("dark")
    pump(app, None, 0.3)
    shot("04_dark_tabbed.png")
    # an arrangement that differs from the default: map tabbed with signals, the timeline floating
    win.docks["timeline"].setFloating(True)
    win.docks["timeline"].resize(700, 300)
    win.docks["timeline"].move(40, 360)
    pump(app, None, 0.3)
    snap1 = win.layout_snapshot()
    state1 = bytes(win.save_layout())
    win.apply_default_layout()
    pump(app, None, 0.3)
    snap_default = win.layout_snapshot()
    differs = snap_default != snap1
    ok_restore = win.restore_layout()
    pump(app, None, 0.3)
    snap2 = win.layout_snapshot()
    state2 = bytes(win.saveState(1))
    rep.check("the arrangement before saveState and after restoreState is the same", differs and ok_restore and snap1 == snap2,
              f"saved layout differs from default: {differs}; equal after restore: {snap1 == snap2}")
    rep.check("the saved state bytes are reproduced by saveState after restoreState", state1 == state2, f"{len(state1)} bytes")
    loaded = LayoutSettings(settings_path).load_layout()
    rep.check("the layout was written to the local settings file and reads back", loaded is not None and bytes(loaded[0]) == state1, str(settings_path).replace("\\", "/"))
    win.reset_layout()
    pump(app, None, 0.3)
    rep.check("Reset layout brings the default arrangement back", win.layout_snapshot() == snap_default)

    # ------------------------------------------------------------------------------------------------------------ 4. theme
    log("4. theme")
    shots_pixels = {}
    for choice in ("light", "dark"):
        tm.set_choice(choice)
        pump(app, None, 0.25)
        shots_pixels[choice] = (tm.stylesheet, app.palette().color(app.palette().ColorRole.Window).name(), win.timeline.grab().toImage().pixelColor(300, 20).name())
    rep.check("switching the theme changes the style sheet", shots_pixels["light"][0] != shots_pixels["dark"][0])
    rep.check("switching the theme changes the palette and the custom painted pixels", shots_pixels["light"][1:] != shots_pixels["dark"][1:], f"{shots_pixels['light'][1:]} -> {shots_pixels['dark'][1:]}")
    tm.set_choice("system")
    rep.check("'Follow the system' resolves to a theme (light where the platform cannot tell)", tm.name in ("light", "dark") and tm.choice == "system", tm.name)
    tm.set_choice("light")
    pump(app, None, 0.3)
    shot("01_light_default.png")
    tm.set_choice("dark")
    pump(app, None, 0.3)
    shot("02_dark_default.png")

    # ------------------------------------------------------------------------------------------------------------ 5. keys
    log("5. keyboard")
    win.activateWindow()                                                 # a shortcut needs an active window (closing the other windows left none)
    win.raise_()
    pump(app, lambda: QApplication.activeWindow() is win, 1.0)
    ctl.seek_frame(100)
    pump(app, lambda: ctl.frame_index == 100)
    QTest.keyClick(win, Qt.Key.Key_Right)
    pump(app, lambda: ctl.frame_index == 101)
    QTest.keyClick(win, Qt.Key.Key_Left)
    QTest.keyClick(win, Qt.Key.Key_Left)
    pump(app, lambda: ctl.frame_index == 99)
    rep.check("Right and Left step one frame each (101, then 99)", ctl.frame_index == 99 and ctl.target_index == 99, f"frame {ctl.frame_index}")
    ms0 = ctl.playhead_ms
    QTest.keyClick(win, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    pump(app, lambda: ctl.frame_index == rec.frame_index_at(ms0 + 1000.0))
    rep.check("Shift+Right goes one second forward", abs(ctl.playhead_ms - (ms0 + 1000.0)) < 1e-6 and ctl.frame_index == rec.frame_index_at(ms0 + 1000.0))
    f0 = ctl.frame_index
    QTest.keyClick(win, Qt.Key.Key_Space)
    pump(app, lambda: ctl.playing and ctl.frame_index > f0 + 4, 4.0)
    playing_ok = ctl.playing and ctl.frame_index > f0 + 4
    QTest.keyClick(win, Qt.Key.Key_Space)
    pump(app, lambda: not ctl.playing)
    pump(app, None, 0.25)
    frozen = ctl.frame_index
    pump(app, None, 0.25)
    rep.check("Space plays, then pauses (nothing arrives after the pause)", playing_ok and (not ctl.playing) and ctl.frame_index == frozen, f"{f0} -> {frozen}")
    d2 = win.show_second_video_dock()
    w3 = win.new_video_window()
    pump(app, None, 0.2)
    idx = ctl.frame_index
    QTest.keyClick(w3, Qt.Key.Key_Right)
    pump(app, lambda: ctl.frame_index == idx + 1)
    ok_w = ctl.frame_index == idx + 1
    QTest.keyClick(d2, Qt.Key.Key_Left)
    pump(app, lambda: ctl.frame_index == idx)
    rep.check("the keys also work in a second window and in a floating panel", ok_w and ctl.frame_index == idx)
    w3.close()
    d2.setFloating(False)
    d2.hide()
    pump(app, None, 0.1)

    # ------------------------------------------------------------------------------------------------------------ 6. the timeline
    log("6. timeline gestures")
    tl = win.timeline
    tl.reset_view()
    pump(app, None, 0.1)
    x = int(tl.x_at(rec.duration_ms * 0.4))
    y = 150
    QTest.mouseClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
    want_ms = tl.time_at(x)
    pump(app, lambda: ctl.frame_index == rec.frame_index_at(want_ms))
    rep.check("a click on the timeline moves the playhead and the video to that time", abs(ctl.playhead_ms - want_ms) < 1.0 and ctl.frame_index == rec.frame_index_at(want_ms),
              f"{ctl.playhead_ms:.1f} ms, frame {ctl.frame_index}")
    QTest.mousePress(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
    for dx in range(0, 160, 20):
        QTest.mouseMove(tl, QPoint(x + dx, y))
    x_end = x + 140
    QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x_end, y))
    pump(app, lambda: ctl.frame_index == rec.frame_index_at(tl.time_at(x_end)))
    rep.check("dragging scrubs: the playhead follows the pointer", abs(ctl.playhead_ms - tl.time_at(x_end)) < 1.0, f"{ctl.playhead_ms:.1f} vs {tl.time_at(x_end):.1f} ms")
    anchor_x = x_end
    anchor_ms = tl.time_at(anchor_x)
    span0 = tl.v1 - tl.v0
    ev = QWheelEvent(QPointF(anchor_x, y), QPointF(tl.mapToGlobal(QPoint(anchor_x, y))), QPoint(0, 0), QPoint(0, 240), Qt.MouseButton.NoButton,
                     Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(tl, ev)
    pump(app, None, 0.1)
    rep.check("the wheel zooms about the pointer (the time under it stays put)", (tl.v1 - tl.v0) < span0 * 0.7 and abs(tl.time_at(anchor_x) - anchor_ms) < (tl.v1 - tl.v0) / tl.plot_w() * 1.5,
              f"span {span0:.0f} -> {tl.v1 - tl.v0:.0f} ms")
    shot("09_timeline_zoomed.png")
    a0, span1 = tl.v0, tl.v1 - tl.v0
    QTest.mousePress(tl, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(400, y))
    QTest.mouseMove(tl, QPoint(500, y))
    QTest.mouseRelease(tl, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(500, y))
    rep.check("a middle-button drag pans the view (the span stays)", tl.v0 < a0 and abs((tl.v1 - tl.v0) - span1) < 1e-6, f"{a0:.0f} -> {tl.v0:.0f} ms")
    QTest.mouseDClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
    rep.check("a double click shows the whole recording again", tl.v0 == 0.0 and abs(tl.v1 - ctl.duration_ms) < 1e-6)
    rows_before = len(tl.rows())
    layers_before = tl.layers_built
    row = win.signals_panel.rows["sig_imu_roll"]
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    pump(app, None, 0.1)
    tl.grab()
    rep.check("a check box in the signals list shows a track in the timeline", ctl.is_visible("sig_imu_roll") and len(tl.rows()) == rows_before + 1 and tl.layers_built > layers_before,
              f"{rows_before} -> {len(tl.rows())} rows")
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    pump(app, None, 0.1)
    rep.check("and unchecking hides it again", (not ctl.is_visible("sig_imu_roll")) and len(tl.rows()) == rows_before)

    # ------------------------------------------------------------------------------------------------------------ 7. speed
    log("7. measurements")
    nums = rep.numbers
    t0 = time.perf_counter()
    tl.v0, tl.v1 = 0.0, rec.duration_ms
    tl.invalidate_layer()
    tl.grab()
    nums["timeline_layer_build_ms_full_recording"] = round(tl.last_layer_ms, 2)
    for _ in range(40):
        tl.update()
        tl.repaint()
    nums["timeline_repaint_ms_with_cached_layer_last"] = round(tl.last_paint_ms, 3)
    from .timeline import draw_track
    n = 200 * 60 * 30
    t_a = time.perf_counter()
    syn = TrackData("syn", "Synthetic", "u", "Test", array.array("d", (i * 5.0 for i in range(n))), array.array("d", (math.sin(i / 380.0) + 0.3 * math.sin(i / 17.0) for i in range(n))))
    nums["synthetic_30min_200Hz_samples"] = n
    nums["synthetic_track_build_ms"] = round((time.perf_counter() - t_a) * 1000.0, 1)
    pm = QPixmap(1200, 140)
    for label, (v0, v1) in (("full_30min", (0.0, n * 5.0)), ("zoom_60s", (600_000.0, 660_000.0)), ("zoom_2s", (600_000.0, 602_000.0))):
        pm.fill(QColor("#101820"))
        p = QPainter(pm)
        ts = []
        for _ in range(5):
            a = time.perf_counter()
            mode, pts = draw_track(p, syn, 0.0, 0.0, 1200.0, 140.0, v0, v1, QColor("#3ccad6"))
            ts.append((time.perf_counter() - a) * 1000.0)
        p.end()
        nums[f"draw_track_ms_{label}"] = round(min(ts), 2)
        nums[f"draw_track_mode_{label}"] = f"{mode}, {pts} points"
    rep.check("a 30-minute 200 Hz track (360000 samples) is drawn in under 400 ms at any zoom (about 70 ms on a quiet machine)",
              all(nums[f"draw_track_ms_{k}"] < 400 for k in ("full_30min", "zoom_60s", "zoom_2s")),
              ", ".join(f"{k} {nums['draw_track_ms_' + k]} ms" for k in ("full_30min", "zoom_60s", "zoom_2s")))
    rep.check("a new video frame repaints the timeline from its cached picture in under 10 ms", nums["timeline_repaint_ms_with_cached_layer_last"] < 10.0,
              f"{nums['timeline_repaint_ms_with_cached_layer_last']} ms")

    # painting a Neon-sized picture (1600 x 1200) into the video view: the cost of every new frame in every view
    big = QImage(1600, 1200, QImage.Format.Format_RGB888)
    big.fill(QColor("#4a5d78"))
    view = win.video_view
    view.set_frame(0, big, 0.0)
    paint_ms = []
    for _ in range(30):
        a = time.perf_counter()
        view.repaint()
        paint_ms.append((time.perf_counter() - a) * 1000.0)
    paint_ms.sort()
    nums["video_view_paint_ms_1600x1200_median"] = round(paint_ms[len(paint_ms) // 2], 2)
    nums["video_view_paint_ms_1600x1200_worst"] = round(paint_ms[-1], 2)
    nums["video_view_size_px"] = f"{view.width()}x{view.height()}"
    rep.check("painting a 1600 x 1200 picture into the video view takes under 40 ms (one view, headless)", nums["video_view_paint_ms_1600x1200_median"] < 40.0,
              f"median {nums['video_view_paint_ms_1600x1200_median']} ms, worst {nums['video_view_paint_ms_1600x1200_worst']} ms at {nums['video_view_size_px']}")

    # playing for a while with every view open
    d2 = win.show_second_video_dock()
    w4 = win.new_video_window()
    pump(app, None, 0.3)
    ctl.seek_frame(10)
    pump(app, lambda: ctl.frame_index == 10)
    from PySide6.QtCore import QEventLoop, QTimer
    got: list = []
    ctl.frameShown.connect(lambda i, img, ms: got.append((i, time.perf_counter())))
    gaps = {"worst": 0.0, "last": time.perf_counter()}

    def beat() -> None:                                                # the gap between two ticks of a 4 ms timer: how long the GUI loop was away
        now = time.perf_counter()
        gaps["worst"] = max(gaps["worst"], now - gaps["last"])
        gaps["last"] = now
    ticker, clock_loop = QTimer(), QEventLoop()
    ticker.setInterval(4)
    ticker.timeout.connect(beat)
    ticker.start()
    QTimer.singleShot(2500, clock_loop.quit)
    ctl.play()
    clock_loop.exec()
    ticker.stop()
    worst_gap = gaps["worst"]
    ctl.pause()
    pump(app, lambda: not ctl.playing)
    order_ok = all(b[0] >= a[0] for a, b in zip(got, got[1:]))             # equal: the picture that is sent once more when playing stops
    span_ms = (got[-1][1] - got[0][1]) * 1000.0 if len(got) > 1 else 0.0
    fps = (len(got) - 1) / (span_ms / 1000.0) if span_ms > 0 else 0.0
    nums["playback_2p5s_frames_shown"] = len(got)
    nums["playback_frames_per_second_shown"] = round(fps, 1)
    dropped = getattr(ctl.player, "dropped", 0)
    nums["playback_pictures_dropped_by_gui_lag"] = dropped
    nums["playback_longest_gui_loop_gap_ms"] = round(worst_gap * 1000.0, 1)
    nums["playback_timeline_last_repaint_ms"] = round(win.timeline.last_paint_ms, 3)
    rep.check("playing 2.5 s with 4 views open: pictures arrive in order and the GUI loop never stalls over 400 ms", order_ok and worst_gap < 0.4 and len(got) > 20,
              f"{len(got)} frames, {fps:.1f} per second, longest gap {worst_gap * 1000:.1f} ms, dropped {dropped}")
    w4.close()
    d2.setFloating(False)
    d2.hide()

    # ------------------------------------------------------------------------------------------------------------ 7m. the map
    log("7m. the map")
    mpanel, mv = win.map_panel, win.map_panel.view
    tm.set_choice("light")
    pump(app, None, 0.2)
    if rec.route is None and gpx_path is None:
        rep.check("without a GPS route the map says so in a plain sentence and offers the button that opens one",
                  mpanel.stack.currentWidget() is mpanel.empty and "No GPS route" in mpanel.empty.title.text() and mpanel.empty.open_btn.text().startswith("Open GPS route"),
                  mpanel.empty.title.text())
        shot("11_light_map_empty.png")
    else:
        if rec.route is None:
            win.open_gpx(gpx_path)
            pump(app, lambda: not mpanel.busy, 20.0)
        rep.check("the GPS file is read on a worker thread and the route is on the map", (not mpanel.busy) and rec.route is not None and mpanel.stack.currentWidget() is mv,
                  mpanel.status.text() or rec.route_note)
        speedy = rec.route is not None and mv.marker_shown and any(v == v for v in rec.route.speed_ms)
        rep.check("the speed of the phone is a signal of the list and of the controller when the route has one (the file is read after the window is up)",
                  ("gps_speed_1hz" in win.signals_panel.rows) == speedy and any(t.id == "gps_speed_1hz" for t in ctl.tracks) == speedy, f"speed signal expected: {speedy}")
        clean = mv.clean
        if clean is not None:
            def near(c1, c2, tol=14):
                return abs(c1.red() - c2.red()) <= tol and abs(c1.green() - c2.green()) <= tol and abs(c1.blue() - c2.blue()) <= tol
            inside = [i for i in range(clean.n) if 0.0 <= clean.t[i] <= ctl.duration_ms]
            k = inside[len(inside) // 2] if inside else clean.n // 2
            ctl.seek_time(0.0)
            pump(app, None, 0.1)
            for choice in ("light", "dark"):
                tm.set_choice(choice)
                pump(app, None, 0.15)
                mv.set_option(grid=False)
                img = mv.grab().toImage()
                from . import route_geometry as rg_
                route_colour = QColor(rg_.PALETTE[choice]["route"])
                p0 = mv.px_of_fix(k)
                seen = [QColor(img.pixel(int(round(p0.x() + dx)), int(round(p0.y() + dy)))) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if 0 <= p0.x() + dx < img.width() and 0 <= p0.y() + dy < img.height()]
                rep.check(f"the route is painted in the {choice} theme (route colour under a fix; background is the panel colour)",
                          any(near(c, route_colour) for c in seen) and not near(QColor(tm.tokens.panel), route_colour), f"{p0.x():.0f},{p0.y():.0f}")
                mv.set_option(grid=True)
                shot(f"11_{choice}_map.png")
            tm.set_choice("light")
            pump(app, None, 0.15)
            QTest.mouseClick(mv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, mv.px_of_fix(k).toPoint())
            pump(app, lambda: abs(ctl.playhead_ms - clean.t[k]) < 1e-6)
            rep.check("a click on the route seeks to the time of the nearest fix", abs(ctl.playhead_ms - clean.t[k]) < 1e-6, f"{ctl.playhead_ms:.1f} vs {clean.t[k]:.1f} ms")
            mid = (clean.t[k] + clean.t[k + 1]) / 2.0 if k + 1 < clean.n else clean.t[k]
            ctl.seek_time(mid)
            pump(app, None, 0.1)
            a, b, m = mv.px_of_fix(k), mv.px_of_fix(min(k + 1, clean.n - 1)), mv.marker_px()
            rep.check("the marker follows the clock: half way between two fixes it is half way between them", abs(m[0] - (a.x() + b.x()) / 2) < 0.6 and abs(m[1] - (a.y() + b.y()) / 2) < 0.6,
                      f"{m[0]:.1f},{m[1]:.1f}")
            QTest.mouseMove(mv, mv.px_of_fix(k).toPoint())
            pump(app, None, 0.1)
            rep.check("hovering the route marks the fix and has its time to tell", mv.hover == k and bool(mv.tooltip_for(k)), mv.tooltip_for(k))
            scale0 = mv.view.scale
            cx = int(mv.width() / 2)
            wheel = QWheelEvent(QPointF(cx, 100), QPointF(mv.mapToGlobal(QPoint(cx, 100))), QPoint(0, 0), QPoint(0, 240), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(mv, wheel)
            pump(app, None, 0.1)
            zoomed = mv.view.scale > scale0 * 1.4
            QTest.mouseDClick(mv, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(3, 3))
            pump(app, None, 0.1)
            rep.check("the wheel zooms the map and a double click shows the whole route again", zoomed and abs(mv.view.scale - scale0) < 1e-9, f"{scale0:.4f} -> {mv.view.scale:.4f}")
            for choice in ("dark", "light"):
                tm.set_choice(choice)
                pump(app, None, 0.15)
                shot(f"12_{choice}_map_in_window.png")
    tm.set_choice("light")

    # ------------------------------------------------------------------------------------------------------------ 7b. the hand marks
    log("7b. the hand marks")
    check_marks(rep, win, app, shot_dir, shots=shots, log=log)
    tm.set_choice("light")

    # ------------------------------------------------------------------------------------------------------------ 8. states for the screenshots
    log("8. screenshots")
    for choice in ("light", "dark"):
        tm.set_choice(choice)
        win.reset_layout()
        pump(app, None, 0.3)
        ctl.seek_time(at(0.34))
        pump(app, lambda: ctl.frame_index == rec.frame_index_at(at(0.34)))
        QTest.mouseMove(win.signals_panel.rows["sig_imu_gyro_y"], QPoint(60, 14))           # a hovered row of the list (the checked rows are the shown tracks)
        pump(app, None, 0.25)
        shot(f"07_{choice}_hover_list_row.png")
        QTest.mouseMove(tl, QPoint(int(tl.x_at(rec.duration_ms * 0.66)), 140))             # the timeline's hairline and time flag
        pump(app, None, 0.25)
        shot(f"07b_{choice}_hover_timeline.png")
        QTest.mouseMove(win.playback.fwd_btn, QPoint(14, 14))                              # a hovered tool button
        pump(app, None, 0.25)
        shot(f"07c_{choice}_hover_button.png")
        win.menu_view.popup(win.mapToGlobal(QPoint(70, 28)))
        pump(app, None, 0.3)
        if shots:
            win.menu_view.grab().save(str(shot_dir / f"08_{choice}_view_menu.png"))
            rep.shots.append(str(shot_dir / f"08_{choice}_view_menu.png").replace("\\", "/"))
        win.menu_view.hide()
        win.menu_theme.popup(win.mapToGlobal(QPoint(250, 28)))
        pump(app, None, 0.3)
        if shots:
            win.menu_theme.grab().save(str(shot_dir / f"08b_{choice}_theme_menu.png"))
        win.menu_theme.hide()
        QToolTip.showText(win.mapToGlobal(QPoint(900, 880)), "Play at 2 times the speed", win.playback)
        pump(app, None, 0.2)
        for w in app.topLevelWidgets():
            if w.metaObject().className() == "QTipLabel" and w.isVisible() and shots:
                w.grab().save(str(shot_dir / f"08c_{choice}_tooltip.png"))
        QToolTip.hideText()
        sheet_dir = shot_dir / f"10_{choice}_icons.png"
        if shots:
            names = sorted(icons.PATHS)
            img = QImage(len(names) * 64 + 16, 3 * 56 + 16, QImage.Format.Format_RGB32)
            img.fill(QColor(tm.tokens.panel))
            p = QPainter(img)
            for i, name in enumerate(names):
                for j, size in enumerate((16, 24, 40)):
                    p.drawPixmap(16 + i * 64, 8 + j * 56, icons.render_pixmap(name, size, dpr=1.0))
            p.end()
            img.save(str(sheet_dir))

    # ------------------------------------------------------------------------------------------------------------ done
    win.close()
    pump(app, None, 0.2)
    rep.check("closing the window stops the decoder thread", not player_threads(ctl.player))
    rep.numbers["shots"] = rep.shots
    result = {"zip": str(zip_path).replace("\\", "/"), "checks": rep.checks, "numbers": rep.numbers, "failed": [c["name"] for c in rep.failed]}
    (out / "selftest.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    log(f"{len(rep.checks) - len(rep.failed)} of {len(rep.checks)} checks passed; {len(rep.shots)} screenshots in {str(shot_dir).replace(chr(92), '/')}")
    return 0 if not rep.failed else 1


if __name__ == "__main__":                                              # pragma: no cover
    sys.exit("run it as: python -m gazewake_qt --zip FILE --selftest --out-dir FOLDER")
