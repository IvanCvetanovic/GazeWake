"""The hand marks of a recording: the model (no widgets). A researcher watches the video and marks moments ("Sun", "Crossing") and stretches of time; the marks are
kept in the SAME file the browser viewer uses (`annotations_<key>.json` in the annotations folder, written by `gazewake.annotations.AnnotationStore`), so a recording
marked in one program shows its marks in the other. Nothing here parses or writes that file by itself: every read and write goes through the shipped store.

    marks = MarkStore.for_recording(rec)             # the folder is annotations.default_folder() unless one is given
    marks.add_point(12_345.0, "Sun")                  # one undo step each; saved by itself ~400 ms later, on a worker thread, with the revision check
    marks.add_span(20_000.0, 23_000.0, "Crossing")
    marks.undo()
    marks.flush()                                     # blocking and bounded: on close

An item is {id, lane, label, t0_ms, t1_ms | None, note, created}; times are milliseconds from t0 of the recording (the video's first frame, the same origin as
the browser viewer: see data.Recording.start_ns). Items whose id starts with "stim-" were made by a program part of the browser viewer (the stimulus tab): they are
shown, never changed, moved, renumbered or dropped here, and go back into the file exactly as they were read.

Saving. One save at a time: a worker thread calls `AnnotationStore.replace(items, expected_revision)` and a queued signal brings the answer back to the GUI thread (the
model's own state is only touched there). A change that arrives while a save runs is saved right after it. When somebody else saved in between (another window, or the
browser viewer: `Conflict`) the newer content is taken over and the unsaved changes are merged into it as the browser viewer does (what I added or edited stays, what I
deleted stays deleted unless the other window had changed that mark, what only the other window has stays) and a plain sentence says so. A disk problem (`StoreError`)
leaves the marks in memory, says "Not saved: <reason>" and tries again every few seconds and on the next change. Nothing is ever dropped silently.

Two windows that save in the same few milliseconds are kept apart by the save lock of the shipped store (annotations.SaveLock, held by `replace` from "look at the file" to
"the new file is in place"): the second one waits, then finds the first one's file and gets `Conflict`, so it is merged as above. Without that lock both would pass the
revision check and the second write would silently replace the first (the revision check alone leaves that gap). A lock that stays held for more than
annotations.SAVE_LOCK_WAIT_S seconds ends as a `StoreError` ("Another GazeWake window is saving these notes right now. Try again in a moment.") and is tried again like any
disk problem. Closing runs a save on the window's own thread (`flush`), so a lock held by another program can make a close wait that long (about 5 s) on top of `timeout`.
This program takes no InstanceLock (the browser viewer does): both can run on one folder and the save lock and the revision check keep them apart.
"""
from __future__ import annotations

import collections
import json
import math
import re
import secrets
import threading
import time
import types
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from gazewake import annotations
from gazewake.annotations import Conflict, StoreError

__all__ = ["MarkStore", "DEFAULT_LANE", "DEFAULT_PRESETS", "DEFAULT_SPAN_MS", "MIN_SPAN_MS", "GENERATED_PREFIX", "is_generated", "check_item", "merge_lists", "parse_time",
           "new_id", "NO_LABEL", "STATES", "UNDO_GONE_TEXT"]

DEFAULT_LANE = "Annotation"                                        # the lane of the browser viewer's marks (the word is in the saved file)
DEFAULT_PRESETS = ("Sun", "Shade", "Crossing", "Waiting", "Indoors", "Talking", "Phone", "Rest", "Other")        # keys 1 to 9, as in the browser viewer
DEFAULT_SPAN_MS = 3000.0                                           # Shift + A
MIN_SPAN_MS = 50.0                                                 # the shortest stretch a drag can make
GENERATED_PREFIX = "stim-"
NO_LABEL = "(no label)"
DEBOUNCE_MS = 400
RETRY_MS = 5000
UNDO_LIMIT = 1000                                                  # steps (a step is a shallow copy of the list: the item dicts are shared and never changed)
MAX_CONFLICT_ROUNDS = 5                                            # a save that keeps meeting newer content gives up (and says so) after this many rounds in a row
STATES = ("saved", "saving", "error", "off")
UNDO_GONE_TEXT = "You can no longer undo what you did before this."            # said after a merge: the undo steps were made on the old list and are given up
PRESET_SETTING = "marks/presets"
_B36 = "0123456789abcdefghijklmnopqrstuvwxyz"
_NO_ID = "This recording has no identifier, so GazeWake cannot tell it from others and cannot keep marks for it."


def is_generated(item_or_id) -> bool:
    """True for a mark made by a program part of the browser viewer (its id starts with "stim-")."""
    ident = item_or_id.get("id") if isinstance(item_or_id, dict) else item_or_id
    return isinstance(ident, str) and ident.startswith(GENERATED_PREFIX)


def _b36(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n, 36)
        out = _B36[r] + out
    return out or "0"


def new_id(existing=()) -> str:
    """A new mark id in the browser viewer's style ('a' + the time in base 36 + 6 random characters; 15 characters, well under the limit of 40), never one of `existing`."""
    taken = set(existing)
    while True:
        ident = "a" + _b36(int(time.time() * 1000)) + "".join(secrets.choice(_B36) for _ in range(6))
        if ident not in taken:
            return ident


def now_iso() -> str:
    t = time.time()
    whole = time.gmtime(t)
    return time.strftime("%Y-%m-%dT%H:%M:%S", whole) + f".{int((t % 1) * 1000):03d}Z"


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _same_set(a: list, b: list) -> bool:
    return sorted(a, key=lambda x: x["id"]) == sorted(b, key=lambda x: x["id"])


def sort_key(a: dict):
    return (a["t0_ms"], str(a["created"]), a["id"])


def check_item(it: dict, duration_ms: float | None = None) -> str | None:
    """None when the mark can be saved, else ONE plain sentence saying what is wrong (the rules of the saved file, annotations.validate_items, worded for a person)."""
    lim = annotations.LIMITS
    if not isinstance(it, dict):
        return "This is not a mark."
    for field, shown in (("lane", "lane name"), ("label", "label"), ("note", "note")):
        v = it.get(field)
        if not isinstance(v, str):
            return f"The {shown} must be text."
        if len(v) > lim[field]:
            return f"The {shown} is longer than {lim[field]} characters."
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            return f"The {shown} contains a character that cannot be saved."
    if not it["lane"]:
        return "The lane name must not be empty."
    if annotations.CONTROL_RE.search(it["lane"]) or annotations.CONTROL_RE.search(it["label"]):
        return "The label and the lane name must not contain a tab or a line break."
    if annotations.CONTROL_MULTILINE_RE.search(it["note"]):
        return "The note contains a character that cannot be saved."
    t0, t1 = it.get("t0_ms"), it.get("t1_ms")
    for value, shown in ((t0, "start time"), (t1, "end time")):
        if value is None and shown == "end time":
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > annotations.MAX_T_MS:
            return f"The {shown} is not a usable number."
    if t1 is not None and t1 < t0:
        return "The end is before the start."
    ident = it.get("id")
    if not isinstance(ident, str) or not ident or len(ident) > lim["id"]:
        return "The mark has no valid id."
    return None


def parse_time(text: str) -> float | None:
    """A time the person typed -> milliseconds, or None when it cannot be read: '1:23.456', '1:02:03.5', '83.456', '83,5' (a comma works as the decimal sign)."""
    s = str(text).strip().replace(",", ".")
    if not s or s.count(":") > 2:
        return None
    parts = s.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    if any(not math.isfinite(n) or n < 0 for n in nums) or any(re.search(r"[eE]", p) for p in parts):
        return None
    if len(nums) > 1 and any(n >= 60 for n in nums[1:]):
        return None
    total = 0.0
    for n in nums:
        total = total * 60.0 + n
    return total * 1000.0


def merge_lists(base: list, mine: list, server: list) -> tuple[list, list]:
    """Combine my list with the list in the file after somebody else saved in between (the rule of the browser viewer's mergeLists). `base` is the list as the file last
    confirmed it to me. What I added or edited stays (my edit wins over an edit of the other window); what I deleted stays deleted, unless the other window changed that
    mark meanwhile (then it stays, and it is in the second list returned); what only the other window has stays. Returns (merged items, my deletions that were not made)."""
    B, M, S = ({a["id"]: a for a in lst} for lst in (base, mine, server))
    out, kept = [], []
    for ident in dict.fromkeys([*B, *M, *S]):
        b, m, s = B.get(ident), M.get(ident), S.get(ident)
        if m is not None and b is None:
            pick = m                                              # I added it
        elif m is not None:
            pick = s if m == b else m                             # untouched by me: the file's version (or its removal); edited by me: mine
        elif b is not None:
            pick = s if (s is not None and s != b) else None      # I deleted it: it stays deleted, unless the other window changed it
            if pick is not None:
                kept.append(pick)
        else:
            pick = s                                              # only the other window has it
        if pick is not None:
            out.append(pick)
    return out, kept


class _Job:
    """One save: what is sent, what it was based on, and (set by the worker) how it ended."""
    __slots__ = ("items", "revision", "kind", "new_revision", "error")

    def __init__(self, items: list, revision: int):
        self.items, self.revision = items, revision
        self.kind = ""                                              # "ok", "conflict", "invalid", "store" or "other" once it has ended
        self.new_revision = revision
        self.error = ""


class MarkStore(QObject):
    changed = Signal()                       # the list of marks (or one mark) changed, by whatever reason
    selectionChanged = Signal()
    historyChanged = Signal()                # undo or redo became possible or impossible
    statusChanged = Signal(str, str)         # (state: saved | saving | error | off, plain text: "Saved", "Saving...", "Not saved: <reason>", "Marks are off: <reason>")
    messageRaised = Signal(str, str)         # (level: info | warn | error, ONE plain sentence) for the status bar
    presetsChanged = Signal()
    _wake = Signal()                         # a save has ended (queued from the worker thread)

    def __init__(self, key_source: str | None, folder=None, *, duration_ms: float, tz: str = "UTC", t0_ns: int = 0, settings=None, debounce_ms: int = DEBOUNCE_MS,
                 retry_ms: int = RETRY_MS, off_reason: str = "", zone_note: str = "", parent: QObject | None = None):
        """`key_source`: what the file is named after (annotations.store_key of it; the recording id, see server.store_key_source), None = this recording has none.
        `folder`: the annotations folder (default annotations.default_folder()). `duration_ms`: the recording's length (marks are kept inside it). `tz`, `t0_ns`: for the CSV
        file; `zone_note`: the one plain sentence that says the CSV clock times are UTC because the zone asked for could not be used ("" = nothing to say; shown once in the
        status bar through `notices`, and in the export sentence). `settings`: an object with value() and setValue() (a QSettings) that keeps the label presets (not the marks file); without one they stay in memory."""
        super().__init__(parent)
        self.duration_ms = float(duration_ms)
        self.tz, self.t0_ns = tz, int(t0_ns)
        self.zone_note = str(zone_note or "")
        self._settings = settings
        self._debounce_ms, self._retry_ms = int(debounce_ms), int(retry_ms)
        self._key_source = key_source
        self._folder_arg = folder
        self._file: annotations.AnnotationStore | None = None
        self.folder: Path | None = None
        self.path: Path | None = None
        self.reason = ""                                            # why the marks are off (plain words), "" when they work
        self._permanent_off = False
        self._items: list = []
        self._synced: list = []                                      # the list as the file last confirmed it: the base of a merge
        self._revision = 0
        self._undo: list = []
        self._redo: list = []
        self._live: list | None = None                               # the list before a drag (a drag changes a mark many times and counts as one step)
        self._selected: str | None = None
        self._dirty = False
        self._inflight: tuple | None = None                          # (thread, job)
        self._results: collections.deque = collections.deque()
        self._state, self._state_text = "saved", "Saved"
        self._error_shown = False
        self._conflict_rounds = 0
        self._version = 0
        self._cache: tuple | None = None                             # (version, t0 list, longest span, lanes)
        self._presets_memory: list | None = None
        self.notices: list = []                                      # sentences found while opening (the window shows them in its status bar)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.timeout.connect(self._pump)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._pump)
        self._wake.connect(self._drain)
        if off_reason:
            self._switch_off(off_reason, permanent=True)
        else:
            self._open()
        if self.zone_note and self.zone_note not in self.notices:
            self.notices.append(self.zone_note)                          # said once, in the status bar of the window (the export sentence repeats it where it matters)

    # ---------------------------------------------------------------------------------------------------------------------------- making one for a recording
    @classmethod
    def for_recording(cls, rec, folder=None, *, settings=None, **options) -> "MarkStore":
        """The marks of a loaded recording (data.Recording): the file key comes from the session as the web server makes it (server.store_key_source), the times from the
        recording (start_ns and duration_ms are the web session's t0 and duration), the CSV zone is the session's."""
        from gazewake.server import store_key_source
        session = getattr(rec, "session", None)
        if session is None:
            return cls(None, folder, duration_ms=rec.duration_ms, t0_ns=rec.start_ns, settings=settings, off_reason=_NO_ID, zone_note=getattr(rec, "tz_note", ""), **options)
        try:
            source = store_key_source(session)
            reason = ""
        except StoreError as e:
            source, reason = None, str(e)
        return cls(source, folder, duration_ms=rec.duration_ms, tz=getattr(session, "tz", "UTC"), t0_ns=rec.start_ns, settings=settings, off_reason=reason,
                   zone_note=getattr(rec, "tz_note", ""), **options)

    def _switch_off(self, reason: str, *, permanent: bool = False) -> None:
        self._file, self.path = None, None
        self.reason = reason
        self._permanent_off = permanent
        self._set_status("off", f"Marks are off: {reason}")

    def _open(self) -> bool:
        """Open the shipped store for the file of this recording and take its marks. False (and the marks stay off, with the reason) when that cannot be done."""
        try:
            key = annotations.store_key(self._key_source or "")
        except ValueError:
            self._switch_off(_NO_ID, permanent=True)
            return False
        try:
            folder = self._folder_arg if self._folder_arg is not None else annotations.default_folder()
            file = annotations.AnnotationStore(folder, key)
            doc = file.document()
        except StoreError as e:
            self._switch_off(str(e))
            return False
        except (OSError, ValueError) as e:                           # a folder name that cannot be used, and the like
            self._switch_off(f"The folder for the marks cannot be used. {e}")
            return False
        self._file, self.folder, self.path, self.reason = file, file.folder, file.path, ""
        self._take(doc)
        if file.load_note:
            self.notices.append(file.load_note)
        self._set_status("saved", "Saved")
        return True

    def retry(self) -> bool:
        """The person asks again ("Try again"): open the file if it could not be opened, else save what is waiting. True when the marks work."""
        if self._file is None:
            if self._permanent_off or not self._open():
                return self._file is not None
            self.changed.emit()
            self.historyChanged.emit()
            return True
        if self._dirty:
            self._retry.stop()
            self._pump()
        return True

    @property
    def enabled(self) -> bool:
        return self._file is not None

    # ---------------------------------------------------------------------------------------------------------------------------- reading
    def items(self) -> list:
        """The marks, in time order. The list is replaced by a new one at every change and never modified: keep it, do not change it."""
        return self._items

    @property
    def count(self) -> int:
        return len(self._items)

    @property
    def version(self) -> int:
        """Counts every change of the list (a painter can keep what it worked out from it until this changes)."""
        return self._version

    def get(self, ident: str) -> dict | None:
        for a in self._items:
            if a["id"] == ident:
                return a
        return None

    def index_of(self, ident: str) -> int:
        for i, a in enumerate(self._items):
            if a["id"] == ident:
                return i
        return -1

    def _derived(self) -> tuple:
        if self._cache is None or self._cache[0] != self._version:
            starts = [a["t0_ms"] for a in self._items]
            longest = max((a["t1_ms"] - a["t0_ms"] for a in self._items if a["t1_ms"] is not None), default=0.0)
            lanes = [DEFAULT_LANE]
            for a in self._items:
                if a["lane"] not in lanes:
                    lanes.append(a["lane"])
            self._cache = (self._version, starts, longest, lanes)
        return self._cache

    def starts(self) -> list:
        """The start times of the marks in the order of `items()` (for a search by time)."""
        return self._derived()[1]

    def longest_span_ms(self) -> float:
        return self._derived()[2]

    def lanes(self) -> list:
        """The lane names in use, the default lane first, the others in the order they first appear in time."""
        return list(self._derived()[3])

    @property
    def file_note(self) -> str:
        """Where the marks are kept, in a plain sentence."""
        if self.folder is None:
            return ""
        return f"Notes are saved in {self.folder}"

    # ---------------------------------------------------------------------------------------------------------------------------- selection
    @property
    def selected(self) -> str | None:
        return self._selected

    def select(self, ident: str | None) -> None:
        if ident is not None and self.get(ident) is None:
            ident = None
        if ident != self._selected:
            self._selected = ident
            self.selectionChanged.emit()

    # ---------------------------------------------------------------------------------------------------------------------------- the checks that every change goes through
    def say(self, level: str, text: str) -> None:
        """Tell the person one plain sentence (level: info, warn or error); the window shows it in its status bar."""
        self.messageRaised.emit(level, text)

    _say = say

    def _ready(self) -> bool:
        if self._file is None:
            self._say("warn", f"The marks are off, so nothing can be added or changed. {self.reason}".strip())
            return False
        return True

    def _clamp(self, ms: float) -> float:
        return min(max(float(ms), 0.0), self.duration_ms)

    def _build(self, *, ident=None, lane=None, label="", t0=0.0, t1=None, note="", created=None) -> dict:
        """A mark with its times clamped into the recording and start before end. Not yet checked: see check_item."""
        a, b = self._clamp(t0), None if t1 is None else self._clamp(t1)
        if b is not None and b < a:
            a, b = b, a
        return {"id": ident or new_id(x["id"] for x in self._items), "lane": lane if lane is not None else DEFAULT_LANE, "label": label, "t0_ms": a, "t1_ms": b,
                "note": note, "created": created or now_iso()}

    def _accept(self, it: dict) -> dict | None:
        """The mark in the form of the saved file, or None (and one plain sentence) when it cannot be saved. Nothing that is not valid ever enters the list: one bad mark would
        make every later save of the whole list fail."""
        problem = check_item(it)
        if problem is None:
            try:
                return annotations.validate_items([it])[0]
            except ValueError as e:                                 # (the check above is meant to catch everything first)
                problem = re.sub(r"^Annotation 1: ", "", str(e))
        self._say("warn", problem)
        return None

    # ---------------------------------------------------------------------------------------------------------------------------- changes: each one is one undo step, one save
    def _commit(self, items: list, *, push: bool = True) -> None:
        before = self._items
        self._items = sorted(items, key=sort_key)
        if push:
            self._undo.append(before)
            if len(self._undo) > UNDO_LIMIT:
                del self._undo[0]
            self._redo.clear()
        self._version += 1
        if self._selected is not None and self.get(self._selected) is None:
            self._selected = None
            self.selectionChanged.emit()
        self.changed.emit()
        self.historyChanged.emit()
        self._mark_dirty()

    def add_point(self, ms: float, label: str = "", lane: str | None = None, note: str = "", select: bool = True) -> dict | None:
        return self._add(ms, None, label, lane, note, select)

    def add_span(self, t0: float, t1: float, label: str = "", lane: str | None = None, note: str = "", select: bool = True) -> dict | None:
        return self._add(t0, t1, label, lane, note, select)

    def add_at(self, playhead_ms: float, span: bool = False, label: str = "") -> dict | None:
        """The A key: a point at the playhead; with `span` (Shift + A) a stretch of 3 seconds that ends at the playhead's time plus 3 s, or, near the end of the recording, the
        last 3 seconds (the rule of the browser viewer)."""
        t0 = self._clamp(playhead_ms)
        if not span:
            return self.add_point(t0, label)
        t1 = min(self.duration_ms, t0 + DEFAULT_SPAN_MS)
        if t1 - t0 < DEFAULT_SPAN_MS / 2:
            t0 = max(0.0, t1 - DEFAULT_SPAN_MS)
        return self.add_span(t0, t1, label)

    def _add(self, t0, t1, label, lane, note, select) -> dict | None:
        if not self._ready():
            return None
        if len(self._items) >= annotations.MAX_ITEMS:
            self._say("warn", f"A recording can hold at most {annotations.MAX_ITEMS:,} marks. Delete some marks first.")
            return None
        it = self._accept(self._build(lane=lane, label=label, t0=t0, t1=t1, note=note))
        if it is None:
            return None
        self._commit([*self._items, it])
        if select:
            self.select(it["id"])
        return it

    _UNSET = object()

    def edit(self, ident: str, *, label=_UNSET, note=_UNSET, lane=_UNSET, t0_ms=_UNSET, t1_ms=_UNSET) -> dict | None:
        """Change the text, the lane or the times of a mark (one undo step). `t1_ms=None` makes it a point. Returns the mark, or None (and says why in one sentence) when
        nothing was changed. A mark made by a program part of the browser viewer cannot be changed here."""
        if not self._ready():
            return None
        old = self.get(ident)
        if old is None:
            return None
        if is_generated(old):
            self._say("info", "This mark was made by the stimulus part of the browser viewer. It is shown here but cannot be changed in this window.")
            return None
        new = dict(old)
        for key, value in (("label", label), ("note", note), ("lane", lane), ("t0_ms", t0_ms), ("t1_ms", t1_ms)):
            if value is not self._UNSET:
                new[key] = value
        for key in ("t0_ms", "t1_ms"):                               # times are kept inside the recording (anything that is not a number is left for check_item to refuse)
            if _is_number(new[key]):
                new[key] = self._clamp(new[key])
        if _is_number(new["t0_ms"]) and _is_number(new["t1_ms"]) and new["t1_ms"] < new["t0_ms"]:
            new["t0_ms"], new["t1_ms"] = new["t1_ms"], new["t0_ms"]
        new = self._accept(new)
        if new is None:
            return None
        if new == old:
            return old
        self._commit([new if a["id"] == ident else a for a in self._items])
        return new

    def move(self, ident: str, t0_ms: float) -> dict | None:
        """Move a mark so that it starts at `t0_ms` (a stretch keeps its length and stays inside the recording)."""
        old = self.get(ident)
        if old is None:
            return None
        length = 0.0 if old["t1_ms"] is None else old["t1_ms"] - old["t0_ms"]
        t0 = min(max(float(t0_ms), 0.0), max(0.0, self.duration_ms - length))
        return self.edit(ident, t0_ms=t0, t1_ms=None if old["t1_ms"] is None else t0 + length)

    def resize(self, ident: str, edge: str, ms: float) -> dict | None:
        """Drag the start ("start") or the end ("end") of a stretch to `ms`, keeping at least MIN_SPAN_MS of length."""
        old = self.get(ident)
        if old is None or old["t1_ms"] is None:
            return None
        if edge == "start":
            return self.edit(ident, t0_ms=min(self._clamp(ms), old["t1_ms"] - MIN_SPAN_MS))
        if edge == "end":
            return self.edit(ident, t1_ms=max(self._clamp(ms), old["t0_ms"] + MIN_SPAN_MS))
        raise ValueError("edge must be 'start' or 'end'")

    def delete(self, ident: str) -> bool:
        if not self._ready():
            return False
        old = self.get(ident)
        if old is None:
            return False
        if is_generated(old):
            self._say("info", "This mark was made by the stimulus part of the browser viewer. It is shown here but cannot be deleted in this window.")
            return False
        self._commit([a for a in self._items if a["id"] != ident])
        return True

    # ---- a drag changes a mark many times and counts as ONE step (and is saved once, at its end)
    def begin_live(self) -> None:
        if self._live is None and self._file is not None:
            self._live = self._items

    def patch_live(self, ident: str, t0_ms: float, t1_ms: float | None) -> bool:
        """Show the mark at new times while it is dragged (not an undo step, not saved). False when the mark is read-only or the times cannot be used."""
        old = self.get(ident)
        if self._live is None or old is None or is_generated(old):
            return False
        a, b = self._clamp(t0_ms), None if t1_ms is None else self._clamp(t1_ms)
        if b is not None and b < a:
            a, b = b, a
        new = self._accept({**old, "t0_ms": a, "t1_ms": b})
        if new is None:
            return False
        self._items = sorted([new if x["id"] == ident else x for x in self._items], key=sort_key)
        self._version += 1
        self.changed.emit()
        return True

    def end_live(self) -> bool:
        """The drag is over: when the marks differ from before it, that is one undo step and one save. True when something changed."""
        before, self._live = self._live, None
        if before is None or before == self._items:
            return False
        self._undo.append(before)
        if len(self._undo) > UNDO_LIMIT:
            del self._undo[0]
        self._redo.clear()
        self.historyChanged.emit()
        self._mark_dirty()
        return True

    def cancel_live(self) -> None:
        """Escape during a drag: the marks go back to what they were."""
        before, self._live = self._live, None
        if before is not None and before != self._items:
            self._items = before
            self._version += 1
            self.changed.emit()

    # ---- undo and redo
    @property
    def can_undo(self) -> bool:
        return bool(self._undo) and self._file is not None

    @property
    def can_redo(self) -> bool:
        return bool(self._redo) and self._file is not None

    def undo(self) -> bool:
        if not self.can_undo:
            return False
        self._live = None
        self._redo.append(self._items)
        self._swap(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self.can_redo:
            return False
        self._live = None
        self._undo.append(self._items)
        self._swap(self._redo.pop())
        return True

    def _swap(self, items: list) -> None:
        self._items = items
        self._version += 1
        if self._selected is not None and self.get(self._selected) is None:
            self._selected = None
            self.selectionChanged.emit()
        self.changed.emit()
        self.historyChanged.emit()
        self._mark_dirty()

    # ---------------------------------------------------------------------------------------------------------------------------- the labels of the keys 1 to 9
    def presets(self) -> list:
        """The nine labels (an empty text = the key does nothing). Kept in the settings file of the window, never in the marks file."""
        raw = self._presets_memory
        if raw is None and self._settings is not None:
            try:
                value = json.loads(str(self._settings.value(PRESET_SETTING, "") or ""))
                if isinstance(value, list):
                    raw = value
            except (ValueError, TypeError):
                raw = None
        if raw is None:
            return list(DEFAULT_PRESETS)
        lim = annotations.LIMITS["label"]
        return [(raw[i][:lim] if i < len(raw) and isinstance(raw[i], str) else "") for i in range(9)]

    def set_presets(self, labels) -> None:
        lim = annotations.LIMITS["label"]
        clean = [annotations.CONTROL_RE.sub(" ", str(labels[i]))[:lim].strip() if i < len(labels) else "" for i in range(9)]
        self._presets_memory = clean
        if self._settings is not None:
            try:
                self._settings.setValue(PRESET_SETTING, json.dumps(clean))
                if hasattr(self._settings, "sync"):
                    self._settings.sync()
            except Exception:                                       # noqa: BLE001 - presets are a convenience: they stay in memory
                pass
        self.presetsChanged.emit()

    def reset_presets(self) -> None:
        self._presets_memory = None
        if self._settings is not None:
            try:
                self._settings.remove(PRESET_SETTING)
                if hasattr(self._settings, "sync"):
                    self._settings.sync()
            except Exception:                                       # noqa: BLE001
                pass
        self.presetsChanged.emit()

    def apply_preset(self, n: int, playhead_ms: float) -> dict | None:
        """Key 1 to 9: the selected mark gets that label; with nothing selected a point with that label is made at the playhead (as in the browser viewer)."""
        if not 1 <= n <= 9:
            raise ValueError("n must be 1 to 9")
        label = self.presets()[n - 1]
        if not label:
            self._say("info", f'The label of key {n} is empty. Use "Labels..." in the Marks panel to set it.')
            return None
        if self._selected is not None:
            return self.edit(self._selected, label=label)
        return self.add_point(playhead_ms, label, select=False)

    # ---------------------------------------------------------------------------------------------------------------------------- saving
    @property
    def state(self) -> str:
        return self._state

    @property
    def state_text(self) -> str:
        return self._state_text

    @property
    def dirty(self) -> bool:
        """True while a change is not yet in the file (waiting, being saved, or failed)."""
        return self._dirty or self._inflight is not None

    @property
    def revision(self) -> int:
        """The revision of the file as this store last saw it."""
        return self._revision

    def _set_status(self, state: str, text: str) -> None:
        if (state, text) != (self._state, self._state_text):
            self._state, self._state_text = state, text
            self.statusChanged.emit(state, text)

    def _take(self, doc: dict) -> None:
        """Take the content of the file as the marks (the file is the truth)."""
        self._revision = int(doc["revision"])
        self._synced = list(doc["items"])
        self._items = sorted(doc["items"], key=sort_key)
        self._version += 1
        if self._selected is not None and self.get(self._selected) is None:
            self._selected = None

    def _mark_dirty(self) -> None:
        if self._file is None:
            return
        self._dirty = True
        self._retry.stop()
        self._set_status("saving", "Saving...")
        self._debounce.start(self._debounce_ms)

    def _pump(self) -> None:
        """Start a save if one is waiting and none runs (one at a time: a change that comes meanwhile is saved right after)."""
        if self._file is None or self._inflight is not None or not self._dirty:
            return
        self._dirty = False
        job = _Job(self._items, self._revision)
        thread = threading.Thread(target=self._work, args=(job,), name="gazewake-marks-save", daemon=True)
        self._inflight = (thread, job)
        self._set_status("saving", "Saving...")
        thread.start()

    def _run(self, job: _Job) -> None:
        """The save itself (on any thread): never raises, says how it ended in the job."""
        try:
            job.new_revision = self._file.replace(job.items, job.revision)
            job.kind = "ok"
        except Conflict:
            job.kind = "conflict"
        except StoreError as e:
            job.kind, job.error = "store", str(e)
        except ValueError as e:
            job.kind, job.error = "invalid", re.sub(r"^Annotation \d+: ", "", str(e))
        except Exception:                                           # noqa: BLE001 - whatever else goes wrong must end as a sentence, not as an exception in the window
            job.kind, job.error = "other", "GazeWake could not save the marks."

    def _work(self, job: _Job) -> None:
        self._run(job)
        self._results.append(job)
        try:
            self._wake.emit()
        except RuntimeError:                                        # the C++ object is already deleted: the window went away without closing the marks
            pass

    def _drain(self) -> None:
        while self._results:
            self._finish(self._results.popleft())

    def _finish(self, job: _Job) -> None:
        self._inflight = None
        if job.kind == "ok":
            self._revision, self._synced = job.new_revision, job.items
            self._conflict_rounds = 0
            if self._error_shown:
                self._error_shown = False
                self._say("info", "Your marks are saved again.")
            if self._dirty:                                         # something changed while this save ran
                self._set_status("saving", "Saving...")
                self._debounce.start(self._debounce_ms)
            else:
                self._set_status("saved", "Saved")
        elif job.kind == "conflict":
            self._merge_with_file("The marks were changed somewhere else (maybe in another GazeWake window or in the browser).", unsaved=True)
        else:
            self._dirty = True                                      # nothing is lost: the marks stay in memory and the next change or the retry saves them
            text = job.error or "GazeWake could not save the marks."
            self._set_status("error", f"Not saved: {text}")
            if not self._error_shown:
                self._error_shown = True
                self._say("error", f"Your marks could not be saved: {text} They stay in this window and GazeWake keeps trying.")
            if job.kind != "invalid":                               # a list that is not valid will not become valid by waiting
                self._retry.start(self._retry_ms)

    def _merge_with_file(self, because: str, *, unsaved: bool) -> None:
        """Somebody else saved: take their content over and put my unsaved changes into it (merge_lists). The undo steps are given up (they were made on the old list)
        and the sentence says so; a drag that is under way is given up too (its mark goes back where it was, nothing is said)."""
        try:
            doc = self._file.document()
        except Exception:                                           # noqa: BLE001 - document() serves memory when the file cannot be read; anything else: try again later
            self._dirty = True
            self._set_status("error", "Not saved: the saved marks cannot be read right now.")
            self._retry.start(self._retry_ms)
            return
        if self._live is not None:                                  # a drag is under way: it is given up, the mark goes back where it was and the move is not saved (it would be
            self._items, self._live = self._live, None              # kept in memory but never written: the drag's own save comes at its end, which finds nothing to save)
        server = list(doc["items"])
        merged, kept = merge_lists(self._synced, self._items, server)
        to_send = unsaved and not _same_set(merged, server)
        self._revision, self._synced = int(doc["revision"]), server
        self._items = sorted(merged, key=sort_key)
        self._version += 1
        had_history = bool(self._undo or self._redo)
        self._undo.clear()
        self._redo.clear()
        if self._selected is not None and self.get(self._selected) is None:
            self._selected = None
            self.selectionChanged.emit()
        self.changed.emit()
        self.historyChanged.emit()
        parts = [because]
        if to_send:
            parts.append("Your change was kept and added to them.")
        if kept:
            names = ", ".join(f'"{k["label"] or NO_LABEL}"' for k in kept[:3])
            parts.append(f"{'A mark' if len(kept) == 1 else str(len(kept)) + ' marks'} that you deleted ({names}) {'was' if len(kept) == 1 else 'were'} kept, "
                         "because the other window had changed it.")
        if had_history:
            parts.append(UNDO_GONE_TEXT)
        self._say("warn" if kept else "info", " ".join(parts))
        if self._file.load_note and self._file.load_note not in self.notices:
            self.notices.append(self._file.load_note)
            self._say("warn", self._file.load_note)
        if to_send:
            self._dirty = True
            self._conflict_rounds += 1
            if self._conflict_rounds >= MAX_CONFLICT_ROUNDS:
                self._set_status("error", "Not saved: the marks keep being changed somewhere else.")
                self._retry.start(self._retry_ms)
            else:
                self._set_status("saving", "Saving...")
                self._debounce.start(0)
        else:
            self._dirty = False
            self._conflict_rounds = 0
            self._set_status("saved", "Saved")

    def refresh_from_disk(self) -> bool:
        """Look at the file again (for when the window is activated): when another window or the browser viewer saved since, take its marks over (merged with unsaved changes
        of mine). True when the marks changed. Does nothing while a save runs."""
        if self._file is None or self._inflight is not None:
            return False
        try:
            moved = self._file.refresh()
        except StoreError:
            return False
        if not moved:
            return False
        self._debounce.stop()
        self._merge_with_file("The marks were changed in another window (or in the browser) and are shown here now.", unsaved=self._dirty)
        return True

    def flush(self, timeout: float = 3.0) -> bool:
        """Everything that waits is written now. BLOCKS, but at most about `timeout` seconds (a save that is running is waited for that long; if it is still running then, the
        marks stay in memory and False is returned). True when every change is in the file. Used on close and before an export."""
        if self._file is None:
            return True
        deadline = time.monotonic() + max(0.0, timeout)
        self._debounce.stop()
        self._retry.stop()
        for _ in range(2 * MAX_CONFLICT_ROUNDS + 2):
            if self._inflight is not None:
                thread, _job = self._inflight
                thread.join(max(0.0, deadline - time.monotonic()))
                if thread.is_alive():
                    break
                self._drain()
            elif self._dirty:
                self._dirty = False
                job = _Job(self._items, self._revision)
                self._run(job)                                      # on this thread: no save runs meanwhile, so the store's lock is free
                self._finish(job)
            else:
                break
            self._debounce.stop()                                   # (a later save that a conflict or a change asked for is done by this loop)
            if self._state == "error":
                break                                               # a disk problem: another try right now would only fail again
        self._debounce.stop()
        if self._dirty and self._state != "error":
            self._set_status("error", "Not saved: the marks could not be written in time.")
        if self._dirty:
            self._retry.start(self._retry_ms)                       # (close() stops it)
        return not self._dirty and self._inflight is None

    def close(self, timeout: float = 3.0) -> bool:
        """The window closes: write what waits (bounded), stop the timers. The model must not be used for changes afterwards."""
        ok = self.flush(timeout)
        self._debounce.stop()
        self._retry.stop()
        return ok

    # ---------------------------------------------------------------------------------------------------------------------------- export
    def csv_bytes(self) -> bytes:
        """The marks as the CSV file that the browser viewer's "Save notes" makes (UTF-8 with a byte-order mark, CRLF), made by the shipped code from the marks held in
        memory (so it works while the disk does not). Raises ValueError (plain sentence) when the time zone is unknown."""
        stand_in = types.SimpleNamespace(items=lambda: [dict(a) for a in self._items])
        return annotations.AnnotationStore.to_csv(stand_in, self.tz, self.t0_ns)
