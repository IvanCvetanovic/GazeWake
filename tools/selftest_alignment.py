"""Developer check of the Alignment tab (and of the panels that redraw on 'data:reloaded') in headless Microsoft Edge. Everything is made up.

    python -I -B -X utf8 tools/selftest_alignment.py --clip "<folder>/clip90.mp4" [--dark] [--scale 1.25] [--only <part of a name>] [--shots <folder>] [--no-keys]

What happens: a synthetic eye-tracker export (the made-up clip as its video), a synthetic study database and a made-up CSV file with a signal in steps of 10 s
(in a folder 'signals' next to the zip, so that the library attaches it by itself) are written to a throw-away folder; the REAL server serves them on a free
port (loopback only); Edge opens gazewake/web/selftest/alignment.html, which clicks, types and looks at what is drawn and posts a table of PASS / FAIL.
Then, unless --no-keys, a second part uses real key presses and real mouse clicks through the DevTools protocol (Tab order, Enter and Space on buttons, typing a number, a
letter in a number field, and the suggestion row of the clap search: nothing is saved before "Use this" is pressed, exactly one request after it, "Dismiss" saves nothing) and,
with --shots, takes pictures (1280 x 720, light and dark) of the tab in several states, to be looked at. Exit code 0 = everything passed.

The made-up files of the world: shiftdemo.csv (one value every 10 s) and swing.csv (an accelerometer at 25 Hz with three claps at 20.0, 21.7 and 23.0 s of its own clock, which the
video would hear 19.0 s later: the suggestion row is tried with the answer of the real route for it). Everything is made up; no real movement file of a second device exists.
"""
import argparse
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not put the repository on the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import contract  # noqa: E402
import synthetic  # noqa: E402
from cdp import CdpError, Edge  # noqa: E402
from gazewake import api_alignment, library, server  # noqa: E402,F401  (importing api_alignment registers the routes of the feature)

if os.environ.get("GAZEWAKE_SELFTEST_WEB"):           # a copy of gazewake/web with one damage in it: used to prove that these checks fail on a damaged copy
    server.WEB_DIR = Path(os.environ["GAZEWAKE_SELFTEST_WEB"]).resolve()
    print(f"NOTE: serving {server.WEB_DIR} instead of gazewake/web (GAZEWAKE_SELFTEST_WEB is set; unset it for a check of the real folder)", flush=True)

NS = 1_000_000_000
SCENES = ["empty", "shift", "invalid", "error", "conflict", "suggest"]
SWING_CLAPS_S = (20.0, 21.7, 23.0)                    # the claps on the clock of the made-up accelerometer file; the video hears them 19.0 s later


def swing_csv(start_ns: int, seconds: float, rate: int = 25, seed: int = 3) -> str:
    """A made-up accelerometer file: gravity on z, an arm swing of 1.8 Hz, seeded noise, and a burst of 3 g (1.0, -0.6, 0.3 times) on x at every clap time."""
    rnd = random.Random(seed)
    n = int(seconds * rate)
    x = [0.5 * math.sin(2 * math.pi * 1.8 * i / rate) + rnd.gauss(0.0, 0.03) for i in range(n)]
    y = [0.5 * math.sin(2 * math.pi * 1.8 * i / rate + 1.0) + rnd.gauss(0.0, 0.03) for i in range(n)]
    z = [1.0 + 0.5 * math.sin(2 * math.pi * 1.8 * i / rate + 2.0) + rnd.gauss(0.0, 0.03) for i in range(n)]
    for c in SWING_CLAPS_S:
        k = round(c * rate)
        for j, f in enumerate((1.0, -0.6, 0.3)):
            x[k + j] += 3.0 * f
    lines = ["timestamp [ns],acc x [g],acc y [g],acc z [g]"]
    lines += [f"{start_ns + round(i / rate * 1e9)},{x[i]!r},{y[i]!r},{z[i]!r}" for i in range(n)]
    return "\r\n".join(lines) + "\r\n"


def make_world(work: Path, clip: str) -> dict:
    """The synthetic recording below `work`, laid out as the library expects it, with a demo signal in the folder 'signals' next to the zip."""
    os.environ["GAZEWAKE_TEST_CLIP"] = clip
    synthetic.SCENE_SIZE = (640, 480)                 # the clip is 640 x 480: the made-up gaze lives in the picture's own pixel space
    video, pts = synthetic.test_clip()
    folder = work / "SampleWalks" / "270720" / "P01" / "eyetracker"
    (folder / "signals").mkdir(parents=True)
    seconds = round(pts[-1] / 1000 + 1)
    info = synthetic.build_export_zip(folder / "export.zip", seconds=seconds, video_bytes=video, deflate=False)
    db = work / "urban_heat.sqlite"
    synthetic.build_urban_heat_db(db, export=info)
    # a made-up signal in steps of 10 s that differ from step to step (so that every step edge is a stroke on the screen): unix_s, "Demo signal [u]"
    base = (info["start_ns"] // (10 * NS)) * 10 - 20
    rows = ["unix_s,Demo signal [u]"] + [f"{base + 10 * k},{10 + 10 * (k % 2) + 0.5 * (k % 3)}" for k in range(seconds // 10 + 8)]
    (folder / "signals" / "shiftdemo.csv").write_text("\r\n".join(rows) + "\r\n", encoding="utf-8")
    (folder / "signals" / "swing.csv").write_text(swing_csv(info["start_ns"], seconds), encoding="utf-8", newline="")
    entries = list(library.scan(str(work / "SampleWalks"), db_path=str(db)))
    assert len(entries) == 1 and len(entries[0].signals) == 2, "the library should find the recording and its two signals files"
    return {"entries": entries, "db": db}


def server_doc(srv, rid: str) -> dict:
    with urllib.request.urlopen(f"{srv.url}api/rec/{rid}/alignment", timeout=20) as r:
        return json.loads(r.read())


def lint_texts(texts) -> list[str]:
    """The banned words and the hedge rule of tests/contract.py in every sentence the suggestion row showed."""
    problems = []
    for text in texts:
        problems += [f"'{word}' ({name}) in {text[:80]!r}" for name, word in contract.banned_hits(text)]
        problems += contract.check_hedged(text, where="suggestion")
    return problems


def run_page_tests(edge: Edge, srv, args) -> int:
    page = edge.new_page()
    page.set_viewport(args.width, args.height, args.scale)
    if args.dark:
        page.emulate({"prefers-color-scheme": "dark"})
    srv.selftest_results.clear()
    srv.selftest_event.clear()
    t0 = time.time()
    url = srv.url + "static/selftest/alignment.html" + (f"?only={args.only}" if args.only else "")
    page.navigate(url)
    got = srv.selftest_event.wait(args.timeout)
    try:
        if not got:
            print(f"FAILED: the page did not report a result within {args.timeout} s.")
            for e in page.events[-5:]:
                print("  browser:", str(e)[:200])
            return 1
        final = srv.selftest_results[-1]
        print(f"browser: {final.get('userAgent', '?').split(' ')[-1]}  window {final.get('window')}  devicePixelRatio {final.get('dpr')}  "
              f"{'dark' if final.get('dark') else 'light'} scheme  took {time.time() - t0:.0f} s\n")
        tests = final.get("tests", [])
        width = max([len(t["name"]) for t in tests] + [10])
        print(f"{'result':6}  {'test':{min(width, 120)}}  {'ms':>6}  detail")
        for t in tests:
            detail = (t.get("detail") or "").replace("\n", " ")
            print(f"{'PASS' if t['ok'] else 'FAIL':6}  {t['name'][:120]:{min(width, 120)}}  {t['ms']:6d}  {detail[:150] if t['ok'] else detail}")
        failed = [t for t in tests if not t["ok"]]
        if final.get("fatal"):
            print(f"\nFATAL (the run stopped early): {final['fatal']}")
        words = lint_texts(final.get("texts", []))
        print(f"\nwording: {len(final.get('texts', []))} sentences of the suggestion row go through the banned-word and hedge lint of tests/contract.py -> "
              f"{'PASS' if not words and len(final.get('texts', [])) >= 6 else 'FAIL: ' + '; '.join(words[:4])}")
        print(f"\n{len(tests) - len(failed)} passed, {len(failed)} failed  ->  {'PASS' if final.get('ok') else 'FAIL'}")
        return 0 if final.get("ok") and not words and len(final.get("texts", [])) >= 6 else 1
    finally:
        page.close()


# ---------------------------------------------------------------------------------------------------------------------------------- real keys and pictures
def real_key(page, key: str, code: str, vk: int, text: str | None = None, modifiers: int = 0) -> None:
    """One key press as the keyboard makes it: key down (with the character it types, if any) and key up. Page.key of tools/cdp.py guesses the virtual
    key code from the letter, which is wrong for a full stop, and sends no character for Enter (a button is then not pressed)."""
    base = {"key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": modifiers}
    down = dict(base, type="keyDown")
    if text is not None:
        down["text"] = down["unmodifiedText"] = text
    page.call("Input.dispatchKeyEvent", down)
    page.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))


ENTER, SPACE = ("Enter", "Enter", 13, chr(13)), (" ", "Space", 32, " ")
READY = "window.__scene === 'ready' || String(window.__scene || '').startsWith('failed')"
FOCUS = "(() => { const e = document.activeElement; return e ? (e.className + '|' + (e.textContent || e.value || '').trim()) : ''; })()"


def open_scene(edge: Edge, srv, scene: str, dark: bool, args):
    page = edge.new_page()
    page.set_viewport(1280, 720, 1.0)
    page.emulate({"prefers-color-scheme": "dark" if dark else "light"})
    page.navigate(srv.url + f"static/selftest/alignment.html?scene={scene}")
    page.wait_for(READY, 40)
    state = page.evaluate("String(window.__scene)")
    if state != "ready":
        page.close()
        raise CdpError(f"the scene '{scene}' did not get ready: {state}")
    return page


def run_keys(edge: Edge, srv, rid: str, args) -> list[tuple[str, bool, str]]:
    out = []

    def case(name, fn):
        t = time.time()
        try:
            detail = fn() or ""
            out.append((name, True, detail))
        except (AssertionError, CdpError) as e:
            out.append((name, False, f"{type(e).__name__}: {e}"))
        print(f"... {name}: {'done' if out[-1][1] else 'FAILED'} ({time.time() - t:.0f} s)", flush=True)

    def tab_order():
        page = open_scene(edge, srv, "empty", args.dark, args)
        try:
            page.evaluate("document.querySelector('.al-row .al-nudge').focus()")
            seen = [page.evaluate(FOCUS)]
            for _ in range(8):
                page.key("Tab", "Tab")
                seen.append(page.evaluate(FOCUS))
            want = ["al-nudge|-10 s", "al-nudge|-1 s", "al-nudge|+1 s", "al-nudge|+10 s", "al-input|", "al-set|Set", "al-reset|Reset", "al-nudge|-10 s", "al-nudge|-1 s"]
            assert seen == want, f"Tab visits {seen}, expected {want}"
            page.key("Tab", "Tab", modifiers=8)                                            # Shift+Tab goes back
            assert page.evaluate(FOCUS) == "al-nudge|-10 s", page.evaluate(FOCUS)
            return "nudge buttons, field, Set, Reset, then the next row; Shift+Tab goes back"
        finally:
            page.close()

    def enter_and_space():
        page = open_scene(edge, srv, "empty", args.dark, args)
        try:
            before = server_doc(srv, rid)
            page.evaluate("document.querySelector('.al-row .al-nudge[data-delta=\"1\"]').focus()")
            real_key(page, *ENTER)
            page.wait_for("document.querySelector('.al-status').dataset.state === 'saved'", 10)
            mid = server_doc(srv, rid)
            first = page.evaluate("document.querySelector('.al-row').dataset.source")
            assert mid["offsets_s"].get(first) == 1 and mid["revision"] == before["revision"] + 1, f"after Enter on '+1 s': {mid}"
            page.evaluate("document.querySelector('.al-row .al-nudge[data-delta=\"10\"]').focus()")
            real_key(page, *SPACE)
            page.wait_for("document.querySelector('.al-row').dataset.shifted === 'true' && document.querySelector('.al-status').dataset.state === 'saved' "
                          "&& document.querySelector('.al-row .al-current').textContent.startsWith('Shift: +11 s')", 10)
            after = server_doc(srv, rid)
            assert after["offsets_s"].get(first) == 11, f"after Space on '+10 s': {after}"
            assert page.evaluate("document.activeElement.className") == "al-nudge", "the button keeps the focus"
            return f"Enter on +1 s and Space on +10 s of '{first}': 0 -> 1 -> 11 s"
        finally:
            page.close()

    def typing():
        page = open_scene(edge, srv, "empty", args.dark, args)
        try:
            page.evaluate("document.querySelector('.al-row[data-source=\"air sensor\"] .al-input').focus()")
            for ch, code, vk in (("4", "Digit4", 52), (".", "Period", 190), ("5", "Digit5", 53)):
                real_key(page, ch, code, vk, ch)
            assert page.evaluate("document.activeElement.value") == "4.5", page.evaluate("document.activeElement.value")
            real_key(page, "m", "KeyM", 77, "m")                                                           # a shortcut key typed into a field belongs to the field
            assert page.evaluate("document.querySelector('#app').dataset.analysis") == "open", "M closed the drawer while typing"
            real_key(page, *ENTER)
            page.wait_for("document.querySelector('.al-status').dataset.state === 'saved'", 10)
            assert server_doc(srv, rid)["offsets_s"].get("air sensor") == 4.5, server_doc(srv, rid)
            assert page.evaluate("document.activeElement.value") == "4.5", "the focus and the number stay in the field"
            # select the number and replace it by a letter the field cannot read
            page.evaluate("document.activeElement.select()")                               # the number is selected: the next key replaces it
            real_key(page, "e", "KeyE", 69, "e")
            assert page.evaluate("document.activeElement.validity.badInput") is True, "the browser should call a lone 'e' bad input"
            real_key(page, *ENTER)
            msg = page.evaluate("document.querySelector('.al-row[data-source=\"air sensor\"] .al-error').textContent")
            assert msg.startswith("That is not a number"), msg
            assert page.evaluate("document.activeElement.getAttribute('aria-invalid')") == "true", "the field is marked"
            assert server_doc(srv, rid)["offsets_s"].get("air sensor") == 4.5, "a letter must not change the saved shift"
            return "4.5 typed with the keyboard and saved; M typed in the field does not close the drawer; a letter is refused in words"
        finally:
            page.close()

    def escape():
        page = open_scene(edge, srv, "empty", args.dark, args)
        try:
            field = "document.querySelector('.al-row[data-source=\"air sensor\"] .al-input')"
            page.evaluate(f"{field}.focus()")
            for ch, code, vk in (("7", "Digit7", 55), (".", "Period", 190), ("5", "Digit5", 53)):
                real_key(page, ch, code, vk, ch)
            assert page.evaluate(f"{field}.value") == "7.5", page.evaluate(f"{field}.value")
            page.key("Escape", "Escape")
            now = page.evaluate(f"({{value: {field}.value, drawer: document.querySelector('#app').dataset.analysis, active: document.activeElement.id}})")
            assert now == {"value": "", "drawer": "open", "active": "an-tab-alignment"}, f"after the first Escape: {now}"
            assert server_doc(srv, rid)["offsets_s"].get("air sensor") is None, "what was typed and dropped must not be saved"
            page.key("Escape", "Escape")
            page.wait_for("document.querySelector('#app').dataset.analysis === 'closed'", 5)
            return "the first Escape drops the typed number and leaves the field (focus on the tab, drawer still open); the second closes the drawer"
        finally:
            page.close()

    def tab_click():
        page = open_scene(edge, srv, "empty", args.dark, args)
        try:
            page.evaluate("document.querySelector('#an-tab-alignment').focus()")
            page.click("#an-tab-metrics")
            page.wait_for("document.querySelector('#an-tab-metrics').getAttribute('aria-selected') === 'true'", 5)
            assert page.evaluate("document.activeElement.id") == "an-tab-metrics", page.evaluate("document.activeElement.id")
            page.click("#an-tab-alignment")
            page.wait_for("document.querySelector('#an-tab-alignment').getAttribute('aria-selected') === 'true'", 5)
            assert page.evaluate("document.activeElement.id") == "an-tab-alignment", page.evaluate("document.activeElement.id")
            return "a real click on a tab moves the focus ring to it, in both directions"
        finally:
            page.close()

    DEMO_ROW = "imported: shiftdemo"

    def suggestion_mouse():
        page = open_scene(edge, srv, "suggest", args.dark, args)
        try:
            before = server_doc(srv, rid)
            assert page.evaluate("!!document.querySelector('.al-suggest-use') && !!document.querySelector('.al-suggest-dismiss')"), "the scene shows no suggestion"
            time.sleep(0.8)
            assert server_doc(srv, rid) == before, "something was saved before the click"
            page.evaluate("document.querySelector('.al-suggest-use').scrollIntoView({block: 'center'})")        # (away from the sticky state line)
            page.click(".al-suggest-use")                                              # a real mouse click
            page.wait_for("document.querySelector('.al-status').dataset.state === 'saved'", 15)
            after = server_doc(srv, rid)
            assert after["offsets_s"] == {DEMO_ROW: 19}, f"after Use this: {after}"
            assert after["revision"] == before["revision"] + 1, f"exactly one save is one revision: {before['revision']} -> {after['revision']}"
            assert page.evaluate("!document.querySelector('.al-suggest')"), "the row stays after the click"
            time.sleep(0.5)
            assert server_doc(srv, rid)["revision"] == after["revision"], "a second save followed"
            return "a real click on Use this: nothing before it; +19 s and one revision after it"
        finally:
            page.close()

    def suggestion_dismiss():
        page = open_scene(edge, srv, "suggest", args.dark, args)
        try:
            before = server_doc(srv, rid)
            page.evaluate("document.querySelector('.al-suggest-dismiss').scrollIntoView({block: 'center'})")
            page.click(".al-suggest-dismiss")
            time.sleep(0.8)
            assert page.evaluate("!document.querySelector('.al-suggest')"), "Dismiss left the row"
            assert server_doc(srv, rid) == before, "Dismiss changed the saved shifts"
            assert page.evaluate("document.activeElement.className") == "al-input", page.evaluate("document.activeElement.className")
            return "a real click on Dismiss: the row goes, the saved shifts stay, the focus is in the number field of the row"
        finally:
            page.close()

    def suggestion_keys():
        page = open_scene(edge, srv, "suggest", args.dark, args)
        try:
            before = server_doc(srv, rid)
            page.evaluate("document.querySelector('.al-suggest-use').focus()")
            seen = [page.evaluate(FOCUS)]
            for _ in range(2):
                page.key("Tab", "Tab")
                seen.append(page.evaluate(FOCUS))
            assert seen == ["al-suggest-use|Use this", "al-suggest-dismiss|Dismiss", "al-nudge|-10 s"], f"Tab visits {seen}"
            assert server_doc(srv, rid) == before, "moving the focus saved something"
            page.evaluate("document.querySelector('.al-suggest-dismiss').focus()")
            real_key(page, *SPACE)                                                      # Space on Dismiss
            time.sleep(0.5)
            assert page.evaluate("!document.querySelector('.al-suggest')") and server_doc(srv, rid) == before, "Space on Dismiss"
        finally:
            page.close()
        page = open_scene(edge, srv, "suggest", args.dark, args)
        try:
            before = server_doc(srv, rid)
            page.evaluate("document.querySelector('.al-suggest-use').focus()")
            real_key(page, *ENTER)                                                      # Enter on Use this
            page.wait_for("document.querySelector('.al-status').dataset.state === 'saved'", 15)
            after = server_doc(srv, rid)
            assert after["offsets_s"] == {DEMO_ROW: 19} and after["revision"] == before["revision"] + 1, f"after Enter on Use this: {after}"
            return "Tab: Use this, Dismiss, then the nudge buttons; Space on Dismiss saves nothing; Enter on Use this saves +19 s once"
        finally:
            page.close()

    case("real keys: Tab order of the controls", tab_order)
    case("real mouse: the suggestion row: nothing is saved before Use this, one save after it", suggestion_mouse)
    case("real mouse: Dismiss saves nothing", suggestion_dismiss)
    case("real keys: the suggestion row (Tab order, Space on Dismiss, Enter on Use this)", suggestion_keys)
    case("real keys (U17 c): Escape in the number field first leaves the field, then closes the drawer", escape)
    case("real mouse (U11): a click on a tab moves the focus to it", tab_click)
    case("real keys: Enter and Space on the nudge buttons", enter_and_space)
    case("real keys: typing a number, M in a field, a letter in a number field", typing)
    return out


def take_shots(edge: Edge, srv, folder: Path, args) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    bad = 0
    for scene in SCENES:
        for dark in (False, True):
            name = f"{scene}_{'dark' if dark else 'light'}.png"
            try:
                page = open_scene(edge, srv, scene, dark, args)
            except CdpError as e:
                print(f"scene {name}: {e}")
                bad += 1
                continue
            try:
                page.screenshot(str(folder / name))
                print(f"picture {folder / name}")
            finally:
                page.close()
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it)")
    ap.add_argument("--edge", default=None)
    ap.add_argument("--only", default="", help="run only the page checks whose name contains this text")
    ap.add_argument("--dark", action="store_true", help="dark colour scheme")
    ap.add_argument("--scale", type=float, default=1.0, help="display scaling, e.g. 1.25")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--shots", default=None, help="a folder for pictures of the tab (made-up data) in several states")
    ap.add_argument("--no-keys", action="store_true", help="skip the part with real key presses")
    args = ap.parse_args()
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("A synthetic clip is needed: pass --clip or set GAZEWAKE_TEST_CLIP (made by tools/make_synthetic_video.py).")
    work = Path(tempfile.mkdtemp(prefix="gazewake_align_"))
    srv = None
    code = 0
    try:
        world = make_world(work, args.clip)
        notes = work / "notes"
        srv = server.GazeWakeServer(world["entries"], selftest=True, annotations_dir=notes)
        srv.start_in_thread()
        rid = world["entries"][0].rid
        with Edge(args.edge) as edge:
            code |= run_page_tests(edge, srv, args)
            if not args.no_keys:
                print("\nreal key presses:")
                results = run_keys(edge, srv, rid, args)
                failed = [r for r in results if not r[1]]
                for name, ok, detail in results:
                    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail}" if detail else ""))
                print(f"\n{len(results) - len(failed)} of {len(results)} key checks passed")
                code |= bool(failed)
            if args.shots:
                print("\npictures:")
                code |= bool(take_shots(edge, srv, Path(args.shots), args))
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        for _ in range(10):
            shutil.rmtree(work, ignore_errors=True)
            if not work.exists():
                break
            time.sleep(0.5)
    return 1 if code else 0


if __name__ == "__main__":
    sys.exit(main())
