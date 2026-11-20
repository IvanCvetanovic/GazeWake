"""Developer check of the Areas editor AS A WHOLE (browser self-test; everything is made up).

    python -I -B -X utf8 tools/selftest_aoi.py --clip "<folder>/clip90.mp4" [--suite geometry,tab,overlay,flows] [--only <part of a name>] [--size 1093x614] [--dpr 1.25]

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when --clip is
not given). Nothing here uses a real recording. The other self-tests of the editor test its parts (tools/selftest_aoi_tab.py the tab, tools/selftest_scene.py the
video hook); this one joins them. Edge (headless, a throw-away profile, stopped by its own process id) opens gazewake/web/selftest/aoi.html, one suite per page load:

  geometry  the cases of aoi_geometry_cases.js (the geometry, every edit, the model with fake input/output) on the REAL server, under its real content security policy;
  tab       the cases of aoi_tab_cases.js (the Areas tab in the real analysis drawer against the real routes of the areas; the mock session behind the real server's rules);
  overlay   the cases of aoi_overlay_cases.js: the real viewer, the real overlay, REAL mouse and key input. The page asks for each click, drag and key press and this
            script makes it with tools/cdp.py (Input.dispatchMouseEvent / dispatchKeyEvent), so the browser's own hit testing and default actions are in play;
  flows     the whole program: the real GazeWake server (a made-up export of the clip, a throw-away notes folder, started in self-test mode), the real viewer page
            with all its parts and the real analysis drawer, and one story after the other done with real input: open the Areas tab, New area, corners, Finish; the
            saved corners against a formula that is worked out here from the click positions, the picture rectangle and the scene size, at several display scalings;
            a click that plays or does not play the video; Enter with an annotation selected; the buttons of drawing (Remove last corner, Finish, Cancel drawing) with
            real clicks; a name made of HTML that must stay text; keyframes by dragging and by buttons; leaving the picture and coming back; delete and undo; reload;
            two windows and "saved somewhere else"; the numbers table against the server's own answer for the same stretch; the CSV file; the heat map; a server
            without the feature; eight tabs in the narrowest drawer. Every expected value comes from this script or from the server's files, never from the code
            under test.

Exit code 0 = everything passed. GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web instead (used to prove that these checks fail on a damaged copy; the
script says so on its first line, and tools/run_tests.py and tests/test_browser.py remove the variable so that a copy left over on a PC is never judged by mistake).
"""
import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402
import contract  # noqa: E402
import mockdata  # noqa: E402
import selftest_aoi_tab as tab_driver  # noqa: E402  (the test server of the tab: the mock session behind the real rules, plus the real routes of the areas)
import selftest_metrics as sm  # noqa: E402
import synthetic  # noqa: E402
from gazewake import library, server  # noqa: E402

if os.environ.get("GAZEWAKE_SELFTEST_WEB"):
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

PAGE = "static/selftest/aoi.html"
SUITES = ("geometry", "tab", "overlay", "flows")


# ---------------------------------------------------------------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------------------------------------------------------------
class Report:
    def __init__(self, only: str = ""):
        self.rows: list[tuple[str, bool, str]] = []
        self.only = only.lower()

    def wants(self, name: str) -> bool:
        return not self.only or self.only in name.lower()

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append((name, bool(ok), detail))
        detail = detail.replace("\n", " ")
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:200] if ok else detail[:900]}" if detail else ""), flush=True)
        return bool(ok)

    @property
    def failed(self) -> list[tuple[str, bool, str]]:
        return [r for r in self.rows if not r[1]]


# ---------------------------------------------------------------------------------------------------------------------------------
# servers
# ---------------------------------------------------------------------------------------------------------------------------------
def with_request_log(srv):
    """Makes the server write down every request line it receives (srv.requests: [(method, path without the secret)]). What the server saw, not what the page says."""
    base = srv.RequestHandlerClass
    srv.requests = []
    token = srv.url.rstrip("/").rsplit("/", 1)[-1]

    class Logged(base):
        def parse_request(self):
            ok = super().parse_request()
            if ok:
                srv.requests.append((self.command, self.path.replace(f"/t/{token}/", "/")))
            return ok

    srv.RequestHandlerClass = Logged
    return srv


class RealRig:
    """The real GazeWake server with a made-up export of the clip (640 x 480 scene, as tools/e2e.py), started in self-test mode, and a throw-away notes folder."""

    def __init__(self, clip: str, work: Path):
        os.environ["GAZEWAKE_TEST_CLIP"] = clip
        synthetic.SCENE_SIZE = (640, 480)                               # the test clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
        data, pts = synthetic.test_clip()
        zip_path = work / "export.zip"
        synthetic.build_export_zip(str(zip_path), seconds=round(pts[-1] / 1000 + 1), video_bytes=data)
        self.entry = library.make_entry(str(zip_path), label="Synthetic recording", db_path=None)
        notes = work / "annotations"
        notes.mkdir()
        self.notes = notes
        self.srv = server.GazeWakeServer([self.entry], selftest=True, annotations_dir=str(notes))
        with_request_log(self.srv)
        self.srv.start_in_thread()
        self.rid = self.entry.rid
        self.url = self.srv.url

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    # ---- the server's own files, as a program would read them
    def get(self, path: str):
        with urllib.request.urlopen(self.url + path) as r:
            return json.loads(r.read())

    def get_bytes(self, path: str) -> bytes:
        with urllib.request.urlopen(self.url + path) as r:
            return r.read()

    def aoi(self) -> dict:
        return self.get(f"api/rec/{self.rid}/aoi")

    def put(self, areas: list, revision: int | None = None) -> dict:
        """Saves `areas` as a person's other window would (the whole list). The revision is read first unless given."""
        doc = self.aoi()
        body = json.dumps({"revision": doc["revision"] if revision is None else revision, "scene_px": doc["scene_px"], "areas": areas}).encode()
        req = urllib.request.Request(self.url + f"api/rec/{self.rid}/aoi", data=body, method="PUT", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def reset(self):
        self.put([])

    def wait_doc(self, pred, timeout: float = 10.0, what: str = "the areas on the server"):
        """The server's areas as soon as `pred(doc)` holds (the page saves a moment after a change); raises with the last answer otherwise."""
        end = time.time() + timeout
        doc = None
        while time.time() < end:
            doc = self.aoi()
            if pred(doc):
                return doc
            time.sleep(0.1)
        raise cdp.CdpError(f"timed out waiting for {what}; the server has revision {doc and doc['revision']}: {json.dumps(doc and doc['areas'])[:600]}")

    def mark(self) -> int:
        return len(self.srv.requests)

    def settle(self, quiet: float = 0.8, timeout: float = 10.0):
        """Waits until the server has seen no new request for `quiet` seconds."""
        end, last, since = time.time() + timeout, -1, time.time()
        while time.time() < end:
            n = len(self.srv.requests)
            if n != last:
                last, since = n, time.time()
            elif time.time() - since >= quiet:
                return
            time.sleep(0.1)

    def since(self, mark: int) -> list[tuple[str, str]]:
        return list(self.srv.requests[mark:])


# ---------------------------------------------------------------------------------------------------------------------------------
# the suites that run in the page (geometry, tab, overlay)
# ---------------------------------------------------------------------------------------------------------------------------------
def execute(page: "cdp.Page", r: dict) -> None:
    """One request of the overlay cases (aoi_overlay_cases.js, createInputBridge) done with real input."""
    t = r["type"]
    if t == "click":
        page.click_at(r["x"], r["y"], r.get("count", 1))
    elif t == "move":
        page.mouse_move(r["x"], r["y"])
    elif t == "down":
        page.mouse_down(r["x"], r["y"])
    elif t == "up":
        page.mouse_up(r["x"], r["y"])
    elif t == "drag":
        page.drag_path([tuple(p) for p in r["points"]], r.get("steps", 8))
    elif t == "key":
        page.key(r["key"], repeat=r.get("repeat", False))
    elif t == "hold":
        page.key_hold(r["key"], "", r.get("repeats", 3))
    elif t == "viewport":
        page.set_viewport(r["w"], r["h"], r["dpr"])
    else:
        raise cdp.CdpError(f"the page asked for an input this script does not know: {t!r}")


def run_suite(srv, edge: "cdp.Edge", suite: str, size: tuple[int, int], dpr: float, only: str, timeout: int) -> dict | None:
    """Opens aoi.html?suite=<suite> in a fresh page, serves the overlay suite's input requests, waits for the page's result (posted to api/selftest)."""
    query = f"?suite={suite}" + (f"&only={urllib.parse.quote(only)}" if only else "")
    page = edge.new_page()
    try:
        page.set_viewport(size[0], size[1], dpr)
        page.emulate({"prefers-color-scheme": "light"})
        srv.selftest_results.clear()
        page.navigate(srv.url + PAGE + query, wait=60)
        final, seen, end = None, 0, time.time() + timeout
        while final is None and time.time() < end:
            if suite == "overlay":
                try:
                    for r in page.evaluate("(window.__bridge ? window.__bridge.poll() : [])") or []:
                        try:
                            execute(page, r)
                            page.evaluate(f"window.__bridge.resolve({r['id']}, null)")
                        except Exception as e:  # noqa: BLE001  (the case that asked is told, and fails with the reason)
                            page.evaluate(f"window.__bridge.reject({r['id']}, {json.dumps(f'{type(e).__name__}: {e}')})")
                except cdp.CdpError:
                    pass
                time.sleep(0.01)
            else:
                srv.selftest_event.wait(1)
                srv.selftest_event.clear()
            while seen < len(srv.selftest_results):
                item = srv.selftest_results[seen]
                seen += 1
                if item.get("final"):
                    final = item
        return final
    finally:
        page.close()


def report_suite(report: Report, label: str, final: dict | None, texts_lint: bool = False) -> None:
    if final is None:
        report.add(f"{label}: the page reported a result", False, "no result before the time was up")
        return
    tests = final.get("tests", [])
    for t in tests:
        report.add(f"{label}: {t['name']}", t["ok"], t.get("detail") or "")
    if final.get("fatal"):
        report.add(f"{label}: the run went to its end", False, str(final["fatal"]))
    if not tests and not final.get("fatal"):
        report.add(f"{label}: there were cases to run", False, "the page ran no case")
    if texts_lint:
        problems = []
        for item in final.get("texts", []):
            for name, word in contract.banned_hits(item["text"]):
                problems.append(f"'{word}' ({name}) in {item['text'][:90]!r}")
        report.add(f"{label}: the wording of {len(final.get('texts', []))} texts shown passes the banned-word lint of tests/contract.py", not problems and bool(final.get("texts")), "; ".join(problems[:5]))


# ---------------------------------------------------------------------------------------------------------------------------------
# the real viewer, driven with real input
# ---------------------------------------------------------------------------------------------------------------------------------
class Viewer:
    """One page of the real viewer (aoi.html?suite=app) and what a person does with it. Expected values are worked out here, from the page's facts (window, video,
    frame list, session) and never from the editor's own code."""

    def __init__(self, rig: RealRig, edge: "cdp.Edge", size: tuple[int, int], dpr: float, query: str = "", scheme: str = "light"):
        self.rig = rig
        self.page = edge.new_page()
        self.page.set_viewport(size[0], size[1], dpr)
        self.page.emulate({"prefers-color-scheme": scheme})
        self.size, self.dpr = size, dpr
        self.page.navigate(rig.url + PAGE + f"?suite=app&rid={rig.rid}" + query, wait=60)
        state = self.page.wait_for("window.__ready === true ? 'ready' : (window.__sceneError || false)", timeout=60)
        if state != "ready":
            raise cdp.CdpError(f"the viewer did not open: {state}")
        self.page.wait_for("window.__app.ctx.scene && window.__app.ctx.scene.video.readyState >= 2 && window.__app.ctx.scene.rect() !== null", timeout=30)
        self.world = self.js("Array.from(window.__app.ctx.data.world)")
        self.duration = self.js("window.__app.ctx.session.duration_ms")

    def js(self, expr: str, await_promise: bool = False):
        return self.page.evaluate(expr, await_promise=await_promise)

    def reload(self):
        """The person reloads the page (F5): everything starts again from what the server has."""
        self.page.reload(wait=60)
        self.page.wait_for("window.__ready === true", timeout=60)
        self.page.wait_for("window.__app.ctx.scene && window.__app.ctx.scene.video.readyState >= 2 && window.__app.ctx.scene.rect() !== null", timeout=30)

    def close(self):
        try:
            self.page.close()
        except cdp.CdpError:
            pass

    def incidents(self) -> list:
        return self.js("window.__incidents || []")

    # ---- the drawer
    def open_areas(self):
        """The key M opens the analysis drawer; a real click on the tab shows the Areas tab; waits until the tab has loaded its areas and the overlay is ready."""
        self.page.key("m")
        self.page.wait_for("window.__app.ctx.analysis.isOpen === true", timeout=10)
        self.page.click("#an-tab-aoi")
        self.page.wait_for("(() => { const b = document.querySelector('#an-panel-aoi [data-action=new-area]'); return !!b && !b.disabled; })()", timeout=20)
        time.sleep(0.2)

    def button(self, action: str) -> dict:
        return self.js(f"(() => {{ const b = document.querySelector('#an-panel-aoi [data-action=\"{action}\"]'); return b ? {{exists: true, hidden: b.hidden || b.offsetParent === null, disabled: b.disabled}} : {{exists: false, hidden: true, disabled: true}}; }})()")

    def wait_button(self, action: str, enabled: bool = True, timeout: float = 8.0):
        want = "!b.disabled && !b.hidden" if enabled else "b.disabled || b.hidden"
        self.page.wait_for(f"(() => {{ const b = document.querySelector('#an-panel-aoi [data-action=\"{action}\"]'); return !!b && ({want}); }})()", timeout=timeout)

    def press(self, action: str):
        """A real mouse click on a button of the tab (once it is on)."""
        self.wait_button(action)
        self.page.click(f"#an-panel-aoi [data-action=\"{action}\"]")

    # ---- the picture and the clock
    def picture(self) -> dict:
        d = self.js("""(() => { const c = window.__app.ctx, s = c.scene, st = s.stage, b = st.getBoundingClientRect(), v = s.video;
            return {sl: b.left + st.clientLeft, st: b.top + st.clientTop, sw: st.clientWidth, sh: st.clientHeight, vw: v.videoWidth, vh: v.videoHeight,
                    W: c.session.gaze.width_px, H: c.session.gaze.height_px}; })()""")
        k = min(d["sw"] / d["vw"], d["sh"] / d["vh"])                   # "contain": the whole picture, in the middle, bars where it does not fill the stage
        w, h = d["vw"] * k, d["vh"] * k
        return {"left": d["sl"] + (d["sw"] - w) / 2, "top": d["st"] + (d["sh"] - h) / 2, "w": w, "h": h, "W": d["W"], "H": d["H"]}

    def to_page(self, sx: float, sy: float, pic: dict | None = None) -> tuple[float, float]:
        p = pic or self.picture()
        return p["left"] + sx / p["W"] * p["w"], p["top"] + sy / p["H"] * p["h"]

    def to_scene(self, px: float, py: float, pic: dict | None = None) -> tuple[float, float]:
        p = pic or self.picture()
        return (px - p["left"]) / p["w"] * p["W"], (py - p["top"]) / p["h"] * p["H"]

    def showing(self) -> int:
        """The index (in the frame list) of the frame that is showing; -1 while none of the listed frames is."""
        return self.js("window.__app.ctx.data.world.indexOf(window.__app.ctx.scene.frameMs())")

    def defocus(self):
        """Nobody is typing or choosing in a control: the arrow keys and Home belong to the player (on a tab button they would choose another tab, in the list of areas
        another area)."""
        self.js("(() => { const a = document.activeElement; if (a && a !== document.body && a.tagName !== 'CANVAS') a.blur(); })()")

    def home(self):
        self.defocus()
        self.page.key("Home")
        self.page.wait_for("window.__app.ctx.scene.frameMs() === window.__app.ctx.data.world[0]", timeout=10)
        time.sleep(0.2)

    def goto(self, k: int):
        """The frame k, reached with the arrow keys (as a person steps) and waited for until the picture shows it."""
        self.defocus()
        have = self.showing()
        if have < 0:
            raise cdp.CdpError("no frame of the list is showing")
        for _ in range(abs(k - have)):
            self.page.key("ArrowRight" if k > have else "ArrowLeft")
        self.page.wait_for(f"window.__app.ctx.scene.frameMs() === window.__app.ctx.data.world[{k}]", timeout=15)
        time.sleep(0.15)                                                # (the overlay draws after the frame callback)

    def settled_frame(self) -> int:
        """The frame that shows once it has stopped changing (the picture follows a seek a moment later)."""
        end, last = time.time() + 15, -2
        while time.time() < end:
            k = self.showing()
            if k >= 0 and k == last:
                return k
            last = k
            time.sleep(0.3)
        raise cdp.CdpError("the picture did not settle on a frame")

    def playing(self) -> bool:
        return self.js("window.__app.ctx.clock.playing")

    def stamp(self, k: int) -> float:
        """The time of frame k as a keyframe stores it: milliseconds, rounded to 0.001."""
        return round(self.world[k], 3)


def close_to(a, b, tol: float) -> bool:
    return abs(a - b) <= tol


def point_error(points, want) -> float:
    return max((max(abs(p[0] - w[0]), abs(p[1] - w[1])) for p, w in zip(points, want)), default=math.inf) if len(points) == len(want) else math.inf


# ---------------------------------------------------------------------------------------------------------------------------------
# the stories
# ---------------------------------------------------------------------------------------------------------------------------------
FRACTIONS = [(0.30, 0.30), (0.70, 0.32), (0.68, 0.70), (0.32, 0.68)]
ID_RULE = re.compile(r"^[a-z0-9]{4,12}$")
UUID_SHAPE = re.compile(r"^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$")


def story(report: Report, name: str, fn, *args) -> None:
    """Runs one story; a story that raises (the browser did not answer as expected) is one failed check, and the rest go on."""
    if not report.wants(name):
        return
    t0 = time.time()
    try:
        fn(report, *args)
    except (cdp.CdpError, OSError, KeyError, IndexError, TypeError, ValueError, urllib.error.URLError) as e:
        report.add(f"{name}: the browser did not answer as expected", False, f"{type(e).__name__}: {e}")
    print(f"        ({name}: {time.time() - t0:.0f} s)", flush=True)


def draw_polygon(v: Viewer, fractions=FRACTIONS, keep_open: bool = False) -> dict:
    """New area (a real click on the button), one real click per corner, Enter. -> {sent: [[sx, sy], ...] the scene position of each click by the formula worked out
    here from the click that was sent, playing: the clock's state after every click, k: the frame that was showing}"""
    pic = v.picture()
    k = v.showing()
    v.press("new-area")
    v.page.wait_for("document.activeElement && document.activeElement.classList.contains('aoi-layer')", timeout=5)
    sent, playing = [], []
    for fx, fy in fractions:
        px, py = v.to_page(fx * pic["W"], fy * pic["H"], pic)
        v.page.click_at(px, py)
        sent.append(v.to_scene(px, py, pic))
        playing.append(v.playing())
    if not keep_open:
        v.page.key("Enter")
    return {"sent": sent, "playing": playing, "k": k, "pic": pic}


def story_draw(report: Report, rig: RealRig, edge, size, dpr: float, label: str):
    rig.reset()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        pic = v.picture()
        # the control: with nothing armed a click on the picture is the player's own (it plays); the same click on the armed canvas must not
        cx, cy = pic["left"] + pic["w"] / 2, pic["top"] + pic["h"] / 2
        v.page.click_at(cx, cy)
        v.page.wait_for("window.__app.ctx.clock.playing === true", timeout=5)
        v.page.key(" ")
        v.page.wait_for("window.__app.ctx.clock.playing === false", timeout=5)
        report.add(f"{label}: control: with nothing armed a click on the picture plays the video (so that 'does not play' below can fail)", True)
        # a real click on the scrub bar puts the clock BETWEEN two frames, so that the clock and the frame that shows are different numbers
        bar = v.js("(() => { const r = document.querySelector('.scrub').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()")
        v.page.click_at(bar[0] + bar[2] * 0.37, bar[1] + bar[3] / 2)
        v.page.wait_for("window.__app.ctx.clock.t > 1000", timeout=5)
        k = v.settled_frame()
        clock_t = v.js("window.__app.ctx.clock.t")
        report.add(f"{label}: premise: the clock ({clock_t:.3f} ms) lies between two frames, so the frame that shows (frame {k}, {v.stamp(k)} ms) is not the clock",
                   k > 0 and abs(clock_t - v.world[k]) > 0.5, f"clock {clock_t}, showing frame stamp {v.world[k]}")
        d = draw_polygon(v)
        doc = rig.wait_doc(lambda x: len(x["areas"]) == 1 and len(x["areas"][0]["keyframes"]) == 1, what="the new area")
        area = doc["areas"][0]
        kf = area["keyframes"][0]
        err = point_error(kf["points"], d["sent"])
        report.add(f"{label}: four real clicks and Enter save corners that equal the formula (click position, picture rectangle, scene size) within 0.1 px",
                   err <= 0.1 and len(kf["points"]) == 4, f"worst difference {err:.3f} px; picture {pic['w']:.1f} x {pic['h']:.1f} css px at {pic['left']:.1f}, {pic['top']:.1f}; scene {pic['W']} x {pic['H']}")
        report.add(f"{label}: the clicks on the armed picture did not play or pause the video", d["playing"] == [False] * 4 and v.playing() is False and v.js("window.__app.ctx.scene.video.paused") is True,
                   f"playing after each click: {d['playing']}")
        report.add(f"{label}: the first keyframe is at the stamp of the frame that was showing (not the clock), and the area is in the saved file with a plain id",
                   kf["t_ms"] == v.stamp(d["k"]) and kf["t_ms"] != round(clock_t, 3) and ID_RULE.match(area["id"]) and not UUID_SHAPE.match(area["id"]) and kf["gap_after"] is False,
                   f"keyframe {kf['t_ms']}, frame {d['k']} = {v.stamp(d['k'])}, clock {clock_t}; id {area['id']}")
        listed = v.js("document.querySelectorAll('#an-panel-aoi .ao-item').length")
        report.add(f"{label}: the new area is in the list in the tab", listed == 1, f"{listed} in the list")
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()


def story_drawing_buttons(report: Report, rig: RealRig, edge, size, dpr: float):
    """The three buttons that belong to drawing, each pressed with a real mouse click: 'Remove last corner', 'Finish' and 'Cancel drawing'. (The keys Backspace, Enter and
    Escape do the same; the other stories use the keys.)"""
    label = "drawing buttons"
    rig.reset()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        pic = v.picture()
        spots = [(0.25, 0.25), (0.75, 0.30), (0.70, 0.75), (0.45, 0.80)]                     # the third one is clicked and taken back; the fourth takes its place
        pages = [v.to_page(fx * pic["W"], fy * pic["H"], pic) for fx, fy in spots]
        v.press("new-area")
        v.wait_button("finish", enabled=False)                                                  # (shown while drawing, but off until three corners are clicked)
        v.page.click_at(*pages[0])
        v.page.click_at(*pages[1])
        off_with_two = v.button("finish")["disabled"] is True
        v.page.click_at(*pages[2])
        v.wait_button("finish")
        v.press("remove-corner")                                                                # a real click on the button: the corner clicked last is gone
        v.wait_button("finish", enabled=False)
        off_after_remove = v.button("finish")["disabled"] is True
        report.add(f"{label}: 'Finish' is off with two corners, on with three, and off again after 'Remove last corner' took the third back", off_with_two and off_after_remove,
                   f"off with two: {off_with_two}; off after the removal: {off_after_remove}")
        v.page.click_at(*pages[3])
        v.press("finish")                                                                       # a real click on the button
        doc = rig.wait_doc(lambda x: len(x["areas"]) == 1 and len(x["areas"][0]["keyframes"]) == 1, what="the area finished with the button")
        got = doc["areas"][0]["keyframes"][0]["points"]
        want = [v.to_scene(*pages[i], pic) for i in (0, 1, 3)]
        err = point_error(got, want)
        report.add(f"{label}: clicking 'Finish' makes the area from the corners that are left (the removed corner is not in it, the new one is), within 0.1 px of the formula",
                   len(got) == 3 and err <= 0.1, f"{len(got)} corners, worst difference {err:.3f} px")
        report.add(f"{label}: neither the corner clicks nor the buttons played or paused the video", v.playing() is False and v.js("window.__app.ctx.scene.video.paused") is True)
        report.add(f"{label}: after 'Finish' the buttons of drawing are gone and 'New area' is on again", v.button("finish")["hidden"] and v.button("cancel")["hidden"] and v.button("new-area")["disabled"] is False,
                   f"finish {v.button('finish')}, cancel {v.button('cancel')}, new area {v.button('new-area')}")
        # 'Cancel drawing' throws the corners away: nothing new is saved
        before = rig.aoi()
        v.press("new-area")
        v.page.click_at(*v.to_page(0.2 * pic["W"], 0.2 * pic["H"], pic))
        v.page.click_at(*v.to_page(0.8 * pic["W"], 0.2 * pic["H"], pic))
        v.press("cancel")
        v.wait_button("finish", enabled=False)
        time.sleep(1.2)                                                                         # (a wait for something NOT to happen: the model saves 0.4 s after a change)
        after = rig.aoi()
        report.add(f"{label}: 'Cancel drawing' leaves the drawing mode and saves nothing (the server's file is the same, revision {before['revision']})",
                   after["areas"] == before["areas"] and after["revision"] == before["revision"] and v.button("cancel")["hidden"] and v.button("new-area")["disabled"] is False,
                   f"revision {before['revision']} then {after['revision']}; areas equal {after['areas'] == before['areas']}")
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()


def story_names_are_text(report: Report, rig: RealRig, edge, size, dpr: float):
    """The name of an area is text that a person typed. Here it is HTML with an image whose error handler would run a script: it must be shown as the letters it is made
    of, in the list, the table, the choice of the heat map and the box of the name, and nothing in the page may be built from it."""
    label = "names are text"
    rig.reset()
    evil = "<img src=x onerror=\"window.__pwned=1\"><b>Shop</b> & \"co\""
    probe = Viewer(rig, edge, size, dpr)
    ends = [0, round(probe.duration, 3)]
    probe.close()
    rig.put([whole("xevil001", evil, ends, square(100, 100, 400, 300)), whole("xplain01", "Plain", ends, square(300, 200, 600, 450))])
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        choose(v, "xevil001")
        v.page.wait_for("!!document.querySelector('#an-panel-aoi table.ao-table')", timeout=30)
        v.page.wait_for("document.querySelector('#an-panel-aoi .gz-summary') && document.querySelector('#an-panel-aoi .gz-summary').textContent.length > 0", timeout=30)
        facts = v.js("""(() => { const p = document.querySelector('#an-panel-aoi'); const text = (s) => { const n = p.querySelector(s); return n ? n.textContent : null; };
            return {pwned: window.__pwned === undefined, row: text('.ao-item[data-id="xevil001"] .ao-item-name'), head: text('.ao-areahead[data-id="xevil001"]'), input: (p.querySelector('.ao-input') || {}).value,
                    options: [...p.querySelectorAll('select option')].map((o) => o.textContent), caption: (p.querySelector('canvas.gz-canvas') || {getAttribute: () => ''}).getAttribute('aria-label'),
                    made: p.querySelectorAll('img, script, iframe, object, embed, [onerror], [onload]').length, bolds: [...p.querySelectorAll('b')].map((b) => b.textContent)}; })()""")
        report.add(f"{label}: the name with markup in it is shown as the letters it is made of in the list, the table head and the box of the name",
                   facts["row"] == evil and evil in (facts["head"] or "") and facts["input"] == evil, f"list {facts['row']!r}; table head {facts['head']!r}; box {facts['input']!r}")
        report.add(f"{label}: the choices (colour, heat map) and the words of the heat map hold the name as text", sum(1 for o in facts["options"] if o == evil) >= 1 and evil in (facts["caption"] or ""),
                   f"options {facts['options']}; caption {str(facts['caption'])[:120]!r}")
        report.add(f"{label}: no image, script, frame or handler was made from the name, and its error handler never ran", facts["pwned"] is True and facts["made"] == 0 and "Shop" not in facts["bolds"],
                   f"__pwned unset {facts['pwned']}; elements made: {facts['made']}; bold elements {facts['bolds']}")
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()


STORE = "window.__app.panels.lanes.annotations.store"
LAYER_PIXELS = "(() => { const c = document.querySelector('canvas.aoi-layer'); if (!c) return -1; const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; })()"


def story_enter_and_annotation(report: Report, rig: RealRig, edge, size, dpr: float):
    label = "Enter with an annotation selected"
    rig.reset()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        v.page.wait_for(f"{STORE}.loaded === true", timeout=10)
        note = v.js(f"{STORE}.add({{t0_ms: window.__app.ctx.data.world[30], t1_ms: null, label: 'Sun'}}).id")
        v.js("(() => { const a = document.activeElement; if (a && a !== document.body) a.blur(); })()")
        selected = v.js(f"{STORE}.selectedId") == note
        # the control: nothing is armed, so Enter belongs to the annotations and opens the editor of the selected one
        v.page.key("Enter")
        opened = v.js("document.querySelectorAll('.gw-pop').length")
        report.add(f"{label}: control: with an annotation selected and nothing armed, Enter opens the annotation editor (so that 'does not open' below can fail)", selected and opened == 1, f"selected {selected}, editors open {opened}")
        v.js(f"window.__app.panels.lanes.annotations.closePopups(); {STORE}.select({json.dumps(note)})")
        draw_polygon(v, fractions=[(0.30, 0.30), (0.70, 0.30), (0.50, 0.72)], keep_open=True)
        v.page.key("Enter")
        doc = rig.wait_doc(lambda x: len(x["areas"]) == 1, what="the polygon finished with Enter")
        editors = v.js("document.querySelectorAll('.gw-pop').length")
        still = v.js(f"{STORE}.selectedId") == note and v.js(f"{STORE}.items().length") == 1 and v.js(f"{STORE}.items()[0].label") == "Sun"
        corners = len(doc["areas"][0]["keyframes"][0]["points"])
        report.add(f"{label}: Enter finishes the polygon (three corners saved) and the annotation editor does not open; the annotation stays selected and unchanged",
                   corners == 3 and editors == 0 and still, f"corners {corners}, editors open {editors}, annotation untouched {still}")
        v.js(f"{STORE}.remove({json.dumps(note)})")
    finally:
        v.close()


def story_keyframes(report: Report, rig: RealRig, edge, size, dpr: float):
    label = "keyframes"
    rig.reset()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        v.home()
        v.press("new-area")                                              # (the layer exists once the first area is begun; nothing is drawn on it yet)
        before = v.js(LAYER_PIXELS)
        v.page.key("Escape")
        draw_polygon(v)
        doc = rig.wait_doc(lambda x: len(x["areas"]) == 1, what="the new area")
        aid = doc["areas"][0]["id"]
        p0 = doc["areas"][0]["keyframes"][0]["points"]
        pic = v.picture()
        density = v.js("document.querySelector('#an-panel-aoi').textContent.includes('a fast turn of the head needs many keyframes close together')")
        report.add(f"{label}: the tab says in plain words that a fast turn of the head needs many keyframes close together", density is True)

        def grab(point, dx, dy):
            x, y = v.to_page(point[0], point[1], pic)
            v.page.drag(x, y, x + dx, y + dy)
            return v.to_scene(x + dx, y + dy, pic)

        # ---- extend by dragging a corner of the dashed ghost at frame 7
        v.goto(7)
        moved = grab(p0[2], -22, 17)
        doc = rig.wait_doc(lambda x: len(x["areas"][0]["keyframes"]) == 2, what="a second keyframe from the drag at frame 7")
        k = doc["areas"][0]["keyframes"]
        want = [list(p) for p in p0]
        want[2] = list(moved)
        report.add(f"{label}: dragging a corner of the dashed ghost after the last keyframe makes a keyframe at the frame that shows (7), the other corners as the nearest shape, the dragged corner where it was dropped",
                   [x["t_ms"] for x in k] == [v.stamp(0), v.stamp(7)] and point_error(k[1]["points"], want) <= 0.1 and k[0]["points"] == p0 and [x["gap_after"] for x in k] == [False, False],
                   f"times {[x['t_ms'] for x in k]} (frames 0 and 7: {v.stamp(0)}, {v.stamp(7)}); worst difference {point_error(k[1]['points'], want):.3f} px")
        p7 = k[1]["points"]

        # ---- drag a corner between the two keyframes: the shape on the screen is the straight-line mix, the new keyframe keeps the other corners as they were on the screen
        v.goto(3)
        f = (v.stamp(3) - v.stamp(0)) / (v.stamp(7) - v.stamp(0))
        shape3 = [[(1 - f) * a[0] + f * b[0], (1 - f) * a[1] + f * b[1]] for a, b in zip(p0, p7)]
        moved = grab(shape3[0], 26, 15)
        doc = rig.wait_doc(lambda x: len(x["areas"][0]["keyframes"]) == 3, what="a keyframe from the drag at frame 3")
        k = doc["areas"][0]["keyframes"]
        want = [list(p) for p in shape3]
        want[0] = list(moved)
        report.add(f"{label}: dragging a corner between two keyframes (frame 3) adds a keyframe at that frame; the other corners are where the screen showed them (straight-line mix, fraction {f:.4f})",
                   [x["t_ms"] for x in k] == [v.stamp(0), v.stamp(3), v.stamp(7)] and point_error(k[1]["points"], want) <= 0.1 and k[0]["points"] == p0 and k[2]["points"] == p7,
                   f"times {[x['t_ms'] for x in k]}; worst difference {point_error(k[1]['points'], want):.3f} px")

        # ---- extend past the last keyframe with the button
        v.goto(12)
        v.press("add-keyframe")
        doc = rig.wait_doc(lambda x: len(x["areas"][0]["keyframes"]) == 4, what="a keyframe from the button at frame 12")
        k = doc["areas"][0]["keyframes"]
        report.add(f"{label}: 'Add keyframe here (copy nearest shape)' after the last keyframe extends the area (frame 12, the shape of the last keyframe)",
                   k[3]["t_ms"] == v.stamp(12) and k[3]["points"] == p7 and [x["gap_after"] for x in k] == [False] * 4, f"times {[x['t_ms'] for x in k]}")

        # ---- the area leaves the picture after frame 7, so it is away until frame 12 (the frame where it is back) and then extends to frame 20
        v.goto(7)
        v.press("leaves")
        doc = rig.wait_doc(lambda x: any(y["gap_after"] for y in x["areas"][0]["keyframes"]), what="the gap after frame 7")
        v.goto(20)
        v.press("add-keyframe")
        doc = rig.wait_doc(lambda x: len(x["areas"][0]["keyframes"]) == 5, what="a keyframe from the button at frame 20")
        k = doc["areas"][0]["keyframes"]
        report.add(f"{label}: 'Area leaves the picture after this frame' at frame 7 makes a gap until frame 12; the area then extends to frame 20 (two runs of presence)",
                   [x["t_ms"] for x in k] == [v.stamp(i) for i in (0, 3, 7, 12, 20)] and [x["gap_after"] for x in k] == [False, False, True, False, False] and k[4]["points"] == p7,
                   f"times {[x['t_ms'] for x in k]}, gap_after {[x['gap_after'] for x in k]}")
        # the server's own numbers take the two runs of presence: 0 to 7 and 12 to 20
        m = rig.get(f"api/rec/{rig.rid}/aoi/metrics?t0=0&t1={round(v.duration, 3)}")
        want_s = ((v.stamp(7) - v.stamp(0)) + (v.stamp(20) - v.stamp(12))) / 1000.0
        got_s = m["areas"][0]["present_s"]
        report.add(f"{label}: the engine of the server counts the time in view as the two runs made in the editor (frames 0 to 7 and 12 to 20)", close_to(got_s, want_s, 0.0015), f"present_s {got_s}, worked out here {want_s:.4f}")

        # ---- the buttons that move between keyframes and remove one
        v.goto(7)
        v.press("prev-keyframe")
        v.page.wait_for("window.__app.ctx.scene.frameMs() === window.__app.ctx.data.world[3]", timeout=10)
        v.press("next-keyframe")
        v.page.wait_for("window.__app.ctx.scene.frameMs() === window.__app.ctx.data.world[7]", timeout=10)
        v.press("next-keyframe")
        v.page.wait_for("window.__app.ctx.scene.frameMs() === window.__app.ctx.data.world[12]", timeout=10)
        report.add(f"{label}: 'Previous keyframe' and 'Next keyframe' take the picture to the frames of the neighbouring keyframes (7 to 3, 3 to 7, 7 to 12)", True)
        v.goto(3)
        v.press("remove-keyframe")
        doc = rig.wait_doc(lambda x: len(x["areas"][0]["keyframes"]) == 4, what="the keyframe at frame 3 removed")
        k = doc["areas"][0]["keyframes"]
        report.add(f"{label}: 'Remove this keyframe' at frame 3 takes that keyframe out and leaves the others (and the gap) as they were",
                   [x["t_ms"] for x in k] == [v.stamp(i) for i in (0, 7, 12, 20)] and [x["gap_after"] for x in k] == [False, True, False, False], f"times {[x['t_ms'] for x in k]}")

        # ---- delete with undo
        saved = rig.aoi()
        v.press("delete-area")
        gone = rig.wait_doc(lambda x: x["areas"] == [], what="the area deleted")
        listed0 = v.js("document.querySelectorAll('#an-panel-aoi .ao-item').length")
        v.press("undo")
        back = rig.wait_doc(lambda x: len(x["areas"]) == 1, what="the area back after Undo")
        listed1 = v.js("document.querySelectorAll('#an-panel-aoi .ao-item').length")
        report.add(f"{label}: Delete area takes the area out of the list and the saved file; Undo brings back exactly the same area (same id, name, keyframes and gap) in both",
                   listed0 == 0 and listed1 == 1 and back["areas"] == saved["areas"] and back["revision"] == gone["revision"] + 1 and gone["revision"] == saved["revision"] + 1,
                   f"list {listed0} then {listed1}; revisions {saved['revision']} > {gone['revision']} > {back['revision']}; same areas {back['areas'] == saved['areas']}")
        # ---- and after a reload the areas are drawn again from the server's file
        v.reload()
        v.open_areas()
        ids = v.js("[...document.querySelectorAll('#an-panel-aoi .ao-item')].map((n) => n.dataset.id)")
        pixels_after = v.js(LAYER_PIXELS)
        report.add(f"{label}: after a reload the areas come back from the server: the same id in the list, and the outline is drawn on the picture again (a layer with nothing to draw has no pixels)",
                   ids == [aid] and before == 0 and pixels_after > 200, f"ids {ids} (want {[aid]}); layer pixels with nothing drawn {before}, after the reload {pixels_after}")
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()


def rename(v: Viewer, text: str):
    """Types a new name for the chosen area: a real click into the name box, the old name selected, then the text typed in (Input.insertText: what typing does)."""
    v.page.click("#an-panel-aoi .ao-input")
    v.js("document.querySelector('#an-panel-aoi .ao-input').select()")
    v.page.call("Input.insertText", {"text": text})
    v.page.key("Enter")                                                 # (the name is taken when the box is left or Enter is pressed)


def choose(v: Viewer, area_id: str):
    """A real click on the area's row in the list of the tab."""
    v.page.click(f"#an-panel-aoi .ao-item[data-id=\"{area_id}\"]")
    v.page.wait_for(f"(() => {{ const n = document.querySelector('#an-panel-aoi .ao-item[data-id=\"{area_id}\"]'); return !!n && n.getAttribute('aria-selected') === 'true'; }})()", timeout=5)
    time.sleep(0.15)


def whole(area_id: str, label: str, stamps, points, gaps=None) -> dict:
    return {"id": area_id, "label": label, "keyframes": [{"t_ms": t, "gap_after": bool(gaps[i]) if gaps else False, "points": [list(p) for p in points]} for i, t in enumerate(stamps)]}


def square(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def story_conflict(report: Report, rig: RealRig, edge, size, dpr: float):
    label = "two windows"
    rig.reset()
    a = Viewer(rig, edge, size, dpr)
    b = Viewer(rig, edge, size, dpr)
    try:
        rig.put([whole("xshop01", "Shop window", [0, round(a.duration, 3)], square(100, 100, 300, 250))])
        for x in (a, b):
            x.page.bring_to_front()                                     # (a page behind another one runs its timers slowly: each window is brought forward before it is used)
            x.open_areas()
            choose(x, "xshop01")
        # window A saves a new name first
        a.page.bring_to_front()
        rename(a, "Bakery window")
        doc1 = rig.wait_doc(lambda x: x["areas"] and x["areas"][0]["label"] == "Bakery window", what="the new name saved by window A")
        # window B has not heard of it: it draws a new area and tries to save with the old revision
        b.page.bring_to_front()
        draw_polygon(b, fractions=[(0.2, 0.2), (0.5, 0.2), (0.35, 0.6)])
        b.page.wait_for("document.querySelector('#an-panel-aoi .ao-save').dataset.state === 'conflict'", timeout=15)
        status = b.js("document.querySelector('#an-panel-aoi .ao-save-text').textContent")
        banner = b.js("(() => { const c = document.querySelector('#an-panel-aoi .ao-conflict'); return {shown: !c.hidden && c.offsetParent !== null, text: c.textContent, put: !!c.querySelector('[data-action=put-back]'), leave: !!c.querySelector('[data-action=leave-out]')}; })()")
        names_b = b.js("[...document.querySelectorAll('#an-panel-aoi .ao-item')].map((n) => n.dataset.id)")
        label_b = b.js("(document.querySelector('#an-panel-aoi .ao-item[data-id=\"xshop01\"]') || {textContent: ''}).textContent")
        on_server = rig.aoi()
        report.add(f"{label}: the second window's save is refused, and it says so in plain words: the areas were changed somewhere else, the newer version is loaded, its own changes are kept aside",
                   "somewhere else" in status and banner["shown"] and "kept aside" in banner["text"] and banner["put"] and banner["leave"],
                   f"status: {status[:140]!r}; banner shown {banner['shown']}")
        report.add(f"{label}: the second window shows the first window's version (one area, named 'Bakery window'), and the server's file is exactly the first window's (the refused save changed nothing)",
                   names_b == ["xshop01"] and label_b.startswith("Bakery window") and on_server["revision"] == doc1["revision"] and [x["id"] for x in on_server["areas"]] == ["xshop01"] and on_server["areas"][0]["label"] == "Bakery window",
                   f"window B list {names_b}, entry {label_b[:40]!r}; server revision {on_server['revision']} (window A's save made {doc1['revision']})")
        b.press("put-back")
        doc2 = rig.wait_doc(lambda x: len(x["areas"]) == 2, what="the kept-aside area put back")
        report.add(f"{label}: 'Put my changes back' saves the second window's new area together with the first window's name (two areas; 'Bakery window' is kept; one more revision)",
                   [x["id"] for x in doc2["areas"]][0] == "xshop01" and doc2["areas"][0]["label"] == "Bakery window" and doc2["revision"] == doc1["revision"] + 1
                   and b.js("document.querySelector('#an-panel-aoi .ao-conflict').hidden") is True,
                   f"areas {[(x['id'], x['label']) for x in doc2['areas']]}, revision {doc1['revision']} then {doc2['revision']}")
        # window A is now the one that is behind: its next save is refused, and this time it leaves its change out
        a.page.bring_to_front()
        rename(a, "Bakery door")
        a.page.wait_for("document.querySelector('#an-panel-aoi .ao-save').dataset.state === 'conflict'", timeout=15)
        a.press("leave-out")
        a.page.wait_for("document.querySelector('#an-panel-aoi .ao-conflict').hidden === true", timeout=5)
        time.sleep(1.5)                                                 # (a wait for something NOT to happen: the model saves 0.4 s after a change, so 1.5 s is plenty)
        final = rig.aoi()
        names_a = a.js("[...document.querySelectorAll('#an-panel-aoi .ao-item')].map((n) => n.dataset.id)")
        state_a = a.js("document.querySelector('#an-panel-aoi .ao-save').dataset.state")
        report.add(f"{label}: 'Leave them out' forgets the refused rename: the server keeps 'Bakery window' and its revision, the window shows both areas and no banner",
                   final["areas"] == doc2["areas"] and final["revision"] == doc2["revision"] and names_a == [x["id"] for x in doc2["areas"]] and state_a in ("saved", "idle"),
                   f"server label {final['areas'][0]['label']!r}, revision {final['revision']} (want {doc2['revision']}); window A list {names_a}, state {state_a}")
        for x in (a, b):
            inc = x.incidents()
            report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in a window", not inc, " | ".join(inc[:3]))
    finally:
        a.close()
        b.close()


CELLS_JS = """(() => {
  const wrap = document.querySelector('#an-panel-aoi .ao-tablewrap'); const t = wrap && wrap.querySelector('table.ao-table'); if (!t) return null;
  const mode = wrap.dataset.mode; const rows = {};
  if (mode === 'rows') {
    const fields = [...t.querySelectorAll('thead th[data-field]')].map((th) => th.dataset.field);
    for (const tr of t.querySelectorAll('tbody tr')) { const id = tr.querySelector('th.ao-areahead').dataset.id; const tds = [...tr.querySelectorAll('td')]; rows[id] = Object.fromEntries(fields.map((f, i) => [f, tds[i].textContent])); }
  } else {
    const ids = [...t.querySelectorAll('thead th.ao-areahead')].map((th) => th.dataset.id); ids.forEach((id) => { rows[id] = {}; });
    for (const tr of t.querySelectorAll('tbody tr')) { const f = tr.querySelector('th[data-field]').dataset.field; const tds = [...tr.querySelectorAll('td')]; ids.forEach((id, i) => { rows[id][f] = tds[i].textContent; }); }
  }
  return {mode, rows};
})()"""
COUNT_FIELDS = ("keyframes", "valid_samples_present", "hit_samples", "fixations_while_present", "total_fixations", "visits", "revisits")
PERCENT_FIELDS = ("share_of_view_in_area", "gaze_share_fraction")
NUMBER_FIELDS = ("present_s", "dwell_ms", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms")


def cell_problem(field: str, text: str, value) -> str | None:
    """None when the text of a cell is the server's number written to the precision the cell shows (a count exactly, the rest to half of the last digit), else the reason."""
    text = text.strip()
    if value is None:
        return None if text == "no data" else f"the server has no number, the cell says {text!r}"
    if field in COUNT_FIELDS:
        return None if text == str(int(round(value))) else f"{text!r} is not the count {value}"
    scale = 100.0 if field in PERCENT_FIELDS else 1.0
    unit = " %" if field in PERCENT_FIELDS else (" s" if field == "present_s" else "")
    if unit and not text.endswith(unit):
        return f"{text!r} lacks the unit {unit.strip()!r}"
    body = text[: len(text) - len(unit)] if unit else text
    try:
        shown = float(body)
    except ValueError:
        return f"{text!r} is not a number (the server says {value})"
    places = len(body.split(".")[1]) if "." in body else 0
    return None if abs(shown - value * scale) <= 0.5 * 10 ** -places + 1e-9 else f"{text!r} is not {value * scale} to {places} places"


def table_problems(cells: dict, answer: dict) -> tuple[list[str], int]:
    """Every cell of the table in the page against the server's answer for the same stretch, matched by area id. -> (problems, number of cells compared)"""
    problems, compared = [], 0
    ids = [a["id"] for a in answer["areas"]]
    if sorted(cells["rows"]) != sorted(ids):
        return [f"the table has the areas {sorted(cells['rows'])}, the answer has {sorted(ids)}"], 0
    for a in answer["areas"]:
        for field in COUNT_FIELDS + PERCENT_FIELDS + NUMBER_FIELDS:
            text = cells["rows"][a["id"]].get(field)
            if text is None:
                problems.append(f"{a['id']}: no cell for {field}")
                continue
            bad = cell_problem(field, text, a.get(field))
            compared += 1
            if bad:
                problems.append(f"{a['id']} {field}: {bad}")
    return problems, compared


def last_request(rig: RealRig, mark: int, part: str) -> str | None:
    paths = [p for _m, p in rig.since(mark) if part in p]
    return paths[-1].lstrip("/") if paths else None


def wait_request(rig: RealRig, mark: int, *parts: str, timeout: float = 20.0) -> str:
    """The newest request since `mark` whose address holds all of `parts`, waiting for it (and then for the server to be quiet, so that it is the last of its kind).
    Raises when none comes: a number or a picture is never compared with an older request's answer."""
    end = time.time() + timeout
    while time.time() < end:
        if any(all(x in p for x in parts) for _m, p in rig.since(mark)):
            rig.settle(0.8)
            found = [p for _m, p in rig.since(mark) if all(x in p for x in parts)]
            return found[-1].lstrip("/")
        time.sleep(0.1)
    raise cdp.CdpError(f"the server saw no request with {parts} within {timeout:.0f} s; it saw {[p for _m, p in rig.since(mark)][-6:]}")


def numbers_areas(dur: float) -> list[dict]:
    ends = [0, round(dur, 3)]
    return [
        whole("nleft001", "Left half", ends, square(0, 0, 320, 480)),
        whole("ncentre1", "Centre", ends, square(160, 120, 480, 360)),
        whole("nstrip01", "Top strip", ends, square(0, 0, 640, 100)),
        {"id": "nmoving1", "label": "Moving", "keyframes": [{"t_ms": ends[0], "gap_after": False, "points": [[0, 480], [200, 480], [100, 300]]},
                                                            {"t_ms": ends[1], "gap_after": False, "points": [[440, 180], [640, 180], [540, 0]]}]},
        whole("ncorner1", "Corner", ends, square(0, 0, 40, 40)),
    ]


def story_numbers(report: Report, rig: RealRig, edge, size, dpr: float):
    label = "numbers"
    rig.reset()
    probe = Viewer(rig, edge, size, dpr)
    dur = probe.duration
    probe.close()
    areas = numbers_areas(dur)
    rig.put(areas)
    mark = rig.mark()
    v = Viewer(rig, edge, size, dpr)
    folder = tempfile.mkdtemp(prefix="gazewake_aoi_all_dl_")
    try:
        v.open_areas()
        v.page.wait_for("!!document.querySelector('#an-panel-aoi table.ao-table')", timeout=30)
        path = wait_request(rig, mark, "/aoi/metrics")
        answer = rig.get(path) if path else None
        cells = v.js(CELLS_JS)
        report.add(f"{label}: the Areas tab asked the server for the numbers of the stretch it shows", bool(path and answer), f"request: {path}")
        by_id = {a["id"]: a for a in answer["areas"]}
        hits = [a["hit_samples"] for a in answer["areas"]]
        left = by_id["nleft001"]
        report.add(f"{label}: premise: the made-up areas give different, non-degenerate numbers (the left half has some of the counted samples, not all and not none)",
                   0 < left["hit_samples"] < left["valid_samples_present"] and len(set(hits)) >= 3, f"hit samples {dict(zip(by_id, hits))}; counted while in view {left['valid_samples_present']}")
        problems, compared = table_problems(cells, answer)
        report.add(f"{label}: five areas are shown as rows (more than three), and every one of the {compared} cells equals the server's number for the same stretch (counts exactly, the rest to the digits shown)",
                   cells["mode"] == "rows" and not problems and compared == 5 * 14, f"mode {cells['mode']}; {len(problems)} problems: {'; '.join(problems[:4])}")
        # the words of the whole panel: banned words and 'looked at'
        panel_text = v.js("document.querySelector('#an-panel-aoi').innerText")
        bad_words = [f"{word} ({name})" for name, word in contract.banned_hits(panel_text)]
        said = [m for m in re.findall(r"\b(looked|looking at|look at|hit rate|attention|watched|stared|saw)\b", panel_text, flags=re.I)]
        report.add(f"{label}: the words of the tab with the server's real answer: no banned word, nothing 'looked at', the standing sentences (unchecked match of gaze and picture; blinks) are there",
                   not bad_words and not said and "has not yet been checked on real recordings" in panel_text and "blinks" in panel_text.lower() and "inside the area" in panel_text,
                   f"banned {bad_words}; wording {said}")
        report.add(f"{label}: next to the CSV button the tab says where the file goes (the browser's download folder) and that it should be moved to the protected project folder and the download deleted",
                   "download folder" in panel_text and "protected project folder" in panel_text and "delete the download" in panel_text, "")
        # the CSV button: a real download, byte for byte the server's file
        v.page.allow_downloads(folder)
        v.press("download-csv")
        target = Path(folder) / "gazewake_aoi.csv"
        for _ in range(100):
            if target.exists() and target.stat().st_size > 0 and not list(Path(folder).glob("*.crdownload")):
                break
            time.sleep(0.1)
        served = rig.get_bytes(f"api/rec/{rig.rid}/export/aoi.csv")
        got = target.read_bytes() if target.exists() else b""
        report.add(f"{label}: the CSV button downloads gazewake_aoi.csv, byte for byte the server's file (byte order mark, one row per stretch and area)",
                   got == served and got[:3] == b"\xef\xbb\xbf" and b"Left half" in got and b"Corner" in got, f"{len(got)} bytes, server {len(served)}")
        # the stretch picker: a real click on a mark of the annotation lane changes the stretch; the table follows the server's answer for that stretch
        v.page.wait_for(f"{STORE}.loaded === true", timeout=10)
        t0, t1 = v.world[300], v.world[900]
        v.js(f"{STORE}.add({{t0_ms: {t0}, t1_ms: {t1}, label: 'Mark'}})")
        v.page.wait_for("[...document.querySelectorAll('#an-panel-aoi .sg-option')].some((n) => n.textContent.includes('Mark'))", timeout=10)
        v.js("(() => { const n = [...document.querySelectorAll('#an-panel-aoi .sg-option')].find((x) => x.textContent.includes('Mark')); n.scrollIntoView({block: 'nearest'}); })()")
        pos = v.js("(() => { const n = [...document.querySelectorAll('#an-panel-aoi .sg-option')].find((x) => x.textContent.includes('Mark')); const r = n.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        mark2 = rig.mark()
        v.page.click_at(pos[0], pos[1])
        path2 = wait_request(rig, mark2, "/aoi/metrics", f"t0={int(t0)}")
        answer2 = rig.get(path2) if path2 else None
        cells2 = v.js(CELLS_JS)
        problems2, compared2 = table_problems(cells2, answer2) if answer2 else (["no second request"], 0)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(path2 or "").query)
        asked = (float(q["t0"][0]), float(q["t1"][0])) if "t0" in q and "t1" in q else (None, None)
        differs = bool(answer2) and any(answer2["areas"][i]["hit_samples"] != answer["areas"][i]["hit_samples"] for i in range(len(areas)))
        report.add(f"{label}: choosing the mark in the stretch list asks for that stretch ({round(t0, 1)} to {round(t1, 1)} ms) and the table follows the server's answer for it",
                   asked[0] is not None and close_to(asked[0], t0, 0.01) and close_to(asked[1], t1, 0.01) and not problems2 and compared2 == 70 and differs,
                   f"request {path2}; {len(problems2)} problems: {'; '.join(problems2[:3])}; numbers differ from the first stretch: {differs}")
        # the heat map of the chosen area: the cells of the answer, drawn
        mark3 = rig.mark()                                              # (before the click: the tab asks for the heat map 100 ms after the area is chosen, and choose() takes longer than that)
        choose(v, "ncentre1")
        hpath = wait_request(rig, mark3, "/aoi/heatmap", "aoi=ncentre1")
        heat = rig.get(hpath) if hpath else None
        drawn = v.js("""(() => { const c = document.querySelector('#an-panel-aoi .ao-heat .gz-canvas'); if (!c || !c.width) return null;
            return {W: c.width, H: c.height, label: c.getAttribute('aria-label')}; })()""")
        if heat and heat["n"] > 0 and drawn:
            nx, ny = heat["bins"]
            px = v.js("""((nx, ny) => { const c = document.querySelector('#an-panel-aoi .ao-heat .gz-canvas'); const g = c.getContext('2d'); const out = [];
                for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) { const x = Math.round(((i + 0.5) * c.width) / nx), y = Math.round(((j + 0.5) * c.height) / ny); const d = g.getImageData(x, y, 1, 1).data; out.push([d[0], d[1], d[2], d[3]].join(',')); }
                return out; })(%d, %d)""" % (nx, ny))
            counts = [heat["counts"][j][i] for j in range(ny) for i in range(nx)]
            zero_colours = {px[k] for k, c in enumerate(counts) if c == 0}
            hot = [k for k, c in enumerate(counts) if c > 0]
            drawn_cells = {k for k in range(nx * ny) if px[k] not in zero_colours}
            peak = counts.index(max(counts))
            ok = len(zero_colours) == 1 and drawn_cells == set(hot) and len(hot) >= 3 and len({px[k] for k in hot}) >= 2
            report.add(f"{label}: the heat map of the chosen area ('Centre') paints exactly the cells that the server counted gaze points in ({len(hot)} of {nx * ny}), with more than one shade",
                       ok, f"request {hpath}; {heat['n']} gaze points, busiest cell {max(counts)}; empty-cell colours {len(zero_colours)}; painted cells equal counted cells: {drawn_cells == set(hot)}; shades {len({px[k] for k in hot})}")
        else:
            report.add(f"{label}: the heat map of the chosen area is drawn from the server's answer", False, f"request {hpath}, answer n {heat and heat['n']}, canvas {drawn}")
        v.js(f"{STORE}.items().forEach((n) => {STORE}.remove(n.id))")
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()
        shutil.rmtree(folder, ignore_errors=True)
    # two areas are shown as columns, and the numbers are still the server's
    rig.put(areas[:2])
    mark = rig.mark()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        v.page.wait_for("!!document.querySelector('#an-panel-aoi table.ao-table')", timeout=30)
        path = wait_request(rig, mark, "/aoi/metrics")
        answer = rig.get(path)
        cells = v.js(CELLS_JS)
        problems, compared = table_problems(cells, answer)
        report.add(f"{label}: two areas are shown as columns, and all {compared} cells equal the server's numbers", cells["mode"] == "columns" and not problems and compared == 28, f"mode {cells['mode']}; {'; '.join(problems[:3])}")
    finally:
        v.close()


def story_gate(report: Report, rig: RealRig, edge, size, dpr: float):
    label = "a server without the feature"
    rig.reset()
    mark = rig.mark()
    v = Viewer(rig, edge, size, dpr, query="&features=none")
    try:
        v.page.key("m")
        v.page.wait_for("window.__app.ctx.analysis.isOpen === true", timeout=10)
        tabs = v.js("window.__app.ctx.analysis.tabs")
        button = v.js("!!document.querySelector('#an-tab-aoi')")
        rig.settle()                                                    # (the Metrics tab, the first one, loads by itself and asks for its own numbers)
        mark2 = rig.mark()
        shown = v.js("""(async () => {
            const m = await import('../js/aoi.js'); const host = document.createElement('div'); document.body.appendChild(host);
            const handle = m.mount(host, window.__app.ctx); await new Promise((r) => setTimeout(r, 700));
            const out = {text: host.textContent, buttons: host.querySelectorAll('button').length, features: window.__app.ctx.session.features}; handle.destroy(); host.remove(); return out; })()""", await_promise=True)
        time.sleep(1.0)                                                 # (a wait for something NOT to happen)
        api_after = [p for _m, p in rig.since(mark2) if p.startswith("/api/")]
        aoi_paths = [p for _m, p in rig.srv.requests[mark:mark2] if "aoi" in p and not p.startswith("/static/selftest/")]
        report.add(f"{label}: the session's list of features lacks 'aoi', so the drawer has no Areas tab ({', '.join(tabs)}) and the page asked the server for nothing of the areas",
                   "aoi" not in tabs and button is False and not aoi_paths, f"tabs {tabs}; requests that mention the areas: {aoi_paths}")
        report.add(f"{label}: the tab, mounted all the same, shows one plain sentence and no control, and the server saw no request at all from it",
                   "no area tool" in shown["text"] and shown["buttons"] == 0 and not api_after and "aoi" not in shown["features"], f"text {shown['text'][:110]!r}; buttons {shown['buttons']}; requests {api_after}")
    finally:
        v.close()
    # the control: with the feature the same tab asks for the areas (so that 'no request' above can fail)
    mark = rig.mark()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        asked = [p for _m, p in rig.since(mark) if p.startswith(f"/api/rec/{rig.rid}/aoi")]
        report.add(f"{label}: control: with the feature in the list the Areas tab asks the server for the areas", bool(asked), f"{asked[:2]}")
    finally:
        v.close()


def bar_point(v: Viewer, gap: float = 8.0):
    """(side, x, y): a page point `gap` px outside the picture and inside the stage (a black bar), or None when the picture fills the stage."""
    pic = v.picture()
    s = v.js("(() => { const b = window.__app.ctx.scene.stage.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; })()")
    room = gap + 6
    if pic["left"] - s[0] > room:
        return "left", pic["left"] - gap, pic["top"] + pic["h"] / 2
    if s[2] - (pic["left"] + pic["w"]) > room:
        return "right", pic["left"] + pic["w"] + gap, pic["top"] + pic["h"] / 2
    if pic["top"] - s[1] > room:
        return "above", pic["left"] + pic["w"] / 2, pic["top"] - gap
    if s[3] - (pic["top"] + pic["h"]) > room:
        return "below", pic["left"] + pic["w"] / 2, pic["top"] + pic["h"] + gap
    return None


def story_bars(report: Report, rig: RealRig, edge, size, dpr: float):
    """The black bars beside the picture (at 1093 x 614 with the drawer open they are about 27 px wide, exactly where a corner meant for the picture's edge is aimed): a real
    click there must not play the video while an area is drawn or edited, or the first keyframe would be made on another picture than the corners were placed on."""
    label = "bars beside the picture"
    rig.reset()
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        v.home()
        bar = bar_point(v)
        if bar is None:
            report.add(f"{label}: premise: this window leaves a bar beside or above the picture", False, f"picture {v.picture()}")
            return
        side, bx, by = bar
        under = v.js(f"(() => {{ const e = document.elementFromPoint({bx}, {by}); return e ? e.className : null; }})()")
        report.add(f"{label}: premise: the point 8 px outside the picture ({side} bar, page point {bx:.0f}, {by:.0f}) lies on the stage, not on the layer of the areas", under in ("video-stage", "scene"), f"element under it: {under!r}")
        # the control: with nothing armed a click in the bar is the player's own (it plays), so that 'does not play' below can fail
        v.page.click_at(bx, by)
        v.page.wait_for("window.__app.ctx.clock.playing === true", timeout=5)
        v.page.key(" ")
        v.page.wait_for("window.__app.ctx.clock.playing === false", timeout=5)
        report.add(f"{label}: control: with nothing armed a click in the {side} bar plays the video", True)
        v.home()
        v.goto(20)
        k = v.settled_frame()
        pic = v.picture()
        v.press("new-area")
        v.page.wait_for("document.activeElement && document.activeElement.classList.contains('aoi-layer')", timeout=5)
        for fx, fy in [(0.30, 0.30), (0.70, 0.30)]:
            v.page.click_at(*v.to_page(fx * pic["W"], fy * pic["H"], pic))
        v.page.click_at(bx, by)
        time.sleep(0.5)
        still = v.playing() is False and v.js("window.__app.ctx.scene.video.paused") is True and v.showing() == k
        report.add(f"{label}: a real click in the {side} bar while an area is drawn did not play the video; it stays on frame {k}", still, f"playing {v.playing()}, showing frame {v.showing()}")
        v.page.click_at(*v.to_page(0.50 * pic["W"], 0.70 * pic["H"], pic))
        v.page.key("Enter")
        doc = rig.wait_doc(lambda x: len(x["areas"]) == 1, what="the new area")
        kf = doc["areas"][0]["keyframes"][0]
        report.add(f"{label}: the area has its three corners and its first keyframe is the stamp of the frame the corners were placed on ({v.stamp(k)} ms)",
                   len(kf["points"]) == 3 and kf["t_ms"] == v.stamp(k), f"corners {len(kf['points'])}, keyframe {kf['t_ms']}")
        v.page.click_at(bx, by)                                         # the area is selected now: it is being edited
        time.sleep(0.5)
        report.add(f"{label}: a real click in the {side} bar while an area is edited did not play the video either",
                   v.playing() is False and v.showing() == k and v.js("window.__app.ctx.scene.video.paused") is True, f"playing {v.playing()}, showing frame {v.showing()}")
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()


def story_typed_name(report: Report, rig: RealRig, edge, size, dpr: float):
    """A name typed into the box and then a real click on the CSV button, with no Tab and no Enter in between: a click on a button never takes the focus from the box (main.js),
    so no 'change' event comes before the button acts. The file and the saved areas must carry the typed name."""
    label = "a name that is typed"
    rig.reset()
    probe = Viewer(rig, edge, size, dpr)
    ends = [0, round(probe.duration, 3)]
    probe.close()
    rig.put([whole("tname001", "Area 1", ends, square(100, 100, 400, 300))])
    v = Viewer(rig, edge, size, dpr)
    folder = tempfile.mkdtemp(prefix="gazewake_aoi_name_dl_")
    try:
        v.open_areas()
        choose(v, "tname001")
        v.page.click("#an-panel-aoi .ao-input")
        v.js("document.querySelector('#an-panel-aoi .ao-input').select()")
        v.page.call("Input.insertText", {"text": "Zebra"})              # typing: the box has the focus and keeps it
        v.page.allow_downloads(folder)
        mark = rig.mark()
        v.press("download-csv")
        still_in_box = v.js("document.activeElement && document.activeElement.classList.contains('ao-input')")
        target = Path(folder) / "gazewake_aoi.csv"
        for _ in range(100):
            if target.exists() and target.stat().st_size > 0 and not list(Path(folder).glob("*.crdownload")):
                break
            time.sleep(0.1)
        got = target.read_bytes() if target.exists() else b""
        order = [(m, p) for m, p in rig.since(mark) if (m == "PUT" and p.endswith("/aoi")) or p.endswith("/export/aoi.csv")]
        report.add(f"{label}: premise: after the click on the button the focus is still in the name box (so no change event can have come)", still_in_box is True, f"focus in the box: {still_in_box}")
        report.add(f"{label}: the page saved the typed name BEFORE it asked for the file", [m for m, _p in order] == ["PUT", "GET"], f"requests: {order}")
        saved = rig.aoi()["areas"][0]["label"]
        report.add(f"{label}: the saved area is called 'Zebra' and the downloaded file names it so (and not 'Area 1')", saved == "Zebra" and b"Zebra" in got and b"Area 1" not in got, f"saved {saved!r}; file has Zebra {b'Zebra' in got}, Area 1 {b'Area 1' in got}")
    finally:
        v.close()
        shutil.rmtree(folder, ignore_errors=True)


def story_many_areas(report: Report, rig: RealRig, edge, size, dpr: float):
    """Ten areas and a list that shows about three rows: choosing with the arrow keys must keep the chosen row in view."""
    label = "many areas"
    rig.reset()
    probe = Viewer(rig, edge, size, dpr)
    ends = [0, round(probe.duration, 3)]
    probe.close()
    rig.put([whole(f"many{i:03d}x", f"Area number {i + 1}", ends, square(20 + 10 * i, 40, 220 + 10 * i, 200)) for i in range(10)])
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        choose(v, "many000x")
        for _ in range(7):
            v.page.key("ArrowDown")
        time.sleep(0.3)
        facts = v.js("""(() => { const list = document.querySelector('#an-panel-aoi .ao-list'); const row = list.querySelector('.ao-item[aria-selected="true"]'); const b = list.getBoundingClientRect();
            const r = row.getBoundingClientRect(); const top = b.top + list.clientTop;
            return {id: row.dataset.id, inView: r.top >= top - 0.5 && r.bottom <= top + list.clientHeight + 0.5, scrollTop: list.scrollTop, box: list.clientHeight, content: list.scrollHeight}; })()""")
        report.add(f"{label}: premise: ten areas do not fit the list (it is {facts['box']} px high, its rows {facts['content']} px)", facts["content"] > 2 * facts["box"], str(facts))
        report.add(f"{label}: after seven real ArrowDown keys the chosen area is the eighth, and its row is in view in the list",
                   facts["id"] == "many007x" and facts["inView"] and facts["scrollTop"] > 0, str(facts))
    finally:
        v.close()


def story_server_notes(report: Report, rig: RealRig, edge, size, dpr: float):
    """What the server says about the saved areas is on the screen: first a file written for a picture of another size, then a damaged file (the server sets it aside).
    The sentences are the server's own, read from its answer here, not typed in this script."""
    label = "notes of the server"
    rig.reset()
    path = next(rig.notes.glob("aoi_*.json"))
    path.write_text(json.dumps({"version": 1, "revision": 9, "scene_px": [320, 240], "areas": []}), encoding="utf-8")
    want = rig.aoi()["notes"]
    report.add(f"{label}: premise: the server says in its answer that the saved areas were drawn on a picture of another size", len(want) == 1 and "320 x 240" in want[0] and "Draw them again" in want[0], str(want))
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        shown = v.js("[...document.querySelectorAll('#an-panel-aoi .ao-modelnote')].filter((n) => n.offsetParent !== null).map((n) => n.textContent)")
        report.add(f"{label}: the Areas tab shows the server's sentence about the picture of another size", shown == want, f"server {want}; page {shown}")
        pic = v.picture()
        v.press("new-area")
        v.page.wait_for("document.activeElement && document.activeElement.classList.contains('aoi-layer')", timeout=5)
        for fx, fy in FRACTIONS:
            v.page.click_at(*v.to_page(fx * pic["W"], fy * pic["H"], pic))
        v.page.key("Enter")
        rig.wait_doc(lambda x: len(x["areas"]) == 1, what="the area that replaces the old ones")
        v.page.wait_for("[...document.querySelectorAll('#an-panel-aoi .ao-modelnote')].filter((n) => n.offsetParent !== null).length === 0", timeout=10)
        report.add(f"{label}: once the person's area is saved the server no longer says it, and the sentence goes from the page", rig.aoi()["notes"] == [], str(rig.aoi()["notes"]))
        inc = v.incidents()
        report.add(f"{label}: no content security policy violation, uncaught error or unhandled promise failure in the page", not inc, " | ".join(inc[:3]))
    finally:
        v.close()
    # a damaged file (half copied, edited by hand): the server sets it aside and says so; the page must tell the person that earlier work is in the .bad file
    path.write_bytes(b"{ this is not an areas file")
    want = rig.aoi()["notes"]
    report.add(f"{label}: premise: the server set the damaged file aside (a file ending .bad is in the folder) and says so in its answer",
               len(want) == 1 and "could not be read" in want[0] and ".bad" in want[0] and any(rig.notes.glob("aoi_*.json.bad*")), str(want))
    v = Viewer(rig, edge, size, dpr)
    try:
        v.open_areas()
        shown = v.js("[...document.querySelectorAll('#an-panel-aoi .ao-modelnote')].filter((n) => n.offsetParent !== null).map((n) => n.textContent)")
        report.add(f"{label}: the Areas tab shows the server's sentence about the damaged file and where it was kept", shown == want, f"server {want}; page {shown}")
    finally:
        v.close()


def story_buttons(report: Report, rig: RealRig, edge, size, dpr: float):
    """'Area comes back here' and 'Same shape for the whole stretch', each from an area made by another window and chosen in the list."""
    label = "more buttons"
    rig.reset()
    v = Viewer(rig, edge, size, dpr)
    try:
        sq = square(120, 90, 330, 260)
        rig.put([whole("ycomes01", "Sign", [v.stamp(0), v.stamp(4)], sq), whole("zwhole01", "Wall", [v.stamp(5)], sq)])
        mark0 = rig.mark()
        v.open_areas()
        stretch = wait_request(rig, mark0, "/aoi/metrics")
        choose(v, "ycomes01")
        v.goto(10)
        v.press("comes-back")
        doc = rig.wait_doc(lambda x: len(x["areas"][0]["keyframes"]) == 3, what="the keyframe from 'Area comes back here'")
        k = doc["areas"][0]["keyframes"]
        m = rig.get(f"api/rec/{rig.rid}/aoi/metrics?t0=0&t1={round(v.duration, 3)}")
        by = {a["id"]: a for a in m["areas"]}
        report.add(f"{label}: 'Area comes back here' at frame 10 (the area ended at frame 4) makes frame 10 a keyframe and marks the gap after frame 4; the server counts only frames 0 to 4",
                   [x["t_ms"] for x in k] == [v.stamp(0), v.stamp(4), v.stamp(10)] and [x["gap_after"] for x in k] == [False, True, False] and k[2]["points"] == sq
                   and close_to(by["ycomes01"]["present_s"], (v.stamp(4) - v.stamp(0)) / 1000.0, 0.0015),
                   f"times {[x['t_ms'] for x in k]}, gap_after {[x['gap_after'] for x in k]}; present_s {by['ycomes01']['present_s']}")
        choose(v, "zwhole01")
        v.goto(5)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(stretch).query)
        t0, t1 = float(q["t0"][0]), float(q["t1"][0])
        v.press("same-shape")
        doc = rig.wait_doc(lambda x: len(next(a for a in x["areas"] if a["id"] == "zwhole01")["keyframes"]) == 2, what="the two ends of the stretch")
        k = next(a for a in doc["areas"] if a["id"] == "zwhole01")["keyframes"]
        m = rig.get(f"api/rec/{rig.rid}/aoi/metrics?t0={t0}&t1={t1}")
        by = {a["id"]: a for a in m["areas"]}
        report.add(f"{label}: 'Same shape for the whole stretch' puts keyframes with the shape on the screen at both ends of the stretch the tab shows numbers for ({round(t0, 1)} to {round(t1, 1)} ms), and the server counts the whole stretch as in view",
                   [x["t_ms"] for x in k] == [round(t0, 3), round(t1, 3)] and all(x["points"] == sq for x in k) and close_to(by["zwhole01"]["present_s"], (t1 - t0) / 1000.0, 0.0015),
                   f"times {[x['t_ms'] for x in k]}; stretch {t0}..{t1}; present_s {by['zwhole01']['present_s']}")
    finally:
        v.close()


def story_eight_tabs(report: Report, rig: RealRig, edge, size, dpr: float):
    """The narrowest drawer GazeWake is built for: eight tabs, more than three areas (numbers as rows), a 1366 x 768 screen at 125 %. The criteria were written down before
    the first run: the drawer is about 393 px wide (36 % of the window), all eight tab buttons lie inside the tab bar and the bar does not scroll sideways, the body of the
    drawer does not scroll sideways, the page does not, the table of numbers lies inside the drawer."""
    label = "eight tabs"
    rig.reset()
    page = edge.new_page()
    try:
        page.set_viewport(size[0], size[1], dpr)
        page.emulate({"prefers-color-scheme": "light"})
        page.navigate(rig.url + PAGE + f"?suite=scene&scene=drawer&n=6&eight=1&real=1&select=1&rid={rig.rid}", wait=60)
        state = page.wait_for("window.__ready === true ? 'ready' : (window.__sceneError || false)", timeout=60)
        if state != "ready":
            raise cdp.CdpError(f"the scene did not open: {state}")
        page.wait_for("document.querySelectorAll('#an-panel-aoi .ao-areahead').length === 6", timeout=30)
        m = page.evaluate("""(() => {
            const q = (s) => document.querySelector(s); const box = (e) => { const b = e.getBoundingClientRect(); return {l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width}; };
            const drawer = q('#analysis'), bar = q('#analysis .an-tabs'), body = q('#analysis .an-body'), wrap = q('#an-panel-aoi .ao-tablewrap');
            const cells = wrap ? [...wrap.querySelectorAll('tbody td')].map((td) => td.textContent) : [];
            return {drawer: box(drawer), bar: {...box(bar), sw: bar.scrollWidth, cw: bar.clientWidth}, body: {sw: body.scrollWidth, cw: body.clientWidth},
                tabs: [...document.querySelectorAll('#analysis .an-tab')].map((t) => ({id: t.id, ...box(t)})), page: {sw: document.documentElement.scrollWidth, iw: window.innerWidth},
                wrap: wrap && {...box(wrap), mode: wrap.dataset.mode, heads: wrap.querySelectorAll('.ao-areahead').length, filled: cells.filter((c) => c !== 'no data').length}, w: window.innerWidth, dpr: window.devicePixelRatio}; })()""")
        dw = m["drawer"]["w"]
        inside = [t["id"] for t in m["tabs"] if t["l"] >= m["bar"]["l"] - 0.5 and t["r"] <= m["bar"]["r"] + 0.5]
        report.add(f"{label}: at {m['w']} px and display scaling {m['dpr']} the drawer is about 393 px wide (36 % of the window)", 392 <= dw <= 395, f"{dw:.1f} px")
        report.add(f"{label}: all eight tab buttons lie inside the tab bar, and the bar does not scroll sideways", len(m["tabs"]) == 8 and len(inside) == 8 and m["bar"]["sw"] <= m["bar"]["cw"] + 1,
                   f"{len(m['tabs'])} tabs, {len(inside)} inside the bar; bar scroll width {m['bar']['sw']} for {m['bar']['cw']}")
        report.add(f"{label}: neither the body of the drawer nor the page scrolls sideways", m["body"]["sw"] <= m["body"]["cw"] + 1 and m["page"]["sw"] <= m["page"]["iw"] + 1,
                   f"body {m['body']['sw']} / {m['body']['cw']}, page {m['page']['sw']} / {m['page']['iw']}")
        w = m["wrap"] or {}
        report.add(f"{label}: six areas are shown as rows, the table lies inside the drawer, and it holds numbers", w.get("mode") == "rows" and w.get("heads") == 6 and w["l"] >= m["drawer"]["l"] - 0.5
                   and w["r"] <= m["drawer"]["r"] + 0.5 and w.get("filled", 0) > 6, f"table {w}")
    finally:
        page.close()


def run_flows(report: Report, rig: RealRig, edge, size: tuple[int, int], dpr: float) -> None:
    story(report, f"draw at display scaling {dpr}", story_draw, rig, edge, size, dpr, f"draw at 1093 x 614 at {dpr}")
    for scale in (1.0, 1.5, 2.0):
        story(report, f"draw at display scaling {scale}", story_draw, rig, edge, size, scale, f"draw at 1093 x 614 at {scale}")
    story(report, "Enter with an annotation selected", story_enter_and_annotation, rig, edge, size, dpr)
    story(report, "drawing buttons", story_drawing_buttons, rig, edge, size, dpr)
    story(report, "names are text", story_names_are_text, rig, edge, size, dpr)
    story(report, "keyframes", story_keyframes, rig, edge, size, dpr)
    story(report, "bars beside the picture", story_bars, rig, edge, size, dpr)
    story(report, "a name that is typed", story_typed_name, rig, edge, size, dpr)
    story(report, "many areas", story_many_areas, rig, edge, size, dpr)
    story(report, "notes of the server", story_server_notes, rig, edge, size, dpr)
    story(report, "more buttons", story_buttons, rig, edge, size, dpr)
    story(report, "two windows", story_conflict, rig, edge, size, dpr)
    story(report, "numbers", story_numbers, rig, edge, size, dpr)
    story(report, "a server without the feature", story_gate, rig, edge, size, dpr)
    story(report, "eight tabs", story_eight_tabs, rig, edge, size, dpr)


# ---------------------------------------------------------------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it)")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--suite", default=",".join(SUITES), help="which of geometry, tab, overlay, flows to run (comma-separated)")
    ap.add_argument("--only", default="", help="run only the checks whose name contains this text")
    ap.add_argument("--size", default="1093x614", help="INNER size of the page; 1093 x 614 is a 1366 x 768 screen at 125 %% (the drawer is 393 px wide)")
    ap.add_argument("--dpr", type=float, default=1.25, help="the display scaling of the main window")
    ap.add_argument("--timeout", type=int, default=420, help="seconds for each suite that runs in the page")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("This check needs the synthetic clip: --clip <folder>/clip90.mp4 (tools/make_synthetic_video.py makes it; its .frames.json must be next to it) or GAZEWAKE_TEST_CLIP.")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    wanted = [s.strip() for s in args.suite.split(",") if s.strip()]
    unknown = [s for s in wanted if s not in SUITES]
    if unknown:
        sys.exit(f"unknown suite {unknown}; choose from {', '.join(SUITES)}")
    report = Report(args.only)
    work = Path(tempfile.mkdtemp(prefix="gazewake_aoi_all_"))
    rig = None
    mock = None
    try:
        rig = RealRig(args.clip, work)
        with cdp.Edge(args.edge) as edge:
            if "geometry" in wanted:
                print(f"\n== geometry, edits and model cases (aoi_geometry_cases.js) in the page of the real server ==", flush=True)
                report_suite(report, "geometry", run_suite(rig.srv, edge, "geometry", size, args.dpr, args.only, args.timeout))
            if "tab" in wanted or "overlay" in wanted:
                mock = tab_driver.AoiServer(mockdata.MockSession(args.clip))
                mock.start_in_thread()
            if "tab" in wanted:
                print("\n== the Areas tab in the real drawer (aoi_tab_cases.js) ==", flush=True)
                report_suite(report, "tab", run_suite(mock, edge, "tab", size, args.dpr, args.only, args.timeout), texts_lint=not args.only)
            if "overlay" in wanted:
                print("\n== the overlay with real mouse and key input (aoi_overlay_cases.js) ==", flush=True)
                report_suite(report, "overlay", run_suite(mock, edge, "overlay", size, args.dpr, args.only, args.timeout))
            if "flows" in wanted:
                print("\n== the whole program: real server, real page, real input ==", flush=True)
                run_flows(report, rig, edge, size, args.dpr)
    finally:
        if mock:
            mock.close()
        if rig:
            rig.close()
        shutil.rmtree(work, ignore_errors=True)
    bad = report.failed
    print(f"\n{len(report.rows) - len(bad)} of {len(report.rows)} checks passed" + ("" if not bad else f"; FAILED: {len(bad)}"))
    print("ALL PASSED" if not bad and report.rows else "SOMETHING FAILED")
    return 0 if not bad and report.rows else 1


if __name__ == "__main__":
    sys.exit(main())
