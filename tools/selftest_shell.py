"""Developer check of the front-end shell against the MOCK session (made-up data, synthetic video): starts the mock server, runs Microsoft Edge
headless on the self-test page and prints a PASS / FAIL table.

    python -I -B -X utf8 tools/selftest_shell.py --clip "<folder>/clip90.mp4" [--only <part of a test name>] [--size 1500x900] [--dpr 1.25] [--dark]
    python -I -B -X utf8 tools/selftest_shell.py --clip "<folder>/clip90.mp4" --screenshot out.png [--at 20] [--size 1280x720] [--dark]
    python -I -B -X utf8 tools/selftest_shell.py --clip "<folder>/clip90.mp4" --windows-only [--shots <folder>]     # only the real-window checks below

The clip comes from tools/make_synthetic_video.py (the .mp4 and its .frames.json next to it); it is a test fixture and never lies inside the
repository. The self-test page (gazewake/web/selftest/shell.html) posts its result to the mock server; the long frame-stepping check (every frame
of the clip forward and back) takes a few minutes, so progress lines are printed. The second form takes a picture of the whole viewer on the mock
data instead (--at = seconds into the clip) so that the layout can be looked at. Edge runs with a throw-away profile and is closed afterwards
(only the process started here is stopped). Exit code 0 = every check passed.

After the page checks a second part drives Edge over the DevTools protocol (tools/cdp.py) for what a page cannot do to itself - change the size of its own
window: the side panel folds when the analysis drawer is open and the window is too narrow (also when the drawer comes back open after a reload, and
when the window is narrowed or widened while it is open), and at every window size of small laptops and common screens (LAPTOP_WINDOWS: 1093 x 614 is a
1366 x 768 screen at 125 %, 1280 x 592 a maximised browser on a 1280 x 720 screen ...), with the drawer closed and open on every tab, the targets of
gazewake/web/selftest/layout.js are met: the map view at least 120 px high (in a window of 614 px or more), no scroll bar, nothing clipped or overlapping,
the annotation lane whole, a compact playback bar; the map's toolbar and footer (with the privacy sentence of "Show map background") and the hint of the
signal panel are whole. A table of the measured heights ends the report. --shots <folder> saves a picture of every state (light and dark), to be looked at.
The drawer is also opened with the most tabs it is built for (eleven: gazewake/web/selftest/drawer_tabs.html) in the 1093 x 614 window: every tab fits inside the
drawer on at most three lines and the open tool keeps its room. --only <text> also picks among these window checks (with --windows-only).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import mockdata  # noqa: E402
import serve_mock  # noqa: E402

import cdp  # noqa: E402

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]


def start_mock(clip: str) -> "serve_mock.MockServer":
    srv = serve_mock.MockServer(mockdata.MockSession(clip), port=0)
    srv.RequestHandlerClass = serve_mock.MockHandler
    srv.start_in_thread()
    return srv


def edge_command(edge: str, profile: str, size: str, dark: bool, dpr: float | None, url: str, extra: list[str]) -> list[str]:
    w, h = size.lower().split("x")
    cmd = [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio",
           "--autoplay-policy=no-user-gesture-required", f"--user-data-dir={profile}", f"--window-size={w},{h}"]
    if dark:
        cmd.append("--force-dark-mode")                       # makes "prefers-color-scheme: dark" true in the page
    if dpr:
        cmd.append(f"--force-device-scale-factor={dpr}")      # like Windows display scaling (1.25 = 125 %); the page sees window.devicePixelRatio
    return cmd + extra + [url]


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)   # only the browser started here, never by name


def run_selftest(args, edge: str) -> int:
    srv = start_mock(args.clip)
    profile = tempfile.mkdtemp(prefix="gazewake_shell_")
    url = srv.url + "static/selftest/shell.html" + (f"?only={args.only}" if args.only else "")
    proc = subprocess.Popen(edge_command(edge, profile, args.size, args.dark, args.dpr, url, []), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    seen = 0
    final = None
    last_progress = "nothing yet"
    try:
        while final is None and time.time() - t0 < args.timeout:
            srv.selftest_event.wait(3)
            srv.selftest_event.clear()
            while seen < len(srv.selftest_results):
                r = srv.selftest_results[seen]
                seen += 1
                if r.get("kind") == "progress":
                    last_progress = r.get("text", "")
                    print(f"  [{time.time() - t0:5.0f} s] {last_progress}", flush=True)
                elif r.get("final"):
                    final = r
            if final is None and proc.poll() is not None:
                break
    finally:
        stop(proc)
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(profile, ignore_errors=True)
    if final is None:
        print(f"FAILED: the page did not report a result within {args.timeout} s (last progress: {last_progress}).")
        return 1
    print(f"\nbrowser: {final.get('userAgent', '?').split(' ')[-1]}  window {final.get('window')}  devicePixelRatio {final.get('dpr')}  took {final.get('seconds')} s\n")
    tests = final.get("tests", [])
    width = max([len(t["name"]) for t in tests] + [10])
    print(f"{'result':6}  {'test':{width}}  {'ms':>7}  detail")
    for t in tests:
        detail = (t.get("detail") or "").replace("\n", " ")
        print(f"{'PASS' if t['ok'] else 'FAIL':6}  {t['name']:{width}}  {t['ms']:7d}  {detail[:140] if t['ok'] else detail}")
    failed = [t for t in tests if not t["ok"]]
    if final.get("fatal"):
        print(f"\nFATAL (the run stopped early): {final['fatal']}")
    print(f"\n{len(tests) - len(failed)} passed, {len(failed)} failed  ->  {'PASS' if final.get('ok') else 'FAIL'}")
    return 0 if final.get("ok") else 1


def run_screenshot(args, edge: str) -> int:
    srv = start_mock(args.clip)
    profile = tempfile.mkdtemp(prefix="gazewake_shell_")
    out = Path(args.screenshot).resolve()
    url = srv.url + f"?t={args.at}"
    proc = subprocess.Popen(edge_command(edge, profile, args.size, args.dark, args.dpr, url, [f"--screenshot={out}", "--virtual-time-budget=8000"]),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        proc.wait(timeout=120)
    except subprocess.TimeoutExpired:
        print("FAILED: the browser took too long.")
    finally:
        stop(proc)
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(profile, ignore_errors=True)
    print(f"wrote {out}" if out.exists() else "FAILED: no picture was written.")
    return 0 if out.exists() else 1


READY = "document.querySelector('#app') && document.querySelector('#app').dataset.state === 'ready'"
DRAWER = "document.querySelector('#app').dataset.analysis"

# the window sizes of small laptops and common screens: the page area in CSS pixels, and the display scaling (a 1366 x 768 screen at 125 % is 1093 x 614)
LAPTOP_WINDOWS = [
    ("1366x768 screen at 125 %", 1093, 614, 1.25),
    ("1536x864 screen at 125 %", 1229, 691, 1.25),
    ("1280x720 screen, browser maximised", 1280, 592, 1.0),
    ("1280 x 720", 1280, 720, 1.0),
    ("1366 x 768", 1366, 768, 1.0),
    ("1536 x 864", 1536, 864, 1.0),
    ("1920 x 1080", 1920, 1080, 1.0),
    ("1920x1080 screen at 150 %", 1280, 720, 1.5),
]
DRAWER_STATES = ("closed", "metrics", "gaze", "alignment")
# the drawer with as many tabs as it is built for (layout.js: TARGETS.drawerTabsMax), in the smallest laptop window: the ids are the lower-case labels in selftest/drawer_tabs.js
ALL_TABS = ("metrics", "gaze", "alignment", "areas", "statistics", "clap", "survey", "stimulus", "live", "voice", "face")
ALL_TABS_WINDOW = ("1366x768 screen at 125 %", 1093, 614, 1.25)

# the numbers and the verdict of selftest/layout.js for the window the page is in (the DevTools protocol sets the window; the page measures itself)
LAYOUT = "import('./static/selftest/layout.js').then((L) => { const m = L.measureLayout(); return { rows: L.judgeLayout(m), sum: L.summary(m), bar: Math.round(m.transport.width), drawer: m.drawer }; })"
LAYOUT_BESIDE = LAYOUT.replace("./static/selftest/layout.js", "./layout.js")      # the same, asked from a page that lies in selftest/ itself

# what is whole inside the map panel and the signal panel (everything in CSS pixels); the problems are plain sentences
CLIPPING = """(() => {
  const R = (e) => e.getBoundingClientRect();
  const q = (s) => document.querySelector(s);
  const problems = [];
  const panel = R(q('#panel-map'));
  for (const [name, sel] of [['the map toolbar', '.gw-map-bar'], ['the map footer', '.gw-map-foot'], ['the label of Show map background', '.gw-map-foot label']]) {
    const e = q(sel);
    if (!e) { problems.push(name + ' is missing'); continue; }
    const r = R(e);
    if (r.bottom > panel.bottom + 0.5 || r.top < panel.top - 0.5 || r.right > panel.right + 0.5 || r.left < panel.left - 0.5) problems.push(name + ' is cut off: ' + Math.round(r.top) + '..' + Math.round(r.bottom) + ' in a panel of ' + Math.round(panel.top) + '..' + Math.round(panel.bottom));
  }
  const label = q('.gw-map-foot label span');
  if (label && label.scrollWidth > label.clientWidth + 1) problems.push('the privacy sentence is wider than its box');
  const view = q('.gw-map-view');
  if (!view || R(view).height < 40) problems.push('the map itself has no room (' + (view ? Math.round(R(view).height) : 0) + ' px)');
  const hint = q('.gw-hint');
  if (hint && hint.offsetParent !== null && hint.scrollWidth > hint.clientWidth + 1) problems.push('the hint of the signal panel is cut off (' + hint.scrollWidth + ' > ' + hint.clientWidth + ')');
  const bar = q('.gw-toolbar');
  if (bar && bar.scrollWidth > bar.clientWidth + 1) problems.push('the toolbar of the signal panel is wider than the panel');
  const dr = q('#analysis');
  const docH = document.documentElement.scrollHeight, docW = document.documentElement.scrollWidth;
  return { problems, panelH: Math.round(panel.height), viewH: view ? Math.round(R(view).height) : 0, hint: hint && hint.offsetParent !== null ? hint.innerText.length : 0, drawer: dr ? Math.round(R(dr).width) : 0, main: Math.round(R(q('.main')).width), page: [docW, docH, innerWidth, innerHeight] };
})()"""


def run_window_checks(args, edge_path: str) -> int:
    """The checks that need a real window: see the text at the top of this file. -> 0 when all pass."""
    results: list[tuple[str, bool, str]] = []
    table: list[tuple] = []                                  # (label, width, height, scale, drawer state, what the page measured)
    shots = Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    srv = start_mock(args.clip)

    def run(name, fn):
        if args.only and args.only.lower() not in name.lower():
            return
        try:
            results.append((name, True, str(fn() or "")))
        except (AssertionError, cdp.CdpError) as e:
            results.append((name, False, f"{type(e).__name__}: {e}"))
        print(f"{'PASS' if results[-1][1] else 'FAIL'}  {name}", flush=True)

    def viewer(edge, width, height, scale=1.0, dark=False):
        page = edge.new_page()
        page.set_viewport(width, height, scale)
        page.emulate({"prefers-color-scheme": "dark" if dark else "light"})
        page.navigate(srv.url)
        page.wait_for(READY, 40)
        page.evaluate("localStorage.removeItem('gazewake.sidebar')")
        return page

    try:
        with cdp.Edge(edge_path) as edge:
            def fold_follows_the_window():
                page = viewer(edge, 1700, 900)
                try:
                    page.evaluate("localStorage.setItem('gazewake.analysis', JSON.stringify({open: false, tab: 'metrics'}))")
                    page.evaluate("document.body.focus()")
                    page.key("m", code="KeyM")
                    page.wait_for(f"{DRAWER} === 'open'", 5)
                    state = "({side: document.querySelector('#sidebar').dataset.collapsed, first: getComputedStyle(document.querySelector('#app')).gridTemplateColumns.split(' ')[0], main: Math.round(document.querySelector('.main').getBoundingClientRect().width), button: document.querySelector('.sb-analysis').textContent, expanded: document.querySelector('.sb-analysis').getAttribute('aria-expanded')})"
                    wide = page.evaluate(state)
                    assert wide["side"] == "false" and wide["first"] == "300px" and wide["main"] >= 740, f"a 1700 px window has room for both: {wide}"
                    assert wide["button"] == "Close the analysis tools (M)" and wide["expanded"] == "true", f"the button while the drawer is open: {wide}"
                    page.set_viewport(1280, 720, 1.0)                                     # narrowed while the drawer is open
                    page.wait_for("document.querySelector('#sidebar').dataset.collapsed === 'true'", 5)
                    narrow = page.evaluate(state)
                    assert narrow["first"] == "46px" and narrow["main"] >= 740, f"folded at 1280 px: {narrow}"
                    page.set_viewport(1700, 900, 1.0)                                     # widened again
                    page.wait_for("document.querySelector('#sidebar').dataset.collapsed === 'false'", 5)
                    again = page.evaluate(state)
                    assert again["first"] == "300px" and again["main"] >= 740, f"given back at 1700 px: {again}"
                    page.set_viewport(1500, 800, 1.0)                                     # exactly where the old rule jumped: the main column was 660 px wide with the panel open
                    page.wait_for("document.querySelector('#sidebar').dataset.collapsed === 'true'", 5)
                    at1500 = page.evaluate(state)
                    assert at1500["main"] >= 740, f"at 1500 px the main column must keep its room: {at1500}"
                    return f"1700 px: both open (main {wide['main']} px); 1280 px: folded ({narrow['main']} px); 1700 px again: both; 1500 px: folded ({at1500['main']} px)"
                finally:
                    page.close()
            run("sidebar (U5): the side panel folds and unfolds as the window is narrowed and widened with the drawer open", fold_follows_the_window)

            def restored_open():
                page = viewer(edge, 1280, 720)
                try:
                    page.evaluate("document.body.focus()")
                    if page.evaluate(DRAWER) != "open":                                   # (an earlier page of this browser may have left it open)
                        page.key("m", code="KeyM")
                        page.wait_for(f"{DRAWER} === 'open'", 5)
                    page.reload()
                    page.wait_for(READY, 40)
                    got = page.evaluate("({drawer: document.querySelector('#app').dataset.analysis, side: document.querySelector('#sidebar').dataset.collapsed, first: getComputedStyle(document.querySelector('#app')).gridTemplateColumns.split(' ')[0], saved: localStorage.getItem('gazewake.sidebar'), main: Math.round(document.querySelector('.main').getBoundingClientRect().width)})")
                    assert got["drawer"] == "open" and got["side"] == "true" and got["first"] == "46px" and got["main"] >= 740, f"after a reload at 1280 px: {got}"
                    assert got["saved"] in (None, '"open"', "open"), f"the fold must not be remembered as the person's choice: {got['saved']}"
                    if shots:
                        page.screenshot(str(shots / "restored_open_1280x720.png"))
                    page.evaluate("document.body.focus()")
                    page.key("m", code="KeyM")
                    page.wait_for(f"{DRAWER} === 'closed'", 5)
                    page.wait_for("document.querySelector('#sidebar').dataset.collapsed === 'false'", 5)
                    return f"the drawer came back open and the side panel stayed folded away (main column {got['main']} px); closing the drawer gave the panel back"
                finally:
                    page.close()
            run("sidebar (U5): a drawer restored open after a reload at 1280 px folds the side panel at once", restored_open)

            for label, width, height, scale in LAPTOP_WINDOWS:
                for state in DRAWER_STATES:
                    def sized(label=label, width=width, height=height, scale=scale, state=state):
                        for dark in (False, True) if shots else (False,):
                            page = viewer(edge, width, height, scale, dark)
                            try:
                                page.evaluate("document.body.focus()")
                                if state == "closed":
                                    if page.evaluate(DRAWER) == "open":
                                        page.key("m", code="KeyM")
                                        page.wait_for(f"{DRAWER} === 'closed'", 5)
                                else:
                                    if page.evaluate(DRAWER) != "open":
                                        page.key("m", code="KeyM")
                                        page.wait_for(f"{DRAWER} === 'open'", 5)
                                    page.click(f"#an-tab-{state}")
                                    page.wait_for(f"document.querySelector('#an-tab-{state}').getAttribute('aria-selected') === 'true'", 5)
                                time.sleep(0.9)
                                m = page.evaluate(CLIPPING)
                                lay = page.evaluate(LAYOUT, await_promise=True)
                                if not dark:
                                    table.append((label, width, height, scale, state, lay))
                                failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
                                assert not m["problems"] and not failed, "; ".join(m["problems"] + failed)
                                if shots:
                                    page.screenshot(str(shots / f"layout_{width}x{height}_{int(scale * 100)}_{state}{'_dark' if dark else ''}.png"))
                            finally:
                                page.close()
                        s = lay["sum"]
                        return f"map view {s['mapView']} px (map panel {s['mapPanel']}), signals {s['tracks']} px, playback bar {s['transport']} px, video {s['video']} px, main column {s['main']} px, side panel {s['side']}; {len(lay['rows'])} targets met"
                    run(f"layout (G2): {width} x {height} at {int(scale * 100)} %, drawer {state}: map view >= 120 px, no scroll, nothing clipped, lane whole, compact bar", sized)

            def all_tabs():
                label, width, height, scale = ALL_TABS_WINDOW
                for dark in (False, True) if shots else (False,):
                    page = edge.new_page()
                    try:
                        page.set_viewport(width, height, scale)
                        page.emulate({"prefers-color-scheme": "dark" if dark else "light"})
                        page.navigate(srv.url + "static/selftest/drawer_tabs.html")
                        page.wait_for(READY, 40)
                        page.evaluate("document.body.focus()")
                        page.key("m", code="KeyM")
                        page.wait_for(f"{DRAWER} === 'open'", 5)
                        shown = page.evaluate("[...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', ''))")
                        assert shown == list(ALL_TABS), f"the drawer shows the tabs {shown}"
                        for n, tab in enumerate(ALL_TABS, 1):
                            page.click(f"#an-tab-{tab}")
                            page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 5)
                            time.sleep(0.4)
                            m = page.evaluate(CLIPPING)
                            lay = page.evaluate(LAYOUT_BESIDE, await_promise=True)
                            rows = {r["id"]: r for r in lay["rows"]}
                            assert "drawer-tabs" in rows and "drawer-body" in rows, f"tab {tab}: the drawer targets were not judged"
                            assert rows["drawer-tabs"]["got"].startswith(f"{len(ALL_TABS)} tabs"), f"tab {tab}: {rows['drawer-tabs']['got']}"
                            failed = [f"{r['name']}: {r['got']} (need {r['need']})" for r in lay["rows"] if not r["ok"]]
                            assert not m["problems"] and not failed, f"tab {tab}: " + "; ".join(m["problems"] + failed)
                            if not dark and n == len(ALL_TABS):
                                table.append((label, width, height, scale, "11 tabs", lay))
                            if shots and n in (1, len(ALL_TABS)):
                                page.screenshot(str(shots / f"layout_{width}x{height}_{int(scale * 100)}_all_tabs_{tab}{'_dark' if dark else ''}.png"))
                    finally:
                        page.close()
                return f"{rows['drawer-tabs']['got']} in the drawer, the open tool has {rows['drawer-body']['got']}; {len(lay['rows'])} targets met on every tab"
            run(f"layout (G2): {ALL_TABS_WINDOW[1]} x {ALL_TABS_WINDOW[2]} at {int(ALL_TABS_WINDOW[3] * 100)} %, the drawer with eleven tabs: every tab inside the drawer on at most three lines, the open tool keeps its room", all_tabs)
    finally:
        srv.shutdown()
        srv.server_close()
    width = max([len(n) for n, _, _ in results] + [10])
    print()
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:{width}}  {detail}")
    if table:
        print("\nwindow sizes (CSS pixels) and what the page measured, heights in px; the last column is the verdict of the targets")
        print(f"{'window':36} {'size':>10} {'drawer':>9} {'map view':>9} {'map':>5} {'signals':>8} {'bar':>4} {'video':>6} {'main':>5} {'side':>7}  targets")
        for label, width, height, scale, state, lay in table:
            s = lay["sum"]
            bad = [r["id"] for r in lay["rows"] if not r["ok"]]
            print(f"{label:36} {f'{width}x{height}':>10} {state:>9} {s['mapView']:>9} {s['mapPanel']:>5} {s['tracks']:>8} {s['transport']:>4} {s['video']:>6} {s['main']:>5} {s['side']:>7}  {'PASS' if not bad else 'FAIL ' + ', '.join(bad)}")
    failed = [r for r in results if not r[1]]
    if not results:                                                  # --only matched nothing (a typo): that is not a pass
        print(f"\nNo window check has '{args.only}' in its name.")
        return 1
    print(f"\n{len(results) - len(failed)} of {len(results)} window checks passed  ->  {'PASS' if not failed else 'FAIL'}")
    return 0 if not failed else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", required=True, help="the synthetic clip (.mp4 with its .frames.json next to it)")
    ap.add_argument("--edge", default=next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--timeout", type=int, default=1500, help="seconds to wait for the self-test (default 1500)")
    ap.add_argument("--only", default="", help="run only the checks whose name contains this text")
    ap.add_argument("--size", default="1500x900", help="browser window size, e.g. 1280x720")
    ap.add_argument("--dpr", type=float, default=None, help="display scaling, e.g. 1.25 or 1.5 (default: the browser's 1)")
    ap.add_argument("--dark", action="store_true", help="dark colour scheme")
    ap.add_argument("--screenshot", help="take a picture of the viewer instead of running the checks")
    ap.add_argument("--windows-only", action="store_true", help="only the real-window checks (DevTools protocol), not the page checks")
    ap.add_argument("--no-windows", action="store_true", help="only the page checks, not the real-window checks")
    ap.add_argument("--shots", help="with the real-window checks: a folder for pictures of every state")
    ap.add_argument("--at", type=float, default=20.0, help="with --screenshot: seconds into the clip")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if not Path(args.clip).exists() or not Path(args.clip).with_suffix(".frames.json").exists():
        sys.exit("The clip or its .frames.json was not found. Make one with tools/make_synthetic_video.py and pass it with --clip.")
    if args.screenshot:
        return run_screenshot(args, args.edge)
    code = 0 if args.windows_only else run_selftest(args, args.edge)
    if not args.no_windows and not (args.only and not args.windows_only):
        print("\n== real window checks ==", flush=True)
        code |= run_window_checks(args, args.edge)
    return code


if __name__ == "__main__":
    sys.exit(main())
