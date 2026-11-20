"""Synthetic test data for GazeWake: everything here is MADE UP. No real recording, person or place is involved.

    build_export_zip(path, ...)        -> dict   an eye-tracker export zip laid out like a real "Timeseries Data + Scene Video" export
    build_gpx(...)                     -> bytes  an iPhone-style GPX track (and gpx_points(...): the same points as plain dicts)
    build_urban_heat_db(path, ...)     -> dict   a SQLite file with the tables of the study database that the viewer reads
    test_clip()                        -> (bytes, [frame ms]) | None   the synthetic video named by the environment variable GAZEWAKE_TEST_CLIP

The generators do not import anything from `gazewake`: the dictionaries they return hold the values that were written (computed from the
generator's own arrays), so a test compares the code under test with an independent truth. Identifiers (recording id, wearer id, serial numbers)
are built at run time from the seed; no identifier-like literal is stored in this file.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import random
import sqlite3
import struct
import uuid
import zipfile
from pathlib import Path

import fixtures

NS = 1_000_000_000
START_NS = 1_786_000_000_123_456_789        # synthetic-ok (a made-up recording start on a summer day, with a sub-second part)
LAT0, LON0 = 47.0123, 8.7654                # synthetic-ok (a made-up place, not Vienna)
GPX_START_NS = (START_NS // NS + 60) * NS   # a whole second, one minute after the recording started
SCENE_SIZE = (1600, 1200)                   # scene-camera pixels of the eye tracker (docs/NEON_FORMAT.md)
_ZIP_DATE = (2026, 8, 6, 9, 6, 40)

GAZE_HEADER = ["section id", "recording id", "timestamp [ns]", "gaze x [px]", "gaze y [px]", "gaze mono left x [px]", "gaze mono left y [px]",
               "gaze mono right x [px]", "gaze mono right y [px]", "worn", "fixation id", "blink id", "azimuth [deg]", "elevation [deg]"]
FIXATIONS_HEADER = ["section id", "recording id", "fixation id", "start timestamp [ns]", "end timestamp [ns]", "duration [ms]", "fixation x [px]",
                    "fixation y [px]", "azimuth [deg]", "elevation [deg]"]
SACCADES_HEADER = ["section id", "recording id", "saccade id", "start timestamp [ns]", "end timestamp [ns]", "duration [ms]", "amplitude [px]",
                   "amplitude [deg]", "mean velocity [px/s]", "peak velocity [px/s]"]
BLINKS_HEADER = ["section id", "recording id", "blink id", "start timestamp [ns]", "end timestamp [ns]", "duration [ms]"]
EYE_STATES_HEADER = ["section id", "recording id", "timestamp [ns]", "pupil diameter left [mm]", "pupil diameter right [mm]",
                     "eyeball center left x [mm]", "eyeball center left y [mm]", "eyeball center left z [mm]",
                     "eyeball center right x [mm]", "eyeball center right y [mm]", "eyeball center right z [mm]",
                     "optical axis left x", "optical axis left y", "optical axis left z", "optical axis right x", "optical axis right y", "optical axis right z",
                     "eyelid angle top left [rad]", "eyelid angle bottom left [rad]", "eyelid aperture left [mm]",
                     "eyelid angle top right [rad]", "eyelid angle bottom right [rad]", "eyelid aperture right [mm]"]
IMU_HEADER = ["section id", "recording id", "timestamp [ns]", "gyro x [deg/s]", "gyro y [deg/s]", "gyro z [deg/s]", "acceleration x [g]",
              "acceleration y [g]", "acceleration z [g]", "roll [deg]", "pitch [deg]", "yaw [deg]", "quaternion w", "quaternion x", "quaternion y", "quaternion z"]
WORLD_HEADER = ["section id", "recording id", "timestamp [ns]"]
EVENTS_HEADER = ["recording id", "timestamp [ns]", "name", "type"]
SECTIONS_HEADER = ["section id", "recording id", "recording name", "wearer id", "wearer name", "section start time [ns]", "section end time [ns]",
                   "start event name", "end event name"]
LABELS_HEADER = ["recording id", "label id", "label name"]
TEMPLATE_HEADER = ["recording_id", "item_id", "title", "answer", "widget_type", "help_text", "required", "choices"]

FAULTS = {"compressed_video", "two_videos", "no_start_time", "bad_info_json", "empty_gaze", "two_recordings", "mac_junk"}   # plus "no:<member name>"


def test_clip() -> tuple[bytes, list[float]] | None:
    """The synthetic video named by GAZEWAKE_TEST_CLIP (a made-up mp4 with a sidecar <name>.frames.json holding "pts_ms"), or None if not set."""
    name = os.environ.get("GAZEWAKE_TEST_CLIP")
    if not name or not Path(name).is_file():
        return None
    side = Path(name).with_suffix(".frames.json")
    if not side.is_file():
        return None
    pts = [float(x) for x in json.loads(side.read_text(encoding="utf-8"))["pts_ms"]]
    return Path(name).read_bytes(), pts


def _uuid(rnd: random.Random) -> str:
    return str(uuid.UUID(int=rnd.getrandbits(128), version=4))


def _iso(ns: int, frac_digits: int = 0, offset_min: int = 0) -> str:
    secs, sub = divmod(ns, NS)
    d = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=secs + offset_min * 60)
    text = d.strftime("%Y-%m-%dT%H:%M:%S")
    if frac_digits:
        text += "." + f"{sub:09d}"[:frac_digits]
    if offset_min:
        sign = "+" if offset_min > 0 else "-"
        return text + f"{sign}{abs(offset_min) // 60:02d}:{abs(offset_min) % 60:02d}"
    return text + "Z"


def _eu_offset_min(ns: int) -> int:
    """Central European offset in minutes (rule of the European Union: last Sunday of March / October, 01:00 UTC); only for text columns."""
    y = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=ns // NS)
    def last_sunday(month):
        d = dt.date(y.year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
        return d - dt.timedelta(days=(d.weekday() + 1) % 7)
    t0 = (dt.datetime.combine(last_sunday(3), dt.time(1)) - dt.datetime(1970, 1, 1)).total_seconds()
    t1 = (dt.datetime.combine(last_sunday(10), dt.time(1)) - dt.datetime(1970, 1, 1)).total_seconds()
    return 120 if t0 <= ns / NS < t1 else 60


# =====================================================================================================================
# eye-tracker export zip
# =====================================================================================================================
def _timeline(n: int, rnd: random.Random) -> list[tuple[str, int, int]]:
    """Segments (kind, first sample, end sample) covering n gaze samples: fixation (150-450 ms), then a saccade or, now and then, a blink."""
    segs, i = [], 0
    while i < n:
        k = rnd.randint(30, 90)
        segs.append(("fix", i, min(n, i + k)))
        i += k
        if i >= n:
            break
        if rnd.random() < 0.12:
            m = rnd.randint(20, 50)
            segs.append(("blink", i, min(n, i + m)))
        else:
            m = rnd.randint(4, 12)
            segs.append(("sac", i, min(n, i + m)))
        i += m
    return segs


def _chunks(lines, size: int = 20_000):
    buf = []
    for line in lines:
        buf.append(line)
        if len(buf) >= size:
            yield "\n".join(buf) + "\n"
            buf = []
    if buf:
        yield "\n".join(buf) + "\n"


def build_export_zip(path, *, seconds: float = 60, fps: float = 30.0, start_ns: int = START_NS, video_bytes: bytes | None = None,
                     frame_times_ms: list[float] | None = None, with_pupil: bool = True, seed: int = 1, wearer_name: str = "Synthetic Wearer",
                     markers: tuple[tuple[str, float], ...] = (), faults: tuple[str, ...] = (), deflate: bool = True,
                     info_overrides: dict | None = None, blink_cells: str = "keep") -> dict:
    """Write a Neon-shaped export zip and return what was written (for assertions).

    Layout as in docs/NEON_FORMAT.md: the tables sit in a folder '<YYYY-MM-DD>_<HH-MM-SS>-<8 hex>/', sections.csv and enrichment_info.txt are at
    the top level, the video is STORED and has a local extra field that is longer than its central-directory copy; every other member is deflated
    (deflate=False stores them too, which is faster for tiny zips). Gaze and eye states run at 200 Hz from about 2 s after the first frame to
    about 1 s before the end; the first video frame is at start_ns. The video is random bytes unless video_bytes is given. With frame_times_ms the
    frames are those times; when video_bytes are the bytes of the clip named by GAZEWAKE_TEST_CLIP (test_clip()), the frame times of its sidecar
    are used automatically, so that the frame table matches the video.
    markers: ((name, seconds after the start), ...) extra rows of events.csv.
    info_overrides: {key: value} written into info.json after everything else (a value of None leaves the key out): {"start_time": start_ns + 1500 * 10**6}
    makes info.json disagree with the first video frame, {"duration": ...} a wrong length, {"recording_id": None} an export without a recording id.
    blink_cells: what the gaze table holds during a blink. "keep" (the default, like the real exports measured in round 3): every blink sample KEEPS a finite
    gaze position (made up: the middle of the picture near its bottom edge, away from every fixation centre) and carries its blink id; "blank" leaves the
    position cells empty (the blink id is written either way), which keeps the empty-cell path of the readers covered.
    faults (to test error paths): "no:<member name>" leaves a member out ("no:video" the scene video); "compressed_video"; "two_videos"; "no_start_time"; "bad_info_json";
    "empty_gaze" (header only); "two_recordings" (a second info.json in another folder);
    "mac_junk" (the member `__MACOSX/<folder>/._<video>.mp4` that a Mac adds when it repacks a folder: an export that GazeWake accepts and plays all the same).

    The returned dict has: recording_id, wearer_id, wearer_name, serial, secrets (every identifier-like string written), start_ns, duration_ns,
    fps, n_frames, frame_ns (absolute), gaze_ns (absolute), gaze_x / gaze_y (None while blinking only with blink_cells="blank"), gaze_blink (the blink id of
    each sample, 0 = no blink), gaze_worn, fixations / saccades / blinks (dicts with
    id, start_ns, end_ns, duration_ms ...), events (t_ns, name, type), pupil ({ns, left, right}, None = empty cell) or None, folder, video_name,
    video_len, video_bytes, width_px, height_px.
    """
    unknown = [f for f in faults if f not in FAULTS and not f.startswith("no:")]
    if unknown:
        raise ValueError(f"unknown fault {unknown}")
    if blink_cells not in ("keep", "blank"):
        raise ValueError("blink_cells must be 'keep' or 'blank'")
    if frame_times_ms is None and video_bytes is not None:                  # the clip of GAZEWAKE_TEST_CLIP brings the frame times of its sidecar
        clip = test_clip()
        if clip is not None and clip[0] == video_bytes:
            frame_times_ms = clip[1]
    rnd = random.Random(seed)
    recording_id, wearer_id, section_id, workspace_id = (_uuid(rnd) for _ in range(4))
    serial = "".join(rnd.choice("0123456789") for _ in range(8))
    device_id = "".join(rnd.choice("0123456789abcdef") for _ in range(16))

    # ---- video frames
    if frame_times_ms is not None:
        frames_ms = [float(x) for x in frame_times_ms]
    else:
        frames_ms = [0.0] + [i * 1000.0 / fps + rnd.uniform(-1.0, 1.0) for i in range(1, int(round(seconds * fps)))]
    frame_ns = [start_ns + round(ms * 1e6) for ms in frames_ms]
    frame_ns[0] = start_ns
    n_frames = len(frame_ns)
    duration_ns = frame_ns[-1] - start_ns + round(1e9 / fps)

    # ---- gaze at 200 Hz: about 2 s after the first frame, ends about 1 s before the end
    g0 = min(2 * NS, duration_ns // 4)
    g1 = duration_ns - min(1 * NS, duration_ns // 10)
    n_gaze = max(1, (g1 - g0) // 5_000_000)
    gaze_ns = [start_ns + g0 + i * 5_000_000 + rnd.randint(-100_000, 100_000) for i in range(n_gaze)]
    gaze_ns[0] = start_ns + g0
    segs = _timeline(n_gaze, rnd)
    sw, sh = SCENE_SIZE                                      # fixations lie well inside the picture, whatever its size (default 1600 x 1200: 150..1450, 150..1050)
    centres = {i: (rnd.uniform(0.09375 * sw, 0.90625 * sw), rnd.uniform(0.125 * sh, 0.875 * sh)) for i, s in enumerate(segs) if s[0] == "fix"}
    gx: list[float | None] = [None] * n_gaze
    gy: list[float | None] = [None] * n_gaze
    fix_of, blink_of = [0] * n_gaze, [0] * n_gaze
    fixations, saccades, blinks = [], [], []

    def t_end(i1):
        return gaze_ns[i1] if i1 < n_gaze else gaze_ns[-1] + 5_000_000
    for si, (kind, i0, i1) in enumerate(segs):
        start, end = gaze_ns[i0], t_end(i1)
        if kind == "fix":
            cx, cy = centres[si]
            fid = len(fixations) + 1
            for i in range(i0, i1):
                gx[i], gy[i], fix_of[i] = round(cx + rnd.gauss(0, 2), 3), round(cy + rnd.gauss(0, 2), 3), fid
            fixations.append({"id": fid, "start_ns": start, "end_ns": end, "duration_ms": round((end - start) / 1e6, 3), "x_px": round(cx, 3), "y_px": round(cy, 3)})
        elif kind == "blink":
            bid = len(blinks) + 1
            for i in range(i0, i1):
                blink_of[i] = bid
                if blink_cells == "keep":                  # the real exports keep a (meaningless) position during a blink; this one is far from every fixation
                    gx[i], gy[i] = round(0.5 * sw + i % 7, 3), round(0.97 * sh - i % 5, 3)
            blinks.append({"id": bid, "start_ns": start, "end_ns": end, "duration_ms": round((end - start) / 1e6, 3)})
        else:
            ax, ay = next((centres[j] for j in range(si - 1, -1, -1) if j in centres), (800.0, 600.0))
            bx, by = next((centres[j] for j in range(si + 1, len(segs)) if j in centres), (ax, ay))
            for i in range(i0, i1):
                f = (i - i0 + 1) / (i1 - i0 + 1)
                gx[i], gy[i] = round(ax + (bx - ax) * f, 3), round(ay + (by - ay) * f, 3)
            amp = math.hypot(bx - ax, by - ay)
            dur_ms = (end - start) / 1e6
            saccades.append({"id": len(saccades) + 1, "start_ns": start, "end_ns": end, "duration_ms": round(dur_ms, 3), "amplitude_px": round(amp, 3),
                             "amplitude_deg": round(amp * 0.0281, 3), "mean_velocity_px_s": round(amp / (dur_ms / 1000.0), 3),
                             "peak_velocity_px_s": round(1.6 * amp / (dur_ms / 1000.0), 3)})
    unworn_from = start_ns + int(0.45 * duration_ns)
    gaze_worn = [0 if (duration_ns >= 20 * NS and unworn_from <= t < unworn_from + NS) else 1 for t in gaze_ns]

    # ---- eye states (same time stamps as gaze)
    pupil = None
    if with_pupil:
        left, right = [], []
        for i, t in enumerate(gaze_ns):
            if blink_of[i]:
                left.append(None)
                right.append(None)
            else:
                s = (t - start_ns) / 1e9
                left.append(round(3.0 + 0.4 * math.sin(2 * math.pi * s / 9.0) + rnd.gauss(0, 0.02), 3))
                right.append(round(3.1 + 0.4 * math.sin(2 * math.pi * s / 9.0 + 0.3) + rnd.gauss(0, 0.02), 3))
        pupil = {"ns": list(gaze_ns), "left": left, "right": right}

    # ---- events
    events = [{"t_ns": start_ns, "name": "recording.begin", "type": "recording"}]
    events += [{"t_ns": start_ns + round(sec * NS), "name": name, "type": "marker"} for name, sec in markers]
    events += [{"t_ns": start_ns + max(0, duration_ns - NS), "name": "recording.end", "type": "recording"}]

    # ---- member names
    local_start = start_ns + 7200 * NS                                      # a made-up "local" time: UTC + 2 h
    folder = f"{_iso(local_start, 0)[:10]}_{_iso(local_start, 0)[11:19].replace(':', '-')}-{recording_id.replace('-', '')[:8]}/"
    video_name = f"{wearer_id.replace('-', '')[:8]}_{_iso(local_start)[:19].replace(':', '-')}-{_iso(local_start + duration_ns)[:19].replace(':', '-')}.mp4"
    video = video_bytes if video_bytes is not None else fixtures.random_bytes(150_000, seed)
    omitted = {f[3:] for f in faults if f.startswith("no:")}

    # ---- text of the small members
    info = {"android_device_id": device_id, "android_device_model": "synthetic phone", "android_device_name": "synthetic-device",
            "app_version": "0.0.0-synthetic", "calib_version": 1, "data_format_version": "2.0", "duration": duration_ns, "firmware_version": [1, 2],
            "frame_id": 1, "frame_name": "Scene", "gaze_frequency": 200, "gaze_mode": "default", "gaze_offset": [0.0, 0.0],
            "module_serial_number": serial, "os_version": "14", "pipeline_version": "0.0", "recording_id": recording_id, "start_time": start_ns,
            "template_data": {}, "wearer_id": wearer_id, "wearer_ied": 63, "wearer_name": wearer_name, "workspace_id": workspace_id}
    if "no_start_time" in faults:
        del info["start_time"]
    for key, value in (info_overrides or {}).items():
        if value is None:
            info.pop(key, None)
        else:
            info[key] = value
    info_text = "not json at all {" if "bad_info_json" in faults else json.dumps(info, indent=1)
    scene = {"camera_matrix": [[890.0, 0.0, 800.0], [0.0, 890.0, 600.0], [0.0, 0.0, 1.0]], "distortion_coefficients": [0.0] * 8, "serial_number": serial}

    def csv_text(header, rows):
        return ",".join(header) + "\n" + "".join(",".join(str(v) for v in r) + "\n" for r in rows)
    sections = csv_text(SECTIONS_HEADER, [[section_id, recording_id, "Synthetic recording", wearer_id, wearer_name, start_ns, start_ns + duration_ns,
                                           "recording.begin", "recording.end"]])
    small: dict[str, str] = {
        "info.json": info_text,
        "scene_camera.json": json.dumps(scene),
        "world_timestamps.csv": csv_text(WORLD_HEADER, ([section_id, recording_id, t] for t in frame_ns)),
        "events.csv": csv_text(EVENTS_HEADER, ([recording_id, e["t_ns"], e["name"], e["type"]] for e in events)),
        "fixations.csv": csv_text(FIXATIONS_HEADER, ([section_id, recording_id, f["id"], f["start_ns"], f["end_ns"], f["duration_ms"], f["x_px"], f["y_px"],
                                                      round((f["x_px"] - 800) / 800 * 45, 3), round((600 - f["y_px"]) / 600 * 35, 3)] for f in fixations)),
        "saccades.csv": csv_text(SACCADES_HEADER, ([section_id, recording_id, s["id"], s["start_ns"], s["end_ns"], s["duration_ms"], s["amplitude_px"],
                                                    s["amplitude_deg"], s["mean_velocity_px_s"], s["peak_velocity_px_s"]] for s in saccades)),
        "blinks.csv": csv_text(BLINKS_HEADER, ([section_id, recording_id, b["id"], b["start_ns"], b["end_ns"], b["duration_ms"]] for b in blinks)),
        "labels.csv": csv_text(LABELS_HEADER, []),
        "template.csv": csv_text(TEMPLATE_HEADER, []),
    }

    def gaze_lines():
        head = f",{recording_id},"                                           # section id is added in front
        for i, t in enumerate(gaze_ns):
            if gx[i] is None:
                yield f"{section_id}{head}{t},,,,,,,{gaze_worn[i]},,{blink_of[i]},,"
            else:
                x, y = gx[i], gy[i]
                yield (f"{section_id}{head}{t},{x},{y},{x - 3:.3f},{y:.3f},{x + 3:.3f},{y:.3f},{gaze_worn[i]},{fix_of[i] or ''},{blink_of[i] or ''},"
                       f"{(x - 800) / 800 * 45:.3f},{(600 - y) / 600 * 35:.3f}")

    def eye_state_lines():
        head = f",{recording_id},"
        for i, t in enumerate(gaze_ns):
            if pupil["left"][i] is None:
                yield f"{section_id}{head}{t}" + "," * 20
            else:
                yield (f"{section_id}{head}{t},{pupil['left'][i]},{pupil['right'][i]},-31.0,0.5,-35.0,31.0,0.5,-35.0,0.1,0.0,-0.9,-0.1,0.0,-0.9,"
                       f"0.7,-0.6,9.5,0.7,-0.6,9.4")

    def imu_lines():
        tail = ",0.1,0.2,0.3,0.01,0.02,0.98,1.0,2.0,3.0,1.0,0.0,0.0,0.0"
        for t in range(start_ns, start_ns + duration_ns, 10_000_000):
            yield f"{section_id},{recording_id},{t}{tail}"

    big = {"gaze.csv": (GAZE_HEADER, gaze_lines), "imu.csv": (IMU_HEADER, imu_lines)}
    if "empty_gaze" in faults:
        big["gaze.csv"] = (GAZE_HEADER, lambda: iter(()))
    if with_pupil:
        big["3d_eye_states.csv"] = (EYE_STATES_HEADER, eye_state_lines)

    # ---- assemble: the stored members through tests/fixtures.build_zip (video with a longer LOCAL extra field), then the deflated tables appended
    stored: list[tuple[str, bytes, bytes, bytes]] = []
    local_extra = struct.pack("<HH", 0xCAFE, 24) + bytes(range(24))
    central_extra = struct.pack("<HH", 0xCAFE, 4) + b"abcd"
    video_ext = fixtures.random_bytes(2_000, seed + 1)
    if "compressed_video" not in faults and "video" not in omitted:
        stored.append((folder + video_name, video, local_extra, central_extra))
    if "two_videos" in faults:
        stored.append((folder + "second_" + video_name, video_ext, local_extra, central_extra))
    if "mac_junk" in faults:
        stored.append(("__MACOSX/" + folder + "._" + video_name, fixtures.random_bytes(4_096, seed + 2), b"", b""))
    if "two_recordings" in faults:
        stored.append((folder.rstrip("/") + "-copy/info.json", info_text.encode("utf-8"), b"", b""))
    tops = {"sections.csv": sections, "enrichment_info.txt": "Synthetic enrichment: Timeseries Data + Scene Video\n"}
    members: list[tuple[str, str | None, tuple | None]] = []              # (name, text, (header, generator)) in write order
    for name, text in tops.items():
        members.append((name, text, None))
    for name, text in small.items():
        members.append((folder + name, text, None))
    for name, spec in big.items():
        members.append((folder + name, None, spec))
    members = [m for m in members if m[0].rsplit("/", 1)[-1] not in omitted]
    if not deflate:
        for name, text, spec in members:
            if spec is None:
                stored.append((name, text.encode("utf-8"), b"", b""))
            else:
                stored.append((name, (",".join(spec[0]) + "\n" + "".join(_chunks(spec[1]()))).encode("utf-8"), b"", b""))
    fixtures.build_zip(path, stored)
    if deflate or "compressed_video" in faults:
        with zipfile.ZipFile(path, "a", compression=zipfile.ZIP_DEFLATED) as zf:
            if "compressed_video" in faults:
                zi = zipfile.ZipInfo(folder + video_name, _ZIP_DATE)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(zi, video)
            if deflate:
                for name, text, spec in members:
                    zi = zipfile.ZipInfo(name, _ZIP_DATE)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    if spec is None:
                        zf.writestr(zi, text.encode("utf-8"))
                    else:
                        with zf.open(zi, "w") as f:
                            f.write((",".join(spec[0]) + "\n").encode("utf-8"))
                            for chunk in _chunks(spec[1]()):
                                f.write(chunk.encode("utf-8"))
    return {
        "path": str(path), "folder": folder, "video_name": video_name, "video_len": len(video), "video_bytes": video,
        "recording_id": recording_id, "wearer_id": wearer_id, "wearer_name": wearer_name, "serial": serial,
        "secrets": [recording_id, wearer_id, wearer_name, serial, device_id, workspace_id, section_id],
        "start_ns": start_ns, "duration_ns": duration_ns, "fps": fps, "n_frames": n_frames, "frame_ns": frame_ns,
        "gaze_ns": gaze_ns, "n_gaze": n_gaze, "gaze_x": gx, "gaze_y": gy, "gaze_worn": gaze_worn, "gaze_blink": blink_of,
        "fixations": fixations, "saccades": saccades, "blinks": blinks, "events": events, "pupil": pupil,
        "width_px": SCENE_SIZE[0], "height_px": SCENE_SIZE[1],
    }


def replace_member(src, dst, basename: str, data: bytes | None) -> None:
    """Copy the zip `src` to `dst` with the member whose file name ends in `basename` replaced by `data` (None = left out); for error-path tests.
    Compression methods are kept (the video stays stored, but loses its odd local extra field)."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for zi in zin.infolist():
            payload = zin.read(zi)
            if zi.filename.rsplit("/", 1)[-1] == basename:
                if data is None:
                    continue
                payload = data
            out = zipfile.ZipInfo(zi.filename, zi.date_time)
            out.compress_type = zi.compress_type
            zout.writestr(out, payload)


def read_member(src, basename: str) -> bytes:
    """The bytes of the member of the zip `src` whose file name ends in `basename`."""
    with zipfile.ZipFile(src) as zf:
        return zf.read(next(n for n in zf.namelist() if n.rsplit("/", 1)[-1] == basename))


def append_rows(src, dst, basename: str, lines: list[str]) -> None:
    """Copy the zip `src` to `dst` with `lines` (CSV rows as text) added at the end of the table `basename`."""
    text = read_member(src, basename).decode("utf-8")
    replace_member(src, dst, basename, (text if text.endswith("\n") else text + "\n").encode("utf-8") + "".join(line + "\n" for line in lines).encode("utf-8"))


# =====================================================================================================================
# GPX
# =====================================================================================================================
def gpx_points(*, start_ns: int = GPX_START_NS, seconds: int = 300, step_s: float = 1.0, seed: int = 1, lat0: float = LAT0, lon0: float = LON0) -> list[dict]:
    """A made-up walk: points at 1.1-1.5 m/s with slowly changing direction (the course runs through the 0/360 wrap now and then)."""
    rnd = random.Random(seed)
    lat, lon, heading = lat0, lon0, rnd.uniform(0, 360)
    out = []
    for i in range(int(seconds / step_s) + 1):
        speed = rnd.uniform(1.1, 1.5)
        heading = (heading + rnd.gauss(0, 6)) % 360
        lat += speed * step_s * math.cos(math.radians(heading)) / 111_320.0
        lon += speed * step_s * math.sin(math.radians(heading)) / (111_320.0 * math.cos(math.radians(lat)))
        out.append({"t_ns": start_ns + round(i * step_s * NS), "lat": round(lat, 7), "lon": round(lon, 7), "ele": round(412.0 + 2 * math.sin(i / 30), 2),
                    "speed": round(speed, 3), "course": round(heading, 2), "hacc": round(rnd.uniform(3, 8), 2), "vacc": round(rnd.uniform(2, 5), 2)})
    return out


def build_gpx(*, start_ns: int = GPX_START_NS, seconds: int = 300, step_s: float = 1.0, seed: int = 1, version: str = "1.1", extensions: bool = True,
              frac_digits: int = 0, tz_offset_min: int = 0, bad_points: int = 0, zero_fix_at: tuple[int, ...] = ()) -> bytes:
    """An iPhone-style GPX file (GPX 1.1: <trkpt lat lon><ele/><time/><extensions><speed/><course/><hAcc/><vAcc/></extensions></trkpt>).
    version="1.0" writes the older namespace with <course> and <speed> directly in the point. frac_digits: fractional second digits in <time>;
    tz_offset_min: write the times with that offset instead of Z. bad_points: inserts that many points without <time> and as many without a
    latitude (a reader must skip them and say so). zero_fix_at: indices of points that are written with latitude 0 and longitude 0 (what a phone reports
    without a fix; a reader must treat them as having no position)."""
    pts = gpx_points(start_ns=start_ns, seconds=seconds, step_s=step_s, seed=seed)
    for k in zero_fix_at:
        pts[k] = {**pts[k], "lat": 0, "lon": 0}                                       # synthetic-ok (the position of a phone without a fix)
    ns_uri = "http://www.topografix.com/GPX/1/1" if version == "1.1" else "http://www.topografix.com/GPX/1/0"
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<gpx version="{version}" creator="Synthetic phone app" xmlns="{ns_uri}">',
             f"  <metadata><time>{_iso(start_ns + 10_000 * NS)}</time></metadata>", "  <trk>", "    <name>Synthetic walk</name>", "    <trkseg>"]
    for k, p in enumerate(pts):
        t = _iso(p["t_ns"], frac_digits, tz_offset_min)
        if version == "1.1":
            ext = (f"<extensions><speed>{p['speed']}</speed><course>{p['course']}</course><hAcc>{p['hacc']}</hAcc><vAcc>{p['vacc']}</vAcc></extensions>"
                   if extensions else "")
            lines.append(f'      <trkpt lat="{p["lat"]}" lon="{p["lon"]}"><ele>{p["ele"]}</ele><time>{t}</time>{ext}</trkpt>')
        else:
            lines.append(f'      <trkpt lat="{p["lat"]}" lon="{p["lon"]}"><ele>{p["ele"]}</ele><time>{t}</time><course>{p["course"]}</course>'
                         f'<speed>{p["speed"]}</speed></trkpt>')
        if k < bad_points:
            lines.append(f'      <trkpt lat="{p["lat"]}" lon="{p["lon"]}"><ele>{p["ele"]}</ele></trkpt>')
            lines.append(f'      <trkpt lon="{p["lon"]}"><time>{t}</time></trkpt>')
    lines += ["    </trkseg>", "  </trk>", "</gpx>", ""]
    return "\n".join(lines).encode("utf-8")


# =====================================================================================================================
# study database (the subset the viewer reads)
# =====================================================================================================================
SCHEMA_SQL = """
CREATE TABLE data_dictionary (table_name TEXT NOT NULL, column_name TEXT NOT NULL, unit TEXT, description TEXT NOT NULL, rule TEXT,
  PRIMARY KEY (table_name, column_name));
CREATE TABLE participant (participant_id TEXT PRIMARY KEY, study_day TEXT NOT NULL, empatica_id TEXT, neon_recording_id TEXT, wrist TEXT, note TEXT);
CREATE TABLE walk (participant_id TEXT PRIMARY KEY REFERENCES participant(participant_id), first_fix_utc TEXT NOT NULL, last_fix_utc TEXT NOT NULL,
  n_fix INTEGER NOT NULL);
CREATE TABLE gps_fix (participant_id TEXT NOT NULL REFERENCES participant(participant_id), t_utc TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  ele_m REAL, speed_ms REAL, course_deg REAL, hacc_m REAL, vacc_m REAL, n_raw INTEGER NOT NULL, PRIMARY KEY (participant_id, t_utc)) WITHOUT ROWID;
CREATE TABLE neon_recording (recording_id TEXT PRIMARY KEY, participant_id TEXT REFERENCES participant(participant_id), source_logical_id TEXT,
  start_ns INTEGER NOT NULL, start_utc TEXT NOT NULL, end_ns INTEGER NOT NULL, end_utc TEXT NOT NULL, first_gaze_ns INTEGER, last_gaze_ns INTEGER,
  n_gaze INTEGER, duration_s REAL, app_version TEXT, data_format_version TEXT);
"""
TABLES = ("data_dictionary", "participant", "walk", "gps_fix", "neon_recording", "analysis_minute")


def _wave(base, amp, period, shift=0.0):
    return lambda k, w, r: base + amp * math.sin((k + shift) / period)


def _in(walk_only, f):
    return (lambda k, w, r: f(k, w, r) if w else None) if walk_only else f


# (column, sql type, unit, description or None for "no dictionary row", kind, generator)   kind: num | text | empty | mixed | blank
MINUTE_SPEC = [
    ("gps_lat", "REAL", "deg", "median position in the minute (empty without a fix)", "num", _in(True, lambda k, w, r: LAT0 + 0.0004 * math.sin(k / 5))),
    ("gps_lon", "REAL", "deg", "median position in the minute", "num", _in(True, lambda k, w, r: LON0 + 0.0006 * math.cos(k / 5))),
    ("gps_speed_ms", "REAL", "m/s", "mean phone speed", "num", _in(True, _wave(1.2, 0.2, 3))),
    ("gps_dist_m", "REAL", "m", "distance walked: sum of straight steps between consecutive fixes (steps faster than 4 m/s are ignored)", "num",
     _in(True, _wave(72, 8, 4))),
    ("gps_n_fix", "INTEGER", None, "GPS seconds with a fix in the minute (0 = none)", "num", lambda k, w, r: 60 if w else 0),
    ("gps_hacc_m", "REAL", "m", "worst horizontal accuracy", "num", _in(True, lambda k, w, r: 4.0 + k % 3)),
    ("emp_hr_bpm", "REAL", "bpm", "heart rate", "num", lambda k, w, r: None if k in (3, 4, 11) else round(70 + 25 * math.sin(k / 8) + r.uniform(-1, 1), 2)),
    ("emp_steps", "REAL", "steps/min", "steps", "num", _wave(80, 30, 5)),
    ("emp_skin_temp_c", "REAL", "degC", "WRIST SKIN temperature, not air temperature", "num", _wave(33.5, 0.8, 9)),
    ("emp_met", "REAL", "MET", "MET", "num", _wave(3.0, 0.5, 6)),
    ("emp_wear_pct", "REAL", "%", "wearing detection", "num", lambda k, w, r: 100.0),
    ("emp_hr_flag", "TEXT", None, "screening flags, ';'-separated; empty = no concern", "text", lambda k, w, r: ["", "", "jump", "missing:warmup"][k % 4]),
    ("emp_activity_class", "TEXT", None, "still / walking / generic", "text", lambda k, w, r: "walking" if w else "still"),
    ("emp_intensity", "TEXT", None, "sedentary / LPA / MPA / VPA, derived from MET [same value as the wristband table of that minute]", "text",
     lambda k, w, r: "LPA"),
    ("emp_prv_rmssd_ms", "REAL", "ms", "pulse-rate variability - only computed at rest, empty while walking", "empty", lambda k, w, r: None),
    ("emp_resp_brpm", "REAL", "breaths/min", "respiratory rate - only computed at rest, empty while walking", "empty", lambda k, w, r: None),
    ("atmo_temp_c", "REAL", "degC", "air temperature at the air sensor (see caveats: sun, body, warm-up)", "num",
     lambda k, w, r: None if k < 3 else round(29 + 3.5 * math.exp(-((k - 12) / 6.0) ** 2) + r.uniform(-0.05, 0.05), 3)),
    ("atmo_rh_pct", "REAL", "%", "relative humidity", "num", _wave(38, 2.5, 7)),
    ("atmo_pm25", "REAL", "ug/m3", "PM2.5", "num", _wave(6, 2, 4)),
    ("atmo_co2_ppm", "REAL", "ppm", "CO2", "num", _wave(520, 40, 5)),
    ("atmo_warmup", "INTEGER", None, "1 = less than 90 min since the sensor started reporting (a flag only, not a validity indicator)", "num",
     lambda k, w, r: 1 if k < 8 else 0),
    ("atmo_charging", "TEXT", None, "yes = on the charger, blank = not charging", "text", lambda k, w, r: ""),
    ("atmo_alt_m", "REAL", "m", "altitude (only some rows)", "empty", lambda k, w, r: None),
    ("atmo_pos_err_m", "REAL", "m", "position error (only some rows)", "empty", lambda k, w, r: None),
    ("atmo_lat", "REAL", "deg", "latitude stored in the air sensor export; coarse", "num", lambda k, w, r: LAT0 + 0.001),
    ("atmo_lon", "REAL", "deg", "longitude stored in the air sensor export; same caveat as latitude", "num", lambda k, w, r: LON0 + 0.001),
    ("ref_tl_c", "REAL", "degC", "reference station air temperature: the last 10-minute reading at or before the minute (up to 10 min old)", "num",
     lambda k, w, r: round(29.0 + 0.3 * (k // 10), 2)),
    ("ref_cglo_wm2", "REAL", "W/m2", "reference station global radiation: the 10-minute mean that contains the minute", "num",
     lambda k, w, r: 600.0 + 10 * (k // 10)),
    ("ref_tl_flag", "INTEGER", None, "quality code of the reading [same value as the station table of that minute]", "num", lambda k, w, r: 12),
    ("neon_n_seconds", "INTEGER", None, "seconds of eye-tracker data in the minute (60 = complete)", "eye", lambda k, w, r: 60),
    ("neon_pupil_left_mm", "REAL", "mm", "mean pupil diameter left (worn samples)", "eye", _wave(3.0, 0.3, 6)),
    ("neon_pupil_right_mm", "REAL", "mm", "mean pupil diameter right", "eye", _wave(3.1, 0.3, 6)),
    ("neon_n_blinks", "INTEGER", None, "blinks that START in the minute; 0 when the eye tracker ran that minute but no blink started, NULL when there is no "
     "eye-tracker data", "eye", lambda k, w, r: k % 5),
    # ---- oddities, to test the selection rules
    ("emp_mixed", "NUM", None, "numbers with one piece of text in the middle", "mixed", lambda k, w, r: "n/a" if k == 5 else float(k)),
    ("atmo_blank_gaps", "NUM", "ppm", "numbers; empty text where nothing was measured", "blank", lambda k, w, r: "" if k % 4 == 0 else float(k)),
    ("emp_unlisted_value", "REAL", None, None, "num", lambda k, w, r: float(k)),
    ("emp_paren_first", "REAL", "x", "(see the table notes) a value whose description starts with a bracket", "num", lambda k, w, r: 1.5),
    ("ref_long_label", "REAL", "m/s", "wind speed of the station measured over a window that is far too long to be a sensible short label for a track",
     "num", lambda k, w, r: 2.5),
    ("quality_index", "REAL", None, "overall quality index of the minute", "num", _wave(0.8, 0.1, 5)),
]
_FRONT = [("participant", "TEXT"), ("date", "TEXT"), ("time_local", "TEXT"), ("time_utc", "TEXT"), ("phase", "TEXT"), ("walk_min", "INTEGER")]


def _floor_minute(ns: int) -> int:
    return ns - ns % (60 * NS)


def build_urban_heat_db(path, *, export: dict | None = None, participant: str = "P01", pad_min: int = 2, seed: int = 1, omit_tables: tuple[str, ...] = (),
                        others: int = 1, wal: bool = False) -> dict:
    """Write a SQLite file with the tables the viewer reads (participant, walk, gps_fix, neon_recording, data_dictionary, analysis_minute), shaped
    like the study database. `export` is the dict returned by build_export_zip: the recording id is the same, the walk (first and last GPS
    fix) lies inside the recording (15 % to 85 % of it), analysis_minute has one row per UTC minute from the first walk minute minus pad_min to
    the last plus pad_min (time_utc = START of the minute). `others` = number of further participants with data of their own (to prove that only
    one participant is read). omit_tables leaves tables out (error tests). wal=True saves the file in WAL journal mode (cleanly closed: there is
    no -wal / -shm file next to it afterwards).

    Returns: recording_id, participant, minute_ns (grid, start of each minute), walk_first_ns, walk_last_ns, route (gps_fix rows as dicts),
    columns (all analysis_minute columns), numeric_columns (kind num/eye/blank with at least one number), text_columns, empty_columns,
    mixed_columns, values (column -> list per minute, None = NULL), dictionary (column -> (unit, description)), other_participants."""
    rnd = random.Random(seed + 100)
    start_ns = export["start_ns"] if export else START_NS
    duration_ns = export["duration_ns"] if export else 20 * 60 * NS
    recording_id = export["recording_id"] if export else _uuid(rnd)
    end_ns = start_ns + duration_ns
    day = _iso(start_ns)[:10]

    def one(pid: str, rec_id: str, shift_ns: int, offset: float, with_eye: bool) -> dict:
        w0 = -(-(start_ns + int(0.15 * duration_ns) + shift_ns) // NS) * NS          # first fix: a whole second
        w1 = ((start_ns + int(0.85 * duration_ns) + shift_ns) // NS) * NS
        pts = gpx_points(start_ns=w0, seconds=(w1 - w0) // NS, seed=seed + len(pid) + int(offset))
        gps = []
        for i, p in enumerate(pts):
            if 20 <= i < 25:
                continue                                                          # a GPS gap: nothing is interpolated
            gps.append({"t_utc": _iso(p["t_ns"]), "t_ns": p["t_ns"], "lat": p["lat"], "lon": p["lon"], "ele_m": p["ele"],
                        "speed_ms": None if i % 50 == 7 else p["speed"], "course_deg": p["course"], "hacc_m": None if i % 60 == 9 else p["hacc"],
                        "vacc_m": p["vacc"], "n_raw": 2 if i % 40 == 5 else 1})
        first_min, last_min = _floor_minute(w0), _floor_minute(w1)
        grid = list(range(first_min - pad_min * 60 * NS, last_min + pad_min * 60 * NS + 1, 60 * NS))
        r = random.Random(seed + len(pid))
        rows, values = [], {c[0]: [] for c in MINUTE_SPEC}
        for k, m in enumerate(grid):
            walk = first_min <= m <= last_min
            ran = with_eye and m + 60 * NS > start_ns and m < end_ns                # the eye tracker ran in (part of) this minute
            off_min = _eu_offset_min(m)
            row = [pid, day, _iso(m + off_min * 60 * NS)[:19] + f"+{off_min // 60:02d}:00", _iso(m, 0),
                   "pre" if m < first_min else ("post" if m > last_min else "walk"), (m - first_min) // (60 * NS)]
            for col, typ, unit, desc, kind, gen in MINUTE_SPEC:
                v = gen(k, walk, r)
                if kind == "eye" and not ran:
                    v = None
                if isinstance(v, float):
                    v = round(v + offset if col.startswith(("emp_hr", "atmo_temp")) else v, 4)
                values[col].append(v)
                row.append(v)
            rows.append(row)
        return {"pid": pid, "rec_id": rec_id, "w0": w0, "w1": w1, "gps": gps, "grid": grid, "rows": rows, "values": values}

    people = [one(participant, recording_id, 0, 0.0, True)]
    for j in range(others):
        people.append(one(f"P{j + 2:02d}", _uuid(rnd), 90 * NS * (j + 1), 100.0 * (j + 1), False))

    Path(path).unlink(missing_ok=True)
    con = sqlite3.connect(str(path))
    try:
        con.executescript(SCHEMA_SQL)
        cols = _FRONT + [(c[0], c[1]) for c in MINUTE_SPEC]
        con.execute("CREATE TABLE analysis_minute (" + ", ".join(f'"{n}" {t}' for n, t in cols) + ")")
        con.execute("CREATE UNIQUE INDEX idx_analysis_minute ON analysis_minute (participant, time_utc)")
        dictionary = {}
        for col, typ, unit, desc, kind, gen in MINUTE_SPEC:
            if desc is not None:
                con.execute("INSERT INTO data_dictionary VALUES ('analysis_minute', ?, ?, ?, NULL)", (col, unit, desc))
                dictionary[col] = (unit, desc)
        con.execute("INSERT INTO data_dictionary VALUES ('gps_fix', 'lat', 'deg', 'latitude', NULL)")
        for who in people:
            con.execute("INSERT INTO participant VALUES (?, ?, NULL, ?, NULL, NULL)", (who["pid"], day, who["rec_id"]))
            con.execute("INSERT INTO walk VALUES (?, ?, ?, ?)", (who["pid"], who["gps"][0]["t_utc"], who["gps"][-1]["t_utc"], len(who["gps"])))
            con.executemany("INSERT INTO gps_fix VALUES (?,?,?,?,?,?,?,?,?,?)",
                            [(who["pid"], g["t_utc"], g["lat"], g["lon"], g["ele_m"], g["speed_ms"], g["course_deg"], g["hacc_m"], g["vacc_m"], g["n_raw"])
                             for g in who["gps"]])
            con.execute("INSERT INTO neon_recording VALUES (?, ?, NULL, ?, ?, ?, ?, NULL, NULL, NULL, ?, '0.0.0-synthetic', '2.0')",
                        (who["rec_id"], who["pid"], start_ns, _iso(start_ns), end_ns, _iso(end_ns), duration_ns / 1e9))
            con.executemany("INSERT INTO analysis_minute VALUES (" + ",".join("?" * len(cols)) + ")", who["rows"])
        for t in omit_tables:
            con.execute(f'DROP TABLE "{t}"')
        con.commit()
        if wal:
            con.execute("PRAGMA journal_mode=WAL")
            con.commit()
    finally:
        con.close()
    me = people[0]
    kinds = {c[0]: c[4] for c in MINUTE_SPEC}
    has_number = {c: any(isinstance(v, (int, float)) for v in vals) for c, vals in me["values"].items()}
    return {
        "path": str(path), "recording_id": recording_id, "participant": participant, "minute_ns": me["grid"], "walk_first_ns": me["gps"][0]["t_ns"],
        "walk_last_ns": me["gps"][-1]["t_ns"], "route": me["gps"], "columns": [n for n, _ in cols],
        "numeric_columns": [c for c in kinds if kinds[c] in ("num", "eye", "blank") and has_number[c]],
        "text_columns": [c for c in kinds if kinds[c] == "text"], "empty_columns": [c for c in kinds if kinds[c] == "empty"],
        "mixed_columns": [c for c in kinds if kinds[c] == "mixed"], "values": me["values"], "dictionary": dictionary,
        "other_participants": [(p["pid"], p["rec_id"]) for p in people[1:]],
    }
