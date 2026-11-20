"""The mock session and mock server must follow docs/INTERFACES.md (validated with tests/contract.py), so that the front end can be built against them.
Run:  python -I -B -X utf8 tests/test_mock.py     (uses a made-up clip: a few bytes and a generated frame-time list; no browser needed)"""
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import contract  # noqa: E402
import mockdata  # noqa: E402
import serve_mock  # noqa: E402


class MockContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        clip = Path(cls.tmp.name) / "clip.mp4"
        clip.write_bytes(bytes(range(256)) * 100)
        (Path(cls.tmp.name) / "clip.frames.json").write_text(json.dumps({"fps": 30, "pts_ms": [i * 1000.0 / 30 for i in range(30 * 25)]}), encoding="utf-8")
        cls.mock = mockdata.MockSession(str(clip))
        cls.srv = serve_mock.MockServer(cls.mock, token="testtoken")
        cls.srv.RequestHandlerClass = serve_mock.MockHandler
        cls.srv.start_in_thread()
        cls.port = cls.srv.server_address[1]
        cls.base = "/t/testtoken/"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def get_json(self, path):
        r, data = self.req("GET", path)
        self.assertEqual(r.status, 200, path)
        return json.loads(data)

    def test_all_shapes_pass_the_validators(self):
        rid = self.mock.rid
        contract.assert_ok(contract.check_library(self.get_json("api/library")))
        s = self.get_json(f"api/rec/{rid}/session")
        contract.assert_ok(contract.check_session(s))
        contract.assert_ok(contract.check_world(self.get_json(f"api/rec/{rid}/world")))
        contract.assert_ok(contract.check_tracks(self.get_json(f"api/rec/{rid}/tracks"), s))
        contract.assert_ok(contract.check_lanes(self.get_json(f"api/rec/{rid}/lanes"), s))
        contract.assert_ok(contract.check_route(self.get_json(f"api/rec/{rid}/route"), s))
        contract.assert_ok(contract.check_annotations(self.get_json(f"api/rec/{rid}/annotations")))
        r, blob = self.req("GET", f"api/rec/{rid}/gaze.bin")
        self.assertEqual(r.status, 200)
        contract.assert_ok(contract.check_gaze_bin(s["gaze"]["manifest"], blob))

    def test_validators_catch_mistakes(self):
        s = self.mock.session_json()
        bad = dict(s, t0_ns=1780000000000000000)                       # a number instead of a string
        self.assertTrue(contract.check_session(bad))
        bad = dict(s, rid="short")
        self.assertTrue(contract.check_session(bad))
        bad = dict(s, label="x", path="C:/secret")                    # a path must never reach the browser  # synthetic-ok
        self.assertTrue(contract.check_session(bad))
        tr = self.mock.tracks_json()
        tr["emp_hr_bpm"]["v"] = tr["emp_hr_bpm"]["v"][:-1]
        self.assertTrue(contract.check_tracks(tr, s))

    def test_annotation_put_flow(self):
        rid = self.mock.rid
        path = f"api/rec/{rid}/annotations"
        hdr = {"Content-Type": "application/json"}
        body = json.dumps({"revision": 0, "items": [{"id": "n1", "lane": "Annotation", "label": "x", "t0_ms": 1.0, "t1_ms": None, "note": ""}]})
        r, data = self.req("PUT", path, body, hdr)
        self.assertEqual((r.status, json.loads(data)), (200, {"revision": 1}))
        r, data = self.req("PUT", path, body, hdr)                      # stale revision
        self.assertEqual(r.status, 409)
        r, _ = self.req("PUT", path, body.replace('"revision": 0', '"revision": 1'), dict(hdr, Origin="http://evil.example"))
        self.assertEqual(r.status, 400)
        r, _ = self.req("PUT", path, body, {"Content-Type": "text/plain"})
        self.assertEqual(r.status, 400)
        contract.assert_ok(contract.check_annotations(self.get_json(path)))

    def test_video_and_static_are_served(self):
        r, data = self.req("GET", f"video/{self.mock.rid}.mp4", headers={"Range": "bytes=0-9"})
        self.assertEqual((r.status, len(data)), (206, 10))
        r, data = self.req("GET", "")
        self.assertEqual(r.status, 200)
        self.assertIn(b"<html", data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
