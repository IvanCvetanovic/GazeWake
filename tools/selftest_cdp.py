"""Browser checks that need a real browser's hands: real key presses (also held down), reloading or leaving the page, the "Leave site?" question, a
page whose GazeWake window was closed, a hidden tab, Windows high contrast, exact window sizes and display scaling. Everything runs against the MOCK
session (made-up data, tools/serve_mock.py) in headless Microsoft Edge driven through the DevTools protocol (tools/cdp.py).

    python -I -B -X utf8 tools/selftest_cdp.py --clip "<folder>/clip90.mp4" [--only <part of a name>] [--shots <folder>] [--tone-clip <clip with sound>]

--shots <folder> also saves a picture of the viewer for every window size, in light, dark and high-contrast colours, so that they can be looked at.
The sound checks need a clip WITH a sound track: --tone-clip names one (tools/make_synthetic_video.py --tone makes it); without it a short one is made first
(about 15 s) and removed afterwards; --no-tone leaves the checks that need it out.
Exit code 0 = every check passed.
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
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import mockdata  # noqa: E402
import serve_mock  # noqa: E402
from cdp import CdpError, Edge  # noqa: E402

READY = ("document.querySelector('#app') && document.querySelector('#app').dataset.state === 'ready' && document.querySelector('.gw-ann-status') "
         "&& document.querySelector('.gw-ann-status').textContent === 'saved'")
ANN_STATE = "document.querySelector('.gw-ann-status') && document.querySelector('.gw-ann-status').dataset.state"

# the screens people have, as the page area a maximised browser leaves (CSS pixels, display scaling)
SCREENS = [
    ("1366x768 screen, browser maximised (100 %)", 1366, 600, 1.0),
    ("1920x1080 screen at 150 %, browser maximised", 1280, 590, 1.5),
    ("1920x1080 screen at 125 %, browser maximised", 1536, 700, 1.25),
    ("1280x720 screen, browser maximised", 1280, 592, 1.0),
    ("1366x768 screen at 125 %, browser maximised", 1093, 500, 1.25),
    ("1536x740 window", 1536, 740, 1.0),
    ("1920x1080 screen, full window", 1920, 940, 1.0),
    ("a small window, 853x480 at 150 %", 853, 480, 1.5),
]

MEASURE = """(() => {
  const R = (s) => document.querySelector(s).getBoundingClientRect();
  const problems = [];
  const panel = R('#panel-tracks'), lane = R('.gw-lane-ann'), head = R('.gw-ann-head');
  const innerH = window.innerHeight, minH = parseFloat(getComputedStyle(document.querySelector('#app')).minHeight) || 0;
  const scrolls = innerH < minH - 0.5;
  if (lane.top < panel.top - 0.5 || lane.bottom > panel.bottom + 0.5) problems.push('the annotation lane (' + Math.round(lane.top) + '..' + Math.round(lane.bottom) + ') is cut off by its panel (' + Math.round(panel.top) + '..' + Math.round(panel.bottom) + ')');
  for (const b of document.querySelectorAll('.gw-lane-ann button')) {
    if (b.hidden) continue;
    const r = b.getBoundingClientRect();
    if (r.bottom > panel.bottom + 0.5 || r.right > head.right + 0.5 || r.left < head.left - 0.5) problems.push('button "' + b.textContent + '" is cut off or sticks out');
    if (r.height < 23.5) problems.push('button "' + b.textContent + '" is only ' + r.height + ' px high');
  }
  const host = document.querySelector('#lanes-host');
  if (host.scrollHeight > host.clientHeight + 1) problems.push('the lanes hide ' + (host.scrollHeight - host.clientHeight) + ' px of their content');
  const tc = document.querySelector('#tracks-host canvas').getBoundingClientRect(), lp = document.querySelector('.gw-lane-plot').getBoundingClientRect();
  if (Math.abs(tc.left - lp.left) > 1 || Math.abs(tc.width - lp.width) > 1) problems.push('the lanes and the signal tracks do not share one time axis');
  const docH = document.documentElement.scrollHeight;
  if (scrolls && docH <= innerH + 1) problems.push('the window is lower than the page minimum (' + minH + ') but the page does not scroll');
  if (!scrolls && docH > innerH + 1) problems.push('the page scrolls (' + docH + ' > ' + innerH + ') although everything fits');
  window.scrollTo(0, 1e6);
  const status = R('#statusline'), transport = R('#transport');
  if (status.bottom > window.innerHeight + 0.5 || transport.top < 0) problems.push('the playback bar or the status line cannot be reached by scrolling');
  window.scrollTo(0, 0);
  const video = R('#panel-video');
  if (video.height < 120) problems.push('the video panel is only ' + Math.round(video.height) + ' px high');
  return { problems, w: innerWidth, h: innerH, dpr: devicePixelRatio, minH, scrolls, lane: Math.round(lane.bottom), panel: Math.round(panel.bottom), video: Math.round(video.height), tracks: Math.round(document.querySelector('#tracks-host').getBoundingClientRect().height) };
})()"""

FORCED = """(() => {
  const cs = (e) => getComputedStyle(e);
  const probe = document.createElement('div'); probe.style.background = 'Highlight'; document.body.append(probe);
  const highlight = cs(probe).backgroundColor; probe.remove();
  const pressed = document.querySelector('[data-tool="gaze"]'), unpressed = document.querySelector('.tp-rate[aria-pressed="false"]');
  const fill = document.querySelector('.scrub-fill'), thumb = document.querySelector('.scrub-thumb'), ann = document.querySelector('.gw-ann');
  const pin = document.querySelector('.gw-ann-pin');
  return { forced: matchMedia('(forced-colors: active)').matches, highlight,
    pressed: [cs(pressed).borderTopWidth, cs(pressed).borderTopStyle, cs(pressed).textDecorationLine],
    unpressed: [cs(unpressed).borderTopWidth, cs(unpressed).borderTopStyle, cs(unpressed).textDecorationLine],
    fill: cs(fill).backgroundColor, thumb: cs(thumb).backgroundColor, ann: [cs(ann).borderTopWidth, cs(ann).borderTopStyle], pin: pin ? cs(pin).backgroundColor : null,
    play: cs(document.querySelector('.tp-play')).borderTopWidth };
})()"""


class Suite:
    def __init__(self, clip: str, edge: Edge, shots: Path | None, only: str):
        self.clip, self.edge, self.shots, self.only = clip, edge, shots, only.lower()
        self.results: list[tuple[str, bool, str]] = []
        self.pages = []

    def server(self, clip: str | None = None) -> "serve_mock.MockServer":
        srv = serve_mock.MockServer(mockdata.MockSession(clip or self.clip), port=0)
        srv.RequestHandlerClass = serve_mock.MockHandler
        srv.start_in_thread()
        return srv

    def viewer(self, srv, width=1366, height=768, scale=1.0, features=None, query="", ready=True):
        page = self.edge.new_page()
        self.pages.append(page)
        page.set_viewport(width, height, scale)
        if features:
            page.emulate(features)
        page.navigate(srv.url + query)
        if ready:
            page.wait_for(READY, 25)
        return page

    def shot(self, page, name: str) -> None:
        if self.shots:
            page.screenshot(str(self.shots / f"{name}.png"))

    def run(self, name: str, fn, clip: str | None = None) -> None:
        if self.only and self.only not in name.lower():
            return
        srv = None
        t0 = time.time()
        try:
            srv = self.server(clip)
            detail = fn(srv) or ""
            self.results.append((name, True, str(detail)))
        except (AssertionError, CdpError, Exception) as e:                      # a failed check, or a browser that did not answer
            self.results.append((name, False, f"{type(e).__name__}: {e}"))
        finally:
            for p in self.pages:
                try:
                    p.close()
                except Exception:
                    pass
            self.pages.clear()
            if srv:
                srv.shutdown()
                srv.server_close()
        print(f"{'PASS' if self.results[-1][1] else 'FAIL'}  {name}  ({time.time() - t0:.0f} s)", flush=True)


def items(srv) -> int:
    return len(srv.mock.annotations["items"])


def settle(seconds: float = 1.2) -> None:
    time.sleep(seconds)


# ---------------------------------------------------------------------------------------------------------------------------------- the checks
def check_layouts(suite: Suite) -> None:
    for tag, w, h, scale in SCREENS:
        def one(srv, tag=tag, w=w, h=h, scale=scale):
            slug = f"{w}x{h}_{scale}"
            page = suite.viewer(srv, w, h, scale)
            time.sleep(0.5)
            m = page.evaluate(MEASURE)
            assert not m["problems"], "; ".join(m["problems"])
            suite.shot(page, f"layout_{slug}_light")
            page.emulate({"prefers-color-scheme": "dark"})
            time.sleep(0.4)
            suite.shot(page, f"layout_{slug}_dark")
            return f"{m['w']}x{m['h']} at {m['dpr']}: annotation lane to {m['lane']} of {m['panel']}, video {m['video']} px, signals {m['tracks']} px" + (", the page scrolls" if m["scrolls"] else "")
        suite.run(f"layout (F01): {tag}", one)


def check_forced_colors(suite: Suite) -> None:
    def one(srv):
        page = suite.viewer(srv, 1366, 768, 1.0, {"forced-colors": "active"})
        time.sleep(0.4)
        m = page.evaluate(FORCED)
        assert m["forced"], "the browser did not switch to forced colors"
        assert m["pressed"][0] == "3px" and m["pressed"][1] == "solid", f"a pressed button is not marked by a thick border: {m['pressed']}"
        assert m["pressed"][:2] != m["unpressed"][:2] or m["pressed"][2] != m["unpressed"][2], f"pressed and not pressed look the same: {m['pressed']} / {m['unpressed']}"
        assert m["fill"] == m["highlight"] and m["thumb"] == m["highlight"], f"the position bar is not drawn in the highlight colour {m['highlight']}: {m['fill']} / {m['thumb']}"
        assert m["ann"][1] != "none" and m["ann"][0] != "0px", f"an annotation has no border: {m['ann']}"
        assert m["play"] != "1px", f"the Play button is not emphasised: {m['play']}"
        suite.shot(page, "forced_colors")
        return "pressed buttons have a thick border, the position bar uses the highlight colour, annotations have a border"
    suite.run("forced colors (F12): pressed buttons, the scrub bar and the annotations stay visible", one)


def check_held_key(suite: Suite) -> None:
    def one(srv):
        page = suite.viewer(srv)
        base = items(srv)
        page.key_hold("a", "KeyA", 14, gap=0.04)
        settle()
        assert items(srv) == base + 1, f"a held A made {items(srv) - base} annotations"
        page.key("Escape", "Escape")
        page.key_hold("1", "Digit1", 12, gap=0.04)
        settle()
        assert items(srv) == base + 2, f"a held 1 made {items(srv) - base - 1} labelled points"
        page.key("Escape", "Escape")
        time.sleep(0.2)
        page.key("ф", "KeyA")
        settle(0.8)
        assert items(srv) == base + 3, "A on a Russian keyboard made no annotation"
        page.key("Escape", "Escape")
        time.sleep(0.2)
        page.key_hold("ф", "KeyA", 10, gap=0.04)
        settle()
        assert items(srv) == base + 4, f"a held Russian A made {items(srv) - base - 3} annotations"
        return "a held A, a held 1 and a held Russian A each make exactly one annotation"
    suite.run("keys (F05, F15): real key presses, held down, also on a Russian keyboard", one)


def check_hot_minute(suite: Suite) -> None:
    def one(srv):
        page = suite.viewer(srv)
        base = items(srv)
        page.click(".sb-hot")
        page.wait_for("document.querySelector('.tp-video').textContent !== '00:00.000'", 5)           # the playhead jumped to the hottest minute
        hot = page.evaluate("document.querySelector('.tp-video').textContent")
        page.key("Home", "Home")
        page.wait_for("document.querySelector('.tp-video').textContent === '00:00.000'", 5)
        page.key("a", "KeyA")
        settle()
        made = [a for a in srv.mock.annotations["items"] if a["id"] not in ("a1", "a2")]
        assert len(made) == 1, f"A made {len(made)} annotations"
        assert made[0]["t0_ms"] == 0 and made[0]["t1_ms"] is None, f"the annotation is {made[0]['t0_ms']}..{made[0]['t1_ms']} ms, expected a point at the playhead (0); the hottest minute is at {hot}"
        return f"after the jump to {hot} and Home, A makes a point at the playhead"
    suite.run("hottest minute (F04): a jump, Home, then A makes a point at the playhead", one)


def check_reload(suite: Suite) -> None:
    for how, delay in (("reload", 0.03), ("reload", 0.12), ("reload", 0.3), ("navigate", 0.1)):
        def one(srv, how=how, delay=delay):
            page = suite.viewer(srv)
            base, rev = items(srv), srv.mock.annotations["revision"]
            page.key("a", "KeyA")
            time.sleep(delay)
            page.events = [e for e in page.events if e["method"] != "Page.loadEventFired"]
            if how == "reload":
                page.reload()
            else:
                page.navigate(srv.url + "?again=1")
            settle(1.0)
            assert items(srv) == base + 1 and srv.mock.annotations["revision"] == rev + 1, \
                f"{how} {delay * 1000:.0f} ms after the change: the server has {items(srv)} annotations (revision {srv.mock.annotations['revision']}), expected {base + 1} (revision {rev + 1})"
            return f"the change reached the server although the page was left {delay * 1000:.0f} ms later"
        suite.run(f"leaving the page (F08): {how} {int(delay * 1000)} ms after a change", one)

    def tab_close(srv):
        page = suite.viewer(srv)
        base = items(srv)
        page.key("a", "KeyA")
        time.sleep(0.1)
        page.close()
        suite.pages.remove(page)
        settle(1.0)
        assert items(srv) == base + 1, "the tab was closed 100 ms after the change and the change is lost"
        return "closing the tab saved it as well"
    suite.run("leaving the page (F08): closing the tab 100 ms after a change", tab_close)


def check_leave_question(suite: Suite) -> None:
    def failing(srv):
        page = suite.viewer(srv)
        srv.set_control(put="500")
        page.key("a", "KeyA")
        page.wait_for(ANN_STATE + " === 'error'", 10)
        page.call("Page.reload", wait=False)
        page.pump(2.0)
        assert page.dialog and page.dialog.get("type") == "beforeunload", f"no 'Leave site?' question while saving fails (dialog: {page.dialog})"
        page.accept_dialog(True)
        return "the browser asks before the page is left while the change could not be saved"
    suite.run("leaving the page (F08): a question while saving fails", failing)

    def healthy(srv):
        page = suite.viewer(srv)
        page.key("a", "KeyA")
        time.sleep(0.05)
        page.events = [e for e in page.events if e["method"] != "Page.loadEventFired"]
        page.call("Page.reload", wait=False)
        page.pump(3.0)
        assert page.dialog is None, f"a question was asked although saving works: {page.dialog}"
        assert not any(e["method"] == "Page.javascriptDialogOpening" for e in page.events), "a dialog opened"
        return "no question before a quick reload while saving works"
    suite.run("leaving the page (F08): no question before a quick reload", healthy)


def check_stale(suite: Suite) -> None:
    def while_open(srv):
        page = suite.viewer(srv)
        folder = tempfile.mkdtemp(prefix="gazewake_dl_")
        try:
            page.allow_downloads(folder)
            srv.set_control(stale=True)                                   # as if GazeWake had been closed and started again with another secret address
            page.key("a", "KeyA")
            page.wait_for(ANN_STATE + " === 'stale'", 10)
            time.sleep(6.5)                                                # longer than the 5 s of the old retry loop
            assert srv.put_attempts == 1, f"the page asked {srv.put_attempts} times: a 404 can never become a success"
            line = page.evaluate("document.querySelector('#statusline').textContent")
            assert "closed or restarted" in line and "Save a copy" in line and "open GazeWake again" in line, f"the status line: {line}"
            assert "Reload this page" not in line, line
            seen = page.evaluate("[...document.querySelectorAll('.gw-lane-ann button')].filter((b) => !b.hidden).map((b) => b.textContent + (b.disabled ? ' (off)' : ''))")
            assert "Save a copy" in seen and "Try again" not in seen and "Save table (off)" in seen, f"buttons: {seen}"
            suite.shot(page, "stale_window")
            page.click(".gw-lane-ann button", "Save a copy")
            end = time.time() + 10
            target = Path(folder) / "annotations_copy.csv"
            while time.time() < end and not target.exists():
                time.sleep(0.2)
            assert target.exists(), "the copy was not downloaded"
            time.sleep(0.3)
            text = target.read_bytes().decode("utf-8")
            assert text.startswith("﻿l") and "start_video_s" in text and "crosses a square" in text and text.count("\r\n") >= 4, f"the copy: {text[:200]!r}"
            return "no endless retrying, plain words, 'Save a copy' downloads what the tab holds"
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    suite.run("window closed or restarted (F06): a page that is open", while_open)

    def on_open(srv):
        srv.set_control(stale=True)
        page = suite.viewer(srv, ready=False)
        page.wait_for("document.querySelector('#overlay') && !document.querySelector('#overlay').hidden && document.querySelector('#overlay-title').textContent === 'This page is out of date'", 15)
        info = page.evaluate("({text: document.querySelector('#overlay-text').textContent, reload: !document.querySelector('#overlay-reload').hidden, skip: !document.querySelector('.skip-link').hidden})")
        assert "Close this tab and open GazeWake again" in info["text"] and "Reload this page" not in info["text"], info["text"]
        assert not info["reload"], "a Reload button is offered (reloading leads to an error page)"
        assert not info["skip"], "the skip link is reachable while only an error is shown"
        suite.shot(page, "stale_on_open")
        return "plain words and no Reload button"
    suite.run("window closed or restarted (F06): a page opened after it", on_open)


def check_choose_list(suite: Suite) -> None:
    def one(srv):
        srv.set_control(library=2)
        page = suite.viewer(srv, ready=False)
        page.wait_for("document.querySelector('#overlay-list') && document.querySelectorAll('#overlay-list a').length === 2", 15)
        page.key("Tab", "Tab")
        where = page.evaluate("({text: document.activeElement.textContent, inList: !!document.activeElement.closest('#overlay-list')})")
        assert where["inList"], f"the first Tab goes to '{where['text']}', not to the first recording"
        suite.shot(page, "choose_a_recording")
        return "the first Tab reaches the first recording"
    suite.run("tab order (F14h): the list of recordings", one)


def check_hidden_tab(suite: Suite) -> None:
    def one(srv):
        page = suite.viewer(srv)
        page.click('[data-act="play"]')
        page.wait_for("document.querySelector('[data-act=play]').getAttribute('aria-label') === 'Pause'", 10)
        other = suite.edge.new_page()
        suite.pages.append(other)
        time.sleep(0.5)
        hidden = page.evaluate("document.visibilityState") == "hidden"
        time.sleep(2.5)
        page.bring_to_front()
        time.sleep(2.0)
        state = page.evaluate("({paused: document.querySelector('video').paused, label: document.querySelector('[data-act=play]').getAttribute('aria-label'), vis: document.visibilityState})")
        assert (state["paused"] and state["label"] == "Play") or (not state["paused"] and state["label"] == "Pause"), \
            f"the video {'is paused' if state['paused'] else 'plays'} but the button says '{state['label']}'"
        return f"after the tab was {'hidden' if hidden else 'not hidden (could not be made hidden here)'} and shown again, the video {'plays' if not state['paused'] else 'is paused'} and the button agrees"
    suite.run("hidden tab (F11): the button agrees with the video", one)


def make_tone_clip(folder: str) -> str:
    """A short synthetic clip with a sound track (a quiet tone and a clap-like burst), made with headless Edge; -> its path."""
    out = os.path.join(folder, "tone.mp4")
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "make_synthetic_video.py"), "--out", out, "--seconds", "6", "--size", "640x480", "--tone"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    if r.returncode != 0 or not os.path.exists(out) or not os.path.exists(os.path.join(folder, "tone.frames.json")):
        raise RuntimeError("the clip with sound could not be made: " + (r.stdout + r.stderr)[-300:])
    return out


def check_sound(suite: Suite, tone_clip: str | None) -> None:
    SOUND = "({muted: document.querySelector('video').muted, volume: Math.round(document.querySelector('video').volume * 100), pressed: document.querySelector('.tp-sound-btn').getAttribute('aria-pressed'), " \
            "slider: document.querySelector('.tp-volume').value, disabled: document.querySelector('.tp-volume').disabled, playing: !document.querySelector('video').paused})"

    def keys(srv):
        page = suite.viewer(srv)
        s = page.evaluate(SOUND)
        assert s["muted"] and s["pressed"] == "false" and s["disabled"] and s["volume"] == 80, f"at first: {s}"
        page.key("s", "KeyS")
        s = page.evaluate(SOUND)
        assert not s["muted"] and s["pressed"] == "true" and not s["disabled"], f"after S: {s}"
        page.key_hold("s", "KeyS", 12, gap=0.04)
        s = page.evaluate(SOUND)
        assert s["muted"] and s["pressed"] == "false", f"a held S must switch once (on -> off): {s}"
        page.key("ы", "KeyS")
        s = page.evaluate(SOUND)
        assert not s["muted"] and s["pressed"] == "true", f"S on a Russian keyboard: {s}"
        page.key_hold("ы", "KeyS", 10, gap=0.04)
        s = page.evaluate(SOUND)
        assert s["muted"], f"a held Russian S must switch once: {s}"
        suite.shot(page, "sound_off")
        return "S switches the sound on and off, a held S once, also on a Russian keyboard"
    suite.run("sound (G1): real key presses of S, held down, also on a Russian keyboard", keys)

    def clicks(srv):
        page = suite.viewer(srv)
        page.click(".tp-sound-btn")
        s = page.evaluate(SOUND)
        assert not s["muted"] and s["pressed"] == "true" and s["volume"] == 80 and not s["disabled"], f"after a click on Sound: {s}"
        page.key(" ", "Space")                                                          # a mouse click leaves no focus on the button: Space plays
        page.wait_for("!document.querySelector('video').paused", 5)
        page.key(" ", "Space")
        page.wait_for("document.querySelector('video').paused", 5)
        # a real click in the middle of the volume slider, then Space must still play (the slider gives up the focus after a mouse choice)
        pos = page.evaluate("(() => { const r = document.querySelector('.tp-volume').getBoundingClientRect(); return [r.left + r.width * 0.25, r.top + r.height / 2]; })()")
        page.click_at(pos[0], pos[1])
        time.sleep(0.2)
        s = page.evaluate(SOUND)
        assert 15 <= s["volume"] <= 35 and s["volume"] == int(s["slider"]), f"a click at a quarter of the slider: {s}"
        focus = page.evaluate("document.activeElement && document.activeElement.className")
        assert "tp-volume" not in str(focus), f"the slider keeps the focus after a mouse click: {focus}"
        page.key(" ", "Space")
        page.wait_for("!document.querySelector('video').paused", 5)
        page.key(" ", "Space")
        page.reload()
        page.wait_for(READY, 25)
        r = page.evaluate(SOUND)
        assert not r["muted"] and r["pressed"] == "true" and r["volume"] == s["volume"] and not r["disabled"], f"after a reload the choice must come back: {r} (before {s})"
        page.key("s", "KeyS")
        page.reload()
        page.wait_for(READY, 25)
        r2 = page.evaluate(SOUND)
        assert r2["muted"] and r2["pressed"] == "false" and r2["disabled"] and r2["volume"] == s["volume"], f"off must come back as off, with the volume: {r2}"
        return f"a click turns it on, Space still plays, a click on the slider sets {s['volume']} %, and after a real reload on and off come back as they were"
    suite.run("sound (G1): the mouse (button and slider), Space afterwards, and the choice after a real reload", clicks)

    if tone_clip:
        def hears(srv):
            page = suite.viewer(srv, 1366, 768, 1.0, ready=False)
            page.wait_for("document.querySelector('#app') && document.querySelector('#app').dataset.state === 'ready'", 25)
            page.click(".tp-sound-btn")
            page.click('[data-act="play"]')
            page.wait_for("!document.querySelector('video').paused && document.querySelector('video').currentTime > 0.3", 10)
            page.wait_for("document.querySelector('video').webkitAudioDecodedByteCount > 0 && document.querySelector('video').currentTime > 2", 15)
            s = page.evaluate("({muted: document.querySelector('video').muted, volume: document.querySelector('video').volume, audio: document.querySelector('video').webkitAudioDecodedByteCount, "
                              "time: document.querySelector('video').currentTime, line: document.querySelector('#statusline').textContent, hasAudioTrack: !!document.querySelector('video').webkitAudioDecodedByteCount})")
            assert not s["muted"] and abs(s["volume"] - 0.8) < 1e-6, f"the sound is not on: {s}"
            assert s["audio"] > 0, f"unmuted playback decoded no audio: {s}"
            assert "no sound" not in s["line"].lower(), f"the page says the recording has no sound although it decoded {s['audio']} bytes of audio: {s['line']}"
            page.key(" ", "Space")
            suite.shot(page, "sound_playing")
            return f"after {s['time']:.1f} s of unmuted playback the browser had decoded {s['audio']} bytes of audio; no 'no sound' note"
        suite.run("sound (G1): a recording with a sound track is heard (the browser decodes audio while it plays unmuted)", hears, clip=tone_clip)

        def silent_when_muted(srv):
            page = suite.viewer(srv)
            page.click('[data-act="play"]')
            page.wait_for("!document.querySelector('video').paused && document.querySelector('video').currentTime > 2.2", 12)
            line = page.evaluate("document.querySelector('#statusline').textContent")
            assert "no sound" not in line.lower(), f"muted playback must not be judged: {line}"
            page.key(" ", "Space")
            return "nothing is said while the sound is off"
        suite.run("sound (G1): while the sound is off the page says nothing about it", silent_when_muted, clip=tone_clip)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the synthetic clip (.mp4 with its .frames.json next to it)")
    ap.add_argument("--edge", default=None)
    ap.add_argument("--only", default="", help="run only the checks whose name contains this text")
    ap.add_argument("--shots", default=None, help="a folder for pictures of the viewer (made-up data)")
    ap.add_argument("--tone-clip", default=os.environ.get("GAZEWAKE_TONE_CLIP"), help="a synthetic clip with a sound track and its .frames.json (default: one is made)")
    ap.add_argument("--no-tone", action="store_true", help="leave out the checks that need a clip with sound")
    a = ap.parse_args()
    if not a.clip or not Path(a.clip).is_file() or not Path(a.clip).with_suffix(".frames.json").is_file():
        sys.exit("A synthetic clip is needed: pass --clip or set GAZEWAKE_TEST_CLIP (made by tools/make_synthetic_video.py).")
    shots = Path(a.shots) if a.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    tone_dir = None
    tone = a.tone_clip if a.tone_clip and Path(a.tone_clip).is_file() and Path(a.tone_clip).with_suffix(".frames.json").is_file() else None
    try:
        if not tone and not a.no_tone and (not a.only or "sound" in a.only.lower()):
            tone_dir = tempfile.mkdtemp(prefix="gazewake_tone_")
            tone = make_tone_clip(tone_dir)
        with Edge(a.edge) as edge:
            suite = Suite(a.clip, edge, shots, a.only)
            for group in (check_layouts, check_forced_colors, check_held_key, check_hot_minute, check_reload, check_leave_question, check_stale, check_choose_list, check_hidden_tab):
                group(suite)
            check_sound(suite, tone)
    finally:
        if tone_dir:
            shutil.rmtree(tone_dir, ignore_errors=True)
    print()
    width = max([len(n) for n, _, _ in suite.results] + [10])
    for name, ok, detail in suite.results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:{width}}  {detail}")
    failed = [r for r in suite.results if not r[1]]
    print(f"\n{len(suite.results) - len(failed)} of {len(suite.results)} checks passed  ->  {'PASS' if not failed and suite.results else 'FAIL'}")
    return 0 if suite.results and not failed else 1


if __name__ == "__main__":
    sys.exit(main())
