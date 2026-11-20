# Third-party notices

GazeWake's own code is under the MIT licence (`LICENSE`). This file lists the code of other people that is **copied into this repository** ("vendored"), with its licence and its hashes.

**No other third-party code is copied into this repository.** The program uses the Python standard library only (one optional exception, four packages for the Live part, and a separate program for the Face part that the owner of a PC may install are named at the end). The front end is plain JavaScript written for this project: no framework, no package manager, and nothing is loaded from the internet at run time except the optional map background pictures (see the end of this file).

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

## What is not copied here, but is worth knowing

- **Map background pictures (optional, off by default).** When a person switches the map background on, the browser asks `tile.openstreetmap.org` for map pictures, with the attribution "© OpenStreetMap contributors" shown on the map. The map data are under the Open Database Licence (https://www.openstreetmap.org/copyright). These pictures are data fetched on request; none is stored in this repository.
- **Packages for the optional Live part.** `gazewake/live_adapters.py` may import the Python packages `pylsl`, `pupil_labs`, `serial` and `bleak`, only inside a function, and only when the owner of the PC has switched the Live part on and started a source of that kind. GazeWake never installs, downloads or includes them; whoever installs one is bound by that package's own licence. A guard test (`tests/test_stdlib_guard.py`) lists exactly which package each file may import.
- **A program for the optional Face part.** The owner of a PC can install a separate program that the Face part starts. GazeWake includes none, and says in its documents that it cannot control one.
- **Python and the browser** are not part of this repository.

## Names

Pupil Labs, Neon, OpenStreetMap, Leaflet, Windows, Microsoft Edge, Chrome and Python are names of other people's products, used here only to say what GazeWake reads or works with. GazeWake is not affiliated with, endorsed by or sponsored by any of them.
