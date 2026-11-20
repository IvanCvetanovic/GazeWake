"""A check that the INSTALLED GazeWake app works, run by the installed interpreter. This is a script, not a module of the program: gazewake/ never imports it.

    <install>\\python\\python.exe -I -B -X utf8 selfcheck.py --export <a made-up export zip>      (GAZEWAKE_HOME must name a scratch folder)

tools/verify_windows_app.py runs it after a silent install. It checks, inside the bundled Python: the interpreter flags and the three-entry search path, that the program is
the one in the app folder, that no optional module fails to import (every module of the package is imported), that tkinter and Tcl/Tk open a window, and then that a server on the
made-up export answers the page, the library, the session, a Range request on the video and every file the two pages name, listening on 127.0.0.1 only. It uses the program's own
cli.main with a hook, exactly like the tests do, and writes nothing but into GAZEWAKE_HOME. Standard library only. The last line is SELFCHECK_RESULT <json>. Exit code 0 = all passed.
"""
import argparse
import http.client
import importlib
import importlib.util
import json
import os
import pkgutil
import posixpath
import re
import socket
import sys
import urllib.parse

EXPECTED_TK = "8.6.15"
RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f": {detail}" if detail and not ok else (f"  ({detail})" if detail else "")), flush=True)
    return bool(ok)


def interpreter_facts(expect_python: str | None) -> None:
    f = sys.flags
    check("interpreter is isolated (a ._pth file is in use)", f.isolated == 1, f"isolated={f.isolated}")
    check("no bytecode cache is written (-B)", f.dont_write_bytecode == 1, f"dont_write_bytecode={f.dont_write_bytecode}")
    check("UTF-8 mode is on (-X utf8)", f.utf8_mode == 1, f"utf8_mode={f.utf8_mode}")
    here = os.path.dirname(os.path.abspath(sys.executable))
    app = os.path.abspath(os.path.join(here, "..", "app"))
    paths = [os.path.abspath(p) if p else p for p in sys.path]
    check("the search path is exactly the standard library zip, python\\ and ..\\app", len(paths) == 3 and paths[1].lower() == here.lower() and paths[2].lower() == app.lower(), repr(sys.path))
    check("the zip of the standard library is first", paths[0].lower().endswith(".zip") if paths else False, paths[0] if paths else "")
    if expect_python:
        check(f"Python is {expect_python}", sys.version.split()[0] == expect_python, sys.version.split()[0])
    check("the site folder and pip are not there", "site-packages" not in " ".join(sys.path).lower() and importlib.util.find_spec("pip") is None)


def program_is_the_one_in_the_app_folder() -> None:
    import gazewake
    here = os.path.dirname(os.path.abspath(sys.executable))
    expected = os.path.abspath(os.path.join(here, "..", "app", "gazewake", "__init__.py"))
    check("gazewake comes from the app folder", os.path.abspath(gazewake.__file__).lower() == expected.lower(), gazewake.__file__)
    print(f"      version {gazewake.__version__}", flush=True)


def features_and_modules() -> None:
    import gazewake
    from gazewake import features
    failed = features.load()
    check("features.load() reports no feature that fails to import", failed == [], repr(failed))
    check("the four optional features are off", not any(features.enabled(n) for n in ("stimulus", "live", "face", "voice")))
    bad = []
    count = 0
    for info in pkgutil.walk_packages(gazewake.__path__, "gazewake."):
        if info.name.endswith(".__main__"):
            continue
        count += 1
        try:
            importlib.import_module(info.name)
        except Exception as e:                                        # noqa: BLE001 - a report, not a crash
            bad.append(f"{info.name}: {type(e).__name__}")
    check(f"every module of the package imports ({count} modules)", not bad, "; ".join(bad[:8]))


def tk_window() -> None:
    try:
        import tkinter
        root = tkinter.Tk()
    except Exception as e:                                            # noqa: BLE001
        check("tkinter opens a window", False, f"{type(e).__name__}: {e}")
        return
    try:
        root.withdraw()
        patch = root.tk.call("info", "patchlevel")
        library = root.tk.eval("set tcl_library")
        root.update()
    finally:
        root.destroy()
    here = os.path.dirname(os.path.abspath(sys.executable))
    check("tkinter opens and closes a window", True, f"Tk {patch}")
    check(f"Tcl/Tk is {EXPECTED_TK}", str(patch) == EXPECTED_TK, str(patch))
    check("Tcl finds its library inside the python folder (no TCL_LIBRARY needed)", os.path.abspath(library).lower().startswith(here.lower()), library)


def get(conn, path, headers=None):
    conn.request("GET", path, headers=headers or {})
    r = conn.getresponse()
    return r.status, dict(r.getheaders()), r.read()


PAGE_REF = re.compile(r"""(?:href|src)\s*=\s*["']static/([^"'#?]+)["']""")
JS_REF = re.compile(r"""["'`](\.{1,2}/[A-Za-z0-9_./-]+\.(?:js|mjs|css))["'`]""")
CSS_REF = re.compile(r"""(?:@import\s+(?:url\(\s*)?|url\(\s*)["']?([^"')\s]+)["']?""")


def references(name: str, text: str) -> list[str]:
    here = posixpath.dirname(name)
    if name.endswith(".html"):
        return PAGE_REF.findall(text)
    if name.endswith((".js", ".mjs")):
        return [posixpath.normpath(posixpath.join(here, m)) for m in JS_REF.findall(text)]
    if name.endswith(".css"):
        return [posixpath.normpath(posixpath.join(here, m)) for m in CSS_REF.findall(text) if not re.match(r"(?i)(data:|https?:|//|/|#)", m)]
    return []


def server_answers(srv) -> None:
    from gazewake import features, routes
    host, port = srv.server_address[:2]
    prefix = f"/t/{srv.token}/"
    check("the server listens on 127.0.0.1", host == "127.0.0.1", f"{host}:{port}")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    status, _h, body = get(conn, prefix + "index.html")
    check("index.html answers 200", status == 200 and b"<html" in body.lower(), str(status))
    status, _h, _b = get(conn, "/index.html")
    check("an address without the secret is refused", status in (403, 404), str(status))
    status, _h, body = get(conn, prefix + "api/library")
    library = json.loads(body) if status == 200 else []
    check("api/library lists the one made-up recording", status == 200 and isinstance(library, list) and len(library) == 1, str(status))
    if not library:
        return
    rid = library[0]["rid"]
    status, _h, body = get(conn, prefix + f"api/rec/{rid}/session")
    session = json.loads(body) if status == 200 else {}
    check("the session of the recording answers 200 with a duration", status == 200 and bool(session), str(status))
    for what in ("world", "tracks", "lanes", "route"):
        status, _h, _b = get(conn, prefix + f"api/rec/{rid}/{what}")
        check(f"api/rec/<id>/{what} answers 200", status == 200, str(status))
    status, _h, body = get(conn, prefix + f"api/rec/{rid}/gaze.bin")
    check("the gaze data answers 200", status == 200 and len(body) > 0, str(status))
    status, headers, body = get(conn, prefix + f"video/{rid}.mp4", {"Range": "bytes=0-99"})
    lowered = {k.lower(): v for k, v in headers.items()}
    check("a Range request on the video answers 206 with exactly the bytes asked for", status == 206 and len(body) == 100 and lowered.get("content-range", "").startswith("bytes 0-99/"), f"{status} {lowered.get('content-range')}")
    # every file that the two pages name (and the files those name), the way the zip's builder crawls them
    seen: set[str] = set()
    queue: list[str] = []
    for page in ("index.html", "compare"):
        status, _h, body = get(conn, prefix + page)
        check(f"the page {page} answers 200", status == 200, str(status))
        queue += ["static/" + r for r in references("x.html", body.decode("utf-8", "replace"))]
    missing: list[str] = []
    fetched = 0
    while queue:
        rel = queue.pop()
        name = rel[len("static/"):]
        if name in seen:
            continue
        seen.add(name)
        if name.startswith("selftest/") or name.startswith("vendor/leaflet/images/") or features.static_off(name, routes.FEATURES):
            continue                                                   # not served on purpose: developer pages, files of a feature that is switched off, and Leaflet's own picture files (never shipped: no binary in git)
        status, _h, body = get(conn, prefix + "static/" + urllib.parse.quote(name))
        fetched += 1
        if status != 200:
            missing.append(f"{name} ({status})")
            continue
        for ref in references(name, body.decode("utf-8", "replace")):
            queue.append("static/" + ref)
    check(f"every file the pages point to is served ({fetched} files)", not missing and fetched > 10, "; ".join(missing[:8]))
    conn.close()
    other = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in other:
                other.append(ip)
    except OSError:
        other = []
    reachable = []
    for ip in other:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(3)
        try:
            if s.connect_ex((ip, port)) == 0:
                reachable.append(ip)
        finally:
            s.close()
    check("the port cannot be reached through another address of this PC", not reachable, f"reachable at {reachable}" if reachable else f"{len(other)} other address(es) tried")


def serve_with_cli(export: str) -> None:
    from gazewake import cli

    def run(srv):
        t = srv.start_in_thread()
        try:
            server_answers(srv)
        except Exception as e:                                        # noqa: BLE001
            check("the server checks ran", False, f"{type(e).__name__}: {e}")
        finally:
            srv.shutdown()
            t.join(10)

    rc = cli.main(["--zip", export, "--no-browser", "--port", "0"], picker=lambda: None, browser=lambda url: False, run=run)
    check("cli.main stops cleanly (exit code 0)", rc == 0, str(rc))


def main() -> int:
    ap = argparse.ArgumentParser(description="Check the installed GazeWake app from the inside.")
    ap.add_argument("--export", required=True, help="a made-up export zip (tests/synthetic.py builds one)")
    ap.add_argument("--expect-python", default=None, help="the Python version that must be running (for example 3.13.17)")
    args = ap.parse_args()
    home = os.environ.get("GAZEWAKE_HOME")
    if not home or not os.path.isdir(home):
        print("FAIL  GAZEWAKE_HOME must name a scratch folder, so that nothing touches the real notes folder. Nothing was run.")
        return 2
    steps = (lambda: interpreter_facts(args.expect_python), program_is_the_one_in_the_app_folder, features_and_modules, tk_window, lambda: serve_with_cli(args.export))
    for step in steps:
        try:
            step()
        except Exception as e:                                        # noqa: BLE001 - one broken step must not hide the others
            check(getattr(step, "__name__", "step"), False, f"{type(e).__name__}: {e}")
    failed = sum(1 for ok, _n, _d in RESULTS if not ok)
    print("SELFCHECK_RESULT " + json.dumps({"passed": len(RESULTS) - failed, "failed": failed, "python": sys.version.split()[0]}), flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
