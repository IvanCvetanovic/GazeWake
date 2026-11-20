"""Developer check of the "Areas" tab of the analysis drawer (browser self-test; everything is made up).

    python -I -B -X utf8 tools/selftest_aoi_tab.py --clip "<folder>/clip90.mp4" [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_aoi_tab.py --clip "<folder>/clip90.mp4" --shots <folder>      # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when
--clip is not given; without a clip a stand-in file is used, which has no picture: the checks that need a real picture are then left out and say so).
--size is the INNER size of the page (1093 x 614 is a 1366 x 768 screen at 125 %, where the drawer is 393 px wide); --dpr the display scaling.
What happens:
  * a test server is started on a free port (loopback only, a fixed token). It is tools/selftest_metrics.py's server (the mock session behind the real server's
    rules, with the real routes of the segment metrics) PLUS the real routes of gazewake/api_aoi.py (the areas, their numbers, the heat map and the CSV file),
    answered by the real code from the mock's own gaze, fixations and annotations; the areas are saved in a throw-away notes folder;
  * headless Microsoft Edge opens gazewake/web/selftest/aoi_tab.html (light, then dark; --scheme chooses; "forced" is Windows high-contrast colours), which runs the
    cases of aoi_tab_cases.js in the page and posts the result to api/selftest; this script prints a PASS / FAIL table and checks the wording of every text the
    tab showed with tests/contract.py;
  * then Edge is driven over the DevTools protocol (tools/cdp.py) for what a page cannot do to itself: real key presses and mouse clicks in the tab, a real download of
    the CSV file, real clicks on the real picture with the real overlay (display scaling 1, 1.5 and 2), keyframes made with real keys and clicks, forced colours
    (and, with --shots, screenshots in light, dark and forced colours);
  * and the story of the IMPORTED SURFACES (AOI stage 4, dormant): a second test server whose recording has a REAL folder "surfaces" (made-up tables, written here with the
    column names the program assumes) next to its file; the tab must show the block "Imported areas" with the numbers of the real route, equal to a count made here from the
    mock's own gaze and fixations, and the same tab on the first server (no such folder) must show nothing of it. Run it alone with  --only imported --no-keys.
Edge runs with a throw-away profile and is stopped by its own process id. Exit code 0 = everything passed.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402
import contract  # noqa: E402
import mockdata  # noqa: E402
import selftest_metrics as sm  # noqa: E402
from gazewake import api_aoi, routes, server  # noqa: E402,F401  (importing api_aoi registers its routes)

PAGE = "static/selftest/aoi_tab.html"


# ---------------------------------------------------------------------------------------------------------------------------------
# the test server: the metrics server, with the routes of the areas (GET and PUT) answered by the real code
# ---------------------------------------------------------------------------------------------------------------------------------
class AoiHandler(sm.MetricsHandler):
    def do_PUT(self):
        rest = self._resolve()
        if rest is None:
            return
        if "PUT" in routes.methods_for(rest):                                  # PUT api/rec/<rid>/aoi (the mock handler knows only the annotations)
            self._headers_sent = False
            self._body_done = False
            try:
                return self._extra("PUT", rest)
            except server.HttpError as e:
                headers = dict(e.headers)
                headers["Connection"] = "close"                                # the body may be unread; do not read it as the next request
                self._error(e.status, False, e.message, headers, e.fields)
                if not self._body_done:
                    self._linger()
                return None
        return super().do_PUT()


class AoiServer(sm.MetricsServer):
    def __init__(self, mock: mockdata.MockSession, port: int = 0, token: str = sm.TOKEN):
        super().__init__(mock, port=port, token=token)
        self.RequestHandlerClass = AoiHandler


def get_json(srv: AoiServer, path: str):
    with urllib.request.urlopen(srv.url + path) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------------------------------------------------------------------------
# the page's own checks
# ---------------------------------------------------------------------------------------------------------------------------------
def run_page(srv: AoiServer, edge_path: str, size: tuple[int, int], scheme: str, dpr: float | None, only: str, timeout: int) -> tuple[bool, list[dict], list[dict]]:
    """Opens the self-test page in a fresh Edge with an inner window of `size` and the display scaling `dpr`, waits for the page's result. scheme: light | dark | forced."""
    url = srv.url + PAGE + (f"?only={only}" if only else "")
    final, seen = None, 0
    with cdp.Edge(edge_path) as edge:
        page = edge.new_page()
        page.set_viewport(size[0], size[1], dpr or 1.0)
        features = {"prefers-color-scheme": "dark" if scheme == "dark" else "light"}
        if scheme == "forced":
            features["forced-colors"] = "active"
        page.emulate(features)
        srv.selftest_results.clear()
        page.navigate(url, wait=60)
        t0 = time.time()
        while final is None and time.time() - t0 < timeout:
            srv.selftest_event.wait(2)
            srv.selftest_event.clear()
            while seen < len(srv.selftest_results):
                r = srv.selftest_results[seen]
                seen += 1
                if r.get("final"):
                    final = r
    srv.selftest_results.clear()
    if final is None:
        print(f"FAILED: the page did not report a result within {timeout} s.")
        return False, [], []
    print(f"  browser {final.get('userAgent', '?').split(' ')[-1]}, window {final.get('window')}, scale {final.get('dpr')}, {final.get('scheme')} colours"
          f"{', forced colors' if scheme == 'forced' else ''}, {final.get('seconds')} s")
    tests = final.get("tests", [])
    width = max([len(t["name"]) for t in tests] + [10])
    for t in tests:
        detail = (t.get("detail") or "").replace("\n", " ")
        print(f"  {'PASS' if t['ok'] else 'FAIL'}  {t['name']:{width}}  {detail[:130] if t['ok'] else detail}")
    if final.get("fatal"):
        print(f"  FATAL (the run stopped early): {final['fatal']}")
    failed = [t for t in tests if not t["ok"]]
    print(f"  {len(tests) - len(failed)} passed, {len(failed)} failed")
    return bool(final.get("ok")), tests, final.get("texts", [])


def lint_texts(texts: list[dict]) -> list[str]:
    """The banned words of tests/contract.py (whole words: feelings, stress, deception ...) in every text the tab showed."""
    problems = []
    for item in texts:
        text = item["text"]
        for name, word in contract.banned_hits(text):
            problems.append(f"'{word}' ({name}) in {text[:90]!r} (shown in: {item['where'][:60]})")
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# real key presses, real mouse clicks, a real download and screenshots over the DevTools protocol
# ---------------------------------------------------------------------------------------------------------------------------------
def scene_url(srv: AoiServer, query: str) -> str:
    return srv.url + PAGE + f"?scene={query}"


def open_scene(edge: "cdp.Edge", srv: AoiServer, query: str, size: tuple[int, int], scheme: str = "light", forced: bool = False, scale: float = 1.0) -> "cdp.Page":
    page = edge.new_page()
    page.set_viewport(size[0], size[1], scale)
    features = {"prefers-color-scheme": scheme}
    if forced:
        features["forced-colors"] = "active"
    page.emulate(features)
    page.navigate(scene_url(srv, query), wait=60)
    state = page.wait_for("window.__sceneReady === true ? 'ready' : (window.__sceneError || false)", timeout=60)
    if state != "ready":
        page.close()
        raise cdp.CdpError(f"the scene '{query}' could not be opened: {state}")
    return page


WHO = "(() => { const e = document.activeElement; return e.dataset.action || e.getAttribute('role') || (e.tagName + '.' + String(e.className).split(' ')[0]); })()"
FRACTIONS = [(0.30, 0.30), (0.70, 0.32), (0.68, 0.70), (0.32, 0.68)]


def draw_four_corners(page: "cdp.Page") -> dict:
    """With the real overlay armed: four real clicks on the picture (at fractions of the overlay's own canvas), then Enter. -> the canvas box in CSS px."""
    js = page.evaluate
    page.click("[data-action=new-area]")
    page.wait_for("window.__aoiHandle.overlay.state().mode === 'drawing'", timeout=5)
    box = js("(() => { const r = document.querySelector('canvas.aoi-layer').getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height}; })()")
    for fx, fy in FRACTIONS:
        page.click_at(box["x"] + box["w"] * fx, box["y"] + box["h"] * fy)
    page.key("Enter")
    page.wait_for("window.__aoiHandle.model.areas.length === 1", timeout=5)
    return box


def wait_saved(page: "cdp.Page") -> None:
    page.wait_for("window.__aoiHandle.model.status.state === 'saved' && !window.__aoiHandle.model.dirty", timeout=10)


def real_event_checks(edge: "cdp.Edge", srv: AoiServer, size: tuple[int, int], real_clip: bool) -> list[tuple[str, bool, str]]:
    """What only real events show: the order of the Tab key, the arrow keys in the list of areas (the player must not move), Escape while an area is being drawn
    (the drawer must stay open), a real download of the CSV file, forced colors, and (with a real clip) real clicks on the picture at three display scalings and
    keyframes made with real keys and clicks."""
    out: list[tuple[str, bool, str]] = []

    # ---- the Tab key walks through the tab in the order it is built (a disabled button is skipped, nothing else is a stop)
    page = open_scene(edge, srv, "drawer&n=3&select=0", size)
    try:
        js = page.evaluate
        js("document.querySelector('[data-action=new-area]').focus()")
        seen = [js(WHO)]
        for _ in range(10):
            page.key("Tab")
            seen.append(js(WHO))
        want = ["new-area", "listbox", "INPUT.ao-input", "SELECT.ao-select", "prev-keyframe", "next-keyframe", "add-keyframe", "same-shape", "leaves", "delete-area", "SUMMARY"]
        got = [s.split(".")[0] if s.startswith("SUMMARY") else s for s in seen]
        out.append(("real keys: Tab goes through the buttons, the list, the name and color boxes in order, and skips what is off", got == want, " > ".join(got)))
        page.key("Tab", modifiers=8)
        back = js(WHO)
        out.append(("real keys: Shift+Tab goes back one step", back == "delete-area", back))
    except cdp.CdpError as e:
        out.append(("real keys: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()

    # ---- the arrow keys choose in the list; the player does not move; a real click on an entry chooses it
    page = open_scene(edge, srv, "drawer&n=3", size)
    try:
        js = page.evaluate
        before = js("({t: window.__app.ctx.clock.t, rate: window.__app.ctx.clock.rate, playing: window.__app.ctx.clock.playing})")
        page.click(".ao-item", None)
        seq = [js("window.__aoiHandle.model.selectedId")]
        for key in ("ArrowDown", "ArrowDown", "ArrowUp", "End", "Home", " ", "Enter"):
            page.key(key)
            seq.append(js("window.__aoiHandle.model.selectedId"))
        after = js("({t: window.__app.ctx.clock.t, rate: window.__app.ctx.clock.rate, playing: window.__app.ctx.clock.playing})")
        want = ["a001xyz", "a002xyz", "a003xyz", "a002xyz", "a003xyz", "a001xyz", "a001xyz", "a001xyz"]
        out.append(("real mouse and keys: a click chooses an area, the arrow keys, Home and End move the choice (Space and Enter do nothing)", seq == want, " > ".join(str(s) for s in seq)))
        out.append(("real keys: and the player does not step, change its speed or play", before == after and after["playing"] is False, f"{before} -> {after}"))
    except cdp.CdpError as e:
        out.append(("real keys in the list: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()

    # ---- Escape while drawing cancels the drawing and leaves the drawer open; without a drawing it closes the drawer as before
    page = open_scene(edge, srv, "drawer&n=1", size)
    try:
        js = page.evaluate
        page.click("[data-action=new-area]")
        page.wait_for("window.__aoiEnv.overlay && window.__aoiEnv.overlay.state().mode === 'drawing'", timeout=5)
        js("document.querySelector('[data-action=cancel]').focus()")
        page.key("Escape")
        page.wait_for("window.__aoiEnv.overlay.state().mode === 'idle'", timeout=5)
        still_open = js("window.__app.ctx.analysis.isOpen")
        out.append(("real keys: Escape while drawing, with the focus in the tab, cancels the drawing and the drawer stays open", still_open is True, f"open: {still_open}"))
        js("document.querySelector('#an-tab-aoi').focus()")
        page.key("Escape")
        closed = page.wait_for("window.__app.ctx.analysis.isOpen === false", timeout=5)
        out.append(("real keys: Escape with nothing to cancel still closes the drawer (the control for the check above)", bool(closed), ""))
    except cdp.CdpError as e:
        out.append(("real keys: Escape: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()

    # ---- the CSV button hands the browser the file of the server (a real download into a throw-away folder)
    folder = tempfile.mkdtemp(prefix="gazewake_aoi_tab_dl_")
    page = open_scene(edge, srv, "drawer&n=2", size)
    try:
        page.allow_downloads(folder)
        page.click("[data-action=download-csv]")
        target = Path(folder) / "gazewake_aoi.csv"
        for _ in range(100):
            if target.exists() and target.stat().st_size > 0 and not list(Path(folder).glob("*.crdownload")):
                break
            time.sleep(0.1)
        with urllib.request.urlopen(srv.url + f"api/rec/{srv.mock.rid}/export/aoi.csv") as r:
            served = r.read()
        got = target.read_bytes() if target.exists() else b""
        out.append(("real mouse: the CSV button downloads gazewake_aoi.csv, byte for byte what the server writes (with its byte order mark)", got == served and got[:3] == b"\xef\xbb\xbf" and len(got) > 200,
                    f"{len(got)} bytes, server {len(served)}"))
    except (cdp.CdpError, OSError) as e:
        out.append(("real mouse: the CSV download did not work as expected", False, str(e)[:300]))
    finally:
        page.close()
        shutil.rmtree(folder, ignore_errors=True)

    # ---- forced colors (Windows high contrast): the swatches keep their palette colors, the chosen row is Highlight, the sticky names of the table are on Canvas, the map has cells
    page = open_scene(edge, srv, "drawer&n=5&select=1", size, forced=True)
    try:
        r = page.evaluate("""(async () => {
            const G = await import('../js/aoi_geometry.js');
            const probe = (css, prop) => { const d = document.createElement('div'); d.style[prop] = css; document.body.appendChild(d); const v = getComputedStyle(d)[prop]; d.remove(); return v; };
            const hex = (h) => 'rgb(' + [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)).join(', ') + ')';
            const model = window.__aoiHandle.model;
            const chosen = document.querySelector('.ao-item[aria-selected=true]');
            const items = [...document.querySelectorAll('.ao-item')];
            const swatchesOk = items.every((li) => getComputedStyle(li.querySelector('.ao-swatch')).backgroundColor === hex(G.colorInfo(model.colorOf(li.dataset.id)).light));
            const heat = document.querySelector('.gz-canvas');
            const g = heat.getContext('2d');
            const canvasColor = probe('Canvas', 'backgroundColor');
            let marked = 0;
            for (let y = 0; y < heat.height; y += 4) for (let x = 0; x < heat.width; x += 4) { const p = g.getImageData(x, y, 1, 1).data; if (p[3] > 0) { const c = 'rgb(' + p[0] + ', ' + p[1] + ', ' + p[2] + ')'; if (c !== canvasColor) marked += 1; } }
            return {
                forced: matchMedia('(forced-colors: active)').matches,
                chosenBackground: getComputedStyle(chosen).backgroundColor, highlight: probe('Highlight', 'backgroundColor'),
                chosenColor: getComputedStyle(chosen).color, highlightText: probe('HighlightText', 'color'),
                swatchesOk,
                stickyBackground: getComputedStyle(document.querySelector('.ao-rows .ao-areahead')).backgroundColor, canvas: canvasColor,
                markedPixels: marked,
            };
        })()""", await_promise=True)
        ok = (r["forced"] is True and r["chosenBackground"] == r["highlight"] and r["chosenColor"] == r["highlightText"] and r["swatchesOk"] is True
              and r["stickyBackground"] == r["canvas"] and r["markedPixels"] > 20)
        out.append(("forced colors: swatches keep the palette, the chosen row is Highlight, the sticky names of the table are on Canvas, the heat map has cells", ok, json.dumps(r)))
    except (cdp.CdpError, KeyError) as e:
        out.append(("forced colors: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()

    # ---- real clicks on the real picture with the real overlay: needs a real clip
    if not real_clip:
        out.append(("real clicks on the picture (tab + real overlay), keyframes with real keys: NOT RUN (no real clip: give --clip or set GAZEWAKE_TEST_CLIP, or skip all real input with --no-keys)",
                    False, "this part checks the click formula, that a click does not play the video and the keyframes; it did not run, so the whole run is not a pass"))
        return out
    for scale in (1.0, 1.5, 2.0):
        page = open_scene(edge, srv, "drawer&n=0&real=1", size, scale=scale)
        try:
            js = page.evaluate
            page.wait_for("window.__aoiHandle && window.__aoiHandle.overlay && window.__aoiHandle.overlay.state().noVideo === false", timeout=20)
            box = draw_four_corners(page)
            wait_saved(page)
            doc = get_json(srv, f"api/rec/{srv.mock.rid}/aoi")
            W, H = doc["scene_px"]
            points = doc["areas"][0]["keyframes"][0]["points"] if doc["areas"] else []
            want = [[fx * W, fy * H] for fx, fy in FRACTIONS]
            worst = max((max(abs(p[0] - w[0]), abs(p[1] - w[1])) for p, w in zip(points, want)), default=999)
            playing = js("window.__app.ctx.clock.playing")
            listed = js("document.querySelectorAll('#an-panel-aoi .ao-item').length")
            out.append((f"real clicks at display scaling {scale} (tab + real overlay): four clicks and Enter make an area whose saved corners equal the clicks' formula within 0.1 px, the click does not play the video",
                        len(points) == 4 and worst <= 0.1 and playing is False and listed == 1, f"{len(points)} corners, worst difference {worst:.3f} px, canvas {box['w']:.1f} x {box['h']:.1f} css px, playing {playing}, listed {listed}"))
        except cdp.CdpError as e:
            out.append((f"real clicks at display scaling {scale}: the browser did not answer as expected", False, str(e)[:300]))
        finally:
            page.close()

    # ---- keyframes with real keys and real clicks: extend past the last keyframe, then leave the picture in between (two runs of presence)
    page = open_scene(edge, srv, "drawer&n=0&real=1", size)
    try:
        js = page.evaluate
        page.wait_for("window.__aoiHandle && window.__aoiHandle.overlay && window.__aoiHandle.overlay.state().noVideo === false", timeout=20)
        draw_four_corners(page)

        def to_frame(k: int) -> None:
            """Steps with the arrow keys to frame k and waits until that frame is the one that is showing (the picture lags the clock)."""
            have = js("window.__app.ctx.data.world.indexOf(window.__app.ctx.scene.frameMs())")
            for _ in range(abs(k - have)):
                page.key("ArrowRight" if k > have else "ArrowLeft")
            page.wait_for(f"window.__app.ctx.scene.frameMs() === window.__app.ctx.data.world[{k}]", timeout=10)

        for k in (6, 12, 18):
            to_frame(k)
            page.wait_for("!document.querySelector('[data-action=add-keyframe]').disabled", timeout=5)
            page.click("[data-action=add-keyframe]")
            page.wait_for("window.__aoiHandle.overlay.state().hasKeyframeHere === true", timeout=5)
        to_frame(6)
        page.wait_for("!document.querySelector('[data-action=leaves]').disabled", timeout=5)
        page.click("[data-action=leaves]")
        wait_saved(page)
        doc = get_json(srv, f"api/rec/{srv.mock.rid}/aoi")
        world = js("Array.from(window.__app.ctx.data.world.slice(0, 20))")
        kfs = doc["areas"][0]["keyframes"]
        times = [k["t_ms"] for k in kfs]
        gaps = [k["gap_after"] for k in kfs]
        want_times = [round(world[i], 3) for i in (0, 6, 12, 18)]
        out.append(("real keys and clicks (tab + real overlay): frames 0, 6, 12, 18 become keyframes (the stamps of the frames that were showing), 'leaves the picture' at frame 6 makes two runs of presence",
                    times == want_times and gaps == [False, True, False, False], f"times {times} (frames {want_times}), gap_after {gaps}"))
    except cdp.CdpError as e:
        out.append(("real keys and clicks: keyframes: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the story of the imported surfaces: a real folder next to the (stand-in) file of the recording
# ---------------------------------------------------------------------------------------------------------------------------------
SURF_FROM, SURF_TO = 20000.0, 60000.0                    # ms: the surface is in view between these moments (a row with positions); outside them its rows say "not found"
SECRET = "surface-story-secret-0042"                     # planted in a column and in a file name that the program must never show (synthetic-ok)


def write_surface_tables(folder: Path, mock: mockdata.MockSession) -> None:
    """The tables the story lays next to the recording, with the header strings the program ASSUMES (spelled out here on their own): a gaze table with a row for every gaze
    sample (positions inside the surface while it is in view, flag true when the gaze point is in the left part of the picture) and a fixation table (every other fixation is
    on the surface). Two extra columns hold a planted secret; the file name holds an identifier-like part."""
    import csv
    gaze_head = ["recording id", "timestamp [ns]", "gaze position on surface x [normalized]", "gaze position on surface y [normalized]", "gaze detected on surface"]
    fix_head = ["recording id", "fixation id", "start timestamp [ns]", "fixation x [normalized]", "fixation y [normalized]", "fixation detected on surface"]
    hexpart = "0123456789abcdef0123456789abcdef"
    folder.mkdir(parents=True)
    with open(folder / f"gaze_positions_on_surface_{hexpart}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(gaze_head)
        for t, x in zip(mock.gaze_t, mock.gaze_x):
            ns = mockdata.T0_NS + round(t * 1e6)
            if SURF_FROM <= t < SURF_TO:
                w.writerow([SECRET, ns, "0.25" if x < 320 else "0.75", "0.5", "true" if x < 320 else "false"])
            else:
                w.writerow([SECRET, ns, "", "", "false"])
    fx0 = mock.lanes["fixations"][2]
    with open(folder / f"fixations_on_surface_{hexpart}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(fix_head)
        for k, t in enumerate(fx0):
            w.writerow([SECRET, k + 1, mockdata.T0_NS + round(t * 1e6), "0.5", "0.5", "true" if k % 2 == 0 else "false"])


def surface_expectations(mock: mockdata.MockSession, t0: float, t1: float) -> dict:
    """What the page must show for the stretch [t0, t1): counted here from the mock's own arrays with plain loops, none of the program's code."""
    idx = [i for i, t in enumerate(mock.gaze_t) if SURF_FROM <= t < SURF_TO]
    first, last = mock.gaze_t[idx[0]], mock.gaze_t[idx[-1]]                      # one stretch: every sample between has a row with positions
    ok = [bool(mock.gaze_worn[i]) and 0 <= mock.gaze_x[i] < mock.width and 0 <= mock.gaze_y[i] < mock.height for i in range(len(mock.gaze_t))]
    members = [i for i, t in enumerate(mock.gaze_t) if t0 <= t < t1]
    present = [i for i in members if ok[i] and first <= mock.gaze_t[i] <= last]
    hits = [i for i in present if mock.gaze_x[i] < 320]
    fx0, fx1 = mock.lanes["fixations"][2], mock.lanes["fixations"][3]
    starts = [k for k, t in enumerate(fx0) if t0 <= t < t1]
    here = [k for k in starts if first <= (fx0[k] + fx1[k]) / 2.0 <= last]
    return {"stretches_in_view": 1, "valid_samples_present": len(present), "hit_samples": len(hits), "fixations_while_present": len(here),
            "total_fixations": len([k for k in here if k % 2 == 0]), "valid": len([i for i in members if ok[i]]), "samples": len(members),
            "present_s": max(0.0, min(last, t1) - max(first, t0)) / 1000.0}


READ_ROWS = """(() => {
    const heads = [...document.querySelectorAll('#an-panel-aoi .ao-imported thead th[data-field]')].map((th) => th.dataset.field);
    return [...document.querySelectorAll('#an-panel-aoi .ao-imported tbody tr')].map((tr) => ({ name: tr.querySelector('th').textContent,
        cells: Object.fromEntries([...tr.querySelectorAll('td')].map((td, i) => [heads[i], td.textContent])) }));
})()"""


def imported_story(edge: "cdp.Edge", edge_path: str, size: tuple[int, int]) -> list[tuple[str, bool, str]]:
    """See the module text. A second server whose recording has the folder, driven in a real Edge; the first server (no folder) is the control."""
    out: list[tuple[str, bool, str]] = []
    tmp = Path(tempfile.mkdtemp(prefix="gazewake_surfaces_story_"))
    srv = None
    try:
        home = tmp / "eyetracker"
        home.mkdir()
        clip = sm.make_stand_in_clip(home)
        mock = mockdata.MockSession(str(clip))
        write_surface_tables(home / "surfaces", mock)
        before = sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in (home / "surfaces").iterdir())
        srv = AoiServer(mock)
        srv.start_in_thread()
        rid = mock.rid
        walk = (12000.0, 80000.0)                                                # the mock's walk: the default stretch of the tab
        page = open_scene(edge, srv, "drawer&n=0", size)
        try:
            js = page.evaluate
            page.wait_for("document.querySelector('#an-panel-aoi .ao-imported table') ? true : false", timeout=30)
            rows = js(READ_ROWS)
            want = surface_expectations(mock, *walk)
            got = rows[0]["cells"] if rows else {}
            keys = ("stretches_in_view", "valid_samples_present", "hit_samples", "fixations_while_present", "total_fixations")
            ok = len(rows) == 1 and all(got.get(k) == str(want[k]) for k in keys) and want["hit_samples"] > 100 and want["total_fixations"] > 3
            out.append(("imported (real folder): the tab shows one row whose counts equal the count made here from the mock's own gaze and fixations (default stretch: the walk)", ok,
                        f"page {[got.get(k) for k in keys]}, counted here {[want[k] for k in keys]}, rows {len(rows)}"))
            texts = js("(() => { const b = document.querySelector('#an-panel-aoi .ao-imported'); return { hidden: b.hidden, heading: b.querySelector('h3').textContent, name: b.querySelector('tbody th').textContent, all: b.innerText }; })()")
            out.append(("imported (real folder): the block is shown with its heading, the surface is called 'Surface 1' (its file name looked like an identifier), and nothing planted shows",
                        texts["hidden"] is False and texts["heading"] == "Imported areas" and texts["name"] == "Surface 1" and SECRET not in texts["all"] and "0123456789abcdef" not in texts["all"],
                        f"name {texts['name']!r}"))
            problems = [f"'{w}' ({n})" for n, w in contract.banned_hits(texts["all"])]
            out.append(("imported (real folder): the words in the block pass the banned-word lint of tests/contract.py", not problems, ", ".join(problems)))
            notes = texts["all"]
            out.append(("imported (real folder): the block says that it was built on made-up files and has not seen a real export, and that blinks and glasses-off samples are not counted",
                        "made-up files only" in notes and "not yet seen a real export" in notes and "not counted" in notes, notes[-260:].replace("\n", " ")))
            # the drawn numbers say there is nothing drawn, and the imported block does not depend on it
            drawn = js("document.querySelector('#an-panel-aoi .ao-numbers .ao-result').textContent")
            out.append(("imported (real folder): with no area drawn the table of the drawn areas says so and the imported block is shown all the same", "Draw an area to get numbers" in drawn, drawn[:80]))
            # another stretch with a real click: the whole recording
            page.click('#an-panel-aoi .sg-option[data-id="recording"]')
            page.wait_for("/^Whole recording/.test(document.querySelector('#an-panel-aoi .ao-imported .mt-window').textContent)", timeout=15)
            page.wait_for("document.querySelector('#an-panel-aoi .ao-imported .mt-result').getAttribute('aria-busy') === 'false'", timeout=15)
            rows2 = js(READ_ROWS)
            want2 = surface_expectations(mock, 0.0, mock.duration_ms)
            got2 = rows2[0]["cells"] if rows2 else {}
            out.append(("imported (real folder): choosing the whole recording asks again and the counts follow",
                        all(got2.get(k) == str(want2[k]) for k in keys), f"page {[got2.get(k) for k in keys]}, counted here {[want2[k] for k in keys]}"))
            api = get_json(srv, f"api/rec/{rid}/aoi/imported?t0=0&t1={mock.duration_ms}")
            out.append(("imported (real folder): the route's own answer says the same, with the parameters and the counts of the rows",
                        api["surfaces"][0]["hit_samples"] == want2["hit_samples"] and api["parameters"]["tolerance_ms"] == 1.0 and api["surfaces"][0]["files"]["gaze"]["rows"] == len(mock.gaze_t)
                        and SECRET not in json.dumps(api), json.dumps(api["parameters"])))
        except cdp.CdpError as e:
            out.append(("imported (real folder): the browser did not answer as expected", False, str(e)[:300]))
        finally:
            page.close()
        after = sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in (home / "surfaces").iterdir())
        out.append(("imported (real folder): the tables were only read - names, sizes and times of change are as they were", before == after, f"{before} / {after}"))
    finally:
        if srv is not None:
            srv.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def imported_control(edge: "cdp.Edge", srv: AoiServer, size: tuple[int, int]) -> list[tuple[str, bool, str]]:
    """The first server has no folder `surfaces`: the tab shows no block, the answer for the areas has no 'imported' key, the route refuses with a sentence that names nothing."""
    out: list[tuple[str, bool, str]] = []
    page = open_scene(edge, srv, "drawer&n=2", size)
    try:
        js = page.evaluate
        page.wait_for("document.querySelector('#an-panel-aoi .ao-table') ? true : false", timeout=30)
        time.sleep(0.5)
        hidden = js("document.querySelector('#an-panel-aoi .ao-imported').hidden")
        asked = js("performance.getEntriesByType('resource').filter((e) => /[/]aoi[/]imported/.test(e.name)).length")
        visible = js("/imported|surface/i.test(document.querySelector('#an-panel-aoi').innerText)")
        doc = get_json(srv, f"api/rec/{srv.mock.rid}/aoi")
        try:
            with urllib.request.urlopen(srv.url + f"api/rec/{srv.mock.rid}/aoi/imported") as r:
                status, body = r.status, {}
        except urllib.error.HTTPError as e:
            status, body = e.code, json.loads(e.read())
        out.append(("imported (no folder): the block is hidden, the page asked for nothing, no word about surfaces is visible, the answer for the areas has no such key and the route refuses",
                    hidden is True and asked == 0 and visible is False and "imported" not in doc and status == 412 and body.get("code") == "nothing_to_show",
                    f"hidden {hidden}, asked {asked}, visible words {visible}, key {'imported' in doc}, status {status} {body}"))
    except cdp.CdpError as e:
        out.append(("imported (no folder): the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()
    return out


def take_shots(edge: "cdp.Edge", srv: AoiServer, folder: Path, size: tuple[int, int]) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for query, scheme, forced in (("drawer&n=2&eight=1&select=0", "light", False), ("drawer&n=2&eight=1&select=0", "dark", False), ("drawer&n=2&eight=1&select=0", "light", True),
                                  ("drawer&n=6&eight=1&select=1", "light", False), ("drawer&n=6&eight=1&select=1", "dark", False), ("drawer&n=6&eight=1&select=1", "light", True),
                                  ("drawer&n=0&eight=1", "light", False)):
        page = open_scene(edge, srv, query, size, scheme, forced)
        try:
            body = "document.querySelector('.an-body')"
            for part, selector in (("top", None), ("numbers", ".ao-numbers"), ("map", ".ao-heat")):
                if selector:
                    page.evaluate(f"(() => {{ const b = {body}; const n = document.querySelector('{selector}'); if (n) b.scrollTop = n.offsetTop - 10; }})()")
                    time.sleep(0.3)
                name = folder / f"areas-{query.replace('&', '-').replace('=', '')}-{scheme}{'-forced' if forced else ''}-{part}.png"
                page.screenshot(str(name))
                made.append(str(name))
        finally:
            page.close()
    return made


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it); default: a stand-in file")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--scheme", default="both", choices=["light", "dark", "forced", "both", "all"], help="both = light and dark; all = light, dark and forced colors")
    ap.add_argument("--size", default="1093x614", help="INNER size of the page; 1093 x 614 gives a drawer of 393 px")
    ap.add_argument("--dpr", type=float, default=None, help="display scaling of the page checks, e.g. 1.25 or 2")
    ap.add_argument("--only", default="", help="run only the page checks whose name contains this text")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--shots", default=None, help="folder for screenshots")
    ap.add_argument("--no-keys", action="store_true", help="skip the real key presses and mouse clicks")
    ap.add_argument("--no-story", action="store_true", help="skip the story of the imported surfaces (a second server with a real folder of tables)")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    schemes = {"both": ["light", "dark"], "all": ["light", "dark", "forced"]}.get(args.scheme, [args.scheme])
    tmp = Path(tempfile.mkdtemp(prefix="gazewake_aoi_tab_mock_"))
    ok = True
    try:
        real_clip = bool(args.clip) and Path(args.clip).exists() and Path(args.clip).with_suffix(".frames.json").exists()
        clip = Path(args.clip) if real_clip else sm.make_stand_in_clip(tmp)
        srv = AoiServer(mockdata.MockSession(str(clip)))
        srv.start_in_thread()
        try:
            for scheme in schemes:
                print(f"\n== page checks, {scheme} colours, {size[0]} x {size[1]}{f', scale {args.dpr}' if args.dpr else ''} ==")
                good, _, texts = run_page(srv, args.edge, size, scheme, args.dpr, args.only, args.timeout)
                ok = ok and good
                if texts:
                    problems = lint_texts(texts)
                    print(f"  wording lint (tests/contract.py banned words): {len(texts)} texts, {len(problems)} problems")
                    for p in problems:
                        print("  FAIL ", p)
                    ok = ok and not problems
            story = not args.no_story and (not args.only or "imported" in args.only.lower())
            if args.shots or not args.no_keys or story:
                with cdp.Edge(args.edge) as edge:
                    if not args.no_keys:
                        print("\n== real key presses, mouse clicks and a download ==")
                        for name, passed, detail in real_event_checks(edge, srv, size, real_clip):
                            print(f"  {'PASS' if passed else 'FAIL'}  {name}  {detail}")
                            ok = ok and passed
                    if story:
                        print("\n== imported surfaces: a real folder next to the file of the recording, and the control without one ==")
                        for name, passed, detail in imported_control(edge, srv, size) + imported_story(edge, args.edge, size):
                            print(f"  {'PASS' if passed else 'FAIL'}  {name}  {detail}")
                            ok = ok and passed
                    if args.shots:
                        print("\n== screenshots ==")
                        for path in take_shots(edge, srv, Path(args.shots), size):
                            print("  wrote", path)
        finally:
            srv.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nALL PASSED" if ok else "\nSOMETHING FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
