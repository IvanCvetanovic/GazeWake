"""Made-up test videos for the Qt spike: a moving coloured square over a gradient, with the frame number written as sixteen black / white blocks.

Nothing real is in them. They are encoded with PyAV (libx264) with the frame times (pts) that the caller gives, so a clip can have a variable frame rate,
key frames at a chosen distance and, if wanted, B-frames (pictures that are stored out of order). The container is a classic MP4 with the index in front
(`faststart`), like the scene video of an export. The bytes of a picture depend only on its number, so two runs make the same pixels.

    make_clip(path, pts_ms, width=1600, height=1200, gop=100, b_frames=2, bitrate=8_000_000)
    picture_number(plane_bytes, stride, width)      # reads the frame number back from a decoded picture: ground truth that does not depend on the decoder's order
"""
from __future__ import annotations

import os
import random
from fractions import Fraction

import av

TIME_BASE_DEN = 30000                       # ticks per second of the video track (the made-up and the real clips use 1/30000 or similar)


def _gradient(width: int, height: int) -> bytearray:
    """A smooth background (red grows downwards, green to the right, blue to the left) as packed RGB."""
    ramp = bytes((x * 255) // max(1, width - 1) for x in range(width))
    back = ramp[::-1]
    buf = bytearray(width * height * 3)
    for y in range(height):
        row = bytearray(width * 3)
        row[0::3] = bytes([(y * 255) // max(1, height - 1)]) * width
        row[1::3] = ramp
        row[2::3] = back
        buf[y * width * 3:(y + 1) * width * 3] = row
    return buf


NOISE_ROLL = 120                              # rows a noise texture is longer than the band that is cut out of it (the scroll goes round after 40 pictures)
_NOISE: dict = {}


def _noise_texture(width: int, rows: int) -> bytes:
    key = (width, rows)
    if key not in _NOISE:
        _NOISE.clear()
        _NOISE[key] = random.Random(7).randbytes(width * 3 * (rows + NOISE_ROLL))
    return _NOISE[key]


def picture(background: bytearray, width: int, height: int, number: int, noise_rows: int = 0) -> bytearray:
    """One picture: the background, a square at a place that depends on `number`, and the 16 bits of `number` as blocks in the top left corner.
    `noise_rows` rows of a fixed seeded noise texture, scrolled a few pixels in every picture, lie across the middle: the pictures stay related (so the
    encoder keeps its key frame distance) but the clip needs a bit rate like a real camera's."""
    buf = bytearray(background)
    if noise_rows:
        rows = min(noise_rows, height // 2)
        texture = _noise_texture(width, rows)
        shift = (number * 3) % NOISE_ROLL
        buf[(height // 2) * width * 3:(height // 2 + rows) * width * 3] = texture[shift * width * 3:(shift + rows) * width * 3]
    side = max(16, min(width, height) // 8)
    x = (number * 7) % max(1, width - side)
    y = (number * 5) % max(1, height - side)
    row = bytes(((number * 37) % 256, (number * 91) % 256, (number * 53) % 256)) * side
    for r in range(side):
        off = ((y + r) * width + x) * 3
        buf[off:off + side * 3] = row
    block = max(4, min(width // 40, 32))
    for bit in range(16):
        shade = b"\xff\xff\xff" if (number >> bit) & 1 else b"\x00\x00\x00"
        line = shade * block
        for r in range(block):
            off = (r * width + bit * block) * 3
            buf[off:off + block * 3] = line
    return buf


def _rgb_frame(packed: bytearray, width: int, height: int) -> "av.VideoFrame":
    """A PyAV rgb24 frame holding the packed pixels (the rows of a frame may be padded: the plane's line size says by how much)."""
    frame = av.VideoFrame(width, height, "rgb24")
    plane = frame.planes[0]
    row, stride = width * 3, plane.line_size
    if stride == row:
        plane.update(bytes(packed))
    else:
        padded = bytearray(stride * height)
        for y in range(height):
            padded[y * stride:y * stride + row] = packed[y * row:(y + 1) * row]
        plane.update(bytes(padded))
    return frame


def picture_number(pixels, stride: int, width: int) -> int:
    """The number that `picture` wrote into the top left corner (16 blocks, white = 1): read from the RGB bytes of a decoded picture (`stride` bytes per row)."""
    block = max(4, min(width // 40, 32))
    number = 0
    for bit in range(16):
        offset = (block // 2) * stride + (bit * block + block // 2) * 3
        if pixels[offset] + pixels[offset + 1] + pixels[offset + 2] > 384:
            number |= 1 << bit
    return number


def make_clip(path, pts_ms, *, width: int = 1600, height: int = 1200, gop: int = 100, b_frames: int = 0, bitrate: int = 8_000_000,
              preset: str = "veryfast", noise_rows: int = 0, time_base_den: int = TIME_BASE_DEN) -> dict:
    """Write the clip. `pts_ms`: the presentation time of every picture in milliseconds (strictly increasing, first 0). `time_base_den`: ticks per second of the
    video track (30000 by default; a real camera may use 90000 or 1000000). Returns what was written."""
    pts_ms = [float(t) for t in pts_ms]
    ticks = [round(t * time_base_den / 1000.0) for t in pts_ms]
    if not ticks or any(b <= a for a, b in zip(ticks, ticks[1:])):
        raise ValueError("the frame times must be increasing and at least one tick apart")
    background = _gradient(width, height)
    time_base = Fraction(1, time_base_den)
    with av.open(str(path), "w", options={"movflags": "faststart"}) as out:
        stream = out.add_stream("libx264", rate=30)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        stream.time_base = time_base
        ctx = stream.codec_context
        ctx.time_base = time_base
        ctx.gop_size = gop
        ctx.bit_rate = bitrate
        ctx.options = {"preset": preset, "bf": str(b_frames), "keyint": str(gop), "min-keyint": str(gop), "sc_threshold": "0"}
        for number, tick in enumerate(ticks):
            frame = _rgb_frame(picture(background, width, height, number, noise_rows), width, height).reformat(format="yuv420p")
            frame.pts, frame.time_base = tick, time_base
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    return {"path": str(path), "frames": len(ticks), "width": width, "height": height, "gop": gop, "b_frames": b_frames, "bytes": os.path.getsize(path),
            "pts_ms": pts_ms}


def irregular_times(n: int, seed: int = 1, mean_ms: float = 1000.0 / 29.2, time_base_den: int = TIME_BASE_DEN) -> list[float]:
    """n strictly increasing frame times that wander around a mean spacing (like a phone camera: not exactly constant)."""
    rnd = random.Random(seed)
    t, out = 0.0, []
    for _ in range(n):
        out.append(round(t * time_base_den / 1000.0) * 1000.0 / time_base_den)        # on the tick grid of the video track
        t += mean_ms * rnd.uniform(0.6, 1.5)
    return out
