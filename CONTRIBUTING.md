# Contributing to GazeWake

Thank you for looking. GazeWake has been built and tested on made-up data only (see the status table in [README.md](README.md)). Reports and changes are welcome, under three rules that come first.

## 1. Never attach or paste real data

GazeWake handles recordings of people: scene video with the faces of passers-by, GPS routes, heart rate, sound. These are personal data. Whatever enters a public repository, an issue, a pull request or a comment is practically impossible to remove again.

**Do not attach, paste, link or describe in detail, anywhere in this project (issues, pull requests, comments, commit messages, test files, documents):**

- a recording or an export of any kind (video, audio, zip files, GPS tracks, databases, spreadsheets, CSV exports of real data);
- a screenshot or a screen recording that shows real video, a real map of a real walk or real values;
- real identifiers (eye-tracker recording, section or wearer ids, participant codes of a study), real coordinates of a real walk, real file or folder names of a study, names of participants;
- a path from your own PC that contains your user name.

When you report a problem, **make it happen again on made-up data** (the tests and the tools build such data, see below) or describe it in words and numbers: sizes, counts, the error message with every name and path cut out. If you pasted real data by mistake, do not just delete it: tell the maintainers through the private route in [SECURITY.md](SECURITY.md) so that it can be removed properly.

## 2. Test data is made up

- Tests build their data when they run (tables, tiny videos, sounds, streams, fake programs). Do not commit a recording, a table of more than a few lines, or a picture (the one exception is a screenshot of made-up demo data that a maintainer has looked at and listed, see "Screenshots of the demo data" below).
- A value that merely **looks** like an identifier or a coordinate in a fixture can be marked with the word `synthetic-ok` on the same line, so that the data check lets it pass. Use the marker only for values you made up. Never use it to get a real value through.
- Do not work around the data check (no `git add -f`, no `--no-verify`).

## 3. Claim no more than was verified

GazeWake is used to look at data about people. Words matter:

- Say what was tested and on what: "tested on made-up data" is true, "works" is not enough. Never write that a feature works on a real recording, device or program unless somebody has shown it, and then say who, with what, and what was compared.
- Text that the program builds from data must not name an emotion, a feeling, a mood, stress, anxiety, arousal, lying or a diagnosis: GazeWake measures eyes, positions and sensors and cannot say how a person felt. `tests/contract.py` has a lint (`BANNED_WORDS`, `check_banned_words`) and a check for hedge words (`check_hedged`: "about", "estimated" ...) that the tests apply to the text of the features. Numbers that estimate something carry the word *estimated* in their name or label.
- Plain words and short sentences. The error messages of the program tell the person what to do.

## Setting up

You need Windows 11 and Python 3.11 or newer (the program and its tests run on 3.11 and 3.14). There is nothing to install: the program uses the Python standard library only (the one third-party library, Leaflet, is copied into `gazewake/web/vendor/`; see [THIRD_PARTY.md](THIRD_PARTY.md)).

**Switch on the data check once per clone:**

```
git config core.hooksPath .githooks
```

(or `python -I -B -X utf8 tools/check_staged.py --install-hook`). From then on `tools/check_staged.py` runs before every commit and refuses recordings, tables of numbers, binary files (except the listed screenshots below), user-folder paths, UUIDs, participant ids and similar. `python -I -B -X utf8 tools/check_staged.py --scan FOLDER` checks a folder without git. The hook can also read a private word list, `tools/local_blocklist.txt`, with names and places that must never be published; that file is never committed (the hook refuses to stage it) and you make it yourself on your own PC.

## Screenshots of the demo data

The README shows a few screenshots. Each one shows **made-up demo data only** (what the synthetic builders of `tests/` and `tools/` make, never a recording) and only the page, with no window frame, path or user name. A maintainer adds or changes them like this:

1. `python -I -B -X utf8 tools/make_screenshots.py` draws the pictures with headless Edge from made-up data, into a folder that git ignores.
2. **Look at every picture yourself.** No real name, place, path, user name or anything from a real recording may be in it. A hash only proves that a picture did not change after somebody looked at it; it does not prove that the picture is harmless.
3. `python -I -B -X utf8 tools/make_screenshots.py --publish` copies the pictures you looked at into `assets/screenshots/` and writes `assets/screenshots/MANIFEST.txt`: a text file with one line per picture, `<sha256 of the file>  <file name>  <width>x<height>  <bytes>`, under a header that says that each picture shows made-up demo data only, was made by that tool and was looked at by the maintainer. Commit the pictures and the manifest together.

The data check (`tools/check_staged.py`, rule 4) accepts a binary file in this one case only: a PNG that lies directly in `assets/screenshots/` (a plain name such as `main_view.png`, no subfolder), is at most 3000 pixels wide and high and at most 300 KB, holds picture data only (no text, comment or other metadata chunk, no chunk with more in it than its type holds, nothing after the end of the file), and whose sha256, size and dimensions are in the manifest **as the commit has it** (the staged version counts, never the file on your disk; with `--scan` the manifest inside the scanned folder counts). A picture that is not listed, was changed by one byte, lies in another folder, carries metadata, is any other kind of binary file, or is a symbolic link is refused. The release zip holds no picture. Please do not add a screenshot to an issue or a pull request, and never one of a real recording (rule 1).

## Running the tests

```
python -I -B -X utf8 tools/run_tests.py                 # every test file that needs no browser, each in its own process
python -I -B -X utf8 tools/run_tests.py annotations cli # only the files whose name contains one of these words
python -I -B -X utf8 tests/test_security.py             # one file
python -I -B -X utf8 tools/run_tests.py --browser       # also the tests that start Microsoft Edge
```

- The whole run without a browser takes a good while: some files run for minutes (`tests/test_face_engine.py` alone takes about five minutes). Use `--timeout SECONDS` if a slow PC needs more than the default 600 seconds per file.
- `--browser` needs Microsoft Edge and starts a headless Edge. Run only one browser suite at a time and keep enough free memory (a few GB). Some of them need a made-up video: set `GAZEWAKE_TEST_CLIP` to a clip made by `tools/make_synthetic_video.py` (keep that clip out of the repository; the commit hook refuses video files).
- Run the tests on Python 3.11 if you can, as well as on the newest Python you use: 3.11 is the oldest supported version.
- A GitHub Actions workflow (`.github/workflows/tests.yml`) runs the tests without a browser. It was written without ever being run: if it fails for a reason that has nothing to do with your change, please say so in the pull request.
- Write a test for what you change. A test that cannot fail proves nothing: take expectations from a hand calculation or from an independent second implementation (several features have a small "oracle" in `tests/`), and where it makes sense show that the check fails on a deliberately broken copy.

## How the code is organised

- **The standard-library rule.** Every program file (`gazewake/**/*.py` and `run_gazewake.py`) imports only the standard library and `gazewake` itself. `tests/test_stdlib_guard.py` reads the source with `ast` and fails on any other import. The one list of exceptions in that test is part of the review of a change; do not add a package without discussing it first, and do not add JavaScript libraries (the front end is plain JavaScript; no build step).
- **One module per feature.** A feature has its own pure-logic module, its own module of routes (`gazewake/api_<feature>.py`, registered with `@route` and listed in one line of `gazewake/features.py`), its own script and style sheet below `gazewake/web/` (a tab is one line in `js/features.js`), its own tests (`tests/test_<feature>*.py`), and a section in `docs/FEATURES_SPEC.md` and `docs/INTERFACES.md`. A feature does not need to edit `server.py`. `docs/ARCHITECTURE.md` and `docs/FEATURES_SPEC.md` (section 0) describe the extension points.
- **Optional features are dormant.** Anything that records, reads another kind of file, starts a program or opens a connection of its own sits behind the one switch of `gazewake/features.py` and must stay completely silent when it is off (no route, no tab, no file, no console line); a test must prove that (see `tests/test_*_dormant.py`).
- **Write routes** read the request body first (the Origin, content type and size checks happen there), refuse politely with a plain sentence, and never leak a path or an id.
- **The release zip** (`tools/make_release.py`) holds the program and three guides only. A new file type below `gazewake/` needs a decision in that script.

## Pull requests

- Keep a change small and say what it does and what you tested. The template asks the questions.
- Documents that ship in the release zip must not mention the guides that are for the repository only (`tests/test_release.py` checks it).
- Please leave the version number alone; the maintainers decide it.
- By contributing you agree that your contribution is licensed under the MIT licence of the project ([LICENSE](LICENSE)).

## Conduct and security

Please follow the [code of conduct](CODE_OF_CONDUCT.md). Report security problems privately, as [SECURITY.md](SECURITY.md) describes, and never in a public issue.
