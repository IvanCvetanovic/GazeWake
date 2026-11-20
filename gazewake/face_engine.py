"""Face add-on, the runner of an engine program (Phase 9, Step 2). OPTIONAL and OFF unless the owner switches it on (features.enabled("face")). EXPERIMENTAL: built and tested with a made-up
program (tests/fake_face_engine.py) only. GazeWake ships no engine, no model and no weights; this file starts a program that the owner installed in an engine folder and reads the numbers that
the program prints. The program is a separate process: GazeWake cannot sandbox it.

This is the ONLY face file that may start a program (subprocess) and use ctypes (the Windows job object, a look into the pipe). Nothing here touches the network. Standard library only.
Importing the file makes nothing, starts nothing and prints nothing; the first start() registers one exit hook (shutdown) and nothing else.

WHAT THE CALLER GIVES AND GETS (the interface that api_face hooks)
  start(manifest, face_file_path, confirmation_check=None, on_progress=None, *, face_folder, engine_dir, key, gate, permit, ...) -> Job
  Job.state ('running', 'done', 'failed', 'cancelled'), progress(), cancel(), wait(timeout), result(), code, text, detail, reason, void, withdrawn, message, reported, contained
  engine_stamp(manifest, engine_dir) -> EngineStamp      read_manifest(engine_dir) -> ManifestCheck      check_face_path(face_folder, path) -> real path      child_environment()
  start_engine_job(request) -> EngineJob     the same runner for face_io.Jobs, which keeps the files, the gate and the scratch folder itself (see the end of this text)
  The RUNNER calls Gate.start (after its own look at the opened files), Gate.verify (before a result is kept) and Gate.end (always). The caller must NOT call Gate.start for the same
  permit: it would be refused (permit_used). The caller gives a permit from Gate.authorize() and a confirmation_check(fp, real_path) that raises FaceError (the scene-video exclusion).

ORDER INSIDE start() (a refusal at any step spawns nothing; the permit is ended in every case)
  1 the manifest is judged again; 2 the one-job slot is taken (BusyError); 3 the path must be a video file that is placed directly inside a folder named face_camera (real paths);
  4 the face file is opened and fingerprinted (face.fingerprint_of on the OPENED handle); 5 confirmation_check(fp, real_path); 6 the files of the program that the command names
  (face.stamp_targets) are opened, each gives size and time from os.fstat of its handle (face.make_engine_stamp); 7 Gate.start(permit, Binding); 8 JsonlReader; 9 face.build_argv; 10 the
  environment; 11 the program is started; 12 it is put into a job object; 13 the reader thread is started and published (under the lock that the thread's own exit also takes).
  The handles of steps 4 and 6 stay open during the run (a file that is open cannot be deleted or renamed on Windows); at the end both are fingerprinted AGAIN and Gate.verify
  judges the new Binding: a file that was overwritten in place meanwhile, or a program file that was changed, voids the confirmation and nothing is kept.

start_engine_job(request) is the hook that gazewake/face_io.py (Jobs) and api_face use. The caller opens the face file and the files of the program, fingerprints them, calls Gate.start with the Binding, hands
over a LIVE permit, and afterwards calls Gate.verify with the Binding worked out again, Gate.end, and removes its scratch folder; the runner calls none of these. It does the same as start() from step 8
on (the manifest is judged again, the face path must be a video in a folder named face_camera, the reader is built before anything is started, a dead permit stops the program at the next look,
one job at a time), puts the scratch folder into TEMP and TMP of the program, and the EngineJob that it returns has the shape that face_io.Jobs reads (progress() -> 0..1, cancel(), wait(), result(),
message() as raw words).

WHAT THE PROGRAM GETS. argv from face.build_argv (the face file as {video}; the scene video is never an input and never named anywhere in this file; a copy of it in the face folder is refused by
the caller's confirmation_check), no shell, cwd = the engine folder, stdin = nothing, stderr = discarded, no window, and an ALLOWLIST environment (child_environment: SYSTEMROOT, WINDIR, PATH,
TEMP, TMP, USERPROFILE, LOCALAPPDATA, APPDATA, CUDA_PATH, NUMBER_OF_PROCESSORS, PROCESSOR_ARCHITECTURE, plus PYTHONUTF8=1 and PYTHONDONTWRITEBYTECODE=1; no GAZEWAKE_* and no other PYTHON*
variable). No temporary folder is made: the only output channel is the pipe (face.py refuses {out_dir} and a program that writes a file). The allowlist is NOT a sandbox: the program runs with
the rights of the user, can read any file that the user can read and can use the network. GazeWake cannot stop that, and a re-encoded copy of a scene video is not caught by the
exclusion either.

WHAT GAZEWAKE READS. One JSON object per line, strictly checked by face.JsonlReader (numbers only; texts only as type, engine, version, message and the column names that match AU<nn>_r or
AU<nn>_c). This file splits the byte stream into lines (a line is the bytes BEFORE the newline; one of at most face.MAX_LINE_BYTES is taken, a longer one stops the run at once, also
when its newline has not arrived), counts every byte against face.MAX_OUTPUT_BYTES (blank lines too) and gives each line to the reader unchanged. The words of an error line are shown only as
face.engine_message(...) after the known paths were replaced by '(hidden)'.

THE ENDS OF A RUN (one outcome, decided under a lock: after cancel() has returned True the outcome is 'cancelled' or 'failed' with `withdrawn`, never 'done')
  done       every line followed the format, the program said done and ended by itself with exit code 0, the files are still the ones that were confirmed. Nothing is saved here.
  failed     `code` is ALWAYS one of face.CODES (no new codes), `text` its fixed sentence, `reason` a private word for logs and tests, `detail` an extra plain sentence (or None).
             idle (silent for more than idle_s, counted from the last valid line), total time (more than timeout_s), a crash or a nonzero exit before done, and a program that stays after
             done for more than EXIT_GRACE_S: code no_done (idle, timeout, crash) or engine_error (a nonzero exit after done, a program that stays). An error line of the program: engine_error
             and `message`. Bad lines: too_many_invalid_lines, line_too_long, output_too_big, too_many_rows, header_invalid. A program that cannot be started: engine_file_missing (not found)
             or engine_error. A permit that died meanwhile: confirmation_withdrawn with `withdrawn` true (record no outcome). A changed file or program: file_changed / engine_changed with `void`
             true (the caller deletes the saved record and takes the face tracks out of the session).
  cancelled  cancel() was called while the run was open. The whole tree was stopped.
A program that has said done but does not end within EXIT_GRACE_S is stopped and the run FAILS (fail closed: nothing is kept), see 'no_exit'.

STOPPING A PROGRAM (plain limits). Three layers, each can be switched off for a test (kill_layers): taskkill /T /F on the program's process id (the guarantee while the program is still running: it walks
the children from that id), TerminateProcess on the program, and a Windows job object with KILL_ON_JOB_CLOSE (ctypes), which kills every process in it when the handle is closed, also when GazeWake
itself dies. The program is put into the job AFTER it was started, so a process that it made in its first milliseconds is not in the job; taskkill is therefore the real guarantee while the
program lives. When the program has already ended, taskkill finds nothing and only the job can still catch what it left behind (Job.contained says whether the program was put into one).
Every run ends with the same teardown, also a normal one, because a process left over would keep the pipe open.

NOTHING IS CLAIMED beyond that: a program that escapes the job and the process tree (for example a service that it installs) is out of reach. The line-reading loop never blocks (it asks the pipe
how many bytes are there before it reads), so no thread can be left behind by a program that holds the pipe.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from typing import Callable, NamedTuple

from . import face
from .face import FaceError

__all__ = [
    "BusyError", "Job", "EngineJob", "Progress", "RunResult", "start", "start_engine_job", "active", "shutdown", "engine_stamp", "read_manifest", "check_face_path", "child_environment", "THREAD_NAME", "MANIFEST_FILE",
    "ENV_ALLOWLIST", "ENV_FIXED", "KILL_LAYERS", "STATES", "DETAILS", "BUSY_TEXT", "POLL_S", "READ_CHUNK", "EXIT_GRACE_S", "KILL_WAIT_S", "TASKKILL_WAIT_S", "PROGRESS_STEP", "REDACTED",
]

THREAD_NAME = "gazewake-face-engine"
MANIFEST_FILE = "engine.json"                              # the description of a program, in its folder
STATES = ("running", "done", "failed", "cancelled")
ENV_ALLOWLIST = ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "CUDA_PATH", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
ENV_FIXED = (("PYTHONUTF8", "1"), ("PYTHONDONTWRITEBYTECODE", "1"))
KILL_LAYERS = ("taskkill", "process", "job")               # the order in which they are used
POLL_S = 0.02                                              # how long the loop waits when the pipe holds nothing (a cancel ends the wait at once)
READ_CHUNK = 65536
EXIT_GRACE_S = 30.0                                        # how long a program may stay after it said done
KILL_WAIT_S = 10.0                                         # how long to wait for a program that was told to stop
TASKKILL_WAIT_S = 15
PROGRESS_STEP = 0.01                                       # on_progress is called when the fraction grew by this much (and at the start and the end)
REDACTED = "(hidden)"
BUSY_TEXT = "Another analysis is still running. Please wait until it has finished, or stop it first."
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_ENV_SET = frozenset(ENV_ALLOWLIST)
_BLANK = b" \t\r"                                          # what the reader strips from the ends of a line
_MIN_SECRET = 3                                          # a known path or name shorter than this is not hidden in a message (it would hide ordinary words)

# what the page may add to the fixed sentence of a code: plain sentences of this file, chosen by the private `reason`
DETAILS: dict[str, str] = {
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


class BusyError(FaceError):
    """Another analysis is running (one at a time). A FaceError, so that `except FaceError` and `e.status` (409) and `str(e)` work; its code 'engine_busy' is NOT in face.CODES."""

    def __init__(self):
        ValueError.__init__(self, BUSY_TEXT)
        self.code = "engine_busy"
        self.status = 409
        self.void = False


class Progress(NamedTuple):
    """A snapshot: `state`; `fraction` 0 to 1 (None until the program has said how far it is, 1.0 when done); rows and lines read so far; lines left out because they did not follow the format."""
    state: str
    fraction: float | None
    rows: int
    lines: int
    invalid_lines: int


class RunResult(NamedTuple):
    """What a finished run gives: the BinnedResult; the Binding worked out AGAIN at the end on the opened handles (the one Gate.verify accepted; None when the run was made by
    start_engine_job, whose caller holds the files and the gate); face.engine_stamp_text(manifest); the (engine, version) that the program reported in its hello line, cleaned, or None."""
    result: face.BinnedResult
    binding: face.Binding | None
    engine_text: str
    reported: tuple | None


class _Outcome(NamedTuple):
    state: str
    code: str | None
    reason: str | None
    void: bool = False
    value: RunResult | None = None


class _Stop(Exception):
    """Inside the loop: end the run as a failure with this code and private reason."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


# ---------------------------------------------------------------------------------------------------------------------------------
# small pure parts
# ---------------------------------------------------------------------------------------------------------------------------------
def child_environment(environ=None, scratch=None) -> dict:
    """The environment of the program: only the names of ENV_ALLOWLIST (any letter case; the name is written in capitals) with their values from `environ` (default: os.environ), then ENV_FIXED.
    Nothing else is passed: no GAZEWAKE_* and no other PYTHON* variable. A value that is not a text or holds a NUL character is left out. With `scratch` (the empty folder that the caller made under
    a checked folder and removes afterwards) TEMP and TMP name that folder, so that whatever the program writes to its temporary place is taken away with it."""
    source = os.environ if environ is None else environ
    out = {}
    for name, value in source.items():
        if type(name) is str and type(value) is str and name.upper() in _ENV_SET and "\x00" not in value:
            out[name.upper()] = value
    out.update(ENV_FIXED)
    if scratch is not None:
        out["TEMP"] = out["TMP"] = scratch
    return out


def _known_places(real, root, interpreter, scratch, env) -> list:
    """What the words of a program may not repeat: the face file (path and name), the folder of the program and the scratch folder (path and name), the interpreter, EVERY folder above them
    (the folder called face_camera, the folder of the recording, the home of the user and so on up to the drive), and the personal folders of the allowlist environment (the home of the user, the
    places of temporary files). A drive root is left out (hiding 'C:' everywhere would hide ordinary words); a folder is hidden as a whole path, never as a bare name. The longest place wins at
    a position (see _hider), so a path is hidden as far as it is known and no further."""
    places = [real, os.path.basename(real), root, os.path.basename(root), interpreter]
    if scratch is not None:
        places += [scratch, os.path.basename(scratch)]
    for path in (real, root, scratch):
        while type(path) is str and path:
            parent = os.path.dirname(path)
            if parent == path or not os.path.splitdrive(parent)[1].strip("\\/"):
                break
            places.append(parent)
            path = parent
    places += [env.get(name) for name in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP")]
    return places


class _Lines:
    """Splits the bytes of the pipe into lines. A line is the bytes before the newline (a carriage return before it belongs to the line). Raises line_too_long at once for a line, or an unfinished
    line, of more than face.MAX_LINE_BYTES bytes; exactly that many are fine."""
    __slots__ = ("_pending",)

    def __init__(self):
        self._pending = b""

    def push(self, chunk: bytes) -> list:
        parts = (self._pending + chunk).split(b"\n")
        self._pending = parts.pop()
        limit = face.MAX_LINE_BYTES
        if len(self._pending) > limit or any(len(part) > limit for part in parts):
            raise FaceError("line_too_long")
        return parts

    def rest(self) -> bytes:
        """The unfinished last line (when the program ended without a newline), and forget it."""
        rest, self._pending = self._pending, b""
        return rest


def _hider(secrets):
    """A function that replaces the known paths and names in a text by REDACTED (any letter case, both slash directions, the longest first)."""
    variants = set()
    for secret in secrets:
        if type(secret) is str and len(secret) >= _MIN_SECRET:
            back = secret.replace("/", "\\")
            variants.update((secret, secret.replace("\\", "/"), back, back.replace("\\", "\\\\")))          # (the last: a path as str(OSError) or repr() writes it, every backslash doubled)
    if not variants:
        return lambda text: text
    pattern = re.compile("|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True)), re.IGNORECASE)
    return lambda text: pattern.sub(REDACTED, text)


def _inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(child), os.path.normcase(parent)]) == os.path.normcase(parent)
    except ValueError:
        return False


def check_face_path(face_folder, face_file_path) -> str:
    """The real path of the face file, after the checks of step 3: both are texts; the real path of the folder ends in the name face.FACE_FOLDER; the real path of the file is DIRECTLY inside
    it (a link that leads out is refused) and ends in one of face.VIDEO_SUFFIXES. Raises request_invalid. Nothing is opened."""
    if type(face_folder) is not str or type(face_file_path) is not str or not face_folder or not face_file_path or "\x00" in face_folder or "\x00" in face_file_path:
        raise FaceError("request_invalid")
    try:
        folder = os.path.realpath(face_folder)
        real = os.path.realpath(face_file_path)
    except (OSError, ValueError):
        raise FaceError("request_invalid") from None
    if os.path.basename(folder).lower() != face.FACE_FOLDER or os.path.normcase(os.path.dirname(real)) != os.path.normcase(folder):
        raise FaceError("request_invalid")
    if os.path.splitext(real)[1].lower() not in face.VIDEO_SUFFIXES:
        raise FaceError("request_invalid")
    return real


# ---------------------------------------------------------------------------------------------------------------------------------
# the files of the program
# ---------------------------------------------------------------------------------------------------------------------------------
def _open_targets(manifest, engine_dir: str) -> tuple[str, list]:
    """(the real path of the engine folder, the opened files named by face.stamp_targets(manifest) in that order). Raises engine_file_missing for a folder that is none, a file that is
    missing, not a plain file or reached through a link that leads out of the folder. The caller closes the files."""
    if type(engine_dir) is not str or not engine_dir or "\x00" in engine_dir:
        raise FaceError("request_invalid")
    root = os.path.realpath(engine_dir)
    if not os.path.isdir(root):
        raise FaceError("engine_file_missing")
    handles: list = []
    try:
        for relative in face.stamp_targets(manifest):
            path = os.path.realpath(os.path.join(root, relative))
            if not _inside(path, root) or os.path.normcase(path) == os.path.normcase(root):
                raise FaceError("engine_file_missing")
            try:
                handle = open(path, "rb")
            except (OSError, ValueError):
                raise FaceError("engine_file_missing") from None
            handles.append(handle)
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise FaceError("engine_file_missing")
    except BaseException:
        _close_all(handles)
        raise
    return root, handles


def _close_all(handles) -> None:
    for handle in handles:
        try:
            handle.close()
        except Exception:                                   # noqa: BLE001 - closing must never stop the clean-up
            pass


def _stamp_of(manifest, handles) -> face.EngineStamp:
    infos = []
    for handle in handles:
        info = os.fstat(handle.fileno())
        infos.append((info.st_size, info.st_mtime_ns))
    return face.make_engine_stamp(manifest, infos)


def engine_stamp(manifest, engine_dir: str) -> face.EngineStamp:
    """The EngineStamp of a program as it is now: its manifest and each file of face.stamp_targets(manifest) opened, asked with os.fstat on the OPENED handle and closed. The caller uses it in the
    Binding of the confirmation; start() works the same thing out again. Raises engine_file_missing or request_invalid."""
    if not isinstance(manifest, face.Manifest):
        raise FaceError("request_invalid")
    root, handles = _open_targets(manifest, engine_dir)
    try:
        return _stamp_of(manifest, handles)
    except OSError:
        raise FaceError("engine_file_missing") from None
    finally:
        _close_all(handles)


def _reject_constant(_name):
    raise ValueError("not a number")


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("repeated key")
        out[key] = value
    return out


def read_manifest(engine_dir: str) -> face.ManifestCheck:
    """The description of a program: MANIFEST_FILE in its folder, at most face.MAX_MANIFEST_BYTES bytes of UTF-8 JSON without a repeated key or a NaN word, judged by face.validate_manifest. A
    missing, unreadable, too big or malformed file gives the unusable ManifestCheck for 'manifest_invalid' (the sentence of the problem, never the words of the file or a path)."""
    try:
        root = os.path.realpath(engine_dir)
        path = os.path.join(root, MANIFEST_FILE)
        if not _inside(os.path.realpath(path), root):
            return face.validate_manifest(None)
        with open(path, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return face.validate_manifest(None)
            raw = handle.read(face.MAX_MANIFEST_BYTES + 1)
        if len(raw) > face.MAX_MANIFEST_BYTES:
            return face.validate_manifest(None)
        obj = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant, object_pairs_hook=_no_duplicates)
    except (OSError, ValueError, TypeError, RecursionError):
        return face.validate_manifest(None)
    return face.validate_manifest(obj)


# ---------------------------------------------------------------------------------------------------------------------------------
# Windows: the job object and a look into the pipe (ctypes). Every function answers None / False when this PC does not allow it.
# ---------------------------------------------------------------------------------------------------------------------------------
class _IoCounters(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_uint64), ("WriteOperationCount", ctypes.c_uint64), ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64), ("WriteTransferCount", ctypes.c_uint64), ("OtherTransferCount", ctypes.c_uint64)]


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32), ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_EXTENDED_LIMITS_SIZE = 144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112       # the size that the Windows documentation gives for JOBOBJECT_EXTENDED_LIMIT_INFORMATION
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_TERMINATE, _PROCESS_SET_QUOTA = 0x0001, 0x0100
_PIPE_GONE = (109, 232, 233)                                # broken pipe, the pipe is being closed, not connected: the end of the output
_k32 = None
_k32_lock = threading.Lock()


def _kernel32():
    global _k32
    with _k32_lock:
        if _k32 is None:
            lib = ctypes.WinDLL("kernel32", use_last_error=True)
            ptr, dword, integer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
            lib.CreateJobObjectW.restype, lib.CreateJobObjectW.argtypes = ptr, [ptr, ctypes.c_wchar_p]
            lib.SetInformationJobObject.restype, lib.SetInformationJobObject.argtypes = integer, [ptr, integer, ptr, dword]
            lib.AssignProcessToJobObject.restype, lib.AssignProcessToJobObject.argtypes = integer, [ptr, ptr]
            lib.TerminateJobObject.restype, lib.TerminateJobObject.argtypes = integer, [ptr, ctypes.c_uint]
            lib.OpenProcess.restype, lib.OpenProcess.argtypes = ptr, [dword, integer, dword]
            lib.CloseHandle.restype, lib.CloseHandle.argtypes = integer, [ptr]
            lib.PeekNamedPipe.restype, lib.PeekNamedPipe.argtypes = integer, [ptr, ptr, dword, ptr, ptr, ptr]
            _k32 = lib
        return _k32


def _contain(pid: int):
    """Make a job object that kills its processes when its handle is closed and put the process `pid` into it. Returns the handle, or None (not Windows, no permission, a size that does not
    match the documentation, or the process is already in a job that forbids it)."""
    if os.name != "nt" or ctypes.sizeof(_ExtendedLimits) != _EXTENDED_LIMITS_SIZE:
        return None
    try:
        lib = _kernel32()
        job = lib.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_JOB_CLOSE
        if not lib.SetInformationJobObject(job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
            lib.CloseHandle(job)
            return None
        process = lib.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, 0, pid)
        if not process:
            lib.CloseHandle(job)
            return None
        try:
            assigned = lib.AssignProcessToJobObject(job, process)
        finally:
            lib.CloseHandle(process)
        if not assigned:
            lib.CloseHandle(job)
            return None
        return job
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return None


def _terminate_job(job) -> None:
    try:
        _kernel32().TerminateJobObject(job, 1)
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        pass


def _close_handle(handle) -> None:
    try:
        _kernel32().CloseHandle(handle)
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        pass


def _external_kill(pid: int) -> bool:
    """taskkill /T /F on the process and everything it started (Windows; the program by its absolute place); on another system a signal to the process group."""
    if os.name == "nt":
        exe = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "taskkill.exe")
        try:
            done = subprocess.run([exe, "/T", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=_CREATE_NO_WINDOW, timeout=TASKKILL_WAIT_S, check=False)
            return done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        import signal
        os.killpg(os.getpgid(pid), signal.SIGKILL)
        return True
    except (OSError, ProcessLookupError, AttributeError):
        return False


def _peek(handle) -> int | None:
    """How many bytes the pipe holds now; None when the other end is gone for good (the end of the output). Raises OSError for any other fault."""
    lib = _kernel32()
    available = ctypes.c_uint32(0)
    if lib.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
        return available.value
    error = ctypes.get_last_error()
    if error in _PIPE_GONE:
        return None
    raise OSError(error, "pipe")


def _popen(argv, **kwargs):
    """The one place where a program is started (tests count the calls)."""
    return subprocess.Popen(argv, **kwargs)


# ---------------------------------------------------------------------------------------------------------------------------------
# the one-job slot
# ---------------------------------------------------------------------------------------------------------------------------------
_slot = threading.Lock()
_active: "Job | None" = None
_reserved = False
_exit_registered = False


def _reserve() -> None:
    global _reserved
    with _slot:
        if _active is not None or _reserved:
            raise BusyError()
        _reserved = True


def _unreserve() -> None:
    global _reserved
    with _slot:
        _reserved = False


def _release(job: "Job") -> None:
    global _active
    with _slot:
        if _active is job:
            _active = None


def active() -> "Job | None":
    """The job that is running, or None."""
    with _slot:
        return _active


def shutdown(wait_s: float = 20.0) -> bool:
    """Stop the running job (if any) and wait for it: True when nothing runs any more. Registered once, with atexit, by the first start()."""
    job = active()
    if job is None:
        return True
    job.cancel()
    return job.wait(wait_s)


# ---------------------------------------------------------------------------------------------------------------------------------
# the job
# ---------------------------------------------------------------------------------------------------------------------------------
class Job:
    """One run of one program. Made by start(); a thread reads the pipe and watches the clock. All the properties and methods are safe to call from any thread.
    state     'running', then once: 'done' (result() gives the numbers), 'failed' or 'cancelled'.
    code      None, or when failed one of face.CODES; text the fixed sentence of that code; detail an extra plain sentence of this file (DETAILS) or None; reason a private word (logs, tests).
    void      the failure ended the confirmation (a changed file or program): delete the saved record, take the face tracks out of the session.
    withdrawn the confirmation was withdrawn while the job ran: record no outcome.
    message   'The program says: ...' (face.engine_message) when the program sent an error line, else None; reported the (engine, version) of its hello line or None.
    contained the program was put into a job object."""

    def __init__(self, *, manifest, key, gate, permit, reader, proc, jobh, face_handle, engine_handles, hide, clock, hook, layers, poll_s, exit_grace_s, kill_wait_s, on_progress):
        self._manifest, self._key, self._gate, self._permit, self._reader = manifest, key, gate, permit, reader
        self._proc, self._jobh, self._face_handle, self._engine_handles = proc, jobh, face_handle, engine_handles
        self._hide, self._clock, self._hook, self._layers = hide, clock, hook, tuple(layers)
        self._poll_s, self._exit_grace_s, self._kill_wait_s, self._on_progress = poll_s, exit_grace_s, kill_wait_s, on_progress
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._done = threading.Event()
        self._closing = False
        self._state = "running"
        self._code: str | None = None
        self._reason: str | None = None
        self._void = False
        self._withdrawn = False
        self._says: str | None = None
        self._value: RunResult | None = None
        self._fraction: float | None = None
        self._delivered = -1.0
        self._rows = 0
        self._lines = _Lines()
        self._raw = 0
        self._started = self._last_event = clock()
        self._done_at: float | None = None
        self._done_seen = False
        self._eof = False
        self._not_stopped = False
        self._thread: threading.Thread | None = None
        self._fd = proc.stdout.fileno()
        self._pipe = None
        if os.name == "nt":
            import msvcrt
            self._pipe = msvcrt.get_osfhandle(self._fd)
        else:
            os.set_blocking(self._fd, False)

    # ---- asking
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def code(self) -> str | None:
        with self._lock:
            return self._code

    @property
    def text(self) -> str | None:
        code = self.code
        return None if code is None else face.SENTENCES[code]

    @property
    def reason(self) -> str | None:
        with self._lock:
            return self._reason

    @property
    def detail(self) -> str | None:
        return DETAILS.get(self.reason or "")

    @property
    def void(self) -> bool:
        with self._lock:
            return self._void

    @property
    def withdrawn(self) -> bool:
        with self._lock:
            return self._withdrawn

    @property
    def says(self) -> str | None:
        """The words of the program's error line, cleaned, the known paths replaced by REDACTED, then cut to at most face.MAX_MESSAGE_CHARS characters (whatever the length of the line); None when it sent none. Plain text, never markup."""
        with self._lock:
            return self._says

    @property
    def message(self) -> str | None:
        """`says` after face.engine_message ('The program says: ...'), or None."""
        says = self.says
        return None if says is None else face.engine_message(says)

    @property
    def reported(self) -> tuple | None:
        reported = self._reader.reported
        return None if reported is None else (self._hide(reported[0]), self._hide(reported[1]))

    @property
    def contained(self) -> bool:
        return self._jobh is not None

    def progress(self) -> Progress:
        with self._lock:
            state, fraction = self._state, self._fraction
        if state == "done":
            fraction = 1.0
        return Progress(state, fraction, self._rows, self._reader.lines, self._reader.invalid_lines)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until the job is over (True) or the time (seconds) has passed (False)."""
        return self._done.wait(timeout)

    def join(self, timeout: float | None = None) -> bool:
        """Wait until the job is over AND its thread has returned: True when no thread of this job is left."""
        if not self._done.wait(timeout):
            return False
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def cancel(self) -> bool:
        """Ask the job to stop. True when the job was still open: it then ends as 'cancelled' (or as 'failed' with `withdrawn`), never as 'done'. False when it is already over or is just closing."""
        with self._lock:
            if self._closing or self._state != "running":
                return False
            self._cancel.set()
        return True

    def result(self) -> RunResult:
        """The numbers of a job that is done. Raises FaceError: request_invalid while it runs, no_done after a cancel, the failure's own code (with `void`) after a failure."""
        with self._lock:
            state, code, void, value = self._state, self._code, self._void, self._value
        if state == "done" and value is not None:
            return value
        if state == "running":
            raise FaceError("request_invalid")
        if state == "cancelled" or code is None:
            raise FaceError("no_done")
        raise FaceError(code, void=void)

    # ---- the thread
    def _note(self, name: str) -> None:
        if self._hook is not None:
            try:
                self._hook(name)
            except Exception:                               # noqa: BLE001 - a hook that raises must not stop the run
                pass

    def _run(self) -> None:
        outcome = _Outcome("failed", "engine_error", "internal")
        try:
            try:
                outcome = self._supervise()
            except _Stop as stop:
                outcome = _Outcome("failed", stop.code, stop.reason)
            except FaceError as error:
                outcome = _Outcome("failed", error.code, error.code, error.void)
            except BaseException:                           # noqa: BLE001 - nothing escapes from the thread; the words of the fault are never kept (they could hold a path)
                outcome = _Outcome("failed", "engine_error", "internal")
            outcome = self._decide(outcome)
            self._note("decided")
        finally:
            self._teardown()
            if self._not_stopped and outcome.state != "failed":
                outcome = _Outcome("failed", "engine_error", "not_stopped")
            if self._gate is not None:
                try:
                    self._gate.end(self._permit)
                except Exception:                           # noqa: BLE001
                    pass
            _release(self)
            self._publish(outcome)

    def _decide(self, outcome: _Outcome) -> _Outcome:
        """The one place where the outcome is fixed: from here on cancel() answers False. A dead permit (and no void) makes it a withdrawal; a cancel makes it 'cancelled'."""
        self._note("closing")
        with self._lock:
            self._closing = True
            cancelled = self._cancel.is_set()
        if not outcome.void and not self._permit.live():
            with self._lock:
                self._withdrawn = True
            return _Outcome("failed", "confirmation_withdrawn", "withdrawn")
        if cancelled and not outcome.void:
            return _Outcome("cancelled", None, "cancelled")
        return outcome

    def _publish(self, outcome: _Outcome) -> None:
        with self._lock:
            self._state, self._code, self._reason, self._void = outcome.state, outcome.code, outcome.reason, outcome.void
            self._value = outcome.value if outcome.state == "done" else None
        self._done.set()
        self._report(force=True)
        self._note("finished")

    def _report(self, *, force: bool = False) -> None:
        if self._on_progress is None:
            return
        snapshot = self.progress()
        fraction = snapshot.fraction if snapshot.fraction is not None else 0.0
        if not force and fraction < self._delivered + PROGRESS_STEP:
            return
        self._delivered = fraction
        try:
            self._on_progress(snapshot)
        except Exception:                                   # noqa: BLE001 - a callback that raises must not stop the run
            pass

    def _binding_now(self) -> face.Binding:
        """The Binding as it is NOW, worked out on the handles that were opened at the start."""
        try:
            fingerprint = face.fingerprint_of(self._face_handle)
        except FaceError:
            raise FaceError("file_changed") from None
        try:
            stamp = _stamp_of(self._manifest, self._engine_handles)
        except OSError:
            raise FaceError("engine_changed") from None
        return face.Binding(self._key, fingerprint, stamp)

    def _read_some(self):
        """bytes read now; b'' when the pipe holds nothing now; None when the output has ended."""
        if os.name == "nt":
            available = _peek(self._pipe)
            if available is None:
                return None
            if available == 0:
                return b""
            return os.read(self._fd, min(available, READ_CHUNK)) or None
        try:
            return os.read(self._fd, READ_CHUNK) or None
        except BlockingIOError:
            return b""

    def _feed(self, line: bytes) -> None:
        event = self._reader.feed(line)
        kind = event.kind
        if kind == "row":
            self._rows += 1
        if kind in ("hello", "header", "row", "progress", "done", "error"):
            self._last_event = self._clock()                # blank and invalid lines do not count as a sign of life
        if kind == "progress":
            with self._lock:
                self._fraction = max(self._fraction or 0.0, event.value)
            self._report()
        elif kind == "done":
            self._done_seen = True
            self._done_at = self._clock()
            self._note("done_line")
        elif kind == "error":
            with self._lock:
                self._says = self._hide(event.value)[:face.MAX_MESSAGE_CHARS].strip()          # (hidden FIRST, cut after: a cut in the middle of a path would leave a piece of it that no known place matches)
            raise FaceError("engine_error")

    def _consume(self, chunk: bytes) -> None:
        self._raw += len(chunk)
        if self._raw > face.MAX_OUTPUT_BYTES:
            raise FaceError("output_too_big")
        for line in self._lines.push(chunk):
            if line.strip(_BLANK):                              # a blank line is no line: it costs the reader nothing, and counts only in the bytes above
                self._feed(line)

    def _supervise(self) -> _Outcome:
        """Read until the program has ended (or a limit, a cancel or a withdrawal comes first), then judge. Returns the outcome 'done', 'cancelled'; raises _Stop or FaceError for a failure."""
        manifest, clock = self._manifest, self._clock
        while True:
            self._note("poll")
            if not self._permit.live():
                raise FaceError("confirmation_withdrawn")
            if self._cancel.is_set():
                return _Outcome("cancelled", None, "cancelled")
            now = clock()
            if now - self._started > manifest.timeout_s:
                raise _Stop("no_done", "timeout")
            if self._done_at is None:
                if now - self._last_event > manifest.idle_s:
                    raise _Stop("no_done", "idle")
            elif now - self._done_at > self._exit_grace_s:
                raise _Stop("engine_error", "no_exit")
            exited = self._proc.poll() is not None          # asked BEFORE the pipe: all that the program wrote before it ended is then in the pipe when we look
            chunk = None if self._eof else self._read_some()
            if chunk is None:
                self._eof = True
            elif chunk:
                self._consume(chunk)
                continue
            if exited:
                break
            self._cancel.wait(self._poll_s)
        rest = self._lines.rest()
        if rest:
            self._feed(rest)
        if self._proc.returncode != 0:
            raise _Stop("engine_error" if self._done_seen else "no_done", "exit_code")
        result = self._reader.finish()
        binding = None
        if self._gate is not None:                          # start_engine_job: the caller holds the files and the gate and judges them itself
            binding = self._binding_now()
            self._gate.verify(self._permit, binding)
        return _Outcome("done", None, None, False, RunResult(result, binding, face.engine_stamp_text(manifest), self.reported))

    # ---- stopping the program
    def _kill(self) -> None:
        """Stop the program and what it started, with the layers that are switched on. When the program has already ended taskkill and the process kill are skipped (they find nothing): only
        the job object can still reach what the program left behind."""
        proc, layers = self._proc, self._layers
        alive = proc.poll() is None
        if alive and "taskkill" in layers:
            self._note("taskkill")
            _external_kill(proc.pid)
        if alive and "process" in layers:
            self._note("kill")
            try:
                proc.kill()
            except OSError:
                pass
        if "job" in layers and self._jobh is not None:
            self._note("terminate")
            _terminate_job(self._jobh)

    def _teardown(self) -> None:
        """Always, also after a normal end: stop everything, wait a bounded time, close the pipe, the job and every file. Never raises."""
        try:
            self._kill()
            try:
                self._proc.wait(timeout=self._kill_wait_s)
            except subprocess.TimeoutExpired:
                self._not_stopped = True
        except Exception:                                   # noqa: BLE001
            self._not_stopped = True
        try:
            self._proc.stdout.close()
        except Exception:                                   # noqa: BLE001
            pass
        if self._jobh is not None:
            _close_handle(self._jobh)
        _close_all([handle for handle in (self._face_handle, *self._engine_handles) if handle is not None])


# ---------------------------------------------------------------------------------------------------------------------------------
# start
# ---------------------------------------------------------------------------------------------------------------------------------
def _judge_manifest(manifest) -> None:
    """A Manifest that was made by hand (or with _replace) is judged like one that was read from a file: the same checks, the same first fault."""
    if not isinstance(manifest, face.Manifest):
        raise FaceError("request_invalid")
    try:
        judged = face.validate_manifest(manifest.normalised())
    except Exception:                                       # noqa: BLE001 - wrong types inside
        raise FaceError("request_invalid") from None
    if not judged.usable or judged.manifest != manifest:
        raise FaceError(judged.reasons[0][0] if judged.reasons else "manifest_invalid")


def _check_arguments(manifest, gate, permit, key, confirmation_check, on_progress) -> None:
    if not isinstance(manifest, face.Manifest) or not isinstance(gate, face.Gate) or not isinstance(permit, face.Permit):
        raise FaceError("request_invalid")
    if (confirmation_check is not None and not callable(confirmation_check)) or (on_progress is not None and not callable(on_progress)):
        raise FaceError("request_invalid")
    if type(key) is not str:
        raise FaceError("request_invalid")
    _judge_manifest(manifest)


def _check_options(start_ns, poll_s) -> None:
    if type(start_ns) is not int or type(poll_s) not in (int, float) or poll_s < 0:
        raise FaceError("request_invalid")


def _make_reader(manifest, permit, start_ns):
    """The strict reader of the program's lines; a permit that is dead by now is a withdrawal (the sentence of one), not a plain 'not confirmed'."""
    try:
        return face.JsonlReader(permit, scale=manifest.scale, start_ns=start_ns)
    except FaceError as error:
        raise FaceError("confirmation_withdrawn") if error.code == "not_confirmed" else error


def _spawn(*, manifest, key, gate, permit, reader, root, real, face_handle, engine_handles, scratch, python, clock, hook, job_object, kill_layers, poll_s, exit_grace_s, kill_wait_s,
           on_progress) -> Job:
    """Steps 9 to 13 of the text of this file: the argument list, the environment, the program, the job object, the thread. The slot must be reserved. A fault stops the program that was
    started and is raised as a FaceError; what the caller opened (files, the permit) is the caller's to give back. The job is published (it is `active()`) when this returns."""
    global _active, _reserved, _exit_registered
    interpreter = sys.executable if python is None else python
    proc = None
    jobh = None
    published = False
    try:
        argv = face.build_argv(manifest, python=interpreter, engine_dir=root, video=real)
        options = {"cwd": root, "env": child_environment(scratch=scratch), "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL, "shell": False, "close_fds": True,
                   "bufsize": 0}
        if os.name == "nt":
            options["creationflags"] = _CREATE_NO_WINDOW
        else:
            options["start_new_session"] = True
        try:
            proc = _popen(argv, **options)
        except FileNotFoundError:
            raise FaceError("engine_file_missing") from None
        except (OSError, ValueError):
            raise FaceError("engine_error") from None
        jobh = _contain(proc.pid) if job_object else None
        hide = _hider(_known_places(real, root, interpreter, scratch, child_environment(scratch=scratch)))
        job = Job(manifest=manifest, key=key, gate=gate, permit=permit, reader=reader, proc=proc, jobh=jobh, face_handle=face_handle, engine_handles=engine_handles, hide=hide, clock=clock,
                  hook=hook, layers=kill_layers, poll_s=poll_s, exit_grace_s=exit_grace_s, kill_wait_s=kill_wait_s, on_progress=on_progress)
        job._note("spawned")
        job._note("contained" if jobh is not None else "uncontained")
        thread = threading.Thread(target=job._run, name=THREAD_NAME, daemon=True)
        with _slot:
            thread.start()                                  # a thread that cannot start raises here and the clean-up below takes the program back
            job._thread = thread                            # published only after it runs, and under the lock that the thread's own exit takes
            _active, _reserved, published = job, False, True
            if not _exit_registered:
                _exit_registered = True
                atexit.register(shutdown)
        return job
    except BaseException as error:
        if proc is not None:
            _abandon(proc, jobh, kill_layers)
        if jobh is not None and not published:
            _close_handle(jobh)
        if isinstance(error, (FaceError, KeyboardInterrupt, SystemExit)):
            raise
        raise FaceError("engine_error") from None           # the words of an unexpected fault could hold a path: they are not passed on


def start(manifest, face_file_path, confirmation_check=None, on_progress=None, *, face_folder, engine_dir, key, gate, permit, python=None, start_ns: int = 0,
          clock: Callable[[], float] = time.monotonic, hook=None, job_object: bool = True, kill_layers=KILL_LAYERS, poll_s: float = POLL_S,
          exit_grace_s: float = EXIT_GRACE_S, kill_wait_s: float = KILL_WAIT_S) -> Job:
    """Run the program of `manifest` on the face file and return the Job. The steps and their order are in the text of this file. `confirmation_check(fp, real_path)` (optional) is called with the
    Fingerprint of the OPENED face file and its real path before anything else is opened or started, and raises FaceError to refuse (the scene-video exclusion; use void=True for a refusal that
    ends the confirmation). `on_progress(Progress)` is called from the job's thread when the fraction has grown by PROGRESS_STEP and at the end; it must be quick and a fault in it is ignored.
    Keyword arguments: face_folder (the folder named face_camera), engine_dir, key (the recording key of the Binding), gate and permit (from Gate.authorize, not yet started), python (default the
    interpreter of GazeWake, for {python}), start_ns (placed at the start of face-video time 0), and for tests clock, hook(name), job_object, kill_layers, poll_s, exit_grace_s, kill_wait_s.
    Raises FaceError (also BusyError); the permit is ended in every case; nothing is started before Gate.start has said yes."""
    try:
        _check_arguments(manifest, gate, permit, key, confirmation_check, on_progress)
        _check_options(start_ns, poll_s)
        _reserve()
    except BaseException:
        try:
            if isinstance(gate, face.Gate):
                gate.end(permit)
        except Exception:                                   # noqa: BLE001
            pass
        raise
    face_handle = None
    engine_handles: list = []
    published = False
    try:
        real = check_face_path(face_folder, face_file_path)
        try:
            face_handle = open(real, "rb")
        except (OSError, ValueError):
            raise FaceError("request_invalid") from None
        if not stat.S_ISREG(os.fstat(face_handle.fileno()).st_mode):
            raise FaceError("request_invalid")
        fingerprint = face.fingerprint_of(face_handle)
        if confirmation_check is not None:
            confirmation_check(fingerprint, real)
        root, engine_handles = _open_targets(manifest, engine_dir)
        try:
            binding = face.Binding(key, fingerprint, _stamp_of(manifest, engine_handles))
        except OSError:
            raise FaceError("engine_file_missing") from None
        gate.start(permit, binding)
        reader = _make_reader(manifest, permit, start_ns)
        job = _spawn(manifest=manifest, key=key, gate=gate, permit=permit, reader=reader, root=root, real=real, face_handle=face_handle, engine_handles=engine_handles, scratch=None,
                     python=python, clock=clock, hook=hook, job_object=job_object, kill_layers=kill_layers, poll_s=poll_s, exit_grace_s=exit_grace_s, kill_wait_s=kill_wait_s,
                     on_progress=on_progress)
        published = True
        return job
    except BaseException as error:
        _close_all([face_handle, *engine_handles] if face_handle is not None else engine_handles)
        try:
            gate.end(permit)
        except Exception:                                   # noqa: BLE001
            pass
        if isinstance(error, (FaceError, KeyboardInterrupt, SystemExit)):
            raise
        raise FaceError("engine_error") from None           # the words of an unexpected fault could hold a path: they are not passed on
    finally:
        if not published:
            _unreserve()


# ---------------------------------------------------------------------------------------------------------------------------------
# the hook of gazewake/face_io.py (Jobs): the caller keeps the files, the gate and the scratch folder
# ---------------------------------------------------------------------------------------------------------------------------------
class EngineJob:
    """What start_engine_job returns, in the shape that face_io.Jobs uses: progress() -> 0 to 1, cancel(), wait(timeout=None) -> True when over, result() -> face.BinnedResult or raises a FaceError
    (the failure's own code; no_done after a cancel), message() -> the program's own error words (cleaned, known paths hidden, NOT yet through face.engine_message) or None. The Job behind it is
    `job`; state, code, reason, detail, void, withdrawn, contained and join() are passed through."""
    __slots__ = ("job",)

    def __init__(self, job: Job):
        self.job = job

    def progress(self) -> float:
        fraction = self.job.progress().fraction
        return 0.0 if fraction is None else float(fraction)

    def rows(self) -> int:
        """The number of lines of numbers that the program has sent so far (the ones that followed the format): the tab says it while a program runs."""
        return int(self.job.progress().rows)

    def cancel(self) -> bool:
        return self.job.cancel()

    def wait(self, timeout: float | None = None) -> bool:
        return self.job.wait(timeout)

    def join(self, timeout: float | None = None) -> bool:
        return self.job.join(timeout)

    def result(self) -> face.BinnedResult:
        return self.job.result().result

    def message(self) -> str | None:
        return self.job.says

    state = property(lambda self: self.job.state)
    code = property(lambda self: self.job.code)
    reason = property(lambda self: self.job.reason)
    detail = property(lambda self: self.job.detail)
    void = property(lambda self: self.job.void)
    withdrawn = property(lambda self: self.job.withdrawn)
    contained = property(lambda self: self.job.contained)


def start_engine_job(request, *, python=None, start_ns: int = 0, clock: Callable[[], float] = time.monotonic, hook=None, job_object: bool = True, kill_layers=KILL_LAYERS,
                     poll_s: float = POLL_S, exit_grace_s: float = EXIT_GRACE_S, kill_wait_s: float = KILL_WAIT_S) -> EngineJob:
    """Run a program for face_io.Jobs. `request` has the fields manifest (a face.Manifest), engine_dir, video_path (a path in a folder named face_camera), permit (a face.Permit that is LIVE: the caller
    has already called Gate.start with the Binding of the opened face file and program files) and scratch_dir (an empty folder for the program's TEMP and TMP, or None); any object with those
    attributes will do (face_io.EngineRequest is one). The caller holds the opened files, calls Gate.verify when the job is over and Gate.end always, and removes the scratch folder: this function
    calls none of them. Everything else is as in start(): the manifest is judged again, the program gets build_argv and the allowlist environment, a dead permit stops the program at the next look, one
    job at a time (BusyError). Raises FaceError."""
    try:
        manifest, engine_dir, video_path, permit, scratch = request.manifest, request.engine_dir, request.video_path, request.permit, request.scratch_dir
    except AttributeError:
        raise FaceError("request_invalid") from None
    if (not isinstance(permit, face.Permit) or type(engine_dir) is not str or not engine_dir or "\x00" in engine_dir or type(video_path) is not str or not video_path
            or (scratch is not None and (type(scratch) is not str or not scratch or "\x00" in scratch))):
        raise FaceError("request_invalid")
    _judge_manifest(manifest)
    _check_options(start_ns, poll_s)
    _reserve()
    published = False
    try:
        real = check_face_path(os.path.dirname(os.path.realpath(video_path)), video_path)
        root = os.path.realpath(engine_dir)
        if not os.path.isdir(root):
            raise FaceError("engine_file_missing")
        if scratch is not None and not os.path.isdir(scratch):
            raise FaceError("request_invalid")
        reader = _make_reader(manifest, permit, start_ns)
        job = _spawn(manifest=manifest, key="", gate=None, permit=permit, reader=reader, root=root, real=real, face_handle=None, engine_handles=[], scratch=scratch, python=python, clock=clock,
                     hook=hook, job_object=job_object, kill_layers=kill_layers, poll_s=poll_s, exit_grace_s=exit_grace_s, kill_wait_s=kill_wait_s, on_progress=None)
        published = True
        return EngineJob(job)
    except BaseException as error:
        if isinstance(error, (FaceError, KeyboardInterrupt, SystemExit)):
            raise
        raise FaceError("engine_error") from None           # the words of an unexpected fault could hold a path: they are not passed on
    finally:
        if not published:
            _unreserve()


def _abandon(proc, jobh, layers) -> None:
    """The thread could not be made: stop the program that was started."""
    try:
        if "taskkill" in layers and proc.poll() is None:
            _external_kill(proc.pid)
        if "process" in layers:
            proc.kill()
        if "job" in layers and jobh is not None:
            _terminate_job(jobh)
        proc.wait(timeout=KILL_WAIT_S)
    except Exception:                                       # noqa: BLE001
        pass
    try:
        proc.stdout.close()
    except Exception:                                       # noqa: BLE001
        pass
