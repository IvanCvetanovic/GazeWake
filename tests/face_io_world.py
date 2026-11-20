"""A made-up world for the tests of the face add-on's files and routes ("face": gazewake/face_io.py and gazewake/api_face.py). Nothing here is real: the recordings are written by
tests/synthetic.py, the tables by tests/face_oracle.py (a generator of tables in the style of the action-unit tables of OpenFace, with a CANARY number in every column of positions), and every
folder lives in a throw-away folder of the test that made it. The "recordings that a program has to read" are random bytes with a .mp4 name: no picture, no face, no video of anybody.

  World       one recording (a made-up export zip) with a folder `face_camera` next to it, a home folder and a notes folder
  Srv         a real GazeWake server over the entries of some worlds, in this process, on loopback; every body it answered is kept, so that a test can look for what must never be in one
  FakeEngineJob / fake_starter   the job object a runner returns (face_io.Jobs documents the interface) and a starter that makes one, with events instead of sleeps
  engine_folder   a made-up program: <home>/face_engines/<name>/engine.json and a script file that the command names
Nothing here has a sleep or a clock. Run through the other test files; it has no tests of its own.
"""
import contextlib
import http.client
import json
import os
import random
import socket
import struct
import sys
import threading
import time
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import face_oracle as O  # noqa: E402
import synthetic  # noqa: E402
from gazewake import api_face, face, face_io, library, server, zipmember  # noqa: E402

CANARY_STEM = "CanaryFaceNotes"                      # the stem of the name of every face file: it must reach no answer, note, file of numbers or console line
CANARY_ENGINE = "CanaryEngineFolderQz"               # the name of the folder of a made-up program: the same
EXPORT_SECONDS = 20
GIVEN = "2026-11-17T10:00:00Z"
REFERENCE = "Form 12"


def table_text(kind: str = "ramp", seed: int = 3, n: int = 60, *, n_r: int = 2, n_c: int = 1, strength=(1, 12), presence=(12,), **kw) -> str:
    """A table in the style of the usual action-unit tables: the AUs 1 and 12 as strengths, AU 12 as present-or-not, every column of positions filled with the canary number."""
    rows = O.signal_rows(kind, seed, n, n_r=len(strength), n_c=len(presence))
    return O.openface_csv(rows, strength, presence, **kw)


class World:
    """<base>/<name>/rec/export.zip, <base>/<name>/rec/face_camera/<files>, <base>/<name>/home and <base>/<name>/notes. `files` is {file name: bytes or text}; None means one table."""

    def __init__(self, base: Path, name: str, files: dict | None = None, *, with_folder: bool = True, seconds: int = EXPORT_SECONDS, label: str = "Recording 1", seed: int = 1,
                 video_bytes: bytes | None = None, faults: tuple = ()):
        self.base = Path(base) / ("WorldFq_" + name)                  # a distinctive name: it must be found in no answer
        self.rec = self.base / "rec"
        self.home = self.base / "home"
        self.notes = self.base / "notes"
        self.rec.mkdir(parents=True)
        self.home.mkdir()
        self.info = synthetic.build_export_zip(self.rec / "export.zip", seconds=seconds, fps=15, deflate=False, seed=seed, video_bytes=video_bytes, faults=faults)
        self.start_ns = self.info["start_ns"]
        self.face = self.rec / face.FACE_FOLDER
        if with_folder:
            self.face.mkdir()
            for fname, data in (files if files is not None else {CANARY_STEM + ".csv": table_text()}).items():
                self.put(fname, data)
        self.entry = library.make_entry(self.rec / "export.zip", label=label)
        self.rid = self.entry.rid

    def put(self, name: str, data) -> Path:
        path = self.face / name
        self.face.mkdir(exist_ok=True)
        if isinstance(data, str):
            path.write_bytes(data.encode("utf-8"))
        else:
            path.write_bytes(data)
        return path

    def first(self) -> Path:
        return sorted(p for p in self.face.iterdir() if p.suffix.lower() in (".csv", ".mp4"))[0]

    def scene_video(self) -> bytes:
        """The bytes of the scene video inside the export (a byte-identical copy of it is what the exclusion must find)."""
        zp = str(self.rec / "export.zip")
        with zipfile.ZipFile(zp) as zf:                                                          # (the member the player takes: a junk member of a Mac repack does not count)
            name = next(n for n in zf.namelist() if n.lower().endswith(".mp4") and not library.is_archive_junk(n))
        member = zipmember.locate_stored(zp, name)
        return zipmember.read_range(member, 0, member.size)

    def tree(self) -> list:
        return sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*"))

    def secrets(self) -> list[str]:
        """What no answer may hold: the stem of the file name, the id of the recording (and of the export), the temp folder's own name, the name of the zip, the name of a program's folder."""
        return [CANARY_STEM, CANARY_STEM.lower(), CANARY_ENGINE, CANARY_ENGINE.lower(), self.rid, self.base.parent.name, self.base.name, "export.zip", *self.info["secrets"]]


def program_text(name: str = "Made-up program", version: str = "1.0", licence: str = "Made-up licence", licence_class: str = "permissive", **more) -> dict:
    """The description of a made-up program (an engine.json): the command runs {python} on a script of the folder, with the recording as {video}."""
    out = {"protocol": 1, "name": name, "version": version, "licence": licence, "licence_class": licence_class, "kind": "action_units", "scale": [0, 5], "output": "jsonl",
           "command": ["{python}", "run.py", "--video", "{video}"], "idle_s": 30, "timeout_s": 600}
    out.update(more)
    return out


def engine_folder(home: Path, folder: str = CANARY_ENGINE, manifest: dict | None = None, *, script: bytes | None = b"print('made up')\n") -> Path:
    """<home>/face_engines/<folder>/engine.json and run.py (the file the command names). Returns the folder."""
    path = Path(home) / face_io.ENGINES_FOLDER / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / face_io.ENGINE_FILE).write_text(json.dumps(program_text() if manifest is None else manifest), encoding="utf-8")
    if script is not None:
        (path / "run.py").write_bytes(script)
    return path


class FakeEngineJob:
    """What a runner returns. `result` is the BinnedResult it will give (or a FaceError to raise); `release` is the event that lets it end; `says` the program's own words. Cancel ends it at once."""

    def __init__(self, result=None, *, release: threading.Event | None = None, says: str | None = None, error: Exception | None = None):
        self._result, self._error, self._says = result, error, says
        self.release = release or threading.Event()
        self.cancelled = threading.Event()
        self.ended = threading.Event()
        self.fraction = 0.0
        self.waits = 0

    def progress(self) -> float:
        return self.fraction

    def cancel(self) -> None:
        self.cancelled.set()
        self.ended.set()

    def wait(self, timeout=None) -> bool:
        self.waits += 1
        if self.cancelled.is_set():
            return True
        if self.release.wait(timeout if timeout is not None else 30):
            self.ended.set()
        return self.ended.is_set()

    def result(self):
        if self._error is not None:
            raise self._error
        if self.cancelled.is_set():
            raise face.FaceError("engine_error")
        return self._result

    def message(self):
        return self._says


class Starter:
    """The `starter` of a test: records the requests it was given and hands out FakeEngineJobs made by `make(request)`."""

    def __init__(self, make=None):
        self.make = make
        self.requests = []
        self.jobs = []

    def __call__(self, request):
        self.requests.append(request)
        job = self.make(request) if self.make is not None else FakeEngineJob(self.default_result(), release=_SET)
        self.jobs.append(job)
        return job

    @staticmethod
    def default_result():
        permit = None
        return parse_table(table_text(), permit)


_SET = threading.Event()
_SET.set()


def parse_table(text: str, permit=None):
    """The BinnedResult of a table text, read with a live permit of a throw-away gate (a result a fake program can hand back)."""
    gate, p, _b, _r = O.live_permit(face)
    return face.parse_face_csv(text, p)


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)

    def text(self):
        return self.body.decode("utf-8")


class Opener:
    """opener(path, "rb") for api_face.configure(opener=...): opens the real file and counts the opens and the bytes that are read from it."""

    def __init__(self):
        self.opened = 0
        self.closed = 0
        self.bytes_read = 0
        self.paths = []
        self.handles: list = []
        self._lock = threading.Lock()

    def __call__(self, path, mode="rb"):
        handle = _CountingFile(open(path, mode), self)
        with self._lock:
            self.opened += 1
            self.paths.append(str(path))
            self.handles.append(handle)
        return handle

    def add(self, n):
        with self._lock:
            self.bytes_read += n

    def closed_one(self):
        with self._lock:
            self.closed += 1

    def close_all(self):
        for handle in self.handles:
            with contextlib.suppress(Exception):
                handle._f.close()
        self.handles.clear()


class _CountingFile:
    def __init__(self, f, opener: Opener):
        self._f, self._opener = f, opener

    def read(self, n=-1):
        data = self._f.read(n)
        self._opener.add(len(data))
        return data

    def __getattr__(self, name):
        return getattr(self._f, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        if not self._f.closed:
            self._opener.closed_one()
        self._f.close()


class Srv:
    """A real server over the entries of `worlds`, in this process. `settings` go to api_face.configure(). Every answer is kept in `seen` (method, address, status, body); `lines` holds what the
    server wrote to its console."""

    def __init__(self, case, worlds, *, module=None, extra_entries=(), **settings):
        self.worlds = list(worlds) if isinstance(worlds, (list, tuple)) else [worlds]
        self.mod = module or api_face
        self.mod.configure(**settings)
        self.env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(self.worlds[0].home)})
        self.env.start()
        self.srv = server.GazeWakeServer([w.entry for w in self.worlds] + list(extra_entries), annotations_dir=self.worlds[0].notes)
        self.srv.start_in_thread()
        self.port, self.prefix = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"
        self.seen: list[tuple] = []
        self.lines: list[str] = []
        self.srv.log = self.lines.append
        self.closed = False
        case.addCleanup(self.close)

    @property
    def rid(self) -> str:
        return self.worlds[0].rid

    @property
    def session(self):
        return self.srv.registry.session(self.rid)

    def rel(self, tail: str = "", rid: str | None = None) -> str:
        return f"api/rec/{rid or self.rid}/face{tail}"

    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        for attempt in range(4):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
            try:
                c.connect()
                c.sock.settimeout(120)
                break
            except OSError:
                c.close()
                if attempt == 3:
                    raise
                time.sleep(1.0 + attempt)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.prefix + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        try:
            c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except (OSError, AttributeError):
            pass
        c.close()
        self.seen.append((method, rel, out.status, data))
        return out

    def get(self, tail: str = "", rid: str | None = None) -> Reply:
        return self.call("GET", self.rel(tail, rid))

    def api(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def post(self, tail: str, obj=None, *, raw=None, headers=None, rid: str | None = None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps({} if obj is None else obj, separators=(",", ":"))
        return self.call("POST", self.rel(tail, rid), body=body, headers=h)

    def status(self, rid: str | None = None) -> dict:
        r = self.get("", rid)
        assert r.status == 200, r.body
        return r.json()

    def confirm(self, rid: str | None = None, **change) -> Reply:
        """The confirmation the page sends: the version of the text, the mark of the file (or of the file and program), the reference and the box."""
        doc = self.status(rid)
        body = {"version": doc["confirmation"]["version"], "mark": doc["file"]["mark"], "engine": None, "reference": REFERENCE, "licence_checked": False}
        body.update(change)
        return self.post("/confirm", body, rid=rid)

    def finish(self, timeout: float = 120.0) -> None:
        """Wait (on the event of the job, not by sleeping) until the running job has ended."""
        assert self.mod.current().jobs.join(timeout), "the reading did not end"

    def leaks(self, secrets) -> list[str]:
        found = []
        for method, rel, status, body in self.seen:
            text = body.decode("utf-8", "replace")
            for s in secrets:
                if s and s in text:
                    found.append(f"{method} {rel} ({status}) holds {s!r}")
        for line in self.lines:
            for s in secrets:
                if s and s in line:
                    found.append(f"console line holds {s!r}")
        return found

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            self.env.stop()
            self.mod.close_all()
            self.mod.configure()


def seeded(seed: int) -> random.Random:
    return random.Random(seed)
