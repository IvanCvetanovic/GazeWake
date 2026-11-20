"""The routes of the sound-estimate add-on ("voice", gazewake/api_voice.py), judged two ways.

1. IN THIS PROCESS, on a real HTTP server over loopback with made-up recordings (tests/synthetic.py) and made-up sound files (tests/wav_builder.py): the status document of every state
   (tests/contract_voice.py, written out by hand), THE GATE (the instruments of tests/voice_world.py count the frames the reader decoded, the engines made and the calls of analyse(); before
   a matching confirmation all of them are 0, and a replaced file, a withdrawal and a swap between the request and the start of the job each need a new confirmation), the order in which a
   request is refused, the 45 failing engines of tests/voice_oracle.py, a blocking engine, a stop inside the pitch loop, the numbers of a tone worked out by hand, the file of numbers with its
   offsets (read back through signals.parse_signals and through the real session), the guards of every write route (Origin 403, content type 415, size 413, nothing done before the body is
   read), bodies with lone surrogates, 1e400 and NaN, and that no answer, note, file of numbers or console line holds the canary file name, a path, the id of the recording or the secret address.
2. IN A SEPARATE PROCESS (class RealServer): the real server started as the program starts it (GAZEWAKE_FEATURES names the add-on, a home folder that does not exist), with real threads and
   sockets and the reader and the engine instrumented inside that process: nothing is decoded before the confirmation, every frame once after it, Origin and content type on every write
   route including cancel and forget, nothing leaks into any body, the file of numbers or the console, the program ends quietly with no thread left, and the home folder is never made.

THE CHECKS CAN FAIL. The central checks (the chk_ functions, which take a Kit built on the module that is judged) are run on the real module AND on copies of api_voice.py with one deliberate
fault each (class Mutations); every mutant must be found by the check named for it and every check has a mutant. Pinned: every sentence the module writes, word for word, and the status of every
refusal. EVERYTHING HERE IS MADE UP: no real recording, no real sound. Run:  python -I -B -X utf8 tests/test_voice_routes.py
"""
import contextlib
import gc
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import warnings
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_voice as cv  # noqa: E402
import voice_oracle as O  # noqa: E402
import voice_world as VW  # noqa: E402
import wav_builder as wb  # noqa: E402
from gazewake import api_voice, library, routes, signals, voice, voice_job, voice_wav  # noqa: E402

W: dict = {}
SOURCE = (ROOT / "gazewake" / "api_voice.py").read_text(encoding="utf-8")
NS = 10 ** 9
WRITES = ("confirm", "revoke", "analyse", "cancel", "forget")
# the sentences (pinned word for word: a mutant that says the opposite must not pass)
NOT_CONFIRMED = "Please confirm first that the person in the recording has agreed. Until you do, GazeWake analyses none of the sound."
FILE_CHANGED = "The file is not the one that was confirmed (it was replaced or changed). Please look at the file again and confirm again."
CONFIRMATION_VERSION = "The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again."
WITHDRAWN = "The confirmation was withdrawn before the analysis started. Nothing was analysed. Please confirm again."
SEVERAL_RECORDINGS = ("Several recordings are stored in the same folder, so GazeWake cannot tell which one the audio file belongs to. Nothing was read. "
                      "Put each recording in a folder of its own.")
BAD_BODY = "The request does not have the shape GazeWake expects. Reload the page and try again."
BAD_CONFIRM = "To confirm, send the number of the confirmation text and the mark of the file that was shown."
RUNNING = "The analysis is still running. Stop it first."
NO_RESULT = "There are no numbers to show. Run the analysis first; if the file was replaced, confirm it again."
BUSY = "An analysis is already running. Stop it, or wait until it has finished."
BAD_OFFSET = "The offset must be a number of seconds, at most 24 hours before or after the start of the recording."
NO_FILE = "No audio file was found. Put the participant's WAV file in a folder called voice, next to the recording's zip file."
SEVERAL_FILES = "More than one audio file was found in the folder called voice. Keep only one."


def setUpModule():
    W["tmp"] = tempfile.TemporaryDirectory(prefix="gw_voice_routes_", ignore_cleanup_errors=True)
    W["root"] = Path(W["tmp"].name)
    W["n"] = 0


def tearDownModule():
    W["tmp"].cleanup()


def ok(srv, state=None, rid=None) -> dict:
    """The status of a recording, judged by the contract (and, when `state` is given, in that state)."""
    r = srv.get("", rid)
    assert r.status == 200, r.body
    doc = r.json()
    problems = cv.check_status(doc, state=state)
    assert problems == [], problems
    return doc


def refusal(r, status: int, code: str, text: str | None = None) -> dict:
    body = r.json()
    assert (r.status, body.get("code")) == (status, code), (r.status, body)
    problems = cv.check_refusal(r.status, body)
    assert problems == [], problems
    if text is not None:
        assert body["error"] == text, body["error"]
    return body


class Kit:
    """What a check needs: worlds, servers and counters, all closed afterwards; `mod` is the module that is judged (api_voice, or a copy with a fault)."""

    def __init__(self, mod=None):
        self.mod = mod or api_voice
        self.stack = contextlib.ExitStack()
        self.made: list = []

    def addCleanup(self, fn, *args, **kw):
        self.stack.callback(fn, *args, **kw)

    def world(self, wavs=None, **kw) -> VW.World:
        W["n"] += 1
        return VW.World(W["root"], f"w{W['n']}", wavs, **kw)

    def start(self, wavs=None, *, threaded=False, make=None, gate_hook=None, second_recording=False, **world_kw):
        world = self.world(wavs, **world_kw)
        ctr = VW.Counters(make=make).install(self)
        extra = []
        if second_recording:
            shutil.copy(world.rec / "export.zip", world.rec / "second.zip")
            extra = [library.make_entry(world.rec / "second.zip", label="Recording 2")]
        srv = VW.Srv(self, world, module=self.mod, extra_entries=extra, engine_factory=ctr.engine_factory, opener=ctr.opener, gate_hook=gate_hook, threaded=threaded)
        srv.rid2 = extra[0].rid if extra else None
        self.made.append((world, srv))
        return world, srv, ctr

    def start_two(self, *, threaded=False, make=None):
        """Two recordings in two folders on ONE server (one gate, one place for a job)."""
        a, b = self.world(), self.world()
        ctr = VW.Counters(make=make).install(self)
        srv = VW.Srv(self, [a, b], module=self.mod, engine_factory=ctr.engine_factory, opener=ctr.opener, threaded=threaded)
        self.made.append((a, srv))
        return a, b, srv, ctr

    def close(self):
        try:
            self.stack.close()
        finally:
            problems = []
            for world, srv in self.made:
                problems += srv.leaks(world.secrets() + [O.CANARY_TEXT])
                problems += cv.check_no_leaks([body for *_, body in srv.seen], world.secrets() + [O.CANARY_TEXT])
                problems += [f"console: {line[:80]}" for line in srv.lines if "Traceback" in line]
            assert problems == [], problems[:3]


# =====================================================================================================================
# the central checks
# =====================================================================================================================
def chk_status_documents(kit):
    w, srv, ctr = kit.start(with_voice_folder=False)
    before = w.tree()
    doc = ok(srv, "no_file")
    assert doc["text"] == NO_FILE == voice.STATE_TEXT["no_file"] and doc["file"] is None and doc["problem"] is None
    assert doc["engine"] == {"name": "baseline", "label": "Basic estimate of sound level, sound above the background and pitch (experimental, not validated on real recordings)",
                             "note": "Plain arithmetic, no model. Checked on made-up sound only; it may be wrong on a real recording."}, doc["engine"]
    assert doc["can"] == {"confirm": False, "revoke": False, "analyse": False, "cancel": False, "forget": False, "download": False}
    assert srv.get("/progress").json() == {"version": 1, "state": "none", "fraction": 0.0, "eta_s": None, "stopping": False, "code": None, "text": None}
    assert w.tree() == before and not w.voice.exists(), "asking for the status made a folder or a file"
    w.voice.mkdir()
    ok(srv, "no_file")
    for name in ("notes.txt", "walk.wave", "walk.wav.bak", "walk.mp3", "walk.m4a"):
        (w.voice / name).write_bytes(b"x")
    (w.voice / "folder.wav").mkdir()
    ok(srv, "no_file")
    data = VW.tone_wav(10.0)
    one = w.voice / (VW.CANARY_STEM + ".WAV")
    one.write_bytes(data)
    doc = ok(srv, "needs_confirmation")
    assert doc["text"] == voice.STATE_TEXT["needs_confirmation"] and doc["problem"] is None and doc["outcome"] is None and doc["result"] is None and doc["job"] is None
    f = doc["file"]
    assert {k: v for k, v in f.items() if k != "mark"} == {"seconds": 10.0, "frames": 160000, "rate_hz": 16000, "channels": 1, "bits": 16, "format": "pcm16", "size_bytes": len(data), "notes": []}, f
    assert doc["confirmation"] == {"version": 1, "text": voice.CONFIRMATION_TEXT, "given": False, "changed": False}
    assert doc["can"] == {"confirm": True, "revoke": False, "analyse": False, "cancel": False, "forget": False, "download": False}
    assert doc["experimental"] == "Experimental: not validated on real recordings."
    assert [t["header"] for t in doc["tracks"]] == list(cv.TRACK_HEADERS) and doc["hop_s"] == 0.2 and doc["limits"] == voice.limits()
    assert doc["alignment"]["hint"] == voice.ALIGNMENT_HINT and doc["engine"]["name"] == "baseline"
    assert ok(srv)["file"] == f, "the same file gives the same mark"
    second = w.voice / "second.wav"
    second.write_bytes(data)
    doc = ok(srv, "several_files")
    assert doc["text"] == SEVERAL_FILES and doc["file"] is None and doc["can"]["confirm"] is False
    second.unlink()
    ok(srv, "needs_confirmation")
    # a file that cannot be used: the state is 'unreadable', the problem says why (the sentence of the reader, no name, no path)
    for label, bad, code, status in (("empty", b"", "file_invalid", 400), ("not a sound file", wb.random_bytes(5, 300), "not_wav", 400), ("rf64", wb.rf64_bytes(), "rf64", 400),
                                     ("a video in disguise", wb.container_bytes(), "compressed_container", 400), ("a-law", wb.alaw_wav(), "alaw", 400),
                                     ("3 Hz", wb.build_wav([0.0] * 30, rate=3), "rate_invalid", 400), ("9 channels", wb.build_wav([0.0] * 90, rate=8000, channels=9), "channels_invalid", 400),
                                     ("too heavy", wb.build_wav([0.0] * 8, rate=96001, channels=2), "work_too_big", 413),
                                     ("too long", wb.build_wav([0.0] * 10, rate=8000, data_size=316_800_002), "audio_too_long", 413)):
        one.write_bytes(bad)
        doc = ok(srv, "unreadable")
        assert doc["problem"]["code"] == code and doc["text"] == doc["problem"]["text"] and doc["file"] is None and doc["can"]["confirm"] is False, (label, doc["problem"])
        assert cv.check_no_leaks(doc["problem"]["text"], [VW.CANARY_STEM]) == [], label
        refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12}), status, code)
        refusal(srv.post("/analyse"), status, code)
    assert ok(srv)["problem"]["code"] == "audio_too_long"
    assert ctr.snapshot() == ctr.nothing_happened(), "nothing is decoded and no engine is made by looking"
    # the formats the reader knows (the facts are those of the header)
    one.write_bytes(wb.build_wav(wb.interleave([0.1] * 24000, [0.2] * 24000), kind="float", bits=32, rate=24000, channels=2, extensible=True))
    f = ok(srv, "needs_confirmation")["file"]
    assert (f["format"], f["bits"], f["channels"], f["rate_hz"], f["frames"], f["seconds"]) == ("float32", 32, 2, 24000, 24000, 1.0), f
    one.write_bytes(wb.build_wav([0.1] * 8000, kind="pcm", bits=24, rate=8000))
    f = ok(srv, "needs_confirmation")["file"]
    assert (f["format"], f["seconds"], f["frames"]) == ("pcm24", 1.0, 8000), f
    one.write_bytes(wb.build_wav([0.1] * 8000, rate=8000, drop_bytes=200))
    f = ok(srv, "needs_confirmation")["file"]
    assert f["notes"] and cv.check_no_leaks(f["notes"]) == [], f
    # an unknown recording is the ordinary 404, also for a write that is otherwise fine
    other = "0" * 16
    assert srv.get("", other).status == 404 and srv.post("/cancel", rid=other).status == 404


def chk_several_recordings(kit):
    w, srv, ctr = kit.start(second_recording=True)
    seen = []
    with mock.patch.object(voice_job, "locate", side_effect=lambda *a, **k: seen.append(a) or AssertionError("the folder was listed")):
        for rid in (srv.rid, srv.rid2):
            doc = ok(srv, "several_recordings", rid)
            assert doc["text"] == SEVERAL_RECORDINGS and doc["file"] is None and doc["confirmation"]["given"] is False
            refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12}, rid=rid), 409, "several_recordings", SEVERAL_RECORDINGS)
            refusal(srv.post("/analyse", rid=rid), 409, "several_recordings", SEVERAL_RECORDINGS)
            refusal(srv.get("/result", rid), 409, "several_recordings", SEVERAL_RECORDINGS)
            refusal(srv.get("/sound_estimates.csv", rid), 409, "several_recordings", SEVERAL_RECORDINGS)
    assert seen == [], "the folder of recordings that share a folder must not be listed"
    assert ctr.opener.opened == 0 and ctr.snapshot() == ctr.nothing_happened()
    # two recordings in two folders: each has its own file and its own confirmation
    a, b, srv2, ctr2 = kit.start_two()
    assert ok(srv2, "needs_confirmation", a.rid)["file"]["mark"] != ok(srv2, "needs_confirmation", b.rid)["file"]["mark"], "two files, two marks"
    assert srv2.confirm(a.rid).status == 200
    assert ok(srv2, "ready", a.rid)["state"] == "ready" and ok(srv2, "needs_confirmation", b.rid)["state"] == "needs_confirmation"
    refusal(srv2.post("/analyse", rid=b.rid), 412, "not_confirmed", NOT_CONFIRMED)


def chk_several_recordings_under_two_names(kit):
    """Two zip files in ONE folder that are named through different paths (a junction or a link to the folder): the folder called voice belongs to both, so nothing is read for either.
    Skipped quietly when this PC will not make a link."""
    world = kit.world()
    holder = W["root"] / f"alias{W['n']}"
    if not VW.make_link(holder, world.rec):
        return
    try:
        shutil.copy(world.rec / "export.zip", world.rec / "second.zip")
        alias_entry = library.make_entry(holder / "second.zip", label="Recording 2")
        ctr = VW.Counters().install(kit)
        srv = VW.Srv(kit, world, module=kit.mod, extra_entries=[alias_entry], engine_factory=ctr.engine_factory, opener=ctr.opener, threaded=False)
        kit.made.append((world, srv))
        for rid in (world.rid, alias_entry.rid):
            doc = ok(srv, "several_recordings", rid)
            assert doc["text"] == SEVERAL_RECORDINGS and doc["file"] is None
            refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12}, rid=rid), 409, "several_recordings", SEVERAL_RECORDINGS)
            refusal(srv.post("/analyse", rid=rid), 409, "several_recordings", SEVERAL_RECORDINGS)
        assert ctr.opener.opened == 0 and ctr.snapshot() == ctr.nothing_happened()
    finally:
        try:
            os.rmdir(holder)
        except OSError:
            pass


def chk_gate(kit):
    w, srv, ctr = kit.start()
    nothing = ctr.nothing_happened()
    doc = ok(srv, "needs_confirmation")
    mark = doc["file"]["mark"]
    refusal(srv.post("/analyse"), 412, "not_confirmed", NOT_CONFIRMED)
    assert ctr.snapshot() == nothing, "analyse before a matching confirmation must decode nothing and make no engine"
    assert ctr.opener.bytes_read <= 2 * (voice.MAX_FINGERPRINT_BYTES + 1024), f"{ctr.opener.bytes_read} bytes were read before a confirmation"
    refusal(srv.post("/confirm", {"version": 2, "mark": mark}), 409, "confirmation_version", CONFIRMATION_VERSION)
    refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12}), 409, "file_changed", FILE_CHANGED)
    refusal(srv.post("/confirm", {"version": 10 ** 30, "mark": mark}), 409, "confirmation_version")
    refusal(srv.post("/analyse"), 412, "not_confirmed", NOT_CONFIRMED)
    ok(srv, "needs_confirmation")
    assert ctr.snapshot() == nothing
    r = srv.post("/confirm", {"version": 1, "mark": mark})
    assert r.status == 200 and r.json()["state"] == "ready" and r.json()["confirmation"]["given"] is True and cv.check_status(r.json()) == []
    assert ctr.snapshot() == nothing, "confirming decodes nothing"
    ready = ok(srv, "ready")
    assert ready["can"] == {"confirm": False, "revoke": True, "analyse": True, "cancel": False, "forget": False, "download": False}, ready["can"]
    assert srv.post("/confirm", {"version": 1, "mark": mark}).status == 200, "confirming the same file again is a no-op"
    r = srv.post("/analyse")
    assert r.status == 202, r.body
    srv.finish()
    done = ok(srv, "done")
    assert done["result"]["rows"] == 50 and done["can"]["download"] is True and done["outcome"] == {"state": "done", "code": None, "text": None}
    snap = ctr.snapshot()
    assert (snap["made"], snap["calls"], snap["frames"]) == (1, 1, 160000) and snap["decoded"] >= 1, f"every frame once, one engine: {snap}"
    counts = kit.mod.current().gate.counts()
    assert counts["start"] == 1 and counts["end"] == 1 and counts["refused"] >= 3, counts
    # a replaced file needs a new confirmation: the state, the numbers, the old mark and the analysis all say so
    old_mark = ok(srv)["file"]["mark"]
    w.replace_wav(VW.other_wav(10.0))
    doc = ok(srv, "needs_confirmation")
    assert doc["confirmation"] == {"version": 1, "text": voice.CONFIRMATION_TEXT, "given": False, "changed": True} and doc["result"] is None and doc["file"]["mark"] != old_mark
    refusal(srv.post("/analyse"), 409, "file_changed", FILE_CHANGED)
    refusal(srv.post("/confirm", {"version": 1, "mark": old_mark}), 409, "file_changed", FILE_CHANGED)
    refusal(srv.get("/result"), 409, "no_result", NO_RESULT)
    refusal(srv.get("/sound_estimates.csv"), 409, "no_result", NO_RESULT)
    assert ctr.snapshot() == snap, "a replaced file: nothing decoded, no engine"
    assert srv.confirm().status == 200                                   # confirmed again, not analysed yet: the numbers of the OLD file are not the numbers of this one
    assert ok(srv, "ready")["result"] is None
    refusal(srv.get("/result"), 409, "no_result", NO_RESULT)
    refusal(srv.get("/sound_estimates.csv?offset_s=0"), 409, "no_result", NO_RESULT)
    assert srv.post("/analyse").status == 202
    srv.finish()
    ok(srv, "done")
    # the same size, the same time, other bytes inside: the blocks of the fingerprint tell
    path = w.first_wav()
    mtime = path.stat().st_mtime_ns
    path.write_bytes(VW.tone_wav(10.0, freq=410.0))
    os.utime(path, ns=(mtime, mtime))
    assert path.stat().st_mtime_ns == mtime
    doc = ok(srv, "needs_confirmation")
    assert doc["confirmation"]["changed"] is True and doc["outcome"] is None and doc["result"] is None, "how it ended belongs to the file that was analysed, not to the one that is there now"
    refusal(srv.post("/analyse"), 409, "file_changed", FILE_CHANGED)
    # a withdrawal: the confirmation, the numbers and the progress go; the analysis and the download need a new confirmation
    assert srv.confirm().status == 200 and srv.post("/analyse").status == 202
    srv.finish()
    snap = ctr.snapshot()
    doc = srv.post("/revoke").json()
    assert cv.check_status(doc, state="needs_confirmation") == [] and doc["result"] is None and doc["confirmation"]["given"] is False and doc["can"]["revoke"] is False
    assert srv.get("/progress").json()["state"] == "none"
    refusal(srv.post("/analyse"), 412, "not_confirmed", NOT_CONFIRMED)
    refusal(srv.get("/result"), 409, "no_result", NO_RESULT)
    refusal(srv.get("/sound_estimates.csv"), 409, "no_result", NO_RESULT)
    assert srv.post("/revoke").status == 200, "a second withdrawal is nothing to do"
    assert ctr.snapshot() == snap
    # forgetting drops the numbers but keeps the confirmation
    assert srv.confirm().status == 200 and srv.post("/analyse").status == 202
    srv.finish()
    doc = srv.post("/forget").json()
    assert cv.check_status(doc, state="ready") == [] and doc["result"] is None and doc["confirmation"]["given"] is True and doc["can"]["download"] is False
    refusal(srv.get("/result"), 409, "no_result", NO_RESULT)
    # how an analysis ended belongs to one file: after a failure, a replaced file shows the question again and not the old failure
    assert srv.confirm().status == 200
    ctr.make = lambda: O.failing_engine("raise")
    assert srv.post("/analyse").status == 202
    ok(srv, "failed")
    w.replace_wav(VW.tone_wav(10.0, freq=270.0))
    doc = ok(srv, "needs_confirmation")
    assert doc["outcome"] is None and doc["text"] == voice.STATE_TEXT["needs_confirmation"]


def chk_swap_and_withdrawal_in_the_gate(kit):
    swapped = []
    box = {}

    def hook(name):
        if name == "authorize" and not swapped:
            swapped.append(1)
            box["world"].replace_wav(VW.other_wav(10.0))
    w, srv, ctr = kit.start(gate_hook=hook)
    box["world"] = w
    assert srv.confirm().status == 200
    refusal(srv.post("/analyse"), 409, "file_changed", FILE_CHANGED)
    assert swapped == [1] and ctr.snapshot() == ctr.nothing_happened(), "a swap between the request and the start of the job decodes nothing and makes no engine"
    counts = kit.mod.current().gate.counts()
    assert counts["authorize"] == 1 and counts["start"] == 0 and counts["end"] >= 1, counts
    doc = ok(srv, "needs_confirmation")
    assert doc["confirmation"]["changed"] is True
    refusal(srv.post("/analyse"), 409, "file_changed", FILE_CHANGED)
    # a withdrawal between the request and the start
    holder = {}
    w2, srv2, ctr2 = kit.start(gate_hook=lambda name: holder["svc"].gate.revoke(srv2.rid) if name == "authorize" else None)
    holder["svc"] = kit.mod.current()
    assert srv2.confirm().status == 200
    refusal(srv2.post("/analyse"), 409, "confirmation_withdrawn", WITHDRAWN)
    assert ctr2.snapshot() == ctr2.nothing_happened()
    ok(srv2, "needs_confirmation")


def chk_withdrawal_while_the_job_starts(kit):
    """A second window withdraws the confirmation while Analyse is starting (after the gate said yes, before the job is published). Nothing is decoded; the answer shows the question again
    (needs_confirmation, can.confirm true, no outcome that leads nowhere), and confirming and analysing again works."""
    holder = {}

    def hook(name):
        if name == "start" and not holder.get("done"):
            holder["done"] = True
            svc, rid = holder["svc"], holder["rid"]
            svc.jobs.withdraw(rid)                                         # the three steps of POST revoke
            svc.gate.revoke(rid)
            svc.jobs.forget(rid)
    w, srv, ctr = kit.start(gate_hook=hook)
    holder["svc"], holder["rid"] = kit.mod.current(), srv.rid
    assert srv.confirm().status == 200
    r = srv.post("/analyse")
    assert r.status == 202, (r.status, r.body)
    doc = r.json()
    assert holder.get("done") and cv.check_status(doc, state="needs_confirmation") == [], cv.check_status(doc, state="needs_confirmation")
    assert doc["confirmation"]["given"] is False and doc["can"]["confirm"] is True and doc["can"]["analyse"] is False and doc["outcome"] is None and doc["text"] == voice.STATE_TEXT["needs_confirmation"], doc
    assert ctr.snapshot()["frames"] == 0 and ctr.snapshot()["calls"] == 0, "nothing was decoded and no engine was called after the withdrawal"
    assert ok(srv, "needs_confirmation")["can"]["confirm"] is True
    assert srv.confirm().status == 200
    ok(srv, "ready")
    assert srv.post("/analyse").status == 202
    ok(srv, "done")
    # the confirmation goes while the OUTCOME of the same file stays (the gate dropped the record, or something withdrew it without the route): the status asks the question again, and
    # answering it works; the old outcome is shown again once the file is confirmed, as the last thing that happened to this file
    ctr.make = lambda: O.failing_engine("raise")
    assert srv.post("/analyse").status == 202
    ok(srv, "failed")
    kit.mod.current().gate.revoke(srv.rid)
    doc = ok(srv, "needs_confirmation")
    assert doc["can"]["confirm"] is True and doc["can"]["analyse"] is False and doc["outcome"] is None and doc["text"] == voice.STATE_TEXT["needs_confirmation"], doc
    assert srv.confirm().status == 200
    again = ok(srv, "failed")
    assert again["can"]["analyse"] is True and again["outcome"]["code"] == "engine_failed"
    # numbers whose confirmation is gone are not shown or handed out either; they come back with the confirmation (they are held for the file as long as nobody forgets them)
    ctr.make = None
    assert srv.post("/analyse").status == 202
    ok(srv, "done")
    kit.mod.current().gate.revoke(srv.rid)
    gone = ok(srv, "needs_confirmation")
    assert gone["result"] is None and gone["outcome"] is None and gone["can"]["download"] is False and gone["can"]["confirm"] is True, gone
    refusal(srv.get("/result"), 409, "no_result", NO_RESULT)
    refusal(srv.get("/sound_estimates.csv?offset_s=0"), 409, "no_result", NO_RESULT)
    assert srv.confirm().status == 200
    back = ok(srv, "done")
    assert back["can"]["download"] is True and srv.get("/sound_estimates.csv?offset_s=0").status == 200


def chk_order(kit):
    """The order of the refusals: body, recording, file, confirmation, place for a job."""
    far = "0" * 16
    # the body is read before the recording is looked up and before anything else
    w, srv, ctr = kit.start(with_voice_folder=False)
    assert srv.call("POST", srv.rel("/analyse", far), body="{}", headers={"Content-Type": "application/json", "Origin": "http://evil.example"}).status == 403
    assert srv.post("/analyse", raw="[]", rid=far).status == 400 and srv.post("/analyse", rid=far).status == 404
    refusal(srv.post("/analyse", raw="[]"), 400, "request_invalid", BAD_BODY)
    # the file before the confirmation: no file, two files, a bad file, a file that is too long all beat 'not confirmed'
    refusal(srv.post("/analyse"), 409, "no_file", NO_FILE)
    refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12}), 409, "no_file", NO_FILE)
    w.voice.mkdir()
    (w.voice / "a.wav").write_bytes(VW.tone_wav(4.0))
    (w.voice / "b.wav").write_bytes(VW.tone_wav(4.0))
    refusal(srv.post("/analyse"), 409, "several_files", SEVERAL_FILES)
    (w.voice / "b.wav").unlink()
    (w.voice / "a.wav").write_bytes(wb.random_bytes(1, 300))
    refusal(srv.post("/analyse"), 400, "not_wav")
    (w.voice / "a.wav").write_bytes(wb.build_wav([0.0] * 10, rate=8000, data_size=316_800_002))
    refusal(srv.post("/analyse"), 413, "audio_too_long")
    (w.voice / "a.wav").write_bytes(VW.tone_wav(4.0))
    refusal(srv.post("/analyse"), 412, "not_confirmed", NOT_CONFIRMED)
    assert ctr.snapshot() == ctr.nothing_happened()
    # the same order for EVERY route, the reads and the writes: the body first (Origin 403, content type 415, shape 400), then the recording in the address (an unknown one is the ordinary 404)
    for read in ("", "/progress", "/result", "/sound_estimates.csv"):
        assert srv.get(read, far).status == 404, f"GET {read or 'status'} of an unknown recording must be the ordinary 404"
    for write in WRITES:
        good = {"version": 1, "mark": "0" * 12} if write == "confirm" else {}
        foreign = srv.call("POST", srv.rel("/" + write, far), body=json.dumps(good), headers={"Content-Type": "application/json", "Origin": "http://evil.example"})
        assert foreign.status == 403, (write, foreign.status)
        text = srv.call("POST", srv.rel("/" + write, far), body="{}", headers={"Content-Type": "text/plain", "Origin": srv.origin})
        assert text.status == 415, (write, text.status)
        assert srv.post("/" + write, raw="[]", rid=far).status == 400, write
        assert srv.post("/" + write, good, rid=far).status == 404, f"POST {write}: a good body for an unknown recording is the ordinary 404"
    # the confirmation beats the one place for a job: recording A runs, B is not confirmed (412) or confirmed (409 busy) or has no file (409 no_file)
    started, release = threading.Event(), threading.Event()
    a, b, srv2, ctr2 = kit.start_two(threaded=True, make=lambda: O.BlockingEngine(started, release))
    try:
        assert srv2.confirm(a.rid).status == 200 and srv2.post("/analyse", rid=a.rid).status == 202 and started.wait(60)
        refusal(srv2.post("/analyse", rid=b.rid), 412, "not_confirmed", NOT_CONFIRMED)
        assert srv2.confirm(b.rid).status == 200
        refusal(srv2.post("/analyse", rid=b.rid), 409, "busy", BUSY)
        b.first_wav().unlink()
        refusal(srv2.post("/analyse", rid=b.rid), 409, "no_file", NO_FILE)
    finally:
        release.set()
        srv2.finish()


def chk_running(kit):
    started, release = threading.Event(), threading.Event()
    w, srv, ctr = kit.start(threaded=True, make=lambda: O.BlockingEngine(started, release))
    try:
        assert srv.confirm().status == 200
        r = srv.post("/analyse")
        assert r.status == 202 and started.wait(60)
        doc = r.json()
        assert cv.check_status(doc, state="running") == [] and doc["job"]["state"] == "running" and doc["can"] == {"confirm": False, "revoke": True, "analyse": False, "cancel": True, "forget": False, "download": False}, doc["can"]
        opened = ctr.opener.opened
        doc = ok(srv, "running")                                        # a status while the job runs reads no file
        prog = srv.get("/progress").json()
        assert cv.check_progress(prog) == [] and prog["state"] == "running" and prog["fraction"] == 0.0 and prog["eta_s"] is None, prog
        assert ctr.opener.opened == opened, "the status and the progress of a running job must not open the file"
        assert [t.name for t in threading.enumerate()].count(voice_job.THREAD_NAME) == 1
        counts = kit.mod.current().gate.counts()
        refusal(srv.post("/analyse"), 409, "busy", BUSY)
        after = kit.mod.current().gate.counts()
        assert (after["authorize"], after["end"]) == (counts["authorize"] + 1, counts["end"] + 1), "the permit of a request that found the place taken must be ended"
        refusal(srv.post("/confirm", {"version": 1, "mark": doc["file"]["mark"]}), 409, "job_running", RUNNING)
        refusal(srv.post("/forget"), 409, "job_running", RUNNING)
        refusal(srv.get("/result"), 409, "job_running", RUNNING)
        refusal(srv.get("/sound_estimates.csv"), 409, "job_running", RUNNING)
        doc = srv.post("/cancel").json()
        assert cv.check_status(doc, state="running") == [] and doc["job"]["stopping"] is True and doc["can"]["cancel"] is False and doc["can"]["analyse"] is False, doc["job"]
        refusal(srv.post("/analyse"), 409, "busy", BUSY)                 # the engine does not look at the stop: the place stays taken until it ends
        assert srv.post("/cancel").status == 200
        release.set()
        srv.finish()
        doc = ok(srv, "cancelled")
        assert doc["text"] == voice.SENTENCES["cancelled"] and doc["outcome"] == {"state": "cancelled", "code": "cancelled", "text": voice.SENTENCES["cancelled"]} and doc["can"]["analyse"] is True
        assert doc["can"]["forget"] is True, "the outcome of a stopped analysis can be forgotten"
        assert srv.get("/progress").json()["state"] == "cancelled"
        refusal(srv.get("/result"), 409, "no_result", NO_RESULT)
        assert srv.post("/cancel").status == 200, "nothing to stop is a 200"
        assert srv.post("/analyse").status == 202                        # released: the next job passes at once
        srv.finish()
        ok(srv, "done")
        for t in [t for t in threading.enumerate() if t.name == voice_job.THREAD_NAME]:
            t.join(60)
        assert [t for t in threading.enumerate() if t.name == voice_job.THREAD_NAME] == [], "a thread of the add-on is left"
        # a withdrawal while it runs: no outcome, no numbers
        started.clear()
        release.clear()
        assert srv.post("/analyse").status == 202 and started.wait(60)
        doc = srv.post("/revoke").json()
        assert doc["state"] == "running" and doc["job"]["stopping"] is True
        release.set()
        srv.finish()
        doc = ok(srv, "needs_confirmation")
        assert doc["outcome"] is None and doc["result"] is None and srv.get("/progress").json()["state"] == "none"
    finally:
        release.set()


def chk_failing_engines(kit):
    w, srv, ctr = kit.start({VW.CANARY_STEM + ".wav": VW.tone_wav(4.0)})
    assert srv.confirm().status == 200
    bad = []
    for kind, code in O.FAILURE_CODES.items():
        ctr.make = lambda kind=kind: O.failing_engine(kind)
        r = srv.post("/analyse")
        doc = ok(srv)
        want = voice.SENTENCES[code]
        good = (r.status == 202 and doc["state"] == "failed" and doc["text"] == want and doc["outcome"] == {"state": "failed", "code": code, "text": want}
                and doc["result"] is None and doc["can"]["analyse"] is True and doc["can"]["forget"] is True and doc["can"]["download"] is False and srv.get("/progress").json()["code"] == code
                and O.CANARY_TEXT not in r.text() and "Traceback" not in r.text())
        if not good:
            bad.append((kind, code, doc["state"], doc["outcome"]))
    assert not bad, bad[:3]
    ctr.make = None
    assert srv.post("/analyse").status == 202
    doc = ok(srv, "done")
    assert doc["outcome"]["state"] == "done" and doc["result"]["rows"] == 20
    assert ctr.snapshot()["made"] == len(O.FAILURE_CODES) + 1 and ctr.snapshot()["calls"] == len(O.FAILURE_CODES) + 1


class CancelAt:
    """The baseline engine, except that the n-th time it asks `progress` the page's Stop is pressed first (a request to the cancel route, answered by another thread of the server): the engine then must not be asked again."""

    def __init__(self, srv, n):
        from gazewake import voice_engine
        self.inner, self.srv, self.n = voice_engine.BaselineEngine(), srv, n
        self.name, self.label = self.inner.name, self.inner.label
        self.asked, self.answers, self.fractions = 0, [], []

    def analyse(self, audio, request, progress):
        def watched(fraction):
            self.asked += 1
            self.fractions.append(fraction)
            if self.asked == self.n:
                assert self.srv.post("/cancel").status == 200
            answer = progress(fraction)
            self.answers.append(answer)
            return answer
        return self.inner.analyse(audio, request, watched)


def chk_stop_inside_the_pitch_loop(kit):
    buzz = wb.build_wav(wb.buzz(150.0, 0.3, 4.0, VW.RATE), rate=VW.RATE)
    holder = {}
    w, srv, ctr = kit.start({VW.CANARY_STEM + ".wav": buzz}, make=lambda: holder.setdefault("engine", CancelAt(srv, 4)))
    assert srv.confirm().status == 200
    assert srv.post("/analyse").status == 202
    engine = holder["engine"]
    doc = ok(srv, "cancelled")
    assert engine.answers[-1] is False and engine.answers.count(False) == 1 and engine.asked == 4, (engine.asked, engine.answers)
    assert max(engine.fractions) == 0.0, f"no step was finished when it stopped: {engine.fractions}"
    assert doc["outcome"]["code"] == "cancelled" and doc["result"] is None and doc["can"]["analyse"] is True
    assert ctr.snapshot()["frames"] <= 5 * VW.RATE, "at most the first block of the sound was decoded"


def chk_numbers(kit):
    w, srv, ctr = kit.start()
    assert srv.confirm().status == 200 and srv.post("/analyse").status == 202
    srv.finish()
    doc = ok(srv, "done")
    series = {s["id"]: s for s in doc["result"]["series"]}
    tone = O.sine_dbfs(0.3)
    lv, ab, pi = series["sound_level_est"], series["sound_above_background_est"], series["pitch_est"]
    assert doc["result"]["rows"] == 50 and doc["result"]["duration_s"] == 10.0 and doc["result"]["engine"] == "baseline"
    # 10 s = 2 s of silence, 6 s of a 220 Hz tone at amplitude 0.3, 2 s of silence: 10 + 30 + 10 steps of 0.2 s
    assert lv["min"] == -120.0 and abs(lv["max"] - tone) <= 0.105 and abs(lv["mean"] - (30 * tone + 20 * -120.0) / 50) <= 0.105 + 0.005, lv
    assert (ab["min"], ab["max"]) == (0.0, 1.0) and ab["mean"] == 0.6, ab
    assert pi["n_numbers"] == 30 and abs(pi["min"] - 220.0) <= 1.1 and abs(pi["max"] - 220.0) <= 1.1, pi
    r = srv.get("/result")
    assert r.status == 200
    body = r.json()
    assert cv.check_result(body, 50) == [], cv.check_result(body, 50)
    assert body["series"] == doc["result"]["series"] and body["preview"]["points"] == 50
    col = body["preview"]["series"]
    assert col["sound_level_est"][:10] == [-120.0] * 10 and col["sound_level_est"][40:] == [-120.0] * 10 and all(abs(x - tone) <= 0.105 for x in col["sound_level_est"][10:40])
    assert col["pitch_est"][:10] == [None] * 10 and col["pitch_est"][40:] == [None] * 10 and all(x is not None for x in col["pitch_est"][10:40])
    assert body["preview"]["t_s"][:3] == [0.0, 0.2, 0.4] and body["preview"]["t_s"][-1] == 9.8
    # a long recording is shown in at most 600 points
    long_world, long_srv, long_ctr = kit.start({VW.CANARY_STEM + ".wav": wb.build_wav(wb.silence(130.0, 8000), rate=8000)}, make=lambda: O.FakeEngine())
    assert long_srv.confirm().status == 200 and long_srv.post("/analyse").status == 202
    long_body = long_srv.get("/result").json()
    assert long_body["rows"] == 650 and long_body["preview"]["points"] == 600 and cv.check_result(long_body, 650) == []
    assert long_body["preview"]["t_s"][:2] == [0.0, 0.4] and long_body["preview"]["t_s"][-1] == 129.8, long_body["preview"]["t_s"][-3:]
    # 160,197 frames at 16 kHz are 10.0123125 s: the length is shown to three places, in the status of the file and in the summary of the numbers
    odd_world, odd_srv, odd_ctr = kit.start({VW.CANARY_STEM + ".wav": wb.build_wav(wb.silence(160197 / 16000, 16000), rate=16000)}, make=lambda: O.FakeEngine())
    assert ok(odd_srv, "needs_confirmation")["file"]["seconds"] == 10.012
    assert odd_srv.confirm().status == 200 and odd_srv.post("/analyse").status == 202
    odd_doc = ok(odd_srv, "done")
    assert odd_doc["result"]["duration_s"] == 10.012 and odd_doc["result"]["rows"] == 51 and odd_doc["file"]["seconds"] == 10.012, odd_doc["result"]


def parse_csv(text: str) -> list[list[str]]:
    lines = text.split("\r\n")
    assert lines[-1] == ""
    return [line.split(",") for line in lines[1:-1]]


def chk_csv(kit):
    w, srv, ctr = kit.start(make=lambda: O.FakeEngine())
    assert srv.confirm().status == 200 and srv.post("/analyse").status == 202
    n = 50
    columns = O.scripted_values(n)
    start = w.start_ns
    assert start == synthetic_start()
    cases = (("", None, 0), ("?offset_s=", None, 0), ("?offset_s=0", "sound_estimates.csv", 0), ("?offset_s=1.5", "sound_estimates.csv", 1_500_000_000), ("?offset_s=-2.25", "sound_estimates.csv", -2_250_000_000),
             ("?offset_s=+7", "sound_estimates.csv", 7 * NS), ("?offset_s=.5", "sound_estimates.csv", 500_000_000), ("?offset_s=5.", "sound_estimates.csv", 5 * NS),
             ("?offset_s=1e1", "sound_estimates.csv", 10 * NS), ("?offset_s=86400", "sound_estimates.csv", 86400 * NS), ("?offset_s=-86400", "sound_estimates.csv", -86400 * NS),
             ("?offset_s=0.0000000004", "sound_estimates.csv", 0), ("?offset_s=1&offset_s=abc", "sound_estimates.csv", NS), ("?other=1", None, 0))
    for query, name, offset_ns in cases:
        r = srv.call("GET", srv.rel("/sound_estimates.csv") + query)
        assert r.status == 200, (query, r.body)
        name = name or "sound_estimates_unaligned.csv"
        assert cv.check_csv_response(r.headers, r.body, name=name) == [], (query, cv.check_csv_response(r.headers, r.body, name=name))
        assert O.csv_problems(r.text(), columns=columns, first_ns=start + offset_ns, hop_ms=200) == [], (query, O.csv_problems(r.text(), columns=columns, first_ns=start + offset_ns, hop_ms=200)[:2])
        rows = parse_csv(r.text())
        assert len(rows) == n and [c for c in rows[0][1:]][:2] == ["-90.0", "0.0"] and rows[0][3] == "" and rows[1][3] == "110.0", rows[:2]
    for query in ("?offset_s=abc", "?offset_s=nan", "?offset_s=inf", "?offset_s=-inf", "?offset_s=1e400", "?offset_s=86400.001", "?offset_s=-86400.001", "?offset_s=1_0", "?offset_s=0x10",
                  "?offset_s=%D9%A1%D9%A2", "?offset_s=%ED%A0%80", "?offset_s=%FF", "?offset_s=1%2C5", "?offset_s=--1", "?offset_s=1e", "?offset_s=%20%20x", "?offset_s=" + "9" * 400):
        refusal(srv.call("GET", srv.rel("/sound_estimates.csv") + query), 400, "offset_invalid", BAD_OFFSET)
    # the importer reads it: three 'line' tracks with the hedge in their names; the unaligned file says so in its group
    for query, stem in (("?offset_s=3", "sound_estimates"), ("", "sound_estimates_unaligned")):
        r = srv.call("GET", srv.rel("/sound_estimates.csv") + query)
        parsed = signals.parse_signals(r.body, "UTC", name=stem)
        assert parsed.notes == [] and len(parsed) == 3 and parsed.rows == n, (parsed.notes, len(parsed))
        for track, ident, unit in zip(parsed, cv.TRACK_IDS, ("dBFS", "0-1", "Hz")):
            assert (track.kind, track.label, track.unit, track.id, track.group) == ("line", ident, unit, f"sig_{stem}_{ident}", f"Imported: {stem}"), track
            assert O.name_problems([track.label]) == []
        assert parsed[0].t_ns[0] == start + (3 * NS if query else 0)
    # the round trip: the file in the recording's signals folder is an ordinary signal of the session
    r = srv.call("GET", srv.rel("/sound_estimates.csv") + "?offset_s=3")
    signals_dir = w.rec / "signals"
    signals_dir.mkdir()
    (signals_dir / "sound_estimates.csv").write_bytes(r.body)
    entry = library.make_entry(w.rec / "export.zip", label="Recording 3", signals=(str(signals_dir / "sound_estimates.csv"),))
    w.entry, w.rid = entry, entry.rid
    again = VW.Srv(kit, [w], module=kit.mod, engine_factory=ctr.engine_factory)
    session = again.call("GET", f"api/rec/{entry.rid}/session").json()
    imported = [t for t in session["tracks"] if t["group"] == "Imported: sound_estimates"]
    assert [(t["label"], t["unit"], t["kind"]) for t in imported] == [("sound_level_est", "dBFS", "line"), ("sound_above_background_est", "0-1", "line"), ("pitch_est", "Hz", "line")], imported
    assert contract.check_session(session) == []


def synthetic_start() -> int:
    import synthetic
    return synthetic.START_NS


def chk_guards(kit):
    """Every write route: the Origin and the content type are checked before anything is done (a foreign page cannot confirm, withdraw, start, stop or forget), size and shape too."""
    started, release = threading.Event(), threading.Event()
    w, srv, ctr = kit.start(threaded=True, make=lambda: O.BlockingEngine(started, release))
    try:
        mark = ok(srv)["file"]["mark"]
        foreign = {"Content-Type": "application/json", "Origin": "http://evil.example"}
        for write in WRITES:
            body = json.dumps({"version": 1, "mark": mark}) if write == "confirm" else "{}"
            problems = contract.check_write_route_guarded(lambda m, rel, b, h: srv.call(m, rel, body=b, headers=h), srv.rel("/" + write), srv.origin)
            assert problems == [], problems
        # nothing was done by a request that came from another page: the state of a recording that is confirmed and runs does not move
        for step in ("a recording that is not confirmed", "a recording that is confirmed", "a job that runs", "numbers that are kept"):
            if step == "a recording that is confirmed":
                assert srv.confirm().status == 200
            elif step == "a job that runs":
                assert srv.post("/analyse").status == 202 and started.wait(60)
            elif step == "numbers that are kept":
                release.set()
                srv.finish()
            before = srv.get("").body
            for write in WRITES:
                r = srv.call("POST", srv.rel("/" + write), body=json.dumps({"version": 1, "mark": mark}), headers=foreign)
                assert r.status == 403, (step, write, r.status)
            assert srv.get("").body == before, f"a request from another page changed something ({step})"
        wrong = {"Origin": srv.origin}
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "application/json; charset=latin-1", "multipart/form-data; boundary=x", "application/jsonx", ""):
            for write in WRITES:
                h = {**wrong, **({"Content-Type": ctype} if ctype else {})}
                assert srv.call("POST", srv.rel("/" + write), body="{}", headers=h).status == 415, (ctype, write)
        for write in WRITES:
            assert srv.call("POST", srv.rel("/" + write), body=" " * 1_000_001, headers={"Content-Type": "application/json", "Origin": srv.origin}).status == 413, write
            r = srv.call("GET", srv.rel("/" + write))
            assert r.status == 405 and r.headers["allow"] == "POST", (write, r.status, r.headers.get("allow"))
        for read in ("", "/progress", "/result", "/sound_estimates.csv"):
            r = srv.call("POST", srv.rel(read), body="{}", headers={"Content-Type": "application/json", "Origin": srv.origin})
            assert r.status == 405 and "GET" in r.headers["allow"], (read, r.status)
        assert srv.call("PUT", srv.rel("/analyse"), body="{}", headers={"Content-Type": "application/json", "Origin": srv.origin}).status == 405
    finally:
        release.set()
        srv.finish()


def chk_bodies(kit):
    w, srv, ctr = kit.start()
    mark = ok(srv)["file"]["mark"]
    for write in WRITES:
        for raw in ("[]", "null", "1", '"x"', "true", '{"extra": 1}', '{"\\ud800": 1}'):
            r = srv.post("/" + write, raw=raw)
            refusal(r, 400, "request_invalid", BAD_BODY)
        for raw in ("", "{", "{}x", "NaN", '{"a": NaN}', '{"a": Infinity}', "\xff", "[" * 100_000):
            r = srv.post("/" + write, raw=raw.encode("utf-8", "surrogatepass") if isinstance(raw, str) else raw)
            assert r.status in (400, 411), (write, raw[:20], r.status, r.body[:100])
            assert r.json()["error"] and "Traceback" not in r.text()
    bad = ('{"version": 1}', '{"mark": "%s"}' % mark, '{"version": "1", "mark": "%s"}' % mark, '{"version": 1.0, "mark": "%s"}' % mark, '{"version": true, "mark": "%s"}' % mark,
           '{"version": null, "mark": "%s"}' % mark, '{"version": 1e400, "mark": "%s"}' % mark, '{"version": -1e400, "mark": "%s"}' % mark, '{"version": [1], "mark": "%s"}' % mark,
           '{"version": 1, "mark": 12}' , '{"version": 1, "mark": null}', '{"version": 1, "mark": "\\ud800"}', '{"version": 1, "mark": "\\udfff\\ud800"}', '{"version": 1, "mark": "%s"}' % mark.upper(),
           '{"version": 1, "mark": "%s0"}' % mark, '{"version": 1, "mark": "%s"}' % mark[:-1], '{"version": 1, "mark": "%s"}' % ("9" * 20000), '{"version": 1, "mark": "\\u0000%s"}' % mark[:-1],
           '{"version": 1, "mark": "%s\\n"}' % mark)
    for raw in bad:
        refusal(srv.post("/confirm", raw=raw), 400, "request_invalid", BAD_CONFIRM)
    assert ok(srv, "needs_confirmation")["confirmation"]["given"] is False, "a malformed confirmation confirmed something"
    for raw, code in (('{"version": 0, "mark": "%s"}' % mark, "confirmation_version"), ('{"version": -1, "mark": "%s"}' % mark, "confirmation_version"),
                      ('{"version": 100000000000000000000000000000, "mark": "%s"}' % mark, "confirmation_version"), ('{"version": 1, "mark": "000000000000"}', "file_changed")):
        refusal(srv.post("/confirm", raw=raw), 409, code)
    assert ctr.snapshot() == ctr.nothing_happened()


def chk_leaks_and_failures(kit):
    """No answer, note, file of numbers or console line holds the canary name, a path or an id (Kit.close judges every body that was seen); an unexpected failure is a plain sentence."""
    w, srv, ctr = kit.start()
    assert srv.confirm().status == 200 and srv.post("/analyse").status == 202
    srv.finish()
    for tail in ("", "/progress", "/result", "/sound_estimates.csv", "/sound_estimates.csv?offset_s=2"):
        assert srv.get(tail).status == 200
    srv.post("/revoke")
    (w.voice / "second.wav").write_bytes(VW.tone_wav(4.0))
    assert srv.post("/analyse").status == 409 and srv.post("/confirm", {"version": 1, "mark": "0" * 12}).status == 409 and srv.get("/result").status == 409
    (w.voice / "second.wav").unlink()
    w.first_wav().write_bytes(wb.random_bytes(2, 300))
    assert srv.post("/analyse").status == 400 and srv.post("/confirm", {"version": 1, "mark": "0" * 12}).status == 400 and ok(srv, "unreadable")["problem"]["code"] == "not_wav"
    w.first_wav().write_bytes(VW.tone_wav(10.0))
    seen = [body for *_, body in srv.seen]
    assert cv.check_no_leaks(seen, w.secrets()) == []
    canary = "CANARY-FAILURE-" + str(w.voice)
    with mock.patch.object(voice_job, "locate", side_effect=RuntimeError(canary)):
        r = srv.get("")
    assert r.status == 500 and r.json() == {"error": routes.MESSAGES[500]} and canary not in r.text(), r.body
    assert srv.lines and all(canary not in line and w.voice.name not in line for line in srv.lines) and "RuntimeError" in srv.lines[-1], srv.lines
    srv.lines.clear()
    with mock.patch.object(voice_job, "examine", side_effect=OSError(13, canary, str(w.first_wav()))):
        r = srv.get("")
    assert r.status == 500 and canary not in r.text()
    srv.lines.clear()
    # the console of a normal run holds nothing
    assert srv.get("").status == 200 and srv.lines == []


CHECKS = {"status_documents": chk_status_documents, "several_recordings": chk_several_recordings, "several_under_two_names": chk_several_recordings_under_two_names, "gate": chk_gate, "swap_and_withdrawal": chk_swap_and_withdrawal_in_the_gate, "withdrawal_while_starting": chk_withdrawal_while_the_job_starts,
          "order": chk_order, "running": chk_running, "failing_engines": chk_failing_engines, "stop_inside_the_pitch_loop": chk_stop_inside_the_pitch_loop, "numbers": chk_numbers,
          "csv": chk_csv, "guards": chk_guards, "bodies": chk_bodies, "leaks_and_failures": chk_leaks_and_failures}


class Checks(unittest.TestCase):
    """Every central check, on the real module."""


def _make_test(fn):
    def test(self):
        kit = Kit()
        self.addCleanup(kit.close)
        fn(kit)
    return test


for _name, _fn in CHECKS.items():
    setattr(Checks, f"test_{_name}", _make_test(_fn))


# =====================================================================================================================
# the same checks on copies with one deliberate fault each
# =====================================================================================================================
def module_of(source: str):
    module = types.ModuleType("gazewake.api_voice_mutant")
    module.__dict__["__package__"] = "gazewake"
    exec(compile(source, "api_voice_mutant.py", "exec"), module.__dict__)
    return module


def run_on_mutant(needle: str, replacement: str, check) -> None:
    """Put the routes of a mutated copy in place of the real ones, run `check` on a Kit of the mutated module, and put the real ones back whatever happens."""
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    saved, names = list(routes._ROUTES), set(routes.FEATURES)
    kit = None
    try:
        routes._ROUTES[:] = [r for r in saved if "/voice" not in r.regex.pattern]
        module = module_of(SOURCE.replace(needle, replacement))
        kit = Kit(module)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)
            try:
                check(kit)
                kit.close()                                                          # (the bodies that were seen are judged here: a mutant that leaks must not pass)
            finally:
                gc.collect()
    finally:
        if kit is not None:
            with contextlib.suppress(Exception):
                kit.stack.close()
        routes._ROUTES[:] = saved
        routes.FEATURES.clear()
        routes.FEATURES.update(names)


def guard_drop(route: str, call: str) -> tuple:
    return ("guards", f"def {route}(req: Request) -> Response:\n    _body(req, set())", f"def {route}(req: Request) -> Response:\n    pass")


def swap_body_and_entry(route: str) -> tuple:
    """A mutant that looks the recording up BEFORE it reads the body, in the route function `route` (the two lines of its start are exchanged)."""
    m = re.search(r"(def " + route + r"\(req: Request\) -> Response:\n)(    [^\n]*_body\([^\n]*\n)(    rid = _entry\(req\)\n)", SOURCE)
    assert m, route
    return ("order", m.group(0), m.group(1) + m.group(3) + m.group(2))


def drop_lookup(route: str) -> tuple:
    """A mutant whose route function `route` takes the id from the address without asking whether the recording exists."""
    m = re.search(r"(def " + route + r"\(req: Request\) -> Response:\n(?:    [^\n]*_body\([^\n]*\n)?)    rid = _entry\(req\)\n", SOURCE)
    assert m, route
    return ("order", m.group(0), m.group(1) + '    rid = req.params["rid"]\n')


LINK_CHECKS = {"several_under_two_names"}                                      # checks that need a folder link: their mutants are judged only on a PC that makes one

MUTATIONS = [
    ("several_under_two_names", 'return os.path.normcase(os.path.realpath(folder))', 'return os.path.normcase(os.path.abspath(folder))'),
    ("withdrawal_while_starting", '            if gate_state != "given":\n                outcome = result = None', '            if False:\n                outcome = result = None'),
    ("withdrawal_while_starting", '    if svc.gate.state(rid, view.examined.fp) != "given":\n        raise _refuse(409, NO_RESULT_TEXT, "no_result")', '    if False:\n        raise _refuse(409, NO_RESULT_TEXT, "no_result")'),
    ("failing_engines", '"forget": state in ("done", "failed", "cancelled")', '"forget": state == "done"'),
    swap_body_and_entry("post_confirm"), swap_body_and_entry("post_revoke"), swap_body_and_entry("post_analyse"), swap_body_and_entry("post_cancel"), swap_body_and_entry("post_forget"),
    drop_lookup("get_progress"), drop_lookup("get_result"), drop_lookup("get_csv"), drop_lookup("post_forget"), drop_lookup("post_cancel"), drop_lookup("post_revoke"), drop_lookup("post_confirm"),
    # guards: the body is read first, in every write route
    ("guards", 'body = _body(req, {"version", "mark"})', 'body = {"version": 1, "mark": "0" * 12}'),
    guard_drop("post_revoke", ""), guard_drop("post_analyse", ""), guard_drop("post_cancel", ""), guard_drop("post_forget", ""),
    ("guards", 'def post_cancel(req: Request) -> Response:\n    _body(req, set())                                                             # FIRST\n    rid = _entry(req)\n    svc = current()\n    svc.jobs.cancel(rid)\n    return',
     'def post_cancel(req: Request) -> Response:\n    rid = req.params["rid"]\n    svc = current()\n    svc.jobs.cancel(rid)\n    _body(req, set())\n    return'),
    ("guards", 'def post_forget(req: Request) -> Response:\n    _body(req, set())                                                             # FIRST\n    rid = _entry(req)\n    svc = current()\n    if svc.jobs.job_of(rid) is not None:\n        raise _refuse(409, RUNNING_TEXT, "job_running")\n    svc.jobs.forget(rid)\n',
     'def post_forget(req: Request) -> Response:\n    rid = req.params["rid"]\n    svc = current()\n    svc.jobs.forget(rid)\n    _body(req, set())\n'),
    ("guards", 'def post_revoke(req: Request) -> Response:\n    _body(req, set())                                                             # FIRST\n    rid = _entry(req)\n    svc = current()\n    svc.jobs.withdraw(rid)',
     'def post_revoke(req: Request) -> Response:\n    rid = req.params["rid"]\n    svc = current()\n    svc.gate.revoke(rid)\n    svc.jobs.withdraw(rid)\n    _body(req, set())'),
    # order: the body, the recording, the file, the confirmation, the place
    ("order", 'def post_analyse(req: Request) -> Response:\n    _body(req, set())                                                             # FIRST\n    rid = _entry(req)',
     'def post_analyse(req: Request) -> Response:\n    rid = _entry(req)\n    _body(req, set())'),
    ("order", '    view = _look(svc, req, rid)\n    _need_file(view)\n    try:\n        permit = svc.gate.authorize', '    view = _look(svc, req, rid)\n    try:\n        permit = svc.gate.authorize'),
    ("order", 'except voice_job.BusyError:\n        svc.gate.end(permit)\n        raise _refuse(409, BUSY_TEXT, "busy") from None', 'except voice_job.BusyError:\n        svc.gate.end(permit)\n        raise _refuse(409, BUSY_TEXT + " ", "busy") from None'),
    ("order", 'svc = current()\n    view = _look(svc, req, rid)\n    _need_file(view)\n    try:\n        permit', 'svc = current()\n    if svc.jobs.current() is not None:\n        raise _refuse(409, BUSY_TEXT, "busy")\n    view = _look(svc, req, rid)\n    _need_file(view)\n    try:\n        permit'),
    ("order", '    raise _refuse(409, voice.STATE_TEXT[view.state], view.state)', '    raise _refuse(400, voice.STATE_TEXT[view.state], view.state)'),
    ("order", 'raise _refuse(p.status, p.text, p.code)', 'raise _refuse(409, p.text, p.code)'),
    # the gate
    ("gate", 'svc.gate.confirm(rid, view.examined.fp, version, seen_mark=mark)', 'svc.gate.confirm(rid, view.examined.fp, version)'),
    ("gate", 'svc.gate.confirm(rid, view.examined.fp, version, seen_mark=mark)', 'svc.gate.confirm(rid, view.examined.fp, voice.CONFIRMATION_VERSION, seen_mark=mark)'),
    ("gate", 'permit = svc.gate.authorize(rid, view.examined.fp, view.examined.place)', 'permit = svc.gate.authorize(rid, view.examined.fp, view.examined.place) if False else None'),
    ("gate", '    svc.gate.revoke(rid)\n    svc.jobs.forget(rid)', '    svc.jobs.forget(rid)'),
    ("gate", '    svc.gate.revoke(rid)\n    svc.jobs.forget(rid)', '    svc.gate.revoke(rid)'),
    ("gate", '    svc.jobs.forget(rid)\n    return Response.json(_status(svc, req, rid))\n\n\ndef _numbers_of', '    svc.gate.revoke(rid)\n    return Response.json(_status(svc, req, rid))\n\n\ndef _numbers_of'),
    # (a mutant that asks outcome_of() for the outcome of ANY file is an equivalent one now: the status shows an outcome only under a confirmation of exactly this file, so the gate decides first)
    ("gate", '    result = svc.jobs.result_of(rid, view.examined.fp)\n    if result is None:', '    result = svc.jobs.result_of(rid, view.examined.fp) or next(iter(svc.jobs._results.values()), None)\n    if result is None:'),
    ("gate", 'return {"version": 1, "state": state, "text": text, "experimental": voice.EXPERIMENTAL_TEXT, "problem": problem, "file": facts,\n            "confirmation": {**voice.confirmation_info(), "given": given,',
     'return {"version": 1, "state": state, "text": text, "experimental": voice.EXPERIMENTAL_TEXT, "problem": problem, "file": facts,\n            "confirmation": {**voice.confirmation_info(), "given": True,'),
    ("swap_and_withdrawal", 'permit = svc.gate.authorize(rid, view.examined.fp, view.examined.place)', 'permit = svc.gate.authorize(rid, view.examined.fp, view.examined.place)\n        svc.gate.start(permit, view.examined.fp, view.examined.place)'),
    ("swap_and_withdrawal", 'job = svc.jobs.start(rid, permit, view.located.path, view.located.folder)', 'job = svc.jobs.start(rid, permit, view.located.path, view.located.folder) if False else svc.jobs.start(rid, svc.gate.authorize(rid, view.examined.fp, view.examined.place), view.located.path, view.located.folder)'),
    # the states and the documents
    ("status_documents", 'return View("unreadable" if examined.problem is not None else "found", located, examined)', 'return View("found", located, examined)'),
    ("gate", '"download": state == "done"}', '"download": state in ("done", "ready")}'),
    ("status_documents", 'if problem is not None:\n        text = problem["text"]', 'if False:\n        text = problem["text"]'),
    ("status_documents", '"experimental": voice.EXPERIMENTAL_TEXT, "problem": problem, "file": facts,', '"experimental": "", "problem": problem, "file": facts,'),
    ("status_documents", '"hop_s": voice.DEFAULT_HOP_S,\n            "limits"', '"hop_s": 0.5,\n            "limits"'),
    ("status_documents", 'rid = req.params["rid"]\n    if rid not in req.registry.entries:\n        raise HttpError(404)', 'rid = req.params["rid"]\n    if False:\n        raise HttpError(404)'),
    ("several_recordings", '    if voice.recordings_share_folder(rid, real):', '    if False:'),
    ("several_recordings", 'raise _refuse(409, voice.STATE_TEXT[view.state], view.state)', 'raise _refuse(409, voice.STATE_TEXT[view.state], "unreadable")'),
    # running, stopping, results
    ("running", 'svc.jobs.cancel(rid)\n    return', 'svc.jobs.withdraw(rid)\n    return'),
    ("running", 'def post_confirm(req: Request) -> Response:\n    body = _body(req, {"version", "mark"})                                        # FIRST\n    rid = _entry(req)\n    version, mark = body.get("version"), body.get("mark")\n    if type(version) is not int or type(mark) is not str or MARK_RE.fullmatch(mark) is None:\n        raise _refuse(400, BAD_CONFIRM_TEXT, "request_invalid")\n    svc = current()\n    if svc.jobs.job_of(rid) is not None:\n        raise _refuse(409, RUNNING_TEXT, "job_running")',
     'def post_confirm(req: Request) -> Response:\n    body = _body(req, {"version", "mark"})                                        # FIRST\n    rid = _entry(req)\n    version, mark = body.get("version"), body.get("mark")\n    if type(version) is not int or type(mark) is not str or MARK_RE.fullmatch(mark) is None:\n        raise _refuse(400, BAD_CONFIRM_TEXT, "request_invalid")\n    svc = current()'),
    ("running", '    svc = current()\n    if svc.jobs.job_of(rid) is not None:\n        raise _refuse(409, RUNNING_TEXT, "job_running")\n    svc.jobs.forget(rid)', '    svc = current()\n    svc.jobs.forget(rid)'),
    ("running", 'def _numbers_of(svc: _Service, req: Request, rid: str):\n    """The finished numbers of the file that is there now, or a refusal."""\n    if svc.jobs.job_of(rid) is not None:\n        raise _refuse(409, RUNNING_TEXT, "job_running")\n', 'def _numbers_of(svc: _Service, req: Request, rid: str):\n    """The finished numbers of the file that is there now, or a refusal."""\n'),
    ("running", 'def _status(svc: _Service, req: Request, rid: str) -> dict:\n    job = svc.jobs.job_of(rid)\n    return _build(svc, rid, None if job is not None else _look(svc, req, rid), job)', 'def _status(svc: _Service, req: Request, rid: str) -> dict:\n    job = svc.jobs.job_of(rid)\n    return _build(svc, rid, _look(svc, req, rid), job)'),
    ("running", 'except voice_job.BusyError:\n        svc.gate.end(permit)\n        raise _refuse(409, BUSY_TEXT, "busy") from None', 'except voice_job.BusyError:\n        raise _refuse(409, BUSY_TEXT, "busy") from None'),
    ("failing_engines", 'return Response.json(_build(svc, rid, None, running) if running is job else _status(svc, req, rid), 202)', 'return Response.json(_build(svc, rid, None, running) if running is job else _status(svc, req, rid), 200)'),
    ("failing_engines", 'elif outcome is not None and state in ("failed", "cancelled") and outcome.code:', 'elif False:'),
    ("running", 'if outcome is not None and outcome.state in ("failed", "cancelled"):\n                state = outcome.state', 'if outcome is not None and outcome.state in ("failed", "cancelled"):\n                state = "failed"'),
    ("stop_inside_the_pitch_loop", 'svc.jobs.cancel(rid)\n    return Response.json(_status(svc, req, rid))', 'return Response.json(_status(svc, req, rid))'),
    # numbers and the file of numbers
    ("numbers", 'return Response.json({"version": 1, **result.summary, "tracks": _tracks_doc(), "preview": voice_job.preview(result.validated)})', 'return Response.json({"version": 1, **result.summary, "tracks": _tracks_doc(), "preview": voice_job.preview(result.validated, 60)})'),
    ("numbers", '"tracks": _tracks_doc(), "preview"', '"tracks": _tracks_doc()[:2], "preview"'),
    ("csv", 'if not math.isfinite(x) or abs(x) > voice.MAX_OFFSET_S:', 'if not math.isfinite(x) or abs(x) >= voice.MAX_OFFSET_S:'),
    ("csv", 'if raw is None or raw.strip() == "":\n        return None', 'if raw is None:\n        return None'),
    ("csv", 'x = float(raw) if NUMBER_RE.fullmatch(raw) else math.nan', 'x = float(raw.replace("_", ""))'),
    ("csv", 'NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?")', 'NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\\.[0-9]*)?)(?:[eE][+-]?[0-9]+)?")'),
    ("csv", 'out = voice.to_signals_csv(result.validated, start_ns=start_ns, offset_s=offset)', 'out = voice.to_signals_csv(result.validated, start_ns=start_ns, offset_s=offset or 0.0)'),
    ("csv", 'start_ns = req.session().neon.start_ns', 'start_ns = req.session().neon.start_ns + 1'),
    ("csv", 'return Response.csv(out.text, out.filename)', 'return Response.csv(out.text, voice.CSV_STEM + ".csv")'),
    # nothing of the file in an answer
    ("leaks_and_failures", 'raise _refuse(p.status, p.text, p.code)', 'raise _refuse(p.status, p.text + " " + str(view.located.path), p.code)'),
    ("leaks_and_failures", '"limits": voice.limits(), "can": can}', '"limits": voice.limits(), "can": can, "folder": str(rid)}'),
    ("leaks_and_failures", 'raise _refuse(409, voice.STATE_TEXT[view.state], view.state)', 'raise _refuse(409, voice.STATE_TEXT[view.state] + str(rid), view.state)'),
    # the bodies
    ("bodies", 'if type(body) is not dict or set(body) - allowed:', 'if type(body) is not dict:'),
    ("bodies", 'if type(version) is not int or type(mark) is not str or MARK_RE.fullmatch(mark) is None:', 'if type(mark) is not str or MARK_RE.fullmatch(mark) is None:'),
    ("bodies", 'if type(version) is not int or type(mark) is not str or MARK_RE.fullmatch(mark) is None:', 'if type(version) is not int or type(mark) is not str:'),
    ("bodies", 'MARK_RE = re.compile(r"[0-9a-f]{12}")', 'MARK_RE = re.compile(r"[0-9a-f]{12}", re.I)'),
    ("bodies", 'raise _refuse(400, BAD_BODY_TEXT, "request_invalid")', 'raise _refuse(400, BAD_BODY_TEXT, "bad_request")'),
]


class Mutations(unittest.TestCase):
    """The checks of the routes are worth something only if they can fail."""

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        names = {name for name, _, _ in MUTATIONS}
        checks = CHECKS
        self.assertTrue(names <= set(checks), names - set(checks))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:70]!r}"):
                if name in LINK_CHECKS and not VW.can_link():
                    continue
                self.assertEqual(SOURCE.count(needle), 1, f"the text to change must occur once in the source (a broken anchor must not count as a mutant that was caught): {needle[:70]!r}")
                try:
                    run_on_mutant(needle, replacement, checks[name])
                except (SyntaxError, NameError, ImportError):
                    raise                                                          # the mutant itself is broken: that is not a check that found it
                except Exception:                                                  # noqa: BLE001 - any failure of the named check is the check finding the change
                    continue
                self.fail(f"the check {name!r} did not notice the change {replacement[:60]!r}")

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CHECKS) - {name for name, _, _ in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_mutated_copy_is_cut_from_the_real_file_and_the_real_routes_are_back_afterwards(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "api_voice.py").read_text(encoding="utf-8"))
        self.assertEqual(Path(api_voice.__file__).resolve(), (ROOT / "gazewake" / "api_voice.py").resolve())
        before = sorted(r.regex.pattern for r in routes._ROUTES)
        with self.assertRaises(Exception):
            run_on_mutant('return Response.csv(out.text, out.filename)', 'return Response.csv(out.text, "x.csv")', chk_csv)
        self.assertEqual(sorted(r.regex.pattern for r in routes._ROUTES), before)
        self.assertIn("voice", routes.FEATURES)


# =====================================================================================================================
# the words
# =====================================================================================================================
class Words(unittest.TestCase):
    def test_the_sentences_of_the_module_are_these_ones(self):
        self.assertEqual((api_voice.BAD_BODY_TEXT, api_voice.BAD_CONFIRM_TEXT, api_voice.RUNNING_TEXT, api_voice.NO_RESULT_TEXT, api_voice.BUSY_TEXT),
                         (BAD_BODY, BAD_CONFIRM, RUNNING, NO_RESULT, BUSY))
        self.assertEqual(api_voice.NO_PROGRESS, {"version": 1, "state": "none", "fraction": 0.0, "eta_s": None, "stopping": False, "code": None, "text": None})
        self.assertEqual(voice.STATE_TEXT["no_file"], NO_FILE)
        self.assertEqual(voice.STATE_TEXT["several_files"], SEVERAL_FILES)
        self.assertEqual(voice.SENTENCES["several_recordings"], SEVERAL_RECORDINGS)
        self.assertEqual(voice.SENTENCES["not_confirmed"], NOT_CONFIRMED)
        self.assertEqual(voice.SENTENCES["offset_invalid"], BAD_OFFSET)

    def test_every_string_of_the_module_passes_the_wording_lint_and_the_source_guard(self):
        import ast
        strings = [n.value for n in ast.walk(ast.parse(SOURCE)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertEqual(O.wording_problems(strings, where="api_voice.py"), [])
        self.assertEqual(O.source_problems(SOURCE, "api_voice.py"), [])
        self.assertNotIn("consent", SOURCE.lower())
        for sentence in (BAD_BODY, BAD_CONFIRM, RUNNING, NO_RESULT, BUSY):
            self.assertEqual(O.wording_problems(sentence), [])
            self.assertTrue(cv._sentence(sentence), sentence)

    def test_the_routes_are_exactly_these_and_the_module_registers_only_its_own_feature(self):
        mine = sorted(r.regex.pattern for r in routes._ROUTES if "/voice" in r.regex.pattern)
        rid = r"api/rec/(?P<rid>[0-9a-f]{16})/voice"
        self.assertEqual(mine, sorted([rid, rid + "/progress", rid + "/confirm", rid + "/revoke", rid + "/analyse", rid + "/cancel", rid + "/forget", rid + "/result", rid + r"/sound_estimates\.csv"]))
        methods = {r.regex.pattern.removeprefix(rid): r.methods for r in routes._ROUTES if "/voice" in r.regex.pattern}
        self.assertEqual({k: v for k, v in methods.items() if v != ("POST",)}, {"": ("GET",), "/progress": ("GET",), "/result": ("GET",), r"/sound_estimates\.csv": ("GET",)})
        self.assertEqual(sorted(k for k, v in methods.items() if v == ("POST",)), sorted("/" + w for w in WRITES))

    def test_the_status_codes_of_the_refusals_are_not_403_or_404(self):
        for code, status in voice.STATUS_OF_CODE.items():
            self.assertNotIn(status, (403, 404), code)
        self.assertEqual(sorted({s for s in voice.STATUS_OF_CODE.values()}), [400, 409, 412, 413])


# =====================================================================================================================
# a REAL server in a process of its own
# =====================================================================================================================
DRIVER = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
options = json.loads(sys.argv[2])
from gazewake import library, routes, server, voice_engine, voice_wav
if "voice" not in routes.FEATURES:
    print(json.dumps({"error": "the add-on is not loaded"}), flush=True)
    sys.exit(3)
from gazewake import api_voice
counters = {"blocks": 0, "frames": 0, "made": 0, "calls": 0}
def on_decode(frames):
    counters["blocks"] += 1
    counters["frames"] += frames
voice_wav.decode_hook = on_decode
class Counted(voice_engine.BaselineEngine):
    def analyse(self, audio, request, progress):
        counters["calls"] += 1
        return super().analyse(audio, request, progress)
def factory():
    counters["made"] += 1
    return Counted()
api_voice.configure(engine_factory=factory)
entries = [library.make_entry(options["zip"], label="Recording 1")]
srv = server.GazeWakeServer(entries, annotations_dir=options["notes"])
srv.start_in_thread()
print(json.dumps({"port": srv.server_address[1], "token": srv.token, "rid": entries[0].rid}), flush=True)
import threading
for line in sys.stdin:
    cmd = line.strip()
    if cmd == "counters":
        print(json.dumps(counters), flush=True)
    elif cmd == "idle":
        print(json.dumps({"idle": api_voice.current().jobs.join(120), **counters}), flush=True)
    elif cmd == "quit":
        break
srv.shutdown()
srv.server_close()
api_voice.close_all()
print(json.dumps({"threads": sorted(t.name for t in threading.enumerate() if "voice" in t.name)}), flush=True)
'''


class Process:
    """The program's server in a fresh `python -I` process, the add-on switched on by the environment variable (the real switch), a home folder that does not exist; talked to over HTTP and
    over a pipe (counters, idle, quit)."""

    def __init__(self, case, world: VW.World, home: Path):
        self.home = home
        env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_") and k != "LOCALAPPDATA"}
        env.update({"GAZEWAKE_FEATURES": "voice", "GAZEWAKE_HOME": str(home)})
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", DRIVER, str(ROOT), json.dumps({"zip": str(world.rec / "export.zip"), "notes": str(world.notes)})],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(world.base))
        self.lines: "queue.Queue" = queue.Queue()
        self.errors: list = []
        self.readers = [threading.Thread(target=lambda: [self.lines.put(x) for x in self.proc.stdout], daemon=True), threading.Thread(target=lambda: [self.errors.append(x) for x in self.proc.stderr], daemon=True)]
        for t in self.readers:
            t.start()
        case.addCleanup(self.kill)
        try:
            info = json.loads(self.lines.get(timeout=120).decode("utf-8"))
        except queue.Empty:
            raise AssertionError("the server did not say where it is: " + b"".join(self.errors).decode("utf-8", "replace")[:500]) from None
        assert "port" in info, info
        self.port, self.token, self.rid = info["port"], info["token"], info["rid"]
        self.prefix = f"/t/{self.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"
        self.seen: list = []

    def ask(self, command: str) -> dict:
        self.proc.stdin.write((command + "\n").encode("ascii"))
        self.proc.stdin.flush()
        return json.loads(self.lines.get(timeout=180).decode("utf-8"))

    def call(self, method: str, rel: str, body=None, headers=None) -> VW.Reply:
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            c.request(method, self.prefix + rel, body=body, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
            r = c.getresponse()
            out = VW.Reply(r.status, r.read(), dict(r.getheaders()))
        finally:
            c.close()
        self.seen.append((method, rel, out.status, out.body))
        return out

    def get(self, tail: str = "") -> VW.Reply:
        return self.call("GET", f"api/rec/{self.rid}/voice{tail}")

    def post(self, tail: str, obj=None, raw=None, headers=None) -> VW.Reply:
        body = raw if raw is not None else json.dumps({} if obj is None else obj, separators=(",", ":"))
        return self.call("POST", f"api/rec/{self.rid}/voice{tail}", body=body, headers={"Content-Type": "application/json", "Origin": self.origin, **(headers or {})})

    def status(self) -> dict:
        r = self.get()
        assert r.status == 200, r.body
        return r.json()

    def close(self) -> tuple[int, dict]:
        """The end of the program: returns (exit code, what the driver said about its threads)."""
        last = self.ask("quit")
        self.proc.stdin.close()
        code = self.proc.wait(60)
        return code, last

    def kill(self):
        if self.proc.poll() is None:
            self.proc.kill()
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            with contextlib.suppress(Exception):
                stream.close()
        for t in self.readers:
            t.join(10)


class RealServer(unittest.TestCase):
    def setUp(self):
        W["n"] += 1
        self.world = VW.World(W["root"], f"real{W['n']}", {VW.CANARY_STEM + ".wav": VW.tone_wav(10.0)})
        self.home = self.world.base / "never_made"
        self.p = Process(self, self.world, self.home)

    def test_the_gate_the_numbers_the_guards_and_the_quiet_end_on_a_real_server(self):
        p, w = self.p, self.world
        zero = {"blocks": 0, "frames": 0, "made": 0, "calls": 0}
        doc = p.status()
        self.assertEqual(cv.check_status(doc, state="needs_confirmation"), [])
        refusal(p.post("/analyse"), 412, "not_confirmed", NOT_CONFIRMED)
        self.assertEqual(p.ask("counters"), zero, "analyse before a matching confirmation: the decoder counter and the engine count are 0")
        refusal(p.post("/confirm", {"version": 1, "mark": "0" * 12}), 409, "file_changed", FILE_CHANGED)
        self.assertEqual(p.ask("counters"), zero)
        mark = doc["file"]["mark"]
        self.assertEqual(p.post("/confirm", {"version": 1, "mark": mark}).status, 200)
        self.assertEqual(p.ask("counters"), zero, "confirming decodes nothing")
        # a replaced file needs a new confirmation
        old = w.first_wav().read_bytes()
        w.replace_wav(VW.other_wav(10.0))
        refusal(p.post("/analyse"), 409, "file_changed", FILE_CHANGED)
        self.assertEqual(p.ask("counters"), zero, "a replaced file: nothing decoded")
        w.replace_wav(old)                                               # the first file again, with another time stamp: still another file for the gate
        refusal(p.post("/analyse"), 409, "file_changed", FILE_CHANGED)
        self.assertEqual(p.ask("counters"), zero)
        # a withdrawal needs a new confirmation
        self.assertEqual(p.post("/confirm", {"version": 1, "mark": p.status()["file"]["mark"]}).status, 200)
        self.assertEqual(p.post("/revoke").status, 200)
        refusal(p.post("/analyse"), 412, "not_confirmed", NOT_CONFIRMED)
        self.assertEqual(p.ask("counters"), zero)
        # the real run
        self.assertEqual(p.post("/confirm", {"version": 1, "mark": p.status()["file"]["mark"]}).status, 200)
        self.assertEqual(p.post("/analyse").status, 202)
        done = p.ask("idle")
        self.assertEqual((done["idle"], done["made"], done["calls"], done["frames"]), (True, 1, 1, 160000), "every frame decoded once, one engine")
        doc = p.status()
        self.assertEqual(cv.check_status(doc, state="done"), [])
        csv = p.get("/sound_estimates.csv?offset_s=2.5")
        self.assertEqual(csv.status, 200)
        self.assertEqual(cv.check_csv_response(csv.headers, csv.body, name="sound_estimates.csv"), [])
        parsed = signals.parse_signals(csv.body, "UTC", name="sound_estimates")
        self.assertEqual([(t.kind, t.label) for t in parsed], [("line", i) for i in cv.TRACK_IDS])
        self.assertEqual(len(parsed[0].v), 50)
        unaligned = p.get("/sound_estimates.csv")
        self.assertEqual(unaligned.headers["content-disposition"], 'attachment; filename="sound_estimates_unaligned.csv"')
        self.assertEqual(parsed[0].t_ns[0] - signals.parse_signals(unaligned.body, "UTC", name="sound_estimates_unaligned")[0].t_ns[0], 2_500_000_000)
        # Origin and content type on every write route, also cancel and forget
        for write in WRITES:
            problems = contract.check_write_route_guarded(lambda m, rel, b, h: p.call(m, rel, body=b, headers=h), f"api/rec/{p.rid}/voice/{write}", p.origin)
            self.assertEqual(problems, [], write)
            self.assertEqual(p.call("POST", f"api/rec/{p.rid}/voice/{write}", body="{}", headers={"Content-Type": "text/plain", "Origin": p.origin}).status, 415, write)
        self.assertEqual(p.status()["state"], "done", "requests of another page changed nothing")
        # nothing of the file, the folder, the id or the secret address in any answer, the file of numbers or the console
        secrets = [*w.secrets(), p.token, str(w.base), w.base.name, w.voice.name + os.sep]
        self.assertEqual(cv.check_no_leaks([b for *_, b in p.seen], secrets), [])
        code, last = p.close()
        out = b"".join(p.errors).decode("utf-8", "replace")
        self.assertEqual((code, out), (0, ""), "the program ended with something on its console")
        self.assertEqual(last, {"threads": []}, "a thread of the add-on is left at the end")
        self.assertFalse(self.home.exists(), "the add-on made the home folder")
        self.assertEqual(sorted(p.name for p in w.rec.iterdir()), ["export.zip", "voice"], "the add-on made something next to the recording")
        self.assertEqual(sorted(p.name for p in w.voice.iterdir()), [VW.CANARY_STEM + ".wav"])

    def test_a_swap_between_the_confirmation_and_the_start_of_the_job_needs_a_new_confirmation(self):
        p, w = self.p, self.world
        zero = {"blocks": 0, "frames": 0, "made": 0, "calls": 0}
        self.assertEqual(p.post("/confirm", {"version": 1, "mark": p.status()["file"]["mark"]}).status, 200)
        w.replace_wav(tone_other_size())
        refusal(p.post("/analyse"), 409, "file_changed", FILE_CHANGED)
        doc = p.status()
        self.assertEqual((doc["state"], doc["confirmation"]["given"], doc["confirmation"]["changed"]), ("needs_confirmation", False, True))
        self.assertEqual(p.ask("counters"), zero)
        self.assertEqual(p.post("/confirm", {"version": 1, "mark": doc["file"]["mark"]}).status, 200)
        self.assertEqual(p.post("/analyse").status, 202)
        self.assertTrue(p.ask("idle")["idle"])
        self.assertEqual(p.status()["state"], "done")
        p.close()


def tone_other_size() -> bytes:
    return VW.tone_wav(12.0, freq=330.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
