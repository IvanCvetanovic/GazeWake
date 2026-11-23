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

from .scale import TrackData, gaze_speed

__all__ = ["Recording", "LoadedRecording", "load", "load_all", "find_recordings", "LoadError", "LoadCancelled", "TZ", "IMU_MAX_ROWS"]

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


def load(zip_path, *, label: str | None = None, signals=(), imu: bool = True, progress=None, cancelled=None) -> Recording:
    """Open one eye-tracker export (a .zip file) and read its tables. Raises LoadError with a plain sentence when the export cannot be used.
    `signals`: CSV files with extra signals (gazewake/signals.py); their tracks join `tracks`. `imu`: also read the IMU table into tracks.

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
    try:
        localpath.require_local(str(zip_path), "The zip file")
        entry = library.make_entry(zip_path, label=label, signals=tuple(str(s) for s in signals))
        session = Session.open(entry.zip_path, tz=TZ, label=entry.label, rid=entry.rid, signals=entry.signals)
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
    tracks, notes = list(session.tracks), list(session.notes)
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
        tracks=tracks, video=neon.video, notes=notes, session=session)


@dataclass
class LoadedRecording:
    """A recording together with the signal tracks that the timeline draws, all built (on the loader's worker thread): `tracks` are `scale.TrackData`, the tracks of
    the export, the IMU columns and the one derived from the gaze table, each with its pyramid."""
    rec: Recording
    tracks: list
    pyramid_bytes: int = 0
    seconds: float = 0.0


def load_all(zip_path, *, label: str | None = None, signals=(), imu: bool = True, progress=None, cancelled=None) -> LoadedRecording:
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

    rec = load(zip_path, label=label, signals=signals, imu=imu, progress=scaled if progress is not None else None, cancelled=cancelled)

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
