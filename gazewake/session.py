"""Session: everything the viewer shows for ONE recording, assembled once and handed out as the JSON shapes of docs/INTERFACES.md section 2.

    s = Session.open(zip_path, db_path=..., gpx_path=..., tz="Europe/Vienna", label=..., signals=[csv paths], signals_tz=...)
    s.describe(), s.world_json(), s.tracks_json(), s.lanes_json(), s.route_json(), s.gaze_bin(), s.table_csv(annotations)
    s.set_offsets({"wristband": 12.0}) / s.offsets_s / s.alignment_revision / s.alignment_sources()      # the user's manual time shifts
    s.effective_tracks() / s.effective_route() / s.effective_walk()                                       # the data with those shifts applied
    s.add_tracks(tracks, source="face camera", note=...) / s.remove_tracks(ids_or_source)                 # tracks that come later (the optional face plug-in)

The eye-tracker export is required (a NeonError says plainly why it cannot be used). The study database and the GPX file are optional and may
fail without stopping anything: the session then holds the eye-tracker data and a plain note says what is missing. Nothing that identifies a person
or a recording (recording id, wearer, serial number, file paths) is ever part of the JSON. All times are milliseconds since t0, the recording start.
"""
from __future__ import annotations

import array
import bisect
import csv
import dataclasses
import io
import math
import os
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

from . import alignment, gpx, timeutil, urbanheat, zipmember
from . import signals as signal_files
from .neon import NeonError, NeonExport
from .urbanheat import Route, UrbanHeatDb, UrbanHeatError

__all__ = ["Session", "Track", "Lane", "Route", "ALIGN_EYE", "ALIGN_GPS", "ALIGN_MINUTE", "ALIGN_AIR", "ALIGN_WEATHER", "ALIGN_GPS_MINUTE", "ALIGN_EYE_MINUTE",
           "FACE_SOURCE", "ATTACHABLE_SOURCES", "MAX_ADDED_TRACKS", "MAX_ADDED_SAMPLES"]

NS = 1_000_000_000
MINUTE_NS = 60 * NS
PUPIL_STEP_MS = 100.0
FAR_FIX_NS = 24 * 3600 * NS            # a GPS fix further than this from the middle of the track is a stray point (a receiver that logs 1970 first)
# The alignment sentences follow the RESOLUTION of the data as well as its source (see _align_for): a per-minute column never claims second-level or
# exact alignment, whatever device it comes from. Everything that was not measured here says "inferred" or "not measured".
ALIGN_EYE = "exact (one clock)"                                                            # video, gaze, pupil, fixations ... of the eye tracker itself
ALIGN_GPS = "about 1 second if the phone clock is right (not measured)"                  # the 1 Hz route and speed
ALIGN_MINUTE = "one value per minute; aligned to about one minute (inferred)"             # wristband
ALIGN_AIR = "logged in Vienna time, aligned to about one minute (inferred); needs time to settle to the outside temperature"
ALIGN_WEATHER = "the station reports every 10 minutes, so a value can be up to 10 minutes old (inferred)"
ALIGN_WEATHER_MEAN = "the station reports every 10 minutes, so a value can be up to 10 minutes old (inferred; the data dictionary says this one is the 10-minute mean that contains the minute)"
ALIGN_GPS_MINUTE = "one value per minute (a 60-second summary of the phone GPS; aligned to about one minute, inferred; the phone clock was not measured)"
ALIGN_EYE_MINUTE = "one value per minute (a 60-second summary of the eye tracker data; aligned to about one minute, inferred)"
ALIGN_UNKNOWN = "one value per minute; how well it is aligned is not known"
# column prefix -> source name
_SOURCES = {"emp_": "wristband", "atmo_": "air sensor", "ref_": "weather station", "gps_": "phone GPS", "neon_": "eye tracker"}
_GROUP_ORDER = [name for _, name in urbanheat.GROUPS] + [urbanheat.OTHER_GROUP]
_RID = re.compile(r"^[0-9a-f]{16}$")
_ID_BAD = re.compile(r"[^a-z0-9_.-]")
IMPORTED = "imported: "                      # a track read from a signals file has the source "imported: <file name>"
ROUTE_SPEED_ID = "gps_speed_1hz"             # cut from the route itself: it moves with the route, not with the other phone GPS columns
EYE_SOURCE = "eye tracker"                   # never shifted
FACE_SOURCE = "face camera"                  # the source of the optional face plug-in's tracks: its own clock (NOT an eye clock), so the Alignment tab shifts it
ATTACHABLE_SOURCES = frozenset({FACE_SOURCE})   # sources whose tracks come later, through add_tracks: a saved shift for one of them waits for its tracks (it is not "not loaded", it is not there yet)
HALF_MINUTE_NS = 30 * NS
MAX_ADDED_TRACKS = 100                       # add_tracks: at most this many tracks in one call
MAX_ADDED_SAMPLES = 1_000_000                # add_tracks: at most this many values per track (a day at 5 values a second is 432,000)
_TRACK_ID = re.compile(r"^[a-z0-9_.-]{1,80}$")
_PLAIN = re.compile(r"[\x00-\x1f\x7f]")      # a control character: not allowed in a text a track or a note carries
_FIELD_MAX = {"group": 120, "label": 200, "unit": 60, "align": 400, "description": 2000}
_NOTE_MAX = 1000
# source -> (label in the Alignment tab, subject of a sentence about it)
_SOURCE_NAMES = {
    "wristband": ("Wristband", "The wristband"),
    "air sensor": ("Air sensor", "The air sensor"),
    "weather station": ("Weather station", "The weather station"),
    "phone GPS": ("Phone GPS (one value per minute)", "The phone GPS columns of one value per minute"),
    alignment.ROUTE: ("Phone GPS route (map and speed line)", "The phone GPS route"),
    "database": ("Other database columns", "The other database columns"),
    FACE_SOURCE: ("Face camera (estimated)", "The face camera"),
}
# names add_tracks refuses as the source of added tracks: they belong to the recording's own data (or, "imported: ...", to a signals file)
_RESERVED_SOURCES = frozenset(_SOURCES.values()) | {"database", alignment.ROUTE, EYE_SOURCE}


@dataclass
class Track:
    id: str                       # [a-z0-9_.-]+
    group: str
    label: str
    unit: str
    kind: str                     # "step" (a value holds for dt_ms) or "line" (samples joined by a line)
    dt_ms: float | None           # step width; 60000 for per-minute tracks
    t_ms: array.array             # 'd' ms since t0 (start of the step for a step track)
    v: array.array                # 'd' NaN = no value
    source: str
    align: str                    # plain-language alignment note
    description: str
    restricted: bool = False      # True = personal derived data: served to the page, but never in Metrics, segments.csv, the comparison, table.csv or the statistics exports.
                                  # Read it with getattr(track, "restricted", False): hand-made Track objects (and older code) may not have the field.


@dataclass
class Lane:
    id: str
    group: str
    label: str
    t0_ms: array.array            # 'd'
    t1_ms: array.array            # 'd'
    extra: dict = field(default_factory=dict)     # name -> array('d')


def _clean(values) -> list:
    """A JSON-safe list: NaN and infinity become None (json.dumps would write the invalid word NaN)."""
    return [v if math.isfinite(v) else None for v in values]


def _align8(n: int) -> int:
    return (n + 7) // 8 * 8


def _align_for(source: str, dt_ms: float | None, description: str = "") -> str:
    """The alignment sentence of a track: it follows the source AND the resolution (dt_ms 60000 = one value per minute; None = every sample / second).
    A per-minute column never gets the 'about 1 second' or 'exact' sentence. `description` is the data dictionary text of a database column: where it says
    that a weather value is a 10-minute mean, the sentence repeats that."""
    per_minute = dt_ms == 60000.0
    if source == "eye tracker":
        return ALIGN_EYE_MINUTE if per_minute else ALIGN_EYE
    if source == "phone GPS":
        return ALIGN_GPS_MINUTE if per_minute else ALIGN_GPS
    if source == "weather station":
        return ALIGN_WEATHER_MEAN if "10-minute mean" in description.lower() else ALIGN_WEATHER
    if source == "air sensor":
        return ALIGN_AIR
    if source == "wristband":
        return ALIGN_MINUTE
    return ALIGN_UNKNOWN


def _source_of(column: str, dt_ms: float | None = 60000.0, description: str = "") -> tuple[str, str]:
    """(source name, alignment sentence) of a database column; the columns of the database are per-minute values unless said otherwise."""
    low = column.lower()
    source = next((v for p, v in _SOURCES.items() if low.startswith(p)), "database")
    return source, _align_for(source, dt_ms, description)


def _cell(text: str) -> str:
    """A spreadsheet reads a cell that starts with = + - @ (or a tab or carriage return) as a formula; a leading apostrophe keeps it text. The same
    rule as annotations.csv (written out again here on purpose: the two files do not depend on each other)."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _span_text(ms: float) -> str:
    s = abs(ms) / 1000.0
    if s < 120:
        return f"{s:.0f} seconds"
    if s < 7200:
        return f"{s / 60:.0f} minutes"
    if s < 172800:
        return f"{s / 3600:.1f} hours"
    return f"{s / 86400:.1f} days"


def _drop_far_fixes(route: Route) -> tuple[Route, int]:
    """Without the fixes that are more than FAR_FIX_NS from the middle (median time) of the track; (route, number dropped). A walk is hours at most, so
    such a fix is a stray point, not part of the walk. The route itself is returned when nothing is dropped."""
    n = len(route.t_ns)
    if n < 3:
        return route, 0
    median = sorted(route.t_ns)[n // 2]
    keep = [i for i in range(n) if abs(route.t_ns[i] - median) <= FAR_FIX_NS]
    if len(keep) == n:
        return route, 0
    out = Route(*(array.array(a.typecode, (a[i] for i in keep)) for a in (route.t_ns, route.lat, route.lon, route.speed_ms, route.hacc_m)))
    return out, n - len(keep)


def _mean(values) -> float:
    good = [v for v in values if math.isfinite(v)]
    return sum(good) / len(good) if good else math.nan


def _route_from_points(points: list[gpx.GpsPoint]) -> Route | None:
    """One fix per second (points of the same second are averaged, as the database build does), in time order."""
    if not points:
        return None
    pts = sorted(points, key=lambda p: p.t_ns)
    out = Route(array.array("q"), array.array("d"), array.array("d"), array.array("d"), array.array("d"))
    i = 0
    while i < len(pts):
        sec = pts[i].t_ns // NS
        j = i
        while j < len(pts) and pts[j].t_ns // NS == sec:
            j += 1
        same = pts[i:j]
        out.t_ns.append(sec * NS)
        out.lat.append(_mean(p.lat for p in same))
        out.lon.append(_mean(p.lon for p in same))
        out.speed_ms.append(_mean(p.speed for p in same))
        out.hacc_m.append(_mean(p.hacc for p in same))
        i = j
    return out


def _fmt(v: float) -> str:
    """A value of the per-minute table as plain text: whole numbers without a point, everything else with the digits of repr() but never in exponent
    notation (a spreadsheet may not read 1e-05 as a number): 0.00001. Not rounded: the table holds the values as they are."""
    if not math.isfinite(v):
        return ""
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    text = repr(float(v))
    return format(Decimal(text), "f") if "e" in text or "E" in text else text


def _shift_key(track: Track) -> str:
    """The name under which the user shifts this track: its source, except for the 1 Hz speed line, which is part of the phone GPS route."""
    return alignment.ROUTE if track.id == ROUTE_SPEED_ID else track.source


def _plain_text(value, limit: int) -> bool:
    """A str of at most `limit` characters, without a control character, that UTF-8 can write (a lone surrogate cannot: it would end a JSON answer in an error)."""
    if not isinstance(value, str) or len(value) > limit or _PLAIN.search(value):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _group_rank(group: str) -> int:
    """Where a group of tracks goes in the display order (the groups of the database, then the rest in the order they came)."""
    return _GROUP_ORDER.index(group) if group in _GROUP_ORDER else len(_GROUP_ORDER)


def _source_names(source: str) -> tuple[str, str]:
    """(label for the Alignment tab, subject of a sentence) of a source name."""
    if source.startswith(IMPORTED):
        stem = source[len(IMPORTED):]
        return f'Imported file "{stem}"', f'The imported file "{stem}"'
    return _SOURCE_NAMES.get(source, (source[:60], f"The source {source[:60]}"))


def _signed(seconds: float) -> str:
    """'+12', '-1.5', '+0.25': at most three decimals, always with a sign."""
    return f"{seconds:+.3f}".rstrip("0").rstrip(".")


def _stem_of(path) -> str:
    try:
        return signal_files.display_stem(Path(os.fspath(path)).stem)
    except TypeError:
        return "signals"


class _Shift:
    """One SNAPSHOT of the session: a set of shifts, the tracks they are worked out for, and the notes that belong to those tracks. It never changes after
    it is published: a reader takes `session._shift` once and uses only that object (never the live attributes of the session twice), so what it reads
    is consistent. The shifted copies of the data are built for it the first time somebody asks (once, under a lock).

    `base` is the list the session hands out as `Session.tracks`. Nothing in this package changes it once the snapshot is published: add_tracks and
    remove_tracks build a NEW list and a new snapshot and swap them in one assignment under the session's shift lock. (It is a list and not a tuple
    on purpose: `Session.tracks` has always been a list, `effective_tracks()` is that very list when nothing is shifted, and older code and tests hold it.)
    `source_notes` (source name -> one plain sentence) belong to the tracks of that source: they go with them."""

    def __init__(self, revision: int, offsets: dict[str, float], base: list, source_notes: dict[str, str] | None = None):
        self.revision = revision
        self.offsets = MappingProxyType(dict(offsets))              # source name -> seconds; only shifts that are not zero
        self.base = base
        self.source_notes = MappingProxyType(dict(source_notes or {}))
        self._lock = threading.Lock()
        self._built: tuple | None = None

    def data(self, s: "Session") -> tuple[list, Route | None, tuple[float, float] | None]:
        """(tracks, route, walk) with the shifts applied; the session's own objects when there is no shift. (The route and the walk are set once, while
        the session is opened, and never change afterwards.)"""
        if not self.offsets:
            return self.base, s.route, s.walk
        with self._lock:
            if self._built is None:
                self._built = (self._tracks(s), self._route(s), self._walk(s))
            return self._built

    def _tracks(self, s: "Session") -> list:
        shared: dict[tuple[int, float], array.array] = {}           # (original time array, shift in ms) -> the shifted copy: tracks that share times share this
        out = []
        for t in self.base:
            d = self.offsets.get(_shift_key(t), 0.0) * 1000.0
            if d == 0.0:
                out.append(t)
                continue
            key = (id(t.t_ms), d)
            if key not in shared:
                shared[key] = array.array("d", [x + d for x in t.t_ms])
            out.append(dataclasses.replace(t, t_ms=shared[key]))
        return out

    def _route(self, s: "Session") -> Route | None:
        r, d = s.route, round(self.offsets.get(alignment.ROUTE, 0.0) * 1e9)
        if r is None or d == 0:
            return r
        return Route(array.array("q", [t + d for t in r.t_ns]), r.lat, r.lon, r.speed_ms, r.hacc_m)

    def _walk(self, s: "Session") -> tuple[float, float] | None:
        d = self.offsets.get(alignment.ROUTE, 0.0) * 1000.0
        return s.walk if s.walk is None or d == 0.0 else (s.walk[0] + d, s.walk[1] + d)


class Session:
    @classmethod
    def open(cls, zip_path, *, db_path=None, gpx_path=None, tz: str = "Europe/Vienna", label: str | None = None, rid: str | None = None,
             signals=(), signals_tz: str | None = None) -> "Session":
        """Raises NeonError (the export is not usable) or TimeZoneError (unknown zone). A database, a GPS file or a signals file that cannot be used does
        NOT raise: the session is opened without it and `notes` says why. `rid` (16 lowercase hex characters) is chosen at random unless the caller,
        which knows the id it listed the recording under, gives it. `signals`: CSV files (paths) with extra signals (gazewake/signals.py); a naive
        `time` column in them is read in `signals_tz` (default: `tz`)."""
        return cls(zip_path, db_path, gpx_path, tz, label, rid, tuple(signals), signals_tz or tz)

    def __init__(self, zip_path, db_path, gpx_path, tz, label, rid, signals=(), signals_tz=None):
        self.tz = timeutil.validate_tz(tz)
        if rid is None:
            rid = secrets.token_hex(8)
        elif not isinstance(rid, str) or not _RID.match(rid):
            raise ValueError("rid must be 16 lowercase hex characters")
        self.rid: str = rid
        self.neon = NeonExport(str(zip_path))
        self.video: zipmember.StoredMember = self.neon.video
        self._notes: list[str] = []                                      # the notes without the sentences about the user's shifts (see `notes`)
        self._until_attached: dict[str, str] = {}                        # source -> a sentence that is true only while no track of that source is there (see add_note_until_attached)
        self.lanes: list[Lane] = []
        self.route: Route | None = None
        self.walk: tuple[float, float] | None = None
        self._minute_ns: array.array | None = None                       # the shared minute grid of the database tracks
        self._blob_lock = threading.Lock()
        self._blob: tuple[dict, bytes] | None = None
        self._shift_lock = threading.Lock()                              # one writer of `_shift` at a time
        self._shift = _Shift(0, {}, [])                                  # the snapshot owns the track list (see `tracks`); it is filled below, before anybody can read it
        self.label: str = label if label else "Recording " + timeutil.local_text(self.neon.start_ns, self.tz)[:16].replace("T", " ")
        self._gaze = self.neon.gaze()                                    # the two required tables are read now: a broken one fails here, with a plain message
        self._world_ms = self.neon.world_ms()
        self._tracks_from_database(db_path)
        if self.route is None:
            self._route_from_gpx(gpx_path)
        elif gpx_path is not None:
            self._notes.append("Both a database and a GPS file were given; the route comes from the database.")
        self._eye_tracks_and_lanes()
        self._attach_signals(signals, signals_tz or self.tz)
        self.tracks.sort(key=lambda t: _GROUP_ORDER.index(t.group) if t.group in _GROUP_ORDER else len(_GROUP_ORDER))   # stable: keeps the order inside a group
        self._write_notes()

    # ------------------------------------------------------------------ the tracks and the user's shifts
    @property
    def tracks(self) -> list[Track]:
        """The tracks of the session in display order: the list of the CURRENT snapshot (one attribute read: it is never half changed). add_tracks and
        remove_tracks replace it by a new list; nothing changes a published list. Do not modify it. A reader that needs the tracks together with anything
        else (the shifts, the notes) must take `self._shift` once and read everything from that snapshot, as the methods of this class do."""
        return self._shift.base

    @property
    def notes(self) -> list[str]:
        """The plain-language notes of the recording, then one sentence for every source the user has shifted."""
        return self._notes_for(self._shift)

    @notes.setter
    def notes(self, value) -> None:
        self._notes = list(value)

    def add_note(self, text: str) -> None:
        """Adds a plain sentence to the notes (used by whoever opens the session, for what it found out afterwards)."""
        self._notes.append(text)

    ATTACHABLE_SOURCES = ATTACHABLE_SOURCES

    def add_note_until_attached(self, source: str, text: str) -> None:
        """A note that is true only while no lines of `source` (one of ATTACHABLE_SOURCES) are attached: it is derived from the state, so it is not shown while they are there, and shown again after they
        were removed. Any other source is ignored."""
        if source in ATTACHABLE_SOURCES and isinstance(text, str):
            self._until_attached[source] = text

    @property
    def offsets_s(self) -> dict[str, float]:
        """The shifts in seconds, source name -> seconds (a copy; sources without a shift are not listed)."""
        return dict(self._shift.offsets)

    @property
    def alignment_revision(self) -> int:
        return self._shift.revision

    def alignment_sources(self) -> list[dict]:
        """The sources the user may shift, in display order: [{"source", "label", "tracks": n, "note"}]. One entry per source of the tracks, plus
        "route" when there is a phone GPS route (it also holds the 1 Hz speed line); never the eye tracker, whose clock is the video's. The sources
        of tracks added with add_tracks (the face camera) are listed while those tracks are there."""
        return self._sources_in(self._shift)

    def _sources_in(self, shift: _Shift) -> list[dict]:
        """alignment_sources() worked out from ONE snapshot."""
        entries: dict[str, dict] = {}
        for t in shift.base:
            key = _shift_key(t)
            if key == EYE_SOURCE:
                continue
            entry = entries.setdefault(key, {"source": key, "label": _source_names(key)[0], "tracks": 0, "note": t.align})
            entry["tracks"] += 1
        if self.route is not None and alignment.ROUTE not in entries:     # a route without a speed line: it still has a clock of its own
            items = list(entries.items())
            at = next((i for i, (k, _) in enumerate(items) if k.startswith(IMPORTED)), len(items))      # before the imported files
            items.insert(at, (alignment.ROUTE, {"source": alignment.ROUTE, "label": _source_names(alignment.ROUTE)[0], "tracks": 0, "note": ALIGN_GPS}))
            entries = dict(items)
        return list(entries.values())

    def set_offsets(self, offsets_s, revision: int | None = None, *, drop_unknown: bool = False) -> int:
        """Replaces the shifts (source name -> seconds) as a whole and returns the new alignment revision (`revision` if given, else the old one + 1).
        Raises ValueError with a plain sentence: a value that is not a finite number of at most 3600 seconds, more than 40 entries, a name the
        session does not have, or the name of anything on the eye tracker's clock. A shift of 0 removes the shift. Thread-safe: readers keep using the
        snapshot they took until they ask again. `drop_unknown=True` leaves a name the session does not have out instead of raising (for a caller whose names were read earlier: a remove of the
        face lines can land in between; the validation of what a client sent stays strict)."""
        with self._shift_lock:                                       # the names are checked against the snapshot that is replaced: an add or a remove cannot slip in between
            old = self._shift
            allowed = {s["source"] for s in self._sources_in(old)}
            if drop_unknown and isinstance(offsets_s, dict):
                offsets_s = {k: v for k, v in offsets_s.items() if k in allowed}
            clean = alignment.validate_offsets(offsets_s, allowed=allowed)
            if revision is not None and (not isinstance(revision, int) or isinstance(revision, bool) or revision < 0):
                raise ValueError("The revision must be a whole number of at least 0.")
            new = old.revision + 1 if revision is None else revision
            self._shift = _Shift(new, clean, old.base, old.source_notes)
            return new

    def effective_tracks(self) -> list[Track]:
        """The tracks with every t_ms shifted by the offset of the track's source (new Track objects for the shifted ones; the value arrays are shared).
        Without shifts: `self.tracks` itself. Do not modify the list."""
        return self._shift.data(self)[0]

    def effective_route(self) -> Route | None:
        """The phone GPS route with its times shifted by the "route" offset (positions shared); `self.route` itself without a shift."""
        return self._shift.data(self)[1]

    def effective_walk(self) -> tuple[float, float] | None:
        """(start_ms, end_ms) of the walk, shifted with the route."""
        return self._shift.data(self)[2]

    # ------------------------------------------------------------------ tracks that come later (the optional face plug-in)
    def add_tracks(self, tracks, *, source: str = FACE_SOURCE, note: str | None = None, replace: bool = False, offsets_s=None, revision: int | None = None) -> list[str]:
        """Attaches tracks that are not part of the recording itself (the estimates of the face plug-in) and returns their ids. Copy-on-write: a NEW track
        list and a new snapshot (with the same revision and shifts) replace the old ones in ONE assignment under the shift lock, so a reader never sees
        half of the change and `table_csv`, `describe`, `tracks_json`, `alignment_sources` and the notes each read one consistent snapshot. Old lists are
        never modified; a reader that holds one keeps a complete picture.

        Every track gets `source` (it overrides the track's own) and `restricted = True`, whatever the caller built; its arrays are COPIED (a later
        change to the caller's arrays does not reach the session; tracks that share one time array keep sharing the copy). Added tracks are shown
        after the others of their group, in the order given, and the page ticks none of them by itself (describe() says "restricted": true).
        `source` is the name the user shifts them under in the Alignment tab (default "face camera"): not an eye clock, so it can be shifted; a shift
        saved before the tracks were attached is applied by the next alignment.follow_file / bring_up_to_date call (the server does that on its way to
        every answer), and until then the times are unshifted. `note` (one plain sentence, at most 1000 characters) is part of describe()["notes"]
        and of Session.notes for as long as tracks of `source` are there; it goes with them.

        Raises ValueError with a plain sentence, and changes nothing: tracks that are not Track objects, more than MAX_ADDED_TRACKS, an id outside
        [a-z0-9_.-] (1 to 80 characters), an id the session has already or that is used twice, a kind other than step or line, a step without a width,
        arrays that are not 'd' arrays of the same length (1 to MAX_ADDED_SAMPLES values) or whose times are not finite and in time order, a text with
        a control character or longer than the limit, a source the recording has itself (wristband, air sensor, weather station, phone GPS, database,
        route, eye tracker or "imported: ..."), an eye clock name, or a source that has tracks already (remove them first). An empty list is a no-op.

        `replace=True` takes the tracks that were attached under `source` out in the SAME swap (a second attach: a reader never sees the lines gone, or both the old and the new ones; without it
        a source that has tracks already is refused). `offsets_s` (source name -> seconds) and `revision` put the shifts of the alignment file into the SAME snapshot, as set_offsets(...,
        drop_unknown=True) would one swap later: a reader then never sees the new lines without the shift that was saved for them (names this session does not have are left out; a bad value is
        a ValueError, and nothing changes). Without `offsets_s` the shifts stay as they are."""
        new = self._checked_tracks(tracks, source, note)
        if not new:
            return []
        if revision is not None and (not isinstance(revision, int) or isinstance(revision, bool) or revision < 0):
            raise ValueError("The revision must be a whole number of at least 0.")
        with self._shift_lock:
            old = self._shift
            kept = [t for t in old.base if not (replace and getattr(t, "restricted", False) and t.source == source)]
            taken = {t.id for t in kept}
            for t in new:
                if t.id in taken:
                    raise ValueError(f'GazeWake already has a signal with the id "{t.id}". Nothing was added.')
            if any(t.source == source for t in kept):
                raise ValueError("Signals of this source are attached already. Remove them first. Nothing was added.")
            merged = list(kept)                                       # a NEW list: the old one stays as it is for whoever reads it
            for t in new:                                             # after the last track of the same or an earlier group (a stable sort of what is there)
                rank = _group_rank(t.group)
                merged.insert(next((i for i, x in enumerate(merged) if _group_rank(x.group) > rank), len(merged)), t)
            notes = dict(old.source_notes)
            if replace:
                notes.pop(source, None)                                   # (the note of the lines that go goes with them)
            if note:
                notes[source] = note
            offsets, new_revision = old.offsets, old.revision
            if offsets_s is not None:
                if not isinstance(offsets_s, dict):
                    raise ValueError("The shifts must come as a dictionary of source name to seconds.")
                allowed = {s["source"] for s in self._sources_in(_Shift(old.revision, {}, merged, notes))}
                offsets = alignment.validate_offsets({k: v for k, v in offsets_s.items() if k in allowed}, allowed=allowed)
                new_revision = old.revision + 1 if revision is None else revision
            self._shift = _Shift(new_revision, offsets, merged, notes)
        return [t.id for t in new]

    def remove_tracks(self, ids_or_source) -> list[str]:
        """Takes tracks that add_tracks attached out again and returns the ids it removed (in display order). A string is a SOURCE name (all tracks of
        that source); any other iterable is a collection of track IDS. Only attached tracks (`restricted`) can be removed: an unknown id, the id or
        source of one of the recording's own tracks and a source nobody added are silently ignored, so a wrong argument can never take the eye tracker's
        or the database's signals away. Nothing removed = nothing changed (no new snapshot). Otherwise copy-on-write like add_tracks: the shifts of a
        source that has no tracks left are dropped from the snapshot (the alignment revision stays, the saved file keeps the shift for a later attach),
        and so is the note of that source."""
        if ids_or_source is None:
            return []
        by_source = isinstance(ids_or_source, str)
        wanted = ids_or_source if by_source else frozenset(x for x in ids_or_source if isinstance(x, str))
        with self._shift_lock:
            old = self._shift
            gone = [t for t in old.base if getattr(t, "restricted", False) and ((t.source == wanted) if by_source else (t.id in wanted))]
            if not gone:
                return []
            gone_ids = {id(t) for t in gone}
            keep = [t for t in old.base if id(t) not in gone_ids]
            left_sources = {t.source for t in keep}
            lost_keys = {_shift_key(t) for t in gone} - {_shift_key(t) for t in keep}
            offsets = {k: v for k, v in old.offsets.items() if k not in lost_keys}
            notes = {k: v for k, v in old.source_notes.items() if k in left_sources}
            self._shift = _Shift(old.revision, offsets, keep, notes)
        return [t.id for t in gone]

    @staticmethod
    def _checked_tracks(tracks, source, note) -> list[Track]:
        """The copies add_tracks attaches (restricted, with `source`), or ValueError. Pure: it looks at no session."""
        alignment.validate_offsets({source: 1.0})                              # the shape of a source name, and not an eye clock (ValueError with a plain sentence)
        if not _plain_text(source, alignment.NAME_MAX):
            raise ValueError("A source name is empty, too long or contains a character that cannot be written.")
        if source.startswith(IMPORTED) or source in _RESERVED_SOURCES:
            raise ValueError("That source name belongs to the recording's own data or to an imported file. Choose another one.")
        if note is not None and not (_plain_text(note, _NOTE_MAX) and note):
            raise ValueError(f"The note must be one plain sentence of at most {_NOTE_MAX} characters, without a line break.")
        if isinstance(tracks, (str, bytes, dict)):
            raise ValueError("The tracks must come as a list of Track objects.")
        try:
            items = list(tracks)
        except TypeError:
            raise ValueError("The tracks must come as a list of Track objects.") from None
        if len(items) > MAX_ADDED_TRACKS:
            raise ValueError(f"{len(items)} tracks at once are too many; GazeWake attaches at most {MAX_ADDED_TRACKS} in one call.")
        axes: dict[int, array.array] = {}                                       # id of the caller's time array -> the checked copy (shared by the tracks that share it)
        seen: set[str] = set()
        out: list[Track] = []
        for n, t in enumerate(items, 1):
            if not isinstance(t, Track):
                raise ValueError(f"Track {n} is not a Track object.")
            if not (isinstance(t.id, str) and _TRACK_ID.fullmatch(t.id)):
                raise ValueError(f"Track {n} has an id that is not allowed: lowercase letters, digits, '_', '.' and '-', 1 to 80 characters.")
            if t.id == ROUTE_SPEED_ID:
                raise ValueError(f'The id "{t.id}" belongs to the phone GPS route and cannot be used for an added track.')
            if t.id in seen:
                raise ValueError(f'The id "{t.id}" is used twice in this call.')
            seen.add(t.id)
            for name, limit in _FIELD_MAX.items():
                if not _plain_text(getattr(t, name), limit):
                    raise ValueError(f'The {name} of track "{t.id}" must be plain text of at most {limit} characters, without a line break.')
            if not t.label or not t.group:
                raise ValueError(f'Track "{t.id}" needs a group and a label.')
            if t.kind not in ("step", "line"):
                raise ValueError(f'Track "{t.id}" must be of the kind step or line.')
            dt = t.dt_ms
            if dt is not None and (isinstance(dt, bool) or not isinstance(dt, (int, float)) or not math.isfinite(dt) or dt <= 0):
                raise ValueError(f'The step width of track "{t.id}" must be a positive number of milliseconds.')
            if t.kind == "step" and dt is None:
                raise ValueError(f'Track "{t.id}" is a step track and needs a step width.')
            for name, arr in (("times", t.t_ms), ("values", t.v)):
                if not (isinstance(arr, array.array) and arr.typecode == "d"):
                    raise ValueError(f'The {name} of track "{t.id}" must be an array of decimal numbers.')
            if len(t.t_ms) != len(t.v) or not 0 < len(t.v) <= MAX_ADDED_SAMPLES:
                raise ValueError(f'Track "{t.id}" must have the same number of times and values, between 1 and {MAX_ADDED_SAMPLES:,}.')
            if id(t.t_ms) not in axes:
                prev = -math.inf
                for x in t.t_ms:
                    if not (math.isfinite(x) and x >= prev):
                        raise ValueError(f'The times of track "{t.id}" must be finite numbers that never go back.')
                    prev = x
                axes[id(t.t_ms)] = array.array("d", t.t_ms)
            out.append(dataclasses.replace(t, source=source, restricted=True, dt_ms=None if dt is None else float(dt), t_ms=axes[id(t.t_ms)], v=array.array("d", t.v)))
        return out

    def _notes_for(self, shift: _Shift) -> list[str]:
        out = list(self._notes)
        out += [text for src, text in self._until_attached.items() if not any(t.source == src for t in shift.base)]
        out += [shift.source_notes[src] for src in shift.source_notes if any(t.source == src for t in shift.base)]      # derived: they go when the tracks go
        for src in self._sources_in(shift):
            x = shift.offsets.get(src["source"])
            if x:
                out.append(f"{_source_names(src['source'])[1]} is shifted by {_signed(x)} s by you (Alignment tab). The numbers and exports use the shifted times; "
                           "a shift is a guess until it is confirmed.")
        return out

    # ------------------------------------------------------------------ extra signals from files
    def _attach_signals(self, paths, tz: str) -> None:
        taken = {t.source for t in self.tracks}
        start = self.neon.start_ns
        for path in paths:
            try:
                parsed = signal_files.parse_signals(path, tz)
            except signal_files.SignalError as e:
                self._notes.append(f'The signals file "{_stem_of(path)}" could not be used. {e}')
                continue
            stem = parsed.stem
            source, n = IMPORTED + stem, 2
            while source in taken:
                source, n = f"{IMPORTED}{stem} ({n})", n + 1
            taken.add(source)
            t_ms = array.array("d", [(ns - start) / 1e6 for ns in parsed.t_ns])           # one time axis for all columns of the file
            for st in parsed:
                self._add_track(st.id, group=st.group, label=st.label, unit=st.unit, kind=st.kind, dt_ms=st.dt_ms, t_ms=t_ms, v=st.v, source=source,
                                align=st.align, description=st.description)
            self._notes.append(f'Signals imported from the file "{stem}": {len(parsed)} signal{"s" if len(parsed) != 1 else ""}, {parsed.rows} rows. '
                               "Their times are used as given; use the Alignment tab to shift them.")
            if any(st.kind != "step" for st in parsed):
                self._notes.append(f'The signals in the file "{stem}" are shown as lines, not as steps, because their times are not regular or are closer than '
                                   "5 seconds apart. The comparison page shows only signals with regular steps, such as one value per minute.")
            self._notes += [f'In the file "{stem}": {note}' for note in parsed.notes]
            first, last, length = t_ms[0], t_ms[-1], self.neon.duration_ns / 1e6
            if last < 0 or first > length:
                where = f"they end {_span_text(last)} before the recording starts" if last < 0 else f"they start {_span_text(first - length)} after the recording ends"
                self._notes.append(f'The times in the file "{stem}" do not overlap this recording: {where}. '
                                   "Check the time zone (--signals-tz) and the unit of the time column.")

    # ------------------------------------------------------------------ assembling
    def _ms(self, ns: int) -> float:
        return (ns - self.neon.start_ns) / 1e6

    def _add_track(self, wanted_id: str, **kw) -> None:
        """Appends a track to the list of the current snapshot IN PLACE, with an id that is not taken yet (a suffix is added to a clash). Only for building the
        session, before anybody else reads it (and for tests): once a session is shared, only add_tracks and remove_tracks change its tracks."""
        base = _ID_BAD.sub("_", wanted_id.lower()) or "track"
        taken, tid, n = {t.id for t in self.tracks}, base, 2
        while tid in taken:
            tid, n = f"{base}_{n}", n + 1
        self.tracks.append(Track(id=tid, **kw))

    def _tracks_from_database(self, db_path) -> None:
        if db_path is None:
            self._notes.append("No Urban Heat database was given, so the wristband, air sensor and weather columns are not shown.")
            return
        db = None
        try:
            db = UrbanHeatDb(str(db_path))
            pid = db.participant_for_recording(self.neon.recording_id)
            if pid is None:
                self._notes += db.warnings
                self._notes.append("This recording is not listed in the Urban Heat database, so the wristband, air sensor and weather columns are not shown.")
                return
            minute, route, walk = db.minute_tracks(pid), db.route(pid), db.walk_ns(pid)
        except UrbanHeatError as e:
            self._notes += db.warnings if db is not None else []
            self._notes.append(f"The Urban Heat database could not be used, so only the eye tracker data are shown. {e}")
            return
        except (ValueError, TypeError, OverflowError, sqlite3.Error):             # a value of the database that cannot be read: never stops the session
            self._notes.append("The Urban Heat database could not be used, so only the eye tracker data are shown. It holds values that GazeWake cannot read. "
                              "Build the database again, or open the recording without a database.")
            return
        self._notes += db.warnings
        if minute:
            self._minute_ns = minute[0].t_ns
        else:
            self._notes.append("The Urban Heat database has no per-minute table for this recording.")
        t_ms = array.array("d", (self._ms(t) for t in minute[0].t_ns)) if minute else None      # one grid for all of them
        for m in minute:
            source, align = _source_of(m.column, 60000.0, m.description)
            self._add_track(m.column, group=m.group, label=m.label, unit=m.unit, kind="step", dt_ms=60000.0, t_ms=t_ms, v=m.v, source=source, align=align,
                            description=m.description)
        self._set_route(route, walk)

    def _route_from_gpx(self, gpx_path) -> None:
        if gpx_path is None:
            return
        try:
            data = Path(gpx_path).read_bytes()
        except OSError:
            self._notes.append("The GPS file could not be opened. Check that it still exists and that no other program is using it.")
            return
        try:
            points, warnings = gpx.parse_gpx_with_warnings(data)
        except gpx.GpxError as e:
            self._notes.append(f"The GPS file could not be used, so no route is shown. {e}")
            return
        self._notes += warnings
        route = _route_from_points(points)
        if route is not None:                                      # (a GPX file without usable points leaves a walk from the database alone)
            self._set_route(route, None)

    def _set_route(self, route: Route | None, walk_ns: tuple[int, int] | None) -> None:
        """Takes the route (and the walk, as first / last fix in ns, if the source has one) of the database or the GPX file. Stray fixes (more than a day
        from the rest of the track) are left out and counted in a note, the walk then comes from the fixes that remain; a track that lies entirely
        before or after the recording gets a note, because the map would show a route whose marker never moves."""
        dropped = 0
        if route is not None:
            route, dropped = _drop_far_fixes(route)
            if dropped:
                self._notes.append(f"{dropped} GPS point{'s' if dropped != 1 else ''} lay more than a day away from the rest of the track and "
                                  f"{'were' if dropped != 1 else 'was'} ignored.")
        self.route = route
        if route is not None and (walk_ns is None or dropped):
            walk_ns = (route.t_ns[0], route.t_ns[-1])
        self.walk = None if walk_ns is None else (self._ms(walk_ns[0]), self._ms(walk_ns[1]))
        if route is not None:
            first, last, length = self._ms(route.t_ns[0]), self._ms(route.t_ns[-1]), self.neon.duration_ns / 1e6
            if last < 0:
                where = f"it ends {_span_text(last)} before the recording starts"
            elif first > length:
                where = f"it starts {_span_text(first - length)} after the recording ends"
            else:
                return
            self._notes.append(f"The GPS track does not overlap this recording: {where}. Check that the GPS data belong to this recording and that their times are UTC.")

    def _eye_tracks_and_lanes(self) -> None:
        try:
            pupil = self.neon.pupil(PUPIL_STEP_MS)
        except NeonError as e:
            pupil = None
            self._notes.append(f"The pupil sizes could not be read, so they are not shown. {e}")
        else:
            if pupil is None:
                self._notes.append("This export has no table of eye states, so the pupil size is not shown.")
        if pupil is not None:
            t_ms, left, right = pupil
            for side, values in (("left", left), ("right", right)):
                if any(math.isfinite(v) for v in values):
                    self._add_track(f"gaze_pupil_{side}_mm", group="Eye tracker", label=f"Gaze: pupil diameter {side}", unit="mm", kind="line", dt_ms=None,
                                    t_ms=t_ms, v=values, source="eye tracker", align=ALIGN_EYE,
                                    description=f"Pupil diameter of the {side} eye, the mean of each {PUPIL_STEP_MS:g} ms (empty while the eye is closed or not found).")
        if self.route is not None:
            speed = self.route.speed_ms
            if any(math.isfinite(v) for v in speed):
                self._add_track("gps_speed_1hz", group="Phone GPS", label="Phone GPS: speed (one value per second)", unit="m/s", kind="line", dt_ms=None,
                                t_ms=array.array("d", (self._ms(t) for t in self.route.t_ns)), v=speed, source="phone GPS", align=ALIGN_GPS,
                                description="Walking speed from the phone GPS, one value per second where the phone gave one.")
        for kind, lane_id, label in (("fixations", "fixations", "Fixations"), ("saccades", "saccades", "Saccades"), ("blinks", "blinks", "Blinks")):
            try:
                iv = self.neon.intervals(kind)
            except NeonError as e:
                self._notes.append(f"The {kind} could not be read, so they are not shown. {e}")
                continue
            if len(iv.t0_ms):
                self.lanes.append(Lane(id=lane_id, group="Eye tracker", label=label, t0_ms=iv.t0_ms, t1_ms=iv.t1_ms, extra=dict(iv.extra)))
        try:
            events = self.neon.events()
        except NeonError as e:
            events = []
            self._notes.append(f"The recording events could not be read, so they are not shown. {e}")
        if events:
            t = array.array("d", (e["t_ms"] for e in events))
            self.lanes.append(Lane(id="events", group="Eye tracker", label="Recording events", t0_ms=t, t1_ms=array.array("d", t), extra={}))

    def _write_notes(self) -> None:
        present = {t.source for t in self.tracks}
        per_minute = {t.source for t in self.tracks if t.dt_ms == 60000.0}
        sentences = [f"Eye tracker (video, gaze, fixations, saccades, blinks and events): {ALIGN_EYE}."]
        if self.route is not None or any(t.source == "phone GPS" and t.dt_ms != 60000.0 for t in self.tracks):
            sentences.append(f"Phone GPS (route and speed): {ALIGN_GPS}.")
        summarised = [name for name in ("phone GPS", "eye tracker") if name in per_minute]
        if summarised:                                                             # database columns of sources that are otherwise finer than a minute
            names = " and ".join(summarised)
            sentences.append(f"{names[:1].upper() + names[1:]} columns from the database are one value per minute (a 60-second summary), "
                             "not one value per second or per frame.")
        if "wristband" in present:
            sentences.append(f"Wristband: {ALIGN_MINUTE}.")
        if "weather station" in present:
            sentences.append(f"Weather station: {ALIGN_WEATHER}.")
        if "air sensor" in present:
            sentences.append(f"Air sensor: {ALIGN_AIR}.")
        self._notes = sentences + self._notes + list(self.neon.warnings)            # warnings of the tables read so far (skipped rows ...)

    # ------------------------------------------------------------------ JSON
    def _video_facts(self) -> dict:
        vi, n = self.neon.video_info, len(self._world_ms)
        span = self._world_ms[-1] - self._world_ms[0]
        fps = (n - 1) * 1000.0 / span if n > 1 and span > 0 else vi["fps"]
        return {"url": f"video/{self.rid}.mp4", "width": self._gaze.width_px, "height": self._gaze.height_px, "fps": fps, "frames": n}

    def _manifest(self) -> dict:
        n = len(self._gaze.t_ms)
        columns, offset = [], 0
        for name, dtype, size in (("t_ms", "float64", 8), ("x", "float32", 4), ("y", "float32", 4), ("worn", "uint8", 1)):
            columns.append({"name": name, "dtype": dtype, "offset": offset})
            offset = _align8(offset + n * size)
        return {"n": n, "columns": columns}

    def describe(self, annotations_revision: int = 0) -> dict:
        """JSON for api/rec/<rid>/session. `annotations_revision` is the revision of the annotation file, which the session does not own. The walk,
        the notes and "alignment" ({"revision", "offsets_s"}) follow the user's shifts; the track list itself does not change (unless tracks are
        added or removed: add_tracks, remove_tracks). Everything comes from ONE snapshot, so the tracks, the shifts and the notes belong together. A
        restricted track (see Track) carries "restricted": true; the key is not there for any other track."""
        g = self._gaze
        shift = self._shift
        walk = shift.data(self)[2]
        return {
            "rid": self.rid, "label": self.label, "tz": self.tz,
            "t0_ns": str(self.neon.start_ns), "t0_iso": timeutil.ns_to_iso(self.neon.start_ns), "duration_ms": self.neon.duration_ns / 1e6,
            "video": self._video_facts(),
            "gaze": {"url": f"api/rec/{self.rid}/gaze.bin", "width_px": g.width_px, "height_px": g.height_px, "first_ms": g.t_ms[0], "last_ms": g.t_ms[-1],
                     "manifest": self._manifest()},
            "tracks": [{"id": t.id, "group": t.group, "label": t.label, "unit": t.unit, "kind": t.kind, "dt_ms": t.dt_ms, "source": t.source, "align": t.align,
                        "description": t.description, "n": len(t.t_ms), **({"restricted": True} if getattr(t, "restricted", False) else {})} for t in shift.base],
            "lanes": [{"id": ln.id, "group": ln.group, "label": ln.label, "n": len(ln.t0_ms)} for ln in self.lanes],
            "route": None if self.route is None else {"n": len(self.route.t_ns)},
            "walk": None if walk is None else {"start_ms": walk[0], "end_ms": walk[1]},
            "annotations": {"revision": int(annotations_revision)},
            "alignment": {"revision": shift.revision, "offsets_s": dict(shift.offsets)},
            "notes": self._notes_for(shift),
        }

    def world_json(self) -> dict:
        return {"start_ns": str(self.neon.start_ns), "offsets_ns": list(self.neon.world_offsets_ns())}

    def tracks_json(self) -> dict:
        """{track id: {"t_ms", "v"}} of every track, restricted ones too (the page draws them), with the user's shifts, from one snapshot."""
        times: dict[int, list] = {}                                   # tracks that share a time axis (all columns of one file) share the cleaned list too
        out = {}
        for t in self._shift.data(self)[0]:
            if id(t.t_ms) not in times:
                times[id(t.t_ms)] = _clean(t.t_ms)
            out[t.id] = {"t_ms": times[id(t.t_ms)], "v": _clean(t.v)}
        return out

    def lanes_json(self) -> dict:
        return {ln.id: {"t0_ms": _clean(ln.t0_ms), "t1_ms": _clean(ln.t1_ms), "extra": {k: _clean(v) for k, v in ln.extra.items()}} for ln in self.lanes}

    def route_json(self) -> dict | None:
        r = self.effective_route()
        if r is None:
            return None
        return {"t_ms": [self._ms(t) for t in r.t_ns], "lat": _clean(r.lat), "lon": _clean(r.lon), "speed_ms": _clean(r.speed_ms), "hacc_m": _clean(r.hacc_m)}

    def gaze_bin(self) -> tuple[dict, bytes]:
        """(manifest, bytes): the columns t_ms (float64), x, y (float32), worn (uint8), little-endian (as on every Windows PC), each starting at a multiple
        of 8 bytes. Built once."""
        with self._blob_lock:
            if self._blob is None:
                g, manifest, blob = self._gaze, self._manifest(), bytearray()
                for col, arr in zip(manifest["columns"], (g.t_ms, g.x, g.y, g.worn)):
                    blob += bytes(col["offset"] - len(blob))
                    blob += arr.tobytes()
                blob += bytes(_align8(len(blob)) - len(blob))
                self._blob = (manifest, bytes(blob))
            return self._blob

    # ------------------------------------------------------------------ the per-minute table
    def _minute_rows(self, t: Track) -> dict[int, float]:
        """minute (ns, UTC) -> value for a per-minute step track: a row shows the value that is in force at the MIDDLE of its minute, that is the step
        whose start lies within (row - 30 s, row + 30 s]: a start exactly 30 s before the row goes to the row before it, one exactly 30 s after it stays.
        Steps that lie on the minute grid land on their own row; a track shifted by d seconds moves by ceil((d - 30) / 60) rows (a shift of +30 s
        still lands on the same row, +31 s on the next, -30 s moves it one row back). All integer arithmetic."""
        start = self.neon.start_ns
        rows: dict[int, float] = {}
        for ms, v in zip(t.t_ms, t.v):
            s = start + round(ms * 1e6)
            rows.setdefault(-((HALF_MINUTE_NS - s) // MINUTE_NS) * MINUTE_NS, v)          # ceil((s - 30 s) / 1 min) * 1 min
        return rows

    def _step_in_force(self, t: Track, minutes) -> dict[int, float]:
        """minute (ns) -> the value of the step track `t` that is in force in the MIDDLE of the minute (the step that started at or before that moment and
        has not ended); minutes without a finite value are left out. For steps longer than a minute: a step of 10 minutes fills its 10 rows."""
        start = self.neon.start_ns
        times = [start + round(ms * 1e6) for ms in t.t_ms]
        width = round(t.dt_ms * 1e6)
        out: dict[int, float] = {}
        for m in minutes:
            mid = m + HALF_MINUTE_NS
            i = bisect.bisect_right(times, mid) - 1
            if i >= 0 and mid < times[i] + width and math.isfinite(t.v[i]):
                out[m] = t.v[i]
        return out

    def _minute_means(self, t: Track, minutes) -> dict[int, float]:
        """minute (ns) -> mean of the finite values of `t` whose time lies in [minute, minute + 1 min); minutes without a value are left out."""
        start = self.neon.start_ns
        times = [start + round(ms * 1e6) for ms in t.t_ms]            # whole nanoseconds: a sample exactly on a minute boundary must fall into the same minute every time
        out: dict[int, float] = {}
        for m in minutes:
            lo = bisect.bisect_left(times, m)
            hi = bisect.bisect_left(times, m + MINUTE_NS)
            good = [v for v in t.v[lo:hi] if math.isfinite(v)]
            if good:
                out[m] = math.fsum(good) / len(good)
        return out

    def table_csv(self, annotations: list[dict]) -> bytes:
        """The merged per-minute table as CSV (UTF-8 with a byte-order mark, CRLF line ends, standard quoting): time_utc, time_local (ISO 8601 with the
        UTC offset), one column per per-minute track (the database columns and imported files with one value per minute; named by the track id; empty
        = no value), one column named by the track id for every imported signal with steps LONGER than a minute (the value in force in the middle of
        the minute: a 10-minute step fills its 10 rows), then one column `<track id>_minute_mean` for every other imported signal (the mean of its
        values in the minute), and `annotations`: the labels of the annotations that overlap the minute, separated by '; ' (an annotation without a label
        adds nothing). All times are the SHIFTED times (see the user's shifts): see _minute_rows for which value a row shows. Minutes are the database's
        minutes plus every minute the recording covers (at most 24 hours: NeonExport refuses a longer recording) plus the minutes a shifted per-minute
        track moved into (only those: next to the first and last of the other minutes, as far as the shift reaches, so that a nudge of a file that holds
        days of values adds a few rows, not all of its days); an imported signal outside those minutes is not in the table. A minute is half open
        [start, start + 1 min): an annotation that ends exactly at its start does not belong to it, a point annotation belongs to the minute it lies in.
        A text cell (the annotations, a column name) that starts with = + - @ or a tab / carriage return gets a leading apostrophe, as in
        annotations.csv: a spreadsheet would run it as a formula. A restricted track (see Track) is never a column, whatever its source or step is."""
        start = self.neon.start_ns
        shift = self._shift                                                   # one snapshot for the whole call
        shifted = shift.data(self)[0]
        first = (start // MINUTE_NS) * MINUTE_NS
        last = ((start + self.neon.duration_ns - 1) // MINUTE_NS) * MINUTE_NS
        grid = set(range(first, last + 1, MINUTE_NS))
        if self._minute_ns is not None:
            grid.update(self._minute_ns)
        lo, hi = min(grid), max(grid)                          # the rows of the recording and the database: a shifted track may add rows only next to them
        columns: list[tuple[str, dict[int, float]]] = []
        other: list[Track] = []
        for original, t in zip(shift.base, shifted):
            if getattr(original, "restricted", False):
                continue
            if t.kind == "step" and t.dt_ms == 60000.0:
                rows = self._minute_rows(t)
                columns.append((t.id, rows))
                if t is not original:                          # the shift moved it: the minutes it moved into belong to the table (and no others)
                    moved = -((HALF_MINUTE_NS - round(shift.offsets.get(_shift_key(original), 0.0) * NS)) // MINUTE_NS)       # ceil((d - 30 s) / 1 min) rows
                    a, b = lo + (min(moved, 0) - 1) * MINUTE_NS, hi + (max(moved, 0) + 1) * MINUTE_NS                           # (one minute more: stamps that are not on the grid)
                    grid.update(m for m in rows if a <= m <= b)
            elif t.source.startswith(IMPORTED):
                other.append(t)
        minutes = sorted(grid)
        for t in other:
            if t.kind == "step" and t.dt_ms and t.dt_ms > 60000.0:
                columns.append((t.id, self._step_in_force(t, minutes)))
            else:
                columns.append((f"{t.id}_minute_mean", self._minute_means(t, minutes)))
        spans = []
        for a in annotations or []:
            try:
                t0 = float(a["t0_ms"])
                t1 = a.get("t1_ms")
                t1 = None if t1 is None else float(t1)
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(t0):
                spans.append((t0, t1 if t1 is not None and math.isfinite(t1) and t1 > t0 else None, str(a.get("label", ""))))
        spans.sort(key=lambda s: s[0])
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(["time_utc", "time_local"] + [_cell(name) for name, _ in columns] + ["annotations"])
        for m in minutes:
            m0 = (m - start) / 1e6
            m1 = m0 + 60000.0
            labels = [lab for t0, t1, lab in spans if (m0 <= t0 < m1 if t1 is None else (t0 < m1 and t1 > m0)) and lab.strip()]     # no empty items: no stray '; '
            cells = [_fmt(rows[m]) if m in rows else "" for _, rows in columns]
            w.writerow([timeutil.ns_to_iso(m, precision="s"), timeutil.local_text(m, self.tz)] + cells + [_cell("; ".join(labels))])
        return ("﻿" + out.getvalue()).encode("utf-8")
