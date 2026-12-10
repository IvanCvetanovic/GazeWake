# Contributing to GazeWake

Thank you for looking. GazeWake has been built and tested on made-up data only (see [docs/STATUS.md](docs/STATUS.md)). Reports and changes are welcome, under three rules that come first.

## 1. Never attach or paste real data

GazeWake handles recordings of people: scene video with the faces of passers-by, GPS routes, heart rate, sound. These are personal data. Whatever enters a public repository, an issue, a pull request or a comment is practically impossible to remove again.

**Do not attach, paste, link or describe in detail, anywhere in this project (issues, pull requests, comments, commit messages, test files, documents):**

- a recording or an export of any kind (video, audio, zip files, GPS tracks, databases, spreadsheets, CSV exports of real data);
- a screenshot or a screen recording that shows real video, a real map of a real walk or real values;
- real identifiers (eye-tracker recording, section or wearer ids, participant codes of a study), real coordinates of a real walk, real file or folder names of a study, names of participants;
- a path from your own PC that contains your user name.

When you report a problem, **make it happen again on made-up data** (the tests and the tools build such data, see below) or describe it in words and numbers: sizes, counts, the error message with every name and path cut out. If you pasted real data by mistake, do not just delete it: tell the maintainers through the private route in [SECURITY.md](SECURITY.md) so that it can be removed properly.

## 2. Test data is made up

- Tests build their data when they run (tables, tiny videos, sounds, streams, fake programs). Do not commit a recording, a table of more than a few lines, or a picture.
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

(or `python -I -B -X utf8 tools/check_staged.py --install-hook`). From then on `tools/check_staged.py` runs before every commit and refuses recordings, tables of numbers, binary files, user-folder paths, UUIDs, participant ids and similar. `python -I -B -X utf8 tools/check_staged.py --scan FOLDER` checks a folder without git. The hook can also read a private word list, `tools/local_blocklist.txt`, with names and places that must never be published; that file is never committed (the hook refuses to stage it) and you make it yourself on your own PC.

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
- A GitHub Actions workflow (`.github/workflows/tests.yml`) runs the tests without a browser. It first ran on 2026-12-10 (Python 3.11 and 3.15 on a hosted Windows machine, all test files passed that need no browser); the desktop app's Qt tests skip there because nothing installs PySide6. If it fails for a reason that has nothing to do with your change, please say so in the pull request.
- Write a test for what you change. A test that cannot fail proves nothing: take expectations from a hand calculation or from an independent second implementation (several features have a small "oracle" in `tests/`), and where it makes sense show that the check fails on a deliberately broken copy.

## Building the Windows app

The Windows installer (`GazeWake-<version>-Setup.exe`, see `docs/WINDOWS_APP.md`) is built by `tools/make_windows_app.py`. It is standard library only, and the program (`gazewake/`) never imports it or any tool it drives. Nothing here goes into git: the installer, the downloaded Python and every other binary stay in `dist/` and `assets/build/` (git ignores them, `.gitignore` also holds `*.exe`, `*.msi`, `*.dll`, `*.pyd`, `*.ico` and `*.cat`, and the commit hook refuses binary files). Do not add a binary file, a build script that fetches code at run time, a PyInstaller spec or an extra launcher: the app builds no program of its own, it ships the signed Python of python.org next to the unchanged program.

```
python -I -B -X utf8 tools/make_windows_app.py --plan          # what would go in and what is downloaded; changes nothing
python -I -B -X utf8 tools/make_windows_app.py --stage-only    # download, check and stage into dist/winapp-stage (no Inno Setup needed)
python -I -B -X utf8 tools/make_windows_app.py                 # the same, then compile dist/GazeWake-<version>-Setup.exe
python -I -B -X utf8 tools/verify_windows_app.py --installer dist/GazeWake-<version>-Setup.exe   # a silent install, run, close and uninstall in a scratch folder
```

- **Dev tools, all outside the program.** The build needs **Inno Setup 7.1.1** (`ISCC.exe`): it is looked for in `--iscc`, the environment variable `ISCC`, and the usual per-user and Program Files places, and it is never installed by the tool; if it is missing the tool prints where to get it, the SHA-256 to check, and a per-user install command. Windows PowerShell (signature check) and `msiexec` (unpack of the Tcl/Tk package) are built into Windows. The icon is read from `assets/build/favicon.ico`, which `tools/make_logo_images.py` makes from `assets/logo.svg` with Edge; the build never starts Edge. Free memory of at least 3 GB is checked first.
- **Pins.** Every download is pinned in one table in `tools/make_windows_app.py` (HTTPS address, size, SHA-256) and cached in `assets/build/winapp-cache/`. A new Python version, Tcl/Tk version or licence text is a change to that table, to the table of components and licences in the same file, and to `THIRD_PARTY.md`, reviewed by a person (`tests/test_windows_app.py` fails until they agree).
- **What stops the build:** a hash or size that differs, a program file (`.exe`, `.dll`, `.pyd`) without a valid signature by the Python Software Foundation or Microsoft, a binary without a licence entry, a file below `python/` that the pinned archives do not hold, a recording, database, table, sound or face file, `features.txt`, `live.json`, `engine.json` or a private word list in the stage, or a finding of the data check in a text file. A refused build writes nothing into `dist/`.
- **Signing.** Nothing is signed. `GAZEWAKE_SIGN_COMMAND` (or `--sign-command`) is only handed to Inno Setup, which runs it; the owner has to supply a certificate and a command, and this was never tried.
- **Tests.** `tests/test_windows_app.py` runs with the normal suite and needs no Inno Setup, no download and no Edge (a test that needs a tool skips itself when it is absent). `tools/verify_windows_app.py` is not a test file: it needs Windows and 3 GB of free memory, installs into a scratch folder, and records a block by Smart App Control as a result and never changes that setting itself. Do not switch Smart App Control off on a PC that is not yours; the 49 checks reported in `docs/STATUS.md` passed only with it switched off by hand on the development PC (with it on, that PC refused the installer), and a result must say which way it was run.

## How the code is organised

- **The standard-library rule.** Every program file (`gazewake/**/*.py` and `run_gazewake.py`) imports only the standard library and `gazewake` itself. `tests/test_stdlib_guard.py` reads the source with `ast` and fails on any other import. The one list of exceptions in that test is part of the review of a change; do not add a package without discussing it first, and do not add JavaScript libraries (the front end is plain JavaScript; no build step). The one place outside this rule is the experimental desktop app in `gazewake_qt/`: it needs PySide6 (and PyAV for its second video player, its benchmarks and part of its tests) in a virtual environment of its own, its pinned packages are for Python 3.14 (`gazewake_qt/requirements-qt.txt`), nothing under `gazewake/` imports it, `tests/test_stdlib_guard.py` does not read it, and it is not in the release zip or the installer. How to make that environment is in the section "Make the environment" of `gazewake_qt/README.txt`; the tests of its windows need PySide6.
- **One module per feature.** A feature has its own pure-logic module, its own module of routes (`gazewake/api_<feature>.py`, registered with `@route` and listed in one line of `gazewake/features.py`), its own script and style sheet below `gazewake/web/` (a tab is one line in `js/features.js`), its own tests (`tests/test_<feature>*.py`), and a section in `docs/FEATURES_SPEC.md` and `docs/INTERFACES.md`. A feature does not need to edit `server.py`. `docs/ARCHITECTURE.md` and `docs/FEATURES_SPEC.md` (section 0) describe the extension points.
- **Optional features are dormant.** Anything that records, reads another kind of file, starts a program or opens a connection of its own sits behind the one switch of `gazewake/features.py` and must stay completely silent when it is off (no route, no tab, no file, no console line); a test must prove that (see `tests/test_*_dormant.py`).
- **Write routes** read the request body first (the Origin, content type and size checks happen there), refuse politely with a plain sentence, and never leak a path or an id.
- **The release zip** (`tools/make_release.py`) holds the program and three guides only. A new file type below `gazewake/` needs a decision in that script. The Windows installer takes its program files from the same rule (`tools/make_windows_app.py`).

## Pull requests

- Keep a change small and say what it does and what you tested. The template asks the questions.
- Documents that ship in the release zip must not mention the guides that are for the repository only (`tests/test_release.py` checks it).
- Please leave the version number alone; the maintainers decide it.
- By contributing you agree that your contribution is licensed under the MIT licence of the project ([LICENSE](LICENSE)).

## Conduct and security

Please follow the [code of conduct](CODE_OF_CONDUCT.md). Report security problems privately, as [SECURITY.md](SECURITY.md) describes, and never in a public issue.
