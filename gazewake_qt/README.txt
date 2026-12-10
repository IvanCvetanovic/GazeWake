# gazewake_qt - the Qt prototype

A native desktop front end for GazeWake (PySide6). It is a prototype kept apart from the shipped program: nothing under `gazewake/` imports it and it is not part of the release zip.
It reads an eye-tracker export (a zip) through the existing `gazewake` code (`data.py`), plays the scene video frame by frame and shows the gaze on it in one window with dockable panels.
To use it with the folder of a whole study (`--study`), see the section "Study folders" further down, after "Make the environment".
The dated "Status" sections below were written before the study window existed, so what they list as missing does not cover it (it reads the raw wristband tables and has "Compare values").

## Status 2026-11-24 (read this first)

Round 4 (2026-11-24) added marks, the map, the window fitting and the decoder leftovers; every Qt test file passes on made-up recordings and the public samples (long 46, spike 144, marks 81, map 92,
display 56, player failures 61 with 7 skipped, mp4 82 with 4 skipped, close on the real platform 14, decoder 88 with the public samples). The Qt Multimedia player was also run headless (no window, no
frame saved) on four of the owner's own recordings (Pupil Cloud exports, H.264 Main 1600x1200, about 30 fps, sound track): 344 pictures per recording judged against PyAV pixels, none wrong; one run
used the real Windows platform plugin and ended normally. A window with the Qt Multimedia player has not yet been shown on a real desktop with one of those recordings. This file is a dated build log: where an older section below says that something was never run on the owner's own recordings, this status (the newer one) wins.

### Status 2026-11-23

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
- Qt's own error before the first picture still makes the player failed for good, and the owner has not accepted that (see "Videos that are cut short, the open timeout, Qt's own verdict
  and sound"). A video that Qt cannot open at all (junk, empty, no index, a codec it has no decoder for) is answered at once.
- 10 bit video (H.264 High 10, H.265 Main 10) is refused at open since round 5 (see "Decoder leftovers of the leftovers"): Qt hands out such pictures as YUV420P10 and cannot convert them to a QImage.
  Before, every request ended `unavailable` after 4 seeks of 8 s each (about 32 s) and the player was not `failed`. Other codecs with more than 8 bits (VP9 profile 2, AV1) and a video whose
  parameter set cannot be read were not tried.
- A video that is cut short is only recognised from its index, so only when the index (moov) is whole; the index of a fragmented MP4 does not hold the pictures, so a fragmented file that is
  cut is NOT handled (it behaves as it did before round 4; left as it is on purpose). With the index first and whole the cut part is answered at once and the rest plays exactly (the player
  was tested on made-up clips; the layout and the rule of what is lost were also checked on the index of the public samples; the owner's own recordings were never looked at). The cut handling
  assumes that the sound and the pictures are interleaved in time: a cut file that stores its sound in a block apart from its pictures is refused at open (round 5).
- Every H.265 video is decoded by software and shown with a note that its colour range is not read: `mp4_info.py` does not parse H.265 parameter sets (see "Choosing hardware or software decoding").
- Window size: the window now fits the screen at the scalings and sizes that the tests try (tests/test_qt_display.py; a compact layout for small screens), but the independent check found a band
  that the tests missed: at 1920x1080 with 125 % scaling (a 1536x816 area) and at 1600x900 the timeline rows are cut by about 55 px in the standard layout, and the playback bar's minimum width keeps
  1280x720 and 1366x768 at 200 % from fitting. The second monitor, a screen that is unplugged while the program runs and a change of the Windows scale at run time are tested with fake
  screen lists only; a 4K laptop at 200 %, Linux and macOS were never tried (one screen, no other machines).
- Marks (hand notes on the timeline, kept in the same annotation file as the browser viewer), the map (the GPS route from a GPX file; a street map behind it only when switched on, see below), the wristband and air-sensor tracks
  (heart rate, skin temperature ... from the Urban Heat database) exist since 2026-11-24. Round 5 (same day) fixed what the first independent checks found: two windows saving at the same
  moment no longer lose a mark (a file lock in the shipped annotation store, tests/test_annotations_lock.py), unconfirmed text in the Marks form is saved at close, the CSV clock columns use the
  browser viewer's zone (--tz), the map follow/pan, fractional scaling, the GPS speed signal, the route shift field (also with a decimal comma), the standard layout at 1920x1080 with 125 %,
  the playback bar, real IMU progress, non-interleaved sound, damaged sound indexes, 10 bit video, the reason shown for a picture that is not available. The second independent check
  still found these (not fixed; the owner stopped the work after round 5): a saved standard layout restored on a laptop screen under about 560 logical px high is 97-129 px taller than the
  screen, and a window that fills a small screen grows past it when a mark lane, a track or a dock is added later; 1280x720 and 1366x768 at 200 % cannot fit in height; the compact
  layout starts below about 1200x979 (stricter than needed); IMU pieces are parsed one by one, so a duplicate or out-of-order time at a piece boundary is not sorted out as in one big
  parse; the sentences of the route that was replaced stay in the map's status tooltip, and a reference-only route replaces a good one; the interleave limit of 10 s for cut-short
  videos is probably too generous at 1600x1200 (the owner's recordings alternate sound and pictures chunk by chunk, so they are not affected), a crafted key-frame table can freeze the
  window for a long time, and Qt's own refusal of a video before its first picture is still final. There are no analysis panels yet (areas of interest, stimulus, face, voice, survey,
  comparison, live, statistics): the vertical slice is the video, the gaze, the timeline, the marks, the map and the wristband tracks.
- Street map (2026-11-25): the map panel has a "Street map" switch (beside "Follow", also in the "More" menu) that draws OpenStreetMap tiles behind the route. It is OFF until the person
  switches it on (the choice is remembered in the settings file) and the program makes no network request of its own before (a file that you name on a network is another matter: "Network paths" in
  `docs/DATA_POLICY.md`): `map_tiles.py` (the only module that uses QtNetwork, imported only
  when the switch is first turned on) asks tile.openstreetmap.org for the 256x256 pixel pictures of the view, at most 4 at a time, with a User-Agent that names the program, a disk
  cache of at most 150 MB in the program's cache folder and the newest 192 pictures in memory; a failed tile is asked again after 30 s and the failure is said once in the map's status line.
  The server learns which area is looked at and the IP address of the PC (the status line says so); the credit "(c) OpenStreetMap contributors" is drawn in the corner. The tile maths
  (`tile_math.py`) is plain Python and tested everywhere (tests/test_tile_math.py); the loader and the panel are tested with a stand-in for the network (tests/test_qt_map.py, StreetMap*
  classes). The tiles are placed through the same projection as the route (an equirectangular local plane, which differs from Web Mercator by far less than a pixel over a walk). One real tile
  (the whole world, zoom 0) was fetched through the real path once; the panel was not looked at on a real screen with real tiles by anyone but the owner. Not done: a link on the credit,
  other tile servers, offline tiles, a limit on the disk cache other than its size.
- The Urban Heat database (`--db FILE`, else the first `database/build/urban_heat.sqlite` found in the folder of the zip and up to 8 folders above it, as the browser viewer finds it) gives the
  wristband, air sensor and weather columns as tracks (per-minute values). Without it the signals list shows only the eye tracker and the movement sensor. Heart rate and wrist skin
  temperature are ticked by default when they exist. The raw wristband CSV files of a participant's empatica folder cannot be read directly (no time column), by the browser viewer either.

Fixed on 2026-11-23: the regression test of failure 1 of the Qt Multimedia player, in class FailuresOfTheIndependentCheck of tests/test_qt_decoder.py:

    test_playing_on_when_qt_is_ahead_of_the_shown_picture_starts_at_once_and_does_not_seek_again_and_again

was racy: its injected late pause of Qt could fire after the player's newer play or seek, so it failed on the fixed player when run alone (9 of 10 runs in software mode by the
independent check, 2 of 3 again on 2026-11-23) and passed in the whole file. The injection now models what Qt does (see "Tests"); the fixed player passes it 20 of 20 alone in each decoding
mode, and the old player of commit 8a821a1~1 fails it 10 of 10 in each, by the real fault (hundreds of seeks, no picture in 8 s). Also new: a real open-GOP clip (`open_gop_like`) and an
H.265 clip (`hevc_like`) in the tests.

Fixed in the decoder leftovers round (2026-11-23, see "Videos that are cut short, the open timeout, Qt's own verdict and sound"): a cut-short video answers its missing pictures at once and
its intact part keeps working exactly; the open timeout counts progress (nothing read for 15 s) and has a cap of 5 minutes; the Qt-error path has tests that fail when Qt's verdict is ignored; what
the player does with sound is written down and tested.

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
own verdict before the first picture (error or InvalidMedia), a source that cannot be read (the zip is gone: the constructor used to raise), or the open timeout (first version: no picture
within 15 s; now see "THE OPEN TIMEOUT" below) makes the player `failed` with a plain reason (`failure`, one `errorOccurred`); every waiting and every later request is answered `unavailable` then `settled`; a playing player gets
`playingChanged(False)`. Measured on this PC: junk bytes, an empty member, a file with a header but no index, a codec that Qt's FFmpeg refuses (uncompressed video in a QuickTime file) are
reported by Qt itself (no timeout needed); a video that Qt never answers is covered by the open timeout (simulated). A video that opens but is cut short is not refused as a whole (see
"Videos that are cut short ..."). An MP4 whose index (moov) is at the END plays fine and
is not refused. A deflated member, a missing video member and two videos are refused by the loader (data.load) with a plain sentence before any player exists. The PyAV player was not
touched. Two behaviour changes the owner has not yet accepted: the open timeout (now counted by progress, with a cap, see below), and that any Qt error before the first picture is fatal.

Tests: `tests/test_qt_close_real.py` runs `gazewake_qt/close_probe.py` as a child process with the real platform plugin (no window is shown: a QGuiApplication, and the main window made
with WA_DontShowOnScreen), 25 s hard limit per child, killed by process id on overrun (a timeout FAILS), skipped with the reason printed when only the offscreen platform is available.
`tests/test_qt_player_failures.py` holds the failure cases (offscreen, in-process, bounded waits; the cut-zip close runs in a child with a 40 s limit). Run the first one against the
committed code of 8a821a1 with GAZEWAKE_QT_PACKAGE_ROOT pointing at a copy of that package: it fails within its limits (22 child timeouts in 13 tests) and does not hang. On the fixed
code it made 1,910 consecutive open-to-close cycles (independent check) and 14 of 14 tests passed on an idle PC (30.8 s, run by the owner of the session on 2026-11-23).
Weak spots found by the independent check: the Qt-error path was covered by few tests (ignoring Qt's verdict in memory passed 15 of 16 of them, because they shrank the open timeout): fixed, see
"Videos that are cut short ...". Not yet fixed: the "closing the window stops the decoder thread" checks look at the converter QThread only since `selftest.player_threads` was added; the two `close()`
branches without a QCoreApplication and the `weakref.finalize` path off the real platform are untested.
Still unproven: other GPUs and drivers, other Windows builds, Linux, macOS, a second monitor, a real (shown) window, idle-PC timings.

## Videos that are cut short, the open timeout, Qt's own verdict and sound (decoder leftovers, 2026-11-23)

CUT SHORT. A video file whose index (moov) is whole and in front but whose pictures stop (the mp4 was cut before it was zipped; or the zip was cut after the recording was loaded:
`qt_device.available_length` takes what the zip file still holds into account) used to be answered picture by picture by Qt: every picture beyond the cut took 4 seeks of 8 s (about 32 s) to
be given up, and Qt's demuxer, which reads the half sample at the end of the file, reports "Demuxing failed" / "Invalid data found when processing input". Measured on this PC with made-up
320 x 240 clips and the committed player (default decoding, one run each, so read it as what was seen): `cloud_like` cut at 60 % was refused AS A WHOLE (`failed`, "Demuxing failed" came before
the first picture); in the clips with B-frames (`cloud_like_b`, `open_gop_like`) the last two pictures in front of the cut (for example 69 and 71 of a cut at 60 %) were never delivered, which is
most likely because the decoder holds the last pictures of a video with B-frames for re-ordering and Qt does not flush it after the error (an inference, not shown directly: the two missing
pictures match the re-ordering depth of 2 that these clips declare, and ending the device on a sample boundary makes them arrive); `neon_like` (cut at 30 and 90 %) played as far as it went.
What is done now:
- `mp4_info.read_info` also reads where every sample lies (`sample_offsets`, `sample_sizes`: stsz or stz2, stsc and stco or co64; `other_tracks` holds the same for the sound and every other
  track) and `mp4_info.lost_pictures(info, length)` turns that and the number of bytes that exist into a `Lost`: `end` is the start of the first sample of ANY track that is not completely
  inside those bytes (None: the video is whole), and `lost[n]` is 1 for picture n (its number in the shown order, its row in the frame table). The rule is CONSERVATIVE: a picture is lost
  when its own sample is not completely in front of `end`, or when any sample from the key frame that starts its group of pictures up to it (in stream order) is not; so a B-frame, which is
  stored after the pictures it needs, is covered, and in a video with leading pictures (an open GOP) also every sample of the group before is needed. It is NOT a promise that every picture
  that is not lost is delivered by every decoder. A layout that does not add up (the chunks do not hold all the samples) gives no layout and a note; nothing is guessed. A fragmented MP4 gives
  a `Lost` of no pictures at all (`count` 0, `end` None: the sample tables of its index are empty), NOT None as an earlier docstring said (test `FragmentedFile`): nothing is known about it, so it
  behaves as before and a fragmented file that is cut is not handled. Round 5 adds two rules (see "Decoder leftovers of the leftovers"): a sample that claims more bytes than the file has although a
  whole sample lies after it is the index lying and is no cut (`Lost.ignored`, `Lost.is_cut`), and a cut file whose sound lies apart from its pictures is refused at open.
- The layout was compared with PyAV's packet positions and sizes on 14 whole files in a one-off run of round 4 (the six recipes of `qt_clips`: neon_like, cloud_like, cloud_like_b, open_gop_like,
  hevc_like, full_range_like; a clip with an AAC track, a clip at constant frame rate, a remux with the index last, and the five public samples; all equal, nothing lost in any; that run is not
  repeated and not in the repository). `tests/test_mp4_info.py` repeats it on 12 of them: five recipes (not full_range_like), the remux with the index last, one AAC clip
  (`qt_bench.make_audio_clip`, short) and the five public samples when GAZEWAKE_SAMPLE_ZIP_DIR is set (the clip at constant frame rate and full_range_like are not in the tests; the earlier text said
  "15 files" and "six of these"). On copies cut at 30, 60 and 90 % the lost pictures equal what a second implementation of the rule gets from PyAV's packets (`CutVideosAgainstPyAV`).
- `qt_player.py`: a request for a lost picture is answered at once, where a request becomes the goal in progress (`_answer_lost_goals`, called from `_pump`; so it keeps its place behind the
  request that is still being served and is replaced by a newer one like any other): an error with the plain reason ("Picture N cannot be shown: the video file ends here: it was cut short."),
  then `unavailable(N)`, then `settled`; no seek, no timeout (`stats.seeks` and `stats.timeouts` do not move; the tests assert that, and a bound of 3 s per request that only bounds a failure). The
  reason is also `player.unavailable_reason(index)`; the signal `unavailable(int)` is unchanged. A player that is playing goes on playing; at the cut the end of the video is the last picture
  that exists (`_last_playable`): it stays on the screen, `playingChanged(False)` and `finished` come. A lost picture is never converted or kept, whatever Qt delivers. A warning is sent once at open: when the
  lost pictures are the last ones, "This video file is cut short: it holds N of its M pictures, and the pictures from number K on (about S s into the recording) cannot be shown."; when a video
  that stores its pictures out of order loses pictures in the middle (a B-frame that is shown before a lost one may survive, so "from number K on" would be false; found by the independent check),
  "This video file is cut short: it holds N of its M pictures. The first picture that cannot be shown is number K (about S s into the recording), and J more cannot be shown either; some pictures
  after it can still be shown." (test `TheCutWarningTellsTheTruthForReorderedVideo`). A cut that leaves no picture refuses the video at once ("The video file ends before its first picture: it was
  cut short.").
- The device given to Qt (`ZipMemberDevice(source, end=...)`) ends at `Lost.end`: Qt then sees the end of a video, not half a picture, delivers everything that can be decoded (also the last pictures of
  a video with B-frames) and reports no error (the tests assert that no text but the player's own reason reaches `errorOccurred` while a cut video is used). With the mutant in memory that does not end the
  device there (`no_device_end`), 11 of the 20 tests of the class `CutShortVideos` fail: 9 because Qt then reports "Invalid data found when processing input", and 2 (B-frame clips)
  because a picture that exists is not delivered (before the assertion on Qt's errors was added the mutant failed only the 3 B-frame tests); the mutant that does not answer lost requests by itself fails 12 of them.
- The index cut away (an mp4 with the index last, cut) stays refused by Qt's own verdict (test `test_the_index_itself_cut_away_stays_refused`). An index (moov) that is itself cut is NOT covered by
  the open timeout in general (the earlier text said "an index cut in the middle is covered by the open timeout"). Probe of round 5, one run each, a 1,866-byte index cut at 5, 20, 50, 80, 95 and
  99 % of its length: the cuts near either end (5, 95, 99 %) were answered by the open timeout ("The video did not start: nothing was read from it for 2.5 seconds ...", limit set to 2.5 s for
  the probe); the cuts in the middle were refused by Qt within 0.23 s with Qt's own text ("Cannot create codec,No SW decoder found" at 20 %, "Could not open file" at 50 and 80 %). The existing
  test `VideoThatQtSaysNothingAbout` covers only the first 200 bytes of a video.
Tests (`tests/test_qt_player_failures.py`; the player-level ones use only the public surface of the player, no patched time limits, an oracle made from the WHOLE clip and the cut copy for the player):
`CutShortVideos` - neon_like, cloud_like and cloud_like_b cut at 30, 60 and 90 %: every picture that exists is asked for in a shuffled order, with requests for lost pictures in between, and judged by
its CONTENT (the number written in it, the nearest oracle picture, the pixel difference); every lost one must be answered within 3 s without a seek or a timeout; plus bursts of requests (the
newest wins, the one in progress is finished, one `settled`), a lost request during play, playing to the cut, a request before anything has opened, the zip cut after it was loaded, the reason, a
cut that leaves nothing, the index cut away, and a whole video that must not be touched. The open-GOP clip is refused by design in a process that already decodes on the graphics card, so
`CutShortInSoftware` cuts it (and neon_like, cloud_like, cloud_like_b once more) in a CHILD process that decodes by software (`GAZEWAKE_QT_SOFTWARE=1` is read by `setUpModule`; the test
`CutShortVideosBySoftware` starts it with a hard limit of 300 s and kills it by process id on overrun). Run against the committed package of eedb4a5 (a copy made with `git archive`, with the new
test file and the new recipe laid over it): most of these fail (the final run: 15 of the 20 tests of `CutShortVideos`, 14 of them by behaviour and 1 by the missing `unavailable_reason`, and 6 of the 7 in the child);
the five that pass there are the whole-video control, the index-cut-away test (kept behaviour), the two order-of-answers tests (burst, lost request last: the committed
player does answer those, after its seeks) and the cut that leaves nothing.

THE OPEN TIMEOUT. One policy replaces the fixed 15 s (OPEN_TIMEOUT_MS used to be a limit from the start): the open is declared failed when NOTHING has been read from the video for
OPEN_TIMEOUT_MS (15,000: every read that hands bytes to Qt resets it, `ZipMemberDevice.last_read`, stamped by Qt's thread with `qt_player.CLOCK`), and in any case when no picture has arrived
OPEN_CAP_MS after the start (300,000 = 5 minutes), however much is still being read (a decoder that reads for ever). The check runs in a GUI-thread timer (`_check_open`), which sleeps until
the earlier of the two limits can be reached. The plain sentence says which happened: "The video did not start: nothing was read from it for 15 seconds and no picture arrived ..." or "... no
picture arrived within 5 minutes, although it was still being read ...". If both are true it is the first. Network paths: the shipped loaders refuse them (`data.load` calls
`data.require_local_zip` first, which judges the path text before anything is asked of the disk; the web program's cli, library and annotations do the same for their folders), but `localpath` states that a DRIVE LETTER connected to a share is the user's own
choice and is not refused, so a slow share is possible; a slow local disk or a USB stick is the same case, which is why the policy counts progress and not time. (Changed 2026-12-04: a recording zip on a network is judged by the text of its path before the app looks for a database around it, remembers its folder or opens the zip;
`tests\test_qt_network_zip.py` watches every way to the disk with a made-up host name; not tried on a real network: "Network paths" in `docs/DATA_POLICY.md`.) Tests: `OpenTimeoutDefaults` (the values
the program runs with, the wording), `OpenTimeoutPolicy` (limits made small, 300 ms and 3 s, and a clock that the test advances by hand: not read for the idle time fails and not before, a slow but steady
reader whose open takes 6 times the idle limit by the clock is not refused, a reader that stops fails after the idle time from its last read, a reader that never stops fails at the cap with its own
sentence, both at once say the idle one, the device stamps reads and a read at the end of the video is no progress) and `OpenTimeoutPolicyWithARealSlowDisk` (a smoke test with the real clock, idle limit 0.5 s and cap 30 s: Qt really reading a source whose every read waits 100 ms for a permit is not
refused; a source that stops answering is refused after the idle time and `close()` still returns). The mutant that keeps the old policy (one fixed limit from the start, reads do not count) fails 6
of the 10 tests of these three classes (2 + 6 + 2; the earlier text said 11) and `VideoThatNeverAnswers` (all but the smoke test with the real disk, which a fixed limit also passes); that mutant
run was reported by the builder of round 4 and was not repeated in round 5.

QT'S OWN VERDICT. Ignoring Qt's error in memory (`_cannot_open` doing nothing) passed 15 of the 16 tests of this file on the committed code (and the mutant that ignores only `errorOccurred`: 15 of 16;
the one that ignores only the status InvalidMedia: 16 of 16), because they shrank the open timeout to 2.5 s and the timeout answered anyway. Now `QtAnswersAlone` makes it 60 s, so only Qt can answer within
the 12 s waits, and asserts the sentence ("The video cannot be opened by Qt Multimedia (...)", not "did not start"). What produces a Qt-only error (the index of the video reads fine and the frame table
matches; measured with the clips PyAV can write): junk, an empty member and a header without an index (Qt sends `errorOccurred` FormatError and then InvalidMedia); a valid index over a payload of zeros or random
bytes ("Invalid data found when processing input"; Qt sends the error and then EndOfMedia, NO InvalidMedia); a sample entry for which Qt has no decoder (a byte-patched 'zzzz': "Cannot create codec, No SW decoder
found"); H.264 pictures under the names hvc1, mp4v or vp09 (the decoder is there, the data are not for it); uncompressed video in a QuickTime file. Every codec that PyAV can write into an MP4 or MOV here
(H.264 in 4:2:0, 4:2:2, 4:4:4 and RGB, H.265, VP9, AV1, ProRes, MJPEG) is opened by Qt: none is refused; 10 bit H.264 opens too, but every picture that was asked for was `unavailable` (one request in each probe of the builder, several in the independent
check) while the player was not `failed`. The cause, found in round 5: Qt delivers YUV420P10, which `toImage()` cannot convert (12 of the 16 pictures that Qt delivered for one request were
`convert_failed`). That is now refused at open by the index (see "Decoder leftovers of the leftovers"). `VideoThatOnlyQtCanRefuse` has the inputs that only Qt can refuse; `WhatQtSaysOnItsOwn` simulates the two routes alone (a Qt player that only
sends the status InvalidMedia; one that only sends an error), because every real input makes Qt send the error first, so the InvalidMedia route could be removed without any real input noticing, and shows
that an error AFTER the first picture is told but does not refuse the video. Mutants against the new file: ignoring Qt's verdict fails 13 of the 54 tests that run in the process (the file has 61, 7 run in the child), ignoring
`errorOccurred` fails 7, ignoring InvalidMedia fails 1 (the simulated one).

SOUND. Facts from the code and from offscreen runs; nothing can be HEARD offscreen and nothing here may be. The default is `audio="off"`: no QAudioOutput is made, `player_factory.make_player`, the controller
and the window pass no `audio` option, so the program plays no sound at any speed (a video with a sound track still opens, `hasAudio()` is True and one audio track is listed, but the Qt player has no output (`audioOutput()` is None)
to play it on). With `audio="muted"` the constructor makes an output and calls `setMuted(True)`; nothing in the player ever changes that, so it stays muted at every speed, through seeks, steps and play (tested at
0.25 to 2x, 48 kHz and 44.1 kHz mono AAC). With `audio="on"` the output is unmuted at volume 1.0 and `setSpeed` only changes the playback rate: it is NOT muted at 0.25x or 2x (what Qt does to the pitch was not checked), and it is not
muted during the runs forward (16x, 4x, 1x) that every seek and step makes, so each of them would be audible; the mode is unused. The output is made whenever audio is not "off", also for a video that has no
sound track (the constructor cannot know yet). `close()` deletes the output and the Qt player (after `released` they are no longer valid objects). The offscreen platform still lists the PC's real audio output
(Qt Multimedia's Windows backend does not depend on the platform plugin), so a test that unmutes an output sets its volume to 0 before the video starts. NOT known: whether the sound is audible at 1x on the real
platform, whether it follows seeks without a pop, whether it drifts, what two monitors or a headset do. Tests: class `AudioOutputs` in `tests/test_qt_decoder.py` (6); mutants that never mute, that never delete
the output on close and that make an output by default each fail some of them.

## Decoder leftovers of the leftovers (round 5, 2026-11-24): sound that is not interleaved, a lying index, a huge index, 10 bit, the reason in the window

This round fixes what the independent check of round 4 found. Numbers below are counts or things seen, one run each unless it says otherwise, on one PC that other jobs shared; no timing is claimed.
The owner measured his own recordings with numbers only (not repeated here): the index (moov) comes first, the sound (AAC mono 44.1 kHz) and the pictures alternate chunk by chunk through the
whole file, no B-frames reported, a key frame about every 12 pictures. That is the layout the cut-short handling was written for and tested on.

SOUND THAT IS NOT INTERLEAVED. `mp4_info.read_info` also works out where the chunks of the pictures and of the FIRST sound track lie in media time (stsc, stco or co64, stts and each track's
time scale). `info.sound_gap_s` is, at the worst place of the file, how many seconds one kind is written AHEAD of the other: the chunks of both are walked in file order, and after each chunk the time
that its kind has reached (the end of the chunk) is compared with the time the other kind had reached (where it starts, before its first chunk); a kind that has no chunk left in the file is not
compared, so a sound track that ends early or is longer than the pictures is no gap. `INTERLEAVE_MAX_S` = 10.0: MORE than that is "apart" (`mp4_info.sound_is_apart`; exactly 10 s is not). A
file whose chunk times are not known (no sound track, no chunk or time table, a skipped track) is never called apart: nothing is refused that cannot be read. Seen: hand-built chunks of 1 s that
alternate give 1.0 s; a clip written in time order (`qt_clips.make_interleaved_clip`, 3000 pictures, mono AAC 44.1 kHz) 0.046 s; the same bytes laid out in two blocks (`qt_clips.block_layout`: only
the order of the bytes in the mdat box changes, the chunk offsets follow them; every packet was compared with PyAV) 100.0 s (pictures first) and 100.2 s (sound first); `qt_bench.make_audio_clip` (it writes all the pictures
first and the sound after, and FFmpeg's interleaver repairs only about 10 s of that) 9.6 s at 600 pictures and 89.6 s at 3000: its clips are interleaved only while they are short, which is why the
round-5 tests use the new maker. A file that is cut short (`Lost.is_cut`) AND has its sound apart makes the player `failed` at open, before Qt is started, with one sentence
(`mp4_info.CUT_AND_APART`: "This video file is cut short and stores its sound apart from its pictures, so it cannot be played reliably."): every request is answered at once (`unavailable`, then `settled`; no seek, no
timeout; `unavailable_reason` gives the sentence), the sentence goes out once through `errorOccurred` and no text of Qt's reaches the user. A WHOLE file with that layout is not touched: a probe
of the 1200-picture clip in both block orders answered 17 of 17 requests with the right picture and Qt said nothing (`errorOccurred` stayed empty). What the committed player did with the cut block
files (the same clip, watchdog 0.8 s, one run each): pictures first, cut at 30 % (inside the pictures): refused as a whole, "Demuxing failed" before the first picture, 17 of 17 requests
`unavailable`, among them 6 for pictures that exist; pictures first, cut at 99 % (inside the sound, every picture whole): 14 of 17 shown, 3 `unavailable` after 20 seeks and 18 timeouts (3 to 6 s each
at the 0.8 s watchdog, 4 seeks of 8 s each at the default) and repeated "Demuxing failed" texts on `errorOccurred`; sound first, cut at 30 %: no picture left, refused. So the text that Qt may put on
`errorOccurred` for a non-interleaved layout is "Demuxing failed", alone or inside "The video cannot be opened by Qt Multimedia (Demuxing failed). ..."; for a cut file that never reaches the user
any more, for a whole file none was seen. The refusal is plainer than the committed behaviour but gives up the 14 pictures that the committed player still showed in the second case. Tests:
`SoundApartFromPictures` and `SoundApartInRealClips` in tests/test_mp4_info.py (hand-built indexes just under and over the limit, an early-ending sound track, a longer one, a second sound track,
a sound track in front of the video in the index, a chunk that holds the whole recording; real clips judged against PyAV's packets), `SoundThatLiesApartFromThePictures` in
tests/test_qt_player_failures.py (cuts inside each block in both orders, the whole files, the same cut of the interleaved clip). `CutShortWithInterleavedSound` is the player-level cut test with
sound that the independent check asked for (3000 pictures, mono AAC 44.1 kHz, alternating, cut at 30, 60 and 90 %, inside a sound sample, and through the end of the sound only: every picture that
exists is judged by its content, every lost one is answered at once); it also passes on the committed player (the interleaved case was right already), and it passes with the device end switched off
in memory (so it does not pin that part, the video-only classes of round 4 do).

A LYING SOUND INDEX. A cut takes away the END of the file and nothing else, so a sample that claims more bytes than the file has although a WHOLE sample (of any track) starts after it is the index
lying (a damaged size), not a cut: `lost_pictures` leaves it out (`Lost.ignored`, `samples_lost` does not count it) and it hides no picture; a lying picture sample is left out the same way. A bad size also
moves the places of the samples after it in the same chunk (they are worked out from the sizes), possibly beyond the end of the file: those count as missing but `Lost.is_cut` is False (a cut leaves
a sample that straddles the end or begins right at it, or nothing whole at all), and the player does nothing for a video that is not cut. Limits that stay: a bad size on the very last sample of the
file cannot be told from a cut (only the end of the sound is then dropped, no picture), a bad size in the part that was cut away does not matter, and a cut that ends inside a track whose layout was
not read looks like no cut (the pictures behind it then fail the old way, after 4 seeks). Seen with the committed player on a WHOLE clip with one bad sound size of three times the file: 90 pictures, bad sample at 21 % of the file: 71 of 90 pictures lost
(12 of 16 requests unavailable); 3000 pictures, bad sample at 22 %: 2399 lost (12 of 16 requests unavailable), at 70 %: 896 lost (7 of 16). The new player showed 16 of 16 requested pictures
right at 22 % of the 3000 clip, with no error, for a lie of three times the file, of one byte beyond the end, and of twice the sample's size (inside the file). What the player cannot change is
Qt's own demuxer: a lying sound sample that Qt meets BEFORE its first picture makes Qt refuse the video itself ("Demuxing failed", the player is `failed`, every request `unavailable`): seen with the 90-picture
clip (lie at 21 %, both the three-times and the one-byte-beyond-the-end lie: 16 of 16 requests unavailable) and, in a test run, with a lie in the first 2 seconds of the 3000-picture clip. That is Qt's verdict
and stays fatal (the owner has not decided whether an error before the first picture should be). Tests: `LyingIndex` and `LyingIndexInARealClip` (mp4_info), `DamagedSoundIndex` (the player: the bad
sample at 20, 50 and 70 % of the sound, whole, in front of a real cut and behind it). `Lost.whole` counts the samples that are completely there.

A HUGE OR CRAFTED INDEX. Every count is checked against the box that holds the entries (as before) and now also against named limits BEFORE anything is allocated: `MAX_SAMPLES` = 1,000,000 for
the pictures and for the first sound track (and for the entries of every table of the pictures: stts, ctts, stss, stsc, stco), `MAX_OTHER_SAMPLES` = 200,000 for every other track. A video above
the limit raises `Mp4Error` (the player then runs without index facts: software decoding and the warning "The video's index could not be read (...)", no cut handling); any other track above it is
skipped and `info.skipped` says so (the cut warning then adds that sentence: a cut that ends inside such a track is not placed exactly). A table of samples of one constant size must fit what
the file has OR what its mdat box says it has (`extent`), so that a cut file, whose index describes the whole file, keeps its layout; an mdat box with size 0 ("to the end") says nothing, and a cut
file with such a box and a constant-size table is refused ("add up to more bytes than the file has"). The tables are read without a list of Python numbers in between (`array`). Seen with the
committed reader on a hand-built index with a constant-size stsz: 20 million samples: 160 MB allocated and a `picture_count` of 20,000,000 accepted; 300 million: 2.4 GB; 4.29 billion: about 34 GB
asked for and 50 s before it returned (no MemoryError on this PC; that run was an accident, never repeat it without a memory cap); sound with 2.88 million constant-size samples (PCM): 0.58 s and
47 MB. Now the 20 million case is refused before the array is made (the test measures what Python allocated with tracemalloc and allows 2 MB), a crafted sound track is skipped likewise, a first sound track above 1,000,000
samples (PCM at 48 kHz after 21 s) is skipped, and a made-up index of an 11-minute recording (20,000 pictures, 28,400 AAC samples) is read in 0.06 s (traced run). 900,000 pictures took 0.24 s
(0.97 s with tracemalloc on). `read_info` raises `Mp4Error` and nothing else for what is in the file (MemoryError, OverflowError, struct.error, IndexError, ZeroDivisionError and TypeError are
turned into one), a track whose header cannot be read no longer hides the video behind it, and `qt_player.read_video_info` catches everything else too, so the constructor never raises. A fuzz
test (1500 mutated indexes, fixed seed) and a one-off run of 90,000 (three seeds, scratch script, not in the repository) gave only `Mp4Error` or an index; the slowest read was 7 ms and the peak 1 MB.

10 BIT. `mp4_info.read_info` has the bit depth from the SPS (H.264) and, since round 5, from the hvcC record (H.265, bytes 17 and 18); more than 8 gives an error in `decoding_advice` and the player
is `failed` at open with one sentence (`mp4_info.BIT_DEPTH_REFUSED`: "This video has 10 bits per colour, and this player cannot show video with more than 8 bits per colour."), so Qt is never
started and each request is answered at once. The cause, seen with the committed player on real clips (libx264 High 10 and libx265 Main 10, 40 pictures): Qt's first picture has the pixel
format YUV420P10, `toImage()` gives a null image (12 of the 16 delivered pictures `convert_failed`), the request ends `unavailable` after 4 seeks (0.35 s and 0.2 s at a watchdog of 0.8 s; about
32 s at the default) and the player is not `failed`. The 8 bit clips of the same encoders are untouched (`TenBitVideo`, `TenBit`, `TenBitClips`). Not covered: another codec with more than 8 bits,
a video whose parameter set cannot be read.

THE REASON REACHES THE WINDOW. `Controller._on_unavailable` asks the player for `unavailable_reason(index)` when the signal carries none (the Qt Multimedia player's `unavailable` carries the number
only) and passes it on made into a sentence (a capital letter and a full stop): the video view then says "Picture N cannot be shown. The video file ends here: it was cut short." instead of its generic
text; a reason that comes with the signal is not replaced, a player without the method gives the empty reason (the generic text). The status bar of the window shows the same reason (read in
window.py, not run). Tests: `TheReasonReachesTheWindow` (a real cut clip and a real failed player through the Controller and a VideoView) and the controller test in tests/test_qt_long.py.

A LAYOUT PROBE. `python -m gazewake_qt.mp4_info FILE.mp4` (or a zip that holds a stored mp4) prints numbers and yes / no answers only (the index first, pictures, chunks, sound samples, the gap, apart,
bit depth, tracks), with the standard library only. It was not run on the owner's recordings.

NOT DONE, ON PURPOSE. A fragmented MP4 that is cut stays unhandled. `close()` still waits for a read that is blocked inside Qt's thread (3.5 s were measured by the independent check; the idle
timeout fails the open but cannot abort a blocked read). The audio decisions (sound on by default, a volume control, muting at the fast runs, pitch at 0.25x and 2x) stay with the owner.

Mutants of round 5 (in memory, `tests/test_qt_player_failures.py`): sound apart never refused: 1 of the 4 tests of `SoundThatLiesApartFromThePictures` fails (the cut one; the whole-file ones pass);
the rule for a lying sample switched off: 3 of the 4 tests of `DamagedSoundIndex` fail; the controller passing no reason: 2 of the 4 tests of `TheReasonReachesTheWindow` fail; the bit depth not refused:
the refusal test of `TenBitVideo` fails (1 of 2). Against a copy of the committed package (HEAD cc73f59, with the new test files and `qt_clips.py` laid over it): 24 tests of the new player classes
ran, 6 failed and 6 errored (the controls pass: whole files, the interleaved cut, 8 bit, the controller doubles), and `tests/test_mp4_info.py` of that time (129 tests) had 10 failures and 27 errors
(most of them for names that did not exist yet).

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
  `isReleased`, `stats`, and the method `unavailable_reason(index)` (why that picture can never be shown, in plain words, or None). `player_warning(player)` returns "" for this player (its `warning` is a signal, the texts are in `warnings`); it is for a player whose `warning` is plain text.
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

## Study folders

The study window shows a whole study (several days, several participants): a check of the data, time corrections, adding new downloads, the time zones of the study, a comparison of values and one combined table. What it
remembers is listed under "What the study windows remember" below.

### Starting with a study folder

From the repository folder (the one that holds `gazewake` and `gazewake_qt`):

    <venv>\Scripts\python.exe -B -m gazewake_qt --study FOLDER

- `--study` is the way into the study window (without it the program asks for one export). It cannot be combined with `--zip`, `--gpx`, `--db` or `--selftest`; `--theme`, `--player`,
  `--settings` and `--annotations-dir` apply. `--tz` does not change the study's clock times, which are those of its settings (below); an unknown zone name given to `--tz` still ends the
  program (exit code 2). For `<venv>` see "Make the environment".
- The folder is read in the background ("Cancel" or Escape stops that). "Open study folder..." (Ctrl+O) picks another one, or the same one to read it again.
- For a new study give an empty folder (no files and no day folder; a `_gazewake` folder may be there) and fill it with "Add data...". "Time zones..." can be used on such a folder first (it is on while "Add data..." is), so a study in another zone is read with its zone from the first file.
- A folder given by a network path (`\\server\share`, or a link to one) is refused; a drive letter that you connected to a network share yourself is accepted.
- The study screens' own work changes or replaces no existing data file of the study. In the study folder they write only into `_gazewake` (saved time changes, the time zones, prepared data, added weather tables) and
  the files (with their folders) that "Add data" copies. An exported table and the viewer's CSV file of the marks go where you choose, the study folder included as far as the place is not refused: a table
  is never saved over a file that the study is read from, but no place is refused for the marks CSV, so it can replace a data file that you pick for it in the save dialog. Marks and time shifts
  made in a viewer opened from here are saved in the annotations folder (`--annotations-dir`, else `annotations` in `GAZEWAKE_HOME`, else `%LOCALAPPDATA%\GazeWake\annotations`). What the program
  reads, writes and sends is set out in `docs/DATA_POLICY.md`.
- "Open participant" (double click or Enter; it needs exactly one eye-tracker export) first brings the prepared data of all participants up to date, then opens that participant in the viewer,
  one participant at a time. When the data cannot be prepared, a participant with saved time changes is not opened; any other one is opened with the GPS file and the older study database,
  as far as there are any.

### Folder layout and files

    study folder\                  the folder given to --study
        _gazewake\                 the program's own notes and optional extras
            settings.json          optional; written by you or by "Time zones..."
            weather\*.csv          weather-station tables
            corrections.json       saved time changes ("Fix time")
            study.sqlite           prepared data of all participants
        Data\                      the data folder (the day folders may also lie directly in the study folder)
            310304\                one day: year, month, day (4 March 2031)
                P01\
                    eyetracker\    one export (.zip)
                    gps\           one track (.gpx)
                    empatica\      wristband tables (..._2031-03-04_pulse-rate.csv and so on)
                atmotube\          one air-sensor table (.csv) for the day

- Data folder: the study folder itself if it holds day folders, else a folder up to two levels below it that does. Of several, the only one whose name ends in "data" is taken; without exactly
  one such name the program asks you to choose the one you mean as the study folder.
- Day folder: six digits (year, month, day), years 2020 to 2035. Participant folder: P or p and a number (`p5` is read as P05). Each number belongs to one folder in the whole study; a number
  used twice or on two days is a problem.
- Device folders in a participant folder are found by how their names begin: `gps`; `empatica` or `embrace`; `eyetracker`, `eye` or `neon` (capitals, spaces, `_` and `-` do not matter). With
  two folders for one device, neither is used.
- Eye tracker: one `.zip` per participant, in its device folder, one folder deeper, or directly in the participant folder; the export as downloaded, one recording, no password. It needs
  `info.json` (start time; a length, else `world_timestamps.csv`) and, for the eye columns, `gaze.csv` (`timestamp [ns]`, `worn`). Optional: `3d_eye_states.csv` (pupil sizes),
  `fixations.csv`, `blinks.csv`, `saccades.csv`, `events.csv`. The viewer also needs `world_timestamps.csv` and the video.
- Phone GPS: one `.gpx` per participant, in the same places: GPX 1.1, a time on every track point, at most 50 MB. A time without a time zone is read as UTC; latitude 0 with longitude 0
  counts as no position; `speed`, `course`, `hAcc` and `vAcc` are read from a point's `extensions` when they are in the GPX namespace. The walk runs from the first position to the last and
  needs at least 10 positions over at least 1 minute.
- Wristband: files whose names end in `_YYYY-MM-DD_<data name>.csv`, the data name made of letters and hyphens only (`pulse-rate`, not `pulse_rate`), at any depth in its device folder or
  directly in the participant folder, one file for each data name. Columns `timestamp_unix` (milliseconds; read as the END of its minute, see `wrist_label_offset_s`) and
  `participant_full_id` (one wristband id per participant). Values are read from columns such as `pulse_rate_bpm`, `temperature_celsius`, `step_counts` and
  `wearing_detection_percentage` (100 = worn); the full list is `_WRIST_COLUMNS` in `study_readers.py`.
- Air sensor: one `.csv` per day, in a folder of the day whose name begins with `atmo` (or one folder deeper), or directly in the day folder with a first heading that begins with `Date`.
  Needed: a date heading that states the offset, like `Date (UTC+02:00)`, and `AQS`, `PM2.5`, `Temperature`, `CO2`, `Charging`, `Status Flags`. A heading that the reader does not know
  (`_AIR_COLUMNS` in `study_readers.py` lists the others) makes it refuse the file. Times like `2031-03-04 14:05` (seconds optional) on the clock of the zone `air_tz`, oldest first, each
  moment only once. The offset in the heading must be the one that `air_tz` has at the first or the last row; the file is also refused for a clock time that the zone skips in spring, and for the
  hour that happens twice in autumn when its two runs cannot be told apart. Everyone of the day gets the values of this one file, whether or not the sensor went with them.
- Weather: `.csv` files directly in `_gazewake\weather`, with `time` (`2031-03-04T14:10+00:00`; the `Z` or `+hh:mm` is needed), `station` (a number) and `tl` (air temperature);
  optional `tl_flag`, `rf`, `cglo`, `so`, `ffam`, `ff`, `p`; each time stands for ten minutes. Files `klima_*.csv` in `database\work\reference` of an older database program are read too
  (looked for in the study folder, the data folder and up to three folders above the latter).
- Wristband, air-sensor and weather tables: comma separated, UTF-8, at most 100 MB each (a file saved again with semicolons is refused).
- Never taken as data (apart from the `_gazewake` folder itself): files and folders whose names begin with `_`, `.` or `~$`, `Thumbs.db`, `desktop.ini`, `.DS_Store`, and links
  (symbolic links, junctions).
- Not looked at, without a message: other folders in a participant folder; other files directly in a day folder or in the data folder; and, when the data folder lies below the study folder,
  whatever lies outside it (also a second set of day folders), except `_gazewake` and the older program's files named here. A folder directly in the data folder or in a day folder that
  holds `.zip`, `.gpx` or `.csv` files but is neither a day, participant nor air-sensor folder where one is expected is reported as not used.
- `_gazewake\settings.json` (optional, one JSON object): `local_tz` (clock of the day folders and the screens, default "Europe/Vienna"), `air_tz` (clock of the air sensor, the same default),
  `pad_min` (minutes shown and exported before and after the walk, 5), `wrist_label_offset_s` (-60), `air_warmup_min` (90), `weather_stations` (list of station numbers, order of preference),
  `weather_primary` (the preferred station). Other names in it are ignored without a message, and kept when "Time zones..." writes the file. "Time zones..." writes both zones into it; its first save writes ALL settings in force, so the older program's file named below is not read any more for that study (it is left as it was; the dialog says so), and a file that cannot be used, or holds text that cannot be written down again, is never replaced. Without this file, an older database program's `database\config\settings.json` (other names:
  `_LEGACY_KEYS` in `study_scan.py`) is used if found in the study folder, the data folder or up to three folders above the latter. A settings file that cannot be used stops the reading.
  For a study recorded in another zone than the default, use "Time zones..." or set both `local_tz` and `air_tz` by hand.
- An older program's database (`database\build\urban_heat.sqlite`; looked for near the exports and in folders above them, also above the study folder) is only read: for the descriptions
  of columns, and for the viewer when the data cannot be prepared.

### The data check

- One row for each participant folder, with a mark for Eye, GPS, Wrist, Air and Weather: `OK` fine, `?` please check, `!` problem, `-` not found. The mark before the participant number is
  the worst one of the row and of its findings ("not found" counts as "please check" there). "adjusted" under the day: saved time changes are in force.
- A source is a "problem" when a file cannot be read, when it is not clear which file counts, or when a finding about it says so.
- For the selected participant: a timeline with the walk shaded ("Show walk", "Show whole day"; wheel zooms, dragging moves; with the timeline focused also W, Home, + and -, Left and Right)
  and the findings in words, `[!]` problem, `[?]` please check, `[i]` note (a note changes no mark), then the findings about the whole study.
- Looked for, among other things: missing files (a missing GPS file is a problem); a track that is too short; gaps in it over 2 minutes (note) or 10 minutes (problem); GPS times without a zone;
  an eye recording that shares less than 1 minute (problem) or less than half of the shorter one (check) with the walk; wristband heart rate or air-sensor values for less than half of the
  walk minutes; places in the air-sensor file that fit the walk only after whole hours, or lie far from it; one recording id or wristband id with two participants; time changes that fit no one.
- A suggested shift (whole hours, drawn striped, "if shifted") is only a suggestion. Nothing is moved until you save a change in "Fix time".

### Fix time

- "Fix time..." (for the selected participant): choose Phone GPS, Wristband or Air sensor file (offered when it has data or a change in force), "later" or "earlier", hours, minutes and
  seconds (up to 23:59:59), and give a reason (needed, one line, at most 500 characters). "Use the suggested shift" only fills in the boxes.
- Preview: shortly after the boxes stop changing, the study is read again as if the change were saved. You see the timeline now, the timeline with the change and what the data check then
  says. "Save change" works only when the preview of exactly these values is there and a reason is written. Enter in a box saves nothing (it presses a button only while that button has
  the focus).
- Saved in `_gazewake\corrections.json` in the study folder. A change belongs to a participant number and a day; one of the air sensor belongs to the day and moves the values of everyone on
  it. Several changes of one device add up.
- "Take back" (at a change in force) asks first; the record stays in the file, with the time it was taken back.
- What changes: the data check, the timelines and the prepared data (viewer, "Compare values", exported table) use the moved times. After the dialog is closed the folder is read again, and a
  participant that is open in the viewer has to be opened again.
- Never changed: the data files, the eye tracker's times (video and gaze are the reference), an older database, and time shifts that the viewer saved itself (see "Known limits").
- A `corrections.json` that cannot be read in full stops the study from being read; the file is left as it is, to be repaired or moved away.

### Add data

- "Add data..." ("Choose files..." or "Choose folder..."), or drop files and folders on the study window or on the "Add data" window; a drop is only ever a copy and never chooses the study.
- Recognised by content, not by folder names, in files ending `.zip`, `.gpx` or `.csv`: the eye-tracker export, a GPS track with at least one position, wristband tables named as above (also
  inside a zip without `gaze.csv`; one row for each wristband id and date), an air-sensor table, a weather table. Everything else is "Not recognised". An unpacked eye export is passed over:
  add the zip. Web addresses, network paths and links are refused. One look takes at most 20,000 files and folders and unpacks at most 1 GB of tables from zips.
- The list shows what each item is, when it was recorded, participant, day and status; the selected row says where it would go and why. Statuses: "Ready"; "Needs a participant" (choose one
  or untick the row); "Already there" (the same size and SHA-256 in the study or in an earlier row, so it is not copied again; but once you choose participant or day yourself, only that
  place is compared, and data held elsewhere in the study can be added a second time); "Blocked" (for example: the place holds other content, two rows want one place, the number is used on
  another day, a second wristband id, a file name that cannot be used, a download that changed since it was looked at); "Cannot be added" (not recognised or not readable); "Left out"
  (unticked); "Added".
- The day comes from the times in the file, on the study's clock (a file over two days: the day it starts; weather tables have none). A participant is suggested only when one answer fits:
  the one who holds the same recording id or wristband id (or whose number ends the wristband id), else the one of that day who lacks such a file and whose other data share at least a
  minute with its times (all of the shorter stretch if that is less). Files of the same time that fit nobody can share a new number. Check the suggestions; participant and day can be changed.
- Places: `<data folder>\<yymmdd>\<Pxx>\` + `eyetracker`, `gps` or `empatica`; `<data folder>\<yymmdd>\atmotube`; `_gazewake\weather`. An existing folder for the same thing is used instead.
  File names are kept.
- Nothing is copied into the study until you press "Add N files" (not possible while a ticked row needs a participant). Each file is copied to a temporary file beside its place, read back
  and compared, and then given its name, never over an existing file. To replace a file, first move the old one out of the study yourself. An item is added completely or not at all (what
  cannot be taken back is reported); "Cancel" removes the unfinished item, finished ones stay. The drive needs room for the files and 100 MB more. Your downloads are only read.
- A saved time change of that device and day also moves a new file (the row says so). After files were added, closing the window reads the study again.

### Compare values

- "Compare values..." prepares the data of all participants and opens a window. It holds the participants that are in the combined table (see "Export table").
- Descriptive only: no significance tests and no p-values. The numbers say how values moved together in these walks, not that one caused another.
- How: for each participant alone, the first value of a minute is paired with the second value of the same minute (or of a later or earlier one), both are ranked (equal values share the
  average rank) and the ranks are correlated (Spearman rank correlation, -1 to +1). A participant needs at least 10 such minutes and two values that both change. Shown: the median of the
  participants' numbers, how many people it rests on and how many point the same way. Minutes of different people are never pooled into one number. Missing values are not filled in.
- Offered: the number columns that have values, except `walk_min`, the two running totals `gps_cum_dist_m` and `emp_min_worn` (they mostly follow the time), latitude and longitude, the
  air sensor's place, battery, status, motion and warm-up columns, the weather quality code and some counts of data (`LEFT_OUT` and the `atmo_f_` columns, see `study_stats.py`). The
  exported table and `study.sqlite` keep every column.
- "Overview": a coloured square of 2 to 20 chosen values (a dash: no number; click a cell to look closer). "Two values": a picture for each participant, or all together. "Over time": one
  participant, both values as lines with the walk shaded (the delay does not move them). "Table": the minutes behind the pair, with "Copy" and "Save as CSV...".
- Filters: participants (all); "Walk minutes only" (on; on "Over time" the other minutes stay, drawn grey); "Leave out air-sensor warm-up" (off; drops air-sensor values of the first
  `air_warmup_min` minutes of each unbroken stretch of valid readings); second value from 30 minutes earlier to 30 later (0). A new window starts with these defaults.
- Participants of one day get the same air-sensor values for the same minute, and the weather values come from one station for everybody. When two chosen participants share a day, the window
  says that their agreement on air and weather values says less than it seems.
- Into the video: click a dot, a minute of "Over time" or a table row, then "Show this moment in the video". The participant is opened (or the viewer that already shows the same data is used)
  and the video stops at the start of that minute (with a delay: the minute of the first value; from "Over time": the clicked one). A minute outside the recording shows its first or last picture
  and says so.
- A banner "Out of date" appears when the program notices a changed time correction, added files or other data: press "Compare values..." again.
- "Save as CSV..." writes the columns participant, time_local, the two values and, with a delay, time_local_second, and a notes file with the choices; the two kinds, the rules about places
  and about files that are there already are those of "Export table". The apostrophe rule of "Export table" holds for these files and for "Copy".

### Export table

- "Export table..." asks for the kind, then for the file name (proposed: "<study folder name> per minute.csv"). Kinds: "For Excel on this computer" (semicolons, decimal comma, UTF-8 with byte
  order mark, CR LF) and "For R, Python and others" (commas, decimal point, UTF-8, LF). Preselected: the last choice, else by the computer's decimal sign.
- Rows: one for each participant and minute, from `pad_min` minutes before the first minute of the walk to as many after its last (column `phase`: pre, walk, post). In the table: participants
  with a usable GPS walk of at most 2 days; of a number used twice only the first folder.
- Columns: always the same 90: `participant`, `date`, `time_local`, `time_utc`, `phase`, `walk_min`, then values named `gps_` (phone), `emp_` (wristband), `atmo_` (air sensor), `ref_`
  (weather station) and `neon_` (eye tracker). Units and descriptions: `COLUMNS` in `study_table.py`, and the table `data_dictionary` in `_gazewake\study.sqlite` (an older database's own
  descriptions replace them there).
- A missing value is an empty cell and is not filled in (some columns say what is missing: `gps_n_fix` is 0, `emp_hr_flag` names a missing wristband row). Eye values exist only for minutes
  with gaze. One weather station fills all rows (`weather_primary`, else the first of `weather_stations` that has values, else the lowest number); temperature, humidity and pressure are those
  stamped at the start of the ten minutes, radiation, sunshine and wind those stamped at their end, so each of the ten minutes shows the same station values.
- `<name>_notes.txt` beside the table: study folder name, export time, time zone, station, number of rows, participants, who or what is missing and why, and the time changes applied.
- Text cells: a text that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets an apostrophe in front, so that a spreadsheet does not run it. Numbers, negative ones too, are
  written as they are.
- Files that are there already: none is replaced without a yes. The app asks itself (the save dialog is told not to): one question names every one of the two files that is there, the
  table and `<name>_notes.txt`, after `.csv` was added to a name that does not end in it, and before the data are prepared. "Do not replace" is what Enter and Escape do, and then nothing
  is written. A file that appears later (while the question is on the screen or while the data are prepared and saved) is not replaced either: the export then fails and says so.
- Refused places: the data folder, the study's database and weather folders, and any file that the study is read from (with day folders directly in the study folder: save outside it). When
  the table or the notes cannot be saved, neither is changed: a table already put in place is put back. If that fails too, or the program is killed while saving, only one of the two may be
  new. "Cancel" works until the saving starts.

### Personal data

- `_gazewake\study.sqlite` holds, for each participant of the table, the number, the GPS positions (one a second), the wristband and recording ids and the per-minute table. An exported
  table holds for each minute the position, wristband values such as heart rate, eye values such as pupil size and the air and weather values; it has no column for those ids, but its
  notes can name data files, and a file name can hold an id.
- The reasons typed in "Fix time" are kept in `corrections.json`; those of applied changes also go into the database and the notes files. The program encrypts none of these files and
  does not make them anonymous.
- To look into a zip of wristband tables, "Add data" unpacks them into the PC's folder for temporary files and removes them after the look (a file that another program holds just then
  can stay).
- The study screens use no network of their own. A viewer opened from them has the map panel's "Street map" switch. While it is on, the viewer asks openstreetmap.org for the pictures of
  the area on the map, so that server learns where a walk was and the PC's IP address. The switch is remembered: left on, later viewers ask from the start (see "Street map" under "Status").

### Known limits

- Time shifts that the viewer saved itself for a recording (the map panel's route shift, the browser viewer's "Alignment" tab) are still added in the viewer on top of the study's times, also
  of corrected ones. The program says so on opening and does not remove them by itself (set the route shift to 0 in the viewer; remove others in the browser viewer). The data check, "Compare
  values" and the exported table do not use them.
- The folder is not watched. New files and changed settings count after the folder is read again ("Open study folder..." and the same folder; it also happens after changes through "Fix time",
  "Time zones" or "Add data"). "Open participant", "Compare values", "Export table" and "Show this moment" notice another size or time of change of a file found at the last reading and prepare the data
  again, but do not search for new files.
- A participant without a usable GPS walk is not in the prepared data: not in "Compare values" or the table, and the viewer shows no wristband, air-sensor or weather values for them.
- The data check reads only `info.json` of an eye export (and the frame times if it gives no length). The tables are read when the data are prepared: a missing `gaze.csv`, one row without a
  readable time, or a text where a number belongs passes the check and leaves that participant's eye columns empty (the viewer only skips or blanks such a row or value). Such reasons are
  written in an export's notes file.
- An eye export without a recording id cannot be linked to its participant in the viewer (no wristband, air-sensor or weather values there); the table still holds its eye values.
- One wristband file for each data name in a participant folder, even when the dates differ: with two, no wristband table of that participant is used.
- A GPS track without a time zone is read as UTC. If the phone wrote local time, its times are off, and near midnight "Add data" can suggest the wrong day (choose it in the row).
- Closing the study window, "Add data" or "Fix time" while it works waits for the work to stop and does not respond meanwhile: at most about 30 s, about 180 s while "Add data" copies.
- A program that is killed while it works can leave `~$gazewake-add-*.part` files, empty folders (an empty participant folder shows in the list) or part of an item in the study (check it, add it
  again), unpacked wristband tables in the PC's folder for temporary files (`gazewake-add-*`), and `.tmp` files beside `study.sqlite`, `corrections.json` or an export. Delete leftovers
  yourself.
- Time zones other than UTC come from the Windows library `icu.dll`; the study window is untested on other systems.
- The tests of the study screens and of the maximised start use made-up data and run offscreen (no real screen). No test copies several gigabytes or drags from the file manager.

## What the viewer remembers

What the person changes in the viewer window is there at the next start, with nothing to save by hand (`viewer_memory.py`, `ui_memory.py`; the study windows: see the next
section). It is kept only in the settings file of the user (`--settings`), in names that begin with `ui/`; without a settings file nothing is stored.

- The arrangement used the last time: which panels are shown, where and how large they are, tabs and the front tab, floating panels, the second scene video, extra video windows, the tool
  bar, the window's place, size, maximised state and screen. It is written a moment after a change and when the window closes, never by a start alone. At a start the program takes it, else the
  layout saved with "Save layout" (the person's own favourite, never written by itself), else the window place of the last close, else the default of the screen. "Reset layout" is
  remembered as "the default". Whatever is restored is fitted to the screens that exist now; what a small screen only had to cut or replace by the compact layout is not written back.
  When everything is closed at once (Windows ends the sign-in), the floating panels and video windows that closed with the window are still part of what is remembered.
- Gaze ring and gaze trail, playing speed, the ticked signal tracks and event lanes (by id; a track never ticked or unticked keeps its default), the map's colouring, follow, accuracy circle and
  grid (the street map switch as before), the sizes in the Marks panel, the size of the labels dialog, and the folder where each file chooser was used last (a folder
  that is gone gives way to the usual one).
- Not remembered: the playhead, the zoom and place of the timeline and of the map, full screen, the selected mark, anything typed and not confirmed.

## What the study windows remember

The same holds for the study window, "Compare values" and the study dialogs (`ui_memory.py`; the same settings file, never anything in the study folder).

- Study window: size, place, screen and maximised state; the line between the list and the right side; the widths of the list's columns (all but "Day", which takes what is left);
  "Show walk" or "Show whole day" (it holds for every participant shown); the selected participant (number and day), for the folder it was chosen in only. The study folder is
  remembered as before; while no study has been read, the folder chooser starts at the folder chosen last.
- "Compare values": size, place and maximised state, the tab, the first and the second value, the ticked values of the overview and its folded groups, "Each participant" or "All
  together", the highlighted participant, the participant shown over time, the kind of table on the "Table" tab, its sorting and column widths, and the folder of "Save as CSV...".
  The first table that can be compared gets these; ticks of measurements it has none of are kept for a later one.
- "Export table...": the kind of table, the size of that question and the folder of the save dialog. "Fix time...": the size of the dialog. "Time zones...": the size of the dialog. "Add data...": the size of the dialog,
  the widths of its columns (all but "File") and where "Choose files..." and "Choose folder..." were used last.
- Not remembered, on purpose: the filters that decide which minutes the numbers come from (participants, walk minutes only, warm-up, delay) start at their defaults, so that nobody
  reads numbers of a part of the data without having chosen it; the zoom and place of a timeline; anything typed or chosen but not confirmed (the reason, device and shift in "Fix
  time", the ticks and choices in "Add data").

## Run

Window (a made-up export zip, or any export), from the repository folder; `-B` keeps `__pycache__` folders out of the repository:

    <venv>\Scripts\python.exe -B -m gazewake_qt --zip FILE.zip
    <venv>\Scripts\python.exe -B -m gazewake_qt                      (asks for the export in a file dialog; closing the dialog ends the program)
    <venv>\Scripts\python.exe -B -m gazewake_qt --study FOLDER       (the study window, see "Study folders")

Options: `--theme light|dark|system` (default: the saved choice, else system), `--player auto|pyav|qtmm` (auto: see "Two ways to decode the video"; the environment variable
GAZEWAKE_PLAYER replaces "auto"), `--settings FILE` (the .ini file for what the program remembers: see above; default: one in the user's config folder). The exit code is 0 after a normal run
and 2 when the file cannot be used (the window that says why stays open until it is closed) or no player can be made.

Headless self test of the window (offscreen; needs `--zip`; writes pictures and a report into the folder; exit code 0 when every check passed, 1 when one failed, 2 when the file cannot be
used, no player can be made or the file named with `--settings` is there already):

    <venv>\Scripts\python.exe -B -m gazewake_qt --zip FILE.zip --selftest --out-dir <folder>

Without `--settings` the self test uses its own settings file `selftest-settings.ini` in that folder, and removes an earlier one first. A file given with `--settings` must not be there yet
(nor a folder of that name), else the self test stops before it writes anything: it never deletes or changes a settings file that you name.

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

    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_decoder.py      the Qt Multimedia player against PyAV as the oracle (88 tests with the public samples, 86 and 2 skipped without)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_mp4_info.py        the index reader, where the pictures lie, what a cut file loses, sound that lies apart, a lying or huge index, 10 bit, the layout probe (132 tests; stdlib only, runs on the default Python too, 23 skip there)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_spike.py        data, both players, the window (144 tests)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_long.py         long recordings, loading, the timeline, the player factory (46 tests)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_ui_memory.py       what the viewer remembers, the shared helpers, damaged and read-only settings files, today's key layout, two participants through the study window (53 tests)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_ui_memory_study.py  what the study window, "Compare values" and the study dialogs remember, and what they do not (57 tests)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_ui_memory_review.py  maximised starts on smaller screens, closing every window at once, windows taken apart, places and folders (16 tests)

    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_readers.py     the reading rules for the eye-tracker export (info.json), GPX, wristband, air-sensor and weather files
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_scan.py        the folder layout, settings, corrections and previews in the scan, the findings of the data check, nothing written, cancelling
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_table.py       the eye tables second by second and the combined per-minute table
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_store.py       saved time changes, the study database, the CSV export, and the way from a wrong clock to the viewer
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_stats.py       the rank correlations behind "Compare values" and the names taken over from the viewer
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_add.py         adding data without the dialog: recognising, suggestions, blocked and already there, copying that changes nothing
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_adddialog.py   the "Add data" dialog
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_addwindow.py   "Add data..." in the study window: drops, what is locked or out of date, a new study, reading again
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_fix.py         the "Fix time" dialog
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_timezone_settings.py   zone names, the settings file, the safe write, a file that cannot be written down again, which file is read, what follows
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_timezone_dialog.py   the "Time zones" dialog: its keys, wheel, hint and size, and its place in the study window
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_network_zip.py   a recording zip on a network is refused before the disk is asked (load, find_database, the loader, the start, the file dialog, the self test)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_window.py      the study window, its timeline and the --study option
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_compare.py     the "Compare values" window and its pictures
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_moment.py      "Compare values..." from the study window and "Show this moment in the video"
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_handoff.py     what is said after "Open participant", and the time shifts that the viewer saved itself
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_study_saving.py      the question before a saved table replaces a file, a minus sign in "Compare values", remembered running totals
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_selftest.py       the self test and a settings file that was named with --settings

The study tests make up their data while they run; those of the screens use Qt offscreen only.

    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_player_failures.py    videos Qt cannot open or read to the end, cut-short videos, the open timeout: every request is answered, close() returns (85 tests, offscreen; 7 of them are skipped here and run in a child process)
    <venv>\Scripts\python.exe -I -B -X utf8 tests\test_qt_close_real.py         close() and the exit of the process on the REAL platform plugin, in child processes (14 tests; needs
                                                                                a desktop session, no window is shown; it skips when only the offscreen platform exists)

`test_qt_decoder.py` takes about 6 to 7 minutes with the public samples (412 s and 390 s on 2026-11-23 while another job used the PC, 371 s in the decoder leftovers round while other jobs ran; 199 s
without the samples; round 5: 491 s with and 255 s without the samples, alone but on a PC that three other jobs shared, so the 600 s allowance of `tools/run_tests.py` was not far away; the gate
runs in child processes); `tools/run_tests.py` allows 600 seconds per file, so on a slower or busy PC pass
`--timeout 1500`. The tests of test_qt_decoder.py and test_mp4_info.py do not sleep and do not check a wall-clock time: they wait on signals and conditions with a timeout that only bounds a
failure. test_qt_spike.py and test_qt_long.py still contain a few sleeps or fixed waits (about 4 places) that were not replaced. test_qt_player_failures.py does not sleep either: where a test
must see that something does NOT happen it waits until the check that could have made it happen has run again (`count_checks`) or delivers what is queued (`drain`); the stand-in slow disk of
`OpenTimeoutPolicyWithARealSlowDisk` makes Qt's thread wait for a permit that a timer of the GUI thread hands out every 100 ms.

Test devices and set-ups worth knowing:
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
  with patched indexes, through the player in child processes (Qt decides hardware or software once per process). The recipe `cloud_like_b` (the cloud export's stream with two B-frames) was added
  for the cut-short tests, and `qt_bench.make_audio_clip` takes a `sample_rate` (the study's recordings have 44,100 Hz; the spec `t_aac44` of test_qt_decoder.py).
- The cut-short tests of test_qt_player_failures.py run in two processes: this one (default decoding mode) and a child with `GAZEWAKE_QT_SOFTWARE=1` (software decoding, where the open-GOP clip is
  allowed); the child is started by `CutShortVideosBySoftware` with a hard limit of 300 s. Mutants are run in memory only (nothing on disk is changed): a small runner that sets one attribute of
  `QtMultimediaPlayer` and then runs the test file is enough (the logs of this round are in the builder's scratch folder, not in the repository).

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
