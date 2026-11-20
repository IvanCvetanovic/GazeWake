"""Developer check of the "Metrics" and "Gaze" tabs of the analysis drawer (browser self-test; everything is made up).

    python -I -B -X utf8 tools/selftest_metrics.py --clip "<folder>/clip90.mp4" [--scheme light|dark|both] [--size 1280x720] [--dpr 1.25] [--only <part of a name>]
    python -I -B -X utf8 tools/selftest_metrics.py --clip "<folder>/clip90.mp4" --shots <folder>      # also saves screenshots (to look at)

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it; the environment variable GAZEWAKE_TEST_CLIP is used when
--clip is not given). What happens:
  * a test server is started on a free port (loopback only, a fixed token). It is tools/serve_mock.py's mock session, extended with the routes of
    gazewake/api_metrics.py. The numbers are computed by the real gazewake/metrics.py from the mock's own gaze, fixations, tracks and route (the
    adapter below dresses the mock arrays as a Session), and the notes of the annotation store are seeded with the mock's two annotations;
  * headless Microsoft Edge opens gazewake/web/selftest/metrics.html (light, then dark; --scheme chooses), which runs its checks in the page and posts the
    result to api/selftest; this script prints a PASS / FAIL table;
  * then Edge is driven over the DevTools protocol (tools/cdp.py) for what a page cannot do to itself: real key presses (arrow keys in the picker,
    Tab to the buttons) and, with --shots, screenshots at the given window size in light and dark mode and with forced colours.
Edge runs with a throw-away profile and is stopped by its own process id. Exit code 0 = everything passed.
"""
import argparse
import array
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402
import mockdata  # noqa: E402
import selftest_shell  # noqa: E402  (edge_command, stop: the way the other browser checks start Edge)
import serve_mock  # noqa: E402
from gazewake import api_metrics, library, routes, server  # noqa: E402,F401  (importing api_metrics registers its routes)
from gazewake.neon import Gaze, Intervals  # noqa: E402
from gazewake.session import Track  # noqa: E402
from gazewake.urbanheat import Route  # noqa: E402

TOKEN = "devtoken"
PAGE = "static/selftest/metrics.html"
NAN = float("nan")


# ---------------------------------------------------------------------------------------------------------------------------------
# the mock session, dressed as a Session
# ---------------------------------------------------------------------------------------------------------------------------------
def _array(code: str, values) -> array.array:
    return array.array(code, (NAN if v is None else v for v in values) if code in "df" else values)


class MockRecording:
    """What gazewake.metrics and gazewake.api_metrics need of a Session, built from the arrays of tests/mockdata.MockSession."""

    def __init__(self, mock: mockdata.MockSession):
        self.rid, self.label, self.tz = mock.rid, mock.label, "Europe/Vienna"
        gaze = Gaze(t_ms=mock.gaze_t, x=mock.gaze_x, y=mock.gaze_y, worn=mock.gaze_worn, width_px=mock.width, height_px=mock.height)
        tables = {}
        for kind, (_group, _label, t0, t1, extra) in ((k, v) for k, v in mock.lanes.items() if k != "events"):
            tables[kind] = Intervals(t0, t1, dict(extra))
        pupil = mock.tracks["gaze_pupil_left_mm"]
        left = _array("d", pupil[9])
        right = array.array("d", (v * 1.05 for v in left))
        recording_id = str(uuid.uuid4())                                       # made up at run time; it never leaves the server
        self.neon = types.SimpleNamespace(start_ns=mockdata.T0_NS, duration_ns=round(mock.duration_ms * 1e6), recording_id=recording_id, store_key_source=recording_id,
                                          gaze=lambda: gaze, intervals=lambda kind: tables[kind], pupil=lambda: (pupil[8], left, right))
        self.tracks = [Track(id=tid, group=v[0], label=v[1], unit=v[2], kind=v[3], dt_ms=v[4], t_ms=array.array("d", v[8]), v=_array("d", v[9]), source=v[5], align=v[6],
                             description=v[7]) for tid, v in mock.tracks.items()]
        r = mock.route
        self.route = Route(t_ns=array.array("q", (mockdata.T0_NS + round(t * 1e6) for t in r["t_ms"])), lat=_array("d", r["lat"]), lon=_array("d", r["lon"]),
                           speed_ms=_array("d", r["speed_ms"]), hacc_m=_array("d", r["hacc_m"]))
        self.walk = mock.walk


class MetricsServer(serve_mock.MockServer):
    """The mock server plus the real routes of the segment metrics, answered by the real server code (Request, Response, the annotation store)."""

    def __init__(self, mock: mockdata.MockSession, port: int = 0, token: str = TOKEN):
        super().__init__(mock, port=port, token=token)
        self.recording = MockRecording(mock)
        self.ann_dir = tempfile.mkdtemp(prefix="gazewake_metrics_notes_")       # the notes of this test: never the real folder
        entry = library.LibraryEntry(mock.rid, mock.label, str(mock.clip), None)
        self.registry = server.Registry([entry], lambda e: self.recording, self.ann_dir)
        self.registry.store(mock.rid).replace(mock.annotations["items"], None)   # the two annotations of the mock
        self.RequestHandlerClass = MetricsHandler

    def close(self):
        self.shutdown()
        self.server_close()
        shutil.rmtree(self.ann_dir, ignore_errors=True)


class MetricsHandler(serve_mock.MockHandler):
    def _dispatch(self, head_only):
        rest = self._resolve_done
        if routes.methods_for(rest):                                            # the routes of api_metrics (the mock handler knows none of them)
            return self._extra("HEAD" if head_only else "GET", rest)
        return super()._dispatch(head_only)


def make_stand_in_clip(folder: Path) -> Path:
    """The tabs never play video; a file of the right name and a list of frame times are all the mock session needs."""
    clip = folder / "clip.mp4"
    clip.write_bytes(bytes(range(256)) * 100)
    (folder / "clip.frames.json").write_text(json.dumps({"fps": 30, "pts_ms": [i * 1000.0 / 30 for i in range(30 * 90)]}), encoding="utf-8")
    return clip


# ---------------------------------------------------------------------------------------------------------------------------------
# the page's own checks
# ---------------------------------------------------------------------------------------------------------------------------------
def run_page(srv: MetricsServer, edge: str, size: str, dark: bool, dpr: float | None, only: str, timeout: int) -> tuple[bool, list[dict]]:
    profile = tempfile.mkdtemp(prefix="gazewake_metrics_edge_")
    url = srv.url + PAGE + (f"?only={only}" if only else "")
    proc = subprocess.Popen(selftest_shell.edge_command(edge, profile, size, dark, dpr, url, []), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    final, seen, t0 = None, 0, time.time()
    try:
        while final is None and time.time() - t0 < timeout:
            srv.selftest_event.wait(2)
            srv.selftest_event.clear()
            while seen < len(srv.selftest_results):
                r = srv.selftest_results[seen]
                seen += 1
                if r.get("final"):
                    final = r
            if final is None and proc.poll() is not None:
                break
    finally:
        selftest_shell.stop(proc)
        for _ in range(12):
            shutil.rmtree(profile, ignore_errors=True)
            if not os.path.exists(profile):
                break
            time.sleep(0.5)
    srv.selftest_results.clear()
    if final is None:
        print(f"FAILED: the page did not report a result within {timeout} s.")
        return False, []
    print(f"  browser {final.get('userAgent', '?').split(' ')[-1]}, window {final.get('window')}, scale {final.get('dpr')}, {final.get('seconds')} s")
    tests = final.get("tests", [])
    width = max([len(t["name"]) for t in tests] + [10])
    for t in tests:
        detail = (t.get("detail") or "").replace("\n", " ")
        print(f"  {'PASS' if t['ok'] else 'FAIL'}  {t['name']:{width}}  {detail[:130] if t['ok'] else detail}")
    if final.get("fatal"):
        print(f"  FATAL (the run stopped early): {final['fatal']}")
    failed = [t for t in tests if not t["ok"]]
    print(f"  {len(tests) - len(failed)} passed, {len(failed)} failed")
    return bool(final.get("ok")), tests


# ---------------------------------------------------------------------------------------------------------------------------------
# real key presses and screenshots over the DevTools protocol
# ---------------------------------------------------------------------------------------------------------------------------------
KEYS = {"ArrowDown": 40, "ArrowUp": 38, "ArrowLeft": 37, "ArrowRight": 39, "Home": 36, "End": 35, "Tab": 9, "Enter": 13, " ": 32}


def press(page: cdp.Page, key: str, shift: bool = False) -> None:
    vk = KEYS[key]
    base = {"key": key, "code": key if key != " " else "Space", "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": 8 if shift else 0}
    page.call("Input.dispatchKeyEvent", dict(base, type="rawKeyDown"))
    if key in ("Enter", " "):
        page.call("Input.dispatchKeyEvent", dict(base, type="char", text="\r" if key == "Enter" else " "))
    page.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))


def scene_url(srv: MetricsServer, scene: str) -> str:
    return srv.url + PAGE + f"?scene={scene}"


def open_scene(edge: "cdp.Edge", srv: MetricsServer, scene: str, size: tuple[int, int], scheme: str = "light", forced: bool = False, scale: float = 1.0) -> "cdp.Page":
    page = edge.new_page()
    page.set_viewport(size[0], size[1], scale)
    features = {"prefers-color-scheme": scheme}
    if forced:
        features["forced-colors"] = "active"
    page.emulate(features)
    page.navigate(scene_url(srv, scene), wait=60)
    state = page.wait_for("window.__sceneReady === true ? 'ready' : (window.__sceneError || false)", timeout=60)
    if state != "ready":
        page.close()
        raise cdp.CdpError(f"the scene '{scene}' could not be opened: {state}")
    return page


def real_key_checks(edge: "cdp.Edge", srv: MetricsServer, size: tuple[int, int]) -> list[tuple[str, bool, str]]:
    """What only real key events show: the arrow keys choose in the list and do not change the playback speed, Tab leaves the list for the buttons, Enter on
    'Copy as text' works (the text area appears when the browser refuses the clipboard), Escape closes the drawer."""
    out: list[tuple[str, bool, str]] = []
    page = open_scene(edge, srv, "metrics", size)
    try:
        js = page.evaluate
        js("document.querySelector('.sg-list').focus()")
        first = js("document.querySelector('.sg-option[aria-selected=true]').dataset.id")
        rate = js("window.__app.ctx.clock.rate")
        press(page, "ArrowDown")
        second = js("document.querySelector('.sg-option[aria-selected=true]').dataset.id")
        out.append(("real keys: ArrowDown in the picker chooses the next stretch", first == "walk" and second == "recording", f"{first} -> {second}"))
        press(page, "End")
        last = js("document.querySelector('.sg-option[aria-selected=true]').dataset.id")
        out.append(("real keys: End chooses the last stretch", last.startswith("annotation:"), last))
        press(page, "Home")
        press(page, "ArrowUp")
        top = js("document.querySelector('.sg-option[aria-selected=true]').dataset.id")
        out.append(("real keys: Home / ArrowUp stay on the first stretch", top == "walk", top))
        out.append(("real keys: the arrow keys in the list do not change the playback speed or the position", js("window.__app.ctx.clock.rate") == rate and js("window.__app.ctx.clock.t") == 0,
                    f"rate {js('window.__app.ctx.clock.rate')}, t {js('window.__app.ctx.clock.t')}"))
        page.wait_for("document.querySelector('.mt-result table') && document.querySelector('.mt-status').textContent === ''", timeout=15)
        press(page, "Tab")
        focus = js("document.activeElement.textContent")
        out.append(("real keys: Tab leaves the list and reaches the 'Copy as text' button", focus == "Copy as text", repr(focus)))
        js("Object.defineProperty(navigator, 'clipboard', {value: {writeText: () => Promise.reject(new Error('refused'))}, configurable: true})")
        press(page, "Enter")
        page.wait_for("!document.querySelector('.mt-fallback').hidden", timeout=10)
        text = js("document.querySelector('.mt-textarea').value")
        out.append(("real keys: Enter on 'Copy as text' (clipboard refused) shows the text, selected", text.startswith("GazeWake: numbers for") and js("document.activeElement.className") == "mt-textarea",
                    f"{len(text)} characters"))
        press(page, "Tab", shift=True)
        press(page, "Tab", shift=True)
        link = js("document.activeElement.textContent")
        out.append(("real keys: Shift+Tab goes back through the buttons", bool(link), repr(link)))
        js("document.querySelector('#an-tab-metrics').focus()")
        page.key("Escape", code="Escape")
        closed = page.wait_for("window.__app.ctx.analysis.isOpen === false", timeout=5)
        out.append(("real keys: Escape closes the drawer", bool(closed), ""))
    except cdp.CdpError as e:
        out.append(("real keys: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()
    return out


def real_radio_and_tab_checks(edge: "cdp.Edge", srv: MetricsServer, size: tuple[int, int]) -> list[tuple[str, bool, str]]:
    """U6: the arrow keys of a real keyboard choose between the two radio buttons of the Gaze tab and do not step the video or change the speed.
    U11: a real mouse click on a tab moves the focus to it (the page cancels the mouse press on buttons, so the tab takes the focus itself)."""
    out: list[tuple[str, bool, str]] = []
    page = open_scene(edge, srv, "gaze", size)
    try:
        js = page.evaluate
        checked = "document.querySelector('.gz-mode input[type=radio]:checked').value"
        js("document.querySelector('.gz-mode input[type=radio]:checked').focus()")
        before = (js("window.__app.ctx.clock.rate"), js("window.__app.ctx.clock.t"))
        seen = [js(checked)]
        for key in ("ArrowDown", "ArrowUp", "ArrowRight", "ArrowLeft"):
            press(page, key)
            seen.append(js(checked))
        out.append(("real keys (U6): the arrow keys choose between 'number of samples' and 'share of the placed samples'", seen == ["count", "share", "count", "share", "count"], " -> ".join(seen)))
        out.append(("real keys (U6): and the video does not step, the speed does not change", (js("window.__app.ctx.clock.rate"), js("window.__app.ctx.clock.t")) == before, f"{before} -> {(js('window.__app.ctx.clock.rate'), js('window.__app.ctx.clock.t'))}"))
        out.append(("real keys (U6): the choice is the one the colour scale uses", js("document.querySelector('.gz-legend-name').textContent") == "Samples in a cell:", js("document.querySelector('.gz-legend-name').textContent")))
        # U11: a real click on the other tab
        js("document.querySelector('#an-tab-gaze').focus()")
        page.click("#an-tab-metrics")
        page.wait_for("document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", timeout=5)
        out.append(("real mouse (U11): a click on a tab moves the focus ring to it", js("document.activeElement.id") == "an-tab-metrics", js("document.activeElement.id")))
        page.click("#an-tab-gaze")
        page.wait_for("document.querySelector('#an-tab-gaze').getAttribute('aria-selected') === 'true'", timeout=5)
        out.append(("real mouse (U11): and again for the first tab", js("document.activeElement.id") == "an-tab-gaze", js("document.activeElement.id")))
        out.append(("real mouse (U11): the button in the side panel says what it does and tells that the drawer is open", js("document.querySelector('.sb-analysis').getAttribute('aria-expanded')") == "true"
                    and js("document.querySelector('.sb-analysis').textContent") == "Close the analysis tools (M)", js("document.querySelector('.sb-analysis').textContent")))
    except cdp.CdpError as e:
        out.append(("real keys / mouse: the browser did not answer as expected", False, str(e)[:300]))
    finally:
        page.close()
    return out


# drawer widths that matter: 360 px is the smallest (a window up to 1000 px wide), 393 px a 1366 x 768 laptop at 125 %, 460 px a 1280 px window, 540 px the widest
SIGNAL_SIZES = [(900, 700, 1.0), (1093, 614, 1.25), (1280, 720, 1.0), (1920, 1080, 1.0)]


def real_signal_name_checks(edge: "cdp.Edge", srv: MetricsServer) -> list[tuple[str, bool, str]]:
    """U8: at every drawer width the names of the signals keep their words whole (a drawer too narrow for the table scrolls it sideways instead)."""
    out: list[tuple[str, bool, str]] = []
    for w, h, scale in SIGNAL_SIZES:
        try:
            page = open_scene(edge, srv, "metrics-signals", (w, h), scale=scale)
        except cdp.CdpError as e:
            out.append((f"signal names (U8) at {w} x {h}", False, str(e)[:200]))
            continue
        try:
            r = page.evaluate("window.__signalNames()")
            ok = r["rows"] >= 5 and not r["broken"] and r["overflowWrap"] != "anywhere"
            out.append((f"signal names (U8) at {w} x {h} at {int(scale * 100)} %: whole words in a drawer of {r['drawerWidth']} px", ok,
                        f"{r['rows']} names, name column {r['nameWidth']} px, {'the table scrolls sideways' if r['scrolls'] else 'the table fits'}" + (f"; broken: {r['broken'][:3]}" if r["broken"] else "")))
        finally:
            page.close()
    return out


def take_shots(edge: "cdp.Edge", srv: MetricsServer, folder: Path, size: tuple[int, int]) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for scene, scheme, forced in (("metrics", "light", False), ("metrics", "dark", False), ("metrics-annotation", "light", False), ("metrics-signals", "light", False),
                                  ("gaze", "light", False), ("gaze", "dark", False), ("gaze-end", "light", False), ("gaze-end", "dark", False), ("gaze-empty", "light", False), ("metrics-end", "dark", False), ("gaze", "light", True), ("metrics", "light", True)):
        page = open_scene(edge, srv, scene, size, scheme, forced)
        try:
            name = folder / f"{scene}-{scheme}{'-forced' if forced else ''}.png"
            page.screenshot(str(name))
            made.append(str(name))
        finally:
            page.close()
    return made


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it); default: a stand-in file")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--scheme", default="both", choices=["light", "dark", "both"])
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--dpr", type=float, default=None, help="display scaling of the page checks, e.g. 1.25 or 2")
    ap.add_argument("--only", default="", help="run only the page checks whose name contains this text")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--shots", default=None, help="folder for screenshots")
    ap.add_argument("--no-keys", action="store_true", help="skip the real key presses")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    tmp = Path(tempfile.mkdtemp(prefix="gazewake_metrics_mock_"))
    ok = True
    try:
        clip = Path(args.clip) if args.clip and Path(args.clip).exists() and Path(args.clip).with_suffix(".frames.json").exists() else make_stand_in_clip(tmp)
        srv = MetricsServer(mockdata.MockSession(str(clip)))
        srv.start_in_thread()
        try:
            for scheme in (["light", "dark"] if args.scheme == "both" else [args.scheme]):
                print(f"\n== page checks, {scheme} colours ==")
                good, _ = run_page(srv, args.edge, args.size, scheme == "dark", args.dpr, args.only, args.timeout)
                ok = ok and good
            if args.shots or not args.no_keys:
                with cdp.Edge(args.edge) as edge:
                    if not args.no_keys:
                        print("\n== real key presses ==")
                        results = real_key_checks(edge, srv, size) + real_radio_and_tab_checks(edge, srv, size) + real_signal_name_checks(edge, srv)
                        for name, passed, detail in results:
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
