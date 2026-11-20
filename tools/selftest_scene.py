"""Developer check of the hook ctx.scene of gazewake/web/js/video.js (the picture as a place other parts draw on and read from: stage, video, rect(), frameMs(),
onFrame(fn), onLayout(fn)) and of the helpers of tools/cdp.py that the editor tests need (real keys, a real mouse drag, a double click, display scaling).

    python -I -B -X utf8 tools/selftest_scene.py --clip "<folder>/clip90.mp4" [--only <part of a name>] [--edge "<msedge.exe>"]
    python -I -B -X utf8 tools/selftest_video.py --scene --clip "<folder>/clip90.mp4"            # the same

Everything runs against the MOCK session (made-up data, tools/serve_mock.py, the synthetic clip of tools/make_synthetic_video.py) in headless Microsoft Edge
driven through the DevTools protocol (tools/cdp.py), which sets the window size and the display scaling between the checks. The checks themselves are in
gazewake/web/selftest/video_scene.js (served only by a server in self-test mode): each compares the hook with values the check works out by its own code
(the clip's frame time stamps, the picture fitted into the stage by its own formula, the geometry the browser reports for the gaze layer). No picture and no
pixel is read. Edge runs with a throw-away profile on a port it chooses itself and is stopped afterwards (only the process started here).
Exit code 0 = every check passed.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import mockdata  # noqa: E402
import serve_mock  # noqa: E402
from cdp import CdpError, Edge  # noqa: E402

PAGE = "static/selftest/video_scene.html"
READY = ("document.querySelector('#app') && document.querySelector('#app').dataset.state === 'ready' && window.__scene && window.__scene.ready === true"
         " && (window.__scene.noVideo || (window.__app.panels.video.video && window.__app.panels.video.video.readyState >= 2))")
STAGE_STATE = ("(() => { const s = document.querySelector('.video-stage') || document.documentElement;"
               " return [s.clientWidth, s.clientHeight, window.devicePixelRatio, window.innerWidth]; })()")

# window sizes (CSS pixels) with the display scaling: a 1366 x 768 screen at 125 %, a big window at 100 %, a 1280 x 720 screen at 150 %, 1366 x 768 at 200 %
WINDOWS = [("1366x768 screen at 125 %", 1093, 614, 1.25), ("1500 x 900", 1500, 900, 1.0), ("1280 x 720 at 150 %", 1280, 720, 1.5), ("1366 x 768 at 200 %", 1366, 768, 2.0)]


def T(name: str, *args) -> str:
    """The expression that runs the check `name` of video_scene.js with these arguments."""
    return f"window.__scene.tests[{json.dumps(name)}](" + ", ".join(json.dumps(a) for a in args) + ")"


def box_equal(a: dict, b: dict, tol: float) -> bool:
    return all(abs(a[k] - b[k]) <= tol for k in ("x", "y", "w", "h"))


class Suite:
    def __init__(self, clip: str, edge: Edge, only: str):
        self.clip, self.edge, self.only = clip, edge, only.lower()
        self.results: list[tuple[str, bool, str]] = []
        self.pages = []
        self.srv = None

    def server(self) -> "serve_mock.MockServer":
        if self.srv is None:
            self.srv = serve_mock.MockServer(mockdata.MockSession(self.clip), port=0)
            self.srv.RequestHandlerClass = serve_mock.MockHandler
            self.srv.start_in_thread()
        return self.srv

    def blank_page(self, width=800, height=600, scale=1.0):
        page = self.edge.new_page()
        self.pages.append(page)
        page.set_viewport(width, height, scale)
        return page

    def scene_page(self, width=1093, height=614, scale=1.25, query=""):
        """The self-test page of the hook in a window of this size (CSS pixels) and display scaling, ready and with the video loaded."""
        page = self.blank_page(width, height, scale)
        page.navigate(self.server().url + PAGE + query)
        page.wait_for(READY, 60)
        settle(page)
        return page

    def run(self, name: str, fn) -> None:
        if self.only and self.only not in name.lower():
            return
        t0 = time.time()
        try:
            self.results.append((name, True, str(fn() or "")))
        except (AssertionError, CdpError, Exception) as e:                        # a failed check, or a browser that did not answer
            self.results.append((name, False, f"{type(e).__name__}: {str(e).split(chr(10) + '    at ')[0]}"))
        finally:
            for p in self.pages:
                try:
                    p.close()
                except Exception:
                    pass
            self.pages.clear()
        print(f"{'PASS' if self.results[-1][1] else 'FAIL'}  {name}  ({time.time() - t0:.0f} s)", flush=True)

    def close(self) -> None:
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()


def check(page, name: str, *args, timeout: float = 90.0):
    """Runs a check of video_scene.js; its sentence comes back, a failure raises with the reason the check gives."""
    return page.evaluate(T(name, *args), await_promise=True, timeout=timeout)


def settle(page, quiet: float = 0.3, timeout: float = 10.0) -> None:
    """Waits until the stage has kept its size and the window its scaling for `quiet` seconds (the page lays itself out after the window changed)."""
    last, since, end = None, time.time(), time.time() + timeout
    while time.time() < end:
        now = page.evaluate(STAGE_STATE)
        if now != last:
            last, since = now, time.time()
        elif time.time() - since >= quiet:
            return
        time.sleep(0.05)
    raise CdpError("the stage never kept its size")


# ---------------------------------------------------------------------------------------------------------------------------------- tools/cdp.py
PROBE_KEYS = """(() => {
  document.body.innerHTML = '<input id="i" value=""><button id="b" type="button">press</button>';
  window.log = [];
  for (const t of ['keydown', 'keypress', 'keyup']) document.addEventListener(t, (e) => window.log.push([t, e.key, e.code, e.keyCode, e.charCode, e.repeat]), true);
  document.getElementById('b').addEventListener('click', () => window.log.push(['click']));
  document.getElementById('i').focus();
  return true;
})()"""


def check_keys(suite: Suite) -> str:
    page = suite.blank_page()
    page.navigate("about:blank")
    page.evaluate(PROBE_KEYS)
    value = lambda: page.evaluate("document.getElementById('i').value")  # noqa: E731
    caret = lambda: page.evaluate("document.getElementById('i').selectionStart")  # noqa: E731
    log = lambda: page.evaluate("window.log")  # noqa: E731
    for ch in "abc":
        page.key(ch)
    assert value() == "abc", f"typed abc, the field holds {value()!r}"
    page.key("Backspace")
    assert value() == "ab", f"Backspace should delete a character (the field holds {value()!r})"
    page.key("ArrowLeft")
    assert caret() == 1, f"ArrowLeft should move the caret to 1, it is at {caret()}"
    page.key("x")
    assert value() == "axb", f"typing at the caret: {value()!r}"
    page.key("Home")
    page.key("Delete")
    assert value() == "xb", f"Home, Delete: {value()!r}"
    page.key("ArrowRight")
    assert caret() == 1, "ArrowRight after Delete at the start"
    page.evaluate("window.log.length = 0")
    for key in ("Backspace", "Enter", "Escape", "ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown", "PageUp", "PageDown"):
        page.key(key)
    downs = {e[1]: e for e in log() if e[0] == "keydown"}
    want = {"Backspace": 8, "Enter": 13, "Escape": 27, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, "PageUp": 33, "PageDown": 34}
    for key, vk in want.items():
        e = downs.get(key)
        assert e is not None, f"no keydown for {key}"
        assert e[3] == vk and e[2] == key and e[5] is False, f"{key}: keyCode {e[3]} (want {vk}), code {e[2]!r}, repeat {e[5]}"
    presses = [e for e in log() if e[0] == "keypress"]
    assert [e[4] for e in presses] == [13], f"only Enter makes a keypress (charCode 13) among these keys: {presses}"
    ups = {e[1] for e in log() if e[0] == "keyup"}
    assert ups == set(want), f"key-up events for {sorted(ups)}"
    # Enter presses a focused button (that needs the keypress); so does Space
    page.evaluate("window.log.length = 0; document.getElementById('b').focus()")
    page.key("Enter")
    page.key(" ")
    clicks = [e for e in log() if e[0] == "click"]
    assert len(clicks) == 2, f"Enter and Space on a focused button should click it twice, got {len(clicks)}"
    # a held arrow key: auto-repeat down events carry repeat = true and the key code
    page.evaluate("window.log.length = 0; document.getElementById('i').focus()")
    page.key_hold("ArrowRight", "", 5, gap=0.02)
    held = [e for e in log() if e[0] == "keydown"]
    assert len(held) == 6 and [e[5] for e in held] == [False] + [True] * 5 and all(e[3] == 39 and e[2] == "ArrowRight" for e in held), f"held arrow: {held}"
    # the letters keep working as before (code worked out, or given)
    page.evaluate("window.log.length = 0")
    page.key("a", code="KeyA")
    page.key("q")
    letters = [e for e in log() if e[0] == "keydown"]
    assert [(e[1], e[2], e[3]) for e in letters] == [("a", "KeyA", 65), ("q", "KeyQ", 81)], f"letters: {letters}"
    return "Backspace, Enter, Escape, the arrows and Page keys arrive with keyCode and code and act (delete, caret, press a button); a held arrow repeats"


PROBE_MOUSE = """(() => {
  document.body.style.margin = '0';
  document.body.innerHTML = '<div id="p" style="position:absolute;left:100px;top:120px;width:300px;height:200px;background:#ccc"></div>';
  const p = document.getElementById('p');
  window.log = [];
  const rec = (e) => window.log.push([e.type, e.clientX, e.clientY, e.buttons, e.button, e.detail]);
  for (const t of ['pointerdown', 'pointermove', 'pointerup', 'mousedown', 'mousemove', 'mouseup', 'click', 'dblclick']) p.addEventListener(t, rec);
  p.addEventListener('pointerdown', (e) => p.setPointerCapture(e.pointerId));
  return true;
})()"""


def check_mouse(suite: Suite) -> str:
    page = suite.blank_page(800, 600, 2.0)
    page.navigate("about:blank")
    m = page.window_metrics()
    assert m == {"w": 800, "h": 600, "dpr": 2}, f"window {m}"
    page.evaluate(PROBE_MOUSE)
    log = lambda: page.evaluate("window.log")  # noqa: E731
    # a drag from (150, 160) to (390, 300) in 10 steps, ending far from where it began (the pointer is captured, so the element still gets every move)
    page.drag(150, 160, 390, 300, steps=10)
    ev = log()
    downs = [e for e in ev if e[0] == "pointerdown"]
    ups = [e for e in ev if e[0] == "pointerup"]
    held = [e for e in ev if e[0] == "pointermove" and e[3] == 1]
    assert len(downs) == 1 and downs[0][1:3] == [150, 160] and downs[0][3] == 1 and downs[0][4] == 0, f"pointerdown: {downs} (CSS pixels, buttons 1, button 0)"
    assert len(held) == 10, f"{len(held)} pointer moves with the button held, expected 10: {[e for e in ev if e[0] == 'pointermove']}"
    for k, e in enumerate(held, 1):
        want = [150 + 240 * k / 10, 160 + 140 * k / 10]
        assert abs(e[1] - want[0]) < 0.01 and abs(e[2] - want[1]) < 0.01, f"step {k} at {e[1:3]}, expected {want}"
    assert held[-1][1:3] == [390, 300], f"the last step must be exactly the end point, got {held[-1][1:3]}"
    assert len(ups) == 1 and ups[0][1:3] == [390, 300] and ups[0][3] == 0, f"pointerup: {ups}"
    order = [e[0] for e in ev if e[0] in ("pointerdown", "pointerup")]
    assert order == ["pointerdown", "pointerup"], order
    assert not [e for e in ev if e[0] == "pointermove" and e[3] not in (0, 1)], "odd buttons value on a move"
    mouse_held = [e for e in ev if e[0] == "mousemove" and e[3] == 1]
    assert len(mouse_held) == 10, f"{len(mouse_held)} mouse moves with the button held"
    # a path through several points: the button stays down all the way and goes up on the last point
    page.evaluate("window.log.length = 0")
    page.drag_path([(120, 140), (200, 140), (200, 260)], steps=4)
    ev = log()
    held = [e for e in ev if e[0] == "pointermove" and e[3] == 1]
    assert len(held) == 8 and held[3][1:3] == [200, 140] and held[-1][1:3] == [200, 260], f"path: {held}"
    assert [e for e in ev if e[0] == "pointerup"][0][1:3] == [200, 260]
    # a double click: two clicks with detail 1 and 2, then dblclick
    page.evaluate("window.log.length = 0")
    page.click_at(250, 200, count=2)
    names = [(e[0], e[5]) for e in log() if e[0] in ("click", "dblclick")]
    assert names == [("click", 1), ("click", 2), ("dblclick", 2)], f"double click: {names}"
    downs = [e for e in log() if e[0] == "mousedown"]
    assert [e[3] for e in downs] == [1, 1] and [e[1:3] for e in downs] == [[250, 200]] * 2, f"mousedown: {downs}"
    # a single click is still one click
    page.evaluate("window.log.length = 0")
    page.click_at(250, 200)
    names = [(e[0], e[5]) for e in log() if e[0] in ("click", "dblclick")]
    assert names == [("click", 1)], f"single click: {names}"
    # display scaling alone: the page area keeps its size
    page.set_dpr(1.5)
    m = page.window_metrics()
    assert m == {"w": 800, "h": 600, "dpr": 1.5}, f"set_dpr(1.5): {m}"
    page.set_viewport(1093, 614, 1.25)
    assert page.window_metrics() == {"w": 1093, "h": 614, "dpr": 1.25}
    page.clear_viewport()
    after = page.window_metrics()
    assert after["dpr"] != 1.25 or after["w"] != 1093, f"clear_viewport left the override in place: {after}"
    return "a drag of 10 steps arrives as pointerdown (buttons 1), 10 moves with the button held ending exactly on the end point, pointerup; also through several points; a double click; set_dpr keeps the window size"


# ---------------------------------------------------------------------------------------------------------------------------------- ctx.scene
def check_hook(suite: Suite) -> str:
    page = suite.scene_page()
    return check(page, "hook")


def check_rect(suite: Suite) -> str:
    page = suite.scene_page(*WINDOWS[0][1:])
    lines = []
    for label, w, h, scale in WINDOWS:
        page.set_viewport(w, h, scale)
        settle(page)
        lines.append(check(page, "rect", label, scale))
    return "; ".join(lines)


def check_rect_letterbox(suite: Suite) -> str:
    """A tall window: the stage is taller than the picture, so the bars are above and below instead of at the sides."""
    page = suite.scene_page(1500, 1100, 1.0)
    r = page.evaluate("window.__app.ctx.scene.rect()")
    assert r["y"] > 50 and r["x"] < 0.5, f"this window should leave bars above and below the picture, rect is {r}"
    return check(page, "rect", "tall window", 1.0)


def check_layout_events(suite: Suite) -> str:
    page = suite.scene_page(1093, 614, 1.25)
    page.evaluate(T("layoutStart"))
    before = page.evaluate("window.__app.ctx.scene.rect()")
    assert page.evaluate(T("layoutCount")) == 0, "onLayout must not call for a layout that happened before the call of onLayout"
    page.set_viewport(1500, 900, 1.0)
    page.wait_for(T("layoutCount") + " >= 1", 10)
    settle(page)
    rep = page.evaluate(T("layoutReport"))
    after = rep["rect"]
    assert not box_equal(before, after, 0.5), f"the window changed but the rectangle did not: {before} -> {after}"
    for s in rep["seen"]:
        assert s["arg"] is not None and box_equal(s["arg"], s["now"], 0), f"the argument {s['arg']} is not rect() at that moment {s['now']}"
        assert box_equal(s["arg"], s["style"], 0.01), f"the argument {s['arg']} is not where layout() put the gaze layer {s['style']} (called before it was placed?)"
        assert s["dpr"] == 1.0, f"called while window.devicePixelRatio was {s['dpr']}, not yet the new scaling"
    assert box_equal(rep["seen"][-1]["arg"], after, 0), "the last call does not carry the rectangle that is now valid"
    first = rep["firstDelivery"]                                                      # the page's own observer of the stage runs right after the video part's
    assert first is not None and first["last"] is not None and box_equal(first["last"], first["rect"], 0), (
        f"when the stage had its new size the call for it had not been made yet (waiting for a later layout pass?): {first}")
    for a, b in zip(rep["seen"], rep["seen"][1:]):
        assert not box_equal(a["arg"], b["arg"], 0), "two calls in a row for the same rectangle"
    n = rep["count"]
    page.evaluate(T("layoutQuiet"))
    page.set_viewport(1500, 900, 1.0)                                                 # the same window again: nothing changed
    time.sleep(0.5)
    assert page.evaluate(T("layoutCount")) == n, "a call although the window did not change"
    # the display scaling is part of what changed: the same size at another scaling, once the video part looks again
    page.set_dpr(2.0)
    page.evaluate(T("callResize"))
    assert page.evaluate(T("layoutCount")) == n + 1, "no call for a new display scaling"
    rep = page.evaluate(T("layoutReport"))
    assert rep["seen"][-1]["dpr"] == 2.0 and box_equal(rep["seen"][-1]["arg"], after, 0.01), f"the call for the new scaling: {rep['seen'][-1]}"
    n += 1
    # off() ends it (twice is harmless); a later change reaches nobody
    page.evaluate(T("layoutStop"))
    page.set_viewport(1280, 720, 1.5)
    settle(page)
    time.sleep(0.3)
    last = page.evaluate("window.__app.ctx.scene.rect()")
    assert not box_equal(last, after, 0.5), "the window changed but the rectangle did not, so the missing calls prove nothing"
    assert page.evaluate(T("layoutCount")) == n, "calls after off()"
    return f"{n - 1} call(s) for the window change {after['w']:.0f} px wide, each with the rectangle that was valid at that moment; none for an unchanged picture; one for a new scaling; none after off()"


def check_frame_paused(suite: Suite) -> str:
    return check(suite.scene_page(), "frameMsPaused")


def check_frame_after_seek(suite: Suite) -> str:
    page = suite.scene_page()
    return check(page, "frameMsAfterSeek") + " | " + check(page, "frameMsFallback")


def check_frame_stepping(suite: Suite) -> str:
    return check(suite.scene_page(), "frameMsStepping")


def check_frame_playing(suite: Suite) -> str:
    return check(suite.scene_page(), "frameMsPlaying")


def check_on_frame(suite: Suite) -> str:
    return check(suite.scene_page(), "onFrame")


def check_destroy(suite: Suite) -> str:
    return check(suite.scene_page(), "destroy")


def check_no_video(suite: Suite) -> str:
    return check(suite.scene_page(query="?novideo=1"), "absentWithoutVideo")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it); default: GAZEWAKE_TEST_CLIP")
    ap.add_argument("--edge", default=None)
    ap.add_argument("--only", default="", help="run only the checks whose name contains this text")
    args = ap.parse_args(argv)
    if not args.clip or not Path(args.clip).exists() or not Path(args.clip).with_suffix(".frames.json").exists():
        print("The clip or its .frames.json was not found. Make one with tools/make_synthetic_video.py and pass it with --clip (or set GAZEWAKE_TEST_CLIP).")
        return 1
    suite_results: list[tuple[str, bool, str]] = []
    with Edge(args.edge) as edge:
        suite = Suite(args.clip, edge, args.only)
        try:
            suite.run("cdp.py: real keys (Backspace, Enter, Escape, arrows, Page keys, held key) arrive with their key codes and do what they do", lambda: check_keys(suite))
            suite.run("cdp.py: a real mouse drag, a path, a double click and the display scaling", lambda: check_mouse(suite))
            suite.run("ctx.scene exists after mount, with stage, video, rect, frameMs, onFrame, onLayout", lambda: check_hook(suite))
            suite.run("ctx.scene is absent when no video part is mounted", lambda: check_no_video(suite))
            suite.run("rect() is the picture rectangle that layout() gives the gaze layer, at four window sizes and display scalings", lambda: check_rect(suite))
            suite.run("rect() in a tall window (bars above and below)", lambda: check_rect_letterbox(suite))
            suite.run("onLayout: called with the new rectangle after the window changed, not otherwise, not after off()", lambda: check_layout_events(suite))
            suite.run("frameMs() paused on a frame is that frame's stamp, not clock.t", lambda: check_frame_paused(suite))
            suite.run("frameMs() right after a seek is still the showing frame; before any frame is presented it is the clock's", lambda: check_frame_after_seek(suite))
            suite.run("frameMs() while stepping frame by frame", lambda: check_frame_stepping(suite))
            suite.run("onFrame while playing: one call per presented frame with that frame's stamp", lambda: check_frame_playing(suite))
            suite.run("onFrame after seeks, off(), several listeners, a failing listener", lambda: check_on_frame(suite))
            suite.run("destroy() deletes ctx.scene and silences the listeners; a new mount makes a new scene", lambda: check_destroy(suite))
        finally:
            suite_results = suite.results
            suite.close()
    width = max([len(n) for n, _, _ in suite_results] + [10])
    print()
    for name, ok, detail in suite_results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:{width}}  {detail}")
    failed = [r for r in suite_results if not r[1]]
    if not suite_results:
        print(f"\nNo check has '{args.only}' in its name.")
        return 1
    print(f"\n{len(suite_results) - len(failed)} of {len(suite_results)} checks passed  ->  {'PASS' if not failed else 'FAIL'}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
