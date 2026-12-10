"""Tests of every route of the server (docs/INTERFACES.md sections 1-2) with a FakeSession built on tests/mockdata.py; shapes are checked with
tests/contract.py. Synthetic data only.   Run:  python -I -B -X utf8 tests/test_routes.py

FakeSession, Env and VIDEO are also used by tests/test_security.py."""
import csv
import http.client
import io
import json
import secrets
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import fixtures  # noqa: E402
import mockdata  # noqa: E402
from gazewake import annotations, library, server, zipmember  # noqa: E402

VIDEO = fixtures.random_bytes(400_000)


class FakeSession:
    """The session interface of docs/INTERFACES.md section 1, served from the mock data."""

    def __init__(self, clip, rid, label, video, recording_id):
        self.mock = mockdata.MockSession(str(clip), rid=rid, label=label)
        self.rid, self.label, self.tz, self.video = rid, label, "Europe/Vienna", video
        self.neon = types.SimpleNamespace(recording_id=recording_id, start_ns=mockdata.T0_NS,
                                          video_info={"width": 640, "height": 480, "fps": 30.0, "frames": len(self.mock.pts_ms),
                                                      "duration_s": self.mock.duration_ms / 1000.0, "index_before_data": True})

    def describe(self):
        return self.mock.session_json()

    def world_json(self):
        return self.mock.world_json()

    def tracks_json(self):
        return self.mock.tracks_json()

    def lanes_json(self):
        return self.mock.lanes_json()

    def route_json(self):
        return self.mock.route_json()

    def gaze_bin(self):
        return self.mock.gaze_bin()

    def table_csv(self, annotations_):
        return ("\ufeffminute,annotations\r\n0,%d\r\n" % len(annotations_)).encode("utf-8")


class Response:
    def __init__(self, r, body):
        self.status, self.body = r.status, body
        self.headers = {k.lower(): v for k, v in r.getheaders()}

    def json(self):
        return json.loads(self.body)


class Env:
    """A running server with `n` fake recordings. `opens` counts how often the session factory ran (per rid)."""

    def __init__(self, n=1, selftest=False, open_delay=0.0, fail=None):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "clip.mp4").write_bytes(b"x" * 100)
        (d / "clip.frames.json").write_text(json.dumps({"fps": 30, "pts_ms": [i * 1000.0 / 30 for i in range(30 * 25)]}), encoding="utf-8")
        fixtures.build_zip(d / "walk.zip", [("rec/info.json", b"{}", b"", b""), ("rec/scene.mp4", VIDEO, b"\x01\x02\x03\x04" * 5, b"")])
        self.member = zipmember.locate_stored(str(d / "walk.zip"), "rec/scene.mp4")
        self.clip, self.ann_dir = d / "clip.mp4", d / "annotations"
        self.entries = [library.LibraryEntry(secrets.token_hex(8), f"P0{i + 1} - mock walk", str(d / "walk.zip"), None if i else str(d / "db.sqlite")) for i in range(n)]
        self.recording_ids = {e.rid: str(uuid.uuid4()) for e in self.entries}
        self.rid = self.entries[0].rid
        self.opens, self.open_delay, self.fail = [], open_delay, fail
        self.lock = threading.Lock()
        self.srv = server.GazeWakeServer(self.entries, selftest=selftest, session_factory=self.factory, annotations_dir=self.ann_dir)
        self.srv.start_in_thread()
        self.port = self.srv.server_address[1]
        self.base = f"/t/{self.srv.token}/"

    def factory(self, entry):
        with self.lock:
            self.opens.append(entry.rid)
            attempt = len(self.opens)
        if self.open_delay:
            time.sleep(self.open_delay)
        if self.fail:
            self.fail(attempt)
        return FakeSession(self.clip, entry.rid, entry.label, self.member, self.recording_ids[entry.rid])

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def request(self, method, rel, body=None, headers=None, host=None, absolute=False, conn=None):
        c = conn or http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = {"Host": f"127.0.0.1:{self.port}" if host is None else host}
        h.update(headers or {})
        c.request(method, rel if absolute else self.base + rel, body=body, headers=h)
        r = c.getresponse()
        resp = Response(r, r.read())
        if conn is None:
            c.close()
        return resp

    def get(self, rel, **kw):
        return self.request("GET", rel, **kw)

    def put_annotations(self, revision, items, rid=None, headers=None):
        h = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        h.update(headers or {})
        return self.request("PUT", f"api/rec/{rid or self.rid}/annotations", body=json.dumps({"revision": revision, "items": items}), headers=h)


def note(i=1, **kw):
    d = {"id": f"n{i}", "lane": "Annotation", "label": f"crosses a square {i}", "t0_ms": 1000.0 * i, "t1_ms": 1000.0 * i + 2000, "note": ""}
    d.update(kw)
    return d


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = Env(n=2)
        cls.rid = cls.env.rid

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def api(self, what, rid=None):
        return f"api/rec/{rid or self.rid}/{what}"

    def test_library_lists_recordings_without_paths_or_ids(self):
        r = self.env.get("api/library")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "application/json"))
        data = r.json()
        contract.assert_ok(contract.check_library(data))
        self.assertEqual([(e["label"], e["has_db"]) for e in data], [("P01 - mock walk", True), ("P02 - mock walk", False)])
        for secret in ("walk.zip", "db.sqlite", self.env.recording_ids[self.rid]):
            self.assertNotIn(secret.encode(), r.body)

    def test_every_data_route_passes_the_contract_validators(self):
        s = self.env.get(self.api("session")).json()
        contract.assert_ok(contract.check_session(s))
        self.assertEqual(s["rid"], self.rid)
        contract.assert_ok(contract.check_world(self.env.get(self.api("world")).json()))
        contract.assert_ok(contract.check_tracks(self.env.get(self.api("tracks")).json(), s))
        contract.assert_ok(contract.check_lanes(self.env.get(self.api("lanes")).json(), s))
        contract.assert_ok(contract.check_route(self.env.get(self.api("route")).json(), s))
        contract.assert_ok(contract.check_annotations(self.env.get(self.api("annotations")).json()))
        r = self.env.get(self.api("gaze.bin"))
        self.assertEqual((r.status, r.headers["content-type"]), (200, "application/octet-stream"))
        contract.assert_ok(contract.check_gaze_bin(s["gaze"]["manifest"], r.body))
        self.assertNotIn(self.env.recording_ids[self.rid].encode(), r.body)

    def test_a_missing_route_is_json_null(self):
        env = Env()
        try:
            with mock.patch.object(FakeSession, "route_json", lambda self: None):
                r = env.get(f"api/rec/{env.rid}/route")
            self.assertEqual((r.status, r.json()), (200, None))
        finally:
            env.close()

    def test_the_second_recording_has_its_own_ids_in_every_url(self):
        other = self.env.entries[1].rid
        s = self.env.get(self.api("session", other)).json()
        self.assertEqual(s["rid"], other)
        self.assertEqual(s["video"]["url"], f"video/{other}.mp4")
        self.assertEqual(s["gaze"]["url"], f"api/rec/{other}/gaze.bin")
        self.assertEqual(self.env.get(f"video/{other}.mp4", headers={"Range": "bytes=0-3"}).body, VIDEO[:4])

    def test_head_answers_like_get_without_a_body(self):
        rid = self.rid
        for rel in ("", "api/library", "api/recordings", self.api("session"), self.api("world"), self.api("tracks"), self.api("lanes"), self.api("route"),
                    self.api("gaze.bin"), self.api("annotations"), self.api("export/annotations.csv"), self.api("export/table.csv"), self.api("meta"),
                    f"video/{rid}.mp4", "spike.html"):
            with self.subTest(rel):
                g, h = self.env.get(rel), self.env.request("HEAD", rel)
                self.assertEqual((h.status, h.body), (g.status, b""))
                self.assertEqual(g.status, 200)
                self.assertEqual(h.headers["content-length"], str(len(g.body)))
                self.assertEqual(h.headers["content-type"], g.headers["content-type"])

    def test_unknown_recordings_are_404_json_for_every_route(self):
        unknown = "0123456789abcdef"
        for rel in [self.api(w, unknown) for w in ("session", "world", "tracks", "lanes", "route", "gaze.bin", "annotations", "export/annotations.csv", "export/table.csv", "meta")] \
                + [f"video/{unknown}.mp4"]:
            with self.subTest(rel):
                r = self.env.get(rel)
                self.assertEqual((r.status, r.json()), (404, {"error": "Not found."}))
        self.assertEqual(self.env.put_annotations(0, [], rid=unknown).status, 404)
        self.assertNotIn(unknown, self.env.get(self.api("session", unknown)).body.decode())
        self.assertEqual(self.env.opens.count(unknown), 0)                                    # no session is ever opened for an unknown id

    def test_malformed_ids_and_unknown_routes_are_404(self):
        for rel in ("api/rec/zzzzzzzzzzzzzzzz/session", "api/rec/0123/session", "api/rec/0123456789ABCDEF/session", f"api/rec/{self.rid}/nothing",
                    f"api/rec/{self.rid}", f"api/rec/{self.rid}/", f"api/rec/{self.rid}/session/extra", f"video/{self.rid}", f"video/{self.rid}.mp4x",
                    "video/", "api", "api/", "nothing", "static", "static/", "api/selftest"):
            with self.subTest(rel):
                self.assertEqual(self.env.get(rel).status, 404)

    def test_methods_that_do_not_belong_are_405_with_an_allow_header(self):
        for method, rel, allow in (("PUT", "api/library", "GET, HEAD"), ("POST", self.api("session"), "GET, HEAD"), ("DELETE", self.api("annotations"), "GET, HEAD, PUT"),
                                   ("PATCH", f"video/{self.rid}.mp4", "GET, HEAD"), ("OPTIONS", "api/library", "GET, HEAD"), ("POST", "", "GET, HEAD"),
                                   ("TRACE", self.api("world"), "GET, HEAD"), ("BREW", "static/x.js", "GET, HEAD"), ("PUT", self.api("tracks"), "GET, HEAD")):
            with self.subTest(method=method, rel=rel):
                r = self.env.request(method, rel, body=b"x" if method in ("PUT", "POST", "PATCH") else None, headers={"Content-Type": "application/json"})
                self.assertEqual(r.status, 405)
                self.assertEqual(r.headers["allow"], allow)
                self.assertIn("error", r.json())

    def test_unknown_route_with_any_method_is_404_not_405(self):
        for method in ("POST", "DELETE", "PUT"):
            self.assertEqual(self.env.request(method, "api/nothing", body=b"{}", headers={"Content-Type": "application/json"}).status, 404)

    def test_the_closing_slash_is_added_when_it_is_missing(self):
        r = self.env.request("GET", f"/t/{self.env.srv.token}", absolute=True)
        self.assertEqual((r.status, r.headers["location"]), (307, self.env.base))

    def test_legacy_routes_of_the_technical_check_page(self):
        self.assertEqual(self.env.get("api/recordings").json()[0], {"id": self.rid, "label": "P01 - mock walk"})
        meta = self.env.get(self.api("meta")).json()
        self.assertEqual(meta["video"]["bytes"], len(VIDEO))
        for k in ("width", "height", "fps", "frames", "duration_s", "index_before_data"):
            self.assertIn(k, meta["video"])

    def test_video_ranges_through_the_registry(self):
        r = self.env.get(f"video/{self.rid}.mp4", headers={"Range": "bytes=1000-1999"})
        self.assertEqual((r.status, r.body, r.headers["content-range"]), (206, VIDEO[1000:2000], f"bytes 1000-1999/{len(VIDEO)}"))
        self.assertEqual(self.env.get(f"video/{self.rid}.mp4").body, VIDEO)

    def test_headers_json_is_not_cached_and_nothing_is_sniffed(self):
        for rel in ("api/library", self.api("session"), self.api("tracks"), self.api("gaze.bin"), f"video/{self.rid}.mp4", "api/nothing"):
            h = self.env.get(rel).headers
            with self.subTest(rel):
                self.assertEqual(h["cache-control"], "no-store")
                self.assertEqual(h["x-content-type-options"], "nosniff")
                self.assertEqual(h["referrer-policy"], "no-referrer")
                self.assertEqual(h["cross-origin-resource-policy"], "same-origin")
                self.assertNotIn("access-control-allow-origin", h)
                self.assertNotIn("content-security-policy", h)
        self.assertEqual(self.env.get("api/library").headers["server"].strip(), "GazeWake")


class Annotations(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.rid = self.env.rid
        self.url = f"api/rec/{self.rid}/annotations"

    def test_save_read_conflict_and_the_revision_in_the_session(self):
        self.assertEqual(self.env.get(self.url).json(), {"version": 1, "revision": 0, "items": []})
        r = self.env.put_annotations(0, [note(1), note(2, t1_ms=None)])
        self.assertEqual((r.status, r.json()), (200, {"revision": 1}))
        doc = self.env.get(self.url).json()
        contract.assert_ok(contract.check_annotations(doc))
        self.assertEqual((doc["revision"], [a["id"] for a in doc["items"]]), (1, ["n1", "n2"]))
        self.assertRegex(doc["items"][0]["created"], r"^\d{4}-")                              # the store stamps a missing 'created'
        self.assertEqual(self.env.get(f"api/rec/{self.rid}/session").json()["annotations"], {"revision": 1})
        stale = self.env.put_annotations(0, [])
        self.assertEqual(stale.status, 409)
        self.assertEqual(stale.json()["revision"], 1)
        self.assertIn("error", stale.json())
        self.assertEqual(len(self.env.get(self.url).json()["items"]), 2)                      # the refused save changed nothing
        self.assertEqual(self.env.put_annotations(None, [note(3)]).json(), {"revision": 2})   # null = overwrite
        self.assertEqual(self.env.put_annotations(2, []).json(), {"revision": 3})

    def test_the_file_name_uses_the_hash_of_the_recording_id(self):
        self.env.put_annotations(0, [note(1)])
        files = [p.name for p in self.env.ann_dir.iterdir()]
        self.assertEqual(files, [f"annotations_{annotations.store_key(self.env.recording_ids[self.rid])}.json"])
        self.assertNotIn(self.env.recording_ids[self.rid], files[0])

    def test_invalid_annotations_are_400_with_a_plain_sentence_and_save_nothing(self):
        for name, items in (("end before start", [note(1, t0_ms=9.0, t1_ms=1.0)]), ("too long", [note(1, label="x" * 201)]), ("not a list", {}),
                            ("unknown field", [note(1, colour="red")]), ("twice", [note(1), note(1)])):
            with self.subTest(name):
                r = self.env.put_annotations(0, items)
                self.assertEqual(r.status, 400)
                self.assertRegex(r.json()["error"], r"\.$")
        self.assertEqual(self.env.get(self.url).json()["revision"], 0)
        self.assertFalse(self.env.ann_dir.exists())

    def test_bad_request_bodies_are_400(self):
        h = {"Content-Type": "application/json"}
        for name, body in (("not json", b"{nope"), ("NaN", b'{"revision": null, "items": [{"id": "a", "lane": "L", "label": "", "t0_ms": NaN}]}'),
                           ("no items", b'{"revision": null}'), ("no revision", b'{"items": []}'), ("a list", b"[]"), ("not utf-8", b'{"revision": null, "items": []}\xff'),
                           ("deep", b"[" * 100000), ("revision as text", b'{"revision": "0", "items": []}')):
            with self.subTest(name):
                r = self.env.request("PUT", self.url, body=body, headers=h)
                self.assertEqual(r.status, 400, r.body)
                self.assertIn("error", r.json())
        r = self.env.request("PUT", self.url, body=b"", headers=h)
        self.assertEqual(r.status, 400)

    def test_exports(self):
        self.env.put_annotations(0, [note(2, label="=danger", t0_ms=65_000.0, t1_ms=66_000.0), note(1, label="first, \"quoted\"", t0_ms=1500.0, t1_ms=None, note="two\nlines")])
        r = self.env.get(f"api/rec/{self.rid}/export/annotations.csv")
        self.assertEqual((r.status, r.headers["content-type"]), (200, "text/csv; charset=utf-8"))
        self.assertEqual(r.headers["content-disposition"], 'attachment; filename="gazewake_annotations.csv"')
        self.assertTrue(r.body.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", r.body.replace(b"\r\n", b"").replace(b"two\nlines", b""))
        rows = list(csv.reader(io.StringIO(r.body.decode("utf-8-sig"), newline="")))
        self.assertEqual(rows[1][:5], ["Annotation", 'first, "quoted"', "1.500", "", "2026-05-28T22:26:41.500+02:00"])        # Vienna summer time = UTC + 2
        self.assertEqual((rows[1][6], rows[2][1]), ("two\nlines", "'=danger"))
        t = self.env.get(f"api/rec/{self.rid}/export/table.csv")
        self.assertEqual((t.status, t.body), (200, b"\xef\xbb\xbfminute,annotations\r\n0,2\r\n"))                     # the table gets the saved annotations
        self.assertEqual(t.headers["content-disposition"], 'attachment; filename="gazewake_table.csv"')

    def test_a_damaged_annotation_file_is_set_aside_and_the_page_is_told(self):
        self.env.ann_dir.mkdir()
        path = self.env.ann_dir / f"annotations_{annotations.store_key(self.env.recording_ids[self.rid])}.json"
        path.write_bytes(b"this is not json")
        s = self.env.get(f"api/rec/{self.rid}/session").json()
        contract.assert_ok(contract.check_session(s))
        self.assertEqual(s["annotations"], {"revision": 0})
        self.assertTrue(any("could not be read" in n for n in s["notes"]), s["notes"])
        self.assertTrue(any(p.name.endswith(".bad") for p in self.env.ann_dir.iterdir()))
        self.assertNotIn(str(self.env.ann_dir), json.dumps(s))
        self.assertEqual(self.env.put_annotations(0, [note(1)]).status, 200)                  # and saving works

    def test_a_disk_problem_is_a_plain_500_without_details(self):
        with mock.patch("os.replace", side_effect=OSError("secret disk detail")):
            r = self.env.put_annotations(0, [note(1)])
        self.assertEqual(r.status, 500)
        self.assertNotIn(b"secret", r.body)
        self.assertIn("could not save", r.json()["error"])
        self.assertEqual(self.env.get(self.url).json()["revision"], 0)

    def test_an_unknown_time_zone_makes_the_export_a_plain_error(self):
        self.env.put_annotations(0, [note(1)])
        self.env.srv.registry.session(self.rid).tz = "Mars/Olympus"
        r = self.env.get(f"api/rec/{self.rid}/export/annotations.csv")
        self.assertEqual(r.status, 500)
        self.assertIn("Mars/Olympus", r.json()["error"])


class Opening(unittest.TestCase):
    def test_eight_simultaneous_first_requests_open_the_recording_once(self):
        env = Env(open_delay=0.3)
        self.addCleanup(env.close)
        results, gate = [], threading.Barrier(8)

        def go(i):
            gate.wait()
            rel = ("session", "world", "tracks", "lanes", "route", "gaze.bin", "annotations", "meta")[i]
            results.append(env.get(f"api/rec/{env.rid}/{rel}").status)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [200] * 8)
        self.assertEqual(env.opens, [env.rid])                                                # one open for eight requests

    def test_recordings_are_opened_lazily_and_each_only_once(self):
        env = Env(n=3)
        self.addCleanup(env.close)
        self.assertEqual(env.get("api/library").status, 200)
        self.assertEqual(env.opens, [])                                                       # listing the library opens nothing
        env.get(f"api/rec/{env.entries[1].rid}/session")
        env.get(f"api/rec/{env.entries[1].rid}/tracks")
        self.assertEqual(env.opens, [env.entries[1].rid])

    def test_different_recordings_open_independently(self):
        env = Env(n=3, open_delay=1.0)
        self.addCleanup(env.close)
        t0 = time.time()
        threads = [threading.Thread(target=env.get, args=(f"api/rec/{e.rid}/world",)) for e in env.entries]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(env.opens), sorted(e.rid for e in env.entries))
        self.assertLess(time.time() - t0, 2.0)                                                # in parallel (about 1 s), not one after the other (about 3 s)

    def test_a_recording_that_cannot_be_opened_is_a_plain_500_and_is_tried_again(self):
        where, wearer = {}, str(uuid.uuid4())

        def fail(attempt):
            if attempt == 1:
                raise OSError(f"cannot open {where['zip']}")
            if attempt == 2:
                raise type("NeonError", (Exception,), {"__module__": "gazewake.neon"})(f"{where['zip']} has no gaze data for {wearer}")
            if attempt == 3:
                raise KeyError("internal detail")
        env = Env(fail=fail)
        self.addCleanup(env.close)
        where["zip"] = env.entries[0].zip_path
        errors = []
        with mock.patch.object(env.srv, "log", errors.append):
            first = env.get(f"api/rec/{env.rid}/session")
            second = env.get(f"api/rec/{env.rid}/session")
            third = env.get(f"api/rec/{env.rid}/session")
            fourth = env.get(f"api/rec/{env.rid}/session")
        self.assertEqual([r.status for r in (first, second, third, fourth)], [500, 500, 500, 200])           # a failure is not remembered
        self.assertIn("could not read this recording", first.json()["error"])
        self.assertIn("has no gaze data", second.json()["error"])                                            # a message of the data layer is plain by contract
        self.assertNotIn(wearer, second.body.decode())
        self.assertNotIn("walk.zip", second.body.decode())
        self.assertNotIn(Path(where["zip"]).parent.name, second.body.decode())
        self.assertEqual(third.json()["error"], "GazeWake could not open this recording.")
        for r in (first, second, third):
            self.assertNotIn(b"internal detail", r.body)
            self.assertNotIn(b"Traceback", r.body)
        self.assertEqual(len(errors), 3)
        self.assertEqual(len(env.opens), 4)

    def test_a_bug_in_a_route_is_a_plain_500_and_the_server_goes_on(self):
        env = Env()
        self.addCleanup(env.close)
        errors = []
        with mock.patch.object(FakeSession, "tracks_json", side_effect=ZeroDivisionError("internal detail")), mock.patch.object(env.srv, "log", errors.append):
            r = env.get(f"api/rec/{env.rid}/tracks")
        self.assertEqual((r.status, r.json()), (500, {"error": "GazeWake could not do this."}))
        self.assertEqual(len(errors), 1)
        self.assertNotIn("internal detail", errors[0])
        self.assertEqual(env.get(f"api/rec/{env.rid}/tracks").status, 200)

    def test_nan_in_a_route_is_a_plain_500_not_invalid_json(self):
        env = Env()
        self.addCleanup(env.close)
        with mock.patch.object(FakeSession, "route_json", lambda self: {"lat": [float("nan")]}):
            r = env.get(f"api/rec/{env.rid}/route")
        self.assertEqual(r.status, 500)
        self.assertIn("error", r.json())


class StaticFiles(unittest.TestCase):
    def setUp(self):
        self.web = tempfile.TemporaryDirectory()
        w = Path(self.web.name)
        (w / "js").mkdir()
        (w / "vendor" / "leaflet").mkdir(parents=True)
        files = {"index.html": "<!doctype html><title>app</title>", "spike.html": "<!doctype html>", "js/main.js": "export const x = 1;", "css.css": "body{}",
                 "data.json": "{}", "vendor/leaflet/LICENSE": "licence text", "notes.xyz": "unknown type", "icon.svg": "<svg/>", "readme.md": "# hi"}
        for name, text in files.items():
            (w / name).write_text(text, encoding="utf-8")
        p = mock.patch.object(server, "WEB_DIR", w)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.web.cleanup)
        self.env = Env()
        self.addCleanup(self.env.close)

    def test_files_and_content_types(self):
        for rel, ctype, body in (("static/js/main.js", "text/javascript; charset=utf-8", b"export const x = 1;"), ("static/css.css", "text/css; charset=utf-8", b"body{}"),
                                 ("static/data.json", "application/json", b"{}"), ("static/icon.svg", "image/svg+xml", b"<svg/>"), ("static/readme.md", "text/plain; charset=utf-8", b"# hi")):
            with self.subTest(rel):
                r = self.env.get(rel)
                self.assertEqual((r.status, r.headers["content-type"], r.body), (200, ctype, body))

    def test_the_app_page_and_its_policies(self):
        for rel in ("", "index.html"):
            r = self.env.get(rel)
            self.assertEqual((r.status, r.headers["content-type"]), (200, "text/html; charset=utf-8"))
            self.assertEqual(r.headers["referrer-policy"], "origin")
            csp = r.headers["content-security-policy"]
            for part in ("script-src 'self'", "https://tile.openstreetmap.org", "https://*.tile.openstreetmap.org", "blob:", "data:", "frame-ancestors 'none'", "connect-src 'self'"):
                self.assertIn(part, csp)
            self.assertNotIn("'unsafe-eval'", csp)
            self.assertNotIn("unsafe-inline", csp)                                                  # scripts and styles come from this server's files only
            self.assertIn("style-src 'self';", csp)
            self.assertNotRegex(csp, r"(script|style)-src[^;]*https?:")
        for rel in ("spike.html", "static/js/main.js", "api/library", "static/icon.svg"):
            self.assertEqual(self.env.get(rel).headers["referrer-policy"], "no-referrer", rel)                 # origin ONLY for the app page itself
        self.assertIn("content-security-policy", self.env.get("spike.html").headers)

    def test_unknown_missing_and_unlisted_files_are_404(self):
        for rel in ("static/missing.js", "static/notes.xyz", "static/index.html", "static/vendor/leaflet/LICENSE", "static/js", "static/js/", "static/vendor", "static/.hidden.js"):
            with self.subTest(rel):
                self.assertEqual(self.env.get(rel).status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
