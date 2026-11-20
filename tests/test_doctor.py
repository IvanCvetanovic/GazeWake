"""The PC check (gazewake/doctor.py, `Start_GazeWake.bat --doctor`). Synthetic data only; GAZEWAKE_HOME points to a temporary folder.
Run:  python -I -B -X utf8 tests/test_doctor.py"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
from gazewake import __version__, annotations, doctor, timeutil  # noqa: E402


class Doctor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.patch = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(self.home)})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def report(self, root=None):
        lines = []
        code = doctor.run(lines.append, root=root)
        return code, lines

    def test_a_fresh_pc_with_no_data_folder_is_not_a_problem_and_the_report_says_what_to_do(self):
        code, lines = self.report()
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        self.assertIn(f"GazeWake {__version__}", lines[0])
        self.assertIn("[LOOK", text)
        self.assertIn("No data folder has been chosen yet", text)
        self.assertIn("Result:", lines[-1])
        self.assertRegex(text, r"\[OK\s+\] Python\s+Python 3\.")

    def test_recordings_and_database_are_counted_but_never_named(self):
        data = Path(self.tmp.name) / "Study Folder 7" / "Walks_Data" / "270720" / "P01" / "eyetracker"
        data.mkdir(parents=True)
        info = synthetic.build_export_zip(data / "Timeseries Data + Scene Video (1).zip", seconds=20, fps=15, deflate=False)
        db = Path(self.tmp.name) / "Study Folder 7" / "database" / "build" / "urban_heat.sqlite"
        db.parent.mkdir(parents=True)
        synthetic.build_urban_heat_db(db, export=info)
        code, lines = self.report(str(Path(self.tmp.name) / "Study Folder 7"))
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        self.assertIn("1 recording found", text)
        self.assertRegex(text, r"Database\s+found and readable")
        for secret in ("Study Folder 7", "P01", "270720", info["recording_id"], str(self.tmp.name), "Timeseries"):
            self.assertNotIn(secret, text)

    def test_an_empty_data_folder_is_a_problem_with_a_plain_hint(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        code, lines = self.report(str(empty))
        text = "\n".join(lines)
        self.assertEqual(code, 1)
        self.assertIn("No eye-tracker export (zip file) was found", text)
        self.assertIn("Do not unpack the zips", text)

    def test_a_folder_that_cannot_be_read_is_a_problem_and_the_report_does_not_name_it(self):
        folder = Path(self.tmp.name) / "Folder Canary 9"
        folder.mkdir()
        from gazewake import library
        with mock.patch.object(library, "scan", side_effect=library.LibraryError(f"GazeWake is not allowed to read this folder: {folder}")):
            code, lines = self.report(str(folder))
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("The data folder cannot be searched", text)
        for secret in ("Folder Canary 9", str(self.tmp.name)):
            self.assertNotIn(secret, text)

    def test_a_missing_or_network_data_folder_is_a_problem(self):
        code, lines = self.report(str(Path(self.tmp.name) / "gone"))
        self.assertEqual(code, 1)
        self.assertIn("not there any more", "\n".join(lines))
        code, lines = self.report("\\\\computer\\share\\recordings")                    # synthetic-ok
        self.assertEqual(code, 1)
        self.assertIn("on a network", "\n".join(lines))

    def test_a_second_running_instance_is_reported_with_its_port(self):
        folder = annotations.prepare_folder(annotations.default_folder())
        first = annotations.InstanceLock(folder)
        self.assertTrue(first.acquire())
        first.publish(8751)
        try:
            code, lines = self.report()
            text = "\n".join(lines)
            self.assertEqual(code, 0, text)
            self.assertIn("Another GazeWake is running already (port 8751", text)
        finally:
            first.release()
        code, lines = self.report()
        self.assertIn("no other GazeWake is running", "\n".join(lines))

    def test_broken_time_zone_rules_are_a_problem_that_suggests_utc(self):
        with mock.patch.object(timeutil, "validate_tz", side_effect=timeutil.TimeZoneError("no icu")):
            code, lines = self.report()
        text = "\n".join(lines)
        self.assertEqual(code, 1)
        self.assertIn("--tz UTC", text)

    def test_a_check_that_crashes_does_not_stop_the_report(self):
        with mock.patch.object(doctor, "_browser", side_effect=RuntimeError("boom")):
            code, lines = self.report()
        text = "\n".join(lines)
        self.assertIn("could not be checked (RuntimeError)", text)
        self.assertNotIn("boom", text)
        self.assertIn("Result:", lines[-1])

    def test_an_unwritable_notes_folder_is_a_problem(self):
        with mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")):
            code, lines = self.report()
        self.assertEqual(code, 1)
        self.assertIn("cannot save notes", "\n".join(lines))

    def test_the_command_line_entry_points(self):
        env = {**os.environ, "GAZEWAKE_HOME": str(self.home)}
        r = subprocess.run([sys.executable, "-E", "-B", "-X", "utf8", str(ROOT / "run_gazewake.py"), "--version"], capture_output=True, text=True, env=env, encoding="utf-8")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, f"GazeWake {__version__}"))
        r = subprocess.run([sys.executable, "-E", "-B", "-X", "utf8", str(ROOT / "run_gazewake.py"), "--doctor"], capture_output=True, text=True, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("check of this PC", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
