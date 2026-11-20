"""Browser tests (headless Microsoft Edge): the self-test drivers of the viewer parts, the real-browser checks (tools/selftest_cdp.py) and the end-to-end check of the whole program.

needs-browser. Run with:  python -I -B -X utf8 tools/run_tests.py --browser
They need a synthetic test clip (tools/make_synthetic_video.py makes one: about 90 s, a few MB; keep it outside the repository) named by the
environment variable GAZEWAKE_TEST_CLIP, e.g.  set GAZEWAKE_TEST_CLIP=C:\\path\\to\\clip90.mp4  ; without it these tests are skipped.
The sound checks need a clip with a sound track as well: one is made once per run (make_synthetic_video.py --tone, about 15 s) in a temporary folder.
The whole set takes about ten minutes (the shell test steps through every frame of the clip; the three checks of the areas editor and of the video hook add about four; the Clap tab adds about a minute and a half, most of it making a 20 s clip with a sound track and claps at known times; the Statistics tab adds about a minute; the three second halves of Phase 4 together add about a minute and a half, most of it making the same kind of clip again; the Survey tab adds about a minute; the presenter's scheduler and the Stimulus feature on the real program together add about three minutes: 183 s measured for the two tests on this PC; the Live feature adds about two minutes; the Voice add-on adds about one minute: 61 s measured, three schemes of 51 cases and eleven stories).
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIP = os.environ.get("GAZEWAKE_TEST_CLIP")
ENABLED = os.environ.get("GAZEWAKE_BROWSER") == "1" and CLIP and Path(CLIP).is_file()
WHY = "browser tests are off (use tools/run_tests.py --browser) or GAZEWAKE_TEST_CLIP does not name a synthetic clip"


def drive(tool, *args, timeout=900):
    env = {**os.environ, "GAZEWAKE_TEST_CLIP": CLIP or ""}
    env.pop("GAZEWAKE_FEATURES", None)                                  # an optional feature switched on in the developer's own shell must not reach the drivers that judge a program without it (the Stimulus driver sets it itself)
    env.pop("GAZEWAKE_SELFTEST_WEB", None)                            # a copy of the web folder left over from a mutation run must not be judged instead of the real one
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / tool), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=env)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


@unittest.skipUnless(ENABLED, WHY)
class Browser(unittest.TestCase):
    tone_dir = None
    tone = None

    @classmethod
    def setUpClass(cls):
        # a short synthetic clip WITH a sound track (a quiet tone and a clap-like burst), for the sound checks; tools/selftest_cdp.py reads it from the environment
        cls.tone_dir = tempfile.mkdtemp(prefix="gazewake_tone_")
        out = os.path.join(cls.tone_dir, "tone.mp4")
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "make_synthetic_video.py"), "--out", out, "--seconds", "8", "--size", "640x480", "--tone"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        if r.returncode == 0 and os.path.exists(out) and os.path.exists(os.path.join(cls.tone_dir, "tone.frames.json")):
            cls.tone = out
            os.environ["GAZEWAKE_TONE_CLIP"] = out

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("GAZEWAKE_TONE_CLIP", None)
        if cls.tone_dir:
            shutil.rmtree(cls.tone_dir, ignore_errors=True)

    def check(self, tool, *args):
        code, out = drive(tool, *args)
        lines = out.splitlines()
        # a driver prints one line per check and a table that is far longer than 25 lines: the lines of the checks that failed come first, so that one red check among two hundred is named
        failing = [ln.strip() for ln in lines if re.match(r"\s*(FAIL\b|FAILED CHECK:)", ln)]
        shown = (["THE CHECKS THAT FAILED:", *failing[:30], "... and the last lines of the output:"] if failing else []) + lines[-25:]
        self.assertEqual(code, 0, "\n".join(shown))

    def test_the_video_plays_from_the_zip_through_the_real_server(self):
        import tempfile
        sys.path.insert(0, str(ROOT / "tests"))
        import synthetic
        os.environ["GAZEWAKE_TEST_CLIP"] = CLIP
        clip, pts = synthetic.test_clip()
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "export.zip"
            synthetic.build_export_zip(z, seconds=round(pts[-1] / 1000 + 1), video_bytes=clip)
            self.check("selftest_video.py", str(z))

    def test_tracks_lanes_and_annotations(self):
        self.check("selftest_tracks.py", "--clip", CLIP)

    def test_the_map(self):
        self.check("selftest_map.py")

    def test_the_shell(self):
        self.check("selftest_shell.py", "--clip", CLIP)

    def test_metrics_and_the_gaze_map(self):
        self.check("selftest_metrics.py", "--clip", CLIP)

    def test_the_comparison_of_walks(self):
        self.check("selftest_compare.py")

    def test_the_alignment_tool(self):
        self.check("selftest_alignment.py", "--clip", CLIP)

    def test_the_video_hook_ctx_scene(self):
        # ctx.scene of video.js (the stage, the picture rectangle, the stamp of the frame that is showing, frame and layout events) and the mouse and key helpers of tools/cdp.py
        self.check("selftest_scene.py", "--clip", CLIP)

    def test_the_areas_tab(self):
        # the Areas tab in the real analysis drawer against the real routes of the areas: light, dark and Windows high contrast, real keys, a real download, real clicks on the picture
        self.check("selftest_aoi_tab.py", "--clip", CLIP, "--scheme", "all")

    def test_the_statistics_tab(self):
        # the Statistics tab: the cases of the page (light, dark and Windows high contrast) and the real program over ten made-up recordings in the study layout: the table of the
        # walk against the Metrics tab, real downloads of the four files in both styles (byte for byte, parsed in the page), the progress pass before the files for all walks,
        # two groups of walks with the person P01 twice (no p-value by default, intervals and effect sizes worked out again by the driver), pairs, the marks of one label, the
        # p-value limit raised for one story, real key presses, a server without the feature (no tab, no request), and the drawer at 1093 x 614 at 125 %
        self.check("selftest_stats.py", "--clip", CLIP)

    def test_the_survey_tab(self):
        # the Survey tab: the cases of the page (light, dark and Windows high contrast) and the real program over made-up recordings in the study layout: the example created with a
        # real click, a scale answered with real arrow, Home, End and digit presses (no annotation, no playhead move, no save from a key), an answer at a moment and one after the walk,
        # Jump, Edit and Delete, both downloads saved by real clicks and parsed in the page, a semicolon file with decimal commas through the import wizard (preview, import, replace
        # the earlier import), the answers after a reload, a second window that saves first ("Saved elsewhere"), and the drawer with seven tabs at 1093 x 614 at 125 %
        self.check("selftest_survey.py", "--clip", CLIP)

    def test_the_presenters_scheduler(self):
        # the presenter page's scheduler (gazewake/web/stimulus/stimulus_core.js) on a SCRIPTED frame source (60 and 120 Hz, gaps, a hidden window, a step of the PC clock, missed video frames, the
        # seeded shuffle against a reference written in Python), proof that these checks can fail (26 damaged copies of the scheduler), and the real presenter page against a stand-in of the run
        # store written from the contract (colours on screenshots, a busy loop, a restart of GazeWake, the timing check behind its warning, the size of the log). No threshold on real timing.
        self.check("selftest_stimulus_core.py", "--clip", CLIP)

    def test_the_stimulus_feature_on_the_real_program(self):
        # the Stimulus feature switched on, JOINED: the cases of the tab (light, dark and Windows high contrast) and the real program with the real routes: the presenter in a window of its own runs a
        # short study and the run is read back and compared with the presenter's own copy; the tab maps that run on the PC-clock basis (nothing is written before the tick and the button; the notes against
        # an oracle written from the run's own log; one real Ctrl+Z removes the group; adding again keeps the count; Remove from timeline), a hand-written run file through the file picker onto three
        # recordings with numbers worked out by hand, the flash basis with real clicks on the playhead's frame, a fresh program WITHOUT the switch (no tab, no request, nothing imported or written),
        # and the drawer with eight tabs at 1093 x 614 at 125 %
        self.check("selftest_stimulus.py", "--clip", CLIP)

    def test_the_live_feature_on_the_real_program(self):
        # the Live feature switched on, JOINED, with made-up sources only (a manual clock; the one kind that needs a package is refused by the test's own factory, so no device, port or package is touched):
        # the cases of the tab (light, dark and Windows high contrast) and the real program with the real routes, hub, rings and recorder in the real analysis drawer: eight tabs, the banner that cannot be
        # closed, a card and a badge per source (made-up data / unverified), nothing made on disk by looking, live.json missing / empty / unusable said calmly with 'Read live.json again', two drops in a line
        # (a stall of 60 values and a late stretch of 10, worked out by hand) cut at pixels worked out from the times and counted, no poll while another tab is chosen, the drawer is closed or the page is
        # hidden (the last one emulated), a recording with real clicks and key presses read back by the real importer and the real session against an independent formula, a session that was cut off
        # listed as interrupted and rebuilt from exactly its whole lines with a real click, real time with real threads, dark and forced colours, the drawer at 1093 x 614 at 125 %, a soak of 20 virtual
        # minutes of a 200 Hz source (rows made = rows the tab received = rows recorded; a plateau in the tab's own counters, in the browser's count of nodes and listeners and in the server's ring), and a
        # fresh program WITHOUT the switch (no tab, no request, 404, nothing imported, started or written). About two minutes (129 s measured with the tone clip made first).
        self.check("selftest_live.py", "--clip", CLIP)

    def test_the_voice_add_on_on_the_real_program(self):
        # the Voice add-on (experimental) switched on, JOINED, with made-up sound only (tones built by a test helper, a throw-away voice folder next to a made-up recording): the cases of the tab (light,
        # dark and Windows high contrast) and the real program with the real routes, the real reader and the real baseline engine in the real analysis drawer: the tab with the experimental note and the
        # server's confirmation text word for word, nothing asked and nothing decoded before the confirmation (counters of the reader and of the engine), Confirm and Analyse with real clicks and key
        # presses, progress, Stop and 'Stopping ...', the numbers against an independent oracle, the offset required before the download, the numbers file saved by a real click and read by the real
        # importer and the real session, a file that was replaced voids the confirmation, hostile strings from the server and from an engine create no element, dark and forced colours, the drawer
        # with ten tabs (every optional feature on) at 1093 x 614 at 125 %, and a fresh program WITHOUT the switch (no tab, no request, 404, nothing imported, listed, started or written).
        self.check("selftest_voice.py", "--clip", CLIP)

    def test_the_face_add_on_on_the_real_program(self):
        # the Face add-on (experimental) switched on, JOINED, with made-up tables of numbers only (written at test time next to a made-up recording; no face recording, no engine and no model exists in the
        # repository): the cases of the tab (light, dark and Windows high contrast) and the real program with the real routes, the real reader of tables, the real gate and the real session in the real
        # analysis drawer: the tab with the experimental note, the server's confirmation text word for word and the eight points open and whole, Confirm off until the box AND a reference, nothing read or
        # written by looking, the confirmation and the start by keys only (a double Enter sends one request, the focus lands on a heading and never on Withdraw or Stop), the numbers on the screen and in
        # the numbers file against an oracle written the long way round, the lines in the session (restricted, with the note) and unticked in the signal list after a reload, a made-up PROGRAM (the fake
        # engine of the tests in a throw-away program folder) started by the real runner as a real child process (its environment, working folder and arguments, the stamp, the numbers against the oracle,
        # a changed program file or face file voids the confirmation, Stop ends the program and its grandchild, a research-only licence needs its box), a held reading with its bar and
        # lines worked out from the bytes of the file, Stop, no poll on another tab, a replaced file told plainly with the numbers and lines gone, a copy of the scene video and a zip file refused, hostile
        # words from the server and from a real program create no element, dark and forced colours, the drawer with eleven tabs (every optional feature on) at 1093 x 614 at 125 %, and a fresh program
        # WITHOUT the switch (no tab, no request, 404, nothing imported, listed, started or written).
        self.check("selftest_face.py", "--clip", CLIP)

    def test_the_areas_editor_as_a_whole(self):
        # geometry and model cases under the real server's policy, the tab, the overlay with real mouse and key input, and the whole program (real server, real page, real
        # input): draw, keyframes, delete and undo, reload, two windows, the numbers against the server's answer, the CSV file, the heat map, a server without the feature
        self.check("selftest_aoi.py", "--clip", CLIP)

    def test_the_clap_tab_as_a_whole(self):
        # the Clap tab against a real server and a clip with a sound track and seeded claps at known times (made by the driver, about 30 s): the cases of the page in light, dark and
        # Windows high contrast; the sounds found against the true times of the claps; the same bytes decoded as one piece and as the whole file (the measured difference is printed);
        # Jump, S and Space; the calculator with hand-worked numbers; Cancel and leaving the tab while a request is outstanding; nothing is asked before the button, nothing is
        # written, nothing is played or stored (counters in the page and the server's request log); a stretch with no clap; a recording with no sound track; a server without
        # the feature; eight tabs in the narrowest drawer. The ordinary clip stands for "a recording with no sound track".
        self.check("selftest_clap.py", "--clip", CLIP)

    def test_the_second_halves_of_phase_4_on_the_real_program(self):
        # the clap search part 2, the imported surfaces of the Areas tab and the physiology section of the Statistics tab, JOINED, on one real server with three made-up walks (self-test
        # mode off, the real viewer page, real clicks): the dormant walk with every tab opened twice asks for nothing of the three and shows nothing (judged by the server's request log,
        # its console, the files, the page's console); the Clap tab -> the match -> the Alignment tab's suggestion with no save before "Use this", none after "Dismiss" and exactly one
        # (absolute, with the current revision) after "Use this"; the numbers of an imported surface against a plain count of the generator's arrays; the responses of a 4 per second
        # skin conductance file at the planted onsets, and level numbers only for a 1 per second file. Made-up files only: no real file of these kinds has been seen.
        self.check("selftest_phase4.py", "--clip", CLIP)

    def test_real_key_presses_reloads_window_sizes_and_high_contrast(self):
        # held keys, a page left right after a change, the "Leave site?" question, a page of a closed GazeWake window, a hidden tab, the screens people
        # have (also at 125 % and 150 %) and Windows high contrast: things only a real browser's input and window can show
        self.check("selftest_cdp.py", "--clip", CLIP)

    def test_everything_together_end_to_end(self):
        self.check("e2e.py", "--gpu")
        self.check("e2e.py", "--gpu", "--size", "1280,720")
        self.check("e2e.py", "--gpu", "--size", "1440,710")                # a small laptop: the page area is 1410 x 615 px

    def test_a_recording_with_sound_is_heard_through_the_real_server(self):
        # the whole program with a clip that has a sound track: the zip member is read by byte ranges, the Sound button and the key S switch the sound,
        # unmuted playback decodes audio, nothing says "no sound", and the clock, the dropped frames and the main thread stay as they are
        self.assertIsNotNone(self.tone, "the clip with a sound track could not be made")
        self.check("e2e.py", "--gpu", "--clip", self.tone)


if __name__ == "__main__":
    unittest.main(verbosity=2)
