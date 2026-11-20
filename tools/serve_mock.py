"""Serve a MOCK session (made-up data, docs/INTERFACES.md shapes) so that the front end can be developed and tested without real recordings.

    python -I -B -X utf8 tools/serve_mock.py --clip "<folder>/clip90.mp4" [--port 8765] [--open] [--once-token abc]

Needs a synthetic clip from tools/make_synthetic_video.py (the .mp4 and its .frames.json). Prints the address (with the secret token) and keeps
running until Ctrl+C. Uses the same security rules as the real server (loopback only, token path, Host check, Origin check for PUT).
Reuses the real server's static files, video range handling and headers; the JSON endpoints come from tests/mockdata.py.
"""
import argparse
import json
import re
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import mockdata  # noqa: E402
from gazewake import server, zipmember  # noqa: E402


UNREADABLE_VIDEO = "GazeWake could not read this recording. Is the drive still connected and the file still there?"      # the real server's sentence


class MockServer(server.GazeWakeServer):
    """The mock session behind the real server's security rules, plus a way for a test to make it misbehave (`control`, also settable over HTTP by a
    page: POST api/mock/control {"video": "500"}):
        video  "ok" | "500" (the real server's answer for an unreadable file) | "hang" (no answer until released) | "delay:<ms>" (slow answer)
        put    "ok" | "500" | "404" | "drop" (the connection is cut) ; put_delay_ms: seconds a save takes
        stale  true: every request is answered 404, as after GazeWake was restarted with another secret address
        library  how many recordings the list offers (1; 2 makes the page ask which one to open)
    `put_log` lists every save that reached the server: (revision sent, items sent); `put_attempts` counts every save request, answered or not."""

    def __init__(self, mock, port=0, token=None):
        super().__init__([], port=port, selftest=True)
        if token:
            self.token = token
        self.mock = mock
        self.video = zipmember.StoredMember(zip_path=str(mock.clip), name=mock.clip.name, offset=0, size=mock.clip.stat().st_size)
        self.lock = threading.Lock()
        self.control = {"video": "ok", "put": "ok", "put_delay_ms": 0, "stale": False, "library": 1}
        self.release = threading.Event()               # set: a video request that "hangs" is let go
        self.put_log = []
        self.put_attempts = 0

    def set_control(self, **changes):
        was_hanging = self.control["video"] == "hang"
        self.control.update(changes)
        if was_hanging and self.control["video"] != "hang":
            self.release.set()                         # a video request that hung is let go when the mode changes
            self.release = threading.Event()


class MockHandler(server.Handler):
    def _dispatch(self, head_only):
        rest = self._resolve_done
        m = self.server.mock
        rid = m.rid
        ctl = self.server.control
        if rest == "api/mock/control":
            return self._json(ctl, head_only)
        if ctl["stale"] and (rest.startswith("api/") or rest.startswith("video/")) and rest not in ("api/selftest",):
            return self._error(404, head_only)         # what the real server answers to a secret address it does not know
        if rest in ("", "index.html"):
            return self._static("index.html", head_only)
        if rest.startswith("static/"):
            return self._static(rest[len("static/"):], head_only)
        if rest == "api/library":
            entries = [{"rid": rid, "label": m.label, "has_db": True}, {"rid": "00000000000000aa", "label": "Second mock walk", "has_db": False}]   # synthetic-ok
            return self._json(entries[:max(1, int(ctl["library"]))], head_only)
        r = re.fullmatch(r"api/rec/([0-9a-f]{16})/(session|world|tracks|lanes|route|gaze\.bin|annotations|export/annotations\.csv|export/table\.csv|meta)", rest)
        if r and r.group(1) == rid:
            what = r.group(2)
            if what == "session":
                return self._json(m.session_json(), head_only)
            if what == "meta":
                return self._json({"video": {"bytes": self.server.video.size}}, head_only)
            if what == "world":
                return self._json(m.world_json(), head_only)
            if what == "tracks":
                return self._json(m.tracks_json(), head_only)
            if what == "lanes":
                return self._json(m.lanes_json(), head_only)
            if what == "route":
                return self._json(m.route_json(), head_only)
            if what == "gaze.bin":
                return self._send(200, m.gaze_bin()[1], "application/octet-stream", head_only=head_only)
            if what == "annotations":
                with self.server.lock:
                    return self._json(m.annotations, head_only)
            if what == "export/annotations.csv":
                return self._send(200, m.annotations_csv(), "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="annotations.csv"'}, head_only)
            if what == "export/table.csv":
                return self._send(200, "﻿minute,heart_rate\r\n0,70\r\n".encode("utf-8"), "text/csv; charset=utf-8", head_only=head_only)
        if re.fullmatch(rf"video/{rid}\.mp4", rest):
            mode = str(ctl["video"])
            if mode == "500":
                return self._error(500, head_only, message=UNREADABLE_VIDEO)
            if mode == "hang":
                self.server.release.wait(timeout=60)
            elif mode.startswith("delay:"):
                time.sleep(int(mode[6:]) / 1000.0)
            return self._video(self.server.video, head_only)
        return self._error(404, head_only)

    # the real handler resolves the path inside _dispatch's caller; keep the same two-step shape here
    def _handle(self, head_only):
        rest = self._resolve()
        if rest is None:
            return
        self._resolve_done = rest
        try:
            self._dispatch(head_only)
        except server.HttpError as e:                           # a refused static name or a missing file: answer like the real server instead of a traceback
            self._error(e.status, head_only, e.message, dict(e.headers), e.fields)

    def do_GET(self):
        self._handle(False)

    def do_HEAD(self):
        self._handle(True)

    def _origin_ok(self):
        o = self.headers.get("Origin")
        return o is None or o in (f"http://127.0.0.1:{self.server.server_address[1]}", f"http://localhost:{self.server.server_address[1]}")

    def do_PUT(self):
        rest = self._resolve()
        if rest is None:
            return
        m = self.server.mock
        ctl = self.server.control
        if rest == f"api/rec/{m.rid}/annotations":
            self.server.put_attempts += 1
        if rest == "api/mock/control":                    # a page (the self-test) changes how this mock behaves
            if not self._origin_ok():
                return self._error(403)
            try:
                changes = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                assert isinstance(changes, dict) and set(changes) <= set(ctl)
            except (ValueError, AssertionError):
                return self._error(400)
            self.server.set_control(**changes)
            return self._json(ctl)
        if ctl["stale"]:
            return self._error(404)
        if rest != f"api/rec/{m.rid}/annotations" or not self._origin_ok() or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._error(400 if rest == f"api/rec/{m.rid}/annotations" else 404)
        n = int(self.headers.get("Content-Length", "0"))
        if not 0 < n <= 1_000_000:
            return self._error(413)
        try:
            body = json.loads(self.rfile.read(n))
            items = body["items"]
            assert isinstance(items, list)
        except (ValueError, KeyError, AssertionError):
            return self._error(400)
        if ctl["put_delay_ms"]:
            time.sleep(ctl["put_delay_ms"] / 1000.0)
        if ctl["put"] == "500":
            return self._error(500, message="GazeWake could not save the annotations. Check that the disk has room and the folder is still there.")
        if ctl["put"] == "404":
            return self._error(404)
        if ctl["put"] == "drop":
            self.close_connection = True
            try:
                self.connection.shutdown(2)
            except OSError:
                pass
            return None
        with self.server.lock:
            self.server.put_log.append((body.get("revision"), len(items)))
            if body.get("revision") not in (None, m.annotations["revision"]):
                return self._send(409, json.dumps({"revision": m.annotations["revision"]}).encode(), "application/json")
            m.annotations = {"version": 1, "revision": m.annotations["revision"] + 1, "items": items}
            return self._json({"revision": m.annotations["revision"]})

    def do_POST(self):
        rest = self._resolve()
        if rest is None:
            return
        if rest != "api/selftest":
            return self._error(404)
        n = int(self.headers.get("Content-Length", "0"))
        try:
            self.server.selftest_results.append(json.loads(self.rfile.read(n)))
        except ValueError:
            return self._error(400)
        self.server.selftest_event.set()
        self._send(204)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", required=True)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", default=None, help="fixed token (default: random) - handy for scripts")
    ap.add_argument("--open", action="store_true")
    a = ap.parse_args()
    srv = MockServer(mockdata.MockSession(a.clip), port=a.port, token=a.token)
    srv.RequestHandlerClass = MockHandler
    srv.start_in_thread()
    print("MOCK server (made-up data):", srv.url, flush=True)
    if a.open:
        webbrowser.open(srv.url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
