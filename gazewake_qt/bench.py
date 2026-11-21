"""Measurements for the Qt spike: is the player core frame-accurate, fast enough and steady? Writes `bench_core.json` into --out-dir.

    python -B -X utf8 gazewake_qt/bench.py --out-dir <folder> --workdir <folder> --zip <export.zip> [--clip <clip.mp4>] [--quick]

Run it with the Python of the virtual environment that holds PySide6 and PyAV (requirements-qt.txt). Nothing in the repository is written; every path comes from
the command line. Only made-up recordings may be given. What is measured, by section of the JSON file:

  environment    versions, cores, free memory
  streams        the video streams used (the given zip and clip, and two clips made here at 1600 x 1200: one without, one with B-frames, each in a made-up zip)
  reference      one sequential decode of every stream: a hash of every picture, the time stamps against the frame table, the key frames
  accuracy       (a) 300 seeks to frame numbers and 300 seeks to times (forward and backward, first and last frame, just before / on / after key frames), step chains
                 of 200, each picture compared with the hash of the sequentially decoded picture of that number; with the default cache and with none
  latency        (b) seek latency in ms: median and 95th percentile, forward / backward, cold and cached, by distance from the key frame; stepping
  throughput     decode only and decode plus conversion, frames per second, for several decoder thread settings
  playback       (c) 10 s at speed 1 and 2 on the master clock: pictures delivered / skipped, largest and 95th percentile of (clock - picture time), CPU time
  memory         (d) working set and private bytes sampled every second over a 60 s playing loop
  zip            (e) the zip before and after (SHA-256, size, time), pictures from inside the zip against pictures from a plain copy of the file
  qt             the QObject wrapper: 10 s at speed 1 and 2 with a GUI event loop (pictures delivered to the GUI thread, dropped, loop stalls)
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import hashlib
import json
import os
import platform
import random
import statistics
import sys
import time
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import av  # noqa: E402

from gazewake_qt import data, makeclip, player  # noqa: E402
from gazewake_qt.player import Frame, PlayerCore, PlayerThread  # noqa: E402

SEED = 20260121


# --------------------------------------------------------------------------------------------------------- small helpers
def pct(values, p: float) -> float:
    s = sorted(values)
    if not s:
        return float("nan")
    k = (len(s) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def summary(values, digits: int = 2) -> dict:
    if not values:
        return {"n": 0}
    return {"n": len(values), "median": round(statistics.median(values), digits), "p95": round(pct(values, 95), digits), "max": round(max(values), digits),
            "mean": round(statistics.fmean(values), digits)}


def memory() -> dict:
    """Working set and private bytes of this process (Windows: GetProcessMemoryInfo; Linux: /proc; elsewhere the peak from getrusage)."""
    if os.name == "nt":
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]
        k32, psapi = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("psapi", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        c = Counters()
        c.cb = ctypes.sizeof(c)
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return {"working_set_mb": round(c.WorkingSetSize / 2**20, 1), "private_mb": round(c.PrivateUsage / 2**20, 1), "peak_working_set_mb": round(c.PeakWorkingSetSize / 2**20, 1)}
    try:
        with open("/proc/self/statm") as f:
            rss = int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        return {"working_set_mb": round(rss / 2**20, 1)}
    except OSError:
        import resource
        return {"peak_working_set_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}


def free_ram_mb() -> float | None:
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    s = Status()
    s.dwLength = ctypes.sizeof(s)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return round(s.ullAvailPhys / 2**20, 0)


def system_load_percent(window: float = 0.4) -> float | None:
    """How busy the whole PC is (all programs, all cores) over `window` seconds: the other things running on a shared PC change every timing."""
    if os.name != "nt":
        return None

    class Times(ctypes.Structure):
        _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]

    def read():
        idle, kernel, user = Times(), Times(), Times()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        return [(t.hi << 32) | t.lo for t in (idle, kernel, user)]
    a = read()
    time.sleep(window)
    b = read()
    total = (b[1] - a[1]) + (b[2] - a[2])
    return round(100.0 * (1.0 - (b[0] - a[0]) / total), 1) if total else None


def log(*args) -> None:
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fingerprint(path: Path) -> dict:
    st = os.stat(path)
    return {"sha256": sha256_of(path), "size": st.st_size, "mtime_ns": st.st_mtime_ns}


# --------------------------------------------------------------------------------------------------------- streams
class Stream:
    def __init__(self, name: str, description: str, source, table, plain_path: Path, zip_path: Path | None):
        self.name, self.description, self.source, self.table, self.plain_path, self.zip_path = name, description, source, table, plain_path, zip_path
        self.n = len(table)
        self.ref: dict = {}
        self.fp_before = fingerprint(zip_path) if zip_path else None                  # the zip as it was before anything here touched it
        self.dir_before = sorted(os.listdir(zip_path.parent)) if zip_path else None

    def core(self, **kw) -> PlayerCore:
        return PlayerCore(self.source, self.table, **kw)


def zip_stream(name: str, description: str, zip_path: Path, workdir: Path) -> Stream:
    rec = data.load(zip_path)
    plain = workdir / f"{name}.mp4"
    with open(rec.video.zip_path, "rb") as f:                         # a plain copy of the stored video, only to compare pictures from inside the zip against it
        f.seek(rec.video.offset)
        plain.write_bytes(f.read(rec.video.size))
    return Stream(name, description, rec.video, list(rec.frame_ms), plain, zip_path)


def make_generated(name: str, description: str, workdir: Path, pts_ms, width: int, height: int, gop: int, b_frames: int) -> Stream:
    sys.path.insert(0, str(ROOT / "tests"))
    import synthetic                                                  # the made-up export builder of the existing tests (read only)
    clip = workdir / f"{name}.mp4"
    t = time.perf_counter()
    info = makeclip.make_clip(clip, pts_ms, width=width, height=height, gop=gop, b_frames=b_frames, noise_rows=150)
    log(f"made {clip.name}: {info['bytes'] / 1e6:.1f} MB, {len(pts_ms)} frames, {time.perf_counter() - t:.0f} s")
    zpath = workdir / f"{name}.zip"
    synthetic.build_export_zip(zpath, video_bytes=clip.read_bytes(), frame_times_ms=list(pts_ms), deflate=False)
    return zip_stream(name, description, zpath, workdir)


# --------------------------------------------------------------------------------------------------------- reference decode
def reference(stream: Stream, source) -> dict:
    """Decode the video once from start to end with plain PyAV (no seeking): a hash of every picture in presentation order, the time stamps against the table."""
    f = player.open_source(source)
    container = av.open(f, mode="r")
    vs = container.streams.video[0]
    vs.thread_type = "AUTO"
    tb = float(vs.time_base)
    digests, keys, pts_err, n_rgb = [], [], 0.0, 0
    pts_sorted = True
    last_pts = None
    t = time.perf_counter()
    for i, frame in enumerate(container.decode(vs)):
        if frame.key_frame:
            keys.append(i)
        if i < stream.n:
            pts_err = max(pts_err, abs(frame.pts * tb * 1000.0 - stream.table[i]))
        if last_pts is not None and frame.pts <= last_pts:
            pts_sorted = False
        last_pts = frame.pts
        digests.append(Frame(i, 0.0, frame.reformat(format="rgb24")).digest())
        n_rgb += 1
    container.close()
    f.close()
    return {"digests": digests, "keys": keys, "max_pts_vs_table_ms": pts_err, "pts_increasing": pts_sorted, "frames": len(digests), "seconds": time.perf_counter() - t}


# --------------------------------------------------------------------------------------------------------- (a) accuracy
def expected_index(table, ms: float) -> int:
    """The frame of a time, worked out slowly and independently of FrameTable: the latest frame not after `ms` (the first one before the start)."""
    hits = [i for i, t in enumerate(table) if t <= ms + 1e-6]
    return hits[-1] if hits else 0


def index_targets(n: int, keys, rng: random.Random, count: int) -> list[int]:
    special = {0, n - 1}
    for k in keys:
        special.update(i for i in (k - 1, k, k + 1) if 0 <= i < n)
    special = sorted(special)
    if len(special) > count // 2:
        special = rng.sample(special, count // 2)
        special.extend([0, n - 1])
    targets = list(dict.fromkeys(special))
    while len(targets) < count:
        targets.append(rng.randrange(n))
    rng.shuffle(targets)
    return targets[:count]


def time_targets(table, keys, rng: random.Random, count: int) -> list[float]:
    n, end = len(table), table[-1]
    special = [0.0, -25.0, table[-1], table[-1] + 400.0, table[0] + 0.001, table[-1] - 0.001]
    for k in rng.sample(keys, min(len(keys), 14)):
        for d in (-16.0, -1.0, -0.001, 0.0, 0.001, 1.0, 16.0):
            special.append(table[k] + d)
    for i in rng.sample(range(n), 40):
        special += [table[i], table[i] - 0.0005, table[i] + 0.0005]
    targets = special[:count // 2 + 40]
    while len(targets) < count:
        targets.append(rng.uniform(-30.0, end + 60.0))
    rng.shuffle(targets)
    return targets[:count]


def direction_counts(seq, start: int) -> dict:
    fwd = back = same = 0
    prev = start
    for i in seq:
        fwd, back, same = fwd + (i > prev), back + (i < prev), same + (i == prev)
        prev = i
    return {"forward": fwd, "backward": back, "same": same}


def accuracy(stream: Stream, quick: bool, cache_bytes: int, use_index: bool = True, jitter_ms: float = 0.0, numbers: bool = False) -> dict:
    """use_index=False: the player does not know the key frames and learns none (every seek takes the fallback that goes by the picture's own time).
    jitter_ms: the frame table given to the player and used for the expected times is off by up to +-jitter_ms at random (the real table agrees with the media time
    to about 0.005 ms). numbers: the pictures carry their number (makeclip.picture): every delivered picture is also checked against it."""
    ref, rng = stream.ref, random.Random(SEED)
    digests, keys, n = ref["digests"], ref["keys"], stream.n
    table = list(stream.table)
    if jitter_ms:
        jr = random.Random(SEED + 7)
        table = [table[0]] + [t + jr.uniform(-jitter_ms, jitter_ms) for t in table[1:]]
    wrong_numbers = [0, 0]                                   # checked, wrong

    def number_ok(f) -> bool:
        if not numbers:
            return True
        wrong_numbers[0] += 1
        ok = makeclip.picture_number(f.view(), f.stride, f.width) == f.index
        wrong_numbers[1] += not ok
        return ok
    core = PlayerCore(stream.source, table, cache_bytes=cache_bytes)
    if not use_index:
        core._key_idx.clear()
        core._learn_key = lambda *args: None
    out: dict = {"cache_bytes": cache_bytes, "table_jitter_ms": jitter_ms, "key_frames_from_the_mp4_index": use_index, "key_frames_known_to_player_at_start": len(core.key_frames),
                 "key_frames_in_reference_decode": len(keys), "decoder_threads_in_force": core.threads}
    wrong: list = []

    n_idx, n_time, chain = (60, 60, 60) if quick else (300, 300, 200)
    seq = index_targets(n, keys, rng, n_idx)
    ok = 0
    for i in seq:
        f = core.seek_to_frame(i)
        if f.index == i and f.digest() == digests[i] and number_ok(f):
            ok += 1
        else:
            wrong.append({"seek_to_frame": i, "got": f.index})
    out["seek_to_frame"] = {"count": len(seq), "correct": ok, "directions": direction_counts(seq, 0),
                            "first_frame_hit": 0 in seq, "last_frame_hit": (n - 1) in seq,
                            "key_neighbours": sum(1 for i in seq if any(abs(i - k) <= 1 for k in keys))}

    times = time_targets(table, keys, rng, n_time)
    ok, exp_seq = 0, []
    for ms in times:
        want = expected_index(table, ms)
        exp_seq.append(want)
        f = core.seek_to_time(ms)
        if f.index == want and f.digest() == digests[want] and number_ok(f):
            ok += 1
        else:
            wrong.append({"seek_to_time": ms, "wanted": want, "got": f.index})
    out["seek_to_time"] = {"count": len(times), "correct": ok, "directions": direction_counts(exp_seq, 0), "before_start": sum(1 for t in times if t < table[0]),
                           "after_end": sum(1 for t in times if t > table[-1])}

    chains = {}
    start = max(0, min(n - chain - 1, (keys[len(keys) // 2] - 30) if keys else 0))
    core.seek_to_frame(start)
    for name, steps, begin in (("step_plus_1", +1, start), ("step_minus_1", -1, min(n - 1, start + chain))):
        core.cache.clear()
        core._rgb_cache = None
        core.seek_to_frame(begin)
        good = 0
        prev = begin
        crossed = set()
        for _ in range(chain):
            f = core.step(steps)
            if f.index == prev + steps and f.digest() == digests[f.index] and number_ok(f):
                good += 1
            else:
                wrong.append({name: prev, "got": f.index})
            if any((prev < k <= f.index) or (f.index < k <= prev) for k in keys):
                crossed.add(f.index)
            prev = f.index
        chains[name] = {"steps": chain, "consecutive_and_correct": good, "from": begin, "key_frame_boundaries_crossed": len(crossed)}
    out["step_chains"] = chains

    if numbers:
        out["picture_number_written_in_the_picture_equals_delivered_index"] = {"checked": wrong_numbers[0], "wrong": wrong_numbers[1]}
    out["unmatched_pictures"] = core.stats.unmatched
    out["wrong"] = wrong[:20]
    out["total_checked"] = len(seq) + len(times) + 2 * chain
    out["total_correct"] = out["seek_to_frame"]["correct"] + out["seek_to_time"]["correct"] + sum(c["consecutive_and_correct"] for c in chains.values())
    out["stats"] = core.stats.__dict__.copy()
    core.close()
    return out


# --------------------------------------------------------------------------------------------------------- (b) latency
def ms_since(t: float) -> float:
    return (time.perf_counter() - t) * 1000.0


def latency(stream: Stream, quick: bool) -> dict:
    rng = random.Random(SEED + 1)
    keys, n = stream.ref["keys"], stream.n
    core = stream.core()
    reps = 40 if quick else 150

    def key_distance(i: int) -> int:
        return i - max(k for k in keys if k <= i)

    def bucket(d: int) -> str:
        return "0" if d == 0 else "1-10" if d <= 10 else "11-50" if d <= 50 else "51+"

    cold = {"forward": [], "backward": []}
    by_key: dict[str, list[float]] = {}
    by_dist = {"forward": {}, "backward": {}}
    for direction in ("forward", "backward"):
        for _ in range(reps):
            here = rng.randrange(n)
            core.seek_to_frame(here)
            d = rng.choice([1, 2, 5, 10, 30, 90, 300, 1000])
            target = here + d if direction == "forward" else here - d
            if not 0 <= target < n:
                target = here - d if direction == "forward" else here + d
                if not 0 <= target < n:
                    continue
            core.cache.clear()
            core._rgb_cache = None
            t = time.perf_counter()
            core.seek_to_frame(target)
            ms = ms_since(t)
            cold[direction].append(ms)
            by_key.setdefault(bucket(key_distance(target)), []).append(ms)
            by_dist[direction].setdefault("distance_%d" % d, []).append(ms)

    cached = {"forward": [], "backward": []}
    steps_back, steps_fwd = [], []
    hits_before = core.stats.cache_hits
    for _ in range(reps // 3):
        k_target = rng.randrange(keys[1] if len(keys) > 1 else 1, n)
        core.cache.clear()
        core._rgb_cache = None
        core.seek_to_frame(k_target)                          # decodes the group up to the target and keeps it
        span = min(k_target - max(k for k in keys if k <= k_target), 40)
        for j in range(1, span + 1):                           # backwards through pictures that are in the cache
            t = time.perf_counter()
            core.step(-1)
            ms = ms_since(t)
            steps_back.append(ms)
            cached["backward"].append(ms)
        for j in range(span):                                  # and forwards again, still in the cache
            t = time.perf_counter()
            core.step(+1)
            ms = ms_since(t)
            cached["forward"].append(ms)
    cached_hits = core.stats.cache_hits - hits_before

    for _ in range(reps // 3):                                 # single steps forward from a cold position (pausing, then stepping on: the decoder goes on)
        core.cache.clear()
        core._rgb_cache = None
        core.seek_to_frame(rng.randrange(0, n - 40))
        for _ in range(20):
            t = time.perf_counter()
            core.step(+1)
            steps_fwd.append(ms_since(t))

    out = {"frames": n, "decoder_threads_in_force": core.threads, "key_frame_distance": {"median": statistics.median([b - a for a, b in zip(keys, keys[1:])]) if len(keys) > 1 else None, "keys": len(keys)},
           "cold_forward": summary(cold["forward"]), "cold_backward": summary(cold["backward"]),
           "cold_by_distance_from_key_frame": {b: summary(v) for b, v in sorted(by_key.items())},
           "cold_forward_by_jump": {k: summary(v) for k, v in by_dist["forward"].items()},
           "cold_backward_by_jump": {k: summary(v) for k, v in by_dist["backward"].items()},
           "cached_forward_step": summary(cached["forward"]), "cached_backward_step": summary(cached["backward"]),
           "step_forward_from_cold": summary(steps_fwd), "cache_hits_in_cached_runs": cached_hits,
           "cache_frames_held": len(core.cache), "cache_mb": round(core.cache.bytes / 2**20, 1), "stats": core.stats.__dict__.copy()}
    core.close()
    return out


# --------------------------------------------------------------------------------------------------------- decoder thread settings
def throughput(stream: Stream, quick: bool) -> dict:
    out = {}
    frames = 300 if quick else 600
    for label, tt, tc in (("SLICE_default", "SLICE", 0), ("AUTO", "AUTO", 0), ("FRAME_2", "FRAME", 2), ("FRAME_4", "FRAME", 4), ("FRAME_8", "FRAME", 8),
                          ("SLICE_1", "SLICE", 1)):
        f = player.open_source(stream.source)
        c = av.open(f, mode="r")
        vs = c.streams.video[0]
        vs.thread_type, vs.thread_count = tt, tc
        shown = (str(vs.thread_type).split(".")[-1], vs.codec_context.thread_count)
        cpu0, t0, n = time.process_time(), time.perf_counter(), 0
        for frame in c.decode(vs):
            n += 1
            if n >= frames:
                break
        dt, cpu = time.perf_counter() - t0, time.process_time() - cpu0
        c.seek(0)
        cpu1, t1, m, last = time.process_time(), time.perf_counter(), 0, None
        for frame in c.decode(vs):
            last = frame.reformat(format="rgb24")
            m += 1
            if m >= frames:
                break
        dt2, cpu2 = time.perf_counter() - t1, time.process_time() - cpu1
        c.close()
        f.close()
        out[label] = {"thread_type_and_count_in_force": shown, "decode_only_fps": round(n / dt, 1), "decode_only_cpu_ms_per_frame": round(cpu / n * 1000, 2),
                      "decode_plus_rgb_fps": round(m / dt2, 1), "decode_plus_rgb_cpu_ms_per_frame": round(cpu2 / m * 1000, 2)}
    f = player.open_source(stream.source)
    c = av.open(f, mode="r")
    frame = next(c.decode(video=0))
    t = time.perf_counter()
    for _ in range(50):
        rgb = frame.reformat(format="rgb24")
    out["yuv_to_rgb_ms_per_frame"] = round(ms_since(t) / 50, 2)
    t = time.perf_counter()
    for _ in range(50):
        bytes(memoryview(rgb.planes[0]))
    out["plane_copy_ms_per_frame"] = round(ms_since(t) / 50, 2)
    c.close()
    f.close()
    return out


def cold_seek_by_threads(stream: Stream, quick: bool) -> dict:
    out = {}
    for label, tt, tc in (("SLICE_default", "SLICE", 0), ("AUTO", "AUTO", 0), ("FRAME_4", "FRAME", 4)):
        rng = random.Random(SEED + 2)
        core = stream.core(thread_type=tt, thread_count=tc)
        times = []
        for _ in range(40 if quick else 100):
            core.seek_to_frame(rng.randrange(stream.n))
            core.cache.clear()
            core._rgb_cache = None
            target = rng.randrange(stream.n)
            t = time.perf_counter()
            core.seek_to_frame(target)
            times.append(ms_since(t))
        out[label] = {"threads_in_force": core.threads, **summary(times)}
        core.close()
    return out


# --------------------------------------------------------------------------------------------------------- (c) playback, (d) memory
class Recorder:
    """What the worker thread saw: for each delivered picture the clock at that moment minus the time of the picture."""

    def __init__(self, core: PlayerCore):
        self.core, self.rows = core, []

    def __call__(self, frame: Frame) -> None:
        pos = self.core.clock.position_ms()
        self.rows.append((frame.index, pos - frame.time_ms, self.core.table.index_at(pos) - frame.index))


def playback(stream: Stream, speed: float, seconds: float, start_frame: int = 0, loop: bool = False) -> dict:
    core = stream.core(loop=loop)
    core.seek_to_frame(start_frame)
    core.set_speed(speed)
    rec = Recorder(core)
    gc.collect()
    thread = PlayerThread(core, rec)
    cpu0, wall0 = time.process_time(), time.perf_counter()
    thread.play()
    time.sleep(seconds)
    wall1, cpu1 = time.perf_counter(), time.process_time()
    pos1 = core.clock.position_ms()
    n_rows = len(rec.rows)
    thread.pause()
    time.sleep(0.1)
    stats = core.stats.__dict__.copy()
    index_end = core.index
    thread.close()
    errors = [r[1] for r in rec.rows[:n_rows]]
    behind = [r[2] for r in rec.rows[:n_rows]]
    idx = [r[0] for r in rec.rows[:n_rows]]
    wall = wall1 - wall0
    due = core.table.index_at(pos1) - start_frame
    period = statistics.median(b - a for a, b in zip(stream.table, stream.table[1:]))
    return {"speed": speed, "decoder_threads_in_force": core.threads, "wall_seconds": round(wall, 2), "media_seconds_played": round((pos1 - core.table[start_frame]) / 1000.0, 2), "frames_due_by_the_table_after_the_first": due,
            "delivered": stats["delivered"], "skipped": stats["skipped"], "delivered_plus_skipped": stats["delivered"] + stats["skipped"],
            "delivered_fps": round(stats["delivered"] / wall, 1), "frame_period_ms": round(period, 2),
            "clock_minus_picture_ms": summary(errors), "abs_error_max_ms": round(max(abs(e) for e in errors), 2) if errors else None,
            "frames_behind_clock_at_delivery": {"max": max(behind) if behind else None, "mean": round(statistics.fmean(behind), 3) if behind else None},
            "indices_strictly_increasing": all(b > a for a, b in zip(idx, idx[1:])),
            "cpu_seconds": round(cpu1 - cpu0, 2), "cpu_percent_of_one_core": round((cpu1 - cpu0) / wall * 100, 1), "decoded": stats["decoded"],
            "converted": stats["converted"], "container_seeks": stats["seeks"], "cache_hits": stats["cache_hits"], "final_index": index_end}


def linear_slope(xs, ys) -> float:
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0


def memory_loop(stream: Stream, seconds: int, speed: float) -> dict:
    gc.collect()
    before = memory()
    core = stream.core(loop=True)
    opened = memory()
    rec = Recorder(core)
    core.set_speed(speed)
    thread = PlayerThread(core, rec)
    samples = []
    cpu0 = time.process_time()
    t0 = time.perf_counter()
    thread.play()
    for s in range(1, seconds + 1):
        time.sleep(max(0.0, t0 + s - time.perf_counter()))
        m = memory()
        samples.append({"t": s, "working_set_mb": m["working_set_mb"], "private_mb": m.get("private_mb"), "delivered": core.stats.delivered, "index": core.index})
    cpu = time.process_time() - cpu0
    thread.pause()
    thread.close()
    stats = core.stats.__dict__.copy()
    gc.collect()
    after = memory()
    steady = [s for s in samples if s["t"] > 15]
    key = "private_mb" if steady and steady[0]["private_mb"] is not None else "working_set_mb"
    slope_per_min = linear_slope([s["t"] for s in steady], [s[key] for s in steady]) * 60 if len(steady) > 3 else None
    return {"speed": speed, "decoder_threads_in_force": core.threads, "seconds": seconds, "loops_completed": round(speed * seconds * 1000.0 / core.duration_ms, 2), "before_open": before, "after_open": opened,
            "peak_working_set_mb": max(s["working_set_mb"] for s in samples), "peak_private_mb": max((s["private_mb"] or 0) for s in samples),
            "at_5s": samples[4], "at_15s": samples[14] if len(samples) > 14 else None, "at_end": samples[-1], "after_close": after,
            "steady_state_slope_mb_per_min_after_15s": round(slope_per_min, 2) if slope_per_min is not None else None, "metric_for_slope": key,
            "cache_budget_mb": round(core.cache.budget / 2**20, 0), "cpu_percent_of_one_core": round(cpu / seconds * 100, 1), "stats": stats,
            "samples": [{k: v for k, v in s.items() if k in ("t", "working_set_mb", "private_mb")} for s in samples[::5]]}


# --------------------------------------------------------------------------------------------------------- Qt wrapper
def qt_run(stream: Stream, speed: float, seconds: float, sample_memory: bool = False, loop: bool = False) -> dict:
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

    from gazewake_qt.player_qt import QtPlayer
    QCoreApplication.instance() or QCoreApplication([])
    gc.collect()
    qp = QtPlayer(stream.core(loop=loop))
    core = qp.core
    core.set_speed(speed)
    rows, gaps, samples = [], [], []
    last_tick = [time.perf_counter()]
    qp.frameReady.connect(lambda i, img, t: rows.append((i, core.clock.position_ms() - t, img.width(), img.height())))
    heartbeat = QTimer()
    heartbeat.setInterval(5)

    def beat():
        now = time.perf_counter()
        gaps.append((now - last_tick[0]) * 1000.0)
        last_tick[0] = now
    heartbeat.timeout.connect(beat)
    sampler = QTimer()
    sampler.setInterval(1000)

    def sample():
        m = memory()
        samples.append({"t": len(samples) + 1, "working_set_mb": m["working_set_mb"], "private_mb": m.get("private_mb")})
    sampler.timeout.connect(sample)
    loop_ = QEventLoop()
    cpu0, wall0 = time.process_time(), time.perf_counter()
    heartbeat.start()
    if sample_memory:
        sampler.start()
    qp.play()
    QTimer.singleShot(int(seconds * 1000), loop_.quit)
    loop_.exec()
    wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
    n_rows = len(rows)
    qp.pause()
    heartbeat.stop()
    sampler.stop()
    stats = core.stats.__dict__.copy()
    emitted, dropped = qp.emitted, qp.dropped
    mem = memory()
    qp.close()
    errors = [r[1] for r in rows[:n_rows]]
    out = {"speed": speed, "decoder_threads_in_force": core.threads, "wall_seconds": round(wall, 2), "frames_core_delivered": stats["delivered"], "frames_core_skipped": stats["skipped"],
           "frames_received_in_gui_thread": n_rows, "dropped_because_gui_was_behind": dropped, "image_size": (rows[0][2], rows[0][3]) if rows else None,
           "clock_minus_picture_in_gui_thread_ms": summary(errors), "gui_event_loop_heartbeat_5ms_gap_ms": summary(gaps), "cpu_percent_of_one_core": round(cpu / wall * 100, 1),
           "memory_after": mem}
    if sample_memory and samples:
        steady = [x for x in samples if x["t"] > 15]
        key = "private_mb" if steady and steady[0]["private_mb"] is not None else "working_set_mb"
        out.update(peak_working_set_mb=max(x["working_set_mb"] for x in samples), peak_private_mb=max((x["private_mb"] or 0) for x in samples),
                   steady_state_slope_mb_per_min_after_15s=round(linear_slope([x["t"] for x in steady], [x[key] for x in steady]) * 60, 2) if len(steady) > 3 else None,
                   metric_for_slope=key, samples=samples[::5], loops_completed=round(speed * seconds * 1000.0 / core.duration_ms, 2))
    return out


# --------------------------------------------------------------------------------------------------------- zip checks (e)
def zip_checks(stream: Stream, given: bool) -> dict:
    zp, before = stream.zip_path, stream.fp_before
    after = fingerprint(zp)
    with zipfile.ZipFile(zp) as zf:
        bad = zf.testzip()
    ref_zip = reference(stream, stream.source)["digests"]
    out = {"zip_unchanged": after == before, "sha256_before": before["sha256"][:16] + "...", "sha256_after": after["sha256"][:16] + "...", "size": after["size"],
           "mtime_ns_same": after["mtime_ns"] == before["mtime_ns"], "zip_testzip_bad_member": bad, "video_member_offset": stream.source.offset,
           "video_member_size": stream.source.size, "pictures_from_zip_equal_pictures_from_plain_file": ref_zip == stream.ref["digests"], "pictures": len(ref_zip)}
    if given:                                                           # the folder of the given zip is the one place where a stray file would show
        out["files_in_the_zip_folder_unchanged"] = sorted(os.listdir(zp.parent)) == stream.dir_before
    return out


# --------------------------------------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Measure the Qt spike's player core.")
    ap.add_argument("--zip", required=True, type=Path, help="a made-up export zip (the video inside is read in place)")
    ap.add_argument("--clip", type=Path, help="a made-up clip (mp4) with a sidecar <name>.frames.json holding pts_ms")
    ap.add_argument("--workdir", required=True, type=Path, help="a scratch folder for the clips that are made here (outside the repository)")
    ap.add_argument("--out-dir", required=True, type=Path, help="where bench_core.json is written")
    ap.add_argument("--quick", action="store_true", help="fewer repetitions and shorter runs (a smoke test)")
    ap.add_argument("--skip-large", action="store_true", help="do not make or measure the 1600 x 1200 clips")
    ap.add_argument("--only", nargs="*", default=None, help="run only these sections (accuracy latency throughput playback memory zip qt)")
    args = ap.parse_args(argv)
    args.workdir.mkdir(parents=True, exist_ok=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    quick = args.quick
    want = set(args.only) if args.only else {"accuracy", "latency", "throughput", "playback", "memory", "zip", "qt"}
    report: dict = {"environment": {"python": sys.version.split()[0], "platform": platform.platform(), "cpu_count": os.cpu_count(), "free_ram_mb_at_start": free_ram_mb(),
                                    "av": av.__version__, "ffmpeg_libraries": {k: ".".join(map(str, v)) for k, v in av.library_versions.items()}, "quick_run": quick}}
    try:
        import PySide6
        from PySide6 import QtCore
        report["environment"].update(PySide6=PySide6.__version__, Qt=QtCore.qVersion())
    except ImportError:
        report["environment"]["PySide6"] = None

    streams: list[Stream] = [zip_stream("s640_zip", "the given made-up export: 640 x 480, H.264 Constrained Baseline, no B-frames, variable frame rate, video inside the zip",
                                        args.zip, args.workdir)]
    if args.clip:
        side = json.loads(args.clip.with_suffix(".frames.json").read_text(encoding="utf-8"))["pts_ms"]
        streams.append(Stream("s640_clip", "the given made-up clip as a plain file (frame times from its sidecar)", str(args.clip), [float(x) for x in side], args.clip, None))
    else:
        side = makeclip.irregular_times(2628, 3)
    if not args.skip_large:
        frames = 400 if quick else len(side)
        for name, b in (("s1600_b0_zip", 0), ("s1600_b2_zip", 2)):
            streams.append(make_generated(name, f"made here with PyAV/libx264: 1600 x 1200, {frames} frames at the times of the given clip, a key frame every 100 pictures, "
                                                f"{'no B-frames' if b == 0 else 'B-frames (2)'}, about 8 Mbit/s, inside a made-up export zip", args.workdir,
                                          side[:frames], 1600, 1200, 100, b))
            gc.collect()
    report["streams"] = {s.name: {"description": s.description, "frames": s.n, "plain_copy_bytes": os.path.getsize(s.plain_path)} for s in streams}
    log("streams ready; free RAM MB:", free_ram_mb())

    load: dict = {"at_start": system_load_percent()}
    report["system_load_percent_before_section"] = load
    report["reference"] = {}
    for s in streams:
        r = reference(s, s.plain_path)
        s.ref = r
        digests = r["digests"]
        gops = [b - a for a, b in zip(r["keys"], r["keys"][1:])]
        report["reference"][s.name] = {"frames_decoded": r["frames"], "frames_in_table": s.n, "count_matches_table": r["frames"] == s.n, "distinct_pictures": len(set(digests)),
                                       "all_pictures_distinct": len(set(digests)) == len(digests), "max_pts_vs_table_ms": round(r["max_pts_vs_table_ms"], 6),
                                       "pts_strictly_increasing_in_output_order": r["pts_increasing"], "key_frames": len(r["keys"]),
                                       "key_frame_distance_min_median_max": [min(gops), statistics.median(gops), max(gops)] if gops else None,
                                       "seconds": round(r["seconds"], 1)}
        log("reference", s.name, report["reference"][s.name])

    if "accuracy" in want:
        load["accuracy"] = system_load_percent()
        report["accuracy"] = {}
        for s in streams:
            gen = s.name.startswith("s1600")                      # the generated clips carry their picture number: every delivered picture is checked against it too
            acc = report["accuracy"][s.name] = {"default_cache": accuracy(s, quick, player.DEFAULT_CACHE_BYTES, numbers=gen)}
            log("accuracy", s.name, "default cache:", acc["default_cache"]["total_correct"], "/", acc["default_cache"]["total_checked"])
            if s.name != "s1600_b0_zip":
                acc["no_cache"] = accuracy(s, quick, 1, numbers=gen)
                log("accuracy", s.name, "no cache:", acc["no_cache"]["total_correct"], "/", acc["no_cache"]["total_checked"])
            acc["table_off_by_0.005_ms"] = accuracy(s, quick, player.DEFAULT_CACHE_BYTES, jitter_ms=0.005, numbers=gen)
            log("accuracy", s.name, "table off by 0.005 ms:", acc["table_off_by_0.005_ms"]["total_correct"], "/", acc["table_off_by_0.005_ms"]["total_checked"],
                "unmatched:", acc["table_off_by_0.005_ms"]["unmatched_pictures"])
            if s.name in ("s640_zip", "s1600_b2_zip"):
                acc["no_index_no_cache"] = accuracy(s, quick, 1, use_index=False, numbers=gen)
                log("accuracy", s.name, "no index, no cache:", acc["no_index_no_cache"]["total_correct"], "/", acc["no_index_no_cache"]["total_checked"],
                    "retries:", acc["no_index_no_cache"]["stats"]["retries"])
    large = [s for s in streams if s.name.startswith("s1600")]
    focus = [s for s in streams if s.name in ("s640_zip", "s1600_b0_zip", "s1600_b2_zip")]
    if "latency" in want:
        load["latency"] = system_load_percent()
        report["latency"] = {s.name: latency(s, quick) for s in focus}
        log("latency done")
    if "throughput" in want:
        load["throughput"] = system_load_percent()
        report["throughput"] = {s.name: throughput(s, quick) for s in focus}
        report["cold_seek_by_decoder_threads"] = {s.name: cold_seek_by_threads(s, quick) for s in (large[-1:] if large else focus[:1])}
        log("throughput done")
    secs = 4.0 if quick else 10.0
    if "playback" in want:
        load["playback"] = system_load_percent()
        report["playback"] = {}
        for s in focus:
            report["playback"][s.name] = {f"speed_{sp}": playback(s, sp, secs) for sp in (1.0, 2.0)}
            log("playback", s.name, {k: (v["delivered"], v["skipped"], v["abs_error_max_ms"], v["cpu_percent_of_one_core"]) for k, v in report["playback"][s.name].items()})
    if "memory" in want:
        load["memory"] = system_load_percent()
        report["memory"] = {}
        for s in ([s for s in focus if s.name in ("s640_zip", "s1600_b2_zip")]):
            report["memory"][s.name] = memory_loop(s, 12 if quick else 60, 2.0)
            log("memory", s.name, {k: report["memory"][s.name][k] for k in ("peak_working_set_mb", "peak_private_mb", "steady_state_slope_mb_per_min_after_15s", "loops_completed")})
    if "qt" in want and report["environment"].get("PySide6"):
        load["qt"] = system_load_percent()
        report["qt"] = {}
        for s in [x for x in focus if x.name in ("s640_zip", "s1600_b2_zip")]:
            report["qt"][s.name] = {f"speed_{sp}": qt_run(s, sp, secs) for sp in (1.0, 2.0)}
            log("qt", s.name, {k: (v["frames_received_in_gui_thread"], v["dropped_because_gui_was_behind"]) for k, v in report["qt"][s.name].items()})
        if not quick:
            big = [x for x in focus if x.name == "s1600_b2_zip"]
            if big:
                report["qt"]["memory_loop_s1600_b2_zip_speed_2"] = qt_run(big[0], 2.0, 60.0, sample_memory=True, loop=True)
                log("qt memory loop", {k: report["qt"]["memory_loop_s1600_b2_zip_speed_2"][k] for k in ("peak_private_mb", "steady_state_slope_mb_per_min_after_15s")})
    if "zip" in want:
        load["zip"] = system_load_percent()
        report["zip"] = {s.name: zip_checks(s, s.zip_path == args.zip) for s in streams if s.zip_path}
        log("zip checks", {k: v["zip_unchanged"] for k, v in report["zip"].items()})
    report["memory_at_end"] = memory()
    report["free_ram_mb_at_end"] = free_ram_mb()
    out = args.out_dir / "bench_core.json"
    if args.only and out.is_file():                                       # --only: the sections of an earlier run stay, the ones run now replace theirs
        merged = json.loads(out.read_text(encoding="utf-8"))
        merged.update(report)
        report = merged
    out.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    log("wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
