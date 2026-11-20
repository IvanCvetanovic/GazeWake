"""Browser self-test of the map panel (gazewake/web/js/map.js) against the MOCK server: made-up data only, no recording is touched.

    python -I -B -X utf8 tools/selftest_map.py [--online] [--shots <folder>] [--scale 1.5] [--only <part of a check name>] [--edge <msedge.exe>] [--timeout 240]

What happens: the vendored Leaflet files are checked against the pinned hashes in gazewake/web/vendor/leaflet/README.md; the mock server (tools/serve_mock.py,
loopback only, random free port) is started with a stand-in video file; headless Microsoft Edge with a throw-away profile opens
static/selftest/map.html?autotest=1, which runs every check and posts its result back; a PASS / FAIL table is printed. A second, short run sets the
system colour scheme to dark. Map tiles are NEVER requested from the internet unless you pass --online (the address tile.openstreetmap.org is
blocked inside the test browser, which also lets the 'tiles cannot be loaded' message be checked). With --shots <folder> screenshots of the panel
against the mock (a made-up place) are saved as PNG files into that folder (keep it outside the repository); the scenes that show the real
OpenStreetMap background are only taken together with --online. --scale 1.5 runs the browser at 150 % display scaling (a usual Windows 11 laptop setting).
Edge and its profile are removed afterwards. Exit code 0 = every check passed.
"""
import argparse
import hashlib
import json
import os
import re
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

EDGE_CANDIDATES = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
VENDOR = ROOT / "gazewake" / "web" / "vendor" / "leaflet"
BLOCK_TILES = "--host-resolver-rules=MAP tile.openstreetmap.org ~NOTFOUND, MAP *.tile.openstreetmap.org ~NOTFOUND"
PAGE = "static/selftest/map.html"
SCENES = [   # (file name, page parameters, window size); scenes with tiles=1 load real OpenStreetMap tiles and need --online
    ("light_plain", "t=45000", (760, 640)),
    ("light_colour_heart_rate", "t=30000&colour=emp_hr_bpm", (760, 640)),
    ("light_walk_window_hover", "variant=walkwindow&colour=atmo_temp_c&t=50000&hover=30", (760, 640)),
    ("light_hole_in_the_route", "variant=gap&t=45000", (760, 640)),
    ("dark_plain", "theme=dark&t=45000", (760, 640)),
    ("dark_colour_heart_rate", "theme=dark&colour=emp_hr_bpm&t=30000", (760, 640)),
    ("dark_hole_in_the_route", "theme=dark&variant=gap&t=45000&colour=gps_speed_ms", (760, 640)),
    ("light_small_panel", "w=470&h=330&colour=emp_hr_bpm&t=30000", (520, 500)),
    ("light_small_panel_hole", "w=470&h=330&variant=gap&t=45000&colour=emp_hr_bpm", (520, 500)),
    ("dark_small_panel_before_gps", "w=470&h=330&theme=dark&t=3000", (520, 500)),
    ("light_follow_zoomed", "follow=1&zoom=18&t=30000", (760, 640)),
    ("light_before_gps_starts", "t=4000", (760, 640)),
    ("light_with_map_tiles", "tiles=1&t=45000&colour=emp_hr_bpm", (760, 640)),
    ("dark_with_map_tiles", "theme=dark&tiles=1&t=45000&colour=emp_hr_bpm", (760, 640)),
    ("light_small_panel_hole_tiles", "tiles=1&w=470&h=330&variant=gap&t=45000&colour=emp_hr_bpm", (520, 500)),
]


# ---- vendored Leaflet: pinned hashes, text only, no pictures
def vendor_rows() -> list[dict]:
    rows = []

    def add(name, ok, detail=""):
        rows.append({"name": name, "ok": bool(ok), "detail": detail, "ms": 0})

    names = sorted(p.name for p in VENDOR.iterdir()) if VENDOR.is_dir() else []
    add("vendor: folder holds exactly leaflet.js, leaflet.css, LICENSE, README.md", names == ["LICENSE", "README.md", "leaflet.css", "leaflet.js"], str(names))
    if not names:
        return rows
    readme = (VENDOR / "README.md").read_text(encoding="utf-8") if (VENDOR / "README.md").exists() else ""
    for fname in ("leaflet.js", "leaflet.css", "LICENSE"):
        path = VENDOR / fname
        if not path.exists():
            add(f"vendor: {fname} matches the sha512 pinned in README.md (apart from line ends)", False, "missing")
            continue
        m = re.search(rf"\|\s*`?{re.escape(fname)}`?\s*\|\s*(\d+)\s*\|\s*`?([0-9a-f]{{128}})`?\s*\|", readme)
        blob = path.read_bytes()
        # The pins are the bytes of the npm package. The repository stores text with LF (.gitattributes), a Windows checkout may hold CRLF: the file passes
        # when it equals the pinned bytes in the form it has, with LF, or with CRLF (nothing but the line ends may differ).
        lf = blob.replace(b"\r\n", b"\n")
        forms = (blob, lf, lf.replace(b"\n", b"\r\n"))
        same = bool(m) and any(hashlib.sha512(f).hexdigest() == m.group(2) and int(m.group(1)) == len(f) for f in forms)
        add(f"vendor: {fname} matches the sha512 pinned in README.md (apart from line ends)", same,
            "pinned in README" if m else "README.md has no hash row for this file")
    js = (VENDOR / "leaflet.js").read_bytes() if (VENDOR / "leaflet.js").exists() else b""
    add("vendor: leaflet.js is Leaflet 1.9.4", b"Leaflet 1.9.4" in js[:400])
    add("vendor: README.md names version, source address and the npm integrity string",
        all(s in readme for s in ("1.9.4", "https://registry.npmjs.org/leaflet/-/leaflet-1.9.4.tgz", "sha512-nxS1ynzJOmOlHp+iL3FyWqK89GtNL8U8rvlMOsQdTTssxZwCXh8N2NB3GDQOL+YR3XnWyZAxwQixURb+FA74PA==")))
    binary = [p.name for p in VENDOR.iterdir() if b"\0" in p.read_bytes()[:4096] or p.suffix.lower() in {".png", ".gif", ".jpg", ".jpeg", ".ico", ".woff", ".woff2"}]
    add("vendor: text files only (no pictures, no binary files)", not binary, ", ".join(binary))
    return rows


# ---- Edge, started and stopped by process id only (other Edge windows on this PC are never touched)
def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def leftovers(marker: str) -> list[int]:
    """Process ids of any Edge process whose command line still names our throw-away profile."""
    cmd = f"Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object {{ $_.CommandLine -like '*{marker}*' }} | ForEach-Object {{ $_.ProcessId }}"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.isdigit()]


def run_edge(edge: str, args: list[str], url: str, wait) -> bool:
    """Starts Edge with a new profile, calls wait() (returns True when the page has reported), then stops that Edge and deletes the profile."""
    profile = tempfile.mkdtemp(prefix="gazewake_map_edge_")
    cmd = [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--mute-audio",
           "--window-size=1300,1000", f"--user-data-dir={profile}", *args, url]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return wait(proc)
    finally:
        kill_tree(proc.pid)
        marker = Path(profile).name
        for _ in range(10):
            left = leftovers(marker)
            if not left:
                break
            for pid in left:
                kill_tree(pid)
            time.sleep(0.5)
        shutil.rmtree(profile, ignore_errors=True)


def wait_for_exit(proc, seconds: int = 60) -> bool:
    """Waits until Edge has taken its screenshot and closed itself (it does that by itself with --screenshot)."""
    try:
        proc.wait(seconds)
        return True
    except subprocess.TimeoutExpired:
        return False


def print_table(rows: list[dict]) -> int:
    width = max(len(r["name"]) for r in rows)
    print(f"\n{'#':>3}  {'result':6}  {'check':{width}}  {'ms':>6}  detail")
    for i, r in enumerate(rows, 1):
        detail = r["detail"] if len(r["detail"]) < 230 else r["detail"][:227] + "..."
        print(f"{i:>3}  {'PASS' if r['ok'] else 'FAIL':6}  {r['name']:{width}}  {r['ms']:>6}  {detail}")
    failed = [r for r in rows if not r["ok"]]
    print(f"\n{len(rows) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edge", default=next((p for p in EDGE_CANDIDATES if os.path.exists(p)), None))
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--online", action="store_true", help="also load real OpenStreetMap tiles (needs internet)")
    ap.add_argument("--only", default="", help="run only checks whose name contains this text (comma separated)")
    ap.add_argument("--shots", default=None, help="folder for screenshots of the mock panel (PNG)")
    ap.add_argument("--scale", type=float, default=1.0, help="browser display scaling, for example 1.5")
    args = ap.parse_args()
    if not args.edge or not os.path.exists(args.edge):
        sys.exit("Microsoft Edge was not found; give its path with --edge")

    scale_args = [f"--force-device-scale-factor={args.scale}"] if args.scale != 1.0 else []
    rows = vendor_rows() if not args.only else []
    tmp = tempfile.mkdtemp(prefix="gazewake_map_mock_")
    try:
        clip = Path(tmp) / "clip.mp4"                                  # a stand-in: the map panel never plays video, the mock only needs the file to exist
        clip.write_bytes(bytes(range(256)) * 100)
        (Path(tmp) / "clip.frames.json").write_text(json.dumps({"fps": 30, "pts_ms": [i * 1000.0 / 30 for i in range(30 * 90)]}), encoding="utf-8")
        srv = serve_mock.MockServer(mockdata.MockSession(str(clip)), port=0, token="selftest")
        srv.RequestHandlerClass = serve_mock.MockHandler
        srv.start_in_thread()
        base = f"http://127.0.0.1:{srv.server_address[1]}/t/selftest/"
        try:
            def browser_run(extra_args, params):
                srv.selftest_results.clear()
                srv.selftest_event.clear()
                url = f"{base}{PAGE}?autotest=1&{params}"
                got = run_edge(args.edge, extra_args, url, lambda proc: srv.selftest_event.wait(args.timeout))
                if not got:
                    return [{"name": "browser run", "ok": False, "detail": f"the page did not report within {args.timeout} s", "ms": 0}], None
                r = srv.selftest_results[-1]
                out = list(r.get("rows", []))
                if r.get("errors"):
                    out.append({"name": "page errors", "ok": False, "detail": "; ".join(r["errors"]), "ms": 0})
                return out, r.get("userAgent")

            only = f"&only={args.only}" if args.only else ""
            if args.online:
                main_rows, ua = browser_run(scale_args, "online=1" + only)
            else:
                main_rows, ua = browser_run([BLOCK_TILES, *scale_args], "blocked=1" + only)
            rows += main_rows
            if not args.only or "system setting" in args.only:
                media_rows, _ = browser_run([BLOCK_TILES, "--force-dark-mode", *scale_args], "dark_media=1&only=system setting")
                rows += media_rows
            if ua:
                print("browser:", ua.split(" ")[-1])
            if args.shots:
                Path(args.shots).mkdir(parents=True, exist_ok=True)
                for name, params, size in SCENES:
                    tiles = "tiles=1" in params
                    if tiles and not args.online:
                        print(f"skipped {name} (shows the OpenStreetMap background: needs --online)")
                        continue
                    shot = str(Path(args.shots) / f"{name}.png")
                    extra = ([] if tiles else [BLOCK_TILES]) + scale_args
                    extra += [f"--window-size={size[0]},{size[1]}", f"--screenshot={shot}", "--virtual-time-budget=9000"]
                    run_edge(args.edge, extra, f"{base}{PAGE}?shot=1&{params}", wait_for_exit)
                    print(("saved " if os.path.exists(shot) else "NOT SAVED ") + shot)
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return print_table(rows) if rows else 1


if __name__ == "__main__":
    sys.exit(main())
