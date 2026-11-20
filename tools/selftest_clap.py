"""Developer check of the Clap tab AS A WHOLE (browser self-test; everything is made up).

    python -I -B -X utf8 tools/selftest_clap.py --clip "<folder>/clip90.mp4" [--burst-clip "<folder>/burst.mp4"] [--long-clip "<folder>/burst130.mp4"]
        [--only <part of a name>] [--scheme light|dark|forced|both|all] [--size 1093x614] [--dpr 1.25] [--shots <folder>]

--clip is the ordinary synthetic clip WITHOUT a sound track (tools/make_synthetic_video.py makes it; the environment variable GAZEWAKE_TEST_CLIP is used when it is
not given): it stands for "a recording with no sound track". --burst-clip is a clip WITH a sound track and seeded claps at known times (make_synthetic_video.py
--burst-at 2.0,6.5,14.0,18.0 --burst-seed 11 --seconds 20 --size 320x240, its .frames.json next to it); without it such a clip is made first (about 30 s) in a throw-away
folder. --long-clip (optional, longer than 125 s, claps at 2, 61 and 126 s: --seconds 130 --burst-at 2.0,61.0,126.0 --burst-seed 5; it takes as long as it is long to
record) adds the checks that need more than one piece of the search and a clap far into the sound track, where the uneven time stamps of a recorder add up.
Nothing here uses a real recording. The other self-tests test the parts (tests/test_clap_sync*.py the server side, gazewake/web/selftest/clap_sync_cases.js the page against
a fake server); this one joins them. Edge (headless, a throw-away profile, stopped by its own process id) opens gazewake/web/selftest/clap.html:

  cases     the cases of clap_sync_cases.js (the sound arithmetic, the tab against a fake server) and, with the REAL server behind the page, the cases named "real:": the
            sound frames of the route against the whole file (exit criterion 5: the measured difference is printed) and the tab finding the claps of the clip. Light, dark
            and Windows high-contrast colours; every text the tab showed goes through tests/contract.py (banned words, hedged sentences). A case that says SKIPPED did not
            run, and a skipped case is a failed check here;
  stories   the whole program: the real GazeWake server (made-up exports of the clips, a throw-away notes folder, started in self-test mode), the real viewer page with all its
            parts and the real analysis drawer, and one story after the other done with REAL mouse clicks and key presses (tools/cdp.py): nothing is asked of the sound
            routes until the button is pressed; the search with its progress; the sounds it found against the TRUE times of the claps; Jump; the calculator with hand-worked
            numbers; Cancel and leaving the tab (a request is held back by the test server so that the click lands while one is outstanding); a stretch with no clap in it;
            a recording with no sound track; a server without the feature; the loudness summary of the page against the program's own definition of it (clap_sync.reference_envelope),
            byte for byte; eight tabs in the narrowest drawer. What the server saw (its request log), the server's own
            files (the Alignment store, the notes) and the browser's own counters (window.__audioWatch of clap.js: live audio contexts, sound sources started, media elements
            told to play, keys written to storage) are what is judged, not what the tab says about itself. Every check has a control that can make it fail.

WHAT "THE TRUE TIME OF A CLAP" IS HERE. make_synthetic_video.py writes the NOMINAL time of every clap to the sidecar: seconds after the recorder was started, counted on the
page's audio clock, as the sound track counts them from its first sound frame. The tab puts times on the recording clock of the CONTAINER (the time stamps of the sound track
in the file, the clock that also times the picture), and a recorder's time stamps are not the sample count: in the clips made on this PC 1024 samples last between 1008 and
1024 ticks of 48000 per second and the whole track runs about 0.08 % shorter than its samples (so a clap 126 s into the samples is 97 ms earlier by the time stamps). The truth
used here is therefore worked out by THIS file from the clip's own time stamps, with a small reader of the time-to-sample table that shares no code with
gazewake/audio_track.py: sample number = nominal time * rate, frame = sample // 1024, truth = the time stamp of that frame plus the rest of the frame (no codec delay is
assumed, as the program does not assume one). TOLERANCE: see TOLERANCE_MS below. The audio-to-video offset of a recording (whether the picture shows the clap at the time
the container says) is not measured by anything here, and the tab says so.

Exit code 0 = everything passed. GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web instead (used to prove that these checks fail on a damaged copy; the first line
says so, and tools/run_tests.py and tests/test_browser.py remove the variable so that a copy left over on a PC is never judged by mistake).
"""
import argparse
import base64
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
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
import synthetic  # noqa: E402
from gazewake import clap_sync, library, mp4probe, server  # noqa: E402
from selftest_aoi import with_request_log  # noqa: E402  (also puts GAZEWAKE_SELFTEST_WEB into force, with its note)

PAGE = "static/selftest/clap.html"
BURST_RECIPE = ["--seconds", "20", "--size", "320x240", "--burst-at", "2.0,6.5,14.0,18.0", "--burst-seed", "11"]

# The words the person is promised, typed here by hand (not taken from the tab).
PROMISE_READS = "does not play the sound and does not store it"
PROMISE_NOT_MEASURED = "audio-to-video offset of this recording: not measured"
STATUS_CHECKING = "Checking the sound track"
STATUS_FINISHED = "Finished."
STATUS_STOPPED = "Stopped. Press the button to start again."
STATUS_STOPPED_HIDDEN = "Stopped because you left this tab. Press the button to start again."

# TOLERANCE_MS: how far a found sound may lie from the true time of its clap, and how it was measured.
# A found sound is the START of the 4.99 ms block in which the loudness rose, so it lies up to one block (4.99 ms) BEFORE the clap and, by the rule of the detector, not after it.
# The time of the block is worked out from the file's time stamps by a straight line over the whole piece (the plan's stretch), while the file's stamps are uneven (1008 to 1024
# ticks of 48000 per frame of 1024 samples on this PC); the program flags a piece when that line is more than 2 ms off a frame (DRIFT_LIMIT_MS), so it can be 2 ms late at most.
# Measured (this PC, found minus true time, 27 claps in 7 clips recorded on the day this was written): the claps at 2.0, 6.5, 14.0 and 18.0 s of seven clips of 20 s (two seeds of
# one recipe, then five more clips with other seeds, recorded one after the other) were found -4.7, -5.1 or -5.0, -1.9 to -2.2 and -1.0 to -1.4 ms from their true times, and the
# claps at 2, 61 and 126 s of one clip of 130 s -4.7, -3.7 and -4.1 ms: every one in the block before the clap (a spread of 4.1 ms, from -5.1 to -1.0), none later. The tolerance
# is the 10 ms of the exit criterion on the early side (two blocks: 4.9 ms over the worst measured, 5 ms over the bound of one block) and 2 ms on the late side (the bound of the
# straight line; 3 ms over the latest measured). What the check can tell: a stretch that is not applied moves the claps of a 20 s clip by -1.3 -4.6 -10.1 -13.0 ms and those of the
# 130 s clip by -1.3 -44.8 -92.9 ms, i.e. LATE by up to +13 and +93 ms when the tab uses the sample count instead of the time stamps: the late bound catches it from the clap at
# 14 s on (a mutant that drops the stretch fails the checks of both clips). A clip recorded on another PC may be stamped differently: the number printed with every run is the
# measure, and a run that fails only here, by a few ms, needs this paragraph read before the number is changed.
TOLERANCE_MS = 10.0
LATE_MS = 2.0


class Report:
    def __init__(self, only: str = ""):
        self.rows: list[tuple[str, bool, str]] = []
        self.only = only.lower()

    def wants(self, name: str) -> bool:
        return not self.only or self.only in name.lower()

    def add(self, name: str, ok: bool, detail: str = "", width: int = 260) -> bool:
        self.rows.append((name, bool(ok), detail))
        detail = detail.replace("\n", " ")
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  - {detail[:width] if ok else detail[:1200]}" if detail else ""), flush=True)
        return bool(ok)

    def note(self, text: str) -> None:
        print(f"        {text}", flush=True)

    @property
    def failed(self) -> list[tuple[str, bool, str]]:
        return [r for r in self.rows if not r[1]]


# ---------------------------------------------------------------------------------------------------------------------------------
# the clips, and the truth about the claps in them (worked out here, from the file's own time stamps)
# ---------------------------------------------------------------------------------------------------------------------------------
def clip_facts(path: Path) -> dict:
    with open(path, "rb") as f:
        def read(off, n):
            f.seek(off)
            return f.read(n)
        info = mp4probe.probe(read, path.stat().st_size)
    video = next(t for t in info["tracks"] if t["handler"] == "vide")
    return {"width": int(video["width"]), "height": int(video["height"]), "has_sound": any(t["handler"] == "soun" for t in info["tracks"]), "duration_s": info["duration_s"]}


def make_burst_clip(folder: Path) -> Path:
    out = folder / "burst.mp4"
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "make_synthetic_video.py"), "--out", str(out), *BURST_RECIPE],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    if r.returncode != 0 or not out.exists() or not out.with_suffix(".frames.json").exists():
        raise SystemExit("The clip with claps could not be made:\n" + "\n".join((r.stdout + r.stderr).splitlines()[-12:]))
    return out


def _boxes(buf: bytes, start: int, end: int):
    p = start
    while p + 8 <= end:
        size, kind = struct.unpack(">I4s", buf[p:p + 8])
        header = 8
        if size == 1:
            size, header = struct.unpack(">Q", buf[p + 8:p + 16])[0], 16
        elif size == 0:
            size = end - p
        if size < header:
            return
        yield kind.decode("latin1"), p + header, min(p + size, end)
        p += size


def sound_timestamps(path: Path) -> tuple[int, list[float]]:
    """-> (time scale, the decoding time stamp, in ticks, of every frame of the sound track), read from moov/trak/mdia/minf/stbl/stts and mdhd with nothing but struct.
    Refuses a file with an edit list (then the truth below would not be the time stamps)."""
    buf = path.read_bytes()
    for kind, a, b in _boxes(buf, 0, len(buf)):
        if kind != "moov":
            continue
        for k2, a2, b2 in _boxes(buf, a, b):
            if k2 != "trak":
                continue
            found = {}
            stack = [(a2, b2)]
            while stack:
                lo, hi = stack.pop()
                for k3, a3, b3 in _boxes(buf, lo, hi):
                    if k3 in ("mdia", "minf", "stbl", "edts"):
                        found.setdefault(k3, True)
                        stack.append((a3, b3))
                    elif k3 in ("hdlr", "mdhd", "stts"):
                        found[k3] = (a3, b3)
            if "hdlr" not in found or buf[found["hdlr"][0] + 8:found["hdlr"][0] + 12] != b"soun":
                continue
            if "edts" in found:
                raise SystemExit("The clip has an edit list on its sound track: the truth of the claps would have to follow it; use a clip made without --audio-edit.")
            a_m = found["mdhd"][0]
            version = buf[a_m]
            scale = struct.unpack(">I", buf[a_m + (20 if version == 1 else 12):a_m + (24 if version == 1 else 16)])[0]
            a_s = found["stts"][0]
            count = struct.unpack(">I", buf[a_s + 4:a_s + 8])[0]
            stamps, now = [], 0
            for i in range(count):
                n, delta = struct.unpack(">II", buf[a_s + 8 + 8 * i:a_s + 16 + 8 * i])
                for _ in range(n):
                    stamps.append(float(now))
                    now += delta
            stamps.append(float(now))                                    # (the end of the last frame)
            return scale, stamps
    raise SystemExit("The clip has no sound track.")


class Truth:
    """The claps of one clip: the nominal times of the sidecar, and where the time stamps of the file put them (no code of the program is used)."""

    def __init__(self, clip: Path):
        side = json.loads(clip.with_suffix(".frames.json").read_text(encoding="utf-8"))
        if "clap" not in side:
            raise SystemExit("The clip's sidecar has no 'clap' entry: make it with make_synthetic_video.py --burst-at ...")
        audio = side.get("audio") or {}
        if audio.get("edit") or audio.get("edit_shift_ms"):
            raise SystemExit("The clip was made with an audio edit; the checks here need a clip without one.")
        clap = side["clap"]
        raw = clap["nominal_times_ms"] if "nominal_times_ms" in clap else clap["times_ms"]           # (the old name: a clip made before the field was renamed)
        self.nominal = [float(x) for x in raw]
        self.rate = int(side["clap"]["audio_rate"])
        self.scale, self.stamps = sound_timestamps(clip)
        self.minus_video_start_ms = audio.get("minus_video_start_ms")
        self.frames = len(self.stamps) - 1
        self.pts_ms = side["pts_ms"]

    def stamp_ms(self, nominal_ms: float) -> float:
        n = nominal_ms * self.rate / 1000.0                                  # the sample number the page's audio clock put the clap on
        i = min(int(n // 1024), self.frames - 1)
        frac = (n - i * 1024) / 1024.0
        return (self.stamps[i] + frac * (self.stamps[i + 1] - self.stamps[i])) / self.scale * 1000.0

    @property
    def true_ms(self) -> list[float]:
        return [self.stamp_ms(x) for x in self.nominal]

    def lengths(self) -> tuple[float, float]:
        """(the length of the sound track by its time stamps, by its sample count), in ms."""
        return self.stamps[-1] / self.scale * 1000.0, self.frames * 1024 * 1000.0 / self.rate


def compare(found: list[float], truth_ms: list[float]) -> tuple[list[float | None], list[float]]:
    """-> (for every true time the signed distance (found - truth) of the nearest found sound within 150 ms or None, the found sounds that belong to no clap)."""
    diffs: list[float | None] = []
    used: set[int] = set()
    for t in truth_ms:
        best = min(range(len(found)), key=lambda i: abs(found[i] - t), default=None)
        if best is not None and abs(found[best] - t) <= 150.0:
            diffs.append(found[best] - t)
            used.add(best)
        else:
            diffs.append(None)
    return diffs, [x for i, x in enumerate(found) if i not in used]


# ---------------------------------------------------------------------------------------------------------------------------------
# the real server, with a made-up export of each clip
# ---------------------------------------------------------------------------------------------------------------------------------
def with_audio_delay(srv):
    """A test-only handler: while srv.audio_delay_s is not 0, the sound frames (GET .../clap/audio.aac) are answered that many seconds late, so that a click on Cancel or on
    another tab can land while a request is outstanding. The request is in the log from the moment it arrives."""
    base = srv.RequestHandlerClass
    srv.audio_delay_s = 0.0

    class Slow(base):
        def do_GET(self):
            if srv.audio_delay_s and "/clap/audio.aac" in self.path:
                time.sleep(srv.audio_delay_s)
            return super().do_GET()

    srv.RequestHandlerClass = Slow
    return srv


class Rig:
    """The real GazeWake server with a made-up export for each clip, started in self-test mode, and a throw-away notes folder."""

    def __init__(self, work: Path, clips: dict[str, Path]):
        self.entries = {}
        self.facts = {}
        for seed, (key, clip) in enumerate(clips.items(), start=2):
            self.facts[key] = clip_facts(clip)
            os.environ["GAZEWAKE_TEST_CLIP"] = str(clip)
            synthetic.SCENE_SIZE = (self.facts[key]["width"], self.facts[key]["height"])        # the made-up gaze lives in the picture's own pixel space
            data, pts = synthetic.test_clip()
            zip_path = work / f"export_{key}.zip"
            info = synthetic.build_export_zip(str(zip_path), seconds=round(pts[-1] / 1000 + 1), video_bytes=data, seed=seed, deflate=False)
            db_path = None
            if key == "a":                                                   # the recording with claps also has a (made-up) wristband database: the Alignment tab then has a device with a box
                db_path = str(work / "urban_heat.sqlite")
                synthetic.build_urban_heat_db(db_path, export=info)
            self.entries[key] = library.make_entry(str(zip_path), label=f"Synthetic recording {key}", db_path=db_path)
        self.notes = work / "annotations"
        self.notes.mkdir()
        self.srv = server.GazeWakeServer(list(self.entries.values()), selftest=True, annotations_dir=str(self.notes))
        with_request_log(self.srv)
        with_audio_delay(self.srv)
        self.srv.start_in_thread()
        self.url = self.srv.url

    def rid(self, key: str) -> str:
        return self.entries[key].rid

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    # ---- the server's own answers, as a program would read them
    def get(self, path: str):
        with urllib.request.urlopen(self.url + path) as r:
            return json.loads(r.read())

    def status_of(self, path: str, method: str = "GET", body: bytes | None = None) -> tuple[int, bytes]:
        req = urllib.request.Request(self.url + path, data=body, method=method, headers={"Content-Type": "application/json"} if body is not None else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def put(self, path: str, obj: dict):
        status, body = self.status_of(path, "PUT", json.dumps(obj).encode())
        if status != 200:
            raise cdp.CdpError(f"PUT {path} answered {status}: {body[:200]!r}")
        return json.loads(body)

    def mark(self) -> int:
        return len(self.srv.requests)

    def since(self, mark: int) -> list[tuple[str, str]]:
        return list(self.srv.requests[mark:])

    def settle(self, quiet: float = 0.8, timeout: float = 15.0):
        """Waits until the server has seen no new request for `quiet` seconds."""
        end, last, since = time.time() + timeout, -1, time.time()
        while time.time() < end:
            n = len(self.srv.requests)
            if n != last:
                last, since = n, time.time()
            elif time.time() - since >= quiet:
                return
            time.sleep(0.1)

    def wait_request(self, mark: int, part: str, timeout: float = 20.0) -> str:
        end = time.time() + timeout
        while time.time() < end:
            for _m, p in self.since(mark):
                if part in p:
                    return p
            time.sleep(0.05)
        raise cdp.CdpError(f"the server never saw a request with '{part}' in it (it saw {[p for _m, p in self.since(mark)][-6:]})")

    def snapshot(self) -> dict:
        """Everything a write could change: the Alignment document, the notes (annotations) and the session's copy of the shifts, for every recording, and every file below the
        notes folder with a hash. Looking does not write."""
        out = {}
        for key in self.entries:
            rid = self.rid(key)
            out[f"alignment {key}"] = self.get(f"api/rec/{rid}/alignment")
            out[f"annotations {key}"] = self.get(f"api/rec/{rid}/annotations")
            out[f"session alignment {key}"] = self.get(f"api/rec/{rid}/session")["alignment"]
        out["files"] = {str(p.relative_to(self.notes)): hashlib.sha1(p.read_bytes()).hexdigest() for p in sorted(self.notes.rglob("*")) if p.is_file()}
        return out


def changed(before: dict, after: dict) -> list[str]:
    return [k for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]


# ---------------------------------------------------------------------------------------------------------------------------------
# the suite that runs in the page (cases)
# ---------------------------------------------------------------------------------------------------------------------------------
def run_cases_page(rig: Rig, edge: "cdp.Edge", size: tuple[int, int], dpr: float, scheme: str, only: str, real: dict | None, timeout: int) -> dict | None:
    """Opens clap.html?suite=cases in a fresh page and waits for the result the page posts to api/selftest."""
    query = "?suite=cases" + (f"&only={urllib.request.quote(only)}" if only else "") + (f"&real={urllib.request.quote(json.dumps(real))}" if real else "")
    page = edge.new_page()
    try:
        page.set_viewport(size[0], size[1], dpr)
        features = {"prefers-color-scheme": "dark" if scheme == "dark" else "light"}
        if scheme == "forced":
            features["forced-colors"] = "active"
        page.emulate(features)
        rig.srv.selftest_results.clear()
        page.navigate(rig.url + PAGE + query, wait=60)
        final, seen, end = None, 0, time.time() + timeout
        while final is None and time.time() < end:
            rig.srv.selftest_event.wait(1)
            rig.srv.selftest_event.clear()
            while seen < len(rig.srv.selftest_results):
                item = rig.srv.selftest_results[seen]
                seen += 1
                if item.get("final"):
                    final = item
        return final
    finally:
        page.close()


def lint_texts(texts: list[dict]) -> list[str]:
    """The banned words and the hedge rule of tests/contract.py in every text the tab showed."""
    problems = []
    for item in texts:
        for name, word in contract.banned_hits(item["text"]):
            problems.append(f"'{word}' ({name}) in {item['text'][:90]!r}")
        problems += [f"{p} (shown in: {item['where'][:50]})" for p in contract.check_hedged(item["text"], where=item["where"][:40])]
    return problems


def story_cases(report: Report, rig: Rig, edge, size, dpr: float, schemes: list[str], real: dict | None, timeout: int, only: str):
    for n, scheme in enumerate(schemes):
        label = f"cases, {scheme} colours"
        print(f"\n== {label}{' and the REAL server behind the page' if real and n == 0 else ''} ==", flush=True)
        final = run_cases_page(rig, edge, size, dpr, scheme, "", real if n == 0 else None, timeout)
        if final is None:
            report.add(f"{label}: the page reported a result", False, "no result before the time was up")
            continue
        tests = final.get("tests", [])
        for t in tests:
            name = f"{label}: {t['name']}"
            if t.get("skipped"):
                if n == 0:
                    report.add(name, False, f"NOT RUN ({t.get('detail')}): a skipped case proves nothing")
                continue                                           # (the cases that need the real server run once, in the first colours)
            report.add(name, t["ok"], t.get("detail") or "", width=520 if t["name"].startswith("real:") else 160)
        if final.get("fatal"):
            report.add(f"{label}: the run went to its end", False, str(final["fatal"]))
        if not tests:
            report.add(f"{label}: there were cases to run", False, "the page ran no case")
        texts = final.get("texts", [])
        problems = lint_texts(texts)
        report.add(f"{label}: the wording of {len(texts)} texts shown passes the banned-word and hedge lint of tests/contract.py", not problems and len(texts) > 40, "; ".join(problems[:4]) or f"{len(texts)} texts")
        if only:
            break


# ---------------------------------------------------------------------------------------------------------------------------------
# the real viewer, driven with real input
# ---------------------------------------------------------------------------------------------------------------------------------
TRACE_JS = """(() => {
  const root = document.querySelector('.cs-root'); const q = (s) => root.querySelector(s);
  const snap = () => ({ status: q('.cs-status').textContent, running: q('.cs-start').disabled, cancelVisible: !q('.cs-cancel').hidden, progressVisible: !q('.cs-progress').hidden,
                        progress: q('.cs-progress').value, resultsVisible: !q('.cs-results').hidden });
  window.__trace = [snap()];
  const obs = new MutationObserver(() => { const s = snap(); const l = window.__trace[window.__trace.length - 1];
    if (l.status !== s.status || l.running !== s.running || l.progress !== s.progress || l.cancelVisible !== s.cancelVisible) window.__trace.push(s); });
  obs.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
  window.__traceStop = () => obs.disconnect();
  return true; })()"""
TEXTS_JS = """(() => { const out = []; const root = document.querySelector('.cs-root');
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) { const t = n.nodeValue.replace(/\\s+/g, ' ').trim(); if (t) out.push(t); }
  for (const e of root.querySelectorAll('*')) for (const a of ['aria-label', 'title', 'placeholder']) { const v = e.getAttribute(a); if (v) out.push(v.replace(/\\s+/g, ' ').trim()); }
  return out; })()"""
STATE_JS = """(() => { const q = (s) => document.querySelector('#an-panel-clap ' + s); return {
  status: q('.cs-status').textContent, startDisabled: q('.cs-start').disabled, cancelHidden: q('.cs-cancel').hidden, progressHidden: q('.cs-progress').hidden,
  resultsHidden: q('.cs-results').hidden, items: [...document.querySelectorAll('#an-panel-clap .cs-item')].map((li) => Number(li.dataset.t)),
  summary: q('.cs-summary').textContent, notes: [...document.querySelectorAll('#an-panel-clap .cs-note')].map((n) => n.textContent) }; })()"""
WATCH_JS = "JSON.parse(JSON.stringify(window.__audioWatch))"


class Viewer:
    """One page of the real viewer (clap.html?suite=app) and what a person does with it."""

    def __init__(self, rig: Rig, edge: "cdp.Edge", rid: str, size: tuple[int, int], dpr: float, query: str = "", scheme: str = "light"):
        self.rig = rig
        self.rid = rid
        self.page = edge.new_page()
        self.page.set_viewport(size[0], size[1], dpr)
        features = {"prefers-color-scheme": "dark" if scheme == "dark" else "light"}
        if scheme == "forced":
            features["forced-colors"] = "active"
        self.page.emulate(features)
        self.page.navigate(rig.url + PAGE + f"?suite=app&rid={rid}" + query, wait=60)
        state = self.page.wait_for("window.__ready === true ? 'ready' : (window.__sceneError || false)", timeout=60)
        if state != "ready":
            raise cdp.CdpError(f"the viewer did not open: {state}")
        self.page.wait_for("window.__app.ctx.scene && window.__app.ctx.scene.video.readyState >= 2 && window.__app.ctx.scene.rect() !== null", timeout=30)

    def js(self, expr: str, await_promise: bool = False):
        return self.page.evaluate(expr, await_promise=await_promise)

    def close(self):
        try:
            self.page.close()
        except cdp.CdpError:
            pass

    def incidents(self) -> list:
        return self.js("window.__incidents || []")

    def open_drawer(self):
        self.page.key("m")
        self.page.wait_for("window.__app.ctx.analysis.isOpen === true", timeout=10)

    def open_clap(self):
        """The key M opens the analysis drawer, a real click on the Clap tab shows it; waits until the tab is on the page."""
        if not self.js("window.__app.ctx.analysis.isOpen"):
            self.open_drawer()
        self.page.click("#an-tab-clap")
        self.page.wait_for("!!document.querySelector('#an-panel-clap .cs-start') && !document.querySelector('#an-panel-clap').hidden", timeout=20)
        time.sleep(0.2)

    def state(self) -> dict:
        return self.js(STATE_JS)

    def watch(self) -> dict:
        return self.js(WATCH_JS)

    def press_start(self):
        self.page.click(".cs-start")

    def wait_idle(self, timeout: float = 90.0):
        self.page.wait_for("!document.querySelector('#an-panel-clap .cs-start').disabled", timeout=timeout)

    def trace(self) -> list[dict]:
        return self.js("window.__trace")

    def choose_where(self, value: str):
        """The 'Where to look' box, chosen with the keyboard as a person would (the box is focused, the arrow key moves to the next choice)."""
        order = ["first", "playhead", "selection", "whole"]
        self.js("document.querySelector('#an-panel-clap .cs-select').focus()")
        have = self.js("document.querySelector('#an-panel-clap .cs-select').value")
        step = order.index(value) - order.index(have)
        for _ in range(abs(step)):
            self.page.key("ArrowDown" if step > 0 else "ArrowUp")
        self.js("document.querySelector('#an-panel-clap .cs-select').blur()")
        got = self.js("document.querySelector('#an-panel-clap .cs-select').value")
        if got != value:
            raise cdp.CdpError(f"the box says '{got}', not '{value}'")

    def mark_stretch(self, t0: float, t1: float):
        """A marked stretch, made the way the program makes one (the 'select' event on the shared bus)."""
        self.js(f"window.__app.ctx.bus.dispatchEvent(new CustomEvent('select', {{detail: {{t0_ms: {t0}, t1_ms: {t1}, source: 'selftest'}}}}))")


def _float32(x: float) -> float:
    return struct.unpack("f", struct.pack("f", x))[0]


def _mulberry32(seed: int):
    """The generator of crossCheckFixture() in clap_sync_cases.js, written out here apart from it (32-bit arithmetic done by masking)."""
    a = seed & 0xFFFFFFFF

    def rand() -> float:
        nonlocal a
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = ((a ^ (a >> 15)) * (1 | a)) & 0xFFFFFFFF
        t = ((t + (((t ^ (t >> 7)) * (61 | t)) & 0xFFFFFFFF)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296
    return rand


def _fixture_signal(seed: int, n: int, noise_gain: float, bursts: list[dict]) -> list[float]:
    """The made-up sound of crossCheckFixture(), rebuilt here as the page builds it: float32 noise plus decaying noise bursts."""
    rand = _mulberry32(seed)
    x = [_float32(noise_gain * (2 * rand() - 1)) for _ in range(n)]
    for b in bursts:
        for i in range(b["length"]):
            x[b["at"] + i] = _float32(x[b["at"] + i] + b["gain"] * (2 * rand() - 1) * math.exp(-i / 60))
    return x


def story_envelope(report: Report, rig: Rig, edge, size, dpr: float):
    """The loudness summary that the PAGE makes (clap_sync_dsp.js, in Edge) against the one the PROGRAM defines (clap_sync.reference_envelope, pure Python, one sample at a
    time) for the same made-up 3 s of sound: byte for byte. The detector's thresholds are tuned on the program's definition, so a page whose filters or rounding drift away from
    it would still run and send valid requests while it quietly found other sounds; nothing else in the joined checks compares the two directly."""
    page = edge.new_page()
    try:
        page.set_viewport(size[0], size[1], dpr)
        page.navigate(rig.url + PAGE + "?suite=cases&only=zzz-no-case-has-this-name", wait=60)
        fx = page.evaluate("(async () => { const m = await import('./clap_sync_cases.js'); return m.crossCheckFixture(); })()", await_promise=True)
    finally:
        page.close()
    page_hi, page_lo = list(base64.b64decode(fx["hi"])), list(base64.b64decode(fx["lo"]))
    x = _fixture_signal(fx["seed"], fx["samples"], fx["noiseGain"], fx["bursts"])
    ref_hi, ref_lo = clap_sync.reference_envelope(x)
    report.add("envelope: the page made as many blocks as the program's definition does", len(page_hi) == len(ref_hi) == len(page_lo) == len(ref_lo) == fx["blocks"] and fx["blocks"] > 500,
               f"{fx['blocks']} blocks of 110 samples in {fx['samples']} samples")
    for name, mine, ref in (("high band", page_hi, ref_hi), ("low band", page_lo, ref_lo)):
        different = [(i, p, q) for i, (p, q) in enumerate(zip(mine, ref)) if p != q]
        report.add(f"envelope: the {name} of the page equals the program's definition, byte for byte", not different,
                   f"{len(different)} of {len(ref)} bytes differ, first {different[:4]}" if different else f"all {len(ref)} bytes equal (the loudest block holds {max(ref)})")
    other_hi, _ = clap_sync.reference_envelope(_fixture_signal(fx["seed"] + 1, fx["samples"], fx["noiseGain"], fx["bursts"]))
    report.add("envelope: control: the comparison can fail (the envelope of other noise differs from the page's in many bytes)", sum(p != q for p, q in zip(page_hi, other_hi)) > 100,
               f"{sum(p != q for p, q in zip(page_hi, other_hi))} bytes differ")


def story(report: Report, name: str, fn, *args) -> None:
    """Runs one story; a story that raises (the browser did not answer as expected) is one failed check, and the rest go on."""
    if not report.wants(name):
        return
    t0 = time.time()
    try:
        args[0].settle(quiet=0.6)                                       # (requests of the page the story before closed may still arrive: they are not this story's)
        fn(report, *args)
    except (cdp.CdpError, OSError, KeyError, IndexError, TypeError, ValueError, urllib.error.URLError) as e:
        report.add(f"{name}: the browser did not answer as expected", False, f"{type(e).__name__}: {e}")
    print(f"        ({name}: {time.time() - t0:.0f} s)", flush=True)


def clap_paths(entries: list[tuple[str, str]], rid: str) -> list[tuple[str, str]]:
    """The requests that the Clap routes of recording `rid` answered, as (method, what): setup, audio_plan, audio.aac, sound."""
    out = []
    for m, p in entries:
        mt = re.match(rf"/api/rec/{rid}/clap/(setup|audio_plan|audio\.aac|sound)", p)
        if mt:
            out.append((m, mt.group(1)))
    return out


def story_search(report: Report, rig: Rig, edge, size, dpr: float, truth: Truth, tag: str = "search"):
    rid = rig.rid("a")
    before = rig.snapshot()
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        story_mark = rig.mark()                                          # (the requests of the viewer itself and of the earlier pages are not this story's)
        v.open_clap()
        tabs = v.js("window.__app.ctx.analysis.tabs")
        rig.settle()
        asked = clap_paths(rig.since(story_mark), rid)
        report.add(f"{tag}: the drawer has the Clap tab after Metrics, Gaze, Alignment, Areas and Statistics (and the Survey tab after it)", tabs == ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"], f"tabs {tabs}")
        report.add(f"{tag}: with the tab open and shown, the server saw no request to the sound routes (setup, audio_plan, audio.aac, sound)", asked == [], f"the server saw {asked}")
        reads, limit = v.js("document.querySelector('.cs-reads').textContent"), v.js("document.querySelector('.cs-limit').textContent")
        report.add(f"{tag}: before the button the tab says in plain words that it reads the sound track, does not play it and does not store it, and that the audio-to-video offset is not measured",
                   PROMISE_READS in reads.replace("\n", " ") and PROMISE_NOT_MEASURED in limit.lower(), f"{reads[:120]!r} / {limit[:90]!r}")
        v.js(TRACE_JS)
        w0 = v.watch()
        mark = rig.mark()
        v.press_start()
        v.wait_idle()
        v.js("window.__traceStop()")
        trace, state, w1 = v.trace(), v.state(), v.watch()
        seen = [s["status"] for s in trace]
        busy = [s for s in trace if s["status"] != STATUS_FINISHED and s["status"] != ""]
        report.add(f"{tag}: pressing the button runs the search: 'Checking the sound track', then 'Reading part 1 of 1', then 'Finished.'",
                   any(s.startswith(STATUS_CHECKING) for s in seen) and any(s.startswith("Reading part 1 of 1 ") for s in seen) and seen[-1] == STATUS_FINISHED, f"statuses {seen}")
        report.add(f"{tag}: while it ran the button was off, Cancel and the progress bar were showing; at the end the button is on again and Cancel and the bar are gone",
                   bool(busy) and all(s["running"] and s["cancelVisible"] and s["progressVisible"] for s in busy)
                   and not state["startDisabled"] and state["cancelHidden"] and state["progressHidden"] and trace[-1]["progress"] == 1,
                   f"{len(trace)} states, last {trace[-1]}")
        reqs = clap_paths(rig.since(mark), rid)
        report.add(f"{tag}: the server saw, in this order, one setup, one plan, one piece of sound frames and one envelope (POST); nothing else of the sound routes",
                   reqs == [("GET", "setup"), ("GET", "audio_plan"), ("GET", "audio.aac"), ("POST", "sound")], f"the server saw {reqs}")
        other = [(m, p) for m, p in rig.since(mark) if m != "GET" and "/clap/sound" not in p]
        report.add(f"{tag}: and no write of any kind (no PUT, no other POST) reached the server during the search", not other, f"{other}")
        stray = [(m, p) for m, p in rig.since(mark) if not re.match(rf"/api/rec/{rid}/clap/(?:setup|audio_plan|audio\.aac|sound)", p) and not p.startswith("/video/")]
        report.add(f"{tag}: and nothing else was asked of the server during the search either: every request was one of the four of the search (the player's own picture requests aside) ({stray or 'nothing else'})", not stray, "")
        report.add(f"{tag}: the browser decoded the sound OFFLINE and played nothing: offline contexts +{w1['offlineContexts'] - w0['offlineContexts']}, decodes +{w1['decodes'] - w0['decodes']}; live audio contexts +{w1['liveContexts'] - w0['liveContexts']}, sources started +{w1['sourceStarts'] - w0['sourceStarts']}, media played +{w1['mediaPlays'] - w0['mediaPlays']}, keys stored {w1['storageKeys'][len(w0['storageKeys']):]}",
                   w1["offlineContexts"] > w0["offlineContexts"] and w1["decodes"] > w0["decodes"] and w1["liveContexts"] == w0["liveContexts"] and w1["sourceStarts"] == w0["sourceStarts"]
                   and w1["mediaPlays"] == w0["mediaPlays"] and w1["storageKeys"] == w0["storageKeys"], "")
        # ---- what it found, against the true times of the claps
        found = state["items"]
        diffs, extra = compare(found, truth.true_ms)
        measured = ", ".join("none" if d is None else f"{d:+.1f}" for d in diffs)
        raw = [(t - n) for t, n in zip(truth.true_ms, truth.nominal)]
        report.add(f"{tag}: the list holds one sound for each of the {len(truth.nominal)} claps and nothing else",
                   len(found) == len(truth.nominal) and not extra and all(d is not None for d in diffs), f"found {len(found)}: {[round(x, 1) for x in found]}; extra {extra}")
        report.add(f"{tag}: each sound lies within {TOLERANCE_MS:g} ms of the TRUE time of its clap (found minus true, ms: {measured}), and none later than {LATE_MS:g} ms after it",
                   all(d is not None and -TOLERANCE_MS <= d <= LATE_MS for d in diffs),
                   f"found minus true (container time stamps), ms: {measured}. True minus nominal (what the recorder's time stamps change), ms: {', '.join(f'{r:+.1f}' for r in raw)}; "
                   f"true times {[round(x, 1) for x in truth.true_ms]}", width=600)
        biggest = max(abs(r) for r in raw)
        report.note(f"the sound track is {truth.lengths()[0]:.1f} ms long by its time stamps and {truth.lengths()[1]:.1f} ms by its samples; a clap's true time differs from its nominal time by "
                    f"{', '.join(f'{r:+.1f}' for r in raw)} ms" + ("" if biggest > TOLERANCE_MS else f" (at most {biggest:.1f} ms: below the tolerance, so this clip alone cannot tell whether the stretch is applied; see --long-clip)"))
        # ---- the words, as the real server's sentences meet the page
        texts = v.js(TEXTS_JS)
        problems = lint_texts([{"text": t, "where": "the real tab with the real server's sentences"} for t in texts])
        report.add(f"{tag}: the {len(texts)} texts of the real tab with the real server's sentences pass the banned-word and hedge lint", not problems and len(texts) > 20, "; ".join(problems[:4]))
        # ---- Jump
        t_first = found[0]
        w2 = v.watch()
        muted0 = v.js("window.__app.ctx.scene.video.muted")
        v.page.click(".cs-item .cs-jump")
        v.page.wait_for(f"Math.abs(window.__app.ctx.clock.t - {max(0.0, t_first - 1500)}) < 0.01", timeout=10)
        playing, muted1 = v.js("window.__app.ctx.clock.playing"), v.js("window.__app.ctx.scene.video.muted")
        v.page.wait_for(f"window.__app.ctx.scene.frameMs() !== null && Math.abs(window.__app.ctx.scene.frameMs() - {max(0.0, t_first - 1500)}) < 80", timeout=15)
        shown = v.js("window.__app.ctx.scene.frameMs()")
        w3 = v.watch()
        report.add(f"{tag}: a real click on Jump puts the shared clock 1.5 s before the first sound, the picture follows (frame at {shown:.0f} ms for {t_first - 1500:.0f} ms), nothing plays and the sound switch stays as it was",
                   playing is False and muted0 == muted1 and w3["mediaPlays"] == w2["mediaPlays"] and w3["sourceStarts"] == w2["sourceStarts"] and w3["liveContexts"] == w2["liveContexts"],
                   f"playing {playing}, muted {muted0} -> {muted1}, media played +{w3['mediaPlays'] - w2['mediaPlays']}")
        story_by_ear(report, v, tag)
        # ---- the layout of the real tab with a result in the narrowest drawer
        lay = v.js("""(() => { const b = document.querySelector('#analysis .an-body'), p = document.querySelector('#an-panel-clap'), d = document.querySelector('#analysis').getBoundingClientRect();
            return {bodyScroll: b.scrollWidth, bodyClient: b.clientWidth, panelScroll: p.scrollWidth, panelClient: p.clientWidth, drawer: d.width, page: document.documentElement.scrollWidth, inner: window.innerWidth}; })()""")
        report.add(f"{tag}: in the real drawer ({lay['drawer']:.0f} px wide) the tab with its list does not scroll sideways, and neither does the page",
                   lay["bodyScroll"] <= lay["bodyClient"] + 1 and lay["panelScroll"] <= lay["panelClient"] + 1 and lay["page"] <= lay["inner"] + 1, f"{lay}")
        _calculator(report, rig, v, truth, found, tag)
        after = rig.snapshot()
        report.add(f"{tag}: after the search, Jump and the calculator the Alignment store, the notes and the session's shifts are exactly as before (changed: {changed(before, after) or 'nothing'})",
                   not changed(before, after), "")
        writes = [(m, p) for m, p in rig.since(story_mark) if m in ("PUT", "DELETE", "PATCH") or (m == "POST" and "/clap/sound" not in p)]
        report.add(f"{tag}: the server never saw a PUT, DELETE or any POST but the envelope during the whole story", not writes, f"{writes}")
        # control: a deliberate write is seen by both checks
        doc = rig.get(f"api/rec/{rid}/alignment")
        rig.put(f"api/rec/{rid}/alignment", {"revision": doc["revision"], "offsets_s": {}})
        report.add(f"{tag}: control: a write made on purpose is noticed by the snapshot ({changed(after, rig.snapshot())}) and by the request log ({[x for x in rig.since(story_mark) if x[0] == 'PUT']})",
                   bool(changed(after, rig.snapshot())) and any(m == "PUT" for m, _p in rig.since(story_mark)), "")
        incidents = v.incidents()
        report.add(f"{tag}: the page had no script error, content-security-policy violation or unhandled promise failure", not incidents, "; ".join(incidents[:4]))
    finally:
        v.close()


def device_clock_for(moment_ms: float, t0_ns: int, shift_s: float) -> str:
    """The clock time ("HH:MM:SS.mmm", UTC) that the other device must show at the moment of the clap for the calculator to give `shift_s`: worked out here with the plain
    arithmetic of the worked example (docs/USER_GUIDE.md, Clap section, step 5), shift = video clock - device clock, so device clock = video clock - shift. The video clock is the UTC time of day
    of recording start (t0_ns, from the session) plus the moment, whole milliseconds."""
    day = 24 * 3600 * 1000
    video = ((t0_ns + round(round(moment_ms * 1000) / 1000 * 1e6)) // 1_000_000) % day
    device = (video - round(shift_s * 1000)) % day
    h, rem = divmod(device, 3600 * 1000)
    m, rem = divmod(rem, 60 * 1000)
    sec, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{sec:02d}.{ms:03d}"


# (This driver found that tools/cdp.py once gave "." the code of the Delete key, so that Page.key(".") deleted instead of typing; cdp.virtual_key() now knows the
# punctuation keys, tests/test_cdp_keys.py pins them, and the time box here is typed with plain Page.key, which is the end-to-end proof.)
def type_text(page: "cdp.Page", text: str):
    for ch in text:
        page.key(ch)


def _type_into_time_box(v: Viewer, text: str):
    v.page.click(".cs-time")
    v.js("(() => { const i = document.querySelector('#an-panel-clap .cs-time'); i.select(); })()")
    v.page.key("Backspace")
    type_text(v.page, text)


def _device_and_alignment(report: Report, v: Viewer, tag: str):
    """With +19 showing: the device of the Alignment tab is chosen with the keyboard (the sentence then names it), and 'Open the Alignment tab' only shows that tab: its box for the
    device exists (so the check can fail) and nothing was typed into it for the person."""
    v.js("(() => { const s = document.querySelector('#an-panel-clap select[id$=-device]'); s.focus(); })()")
    v.page.key("ArrowDown")
    v.js("document.querySelector('#an-panel-clap select[id$=-device]').blur()")
    row = v.js("""(() => { const q = (s) => document.querySelector('#an-panel-clap ' + s); const d = q('select[id$=-device]');
        return {options: [...d.options].map((o) => o.textContent), chosen: d.selectedOptions[0].textContent, sentence: q('.cs-sentence').textContent, value: q('.cs-shift').value}; })()""")
    report.add(f"{tag}: calculator: the Alignment tab's device ({row['options']}) is chosen with the keyboard, and the sentence names it and still gives 19", len(row["options"]) >= 2 and row["chosen"] in row["sentence"] and row["value"] == "19", f"{row}")
    v.page.click(".cs-open-alignment")
    v.page.wait_for("window.__app.ctx.analysis.tab === 'alignment'", timeout=10)
    v.page.wait_for("document.querySelectorAll('#an-panel-alignment .al-input').length > 0", timeout=10)
    time.sleep(0.8)                                                      # (anything the calculator would type there, it types by now)
    typed = v.js("[...document.querySelectorAll('#an-panel-alignment .al-input')].map((i) => i.value)")
    selected = v.js("document.querySelector('#an-tab-alignment').getAttribute('aria-selected')")
    report.add(f"{tag}: calculator: 'Open the Alignment tab' opens it; its box for the device exists ({len(typed)} box(es)) and holds {typed}: nothing is typed there for the person, who enters the number",
               selected == "true" and len(typed) >= 1 and "19" not in typed and "19.0" not in typed, "")
    v.page.click("#an-tab-clap")
    v.page.wait_for("!document.querySelector('#an-panel-clap').hidden", timeout=10)


def _calculator(report: Report, rig: Rig, v: Viewer, truth: Truth, found: list[float], tag: str):
    """The calculator with hand-worked numbers, typed and clicked as a person does. The clock of the other device is read as UTC (the box offers it), so that the numbers do not
    depend on the time zone of the PC: recording start (a made-up constant, START_NS) + the moment = a UTC clock time; the device clock is that time minus the shift we want."""
    v.page.click(".cs-item .cs-use")
    moment = found[0]                                                                        # ('Use this time' takes the time of the sound itself)
    shown = v.js("document.querySelector('#an-panel-clap .cs-moment').value")
    v.js("(() => { const s = document.querySelector('#an-panel-clap .cs-zone'); s.focus(); })()")
    v.page.key("ArrowDown")                                                                  # 'The same time zone as the video clock' -> 'UTC'
    v.js("document.querySelector('#an-panel-clap .cs-zone').blur()")
    zone = v.js("document.querySelector('#an-panel-clap .cs-zone').value")
    t0_ns = int(v.js("window.__app.ctx.session.t0_ns"))
    report.add(f"{tag}: calculator: 'Use this time' on the first sound fills the moment ({shown}), and the clock of the other device can be read as UTC", zone == "utc" and "into the video" in shown, f"zone {zone}")
    for minus, expect_value, expect_sentence in ((19.0, "19", "+19 s"), (-0.5, "-0.5", "-0.5 s"), (0.0, "0", "no shift")):
        device = device_clock_for(moment, t0_ns, minus)
        _type_into_time_box(v, device)
        got = v.js("""(() => { const q = (s) => document.querySelector('#an-panel-clap ' + s); return {value: q('.cs-shift').value, sentence: q('.cs-sentence').textContent, copyOff: q('.cs-copy').disabled, state: q('.cs-sentence').dataset.state}; })()""")
        report.add(f"{tag}: calculator: the other device shows {device} (UTC), the video moment is {shown.split(' (')[0]}: the shift to type is {expect_value} s ({'the checklist example D.7' if minus == 19.0 else 'the opposite sign' if minus < 0 else 'no difference'})",
                   got["value"] == expect_value and expect_sentence in got["sentence"] and not got["copyOff"] and got["state"] == "ok", f"{got}")
        if minus == 19.0:
            _device_and_alignment(report, v, tag)
    # a clock nearly a day away is the short way round; a gap over an hour is refused with words
    device = device_clock_for(moment, t0_ns, 3601.0)
    _type_into_time_box(v, device)
    got = v.js("({value: document.querySelector('#an-panel-clap .cs-shift').value, sentence: document.querySelector('#an-panel-clap .cs-sentence').textContent})")
    report.add(f"{tag}: calculator: 3601 s apart (one second over the limit) gives no number and a plain refusal", got["value"] == "" and "one hour" in got["sentence"], f"{got}")


def story_by_ear(report: Report, v: Viewer, tag: str):
    """The way the tab tells the person to check a sound: Jump, then S to switch the sound on, then Space to play. These keys belong to the PROGRAM (the player), so here the
    counters of the page DO move: the control that the watch (window.__audioWatch) sees playing and storing when something really does it."""
    w0 = v.watch()
    v.page.key("s")
    v.page.wait_for("window.__app.ctx.sound.on === true", timeout=5)
    muted = v.js("window.__app.ctx.scene.video.muted")
    t0 = v.js("window.__app.ctx.clock.t")
    v.page.key(" ")
    v.page.wait_for(f"window.__app.ctx.clock.playing === true && window.__app.ctx.clock.t > {t0} + 300", timeout=10)
    w1 = v.watch()
    v.page.key(" ")
    v.page.wait_for("window.__app.ctx.clock.playing === false", timeout=5)
    v.page.key("s")
    v.page.wait_for("window.__app.ctx.sound.on === false", timeout=5)
    report.add(f"{tag}: by ear: after Jump, the key S switches the sound on (the picture's own sound, muted {muted}) and Space plays; the counters of the page move (media played +{w1['mediaPlays'] - w0['mediaPlays']}, keys stored {w1['storageKeys'][len(w0['storageKeys']):]}), which proves they would have caught the tab",
               muted is False and w1["mediaPlays"] > w0["mediaPlays"] and len(w1["storageKeys"]) > len(w0["storageKeys"]) and w1["liveContexts"] == w0["liveContexts"], "")


def story_cancel(report: Report, rig: Rig, edge, size, dpr: float, truth: Truth):
    """Cancel while a request is outstanding: the test server holds the sound frames back for 2 s, a REAL click on Cancel lands inside that time."""
    rid, tag = rig.rid("a"), "cancel"
    before = rig.snapshot()
    rig.srv.audio_delay_s = 2.0
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_clap()
        rig.settle()
        w0, mark = v.watch(), rig.mark()
        v.press_start()
        rig.wait_request(mark, "/clap/audio.aac")
        running = v.state()
        v.page.click(".cs-cancel")
        st = v.state()
        report.add(f"{tag}: while the sound frames were on their way the button was off and Cancel showed; a real click on Cancel puts the tab back at once (button on, Cancel and bar gone) and says '{STATUS_STOPPED}'",
                   running["startDisabled"] and not running["cancelHidden"] and not st["startDisabled"] and st["cancelHidden"] and st["progressHidden"] and st["status"] == STATUS_STOPPED, f"before {running}; after {st}")
        time.sleep(2.8)                                                       # the held answer arrives now
        rig.settle()
        reqs, w1, st2 = clap_paths(rig.since(mark), rid), v.watch(), v.state()
        report.add(f"{tag}: after Cancel nothing more happens: the server saw only setup, plan and the held sound frames (no envelope, {reqs}); the late frames were not even decoded (decodes +{w1['decodes'] - w0['decodes']}, offline contexts +{w1['offlineContexts'] - w0['offlineContexts']})",
                   reqs == [("GET", "setup"), ("GET", "audio_plan"), ("GET", "audio.aac")] and w1["decodes"] == w0["decodes"] and w1["offlineContexts"] == w0["offlineContexts"], "")
        report.add(f"{tag}: and the tab still says it was stopped, shows no list and does not claim that no clap exists", st2["status"] == STATUS_STOPPED and st2["resultsHidden"] and not st2["items"], f"{st2}")
        # a second search started while the first one's answer is still on its way: the late answer of the first adds nothing
        mark2 = rig.mark()
        v.press_start()
        rig.wait_request(mark2, "/clap/audio.aac")
        v.page.click(".cs-cancel")
        v.press_start()
        v.wait_idle(timeout=40)
        time.sleep(2.5)                                                       # (the old answer has arrived by now)
        rig.settle()
        st3, reqs2 = v.state(), clap_paths(rig.since(mark2), rid)
        posts = [r for r in reqs2 if r[0] == "POST"]
        extra = compare(st3["items"], truth.true_ms)[1]
        report.add(f"{tag}: Cancel and Start again with the first answer still on its way: one search is carried through (exactly one envelope was sent, {len(posts)}), the list is that of one search ({len(st3['items'])} sounds, as many as claps) and the status is '{STATUS_FINISHED}'; control: this search, not cancelled, did send its envelope",
                   len(posts) == 1 and len(st3["items"]) == len(truth.nominal) and not extra and st3["status"] == STATUS_FINISHED, f"{reqs2}")
        after = rig.snapshot()
        report.add(f"{tag}: Cancel wrote nothing (changed: {changed(before, after) or 'nothing'})", not changed(before, after), "")
        incidents = v.incidents()
        report.add(f"{tag}: the page had no script error or unhandled promise failure", not incidents, "; ".join(incidents[:4]))
    finally:
        rig.srv.audio_delay_s = 0.0
        v.close()


def story_hide(report: Report, rig: Rig, edge, size, dpr: float):
    """Leaving the tab (a real click on another tab) or closing the drawer (the key M) cancels a search that is running."""
    rid, tag = rig.rid("a"), "leaving the tab"
    rig.srv.audio_delay_s = 2.0
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_clap()
        rig.settle()
        for how in ("another tab", "closing the drawer"):
            w0, mark = v.watch(), rig.mark()
            v.press_start()
            rig.wait_request(mark, "/clap/audio.aac")
            if how == "another tab":
                v.page.click("#an-tab-metrics")
                v.page.wait_for("window.__app.ctx.analysis.tab === 'metrics'", timeout=10)
            else:
                v.page.key("m")
                v.page.wait_for("window.__app.ctx.analysis.isOpen === false", timeout=10)
            st = v.state()
            time.sleep(2.8)
            rig.settle()
            reqs, w1 = clap_paths(rig.since(mark), rid), v.watch()
            report.add(f"{tag}: a search running when the person goes to {how} is stopped at once, with the reason ('{STATUS_STOPPED_HIDDEN}'), and sends no envelope later ({reqs}); the late frames are not decoded (decodes +{w1['decodes'] - w0['decodes']})",
                       st["status"] == STATUS_STOPPED_HIDDEN and not st["startDisabled"] and st["cancelHidden"] and reqs == [("GET", "setup"), ("GET", "audio_plan"), ("GET", "audio.aac")]
                       and w1["decodes"] == w0["decodes"], f"{st}")
            if how == "another tab":
                v.page.click("#an-tab-clap")
                v.page.wait_for("!document.querySelector('#an-panel-clap').hidden", timeout=10)
            else:
                v.open_clap()
        rig.srv.audio_delay_s = 0.0
        mark = rig.mark()
        v.press_start()
        v.wait_idle(timeout=40)
        reqs = clap_paths(rig.since(mark), rid)
        report.add(f"{tag}: control: the same search, left alone, goes through to its envelope ({[r for r in reqs if r[0] == 'POST']})", ("POST", "sound") in reqs and v.state()["status"] == STATUS_FINISHED, f"{reqs}")
    finally:
        rig.srv.audio_delay_s = 0.0
        v.close()


def story_quiet_stretch(report: Report, rig: Rig, edge, size, dpr: float, truth: Truth):
    """A recording WITH a sound track but a stretch with no clap in it: the tab says 'No clap-like sound found' (a result of its own, not an error). The clip has a quiet tone and
    claps only at the times in its sidecar (--tone always makes one clap, so a stretch between the claps stands for a clip without one)."""
    rid, tag = rig.rid("a"), "no clap in the stretch"
    quiet = (8000.0, 12000.0)
    if any(quiet[0] - 500 <= t <= quiet[1] + 500 for t in truth.true_ms):
        report.add(f"{tag}: the stretch chosen for this check holds no clap", False, f"the claps of this clip are at {[round(t) for t in truth.true_ms]} ms: use a clip with a gap between 7.5 and 12.5 s")
        return
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_clap()
        v.mark_stretch(*quiet)
        v.page.wait_for("!document.querySelector('#an-panel-clap .cs-select option[value=selection]').disabled", timeout=5)
        v.choose_where("selection")
        mark = rig.mark()
        v.press_start()
        v.wait_idle()
        st, reqs = v.state(), clap_paths(rig.since(mark), rid)
        plan = [p for _m, p in rig.since(mark) if "/clap/audio_plan" in p]
        report.add(f"{tag}: the marked stretch {quiet[0] / 1000:g} to {quiet[1] / 1000:g} s (no clap in it) gives 'No clap-like sound found in the marked stretch.' with the careful second sentence, no list, and the sound was really read (the envelope was sent)",
                   st["summary"].startswith("No clap-like sound found in the marked stretch.") and "does not rule out" in st["summary"] and not st["items"] and ("POST", "sound") in reqs and st["status"] == STATUS_FINISHED,
                   f"{st['summary']!r}; requests {reqs}; plan {plan}")
        v.mark_stretch(1000.0, 3000.0)
        mark = rig.mark()
        v.press_start()
        v.wait_idle()
        st = v.state()
        diffs = compare(st["items"], truth.true_ms[:1])[0]
        report.add(f"{tag}: control: the stretch 1 to 3 s, which holds the first clap, gives one sound within {TOLERANCE_MS:g} ms of it ({diffs[0] if diffs[0] is None else round(diffs[0], 1)} ms from the true time)",
                   len(st["items"]) == 1 and diffs[0] is not None and -TOLERANCE_MS <= diffs[0] <= LATE_MS, f"{st['items']}")
    finally:
        v.close()


def story_no_sound_track(report: Report, rig: Rig, edge, size, dpr: float):
    """A recording with no sound track: a 200 answer of setup that says why, 400 (never 404) from the others, and the tab says it in the server's words and asks for nothing more."""
    rid, tag = rig.rid("b"), "no sound track"
    status, body = rig.status_of(f"api/rec/{rid}/clap/setup")
    setup = json.loads(body)
    st_plan, body_plan = rig.status_of(f"api/rec/{rid}/clap/audio_plan?from_ms=0&to_ms=1000")
    st_aac, body_aac = rig.status_of(f"api/rec/{rid}/clap/audio.aac?first_au=0&n_au=2")
    reason = setup.get("reason") or ""
    report.add(f"{tag}: the server answers setup with 200 and the reason in plain words ({reason!r}), and 400 (never 404) with a code to plan and sound frames ({st_plan}, {st_aac})",
               status == 200 and setup.get("has_audio") is False and reason and st_plan == 400 and st_aac == 400 and json.loads(body_plan).get("code") == "no_audio" and json.loads(body_aac).get("code") == "no_audio", "")
    report.add(f"{tag}: the sentence holds no path, file name or identifier", not re.search(r"[0-9a-f]{16}|[A-Za-z]:\\|\.zip|\.mp4|[0-9a-f]{8}-[0-9a-f]{4}", reason + body_plan.decode() + body_aac.decode()), reason)
    problems = lint_texts([{"text": reason, "where": "the reason of setup"}])
    report.add(f"{tag}: the sentence passes the banned-word and hedge lint", not problems, "; ".join(problems))
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        mark = rig.mark()
        v.open_clap()
        v.press_start()
        v.wait_idle()
        st, reqs = v.state(), clap_paths(rig.since(mark), rid)
        report.add(f"{tag}: pressing the button shows the server's sentence, no list, and the search stops after the setup request ({reqs})",
                   st["status"] == reason and st["resultsHidden"] and not st["items"] and reqs == [("GET", "setup")] and not st["startDisabled"], f"{st}")
    finally:
        v.close()


def story_gate(report: Report, rig: Rig, edge, size, dpr: float):
    """A server without the feature 'clap_sync': no tab, no request. Controls: with the feature the tab is there, and the same module, pressed, does ask the sound routes."""
    rid, tag = rig.rid("a"), "a server without the feature"
    probe = """(async () => {
        const m = await import('../js/clap_sync.js'); const host = document.createElement('div'); host.id = 'probe-host'; document.body.appendChild(host);
        const handle = m.mount(host, window.__app.ctx); await new Promise((r) => setTimeout(r, 700));
        return {text: host.textContent, buttons: host.querySelectorAll('button').length, features: window.__app.ctx.session.features, closeProbe: !!handle}; })()"""
    v = Viewer(rig, edge, rid, size, dpr, query="&without=clap_sync")
    try:
        mark = rig.mark()
        v.open_drawer()
        tabs, button = v.js("window.__app.ctx.analysis.tabs"), v.js("!!document.querySelector('#an-tab-clap')")
        for other in ("alignment", "aoi", "metrics"):                      # the person looks at the other tabs
            v.page.click(f"#an-tab-{other}")
            time.sleep(0.3)
        rig.settle()
        shown = v.js(probe, await_promise=True)
        time.sleep(1.0)                                                    # (a wait for something NOT to happen)
        asked = clap_paths(rig.since(mark), rid)
        report.add(f"{tag}: the session's list of features lacks 'clap_sync', so the drawer has no Clap tab ({', '.join(tabs)}), and the server saw no request of the sound routes",
                   "clap" not in tabs and button is False and "clap_sync" not in shown["features"] and not asked, f"tabs {tabs}; requests {asked}")
        report.add(f"{tag}: the tab, mounted all the same, shows one plain sentence and no control", "no clap search" in shown["text"] and shown["buttons"] == 0, f"text {shown['text'][:110]!r}; buttons {shown['buttons']}")
    finally:
        v.close()
    mark = rig.mark()
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_drawer()
        has = v.js("window.__app.ctx.analysis.tabs.includes('clap') && !!document.querySelector('#an-tab-clap')")
        shown = v.js(probe, await_promise=True)
        v.page.click("#probe-host .cs-start")
        rig.wait_request(mark, "/clap/setup")
        report.add(f"{tag}: control: with the feature the drawer has the Clap tab, and the same module with its button pressed does ask the sound routes (the request log would have shown it)", has and shown["buttons"] > 0, "")
    finally:
        v.close()


def story_eight_tabs(report: Report, rig: Rig, edge, size, dpr: float):
    """The narrowest drawer GazeWake is built for: eight tabs (the seven real ones, with the real label 'Clap', and one stand-in), a 1366 x 768 screen at 125 %. The criteria are
    those of selftest/layout.js (TARGETS), written before this story was first run. The shell self-test's own check of eight tabs uses probe tabs and never sees the label 'Clap'."""
    rid = rig.rid("a")
    for query, label, n, lines_max in (("&tabs=eight", "eight tabs", 8, 3), ("", "the seven real tabs", 7, 2)):
        v = Viewer(rig, edge, rid, size, dpr, query=query)
        try:
            v.open_clap()
            m = v.js("""(async () => { const L = await import('./layout.js'); const r = L.measureLayout({appOnly: true}); const q = (s) => document.querySelector(s);
                const bar = q('#analysis .an-tabs'), body = q('#analysis .an-body'), d = q('#analysis').getBoundingClientRect();
                return {tabs: r.drawerTabs, targets: L.TARGETS, ids: [...document.querySelectorAll('#analysis .an-tab')].map((t) => t.id.replace('an-tab-', '')), labels: [...document.querySelectorAll('#analysis .an-tab')].map((t) => t.textContent.trim()),
                        bar: {sw: bar.scrollWidth, cw: bar.clientWidth}, body: {sw: body.scrollWidth, cw: body.clientWidth}, drawer: d.width, w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio,
                        page: {sw: document.documentElement.scrollWidth, iw: window.innerWidth}, selected: (q('.an-tab[aria-selected=true]') || {}).id}; })()""", await_promise=True)
            t, tg = m["tabs"], m["targets"]
            report.add(f"{label}: at {m['w']} x {m['h']} px and display scaling {m['dpr']} the drawer is about 393 px wide ({m['drawer']:.1f} px) and holds {t['count']} tabs ({', '.join(m['labels'])})", 392 <= m["drawer"] <= 395 and t["count"] == n and "Clap" in m["labels"], "")
            report.add(f"{label}: the tabs wrap onto {t['lines']} line(s) (at most {lines_max}); none sticks out of the drawer ({t['outside']}), none has a label wider than its button ({t['cut']}), the bar does not scroll sideways",
                       t["lines"] <= lines_max and t["outside"] == 0 and t["cut"] == 0 and m["bar"]["sw"] <= m["bar"]["cw"] + 1, f"{t}; bar {m['bar']}")
            report.add(f"{label}: the Clap tab is the one shown, the body below the tabs is {t['body']:.0f} px high (at least {tg['drawerBodyMin']}) and does not scroll sideways, and neither does the page",
                       m["selected"] == "an-tab-clap" and t["body"] >= tg["drawerBodyMin"] and m["body"]["sw"] <= m["body"]["cw"] + 1 and m["page"]["sw"] <= m["page"]["iw"] + 1, f"body {m['body']} page {m['page']}")
        finally:
            v.close()


def story_long(report: Report, rig: Rig, edge, size, dpr: float, truth: Truth):
    """A clip of 130 s with claps at 2, 61 and 126 s: two pieces of the search (0 to 120 s and 117.5 s on), and a clap where the time stamps of a recorder have added up to ~100 ms."""
    rid, tag = rig.rid("c"), "long recording"
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_clap()
        v.js(TRACE_JS)
        mark = rig.mark()
        v.press_start()
        v.wait_idle(timeout=240)
        v.js("window.__traceStop()")
        trace, st, reqs = v.trace(), v.state(), clap_paths(rig.since(mark), rid)
        seen = [s["status"] for s in trace]
        progress = [round(s["progress"], 3) for s in trace]
        report.add(f"{tag}: the search reads part 1 of 2 and part 2 of 2, the bar goes 0, 0.5, 1, and it ends with '{STATUS_FINISHED}'",
                   any(x.startswith("Reading part 1 of 2") for x in seen) and any(x.startswith("Reading part 2 of 2") for x in seen) and seen[-1] == STATUS_FINISHED and progress[0] == 0 and 0.5 in progress and progress[-1] == 1, f"{seen}; bar {progress}")
        report.add(f"{tag}: the server saw a plan, the frames and an envelope for each of the two pieces, in order ({reqs})",
                   reqs == [("GET", "setup"), ("GET", "audio_plan"), ("GET", "audio.aac"), ("POST", "sound"), ("GET", "audio_plan"), ("GET", "audio.aac"), ("POST", "sound")], "")
        diffs, extra = compare(st["items"], truth.true_ms)
        measured = ", ".join("none" if d is None else f"{d:+.1f}" for d in diffs)
        raw = [t - n for t, n in zip(truth.true_ms, truth.nominal)]
        report.add(f"{tag}: one sound for each of the {len(truth.nominal)} claps, nothing else", len(st["items"]) == len(truth.nominal) and not extra and all(d is not None for d in diffs), f"{[round(x, 1) for x in st['items']]}; extra {extra}")
        report.add(f"{tag}: each sound lies within {TOLERANCE_MS:g} ms of the TRUE time of its clap (found minus true, ms: {measured}), none later than {LATE_MS:g} ms after it",
                   all(d is not None and -TOLERANCE_MS <= d <= LATE_MS for d in diffs), f"true minus nominal, ms: {', '.join(f'{r:+.1f}' for r in raw)}; the sound track is {truth.lengths()[0]:.0f} ms by its time stamps, {truth.lengths()[1]:.0f} ms by its samples", width=500)
        report.add(f"{tag}: control: the last clap's true time is {abs(raw[-1]):.1f} ms away from its nominal time, far more than the tolerance, so a tab that did not use the time stamps of the file would have failed the check above", abs(raw[-1]) > 3 * TOLERANCE_MS, "")
        incidents = v.incidents()
        report.add(f"{tag}: the page had no script error or unhandled promise failure", not incidents, "; ".join(incidents[:4]))
    finally:
        v.close()


def story_scene(report: Report, rig: Rig, edge, size, dpr: float):
    """The page's 'scene' suite (clap.html?suite=scene&scene=results), for a developer who wants to look at the tab with made-up sounds and no recording: it opens, lists the four
    sounds of its fake server and has made no request of the real server's sound routes."""
    mark = rig.mark()
    page = edge.new_page()
    try:
        page.set_viewport(size[0], size[1], dpr)
        page.navigate(rig.url + PAGE + "?suite=scene&scene=results", wait=60)
        state = page.wait_for("window.__ready === true ? 'ready' : (window.__sceneError || false)", timeout=60)
        listed, found = page.evaluate("document.querySelectorAll('.cs-item').length"), page.evaluate("window.__clap.t.handle.state().found.length")
        asked = [(m, p) for m, p in rig.since(mark) if "/clap/" in p]
        report.add(f"scene: the page's own scene opens ({state}), lists the four made-up sounds ({listed} listed, {found} in the tab's state) and asks the real server for none of the sound routes", state == "ready" and listed == 4 and found == 4 and not asked, f"{asked}")
    finally:
        page.close()


WHO = "(() => { const e = document.activeElement; return e.id ? '#' + e.id : e.tagName.toLowerCase() + '.' + String(e.className).split(' ')[0]; })()"


def story_keyboard(report: Report, rig: Rig, edge, size, dpr: float, truth: Truth):
    """Only the keyboard: M opens the drawer, the arrow keys of the tab bar choose Clap, Tab walks into the tab, Enter presses the button, Enter on Jump moves the clock and gives the
    focus up, S switches the sound on, Space then PLAYS the video (the step the tab's own instruction asks for: with the focus still on Jump, Space would press Jump again), Tab goes
    on to "Use this time" of the same sound, Escape leaves the time box and the next Escape closes the drawer."""
    rid, tag = rig.rid("a"), "keyboard only"
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_drawer()
        for _ in range(5):                                                   # Metrics, Gaze, Alignment, Areas, Statistics, then Clap
            v.page.key("ArrowRight")
        v.page.wait_for("window.__app.ctx.analysis.tab === 'clap' && !!document.querySelector('#an-panel-clap .cs-start')", timeout=15)
        stops = []
        for _ in range(2):
            v.page.key("Tab")
            stops.append(v.js(WHO))
        report.add(f"{tag}: the arrow keys of the tab bar choose the Clap tab, and Tab goes from it to 'Where to look' and then to the button ({stops})", stops == [f"#cs-{rid}-where", "button.cs-start"], "")
        mark = rig.mark()
        v.page.key("Enter")
        v.wait_idle()
        reqs, st = clap_paths(rig.since(mark), rid), v.state()
        report.add(f"{tag}: Enter on the focused button runs the whole search ({[r[1] for r in reqs]}) and lists one sound for each of the {len(truth.nominal)} claps", reqs[-1:] == [("POST", "sound")] and len(st["items"]) == len(truth.nominal), f"{st['items']}")
        focus_back = v.js(WHO)
        v.page.key("Tab")
        who = v.js(WHO)
        v.page.key("Enter")
        want = max(0.0, st["items"][0] - 1500)
        v.page.wait_for(f"Math.abs(window.__app.ctx.clock.t - {want}) < 0.01", timeout=10)
        after_jump = v.js(WHO)
        v.page.key("s")
        v.page.wait_for("window.__app.ctx.sound.on === true", timeout=5)
        # the step that the tab tells the person to take next: Space plays the video (it did not: with the focus still on Jump, Space pressed Jump again and the clock jumped back)
        t_before = v.js("window.__app.ctx.clock.t")
        v.page.key(" ")
        played = True
        try:
            v.page.wait_for(f"window.__app.ctx.clock.playing === true && window.__app.ctx.clock.t > {t_before} + 300", timeout=8)
        except cdp.CdpError:
            played = False
        v.page.key(" ")
        v.page.wait_for("window.__app.ctx.clock.playing === false", timeout=5)
        v.page.key("s")
        v.page.wait_for("window.__app.ctx.sound.on === false", timeout=5)
        # Tab carries on from where Jump was: the next button of the same sound
        v.page.key("Tab")
        next_who = v.js(WHO)
        report.add(f"{tag}: after the search the focus is on the start button again ({focus_back}), Tab reaches Jump of the first sound ({who}), Enter moves the clock to 1.5 s before it ({want:.0f} ms) and gives the focus up ({after_jump})",
                   focus_back == "button.cs-start" and who == "button.cs-jump" and after_jump == "body.", "")
        report.add(f"{tag}: then S switches the sound on and Space PLAYS the video, as the tab says (it plays: {played}), and Tab goes on to 'Use this time' of the same sound ({next_who})", played and next_who == "button.cs-use", "")
        v.js("document.querySelector('#an-panel-clap .cs-time').focus()")
        v.page.key("1")
        v.page.key("Escape")
        in_tab, open_now = v.js(WHO), v.js("window.__app.ctx.analysis.isOpen")
        v.page.key("Escape")
        v.page.wait_for("window.__app.ctx.analysis.isOpen === false", timeout=5)
        report.add(f"{tag}: Escape in the time box leaves the box for the tab ({in_tab}) and keeps the drawer open ({open_now}); the next Escape closes the drawer", in_tab == "#an-tab-clap" and open_now is True, "")
        incidents = v.incidents()
        report.add(f"{tag}: the page had no script error or unhandled promise failure", not incidents, "; ".join(incidents[:4]))
    finally:
        v.close()


def story_keyboard_run(report: Report, rig: Rig, edge, size, dpr: float):
    """Starting a search with the keyboard while a request is outstanding (the test server holds the sound frames back): the focus is handed to Cancel (it was dropped to the page
    when the start button was switched off, so that Escape was not heard), Enter on Cancel stops the search and the focus is back on the start button, and Escape from Cancel closes
    the drawer and stops the search."""
    rid, tag = rig.rid("a"), "keyboard run"
    rig.srv.audio_delay_s = 2.5
    v = Viewer(rig, edge, rid, size, dpr)
    try:
        v.open_drawer()
        for _ in range(5):                                                   # Metrics, Gaze, Alignment, Areas, Statistics, then Clap
            v.page.key("ArrowRight")
        v.page.wait_for("window.__app.ctx.analysis.tab === 'clap' && !!document.querySelector('#an-panel-clap .cs-start')", timeout=15)
        for _ in range(2):
            v.page.key("Tab")
        on_start = v.js(WHO)
        mark = rig.mark()
        v.page.key("Enter")
        rig.wait_request(mark, "/clap/audio.aac")
        running = v.state()
        on_cancel = v.js(WHO)
        v.page.key("Enter")
        v.page.wait_for("!document.querySelector('#an-panel-clap .cs-start').disabled", timeout=10)
        st, back = v.state(), v.js(WHO)
        report.add(f"{tag}: Enter on the start button ({on_start}) runs the search, the focus moves to Cancel ({on_cancel}) while it runs (button off: {running['startDisabled']}), Enter on Cancel stops it "
                   f"('{st['status']}') and the focus is back on the start button ({back})",
                   on_start == "button.cs-start" and on_cancel == "button.cs-cancel" and running["startDisabled"] and st["status"] == STATUS_STOPPED and back == "button.cs-start", "")
        time.sleep(2.8)                                                       # the held frames arrive and are dropped
        mark = rig.mark()
        v.page.key("Enter")
        rig.wait_request(mark, "/clap/audio.aac")
        v.page.key("Escape")
        v.page.wait_for("window.__app.ctx.analysis.isOpen === false", timeout=5)
        status = v.js("document.querySelector('#an-panel-clap .cs-status').textContent")
        report.add(f"{tag}: Escape while the focus is on Cancel is heard: the drawer closes and the search stops with its reason ('{status}')", status == STATUS_STOPPED_HIDDEN, "")
        time.sleep(2.8)
        rig.settle()
        reqs = clap_paths(rig.since(mark), rid)
        report.add(f"{tag}: and no envelope was sent afterwards ({reqs})", ("POST", "sound") not in reqs, "")
        incidents = v.incidents()
        report.add(f"{tag}: the page had no script error or unhandled promise failure", not incidents, "; ".join(incidents[:4]))
    finally:
        rig.srv.audio_delay_s = 0.0
        v.close()


def take_shots(rig: Rig, edge, folder: Path, size, dpr: float) -> list[str]:
    """Pictures of the real tab with a result and the calculator, in light, dark and forced colours (to look at; nothing is judged)."""
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for scheme in ("light", "dark", "forced"):
        v = Viewer(rig, edge, rig.rid("a"), size, dpr, scheme=scheme)
        try:
            v.open_clap()
            v.press_start()
            v.wait_idle()
            for part, expr in (("top", "0"), ("sounds", "document.querySelector('#an-panel-clap .cs-results').offsetTop - 10"), ("calculator", "document.querySelector('#an-panel-clap .cs-calc').offsetTop - 10")):
                v.js(f"document.querySelector('#analysis .an-body').scrollTop = {expr}")
                time.sleep(0.3)
                name = folder / f"clap-{scheme}-{part}.png"
                v.page.screenshot(str(name))
                made.append(str(name))
        finally:
            v.close()
    return made


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the ordinary synthetic clip WITHOUT a sound track (.mp4 with its .frames.json next to it)")
    ap.add_argument("--burst-clip", default=None, help="a clip with a sound track and seeded claps (make_synthetic_video.py --burst-at ...); made first when not given")
    ap.add_argument("--long-clip", default=None, help="optional: a clip of 130 s with claps at 2, 61 and 126 s")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--scheme", default="all", choices=["light", "dark", "forced", "both", "all"], help="colours of the cases: both = light and dark; all = light, dark and forced colours")
    ap.add_argument("--only", default="", help="run only the checks and stories whose name contains this text")
    ap.add_argument("--skip-cases", action="store_true", help="leave out the cases that run in the page (used to see which of the stories catch a damaged copy of the program)")
    ap.add_argument("--size", default="1093x614", help="INNER size of the page; 1093 x 614 is a 1366 x 768 screen at 125 %% (the drawer is 393 px wide)")
    ap.add_argument("--dpr", type=float, default=1.25, help="the display scaling of the main window")
    ap.add_argument("--timeout", type=int, default=420, help="seconds for the cases of each colour scheme")
    ap.add_argument("--shots", default=None, help="folder for screenshots of the real tab")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("This check needs the ordinary synthetic clip: --clip <folder>/clip90.mp4 (tools/make_synthetic_video.py makes it; its .frames.json must be next to it) or GAZEWAKE_TEST_CLIP.")
    size = tuple(int(x) for x in args.size.lower().split("x"))
    schemes = {"both": ["light", "dark"], "all": ["light", "dark", "forced"]}.get(args.scheme, [args.scheme])
    work = Path(tempfile.mkdtemp(prefix="gazewake_clap_all_"))
    report = Report(args.only)
    rig = None
    try:
        burst = Path(args.burst_clip) if args.burst_clip else None
        if burst is None:
            print("making the clip with claps (about 30 s) ...", flush=True)
            burst = make_burst_clip(work)
        clips = {"a": burst, "b": Path(args.clip)}
        if args.long_clip:
            clips["c"] = Path(args.long_clip)
        if not clip_facts(burst)["has_sound"] or clip_facts(Path(args.clip))["has_sound"]:
            sys.exit("--burst-clip must have a sound track and --clip must have none.")
        truth = Truth(burst)
        print(f"claps in {burst.name}: nominal {truth.nominal} ms, true (time stamps of the file) {[round(x, 2) for x in truth.true_ms]} ms; the recorder's first sound stamp minus its first "
              f"picture stamp: {truth.minus_video_start_ms} ms (this says nothing about audio-to-video sync, which nothing here measures)", flush=True)
        rig = Rig(work, clips)
        real = {"rid": rig.rid("a"), "durationMs": rig.get(f"api/rec/{rig.rid('a')}/session")["duration_ms"], "burstTimesMs": truth.nominal}
        with cdp.Edge(args.edge) as edge:
            if report.wants("cases") and not args.skip_cases:
                story_cases(report, rig, edge, size, args.dpr, schemes, real, args.timeout, args.only)
            print("\n== the whole program: real server, real page, real input ==", flush=True)
            story(report, "search", story_search, rig, edge, size, args.dpr, truth)
            story(report, "cancel", story_cancel, rig, edge, size, args.dpr, truth)
            story(report, "leaving the tab", story_hide, rig, edge, size, args.dpr)
            story(report, "no clap in the stretch", story_quiet_stretch, rig, edge, size, args.dpr, truth)
            story(report, "no sound track", story_no_sound_track, rig, edge, size, args.dpr)
            story(report, "a server without the feature", story_gate, rig, edge, size, args.dpr)
            story(report, "scene", story_scene, rig, edge, size, args.dpr)
            story(report, "envelope", story_envelope, rig, edge, size, args.dpr)
            story(report, "keyboard only", story_keyboard, rig, edge, size, args.dpr, truth)
            story(report, "keyboard run", story_keyboard_run, rig, edge, size, args.dpr)
            story(report, "eight tabs", story_eight_tabs, rig, edge, size, args.dpr)
            if args.long_clip:
                story(report, "long recording", story_long, rig, edge, size, args.dpr, Truth(Path(args.long_clip)))
            if args.shots:
                print("\n== screenshots ==", flush=True)
                for path in take_shots(rig, edge, Path(args.shots), size, args.dpr):
                    print("  wrote", path)
    finally:
        if rig:
            rig.close()
        shutil.rmtree(work, ignore_errors=True)
    bad = report.failed
    print(f"\n{len(report.rows) - len(bad)} of {len(report.rows)} checks passed" + ("" if not bad else f"; FAILED: {len(bad)}"))
    print("ALL PASSED" if not bad and report.rows else "SOMETHING FAILED")
    return 0 if not bad and report.rows else 1


if __name__ == "__main__":
    sys.exit(main())
