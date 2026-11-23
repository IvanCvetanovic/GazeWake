# gazewake_qt - the Qt prototype

A native desktop front end for GazeWake (PySide6). It is a prototype kept apart from the shipped program: nothing under `gazewake/` imports it and it is not part of the release zip.
It reads an eye-tracker export (a zip) through the existing `gazewake` code (`data.py`), plays the scene video frame by frame and shows the gaze on it in one window with dockable panels.

## Status 2026-11-23 (read this first)

The window (one main window with dockable panels, light / dark / system theme) plays the video with the Qt Multimedia player when it can, else with PyAV (`player_factory.auto_order()`;
choose by hand with `--player pyav|qtmm` or the environment variable GAZEWAKE_PLAYER). Qt Multimedia is the player that could be shipped (LGPL, signed by The Qt Company Oy); PyAV carries
GPL libx264 and unsigned binaries, so nothing in this package can be shipped as it is.

For one day (2026-11-23) the default on Windows was PyAV, because `close()` of the Qt Multimedia player never returned on the real Windows platform plugin (every run hung there, none
offscreen). The cause was found and fixed the same day (see "close() on the real Windows platform"): 14 of 14 tests of `tests/test_qt_close_real.py` pass on the real platform plugin, and the
independent check made 1,910 consecutive open-to-close cycles there without a hang. That evidence comes from ONE PC (AMD graphics, Windows 11): other graphics drivers, other Windows builds,
Linux and macOS are untested, and the Qt Multimedia player has so far never been shown a recording of the owner's own.

What the window does now (tested on made-up recordings and the public PyNeon samples only):
- `python -m gazewake_qt` without `--zip` asks for the export in a file dialog (closing the dialog ends the program); with `--zip FILE` it opens that file.
- The recording is read on a worker thread (`loader.py`) behind a small window with a bar that moves in steps and a Cancel; IMU tables are read in chunks (at most 2,000,000 rows); 30 and
  60 minute made-up recordings load without freezing the window. The tracks keep min / max / mean per time bin (`scale.py`), so a one-sample spike stays visible at every zoom; pupil tracks
  are means over 100 ms. The timeline draws per pixel column (`timeline.py`).
- The second video dock is saved in the layout, the window place is restored, the overlay colours follow the theme, and "follow the system" theme works.

Known problems (the independent re-check of the decoder on 2026-11-23 found the accuracy gate sound: 86 runs, 49,724 pictures, none wrong):
- A video that opens but is cut short (a truncated zip member) plays as far as it goes; every picture beyond it is answered `unavailable`, but only after 4 seeks of 8 s each (about 32 s),
  and Qt's "Demuxing failed" is not used to answer sooner. A video that Qt cannot open at all (junk, empty, no index) is answered at once (see "close() on the real Windows platform").
- Qt's own error before the first picture and the 15 s open timeout both make the player failed for good: a video that needs more than 15 s to open (a huge zip on a slow share) is
  refused, where PyAV would still open it. Tested on made-up clips and the public samples only.
- Every H.265 video is decoded by software and shown with a note that its colour range is not read: `mp4_info.py` does not parse H.265 parameter sets (see "Choosing hardware or software decoding").
- On a large display scaling the window can be bigger than the screen and the timeline cut off; the second monitor and Linux / macOS were never tried (one screen, no other machines).
- There are no marks, no map and no analysis panels yet: the vertical slice is not done.

Fixed on 2026-11-23: the regression test of failure 1 of the Qt Multimedia player, in class FailuresOfTheIndependentCheck of tests/test_qt_decoder.py:

    test_playing_on_when_qt_is_ahead_of_the_shown_picture_starts_at_once_and_does_not_seek_again_and_again

was racy: its injected late pause of Qt could fire after the player's newer play or seek, so it failed on the fixed player when run alone (9 of 10 runs in software mode by the
independent check, 2 of 3 again on 2026-11-23) and passed in the whole file. The injection now models what Qt does (see "Tests"); the fixed player passes it 20 of 20 alone in each decoding
mode, and the old player of commit eba8b8b~1 fails it 10 of 10 in each, by the real fault (hundreds of seeks, no picture in 8 s). Also new: a real open-GOP clip (`open_gop_like`) and an
H.265 clip (`hevc_like`) in the tests.

## close() on the real Windows platform, and videos that Qt cannot open (2026-11-23)

CAUSE FOUND AND FIXED. `QtMultimediaPlayer.close()` (and the exit of the process) never returned on the real Windows platform plugin whenever a picture had been converted before;
offscreen it always returned. It was NOT the Python read path of the QIODevice, the GIL, the audio output, hardware decoding (software decoding hung too) or the nested event loop.
It was the thread that converted the pictures: a Python `threading.Thread` that called `QVideoFrame.toImage()`. On the real platform that call makes Qt Multimedia create a
thread-local D3D11 object (a QRhi) for the calling thread; when a thread that Qt does not own ends, Qt destroys that object from the thread-detach callback, i.e. INSIDE the Windows
loader lock; the graphics driver on the measured PC (an AMD one) waits in that destructor for one of its own threads, which cannot end without the same lock. Nothing ever returns, and
ExitProcess blocks on the lock too (a process ended from inside by faulthandler's exit=True stayed alive). Offscreen has no such object, so it never showed there. Evidence (in
scratch, not committed): native stacks of the hung process (GUI thread in PyThread_join_thread; converter thread in LdrShutdownThread <- Qt thread-local storage destructors <-
QRhi::~QRhi <- the driver, polling GetExitCodeThread), and a 40-line repro with no player, device or video at all: `toImage()` of an in-memory QVideoFrame on a Python thread, then the
thread ends -> join never returns; the same call on the GUI thread, or on a QThread of Qt's, returns. The stacks come from export tables only (no symbols), the mechanism is the
best-supported explanation (the repro plus the fix prove that the thread was the trigger; the loader-lock part is inferred), and it was shown on ONE PC (AMD graphics, Windows 11): on a
driver that does not wait for its own thread the old code may not have hung there.

FIX (qt_player.py): the conversion runs on one QThread of Qt's (`_Converter` moved to it; results come back through queued signals, so the order, `_hop`, `_jobs.put` and the tests
are unchanged). Qt ends its own threads through its finish path, which destroys the thread-local objects before the thread leaves, outside the loader lock. `close()` asks the thread to
quit, the nested loop waits for it, then Qt's player, sink and audio output are deleted by deleteLater in that loop, then `released` (it still means that Qt's objects are gone, plus the
converter). If something does not end in time close() returns anyway and `isReleased` stays False.

SECOND HANG, found on the way (offscreen too): a zip that is CUT after the recording was loaded (the member claims more bytes than the file has). At the end of the file
`ZipMemberDevice.readData` returned 0 bytes while `atEnd()` was still False; Qt's demux thread then called it about 140,000 times a second for ever and QMediaPlayer's destructor waited
for that thread: close() never returned. The device now shrinks its own size to what really exists, so Qt sees a proper end of file; the request is answered `unavailable` and close() returns.

VIDEOS THAT QT CANNOT OPEN: before, `failed` stayed False and nothing was answered (Qt's errorOccurred and InvalidMedia were only passed on; a 15 s message said "did not start"). Now Qt's
own verdict before the first picture (error or InvalidMedia), a source that cannot be read (the zip is gone: the constructor used to raise), or no picture within OPEN_TIMEOUT_MS makes the
player `failed` with a plain reason (`failure`, one `errorOccurred`); every waiting and every later request is answered `unavailable` then `settled`; a playing player gets
`playingChanged(False)`. Measured on this PC: junk bytes, an empty member, a file with a header but no index, a codec that Qt's FFmpeg refuses (uncompressed video in a QuickTime file) are
reported by Qt itself (no timeout needed); a video that Qt never answers is covered by the open timeout (simulated). A video that opens but is cut short (30 % and 90 % of an MP4 whose
index is first) is not refused as a whole: the pictures that exist play, each missing one is `unavailable` after the seek limit. An MP4 whose index (moov) is at the END plays fine and
is not refused. A deflated member, a missing video member and two videos are refused by the loader (data.load) with a plain sentence before any player exists. The PyAV player was not
touched. Two behaviour changes the owner has not yet accepted: the 15 s open timeout is permanent, and any Qt error before the first picture is fatal.

Tests: `tests/test_qt_close_real.py` runs `gazewake_qt/close_probe.py` as a child process with the real platform plugin (no window is shown: a QGuiApplication, and the main window made
with WA_DontShowOnScreen), 25 s hard limit per child, killed by process id on overrun (a timeout FAILS), skipped with the reason printed when only the offscreen platform is available.
`tests/test_qt_player_failures.py` holds the failure cases (offscreen, in-process, bounded waits; the cut-zip close runs in a child with a 40 s limit). Run the first one against the
committed code of eba8b8b with GAZEWAKE_QT_PACKAGE_ROOT pointing at a copy of that package: it fails within its limits (22 child timeouts in 13 tests) and does not hang. On the fixed
code it made 1,910 consecutive open-to-close cycles (independent check) and 14 of 14 tests passed on an idle PC (30.8 s, run by the owner of the session on 2026-11-23).
Weak spots found by the independent check, not yet fixed: the Qt-error path is covered by few tests (ignoring Qt's verdict in memory still passes 15 of 16 of them, because they shrink the
open timeout); the "closing the window stops the decoder thread" checks look at the converter QThread only since `selftest.player_threads` was added; the two `close()` branches without a
QCoreApplication and the `weakref.finalize` path off the real platform are untested.
Still unproven: other GPUs and drivers, other Windows builds, Linux, macOS, a second monitor, a real (shown) window, idle-PC timings.

## Two ways to decode the video

| | PyAV (FFmpeg through the `av` package) | Qt Multimedia (QMediaPlayer + QVideoSink) |
|---|---|---|
| modules | `player.py` (the player core, `FrameTable`), `player_qt.py` (the QObject around it) | `qt_player.py`, `qt_device.py` (a read-only QIODevice over the zip member) |
| needs at run time | `av` | PySide6 with QtMultimedia (PySide6_Addons) and its FFmpeg plugin |
| can be shipped | no (GPL libx264, unsigned binaries) | yes (Qt's own FFmpeg: LGPL, signed by The Qt Company Oy) |
| role here | the oracle and the clip maker of the tests and benchmarks; the fallback when Qt Multimedia cannot be made | the default, and the one to ship |

Both read the video in place from the stored member of the zip (nothing is extracted or written; `rec.video` is a `zipmember.StoredMember`: where the video's bytes lie inside the zip), take frame numbers and times from the
export's frame table (`player.FrameTable`) and offer the same signals and methods: `frameReady(index, QImage, time_ms)`, `playingChanged(bool)`, `finished()`, `errorOccurred(str)`,
`seekToFrame`, `seekToTime`, `step`, `play`, `pause`, `setSpeed`, `refresh`, `close`. The window and the controller use only that surface and never import a concrete player.
`player_factory.py` is the one place that knows both: `make_player(kind, rec)` with kind "pyav", "qtmm" or "auto"; "auto" takes the first of `auto_order()` that can be made on this PC
(Qt Multimedia, then PyAV), or the player named by the environment variable GAZEWAKE_PLAYER (pyav, qtmm or auto). An explicit kind (`--player pyav` or `--player qtmm`) wins over the
variable; the default `--player auto` is the one the variable replaces. `available_kinds()` says which player cannot be made and why.

The Qt Multimedia player has more, which a caller may use when it is there (`player_factory.optional_signal`, `player_warning`):
- signals `settled(index)` (every request is answered and the player is idle: the tests wait on it instead of sleeping), `unavailable(index)` (a picture that was asked for cannot be shown;
  the picture before it stays on the screen), `warning(text)` and `released()` (close() is complete); properties `warnings` (the texts), `failed`, `failure`, `ready`, `decoding`, `isSettled`,
  `isReleased`, `stats`. `player_warning(player)` returns "" for this player (its `warning` is a signal, the texts are in `warnings`); it is for a player whose `warning` is plain text.
- `close()` returns only when the converter thread has ended and Qt's player, sink and audio output are deleted (it runs a nested event loop for that, normally a few milliseconds; on the
  real Windows platform it used to hang, see "close() on the real Windows platform"); the player also closes itself when the application emits `aboutToQuit`. A player dropped without close()
  asks its thread to quit, and `atexit` waits for any that is left.

PyAV is used by `qt_bench.py`, `qt_clips.py` and the tests only as the oracle and the clip maker: `qt_player.py` and `qt_device.py` do not import it (a test checks that, and another that a
process in which `import av` fails still seeks and steps exactly).

## Choosing hardware or software decoding

Qt's FFmpeg backend reads the choice between decoding on the graphics card and decoding by software ONCE per process, when the first video starts (the environment variable
QT_FFMPEG_DECODING_HW_DEVICE_TYPES; a round-2 probe that asked hardware, software, hardware got the graphics card (NV12) all three times). `qt_player.process_decoding()` says what the first player of the process started with: "software" (the variable was `none`) or "hardware" (not forced to software: Qt may still
decode a given video by software); the player's `decoding` says what its own first picture showed (NV12 and its relatives are the graphics card, YUV420P software).

The player therefore asks the video's own index before it starts. `mp4_info.read_info` reads only the `moov` box, with the standard library alone (no PyAV, no Qt, no pictures), and
`mp4_info.decoding_advice(info, table_rows, read_error)` turns it into rules:
- the frame table has MORE rows than the video has pictures: the video is refused at open (`failed`, `failure`, `errorOccurred`: "The frame table has N rows but the video has M pictures.";
  every later request is answered with `unavailable` and `settled`). A shorter table is fine.
- full range (video_full_range_flag = 1 in the H.264 sequence parameter set): software decoding (mean difference to the oracle 1.0, against 6.9 to 7.0 with the graphics card);
  the colour range "unspecified" (the stream does not say; players treat it as limited) and "limited" need nothing.
- the index cannot be read, or the colour range is not known (H.265 and any other codec than H.264: the parameter set is not parsed; or an H.264 sequence parameter set that cannot be read): software decoding, and a warning with the reason.
- pictures that are shown before the key frame they follow in the stream (an open GOP with leading B-frames): software decoding; if the process already decodes on the graphics card,
  the video is REFUSED (`failed`, every request `unavailable`), because hardware decoding can show a wrong picture there (seen once in round 1, never again since).
- pictures stored out of order (B-frames): a warning ("Qt Multimedia may not deliver some pictures of such a video: a picture that cannot be shown is reported as unavailable ..."). A picture
  that does not come is `unavailable` after at most 4 seeks.
- a codec that is neither H.264 nor H.265: a warning that it was not tested.
The choice can only be made if no player has started in this process yet (the player then calls `configure_decoding(False)` itself). After that, a video that needs software decoding is
shown with a warning that its colours are not exact (full range, unknown range), or refused (open GOP). The first video opened after the start of the program therefore decides for all.

`qt_player.configure_decoding(hardware)` sets or clears the variable: `False` sets it to `none` (software), `True` removes it (Qt decides: the graphics card where the PC offers it),
`None` leaves it as it is; it returns "default", "software" or "hardware types: ..." and must be called before the first player of the process. The constructor option
`hardware_decoding=False` / `True` does the same for one player; `None` (the default) lets the index decide as above. If software was asked for but the process already decodes on the
graphics card, a warning says so. `qt_bench.py run --decode default|hw|sw` sets it before the first player, so one benchmark process measures one mode. The window of the prototype does
not call `configure_decoding`: it relies on the index-based choice of the first video.

Where hardware decoding is on, the camera's own Baseline stream (profile_compatibility 0x80: constraint_set0 only) is still decoded by SOFTWARE by Qt on this PC; the same stream with the flags
0xC0 (Constrained Baseline) and the cloud-style Main streams go to the graphics card (NV12).

Every H.265 video is decoded by software and carries the note "The colour range of an H.265 video is not read by this program": the reader does not parse H.265 parameter sets (no
HEVC sequence parameter set parser was written), so the range is "unknown". The test in class DecodingPolicy of tests/test_qt_decoder.py

    test_an_h265_clip_has_an_unknown_colour_range_so_it_gets_software_decoding_and_every_picture_is_right

(a libx265 clip, skipped when PyAV has no libx265, and skipped when this Qt cannot open an H.265 video) shows range unknown, software decoding and no wrong picture (62 of 62 in the test on
this PC).

## Make the environment

Use a virtual environment outside the repository, with Python 3.14 on Windows x64:

    py -3.14 -m venv C:\path\to\gazewake-qt-venv
    C:\path\to\gazewake-qt-venv\Scripts\python.exe -m pip install -r gazewake_qt\requirements-qt.txt

`requirements-qt.txt` pins four packages: PySide6_Essentials==6.12.0 (QtCore, QtGui, QtWidgets, QtSvg, QtTest), PySide6_Addons==6.12.0 (QtMultimedia with its FFmpeg plugin),
shiboken6==6.12.0 and av==19.0.2. The meta package "PySide6" is left out on purpose (it also pulls QtPdf and QtWebEngine, which nothing here imports). `av` is only needed for the PyAV
player, the benchmarks and the tests; a program that plays with Qt Multimedia does not need it. numpy and Pillow are not used. (The venv that all the tests of 2026-11-23 ran in also
contains the PySide6 meta package, PySide6_Pdf and PySide6_WebEngine; none of them is imported, checked by grep, but this recipe itself was not run to build a clean venv.)

## Run

Window (a made-up export zip, or any export), from the repository folder; `-B` keeps `__pycache__` folders out of the repository:

    <venv>\Scripts\python.exe -B -m gazewake_qt --zip FILE.zip
    <venv>\Scripts\python.exe -B -m gazewake_qt                      (asks for the export in a file dialog; closing the dialog ends the program)

Options: `--theme light|dark|system` (default: the saved choice, else system), `--player auto|pyav|qtmm` (auto: see "Two ways to decode the video"; the environment variable
GAZEWAKE_PLAYER replaces "auto"), `--settings FILE` (the .ini file for the saved layout and theme; default: one in the user's config folder). The exit code is 0 after a normal run
and 2 when the file cannot be used (the window that says why stays open until it is closed) or no player can be made.

Headless self test of the window (offscreen; needs `--zip`; writes pictures and a report into the folder; exit code 0 when every check passed, 1 when one failed, 2 when the file cannot be
used or no player can be made):

    <venv>\Scripts\python.exe -B -m gazewake_qt --zip FILE.zip --selftest --out-dir <folder>

Benchmarks (only made-up recordings; every path is given on the command line, nothing in the repository is written):

    # the PyAV player
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\bench.py --zip <made-up.zip> --workdir <folder> --out-dir <folder>

    # the Qt Multimedia player against PyAV as the oracle
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\qt_bench.py make-clips --dir <folder>
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\qt_bench.py run --dir <folder> --out-dir <folder> --decode default --streams c640_b2 c1600_b2
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\qt_bench.py run --dir <folder> --out-dir <folder> --decode sw --sections accuracy latency playback

`qt_bench.py run` takes `--sections` (accuracy latency playback memory stale scrub audio gate), `--streams` (clip names of `make-clips`, and `sample:<key>` for the public samples) and
`--full` (thousands of checks; quick is the default). Run a benchmark on an otherwise idle PC: the timings depend on what else is running. `make-clips` without names writes 12 clips
(about 374 MB); the `run ... --streams c640_b2 c1600_b2` line above with all sections did not finish within 560 s on a busy PC (13 of 14 section runs were written), so name `--sections`.

## Tests

Run from the repository folder with the venv's Python (they use made-up clips; the public sample recordings only when GAZEWAKE_SAMPLE_ZIP_DIR names their folder, read only, never copied
into the repository; each file skips what it cannot run when PySide6, PyAV or the samples are missing, so the default Python and `tools/run_tests.py` stay green):

    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_decoder.py      the Qt Multimedia player against PyAV as the oracle (82 tests)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_mp4_info.py        the index reader (58 tests; stdlib only, runs on the default Python too, 11 skip there)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_spike.py        data, both players, the window (144 tests)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_long.py         long recordings, loading, the timeline, the player factory (46 tests)

    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_player_failures.py    videos Qt cannot open or read to the end: every request is answered, close() returns (16 tests, offscreen)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_close_real.py         close() and the exit of the process on the REAL platform plugin, in child processes (14 tests; needs
                                                                                a desktop session, no window is shown; it skips when only the offscreen platform exists)

`test_qt_decoder.py` takes about 6 to 7 minutes with the public samples (412 s and 390 s on 2026-11-23 while another job used the PC; the gate runs in child processes); `tools/run_tests.py` allows 600 seconds per file, so on a slower or busy PC pass
`--timeout 1500`. The tests of test_qt_decoder.py and test_mp4_info.py do not sleep and do not check a wall-clock time: they wait on signals and conditions with a timeout that only bounds a
failure. test_qt_spike.py and test_qt_long.py still contain a few sleeps or fixed waits (about 4 places) that were not replaced.

Three test devices worth knowing:
- Qt that pauses late (`laggy_qt`, test of failure 1): Qt delivers a few more pictures after the player's pause (measured at 1600 x 1200). The test injects that deterministically: every run
  forward ends with a pause that takes effect `late` (3) pictures later. Two parts: (1) the pictures delivered meanwhile are held back and reach the player together when the pause takes
  effect (the converter is slower than the decoder at 16x), so the player cannot see where Qt stopped before it has stopped and is not told it is idle before the pause has taken effect;
  (2) a late pause that has not taken effect yet is dropped when the player issues a newer command (play, seek, run forward), as Qt drops a queued pause. What was measured: with only
  part (2) the old player PASSED the test (10 of 10 runs), so that model alone would have lost the detection of failure 1; part (1) restores it (the old player fails in every run, by
  hundreds of seeks) and by itself also removes the race (the fixed player passed in every run in each decoding mode with part (2) removed: 10 of 10 and 10 of 10 by the independent check).
  Part (2) never fires in this test (no late pause is pending when the player issues a command, because of part (1)); it is kept because it is what Qt does. Mutation proofs: the old player
  fails the test in every run; the mutant `_target` (a run forward for a request that goes one picture too far) is caught by
  `test_a_run_forward_for_a_request_is_told_to_stop_exactly_at_the_picture_that_was_asked_for`, which looks at where the player tells Qt to stop. The earlier detector,
  `Exactness.test_seek_to_frame_everywhere_including_next_to_key_frames`, caught the mutant in most runs (it fails on picture 51, "could not be shown"), but the mutant had survived the
  independent check once, so a detector that does not depend on what Qt happens to deliver was added. The test asserts at most 2 seeks and no `position_failed`: the healthy player needs
  1 seek here, a player that has lost the positioning window needs 4 and gives up.
- Four tests that compare the labels of the first pictures after playing starts with consecutive numbers switch the by-design dropping of pictures off (`never_drop_pictures`), see "Still open".
- Real clips for the decoding policy: `qt_clips.py` recipes `open_gop_like` (x264, High, B-frames, open GOP) and `hevc_like` (libx265, no B-frames); `DecodingPolicy` runs them, and clips
  with patched indexes, through the player in child processes (Qt decides hardware or software once per process).

## Status of the Qt Multimedia player (round 2, 2026-11-22): the gate on camera-like clips and public samples is passed in software and in default mode; NOT yet ready to ship

The independent check of round 1 found seven failures that the committed tests did not catch. Round 2 reproduced each with a failing test first, fixed it, and added a gate that judges
every picture by its CONTENT, on clips that look like what the cameras write and on the public sample recordings (public samples, not the owner's own recordings). All numbers below
are counts; timings were taken on a PC that another job shared, so no speed is claimed. READ THE NUMBERS OF THIS SECTION AS REPORTS of the round-2 builder and checker (their logs are outside the
repository): what the repository itself reproduces is what the tests assert, and the independent re-check of 2026-11-23 reproduced the shape (no wrong picture) but not every count.

Round-1 failures (tests/test_qt_decoder.py, classes FailuresOfTheIndependentCheck, WarningsAndUnavailablePictures, DecodingPolicy; before the fix 7 of the 8 first tests failed: 5 failures, 2 errors):

1. Play after a seek or pause never starting: playing on needed Qt to sit exactly on the shown picture and the run forward overshoots, so it seeked again and again (the retry counter was never touched).
   Now Qt may sit up to 2 pictures before the shown one (the pictures from 3 below the shown one up to it, which Qt may deliver again, are passed over and not even converted; lower numbers
   are not, so a loop that wraps still plays) or up to 4 after it when all of them are cached (they are shown first); a goal gets at most 4 seeks, then a plain error and playing goes on from
   where Qt is. Test: Qt that pauses 3 pictures late (injected, so it does not depend on the PC speed; see "Tests"): before, no picture in 8 s and hundreds of seeks; now the next picture at once
   and at most 4 seeks (and a test that a looping player standing on the last picture plays on from picture 0). A first version of the gate (it judged pictures while Qt was still playing, which
   stalls the GUI thread) also found it on the round-1 player at 1600x1200 in software: play never started in 4 checks and one pass made 398 seeks for 110 requests. The final gate (it pauses before
   judging, and pauses and plays again at once with an empty cache) did not provoke it on the round-1 player in one run: the injected test is what reproduces failure 1 reliably.
2. Seek or step during play to a cached picture showed it and went on at the old place: the cache hit never stopped Qt. Now a hit during play stops Qt and plays on from the shown picture.
   Test: after a seek to a played picture the next 11 labels are that picture and the 10 after it (before: 14, 36, 37, ...).
3. A table with one row more than the video wedged the player: `mp4_info.py` counts the video's pictures (stsz) and the player refuses at open with "The frame table has N rows but the video
   has M pictures." (`failed`, `failure`, `errorOccurred`; every later request is answered with `unavailable` and `settled`). A shorter table stays fine. Backstop for any goal that cannot be
   reached (the index unreadable, a picture Qt never delivers): at most 4 seeks, then `errorOccurred` ("could not be shown"), `unavailable(index)`, the picture before it stays, and the player
   goes on. Tests for both, one with the up-front check switched off.
4. `settled` of the old picture before the answer to a step during play: `step()` no longer pauses (and pumps) before the goal exists. Two tests on the order of the events.
5. Detected at open and handled loudly (never a wrong picture without a message), see "Choosing hardware or software decoding":
   (a) B-frames: a warning (`warning` signal, `warnings` list) saying that Qt MAY NOT deliver some pictures (the independent check saw none missing in 200 of 200 runs; the first wording said
       "never delivers", which over-claimed, and was changed on 2026-11-23); a picture that does not come is `unavailable` within a few seeks (injected test).
       The "0.3 to 0.7 % never delivered" of round 1 was NOT reproduced: all 1200 pictures of a VFR clip with B-frames were delivered in both modes (scan of every picture, one run each).
   (b) Pictures shown before the key frame they follow (open GOP with leading B-frames; hardware showed a wrong picture there in round 1): detected from stts, ctts and stss, software decoding
       is chosen, and if the process already decodes on the graphics card the video is refused (`failed`, `unavailable`). The wrong hardware picture itself was NOT reproduced in round 2
       (300 of 300 right in the independent check). The builder's round-2 claim that x264 cannot write an open GOP was WRONG: x264 with profile high, preset fast and the x264 parameters
       keyint=30:min-keyint=10:scenecut=0:bframes=3:open-gop=1:b-adapt=0 does. That is now the recipe `open_gop_like` of `qt_clips.py`, and `DecodingPolicy` uses the real clip next to the hand-assembled
       indexes. Measured on 2026-11-23 on this PC (clip: 640 x 480, 120 pictures, key frames at samples 1, 30, 60 and 90, 3 leading pictures; the reader and PyAV's packets agree): opened first in
       a process, in default mode and with software forced, the player chooses software (YUV420P) and every one of 122 requests (every picture once, shuffled, plus the first and the last again) shows
       the right picture; the quick gate on it: 172 picture checks and 10 sequence checks, all ok, in both modes. After a player that decodes on the graphics card the clip is refused and its
       requests are answered `unavailable`. With the advice switched off in memory (to see what the graphics card does by itself, NV12): 1,464 requests in 4 processes (3 shuffled passes of 122
       each; two with the clip first, two after a hardware clip), 0 wrong, 0 unavailable. A denser clip (a key frame about every 12 pictures, 240 pictures, 57 leading pictures; made with
       the same recipe and `keyint=12:min-keyint=6`): hardware 726 of 726 right (3 passes), software chosen by the player 242 of 242 right and the quick gate 172 picture and 10 sequence
       checks ok. So nothing wrong in 2,190 of 2,190 requests on the graphics card: hardware decoding still did not show a wrong picture for these clips; the refusal rests on the round-1
       observation and on the clip's index, not on a wrong picture seen again.
   (c) Full-range video (video_full_range_flag from the SPS VUI): software decoding is chosen (mean difference to the oracle 1.0 against 6.9 to 7.0 with hardware decoding); if the process
       already decodes on the graphics card, a warning that the colours are not exact. Qt reads the choice once per process, so it can only be made before the first player:
       `qt_player.configure_decoding(False)`, or open the video that needs it first. An index that cannot be read means software decoding and a warning.
   `mp4_info.py` reads the moov box with the standard library only (tests/test_mp4_info.py, 58 tests; run on the default Python). On the five public samples it agrees with PyAV: the camera's
   native streams are Baseline 3.1 (the avcC header of the camera says profile 100 / level 1.3, the sequence parameter set says 66 / 3.1: the set decides), 1600x1200, 4:2:0, 8 bits, colour range
   not stated (= limited), no B-frames, a key frame every 60 pictures; the cloud-style exports are Main 4.0, a key frame every 12, gaps of 33.3 and 50 ms.
6. Full-range colours: see 5(c). 7. Step speed at 1600x1200 and the slow software fallback: not measured again (no performance claims in this round).

What the gate is (`qt_bench.py run --sections gate`, quick by default, `--full` for thousands of checks; the committed tests run the quick mode):
seeks to numbers and to times, step chains, steps across key frames, playing, play on after a pause, pause and play again at once with an empty cache, a seek and a step during play; with the
default cache and with none; hardware and software (Qt decides once per process, so each mode is a process). Two kinds of verdict are counted apart. PICTURE checks judge what a picture contains:
the number written in the made-up clips (`qt_clips.py`: neon_like = Baseline 3.1 not constrained, 1600x1200, no B-frames, closed GOP of 60, +-1 ms jitter, a short first gap; neon_like_cb = the
same with x264's own flags; cloud_like = Main 4.0, GOP 12, gaps 33.3 and 50 ms), and for the public samples (`GAZEWAKE_SAMPLE_ZIP_DIR`; re-packed into a scratch zip, never copied into the
repository) the pixels of a sequential PyAV decode of the same stream: a picture is `ok` only if it is within 3 grey levels of its own oracle picture and nearer to it than to the two pictures
either side by at least half of the oracle's own separation; pictures that the oracle itself cannot tell from their neighbours (black or static scenes: the PLR sample, and the repeated pictures
of the cloud exports) are `ambiguous`, not passed. SEQUENCE checks judge the order of the pictures while playing (after a seek during play, after play on from a pause, after pause and play at
once, after a step during play, and plain playing): `ok`, `dropped` (more than 2 pictures skipped because the GUI thread was behind: neutral), or bad (a picture twice or out of order, the
first one in the wrong place, a jump of more than 8 pictures such as resuming at the old place, a wrong `settled`, a timeout). Mutation proofs in the suite (`GateChecksCanFail`): labels one off,
pictures cached under the next number, an emitted picture that is the one before (right label, wrong content), and the same on a public sample: each fails the gate within seconds. Run
against the round-1 player the final gate fails by itself on failure 2 (labels 69, 80, 81, ... after a seek to a played picture) and on failure 4 (`settled` carries the old index), in quick mode, twice.

Result of the full gate (round 2, 2026-11-22, not repeated since; 16 runs, each its own process, run one after the other: 45,025 picture checks and 1,920 sequence checks, 0 bad; picture checks
36,817 ok and 8,208 ambiguous; sequence checks 1,916 ok and 4 dropped; no `unavailable`, no timeout, no failed positioning, no skipped run forward, no picture that matched no frame;
`stats.dropped` 31 in one run, 0 in the others):
- made-up clips, 1600x1200, software: neon_like 2,512 picture checks, neon_like_cb 2,512, cloud_like 2,960; default decoding: the same three streams, 0 bad. In default mode neon_like_cb and
  cloud_like were decoded on the graphics card (NV12); neon_like, like the camera's own stream, was decoded by SOFTWARE although hardware decoding was on (Qt does not hand a Baseline with only
  constraint_set0 to the graphics card; the same stream with the flags 0xC0 it did).
- public samples, software: simple 2,396, audiovisual 3,228, PLR 3,256 (514 ok, 2,742 ambiguous), simple1 2,896 (582 ambiguous), simple2 2,752 (780 ambiguous); default decoding: the same
  counts (simple 2,397), 0 bad; the three native streams were software even then, the two cloud-style ones (simple1, simple2) hardware.
EXIT RULE: if, after the fixes, the camera-like clips or the public-sample streams still showed missing or wrong pictures in SOFTWARE mode, the verdict would be GATE FAILED with the numbers, and no
retry logic would be added. They did not: 0 bad in every software run. (History: the first full runs, made while other test runs shared the PC, flagged 7 sequence checks as wrong because pictures
were dropped; judging was moved to after the pause, `dropped` became a neutral word, picture and sequence verdicts were counted apart, and all 16 runs were repeated one after the other with each later version of the gate; the numbers above are from the last.)

What still holds from round 1 (two independent measurements, made-up clips): playback holds the clock at 0.25x, 1x and 2x (rate error under 0.13 %); memory, threads and handles stay flat over 200
open/play/close cycles; close() did not hang in 96 cycles (offscreen only; on the real Windows platform it did hang until the converter thread was changed, see "close() on the real Windows platform"). Licence and signing: Qt's own FFmpeg DLLs are LGPL and signed by The Qt Company Oy; the FFmpeg DLLs inside the PyAV wheel carry libx264 (GPL) and
none of its 73 binaries is signed; with Qt Multimedia alone the shipped program needs no PyAV (it stays the test oracle and clip maker). Whether a PC that only allows signed code refuses the unsigned
ones was not tried.

Still open (nothing below blocks the test suites; each blocks shipping or needs the owner):
- The gate used public samples and made-up clips, never the owner's own recordings; the owner's real files are not checked (the pixel format, range and B-frames can be read with mp4_info.read_info).
- Hardware decoding of the camera's own stream was never exercised (Qt decodes it by software on this PC); the hardware path was gated on a constrained-Baseline twin and on the cloud-style streams only.
  One PC, one integrated GPU, Windows 11: other GPUs and drivers are untested.
- A wrong hardware picture on open-GOP leading pictures and the "pictures Qt never delivers on VFR clips with B-frames" were not reproduced (see 5): the detection and the unavailable path are
  tested, the Qt behaviour is not. The open-GOP clip of the tests has few leading pictures (3 in 120); a camera's own open-GOP stream was never seen.
- The choice of hardware or software is per process: a program that opens a full-range or open-GOP video after an ordinary one can only warn (colours) or refuse (open GOP). The window of the prototype
  does not call `configure_decoding` yet.
- Content cannot confirm the ordinal of black or static pictures (PLR: 84 % of the picture checks were ambiguous); only their labels and times are checked there.
- Playing drops pictures when the GUI thread is behind (counted in `stats.dropped`: 31 in one of the 16 final runs, 0 in the others; up to 32 in a run while other jobs shared the PC): by design,
  not measured as a speed. Tests that compare the labels of the first pictures after play starts with consecutive numbers failed twice in 64 runs of their class or of the whole file on a busy
  PC (for example [31, 32, 33, 36] instead of [31, 32, 33, 34] in `test_a_picture_that_was_shown_before_is_passed_over_when_playing_on`), so those four tests switch the dropping off
  (`never_drop_pictures`: MAX_IN_FLIGHT patched); their assertions are unchanged. The dropping rule has no test of its own in tests/test_qt_decoder.py.
