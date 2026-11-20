"""Tests of the zip member locator, HTTP range handling and the minimal video-check session (synthetic data only).
Run:  python -I -B -X utf8 tests/test_server.py

The browser part (tools/selftest_video.py against a synthetic zip) runs only with the environment variable GAZEWAKE_BROWSER=1 (tools/run_tests.py
--browser sets it) and GAZEWAKE_TEST_CLIP=<a clip from tools/make_synthetic_video.py with its .frames.json next to it>."""
import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import fixtures  # noqa: E402
from gazewake import library, recording, server, zipmember  # noqa: E402

VIDEO = fixtures.random_bytes(1_500_000)
T0_NS = 1_780_000_000_000_000_000                       # synthetic-ok (a made-up start time)


class ParseRange(unittest.TestCase):
    def test_forms(self):
        p = server.parse_range
        self.assertIsNone(p(None, 100))
        self.assertEqual(p("bytes=0-9", 100), (0, 9))
        self.assertEqual(p("bytes=10-", 100), (10, 99))
        self.assertEqual(p("bytes=-10", 100), (90, 99))
        self.assertEqual(p("bytes=-1000", 100), (0, 99))
        self.assertEqual(p("bytes=50-5000", 100), (50, 99))
        self.assertIsNone(p("bytes=0-1,5-9", 100))            # several ranges: the header is ignored
        self.assertIsNone(p("items=0-9", 100))
        self.assertIsNone(p("bytes=-", 100))

    def test_unsatisfiable(self):
        for h in ("bytes=100-", "bytes=100-200", "bytes=9-5", "bytes=-0"):
            with self.assertRaises(server.RangeNotSatisfiable, msg=h):
                server.parse_range(h, 100)


class Locator(unittest.TestCase):
    def test_offset_uses_the_local_header_not_the_central_one(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "x.zip"
            fixtures.build_zip(z, [("a/info.json", b"{}", b"", b""), ("a/scene.mp4", VIDEO, b"\xca\xfe" + b"\x07\x00" + b"7bytes!", b"")])
            name = zipmember.find_member(str(z), ".mp4")
            m = zipmember.locate_stored(str(z), name)
            self.assertEqual(m.size, len(VIDEO))
            with zipfile.ZipFile(z) as zf:
                self.assertEqual(zf.read(name), VIDEO)       # the zip library agrees that these are the member's bytes
            self.assertEqual(zipmember.read_range(m, 0, len(VIDEO)), VIDEO)
            self.assertEqual(zipmember.read_range(m, 1000, 50), VIDEO[1000:1050])
            self.assertEqual(zipmember.read_range(m, len(VIDEO) - 10, 50), VIDEO[-10:])   # clipped at the end

    def test_compressed_member_is_refused_with_a_plain_message(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "x.zip"
            with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("v.mp4", b"a" * 10_000)
            with self.assertRaises(zipmember.NotStreamable) as cm:
                zipmember.locate_stored(str(z), "v.mp4")
            self.assertIn("compressed", str(cm.exception))

    def test_no_or_several_mp4(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "x.zip"
            fixtures.build_zip(z, [("a.mp4", b"1", b"", b""), ("b.mp4", b"2", b"", b"")])
            with self.assertRaises(zipmember.NotStreamable):
                zipmember.find_member(str(z), ".mp4")


class Http(unittest.TestCase):
    """The byte-exact video behaviour, through the registry and a minimal session (only the video is needed)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        z = Path(cls.tmp.name) / "x.zip"
        fixtures.build_zip(z, [("rec/info.json", b"{}", b"", b""), ("rec/scene.mp4", VIDEO, b"\x01\x02\x03\x04" * 5, b"")])
        member = zipmember.locate_stored(str(z), "rec/scene.mp4")
        cls.entry = library.make_entry(str(z), label="Recording")
        cls.srv = server.GazeWakeServer([cls.entry], selftest=True, session_factory=lambda entry: types.SimpleNamespace(rid=entry.rid, video=member),
                                        annotations_dir=Path(cls.tmp.name) / "annotations")
        cls.srv.start_in_thread()
        cls.port = cls.srv.server_address[1]
        cls.base = f"/t/{cls.srv.token}/"
        cls.video = f"{cls.base}video/{cls.entry.rid}.mp4"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def get(self, path, headers=None, method="GET", host=None, conn=None):
        c = conn or http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, path, headers=h)
        r = c.getresponse()
        body = r.read()
        if conn is None:
            c.close()
        return r, body

    def test_full_and_ranges_are_byte_exact(self):
        r, body = self.get(self.video)
        self.assertEqual((r.status, body), (200, VIDEO))
        self.assertEqual(r.getheader("Accept-Ranges"), "bytes")
        self.assertEqual(r.getheader("Content-Type"), "video/mp4")
        for rng, (a, b) in {"bytes=0-99": (0, 99), "bytes=700000-700999": (700000, 700999), "bytes=1499000-": (1499000, len(VIDEO) - 1),
                            "bytes=-5000": (len(VIDEO) - 5000, len(VIDEO) - 1), "bytes=1000-9999999": (1000, len(VIDEO) - 1)}.items():
            r, body = self.get(self.video, {"Range": rng})
            self.assertEqual(r.status, 206, rng)
            self.assertEqual(body, VIDEO[a:b + 1], rng)
            self.assertEqual(r.getheader("Content-Range"), f"bytes {a}-{b}/{len(VIDEO)}")
            self.assertEqual(int(r.getheader("Content-Length")), b - a + 1)

    def test_unsatisfiable_range_is_416(self):
        r, body = self.get(self.video, {"Range": f"bytes={len(VIDEO)}-"})
        self.assertEqual(r.status, 416)
        self.assertEqual(r.getheader("Content-Range"), f"bytes */{len(VIDEO)}")
        self.assertIn("error", json.loads(body))

    def test_head_has_headers_and_no_body(self):
        r, body = self.get(self.video, method="HEAD")
        self.assertEqual((r.status, body), (200, b""))
        self.assertEqual(int(r.getheader("Content-Length")), len(VIDEO))
        r, body = self.get(self.video, {"Range": "bytes=10-19"}, method="HEAD")
        self.assertEqual((r.status, body, r.getheader("Content-Range")), (206, b"", f"bytes 10-19/{len(VIDEO)}"))

    def test_wrong_host_or_token_or_id_or_path(self):
        rid = self.entry.rid
        self.assertEqual(self.get(self.video, host="evil.example")[0].status, 403)
        self.assertEqual(self.get(self.video, host=f"127.0.0.1:{self.port + 1}")[0].status, 403)
        self.assertEqual(self.get(f"/t/wrongtoken/video/{rid}.mp4")[0].status, 404)
        self.assertEqual(self.get(f"/video/{rid}.mp4")[0].status, 404)
        self.assertEqual(self.get(f"{self.base}video/{'0' * 16}.mp4")[0].status, 404)
        self.assertEqual(self.get(f"{self.base}video/../../x.mp4")[0].status, 404)
        self.assertEqual(self.get(f"{self.base}static/../../README.md")[0].status, 404)
        self.assertEqual(self.get(f"{self.base}static/%2e%2e/server.py")[0].status, 404)
        self.assertEqual(self.get(f"{self.base}static/..%5Cserver.py")[0].status, 404)
        self.assertEqual(self.get(f"{self.base}static/C:/Windows/win.ini")[0].status, 404)

    def test_recording_list_has_no_paths_or_names(self):
        r, body = self.get(f"{self.base}api/recordings")
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(body), [{"id": self.entry.rid, "label": "Recording"}])
        self.assertNotIn(b"x.zip", body)
        self.assertNotIn(b"scene.mp4", body)

    def test_keep_alive_and_client_abort(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        for rng in ("bytes=0-9", "bytes=100-199", "bytes=5-6"):
            r, body = self.get(self.video, {"Range": rng}, conn=c)
            self.assertEqual(r.status, 206)
        c.close()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)           # ask for everything, read a little, hang up
        s.sendall(f"GET {self.video} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nRange: bytes=0-\r\n\r\n".encode())
        s.recv(4096)
        s.close()
        r, body = self.get(self.video, {"Range": "bytes=0-3"})                       # the server is still fine
        self.assertEqual((r.status, body), (206, VIDEO[:4]))

    def test_the_byte_counter_counts_what_was_sent(self):
        before = dict(self.srv.stats)
        self.get(self.video, {"Range": "bytes=0-999"})
        for _ in range(50):                                       # the counter is updated just after the last byte is written: give it a moment
            if self.srv.stats["video_requests"] - before["video_requests"] >= 1:
                break
            time.sleep(0.02)
        self.assertEqual(self.srv.stats["video_requests"] - before["video_requests"], 1)
        self.assertEqual(self.srv.stats["video_bytes_sent"] - before["video_bytes_sent"], 1000)

    def test_selftest_post_only_when_enabled_and_json(self):
        h = {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", f"{self.base}api/selftest", body=b'{"ok": true}', headers=h)
        self.assertEqual(c.getresponse().status, 204)
        self.assertEqual(self.srv.selftest_results[-1], {"ok": True})
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", f"{self.base}api/selftest", body=b"not json", headers=h)
        self.assertEqual(c.getresponse().status, 400)
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", f"{self.base}api/selftest", body=b'{"ok": true}', headers={"Host": f"127.0.0.1:{self.port}"})     # no JSON content type
        self.assertEqual(c.getresponse().status, 415)
        c.close()

    def test_binds_to_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")


def box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def tiny_mp4(frames: int, width: int, height: int, fps: int) -> bytes:
    """A made-up MP4 with only the boxes mp4probe reads (index before data): one video track of `frames` frames."""
    ts, dur = 1000, frames * 1000 // fps
    mvhd = box(b"mvhd", struct.pack(">IIIII", 0, 0, 0, ts, dur) + bytes(80))
    tkhd = box(b"tkhd", struct.pack(">I", 0) + bytes(72) + struct.pack(">II", width << 16, height << 16))
    mdhd = box(b"mdhd", struct.pack(">IIIII", 0, 0, 0, ts, dur) + bytes(4))
    hdlr = box(b"hdlr", struct.pack(">I", 0) + bytes(4) + b"vide" + bytes(12) + b"video\0")
    stsd = box(b"stsd", struct.pack(">II", 0, 1) + box(b"avc1", bytes(78)))
    stts = box(b"stts", struct.pack(">IIII", 0, 1, frames, ts // fps))
    minf = box(b"minf", box(b"stbl", stsd + stts))
    moov = box(b"moov", mvhd + box(b"trak", tkhd + box(b"mdia", mdhd + hdlr + minf)))
    return box(b"ftyp", b"isom" + bytes(4) + b"isomavc1") + moov + box(b"mdat", bytes(1000))


def video_check_zip(path: Path, frames=30, fps=30, with_world=True, with_mp4=True) -> list[int]:
    """A synthetic export with only what the video check needs; returns the frame time stamps (ns)."""
    stamps = [T0_NS + round(i * 1e9 / fps) + (i % 3) * 1000 for i in range(frames)]
    world = "section id,recording id,timestamp [ns]\n" + "".join(f"s,r,{t}\n" for t in stamps)
    info = json.dumps({"start_time": T0_NS, "duration": stamps[-1] - T0_NS + round(1e9 / fps), "recording_id": str(uuid.uuid4())})
    members = [("rec/info.json", info.encode(), b"", b"")]
    if with_world:
        members.append(("rec/world_timestamps.csv", world.encode(), b"", b""))
    if with_mp4:
        members.append(("rec/scene.mp4", tiny_mp4(frames, 64, 48, fps), b"\x09\x09\x09\x09", b""))
    fixtures.build_zip(path, members)
    return stamps


class VideoCheckSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.zip = Path(self.tmp.name) / "export.zip"
        self.stamps = video_check_zip(self.zip)

    def serve(self, **kw):
        srv = server.serve([str(self.zip)], annotations_dir=Path(self.tmp.name) / "ann", session_factory=recording.open_video_check, **kw)
        srv.start_in_thread()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def get(self, srv, rel):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        c.request("GET", f"/t/{srv.token}/{rel}", headers={"Host": f"127.0.0.1:{srv.server_address[1]}"})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_the_numbers_the_check_page_needs(self):
        srv = self.serve()
        rid = next(iter(srv.registry.entries))
        status, data = self.get(srv, "api/recordings")
        self.assertEqual((status, json.loads(data)[0]["id"]), (200, rid))
        meta = json.loads(self.get(srv, f"api/rec/{rid}/meta")[1])["video"]
        self.assertEqual((meta["width"], meta["height"], meta["frames"], meta["index_before_data"]), (64.0, 48.0, 30, True))
        self.assertAlmostEqual(meta["fps"], 30.0, places=3)
        self.assertAlmostEqual(meta["duration_s"], 1.0, places=3)
        self.assertGreater(meta["bytes"], 1000)
        world = json.loads(self.get(srv, f"api/rec/{rid}/world")[1])
        contract.assert_ok(contract.check_world(world))
        self.assertEqual(world["start_ns"], str(T0_NS))
        self.assertEqual(world["offsets_ns"], [t - T0_NS for t in self.stamps])
        self.assertEqual(self.get(srv, f"video/{rid}.mp4")[0], 200)

    def test_it_does_not_leak_the_recording_id_or_path(self):
        srv = self.serve()
        rid = next(iter(srv.registry.entries))
        for rel in ("api/recordings", f"api/rec/{rid}/meta", f"api/rec/{rid}/world"):
            body = self.get(srv, rel)[1]
            self.assertNotIn(b"export.zip", body)
            self.assertNotIn(self.tmp.name.encode(), body)
            self.assertNotRegex(body.decode(), r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

    def test_a_zip_without_the_needed_parts_gives_a_plain_message(self):
        for kw, text in (({"with_mp4": False}, "video inside this recording"), ({"with_world": False}, "no world_timestamps.csv file")):
            video_check_zip(self.zip, **kw)
            srv = self.serve()
            rid = next(iter(srv.registry.entries))
            with mock.patch.object(server.GazeWakeServer, "log"):                                # the console line is not wanted in the test output
                status, data = self.get(srv, f"api/rec/{rid}/world")
            self.assertEqual(status, 500)
            self.assertIn(text, json.loads(data)["error"])
            self.assertNotIn(b"Traceback", data)


@unittest.skipUnless(os.environ.get("GAZEWAKE_BROWSER") == "1" and os.environ.get("GAZEWAKE_TEST_CLIP"), "browser test: set GAZEWAKE_BROWSER=1 and GAZEWAKE_TEST_CLIP")
class VideoSelftestInEdge(unittest.TestCase):
    def test_tools_selftest_video_passes_on_a_synthetic_zip(self):
        clip = Path(os.environ["GAZEWAKE_TEST_CLIP"])
        frames = json.loads(clip.with_suffix(".frames.json").read_text(encoding="utf-8"))["pts_ms"]
        with tempfile.TemporaryDirectory() as d:
            stamps = [T0_NS + round(p * 1e6) for p in frames]
            info = json.dumps({"start_time": T0_NS, "duration": stamps[-1] - T0_NS + 33_000_000, "recording_id": str(uuid.uuid4())})
            world = "section id,recording id,timestamp [ns]\n" + "".join(f"s,r,{t}\n" for t in stamps)
            z = Path(d) / "export.zip"
            fixtures.build_zip(z, [("rec/info.json", info.encode(), b"", b""), ("rec/world_timestamps.csv", world.encode(), b"", b""), ("rec/scene.mp4", clip.read_bytes(), b"", b"")])
            r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "tools" / "selftest_video.py"), str(z), "--timeout", "240"],
                               capture_output=True, text=True, encoding="utf-8", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
