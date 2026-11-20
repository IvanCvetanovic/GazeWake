"""Security tests of the server: Host, token, Origin, content type, body limits, path tricks (Windows device names, alternate data streams), error
bodies without leaks, bind address. Synthetic data only.   Run:  python -I -B -X utf8 tests/test_security.py"""
import http.client
import json
import re
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_routes import Env, note  # noqa: E402  (only these two names: importing the test classes would run them twice)
from gazewake import server  # noqa: E402


def raw(port, data, timeout=5.0, read=True):
    """Send raw bytes, return everything the server answers until it closes the connection (or `timeout`)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(data)
        out = b""
        while read:
            try:
                block = s.recv(65536)
            except (socket.timeout, ConnectionError):
                break
            if not block:
                break
            out += block
        return out
    finally:
        s.close()


def status_of(answer):
    m = re.match(rb"HTTP/1\.[01] (\d{3}) ", answer)
    return int(m.group(1)) if m else None


def body_of(answer):
    return answer.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in answer else b""


class Base(unittest.TestCase):
    selftest = False

    @classmethod
    def setUpClass(cls):
        cls.env = Env(selftest=cls.selftest)
        cls.port, cls.token, cls.rid = cls.env.port, cls.env.srv.token, cls.env.rid

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def get_raw(self, target, host=None, extra=b"", version=b"HTTP/1.1"):
        host = host or f"127.0.0.1:{self.port}"
        return raw(self.port, b"GET " + target + b" " + version + b"\r\nHost: " + host.encode() + b"\r\nConnection: close\r\n" + extra + b"\r\n")

    def assert_plain_json_error(self, answer, status):
        self.assertEqual(status_of(answer), status, answer[:200])
        body = json.loads(body_of(answer))
        self.assertEqual(list(body)[0], "error")
        self.assertLess(len(body["error"]), 300)
        return body


class HostAndToken(Base):
    def test_only_this_server_as_host_is_accepted(self):
        for host in ("evil.example", f"evil.example:{self.port}", f"127.0.0.1:{self.port + 1}", "127.0.0.1", "localhost", "", f"[::1]:{self.port}", f"0.0.0.0:{self.port}",
                     f"127.0.0.1:{self.port}.evil.example", f"127.0.0.1.evil.example:{self.port}", f"127.0.0.1:{self.port}@evil.example", f" 127.0.0.1:{self.port}x"):
            with self.subTest(host=host):
                r = self.env.get("api/library", host=host)
                self.assertEqual(r.status, 403)
                self.assertNotIn(host.encode() or b"\0", r.body)                              # the bad host is not echoed
        self.assertEqual(self.env.get("api/library", host=f"localhost:{self.port}").status, 200)
        self.assertEqual(self.env.get("api/library", host=f"LocalHost:{self.port}").status, 200)

    def test_a_request_without_a_host_header_is_refused(self):
        answer = raw(self.port, f"GET /t/{self.token}/api/library HTTP/1.0\r\n\r\n".encode())
        self.assertEqual(status_of(answer), 403)

    def test_the_host_is_checked_before_the_token(self):
        self.assertEqual(self.env.get("api/library", host="evil.example").status, 403)
        r = self.env.request("GET", "/t/wrong/api/library", absolute=True, host="evil.example")
        self.assertEqual(r.status, 403)

    def test_wrong_tokens_are_all_the_same_plain_404(self):
        wrong = ["", "wrong", self.token[:-1], self.token + "x", self.token.upper(), self.token[::-1], "x" * 10000, "%00", "..", "%2e%2e", "\u00e9", "%C3%A9",
                 self.token + "%2f", "t", "t/" + self.token]
        bodies = set()
        for t in wrong:
            with self.subTest(token=t[:20]):
                target = f"/t/{t}/api/library".encode("utf-8", "surrogateescape") if t != "\u00e9" else b"/t/\xe9/api/library"
                answer = self.get_raw(target)
                self.assertEqual(status_of(answer), 404, answer[:100])
                bodies.add(body_of(answer))
        self.assertEqual(bodies, {json.dumps({"error": "Not found."}, separators=(",", ":")).encode()})
        self.assertEqual(self.env.get("api/library").status, 200)                          # the server is still fine (a non-ASCII token must not crash it)

    def test_paths_without_the_token_prefix_are_404(self):
        for target in ("/", "/api/library", "/t/", "/t", "/T/" + self.token + "/", "/x/" + self.token + "/", "//" + self.token + "/", "/t//api/library", "*"):
            with self.subTest(target=target):
                self.assertEqual(status_of(self.get_raw(target.encode())), 404)

    def test_the_token_is_not_in_any_header_or_body_of_an_error(self):
        for answer in (self.get_raw(b"/t/wrong/"), self.get_raw(f"/t/{self.token}/api/nothing".encode()), self.get_raw(f"/t/{self.token}/api/library".encode(), host="evil.example")):
            self.assertNotIn(self.token.encode(), answer)

    def test_absolute_form_request_targets_still_need_a_good_host_and_token(self):
        good = f"http://127.0.0.1:{self.port}/t/{self.token}/api/library".encode()
        self.assertEqual(status_of(self.get_raw(good)), 200)
        self.assertEqual(status_of(self.get_raw(good, host="evil.example")), 403)
        self.assertEqual(status_of(self.get_raw(f"http://evil.example/t/{self.token}/api/library".encode(), host="evil.example")), 403)
        self.assertEqual(status_of(self.get_raw(f"http://127.0.0.1:{self.port}/t/wrong/api/library".encode())), 404)


class StaticPaths(Base):
    GOOD = ("index.html", "js/main.js", "css/app.css", "vendor/leaflet/leaflet.js", "a-b_c.d.js", "x" * 96 + ".js", "Spike.JS", "console.js", "nullable.js", "com10.js", "lpt.js")
    BAD = ("", ".", "..", "../x.js", "a/../x.js", "a/./x.js", "/x.js", "//x.js", "a//x.js", "a/", ".hidden", "a/.hidden.js", "x.js.", "a./x.js", " x.js", "x .js", "x.js ",
           "C:/x.js", "C:x.js", "c:\\x.js", "a\\x.js", "..\\x.js", "x.js::$DATA", "x.js:stream", "x.js:Zone.Identifier", "~1/x.js", "INDEX~1.HTM", "a*.js", "a?.js", "a|b.js",
           "a<b>.js", 'a"b.js', "a%b.js", "\u00e9.js", "a\x00b.js", "a\nb.js", "x" * 101 + ".js", "a/" * 100 + "x.js",
           "con", "CON", "Con.js", "con.", "prn", "aux", "AUX.txt", "nul", "NUL", "nul.js", "nul.tar.gz", "NuL.x.y", "com1", "COM1.js", "com9", "COM0", "lpt1", "LPT9.css", "lpt0",
           "js/con", "js/con.js", "con/x.js", "js/nul/x.js", "a/aux.b/c.js")

    def test_the_whitelist_decides_from_the_name_alone(self):
        for name in self.GOOD:
            with self.subTest(good=name[:30]):
                self.assertTrue(server.static_path_ok(name))
        for name in self.BAD:
            with self.subTest(bad=name[:30]):
                self.assertFalse(server.static_path_ok(name))

    def test_refused_names_answer_404_and_never_touch_the_file_system(self):
        targets = ["con", "CON.js", "nul", "NUL.css", "nul.tar.gz", "aux", "prn.txt", "com1", "COM9.js", "lpt1", "LPT9", "js/con", "js/nul.js", "con/x.js", "..", "../x.js",
                   "a/../x.js", "x.js.", "x.js%20", "x.js::$DATA", "x.js:stream", "C:/x.js", "C%3A/x.js", "a%5Cx.js", ".hidden", "INDEX~1.HTM", "a*.js", "%2e%2e/x.js"]
        touched = AssertionError("the file system was touched for a refused name")
        with mock.patch.object(server.Path, "resolve", side_effect=touched), mock.patch.object(server.Path, "is_file", side_effect=touched), \
                mock.patch.object(server.Path, "read_bytes", side_effect=touched), mock.patch.object(server.Path, "exists", side_effect=touched), \
                mock.patch("builtins.open", side_effect=touched), mock.patch("os.stat", side_effect=touched):
            for target in targets:
                with self.subTest(target=target):
                    answer = self.get_raw(f"/t/{self.token}/static/{target}".encode())
                    self.assertEqual(status_of(answer), 404, answer[:150])

    def test_device_names_in_every_spelling_over_http(self):
        for name in ("con", "CON", "nul", "NUL.js", "nul.tar.gz", "aux", "prn", "com1", "COM1.css", "lpt1", "LPT9.js", "js/con", "js/nul.js", "con/x.js",
                     "%63on", "n%75l", "%6eul.js", "NuL", "con%2ejs"):
            with self.subTest(name=name):
                started = time.time()
                answer = self.get_raw(f"/t/{self.token}/static/{name}".encode())
                self.assertEqual(status_of(answer), 404)
                self.assertLess(time.time() - started, 3)                                    # opening 'nul' or 'con' for real could hang

    def test_path_tricks_over_http_are_all_404(self):
        for target in ("static/../../README.md", "static/..%2f..%2fREADME.md", "static/%2e%2e/%2e%2e/README.md", "static/..%5c..%5cREADME.md", "static/%2e%2e%5cREADME.md",
                       "static/C:/Windows/win.ini", "static/C%3A/Windows/win.ini", "static/C%3A%5CWindows%5Cwin.ini", "static/spike.js::$DATA", "static/spike.js%3A%3A%24DATA",
                       "static/spike.js:Zone.Identifier", "static/spike.js.", "static/spike.js%20", "static/SPIKE~1.JS", "static/%5C%5Clocalhost%5Cc$%5Cwindows%5Cwin.ini",
                       "static//server/share/x.js", "static/%00", "static/spike.js%00.png", "static/..%00/x", "video/../../x.mp4", f"video/{self.rid}.mp4/../../x",
                       "static/%0d%0aSet-Cookie:%20x=1", "static/\u00e9"):
            with self.subTest(target=target):
                answer = self.get_raw(f"/t/{self.token}/{target}".encode("utf-8"))
                self.assertEqual(status_of(answer), 404)
                self.assertNotIn(b"Set-Cookie", answer)
                self.assertEqual(json.loads(body_of(answer)), {"error": "Not found."})

    def test_nothing_outside_the_web_folder_is_served(self):
        self.assertEqual(self.env.get("static/../server.py").status, 404)
        self.assertEqual(self.env.get("static/__init__.py").status, 404)                      # a real file next to web/, but no known type and not below web/
        self.assertEqual(self.env.get("static/web/index.html").status, 404)


class WritesNeedTheRightCredentials(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.port, self.token, self.rid = self.env.port, self.env.srv.token, self.env.rid

    def put(self, **kw):
        headers = {"Content-Type": "application/json"}
        headers.update(kw.pop("headers", {}))
        revision = kw.pop("revision", None)
        body = kw.pop("body", None)
        if body is None:
            body = json.dumps({"revision": revision, "items": [note(1)]})
        return self.env.request("PUT", f"api/rec/{self.rid}/annotations", body=body, headers=headers, **kw)

    def nothing_was_saved(self):
        self.assertFalse(self.env.ann_dir.exists() and list(self.env.ann_dir.glob("annotations_*.json")))

    def test_origin_must_be_absent_or_the_servers_own(self):
        own = (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")
        for origin in ("http://evil.example", "null", f"http://127.0.0.1:{self.port + 1}", "http://127.0.0.1", f"http://127.0.0.1:{self.port}/", f"https://127.0.0.1:{self.port}",
                       f"http://127.0.0.1:{self.port}.evil.example", f"http://evil.example:{self.port}", f"HTTP://127.0.0.1:{self.port}", f"http://[::1]:{self.port}", ""):
            with self.subTest(origin=origin):
                r = self.put(headers={"Origin": origin})
                self.assertEqual(r.status, 403)
                self.assertNotIn(origin.encode() or b"\0", r.body)
        self.nothing_was_saved()
        for origin in own:
            r = self.put(headers={"Origin": origin}, revision=None)
            self.assertEqual(r.status, 200, origin)
        self.assertEqual(self.put().status, 200)                                           # no Origin header at all (a script, not a browser page)

    def test_two_origin_headers_are_refused(self):
        body = json.dumps({"revision": None, "items": []}).encode()
        answer = raw(self.port, (f"PUT /t/{self.token}/api/rec/{self.rid}/annotations HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                                 f"Origin: http://127.0.0.1:{self.port}\r\nOrigin: http://evil.example\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body)
        self.assertEqual(status_of(answer), 403)

    def test_content_type_must_be_json(self):
        for ctype in (None, "text/plain", "text/plain; charset=utf-8", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", "application/jsonx",
                      "application/json; charset=latin-1", "text/json", "application/xml", ""):
            with self.subTest(ctype=ctype):
                body = json.dumps({"revision": None, "items": [note(1)]})
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
                c.putrequest("PUT", f"{self.env.base}api/rec/{self.rid}/annotations", skip_host=True)
                c.putheader("Host", f"127.0.0.1:{self.port}")
                if ctype is not None:                                                        # None = no Content-Type header at all
                    c.putheader("Content-Type", ctype)
                c.putheader("Content-Length", str(len(body)))
                c.endheaders(body.encode())
                self.assertEqual(c.getresponse().status, 415)
                c.close()
        self.nothing_was_saved()
        for ok in ("application/json", "application/json; charset=utf-8", "APPLICATION/JSON", "application/json;charset=UTF-8"):
            with self.subTest(ok=ok):
                self.assertEqual(self.put(headers={"Content-Type": ok}).status, 200)

    def test_the_host_is_checked_for_writes_too(self):
        r = self.put(host="evil.example")
        self.assertEqual(r.status, 403)
        self.nothing_was_saved()

    def test_a_wrong_token_cannot_write(self):
        r = self.env.request("PUT", f"/t/wrong/api/rec/{self.rid}/annotations", absolute=True, body=b"{}", headers={"Content-Type": "application/json"})
        self.assertEqual(r.status, 404)
        self.nothing_was_saved()


class BodyLimits(Base):
    def head(self, extra):
        return (f"PUT /t/{self.token}/api/rec/{self.rid}/annotations HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n{extra}Connection: keep-alive\r\n\r\n").encode()

    def test_a_body_over_one_megabyte_is_refused_without_being_read_and_the_connection_is_closed(self):
        smuggled = f"GET /t/{self.token}/api/library HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        answer = raw(self.port, self.head("Content-Length: 2000000\r\n") + b"x" * 100 + smuggled)
        self.assert_plain_json_error(answer, 413)
        self.assertEqual(answer.count(b"HTTP/1.1 "), 1)                                    # the bytes after the head were not taken for a second request
        self.assertIn(b"Connection: close", answer)

    def test_limits_at_the_edge(self):
        big = json.dumps({"revision": None, "items": [note(i, label="e" * 100, note="n" * 1900, t0_ms=float(i), t1_ms=None) for i in range(440)]}).encode()
        self.assertTrue(900_000 < len(big) < 1_000_000, len(big))
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/annotations", body=big, headers={"Content-Type": "application/json"}).status, 200)
        over = big + b" " * (1_000_001 - len(big))
        self.assertEqual(len(over), 1_000_001)
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/annotations", body=over, headers={"Content-Type": "application/json"}).status, 413)
        exact = big + b" " * (1_000_000 - len(big))
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/annotations", body=exact, headers={"Content-Type": "application/json"}).status, 200)

    def test_a_write_refused_at_the_door_does_not_have_its_body_read_as_the_next_request(self):
        body = json.dumps({"revision": None, "items": []}).encode()
        smuggled = f"GET /t/{self.token}/api/library HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        for name, head in (("wrong host", f"PUT /t/{self.token}/api/rec/{self.rid}/annotations HTTP/1.1\r\nHost: evil.example\r\n"),
                           ("wrong token", f"PUT /t/wrong/api/rec/{self.rid}/annotations HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"),
                           ("no token and no slash", f"PUT /t/{self.token} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"),
                           ("unknown route", f"PUT /t/{self.token}/api/nothing HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n")):
            with self.subTest(name):
                answer = raw(self.port, (head + f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body + smuggled)
                self.assertIn(status_of(answer), (403, 404))
                self.assertEqual(answer.count(b"HTTP/1.1 "), 1, answer[:300])                   # no second answer: the body was not taken for a request
                self.assertIn(b"Connection: close", answer)

    def test_an_oversize_body_still_gets_its_answer_every_time(self):
        for _ in range(12):                                                                       # without a bounded wait before closing, Windows resets some of these
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("PUT", f"{self.env.base}api/rec/{self.rid}/annotations", body=b"x" * 1_900_000,
                      headers={"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
            self.assertEqual(c.getresponse().status, 413)
            c.close()

    def test_bad_lengths(self):
        for extra, status in (("", 411), ("Content-Length: abc\r\n", 400), ("Content-Length: -5\r\n", 400), ("Content-Length: +5\r\n", 400), ("Content-Length: 1e3\r\n", 400),
                              ("Content-Length: 0x10\r\n", 400), ("Content-Length: 99999999999999999999\r\n", 400), ("Content-Length: 5\r\nContent-Length: 6\r\n", 400),
                              ("Transfer-Encoding: chunked\r\n", 411), ("Content-Length: 5\r\nTransfer-Encoding: chunked\r\n", 411), ("Content-Length: 0\r\n", 400)):
            with self.subTest(extra=extra):
                answer = raw(self.port, self.head(extra) + b"{}   ")
                self.assert_plain_json_error(answer, status)

    def test_a_body_shorter_than_announced_does_not_hang_forever(self):
        with mock.patch.object(server.Handler, "timeout", 1):
            started = time.time()
            answer = raw(self.port, self.head("Content-Length: 100\r\n") + b'{"revision"', timeout=6)
        self.assertLess(time.time() - started, 5)
        self.assertEqual(answer, b"")                                                        # the server dropped the connection
        self.assertEqual(self.env.get("api/library").status, 200)

    def test_an_idle_connection_is_dropped(self):
        with mock.patch.object(server.Handler, "timeout", 1):
            started = time.time()
            self.assertEqual(raw(self.port, f"GET /t/{self.token}/api/lib".encode(), timeout=6), b"")
        self.assertLess(time.time() - started, 5)
        self.assertGreater(server.Handler.timeout, 0)
        self.assertLessEqual(server.Handler.timeout, 120)


class WeirdRequests(Base):
    def test_requests_http_server_rejects_itself_are_plain_json_too(self):
        cases = {"a very long address": (b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: x\r\n\r\n", 414),
                 "garbage": (b"this is not http\r\n\r\n", 400),
                 "unsupported version": (b"GET / HTTP/9.9\r\nHost: x\r\n\r\n", 505),
                 "http2 preface": (b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n", 505)}
        for name, (data, status) in cases.items():
            with self.subTest(name):
                answer = raw(self.port, data)
                body = self.assert_plain_json_error(answer, status)
                self.assertNotIn("Traceback", json.dumps(body))
        many = b"GET / HTTP/1.1\r\nHost: x\r\n" + b"".join(b"X-%d: y\r\n" % i for i in range(150)) + b"\r\n"
        self.assert_plain_json_error(raw(self.port, many), 431)
        long_header = b"GET / HTTP/1.1\r\nHost: x\r\nX: " + b"a" * 70000 + b"\r\n\r\n"
        self.assert_plain_json_error(raw(self.port, long_header), 431)
        self.assertEqual(self.env.get("api/library").status, 200)

    def test_no_cors_headers_and_a_preflight_is_refused(self):
        r = self.env.request("OPTIONS", "api/library", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "PUT"})
        self.assertEqual(r.status, 405)
        for resp in (r, self.env.get("api/library", headers={"Origin": "http://evil.example"}), self.env.get("nothing")):
            self.assertFalse([h for h in resp.headers if h.startswith("access-control-")])

    def test_error_bodies_leak_nothing(self):
        e = self.env
        answers = [e.get("api/nothing"), e.get(f"api/rec/0123456789abcdef/session"), e.get("api/library", host="evil.example"), e.request("DELETE", "api/library"),
                   e.request("PUT", f"api/rec/{self.rid}/annotations", body=b"{}", headers={"Content-Type": "text/plain"}),
                   e.request("PUT", f"api/rec/{self.rid}/annotations", body=b"{nope", headers={"Content-Type": "application/json"}),
                   e.get(f"video/{self.rid}.mp4", headers={"Range": "bytes=99999999-"}), e.get("static/nul"), e.get("static/missing.js"),
                   e.request("POST", "api/selftest", body=b"{}", headers={"Content-Type": "application/json"})]
        forbidden = [self.token, self.rid, e.recording_ids[self.rid], str(e.tmp.name), "Traceback", "File \"", ".py", "gazewake", "Python", "walk.zip", "annotations_", "127.0.0.1", "localhost"]
        for r in answers:
            text = r.body.decode("utf-8", "replace")
            with self.subTest(status=r.status, body=text[:60]):
                self.assertGreaterEqual(r.status, 400)
                self.assertEqual(r.headers["content-type"], "application/json")
                self.assertEqual(list(json.loads(text)), ["error"] if r.status != 409 else ["error", "revision"])
                for bad in forbidden:
                    self.assertNotIn(bad, text)
                    self.assertFalse(any(bad in v for v in r.headers.values() if v != r.headers.get("allow")), (bad, r.headers))

    def test_the_server_header_does_not_name_the_python_version(self):
        h = self.env.get("api/library").headers
        self.assertNotIn("python", h["server"].lower())
        self.assertNotIn("python", json.dumps(h).lower())


class BindAddress(Base):
    def test_the_server_listens_on_the_loopback_address_only(self):
        self.assertEqual(self.env.srv.server_address[0], "127.0.0.1")
        try:
            own = socket.gethostbyname(socket.gethostname())
        except OSError:
            self.skipTest("this PC does not know its own network address")
        if own.startswith("127."):
            self.skipTest("this PC has no address other than the loopback one")
        with self.assertRaises(OSError):
            socket.create_connection((own, self.port), timeout=3).close()                     # the PC's own network address does not reach the server

    def test_no_other_program_can_share_the_port(self):
        with self.assertRaises(OSError):
            server.GazeWakeServer([], port=self.port, annotations_dir=self.env.ann_dir)
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)                                # what a hijacking program would try
        try:
            with self.assertRaises(OSError):
                s.bind(("127.0.0.1", self.port))
        finally:
            s.close()


class SelftestRoute(unittest.TestCase):
    def post(self, env, body=b'{"ok": true}', **kw):
        h = {"Content-Type": "application/json"}
        h.update(kw.pop("headers", {}))
        return env.request("POST", "api/selftest", body=body, headers=h, **kw)

    def test_it_does_not_exist_unless_switched_on(self):
        env = Env()
        self.addCleanup(env.close)
        self.assertEqual(self.post(env).status, 404)
        self.assertEqual(env.srv.selftest_results, [])
        self.assertFalse(env.srv.selftest_event.is_set())

    def test_when_switched_on_it_takes_json_from_this_server_only(self):
        env = Env(selftest=True)
        self.addCleanup(env.close)
        seen = []
        env.srv.on_selftest = seen.append
        self.assertEqual(self.post(env).status, 204)
        self.assertEqual((env.srv.selftest_results, seen, env.srv.selftest_event.is_set()), ([{"ok": True}], [{"ok": True}], True))
        self.assertEqual(self.post(env, headers={"Origin": "http://evil.example"}).status, 403)
        self.assertEqual(self.post(env, host="evil.example").status, 403)
        self.assertEqual(self.post(env, headers={"Content-Type": "text/plain"}).status, 415)
        self.assertEqual(self.post(env, body=b"not json").status, 400)
        self.assertEqual(self.post(env, body=b'{"a": NaN}').status, 400)
        self.assertEqual(self.post(env, body=b"x" * 1_000_001).status, 413)
        self.assertEqual(env.request("GET", "api/selftest").status, 204)         # GET only says "this server is in self-test mode" (the e2e page asks first)
        self.assertEqual(len(env.srv.selftest_results), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
