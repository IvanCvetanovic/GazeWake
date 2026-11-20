<div align="center">

<img src="assets/logo.svg" width="128" alt="GazeWake logo: a gaze ring leaving a curved, fading wake">

# GazeWake

**A free viewer for recorded walks: eye-tracker video with the gaze point, a map and your signals, on your own Windows PC.**

<a href="#install-and-start" title="Install Python, start GazeWake, open your recording"><img alt="Get started: install and run" height="56" src="https://img.shields.io/badge/Get%20started-Install%20and%20run-C8500F?style=for-the-badge&labelColor=21406B&logo=python&logoColor=white"></a>&nbsp;&nbsp;<a href="docs/USER_GUIDE.md" title="How to use GazeWake"><img alt="Documentation: the user guide" height="56" src="https://img.shields.io/badge/Documentation-User%20guide-12808B?style=for-the-badge&labelColor=21406B&logo=readthedocs&logoColor=white"></a>

<a href="../../issues/new/choose" title="Open an issue: the template asks for what a fix needs. Never attach a recording."><img alt="Report a problem" height="56" src="https://img.shields.io/badge/Report%20a-Problem-FFB066?style=for-the-badge&labelColor=21406B&logo=github&logoColor=white"></a>&nbsp;&nbsp;<a href="https://paypal.me/IvanCvetanovic" title="Optional: GazeWake is free"><img alt="Donate with PayPal (optional, GazeWake is free)" height="56" src="https://img.shields.io/badge/Donate%20with-PayPal-0070BA?style=for-the-badge&labelColor=21406B&logo=paypal&logoColor=white"></a>

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-C8500F?labelColor=21406B)](LICENSE) ![Python 3.11 or newer](https://img.shields.io/badge/python-3.11%2B-12808B?labelColor=21406B&logo=python&logoColor=white) ![Windows 11](https://img.shields.io/badge/platform-Windows%2011-12808B?labelColor=21406B) ![Required dependencies: none, the Python standard library only](https://img.shields.io/badge/required%20dependencies-none%20%28standard%20library%29-12808B?labelColor=21406B)

</div>

GazeWake was built for a research group that records walks (eye tracker, wristband, phone GPS, air sensors) and is meant to be useful for similar studies. It is free and licensed under the [MIT licence](LICENSE).

<p align="center">
  <a href="assets/screenshots/viewer.png" title="Open the full-size picture"><img src="assets/screenshots/viewer.png" width="900" alt="The GazeWake viewer showing made-up demo data: a drawn street scene with a circle where the person looked, a map of a looped walking route, lines for air temperature and heart rate under the video, lanes for fixations, saccades and blinks, and two notes on the timeline."></a>
</p>

## Contents

- [See it in action](#see-it-in-action)
- [How it fits together](#how-it-fits-together)
- [What it gives you](#what-it-gives-you)
- [Install and start](#install-and-start)
- [Privacy in plain words](#privacy-in-plain-words)
- [Status of each feature](#status-of-each-feature)
- [Documentation](#documentation)
- [Running the tests](#running-the-tests)
- [Contributing and security](#contributing-and-security)
- [Support](#support)
- [Credits](#credits)
- [Licence](#licence)

## See it in action

All screenshots show made-up demo data (no real recording, person or place).

<table>
  <tr>
    <td align="center" valign="top">
      <a href="assets/screenshots/metrics.png" title="Open the full-size picture"><img src="assets/screenshots/metrics.png" width="440" alt="The Metrics tab of the analysis panel: a list of stretches to look at (the walk, the whole recording and two notes) and a table of eye-movement numbers for the chosen stretch, such as fixations, saccades, blinks and pupil size."></a><br>
      <b>Metrics</b><br>
      Pick the walk, the whole recording or one of your own notes, and read the eye-movement numbers for that stretch.
    </td>
    <td align="center" valign="top">
      <a href="assets/screenshots/gaze-heatmap.png" title="Open the full-size picture"><img src="assets/screenshots/gaze-heatmap.png" width="440" alt="The Gaze tab: a heat map of where the eyes went in the camera's field of view, with dots for the fixations, next to the video, the map and the timeline."></a><br>
      <b>Gaze heat map</b><br>
      Where the eyes went in the camera's field of view, with the fixations as dots. The camera turns with the head, so this is not a position on the street.
    </td>
  </tr>
  <tr>
    <td align="center" valign="top">
      <a href="assets/screenshots/areas.png" title="Open the full-size picture"><img src="assets/screenshots/areas.png" width="440" alt="The Areas tab: an area outlined on the video around a shop window, and a table of numbers for it, such as the time it was in view and the gaze points and fixations inside it."></a><br>
      <b>Areas of interest</b><br>
      Outline an area on the video; GazeWake counts the gaze points and fixations inside it. The counts rest on a match of gaze to picture that nobody has checked on a real recording yet.
    </td>
    <td align="center" valign="top">
      <a href="assets/screenshots/statistics.png" title="Open the full-size picture"><img src="assets/screenshots/statistics.png" width="440" alt="The Statistics tab: one table of descriptive eye and route numbers for the chosen stretch, with a note under it that says how missing values and quartiles are worked out."></a><br>
      <b>Statistics</b><br>
      One table of descriptive eye and route numbers for the stretch, with a note under it on how each kind of number is worked out.
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center" valign="top">
      <a href="assets/screenshots/compare.png" title="Open the full-size picture"><img src="assets/screenshots/compare.png" width="660" alt="The page that compares all walks: one map with the route of each of three walks, coloured by air temperature, and a table with one row per walk that shows duration, distance, speed, air temperature and fixations per minute."></a><br>
      <b>Compare all walks</b><br>
      Every walk on one map, coloured by a signal (here the air temperature), and a table with one row per walk that you can sort, with a link that opens the walk in the viewer.
    </td>
  </tr>
</table>

## How it fits together

<p align="center">
  <img src="assets/overview.svg" width="900" alt="Diagram: a recording zip is read by the GazeWake server on your own PC, which listens on 127.0.0.1 only; your browser shows the video with the gaze point, the map, lanes and analysis tabs; the four optional features are drawn as dashed boxes because they are off unless switched on.">
</p>

## What it gives you

GazeWake puts what a walking study recorded onto one shared timeline: the scene video of a Pupil Labs Neon eye tracker with the gaze point drawn on it, a map of the route, the signals recorded alongside, and your own notes. Only the eye tracker's own streams (video, gaze, events) share one exact clock; other devices are lined up only roughly, and the viewer shows a note about this for each track.

| Feature | What it gives you |
|---|---|
| **Scene video with gaze** | The scene video plays straight from the eye tracker's zip file (not unpacked), with a circle where the person looked. |
| **Map** | The walked route with a moving marker. It needs a GPS track, a database or a signals file that you supply. |
| **Signal lines** | Lines for the signals you supply, such as heart rate or air temperature. |
| **Eye-movement lanes** | Lanes for fixations, saccades and blinks. |
| **Notes and tables** | A lane for your own notes, and CSV files of the notes and of the per-minute table. |
| **Metrics** (analysis tools, key M) | Numbers for the walk or for any stretch you pick: eye movement, route, signals. |
| **Heat map** | Where the eyes went in the camera's field of view. |
| **Alignment** | A hand-made time alignment of the devices' clocks. |
| **Areas of interest** | Areas that you outline on the video; GazeWake counts the gaze points inside them. |
| **Clap** | Looks through the video's sound track for short, sharp sounds, by loudness only, to help line up another device. |
| **Statistics** | Descriptive numbers, a careful comparison of walks that shows no p-value, and tables for R, SPSS and Excel. |
| **Survey** | Questions that you write yourself, answered for a recording and kept on your PC. |
| **Compare all walks** | A page that compares all walks on one map. |
| **Parts that wait for files** | A second device's movement file, surface tables from the eye tracker's software, raw skin-conductance and beat files: nobody has shown such files yet. The parts show nothing until a file is there and were built on made-up files. |

One panel, the analysis tools, holds the tabs Metrics, Gaze (the heat map), Alignment, Areas, Statistics, Clap and Survey; it opens with a button or with the key M. The four optional features below add their own tabs to it when they are switched on.

**Four optional features are OFF unless the owner of the PC switches them on.** The switch is a file `features.txt` in `%LOCALAPPDATA%\GazeWake` (not in the program folder) or the environment variable `GAZEWAKE_FEATURES`, read once at the start. With the switch off, none of them has a route, a tab or a file.

| Optional feature | What it gives you |
|---|---|
| **Stimulus** | Shows texts, colours, pictures and videos in a window of its own and logs what the page's screen callbacks did. It does not measure when light left the screen. |
| **Live** | Shows and records the numbers that a sensor sends while GazeWake runs. |
| **Voice** | Three estimated numbers about the sound level and the pitch of one separately supplied audio file. Needs a text to be confirmed by the person at the PC, which GazeWake cannot check. |
| **Face** | Numbers that estimate facial movement from one separately supplied table, or from a program that the owner installed and that is handed a separately supplied face-camera video file. Needs the same confirmation. |

### What it does not do

- It uploads nothing and changes, copies and unpacks no recording.
- It includes no program that analyses faces. The scene video is not an input to the Face part: a byte-identical copy of it is refused, but a re-encoded copy is not recognised, and a program that the owner installs for the Face part is handed a face-camera video file and can read any file the user can read. It writes down no words and tells no people apart (no transcript, no speaker recognition) and makes no statement about how anybody feels.
- It is not a replacement for a commercial platform or for the manufacturer's own software, and it does not claim the same numbers.
- It runs on Windows 11 only. Nothing is done for macOS or Linux, and there is no installer.

## Install and start

1. **Install Python 3.11 or newer** from python.org (tick "Add python.exe to PATH"). Nothing else is needed: the program uses the Python standard library only. The optional Live part can use four packages that you install yourself, and the optional Face part can start a separate program that you install yourself; both are named in [THIRD_PARTY.md](THIRD_PARTY.md). The tests run on Python 3.11 and 3.14.
2. **Get the files** (on GitHub: *Code*, then *Download ZIP*, or `git clone`) and double-click **`Start_GazeWake.bat`**, or run `python run_gazewake.py`. A window opens and stays open while GazeWake runs, and your browser opens the viewer.
3. **Choose your recordings.** The first time, GazeWake asks for the folder with your recording zips and remembers it. Do not unpack the zips.

A browser is needed. The project's browser tests drive Microsoft Edge only. The map, heart rate, air temperature and similar signals need a GPS track, a database or a signals file that you supply; without them you still get the video, the gaze and the eye-movement lanes.

| Option | What it does |
|---|---|
| `--data-root "FOLDER"` | The folder with the recordings. |
| `--zip "FILE"` | One recording; may be repeated. |
| `--db "FILE"` | A sensor database in the layout the code expects. |
| `--gpx "FILE"` | A GPS track. |
| `--signals "FILE"` | A CSV file with extra signals. |
| `--choose-folder` | Ask for the data folder again and remember the new choice. |
| `--no-browser` | Do not open the browser by itself. |
| `--port NUMBER` | The first port to try. |
| `--tz ZONE` | The time zone for clock times. |
| `--annotations-dir FOLDER` | Where your notes are saved. |
| `--version`, `--doctor` | The version, and a check of the PC in plain words. |

To give GazeWake to somebody who only wants to use it, `python -I -B -X utf8 tools/make_release.py` builds a small zip (the program and three guides) in `dist/`. Links and pictures in this README that lead to files outside that zip work in the repository only.

### Try it without a recording

`python -I -B -X utf8 tools/make_synthetic_video.py --out "FOLDER/clip90.mp4" --seconds 90` records a made-up 90-second video with headless Microsoft Edge (it takes as long as the video), and `python -I -B -X utf8 tools/serve_mock.py --clip "FOLDER/clip90.mp4" --open` then shows a session of made-up data with that video in the viewer.

## Privacy in plain words

- **Local only.** The server listens on `127.0.0.1` only, every address contains a random secret that changes with each start, and nothing is uploaded. Your notes, time shifts, areas and answers are saved on your PC, by default in `%LOCALAPPDATA%\GazeWake`. Files that you download (CSV tables) go to your browser's download folder and can hold real times and heart rates: treat them as personal data.
- **What can leave the PC.** (1) The map background is **off** until you switch it on (the browser then remembers your choice); then your browser asks `tile.openstreetmap.org` for map pictures, so OpenStreetMap learns which area you look at. (2) The optional Live part, when switched on, opens connections of its own, at first only to devices that the owner configured on the local network (a host written as a name is looked up through the PC's name service; optional packages that the owner installs for it, which GazeWake does not ship, open their own sockets and may listen on the local network to find devices). (3) A program that the owner installs for the optional Face part is separate from GazeWake, which cannot stop it from reading other files or using the network.
- **Recordings are personal data.** They show the faces of passers-by, positions and heart rates. **They must never enter this repository**: not in code, tests, issues, pull requests, screenshots or notes (the pictures in this repository show made-up data only). Tests use made-up data only. `.gitignore` and a commit hook (`tools/check_staged.py`) block the obvious mistakes; switch the hook on once after cloning with `git config core.hooksPath .githooks`.
- **Consent is yours to settle.** GazeWake cannot check consent: the consent rules of your own study and the law that applies to you decide who may see or analyse a recording. See [docs/DATA_POLICY.md](docs/DATA_POLICY.md).

## Status of each feature

Everything was built and tested on made-up data and is not validated on real recordings. "Made-up data" means data written by the tests (generated tables, generated or byte-built video and sound, simulated streams, a fake program), with expectations worked out by hand or by an independent second implementation. No row below has been confirmed on a real recording: nobody has checked on a real recording that the gaze marks sit on the right things, and the numbers were not compared with the manufacturer's cloud software or with commercial analysis platforms. Do not rely on a number from GazeWake for a decision or a publication without checking it yourself.

Real eye-tracker exports were used only to read the file layout, the timing and a few aggregate counts (for example how large a share of the gaze rows carries a blink id), never their content. The documents quote those few aggregate numbers; no real recording, no picture from one and no data row of one is in this repository, and the screenshots in this README show made-up data only.

| Feature | Built and tested on | Still needs |
|---|---|---|
| Viewer: video from the zip, gaze point, map, signal lines, lanes, notes, CSV files | Made-up exports and a short generated video; Python tests and a browser run in Edge | A person to check on a real recording that the gaze marks sit on the right things; the real clocks of the devices have not been measured |
| Metrics, gaze heat map, route numbers | Made-up recordings; hand-computed expectations | A comparison with the manufacturer's cloud software or another trusted tool |
| Alignment (hand-made time shifts) | Made-up recordings | Real devices and a real event seen by two devices |
| Areas of interest | Made-up recordings and shapes | The same check of the gaze marks on a real recording; counts may be off by some distance until then |
| Clap tab (loud, sharp sounds in the video's sound track) | Made-up MP4 files and made-up loudness curves | A real recording with a real clap, listened to by a person |
| Statistics and export | Made-up walks; the tables have not been opened in Excel, and the R script and SPSS syntax have not been run in R or SPSS. No p-value is shown, on purpose | A person to open the files in the programs and say if they work |
| Survey tab | Made-up questionnaires and recordings | A real questionnaire, tried by a person; the files have not been opened in Excel, R or SPSS |
| Compare all walks | Made-up walks | Real walks |
| Parts that wait for files (movement file, surface tables, skin conductance and beat files) | Made-up files | A real file of each kind |
| Stimulus (optional) | Made-up studies; the page's callbacks, not the light of a real screen | A real screen measured with a light sensor; a person to try it |
| Live (optional) | Simulated streams and loopback sockets; every real source is marked *Unverified* | A real device |
| Voice (optional) | Made-up sound only | A real, agreed voice recording and a person to judge the numbers |
| Face (optional) | Made-up tables and a fake program | A real face recording, a real program of the owner's choice, and a written approval from the data-protection side of your study |
| Windows 11 and Edge | One development PC | Other PCs |

## Documentation

| Document | What it is for |
|---|---|
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | How to use GazeWake (in the release zip). |
| [docs/HAND_OVER.md](docs/HAND_OVER.md) | A guide for the first people who try GazeWake (in the release zip). |
| [docs/DATA_POLICY.md](docs/DATA_POLICY.md) | What GazeWake reads and writes, and the rules for personal data (in the release zip). |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/INTERFACES.md](docs/INTERFACES.md), [docs/FEATURES_SPEC.md](docs/FEATURES_SPEC.md), [docs/NEON_FORMAT.md](docs/NEON_FORMAT.md) | The design, the shapes of the data, what each feature is, and the layout of the eye-tracker export. |
| [docs/ROADMAP.md](docs/ROADMAP.md), [docs/CHANGELOG.md](docs/CHANGELOG.md) | What is done and what is open. |
| [THIRD_PARTY.md](THIRD_PARTY.md) | The one third-party library that is copied into the repository (Leaflet, BSD-2-Clause), with licence text and hashes. |

The `docs/` folder also holds a guide for each optional feature (repository only); [docs/README.md](docs/README.md) lists every document in one line each.

## Running the tests

```
python -I -B -X utf8 tools/run_tests.py            # every test file that needs no browser; takes a good while (some files run for minutes)
python -I -B -X utf8 tools/run_tests.py --browser  # also the tests that start Microsoft Edge (some need GAZEWAKE_TEST_CLIP, a made-up clip)
```

## Contributing and security

Read [CONTRIBUTING.md](CONTRIBUTING.md) first: test data must be made up, and you must never attach a recording or a screenshot of a real video to an issue or a pull request. Security problems go through the process in [SECURITY.md](SECURITY.md), not through a public issue. Everyone taking part is asked to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Support

GazeWake is free, has no ads and nothing in it is locked. If it saves you time and you would like to say thanks, a donation is welcome and entirely optional. It changes nothing about the program or the licence.

<div align="center">

<a href="https://paypal.me/IvanCvetanovic" title="Optional: GazeWake is free"><img alt="Donate with PayPal (optional, GazeWake is free)" height="56" src="https://img.shields.io/badge/Donate%20with-PayPal-0070BA?style=for-the-badge&labelColor=21406B&logo=paypal&logoColor=white"></a>

</div>

The *Sponsor* button on the repository page leads to the same address. Reports, questions and pull requests help just as much.

## Credits

- **Map.** [Leaflet](https://leafletjs.com) 1.9.4 (BSD-2-Clause) is copied into the repository, with its licence and hashes in [THIRD_PARTY.md](THIRD_PARTY.md). The optional map background shows pictures from OpenStreetMap, map data &copy; [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
- **Pupil Labs.** Pupil Labs and Neon are names of their owners, used to say which files GazeWake reads (the export of the Neon eye tracker).

## Licence

MIT (see [LICENSE](LICENSE)): free to use, copy, change and share, with no warranty and no liability of the author. The licence covers the **program code**. Recordings, databases and anything derived from them are personal data and are **not** covered; [docs/DATA_POLICY.md](docs/DATA_POLICY.md) still applies to them. The map library in `gazewake/web/vendor/leaflet/` keeps its own licence ([THIRD_PARTY.md](THIRD_PARTY.md)).
