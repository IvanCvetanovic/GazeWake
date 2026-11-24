"""Made-up clips that look like the scene video of a real recording, and the re-packing of a public sample recording for the Qt Multimedia player's tests.

PyAV is used here to MAKE and to DECODE (clip maker, oracle); the player under test does not use it. Nothing real is in the clips: the picture is a gradient with
a moving square and the picture number written into the corner as sixteen black / white blocks (`makeclip.py`), so a decoded picture can say which one it is.

Recipes (measured on the public sample recordings with `mp4_info.py`; the sample recordings are NOT the owner's own recordings):

  neon_like   the camera stream of a native recording: H.264 Baseline level 3.1, yuv420p, limited ("unspecified") colour range, 1600 x 1200, nominal 30 pictures a
              second with about +-1 ms of jitter in the time stamps, no B-frames, a key frame every 60 pictures (a closed GOP, as Baseline has no B-frames).
  neon_like_cb  the same with the flags x264 writes (Constrained Baseline): Qt hands it to the graphics card, which it does NOT do for the camera's own Baseline
              (the profile_compatibility byte 0x80 of neon_like is what the public samples have; Qt decodes those by software even when hardware decoding is on)
  cloud_like  the cloud export: H.264 Main level 4.0, yuv420p, no B-frames, a key frame every 12 pictures, gaps between pictures of 33.3 and 50 ms, mixed.
  cloud_like_b  the same stream with two B-frames (Main 4.0, closed GOP of 12): pictures stored out of order; no recording looked at has B-frames, this is the hard case.
  full_range_like  full-range H.264 Main (video_full_range_flag = 1), a key frame every 30 pictures.
  open_gop_like  not what a camera writes but the case the player must not get wrong: H.264 High with B-frames and an OPEN GOP (a key frame that is no IDR picture, with
              pictures after it in the stream that are shown before it: "leading pictures"). x264 writes one with profile high, preset fast and the x264 parameters
              keyint=30:min-keyint=10:scenecut=0:bframes=3:open-gop=1:b-adapt=0 (640 x 480, a key frame every 30 pictures; the number of leading pictures depends on the
              encoder's choices, so a test asks for "some", not for a number). The "x264 cannot write an open GOP" of the first round was wrong.
  hevc_like   H.265 (libx265; `find_hevc_encoder()` says whether this PyAV has one), no B-frames, closed GOP of 30: the reader cannot read the colour range of H.265.

    make_recipe(folder, "neon_like", n=240, width=1600, height=1200)       # writes neon_like.mp4 and a made-up export zip neon_like.zip, returns what it wrote
    sample_stream(zip_path, folder)                                        # a public sample re-packed with the video STORED and a frame table from its .time file
    GAZEWAKE_SAMPLE_ZIP_DIR                                                # the folder the tests look in for the public samples (they skip when it is not set)

The public samples are read only, never copied into the repository; `sample_stream` writes its re-packed copy into the folder it is given.
"""
from __future__ import annotations

import os
import random
import struct
import zipfile
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

__all__ = ["RECIPES", "Recipe", "neon_like_times", "cloud_like_times", "encode_clip", "make_recipe", "find_hevc_encoder", "SAMPLE_NAMES", "sample_dir", "find_sample",
           "sample_stream", "SampleStream", "set_constraint_flags", "stored_member_of", "NATIVE", "CLOUD", "read_time_file", "read_timestamps_csv"]

NEON_TIME_BASE_DEN = 90000


@dataclass(frozen=True)
class Recipe:
    name: str
    options: dict                       # libx264 options (a private option of FFmpeg's libx264 wrapper, or "x264-params")
    gop: int
    width: int = 1600
    height: int = 1200
    pix_fmt: str = "yuv420p"
    full_range: bool = False
    time_base_den: int = NEON_TIME_BASE_DEN
    noise_rows: int = 150
    bitrate: int = 8_000_000
    times: str = "neon"                 # "neon" or "cloud"
    constraint_flags: int | None = None  # the profile_compatibility byte to write into the video's index (the camera of the public samples writes 0x80: a Baseline that is NOT "constrained")
    codec: str = "libx264"               # the encoder (a recipe of H.265 says "libx265")
    note: str = ""


RECIPES = {
    "neon_like": Recipe("neon_like", {"profile": "baseline", "level": "3.1", "preset": "veryfast", "bf": "0"}, gop=60, times="neon", constraint_flags=0x80,
                        note="Baseline 3.1 (not constrained: constraint_set0 only, as the camera writes it), no B-frames, closed GOP of 60, +-1 ms jitter, a short first gap"),
    "neon_like_cb": Recipe("neon_like_cb", {"profile": "baseline", "level": "3.1", "preset": "veryfast", "bf": "0"}, gop=60, times="neon",
                           note="the same stream as neon_like but a CONSTRAINED Baseline (x264's own flags): the graphics card decodes it, which it does not do for the camera's own"),
    "full_range_like": Recipe("full_range_like", {"profile": "main", "level": "3.1", "preset": "veryfast", "bf": "0"}, gop=30, times="neon", full_range=True,
                              note="full-range video (video_full_range_flag = 1, yuvj420p): hardware decoding gets its colours wrong, software decoding does not"),
    "cloud_like": Recipe("cloud_like", {"profile": "main", "level": "4.0", "preset": "veryfast", "bf": "0"}, gop=12, times="cloud",
                         note="Main 4.0, no B-frames, GOP 12, gaps of 33.3 and 50 ms"),
    "cloud_like_b": Recipe("cloud_like_b", {"profile": "main", "level": "4.0", "preset": "veryfast", "bf": "2"}, gop=12, times="cloud",
                           note="the cloud export's stream WITH B-frames (Main 4.0, two B-frames, closed GOP of 12, gaps of 33.3 and 50 ms): pictures are stored out of order. The recordings "
                                "that were looked at have none, so this is the hard case of the same family, used where the order of the stored pictures matters"),
    "open_gop_like": Recipe("open_gop_like", {"profile": "high", "preset": "fast", "x264-params": "keyint=30:min-keyint=10:scenecut=0:bframes=3:open-gop=1:b-adapt=0"}, gop=30,
                            width=640, height=480, times="neon", noise_rows=60, bitrate=2_000_000,
                            note="High, B-frames and an OPEN GOP: key frames that are no IDR pictures, with leading pictures after them in the stream (x264 can write that)"),
    "hevc_like": Recipe("hevc_like", {"preset": "ultrafast", "x265-params": "bframes=0:open-gop=0:keyint=30:min-keyint=30:scenecut=0:log-level=error"}, gop=30, width=320, height=240,
                        times="neon", noise_rows=20, bitrate=1_000_000, codec="libx265",
                        note="H.265, no B-frames, closed GOP of 30 (pinned so that a test sees the colour range alone, not B-frames or leading pictures)"),
}


def _on_tick_grid(ms: list[float], den: int) -> list[float]:
    return [round(t * den / 1000.0) * 1000.0 / den for t in ms]


def neon_like_times(n: int, seed: int = 1, nominal_ms: float = 1000.0 / 30.0, jitter_ms: float = 1.0, first_gap_ms: float = 12.6,
                    time_base_den: int = NEON_TIME_BASE_DEN) -> list[float]:
    """n picture times: the 30 / s grid, each moved by up to +-jitter_ms, on the tick grid of the video track. The first gap is short (`first_gap_ms`) as in all three
    native public samples (12.6 to 13.6 ms), which makes the smallest gap the one the player's matching tolerance is made of."""
    rnd = random.Random(seed)
    if n < 2:
        return [0.0] * n
    out = [0.0, first_gap_ms] + [first_gap_ms + (i - 1) * nominal_ms + rnd.uniform(-jitter_ms, jitter_ms) for i in range(2, n)]
    return _on_tick_grid(out, time_base_den)


def cloud_like_times(n: int, seed: int = 1, time_base_den: int = NEON_TIME_BASE_DEN) -> list[float]:
    """n picture times with gaps of 33.3 ms (70 %) and 50 ms (30 %), mixed."""
    rnd = random.Random(seed)
    t, out = 0.0, []
    for _ in range(n):
        out.append(t)
        t += 50.0 if rnd.random() < 0.3 else 100.0 / 3.0
    return _on_tick_grid(out, time_base_den)


_HEVC: dict = {}


def find_hevc_encoder() -> str | None:
    """The name of an H.265 encoder of this PyAV that really encodes (libx265, probed with a few pictures: a hardware encoder that is listed may not open on this PC), or None.
    The answer is the same for the whole process."""
    if "hevc" not in _HEVC:
        _HEVC["hevc"] = None
        try:
            import av
            import tempfile
            with tempfile.TemporaryDirectory(prefix="gw_hevc_probe_") as folder:
                encode_clip(Path(folder) / "probe.mp4", [i * 1000.0 / 30 for i in range(4)], width=64, height=64, gop=4, codec="libx265", bitrate=200_000,
                            options={"preset": "ultrafast", "x265-params": "bframes=0:keyint=4:log-level=error"})
                with av.open(str(Path(folder) / "probe.mp4")) as c:
                    if sum(1 for _ in c.decode(c.streams.video[0])) == 4:
                        _HEVC["hevc"] = "libx265"
        except Exception:                                                  # noqa: BLE001 - no PyAV, no libx265, an encoder that does not open: "none here"
            _HEVC["hevc"] = None
    return _HEVC["hevc"]


def encode_clip(path, pts_ms, *, width: int, height: int, gop: int, options: dict, pix_fmt: str = "yuv420p", full_range: bool = False,
                time_base_den: int = NEON_TIME_BASE_DEN, noise_rows: int = 0, bitrate: int = 8_000_000, codec: str = "libx264") -> dict:
    """Write an MP4 (index in front) of `len(pts_ms)` pictures with the given encoder options (`codec` "libx264", or "libx265" for H.265); picture k carries the number k.
    Returns what was written."""
    import av
    from . import makeclip                                                  # (it imports av: kept out of the module's import so that the readers below work without it)
    ticks = [round(t * time_base_den / 1000.0) for t in pts_ms]
    if not ticks or any(b <= a for a, b in zip(ticks, ticks[1:])):
        raise ValueError("the frame times must be increasing and at least one tick apart")
    background = makeclip._gradient(width, height)
    time_base = Fraction(1, time_base_den)
    with av.open(str(path), "w", options={"movflags": "faststart"}) as out:
        stream = out.add_stream(codec, rate=30)
        pixel_format = "yuvj420p" if full_range else pix_fmt
        stream.width, stream.height, stream.pix_fmt = width, height, pixel_format
        stream.time_base = time_base
        ctx = stream.codec_context
        ctx.time_base, ctx.gop_size, ctx.bit_rate = time_base, gop, bitrate
        ctx.options = {k: str(v) for k, v in {**({"sc_threshold": "0"} if codec == "libx264" else {}), **options}.items()}
        for number, tick in enumerate(ticks):
            frame = makeclip._rgb_frame(makeclip.picture(background, width, height, number, noise_rows), width, height).reformat(format=pixel_format)
            frame.pts, frame.time_base = tick, time_base
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    return {"path": str(path), "frames": len(ticks), "width": width, "height": height, "gop": gop, "bytes": os.path.getsize(path), "pts_ms": list(pts_ms)}


def set_constraint_flags(path, flags: int) -> bool:
    """Write the profile_compatibility byte into the avcC box of the video's index and into the sequence parameter set that it holds (x264 writes 0xC0 for Baseline,
    which is "Constrained Baseline"; the camera of the public samples writes 0x80). The pictures are not touched. Returns True when it was done."""
    data = bytearray(Path(path).read_bytes())
    pos = data.find(b"avcC")
    if pos < 0 or pos + 4 + 12 > len(data):
        return False
    p = pos + 4
    if data[p] != 1 or data[p + 8] & 0x1F != 7 or data[p + 2] != data[p + 10]:
        return False
    data[p + 2] = data[p + 10] = flags
    Path(path).write_bytes(bytes(data))
    return True


def make_recipe(folder: Path, name: str, *, n: int = 240, width: int | None = None, height: int | None = None, seed: int = 1, file_name: str | None = None) -> dict:
    """Make `<file_name or name>`.mp4 and a made-up export zip of the same name (the video stored, the frame table = the picture times) in `folder`."""
    import synthetic                                                        # the made-up export builder of tests/ (the caller has put tests/ on the path)
    r = RECIPES[name]
    w, h = width or r.width, height or r.height
    pts = neon_like_times(n, seed, time_base_den=r.time_base_den) if r.times == "neon" else cloud_like_times(n, seed, time_base_den=r.time_base_den)
    stem = file_name or name
    mp4 = Path(folder) / f"{stem}.mp4"
    meta = encode_clip(mp4, pts, width=w, height=h, gop=r.gop, options=r.options, pix_fmt=r.pix_fmt, full_range=r.full_range, time_base_den=r.time_base_den,
                       noise_rows=r.noise_rows, bitrate=r.bitrate, codec=r.codec)
    if r.constraint_flags is not None:
        set_constraint_flags(mp4, r.constraint_flags)
    zp = Path(folder) / f"{stem}.zip"
    synthetic.build_export_zip(zp, video_bytes=mp4.read_bytes(), frame_times_ms=[t - pts[0] for t in pts], deflate=False)
    return {**meta, "zip": str(zp), "mp4": str(mp4), "recipe": name}


# --------------------------------------------------------------------------------------------------------- public sample recordings
# key: (zip name, folders below GAZEWAKE_SAMPLE_ZIP_DIR to look in, end of the name of the scene video member, end of the name of the frame time member).
# "native" recordings carry the camera's own .time file (int64 little-endian nanoseconds); "cloud" style exports a world_timestamps.csv (third column: ns).
SAMPLE_NAMES = {
    "simple": ("simple.zip", ("", "osf_simple"), "Neon Scene Camera v1 ps1.mp4", "Neon Scene Camera v1 ps1.time"),
    "audiovisual": ("audiovisual.zip", ("", "osf_more"), "Neon Scene Camera v1 ps1.mp4", "Neon Scene Camera v1 ps1.time"),
    "PLR": ("PLR.zip", ("", "osf_more"), "Neon Scene Camera v1 ps1.mp4", "Neon Scene Camera v1 ps1.time"),
    "simple1": ("simple1-56fcec49.zip", ("", "osf_work"), ".mp4", "world_timestamps.csv"),
    "simple2": ("simple2-6ca28606.zip", ("", "osf_work"), ".mp4", "world_timestamps.csv"),
}
NATIVE = ("simple", "audiovisual", "PLR")
CLOUD = ("simple1", "simple2")


def sample_dir() -> Path | None:
    value = os.environ.get("GAZEWAKE_SAMPLE_ZIP_DIR")
    return Path(value) if value and Path(value).is_dir() else None


def find_sample(key: str) -> Path | None:
    """The public sample zip `key` (a key of SAMPLE_NAMES) below GAZEWAKE_SAMPLE_ZIP_DIR, or None (the test that needs it is skipped)."""
    base = sample_dir()
    if base is None:
        return None
    zip_name, subs, _v, _t = SAMPLE_NAMES[key]
    for sub in subs:
        candidate = base / sub / zip_name
        if candidate.is_file():
            return candidate
    return None


def stored_member_of(zip_path, member: str):
    """Where the bytes of a stored member of `zip_path` lie (the same finder as the program uses)."""
    from gazewake import zipmember
    return zipmember.locate_stored(str(zip_path), member)


@dataclass
class SampleStream:
    key: str
    zip_path: str                       # the re-packed scratch zip (the video stored)
    member: object                      # zipmember.StoredMember
    table: list                         # picture times in ms from the first one (floats)
    width: int = 0
    height: int = 0
    oracle: object = None
    rec: object = None
    n: int = 0
    name: str = ""
    notes: list = field(default_factory=list)


def read_timestamps_csv(raw: bytes) -> list[float]:
    """The picture times of a cloud-style export's world_timestamps.csv (the last column is the time in ns) in ms from the first one."""
    rows = raw.decode("utf-8-sig").strip().splitlines()[1:]
    ns = [int(r.rsplit(",", 1)[1]) for r in rows if r.strip()]
    return [(t - ns[0]) / 1e6 for t in ns]


def read_time_file(raw: bytes) -> list[float]:
    """The picture times of a native recording's .time file (int64 little-endian nanoseconds) in ms from the first one."""
    n = len(raw) // 8
    ns = struct.unpack(f"<{n}q", raw[:n * 8])
    return [(t - ns[0]) / 1e6 for t in ns]


def sample_stream(zip_path, folder: Path, key: str) -> SampleStream:
    """Re-pack the scene video of the public sample `zip_path` into `folder`: a new zip in which the video is STORED (the player reads stored members only), and the
    frame table from the camera's .time file. The sample itself is only read. (All three native samples are under 45 s long, so none is cut.)"""
    _zip_name, _subs, vname, tname = SAMPLE_NAMES[key]
    out = Path(folder) / f"sample_{key}.zip"
    with zipfile.ZipFile(zip_path) as zin:
        names = zin.namelist()
        video_name = next((n for n in names if n.endswith(vname)), None)
        time_name = next((n for n in names if n.endswith(tname)), None)
        if video_name is None or time_name is None:
            raise ValueError(f"{vname} or {tname} is not in {Path(zip_path).name}")
        video = zin.read(video_name)
        raw = zin.read(time_name)
        table = read_timestamps_csv(raw) if time_name.endswith(".csv") else read_time_file(raw)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zout:
        zout.writestr("scene.mp4", video)
    member = stored_member_of(out, "scene.mp4")
    s = SampleStream(key=key, zip_path=str(out), member=member, table=table, n=len(table), name=out.stem)
    s.rec = SimpleNamespace(video=member, frame_ms=table)
    return s
