"""The local web server: the viewer page, the JSON / binary data of every recording, the annotations and the scene video (HTTP range requests
straight from the zip).

Security (the recordings are personal data):
  * listens on 127.0.0.1 only (and refuses to share the port with another program), and checks the Host header (protection against DNS rebinding);
  * every URL starts with /t/<random token of this run>/ - a web page on the internet cannot guess it;
  * recordings are addressed by an opaque random id, never by a file path taken from the URL; the static-file whitelist refuses everything but
    plain names (no .., no drive letters, no alternate data streams, no Windows device names such as nul or con); the developer test pages
    (static/selftest/) answer 404 unless the server was started in self-test mode (they act on the real recording, one of them on the saved shifts);
  * a write (PUT) needs Content-Type application/json, a Host of this server and an Origin that is absent or this server's own;
  * errors are short plain JSON sentences without paths, ids or internal details; no CORS headers; nothing is logged with the token in it.

The server opens a recording (a session) lazily on the first request for it and keeps it; the page fires several requests at once, so the
opening is single-flight (one lock per recording).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import socket
import socketserver
import sys
import threading
import time
import traceback
import urllib.parse
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import alignment, annotations, library, mp4probe, routes, zipmember
from .routes import MESSAGES, HttpError

WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_TZ = "Europe/Vienna"
CHUNK = 256 * 1024
MAX_BODY = 1_000_000
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
RID = r"[0-9a-f]{16}"
REC_RE = re.compile(rf"api/rec/({RID})/(session|world|tracks|lanes|route|gaze\.bin|annotations|export/annotations\.csv|export/table\.csv|meta)")
VIDEO_RE = re.compile(rf"video/({RID})\.mp4")
SEGMENT_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}")
DEVICE_NAME_RE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)    # Windows opens these as devices, whatever the folder
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".json": "application/json", ".map": "application/json", ".svg": "image/svg+xml",
                 ".png": "image/png", ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8"}
CSP = ("default-src 'self'; img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org; media-src 'self' blob:; "
       "style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
GET_ROUTES = ("", "index.html", "spike.html", "compare", "api/library", "api/recordings")
SELFTEST_DIR = "selftest"                                       # web/selftest: the developer test pages, served only by a server started in self-test mode


class RangeNotSatisfiable(Exception):
    pass


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The one byte range asked for, as (first, last) inclusive; None = serve everything (no header, or a form we ignore, as the standard allows).
    Raises RangeNotSatisfiable when the range lies outside the file."""
    if not header:
        return None
    m = RANGE_RE.match(header.strip())
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None                                           # several ranges, other units, nonsense: ignore the header
    a, b = m.group(1), m.group(2)
    if a == "":                                               # suffix: the last n bytes
        n = int(b)
        if n == 0:
            raise RangeNotSatisfiable
        return (max(0, size - n), size - 1) if size else None
    first = int(a)
    last = size - 1 if b == "" else min(int(b), size - 1)
    if first >= size or (b != "" and int(b) < first):
        raise RangeNotSatisfiable
    return first, last


def static_path_ok(name: str) -> bool:
    """True only for a plain relative path of letters, digits, '_', '-' and '.' (no segment starting or ending with a dot, no Windows device names)."""
    if not name or len(name) > 200:
        return False
    for seg in name.split("/"):
        if not SEGMENT_RE.fullmatch(seg) or seg[0] == "." or seg[-1] == "." or DEVICE_NAME_RE.fullmatch(seg):
            return False
    return True


class RecordingUnavailable(Exception):
    """A recording could not be opened. The message is a plain sentence that is safe to show in the browser."""


def _scrub(text: str, entry) -> str:
    """Remove file paths and id-like strings from a message before it is shown in the browser."""
    for p in (entry.zip_path, os.path.dirname(entry.zip_path), entry.db_path):
        if p and len(p) > 3:
            text = text.replace(p, "the file")
    return UUID_RE.sub("<id>", text)[:300]


def _plain_message(exc: Exception, entry) -> str:
    if isinstance(exc, (zipmember.NotStreamable, mp4probe.Mp4Error)):          # their messages name members of the zip
        return "The video inside this recording cannot be played straight from the zip. Export it again as 'Timeseries Data + Scene Video'."
    if isinstance(exc, zipfile.BadZipFile):
        return "This zip file is damaged."
    if isinstance(exc, OSError):
        return "GazeWake could not read this recording. Is the drive still connected and the file still there?"
    mod = type(exc).__module__
    if mod.startswith("gazewake.") and type(exc).__name__.endswith("Error") and str(exc):
        return _scrub(str(exc), entry)
    return "GazeWake could not open this recording."


class _Slot:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = None
        self.store = None
        self.key: str | None = None                             # the file key of the recording's notes and shifts: None = not worked out yet, "" = it has none


def store_key_source(session) -> str:
    """What the annotation file of a recording is named after: `neon.store_key_source` if the session offers one (the recording id, or a fingerprint of
    the export when it has no id), else the recording id. Raises StoreError if neither says anything: the key of nothing would be one file for every
    such recording."""
    neon = getattr(session, "neon", None)
    for name in ("store_key_source", "recording_id"):
        value = getattr(neon, name, None)
        if isinstance(value, str) and value.strip():
            return value
    raise annotations.StoreError("GazeWake cannot tell this recording from others (the export carries no identifier), so it cannot keep notes for it.")


class Registry:
    """The recordings of this run: opens a session (and its annotation store) on first use and keeps it. One lock per recording makes the
    opening single-flight: eight requests at once open it once. Recordings that share an annotation file (two copies of one export in the data
    folder) share one AnnotationStore too; a store of ANOTHER GazeWake window on the same file is caught by the store's own file check."""

    def __init__(self, entries, factory, annotations_dir):
        self.entries = {e.rid: e for e in entries}
        self.factory = factory
        self.annotations_dir = annotations.check_folder(annotations_dir)
        self._slots = {rid: _Slot() for rid in self.entries}
        self._stores: dict[str, annotations.AnnotationStore] = {}
        self._stores_lock = threading.Lock()

    def session(self, rid: str, *, follow_shifts: bool = True):
        """The opened session of `rid` (opened now if it is not yet). Two library entries can be copies of one export and then share one alignment file:
        the session is first brought up to date with that file (a cheap look at its bytes), so that no answer is worked out with shifts that another entry
        has changed since. `follow_shifts=False` skips that look (the video route asks for a session many times a second and needs no shifts)."""
        slot = self._slots[rid]
        with slot.lock:
            if slot.session is None:
                entry = self.entries[rid]
                try:
                    slot.session = self.factory(entry)
                except Exception as e:
                    raise RecordingUnavailable(_plain_message(e, entry)) from e
            session = slot.session
        if follow_shifts:                                       # outside the slot's lock: the alignment lock is taken inside, and the two are never nested
            key = self._shift_key(slot)
            if key:
                alignment.follow_file(session, self.annotations_dir, key)
        return session

    def _shift_key(self, slot) -> str | None:
        """The key of the alignment file of an opened session; None when it cannot be shifted or has no identifier to name a file after."""
        session = slot.session
        if session is None or not hasattr(session, "set_offsets"):
            return None
        if slot.key is None:
            try:
                slot.key = annotations.store_key(store_key_source(session))
            except (annotations.StoreError, ValueError):
                slot.key = ""
        return slot.key or None

    def share_shifts(self, rid: str, doc: dict) -> int:
        """After a save through `rid`: every OTHER opened session of the same recording (the same alignment file) takes over `doc`, the file's content.
        Call with alignment.CHANGE_LOCK held. Returns how many sessions changed."""
        key = self._shift_key(self._slots[rid])
        changed = 0
        for other, slot in self._slots.items():
            if key and other != rid and self._shift_key(slot) == key:
                try:
                    changed += alignment.bring_up_to_date(slot.session, doc)
                except ValueError:                              # shifts this session cannot use: it keeps what it has (and says so when it is next used)
                    pass
        return changed

    def store(self, rid: str):
        session = self.session(rid)
        slot = self._slots[rid]
        with slot.lock:
            if slot.store is None:
                key = annotations.store_key(store_key_source(session))
                with self._stores_lock:
                    if key not in self._stores:
                        self._stores[key] = annotations.AnnotationStore(self.annotations_dir, key)
                    slot.store = self._stores[key]
            return slot.store


def default_session_factory(tz: str = DEFAULT_TZ, gpx_path: str | None = None, *, signals_tz: str | None = None, annotations_dir=None):
    """The factory the real program uses: it opens a library entry as a gazewake.session.Session, with the signals files of the entry (read in
    `signals_tz`, default `tz`, when their times carry no zone) and, when `annotations_dir` is given, with the time shifts saved for the recording
    (alignment_<key>.json there): a shifts file that cannot be used becomes a note, never a recording that does not open."""
    def factory(entry):
        from .session import Session                           # imported late: it brings in the whole data layer
        extra = {}
        if entry.signals:
            extra["signals"] = list(entry.signals)
            if signals_tz:
                extra["signals_tz"] = signals_tz
        session = Session.open(entry.zip_path, db_path=entry.db_path, gpx_path=gpx_path, tz=tz, label=entry.label, rid=entry.rid, **extra)    # the id of api/library is the one every URL uses
        if annotations_dir is not None:
            try:
                key = annotations.store_key(store_key_source(session))
            except (annotations.StoreError, ValueError):       # no identifier to name the file after: the annotation routes say so; no shifts are applied
                return session
            for note in alignment.apply_saved_shifts(session, annotations_dir, key):
                session.add_note(note)
        return session
    return factory


def allowed_hosts_and_origins(port: int) -> tuple[set[str], set[str]]:
    """The Host and Origin values of requests the page may send. A browser leaves the port out of both when it is the default port of http (80)."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        hosts |= {"127.0.0.1", "localhost"}
    return hosts, {f"http://{h}" for h in hosts}


class GazeWakeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False                                 # on Windows SO_REUSEADDR would let another program share (and steal) our port
    request_queue_size = 64

    def __init__(self, entries, port: int = 0, selftest: bool = False, *, session_factory=None, annotations_dir=None,
                 tz: str = DEFAULT_TZ, gpx_path: str | None = None, token: str | None = None, signals_tz: str | None = None):
        notes_folder = annotations_dir or annotations.default_folder()
        self.registry = Registry(entries, session_factory or default_session_factory(tz, gpx_path, signals_tz=signals_tz, annotations_dir=notes_folder), notes_folder)
        super().__init__(("127.0.0.1", port), Handler)
        self.token = token or secrets.token_urlsafe(18)
        self.allowed_hosts, self.allowed_origins = allowed_hosts_and_origins(self.server_address[1])
        self.selftest = selftest
        self.selftest_results: list[dict] = []
        self.selftest_event = threading.Event()
        self.on_selftest = None                                 # optional callback(result) for command-line drivers
        self.stats = {"video_requests": 0, "video_bytes_sent": 0}
        self._stats_lock = threading.Lock()

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)    # Windows: no other program may bind this port, even with REUSEADDR
        socketserver.TCPServer.server_bind(self)                # not HTTPServer's: it asks DNS for our host name, which can take seconds on some networks
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    def count(self, requests: int = 0, video_bytes: int = 0) -> None:
        with self._stats_lock:
            self.stats["video_requests"] += requests
            self.stats["video_bytes_sent"] += video_bytes

    def log(self, text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    def handle_error(self, request, client_address):
        """A browser that closes a connection (every seek does) is normal, not an error to print; real bugs still show their traceback."""
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/t/{self.token}/"

    def start_in_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.serve_forever, name="gazewake-server", daemon=True)
        t.start()
        return t


class Handler(BaseHTTPRequestHandler):
    server_version = "GazeWake"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60                                                # a client that stops talking does not keep a thread for ever
    _headers_sent = False
    _body_done = True

    # ---- plumbing
    def log_message(self, fmt, *args):                          # silent: a log line would contain the secret path
        pass

    def send_error(self, code, message=None, explain=None):    # errors found by http.server itself (bad request line, too long, ...): plain JSON too
        self.close_connection = True
        if self.request_version == "HTTP/0.9":              # Python 3.11 keeps this default after a request line it could not read, and then sends a bare body without a status line
            self.request_version = "HTTP/1.1"
        self._error(code, self.command == "HEAD", headers={"Connection": "close"})
        self._linger()

    def _linger(self):
        """After an error answer to a request whose rest we did not read: send our end-of-answer, then let the client finish sending (bounded in
        size and time) before the connection is closed. Closing with unread data makes Windows reset the connection, and the client then loses the answer."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(1.0)
            deadline, left = time.monotonic() + 3.0, 2_000_000
            while left > 0 and time.monotonic() < deadline:
                data = self.connection.recv(65536)
                if not data:
                    break
                left -= len(data)
        except OSError:
            pass

    def __getattr__(self, name):                                # any other HTTP method (DELETE, OPTIONS, PATCH, ...) is answered by _handle with 405
        if name.startswith("do_"):
            return lambda: self._handle(name[3:])
        raise AttributeError(name)

    def _send(self, status: int, body: bytes = b"", ctype: str = "text/plain; charset=utf-8", extra: dict | None = None, head_only: bool = False,
              *, app_page: bool = False):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers("origin" if app_page else "no-referrer")
        if ctype.startswith(("text/html", "image/svg")):
            self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self._headers_sent = True
        if body and not head_only:
            self.wfile.write(body)

    def _security_headers(self, referrer: str) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", referrer)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def _json(self, obj, head_only: bool = False):
        try:
            body = json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except ValueError:
            raise HttpError(500, "GazeWake produced a value that cannot be shown for this recording.") from None
        self._send(200, body, "application/json", head_only=head_only)

    def _error(self, status: int, head_only: bool = False, message: str | None = None, headers: dict | None = None, fields: dict | None = None):
        text = message or MESSAGES.get(status) or HTTPStatus(status).phrase
        body = json.dumps({"error": text, **(fields or {})}, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json", headers, head_only)

    # ---- routing
    def _refuse(self, status: int) -> None:
        """Answer an error found before the request was looked at. A write (PUT / POST) may have a body we did not read: close the connection
        after the answer, or that body would be taken for the next request."""
        write = self.command in ("PUT", "POST")
        self._error(status, self.command == "HEAD", headers={"Connection": "close"} if write else None)
        if write:
            self._linger()

    def _resolve(self):
        """(rest of the path after the token prefix) or None after having answered with an error."""
        if self.headers.get("Host", "").lower() not in self.server.allowed_hosts:
            self._refuse(403)
            return None
        try:
            path = urllib.parse.urlsplit(self.path).path
        except ValueError:
            self._refuse(400)
            return None
        parts = path.split("/", 3)                              # ['', 't', token, rest]
        token = self.server.token.encode()
        if len(parts) < 3 or parts[0] != "" or parts[1] != "t" or not secrets.compare_digest(parts[2].encode("utf-8", "surrogateescape"), token):
            self._refuse(404)
            return None
        if len(parts) == 3:                                     # /t/<token> without the closing slash: relative links would break
            if self.command in ("GET", "HEAD"):
                self._send(307, b"", extra={"Location": f"/t/{self.server.token}/"})
            else:
                self._refuse(404)
            return None
        return urllib.parse.unquote(parts[3])

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_PUT(self):
        self._handle("PUT")

    def do_POST(self):
        self._handle("POST")

    def _methods_for(self, rest: str) -> tuple[str, ...]:
        if rest == "api/selftest":                              # GET only says "yes, this server was started in self-test mode" (the e2e page asks first)
            return ("GET", "POST") if self.server.selftest else ()
        m = REC_RE.fullmatch(rest)
        if m and m.group(2) == "annotations":
            return ("GET", "HEAD", "PUT")
        if m or VIDEO_RE.fullmatch(rest) or rest in GET_ROUTES or rest.startswith("static/"):
            return ("GET", "HEAD")
        return ()                                               # (routes of feature modules are looked up in _handle: see routes.py)

    def _handle(self, method: str):
        self._headers_sent = False
        self._body_done = method not in ("PUT", "POST")
        try:
            rest = self._resolve()
            if rest is None:
                return
            allowed = self._methods_for(rest)
            if not allowed:                                     # not a built-in route: a feature module may answer it (routes.py)
                extra = routes.methods_for(rest)
                if not extra:
                    raise HttpError(404)
                if method not in extra:
                    raise HttpError(405, headers={"Allow": ", ".join(extra)})
                return self._extra(method, rest)
            if method not in allowed:
                raise HttpError(405, headers={"Allow": ", ".join(allowed)})
            if method in ("GET", "HEAD"):
                self._get(rest, method == "HEAD")
            elif method == "PUT":
                self._put(rest)
            else:
                self._post()
        except HttpError as e:
            headers = dict(e.headers)
            if method in ("PUT", "POST"):
                headers["Connection"] = "close"                 # the body may be unread; do not read it as the next request
            self._error(e.status, method == "HEAD", e.message, headers, e.fields)
            if not self._body_done:
                self._linger()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as e:
            self.close_connection = True
            self.server.log(f"GazeWake: a request failed ({type(e).__name__}). Set GAZEWAKE_DEBUG=1 and try again to see the details.")
            if os.environ.get("GAZEWAKE_DEBUG"):
                traceback.print_exc()
            if not self._headers_sent:
                self._error(500, method == "HEAD", headers={"Connection": "close"})
                if not self._body_done:
                    self._linger()

    def _extra(self, method: str, rest: str):
        response = routes.dispatch(self, method, rest)
        if response is None:
            raise HttpError(404)
        if method in ("PUT", "POST") and not self._body_done:   # the handler did not read the body: do not take it for the next request
            response.headers = {**response.headers, "Connection": "close"}
        self._send(response.status, response.body, response.ctype, response.headers, head_only=(method == "HEAD"))
        if method in ("PUT", "POST") and not self._body_done:
            self._linger()

    # ---- recordings
    def _session(self, rid: str, follow_shifts: bool = True):
        registry = self.server.registry
        if rid not in registry.entries:
            raise HttpError(404)
        try:
            return registry.session(rid, follow_shifts=follow_shifts)
        except RecordingUnavailable as e:
            cause = e.__cause__                                 # the kind of problem (never its text: that may hold a path) helps whoever looks at this window
            self.server.log(f'GazeWake: the recording "{registry.entries[rid].label}" could not be opened ({type(cause).__name__}): {e}')
            if os.environ.get("GAZEWAKE_DEBUG"):
                traceback.print_exception(cause)
            raise HttpError(500, str(e)) from None

    def _store(self, rid: str, look_again: bool = True):
        session = self._session(rid)
        try:
            store = self.server.registry.store(rid)
            if look_again:
                store.refresh()                                 # another window may have saved since: what is answered is the newest version
            return session, store
        except annotations.StoreError as e:
            raise HttpError(500, str(e)) from None

    # ---- GET / HEAD
    def _get(self, rest: str, head_only: bool):
        if rest in ("", "index.html"):
            return self._static("index.html", head_only)
        if rest == "spike.html":                                # the technical check page (tools/selftest_video.py)
            return self._static("spike.html", head_only)
        if rest == "compare":                                   # the page that compares the walks (docs/FEATURES_SPEC.md)
            return self._static("compare.html", head_only)
        if rest == "api/selftest":
            return self._send(204, head_only=head_only)
        if rest.startswith("static/"):
            name = rest[len("static/"):].lower()                # NTFS ignores letter case, so the names below are compared in lower case
            if name in ("index.html", "compare.html"):          # the app pages have exactly one address (its own referrer policy depends on that)
                raise HttpError(404)
            if name.startswith(SELFTEST_DIR + "/") and not self.server.selftest:   # the developer test pages act on the real recording (the alignment one rewrites the saved shifts)
                raise HttpError(404)
            if _features.static_off(name, routes.FEATURES):    # the files of an optional feature that is switched off are not there (checked again on the file that is found, below)
                raise HttpError(404)
            return self._static(rest[len("static/"):], head_only)
        registry = self.server.registry
        if rest == "api/library":
            return self._json([{"rid": e.rid, "label": e.label, "has_db": e.db_path is not None} for e in registry.entries.values()], head_only)
        if rest == "api/recordings":                            # older form of api/library, still used by the technical check page
            return self._json([{"id": e.rid, "label": e.label} for e in registry.entries.values()], head_only)
        m = REC_RE.fullmatch(rest)
        if m:
            return self._recording_data(m.group(1), m.group(2), head_only)
        m = VIDEO_RE.fullmatch(rest)
        if m:
            return self._video(self._session(m.group(1), follow_shifts=False).video, head_only)
        raise HttpError(404)

    def _recording_data(self, rid: str, what: str, head_only: bool):
        if what in ("session", "annotations", "export/annotations.csv", "export/table.csv"):
            session, store = self._store(rid)
        else:
            session, store = self._session(rid), None
        if what == "session":
            d = dict(session.describe())
            d["annotations"] = {"revision": store.current_revision()}
            d["features"] = sorted(routes.FEATURES)             # which optional features are installed (the page shows their buttons)
            if store.load_note:
                d["notes"] = list(d.get("notes") or []) + [store.load_note]
            return self._json(d, head_only)
        if what == "world":
            return self._json(session.world_json(), head_only)
        if what == "tracks":
            return self._json(session.tracks_json(), head_only)
        if what == "lanes":
            return self._json(session.lanes_json(), head_only)
        if what == "route":
            return self._json(session.route_json(), head_only)
        if what == "gaze.bin":
            return self._send(200, session.gaze_bin()[1], "application/octet-stream", head_only=head_only)
        if what == "meta":                                      # numbers about the video for the technical check page
            return self._json({"video": {"bytes": session.video.size, **session.neon.video_info}}, head_only)
        if what == "annotations":
            return self._json(store.document(), head_only)
        if what == "export/annotations.csv":
            try:
                data = store.to_csv(session.tz, session.neon.start_ns)
            except ValueError as e:
                raise HttpError(500, str(e)) from None
            return self._send(200, data, "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="gazewake_annotations.csv"'}, head_only)
        return self._send(200, session.table_csv(store.items()), "text/csv; charset=utf-8",
                          {"Content-Disposition": 'attachment; filename="gazewake_table.csv"'}, head_only)

    # ---- PUT / POST
    def _check_json_request(self):
        origins = self.headers.get_all("Origin") or []
        if len(origins) > 1 or (origins and origins[0] not in self.server.allowed_origins):
            raise HttpError(403, "This request came from another web page and was refused.")
        if self.headers.get_content_type() != "application/json" or self.headers.get_content_charset() not in (None, "utf-8"):
            raise HttpError(415)

    def _read_json_body(self):
        if "Transfer-Encoding" in self.headers:
            raise HttpError(411)
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1:
            raise HttpError(411 if not lengths else 400)
        if not re.fullmatch(r"[0-9]{1,9}", lengths[0].strip()):
            raise HttpError(400)
        n = int(lengths[0])
        if n > MAX_BODY:
            raise HttpError(413)
        if n == 0:
            self._body_done = True
            raise HttpError(400, "The request has no content.")
        data = self.rfile.read(n)
        self._body_done = True
        if len(data) != n:
            raise HttpError(400, "The request ended too early.")
        try:
            return annotations.loads_strict(data.decode("utf-8"))
        except (ValueError, RecursionError):
            raise HttpError(400, "The data is not valid JSON.") from None

    def _put(self, rest: str):
        rid = REC_RE.fullmatch(rest).group(1)                   # _methods_for allowed PUT, so this is api/rec/<rid>/annotations
        if rid not in self.server.registry.entries:
            raise HttpError(404)
        self._check_json_request()
        doc = self._read_json_body()
        if not (isinstance(doc, dict) and "revision" in doc and "items" in doc):
            raise HttpError(400, "The request needs a 'revision' (a number or null) and a list of 'items'.")
        _, store = self._store(rid, look_again=False)           # replace() looks at the file itself and refuses a save that is based on an older version
        try:
            revision = store.replace(doc["items"], doc["revision"])
        except annotations.Conflict as c:
            raise HttpError(409, "The annotations were changed somewhere else. Reload to see the newest version.", fields={"revision": c.revision}) from None
        except ValueError as e:
            raise HttpError(400, str(e)) from None
        except annotations.StoreError as e:
            raise HttpError(500, str(e)) from None
        self._json({"revision": revision})

    def _post(self):                                            # only api/selftest gets here (see _methods_for)
        self._check_json_request()
        result = self._read_json_body()
        self.server.selftest_results.append(result)
        if self.server.on_selftest:
            self.server.on_selftest(result)
        self.server.selftest_event.set()
        self._send(204)

    # ---- content
    def _static(self, name: str, head_only: bool):
        ctype = CONTENT_TYPES.get(os.path.splitext(name)[1].lower())
        if ctype is None or not static_path_ok(name):          # decided from the name alone: nothing on disk is touched for a refused name
            raise HttpError(404)
        web = WEB_DIR.resolve()
        try:
            p = (web / name).resolve(strict=True)
            if not p.is_file() or not p.is_relative_to(web):
                raise HttpError(404)
            if p.is_relative_to(web / SELFTEST_DIR) and not self.server.selftest:       # (the same rule as in _get, on the file that was really found)
                raise HttpError(404)
            if _features.static_off(p.relative_to(web).as_posix(), routes.FEATURES):    # (so is this one: the letter case or a short name in the address cannot get round it)
                raise HttpError(404)
            data = p.read_bytes()
        except OSError:
            raise HttpError(404) from None
        self._send(200, data, ctype, head_only=head_only, app_page=(name in ("index.html", "compare.html")))

    def _video(self, member: zipmember.StoredMember, head_only: bool):
        size = member.size
        try:
            rng = parse_range(self.headers.get("Range"), size)
        except RangeNotSatisfiable:
            return self._error(416, head_only, headers={"Content-Range": f"bytes */{size}"})
        first, last = rng if rng else (0, size - 1)
        length = last - first + 1 if size else 0
        f = None
        if length and not head_only:
            try:
                f = open(member.zip_path, "rb")                 # opened before the headers go out: a missing file can still be answered with an error
            except OSError:
                raise HttpError(500, "GazeWake could not read this recording. Is the drive still connected and the file still there?") from None
        sent = 0
        try:
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if rng:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self._security_headers("no-referrer")
            self.end_headers()
            self._headers_sent = True
            if f is None:
                return
            f.seek(member.offset + first)
            left = length
            while left > 0:
                block = f.read(min(CHUNK, left))
                if not block:
                    break
                self.wfile.write(block)
                sent += len(block)
                left -= len(block)
            if left:
                self.close_connection = True                    # the file is shorter than the zip index said: do not leave the client waiting
        except (ConnectionError, OSError):                      # the browser closed the connection (a seek): normal, nothing to report
            self.close_connection = True
        finally:
            if f is not None:
                f.close()
                self.server.count(1, sent)


def serve(zip_paths: list[str], port: int = 0, selftest: bool = False, **options) -> GazeWakeServer:
    """A server for the given zip files (no look inside them; the session factory does that). `options` go to GazeWakeServer."""
    entries = [library.make_entry(p, label=f"Recording {i + 1}") for i, p in enumerate(zip_paths)]
    return GazeWakeServer(entries, port=port, selftest=selftest, **options)

from . import features as _features  # noqa: E402  (registers the routes of the feature modules; see routes.py)
_features.load()
