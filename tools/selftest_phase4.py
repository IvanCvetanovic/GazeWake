"""Developer check of the three SECOND HALVES of Phase 4 on the REAL program, joined (browser self-test; everything is made up; planned release 0.8.0).

    python -I -B -X utf8 tools/selftest_phase4.py --clip "<folder>/clip90.mp4" [--burst-clip "<folder>/burst20.mp4"] [--only <part of a name>] [--size 1093x614] [--dpr 1.25]
        [--no-edge] [--no-api]

THE THREE HALVES. They wait for a file that the pilot data do not hold: the clap search part 2 (a movement file of a second device is compared with the sounds of the Clap tab
and the Alignment tab shows a suggestion), the imported surfaces of the Areas tab (a folder `surfaces` next to the zip) and the physiology section of the Statistics tab (a
skin conductance file in the folder `signals`). They were built against files made up by their tests, ship DORMANT (nothing shows and nothing is asked until the input exists),
and have not seen a real file. Nothing here uses a real recording, a real wristband file or a real surface export.

THE WORLD (one real GazeWake server, self-test mode OFF, the real viewer page, three made-up walks in the study layout under one throw-away data folder):
  P01  the ordinary synthetic clip (no sound track), signals/eda4.csv (skin conductance, 4 values per second, unit uS, three responses at known onsets), signals/eda1.csv (the
       same kind of signal at 1 value per second) and surfaces/ (a gaze table and a fixation table of one made-up surface, with the header strings the program assumes, written
       out here on their own);
  P02  the same clip and NOTHING next to it: the dormant control;
  P03  a clip with a sound track and seeded claps (tools/make_synthetic_video.py --burst-at ...), signals/swing.csv: a made-up accelerometer of a second device whose clock is
       19.0 s behind (the numbers of the checklist, D.7) with a sharp movement at every clap.

WHAT IS JUDGED (the server's request log, its stderr, its files and the bytes of its answers, not what a tab says about itself):
  api       (no browser) the real routes against independent oracles: the match proposes the shift that was planted; the numbers of the imported surface equal a plain count made
            here from the generator's own arrays; the responses of the skin conductance file are at the planted onsets;
  dormant   the walk P02 with every tab opened by real clicks: no request for the new features (the routes, their script and their style sheet), no sentence about them, no console
            line, no script error, no file or folder made; the same patterns DO show in the requests of the stories below (otherwise the patterns could not fail); the signals of
            the wrong kind (an accelerometer for the physiology section, no sound for the match) ask for nothing either;
  story a   Clap tab (real Start, real button for the match) -> the suggestion appears in the Alignment tab -> nothing is saved before Use this (the store's save call is counted,
            and the PUTs the server saw) -> Dismiss changes nothing -> Use this sends ONE save with the absolute shift and the current revision, though a shift of +5 s was saved
            before (the proposal is not added to it);
  story b   Areas tab: the block "Imported areas" with numbers equal to the independent count; the same tab on P02 shows nothing;
  story c   Statistics tab: the physiology section lists the signals, the responses are at the planted onsets with the lower-bound sentence; the 1 Hz file gives the level and no
            responses; nothing is written.
GAZEWAKE_SELFTEST_WEB=<folder> serves that copy of gazewake/web instead (used to prove that these checks fail on a damaged copy; the first line says so). Edge runs headless with a
throw-away profile and is stopped by its own process id. Exit code 0 = everything passed. Standard library only.
"""
import argparse
import hashlib
import io
import json
import math
import os
import random
import re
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
import synthetic  # noqa: E402
from gazewake import alignment, library, server  # noqa: E402
from selftest_aoi import with_request_log  # noqa: E402  (also puts GAZEWAKE_SELFTEST_WEB into force, with its note)
from selftest_clap import LATE_MS, TOLERANCE_MS, Report, Truth, clip_facts, compare, make_burst_clip  # noqa: E402  (the truth of the claps: container time stamps, no code of the program)

NS = 1_000_000_000
SIZE = (1093, 614)                                   # a 1366 x 768 screen at 125 %: the drawer is 393 px wide
DPR = 1.25
SHIFT_S = 19.0                                       # the made-up clock of the second device is this far behind the video (the D.7 numbers): file time + 19.0 s = video time
SAVED_BEFORE_S = 5.0                                 # a shift that is saved before the match: the proposal must not be added to it
TOLERANCE_S = 0.15                                   # the least the method can tell apart (tolerance_s of the answer: max(0.15 s, 3 sample periods)); worked out here, not read
SWING_RATE = 25                                      # values per second of the made-up accelerometer
SWING_FROM_S, SWING_TO_S = -40.0, 60.0               # the file starts before the recording and ends after it (the device ran longer)
EDA_ONSETS = [(15.0, 0.30), (40.0, 0.15), (65.0, 0.50)]    # seconds after the recording start, microsiemens: the responses of eda4.csv (the generator's truth)
SURFACE_FROM_S, SURFACE_TO_S = 45.0, 80.0           # the surface is in view between these moments (rows with positions); outside them its rows say "not found"
# the header strings of the surface tables, typed here on their own (the program's constant is never used to judge itself)
GAZE_HEAD = "timestamp [ns],gaze position on surface x [normalized],gaze position on surface y [normalized],gaze detected on surface"
FIX_HEAD = "start timestamp [ns],fixation x [normalized],fixation y [normalized],fixation detected on surface"
# the drawer's tabs when the server has every feature, in order (written out)
TABS = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"]
# the requests that belong to the new features (what the server's log is searched for) and what each one is
NEW_REQUESTS = {
    "the physiology routes": r"/api/rec/[0-9a-f]{16}/physio/",
    "the file of the physiology section": r"/static/js/statistics_physio\.js",
    "the movement match": r"/api/rec/[0-9a-f]{16}/clap/match",
    "the imported surfaces": r"/api/rec/[0-9a-f]{16}/aoi/imported",
    "the style sheet of the suggestion and of the match": r"/static/css/motion_match\.css",
}
READY = "document.querySelector('#app') && document.querySelector('#app').dataset.state === 'ready'"
DRAWER = "document.querySelector('#app').dataset.analysis"
INCIDENTS = """window.__incidents = [];
document.addEventListener('securitypolicyviolation', (e) => window.__incidents.push('blocked: ' + e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('error', (e) => window.__incidents.push('error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => window.__incidents.push('rejection: ' + (e.reason && e.reason.message || e.reason)));"""
CLEAR_PREFS = "try { for (const k of Object.keys(localStorage)) if (k.indexOf('gazewake.') === 0) localStorage.removeItem(k); %s } catch (e) {}"


class Check(AssertionError):
    pass


def require(condition, message):
    if not condition:
        raise Check(message)


# =====================================================================================================================
# the made-up files (written here, from the generator's own numbers; nothing of the program is used to make them or to judge them)
# =====================================================================================================================
def bateman(t: float, amp: float, tau1: float = 1.0, tau2: float = 4.0) -> float:
    """A skin conductance response of peak height `amp` that starts at t = 0 (difference of two exponentials, scaled so that its highest point is `amp`)."""
    if t < 0:
        return 0.0
    top = math.log(tau2 / tau1) * tau1 * tau2 / (tau2 - tau1)
    scale = math.exp(-top / tau2) - math.exp(-top / tau1)
    return amp * (math.exp(-t / tau2) - math.exp(-t / tau1)) / scale


def eda4_csv(start_ns: int, seconds: int, seed: int = 7) -> str:
    rnd = random.Random(seed)
    rows = ["timestamp_ns,Skin conductance [uS]"]
    for k in range(seconds * 4):
        t = k / 4
        rows.append(f"{start_ns + round(t * 1e9)},{2.0 + 0.002 * t + sum(bateman(t - o, a) for o, a in EDA_ONSETS) + rnd.gauss(0.0, 0.01):.6f}")
    return "\n".join(rows) + "\n"


def eda1_csv(start_ns: int, seconds: int) -> str:
    rows = ["timestamp_ns,Skin conductance [uS]"]
    for k in range(seconds):
        rows.append(f"{start_ns + k * NS},{2.5 + 0.01 * (k % 9):.4f}")
    return "\n".join(rows) + "\n"


def swing_csv(start_ns: int, claps_video_s: list[float], seed: int = 3) -> str:
    """A made-up accelerometer (25 values per second) on the clock of a second device: gravity on z, an arm swing of 1.8 Hz, seeded noise, and a sharp movement (3 g, then -1.8 g,
    then 0.9 g on x) at every clap. The device's clock is SHIFT_S behind the video's: a clap the video hears at c seconds is in the file at c - SHIFT_S."""
    rnd = random.Random(seed)
    n = int((SWING_TO_S - SWING_FROM_S) * SWING_RATE)
    x = [0.5 * math.sin(2 * math.pi * 1.8 * i / SWING_RATE) + rnd.gauss(0.0, 0.03) for i in range(n)]
    y = [0.5 * math.sin(2 * math.pi * 1.8 * i / SWING_RATE + 1.0) + rnd.gauss(0.0, 0.03) for i in range(n)]
    z = [1.0 + 0.5 * math.sin(2 * math.pi * 1.8 * i / SWING_RATE + 2.0) + rnd.gauss(0.0, 0.03) for i in range(n)]
    for c in claps_video_s:
        k = round((c - SHIFT_S - SWING_FROM_S) * SWING_RATE)
        for j, f in enumerate((1.0, -0.6, 0.3)):
            x[k + j] += 3.0 * f
    rows = ["timestamp [ns],acc x [g],acc y [g],acc z [g]"]
    rows += [f"{start_ns + round((SWING_FROM_S + i / SWING_RATE) * 1e9)},{x[i]!r},{y[i]!r},{z[i]!r}" for i in range(n)]
    return "\r\n".join(rows) + "\r\n"


class SurfaceTruth:
    """The surface tables of P01 and the counts they must give, made from the export's own arrays (tests/synthetic.py returns them) with plain loops.

    The surface is the LEFT HALF of the picture. It is in view from SURFACE_FROM_S to SURFACE_TO_S (rows with positions; before and after, the rows are empty = 'not found').
    A row in view has the gaze point as a position on the surface: x = gaze x / (width / 2), y = gaze y / height. Its flag is true when the point is in the left half; every 50th
    point of the right half also has the flag true, with x above 1 (a row that is 'outside': in view, not a hit). The fixation table has one row per fixation, with the same rule for
    the fixation's centre. Times jitter by up to 0.9 ms (inside the 1 ms of the join). Planted on purpose: 3 rows far from every gaze sample (unmatched) and 2 second rows for one sample (duplicates).
    """
    UNMATCHED, DUPLICATES = 3, 2

    def __init__(self, info: dict, width: int, height: int, seed: int = 11):
        self.info, self.w, self.h = info, width, height
        self.start = info["start_ns"]
        self.rnd = random.Random(seed)
        n = len(info["gaze_ns"])
        self.rel_s = [(t - self.start) / 1e9 for t in info["gaze_ns"]]
        self.valid = [bool(info["gaze_worn"][i]) and not info["gaze_blink"][i] and info["gaze_x"][i] is not None and 0 <= info["gaze_x"][i] < width and 0 <= info["gaze_y"][i] < height
                      for i in range(n)]
        self.in_view = [SURFACE_FROM_S <= self.rel_s[i] < SURFACE_TO_S for i in range(n)]
        self.on = [self.in_view[i] and info["gaze_x"][i] is not None and info["gaze_x"][i] < width / 2 for i in range(n)]
        self.dup_at = [i for i in range(n) if self.in_view[i] and self.valid[i]][100:102]                     # two samples that get a second row
        self.rows_not_counted = len([i for i in range(n) if not self.valid[i]])

    def jitter(self) -> int:
        return self.rnd.randint(-900_000, 900_000)

    def gaze_table(self) -> str:
        info, w2 = self.info, self.w / 2
        lines = [GAZE_HEAD]
        for i, ns in enumerate(info["gaze_ns"]):
            if not self.in_view[i] or info["gaze_x"][i] is None:
                lines.append(f"{ns + self.jitter()},,,false")
                continue
            x, y = info["gaze_x"][i] / w2, info["gaze_y"][i] / self.h
            flag = "true" if (info["gaze_x"][i] < w2 or i % 50 == 0) else "false"
            lines.append(f"{ns + self.jitter()},{x!r},{y!r},{flag}")
            if i in self.dup_at:
                lines.append(f"{ns + 400_000},{x!r},{y!r},{flag}")
        for k in range(self.UNMATCHED):                                                                  # half a second before the first gaze sample: no sample within 1 ms
            lines.append(f"{self.start + 100_000_000 * (k + 1)},0.5,0.5,true")
        return "\r\n".join(lines) + "\r\n"

    def fixation_table(self) -> str:
        w2 = self.w / 2
        lines = [FIX_HEAD]
        for f in self.info["fixations"]:
            inside = f["x_px"] < w2
            lines.append(f"{f['start_ns'] + self.jitter()},{f['x_px'] / w2!r},{f['y_px'] / self.h!r},{'true' if inside else 'false'}")
        return "\r\n".join(lines) + "\r\n"

    # ---- the counts for the whole recording, by plain loops
    def expected(self) -> dict:
        info = self.info
        in_view = [i for i in range(len(self.rel_s)) if self.in_view[i]]
        first, last = self.rel_s[in_view[0]], self.rel_s[in_view[-1]]
        present = [i for i in in_view if self.valid[i]]
        hits = [i for i in present if self.on[i]]
        here, inside = 0, 0
        for f in info["fixations"]:
            mid = ((f["start_ns"] + f["end_ns"]) / 2 - self.start) / 1e9
            if first <= mid <= last and 0 <= f["x_px"] < self.w and 0 <= f["y_px"] < self.h:
                here += 1
                inside += f["x_px"] < self.w / 2
        return {"valid_samples_present": len(present), "hit_samples": len(hits), "fixations_while_present": here, "total_fixations": inside}


def eda_events_ok(events: list[dict]) -> str:
    """'' when every planted response has exactly one found response (onset within 1.5 s, amplitude within 25 %) and there is no other; else what is wrong."""
    used = set()
    for onset, amp in EDA_ONSETS:
        hit = next((i for i, e in enumerate(events) if i not in used and abs(e["onset_s"] - onset) <= 1.5 and abs(e["amplitude"] - amp) <= 0.25 * amp), None)
        if hit is None:
            return f"the response at {onset} s ({amp} uS) was not found in {[(round(e['onset_s'], 1), round(e['amplitude'], 3)) for e in events]}"
        used.add(hit)
    return "" if len(events) == len(EDA_ONSETS) else f"{len(events)} responses were found for {len(EDA_ONSETS)} planted"


# =====================================================================================================================
# the world
# =====================================================================================================================
class Tee(io.TextIOBase):
    """Passes everything on and keeps it: what the in-process server writes on the console is judged."""

    def __init__(self, inner):
        self.inner, self.parts = inner, []

    def write(self, text):
        self.parts.append(text)
        return self.inner.write(text)

    def flush(self):
        self.inner.flush()

    def mark(self) -> int:
        return len(self.parts)

    def since(self, mark: int) -> str:
        return "".join(self.parts[mark:])


class StoreSpy:
    """Counts the saves of the Alignment store (AlignmentStore.replace) with what they were asked to write: the PUT of the page reaches this."""

    def __init__(self):
        self.calls: list[dict] = []
        self.real = alignment.AlignmentStore.replace
        spy = self

        def replace(store, offsets, expected_revision):
            spy.calls.append({"offsets": dict(offsets), "revision": expected_revision})
            return spy.real(store, offsets, expected_revision)
        alignment.AlignmentStore.replace = replace

    def stop(self):
        alignment.AlignmentStore.replace = self.real


def tree(*roots: Path) -> dict[str, str]:
    out = {}
    for base in roots:
        for p in sorted(Path(base).rglob("*")):
            out[f"{base.name}/{p.relative_to(base).as_posix()}"] = "dir" if p.is_dir() else f"{hashlib.sha1(p.read_bytes()).hexdigest()}:{p.stat().st_size}"
    return out


class World:
    def __init__(self, work: Path, clip90: Path, burst: Path):
        self.work = work
        base = work / "SampleWalks"
        self.exports, self.scene, self.folders = {}, {}, {}
        for key, day, part, clip, seed in (("p1", "270720", "P01", clip90, 1), ("p2", "270721", "P02", clip90, 2), ("p3", "270722", "P03", burst, 3)):
            facts = clip_facts(clip)
            synthetic.SCENE_SIZE = (facts["width"], facts["height"])                    # the made-up gaze lives in the picture's own pixel space
            os.environ["GAZEWAKE_TEST_CLIP"] = str(clip)
            data, pts = synthetic.test_clip()
            folder = base / day / part / "eyetracker"
            folder.mkdir(parents=True)
            self.exports[key] = synthetic.build_export_zip(folder / "export.zip", seconds=round(pts[-1] / 1000 + 1), video_bytes=data, seed=seed, deflate=False)
            self.scene[key], self.folders[key] = (facts["width"], facts["height"]), folder
        self.truth_burst = Truth(burst)
        self.claps_s = [x / 1000.0 for x in self.truth_burst.true_ms]                # where the container's time stamps put the claps: the video clock, seconds
        p1, p3 = self.exports["p1"], self.exports["p3"]
        seconds1 = round(p1["duration_ns"] / NS)
        (self.folders["p1"] / "signals").mkdir()
        (self.folders["p1"] / "signals" / "eda4.csv").write_text(eda4_csv(p1["start_ns"], seconds1), encoding="utf-8", newline="")
        (self.folders["p1"] / "signals" / "eda1.csv").write_text(eda1_csv(p1["start_ns"], seconds1), encoding="utf-8", newline="")
        require(seconds1 >= 85, f"the ordinary clip is {seconds1} s long: the made-up surface and skin conductance need one of at least 85 s (the usual clip90.mp4 is about 90 s)")
        self.surface = SurfaceTruth(p1, *self.scene["p1"])
        unworn = [t for t, worn in zip(self.surface.rel_s, p1["gaze_worn"]) if not worn]
        require(all(not (SURFACE_FROM_S <= t < SURFACE_TO_S) for t in unworn), "the glasses-off moment of the made-up export lies inside the window of the surface; the counts here would need a longer rule")
        (self.folders["p1"] / "surfaces").mkdir()
        (self.folders["p1"] / "surfaces" / "gaze_positions_on_surface_Shop.csv").write_text(self.surface.gaze_table(), encoding="utf-8", newline="")
        (self.folders["p1"] / "surfaces" / "fixations_on_surface_Shop.csv").write_text(self.surface.fixation_table(), encoding="utf-8", newline="")
        (self.folders["p3"] / "signals").mkdir()
        (self.folders["p3"] / "signals" / "swing.csv").write_text(swing_csv(p3["start_ns"], self.claps_s), encoding="utf-8", newline="")
        entries = list(library.scan(str(base)))
        require([e.label for e in entries] == ["P01 - 20 Jul 2027", "P02 - 21 Jul 2027", "P03 - 22 Jul 2027"], f"the library found {[e.label for e in entries]}")
        require(len(entries[0].signals) == 2 and not entries[1].signals and len(entries[2].signals) == 1, "the signals folders were not found next to the zips")
        self.rids = {key: e.rid for key, e in zip(("p1", "p2", "p3"), entries)}
        self.notes = work / "annotations"
        self.notes.mkdir()
        self.srv = with_request_log(server.GazeWakeServer(entries, annotations_dir=str(self.notes)))        # (self-test mode OFF: the program as a person runs it)
        self.srv.start_in_thread()
        self.url = self.srv.url
        self.console = Tee(sys.stderr)
        sys.stderr = self.console
        self.spy = StoreSpy()

    def rid(self, key: str) -> str:
        return self.rids[key]

    def close(self):
        self.spy.stop()
        if sys.stderr is self.console:
            sys.stderr = self.console.inner
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, rel: str):
        with urllib.request.urlopen(self.url + rel, timeout=300) as r:
            return json.loads(r.read())

    def status_of(self, rel: str, method: str = "GET", body=None) -> tuple[int, dict | None]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.url + rel, data=data, method=method, headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, (json.loads(raw) if raw else None)

    def identifiers_in(self, text: str, key: str) -> list[str]:
        """The identifiers, paths and file names of walk `key` that appear in `text` (there must be none): the secret address, the recording id of the program, the ids written in the
        export, the names of the files and folders, and the throw-away folder."""
        info = self.exports[key]
        needles = [self.rids[key], self.srv.token, info["recording_id"], info["wearer_id"], info["serial"], *info.get("secrets", ()), "gaze_positions", "fixations_on_surface", ".csv",
                   "SampleWalks", "export.zip", "eyetracker", str(self.work), str(self.work).replace("\\", "/"), "\\\\"]
        return sorted({n for n in needles if n and n in text})

    def mark(self) -> int:
        return len(self.srv.requests)

    def since(self, mark: int, end: int | None = None) -> list[tuple[str, str]]:
        return list(self.srv.requests[mark:end])

    def settle(self, quiet: float = 0.8, timeout: float = 20.0):
        end, last, since = time.time() + timeout, -1, time.time()
        while time.time() < end:
            n = len(self.srv.requests)
            if n != last:
                last, since = n, time.time()
            elif time.time() - since >= quiet:
                return
            time.sleep(0.1)

    def new_requests(self, window: list[tuple[str, str]]) -> dict[str, list[str]]:
        """{what: [paths]} for the requests in `window` that belong to the new features."""
        return {name: [f"{m} {p}" for m, p in window if re.search(rx, p)] for name, rx in NEW_REQUESTS.items()}

    def snapshot(self) -> dict:
        """Everything a write could change: every recording's Alignment document, the session's copy of it, the notes and the areas, and every file below the notes folder with a hash."""
        out = {}
        for key in self.rids:
            rid = self.rids[key]
            out[f"alignment {key}"] = self.get(f"api/rec/{rid}/alignment")
            out[f"session alignment {key}"] = self.get(f"api/rec/{rid}/session")["alignment"]
            out[f"annotations {key}"] = self.get(f"api/rec/{rid}/annotations")
        out["files"] = tree(self.notes)
        return out


def changed(before: dict, after: dict) -> list[str]:
    return [k for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]


# =====================================================================================================================
# the page
# =====================================================================================================================
class Viewer:
    """The REAL viewer page of one recording (index.html), as a person has it: real clicks and key presses. The browser's saved choices of GazeWake are cleared on every load; `tab`
    opens the drawer on that tab. The page's errors, console lines and failed requests are kept."""

    def __init__(self, edge: "cdp.Edge", world: World, rid: str, tab: str | None = None):
        self.world = world
        self.page = edge.new_page()
        self.page.bring_to_front()
        self.page.set_viewport(SIZE[0], SIZE[1], DPR)
        self.page.emulate({"prefers-color-scheme": "light"})
        self.page.call("Network.enable")
        prefs = {"analysis": {"open": True, "tab": tab}} if tab else {}
        put = "".join(f"localStorage.setItem({json.dumps('gazewake.' + k)}, {json.dumps(json.dumps(v))});" for k, v in prefs.items())
        self.page.call("Page.addScriptToEvaluateOnNewDocument", {"source": CLEAR_PREFS % put + INCIDENTS})
        self.page.navigate(f"{world.url}?rid={rid}", wait=60)
        self.page.wait_for(READY, 60)

    def js(self, expr: str):
        return self.page.evaluate(expr)

    def close(self):
        try:
            self.page.close()
        except cdp.CdpError:
            pass

    def open_tab(self, tab: str):
        self.page.evaluate("document.body.focus()")
        if self.js(DRAWER) != "open":
            self.page.key("m", code="KeyM")
            self.page.wait_for(f"{DRAWER} === 'open'", 8)
        self.page.click(f"#an-tab-{tab}")
        self.page.wait_for(f"document.querySelector('#an-tab-{tab}').getAttribute('aria-selected') === 'true'", 8)

    def tabs(self) -> list[str]:
        return self.js("[...document.querySelectorAll('#analysis [role=tab]')].map((t) => t.id.replace('an-tab-', ''))")

    def incidents(self) -> list:
        return self.js("window.__incidents")

    def console_lines(self) -> list[str]:
        """Everything the page wrote to its console or log (a failed request is a log entry too): there must be none."""
        self.page.pump(0.3)
        out = []
        for e in self.page.events:
            if e["method"] == "Runtime.consoleAPICalled":
                out.append("console." + e["params"]["type"] + ": " + " ".join(str(a.get("value", a.get("description", ""))) for a in e["params"]["args"])[:200])
            elif e["method"] == "Log.entryAdded":
                out.append("log." + e["params"]["entry"].get("level", "") + ": " + str(e["params"]["entry"].get("text", ""))[:200])
            elif e["method"] == "Runtime.exceptionThrown":
                out.append("exception: " + str(e["params"]["exceptionDetails"].get("text", ""))[:200])
        return out

    def failed_responses(self) -> list[str]:
        self.page.pump(0.2)
        return [f"{e['params']['response']['status']} {re.sub(r'/t/[^/]+/', '/', e['params']['response']['url'])[:140]}" for e in self.page.events
                if e["method"] == "Network.responseReceived" and e["params"]["response"]["status"] >= 400]

    def requests_with_bodies(self, pattern: str) -> list[dict]:
        """The requests of the page whose address matches `pattern`: {url, method, post: the text sent, id}."""
        self.page.pump(0.3)
        out = []
        for e in self.page.events:
            if e["method"] == "Network.requestWillBeSent" and re.search(pattern, e["params"]["request"]["url"]):
                r = e["params"]["request"]
                out.append({"url": r["url"], "method": r["method"], "post": r.get("postData"), "id": e["params"]["requestId"]})
        return out

    def response_body(self, request_id: str) -> dict:
        end = time.time() + 10
        while time.time() < end:
            try:
                return json.loads(self.page.call("Network.getResponseBody", {"requestId": request_id})["body"])
            except cdp.CdpError:
                time.sleep(0.1)
        raise cdp.CdpError("the body of the answer could not be read from the browser")


SIDEWAYS = """(() => { const b = document.querySelector('#analysis .an-body'), p = document.querySelector(%s), d = document.querySelector('#analysis').getBoundingClientRect();
    return { body: [b.scrollWidth, b.clientWidth], panel: [p.scrollWidth, p.clientWidth], drawer: Math.round(d.width), page: [document.documentElement.scrollWidth, window.innerWidth] }; })()"""


def sideways_ok(v: "Viewer", panel: str) -> tuple[bool, str]:
    """True when the open panel and the page do not scroll sideways in the narrowest drawer (the drawer is 393 px wide in this window)."""
    lay = v.js(SIDEWAYS % json.dumps(panel))
    ok = lay["body"][0] <= lay["body"][1] + 1 and lay["panel"][0] <= lay["panel"][1] + 1 and lay["page"][0] <= lay["page"][1] + 1
    return ok, f"drawer {lay['drawer']} px, body {lay['body']}, panel {lay['panel']}, page {lay['page']}"


def alignment_doc(world: World, key: str) -> dict:
    return world.get(f"api/rec/{world.rid(key)}/alignment")


def lint(texts: list[str], where: str, exempt=()) -> list[str]:
    """The banned words and the hedge rule of tests/contract.py in every text. `exempt`: labels that are not sentences about data (the headings of a folded section)."""
    problems = []
    for text in texts:
        problems += [f"'{w}' ({n}) in {text[:80]!r}" for n, w in contract.banned_hits(text)]
        problems += contract.check_hedged(text, where=where, exempt=exempt)
    return problems


# =====================================================================================================================
# api: the real routes against independent oracles (no browser)
# =====================================================================================================================
def story_api(report: Report, world: World):
    # ---- the match
    rid = world.rid("p3")
    sounds = [{"t_ms": t, "over_db": 30.0} for t in world.truth_burst.true_ms]
    status, answer = world.status_of(f"api/rec/{rid}/clap/match", "POST", {"source": "imported: swing", "sounds": sounds})
    require(status == 200, f"the match answered {status}: {answer}")
    report.add("api: the match finds the planted shift of the made-up accelerometer (the device's clock is 19.0 s behind), within what the method can tell apart (0.15 s)",
               answer["status"] == "suggestion" and abs(answer["shift_s"] - SHIFT_S) <= TOLERANCE_S,
               f"shift {answer['shift_s']} s for {SHIFT_S}, confidence {answer['confidence']}, {len(answer['matched'])} pairs, resolution {answer['resolution_s']} s, spread {answer['spread_s']} s")
    report.add("api: the answer is absolute, names the file by its short name, holds no path and no id, and says it was built on made-up files",
               answer["source"] == "imported: swing" and not re.search(r"[0-9a-f]{16}|\\\\|SampleWalks|export\.zip", json.dumps(answer)) and any("made-up" in n for n in answer["notes"]),
               answer["notes"][-1][:100])
    report.add("api: nothing was saved by asking (the Alignment document is as it was, the store was not called)", alignment_doc(world, "p3")["offsets_s"] == {} and not world.spy.calls, str(world.spy.calls))
    # ---- the imported surface against the independent count
    rid1 = world.rid("p1")
    duration = world.get(f"api/rec/{rid1}/session")["duration_ms"]
    want = world.surface.expected()
    status, doc = world.status_of(f"api/rec/{rid1}/aoi/imported?t0=0&t1={duration}")
    require(status == 200 and len(doc["surfaces"]) == 1, f"the surfaces answered {status}: {str(doc)[:200]}")
    got = doc["surfaces"][0]
    report.add("api: the numbers of the imported surface equal the count made here from the generator's own arrays (valid samples while in view, hits, fixations while in view, fixations inside)",
               all(got[k] == v for k, v in want.items()) and want["hit_samples"] > 500 and want["total_fixations"] > 5, f"program {[got[k] for k in want]}, counted here {list(want.values())}")
    files = got["files"]
    report.add(f"api: the rows left out are counted as planted: {world.surface.UNMATCHED} unmatched and {world.surface.DUPLICATES} second rows in the gaze table; the rows on samples that are not counted are {world.surface.rows_not_counted}",
               files["gaze"]["unmatched_rows"] == world.surface.UNMATCHED and files["gaze"]["duplicate_rows"] == world.surface.DUPLICATES
               and files["gaze"]["rows_not_counted"] == world.surface.rows_not_counted, json.dumps(files["gaze"]))
    report.add("api: the surface is called by the rest of its file name ('Shop'), and nothing of the folder or the file names is in the answer",
               got["label"] == "Shop" and not world.identifiers_in(json.dumps(doc), "p1"), got["label"])
    # ---- the skin conductance against the planted onsets
    status, cand = world.status_of(f"api/rec/{rid1}/physio/candidates")
    ids = [e["track"] for e in cand["eda"]]
    report.add("api: the candidates list the two skin conductance files by their short names, both with a known unit", ids == ["sig_eda1_skin_conductance", "sig_eda4_skin_conductance"]
               and all(e["unit_known"] for e in cand["eda"]), str(ids))
    status, eda = world.status_of(f"api/rec/{rid1}/physio/eda?track=sig_eda4_skin_conductance")
    problem = eda_events_ok(eda["responses"]["events"])
    report.add("api: the responses of the 4 per second file are at the planted onsets (within 1.5 s, amplitude within 25 %), none more, and the count is called a lower bound",
               not problem and eda["responses"]["count_is_lower_bound"] is True and any("lower bound" in n for n in eda["notes"]), problem or f"{len(eda['responses']['events'])} found")
    status, slow = world.status_of(f"api/rec/{rid1}/physio/eda?track=sig_eda1_skin_conductance")
    report.add("api: the 1 per second file gives the level and no responses", status == 200 and slow["responses"] is None and slow["level"]["n"] > 50 and slow["detection"]["ran"] is False,
               f"detection {slow['detection']}")


# =====================================================================================================================
# dormant: nothing shows and nothing is asked until the input exists
# =====================================================================================================================
def story_dormant(report: Report, world: World, edge, windows: dict):
    rid = world.rid("p2")
    notes_before, home_before = tree(world.notes), tree(world.work / "SampleWalks")
    console_mark, mark = world.console.mark(), world.mark()
    v = Viewer(edge, world, rid, tab="metrics")
    try:
        seen_text = []
        for tab in TABS:                                                               # every tab that could trigger anything is opened by a real click
            v.open_tab(tab)
            world.settle(quiet=0.5)
            seen_text.append(v.js(f"document.querySelector('#an-panel-{tab}').innerText"))        # (what a person can read: innerText leaves out what is hidden)
        for tab in TABS:                                                               # and once more: a tab that is shown again after it was hidden must not ask for anything either
            v.open_tab(tab)
            world.settle(quiet=0.4)
        world.settle(quiet=0.8)
        end = world.mark()
        windows["dormant"] = (mark, end)
        asked = world.since(mark, end)
        found = world.new_requests(asked)
        report.add("dormant (P02): the drawer has the seven tabs it has now (the Survey tab included) and no tab for any of the three; all seven were opened by real clicks, twice (shown, hidden, shown again)", v.tabs() == TABS, f"tabs {v.tabs()}")
        report.add("dormant (P02): the server saw " + str(len(asked)) + " requests for the page and the seven tabs, and none of them is for the new features (the physiology routes and their file, the match, the imported surfaces, the style sheet of the suggestion)",
                   not any(found.values()), f"{ {k: x for k, x in found.items() if x} }")
        writes = [(m, p) for m, p in asked if m != "GET"]
        report.add("dormant (P02): and no write of any kind (no PUT, no POST) was asked", not writes, f"{writes}")
        dom = v.js("""(() => { const q = (s) => document.querySelector(s); const gone = (e) => !e || e.hidden || !e.offsetParent;
            return { physio: gone(q('#an-panel-stats .st-physio')), imported: gone(q('#an-panel-aoi .ao-imported')), motion: gone(q('#an-panel-clap .cs-motion')),
                     suggest: !q('#an-panel-alignment .al-suggest') }; })()""")
        report.add("dormant (P02): the physiology section, the block of imported areas, the match block and the suggestion row are not on the screen", dom["physio"] and dom["imported"] and dom["motion"] and dom["suggest"], str(dom))
        said = re.findall(r"(?i)\bphysiolog\w*|skin conductance|imported areas?|\bsurfaces?\b|matching movement|suggested by the clap search", " ".join(seen_text))
        report.add("dormant (P02): no sentence of any tab names a feature that has no input yet (physiology, skin conductance, imported areas, surface, matching movement, a suggestion)", not said, f"{said[:5]}")
        report.add("dormant (P02): the page had no script error, no policy violation, no unhandled failure, no console line and no failed request", not v.incidents() and not v.console_lines() and not v.failed_responses(),
                   f"incidents {v.incidents()}, console {v.console_lines()[:3]}, failed {v.failed_responses()[:3]}")
    finally:
        v.close()
    world.settle(quiet=0.6)
    console = world.console.since(console_mark)
    report.add("dormant (P02): the server wrote nothing on its console (stderr) while the page was open", console == "", f"{console[:200]!r}")
    report.add("dormant (P02): no file or folder was made or changed, in the notes folder (the stores of the program) or in the data folder (the recordings; no 'signals' or 'surfaces' made)",
               tree(world.notes) == notes_before and tree(world.work / "SampleWalks") == home_before,
               f"notes {sorted(set(tree(world.notes)) ^ set(notes_before))[:4]}, data {sorted(set(tree(world.work / 'SampleWalks')) ^ set(home_before))[:4]}")
    # ---- a second visit of the same walk: the first one may have made the program's own lazy files; the second must make nothing and ask for the same things
    notes_second = tree(world.notes)
    mark2 = world.mark()
    v = Viewer(edge, world, rid, tab="metrics")
    try:
        for tab in TABS + TABS:
            v.open_tab(tab)
            world.settle(quiet=0.4)
        world.settle(quiet=0.8)
        again = world.since(mark2)
        report.add("dormant (P02): a second visit asks for the same set of addresses as the first and makes no file", sorted({p for _, p in again}) == sorted({p for _, p in asked}) and tree(world.notes) == notes_second,
                   f"only in the first: {sorted({p for _, p in asked} - {p for _, p in again})[:5]}; only in the second: {sorted({p for _, p in again} - {p for _, p in asked})[:5]}")
    finally:
        v.close()


def story_wrong_kind(report: Report, world: World, edge, windows: dict):
    """The input must be of the right KIND: signals files exist, and still nothing is asked. P03 has an accelerometer (no skin conductance): the Statistics tab shows no physiology section;
    P01 has no sound track: the Clap tab finds no sound, so no match is offered; P03 has no surfaces folder; P01's Alignment tab has no suggestion."""
    mark = world.mark()
    v = Viewer(edge, world, world.rid("p3"), tab="stats")
    try:
        world.settle(quiet=0.8)
        v.open_tab("aoi")
        world.settle(quiet=0.6)
        gone = v.js("""(() => { const e = (s) => document.querySelector(s); const g = (n) => !n || n.hidden || !n.offsetParent; return { physio: g(e('#an-panel-stats .st-physio')), imported: g(e('#an-panel-aoi .ao-imported')) }; })()""")
        asked = world.since(mark)
        found = world.new_requests(asked)
        report.add("wrong kind (P03): a walk with an accelerometer file and no skin conductance: the Statistics tab has no physiology section and asked for nothing of it; the Areas tab has no imported block (no folder)",
                   gone["physio"] and gone["imported"] and not found["the physiology routes"] and not found["the file of the physiology section"] and not found["the imported surfaces"], f"{gone} {found}")
        report.add("wrong kind (P03): no console line, script error or failed request", not v.incidents() and not v.console_lines() and not v.failed_responses(), f"{v.incidents()} {v.console_lines()[:3]} {v.failed_responses()[:3]}")
    finally:
        v.close()
    mark = world.mark()
    v = Viewer(edge, world, world.rid("p1"), tab="clap")
    try:
        v.page.wait_for("!!document.querySelector('#an-panel-clap .cs-start')", 20)
        v.page.click("#an-panel-clap .cs-start")
        v.page.wait_for("!document.querySelector('#an-panel-clap .cs-start').disabled", 60)
        world.settle(quiet=0.8)
        state = v.js("""(() => { const q = (s) => document.querySelector('#an-panel-clap ' + s); return { items: document.querySelectorAll('#an-panel-clap .cs-item').length,
            motion: !q('.cs-motion') || q('.cs-motion').hidden || !q('.cs-motion').offsetParent, status: q('.cs-status').textContent }; })()""")
        found = world.new_requests(world.since(mark))
        report.add("wrong kind (P01): a walk with signals files and no sound track: the search finds no sound and no match was asked (the match block sits inside the results, which stay hidden, so its own hiding is not what is judged here)",
                   state["items"] == 0 and not found["the movement match"], f"{state} {found['the movement match']}")
    finally:
        v.close()


# =====================================================================================================================
# story a: the clap search, part 2, from the Clap tab to the Alignment tab
# =====================================================================================================================
SUGGEST_ROW = "document.querySelector('#an-panel-alignment .al-suggest')"


def story_match(report: Report, world: World, edge, windows: dict):
    rid, key = world.rid("p3"), "imported: swing"
    saved = world.status_of(f"api/rec/{rid}/alignment", "PUT", {"revision": alignment_doc(world, "p3")["revision"], "offsets_s": {key: SAVED_BEFORE_S}})
    require(saved[0] == 200, f"the shift of +5 s could not be saved first: {saved}")
    doc0 = alignment_doc(world, "p3")
    require(doc0["offsets_s"] == {key: SAVED_BEFORE_S}, f"the Alignment document is {doc0}")
    tracks0 = world.get(f"api/rec/{rid}/tracks")
    swing_id = next(k for k in tracks0 if k.startswith("sig_swing"))
    first_time_before = tracks0[swing_id]["t_ms"][0]
    world.spy.calls.clear()
    mark = world.mark()
    v = Viewer(edge, world, rid, tab="clap")
    try:
        v.page.wait_for("!!document.querySelector('#an-panel-clap .cs-start')", 20)
        world.settle(quiet=0.8)
        before = world.snapshot()                                                      # (after the page has opened: the stores the program makes by itself on a first visit exist now)
        asked_early = world.new_requests(world.since(mark))
        report.add("story a: with the Clap tab open and nothing pressed, no match was asked and the match block is not on the screen",
                   not asked_early["the movement match"] and v.js("(() => { const m = document.querySelector('#an-panel-clap .cs-motion'); return !m || m.hidden || !m.offsetParent; })()"),
                   str(asked_early))
        # ---- the search of the sounds (the existing part of the tab), by a real click
        v.page.click("#an-panel-clap .cs-start")
        v.page.wait_for("!document.querySelector('#an-panel-clap .cs-start').disabled && document.querySelectorAll('#an-panel-clap .cs-item').length > 0", 90)
        found = v.js("[...document.querySelectorAll('#an-panel-clap .cs-item')].map((li) => Number(li.dataset.t))")
        diffs, extra = compare(found, world.truth_burst.true_ms)
        report.add(f"story a: the Clap tab found the {len(world.claps_s)} claps of the clip (each within {TOLERANCE_MS:g} ms before to {LATE_MS:g} ms after its true time) and no other sound",
                   len(found) == len(world.claps_s) and not extra and all(d is not None and -TOLERANCE_MS <= d <= LATE_MS for d in diffs), f"found {[round(x, 1) for x in found]}; differences {diffs}")
        world.settle(quiet=0.6)
        visible = v.js("(() => { const m = document.querySelector('#an-panel-clap .cs-motion'); return !!m && !m.hidden && !!m.offsetParent; })()")
        report.add("story a: with sounds found and an imported file in the walk, the match block appears with its button; still nothing was asked of the match route",
                   visible and not world.new_requests(world.since(mark))["the movement match"], f"visible {visible}")
        # ---- the match, by a real click on the button
        v.page.click("#an-panel-clap .cs-motion-go")
        v.page.wait_for("!!document.querySelector('#an-panel-clap .cs-motion-result .cs-motion-answer') && !document.querySelector('#an-panel-clap .cs-motion-result .cs-motion-working')", 60)
        world.settle(quiet=0.5)
        posts = v.requests_with_bodies(r"/clap/match$")
        require(len(posts) == 1, f"the page sent {len(posts)} match requests")
        sent = json.loads(posts[0]["post"])
        answer = v.response_body(posts[0]["id"])
        report.add("story a: ONE match request after the press, with the source and the sounds the tab found (strongest first, at most 200), no other field",
                   sorted(sent) == ["sounds", "source"] and sent["source"] == key and len(sent["sounds"]) == len(found)
                   and sorted(s["t_ms"] for s in sent["sounds"]) == sorted(found), f"{sorted(sent)} {len(sent['sounds'])} sounds")
        report.add("story a: the proposal is the planted shift of 19.0 s (absolute) though +5 s is saved: the saved shift is shown beside it and is not added",
                   answer["status"] == "suggestion" and abs(answer["shift_s"] - SHIFT_S) <= TOLERANCE_S and answer["current_shift_s"] == SAVED_BEFORE_S and abs(answer["shift_s"] - (SHIFT_S + SAVED_BEFORE_S)) > 1,
                   f"shift {answer['shift_s']}, current {answer['current_shift_s']}, confidence {answer['confidence']}, revision {answer['alignment_revision']}")
        ok, detail = sideways_ok(v, "#an-panel-clap")
        report.add("story a: in the 393 px drawer the Clap tab with the sounds and the match block does not scroll sideways, and neither does the page", ok, detail)
        shown = v.js("document.querySelector('#an-panel-clap .cs-motion-result').innerText")
        report.add("story a: the Clap tab shows the sentence of the answer, the saved shift (+5 s) beside it, and a button 'Show this in the Alignment tab'; it does not say that anything was saved",
                   "Show this in the Alignment tab" in shown and re.search(r"Saved now for this device: \+5(\.0+)? s", shown) is not None and "waiting in the Alignment tab" not in shown, shown.replace("\n", " ")[:240])
        report.add("story a: after the match, before any click in the Alignment tab: no save call, no PUT, the Alignment document is exactly as it was",
                   not world.spy.calls and not [1 for m, p in world.since(mark) if m == "PUT"] and alignment_doc(world, "p3") == doc0, str(world.spy.calls))
        # ---- DISMISS first: it changes nothing
        v.page.click("#an-panel-clap .cs-motion-show")
        end = time.time() + 15
        while time.time() < end and not world.spy.calls and not v.js(f"!!{SUGGEST_ROW}"):
            time.sleep(0.05)
        require(not world.spy.calls, f"a save was made by itself, before Use this: {world.spy.calls}")
        require(v.js(f"!!{SUGGEST_ROW}"), "the suggestion row did not appear in the Alignment tab")
        row = v.js(f"{SUGGEST_ROW}.innerText")
        report.add("story a: the button hands the suggestion to the Alignment tab, which opens and shows the row 'Suggested by the clap search: +<shift> s' with Use this and Dismiss; still no save",
                   "Suggested by the clap search:" in row and "Use this" in row and "Dismiss" in row and not world.spy.calls and v.js(DRAWER) == "open"
                   and v.js("document.querySelector('#an-tab-alignment').getAttribute('aria-selected')") == "true", row.replace("\n", " ")[:160])
        ok, detail = sideways_ok(v, "#an-panel-alignment")
        report.add("story a: in the 393 px drawer the Alignment tab with the suggestion row does not scroll sideways, and neither does the page", ok, detail)
        say_texts = [row, shown]
        saved_line = re.search(r"Saved now: ([+-]?[0-9.]+) s", row)
        report.add("story a: the row says what is saved now (+5 s) and that the suggestion replaces it and is not added", bool(saved_line) and float(saved_line.group(1)) == SAVED_BEFORE_S and "not added" in row.replace("\n", " "), row.replace("\n", " ")[-200:])
        v.page.click("#an-panel-alignment .al-suggest-dismiss")
        v.page.wait_for(f"!{SUGGEST_ROW}", 10)
        world.settle(quiet=0.6)
        report.add("story a: Dismiss removed the row and changed nothing: no save call, no PUT, the Alignment document, the notes and the stores are exactly as before",
                   not world.spy.calls and not [1 for m, p in world.since(mark) if m == "PUT"] and not changed(before, world.snapshot()), f"calls {world.spy.calls}, changed {changed(before, world.snapshot())}")
        v.page.reload(wait=60)
        v.page.wait_for(READY, 60)
        v.open_tab("alignment")
        world.settle(quiet=0.6)
        report.add("story a: after a reload there is no row: a dismissed suggestion does not come back, and nothing was asked of the match on its own", not v.js(f"!!{SUGGEST_ROW}") and len(world.new_requests(world.since(mark))["the movement match"]) == 1,
                   str(world.new_requests(world.since(mark))["the movement match"]))
        # ---- again, and USE THIS: exactly one save, absolute, with the current revision
        v.open_tab("clap")
        v.page.click("#an-panel-clap .cs-start")
        v.page.wait_for("!document.querySelector('#an-panel-clap .cs-start').disabled && document.querySelectorAll('#an-panel-clap .cs-item').length > 0", 90)
        v.page.click("#an-panel-clap .cs-motion-go")
        v.page.wait_for("!!document.querySelector('#an-panel-clap .cs-motion-result .cs-motion-show')", 60)
        world.settle(quiet=0.5)
        posts = v.requests_with_bodies(r"/clap/match$")
        answer = v.response_body(posts[-1]["id"])
        revision_now = alignment_doc(world, "p3")["revision"]
        calls_before, puts_before = len(world.spy.calls), len([1 for m, p in world.since(mark) if m == "PUT"])
        v.page.click("#an-panel-clap .cs-motion-show")
        end = time.time() + 15
        while time.time() < end and len(world.spy.calls) == calls_before and not v.js(f"!!{SUGGEST_ROW}"):
            time.sleep(0.05)
        world.settle(quiet=0.6)
        require(len(world.spy.calls) == calls_before, f"a save was made by itself, before Use this: {world.spy.calls[calls_before:]}")
        require(v.js(f"!!{SUGGEST_ROW}"), "the suggestion row did not appear in the Alignment tab the second time")
        report.add("story a: the suggestion is in the Alignment tab again and, before Use this, still no save was made", len(world.spy.calls) == calls_before and not [1 for m, p in world.since(mark) if m == "PUT"][puts_before:], "")
        v.page.click("#an-panel-alignment .al-suggest-use")
        v.page.wait_for("document.querySelector('#an-panel-alignment .al-status').textContent.indexOf('Saved') === 0", 30)
        world.settle(quiet=1.5)                                                         # (a second save, if there were one, would show here)
        calls = world.spy.calls[calls_before:]
        puts = [p for m, p in world.since(mark) if m == "PUT"][puts_before:]
        report.add("story a: Use this made exactly ONE save call and the server saw exactly ONE PUT after it", len(calls) == 1 and len(puts) == 1, f"calls {calls}, PUTs {puts}")
        call = calls[0] if calls else {"offsets": {}, "revision": None}
        report.add(f"story a: that save carries the revision the Alignment document held a moment before ({revision_now}) and the ABSOLUTE shift of the suggestion ({answer['shift_s']} s), not the sum with the +5 s that was saved",
                   call["revision"] == revision_now and call["offsets"].get(key) == answer["shift_s"] and abs(call["offsets"].get(key, 0) - SHIFT_S) <= TOLERANCE_S, f"{call}")
        after = alignment_doc(world, "p3")
        report.add("story a: the Alignment document now holds the new shift under the next revision and no other shift", after["offsets_s"] == {key: answer["shift_s"]} and after["revision"] == revision_now + 1, f"{after['offsets_s']} revision {after['revision']}")
        shifted = world.get(f"api/rec/{rid}/tracks")[swing_id]["t_ms"][0]
        report.add("story a: and the track of the file moved by the difference between the new and the old shift (a hand-worked number: (19.0 - 5.0) s = 14000 ms, to the rounding of the shift)",
                   abs((shifted - first_time_before) - (answer["shift_s"] - SAVED_BEFORE_S) * 1000.0) < 1e-6 and abs((shifted - first_time_before) - 14000.0) <= TOLERANCE_S * 1000.0, f"{shifted - first_time_before} ms")
        report.add("story a: the row is gone after Use this", not v.js(f"!!{SUGGEST_ROW}"), "")
        problems = lint(say_texts + [answer["text"]], "the suggestion")
        report.add("story a: the sentences of the match and of the suggestion row pass the banned-word and hedge lint of tests/contract.py", not problems, "; ".join(problems[:3]))
        report.add("story a: the page had no script error, no console line and no failed request", not v.incidents() and not v.console_lines() and not v.failed_responses(), f"{v.incidents()} {v.console_lines()[:3]} {v.failed_responses()[:3]}")
        windows["match"] = (mark, world.mark())
    finally:
        v.close()
    # restore: the later stories of other walks do not depend on it, but leave the store as it was found
    world.status_of(f"api/rec/{rid}/alignment", "PUT", {"revision": alignment_doc(world, "p3")["revision"], "offsets_s": {}})


# =====================================================================================================================
# story b: the imported surfaces in the Areas tab
# =====================================================================================================================
READ_ROWS = """(() => {
    const heads = [...document.querySelectorAll('#an-panel-aoi .ao-imported thead th[data-field]')].map((th) => th.dataset.field);
    return [...document.querySelectorAll('#an-panel-aoi .ao-imported tbody tr')].map((tr) => ({ name: tr.querySelector('th').textContent,
        cells: Object.fromEntries([...tr.querySelectorAll('td')].map((td, i) => [heads[i], td.textContent])) }));
})()"""


def story_surfaces(report: Report, world: World, edge, windows: dict):
    rid = world.rid("p1")
    want = world.surface.expected()
    tables_before = tree(world.folders["p1"] / "surfaces")
    mark = world.mark()
    v = Viewer(edge, world, rid, tab="aoi")
    try:
        v.page.wait_for("document.querySelector('#an-panel-aoi .ao-imported table') ? true : false", 40)
        v.page.click('#an-panel-aoi .sg-option[data-id="recording"]')
        v.page.wait_for("/^Whole recording/.test(document.querySelector('#an-panel-aoi .ao-imported .mt-window').textContent)", 20)
        v.page.wait_for("document.querySelector('#an-panel-aoi .ao-imported .mt-result').getAttribute('aria-busy') === 'false'", 40)
        rows = v.js(READ_ROWS)
        got = rows[0]["cells"] if rows else {}
        report.add("story b: the Areas tab of P01 shows the block 'Imported areas' with one row, called 'Shop' (the rest of the file name)", len(rows) == 1 and rows[0]["name"].strip() == "Shop", str(rows)[:200])
        report.add("story b: its numbers for the whole recording equal the count made here from the generator's arrays: valid samples while in view, hits, fixations while in view, fixations inside",
                   all(got.get(k) == str(v_) for k, v_ in want.items()), f"page {[got.get(k) for k in want]}, counted here {list(want.values())}")
        ok, detail = sideways_ok(v, "#an-panel-aoi")
        report.add("story b: in the 393 px drawer the Areas tab with the imported block does not scroll sideways, and neither does the page", ok, detail)
        block = v.js("document.querySelector('#an-panel-aoi .ao-imported').innerText")
        report.add("story b: the block says it was built on made-up files and has not seen a real export, and that blinks and glasses-off samples are not counted",
                   "made-up files only" in block and "not yet seen a real export" in block and "not counted" in block, block[-240:].replace("\n", " "))
        report.add("story b: nothing of the folder, the file names or the recording appears in the block", not world.identifiers_in(block, "p1"), str(world.identifiers_in(block, "p1")))
        problems = lint([block], "the imported block", exempt=("What each imported number means",))        # (a heading, like the existing "What each number means" of the drawn areas)
        report.add("story b: the words of the block pass the banned-word and hedge lint of tests/contract.py (its folded heading 'What each imported number means' is a label, as in the drawn areas)", not problems, "; ".join(problems[:3]))
        asked = [p for m, p in world.since(mark) if re.search(r"/aoi/imported", p)]
        report.add("story b: the page asked the route for the numbers of the stretch (and for nothing it was not told about)", len(asked) >= 1 and all(m == "GET" for m, p in world.since(mark) if "/aoi/imported" in p), f"{len(asked)} requests")
        report.add("story b: the page had no script error, no console line and no failed request", not v.incidents() and not v.console_lines() and not v.failed_responses(), f"{v.incidents()} {v.console_lines()[:3]} {v.failed_responses()[:3]}")
        windows["surfaces"] = (mark, world.mark())
    finally:
        v.close()
    report.add("story b: the tables were only read: names, sizes and contents of the folder are as written", tree(world.folders["p1"] / "surfaces") == tables_before, "")
    # ---- the same tab on a walk without the folder shows nothing of it (P02), and with the folder gone for one walk the answer is as before
    v = Viewer(edge, world, world.rid("p2"), tab="aoi")
    try:
        v.page.wait_for("(() => { const r = document.querySelector('#an-panel-aoi .ao-numbers .ao-result'); return !!r && r.textContent.trim().length > 0; })()", 40)
        world.settle(quiet=0.6)
        hidden = v.js("(() => { const b = document.querySelector('#an-panel-aoi .ao-imported'); return !b || b.hidden; })()")
        report.add("story b: the same tab on P02 (no folder): the block is hidden", hidden, "")
    finally:
        v.close()


# =====================================================================================================================
# story c: the physiology section of the Statistics tab
# =====================================================================================================================
PH_READY = "(() => { const r = document.querySelector('#an-panel-stats .st-root'); const w = document.querySelector('#an-panel-stats .mt-window'); return !!r && !r.classList.contains('is-busy') && !!w && w.textContent.trim().length > 0; })()"
PH_SECTION = "(() => { const s = document.querySelector('#an-panel-stats .st-physio'); return !!s && !s.hidden; })()"
PH_OPTIONS = "[...document.querySelectorAll('#an-panel-stats .st-physio-signal option')].map((o) => ({ value: o.value, text: o.textContent }))"
PH_PICK = "(() => { const s = document.querySelector('#an-panel-stats .st-physio-signal'); s.value = %s; s.dispatchEvent(new Event('change', { bubbles: true })); return s.value; })()"
PH_ROWS = """(() => { const t = document.querySelector('#an-panel-stats .st-physio-result table[aria-label=%s]'); return t ? [...t.querySelectorAll('tbody tr')].map((tr) => [tr.querySelector('th').textContent.trim(), tr.querySelector('td').textContent.trim()]) : null; })()"""
PH_NOTES = "[...document.querySelectorAll('#an-panel-stats .st-physio-result .mt-notes li')].map((li) => li.textContent)"
PH_ERROR = "(() => { const e = document.querySelector('#an-panel-stats .st-physio .mt-error'); return e && !e.hidden ? e.textContent.trim() : null; })()"


def physio_work(world: World, v: Viewer, pattern: str, wait: float = 30):
    before = len([1 for _, p in world.srv.requests if re.search(pattern, p)])
    v.page.click("#an-panel-stats .st-physio-work")
    end = time.time() + wait
    while len([1 for _, p in world.srv.requests if re.search(pattern, p)]) <= before:
        require(time.time() < end, f"the server saw no new question matching {pattern}")
        time.sleep(0.05)
    v.page.wait_for("document.querySelector('#an-panel-stats .st-physio-work').getAttribute('aria-disabled') !== 'true'", wait)
    time.sleep(0.2)


def story_physiology(report: Report, world: World, edge, windows: dict):
    rid = world.rid("p1")
    notes_before = tree(world.notes)
    mark = world.mark()
    v = Viewer(edge, world, rid, tab="stats")
    try:
        v.page.wait_for(PH_READY, 40)
        v.page.wait_for(PH_SECTION, 30)
        mine = [p for _, p in world.since(mark) if re.search(r"/physio/", p)]
        report.add("story c: the Statistics tab of P01 shows the physiology section after ONE question to the candidates route, and no number was asked for yet",
                   len(mine) == 1 and mine[0].endswith("/physio/candidates"), f"{mine}")
        ids = [o["value"] for o in v.js(PH_OPTIONS)]
        report.add("story c: it lists the two skin conductance files by their short names", ids == ["sig_eda1_skin_conductance", "sig_eda4_skin_conductance"], str(ids))
        texts = [o["text"] for o in v.js(PH_OPTIONS)]
        report.add("story c: and the two options, which have the same column title, are told apart in the list by their rate (1 and 4 values per second)",
                   len(set(texts)) == 2 and "1 value per second" in texts[0] and "4 values per second" in texts[1], str(texts))
        # ---- 4 values per second: the responses
        v.js(PH_PICK % json.dumps("sig_eda4_skin_conductance"))
        physio_work(world, v, r"/physio/eda\?track=sig_eda4_skin_conductance")
        answer = world.get(f"api/rec/{rid}/physio/eda?track=sig_eda4_skin_conductance")
        problem = eda_events_ok(answer["responses"]["events"])
        report.add("story c: the responses of the 4 per second file are at the planted onsets (within 1.5 s, amplitude within 25 %) and no other", not problem, problem)
        shown = dict(v.js(PH_ROWS % json.dumps("Responses")) or [])
        report.add("story c: the page shows 'Responses found (at least)' = 3 (a lower bound by its words) and the single responses with the time of day", shown.get("Responses found (at least)") == str(len(EDA_ONSETS)),
                   str(shown))
        notes = " ".join(v.js(PH_NOTES))
        report.add("story c: the notes hold the lower-bound sentence, the caveat that the numbers say nothing about what the person experienced, the separate Alignment shift of the file and that the section was built on made-up files",
                   all(piece in notes for piece in ("lower bound", "say nothing about what the person experienced", "Alignment shift of", "has not yet seen a real")), notes[:300])
        problems = lint(v.js("[...document.querySelectorAll('#an-panel-stats .st-physio *')].map((e) => e.children.length ? '' : e.textContent.trim()).filter(Boolean)"), "the physiology section")
        report.add("story c: every sentence of the section passes the banned-word and hedge lint (no word about feelings, stress, comfort or health)", not problems, "; ".join(problems[:3]))
        ok, detail = sideways_ok(v, "#an-panel-stats")
        report.add("story c: in the 393 px drawer the Statistics tab with the physiology section does not scroll sideways, and neither does the page", ok, detail)
        # the narrowest drawer is 360 px (clamp(360px, 36vw, 540px): any window under 1000 px wide); the table of single responses has four columns that do not wrap
        v.page.set_viewport(900, SIZE[1], DPR)
        time.sleep(0.6)
        ok, detail = sideways_ok(v, "#an-panel-stats")
        narrow = v.js(SIDEWAYS % json.dumps("#an-panel-stats"))["drawer"]
        report.add("story c: in the narrowest drawer (360 px) the section, with the table of single responses, does not make the Statistics tab or the page scroll sideways", ok and narrow <= 361, detail)
        v.page.set_viewport(SIZE[0], SIZE[1], DPR)
        time.sleep(0.4)
        # ---- 1 value per second: the level only
        v.js(PH_PICK % json.dumps("sig_eda1_skin_conductance"))
        physio_work(world, v, r"/physio/eda\?track=sig_eda1_skin_conductance")
        level = v.js(PH_ROWS % json.dumps("Level of the signal in the stretch"))
        responses = v.js(PH_ROWS % json.dumps("Responses"))
        report.add("story c: the 1 per second file shows the level of the signal and NO table of responses; no error is shown", bool(level) and responses is None and v.js(PH_ERROR) is None, f"level {level}, responses {responses}, error {v.js(PH_ERROR)}")
        notes1 = " ".join(v.js(PH_NOTES))
        report.add("story c: and the notes say why: responses need about 2 values per second", re.search(r"2 values per second|two values per second", notes1) is not None or "values per second" in notes1, notes1[:240])
        questions = v.requests_with_bodies(r"/physio/")                                      # the page's own questions (this driver's own reads of the route are not among them)
        report.add("story c: the page's questions were the candidates once and one number per press of 'Work out'; all GET", [q["url"].split("?")[0].rsplit("/", 1)[-1] for q in questions] == ["candidates", "eda", "eda"]
                   and all(q["method"] == "GET" for q in questions), str([re.sub(r"^.*?/api/rec/[0-9a-f]+/", "", q["url"]) for q in questions])[:300])
        writes = [(m, p) for m, p in world.since(mark) if m != "GET"]
        report.add("story c: nothing was written: no PUT or POST, and the notes folder is as before", not writes and tree(world.notes) == notes_before, f"{writes}")
        report.add("story c: the page had no script error, no console line and no failed request", not v.incidents() and not v.console_lines() and not v.failed_responses(), f"{v.incidents()} {v.console_lines()[:3]} {v.failed_responses()[:3]}")
        windows["physio"] = (mark, world.mark())
    finally:
        v.close()


# =====================================================================================================================
# the controls and the end
# =====================================================================================================================
def story_controls(report: Report, world: World, windows: dict):
    """The patterns that the dormant visit was searched for DO match in the stories that have input (otherwise 'none found' could not fail), and the final state of the files."""
    seen = {}
    for name, (a, b) in windows.items():
        if name != "dormant":
            for what, found in world.new_requests(world.since(a, b)).items():
                seen.setdefault(what, []).extend(found)
    missing = [what for what in NEW_REQUESTS if not seen.get(what)]
    report.add("control: every pattern the dormant visit was searched for does match somewhere in the stories with input (so 'none seen' there could have failed)", not missing, f"never seen in the stories: {missing}")
    writes = [(m, p) for m, p in world.srv.requests if m != "GET"]
    allowed = {"PUT": r"/api/rec/[0-9a-f]{16}/alignment", "POST": r"/api/rec/[0-9a-f]{16}/clap/(?:match|sound)"}
    odd = [(m, p) for m, p in writes if not re.fullmatch(allowed.get(m, "(?!)"), p)]
    report.add(f"control: of the {len(writes)} writes the server saw in the whole run, every one is a save of the Alignment tab (or of this driver's own set-up of it), the envelope of the Clap search or a match question; no other PUT or POST",
               not odd, f"{odd[:3]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"), help="the ordinary synthetic clip WITHOUT a sound track (.mp4 with its .frames.json next to it)")
    ap.add_argument("--burst-clip", default=None, help="a clip with a sound track and seeded claps (make_synthetic_video.py --burst-at ...); made first when not given")
    ap.add_argument("--edge", default=next((p for p in cdp.EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--only", default="", help="run only the stories whose name contains this text (api, dormant, wrong kind, story a, story b, story c)")
    ap.add_argument("--no-edge", action="store_true", help="only the checks that need no browser (the real routes against the independent oracles)")
    ap.add_argument("--no-api", action="store_true", help="leave out the checks without a browser")
    args = ap.parse_args()
    if not args.clip or not Path(args.clip).is_file() or not Path(args.clip).with_suffix(".frames.json").is_file():
        sys.exit("This check needs the ordinary synthetic clip: --clip <folder>/clip90.mp4 (tools/make_synthetic_video.py makes it; its .frames.json must be next to it) or GAZEWAKE_TEST_CLIP.")
    if not args.no_edge and (not args.edge or not os.path.exists(args.edge)):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    work = Path(tempfile.mkdtemp(prefix="gazewake_phase4_"))
    report = Report(args.only)
    world = None
    try:
        burst = Path(args.burst_clip) if args.burst_clip else None
        if burst is None:
            print("making the clip with claps (about 30 s) ...", flush=True)
            burst = make_burst_clip(work)
        if not clip_facts(burst)["has_sound"] or clip_facts(Path(args.clip))["has_sound"]:
            sys.exit("--burst-clip must have a sound track and --clip must have none.")
        world = World(work, Path(args.clip), burst)
        print(f"world: three made-up walks; claps of the burst clip on the video clock (container time stamps): {[round(x, 3) for x in world.claps_s]} s; the accelerometer file is {SHIFT_S} s behind", flush=True)
        windows: dict = {}
        if not args.no_api and report.wants("api"):
            print("\n== the real routes against independent oracles (no browser) ==", flush=True)
            try:
                story_api(report, world)
            except (Check, KeyError, IndexError, TypeError, ValueError, urllib.error.URLError) as e:
                report.add("api: the routes did not answer as expected", False, f"{type(e).__name__}: {e}")
        if not args.no_edge:
            print("\n== the whole program: the real server and the real page in Edge, with real clicks ==", flush=True)

            with cdp.Edge(args.edge) as edge:
                for name, fn in (("dormant", story_dormant), ("wrong kind", story_wrong_kind), ("story a", story_match), ("story b", story_surfaces), ("story c", story_physiology)):
                    if not report.wants(name):
                        continue
                    t0 = time.time()
                    world.settle(quiet=0.6)
                    try:
                        fn(report, world, edge, windows)
                    except (Check, cdp.CdpError, OSError, KeyError, IndexError, TypeError, ValueError, urllib.error.URLError) as e:
                        report.add(f"{name}: the browser did not answer as expected", False, f"{type(e).__name__}: {e}")
                    print(f"        ({name}: {time.time() - t0:.0f} s)", flush=True)
            if not args.only:
                story_controls(report, world, windows)
    finally:
        if world:
            world.close()
        shutil.rmtree(work, ignore_errors=True)
    bad = report.failed
    print(f"\n{len(report.rows) - len(bad)} of {len(report.rows)} checks passed" + ("" if not bad else f"; FAILED: {len(bad)}"))
    print("ALL PASSED" if not bad and report.rows else "SOMETHING FAILED")
    return 0 if not bad and report.rows else 1


if __name__ == "__main__":
    sys.exit(main())
