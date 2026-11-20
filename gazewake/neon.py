"""The eye-tracker export (Pupil Labs Neon "Timeseries Data + Scene Video" zip), read-only.

Opening an export (`NeonExport(path)`) reads only the zip index, `info.json`, the first row of the gaze and frame tables and the index of the
video, so it is quick and tells at once whether the zip is usable. The big tables are parsed on first use, straight into `array.array` (no
per-row objects), once, and kept in memory; several threads asking for the same table at the same time share one parse. Nothing is written,
unpacked or copied to disk. Table and column names: docs/NEON_FORMAT.md. Every time handed out is milliseconds since the recording start t0,
computed with integer arithmetic first: (timestamp_ns - start_ns) / 1e6. The arrays and lists handed out are the cached ones, shared by every
caller: do not modify them.

t0 is `info.json:start_time`, except when that differs from the first row of `world_timestamps.csv` by more than a millisecond: the picture track
starts at media time 0 = the first frame, and the page measures every time from there, so t0 is then the first frame and `warnings` says so.

Nothing in a zip is trusted for its size or range (docs/INTERFACES.md section 5): a member whose declared size is beyond the limits below is refused,
every table is read through a reader that stops at the limit, tables have a row limit, gaze and eye-state rows far outside the recording are
ignored (and counted in `warnings`), and a recording length beyond MAX_DURATION_NS is refused.
"""
from __future__ import annotations

import array
import csv
import hashlib
import io
import itertools
import json
import math
import os
import struct
import threading
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass

from . import library, mp4probe, zipmember

__all__ = ["NeonError", "NeonExport", "Gaze", "Intervals", "DEFAULT_SCENE_SIZE"]

DEFAULT_SCENE_SIZE = (1600, 1200)          # scene-camera pixels of the Neon; used when the video index does not say
_REQUIRED = ("info.json", "gaze.csv", "world_timestamps.csv")
_OPTIONAL = ("fixations.csv", "saccades.csv", "blinks.csv", "events.csv", "3d_eye_states.csv")
_NOT_WORN = frozenset({"0", "0.0", "false", "False", "FALSE"})
_NO_BLINK_ID = frozenset({"", "nan", "none", "null"})                        # a 'blink id' cell with one of these (any letter case) means: not in a blink
_EXPORT_NAME = "'Timeseries Data + Scene Video'"
# kind -> (member, start column, end column, {extra name: column}); the extra "duration_ms" falls back to end - start
_INTERVALS = {
    "fixations": ("fixations.csv", "start timestamp [ns]", "end timestamp [ns]",
                  {"x_px": "fixation x [px]", "y_px": "fixation y [px]", "duration_ms": "duration [ms]"}),
    "saccades": ("saccades.csv", "start timestamp [ns]", "end timestamp [ns]",
                 {"amplitude_deg": "amplitude [deg]", "peak_velocity_px_s": "peak velocity [px/s]"}),
    "blinks": ("blinks.csv", "start timestamp [ns]", "end timestamp [ns]", {"duration_ms": "duration [ms]"}),
}

# ---- limits (generous: a 4-hour recording needs about a tenth of every one of them)
_NS = 1_000_000_000
MAX_DURATION_NS = 24 * 3600 * _NS          # no recording is longer; also bounds the per-minute table and the pupil steps (4 hours is a long recording)
OUTSIDE_MARGIN_NS = 60 * _NS               # gaze / eye-state rows further than this outside [0, duration] are ignored
START_TOLERANCE_NS = 1_000_000             # info.json start_time vs the first video frame: more than 1 ms apart = re-base t0 on the frame
DURATION_TOLERANCE_NS = _NS                # info.json duration vs the span of the frame table: more than 1 s apart = warning
MAX_INFO_BYTES = 1 << 20                   # info.json (a real one is about 2 kB)
MAX_SAMPLE_BYTES = 8 << 30                 # gaze.csv, 3d_eye_states.csv: 4 hours at 200 Hz are about 0.7 and 1.1 GB uncompressed
MAX_TABLE_BYTES = 1 << 30                  # the other tables: 4 hours are a few tens of MB
MAX_SAMPLE_ROWS = 20_000_000               # gaze, eye states: 24 hours at 200 Hz are 17.3 million rows (17 bytes per gaze row in memory)
MAX_TABLE_ROWS = 6_000_000                 # frame times (24 hours at 60 fps = 5.2 million), fixations, saccades, blinks, events
MAX_PUPIL_STEPS = 5_000_000                # steps of pupil(): 24 hours in steps of 100 ms are 864,000
_BYTE_LIMITS = {"info.json": MAX_INFO_BYTES, "gaze.csv": MAX_SAMPLE_BYTES, "3d_eye_states.csv": MAX_SAMPLE_BYTES}
_TABLE_NAMES = {"gaze.csv": "gaze", "3d_eye_states.csv": "eye state", "world_timestamps.csv": "frame time", "fixations.csv": "fixations",
                "saccades.csv": "saccades", "blinks.csv": "blinks", "events.csv": "events"}


class NeonError(Exception):
    """The export cannot be used. The message is plain language for a non-programmer: what is wrong and what to do (no path, no id)."""


@dataclass
class Gaze:
    t_ms: array.array        # 'd'  ms since t0, non-decreasing
    x: array.array           # 'f'  scene-camera pixels, NaN where the export's cell is empty (the real exports keep a position during a blink: see `blink`)
    y: array.array           # 'f'
    worn: array.array        # 'B'  1 = glasses on the head
    width_px: int
    height_px: int
    blink: array.array | None = None     # 'B'  1 = the sample lies in a blink (its 'blink id' cell is not empty); None = the export has no 'blink id' column


@dataclass
class Intervals:
    t0_ms: array.array       # 'd'
    t1_ms: array.array       # 'd'  >= t0_ms
    extra: dict              # name -> array('d'), same length


class _Once:
    """Build a value once, even when many threads ask at the same time (single flight). A failed build is not remembered: the next call tries again."""

    def __init__(self):
        self._lock = threading.Lock()
        self._done = False
        self._value = None

    def get(self, build):
        if self._done:
            return self._value
        with self._lock:
            if not self._done:
                self._value = build()
                self._done = True
            return self._value


class _SizeLimited(io.BufferedIOBase):
    """Reads from `raw` (a member of the zip) but refuses to deliver more than `limit` bytes: the size a zip declares is only a claim."""

    def __init__(self, raw, limit: int, base: str):
        super().__init__()
        self._raw, self._left, self._base = raw, limit, base

    def readable(self) -> bool:
        return True

    def _count(self, data: bytes) -> bytes:
        self._left -= len(data)
        if self._left < 0:
            raise _too_large(self._base)
        return data

    def read(self, size=-1) -> bytes:
        return self._count(self._raw.read(self._left + 1 if size is None or size < 0 else size))

    def read1(self, size=-1) -> bytes:
        return self._count(self._raw.read1(65536 if size is None or size < 0 else size))


def _damaged(what: str = "This zip file") -> NeonError:
    return NeonError(f"{what} is damaged or incomplete (it may have been copied or downloaded only in part). Please copy or download the export again.")


def _too_large(base: str, declared: int | None = None) -> NeonError:
    size = "" if not declared else f" ({declared / 1e9:.1f} GB unpacked)" if declared >= 1e9 else f" ({declared / 1e6:.0f} MB unpacked)"
    what = "The recording information (info.json)" if base == "info.json" else f"The table {base}"
    return NeonError(f"{what} in this export{size} is far larger than any recording, so the export may be damaged. Please download it again.")


def _header(rd, table: str) -> list[str]:
    header = next(rd, None)
    if header is None:
        raise NeonError(f"The table {table} in this export is empty (it has not even a header row). The export may be incomplete.")
    return header


def _columns(header: list[str], table: str, required: dict[str, str], optional: dict[str, str] | None = None) -> dict[str, int | None]:
    """Positions of the columns: required names must exist (NeonError names the missing one), optional ones give None."""
    low = {h.strip().lower(): i for i, h in enumerate(header)}
    out: dict[str, int | None] = {}
    for key, name in required.items():
        if name.lower() not in low:
            raise NeonError(f"The table {table} in this export has no column '{name}'. GazeWake needs the export {_EXPORT_NAME}.")
        out[key] = low[name.lower()]
    for key, name in (optional or {}).items():
        out[key] = low.get(name.lower())
    return out


def _rows_word(n: int) -> str:
    return f"{n} row{'s' if n != 1 else ''}"


def _were(n: int) -> str:
    return "were" if n != 1 else "was"


def _lie(n: int) -> str:
    return "lie" if n != 1 else "lies"


def _ms_text(ns: int) -> str:
    ms = abs(ns) / 1e6
    return f"{ms:.0f}" if ms >= 10 else f"{ms:.1f}"


def _seconds_text(ns: int) -> str:
    s = abs(ns) / 1e9
    return f"{s:.0f}" if s >= 10 else f"{s:.1f}"


class NeonExport:
    """One export zip. Attributes: start_ns, duration_ns (from info.json), recording_id (INTERNAL, never sent to the browser; '' when info.json has
    none), store_key_source (INTERNAL, never empty: the recording id, else 'fp-' + a hash made from the zip file itself; the annotation file key is
    made from it), video (stored member of the zip), video_info (width, height, fps, frames, duration_s, index_before_data from the MP4 index; None
    where the index does not say), warnings (plain sentences about the tables, counts only)."""

    def __init__(self, zip_path: str):
        self._path = str(zip_path)
        self.warnings: list[str] = []
        self._slots: dict = {}
        self._slots_lock = threading.Lock()
        self._members: dict[str, str] = {}
        self._info_duration_ns: int | None = None
        try:
            self._open()
        except NeonError:
            raise
        except zipfile.BadZipFile:
            raise self._bad_zip() from None
        except (zlib.error, EOFError, UnicodeDecodeError, csv.Error, NotImplementedError, struct.error):
            raise _damaged() from None
        except FileNotFoundError:
            raise NeonError("The file could not be found. Check that it has not been moved or deleted.") from None
        except OSError:
            raise NeonError("The file could not be opened. Check that it still exists, that you may read it and that no other program is using it.") from None

    # ------------------------------------------------------------------ opening
    def _bad_zip(self) -> NeonError:
        try:
            with open(self._path, "rb") as f:
                head = f.read(2)
        except OSError:
            head = b""
        if head != b"PK":
            return NeonError(f"This file is not a zip file. GazeWake opens the eye tracker export {_EXPORT_NAME} as one .zip file.")
        return _damaged()

    def _open(self) -> None:
        with zipfile.ZipFile(self._path) as zf:
            by_base: dict[str, list[zipfile.ZipInfo]] = {}
            for zi in zf.infolist():
                if not zi.is_dir() and not library.is_archive_junk(zi.filename):         # a Mac adds __MACOSX/ and ._ files when it repacks a folder
                    by_base.setdefault(zi.filename.replace("\\", "/").rsplit("/", 1)[-1].lower(), []).append(zi)
            for base in (*_REQUIRED, *_OPTIONAL):
                if len(by_base.get(base, ())) > 1:
                    raise NeonError("This zip holds more than one recording. GazeWake opens one export at a time: unpack each recording into its own zip.")
            videos = [zi for base, lst in by_base.items() if base.endswith(".mp4") for zi in lst]
            missing = [b for b in _REQUIRED if b not in by_base] + ([] if videos else ["the scene video (.mp4)"])
            if missing:
                verb = "is" if len(missing) == 1 else "are"
                raise NeonError(f"This zip is not a complete eye tracker export: {', '.join(missing)} {verb} missing. GazeWake needs the export {_EXPORT_NAME}.")
            if len(videos) > 1:
                raise NeonError(f"This zip holds {len(videos)} videos. GazeWake opens one recording at a time: use a zip with a single scene video.")
            for base in (*_REQUIRED, *_OPTIONAL):
                if base in by_base:
                    self._members[base] = by_base[base][0].filename
                    if by_base[base][0].file_size > self._byte_limit(base):          # a claim in the zip index; every read is limited again
                        raise _too_large(base, by_base[base][0].file_size)
            vz = videos[0]
            if vz.flag_bits & 0x1:
                raise NeonError("The video inside this export is protected with a password, so GazeWake cannot play it. Please export the recording again without a password.")
            if vz.compress_type != zipfile.ZIP_STORED:
                raise NeonError("The video inside this export is compressed, so GazeWake cannot play it straight from the zip file. "
                                f"GazeWake needs the uncompressed export {_EXPORT_NAME}: please download that export again and do not re-pack the zip.")
            info = self._read_info(zf)
            gaze_header, gaze_row = self._first_row(zf, "gaze.csv")
            _columns(gaze_header, "gaze.csv", {"t": "timestamp [ns]", "x": "gaze x [px]", "y": "gaze y [px]"})
            if gaze_row is None:
                raise NeonError("The gaze table (gaze.csv) in this export has no rows, so there is nothing to show. The export may be incomplete.")
            world_header, world_row = self._first_row(zf, "world_timestamps.csv")
            world_cols = _columns(world_header, "world_timestamps.csv", {"t": "timestamp [ns]"})
            if world_row is None:
                raise NeonError("The frame time table (world_timestamps.csv) in this export has no rows, so the video cannot be placed on the timeline.")
        try:
            self.video = zipmember.locate_stored(self._path, vz.filename)
        except zipmember.NotStreamable:
            raise _damaged("The video inside this zip file") from None
        self.start_ns: int = self._start_from(info["start"], world_row, world_cols["t"])
        self.recording_id: str = info["recording_id"]
        self.video_info: dict = self._probe_video()
        duration = info["duration"]
        if duration is not None and duration > MAX_DURATION_NS:
            self.warnings.append(f"The recording length in the recording information (info.json) is more than {MAX_DURATION_NS // (3600 * _NS)} hours, which no recording "
                                 "has, so the length of the video was used instead.")
            duration = None
        self._info_duration_ns = duration                         # world_offsets_ns() compares it with the frame table (None: nothing to compare)
        if duration is None:                                       # no usable duration in info.json: the span of the frames plus one frame period
            off = self.world_offsets_ns()
            duration = off[-1] + (off[-1] - off[-2] if len(off) > 1 else 0)
        if duration > MAX_DURATION_NS:
            raise NeonError(f"This recording would be longer than {MAX_DURATION_NS // (3600 * _NS)} hours, which no recording is. The export may be damaged: "
                            "please download it again.")
        self.duration_ns: int = duration
        self.store_key_source: str = self.recording_id if self.recording_id else self._fingerprint()
        if not self.recording_id:
            self.warnings.append("The recording information (info.json) has no recording id. Your annotations for this recording are filed under a number made "
                                 "from the zip file itself, so they are found again only for this same file.")

    @staticmethod
    def _byte_limit(base: str) -> int:
        return _BYTE_LIMITS.get(base, MAX_TABLE_BYTES)

    def _text(self, raw, base: str):
        """The member as text rows, read through the size limit of that table."""
        return io.TextIOWrapper(_SizeLimited(raw, self._byte_limit(base), base), encoding="utf-8-sig", newline="")

    def _start_from(self, info_start: int, world_row: list[str], column: int) -> int:
        """t0: the start time of info.json, or the first video frame when the two are more than a millisecond apart (and say so)."""
        try:
            first = int(world_row[column])
        except (ValueError, IndexError):
            return info_start                                      # the first frame time is unreadable: nothing to compare (world_offsets_ns() counts it)
        gap = first - info_start
        if abs(gap) <= START_TOLERANCE_NS:
            return info_start
        self.warnings.append(f"The start time in the recording information (info.json) is {_ms_text(gap)} ms {'later' if gap < 0 else 'earlier'} than the first video "
                             "frame. GazeWake measures all times from the first video frame, so that they stay in step with the picture.")
        return first

    def _fingerprint(self) -> str:
        """'fp-' + sha256 over the size of the zip file and its first and last 64 KB (the end holds the index of all members with their checksums)."""
        size = os.path.getsize(self._path)
        with open(self._path, "rb") as f:
            head = f.read(65536)
            f.seek(max(0, size - 65536))
            tail = f.read(65536)
        h = hashlib.sha256()
        h.update(str(size).encode("ascii") + b"\0" + head + b"\0" + tail)
        return "fp-" + h.hexdigest()

    def _read_info(self, zf: zipfile.ZipFile) -> dict:
        try:
            with zf.open(self._members["info.json"]) as f:
                data = f.read(MAX_INFO_BYTES + 1)                  # a lying size in the zip index cannot make this read more
            if len(data) > MAX_INFO_BYTES:
                raise NeonError("The recording information (info.json) in this export is far larger than a real one, so the export may be damaged. "
                                "Please download it again.")
            raw = json.loads(data.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise NeonError("The recording information (info.json) in this export cannot be read. The export may be damaged: please download it again.") from None
        if not isinstance(raw, dict):
            raise NeonError("The recording information (info.json) in this export cannot be read. The export may be damaged: please download it again.")
        start = raw.get("start_time")
        if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or start <= 0:
            raise NeonError("The recording information (info.json) has no start time, so the recording cannot be placed on the timeline. "
                            f"GazeWake needs the export {_EXPORT_NAME}.")
        duration = raw.get("duration")
        ok = isinstance(duration, (int, float)) and not isinstance(duration, bool) and math.isfinite(duration) and duration > 0
        rec = str(raw.get("recording_id") or "")
        return {"start": int(start), "duration": int(duration) if ok else None, "recording_id": rec if rec.strip() else ""}

    def _first_row(self, zf: zipfile.ZipFile, base: str) -> tuple[list[str], list[str] | None]:
        with zf.open(self._members[base]) as raw:
            rd = csv.reader(self._text(raw, base))
            header = next(rd, None)
            if header is None:
                raise NeonError(f"The table {base} in this export is empty (it has not even a header row). The export may be incomplete.")
            return header, next((r for r in rd if r), None)

    def _probe_video(self) -> dict:
        info = {"width": None, "height": None, "fps": None, "frames": None, "duration_s": None, "index_before_data": None}
        try:
            probe = mp4probe.probe(lambda off, n: zipmember.read_range(self.video, off, n), self.video.size)
        except (mp4probe.Mp4Error, struct.error, ValueError, IndexError, OverflowError):
            return info                                            # the index is optional: frame count and duration come from the tables
        track = next((t for t in probe["tracks"] if t.get("handler") == "vide"), {})

        def positive(v):
            return v if isinstance(v, (int, float)) and math.isfinite(v) and v > 0 else None
        w, h = positive(track.get("width")), positive(track.get("height"))
        info.update(width=int(round(w)) if w else None, height=int(round(h)) if h else None, fps=positive(track.get("fps")),
                    frames=positive(track.get("frames")), duration_s=positive(probe.get("duration_s")), index_before_data=probe.get("moov_before_mdat"))
        return info

    # ------------------------------------------------------------------ plumbing for the lazy tables
    def _slot(self, key) -> _Once:
        with self._slots_lock:
            slot = self._slots.get(key)
            if slot is None:
                slot = self._slots[key] = _Once()
            return slot

    @contextmanager
    def _csv(self, base: str):
        with zipfile.ZipFile(self._path) as zf, zf.open(self._members[base]) as raw:
            yield csv.reader(self._text(raw, base))

    def _build(self, key, base: str, parse):
        """Parse a table once (single flight); read errors become plain NeonErrors."""
        def run():
            try:
                with self._csv(base) as rd:
                    return parse(rd)
            except NeonError:
                raise
            except (zipfile.BadZipFile, zlib.error, EOFError, UnicodeDecodeError, csv.Error, NotImplementedError):
                raise _damaged(f"The table {base} in this export") from None
            except OSError:
                raise NeonError("The export could not be read any more. Check that the file is still there and that no other program is using it.") from None
        return self._slot(key).get(run)

    def _ms(self, ns: int) -> float:
        return (ns - self.start_ns) / 1e6

    @staticmethod
    def _limited_rows(rd, limit: int):
        """The rows of the reader, at most limit + 1 of them (the caller checks whether it got more than `limit`)."""
        return itertools.islice(rd, limit + 1)

    def _too_many_rows(self, base: str) -> NeonError:
        return NeonError(f"The table {base} in this export has far more rows than any recording, so the export may be damaged. Please download it again.")

    def _note_skipped(self, base: str, bad: int) -> None:
        if bad:
            self.warnings.append(f"{_rows_word(bad)} of the {_TABLE_NAMES[base]} table had no readable time and {_were(bad)} skipped.")

    def _window_ns(self) -> tuple[int, int]:
        """Offsets (ns after t0) between which gaze and eye-state rows count as part of the recording."""
        return -OUTSIDE_MARGIN_NS, self.duration_ns + OUTSIDE_MARGIN_NS

    # ------------------------------------------------------------------ the tables
    def world_offsets_ns(self) -> array.array:
        """'q': per video frame, nanoseconds after t0, exact (from world_timestamps.csv)."""
        def parse(rd):
            header = _header(rd, "world_timestamps.csv")
            ti = _columns(header, "world_timestamps.csv", {"t": "timestamp [ns]"})["t"]
            start, out, bad = self.start_ns, array.array("q"), 0
            for row in self._limited_rows(rd, MAX_TABLE_ROWS):
                if not row:
                    continue
                try:
                    out.append(int(row[ti]) - start)
                except (ValueError, IndexError):
                    bad += 1
            if len(out) + bad > MAX_TABLE_ROWS:
                raise self._too_many_rows("world_timestamps.csv")
            if not out:
                raise NeonError("The frame time table (world_timestamps.csv) in this export has no usable rows, so the video cannot be placed on the timeline.")
            if any(b <= a for a, b in zip(out, itertools.islice(out, 1, None))):
                raise NeonError("The frame times of this export are not in time order, so the video cannot be placed on the timeline. The export may be damaged.")
            if out[-1] > MAX_DURATION_NS:
                raise NeonError(f"The frame times of this export reach more than {MAX_DURATION_NS // (3600 * _NS)} hours after the start, which no recording does. "
                                "The export may be damaged: please download it again.")
            self._check_frames(out, bad)
            return out
        return self._build("world_ns", "world_timestamps.csv", parse)

    def _check_frames(self, off: array.array, bad: int) -> None:
        """Cross-checks of the frame table with the video and with info.json (warnings only: the export is still shown)."""
        if bad:
            self.warnings.append(f"{_rows_word(bad)} of the frame time table could not be read and {_were(bad)} skipped. From the first skipped row on, the "
                                 "video and the table no longer line up, so the frame positions after it may be off by a frame.")
        frames = self.video_info.get("frames")
        if frames and frames != len(off) + bad:
            self.warnings.append(f"The video has {frames} frames, but the frame time table has {_rows_word(len(off) + bad)}. The frame positions may be off.")
        if self._info_duration_ns is not None:
            span = off[-1] + (off[-1] - off[-2] if len(off) > 1 else 0)
            if abs(self._info_duration_ns - span) > DURATION_TOLERANCE_NS:
                self.warnings.append(f"The recording length in the recording information (info.json) is {_seconds_text(self._info_duration_ns)} s, but the video's "
                                     f"frame times span {_seconds_text(span)} s. The timeline and the video do not end together.")

    def world_ms(self) -> array.array:
        """'d': per video frame, ms since t0."""
        return self._slot("world_ms").get(lambda: array.array("d", (o / 1e6 for o in self.world_offsets_ns())))

    def gaze(self) -> Gaze:
        return self._build("gaze", "gaze.csv", self._parse_gaze)

    def _parse_gaze(self, rd) -> Gaze:
        ci = _columns(_header(rd, "gaze.csv"), "gaze.csv", {"t": "timestamp [ns]", "x": "gaze x [px]", "y": "gaze y [px]"}, {"worn": "worn", "blink": "blink id"})
        ti, xi, yi, wi, bi = ci["t"], ci["x"], ci["y"], ci["worn"], ci["blink"]
        t_ms, xs, ys, worn = array.array("d"), array.array("f"), array.array("f"), array.array("B")
        blink = array.array("B") if bi is not None else None
        add_t, add_x, add_y, add_w = t_ms.append, xs.append, ys.append, worn.append
        add_b = blink.append if blink is not None else None
        start, nan, bad, outside = self.start_ns, math.nan, 0, 0
        lo, hi = self._window_ns()
        for row in self._limited_rows(rd, MAX_SAMPLE_ROWS):
            if not row:
                continue
            try:
                ts = int(row[ti])
            except (ValueError, IndexError):
                bad += 1
                continue
            if not lo <= ts - start <= hi:
                outside += 1
                continue
            try:
                x = float(row[xi])
            except (ValueError, IndexError):
                x = nan
            try:
                y = float(row[yi])
            except (ValueError, IndexError):
                y = nan
            add_t((ts - start) / 1e6)
            add_x(x)
            add_y(y)
            add_w(0 if (wi is not None and wi < len(row) and row[wi].strip() in _NOT_WORN) else 1)
            if add_b is not None:
                add_b(0 if bi >= len(row) or row[bi].strip().lower() in _NO_BLINK_ID else 1)
        if len(t_ms) + bad + outside > MAX_SAMPLE_ROWS:
            raise self._too_many_rows("gaze.csv")
        if not t_ms:
            if outside:
                raise NeonError("All rows of the gaze table (gaze.csv) lie far outside the recording, so there is nothing to show. The gaze table and the recording "
                                "information (info.json) may belong to different recordings.")
            raise NeonError("The gaze table (gaze.csv) in this export has no usable rows, so there is nothing to show. The export may be damaged.")
        self._note_skipped("gaze.csv", bad)
        if outside:
            self.warnings.append(f"{_rows_word(outside)} of the gaze table {_lie(outside)} far outside the recording (more than a minute before or after it) "
                                 f"and {_were(outside)} ignored.")
        if any(b < a for a, b in zip(t_ms, itertools.islice(t_ms, 1, None))):
            order = sorted(range(len(t_ms)), key=t_ms.__getitem__)
            t_ms, xs, ys, worn = (array.array(a.typecode, (a[i] for i in order)) for a in (t_ms, xs, ys, worn))
            if blink is not None:
                blink = array.array("B", (blink[i] for i in order))
            self.warnings.append("The rows of the gaze table were not in time order; they have been sorted.")
        width, height = self.video_info["width"] or DEFAULT_SCENE_SIZE[0], self.video_info["height"] or DEFAULT_SCENE_SIZE[1]
        return Gaze(t_ms=t_ms, x=xs, y=ys, worn=worn, width_px=width, height_px=height, blink=blink)

    def intervals(self, kind: str) -> Intervals:
        """kind in {"fixations", "saccades", "blinks"}. fixations: extra x_px, y_px, duration_ms; saccades: amplitude_deg, peak_velocity_px_s; blinks:
        duration_ms. A table the export does not contain gives an empty result. Rows are in time order (sorted by start, with a warning, if the file is not)."""
        if kind not in _INTERVALS:
            raise ValueError(f"unknown kind {kind!r}; use one of {sorted(_INTERVALS)}")
        base, c0, c1, extras = _INTERVALS[kind]
        if base not in self._members:
            return Intervals(array.array("d"), array.array("d"), {name: array.array("d") for name in extras})

        def parse(rd):
            ci = _columns(_header(rd, base), base, {"t0": c0, "t1": c1}, extras)
            t0, t1, bad = array.array("d"), array.array("d"), 0
            cols = {name: array.array("d") for name in extras}
            for row in self._limited_rows(rd, MAX_TABLE_ROWS):
                if not row:
                    continue
                try:
                    a, b = int(row[ci["t0"]]), int(row[ci["t1"]])
                except (ValueError, IndexError):
                    bad += 1
                    continue
                t0.append(self._ms(a))
                t1.append(max(self._ms(a), self._ms(b)))
                for name in extras:
                    i = ci[name]
                    try:
                        v = float(row[i]) if i is not None else math.nan
                    except (ValueError, IndexError):
                        v = math.nan
                    if name == "duration_ms" and not math.isfinite(v):
                        v = (b - a) / 1e6
                    cols[name].append(v)
            if len(t0) + bad > MAX_TABLE_ROWS:
                raise self._too_many_rows(base)
            self._note_skipped(base, bad)
            if any(b < a for a, b in zip(t0, itertools.islice(t0, 1, None))):
                order = sorted(range(len(t0)), key=t0.__getitem__)           # stable: rows with the same start keep their order
                t0, t1 = (array.array("d", (a[i] for i in order)) for a in (t0, t1))
                cols = {name: array.array("d", (a[i] for i in order)) for name, a in cols.items()}
                self.warnings.append(f"The rows of the {_TABLE_NAMES[base]} table were not in time order; they have been sorted.")
            return Intervals(t0, t1, cols)
        return self._build(("intervals", kind), base, parse)

    def events(self) -> list[dict]:
        """[{"t_ms", "name", "type"}] from events.csv (recording begin / end and any markers), in time order."""
        if "events.csv" not in self._members:
            return []

        def parse(rd):
            ci = _columns(_header(rd, "events.csv"), "events.csv", {"t": "timestamp [ns]", "name": "name"}, {"type": "type"})
            out, bad = [], 0
            for row in self._limited_rows(rd, MAX_TABLE_ROWS):
                if not row:
                    continue
                try:
                    ns = int(row[ci["t"]])
                except (ValueError, IndexError):
                    bad += 1
                    continue
                typ = row[ci["type"]] if ci["type"] is not None and ci["type"] < len(row) else ""
                out.append({"t_ms": self._ms(ns), "name": row[ci["name"]] if ci["name"] < len(row) else "", "type": typ})
            if len(out) + bad > MAX_TABLE_ROWS:
                raise self._too_many_rows("events.csv")
            self._note_skipped("events.csv", bad)
            out.sort(key=lambda e: e["t_ms"])
            return out
        return self._build("events", "events.csv", parse)

    def pupil(self, step_ms: float = 100.0) -> tuple[array.array, array.array, array.array] | None:
        """(t_ms, left_mm, right_mm) from 3d_eye_states.csv: the mean of the non-empty values in each bin of `step_ms`, NaN for a bin without values,
        t_ms = the middle of the bin, bins from the first to the last one that has data. Rows far outside the recording are ignored (and counted in
        `warnings`), so one stray time stamp cannot create billions of bins; a step that would make more than MAX_PUPIL_STEPS bins raises NeonError.
        None when the export has no 3d_eye_states.csv."""
        if isinstance(step_ms, bool) or not isinstance(step_ms, (int, float)) or not math.isfinite(step_ms) or step_ms <= 0:
            raise ValueError("step_ms must be a positive number")
        if "3d_eye_states.csv" not in self._members:
            return None
        step_ns = max(1, round(step_ms * 1e6))

        def parse(rd):
            ci = _columns(_header(rd, "3d_eye_states.csv"), "3d_eye_states.csv", {"t": "timestamp [ns]", "l": "pupil diameter left [mm]", "r": "pupil diameter right [mm]"})
            ti, li, ri = ci["t"], ci["l"], ci["r"]
            acc: dict[int, list] = {}                              # bin -> [sum left, n left, sum right, n right]
            start, isfinite, bad, outside, rows = self.start_ns, math.isfinite, 0, 0, 0
            lo, hi = self._window_ns()
            for row in self._limited_rows(rd, MAX_SAMPLE_ROWS):
                if not row:
                    continue
                rows += 1
                try:
                    rel = int(row[ti]) - start
                except (ValueError, IndexError):
                    bad += 1
                    continue
                if not lo <= rel <= hi:
                    outside += 1
                    continue
                b = rel // step_ns
                a = acc.get(b)
                if a is None:
                    a = acc[b] = [0.0, 0, 0.0, 0]
                try:
                    v = float(row[li])
                    if isfinite(v):
                        a[0] += v
                        a[1] += 1
                except (ValueError, IndexError):
                    pass
                try:
                    v = float(row[ri])
                    if isfinite(v):
                        a[2] += v
                        a[3] += 1
                except (ValueError, IndexError):
                    pass
            if rows > MAX_SAMPLE_ROWS:
                raise self._too_many_rows("3d_eye_states.csv")
            if acc and max(acc) - min(acc) + 1 > MAX_PUPIL_STEPS:
                raise NeonError("The pupil sizes would need more than five million steps, which is more than any recording has. The export may be damaged.")
            self._note_skipped("3d_eye_states.csv", bad)
            if outside:
                self.warnings.append(f"{_rows_word(outside)} of the eye state table {_lie(outside)} far outside the recording (more than a minute before or after it) "
                                     f"and {_were(outside)} ignored.")
            t, left, right = array.array("d"), array.array("d"), array.array("d")
            if acc:
                for b in range(min(acc), max(acc) + 1):
                    a = acc.get(b)
                    t.append((2 * b + 1) * step_ns / 2e6)
                    left.append(a[0] / a[1] if a and a[1] else math.nan)
                    right.append(a[2] / a[3] if a and a[3] else math.nan)
            return t, left, right
        return self._build(("pupil", float(step_ms)), "3d_eye_states.csv", parse)
