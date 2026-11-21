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

__all__ = ["Recording", "load", "find_recordings", "LoadError", "TZ"]

TZ = "UTC"
INTERVAL_KINDS = ("fixations", "saccades", "blinks")
DEFAULT_GAZE_MAX_AGE_MS = 50.0       # a gaze sample older than this is not "the gaze at that moment" (the table runs at 200 Hz: one sample is 5 ms)


class LoadError(Exception):
    """The recording cannot be used. The message is the plain sentence of the existing code (what is wrong and what to do)."""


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


def _imu_tracks(zip_path: str, start_ns: int) -> tuple[list, list]:
    """The columns of imu.csv as tracks, read by the existing signals parser (the session does not read the IMU table). Returns (tracks, plain notes)."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if n.replace("\\", "/").rsplit("/", 1)[-1].lower() == "imu.csv" and not library.is_archive_junk(n)]
            if len(names) != 1:
                return [], []
            with zf.open(names[0]) as f:
                data = f.read(signal_files.MAX_BYTES + 1)                 # a lying size in the zip index cannot make this read more
        parsed = signal_files.parse_signals(data, TZ, name="imu")
    except signal_files.SignalError as e:
        return [], [f"The IMU table could not be used, so the movement signals are not shown. {e}"]
    except (zipfile.BadZipFile, OSError):
        return [], ["The IMU table could not be read."]
    t_ms = array.array("d", ((ns - start_ns) / 1e6 for ns in parsed.t_ns))               # one time axis for all columns of the file
    tracks = [Track(id=st.id, group="IMU", label=st.label, unit=st.unit, kind=st.kind, dt_ms=st.dt_ms, t_ms=t_ms, v=st.v, source=EYE_SOURCE, align=ALIGN_EYE,
                    description=st.description) for st in parsed]
    return tracks, []


def load(zip_path, *, label: str | None = None, signals=(), imu: bool = True) -> Recording:
    """Open one eye-tracker export (a .zip file) and read its tables. Raises LoadError with a plain sentence when the export cannot be used.
    `signals`: CSV files with extra signals (gazewake/signals.py); their tracks join `tracks`. `imu`: also read the IMU table into tracks."""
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
    span = frame_ms[-1] - frame_ms[0]
    fps = (len(frame_ms) - 1) * 1000.0 / span if len(frame_ms) > 1 and span > 0 else float(neon.video_info.get("fps") or 0.0)
    gaze = neon.gaze()
    tracks, notes = list(session.tracks), list(session.notes)
    if imu:
        imu_tracks, imu_notes = _imu_tracks(entry.zip_path, neon.start_ns)
        tracks += imu_tracks
        notes += imu_notes
    return Recording(
        path=str(zip_path), label=session.label, rid=session.rid, start_ns=neon.start_ns, start_iso=timeutil.ns_to_iso(neon.start_ns),
        duration_ms=neon.duration_ns / 1e6, width=gaze.width_px, height=gaze.height_px, fps=fps, frame_ms=frame_ms, gaze=gaze,
        fixations=neon.intervals("fixations"), saccades=neon.intervals("saccades"), blinks=neon.intervals("blinks"), events=neon.events(),
        tracks=tracks, video=neon.video, notes=notes, session=session)
