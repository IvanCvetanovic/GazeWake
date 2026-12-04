"""The data of one recording for the Qt front end, loaded through the existing `gazewake` code (no server, no HTTP, no second parser).

`load(zip_path)` opens an eye-tracker export the way `gazewake/server.py` does (`library.make_entry`, then `Session.open`), so the rules, the limits, the
plain-language warnings and the numbers are the ones of the browser viewer. Everything handed out is what the session already holds (arrays are shared, do
not modify them); this module adds no parsing. Times are milliseconds since the first video frame (t0), as everywhere in GazeWake.

    rec = load("walk.zip")
    rec.frame_ms          the frame table: presentation time of every video frame (array 'd')
    rec.gaze              neon.Gaze: t_ms, x, y (scene pixels, NaN when empty), worn, blink (None when the export has no 'blink id' column), width_px, height_px
    rec.fixations / .saccades / .blinks    neon.Intervals: t0_ms, t1_ms and extra columns by name (fixations: x_px, y_px, duration_ms ...)
    rec.events            [{"t_ms", "name", "type"}]
    rec.tracks            session.Track list (pupil sizes, the IMU columns, and the tracks of any signals files), each with t_ms and v
    rec.video             zipmember.StoredMember: where the video's bytes lie inside the zip (see player.ZipMemberFile)

The time zone of `load` is UTC unless it is given one (`tz`; the command line of the Qt program gives the browser viewer's default, `resolve_time_zone`):
`gazewake.timeutil` needs the Windows library icu.dll for every other zone (a finding for the move to Linux and macOS), and the Qt front end shows times
from t0 anyway; the zone only decides the clock-time columns of the marks' CSV file.
"""
from __future__ import annotations

import array
import os
import bisect
import math
import re
import zipfile
from dataclasses import dataclass, field

from gazewake import library, localpath, timeutil, zipmember
from gazewake import signals as signal_files
from gazewake.neon import Gaze, Intervals, NeonError
from gazewake.session import ALIGN_EYE, ALIGN_GPS, EYE_SOURCE, ROUTE_SPEED_ID, Session, Track

from .route_geometry import RouteData, clean_route, overlap_state
from .scale import TrackData, gaze_speed

__all__ = ["Recording", "LoadedRecording", "load", "load_all", "find_database", "find_recordings", "apply_saved_shifts", "set_annotations_dir", "LoadError", "LoadCancelled", "TZ", "IMU_MAX_ROWS"]
__all__ += ["require_local_zip", "NETWORK_ZIP_SENTENCE", "NETWORK_LINK_SENTENCE"]                            # a zip on a network is refused before the file system is asked (see require_local_zip)
__all__ += ["GpxResult", "attach_gpx", "adopt_gpx", "RouteData"]                   # the GPS route (see attach_gpx)
__all__ += ["resolve_time_zone", "TimeZoneProblem", "NO_ZONE_RULES_SENTENCE"]      # the zone of the clock times (--tz)
__all__ += ["RouteState", "route_state", "adopt_route_state", "route_shift_s", "set_route_shift", "follow_saved_shift", "saved_shifts", "route_speed_track", "MAX_ROUTE_SHIFT_S"]     # its time shift (see set_route_shift)

TZ = "UTC"
IMU_MAX_ROWS = 2_000_000                # an IMU table with more rows (about 5 hours at 110 Hz) is not read: its tracks would need most of a GB
IMU_CHUNK_BYTES = 40 * 1024 * 1024      # the signals parser takes at most 50 MB, 2,000,000 rows and 4,000,000 numbers per file: the IMU table is handed over in pieces below that
IMU_PIECE_CELLS = 500_000               # ... and in pieces of at most this many numbers (rows x columns), so that the loading bar gets a real step, and a cancel an answer, after every piece
INTERVAL_KINDS = ("fixations", "saccades", "blinks")
DEFAULT_GAZE_MAX_AGE_MS = 50.0       # a gaze sample older than this is not "the gaze at that moment" (the table runs at 200 Hz: one sample is 5 ms)


class LoadError(Exception):
    """The recording cannot be used. The message is the plain sentence of the existing code (what is wrong and what to do)."""


class LoadCancelled(Exception):
    """The caller's `cancelled()` said stop: raised between the steps of `load` (a table that is being read cannot be interrupted: the parsers of `gazewake` have no hook)."""


@dataclass
class Recording:
    path: str
    label: str
    rid: str
    start_ns: int
    start_iso: str
    duration_ms: float
    width: int
    height: int
    fps: float
    frame_ms: array.array
    gaze: Gaze
    fixations: Intervals
    saccades: Intervals
    blinks: Intervals
    events: list
    tracks: list
    video: zipmember.StoredMember
    notes: list = field(default_factory=list)
    session: Session | None = None
    route: RouteData | None = None                  # the phone GPS route (times in ms from t0), None when there is none or the file could not be used
    route_note: str = ""                            # one plain sentence about the route: why there is none, or why it is shown for reference only (no overlap in time, one position); "" otherwise
    annotations_dir: str | None = None              # the folder `load` was given for the browser viewer's files (saved time shifts); None = the program's own folder
    tz_note: str = ""                               # one plain sentence when the clock zone asked for could not be used and UTC is shown instead (see resolve_time_zone); "" otherwise

    @property
    def n_frames(self) -> int:
        return len(self.frame_ms)

    def frame_index_at(self, ms: float) -> int:
        """The video frame shown at time `ms`: the latest frame that is not later (the first frame before the start, the last after the end)."""
        i = bisect.bisect_right(self.frame_ms, ms + 1e-6) - 1
        return 0 if i < 0 else min(i, len(self.frame_ms) - 1)

    def gaze_index_at(self, ms: float) -> int | None:
        """The latest gaze sample that is not later than `ms`; None before the first sample."""
        i = bisect.bisect_right(self.gaze.t_ms, ms) - 1
        return i if i >= 0 else None

    def gaze_at(self, ms: float, max_age_ms: float = DEFAULT_GAZE_MAX_AGE_MS):
        """(x, y, worn, blink) of the gaze sample at time `ms`, or None when there is none that is not older than `max_age_ms`. `blink` is False when the export
        has no blink column. Positions are scene-camera pixels and may be NaN."""
        i = self.gaze_index_at(ms)
        if i is None or ms - self.gaze.t_ms[i] > max_age_ms:
            return None
        g = self.gaze
        return g.x[i], g.y[i], bool(g.worn[i]), bool(g.blink[i]) if g.blink is not None else False

    def interval_at(self, kind: str, ms: float) -> int | None:
        """Row of the fixation / saccade / blink that contains time `ms` (start <= ms <= end); None when none does."""
        if kind not in INTERVAL_KINDS:
            raise ValueError(f"unknown kind {kind!r}; use one of {INTERVAL_KINDS}")
        iv = getattr(self, kind)
        i = bisect.bisect_right(iv.t0_ms, ms) - 1
        return i if i >= 0 and ms <= iv.t1_ms[i] else None

    def track(self, track_id: str) -> Track | None:
        return next((t for t in self.tracks if t.id == track_id), None)


def find_recordings(folder: str):
    """The recordings below a folder, as the browser viewer lists them (gazewake.library.scan): entries with rid, label and zip_path."""
    try:
        return library.scan(folder)
    except library.LibraryError as e:
        raise LoadError(str(e)) from None


def _imu_pieces(f, header_cols: int, cells: int | None = None):
    """The lines of the IMU table in pieces, each with the header line in front: at most `cells` numbers (rows x columns; default IMU_PIECE_CELLS, never more than the
    4,000,000 that `gazewake.signals` accepts from one file) and IMU_CHUNK_BYTES bytes. A table that fits in one piece is handed over whole, as it was before."""
    header = b""
    for line in f:
        if line.strip():
            header = line
            break
    if not header:
        return
    rows_per_piece = max(1000, min(signal_files.MAX_CELLS, IMU_PIECE_CELLS if cells is None else cells) // max(1, header_cols) - 1000)
    lines, size = [], 0
    for line in f:
        if not line.strip():
            continue
        lines.append(line)
        size += len(line)
        if len(lines) >= rows_per_piece or size >= IMU_CHUNK_BYTES:
            yield header + b"".join(lines)
            lines, size = [], 0
    if lines:
        yield header + b"".join(lines)


def _imu_tracks(zip_path: str, start_ns: int, check=None, progress=None, cells: int | None = None) -> tuple[list, list]:
    """The columns of imu.csv as tracks, read by the existing signals parser (the session does not read the IMU table). The table is parsed in pieces (IMU_PIECE_CELLS
    numbers each; the parser takes at most 4,000,000 from one file, which a table of more than about 30 minutes at 110 Hz exceeds) and the pieces are joined (same parser,
    same rules for every piece). Returns (tracks, plain notes). `check()` is called before each piece and may raise. `progress(bytes_done, bytes_total, rows_done)` is called
    after each piece: the real share of the table that is read (bytes of the table, not time), which is what the loading bar shows. `cells`: the size of a piece (default IMU_PIECE_CELLS).

    The result is the one that the table gave when it was read in pieces of 4,000,000 numbers: the parser calls data that come faster than every 5 seconds lines with no
    spacing (`signals.MIN_STEP_MS`), so every piece agrees about that for an IMU table; and when the small pieces disagree about which columns exist (a column that has
    no numbers for the first few minutes, or text in a later piece) the table is read again in the big pieces, as before."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if n.replace("\\", "/").rsplit("/", 1)[-1].lower() == "imu.csv" and not library.is_archive_junk(n)]
            if len(names) != 1:
                return [], []
            total = max(1, zf.getinfo(names[0]).file_size)
            with zf.open(names[0]) as f:
                cols = f.readline().count(b",") + 1
            pieces_parsed = []
            rows = consumed = 0
            with zf.open(names[0]) as f:
                for piece in _imu_pieces(f, cols, cells):
                    if check is not None:
                        check()
                    one = signal_files.parse_signals(piece, TZ, name="imu")
                    rows += one.rows
                    if rows > IMU_MAX_ROWS:
                        return [], [f"The IMU table has more than {IMU_MAX_ROWS:,} rows, so the movement signals are not shown."]
                    pieces_parsed.append(one)
                    try:
                        consumed = f.tell()                                          # how far the unzipped table is read (the header counts once, the end of the table is exactly `total`)
                    except (OSError, ValueError):
                        consumed += len(piece)
                    if progress is not None:
                        progress(min(consumed, total), total, rows)
    except signal_files.SignalError as e:
        return [], [f"The IMU table could not be used, so the movement signals are not shown. {e}"]
    except (zipfile.BadZipFile, OSError):
        return [], ["The IMU table could not be read."]
    if not pieces_parsed:
        return [], []
    small = min(signal_files.MAX_CELLS, IMU_PIECE_CELLS if cells is None else cells) < signal_files.MAX_CELLS          # pieces smaller than the parser's own limit
    if small and len(pieces_parsed) > 1 and any([t.id for t in one] != [t.id for t in pieces_parsed[0]] for one in pieces_parsed[1:]):
        return _imu_tracks(zip_path, start_ns, check, progress, signal_files.MAX_CELLS)                                 # the pieces disagree: read it as it was read before
    notes: list[str] = []
    ids = [t.id for t in pieces_parsed[0]]
    for one in pieces_parsed[1:]:                                                    # a column that is a number in one piece and text in another is dropped
        ids = [i for i in ids if any(t.id == i for t in one)]
    if len(ids) != len(pieces_parsed[0]):
        notes.append("Some IMU columns changed their kind inside the table, so they are not shown.")
    t_ns = array.array("q")
    for one in pieces_parsed:
        t_ns.extend(one.t_ns)
    t_ms = array.array("d", ((ns - start_ns) / 1e6 for ns in t_ns))                 # one time axis for all columns of the file
    tracks = []
    for i in ids:
        parts = [next(t for t in one if t.id == i) for one in pieces_parsed]
        first = parts[0]
        v = parts[0].v if len(parts) == 1 else array.array("d")
        if len(parts) > 1:
            for part in parts:
                v.extend(part.v)
        tracks.append(Track(id=first.id, group="IMU", label=first.label, unit=first.unit, kind=first.kind, dt_ms=first.dt_ms, t_ms=t_ms, v=v, source=EYE_SOURCE,
                            align=ALIGN_EYE, description=first.description))
    return tracks, notes


def _table_sizes(zip_path: str) -> dict:
    """Uncompressed size in bytes of the tables of a zip by lower-case file name (for the progress of a load; {} when the zip cannot be listed)."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            return {i.filename.replace("\\", "/").rsplit("/", 1)[-1].lower(): i.file_size for i in zf.infolist() if not i.is_dir()}
    except (zipfile.BadZipFile, OSError):
        return {}


DEFAULT_ANNOTATIONS_DIR: list = [None]            # the folder that `load` looks for saved time shifts in when it is not given one (set by `--annotations-dir`; None = the program's own folder)


def set_annotations_dir(folder) -> None:
    """The folder of the browser viewer's own files (marks, time shifts) for every later `load`; None = the default folder (annotations.default_folder())."""
    DEFAULT_ANNOTATIONS_DIR[0] = folder if folder is None else str(folder)


NO_ZONE_RULES_SENTENCE = "This PC offers no time zone rules that GazeWake can use, so the clock times are in UTC, not in local time."


class TimeZoneProblem(ValueError):
    """The zone given with --tz is not a zone name that this PC knows. The message is one plain sentence (the one of `gazewake.timeutil`)."""


def resolve_time_zone(requested: str | None = None) -> tuple[str, str]:
    """(zone, note): the zone of the clock times and, when the zone asked for could not be used, the one plain sentence that says the times are UTC instead.
    `requested` None = the default of the browser viewer's command line (gazewake.server.DEFAULT_TZ, taken from there, never copied). "UTC" is built in and always works.
    An unknown zone name raises TimeZoneProblem. A PC without time zone rules (timeutil needs the Windows library icu.dll; both an unknown name and a missing library are
    a TimeZoneError, so a zone that is certainly valid, the default one, is tried to tell them apart) gives ("UTC", NO_ZONE_RULES_SENTENCE): the program goes on in UTC and says so."""
    from gazewake import server
    zone = server.DEFAULT_TZ if requested is None else str(requested).strip()
    if zone == "UTC":
        return zone, ""
    try:
        timeutil.validate_tz(zone)
        return zone, ""
    except Exception as problem:                                                      # noqa: BLE001 - a TimeZoneError, or whatever a broken time zone service raises
        refused = problem
    try:
        timeutil.validate_tz(server.DEFAULT_TZ)                                      # a valid name: if this fails too, the PC has no rules at all
    except Exception:                                                                 # noqa: BLE001
        return "UTC", NO_ZONE_RULES_SENTENCE
    if isinstance(refused, timeutil.TimeZoneError):
        raise TimeZoneProblem(str(refused)) from None
    raise TimeZoneProblem(f"The time zone '{zone[:40]}' cannot be used on this PC.") from None


def apply_saved_shifts(session, annotations_dir=None) -> list:
    """Put the time shifts that the person saved for this recording (the file alignment_<key>.json in the annotations folder, written by the browser viewer) into
    `session`, exactly as the web server does when it opens a recording (server.default_session_factory), and return plain sentences for the recording's notes.
    The folder is `annotations_dir`, else the default one of the program (annotations.default_folder: GAZEWAKE_HOME, else %LOCALAPPDATA%\\GazeWake\\annotations).
    A recording without an identifier has no file name to keep shifts under: it gets no shifts and the sentence says so. A shifts file that cannot be read gives
    a sentence and no shifts, never a recording that does not open. Only signals that do not run on the eye tracker's clock are shifted (an imported signals file,
    the phone route); the video, the gaze, the pupil and the IMU never are, so the times of a mark never change with a shift."""
    from gazewake import alignment, annotations
    from gazewake.server import store_key_source
    try:
        key = annotations.store_key(store_key_source(session))
    except (annotations.StoreError, ValueError):
        return ["This recording has no identifier, so no saved time shifts can be looked up for it and none are applied."]
    try:
        folder = annotations_dir if annotations_dir is not None else (DEFAULT_ANNOTATIONS_DIR[0] or annotations.default_folder())
    except annotations.StoreError as e:
        return [f"The saved time shifts could not be looked up, so none are applied. {e}"]
    return list(alignment.apply_saved_shifts(session, folder, key))


MAX_DB_LEVELS = 8                       # how many folders above the zip are looked at for the database
NETWORK_ZIP_SENTENCE = ("The recording is on a network, and GazeWake only opens recordings that are on this PC (Windows would contact the other computer, and recordings "
                        "are personal data), so copy the zip file to a drive in this PC and open that copy.")
NETWORK_LINK_SENTENCE = ("The recording is a link to a place on a network, and GazeWake only opens recordings that are on this PC (Windows would contact the other computer, and "
                         "recordings are personal data), so copy the zip file itself to a drive in this PC and open that copy.")


def require_local_zip(zip_path) -> None:
    """LoadError (one plain sentence) when the zip is on a network, or is a link to a file on a network. The text of the path is judged first and the file system is not
    asked for a network path: not for the zip, not for a folder above it (Windows would contact the other computer and may send the user's sign-in). A link is read
    only as a link (`localpath.link_points_to_network`: one lstat on a path that is local by its text). A drive letter that is a share the user connected is not refused."""
    if localpath.is_network_path(zip_path):
        raise LoadError(NETWORK_ZIP_SENTENCE)
    text = str(zip_path)
    try:
        full = os.path.abspath(text)                                                 # (text only, no disk: it matters for a relative path while the program runs in a folder on a network)
    except (OSError, ValueError):
        full = text
    if localpath.is_network_path(full):
        raise LoadError(NETWORK_ZIP_SENTENCE)
    if localpath.link_points_to_network(text):                                       # (a local text, a link that leads to a network: the old two-line wording of localpath is not shown)
        raise LoadError(NETWORK_LINK_SENTENCE)


def find_database(zip_path) -> str | None:
    """The Urban Heat database that belongs to a recording, found the way the browser viewer finds it (`library.find_db`: `<folder>/database/build/urban_heat.sqlite` or the same one
    level up), but starting from the zip: the folder of the zip and up to MAX_DB_LEVELS folders above it, the nearest one wins. None when there is none (or the folders cannot be read),
    and None for a zip on a network, without asking the file system anything (the text of the path decides: see `require_local_zip`)."""
    if localpath.is_network_path(zip_path):
        return None
    try:
        folder = os.path.dirname(os.path.abspath(str(zip_path)))
    except (OSError, ValueError):
        return None
    if localpath.is_network_path(folder):                                            # a relative path while the program's own folder is on a network
        return None
    for _ in range(MAX_DB_LEVELS):
        try:
            found = library.find_db(folder)
        except (library.LibraryError, OSError):
            found = None
        if found:
            return found
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None


def load(zip_path, *, label: str | None = None, signals=(), imu: bool = True, progress=None, cancelled=None, annotations_dir=None, gpx_path=None,
         tz: str | None = None, tz_note: str = "", db_path=None) -> Recording:
    """Open one eye-tracker export (a .zip file) and read its tables. Raises LoadError with a plain sentence when the export cannot be used.
    `signals`: CSV files with extra signals (gazewake/signals.py); their tracks join `tracks`. `imu`: also read the IMU table into tracks.
    `annotations_dir`: where the browser viewer keeps its files for this recording (the saved time shifts are read from there; default: the program's own folder).
    `tz`: the zone of the clock times (the session's, as `--tz` of the browser viewer; default TZ = "UTC", which needs no time zone rules from the PC); `tz_note`: the plain
    sentence to show when the zone that was asked for could not be used (see `resolve_time_zone`), kept in `rec.tz_note`.
    `db_path`: the Urban Heat database (urban_heat.sqlite; see `find_database`): its wristband (heart rate, skin temperature ...), air sensor and weather columns join `tracks`,
    as in the browser viewer; a database that cannot be used never stops the recording from opening (the session says why in `notes`).
    `gpx_path`: a GPS route file (GPX) of the phone, attached as `gazewake/server.py` attaches it (`Session.open(gpx_path=...)`: same reader, same sentences, same time
    alignment); `rec.route` holds the route (None when the file gives none: a file that is not readable or has no usable position) and `rec.route_note` says why, in one
    plain sentence. A route with one usable position, or one that does not overlap the recording in time, is kept for reference (the web viewer shows it too, with a
    note): `rec.route` holds it and `rec.route_note` says that it is for reference only. A GPS file never stops the recording from opening.

    `progress(fraction, text, rows, nbytes)` (optional) is called after each step: the share of the work that is done (0..1, by the size of the tables), a plain
    sentence about the step that comes next, and the rows and bytes of the tables read so far. The steps are the ones the existing code has (it has no hook inside a
    table): the gaze and eye-state tables together are the longest, and no report is made while they are read (the existing reader, `Session.open`, has no hook: the
    bar stands at the start of that step until it is done). The movement (IMU) table is the exception: it is parsed in pieces (IMU_PIECE_CELLS numbers each) and a report
    is made after every piece, with the REAL share of its bytes that is parsed (text "Reading the movement (IMU) table - 37 %"). `cancelled()` (optional) is asked
    between the steps and before each piece of the IMU table, so a cancel in that table is answered within one piece; when it answers True `LoadCancelled` is raised (the
    table of the gaze and the eye states is read to its end first).

    A zip on a network (or a link to one) is refused first of all with a LoadError, before the first step is reported, before `cancelled` is asked and before anything is
    asked of the file system: the listing of the tables below, for the bar, would open the zip (see `require_local_zip`)."""
    require_local_zip(zip_path)
    watch = progress is not None or cancelled is not None
    sizes = _table_sizes(str(zip_path)) if watch else {}
    gaze_work = sizes.get("gaze.csv", 0) + sizes.get("3d_eye_states.csv", 0) + sizes.get("world_timestamps.csv", 0)
    imu_work = sizes.get("imu.csv", 0) if imu else 0
    small_work = 1_000_000                                                           # the small tables and the checks, as bytes of work
    total = max(1, gaze_work + imu_work + small_work)
    done = [0]

    def check() -> None:
        if cancelled is not None and cancelled():
            raise LoadCancelled()

    def step(work: int, text: str, rows: int) -> None:
        check()
        done[0] += work
        if progress is not None:
            progress(min(1.0, done[0] / total), text, rows, done[0])

    step(0, "Reading the gaze and eye-state tables", 0)
    gpx_refused = _gpx_on_network(gpx_path)                                          # a GPS file on a network is not read (the web program refuses it at start)
    try:
        entry = library.make_entry(zip_path, label=label, db_path=None if db_path is None else str(db_path), signals=tuple(str(s) for s in signals))
        session = Session.open(entry.zip_path, tz=TZ if tz is None else tz, label=entry.label, rid=entry.rid, db_path=entry.db_path, signals=entry.signals, gpx_path=None if gpx_refused else gpx_path)
    except (NeonError, timeutil.TimeZoneError, library.LibraryError) as e:
        raise LoadError(str(e)) from None
    neon = session.neon
    frame_ms = neon.world_ms()
    gaze = neon.gaze()
    rows = len(gaze.t_ms) + len(frame_ms)
    step(gaze_work, "Reading the fixations, saccades, blinks and events", rows)
    span = frame_ms[-1] - frame_ms[0]
    fps = (len(frame_ms) - 1) * 1000.0 / span if len(frame_ms) > 1 and span > 0 else float(neon.video_info.get("fps") or 0.0)
    fixations, saccades, blinks, events = neon.intervals("fixations"), neon.intervals("saccades"), neon.intervals("blinks"), neon.events()
    for note in apply_saved_shifts(session, annotations_dir):                       # as the web server does: the tracks sit where the browser viewer shows them
        session.add_note(note)
    tracks, notes = list(session.effective_tracks()), list(session.notes)
    route, route_note = _route_after_load(session, neon.duration_ns / 1e6, gpx_path is not None, gpx_refused, notes)
    if route_note:                                                                   # a route that is only for reference (or none) has no speed signal in this recording: as `attach_gpx` leaves it out
        tracks = [t for t in tracks if t.id != ROUTE_SPEED_ID]
    rows += len(fixations.t0_ms) + len(saccades.t0_ms) + len(blinks.t0_ms) + len(events)
    step(small_work, "Reading the movement (IMU) table", rows)
    if imu:
        rows_before, work_before = rows, done[0]

        def imu_progress(read: int, whole: int, parsed: int) -> None:                # after every piece of the IMU table: the REAL share of its bytes that is parsed
            if progress is not None:
                share = min(1.0, read / max(1, whole))
                progress(min(1.0, (work_before + imu_work * share) / total), f"Reading the movement (IMU) table - {int(share * 100)} %", rows_before + parsed, int(work_before + imu_work * share))

        imu_tracks, imu_notes = _imu_tracks(entry.zip_path, neon.start_ns, check, imu_progress)
        tracks += imu_tracks
        notes += imu_notes
        rows += len(imu_tracks[0].t_ms) if imu_tracks else 0
    step(imu_work, "Preparing the signals", rows)
    return Recording(
        path=str(zip_path), label=session.label, rid=session.rid, start_ns=neon.start_ns, start_iso=timeutil.ns_to_iso(neon.start_ns),
        duration_ms=neon.duration_ns / 1e6, width=gaze.width_px, height=gaze.height_px, fps=fps, frame_ms=frame_ms, gaze=gaze,
        fixations=fixations, saccades=saccades, blinks=blinks, events=events,
        tracks=tracks, video=neon.video, notes=notes, session=session, route=route, route_note=route_note,
        annotations_dir=None if annotations_dir is None else str(annotations_dir), tz_note=tz_note)


# ---------------------------------------------------------------------------------------------------------------------------------- the GPS route
NETWORK_GPX_SENTENCE = "The GPS file is on a network, so it was not used. Copy it to this PC and open it from there."
NO_POSITIONS_SENTENCE = "The GPS file has no usable positions, so no route is shown."
ONE_POSITION_SENTENCE = "The GPS file has only one usable position, so no route line can be drawn."
NO_OVERLAP_SENTENCE = "The GPS track does not overlap this recording. Check that the GPS data belong to this recording and that their times are UTC."
NO_OVERLAP_SHIFTED_SENTENCE = "The GPS track does not overlap this recording, even with the time shift that was saved for it. Check that the GPS data belong to this recording."
NO_OVERLAP_PREFIX = "The GPS track does not overlap"
REFERENCE_HINT = " It is shown for reference only. If the phone clock is wrong, set the route shift below."
MAX_ROUTE_SHIFT_S = 3600.0                    # alignment.MAX_SHIFT_S (a test compares them)
SPEED_LABEL = "Phone GPS: speed (one value per second)"                  # the words of the session's own speed track (a test compares them)
SPEED_DESCRIPTION = "Walking speed from the phone GPS, one value per second where the phone gave one."
_STALE_SHIFT_NOTE = re.compile(r"^\d+ saved time shifts? belongs? to signals that are not loaded now")   # the load-time sentence of alignment.apply_saved_shifts (a count: it goes stale)


@dataclass
class GpxResult:
    """What `attach_gpx` found. `route`: the route to show (None when the file gives none: then the route that was there before stays). `sentence`: one plain sentence;
    with no route it says why there is none, with a route it is "" or says that the route is shown for reference only (one usable position, or no overlap in time with the
    recording: the phone clock may be wrong, see `set_route_shift`). `notes`: the sentences of the existing code about the file (skipped points, stray fixes ...) that are
    new; `adopt_gpx` keeps them only when the route is adopted. `track` / `track_data`: the phone speed as a signal (session `Track`, and the `scale.TrackData` with its
    pyramid, built on the thread that read the file), None when the route holds no speed."""
    route: RouteData | None
    sentence: str = ""
    notes: list = field(default_factory=list)
    track: Track | None = None
    track_data: object = None


def _gpx_on_network(gpx_path) -> bool:
    if gpx_path is None:
        return False
    try:
        localpath.require_local(str(gpx_path), "The GPS file")
    except localpath.NetworkPathError:
        return True
    return False


def _route_data(session) -> RouteData | None:
    """The route of the session as the Qt front end holds it: times in ms from the start of the recording (the same numbers as the web page's route_json), shifted
    like the web page shows it (`effective_route`). Latitude, longitude, speed and accuracy are the session's own arrays, shared and not copied; only the times are new."""
    r = session.effective_route() or session.route                                      # (a shift snapshot built before the route came has none: the route itself then)
    if r is None or len(r.t_ns) == 0:
        return None
    start = session.neon.start_ns
    return RouteData(t_ms=array.array("d", ((t - start) / 1e6 for t in r.t_ns)), lat=r.lat, lon=r.lon, speed_ms=r.speed_ms, hacc_m=r.hacc_m)


def _first_part(sentence: str) -> str:
    """The sentence without its advice ("Check that the GPS data belong to this recording ..."): the status line of a narrow panel is short, and the whole sentence stays in
    the notes (and the tool tip)."""
    return sentence.partition(" Check that")[0]


def _judge_route(route: RouteData, duration_ms: float, notes, shifted: bool = False) -> tuple[RouteData | None, str]:
    """(route, sentence). (None, sentence) when no position is usable at all. A route that can be shown only for reference comes back WITH its sentence: one usable
    position ("no route line can be drawn"), or no overlap in time with the recording (the existing code's own sentence for that is taken from `notes` when it is there;
    with a time shift in force (`shifted`) that sentence, which was worked out on the times of the file as they are, would be wrong, so a sentence of our own says it;
    both end with the hint that the phone clock may be wrong). A route that overlaps the recording comes back with ""."""
    clean = clean_route(route.t_ms, route.lat, route.lon)
    if clean is None:
        return None, NO_POSITIONS_SENTENCE
    if clean.n < 2:
        return route, ONE_POSITION_SENTENCE
    if overlap_state(clean.t[0], clean.t[clean.n - 1], duration_ms) != "overlap":
        if shifted:
            return route, _first_part(NO_OVERLAP_SHIFTED_SENTENCE) + REFERENCE_HINT
        return route, _first_part(next((s for s in notes if s.startswith(NO_OVERLAP_PREFIX)), NO_OVERLAP_SENTENCE)) + REFERENCE_HINT
    return route, ""


def _route_after_load(session, duration_ms: float, gpx_given: bool, gpx_refused: bool, notes: list) -> tuple[RouteData | None, str]:
    """(route, sentence) of a freshly opened session. With no route, a sentence that the notes do not hold yet is added to `notes`; a route that is shown for reference
    only keeps its sentence in `rec.route_note` (the notes hold the existing code's own words about it)."""
    if gpx_refused:
        sentence = NETWORK_GPX_SENTENCE
    else:
        route = _route_data(session)
        if route is not None:
            route, sentence = _judge_route(route, duration_ms, notes, bool(session.offsets_s.get("route")))
            if route is not None:
                return route, sentence
        elif gpx_given:                                                                  # the existing reader said why, or the file had no usable points
            sentence = next((s for s in notes if s.startswith("The GPS file")), NO_POSITIONS_SENTENCE)
        else:
            return None, ""
    if sentence not in notes:
        notes.append(sentence)
    return None, sentence


def _new_notes(before: list, after: list) -> list:
    """The sentences of `after` that `before` does not have (as a multiset: a sentence that was there twice and is there three times counts once)."""
    pool = list(before)
    out = []
    for s in after:
        if s in pool:
            pool.remove(s)
        else:
            out.append(s)
    return out


def attach_gpx(rec: Recording, gpx_path, annotations_dir=None) -> GpxResult:
    """Read a GPS route file (GPX) for an OPEN recording (the menu action "Open GPS route"), with the existing reader of the session (the one `Session.open(gpx_path=...)`
    runs), and return what it found. The time shift that the person saved for the phone route (the browser viewer's Alignment tab) is applied to it, as `load(gpx_path=...)`
    and the web server apply it (`apply_saved_shifts`; `annotations_dir` as in `load`), and the route is judged on its shifted times: a phone clock that is 20 minutes
    off and was corrected by a saved shift gives a route, not "does not overlap". `annotations_dir` None takes the folder that `load` was given (`rec.annotations_dir`).
    Never raises: a file that is damaged, not a GPX, empty, on a network or without a usable position gives `route=None` and one plain sentence (the session is put back
    as it was, its notes too, so nothing of a refused file stays anywhere). A file with one usable position, or with positions that do not overlap the recording in time
    (a phone clock that is wrong), gives the route AND a sentence: it is shown for reference, and the shift of its clock can be set (`set_route_shift`). The recording
    itself is NOT changed (call `adopt_gpx` with the result, on the thread that owns it); the session is, so this must not run twice at once. It may run on a worker
    thread: a large file takes a while."""
    session = rec.session
    if session is None:
        return GpxResult(None, "This recording has no session to attach a GPS file to.")
    if _gpx_on_network(gpx_path):
        return GpxResult(None, NETWORK_GPX_SENTENCE)
    if annotations_dir is None:
        annotations_dir = rec.annotations_dir
    before_notes, before_route, before_walk = list(session.notes), session.route, session.walk
    before_raw = list(session._notes)                                                    # the notes the session keeps itself: `notes` adds the sentences about the shifts to them
    before_offsets, before_revision = session.offsets_s, session.alignment_revision

    def put_back() -> None:                                                              # the route first, then the shifts (a shift of "route" needs a route to be allowed)
        session.route, session.walk = before_route, before_walk
        session._notes = list(before_raw)                                                # a refused file leaves no sentence behind in the session
        try:
            session.set_offsets(before_offsets, revision=before_revision, drop_unknown=True)
        except ValueError:
            pass
    try:
        session._route_from_gpx(str(gpx_path))                                          # the shipped reader: parse, one fix per second, stray fixes, the overlap note
    except Exception:                                                                    # noqa: BLE001 - whatever a strange file does must not reach the window
        put_back()
        return GpxResult(None, "The GPS file could not be read.")
    read = _new_notes(before_notes, list(session.notes))
    if session.route is before_route:                                                    # nothing was attached: the reader said why, or the file had no usable points
        sentence = next((s for s in read if s.startswith("The GPS file")), NO_POSITIONS_SENTENCE)
        put_back()
        return GpxResult(None, sentence, read if sentence in read else read + [sentence])
    try:
        session._notes = [n for n in session._notes if not _STALE_SHIFT_NOTE.match(n)]  # "N saved shifts belong to signals that are not loaded now" counted the route: it is loaded now
        for note in apply_saved_shifts(session, annotations_dir):                       # the route has a clock of its own now: its saved shift counts
            session.add_note(note)
        route = _route_data(session)
        shifted = bool(session.offsets_s.get("route"))
        route, sentence = _judge_route(route, rec.duration_ms, read, shifted) if route is not None else (None, NO_POSITIONS_SENTENCE)
        if route is not None:
            track = None if sentence else route_speed_track(route)
            track_data = _speed_track_data(track)
    except Exception:                                                                    # noqa: BLE001 - as above
        put_back()
        return GpxResult(None, "The GPS file could not be read.")
    if route is None:
        put_back()                                                                       # the session keeps showing what rec.route shows
        return GpxResult(None, sentence, read if sentence in read else read + [sentence])
    fresh = _new_notes([n for n in before_notes if not _STALE_SHIFT_NOTE.match(n)], list(session.notes))
    return GpxResult(route, sentence, fresh, track, track_data)


def adopt_gpx(rec: Recording, result: GpxResult) -> None:
    """Put the result of `attach_gpx` into the recording. With a route: the route, its sentence (`route_note`: "" or "shown for reference only ..."), the new sentences of the
    reader (and not the stale count of saved shifts that did not belong to a loaded signal) and the speed signal. A result without a route changes nothing but `route_note`,
    and that only while there is no route at all (the sentence says why): the sentences of a file that was refused are not kept in the notes."""
    if result.route is None:
        if rec.route is None:
            rec.route_note = result.sentence
        return
    rec.notes[:] = [n for n in rec.notes if not _STALE_SHIFT_NOTE.match(n)]
    for s in result.notes:
        if s not in rec.notes:
            rec.notes.append(s)
    _set_route(rec, result.route, result.sentence, result.track)


def _set_route(rec: Recording, route: RouteData | None, sentence: str, track: Track | None) -> None:
    """The route, its sentence and its speed signal in the recording (the signal replaces the one that was there, or goes when there is none)."""
    rec.route, rec.route_note = route, sentence
    at = next((i for i, t in enumerate(rec.tracks) if t.id == ROUTE_SPEED_ID), None)
    if track is None:
        if at is not None:
            del rec.tracks[at]
    elif at is None:
        rec.tracks.append(track)
    else:
        rec.tracks[at] = track


# ---------------------------------------------------------------------------------------------------------------------------------- the phone speed as a signal
def route_speed_track(route: RouteData | None) -> Track | None:
    """The phone's speed along the route as a signal, the way the session builds it when it opens with a GPS file (`gps_speed_1hz`, group "Phone GPS", m/s, one value
    per fix): from the route as it is held here (times already shifted). None when no fix holds a speed. The arrays are the route's own, shared."""
    if route is None or not any(math.isfinite(v) for v in route.speed_ms):
        return None
    return Track(id=ROUTE_SPEED_ID, group="Phone GPS", label=SPEED_LABEL, unit="m/s", kind="line", dt_ms=None, t_ms=route.t_ms, v=route.speed_ms, source="phone GPS",
                 align=ALIGN_GPS, description=SPEED_DESCRIPTION)


def _speed_track_data(track: Track | None):
    """The `scale.TrackData` of a speed signal with its pyramid built (as `load_all` builds them), None for None."""
    if track is None:
        return None
    td = TrackData.from_track(track)
    td.build_pyramid()
    return td


# ---------------------------------------------------------------------------------------------------------------------------------- the clock of the route
@dataclass
class RouteState:
    """The route as the session holds it NOW, after a shift was set or the saved file was followed: `route` (times shifted; None when the recording has no route),
    `sentence` (as `GpxResult.sentence`: "" or why the route is for reference only), `shift_s` (the shift in force: + moves the route later on the timeline, as in the web
    viewer's Alignment tab), `track` / `track_data` (the speed signal, None while the route is for reference only or holds no speed). `ok` is False when what was asked
    was not done; `message` is then one plain sentence about why (and with `ok` True it says what was done)."""
    route: RouteData | None
    sentence: str = ""
    shift_s: float = 0.0
    track: Track | None = None
    track_data: object = None
    ok: bool = True
    message: str = ""


class _ShiftProblem(Exception):
    """The shifts file of this recording cannot be located; the message is the plain sentence."""


def _shift_place(session, annotations_dir=None) -> tuple:
    """(folder, key) of the alignment file of this recording: where the browser viewer keeps the time shifts (the same rule as `apply_saved_shifts`)."""
    from gazewake import annotations
    from gazewake.server import store_key_source
    try:
        key = annotations.store_key(store_key_source(session))
    except (annotations.StoreError, ValueError):
        raise _ShiftProblem("This recording has no identifier, so no time shift can be saved for it.") from None
    try:
        folder = annotations_dir if annotations_dir is not None else (DEFAULT_ANNOTATIONS_DIR[0] or annotations.default_folder())
    except annotations.StoreError as e:
        raise _ShiftProblem(f"The folder for the saved time shifts cannot be used. {e}") from None
    return folder, key


def route_shift_s(rec: Recording) -> float:
    """The shift of the route's clock that is in force now, in seconds (0 for none; + moves the route later on the timeline)."""
    return float(rec.session.offsets_s.get("route", 0.0)) if rec.session is not None else 0.0


def route_state(rec: Recording) -> RouteState:
    """The route of the session as it is now (see RouteState), worked out from the session: its times, the sentence about it and the speed signal. Does not change the
    recording (`set_route_shift` and the caller of `follow_saved_shift` put it in)."""
    session = rec.session
    route = _route_data(session) if session is not None else None
    if route is None:
        return RouteState(None, "", route_shift_s(rec))
    shifted = bool(session.offsets_s.get("route"))
    route, sentence = _judge_route(route, rec.duration_ms, session.notes, shifted)
    track = None if sentence or route is None else route_speed_track(route)
    return RouteState(route, sentence, route_shift_s(rec), track, _speed_track_data(track))


def adopt_route_state(rec: Recording, state: RouteState) -> None:
    """Put a RouteState into the recording (the route, its sentence and its speed signal), on the thread that owns it."""
    _set_route(rec, state.route, state.sentence, state.track)


def follow_saved_shift(rec: Recording, annotations_dir=None) -> bool:
    """Look at the saved time shifts again and make the session hold what the file holds, as the web server does on the way to every answer (`alignment.follow_file`:
    cheap when nothing changed, never raises). True when the session's shifts changed (the caller then asks `route_state` and shows it)."""
    from gazewake import alignment
    session = rec.session
    if session is None:
        return False
    try:
        folder, key = _shift_place(session, rec.annotations_dir if annotations_dir is None else annotations_dir)
    except _ShiftProblem:
        return False
    return bool(alignment.follow_file(session, folder, key))


def saved_shifts(rec: Recording, annotations_dir=None) -> dict:
    """The time shifts that the viewer's own file holds for this recording now, source name -> seconds ("route" is the line on the map), also those for signals
    that are not attached yet. {} when there are none or they cannot be read. Never raises."""
    from gazewake import alignment
    session = getattr(rec, "session", None)
    if session is None:
        return {}
    try:
        folder, key = _shift_place(session, rec.annotations_dir if annotations_dir is None else annotations_dir)
        document = alignment.shared_store(folder, key).document()
    except (_ShiftProblem, alignment.StoreError, ValueError, OSError):
        return {}
    return {name: float(x) for name, x in document["offsets_s"].items() if x}


def signed_seconds(x: float) -> str:
    """'+20 s', '-1.5 s', 'no shift' (whole milliseconds, like the Alignment tab)."""
    x = round(x, 3) + 0.0
    return "no shift" if x == 0 else f"{x:+.3f}".rstrip("0").rstrip(".") + " s"


def set_route_shift(rec: Recording, seconds, annotations_dir=None) -> RouteState:
    """Set the shift of the phone route's clock (`seconds`: + moves the route and its speed signal later on the timeline, - earlier; 0 takes the shift away) and keep it,
    in the file of the browser viewer's Alignment tab: the same shipped store (`alignment.AlignmentStore`), the same revision check, so the viewer shows the shift made
    here and this one shows what the viewer saved. The shifts of the other sources in the file are not touched, and neither are the video, the gaze and the other
    clocks. The session, `rec.route`, `rec.route_note` and the speed signal in `rec.tracks` follow at once. Run it on the thread that owns `rec`.
    Never raises: when it cannot be done (no route, not a number, more than an hour, a file that cannot be written, the file changed in between) the answer has
    `ok=False` and a plain sentence, and what the session holds is what the file holds."""
    from gazewake import alignment
    session = rec.session
    fail, damaged = None, ""
    if session is None or session.route is None:
        fail = "There is no GPS route to shift."
    else:
        try:
            wanted = alignment.validate_offsets({"route": seconds}, allowed={"route"})
        except ValueError as e:
            fail = str(e)
    if fail is None:
        try:
            folder, key = _shift_place(session, rec.annotations_dir if annotations_dir is None else annotations_dir)
            with alignment.CHANGE_LOCK:                                                  # the file and the session change together
                store = alignment.shared_store(folder, key)
                told = store.load_note
                doc = store.document()
                if store.load_note and store.load_note != told:                           # the file was damaged since it was last read: it was set aside, the shifts start at zero
                    damaged = store.load_note
                offsets = {n: x for n, x in doc["offsets_s"].items() if n != "route"}    # every other shift in the file stays as it is (also those of sources this run does not have)
                try:
                    store.replace({**offsets, **wanted}, doc["revision"])
                except alignment.Conflict:
                    fail = "The time shifts were changed somewhere else and have been loaded again. Please set the route shift once more."
                alignment.bring_up_to_date(session, store.document())                    # the file is the truth: the session takes its shifts and revision
        except _ShiftProblem as e:
            fail = str(e)
        except (alignment.StoreError, ValueError, OSError) as e:
            fail = str(e) if isinstance(e, alignment.StoreError) else "The route shift could not be saved."
    state = route_state(rec)
    if fail is None:
        state.message = f"The route clock is shifted by {signed_seconds(state.shift_s)}. It is saved with the recording." if state.shift_s else "The route shift is removed."
    else:
        state.ok, state.message = False, fail
    if damaged:
        state.message = f"{state.message} {damaged}"
    if state.route is not None:
        adopt_route_state(rec, state)
    return state


@dataclass
class LoadedRecording:
    """A recording together with the signal tracks that the timeline draws, all built (on the loader's worker thread): `tracks` are `scale.TrackData`, the tracks of
    the export, the IMU columns and the one derived from the gaze table, each with its pyramid."""
    rec: Recording
    tracks: list
    pyramid_bytes: int = 0
    seconds: float = 0.0


def load_all(zip_path, *, label: str | None = None, signals=(), imu: bool = True, progress=None, cancelled=None, annotations_dir=None, gpx_path=None,
             tz: str | None = None, tz_note: str = "", db_path=None) -> LoadedRecording:
    """Everything the window needs from a zip, in one call that can run on any thread: `load` (the tables), then the `TrackData` of every track, the speed of the
    gaze and the pyramids that the timeline draws from. `progress(fraction, text, rows, nbytes)` and `cancelled()` as in `load` (the second part checks `cancelled`
    every few thousand rows); the tables take the first 65 % of the fraction, the tracks the rest by their number of samples."""
    import time
    started = time.perf_counter()
    first_part = 0.65

    seen_rows = [0]

    def scaled(fraction: float, text: str, rows: int, nbytes: int) -> None:
        seen_rows[0] = max(seen_rows[0], rows)
        progress(fraction * first_part, text, rows, nbytes)

    rec = load(zip_path, label=label, signals=signals, imu=imu, progress=scaled if progress is not None else None, cancelled=cancelled, annotations_dir=annotations_dir, gpx_path=gpx_path,
                tz=tz, tz_note=tz_note, db_path=db_path)

    def check() -> None:
        if cancelled is not None and cancelled():
            raise LoadCancelled()

    total = max(1, sum(len(t.t_ms) for t in rec.tracks) + len(rec.gaze.t_ms))
    done, out, nbytes = 0, [], 0
    rows = seen_rows[0] or len(rec.gaze.t_ms)
    for t in rec.tracks:
        check()
        if progress is not None:
            progress(first_part + (1.0 - first_part) * done / total, f"Preparing the signal '{t.label}'", rows, 0)
        td = TrackData.from_track(t)
        nbytes += td.build_pyramid(check).nbytes
        out.append(td)
        done += len(t.t_ms)
    check()
    if progress is not None:
        progress(first_part + (1.0 - first_part) * done / total, "Preparing the speed of the gaze", rows, 0)
    speed = gaze_speed(rec.gaze, check)
    nbytes += speed.build_pyramid(check).nbytes
    out.append(speed)
    if progress is not None:
        progress(1.0, "Done", rows, nbytes)
    return LoadedRecording(rec=rec, tracks=out, pyramid_bytes=nbytes, seconds=time.perf_counter() - started)
