"""Manual alignment: the shifts a person puts on a source whose clock is only known to about a minute (wristband, air sensor, weather station,
the phone's GPS route, an imported file), and the small file that keeps them.

The file is `alignment_<key>.json` in the annotations folder, next to `annotations_<key>.json` (same key: the first 16 hex characters of the SHA-256
of the recording id, so the name does not reveal the id). Content: {"version": 1, "revision": n, "offsets_s": {"<source>": seconds}}. A shift of
+d seconds moves the data of the source LATER on the timeline by d seconds. Shifts of 0 are not stored. The eye tracker, its video, its gaze and
its events share one clock and are never shiftable.

The store works like annotations.AnnotationStore (atomic writes, a revision, a conflict when the file was saved by somebody else in the meantime,
a fingerprint of the bytes it read, a damaged file set aside as *.bad with a plain note) and reuses its helpers; only the content differs.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path

from .annotations import CONTROL_RE, KEY_RE, AnnotationStore, Conflict, StoreError, _stamp_of, atomic_write, check_folder, loads_strict

__all__ = ["AlignmentStore", "Conflict", "StoreError", "validate_offsets", "shared_store", "apply_saved_shifts", "bring_up_to_date", "follow_file", "attach_tracks", "WAITING_SHIFT_TEXT", "CHANGE_LOCK", "MAX_SHIFT_S",
           "MAX_SOURCES", "ROUTE"]

MAX_SHIFT_S = 3600.0                         # one hour: clocks that are further off are a different problem
MAX_SOURCES = 40
NAME_MAX = 80
ROUTE = "route"                              # the phone GPS route (the line on the map); the other names are the `source` strings of the tracks
EYE_CLOCK_NAMES = frozenset({"eye tracker", "video", "gaze", "pupil", "fixations", "saccades", "blinks", "events"})
EYE_MESSAGE = "The eye tracker, its video, its gaze point and its events run on one clock, so they cannot be shifted."


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _shown(name: str) -> str:
    """A source name as it may appear in a message: short, without control characters."""
    return CONTROL_RE.sub("?", name)[:40]


def validate_offsets(offsets, allowed=None) -> dict[str, float]:
    """A clean copy of `offsets` ({source: seconds}): values rounded to whole milliseconds, -0.0 made 0.0, entries of 0 left out. `allowed` (a set of
    source names) makes any other name an error; without it every well-formed name passes. Raises ValueError with a plain sentence."""
    if not isinstance(offsets, dict):
        raise ValueError("The shifts must come as a list of source names with a number of seconds each.")
    if len(offsets) > MAX_SOURCES:
        raise ValueError(f"There are {len(offsets)} shifts; GazeWake keeps at most {MAX_SOURCES} per recording.")
    clean: dict[str, float] = {}
    for name, value in offsets.items():
        if not isinstance(name, str) or not name.strip() or len(name) > NAME_MAX or CONTROL_RE.search(name):
            raise ValueError("A source name is empty, too long or contains a control character.")
        if name.strip().lower() in EYE_CLOCK_NAMES:
            raise ValueError(EYE_MESSAGE)
        if allowed is not None and name not in allowed:
            raise ValueError(f"GazeWake has no source called '{_shown(name)}' for this recording. Reload the page and try again.")
        if not _is_number(value):
            raise ValueError(f"The shift of '{_shown(name)}' must be a number of seconds.")
        try:
            x = float(value)
        except OverflowError:
            x = math.inf
        if not math.isfinite(x):
            raise ValueError(f"The shift of '{_shown(name)}' is not a usable number.")
        if abs(x) > MAX_SHIFT_S:
            raise ValueError(f"The shift of '{_shown(name)}' must be between -{MAX_SHIFT_S:g} and {MAX_SHIFT_S:g} seconds (one hour).")
        x = round(x, 3) + 0.0                # + 0.0: -0.0 becomes 0.0
        if x != 0.0:
            clean[name] = x
    return clean


class AlignmentStore:
    def __init__(self, folder: str | os.PathLike, key: str):
        if not KEY_RE.fullmatch(key):
            raise ValueError("The store key must be 16 lowercase hex characters.")
        self.folder = check_folder(folder)
        self.key = key
        self.path = self.folder / f"alignment_{key}.json"
        self.revision = 0
        self.load_note: str | None = None                   # set when a damaged file was set aside: plain words for the user
        self._offsets: dict[str, float] = {}
        self._stamp = b""                                   # fingerprint of the file as this store last read or wrote it
        self._lock = threading.Lock()
        with self._lock:
            self._sync()

    # ---- reading
    def offsets(self) -> dict[str, float]:
        with self._lock:
            self._sync_quietly()
            return dict(self._offsets)

    def document(self) -> dict:
        """{"version": 1, "revision": n, "offsets_s": {...}} of what is in the file now (revision and shifts from the same moment)."""
        with self._lock:
            self._sync_quietly()
            return {"version": 1, "revision": self.revision, "offsets_s": dict(self._offsets)}

    def current_revision(self) -> int:
        with self._lock:
            self._sync_quietly()
            return self.revision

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
        raise StoreError("The saved time shifts for this recording cannot be read (no permission, or the file is in use).")

    def _sync(self) -> bool:
        """Bring memory up to date with the file (call with the lock held). Returns True when the file holds something new (another window saved).
        A file that vanished or became unreadable leaves what this store holds untouched; the next save writes it out again."""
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
        self.revision, self._offsets = parsed
        self._stamp = stamp
        return True

    @staticmethod
    def _parse(raw: bytes) -> tuple[int, dict[str, float]] | None:
        try:
            doc = loads_strict(raw.decode("utf-8-sig"))
            rev = doc.get("revision") if isinstance(doc, dict) else None
            if not (isinstance(doc, dict) and doc.get("version") == 1 and isinstance(rev, int) and not isinstance(rev, bool) and rev >= 0):
                raise ValueError("unexpected content")
            return rev, validate_offsets(doc.get("offsets_s"))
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
            raise StoreError("The saved time shifts for this recording are damaged and could not be set aside.") from None
        self.load_note = ("The saved time shifts for this recording could not be read, so every shift starts at zero. "
                          "The damaged file was kept in the annotations folder with the ending .bad.")

    # ---- writing
    def replace(self, offsets, expected_revision: int | None) -> int:
        """Save `offsets` as the new shifts. `expected_revision` is what the caller last saw (None = overwrite without checking the revision, but the
        new revision still builds on the newest one). Raises ValueError (invalid shifts; plain sentence), Conflict (somebody saved in between) or
        StoreError (disk problem). Returns the new revision."""
        if expected_revision is not None and (not isinstance(expected_revision, int) or isinstance(expected_revision, bool)):
            raise ValueError("The revision must be a whole number or null.")
        clean = validate_offsets(offsets)
        with self._lock:
            changed = self._sync()                          # the file first: it is the truth, memory only a copy of it
            if expected_revision is not None and (changed or expected_revision != self.revision):
                raise Conflict(self.revision)
            new = self.revision + 1
            data = json.dumps({"version": 1, "revision": new, "offsets_s": clean}, ensure_ascii=False, indent=1, allow_nan=False).encode("utf-8")
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                AnnotationStore._remove_stale_temp_files(self)       # (only needs .folder and .path: the same housekeeping as for the annotations)
                atomic_write(self.path, data)
            except OSError:
                raise StoreError("GazeWake could not save the time shifts (the folder may be read-only, full, or on a drive that was disconnected).") from None
            self.revision, self._offsets, self._stamp = new, clean, _stamp_of(data)
            return new


# ------------------------------------------------------------------------------------------------ one store per file in this program
_STORES: dict[tuple[str, str], AlignmentStore] = {}
_STORES_LOCK = threading.Lock()


def shared_store(folder: str | os.PathLike, key: str) -> AlignmentStore:
    """The one AlignmentStore of this program for the file (folder, key): the session factory and the routes must see the same revision."""
    where = (os.path.normcase(os.path.abspath(folder)), key)
    with _STORES_LOCK:
        store = _STORES.get(where)
        if store is None:
            store = _STORES[where] = AlignmentStore(folder, key)
        return store


WAITING_SHIFT_TEXT = "A saved time shift stays in the file for signals that are added later. It is applied when those signals are attached for this recording."


CHANGE_LOCK = threading.RLock()              # the file and every session that follows it change together: two saves, or a save and a catch-up, never interleave


def bring_up_to_date(session, doc: dict) -> bool:
    """The file is the truth: when `session` does not hold its revision and shifts (another window saved, or two library entries share one export), the
    session takes them over. `doc` is what AlignmentStore.document() answered; call this with CHANGE_LOCK held. True = the session changed."""
    known = {s["source"] for s in session.alignment_sources()}
    wanted = {k: v for k, v in doc["offsets_s"].items() if k in known}
    if session.alignment_revision == doc["revision"] and session.offsets_s == wanted:
        return False
    session.set_offsets(wanted, revision=doc["revision"], drop_unknown=True)          # (a source can go between the look above and the swap: a name that is gone is left out, never an error)
    return True


def follow_file(session, folder: str | os.PathLike, key: str) -> bool:
    """Makes `session` follow the shifts file (folder, key) if it is behind it. Cheap when nothing changed (the store only looks at the file's bytes). A
    file that cannot be read, or a session that cannot be shifted, leaves the session as it is: this runs on the way to every answer and must not break one."""
    if not (hasattr(session, "set_offsets") and hasattr(session, "alignment_sources")):
        return False
    try:
        store = shared_store(folder, key)
        doc = store.document()
        known = {s["source"] for s in session.alignment_sources()}
        if session.alignment_revision == doc["revision"] and session.offsets_s == {k: v for k, v in doc["offsets_s"].items() if k in known}:
            return False                                           # the usual case: no lock, no change
        with CHANGE_LOCK:
            return bring_up_to_date(session, store.document())     # looked at again under the lock: a save may have finished in between
    except (StoreError, ValueError, OSError):
        return False


def attach_tracks(session, folder: str | os.PathLike, key: str, tracks, *, source: str, note: str | None = None) -> list[str]:
    """Attaches `tracks` (Session.add_tracks, replacing the ones of `source` that are there) together with the shifts of the file (folder, key), in ONE swap of the session's snapshot: a reader
    never sees the lines without the shift that was saved for them. A file that cannot be read leaves the shifts as they are (the next follow_file catches up). Raises ValueError like add_tracks."""
    with CHANGE_LOCK:
        try:
            doc = shared_store(folder, key).document()
            carry = {"offsets_s": dict(doc["offsets_s"]), "revision": doc["revision"]}
        except (StoreError, ValueError, OSError):
            carry = {}
        return session.add_tracks(tracks, source=source, note=note, replace=True, **carry)


def apply_saved_shifts(session, folder: str | os.PathLike, key: str) -> list[str]:
    """Puts the shifts saved for this recording into `session` (when it can be shifted) and returns plain sentences for its notes. Never raises: a
    shifts file that cannot be read means no shifts, not a recording that does not open. Shifts of sources the session does not have now (for
    example an imported file that was not given this time) stay in the file and are not used."""
    if not hasattr(session, "set_offsets"):
        return []
    try:
        store = shared_store(folder, key)
        doc = store.document()
    except (StoreError, ValueError, OSError) as e:
        return [f"The saved time shifts could not be used, so none are applied. {e}"]
    notes = [store.load_note] if store.load_note else []
    known = {s["source"] for s in session.alignment_sources()}
    wanted = {name: x for name, x in doc["offsets_s"].items() if name in known}
    later = getattr(session, "ATTACHABLE_SOURCES", frozenset())
    waiting = sorted(name for name in doc["offsets_s"] if name in later and name not in known)           # (lines that come later, through add_tracks: the shift waits for them)
    unused = len(doc["offsets_s"]) - len(wanted)
    for name in waiting:
        if hasattr(session, "add_note_until_attached"):
            unused -= 1
            session.add_note_until_attached(name, WAITING_SHIFT_TEXT)
    if unused:
        notes.append(f"{unused} saved time shift{'s' if unused != 1 else ''} belong{'' if unused != 1 else 's'} to signals that are not loaded now "
                     "(for example an imported file that was not given this time). They stay in the file but are not used.")
    if wanted:
        try:
            session.set_offsets(wanted, revision=doc["revision"])
        except ValueError as e:
            notes.append(f"The saved time shifts could not be used, so none are applied. {e}")
    return notes
