"""Tests of the hand marks of the Qt prototype: the model (gazewake_qt/marks.py), the Marks panel and the actions (marks_panel.py), the rows of marks on the timeline
(timeline.py), the window wiring (window.py) and the saved time shifts of data.py. Everything here is made up (tests/synthetic.py); no real recording is involved, and
every test writes its marks files into a throw-away folder (GAZEWAKE_HOME and the folders given to the stores are temporary: nothing touches %LOCALAPPDATA%\\GazeWake).

What is proved, and how:
  * TIME ORIGIN: the recording's start, length and frame times are the ones the web server sends (server.Registry + default_session_factory, no HTTP), the saved time shifts
    are applied by data.load as the web server does it, and a mark made at the video position X is in the CSV at floor(X) milliseconds and on frame_index_at(X).
  * THE SAME FILE AS THE BROWSER VIEWER: the file a MarkStore saves is read back by the shipped AnnotationStore, by the real server code (gazewake.server in a thread, plain HTTP
    on 127.0.0.1, no browser) and the CSV is the shipped to_csv; what the server's PUT saves is taken over by the store.
  * NOTHING IS LOST: two stores on one folder never overwrite each other (the shipped stamp check), a failing disk leaves the marks in memory with a plain sentence, marks
    made by the stimulus part ("stim-") go back into the file as they were read and cannot be changed here. Two stores in two PROCESSES that save in the same few milliseconds
    lose no mark either (the save lock of annotations.py; the same test fails without it). A label typed into the form and not confirmed is in the file when the window closes
    and when the application ends. A drag that is under way when the file changes is given up and leaves no unsaved mark; a merge says that the undo steps are gone.
  * THE CLOCK ZONE: the CSV of the Qt window and the browser viewer's "Save notes" are the same bytes in the browser viewer's default zone and in UTC; --tz, the fallback to
    UTC with one sentence on a PC without time zone rules, the plain error for an unknown zone (exit code 2), and the folder and zone that the loader is given.
  * THE WINDOW: keys, list, form, timeline rows with the mouse, both themes. Everything runs offscreen, in this process, on widgets that are never shown on a real screen;
    mouse events are made here and sent to the widget (nothing touches the pointer of the PC). Waits are on conditions with a timeout that only bounds a failure; no test sleeps.

Which tests run depends on what is installed, so the normal standard-library suite stays green: the tests of the time origin and the saved shifts need only the standard
library; the rest needs PySide6 and is skipped without it.
Run (default Python, the Qt tests skip):   python -I -B -X utf8 tests/test_qt_marks.py
Run (the virtual environment of the spike, everything):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_marks.py
"""
import csv
import datetime as dt
import io
import json
import math
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")             # before PySide6 is imported: no real screen is needed


def marks_worker(root: str, folder: str, key_source: str, name: str, gate: str) -> None:
    """The child of the two-programs test (a second Python process; no window, no recording, nothing else loaded): one MarkStore on the shared folder. It waits for
    'prep' (take over what the file holds now), 'go N' (arm, spin on the file gate/goN, add a mark, save it through the model's own way of saving, conflict rounds
    included) and 'quit', and answers with one line each."""
    sys.path.insert(0, root)
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    from gazewake_qt.marks import MarkStore
    app = QCoreApplication([])
    store = MarkStore(key_source, folder, duration_ms=60_000.0, debounce_ms=5, retry_ms=40)
    merges = [0]
    store.messageRaised.connect(lambda level, text: merges.__setitem__(0, merges[0] + 1) if "changed" in text else None)

    def say(text: str) -> None:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()

    def until(condition, seconds: float = 40.0) -> bool:
        end = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > end:
                return False
            loop = QEventLoop()
            QTimer.singleShot(2, loop.quit)
            loop.exec()
        return True

    for line in sys.stdin:
        cmd = line.split()
        if cmd[0] == "prep":
            store.refresh_from_disk()
            until(lambda: not store.dirty)
            say(f"ready {store.revision}")
        elif cmd[0] == "go":
            n = int(cmd[1])
            gofile = os.path.join(gate, f"go{n}")
            merges[0] = 0
            say("armed")
            end = time.monotonic() + 60.0
            while not os.path.exists(gofile):                     # no sleep: both children leave this loop within microseconds of each other
                if time.monotonic() > end:
                    sys.exit(3)
            store.add_point(1000.0 * n + (0.0 if name == "A" else 500.0), f"{name}{n}")
            store._debounce.stop()
            store._pump()                                         # the save starts now, on the model's worker thread, as it does a few hundred ms after a change in the window
            if not until(lambda: not store.dirty and store.state == "saved"):
                say(f"stuck {store.state_text}")
                sys.exit(4)
            say(f"done {merges[0]}")
        elif cmd[0] == "quit":
            break


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--marks-worker":
    marks_worker(sys.argv[2], *sys.argv[3:7])
    sys.exit(0)

try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import synthetic  # noqa: E402
with tempfile.TemporaryDirectory(prefix="gw_qt_marks_import_") as _home, mock.patch.dict(os.environ, {"GAZEWAKE_HOME": _home}):   # importing the web server reads features.txt in the program's own folder: an empty one
    from gazewake import alignment, annotations, library, server  # noqa: E402
from gazewake_qt import data  # noqa: E402

STATE: dict = {}
NS = 1_000_000_000
HOME_ENV = "GAZEWAKE_HOME"


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw_qt_marks_", ignore_cleanup_errors=True)
    STATE["tmp"] = tmp
    root = Path(tmp.name)
    STATE["old_home"] = os.environ.get(HOME_ENV)
    os.environ[HOME_ENV] = str(root / "home")                           # whatever a test forgets to name, it writes here
    info = synthetic.build_export_zip(root / "walk.zip", seconds=40, deflate=False)
    STATE["info"], STATE["zip"] = info, str(info["path"])
    rows = ["time_utc,HR [bpm],EDA (uS)"]                                 # a made-up 1 Hz signals file (the one kind of track that a saved time shift moves)
    for i in range(60):
        when = dt.datetime.fromtimestamp(info["start_ns"] // NS + i, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(f"{when},{60 + i % 10},0.5")
    wrist = root / "wrist.csv"
    wrist.write_bytes(("\r\n".join(rows) + "\r\n").encode("utf-8"))
    STATE["wrist"] = str(wrist)
    STATE["rec"] = data.load(STATE["zip"], annotations_dir=root / "empty_for_shifts")


def tearDownModule():
    if STATE.get("old_home") is None:
        os.environ.pop(HOME_ENV, None)
    else:
        os.environ[HOME_ENV] = STATE["old_home"]
    STATE["tmp"].cleanup()


_COUNTER = [0]


def new_folder(label: str = "ann") -> Path:
    """A folder name below the temporary folder of this run that does not exist yet (the store makes it when it first saves)."""
    _COUNTER[0] += 1
    return Path(STATE["tmp"].name) / f"{label}_{_COUNTER[0]}"


def key_of(rec) -> str:
    return annotations.store_key(server.store_key_source(rec.session))


def read_back(folder, rec=None) -> "annotations.AnnotationStore":
    """The file as the shipped store (the browser viewer's) reads it."""
    return annotations.AnnotationStore(folder, key_of(rec or STATE["rec"]))


def seed(folder, items, rec=None) -> int:
    """Write marks into the file the way the browser viewer does (the shipped store); returns the revision."""
    return read_back(folder, rec).replace(items, None)


def item(ident, t0, t1=None, label="", lane="Annotation", note="", created="2026-01-01T00:00:00.000Z"):
    return {"id": ident, "lane": lane, "label": label, "t0_ms": float(t0), "t1_ms": None if t1 is None else float(t1), "note": note, "created": created}


# ------------------------------------------------------------------------------------------------------------------------------ the time origin and the saved shifts
class TimeOriginAndShifts(unittest.TestCase):
    """data.load must put the recording and its tracks where the web server does: same start, same length, same frame times, the saved time shifts applied."""

    def web(self, folder, signals=()):
        entry = library.make_entry(STATE["zip"], label="walk", signals=tuple(signals))
        reg = server.Registry([entry], server.default_session_factory(tz="UTC", annotations_dir=folder), folder)
        return entry, reg

    def test_the_start_the_length_and_the_frame_times_are_the_ones_the_web_session_sends(self):
        folder = new_folder()
        entry, reg = self.web(folder)
        session = reg.session(entry.rid)
        rec = STATE["rec"]
        described = session.describe()
        self.assertEqual(described["t0_ns"], str(rec.start_ns))
        self.assertEqual(described["t0_iso"], rec.start_iso)
        self.assertEqual(described["duration_ms"], rec.duration_ms)
        world = session.world_json()
        self.assertEqual(int(world["start_ns"]), rec.start_ns)
        self.assertEqual(len(world["offsets_ns"]), rec.n_frames)
        for i in (0, 1, rec.n_frames // 2, rec.n_frames - 1):
            self.assertAlmostEqual(world["offsets_ns"][i] / 1e6, rec.frame_ms[i], places=6, msg=f"frame {i}")

    def load_pair(self, shifts):
        """(loaded without a shifts file, loaded with the shifts file that says `shifts`, the folder)."""
        folder = new_folder()
        plain = data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=new_folder("none"))
        alignment.AlignmentStore(folder, key_of(plain)).replace(shifts, None)
        return plain, data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=folder), folder

    def test_saved_shifts_move_the_imported_tracks_exactly_as_the_web_session_does_and_never_the_eye_tracker(self):
        plain, shifted, folder = self.load_pair({"imported: wrist": 5.0})
        entry, reg = self.web(folder, signals=[STATE["wrist"]])
        web_tracks = {t.id: t for t in reg.session(entry.rid).effective_tracks()}
        by_id = {t.id: t for t in plain.tracks}
        imported = [t for t in shifted.tracks if t.source == "imported: wrist"]
        self.assertEqual(len(imported), 2)
        for t in imported:
            self.assertEqual(len(t.t_ms), len(by_id[t.id].t_ms))
            for moved, was in zip(t.t_ms, by_id[t.id].t_ms):
                self.assertAlmostEqual(moved - 5000.0, was, places=6, msg=t.id)                  # moved by the saved 5 s
            self.assertEqual(list(t.t_ms), list(web_tracks[t.id].t_ms), t.id)                    # and at the places the web session has them
        for t in shifted.tracks:
            if t.source != "imported: wrist":
                self.assertEqual(list(t.t_ms), list(by_id[t.id].t_ms), f"{t.id} runs on the eye tracker's clock: no shift")
        self.assertTrue(any("shifted by +5 s" in n for n in shifted.notes), shifted.notes)
        self.assertEqual((shifted.start_ns, shifted.duration_ms, list(shifted.frame_ms)), (plain.start_ns, plain.duration_ms, list(plain.frame_ms)),
                         "the video clock, and so the time of every mark, does not move with a shift")

    def test_without_a_saved_file_nothing_moves_and_a_folder_that_does_not_exist_is_not_made(self):
        folder = new_folder("never_made")
        rec = data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=folder)
        base = {t.id: list(t.t_ms) for t in data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=new_folder("x")).tracks}
        self.assertEqual({t.id: list(t.t_ms) for t in rec.tracks}, base)
        self.assertFalse(folder.exists())

    def test_the_default_folder_is_the_one_of_the_browser_viewer_and_a_command_line_folder_replaces_it(self):
        plain = data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=new_folder("x"))
        default = annotations.default_folder()
        self.assertEqual(default, Path(os.environ[HOME_ENV]) / "annotations")
        alignment.AlignmentStore(default, key_of(plain)).replace({"imported: wrist": 2.0}, None)
        try:
            rec = data.load(STATE["zip"], signals=[STATE["wrist"]])
            self.assertAlmostEqual(next(t for t in rec.tracks if t.source == "imported: wrist").t_ms[0] - 2000.0, next(t for t in plain.tracks if t.source == "imported: wrist").t_ms[0], places=6)
            other = new_folder("elsewhere")
            data.set_annotations_dir(other)
            try:
                again = data.load(STATE["zip"], signals=[STATE["wrist"]])
            finally:
                data.set_annotations_dir(None)
            self.assertEqual(next(t for t in again.tracks if t.source == "imported: wrist").t_ms[0], next(t for t in plain.tracks if t.source == "imported: wrist").t_ms[0],
                             "a folder named on the command line is looked at instead of the default one")
        finally:
            (default / f"alignment_{key_of(plain)}.json").unlink(missing_ok=True)

    def test_a_recording_without_an_identifier_gets_no_shifts_and_one_plain_sentence(self):
        import types
        nameless = types.SimpleNamespace(neon=types.SimpleNamespace(store_key_source="", recording_id=""))
        notes = data.apply_saved_shifts(nameless, new_folder())
        self.assertEqual(len(notes), 1)
        self.assertIn("no identifier", notes[0])
        self.assertIn("none are applied", notes[0])

    def test_a_damaged_shifts_file_is_set_aside_with_a_note_and_the_recording_still_opens(self):
        folder = new_folder()
        folder.mkdir()
        key = key_of(STATE["rec"])
        (folder / f"alignment_{key}.json").write_bytes(b"{ this is not json")
        rec = data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=folder)
        self.assertTrue(any("could not be read" in n for n in rec.notes), rec.notes)
        self.assertTrue((folder / f"alignment_{key}.json.bad").exists())
        self.assertEqual(rec.n_frames, STATE["rec"].n_frames)


# ------------------------------------------------------------------------------------------------------------------------------ everything below needs PySide6
if HAVE_QT:
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QSettings, Qt, QTimer
    from PySide6.QtGui import QImage, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QToolTip

    import qt_long_helpers as helpers
    from gazewake_qt import appearance, selftest, theme
    from gazewake_qt.controller import Controller
    from gazewake_qt.marks import DEFAULT_PRESETS, MAX_CONFLICT_ROUNDS, UNDO_GONE_TEXT, MarkStore, check_item, is_generated, merge_lists, new_id, parse_time
    from gazewake_qt.marks_panel import READ_ONLY_TEXT, LabelsDialog, MarksActions, zone_sentence
    from gazewake_qt.timeline import MARK_ROW_H, MAX_MARK_ROWS, TimelineView
    from gazewake_qt.window import MainWindow

    def qt_app():
        appearance.prepare_offscreen(screen=appearance.SELFTEST_SCREEN)         # these windows open at 1480 x 940: a big virtual screen
        return appearance.make_app()

    def pump(condition=None, timeout: float = 5.0) -> bool:
        return selftest.pump(qt_app(), condition, timeout)

    class MarksCase(unittest.TestCase):
        """A fresh folder for each test and stores that are closed afterwards."""

        def setUp(self):
            self.app = qt_app()
            self.rec = STATE["rec"]
            self.folder = new_folder()
            self._stores = []
            self.said: list = []

        def tearDown(self):
            for s in self._stores:
                s.close(0.5)
            pump(None)

        def store(self, folder=None, **options) -> "MarkStore":
            options.setdefault("debounce_ms", 10)
            options.setdefault("retry_ms", 60)
            s = MarkStore.for_recording(self.rec, self.folder if folder is None else folder, **options)
            s.messageRaised.connect(lambda level, text: self.said.append((level, text)))
            self._stores.append(s)
            return s

        def settled(self, s, timeout: float = 5.0):
            self.assertTrue(pump(lambda: s.state == "saved" and not s.dirty, timeout), f"{s.state}: {s.state_text}")

        def last_message(self) -> str:
            return self.said[-1][1] if self.said else ""

    # ------------------------------------------------------------------------------------------------------------------------ the model
    class ModelTests(MarksCase):
        def test_a_new_store_is_empty_says_saved_and_makes_no_folder_until_there_is_something_to_save(self):
            s = self.store()
            pump(None)
            self.assertTrue(s.enabled)
            self.assertEqual((s.count, s.state, s.state_text), (0, "saved", "Saved"))
            self.assertFalse(s.dirty or s._debounce.isActive() or s._retry.isActive(), "nothing is waiting to be saved")
            self.assertFalse(self.folder.exists())
            self.assertEqual(s.path, self.folder / f"annotations_{key_of(self.rec)}.json")
            self.assertEqual(s.file_note, f"Notes are saved in {self.folder}")

        def test_points_and_stretches_are_sorted_by_time_and_have_the_ids_and_times_of_the_browser_viewer(self):
            s = self.store()
            b = s.add_span(5000, 8000, "Crossing")
            a = s.add_point(1234.567, "Sun")
            self.assertEqual([m["id"] for m in s.items()], [a["id"], b["id"]])
            for m in (a, b):
                self.assertTrue(m["id"].startswith("a") and len(m["id"]) <= 40 and not is_generated(m), m["id"])
                self.assertEqual((m["lane"], m["note"]), ("Annotation", ""))
                self.assertRegex(m["created"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
            self.assertEqual((a["t0_ms"], a["t1_ms"]), (1234.567, None))
            self.assertEqual((b["t0_ms"], b["t1_ms"]), (5000.0, 8000.0))
            self.assertEqual(len({new_id() for _ in range(50)}), 50)

        def test_times_are_kept_inside_the_recording_and_the_start_comes_before_the_end(self):
            s = self.store()
            d = self.rec.duration_ms
            self.assertEqual(s.add_point(-50)["t0_ms"], 0.0)
            self.assertEqual(s.add_point(d + 9999)["t0_ms"], d)
            m = s.add_span(9000, 4000)
            self.assertEqual((m["t0_ms"], m["t1_ms"]), (4000.0, 9000.0))
            m = s.edit(m["id"], t0_ms=12000, t1_ms=6000)
            self.assertEqual((m["t0_ms"], m["t1_ms"]), (6000.0, 12000.0))
            self.assertEqual(s.add_point(10, "x")["t0_ms"], 10.0)

        def test_the_add_key_rule_a_point_at_the_playhead_and_three_seconds_for_shift_a(self):
            s = self.store()
            d = self.rec.duration_ms
            p = s.add_at(10_000.0)
            self.assertEqual((p["t0_ms"], p["t1_ms"]), (10_000.0, None))
            m = s.add_at(10_000.0, span=True)
            self.assertEqual((m["t0_ms"], m["t1_ms"]), (10_000.0, 13_000.0))
            m = s.add_at(d - 500.0, span=True)
            self.assertEqual((m["t0_ms"], m["t1_ms"]), (d - 3000.0, d), "near the end the last 3 seconds are marked")
            m = s.add_at(0.0, span=True)
            self.assertEqual((m["t0_ms"], m["t1_ms"]), (0.0, 3000.0))

        def test_every_change_is_one_undo_step_and_many_steps_can_be_walked_back_and_forth(self):
            s = self.store()
            states = [list(s.items())]
            made = []
            for i in range(30):
                made.append(s.add_point(1000.0 * (i + 1), f"m{i}"))
                states.append(list(s.items()))
            s.edit(made[3]["id"], label="changed")
            states.append(list(s.items()))
            s.move(made[5]["id"], 31_000.0)
            states.append(list(s.items()))
            s.delete(made[7]["id"])
            states.append(list(s.items()))
            self.assertEqual(len(s._undo), 33)
            for want in reversed(states[:-1]):
                self.assertTrue(s.undo())
                self.assertEqual(s.items(), want)
            self.assertFalse(s.undo())
            self.assertFalse(s.can_undo)
            for want in states[1:]:
                self.assertTrue(s.redo())
                self.assertEqual(s.items(), want)
            self.assertFalse(s.redo())
            s.undo()
            s.add_point(2.0, "new branch")
            self.assertFalse(s.can_redo, "a new change ends the redo steps")

        def test_a_drag_is_one_undo_step_one_save_and_giving_it_up_changes_nothing(self):
            s = self.store()
            m = s.add_span(4000, 7000, "x")
            self.settled(s)
            before_steps = len(s._undo)
            calls = []
            real = s._file.replace
            s._file.replace = lambda items, rev: calls.append(rev) or real(items, rev)
            s.begin_live()
            for k in range(1, 31):
                self.assertTrue(s.patch_live(m["id"], 4000 + 100 * k, 7000 + 100 * k))
            pump(None)
            self.assertFalse(s.dirty, "a drag is not a change that waits to be saved")
            self.assertFalse(s._debounce.isActive() or s._retry.isActive(), "no save is scheduled while the mouse is down")
            self.assertEqual(calls, [], "nothing is saved while the mouse is down")
            self.assertTrue(s.end_live())
            self.assertEqual(len(s._undo), before_steps + 1)
            self.settled(s)
            self.assertEqual(len(calls), 1)
            self.assertEqual((s.get(m["id"])["t0_ms"], s.get(m["id"])["t1_ms"]), (7000.0, 10000.0))
            s.undo()
            self.assertEqual((s.get(m["id"])["t0_ms"], s.get(m["id"])["t1_ms"]), (4000.0, 7000.0))
            s.begin_live()
            s.patch_live(m["id"], 100, 200)
            s.cancel_live()
            self.assertEqual((s.get(m["id"])["t0_ms"], s.get(m["id"])["t1_ms"]), (4000.0, 7000.0))
            self.assertFalse(s.end_live(), "nothing is left to end")

        def test_move_keeps_the_length_and_resize_keeps_a_minimum_length_inside_the_recording(self):
            s = self.store()
            d = self.rec.duration_ms
            m = s.add_span(10_000, 14_000)
            moved = s.move(m["id"], d)
            self.assertAlmostEqual(moved["t0_ms"], d - 4000.0, places=6)
            self.assertAlmostEqual(s.get(m["id"])["t1_ms"], d, places=6)
            self.assertEqual((s.move(m["id"], -5)["t0_ms"], s.get(m["id"])["t1_ms"]), (0.0, 4000.0))
            r = s.resize(m["id"], "end", -100.0)
            self.assertEqual((r["t0_ms"], r["t1_ms"]), (0.0, 50.0))
            r = s.resize(m["id"], "start", 9999.0)
            self.assertEqual((r["t0_ms"], r["t1_ms"]), (0.0, 50.0), "the start cannot pass the end")
            p = s.add_point(500)
            self.assertIsNone(s.resize(p["id"], "end", 900), "a point has no end to drag")
            self.assertEqual(s.move(p["id"], 700)["t0_ms"], 700.0)

        def test_what_cannot_be_saved_is_refused_in_one_plain_sentence_and_never_enters_the_list(self):
            s = self.store()
            m = s.add_point(1000, "ok")
            n_before, steps = s.count, len(s._undo)
            bad = [("label", "x" * 201, "label is longer than 200"), ("label", "tab\there", "must not contain a tab or a line break"),
                   ("lane", "", "lane name must not be empty"), ("lane", "y" * 61, "lane name is longer than 60"), ("lane", "two\nlines", "tab or a line break"),
                   ("note", "n" * 2001, "note is longer than 2000"), ("note", "bell\x07", "cannot be saved"), ("label", "lone \ud800 surrogate", "cannot be saved")]
            for field, value, fragment in bad:
                self.said.clear()
                self.assertIsNone(s.edit(m["id"], **{field: value}), (field, value))
                self.assertIn(fragment, self.last_message(), (field, value))
                self.assertEqual(self.said[-1][0], "warn")
            for value in (math.nan, math.inf, "12", True):
                self.said.clear()
                self.assertIsNone(s.edit(m["id"], t0_ms=value), value)
                self.assertIn("not a usable number", self.last_message())
            self.assertIsNone(s.add_point(1000, "z" * 201))
            self.assertIsNone(s.add_point(math.nan, "nan"))
            self.assertEqual((s.count, len(s._undo)), (n_before, steps))
            self.assertEqual(s.edit(m["id"], note="line one\nline two\ttabbed")["note"], "line one\nline two\ttabbed", "a note may hold tabs and line breaks")
            self.assertEqual(s.edit(m["id"], label="Gr\u00fc\u00dfe \u2603 \U0001f600", lane="Weg 1")["label"], "Gr\u00fc\u00dfe \u2603 \U0001f600")
            self.settled(s)
            self.assertEqual(read_back(self.folder).items()[0]["label"], "Gr\u00fc\u00dfe \u2603 \U0001f600")

        def test_the_limit_of_5000_marks_is_kept_with_a_plain_sentence(self):
            seed(self.folder, [item(f"m{i:05d}", i * 7.0, label="m") for i in range(5000)])
            s = self.store()
            self.assertEqual(s.count, 5000)
            self.assertIsNone(s.add_point(100.0))
            self.assertIn("at most 5,000 marks", self.last_message())
            self.assertEqual(s.count, 5000)
            self.assertTrue(s.delete("m00007"))
            self.assertIsNotNone(s.add_point(100.0))
            self.settled(s)
            self.assertEqual(len(read_back(self.folder).items()), 5000)

        def test_marks_of_the_stimulus_part_come_back_into_the_file_exactly_as_they_were_and_cannot_be_changed(self):
            first = item("stim-0a1b2c3d-1", 2000, 3500, label="Flash \u00e4\u00f6", lane="Stimulus", note="line\nbreak", created="2026-02-03T04:05:06.007Z")
            second = item("stim-0a1b2c3d-2", 9000, 9000, label="", lane="Stimulus")
            seed(self.folder, [item("hand-1", 5000, label="mine"), first, second])
            before = read_back(self.folder).items()
            s = self.store()
            self.assertEqual(s.count, 3)
            for ident in ("stim-0a1b2c3d-1", "stim-0a1b2c3d-2"):
                self.said.clear()
                self.assertIsNone(s.edit(ident, label="changed"))
                self.assertIn("stimulus part", self.last_message())
                self.assertIsNone(s.move(ident, 100))
                self.assertIsNone(s.resize(ident, "end", 99999))
                self.assertFalse(s.delete(ident))
                s.begin_live()
                self.assertFalse(s.patch_live(ident, 1, 2))
                s.end_live()
                s.select(ident)
                self.assertIsNone(s.apply_preset(1, 100.0), "a key does not label a mark of the stimulus part")
            by_id = lambda m: m["id"]  # noqa: E731
            self.assertEqual(sorted((m for m in s.items() if is_generated(m)), key=by_id), sorted((m for m in before if is_generated(m)), key=by_id))
            s.select(None)
            s.add_point(7000, "new")
            s.edit("hand-1", label="mine too")
            self.settled(s)
            after = read_back(self.folder).items()
            self.assertEqual(sorted((m for m in after if is_generated(m)), key=by_id), sorted((m for m in before if is_generated(m)), key=by_id), "same ids, same text, same created")
            self.assertEqual([list(m) for m in sorted((m for m in after if is_generated(m)), key=by_id)],
                             [list(m) for m in sorted((m for m in before if is_generated(m)), key=by_id)], "the same fields in the same order")
            self.assertEqual(len(after), 4)

        def test_the_labels_of_the_keys_live_in_the_settings_file_and_never_in_the_marks_file(self):
            ini = Path(STATE["tmp"].name) / f"labels_{_COUNTER[0]}.ini"
            qs = QSettings(str(ini), QSettings.Format.IniFormat)
            s = self.store(settings=qs)
            self.assertEqual(s.presets(), list(DEFAULT_PRESETS))
            s.set_presets(["Alpha", "", "Gam\u00fcma", "x" * 300, "tab\tbed", "6", "7", "8"])
            self.assertEqual(s.presets(), ["Alpha", "", "Gam\u00fcma", "x" * 200, "tab bed", "6", "7", "8", ""])
            again = self.store(settings=QSettings(str(ini), QSettings.Format.IniFormat))
            self.assertEqual(again.presets(), s.presets())
            s.add_point(100, "hand")
            self.settled(s)
            self.assertNotIn("Alpha", s.path.read_text(encoding="utf-8"))
            self.said.clear()
            self.assertIsNone(s.apply_preset(2, 100.0), "an empty label turns its key off")
            self.assertIn("label of key 2 is empty", self.last_message())
            s.reset_presets()
            self.assertEqual(s.presets(), list(DEFAULT_PRESETS))
            self.assertEqual(self.store(settings=QSettings(str(ini), QSettings.Format.IniFormat)).presets(), list(DEFAULT_PRESETS))
            with self.assertRaises(ValueError):
                s.apply_preset(10, 1.0)

        def test_a_key_from_1_to_9_labels_the_selected_mark_or_marks_the_playhead_with_that_label(self):
            s = self.store()
            self.assertEqual(s.apply_preset(3, 4000.0)["label"], "Crossing")
            self.assertEqual((s.count, s.selected), (1, None), "a point made by a key is not selected")
            m = s.add_point(9000)
            self.assertEqual(s.selected, m["id"])
            self.assertEqual(s.apply_preset(1, 123.0)["label"], "Sun")
            self.assertEqual((s.count, s.get(m["id"])["label"], s.get(m["id"])["t0_ms"]), (2, "Sun", 9000.0))

        def test_times_typed_by_a_person_are_read_in_the_usual_ways(self):
            for text, ms in (("1:23.456", 83456.0), ("83.456", 83456.0), ("83,5", 83500.0), ("0:00.000", 0.0), ("1:02:03.5", 3723500.0), (" 12 ", 12000.0), ("90", 90000.0), ("0:59.9", 59900.0)):
                self.assertEqual(parse_time(text), ms, text)
            for text in ("", "abc", "1:75", "-5", "1:2:3:4", "1e3", "nan", "inf", "1::2", "0:61"):
                self.assertIsNone(parse_time(text), text)

        def test_the_check_of_one_mark_names_what_is_wrong(self):
            ok = item("a1", 1, 2, label="x")
            self.assertIsNone(check_item(ok))
            self.assertIn("end is before the start", check_item({**ok, "t0_ms": 5.0, "t1_ms": 1.0}))
            self.assertIn("no valid id", check_item({**ok, "id": ""}))
            self.assertIn("no valid id", check_item({**ok, "id": "i" * 41}))
            self.assertIn("start time", check_item({**ok, "t0_ms": None}))
            self.assertIsNone(check_item({**ok, "t1_ms": None}))
            self.assertEqual(check_item("nope"), "This is not a mark.")

        def test_merging_after_somebody_else_saved_follows_the_rule_of_the_browser_viewer(self):
            def m(ident, t0=1.0, label=""):
                return item(ident, t0, label=label)
            base = [m("keep"), m("mine_edit"), m("their_edit"), m("i_delete"), m("i_delete_they_edit"), m("they_delete"), m("both_edit")]
            mine = [m("keep"), m("mine_edit", label="mine"), m("their_edit"), m("they_delete"), m("both_edit", label="mine"), m("i_added", 9.0)]
            server_side = [m("keep"), m("mine_edit"), m("their_edit", label="theirs"), m("i_delete"), m("i_delete_they_edit", label="theirs"), m("both_edit", label="theirs"), m("they_added", 8.0)]
            merged, kept = merge_lists(base, mine, server_side)
            got = {a["id"]: a["label"] for a in merged}
            self.assertEqual(got, {"keep": "", "mine_edit": "mine", "their_edit": "theirs", "i_delete_they_edit": "theirs", "both_edit": "mine", "i_added": "", "they_added": ""})
            self.assertEqual([a["id"] for a in kept], ["i_delete_they_edit"])
            self.assertNotIn("i_delete", got)
            self.assertNotIn("they_delete", got)
            self.assertEqual(merge_lists([], [], []), ([], []))

    # ------------------------------------------------------------------------------------------------------------------------ the file, the CSV and the time origin
    class FileTests(MarksCase):
        def test_the_marks_are_saved_by_themselves_and_come_back_when_the_recording_is_opened_again(self):
            s = self.store()
            s.add_point(1500.5, "Sun", note="first")
            s.add_span(3000, 6000.25, "Crossing", lane="Street")
            self.assertEqual((s.state, s.state_text), ("saving", "Saving..."))
            self.settled(s)
            self.assertEqual((s.state_text, s.revision), ("Saved", 1))
            again = self.store()
            self.assertEqual(again.items(), s.items())
            self.assertEqual(again.revision, 1)
            self.assertEqual(again.lanes(), ["Annotation", "Street"])

        def test_the_file_is_read_back_by_the_shipped_store_and_the_csv_is_the_shipped_one(self):
            s = self.store()
            s.add_point(1500.5, "=SUM(1)", note="a, b \"quoted\"\nline")
            s.add_span(3000, 6000.25, "Cr\u00fcssing", lane="Street")
            s.add_point(20_000, "+plus", note="@at")
            self.settled(s)
            shipped = read_back(self.folder)
            self.assertEqual(shipped.items(), s.items())
            self.assertEqual(shipped.revision, s.revision)
            self.assertEqual(shipped.document()["version"], 1)
            want = shipped.to_csv(self.rec.session.tz, self.rec.start_ns)
            self.assertEqual(s.csv_bytes(), want)
            rows = list(csv.reader(io.StringIO(want.decode("utf-8-sig"), newline="")))
            self.assertEqual(rows[0], annotations.CSV_HEADER)
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[1][1], "'=SUM(1)", "a cell that starts with = is kept from being a formula")
            self.assertEqual(rows[1][6], "a, b \"quoted\"\nline")
            self.assertEqual(rows[3][6], "'@at")
            self.assertTrue(want.startswith(b"\xef\xbb\xbf") and b"\r\n" in want)

        def test_the_csv_is_made_from_the_marks_in_memory_so_it_works_while_the_disk_does_not(self):
            s = self.store()
            s.add_point(1000, "kept")
            self.settled(s)
            s.path.unlink()
            s.path.mkdir()                                                # the file is now a folder: nothing can be saved
            s.add_point(2000, "only in memory")
            self.assertTrue(pump(lambda: s.state == "error"))
            rows = list(csv.reader(io.StringIO(s.csv_bytes().decode("utf-8-sig"), newline="")))
            self.assertEqual([r[1] for r in rows[1:]], ["kept", "only in memory"])

        def test_a_mark_made_at_the_video_position_x_is_in_the_csv_at_x_and_on_the_frame_of_x(self):
            s = self.store()
            rec = self.rec
            positions = [float(rec.frame_ms[3]) + 0.37, float(rec.frame_ms[100]), 1234.567, 0.0004, 5999.9996, rec.duration_ms - 0.2, float(rec.frame_ms[250]) + 16.5]
            for x in positions:
                s.add_point(x)
            self.settled(s)
            saved = read_back(self.folder)
            rows = list(csv.reader(io.StringIO(saved.to_csv(rec.session.tz, rec.start_ns).decode("utf-8-sig"), newline="")))[1:]
            by_time = sorted(positions)
            for row, x, stored in zip(rows, by_time, saved.items()):
                self.assertEqual(stored["t0_ms"], x, "the playhead position is saved as it is")
                whole = math.floor(x)
                self.assertEqual(row[2], f"{whole // 1000}.{whole % 1000:03d}", f"start_video_s of {x}")           # the milliseconds cut off, as the page shows them
                self.assertEqual(row[4], annotations.local_text(rec.start_ns + round(x * 1_000_000), rec.session.tz), f"start_local of {x}")
                self.assertEqual(rec.frame_index_at(stored["t0_ms"]), rec.frame_index_at(x))
            marks = [m for m in s.items()]
            self.assertEqual([m["t0_ms"] for m in marks], by_time)

        def test_an_export_without_a_recording_id_still_gets_a_working_file_named_after_its_fingerprint(self):
            path = Path(STATE["tmp"].name) / f"noid_{_COUNTER[0]}.zip"
            synthetic.build_export_zip(path, seconds=12, deflate=False, info_overrides={"recording_id": None})
            rec = data.load(str(path), annotations_dir=new_folder("x"))
            self.assertTrue(rec.session.neon.store_key_source.startswith("fp-"))
            s = MarkStore.for_recording(rec, self.folder, debounce_ms=10)
            self._stores.append(s)
            s.add_point(1000, "no id")
            self.settled(s)
            self.assertEqual(s.path.name, f"annotations_{annotations.store_key(rec.session.neon.store_key_source)}.json")
            self.assertEqual(read_back(self.folder, rec).items(), s.items())

        def test_a_damaged_file_is_set_aside_the_list_starts_empty_and_the_window_is_told(self):
            self.folder.mkdir()
            (self.folder / f"annotations_{key_of(self.rec)}.json").write_bytes(b"[[ not the marks file")
            s = self.store()
            self.assertEqual(s.count, 0)
            self.assertTrue(any("could not be read" in n and ".bad" in n for n in s.notices), s.notices)
            self.assertTrue((self.folder / f"annotations_{key_of(self.rec)}.json.bad").exists())
            s.add_point(100, "after")
            self.settled(s)
            self.assertEqual(len(read_back(self.folder).items()), 1)

        def test_nothing_waiting_means_nothing_written_and_flush_writes_what_waits(self):
            s = self.store(debounce_ms=10_000)
            s.add_point(100, "waits")
            self.assertTrue(s.dirty)
            self.assertFalse(s.path.exists(), "the save waits for its 400 ms (here 10 s)")
            self.assertTrue(s.flush())
            self.assertEqual(len(read_back(self.folder).items()), 1)
            self.assertTrue(s.flush())

    # ------------------------------------------------------------------------------------------------------------------------ two windows on one file
    class ConflictTests(MarksCase):
        def test_two_stores_on_one_folder_never_overwrite_each_other_and_the_second_save_is_merged_with_a_plain_sentence(self):
            a, b = self.store(), self.store()
            a.add_point(1000, "from a")
            self.settled(a)
            calls = []
            real = b._file.replace
            b._file.replace = lambda items, rev: calls.append(rev) or real(items, rev)
            b.add_point(2000, "from b")                                   # b has not looked at the file since a saved
            self.settled(b)
            self.assertTrue(all(isinstance(r, int) and not isinstance(r, bool) for r in calls), calls)
            self.assertEqual(calls[0], 0, "the first try was based on revision 0 and was refused")
            self.assertGreaterEqual(len(calls), 2)
            self.assertEqual(sorted(m["label"] for m in b.items()), ["from a", "from b"])
            self.assertEqual(sorted(m["label"] for m in read_back(self.folder).items()), ["from a", "from b"])
            self.assertEqual(read_back(self.folder).revision, 2)
            sentences = [t for _l, t in self.said]
            self.assertTrue(any("changed somewhere else" in t and "Your change was kept and added to them." in t for t in sentences), sentences)
            self.assertTrue(a.refresh_from_disk())
            self.assertEqual(sorted(m["label"] for m in a.items()), ["from a", "from b"])
            self.assertFalse(a.refresh_from_disk(), "nothing new the second time")

        def test_my_edit_wins_over_the_other_windows_edit_and_what_only_the_other_window_has_stays(self):
            seed(self.folder, [item("x1", 1000, label="old"), item("x2", 2000, label="two")])
            a, b = self.store(), self.store()
            a.edit("x1", label="by a")
            a.delete("x2")
            self.settled(a)
            b.edit("x1", label="by b")
            self.settled(b)
            got = {m["id"]: m["label"] for m in b.items()}
            self.assertEqual(got, {"x1": "by b"}, "b edited x1 itself: that wins; a's deletion of x2 stays")
            self.assertEqual({m["id"]: m["label"] for m in read_back(self.folder).items()}, got)

        def test_a_deletion_is_not_made_when_the_other_window_changed_that_mark_and_the_sentence_says_which(self):
            seed(self.folder, [item("x1", 1000, label="Sun"), item("x2", 2000, label="Rest")])
            a, b = self.store(), self.store()
            a.edit("x1", label="Sun changed by a")
            self.settled(a)
            b.delete("x1")
            b.add_point(3000, "also b")
            self.settled(b)
            self.assertEqual(sorted(m["label"] for m in b.items()), ["Rest", "Sun changed by a", "also b"])
            self.assertEqual(self.said[-1][0], "warn")
            self.assertIn('"Sun changed by a"', self.last_message())
            self.assertIn("kept", self.last_message())

        def test_a_conflict_that_never_ends_gives_up_with_a_plain_sentence_and_keeps_every_mark(self):
            s = self.store(retry_ms=60_000)                                # (no retry may slip in between the end of the rounds and the assertions)
            s.add_point(100, "mine")
            self.settled(s)
            calls = []

            def always_conflict(items, rev):
                calls.append(rev)
                raise annotations.Conflict(rev + 1)
            s._file.replace = always_conflict
            s.add_point(200, "also mine")
            self.assertTrue(pump(lambda: s.state == "error", 5.0), s.state_text)
            self.assertEqual(len(calls), MAX_CONFLICT_ROUNDS)
            self.assertEqual(s.state_text, "Not saved: the marks keep being changed somewhere else.")
            self.assertEqual(sorted(m["label"] for m in s.items()), ["also mine", "mine"])

        def test_looking_at_the_file_again_takes_over_what_another_window_saved_and_keeps_unsaved_changes(self):
            a = self.store()
            a.add_point(100, "a1")
            self.settled(a)
            other = read_back(self.folder)
            other.replace([*other.items(), item("zz", 500, label="from the browser")], other.revision)
            self.assertTrue(a.refresh_from_disk())
            self.assertEqual(sorted(m["label"] for m in a.items()), ["a1", "from the browser"])
            self.assertEqual(a.state_text, "Saved")
            a2 = self.store(debounce_ms=10_000)
            a2.add_point(900, "unsaved")                                  # not written yet
            other = read_back(self.folder)
            other.replace([*other.items(), item("yy", 700, label="again")], other.revision)
            self.assertTrue(a2.refresh_from_disk())
            self.assertEqual(sorted(m["label"] for m in a2.items()), ["a1", "again", "from the browser", "unsaved"])
            self.assertTrue(a2.dirty, "the unsaved mark is still on its way")
            self.assertTrue(a2.flush())
            self.assertEqual(len(read_back(self.folder).items()), 4)

        def test_the_merge_sentence_says_that_the_undo_steps_are_gone_and_only_when_there_were_some(self):
            seed(self.folder, [item("x1", 1000, label="one")])
            a = self.store()
            a.add_point(2000, "mine")                                     # one undo step
            self.settled(a)
            self.assertTrue(a.can_undo)
            other = read_back(self.folder)
            other.replace([*other.items(), item("zz", 500, label="theirs")], other.revision)
            self.said.clear()
            self.assertTrue(a.refresh_from_disk())
            self.assertFalse(a.can_undo or a.can_redo, "the steps were made on the old list")
            self.assertIn("shown here now", self.last_message())
            self.assertTrue(self.last_message().endswith(" " + UNDO_GONE_TEXT), self.last_message())
            other.replace([*other.items(), item("yy", 600, label="again")], other.revision)
            self.said.clear()
            self.assertTrue(a.refresh_from_disk())
            self.assertNotIn(UNDO_GONE_TEXT, self.last_message(), "nothing to undo, nothing to say")
            a.add_point(3000, "second step")                              # a step again, and now a conflict at the save
            other.replace([*other.items(), item("ww", 700, label="and again")], other.revision)
            self.said.clear()
            self.settled(a)
            self.assertIn("changed somewhere else", self.last_message())
            self.assertIn("Your change was kept and added to them.", self.last_message())
            self.assertTrue(self.last_message().endswith(" " + UNDO_GONE_TEXT), self.last_message())
            self.assertFalse(a.can_undo)

        def test_a_drag_under_way_when_the_file_changes_is_given_up_and_leaves_no_unsaved_mark(self):
            seed(self.folder, [item("x1", 1000, 2000, label="span"), item("x2", 5000, label="point")])
            a = self.store()
            other = read_back(self.folder)
            other.replace([*other.items(), item("zz", 9000, label="theirs")], other.revision)
            a.begin_live()
            self.assertTrue(a.patch_live("x2", 7000.0, None))
            self.assertEqual(a.get("x2")["t0_ms"], 7000.0)
            self.said.clear()
            self.assertTrue(a.refresh_from_disk())
            self.assertEqual(a.get("x2")["t0_ms"], 5000.0, "the old position stays")
            self.assertEqual(sorted(m["id"] for m in a.items()), ["x1", "x2", "zz"])
            self.assertFalse(a.dirty, "a move that is only in memory would never be written")
            self.assertEqual(a.state_text, "Saved")
            self.assertFalse(a.patch_live("x2", 8000.0, None), "the mouse is still down but the drag is over")
            self.assertFalse(a.end_live(), "and its end changes nothing")
            self.assertFalse(a._undo, "no undo step was made")
            self.assertFalse(any("drag" in t.lower() for _l, t in self.said), "nothing is said about a drag")
            self.assertEqual(a.items(), read_back(self.folder).items(), "memory and file are the same")

        def test_a_drag_under_way_when_a_save_meets_a_conflict_is_given_up_too_and_the_other_changes_are_kept(self):
            seed(self.folder, [item("x2", 5000, label="point")])
            a = self.store(debounce_ms=60_000)
            a.add_point(100, "new")                                       # waits for its save
            other = read_back(self.folder)
            other.replace([*other.items(), item("zz", 9000, label="theirs")], other.revision)
            a.begin_live()
            a.patch_live("x2", 7000.0, None)
            a._debounce.stop()
            a._pump()                                                     # the save is based on the old revision: a conflict
            self.assertTrue(pump(lambda: a.state == "saved" and not a.dirty, 5.0), a.state_text)
            self.assertEqual({m["label"]: m["t0_ms"] for m in a.items()}, {"new": 100.0, "point": 5000.0, "theirs": 9000.0})
            self.assertFalse(a.end_live())
            self.assertEqual(a.items(), read_back(self.folder).items())

    # ------------------------------------------------------------------------------------------------------------------------ two programs on one folder
    class TwoProgramsTests(MarksCase):
        ROUNDS = 40

        def test_two_stores_in_two_programs_saving_at_the_same_moment_lose_no_mark(self):
            """Two Python processes, one MarkStore each, released together by a file that both spin on; each adds a mark and saves it through the model's own path. Before the
            save lock of annotations.py the second write replaced the first without a Conflict (check_race.py of the earlier round: 40 of 80 marks missing)."""
            from test_annotations_lock import Child
            key_source = server.store_key_source(self.rec.session)
            gate = Path(STATE["tmp"].name) / f"gate_{_COUNTER[0]}"
            gate.mkdir()
            kids = []
            try:
                for name in "AB":
                    kids.append(Child("--marks-worker", str(self.folder), key_source, name, str(gate), log_dir=STATE["tmp"].name, script=str(Path(__file__).resolve())))
                a, b = kids
                missing, rounds_with_merge = [], 0
                for n in range(self.ROUNDS):
                    for k in kids:
                        k.say("prep")
                    self.assertEqual(len({k.expect("ready") for k in kids}), 1, f"round {n}: the two stores are not at one revision")
                    for k in kids:
                        k.say(f"go {n}")
                    for k in kids:
                        k.expect("armed")
                    (gate / f"go{n}").write_bytes(b"")                   # both children spin on this file: released together
                    merged = sum(int(k.expect("done").split()[1]) for k in kids)
                    rounds_with_merge += 1 if merged else 0
                    labels = {m["label"] for m in read_back(self.folder).items()}
                    missing += [w for w in (f"A{n}", f"B{n}") if w not in labels]
                for k in kids:
                    k.say("quit")
            finally:
                for k in kids:
                    k.stop()
            print(f"  two programs: {self.ROUNDS} rounds, {rounds_with_merge} rounds with a merge, {len(missing)} marks missing", flush=True)
            self.assertEqual(missing, [], "a mark that two windows saved at the same moment is missing from the file")
            final = read_back(self.folder)
            self.assertEqual(final.revision, 2 * self.ROUNDS)
            self.assertEqual(len(final.items()), 2 * self.ROUNDS)
            self.assertGreater(rounds_with_merge, 0, "the two programs never overlapped: this run proved nothing")
            self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [f"annotations_{key_of(self.rec)}.json"], "nothing but the notes stays in the folder")

    # ------------------------------------------------------------------------------------------------------------------------ the disk fails
    class FailureTests(MarksCase):
        def test_a_file_that_becomes_a_folder_keeps_the_marks_in_memory_says_not_saved_and_tries_again(self):
            s = self.store()
            s.add_point(1000, "first")
            self.settled(s)
            s.path.unlink()
            s.path.mkdir()
            s.add_point(2000, "second")
            self.assertTrue(pump(lambda: s.state == "error", 5.0), s.state_text)
            self.assertTrue(s.state_text.startswith("Not saved: "), s.state_text)
            self.assertIn("cannot be read", s.state_text)
            self.assertEqual(s.count, 2)
            self.assertTrue(s.dirty)
            self.assertEqual(self.said[0][0], "error")
            self.assertIn("stay in this window and GazeWake keeps trying", self.said[0][1])
            tries = []
            real = s._file.replace
            s._file.replace = lambda items, rev: tries.append(1) or real(items, rev)
            self.assertTrue(pump(lambda: len(tries) >= 3, 10.0), "the store keeps trying by itself")
            self.assertEqual([lvl for lvl, _t in self.said].count("error"), 1, "the same trouble is said once, not at every retry")
            s._file.replace = real
            s.path.rmdir()
            self.settled(s, 5.0)
            self.assertIn("Your marks are saved again.", [t for _l, t in self.said])
            self.assertEqual(sorted(m["label"] for m in read_back(self.folder).items()), ["first", "second"])

        def test_a_folder_that_becomes_a_file_is_the_same_plain_story(self):
            s = self.store()
            s.add_point(1000, "first")
            self.settled(s)
            for child in self.folder.iterdir():
                child.unlink()
            self.folder.rmdir()
            self.folder.write_bytes(b"i am a file now")
            s.add_point(2000, "second")
            self.assertTrue(pump(lambda: s.state == "error", 5.0), s.state_text)
            self.assertEqual(s.count, 2)
            self.folder.unlink()
            self.settled(s, 5.0)
            self.assertEqual(len(read_back(self.folder).items()), 2)

        def test_an_unexpected_error_in_the_store_ends_as_a_sentence_and_never_as_an_exception_in_the_window(self):
            s = self.store()
            s._file.replace = mock.Mock(side_effect=RuntimeError("internal trouble that a person should not read"))
            s.add_point(1000, "x")
            self.assertTrue(pump(lambda: s.state == "error", 5.0))
            self.assertEqual(s.state_text, "Not saved: GazeWake could not save the marks.")
            self.assertNotIn("internal", self.last_message())
            self.assertEqual(s.count, 1)

        def test_a_list_that_is_not_valid_is_said_and_not_retried_for_ever(self):
            s = self.store()
            s._file.replace = mock.Mock(side_effect=ValueError("Annotation 3: the label is longer than 200 characters."))
            s.add_point(1000, "x")
            self.assertTrue(pump(lambda: s.state == "error", 5.0))
            self.assertEqual(s.state_text, "Not saved: the label is longer than 200 characters.")
            self.assertFalse(s._retry.isActive(), "a list that is not valid does not become valid by waiting: no retry is scheduled")
            self.assertFalse(s._debounce.isActive())
            self.assertEqual(s._file.replace.call_count, 1)
            self.assertTrue(s.dirty, "the marks are still unsaved, and the next change tries again")

        def test_a_file_that_cannot_be_read_at_open_switches_the_marks_off_with_the_reason_and_try_again_works(self):
            name = self.folder / f"annotations_{key_of(self.rec)}.json"
            name.mkdir(parents=True)                                      # a folder where the file should be: it cannot be read
            s = self.store()
            self.assertFalse(s.enabled)
            self.assertEqual(s.state, "off")
            self.assertTrue(s.state_text.startswith("Marks are off: "), s.state_text)
            self.assertIsNone(s.add_point(100, "x"))
            self.assertIn("The marks are off", self.last_message())
            self.assertEqual(s.count, 0)
            self.assertFalse(s.retry())
            name.rmdir()
            self.assertTrue(s.retry())
            self.assertTrue(s.enabled)
            self.assertIsNotNone(s.add_point(100, "now it works"))
            self.settled(s)

        def test_a_folder_inside_the_program_folder_is_refused_with_the_sentence_of_the_shipped_code(self):
            s = self.store(ROOT / "marks_must_not_be_here")
            self.assertFalse(s.enabled)
            self.assertIn("must not be inside the GazeWake program folder", s.state_text)
            self.assertFalse((ROOT / "marks_must_not_be_here").exists())

        def test_a_recording_that_cannot_be_told_from_others_has_its_marks_switched_off_with_the_plain_reason(self):
            import types
            for session in (None, types.SimpleNamespace(neon=types.SimpleNamespace(store_key_source="  ", recording_id="")), types.SimpleNamespace()):
                rec = types.SimpleNamespace(session=session, duration_ms=1000.0, start_ns=0)
                s = MarkStore.for_recording(rec, self.folder)
                self._stores.append(s)
                self.assertFalse(s.enabled)
                self.assertIn("no identifier" if session is None else "cannot tell this recording from others", s.state_text)
                self.assertIsNone(s.add_point(1.0))
                self.assertFalse(s.retry())
            self.assertFalse(self.folder.exists())

        def test_flush_is_bounded_when_a_save_hangs_and_the_marks_stay(self):
            s = self.store()
            s.add_point(100, "x")
            self.settled(s)
            gate = threading.Event()
            real = s._file.replace
            s._file.replace = lambda items, rev: gate.wait(10.0) and real(items, rev)
            try:
                s.add_point(200, "stuck")
                self.assertTrue(pump(lambda: s._inflight is not None, 2.0))
                started = time.monotonic()
                self.assertFalse(s.flush(0.3))
                self.assertLess(time.monotonic() - started, 3.0, "flush gave up after its limit")
                self.assertEqual(s.count, 2)
            finally:
                gate.set()
            self.settled(s, 5.0)
            self.assertEqual(len(read_back(self.folder).items()), 2)

        def test_close_returns_false_for_marks_that_cannot_be_saved_and_true_otherwise(self):
            s = self.store()
            s.add_point(1, "a")
            self.assertTrue(s.close())
            t = self.store(new_folder())
            t._file.replace = mock.Mock(side_effect=annotations.StoreError("The disk is full."))
            t.add_point(1, "b")
            started = time.monotonic()
            self.assertFalse(t.close(1.0))
            self.assertLess(time.monotonic() - started, 3.0)
            self.assertEqual(t.state_text, "Not saved: The disk is full.")
            self.assertEqual(t.count, 1)

    # ------------------------------------------------------------------------------------------------------------------------ the real server code
    class WebServerTests(MarksCase):
        def request(self, srv, method, path, body=None, headers=None):
            import http.client
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            h = {"Host": f"127.0.0.1:{srv.server_address[1]}"}
            if body is not None:
                body = json.dumps(body).encode("utf-8")
                h["Content-Type"] = "application/json"
            h.update(headers or {})
            conn.request(method, f"/t/{srv.token}/{path}", body=body, headers=h)
            r = conn.getresponse()
            payload = r.read()
            conn.close()
            return r.status, payload

        def test_the_server_reads_what_qt_saved_and_qt_reads_what_the_server_saved_and_the_csv_files_are_equal(self):
            entry = library.make_entry(STATE["zip"], label="walk")
            srv = server.GazeWakeServer([entry], annotations_dir=self.folder, tz="UTC")
            srv.start_in_thread()
            try:
                s = self.store()
                s.add_point(1500.5, "Sun", note="n\u00e4")
                s.add_span(3000, 6000.25, "Crossing")
                self.settled(s)
                base = f"api/rec/{entry.rid}/"
                self.assertEqual(srv.registry.store(entry.rid).path, s.path, "the same file: the key is made from the same recording id")
                status, raw = self.request(srv, "GET", base + "annotations")
                doc = json.loads(raw)
                self.assertEqual((status, doc["version"], doc["revision"]), (200, 1, s.revision))
                self.assertEqual(doc["items"], s.items())
                status, web_csv = self.request(srv, "GET", base + "export/annotations.csv")
                self.assertEqual(status, 200)
                self.assertEqual(web_csv, s.csv_bytes(), "the browser viewer's 'Save notes' and the Qt export are the same bytes")
                status, raw = self.request(srv, "GET", base + "session")
                described = json.loads(raw)
                self.assertEqual((described["t0_ns"], described["duration_ms"], described["annotations"]["revision"]), (str(self.rec.start_ns), self.rec.duration_ms, s.revision))
                made_by_the_page = item("a1web", 2500.0, label="from the page", created="2026-07-08T09:10:11.123Z")
                status, raw = self.request(srv, "PUT", base + "annotations", {"revision": doc["revision"], "items": [*doc["items"], made_by_the_page]})
                self.assertEqual(status, 200, raw)
                self.assertTrue(s.refresh_from_disk())
                self.assertEqual([m["label"] for m in s.items()], ["Sun", "from the page", "Crossing"])
                s.edit("a1web", label="changed in Qt")
                self.settled(s)
                status, raw = self.request(srv, "GET", base + "annotations")
                self.assertEqual([m["label"] for m in json.loads(raw)["items"]], ["Sun", "changed in Qt", "Crossing"])
                stale, raw = self.request(srv, "PUT", base + "annotations", {"revision": doc["revision"], "items": []})
                self.assertEqual(stale, 409, "the page's old view cannot overwrite the marks that Qt saved since")
                self.assertEqual(len(s.items()), 3)
            finally:
                srv.shutdown()
                srv.server_close()

        def test_the_csv_of_qt_equals_the_csv_of_the_browser_viewer_byte_for_byte_in_the_default_zone_and_in_utc(self):
            made = {}
            default_zone, note = data.resolve_time_zone(None)
            for zone in ("UTC", default_zone):
                if zone == default_zone and note:
                    continue                                                  # no time zone rules on this PC: the fallback test below covers it
                with self.subTest(zone=zone):
                    folder = new_folder()
                    rec = data.load(STATE["zip"], tz=zone, annotations_dir=new_folder("sh"))
                    self.assertEqual(rec.session.tz, zone)
                    entry = library.make_entry(STATE["zip"], label="walk")
                    srv = server.GazeWakeServer([entry], annotations_dir=folder, tz=zone)
                    srv.start_in_thread()
                    try:
                        s = MarkStore.for_recording(rec, folder, debounce_ms=10, retry_ms=60)
                        self._stores.append(s)
                        s.add_point(1500.5, "Sun", note="n\u00e4")
                        s.add_span(3000, 6000.25, "Crossing", lane="Street")
                        s.add_point(30_000.0, "=formula")
                        self.settled(s)
                        status, web_csv = self.request(srv, "GET", f"api/rec/{entry.rid}/export/annotations.csv")
                        self.assertEqual(status, 200)
                        self.assertEqual(web_csv, s.csv_bytes(), "the browser viewer's 'Save notes' and the Qt export are the same bytes")
                        made[zone] = web_csv
                    finally:
                        srv.shutdown()
                        srv.server_close()
            if len(made) == 2 and default_zone != "UTC":
                self.assertNotEqual(made["UTC"], made[default_zone], "the clock columns differ between the zones, so this test can tell them apart")
                self.assertRegex(made[default_zone].decode("utf-8"), r"\+0[12]:00")

    # ------------------------------------------------------------------------------------------------------------------------ the zone of the clock times, and what the loader is given
    class ZoneTests(MarksCase):
        def test_the_default_zone_is_the_one_of_the_browser_viewer_taken_from_its_code_and_utc_always_works(self):
            self.assertEqual(data.resolve_time_zone("UTC"), ("UTC", ""))
            self.assertEqual(data.resolve_time_zone(" UTC "), ("UTC", ""))
            zone, note = data.resolve_time_zone(None)
            if note:
                self.assertEqual((zone, note), ("UTC", data.NO_ZONE_RULES_SENTENCE))
                self.skipTest("this PC has no time zone rules (the Windows library icu.dll)")
            self.assertEqual((zone, note), (server.DEFAULT_TZ, ""))
            self.assertEqual(data.resolve_time_zone("Europe/Berlin"), ("Europe/Berlin", ""))
            src = (ROOT / "gazewake_qt" / "data.py").read_text(encoding="utf-8") + (ROOT / "gazewake_qt" / "__main__.py").read_text(encoding="utf-8")
            self.assertNotIn(f'"{server.DEFAULT_TZ}"', src, "the default is imported from the shipped code, never copied")

        def test_a_zone_name_that_is_not_known_is_a_plain_error_and_not_taken_for_a_missing_library(self):
            zone, note = data.resolve_time_zone(None)
            if note:
                self.skipTest("this PC has no time zone rules (the Windows library icu.dll)")
            with self.assertRaises(data.TimeZoneProblem) as cm:
                data.resolve_time_zone("Nowhere/Atlantis")
            self.assertEqual(str(cm.exception), "The time zone 'Nowhere/Atlantis' is not known. Use a name like Europe/Vienna, Europe/Berlin or UTC.")
            with self.assertRaises(data.TimeZoneProblem):
                data.resolve_time_zone("")
            with self.assertRaises(data.TimeZoneProblem):
                data.resolve_time_zone("x" * 100)
            self.assertIsInstance(cm.exception, ValueError)

        def test_a_pc_without_time_zone_rules_gets_utc_and_one_plain_sentence_whatever_zone_was_asked_for(self):
            from gazewake import timeutil
            for broken in (timeutil.TimeZoneError("no icu"), OSError("icu.dll"), AttributeError("ucal_open")):
                with self.subTest(error=type(broken).__name__), mock.patch.object(data.timeutil, "validate_tz", side_effect=broken):
                    self.assertEqual(data.resolve_time_zone(None), ("UTC", data.NO_ZONE_RULES_SENTENCE))
                    self.assertEqual(data.resolve_time_zone("Europe/Berlin"), ("UTC", data.NO_ZONE_RULES_SENTENCE))
                    self.assertEqual(data.resolve_time_zone("Nowhere/Atlantis"), ("UTC", data.NO_ZONE_RULES_SENTENCE), "(a bad name cannot be told from a missing library then)")
                    self.assertEqual(data.resolve_time_zone("UTC"), ("UTC", ""), "UTC is built in: no time zone rules are needed, nothing to say")
            self.assertEqual(data.NO_ZONE_RULES_SENTENCE.count("."), 1, "one sentence")
            self.assertNotIn("icu", data.NO_ZONE_RULES_SENTENCE.lower())

        def test_a_name_is_refused_only_when_the_rules_themselves_work(self):
            from gazewake import timeutil

            def only_the_default_works(name):
                if name in ("UTC", server.DEFAULT_TZ):
                    return name
                raise timeutil.TimeZoneError(f"The time zone '{name}' is not known. Use a name like Europe/Vienna, Europe/Berlin or UTC.")
            with mock.patch.object(data.timeutil, "validate_tz", side_effect=only_the_default_works):
                self.assertEqual(data.resolve_time_zone(None), (server.DEFAULT_TZ, ""))
                with self.assertRaises(data.TimeZoneProblem):
                    data.resolve_time_zone("Europe/Paris")

        def test_the_zone_reaches_the_session_and_the_note_the_recording_and_the_marks(self):
            rec = data.load(STATE["zip"], annotations_dir=new_folder("sh"))
            self.assertEqual((rec.session.tz, rec.tz_note), ("UTC", ""), "without a zone data.load stays at UTC")
            rec = data.load(STATE["zip"], tz="UTC", tz_note="a sentence", annotations_dir=new_folder("sh"))
            self.assertEqual((rec.session.tz, rec.tz_note), ("UTC", "a sentence"))
            s = self.store()
            self.assertEqual(s.tz, "UTC")
            s2 = MarkStore.for_recording(rec, new_folder())
            self._stores.append(s2)
            self.assertEqual((s2.zone_note, s2.notices), ("a sentence", ["a sentence"]))
            self.assertEqual(zone_sentence(s2), "a sentence")
            zone, note = data.resolve_time_zone(None)
            if note:
                self.skipTest("this PC has no time zone rules (the Windows library icu.dll)")
            vienna = data.load(STATE["zip"], tz=zone, annotations_dir=new_folder("sh"))
            self.assertEqual(vienna.session.tz, zone)
            self.assertEqual(MarkStore.for_recording(vienna, new_folder()).tz, zone)
            with self.assertRaises(data.LoadError):
                data.load(STATE["zip"], tz="Nowhere/Atlantis", annotations_dir=new_folder("sh"))

    class LoaderPassThroughTests(MarksCase):
        """The loader's worker is given the folder of the marks (so --annotations-dir moves the saved shifts and the marks together) and the zone."""

        def run_loader(self, **options):
            from gazewake_qt.loader import Loader
            loader = Loader(STATE["zip"], signals=[STATE["wrist"]], **options)
            loader.start()
            self.assertTrue(loader.wait(120), "the loader did not finish")
            pump(None)
            self.assertIsNone(loader.error, loader.error)
            return loader.result.rec

        def test_the_saved_shifts_come_from_the_folder_the_loader_was_given_and_not_from_the_default_one(self):
            elsewhere, folder = new_folder("elsewhere"), new_folder("marks")
            plain = data.load(STATE["zip"], signals=[STATE["wrist"]], annotations_dir=new_folder("none"))
            alignment.AlignmentStore(folder, key_of(plain)).replace({"imported: wrist": 5.0}, None)
            self.addCleanup(data.set_annotations_dir, None)
            data.set_annotations_dir(elsewhere)                           # the default folder of this program: no shifts there
            by_id = {t.id: t for t in plain.tracks}

            def imported(rec):
                return [t for t in rec.tracks if t.source == "imported: wrist"]
            without = self.run_loader()
            self.assertEqual(len(imported(without)), 2)
            for t in imported(without):
                self.assertEqual(list(t.t_ms), list(by_id[t.id].t_ms), "without the pass-through the shift is not found")
            with_it = self.run_loader(annotations_dir=folder)
            self.assertEqual(with_it.annotations_dir, str(folder))
            self.assertEqual(len(imported(with_it)), 2)
            for t in imported(with_it):
                for moved, was in zip(t.t_ms, by_id[t.id].t_ms):
                    self.assertAlmostEqual(moved - 5000.0, was, places=6, msg=t.id)
            self.assertTrue(any("shifted by +5 s" in n for n in with_it.notes), with_it.notes)

        def test_the_zone_and_its_note_reach_the_session_and_the_recording(self):
            rec = self.run_loader(tz="UTC", tz_note="the note")
            self.assertEqual((rec.session.tz, rec.tz_note), ("UTC", "the note"))
            zone, note = data.resolve_time_zone(None)
            if not note:
                self.assertEqual(self.run_loader(tz=zone).session.tz, zone)
            self.assertEqual(self.run_loader().session.tz, "UTC", "nothing given: the default of data.load")

    # ------------------------------------------------------------------------------------------------------------------------ the way the program starts
    class StartPathTests(MarksCase):
        def test_the_folder_of_the_command_line_is_the_folder_of_the_marks_and_of_the_saved_shifts_and_closing_saves(self):
            try:
                import av  # noqa: F401
            except ImportError:
                self.skipTest("PyAV is needed to make the clip that the window plays")
            from PySide6.QtCore import QTimer
            from gazewake_qt import __main__ as cli
            info = helpers.neon_like_export(Path(STATE["tmp"].name) / f"start_{_COUNTER[0]}.zip", n_frames=60)
            ini, seen = Path(STATE["tmp"].name) / f"start_{_COUNTER[0]}.ini", {}
            self.app.setQuitOnLastWindowClosed(True)
            self.addCleanup(self.app.setStyleSheet, "")
            self.addCleanup(theme.set_current, theme.LIGHT)
            self.addCleanup(data.set_annotations_dir, None)
            guard = QTimer()                                               # a test that never gets its window must not hang
            guard.setSingleShot(True)
            guard.timeout.connect(self.app.quit)
            guard.start(60_000)
            self.addCleanup(guard.stop)

            def hook(launcher):
                def ready(win):
                    seen["folder"], seen["enabled"] = win.marks.folder, win.marks.enabled
                    seen["shifts_folder"] = data.DEFAULT_ANNOTATIONS_DIR[0]
                    seen["zone"], seen["loaded_from"] = win.marks.tz, win.rec.annotations_dir        # what the loader's worker was given by main
                    win.marks.add_point(300.0, "made before closing")           # still waiting for its save when the window closes
                    win.marks._debounce_ms = 60_000
                    win.marks._mark_dirty()
                    QTimer.singleShot(0, win.close)
                launcher.ready.connect(ready)
            code = cli.main(["--zip", info["path"], "--settings", str(ini), "--annotations-dir", str(self.folder), "--player", "pyav", "--theme", "light"], on_started=hook)
            self.assertEqual(code, 0)
            self.assertEqual((seen["folder"], seen["enabled"], seen["shifts_folder"]), (self.folder, True, str(self.folder)))
            self.assertEqual((seen["zone"], seen["loaded_from"]), (data.resolve_time_zone(None)[0], str(self.folder)), "the real start path hands the zone and the folder to the loader")
            rec = data.load(info["path"], annotations_dir=new_folder("x"))
            self.assertEqual([m["label"] for m in read_back(self.folder, rec).items()], ["made before closing"], "the close wrote what was waiting")

        def run_main(self, argv):
            """cli.main with a stand-in for the Launcher (no window, no loading): the keyword arguments that main gives it, and the exit code."""
            from gazewake_qt import __main__ as cli
            made = {}

            class StandIn:
                class Signal:
                    @staticmethod
                    def connect(slot):
                        pass

                def __init__(self, tm, zip_path, **kw):
                    made.update(kw, zip_path=zip_path)
                    self.failed = self.ready = self.Signal()

                def start(self):
                    pass

            self.app.setQuitOnLastWindowClosed(True)
            self.addCleanup(self.app.setStyleSheet, "")
            self.addCleanup(theme.set_current, theme.LIGHT)
            self.addCleanup(data.set_annotations_dir, None)
            ini = Path(STATE["tmp"].name) / f"tz_{_COUNTER[0]}.ini"
            with mock.patch("gazewake_qt.window.Launcher", StandIn):
                code = cli.main(["--zip", STATE["zip"], "--settings", str(ini), "--theme", "light", *argv], on_started=lambda launcher: QTimer.singleShot(0, self.app.quit))
            return code, made

        def test_the_command_line_gives_the_loader_the_zone_the_note_and_the_folder_of_the_marks(self):
            folder = new_folder("cli")
            code, made = self.run_main(["--annotations-dir", str(folder)])
            self.assertEqual(code, 0)
            zone, note = data.resolve_time_zone(None)
            self.assertEqual((made["tz"], made["tz_note"]), (zone, note), "no --tz: the default of the browser viewer's command line (or UTC and the sentence on a PC without rules)")
            self.assertEqual((made["marks_dir"], made["annotations_dir"]), (str(folder), str(folder)), "the saved shifts and the marks share the folder")
            code, made = self.run_main(["--tz", "UTC"])
            self.assertEqual((code, made["tz"], made["tz_note"]), (0, "UTC", ""))
            self.assertIsNone(made["annotations_dir"])
            if not note:
                code, made = self.run_main(["--tz", "Europe/Berlin"])
                self.assertEqual((code, made["tz"], made["tz_note"]), (0, "Europe/Berlin", ""))
            with mock.patch.object(data.timeutil, "validate_tz", side_effect=OSError("icu.dll")):
                code, made = self.run_main(["--tz", "Europe/Berlin"])
                self.assertEqual((code, made["tz"], made["tz_note"]), (0, "UTC", data.NO_ZONE_RULES_SENTENCE))

        def test_a_zone_that_is_not_known_gives_a_plain_error_and_exit_code_2_and_never_a_window_or_a_traceback(self):
            if data.resolve_time_zone(None)[1]:
                self.skipTest("this PC has no time zone rules (the Windows library icu.dll): a name cannot be judged here")
            import contextlib
            import io
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                code, made = self.run_main(["--tz", "Nowhere/Atlantis"])
            self.assertEqual(code, 2)
            self.assertEqual(made, {}, "nothing was opened")
            self.assertEqual(err.getvalue().strip(), "--tz: The time zone 'Nowhere/Atlantis' is not known. Use a name like Europe/Vienna, Europe/Berlin or UTC.")
            self.assertNotIn("Traceback", err.getvalue() + out.getvalue())

    # ------------------------------------------------------------------------------------------------------------------------ the window
    def send_mouse(widget, kind: str, x: float, y: float, button=Qt.MouseButton.LeftButton, mods=Qt.KeyboardModifier.NoModifier) -> None:
        """A mouse event made here and sent to `widget` (never through the operating system: the pointer of the PC does not move)."""
        pos = QPointF(x, y)
        glob = QPointF(widget.mapToGlobal(pos.toPoint()))
        if kind == "move":
            ev = QMouseEvent(QEvent.Type.MouseMove, pos, glob, Qt.MouseButton.NoButton, button, mods)
        elif kind == "release":
            ev = QMouseEvent(QEvent.Type.MouseButtonRelease, pos, glob, button, Qt.MouseButton.NoButton, mods)
        else:
            ev = QMouseEvent({"press": QEvent.Type.MouseButtonPress, "double": QEvent.Type.MouseButtonDblClick}[kind], pos, glob, button, button, mods)
        QApplication.sendEvent(widget, ev)

    class WindowCase(MarksCase):
        """A main window on the made-up recording with a scripted player (no decoder), its marks folder in a throw-away folder."""

        @classmethod
        def setUpClass(cls):
            cls.app = qt_app()
            cls.tm = appearance.ThemeManager(cls.app, "light")

        @classmethod
        def tearDownClass(cls):
            cls.app.setStyleSheet("")
            theme.set_current(theme.LIGHT)

        def setUp(self):
            super().setUp()
            self.tm.set_choice("light")
            self.win = self.make_window(self.folder)
            self.ctl, self.tl, self.panel, self.marks = self.win.ctl, self.win.timeline, self.win.marks_panel, self.win.marks
            self.marks.messageRaised.connect(lambda level, text: self.said.append((level, text)))

        def make_window(self, folder, settings=None, rec=None):
            rec = rec or self.rec
            ctl = Controller(rec, player=helpers.FakePlayer(rec.frame_ms, auto=True))
            win = MainWindow(rec, self.tm, settings_path=settings, controller=ctl, marks_dir=folder)
            win.marks_actions.close_prompt = lambda parent, text: True
            win.marks._retry_ms = 60
            win.marks._debounce_ms = 10
            win.setAnimated(False)
            win.show()
            pump(None)
            win.docks["marks"].raise_()
            win.activateWindow()
            pump(lambda: QApplication.activeWindow() is win, 1.0)
            self._windows = getattr(self, "_windows", []) + [win]
            return win

        def dispose(self, win):
            """Close a window and delete it (a window that is only hidden would still hold its application wide shortcuts for the next test)."""
            win.close()
            win.setParent(None)
            win.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        def tearDown(self):
            for w in getattr(self, "_windows", []):
                self.dispose(w)
            self._windows = []
            self.win = self.ctl = self.tl = self.panel = self.marks = None
            super().tearDown()
            pump(None)

        # ---- helpers
        def key(self, key, mods=Qt.KeyboardModifier.NoModifier, widget=None):
            QTest.keyClick(widget or self.win, key, mods)

        def seek(self, ms):
            self.ctl.seek_time(ms)
            pump(None)

        def mark_row_y(self, row=0):
            r = self.tl._mark_rows()[row]
            return r[2] + r[3] / 2.0

        def click_on(self, x, y=None, kind="click"):
            y = self.mark_row_y() if y is None else y
            send_mouse(self.tl, "press", x, y)
            send_mouse(self.tl, "release", x, y)

        def drag(self, x0, x1, y=None, steps=6, release=True):
            y = self.mark_row_y() if y is None else y
            send_mouse(self.tl, "press", x0, y)
            for k in range(1, steps + 1):
                send_mouse(self.tl, "move", x0 + (x1 - x0) * k / steps, y)
            if release:
                send_mouse(self.tl, "release", x1, y)

    class DockAndMenuTests(WindowCase):
        def test_the_marks_dock_is_a_panel_like_the_others_in_the_view_menu_the_marks_menu_and_the_layout(self):
            D = self.win.docks
            self.assertIn("marks", D)
            self.assertEqual((D["marks"].objectName(), D["marks"].windowTitle()), ("dock_marks", "Marks"))
            self.assertIsNotNone(D["marks"].titleBarWidget())
            self.assertIn(D["marks"].toggleViewAction(), self.win.menu_view.actions())
            self.assertEqual(self.win.menu_marks.title(), "&Marks")
            texts = [a.text() for a in self.win.menu_marks.actions() if a.text()]
            for want in ("Add a mark at the playhead", "Add a 3-second stretch at the playhead", "Delete the selected mark", "Undo", "Redo", "Export the marks as CSV...", "Labels for the keys 1 to 9..."):
                self.assertIn(want, texts)
            self.win.reset_layout()
            pump(None)
            self.assertIn("dock_marks", [x.objectName() for x in self.win.tabifiedDockWidgets(D["signals"])], "a tab beside the signals list")
            D["signals"].raise_()
            pump(None)
            D["marks"].setFloating(True)
            pump(None)
            self.assertTrue(D["marks"].isFloating())
            self.win.reset_layout()
            pump(None)
            self.assertFalse(D["marks"].isFloating(), "Reset layout puts it back")
            self.assertFalse(D["marks"].isHidden())

        def test_the_layout_that_is_saved_holds_the_marks_dock_and_restores_it(self):
            settings = Path(STATE["tmp"].name) / f"layout_{_COUNTER[0]}.ini"
            win = self.make_window(new_folder(), settings=settings)
            D = win.docks
            D["marks"].setFloating(True)
            D["marks"].resize(330, 380)
            D["marks"].move(60, 60)
            pump(None)
            win.save_layout()
            D["marks"].setFloating(False)
            pump(None)
            self.assertFalse(D["marks"].isFloating())
            self.assertTrue(win.restore_layout())
            pump(None)
            self.assertTrue(D["marks"].isFloating(), "back where it was saved")
            self.assertEqual(win.docks["marks"].widget(), win.marks_panel)

        def test_the_timeline_row_of_the_marks_fits_into_the_default_layout(self):
            self.win.reset_layout()
            pump(None, 0.3)
            rows = self.tl.rows()
            kinds = [r[0] for r in rows]
            self.assertEqual(kinds[-1], "mark")
            self.assertEqual(rows[-1][1], "Annotation")
            bottom = max(y + h for _k, _n, y, h in rows)
            self.assertLessEqual(bottom + 8, self.tl.height(), f"the last row ends at {bottom}, the widget is {self.tl.height()} high")
            self.assertEqual(rows[-1][3], MARK_ROW_H)

        def test_the_window_title_bar_and_status_bar_say_what_happened(self):
            self.win.marks.say("warn", "A sentence for the status bar.")
            self.assertEqual(self.win.statusBar().currentMessage(), "A sentence for the status bar.")

    class KeyTests(WindowCase):
        def test_the_keys_a_shift_a_1_to_9_delete_and_undo_redo_work_in_the_window(self):
            self.seek(float(self.rec.frame_ms[60]))
            at = self.ctl.playhead_ms
            self.key(Qt.Key.Key_A)
            self.assertEqual([(m["t0_ms"], m["t1_ms"]) for m in self.marks.items()], [(at, None)])
            self.assertEqual(self.marks.selected, self.marks.items()[0]["id"], "the new mark is selected, so that a number key can label it")
            self.key(Qt.Key.Key_2)
            self.assertEqual(self.marks.items()[0]["label"], "Shade")
            self.seek(8000.0)
            self.key(Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual([(m["t0_ms"], m["t1_ms"]) for m in self.marks.items()][1], (8000.0, 11000.0))
            self.assertEqual(self.marks.count, 2)
            self.key(Qt.Key.Key_Delete)
            self.assertEqual(self.marks.count, 1)
            self.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.marks.count, 2)
            self.key(Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.marks.count, 1)
            self.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(self.marks.count, 1, "Ctrl+Shift+Z is redo as well")
            self.marks.select(None)
            self.seek(20_000.0)
            self.key(Qt.Key.Key_3)
            self.assertEqual([m["label"] for m in self.marks.items()][-1], "Crossing", "with nothing selected a number key marks the playhead with its label")
            self.assertTrue(self.marks.flush())
            self.assertEqual(len(read_back(self.folder).items()), 2)

        def test_a_key_that_is_held_down_makes_one_mark_and_the_actions_say_so(self):
            for a in (*self.win.marks_actions.labels, self.win.marks_actions.add_point, self.win.marks_actions.add_span, self.win.marks_actions.delete):
                self.assertFalse(a.autoRepeat(), a.text())
            self.assertEqual(self.win.marks_actions.add_point.shortcut().toString(), "A")
            self.assertEqual(self.win.marks_actions.add_span.shortcut().toString(), "Shift+A")
            self.assertEqual([a.shortcut().toString() for a in self.win.marks_actions.labels], [str(n) for n in range(1, 10)])
            self.assertEqual(self.win.marks_actions.undo.shortcut().toString(), "Ctrl+Z")
            self.assertEqual([k.toString() for k in self.win.marks_actions.redo.shortcuts()], ["Ctrl+Y", "Ctrl+Shift+Z"])

        def test_a_text_field_keeps_its_letters_digits_delete_and_undo_and_no_mark_is_made(self):
            m = self.marks.add_point(5000, "keep")
            self.marks.select(m["id"])
            pump(None)
            self.win.docks["marks"].raise_()
            pump(None)
            edit = self.panel.label_edit
            edit.setFocus()
            edit.selectAll()
            QTest.keyClicks(edit, "a1A2")
            self.assertEqual(edit.text(), "a1A2")
            QTest.keyClick(edit, Qt.Key.Key_Delete)
            QTest.keyClick(edit, Qt.Key.Key_Home)
            QTest.keyClick(edit, Qt.Key.Key_Delete)
            self.assertEqual(edit.text(), "1A2")
            QTest.keyClick(edit, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertNotEqual(edit.text(), "1A2", "Ctrl+Z undid the text, not a mark")
            edit.setText("keep")                                           # put it back: leaving a field saves what it holds, and this test is about keys
            note = self.panel.note_edit
            note.setFocus()
            QTest.keyClicks(note, "a1 note A")
            self.assertEqual(note.toPlainText(), "a1 note A")
            QTest.keyClick(note, Qt.Key.Key_Home)
            QTest.keyClick(note, Qt.Key.Key_Delete)
            self.assertEqual(note.toPlainText(), "1 note A")
            note.setPlainText("")
            for box in (self.panel.start_edit, self.panel.lane_combo.lineEdit()):
                was = box.text()
                box.setFocus()
                box.selectAll()
                QTest.keyClicks(box, "a1")
                self.assertEqual(box.text(), "a1")
                box.setText(was)
            self.assertEqual((self.marks.count, self.marks.get(m["id"])["label"], len(self.marks._undo)), (1, "keep", 1), "no mark made, none deleted or changed by those keys")

        def test_the_keys_do_nothing_for_a_recording_whose_marks_are_off_and_delete_does_nothing_with_nothing_selected(self):
            self.assertFalse(self.win.marks_actions.delete.isEnabled())
            self.key(Qt.Key.Key_Delete)
            self.assertEqual(self.marks.count, 0)
            self.dispose(self.win)                                          # two windows would both own the keys
            self._windows.remove(self.win)
            off = self.make_window(new_folder(), rec=data.Recording(**{**self.rec.__dict__, "session": None}))
            self.assertFalse(off.marks.enabled)
            QTest.keyClick(off, Qt.Key.Key_A)
            self.assertEqual(off.marks.count, 0)
            self.assertFalse(off.marks_actions.add_point.isEnabled())
            self.assertIn("no identifier", off.marks_panel.hint.text())
            self.assertIn("Marks are off", off.marks_panel.state_label.text())
            self.assertFalse(off.timeline.mark_lanes(), "no row for marks that are off")

    class PanelTests(WindowCase):
        def make(self):
            self.marks.add_point(2000, "Sun", note="first note\nsecond line")
            self.marks.add_span(5000, 9500, "Crossing", lane="Street")
            self.marks.add_point(12_000, "")
            self.marks.select(None)
            pump(None)

        def test_the_list_shows_time_label_lane_and_note_and_a_click_jumps_the_playhead(self):
            self.make()
            model = self.panel.model
            self.assertEqual(model.rowCount(), 3)
            cells = [[model.index(r, c).data() for c in range(4)] for r in range(3)]
            self.assertEqual(cells[0], ["0:02.000", "Sun", "Annotation", "first note"])
            self.assertEqual(cells[1], ["0:05.000 - 0:09.500", "Crossing", "Street", ""])
            self.assertEqual(model.index(0, 0).data(Qt.ItemDataRole.UserRole), self.marks.items()[0]["id"])
            self.assertEqual(cells[2][1], "(no label)")
            self.assertEqual(self.panel.count_label.text(), "3 marks")
            view = self.panel.table.viewport()
            rect = self.panel.table.visualRect(model.index(1, 1))
            QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=rect.center())
            pump(lambda: self.ctl.playhead_ms == 5000.0)
            self.assertEqual(self.ctl.playhead_ms, 5000.0)
            self.assertEqual(self.ctl.target_index, self.rec.frame_index_at(5000.0), "the picture of the frame that the mark is on")
            self.assertEqual(self.marks.get(self.marks.selected)["label"], "Crossing")
            pump(lambda: self.panel.label_edit.text() == "Crossing")
            self.assertEqual(self.panel.label_edit.text(), "Crossing")
            self.assertEqual(self.panel.start_edit.text(), "0:05.000")
            self.assertEqual(self.panel.end_edit.text(), "0:09.500")
            self.assertTrue(self.panel.has_end.isChecked())
            self.assertEqual(self.panel.lane_combo.currentText(), "Street")

        def test_the_list_can_be_used_with_the_keyboard_alone(self):
            self.make()
            table = self.panel.table
            table.setFocus()
            table.setCurrentIndex(self.panel.model.index(0, 0))
            pump(lambda: self.ctl.playhead_ms == 2000.0)
            QTest.keyClick(table, Qt.Key.Key_Down)
            pump(lambda: self.ctl.playhead_ms == 5000.0)
            self.assertEqual((table.currentIndex().row(), self.ctl.playhead_ms), (1, 5000.0), "the arrow keys walk through the marks and the playhead follows")
            self.assertEqual(self.marks.get(self.marks.selected)["label"], "Crossing")
            pump(lambda: self.panel.label_edit.text() == "Crossing")
            QTest.keyClick(table, Qt.Key.Key_Return)
            self.assertTrue(self.panel.label_edit.hasFocus(), "Enter goes to the label of the mark")
            table.setFocus()
            QTest.keyClick(table, Qt.Key.Key_Delete)
            self.assertEqual([m["label"] for m in self.marks.items()], ["Sun", ""], "Delete removes the mark that the list shows as selected")
            QTest.keyClick(table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.marks.count, 3)

        def test_selecting_in_the_timeline_selects_the_row_without_moving_the_playhead(self):
            self.make()
            self.seek(1.0)
            self.marks.select(self.marks.items()[2]["id"])
            pump(None)
            self.assertEqual(self.panel.table.currentIndex().row(), 2)
            self.assertEqual(self.ctl.playhead_ms, 1.0)

        def test_the_form_changes_a_mark_with_one_undo_step_per_field(self):
            self.make()
            first = self.marks.items()[0]
            self.marks.select(first["id"])
            pump(None)
            steps = len(self.marks._undo)
            self.panel.label_edit.setFocus()
            self.panel.label_edit.selectAll()
            QTest.keyClicks(self.panel.label_edit, "Waiting")
            QTest.keyClick(self.panel.label_edit, Qt.Key.Key_Return)
            self.assertEqual(self.marks.get(first["id"])["label"], "Waiting")
            self.assertEqual(len(self.marks._undo), steps + 1)
            self.panel.lane_combo.setEditText("Garden")
            self.panel.lane_combo.lineEdit().editingFinished.emit()
            self.assertEqual(self.marks.get(first["id"])["lane"], "Garden")
            self.panel.lane_combo.setEditText("   ")
            self.panel.lane_combo.lineEdit().editingFinished.emit()
            self.assertEqual(self.marks.get(first["id"])["lane"], "Annotation", "an empty lane is the default lane")
            self.panel.note_edit.setPlainText("a new note")
            self.panel.note_edit.editingFinished.emit()
            self.assertEqual(self.marks.get(first["id"])["note"], "a new note")
            self.panel.start_edit.setText("0:03.250")
            self.panel.start_edit.editingFinished.emit()
            self.assertEqual(self.marks.get(first["id"])["t0_ms"], 3250.0)
            self.seek(4000.0)
            self.panel.start_here.click()
            self.assertEqual(self.marks.get(first["id"])["t0_ms"], 4000.0)
            self.assertEqual(self.panel.start_edit.text(), "0:04.000")
            self.assertFalse(self.panel.end_edit.isEnabled(), "a point has no end")
            self.panel.has_end.click()
            got = self.marks.get(first["id"])
            self.assertEqual((got["t0_ms"], got["t1_ms"]), (4000.0, 7000.0), "a stretch of 3 s from the start")
            self.assertTrue(self.panel.end_edit.isEnabled())
            self.seek(6500.0)
            self.panel.end_here.click()
            self.assertEqual(self.marks.get(first["id"])["t1_ms"], 6500.0)
            self.panel.has_end.click()
            self.assertIsNone(self.marks.get(first["id"])["t1_ms"])
            for _ in range(10):
                self.panel.btn_undo.click()
            self.assertEqual(self.marks.items()[0]["label"], "Sun", "ten undo steps bring the first mark back as it was made")
            self.assertEqual((self.marks.items()[0]["t0_ms"], self.marks.items()[0]["t1_ms"], self.marks.items()[0]["lane"]), (2000.0, None, "Annotation"))

        def test_a_time_that_cannot_be_read_is_said_and_the_field_shows_the_old_time_again(self):
            self.make()
            first = self.marks.items()[0]
            self.marks.select(first["id"])
            pump(None)
            self.panel.start_edit.setText("soon")
            self.panel.start_edit.editingFinished.emit()
            self.assertIn("start time could not be read", self.last_message())
            self.assertEqual(self.marks.get(first["id"])["t0_ms"], 2000.0)
            self.assertEqual(self.panel.start_edit.text(), "0:02.000")

        def test_the_list_under_the_label_gives_the_labels_of_the_keys_and_a_pick_sets_the_label(self):
            self.make()
            first = self.marks.items()[0]
            self.marks.select(first["id"])
            pump(None)
            items = [self.panel.label_combo.itemText(i) for i in range(self.panel.label_combo.count())]
            self.assertEqual(items, [f"{n}   {label}" for n, label in enumerate(DEFAULT_PRESETS, 1)])
            self.panel.label_combo.setCurrentIndex(4)
            self.panel.label_combo.activated.emit(4)
            self.assertEqual(self.marks.get(first["id"])["label"], "Indoors", "the label alone, without the number of its key")
            self.marks.set_presets(["One", "Two"])
            self.assertEqual(self.panel.label_combo.itemText(0), "1   One")
            self.assertEqual(self.panel.label_combo.itemText(5), "6   (empty)")

        def test_the_buttons_do_what_the_keys_do_and_know_when_they_cannot(self):
            self.assertFalse(self.panel.btn_delete.isEnabled())
            self.assertFalse(self.panel.btn_undo.isEnabled())
            self.seek(3000.0)
            self.panel.btn_add.click()
            self.assertEqual(self.marks.count, 1)
            self.assertTrue(self.panel.btn_delete.isEnabled() and self.panel.btn_undo.isEnabled())
            self.panel.btn_span.click()
            self.assertEqual(self.marks.count, 2)
            self.panel.btn_delete.click()
            self.assertEqual(self.marks.count, 1)
            self.panel.btn_undo.click()
            self.assertEqual(self.marks.count, 2)
            self.assertTrue(self.panel.btn_undo.isEnabled())
            self.panel.btn_undo.click()
            self.panel.btn_undo.click()
            self.assertFalse(self.panel.btn_undo.isEnabled())
            self.assertTrue(self.panel.btn_redo.isEnabled())
            self.panel.btn_redo.click()
            self.assertEqual(self.marks.count, 1)

        def test_the_save_state_and_the_place_of_the_notes_are_shown_in_plain_words(self):
            self.assertEqual(self.panel.state_label.text(), "Saved")
            self.assertEqual(self.panel.folder_label.full_text, f"Notes are saved in {self.folder}")
            self.assertIn("Notes are saved in", self.panel.folder_label.text())
            self.assertEqual(self.panel.folder_label.toolTip(), f"Notes are saved in {self.folder}")
            self.marks.add_point(100, "x")
            self.assertEqual(self.panel.state_label.text(), "Saving...")
            self.settled(self.marks)
            self.assertEqual(self.panel.state_label.text(), "Saved")
            self.assertFalse(self.panel.try_again.isVisibleTo(self.panel))
            self.marks._file.replace = mock.Mock(side_effect=annotations.StoreError("The disk is full."))
            self.marks.add_point(200, "y")
            self.assertTrue(pump(lambda: self.panel.state_label.text() == "Not saved: The disk is full.", 3.0), self.panel.state_label.text())
            self.assertTrue(self.panel.try_again.isVisibleTo(self.panel))
            self.assertEqual(self.win.statusBar().currentMessage(), self.last_message())
            self.assertIn("The disk is full.", self.last_message())

        def test_a_mark_of_the_stimulus_part_is_shown_but_its_form_is_read_only(self):
            folder = new_folder()
            seed(folder, [item("stim-0a1b2c3d-1", 3000, 4000, label="Flash", lane="Stimulus")])
            win = self.make_window(folder)
            win.marks.select("stim-0a1b2c3d-1")
            pump(None)
            self.assertFalse(win.marks_panel.form.isEnabled())
            self.assertEqual(win.marks_panel.hint.text(), READ_ONLY_TEXT)
            self.assertFalse(win.marks_actions.delete.isEnabled())
            self.assertEqual(win.marks_panel.model.index(0, 1).data(), "Flash")
            self.assertEqual(win.timeline.mark_lanes(), ["Annotation", "Stimulus"])

        def test_exporting_writes_the_csv_file_the_browser_viewer_makes_and_says_so(self):
            self.make()
            target = Path(STATE["tmp"].name) / f"export_{_COUNTER[0]}.csv"
            asked = []
            self.win.marks_actions.save_dialog = lambda parent, name: asked.append(name) or str(target)
            self.win.marks_actions.export_csv.trigger()
            self.assertEqual(asked, ["gazewake_annotations.csv"])
            self.assertEqual(target.read_bytes(), self.marks.csv_bytes())
            self.assertTrue(pump(lambda: True))
            self.assertTrue(self.last_message().startswith("Saved 3 marks to "), self.last_message())
            self.assertIn("UTC", self.last_message())
            self.said.clear()
            self.win.marks_actions.save_dialog = lambda parent, name: ""
            other = Path(STATE["tmp"].name) / f"export_none_{_COUNTER[0]}.csv"
            self.win.marks_actions.export_csv.trigger()
            self.assertFalse(other.exists())
            self.assertEqual(self.said, [], "closing the dialog says nothing and writes nothing")
            self.win.marks_actions.save_dialog = lambda parent, name: str(Path(STATE["tmp"].name))      # a folder cannot be written as a file
            self.win.marks_actions.export_csv.trigger()
            self.assertIn("could not be saved there", self.last_message())
            self.assertEqual(self.said[-1][0], "error")

        def test_the_labels_dialog_changes_the_keys_and_goes_back_to_the_standard_labels(self):
            dlg = LabelsDialog(self.marks, self.win)
            self.assertEqual([e.text() for e in dlg.edits], list(DEFAULT_PRESETS))
            dlg.edits[0].setText("Bright")
            dlg.edits[8].setText("")
            dlg.save_button.click()
            self.assertEqual(self.marks.presets()[0], "Bright")
            self.assertEqual(self.marks.presets()[8], "")
            self.assertFalse(self.win.marks_actions.labels[8].isEnabled(), "an empty label turns its key off")
            dlg2 = LabelsDialog(self.marks, self.win)
            dlg2.reset_button.click()
            self.assertEqual([e.text() for e in dlg2.edits], list(DEFAULT_PRESETS))
            dlg2.save_button.click()
            self.assertEqual(self.marks.presets(), list(DEFAULT_PRESETS))

        def test_closing_the_window_writes_what_waits_and_asks_when_that_is_not_possible(self):
            folder = new_folder()
            win = self.make_window(folder)
            win.marks._debounce_ms = 10_000
            win.marks.add_point(500, "waits")
            self.assertFalse(read_back(folder).items())
            win.close()
            self.assertEqual([m["label"] for m in read_back(folder).items()], ["waits"], "the close wrote it")
            bad = self.make_window(new_folder())
            bad.marks._file.replace = mock.Mock(side_effect=annotations.StoreError("The disk is full."))
            bad.marks.add_point(500, "stuck")
            asked = []
            bad.marks_actions.close_prompt = lambda parent, text: asked.append(text) or False
            bad.close()
            self.assertTrue(bad.isVisible(), "the person chose to stay")
            self.assertEqual(len(asked), 1)
            self.assertIn("The disk is full.", asked[0])
            self.assertEqual(bad.marks.count, 1)
            bad.marks_actions.close_prompt = lambda parent, text: True
            bad.close()
            self.assertFalse(bad.isVisible())

        # ---- text typed into the form and not confirmed
        def select_and_type(self, win, ident, text):
            """Select a mark, put the cursor in its label field and type `text` over the label, without Enter and without leaving the field."""
            win.marks.select(ident)
            win.marks_panel.refresh()
            pump(None)
            win.marks_panel.label_edit.setFocus()
            pump(None)
            win.marks_panel.label_edit.selectAll()
            QTest.keyClicks(win.marks_panel.label_edit, text)

        def test_a_label_typed_but_not_confirmed_is_in_the_file_when_the_window_closes_and_nothing_runs_after_that(self):
            folder = new_folder()
            win = self.make_window(folder)
            win.marks._debounce_ms = 60_000                                # the delayed save never fires in this test: only the close can write
            a = win.marks.add_point(10_000, "alpha")
            win.marks._debounce.stop()
            self.assertTrue(win.marks.flush())
            self.select_and_type(win, a["id"], "typed then closed")
            self.assertEqual(win.marks.get(a["id"])["label"], "alpha", "not confirmed yet")
            steps = len(win.marks._undo)
            win.close()                                                    # and no event loop runs afterwards: the program may end right here
            self.assertEqual([m["label"] for m in read_back(folder).items()], ["typed then closed"])
            self.assertEqual(len(win.marks._undo), steps + 1, "one undo step, and the focus-out that follows the close adds none")
            self.assertFalse(win.marks.dirty)

        def test_what_was_typed_is_written_when_the_application_ends_without_the_window_being_closed(self):
            folder = new_folder()
            win = self.make_window(folder)
            win.marks._debounce_ms = 60_000
            a = win.marks.add_point(10_000, "alpha")
            win.marks._debounce.stop()
            self.assertTrue(win.marks.flush())
            self.select_and_type(win, a["id"], "typed then the program ended")
            guard = QTimer()                                               # a test that never ends its loop must not hang
            guard.setSingleShot(True)
            guard.timeout.connect(self.app.quit)
            guard.start(20_000)
            self.addCleanup(guard.stop)
            QTimer.singleShot(0, self.app.quit)                            # the loop ends at once, as when the last window is gone
            self.app.exec()
            self.assertEqual([m["label"] for m in read_back(folder).items()], ["typed then the program ended"])

        def test_the_form_changes_only_what_was_typed_and_a_time_that_is_shown_rounded_is_never_rewritten(self):
            self.make()
            odd = self.marks.add_point(12_345.678, "odd")                  # the form shows 0:12.346
            self.settled(self.marks)
            self.marks.select(odd["id"])
            self.panel.refresh()
            pump(None)
            self.assertEqual(self.panel.start_edit.text(), "0:12.346", "the form rounds to the millisecond")
            self.assertNotEqual(parse_time(self.panel.start_edit.text()), 12_345.678, "so writing the shown text back would change the mark")
            steps = len(self.marks._undo)
            self.assertFalse(self.panel.apply_form(), "nothing was typed")
            self.assertEqual(self.marks.get(odd["id"])["t0_ms"], 12_345.678)
            self.assertEqual(len(self.marks._undo), steps)
            self.assertFalse(self.marks.dirty)
            self.panel.label_edit.setText("typed")
            self.panel.note_edit.setPlainText("a note")
            self.panel.start_edit.setText("0:20.5")
            self.assertTrue(self.panel.apply_form())
            got = self.marks.get(odd["id"])
            self.assertEqual((got["label"], got["note"], got["t0_ms"]), ("typed", "a note", 20_500.0))
            self.assertEqual(len(self.marks._undo), steps + 1, "all the fields are ONE undo step")
            self.marks.undo()
            got = self.marks.get(odd["id"])
            self.assertEqual((got["label"], got["note"], got["t0_ms"]), ("odd", "", 12_345.678))

        def test_the_form_keeps_the_rules_of_the_start_and_the_end_of_a_stretch(self):
            self.make()
            span = self.marks.items()[1]                                   # 5.000 - 9.500
            self.marks.select(span["id"])
            self.panel.refresh()
            pump(None)
            self.panel.start_edit.setText("0:10")                          # after the end: the end goes along
            self.assertTrue(self.panel.apply_form())
            got = self.marks.get(span["id"])
            self.assertEqual((got["t0_ms"], got["t1_ms"]), (10_000.0, 10_000.0))
            self.panel.refresh()
            pump(None)
            self.panel.start_edit.setText("0:04")
            self.panel.end_edit.setText("0:08.250")                        # both typed: both are taken
            self.assertTrue(self.panel.apply_form())
            got = self.marks.get(span["id"])
            self.assertEqual((got["t0_ms"], got["t1_ms"]), (4000.0, 8250.0))
            self.panel.refresh()
            pump(None)
            self.panel.end_edit.setText("0:02")                            # before the start: the end is the start
            self.assertTrue(self.panel.apply_form())
            got = self.marks.get(span["id"])
            self.assertEqual((got["t0_ms"], got["t1_ms"]), (4000.0, 4000.0))
            self.panel.refresh()
            pump(None)
            self.panel.start_edit.setText("soon")
            self.assertFalse(self.panel.apply_form(), "a time that cannot be read changes nothing")
            self.assertIn("start time could not be read", self.last_message())

        def test_what_was_typed_is_in_the_file_that_the_export_writes(self):
            self.make()
            first = self.marks.items()[0]
            self.select_and_type(self.win, first["id"], "typed for the export")
            target = Path(STATE["tmp"].name) / f"export_typed_{_COUNTER[0]}.csv"
            self.win.marks_actions.save_dialog = lambda parent, name: str(target)
            self.win.marks_actions.export_csv.trigger()
            self.assertIn(b"typed for the export", target.read_bytes())

        def test_the_export_message_names_the_zone_and_a_pc_without_time_zone_rules_says_so_once_in_the_status_bar_and_in_the_message(self):
            sentence = data.NO_ZONE_RULES_SENTENCE
            rec = data.load(STATE["zip"], tz="UTC", tz_note=sentence, annotations_dir=new_folder("sh"))
            self.assertEqual(rec.tz_note, sentence)
            win = self.make_window(new_folder(), rec=rec)
            self.assertEqual(win.marks.notices.count(sentence), 1)
            self.assertEqual(win.statusBar().currentMessage(), sentence)
            win.marks.add_point(1000, "x")
            target = Path(STATE["tmp"].name) / f"export_zone_{_COUNTER[0]}.csv"
            win.marks_actions.save_dialog = lambda parent, name: str(target)
            win.marks.messageRaised.connect(lambda level, text: self.said.append((level, text)))
            win.marks_actions.export_csv.trigger()
            self.assertTrue(self.last_message().startswith("Saved 1 mark to "), self.last_message())
            self.assertTrue(self.last_message().endswith(" " + sentence), self.last_message())
            self.assertEqual(self.last_message().count(sentence), 1)
            self.assertNotIn("local time in", self.last_message())
            plain = data.load(STATE["zip"], tz="UTC", annotations_dir=new_folder("sh"))                 # asked for UTC: nothing to apologise for
            self.assertEqual(MarkStore.for_recording(plain, new_folder()).notices, [])
            self.assertEqual(zone_sentence(MarkStore.for_recording(plain, new_folder())), "The clock times in it are UTC.")

        def test_the_export_message_names_the_zone_that_the_clock_times_are_in(self):
            zone, note = data.resolve_time_zone(None)
            if note:
                self.skipTest("this PC has no time zone rules (the Windows library icu.dll): see the fallback test")
            rec = data.load(STATE["zip"], tz=zone, annotations_dir=new_folder("sh"))
            win = self.make_window(new_folder(), rec=rec)
            win.marks.add_point(1000, "x")
            target = Path(STATE["tmp"].name) / f"export_vienna_{_COUNTER[0]}.csv"
            win.marks_actions.save_dialog = lambda parent, name: str(target)
            win.marks.messageRaised.connect(lambda level, text: self.said.append((level, text)))
            win.marks_actions.export_csv.trigger()
            self.assertTrue(self.last_message().endswith(f" The clock times in it are local time in {server.DEFAULT_TZ}."), self.last_message())
            self.assertEqual(win.marks.notices, [])

    # ------------------------------------------------------------------------------------------------------------------------ the rows of marks on the timeline
    class TimelineTests(WindowCase):
        def span(self):
            return self.tl.v1 - self.tl.v0

        def test_a_click_on_an_empty_place_moves_the_playhead_and_deselects_and_a_click_on_a_mark_only_selects(self):
            a = self.marks.add_point(10_000, "p")
            self.marks.select(None)
            pump(None)
            self.seek(1.0)
            x = self.tl.x_at(25_000.0)
            self.click_on(x)
            self.assertAlmostEqual(self.ctl.playhead_ms, 25_000.0, delta=self.span() / self.tl.plot_w() * 1.5)
            self.assertIsNone(self.marks.selected)
            before = self.ctl.playhead_ms
            self.click_on(self.tl.x_at(10_000.0))
            self.assertEqual(self.marks.selected, a["id"])
            self.assertEqual(self.ctl.playhead_ms, before, "selecting a mark leaves the playhead where it is")
            self.click_on(self.tl.x_at(30_000.0))
            self.assertIsNone(self.marks.selected)

        def test_dragging_a_point_moves_it_as_one_undo_step_and_one_save(self):
            a = self.marks.add_point(10_000, "p")
            self.settled(self.marks)
            steps = len(self.marks._undo)
            ppm = self.tl.plot_w() / self.span()
            self.drag(self.tl.x_at(10_000.0), self.tl.x_at(10_000.0) + 5.0 * 1000 * ppm)
            self.assertAlmostEqual(self.marks.get(a["id"])["t0_ms"], 15_000.0, delta=2.0 / ppm)
            self.assertEqual(len(self.marks._undo), steps + 1)
            self.settled(self.marks)
            self.assertAlmostEqual(read_back(self.folder).items()[0]["t0_ms"], 15_000.0, delta=2.0 / ppm)
            self.marks.undo()
            self.assertEqual(self.marks.get(a["id"])["t0_ms"], 10_000.0)

        def test_dragging_the_body_and_the_ends_of_a_stretch_moves_and_resizes_it_inside_the_recording(self):
            a = self.marks.add_span(10_000, 14_000, "s")
            self.settled(self.marks)
            ppm = self.tl.plot_w() / self.span()
            x0, x1 = self.tl.x_at(10_000.0), self.tl.x_at(14_000.0)
            self.drag((x0 + x1) / 2.0, (x0 + x1) / 2.0 + 2000 * ppm)                     # the body: moves, keeps its length
            m = self.marks.get(a["id"])
            self.assertAlmostEqual(m["t0_ms"], 12_000.0, delta=3.0 / ppm)
            self.assertAlmostEqual(m["t1_ms"] - m["t0_ms"], 4000.0, delta=1e-6)
            x0, x1 = self.tl.x_at(m["t0_ms"]), self.tl.x_at(m["t1_ms"])
            self.drag(x1 - 2.0, x1 - 2.0 + 1000 * ppm)                                    # the right end: 2 px inside it
            m2 = self.marks.get(a["id"])
            self.assertEqual(m2["t0_ms"], m["t0_ms"])
            self.assertAlmostEqual(m2["t1_ms"], m["t1_ms"] + 1000.0, delta=1e-6)
            self.drag(x0 + 2.0, x0 + 2.0 - 1500 * ppm)                                    # the left end
            m3 = self.marks.get(a["id"])
            self.assertAlmostEqual(m3["t0_ms"], m["t0_ms"] - 1500.0, delta=1e-6)
            self.assertEqual(m3["t1_ms"], m2["t1_ms"])
            mid = (self.tl.x_at(m3["t0_ms"]) + self.tl.x_at(m3["t1_ms"])) / 2.0
            self.drag(mid, self.tl.x_at(0.0) - 400.0)                                     # the body, far to the left: stops at the start of the recording
            m4 = self.marks.get(a["id"])
            self.assertEqual(m4["t0_ms"], 0.0)
            self.assertAlmostEqual(m4["t1_ms"] - m4["t0_ms"], m3["t1_ms"] - m3["t0_ms"], delta=1e-6)
            self.drag(self.tl.x_at(m4["t1_ms"]) - 2.0, self.tl.x_at(m4["t0_ms"]) - 300.0)   # the end dragged past the start: a minimum length stays
            m5 = self.marks.get(a["id"])
            self.assertEqual(m5["t0_ms"], 0.0)
            self.assertGreaterEqual(m5["t1_ms"] - m5["t0_ms"], 50.0)

        def test_a_drag_on_an_empty_place_makes_a_stretch_and_a_tiny_drag_is_only_a_click(self):
            ppm = self.tl.plot_w() / self.span()
            self.drag(self.tl.x_at(5000.0), self.tl.x_at(8000.0))
            self.assertEqual(self.marks.count, 1)
            m = self.marks.items()[0]
            self.assertAlmostEqual(m["t0_ms"], 5000.0, delta=1.0 / ppm)
            self.assertAlmostEqual(m["t1_ms"], 8000.0, delta=1.0 / ppm)
            self.assertEqual((m["lane"], m["label"]), ("Annotation", ""))
            self.assertEqual(self.marks.selected, m["id"])
            self.drag(self.tl.x_at(30_000.0), self.tl.x_at(2000.0))                       # right to left: start and end are put in order
            m = self.marks.items()[0]
            self.assertAlmostEqual(m["t1_ms"] - m["t0_ms"], 28_000.0, delta=2.0 / ppm)
            self.drag(self.tl.x_at(20_000.0), self.tl.x_at(20_000.0) + 2.0)
            self.assertEqual(self.marks.count, 2, "two pixels is a click, not a stretch")

        def test_escape_gives_up_a_drag_and_clears_the_selection(self):
            a = self.marks.add_span(10_000, 14_000, "s")
            self.settled(self.marks)
            steps = len(self.marks._undo)
            ppm = self.tl.plot_w() / self.span()
            x = self.tl.x_at(12_000.0)
            self.drag(x, x + 3000 * ppm, release=False)
            self.assertNotEqual(self.marks.get(a["id"])["t0_ms"], 10_000.0)
            self.tl.setFocus()
            QTest.keyClick(self.tl, Qt.Key.Key_Escape)
            self.assertEqual((self.marks.get(a["id"])["t0_ms"], self.marks.get(a["id"])["t1_ms"]), (10_000.0, 14_000.0))
            self.assertEqual(len(self.marks._undo), steps)
            send_mouse(self.tl, "release", x + 3000 * ppm, self.mark_row_y())
            self.assertEqual(self.marks.get(a["id"])["t0_ms"], 10_000.0, "the mouse button going up later changes nothing")
            self.marks.select(a["id"])
            QTest.keyClick(self.tl, Qt.Key.Key_Escape)
            self.assertIsNone(self.marks.selected)

        def test_delete_removes_the_selected_mark_with_the_mouse_and_the_key(self):
            a = self.marks.add_point(10_000, "p")
            self.marks.select(None)
            self.click_on(self.tl.x_at(10_000.0))
            self.assertEqual(self.marks.selected, a["id"])
            self.key(Qt.Key.Key_Delete)
            self.assertEqual(self.marks.count, 0)
            self.assertIsNone(self.marks.selected)

        def test_the_tool_tip_gives_the_label_the_time_and_the_note(self):
            a = self.marks.add_span(10_000, 12_500, "Crossing", note="busy street", lane="Street")
            pump(None)
            x, y = self.tl.x_at(11_000.0), self.mark_row_y(self.tl.mark_lanes().index("Street"))
            tip = self.tl.mark_tip(a)
            for part in ("Crossing", "0:10.000 - 0:12.500", "2.5 s", "Lane: Street", "busy street"):
                self.assertIn(part, tip)
            ev = QMouseEvent(QEvent.Type.MouseMove, QPointF(x, y), QPointF(self.tl.mapToGlobal(QPoint(int(x), int(y)))), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            with mock.patch("gazewake_qt.timeline.QToolTip.showText") as show:
                self.tl._tooltip(ev)
            self.assertEqual(show.call_count, 1)
            self.assertEqual(show.call_args.args[1], tip)
            self.assertEqual(self.tl.mark_tip(item("a", 1, label="")).splitlines()[0], "(no label)")

        def test_a_double_click_on_a_mark_asks_to_edit_it_and_on_an_empty_place_makes_a_point_first(self):
            a = self.marks.add_point(10_000, "p")
            asked = []
            self.tl.markEditRequested.connect(asked.append)
            send_mouse(self.tl, "double", self.tl.x_at(10_000.0), self.mark_row_y())
            self.assertEqual(asked, [a["id"]])
            self.assertEqual(self.marks.count, 1)
            x = self.tl.x_at(20_000.0)
            send_mouse(self.tl, "double", x, self.mark_row_y())
            self.assertEqual(self.marks.count, 2)
            self.assertEqual(asked[-1], self.marks.items()[1]["id"])
            self.assertEqual(asked[-1], self.marks.selected)
            self.tl.set_view(5000.0, 9000.0)                                               # elsewhere on the timeline the old meaning stays: the whole recording
            send_mouse(self.tl, "double", x, 40.0)
            self.assertEqual((self.tl.v0, self.tl.v1), (0.0, self.tl.hi))
            self.assertEqual(self.marks.count, 2)

        def test_the_window_shows_the_form_of_the_mark_that_was_double_clicked_and_puts_the_cursor_in_its_label(self):
            a = self.marks.add_point(10_000, "p")
            self.win.docks["signals"].raise_()
            pump(None)
            send_mouse(self.tl, "double", self.tl.x_at(10_000.0), self.mark_row_y())
            pump(None)
            self.assertTrue(self.win.docks["marks"].isVisible())
            self.assertEqual(self.marks.selected, a["id"])
            self.assertTrue(self.panel.label_edit.hasFocus() or QApplication.focusWidget() is self.panel.label_edit)

        def test_a_mark_of_the_stimulus_part_is_selected_by_a_click_but_never_moved(self):
            folder = new_folder()
            seed(folder, [item("stim-0a1b2c3d-1", 10_000, 14_000, label="Flash", lane="Stimulus")])
            win = self.make_window(folder)
            tl = win.timeline
            row = [r for r in tl._mark_rows() if r[1] == "Stimulus"][0]
            y = row[2] + row[3] / 2
            before = list(win.marks.items())
            for x in (tl.x_at(12_000.0), tl.x_at(10_000.0) + 2.0):
                send_mouse(tl, "press", x, y)
                for k in range(1, 6):
                    send_mouse(tl, "move", x + 40 * k, y)
                send_mouse(tl, "release", x + 200, y)
                self.assertEqual(win.marks.selected, "stim-0a1b2c3d-1")
                self.assertEqual(win.marks.items(), before)
            self.assertIn("stimulus part", tl.mark_tip(before[0]))

        def test_more_lanes_than_rows_share_the_last_row_and_each_lane_has_its_own_row_with_its_name(self):
            for n, lane in enumerate(["Annotation", "Street", "Garden", "Indoors", "Roof", "Sky"]):
                self.marks.add_point(1000 * (n + 1), lane, lane=lane)
            pump(None)
            names = self.tl.mark_lanes()
            self.assertEqual(names, ["Annotation", "Street", "Garden", "Other lanes"])
            self.assertEqual(len(self.tl._mark_rows()), MAX_MARK_ROWS)
            self.assertEqual([self.tl.mark_row_index(m["lane"]) for m in self.marks.items()], [0, 1, 2, 3, 3, 3])
            for m in self.marks.items():
                rect = self.tl.mark_rect(m["id"])
                self.assertIsNotNone(rect, m["lane"])
                row = self.tl._mark_rows()[self.tl.mark_row_index(m["lane"])]
                self.assertTrue(row[2] <= rect.center().y() <= row[2] + row[3])
            pixmap = self.tl.grab()
            self.assertFalse(pixmap.isNull())
            self.marks.select(None)
            send_mouse(self.tl, "press", self.tl.x_at(30_000.0), self._row_y(3))
            send_mouse(self.tl, "move", self.tl.x_at(34_000.0), self._row_y(3))
            send_mouse(self.tl, "release", self.tl.x_at(34_000.0), self._row_y(3))
            self.assertEqual(self.marks.items()[-1]["lane"], "Annotation", "a stretch made in the shared row goes to the default lane")

        def _row_y(self, i):
            r = self.tl._mark_rows()[i]
            return r[2] + r[3] / 2.0

        def test_painting_does_not_fail_with_none_one_five_and_five_thousand_marks_and_draws_only_what_is_in_view(self):
            self.tl.grab()
            self.assertEqual(self.tl.marks_drawn, 0)
            self.marks.add_point(10_000, "one")
            self.tl.grab()
            self.assertEqual(self.tl.marks_drawn, 1)
            for t in (1000, 2000, 3000, 4000):
                self.marks.add_span(t, t + 500, f"s{t}")
            self.tl.grab()
            self.assertEqual(self.tl.marks_drawn, 5)
            folder = new_folder()
            seed(folder, [item(f"m{i:05d}", (i * 7.9) % 39_000, label=f"mark {i}") for i in range(5000)])                  # 5,000 points
            win = self.make_window(folder)
            tl = win.timeline
            self.assertEqual(win.marks.count, 5000)
            tl.grab()
            self.assertGreater(tl.marks_drawn, 0)
            self.assertLessEqual(tl.marks_drawn, tl.plot_w() / 2 + 2, "at most one point per 2-pixel column of a row, however many marks there are")
            tl.set_view(10_000.0, 10_300.0)
            tl.grab()
            in_view = [m for m in win.marks.items() if 10_000.0 <= m["t0_ms"] <= 10_300.0]
            self.assertTrue(0 < len(in_view) < 100, len(in_view))
            self.assertLessEqual(tl.marks_drawn, len(in_view) + 2, "only what is in the visible window is drawn")
            tl.set_view(1.0, 2.0)
            tl.grab()
            other = new_folder()
            seed(other, [item(f"s{i:05d}", (i * 7.9) % 38_000, (i * 7.9) % 38_000 + 1500.0 + (i % 7) * 300.0, label=f"stretch {i}") for i in range(5000)])    # 5,000 long, crowded stretches
            win2 = self.make_window(other)
            win2.timeline.grab()
            self.assertLessEqual(win2.timeline.marks_drawn, 5000)
            win2.marks.select("s00042")
            win2.timeline.grab()
            self.assertGreater(win2.timeline.marks_drawn, 100)

        def test_the_marks_are_drawn_in_a_colour_that_differs_from_the_background_in_both_themes(self):
            a = self.marks.add_point(10_000, "point")
            b = self.marks.add_span(20_000, 30_000, "stretch")
            self.marks.select(None)
            for choice in ("light", "dark"):
                self.tm.set_choice(choice)
                pump(None)
                t = theme.current()
                img = self.tl.grab().toImage()
                for ident in (a["id"], b["id"]):
                    rect = self.tl.mark_rect(ident)
                    cx, cy = int(rect.center().x()), int(rect.center().y())
                    inside = img.pixelColor(cx, cy + (0 if ident == b["id"] else -3))
                    empty = img.pixelColor(int(self.tl.x_at(36_000.0)), cy)
                    self.assertNotEqual(inside.rgb(), empty.rgb(), f"{choice}: the mark {ident} is drawn")
                    distance = sum(abs(x - y) for x, y in zip((inside.red(), inside.green(), inside.blue()), (empty.red(), empty.green(), empty.blue())))
                    self.assertGreater(distance, 30, f"{choice}: clearly different, not only by a rounding")
                at = (int(self.tl.mark_rect(b["id"]).center().x()), int(self.tl.mark_rect(b["id"]).center().y()))
                self.marks.select(b["id"])
                sel = self.tl.grab().toImage().pixelColor(*at)
                self.marks.select(None)
                unsel = self.tl.grab().toImage().pixelColor(*at)
                self.assertNotEqual(sel.rgb(), unsel.rgb(), f"{choice}: the selected mark is highlighted")
                for slot in (1, 5, 3, 4):
                    self.assertGreaterEqual(theme.contrast_ratio(t.series[slot], t.sunken), 3.0, f"{choice}: row colour {slot} against the row")
                self.assertGreaterEqual(theme.contrast_ratio(t.accent_text, t.sunken), 3.0, choice)
                shots = os.environ.get("GAZEWAKE_QT_MARKS_SHOTS")
                if shots:                                                                    # for a look by hand: made-up data only
                    Path(shots).mkdir(parents=True, exist_ok=True)
                    self.win.grab().save(str(Path(shots) / f"window_{choice}.png"))
                    self.panel.grab().save(str(Path(shots) / f"panel_{choice}.png"))

        def test_the_list_and_the_timeline_follow_every_change_even_undo_and_a_merge(self):
            a = self.marks.add_point(10_000, "p")
            pump(None)
            self.assertEqual(self.panel.model.rowCount(), 1)
            self.assertIsNotNone(self.tl.mark_rect(a["id"]))
            self.marks.undo()
            pump(None)
            self.assertEqual(self.panel.model.rowCount(), 0)
            self.assertIsNone(self.tl.mark_rect(a["id"]))
            self.marks.redo()
            pump(None)
            self.settled(self.marks)
            other = read_back(self.folder)
            other.replace([*other.items(), item("zz", 20_000, label="elsewhere")], other.revision)
            self.assertTrue(self.marks.refresh_from_disk())
            pump(None)
            self.assertEqual(self.panel.model.rowCount(), 2)
            self.assertIsNotNone(self.tl.mark_rect("zz"))

    # ------------------------------------------------------------------------------------------------------------------------ the self test and the package rules
    class SelfTestAndRules(WindowCase):
        def test_the_marks_part_of_the_self_test_passes_on_the_made_up_recording(self):
            lines = []
            rep = selftest.Report(lines.append)
            selftest.check_marks(rep, self.win, self.app, Path(STATE["tmp"].name) / f"selftest_shots_{_COUNTER[0]}", shots=False)
            failed = [c for c in rep.checks if not c["ok"]]
            self.assertEqual(failed, [], failed)
            self.assertGreaterEqual(len(rep.checks), 10, lines)

        def test_marks_py_and_the_panel_import_no_player_no_browser_and_no_web_server_modules(self):
            import ast
            for name in ("marks.py", "marks_panel.py"):
                tree = ast.parse((ROOT / "gazewake_qt" / name).read_text(encoding="utf-8"))
                mods = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        mods |= {a.name for a in node.names}
                    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        mods.add(node.module)
                bad = {m for m in mods if m.split(".")[0] in {"av", "http", "socketserver", "urllib", "tkinter"} or m.startswith("PySide6.QtWebEngine") or m.startswith("PySide6.QtMultimedia")}
                self.assertFalse(bad, (name, mods))
            src = (ROOT / "gazewake_qt" / "marks.py").read_text(encoding="utf-8")
            self.assertNotIn("QtWidgets", src, "the model has no widgets")

        def test_the_files_are_plain_ascii_with_lf_line_ends(self):
            for rel in ("gazewake_qt/marks.py", "gazewake_qt/marks_panel.py", "tests/test_qt_marks.py"):
                raw = (ROOT / rel).read_bytes()
                self.assertNotIn(b"\r", raw, rel)
                raw.decode("ascii")


if not HAVE_QT:
    class NeedsPySide6(unittest.TestCase):
        @unittest.skip("PySide6 is not installed here: the model, the panel, the rows of marks on the timeline and the window are tested with the virtual environment of the Qt prototype")
        def test_the_hand_marks_need_pyside6(self):
            pass


if __name__ == "__main__":
    unittest.main(verbosity=1)
