# gazewake_qt - the Qt prototype

A native desktop front end for GazeWake (PySide6). It is a prototype kept apart from the shipped program: nothing under `gazewake/` imports it and it is not part of the release zip.
It reads an eye-tracker export (a zip) through the existing `gazewake` code (`data.py`), plays the scene video frame by frame and shows the gaze on it in one window with dockable panels.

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

## Status of the Qt Multimedia player (2026-11-22): works on made-up clips, NOT ready to ship

What holds (two independent measurements, made-up clips only, one PC with an integrated GPU):

- Closed-loop requests are exact: about 14,700 checks by the builder and about 31,000 by the independent check found no picture shown under another picture's number on clips with
  no B-frames or with a closed GOP (hardware and software decoding, with a one-byte cache). A plain `QMediaPlayer.setPosition` is NOT exact on its own (47% wrong on the VFR+B-frame clips).
- Playback holds the clock at 0.25x, 1x and 2x (rate error under 0.13%); memory, threads and handles stay flat over 200 open/play/close cycles; close() did not hang in 96 cycles.
- Licence and signing: Qt's own FFmpeg DLLs are built without GPL (LGPL) and are signed by The Qt Company Oy. The FFmpeg DLLs inside the PyAV wheel carry libx264 (GPL) and none of its 73 binaries is signed.
  With Qt Multimedia alone the shipped program needs no PyAV; PyAV stays as the test oracle and the clip maker. (Whether a PC that only allows signed code refuses the unsigned ones was not tried.)

Known failures that the committed tests do NOT catch (found by the independent check; each needs a fix and a test before anything depends on this player):

1. Play after a seek or a pause at 1600x1200 can take 0.2 to 11 seconds or never start (software decoding: 6 of 6 runs never started). A non-emitting goal demands cursor == goal and the nudge overshoots.
2. A seek during play to a picture that is already in the cache shows it once and then resumes at the old position (94 of 108 runs at 640x480). The PyAV player does not do this.
3. A frame table with one row more than the video wedges the player: no error, `finished` never comes, later requests are never answered. A table that is shorter is fine.
4. On VFR clips with B-frames a few pictures (about 0.3 to 0.7%) are never delivered by Qt in any mode; a request for one fails after 2.5 to 5 seconds. The cause is unknown. The PyAV player reaches them.
5. Hardware decoding of an open-GOP clip with leading B-frames showed a wrong picture under the right label in 0.17 to 0.75% of seeks (software decoding: none). Only a content check sees it.
6. Hardware decoding of a full-range (yuvj420p) video is about 11 of 255 off on average (limited-range expansion applied to full-range data); software decoding is right. The made-up zips are full-range;
   what a real scene video uses is not known: check one real file (the pixel format, the colour range and whether the video has B-frames).
7. `settled` for the old index can fire before the answer to a step that was issued while playing; the step at 1600x1200 is 3 to 4 times slower than in the PyAV player; software decoding at 1600x1200 is a fallback only
   (cold seek p95 about 360 to 400 ms, a long GOP costs seconds).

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
