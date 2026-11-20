# The face add-on: a briefing for the person who sets it up

**This file is for the repository only.** It is not in the release zip, and none of the guides that go into the zip point to it. It is written for a researcher or the owner of a PC who wants to know what GazeWake's face plug-in socket does, what it cannot do, and what has to be settled before anybody points it at a real participant. Where it says what the program does, the final code is the truth (`docs/FEATURES_SPEC.md` section 19 has the rules, `docs/INTERFACES.md` section 18 the shapes and routes, `docs/DATA_POLICY.md` the data rules).

## Read this first

- **It is off unless the owner of the PC switches it on** (section 2). With it off there is no tab, no page, no route, no thread, no folder listing and no file: GazeWake behaves as if the add-on did not exist, also when a folder called `face_camera` lies next to a recording or a folder `face_engines` lies in GazeWake's own folder.
- **It is experimental. It was built and tested on made-up tables and a made-up program only.** The tables were written by a test helper; the "face recordings" are random bytes with a video name; the "engine" is a small test script (`tests/fake_face_engine.py`). **No real face recording was ever analysed, no real engine was ever run, no real output was ever seen, none of them exists in this repository, and no written approval exists.** Nobody knows whether the study recorded a face camera at all. **Nothing in this file says that the add-on works on a real recording.** The tab says so on the screen, always: *Experimental: not validated on real recordings.*
- **GazeWake ships no engine.** No face-analysis program, no model, no weights, no face media. What it ships is a **socket**: it can read numbers that another program made (a table in a folder, or the lines that a program printed) and turn them into ordinary lines on the timeline. Programs such as OpenFace, py-feat, HSEmotion, DeepFace or MediaPipe are never bundled, imported, ported or copied, and none of those names is in an import line of this repository.
- **It gives numbers only, and they are estimates of facial movement, not feelings.** For every 0.2 seconds, for each action-unit column of the table or program: one number with its own scale and unit, or a gap. There is no emotion word, no personality word and no mapping from action units to emotions anywhere in the code, the page or the documents. An emotion-category output is not built; if one ever is, it is off by default and is called a *face-pattern score*.
- **It does not hand the scene video to anything on its own.** The scene video is not an input. A file in the face folder that is a byte-identical copy of it is refused (section 3). A re-encoded copy is not recognised, and a program that the owner installed can read any file the user can read.
- **An engine program is a separate program that GazeWake cannot sandbox.** GazeWake starts it with a short list of environment variables and gives it one file, but it runs with your rights: it can read any file you can read and it can use the network. GazeWake cannot stop either (section 8). If you ever install one, think about a firewall rule that blocks it.
- **Nothing is analysed before the operator has confirmed a text for this very file (and program).** The confirmation is the operator's own statement. **GazeWake cannot check consent, or anybody's agreement.** Unlike the Voice add-on, it **keeps the confirmation on disk, with the results**, together with the form or file number that the operator typed (section 4).
- **Still open, and a hard gate for any real use:** the data-protection answer on the algorithmic analysis of faces and a written approval, whether a face camera was recorded at all, and which engine under which licence (section 14). The consent scope of the study that uses the program decides (`docs/DATA_POLICY.md`).

## 1. What it is, and what it is not

The add-on is for a study in which a participant's face was also recorded, separately from the scene video (a face camera), and the owner wants a rough numeric trace of facial movement next to the video. It has **two ways in**, and the owner chooses by what they put in the folder `face_camera` next to the recording's zip file:
- **A table of numbers (`.csv`) that another program wrote**, in the style of an action-unit table of OpenFace. GazeWake reads it itself, by column names (section 6). It starts no program. This is "Step 1".
- **A recording (`.mp4`, `.mov`, `.m4v`, `.avi`, `.mkv` or `.webm`) that a program the owner installed has to read.** GazeWake starts that program as a separate process, hands it the path of the file and reads the lines of numbers it prints (sections 7 and 8). This is "Step 2". In this build it has only ever been run against the made-up test program.

Either way the numbers become **line tracks of a separate source called `face camera`**, in the group *Face camera (estimated)*, which the viewer can draw next to the video (section 10). The **Face tab** (the eleventh tab of the analysis panel when everything optional is on) shows the files, the confirmation, the progress and a summary of the numbers; the numbers can be **downloaded as a file** (section 9).

What it is **not**:
- Not an emotion detector, not a judgement of how a person feels or what a person is like, not a lie detector, not an identity or recognition tool. The numbers describe how a face may be **moving**, as a program guessed it from video.
- Not a measurement of muscles. The names of the action units are GazeWake's own table, entered from memory, **flagged for review by a person who knows the Facial Action Coding System** (the tab says so).
- Not a reader of the scene video (section 3).
- Not a picture: the tab has no picture, video, canvas or frame of the face, and keeps no thumbnail.
- Not validated: nobody has checked any of its numbers against people who rate faces, on any recording.
- Not a way to start GazeWake without a recording (an owner decision; the Face tab needs a recording that is open).
- Not an engine. GazeWake includes none.

## 2. Switching it on

Only the owner of the PC does this, and GazeWake never makes the file for you. Either:
- make a plain text file `features.txt` in GazeWake's own folder (Windows key + R, type `%LOCALAPPDATA%\GazeWake`, press Enter) that contains the word `face` (a line that starts with `#` is a note; Notepad can save `features.txt.txt`, so show the file name extensions and look; save it as UTF-8 or Unicode), or
- set the environment variable `GAZEWAKE_FEATURES` to `face` before starting GazeWake.

Several names may be listed (`stimulus`, `live`, `face`, `voice`), separated by commas, spaces or line breaks. There is **one** switch for all four optional features. There is no `GAZEWAKE_FACE_OPTIN` and no `enable_face_analysis.txt`; an older design draft proposed both, and it is superseded. The switch is read **once, when GazeWake starts**: close GazeWake and start it again after any change. A file that cannot be read (for example one saved in the old ANSI code page with an accented letter) means **off**, without a message. Switching the add-on on says nothing about what the people in a recording agreed to.

## 3. Where the files go

**The face file.** Make a folder called `face_camera` next to the recording's zip file and put **one** file in it:
- a table: its name ends in `.csv`; or
- a recording for a program: its name ends in `.mp4`, `.mov`, `.m4v`, `.avi`, `.mkv` or `.webm`.

Rules: a folder with no such file says so ("No face file was found") and offers *Look at the folder again*; two or more candidates say "keep only one" and read none; **a zip file in the folder is always refused**; if the recording's zip lies in a folder that holds **another recording** too, the tab says that several recordings share a folder and reads nothing (put each recording in a folder of its own); a link that leads outside the folder, a folder on a network and a folder with more than 2,000 entries are "unreadable". GazeWake lists this one folder and nothing else, reads at most 40,960 bytes of each candidate (the fingerprint, section 4), and **never creates, changes, moves, copies or deletes** the folder or the file. The tab shows the kind, the size and the date of each candidate, **never a name**.

**The programs.** Each program lives in a folder of its own in `face_engines` inside GazeWake's own folder (`%LOCALAPPDATA%\GazeWake\face_engines\<name>\`), with a file `engine.json` that describes it. GazeWake only reads these (at most eight folders). The folder name never reaches the page: the tab names a program by the name, version and licence in its description, and the server by an eight-character code of the folder name. The description is a small JSON file:

| Field | Meaning |
|---|---|
| `protocol` | must be `1` |
| `name`, `version` | 1 to 80 and 1 to 40 characters of plain text |
| `licence` | 1 to 200 characters of plain text, as the person who installed it declares it. **A description without a licence is not usable.** |
| `licence_class` | one of `permissive`, `copyleft`, `research-only`, `commercial`, `unknown`. Shown as *declared by whoever set it up*; GazeWake cannot check it. A class other than `permissive` needs one more ticked statement at the confirmation. |
| `kind` | `action_units` (the default and the only one) |
| `output` | `jsonl` (the default and the only one; a program that writes a file instead is refused) |
| `scale` | two numbers, the first smaller: the scale of the strength columns (`AU<nn>_r`); default `[0, 5]` |
| `command` | the command as a **list**, run **without a shell** (below) |
| `idle_s`, `timeout_s` | how long the program may stay silent, and how long it may run in all (limits in section 12) |
| `fps_hint` | optional, 1 to 240: accepted and part of what is hashed; GazeWake does not use it to place numbers in time |

An example, made up and tiny:

```json
{
  "protocol": 1,
  "name": "My made-up program",
  "version": "0.1",
  "licence": "MIT, as declared by the person who installed it",
  "licence_class": "permissive",
  "scale": [0, 5],
  "command": ["{python}", "-I", "run.py", "--video", "{video}"],
  "idle_s": 180,
  "timeout_s": 14400
}
```

The command: **the first piece is `{python}` (the Python that runs GazeWake) or the relative name of an `.exe` in the folder of the program**; every other piece is plain text or exactly one placeholder (`{video}` exactly once; `{engine_dir}`; `{python}` only first; `{out_dir}` is refused); a piece may not point outside the folder of the program (a drive letter, a network path, two dots, an absolute path); a command that starts a `.bat`, `.cmd`, `.ps1`, `.lnk`, `.vbs`, `.js`, `.msi` and similar is refused, also when dots or spaces hide the ending; a piece that mixes text and a placeholder is refused. A description that fails any rule is listed as **not usable** with the first reason in plain words, and is never run. The description that GazeWake judged is the one that is hashed (section 4): what is used is what is hashed, and nothing else.

**The scene video is not an input.** A file in `face_camera` that is **byte-identical** to the scene video of **any recording of the library** (the same size and the same ten sampled blocks, whatever its name and its date), a zip file, a link to a zip, or a library zip's own path is **refused at the listing, at the confirmation and again at the start of a job** ("This looks like the scene camera video of a recording"). A zip that was repacked by a Mac (with an extra `._name.mp4` member) is covered: every stored `.mp4` member counts. The engine receives only a path of a file **inside** `face_camera` that GazeWake chose, **never one from the browser**. Honest limits, all of them real: **a copy that was converted again (another size or format) is not recognised**; an entry whose video is compressed inside the zip, or cannot be located, has no scene fingerprint and so cannot be excluded; the check covers **only the first 200 recordings** of the library; and **GazeWake cannot stop a program from reading other files** (section 8).

## 4. The operator confirmation, and what it does not prove

GazeWake cannot check consent, or anybody's agreement. So the code and the tab call it an **operator confirmation** and never use the other word. The text comes from GazeWake, is versioned (version 1) and is pinned by a test:

> I confirm that the person in this face recording has agreed that GazeWake may turn it into estimates of facial movement on this PC, and that this agreement is written down in the reference I give (a form or file number, never a name). GazeWake cannot check this; it only keeps my confirmation, together with the results, on this PC until I delete them. The recording may also contain other people's faces. The results are estimates of facial movement, not feelings.

For a program whose licence class is not `permissive` the operator also ticks: *I have checked that the licence of this program, as declared by whoever set it up, allows my use.*

What the operator gives: the text version that was on the screen, the mark of the file (and program) that was on the screen, **a reference** (a form or file number of 3 to 80 characters with at least one digit, **never a name or an email address**; this is only a rough check, GazeWake cannot tell a number from a name) and the ticks. **GazeWake saves the confirmation on this PC with the results** (`face_<key>.json`, section 9), **including the reference**, and shows it back in the tab.

**What it is bound to.** (1) The **recording key**. (2) The **fingerprint of the face file**: its size, its saved time in nanoseconds and the bytes of ten sampled blocks (the start, the end and eight blocks inside; computed on an opened handle, so a file that is replaced between the look and the start is noticed). (3) For a program: the **hash of the normalised description** (a change of any setting that is used changes it) and the size and time of **each file of the program that the command names** (the `.exe`, the script that `{python}` runs, libraries and files of weights); a command that names none of them binds the description only, and the tab says so. **It does not look at the other files of the program folder.**

**What ends it, for good:** a swapped face file, a changed description or file of a program, a changed text version, and a withdrawal. Presenting the old file again does not bring it back; a new confirmation is needed. When it ends, GazeWake **deletes the saved record and the numbers and takes the lines out of every session that holds them**, stops a running job (which keeps nothing and records no outcome), and remembers the old record as voided for this run. **A file that is overwritten in place while a job runs** is caught: the opened handle is looked at before each block, and the file is fingerprinted again before a result is kept.

**When it is noticed.** On the **next contact with the face routes** (the tab asking for its status, or any button in it), **not** by a watch on the folder and **not** by the ordinary data routes. Until then the lines that were attached earlier keep being served to the page. Whether the ordinary routes should look too (a cost on every request) is an owner decision (section 14).

**After a restart.** The saved record is read again and judged against the file as it is: if the file and the program are unchanged it counts again, otherwise it ends as above. A withdrawn record is overwritten, so it cannot count again.

**What it does not prove.** That anybody agreed to anything; that the reference is a real form or number; that the person who confirmed is allowed to; that the file is the participant's face or that it shows only the participant; that the licence class is true; that a change elsewhere in the file (one that keeps its size, its time and all ten sampled blocks) did not happen. GazeWake keeps a statement and notices some changes. It is not a consent record and must not be presented as one.

## 5. The eight cautions that travel with the numbers

They are the server's own words (`face.CAVEATS`), come with the status, are shown in the tab and **cannot be folded away**; a status that does not carry exactly these eight makes the tab show no numbers and refuse to confirm. The tab names a few more fixed notes: that GazeWake cannot check what is confirmed, what the fingerprint samples, that a re-encoded scene video is not caught, that a program cannot be stopped from reading other files, and (while the table of action-unit names is unreviewed) that a person who knows the coding system has to check it.

1. **`movement_only`.** The results are estimates of facial movement, not feelings. A person's inner state is often not shown on the face, and the same movement can go with very different ones.
2. **`estimates`.** A computer program estimated these numbers from video. They are guesses about facial movement, not measurements of muscles, and different programs give different numbers for the same video. Values are 200 ms averages, so a very short movement may be lost.
3. **`unchecked_here`.** Nobody has checked this program against people who rate faces by hand, on recordings like yours. Treat the lines as a first look at the data, not as a finding.
4. **`conditions`.** The estimates may be worse when the head turns or moves, when glasses, a hand, hair, a mask or shadows cover the face, in strong sun or low light, with a small or blurry picture, and for some faces more than for others.
5. **`scale`.** Each number has the scale of the program that made it (for example 0 to 5 for a strength, or 0 or 1 for present or not). Do not compare numbers between programs or between people. A face at rest may already score above zero.
6. **`gaps`.** A gap in a line is a moment with no usable value: no face was found, the program was less than half sure of it (a limit that GazeWake chose: 0.5), no frame fell into the step, or a value could not be used. A still face is not the same as a gap, and gaps are not filled in.
7. **`clock`.** The face camera has its own clock. GazeWake placed its start at the start of the recording, but the real difference is not known. Shift it in the Alignment tab only if you know a moment that is visible in both.
8. **`privacy`.** A face recording and the numbers made from it are personal data. The recording may also contain other people's faces. Keep both with the study's data and share them only as far as the person agreed.

Labels, units, descriptions and the headers of the downloaded file all say *estimated* (for example `AU12 lip corner puller (estimated strength)`, unit `estimated strength (scale 0 to 5)`, file header `face_au12_r_est [estimated strength (scale 0 to 5)]`).

## 6. A table of numbers (the import)

GazeWake reads a table by the **names** of its columns, and keeps **only** these:
- **The time**: `timestamp` (seconds), or `t_ms` and similar names (milliseconds). Several spellings are known (`time_s`, `timestamp_ms`, `time_ms` ...). A table with frame numbers but no time column is refused, because GazeWake has no frame rate for a table.
- **Whether a face was found**: `success`, `found`, `face_found`, `detected`. A table without such a column counts every line as found (a note says so).
- **The confidence**: `confidence`, `conf`, `face_confidence`. A table without one counts every line as fully confident (a note says so).
- **`AU<nn>_r`** (strength; action units 1 to 46; capitals and an underscore after the letters do not matter) and **`AU<nn>_c`** (present or not, 0 or 1). Each keeps **its own scale and unit**: a strength is on the scale of the program (0 to 5 for a table, unless a program's description says otherwise), a presence is 0 or 1, and the value of a step is the share of its usable lines in which the action unit was found. An OpenFace-like header whose set of action units differs from any list still parses.

**Everything else is dropped, and its name is not kept.** The notes only count the columns that were left out ("3 columns that GazeWake does not know were left out"). **A column that holds positions or directions of the face (outline points, gaze, head pose, boxes, angles) is never read, never converted and never kept**: the kept columns are picked by their **number** in the header, and every other cell of every line is skipped. A name that is repeated is left out. No text cell reaches a track. A table that has a `face_id` column (or `faceid`) whose value is **not the same on every line** (more than one face) is **refused**: GazeWake cannot tell which one is the participant's.

**The steps.** The time of a line is cut into steps of **200 ms** (half open). A line is **usable** when a face was found **and** its confidence is at least **0.5** (GazeWake's own limit, said in the caution *gaps*). The value of a step is the **mean of its usable lines**. **A step without a usable line is a gap, never 0 and never filled in.** A second line, `face_usable_est`, holds the share of the lines of each step that were usable: 0.0 when a step has lines and none is usable, a gap when it has no line at all. A value that is not a number is a gap; a value up to 2 % of the width of its scale beyond an end is moved to that end; a value further out is a gap. Values are rounded to three decimals after that. Times are kept as whole microseconds, so a time such as 0.6 s sits exactly on a step edge. A line whose time is missing, not a number, out of range or **earlier than the line before** is not used (more than 100 of them stops the reading). Notes say when the units were **assumed** (seconds and a strength from 0 to 5: GazeWake cannot check this, and a table in other units gives wrong lines), when more than half of the steps hold no line (the lines come too seldom, or the unit of the time was read wrongly), when lines share a time, when the frame rate is not constant, and how many cells could not be read.

**A tiny example, made up** (the first column is in seconds):

```
timestamp,confidence,success,AU12_r,AU12_c
0.0,0.9,1,0.2,0
0.1,0.9,1,0.4,1
0.2,0.9,1,1.0,1
0.3,0.9,1,2.0,1
0.4,0.3,1,3.0,1
0.5,0.9,0,4.0,1
0.6,0.9,1,1.5,1
0.7,0.9,1,2.5,0
```

Four steps come out. `face_au12_r_est`: 0.3, 1.5, a gap, 2.0 (the mean of 0.2 and 0.4; of 1.0 and 2.0; the third step has two lines and **neither is usable**, the first because the confidence 0.3 is below 0.5, the second because no face was found; the mean of 1.5 and 2.5). `face_au12_c_est`: 0.5, 1.0, a gap, 0.5. `face_usable_est`: 1.0, 1.0, 0.0, 1.0. These are the numbers that the tests expect for exactly this table, worked out by hand.

## 7. A program: the line protocol

A program prints **one JSON object per line** to its standard output; GazeWake reads them strictly (`face.JsonlReader`). Lines:

```
{"type": "hello", "protocol": 1, "engine": "My made-up program", "version": "0.1"}
{"type": "header", "columns": ["AU01_r", "AU12_r", "AU12_c"]}
{"type": "row", "r": [0, 1, 0.93, 0.1, 0.4, 1]}
{"type": "progress", "done": 0.5}
{"type": "done", "frames": 1}
```

- `hello` is optional and comes first. `header` comes once, before the first row, and lists at most 40 names, each exactly `AU<nn>_r` or `AU<nn>_c` (a name that is not an action unit from 1 to 46, or that is repeated, is left out with a note; a header with none that is read is refused). A `row` is `[t_ms, found, confidence, v1 ...]`: the time in milliseconds (a finite number from 0 to just below 40,000 seconds, **not earlier than the row before**), `found` 0 or 1, the confidence (a number or `null`), and exactly one number or `null` for each column of the header. **Text, booleans and anything else make the line invalid.** A value that is not finite or is more than 2 % outside its scale becomes a gap. `progress` is a number from 0 to 1. `error` has a `message`. `done` has the number of frames, and **nothing may follow it**. No other key, no repeated key, and no `NaN` or `Infinity` word is allowed.
- **No string cell reaches a track.** Text is read only as `type`, `engine`, `version` and `message` and as the whitelisted column names.
- **Limits** (section 12): a line above 8,192 bytes stops the run at once (also when its end has not arrived); more than 100 invalid lines, more than 256 MiB of output (blank lines count), more than 1,500,000 rows or a time that goes back stop it too. An `error` line **counts as an error of the program** whatever its length: the run ends, **nothing is kept**, and the tab shows *The program says* followed by the words, cleaned of control characters, cut to 200 characters and shown **as text only**.
- **How a run ends.** *Done*: every line followed the format, the program said `done` and **ended by itself with exit code 0**, and the files are still the ones that were confirmed; only then is a result kept. *Failed*: a silence longer than `idle_s`, a run longer than `timeout_s`, a crash or a non-zero exit before `done`, a program that stays more than 30 s after `done`, a non-zero exit after `done`, bad lines, an `error` line, or a program that cannot be started. *Cancelled*: the whole process tree was stopped. After a failure or a cancel nothing is saved and nothing of the run is left.

## 8. Starting a program: what GazeWake does, and what it cannot do

**What GazeWake does** (`gazewake/face_engine.py`, the only face module that may start a program or use `ctypes`): it judges the description again; takes the one place for a job; opens the face file and fingerprints it; asks the scene-video check once more; opens the program's files and works out their stamp; asks the gate; then starts the program with
- **no shell** (the command is a list; `.bat`, `.cmd`, `.ps1` and `.lnk` are refused),
- **no standard input**,
- **the folder of the program as its working folder**,
- **standard error thrown away** and **no window**,
- an **environment allowlist**: `SYSTEMROOT`, `WINDIR`, `PATH`, `TEMP`, `TMP`, `USERPROFILE`, `LOCALAPPDATA`, `APPDATA`, `CUDA_PATH`, `NUMBER_OF_PROCESSORS`, `PROCESSOR_ARCHITECTURE`, plus `PYTHONUTF8=1` and `PYTHONDONTWRITEBYTECODE=1`: **no `GAZEWAKE_*` variable and no other `PYTHON*` variable** (a test starts a program that reports its environment and looks),
- **one path**: the face file, in place of `{video}`,
- a **scratch folder** (`face_tmp\<random>` below the notes folder) given to it as its `TEMP` and `TMP`, removed when the run ends,
- a **Windows job object** (`ctypes`, kill on close) and, as the fallback that is the real guarantee, **`taskkill /T /F`** on the program's process,
- an **idle timeout** (counted from the last valid line), a **total timeout**, a **cancel**, and **a cap on the size of the output**.

Everything it reads back goes through the strict line reader of section 7. **Only one job runs at a time for the whole program**, and a job is a thread that is published only after it has started.

**What GazeWake cannot do.**
- **It cannot sandbox the program.** The program runs with the rights of the user. It can **read any file the user can read** (the scene video, the other recordings, the notes), **write where the user can write**, and **use the network**. The allowlist, the working folder and the missing standard input are courtesies and hygiene, **not** a boundary. GazeWake does not give the program the scene video and refuses a face file that is a copy of it, but it cannot stop the program from opening the scene video itself. **If a program is ever installed, treat it as code that you run on this PC: use only one whose source and licence you have checked, and consider a firewall rule that blocks it.**
- **The job object is assigned after the program has started.** A process that the program makes in its first milliseconds is therefore not in the job. `taskkill /T /F` walks the children from the program's process id and is the real guarantee **while the program lives**; when the program has already ended, `taskkill` finds nothing and only the job can still catch a process it left behind. A program that escapes both (a service that it installs, a process it detaches from its parent) is out of reach.
- **It cannot hide every path in a program's words.** Before the program's error words are shown, the known paths (the face file, the folders) are replaced by `(hidden)`, **on a best-effort basis**: a program can spell a path in a way that GazeWake does not know.
- **A changed program file that the command does not name** (a library the program loads by itself) is not seen by the stamp (section 4).
- **Two copies of GazeWake that share a notes folder** could end each other's job: every job sweeps `face_tmp` at its start. GazeWake refuses to start a second copy on the same notes folder, but where a folder does not support that lock, this can happen; it fails closed (the job fails and keeps nothing).

## 9. What is stored where, and how to forget

| Where | What | When |
|---|---|---|
| `<notes folder>\face_<key>.json` | the **operator confirmation** (the text version and its hash, the date and time, the **reference the operator typed**, the recording key, the fingerprint of the face file, for a program the hash of its description with the size and time of its files and its declared licence class) and a short record of the result (the kind of file, the program's name, version and declared licence, when it was saved) | after a confirmation |
| `<notes folder>\face_<key>_<fp8>.json` | the **numbers** (for every 0.2 s a time and one value per line, with scales; no name, no path, no picture); `<fp8>` is eight hex characters of the file's fingerprint | after a finished reading |
| `<notes folder>\face_tmp\<random>\` | the scratch folder of an installed program, which it is told to use as its `TEMP`; removed at the end of the run, and whatever a killed program left is **swept at the start of the next job** | **only while a program runs** (a table needs none) |
| the Downloads folder of the browser | `face_estimates.csv`, after the operator presses *Download face estimates (CSV)* | on request |
| `<notes folder>\alignment_<key>.json` | the **shift in seconds** of the source `face camera` that the operator set in the Alignment tab | when the operator shifts it |
| memory | the lines in the session (restricted), the gate's memory of voided records, the outcome of the last jobs | until the program closes |

The notes folder is `%LOCALAPPDATA%\GazeWake\annotations` (or the folder given with `--annotations-dir`). Files are written like every store of this program: **atomically, with a revision, with a 409 for a save based on an older revision and for the same revision with other content, and a damaged file is set aside as `.bad`**. The `<key>` is 16 hex characters made from the recording's id, never a name. No answer, note, file, log or CSV holds a path, a file name (a canary name is looked for in all of them), the name of a program's folder, a temporary path, a recording id or the secret address.

**Forget.** *Withdraw the confirmation and delete the saved numbers* (revoke) and *Delete face results and my confirmation* (forget, with a question first) do the same thing: stop a running job (it keeps nothing; the call waits a little for it to end), withdraw the confirmation, **delete every file whose name starts with `face_<key>`** (results of other files, set-aside files and leftovers included) and take the lines out of the session. Forget while a job runs is safe. Both are **idempotent**. **They leave two things:** the **face shift** in `alignment_<key>.json` (a number about time, not face data; the question says so, and it is used again if numbers are attached again; whether Delete should clear it is an owner decision), and **the face file itself and the scene video**, which GazeWake never touches. If a saved file **cannot be deleted** (a scanner or a backup program holds it), GazeWake tries four times, then overwrites it with an empty document so that it cannot be taken for a valid record after a restart, answers **409 `delete_failed`** with a plain sentence, and keeps saying so in the status until a later delete works (if it can be neither deleted nor overwritten, the old record can survive a restart: section 11). The page never hears "deleted" of data that are still on the disk.

## 10. The lines on the timeline

- **Track ids:** `face_au<nn>_<r|c>_est` for each action-unit column and `face_usable_est`; **source `face camera`**; group **Face camera (estimated)**; every label, unit and header carries *estimated*.
- **They are not ticked** in the list of signals by default, and a tick remembered from another recording is not applied to them. They appear in the list **after the page is loaded again**; the tab says so and has a button, *Show them now (reloads this page)*, which gives itself back after a few seconds if the browser's question "Leave this page?" is answered with Stay. After you close GazeWake and start it again, *Show saved estimates* brings the saved numbers back (if the confirmation still counts).
- **They are restricted** (`Track.restricted = True`): served to the page so that it can draw them, but **never part of the Metrics numbers, `segments.csv`, the comparison page, the Statistics and export tables, or `table.csv` (Save table)**. This is pinned by tests. The only way the numbers leave is *Download face estimates (CSV)*: UTF-8 with a byte-order mark, CRLF, one row per 0.2 s, the first column named `time_ms [start of each 0.2 second step; each value is the mean of the usable frames of its step]` (the shift of the Alignment tab applied), a local time, one column per line (an empty cell is a gap), and **on every row** the name, version and declared licence of the program (or *Numbers read from a table that another program wrote. GazeWake does not know which program.*) and a caution. Text cells are guarded against spreadsheet formulas. It needs a matching confirmation (412 otherwise). **It holds the times of the walk and numbers derived from a person's face recording: move it out of Downloads (which may be copied to a cloud) into the protected project folder and delete the download.**
- **A derived note** ("Face analysis was switched on for a separate face recording. The operator confirmed on <date> that the person agreed ...") is part of the session's notes **while the lines are there** and goes away with them.
- **The face camera has its own clock.** GazeWake places the start of the face file at the start of the recording (time 0) and says that the real difference is not known. The source `face camera` is **not an eye clock**: it is shifted in the Alignment tab (a row *Face camera (estimated)*), like the wristband. A shift saved **before** the lines were attached waits and is applied when they come, in the same step. The tab never applies a shift by itself.
- **When the lines go** (a withdrawal, a delete, a void in another window) the tab tells the page once, so that the list of signals is emptied. A page that still lists them says so plainly ("stays empty until this page is loaded again").

## 11. What the fingerprint, the checks and the gate can and cannot see

Written down so that nobody believes more of the add-on than it does.
- **The fingerprint** samples the size, the time and **ten blocks of 4,096 bytes** (the start, the end and eight inside). A change anywhere else that keeps all of them is **not seen**. The tab says what is sampled.
- **The void is lazy** (section 4). Until the next contact with a face route, lines attached under an old confirmation are still served by the ordinary routes.
- **The scene-video exclusion** is exact for a byte-identical copy and blind to a re-encoded one (section 3), covers 200 recordings, and has no fingerprint for an entry whose video cannot be read as a stored member of its zip.
- **The program stamp** covers the description and the files that the command names. A command that names none of them binds only the description, and the tab says so.
- **The size cap of a table** (200 MiB of characters) **counts columns that are not read**; a long table with many landmark columns can be refused although its AU columns are small. The refusal tells the person to write the table again with only the time and the AU columns.
- **The units of a table are assumed** (seconds; strength 0 to 5). GazeWake cannot check them.
- **The confidence limit (0.5), the step (0.2 s) and the 2 % tolerance** were chosen at the desk. Nobody has calibrated them.
- **A program's error words** are hidden of known paths only on a best-effort basis (section 8).
- **A saved file that another program holds** (a scanner, a backup tool): GazeWake tries to delete it four times, then overwrites it with an empty document (a restart then finds it set aside or void, never valid) and answers `delete_failed`. **If it can be neither deleted nor overwritten, the old record can survive a restart**; the answer says so, the status keeps the notice until a later delete works, and the fix is to close the other program and delete again.

## 12. Limits

All numbers are read from the code (`face.limits()` and the constants of `face_io.py` and `face_engine.py`); they are guards against absurd input, not promises that anything works at that size.

| What | Limit |
|---|---|
| step of every line | 200 ms, half open (a line at exactly 200 ms belongs to the second step) |
| a line is usable | a face was found and the confidence is at least 0.5 (exactly 0.5 counts; the number is GazeWake's own) |
| a value beyond the end of its scale | up to 2 % of the width of the scale it is moved to the end, further out it is a gap |
| steps of one line | 200,000 (11.1 hours); a time of 40,000 s or more is not a line |
| columns kept | 40 (a table with more keeps the first ones with a note; a program that announces more is refused) |
| cells of the header of a table | 2,000 |
| size of a table that is read | 200 MiB of characters (**columns that are not read count too**) |
| one line of a table | 100,000 characters |
| lines of numbers | 1,500,000 |
| lines that do not fit the agreed format | more than 100 stops the reading |
| one line of a program's output | 8,192 bytes |
| all the output of a program | 256 MiB (blank lines too) |
| the words of a program's error line | cut to 200 characters, shown as text only, after *The program says* |
| a saved result | 40 MiB |
| the reference of the confirmation | 3 to 80 characters, letters, digits, spaces and `- _ . / # :`, at least one digit |
| the description of a program | at most 16 KiB; name 80, version 40, licence 200 characters; at most 32 pieces of command of 260 characters |
| silence of a program | `idle_s` more than 0 and at most 600 s (default 180); `timeout_s` at most 43,200 s (default 14,400) |
| after it said it was done | a program may stay at most 30 s; then it is stopped and the run fails |
| the folder `face_camera` | at most 2,000 entries are looked at and 24 candidates described; more is "unreadable" |
| programs | at most 8 folders in `face_engines` are listed |
| the scene-video check | the first 200 recordings of the library, and at most 8 stored `.mp4` members of each zip |
| the fingerprint | the size, the saved time and 10 blocks of 4,096 bytes (40,960 bytes in all) |
| one job | at a time, for the whole program |
| lines that one call of `add_tracks` may add | 100 tracks of at most 1,000,000 values each |

## 13. What the tests prove, and what they do not

**What they are.** All data are made up. The tables are written by a test helper (`tests/face_oracle.py`, which imports nothing from `gazewake`, with a canary number in every column of positions); the "recordings that a program has to read" are random bytes with a video name; the engine is `tests/fake_face_engine.py`, a small script with **15 modes** (`ok`, `crash`, `garbage`, `flood`, `leak` with an extra key, `badrange`, `hang`, `noexit`, `grandchild`, `slow`, `empty`, `decreasing`, `strings`, `huge`, `error`) that the real runner starts as a real child process. Expectations are worked out by hand or come from independent oracles; randomness is seeded; there are no sleeps and no absolute timing threshold (events and a monotonic clock); the central checks are also run on **mutated copies** of the code, each of which must fail, with the number of anchors asserted so that a stale anchor cannot count as caught.
**The files and their counts in the docs stage (Python 3.14 and 3.11, the same on both):** `tests/test_face.py` (47), `tests/test_face_io.py` (22), `tests/test_face_engine.py` (49), `tests/test_face_routes.py` (30), `tests/test_face_dormant.py` (50), `tests/test_face_optin.py` (49), `tests/test_face_js_guard.py` (46), `tests/test_session_tracks.py` (67): **360 tests, all passing**; with the helpers `tests/face_oracle.py`, `tests/contract_face.py`, `tests/face_io_world.py` and `tests/fake_face_engine.py`. The slowest are the runner against the real child process (about 5 to 8 minutes) and the snapshot of the session (about 6 to 8 minutes), because their mutated copies run the checks again; the times are one measurement on one PC and promise nothing.

**What they prove.** That the code does what its text says on made-up input: the parser keeps exactly the columns it should and never a column of positions (the canary numbers never appear anywhere); the Binner's hand-computed steps; that a step of unusable frames is a gap, never 0; that nothing is read, parsed or started before a matching confirmation (counters); that a swapped file, a changed description or program, a changed text and a withdrawal each void it and take the lines out of the session; that a copy of a scene video and a library zip path are refused at the listing, the confirmation and the start; that every refusal is 400, 409, 412 or 413 with a plain sentence and never 403 or 404; that no canary name, path, key or token appears in any answer, note, CSV or log; that with the switch off nothing is imported, listed, started or written and every older route answers byte for byte as before; that the snapshot of the session is consistent while lines are added and removed (a concurrency test) and that a restricted line is in no table; that the real runner starts a real child with the allowlisted environment, stops it and its grandchild on cancel (a polled check that no process is left), and keeps nothing after a failure; that the page makes no request of its own, builds no markup from text and has no picture element; and that the wording lint passes the words that it should and fails the ones that it should, tested both ways.

**What they do not prove.** Anything about a **real** face recording or a **real** engine. That a real program's output looks like the line format (it was written from a plan). That the numbers mean anything, or that the thresholds are good. That the names of the action units are right. That the Job Object or `taskkill` catch what a real, badly behaved program does. That GazeWake is safe against a program that wants to read other files or use the network (it is not). That a real person who rates faces would agree with a single line. That the operator told the truth. **The browser self-test** (`tools/selftest_face.py`, Edge, a made-up clip; software drawing, so no absolute timing threshold) checks the page and 16 stories against the real program; the fix stage reported **66 page cases in each of light, dark and forced colours and 16 of 16 stories, and `tools/e2e.py --gpu` 32 of 32**; **the docs stage did not run any browser test.** The tests run on Python 3.11 and 3.14.

## 14. Before any real use

None of this is for the code to settle.
1. **A written approval** and the **data-protection answer on the algorithmic analysis of faces** (and whether numbers derived from a face are personal data of a special kind): the owner and the data-protection contact decide; the consent scope of the study that uses the program decides (`docs/DATA_POLICY.md`). The confirmation text must be approved by both. **Until this exists the add-on stays off for real participants.**
2. **Was a face camera recorded at all?** With which device, in which format? Nobody has said. Without one the add-on has no input.
3. **Which engine, if any?** GazeWake ships none. If one is wanted: who writes the adapter (it lives **outside** this repository and contains no engine code), who checks the **licence class** (research-only programs are never bundled, imported or ported), whether the PC gets a firewall rule that blocks the program, and who owns the risk of a program that GazeWake cannot sandbox.
4. **One real recording, once, by a person who rates faces:** a volunteer who agreed, a short file; do the lines match what the person sees? Until then every number is a guess, including the limits of section 12 and the table of action-unit names (**which must be reviewed by a person who knows the coding system**).
5. **The clock of a real face camera**, measured with one event that both devices recorded.
6. **The reworded sentences** in the guides, the README, the demo checklist and the architecture note (listed in `docs/ROADMAP.md`, Milestone 15) and **the confirmation text**: approved by the owner.
7. **Owner decisions** that the build left open: whether the ordinary data routes should notice a swapped file at once (the lazy void); the number of the cap on a table and the 200-recording cap of the scene-video check; whether Delete clears the face shift; whether Withdraw stays one click; starting GazeWake without a recording.
8. **Other people's faces.** The recording may show people who agreed to nothing; GazeWake cannot tell whose face a program looked at. Decide with the data-protection contact.
9. **Who installs a program and who writes `features.txt`:** only the owner of the PC.

## 15. A first check on your own PC (made-up files only; about thirty minutes)

Never use a real participant's file for this. Part L of the owner's demo script (not in this repository) has the same steps as a yes/no list.
1. **Off.** Start GazeWake with no `features.txt` that names `face`. Open any recording and press **M**: there should be no tab *Face*. Make a folder `face_camera` next to the recording's zip, with the made-up table of section 6 in it (save it as `table.csv`): nothing should change, and no new file or folder should appear anywhere.
2. **On.** Close GazeWake. Put the word `face` into `features.txt`. Start GazeWake with the recording. *Face* should be the last tab (the eleventh when every optional part is on). The banner *Experimental, not validated on real recordings* is there and has no close button, the confirmation text is shown word for word, the eight cautions are there and cannot be folded away, and *Confirm* is off.
3. Type a made-up reference (for example `Form 12`), tick the boxes, press **Confirm**, then **Read the numbers**. The summary should list three lines: `face_au12_r_est` with **3** steps with a number and **1** without (lowest 0.3, average 1.267, highest 2.0), `face_au12_c_est` with 3 and 1 (0.5, 0.667, 1.0), and `face_usable_est` with 4 and 0 (0.0, 0.75, 1.0).
4. Press **Show them now (reloads this page)**. The list of signals should show *Face camera (estimated)* with the lines **unticked**; tick one and it is drawn, with a gap where the third step is. Open the Metrics tab and press *Download segments (CSV)*, and *Save table*: **no face column** may be in either.
5. Press **Download face estimates (CSV)**. Open it: the first column header says what the time and a value are; every row has the program note (*Numbers read from a table that another program wrote ...*) and the caution. Move it out of Downloads and delete it.
6. Replace `table.csv` by another table (change one number) and open the tab again: it should say that the file is not the one that was confirmed, ask for a new confirmation, and show no numbers; the lines should be gone from the list of signals.
7. Put a second `.csv` file in the folder: the tab should say to keep only one. Take it out again. Put a zip file there instead of the table: it should be refused. If you have a made-up recording whose zip holds a video, copy that video into `face_camera` instead of the table: it should be refused as the scene video.
8. Confirm and read again, then press **Delete face results and my confirmation** and answer *Yes, delete them*. Look in `%LOCALAPPDATA%\GazeWake\annotations`: no file that starts with `face_` may be left. A shift you may have set for the face camera is still in `alignment_*.json`.
9. Clean up: delete the table, the `face_camera` folder, any download and, if you do not want the tab, `features.txt`.

For the program side there is **no real check**: no real program exists. The only thing that can be exercised is the runner against the test program, with `python -I -B -X utf8 tools/run_tests.py face_engine face_optin`.

## 16. Not done (on purpose or not yet)

- **Any real face recording, engine, output or approval, and any claim on one.**
- **Any emotion, personality, identity or recognition output; any mapping from action units to emotions; a face-pattern score.** Not built, and refused by the lint.
- **Any bundled engine, model, weights or face media; an adapter for a named engine.**
- **A reviewed table of action-unit names, a calibration of the thresholds, a measured clock offset, a check by a person who rates faces.**
- **A freshness check in the ordinary data routes** (the void is lazy); **clearing the face shift on Delete**; a different number for the 200 MiB cap on a table and for the 200-recording scene-video check.
- **A picture, a video or a frame of the face in the tab.** On purpose.
- **Starting GazeWake without a recording.** Needs a change in `cli.py` and the owner's approval.
- **A sandbox for an engine program.** GazeWake cannot build one with the standard library; the honest answer is in section 8.
