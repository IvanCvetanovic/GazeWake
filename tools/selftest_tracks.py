"""Developer check of the signal tracks, event lanes and annotations (browser self-test against the MOCK session; everything is made up).

    python -I -B -X utf8 tools/selftest_tracks.py [--edge "<msedge.exe>"] [--timeout 180] [--scale 1] [--only prefix,prefix]
    python -I -B -X utf8 tools/selftest_tracks.py --shots <folder>        # also save screenshots of the made-up panel (to look at them)

What happens: tools/serve_mock.py's server is started on a free port (loopback only, fixed token, made-up session; the video is not needed, so a
tiny stand-in file is generated); a headless Edge with a throw-away profile opens gazewake/web/selftest/tracks.html?autotest=1; the page runs its
checks and posts the result to api/selftest; this script prints a PASS/FAIL table. Edge is stopped (by its own process id) and its profile is deleted.
With --shots the same page is opened once per scene (light, dark, zoomed, ...) with the screenshot option of Edge; the pictures show made-up data only.
Exit code 0 = every check passed, 1 = something failed or the browser did not report.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                      # the isolated mode (-I) does not put the repository on the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import mockdata  # noqa: E402
import serve_mock  # noqa: E402

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
SCENES = ["full", "dark", "dark-media", "zoom", "popup", "many", "lanes-zoom"]
TOKEN = "selftesttoken"


def make_stand_in_clip(folder: Path) -> Path:
    """The mock session only needs a clip file and its frame-time list; these tests never play video."""
    clip = folder / "clip.mp4"
    clip.write_bytes(bytes(range(256)) * 100)
    pts = [i * 1000.0 / 30 for i in range(30 * 90)]
    (folder / "clip.frames.json").write_text(json.dumps({"fps": 30, "pts_ms": pts}), encoding="utf-8")
    return clip


def start_server(clip: Path) -> serve_mock.MockServer:
    srv = serve_mock.MockServer(mockdata.MockSession(str(clip)), token=TOKEN)
    srv.RequestHandlerClass = serve_mock.MockHandler
    srv.start_in_thread()
    return srv


def edge_command(edge: str, profile: str, url: str, scale: float, extra: list[str]) -> list[str]:
    return [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
            "--autoplay-policy=no-user-gesture-required", "--mute-audio", f"--user-data-dir={profile}", f"--force-device-scale-factor={scale}",
            "--enable-logging=stderr", "--log-level=1", *extra, url]


def stop(proc: subprocess.Popen) -> None:
    """Stop this Edge and its children by process id only (other programs may be running Edge too)."""
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        pass


def remove_tree(path: str) -> None:
    """Edge keeps a few files of its profile open for a moment after it was stopped: try again until they are free."""
    for _ in range(12):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.5)


def console_lines(log_path: Path, limit: int = 12) -> list[str]:
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    keep = [ln.split("CONSOLE", 1)[-1].strip() for ln in lines if "CONSOLE" in ln and ("rror" in ln or "xception" in ln or "ailed" in ln)]
    return keep[-limit:]


def run_checks(srv, edge: str, timeout: int, scale: float, only: str) -> int:
    profile = tempfile.mkdtemp(prefix="gazewake_edge_")
    log = Path(profile + "_edge.log")
    url = srv.url + "static/selftest/tracks.html?autotest=1" + (f"&only={only}" if only else "")
    t0 = time.time()
    with open(log, "wb") as errf:
        proc = subprocess.Popen(edge_command(edge, profile, url, scale, ["--window-size=1500,900"]), stdout=subprocess.DEVNULL, stderr=errf)
        try:
            got = srv.selftest_event.wait(timeout)
        finally:
            stop(proc)
    try:
        if not got:
            print(f"FAILED: the browser did not report within {timeout} s.")
            for ln in console_lines(log):
                print("  browser console:", ln)
            return 1
        r = srv.selftest_results[-1]
        srv.selftest_event.clear()
        print(f"finished in {time.time() - t0:.0f} s; browser: {r.get('userAgent', '?').split(' ')[-1]}; device pixel ratio {r.get('dpr')}")
        for e in r.get("errors", []):
            print("ERROR:", e)
        checks = r.get("checks", [])
        width = max([len(c["id"]) for c in checks] + [4])
        print(f"\n{'id':<{width}}  result  what")
        for c in checks:
            print(f"{c['id']:<{width}}  {'PASS' if c['pass'] else 'FAIL'}    {c['name']}" + ("" if c["pass"] else f"\n{'':<{width}}          -> {c.get('detail', '')}"))
        failed = [c for c in checks if not c["pass"]]
        measured = r.get("measurements", {})
        if measured:
            print("\nmeasurements:", ", ".join(f"{k}={v}" for k, v in measured.items()))
        print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed" + (f", {len(failed)} FAILED" if failed else "") + f"  ->  {'PASS' if r.get('ok') and not failed else 'FAIL'}")
        return 0 if r.get("ok") and not failed and checks else 1
    finally:
        remove_tree(profile)
        log.unlink(missing_ok=True)


def take_shots(srv, edge: str, folder: Path, scale: float, scenes: list[str]) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    bad = 0
    for scene in scenes:
        profile = tempfile.mkdtemp(prefix="gazewake_edge_")
        out = folder / f"{scene}.png"
        extra = ["--window-size=1500,900", "--virtual-time-budget=6000", f"--screenshot={out}"]
        if scene == "dark-media":
            extra.append("--force-dark-mode")     # the real prefers-color-scheme path, no data-theme attribute
        proc = subprocess.Popen(edge_command(edge, profile, srv.url + f"static/selftest/tracks.html?scene={scene}", scale, extra),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            print(f"scene {scene}: Edge did not finish")
        finally:
            stop(proc)
            remove_tree(profile)
        ok = out.exists() and out.stat().st_size > 2000
        bad += not ok
        print(f"scene {scene:<11} -> {out if ok else 'NO PICTURE'}")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edge", default=next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--scale", type=float, default=1.0, help="device pixel ratio of the browser (try 1.5 or 2 to test sharp drawing)")
    ap.add_argument("--clip", default=None, help="a mock clip (.mp4 with its .frames.json); default: a generated stand-in")
    ap.add_argument("--only", default="", help="comma separated id prefixes of the checks to run (e.g. T,A02)")
    ap.add_argument("--shots", default=None, help="folder for screenshots of the made-up panel")
    ap.add_argument("--scenes", default=",".join(SCENES))
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    tmp = Path(tempfile.mkdtemp(prefix="gazewake_mock_"))
    try:
        srv = start_server(Path(args.clip) if args.clip else make_stand_in_clip(tmp))
        try:
            if args.shots:
                return take_shots(srv, args.edge, Path(args.shots), args.scale, [s for s in args.scenes.split(",") if s])
            return run_checks(srv, args.edge, args.timeout, args.scale, args.only)
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        remove_tree(str(tmp))


if __name__ == "__main__":
    sys.exit(main())
