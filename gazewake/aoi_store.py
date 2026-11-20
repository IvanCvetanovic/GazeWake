"""Areas of interest: the checks for the document a person draws on the scene-camera picture, and the small file that keeps it.

The file is `aoi_<key>.json` in the annotations (notes) folder, next to `annotations_<key>.json` and `alignment_<key>.json` (same key: the first 16 hex
characters of the SHA-256 of the recording's identifier, so the name does not reveal it). It is compact JSON (no spaces, no line breaks):

    {"version": 1, "revision": n, "scene_px": [W, H],
     "areas": [{"id": "ab12cd", "label": "Shop window",
                "keyframes": [{"t_ms": 12345.678, "gap_after": false, "points": [[x, y], [x, y], [x, y], ...]}, ...]}, ...]}

THE CLOCK. `t_ms` is milliseconds since the recording start t0, exactly the clock of the gaze samples (`neon.Gaze.t_ms`, which `metrics.gaze_density` and
the valid-sample rule of the area numbers read) and of the video's frame stamps (media time 0 = the first frame; docs/NEON_FORMAT.md, neon.py). The
eye tracker, its video, its gaze and its fixations share this one clock, so a time shift of the Alignment tab (alignment.py) never moves a keyframe.
Coordinates are pixels of the scene camera's own picture (the same pixels as `Gaze.x` / `Gaze.y`), `scene_px` is that picture's size (W, H).

WHAT A VALID DOCUMENT GUARANTEES (the numbers engine may rely on all of it):
  * version 1; `scene_px` = two whole numbers, equal to the recording's picture size when the document was saved;
  * 0 to 30 areas; each area has a unique `id` (4 to 12 characters of a-z and 0-9) and a `label` (text of 0 to 60 characters; an empty label is allowed;
    no control characters, and none of the characters that change the direction of the text, which could make one label look like another; zero-width
    joiners are allowed, because Persian spelling and emoji need them; a label with nothing a person can see, such as spaces only, is kept as the empty label);
    no other fields anywhere (top level, area, keyframe);
  * at least one keyframe per area; `t_ms` finite, rounded to 0.001 ms, STRICTLY increasing within an area (checked after the rounding);
  * every keyframe has `gap_after` true or false (a missing one is read as false and written out); true means the area is out of the picture after that
    keyframe until the next one (no shape is interpolated across it). The LAST keyframe of an area has no next one: a `true` there is accepted and stored as
    `false` (the area ends there anyway), so a page that lets the person mark the final keyframe need not clear the mark; every answer has `false` there;
  * every shape has 3 to 24 points, every point is two finite numbers rounded to 0.1 px (never -0.0), inside x in [-W, 2W] and y in [-H, 2H]
    (checked after the rounding); EVERY KEYFRAME OF ONE AREA HAS THE SAME NUMBER OF POINTS (the engine interpolates vertex by vertex);
  * nothing is promised about the geometry: a shape may be degenerate (zero area, repeated points), concave or self-intersecting;
  * the compact JSON of the cleaned document (`{"version", "scene_px", "areas"}`, WITHOUT the revision) is at most MAX_BYTES = 900,000 bytes. The limits are
    byte-based on purpose (a count of keyframes would say nothing about the 1,000,000-byte request limit); the file is a few bytes larger (it also holds
    the revision), and the page must send its numbers already rounded, because the request limit is applied to the body as it arrives.

The store works like alignment.AlignmentStore (atomic writes, a revision, a conflict when the file was saved by somebody else in the meantime, a
fingerprint of the bytes it read, a damaged file set aside as *.bad with a plain note, one shared store per file) and reuses annotations' helpers; only the
content differs. A save never writes a file that the checks of this module would refuse when the file is read again.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import unicodedata

from .annotations import KEY_RE, MAX_T_MS, AnnotationStore, Conflict, StoreError, _replace, _stamp_of, atomic_write, check_folder, loads_strict

__all__ = ["AoiStore", "Conflict", "StoreError", "SceneMismatch", "TooLarge", "validate_document", "check_scene", "compact_json", "limits", "error_code", "shared_store",
           "MAX_AREAS", "MIN_POINTS", "MAX_POINTS", "MAX_BYTES", "MAX_LABEL_CHARS", "MAX_SCENE_PX", "VERSION", "ID_RE"]

VERSION = 1
MAX_AREAS = 30
MIN_POINTS = 3
MAX_POINTS = 24
MAX_BYTES = 900_000                          # compact JSON of the cleaned document, without the revision (see the heading of this file)
MAX_LABEL_CHARS = 60
MAX_SCENE_PX = 100_000                       # a picture side beyond this is not a camera
MAX_FILE_BYTES = 8_000_000                   # a file larger than this is never parsed: it is set aside as damaged
MIN_POINT_BYTES = 9                          # "[0.0,0.0]" is the shortest a cleaned point can be written
ID_RE = re.compile(r"[a-z0-9]{4,12}")
# Refused in a label: control characters (C0, DEL, C1), the line and paragraph separators U+2028 / U+2029, and the characters that change the direction of the
# text (U+061C, U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069: they can reorder what stands around them, so one label can look like another).
# Zero-width joiners (U+200C, U+200D) stay allowed: Persian spelling and emoji sequences need them. Written with escapes, not as raw characters.
LABEL_BAD_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
TOP_FIELDS = ("version", "revision", "scene_px", "areas")
AREA_FIELDS = ("id", "label", "keyframes")
KEYFRAME_FIELDS = ("t_ms", "gap_after", "points")
SCENE_FORM = "The size of the picture must be two whole numbers: its width and its height in pixels."


class SceneMismatch(ValueError):
    """The areas were drawn on a picture of another size than the recording's. A ValueError: the route answers 400. `.code` = "scene_mismatch"."""
    code = "scene_mismatch"


class TooLarge(ValueError):
    """The cleaned document is over MAX_BYTES. A ValueError: the route answers 400. `.code` = "too_large"."""
    code = "too_large"


def error_code(error: ValueError) -> str:
    """The short word for the `code` field of a 400 answer (docs/INTERFACES.md, Status codes of refusals): "scene_mismatch", "too_large", else "invalid_areas"."""
    return getattr(error, "code", "invalid_areas")


def limits() -> dict:
    """The limits in the words of the route's answer: {"areas", "points_min", "points_max", "bytes", "label_chars"}."""
    return {"areas": MAX_AREAS, "points_min": MIN_POINTS, "points_max": MAX_POINTS, "bytes": MAX_BYTES, "label_chars": MAX_LABEL_CHARS}


def compact_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def compact_json(value) -> bytes:
    """The one serialisation of this module (size check and file): compact, UTF-8, no NaN."""
    return compact_text(value).encode("utf-8")


# ------------------------------------------------------------------------------------------------ validation
def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _finite(x) -> float | None:
    try:
        v = float(x)
    except OverflowError:                        # a whole number too large for a float
        return None
    return v if math.isfinite(v) else None


def _shown(text) -> str:
    """A label (or a field name) as it may appear in a sentence: at most 40 characters, control characters and unsaveable characters as '?'."""
    s = str(text)
    out = LABEL_BAD_RE.sub("?", s[:40]) + ("..." if len(s) > 40 else "")
    return out.encode("utf-8", "replace").decode("utf-8")


def _who(n: int, label) -> str:
    """How a sentence calls an area: by its label; a label with nothing a person can see has nothing to name, so the position is used."""
    if isinstance(label, str) and _visible(label):
        return f'area "{_shown(label)}"'
    return f"area number {n} (no name)"


def _visible(label: str) -> bool:
    """Whether the label holds a character a person can see (not a space, not a zero-width or other format character)."""
    return any(not (c.isspace() or unicodedata.category(c) in ("Cf", "Cc")) for c in label)


def _scene_pair(value) -> tuple[int, int] | None:
    """(width, height) as whole numbers from [W, H], or None when `value` is not that."""
    if not (isinstance(value, (list, tuple)) and len(value) == 2):
        return None
    out = []
    for v in value:
        f = _finite(v) if _is_number(v) else None
        if f is None or f != math.floor(f) or not 1 <= f <= MAX_SCENE_PX:
            return None
        out.append(int(f))
    return out[0], out[1]


def check_scene(drawn, scene_px) -> tuple[int, int]:
    """Compares the picture size a document was drawn on (`drawn`, [W, H]) with the recording's (`scene_px`, (W, H)); returns it as (W, H). Raises
    SceneMismatch (a ValueError) when they differ, a plain ValueError when either is not two whole numbers."""
    mine, theirs = _scene_pair(scene_px), _scene_pair(drawn)
    if mine is None:
        raise ValueError("GazeWake does not know the size of this recording's picture, so the areas cannot be checked.")
    if theirs is None:
        raise ValueError(SCENE_FORM)
    if theirs != mine:
        raise SceneMismatch(f"The areas were drawn on a picture of {theirs[0]} x {theirs[1]} pixels, but this recording's picture is {mine[0]} x {mine[1]} "
                            "pixels, so they were not saved; reload the page and try again.")
    return mine


def _too_large(sizes: list[tuple[int, object, int]]) -> TooLarge:
    """The refusal for a document over MAX_BYTES. `sizes`: (position, label, points) of the areas seen so far; the one with most points is named."""
    n, label, _ = max(sizes, key=lambda s: s[2])
    return TooLarge(f"The areas are too large to save (the limit is {MAX_BYTES:,} bytes in all, and the {_who(n, label)} takes the most room), "
                    "so remove keyframes you do not need.")


def validate_document(obj, scene_px) -> dict:
    """Checks `obj` (a PUT body, or a document) against the rules in the heading of this file and returns a NEW cleaned document
    {"version": 1, "scene_px": [W, H], "areas": [...]} (no revision; the store adds it). The input is not changed and is not shared with the result.
    `scene_px` = the recording's picture size (W, H), always required.

    `obj` is a dict whose fields may be: "version" (if present, must be the whole number 1), "revision" (if present, a whole number >= 0 or null; it is only
    checked for its type and NOT returned: the caller passes the revision it expects to AoiStore.replace), "scene_px" (REQUIRED, [W, H], compared with the
    argument), "areas" (REQUIRED, a list). Any other field is refused. Points are rounded to 0.1 px and `t_ms` to 0.001 ms BEFORE the range and order
    checks; all numbers come out as floats, -0.0 as 0.0; a keyframe without `gap_after` gets false, and so does the last keyframe of every area.

    Raises ValueError with ONE plain sentence that names the area by its label and says which rule is broken. Subclasses: SceneMismatch (the picture
    size differs from the recording's) and TooLarge (over MAX_BYTES); every one of them is a 400 for the route."""
    expected = _scene_pair(scene_px)
    if expected is None:
        raise ValueError("GazeWake does not know the size of this recording's picture, so the areas cannot be checked.")
    return _clean(obj, expected)


def _clean(obj, expected: tuple[int, int] | None) -> dict:
    """validate_document; `expected` None = judge the document against its own picture size (a file that is read back)."""
    if not isinstance(obj, dict):
        raise ValueError("The areas must come as one object with the size of the picture and the list of areas.")
    extra = [k for k in obj if k not in TOP_FIELDS]
    if extra:
        raise ValueError(f'The areas come with a field that GazeWake does not know ("{_shown(extra[0])}").')
    if "version" in obj and not (type(obj["version"]) is int and obj["version"] == VERSION):
        raise ValueError("The areas come with a version number that GazeWake does not know.")
    if "revision" in obj and obj["revision"] is not None and not (type(obj["revision"]) is int and obj["revision"] >= 0):
        raise ValueError("The revision must be a whole number or null.")
    if "scene_px" not in obj:
        raise ValueError("The size of the picture the areas were drawn on is missing.")
    if expected is not None:
        width, height = check_scene(obj["scene_px"], expected)
    else:
        own = _scene_pair(obj["scene_px"])
        if own is None:
            raise ValueError(SCENE_FORM)
        width, height = own
    if "areas" not in obj:
        raise ValueError("The list of areas is missing.")
    areas = obj["areas"]
    if not isinstance(areas, list):
        raise ValueError("The areas must come as a list.")
    if len(areas) > MAX_AREAS:
        raise ValueError(f"There are {len(areas)} areas; GazeWake keeps at most {MAX_AREAS} per recording.")
    clean_areas: list[dict] = []
    sizes: list[tuple[int, object, int]] = []
    ids: dict[str, tuple[int, str]] = {}
    total_points = 0
    for n, area in enumerate(areas, 1):
        if not isinstance(area, dict):
            raise ValueError(f"Area number {n} is not an object.")
        label = _clean_label(n, area.get("label"))
        who = _who(n, label)
        unknown = [k for k in area if k not in AREA_FIELDS]
        if unknown:
            raise ValueError(f'The {who} has a field that GazeWake does not know ("{_shown(unknown[0])}").')
        aid = area.get("id")
        if not (isinstance(aid, str) and ID_RE.fullmatch(aid)):
            raise ValueError(f"The {who} has no valid id (it must be 4 to 12 lowercase letters or digits).")
        if aid in ids:
            raise ValueError(f"The {who} has the same id as the {_who(*ids[aid])}.")
        ids[aid] = (n, label)
        keyframes = area.get("keyframes")
        if not isinstance(keyframes, list):
            raise ValueError(f"The {who} needs a list of keyframes.")
        if not keyframes:
            raise ValueError(f"The {who} has no keyframes; it needs at least one.")
        clean_kfs: list[dict] = []
        previous = None
        count = None
        points_here = 0
        for k, kf in enumerate(keyframes, 1):
            if not isinstance(kf, dict):
                raise ValueError(f"In the {who}, keyframe number {k} is not an object.")
            unknown = [f for f in kf if f not in KEYFRAME_FIELDS]
            if unknown:
                raise ValueError(f'In the {who}, keyframe number {k} has a field that GazeWake does not know ("{_shown(unknown[0])}").')
            t = _finite(kf.get("t_ms")) if _is_number(kf.get("t_ms")) else None
            t = None if t is None else round(t, 3) + 0.0
            if t is None or abs(t) > MAX_T_MS:
                raise ValueError(f"In the {who}, keyframe number {k} has no usable time (it must be a number of milliseconds).")
            at = f"{t / 1000:.3f} s"
            if previous is not None and t <= previous:
                raise ValueError(f"In the {who}, the keyframe at {at} is not later than the one before it; keyframe times must increase.")
            gap = kf.get("gap_after", False)
            if not isinstance(gap, bool):
                raise ValueError(f'In the {who}, the keyframe at {at} must say true or false for "gap_after".')
            pts = kf.get("points")
            if not isinstance(pts, (list, tuple)):
                raise ValueError(f"In the {who}, the corners of the shape at {at} must come as a list.")
            if not MIN_POINTS <= len(pts) <= MAX_POINTS:
                raise ValueError(f"In the {who}, the shape at {at} has {len(pts)} corners; it needs {MIN_POINTS} to {MAX_POINTS}.")
            if count is not None and len(pts) != count:
                raise ValueError(f"In the {who}, the shape at {at} has {len(pts)} corners but the first shape has {count}; "
                                 "all shapes of one area need the same number of corners.")
            count = len(pts)
            points_here += count
            total_points += count
            if total_points * MIN_POINT_BYTES > MAX_BYTES:               # certainly over the limit: do not look at the rest of a huge document
                raise _too_large(sizes + [(n, label, points_here)])
            row = []
            for p in pts:
                if not (isinstance(p, (list, tuple)) and len(p) == 2 and _is_number(p[0]) and _is_number(p[1])):
                    raise ValueError(f"In the {who}, a corner of the shape at {at} is not a pair of numbers (x and y).")
                x, y = _finite(p[0]), _finite(p[1])
                if x is None or y is None:
                    raise ValueError(f"In the {who}, a corner of the shape at {at} is not a usable number.")
                x, y = round(x, 1) + 0.0, round(y, 1) + 0.0               # + 0.0: -0.0 becomes 0.0
                if not (-width <= x <= 2 * width and -height <= y <= 2 * height):
                    raise ValueError(f"In the {who}, a corner of the shape at {at} is too far outside the picture "
                                     f"(x may range from {-width} to {2 * width} and y from {-height} to {2 * height}).")
                row.append([x, y])
            clean_kfs.append({"t_ms": t, "gap_after": gap, "points": row})
            previous = t
        clean_kfs[-1]["gap_after"] = False                                  # nothing follows the last keyframe, so there is no gap to mark: stored (and read) as false
        clean_areas.append({"id": aid, "label": label, "keyframes": clean_kfs})
        sizes.append((n, label, points_here))
    document = {"version": VERSION, "scene_px": [width, height], "areas": clean_areas}
    if len(compact_json(document)) > MAX_BYTES:
        raise _too_large(sizes)
    return document


def _clean_label(n: int, label) -> str:
    if not isinstance(label, str):
        raise ValueError(f"Area number {n} has no label (the label must be text of at most {MAX_LABEL_CHARS} characters).")
    if len(label) > MAX_LABEL_CHARS:
        raise ValueError(f'The area "{_shown(label)}" has a label of {len(label)} characters; the most GazeWake accepts is {MAX_LABEL_CHARS}.')
    if LABEL_BAD_RE.search(label):
        raise ValueError(f'The area "{_shown(label)}" has a label with a control character (or one that changes the direction of the text), which is not allowed.')
    try:
        label.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f'The area "{_shown(label)}" has a label with a character that cannot be saved.') from None
    return label if _visible(label) else ""                                  # spaces only, or only zero-width characters: no name at all


# ------------------------------------------------------------------------------------------------ the store
def _plain_folder_error(e: StoreError) -> StoreError:
    """The refusal of a folder, without the folder: the sentence for a network folder quotes the path that was given."""
    lines = str(e).split("\n")
    first = lines[0].split(": ")[0] if " is on a network: " in lines[0] else lines[0]
    return StoreError(" ".join([first if first.endswith(".") else first + "."] + lines[1:]))


class AoiStore:
    def __init__(self, folder: str | os.PathLike, key: str):
        if not (isinstance(key, str) and KEY_RE.fullmatch(key)):
            raise ValueError("The store key must be 16 lowercase hex characters.")
        try:
            self.folder = check_folder(folder)
        except StoreError as e:
            raise _plain_folder_error(e) from None
        self.key = key
        self.path = self.folder / f"aoi_{key}.json"
        self.revision = 0
        self.load_note: str | None = None                   # set when a damaged file was set aside: plain words for the user
        self._scene: tuple[int, int] | None = None          # the picture size of the saved areas; None = nothing saved yet
        self._areas_json = "[]"                             # the areas, compact JSON: every answer is a fresh copy made from it (the data is nested)
        self._stamp = b""                                   # fingerprint of the file as this store last read or wrote it
        self._lock = threading.Lock()
        with self._lock:
            self._sync()

    # ---- reading
    def document(self, scene_px=None) -> dict:
        """{"version": 1, "revision": n, "scene_px": [W, H], "areas": [...]} of what is in the file now (revision and areas from the same moment), as a fresh
        copy the caller may change. Without a file: revision 0, no areas, and `scene_px` = the argument ([W, H]) or None. A file that was saved for a picture
        of another size keeps its own `scene_px`: compare it with the recording's (check_scene). Never writes anything, not even a folder."""
        with self._lock:
            self._sync_quietly()
            scene = self._scene or _scene_pair(scene_px)
            return {"version": VERSION, "revision": self.revision, "scene_px": list(scene) if scene else None, "areas": json.loads(self._areas_json)}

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
        """The bytes of the file (at most MAX_FILE_BYTES + 1 of them), or None if there is none. A virus scanner or a sync program may hold it for a moment:
        a few short retries."""
        for attempt in range(4):
            try:
                with open(self.path, "rb") as f:
                    return f.read(MAX_FILE_BYTES + 1)
            except FileNotFoundError:
                return None
            except PermissionError:
                if attempt < 3:
                    time.sleep(0.03 * (attempt + 1))
                    continue
            except OSError:
                pass
            break
        raise StoreError("The saved areas for this recording cannot be read (no permission, or the file is in use).")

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
        self.revision, self._scene, self._areas_json = parsed
        self._stamp = stamp
        return True

    @staticmethod
    def _parse(raw: bytes) -> tuple[int, tuple[int, int], str] | None:
        """(revision, picture size, areas as compact JSON) of a file, or None when it is not a valid areas file."""
        if len(raw) > MAX_FILE_BYTES:
            return None
        try:
            doc = loads_strict(raw.decode("utf-8-sig"))
            rev = doc.get("revision") if isinstance(doc, dict) else None
            if not (isinstance(doc, dict) and type(doc.get("version")) is int and doc["version"] == VERSION and type(rev) is int and rev >= 0):
                raise ValueError("unexpected content")
            clean = _clean(doc, None)
            return rev, (clean["scene_px"][0], clean["scene_px"][1]), compact_text(clean["areas"])
        except (ValueError, RecursionError):                  # UnicodeDecodeError is a ValueError; so is JSONDecodeError
            return None

    def _set_aside(self) -> None:
        bad = self.path.with_name(self.path.name + ".bad")
        n = 1
        while bad.exists():
            n += 1
            bad = self.path.with_name(f"{self.path.name}.bad{n}")
        try:
            _replace(str(self.path), bad)                       # (retries a few times: a virus scanner or a sync program may still hold the file it has just read)
        except OSError:
            raise StoreError("The saved areas for this recording are damaged and could not be set aside.") from None
        held = self.revision > 0 or self._scene is not None
        self.load_note = ("The saved areas for this recording could not be read, so " + ("the areas from before are kept. " if held else "the list starts empty. ")
                          + "The damaged file was kept in the annotations folder with the ending .bad.")

    # ---- writing
    def replace(self, document, expected_revision: int | None, scene_px) -> int:
        """Save `document` (see validate_document) as the new areas. `scene_px` = the recording's picture size (W, H). `expected_revision` is what the
        caller last saw (None = overwrite without checking the revision, but the new revision still builds on the newest one). Raises ValueError (invalid
        document, a plain sentence; SceneMismatch and TooLarge are ValueErrors too), Conflict (somebody saved in between, in this window or in another one:
        the caller's view is out of date; `.revision` is the current one) or StoreError (disk problem). Nothing is written when it raises. Returns the new
        revision."""
        if expected_revision is not None and type(expected_revision) is not int:
            raise ValueError("The revision must be a whole number or null.")
        clean = validate_document(document, scene_px)
        areas_json = compact_text(clean["areas"])
        with self._lock:
            changed = self._sync()                          # the file first: it is the truth, memory only a copy of it
            if expected_revision is not None and (changed or expected_revision != self.revision):
                raise Conflict(self.revision)
            new = self.revision + 1
            data = compact_json({"version": VERSION, "revision": new, "scene_px": clean["scene_px"], "areas": clean["areas"]})
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                AnnotationStore._remove_stale_temp_files(self)       # (only needs .folder and .path: the same housekeeping as for the annotations)
                atomic_write(self.path, data)
            except OSError:
                raise StoreError("GazeWake could not save the areas (the folder may be read-only, full, or on a drive that was disconnected).") from None
            self.revision, self._scene, self._areas_json, self._stamp = new, (clean["scene_px"][0], clean["scene_px"][1]), areas_json, _stamp_of(data)
            return new


# ------------------------------------------------------------------------------------------------ one store per file in this program
_STORES: dict[tuple[str, str], AoiStore] = {}
_STORES_LOCK = threading.Lock()


def shared_store(folder: str | os.PathLike, key: str) -> AoiStore:
    """The one AoiStore of this program for the file (folder, key): two library entries that are copies of one export share the key, so they share the
    store, its revision and its lock."""
    where = (os.path.normcase(os.path.abspath(folder)), key)
    with _STORES_LOCK:
        store = _STORES.get(where)
        if store is None:
            store = _STORES[where] = AoiStore(folder, key)
        return store
