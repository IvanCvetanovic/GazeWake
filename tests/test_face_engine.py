"""Tests of the runner of the Face add-on (gazewake/face_engine.py), through REAL child processes: the made-up engine tests/fake_face_engine.py (15 modes) is copied into a temporary engine folder
and started by the runner exactly as a real engine would be. Nothing here uses a real recording, a real engine or the network; the files are made at test time in a temporary folder.

How the checks are built. Every central check is a function of the MODULE under test (`chk_*(M)`), so that the same check can be run on the real module (class Real) and on MUTATED copies of the
source (class Mutations): each mutant must fail the check named for it, a mutant counts as caught only when the check says so (an AssertionError, or a FaceError where the check wanted none), and the
anchor of a mutant is counted OUTSIDE the try so that a stale anchor is a failure, never a 'caught'. A mutant that leaves a process behind is cleaned up by the world of its check.
No test sleeps for a result and none measures a time: waits are conditions with a generous limit (a guard against a hang, never an expected time), time limits of the runner are driven by a fake
clock, and a process is shown to be gone with a handle that was taken while it was alive.

Run (3.11 and 3.14):  python -I -B -X utf8 tests/test_face_engine.py
"""
import ast
import contextlib
import ctypes
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import check_staged  # noqa: E402
import face_oracle as O  # noqa: E402
from gazewake import face as F  # noqa: E402
from gazewake import face_engine as E  # noqa: E402

WINDOWS = os.name == "nt"
SOURCE_FILE = ROOT / "gazewake" / "face_engine.py"
SOURCE = SOURCE_FILE.read_text(encoding="utf-8")
FAKE = ROOT / "tests" / "fake_face_engine.py"
KEY = "CANARY-REC-0001"
GIVEN = "2026-11-17T10:00:00Z"
LIMIT_S = 30                                                 # how long a wait for a CONDITION may last before the test gives up (a guard against a hang, not a measured time)
NAN = float("nan")
CANARIES = ("7777.5", "face_box", "embedding", "landmarks", "canary text", "Alice", "DROP TABLE")
PINNED_DETAILS = {
    "idle": "The program sent nothing for longer than its description allows, so GazeWake stopped it.",
    "timeout": "The program ran for longer than its description allows, so GazeWake stopped it.",
    "no_exit": "The program did not end by itself after it said that it was finished, so GazeWake stopped it and kept nothing.",
    "exit_code": "The program ended with an error code.",
    "spawn_failed": "The program could not be started.",
    "internal": "GazeWake stopped the analysis after an unexpected fault.",
    "cancelled": "The analysis was stopped.",
    "not_stopped": "The program did not stop when it was asked to. Please end it in the Task Manager.",
    "withdrawn": "The confirmation was withdrawn while the analysis was running.",
}
PINNED_BUSY = "Another analysis is still running. Please wait until it has finished, or stop it first."

# the numbers of the mode 'ok' (hand-worked from the formulas in tests/fake_face_engine.py; OraclesAreRight checks them against the independent oracle)
OK_SERIES = {
    "face_au01_r_est": [0.5, 2.5, 2.0, 1.0, NAN, 0.5, 2.5, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, 2.5, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, 0.45, 0.6, NAN, 1.05, 1.25, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 0.5, 0.0, NAN, 0.5, 0.5, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 1.0, 0.5, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}
BADRANGE_SERIES = {
    "face_au01_r_est": [0.5, 3.0, 4.0, 1.0, NAN, 0.5, 2.5, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, 2.5, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, NAN, 0.6, NAN, 1.05, 1.25, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 0.0, 0.0, NAN, 0.5, 0.5, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 0.5, 0.5, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}
STRINGS_SERIES = {
    "face_au01_r_est": [0.5, 2.5, 0.0, NAN, NAN, 0.0, 2.5, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, NAN, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, 0.5, NAN, NAN, 1.0, 1.25, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 1.0, NAN, NAN, 0.0, 0.5, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}
DECREASING_SERIES = {
    "face_au01_r_est": [0.5, 2.5, 4.0, 1.0, NAN, 0.5, 3.0, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, 2.5, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, 0.4, 0.6, NAN, 1.05, 1.3, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 0.0, 0.0, NAN, 0.5, 1.0, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 1.0, 0.5, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers: conditions, a fake clock, a hook recorder, process handles
# ---------------------------------------------------------------------------------------------------------------------------------
def wait_until(condition, what, limit=LIMIT_S):
    """Wait for a condition (a call that answers something true). The limit only guards against a hang."""
    end = time.monotonic() + limit
    pause = threading.Event()
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"gave up waiting for {what}")
        pause.wait(0.01)


def same(a, b) -> bool:
    a, b = list(a), list(b)
    return len(a) == len(b) and all((x != x and y != y) or x == y for x, y in zip(a, b))


class Clock:
    """A clock that only moves when the test says so (the runner's `clock`)."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def set(self, t):
        self.t = t


class Hooks:
    """Records the names that the runner's `hook` is called with, and lets a test wait for a number of them. `actions` maps a name to a function that is called at that moment."""

    def __init__(self, actions=None):
        self.names = []
        self.cond = threading.Condition()
        self.actions = dict(actions or {})

    def __call__(self, name):
        with self.cond:
            self.names.append(name)
            self.cond.notify_all()
        action = self.actions.get(name)
        if action is not None:
            action()

    def count(self, name):
        with self.cond:
            return self.names.count(name)

    def wait_count(self, name, n, limit=LIMIT_S):
        with self.cond:
            if not self.cond.wait_for(lambda: self.names.count(name) >= n, timeout=limit):
                raise AssertionError(f"gave up waiting for {n} x {name!r}")


_lib = None


def lib():
    global _lib
    if _lib is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = ctypes.c_uint32, [ctypes.c_void_p, ctypes.c_uint32]
        k.TerminateProcess.restype, k.TerminateProcess.argtypes = ctypes.c_int, [ctypes.c_void_p, ctypes.c_uint]
        k.CloseHandle.restype, k.CloseHandle.argtypes = ctypes.c_int, [ctypes.c_void_p]
        _lib = k
    return _lib


class Proc:
    """A handle to a process, taken while the process is alive: it can never be fooled by a process id that is used again."""
    SYNCHRONIZE, TERMINATE = 0x00100000, 0x0001

    def __init__(self, pid):
        self.pid = pid
        self.handle = lib().OpenProcess(self.SYNCHRONIZE | self.TERMINATE, 0, pid)
        assert self.handle, f"could not take a handle to process {pid}: it was gone before the test looked"

    def gone(self, ms=0) -> bool:
        return lib().WaitForSingleObject(self.handle, ms) == 0

    def alive(self) -> bool:
        return not self.gone()

    def wait_gone(self, limit=LIMIT_S) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if self.gone(100):
                return True
        return self.gone()

    def kill(self):
        lib().TerminateProcess(self.handle, 1)

    def close(self):
        if self.handle:
            lib().CloseHandle(self.handle)
            self.handle = None


# ---------------------------------------------------------------------------------------------------------------------------------
# the world of a check: a temporary home with a face folder, an engine folder and a gate
# ---------------------------------------------------------------------------------------------------------------------------------
LEFTOVERS: list = []


def tearDownModule():
    """Folders that a faulty copy of the runner kept busy while its world was closed: removed now that the copies are gone."""
    import gc
    gc.collect()
    for home in LEFTOVERS:
        shutil.rmtree(home, ignore_errors=True)
    LEFTOVERS.clear()


class World:
    TRANSIENT = ("fake_face_engine.py", "report.json", "report.json.part", "go", "hold", "chat", "step_1", "step_2", "step_3", "step_4")

    def __init__(self, M=E, *, home=None):
        self.M = M
        self._tmp = None
        if home is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="gw_face_eng_")
            home = self._tmp.name
        self.home = Path(os.path.realpath(home))
        self.face_dir = self.home / "recording" / "face_camera"
        self.engine_dir = self.home / "engines" / "canary_engine_dir"
        self.video = self.face_dir / "canary_face_zzz.mp4"
        self.scene = self.home / "recording" / "scene_canary.mp4"
        for folder in (self.face_dir, self.engine_dir):
            folder.mkdir(parents=True, exist_ok=True)
        if not self.video.exists():
            self.video.write_bytes(random.Random(11).randbytes(60_000))      # more than ten blocks: the fingerprint samples the inside
            self.scene.write_bytes(random.Random(12).randbytes(60_000))
        if not (self.engine_dir / "fake_face_engine.py").exists():
            shutil.copy(FAKE, self.engine_dir / "fake_face_engine.py")
        self.gate = F.Gate()
        self.jobs = []
        self.procs = {}
        self.record = self.binding = None
        self.baseline = self.listing()

    # ---- the files
    def listing(self) -> dict:
        out = {}
        for path in sorted(self.home.rglob("*")):
            relative = path.relative_to(self.home).as_posix()
            if path.is_file() and not (relative.startswith("engines/canary_engine_dir/") and path.name in self.TRANSIENT):
                out[relative] = path.stat().st_size
        return out

    def touch(self, name):
        (self.engine_dir / name).write_bytes(b"")

    def clear(self):
        for name in self.TRANSIENT[1:]:
            with contextlib.suppress(OSError):
                (self.engine_dir / name).unlink()

    # ---- confirming
    def manifest(self, mode, *extra, idle_s=60.0, timeout_s=600.0, licence_class="permissive", scale=None):
        command = ["{python}", "-I", "-B", "-X", "utf8", "fake_face_engine.py", mode, "--report", "report.json", *extra, "{video}"]
        return self.manifest_of(command, idle_s=idle_s, timeout_s=timeout_s, licence_class=licence_class, scale=scale)

    def manifest_of(self, command, *, idle_s=60.0, timeout_s=600.0, licence_class="permissive", scale=None):
        obj = {"protocol": 1, "name": "Fake engine", "version": "0.1", "licence": "made up for the tests", "licence_class": licence_class, "command": command, "idle_s": idle_s, "timeout_s": timeout_s}
        if scale is not None:
            obj["scale"] = scale
        check = F.validate_manifest(obj)
        assert check.usable, check.reasons
        return check.manifest

    def permit(self, manifest, key=KEY, *, video=None):
        stamp = self.M.engine_stamp(manifest, str(self.engine_dir))
        with open(video or self.video, "rb") as handle:
            fingerprint = F.fingerprint_of(handle)
        self.binding = F.Binding(key, fingerprint, stamp)
        self.record = self.gate.confirm(self.binding, F.CONFIRMATION_VERSION, "Form 12", GIVEN, licence_checked=True)
        return self.gate.authorize(key, self.record, self.binding)

    # ---- running
    def start(self, mode, *extra, idle_s=60.0, timeout_s=600.0, check=None, on_progress=None, key=KEY, permit=None, manifest=None, video=None, scale=None, **kw):
        self.clear()
        manifest = manifest or self.manifest(mode, *extra, idle_s=idle_s, timeout_s=timeout_s, scale=scale)
        permit = permit or self.permit(manifest, key, video=video)
        kw.setdefault("kill_wait_s", 5.0)
        self.manifest_used, self.permit_used = manifest, permit
        job = self.M.start(manifest, str(video or self.video), check, on_progress, face_folder=str(self.face_dir), engine_dir=str(self.engine_dir), key=key, gate=self.gate, permit=permit, **kw)
        self.jobs.append(job)
        return job

    def report(self, limit=LIMIT_S) -> dict:
        path = self.engine_dir / "report.json"

        def read():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):                                    # (the program is just putting the file in place: Windows refuses a read for a moment)
                return None
        data = wait_until(read, "the report of the program", limit)
        for pid in (data["pid"], data["grandchild"]):
            if pid and pid not in self.procs:
                self.procs[pid] = Proc(pid)
        return data

    def settle(self, job, limit=LIMIT_S):
        assert job.join(limit), f"the job did not end (state {job.state!r})"
        return job

    def threads(self):
        return [t for t in threading.enumerate() if t.name == self.M.THREAD_NAME and t.is_alive()]

    def clean(self, job=None):
        """After a job: its thread has returned, the slot is free, every process of the world is gone, nothing was created, every file is released."""
        if job is not None:
            assert job.join(LIMIT_S), "the thread of the job is still there"
        assert self.threads() == [], "a thread of the runner is left"
        assert self.M.active() is None, "the slot is still taken"
        for pid, proc in self.procs.items():
            assert proc.wait_gone(), f"process {pid} is still alive"
        assert self.listing() == self.baseline, "the run created or changed a file"
        for path in (self.video, self.engine_dir / "fake_face_engine.py"):
            moved = path.with_name(path.name + ".moved")
            try:
                os.replace(path, moved)                                     # fails on Windows while a handle without delete sharing is open
                os.replace(moved, path)
            except OSError:
                raise AssertionError("a file is still held open by the runner") from None

    def close(self):
        for job in self.jobs:
            with contextlib.suppress(Exception):
                job.cancel()
        for job in self.jobs:
            with contextlib.suppress(Exception):
                job.join(LIMIT_S)
        for job in self.jobs:                                                # (a faulty copy of the runner may not have stopped its program, and the report that names it may not have been read)
            proc = getattr(job, "_proc", None)
            if proc is not None and proc.poll() is None:
                with contextlib.suppress(Exception):
                    proc.kill()
                with contextlib.suppress(Exception):
                    proc.wait(10)
        for proc in self.procs.values():
            if WINDOWS and proc.alive():
                proc.kill()
        for proc in self.procs.values():
            proc.wait_gone(10)
            proc.close()
        if self._tmp is not None:
            shutil.rmtree(self.home, ignore_errors=True)
            with contextlib.suppress(Exception):
                self._tmp.cleanup()
            if self.home.exists():
                LEFTOVERS.append(self.home)                                  # (a faulty copy of the runner may still hold a file of it: removed at the end of the module, when the copy is gone)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Calls(list):
    """The argument lists of the programs that were started; `.procs` the Popen objects."""

    def __init__(self):
        super().__init__()
        self.procs = []


def counting_popen(M):
    """(the starts of programs of the module M, as a Calls list; a patch that counts them)."""
    calls = Calls()
    real = M._popen

    def wrapper(argv, **kwargs):
        calls.append(list(argv))
        proc = real(argv, **kwargs)
        calls.procs.append(proc)
        return proc
    return calls, mock.patch.object(M, "_popen", wrapper)


def refused(code, fn, *args, status=None, void=False, **kwargs):
    """Call fn and demand the refusal `code` with its fixed sentence; returns the exception."""
    try:
        fn(*args, **kwargs)
    except F.FaceError as e:
        assert e.code == code, f"refused with {e.code!r} instead of {code!r}"
        sentence = PINNED_BUSY if code == "engine_busy" else F.SENTENCES[code]
        assert str(e) == sentence, "the sentence is not the fixed one"
        assert e.status == (status or F.STATUS_OF_CODE.get(code)), (code, e.status)
        assert e.status in (400, 409, 412, 413), e.status
        assert e.void is void, (code, e.void)
        return e
    except Exception as e:                                                  # noqa: BLE001
        raise AssertionError(f"raised {type(e).__name__} instead of the refusal {code!r}") from None
    raise AssertionError(f"not refused with {code!r}")


def series_of(result) -> dict:
    return {t.id: list(t.values) for t in result.tracks}


def whole_text(job, result=None) -> str:
    """Every text that a job or its result can show, in one string."""
    parts = [str(job.code), str(job.text), str(job.detail), str(job.reason), str(job.message), str(job.reported), repr(job.progress())]
    if result is not None:
        parts.append(json.dumps(F.result_to_json(result)))
        parts.extend(result.notes)
        for t in result.tracks:
            parts.extend((t.id, t.label, t.unit, t.header, t.description))
    return "\n".join(parts)


def mklink_junction(link: Path, target: Path):
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert done.returncode == 0, "could not make a directory junction for the test"


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks (each one is a function of the module under test)
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_environment(M):
    planted = {"Path": "C:\\a;C:\\b", "systemroot": "C:\\Windows", "WINDIR": "w", "TEMP": "t", "TMP": "m\x00x", "USERPROFILE": "u", "APPDATA": "a", "LOCALAPPDATA": "l", "CUDA_PATH": 5,
               "NUMBER_OF_PROCESSORS": "8", "PROCESSOR_ARCHITECTURE": "AMD64", "GAZEWAKE_HOME": "x", "GAZEWAKE_FEATURES": "face", "PYTHONPATH": "p", "PYTHONHOME": "h", "PYTHONSTARTUP": "s",
               "PYTHONUTF8": "0", "PYTHONDONTWRITEBYTECODE": "0", "COMPUTERNAME": "pc", "SECRET_TOKEN": "z", "TEMP2": "q", 7: "seven"}
    got = M.child_environment(planted)
    expect = {"PATH": "C:\\a;C:\\b", "SYSTEMROOT": "C:\\Windows", "WINDIR": "w", "TEMP": "t", "USERPROFILE": "u", "APPDATA": "a", "LOCALAPPDATA": "l", "NUMBER_OF_PROCESSORS": "8",
              "PROCESSOR_ARCHITECTURE": "AMD64", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    assert got == expect, (got, expect)
    with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": "x", "GAZEWAKE_FEATURES": "face", "PYTHONPATH": "p", "PYTHONSTARTUP": "s", "MY_SECRET": "z"}):
        real = M.child_environment()
    bad = [k for k in real if k.startswith(("GAZEWAKE_", "PYTHON")) and k not in ("PYTHONUTF8", "PYTHONDONTWRITEBYTECODE")]
    assert bad == [] and "MY_SECRET" not in real, bad
    assert real["PYTHONUTF8"] == "1" and real["PYTHONDONTWRITEBYTECODE"] == "1"
    assert set(real) <= set(M.ENV_ALLOWLIST) | {"PYTHONUTF8", "PYTHONDONTWRITEBYTECODE"}
    assert M.ENV_ALLOWLIST == ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "CUDA_PATH", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
    assert M.ENV_FIXED == (("PYTHONUTF8", "1"), ("PYTHONDONTWRITEBYTECODE", "1"))
    assert M.child_environment({}) == {"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def chk_lines(M):
    limit = F.MAX_LINE_BYTES

    def feed(chunks):
        lines = M._Lines()
        out = []
        for chunk in chunks:
            out += lines.push(chunk)
        return out, lines.rest()
    assert feed([b"a\nb\n"]) == ([b"a", b"b"], b"")
    assert feed([b"a", b"b\nc", b"\n"]) == ([b"ab", b"c"], b"")
    assert feed([b"abc"]) == ([], b"abc")
    assert feed([b"a\r\nb\r\n"]) == ([b"a\r", b"b\r"], b"")
    assert feed([b"\n\n"]) == ([b"", b""], b"")
    assert feed([b""]) == ([], b"")
    assert feed([b"x" * limit + b"\n"]) == ([b"x" * limit], b"")
    assert feed([b"x" * limit]) == ([], b"x" * limit)
    assert feed([b"x" * limit, b"\n"]) == ([b"x" * limit], b"")
    assert feed([b"ok\n" + b"y" * limit + b"\nz"]) == ([b"ok", b"y" * limit], b"z")
    for chunks in ([b"x" * (limit + 1) + b"\n"], [b"x" * (limit + 1)], [b"x" * limit, b"y"], [b"ok\n" + b"x" * (limit + 1) + b"\n"], [b"x" * limit + b"\r\n"], [b"a\n", b"x" * (limit + 1) + b"\nb\n"]):
        refused("line_too_long", feed, chunks)
    lines = M._Lines()
    lines.push(b"abc")
    assert lines.rest() == b"abc" and lines.rest() == b"" and lines.push(b"d\n") == [b"d"]


def chk_hide(M):
    hide = M._hider(["C:\\Rec\\face_camera\\canary_face_zzz.mp4", "canary_face_zzz.mp4", "C:\\Rec", "ab", "", None, 5])
    text = "cannot open C:/rec/face_camera/CANARY_FACE_ZZZ.MP4 and canary_face_zzz.mp4 in c:\\rec and ab"
    assert hide(text) == "cannot open (hidden) and (hidden) in (hidden) and ab", hide(text)
    assert M.REDACTED == "(hidden)"
    assert M._hider([])("x") == "x" and M._hider(["ab", "", None])("ab ab") == "ab ab"
    assert M._hider(["abc"])("xabcx ABC") == "x(hidden)x (hidden)"
    assert M._hider(["a/b/c"])("a\\b\\c") == "(hidden)"
    assert M._hider(["a\\b\\c"])("a/b/c") == "(hidden)"
    assert M._hider(["a+c"])("a+c ac") == "(hidden) ac"
    # the words of a Python program are often str(OSError) or a repr(): every backslash of a path is written twice
    doubled = M._hider(["C:\\Rec\\face_camera\\canary_face_zzz.mp4", "C:\\Rec"])
    assert doubled("[Errno 2] No such file or directory: 'C:\\\\Rec\\\\face_camera\\\\canary_face_zzz.mp4'") == "[Errno 2] No such file or directory: '(hidden)'"
    assert doubled("denied: 'C:\\\\Rec\\\\other'") == "denied: '(hidden)\\\\other'", "the known folder is hidden as far as it is known and no further, also with doubled backslashes"
    assert M._hider(["C:/Rec/x.mp4"])("'C:\\\\Rec\\\\x.mp4' and C:\\Rec\\x.mp4 and C:/Rec/x.mp4") == "'(hidden)' and (hidden) and (hidden)", "a path that was given with forward slashes"
    assert M._hider(["C:\\Rec"])("C:\\\\\\\\Rec") == "C:\\\\\\\\Rec", "four backslashes are no known spelling (they would be a path with an empty folder name)"


def chk_places(M):
    """What the words of a program may not repeat: the face file and every folder above it, the program's folder and every folder above it, the scratch folder and every folder above it, the
    personal folders of the allowlist environment; never a drive root (it would hide ordinary words)."""
    env = {"USERPROFILE": "C:\\Homes\\me", "TEMP": "D:\\t", "APPDATA": None}
    places = M._known_places("C:\\a\\b\\rec\\face_camera\\x.mp4", "C:\\a\\b\\home\\face_engines\\eng", "C:\\Python\\python.exe", "C:\\n\\face_tmp\\ab12", env)
    got = {p for p in places if p}
    for want in ("C:\\a\\b\\rec\\face_camera\\x.mp4", "x.mp4", "C:\\a\\b\\rec\\face_camera", "C:\\a\\b\\rec", "C:\\a\\b", "C:\\a", "C:\\a\\b\\home\\face_engines\\eng", "eng", "C:\\a\\b\\home\\face_engines",
                 "C:\\a\\b\\home", "C:\\n\\face_tmp\\ab12", "ab12", "C:\\n\\face_tmp", "C:\\n", "C:\\Python\\python.exe", "C:\\Homes\\me", "D:\\t"):
        assert want in got, want
    assert not got & {"C:\\", "C:", "D:\\", "D:", "\\", "/"}, "a drive root is no place to hide"
    hide = M._hider(places)
    assert hide("see C:\\a\\b\\rec and C:\\a\\b\\other\\file in C:\\Homes\\me\\x on D:\\t") == "see (hidden) and (hidden)\\other\\file in (hidden)\\x on (hidden)", hide("see C:\\a\\b\\rec and C:\\a\\b\\other\\file in C:\\Homes\\me\\x on D:\\t")
    assert hide("c:/N/face_tmp/other") == "(hidden)/other" and hide("C:\\elsewhere") == "C:\\elsewhere"
    assert [p for p in M._known_places("C:\\x.mp4", "C:\\e", "py", None, {}) if p] == ["C:\\x.mp4", "x.mp4", "C:\\e", "e", "py"], "nothing above a file in the root of a drive"


def chk_paths(M):
    with World(M) as w:
        folder, video = str(w.face_dir), str(w.video)
        real = os.path.realpath(video)
        assert M.check_face_path(folder, video) == real
        assert M.check_face_path(folder + os.sep, video) == real
        assert M.check_face_path(str(w.face_dir.parent / "FACE_CAMERA"), str(w.face_dir / "x.MP4")) == os.path.realpath(str(w.face_dir / "x.MP4"))
        for suffix in (".mov", ".m4v", ".avi", ".mkv", ".webm"):
            M.check_face_path(folder, str(w.face_dir / ("v" + suffix)))
        outside = w.home / "outside"
        outside.mkdir(exist_ok=True)
        (outside / "v.mp4").write_bytes(b"x")
        (w.face_dir / "sub").mkdir(exist_ok=True)
        mklink_junction(w.face_dir / "lnk", outside)
        (w.home / "recording" / "x.mp4").write_bytes(b"x")
        cases = [(str(w.home / "recording"), video), (str(w.home / "recording"), str(w.home / "recording" / "x.mp4")), (folder, str(w.home / "v.mp4")), (folder, str(outside / "v.mp4")), (folder, str(w.face_dir / "sub" / "v.mp4")),
                 (folder, str(w.face_dir / "v.csv")), (folder, str(w.face_dir / "v.txt")), (folder, str(w.face_dir / "v")), (folder, str(w.face_dir / "v.mp4.zip")),
                 (folder, str(w.face_dir / "lnk" / "v.mp4")), (folder, str(w.face_dir / ".." / "v.mp4")), ("", video), (folder, ""), (None, video), (folder, None), (folder, 5),
                 (folder + "\x00", video), (folder, video + "\x00")]
        for a, b in cases:
            refused("request_invalid", M.check_face_path, a, b)


def chk_engine_files(M):
    with World(M) as w:
        engine = str(w.engine_dir)
        script = w.engine_dir / "fake_face_engine.py"
        m = w.manifest("ok")
        info = os.stat(script)
        stamp = M.engine_stamp(m, engine)
        assert stamp == F.make_engine_stamp(m, [(info.st_size, info.st_mtime_ns)])
        with open(script, "ab") as f:
            f.write(b"#")
        assert M.engine_stamp(m, engine) != stamp
        os.utime(script, ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))
        later = M.engine_stamp(m, engine)
        assert later.exe_mtime_ns != stamp.exe_mtime_ns and later != stamp
        none = w.manifest_of(["{python}", "-X", "utf8", "{video}"])
        stamp_none = M.engine_stamp(none, engine)
        assert (stamp_none.exe_size, stamp_none.exe_mtime_ns) == (0, 0) and stamp_none == F.make_engine_stamp(none, [])
        refused("engine_file_missing", M.engine_stamp, w.manifest_of(["{python}", "absent.py", "{video}"]), engine)
        (w.engine_dir / "adir.py").mkdir()
        refused("engine_file_missing", M.engine_stamp, w.manifest_of(["{python}", "adir.py", "{video}"]), engine)
        refused("engine_file_missing", M.engine_stamp, m, str(w.home / "no such folder"))
        refused("engine_file_missing", M.engine_stamp, m, str(script))
        for bad in (None, "", 5, engine + "\x00"):
            refused("request_invalid", M.engine_stamp, m, bad)
        refused("request_invalid", M.engine_stamp, "not a manifest", engine)
        outside = w.home / "elsewhere"
        outside.mkdir()
        (outside / "x.py").write_bytes(b"print(1)")
        mklink_junction(w.engine_dir / "lib", outside)
        refused("engine_file_missing", M.engine_stamp, w.manifest_of(["{python}", "lib/x.py", "{video}"]), engine)
        (w.engine_dir / "libreal").mkdir()
        (w.engine_dir / "libreal" / "x.py").write_bytes(b"print(1)")
        M.engine_stamp(w.manifest_of(["{python}", "libreal/x.py", "{video}"]), engine)


def chk_read_manifest(M):
    with World(M) as w:
        folder = w.home / "engines" / "m1"
        folder.mkdir()
        good = {"protocol": 1, "name": "Fake engine", "version": "0.1", "licence": "made up", "licence_class": "permissive", "command": ["{python}", "run.py", "{video}"]}
        path = folder / "engine.json"
        invalid = F.validate_manifest(None)
        cases = []

        def put(raw):
            path.write_bytes(raw)
            return M.read_manifest(str(folder))
        check = put(json.dumps(good).encode("utf-8"))
        assert check.usable and check.manifest.name == "Fake engine" and check.reasons == ()
        assert put(b"\xef\xbb\xbf" + json.dumps(good).encode("utf-8")).usable
        too_big = json.dumps(dict(good, name="x" * 20000)).encode("utf-8")
        cases += [b"", b"[]", b"{", b"\xff\xfe", b'{"protocol": NaN}', json.dumps(good).replace('"name"', '"name": "a", "name"', 1).encode("utf-8"), too_big, b'{"protocol": 1, "scale": [0, Infinity]}']
        for raw in cases:
            got = put(raw)
            assert not got.usable and got.reasons == invalid.reasons and got.why_not == F.SENTENCES["manifest_invalid"], raw[:30]
        exactly = json.dumps(good).encode("utf-8")
        filler = F.MAX_MANIFEST_BYTES - len(exactly)
        assert filler > 0
        padded = exactly + b" " * filler
        assert len(padded) == F.MAX_MANIFEST_BYTES and put(padded).usable
        assert not put(padded + b" ").usable
        path.unlink()
        assert not M.read_manifest(str(folder)).usable
        path.mkdir()
        assert not M.read_manifest(str(folder)).usable
        path.rmdir()
        assert not M.read_manifest(str(folder / "nowhere")).usable
        assert not M.read_manifest("").usable and not M.read_manifest(5).usable
        assert M.MANIFEST_FILE == "engine.json"


def part(only):
    """`only` is None (every part of a check) or a tuple of the names of the parts to run: the mutation harness runs just the part that a mutant is aimed at."""
    return lambda name: only is None or name in only


def chk_refusals(M, only=None):
    want = part(only)
    calls, patch = counting_popen(M)
    with patch:
        if want("gate"):
            # a file that was swapped after the confirmation: the confirmation is void, nothing starts
            with World(M) as w:
                m = w.manifest("ok")
                permit = w.permit(m)
                data = bytearray(w.video.read_bytes())
                data[100] ^= 0xFF
                w.video.write_bytes(bytes(data))
                refused("file_changed", w.start, "ok", manifest=m, permit=permit, void=True)
                assert calls == [] and w.gate.counts()["void"] == 1 and not permit.live()
                old = w.gate.verdict(KEY, w.record, w.binding)
                assert not old.valid and old.void
                w.clean()
            # a changed engine file (one byte more) and a changed time only
            for how in ("byte", "time"):
                with World(M) as w:
                    m = w.manifest("ok")
                    permit = w.permit(m)
                    script = w.engine_dir / "fake_face_engine.py"
                    if how == "byte":
                        with open(script, "ab") as f:
                            f.write(b"#")
                    else:
                        info = os.stat(script)
                        os.utime(script, ns=(info.st_atime_ns, info.st_mtime_ns + 3_000_000_000))
                    refused("engine_changed", w.start, "ok", manifest=m, permit=permit, void=True)
                    assert calls == [] and not permit.live()
            # a withdrawal before the start
            with World(M) as w:
                m = w.manifest("ok")
                permit = w.permit(m)
                w.gate.revoke(KEY, w.record)
                refused("confirmation_withdrawn", w.start, "ok", manifest=m, permit=permit)
                assert calls == [] and not permit.live()
            # a permit that dies between the gate and the program: the sentence is the one of a withdrawal; any other refusal of the reader passes through
            with World(M) as w:
                for raised, expect in (("not_confirmed", "confirmation_withdrawn"), ("header_invalid", "header_invalid")):
                    m = w.manifest("ok")
                    permit = w.permit(m)
                    with mock.patch.object(F, "JsonlReader", side_effect=F.FaceError(raised)):
                        refused(expect, w.start, "ok", manifest=m, permit=permit)
                    assert not permit.live()
                assert calls == []
        if want("used"):
            with World(M) as w:
                job = w.settle(w.start("ok"))
                assert job.state == "done" and len(calls) == 1
                refused("permit_used", w.start, "ok", manifest=w.manifest_used, permit=w.permit_used)
                w.clean(job)
        if want("scene"):
            # the scene video exclusion: a byte-identical copy and the zip path of a library entry, refused before anything is started
            with World(M) as w:
                with open(w.scene, "rb") as handle:
                    scene_fp = F.fingerprint_of(handle)
                copy = w.face_dir / "copy_of_scene.mp4"
                shutil.copyfile(w.scene, copy)
                os.utime(copy, ns=(1, 1))                                      # another modification time: the content is what counts
                w.baseline = w.listing()
                seen = []

                def check(fp, real, zips=()):
                    seen.append((fp, real))
                    F.check_not_scene_video(real, fp, zip_places=zips, scene_fps=(scene_fp,))
                m = w.manifest("ok")
                permit = w.permit(m, video=copy)
                refused("scene_video", w.start, "ok", manifest=m, permit=permit, check=check, video=copy)
                assert len(seen) == 1 and seen[0][1] == os.path.realpath(copy) and seen[0][0].size == 60_000 and not permit.live()
                m = w.manifest("ok")
                permit = w.permit(m)
                zips = [os.path.realpath(w.video)]
                refused("zip_file", w.start, "ok", manifest=m, permit=permit, check=lambda fp, real: check(fp, real, zips=zips))
                assert len(seen) == 2 and not permit.live()
                m = w.manifest("ok")
                permit = w.permit(m)
                refused("request_invalid", w.start, "ok", manifest=m, permit=permit, check=lambda fp, real: (_ for _ in ()).throw(F.FaceError("request_invalid")))
                m = w.manifest("ok")
                permit = w.permit(m)
                refused("scene_video", w.start, "ok", manifest=m, permit=permit, check=lambda fp, real: (_ for _ in ()).throw(F.FaceError("scene_video", void=True)), void=True)   # a check may end the confirmation
                w.clean()
        if want("paths"):
            # a path outside the face folder, a missing file, an empty file, a directory; a program file that is gone
            with World(M) as w:
                m = w.manifest("ok")
                for video in (w.scene, w.home / "recording" / "face_camera" / ".." / "scene_canary.mp4", w.face_dir / "nothing.mp4", w.face_dir / "empty.mp4", w.face_dir / "folder.mp4"):
                    if video.name == "empty.mp4":
                        video.write_bytes(b"")
                    if video.name == "folder.mp4":
                        video.mkdir()
                    permit = w.permit(m)
                    refused("request_invalid", w.start, "ok", manifest=m, permit=permit, video=video)
                    assert not permit.live()
            with World(M) as w:
                m = w.manifest("ok")
                permit = w.permit(m)
                (w.engine_dir / "fake_face_engine.py").unlink()
                refused("engine_file_missing", w.start, "ok", manifest=m, permit=permit)
                assert not permit.live()
                w.engine_dir.joinpath("fake_face_engine.py").write_bytes(FAKE.read_bytes())
                w.clean()
        if want("forged"):
            # a description that was made by hand is judged again
            with World(M) as w:
                m = w.manifest("ok")
                forged = [(m._replace(command=("{python}", "run.bat", "{video}")), "command_extension"), (m._replace(output="csv"), "output_unsupported"),
                          (m._replace(idle_s=0.0), "idle_invalid"), (m._replace(timeout_s=F.TIMEOUT_S_MAX + 1.0), "timeout_invalid"), (m._replace(kind="categories"), "kind_unsupported"),
                          (m._replace(name="A\x07B"), "manifest_invalid"), (m._replace(command=("{python}", "..\\x.py", "{video}")), "command_path"),
                          (m._replace(command=("{python}", "fake_face_engine.py", "{video}", "{video}")), "command_video"), (m._replace(licence_class="free"), "licence_class_invalid"),
                          (m._replace(scale=(5.0, 1.0)), "scale_invalid"), (m._replace(fps_hint=0.0), "fps_hint_invalid")]
                for bad, code in forged:
                    permit = w.permit(m)
                    refused(code, w.start, "ok", manifest=bad, permit=permit)
                    assert not permit.live()
                for bad in ("text", 5, m._asdict()):
                    refused("request_invalid", w.start, "ok", manifest=bad, permit=w.permit(m))
        if want("arguments"):
            with World(M) as w:
                m = w.manifest("ok")
                permit = w.permit(m)
                ok = dict(face_folder=str(w.face_dir), engine_dir=str(w.engine_dir), key=KEY, gate=w.gate, permit=permit)
                for change in ({"permit": "x"}, {"gate": "x"}, {"key": 5}, {"face_folder": 5}, {"engine_dir": 5}, {"engine_dir": ""}):
                    refused("request_invalid", M.start, m, str(w.video), None, None, **dict(ok, **change))
                for args in (("x", None), (None, "x"), (5, None)):
                    refused("request_invalid", M.start, m, str(w.video), args[0], args[1], **ok)
                refused("request_invalid", M.start, m, str(w.video), None, None, start_ns="0", **ok)
                refused("request_invalid", M.start, m, str(w.video), None, None, start_ns=True, **ok)
                refused("request_invalid", M.start, m, 5, None, None, **ok)
                refused("request_invalid", M.start, m, str(w.video), None, None, **dict(ok, key=""))       # a key that the gate does not accept
                assert M.active() is None
        assert len(calls) == (1 if want("used") else 0), "a program was started although the start was refused"


def chk_run_ok(M, only=None):
    want = part(only)
    if want("plain"):
        with World(M) as w:
            job = w.start("ok", "--progress-spam")
            assert job.contained is True
            assert len(w.threads()) == 1 and job._thread is not None
            w.settle(job)
            assert (job.state, job.code, job.text, job.detail, job.reason, job.void, job.withdrawn, job.message) == ("done", None, None, None, None, False, False, None)
            run = job.result()
            assert run.binding == w.binding and run.engine_text == F.engine_stamp_text(w.manifest_used) and run.reported == ("fake engine", "0.1")
            assert job.reported == ("fake engine", "0.1")
            res = run.result
            got = series_of(res)
            assert list(got) == list(OK_SERIES), list(got)
            for key, expected in OK_SERIES.items():
                assert same(got[key], expected), (key, got[key])
            assert res.notes == () and (res.rows, res.rows_usable) == (20, 17) and res.start_ns == 0 and res.first_bin == 0
            assert list(res.tracks[0].times_ns) == [i * 200_000_000 for i in range(10)]
            assert job.progress() == M.Progress("done", 1.0, 20, 27 + 17, 0), job.progress()
            assert not w.permit_used.live() and w.gate.counts()["start"] == 1 and w.gate.counts()["verify"] == 1
            report = w.report()
            assert report["argv"][-1] == os.path.realpath(w.video)
            w.clean(job)
            assert job.cancel() is False and job.wait(0) is True and job.join(0) is True
            assert job.result() is run
    if want("start_ns"):
        with World(M) as w:                                                       # face-video time 0 is placed at start_ns
            job = w.settle(w.start("ok", start_ns=5_000_000_000))
            res = job.result().result
            assert (res.start_ns, list(res.tracks[0].times_ns)[:2]) == (5_000_000_000, [5_000_000_000, 5_200_000_000])
            w.clean(job)
    if want("scale"):
        with World(M) as w:                                                      # the scale of the description is the scale of the strength columns
            job = w.settle(w.start("ok", scale=[0, 2]))
            assert job.state == "done"
            res = job.result().result
            got = series_of(res)
            assert same(got["face_au01_r_est"], [0.5, 2.0, 0.0, 1.0, NAN, 0.5, 2.0, 0.0, 1.5, NAN]), got["face_au01_r_est"]
            assert same(got["face_au06_r_est"], [NAN] * 10) and same(got["face_au12_r_est"], OK_SERIES["face_au12_r_est"]) and same(got["face_au12_c_est"], OK_SERIES["face_au12_c_est"])
            assert "23 values could not be used" in " ".join(res.notes), res.notes
            w.clean(job)
    if want("newline"):
        with World(M) as w:                                                      # the last line may come without a new line
            job = w.settle(w.start("ok", "--no-newline"))
            assert job.state == "done", (job.code, job.reason)
            assert same(series_of(job.result().result)["face_au01_r_est"], OK_SERIES["face_au01_r_est"])
            w.clean(job)


FAILURES = [("crash", "crash", (), "no_done", "exit_code"), ("garbage", "garbage", (), "too_many_invalid_lines", "too_many_invalid_lines"), ("huge", "huge", (), "line_too_long", "line_too_long"),
            ("empty", "empty", (), "no_header", "no_header"), ("error", "error", (), "engine_error", "engine_error"), ("exit4", "ok", ("--exit-code", "4"), "engine_error", "exit_code")]


def chk_failures(M, only=None):
    want = part(only)
    for label, mode, extra, code, reason in FAILURES:
        if not want(label):
            continue
        with World(M) as w:
            job = w.settle(w.start(mode, *extra))
            assert job.state == "failed", (label, job.state, job.code)
            assert (job.code, job.reason, job.text, job.detail) == (code, reason, F.SENTENCES[code], PINNED_DETAILS.get(reason)), (label, job.code, job.reason)
            assert job.void is False and job.withdrawn is False
            e = refused(code, job.result)
            assert e.status == F.STATUS_OF_CODE[code]
            assert job.progress().state == "failed"
            w.report()
            w.clean(job)
            assert not w.permit_used.live()
            permit = w.gate.authorize(KEY, w.record, w.binding)                   # the failure does not use the confirmation up: a new permit can be had
            assert permit is not None


def chk_tolerant(M, only=None):
    expected = {"leak": (OK_SERIES, 20, 17, ["3 lines were left out"]), "badrange": (BADRANGE_SERIES, 20, 16, ["1 confidence value", "3 values could not be used"]),
                "strings": (STRINGS_SERIES, 16, 14, ["1 column that GazeWake does not know was left out", "4 lines were left out", "used 16"]),
                "decreasing": (DECREASING_SERIES, 18, 15, ["2 lines were left out", "used 18"])}
    for mode, (series, rows, usable, phrases) in expected.items():
        with World(M) as w:
            job = w.settle(w.start(mode))
            assert job.state == "done", (mode, job.code, job.reason)
            res = job.result().result
            got = series_of(res)
            assert list(got) == list(series)
            for key, want in series.items():
                assert same(got[key], want), (mode, key, got[key])
            assert (res.rows, res.rows_usable) == (rows, usable), (mode, res.rows, res.rows_usable)
            notes = " ".join(res.notes)
            for phrase in phrases:
                assert phrase in notes, (mode, phrase, notes)
            text = whole_text(job, res)
            for canary in CANARIES:
                assert canary not in text, (mode, canary)
            if mode == "leak":
                assert job.progress().invalid_lines == 3
            w.clean(job)


def chk_messages(M, only=None):
    want = part(only)
    if want("hidden"):
        with World(M) as w:
            job = w.settle(w.start("error", "--msg-len", "200"))
            assert job.state == "failed" and (job.code, job.reason) == ("engine_error", "engine_error"), (job.code, job.reason)
            message = job.message
            assert message.startswith("The program says: ") and M.REDACTED in message and len(message) <= len(F.ENGINE_SAYS) + F.MAX_MESSAGE_CHARS
            assert "\x07" not in message and all(ord(c) >= 32 for c in message)
            text = whole_text(job)
            for secret in (str(w.video), os.path.realpath(w.video), "canary_face_zzz", str(w.engine_dir), "canary_engine_dir", str(w.home)):
                assert secret not in text, secret
            assert len(str(w.video)) < 150, "the test path is too long for the message of 200 characters"
            e = refused("engine_error", job.result)
            assert message not in str(e)
            w.clean(job)
    if want("long"):
        for n in (200, 201, 1500):                                                # both sides of the cap and far above it: an error of the program all the same (a line above the cap used to be an invalid line,
            with World(M) as w:                                                   # and the run ended as 'no_done' with none of the program's words); the words are CUT to the cap
                job = w.settle(w.start("error", "--msg-len", str(n)))
                assert (job.state, job.code, job.reason) == ("failed", "engine_error", "engine_error"), (n, job.state, job.code, job.reason)
                assert job.message.startswith("The program says: ") and len(job.message) <= len(F.ENGINE_SAYS) + F.MAX_MESSAGE_CHARS and len(job.says) <= F.MAX_MESSAGE_CHARS, (n, len(job.message))
                assert job.progress().invalid_lines == 0, (n, job.progress().invalid_lines)
                w.clean(job)
    if want("straddle"):                                                          # a known path that begins just before the end of the cap: hidden BEFORE the cut, so no piece of it is left
        with World(M) as w:
            base_at = len(str(w.video)) - len(os.path.basename(str(w.video)))
            pad = F.MAX_MESSAGE_CHARS - base_at - 5                               # the message is chr(7) + dots + path: the file name begins 5 characters before the cap, with the dots counted
            assert pad > 0, "the test path is too long for the check"
            job = w.settle(w.start("error", "--msg-len", "400", "--msg-pad", str(pad)))
            assert (job.state, job.code) == ("failed", "engine_error")
            text = whole_text(job)
            assert "canar" not in text and "canary" not in text.lower() and M.REDACTED in job.message, job.message
            assert len(job.says) <= F.MAX_MESSAGE_CHARS
            w.clean(job)
    if want("short"):
        with World(M) as w:
            job = w.settle(w.start("error", "--msg-len", "10"))
            assert job.state == "failed" and job.message.startswith("The program says: ") and len(job.message) <= len(F.ENGINE_SAYS) + 10, job.message      # (the ten characters are the start of a path: 'C:\Users' is a folder above the face file, so it may be hidden)
            assert "\x07" not in job.message and job.message.count(M.REDACTED) <= 1
            w.clean(job)


def chk_limits(M, only=None):
    want = part(only)
    if want("idle"):                                                              # counted from the last valid line: exactly at the limit nothing happens, a hair more stops the program
        with World(M) as w:
            clock, hooks = Clock(), Hooks()
            job = w.start("hang", idle_s=50.0, timeout_s=1000.0, clock=clock, hook=hooks)
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            w.report()
            clock.set(50.0)
            n = hooks.count("poll")
            hooks.wait_count("poll", n + 3)
            assert job.state == "running"
            clock.set(50.001)
            w.settle(job, 10)
            assert (job.state, job.code, job.reason, job.detail) == ("failed", "no_done", "idle", PINNED_DETAILS["idle"]), (job.state, job.code, job.reason)
            assert refused("no_done", job.result).void is False
            w.clean(job)
    if want("timeout"):
        with World(M) as w:
            clock, hooks = Clock(), Hooks()
            job = w.start("hang", idle_s=500.0, timeout_s=100.0, clock=clock, hook=hooks)
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            w.report()
            clock.set(100.0)
            n = hooks.count("poll")
            hooks.wait_count("poll", n + 3)
            assert job.state == "running"
            clock.set(100.001)
            w.settle(job, 10)
            assert (job.state, job.code, job.reason, job.detail) == ("failed", "no_done", "timeout", PINNED_DETAILS["timeout"])
            w.clean(job)
    if want("grace"):                                                             # a program that has said done and stays: the grace, then a failure that keeps nothing
        with World(M) as w:
            clock, hooks = Clock(), Hooks()
            job = w.start("noexit", idle_s=500.0, timeout_s=1000.0, clock=clock, hook=hooks, exit_grace_s=5.0)
            hooks.wait_count("done_line", 1)
            w.report()
            clock.set(5.0)
            n = hooks.count("poll")
            hooks.wait_count("poll", n + 3)
            assert job.state == "running"
            clock.set(5.001)
            w.settle(job, 10)
            assert (job.state, job.code, job.reason, job.detail) == ("failed", "engine_error", "no_exit", PINNED_DETAILS["no_exit"]), (job.state, job.code, job.reason)
            refused("engine_error", job.result)
            w.clean(job)
    if want("chatter"):                                                           # blank and invalid lines are no sign of life: lines that arrive at 40 s do not move the idle time that began at 0
        with World(M) as w:
            clock, hooks = Clock(), Hooks()
            job = w.start("hang", "--chatter", idle_s=50.0, timeout_s=1000.0, clock=clock, hook=hooks)
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            w.report()
            clock.set(40.0)
            w.touch("chat")
            wait_until(lambda: job.progress().lines >= 4 + 2 + 50, "the invalid lines")
            n = hooks.count("poll")
            hooks.wait_count("poll", n + 3)
            assert job.state == "running"
            clock.set(50.001)
            w.settle(job, 10)
            assert (job.state, job.code, job.reason) == ("failed", "no_done", "idle")
            w.clean(job)


def ok_output_bytes():
    """The number of bytes that the mode 'ok' prints (new lines included), from a plain run of the script."""
    done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(FAKE), "ok", "x.mp4"], capture_output=True, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert done.returncode == 0
    return len(done.stdout)


def chk_caps(M, only=None):
    want = part(only)
    total = ok_output_bytes()
    if want("exact"):
        with mock.patch.object(F, "MAX_OUTPUT_BYTES", total):                       # exactly the size of the output: fine
            with World(M) as w:
                job = w.settle(w.start("ok"))
                assert job.state == "done", (job.code, job.reason)
                w.clean(job)
        with mock.patch.object(F, "MAX_OUTPUT_BYTES", total - 1):                   # one byte less: too big, nothing is kept
            with World(M) as w:
                job = w.settle(w.start("ok"))
                assert (job.state, job.code) == ("failed", "output_too_big"), (job.state, job.code)
                w.report()
                w.clean(job)
    if want("flood"):
        with mock.patch.object(F, "MAX_OUTPUT_BYTES", 20000):                       # a program that never stops
            with World(M) as w:
                hooks = Hooks()
                job = w.settle(w.start("flood", hook=hooks), 15)
                assert (job.state, job.code) == ("failed", "output_too_big")
                assert [hooks.count(n) for n in ("taskkill", "kill", "terminate")] == [1, 1, 1], hooks.names            # the runner stopped it: the program did not just run into a closed pipe
                w.report()
                w.clean(job)
    if want("blank"):
        with mock.patch.object(F, "MAX_OUTPUT_BYTES", 20000):                       # empty lines cost the reader nothing: the runner counts every byte
            with World(M) as w:
                job = w.settle(w.start("flood", "--blank", clock=Clock()), 10)
                assert (job.state, job.code) == ("failed", "output_too_big")
                w.clean(job)


def chk_cancel(M, only=None):
    want = part(only)
    # every layer on its own, with a grandchild that the program started after it was put into the job
    cases = [("all", {}, True), ("taskkill", {"kill_layers": ("taskkill",), "job_object": False}, True), ("job", {"kill_layers": ("job",)}, True), ("process", {"kill_layers": ("process",), "job_object": False}, False)]
    for name, options, grandchild_gone in cases:
        if not want(name):
            continue
        with World(M) as w:
            job = w.start("hang", "--grandchild", "--gate", "go", **options)
            assert job.contained is options.get("job_object", True)
            w.touch("go")
            report = w.report()
            assert report["grandchild"] and w.procs[report["pid"]].alive() and w.procs[report["grandchild"]].alive()
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            assert job.cancel() is True
            w.settle(job)
            assert (job.state, job.code, job.text, job.reason, job.detail, job.void, job.withdrawn) == ("cancelled", None, None, "cancelled", PINNED_DETAILS["cancelled"], False, False), (name, job.state, job.code)
            refused("no_done", job.result)
            assert w.procs[report["pid"]].wait_gone(10), (name, "the program is still alive")
            if grandchild_gone:
                assert w.procs[report["grandchild"]].wait_gone(10), (name, "the grandchild is still alive")
            else:
                assert w.procs[report["grandchild"]].alive(), (name, "the grandchild is expected to survive this layer on its own")
                w.procs[report["grandchild"]].kill()
            assert job.cancel() is False
            w.clean(job)
    if want("notstopped"):                                                           # a program that no layer can stop: said so, with a way forward
        with World(M) as w:
            job = w.start("hang", kill_layers=(), job_object=False, kill_wait_s=0.5)
            report = w.report()
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            assert job.cancel() is True
            w.settle(job)
            assert (job.state, job.code, job.reason, job.detail) == ("failed", "engine_error", "not_stopped", PINNED_DETAILS["not_stopped"]), (job.state, job.code, job.reason)
            assert w.procs[report["pid"]].alive()
            w.procs[report["pid"]].kill()
            job._proc.wait(LIMIT_S)                                                  # nobody else reaps it: the Popen object of the job is the owner of the process
            w.clean(job)


def chk_grandchild(M, only=None):
    want = part(only)
    # the program ends by itself and leaves a grandchild that holds the pipe: only the job object reaches it; the run still ends well
    cases = [("job", {"kill_layers": ("job",)}, True), ("all", {}, True), ("taskkill", {"kill_layers": ("taskkill",), "job_object": False}, False)]
    for name, options, gone in cases:
        if not want(name):
            continue
        with World(M) as w:
            job = w.start("grandchild", "--gate", "go", "--hold", "hold", **options)
            w.touch("go")
            report = w.report()
            assert w.procs[report["pid"]].alive() and w.procs[report["grandchild"]].alive()
            w.touch("hold")
            w.settle(job)
            assert job.state == "done", (name, job.code, job.reason)
            assert w.procs[report["pid"]].wait_gone(10)
            if gone:
                assert w.procs[report["grandchild"]].wait_gone(10), (name, "the job object should have ended the grandchild")
            else:
                assert w.procs[report["grandchild"]].alive(), (name, "taskkill finds nothing when the program has ended: the grandchild survives (the limit that the text of the module states)")
                w.procs[report["grandchild"]].kill()
            w.clean(job)


def chk_closing(M, only=None):
    want = part(only)
    # cancel() at the moment the outcome is fixed: True before, False after; the outcome follows
    if want("before"):
        with World(M) as w:
            box, answers = [], []
            hooks = Hooks({"closing": lambda: answers.append(wait_until(lambda: box, "the job")[0].cancel())})
            job = w.start("ok", hook=hooks)
            box.append(job)
            w.settle(job)
            assert answers == [True] and job.state == "cancelled" and job.reason == "cancelled", (answers, job.state)
            refused("no_done", job.result)
            w.clean(job)
    if want("after"):
        with World(M) as w:
            box, answers = [], []
            hooks = Hooks({"decided": lambda: answers.append(wait_until(lambda: box, "the job")[0].cancel()), "finished": lambda: answers.append(wait_until(lambda: box, "the job")[0].cancel())})
            job = w.start("ok", hook=hooks)
            box.append(job)
            w.settle(job)
            assert answers == [False, False] and job.state == "done", (answers, job.state)
            w.clean(job)


def chk_withdraw(M, only=None):
    want = part(only)
    if want("running"):                                                           # the confirmation is withdrawn while the program runs: the program is stopped, no outcome is to be recorded
        with World(M) as w:
            job = w.start("hang")
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            w.report()
            assert w.gate.revoke(KEY, w.record) is True
            w.settle(job, 10)
            assert (job.state, job.code, job.reason, job.withdrawn, job.void, job.text) == ("failed", "confirmation_withdrawn", "withdrawn", True, False, F.SENTENCES["confirmation_withdrawn"]), (job.state, job.code, job.reason)
            assert job.detail == PINNED_DETAILS["withdrawn"] and job.cancel() is False
            refused("confirmation_withdrawn", job.result)
            w.clean(job)
    if want("forget"):                                                            # forget while a job runs: revoke first, then cancel (what the page's forget does): a withdrawal, not a cancel
        with World(M) as w:
            job = w.start("hang", "--grandchild")
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            w.report()
            w.gate.revoke(KEY, w.record)
            job.cancel()
            w.settle(job, 10)
            assert (job.state, job.code, job.withdrawn) == ("failed", "confirmation_withdrawn", True)
            w.clean(job)
    if want("start"):                                                             # a withdrawal that lands while the job starts (between the gate and the program): the first look of the job finds it
        with World(M) as w:
            m = w.manifest("hang", "--gate", "go")
            permit = w.permit(m)
            real = M._popen

            def revoking(argv, **kwargs):
                w.gate.revoke(KEY, w.record)
                proc = real(argv, **kwargs)
                w.procs[proc.pid] = Proc(proc.pid)
                return proc
            with mock.patch.object(M, "_popen", revoking):
                job = w.start("hang", manifest=m, permit=permit)
            w.settle(job, 10)
            assert (job.state, job.code, job.withdrawn) == ("failed", "confirmation_withdrawn", True)
            w.clean(job)
    if want("race"):                                                              # revoke and cancel from two threads at once: any end is allowed, a clean one is not optional
        with World(M) as w:
            job = w.start("hang", "--grandchild")
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            w.report()
            barrier = threading.Barrier(2)

            def revoke():
                barrier.wait()
                w.gate.revoke(KEY, w.record)

            def cancel():
                barrier.wait()
                job.cancel()
            threads = [threading.Thread(target=revoke), threading.Thread(target=cancel)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(LIMIT_S)
            w.settle(job)
            assert job.state in ("cancelled", "failed") and (job.state == "cancelled" or job.withdrawn), (job.state, job.code)
            w.clean(job)


def chk_inplace(M, only=None):
    want = part(only)
    if want("face"):                                                              # the face file is overwritten in place while the program runs (Windows allows it): the confirmation is void
        for how in ("bytes", "time"):
            with World(M) as w:
                job = w.start("slow", "--steps", "2")
                wait_until(lambda: job.progress().rows >= 1, "the first rows")
                if how == "bytes":
                    with open(w.video, "r+b") as f:
                        f.write(b"\x00" * 100)
                else:
                    info = os.stat(w.video)
                    os.utime(w.video, ns=(info.st_atime_ns, info.st_mtime_ns + 7_000_000_000))
                w.touch("step_1")
                w.settle(job)
                assert (job.state, job.code, job.void, job.withdrawn, job.reason) == ("failed", "file_changed", True, False, "file_changed"), (how, job.state, job.code, job.void)
                refused("file_changed", job.result, void=True)
                assert not w.permit_used.live() and w.gate.counts()["void"] == 1
                assert not w.gate.verdict(KEY, w.record, F.Binding(KEY, w.binding.file, w.binding.engine)).valid
                w.report()
                w.clean(job)
    if want("engine"):                                                            # the program file is changed while it runs
        with World(M) as w:
            job = w.start("slow", "--steps", "2")
            wait_until(lambda: job.progress().rows >= 1, "the first rows")
            info = os.stat(w.engine_dir / "fake_face_engine.py")
            os.utime(w.engine_dir / "fake_face_engine.py", ns=(info.st_atime_ns, info.st_mtime_ns + 7_000_000_000))
            w.touch("step_1")
            w.settle(job)
            assert (job.state, job.code, job.void, job.reason) == ("failed", "engine_changed", True, "engine_changed"), (job.state, job.code, job.void)
            refused("engine_changed", job.result, void=True)
            w.clean(job)
    if want("same"):                                                              # nothing changed: the same run passes
        with World(M) as w:
            job = w.start("slow", "--steps", "2")
            wait_until(lambda: job.progress().rows >= 1, "the first rows")
            w.touch("step_1")
            w.settle(job)
            assert job.state == "done"
            w.clean(job)


def chk_slot(M, only=None):
    want = part(only)
    if want("busy"):
        with World(M) as w:
            job = w.start("hang", "--gate", "go")
            w.touch("go")
            w.report()
            other = World(M, home=w.home)
            m2 = other.manifest("ok")
            permit2 = other.permit(m2, key="CANARY-REC-0002")
            e = refused("engine_busy", other.start, "ok", manifest=m2, permit=permit2, key="CANARY-REC-0002", status=409)
            assert isinstance(e, F.FaceError) and isinstance(e, M.BusyError) and (e.code, e.status, e.void, str(e)) == ("engine_busy", 409, False, PINNED_BUSY)
            assert not permit2.live() and M.active() is job
            job.cancel()
            w.settle(job)
            assert M.active() is None
            job2 = w.settle(w.start("ok"))                                        # the slot is free again
            assert job2.state == "done"
            w.clean(job2)
    if want("failed"):                                                            # a start that fails frees the slot: a refused start, a program that cannot be started
        with World(M) as w:
            m = w.manifest("ok")
            permit = w.permit(m)
            w.video.write_bytes(random.Random(99).randbytes(60_000))
            refused("file_changed", w.start, "ok", manifest=m, permit=permit, void=True)
            assert M.active() is None
            for error, code in ((FileNotFoundError("C:\\secret\\canary.exe"), "engine_file_missing"), (PermissionError("C:\\secret\\canary.exe"), "engine_error"), (OSError(193, "bad exe C:\\secret"), "engine_error")):
                with mock.patch.object(M, "_popen", side_effect=error):
                    e = refused(code, w.start, "ok")
                assert "secret" not in str(e) and not w.permit_used.live() and M.active() is None
                w.clean()
            job = w.settle(w.start("ok"))
            assert job.state == "done"
            w.clean(job)
    if want("thread"):                                                            # a thread that cannot be started: the program is stopped, everything is given back
        with World(M) as w:
            real_thread = threading.Thread

            class Failing(real_thread):
                def start(self):
                    if self.name == M.THREAD_NAME:
                        raise RuntimeError("can't start new thread, C:\\secret")
                    return super().start()
            calls, patch = counting_popen(M)
            try:
                with patch, mock.patch.object(M.threading, "Thread", Failing):
                    e = refused("engine_error", w.start, "hang")
                assert "secret" not in str(e) and len(calls) == 1 and not w.permit_used.live() and M.active() is None
                assert calls.procs[0].poll() is not None, "the program that was started is still running"
                w.clean()
                job = w.settle(w.start("ok"))
                assert job.state == "done"
                w.clean(job)
            finally:
                for proc in calls.procs:
                    if proc.poll() is None:
                        proc.kill()
    if want("callbacks"):                                                         # a hook or a callback that raises does not stop the run
        with World(M) as w:
            def boom(*a):
                raise RuntimeError("boom")
            job = w.settle(w.start("ok", hook=boom, on_progress=boom))
            assert job.state == "done"
            w.clean(job)


def chk_progress(M, only=None):
    want = part(only)
    if want("callbacks"):
        with mock.patch.object(M, "PROGRESS_STEP", 0.25):
            with World(M) as w:
                seen = []
                job = w.settle(w.start("ok", "--progress-spam", on_progress=lambda p: seen.append((p.state, p.fraction))))
                assert seen == [("running", 0.0), ("running", 0.25), ("running", 0.5), ("running", 0.75), ("running", 1.0), ("done", 1.0)], seen
                assert job.state == "done"
                w.clean(job)
    if want("hang"):
        with World(M) as w:
            job = w.start("hang")
            wait_until(lambda: job.progress().rows >= 4, "four rows")
            p = job.progress()
            assert (p.state, p.fraction, p.rows) == ("running", None, 4), p
            job.cancel()
            w.settle(job)
            assert job.progress().state == "cancelled" and job.progress().fraction is None
            w.report()
            w.clean(job)
    if want("done"):
        with World(M) as w:
            job = w.settle(w.start("slow"))                                          # paced by the program, with no progress line at all
            assert job.state == "done" and job.progress().fraction == 1.0, job.progress()
            w.clean(job)
    if want("slow"):
        with World(M) as w:
            job = w.start("slow", "--steps", "4")
            wait_until(lambda: job.progress().fraction == 0.25, "the first progress line")
            assert job.progress().state == "running"
            for i in (1, 2, 3):
                w.touch("step_%d" % i)
            w.settle(job)
            assert job.progress().fraction == 1.0 and job.state == "done"
            w.clean(job)


def chk_env_real(M, only=None):
    planted = {"GAZEWAKE_HOME": "canary-home", "GAZEWAKE_FEATURES": "face", "GAZEWAKE_FACE_OPTIN": "1", "PYTHONPATH": "canary-path", "PYTHONHOME": "canary-home", "PYTHONSTARTUP": "canary.py",
               "CANARY_SECRET": "canary-secret"}
    with World(M) as w, mock.patch.dict(os.environ, planted):
        job = w.settle(w.start("ok"))
        assert job.state == "done"
        report = w.report()
        names = set(report["env"])
        expected = {name.upper() for name in os.environ if name.upper() in M.ENV_ALLOWLIST} | {"PYTHONUTF8", "PYTHONDONTWRITEBYTECODE"}
        assert names == expected, sorted(names ^ expected)
        assert not [n for n in names if n.startswith("GAZEWAKE_")] and "CANARY_SECRET" not in names and "PYTHONPATH" not in names
        assert report["env_values"]["PYTHONUTF8"] == "1" and report["env_values"]["PYTHONDONTWRITEBYTECODE"] == "1"
        assert "canary-" not in json.dumps(report["env_values"])
        assert os.path.normcase(report["cwd"]) == os.path.normcase(str(w.engine_dir)), report["cwd"]
        assert report["stdin_kind"] == "char" and report["stdin_empty"] is True and report["executable"] == sys.executable
        argv = report["argv"]
        assert argv[0] == "fake_face_engine.py" and argv[-1] == os.path.realpath(w.video) and argv.count(os.path.realpath(w.video)) == 1
        everything = json.dumps(argv)
        assert str(w.scene) not in everything and "scene_canary" not in everything
        w.clean(job)


# ---------------------------------------------------------------------------------------------------------------------------------
# the hard kill: the process that runs the job dies without any clean-up; the job object still ends the program and its grandchild
# ---------------------------------------------------------------------------------------------------------------------------------
DRIVER = '''
import importlib.util, json, sys, threading
from pathlib import Path
root, tests, module_file, home = sys.argv[1:5]
sys.path.insert(0, root)
sys.path.insert(0, tests)
import test_face_engine as T
spec = importlib.util.spec_from_file_location("gazewake.face_engine_probe", module_file)
M = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = M
spec.loader.exec_module(M)
w = T.World(M, home=Path(home))
job = w.start("hang", "--grandchild", "--gate", "go", idle_s=600.0, timeout_s=3000.0)
w.touch("go")
report = w.report()
print(json.dumps({"contained": job.contained, "pid": report["pid"], "grandchild": report["grandchild"]}), flush=True)
threading.Event().wait()
'''


def chk_hard_kill(M, only=None):
    with World(M) as w:
        script = w.home / "driver.py"
        script.write_text(DRIVER, encoding="utf-8")
        module_file = getattr(M, "__file__", None) or str(SOURCE_FILE)
        driver = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(script), str(ROOT), str(ROOT / "tests"), module_file, str(w.home)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        guard = threading.Timer(LIMIT_S * 2, driver.kill)
        guard.start()
        try:
            line = driver.stdout.readline()
            assert line, "the driver ended without a word"
            info = json.loads(line)
            assert info["contained"] is True and info["grandchild"], info
            engine, grandchild = Proc(info["pid"]), Proc(info["grandchild"])
            w.procs[info["pid"]], w.procs[info["grandchild"]] = engine, grandchild
            assert engine.alive() and grandchild.alive()
            driver.kill()                                                    # no clean-up at all: only the operating system closes the handle of the job object
            driver.wait(LIMIT_S)
            assert engine.wait_gone(10), "the program survived the death of GazeWake"
            assert grandchild.wait_gone(10), "the grandchild survived the death of GazeWake"
        finally:
            guard.cancel()
            driver.kill()
            driver.wait(LIMIT_S)
            driver.stdout.close()


def chk_atexit(M, only=None):
    """The exit hook is registered once, by the first start (a module is loaded fresh so that earlier starts of the real module do not count)."""
    registered = []
    fresh = load_source(SOURCE) if M is E else M
    with mock.patch.object(fresh.atexit, "register", lambda fn, *a, **k: registered.append(fn)):
        with World(fresh) as w:
            assert registered == []
            for _ in range(2):
                w.settle(w.start("ok"))
            assert [fn.__name__ for fn in registered] == ["shutdown"], registered
            w.clean()
    with World(fresh) as w:                                                  # shutdown() stops a job that runs and waits for it; with no job it answers at once
        assert fresh.shutdown(0.1) is True
        job = w.start("hang")
        wait_until(lambda: job.progress().rows >= 4, "four rows")
        w.report()
        assert fresh.shutdown(10) is True and job.state == "cancelled"
        w.clean(job)


class _Request:
    """What face_io.EngineRequest is: five fields. The tests use a plain object with the same names, so that the runner is not tied to face_io."""

    def __init__(self, manifest, engine_dir, video_path, permit, scratch_dir):
        self.manifest, self.engine_dir, self.video_path, self.permit, self.scratch_dir = manifest, engine_dir, video_path, permit, scratch_dir

    def replace(self, **changes):
        fields = dict(manifest=self.manifest, engine_dir=self.engine_dir, video_path=self.video_path, permit=self.permit, scratch_dir=self.scratch_dir)
        fields.update(changes)
        return _Request(**fields)


def external_start(w, mode, *extra, scratch=None, idle_s=60.0, timeout_s=600.0, **options):
    """What face_io.Jobs does before it calls the runner: the Binding of the opened files, Gate.start with it, then the request. Returns (EngineJob, request)."""
    w.clear()
    manifest = w.manifest(mode, *extra, idle_s=idle_s, timeout_s=timeout_s)
    permit = w.permit(manifest)
    w.gate.start(permit, w.binding)
    w.manifest_used, w.permit_used = manifest, permit
    request = _Request(manifest, str(w.engine_dir), str(w.video), permit, scratch)
    options.setdefault("kill_wait_s", 5.0)
    ej = w.M.start_engine_job(request, **options)
    w.jobs.append(ej.job)
    return ej, request


def chk_engine_job(M, only=None):
    want = part(only)
    if want("plain"):
        with World(M) as w:
            ej, request = external_start(w, "slow", "--steps", "2")
            assert isinstance(ej, M.EngineJob) and ej.contained is True and type(ej.progress()) is float
            wait_until(lambda: ej.progress() == 0.5, "half of the rows")
            assert ej.wait(0) is False and ej.state == "running" and ej.message() is None
            wait_until(lambda: ej.rows() == 10, "the ten lines of the first half")                      # (frames 0 to 9 of 20, printed before the progress line)
            assert type(ej.rows()) is int and ej.rows() == ej.job.progress().rows
            w.touch("step_1")
            assert ej.wait(LIMIT_S) is True and ej.job.join(LIMIT_S)
            assert (ej.state, ej.code, ej.reason, ej.detail, ej.void, ej.withdrawn) == ("done", None, None, None, False, False)
            result = ej.result()
            assert isinstance(result, F.BinnedResult)
            got = series_of(result)
            for key, expected in OK_SERIES.items():
                assert same(got[key], expected), (key, got[key])
            assert ej.progress() == 1.0 and type(ej.progress()) is float and ej.message() is None and ej.cancel() is False
            assert ej.rows() == 20, "all the lines of the program are counted after the end"
            run = ej.job.result()
            assert run.binding is None and run.reported == ("fake engine", "0.1") and run.engine_text == F.engine_stamp_text(w.manifest_used)
            # the runner left the gate alone: the permit is still live and nothing was verified or ended
            assert w.permit_used.live() is True and w.gate.counts()["start"] == 1 and w.gate.counts()["verify"] == 0 and w.gate.counts()["end"] == 0
            w.gate.end(w.permit_used)
            w.clean(ej.job)
    if want("failures"):
        for mode, code in (("crash", "no_done"), ("error", "engine_error"), ("empty", "no_header"), ("garbage", "too_many_invalid_lines")):
            with World(M) as w:
                ej, request = external_start(w, mode)
                w.settle(ej.job)
                assert ej.state == "failed" and ej.code == code, (mode, ej.state, ej.code)
                refused(code, ej.result)
                says = ej.message()
                if mode == "error":
                    assert says and not says.startswith(F.ENGINE_SAYS) and M.REDACTED in says and "\x07" not in says and len(says) <= F.MAX_MESSAGE_CHARS, says
                    assert F.engine_message(says).startswith(F.ENGINE_SAYS)
                    for secret in (str(w.video), "canary_face_zzz", str(w.engine_dir), "canary_engine_dir", str(w.home)):
                        assert secret not in says, secret
                else:
                    assert says is None
                w.report()
                w.gate.end(w.permit_used)
                w.clean(ej.job)
    if want("cancel"):
        with World(M) as w:
            w.clear()
            manifest = w.manifest("hang", "--grandchild", "--gate", "go")
            permit = w.permit(manifest)
            w.gate.start(permit, w.binding)
            ej = M.start_engine_job(_Request(manifest, str(w.engine_dir), str(w.video), permit, None), kill_wait_s=5.0)
            w.jobs.append(ej.job)
            w.touch("go")
            report = w.report()
            wait_until(lambda: ej.job.progress().rows >= 4, "four rows")
            assert ej.cancel() is True
            w.settle(ej.job, 10)
            assert (ej.state, ej.code, ej.reason, ej.withdrawn) == ("cancelled", None, "cancelled", False)
            refused("no_done", ej.result)
            assert w.procs[report["pid"]].wait_gone(10) and w.procs[report["grandchild"]].wait_gone(10)
            w.gate.end(permit)
            w.clean(ej.job)
    if want("withdraw"):
        with World(M) as w:
            ej, request = external_start(w, "hang", "--grandchild")
            wait_until(lambda: ej.job.progress().rows >= 4, "four rows")
            w.report()
            w.gate.revoke(KEY, w.record)
            w.settle(ej.job, 10)
            assert (ej.state, ej.code, ej.withdrawn, ej.void) == ("failed", "confirmation_withdrawn", True, False)
            refused("confirmation_withdrawn", ej.result)
            w.clean(ej.job)
    if want("scratch"):
        with World(M) as w:
            scratch = w.home / "scratch_canary"
            scratch.mkdir()
            w.baseline = w.listing()
            ej, request = external_start(w, "ok", scratch=str(scratch))
            w.settle(ej.job)
            assert ej.state == "done"
            values = w.report()["env_values"]
            assert os.path.normcase(values["TEMP"]) == os.path.normcase(values["TMP"]) == os.path.normcase(str(scratch)), (values["TEMP"], values["TMP"])
            w.gate.end(w.permit_used)
            w.clean(ej.job)
            assert list(scratch.iterdir()) == []
    if want("refusals"):
        calls, patch = counting_popen(M)
        with patch, World(M) as w:
            manifest = w.manifest("ok")
            permit = w.permit(manifest)
            w.gate.start(permit, w.binding)
            good = _Request(manifest, str(w.engine_dir), str(w.video), permit, None)
            (w.face_dir / "v.csv").write_bytes(b"x")
            w.baseline = w.listing()
            bad = [(object(), "request_invalid"), (good.replace(permit="x"), "request_invalid"), (good.replace(video_path=5), "request_invalid"), (good.replace(engine_dir=5), "request_invalid"),
                   (good.replace(scratch_dir=5), "request_invalid"), (good.replace(video_path=str(w.scene)), "request_invalid"), (good.replace(video_path=str(w.face_dir / "v.csv")), "request_invalid"),
                   (good.replace(scratch_dir=str(w.home / "no such folder")), "request_invalid"), (good.replace(engine_dir=str(w.home / "nowhere")), "engine_file_missing"),
                   (good.replace(manifest=manifest._replace(output="csv")), "output_unsupported"), (good.replace(manifest=manifest._replace(name="A\x07B")), "manifest_invalid"),
                   (good.replace(manifest="text"), "request_invalid"), (good.replace(manifest=manifest._replace(command=("{python}", "run.bat", "{video}"))), "command_extension")]
            for request, code in bad:
                refused(code, M.start_engine_job, request)
                assert permit.live() and M.active() is None, "the runner must leave the permit to its owner"
            refused("request_invalid", M.start_engine_job, good, start_ns="0")
            refused("request_invalid", M.start_engine_job, good, poll_s=-1)
            assert calls == []
            w.gate.revoke(KEY, w.record)                                           # a permit that is dead: the sentence of a withdrawal, and nothing starts
            refused("confirmation_withdrawn", M.start_engine_job, good)
            assert calls == [] and M.active() is None
            w.clean()
        with World(M) as w:                                                        # one job at a time
            ej, request = external_start(w, "hang", "--gate", "go")
            other = World(M, home=w.home)
            m2 = other.manifest("ok")
            p2 = other.permit(m2, key="CANARY-REC-0002")
            other.gate.start(p2, other.binding)
            e = refused("engine_busy", M.start_engine_job, _Request(m2, str(w.engine_dir), str(w.video), p2, None), status=409)
            assert isinstance(e, M.BusyError) and p2.live()
            w.touch("go")
            w.report()
            ej.cancel()
            w.settle(ej.job)
            w.gate.end(w.permit_used)
            w.clean(ej.job)


def part_of(fn, *names):
    return lambda M: fn(M, only=names)


CENTRAL = {
    "environment": chk_environment, "lines": chk_lines, "hide": chk_hide, "places": chk_places, "paths": chk_paths, "engine_files": chk_engine_files, "read_manifest": chk_read_manifest,
    "refusal_gate": part_of(chk_refusals, "gate"), "refusal_used": part_of(chk_refusals, "used"), "refusal_scene": part_of(chk_refusals, "scene"), "refusal_paths": part_of(chk_refusals, "paths"),
    "refusal_forged": part_of(chk_refusals, "forged"), "refusal_arguments": part_of(chk_refusals, "arguments"),
    "run_plain": part_of(chk_run_ok, "plain"), "run_start_ns": part_of(chk_run_ok, "start_ns"), "run_scale": part_of(chk_run_ok, "scale"), "run_newline": part_of(chk_run_ok, "newline"),
    "failures_exit": part_of(chk_failures, "crash", "exit4"), "failures_lines": part_of(chk_failures, "garbage", "huge", "empty", "error"), "tolerant": chk_tolerant,
    "messages_hidden": part_of(chk_messages, "hidden"), "messages_long": part_of(chk_messages, "long", "short"), "messages_straddle": part_of(chk_messages, "straddle"),
    "limit_idle": part_of(chk_limits, "idle"), "limit_timeout": part_of(chk_limits, "timeout"), "limit_grace": part_of(chk_limits, "grace"), "limit_chatter": part_of(chk_limits, "chatter"),
    "caps_exact": part_of(chk_caps, "exact"), "caps_flood": part_of(chk_caps, "flood"), "caps_blank": part_of(chk_caps, "blank"),
    "cancel_all": part_of(chk_cancel, "all"), "cancel_taskkill": part_of(chk_cancel, "taskkill"), "cancel_job": part_of(chk_cancel, "job"), "cancel_process": part_of(chk_cancel, "process"),
    "cancel_notstopped": part_of(chk_cancel, "notstopped"), "grandchild_job": part_of(chk_grandchild, "job"), "grandchild_limit": part_of(chk_grandchild, "taskkill"),
    "closing_before": part_of(chk_closing, "before"), "closing_after": part_of(chk_closing, "after"),
    "withdraw_running": part_of(chk_withdraw, "running"), "withdraw_forget": part_of(chk_withdraw, "forget"), "withdraw_start": part_of(chk_withdraw, "start"),
    "inplace_face": part_of(chk_inplace, "face"), "inplace_engine": part_of(chk_inplace, "engine"),
    "slot_busy": part_of(chk_slot, "busy"), "slot_failed": part_of(chk_slot, "failed"), "slot_thread": part_of(chk_slot, "thread"),
    "progress_callbacks": part_of(chk_progress, "callbacks"), "progress_done": part_of(chk_progress, "done"), "env_real": chk_env_real,
    "engine_job_plain": part_of(chk_engine_job, "plain", "failures"), "engine_job_cancel": part_of(chk_engine_job, "cancel"), "engine_job_withdraw": part_of(chk_engine_job, "withdraw"),
    "engine_job_scratch": part_of(chk_engine_job, "scratch"), "engine_job_refusals": part_of(chk_engine_job, "refusals"), "hard_kill": chk_hard_kill, "atexit": chk_atexit,
}
# checks that are not aimed at by a mutant of their own: they run the whole path with the other parts of the runner in place (every mutant above is caught by a check that names it)
NO_MUTANT = {"tolerant", "grandchild_limit", "refusal_used", "refusal_arguments"}


# ---------------------------------------------------------------------------------------------------------------------------------
# tests of the real module
# ---------------------------------------------------------------------------------------------------------------------------------
class Pure(unittest.TestCase):
    def test_the_environment_of_the_program_is_an_allowlist(self):
        chk_environment(E)

    def test_lines_are_split_and_the_limit_holds_on_both_sides(self):
        chk_lines(E)

    def test_every_folder_above_what_a_program_is_given_is_hidden_in_its_words(self):
        chk_places(E)

    def test_known_paths_are_hidden_in_the_words_of_a_program(self):
        chk_hide(E)

    def test_the_constants_and_sentences_are_pinned(self):
        self.assertEqual((E.THREAD_NAME, E.MANIFEST_FILE, E.STATES, E.KILL_LAYERS, E.POLL_S, E.READ_CHUNK, E.EXIT_GRACE_S, E.KILL_WAIT_S, E.TASKKILL_WAIT_S, E.PROGRESS_STEP, E.REDACTED),
                         ("gazewake-face-engine", "engine.json", ("running", "done", "failed", "cancelled"), ("taskkill", "process", "job"), 0.02, 65536, 30.0, 10.0, 15, 0.01, "(hidden)"))
        self.assertEqual(E.DETAILS, PINNED_DETAILS)
        self.assertEqual(E.BUSY_TEXT, PINNED_BUSY)
        e = E.BusyError()
        self.assertIsInstance(e, F.FaceError)
        self.assertIsInstance(e, ValueError)
        self.assertEqual((e.code, e.status, e.void, str(e)), ("engine_busy", 409, False, PINNED_BUSY))
        self.assertNotIn("engine_busy", F.CODES)

    def test_every_failure_uses_a_code_that_face_knows_and_a_status_a_route_can_answer(self):
        found = set(re.findall(r'(?:FaceError|_Stop)\("([a-z_]+)"', SOURCE))
        self.assertTrue(found <= set(F.CODES), found - set(F.CODES))
        for code in found:
            self.assertIn(F.STATUS_OF_CODE[code], (400, 409, 412, 413))
        for detail in E.DETAILS.values():
            self.assertEqual(O.wording_problems(detail), [])
            self.assertEqual(O.hedge_problems(detail), [])
        self.assertEqual(O.wording_problems(E.BUSY_TEXT), [])

    def test_the_wording_lint_would_catch_a_detail_that_interprets_or_names_a_feeling(self):
        self.assertNotEqual(O.hedge_problems("The program stopped because of a fault."), [])
        self.assertNotEqual(O.wording_problems("The program stopped because it was stressed."), [])

    def test_the_public_names_and_shapes(self):
        import inspect
        exported = set(E.__all__)
        self.assertEqual(len(E.__all__), len(exported))
        self.assertEqual(sorted(n for n in exported if not hasattr(E, n)), [])
        public = {n for n, v in vars(E).items() if not n.startswith("_") and ((isinstance(v, (types.FunctionType, type)) and getattr(v, "__module__", "") == E.__name__) or n.isupper())}
        self.assertEqual(sorted(public - exported), [], "a public name that is not in __all__")
        self.assertEqual(E.Progress._fields, ("state", "fraction", "rows", "lines", "invalid_lines"))
        self.assertEqual(E.RunResult._fields, ("result", "binding", "engine_text", "reported"))
        sig = inspect.signature(E.start)
        positional = [n for n, p in sig.parameters.items() if p.kind is p.POSITIONAL_OR_KEYWORD]
        keyword_only = {n for n, p in sig.parameters.items() if p.kind is p.KEYWORD_ONLY}
        self.assertEqual(positional, ["manifest", "face_file_path", "confirmation_check", "on_progress"])
        self.assertEqual(keyword_only, {"face_folder", "engine_dir", "key", "gate", "permit", "python", "start_ns", "clock", "hook", "job_object", "kill_layers", "poll_s", "exit_grace_s", "kill_wait_s"})
        for name in ("face_folder", "engine_dir", "key", "gate", "permit"):
            self.assertIs(sig.parameters[name].default, inspect.Parameter.empty)
        job_names = {n for n in dir(E.Job) if not n.startswith("_")}
        self.assertEqual(job_names, {"state", "code", "text", "reason", "detail", "void", "withdrawn", "says", "message", "reported", "contained", "progress", "wait", "join", "cancel", "result"})
        engine_job_names = {n for n in dir(E.EngineJob) if not n.startswith("_")}
        self.assertEqual(engine_job_names, {"job", "state", "code", "reason", "detail", "void", "withdrawn", "contained", "progress", "rows", "cancel", "wait", "join", "result", "message"})
        sig = inspect.signature(E.start_engine_job)
        self.assertEqual([n for n, p in sig.parameters.items() if p.kind is p.POSITIONAL_OR_KEYWORD], ["request"])
        self.assertEqual({n for n, p in sig.parameters.items() if p.kind is p.KEYWORD_ONLY}, {"python", "start_ns", "clock", "hook", "job_object", "kill_layers", "poll_s", "exit_grace_s", "kill_wait_s"})
        self.assertEqual(list(inspect.signature(E.child_environment).parameters), ["environ", "scratch"])
        self.assertEqual(list(inspect.signature(E.engine_stamp).parameters), ["manifest", "engine_dir"])
        self.assertEqual(list(inspect.signature(E.read_manifest).parameters), ["engine_dir"])
        self.assertEqual(list(inspect.signature(E.check_face_path).parameters), ["face_folder", "face_file_path"])

    def test_the_job_object_structure_has_the_size_that_the_documentation_gives(self):
        self.assertEqual(ctypes.sizeof(E._IoCounters), 48)
        self.assertEqual(ctypes.sizeof(E._BasicLimits), 64 if ctypes.sizeof(ctypes.c_void_p) == 8 else 48)
        self.assertEqual(ctypes.sizeof(E._ExtendedLimits), 144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
        self.assertEqual(E._EXTENDED_LIMITS_SIZE, ctypes.sizeof(E._ExtendedLimits))
        self.assertEqual((E._JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, E._JOB_KILL_ON_JOB_CLOSE), (9, 0x2000))
        with mock.patch.object(E, "_EXTENDED_LIMITS_SIZE", 1):                    # a size that does not match: no job object is made
            self.assertIsNone(E._contain(os.getpid()))

    def test_the_hand_worked_expectations_agree_with_the_independent_oracle(self):
        lines = []
        for k in range(20):
            found = k not in (7, 9)
            conf = Fraction(1, 5) if k == 8 else Fraction(9, 10)
            values = [Fraction(k % 5), Fraction(5, 2), Fraction(k, 10), Fraction(k % 2)]
            lines.append((k * 100_000, found, conf, values))
        first, bins = O.oracle_bins(lines, [(0, 5)] * 3 + [(0, 1)])
        steps, cols, share = O.expected_series(first, bins, 4)
        for expected, actual in zip(cols + [share], OK_SERIES.values()):
            self.assertTrue(same(actual, expected), (actual, expected))
        self.assertEqual(steps, list(range(10)))
        scaled = [(t, f, c, v) for (t, f, c, v) in lines]
        first, bins = O.oracle_bins(scaled, [(0, 2), (0, 2), (0, 2), (0, 1)])
        steps, cols, share = O.expected_series(first, bins, 4)
        self.assertTrue(same([0.5, 2.0, 0.0, 1.0, NAN, 0.5, 2.0, 0.0, 1.5, NAN], cols[0]), cols[0])
        self.assertTrue(same([NAN] * 10, cols[1]))
        # the other fixtures: lines dropped by the format (strings: frames 4, 6, 8, 11; decreasing: frames 5, 12) leave the others in place
        for dropped, series in (({4, 6, 8, 11}, STRINGS_SERIES), ({5, 12}, DECREASING_SERIES)):
            kept = [line for k, line in enumerate(lines) if k not in dropped]
            first, bins = O.oracle_bins(kept, [(0, 5)] * 3 + [(0, 1)])
            steps, cols, share = O.expected_series(first, bins, 4)
            for expected, actual in zip(cols + [share], series.values()):
                self.assertTrue(same(actual, expected), (actual, expected))
        # badrange: the frames 2 (AU01 beyond the scale), 3 (AU06), 4 (AU12_r not finite) lose one value each, the frame 5 loses its confidence
        edit = []
        for k, (t, f, c, v) in enumerate(lines):
            v = list(v)
            if k == 2:
                v[0] = None
            elif k == 3:
                v[1] = None
            elif k == 4:
                v[2] = None
            elif k == 5:
                f = False
            edit.append((t, f, c, v))
        first, bins = O.oracle_bins(edit, [(0, 5)] * 3 + [(0, 1)])
        steps, cols, share = O.expected_series(first, bins, 4)
        for expected, actual in zip(cols + [share], BADRANGE_SERIES.values()):
            self.assertTrue(same(actual, expected), (actual, expected))


@unittest.skipUnless(WINDOWS, "directory junctions are made with mklink")
class PureWithFiles(unittest.TestCase):
    def test_the_face_path_is_a_video_directly_inside_a_folder_named_face_camera(self):
        chk_paths(E)

    def test_the_files_of_the_program_are_opened_and_stamped_and_must_be_plain_files_inside_its_folder(self):
        chk_engine_files(E)

    def test_the_description_of_a_program_is_read_strictly(self):
        chk_read_manifest(E)


@unittest.skipUnless(WINDOWS, "the runner is exercised on Windows (job object, taskkill)")
class Processes(unittest.TestCase):
    """Every central check once on the real module (the checks are the same functions that Mutations runs on the changed copies)."""

    def run_check(self, name):
        CENTRAL[name](E)

    def test_every_refusal_starts_nothing(self):
        for name in ("refusal_gate", "refusal_used", "refusal_scene", "refusal_paths", "refusal_forged", "refusal_arguments"):
            with self.subTest(name):
                self.run_check(name)

    def test_the_mode_ok_gives_the_hand_computed_numbers(self):
        for name in ("run_plain", "run_start_ns", "run_scale", "run_newline"):
            with self.subTest(name):
                self.run_check(name)

    def test_failures_leave_nothing_and_say_why_with_a_code_that_face_knows(self):
        self.run_check("failures_exit")
        self.run_check("failures_lines")

    def test_lines_that_do_not_follow_the_format_are_left_out_and_nothing_foreign_reaches_the_result(self):
        self.run_check("tolerant")

    def test_the_words_of_a_program_are_limited_hidden_and_plain(self):
        self.run_check("messages_hidden")
        self.run_check("messages_long")
        self.run_check("messages_straddle")

    def test_the_time_limits_hold_exactly_and_blank_lines_are_no_sign_of_life(self):
        for name in ("limit_idle", "limit_timeout", "limit_grace", "limit_chatter"):
            with self.subTest(name):
                self.run_check(name)

    def test_the_output_is_capped_in_bytes_exactly(self):
        for name in ("caps_exact", "caps_flood", "caps_blank"):
            with self.subTest(name):
                self.run_check(name)

    def test_cancel_stops_the_program_and_what_it_started_layer_by_layer(self):
        for name in ("cancel_all", "cancel_taskkill", "cancel_job", "cancel_process", "cancel_notstopped"):
            with self.subTest(name):
                self.run_check(name)

    def test_a_grandchild_that_outlives_the_program_is_ended_by_the_job_object_alone(self):
        chk_grandchild(E)

    def test_cancel_before_the_outcome_is_fixed_wins_and_after_it_does_not(self):
        chk_closing(E)

    def test_a_withdrawal_stops_the_program_and_is_never_a_cancel(self):
        chk_withdraw(E)

    def test_a_file_that_is_changed_in_place_voids_the_confirmation_and_nothing_is_kept(self):
        chk_inplace(E)

    def test_one_job_at_a_time_and_every_failed_start_frees_everything(self):
        chk_slot(E)

    def test_progress_is_reported_and_read(self):
        chk_progress(E)

    def test_the_program_gets_an_allowlist_environment_the_engine_folder_and_the_face_file_only(self):
        chk_env_real(E)

    def test_the_death_of_gazewake_ends_the_program_and_its_grandchild(self):
        chk_hard_kill(E)

    def test_the_hook_of_face_io_runs_a_program_and_leaves_the_gate_to_its_caller(self):
        for name in ("engine_job_plain", "engine_job_cancel", "engine_job_withdraw", "engine_job_scratch", "engine_job_refusals"):
            with self.subTest(name):
                self.run_check(name)

    def test_the_request_has_the_fields_that_face_io_gives_it(self):
        try:
            from gazewake import face_io
        except ImportError:
            self.skipTest("gazewake/face_io.py is not there")
        self.assertEqual(face_io.EngineRequest._fields, ("manifest", "engine_dir", "video_path", "permit", "scratch_dir"))
        self.assertEqual(list(vars(_Request(1, 2, 3, 4, 5))), list(face_io.EngineRequest._fields))

    def test_the_exit_hook_is_registered_once_and_shutdown_stops_a_running_job(self):
        chk_atexit(E)

    def test_the_fake_engine_has_the_fifteen_modes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("fake_face_engine_probe", FAKE)
        fake = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fake)
        self.assertEqual(len(fake.MODES), 15)
        self.assertEqual(set(fake.MODES), {"ok", "crash", "garbage", "flood", "leak", "badrange", "hang", "noexit", "grandchild", "slow", "empty", "decreasing", "strings", "huge", "error"})
        self.assertTrue(all(ord(c) < 128 for c in FAKE.read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------------------------------------------------------------
# the guard: the runner is the one face file that may start a program, and it touches nothing else
# ---------------------------------------------------------------------------------------------------------------------------------
class SourceGuard(unittest.TestCase):
    NAME = "gazewake/face_engine.py"

    def test_the_runner_passes_the_guard_with_subprocess_and_ctypes_allowed_and_only_then(self):
        self.assertEqual(O.source_problems(SOURCE, self.NAME, allow=("subprocess", "ctypes")), [])
        found = " ".join(O.source_problems(SOURCE, self.NAME))
        self.assertIn("imports subprocess", found)
        self.assertIn("imports ctypes", found)
        self.assertEqual(O.RUNNER_FILE, self.NAME)

    def test_the_guard_fails_on_planted_sources(self):
        allow = ("subprocess", "ctypes")
        planted = ["import socket\n", "import ssl\n", "import urllib.request\n", "from http import client\n", "import http.client\n", "import ftplib\n", "import smtplib\n", "import asyncio\n",
                   "import selectors\n", "import multiprocessing\n", "import cv2\n", "import numpy\n", "import mediapipe as mp\n", "import openface\n", "import yaml\n", "from cv2 import imread\n",
                   "x = __import__('socket')\n", "import importlib\nimportlib.import_module('ssl')\n", "exec('1')\n", "eval('1')\n", "y = compile('1', 'f', 'exec')\n", "# a socket in a comment\n",
                   "# the word consent\n", "z = 'urllib'\n"]
        for text in planted:
            with self.subTest(text):
                self.assertNotEqual(O.source_problems(SOURCE + "\n" + text, self.NAME, allow=allow), [], text)
        for text in ("import json\n", "import os\n", "import re\nx = re.compile('a')\n", "# a plain comment\n"):
            self.assertEqual(O.source_problems(SOURCE + "\n" + text, self.NAME, allow=allow), [], text)

    def test_only_the_runner_file_of_the_real_tree_may_start_programs_and_a_planted_tree_is_caught(self):
        self.assertEqual(O.tree_problems(ROOT), {})
        self.assertIn(self.NAME, O.face_module_files(ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "gazewake").mkdir()
            shutil.copy(SOURCE_FILE, root / "gazewake" / "face_engine.py")
            (root / "gazewake" / "face_other.py").write_text("import subprocess\n", encoding="utf-8")
            (root / "gazewake" / "api_face_x.py").write_text("import ctypes\n", encoding="utf-8")
            (root / "gazewake" / "face_clean.py").write_text("import json\n", encoding="utf-8")
            problems = O.tree_problems(root)
            self.assertEqual(sorted(problems), ["gazewake/api_face_x.py", "gazewake/face_other.py"])

    def test_programs_are_started_in_two_places_only_and_never_through_a_shell(self):
        tree = ast.parse(SOURCE)
        starts = []
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                        owner = node.func.value
                        if isinstance(owner, ast.Name) and ((owner.id == "subprocess" and node.func.attr in ("Popen", "run", "call", "check_call", "check_output", "getoutput", "getstatusoutput"))
                                                           or (owner.id == "os" and (node.func.attr in ("system", "popen", "startfile") or node.func.attr.startswith(("spawn", "exec", "posix_spawn"))))):
                            starts.append((fn.name, f"{owner.id}.{node.func.attr}"))
                    if isinstance(node, ast.keyword) and node.arg == "shell":
                        self.assertIsInstance(node.value, ast.Constant)
                        self.assertIs(node.value.value, False)
        shells = [v for node in ast.walk(tree) if isinstance(node, ast.Dict) for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == "shell"]
        self.assertEqual(len(shells), 1)
        self.assertIsInstance(shells[0], ast.Constant)
        self.assertIs(shells[0].value, False)
        self.assertEqual(sorted(set(starts)), [("_external_kill", "subprocess.run"), ("_popen", "subprocess.Popen")])
        self.assertEqual(len(starts), 2)
        self.assertNotIn("shell=True", SOURCE)

    def test_the_environment_is_read_in_two_places_only(self):
        tree = ast.parse(SOURCE)
        used = []
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os" and node.attr == "environ":
                        used.append(fn.name)
        self.assertEqual(sorted(used), ["_external_kill", "child_environment"])

    def test_the_file_is_ascii_has_no_banned_word_and_passes_the_data_check(self):
        self.assertTrue(all(ord(c) < 128 for c in SOURCE))
        self.assertEqual(O.raw_problems(SOURCE), [])
        for path in (FAKE, Path(__file__).resolve()):
            text = path.read_text(encoding="utf-8")
            self.assertTrue(all(ord(c) < 128 for c in text), path.name)
        with tempfile.TemporaryDirectory() as tmp:
            for path in (SOURCE_FILE, FAKE, Path(__file__).resolve()):
                shutil.copy(path, Path(tmp) / path.name)
            self.assertEqual(check_staged.scan_folder(Path(tmp)), 0)

    def test_no_engine_and_no_picture_library_is_named_in_the_code(self):
        code = [line for line in SOURCE.splitlines() if not line.strip().startswith("#")]
        body = "\n".join(code[code.index("from __future__ import annotations"):])
        for word in ("openface", "feat", "hsemotion", "deepface", "mediapipe", "dlib", "cv2", "onnx", "torch", "weights"):
            self.assertNotRegex(body, r"(?i)\b" + word + r"\b", word)

    def test_the_runner_is_not_imported_by_anything_but_a_face_module(self):
        for path in (ROOT / "gazewake").glob("*.py"):
            if path.name.startswith(("face", "api_face")):
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?m)^\s*(?:from\s+\.\s+import\s+face_engine|from\s+\.face_engine|import\s+gazewake\.face_engine|from\s+gazewake\.face_engine)", path.name)


class Quiet(unittest.TestCase):
    CODE = """
import atexit, sys, threading, os
before = (threading.active_count(), atexit._ncallbacks(), sorted(os.listdir('.')))
import gazewake.face_engine as E
after = (threading.active_count(), atexit._ncallbacks(), sorted(os.listdir('.')))
bad = sorted(m for m in ('socket', 'ssl', 'urllib', 'http', 'ftplib', 'smtplib', 'asyncio', 'selectors', 'multiprocessing', 'cv2', 'numpy', 'webbrowser') if m in sys.modules)
print('quiet' if before == after and E.active() is None and not bad else ('not quiet', before, after, bad))
"""

    def run_fresh(self, code, **env):
        with tempfile.TemporaryDirectory() as tmp:
            environ = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GAZEWAKE_", "PYTHON"))}
            environ.update(GAZEWAKE_HOME=str(Path(tmp) / "home"), **env)
            done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, cwd=tmp, env=environ, stdin=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=120)
            return done.stdout.strip(), done.stderr.strip(), sorted(os.listdir(tmp))

    def test_importing_the_runner_starts_nothing_prints_nothing_and_leaves_no_file(self):
        out, err, files = self.run_fresh(f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + self.CODE)
        self.assertEqual((out, err, files), ("quiet", "", []))

    def test_with_the_switch_off_the_server_and_the_routes_do_not_import_the_runner(self):
        code = f"import sys; sys.path.insert(0, {str(ROOT)!r})\nimport gazewake.features, gazewake.routes, gazewake.server\nprint(sorted(m for m in sys.modules if m.startswith('gazewake.face') or m.startswith('gazewake.api_face')))\n"
        out, err, files = self.run_fresh(code)
        self.assertEqual((out, err), ("[]", ""))


# ---------------------------------------------------------------------------------------------------------------------------------
# the harness: the checks are worth something only if they can fail
# ---------------------------------------------------------------------------------------------------------------------------------
_MUTANT_DIR = None
_MUTANT_COUNT = 0


def load_source(text):
    """A module made from source text (named like the runner, in the package of the runner), written to a scratch file so that a driver process can load the same text."""
    global _MUTANT_DIR, _MUTANT_COUNT
    if _MUTANT_DIR is None:
        _MUTANT_DIR = tempfile.TemporaryDirectory(prefix="gw_face_mutants_")
    _MUTANT_COUNT += 1
    path = Path(_MUTANT_DIR.name) / f"face_engine_mutant_{_MUTANT_COUNT}.py"
    path.write_text(text, encoding="utf-8", newline="\n")
    module = types.ModuleType("gazewake.face_engine_mutant")
    module.__package__ = "gazewake"
    module.__file__ = str(path)
    sys.modules[module.__name__] = module                                        # a NamedTuple looks its module up by name
    try:
        exec(compile(text, str(path), "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    return load_source(SOURCE.replace(needle, replacement))


def caught(exc) -> bool:
    """A mutant counts as caught only when the check SAYS so: an AssertionError, or a FaceError that the mutant raised where the check wanted none. A NameError, an AttributeError or a TypeError
    means that the mutant is broken, not that the check noticed anything."""
    return isinstance(exc, (AssertionError, F.FaceError))


MUTATIONS = [
    # --- the environment of the program
    ("environment", 'name.upper() in _ENV_SET and ', ''),
    ("environment", '    out.update(ENV_FIXED)\n', '    pass\n'),
    ("environment", r' and "\x00" not in value:', ':'),
    ("environment", 'ENV_ALLOWLIST = ("SYSTEMROOT", "WINDIR", "PATH", ', 'ENV_ALLOWLIST = ("SYSTEMROOT", "WINDIR", '),
    ("environment", '("PYTHONDONTWRITEBYTECODE", "1"))', '("PYTHONDONTWRITEBYTECODE", "0"))'),
    ("env_real", '"env": child_environment(scratch=scratch),', '"env": dict(os.environ),'),
    ("env_real", 'options = {"cwd": root, ', 'options = {"cwd": None, '),
    ("env_real", '"stdin": subprocess.DEVNULL, "stdout"', '"stdin": subprocess.PIPE, "stdout"'),
    # --- lines
    ("messages_long", 'self._says = self._hide(event.value)[:face.MAX_MESSAGE_CHARS].strip()', 'self._says = self._hide(event.value)'),
    ("messages_long", 'self._says = self._hide(event.value)[:face.MAX_MESSAGE_CHARS].strip()', 'self._says = self._hide(event.value)[:face.MAX_MESSAGE_CHARS + 1].strip()'),
    ("messages_straddle", 'self._says = self._hide(event.value)[:face.MAX_MESSAGE_CHARS].strip()', 'self._says = self._hide(event.value[:face.MAX_MESSAGE_CHARS]).strip()'),
    ("lines", 'if len(self._pending) > limit or any(len(part) > limit for part in parts):', 'if len(self._pending) > limit:'),
    ("lines", 'if len(self._pending) > limit or any(len(part) > limit for part in parts):', 'if any(len(part) > limit for part in parts):'),
    ("lines", 'if len(self._pending) > limit or any(', 'if len(self._pending) >= limit or any('),
    ("lines", 'any(len(part) > limit for part in parts)', 'any(len(part) >= limit for part in parts)'),
    ("lines", 'parts = (self._pending + chunk).split(b"\\n")', 'parts = chunk.split(b"\\n")'),
    ("lines", 'rest, self._pending = self._pending, b""', 'rest = self._pending'),
    # --- the places that the words of a program may not name
    ("places", '    for path in (real, root, scratch):\n        while type(path) is str and path:', '    for path in (real, root):\n        while type(path) is str and path:'),
    ("places", '            if parent == path or not os.path.splitdrive(parent)[1].strip("\\\\/"):', '            if parent == path:'),
    ("places", '            places.append(parent)\n            path = parent', '            places.append(parent)\n            break'),
    ("places", '    places += [env.get(name) for name in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP")]', '    places += []'),
    # --- hidden paths
    ("hide", 'len(secret) >= _MIN_SECRET', 'len(secret) >= 1'),
    ("hide", 'reverse=True)), re.IGNORECASE)', 'reverse=True)))'),
    ("hide", 'key=len, reverse=True', 'key=len'),
    ("hide", r'secret.replace("\\", "/"), ', ''),
    ("hide", r'back, back.replace("\\", "\\\\")))', 'back))'),
    ("hide", r'back, back.replace("\\", "\\\\")))', r'back, back.replace("\\", "\\\\\\\\")))'),
    ("hide", r'back = secret.replace("/", "\\")', 'back = secret'),
    ("hide", 'pattern.sub(REDACTED, text)', 'pattern.sub("", text)'),
    ("messages_hidden", 'self._says = self._hide(event.value)', 'self._says = event.value'),
    # --- the face path and the files of the program
    ("paths", ' or os.path.normcase(os.path.dirname(real)) != os.path.normcase(folder):', ':'),
    ("paths", 'os.path.basename(folder).lower() != face.FACE_FOLDER or ', ''),
    ("paths", 'if os.path.splitext(real)[1].lower() not in face.VIDEO_SUFFIXES:', 'if False:'),
    ("engine_files", 'if not _inside(path, root) or os.path.normcase(path) == os.path.normcase(root):', 'if os.path.normcase(path) == os.path.normcase(root):'),
    ("engine_files", 'infos.append((info.st_size, info.st_mtime_ns))', 'infos.append((info.st_size, 0))'),
    ("read_manifest", 'if len(raw) > face.MAX_MANIFEST_BYTES:', 'if len(raw) >= face.MAX_MANIFEST_BYTES:'),
    ("read_manifest", 'parse_constant=_reject_constant, ', ''),
    ("read_manifest", ', object_pairs_hook=_no_duplicates)', ')'),
    # --- refusals: nothing starts
    ("refusal_gate", '        gate.start(permit, binding)\n', '        pass\n'),
    ("refusal_gate", 'raise FaceError("confirmation_withdrawn") if error.code == "not_confirmed" else error', 'raise error'),
    ("refusal_gate", 'raise FaceError("confirmation_withdrawn") if error.code == "not_confirmed" else error', 'raise FaceError("confirmation_withdrawn")'),
    ("engine_job_refusals", 'raise FaceError("confirmation_withdrawn") if error.code == "not_confirmed" else error', 'raise error'),
    ("refusal_scene", '            confirmation_check(fingerprint, real)\n', '            pass\n'),
    ("refusal_scene", 'confirmation_check(fingerprint, real)', 'confirmation_check(real, fingerprint)'),
    ("refusal_forged", 'if not judged.usable or judged.manifest != manifest:', 'if not judged.usable:'),
    ("refusal_paths", 'real = check_face_path(face_folder, face_file_path)', 'real = os.path.realpath(face_file_path)'),
    ("slot_busy", '        _reserve()\n    except BaseException:', '        pass\n    except BaseException:'),
    ("slot_busy", '        if _active is job:', '        if False:'),
    ("slot_busy", 'self.status = 409', 'self.status = 403'),
    ("slot_failed", '            _unreserve()\n\n\n# ---', '            pass\n\n\n# ---'),
    ("slot_thread", '            _abandon(proc, jobh, kill_layers)', '            pass'),
    ("run_plain", 'job._thread = thread', 'pass'),
    ("run_plain", '                    self._gate.end(self._permit)\n', '                    pass\n'),
    ("run_plain", '            _release(self)\n', '            pass\n'),
    ("run_plain", 'face.engine_stamp_text(manifest), self.reported))', '"", self.reported))'),
    ("run_start_ns", 'return face.JsonlReader(permit, scale=manifest.scale, start_ns=start_ns)', 'return face.JsonlReader(permit, scale=manifest.scale, start_ns=0)'),
    ("run_scale", 'return face.JsonlReader(permit, scale=manifest.scale, start_ns=start_ns)', 'return face.JsonlReader(permit, scale=face.DEFAULT_SCALE, start_ns=start_ns)'),
    ("run_newline", '        if rest:\n            self._feed(rest)', '        if False:\n            self._feed(rest)'),
    # --- the end of a run
    ("failures_exit", '        if self._proc.returncode != 0:', '        if False:'),
    ("failures_lines", '            raise FaceError("engine_error")\n\n    def _consume', '            pass\n\n    def _consume'),
    ("failures_exit", 'raise _Stop("engine_error" if self._done_seen else "no_done", "exit_code")', 'raise _Stop("no_done" if self._done_seen else "engine_error", "exit_code")'),
    ("limit_timeout", 'if now - self._started > manifest.timeout_s:', 'if now - self._started >= manifest.timeout_s:'),
    ("limit_idle", 'if now - self._last_event > manifest.idle_s:', 'if now - self._last_event >= manifest.idle_s:'),
    ("limit_grace", 'elif now - self._done_at > self._exit_grace_s:', 'elif now - self._done_at >= self._exit_grace_s:'),
    ("limit_grace", 'elif now - self._done_at > self._exit_grace_s:', 'elif False:'),
    ("limit_chatter", 'if kind in ("hello", "header", "row", "progress", "done", "error"):', 'if True:'),
    ("caps_exact", 'if self._raw > face.MAX_OUTPUT_BYTES:', 'if self._raw >= face.MAX_OUTPUT_BYTES:'),
    ("caps_blank", 'if self._raw > face.MAX_OUTPUT_BYTES:', 'if False:'),
    ("caps_exact", 'self._raw += len(chunk)', 'self._raw += 0'),
    ("caps_flood", '            self._kill()\n            try:', '            pass\n            try:'),
    # --- cancel, withdrawal, the layers
    ("cancel_taskkill", '        if alive and "taskkill" in layers:', '        if False:'),
    ("cancel_process", '        if alive and "process" in layers:', '        if False:'),
    ("cancel_job", '        if "job" in layers and self._jobh is not None:', '        if False:'),
    ("cancel_all", 'jobh = _contain(proc.pid) if job_object else None', 'jobh = None'),
    ("cancel_all", '            self._kill()\n            try:', '            pass\n            try:'),
    ("cancel_notstopped", 'except subprocess.TimeoutExpired:\n                self._not_stopped = True', 'except subprocess.TimeoutExpired:\n                pass'),
    ("grandchild_job", 'jobh = _contain(proc.pid) if job_object else None', 'jobh = None'),
    ("hard_kill", 'info.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_JOB_CLOSE', 'info.BasicLimitInformation.LimitFlags = 0'),
    ("closing_before", '        if cancelled and not outcome.void:', '        if False:'),
    ("closing_after", 'if self._closing or self._state != "running":', 'if self._state != "running":'),
    ("closing_after", '            self._closing = True\n', '            pass\n'),
    ("withdraw_running", '        if not outcome.void and not self._permit.live():', '        if False:'),
    ("withdraw_start", '            if not self._permit.live():\n                raise FaceError("confirmation_withdrawn")', '            if False:\n                raise FaceError("confirmation_withdrawn")'),
    ("progress_done", '        if state == "done":\n            fraction = 1.0', '        if False:\n            fraction = 1.0'),
    # --- the hook of face_io.Jobs
    ("engine_job_plain", 'return 0.0 if fraction is None else float(fraction)', 'return fraction'),
    ("engine_job_plain", 'return int(self.job.progress().rows)', 'return 0'),
    ("engine_job_plain", 'return int(self.job.progress().rows)', 'return int(self.job.progress().lines)'),
    ("engine_job_plain", '    def message(self) -> str | None:\n        return self.job.says', '    def message(self) -> str | None:\n        return self.job.message'),
    ("engine_job_plain", 'return self.job.result().result', 'return self.job.result()'),
    ("engine_job_plain", 'if self._gate is not None:                          # start_engine_job', 'if True:                                            # start_engine_job'),
    ("engine_job_scratch", 'out["TEMP"] = out["TMP"] = scratch', 'pass'),
    ("engine_job_withdraw", '        if not outcome.void and not self._permit.live():', '        if False:'),
    ("engine_job_refusals", 'real = check_face_path(os.path.dirname(os.path.realpath(video_path)), video_path)', 'real = os.path.realpath(video_path)'),
    ("engine_job_refusals", 'if scratch is not None and not os.path.isdir(scratch):\n            raise FaceError("request_invalid")', 'if False:\n            raise FaceError("request_invalid")'),
    ("engine_job_refusals", '    _judge_manifest(manifest)\n    _check_options(start_ns, poll_s)\n    _reserve()\n    published = False', '    _check_options(start_ns, poll_s)\n    _reserve()\n    published = False'),
    ("engine_job_refusals", '        root = os.path.realpath(engine_dir)\n        if not os.path.isdir(root):\n            raise FaceError("engine_file_missing")\n        if scratch', '        root = os.path.realpath(engine_dir)\n        if scratch'),
    ("engine_job_cancel", '            if self._cancel.is_set():\n                return _Outcome("cancelled", None, "cancelled")', '            if False:\n                return _Outcome("cancelled", None, "cancelled")'),
    ("withdraw_forget", '        if not outcome.void and not self._permit.live():', '        if False:'),
    ("inplace_face", '        self._gate.verify(self._permit, binding)\n', '        pass\n'),
    ("inplace_engine", '        self._gate.verify(self._permit, binding)\n', '        pass\n'),
    ("inplace_face", 'raise FaceError(code, void=void)', 'raise FaceError(code)'),
    ("progress_callbacks", 'if not force and fraction < self._delivered + PROGRESS_STEP:', 'if False:'),
    ("atexit", '            if not _exit_registered:', '            if True:'),
    # --- the sentences
    ("limit_idle", '"idle": "The program sent nothing for longer than its description allows, so GazeWake stopped it."', '"idle": "The program sent everything for longer than its description allows, so GazeWake stopped it."'),
    ("slot_busy", 'BUSY_TEXT = "Another analysis is still running. Please wait until it has finished, or stop it first."', 'BUSY_TEXT = "Another analysis is not running."'),
]


class Mutations(unittest.TestCase):
    """The checks are run on changed copies of the runner (never on the real file); each must fail the check named for it."""

    def test_the_names_of_the_mutants_are_central_checks_and_every_check_but_the_listed_ones_has_a_mutant(self):
        aimed = {name for name, _, _ in MUTATIONS}
        self.assertEqual(sorted(aimed - set(CENTRAL)), [])
        self.assertEqual(sorted(set(CENTRAL) - aimed - NO_MUTANT), [])
        self.assertEqual(sorted(NO_MUTANT & aimed), [], "a check that is listed as having no mutant has one")
        self.assertGreaterEqual(len(MUTATIONS), 60)

    def test_the_real_file_is_the_one_the_mutants_are_cut_from(self):
        self.assertEqual(SOURCE, Path(E.__file__).read_text(encoding="utf-8"))

    def test_every_anchor_occurs_exactly_once_in_the_source(self):
        bad = [(name, needle[:60], SOURCE.count(needle)) for name, needle, replacement in MUTATIONS if SOURCE.count(needle) != 1 or needle == replacement]
        self.assertEqual(bad, [])

    def test_a_stale_anchor_and_a_change_that_changes_nothing_are_refused_by_the_harness(self):
        with self.assertRaises(AssertionError):
            load_mutant("this text is not in the module " * 2, "x")
        with self.assertRaises(AssertionError):
            load_mutant("THREAD_NAME = ", "THREAD_NAME = ")
        with self.assertRaises(AssertionError):
            load_mutant("import atexit\n", "import atexit\n")
        with self.assertRaises(AssertionError):
            load_mutant("os.path", "os.path ")                                  # many places: not exactly once

    def test_a_mutant_that_merely_breaks_is_not_counted_as_caught(self):
        broken = load_mutant('    out.update(ENV_FIXED)\n', '    out.update(NO_SUCH_NAME)\n')
        with self.assertRaises(NameError) as ctx:
            chk_environment(broken)
        self.assertFalse(caught(ctx.exception))
        wrong = load_mutant('    out.update(ENV_FIXED)\n', '    pass\n')
        with self.assertRaises(AssertionError) as ctx:
            chk_environment(wrong)
        self.assertTrue(caught(ctx.exception))
        self.assertTrue(caught(AssertionError("x")) and caught(F.FaceError("request_invalid")))
        self.assertFalse(caught(ValueError("x")) or caught(TypeError("x")) or caught(KeyError("x")) or caught(OSError("x")))

    @unittest.skipUnless(WINDOWS, "the checks start real programs")
    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        before = set(threading.enumerate())
        self.addCleanup(lambda: self.assertEqual([t.name for t in threading.enumerate() if t not in before and t.is_alive()], [], "a faulty copy left a thread behind"))
        with mock.patch("atexit.register", lambda fn, *a, **k: None):
            for name, needle, replacement in MUTATIONS:
                with self.subTest(f"{name}: {needle[:50]!r} -> {replacement[:40]!r}"):
                    self.assertEqual(SOURCE.count(needle), 1, "the anchor of a mutant must occur exactly once in the source (a stale anchor is a failure, never a 'caught')")
                    self.assertNotEqual(needle, replacement)
                    mutant = load_mutant(needle, replacement)
                    try:
                        CENTRAL[name](mutant)
                    except BaseException as e:                                                       # noqa: BLE001
                        self.assertTrue(caught(e), f"the mutant broke instead of being caught by the check {name!r}: {type(e).__name__}: {e}")
                    else:
                        self.fail(f"the check {name!r} did not notice the change {replacement!r}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
