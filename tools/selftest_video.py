"""Developer check: play a real recording's scene video straight from its zip in a headless Edge and measure frame times.

    python -I -B -X utf8 tools/selftest_video.py "<path to the eye-tracker .zip>" [--edge "<msedge.exe>"] [--timeout 240]
    python -I -B -X utf8 tools/selftest_video.py --scene --clip "<folder>/clip90.mp4" [--only <part of a name>]      # the hook ctx.scene of js/video.js, see below

What happens: GazeWake's local server is started for this one zip (loopback only, random token; the zip is read by the minimal video-check session
of gazewake/recording.py, so only info.json, world_timestamps.csv and the video need to be in it); a headless Edge with a throw-away profile
opens the technical check page with ?autotest=1; the page seeks to 17 places, plays 4 seconds and posts numbers back: time of every presented
frame (requestVideoFrameCallback mediaTime) against the recorded time stamp of the same frame (world_timestamps.csv). Edge is closed
afterwards and its profile deleted. NO screenshot and no frame is ever saved or printed - only durations, counts and time differences.
Exit code 0 = everything within one frame period, 1 = not.

--scene does not look at a real recording at all: it runs tools/selftest_scene.py, which checks the hook ctx.scene of js/video.js (the picture rectangle, the
time stamp of the frame that is showing, the frame and layout listeners) on the MOCK session with the synthetic clip, in several window sizes and display scalings.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazewake import localpath, recording, server  # noqa: E402

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]


def remove_profile(path: str) -> None:
    """Delete Edge's throw-away profile folder. Edge needs a moment to let go of its files after it was stopped, so try for up to ten seconds."""
    for _ in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip", nargs="?", help="the eye-tracker export (not needed with --scene)")
    ap.add_argument("--scene", action="store_true", help="check the hook ctx.scene on the mock session instead (needs --clip); see tools/selftest_scene.py")
    ap.add_argument("--clip", default=None, help="with --scene: the synthetic clip (default: GAZEWAKE_TEST_CLIP)")
    ap.add_argument("--only", default="", help="with --scene: only the checks whose name contains this text")
    ap.add_argument("--edge", default=next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--gpu", action="store_true", help="do not pass --disable-gpu (default: software rendering, like a PC without a usable GPU)")
    args = ap.parse_args()
    if args.scene:
        sys.path.insert(0, str(Path(__file__).resolve().parent))                         # (python -I does not put the script's folder on the path)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
        import selftest_scene                                                           # noqa: E402  (imported only here: the zip check needs none of it)
        return selftest_scene.main([*(["--clip", args.clip] if args.clip else []), *(["--edge", args.edge] if args.edge else []), *(["--only", args.only] if args.only else [])])
    if not args.zip:
        ap.error("give the eye-tracker .zip (or use --scene)")
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")
    if localpath.is_network_path(args.zip):
        sys.exit("This zip file is on a network. " + localpath.NETWORK_HELP)
    srv = server.serve([args.zip], selftest=True, session_factory=recording.open_video_check)
    srv.start_in_thread()
    profile = tempfile.mkdtemp(prefix="gazewake_edge_")
    cmd = [args.edge, "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio",
           "--autoplay-policy=no-user-gesture-required", f"--user-data-dir={profile}", srv.url + "spike.html?autotest=1"]
    if not args.gpu:
        cmd.insert(2, "--disable-gpu")
    t0 = time.time()
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        got = srv.selftest_event.wait(args.timeout)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        srv.shutdown()
        srv.server_close()
        remove_profile(profile)
    if not got:
        print(f"FAILED: the browser did not report within {args.timeout} s (the video may not play in headless Edge). Server stats: {srv.stats}")
        return 1
    r = srv.selftest_results[-1]
    print(f"finished in {time.time() - t0:.0f} s; browser: {r.get('userAgent', '?').split(' ')[-1]}")
    if r.get("errors"):
        print("ERRORS:", "; ".join(r["errors"]))
    v = r.get("video", {})
    print(f"video as the browser sees it: {v.get('width')}x{v.get('height')}, {v.get('duration')} s")
    period_ms = 1000 / 29.97
    worst = 0.0
    print("\nseek test (media time of the presented frame minus the recorded time stamp of the nearest frame):")
    for s in r.get("seeks", []):
        worst = max(worst, abs(s["delta_ms"]))
        print(f"  asked {s['requested']:8.3f} s  got {s['currentTime']:8.3f} s  frame {s['frame']:6d}  delta {s['delta_ms']:7.2f} ms  took {s['ms_to_frame']:5d} ms")
    p = r.get("playback", {})
    print(f"\nplayback: {p}")
    print(f"\nserver: {srv.stats['video_requests']} video requests, {srv.stats['video_bytes_sent'] / 1e6:.1f} MB sent in total")
    ok = bool(r.get("ok")) and worst <= period_ms and p.get("non_monotonic", 1) == 0 and p.get("max_abs_delta_ms", 1e9) <= period_ms
    print(f"worst seek delta {worst:.2f} ms (one frame = {period_ms:.1f} ms)  ->  {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
