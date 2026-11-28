"""What the person is told on top of the viewer after "Open participant" of the study window, and the time shifts that the viewer saved itself.

The viewer keeps its own time shift for a recording (the map panel's route shift, and the browser viewer's Alignment tab) and adds it to whatever it is given,
also to the times that a change saved with "Fix time" has already moved. So the study window says so. The made-up study, the real scan, preparation and viewer
and the helpers are those of tests/test_study_window.py; everything is made up, and Qt runs offscreen only (the folder of the saved shifts is a temporary one).
Run (the virtual environment of the desktop app):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_handoff.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_study_window as base  # noqa: E402  (sets up the paths and the offscreen platform)
from gazewake_qt import study_corrections, study_jobs  # noqa: E402

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
D1 = base.D1
PLAIN = "P01 - 4 Mar 2031 is open in the viewer window."


class ShiftSentences(unittest.TestCase):
    """study_jobs.after_opening with shifts that the viewer saved (without Qt)."""

    def after(self, shifts, changes=(), link=None, gpx="route.gpx"):
        link = link or study_jobs.Link(linked=True, route=True)
        return study_jobs.after_opening("P01", link, list(changes), gpx, shifts)

    def test_without_a_saved_shift_the_sentences_are_as_before(self):
        self.assertEqual(self.after({}), (False, "P01 is open in the viewer window."))
        self.assertEqual(self.after(None, [base.change("gps")]),
                         (False, "P01 is open in the viewer window. It shows the times with your saved time changes. The files were not changed."))

    def test_a_saved_route_shift_is_named_and_said_to_be_added_on_top(self):
        use_gpx, text = self.after({"route": 60.0})
        self.assertFalse(use_gpx)
        self.assertEqual(text, "[?] P01 is open in the viewer window. The viewer has a time shift of its own saved for this recording (route +60 s). It is added "
                               "on top of the study's times. If that is not meant, set the route shift in the viewer to 0.")

    def test_with_a_saved_change_it_is_a_warning_and_the_times_are_not_called_the_saved_ones(self):
        text = self.after({"route": -1.5}, [base.change("gps")])[1]
        self.assertTrue(text.startswith("[!] P01 is open in the viewer window."), text)
        self.assertIn("route -1.5 s", text)
        self.assertNotIn("It shows the times with your saved time changes", text)

    def test_shifts_of_other_values_are_removed_in_the_browser_viewer(self):
        text = self.after({"wristband": 12.0, "air sensor": -3.0})[1]
        self.assertIn("(air sensor -3 s, wristband +12 s)", text)
        self.assertIn("browser viewer (tab \"Alignment\")", text)
        self.assertNotIn("route shift", text)
        both = self.after({"wristband": 12.0, "route": 5.0})[1]
        self.assertIn("set the route shift in the viewer to 0", both)
        self.assertIn("browser viewer (tab \"Alignment\")", both)

    def test_it_is_added_to_the_other_sentences_too(self):
        use_gpx, text = self.after({"route": 5.0}, link=study_jobs.Link(why="a made-up reason"))
        self.assertTrue(use_gpx)
        for part in ("The route comes from the GPS file.", "because a made-up reason.", "route +5 s"):
            self.assertIn(part, text)
        self.assertEqual(text.count("[?]"), 1)
        use_gpx, text = self.after({"route": 5.0}, link=study_jobs.Link(linked=True))
        self.assertTrue(use_gpx)
        self.assertTrue(text.startswith("[?] "), text)


if base.HAVE_QT:
    from PySide6.QtWidgets import QMessageBox

if base.HAVE_QT and base.HAVE_AV:
    from gazewake import alignment, annotations
    with tempfile.TemporaryDirectory(prefix="gw_handoff_import_") as _home, mock.patch.dict(os.environ, {"GAZEWAKE_HOME": _home}):
        from gazewake.server import store_key_source          # importing the web server reads features.txt in the program's own folder: an empty one
    from gazewake.session import Session
    from gazewake_qt import data

    class SavedShifts(base.RealStudy):
        def made(self, **p01):
            built = self.good_clocks(**p01)
            self.real_export(built.person("P01"), 1)
            return built.person("P01")

        def recording(self, **kw):
            told: list = []
            w = self.study(notice=lambda window, text: told.append((window, text)), **kw)
            return w, told

        def route_start_s(self, shown) -> float:
            """When the route that is SHOWN begins (the viewer's shift included), in seconds."""
            return shown.rec.start_ns / 1e9 + shown.rec.route.t_ms[0] / 1e3

        def save_shifts(self, w, truth, offsets: dict) -> None:
            session = Session.open(truth.zip_path)
            store = alignment.shared_store(w.annotations_dir, annotations.store_key(store_key_source(session)))
            store.replace(offsets, store.document()["revision"])

        def test_a_route_shift_saved_in_the_viewer_comes_on_top_of_the_correction_and_that_is_said(self):
            truth = self.made(gps_shift_s=600)
            study_corrections.add(self.root, "gps", D1, "P01", -600, "the phone was ten minutes ahead")
            w, told = self.recording()
            shown = self.opened(w)
            pump = base.pump
            pump()
            self.assertAlmostEqual(self.route_start_s(shown), truth.start_s, delta=0.01)
            self.assertEqual(told, [], "nothing to say on top of the viewer")
            state = data.set_route_shift(shown.rec, 60)
            self.assertTrue(state.ok, state.message)
            shown = self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            self.assertAlmostEqual(self.route_start_s(shown), truth.start_s + 60, delta=0.01, msg="both shifts act: this is what has to be said")
            for part in ("[!]", "(route +60 s)", "added on top", "set the route shift in the viewer to 0"):
                self.assertIn(part, w.message.text())
            self.assertNotIn("It shows the times with your saved time changes", w.message.text())
            self.assertEqual([(window is shown, text) for window, text in told], [(True, w.message.text())])
            data.set_route_shift(shown.rec, 0)
            shown = self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            self.assertEqual(w.message.text(), f"{PLAIN} It shows the times with your saved time changes. The files were not changed.")
            self.assertEqual(len(told), 1)

        def test_a_shift_saved_for_the_wristband_is_said_without_any_change_in_the_study(self):
            truth = self.made()
            w, told = self.recording()
            self.save_shifts(w, truth, {"wristband": 12.0, "a signal that is not here": 4.0})
            self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            text = w.message.text()
            for part in ("[?]", "(wristband +12 s)", "browser viewer"):
                self.assertIn(part, text)
            self.assertNotIn("not here", text, "a shift for values that are not shown is left unsaid")
            self.assertEqual(len(told), 1)

        def test_a_saved_route_shift_is_said_when_the_route_comes_from_the_gps_file(self):
            built = self.good_clocks()
            truth = built.person("P01")
            self.real_export(truth, 1, recording_id=None)
            w, told = self.recording()
            self.save_shifts(w, truth, {"route": 30.0})
            shown = self.opened(w)
            self.wait_for(lambda: shown.rec.route is not None, "the route of the GPS file")
            self.assertAlmostEqual(self.route_start_s(shown), truth.start_s + 30, delta=0.01)
            self.assertIn("(route +30 s)", w.message.text())
            self.assertEqual(len(told), 1)

        def test_the_sentence_also_stands_in_a_box_on_the_viewer_until_ok_is_pressed(self):
            truth = self.made()
            w = self.study()
            self.save_shifts(w, truth, {"route": 30.0})
            shown = self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            base.pump()
            boxes = [b for b in shown.findChildren(QMessageBox) if b.isVisible()]
            self.assertEqual(len(boxes), 1)
            self.assertEqual("[?] " + boxes[0].text(), w.message.text())
            self.assertEqual(boxes[0].textFormat(), base.Qt.TextFormat.PlainText)
            self.assertEqual(boxes[0].windowModality(), base.Qt.WindowModality.WindowModal, "of the viewer only")
            self.assertTrue(w.participant_btn.isEnabled())
            boxes[0].button(QMessageBox.StandardButton.Ok).click()
            base.pump()
            self.assertEqual([b for b in shown.findChildren(QMessageBox) if b.isVisible()], [])
            self.assertTrue(shown.isVisible())

        def test_opening_again_closes_the_earlier_viewer_although_its_box_is_still_there(self):
            truth = self.made()
            w = self.study()
            self.save_shifts(w, truth, {"route": 30.0})
            first = self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            second = self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            self.assertIsNot(second, first)
            self.assertTrue(second.isVisible())

        def test_a_box_that_cannot_be_shown_does_not_stop_the_opening(self):
            truth = self.made()
            w = self.study(notice=mock.Mock(side_effect=RuntimeError("made up")))
            self.save_shifts(w, truth, {"route": 30.0})
            self.opened(w)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            self.assertIn("(route +30 s)", w.message.text())


if __name__ == "__main__":
    unittest.main()
