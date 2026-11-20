# The voice add-on: a briefing for the person who sets it up

**This file is for the repository only.** It is not in the release zip, and none of the guides that go into the zip point to it. It is written for a researcher or the owner of a PC who wants GazeWake to work out three numbers from ONE separately supplied audio file of a participant. Where it says what the program does, the final code is the truth (`docs/FEATURES_SPEC.md` section 18 has the rules, `docs/INTERFACES.md` section 17 the shapes and routes, `docs/DATA_POLICY.md` the data rules).

## Read this first

- **It is off unless the owner of the PC switches it on** (section 2). With it off there is no tab, no page, no route, no thread, no folder listing and no file: GazeWake behaves as if the add-on did not exist, also when a folder called `voice` lies next to a recording.
- **It is experimental. It was built and tested on made-up sound only: tones, a buzz and seeded noise, made by a test helper.** No real voice recording was ever analysed, none exists in this repository, and nobody knows whether the study has participant audio at all. **Nothing in this file says that the add-on works on a real recording.** The tab says so on the screen, always: *Experimental: not validated on real recordings.*
- **It gives numbers only.** For every 0.2 seconds of the audio file: an estimate of the sound level, an estimate of how far the sound is above the background, and an estimate of the pitch. It writes down no words, it does not tell people apart, it says nothing about language, and it makes no statement about how anybody feels. Its program interface is closed and numeric: an engine that returns text is refused.
- **It never reads the sound of the scene video.** The Clap tab does that (a different, built-in feature, with its own rules in `docs/DATA_POLICY.md`). The add-on reads one WAV file, from one folder, and nothing else.
- **Nothing is decoded before the operator has confirmed a text for this very file.** The confirmation is the operator's own statement. **GazeWake cannot check consent, or anybody's agreement**: it keeps the statement in memory until the program is closed, and nothing more (section 4).
- **Still open, and a hard gate for any real use:** the data-protection answer and a written approval for analysing a separate participant recording (section 12). The consent scope of the study that uses the program decides (`docs/DATA_POLICY.md`).

## 1. What it is, and what it is not

The add-on is for a study in which a participant also wore a separate sound recorder, and the owner wants a rough, numeric trace of that recording next to the video: how loud it was, how far it rose above the background, and the pitch where there was a clear one. The owner puts the recording in a folder `voice` next to the recording's zip file. The **Voice tab** (the tenth tab of the analysis panel when everything optional is on) shows the file's properties, the confirmation, the progress of the analysis and a short summary of the numbers. The numbers can be **downloaded as a signals file** that the viewer's existing importer reads, so that three lines appear next to the video (section 9).

What it is **not**:
- Not a transcript, not speech recognition. No word of the recording is ever written down, shown or kept.
- Not a speaker or person identification, not a language detector, and not a judgement of how a person feels or what a person is like. The three numbers describe the **sound**, and they count every sound the microphone picked up: wind, traffic, breathing and other people as well.
- Not a reader of the scene video's sound track (see the fourth point of "Read this first").
- Not a player: the page has no audio element, no audio context and no waveform. Nothing is played or drawn from the audio.
- Not a measurement that is known to be right. It is an own-code baseline of plain arithmetic (no model, no third-party code), checked on made-up tones, a buzz and noise to show that **the code does what its text says**. That is a code-path proof only (section 11).
- Not a way to start GazeWake without a recording. The CSV file that you download and put into the `signals` folder is the only path to the timeline.

## 2. Switching it on

Only the owner of the PC does this, and GazeWake never makes the file for you. Either:
- make a plain text file `features.txt` in GazeWake's own folder (Windows key + R, type `%LOCALAPPDATA%\GazeWake`, press Enter) that contains the word `voice` (a line that starts with `#` is a note; Notepad can save `features.txt.txt`, so show the file name extensions and look; save it as UTF-8 or Unicode), or
- set the environment variable `GAZEWAKE_FEATURES` to `voice` before starting GazeWake.

Several words can be given (`stimulus live voice`). There is **one** switch for all the optional features; the add-on has no switch of its own (no extra variable and no extra file). It is read once when GazeWake starts, so close GazeWake and start it again. A switch that is malformed, cannot be read as text or names nothing known leaves the add-on off, without a message.

With the switch off the program never imports the add-on's modules, the page files `js/voice.js` and `css/voice.css` answer the ordinary "not found" (in any letter case and with `%xx` spellings), and the answer of every older route is the same bytes as without the add-on, apart from one name in the list of features (`tests/test_voice_dormant.py`, in fresh `python -I` processes, with an audit hook that sees every directory listing and file open). Switched on, importing the module still starts nothing and reads nothing: the service is made on the first request that asks about a recording.

## 3. Where the file goes

```
<folder with the recording's zip>\
    <the recording>.zip
    voice\
        <one file>.wav
```

- The folder is called `voice` and lies **next to the zip file** (inside the folder that holds the zip, not inside the zip).
- **One** file whose name ends in `.wav` (any letter case). No file: the tab says so and offers *Look at the folder again*. Two or more: the tab says to keep only one, and reads none of them.
- **One recording per folder.** If another recording's zip lies in the same folder, the add-on cannot tell which recording the audio belongs to: it states *several recordings* and **reads nothing, not even a name or a header**. Folders are compared as the places they really are (links resolved, letter case ignored; a folder on a network is not resolved). Put each recording in a folder of its own.
- A folder `voice` that is a link to a place outside the recording's folder, a file that is a link to a place outside `voice`, a folder or file on a network (`\\computer\...`) and a folder with more than 2,000 entries are not used (the tab says the file could not be read). Only the names in the folder are listed, and the one WAV file is opened for reading; nothing else in the folder is touched.
- GazeWake **never creates** the folder, never writes into it and never changes, moves or deletes the audio file.
- A release build stops when a sound file or a folder called `voice` is found in the program folder: the participant's recording belongs next to a recording on the owner's PC and never in the program.

## 4. The operator confirmation, and what it does not prove

GazeWake cannot check that anybody agreed to anything. What it has is a **confirmation by the person at the PC (the operator)**, kept in memory, which is a statement and not a proof. The code and the tab call it a *confirmation* and never use the word *consent* or claim that GazeWake can check it. The text is the server's own and is shown **word for word**:

> I confirm that the person who made this recording has agreed that GazeWake may analyse it on this PC, and that this agreement is written down somewhere (for example a form or a file number, never a name). GazeWake cannot check this; it only keeps my confirmation until I close the program. The analysis gives estimates of the sound level, of how far the sound is above the background, and of pitch, one number for every 0.2 seconds. It does not write down what is said and it does not tell people apart. The recording may also contain other people's voices. The results are estimates, not feelings.

The text has a version (`voice.CONFIRMATION_VERSION`, now 1); a test pins the exact words to the version, so a change of the words needs a new version, and a page that shows an older text is refused (409 `confirmation_version`).

**What it does.**
- The confirmation belongs to **one recording and one file fingerprint** (size, modification time and the content of ten sampled blocks: section 10). It is kept **in memory, for this run of the program only**. Nothing is written to disk, and after a restart the operator confirms again.
- **Nothing is decoded before a matching confirmation.** A status request opens the file, reads the header and about 40 KB of raw bytes for the fingerprint, and decodes no sound. The analysis route refuses with 412 before any sound is decoded and before any engine is made or called. The tests count the frames the reader decoded, the engines made and the calls of `analyse()`: all are 0 until a matching confirmation exists.
- At the start of a job the fingerprint is worked out again **on the opened handle**, and the real path of the file is looked at again. A **replaced file**, a **withdrawal**, a **swap between the confirmation and the start of the job** (and a changed real path) each void the confirmation: the operator has to confirm again, and nothing is analysed.
- Withdrawing the confirmation (*Withdraw the confirmation*) also stops a running analysis and drops the numbers.
- Confirming another file for the same recording replaces the first confirmation. At most 256 confirmations are kept at once; the oldest is dropped.
- The tab asks for a **reference** (where the agreement is written down: a form or a file number, never a name) and a tick box before it enables *Confirm*. The reference is only there so that the operator checks that something is written down. **It is not sent to GazeWake and not kept.** The server's confirm route takes only the version of the text and the mark of the file, so the page's check is a courtesy and not a lock.

**What it does NOT prove.**
- It does not prove that the participant agreed, that the agreement covers this kind of analysis, that the agreement exists, or that the person who ticked is allowed to tick. It is not a consent record. Somebody can tick without any of it.
- It does not cover the **other people's voices** that the recording may contain (the text says so). GazeWake cannot tell whose voice is in the file.
- It does not settle the study's open consent and data-protection question (section 12).
- It is tied to the file's fingerprint, which has blind spots (section 10).

## 5. Formats and limits

All the numbers below come from the constants of the code; the tests repeat them as literals, so a changed constant makes a test fail on purpose.

| What | Rule |
|---|---|
| Container | A plain RIFF/WAVE file. GazeWake has its own streaming reader (the standard library's `wave` module cannot read float or extensible headers; `audioop` is gone). |
| Sample formats | PCM 8 bit (unsigned), 16, 24 and 32 bit (signed); IEEE float 32 and 64 bit; each also inside the "extensible" header. |
| Channels | 1 to 8 (0 or 9 or more is refused). Several channels are **averaged to one** before anything is measured. |
| Sample rate | 8,000 to 192,000 per second (7,999 and 192,001 are refused; so are 3 Hz and 0 Hz). |
| Work | rate times channels at most 192,000 values per second (96 kHz stereo, 48 kHz with four channels); more is refused as *too heavy*. |
| Length | at most **5.5 hours (19,800 seconds)**; exactly 19,800 s is accepted. Decided from the header, **before any sound is decoded**, with a plain sentence. At the 0.2 s step that is at most 99,000 rows of three numbers. The interface's own bound on rows is 200,000. |
| Header | at most 64 parts in front of the sound; the 65th is refused. |
| Step | 0.2 s, fixed by the program. The engine interface accepts whole milliseconds from 0.1 s to 1 s and refuses anything else (a 0.01 s step is refused). |
| Offset | the audio-to-video offset of the download, at most 86,400 s either way (the Alignment tab afterwards moves a source by at most 3,600 s). |
| Numbers kept | in memory, for the 4 most recent recordings (about 20 MB each at the most); dropped by *Forget the results*, by withdrawing, and when the program closes. |

**Refused, with a plain sentence that holds no path, no file name and no technical text:** RF64 and BW64 files (larger than 4 GB), RIFX (big-endian), a file that is not a RIFF/WAVE file (also an empty or tiny one), a **compressed audio or video file that only has the name of a WAV file** (for example a renamed `m4a` or `mp4`: recognised by its first bytes), A-law, mu-law, ADPCM, MP3 and every other coded format, a damaged header, a rate, channel count or bit depth outside the table, a recording longer than 5.5 hours (whether the header claims it or the file holds it), a file with no sound data.

**Not refused, but noted in the tab:** a data part whose size is 0 or all ones in a file that ends there (written by programs that stream: the rest of the file is used), and a data part that claims more than the file holds (a cut-off file: only what exists is used, and a half sample frame at the end is dropped).

**The recorder and the format are still an open question.** Which recorder the study would use, and which format it writes, has not been named. The list above is an assumed list of common WAV variants, not a list of what the study's recorder writes. A recorder that writes `m4a`, `mp3` or `mp4` needs a conversion to WAV outside GazeWake, which this add-on does not do.

## 6. The three numbers, and what they honestly mean

Every value is an **estimate**. The tab and the file say so in their names: a column's name carries the hedge, so that it survives the importer. Step *i* describes the stretch from `i * 0.2` s to `(i + 1) * 0.2` s of the audio file (the last stretch may be shorter). The three descriptions below are the server's own words, shown in the answers of the program:

1. **`sound_level_est [dBFS]`** (0 is the loudest the file can hold, quiet sound is more negative; silence is -120): *"An estimate of the sound level in decibels below full scale: 0 is the loudest the file can hold, quieter sound is more negative. It counts every sound the microphone picked up, such as wind, traffic and other people."* It is the root-mean-square of the step, in decibels, with the average of the step taken out first (so a constant offset does not count as sound). A last step shorter than 50 ms repeats the level of the step before it. This is a level **in the file**, not a loudness in the street: it depends on the recorder's gain, which GazeWake does not know.
2. **`sound_above_background_est [0-1]`** (0 to 1): *"An estimate, from 0 to 1, of how far the sound rises above the background. It may come from the participant, but also from breathing, wind, traffic or other people."* It is the level of the step minus the background level, divided by 30 dB and cut to the range 0 to 1 (0 means at or below the background, 1 means 30 dB or more above). The background is the **quietest step within 30 seconds either side** (a sliding minimum, never lower than -80 dBFS; stretches of digital silence are left out of the minimum unless they are a quarter or more of the steps around). It says nothing about what the sound is. A sound that never stops is its own background and gets 0.
3. **`pitch_est [Hz]`** (75 to 400 Hz): *"An estimate of the pitch in hertz, only where a clear pitch was found. Jumps by an octave are common, so it may be wrong."* It is the repetition rate of the sound found by autocorrelation in windows of 40 ms; a step has a pitch only when more than half of its windows are clear, and then the median is taken. Otherwise the cell is **empty** (never 0 and never a made-up value). Steps quieter than -70 dBFS are not looked at; a sound above 400 Hz is reported as about 400 or an octave or more too low, and one below 75 Hz not at all. Strong content above 4 kHz can fold back and disturb the result.

The thresholds (the 30 dB span, the 30 s background window, the 0.5 clearness threshold, the 75 to 400 Hz range) are choices made at the desk. **None of them has been tried on a real recording.** They are not calibrated, and the numbers must not be quoted as measurements of a person.

## 7. Running it

1. Switch the add-on on (section 2), put one WAV in `voice` (section 3), open the recording, press **M** and choose **Voice**.
2. The tab shows the file's properties (length, sample rate, channels, size; never a name or a path) and the confirmation text. Type where the agreement is written down, tick the box, press **Confirm**.
3. Press **Analyse**. It is on only when the server says it may be started; the tick alone never turns it on. A bar shows how far it is and, after the first blocks of sound, about how long is left (the estimate is rough: quiet stretches go faster than loud ones).
4. **Stop the analysis** stops it; nothing is kept. The stop is checked inside the pitch loop, before every 40 ms window, so a stop is seen within one window of sound and nothing more is computed after it.
5. When it is done the tab shows numbers only: for each of the three estimates, how many steps have a number, how many have none, and the lowest, the average and the highest value, as the server worked them out. There is no chart of the audio and no waveform.

**One analysis at a time for the whole program.** A second *Analyse* while one runs is refused with a plain sentence (409 `busy`). The analysis runs on one thread of its own (named `gazewake-voice-job`), which exists only while a job runs and always ends the permission and closes the file. The page asks for the progress once a second, **only while the tab is the one on the screen and a job runs**; it stops when another tab is chosen, when the drawer closes and when the page is hidden.

**How long it takes.** It is plain Python. On the development PC, with a loud made-up buzz (every step has a pitch to look for, the worst case), reading and analysing took 52 to 210 seconds per hour of sound (16 kHz mono the least, 96 kHz stereo the most; Python 3.11 and 3.14). That is **one measurement on one PC**; another PC may differ. At that rate the longest legal recording can take about 20 minutes, which is why there is a progress bar and a stop button.

**When something fails**, the tab says so in one fixed sentence: the analysis stopped, the file could not be read, the file is not the one that was confirmed, the engine returned something GazeWake does not accept. None of them repeats what the engine or the file said, and none holds a path, a file name or a traceback.

## 8. The audio-to-video offset, and why the tab asks for it

The audio file has its **own clock**. It was started by somebody pressing a button on another device, so its first sample does not coincide with the first frame of the scene video. GazeWake has no way to know how far apart they are, and nobody has measured it for any real recorder.

- The tab asks for the **offset in seconds**: how many seconds after the start of the video the audio file starts (a minus sign if it started before). The download stays off until a usable number (-86,400 to 86,400) is typed. If the offset is not known, the best estimate is entered, and the Alignment tab can move the numbers afterwards (by at most 3,600 seconds).
- The time of a row is the **start** of its step: the start of the recording, plus the offset, plus `i * 0.2` seconds, in whole nanoseconds.
- Without an offset (only a hand-made request to the download address, never the tab) the file is named `sound_estimates_unaligned.csv`, its times are the audio's own (placed at the start of the recording), and the Alignment tab then shows the source as `Imported file "sound_estimates_unaligned"`, which is the warning.
- To find the real offset you need **one event that both devices heard** (for example a hand clap that is in the scene video's sound and in the audio file). The Clap tab can find a clap in the video's sound track; finding it in the audio file is by ear for now. Nobody has done this with a real recorder.

## 9. The download, and the importer

- **Download the numbers (CSV)** gives `sound_estimates.csv`: ASCII, one row for each step, and the header
  `timestamp_ns,sound_level_est [dBFS],sound_above_background_est [0-1],pitch_est [Hz]`.
  The levels are written with 2 decimals, the fractions with 3 and the pitch with 1; an empty cell means no value. The file holds no name, no path and no identifier.
- The time column is `timestamp_ns`, which the importer reads (`signals.TIME_NAMES`). A step of 0.2 s is far below the 5 s of a regular step, so the importer makes three **line** tracks, in the group `Imported: sound_estimates`. The largest legal file has 99,000 rows of three numbers, far below the importer's limits, so it is never cut into parts. A column with no number at all (no clear pitch anywhere) is dropped by the importer with a note; the file stays valid. A test reads the produced file through `signals.parse_signals`.
- **What to do with it:** the browser saves it in its download folder. Move it to your protected project folder, put a copy into the folder `signals` next to the recording's zip file, delete the download, and start GazeWake again (it reads the `signals` folder when it starts). Open the Alignment tab to line the numbers up.
- **The Downloads folder is a risk.** On many PCs it is copied to the cloud (for example by OneDrive's folder backup). The file holds numbers about a person's recording with the times of the walk: it is personal data. Do not leave it there.

## 10. What the fingerprint can and cannot see

The fingerprint stands for a file without its name. It is the **size**, the **modification time (in nanoseconds)** and a SHA-256 of the bytes of **ten sampled blocks of 4,096 bytes**: the first block, the last block and eight blocks spread over the inside (at offsets `(size - 4096) * i // 9` for `i` = 1 to 8). A file of 40,960 bytes or less is read whole. At most 40,960 bytes of raw data are read before a confirmation, and nothing is decoded.

**The honest blind spots.**
- A change **outside those blocks** that leaves the size and the modification time as they were is **not seen**. A one-hour recording at 16 kHz mono and 16 bit is about 115 MB, of which the sampled blocks are about 0.04 percent. A program that edits bytes in the middle of the file and puts the old time stamp back, or a copy that keeps the time stamp and the size, can fool it.
- During a job, GazeWake looks at the **opened handle's size and modification time before every block** it decodes, and works out the fingerprint once more on the handle before the numbers are stored. This is **best effort**: a writer that changes neither the size nor the time, or that changes the file between two of those looks, is not noticed; at most one block of the changed file is decoded then, and its numbers are not kept when the final fingerprint differs.
- The check of the real path compares text (letter case, slash direction, a trailing slash and the `\\?\` prefix do not matter). It does not prove that two paths are not one file reached by another route.
- The fingerprint says "the same file as before, as far as these blocks tell". It does not say whose recording it is.

## 11. What the tests prove, and what they do not

Everything is made up: tones, a buzz, seeded noise, silence, DC and clipping, built byte by byte in `tests/wav_builder.py`, which imports nothing from `gazewake`. Expectations are worked out by hand or by **independent oracles** (an independent tone generator, an independent pitch and level computation, exact fractions for the fingerprint blocks, `decimal` for the file's digits) in `tests/voice_oracle.py`. The central checks are also run on **mutated copies** of the code and must fail there. There are no sleeps and no absolute timing thresholds; randomness is seeded.

The **tolerances are written down as numbers before the tests** (they are in the head of `gazewake/voice_engine.py`): a steady sine from -60 to 0 dBFS is within 0.1 dB of its closed-form level; a full-scale square wave is within 0.01 dB of 0 dBFS; a steady tone from 75 to 400 Hz at -50 dBFS or louder is within 0.5 percent of its frequency at every rate from 8,000 to 96,000 Hz; a buzz (a tone and up to 20 harmonics) of 80 to 390 Hz within 1 percent; a burst over a quiet background is seen within one step at each end; a sound a known number of decibels above a steady background gets that number divided by 30 within 0.02; steady white noise has a pitch in at most 5 percent of its steps. An 8-bit file keeps the level tolerance only for a steady sine of -25 dBFS or louder.

**These checks are a code-path proof only.** A tone recovered within its tolerance shows that the code does what its text says. It does **not** show that the numbers mean anything on a real recording (wind, traffic, other people, a microphone that moves, a recorder with automatic gain). Nothing in the tests, the docs or the tab may be quoted as accuracy on real recordings.

Also tested: the gate (counters at 0 before a matching confirmation; a replaced file, a withdrawal and a swap each need a new confirmation); dormancy; the closed numeric interface against about 45 failing engines (raising, text, wrong lengths, NaN and infinity, unknown ids, a tiny step, too many frames, one that blocks on an event); the routes on a real in-process server (Origin 403 and content type 415 on every write route, including stop and forget; a canary file name, temp path, recording id and secret address appear in no answer, note, file or log); the reader (PCM and float formats, extensible headers, every refusal, on 3.11 and 3.14); the 5.5 hour boundary on both sides; a source guard (the add-on's modules mention no scene-video access, no `.mp4`, no zip-member reader, no socket, no HTTP client and no subprocess, and import only the standard library); the wording lint over server strings, the page's strings and the file's column names (the denylist is a word-boundary list that rejects speech, identity, language and feeling words and passes `client` and `loudspeaker`, tested both ways); and the page's source guard (no audio element, no audio context, no storage of the browser, no markup made from text, no request except through `api.js`).

## 12. Before any real use

None of this has been done. Until it has, the add-on stays switched off for real participants.

1. **The data-protection answer.** Whether a separate participant audio recording may be analysed at all, and whether the three numbers count as data derived from a voice, is a decision for the owner and the data-protection contact. The consent scope of the study that uses the program decides (`docs/DATA_POLICY.md`).
2. **The written approval** for this feature, in the words of the study's information sheet and agreement. The operator confirmation text must be approved by the owner and the data-protection contact before it is used with real participants.
3. **Whether participant audio exists.** Nobody has said that the study records participants' sound separately. The recorder, its format and its sample rate are not named (section 5).
4. **No real recording has been analysed.** Every claim that the numbers are useful needs a real recording, a person who listens to it, and a written comparison. Until then no number from this add-on may be reported as a result.
5. **Other people's voices.** The recording may hold people who agreed to nothing. The confirmation says so; whether that is acceptable is for the owner and the data-protection contact.
6. **The offset** of a real recorder against the scene video has not been measured (section 8).
7. **The reworded sentences** of the guides (`docs/ROADMAP.md` lists every one) need the owner's approval before the guides are used outside the team.
8. **Who may switch it on.** Only the owner of the PC writes `features.txt`.

## 13. A first check on your own PC (made-up sound only, about twenty minutes)

1. **Off.** Start GazeWake with no `features.txt` that names `voice`. Open a recording and press **M**: there should be no tab *Voice*. Make a folder `voice` next to the zip with a made-up WAV in it: nothing should change, and no new file or folder should appear.
2. **On.** Close GazeWake. Put the word `voice` into `features.txt`. Start GazeWake with the recording. *Voice* should be the tenth tab when every optional part is on (*Face* comes after it). Open it: the banner *Experimental: not validated on real recordings*, the file's properties, the confirmation text word for word, *Confirm* and *Analyse* both off.
3. Type a made-up reference, tick the box, press **Confirm**, then **Analyse**. The bar should move and finish. The summary should list three estimates with their counts and lowest, average and highest values.
4. Type an offset, press **Download the numbers (CSV)**, move the file out of Downloads into the `signals` folder next to the zip, start GazeWake again and look for the group `Imported: sound_estimates` in the Alignment tab and as three lines next to the video.
5. Press **Analyse** again and **Stop the analysis**: it should say it was stopped and keep nothing. Press **Withdraw the confirmation**: the numbers disappear.
6. Replace the WAV by another file (same name) and look again: the tab should ask for a new confirmation.
7. Clean up: close GazeWake, delete the made-up files, the `voice` folder, the download copy and, if you do not want the tab, `features.txt`.

## 14. Not done (on purpose or not yet)

- **Any claim on a real recording.** None is made.
- **A transcript, a speaker, a language, an emotion or a personality output.** Not built, and refused by the numeric interface and by the wording lint.
- **Starting GazeWake without a recording.** Not built (it needs a change in `cli.py` that the owner has not approved). The CSV round trip is the only path to the timeline.
- **The core `Session.add_tracks` refactor** (the numbers as a lane of the viewer without the file round trip). Not built for this add-on; it is a later phase. (Phase 9 built it for the Face add-on only.)
- **A recorder-specific reader** (`m4a`, `mp3`, `mp4`, 24-bit packed variants of a given recorder). Not built; the format question is open.
- **Third-party engines.** No model, no package, no pip. A research-licence engine is never bundled.
- **Persisting the confirmation or the numbers.** Not built, on purpose: nothing is written to disk by the add-on.
- **A chart or a player of the audio.** Not built, on purpose.
