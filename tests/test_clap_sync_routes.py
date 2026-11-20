"""The routes of the clap search (gazewake/api_clap_sync.py) on a REAL in-process server with synthetic exports whose scene video has a made-up AAC sound track
(built byte by byte by tests/test_audio_track.py, so every expected frame, size and time is known): setup, audio_plan, audio.aac and the POST of the loudness curve.
Run:  python -I -B -X utf8 tests/test_clap_sync_routes.py

The world: recording A (100 frames of sound, 2.13 s, one channel at 48 kHz; the picture is 20 s long, the sound is shorter on purpose), B (a video without a sound
track), C (a video file that is not an MP4 at all), D (the sound has a dropped frame), E (1000 frames of 8,000 bytes: the byte cap), F (the same as A, a second library
entry of the same bytes). INVARIANT, checked around every call that this file makes: the alignment revision and shifts, the annotations and every file below the
test folder (names, sizes, times, small files' bytes) are the same afterwards, and no file is created. A throw-away route that does write something is used to
show that the check can fail. Everything is made up: no recording, no sound, no person.

WHERE A WRITE COULD GO. The folder snapshot sees only the test folder, so the test process is made to live inside it: the temporary-file folder (tempfile.tempdir) and the
working directory of the process are folders below the root, and a stray file there is seen. A write to ANY other place (an absolute path, the real temporary folder, the
user's folder) is seen by an audit hook (sys.addaudithook) that records every open for writing, every created, renamed or removed file or folder and every temporary file,
anywhere, while a route is being called; so is a file that is written and removed again before the call ends (the snapshot cannot see that one).
"""
import base64
import contextlib
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import contract  # noqa: E402
import contract_clap_sync as cc  # noqa: E402
import synthetic  # noqa: E402
from test_audio_track import AudioSpec, build_mp4, make_aus  # noqa: E402
from gazewake import alignment, library, routes, server  # noqa: E402

BM = 1000.0 * 110 / 22050
S = {}                                                # the world, filled by setUpModule
AUS = make_aus(100, seed=4)                           # the sound of A and F: 100 frames of 1024 samples at 48 kHz (21.333 ms each)
BIG_AUS = [bytes([i % 251]) * 8000 for i in range(1000)]
DROP_DELTAS = [1024] * 50 + [2048] + [1024] * 49      # D: frame 50 lasts twice as long (a dropped frame)


def b64(data):
    return base64.b64encode(bytes(data)).decode("ascii")


def served(first, count, aus=AUS):
    return sum(len(a) + 7 for a in aus[first:first + count])


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)


class Live:
    """A running server over library entries."""

    def __init__(self, entries, ann_dir: Path):
        self.entries = list(entries)
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=ann_dir)
        self.srv.start_in_thread()
        self.port, self.base = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"

    def call(self, method, rel, body=None, headers=None) -> Reply:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        c.close()
        return out

    def get(self, rel, headers=None):
        return self.call("GET", rel, headers=headers)

    def post(self, rel, obj=None, raw=None, headers=None):
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        return self.call("POST", rel, body=raw if raw is not None else json.dumps(obj, separators=(",", ":")), headers=h)

    def put(self, rel, obj):
        return self.call("PUT", rel, body=json.dumps(obj), headers={"Content-Type": "application/json", "Origin": self.origin})

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def snapshot(root: Path):
    """Every file and folder below `root`: (size, modified time, and the bytes' hash for files under 300 kB)."""
    out = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            out[rel] = ("dir",)
        else:
            st = path.stat()
            out[rel] = ("file", st.st_size, st.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest() if st.st_size < 300_000 else None)
    return out


WATCH = {"on": False, "writes": []}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_WRITE_EVENTS = ("os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.truncate", "os.chmod", "shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.rmtree", "tempfile.mkstemp",
                 "tempfile.mkdtemp")


def _audit(event, args):
    """Record anything that writes, creates, renames or removes a file or folder while WATCH['on'] (the hook cannot be removed; it does nothing the rest of the time)."""
    if not WATCH["on"]:
        return
    if event == "open":
        path, mode, flags = args[0], args[1], args[2]
        if (isinstance(mode, str) and set(mode) & set("wax+")) or (isinstance(flags, int) and flags & _WRITE_FLAGS):
            WATCH["writes"].append((event, str(path)[:150], mode, flags))
    elif event in _WRITE_EVENTS:
        WATCH["writes"].append((event, str(args[0])[:150]))


sys.addaudithook(_audit)


@contextlib.contextmanager
def watching():
    """The writes (see _audit) made, by any thread of this process, inside the with block: a list that fills while the block runs."""
    WATCH["writes"] = found = []
    WATCH["on"] = True
    try:
        yield found
    finally:
        WATCH["on"] = False


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw clap routes ", ignore_cleanup_errors=True)
    root = Path(tmp.name)
    S["tmp"], S["root"] = tmp, root
    S["outside"] = tempfile.TemporaryDirectory(prefix="gw clap outside ", ignore_cleanup_errors=True)       # a place that the snapshot does not look at (for the control writers)
    S["old_tempdir"], S["old_cwd"] = tempfile.tempdir, os.getcwd()
    (root / "scratch" / "tmp").mkdir(parents=True)
    (root / "scratch" / "cwd").mkdir()
    tempfile.tempdir = str(root / "scratch" / "tmp")                                                    # temporary files and the working directory are inside what is snapshotted
    os.chdir(root / "scratch" / "cwd")
    home = root / "home"
    home.mkdir()
    S["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(home)})
    S["env"].start()
    sound = lambda aus, **kw: build_mp4(AudioSpec(aus, **{"chunks": (6, 5), **kw}))[0]
    videos = {"a": sound(AUS), "b": build_mp4(None)[0], "c": None, "d": sound(make_aus(100, seed=5), deltas=DROP_DELTAS), "e": sound(BIG_AUS, chunks=(40, 30)),
              "f": sound(AUS)}
    exports = {}
    layout = [("SampleWalks/270720/P01", "a"), ("SampleWalks/270721/P02", "b"), ("SampleWalks/270722/P03", "c"), ("SampleWalks/270723/P04", "d"), ("SampleWalks/270724/P05", "e"),
              ("SampleWalks/270725/P06", "f")]
    for where, key in layout:
        folder = root / where / "eyetracker"
        folder.mkdir(parents=True)
        exports[key] = synthetic.build_export_zip(folder / "export.zip", seconds=20, video_bytes=videos[key], deflate=False, seed=len(exports) + 1)
    db = synthetic.build_urban_heat_db(root / "urban_heat.sqlite", export=exports["a"])      # recording A has a wristband database: the Alignment tab has sources to list
    S["db_secrets"] = [str(db.get(k)) for k in ("participant",) if isinstance(db, dict) and db.get(k)]
    entries = list(library.scan(str(root / "SampleWalks"), db_path=str(root / "urban_heat.sqlite")))
    S["live"] = live = Live(entries, root / "notes")
    by_label = {e.label.split(" - ")[0]: e.rid for e in entries}
    S.update(a=by_label["P01"], b=by_label["P02"], c=by_label["P03"], d=by_label["P04"], e=by_label["P05"], f=by_label["P06"], exports=exports)
    r = live.put(f"api/rec/{S['a']}/annotations", {"revision": 0, "items": []})
    assert r.status == 200, r.body
    r = live.put(f"api/rec/{S['a']}/alignment", {"revision": 0, "offsets_s": {}})
    assert r.status == 200, r.body


def setUpModule():
    build_world()


def tearDownModule():
    S["live"].close()
    S["env"].stop()
    os.chdir(S["old_cwd"])                                                                              # (before the folder is removed: a working directory cannot be deleted)
    tempfile.tempdir = S["old_tempdir"]
    S["tmp"].cleanup()
    S["outside"].cleanup()


class WithWorld(unittest.TestCase):
    live: Live

    @classmethod
    def setUpClass(cls):
        cls.live, cls.root = S["live"], S["root"]
        cls.rid_a, cls.rid_b, cls.rid_c, cls.rid_d, cls.rid_e, cls.rid_f = (S[k] for k in "abcdef")
        cls.exports = S["exports"]

    # ---- the invariant
    def state(self):
        out = {"files": snapshot(self.root)}
        for rid in (self.rid_a, self.rid_b):
            out[f"alignment {rid}"] = self.live.get(f"api/rec/{rid}/alignment").body
            out[f"annotations {rid}"] = self.live.get(f"api/rec/{rid}/annotations").body
            out[f"session alignment {rid}"] = self.live.get(f"api/rec/{rid}/session").json()["alignment"]
        return out

    @contextlib.contextmanager
    def unchanged(self):
        self.state()                                                  # a first look may create the folder of a store; the invariant is about what the clap routes do
        before = self.state()
        with watching() as writes:
            yield
        after = self.state()
        self.assertEqual(writes, [], "something wrote, created, renamed or removed a file or folder while the route was being called")
        self.assertEqual(before.keys(), after.keys())
        for k in before:
            self.assertEqual(before[k], after[k], f"{k} changed")

    def get(self, rid, what, headers=None):
        with self.unchanged():
            return self.live.get(f"api/rec/{rid}/clap/{what}", headers)

    def post(self, rid, obj=None, raw=None, headers=None, what="sound"):
        with self.unchanged():
            return self.live.post(f"api/rec/{rid}/clap/{what}", obj, raw, headers)

    def refused(self, r, code, status=400):
        self.assertEqual(r.status, status, r.body[:200])
        self.assertEqual(contract.check_gate_response(r), [])
        self.assertEqual(r.json()["code"], code, r.json())
        self.assertEqual(cc.check_no_identifiers(r.body, rid=self.rid_a, secrets=self.exports["a"]["secrets"], words=[str(self.root)]), [])
        self.assertEqual(cc.check_wording(r.json()), [])
        return r.json()

    def clean(self, r, rid=None):
        self.assertEqual(cc.check_no_identifiers(r.body, rid=rid or self.rid_a, secrets=self.exports["a"]["secrets"], words=[str(self.root), "export.zip"]), [])
        if r.headers.get("content-type", "").startswith("application/json"):
            self.assertEqual(cc.check_wording(r.json()), [])


# =====================================================================================================================
# setup
# =====================================================================================================================
class Setup(WithWorld):
    def test_a_recording_with_sound(self):
        r = self.get(self.rid_a, "setup")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "application/json"))
        d = r.json()
        self.assertEqual(cc.check_setup(d, has_audio=True), [])
        self.assertEqual((d["sample_rate"], d["channels"], d["frame_count"], d["regular_timing"], d["codec"]), (48000, 1, 100, True, "aac-lc"))
        self.assertAlmostEqual(d["start_ms"], 0.0)
        self.assertAlmostEqual(d["end_ms"], 100 * 1024 / 48, places=6)
        self.assertAlmostEqual(d["recording_ms"], 20000.0, delta=60.0)
        self.assertEqual((d["max_window_s"], d["max_bytes"], d["preroll_frames"]), (300, 8_000_000, 2))
        self.clean(r)
        self.assertEqual(r.headers["cache-control"], "no-store")

    def test_a_recording_without_a_sound_track_is_a_result_not_an_error(self):
        d = self.get(self.rid_b, "setup").json()
        self.assertEqual(cc.check_setup(d, has_audio=False), [])
        self.assertEqual((d["has_audio"], d["code"], d["reason"]), (False, "no_audio", "This recording has no sound track that GazeWake can use."))
        self.assertNotIn("sample_rate", d)

    def test_a_video_that_is_not_an_mp4(self):
        r = self.get(self.rid_c, "setup")
        self.assertEqual(r.status, 200)
        d = r.json()
        self.assertEqual(cc.check_setup(d, has_audio=False), [])
        self.assertEqual(d["code"], "damaged")
        self.clean(r, self.rid_c)

    def test_the_rules_the_page_needs_are_in_the_answer(self):
        d = self.get(self.rid_a, "setup").json()
        self.assertEqual((d["piece_s"], d["overlap_s"], d["warmup_s"], d["tail_s"], d["settle_ms"], d["merge_ms"], d["max_candidates"]), (120, 2.5, 2, 0.5, 100, 150, 30))
        self.assertEqual(d["envelope"]["sample_rate"], 22050)
        self.assertEqual(d["offset_note"], "Audio-to-video offset of this recording: not measured.")
        for sentence in ("reads the sound track", "does not play the sound", "does not store it"):
            self.assertIn(sentence, d["statement"])

    def test_the_sources_of_the_alignment_tab_without_ids(self):
        r = self.get(self.rid_a, "setup")
        d = r.json()
        want = [{"source": s["source"], "label": s["label"]} for s in self.live.get(f"api/rec/{self.rid_a}/alignment").json()["sources"]]
        self.assertGreaterEqual(len(want), 1, "the test world must have at least one source, or this test cannot fail")
        self.assertEqual(d["sources"], want)
        self.assertEqual(cc.check_setup(d, has_audio=True), [])
        self.clean(r)
        self.assertEqual(self.get(self.rid_b, "setup").json()["sources"], [])                  # a recording without the database has none

    def test_the_session_lists_the_feature(self):
        self.assertIn("clap_sync", self.live.get(f"api/rec/{self.rid_a}/session").json()["features"])

    def test_an_unknown_recording_is_the_ordinary_404(self):
        for what in ("setup", "audio_plan?from_ms=0&to_ms=1000", "audio.aac?first_au=0&n_au=1"):
            r = self.live.get(f"api/rec/{'0' * 16}/clap/{what}")
            self.assertEqual(r.status, 404, what)
        r = self.live.post(f"api/rec/{'0' * 16}/clap/sound", {})
        self.assertEqual(r.status, 404)

    def test_other_methods_and_other_names(self):
        r = self.live.call("POST", f"api/rec/{self.rid_a}/clap/setup", body="{}", headers={"Content-Type": "application/json", "Origin": self.live.origin})
        self.assertEqual(r.status, 405)
        r = self.live.get(f"api/rec/{self.rid_a}/clap/sound")
        self.assertEqual((r.status, r.headers.get("allow")), (405, "POST"))
        for name in ("clap/", "clap/other", "clap/setup/", "clap/audio-aac", "clap/audioXaac", "clap_sync/setup", "clap"):
            self.assertEqual(self.live.get(f"api/rec/{self.rid_a}/{name}").status, 404, name)

    def test_a_head_request_answers_like_the_get_without_a_body(self):
        g = self.live.get(f"api/rec/{self.rid_a}/clap/setup")
        h = self.live.call("HEAD", f"api/rec/{self.rid_a}/clap/setup")
        self.assertEqual((h.status, h.body, h.headers["content-length"]), (200, b"", str(len(g.body))))


# =====================================================================================================================
# audio_plan
# =====================================================================================================================
class Plan(WithWorld):
    def plan(self, rid, a, b):
        return self.get(rid, f"audio_plan?from_ms={a}&to_ms={b}")

    def test_a_window_inside_the_sound_worked_out_by_hand(self):
        # 100 ms .. 200 ms = samples 4800 .. 9600 -> frames 4 .. 9; two frames of pre-roll in front: 2 .. 9 (8 frames, 4096 bytes of audio in all + 7 per frame)
        r = self.plan(self.rid_a, 100, 200)
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        self.assertEqual(cc.check_plan(d, n_au=8), [])
        self.assertEqual((d["first_au"], d["n_au"], d["preroll_au"], d["bytes"]), (2, 8, 2, served(2, 8)))
        self.assertAlmostEqual(d["start_ms"], 2048 / 48, places=6)
        self.assertAlmostEqual(d["window_start_ms"], 4096 / 48, places=6)
        self.assertAlmostEqual(d["end_ms"], 10240 / 48, places=6)
        self.assertAlmostEqual(d["stretch"], 1.0, places=9)
        self.assertEqual((d["from_ms"], d["to_ms"], d["clamped"], d["outside"], d["timing_gap"], d["sample_rate"], d["channels"], d["notes"]), (100.0, 200.0, False, None, False, 48000, 1, []))
        self.clean(r)

    def test_the_end_is_exclusive_and_the_start_inclusive(self):
        d = self.plan(self.rid_a, 0, 21.333333333).json()                    # ends before frame 1 starts (1024 samples = 21.3333.. ms): frame 0 only
        self.assertEqual((d["first_au"], d["n_au"], d["preroll_au"]), (0, 1, 0))
        d = self.plan(self.rid_a, 21.3334, 42.0).json()                      # starts inside frame 1
        self.assertEqual((d["first_au"], d["n_au"], d["preroll_au"]), (0, 2, 1))

    def test_a_window_that_reaches_past_the_end_is_cut_and_says_so(self):
        d = self.plan(self.rid_a, 2000, 3000).json()                         # frame 93 starts at 1984 ms; the last frame is 99
        self.assertEqual(cc.check_plan(d, n_au=9), [])
        self.assertEqual((d["first_au"], d["clamped"]), (91, True))
        self.assertEqual(d["notes"], ["The stretch reaches beyond the sound track, so only the part inside it is read."])

    def test_a_window_wholly_outside_is_a_normal_answer(self):
        for a, b, where in ((-5000, -1000, "before"), (100000, 100500, "after"), (2200, 2300, "after")):
            r = self.plan(self.rid_a, a, b)
            self.assertEqual(r.status, 200, (a, b))
            d = r.json()
            self.assertEqual(cc.check_plan(d, n_au=0), [], (a, b))
            self.assertEqual((d["outside"], d["bytes"]), (where, 0))
            self.assertEqual(d["notes"], ["There is no sound track in that stretch of the recording."])

    def test_a_dropped_frame_is_flagged_in_plain_words(self):
        r = self.plan(self.rid_d, 1000, 1300)                                # frames 44 .. 59, the gap at frame 50 (audio_track.py has the arithmetic: 12 ms)
        d = r.json()
        self.assertEqual((d["first_au"], d["n_au"], d["timing_gap"]), (44, 16, True))
        self.assertAlmostEqual(d["drift_ms"], 576 / 48, places=6)
        self.assertEqual(d["notes"], ["The time stamps of the sound track show a gap or a jump inside this stretch, so times found in it may be off by a few milliseconds or more."])
        self.assertEqual(cc.check_plan(d, n_au=16), [])
        self.assertEqual(self.plan(self.rid_d, 1500, 1700).json()["notes"], [])

    def test_exactly_300_seconds_pass_and_a_millisecond_more_does_not(self):
        r = self.plan(self.rid_a, 0, 300000)
        self.assertEqual((r.status, r.json()["clamped"], r.json()["n_au"]), (200, True, 100))
        self.refused(self.plan(self.rid_a, 0, 300000.001), "window_too_long")

    def test_a_request_that_is_not_a_window_is_a_400_with_a_code(self):
        for query in ("", "from_ms=0", "to_ms=1000", "from_ms=&to_ms=", "from_ms=abc&to_ms=1000", "from_ms=0&to_ms=nan", "from_ms=inf&to_ms=5", "from_ms=0&to_ms=1e999",
                      "from_ms=0&to_ms=-inf", "from_ms=1e13&to_ms=1e13", "from_ms=0x10&to_ms=20"):
            d = self.refused(self.get(self.rid_a, "audio_plan" + ("?" + query if query else "")), "bad_window")
            self.assertTrue(d["error"].endswith("."), query)
        for a, b in ((1000, 1000), (1000, 500)):
            self.refused(self.plan(self.rid_a, a, b), "bad_window")

    def test_no_sound_is_a_400_never_a_404(self):
        d = self.refused(self.plan(self.rid_b, 0, 1000), "no_audio")
        self.assertEqual(d["error"], "This recording has no sound track that GazeWake can use.")
        self.refused(self.plan(self.rid_c, 0, 1000), "damaged")


# =====================================================================================================================
# audio.aac
# =====================================================================================================================
class Audio(WithWorld):
    def aac(self, rid, first, n, headers=None):
        return self.get(rid, f"audio.aac?first_au={first}&n_au={n}", headers)

    def test_the_planned_frames_come_back_as_a_whole_adts_stream(self):
        plan = self.get(self.rid_a, "audio_plan?from_ms=100&to_ms=200").json()
        r = self.aac(self.rid_a, plan["first_au"], plan["n_au"])
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers["content-type"], "audio/aac")
        self.assertEqual(r.headers["content-length"], str(plan["bytes"]))
        self.assertEqual(len(r.body), plan["bytes"])
        self.assertEqual(cc.check_aac_body(r.body, n_frames=8, payloads=AUS[2:10], freq_index=3, channels=1), [])
        self.assertEqual(r.headers["cache-control"], "no-store")                         # nothing is kept by the browser's cache
        self.assertNotIn("accept-ranges", r.headers)
        self.assertNotIn("content-range", r.headers)

    def test_every_frame_of_the_sound_in_one_piece(self):
        r = self.aac(self.rid_a, 0, 100)
        self.assertEqual(cc.check_aac_body(r.body, n_frames=100, payloads=AUS, freq_index=3, channels=1), [])
        r = self.aac(self.rid_a, 99, 1)
        self.assertEqual(cc.check_aac_body(r.body, n_frames=1, payloads=AUS[99:]), [])
        r = self.aac(self.rid_f, 0, 100)                                                 # the same bytes as another library entry
        self.assertEqual(cc.check_aac_body(r.body, n_frames=100, payloads=AUS), [])

    def test_a_range_request_is_answered_with_the_whole_body(self):
        whole = self.aac(self.rid_a, 2, 8)
        part = self.aac(self.rid_a, 2, 8, headers={"Range": "bytes=0-9"})
        self.assertEqual((part.status, part.body), (200, whole.body))
        self.assertNotIn("content-range", part.headers)

    def test_a_head_request_has_the_length_and_no_body(self):
        h = self.live.call("HEAD", f"api/rec/{self.rid_a}/clap/audio.aac?first_au=2&n_au=8")
        self.assertEqual((h.status, h.body, h.headers["content-length"], h.headers["content-type"]), (200, b"", str(served(2, 8)), "audio/aac"))

    def test_the_same_request_from_several_threads_gives_the_same_bytes(self):
        want = self.aac(self.rid_a, 0, 100).body
        got, errors = [], []

        def worker():
            try:
                got.append(self.live.get(f"api/rec/{self.rid_a}/clap/audio.aac?first_au=0&n_au=100").body)
            except Exception as e:                                     # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual((errors, got), ([], [want] * 8))

    def test_numbers_that_are_not_whole_numbers_are_refused(self):
        for query in ("", "first_au=0", "n_au=1", "first_au=&n_au=1", "first_au=0&n_au=0", "first_au=-1&n_au=1", "first_au=0&n_au=-1", "first_au=1.5&n_au=1", "first_au=0&n_au=1.0",
                      "first_au=1e1&n_au=1", "first_au=0x1&n_au=1", "first_au=%201&n_au=1", "first_au=1&n_au=+1", "first_au=0&n_au=abc", "first_au=1234567890&n_au=1",
                      "first_au=0&n_au=1234567890", "first_au=%D9%A3&n_au=1", "first_au=00000000000&n_au=1"):
            self.refused(self.get(self.rid_a, "audio.aac" + ("?" + query if query else "")), "bad_range")

    def test_frames_that_do_not_exist(self):
        for first, n in ((100, 1), (99, 2), (0, 101), (50, 51), (999999, 1)):
            self.refused(self.aac(self.rid_a, first, n), "bad_range")

    def test_no_sound_is_a_400_never_a_404(self):
        self.refused(self.aac(self.rid_b, 0, 1), "no_audio")
        self.refused(self.aac(self.rid_c, 0, 1), "damaged")

    def test_a_file_that_is_locked_or_gone_after_the_index_was_made_is_a_plain_400(self):
        # the person ejects the drive or another program locks the export during a search: the index is cached, the fetch of the frames fails. The operating system's
        # sentence names the file; the answer must not, and it is a 400 (never a 404) that the page shows word for word.
        zip_path = str(self.root / "SampleWalks" / "270725" / "P06" / "eyetracker" / "export.zip")
        self.assertTrue(os.path.exists(zip_path))
        self.assertEqual(self.aac(self.rid_f, 0, 5).status, 200)                         # the index exists now
        boom = PermissionError(13, "Permission denied", zip_path)
        with mock.patch("gazewake.audio_track.open", side_effect=boom, create=True):
            r = self.get(self.rid_f, "audio.aac?first_au=0&n_au=5")
        self.assertEqual((r.status, r.json()["code"]), (400, "unreadable"), r.body)
        self.assertEqual(contract.check_gate_response(r), [])
        self.assertEqual(cc.check_no_identifiers(r.body, rid=self.rid_f, words=[zip_path, str(self.root), "export.zip", "P06", "270725", "Permission denied"]), [])
        self.assertEqual(cc.check_wording(r.json()), [])
        self.assertEqual(self.aac(self.rid_f, 0, 5).status, 200, "a failure of the moment is not remembered")

    def test_the_byte_cap(self):
        # recording E: 1000 frames of 8000 bytes; with the 7-byte headers 990 frames are 7,923,... bytes (allowed) and 1000 frames are 8,007,000 (over 8,000,000)
        self.assertEqual(self.get(self.rid_e, "setup").json()["max_bytes"], 8_000_000)
        r = self.aac(self.rid_e, 0, 995)                                                 # 995 * 8007 = 7,966,965
        self.assertEqual((r.status, len(r.body)), (200, 995 * 8007))
        self.assertEqual(cc.check_aac_body(r.body, n_frames=995, payloads=BIG_AUS[:995]), [])
        r = self.aac(self.rid_e, 0, 999)                                                 # 999 * 8007 = 7,998,993: still allowed
        self.assertEqual((r.status, len(r.body)), (200, 999 * 8007))
        d = self.refused(self.aac(self.rid_e, 0, 1000), "too_many_bytes")                # 8,007,000 > 8,000,000
        self.assertIn("too large", d["error"])
        d = self.refused(self.get(self.rid_e, "audio_plan?from_ms=0&to_ms=100000"), "too_many_bytes")
        r = self.get(self.rid_e, "audio_plan?from_ms=0&to_ms=10000")                     # 10 s = 469 frames + pre-roll: far below the cap
        self.assertEqual((r.status, r.json()["n_au"]), (200, 469))


# =====================================================================================================================
# the loudness curve
# =====================================================================================================================
def curve(n=1500, at=700, over=60, lo_rise=0, base_hi=70, base_lo=100):
    hi, lo = [base_hi] * n, [base_lo] * n
    if at is not None:
        for k in range(45):
            hi[at + k] = max(hi[at + k], base_hi + over - 3 * k)
            if lo_rise:
                lo[at + k] = max(lo[at + k], base_lo + lo_rise - 3 * k)
    return hi, lo


def body(hi=None, lo=None, **fields):
    if hi is None:
        hi, lo = curve()
    out = {"start_ms": 100.0, "sample_rate": 22050, "hop_samples": 110, "piece": 0, "hi": b64(hi), "lo": b64(lo)}
    out.update(fields)
    return {k: v for k, v in out.items() if v is not ...}


def mutated(**changes):
    """The standard body with fields replaced by raw values (`...` removes the field)."""
    out = body()
    for k, v in changes.items():
        if v is ...:
            out.pop(k)
        else:
            out[k] = v
    return out


class Sound(WithWorld):
    def test_a_clap_in_the_curve_is_found_at_its_block(self):
        r = self.post(self.rid_a, body())
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        self.assertEqual(cc.check_sound(d, n_blocks=1500, piece=0), [])
        self.assertEqual([c["t_ms"] for c in d["candidates"]], [round(100.0 + BM * 700, 3)])
        c = d["candidates"][0]
        self.assertEqual((c["over_db"], c["decay_db"], c["strength"]), (30.0, 30.0, "clear"))
        self.assertEqual((d["found"], d["confidence"], d["message"]), (True, "clear", "1 sound that may be a clap was found in this stretch."))
        self.assertEqual(d["covered"], {"from_ms": round(100.0 + BM * 20, 3), "to_ms": round(100.0 + BM * (1500 - 31), 3)})
        self.clean(r)

    def test_nothing_in_the_curve_is_a_normal_answer(self):
        hi, lo = curve(at=None)
        r = self.post(self.rid_a, body(hi, lo))
        d = r.json()
        self.assertEqual((r.status, d["found"], d["candidates"], d["message"], d["confidence"]), (200, False, [], "No clap-like sound found in this stretch.", "none"))
        self.assertEqual(cc.check_sound(d, n_blocks=1500), [])
        silent = self.post(self.rid_a, body([0] * 800, [0] * 800)).json()
        self.assertEqual((silent["found"], silent["confidence"]), (False, "none"))

    def test_the_rules_of_a_later_piece_and_of_the_stretch(self):
        hi, lo = curve(at=300)
        self.assertEqual(self.post(self.rid_a, body(hi, lo, piece=0)).json()["found"], True)
        self.assertEqual(self.post(self.rid_a, body(hi, lo, piece=1)).json()["found"], False)         # inside the first 2 s of a later piece
        hi, lo = curve(at=401)
        self.assertEqual(self.post(self.rid_a, body(hi, lo, piece=1)).json()["found"], True)
        d = self.post(self.rid_a, body(*curve(at=1200), stretch=1.01)).json()                         # the stretch is applied by the server when it is sent
        self.assertEqual([c["t_ms"] for c in d["candidates"]], [round(100.0 + 1.01 * BM * 1200, 3)])
        d = self.post(self.rid_a, body(*curve(at=1200), stretch=...)).json()
        self.assertEqual([c["t_ms"] for c in d["candidates"]], [round(100.0 + BM * 1200, 3)])

    def test_the_answer_never_holds_the_curve_that_was_sent(self):
        hi, lo = curve()
        raw = json.dumps(body(hi, lo))
        r = self.post(self.rid_a, raw=raw)
        self.assertNotIn(b64(hi).encode(), r.body)
        self.assertNotIn(b64(lo).encode(), r.body)
        self.assertLess(len(r.body), 3000)

    def test_the_longest_piece_and_one_value_more(self):
        n = 61000
        started = time.time()
        r = self.post(self.rid_a, body(*curve(n=n, at=30000), start_ms=0.0, piece=2))
        self.assertEqual(r.status, 200, r.body[:200])
        self.assertEqual(cc.check_sound(r.json(), n_blocks=n, piece=2), [])
        self.assertEqual(len(r.json()["candidates"]), 1)
        self.assertLess(time.time() - started, 30)
        self.refused(self.post(self.rid_a, body(*curve(n=n + 1, at=30000))), "too_many_blocks")

    def test_every_kind_of_wrong_body_is_a_400_with_a_code(self):
        hi, lo = curve()
        cases = [
            ("not an object", [1, 2], "bad_envelope"), ("a number", 5, "bad_envelope"), ("null", None, "bad_envelope"), ("an empty object", {}, "missing_field"),
            ("unknown field", body(extra=1), "unknown_field"), ("window field", body(window_start_ms=5), "unknown_field"),
            ("no start", body(start_ms=...), "missing_field"), ("no piece", body(piece=...), "missing_field"), ("no hi", mutated(hi=...), "missing_field"),
            ("start as text", body(start_ms="5"), "bad_start"), ("start true", body(start_ms=True), "bad_start"), ("start null", body(start_ms=None), "bad_start"),
            ("start before the recording", body(start_ms=-60001), "bad_start"), ("start after the recording", body(start_ms=1e9), "bad_start"),
            ("another rate", body(sample_rate=44100), "bad_rate"), ("another hop", body(hop_samples=441), "bad_hop"), ("hop as text", body(hop_samples="110"), "bad_hop"),
            ("piece -1", body(piece=-1), "bad_piece"), ("piece 1.5", body(piece=1.5), "bad_piece"), ("piece huge", body(piece=10 ** 9), "bad_piece"),
            ("piece text", body(piece="0"), "bad_piece"), ("stretch 2", body(stretch=2), "bad_stretch"), ("stretch text", body(stretch="1"), "bad_stretch"),
            ("not base64", mutated(hi="!!!!"), "bad_data"), ("hi a number", mutated(hi=5), "bad_data"), ("lo a list", mutated(lo=[1, 2, 3]), "bad_data"),
            ("padding wrong", mutated(hi=b64(hi)[:-1]), "bad_data"), ("different lengths", mutated(lo=b64(lo[:-1])), "length_mismatch"),
            ("too short", body([70] * 9, [70] * 9), "too_few_blocks"), ("too long", body([70] * 61001, [70] * 61001), "too_many_blocks"),
        ]
        for name, obj, code in cases:
            r = self.post(self.rid_a, obj)
            d = self.refused(r, code)
            self.assertNotIn("Traceback", d["error"], name)

    def test_numbers_that_json_allows_but_are_not_finite(self):
        text = json.dumps(body(), separators=(",", ":"))
        for raw, code in ((text.replace('"start_ms":100.0', '"start_ms":1e999'), "bad_start"), (text.replace('"start_ms":100.0', '"start_ms":-1e999'), "bad_start"),
                          (text.replace('"piece":0', '"piece":1e999'), "bad_piece")):
            self.assertIn("1e999", raw)
            self.refused(self.post(self.rid_a, raw=raw), code)
        for literal in ("NaN", "Infinity", "-Infinity"):
            r = self.post(self.rid_a, raw=text.replace('"start_ms":100.0', f'"start_ms":{literal}'))
            self.assertEqual(r.status, 400)
            self.assertEqual(r.json()["error"], "The data is not valid JSON.")

    def test_the_gates_of_the_server_for_every_post(self):
        text = json.dumps(body(), separators=(",", ":"))
        good = {"Content-Type": "application/json", "Origin": self.live.origin}
        r = self.post(self.rid_a, raw=text, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        r = self.post(self.rid_a, raw=text, headers={"Origin": "null"})
        self.assertEqual(r.status, 403)
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "application/json; charset=latin-1", "multipart/form-data"):
            self.assertEqual(self.post(self.rid_a, raw=text, headers={"Content-Type": ctype}).status, 415, ctype)
        self.assertEqual(self.post(self.rid_a, raw=text, headers={"Content-Type": "application/json; charset=utf-8"}).status, 200)
        r = self.post(self.rid_a, raw="x" * 1_000_001)
        self.assertEqual(r.status, 413)
        self.assertIn("error", r.json())
        r = self.post(self.rid_a, raw=" " * 1_000_000)                                            # exactly the limit is read (and then found to be no JSON)
        self.assertEqual((r.status, r.json()["error"]), (400, "The data is not valid JSON."))
        for raw in ("", "{", "[", "nope", "{'a': 1}", '{"a":1}{"b":2}', '{"start_ms":1,}', "[" * 100000, '{"a":' * 5000):
            r = self.post(self.rid_a, raw=raw)
            self.assertEqual(r.status, 400, raw[:20])
            self.assertIn("error", r.json())
        # the Origin check comes before the recording is looked up: a foreign page cannot even learn whether the id exists
        self.assertEqual(self.live.post(f"api/rec/{'0' * 16}/clap/sound", raw=text, headers={"Origin": "http://evil.example"}).status, 403)
        self.assertEqual(self.live.post(f"api/rec/{'0' * 16}/clap/sound", raw=text, headers=good).status, 404)

    def test_the_route_reads_its_body_before_it_does_anything(self):
        def send(method, rel, body_, headers):
            return self.live.call(method, rel, body=body_, headers=headers)
        self.assertEqual(contract.check_write_route_guarded(send, f"api/rec/{self.rid_a}/clap/sound", self.live.origin), [])

    def test_a_post_for_a_recording_without_sound_still_judges_the_curve(self):
        r = self.post(self.rid_b, body())                                                         # the curve is the browser's; the server does not need the sound track for it
        self.assertEqual(r.status, 200)


# =====================================================================================================================
# the invariant itself
# =====================================================================================================================
class NothingIsWritten(WithWorld):
    def test_every_route_leaves_everything_as_it_was(self):
        rid = self.rid_a
        calls = [("GET", "setup"), ("GET", "audio_plan?from_ms=0&to_ms=1000"), ("GET", "audio_plan?from_ms=x"), ("GET", "audio.aac?first_au=0&n_au=10"), ("GET", "audio.aac?first_au=0"),
                 ("POST", body()), ("POST", {"x": 1}), ("POST", body(*curve(at=None)))]
        with self.unchanged():
            for method, what in calls:
                r = self.live.get(f"api/rec/{rid}/clap/{what}") if method == "GET" else self.live.post(f"api/rec/{rid}/clap/sound", what)
                self.assertIn(r.status, (200, 400))
            for rid2 in (self.rid_b, self.rid_c, self.rid_d):
                self.live.get(f"api/rec/{rid2}/clap/setup")
                self.live.get(f"api/rec/{rid2}/clap/audio_plan?from_ms=0&to_ms=1000")

    def test_the_check_can_fail_a_file_a_shift_and_a_note(self):
        """Throw-away routes that do write something: the invariant must notice each of them. Two layers watch (the snapshot of the test folder, the audit hook for the
        rest of the machine) and each is shown on its own: what lies in the test folder is seen with the audit switched off, what lies outside it only with the audit on."""
        rid = self.rid_a
        notes = self.root / "notes"
        outside = Path(S["outside"].name)
        this = sys.modules[__name__]

        @contextlib.contextmanager
        def no_audit():
            yield []

        def attempt(handler_body, audit=True):
            with routes.Snapshot():
                @routes.route("POST", r"api/rec/(?P<rid>[0-9a-f]{16})/clap/zz_writer")
                def writer(req):
                    req.json()
                    handler_body(req)
                    return routes.Response.json({"ok": True})
                try:
                    with (contextlib.nullcontext() if audit else mock.patch.object(this, "watching", no_audit)):
                        with self.unchanged():
                            r = self.live.post(f"api/rec/{rid}/clap/zz_writer", {})
                            self.assertEqual(r.status, 200, r.body)
                except AssertionError as e:
                    return str(e)
            return None

        def new_file(req):
            (self.root / "stray.txt").write_text("x", encoding="utf-8")

        def new_note_file(req):
            (notes / "clap_stray.json").write_text("{}", encoding="utf-8")

        def new_shift(req):
            store = alignment.shared_store(req.store().folder, req.store().key)
            store.replace({"imported: x": 1.0}, store.current_revision())

        def in_the_temporary_folder(req):                          # (tempfile.gettempdir() is a folder of the test, see build_world)
            (Path(tempfile.gettempdir()) / "clap_stray_tmp.bin").write_bytes(b"x")

        def in_the_working_directory(req):
            with open("clap_stray_cwd.txt", "w", encoding="utf-8") as f:                      # a relative path: the working directory of the process
                f.write("x")

        def a_temporary_file(req):
            fd, _name = tempfile.mkstemp(prefix="clap_stray_")
            os.close(fd)

        def fresh(stem):                                            # a name that is new every time (each writer runs twice)
            return outside / f"clap_stray_{stem}_{uuid.uuid4().hex[:8]}"

        def elsewhere_pathlib(req):
            fresh("out").write_bytes(b"x")

        def elsewhere_os_open(req):
            os.close(os.open(str(fresh("fd")), os.O_WRONLY | os.O_CREAT))

        def elsewhere_a_folder(req):
            os.mkdir(fresh("dir"))

        def elsewhere_written_and_removed_again(req):              # the snapshot could not see this one even if it looked there: nothing is left afterwards
            target = fresh("gone")
            target.write_bytes(b"sound")
            target.unlink()

        def reads_only(req):
            (self.root / "home").exists()
            Path(__file__).read_bytes()

        inside = (("a file", new_file), ("a file in the notes folder", new_note_file), ("a shift", new_shift), ("a file in the temporary folder", in_the_temporary_folder),
                  ("a file in the working directory", in_the_working_directory), ("a temporary file", a_temporary_file))
        elsewhere = (("a file elsewhere (pathlib)", elsewhere_pathlib), ("a file elsewhere (os.open)", elsewhere_os_open), ("a folder elsewhere", elsewhere_a_folder),
                     ("a file elsewhere that is removed again", elsewhere_written_and_removed_again))
        try:
            for name, fn in inside:
                self.assertIsNotNone(attempt(fn), f"the check did not notice {name}")
                self.assertIsNotNone(attempt(fn, audit=False), f"the snapshot of the test folder did not notice {name}")
            for name, fn in elsewhere:
                said = attempt(fn)
                self.assertIsNotNone(said, f"the check did not notice {name}")
                self.assertIn("wrote, created, renamed or removed", said, name)
                self.assertIsNone(attempt(fn, audit=False), f"the snapshot was expected to be blind to {name} (it looks only at the test folder), which is why the audit hook exists")
            self.assertIsNone(attempt(reads_only), "a route that only reads is not a write")
        finally:
            for stray in (self.root / "stray.txt", notes / "clap_stray.json", Path(tempfile.gettempdir()) / "clap_stray_tmp.bin", Path.cwd() / "clap_stray_cwd.txt"):
                stray.unlink(missing_ok=True)
            for stray in Path(tempfile.gettempdir()).glob("clap_stray_*"):
                stray.unlink(missing_ok=True)
            for stray in outside.glob("clap_stray_*"):
                if stray.is_dir():
                    stray.rmdir()
                else:
                    stray.unlink(missing_ok=True)
            for f in notes.glob("alignment_*.json"):                                               # put the world back for the other tests
                f.write_text(json.dumps({"version": 1, "revision": 0, "offsets_s": {}}), encoding="utf-8")
        self.assertIsNone(self.try_ok())

    def try_ok(self):
        with self.unchanged():
            self.live.get(f"api/rec/{self.rid_a}/clap/setup")


class Wording(WithWorld):
    def test_every_sentence_of_every_answer_passes_the_lint(self):
        answers = [self.live.get(f"api/rec/{self.rid_a}/clap/setup"), self.live.get(f"api/rec/{self.rid_b}/clap/setup"), self.live.get(f"api/rec/{self.rid_d}/clap/audio_plan?from_ms=1000&to_ms=1300"),
                   self.live.get(f"api/rec/{self.rid_a}/clap/audio_plan?from_ms=-5&to_ms=-1"), self.live.post(f"api/rec/{self.rid_a}/clap/sound", body()),
                   self.live.post(f"api/rec/{self.rid_a}/clap/sound", body(*curve(at=None))), self.live.get(f"api/rec/{self.rid_b}/clap/audio.aac?first_au=0&n_au=1"),
                   self.live.post(f"api/rec/{self.rid_a}/clap/sound", {"x": 1})]
        for r in answers:
            self.assertEqual(cc.check_wording(r.json()), [], r.body[:100])
            self.clean(r)


if __name__ == "__main__":
    unittest.main(verbosity=2)
