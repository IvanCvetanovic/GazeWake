"""The routes of the areas of interest (docs/FEATURES_SPEC.md, AOI). Importing this module registers them (see routes.py) and tells the page that the "aoi"
feature exists. The arithmetic is in gazewake/aoi.py (pure), the saved file in gazewake/aoi_store.py; this module only reads the request, keeps three small
caches and writes the answer.

    GET api/rec/<rid>/aoi                                      the saved areas
    PUT api/rec/<rid>/aoi   {"revision": n|null, "scene_px": [W, H], "areas": [...]}    save them (the whole list; the answer is the same as the GET)
    GET api/rec/<rid>/aoi/metrics?t0=<ms>&t1=<ms>              the numbers of every area for one stretch
    GET api/rec/<rid>/aoi/heatmap?aoi=<id>&t0=&t1=&bins=32x24 where the gaze points inside ONE area fell on the camera picture (picture frame only)
    GET api/rec/<rid>/export/aoi.csv                           one row per stretch and area

GET aoi -> {"version": 1, "revision": n, "scene_px": [W, H], "limits": {"areas", "points_min", "points_max", "bytes", "label_chars"}, "areas": [...], "notes": [...]}
    `scene_px` is the size of the recording's picture (the areas are in its pixels). `notes` holds the plain sentence about a damaged file that was set aside. Areas
    that were drawn on a picture of another size cannot be used: they are not served (areas: []) and a note says so. Reading builds nothing heavy and writes nothing.
PUT aoi -> the same answer. 400 {"error", "code"} for a rule that is broken (code "invalid_areas", "scene_mismatch", "too_large", "bad_revision" or "bad_request"; the
    sentence names the area by its label); 409 {"error", "revision", "code": "conflict"} when the areas were saved somewhere else in between (the page loads them
    again); 500 when the disk refuses. A write route reads its body FIRST (Origin, content type and the 1 MB limit are checked by req.json()).
GET aoi/metrics -> {"window": {"t0_ms", "t1_ms", "duration_s", "start_local", "end_local"}, "scene_px", "gaze": {"samples", "valid"}, "fixations_in_window",
    "areas": [{"id", "label", "source", "keyframes"} + aoi.AREA_FIELDS], "notes": [...], "how": {...}, "definitions": {...}}.
    t0 and t1 are milliseconds since the recording start (the clock of the video and the gaze); missing ones are the counted walk, else the whole recording (the
    rule of api_metrics, written out again on purpose: the files do not depend on each other); a stretch that reaches outside the recording is cut to it (the
    answer says so); an end that is not after the start is a 400. `notes` start with the sentence about the walk (only when the default stretch was used and
    the walk is not counted as a whole), then the engine's sentences, then two standing sentences that are always there: BLINK_NOTE and CAVEAT_NOTE. `how` and
    `definitions` are the engine's one-line explanations (aoi.HOW_COMPUTED, aoi.DEFINITIONS), so that the page and the files say the same.
GET aoi/heatmap -> {"aoi": {"id", "label"}, "frame": "picture", "width_px", "height_px", "bins": [nx, ny], "n", "samples_total", "max", "counts", "fixations",
    "skipped": 0, "note"}: the keys of the gaze map (metrics.gaze_density), for the gaze points inside the area. An area id that does not exist is a 400 with code
    "unknown_area" (never 404: the page reads a 404 as "this window was closed or restarted").

Refusals. Every refusal is a plain sentence with a short "code" (docs/INTERFACES.md, Status codes of refusals): 400 for a request that is wrong as it stands (also a
stretch that needs more work than aoi.MAX_PRESENCE_SAMPLES, code "too_much_work"), 409 for the clash. An unknown recording is the ordinary 404.

aoi.csv (UTF-8 with a byte-order mark, CRLF line ends, standard quoting; numbers with a point, an empty cell = no data; a TEXT cell that starts with = + - @ or a
tab / carriage return gets a leading apostrophe against spreadsheet formulas, a number is never changed). One row per STRETCH and AREA. The stretches are those of
segments.csv (metrics.segment_windows: the whole recording, the walk, every annotation) and the FIRST ELEVEN COLUMNS ARE THOSE OF segments.csv, cell for cell
(segment_id, segment, kind, lane, note, start_video_s, end_video_s, start_local, end_local, duration_s, window_note); then GazeWake's own names:

  area_number                position of the area in the list (1 = the first)
  area_label                 the label ("(no label)" when it has none or when it holds nothing a person can see)
  present_s, valid_samples_present, hit_samples, share_of_view_in_area, gaze_share_fraction, dwell_ms, fixations_while_present, total_fixations, total_fixation_duration_ms,
  average_fixation_duration_ms, time_to_first_fixation_ms, ttff_zero_ms, visits, revisits       (aoi.AREA_FIELDS, defined in aoi.DEFINITIONS)
  row_note                   empty, or ONE plain sentence. Either it says why the numbers of the row are left empty (the stretch needs more work than allowed), or it says
                             why the zeros of a row with numbers must not be read as "the gaze point never came near the area" (aoi.area_note: the area is not in
                             view in the stretch, is defined at one moment only, or is in view while no counted gaze sample falls into that time)

The names are not Pupil Cloud's, because several definitions differ (aoi.CLOUD_NAMES and the documentation map them). So that the file is not mistaken for a Cloud
aoi_metrics.csv when it travels on its own, a file WITH areas ends with a block of definitions: ONE blank row, then rows of two cells (a name, a sentence) that
define the columns above (the lines of aoi.DEFINITIONS and COLUMN_HELP), say that the file is not a Cloud export, and repeat the standing sentences of the metrics
route (aoi.BLINK_NOTE and CAVEAT_NOTE). A program that reads the file as a table stops at the first blank row; the first eleven columns of every row of the table
are still those of segments.csv. A recording without areas gives a header only (no block).
A stretch is counted as a whole for all areas, like the metrics route: when the work for it (aoi.work_estimate) is over aoi.MAX_PRESENCE_SAMPLES the rows of that
stretch have empty numbers and the sentence in row_note; the same happens to the rest of the file once the work of all stretches together passes CSV_WORK_FACTOR times
that limit (so a recording with thousands of marks cannot keep the program busy for minutes). Both decisions use the estimate only, never the time or the cache, so the
same file is written on every request. A recording without a walk has the same row it has in segments.csv (empty times, the "no walk" sentence in window_note).

Caches (all in this process, none on disk). The valid-sample index (aoi.build_index, about a second for a two-hour recording) is built once per session, single-flight
under a lock, and kept with the session. The compiled areas are kept for the last few saved versions. The results of the metrics and heat-map routes are kept in a
small least-recently-used cache, keyed by the session, the store key, the revision (with a fingerprint of the areas) and the stretch, bounded by entries and by bytes.
The key has nothing from the Alignment tab: gaze and fixations are on the eye tracker's own clock, so a time shift cannot change a number; the walk sentence is added
to a copy of the answer, never to the cache.

Imported surfaces (stage 4, DORMANT; the rules are in gazewake/aoi_surface.py). If a folder `surfaces` with a csv file in it lies next to the recording's zip, and only
then, two things appear and nothing else changes:
    GET api/rec/<rid>/aoi gains one more key, "imported": {"surfaces": [{"id", "label", "source": "imported", "tables": ["gaze", "fixations"]}], "notes": [...]},
        which tells the page that the next route has something to show (the answer has no such key without the folder, byte for byte as before).
    GET api/rec/<rid>/aoi/imported?t0=&t1=  ->  {"version": 1, "window", "gaze", "fixations_in_window", "surfaces": [{"id", "label", "source": "imported", "tables",
        <aoi_surface.FIELDS>, "files": {"gaze": {counts}, "fixations": {counts}}}], "parameters": {"tolerance_ms", "presence_gap_ms", "hit_range", "coverage_note_below"}, "notes": [...],
        "how", "definitions"}. The stretch is chosen as in the metrics route. The numbers are made by the engine of aoi.py for one area per surface (source "imported"); they
        are NEVER mixed into "areas" of the other routes, and they are not in aoi.csv. Without the folder this route answers 412 {"error", "code": "nothing_to_show"}.
Reading the tables is done once per state of the folder and recording and kept in this process (nothing on disk): measured on the dev PC with made-up tables, two hours at 200 Hz
take about 4 s in the thread of the first request (aoi_surface.py has the numbers). The route only reads the folder: it never creates or changes anything there.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import io
import itertools
import json
import threading
from dataclasses import dataclass

from . import aoi, aoi_store, aoi_surface, metrics, routes
from .aoi_store import Conflict, StoreError
from .neon import NeonError
from .routes import HttpError, Request, Response, route

routes.feature("aoi")

RID = r"(?P<rid>[0-9a-f]{16})"
LIMIT_MS = 1e10                                    # about 115 days: more than any recording (the annotation store and api_metrics use the same bound)
FILE_NAME = "gazewake_aoi.csv"
CSV_WORK_FACTOR = 3                                # the whole file may do this many times aoi.MAX_PRESENCE_SAMPLES of work (the estimate of aoi.work_estimate)
CACHE_ENTRIES = 48
CACHE_BYTES = 8_000_000
AREAS_CACHE_ENTRIES = 6

# the first eleven columns are written out on purpose (tests/contract_aoi.py pins them against segments.csv, which has its own list)
SEGMENT_COLUMNS = ["segment_id", "segment", "kind", "lane", "note", "start_video_s", "end_video_s", "start_local", "end_local", "duration_s", "window_note"]
AREA_COLUMNS = ["area_number", "area_label", *aoi.AREA_FIELDS, "row_note"]

CAVEAT_NOTE = ("These numbers rest on a match between the gaze position and the camera picture that has not yet been checked on real recordings, "
               "so they may be off by some distance.")
CONFLICT_TEXT = "The areas were changed somewhere else. They have been loaded again; please make your change once more."
BUDGET_TEXT = ("The numbers of this stretch were left out because the file would take too long to work out. "
               "Choose fewer areas or fewer marks, or ask for one stretch at a time in the Areas tab.")
NO_AREA_TEXT = "GazeWake has no area with that name; please reload the page."
NOT_CLOUD_TEXT = ("GazeWake's own columns: several names and definitions differ from the aoi_metrics.csv of Pupil Cloud (the zero of the time to first fixation, "
                  "the tested middle of a fixation, the capped weight of a gaze sample), so the two files should not be compared column by column.")
SEGMENT_HELP = ("The same eleven columns, in the same order, as the file gazewake_segments.csv: they describe the stretch of the recording that the row counts "
                "(segment_id to window_note).")
COLUMN_HELP = {
    "area_number": "Position of the area in the list of areas (1 = the first).",
    "area_label": "The label of the area, or (no label) when it has none.",
    "row_note": ("Empty, or one sentence: why the numbers of the row are left empty, or why zeros in the row are not to be read as the gaze point never coming near "
                 "the area (it may not be in view, or is defined at one moment only)."),
}
BLOCK_TITLE = "About these columns"


def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    """The one way to refuse: a plain sentence and a short code (and `more` fields, such as the revision of a 409)."""
    return HttpError(status, text, fields={"code": code, **more})


# ---------------------------------------------------------------------------------------------------------------------------------
# small writers (the same rules as api_metrics.py, written out again so that the files do not depend on each other; tests pin them against segments.csv)
# ---------------------------------------------------------------------------------------------------------------------------------
def _cell(text: str) -> str:
    """A spreadsheet reads a text cell that starts with = + - @ (or a tab / carriage return) as a formula; a leading apostrophe keeps it text."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _number(x) -> str:
    """A number as plain text with a point and at most six decimals; no data (None) is an empty cell."""
    if x is None:
        return ""
    if isinstance(x, int):
        return str(x)
    if not x - x == 0.0:                                     # NaN or infinity: no data (the engine never returns one; a file must not hold the text 'inf')
        return ""
    text = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _seconds(ms) -> str:
    return "" if ms is None else f"{ms / 1000.0:.3f}"


def _query_number(req: Request, key: str, default: float) -> float:
    try:
        return req.num(key, default, -LIMIT_MS, LIMIT_MS)
    except HttpError as e:                                   # the sentence of req.num, with a code
        raise _refuse(400, e.message or "The value must be a number.", "bad_value") from None


def _stretch(req: Request, session) -> tuple[float, float, str | None]:
    """(start, end, the sentence about the walk or None): a missing t0 / t1 is the matching end of the default stretch (metrics.default_window: the counted walk, else
    the whole recording); the sentence (metrics.walk_note) is given only when such a default was used, and only if the walk is not counted as a whole. The end
    must come after the start (400 otherwise); a stretch outside the recording is allowed and is cut by the engine."""
    first, last = metrics.default_window(session)
    defaulted = req.query.get("t0") in (None, "") or req.query.get("t1") in (None, "")
    t0, t1 = _query_number(req, "t0", first), _query_number(req, "t1", last)
    try:
        aoi.clip_window(metrics.recording_ms(session), t0, t1)
    except ValueError as e:
        raise _refuse(400, str(e), "bad_stretch") from None
    return t0, t1, metrics.walk_note(session) if defaulted else None


def _bins(req: Request) -> tuple[int, int]:
    raw = req.query.get("bins")
    if raw is None or raw == "":
        return 32, 24
    parts = raw.lower().split("x")
    lo, hi = metrics.BINS_MIN, metrics.BINS_MAX
    if len(parts) == 2 and all(p.isascii() and p.isdigit() and 1 <= len(p) <= 3 for p in parts) and all(lo <= int(p) <= hi for p in parts):
        return int(parts[0]), int(parts[1])
    raise _refuse(400, f"The grid must be written like 32x24, with {lo} to {hi} cells in each direction.", "bad_grid")


# ---------------------------------------------------------------------------------------------------------------------------------
# the recording: its picture size, its valid-sample index
# ---------------------------------------------------------------------------------------------------------------------------------
def _scene(session) -> tuple[int, int]:
    """The size of the recording's camera picture (W, H): the one the gaze samples are in. Does not build the index."""
    try:
        g = session.neon.gaze()
        return int(g.width_px), int(g.height_px)
    except (NeonError, AttributeError, TypeError, ValueError):
        raise _refuse(500, "GazeWake could not read the size of this recording's picture.", "no_picture") from None


class _State:
    """What this module keeps with a session: the index (built once) and a number that tells this session's cache entries from another's."""
    _numbers = itertools.count(1)

    def __init__(self):
        self.lock = threading.Lock()
        self.index = None
        self.number = next(self._numbers)


_STATE_LOCK = threading.Lock()
_STATE_ATTRIBUTE = "_aoi_state"


def _state(session) -> _State:
    with _STATE_LOCK:
        state = getattr(session, _STATE_ATTRIBUTE, None)
        if state is None:
            state = _State()
            setattr(session, _STATE_ATTRIBUTE, state)
        return state


def _index(session) -> aoi.ValidIndex:
    """The session's valid-sample index. Built by the first request that needs it while the others wait for it (single-flight); a build that fails is not kept."""
    state = _state(session)
    index = state.index
    if index is None:
        with state.lock:
            if state.index is None:
                try:
                    state.index = aoi.build_index(session)
                except NeonError as e:
                    raise HttpError(500, str(e), fields={"code": "no_gaze"}) from None
            index = state.index
    return index


# ---------------------------------------------------------------------------------------------------------------------------------
# the saved areas: reading, the compiled copy
# ---------------------------------------------------------------------------------------------------------------------------------
def _store(req: Request) -> aoi_store.AoiStore:
    """The store of this recording: next to its annotations, under the same key."""
    notes = req.store()
    try:
        return aoi_store.shared_store(notes.folder, notes.key)
    except StoreError as e:
        raise HttpError(500, str(e), fields={"code": "not_readable"}) from None


def _mismatch_text(drawn, scene) -> str:
    return (f"The saved areas were drawn on a picture of {drawn[0]} x {drawn[1]} pixels, but this recording's picture is {scene[0]} x {scene[1]} pixels, "
            "so they are not shown or counted. Draw them again to replace them.")


def _answer(store: aoi_store.AoiStore, scene: tuple[int, int]) -> dict:
    """The JSON of GET and PUT: revision and areas come from one read of the store."""
    doc = store.document(scene)
    notes = [store.load_note] if store.load_note else []
    areas = doc["areas"]
    drawn = doc["scene_px"]
    if drawn is not None and tuple(drawn) != scene:
        notes.append(_mismatch_text(drawn, scene))
        areas = []
    return {"version": 1, "revision": doc["revision"], "scene_px": list(scene), "limits": aoi_store.limits(), "areas": areas, "notes": notes}


@dataclass(frozen=True)
class _Saved:
    """The saved areas as the engine needs them: compiled, with the numbers that name this version."""
    key: str
    revision: int
    fingerprint: str
    areas: tuple


_AREAS_CACHE: "collections.OrderedDict[tuple, tuple]" = collections.OrderedDict()
_AREAS_LOCK = threading.Lock()


def _saved(req: Request, session) -> _Saved:
    """The compiled areas of the saved document (a 400 with code "scene_mismatch" when they were drawn on another picture size, "invalid_areas" when the engine
    cannot use them). The compiled copy is kept per (store key, revision, fingerprint of the areas): the revision names the version, the fingerprint of the areas
    makes sure that a file replaced by hand under the same number is not mistaken for the old one."""
    scene = _scene(session)
    store = _store(req)
    doc = store.document(scene)
    drawn = doc["scene_px"]
    if drawn is not None and tuple(drawn) != scene:
        raise _refuse(400, _mismatch_text(drawn, scene), "scene_mismatch")
    fingerprint = hashlib.blake2b(json.dumps(doc["areas"], separators=(",", ":")).encode("utf-8"), digest_size=8).hexdigest()
    cache_key = (store.key, doc["revision"], fingerprint)
    with _AREAS_LOCK:
        compiled = _AREAS_CACHE.get(cache_key)
        if compiled is not None:
            _AREAS_CACHE.move_to_end(cache_key)
    if compiled is None:
        try:
            compiled = aoi.compile_areas(doc["areas"])
        except ValueError as e:
            raise _refuse(400, str(e), "invalid_areas") from None
        with _AREAS_LOCK:
            _AREAS_CACHE[cache_key] = compiled
            while len(_AREAS_CACHE) > AREAS_CACHE_ENTRIES:
                _AREAS_CACHE.popitem(last=False)
    return _Saved(store.key, doc["revision"], fingerprint, compiled)


# ---------------------------------------------------------------------------------------------------------------------------------
# the result cache
# ---------------------------------------------------------------------------------------------------------------------------------
class _ResultCache:
    """Least recently used, bounded by the number of entries and by the bytes of the answers (as compact JSON). Values are never changed after they are put in."""

    def __init__(self, entries: int, size: int):
        self.entries, self.size = entries, size
        self._items: "collections.OrderedDict[tuple, tuple[dict, int]]" = collections.OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            hit = self._items.get(key)
            if hit is None:
                return None
            self._items.move_to_end(key)
            return hit[0]

    def put(self, key, value: dict) -> None:
        weight = len(json.dumps(value, separators=(",", ":")))
        if weight > self.size:
            return                                          # one answer bigger than the whole cache is not kept
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self._bytes -= old[1]
            self._items[key] = (value, weight)
            self._bytes += weight
            while len(self._items) > self.entries or self._bytes > self.size:
                _, (_, w) = self._items.popitem(last=False)
                self._bytes -= w

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    def __len__(self) -> int:
        return len(self._items)


RESULTS = _ResultCache(CACHE_ENTRIES, CACHE_BYTES)


def _numbers(session, saved: _Saved, t0: float, t1: float) -> dict:
    """The engine's answer for the stretch, from the cache when the same version of the areas was asked the same before."""
    key = ("metrics", _state(session).number, saved.key, saved.revision, saved.fingerprint, t0, t1)
    hit = RESULTS.get(key)
    if hit is not None:
        return hit
    index = _index(session)
    try:
        result = aoi.compute(session, saved.areas, t0, t1, index)
    except aoi.TooMuchWork as e:
        raise _refuse(400, str(e), "too_much_work") from None
    except ValueError as e:
        raise _refuse(400, str(e), "bad_stretch") from None
    except NeonError as e:
        raise HttpError(500, str(e), fields={"code": "no_gaze"}) from None
    RESULTS.put(key, result)
    return result


# ---------------------------------------------------------------------------------------------------------------------------------
# GET / PUT aoi
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/rec/" + RID + r"/aoi")
def get_aoi(req: Request) -> Response:
    session = req.session()
    out = _answer(_store(req), _scene(session))
    extra = _imported_summary(req, session)                  # None unless the folder `surfaces` (with a csv file) lies next to the zip: then the answer is exactly as before
    if extra is not None:
        out["imported"] = extra
    return Response.json(out)


@route("PUT", r"api/rec/" + RID + r"/aoi")
def put_aoi(req: Request) -> Response:
    body = req.json()                                        # FIRST: this call checks the Origin, the content type and the size
    session = req.session()
    if not (isinstance(body, dict) and "revision" in body and "scene_px" in body and "areas" in body):
        raise _refuse(400, "The request needs a 'revision' (a number or null), the 'scene_px' (the size of the picture) and the list of 'areas'.", "bad_request")
    revision = body["revision"]
    if revision is not None and (type(revision) is not int or revision < 0):
        raise _refuse(400, "The revision must be a whole number or null.", "bad_revision")
    scene = _scene(session)
    store = _store(req)
    try:
        store.replace(body, revision, scene)
    except Conflict as c:                                    # the page asks again and finds the newest areas
        raise _refuse(409, CONFLICT_TEXT, "conflict", revision=c.revision) from None
    except ValueError as e:                                  # a rule broken: the sentence names the area; SceneMismatch and TooLarge are told apart by the code
        raise _refuse(400, str(e), aoi_store.error_code(e)) from None
    except StoreError as e:
        raise _refuse(500, str(e), "not_saved") from None
    return Response.json(_answer(store, scene))


# ---------------------------------------------------------------------------------------------------------------------------------
# GET aoi/metrics, GET aoi/heatmap
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/rec/" + RID + r"/aoi/metrics")
def metrics_route(req: Request) -> Response:
    session = req.session()
    t0, t1, walk_note = _stretch(req, session)
    result = _numbers(session, _saved(req, session), t0, t1)
    notes = ([walk_note] if walk_note else []) + result["notes"] + [aoi.BLINK_NOTE, CAVEAT_NOTE]
    out = dict(result)                                       # a copy: the cached answer is never changed
    out["notes"] = list(dict.fromkeys(notes))
    out["how"] = dict(aoi.HOW_COMPUTED)
    out["definitions"] = dict(aoi.DEFINITIONS)
    return Response.json(out)


@route("GET", r"api/rec/" + RID + r"/aoi/heatmap")
def heatmap_route(req: Request) -> Response:
    session = req.session()
    wanted = req.query.get("aoi")
    t0, t1, walk_note = _stretch(req, session)
    bins = _bins(req)
    if not wanted:
        raise _refuse(400, "Say which area to show: the request needs the 'aoi' value of one area.", "unknown_area")
    saved = _saved(req, session)
    area = next((a for a in saved.areas if a.id == wanted), None)
    if area is None:
        raise _refuse(400, NO_AREA_TEXT, "unknown_area")
    key = ("heat", _state(session).number, saved.key, saved.revision, saved.fingerprint, area.id, bins, t0, t1)
    result = RESULTS.get(key)
    if result is None:
        index = _index(session)
        try:
            raw = aoi.heat_map(session, area, t0, t1, bins, index)
        except aoi.TooMuchWork as e:
            raise _refuse(400, str(e), "too_much_work") from None
        except ValueError as e:
            raise _refuse(400, str(e), "bad_stretch") from None
        except NeonError as e:
            raise HttpError(500, str(e), fields={"code": "no_gaze"}) from None
        result = {"aoi": {"id": area.id, "label": area.label}, "frame": "picture", "width_px": raw["width_px"], "height_px": raw["height_px"], "bins": raw["bins"],
                  "n": raw["n"], "samples_total": raw["samples_total"], "max": raw["max"], "counts": raw["counts"], "fixations": raw["fixations"], "skipped": 0,
                  "note": raw["note"]}
        RESULTS.put(key, result)
    out = dict(result)
    if walk_note:
        out["note"] = walk_note + " " + result["note"]
    return Response.json(out)


# ---------------------------------------------------------------------------------------------------------------------------------
# aoi.csv
# ---------------------------------------------------------------------------------------------------------------------------------
def _stretch_cells(session, seg: metrics.SegmentWindow, duration_ms: float) -> list[str]:
    """The first eleven cells of every row of a stretch: the same cells segments.csv writes for it (its five time cells come from the stretch cut to the recording)."""
    head = [_cell(seg.segment_id), _cell(seg.label), seg.kind, _cell(seg.lane), _cell(seg.note)]
    if seg.cut is None:                                      # no stretch to count (no walk, or an empty recording): the row says so
        return head + [""] * 5 + [_cell(seg.window_note)]
    win = aoi.clip_window(duration_ms, *seg.window)
    return head + [_seconds(win.t0), _seconds(win.t1), metrics.local_iso(session, win.t0) or "", metrics.local_iso(session, win.t1) or "",
                   _number(win.ms / 1000.0)] + [_cell(seg.window_note)]


def _area_row(number: int, area, numbers: dict | None, note: str) -> list[str]:
    cells = [str(number), _cell(aoi.display_name(area.label))]
    cells += [_number(numbers[f]) for f in aoi.AREA_FIELDS] if numbers else [""] * len(aoi.AREA_FIELDS)
    return cells + [_cell(note)]


def _rows(session, saved: _Saved, items: list[dict]) -> list[list[str]]:
    """The rows of aoi.csv without the header (see the module text for the rules)."""
    rows: list[list[str]] = []
    duration = metrics.recording_ms(session)
    limit = CSV_WORK_FACTOR * aoi.MAX_PRESENCE_SAMPLES
    spent = 0
    index = None
    for seg in metrics.segment_windows(session, items):
        head = _stretch_cells(session, seg, duration)
        if seg.cut is None:
            rows += [head + _area_row(n, a, None, "") for n, a in enumerate(saved.areas, 1)]
            continue
        if index is None:
            index = _index(session)
        work = aoi.work_estimate(index, saved.areas, *seg.window)
        sentence = aoi.refusal(index, saved.areas, *seg.window) if work > aoi.MAX_PRESENCE_SAMPLES else None
        if sentence is None and spent + work > limit:
            sentence = BUDGET_TEXT
        if sentence is not None:
            rows += [head + _area_row(n, a, None, sentence) for n, a in enumerate(saved.areas, 1)]
            continue
        spent += work
        try:
            result = _numbers(session, saved, *seg.window)
        except HttpError as e:                               # (cannot happen after the estimate; a stretch that cannot be counted is told in its rows, not as a failed file)
            if e.fields.get("code") != "too_much_work":
                raise
            rows += [head + _area_row(n, a, None, e.message or BUDGET_TEXT) for n, a in enumerate(saved.areas, 1)]
            continue
        outside = aoi.clip_window(duration, *seg.window).outside        # (a stretch outside the recording says so once, in window_note, as in the metrics route)
        rows += [head + _area_row(n, a, r, "" if outside else aoi.area_note(a, r["present_s"], r["valid_samples_present"]) or "")
                 for n, (a, r) in enumerate(zip(saved.areas, result["areas"]), 1)]
    return rows


def _definitions() -> list[list[str]]:
    """The block of definitions at the end of a file with areas (without the blank row that opens it): [name, sentence] rows."""
    block = [[BLOCK_TITLE, NOT_CLOUD_TEXT], ["segment_id to window_note", SEGMENT_HELP]]
    block += [[name, COLUMN_HELP.get(name) or aoi.DEFINITIONS[name]] for name in AREA_COLUMNS]
    return block + [["blinks", aoi.BLINK_NOTE], ["picture match", CAVEAT_NOTE]]


@route("GET", r"api/rec/" + RID + r"/export/aoi\.csv")
def csv_route(req: Request) -> Response:
    session = req.session()
    items = req.store().items()
    saved = _saved(req, session)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(SEGMENT_COLUMNS + AREA_COLUMNS)
    if saved.areas:
        try:
            writer.writerows(_rows(session, saved, items))
        except NeonError as e:
            raise HttpError(500, str(e), fields={"code": "no_gaze"}) from None
        writer.writerow([])                                  # one blank row, then the definitions (module text)
        writer.writerows([[_cell(c) for c in row] for row in _definitions()])
    return Response.csv("﻿" + out.getvalue(), FILE_NAME)


# ---------------------------------------------------------------------------------------------------------------------------------
# imported surfaces (stage 4, dormant; the module text and gazewake/aoi_surface.py)
# ---------------------------------------------------------------------------------------------------------------------------------
NOTHING_TEXT = "There is nothing to show here for this recording."
IMPORTED_CACHE_ENTRIES = 2


def _zip_path(req: Request, session) -> str | None:
    """The zip file of the recording: INTERNAL, only used to find the folder next to it; it never reaches an answer."""
    rid = req.params.get("rid")
    entry = next((e for e in req.entries if e.rid == rid), None)
    if entry is not None:
        return entry.zip_path
    return getattr(getattr(session, "video", None), "zip_path", None)


def _scan(req: Request, session) -> aoi_surface.Scan:
    return aoi_surface.scan(_zip_path(req, session))


def _imported_summary(req: Request, session) -> dict | None:
    """The small block of GET aoi: which surfaces there are and what was left out; None when the folder is not there (nothing is added to the answer then)."""
    try:
        scan = _scan(req, session)
    except Exception:                                        # noqa: BLE001 - whatever goes wrong with an import must never take the areas you draw down with it
        return None
    if not scan.visible:
        return None
    return {"surfaces": [{"id": s.id, "label": s.label, "source": "imported", "tables": list(s.tables)} for s in scan.surfaces], "notes": list(scan.notes)}


@dataclass(frozen=True)
class _ImportedSet:
    """The tables of the folder laid over one recording: the surfaces that could be used, and the sentences about those that could not."""
    joined: tuple
    notes: tuple


_IMPORTED: "collections.OrderedDict[tuple, _ImportedSet]" = collections.OrderedDict()
_IMPORTED_LOCK = threading.Lock()                            # held while the tables are read: a second request waits for the first and then finds the result


def _build_imported(session, scan: aoi_surface.Scan, index: aoi.ValidIndex) -> _ImportedSet:
    start_ns = session.neon.start_ns
    gaze_ns = None
    joined, notes = [], []
    for surface in scan.surfaces:
        tables = {}
        for kind, info in (("gaze", surface.gaze), ("fixations", surface.fixations)):
            if info is None:
                continue
            try:
                tables[kind] = aoi_surface.read_table(info)
            except aoi_surface.SurfaceError as e:
                notes.append(str(e))
            except Exception:                                # noqa: BLE001 - one table that fails in a way nobody planned for must not take the others (or the whole answer) down
                notes.append(aoi_surface.UNREADABLE_NOTE.format(name=info.name))
        if not tables:
            continue
        if gaze_ns is None and "gaze" in tables:
            gaze_ns = aoi_surface.gaze_offsets_ns(index)
        try:
            joined.append(aoi_surface.join(index, start_ns, surface, tables.get("gaze"), tables.get("fixations"), gaze_ns))
        except aoi_surface.SurfaceError as e:
            notes.append(str(e))
        except Exception:                                    # noqa: BLE001 - the same: this surface is left out with a sentence, the others stay
            notes.append(aoi_surface.UNREADABLE_SURFACE_NOTE.format(name=surface.label))
    return _ImportedSet(tuple(joined), tuple(dict.fromkeys(notes)))


def _imported_set(session, scan: aoi_surface.Scan) -> _ImportedSet:
    key = (_state(session).number, scan.fingerprint)
    with _IMPORTED_LOCK:
        hit = _IMPORTED.get(key)
        if hit is None:
            hit = _build_imported(session, scan, _index(session))
            _IMPORTED[key] = hit
            while len(_IMPORTED) > IMPORTED_CACHE_ENTRIES:
                _IMPORTED.popitem(last=False)
        else:
            _IMPORTED.move_to_end(key)
        return hit


@route("GET", r"api/rec/" + RID + r"/aoi/imported")
def imported_route(req: Request) -> Response:
    session = req.session()
    scan = _scan(req, session)
    if not scan.visible:
        raise _refuse(412, NOTHING_TEXT, "nothing_to_show")
    t0, t1, walk_note = _stretch(req, session)
    number = _state(session).number
    try:
        built = _imported_set(session, scan)
        index = _index(session)
        base = aoi.compute(session, [], t0, t1, index)       # the stretch itself: its window and the counts that do not depend on a surface
        blocks, notes = [], []
        for joined in built.joined:
            key = ("imported", number, scan.fingerprint, joined.id, t0, t1)
            result = RESULTS.get(key)
            if result is None:
                result = aoi_surface.numbers(session, joined, t0, t1)
                RESULTS.put(key, result)
            blocks.append(result["surface"])
            notes += result["notes"]
    except aoi.TooMuchWork as e:
        raise _refuse(400, str(e), "too_much_work") from None
    except ValueError as e:
        raise _refuse(400, str(e), "bad_stretch") from None
    except NeonError as e:
        raise HttpError(500, str(e), fields={"code": "no_gaze"}) from None
    sentences = ([walk_note] if walk_note else []) + base["notes"] + list(scan.notes) + list(built.notes) + notes
    sentences += [aoi_surface.NOT_COUNTED_NOTE, aoi_surface.MAPPING_NOTE, aoi_surface.MADE_UP_NOTE]
    return Response.json({"version": 1, "window": base["window"], "gaze": base["gaze"], "fixations_in_window": base["fixations_in_window"], "surfaces": blocks,
                          "parameters": {"tolerance_ms": aoi_surface.TOLERANCE_NS / 1e6, "presence_gap_ms": index.cap_ms, "hit_range": [0.0, 1.0],
                                         "coverage_note_below": aoi_surface.COVERAGE_NOTE_BELOW},
                          "notes": list(dict.fromkeys(sentences)), "how": dict(aoi_surface.HOW_COMPUTED), "definitions": dict(aoi_surface.DEFINITIONS)})
