# gazewake_qt - the Qt prototype

A native desktop front end for GazeWake (PySide6). It is a prototype kept apart from the shipped program: nothing under `gazewake/` imports it and it is not part of the release zip.
It reads an eye-tracker export (a zip) through the existing `gazewake` code (`data.py`), plays the scene video frame by frame and shows the gaze on it in one window with dockable panels.

## Status 2026-11-23 (read this first)

The window (one main window with dockable panels, light / dark / system theme) runs on the PyAV player on Windows. The Qt Multimedia player is the one that could be shipped (LGPL, signed
by The Qt Company Oy), but it is NOT the default on Windows: on the real Windows platform plugin its `close()` never returns (about 10 hung runs by the builder and 6 of 6 by the checker,
all offscreen runs close). Cause not found; a deadlock between Python code on Qt's demux thread and the GUI thread is suspected. `player_factory.auto_order()` therefore puts PyAV first on
Windows and Qt Multimedia first elsewhere (both untested outside Windows). Choose by hand with `--player pyav|qtmm` or the environment variable GAZEWAKE_PLAYER. PyAV carries GPL libx264 and
unsigned binaries, so nothing in this package can be shipped as it is.

What the window does now (tested on made-up recordings and the public PyNeon samples only):
- `python -m gazewake_qt` without `--zip` asks for the export in a file dialog (closing the dialog ends the program); with `--zip FILE` it opens that file.
- The recording is read on a worker thread (`loader.py`) behind a small window with a bar that moves in steps and a Cancel; IMU tables are read in chunks (at most 2,000,000 rows); 30 and
  60 minute made-up recordings load without freezing the window. The tracks keep min / max / mean per time bin (`scale.py`), so a one-sample spike stays visible at every zoom; pupil tracks
  are means over 100 ms. The timeline draws per pixel column (`timeline.py`).
- The second video dock is saved in the layout, the window place is restored, the overlay colours follow the theme, and "follow the system" theme works.

Known problems (the first two come from the independent re-check of the decoder on 2026-11-23, which otherwise found the accuracy gate sound: 86 runs, 49,724 pictures, none wrong):
- The regression test for failure 1 (`test_playing_on_when_qt_is_ahead_of_the_shown_picture_starts_at_once_and_does_not_seek_again_and_again`) is racy: its injected late pause outlives a newer
  play or seek, so it fails on the fixed player when run alone (9 of 10 in software mode) while it passes in full-file runs. The fix: cancel the injected pause whenever the player issues a
  newer command. Until then run the whole file, not that test alone.
- A video that Qt cannot open (no index, junk, empty) leaves requests unanswered (neither `settled` nor `unavailable`); only `errorOccurred` and the 15 s "did not start" message tell. The
  PyAV player is not affected. Both should answer such requests with `unavailable`.
- On a large display scaling the window can be bigger than the screen and the timeline cut off; the second monitor and Linux / macOS were never tried (one screen, no other machines).
- There are no marks, no map and no analysis panels yet: the vertical slice is not done.
- The sections "Two ways to decode the video" and "Choosing hardware or software decoding" were written before round 2 and do not mention the automatic choice made from the video's index.

## Two ways to decode the video

| | module | needs at run time |
|---|---|---|
| PyAV (FFmpeg through the `av` package) | `player.py`, `player_qt.py` | `av` |
| Qt Multimedia (QMediaPlayer + QVideoSink) | `qt_player.py`, `qt_device.py` | PySide6 with QtMultimedia (PySide6_Addons) |

Both read the video in place from the stored member of the zip (nothing is extracted or written), take frame numbers and times from the export's frame table (`player.FrameTable`) and offer
the same signals and methods (`frameReady(index, QImage, time_ms)`, `playingChanged`, `finished`, `errorOccurred`, `seekToFrame`, `seekToTime`, `step`, `play`, `pause`, `setSpeed`, `close`).
`QtMultimediaPlayer` has two more signals: `settled` says that every request is answered (the tests wait on it instead of sleeping) and `released` says that close() is complete.
`close()` of the Qt Multimedia player returns only when Qt's objects are deleted (it runs a nested event loop for that, normally a few milliseconds); the player also closes
itself when the application emits `aboutToQuit`.
`qt_bench.py` and the tests use PyAV only as the oracle and as the clip maker.

## Status of the Qt Multimedia player (2026-11-22, round 2): the gate on camera-like clips and public samples is passed in software and in default mode; NOT yet ready to ship

The independent check of round 1 found seven failures that the committed tests did not catch. Round 2 reproduced each with a failing test first, fixed it, and added a gate that judges
every picture by its CONTENT, on clips that look like what the cameras write and on the public sample recordings (public samples, not the owner's own recordings). All numbers below
are counts; timings were taken on a PC that another job shared, so no speed is claimed.

Round-1 failures (tests/test_qt_decoder.py, classes FailuresOfTheIndependentCheck, WarningsAndUnavailablePictures, DecodingPolicy; before the fix 7 of the 8 first tests failed: 5 failures, 2 errors):

1. Play after a seek or pause never starting: playing on needed Qt to sit exactly on the shown picture and the run forward overshoots, so it seeked again and again (the retry counter was never touched).
   Now Qt may sit up to 2 pictures before the shown one (the pictures from 3 below the shown one up to it, which Qt may deliver again, are passed over and not even converted; lower numbers
   are not, so a loop that wraps still plays) or up to 4 after it when all of them are cached (they are shown first); a goal gets at most 4 seeks, then a plain error and playing goes on from
   where Qt is. Test: Qt that pauses 3 pictures late (injected, so it does not depend on the PC speed): before, no picture in 8 s; now the next picture at once and at most 4 seeks
   (and a test that a looping player standing on the last picture plays on from picture 0). A first version of the gate (it judged pictures while Qt was still playing, which stalls the GUI thread) also found it on the
   round-1 player at 1600x1200 in software: play never started in 4 checks and one pass made 398 seeks for 110 requests. The final gate (it pauses before judging, and pauses and plays again at
   once with an empty cache) did not provoke it on the round-1 player in one run: the injected test is what reproduces failure 1 reliably.
2. Seek or step during play to a cached picture showed it and went on at the old place: the cache hit never stopped Qt. Now a hit during play stops Qt and plays on from the shown picture.
   Test: after a seek to a played picture the next 11 labels are that picture and the 10 after it (before: 14, 36, 37, ...).
3. A table with one row more than the video wedged the player: `mp4_info.py` counts the video's pictures (stsz) and the player refuses at open with "The frame table has N rows but the video
   has M pictures." (`failed`, `failure`, `errorOccurred`; every later request is answered with `unavailable` and `settled`). A shorter table stays fine. Backstop for any goal that cannot be
   reached (the index unreadable, a picture Qt never delivers): at most 4 seeks, then `errorOccurred` ("could not be shown"), `unavailable(index)`, the picture before it stays, and the player
   goes on. Tests for both, one with the up-front check switched off.
4. `settled` of the old picture before the answer to a step during play: `step()` no longer pauses (and pumps) before the goal exists. Two tests on the order of the events.
5. Detected at open and handled loudly (never a wrong picture without a message):
   (a) B-frames: a warning (`warning` signal, `warnings` list) saying that Qt may not deliver some pictures (the independent check saw none missing in 200 of 200 runs: the wording over-claims
       and should say "may not"); a picture that does not come is `unavailable` within a few seeks (injected test).
       The "0.3 to 0.7 % never delivered" of round 1 was NOT reproduced: all 1200 pictures of a VFR clip with B-frames were delivered in both modes (scan of every picture, one run each).
   (b) Pictures shown before the key frame they follow (open GOP with leading B-frames; hardware showed a wrong picture there in round 1): detected from stts, ctts and stss, software decoding
       is chosen, and if the process already decodes on the graphics card the video is refused (`failed`, `unavailable`). The wrong hardware picture itself was NOT reproduced in round 2
       (300 of 300 right in the independent check), so the detection is tested on hand-assembled indexes and the policy with a patched index. The builder's claim that x264 cannot write an open
       GOP is WRONG: the independent check made one with profile high, preset fast and x264-params keyint=30:min-keyint=10:scenecut=0:bframes=3:open-gop=1:b-adapt=0 at 640x480 (4 leading pictures);
       a clip like that should replace the hand-assembled indexes in DecodingPolicy.
   (c) Full-range video (video_full_range_flag from the SPS VUI): software decoding is chosen (mean difference to the oracle 1.0 against 6.9 to 7.0 with hardware decoding); if the process
       already decodes on the graphics card, a warning that the colours are not exact. Qt reads the choice once per process (probe: hw, sw, hw gives NV12 three times), so it can only be
       made before the first player: `qt_player.configure_decoding(False)`, or open the video that needs it first. An index that cannot be read means software decoding and a warning.
   `mp4_info.py` reads the moov box with the standard library only (tests/test_mp4_info.py, 56 tests; run on the default Python). On the five public samples it agrees with PyAV: the camera's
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
first one in the wrong place, a jump of more than 8 pictures such as resuming at the old place, a wrong `settled`, a timeout). Mutation proofs in the suite: labels one off, pictures cached
under the next number, an emitted picture that is the one before (right label, wrong content), and the same on a public sample: each fails the gate within seconds. Run against the round-1
player the final gate fails by itself on failure 2 (labels 69, 80, 81, ... after a seek to a played picture) and on failure 4 (`settled` carries the old index), in quick mode, twice.

Result of the full gate (16 runs, each its own process, run one after the other: 45,025 picture checks and 1,920 sequence checks, 0 bad; picture checks 36,817 ok and 8,208 ambiguous;
sequence checks 1,916 ok and 4 dropped; no `unavailable`, no timeout, no failed positioning, no skipped run forward, no picture that matched no frame; `stats.dropped` 31 in one run, 0 in
the others):
- made-up clips, 1600x1200, software: neon_like 2,512 picture checks, neon_like_cb 2,512, cloud_like 2,960; default decoding: the same three streams, 0 bad. In default mode neon_like_cb and
  cloud_like were decoded on the graphics card (NV12); neon_like, like the camera's own stream, was decoded by SOFTWARE although hardware decoding was on (Qt does not hand a Baseline with only
  constraint_set0 to the graphics card; the same stream with the flags 0xC0 it did).
- public samples, software: simple 2,396, audiovisual 3,228, PLR 3,256 (514 ok, 2,742 ambiguous), simple1 2,896 (582 ambiguous), simple2 2,752 (780 ambiguous); default decoding: the same
  counts (simple 2,397), 0 bad; the three native streams were software even then, the two cloud-style ones (simple1, simple2) hardware.
EXIT RULE: if, after the fixes, the camera-like clips or the public-sample streams still showed missing or wrong pictures in SOFTWARE mode, the verdict would be GATE FAILED with the numbers, and no
retry logic would be added. They did not: 0 bad in every software run. (History: the first full runs, made while other test runs shared the PC, flagged 7 sequence checks as wrong because pictures
were dropped; judging was moved to after the pause, `dropped` became a neutral word, picture and sequence verdicts were counted apart, and all 16 runs were repeated one after the other with each later version of the gate; the numbers above are from the last.)

What still holds from round 1 (two independent measurements, made-up clips): playback holds the clock at 0.25x, 1x and 2x (rate error under 0.13 %); memory, threads and handles stay flat over 200
open/play/close cycles; close() did not hang in 96 cycles. Licence and signing: Qt's own FFmpeg DLLs are LGPL and signed by The Qt Company Oy; the FFmpeg DLLs inside the PyAV wheel carry libx264 (GPL) and
none of its 73 binaries is signed; with Qt Multimedia alone the shipped program needs no PyAV (it stays the test oracle and clip maker). Whether a PC that only allows signed code refuses the unsigned
ones was not tried.

Still open (nothing below blocks the test suites; each blocks shipping or needs the owner):
- The gate used public samples and made-up clips, never the owner's own recordings; the owner's real files are not checked (the pixel format, range and B-frames can be read with mp4_info.read_info).
- Hardware decoding of the camera's own stream was never exercised (Qt decodes it by software on this PC); the hardware path was gated on a constrained-Baseline twin and on the cloud-style streams only.
  One PC, one integrated GPU, Windows 11: other GPUs and drivers are untested.
- Open-GOP leading pictures and the "pictures Qt never delivers on VFR clips with B-frames" were not reproduced in round 2 (see 5): the detection and the unavailable path are tested, the Qt behaviour is not.
- The choice of hardware or software is per process: a program that opens a full-range or open-GOP video after an ordinary one can only warn (colours) or refuse (open GOP). The window of the prototype
  does not call `configure_decoding` yet.
- Content cannot confirm the ordinal of black or static pictures (PLR: 84 % of the picture checks were ambiguous); only their labels and times are checked there.
- Playing drops pictures when the GUI thread is behind (counted in `stats.dropped`: 31 in one of the 16 final runs, 0 in the others; up to 32 in a run while other jobs shared the PC): by design,
  not measured as a speed.
- tests/test_qt_decoder.py takes about 460 seconds with the public samples (the gate runs in child processes); `tools/run_tests.py` allows 600 per file, so on a slower or busy PC pass
  `--timeout 1500`. Without PySide6, PyAV or the samples the tests skip.
- The section "Choosing hardware or software decoding" below is outside this status section and was not changed: it does not yet describe the automatic choice made from the video's index.

## Make the environment

Use a virtual environment outside the repository, with Python 3.14 on Windows x64:

    py -3.14 -m venv C:\path\to\gazewake-qt-venv
    C:\path\to\gazewake-qt-venv\Scripts\python.exe -m pip install -r gazewake_qt\requirements-qt.txt

The pinned packages are listed in `requirements-qt.txt` (PySide6 6.12.0 and av 19.0.2). `av` is only needed for the PyAV player, the benchmarks and the tests.

## Run

Window (a made-up export zip, or any export):

    <venv>\Scripts\python.exe -B -m gazewake_qt --zip FILE.zip

Headless self test of the window (writes pictures and numbers into the folder):

    <venv>\Scripts\python.exe -B -m gazewake_qt --selftest --out-dir <folder>

Tests (they use made-up clips only; each file skips what it cannot run when PySide6 or av is missing):

    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_spike.py
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_decoder.py

Benchmarks (only made-up recordings; every path is given on the command line, nothing in the repository is written):

    # the PyAV player
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\bench.py --zip <made-up.zip> --workdir <folder> --out-dir <folder>

    # the Qt Multimedia player against PyAV as the oracle
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\qt_bench.py make-clips --dir <folder>
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\qt_bench.py run --dir <folder> --out-dir <folder> --decode default --streams c640_b2 c1600_b2
    <venv>\Scripts\python.exe -B -X utf8 gazewake_qt\qt_bench.py run --dir <folder> --out-dir <folder> --decode sw --sections accuracy latency playback

`qt_bench.py run` takes `--sections` (accuracy latency playback memory stale scrub audio), `--streams` (the names printed by `make-clips`) and `--quick` (fewer repetitions).
Qt reads the choice between hardware and software decoding once per process, so `--decode default|hw|sw` is set before the first player and one run measures one mode.
Run a benchmark on an otherwise idle PC: the timings depend on what else is running.

## Choosing hardware or software decoding

`qt_player.configure_decoding(False)` (or the constructor option `hardware_decoding=False`) sets `QT_FFMPEG_DECODING_HW_DEVICE_TYPES=none` before the first player is made; Qt then decodes in software.
`True` removes the variable. Without a call Qt decides (hardware where the PC offers it).
