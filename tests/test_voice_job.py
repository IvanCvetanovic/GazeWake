"""The job of the sound-estimate add-on (gazewake/voice_job.py): finding the one file, looking at it, starting an analysis only through the gate, the one job at a time, stopping, withdrawing,
forgetting, the numbers that are kept. No server here (tests/test_voice_routes.py has it); the files are made up by tests/wav_builder.py in a throw-away folder, the engines are the fakes of
tests/voice_oracle.py or the real baseline engine, and nothing waits on a clock: a job is run inside start() (threaded=False) or waited for on its own event.

EXPECTED NUMBERS come from code that shares nothing with the module: the scripted numbers of the fake engine (voice_oracle.scripted_values), exact fractions for the mean and for the stretches
of a preview, the closed form of a sine's level (voice_oracle.sine_dbfs). THE CHECKS CAN FAIL: every central check (the chk_ functions, which take the module as an argument) is run on the real
file and on copies of voice_job.py with one deliberate fault each (class Mutations); every check has a mutant and every mutant must be found by the check named for it.
EVERYTHING HERE IS MADE UP. Run:  python -I -B -X utf8 tests/test_voice_job.py
"""
import contextlib
import gc
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import warnings
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract_voice as cv  # noqa: E402
import voice_oracle as O  # noqa: E402
import voice_world as VW  # noqa: E402
import wav_builder as wb  # noqa: E402
from gazewake import voice, voice_engine, voice_job, voice_wav  # noqa: E402

W: dict = {}
ENVS: list = []                                       # every Env that was made: run_on_mutant closes what a faulty copy left open
RID = "0123456789abcdef"
OTHER = "fedcba9876543210"
SOURCE = (ROOT / "gazewake" / "voice_job.py").read_text(encoding="utf-8")
FOLDER_SENTENCE_KEYS = ("no_file", "several_files", "unreadable")


def setUpModule():
    W["tmp"] = tempfile.TemporaryDirectory(prefix="gw_voice_job_", ignore_cleanup_errors=True)
    W["root"] = Path(W["tmp"].name)
    W["n"] = 0


def tearDownModule():
    for env in ENVS:                                  # (an Env whose test left a job or a file open: released here, so that the folder can go; cleanup() alone leaves a file that is still open)
        try:
            env.release_engines()
            env.counters.opener.close_all()
            env.opener.close_all()
            env.close()
        except Exception:                             # noqa: BLE001 - the folder is removed all the same, and what cannot be removed is told below
            pass
    ENVS.clear()
    gc.collect()
    W["tmp"].cleanup()
    shutil.rmtree(W["root"], ignore_errors=True)


def case_folder() -> Path:
    """A fresh folder (the 'recording's folder') with a folder `voice` inside it."""
    W["n"] += 1
    folder = W["root"] / f"case{W['n']}"
    (folder / "voice").mkdir(parents=True)
    return folder


def put(folder: Path, name: str, data: bytes) -> Path:
    path = folder / "voice" / name
    path.write_bytes(data)
    return path


def small_tone(seconds: float = 6.0, **kw) -> bytes:
    return VW.tone_wav(seconds, lead_s=1.0, tail_s=1.0, **kw)


class Env:
    """One file, a gate, an opener that counts, and a Jobs of the module `J`. confirm() and permit() are what the routes do before a job."""

    def __init__(self, J, data: bytes | None = None, *, engine=None, threaded: bool = False, hook=None, opener=None, max_results: int = 4, rid: str = RID, name: str = VW.CANARY_STEM + ".wav"):
        self.J, self.rid = J, rid
        self.folder = case_folder()
        self.path = put(self.folder, name, small_tone() if data is None else data)
        self.counters = VW.Counters(make=None)
        self.opener = opener or self.counters.opener
        self.gate = voice.Gate(hook)
        self.made = 0
        self.engines: list = []                       # every engine that was made: a mutant that fails a check in the middle of a job must not leave an engine waiting for the test
        self.engine = engine
        self.jobs = J.Jobs(self.gate, engine_factory=self.factory, opener=self.opener, threaded=threaded, max_results=max_results)
        ENVS.append(self)

    def factory(self):
        self.made += 1
        engine = self.engine() if callable(self.engine) else (self.engine if self.engine is not None else O.FakeEngine())
        self.engines.append(engine)
        return engine

    def release_engines(self) -> None:
        """Let every engine that waits for the test go on (the events of the fakes of this file and of tests/voice_oracle.py), and wait for the thread of the job to end."""
        for engine in self.engines:
            for value in list(vars(engine).values()):
                if isinstance(value, threading.Event):
                    value.set()
        self.jobs.join(30)

    @property
    def voice_folder(self) -> str:
        return str(self.folder / "voice")

    def examined(self):
        return self.J.examine(str(self.path), opener=self.opener)

    def confirm(self):
        ex = self.examined()
        assert ex.problem is None, ex.problem
        self.gate.confirm(self.rid, ex.fp, voice.CONFIRMATION_VERSION, seen_mark=ex.fp.mark())
        return ex

    def permit(self):
        ex = self.confirm()
        return self.gate.authorize(self.rid, ex.fp, ex.place)

    def start(self, permit=None):
        return self.jobs.start(self.rid, permit or self.permit(), str(self.path), self.voice_folder)

    def close(self):
        self.jobs.close()


make_link = VW.make_link


class Overwriting(VW.Opener):
    """An opener whose files run `action()` at the `at`-th read of a whole block of sound (another program writes to the file while the job reads it). The fingerprint and the header are
    read in small pieces and are never the trigger."""

    def __init__(self, action, at: int = 2, big: int = 100_000):
        super().__init__()
        self.action, self.at, self.big, self.seen = action, at, big, 0

    def __call__(self, path, mode="rb"):
        handle = super().__call__(path, mode)
        real_read = handle.read

        def read(n=-1):
            if n >= self.big:
                self.seen += 1
                if self.seen == self.at:
                    self.action()
            return real_read(n)
        handle.read = read
        return handle


@contextlib.contextmanager
def decode_counter():
    frames = []
    previous = voice_wav.decode_hook
    voice_wav.decode_hook = frames.append
    try:
        yield frames
    finally:
        voice_wav.decode_hook = previous


def refused(code, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except voice.VoiceError as e:
        assert e.code == code, f"refused with {e.code!r} instead of {code!r}"
        assert str(e) == voice.SENTENCES[code] and e.status == voice.STATUS_OF_CODE[code]
        assert e.__cause__ is None
        return e
    raise AssertionError(f"not refused with {code!r}")


# =====================================================================================================================
# the central checks (each takes the module J: the real one, or a copy with one deliberate fault)
# =====================================================================================================================
class FakeEntry:
    def __init__(self, name, path, is_file=True):
        self.name, self.path, self._is_file = name, path, is_file

    def is_file(self):
        return self._is_file

    def is_symlink(self):
        return False

    def stat(self, follow_symlinks=True):
        raise FileNotFoundError(2, "a made-up entry")


class FakeScan:
    """A stand-in for os.scandir(folder) that gives `entries` (a context manager, like the real one) and remembers that it was called."""

    def __init__(self, entries=(), error=None):
        self.entries, self.error, self.calls = list(entries), error, 0

    def __call__(self, folder):
        self.calls += 1
        if self.error:
            raise self.error
        return contextlib.nullcontext(iter(self.entries))


def chk_locate(J):
    folder = case_folder()
    (folder / "voice").rmdir()
    assert J.locate(str(folder)) == ("no_file", None, None), "no folder called voice"
    assert not (folder / "voice").exists(), "locate made the folder"
    (folder / "voice").mkdir()
    assert J.locate(str(folder)) == ("no_file", None, None), "an empty folder"
    for name in ("notes.txt", "x.wave", "x.wav.txt", "x.wav.bak", "wav", "x.mp3", "x.m4a", "walk"):
        put(folder, name, b"x")
    (folder / "voice" / "dir.wav").mkdir()
    assert J.locate(str(folder)) == ("no_file", None, None), "files that are not .wav, and a folder whose name ends in .wav, are not the file"
    one = put(folder, "Walk.WaV", b"x")
    found = J.locate(str(folder))
    assert found == ("found", str(one), str(folder / "voice")), found
    put(folder, "second.wav", b"x")
    assert J.locate(str(folder)) == ("several_files", None, None), "two files"
    put(folder, "third.wav", b"x")
    assert J.locate(str(folder)) == ("several_files", None, None), "three files"
    # the limit of the entries that are looked at (both sides), and a folder that cannot be read, and a network place that is never asked
    base = case_folder()
    voice_folder = str(base / "voice")
    entries = [FakeEntry(f"n{i}.txt", os.path.join(voice_folder, f"n{i}.txt")) for i in range(J.MAX_SCAN)]
    assert J.locate(str(base), scan=FakeScan(entries)) == ("no_file", None, None), "exactly MAX_SCAN entries are looked at"
    assert J.locate(str(base), scan=FakeScan(entries + [FakeEntry("x.txt", os.path.join(voice_folder, "x.txt"))])) == ("unreadable", None, None), "one more is too many"
    last = entries[:-1] + [FakeEntry("last.wav", os.path.join(voice_folder, "last.wav"))]
    assert J.locate(str(base), scan=FakeScan(last))[0] == "found", "the file is the last of the MAX_SCAN entries"
    assert J.locate(str(base), scan=FakeScan(error=PermissionError(13, "CANARY", str(base)))) == ("unreadable", None, None), "a folder that cannot be read"
    asked = FakeScan([FakeEntry("a.wav", "a.wav")])
    network = "\\\\gazewake-test.invalid\\share\\rec"
    assert J.locate(network, scan=asked) == ("unreadable", None, None) and asked.calls == 0, "a folder on a network is not asked"
    # a file whose real path is outside the voice folder (a link) is not used: alone it is 'unreadable', beside another it is 'several_files'
    outside = FakeEntry("out.wav", str(W["root"] / "elsewhere" / "out.wav"))
    assert J.locate(str(base), scan=FakeScan([outside])) == ("unreadable", None, None), "a link to a place outside the folder"
    inside = FakeEntry("in.wav", os.path.join(voice_folder, "in.wav"))
    assert J.locate(str(base), scan=FakeScan([outside, inside])) == ("several_files", None, None)
    assert J.locate(str(base), scan=FakeScan([inside]))[0] == "found"
    assert J.locate(str(base), scan=FakeScan([FakeEntry("d.wav", os.path.join(voice_folder, "d.wav"), is_file=False)])) == ("no_file", None, None)
    # real links, when this PC lets the test make them
    target = W["root"] / "elsewhere"
    target.mkdir(exist_ok=True)
    (target / "out.wav").write_bytes(b"x")
    link_case = case_folder()
    try:
        os.symlink(target / "out.wav", link_case / "voice" / "link.wav")
    except (OSError, NotImplementedError):
        return
    assert J.locate(str(link_case)) == ("unreadable", None, None), "a file that is a link out of the folder"
    moved = case_folder()
    (moved / "voice").rmdir()
    os.symlink(target, moved / "voice", target_is_directory=True)
    assert J.locate(str(moved)) == ("unreadable", None, None), "a voice folder that is a link out of the recording's folder"


def chk_examine(J):
    folder = case_folder()
    opener = VW.Opener()
    data = small_tone(6.0)
    path = put(folder, "a.wav", data)
    with decode_counter() as frames:
        ex = J.examine(str(path), opener=opener)
    assert ex.problem is None and ex.info.frames == 6 * VW.RATE and ex.info.rate_hz == VW.RATE and ex.info.channels == 1 and ex.info.bits == 16, ex
    assert ex.fp.size == len(data) == path.stat().st_size and ex.fp.mtime_ns == path.stat().st_mtime_ns and ex.place == os.path.realpath(path)
    assert frames == [], "examine decoded sound"
    assert opener.opened == opener.closed == 1, "the file was not closed"
    assert opener.bytes_read <= voice.MAX_FINGERPRINT_BYTES + 1024, f"read {opener.bytes_read} bytes: more than the fingerprint and the header"
    facts = J.facts_of(ex.info, ex.fp)
    assert set(facts) == cv.FILE_KEYS and facts["mark"] == ex.fp.mark() and facts["seconds"] == 6.0 and facts["size_bytes"] == len(data) and facts["format"] == "pcm16", facts
    for name, bad in (("empty.wav", b""), ("random.wav", wb.random_bytes(3, 400)), ("rf64.wav", wb.rf64_bytes()), ("m4a.wav", wb.container_bytes()), ("alaw.wav", wb.alaw_wav()),
                      ("rate3.wav", wb.build_wav([0.0] * 30, rate=3)), ("nine.wav", wb.build_wav([0.0] * 90, rate=8000, channels=9)),
                      ("heavy.wav", wb.build_wav([0.0] * 20, rate=96001, channels=2)),
                      ("long.wav", wb.build_wav([0.0] * 10, rate=8000, data_size=316_800_002))):
        p = put(folder, name, bad)
        got = J.examine(str(p), opener=opener)
        want = {"empty.wav": ("file_invalid", 400), "random.wav": ("not_wav", 400), "rf64.wav": ("rf64", 400), "m4a.wav": ("compressed_container", 400), "alaw.wav": ("alaw", 400),
                "rate3.wav": ("rate_invalid", 400), "nine.wav": ("channels_invalid", 400), "heavy.wav": ("work_too_big", 413), "long.wav": ("audio_too_long", 413)}[name]
        assert got.problem is not None and (got.problem.code, got.problem.status) == want, (name, got.problem)
        assert got.info is None and got.fp is None and got.place is None
        assert cv.check_no_leaks(got.problem.text, [name, folder.name]) == [], got.problem.text
    assert opener.opened == opener.closed, "a file was left open"
    # both sides of the longest file: a header that claims exactly MAX_AUDIO_S is accepted (cut off at what exists), one frame more is not; 96,000 x 2 values a second is allowed, one more is not
    edge = wb.build_wav([0.0] * 10, rate=8000, data_size=316_800_000)
    ok = J.examine(str(put(folder, "edge.wav", edge)), opener=opener)
    assert ok.problem is None and ok.info.frames == 10 and any("shorter than its header" in n for n in ok.info.notes), ok
    assert J.examine(str(put(folder, "edge1.wav", wb.build_wav([0.0] * 10, rate=8000, data_size=316_800_002))), opener=opener).problem.code == "audio_too_long"
    assert J.examine(str(put(folder, "w1.wav", wb.build_wav([0.0] * 8, rate=96000, channels=2))), opener=opener).problem is None
    assert J.examine(str(put(folder, "w2.wav", wb.build_wav([0.0] * 8, rate=96001, channels=2))), opener=opener).problem.code == "work_too_big"
    # a file that cannot be opened: a fixed sentence, none of the system's words
    def broken(path, mode="rb"):
        raise PermissionError(13, "CANARY-SYSTEM-TEXT", str(path))
    got = J.examine(str(path), opener=broken)
    assert got.problem == J.Problem("file_unreadable", voice.SENTENCES["file_unreadable"], 400), got.problem


def chk_numbers(J):
    n = 7
    request = voice.make_request(1.4, 0.2)
    level, above, pitch = O.scripted_values(n)
    validated = voice.validate_result(request, voice.EngineResult(0.2, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch}))
    series = J.summarise(validated)
    assert [s["id"] for s in series] == list(voice.TRACK_IDS)
    for s, values, decimals in zip(series, (level, above, pitch), (2, 3, 1)):
        numbers = [Fraction(v) for v in values if v is not None]
        assert (s["n"], s["n_numbers"]) == (n, len(numbers)), s
        assert (s["min"], s["max"]) == (float(min(numbers)), float(max(numbers))), s
        assert s["mean"] == float(round(sum(numbers) / len(numbers), decimals)), (s["id"], s["mean"], float(sum(numbers) / len(numbers)))
    empty = voice.validate_result(request, voice.EngineResult(0.2, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": [None] * n}))
    assert [J.summarise(empty)[2][k] for k in ("n_numbers", "min", "max", "mean")] == [0, None, None, None]
    # the stretches of a preview: step i belongs to stretch i * points // n
    for n_frames, points in ((7, 3), (7, 7), (7, 600), (1, 600), (600, 600), (601, 600), (1199, 600), (1200, 600), (2000, 600), (10, 4)):
        req = voice.make_request(n_frames * 0.2, 0.2)
        lv, ab, pi = O.scripted_values(n_frames)
        res = voice.validate_result(req, voice.EngineResult(0.2, {"sound_level_est": lv, "sound_above_background_est": ab, "pitch_est": pi}))
        pv = J.preview(res, points)
        p = min(points, n_frames)
        assert pv["points"] == p and len(pv["t_s"]) == p, (n_frames, points)
        stretches = [[i for i in range(n_frames) if i * p // n_frames == k] for k in range(p)]
        assert all(stretches), (n_frames, points)
        assert pv["t_s"] == [round(s[0] * 0.2, 3) for s in stretches], (n_frames, points)
        for track, values, decimals in zip(voice.TRACKS, (lv, ab, pi), (2, 3, 1)):
            want = []
            for s in stretches:
                part = [Fraction(values[i]) for i in s if values[i] is not None]
                want.append(float(round(sum(part) / len(part), decimals)) + 0.0 if part else None)
            assert pv["series"][track.id] == want, (n_frames, points, track.id)
    lv, ab, pi = O.scripted_values(2000)
    big = voice.validate_result(voice.make_request(400.0, 0.2), voice.EngineResult(0.2, {"sound_level_est": lv, "sound_above_background_est": ab, "pitch_est": pi}))
    assert J.PREVIEW_MAX == 600 and J.preview(big)["points"] == 600


def chk_success(J):
    env = Env(J, small_tone(6.0))
    permit = env.permit()
    with decode_counter() as frames:
        job = env.start(permit)
    assert env.made == 1 and job.done.is_set() and job.state == "done" and job.fraction == 1.0
    assert job.handle.closed if hasattr(job.handle, "closed") else True
    assert env.counters.opener.opened == env.counters.opener.closed, "a file was left open"
    ex = env.examined()
    result = env.jobs.result_of(RID, ex.fp)
    assert result is not None and result.summary["rows"] == 30 and result.summary["hop_s"] == 0.2 and result.summary["duration_s"] == 6.0, result and result.summary
    assert cv.check_summary(result.summary, 30) == []
    level, above, pitch = O.scripted_values(30)
    assert [s["n_numbers"] for s in result.summary["series"]] == [30, 30, sum(1 for x in pitch if x is not None)]
    assert env.jobs.outcome_of(RID, ex.fp) == J.Outcome("done", None, ex.fp)
    assert env.jobs.job_of(RID) is None and env.jobs.current() is None
    doc = env.jobs.progress_of(RID)
    assert doc == {"version": 1, "state": "done", "fraction": 1.0, "eta_s": None, "stopping": False, "code": None, "text": None}, doc
    assert not permit.live(), "the permit of a finished job is dead"
    counts = env.gate.counts()
    assert (counts["start"], counts["end"]) == (1, 1), counts
    assert env.jobs.result_of(OTHER, ex.fp) is None and env.jobs.outcome_of(OTHER) is None
    assert frames == [], "the fake engine decodes nothing"
    # forget drops both, and only for that recording
    env.jobs.forget(RID)
    assert env.jobs.result_of(RID, ex.fp) is None and env.jobs.outcome_of(RID) is None and env.jobs.progress_of(RID) is None


def chk_real_engine(J):
    env = Env(J, small_tone(6.0, amp=0.3, freq=220.0), engine=voice_engine.BaselineEngine)
    with decode_counter() as frames:
        env.start()
    assert sum(frames) == 6 * VW.RATE, f"every frame was decoded exactly once: {sum(frames)}"
    result = env.jobs.result_of(RID, env.examined().fp)
    series = {s["id"]: s for s in result.summary["series"]}
    assert series["sound_level_est"]["min"] == -120.0 and abs(series["sound_level_est"]["max"] - O.sine_dbfs(0.3)) <= 0.1 + 0.005, series["sound_level_est"]
    assert abs(series["pitch_est"]["mean"] - 220.0) <= 220.0 * 0.005 + 0.05 and series["pitch_est"]["n_numbers"] == 20, series["pitch_est"]
    assert env.jobs.progress_of(RID)["state"] == "done"


def chk_failing_engines(J):
    bad = []
    for kind, code in O.FAILURE_CODES.items():
        env = Env(J, small_tone(2.0), engine=lambda kind=kind: O.failing_engine(kind))
        permit = env.permit()
        env.start(permit)
        ex = env.examined()
        doc = env.jobs.progress_of(RID)
        outcome = env.jobs.outcome_of(RID, ex.fp)
        ok = (outcome == J.Outcome("failed", code, ex.fp) and doc["state"] == "failed" and doc["code"] == code and doc["text"] == voice.SENTENCES[code]
              and env.jobs.result_of(RID, ex.fp) is None and not permit.live() and env.jobs.current() is None and cv.check_progress(doc) == []
              and O.CANARY_TEXT not in repr(doc) and cv.check_no_leaks(doc["text"], [env.path.name, env.folder.name]) == []
              and env.counters.opener.opened == env.counters.opener.closed)
        if not ok:
            bad.append((kind, code, doc))
    assert not bad, bad[:3]
    env = Env(J, small_tone(2.0), engine=lambda: O.failing_engine("raise"))
    env.start()
    env.engine = None                                                              # the next engine is a good one: the one before it left nothing behind
    env.start()
    assert env.jobs.progress_of(RID)["state"] == "done" and env.jobs.result_of(RID, env.examined().fp) is not None
    shape = Env(J, small_tone(2.0), engine=lambda: object())                       # an engine that is no engine at all: refused before the thread
    permit = shape.permit()
    refused("engine_invalid", shape.start, permit)
    assert shape.jobs.current() is None and shape.counters.opener.opened == shape.counters.opener.closed and not permit.live(), "the permit of a refused job is ended"
    refused("engine_invalid", shape.start)                                         # (and the place for a job is free again: not a BusyError)


def chk_gate_at_start(J):
    """A replaced file, a withdrawn confirmation, a swap between the request and the start, another place, a permit used twice: each is refused before the engine is made or a sound is decoded."""
    # replaced after authorize
    env = Env(J, small_tone(4.0))
    permit = env.permit()
    env.path.write_bytes(small_tone(4.0, freq=300.0))
    with decode_counter() as frames:
        refused("file_changed", env.start, permit)
    assert (env.made, frames, env.jobs.current()) == (0, [], None) and not permit.live()
    assert env.counters.opener.opened == env.counters.opener.closed, "the file stayed open"
    # the swap is made INSIDE the gate: between authorize and start
    swapped = {"n": 0}

    def swap(name):
        if name == "authorize" and not swapped["n"]:
            swapped["n"] = 1
            env2.path.write_bytes(small_tone(4.0, freq=310.0))
    env2 = Env(J, small_tone(4.0), hook=swap)
    with decode_counter() as frames:
        refused("file_changed", env2.start)
    assert (swapped["n"], env2.made, frames) == (1, 0, []), "the swap between authorize and start must be refused"
    # a confirmation withdrawn between authorize and start
    env3 = Env(J, small_tone(4.0))
    permit3 = env3.permit()
    env3.gate.revoke(RID)
    refused("confirmation_withdrawn", env3.start, permit3)
    assert env3.made == 0 and env3.jobs.current() is None
    # the real path is another one
    env4 = Env(J, small_tone(4.0))
    ex = env4.confirm()
    permit4 = env4.gate.authorize(RID, ex.fp, os.path.join(str(env4.folder), "somewhere else.wav"))
    refused("path_changed", env4.start, permit4)
    assert env4.made == 0
    # the place the permit was made for is ANOTHER FILE INSIDE the voice folder (a copy that kept its date and its bytes would have the same size, time and fingerprint): the real path of
    # the file that is opened now is not that place, so the start is refused (this is the only thing that notices such a swap)
    env4b = Env(J, small_tone(4.0))
    ex = env4b.confirm()
    permit4b = env4b.gate.authorize(RID, ex.fp, os.path.join(env4b.voice_folder, "another_file_in_the_same_folder.wav"))
    with decode_counter() as frames:
        refused("path_changed", env4b.start, permit4b)
    assert (env4b.made, frames, env4b.jobs.current()) == (0, [], None) and not permit4b.live()
    # the file is no longer inside the voice folder it was found in
    env5 = Env(J, small_tone(4.0))
    permit5 = env5.permit()
    elsewhere = case_folder() / "voice"
    refused("path_changed", env5.jobs.start, RID, permit5, str(env5.path), str(elsewhere))
    assert env5.made == 0
    # a permit is used once; the place for a job is free after each refusal
    env6 = Env(J, small_tone(2.0))
    permit6 = env6.permit()
    env6.start(permit6)
    refused("permit_used", env6.start, permit6)
    assert env6.made == 1
    env6.start()                                                                   # a new permit: fine (the first job ended, the place is free)
    assert env6.made == 2 and env6.jobs.progress_of(RID)["state"] == "done"
    # a file that cannot be opened at the start
    env7 = Env(J, small_tone(2.0))
    permit7 = env7.permit()
    def broken(path, mode="rb"):
        raise PermissionError(13, "CANARY-SYSTEM-TEXT", str(path))
    env7.jobs._opener = broken
    refused("file_unreadable", env7.start, permit7)
    assert env7.made == 0 and not permit7.live()
    env7.jobs._opener = env7.opener
    env7.start()
    assert env7.jobs.progress_of(RID)["state"] == "done", "the place was freed after the refusal"


def chk_places_and_links(J):
    """The real path is what the gate compares: a recording folder that is reached through a link starts a job (the place was worked out the same way twice), a file that is swapped for a
    link to another file of the same folder is refused. Skipped quietly when this PC will not make a link."""
    real = case_folder()
    data = small_tone(4.0)
    put(real, "x.wav", data)
    holder = W["root"] / f"alias{W['n']}"
    if not make_link(holder, real):
        return
    try:
        opener = VW.Opener()
        gate = voice.Gate()
        jobs = J.Jobs(gate, engine_factory=lambda: O.FakeEngine(), opener=opener, threaded=False)
        path = holder / "voice" / "x.wav"                                          # the file as the recording's folder names it: through the link
        ex = J.examine(str(path), opener=opener)
        assert ex.problem is None and os.path.normcase(ex.place) == os.path.normcase(os.path.realpath(real / "voice" / "x.wav")), ex
        gate.confirm(RID, ex.fp, voice.CONFIRMATION_VERSION)
        permit = gate.authorize(RID, ex.fp, ex.place)
        jobs.start(RID, permit, str(path), str(holder / "voice"))
        assert jobs.progress_of(RID)["state"] == "done", "a recording that is reached through a link of its folder can be analysed"
        assert opener.opened == opener.closed
    finally:
        try:
            os.rmdir(holder)                                                       # (a junction: removes the link only, never what it points to)
        except OSError:
            pass


def chk_limits_before_decoding(J):
    for label, data, code in (("too long", wb.build_wav([0.0] * 10, rate=8000, data_size=316_800_002), "audio_too_long"), ("too heavy", wb.build_wav([0.0] * 8, rate=96001, channels=2), "work_too_big"),
                              ("rate", wb.build_wav([0.0] * 30, rate=3), "rate_invalid"), ("channels", wb.build_wav([0.0] * 90, rate=8000, channels=9), "channels_invalid")):
        env = Env(J, data)
        with open(env.path, "rb") as handle:
            fp = voice.fingerprint_of(handle)
        env.gate.confirm(RID, fp, voice.CONFIRMATION_VERSION)
        permit = env.gate.authorize(RID, fp, os.path.realpath(env.path))
        with decode_counter() as frames:
            err = refused(code, env.jobs.start, RID, permit, str(env.path), env.voice_folder)
        assert (frames, env.made) == ([], 0), label
        assert not permit.live() and env.jobs.current() is None and env.counters.opener.opened == env.counters.opener.closed, label
        assert cv.check_refusal(err.status, {"error": str(err), "code": err.code}) == [], label


def chk_one_at_a_time(J):
    started, release = threading.Event(), threading.Event()
    env = Env(J, small_tone(2.0), engine=lambda: O.BlockingEngine(started, release), threaded=True)
    try:
        job = env.start()
        assert started.wait(60) and job.thread is not None and job.thread.is_alive()
        assert job.thread.daemon is True, "the thread of a job is a daemon: closing GazeWake in the middle of an analysis must not wait for it"
        assert [t.name for t in threading.enumerate() if t.name == J.THREAD_NAME] == [J.THREAD_NAME]
        permit = env.permit()
        try:
            env.jobs.start(RID, permit, str(env.path), env.voice_folder)
        except J.BusyError:
            pass
        else:
            raise AssertionError("a second job was started while one runs")
        assert env.made == 1 and env.jobs.job_of(RID) is job and env.jobs.job_of(OTHER) is None and env.jobs.current() is job
        release.set()
        assert env.jobs.join(60)
        job.thread.join(60)
        assert [t for t in threading.enumerate() if t.name == J.THREAD_NAME] == [], "the thread of the job is gone"
        assert env.jobs.current() is None and env.jobs.progress_of(RID)["state"] == "done"
        env.start()                                                               # the place is free again (and the blocker is let go at once: release is set)
        assert env.jobs.join(60)
        assert env.made == 2
    finally:
        release.set()
        env.close()
    # a crowd: eight threads ask for the place at the same time, one gets it
    started2, release2 = threading.Event(), threading.Event()
    env2 = Env(J, small_tone(2.0), engine=lambda: O.BlockingEngine(started2, release2), threaded=True)
    try:
        ex = env2.confirm()
        permits = [env2.gate.authorize(RID, ex.fp, ex.place) for _ in range(8)]
        gate_in = threading.Barrier(8)
        won, busy, other = [], [], []

        def go(p):
            gate_in.wait(60)
            try:
                won.append(env2.jobs.start(RID, p, str(env2.path), env2.voice_folder))
            except J.BusyError:
                busy.append(1)
            except BaseException as e:                                             # noqa: BLE001
                other.append(e)
        threads = [threading.Thread(target=go, args=(p,)) for p in permits]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert (len(won), len(busy), other) == (1, 7, []), (len(won), len(busy), other)
        assert env2.made == 1 and started2.wait(60)
    finally:
        release2.set()
        env2.jobs.join(60)
        env2.close()


class Steps:
    """An engine that reports 0.5, waits for the test, then reports 0.9 and notes whether it was told to go on."""
    name = "steps"
    label = "Steps (tests only)"

    def __init__(self):
        self.half, self.go, self.answers = threading.Event(), threading.Event(), []
        self.eta_s = None

    def analyse(self, audio, request, progress):
        progress(0.5)
        self.half.set()
        self.go.wait(60)
        self.answers.append(progress(0.9))
        if not self.answers[-1]:
            raise voice.Cancelled()
        level, above, pitch = O.scripted_values(request.n_frames)
        return voice.EngineResult(request.hop_s, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch})


def chk_stop_and_withdraw(J):
    # a stop: the progress freezes, the engine is told, the outcome is 'cancelled', nothing is kept
    engine = Steps()
    env = Env(J, small_tone(2.0), engine=lambda: engine, threaded=True)
    try:
        job = env.start()
        assert engine.half.wait(60)
        assert job.progress_doc()["fraction"] == 0.5 and env.jobs.cancel(OTHER) is False and env.jobs.cancel(RID) is True
        doc = job.progress_doc()
        assert (doc["state"], doc["stopping"], doc["eta_s"], doc["fraction"]) == ("running", True, None, 0.5) and cv.check_progress(doc) == [], doc
        job.on_progress(0.9)
        assert job.fraction == 0.5, "a job that was asked to stop does not count on, whoever reports"
        engine.go.set()
        assert env.jobs.join(60)
        assert engine.answers == [False], f"the engine was told to go on after the stop: {engine.answers}"
        ex = env.examined()
        assert env.jobs.outcome_of(RID, ex.fp) == J.Outcome("cancelled", "cancelled", ex.fp) and env.jobs.result_of(RID, ex.fp) is None
        assert job.fraction == 0.5, "a stopped job does not count on"
        assert job.stopping() is False and job.progress_doc()["stopping"] is False, "a job that has ended is no longer stopping"
        doc = env.jobs.progress_of(RID)
        assert (doc["state"], doc["code"], doc["text"], doc["fraction"]) == ("cancelled", "cancelled", voice.SENTENCES["cancelled"], 0.0) and cv.check_progress(doc) == [], doc
        assert env.jobs.cancel(RID) is False, "nothing runs"
    finally:
        engine.go.set()
        env.close()
    # a withdrawal: the job stops and leaves NO trace (no result, no outcome, no progress)
    engine = Steps()
    env = Env(J, small_tone(2.0), engine=lambda: engine, threaded=True)
    try:
        env.start()
        assert engine.half.wait(60)
        assert env.jobs.withdraw(OTHER) is False and env.jobs.withdraw(RID) is True
        env.gate.revoke(RID)
        engine.go.set()
        assert env.jobs.join(60)
        assert engine.answers == [False]
        assert env.jobs.outcome_of(RID) is None and env.jobs.progress_of(RID) is None and env.jobs.result_of(RID, env.examined().fp) is None
    finally:
        engine.go.set()
        env.close()
    # the gate's own revoke, with no withdraw: a result that comes back late is thrown away and the outcome says why
    engine = Steps()
    env = Env(J, small_tone(2.0), engine=lambda: engine, threaded=True)
    try:
        env.start()
        assert engine.half.wait(60)
        env.gate.revoke(RID)
        engine.go.set()
        assert env.jobs.join(60)
        ex = env.examined()
        assert env.jobs.outcome_of(RID, ex.fp) is None and env.jobs.progress_of(RID) is None and env.jobs.result_of(RID, ex.fp) is None, "a job whose confirmation is gone leaves no outcome"
    finally:
        engine.go.set()
        env.close()


class WithEta:
    name = "with_eta"
    label = "Reports a time left (tests only)"

    def __init__(self, values):
        self.values, self.half, self.go = list(values), threading.Event(), threading.Event()
        self.eta_s = None

    def analyse(self, audio, request, progress):
        progress(0.25)
        self.half.set()
        self.go.wait(60)
        level, above, pitch = O.scripted_values(request.n_frames)
        return voice.EngineResult(request.hop_s, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch})


def chk_progress_and_eta(J):
    engine = WithEta([])
    env = Env(J, small_tone(2.0), engine=lambda: engine, threaded=True)
    try:
        job = env.start()
        assert engine.half.wait(60)
        for eta, want in ((None, None), (12.34, 12.3), (0, 0.0), (5, 5.0), (-1, None), (math.nan, None), (math.inf, None), ("7", None), (True, None), (3.25e6, 3250000.0)):
            engine.eta_s = eta
            doc = job.progress_doc()
            assert doc["eta_s"] == want and doc["fraction"] == 0.25 and cv.check_progress(doc) == [], (eta, doc)
        engine.eta_s = 9.0
        env.jobs.cancel(RID)
        assert job.progress_doc()["eta_s"] is None, "no time is promised for a job that is stopping"
        engine.go.set()
        assert env.jobs.join(60)
        assert job.progress_doc()["eta_s"] is None
    finally:
        engine.go.set()
        env.close()


def chk_eta_from_the_first_blocks(J):
    """The real engine on a made-up clock that moves one second at every look: the job shows no time left before the engine has had two blocks of sound, and a time left (a number of
    seconds of zero or more) while it still has a block to do."""
    ticks = [0.0]

    def clock():
        ticks[0] += 1.0
        return ticks[0]
    seen = []                                                                       # (blocks decoded so far, the time left that the job's document shows at that moment)
    with decode_counter() as frames:
        class Probe(voice_engine.BaselineEngine):
            def analyse(self, audio, request, progress):
                def watched(fraction):
                    job = env.jobs.current()
                    seen.append((len(frames), job.progress_doc()["eta_s"] if job is not None else "no job"))
                    return progress(fraction)
                return super().analyse(audio, request, watched)
        env = Env(J, small_tone(13.0), engine=lambda: Probe(clock=clock))          # 13 s: blocks of 5 s, 5 s and 3 s
        env.start()
    assert len(frames) == 3 and seen and all(eta != "no job" for _, eta in seen), (len(frames), seen[:3])
    shown = [(n, eta) for n, eta in seen if eta is not None]
    assert shown, "the job never showed a time left"
    assert min(n for n, _ in shown) >= 2, f"a time left was shown after {min(n for n, _ in shown)} block(s): it needs the first two"
    assert all(eta is None for n, eta in seen if n < 2), "a time left before the second block"
    assert all(type(eta) is float and eta >= 0 for _, eta in shown), shown[:3]
    assert env.jobs.progress_of(RID)["eta_s"] is None, "a finished job shows no time left"


def chk_results_kept(J):
    envs = []
    gate = voice.Gate()
    jobs = J.Jobs(gate, engine_factory=lambda: O.FakeEngine(), threaded=False, max_results=2)
    keys = ["a" * 16, "b" * 16, "c" * 16]
    prints = []
    for n, k in enumerate(keys):
        folder = case_folder()
        # three different files: two files made in the same tick of the clock have the same size and time, so only their sound can tell them apart (small_tone(2.0) has NO tone left between
        # its 1 s of silence at each end: three files of pure silence are identical, and the fingerprints of two of them were equal whenever the clock had not moved on)
        path = put(folder, "x.wav", small_tone(4.0, freq=200.0 + 50.0 * n))
        with open(path, "rb") as h:
            fp = voice.fingerprint_of(h)
        assert fp not in prints, "the premise of this check: every file has a fingerprint of its own"
        gate.confirm(k, fp, 1)
        jobs.start(k, gate.authorize(k, fp, os.path.realpath(path)), str(path), str(folder / "voice"))
        prints.append(fp)
        envs.append((folder, path))
    assert [jobs.result_of(k, fp) is not None for k, fp in zip(keys, prints)] == [False, True, True], "only the newest two recordings keep their numbers"
    assert jobs.result_of(keys[2], prints[1]) is None, "numbers belong to one file"
    # a new analysis of a recording drops what it had before: a failing one leaves neither numbers nor an outcome of the old one
    k, fp = keys[2], prints[2]
    folder, path = envs[2]
    jobs._factory = lambda: O.failing_engine("raise")
    gate.confirm(k, fp, 1)
    jobs.start(k, gate.authorize(k, fp, os.path.realpath(path)), str(path), str(folder / "voice"))
    assert jobs.result_of(k, fp) is None and jobs.outcome_of(k, fp) == J.Outcome("failed", "engine_failed", fp)
    jobs.forget(keys[1])
    assert jobs.result_of(keys[1], prints[1]) is None and jobs.outcome_of(keys[1]) is None
    jobs.forget_all()
    assert jobs.outcome_of(k) is None


def chk_reader_failure(J):
    canary = "CANARY-SYSTEM-TEXT"
    opener = VW.FlakyOpener(canary)
    env = Env(J, small_tone(6.0), engine=voice_engine.BaselineEngine, opener=opener)
    permit = env.permit()
    env.start(permit)
    ex = env.examined()
    doc = env.jobs.progress_of(RID)
    assert env.jobs.outcome_of(RID, ex.fp) == J.Outcome("failed", "file_unreadable", ex.fp), doc
    assert doc["text"] == voice.SENTENCES["file_unreadable"] and canary not in repr(doc) and not permit.live()
    assert opener.opened == opener.closed, "the file was left open"


def chk_hammer(J):
    """Four threads ask for everything while jobs run one after the other: no exception, only valid documents."""
    env = Env(J, small_tone(2.0), threaded=True)
    stop = threading.Event()
    problems = []

    def ask():
        while not stop.is_set():
            try:
                for doc in (env.jobs.progress_of(RID), env.jobs.progress_of(OTHER)):
                    if doc is not None and cv.check_progress(doc):
                        problems.append(cv.check_progress(doc))
                env.jobs.job_of(RID), env.jobs.current(), env.jobs.outcome_of(RID), env.jobs.result_of(RID, None)
            except BaseException as e:                                               # noqa: BLE001
                problems.append(repr(e))
    threads = [threading.Thread(target=ask) for _ in range(4)]
    try:
        for t in threads:
            t.start()
        for _ in range(6):
            env.start()
            assert env.jobs.join(60)
    finally:
        stop.set()
        for t in threads:
            t.join(60)
        env.close()
    assert problems == [], problems[:2]


def chk_file_changes_while_the_job_runs(J):
    """Another program writes into the file while the job reads it (Windows allows that): the job stops at the next block with file_changed and keeps nothing. A content change that leaves
    the size and the time alone is found by the fingerprint that is worked out once more before the numbers are stored. A file that does not change gives numbers."""
    data = small_tone(12.0)                                                        # blocks of 5 s, 5 s and 2 s

    def run(change_after_read, engine=None):
        env = Env(J, data, engine=engine or voice_engine.BaselineEngine)
        stat = os.stat(env.path)
        orig_mtime = stat.st_mtime_ns

        def action():
            change_after_read(env, orig_mtime)
        env.opener = opener = Overwriting(action, at=2)
        env.jobs._opener = opener
        with decode_counter() as frames:
            permit = env.permit()
            env.start(permit)
        ex = env.examined()
        return env, ex, frames, permit

    def other_bytes_new_time(env, mtime):
        env.path.write_bytes(small_tone(12.0, freq=330.0))
        os.utime(env.path, ns=(mtime, mtime + 5_000_000_000))

    def other_bytes_same_time(env, mtime):
        env.path.write_bytes(small_tone(12.0, freq=330.0))                         # same length, a different sound all over
        os.utime(env.path, ns=(mtime, mtime))                                      # and the old date put back (a copy that keeps the date)

    # (1) the time moves: stopped before the third block, so that at most two blocks were decoded and nothing is kept
    env, ex_after, frames, permit = run(other_bytes_new_time)
    assert len(frames) == 2, f"the job went on after the file was written to: {len(frames)} blocks decoded"
    doc = env.jobs.progress_of(RID)
    assert (doc["state"], doc["code"], doc["text"]) == ("failed", "file_changed", voice.SENTENCES["file_changed"]), doc
    assert env.jobs.result_of(RID, ex_after.fp) is None and env.jobs.outcome_of(RID, ex_after.fp) is None and env.jobs.current() is None and not permit.live()
    assert env.jobs.outcome_of(RID) == J.Outcome("failed", "file_changed", env.jobs.outcome_of(RID).fp) and cv.check_progress(doc) == [], doc
    assert env.opener.opened == env.opener.closed, "the file stayed open"
    # (1b) the time is put back but the length is not the same: stopped just the same
    def longer_same_time(env, mtime):
        env.path.write_bytes(small_tone(13.0))
        os.utime(env.path, ns=(mtime, mtime))
    envb, exb, framesb, permitb = run(longer_same_time)
    assert len(framesb) == 2 and envb.jobs.progress_of(RID)["code"] == "file_changed" and envb.jobs.result_of(RID, exb.fp) is None and not permitb.live()
    # (2) size and time are the same, the sound is not: the whole job ran, and the numbers are NOT stored for the confirmed file
    env2, ex2, frames2, permit2 = run(other_bytes_same_time)
    assert len(frames2) == 3, "nothing in the size or the time tells the job that the sound changed"
    old_fp = env2.jobs.outcome_of(RID).fp
    assert env2.jobs.outcome_of(RID) == J.Outcome("failed", "file_changed", old_fp), env2.jobs.outcome_of(RID)
    assert env2.jobs.result_of(RID, old_fp) is None and env2.jobs.result_of(RID, ex2.fp) is None and not permit2.live()
    assert env2.jobs.progress_of(RID)["code"] == "file_changed"
    # (3) a file that does not change: numbers (so the two checks above do not refuse everything)
    env3, ex3, frames3, permit3 = run(lambda env, mtime: None)
    assert len(frames3) == 3 and env3.jobs.progress_of(RID)["state"] == "done" and env3.jobs.result_of(RID, ex3.fp) is not None
    # (4) a handle that cannot be asked for its size: a plain file_unreadable, none of the system's words
    env4 = Env(J, data, engine=voice_engine.BaselineEngine)

    def broken_stat(fd):
        raise OSError(13, "CANARY-SYSTEM-TEXT")
    with open(env4.path, "rb") as handle:
        watch = J.FileWatch(handle, env4.examined().fp, stat=broken_stat)
        err = refused("file_unreadable", watch.check)
        assert watch.unreadable and not watch.changed and "CANARY" not in str(err)


def chk_outcomes_kept(J):
    """At most MAX_OUTCOMES recordings keep their outcome: exactly that many keep all of them, one more drops the oldest only."""
    gate = voice.Gate(None, 2 * J.MAX_OUTCOMES)
    jobs = J.Jobs(gate, engine_factory=lambda: O.failing_engine("raise"), threaded=False, max_results=2)
    folder = case_folder()
    path = put(folder, "x.wav", small_tone(1.0))
    rids = [f"{i:016x}" for i in range(J.MAX_OUTCOMES + 1)]
    ex = J.examine(str(path))
    for k, rid in enumerate(rids):
        gate.confirm(rid, ex.fp, voice.CONFIRMATION_VERSION)
        jobs.start(rid, gate.authorize(rid, ex.fp, ex.place), str(path), str(folder / "voice"))
        if k == J.MAX_OUTCOMES - 1:
            assert all(jobs.outcome_of(r) is not None for r in rids[:J.MAX_OUTCOMES]), "exactly MAX_OUTCOMES outcomes: none is dropped"
    assert jobs.outcome_of(rids[0]) is None, "one more than MAX_OUTCOMES: the oldest is dropped"
    assert all(jobs.outcome_of(r) is not None for r in rids[1:]), "and only the oldest"


def chk_close(J):
    engine = Steps()
    env = Env(J, small_tone(2.0), engine=lambda: engine, threaded=True)
    job = env.start()
    assert engine.half.wait(60)
    with mock.patch.object(J, "JOIN_S", 0.05):                                    # (a bound for a job that does not let go: not a measure of anything)
        env.jobs.close()
    assert job.withdrawn and job.cancel_event.is_set() and env.jobs.outcome_of(RID) is None
    engine.go.set()
    assert job.done.wait(60) and engine.answers == [False]
    assert env.jobs.outcome_of(RID) is None and env.jobs.result_of(RID, env.examined().fp) is None, "a closed job leaves nothing, also when it ends after the close"


class Revoked:
    """The real engine, run after the test has withdrawn the confirmation: the reader's guard stops it at its first block."""
    name = "revoked"
    label = "The baseline engine, started late (tests only)"
    eta_s = None

    def __init__(self):
        self.inner, self.at, self.go = voice_engine.BaselineEngine(), threading.Event(), threading.Event()

    def analyse(self, audio, request, progress):
        progress(0.0)
        self.at.set()
        self.go.wait(60)
        return self.inner.analyse(audio, request, progress)


def chk_guard_stops_the_engine(J):
    engine = Revoked()
    env = Env(J, small_tone(2.0), engine=lambda: engine, threaded=True)
    try:
        permit = env.permit()
        env.start(permit)
        assert engine.at.wait(60)
        env.gate.revoke(RID)
        with decode_counter() as frames:
            engine.go.set()
            assert env.jobs.join(60)
        assert frames == [], "a sound was decoded after the confirmation was withdrawn"
        ex = env.examined()
        assert env.jobs.outcome_of(RID, ex.fp) is None and env.jobs.result_of(RID, ex.fp) is None, "no outcome that would say 'please confirm' for ever"
        assert env.counters.opener.opened == env.counters.opener.closed
    finally:
        engine.go.set()
        env.close()


CHECKS = {"eta": chk_eta_from_the_first_blocks, "guard_stops_the_engine": chk_guard_stops_the_engine, "locate": chk_locate, "examine": chk_examine, "numbers": chk_numbers, "success": chk_success, "real_engine": chk_real_engine, "failing_engines": chk_failing_engines,
          "gate_at_start": chk_gate_at_start, "limits": chk_limits_before_decoding, "one_at_a_time": chk_one_at_a_time, "stop_and_withdraw": chk_stop_and_withdraw,
          "progress_and_eta": chk_progress_and_eta, "results_kept": chk_results_kept, "reader_failure": chk_reader_failure, "hammer": chk_hammer, "close": chk_close,
          "places_and_links": chk_places_and_links, "file_changes": chk_file_changes_while_the_job_runs, "outcomes_kept": chk_outcomes_kept}


def module_of(source: str):
    module = types.ModuleType("gazewake.voice_job_mutant")
    module.__dict__["__package__"] = "gazewake"
    exec(compile(source, "voice_job_mutant.py", "exec"), module.__dict__)
    return module


def run_on_mutant(needle: str, replacement: str, check) -> None:
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ResourceWarning)                           # a mutant that leaves a file open is the fault, not news
        try:
            check(module_of(SOURCE.replace(needle, replacement)))
        finally:
            for env in ENVS:
                env.release_engines()
                env.counters.opener.close_all()
                env.opener.close_all()
            ENVS.clear()
            gc.collect()                                                           # (so that the warning of a file that was left open is given here, and ignored here)


MUTATIONS = [
    ("locate", 'if len(found) + outside > 1:', 'if len(found) + outside > 2:'),
    ("locate", 'if not entry.name.lower().endswith(WAV_ENDING):', 'if not entry.name.endswith(WAV_ENDING):'),
    ("locate", 'if seen > MAX_SCAN:', 'if seen > MAX_SCAN + 1:'),
    ("locate", 'if _inside(os.path.realpath(entry.path), real_folder):', 'if True:'),
    ("locate", 'elif entry.is_file():', 'elif True:'),
    ("locate", 'if localpath.is_network_path(folder) or localpath.link_points_to_network(folder):', 'if False:'),
    ("locate", 'if not _inside(real_folder, os.path.realpath(zip_folder)):', 'if False:'),
    ("locate", '    if outside:\n        return Located("unreadable", None, None)\n', ''),
    ("examine", '            voice.check_format(info.rate_hz, info.channels)\n        place', '        place'),
    ("examine", '            fp = voice.fingerprint_of(handle)\n            info', '            fp = voice.fingerprint_of(handle)\n            handle.seek(0)\n            handle.read(10 ** 6)\n            info'),
    ("examine", 'except OSError:\n        problem = Problem("file_unreadable"', 'except ZeroDivisionError:\n        problem = Problem("file_unreadable"'),
    ("examine", '"size_bytes": info.file_size, "notes": list(info.notes), "mark": fp.mark()}', '"size_bytes": info.file_size, "notes": list(info.notes), "mark": fp.digest[:12]}'),
    ("numbers", 'math.fsum(numbers) / len(numbers), track.decimals) if numbers else None})', 'math.fsum(numbers) / (len(numbers) + 1), track.decimals) if numbers else None})'),
    ("numbers", 'starts = [-(-i * n // p) for i in range(p + 1)]', 'starts = [i * n // p for i in range(p + 1)]'),
    ("numbers", 'p = max(1, min(points, n))', 'p = max(1, min(points, n - 1))'),
    ("numbers", 'out = {"points": p, "t_s": [round(starts[i] * validated.hop_s, 3) for i in range(p)]', 'out = {"points": p, "t_s": [round(starts[i] * 0.2 + 0.001, 3) for i in range(p)]'),
    ("success", 'self.gate.end(job.permit)\n        except Exception:                                   # noqa: BLE001\n            pass\n        result = None', 'pass\n        except Exception:                                   # noqa: BLE001\n            pass\n        result = None'),
    ("success", '            job.handle.close()\n        except', '            pass\n        except'),
    ("failing_engines", '                    self._outcomes[job.rid] = Outcome(state, code, job.fp)', '                    self._outcomes[job.rid] = Outcome("done", code, job.fp)'),
    ("success", '                if state == "done":\n                    job.fraction = 1.0', '                if state == "done":\n                    job.fraction = 0.5'),
    ("real_engine", 'validated = voice.run_engine(job.engine, job.audio, job.request, job.permit, progress=job.on_progress, is_cancelled=job.cancel_event.is_set)',
     'validated = job.engine.analyse(job.audio, job.request, job.on_progress)'),
    ("failing_engines", '                state, code = "done", None', '                state, code = "done", None\n                code = "engine_failed" if False else code\n                validated = job.engine.analyse(job.audio, job.request, job.on_progress)'),
    ("failing_engines", 'voice.check_engine_shape(engine)', 'pass'),
    ("failing_engines", 'self.gate.end(permit)\n        with self._lock:\n            self._reserved = False', 'with self._lock:\n            self._reserved = False'),
    ("gate_at_start", 'self.gate.start(permit, fp_now, place_now)', 'pass'),
    ("gate_at_start", 'fp_now = voice.fingerprint_of(handle)', 'fp_now = permit._fp'),
    ("gate_at_start", 'if not _inside(place_now, os.path.realpath(folder)):', 'if False:'),
    ("gate_at_start", '        with self._lock:\n            self._reserved = False\n', '        pass\n'),
    ("gate_at_start", '        except OSError:\n            raise VoiceError("file_unreadable") from None\n        finally:', '        finally:'),
    ("limits", '            voice_engine.check_audio(audio)', '            pass'),
    ("success", 'request = voice.make_request(audio.duration_s, voice.DEFAULT_HOP_S)', 'request = voice.make_request(audio.duration_s, 0.5)'),
    ("one_at_a_time", 'if self._current is not None or self._reserved:', 'if self._current is not None:'),
    ("one_at_a_time", 'if self._current is not None or self._reserved:', 'if False:'),
    ("one_at_a_time", 'self._current, self._reserved, published = job, False, True', 'self._current, self._reserved, published = job, True, True'),
    ("stop_and_withdraw", 'if self.state == "running" and not self.cancel_event.is_set() and fraction > self.fraction:', 'if self.state == "running" and fraction > self.fraction:'),
    ("stop_and_withdraw", '                if not job.withdrawn:\n                    if result', '                if True:\n                    if result'),
    ("stop_and_withdraw", '                state = "cancelled" if code == "cancelled" else "failed"', '                state = "failed"'),
    ("guard_stops_the_engine", '                    elif not job.permit.live():\n                        code = "confirmation_withdrawn"', '                    elif False:\n                        code = "confirmation_withdrawn"'),
    ("guard_stops_the_engine", 'guard=lambda: (voice.require(permit), watch.check()))', 'guard=lambda: watch.check())'),
    ("file_changes", 'guard=lambda: (voice.require(permit), watch.check()))', 'guard=lambda: voice.require(permit))'),
    ("file_changes", 'return info.st_size == self._fp.size and info.st_mtime_ns == self._fp.mtime_ns', 'return info.st_size == self._fp.size'),
    ("file_changes", 'return info.st_size == self._fp.size and info.st_mtime_ns == self._fp.mtime_ns', 'return info.st_mtime_ns == self._fp.mtime_ns'),
    ("file_changes", 'if not job.audio.changed and voice.fingerprint_of(job.handle) != job.fp:', 'if False:'),
    ("file_changes", '                    elif job.audio.changed:\n                        code = "file_changed"', '                    elif False:\n                        code = "file_changed"'),
    ("file_changes", '            self.changed = True\n            raise VoiceError("file_changed")', '            raise VoiceError("file_changed")'),
    ("file_changes", '            if self.unreadable:\n                raise VoiceError("file_unreadable")\n', ''),
    ("gate_at_start", 'place_now = os.path.realpath(path)\n', 'place_now = permit._place\n'),
    ("places_and_links", 'place_now = os.path.realpath(path)\n', 'place_now = path\n'),
    ("one_at_a_time", 'name=THREAD_NAME, daemon=True)', 'name=THREAD_NAME, daemon=False)'),
    ("stop_and_withdraw", '        return self.state == "running" and self.cancel_event.is_set()', '        return self.cancel_event.is_set()'),
    ("outcomes_kept", '                    while len(self._outcomes) > MAX_OUTCOMES:', '                    while len(self._outcomes) >= MAX_OUTCOMES:'),
    ("outcomes_kept", '                    while len(self._outcomes) > MAX_OUTCOMES:', '                    while False:'),
    ("stop_and_withdraw", '            if job is not None:\n                job.withdrawn = True\n        if job is None:', '            if job is not None:\n                pass\n        if job is None:'),
    ("stop_and_withdraw", '        job.cancel_event.set()\n        return True\n\n    def withdraw', '        return True\n\n    def withdraw'),
    ("progress_and_eta", 'if state == "running" and not stopping else None', 'if state == "running" else None'),
    ("eta", 'eta = _clean_eta(getattr(self.engine, "eta_s", None)) if state == "running" and not stopping else None', 'eta = None'),
    ("progress_and_eta", 'if type(x) in (int, float) and math.isfinite(x) and x >= 0:', 'if type(x) in (int, float, bool) and x >= 0:'),
    ("progress_and_eta", 'return round(float(x), 1)', 'return float(x)'),
    ("results_kept", 'while len(self._results) > self._max_results:', 'while False:'),
    ("results_kept", '                self._results.pop(rid, None)\n                self._outcomes.pop(rid, None)\n        except', '                pass\n        except'),
    ("results_kept", 'return result if result is not None and result.fp == fp else None', 'return result'),
    ("results_kept", '            self._results.pop(rid, None)\n            self._outcomes.pop(rid, None)\n\n    def forget_all', '            self._outcomes.pop(rid, None)\n\n    def forget_all'),
    ("reader_failure", '                    if job.audio.read_failed:\n                        code = "file_unreadable"', '                    if False:\n                        code = "file_unreadable"'),
    ("reader_failure", '        except voice_wav.WavError:\n            self._failed = True\n            raise', '        except voice_wav.WavError:\n            raise'),
    ("hammer", '"fraction": 1.0 if outcome.state == "done" else 0.0, "eta_s": None,', '"fraction": 1.0 if outcome.state == "done" else 0.0, "eta_s": 0.0,'),
    ("close", 'job = self.current()\n        if job is not None:\n            job.withdrawn = True\n            job.cancel_event.set()', 'job = self.current()\n        if job is not None:\n            job.cancel_event.set()'),
    ("close", 'job.withdrawn = True\n            job.cancel_event.set()\n            job.done.wait(JOIN_S)', 'job.withdrawn = True\n            job.done.wait(JOIN_S)'),
]


class Checks(unittest.TestCase):
    """Every central check, on the real file."""
    pass


def _make_test(name, fn):
    def test(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", ResourceWarning)
            fn(voice_job)
    test.__name__ = f"test_{name}"
    return test


for _name, _fn in CHECKS.items():
    setattr(Checks, f"test_{_name}", _make_test(_name, _fn))


class Mutations(unittest.TestCase):
    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CHECKS), {name for name, _, _ in MUTATIONS} - set(CHECKS))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]!r}"):
                if name == "places_and_links" and not VW.can_link():
                    continue                                                       # (the check itself does nothing on a PC that makes no link)
                self.assertEqual(SOURCE.count(needle), 1, f"the text to change must occur once in the source (a broken anchor must not count as a mutant that was caught): {needle[:70]!r}")
                try:
                    run_on_mutant(needle, replacement, CHECKS[name])
                except (SyntaxError, NameError, ImportError):
                    raise                                                          # the mutant itself is broken: that is not a check that found it
                except Exception:                                                  # noqa: BLE001 - any failure of the named check is the check finding the change
                    continue
                self.fail(f"the check {name!r} did not notice the change {replacement[:60]!r}")
        leftover = [t for t in threading.enumerate() if t.name == voice_job.THREAD_NAME and t.is_alive()]
        for t in leftover:
            t.join(30)
        self.assertEqual([t.name for t in threading.enumerate() if t.name == voice_job.THREAD_NAME], [], "a mutant left the thread of a job behind")

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CHECKS) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_mutated_copy_is_cut_from_the_real_file(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "voice_job.py").read_text(encoding="utf-8"))
        self.assertEqual(Path(voice_job.__file__).resolve(), (ROOT / "gazewake" / "voice_job.py").resolve())
        mutant = module_of(SOURCE.replace("MAX_RESULTS = 4", "MAX_RESULTS = 5"))
        self.assertEqual((voice_job.MAX_RESULTS, mutant.MAX_RESULTS), (4, 5))
        self.assertIsNot(mutant.Jobs, voice_job.Jobs)


PROCESS_SCRIPT = r"""
import sys, tempfile, threading
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root)); sys.path.insert(0, str(root / "tests"))
import wav_builder as wb
from gazewake import voice, voice_job
folder = Path(sys.argv[2]) / "voice"                                      # (a folder of the test, which removes it: the program made one in %TEMP% and left it there)
folder.mkdir()
path = folder / "x.wav"
path.write_bytes(wb.build_wav(wb.sine(220, 0.3, 4.0, 16000), rate=16000))
started, never = threading.Event(), threading.Event()


class Blocker:
    name, label, eta_s = "blocker", "Waits for ever (tests only)", None

    def analyse(self, audio, request, progress):
        started.set()
        never.wait()


gate = voice.Gate()
jobs = voice_job.Jobs(gate, engine_factory=Blocker, threaded=True)
with open(path, "rb") as h:
    fp = voice.fingerprint_of(h)
gate.confirm("k", fp, voice.CONFIRMATION_VERSION)
jobs.start("k", gate.authorize("k", fp, str(path.resolve())), str(path), str(folder))
assert started.wait(60)
print("running", flush=True)
"""


class ProcessEnd(unittest.TestCase):
    """Closing GazeWake (or Ctrl+C) in the middle of an analysis must not wait for it: the program never calls Jobs.close() at its end, so the thread of a job has to be a daemon."""

    def test_a_process_whose_main_thread_ends_while_a_job_runs_ends_too(self):
        with tempfile.TemporaryDirectory(prefix="gw_voice_end_", ignore_cleanup_errors=True) as scratch:
            done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", PROCESS_SCRIPT, str(ROOT), scratch], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)   # (a guard against a hang: the process ends at once)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr.strip()), (0, "running", ""))


class Words(unittest.TestCase):
    """The sentences of the module, the wording lint and the source guard (the guard of tests/voice_oracle.py reads every voice*.py)."""

    def test_the_source_mentions_nothing_that_is_forbidden_and_the_word_confirm_is_the_only_one_used(self):
        self.assertEqual(O.source_problems(SOURCE, "voice_job.py"), [])
        self.assertNotIn("consent", SOURCE.lower())

    def test_every_string_of_the_module_passes_the_wording_lint_and_the_busy_sentence_is_pinned(self):
        import ast
        strings = [n.value for n in ast.walk(ast.parse(SOURCE)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertEqual(O.wording_problems(strings, where="voice_job.py"), [])
        self.assertEqual(voice_job.BUSY_TEXT, "An analysis is already running. Stop it, or wait until it has finished.")
        self.assertEqual(voice_job.FOLDER_NAME, "voice")

    def test_importing_the_module_starts_nothing_and_makes_nothing(self):
        before = {t.name for t in threading.enumerate()}
        before_files = sorted(os.listdir(W["root"]))
        import importlib
        importlib.reload(voice_job)
        self.assertEqual({t.name for t in threading.enumerate()} - before, set())
        self.assertEqual(sorted(os.listdir(W["root"])), before_files)

    def test_the_numbers_of_the_module(self):
        self.assertEqual((voice_job.MAX_SCAN, voice_job.MAX_RESULTS, voice_job.MAX_OUTCOMES, voice_job.PREVIEW_MAX, voice_job.THREAD_NAME, voice_job.WAV_ENDING),
                         (2000, 4, 256, 600, "gazewake-voice-job", ".wav"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
