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

The time zone is UTC: `gazewake.timeutil` needs the Windows library icu.dll for every other zone (a finding for the move to Linux and macOS), and the
Qt front end shows times from t0 anyway.
"""
from __future__ import annotations

import array
import bisect
import zipfile
from dataclasses import dataclass, field

from gazewake import library, localpath, timeutil, zipmember
from gazewake import signals as signal_files
from gazewake.neon import Gaze, Intervals, NeonError
from gazewake.session import ALIGN_EYE, EYE_SOURCE, Session, Track

from .route_geometry import RouteData, clean_route, overlap_state
from .scale import TrackData, gaze_speed

__all__ = ["Recording", "LoadedRecording", "load", "load_all", "find_recordings", "apply_saved_shifts", "set_annotations_dir", "LoadError", "LoadCancelled", "TZ", "IMU_MAX_ROWS"]
__all__ += ["GpxResult", "attach_gpx", "adopt_gpx", "RouteData"]                   # the GPS route (see attach_gpx)

TZ = "UTC"
IMU_MAX_ROWS = 2_000_000                # an IMU table with more rows (about 5 hours at 110 Hz) is not read: its tracks would need most of a GB
IMU_CHUNK_BYTES = 40 * 1024 * 1024      # the signals parser takes at most 50 MB, 2,000,000 rows and 4,000,000 numbers per file: the IMU table is handed over in pieces below that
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
    route_note: str = ""                            # one plain sentence about why there is no route, when a GPS file was given ("" otherwise)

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


def _imu_pieces(f, header_cols: int):
    """The lines of the IMU table in pieces, each with the header line in front: at most 4,000,000 numbers (rows x columns) and IMU_CHUNK_BYTES bytes, which is what
    `gazewake.signals` accepts from one file. A table that fits in one piece is handed over whole, as it was before."""
    header = b""
    for line in f:
        if line.strip():
            header = line
            break
    if not header:
        return
    rows_per_piece = max(1000, signal_files.MAX_CELLS // max(1, header_cols) - 1000)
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


def _imu_tracks(zip_path: str, start_ns: int, check=None) -> tuple[list, list]:
    """The columns of imu.csv as tracks, read by the existing signals parser (the session does not read the IMU table). A long table (more than about 30 minutes
    at 110 Hz) is more than the parser takes from one file, so it is parsed in pieces and the pieces are joined (same parser, same rules for every piece).
    Returns (tracks, plain notes). `check()` is called before each piece and may raise."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if n.replace("\\", "/").rsplit("/", 1)[-1].lower() == "imu.csv" and not library.is_archive_junk(n)]
            if len(names) != 1:
                return [], []
            with zf.open(names[0]) as f:
                cols = f.readline().count(b",") + 1
            pieces_parsed = []
            rows = 0
            with zf.open(names[0]) as f:
                for piece in _imu_pieces(f, cols):
                    if check is not None:
                        check()
                    one = signal_files.parse_signals(piece, TZ, name="imu")
                    rows += one.rows
                    if rows > IMU_MAX_ROWS:
                        return [], [f"The IMU table has more than {IMU_MAX_ROWS:,} rows, so the movement signals are not shown."]
                    pieces_parsed.append(one)
    except signal_files.SignalError as e:
        return [], [f"The IMU table could not be used, so the movement signals are not shown. {e}"]
    except (zipfile.BadZipFile, OSError):
        return [], ["The IMU table could not be read."]
    if not pieces_parsed:
        return [], []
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


def load(zip_path, *, label: str | None = None, signals=(), imu: bool = True, progress=None, cancelled=None, annotations_dir=None, gpx_path=None) -> Recording:
    """Open one eye-tracker export (a .zip file) and read its tables. Raises LoadError with a plain sentence when the export cannot be used.
    `signals`: CSV files with extra signals (gazewake/signals.py); their tracks join `tracks`. `imu`: also read the IMU table into tracks.
    `annotations_dir`: where the browser viewer keeps its files for this recording (the saved time shifts are read from there; default: the program's own folder).
    `gpx_path`: a GPS route file (GPX) of the phone, attached as `gazewake/server.py` attaches it (`Session.open(gpx_path=...)`: same reader, same sentences, same time
    alignment); `rec.route` holds the route (None when the file gives none: a file that is not usable, has fewer than two usable positions or does not overlap the
    recording) and `rec.route_note` says why, in one plain sentence. A GPS file never stops the recording from opening.

    `progress(fraction, text, rows, nbytes)` (optional) is called after each step: the share of the work that is done (0..1, by the size of the tables), a plain
    sentence about the step that comes next, and the rows and bytes of the tables read so far. The steps are the ones the existing code has (it has no hook inside a
    table): the gaze and eye-state tables together are the longest. `cancelled()` (optional) is asked between the steps and between the pieces of the IMU table;
    when it answers True `LoadCancelled` is raised (a table that is being read is read to its end first)."""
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
        localpath.require_local(str(zip_path), "The zip file")
        entry = library.make_entry(zip_path, label=label, signals=tuple(str(s) for s in signals))
        session = Session.open(entry.zip_path, tz=TZ, label=entry.label, rid=entry.rid, signals=entry.signals, gpx_path=None if gpx_refused else gpx_path)
    except localpath.NetworkPathError as e:
        raise LoadError(str(e)) from None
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
    rows += len(fixations.t0_ms) + len(saccades.t0_ms) + len(blinks.t0_ms) + len(events)
    step(small_work, "Reading the movement (IMU) table", rows)
    if imu:
        imu_tracks, imu_notes = _imu_tracks(entry.zip_path, neon.start_ns, check)
        tracks += imu_tracks
        notes += imu_notes
        rows += len(imu_tracks[0].t_ms) if imu_tracks else 0
    step(imu_work, "Preparing the signals", rows)
    return Recording(
        path=str(zip_path), label=session.label, rid=session.rid, start_ns=neon.start_ns, start_iso=timeutil.ns_to_iso(neon.start_ns),
        duration_ms=neon.duration_ns / 1e6, width=gaze.width_px, height=gaze.height_px, fps=fps, frame_ms=frame_ms, gaze=gaze,
        fixations=fixations, saccades=saccades, blinks=blinks, events=events,
        tracks=tracks, video=neon.video, notes=notes, session=session, route=route, route_note=route_note)


# ---------------------------------------------------------------------------------------------------------------------------------- the GPS route
NETWORK_GPX_SENTENCE = "The GPS file is on a network, so it was not used. Copy it to this PC and open it from there."
NO_POSITIONS_SENTENCE = "The GPS file has no usable positions, so no route is shown."
ONE_POSITION_SENTENCE = "The GPS file has only one usable position, so no route line can be drawn."
NO_OVERLAP_SENTENCE = "The GPS track does not overlap this recording. Check that the GPS data belong to this recording and that their times are UTC."
NO_OVERLAP_SHIFTED_SENTENCE = "The GPS track does not overlap this recording, even with the time shift that was saved for it. Check that the GPS data belong to this recording."


@dataclass
class GpxResult:
    """What `attach_gpx` found. `route`: the route to show (None when the file gives none: then the route that was there before stays). `sentence`: one plain sentence
    about why there is no route ("" when there is one). `notes`: the sentences of the existing code about the file (skipped points, stray fixes ...) that are new."""
    route: RouteData | None
    sentence: str = ""
    notes: list = field(default_factory=list)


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


def _judge_route(route: RouteData, duration_ms: float, notes, shifted: bool = False) -> tuple[RouteData | None, str]:
    """(the route, "") when it can be shown; else (None, one plain sentence): no usable position, one position, or no overlap in time with the recording (the
    existing code's own sentence for that is taken from `notes` when it is there; with a saved time shift in force (`shifted`) that sentence, which was worked out
    on the times of the file as they are, would be wrong, so a sentence of our own says it)."""
    clean = clean_route(route.t_ms, route.lat, route.lon)
    if clean is None:
        return None, NO_POSITIONS_SENTENCE
    if clean.n < 2:
        return None, ONE_POSITION_SENTENCE
    if overlap_state(clean.t[0], clean.t[clean.n - 1], duration_ms) != "overlap":
        if shifted:
            return None, NO_OVERLAP_SHIFTED_SENTENCE
        return None, next((s for s in notes if s.startswith("The GPS track does not overlap")), NO_OVERLAP_SENTENCE)
    return route, ""


def _route_after_load(session, duration_ms: float, gpx_given: bool, gpx_refused: bool, notes: list) -> tuple[RouteData | None, str]:
    """(route, sentence) of a freshly opened session; a sentence that the notes do not hold yet is added to `notes`."""
    if gpx_refused:
        sentence = NETWORK_GPX_SENTENCE
    else:
        route = _route_data(session)
        if route is not None:
            route, sentence = _judge_route(route, duration_ms, notes, bool(session.offsets_s.get("route")))
            if route is not None:
                return route, ""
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
    off and was corrected by a saved shift gives a route, not "does not overlap".
    Never raises: a file that is damaged, not a GPX, empty, on a network, with fewer than two usable positions, or that does not overlap the recording gives `route=None`
    and one plain sentence. The recording itself is NOT changed (call `adopt_gpx` with the result, on the thread that owns it); the session is, so this must not run twice
    at once, and a result without a route puts the session's route and shifts back as they were. It may run on a worker thread: a large file takes a while."""
    session = rec.session
    if session is None:
        return GpxResult(None, "This recording has no session to attach a GPS file to.")
    if _gpx_on_network(gpx_path):
        return GpxResult(None, NETWORK_GPX_SENTENCE)
    before_notes, before_route, before_walk = list(session.notes), session.route, session.walk
    before_offsets, before_revision = session.offsets_s, session.alignment_revision

    def put_back() -> None:                                                              # the route first, then the shifts (a shift of "route" needs a route to be allowed)
        session.route, session.walk = before_route, before_walk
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
        return GpxResult(None, sentence, read if sentence in read else read + [sentence])
    try:
        for note in apply_saved_shifts(session, annotations_dir):                       # the route has a clock of its own now: its saved shift counts
            session.add_note(note)
        route = _route_data(session)
        shifted = bool(session.offsets_s.get("route"))
        route, sentence = _judge_route(route, rec.duration_ms, read, shifted) if route is not None else (None, NO_POSITIONS_SENTENCE)
    except Exception:                                                                    # noqa: BLE001 - as above
        put_back()
        return GpxResult(None, "The GPS file could not be read.")
    if route is None:
        put_back()                                                                       # the session keeps showing what rec.route shows
        return GpxResult(None, sentence, read if sentence in read else read + [sentence])
    return GpxResult(route, "", _new_notes(before_notes, list(session.notes)))


def adopt_gpx(rec: Recording, result: GpxResult) -> None:
    """Put the result of `attach_gpx` into the recording: the route (when there is one) and the new sentences. A result without a route leaves the route that is
    there; `route_note` then says why the last file was not used only while there is no route at all."""
    for s in result.notes:
        if s not in rec.notes:
            rec.notes.append(s)
    if result.route is not None:
        rec.route, rec.route_note = result.route, ""
    elif rec.route is None:
        rec.route_note = result.sentence


@dataclass
class LoadedRecording:
    """A recording together with the signal tracks that the timeline draws, all built (on the loader's worker thread): `tracks` are `scale.TrackData`, the tracks of
    the export, the IMU columns and the one derived from the gaze table, each with its pyramid."""
    rec: Recording
    tracks: list
    pyramid_bytes: int = 0
    seconds: float = 0.0


def load_all(zip_path, *, label: str | None = None, signals=(), imu: bool = True, progress=None, cancelled=None, annotations_dir=None, gpx_path=None) -> LoadedRecording:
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

    rec = load(zip_path, label=label, signals=signals, imu=imu, progress=scaled if progress is not None else None, cancelled=cancelled, annotations_dir=annotations_dir, gpx_path=gpx_path)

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
