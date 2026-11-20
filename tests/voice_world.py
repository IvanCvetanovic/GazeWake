"""A made-up world for the tests of the sound-estimate add-on ("voice"): its routes, its job and its dormancy. Nothing here is real: the recordings are written by
tests/synthetic.py, the sound files by tests/wav_builder.py (tones, a buzz, seeded noise), and every folder lives in a throw-away folder of the test that made it.

  World       one recording (a made-up export zip) with a folder `voice` next to it, a home folder and a notes folder
  Srv         a real GazeWake server over the entries of some worlds, in this process, on loopback; every body it answered is kept, so that a test can look for what must never be in one
  Counters    the instrument of the gate: the frames the reader decoded (voice_wav.decode_hook), the engines made, the calls of their analyse(), the bytes read through the opener
  Opener      an `opener(path, "rb")` that counts what it opens and how many bytes are read from it
Nothing here has a sleep or a clock. Run through the other test files; it has no tests of its own.
"""
import contextlib
import hashlib
import http.client
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
import wav_builder as wb  # noqa: E402
from gazewake import api_voice, library, routes, server, voice_wav  # noqa: E402

CANARY_STEM = "CanaryWalkNotes"                       # the stem of the name of every sound file: it must reach no answer, note, file of numbers or console line
RATE = 16000
EXPORT_SECONDS = 20


def tone_wav(seconds: float = 10.0, *, rate: int = RATE, freq: float = 220.0, amp: float = 0.3, lead_s: float = 2.0, tail_s: float = 2.0, **kw) -> bytes:
    """A made-up sound file: `lead_s` of silence, a steady tone, `tail_s` of silence (the tone fills what is left of `seconds`)."""
    middle = max(0.0, seconds - lead_s - tail_s)
    sig = wb.concat(wb.silence(lead_s, rate), wb.sine(freq, amp, middle, rate), wb.silence(tail_s, rate))
    return wb.build_wav(sig, rate=rate, **kw)


def other_wav(seconds: float = 10.0, **kw) -> bytes:
    """A different file of the same length and format as tone_wav (another pitch), for the tests that replace the file."""
    return tone_wav(seconds, freq=300.0, **kw)


class World:
    """<base>/<name>/rec/export.zip, <base>/<name>/rec/voice/<files>, <base>/<name>/home and <base>/<name>/notes. `wavs` is {file name: bytes}; None means one file made of tone_wav()."""

    def __init__(self, base: Path, name: str, wavs: dict | None = None, *, with_voice_folder: bool = True, seconds: int = EXPORT_SECONDS, label: str = "Recording 1"):
        self.base = Path(base) / ("WorldQz_" + name)                  # a distinctive name: it must be found in no answer
        self.rec = self.base / "rec"
        self.home = self.base / "home"
        self.notes = self.base / "notes"
        self.rec.mkdir(parents=True)
        self.home.mkdir()
        self.info = synthetic.build_export_zip(self.rec / "export.zip", seconds=seconds, fps=15, deflate=False)
        self.start_ns = self.info["start_ns"]
        self.voice = self.rec / "voice"
        if with_voice_folder:
            self.voice.mkdir()
            for fname, data in (wavs if wavs is not None else {CANARY_STEM + ".wav": tone_wav()}).items():
                (self.voice / fname).write_bytes(data)
        self.entry = library.make_entry(self.rec / "export.zip", label=label)
        self.rid = self.entry.rid

    def first_wav(self) -> Path:
        return sorted(p for p in self.voice.iterdir() if p.suffix.lower() == ".wav")[0]

    def replace_wav(self, data: bytes, name: str | None = None) -> None:
        """Write another file in place of the one that is there (nothing may hold it open: Windows refuses a write to an open file only for a replace, and this one overwrites)."""
        (self.voice / name if name else self.first_wav()).write_bytes(data)

    def tree(self) -> list:
        return sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*"))

    def secrets(self) -> list[str]:
        """What no answer may hold: the stem of the file name, the id of the recording (and of the export), the temp folder's own name, the name of the zip."""
        return [CANARY_STEM, CANARY_STEM.lower(), self.rid, self.base.parent.name, self.base.name, "export.zip", *self.info["secrets"]]


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)

    def text(self):
        return self.body.decode("utf-8")


class Counters:
    """The instruments of the gate. `decoded` counts the blocks the reader decoded and `frames` their frames (voice_wav.decode_hook); `engines` is a factory (made engines, calls of analyse());
    `opener` counts the files opened and the bytes read. install() sets the hook of the reader; the case's cleanup puts it back."""

    def __init__(self, make=None):
        self.decoded = 0
        self.frames = 0
        self.made = 0
        self.calls = 0
        self.make = make
        self.opener = Opener()
        self._lock = threading.Lock()

    def install(self, case) -> "Counters":
        previous = voice_wav.decode_hook
        voice_wav.decode_hook = self.on_decode
        case.addCleanup(setattr, voice_wav, "decode_hook", previous)
        return self

    def on_decode(self, frames: int) -> None:
        with self._lock:
            self.decoded += 1
            self.frames += frames

    def engine_factory(self):
        from gazewake import voice_engine
        self.made += 1
        return _Counted(self.make() if self.make is not None else voice_engine.BaselineEngine(), self)

    def snapshot(self) -> dict:
        return {"decoded": self.decoded, "frames": self.frames, "made": self.made, "calls": self.calls}

    def nothing_happened(self) -> dict:
        return {"decoded": 0, "frames": 0, "made": 0, "calls": 0}


class _Counted:
    """An engine that counts its calls and hands everything to the engine it wraps (name, label and eta_s included)."""

    def __init__(self, inner, counters: Counters):
        self._inner, self._counters = inner, counters
        self.name, self.label = inner.name, inner.label

    @property
    def eta_s(self):
        return getattr(self._inner, "eta_s", None)

    def analyse(self, audio, request, progress):
        with self._counters._lock:
            self._counters.calls += 1
        return self._inner.analyse(audio, request, progress)


class _CountingFile:
    def __init__(self, f, opener: "Opener"):
        self._f, self._opener = f, opener

    def read(self, n=-1):
        data = self._f.read(n)
        self._opener.add(len(data))
        return data

    def readinto(self, b):
        n = self._f.readinto(b)
        self._opener.add(n or 0)
        return n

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


class Opener:
    """opener(path, "rb") for api_voice.configure(opener=...): opens the real file and counts the opens and the bytes that are read from it."""

    def __init__(self):
        self.opened = 0
        self.closed = 0
        self.bytes_read = 0
        self.handles: list = []
        self._lock = threading.Lock()

    def close_all(self) -> None:
        """Close whatever this opener opened and nobody closed (a test that judges a fault that leaves a file open must not leave it open itself)."""
        for handle in self.handles:
            with contextlib.suppress(Exception):
                handle._f.close()
        self.handles.clear()

    def add(self, n: int) -> None:
        with self._lock:
            self.bytes_read += n

    def closed_one(self) -> None:
        with self._lock:
            self.closed += 1

    def __call__(self, path, mode="rb"):
        handle = _CountingFile(open(path, mode), self)
        with self._lock:
            self.opened += 1
            self.handles.append(handle)
        return handle


class Srv:
    """A real server over the entries of `worlds`, in this process. `settings` go to api_voice.configure() (engine_factory, opener, gate_hook, threaded, max_results). Every answer is kept in
    `seen` (method, address, status, body); `lines` holds what the server wrote to its console."""

    def __init__(self, case, worlds, *, module=None, extra_entries=(), **settings):
        self.worlds = list(worlds) if isinstance(worlds, (list, tuple)) else [worlds]
        self.mod = module or api_voice                 # the module that is judged: the real api_voice or a copy with a deliberate fault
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

    def rel(self, tail: str = "", rid: str | None = None) -> str:
        return f"api/rec/{rid or self.rid}/voice{tail}"

    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        for attempt in range(4):                       # a connection that cannot even be made has sent nothing: trying again is safe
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
        try:                                           # close with a reset, so that the port does not wait in TIME_WAIT
            c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except (OSError, AttributeError):
            pass
        c.close()
        self.seen.append((method, rel, out.status, data))
        return out

    def get(self, tail: str = "", rid: str | None = None) -> Reply:
        return self.call("GET", self.rel(tail, rid))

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
        """The confirmation the page sends: the version of the text and the mark of the file from the status."""
        doc = self.status(rid)
        body = {"version": doc["confirmation"]["version"], "mark": doc["file"]["mark"], **change}
        return self.post("/confirm", body, rid=rid)

    def finish(self, timeout: float = 120.0) -> None:
        """Wait (on the event of the job, not by sleeping) until the running job has ended."""
        assert self.mod.current().jobs.join(timeout), "the analysis did not end"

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
            self.mod.configure()                         # the settings of the next test are the program's own again


def make_link(link: Path, target: Path) -> bool:
    """A folder link `link` to the folder `target`, made inside a test folder: a junction on Windows (no privilege needed), else a symbolic link. False when this PC will not make one."""
    import subprocess
    try:
        if os.name == "nt":
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
            return done.returncode == 0 and Path(link).exists()
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError, subprocess.SubprocessError):
        return False


_CAN_LINK: list = []


def can_link() -> bool:
    """Whether this PC makes a folder link for a test (asked once, in a throw-away folder)."""
    if not _CAN_LINK:
        with tempfile.TemporaryDirectory(prefix="gw_voice_link_", ignore_cleanup_errors=True) as d:
            target, link = Path(d) / "target", Path(d) / "link"
            target.mkdir()
            made = make_link(link, target)
            if made:
                try:
                    os.rmdir(link)                                                 # (a junction: removes the link only)
                except OSError:
                    pass
            _CAN_LINK.append(made)
    return _CAN_LINK[0]


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FlakyOpener(Opener):
    """An opener whose files raise an OSError (with the canary in its text) when a single read asks for `big` bytes or more: the header and the fingerprint read small pieces, the
    reader decodes in big ones, so this is a file that goes away in the middle of the sound."""

    def __init__(self, canary: str, big: int = 100_000):
        super().__init__()
        self.canary, self.big = canary, big

    def __call__(self, path, mode="rb"):
        handle = super().__call__(path, mode)
        real_read = handle.read

        def read(n=-1):
            if n >= self.big:
                raise OSError(13, self.canary, str(path))
            return real_read(n)
        handle.read = read
        return handle
