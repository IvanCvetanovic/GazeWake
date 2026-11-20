"""The files side of the Face add-on (Phase 9, planned release 0.13.0): what is saved, what lies in the folder next to a recording, the programs that the owner installed, the one job at a time,
and the lines and the file of numbers that come out. OPTIONAL and OFF unless the owner switches it on (features.enabled("face")): gazewake/api_face.py is the only module that imports this one, so
with the switch off nothing here is even loaded. Importing it starts nothing, opens nothing and prints nothing. Standard library only. It starts no program: the runner is another module
(gazewake/face_engine.py) that this one reaches only through the starter that api_face hands to Jobs. EXPERIMENTAL: built and tested on made-up numbers only.

WHAT IS SAVED. Two kinds of file in the notes folder (the folder of annotations_<key>.json), named by the 16 hex characters of the recording's key and never by a name:
  face_<key>.json            {"version": 1, "revision": n, "confirmation": the record of gazewake/face.py or null, "result": null or {"file", "source", "stamp", "saved_utc"}}
  face_<key>_<fp8>.json      the numbers (face.result_to_json), <fp8> being 8 hex characters of the fingerprint of the face file
The first is written like every store of this program (FaceStore, modelled on the alignment store): atomically, with a revision, a Conflict when somebody saved in between (also when the
revision is the same and the content is not), and a damaged file is set aside as *.bad with a plain note. The confirmation is saved WITH the results, because the results are saved. FaceStore.delete_all()
removes every file whose name starts with face_<key> (results of other files, set-aside files and temporary leftovers included).

WHAT IS READ. Only the files of ONE folder called face_camera, next to the recording's zip file: list_folder() lists that folder (and nothing else) and look() reads at most 40,960 bytes of
each candidate for its fingerprint. A candidate is a table (.csv), a recording that a program has to read (.mp4 .mov .m4v .avi .mkv .webm) or a zip file (always refused). A candidate that
is the scene video of ANY recording of the library (same size and same sampled bytes, whatever its name and time), a zip file of the library, a link to one, or a copy of one is refused at
listing, at confirmation and again at the start of a job (SceneIndex, Jobs.start). Limit: a copy that was converted again is not found. Names and paths stay inside this module and the routes.

THE JOB. Jobs.start() reserves the one place for a job, sweeps what an earlier run left in face_tmp (nothing else runs), opens the file, works out the fingerprint ON THE OPENED HANDLE, asks the scene exclusion again, opens the files of the program (an engine
run), asks Gate.start(), and only then starts the thread. The thread reads the table through a watch on the opened handle (cancel, size and time are looked at before every block), and a
finished result is checked once more (the fingerprint on the handle, Gate.verify) and kept by the commit function that api_face supplies, under api_face's lock, which looks at `withdrawn` and at the
permit again. A job that was stopped or whose confirmation was withdrawn keeps nothing and records no outcome.
"""
from __future__ import annotations

import array
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Callable, NamedTuple

from . import annotations, face, localpath, zipmember
from .annotations import Conflict, StoreError, atomic_write, loads_strict

__all__ = [
    "Refusal", "ERRORS", "LOCAL", "known_code", "sentence_of", "status_of", "STORE_VERSION", "FaceStore", "shared_store", "forget_stores", "real_place", "inside", "binding_key", "recordings_share_folder",
    "Candidate", "Listing", "list_folder", "Seen", "Looked", "look", "classify", "check_scene", "guard_cell", "SceneSet", "SceneIndex", "EngineInfo", "discover_engines", "open_stamp", "restamp", "engine_mark", "close_all_quietly",
    "build_tracks", "to_csv", "IMPORT_STAMP", "sweep_temp", "new_scratch", "remove_scratch", "EngineRequest", "Plan", "Job", "Jobs", "BusyError", "Outcome", "modified_text", "result_summary",
    "MAX_SCAN", "MAX_CANDIDATES", "MAX_ENGINE_FOLDERS", "MAX_LIBRARY", "MAX_SCENE_MEMBERS", "ENGINES_FOLDER", "ENGINE_FILE", "TEMP_FOLDER", "RESULT_NAME_RE", "THREAD_NAME", "SOURCE_TABLE", "SOURCE_PROGRAM",
]

STORE_VERSION = 1
ENGINES_FOLDER = "face_engines"                             # <home>/face_engines/<one folder per program>/engine.json
ENGINE_FILE = "engine.json"
TEMP_FOLDER = "face_tmp"                                    # <notes folder>/face_tmp/<random>: a scratch folder of one job, swept at the next start
MAX_SCAN = 2000                                             # entries of face_camera that are looked at; a folder with more is "unreadable"
MAX_CANDIDATES = 24                                         # files of the kinds above that are described; more is "unreadable"
MAX_ENGINE_FOLDERS = 8
MAX_LIBRARY = 200                                           # recordings whose scene video is fingerprinted for the exclusion
MAX_SCENE_MEMBERS = 8                                        # stored .mp4 members of one zip that are fingerprinted (an export holds one; the others are what a Mac adds)
MAX_OUTCOMES = 256
MAX_STAMP_CHARS = 600
JOIN_S = 10.0                                               # how long close() waits for a job that is stopping
DELETE_TRIES = 4                                            # a file that another program holds (a scanner, a backup tool) is tried this many times ...
DELETE_BACKOFF_S = 0.03                                     # ... with this much more waiting before each new try
THREAD_NAME = "gazewake-face-job"
SOURCE_TABLE, SOURCE_PROGRAM = "table", "program"
KEY_RE = re.compile(r"[0-9a-f]{16}")
FP8_RE = re.compile(r"[0-9a-f]{8}")
RESULT_NAME_RE = re.compile(r"face_([0-9a-f]{16})_([0-9a-f]{8})\.json")
GONE_CODES = ("not_confirmed", "confirmation_withdrawn")    # a job that ended because its confirmation went leaves no outcome
IMPORT_STAMP = "Numbers read from a table that another program wrote. GazeWake does not know which program."
SUFFIX_KIND = {".csv": "table", ".zip": "archive", **{suffix: "video" for suffix in face.VIDEO_SUFFIXES}}
REFUSED_CODES = ("scene_video", "zip_file", "outside_folder")

# ---------------------------------------------------------------------------------------------------------------------------------
# refusals of this module that gazewake/face.py has no sentence for (fixed sentences: nothing of a file, a program or a path is ever repeated)
# ---------------------------------------------------------------------------------------------------------------------------------
LOCAL: dict[str, tuple[int, str]] = {
    "several_recordings": (409, "Several recordings are stored in the same folder, so GazeWake cannot tell which one the face file belongs to. Nothing was read. Put each recording in a "
                                "folder of its own."),
    "outside_folder": (409, "This file is a link to a place outside the folder called face_camera, so it was not used. Nothing was read."),
    "file_unreadable": (409, face.STATE_TEXT["unreadable"]),
    "no_file": (409, face.STATE_TEXT["no_file"]),
    "several_files": (409, face.STATE_TEXT["several_files"]),
    "engine_required": (400, "Please choose the program that should read this recording."),
    "engine_not_needed": (400, "A table of numbers is read by GazeWake itself. No program is needed."),
    "engine_unknown": (409, "The program you chose is not there any more. Please look at the list again."),
    "engine_unusable": (409, "The program you chose cannot be used."),
    "no_engine": (409, face.NO_ENGINE_TEXT),
    "busy": (409, "A reading is already running. Stop it, or wait until it has finished."),
    "job_running": (409, "The reading is still running. Stop it first."),
    "no_result": (409, "There are no numbers to show. Read the numbers first; if the file was replaced, confirm it again."),
    "revision_changed": (409, "The saved face data were changed somewhere else. Please look at the page again."),
    "save_failed": (409, "The numbers could not be saved on this PC. Nothing was kept."),
    "delete_failed": (409, "GazeWake could not delete all the saved face data from this PC, because another program may be using the files. Close that program and try again."),
    "cancelled": (409, face.STATE_TEXT["cancelled"]),
    "request_invalid": (400, "The request does not have the shape GazeWake expects. Reload the page and try again."),
}


def sentence_of(code: str) -> str:
    """The fixed sentence of a code of gazewake/face.py or of LOCAL."""
    if code in LOCAL:
        return LOCAL[code][1]
    return face.SENTENCES[code]


def status_of(code: str) -> int:
    if code in LOCAL:
        return LOCAL[code][0]
    return face.STATUS_OF_CODE[code]


def known_code(code, default: str = "engine_error") -> str:
    """`code` when GazeWake has a sentence and a status for it (face.SENTENCES or LOCAL), 'busy' for the runner's own 'engine_busy' (its one-job slot was taken), else `default`. A runner is
    another module: a code that it makes up must never reach sentence_of() or status_of() (a KeyError there would be a 500 on the status page)."""
    if code == "engine_busy":
        return "busy"
    return code if type(code) is str and (code in LOCAL or code in face.SENTENCES) else default


class Refusal(ValueError):
    """A refusal of this module with a fixed plain sentence (`str(e)`), a short code (`e.code`, a key of LOCAL), the status a route answers it with and `e.void` (as face.FaceError)."""

    def __init__(self, code: str, *, void: bool = False):
        super().__init__(LOCAL[code][1])
        self.code, self.status, self.void = code, LOCAL[code][0], bool(void)


ERRORS = (face.FaceError, Refusal)


class BusyError(Exception):
    """Another reading runs (or is being started): the route answers 409 busy."""


class _Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------------------------------
# places and keys
# ---------------------------------------------------------------------------------------------------------------------------------
def real_place(path) -> str:
    """A path as the place it really is (links and junctions resolved, letter case folded), so that two names for one place are one place. A place on a network, or a link to one, is
    not resolved (asking a network for the real path could stall the request): its own text stands."""
    text = os.fspath(path)
    try:
        if localpath.is_network_path(text) or localpath.link_points_to_network(text):
            return os.path.normcase(os.path.abspath(text))
        return os.path.normcase(os.path.realpath(text))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(text))


def inside(child: str, parent: str) -> bool:
    """True when the real place `child` lies below the real place `parent`."""
    a, b = os.path.normcase(child), os.path.normcase(parent)
    try:
        return a != b and os.path.commonpath([a, b]) == b
    except ValueError:
        return False


def binding_key(store_key: str, folder_place: str) -> str:
    """The key the gate binds a confirmation to: the recording's key and, after a colon, 8 hex characters of the real place of the folder of its zip file. The files of the store are named by the
    recording's key alone (so that 'delete' always reaches them); a record of ANOTHER folder (a second copy of the same export) is not this folder's confirmation and is neither voided nor shown."""
    return f"{store_key}:{hashlib.sha256(folder_place.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}"


def recordings_share_folder(rid: str, entries) -> bool:
    """True when another recording than `rid` is stored in the same folder as `rid` (the folder called face_camera would then belong to both). Two names for one zip file (the same real place) are
    ONE recording; two zip files in one real folder are two."""
    mine = None
    others = []
    for e in entries:
        place = real_place(e.zip_path)
        folder = os.path.dirname(place)
        if e.rid == rid:
            mine = (place, folder)
        else:
            others.append((place, folder))
    return mine is not None and any(folder == mine[1] and place != mine[0] for place, folder in others)


def modified_text(mtime_ns) -> str | None:
    """'YYYY-MM-DD' (UTC) of a modification time, or None when it is not a time that can be written."""
    try:
        t = time.gmtime(mtime_ns / 1e9)
        return f"{t.tm_year:04d}-{t.tm_mon:02d}-{t.tm_mday:02d}"
    except (OverflowError, OSError, ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------------------------------------------------------------
_DOC_KEYS = frozenset({"version", "revision", "confirmation", "result"})
_RESULT_ENTRY_KEYS = frozenset({"file", "source", "stamp", "saved_utc"})


def _check_doc(doc, key: str) -> tuple[int, dict | None, dict | None]:
    """(revision, confirmation, result) of a document of the store, or ValueError. The record of the confirmation is only required to be an object here: the gate judges it."""
    if type(doc) is not dict or set(doc) != _DOC_KEYS or type(doc["version"]) is not int or doc["version"] != STORE_VERSION:
        raise ValueError("unexpected content")
    rev, conf, res = doc["revision"], doc["confirmation"], doc["result"]
    if type(rev) is not int or not 0 <= rev <= 2 ** 31 or not (conf is None or type(conf) is dict):
        raise ValueError("unexpected content")
    if res is not None:
        if type(res) is not dict or set(res) != _RESULT_ENTRY_KEYS:
            raise ValueError("unexpected content")
        m = RESULT_NAME_RE.fullmatch(res["file"]) if type(res["file"]) is str else None
        stamp = res["stamp"]
        if (m is None or m.group(1) != key or res["source"] not in (SOURCE_TABLE, SOURCE_PROGRAM) or not (stamp is None or (type(stamp) is str and len(stamp) <= MAX_STAMP_CHARS
                                                                                                                              and face.clean_text(stamp) == stamp and stamp))):
            raise ValueError("unexpected content")
        face.check_utc(res["saved_utc"])
    return rev, conf, res


def _copy(x):
    return None if x is None else json.loads(json.dumps(x))


class FaceStore:
    """face_<key>.json and the result files next to it in the notes folder. Thread-safe; looks at the file again before it answers and before it saves, so that two windows (or two library
    entries of one export) never overwrite each other silently. Reading never creates a folder or a file; only a save does."""

    def __init__(self, folder, key: str):
        if not KEY_RE.fullmatch(key):
            raise ValueError("The store key must be 16 lowercase hex characters.")
        self.folder = annotations.check_folder(folder)
        self.key = key
        self.path = self.folder / f"face_{key}.json"
        self.revision = 0
        self.load_note: str | None = None
        self._confirmation: dict | None = None
        self._result: dict | None = None
        self._stamp = b""
        self._unseen = False                    # a change by somebody else, found by a read inside a write, that no page has been shown yet
        self._unlink = os.unlink                # (the one way a file is deleted: a test puts a failing one here)
        self.left_over: tuple = ()              # the names (never shown) that the last delete_all() could not delete: the files are blank by then when it could overwrite them
        self._lock = threading.Lock()
        with self._lock:
            self._sync()

    # ---- reading
    def document(self, serve: bool = True) -> dict:
        """{"version", "revision", "confirmation", "result"} of what is in the file now. `serve=True` (the default) is a read whose answer goes to a page: whatever it finds is then known to
        that page. `serve=False` is a read inside a write: a change by somebody else that it finds is NOT known to the page that asked for the write (it may carry the same revision number and
        other content), so it is remembered until `take_unseen` or a save looks at it."""
        with self._lock:
            changed = self._sync_quietly()
            if serve:
                self._unseen = False
            elif changed:
                self._unseen = True
            return {"version": STORE_VERSION, "revision": self.revision, "confirmation": _copy(self._confirmation), "result": _copy(self._result)}

    def look(self) -> tuple[int, bool]:
        """(the revision of what is in the file now, whether a change by somebody else was found that no page has been shown): the look that a write takes before it saves. ONE step under the
        lock, so that a reader of another window cannot take the change away between the read and the check; the change counts as told once it is answered (the answer carries the newest revision)."""
        with self._lock:
            changed = self._sync_quietly()
            seen = self._unseen or changed
            self._unseen = False
            return self.revision, seen

    def _sync_quietly(self) -> bool:
        try:
            return self._sync()
        except StoreError:
            return False

    def _read(self, path: Path, limit: int | None = None) -> bytes | None:
        """The bytes of a file, or None when there is none. A virus scanner may hold it for a moment: a few short retries."""
        for attempt in range(4):
            try:
                if limit is None:
                    return path.read_bytes()
                with open(path, "rb") as f:
                    return f.read(limit + 1)
            except FileNotFoundError:
                return None
            except PermissionError:
                if attempt < 3:
                    time.sleep(0.03 * (attempt + 1))
                    continue
            except OSError:
                pass
            break
        raise StoreError("The saved face data for this recording cannot be read (no permission, or the file is in use).")

    def _sync(self) -> bool:
        raw = self._read(self.path)
        stamp = b"" if raw is None else hashlib.sha256(raw).digest()
        if stamp == self._stamp:
            return False
        if raw is None:
            self._stamp = stamp
            return False
        try:
            rev, conf, res = _check_doc(loads_strict(raw.decode("utf-8-sig")), self.key)
        except (ValueError, RecursionError):
            self._set_aside(self.path)
            self._stamp = b""
            return False
        self.revision, self._confirmation, self._result, self._stamp = rev, conf, res, stamp
        return True

    def _set_aside(self, path: Path) -> None:
        bad = path.with_name(path.name + ".bad")
        n = 1
        while bad.exists():
            n += 1
            bad = path.with_name(f"{path.name}.bad{n}")
        try:
            os.replace(path, bad)
        except OSError:
            raise StoreError("The saved face data for this recording are damaged and could not be set aside.") from None
        self.load_note = ("The saved face data for this recording could not be read, so they start empty. The damaged file was kept in the notes folder with the ending .bad. "
                          "Delete the face data to remove it.")

    # ---- writing
    def replace(self, confirmation, result, expected_revision: int | None) -> int:
        """Save `confirmation` (a record or None) and `result` (the entry or None) as the new content. `expected_revision` is what the caller last saw (None: no check, the new revision still builds
        on the newest one). Raises ValueError (not a valid document), Conflict (somebody saved in between: also with the same revision and other content) or StoreError (disk). Returns the revision."""
        if expected_revision is not None and (type(expected_revision) is not int):
            raise ValueError("The revision must be a whole number or null.")
        with self._lock:
            changed = self._sync() or self._unseen
            if expected_revision is not None and (changed or expected_revision != self.revision):
                self._unseen = False
                raise Conflict(self.revision)
            self._unseen = False
            new = self.revision + 1
            doc = {"version": STORE_VERSION, "revision": new, "confirmation": _copy(confirmation), "result": _copy(result)}
            _check_doc(doc, self.key)
            data = json.dumps(doc, ensure_ascii=True, indent=1, allow_nan=False).encode("utf-8")
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._remove_stale_temp_files()
                atomic_write(self.path, data)
            except OSError:
                raise StoreError("GazeWake could not save the face data (the folder may be read-only, full, or on a drive that was disconnected).") from None
            self.revision, self._confirmation, self._result, self._stamp = new, doc["confirmation"], doc["result"], hashlib.sha256(data).digest()
            return new

    def _remove_stale_temp_files(self) -> None:
        for tmp in self.folder.glob(self.path.name + ".*.tmp"):
            try:
                if time.time() - tmp.stat().st_mtime > 60:
                    tmp.unlink()
            except OSError:
                pass

    # ---- the result files
    def result_name(self, fp8: str) -> str:
        if not FP8_RE.fullmatch(fp8):
            raise ValueError("A result needs 8 hex characters.")
        return f"face_{self.key}_{fp8}.json"

    def write_result(self, fp8: str, result: "face.BinnedResult") -> str:
        """Save the numbers of `result` as face_<key>_<fp8>.json (atomically) and return the file's name. Refuses text above face.MAX_RESULT_BYTES (output_too_big)."""
        name = self.result_name(fp8)
        data = json.dumps(face.result_to_json(result), separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(data) > face.MAX_RESULT_BYTES:
            raise face.FaceError("output_too_big")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write(self.folder / name, data)
        except OSError:
            raise StoreError("GazeWake could not save the face data (the folder may be read-only, full, or on a drive that was disconnected).") from None
        return name

    def read_result(self, name: str) -> "face.BinnedResult | None":
        """The numbers of the result file `name`, or None when there is no such file or it cannot be used (then it is set aside as *.bad and `load_note` says so)."""
        m = RESULT_NAME_RE.fullmatch(name)
        if m is None or m.group(1) != self.key:
            return None
        path = self.folder / name
        raw = self._read(path, face.MAX_RESULT_BYTES)
        if raw is None:
            return None
        try:
            if len(raw) > face.MAX_RESULT_BYTES:
                raise face.FaceError("result_invalid")
            return face.result_from_json(loads_strict(raw.decode("utf-8")))
        except (ValueError, RecursionError, face.FaceError):
            with self._lock:
                self._set_aside(path)
            return None

    def remove_result_files(self, keep: str | None = None) -> int:
        """Delete every result file of this key except `keep`. Returns how many. (A file that cannot be deleted is emptied; the pointer to a result is in the document, so it is not served.)"""
        return self._delete(lambda name: RESULT_NAME_RE.fullmatch(name) is not None and name != keep)[0]

    def delete_all(self) -> int:
        """Delete everything of this key: the document, every result file, every set-aside file, every leftover. Returns how many files were deleted. Makes no folder. A file that cannot be deleted
        (another program holds it) is tried again a few times, then overwritten in place with nothing (the document with an empty one), so that it cannot be taken for a valid record after a restart;
        what is still there is named in `left_over` (the route says so, in a fixed sentence)."""
        n, stuck = self._delete(lambda name: True)
        with self._lock:
            self.revision, self._confirmation, self._result, self._stamp = 0, None, None, b""
            self.left_over = tuple(stuck)
        return n

    def _delete(self, wanted: Callable[[str], bool]) -> tuple[int, list]:
        """(how many files of this key were deleted, the names that are still there afterwards). Scans outside the lock of the store."""
        prefix = f"face_{self.key}"
        names = []
        try:
            with os.scandir(self.folder) as entries:
                for entry in entries:
                    base = re.sub(r"\.(?:bad[0-9]*|[^.]*\.tmp)$", "", entry.name)
                    if (base == prefix + ".json" or re.fullmatch(re.escape(prefix) + r"_[0-9a-f]{8}\.json", base)) and wanted(base) and entry.is_file(follow_symlinks=False):
                        names.append(entry.name)
        except OSError:
            return 0, []
        removed = 0
        stuck = names
        for attempt in range(DELETE_TRIES):
            left = []
            for name in stuck:
                try:
                    self._unlink(self.folder / name)
                    removed += 1
                except FileNotFoundError:
                    pass
                except OSError:
                    left.append(name)
            stuck = left
            if not stuck:
                break
            if attempt < DELETE_TRIES - 1:
                time.sleep(DELETE_BACKOFF_S * (attempt + 1))
        for name in stuck:
            self._blank(name)
        return removed, stuck

    def _blank(self, name: str) -> bool:
        """The last resort for a file that cannot be deleted: its content is overwritten in place (the document by an empty document of the next revision, every other file by nothing). True when it worked."""
        path = self.folder / name
        try:
            if name == self.path.name:
                with self._lock:
                    data = json.dumps({"version": STORE_VERSION, "revision": self.revision + 1, "confirmation": None, "result": None}, ensure_ascii=True, indent=1, allow_nan=False).encode("utf-8")
                    with open(path, "r+b") as f:
                        f.truncate(0)
                        f.write(data)
                        f.flush()
            else:
                with open(path, "r+b") as f:
                    f.truncate(0)
            return True
        except OSError:
            return False


_STORES: dict[tuple[str, str], FaceStore] = {}
_STORES_LOCK = threading.Lock()


def shared_store(folder, key: str) -> FaceStore:
    """The one FaceStore of this program for the file (folder, key)."""
    where = (os.path.normcase(os.path.abspath(folder)), key)
    with _STORES_LOCK:
        store = _STORES.get(where)
        if store is None:
            store = _STORES[where] = FaceStore(folder, key)
        return store


def forget_stores() -> None:
    """Drop the stores that this program keeps in memory (tests)."""
    with _STORES_LOCK:
        _STORES.clear()


# ---------------------------------------------------------------------------------------------------------------------------------
# the folder next to the recording
# ---------------------------------------------------------------------------------------------------------------------------------
class Candidate(NamedTuple):
    """A file of the folder called face_camera: its `path` (never leaves this module and the routes), its real `place`, its kind ('table', 'video' or 'archive'), size, modification time, and
    whether it is a link to a place `outside` the folder or `network`."""
    path: str
    place: str | None
    kind: str
    size: int
    mtime_ns: int
    outside: bool
    network: bool


class Listing(NamedTuple):
    """`state` 'none' (no such folder), 'listed' (`items` sorted by name) or 'unreadable' (the folder cannot be used, or holds too many entries)."""
    state: str
    folder: str | None
    items: tuple


def _suffix_kind(name: str) -> str | None:
    return SUFFIX_KIND.get(os.path.splitext(name.rstrip(" ."))[1].lower())


def list_folder(zip_folder: str, *, scan=None) -> Listing:
    """List <zip_folder>/face_camera: up to MAX_SCAN entries; files of the kinds above (any letter case; a name with dots and spaces at its end counts without them) become Candidates, in the order of
    their names. A folder that is a link to a place outside `zip_folder`, anything on a network, a folder that cannot be read and a folder with more than MAX_SCAN entries or MAX_CANDIDATES files of the
    kinds are 'unreadable'. A file that is a link to a network is not asked for its size (that would contact the other computer). Reads no file."""
    folder = os.path.join(zip_folder, face.FACE_FOLDER)
    try:
        if localpath.is_network_path(folder) or localpath.link_points_to_network(folder):
            return Listing("unreadable", None, ())
        if not os.path.isdir(folder):
            return Listing("none", None, ())
        real_folder = os.path.realpath(folder)
        if not inside(real_folder, os.path.realpath(zip_folder)):
            return Listing("unreadable", None, ())
        items: list[Candidate] = []
        seen = 0
        with (scan or os.scandir)(folder) as entries:
            for entry in sorted(entries, key=lambda e: e.name.lower()):
                seen += 1
                if seen > MAX_SCAN:
                    return Listing("unreadable", None, ())
                kind = _suffix_kind(entry.name)
                if kind is None:
                    continue
                if localpath.link_points_to_network(entry.path, entry):
                    items.append(Candidate(entry.path, None, kind, 0, 0, True, True))
                else:
                    try:
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                        place = os.path.realpath(entry.path)
                    except OSError:
                        continue
                    items.append(Candidate(entry.path, os.path.normcase(place), kind, st.st_size, st.st_mtime_ns, not inside(place, real_folder), False))
                if len(items) > MAX_CANDIDATES:
                    return Listing("unreadable", None, ())
    except OSError:
        return Listing("unreadable", None, ())
    return Listing("listed", folder, tuple(items))


# ---------------------------------------------------------------------------------------------------------------------------------
# the scene video and the zip files of the library (what a face file may never be)
# ---------------------------------------------------------------------------------------------------------------------------------
class SceneSet(NamedTuple):
    """`zip_places`: the real paths of the zip files of the library; `zip_fps`: the Fingerprints of those files themselves; `scene_fps`: the Fingerprints of the scene video inside each."""
    zip_places: tuple
    zip_fps: tuple
    scene_fps: tuple


class SceneIndex:
    """The fingerprints of the library's zip files and of the scene video inside each, worked out when first asked for and kept by (real path, size, modification time). Reading is a few
    blocks of each file (face.MAX_FINGERPRINT_BYTES) and the zip's table of contents. An entry none of whose .mp4 members can be read as a stored member has no scene fingerprint (it cannot be excluded)."""

    def __init__(self, *, opener=open):
        self._opener = opener
        self._lock = threading.Lock()
        self._cache: OrderedDict = OrderedDict()

    def snapshot(self, entries) -> SceneSet:
        places, zfps, sfps = [], [], []
        for entry in list(entries)[:MAX_LIBRARY]:
            path = entry.zip_path
            place = real_place(path)
            places.append(place)
            try:
                st = os.stat(path)
            except OSError:
                continue
            key = (place, st.st_size, st.st_mtime_ns)
            with self._lock:
                got = self._cache.get(key)
            if got is None:
                got = self._compute(path)                                   # (outside the lock: it reads files)
                with self._lock:
                    self._cache[key] = got
                    while len(self._cache) > 2 * MAX_LIBRARY:
                        self._cache.popitem(last=False)
            if got[0] is not None:
                zfps.append(got[0])
            sfps.extend(got[1])
        return SceneSet(tuple(places), tuple(zfps), tuple(sfps))

    def _compute(self, path):
        """(Fingerprint of the zip itself or None, a tuple of the Fingerprints of its stored videos). EVERY stored member that ends in .mp4 counts, the ones that a Mac adds when it repacks a folder
        (`__MACOSX/.../._name.mp4`) included: the exclusion then covers whichever of them the player takes for the scene video (at most MAX_SCENE_MEMBERS of a zip)."""
        zip_fp = None
        scene_fps = []
        try:
            with self._opener(path, "rb") as handle:
                zip_fp = face.fingerprint_of(handle)
        except (OSError, face.FaceError):
            pass
        try:
            with zipfile.ZipFile(path) as zf:
                names = [i.filename for i in zf.infolist() if not i.is_dir() and i.filename.lower().endswith(".mp4")][:MAX_SCENE_MEMBERS]
        except (OSError, zipfile.BadZipFile, EOFError, ValueError):
            names = []
        for name in names:
            try:
                member = zipmember.locate_stored(path, name)
                scene_fps.append(face.fingerprint(None, member.size, 0, block_reader=lambda _h, offset, length, member=member: zipmember.read_range(member, offset, length)))
            except (OSError, zipfile.BadZipFile, zipmember.NotStreamable, face.FaceError, KeyError, ValueError, EOFError):
                continue
        return zip_fp, tuple(scene_fps)


class Seen(NamedTuple):
    """A candidate as the page may hear of it: `label` ('Face file 1'), its Fingerprint (None when it was not read) and `code`, None when it can be used, else the code of what is wrong."""
    cand: Candidate
    label: str
    fp: "face.Fingerprint | None"
    code: str | None


class Looked(NamedTuple):
    """What look() found. `state`: 'found' (exactly one candidate can be used: `chosen`), 'no_file', 'several_files', 'refused' (every candidate is a scene video, a zip file or a link) or
    'unreadable'. `problem` is the code of the first fault when no candidate can be used (None otherwise). `scenes` is the SceneSet that was used (None when no candidate was looked at)."""
    state: str
    folder: str | None
    seen: tuple
    chosen: "Seen | None"
    problem: str | None
    scenes: "SceneSet | None" = None


def classify(c: Candidate, scenes: SceneSet, opener=open) -> tuple["face.Fingerprint | None", str | None]:
    """(fingerprint, code) of a candidate. code None = usable. A zip file, a link out of the folder and a candidate of size 0 or of a table above face.MAX_CSV_BYTES are not read at all."""
    if c.kind == "archive":
        return None, "zip_file"
    if c.network:
        return None, "outside_folder"
    if c.outside:
        return None, ("zip_file" if any(face.same_place(c.place, z) for z in scenes.zip_places) else "outside_folder")
    if c.size <= 0:
        return None, "no_rows"
    if c.kind == "table" and c.size > face.MAX_CSV_BYTES:
        return None, "file_too_large"
    try:
        with opener(c.path, "rb") as handle:
            fp = face.fingerprint_of(handle)
    except (OSError, face.FaceError):
        return None, "file_unreadable"
    code = face.scene_video_problem(c.place, fp, zip_places=scenes.zip_places, scene_fps=scenes.scene_fps)
    if code is None and any(fp.same_content(z) for z in scenes.zip_fps):
        code = "zip_file"
    return fp, code


def look(zip_folder: str, scenes, *, opener=open, scan=None) -> Looked:
    """List the folder called face_camera and judge every candidate (see classify). `scenes` is a SceneSet, or a function that makes one (called only when the folder holds a candidate).
    Reads at most face.MAX_FINGERPRINT_BYTES of each. Makes nothing."""
    listing = list_folder(zip_folder, scan=scan)
    if listing.state == "none":
        return Looked("no_file", None, (), None, None)
    if listing.state == "unreadable":
        return Looked("unreadable", None, (), None, "file_unreadable")
    if not listing.items:
        return Looked("no_file", listing.folder, (), None, None)
    if callable(scenes):
        scenes = scenes()
    seen = []
    for number, cand in enumerate(listing.items, 1):
        fp, code = classify(cand, scenes, opener)
        seen.append(Seen(cand, f"Face file {number}", fp, code))
    usable = [s for s in seen if s.code is None]
    if len(usable) == 1:
        return Looked("found", listing.folder, tuple(seen), usable[0], None, scenes)
    if len(usable) > 1:
        return Looked("several_files", listing.folder, tuple(seen), None, None, scenes)
    first = next(s.code for s in seen if s.code is not None)
    return Looked("refused" if any(s.code in REFUSED_CODES for s in seen) else "unreadable", listing.folder, tuple(seen), None, first, scenes)


def check_scene(place: str, fp: "face.Fingerprint", scenes: SceneSet) -> None:
    """Refuse (a FaceError zip_file or scene_video) a file that is a library zip, a copy of one or a copy of any scene video. Used again at the start of a job, on the opened handle."""
    face.check_not_scene_video(place, fp, zip_places=scenes.zip_places, scene_fps=scenes.scene_fps)
    if any(fp.same_content(z) for z in scenes.zip_fps):
        raise face.FaceError("zip_file")


# ---------------------------------------------------------------------------------------------------------------------------------
# the programs the owner installed
# ---------------------------------------------------------------------------------------------------------------------------------
class EngineInfo(NamedTuple):
    """A program: `id` (8 hex characters of the folder name: all that the page sees of it), `folder` (the real folder; stays here) and `check` (face.ManifestCheck: usable or not, and why)."""
    id: str
    folder: str
    check: "face.ManifestCheck"


def discover_engines(home=None, *, scan=None, opener=open) -> list[EngineInfo]:
    """The programs in <home>/face_engines/<folder>/engine.json (at most MAX_ENGINE_FOLDERS folders, in the order of their names; a manifest above face.MAX_MANIFEST_BYTES or one that is not
    plain JSON is listed as not usable; a folder without a manifest is not a program). Never raises, makes nothing, writes nothing. GazeWake only reads here."""
    try:
        base = (Path(home) if home is not None else annotations.home_folder()) / ENGINES_FOLDER
        text = str(base)
        if localpath.is_network_path(text) or localpath.link_points_to_network(text) or not os.path.isdir(text):
            return []
        out: list[EngineInfo] = []
        with (scan or os.scandir)(text) as entries:
            folders = []
            for entry in sorted(entries, key=lambda e: e.name.lower()):
                try:
                    if not localpath.link_points_to_network(entry.path, entry) and entry.is_dir():
                        folders.append(entry)
                except OSError:
                    pass
            for entry in folders[:MAX_ENGINE_FOLDERS]:
                try:
                    manifest = os.path.join(entry.path, ENGINE_FILE)
                    if not os.path.isfile(manifest):
                        continue
                    with opener(manifest, "rb") as f:
                        raw = f.read(face.MAX_MANIFEST_BYTES + 1)
                    obj = None if len(raw) > face.MAX_MANIFEST_BYTES else loads_strict(raw.decode("utf-8-sig"))
                except (OSError, ValueError, RecursionError):
                    obj = None
                out.append(EngineInfo(face.engine_id(entry.name), os.path.realpath(entry.path), face.validate_manifest(obj)))
        return out
    except (StoreError, OSError, ValueError):
        return []


def close_all_quietly(handles) -> None:
    for h in handles:
        try:
            h.close()
        except Exception:                                                              # noqa: BLE001
            pass


def _infos(handles) -> list:
    out = []
    for h in handles:
        st = os.fstat(h.fileno())
        out.append((st.st_size, st.st_mtime_ns))
    return out


def open_stamp(engine: EngineInfo, opener=open) -> tuple[list, "face.EngineStamp"]:
    """Open every file of the program that its command names (face.stamp_targets) and work out the EngineStamp from the size and time of the OPENED handles. Returns (handles, stamp): the caller closes
    the handles (a job keeps them open while it runs, so that restamp() looks at the same files). A file that is missing, is not a file inside the program's folder or cannot be opened is
    engine_file_missing. A program that is not usable is engine_changed."""
    manifest = engine.check.manifest
    if manifest is None:
        raise face.FaceError("engine_changed")
    handles: list = []
    try:
        for rel in face.stamp_targets(manifest):
            path = os.path.join(engine.folder, rel)
            if not os.path.isfile(path) or not inside(real_place(path), real_place(engine.folder)):
                raise face.FaceError("engine_file_missing")
            handles.append(opener(path, "rb"))
        return handles, face.make_engine_stamp(manifest, _infos(handles))
    except OSError:
        close_all_quietly(handles)
        raise face.FaceError("engine_file_missing") from None
    except BaseException:
        close_all_quietly(handles)
        raise


def restamp(engine: EngineInfo, handles) -> "face.EngineStamp":
    """The EngineStamp again, from the same OPENED handles (a file that was overwritten in place meanwhile has another size or time)."""
    try:
        return face.make_engine_stamp(engine.check.manifest, _infos(handles))
    except (OSError, ValueError):
        raise face.FaceError("engine_changed") from None


def engine_mark(engine: EngineInfo, key: str, fp: "face.Fingerprint", opener=open) -> str | None:
    """Binding.mark() of the file AND the program (what the page holds to say 'the file and program I saw'), or None when the program cannot be stamped."""
    try:
        handles, stamp = open_stamp(engine, opener)
    except ERRORS:
        return None
    close_all_quietly(handles)
    return face.Binding(key, fp, stamp).mark()


# ---------------------------------------------------------------------------------------------------------------------------------
# lines for the session, and the file of numbers
# ---------------------------------------------------------------------------------------------------------------------------------
def build_tracks(result: "face.BinnedResult") -> list:
    """The Track of every series of `result`: ids, labels, units, descriptions from GazeWake's own tables, group 'Face camera (estimated)', source 'face camera', line, restricted. Times are
    milliseconds since the start of the face recording, which the recording's own t0 stands for until the Alignment tab moves it. The arrays are the result's own (add_tracks copies them)."""
    from .session import Track                                                       # (imported here: the data layer is not needed to describe a store)
    t_ms = result.t_ms()
    return [Track(t.id, face.GROUP, t.label, t.unit, "line", None, t_ms, t.values, face.SOURCE, face.ALIGN_TEXT, t.description, True) for t in result.tracks]


def result_summary(result: "face.BinnedResult") -> dict:
    """What the page may say of the numbers: counts and the lowest, the average and the highest of each series (None when it has no number), all rounded to 3 decimals."""
    series = []
    n = len(result.times_ns)
    for t in result.tracks:
        numbers = [v for v in t.values if v == v]
        series.append({"id": t.id, "label": t.label, "unit": t.unit, "description": t.description, "lo": t.lo, "hi": t.hi, "n": n, "n_numbers": len(numbers),
                       "min": round(min(numbers), 3) + 0.0 if numbers else None, "max": round(max(numbers), 3) + 0.0 if numbers else None,
                       "mean": round(sum(numbers) / len(numbers), 3) + 0.0 if numbers else None})
    return {"rows": result.rows, "rows_usable": result.rows_usable, "bin_ms": result.bin_ms, "steps": n, "duration_s": round(n * result.bin_ms / 1000, 3), "notes": list(result.notes), "series": series}


def guard_cell(text: str) -> str:
    """A text cell that starts with = + - @ or a tab or carriage return gets a leading apostrophe: a spreadsheet would run it as a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _quote(text: str) -> str:
    text = guard_cell(text)
    return '"' + text.replace('"', '""') + '"' if any(c in text for c in ',"\r\n') else text


def _ms_text(ns: int) -> str:
    sign = "-" if ns < 0 else ""
    micro = abs(ns) // 1000
    return f"{sign}{micro // 1000}.{micro % 1000:03d}"


def to_csv(result: "face.BinnedResult", *, stamp: str | None, shift_s: float, start_ns: int, tz: str) -> bytes:
    """The file of estimates: UTF-8 with a byte-order mark, CRLF, one row per 0.2 s step. Columns: time_ms (milliseconds since the start of the recording, with the shift of the Alignment tab
    for the face camera applied), time_local (ISO 8601 with the UTC offset), one column per series (the header names the hedge and the unit; an empty cell is a gap), program (the stamp of the
    program, or IMPORT_STAMP) and note (face.ESTIMATE_SENTENCE) on EVERY row. Text cells are guarded against formulas. The header of the time column says what the time is (the START of the 0.2 s step) and what a value is
    (the mean of the usable frames of that step): face.CSV_TIME_HEADER."""
    from .annotations import local_text
    shift_ns = round(float(shift_s) * 1_000_000_000)
    stamp_text = stamp if stamp else IMPORT_STAMP
    note = face.ESTIMATE_SENTENCE
    header = [face.CSV_TIME_HEADER, "time_local"] + [t.header for t in result.tracks] + ["program", "note"]
    lines = [",".join(_quote(h) for h in header)]
    columns = [t.values for t in result.tracks]
    for i, ns in enumerate(result.times_ns):
        moved = ns + shift_ns
        cells = [_ms_text(moved), local_text(start_ns + moved, tz)]
        for values in columns:
            v = values[i]
            cells.append("" if v != v else f"{v:.3f}")
        cells.append(_quote(stamp_text))
        cells.append(_quote(note))
        lines.append(",".join(cells))
    return (chr(0xFEFF) + "\r\n".join(lines) + "\r\n").encode("utf-8")


# ---------------------------------------------------------------------------------------------------------------------------------
# the scratch folder of a job (under the notes folder), swept at the next start
# ---------------------------------------------------------------------------------------------------------------------------------
def _link_like(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def sweep_temp(notes_folder) -> int:
    """Remove what an earlier run left in <notes folder>/face_tmp (a program that was killed): every entry of the folder, a link only as a link (what it points to is never touched). The folder is
    looked at only when it exists, and only after the notes folder passed annotations.check_folder. Returns how many entries were removed. Never raises."""
    try:
        base = annotations.check_folder(notes_folder) / TEMP_FOLDER
        if not os.path.isdir(base) or _link_like(str(base)):
            return 0
        removed = 0
        with os.scandir(base) as entries:
            leftovers = [e.path for e in entries]
        for path in leftovers:
            try:
                if _link_like(path):
                    os.rmdir(path) if os.path.isdir(path) else os.unlink(path)
                elif os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.unlink(path)
                removed += 1
            except OSError:
                pass
        return removed
    except (StoreError, OSError, ValueError):
        return 0


def new_scratch(notes_folder) -> str | None:
    """A new empty folder <notes folder>/face_tmp/<random>, or None when none can be made. The path stays with the job and the runner."""
    try:
        base = annotations.check_folder(notes_folder) / TEMP_FOLDER
        base.mkdir(parents=True, exist_ok=True)
        path = base / secrets.token_hex(8)
        path.mkdir()
        return str(path)
    except (StoreError, OSError):
        return None


def remove_scratch(path) -> None:
    if path:
        shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------------------------
# one job
# ---------------------------------------------------------------------------------------------------------------------------------
class EngineRequest(NamedTuple):
    """What the runner (gazewake/face_engine.start_engine_job) is given. `manifest` is a face.Manifest that passed validate_manifest; `engine_dir` the real folder of the program; `video_path` a
    path INSIDE the folder called face_camera (never one from the browser); `permit` a LIVE face.Permit: the runner builds face.JsonlReader(permit, scale=manifest.scale, start_ns=0), feeds it
    every line of the program's output (bytes) and calls finish() only after the program ended; `scratch_dir` an empty folder that may be used and is removed afterwards (or None)."""
    manifest: object
    engine_dir: str
    video_path: str
    permit: object
    scratch_dir: str | None


class Plan(NamedTuple):
    """Everything Jobs.start needs to know about one reading, worked out by the route: `key` (the recording's key), `bkey` (the key of the gate), `kind` ('table' or 'video'), `path` and
    `folder` (the face file and the folder it lies in), `engine` (EngineInfo or None), `scenes` (a SceneSet), `notes_folder`, `facts` (what the page may say of the file), `context` (the route's
    own object: api_face gives its session and store back to its commit function through it)."""
    key: str
    bkey: str
    kind: str
    path: str
    folder: str
    engine: "EngineInfo | None"
    scenes: SceneSet
    notes_folder: str
    facts: dict
    context: object


class Outcome(NamedTuple):
    """How the last reading of a recording ended: `state` 'done', 'failed' or 'cancelled', its `code` (None when done), the fingerprint `fp` it was for and `says` (the words of a program's error
    line, already through face.engine_message, or None)."""
    state: str
    code: str | None
    fp: object
    says: str | None


class _WatchedRaw(io.RawIOBase):
    """The raw reader under the table: before every block it looks at cancel and at the OPENED handle (size and modification time must still be those of the fingerprint). It never closes the handle."""

    def __init__(self, handle, fp: "face.Fingerprint", cancel: threading.Event, stat_fn=os.fstat):
        super().__init__()
        self._h, self._fp, self._cancel, self._stat = handle, fp, cancel, stat_fn
        self.read_bytes = 0
        self.changed = False

    def readable(self) -> bool:
        return True

    def _check(self) -> None:
        if self._cancel.is_set():
            raise _Cancelled()
        try:
            info = self._stat(self._h.fileno())
        except (OSError, ValueError, AttributeError):
            raise Refusal("file_unreadable") from None
        if (info.st_size, info.st_mtime_ns) != (self._fp.size, self._fp.mtime_ns):
            self.changed = True
            raise face.FaceError("file_changed", void=True)

    def readinto(self, b) -> int:
        self._check()
        data = self._h.read(len(b))
        n = len(data)
        b[:n] = data
        self.read_bytes += n
        return n

    def close(self) -> None:
        self._h = None
        super().close()


def _capped_lines(text, counter: dict):
    """The lines of `text`, none longer than face.MAX_CSV_LINE_CHARS + 1 characters in memory (a longer one comes back cut, and the reader refuses it)."""
    while True:
        line = text.readline(face.MAX_CSV_LINE_CHARS + 1)
        if not line:
            return
        counter["rows"] += 1
        yield line


class Job:
    """One reading. Fields are changed by its own thread and read by request threads: `lock` keeps `fraction`, `state`, `code` and `says` together."""

    def __init__(self, plan: Plan, permit, handle, fp, stamp, stamp_handles, ident):
        self.plan, self.permit, self.handle, self.fp, self.stamp, self.stamp_handles, self.ident = plan, permit, handle, fp, stamp, stamp_handles, ident
        self.key = plan.key
        self.facts = plan.facts
        self.cancel_event = threading.Event()
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.fraction = 0.0
        self.rows = 0
        self.state = "running"
        self.code: str | None = None
        self.says: str | None = None
        self.withdrawn = False
        self.thread: threading.Thread | None = None
        self.engine_job = None
        self.starter = None
        self.scratch: str | None = None

    def stopping(self) -> bool:
        return self.state == "running" and self.cancel_event.is_set()

    def set_progress(self, fraction: float, rows: int | None = None) -> None:
        with self.lock:
            if self.state == "running" and not self.cancel_event.is_set():
                if fraction > self.fraction:
                    self.fraction = min(float(fraction), 0.999)
                if rows is not None and rows > self.rows:
                    self.rows = rows

    def progress_doc(self) -> dict:
        """{"version", "state", "fraction" (0 to 1), "rows", "stopping", "code", "text"} (+ "says": the words of a program, or None)."""
        with self.lock:
            state, fraction, rows, code, says, stopping = self.state, self.fraction, self.rows, self.code, self.says, self.stopping()
        return {"version": 1, "state": state, "fraction": round(fraction, 4), "rows": rows, "stopping": stopping, "code": code, "text": sentence_of(code) if code else None, "says": says}


class Jobs:
    """The readings of this run of the program: at most one at a time, and the outcomes of the finished ones. Thread-safe. `gate` is the face.Gate; `opener(path, "rb")` opens a file (tests give
    their own); `starter(EngineRequest) -> EngineJob` starts a program (None: no program can be started); `commit(job, result)` keeps a finished result (it raises a FaceError/Refusal to refuse) and
    `on_void(job, code)` drops everything of a confirmation that a job found void; `hook(name)` is called at 'reserved', 'opened', 'started', 'read', 'verified', 'committed' and 'finished' (for
    tests); `threaded=False` runs a job inside start().
    EngineJob (what the runner returns): progress() -> 0..1, cancel(), wait(timeout=None) -> True when ended, result() -> face.BinnedResult or raises a FaceError, message() -> the program's own error
    words (raw) or None, and, optionally, rows() -> the lines of numbers read so far (shown by the tab while a program runs)."""

    def __init__(self, gate, *, opener=open, starter=None, commit=None, on_void=None, hook=None, threaded: bool = True):
        self.gate, self._opener, self._starter, self._commit, self._on_void, self._hook, self._threaded = gate, opener, starter, commit, on_void, hook, threaded
        self._lock = threading.Lock()
        self._current: Job | None = None
        self._reserved = False
        self._outcomes: OrderedDict = OrderedDict()

    def _call(self, name: str) -> None:
        if self._hook is not None:
            self._hook(name)

    # ---- starting
    def start(self, permit, plan: Plan, ident: str = "", starter=None) -> Job:
        """Start the reading of `plan.path` with `permit` (from Gate.authorize). `starter` (else the one the Jobs were made with) starts a program for a recording that a program has to read. Raises
        BusyError, or a FaceError/Refusal (the permit is ended and the file closed in every case)."""
        starter = starter or self._starter
        with self._lock:
            if self._current is not None or self._reserved:
                raise BusyError()
            self._reserved = True
        handle = None
        stamp_handles: list = []
        published = False
        try:
            self._call("reserved")
            if plan.kind == "video" and starter is None:
                raise Refusal("no_engine")
            sweep_temp(plan.notes_folder)                   # what a program that was killed left in face_tmp (no job runs: this one holds the only place, and it has not made its own folder yet)
            handle = self._opener(plan.path, "rb")
            try:
                fp_now = face.fingerprint_of(handle)
            except face.FaceError:
                raise Refusal("file_unreadable") from None
            place_now = real_place(plan.path)
            if not inside(place_now, real_place(plan.folder)):
                raise Refusal("outside_folder")
            check_scene(place_now, fp_now, plan.scenes)
            stamp = None
            if plan.kind == "video":
                if plan.engine is None:
                    raise Refusal("engine_required")
                stamp_handles, stamp = open_stamp(plan.engine, self._opener)
            self._call("opened")
            self.gate.start(permit, face.Binding(plan.bkey, fp_now, stamp))
            self._call("started")
            job = Job(plan, permit, handle, fp_now, stamp, stamp_handles, ident)
            job.starter = starter
            with self._lock:
                if self._threaded:
                    thread = threading.Thread(target=self._run, args=(job,), name=THREAD_NAME, daemon=True)
                    thread.start()                          # published only after it runs, under the lock that start() and _finish() share
                    job.thread = thread
                self._current, self._reserved, published = job, False, True
                self._outcomes.pop(plan.key, None)
        except OSError:
            raise Refusal("file_unreadable") from None
        finally:
            if not published:
                self._abandon(permit, handle, stamp_handles)
        if not self._threaded:
            self._run(job)
        return job

    def _abandon(self, permit, handle, stamp_handles) -> None:
        close_all_quietly([handle] if handle is not None else [])
        close_all_quietly(stamp_handles)
        self.gate.end(permit)
        with self._lock:
            self._reserved = False

    # ---- running (the thread)
    def _run(self, job: Job) -> None:
        state, code, result = "failed", "csv_unreadable" if job.plan.kind == "table" else "engine_error", None
        try:
            try:
                result = self._read_table(job) if job.plan.kind == "table" else self._run_engine(job)
                state, code = "done", None
            except _Cancelled:
                state, code = "cancelled", "cancelled"
            except ERRORS as e:
                code = known_code(e.code, code)
                if code in ("file_changed", "engine_changed"):
                    self._void(job, code)
            except Exception:                               # noqa: BLE001 - nothing escapes from the thread
                pass
        finally:
            self._finish(job, state, code, result)

    def _read_table(self, job: Job):
        handle = job.handle
        handle.seek(0)
        raw = _WatchedRaw(handle, job.fp, job.cancel_event)
        text = io.TextIOWrapper(io.BufferedReader(raw, 1 << 16), encoding="utf-8-sig", errors="strict", newline="")
        counter = {"rows": 0}

        def lines():
            for line in _capped_lines(text, counter):
                job.set_progress(raw.read_bytes / max(1, job.fp.size), counter["rows"])
                yield line
        try:
            return face.parse_face_csv(lines(), job.permit, scale=face.DEFAULT_SCALE, start_ns=0)
        except UnicodeError:
            raise face.FaceError("csv_unreadable") from None
        finally:
            self._call("read")

    def _run_engine(self, job: Job):
        job.scratch = new_scratch(job.plan.notes_folder)
        request = EngineRequest(job.plan.engine.check.manifest, job.plan.engine.folder, job.plan.path, job.permit, job.scratch)
        ej = job.starter(request)
        job.engine_job = ej
        if job.cancel_event.is_set():
            ej.cancel()
        counter = getattr(ej, "rows", None)                 # (optional: a starter that cannot count the lines leaves the count at 0)
        while not ej.wait(0.25):
            job.set_progress(ej.progress(), counter() if callable(counter) else None)
            if job.cancel_event.is_set():
                ej.cancel()
        try:
            says = ej.message()
            if says is not None:
                with job.lock:
                    job.says = face.engine_message(says)
        except Exception:                                   # noqa: BLE001
            pass
        if job.cancel_event.is_set():
            raise _Cancelled()
        self._call("read")
        return ej.result()

    def _void(self, job: Job, code: str) -> None:
        try:
            self.gate.void(job.permit, code)
        except ERRORS:
            pass
        if self._on_void is not None:
            self._on_void(job, code)

    def _finish(self, job: Job, state: str, code, result) -> None:
        """Verifies a finished result against the file and the program once more, has it kept (the commit function decides under its own lock), and always ends the permit, closes the files, removes the
        scratch folder and records the outcome. Never raises."""
        if state == "done":
            try:
                fp_after = face.fingerprint_of(job.handle)
                stamp_after = restamp(job.plan.engine, job.stamp_handles) if job.plan.kind == "video" else None
                self.gate.verify(job.permit, face.Binding(job.plan.bkey, fp_after, stamp_after))
                self._call("verified")
                if self._commit is not None:
                    self._commit(job, result)
                self._call("committed")
            except ERRORS as e:
                state, code = "failed", known_code(e.code, "save_failed")
                if e.void:
                    self._void(job, e.code)
            except Exception:                               # noqa: BLE001
                state, code = "failed", "save_failed"
        close_all_quietly([job.handle])
        close_all_quietly(job.stamp_handles)
        remove_scratch(job.scratch)
        try:
            self.gate.end(job.permit)
        except Exception:                                   # noqa: BLE001
            pass
        try:
            with self._lock:
                if self._current is job:
                    self._current = None
                if not job.withdrawn and code not in GONE_CODES:
                    self._outcomes[job.key] = Outcome(state, code, job.fp, job.says)
                    self._outcomes.move_to_end(job.key)
                    while len(self._outcomes) > MAX_OUTCOMES:
                        self._outcomes.popitem(last=False)
        finally:
            with job.lock:
                job.state, job.code = state, code
                if state == "done":
                    job.fraction = 1.0
            self._call("finished")
            job.done.set()

    # ---- asking
    def current(self) -> Job | None:
        with self._lock:
            return self._current

    def job_of(self, key: str) -> Job | None:
        job = self.current()
        return job if job is not None and job.key == key else None

    def outcome_of(self, key: str, fp=None) -> Outcome | None:
        with self._lock:
            outcome = self._outcomes.get(key)
        return outcome if outcome is not None and (fp is None or outcome.fp == fp) else None

    def progress_of(self, key: str) -> dict | None:
        job = self.job_of(key)
        if job is not None:
            return job.progress_doc()
        outcome = self.outcome_of(key)
        if outcome is None:
            return None
        return {"version": 1, "state": outcome.state, "fraction": 1.0 if outcome.state == "done" else 0.0, "rows": 0, "stopping": False, "code": outcome.code,
                "text": sentence_of(outcome.code) if outcome.code else None, "says": outcome.says}

    # ---- stopping and forgetting
    def cancel(self, key: str) -> bool:
        """Ask the job of `key` to stop (a program is told to stop at once): True when there is one."""
        job = self.job_of(key)
        if job is None:
            return False
        job.cancel_event.set()
        ej = job.engine_job
        if ej is not None:
            try:
                ej.cancel()
            except Exception:                               # noqa: BLE001
                pass
        return True

    def withdraw(self, key: str) -> Job | None:
        """The confirmation of `key` is withdrawn: its job (if any) stops and keeps nothing, not even an outcome. Returns the job."""
        with self._lock:
            job = self._current if self._current is not None and self._current.key == key else None
            if job is not None:
                job.withdrawn = True
        if job is not None:
            self.cancel(key)
        return job

    def forget(self, key: str) -> None:
        with self._lock:
            self._outcomes.pop(key, None)

    def join(self, timeout: float | None = None) -> bool:
        job = self.current()
        return True if job is None else job.done.wait(timeout)

    def close(self) -> None:
        """The end of the program or of a test: stop the job, wait a little for its thread, drop everything."""
        job = self.current()
        if job is not None:
            job.withdrawn = True
            self.cancel(job.key)
            job.done.wait(JOIN_S)
            thread = job.thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(JOIN_S)
        with self._lock:
            self._outcomes.clear()
