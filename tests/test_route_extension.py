"""The extension points for feature modules (gazewake/routes.py, docs/FEATURES_SPEC.md section 0): a registered route is served with the same
checks as the built-in ones. Synthetic data only.   Run:  python -I -B -X utf8 tests/test_route_extension.py"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_routes import Env  # noqa: E402
from gazewake import routes, server  # noqa: E402
from gazewake.routes import HttpError, Request, Response, route  # noqa: E402


class Extension(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()

        @route("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/echo")
        def echo(req: Request) -> Response:
            session = req.session()
            return Response.json({"rid_ok": session.rid == req.params["rid"], "x": req.num("x", default=1.5, lo=0, hi=10), "n": req.integer("n", default=3, lo=1, hi=9),
                                  "keys": sorted(req.query)})

        @route(("PUT", "POST"), r"api/rec/(?P<rid>[0-9a-f]{16})/thing")
        def thing(req: Request) -> Response:
            return Response.json({"got": req.json(), "method": req.method})

        @route("GET", r"api/boom")
        def boom(req: Request) -> Response:
            raise HttpError(409, "Please wait a moment.", fields={"revision": 7})

        @route("GET", r"api/nan")
        def nan(req: Request) -> Response:
            return Response.json({"a": float("nan")})

        @route("GET", r"api/table")
        def table(req: Request) -> Response:
            return Response.csv("a,b\r\n1,2\r\n", "my table/../x.csv")

        @route("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/session")             # a built-in pattern: never reached
        def shadow(req: Request) -> Response:
            return Response.json({"shadowed": True})

        routes.feature("echo-feature")
        cls.env = Env(n=1, selftest=True)
        cls.rid = cls.env.rid

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.snapshot.__exit__(None, None, None)
        routes.FEATURES.discard("echo-feature")

    def test_a_registered_route_is_served_with_its_session_and_query(self):
        r = self.env.get(f"api/rec/{self.rid}/echo?x=2.5&n=4&extra=1")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json(), {"rid_ok": True, "x": 2.5, "n": 4, "keys": ["extra", "n", "x"]})
        self.assertEqual(r.headers["content-type"], "application/json")
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        d = self.env.get(f"api/rec/{self.rid}/echo").json()
        self.assertEqual((d["x"], d["n"]), (1.5, 3))                        # defaults

    def test_bad_numbers_are_refused_in_plain_words(self):
        for q in ("x=abc", "x=-1", "x=11", "x=nan", "x=inf", "n=0", "n=10", "n=1.5x"):
            r = self.env.get(f"api/rec/{self.rid}/echo?{q}")
            self.assertEqual(r.status, 400, q)
            self.assertIn("must be a number", r.json()["error"], q)

    def test_an_unknown_recording_is_404_and_checks_still_apply(self):
        self.assertEqual(self.env.get("api/rec/0123456789abcdef/echo").status, 404)
        self.assertEqual(self.env.get(f"api/rec/{self.rid}/echo", host="evil.example").status, 403)
        self.assertEqual(self.env.get(f"api/rec/{self.rid}/echo", absolute=False, host=f"127.0.0.1:{self.env.port}").status, 200)
        self.assertEqual(self.env.request("GET", f"/t/wrong/api/rec/{self.rid}/echo", absolute=True).status, 404)

    def test_methods_head_and_405(self):
        self.assertEqual(self.env.request("HEAD", f"api/rec/{self.rid}/echo").status, 200)
        r = self.env.request("DELETE", f"api/rec/{self.rid}/echo")
        self.assertEqual(r.status, 405)
        r = self.env.get(f"api/rec/{self.rid}/thing")
        self.assertEqual(r.status, 405)
        self.assertEqual(r.headers["allow"], "POST, PUT")

    def test_writes_need_json_and_the_right_origin(self):
        h = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.env.port}"}
        r = self.env.request("PUT", f"api/rec/{self.rid}/thing", body=json.dumps({"a": [1, 2]}), headers=h)
        self.assertEqual((r.status, r.json()), (200, {"got": {"a": [1, 2]}, "method": "PUT"}))
        r = self.env.request("POST", f"api/rec/{self.rid}/thing", body=json.dumps({"b": 1}), headers=h)
        self.assertEqual((r.status, r.json()["method"]), (200, "POST"))
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/thing", body="{}", headers={**h, "Origin": "http://evil.example"}).status, 403)
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/thing", body="{}", headers={"Content-Type": "text/plain"}).status, 415)
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/thing", body="not json", headers=h).status, 400)
        self.assertEqual(self.env.request("PUT", f"api/rec/{self.rid}/thing", body="x" * 1_000_001, headers=h).status, 413)

    def test_an_http_error_keeps_its_plain_sentence_and_fields(self):
        r = self.env.get("api/boom")
        self.assertEqual((r.status, r.json()), (409, {"error": "Please wait a moment.", "revision": 7}))

    def test_nan_never_goes_out_as_invalid_json(self):
        r = self.env.get("api/nan")
        self.assertEqual(r.status, 500)
        self.assertIn("cannot be shown", r.json()["error"])

    def test_csv_response_has_a_safe_file_name(self):
        r = self.env.get("api/table")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers["content-type"], "text/csv; charset=utf-8")
        self.assertEqual(r.headers["content-disposition"], 'attachment; filename="my_table_.._x.csv"')

    def test_built_in_routes_win(self):
        d = self.env.get(f"api/rec/{self.rid}/session").json()
        self.assertNotIn("shadowed", d)
        self.assertIn("echo-feature", d["features"])                        # the session JSON lists the installed features

    def test_a_long_query_is_refused(self):
        r = self.env.get(f"api/rec/{self.rid}/echo?" + "a=" + "b" * 2100)
        self.assertEqual(r.status, 400)
        r = self.env.get(f"api/rec/{self.rid}/echo?" + "&".join(f"k{i}=1" for i in range(30)))
        self.assertEqual(r.status, 400)

    def test_the_compare_page_route_exists_and_has_the_app_page_headers(self):
        r = self.env.get("compare")
        self.assertIn(r.status, (200, 404))                                 # 404 until compare.html exists
        if r.status == 200:
            self.assertEqual(r.headers["referrer-policy"], "origin")
        self.assertEqual(self.env.get("static/Compare.HTML").status, 404)   # one address only, in any letter case

    def test_a_route_table_snapshot_restores(self):
        before = len(routes._ROUTES)
        with routes.Snapshot():
            @route("GET", r"api/temp")
            def temp(req):
                return Response.json({})
            self.assertEqual(len(routes._ROUTES), before + 1)
        self.assertEqual(len(routes._ROUTES), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
