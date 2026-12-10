# Third-party notices

GazeWake's own code is under the MIT licence (`LICENSE`). This file lists the code of other people that is **copied into this repository** ("vendored"), with its licence and its hashes.

**No other third-party code is copied into this repository.** The browser viewer (the package `gazewake/`, which is what the release zip and the Windows installer hold) uses the Python standard library only. The experimental desktop app (`gazewake_qt/`, in the repository only) is the exception: it needs the package PySide6 and, for one of its two video players, its benchmarks and its tests, the package PyAV. A person installs them, and they are not copied into this repository (see "Packages of the experimental desktop app" below). Two kinds of optional outside software for the browser viewer are named at the end: four packages for the Live part, and a separate program for the Face part, which the owner of a PC may install. Apart from Leaflet (below, under "Vendored files"), the front end of the browser viewer is plain JavaScript written for this project: no framework, no package manager, and nothing is loaded from the internet at run time except the optional map background pictures (see the end of this file).

## Vendored files

Everything below `gazewake/web/vendor/` is listed here, one row for each file. A test (`tests/test_third_party.py`) recomputes the hashes and fails when a file there is added, removed or changed without a change to this table.

| File | What it is | Licence | sha512 with LF line ends (this is what the test checks) | sha512 as published in the npm package |
|---|---|---|---|---|
| `gazewake/web/vendor/leaflet/leaflet.js` | Leaflet 1.9.4, `dist/leaflet.js` | BSD-2-Clause | `0701dfaebe1cf6499190bc3a89715dcdc75657f3c69158222322162cb953497cd6433c6e4a0e03890502a5abb3fc45a3824e53610a97fe4be7f691b536961faa` | `0701dfaebe1cf6499190bc3a89715dcdc75657f3c69158222322162cb953497cd6433c6e4a0e03890502a5abb3fc45a3824e53610a97fe4be7f691b536961faa` |
| `gazewake/web/vendor/leaflet/leaflet.css` | Leaflet 1.9.4, `dist/leaflet.css` | BSD-2-Clause | `c70c019fb601208e16af25dc3e96b5a9c8828822c45855483e28e3f43c0d9eaf493869985b854ce207a0fafd2964191fa7f71792be96d5863194d37c538418f6` | `65c9fa6e347ff1165b2c4a4b21e3b036dcd11010099d42844b171eb3ad0ca688feda8928a5201c4942143ac79d7439b47319c6433c4847bbc982c2d96dd2c4df` |
| `gazewake/web/vendor/leaflet/LICENSE` | Leaflet 1.9.4, `LICENSE` (the licence text, repeated below) | BSD-2-Clause | `53c8bb7f6e3cea614bdeb63bf0154259c170557c82a2b828266a2b5b82e9051c275aedabf4c070ebc3785658ee71cc3335c3ca1acaaf24257a048066b7d24894` | `1b737f98e83e6cf25c534095beb001650f759cff13b89b761f6acc0b6e44934cad42cb39d2a1d9444dd1c5efb469c663ec7e105c23d1b5ea5c63077d70df0f0d` |
| `gazewake/web/vendor/leaflet/README.md` | GazeWake's own note about the folder (where the files come from, what was measured about the map pictures). Not third-party code. | MIT (as the rest of GazeWake) | `4e26101a67afbd5eb220146c2d06451b38b77827d248b287ae6f4a11aad1f3d86ddcd492b08b815dc1daf94bb2f69d7002f1b7708a97b8bfabb00c38d8e7ca85` | - |

**Where the Leaflet files come from.** The package `leaflet` 1.9.4 from the npm registry (https://registry.npmjs.org/leaflet/-/leaflet-1.9.4.tgz). Its integrity string as published by the registry is `sha512-nxS1ynzJOmOlHp+iL3FyWqK89GtNL8U8rvlMOsQdTTssxZwCXh8N2NB3GDQOL+YR3XnWyZAxwQixURb+FA74PA==`. The three files were copied without a change (project page: https://leafletjs.com). `gazewake/web/vendor/leaflet/README.md` has the details and says how to update them.

**Line endings.** Two of the three Leaflet files (`leaflet.css` and `LICENSE`) were published with Windows line ends (CRLF), `leaflet.js` with Unix line ends (LF). Git may convert line ends when it writes a file into a working folder (on Windows by default), so the files of one clone can differ from the files of another clone in line ends alone. The two hash columns say the same thing in both ways: the first column is the hash of the file with every CRLF turned into LF, which is the same in every clone and is what the test checks; the second column is the hash of the file as the npm package holds it, and the test checks that this is the hash of the same file in one of the two line-end forms.

## The licence text of Leaflet

```
BSD 2-Clause License

Copyright (c) 2010-2023, Volodymyr Agafonkin
Copyright (c) 2010-2011, CloudMade
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

The test also checks that this text is the text of `gazewake/web/vendor/leaflet/LICENSE`.

## Packages of the experimental desktop app (installed by the person: not copied here, not in the zip, not in the installer)

The desktop app (`python -m gazewake_qt`, the folder `gazewake_qt/`) is the one part of GazeWake that imports packages from outside the Python standard library. The import lines of `gazewake_qt/`, `tests/` and `tools/` name these outside packages and no others (the Live packages named at the end are loaded by name, with `importlib.import_module`, inside four small loader functions of `gazewake/live_adapters.py`, one for each package):

- **PySide6** (Qt for Python), pinned in `gazewake_qt/requirements-qt.txt` as `PySide6_Essentials==6.12.0` and `PySide6_Addons==6.12.0`, together with `shiboken6==6.12.0`, the binding layer that both need (only some tests import it directly). The app imports QtCore, QtGui, QtWidgets, QtSvg, QtNetwork (the street map) and QtMultimedia (the video player, with Qt's FFmpeg plugin); its developer self test (`--selftest`) and its tests also import QtTest. The meta package `PySide6` is left out on purpose, and the requirements file says why. This repository does not state the licence of PySide6 or of shiboken6: see the package's own licence. About Qt Multimedia, `gazewake_qt/README.txt` says only that Qt's own FFmpeg DLLs are LGPL and signed by The Qt Company Oy (not looked up again for this file).
- **PyAV** (the package `av`, FFmpeg for Python), pinned as `av==19.0.2`. Only the PyAV video player (used when Qt Multimedia cannot be made), the benchmarks and the tests need it, as the oracle and the clip maker; a run that plays with Qt Multimedia does not (`gazewake_qt/requirements-qt.txt`). This repository does not state the licence of PyAV: see the package's own licence. `gazewake_qt/README.txt` says: "PyAV carries GPL libx264 and unsigned binaries, so nothing in this package can be shipped as it is" (not looked up again for this file).

Nothing of this is in the release zip or in the Windows installer. `tools/make_release.py` packs a fixed list of files and the folder `gazewake/` only, `tools/make_windows_app.py` takes its program files from that same list, and the Python inside the installer has no pip and no site-packages (next section); `gazewake_qt/` is in neither. A person who wants the desktop app installs the packages with pip into a virtual environment kept outside the repository (the pins are for Windows x64 wheels of Python 3.14; `gazewake_qt/README.txt`, "Make the environment", says that this recipe itself was not run to build a clean environment). GazeWake never installs, downloads or includes them, and whoever installs them is bound by each package's own licence. The test files of the desktop app skip what they cannot run when PySide6 or PyAV is missing, so the default Python and `tools/run_tests.py` do not need them. The map pictures that the desktop app can fetch are described at the end of this file.

## Bundled in the Windows installer (downloaded when it is built, not in the repository)

`tools/make_windows_app.py` builds the Windows installer (`docs/WINDOWS_APP.md`). The installed app carries software of other people. **None of it is in this repository:** the build downloads it over HTTPS, checks the size and the SHA-256 of every file against the pins in `tools/make_windows_app.py`, requires a valid signature by the Python Software Foundation or Microsoft on every `.exe`, `.dll` and `.pyd`, and keeps the files in git-ignored folders (`assets/build/`, `dist/`). A bundled program file that belongs to no entry below stops the build. The licence texts come from the same pinned sources (nothing is typed from memory) and are installed in the folder `licenses` of the app; the names of the files are given with each entry. GazeWake's own files are the program under the MIT licence (`LICENSE`), its icon (made from `assets/logo.svg` at build time) and its guides.

- **CPython** 3.13.17, licence *Python Software Foundation License 2.0* (the licences of the older Python owners and the conditions of the Microsoft runtime are in the same file): the embeddable package `python-3.13.17-embed-amd64.zip` from python.org, SHA-256 `9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38`. Its `LICENSE.txt` is installed as `python-LICENSE.txt`; the list of the licences of the software that CPython incorporates (Doc/license.rst of the tag v3.13.17, SHA-256 `952ac05720d7f1dcb63589b35eb0931b1442eb250230a4ad31198eddf0ad6abc`) is installed as `cpython-incorporated-software.txt`. The file `python/python313._pth` is the only file the build writes into the Python folder (three lines). GazeWake adds no package to it: no pip, no site-packages.
- **OpenSSL** (the build inside CPython), licence *Apache-2.0*: `libcrypto-3.dll`, `libssl-3.dll` and the `_ssl` and `_hashlib` modules. The licence text is part of `python-LICENSE.txt`.
- **libffi** (the build inside CPython), licence *MIT*: `libffi-8.dll` and the `_ctypes` module. The text is part of `python-LICENSE.txt`.
- **bzip2** (the build inside CPython), licence *bzip2 licence* (BSD-style): the `_bz2` module. The text is part of `python-LICENSE.txt`.
- **mpdecimal (libmpdec)** (the build inside CPython), licence *BSD-2-Clause*: the `_decimal` module. The text is in `cpython-incorporated-software.txt`.
- **Expat** (the build inside CPython), licence *MIT*: the `pyexpat` and `_elementtree` modules. The text is in `cpython-incorporated-software.txt`.
- **zlib** (the build that comes with the Tcl/Tk pieces), licence *zlib licence*: `zlib1.dll`. The text is in `cpython-incorporated-software.txt`.
- **SQLite** (the build inside CPython), *public domain*: `sqlite3.dll` and the `_sqlite3` module. No text is shipped.
- **xz / liblzma** (the build inside CPython), *public domain*: the `_lzma` module. No text is shipped. (That SQLite and xz are in the public domain is what those projects state; it was not looked up again for this file.)
- **Tcl** 8.6.15, licence *Tcl licence* (BSD-style): `tcl86t.dll`, the registry and dde packages and the Tcl script library, from the `tcltk.msi` of python.org (`https://www.python.org/ftp/python/3.13.17/amd64/tcltk.msi`, SHA-256 `ae3e5f9dd998b36d14655cd3444d0af906c1849c60aee40994eeb1e460a3cabf`; no hash published by python.org was compared: the pin was taken on the first fetch, and the build also requires its Windows signature by the Python Software Foundation). The text is installed as `tcl-license.txt` (`license.terms` of the tag core-8-6-15 of the Tcl project, SHA-256 `c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16`).
- **Tk** 8.6.15, licence *Tcl licence* (BSD-style): `tk86t.dll` and the Tk script library, from the same `tcltk.msi`. The text is installed as `tk-license.txt` (`license.terms` of the tag core-8-6-15 of the Tk project, SHA-256 `2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198`); the build checks that the copy inside the msi says the same.
- **Microsoft Visual C++ runtime** (the files of the python.org build), licence *Microsoft distributable code* (conditions): `vcruntime140.dll` and `vcruntime140_1.dll`, signed by Microsoft. The conditions are in `python-LICENSE.txt` (section "Additional Conditions for this Windows binary build") and in `microsoft-crt-license.txt` (`PC/crtlicense.txt` of the CPython tag v3.13.17, SHA-256 `3c71b3ae243121f6f227374cd1ef7c59ed07b1969b330d0e947f91a3a1b3fd73`).
- **Inno Setup** 7.1.1, licence *Inno Setup License*: the code of `Setup.exe` and of the uninstaller. The tool itself (`ISCC.exe`) is not part of the installed app and is not installed by this build. Its licence text is read from the installed tool and shipped as `inno-setup-license.txt`; the build refuses a text whose SHA-256 is not `2e5346868c2a18434489824e11d65c3031620f792fefc415d05f19cd441abf5c`, the one that was read. That text grants use "for any purpose, including commercial applications" under four conditions about notices and about not misrepresenting the origin; a person should read it once (the installer file itself is `innosetup-7.1.1-x64.exe`, SHA-256 `8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0`, from the project's releases page on GitHub).

## What is not copied here, but is worth knowing

- **Map background pictures (optional, off by default).** When a person switches the map background on, the browser asks `tile.openstreetmap.org` for map pictures (the desktop app asks for them itself, in `gazewake_qt/map_tiles.py`, with a User-Agent that names the program), with the attribution "© OpenStreetMap contributors" shown on the map: as a link in the browser viewer, as plain text in a corner of the map in the desktop app (`gazewake_qt/README.txt` lists a link on the credit as not done). The map data are under the Open Database Licence (https://www.openstreetmap.org/copyright). These pictures are data fetched on request; none is stored in this repository (the desktop app keeps the ones it fetched in a cache folder on the PC: see "The street map (OpenStreetMap)" in `docs/DATA_POLICY.md`). The usage policy of the tile server is not reproduced in this repository and was not looked up again for this file; the repository text says only that it asks for a Referer (`gazewake/web/vendor/leaflet/README.md`) or for a User-Agent that names the program (`gazewake_qt/map_tiles.py`).
- **Packages for the optional Live part.** `gazewake/live_adapters.py` may import the Python packages `pylsl`, `pupil_labs`, `serial` and `bleak`, only inside a function, and only when the owner of the PC has switched the Live part on and started a source of that kind. GazeWake never installs, downloads or includes them; whoever installs one is bound by that package's own licence. A guard test (`tests/test_stdlib_guard.py`) lists exactly which package each file may import.
- **A program for the optional Face part.** The owner of a PC can install a separate program that the Face part starts. GazeWake includes none, and says in its documents that it cannot control one.
- **Python and the browser** are not part of this repository. (The Windows installer bundles a Python, downloaded when the installer is built: see the section before this one. The browser is never bundled.)
