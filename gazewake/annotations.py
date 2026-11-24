"""The annotation store: the user's own notes on the timeline, kept in one small file per recording.

The file is `annotations_<key>.json` in a folder chosen by the user (default: %LOCALAPPDATA%\\GazeWake\\annotations, or
%GAZEWAKE_HOME%\\annotations), never inside the GazeWake program folder. `key` is the first 16 hex characters of the SHA-256 of the
eye-tracker's recording id, so the file name does not reveal the id. File content: {"version": 1, "revision": n, "items": [...]}.

Writing is atomic: the new content goes to a temporary file in the same folder, then os.replace swaps it in. A crash (or a full disk) between
the two steps leaves the old file untouched. A damaged file is moved aside as *.bad and the list starts empty; the caller is told in plain words.

Two GazeWake windows (or two library entries for one export) may point at the same file. Every store remembers a stamp of the bytes it last read or
wrote; before it answers or saves it looks at the file again, and when somebody else has changed it, it takes the new content over and a save that
was based on the old one is refused with Conflict. The stamp check alone cannot stop two windows that save inside the same few milliseconds (both
would pass the check before either had written, and the second write would replace the first without a word), so a save also holds a short
cross-process lock (SaveLock) from "look at the file" to "the new file is in place": the second window waits for the first, then sees its file and gets
Conflict. So one window can never silently overwrite the other. Reads take no file lock (a store's own thread lock still serves them one at a time). The cli also keeps a second GazeWake from starting on the same
folder (InstanceLock); the stamp check and the save lock are the safety net behind that, and the only protection for a program that does not take
InstanceLock (the Qt window can run beside the browser viewer on one folder).

Also here: the places where GazeWake keeps its own files (home_folder), the atomic writer (reused for settings.json), and local_text(), which
turns a nanosecond time stamp into local clock time through timeutil (Windows' own time-zone data; Python's zoneinfo has none on this PC).
"""
from __future__ import annotations

import csv
import errno
import hashlib
import io
import json
import math
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import localpath, timeutil

try:
    import msvcrt                                           # Windows: byte-range locks for InstanceLock and SaveLock
except ImportError:                                         # not Windows (never the case for the real program): no lock, the stamp check remains
    msvcrt = None
try:
    import fcntl                                            # Unix: flock for SaveLock (InstanceLock is Windows only)
except ImportError:                                         # Windows, or a system without it
    fcntl = None

MAX_ITEMS = 5000
MAX_T_MS = 1e10                                             # about 115 days: far beyond any recording, small enough for date arithmetic
LIMITS = {"id": 40, "lane": 60, "label": 200, "note": 2000, "created": 40}
FIELDS = ("id", "lane", "label", "t0_ms", "t1_ms", "note", "created")
PROGRAM_FOLDER = Path(__file__).resolve().parents[1]
KEY_RE = re.compile(r"[0-9a-f]{16}")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")                   # not allowed in single-line texts
CONTROL_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")   # a note may contain tabs and line breaks
LOCK_NAME = "gazewake.lock"
SAVE_LOCK_WAIT_S = 5.0                                      # how long a save waits for another window's save to end (a test sets a tiny value)
SAVE_LOCK_POLL_S = 0.005                                    # how often it looks again meanwhile
SAVE_BUSY = "Another GazeWake window is saving these notes right now. Try again in a moment."
CSV_HEADER = ["lane", "label", "start_video_s", "end_video_s", "start_local", "end_local", "note"]


class Conflict(Exception):
    """The file was saved by someone else since the caller last read it. `.revision` is the current revision."""

    def __init__(self, revision: int):
        super().__init__(f"The annotations changed in the meantime (now at revision {revision}).")
        self.revision = revision


class StoreError(Exception):
    """The annotations cannot be read or saved for a reason outside the data (folder, disk). The message is plain words."""


# ------------------------------------------------------------------------------------------------ where GazeWake keeps its files
def home_folder() -> Path:
    """%GAZEWAKE_HOME% if set (tests), else %LOCALAPPDATA%\\GazeWake."""
    custom = os.environ.get("GAZEWAKE_HOME")
    base = custom or os.environ.get("LOCALAPPDATA")
    if not base:
        raise StoreError("Windows does not say where GazeWake may keep its settings (LOCALAPPDATA is not set). Choose a folder with --annotations-dir.")
    _require_local(base, "The folder for GazeWake's own files")
    return Path(base) if custom else Path(base) / "GazeWake"


def _require_local(folder, what: str) -> None:
    """Refuse a network folder (and a link that leads to one) before any file-system call touches it."""
    try:
        localpath.require_local(folder, what)
    except localpath.NetworkPathError as e:
        raise StoreError(str(e)) from None


def default_folder() -> Path:
    return home_folder() / "annotations"


def check_folder(folder: str | os.PathLike) -> Path:
    """The annotations folder as a Path, after refusing a place inside the GazeWake program folder (personal data must not end up in the repository)."""
    _require_local(folder, "The annotations folder")           # before resolve(): that would already ask the other computer
    path = Path(folder)
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        raise StoreError("The annotations folder is not a usable folder name.") from None
    if resolved.is_relative_to(PROGRAM_FOLDER.resolve()):
        raise StoreError("The annotations folder must not be inside the GazeWake program folder. Choose another folder with --annotations-dir.")
    return path


def prepare_folder(folder: str | os.PathLike) -> Path:
    """check_folder, then create it and make sure a file can be written there. Used at start-up so that problems show up before work is lost."""
    path = check_folder(folder)
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, probe = tempfile.mkstemp(dir=path, prefix="write_test.", suffix=".tmp")
        os.close(fd)
        os.unlink(probe)
    except OSError:
        raise StoreError("GazeWake cannot save files in the annotations folder (no permission, or the drive is read-only). Choose another folder with --annotations-dir.") from None
    return path


def atomic_write(path: Path, data: bytes) -> None:
    """Write `data` to `path`: the old file stays until the new one is complete (temporary file in the same folder, then os.replace)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace(src: str, dst: Path) -> None:
    """os.replace, tried a few times: on Windows a virus scanner or a sync program may hold the target for a moment."""
    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


def store_key(recording_id: str) -> str:
    """The file key of a recording: the first 16 hex characters of the SHA-256 of its identifier. Never of nothing: an empty identifier would give
    every such recording the same file."""
    if not isinstance(recording_id, str) or not recording_id.strip():
        raise ValueError("A recording needs an identifier before notes can be kept for it.")
    return hashlib.sha256(recording_id.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------ validation
def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _text(value, field: str, n: int, *, allow_empty: bool, multiline: bool = False) -> str:
    where = f"Annotation {n}"
    if not isinstance(value, str):
        raise ValueError(f"{where}: the {field} must be text.")
    if not value and not allow_empty:
        raise ValueError(f"{where}: the {field} must not be empty.")
    if len(value) > LIMITS[field]:
        raise ValueError(f"{where}: the {field} is longer than {LIMITS[field]} characters.")
    if (CONTROL_MULTILINE_RE if multiline else CONTROL_RE).search(value):
        raise ValueError(f"{where}: the {field} contains a control character.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{where}: the {field} contains a character that cannot be saved.") from None
    return value


def _time(value, field: str, n: int) -> float:
    if not _is_number(value):
        raise ValueError(f"Annotation {n}: the {field} must be a number (milliseconds).")
    try:
        x = float(value)
    except OverflowError:
        x = math.inf
    if not math.isfinite(x) or abs(x) > MAX_T_MS:
        raise ValueError(f"Annotation {n}: the {field} is not a usable time.")
    return x


def _now_iso() -> str:
    t = datetime.now(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def validate_items(items) -> list[dict]:
    """Check a list of annotations and return clean copies (known fields only, in a fixed order). Raises ValueError with a plain sentence."""
    if not isinstance(items, list):
        raise ValueError("The annotations must come as a list.")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"There are {len(items)} annotations; GazeWake keeps at most {MAX_ITEMS} per recording.")
    clean, seen = [], set()
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise ValueError(f"Annotation {n} is not an object.")
        if set(it) - set(FIELDS):
            raise ValueError(f"Annotation {n} has a field that GazeWake does not know.")
        a = {"id": _text(it.get("id"), "id", n, allow_empty=False),
             "lane": _text(it.get("lane"), "lane", n, allow_empty=False),
             "label": _text(it.get("label"), "label", n, allow_empty=True)}
        a["t0_ms"] = _time(it.get("t0_ms"), "start time", n)
        t1 = it.get("t1_ms")
        a["t1_ms"] = None if t1 is None else _time(t1, "end time", n)
        if a["t1_ms"] is not None and a["t1_ms"] < a["t0_ms"]:
            raise ValueError(f"Annotation {n}: the end is before the start.")
        a["note"] = _text(it.get("note", ""), "note", n, allow_empty=True, multiline=True)
        created = it.get("created")
        a["created"] = _now_iso() if created is None else _text(created, "created", n, allow_empty=False)
        if a["id"] in seen:
            raise ValueError(f"Annotation {n}: the id is used twice.")
        seen.add(a["id"])
        clean.append(a)
    return clean


def _reject_constant(name: str):
    raise ValueError(f"{name} is not a valid number")


def loads_strict(data: bytes | str):
    """json.loads that refuses NaN / Infinity (Python accepts them by default; browsers do not)."""
    return json.loads(data, parse_constant=_reject_constant)


# ------------------------------------------------------------------------------------------------ time zones
def local_text(ns: int, tz: str) -> str:
    """Local clock time of a time stamp (ns since the Unix epoch, UTC) as ISO 8601 with its UTC offset, e.g. '2026-10-25T02:30:00+01:00'
    (the offset keeps the two equal hours of the night the clocks go back apart). One implementation for the whole program: timeutil."""
    try:
        return timeutil.local_text(ns, tz)
    except OverflowError:
        raise ValueError("This time is outside the range GazeWake can show.") from None


# ------------------------------------------------------------------------------------------------ the store
def _stamp_of(raw: bytes | None) -> bytes:
    """A fingerprint of the bytes of the file (b'' = there is no file)."""
    return b"" if raw is None else hashlib.sha256(raw).digest()


class SaveLock:
    """An exclusive lock between processes (and between stores of one process) that AnnotationStore.replace holds from "look at the file" to "the new file is
    in place", so that two saves cannot both pass the stamp check before either has written. It is a small empty file `annotations_<key>.lock` next to the notes
    (never to be mistaken for notes: another name, no content), locked with a byte-range lock on Windows (msvcrt, like InstanceLock) and with flock elsewhere.
    The operating system lets go of the lock when the process ends or crashes, so there is never a stale lock to clean up.

    The file is made for the save and removed after it (when nobody else is waiting for it: Windows refuses to delete a file that another process has open, and
    on Unix the lock is given up only after the file is gone and a waiting process checks that the file it locked is still the one at the path), so the notes
    folder holds nothing but the notes between two saves.

    `acquire()` waits up to SAVE_LOCK_WAIT_S seconds (looking every SAVE_LOCK_POLL_S) and then raises StoreError with SAVE_BUSY, a plain sentence; callers already turn a
    StoreError into "not saved, trying again". It returns False, and the save goes on without a lock exactly as it did before this lock existed, when no lock can be
    taken here: neither msvcrt nor fcntl exists, the file cannot be made (a read-only folder: the save itself then fails in plain words), or the file system
    refuses locks. The stamp check still protects every save that is not in the same few milliseconds as another."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self._fd: int | None = None

    def __enter__(self) -> "SaveLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> bool:
        """True = this lock is held now. False = no lock is available here (see the class text). Raises StoreError when another save takes longer than SAVE_LOCK_WAIT_S."""
        if self._fd is not None:
            return True
        if msvcrt is None and fcntl is None:
            return False
        deadline = time.monotonic() + SAVE_LOCK_WAIT_S
        fd = None
        refused = 0
        try:
            while True:
                if fd is None:
                    try:
                        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
                    except PermissionError:                     # Windows: another process is deleting the file this very moment (a few microseconds); else a read-only folder
                        refused += 1
                        if refused > 20:
                            return False
                        time.sleep(SAVE_LOCK_POLL_S)
                        continue
                    except OSError:
                        return False
                state = self._try(fd)
                if state == "held":
                    self._fd, fd = fd, None
                    return True
                if state == "none":
                    return False
                if state == "gone":                             # Unix: the holder deleted the file we waited on: lock the new one
                    os.close(fd)
                    fd = None
                    continue
                if time.monotonic() >= deadline:
                    raise StoreError(SAVE_BUSY)
                time.sleep(SAVE_LOCK_POLL_S)
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _try(self, fd: int) -> str:
        """One try without waiting: 'held', 'busy' (somebody else holds it), 'gone' (Unix: the file at the path is not the one locked) or 'none' (no locks here)."""
        if msvcrt is not None:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as e:
                return "busy" if e.errno in (errno.EACCES, errno.EDEADLK) else "none"
            return "held"
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            return "busy" if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK) else "none"
        try:
            there, here = os.stat(self.path), os.fstat(fd)
        except OSError:
            return "gone"
        return "held" if (there.st_ino, there.st_dev) == (here.st_ino, here.st_dev) else "gone"

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        if msvcrt is not None:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self._close(fd)
            self._remove()                                      # fails while another process has the file open: that one removes it later
        else:
            self._remove()                                      # while the lock is still held: whoever waits sees that the file is gone and locks the new one
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            self._close(fd)

    @staticmethod
    def _close(fd: int) -> None:
        try:
            os.close(fd)
        except OSError:
            pass

    def _remove(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass


class AnnotationStore:
    def __init__(self, folder: str | os.PathLike, key: str):
        if not KEY_RE.fullmatch(key):
            raise ValueError("The store key must be 16 lowercase hex characters.")
        self.folder = check_folder(folder)
        self.key = key
        self.path = self.folder / f"annotations_{key}.json"
        self.lock_path = self.folder / f"annotations_{key}.lock"          # the save lock (SaveLock): there only while a save runs
        self.revision = 0
        self.load_note: str | None = None                   # set when a damaged file was set aside: plain words for the user
        self._items: list[dict] = []
        self._stamp = b""                                   # fingerprint of the file as this store last read or wrote it
        self._lock = threading.Lock()
        with self._lock:
            self._sync()

    # ---- reading
    def items(self) -> list[dict]:
        with self._lock:
            self._sync_quietly()
            return [dict(a) for a in self._items]

    def document(self) -> dict:
        with self._lock:
            self._sync_quietly()
            return {"version": 1, "revision": self.revision, "items": [dict(a) for a in self._items]}

    def current_revision(self) -> int:
        """The revision of what is in the file now (another window may have saved since this store last looked)."""
        with self._lock:
            self._sync_quietly()
            return self.revision

    def refresh(self) -> bool:
        """Look at the file again; True if another window has changed it since this store last read or wrote it. Raises StoreError if it cannot be read."""
        with self._lock:
            return self._sync()

    def _sync_quietly(self) -> None:
        """For answering a read: when the file cannot be read right now, serve what is held in memory instead of failing."""
        try:
            self._sync()
        except StoreError:
            pass

    def _read_file(self) -> bytes | None:
        """The bytes of the file, or None if there is none. A virus scanner or a sync program may hold it for a moment: a few short retries."""
        for attempt in range(4):
            try:
                return self.path.read_bytes()
            except FileNotFoundError:
                return None
            except PermissionError:
                if attempt < 3:
                    time.sleep(0.03 * (attempt + 1))
                    continue
            except OSError:
                pass
            break
        raise StoreError("The saved annotations for this recording cannot be read (no permission, or the file is in use).")

    def _sync(self) -> bool:
        """Bring memory up to date with the file (call with the lock held). The stamp is taken from the very bytes that are parsed, so a file that is
        replaced a moment later is noticed the next time. Returns True when the file holds something new (another window saved); a file that vanished
        or became unreadable leaves what this store holds untouched, because that is the user's work and the next save writes it out again."""
        raw = self._read_file()
        stamp = _stamp_of(raw)
        if stamp == self._stamp:
            return False
        if raw is None:
            self._stamp = stamp
            return False
        parsed = self._parse(raw)
        if parsed is None:
            self._set_aside()
            self._stamp = b""
            return False
        self.revision, self._items = parsed
        self._stamp = stamp
        return True

    @staticmethod
    def _parse(raw: bytes) -> tuple[int, list[dict]] | None:
        try:
            doc = loads_strict(raw.decode("utf-8-sig"))
            rev = doc.get("revision") if isinstance(doc, dict) else None
            if not (isinstance(doc, dict) and doc.get("version") == 1 and isinstance(rev, int) and not isinstance(rev, bool) and rev >= 0):
                raise ValueError("unexpected content")
            return rev, validate_items(doc.get("items"))
        except (ValueError, RecursionError):                  # UnicodeDecodeError is a ValueError; so is JSONDecodeError
            return None

    def _set_aside(self) -> None:
        bad = self.path.with_name(self.path.name + ".bad")
        n = 1
        while bad.exists():
            n += 1
            bad = self.path.with_name(f"{self.path.name}.bad{n}")
        try:
            os.replace(self.path, bad)
        except OSError:
            raise StoreError("The saved annotations for this recording are damaged and could not be set aside.") from None
        self.load_note = ("The saved annotations for this recording could not be read, so the list starts empty. "
                          "The damaged file was kept in the annotations folder with the ending .bad.")

    # ---- writing
    def replace(self, items, expected_revision: int | None) -> int:
        """Save `items` as the new list. `expected_revision` is what the caller last saw (None = overwrite without checking the revision, but the new
        revision still builds on the newest one). Raises ValueError (invalid items; plain sentence), Conflict (someone saved in between, in this
        window or in another one: the caller's view is out of date) or StoreError (disk problem, or another window's save has not ended after SAVE_LOCK_WAIT_S seconds:
        see SaveLock). Returns the new revision."""
        if expected_revision is not None and (not isinstance(expected_revision, int) or isinstance(expected_revision, bool)):
            raise ValueError("The revision must be a whole number or null.")
        clean = validate_items(items)
        with self._lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)      # the save lock is a file in the folder; a folder that cannot be made is reported where the notes are written
            except OSError:
                pass
            save_lock = SaveLock(self.lock_path)
            save_lock.acquire()                             # waits while another window saves (StoreError, a plain sentence, when that takes too long)
            try:
                changed = self._sync()                      # the file first: it is the truth, memory only a copy of it
                if expected_revision is not None and (changed or expected_revision != self.revision):
                    raise Conflict(self.revision)
                new = self.revision + 1
                data = json.dumps({"version": 1, "revision": new, "items": clean}, ensure_ascii=False, indent=1, allow_nan=False).encode("utf-8")
                try:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    self._remove_stale_temp_files()
                    atomic_write(self.path, data)
                except OSError:
                    raise StoreError("GazeWake could not save the annotations (the folder may be read-only, full, or on a drive that was disconnected).") from None
                self.revision, self._items, self._stamp = new, clean, _stamp_of(data)
                return new
            finally:
                save_lock.release()

    def _remove_stale_temp_files(self) -> None:
        """Leftovers of a crash between 'temporary file written' and 'swapped in'. Only old ones: another GazeWake window may be writing right now."""
        for tmp in self.folder.glob(self.path.name + ".*.tmp"):
            try:
                if time.time() - tmp.stat().st_mtime > 60:
                    tmp.unlink()
            except OSError:
                pass

    # ---- export
    def to_csv(self, tz: str, t0_ns: int) -> bytes:
        """UTF-8 with BOM (Excel), CRLF. Times: seconds on the video clock, and local clock time in `tz`. Raises ValueError for an unknown zone."""
        rows = sorted(self.items(), key=lambda a: (a["t0_ms"], a["id"]))
        out = io.StringIO(newline="")
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(CSV_HEADER)
        for a in rows:
            t1 = a["t1_ms"]
            w.writerow([_cell(a["lane"]), _cell(a["label"]), _video_seconds(a["t0_ms"]), "" if t1 is None else _video_seconds(t1),
                        local_text(t0_ns + round(a["t0_ms"] * 1_000_000), tz), "" if t1 is None else local_text(t0_ns + round(t1 * 1_000_000), tz), _cell(a["note"])])
        return ("﻿" + out.getvalue()).encode("utf-8")


def _video_seconds(ms: float) -> str:
    """Seconds on the video clock with three decimals, the milliseconds CUT OFF (floor), exactly like the time the page shows next to the video:
    167.5197 ms is 0.167, not 0.168."""
    whole = math.floor(ms)
    seconds, rest = divmod(abs(whole), 1000)
    return f"{'-' if whole < 0 else ''}{seconds}.{rest:03d}"


def _cell(text: str) -> str:
    """A spreadsheet reads a cell that starts with = + - @ as a formula; a leading apostrophe keeps it text."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


# ------------------------------------------------------------------------------------------------ one GazeWake per annotations folder
class InstanceLock:
    """Keeps a second GazeWake from starting on the same annotations folder (two windows that both save would fight over the same files).

    The first instance holds a byte-range lock on the file `gazewake.lock` in the folder for as long as it runs. Windows lets go of the lock by itself
    when the program ends or crashes, so there is never a stale lock to clean up. A second instance cannot get the lock and says so. The file also
    carries, behind the locked byte, the port and the start time of the running instance (so the message can name them). The secret address of the
    running instance is NOT written there: a credential does not belong in a file, and the folder may be one the user shares.

    If the lock cannot be taken for any other reason (read-only folder, a file system without locks) the program simply goes on without it: the
    stamp check in AnnotationStore still refuses a save that would overwrite another window's work."""

    def __init__(self, folder: str | os.PathLike):
        self.path = Path(folder) / LOCK_NAME
        self._fd: int | None = None

    def acquire(self) -> bool:
        """True = this instance may go on (it holds the lock, or the lock is not available here). False = another GazeWake holds it."""
        if msvcrt is None or self._fd is not None:
            return True
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_BINARY, 0o600)
        except OSError:
            return True
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as e:
            os.close(fd)
            return e.errno not in (errno.EACCES, errno.EDEADLK)
        self._fd = fd
        try:
            os.ftruncate(fd, 1)                             # whatever an earlier instance left behind the locked byte is out of date
        except OSError:
            pass
        return True

    def publish(self, port: int) -> None:
        """Say which port this instance listens on and since when (behind the locked byte, so that another instance can read it)."""
        if self._fd is None:
            return
        data = json.dumps({"port": int(port), "started": time.strftime("%H:%M")}).encode("ascii")
        try:
            os.lseek(self._fd, 1, os.SEEK_SET)
            os.write(self._fd, data)
        except OSError:
            pass

    def holder(self) -> dict:
        """What the running instance published: {'port': int, 'started': 'HH:MM'}, with only the keys that could be read."""
        try:
            with open(self.path, "rb") as f:
                f.seek(1)
                doc = json.loads(f.read(512).decode("ascii"))
        except (OSError, ValueError):
            return {}
        out = {}
        if isinstance(doc, dict):
            if isinstance(doc.get("port"), int) and not isinstance(doc.get("port"), bool) and 0 < doc["port"] < 65536:
                out["port"] = doc["port"]
            if isinstance(doc.get("started"), str) and re.fullmatch(r"\d{2}:\d{2}", doc["started"]):
                out["started"] = doc["started"]
        return out

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
