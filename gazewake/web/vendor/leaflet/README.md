# Leaflet (vendored)

The map panel (`js/map.js`) uses Leaflet, the one third-party library of this project. It is copied here so that GazeWake runs without internet.

- Library: **Leaflet 1.9.4**, licence BSD-2-Clause (`LICENSE`), https://leafletjs.com
- Source: the npm registry, package tarball https://registry.npmjs.org/leaflet/-/leaflet-1.9.4.tgz (metadata: https://registry.npmjs.org/leaflet/1.9.4)
- Package integrity as published by the registry, checked against the downloaded tarball before anything was unpacked:
  `sha512-nxS1ynzJOmOlHp+iL3FyWqK89GtNL8U8rvlMOsQdTTssxZwCXh8N2NB3GDQOL+YR3XnWyZAxwQixURb+FA74PA==` (sha1 `23fae724e282fa25745aff82ca4d394748db7d8d`)
- Fetched: 2026-10-21. Taken from the package: `dist/leaflet.js`, `dist/leaflet.css`, `LICENSE`. **Nothing edited.** The hashes below are those of the package's bytes. The repository stores text files with LF line ends (`.gitattributes`), while the package holds `leaflet.css` and `LICENSE` with CRLF, so a clone may differ from the package in line ends alone; `THIRD_PARTY.md` gives the hash of each file in both forms.

| file | bytes | sha512 (hex) |
|---|---|---|
| `leaflet.js` | 147552 | `0701dfaebe1cf6499190bc3a89715dcdc75657f3c69158222322162cb953497cd6433c6e4a0e03890502a5abb3fc45a3824e53610a97fe4be7f691b536961faa` |
| `leaflet.css` | 14806 | `65c9fa6e347ff1165b2c4a4b21e3b036dcd11010099d42844b171eb3ad0ca688feda8928a5201c4942143ac79d7439b47319c6433c4847bbc982c2d96dd2c4df` |
| `LICENSE` | 1395 | `1b737f98e83e6cf25c534095beb001650f759cff13b89b761f6acc0b6e44934cad42cb39d2a1d9444dd1c5efb469c663ec7e105c23d1b5ea5c63077d70df0f0d` |

`python -I -B -X utf8 tools/selftest_map.py` recomputes these hashes (first rows of its table) and fails if a file was changed.

## No pictures
Leaflet's own picture files (layers button, default marker) are **not** shipped: the commit hook refuses binary files, and the panel needs none of them
(it draws the route as polylines and the markers as circle markers). `leaflet.css` still names three of those pictures (`images/layers.png`,
`images/layers-2x.png`, `images/marker-icon.png`) in rules for the layers button and the default marker, which nothing in GazeWake creates. `css/map.css`
switches those three rules off (`background-image: none`), so no request for a missing picture can happen; the self-test checks both that and that
every file the page requests from the server is found.

## Loaded as a module
`leaflet.js` is a plain script that sets `window.L`. `js/map.js` starts with `import "../vendor/leaflet/leaflet.js"` and reads `window.L`, so the
page needs no extra `<script>` tag and `mount()` stays synchronous. The stylesheet comes in through `css/map.css` (`@import url("../vendor/leaflet/leaflet.css")`).

## Map background (OpenStreetMap tiles): what was measured
The background is **off by default**. When the user switches it on, `L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {maxZoom: 19,
attribution, referrerPolicy: "origin"})` is added and the attribution (© OpenStreetMap contributors, linked) is shown. Measured on 2026-10-21 with
Microsoft Edge 155.0.4283.62 on Windows 11, headless, a new profile for every run, a test page on `http://127.0.0.1:<port>/t/<token>/` with a
chosen `Referrer-Policy` header, Leaflet's tile events, `PerformanceResourceTiming` and Edge's own network log (`--log-net-log`, which shows the real request
and response headers). Each run requested 9 tiles of one made-up place. All in all roughly 200 tile requests were made during development (the six runs below,
a few repeats while the experiment script was being debugged, screenshots, and runs of `tools/selftest_map.py --online`); nothing else ran against
OpenStreetMap. The script that produced the table was a throw-away and is not in the repository, so the table cannot be reproduced from these files;
`tools/selftest_map.py --online` re-checks the end result (tiles load with the chosen option, with the real address).

Results of the six runs:

| page `Referrer-Policy` | tile layer `referrerPolicy` | `Referer` header OpenStreetMap received | answer |
|---|---|---|---|
| `origin` | not set | `http://127.0.0.1:<port>/` | 9 x HTTP 200, image/png, real tiles |
| `origin` | `origin` | `http://127.0.0.1:<port>/` | 9 x HTTP 200 |
| `no-referrer` | not set | none | 9 x HTTP 200 |
| `no-referrer` | `origin` | `http://127.0.0.1:<port>/` | 9 x HTTP 200 |
| none (browser default) | not set | `http://127.0.0.1:<port>/` | 9 x HTTP 200 |
| `origin` | `no-referrer` | none | 9 x HTTP 200 |

Facts that follow:
- Leaflet 1.9.4 supports the tile layer option `referrerPolicy` (it sets `referrerPolicy` on every tile `<img>`; the `referrerpolicy` attribute was seen).
- OpenStreetMap served real tiles to a page on `127.0.0.1` in every combination (screenshots of two of them, `origin` + `origin` and `no-referrer` + not set, show the real map); it did not refuse the local address, and at the time
  of the test it even answered requests without a `Referer`. Nothing identifying, and never the secret token path, was sent in any of the six runs
  (even the browser default sends only the origin to another site).
- **Final choice: `referrerPolicy: "origin"` on the tile layer.** The request then carries only the page's origin, as `docs/INTERFACES.md` requires, whatever
  `Referrer-Policy` the page itself was served with (the server currently sends `no-referrer` on every response; with that header and without the layer option no
  `Referer` is sent at all, which also worked today, but OpenStreetMap's usage policy asks for one).
- `PerformanceResourceTiming` entries of cross-origin tiles show only that a request happened (`responseStatus` 0, `transferSize` 0): good enough for "no tile
  request while the switch is off", not for status codes. The network log was used for those.
- A tile answered with HTTP 403 but carrying a picture still fires the image `load` event in Edge (images are drawn whatever the status); only a failed
  connection, a name that cannot be resolved or a non-image body (for example a 404 page) fires `error`. The panel therefore shows "The map background could
  not be loaded" when a whole view of tiles fails; a "blocked" picture served with a 200 or 403 cannot be told apart from a map tile by page script.
- Scaled tiles at a fractional zoom level show thin white seams in Edge (seen in a screenshot at zoom 16.75, gone at 17), so the panel uses whole zoom
  levels while the background is on and fine steps (0.25) while it is off.
- Leaflet's attribution control is created only while tiles are shown; its link opens in a new tab with `rel="noopener noreferrer"`, so a stray click never
  navigates away from the viewer or sends the page address along.

## Updating Leaflet
Download the new package from the npm registry, compare the tarball with the `integrity` value the registry gives, copy the three files byte for byte,
update this file (version, address, hashes), then run `tools/selftest_map.py` (and, with internet, `--online`).
