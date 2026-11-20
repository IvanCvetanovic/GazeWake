# Stimulus presentation: a briefing for the person who runs a study

**This file is for the repository only.** It is not in the release zip, and none of the guides that go into the zip point to it. It is written for a researcher who wants to show texts, colours, pictures and videos on a screen and to line what was shown up with an eye-tracker recording. Where it says what the program does, the final code is the truth (`docs/FEATURES_SPEC.md` section 16 and `docs/INTERFACES.md` section 15 have the details).

## Read this first

- **The feature is off unless the owner of the PC switches it on** (section 2). With it off there is no tab, no page, no route and no file or folder: GazeWake behaves as if the feature did not exist.
- **It was built and tested on made-up studies, made-up logs and a made-up recording only.** Nobody has run it on a real screen, with a real participant or on a real recording. Nothing in this file says how well it works on any real screen, and no number in it describes a real screen.
- **It logs what the page's screen callbacks did. It does not measure when light left the screen.** The wording used everywhere is *callbacks logged, gaps flagged*. A log can show that a stimulus was handed to the screen late. It cannot show that a stimulus was handed over on time, and it says nothing about what a person saw or where a person looked on the screen.
- **No third-party code is used.** The presenter is written for GazeWake; no experiment library is bundled or called.
- **A timing check and the start and end flash change the light of the screen.** Read section 3 before you use either with a person in front of the screen.

## 1. What the presenter does

A study is a short list of timed items: a text, a colour, a picture or a video, each shown for a number of milliseconds, until a key is pressed, or (for a video) until it ends. The presenter opens in a window of its own (best on the screen that the person looks at), goes full screen when you press *Start the run*, shows the items one after the other with a dark blank screen between them, and writes a log. When the run is over the log is stored by GazeWake on the same PC. Later, in the Stimulus tab of the viewer, the stimuli of a stored run can be put on the timeline of a recording as notes.

What stays where:
- **Your pictures and videos stay in the browser window.** You choose the files in the presenter with the normal file dialog; they are shown from the file itself and are never uploaded, copied, read by Python or sent anywhere. The study holds only their names, and a name with a folder or a drive letter in it is refused.
- **The log goes only to the GazeWake program on this PC** (`api/stimulus/...` through the page's own address, with the secret part that every run of GazeWake has). Nothing goes to the internet.
- The page keeps nothing in the browser's storage and sends no key presses: the log says only that an item was *advanced* or the run *stopped*, never which key it was.

## 2. Switching it on

Only the owner of the PC does this, and GazeWake never makes the file for you. Either:
- make a plain text file `features.txt` in GazeWake's own folder (Windows key + R, type `%LOCALAPPDATA%\GazeWake`, press Enter) that contains the word `stimulus` (a line that starts with `#` is a note). Notepad can save it as `features.txt.txt`: show the file name extensions in Explorer and look. Save it as UTF-8 or Unicode; a file in the old ANSI code page that has an accented letter anywhere, even in a note, cannot be read and counts as "off" without a message. Or
- set the environment variable `GAZEWAKE_FEATURES` to `stimulus` before starting GazeWake.

The switch is read once, when GazeWake starts: close GazeWake and start it again. The tab **Stimulus** then appears after *Survey* in the analysis panel (key **M**). With the switch off the program never imports the feature, so a request to its addresses gets the ordinary "not found", and the files of its page and style sheets are not served either.

**GazeWake itself serves the presenter, so the PC that shows the stimuli must run GazeWake. GazeWake needs at least one recording to start.** A start without a recording is **not built** (it needs a small change in `gazewake/cli.py` that the owner has not approved). On a PC that has no export yet, point GazeWake at a folder that holds any export, such as an earlier test walk, to get started. Until the owner decides, running a study before the first export exists is *owner-operated*: it works only with such a stand-in recording.

## 3. The start and end flash, and the timing check (photosensitivity)

**The flash.** A study has a switch *White flash at the start and at the end* (the field `flash`, **on by default**). It shows the whole window white for four screen refreshes (about 70 ms on a 60 Hz screen, about 33 ms on a 120 Hz screen), once after one second of blank screen at the start and once before the end. Its purpose is that the person who maps the run can find the flash in the scene video of the eye tracker (section 8). It has no warning box and no tick of its own: it is part of the study, so the person who runs the study decides. It is a sudden change from a near-black blank screen to white, and this guide makes no claim that it is safe for anybody or that it meets any standard.

> **Briefing sentence.** *A study can show one white flash of four screen refreshes (about 70 ms at 60 Hz) at its start and one at its end, so that the flash can be found in the scene video later. Tell the people taking part before they sit down, and do not use it with anyone who has told you that flashing light is a problem for them.*

This is the sentence the Stimulus tab and the presenter show next to the switch. Say it, in your own words if you like, to every person before the run, and switch the flash off (`"flash": false`) for anyone who has said that flashing light is a problem. A study without the flash can still be put on a recording, but only on the PC-clock basis (section 8), which rests on an assumption that was not measured.

**The timing check.** The presenter has a button *Timing check ...* (and the Stimulus tab a way to open the presenter for it, behind the same warning and a tick of its own). It watches the callbacks for 600 screen refreshes (about 10 seconds on a 60 Hz screen, about 4 seconds on a 144 Hz screen) while the whole window changes between two close greys about twice a second. Before anything changes colour, in the presenter itself, also when you opened it by hand:
1. a warning is shown: *Warning about flashing light. The timing check changes the colour of the whole presenter window about twice a second, for 600 screen refreshes (about 10 seconds on a 60 Hz screen, about 4 seconds on a 144 Hz screen), between two greys that are close together. That is much gentler than a black and white flash, but any change of light can matter to someone with photosensitive epilepsy. Do not run it while a person is looking at the screen unless they know and agree.*
2. you tick *I have read this and I want to run the timing check now*, and only then can you press *Run the timing check*;
3. while it runs, Escape, or hiding the window, stops it at once.

The two greys (`#707070` and `#858585`) differ by about 0.07 in relative luminance. The check is built that way because only the callbacks are measured: a harder flash would add nothing to what it can show. A test compares the step with the 0.10 that the "general flash" rule of WCAG 2.3.1 is built on, but that rule has more conditions, and nobody has had the pattern judged by an expert or by a person who is sensitive to flashing light. The lower step is meant to disturb less; it is a design choice, not a safety statement, and it may not help everybody.

What it prints: the number of callbacks, the typical refresh interval (median), the 95th percentile of the gaps, the largest gap and how many gaps were above one and a half refresh intervals, followed by *These numbers apply only to this PC, this window and this moment; they say nothing about when light left the screen.* It writes nothing to disk.

## 4. What the presenter measures, and what it does not

**A "callback" in plain words.** A browser calls a small piece of the page's code just before it draws each new picture on the screen: about 60 times a second on a 60 Hz screen. The browser hands that code a time stamp. The presenter changes what is shown inside such a call and writes down the time stamp of the call. It also reads the browser's clock once more, and the PC's clock, right after the change.

**What the log can show**
- when each stimulus's callbacks ran, in the browser's own clock (`..._perf_ms`), and at least one reading of the PC's clock (`..._wall_ns`) taken at the same moment, so that the run can later be put on a recording;
- how many callbacks a stimulus got, against the number planned;
- which callbacks came late (a gap of more than one and a half refresh intervals), and the other flags in section 6.

**What it does not show**
- when light left the screen. Between the page's change and the light there are steps that the page cannot see (the browser's drawing, the graphics card, and how fast the screen's own electronics change the picture). **Their delay is not measured.** It may differ between browsers, PCs and screens; the only way to know it for your setup is a light sensor on the screen and a logger (section 10).
- what a person saw or looked at. The log can say nothing about it. Gaze in a recording of the glasses is in scene-camera pixels and the camera moves with the head; this feature does not turn gaze into positions on the stimulus screen.
- anything about a real screen or a real participant. It is stated once more here, as it is the sentence most easily lost.

**How times are chosen.** The presenter first watches the gaps between about 60 callbacks (roughly a second) and takes the typical gap as the refresh interval of this window, now. A duration in milliseconds is rounded to whole refresh intervals (at least one): 500 ms at a refresh interval of 16.6667 ms is 30 frames, and at 120 Hz it is 60. A stimulus is taken away in the first callback whose time stamp is at least its start plus the planned number of intervals minus half an interval. The shortest time on screen the study accepts is 16 ms. A stimulus that waits for a key, or for a video to end, is taken away in the first callback after that. The log has the planned and the actual number of callbacks, and flags a difference.

**The seeded shuffle.** With the order *shuffle* or *blocks* the study's seed gives the order (the generator is *mulberry32*, the shuffle is Fisher-Yates from the end of the list; *blocks* keeps the groups together in the order in which each group first appears and shuffles inside each group with one stream). The same seed gives the same order in the presenter and in GazeWake's Python (a test compares both with a reference written separately). The order that was planned is in the log.

## 5. Making a study

Write the study in the presenter (a table of items, buttons *Add a text / colour / picture / video*), or as a small text in the Stimulus tab (*Write a study*; its button *Open the presenter with this study* hands it over), or as a file (*Open a study file*, *Save the study as a file*, *Paste a study instead*). The made-up example in `gazewake/stimulus.py` (the tab's own example is a shorter one) looks like this:

```json
{"version": 1, "title": "Example study (made-up)", "order": "blocks", "seed": 12345, "blank_ms": 500, "fixation_ms": 0, "flash": true,
 "items": [{"id": "S01", "kind": "text", "group": "warm-up", "text": "Get ready", "duration_ms": 1000},
           {"id": "S02", "kind": "colour", "group": "warm-up", "colour": "#808080", "duration_ms": 500, "interval_ms": 0},
           {"id": "S03", "kind": "image", "group": "main", "file": "picture_one.png", "until": "key"},
           {"id": "S04", "kind": "video", "group": "main", "file": "clip_one.mp4", "until": "end"}]}
```

| Field | What it may be |
|---|---|
| `version` | 1 |
| `title` | text, at most 80 characters |
| `order` | `fixed` (as written), `shuffle`, `blocks` |
| `seed` | a whole number from 0 to 4294967295 (1 when left out) |
| `blank_ms` | the dark blank screen between items, 0 to 60,000 (500 when left out) |
| `fixation_ms` | a cross before each item, 0 to 5,000 (0 for none) |
| `flash` | true or false (true when left out) |
| `items` | 1 to 1,000 items |
| item `id` | 1 to 40 letters, digits, dots, dashes, underscores; each used once |
| item `kind` | `text` (with `text`, 1 to 500 characters), `colour` (with `colour` written `#rrggbb`), `image` or `video` (with `file`, a file name without folder or drive letter, at most 120 characters) |
| item time | either `duration_ms` (a whole number from 16 to 600,000) or `until`: `key` (until Space or Enter) or `end` (a video plays to its end; the default for a video) |
| item `group` | text, at most 40 characters (used by `blocks`) |
| item `interval_ms` | the blank time after this item, 0 to 60,000 (the study's `blank_ms` when left out) |

The label of a run (a box in the presenter, at most 60 characters) is **only a label**. **Use a participant code there, never a name.**

The steps of a run are: a blank second, the start flash (when switched on), a blank second, then for every item a cross (when set), the item and its blank time, then a blank second, the end flash and half a second of blank. The presenter shows how long a study takes (about so many seconds, plus the items that wait) before you start.

## 6. A run, and what the log holds

**Start.** *Start the run* first checks that GazeWake answers (`GET api/stimulus/runs`); if it does not, you are asked whether to go on anyway, and the log then stays in the window until you save a copy. The size of the log is worked out from the study before the first item: **above about 700 KB you are asked, above 1 MB the run is not started**. Then the window goes full screen and watches about 60 callbacks (a second) before the first step. Keys: **Space** or **Enter** goes on when an item waits for a key (and goes on after a pause); **Escape** stops the run (in full screen the first press may only leave full screen). A run stopped early is stored and marked as stopped.

**A hidden window.** When the window is hidden or covered the run **pauses** (a screen that is not shown cannot be timed). The item that was on gets the time it still had when you press Space, and the log has the item flagged *the page was hidden* and a record of how long the pause was.

**Saving.** The log goes to GazeWake in numbered parts of about 200 KB at most. While a run is going a part is cut only in a blank interval of at least 150 ms, and only when about 4 KB are waiting or 30 seconds have passed; a part is also cut when the window is hidden or is being closed (the presenter then tries to send what is waiting). A part is written once and sent again byte for byte if a send fails. At the end the presenter says whether the log is saved. **If it is not, press *Save a copy of the log*** (a file `presenter_log_<date>_<time>.json` goes to the browser's download folder) or *Try saving in GazeWake again*. If you close the window while something is unsaved, the browser asks "Leave site?"; GazeWake makes no claim that anything is delivered after a window is closed. After a saved run the presenter offers *Download log.csv* and *Download signal.csv* (section 7).

**The log** (the file `stimulus\run_<16 hex>.json` in GazeWake's own folder, section 11) has a header and a list of records.

The **header** says what the study and the window were: the study, the planned order, the label, and a block of **display facts** from the browser: the refresh interval it estimated (and from how many gaps), the size of the window, the size of the screen, the device pixel ratio, whether the window was full screen, the browser and the operating system (browser and system as the browser names them, nothing more). These are not measurements of the screen; they say which window the numbers belong to.

**Names of fields.** A time read from the browser's clock ends in `_perf_ms` (milliseconds since the page started, rounded to a microsecond). An instant of the PC's clock ends in `_wall_ns`: nanoseconds since 1970 written as **text** (the number is too large for JSON to hold exactly), and as the PC's clock is read in whole milliseconds, the last six digits are always zero. A length of time ends in `_ms`, a count of callbacks in `_frames`. **`t_ms`, `t0_ms` and `t1_ms` exist only after a run has been put on a recording**: they are milliseconds since the start of that recording.

**Records.**

| Type | What it is |
|---|---|
| `clock` | a reading of the browser's clock and the PC's clock together (at the start, at the end, every minute, and when the two moved apart) |
| `refresh` | the refresh interval that was estimated (at the start, and when it changed) |
| `on` | a stimulus (or a flash) went on screen: the callback's time stamp, a second browser-clock reading and a PC-clock reading right after the change, the number of callbacks planned |
| `off` | it was taken away, written one callback later: the callback's time stamp, the number of callbacks it got, its length, how it ended (`timeout`, `advance`, `ended`, `stopped`), its flags, and for a video a summary of the video's own frame callbacks |
| `blank`, `gap`, `video_gap`, `pause` | exceptions only: a blank screen that was flagged, a gap between callbacks, missed video frames, a pause (each kind is capped; the summary counts the gaps, blank screens and video events that were not written) |
| `part`, `end` | bookkeeping of the parts, and the end of the run (`complete` or `stopped`) |

An `off` belongs to its `on` by its `step` number, not by its place in the list.

**Flags** (what the page watched for; each says what the callbacks did, nothing more):

| Flag | In plain words | Raised when |
|---|---|---|
| `frame_gap_gt_1p5x` | a gap between callbacks of more than one and a half refreshes | two callbacks while the stimulus was on were further apart than 1.5 refresh intervals |
| `page_hidden` | the page was hidden | the window was hidden or covered during the stimulus |
| `clock_step` | the PC clock stepped against the browser clock | between two readings the PC's clock moved against the browser's by more than 5 ms |
| `video_frames_missed` | video frames were missed | the video's own frame callback reports that more than one frame passed between two calls |
| `decode_late` | a late or failed decode of a picture or video | a picture or video was not ready in time or could not be shown |
| `refresh_changed` | the refresh interval changed | the typical gap of the last 30 callbacks moved more than 10 % from the estimate (a window moved to another screen, say) |
| `short_one_frame` | shorter than one refresh | the planned time was less than one refresh interval, so one was used |
| `frame_count_differs` | the number of callbacks differs from the number planned | the stimulus got more or fewer callbacks than planned |

A flag says that something looked different from the plan. It does not say what the person saw. Several flags together on one stimulus are worth a look at the log; they are not a verdict.

## 7. The two tables, and a saved copy

- **`log.csv`** (`GET api/stimulus/runs/<run>/log.csv`, saved by the browser as `gazewake_stimulus_<8 hex>_log.csv`): one row for each step that was logged (the stimuli and the two flashes), 23 columns, UTF-8 with a byte-order mark and CRLF. Text columns are guarded against a spreadsheet formula (an apostrophe before `=`, `+`, `-`, `@`); number columns are plain numbers.
- **`signal.csv`** (`.../signal.csv`, `gazewake_stimulus_<8 hex>_signal.csv`): the columns `time_utc` and `stimulus_code_pc_clock`: 0 between stimuli and the 1-based place of the stimulus in the study while it is shown. It is on the **PC's clock only** (the column name says so). Each change is two rows, a microsecond apart, so that the signals importer of the Alignment tab, which draws a line and keeps one row for each time, shows a step. It can be given to GazeWake like any other extra-signals file (a `signals` folder next to the recording's zip, or `--signals`; see *More signals from a CSV file* in the user guide), and a test reads it with that importer.
- **A saved copy** (`presenter_log_<date>_<time>.json`, from *Save a copy of the log*): `{"header", "events"}`, the same log as a file. *Open a saved run file* in the Stimulus tab sends it to GazeWake on this PC, which checks it and lists it. The same log opened twice gives the run that exists, not a second one.

## 8. Putting a run on a recording (the Stimulus tab)

The tab lists the stored runs (newest first, at most 200 shown, at most 1,000 kept), shows the facts of the one you pick (how it ended, how many stimuli were shown, the display facts, the flags in plain words) and has a section **On the timeline**. **Nothing is written to the timeline until you press *Add to timeline*.** Before that the tab shows a preview: how many stimuli would be added, how many fall outside the recording, the time basis, and the two lists of uncertainty. A stimulus is kept only when its start and its end both fall inside the recording, so a run can be put only on a recording that was running while the study was shown.

**There are two ways to say how the run's clock relates to the recording's.**

1. **The PC clock** (basis `wall_clock`). GazeWake takes the PC's clock at the time of the run and **assumes it equals the eye-tracker's clock. That was not measured, and the two clocks may differ by a second or more.** The recording's time of a stimulus is the browser time of its callback, plus the offset between the browser's clock and the PC's clock that the log's own readings give (the median of them, whole nanoseconds), minus the recording's start. The PC's clock is read in whole milliseconds, so nothing here is finer than that. The preview's uncertainty is a list with **no known part and no number at all**, and an unmeasured part says so: *the difference between the PC clock and the eye-tracker clock (any size; not measured)* and *the delay between the page changing the screen and light leaving it (not measured)*. **Writing on this basis needs your explicit tick** next to: *I understand that GazeWake assumes the PC clock equals the eye-tracker clock. This was not measured, and the two clocks may differ (the difference can be large).* "The PC clock" is the clock of the PC that ran the presenter, which in a two-PC setup (below) is not the PC that holds the viewer.
2. **The flash in the scene video** (basis `flash_anchors`). You step the scene video to the first frame in which the whole screen is bright and press *This frame shows the start flash* (and later *... the end flash*). The mark is the **middle between that frame's time stamp and the one before it** (the flash happened somewhere between them), using the scene video's own frame time stamps. The run's offset is the median of the marks' offsets; with two marks the tab shows their **spread** (largest minus smallest), and with *the nearer mark for each stimulus* each stimulus takes the offset of the nearer mark. With one mark no spread can be shown, and the tab says so. The preview lists the known parts: the spread of the marks and the interval between the video frames at the marked frames; and the unmeasured parts: the delay between the page changing the screen and light leaving it, the scene camera's exposure and the phase of its time stamps, how the PC clock moved between the marks beyond what the spread shows, and (with one mark) whether a second flash would give the same offset. Two flashes are better than one: the further a stimulus is in time from the flash that supplies its offset, the more a drifting clock can have moved, and with two marks the spread shows how much (in the made-up clocks of the tests a drift of 10 ppm over half an hour moves the clocks 18 ms apart). A flash may not be visible at all in a real video (distance, brightness, the camera's automatic exposure): nobody has tried.

**Uncertainty is never one number.** The tab, the server and a validator keep it as two lists, *the parts that the data shows, each by itself* and *the parts that were not measured*. A validator rejects any block that carries a sum, a total, a plus-or-minus or a margin. Do not add the parts up yourself and quote the result as an accuracy.

**What is written.** One note for each stimulus that falls fully inside the recording, in the single **Annotations** row, with:
- the id `stim-<run8>-NNN` (the first 8 characters of the run's id, and the stimulus's position), shown with its own style (a different look than the notes you make by hand), and **not draggable** (you can still select it, edit its text and delete it);
- the label `S03 (image)` (the stimulus's name and kind, never its text, and never the run's label), the lane field `Stimulus` (this is a field of the note, not a separate lane: there is **no Stimulus lane** and none is planned without the owner's approval of a Session lane), the start and the end;
- a note that starts with **the time basis** (*PC clock assumed equal to the eye-tracker clock, not measured*, or *flash anchors, spread X ms*), then *Logged from the page's frame callbacks; this is not the moment light left the screen.*, then the flags in words.

Stimuli whose start or end falls outside the recording are **left out and counted** (never cut to the edge); so are stimuli with no logged end. At most **300 notes** are added at once and at most **1,000 notes** may be on a recording afterwards (yours included); a run that would break either is refused with a plain sentence and **nothing is added**. **One undo (Ctrl+Z) removes the whole group.** Adding the same run again **replaces its notes** (and any change you made to their text), so the count does not grow. *Remove from timeline* clears the notes of every run. What is "on the timeline" is read back from the Annotations row each time (a note you deleted by hand shows as missing). If the Annotations row does not answer (a page that is not fully loaded), the tab says so and nothing is added.

**Once written, the notes are ordinary notes.** They are saved in the notes file of the recording and appear in *Save notes*. By the code, the stretches of the metrics `segments.csv` and of the Statistics tables are taken from every saved note, and those files list at most 200 stretches for a walk (the recording, the walk and the first 198 notes by start time), so a run's notes can crowd out your own marks there. This has not been tested with these notes. If it matters, press *Remove from timeline* before you make those files.

## 9. Workflows

**One PC.** The presenter and the viewer run in the same GazeWake on one PC. Open GazeWake on any recording (it is needed only to start the program), open the Stimulus tab, press *Open the presenter*, run the study; the log is stored by the same GazeWake. When the recording of the session is available, open it in GazeWake, pick the run in the Stimulus tab, and map it. A browser blocks a window that the page opens by itself: allow pop-ups for the page if it says so.

**Two PCs.** PC A (the stimulus PC) runs GazeWake and the presenter; PC B holds the recording and the viewer.
1. On PC A, run the study. At the end press *Save a copy of the log* (the file holds the label you typed, so keep to a participant code).
2. Move the file to PC B by a way that suits your data rules (a USB stick, the protected project folder). Delete the copy in PC A's Downloads folder.
3. On PC B, in the Stimulus tab press *Open a saved run file* and choose it.
4. Map it as in section 8. **The "PC clock" of the log is PC A's.** On the PC-clock basis it is assumed to equal the eye-tracker's clock; that is the assumption to check (or avoid by using the flash).

**Before a session (both).** Bring the PC's clock up to date with the usual Windows time sync (GazeWake does not check it). Close other programs, switch off notifications and screen savers on the stimulus PC, and make the presenter window the one on the screen the person looks at. Do a dry run of the whole path with a made-up study and a recording you may use before anybody sits down.

## 10. What to check before a real study

None of this has been done. Nothing here is a result.
1. **The delay between the page's change and the light.** It is not measured. A lab that wants a number would put a light sensor on the screen, log its signal on a clock it can relate to the PC's clock, show a plain alternating colour with the presenter, and compare. GazeWake has no tool for it and makes no claim until somebody has done it for their PC, screen and browser. Without it, quote a log as *callbacks logged, gaps flagged* and nothing finer.
2. **The PC clock against the eye-tracker clock.** Not measured. The flash anchors are the way GazeWake offers to measure it for a session. A session without a flash is on the PC-clock basis only.
3. **Whether the flash can be seen in a real scene video.** Distance, brightness and the camera's exposure may decide it; the camera's time-stamp phase against its exposure is not known to this project.
4. **A real screen.** Refresh rate, a screen that changes its rate, more than one monitor, full screen and covering, power saving, codec support for your videos and memory with your real pictures: none of it can be seen in the tests that were made (headless Edge uses software drawing and has no real screen timing, so no test of this feature has a threshold on timing).
5. **Consent and the briefing.** The people taking part need to know about the flash, and about what is logged and kept (the label you type; the log stays on the PC that ran the presenter and, if you copy it, wherever you put it). Whether a stimulus log may be kept next to a recording is part of the study's consent question, which the rules of that study decide (`docs/DATA_POLICY.md`).
6. **Usability.** Whether a researcher can build a study without help has not been tested with a person.

## 11. Where the files are

- The stored runs: `stimulus\run_<16 hex>.json` in GazeWake's own folder (`%LOCALAPPDATA%\GazeWake`, or `GAZEWAKE_HOME`), made by the first run that is saved and by nothing else. It does **not** follow `--annotations-dir`: a run belongs to no recording. There is **no button to delete a run**: move or delete the files by hand. After 1,000 runs the next one is refused with a sentence that says so. A file that cannot be read is renamed with `.bad` and a note says so.
- The link of a recording to a run, the basis and the marks: `stimulus_<16 hex>.json` in the notes folder, next to `annotations_<16 hex>.json`. It is made by the first save of a choice. It does not say whether notes were written.
- The notes of a run live in the notes file of the recording like any other note.
- Downloads (`log.csv`, `signal.csv`, a saved copy, a saved study file `gazewake_study.json`) go to the browser's download folder. They hold the label, clock times and what the log says: move them to the protected project folder and delete the copies in Downloads (`docs/DATA_POLICY.md`).

## 12. Not built

- **Starting GazeWake without a recording** (a change in `cli.py`; owner approval needed). The control *Open a saved run file* does work inside a normal session.
- **A Stimulus lane of its own** (a Session lane: a larger change in the core, the owner's choice). The notes live in the Annotations row.
- **Reading the flash out of the video by program** (a suggestion of the frame in which the screen turns bright). You mark the frame yourself.
- **Sending events to the phone** (markers into the recording over the network). Nothing goes out of the PC.
- **Third-party libraries.** None is vendored or used.
- **Where a person looked on the stimulus screen**, a measured screen delay, anything about real participants.
