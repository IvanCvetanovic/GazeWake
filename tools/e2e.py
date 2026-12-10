"""End-to-end check of the REAL GazeWake: the real server, the real viewer page with all its panels, in headless Microsoft Edge.

    python -I -B -X utf8 tools/e2e.py                                   # a synthetic export (needs GAZEWAKE_TEST_CLIP or --clip, see tools/make_synthetic_video.py)
    python -I -B -X utf8 tools/e2e.py --screenshot out.png [--dark]      # also a picture of the viewer on the synthetic data
    python -I -B -X utf8 tools/e2e.py --real --zip "<export.zip>" [--db "<urban_heat.sqlite>"]    # a REAL recording, numbers only

The page /?rid=...&e2e=1 (gazewake/web/selftest/e2e.js) checks layout, the gaze overlay against the gaze table, frame stepping, playback, the
hottest-minute button, tracks, lanes, map, annotations (one is added and removed again), both CSV exports and the absence of script errors, and posts
the result back. --real is for personal data: nothing but check names, pass/fail, counts, durations and sizes is printed; screenshots are refused (for --real, and for any --zip);
the recording's label, its ids and paths are never printed. The recording is only READ (the annotation test writes into a throw-away folder).
Exit code 0 = every check passed.
"""
import argparse
import ctypes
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
from gazewake import library, server  # noqa: E402

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]


def peak_working_set_mb() -> float:
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    c = Counters()
    c.cb = ctypes.sizeof(c)
    ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize / 1048576


def survey_checks(srv, rid: str, notes_dir) -> list[dict]:
    """The Survey step (no browser needed): through the real server, a questionnaire is saved, an answer is given at a moment and after the walk, and the answers file,
    the long CSV and the table with the answers come out as the program promises. Returns checks in the shape of the page's own: [{"name", "ok", "detail"}]. Only
    names, counts and short codes go into a detail (nothing of the recording). It writes into the throw-away notes folder `notes_dir` only and never raises."""
    import http.client
    import json
    import re

    from gazewake import survey as sv

    port, base, origin = srv.server_address[1], f"/t/{srv.token}/", f"http://127.0.0.1:{srv.server_address[1]}"
    sid = sv.EXAMPLE_ID

    def call(method, rel, obj=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        headers, body = {"Host": f"127.0.0.1:{port}"}, None
        if obj is not None:
            headers.update({"Content-Type": "application/json", "Origin": origin})
            body = json.dumps(obj)
        c.request(method, base + rel, body=body, headers=headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def files():
        return sorted(str(p.relative_to(notes_dir)).replace("\\", "/") for p in Path(notes_dir).rglob("*"))

    checks: list[dict] = []

    def check(name, fn):
        try:
            detail = fn()
            checks.append({"name": "survey: " + name, "ok": detail is None or detail is True, "detail": "" if detail in (None, True) else str(detail)})
        except Exception as e:                                  # noqa: BLE001 - a step that fails must not stop the others
            checks.append({"name": "survey: " + name, "ok": False, "detail": f"{type(e).__name__}"})

    state: dict = {}

    def empty():
        s1, listing = call("GET", "api/survey/list")
        s2, answers = call("GET", f"api/rec/{rid}/survey")
        d = json.loads(answers)
        if any(f.startswith("survey") for f in files()):
            return "a read made a file"
        return None if (s1, s2, json.loads(listing)["surveys"], d["revision"], d["surveys"]) == (200, 200, [], 0, {}) else f"unexpected start: {s1}, {s2}"

    def save_questionnaire():
        s, d = call("PUT", f"api/survey/{sid}", {"etag": None, "text": sv.EXAMPLE_TOML})
        state["etag"] = json.loads(d)["survey"]["etag"] if s == 200 else None
        return None if s == 200 and state["etag"] and (Path(notes_dir) / "surveys" / f"{sid}.toml").read_bytes() == sv.EXAMPLE_TOML.encode("utf-8") else f"status {s}"

    def answer():
        s, d = call("GET", f"api/rec/{rid}/survey")
        state["duration"] = json.loads(d)["duration_ms"]
        mid = float(int(state["duration"] / 2))
        items = [{"q": "air_now", "t_ms": mid, "v": -3}, {"q": "shade", "t_ms": None, "v": "Some of it"}, {"q": "rest_stop", "t_ms": None, "v": True}]
        s, d = call("PUT", f"api/rec/{rid}/survey", {"revision": 0, "survey": sid, "set": items})
        doc = json.loads(d)
        got = [(a["q"], a["t_ms"], a["v"], a["status"]) for a in doc.get("surveys", {}).get(sid, {}).get("answers", [])]
        s2, again = call("GET", f"api/rec/{rid}/survey")
        ok = (s, doc.get("revision"), got) == (200, 1, [("air_now", mid, -3, "ok"), ("shade", None, "Some of it", "ok"), ("rest_stop", None, True, "ok")]) and json.loads(again) == doc
        return None if ok else f"status {s}, {len(got)} answers"

    def files_made():
        names = [f for f in files() if f.startswith("survey")]            # (the files of the Survey; the notes the page itself made are not looked at here)
        answers = [n for n in names if re.fullmatch(r"survey_answers_[0-9a-f]{16}\.json", n)]
        ok = len(names) == 3 and len(answers) == 1 and sorted(set(names) - set(answers)) == ["surveys", f"surveys/{sid}.toml"]
        return None if ok else f"{len(names)} files"

    def downloads():
        s1, csv_ = call("GET", f"api/rec/{rid}/survey/answers.csv?survey={sid}")
        s2, table = call("GET", f"api/rec/{rid}/export/table.csv")
        s3, joined = call("GET", f"api/rec/{rid}/survey/table_with_survey.csv?survey={sid}")
        lines = csv_.decode("utf-8-sig").split("\r\n")
        appended = sv.appended_columns(json.loads(call("GET", "api/survey/list")[1])["surveys"][0]["definition"])
        import csv as csvmod
        import io
        tr = list(csvmod.reader(io.StringIO(table.decode("utf-8-sig"), newline="")))
        jr = list(csvmod.reader(io.StringIO(joined.decode("utf-8-sig"), newline="")))
        same = len(tr) == len(jr) and all(j[:len(t)] == t and len(j) == len(t) + len(appended) for j, t in zip(jr, tr)) and jr[0][len(tr[0]):] == appended
        ok = ((s1, s2, s3) == (200, 200, 200) and lines[0].split(",") == list(sv.ANSWERS_HEADER) and len(lines) == 5 and ",-3," in lines[1]
              and "'-3" not in csv_.decode("utf-8-sig") and same)                 # (a vote of -3 is written as a number; the table's own cells are unchanged)
        return None if ok else f"status {s1}/{s2}/{s3}, {len(lines) - 2} answer rows"

    def refusals():
        s1, d1 = call("PUT", f"api/rec/{rid}/survey", {"revision": 0, "survey": sid, "set": [{"q": "air_now", "t_ms": 1.0, "v": 1}]})
        s2, d2 = call("PUT", f"api/rec/{rid}/survey", {"revision": 1, "survey": "no_such_questionnaire", "set": [{"q": "air_now", "t_ms": 1.0, "v": 1}]})
        s3, d3 = call("GET", f"api/rec/{rid}/survey/answers.csv?survey=no_such_questionnaire")
        codes = [json.loads(d).get("code") for d in (d1, d2, d3)]
        return None if ([s1, s2, s3], codes) == ([409, 400, 400], ["conflict", "unknown_survey", "unknown_survey"]) else f"statuses {s1}/{s2}/{s3}"

    check("nothing is made by a read: the list is empty and the recording has no answers", empty)
    check("a questionnaire is saved exactly as typed", save_questionnaire)
    check("an answer at a moment and two after the walk are saved and read back", answer)
    check("only the questionnaire and the answers file were made", files_made)
    check("the answers come out as a long file and as the table with the answers joined", downloads)
    check("an old revision is a 409 and an unknown questionnaire a 400, never a 404", refusals)
    return checks


def remove_tree(path: str) -> None:
    for _ in range(10):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.5)


def edge_command(edge, profile, url, size, scale, gpu, dark, shot=None):
    cmd = [edge, "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio",
           "--autoplay-policy=no-user-gesture-required", f"--user-data-dir={profile}", f"--window-size={size}", f"--force-device-scale-factor={scale}"]
    if not gpu:
        cmd.insert(2, "--disable-gpu")
    if dark:
        cmd.append("--force-dark-mode")
    if shot:
        cmd += [f"--screenshot={shot}", "--virtual-time-budget=9000"]
    return cmd + [url]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zip")
    ap.add_argument("--db")
    ap.add_argument("--real", action="store_true", help="a real recording: print only numbers and pass/fail, refuse screenshots")
    ap.add_argument("--clip", default=os.environ.get("GAZEWAKE_TEST_CLIP"))
    ap.add_argument("--size", default="1470,805", help="window size, e.g. 1280,720")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--gpu", action="store_true", help="do not pass --disable-gpu")
    ap.add_argument("--headed", action="store_true", help="normal (not headless) window")
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--screenshot")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--edge", default=next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None))
    a = ap.parse_args()
    if (a.real or a.zip) and a.screenshot:
        sys.exit("--real and --zip refuse screenshots: pictures of a real recording must not be made.")
    if not a.edge:
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    work = tempfile.mkdtemp(prefix="gazewake_e2e_")
    try:
        if a.zip:
            zip_path, db_path = a.zip, a.db
        else:
            import synthetic
            if not a.clip or not Path(a.clip).is_file():
                sys.exit("A synthetic export needs the test clip: set GAZEWAKE_TEST_CLIP or pass --clip (made by tools/make_synthetic_video.py).")
            os.environ["GAZEWAKE_TEST_CLIP"] = a.clip
            synthetic.SCENE_SIZE = (640, 480)                    # the test clip is 640x480: let the made-up gaze live in the picture's own pixel space (real Neon: 1600x1200 both)
            clip, pts = synthetic.test_clip()
            zip_path = os.path.join(work, "export.zip")
            info = synthetic.build_export_zip(zip_path, seconds=round(pts[-1] / 1000 + 1), video_bytes=clip)
            db_path = os.path.join(work, "urban_heat.sqlite")
            synthetic.build_urban_heat_db(db_path, export=info)
        entry = library.make_entry(zip_path, label="Synthetic recording" if not a.real else "Recording", db_path=db_path)
        ann = os.path.join(work, "annotations")
        os.makedirs(ann)
        srv = server.GazeWakeServer([entry], selftest=True, annotations_dir=ann)
        srv.start_in_thread()
        profile = tempfile.mkdtemp(prefix="gazewake_edge_")
        base = f"{srv.url}?rid={entry.rid}"
        size = a.size
        shot = None
        if a.screenshot:
            shot = os.path.abspath(a.screenshot)
            url = base
        else:
            url = base + "&e2e=1"
        cmd = edge_command(a.edge, profile, url, size, a.scale, a.gpu, a.dark, shot)
        if a.headed:
            cmd = [c for c in cmd if not c.startswith("--headless")]
        t0 = time.time()
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        survey_extra: list[dict] = []
        try:
            if shot:
                proc.wait(a.timeout)
                print(f"screenshot written: {os.path.exists(shot)}")
                return 0 if os.path.exists(shot) else 1
            got = srv.selftest_event.wait(a.timeout)
            if got:
                survey_extra = survey_checks(srv, entry.rid, ann)         # the Survey step: through the same server, into the same throw-away notes folder
        finally:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            srv.shutdown()
            srv.server_close()
            remove_tree(profile)
        if not got:
            print(f"FAILED: the page did not report within {a.timeout} s.")
            return 1
        r = srv.selftest_results[-1]
        r["checks"] = list(r["checks"]) + survey_extra
        vp = r.get("viewport", {})
        print(f"browser: {r.get('userAgent', '?').split(' ')[-1]}, window {vp.get('w')}x{vp.get('h')} at scale {vp.get('dpr')}, took {time.time() - t0:.0f} s")
        bad = 0
        for c in r["checks"]:
            ok = c["ok"]
            bad += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {c['name']}" + (f"\n          -> {c['detail']}" if c["detail"] and (not ok or not a.real) else ""))
        m = r.get("metrics", {})
        print("\nmeasurements:")
        for k in ("frames", "gaze_samples", "tracks", "lanes", "route_fixes", "ready_ms", "js_heap_mb", "step_worst_error_ms", "playback", "playback_sound",
                  "sound", "main_thread", "fixation_centre_vs_gaze_sample_px", "layout_drawer_closed", "layout_drawer_open", "e2e_ms"):
            if k in m:
                print(f"  {k}: {m[k]}")
        for call in m.get("api_calls", []):
            print(f"  request {call['what']}: {call['ms']} ms, {call['kb']} KB")
        print(f"  server process, peak memory so far: {peak_working_set_mb():.0f} MB")
        print(f"\n{len(r['checks']) - bad} of {len(r['checks'])} checks passed  ->  {'PASS' if not bad else 'FAIL'}")
        return 0 if not bad else 1
    finally:
        remove_tree(work)


if __name__ == "__main__":
    sys.exit(main())
