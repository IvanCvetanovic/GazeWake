"""The Urban Heat database in the Qt front end: the wristband (heart rate, skin temperature), air sensor and weather columns appear as tracks when the database is found,
as in the browser viewer. Made-up recordings and a made-up database only (tests/synthetic.py), built in a temporary folder.

    QT_QPA_PLATFORM=offscreen <venv python> -B -X utf8 tests/test_qt_database.py     (the whole file needs PySide6 and skips without it)
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

if HAVE_QT:
    import synthetic
    from gazewake_qt import data
    from gazewake_qt.controller import DEFAULT_VISIBLE_TRACKS, Controller


def setUpModule():
    home = tempfile.TemporaryDirectory(prefix="gw_qtdb_home_")
    unittest.addModuleCleanup(home.cleanup)
    env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": home.name})             # nothing of these tests reaches the person's own folder (marks, time shifts, features.txt)
    env.start()
    unittest.addModuleCleanup(env.stop)


@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw_qtdb_")
        root = Path(cls.tmp.name)
        # the layout of the study: <study>/database/build/urban_heat.sqlite and <study>/data/P01/eyetracker/<export>.zip
        (root / "database" / "build").mkdir(parents=True)
        cls.zip = root / "data" / "P01" / "eyetracker" / "export.zip"
        cls.zip.parent.mkdir(parents=True)
        export = synthetic.build_export_zip(cls.zip, seconds=120)
        cls.db = root / "database" / "build" / "urban_heat.sqlite"
        synthetic.build_urban_heat_db(cls.db, export=export)
        cls.tmp2 = tempfile.TemporaryDirectory(prefix="gw_qtdb2_")          # a recording with no database anywhere above it
        cls.lonely = Path(cls.tmp2.name) / "export.zip"
        synthetic.build_export_zip(cls.lonely, seconds=30)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        cls.tmp2.cleanup()

    def test_the_database_above_the_recording_is_found_and_none_is_made_up(self):
        self.assertEqual(os.path.normcase(data.find_database(self.zip)), os.path.normcase(str(self.db)))
        self.assertIsNone(data.find_database(self.lonely))

    def test_the_wristband_columns_join_the_tracks_only_with_the_database(self):
        without = data.load(self.zip, imu=False)
        with_db = data.load(self.zip, imu=False, db_path=self.db)
        ids_without, ids_with = {t.id for t in without.tracks}, {t.id for t in with_db.tracks}
        self.assertTrue(ids_without < ids_with, "the database must add tracks and take none away")
        self.assertIn("emp_hr_bpm", ids_with)
        self.assertNotIn("emp_hr_bpm", ids_without)
        self.assertTrue(any("no urban heat database" in n.lower() for n in without.notes), "the notes say that no database was given")

    def test_a_database_that_cannot_be_used_never_stops_the_recording(self):
        bad = Path(self.tmp.name) / "text.sqlite"
        bad.write_text("this is not a database " * 30, encoding="utf-8")
        rec = data.load(self.zip, imu=False, db_path=bad)
        self.assertGreater(rec.n_frames, 0)
        self.assertNotIn("emp_hr_bpm", {t.id for t in rec.tracks})

    def test_heart_rate_and_skin_temperature_are_shown_by_default_when_they_exist(self):
        for name in ("emp_hr_bpm", "emp_skin_temp_c"):
            self.assertIn(name, DEFAULT_VISIBLE_TRACKS)

        from PySide6.QtCore import QObject, Signal

        class Player(QObject):                                     # the controller needs a player surface; nothing is played here
            frameReady = Signal(int, object, float)
            playingChanged = Signal(bool)
            finished = Signal()
            errorOccurred = Signal(str)

            def seekToFrame(self, *_a): pass
            def seekToTime(self, *_a): pass
            def play(self): pass
            def pause(self): pass
            def setSpeed(self, *_a): pass
            def close(self): pass

        from PySide6.QtCore import QCoreApplication
        QCoreApplication.instance() or QCoreApplication([])
        with_db = data.load(self.zip, imu=False, db_path=self.db)
        ctl = Controller(with_db, player=Player())
        self.assertTrue({"emp_hr_bpm", "emp_skin_temp_c"} <= ctl.visible, ctl.visible)
        plain = Controller(data.load(self.zip, imu=False), player=Player())
        self.assertFalse({"emp_hr_bpm", "emp_skin_temp_c"} & plain.visible)


if __name__ == "__main__":
    unittest.main(verbosity=1)
