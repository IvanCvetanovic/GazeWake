"""Measurements for the Qt Multimedia player (gazewake_qt/qt_player.py), against PyAV as the oracle. PyAV is used ONLY here (the oracle and the clip maker); the player does not need it.

    python -B -X utf8 gazewake_qt/qt_bench.py make-clips --dir <folder> [names...]
    python -B -X utf8 gazewake_qt/qt_bench.py run --dir <folder> --out-dir <folder> [--decode default|hw|sw] [--sections ...] [--streams ...] [--quick]

Run it with the Python of the virtual environment that holds PySide6 and PyAV (requirements-qt.txt). Only made-up clips are made and used; every path comes from
the command line, nothing in the repository is written. Qt reads the choice between hardware and software decoding ONCE per process, so `--decode` is applied
before the first player and one run measures one mode. What is measured, by section (JSON file `qt_<decode>_<section>_<stream>.json` in --out-dir):

  accuracy   (a) seeks to frame numbers, seeks to times (first, last, out of range, around key frames), step +1 / -1 chains and steps across key frames; every
             picture that is delivered is checked three ways against the sequential-decode oracle: the picture number written in the picture, the nearest oracle frame
             (on a grid of sample points), and the pixel difference. A byte-for-byte hash is compared for a sample of frames (Qt converts YUV to RGB by its own path).
  latency    (b) cold seek by distance from the key frame, step +1, the first step back and the steps after it, with the cache and without
  playback   (c) 10 s at 0.25x, 1x, 2x: pictures delivered / due / skipped, the clock error against the video time, GUI loop gaps, CPU
  memory     (d) working set and private bytes every second over a 60 s loop
  stale      (e) the first picture after open and after every seek: what a plain setPosition lands on (open loop) against the closed loop
  scrub      (f) hundreds of requests in a second, a random mix of commands, the end of the file, and threads / handles / memory over open-use-close cycles
  audio      (g) a clip with an AAC track and a muted audio output: does it start, stay in sync, and stay exact
"""
from __future__ import annotations

import argparse
import bisect
import ctypes
import gc
import hashlib
import json
import math
import os
import platform
import random
import statistics
import sys
import time
from array import array
from fractions import Fraction
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import av  # noqa: E402  (the oracle and the clip maker only)

from gazewake_qt import data, makeclip, player  # noqa: E402
from gazewake_qt.bench import expected_index, free_ram_mb, memory, pct, summary, system_load_percent  # noqa: E402  (reused, not copied)

SEED = 20261122
CLIPS = {                                    # name: width, height, frames, key frame distance, B-frames, seed of the irregular frame times (None: constant 30/s), noise rows
    "c640_b2": dict(w=640, h=480, n=1200, gop=100, b=2, seed=3, noise=60),
    "c640_b0": dict(w=640, h=480, n=900, gop=100, b=0, seed=3, noise=60),
    "c640_cfr": dict(w=640, h=480, n=900, gop=100, b=2, seed=None, noise=60),
    "c640_gop1000": dict(w=640, h=480, n=1500, gop=1000, b=2, seed=5, noise=60),
    "c642_odd": dict(w=642, h=482, n=300, gop=50, b=2, seed=7, noise=40),
    "c1600_b2": dict(w=1600, h=1200, n=600, gop=100, b=2, seed=3, noise=150),
    "c640_aac": dict(w=640, h=480, n=450, gop=50, b=2, seed=9, noise=40, audio=True),
}


def log(*args) -> None:
    print(time.strftime("%H:%M:%S"), *args, flush=True)


# --------------------------------------------------------------------------------------------------------- clips
def make_audio_clip(path, pts_ms, *, width: int, height: int, gop: int, b_frames: int, noise_rows: int, seconds: float) -> None:
    """Like makeclip.make_clip, plus a mono AAC track (a quiet sine) that is as long as the video."""
    background = makeclip._gradient(width, height)
    den = makeclip.TIME_BASE_DEN
    ticks = [round(t * den / 1000.0) for t in pts_ms]
    tb = Fraction(1, den)
    rate = 48000
    with av.open(str(path), "w", options={"movflags": "faststart"}) as out:
        vs = out.add_stream("libx264", rate=30)
        vs.width, vs.height, vs.pix_fmt, vs.time_base = width, height, "yuv420p", tb
        ctx = vs.codec_context
        ctx.time_base, ctx.gop_size, ctx.bit_rate = tb, gop, 2_000_000
        ctx.options = {"preset": "veryfast", "bf": str(b_frames), "keyint": str(gop), "min-keyint": str(gop), "sc_threshold": "0"}
        aus = out.add_stream("aac", rate=rate, layout="mono")
        for number, tick in enumerate(ticks):
            frame = makeclip._rgb_frame(makeclip.picture(background, width, height, number, noise_rows), width, height).reformat(format="yuv420p")
            frame.pts, frame.time_base = tick, tb
            for packet in vs.encode(frame):
                out.mux(packet)
        total, pos = int(seconds * rate), 0
        while pos < total:
            n = min(1024, total - pos)
            pcm = array("h", (int(3000 * math.sin(2 * math.pi * 440.0 * (pos + k) / rate)) for k in range(n)))
            af = av.AudioFrame(format="s16", layout="mono", samples=n)
            af.sample_rate, af.pts, af.time_base = rate, pos, Fraction(1, rate)
            af.planes[0].update(pcm.tobytes().ljust(af.planes[0].buffer_size, b"\0"))
            for packet in aus.encode(af):
                out.mux(packet)
            pos += n
        for packet in vs.encode():
            out.mux(packet)
        for packet in aus.encode():
            out.mux(packet)


def make_clip_files(folder: Path, name: str, spec: dict | None = None) -> dict:
    """Make `name`.mp4 and a made-up export zip `name`.zip (the video stored, the frame table = the clip's frame times) in `folder`. `spec`: like a CLIPS entry."""
    import synthetic                                                   # the made-up export builder of the existing tests
    s = spec or CLIPS[name]
    pts = makeclip.irregular_times(s["n"], s["seed"]) if s["seed"] else [i * 1000.0 / 30 for i in range(s["n"])]
    pts = [t + s.get("first_pts_ms", 0.0) for t in pts]                  # a video track that starts later than 0 (the frame table below still starts at 0)
    t = time.perf_counter()
    mp4 = folder / f"{name}.mp4"
    if s.get("audio"):
        make_audio_clip(mp4, pts, width=s["w"], height=s["h"], gop=s["gop"], b_frames=s["b"], noise_rows=s["noise"], seconds=pts[-1] / 1000.0 + 0.5)
    else:
        makeclip.make_clip(mp4, pts, width=s["w"], height=s["h"], gop=s["gop"], b_frames=s["b"], noise_rows=s["noise"])
    zp = folder / f"{name}.zip"
    synthetic.build_export_zip(zp, video_bytes=mp4.read_bytes(), frame_times_ms=[t - s.get("first_pts_ms", 0.0) for t in pts], deflate=False)
    log(f"made {name}: {mp4.stat().st_size / 1e6:.1f} MB, {len(pts)} frames, {time.perf_counter() - t:.1f} s")
    return {"zip": str(zp), "mp4": str(mp4), "frames": len(pts)}


# --------------------------------------------------------------------------------------------------------- the oracle
def sample_grid(width: int, height: int) -> list[tuple[int, int]]:
    step = max(4, width // 80)
    return [(x, y) for y in range(step // 2, height, step) for x in range(step // 2, width, step)]


class Oracle:
    """One sequential decode of the clip with PyAV: for every frame the RGB values on a grid (to find which picture a delivered one is), the key frames, and for a
    sample of frames the whole picture (to compare pixels)."""

    def __init__(self, clip: "Clip", full_sample: set[int]):
        self.grid = sample_grid(clip.width, clip.height)
        self.sig: list[bytes] = []
        self.full: dict[int, bytes] = {}
        self.digest: dict[int, str] = {}
        self.keys: list[int] = []
        f = player.open_source(clip.rec.video)
        c = av.open(f, mode="r")
        vs = c.streams.video[0]
        vs.thread_type = "AUTO"
        tb = float(vs.time_base)
        self.max_pts_err = 0.0
        for i, fr in enumerate(c.decode(vs)):
            if fr.key_frame:
                self.keys.append(i)
            if i < clip.n:
                self.max_pts_err = max(self.max_pts_err, abs(fr.pts * tb * 1000.0 - clip.table[i]))
            rgb = fr.reformat(format="rgb24")
            plane = rgb.planes[0]
            view, stride = memoryview(plane), plane.line_size
            self.sig.append(bytes(b for x, y in self.grid for b in view[y * stride + x * 3:y * stride + x * 3 + 3]))
            if i in full_sample:
                w3 = rgb.width * 3
                packed = b"".join(view[y * stride:y * stride + w3] for y in range(rgb.height))
                self.full[i] = packed
                self.digest[i] = hashlib.sha1(packed).hexdigest()
        c.close()
        f.close()
        self.frames = len(self.sig)


class Clip:
    def __init__(self, folder: Path, name: str):
        self.name = name
        self.zip_path = folder / f"{name}.zip"
        self.rec = data.load(self.zip_path)
        self.table = list(self.rec.frame_ms)
        self.n = len(self.table)
        self.width, self.height = self.rec.width, self.rec.height
        self.oracle: Oracle | None = None

    def build_oracle(self, rng: random.Random) -> Oracle:
        sample = set(rng.sample(range(self.n), min(30, self.n))) | {0, self.n - 1}
        self.oracle = Oracle(self, sample)
        return self.oracle


# --------------------------------------------------------------------------------------------------------- measuring a delivered picture
def packed_rgb888(image) -> tuple[bytes, int, int]:
    """(bytes without padding, width, height) of a QImage converted to RGB888."""
    from PySide6.QtGui import QImage
    im = image.convertToFormat(QImage.Format.Format_RGB888)
    bpl, w, h = im.bytesPerLine(), im.width(), im.height()
    raw = bytes(im.constBits())[:bpl * h]
    return (raw if bpl == w * 3 else b"".join(raw[y * bpl:y * bpl + w * 3] for y in range(h))), w, h


def check_picture(clip: Clip, image, expected: int, full: bool = False) -> dict:
    """Is `image` the picture `expected`? (number written in the picture, nearest oracle frame, pixel difference, optionally the byte hash)"""
    from PySide6.QtGui import QImage
    im = image.convertToFormat(QImage.Format.Format_RGB888)
    bpl, w = im.bytesPerLine(), im.width()
    raw = memoryview(bytes(im.constBits())[:bpl * im.height()])
    number = makeclip.picture_number(raw, bpl, w)
    grid = clip.oracle.grid
    mine = bytes(b for x, y in grid for b in raw[y * bpl + x * 3:y * bpl + x * 3 + 3])
    sigs = clip.oracle.sig

    def dist(j: int) -> float:
        ref = sigs[j]
        return sum(abs(a - b) for a, b in zip(mine[::7], ref[::7])) / len(mine[::7])
    d0 = dist(expected)
    rivals = [j for j in (expected - 2, expected - 1, expected + 1, expected + 2) if 0 <= j < clip.n]
    nearest_ok = all(d0 < dist(j) for j in rivals)
    out = {"number": number, "number_ok": number == expected, "mad": d0, "nearest_ok": nearest_ok}
    if full and expected in clip.oracle.full:
        packed = b"".join(raw[y * bpl:y * bpl + w * 3] for y in range(im.height()))
        ref = clip.oracle.full[expected]
        out["hash_equal"] = hashlib.sha1(packed).hexdigest() == clip.oracle.digest[expected]
        out["max_channel_diff"] = max(abs(a - b) for a, b in zip(packed, ref))
        out["mean_channel_diff"] = sum(abs(a - b) for a, b in zip(packed[::3], ref[::3])) / len(ref[::3])
    return out


# --------------------------------------------------------------------------------------------------------- the driver
def process_counts() -> dict:
    """Threads and handles of this process (Windows)."""
    if os.name != "nt":
        return {}
    from ctypes import wintypes

    class ThreadEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
                    ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG), ("dwFlags", wintypes.DWORD)]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Thread32First.argtypes = k32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    snap = k32.CreateToolhelp32Snapshot(0x4, 0)
    pid, threads = os.getpid(), 0
    entry = ThreadEntry()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Thread32First(snap, ctypes.byref(entry))
    while ok:
        threads += entry.th32OwnerProcessID == pid
        ok = k32.Thread32Next(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    handles = wintypes.DWORD()
    k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(handles))
    return {"threads": threads, "handles": handles.value}


class Driver:
    """A QtMultimediaPlayer with an event loop that waits on conditions (never on fixed sleeps) and records what it emits."""

    def __init__(self, clip: Clip, **options):
        from PySide6.QtGui import QGuiApplication
        from gazewake_qt.qt_player import QtMultimediaPlayer
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.clip = clip
        t = time.perf_counter()
        self.pl = QtMultimediaPlayer.from_recording(clip.rec, **options)
        self.frames: list[tuple] = []                 # (index, image, time_ms, perf_counter)
        self.errors: list[str] = []
        self.settled = 0
        self.finished = 0
        self.keep_images = True                       # False for long runs: the harness itself must not hold on to every picture (7.7 MB each at 1600 x 1200)
        self.playing_events: list[bool] = []
        self.pl.frameReady.connect(lambda i, img, ms: self.frames.append((i, img if self.keep_images else None, ms, time.perf_counter())))
        self.pl.errorOccurred.connect(self.errors.append)
        self.pl.settled.connect(lambda i: self._settled())
        self.pl.finished.connect(lambda: self._finished())
        self.pl.playingChanged.connect(self.playing_events.append)
        self.wait(lambda: self.pl.ready, 20000)
        self.open_ms = (time.perf_counter() - t) * 1000.0

    def _settled(self) -> None:
        self.settled += 1

    def _finished(self) -> None:
        self.finished += 1

    def wait(self, pred, timeout_ms: float = 10000.0) -> bool:
        from PySide6.QtCore import QEventLoop, QTimer
        if pred():
            return True
        loop, timer, t0 = QEventLoop(), QTimer(), time.perf_counter()
        timer.setInterval(1)

        def check():
            if pred() or (time.perf_counter() - t0) * 1000.0 > timeout_ms:
                loop.quit()
        timer.timeout.connect(check)
        timer.start()
        loop.exec()
        timer.stop()
        return bool(pred())

    def run(self, fn, *args, timeout_ms: float = 20000.0) -> tuple[list, float, bool]:
        """Call a command and wait until the player is settled. Returns (the pictures emitted meanwhile, milliseconds until the last of them, settled in time)."""
        before = self.settled
        self.frames.clear()
        t0 = time.perf_counter()
        fn(*args)
        ok = self.wait(lambda: self.settled > before, timeout_ms)
        done = self.frames[-1][3] if self.frames else time.perf_counter()
        return list(self.frames), (done - t0) * 1000.0, ok

    def close(self) -> None:
        """Close the player and run the event loop until Qt's objects are really deleted (close() itself only asks for the deletion)."""
        self.pl.close()
        self.wait(lambda: self.pl.isReleased, 20000)


# --------------------------------------------------------------------------------------------------------- (a) accuracy
def index_targets(n: int, keys, rng: random.Random, count: int) -> list[int]:
    special = {0, n - 1, 1, n - 2}
    for k in keys:
        special.update(i for i in (k - 2, k - 1, k, k + 1, k + 2) if 0 <= i < n)
    special = sorted(special)
    if len(special) > count // 2:
        special = rng.sample(special, count // 2) + [0, n - 1]
    targets = list(dict.fromkeys(special))
    while len(targets) < count:
        targets.append(rng.randrange(n))
    rng.shuffle(targets)
    return targets[:count]


def time_targets(table, keys, rng: random.Random, count: int) -> list[float]:
    n, end = len(table), table[-1]
    special = [0.0, -25.0, table[-1], table[-1] + 400.0, table[0] + 0.001, table[-1] - 0.001, -1e6, end + 1e6]
    for k in rng.sample(keys, min(len(keys), 14)):
        for d in (-16.0, -1.0, -0.001, 0.0, 0.001, 1.0, 16.0):
            special.append(table[k] + d)
    for i in rng.sample(range(n), min(n, 40)):
        special += [table[i], table[i] - 0.0005, table[i] + 0.0005]
    targets = special[:count // 2 + 60]
    while len(targets) < count:
        targets.append(rng.uniform(-30.0, end + 60.0))
    rng.shuffle(targets)
    return targets[:count]


def accuracy(clip: Clip, quick: bool, **options) -> dict:
    rng = random.Random(SEED)
    d = Driver(clip, **options)
    keys, n = clip.oracle.keys, clip.n
    n_idx, n_time, chain = (60, 60, 60) if quick else (400, 400, 300)
    chain = min(chain, max(10, n // 3))                    # a chain must fit inside the clip (else the last steps would be clamped at an end)
    tally = {"checked": 0, "right": 0, "wrong": []}
    mads: list[float] = []
    full_stats = {"compared": 0, "hash_equal": 0, "max_channel_diff": 0, "mean_channel_diff_sum": 0.0}
    nearest_bad = [0]

    def record(kind: str, wanted: int, frames: list, settled: bool, extra=None) -> bool:
        tally["checked"] += 1
        ok = settled and len(frames) == 1 and frames[0][0] == wanted
        if ok:
            c = check_picture(clip, frames[0][1], wanted, full=True)
            mads.append(c["mad"])
            nearest_bad[0] += not c["nearest_ok"]
            ok = c["number_ok"] and c["nearest_ok"]
            if "hash_equal" in c:
                full_stats["compared"] += 1
                full_stats["hash_equal"] += c["hash_equal"]
                full_stats["max_channel_diff"] = max(full_stats["max_channel_diff"], c["max_channel_diff"])
                full_stats["mean_channel_diff_sum"] += c["mean_channel_diff"]
        tally["right"] += ok
        if not ok and len(tally["wrong"]) < 20:
            tally["wrong"].append({"kind": kind, "wanted": wanted, "got": [f[0] for f in frames], "settled": settled, "extra": extra})
        return ok

    out: dict = {"options": {k: str(v) for k, v in options.items()}, "frames": n, "key_frames": len(keys), "open_ms": round(d.open_ms, 1), "qt_pixel_format": d.pl.pixel_format}
    seq = index_targets(n, keys, rng, n_idx)
    ok0 = tally["right"]
    prev = 0
    dirs = {"forward": 0, "backward": 0}
    for i in seq:
        frames, ms, settled = d.run(d.pl.seekToFrame, i)
        record("seek_to_frame", i, frames, settled)
        dirs["forward" if i > prev else "backward"] += i != prev
        prev = i
    out["seek_to_frame"] = {"count": len(seq), "correct": tally["right"] - ok0, "directions": dirs, "first_hit": 0 in seq, "last_hit": (n - 1) in seq,
                            "key_neighbours": sum(1 for i in seq if any(abs(i - k) <= 2 for k in keys))}
    times = time_targets(clip.table, keys, rng, n_time)
    ok0 = tally["right"]
    for ms_target in times:
        want = expected_index(clip.table, ms_target)
        frames, ms, settled = d.run(d.pl.seekToTime, ms_target)
        record("seek_to_time", want, frames, settled, extra=ms_target)
    out["seek_to_time"] = {"count": len(times), "correct": tally["right"] - ok0, "before_start": sum(1 for t in times if t < clip.table[0]),
                           "after_end": sum(1 for t in times if t > clip.table[-1]), "exactly_on_a_frame_time": sum(1 for t in times if t in clip.table)}
    # steps: chains of +1 and -1, and steps across key frames
    chains = {}
    ok0 = tally["right"]
    start = max(0, min(n - chain - 2, (keys[len(keys) // 2] - 30) if keys else 0))
    for name, step, begin in (("step_plus_1", 1, start), ("step_minus_1", -1, min(n - 1, start + chain))):
        d.run(d.pl.seekToFrame, begin)
        prev, good, crossed = begin, 0, 0
        for _ in range(chain):
            want = prev + step
            frames, ms, settled = d.run(d.pl.step, step)
            good += record(name, want, frames, settled)
            crossed += any((prev < k <= want) or (want < k <= prev) for k in keys)
            prev = want
        chains[name] = {"steps": chain, "correct": good, "from": begin, "key_frame_boundaries_crossed": crossed}
    cross_ok = cross_total = 0
    for k in rng.sample(keys, min(len(keys), 4 if quick else 24)):
        for step in (1, -1):
            lo, hi = max(0, k - 3), min(n - 1, k + 3)
            begin = lo if step > 0 else hi
            d.run(d.pl.seekToFrame, begin)
            cur = begin
            while lo <= cur + step <= hi:
                frames, ms, settled = d.run(d.pl.step, step)
                cur += step
                cross_ok += record("step_across_key", cur, frames, settled)
                cross_total += 1
    chains["steps_across_key_frames"] = {"steps": cross_total, "correct": cross_ok}
    out["step_chains"] = chains
    out["total_checked"] = tally["checked"]
    out["total_correct"] = tally["right"]
    out["wrong"] = tally["wrong"]
    out["errors"] = d.errors[:5]
    out["picture_difference_vs_oracle"] = {"grid_points": len(clip.oracle.grid), "mean_abs_diff_per_channel_on_grid": summary(mads, 3), "nearest_oracle_frame_not_expected": nearest_bad[0]}
    out["byte_hash_vs_oracle"] = {"compared": full_stats["compared"], "identical": full_stats["hash_equal"], "max_channel_difference": full_stats["max_channel_diff"],
                                  "mean_channel_difference": round(full_stats["mean_channel_diff_sum"] / max(1, full_stats["compared"]), 3)}
    st = d.pl.stats
    out["stats"] = {k: (v if k not in ("landed", "seek_ms") else None) for k, v in st.__dict__.items() if k != "seek_ms"}
    out["landing_relative_to_aim"] = {str(k): v for k, v in sorted(st.landed.items())}
    out["seek_ms_by_player"] = summary(st.seek_ms)
    out["image_format"] = str(frames[0][1].format()) if frames else None
    d.close()
    return out


# --------------------------------------------------------------------------------------------------------- (b) latency
def latency(clip: Clip, quick: bool, **options) -> dict:
    rng = random.Random(SEED + 1)
    keys, n = clip.oracle.keys, clip.n
    reps = 40 if quick else 150

    def bucket(i: int) -> str:
        dist = i - max(k for k in keys if k <= i)
        return "0" if dist == 0 else "1-10" if dist <= 10 else "11-50" if dist <= 50 else "51+"
    out: dict = {"options": {k: str(v) for k, v in options.items()}}
    d = Driver(clip, **options)
    out["qt_pixel_format"] = d.pl.pixel_format
    cold = {"forward": [], "backward": []}
    by_key: dict[str, list] = {}
    by_jump = {"forward": {}, "backward": {}}
    for direction in ("forward", "backward"):
        for _ in range(reps):
            here = rng.randrange(n)
            d.run(d.pl.seekToFrame, here)
            jump = rng.choice([3, 10, 30, 90, 300, 1000])
            target = here + jump if direction == "forward" else here - jump
            if not 0 <= target < n:
                target = here - jump if direction == "forward" else here + jump
                if not 0 <= target < n:
                    continue
            d.pl.cache.clear()
            frames, ms, ok = d.run(d.pl.seekToFrame, target)
            if ok and frames and frames[0][0] == target:
                cold[direction].append(ms)
                by_key.setdefault(bucket(target), []).append(ms)
                by_jump[direction].setdefault(f"jump_{jump}", []).append(ms)
    out["cold_seek_forward"], out["cold_seek_backward"] = summary(cold["forward"]), summary(cold["backward"])
    out["cold_seek_by_distance_from_key_frame"] = {b: summary(v) for b, v in sorted(by_key.items())}
    out["cold_seek_forward_by_jump"] = {k: summary(v) for k, v in by_jump["forward"].items()}
    out["cold_seek_backward_by_jump"] = {k: summary(v) for k, v in by_jump["backward"].items()}
    fwd_all, fwd_miss, back_all, back_miss, back_first_miss, runs_hits = [], [], [], [], [], []
    for _ in range(reps // 2):
        here = rng.randrange(60, n - 60)
        d.run(d.pl.seekToFrame, here)
        d.pl.cache.clear()
        d.run(d.pl.seekToFrame, here)                     # the cache holds this one picture (and the few kept around it) only
        for _ in range(30):
            frames, ms, ok = d.run(d.pl.step, 1)
            if ok and frames:
                fwd_all.append(ms)
                if ms >= 2.0:
                    fwd_miss.append(ms)
    for _ in range(reps // 2):
        here = rng.randrange(60, n - 1)
        d.run(d.pl.seekToFrame, here)
        d.pl.cache.clear()
        d.run(d.pl.seekToFrame, here)
        hits_in_row, first = 0, True
        for _ in range(40):
            frames, ms, ok = d.run(d.pl.step, -1)
            if not (ok and frames):
                continue
            back_all.append(ms)
            if ms >= 2.0:
                back_miss.append(ms)
                if first:
                    back_first_miss.append(ms)
                    first = False
                runs_hits.append(hits_in_row)
                hits_in_row = 0
            else:
                hits_in_row += 1
    out["step_plus_1_all"] = summary(fwd_all)
    out["step_plus_1_only_the_ones_that_were_not_cache_hits"] = {**summary(fwd_miss), "share_percent": round(100.0 * len(fwd_miss) / max(1, len(fwd_all)), 1)}
    out["step_minus_1_all_40_in_a_row"] = summary(back_all)
    out["step_minus_1_only_the_ones_that_were_not_cache_hits"] = {**summary(back_miss), "share_percent": round(100.0 * len(back_miss) / max(1, len(back_all)), 1)}
    out["step_minus_1_first_one_that_was_not_a_cache_hit"] = summary(back_first_miss)
    out["step_minus_1_cache_hits_between_two_misses"] = summary(runs_hits)
    st = d.pl.stats
    out["stats"] = {k: v for k, v in st.__dict__.items() if k not in ("landed", "seek_ms")}
    out["cache"] = {"frame_bytes": d.pl.frame_bytes, "budget_mb": round(d.pl.cache.budget / 2**20), "frames_held_at_end": len(d.pl.cache),
                    "frames_per_budget": d.pl.cache.budget // max(1, d.pl.frame_bytes)}
    d.close()
    return out


# --------------------------------------------------------------------------------------------------------- (c) playback, (d) memory
def playback(clip: Clip, speed: float, seconds: float, start_frame: int = 0, loop: bool = False, sample_memory: bool = False, **options) -> dict:
    from PySide6.QtCore import QEventLoop, Qt, QTimer
    d = Driver(clip, loop=loop, **options)
    d.keep_images = False
    d.run(d.pl.seekToFrame, start_frame)
    d.pl.setSpeed(speed)
    mp, table = d.pl.media_player, clip.table
    rows: list[tuple] = []
    gaps: list[float] = []
    samples: list[dict] = []
    last_tick = [time.perf_counter()]
    d.pl.frameReady.connect(lambda i, img, ms: rows.append((i, time.perf_counter(), ms)))
    beat = QTimer()
    beat.setTimerType(Qt.TimerType.PreciseTimer)                  # a coarse timer fires at the Windows tick (15.6 ms) and could not show a stall shorter than that
    beat.setInterval(5)

    def tick():
        now = time.perf_counter()
        gaps.append((now - last_tick[0]) * 1000.0)
        last_tick[0] = now
    beat.timeout.connect(tick)
    sampler = QTimer()
    sampler.setInterval(1000)
    sampler.timeout.connect(lambda: samples.append({"t": len(samples) + 1, **memory()}))
    gc.collect()
    mem0 = memory()
    cpu0, wall0 = time.process_time(), time.perf_counter()
    stats0 = dict(d.pl.stats.__dict__)
    loop_ = QEventLoop()
    beat.start()
    if sample_memory:
        sampler.start()
    d.pl.play()
    QTimer.singleShot(int(seconds * 1000), loop_.quit)
    loop_.exec()
    wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
    n_rows = len(rows)
    beat.stop()
    sampler.stop()
    d.pl.pause()
    d.wait(lambda: d.pl.isSettled, 5000)
    mem1 = memory()
    idx = [r[0] for r in rows[:n_rows]]
    skipped = sum(max(0, b - a - 1) for a, b in zip(idx, idx[1:]) if b > a)
    wraps = sum(1 for a, b in zip(idx, idx[1:]) if b < a)
    out = {"speed": speed, "loop": loop, "options": {k: str(v) for k, v in options.items()}, "wall_seconds": round(wall, 2), "pictures_emitted": n_rows,
           "pictures_per_wall_second": round(n_rows / wall, 1), "pictures_skipped_between_emitted": skipped, "wraps_of_the_loop": wraps,
           "dropped_because_gui_was_behind": d.pl.stats.dropped - stats0["dropped"], "first_index": idx[0] if idx else None, "last_index": idx[-1] if idx else None,
           "indices_increasing_between_wraps": all(b > a for a, b in zip(idx, idx[1:]) if b >= a), "cpu_percent_of_one_core": round(cpu / wall * 100, 1),
           "gui_loop_gap_5ms_heartbeat_ms": summary(gaps), "errors": d.errors[:3]}
    if not loop and rows:
        t_first, ft_first = rows[0][1], rows[0][2]
        err = [((r[1] - t_first) * speed * 1000.0) - (r[2] - ft_first) for r in rows[1:n_rows]]            # wall time since the first picture, scaled, against the video time
        out["clock_error_vs_video_time_ms"] = {**summary(err), "abs_max": round(max((abs(e) for e in err), default=0.0), 2)}
        xs, ys = [(r[1] - t_first) * 1000.0 for r in rows[:n_rows]], [r[2] - ft_first for r in rows[:n_rows]]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        den = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0
        resid = [y - (my + slope * (x - mx)) for x, y in zip(xs, ys)]
        out["clock_fit"] = {"video_ms_per_wall_ms": round(slope, 5), "expected": speed, "rate_error_percent": round((slope / speed - 1.0) * 100.0, 3),
                            "residual_ms": {**summary(resid), "abs_max": round(max(abs(e) for e in resid), 2)}}
        media_advanced = (rows[n_rows - 1][2] - ft_first)
        wall_between = (rows[n_rows - 1][1] - t_first) * speed * 1000.0
        out["media_ms_advanced_vs_wall_ms_x_speed"] = {"media": round(media_advanced, 1), "wall_x_speed": round(wall_between, 1), "ratio": round(media_advanced / wall_between, 4) if wall_between else None}
        due = table_index_at(table, rows[n_rows - 1][2]) - table_index_at(table, ft_first)
        out["pictures_due_by_the_table_between_first_and_last_emitted"] = due
    if sample_memory and samples:
        steady = [s for s in samples if s["t"] > 15]
        key = "private_mb" if steady and steady[0].get("private_mb") is not None else "working_set_mb"
        xs, ys = [s["t"] for s in steady], [s[key] for s in steady]
        slope = None
        if len(steady) > 3:
            mx, my = statistics.fmean(xs), statistics.fmean(ys)
            den = sum((x - mx) ** 2 for x in xs)
            slope = round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den * 60, 2) if den else 0.0
        out["memory"] = {"before_open_mb": mem0, "after_run": mem1, "peak_working_set_mb": max(s["working_set_mb"] for s in samples),
                         "peak_private_mb": max((s.get("private_mb") or 0) for s in samples), "steady_slope_mb_per_min_after_15s": slope, "metric": key,
                         "samples_every_5s": [{k: v for k, v in s.items() if k in ("t", "working_set_mb", "private_mb")} for s in samples[::5]],
                         "loops_completed": wraps}
    d.close()
    return out


def table_index_at(table, ms: float) -> int:
    i = bisect.bisect_right(table, ms + 1e-6) - 1
    return 0 if i < 0 else min(i, len(table) - 1)


# --------------------------------------------------------------------------------------------------------- (e) the first picture after open and after a seek
def stale_pictures(clip: Clip, quick: bool, **options) -> dict:
    """What a plain QMediaPlayer.setPosition lands on, picture by picture (the player with exact=False emits that landing unchanged), against the closed loop."""
    rng = random.Random(SEED + 3)
    count = 80 if quick else 400
    out: dict = {"options": {k: str(v) for k, v in options.items()}}
    first = []
    for _ in range(3 if quick else 8):
        d = Driver(clip, **options)
        first.append(d.run(d.pl.seekToFrame, 0)[0][0][0] if d.frames else None)
        d.close()
    out["first_picture_after_open_is_frame_0"] = {"opens": len(first), "frame_0": sum(1 for f in first if f == 0)}
    d = Driver(clip, exact=False, **options)
    off = {}
    wrong = 0
    n = clip.n
    for _ in range(count):
        t = rng.randrange(n)
        frames, ms, ok = d.run(d.pl.seekToFrame, t)
        got = frames[0][0] if frames else None
        rel = None if got is None else got - t
        off[str(rel)] = off.get(str(rel), 0) + 1
        wrong += got != t
    out["open_loop_plain_setPosition_seeks"] = {"count": count, "landed_on_another_picture": wrong, "percent": round(100.0 * wrong / count, 1), "landing_minus_wanted": dict(sorted(off.items()))}
    d.close()
    d = Driver(clip, **options)
    wrong = 0
    for _ in range(count):
        t = rng.randrange(n)
        frames, ms, ok = d.run(d.pl.seekToFrame, t)
        wrong += not (ok and len(frames) == 1 and frames[0][0] == t)
    st = d.pl.stats
    out["closed_loop_seeks"] = {"count": count, "wrong": wrong, "seeks_issued": st.seeks, "repeated_seeks": st.retries, "nudges": st.nudges,
                                "landing_relative_to_aim": {str(k): v for k, v in sorted(st.landed.items())}, "late_landings": st.late_landings,
                                "stale_pictures_ignored": st.stale}
    d.close()
    return out


# --------------------------------------------------------------------------------------------------------- (f) scrubbing, end of file, leaks
def scrub(clip: Clip, quick: bool, **options) -> dict:
    from PySide6.QtCore import QEventLoop, QTimer
    rng = random.Random(SEED + 4)
    out: dict = {"options": {k: str(v) for k, v in options.items()}}
    d = Driver(clip, **options)
    n = clip.n
    bad = [0]
    labelled = [0]

    def judge(i, img, ms):
        labelled[0] += 1
        if not check_picture(clip, img, i)["number_ok"]:
            bad[0] += 1
    d.pl.frameReady.connect(judge)
    # (1) a burst of 300 requests with no event processing in between, then a full second of requests with the event loop turned between each
    from PySide6.QtCore import QCoreApplication
    burst = [rng.randrange(n) for _ in range(300)]
    d.frames.clear()
    s0 = d.settled
    t_burst = time.perf_counter()
    for t in burst:
        d.pl.seekToFrame(t)
    burst_ms = (time.perf_counter() - t_burst) * 1000.0
    d.wait(lambda: d.settled > s0 and d.pl.shown == burst[-1], 30000)
    out["burst_of_300_requests_without_the_event_loop"] = {"requests": len(burst), "milliseconds_to_issue_them": round(burst_ms, 1), "pictures_emitted": len(d.frames), "last_request": burst[-1],
                                                           "shown_after_settling": d.pl.shown, "last_request_won": d.pl.shown == burst[-1], "emitted_pictures_with_wrong_number": bad[0],
                                                           "seeks_sent_to_qt": d.pl.stats.seeks, "errors": d.errors[:3]}
    bad[0] = 0
    targets: list[int] = []
    d.frames.clear()
    s0, seeks0 = d.settled, d.pl.stats.seeks
    t_end = time.perf_counter() + 1.0
    while time.perf_counter() < t_end:
        t = rng.randrange(n)
        targets.append(t)
        d.pl.seekToFrame(t)
        QCoreApplication.processEvents()
    d.wait(lambda: d.settled > s0 and d.pl.shown == targets[-1], 30000)
    last = targets[-1]
    out["scrub_one_second"] = {"requests_issued": len(targets), "pictures_emitted": len(d.frames), "last_request": last, "shown_after_settling": d.pl.shown,
                               "last_request_won": d.pl.shown == last, "emitted_pictures_with_wrong_number": bad[0], "emitted_indices_all_requested": all(f[0] in set(targets) for f in d.frames),
                               "errors": d.errors[:3], "seeks_sent_to_qt": d.pl.stats.seeks - seeks0}
    bad[0] = 0
    # (2) a random mix of commands with small random gaps, then settle and check the last request
    d.pl.pause()
    ops = 150 if quick else 600
    count = {"seek": 0, "step": 0, "play": 0, "pause": 0, "speed": 0}
    deadline = [0]
    loop2, timer2 = QEventLoop(), QTimer()
    timer2.setInterval(2)
    done = [0]

    def mix():
        if done[0] >= ops:
            loop2.quit()
            return
        done[0] += 1
        r = rng.random()
        if r < 0.45:
            d.pl.seekToFrame(rng.randrange(n)); count["seek"] += 1
        elif r < 0.7:
            d.pl.step(rng.choice([-1, 1, -3, 5])); count["step"] += 1
        elif r < 0.8:
            d.pl.play(); count["play"] += 1
        elif r < 0.9:
            d.pl.pause(); count["pause"] += 1
        else:
            d.pl.setSpeed(rng.choice([0.25, 1.0, 2.0])); count["speed"] += 1
    timer2.timeout.connect(mix)
    timer2.start()
    loop2.exec()
    timer2.stop()
    d.pl.pause()
    final = rng.randrange(n)
    s0 = d.settled
    d.pl.seekToFrame(final)
    ok = d.wait(lambda: d.settled > s0 and d.pl.shown == final, 30000)
    out["random_command_mix"] = {"commands": dict(count), "settled": ok, "shown_is_last_request": d.pl.shown == final, "emitted_pictures_with_wrong_number": bad[0],
                                 "pictures_checked_by_number": labelled[0], "errors": d.errors[:3], "stats": {k: v for k, v in d.pl.stats.__dict__.items() if k not in ("landed", "seek_ms")}}
    # (3) the end of the file
    bad[0] = 0
    d.run(d.pl.seekToFrame, n - 6)
    d.frames.clear()
    f0 = d.finished
    d.pl.setSpeed(2.0)
    d.pl.play()
    d.wait(lambda: d.finished > f0, 20000)
    d.wait(lambda: d.pl.isSettled, 5000)
    idx = [f[0] for f in d.frames]
    eof = {"last_picture_shown": d.pl.shown == n - 1, "finished_signals": d.finished - f0, "indices_after_seek_to_n_minus_6": idx, "playing_events": list(d.playing_events[-3:]),
           "playing_flag_after": d.pl.playing}
    d.frames.clear()
    d.pl.play()                                                           # at the end: plays from the start again
    d.wait(lambda: len(d.frames) >= 5, 10000)
    d.pl.pause()
    d.wait(lambda: d.pl.isSettled, 5000)
    eof["after_play_at_the_end_first_indices"] = [f[0] for f in d.frames][:5]
    s0 = d.settled
    d.pl.seekToFrame(n - 1)
    d.wait(lambda: d.settled > s0, 10000)
    eof["seek_to_last_picture_after_end_ok"] = d.pl.shown == n - 1
    eof["emitted_pictures_with_wrong_number"] = bad[0]
    out["end_of_file"] = eof
    d.close()
    # (4) open - use - close cycles: threads, handles, memory
    gc.collect()
    base = {**process_counts(), **memory()}
    cycles = 6 if quick else 25
    per = []
    for c in range(cycles):
        dd = Driver(clip, **options)
        dd.keep_images = False
        dd.run(dd.pl.seekToFrame, rng.randrange(n))
        dd.run(dd.pl.seekToFrame, rng.randrange(n))
        dd.pl.play()
        dd.wait(lambda: len(dd.frames) > 8, 5000)
        dd.close()
        gc.collect()
        if c in (0, cycles // 2, cycles - 1):
            per.append({"cycle": c + 1, **process_counts(), **memory()})
    out["open_use_close_cycles"] = {"cycles": cycles, "before": base, "after": per}
    return out


# --------------------------------------------------------------------------------------------------------- (g) audio
def audio_checks(clip: Clip, quick: bool, **options) -> dict:
    from PySide6.QtMultimedia import QMediaDevices
    out: dict = {"audio_output_devices_on_this_pc": len(QMediaDevices.audioOutputs()), "options": {k: str(v) for k, v in options.items()}}
    d = Driver(clip, audio="muted", **options)
    mp = d.pl.media_player
    out["has_audio_track"] = bool(mp.hasAudio())
    out["audio_tracks"] = len(mp.audioTracks())
    out["audio_output_muted"] = bool(d.pl.audio_output.isMuted()) if d.pl.audio_output else None
    d.close()
    out["playback_1x_muted_audio"] = playback(clip, 1.0, 4.0 if quick else 10.0, audio="muted", **options)
    out["accuracy_with_audio"] = accuracy(clip, True, audio="muted", **options)
    out["note"] = "No sound can be heard here; this shows the audio path starts and stays exact with an output that is muted."
    return out


SECTIONS = ("accuracy", "latency", "playback", "memory", "stale", "scrub", "audio")


def run_section(section: str, clip: Clip, quick: bool, **options) -> dict:
    if section == "accuracy":
        return {"default_cache": accuracy(clip, quick, **options), "tiny_cache": accuracy(clip, True, cache_bytes=1, **options)}
    if section == "latency":
        return {"default_cache": latency(clip, quick, **options), "tiny_cache": latency(clip, True, cache_bytes=1, **options)}
    if section == "playback":
        return {f"speed_{sp}": playback(clip, sp, 4.0 if quick else 10.0, **options) for sp in (0.25, 1.0, 2.0)}
    if section == "memory":
        return playback(clip, 2.0, 12.0 if quick else 60.0, loop=True, sample_memory=True, **options)
    if section == "stale":
        return stale_pictures(clip, quick, **options)
    if section == "scrub":
        return scrub(clip, quick, **options)
    if section == "audio":
        return audio_checks(clip, quick, **options)
    raise ValueError(section)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Measure the Qt Multimedia player against PyAV.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make-clips")
    mk.add_argument("--dir", required=True, type=Path)
    mk.add_argument("names", nargs="*", default=list(CLIPS))
    rn = sub.add_parser("run")
    rn.add_argument("--dir", required=True, type=Path, help="the folder of make-clips")
    rn.add_argument("--out-dir", required=True, type=Path)
    rn.add_argument("--decode", choices=("default", "hw", "sw"), default="default")
    rn.add_argument("--sections", nargs="*", default=list(SECTIONS))
    rn.add_argument("--streams", nargs="*", default=["c640_b2"])
    rn.add_argument("--quick", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "make-clips":
        args.dir.mkdir(parents=True, exist_ok=True)
        for name in args.names:
            make_clip_files(args.dir, name)
        return 0
    from gazewake_qt import qt_player
    mode = qt_player.configure_decoding({"default": None, "hw": True, "sw": False}[args.decode])
    args.out_dir.mkdir(parents=True, exist_ok=True)
    import PySide6
    from PySide6 import QtCore
    env = {"python": sys.version.split()[0], "platform": platform.platform(), "cpu_count": os.cpu_count(), "free_ram_mb": free_ram_mb(), "av": av.__version__,
           "PySide6": PySide6.__version__, "Qt": QtCore.qVersion(), "decoding": mode, "decode_arg": args.decode, "quick": args.quick}
    log("environment", env)
    for name in args.streams:
        clip = Clip(args.dir, name)
        clip.build_oracle(random.Random(SEED))
        log(f"oracle {name}: {clip.oracle.frames} pictures decoded by PyAV, key frames {len(clip.oracle.keys)}, table off by at most {clip.oracle.max_pts_err:.6f} ms")
        for section in args.sections:
            if section == "audio" and "aac" not in name:
                continue
            if section != "audio" and "aac" in name:
                continue
            log("section", section, name, args.decode)
            t = time.perf_counter()
            load = system_load_percent()
            result = run_section(section, clip, args.quick)
            result["_meta"] = {"stream": name, "decode": args.decode, "environment": env, "system_load_percent_before": load, "seconds": round(time.perf_counter() - t, 1),
                               "oracle": {"frames": clip.oracle.frames, "key_frames": len(clip.oracle.keys), "max_pts_vs_table_ms": clip.oracle.max_pts_err}}
            path = args.out_dir / f"qt_{args.decode}_{section}_{name}.json"
            path.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
            log("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
