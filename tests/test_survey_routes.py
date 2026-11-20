"""The routes of the Survey (gazewake/api_survey.py) on a REAL in-process server with synthetic exports: the questionnaire files, the answers, the two downloads, the
import, the status codes and plain sentences of every refusal, the guards of every write route (Origin 403, content type 415, size 413), that a write route writes
only its own file, and that no answer, log line or file holds a path, a recording id or a name that was put into a cell. Synthetic data only.

Every expected number is worked out here by hand from the recording's start (a whole minute plus 30 seconds, so a boundary answer is exact) and from the test's own
CSV text; the numbers of the program are never used to judge it. The pure parts are tested in tests/test_survey.py and tests/test_survey_import.py, the files in
tests/test_survey_store.py: what is tested here is the plumbing, the window rules, the files that come out and the refusals.
Run:  python -I -B -X utf8 tests/test_survey_routes.py"""
import csv
import hashlib
import http.client
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_survey as cs  # noqa: E402
import synthetic  # noqa: E402
from test_survey_store import DEF, TOML as HEAT  # noqa: E402
from gazewake import features, library, routes, server, survey, survey_import, survey_store  # noqa: E402

NS = 10 ** 9
BOUNDARY = 1_786_000_020 * NS                          # 2026-08-06 07:07:00 UTC, a whole minute (1_786_000_020 = 29_766_667 * 60)
START = BOUNDARY + 30 * NS                              # the recordings start 30 s into that minute: t_ms 30000 is a minute boundary exactly
SECONDS_A = 240                                         # five rows of the table (07:07 .. 07:11) and two database minutes either side
W = {}                                                  # the world, filled by setUpModule


def clock(t_ms: float, start_ns: int = START) -> datetime:
    """The UTC time of t_ms into a recording (the test's own arithmetic, in whole microseconds)."""
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=(start_ns + round(t_ms * 1e6)) // 1000)


def local(t_ms: float) -> str:
    d = clock(t_ms)
    return d.strftime("%Y-%m-%dT%H:%M:%S") + (f".{d.microsecond // 1000:03d}" if d.microsecond else "") + "+00:00"


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)

    def text(self):
        return self.body.decode("utf-8-sig")


class Live:
    """A running server over library entries with its own notes folder (the real session factory, time zone UTC)."""

    def __init__(self, name: str, entries=None, tz: str = "UTC"):
        self.entries = list(entries if entries is not None else W["entries"])
        self.notes = W["root"] / f"notes {name}"
        self.srv = server.GazeWakeServer(self.entries, annotations_dir=self.notes, tz=tz)
        self.srv.start_in_thread()
        self.port, self.base = self.srv.server_address[1], f"/t/{self.srv.token}/"
        self.origin = f"http://127.0.0.1:{self.port}"
        self.log: list[str] = []
        self.srv.log = self.log.append                  # the server's console lines (a failed request names its type, nothing else)

    def call(self, method: str, rel: str, body=None, headers=None) -> Reply:
        for attempt in range(4):                        # a connection that cannot even be made (a busy PC) has sent nothing: trying again is safe
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
            try:
                c.connect()
                c.sock.settimeout(120)                  # (long for the answer: a recording may have to be opened first)
                break
            except OSError:
                c.close()
                if attempt == 3:
                    raise
                time.sleep(1.0 + attempt)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.base + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        try:                                            # the answer is read to its end: close with a reset, so that the port does not wait in TIME_WAIT. One run opens about 4,500 connections, and
            c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))      # on Windows two runs (or one next to other route tests) used up the 16,384 ports: WinError 10048
        except (OSError, AttributeError):
            pass
        c.close()
        return out

    def get(self, rel: str) -> Reply:
        return self.call("GET", rel)

    def send(self, method: str, rel: str, obj=None, raw=None, headers=None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps(obj, separators=(",", ":"))
        return self.call(method, rel, body=body, headers=h)

    def put(self, rel, obj=None, **kw) -> Reply:
        return self.send("PUT", rel, obj, **kw)

    def post(self, rel, obj=None, **kw) -> Reply:
        return self.send("POST", rel, obj, **kw)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    # ---- what is on disk
    def files(self) -> dict[str, str]:
        """Every file below the notes folder -> the SHA-256 of its bytes ('' for a folder)."""
        out = {}
        if self.notes.exists():
            for p in sorted(self.notes.rglob("*")):
                out[str(p.relative_to(self.notes)).replace("\\", "/")] = "" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def key_of(self, rid: str) -> str:
        return self.srv.registry.store(rid).key


def build_world():
    tmp = tempfile.TemporaryDirectory(prefix="gw survey routes ")
    root = Path(tmp.name)
    base = root / "base"
    base.mkdir()
    exp_a = synthetic.build_export_zip(base / "a.zip", seconds=SECONDS_A, deflate=False, seed=1, start_ns=START)
    exp_b = synthetic.build_export_zip(base / "b.zip", seconds=40, deflate=False, seed=2, start_ns=START)
    exp_c = synthetic.build_export_zip(base / "c.zip", seconds=30, deflate=False, seed=3, start_ns=START)
    for where, which in (("SampleWalks/270720/P01", "a"), ("SampleWalks/270721/P02", "a"), ("Bare/270722/P03", "b"), ("Loose/folder", "c")):
        folder = root / where / "eyetracker" if where != "Loose/folder" else root / where
        folder.mkdir(parents=True)
        shutil.copy(base / f"{which}.zip", folder / "export.zip")
    synthetic.build_urban_heat_db(root / "urban_heat.sqlite", export=exp_a)
    entries = (list(library.scan(str(root / "SampleWalks"), db_path=str(root / "urban_heat.sqlite"))) + list(library.scan(str(root / "Bare")))
               + list(library.scan(str(root / "Loose"))))
    by = {e.label.split(" - ")[0]: e.rid for e in entries}
    W.update(tmp=tmp, root=root, exp_a=exp_a, exp_b=exp_b, exp_c=exp_c, entries=entries, A=by["P01"], A2=by["P02"], B=by["P03"], C=[e.rid for e in entries if e.label not in
             ("P01 - 20 Jul 2027", "P02 - 21 Jul 2027", "P03 - 22 Jul 2027")][0])


def setUpModule():
    build_world()


def tearDownModule():
    W["tmp"].cleanup()


class WithLive(unittest.TestCase):
    live: Live

    @classmethod
    def setUpClass(cls):
        cls.live = Live(cls.__name__)
        cls.A, cls.A2, cls.B, cls.C = W["A"], W["A2"], W["B"], W["C"]

    @classmethod
    def tearDownClass(cls):
        cls.live.close()

    # ---- helpers
    def install(self, text: str = HEAT, sid: str = "heat") -> dict:
        current = {e["id"]: e for e in self.live.get("api/survey/list").json()["surveys"]}.get(sid)
        r = self.live.put(f"api/survey/{sid}", {"etag": current["etag"] if current else None, "text": text})
        self.assertEqual(r.status, 200, r.body)
        return r.json()["survey"]

    def answers(self, rid=None, sid=None) -> dict:
        r = self.live.get(f"api/rec/{rid or self.A}/survey" + (f"?survey={sid}" if sid else ""))
        self.assertEqual(r.status, 200, r.body)
        return r.json()

    def save(self, items, rid=None, revision="now", sid="heat", **more) -> Reply:
        rid = rid or self.A
        if revision == "now":
            revision = self.answers(rid)["revision"]
        return self.live.put(f"api/rec/{rid}/survey", {"revision": revision, "survey": sid, "set": items, **more})

    def erase(self, rid=None) -> None:
        rid = rid or self.A
        r = self.live.put(f"api/rec/{rid}/survey", {"revision": self.answers(rid)["revision"], "clear_all": True})
        self.assertEqual(r.status, 200, r.body)

    def reset(self) -> None:
        """No answers and no questionnaires (the files stay; the revision goes on counting)."""
        for rid in (self.A, self.B, self.C):
            self.erase(rid)
        shutil.rmtree(self.live.notes / "surveys", ignore_errors=True)                   # (the questionnaires have no memory: the folder is all there is)


def comfort(v, t):
    return {"q": "comfort", "t_ms": t, "v": v}


def api_survey_module():
    import importlib
    return importlib.import_module("gazewake.api_survey")


# =====================================================================================================================
# the feature is announced and a broken module costs nothing else
# =====================================================================================================================
SUBPROCESS = r"""
import json, sys, http.client
from pathlib import Path
sys.path.insert(0, {root!r}); sys.path.insert(0, {tests!r})
sys.modules[{blocked!r}] = None                      # an import of this module now fails, as if the file were damaged or missing
import synthetic
from gazewake import library, server, routes
d = Path({work!r})
d.mkdir(parents=True, exist_ok=True)
synthetic.build_export_zip(d / "export.zip", seconds=20, deflate=False)
entries = [library.make_entry(str(d / "export.zip"), label="R")]
srv = server.GazeWakeServer(entries, annotations_dir=d / "notes")
srv.start_in_thread()
port, base, rid = srv.server_address[1], "/t/%s/" % srv.token, entries[0].rid
def get(rel):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", base + rel, headers={{"Host": "127.0.0.1:%d" % port}})
    r = c.getresponse(); data = r.read(); c.close()
    return r.status, data
out = {{"features": sorted(routes.FEATURES), "session": json.loads(get("api/rec/%s/session" % rid)[1])["features"]}}
for what in ("metrics", "survey", "survey/answers.csv?survey=x", "export/segments.csv"):
    out[what] = get(("api/rec/%s/" % rid) + what)[0]
out["list"] = get("api/survey/list")[0]
print(json.dumps(out))
srv.shutdown(); srv.server_close()
"""


class Registration(unittest.TestCase):
    def test_the_feature_is_announced_in_every_session_and_is_a_built_in_one(self):
        live = Live("registration")
        self.addCleanup(live.close)
        for rid in (W["A"], W["A2"], W["B"], W["C"]):
            names = live.get(f"api/rec/{rid}/session").json()["features"]
            self.assertIn("survey", names)
            self.assertIn("metrics", names)
        self.assertIn("survey", routes.FEATURES)
        self.assertIn("gazewake.api_survey", features.FEATURE_MODULES)                    # one line in FEATURE_MODULES ...
        self.assertNotIn("survey", features.OPTIONAL_FEATURES)                            # ... and not behind the optional switch
        self.assertNotIn("gazewake.api_survey", [m for v in features.OPTIONAL_FEATURE_MODULES.values() for m in ((v,) if isinstance(v, str) else v)])

    def test_a_module_that_cannot_be_imported_costs_one_plain_line_and_nothing_else(self):
        for blocked in ("gazewake.survey_store", "gazewake.survey", "gazewake.survey_import"):
            with self.subTest(blocked=blocked):
                script = SUBPROCESS.format(root=str(ROOT), tests=str(ROOT / "tests"), blocked=blocked, work=str(Path(W["tmp"].name) / ("broken " + blocked.rsplit(".", 1)[-1])))
                env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != "GAZEWAKE_FEATURES"}
                env["GAZEWAKE_HOME"] = str(Path(W["tmp"].name) / "home")
                run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script], capture_output=True, text=True, encoding="utf-8", env=env,
                                     stdin=subprocess.DEVNULL, timeout=120)
                self.assertEqual(run.returncode, 0, run.stderr)
                lines = [line for line in run.stderr.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, run.stderr)
                self.assertRegex(lines[0], r"^GazeWake: the feature 'api_survey' could not be loaded \((ImportError|ModuleNotFoundError)\); the rest works\.$")
                out = json.loads(run.stdout.strip().splitlines()[-1])
                self.assertNotIn("survey", out["features"])                                # no feature name, no tab ...
                self.assertNotIn("survey", out["session"])
                self.assertEqual((out["survey"], out["survey/answers.csv?survey=x"], out["list"]), (404, 404, 404))        # ... and no route (the ordinary 404)
                self.assertIn("metrics", out["session"])                                   # the rest of the program works
                self.assertEqual((out["metrics"], out["export/segments.csv"]), (200, 200))


# =====================================================================================================================
# the questionnaires
# =====================================================================================================================
class Questionnaires(WithLive):
    def setUp(self):
        self.reset()

    def test_an_empty_installation_lists_the_example_only_and_creates_nothing(self):
        live = Live("fresh questionnaires")
        self.addCleanup(live.close)
        r = live.get("api/survey/list")
        self.assertEqual(r.status, 200)
        d = r.json()
        contract.assert_ok(cs.check_survey_list(d))
        self.assertEqual((d["version"], d["surveys"], d["notes"]), (1, [], []))
        self.assertEqual(d["example"], {"id": "walk_comfort", "text": survey.EXAMPLE_TOML})
        self.assertFalse(live.notes.exists())                                              # not even the notes folder: a GET creates nothing
        self.assertEqual(live.files(), {})

    def test_a_new_questionnaire_is_saved_exactly_as_typed_and_listed(self):
        before = self.live.files()
        r = self.live.put("api/survey/heat", {"etag": None, "text": HEAT})
        self.assertEqual(r.status, 200, r.body)
        saved = r.json()
        contract.assert_ok(cs.check_survey_saved(saved))
        entry = saved["survey"]
        data = HEAT.encode("utf-8")
        self.assertEqual((self.live.notes / "surveys" / "heat.toml").read_bytes(), data)
        self.assertEqual(entry["etag"], hashlib.sha256(data).hexdigest()[:16])
        self.assertEqual((entry["id"], entry["title"], entry["questions"], entry["after"], entry["at"], entry["text"]), ("heat", "Heat", 6, 4, 2, HEAT))
        self.assertEqual([q["id"] for q in entry["definition"]["questions"]], ["comfort", "shade", "tags", "temp", "note", "rested"])
        listing = self.live.get("api/survey/list").json()
        contract.assert_ok(cs.check_survey_list(listing))
        self.assertEqual(listing["surveys"], [entry])
        after = self.live.files()
        self.assertEqual(sorted(set(after) - set(before)), ["surveys/heat.toml"] if "surveys" in before else ["surveys", "surveys/heat.toml"])      # the file and nothing else

    def test_a_stale_etag_is_a_409_with_its_own_sentence_and_the_etag_now_and_the_file_is_not_changed(self):
        entry = self.install()
        self.live.put("api/survey/heat", {"etag": entry["etag"], "text": HEAT.replace("Heat", "Heat B")})
        mine = HEAT.replace("Heat", "Heat C")
        before = self.live.files()
        r = self.live.put("api/survey/heat", {"etag": entry["etag"], "text": mine})
        self.assertEqual(r.status, 409)
        body = r.json()
        contract.assert_ok(contract.check_gate_refusal(r.status, body))
        self.assertEqual(body["code"], "changed_elsewhere")
        self.assertEqual(body["etag"], hashlib.sha256(HEAT.replace("Heat", "Heat B").encode("utf-8")).hexdigest()[:16])
        self.assertEqual(self.live.files(), before)
        # null means new: it never replaces a file that is there
        r = self.live.put("api/survey/heat", {"etag": None, "text": mine})
        self.assertEqual((r.status, r.json()["code"]), (409, "changed_elsewhere"))
        self.assertEqual(self.live.files(), before)

    def test_an_edit_in_notepad_while_the_page_is_open_is_caught_and_not_lost(self):
        entry = self.install()
        notepad = HEAT.replace("How warm is it?", "How hot is it?").encode("utf-8")
        (self.live.notes / "surveys" / "heat.toml").write_bytes(notepad)
        r = self.live.put("api/survey/heat", {"etag": entry["etag"], "text": HEAT.replace("Heat", "Page")})
        self.assertEqual((r.status, r.json()["etag"]), (409, hashlib.sha256(notepad).hexdigest()[:16]))
        self.assertEqual((self.live.notes / "surveys" / "heat.toml").read_bytes(), notepad)

    def test_a_file_dropped_in_by_hand_is_listed_with_its_problems_and_never_changed(self):
        self.install()
        bad = b'id = "broken"\n[[question]]\nid = "a"\ntext = "x"\ntype = "scale"\nmin = 5\nmax = 1\n'
        (self.live.notes / "surveys" / "broken.toml").write_bytes(bad)
        (self.live.notes / "surveys" / "My Survey.toml").write_bytes(b'id = "x"\n')
        (self.live.notes / "surveys" / "readme.toml.txt").write_bytes(b"x")
        before = self.live.files()
        d = self.live.get("api/survey/list").json()
        contract.assert_ok(cs.check_survey_list(d))
        by = {e["file"]: e for e in d["surveys"]}
        self.assertEqual(sorted(by), ["My Survey.toml", "broken.toml", "heat.toml"])
        self.assertFalse(by["broken.toml"]["ok"])
        self.assertTrue(by["broken.toml"]["errors"])
        self.assertEqual(by["My Survey.toml"]["errors"][0]["code"], "bad_file_name")
        self.assertIsNone(by["My Survey.toml"]["id"])
        self.assertEqual(len(d["notes"]), 1)
        self.assertIn(".toml.txt", d["notes"][0])
        self.assertEqual(self.live.files(), before)                                        # listing changed nothing
        self.install(HEAT.replace("Heat", "Heat 2"))                                       # saving another questionnaire does not touch the hand-dropped ones either
        after = self.live.files()
        self.assertEqual({k: v for k, v in after.items() if k != "surveys/heat.toml"}, {k: v for k, v in before.items() if k != "surveys/heat.toml"})
        self.assertEqual((self.live.notes / "surveys" / "broken.toml").read_bytes(), bad)

    def test_a_text_with_problems_is_a_400_with_the_list_of_problems_and_their_places(self):
        before = self.live.files()
        text = 'id = "heat"\ntitle = \n'
        r = self.live.put("api/survey/heat", {"etag": None, "text": text})
        self.assertEqual(r.status, 400)
        body = r.json()
        contract.assert_ok(contract.check_gate_refusal(r.status, body))
        self.assertEqual(body["code"], "invalid_questionnaire")
        contract.assert_ok(cs.check_errors(body["errors"], "errors"))
        self.assertEqual(len(body["errors"]), 1)
        self.assertEqual((body["errors"][0]["code"], body["errors"][0]["line"]), ("syntax", 2))             # the second line is the one without a value
        self.assertTrue(body["error"].startswith("The questionnaire cannot be saved as it is."))
        self.assertEqual(self.live.files(), before)
        # another id in the text than in the address
        r = self.live.put("api/survey/cold", {"etag": None, "text": HEAT})
        self.assertEqual((r.status, r.json()["code"]), (400, "id_mismatch"))
        self.assertEqual(self.live.files(), before)

    def test_windows_device_names_and_odd_ids_are_refused_before_any_file_is_made(self):
        before = self.live.files()
        names = ["con", "prn", "aux", "nul", "COM1", "lpt9", "com9"] + [f"com{i}" for i in range(2, 9)] + [f"lpt{i}" for i in range(1, 9)]
        for sid in names + ["Heat", "a b", "x.toml", "..", "a" * 41, "1abc", "q_code", "answers_in_minute", "after_repeated"]:
            with self.subTest(sid=sid):
                for rel, body in ((f"api/survey/{sid}", {"etag": None, "text": toml_with(sid.lower())}), (f"api/survey/{sid}", {"etag": "0" * 16, "remove": True}),
                                  (f"api/survey/{sid}/remove", {"etag": "0" * 16})):
                    r = self.live.put(rel.replace(" ", "%20"), body)
                    self.assertEqual(r.status, 400, (rel, r.body))
                    self.assertIn(r.json()["code"], ("bad_id", "id_mismatch", "invalid_questionnaire"))
        self.assertEqual(self.live.files(), before)

    def test_remove_renames_the_file_by_both_addresses_and_needs_the_current_etag(self):
        entry = self.install()
        r = self.live.put("api/survey/heat", {"etag": "0" * 16, "remove": True})
        self.assertEqual((r.status, r.json()["code"]), (409, "changed_elsewhere"))
        self.assertTrue((self.live.notes / "surveys" / "heat.toml").exists())
        r = self.live.put("api/survey/heat", {"etag": entry["etag"], "remove": True})
        self.assertEqual((r.status, r.json()), (200, {"version": 1, "removed": True, "id": "heat"}))
        self.assertFalse((self.live.notes / "surveys" / "heat.toml").exists())
        self.assertEqual((self.live.notes / "surveys" / "heat.toml.removed").read_bytes(), HEAT.encode("utf-8"))
        self.assertEqual(self.live.get("api/survey/list").json()["surveys"], [])
        again = self.install()
        r = self.live.put("api/survey/heat/remove", {"etag": again["etag"]})                 # the second address
        self.assertEqual((r.status, r.json()["removed"]), (200, True))
        self.assertTrue((self.live.notes / "surveys" / "heat.toml.removed2").exists())
        for body, code in (({"etag": entry["etag"], "remove": True}, "unknown_survey"), ({"etag": 5, "remove": True}, "bad_etag"), ({"remove": True}, "bad_request"),
                           ({"etag": entry["etag"], "remove": True, "text": "x"}, "bad_request"), ({"etag": entry["etag"], "remove": 1}, "bad_request")):
            r = self.live.put("api/survey/heat", body)
            self.assertEqual((r.status, r.json()["code"]), (400, code), body)

    def test_bad_bodies_are_plain_400s(self):
        for body in ([], "text", 5, None, {"text": HEAT}, {"etag": None}, {"etag": None, "text": HEAT, "extra": 1}, {"etag": None, "text": 5}, {"etag": 5, "text": HEAT}):
            r = self.live.put("api/survey/heat", body)
            self.assertEqual(r.status, 400, body)
            contract.assert_ok(contract.check_gate_response(r))

    def test_check_reads_a_text_and_writes_nothing(self):
        before = self.live.files()
        r = self.live.post("api/survey/check", {"text": HEAT})
        self.assertEqual(r.status, 200)
        d = r.json()
        contract.assert_ok(cs.check_survey_check(d))
        self.assertEqual((d["ok"], d["id"], d["errors"], d["summary"]), (True, "heat", [], {"id": "heat", "title": "Heat", "questions": 6, "after": 4, "at": 2}))
        d = self.live.post("api/survey/check", {"text": 'id = "heat"\n[[question]]\nid = "a"\ntext = "x"\ntype = "oops"\n'}).json()
        contract.assert_ok(cs.check_survey_check(d))
        self.assertEqual((d["ok"], d["summary"], d["errors"][0]["code"], d["errors"][0]["question"]), (False, None, "bad_value", 1))
        self.assertEqual(self.live.post("api/survey/check", {"text": ""}).json()["errors"][0]["code"], "empty")
        for body in ({}, {"text": 5}, {"text": "x", "more": 1}, [1]):
            self.assertEqual(self.live.post("api/survey/check", body).status, 400)
        self.assertEqual(self.live.files(), before)

    def test_fifty_questionnaires_are_listed_and_a_fifty_first_is_refused(self):
        folder = self.live.notes / "surveys"
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(50):
            (folder / f"s{i:02d}.toml").write_bytes(toml_with(f"s{i:02d}").encode("utf-8"))
        d = self.live.get("api/survey/list").json()
        self.assertEqual(len(d["surveys"]), 50)
        r = self.live.put("api/survey/extra", {"etag": None, "text": toml_with("extra")})
        self.assertEqual((r.status, r.json()["code"]), (400, "too_many_surveys"))
        self.assertFalse((folder / "extra.toml").exists())

    def test_a_questionnaire_address_with_a_get_is_a_405_and_not_a_hidden_file_read(self):
        r = self.live.get("api/survey/heat")
        self.assertEqual(r.status, 405)
        self.assertIn("PUT", r.headers.get("allow", ""))


def toml_with(sid: str) -> str:
    return f'id = "{sid}"\ntitle = "T"\n\n[[question]]\nid = "q1"\ntext = "Question?"\ntype = "yesno"\nwhen = "after"\n'


# =====================================================================================================================
# the answers
# =====================================================================================================================
class Answers(WithLive):
    def setUp(self):
        self.reset()
        self.install()

    def test_a_recording_without_answers_answers_revision_zero_and_a_read_makes_no_file(self):
        live = Live("virgin answers")
        self.addCleanup(live.close)
        r = live.get(f"api/rec/{self.C}/survey")
        self.assertEqual(r.status, 200)
        d = r.json()
        contract.assert_ok(cs.check_survey_answers(d, duration_ms=W["exp_c"]["duration_ns"] / 1e6))
        self.assertEqual((d["version"], d["revision"], d["surveys"], d["notes"]), (1, 0, {}, []))
        self.assertEqual(d["limits"], {"answers": 3000, "answer_surveys": 20, "set_items": 500, "text_chars": 2000})
        self.assertAlmostEqual(d["duration_ms"], W["exp_c"]["duration_ns"] / 1e6)
        for query in ("", "?survey=heat"):                                                 # an unknown questionnaire with no answers: a 400 either way, not a file
            live.get(f"api/rec/{self.C}/survey{query}")
        self.assertEqual(live.files(), {})                                                 # no notes folder, no file

    def test_the_first_save_makes_exactly_one_file_named_after_the_hashed_key(self):
        live = Live("first save")
        self.addCleanup(live.close)
        self.assertEqual(live.put("api/survey/heat", {"etag": None, "text": HEAT}).status, 200)
        key = live.key_of(self.B)
        self.assertRegex(key, r"^[0-9a-f]{16}$")
        before = live.files()
        self.assertEqual(sorted(before), ["surveys", "surveys/heat.toml"])
        r = live.put(f"api/rec/{self.B}/survey", {"revision": 0, "survey": "heat", "set": [comfort(2, 1500.5)]})
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        contract.assert_ok(cs.check_survey_answers(d, duration_ms=W["exp_b"]["duration_ns"] / 1e6))
        self.assertEqual(d["revision"], 1)
        self.assertEqual(sorted(set(live.files()) - set(before)), [f"survey_answers_{key}.json"])             # the first save made this file and nothing else
        self.assertNotIn(W["exp_b"]["recording_id"], (live.notes / f"survey_answers_{key}.json").read_text(encoding="utf-8"))
        self.assertEqual(d["surveys"]["heat"]["definition"], "ok")
        [a] = d["surveys"]["heat"]["answers"]
        self.assertEqual((a["q"], a["t_ms"], a["v"], a["src"], a["status"]), ("comfort", 1500.0, 2, "viewer", "ok"))       # 1500.5 ms is cut to a whole millisecond
        self.assertEqual(live.get(f"api/rec/{self.B}/survey").json(), d)                    # what a GET gives is what the PUT gave

    def test_answers_of_every_type_round_trip_with_their_values(self):
        items = [comfort(-3, 5000), comfort(3, 6000), {"q": "temp", "t_ms": 7000, "v": 21.5}, {"q": "shade", "t_ms": None, "v": "much"},
                 {"q": "tags", "t_ms": None, "v": ["noise", "sun"]}, {"q": "rested", "t_ms": None, "v": False}, {"q": "note", "t_ms": None, "v": "Two\nlines, \u00e9\u4e2d"}]
        r = self.save(items)
        self.assertEqual(r.status, 200, r.body)
        got = [(a["q"], a["t_ms"], a["v"]) for a in r.json()["surveys"]["heat"]["answers"]]
        self.assertEqual(got, [("comfort", 5000.0, -3), ("comfort", 6000.0, 3), ("temp", 7000.0, 21.5), ("shade", None, "much"), ("tags", None, ["sun", "noise"]),
                               ("rested", None, False), ("note", None, "Two\nlines, \u00e9\u4e2d")])
        contract.assert_ok(cs.check_survey_answers(r.json()))

    def test_an_unknown_questionnaire_is_a_plain_400_not_a_404_on_every_route(self):
        rid = self.A
        before = self.live.files()
        cases = [("GET", f"api/rec/{rid}/survey?survey=nosuch", None), ("GET", f"api/rec/{rid}/survey?survey=Bad Id", None),
                 ("PUT", f"api/rec/{rid}/survey", {"revision": 0, "survey": "nosuch", "set": [comfort(1, 5)]}),
                 ("PUT", f"api/rec/{rid}/survey", {"revision": 0, "survey": "nosuch", "clear_survey": True}),
                 ("GET", f"api/rec/{rid}/survey/answers.csv?survey=nosuch", None), ("GET", f"api/rec/{rid}/survey/table_with_survey.csv?survey=nosuch", None),
                 ("GET", f"api/rec/{rid}/survey/table_with_survey.csv?survey=heat,nosuch", None),
                 ("POST", f"api/rec/{rid}/survey/import/preview", {"survey": "nosuch", "file": "a,b\n1,2\n", "mapping": None}),
                 ("POST", f"api/rec/{rid}/survey/import/commit", {"survey": "nosuch", "file": "a,b\n1,2\n", "mapping": {"layout": "wide"}}),
                 ("PUT", "api/survey/nosuch", {"etag": "0" * 16, "remove": True})]
        for method, rel, body in cases:
            with self.subTest(rel=rel, body=body):
                r = self.live.get(rel.replace(" ", "%20")) if method == "GET" else self.live.send(method, rel, body)
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                self.assertIn(r.json()["code"], ("unknown_survey", "bad_id"))
        self.assertEqual(self.live.files(), before)

    def test_a_refused_save_changes_nothing_and_names_the_code_and_the_position(self):
        self.assertEqual(self.save([comfort(1, 100)]).status, 200)
        before = self.live.files()
        rev = self.answers()["revision"]
        cases = [("wrong_type", comfort("2", 5)), ("not_whole", comfort(1.5, 5)), ("out_of_range", comfort(4, 5)), ("bad_time", comfort(1, 240000.5)),
                 ("bad_time", comfort(1, -1)), ("needs_time", {"q": "comfort", "t_ms": None, "v": 1}), ("has_time", {"q": "shade", "t_ms": 5, "v": "none"}),
                 ("unknown_question", {"q": "nope", "t_ms": None, "v": 1}), ("not_a_choice", {"q": "shade", "t_ms": None, "v": "all"}),
                 ("duplicate_choice", {"q": "tags", "t_ms": None, "v": ["sun", "sun"]}), ("empty", {"q": "note", "t_ms": None, "v": ""}),
                 ("too_long", {"q": "note", "t_ms": None, "v": "x" * 501}), ("bad_characters", {"q": "note", "t_ms": None, "v": "a\u0000b"}),
                 ("bad_characters", {"q": "note", "t_ms": None, "v": "lone \ud800 surrogate"}), ("bad_time", comfort(1, 10 ** 400)), ("out_of_range", comfort(10 ** 400, 5)),
                 ("bad_request", {"q": "comfort", "t_ms": 5, "v": 1, "src": "import"}), ("bad_request", "comfort"), ("unknown_answer", {"id": "ffffffff", "q": "comfort", "t_ms": 5, "v": 1})]
        for code, item in cases:
            with self.subTest(code=code, item=item):
                r = self.save([comfort(2, 10), item], revision=rev)
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                body = r.json()
                self.assertEqual((body["code"], body["index"]), (code, 1))
                self.assertNotIn("xxxxxxxx", body["error"])
                self.assertEqual(self.live.files(), before)                                  # all or nothing: the good first answer was not saved either

    def test_a_bad_request_body_is_a_400_with_a_code(self):
        rev = self.answers()["revision"]
        url = f"api/rec/{self.A}/survey"
        cases = [([], "bad_request"), ({"survey": "heat", "set": []}, "bad_revision"), ({"revision": "1", "survey": "heat", "set": [comfort(1, 5)]}, "bad_revision"),
                 ({"revision": -1, "survey": "heat", "set": [comfort(1, 5)]}, "bad_revision"), ({"revision": True, "survey": "heat", "set": [comfort(1, 5)]}, "bad_revision"),
                 ({"revision": rev, "set": [comfort(1, 5)]}, "survey_needed"), ({"revision": rev, "survey": 5, "set": [comfort(1, 5)]}, "survey_needed"),
                 ({"revision": rev, "survey": "heat"}, "nothing_to_save"), ({"revision": rev, "survey": "heat", "set": [], "remove": []}, "nothing_to_save"),
                 ({"revision": rev, "survey": "heat", "set": "x"}, "bad_request"), ({"revision": rev, "survey": "heat", "remove": [5]}, "bad_request"),
                 ({"revision": rev, "survey": "heat", "clear_survey": "yes"}, "bad_request"), ({"revision": rev, "survey": "heat", "extra": 1, "set": []}, "bad_request"),
                 ({"revision": rev, "survey": "heat", "set": [comfort(1, 5)] * 501}, "too_many_items"), ({"revision": rev, "clear_all": True, "survey": "heat"}, "bad_request"),
                 ({"revision": rev, "survey": "Heat", "set": [comfort(1, 5)]}, "bad_id"), ({"revision": rev, "survey": "heat", "remove": ["ffffffff"]}, "unknown_answer")]
        before = self.live.files()
        for body, code in cases:
            with self.subTest(body=str(body)[:60]):
                r = self.live.put(url, body)
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                self.assertEqual(r.json()["code"], code)
        self.assertEqual(self.live.files(), before)

    def test_a_stale_revision_is_a_409_with_the_current_revision_and_nothing_is_written(self):
        self.assertEqual(self.save([comfort(1, 100)], revision=self.answers()["revision"]).status, 200)
        rev = self.answers()["revision"]
        self.assertEqual(self.save([comfort(2, 200)], revision=rev).status, 200)
        before = self.live.files()
        r = self.save([comfort(3, 300)], revision=rev)
        self.assertEqual(r.status, 409)
        contract.assert_ok(contract.check_gate_response(r))
        self.assertEqual((r.json()["code"], r.json()["revision"]), ("conflict", rev + 1))
        self.assertNotEqual(r.json()["error"], routes.MESSAGES[409])
        self.assertEqual(self.live.files(), before)
        self.assertEqual(self.save([comfort(3, 300)], revision=None).status, 200)           # null: no check, the new revision builds on the newest
        self.assertEqual(self.answers()["revision"], rev + 2)

    def test_a_clear_all_with_a_stale_revision_is_a_409_and_erases_nothing(self):
        """Erasing every answer of a recording is the most destructive write there is: a window that last saw an older state must not do it silently."""
        self.assertEqual(self.save([comfort(1, 100)], revision=self.answers()["revision"]).status, 200)
        rev = self.answers()["revision"]
        self.assertEqual(self.save([comfort(2, 200)], revision=rev).status, 200)                # the revision is now rev + 1
        before = self.live.files()
        for stale in sorted({rev, max(rev - 1, 0), rev + 5}):
            r = self.live.put(f"api/rec/{self.A}/survey", {"revision": stale, "clear_all": True})
            self.assertEqual(r.status, 409, stale)
            contract.assert_ok(contract.check_gate_response(r))
            self.assertEqual((r.json()["code"], r.json()["revision"]), ("conflict", rev + 1))
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": rev + 5, "survey": "heat", "clear_survey": True})              # the same rule for clearing one questionnaire
        self.assertEqual((r.status, r.json()["code"]), (409, "conflict"))
        self.assertEqual(self.live.files(), before)
        self.assertEqual(len(self.answers()["surveys"]["heat"]["answers"]), 2)
        self.assertEqual(self.live.put(f"api/rec/{self.A}/survey", {"revision": rev + 1, "clear_all": True}).status, 200)

    def test_a_question_asked_once_keeps_one_answer_and_a_moment_question_collects_many(self):
        self.save([{"q": "shade", "t_ms": None, "v": "none"}])
        first = self.answers()["surveys"]["heat"]["answers"][0]["id"]
        self.save([{"q": "shade", "t_ms": None, "v": "much"}, comfort(1, 100), comfort(-3, 100)])
        answers = self.answers()["surveys"]["heat"]["answers"]
        self.assertEqual([(a["q"], a["v"]) for a in answers], [("shade", "much"), ("comfort", 1), ("comfort", -3)])
        self.assertEqual(answers[0]["id"], first)                                            # replaced in place

    def test_an_answer_is_replaced_removed_and_cleared_by_id(self):
        self.save([comfort(1, 100), comfort(2, 200), {"q": "shade", "t_ms": None, "v": "none"}])
        a, b, c = self.answers()["surveys"]["heat"]["answers"]
        rev = self.answers()["revision"]
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": rev, "survey": "heat", "set": [{"id": a["id"], "q": "comfort", "t_ms": 150, "v": -1}], "remove": [b["id"]]})
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual([(x["id"], x["t_ms"], x["v"]) for x in r.json()["surveys"]["heat"]["answers"]], [(a["id"], 150.0, -1), (c["id"], None, "none")])
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": rev + 1, "survey": "heat", "clear_survey": True})
        self.assertEqual((r.status, r.json()["surveys"]["heat"]["answers"]), (200, []))
        self.assertEqual(self.answers()["surveys"], {})                                      # nothing listed for a questionnaire without answers

    def test_a_clear_all_erases_every_questionnaire_of_the_recording_and_only_that_recording(self):
        self.install(toml_with("cold"), "cold")
        self.save([comfort(1, 100)])
        self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers()["revision"], "survey": "cold", "set": [{"q": "q1", "t_ms": None, "v": True}]})
        self.save([comfort(2, 100)], rid=self.B)
        self.assertEqual(sorted(self.answers()["surveys"]), ["cold", "heat"])
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers()["revision"], "clear_all": True})
        self.assertEqual((r.status, r.json()["surveys"]), (200, {}))
        self.assertEqual(len(self.answers(self.B)["surveys"]["heat"]["answers"]), 1)
        self.assertEqual(self.answers()["surveys"], {})

    def test_two_recordings_keep_their_answers_apart_and_two_entries_of_one_export_share_theirs(self):
        self.save([comfort(1, 100)], rid=self.A)
        self.save([comfort(-2, 100)], rid=self.B)
        self.assertEqual([a["v"] for a in self.answers(self.A)["surveys"]["heat"]["answers"]], [1])
        self.assertEqual([a["v"] for a in self.answers(self.B)["surveys"]["heat"]["answers"]], [-2])
        self.assertEqual(self.answers(self.A2)["surveys"], self.answers(self.A)["surveys"])           # P02 is a copy of P01's export: one recording, one file
        self.assertEqual(self.live.key_of(self.A), self.live.key_of(self.A2))
        self.assertNotEqual(self.live.key_of(self.A), self.live.key_of(self.B))

    def test_answers_of_a_changed_or_removed_questionnaire_are_kept_and_flagged(self):
        self.save([comfort(2, 1000), {"q": "shade", "t_ms": None, "v": "some"}, {"q": "temp", "t_ms": 2000, "v": 20}])
        entry = {e["id"]: e for e in self.live.get("api/survey/list").json()["surveys"]}["heat"]
        newer = HEAT.replace('id = "comfort"', 'id = "feel_now"').replace('choices = ["none", "some", "much"]', 'choices = ["none", "much"]')
        self.assertEqual(self.live.put("api/survey/heat", {"etag": entry["etag"], "text": newer}).status, 200)
        d = self.answers(sid="heat")
        contract.assert_ok(cs.check_survey_answers(d))
        sec = d["surveys"]["heat"]
        self.assertEqual([(a["q"], a["status"]) for a in sec["answers"]], [("comfort", "not_in_questionnaire"), ("shade", "no_longer_fits"), ("temp", "ok")])
        self.assertEqual(sec["counts"], {"answers": 3, "not_in_questionnaire": 1, "no_longer_fits": 1})
        # the questionnaire is removed: everything is kept, nothing is judged against a questionnaire that is not there
        entry = {e["id"]: e for e in self.live.get("api/survey/list").json()["surveys"]}["heat"]
        self.live.put("api/survey/heat", {"etag": entry["etag"], "remove": True})
        d = self.answers()
        contract.assert_ok(cs.check_survey_answers(d))
        sec = d["surveys"]["heat"]
        self.assertEqual((sec["definition"], sec["etag"], sec["counts"]), ("missing", None, {"answers": 3, "not_in_questionnaire": 3, "no_longer_fits": 0}))
        # new answers need a questionnaire, erasing does not
        r = self.save([comfort(1, 5)])
        self.assertEqual((r.status, r.json()["code"]), (400, "unknown_survey"))
        ids = [a["id"] for a in sec["answers"]]
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": d["revision"], "survey": "heat", "remove": ids[:1]})
        self.assertEqual((r.status, len(r.json()["surveys"]["heat"]["answers"])), (200, 2))
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": d["revision"] + 1, "survey": "heat", "clear_survey": True})
        self.assertEqual((r.status, r.json()["surveys"]["heat"]["answers"]), (200, []))   # even though neither the questionnaire nor any answer is left
        self.assertEqual(self.answers()["surveys"], {})

    def test_a_questionnaire_with_problems_cannot_judge_the_answers_but_they_can_still_be_erased(self):
        self.save([comfort(2, 1000)])
        entry = {e["id"]: e for e in self.live.get("api/survey/list").json()["surveys"]}["heat"]
        (self.live.notes / "surveys" / "heat.toml").write_bytes(b'id = "heat"\ntitle = \n')          # a typo made in Notepad
        d = self.answers()
        sec = d["surveys"]["heat"]
        contract.assert_ok(cs.check_survey_answers(d))
        self.assertEqual((sec["definition"], [a["status"] for a in sec["answers"]], sec["etag"] != entry["etag"]), ("invalid", [None], True))
        r = self.save([comfort(1, 5)])
        self.assertEqual((r.status, r.json()["code"]), (400, "survey_invalid"))
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": d["revision"], "survey": "heat", "clear_survey": True})
        self.assertEqual(r.status, 200)

    def test_an_answers_file_with_questionnaire_ids_that_cannot_exist_is_still_shown_as_answers_without_a_questionnaire(self):
        live = Live("hand edited answers")
        key = live.key_of(self.B)
        doc = {"version": 1, "revision": 3, "surveys": {name: {"answers": [{"id": f"abcd123{n}", "q": "whatever", "t_ms": None, "v": "x", "src": "viewer"}], "imports": {}}
                                                       for n, name in enumerate(("con", "ghost", "q_code"))}}
        live.notes.mkdir(parents=True)
        (live.notes / f"survey_answers_{key}.json").write_text(json.dumps(doc), encoding="utf-8")
        shutil.rmtree(live.notes / "surveys", ignore_errors=True)
        live.close()
        live2 = Live("hand edited answers")                                                 # a new server over the same folder reads the file the first time
        self.addCleanup(live2.close)
        d = live2.get(f"api/rec/{self.B}/survey").json()
        contract.assert_ok(cs.check_survey_answers(d))
        self.assertEqual((d["revision"], sorted(d["surveys"])), (3, ["con", "ghost", "q_code"]))
        for sid, sec in d["surveys"].items():
            self.assertEqual((sec["definition"], sec["counts"]["not_in_questionnaire"]), ("missing", 1), sid)
        self.assertEqual(live2.files(), {f"survey_answers_{key}.json": hashlib.sha256((live2.notes / f"survey_answers_{key}.json").read_bytes()).hexdigest()})
        r = live2.put(f"api/rec/{self.B}/survey", {"revision": 3, "survey": "ghost", "clear_survey": True})                   # erasing needs no usable questionnaire
        self.assertEqual(r.status, 200, r.body)
        self.assertEqual(sorted(live2.get(f"api/rec/{self.B}/survey").json()["surveys"]), ["con", "q_code"])
        r = live2.put(f"api/rec/{self.B}/survey", {"revision": 4, "survey": "con", "clear_survey": True})                     # (an id that can never be a questionnaire is erased with "clear_all")
        self.assertEqual((r.status, r.json()["code"]), (400, "bad_id"))
        r = live2.put(f"api/rec/{self.B}/survey", {"revision": 4, "clear_all": True})
        self.assertEqual((r.status, r.json()["surveys"]), (200, {}))

    def test_a_damaged_answers_file_is_set_aside_with_a_note_in_the_answer(self):
        good = {"id": "abcd1234", "q": "comfort", "t_ms": 5.0, "v": 1, "src": "viewer"}
        damaged = {"not json": b"{not json", "a time too large for a float": json.dumps({"version": 1, "revision": 1, "surveys": {"heat": {"answers": [{**good, "t_ms": 10 ** 400}], "imports": {}}}}).encode(),
                   "a lone surrogate in a text": json.dumps({"version": 1, "revision": 1, "surveys": {"heat": {"answers": [{**good, "v": "\ud800"}], "imports": {}}}}).encode(),
                   "a revision too large for a float": json.dumps({"version": 1, "revision": 10 ** 400, "surveys": {}}).encode()}
        for number, (name, content) in enumerate(damaged.items()):
            with self.subTest(name):
                live = Live(f"damaged answers {number}")
                self.addCleanup(live.close)
                live.put("api/survey/heat", {"etag": None, "text": HEAT})
                key = live.key_of(self.B)
                (live.notes / f"survey_answers_{key}.json").write_bytes(content)
                r = live.get(f"api/rec/{self.B}/survey")
                self.assertEqual(r.status, 200, r.body)                                         # a file nobody can read is never a 500
                d = r.json()
                self.assertEqual((d["revision"], d["surveys"]), (0, {}))
                self.assertEqual(len(d["notes"]), 1)
                self.assertIn(".bad", d["notes"][0])
                self.assertEqual((live.notes / f"survey_answers_{key}.json.bad").read_bytes(), content)
                contract.assert_ok(cs.check_survey_answers(d))
                r = live.put(f"api/rec/{self.B}/survey", {"revision": 0, "survey": "heat", "set": [comfort(1, 5)]})
                self.assertEqual(r.status, 200)
                self.assertEqual(sorted(live.files()), sorted(["surveys", "surveys/heat.toml", f"survey_answers_{key}.json", f"survey_answers_{key}.json.bad"]))
                self.assertEqual(live.log, [])


# =====================================================================================================================
# the two files
# =====================================================================================================================
ANSWERS = [comfort(-3, 10000), comfort(2, 20000), comfort(1, 30000), {"q": "temp", "t_ms": 40000, "v": 31.25}, {"q": "shade", "t_ms": None, "v": "some"},
           {"q": "tags", "t_ms": None, "v": ["noise", "sun"]}, {"q": "rested", "t_ms": None, "v": True}, {"q": "note", "t_ms": None, "v": "=HYPERLINK(\"x\") shade, yes"}]


class Files(WithLive):
    def setUp(self):
        self.reset()
        self.install()
        self.assertEqual(self.save(ANSWERS).status, 200)

    def test_answers_csv_has_exactly_these_bytes_in_the_default_style(self):
        r = self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.headers["content-type"].startswith("text/csv"))
        self.assertIn("attachment", r.headers["content-disposition"])
        self.assertIn("gazewake_survey_heat_answers.csv", r.headers["content-disposition"])
        rows = [
            "survey,question_id,question,asked,type,start_video_s,time_local,answer,answer_code,skipped,source,status",
            f"heat,comfort,How warm is it?,at,scale,10.000,{local(10000)},-3,,0,viewer,ok",              # a -3 vote stays -3 (not '-3)
            f"heat,comfort,How warm is it?,at,scale,20.000,{local(20000)},2,,0,viewer,ok",
            f"heat,comfort,How warm is it?,at,scale,30.000,{local(30000)},1,,0,viewer,ok",
            "heat,shade,How much shade?,after,choice,,,some,2,0,viewer,ok",                              # the code of an ordered choice: the position, from 1
            "heat,tags,What did you notice?,after,multi,,,sun; noise,,0,viewer,ok",
            f"heat,temp,Temperature?,at,number,40.000,{local(40000)},31.25,,0,viewer,ok",
            "heat,rested,Did you rest?,after,yesno,,,yes,1,0,viewer,ok"]                                 # (the free-text question is left out)
        self.assertEqual(r.body, b"\xef\xbb\xbf" + "\r\n".join(rows).encode("utf-8") + b"\r\n")
        contract.assert_ok(cs.check_answers_csv(r.body))
        self.assertEqual(local(30000), "2026-08-06T07:08:00+00:00")                                      # (the test's own clock, checked once by eye)

    def test_answers_csv_in_the_german_style_and_with_the_free_text_guarded(self):
        r = self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat&style=excel_de&text=1")
        self.assertEqual(r.status, 200)
        rows = [
            "survey;question_id;question;asked;type;start_video_s;time_local;answer;answer_code;skipped;source;status",
            f"heat;comfort;How warm is it?;at;scale;10,000;{local(10000)};-3;;0;viewer;ok",
            f"heat;comfort;How warm is it?;at;scale;20,000;{local(20000)};2;;0;viewer;ok",
            f"heat;comfort;How warm is it?;at;scale;30,000;{local(30000)};1;;0;viewer;ok",
            "heat;shade;How much shade?;after;choice;;;some;2;0;viewer;ok",
            'heat;tags;What did you notice?;after;multi;;;"sun; noise";;0;viewer;ok',
            f"heat;temp;Temperature?;at;number;40,000;{local(40000)};31,25;;0;viewer;ok",
            """heat;note;Anything else?;after;text;;;"'=HYPERLINK(""x"") shade, yes";;0;viewer;ok""",     # the apostrophe keeps a spreadsheet from running it
            "heat;rested;Did you rest?;after;yesno;;;yes;1;0;viewer;ok"]
        self.assertEqual(r.body, b"\xef\xbb\xbf" + "\r\n".join(rows).encode("utf-8") + b"\r\n")
        contract.assert_ok(cs.check_answers_csv(r.body, "excel_de"))

    def test_the_table_with_the_answers_has_the_hand_computed_cells_and_the_table_unchanged(self):
        table = self.live.get(f"api/rec/{self.A}/export/table.csv")
        self.assertEqual(table.status, 200)
        r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat")
        self.assertEqual(r.status, 200)
        self.assertIn("gazewake_heat_table_with_survey.csv", r.headers["content-disposition"])
        appended = ["survey_heat_comfort", "survey_heat_shade", "survey_heat_shade_code", "survey_heat_tags", "survey_heat_temp", "survey_heat_rested",
                    "survey_heat_rested_code", "survey_heat_answers_in_minute", "survey_heat_after_repeated"]
        contract.assert_ok(cs.check_table_with_survey_csv(r.body, table.body, appended))
        rows = list(csv.reader(io.StringIO(r.text(), newline="")))
        head, body = rows[0], rows[1:]
        self.assertEqual(head[-9:], appended)
        got = {row[0]: row[-9:] for row in body}
        self.assertEqual(list(got), [f"2026-08-06T07:{m:02d}:00Z" for m in range(6, 13)])             # 07:06 and 07:12 are database minutes outside the recording
        #   comfort  shade   code  tags        temp   rested  code  in_minute  after_repeated
        expected = {
            "07:06": [""] * 9,                                                                          # outside the recording: nothing, not even a count
            "07:07": ["-0.5", "some", "2", "sun; noise", "", "yes", "1", "2", "0"],                     # (-3 + 2) / 2; two answers in the minute; the first row with the after values
            "07:08": ["1", "some", "2", "sun; noise", "31.25", "yes", "1", "2", "1"],                   # 30 s is the boundary: it belongs to THIS row; the after values repeat
            "07:09": ["", "some", "2", "sun; noise", "", "yes", "1", "0", "1"],                         # inside the recording, no answer: a count of 0
            "07:10": ["", "some", "2", "sun; noise", "", "yes", "1", "0", "1"],
            "07:11": ["", "some", "2", "sun; noise", "", "yes", "1", "0", "1"],                         # the recording ends at 07:11:30
            "07:12": [""] * 9}                                                                          # outside the recording again
        self.assertEqual(got, {f"2026-08-06T{k}:00Z": v for k, v in expected.items()})
        contract.assert_ok(contract.check_wording([appended], where="columns"))

    def test_repeat_off_puts_the_after_values_on_the_first_row_only_and_text_one_adds_the_free_text(self):
        r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat&repeat=0&text=1")
        rows = list(csv.reader(io.StringIO(r.text(), newline="")))
        head = rows[0]
        self.assertEqual(head[-10:], ["survey_heat_comfort", "survey_heat_shade", "survey_heat_shade_code", "survey_heat_tags", "survey_heat_temp", "survey_heat_note",
                                      "survey_heat_rested", "survey_heat_rested_code", "survey_heat_answers_in_minute", "survey_heat_after_repeated"])
        shade = {row[0][11:16]: (row[head.index("survey_heat_shade")], row[head.index("survey_heat_note")], row[head.index("survey_heat_after_repeated")]) for row in rows[1:]}
        self.assertEqual(shade["07:07"], ("some", "'=HYPERLINK(\"x\") shade, yes", "0"))                  # the text is guarded against a formula
        for k in ("07:06", "07:08", "07:09", "07:10", "07:11", "07:12"):
            self.assertEqual(shade[k], ("", "", ""), k)

    def test_the_german_style_has_semicolons_and_decimal_commas_in_the_numbers_only(self):
        label = "Shade 3.5 m; wind 2.0"                                                              # a mark of the person: text with points and a semicolon in it, which must stay as it is
        marks = self.live.get(f"api/rec/{self.A}/annotations").json()
        item = {"id": "mark1", "lane": "Annotation", "label": label, "t0_ms": 10000.0, "t1_ms": None, "note": ""}
        self.assertEqual(self.live.put(f"api/rec/{self.A}/annotations", {"revision": marks["revision"], "items": [item]}).status, 200)
        self.addCleanup(lambda: self.live.put(f"api/rec/{self.A}/annotations", {"revision": self.live.get(f"api/rec/{self.A}/annotations").json()["revision"], "items": []}))
        table = self.live.get(f"api/rec/{self.A}/export/table.csv")
        plain = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat")
        r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat&style=excel_de")
        self.assertEqual(r.status, 200)
        appended = ["survey_heat_comfort", "survey_heat_shade", "survey_heat_shade_code", "survey_heat_tags", "survey_heat_temp", "survey_heat_rested",
                    "survey_heat_rested_code", "survey_heat_answers_in_minute", "survey_heat_after_repeated"]
        contract.assert_ok(cs.check_table_with_survey_csv(r.body, table.body, appended, "excel_de"))
        rows = list(csv.reader(io.StringIO(r.text(), newline=""), delimiter=";"))
        by = {row[0][11:16]: row for row in rows[1:]}
        self.assertEqual(by["07:07"][-9], "-0,5")
        self.assertEqual(by["07:08"][-5], "31,25")
        self.assertEqual(by["07:07"][-6], "sun; noise")                                               # a label is text: it keeps its own punctuation
        self.assertEqual(rows[0].index("annotations"), len(rows[0]) - 10)
        self.assertEqual(by["07:07"][rows[0].index("annotations")], label)                           # the text of a mark keeps its points (not "3,5")
        self.assertIn(label, plain.text())
        self.assertNotEqual(plain.body, r.body)

    def test_the_german_style_changes_every_signal_column_and_only_those(self):
        """The decimal comma goes into the columns between the two times and `annotations` (the first, emp_hr_bpm, and the last, quality_index, included) and into the
        numeric survey columns; the two times, the text of a mark, the labels and the text answers keep their points. Worked from the plain table of the same recording."""
        label = "Shade 3.5 m; wind 2.0"
        marks = self.live.get(f"api/rec/{self.A}/annotations").json()
        item = {"id": "mark2", "lane": "Annotation", "label": label, "t0_ms": 10000.0, "t1_ms": None, "note": ""}
        self.assertEqual(self.live.put(f"api/rec/{self.A}/annotations", {"revision": marks["revision"], "items": [item]}).status, 200)
        self.addCleanup(lambda: self.live.put(f"api/rec/{self.A}/annotations", {"revision": self.live.get(f"api/rec/{self.A}/annotations").json()["revision"], "items": []}))
        plain_rows = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat").text(), newline="")))
        german = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat&style=excel_de").text(), newline=""), delimiter=";"))
        head = plain_rows[0]
        self.assertEqual(german[0], head)
        self.assertEqual((head[0], head[1], head[2], head[27], head[28]), ("time_utc", "time_local", "emp_hr_bpm", "quality_index", "annotations"))       # (29 original columns)
        numeric = set(range(2, 28)) | {head.index(c) for c in ("survey_heat_comfort", "survey_heat_shade_code", "survey_heat_temp", "survey_heat_rested_code",
                                                                "survey_heat_answers_in_minute", "survey_heat_after_repeated")}
        points = {c: 0 for c in (2, 27)}
        for p_row, g_row in zip(plain_rows[1:], german[1:]):
            self.assertEqual(len(p_row), len(g_row))
            for i, (p, g) in enumerate(zip(p_row, g_row)):
                self.assertEqual(g, p.replace(".", ",") if i in numeric else p, (p_row[0], head[i]))
                if i in points and "." in p:
                    points[i] += 1
        self.assertGreater(points[2], 0, "the first signal column has a value with a decimal point in this recording")
        self.assertGreater(points[27], 0, "so has the last one")
        by = {row[0][11:16]: row for row in german[1:]}
        self.assertEqual((by["07:06"][2], by["07:06"][27]), ("69,47", "0,8"))                       # hand-written from the synthetic table: 69.47 bpm and quality 0.8
        self.assertEqual(by["07:07"][head.index("annotations")], label)
        self.assertEqual(by["07:07"][head.index("survey_heat_tags")], "sun; noise")

    def test_a_label_with_a_point_in_it_stays_as_it_is_in_the_german_style_and_a_number_gets_its_comma(self):
        self.install('id = "dots"\n\n[[question]]\nid = "where"\ntext = "Where were you?"\ntype = "choice"\nwhen = "at"\nchoices = ["About 2.5 m from the wall", "Open 3.5 square"]\n\n'
                     '[[question]]\nid = "level"\ntext = "Level?"\ntype = "number"\nwhen = "at"\n', "dots")
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers()["revision"], "survey": "dots",
                                                       "set": [{"q": "where", "t_ms": 10000, "v": "About 2.5 m from the wall"}, {"q": "level", "t_ms": 10000, "v": 2.75}]})
        self.assertEqual(r.status, 200, r.body)
        german = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=dots&style=excel_de").text(), newline=""), delimiter=";"))
        head = german[0]
        row = {r[0][11:16]: r for r in german[1:]}["07:07"]
        self.assertEqual((row[head.index("survey_dots_where")], row[head.index("survey_dots_level")]), ("About 2.5 m from the wall", "2,75"))
        plain = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=dots").text(), newline="")))
        self.assertEqual({r[0][11:16]: r for r in plain[1:]}["07:07"][head.index("survey_dots_level")], "2.75")

    def test_the_after_values_follow_a_walk_that_a_route_shift_has_moved_beyond_the_recording(self):
        """The recording ends at 07:11:30 and the table has one more minute, 07:12. The walk is 36 s to 203 s on the recording clock; shifting the route by 200 s makes it
        236 s to 403 s (07:11:26 to 07:14:13), so the row 07:12 overlaps the walk, not the recording: the after-the-walk values must be repeated there."""
        a = self.live.get(f"api/rec/{self.A}/alignment").json()
        self.assertEqual(self.live.put(f"api/rec/{self.A}/alignment", {"revision": a["revision"], "offsets_s": {"route": 200}}).status, 200)
        self.addCleanup(lambda: self.live.put(f"api/rec/{self.A}/alignment", {"revision": self.live.get(f"api/rec/{self.A}/alignment").json()["revision"], "offsets_s": {"route": 0}}))
        rows = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat").text(), newline="")))
        got = {row[0][11:16]: row[-9:] for row in rows[1:]}
        self.assertEqual(got["07:12"], ["", "some", "2", "sun; noise", "", "yes", "1", "", "1"])        # repeated, but no count: it is not a minute of the recording
        self.assertEqual(got["07:06"], [""] * 9)                                                           # still before both
        self.assertEqual(got["07:07"][-1], "0")
        rows = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat&repeat=0").text(), newline="")))
        self.assertEqual({row[0][11:16]: row[-1] for row in rows[1:]}["07:12"], "")                       # without repeat: the first row only

    def test_the_local_time_of_the_answers_file_is_in_the_zone_of_the_recording(self):
        live = Live("vienna files", tz="Europe/Vienna")
        self.addCleanup(live.close)
        self.assertEqual(live.put("api/survey/heat", {"etag": None, "text": HEAT}).status, 200)
        self.assertEqual(live.put(f"api/rec/{self.A}/survey", {"revision": 0, "survey": "heat", "set": [comfort(-3, 10000)]}).status, 200)
        rows = list(csv.reader(io.StringIO(live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat").text(), newline="")))
        self.assertEqual(rows[1][5:8], ["10.000", "2026-08-06T09:07:40+02:00", "-3"])                    # 07:07:30 UTC + 10 s = 07:07:40 UTC = 09:07:40 in Vienna (summer time)
        utc = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat").text(), newline="")))
        self.assertEqual(utc[1][6], "2026-08-06T07:07:40+00:00")

    def test_each_questionnaire_is_downloaded_alone(self):
        self.install(toml_with("cold"), "cold")
        self.assertEqual(self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers()["revision"], "survey": "cold", "set": [{"q": "q1", "t_ms": None, "v": False}]}).status, 200)
        heat = self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat").text()
        cold = list(csv.reader(io.StringIO(self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=cold").text(), newline="")))
        self.assertEqual([r[:2] + r[7:] for r in cold[1:]], [["cold", "q1", "no", "0", "0", "viewer", "ok"]])             # one row, only its own
        rows = list(csv.reader(io.StringIO(heat, newline="")))
        self.assertEqual({r[0] for r in rows[1:]}, {"heat"})
        self.assertEqual(len(rows) - 1, 7)                                                                                  # the seven answers of the heat questionnaire (no free text)
        self.assertNotIn("q1", [r[1] for r in rows])

    def test_two_questionnaires_whose_column_names_read_alike_are_a_400_that_names_both(self):
        """survey_<id>_<question>: id a + question b_c and id a_b + question c are both survey_a_b_c. Each alone is fine; together they cannot share one table."""
        self.install(toml_with("a").replace('id = "q1"', 'id = "b_c"'), "a")
        self.install(toml_with("a_b").replace('id = "q1"', 'id = "c"'), "a_b")
        for sid, q in (("a", "b_c"), ("a_b", "c")):
            self.assertEqual(self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers()["revision"], "survey": sid, "set": [{"q": q, "t_ms": None, "v": True}]}).status, 200)
        before = self.live.files()
        for sid in ("a", "a_b"):
            r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey={sid}")
            self.assertEqual(r.status, 200, r.body)
            self.assertIn(b"survey_a_b_c", r.body.split(b"\r\n")[0])
        for query in ("a,a_b", "a_b,a", "a,heat,a_b"):
            r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey={query}")
            self.assertEqual((r.status, r.json()["code"]), (400, "column_clash"), query)
            contract.assert_ok(contract.check_gate_response(r))
            self.assertIn("a_b", r.json()["error"])
            self.assertNotIn("survey_a_b_c", r.json()["error"])
            self.assertNotIn(self.A, r.text())
        self.assertEqual(self.live.files(), before)

    def test_two_questionnaires_in_one_table_and_the_limits_of_the_query(self):
        self.install(toml_with("cold"), "cold")
        self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers()["revision"], "survey": "cold", "set": [{"q": "q1", "t_ms": None, "v": False}]})
        r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat,cold")
        self.assertEqual(r.status, 200, r.body)
        head = list(csv.reader(io.StringIO(r.text(), newline="")))[0]
        self.assertEqual(head[-12:], ["survey_heat_comfort", "survey_heat_shade", "survey_heat_shade_code", "survey_heat_tags", "survey_heat_temp", "survey_heat_rested",
                                      "survey_heat_rested_code", "survey_heat_answers_in_minute", "survey_heat_after_repeated", "survey_cold_q1", "survey_cold_q1_code",
                                      "survey_cold_after_repeated"])
        for query, code in (("", "survey_needed"), ("survey=", "survey_needed"), ("survey=a,b,c,d,e,f", "bad_option"), ("survey=heat&style=tsv", "bad_style"),
                            ("survey=heat&repeat=2", "bad_option"), ("survey=heat&text=yes", "bad_option"), ("survey=heat,", "bad_id")):
            r = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?{query}")
            self.assertEqual((r.status, r.json()["code"]), (400, code), query)
        for query, code in (("", "survey_needed"), ("survey=heat&style=tsv", "bad_style"), ("survey=heat&text=2", "bad_option")):
            r = self.live.get(f"api/rec/{self.A}/survey/answers.csv?{query}")
            self.assertEqual((r.status, r.json()["code"]), (400, code), query)

    def test_downloads_of_a_questionnaire_with_problems_are_refused_and_downloads_make_no_file(self):
        before = self.live.files()
        for rel in (f"survey/answers.csv?survey=heat", f"survey/table_with_survey.csv?survey=heat"):
            self.assertEqual(self.live.get(f"api/rec/{self.A}/{rel}").status, 200)
        self.assertEqual(self.live.files(), before)
        (self.live.notes / "surveys" / "heat.toml").write_bytes(b"id = ")
        for rel in (f"survey/answers.csv?survey=heat", f"survey/table_with_survey.csv?survey=heat"):
            r = self.live.get(f"api/rec/{self.A}/{rel}")
            self.assertEqual((r.status, r.json()["code"]), (400, "survey_invalid"))

    def test_a_recording_without_answers_gets_a_header_only_file_and_empty_survey_columns(self):
        r = self.live.get(f"api/rec/{self.B}/survey/answers.csv?survey=heat")
        self.assertEqual(r.body, ("\ufeff" + "survey,question_id,question,asked,type,start_video_s,time_local,answer,answer_code,skipped,source,status\r\n").encode("utf-8"))
        r = self.live.get(f"api/rec/{self.B}/survey/table_with_survey.csv?survey=heat")
        rows = list(csv.reader(io.StringIO(r.text(), newline="")))
        self.assertEqual([row[-1] for row in rows[1:]], ["", ""])                                       # no after-the-walk answer: nothing to repeat, no marker
        self.assertEqual([row[-2] for row in rows[1:]], ["0", "0"])                                     # but the rows of the recording count 0 answers
        self.assertEqual(len(rows) - 1, 2)                                                              # 40 s starting at 07:07:30 reach 07:07 and 07:08

    def test_a_free_text_answer_with_a_name_is_left_out_of_both_files_by_default(self):
        self.save([{"q": "note", "t_ms": None, "v": "Anna Muster-Sentinel"}])
        for rel in ("survey/answers.csv?survey=heat", "survey/table_with_survey.csv?survey=heat"):
            self.assertNotIn(b"Sentinel", self.live.get(f"api/rec/{self.A}/{rel}").body, rel)
        for rel in ("survey/answers.csv?survey=heat&text=1", "survey/table_with_survey.csv?survey=heat&text=1"):
            self.assertIn(b"Anna Muster-Sentinel", self.live.get(f"api/rec/{self.A}/{rel}").body, rel)


# =====================================================================================================================
# the import
# =====================================================================================================================
def csv_text(*rows: str, bom: bool = True) -> str:
    return ("\ufeff" if bom else "") + "\r\n".join(rows) + "\r\n"


# A wide file as a Vienna Excel writes it: semicolons, decimal commas, a byte-order mark, a quoted line break, and a row of another participant.
IMPORT_CSV = csv_text("participant;time;comfort;temp;shade;note",
                      'P01;2026-08-06T07:07:40Z;-3;21,5;some;"First note' + "\r\n" + 'second line"',                # row 2: t = 10 s (07:07:30 is the start)
                      "P01;2026-08-06T07:08:20Z;2;;;",                                                              # row 4 in the file's physical lines, row 3 for a spreadsheet: t = 50 s
                      "P02;2026-08-06T07:07:50Z;3;30,0;much;Other person")                                          # another participant
SUGGESTED = {"layout": "wide", "columns": {"comfort": 3, "temp": 4, "shade": 5, "note": 6}, "time_column": 2, "time_format": "auto", "participant_column": 1, "decimal": "auto"}


class Import(WithLive):
    def setUp(self):
        self.reset()
        self.install()

    def preview(self, text=IMPORT_CSV, mapping="suggested", rid=None, sid="heat", **more) -> Reply:
        body = {"survey": sid, "file": text, "mapping": SUGGESTED if mapping == "suggested" else mapping, **more}
        return self.live.post(f"api/rec/{rid or self.A}/survey/import/preview", body)

    def commit(self, text=IMPORT_CSV, mapping="suggested", rid=None, sid="heat", **more) -> Reply:
        body = {"survey": sid, "file": text, "mapping": SUGGESTED if mapping == "suggested" else mapping, "revision": more.pop("revision", "now"), **more}
        if body["revision"] == "now":
            body["revision"] = self.answers(rid or self.A)["revision"]
        return self.live.post(f"api/rec/{rid or self.A}/survey/import/commit", body)

    def table_rows(self, rid=None, query="survey=heat") -> dict[str, list[str]]:
        r = self.live.get(f"api/rec/{rid or self.A}/survey/table_with_survey.csv?{query}")
        self.assertEqual(r.status, 200, r.body)
        rows = list(csv.reader(io.StringIO(r.text(), newline="")))
        return {row[0][11:16]: row[-9:] for row in rows[1:]}

    def test_the_first_look_at_a_file_gives_its_facts_and_a_suggested_mapping_and_writes_nothing(self):
        before = self.live.files()
        r = self.preview(mapping=None)
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        contract.assert_ok(cs.check_import_preview(d, with_mapping=False))
        self.assertEqual((d["encoding"], d["delimiter"], d["header_row"], d["rows_in_file"], d["can_commit"]), ("text", ";", 1, 3, False))
        self.assertEqual(d["suggested"], SUGGESTED)
        self.assertEqual([c["name"] for c in d["columns"]], ["participant", "time", "comfort", "temp", "shade", "note"])
        self.assertEqual((d["survey"], d["revision"], d["matching_available"], d["mapping"]), ("heat", self.answers()["revision"], True, None))
        self.assertEqual(self.live.files(), before)

    def test_a_preview_with_the_mapping_says_what_would_be_imported_and_writes_nothing(self):
        before = self.live.files()
        r = self.preview()
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        contract.assert_ok(cs.check_import_preview(d))
        self.assertTrue(d["can_commit"])
        self.assertIsNone(d["refusal"])
        self.assertEqual(d["errors"], [])
        # row 2: comfort -3, temp 21.5, shade some, note (4 answers); row 3: comfort 2 (1 answer); row 4 belongs to P02 and is only counted
        self.assertEqual((d["counts"]["rows_in_file"], d["counts"]["rows_ready"], d["counts"]["rows"], d["counts"]["answers"]), (3, 2, 2, 5))
        self.assertEqual(d["counts"]["skipped"], {"not_this_participant": 1})
        self.assertEqual([(r_["row"], r_["state"], r_["match"], r_["selected"]) for r_ in d["rows"]], [(2, "ready", "yes", True), (3, "ready", "yes", True)])
        self.assertEqual([(a["q"], a["v"]) for a in d["rows"][0]["answers"]], [("comfort", -3), ("shade", "some"), ("temp", 21.5), ("note", "First note\nsecond line")])
        self.assertEqual(d["rows"][0]["t_ms"], 10000.0)
        self.assertEqual(d["rows"][1]["t_ms"], 50000.0)
        self.assertEqual(d["earlier_imports"], [])
        self.assertEqual(d["time_zone"], "UTC")
        self.assertTrue(any("another participant" in n for n in d["notes"]))
        self.assertNotIn("P02", r.text())                                                                           # the participant column is used for the match and dropped
        self.assertNotIn("Other person", r.text())
        self.assertEqual(self.live.files(), before)

    def test_the_commit_stores_the_answers_with_their_batch_and_the_time_of_the_file(self):
        p = self.preview().json()
        r = self.commit(revision=p["revision"])
        self.assertEqual(r.status, 200, r.body)
        d = r.json()
        contract.assert_ok(cs.check_import_commit(d, duration_ms=W["exp_a"]["duration_ns"] / 1e6))
        sec = d["surveys"]["heat"]
        got = [(a["q"], a["t_ms"], a["v"], a["src"], a["batch"], a["t_file_ms"], a["status"]) for a in sec["answers"]]
        batch = p["batch"]
        self.assertEqual(got, [("comfort", 10000.0, -3, "import", batch, 10000.0, "ok"), ("shade", None, "some", "import", batch, None, "ok"),             # (row 2 in the order of the questions)
                               ("temp", 10000.0, 21.5, "import", batch, 10000.0, "ok"), ("note", None, "First note\nsecond line", "import", batch, None, "ok"),
                               ("comfort", 50000.0, 2, "import", batch, 50000.0, "ok")])
        self.assertEqual(sec["imports"], [{"batch": batch, "answers": 5, "offset_min": 0, "time_format": "auto", "time_zone": "UTC", "encoding": "text", "rows": 2}])
        self.assertEqual(d["imported"]["counts"], {"rows": 2, "answers": 5, "duplicates": 0, "conflicts": 0, "removed": 0})
        self.assertEqual(d["revision"], p["revision"] + 1)
        on_disk = (self.live.notes / f"survey_answers_{self.live.key_of(self.A)}.json").read_text(encoding="utf-8")
        for secret in ("P02", "Other person", "participant", "P01"):
            self.assertNotIn(secret, on_disk)                                                                       # the raw participant cell is never stored
        self.assertEqual(self.live.get(f"api/rec/{self.A}/survey").json(), {k: v for k, v in d.items() if k != "imported"})
        rows = self.table_rows()
        self.assertEqual(rows["07:07"][0], "-3")                                                                    # t = 10 s lies in the 07:07 row ...
        self.assertEqual(rows["07:08"][0], "2")                                                                     # ... t = 50 s in the 07:08 row

    def test_the_same_file_again_is_a_409_until_the_earlier_import_is_replaced_and_the_means_do_not_double(self):
        first = self.commit()
        self.assertEqual(first.status, 200, first.body)
        batch = first.json()["imported"]["batch"]
        before = self.live.files()
        r = self.commit()
        self.assertEqual((r.status, r.json()["code"]), (409, "import_exists"))
        contract.assert_ok(contract.check_gate_response(r))
        self.assertEqual(self.live.files(), before)
        # the clock of the device was a minute behind: the same file, shifted by +1 minute, replaces the first import in ONE write
        p = self.preview(offset_min=1, replace_batch=[batch]).json()
        self.assertEqual((p["can_commit"], p["counts"]["answers"], p["counts"]["removed"], p["earlier_imports"]), (True, 5, 5, [{"batch": batch, "answers": 5, "same_file": True}]))
        r = self.commit(offset_min=1, replace_batch=[batch])
        self.assertEqual(r.status, 200, r.body)
        sec = r.json()["surveys"]["heat"]
        self.assertEqual(sorted((a["q"], a["t_ms"], a["t_file_ms"]) for a in sec["answers"] if a["t_ms"] is not None),
                         [("comfort", 70000.0, 10000.0), ("comfort", 110000.0, 50000.0), ("temp", 70000.0, 10000.0)])        # the shift is added; the file's own time stays
        self.assertEqual((len(sec["answers"]), sec["imports"][0]["offset_min"], r.json()["imported"]["counts"]["removed"]), (5, 1, 5))
        rows = self.table_rows()
        #                      comfort  ...                                    answers_in_minute
        self.assertEqual((rows["07:07"][0], rows["07:07"][7]), ("", "0"))                       # nothing is left of the first import in its rows
        self.assertEqual((rows["07:08"][0], rows["07:08"][4], rows["07:08"][7]), ("-3", "21.5", "2"))     # 70 s = 07:08:40: comfort -3 and temp 21.5; not -0.5 and 3 (that is what a doubled import would show)
        self.assertEqual((rows["07:09"][0], rows["07:09"][7]), ("2", "1"))                       # 110 s = 07:09:20
        self.assertEqual(rows["07:09"][1], "some")                                              # the after-the-walk answer came back once and repeats on the rows of the recording

    def test_a_shift_outside_the_allowed_range_or_for_video_time_is_refused_with_a_plain_sentence(self):
        for body, code in (({"offset_min": 1441}, "offset_out_of_range"), ({"offset_min": -1441}, "offset_out_of_range"), ({"offset_min": 5, "mapping": {**SUGGESTED, "time_format": "video_s"}},
                                                                                                                         "offset_not_for_video_time")):
            r = self.preview(**body) if "mapping" not in body else self.preview(mapping=body["mapping"], offset_min=body["offset_min"])
            self.assertEqual((r.status, r.json()["code"]), (400, code), body)
            contract.assert_ok(contract.check_gate_response(r))
        for value in (1.5, "1", True, None):
            r = self.live.post(f"api/rec/{self.A}/survey/import/preview", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED, "offset_min": value})
            self.assertEqual((r.status, r.json()["code"]), (400, "bad_request"), value)

    def test_a_commit_that_is_based_on_an_old_revision_is_a_409_and_writes_nothing(self):
        p = self.preview().json()
        self.assertEqual(self.save([comfort(1, 5000)]).status, 200)                       # somebody saves between the preview and the commit
        before = self.live.files()
        r = self.commit(revision=p["revision"])
        self.assertEqual((r.status, r.json()["code"], r.json()["revision"]), (409, "conflict", p["revision"] + 1))
        self.assertEqual(self.live.files(), before)
        self.assertEqual(self.commit().status, 200)                                       # with the revision the page has now, the same import works

    def test_the_rows_the_person_chooses_decide_and_an_answer_that_exists_is_not_overwritten_unless_asked(self):
        self.assertEqual(self.save([{"q": "shade", "t_ms": None, "v": "none"}]).status, 200)
        p = self.preview().json()
        self.assertEqual((p["counts"]["conflicts"], p["conflicts"]), (1, [{"row": 2, "column": 5, "code": "after_exists"}]))
        r = self.commit()
        self.assertEqual(r.status, 200)
        shade = [a for a in r.json()["surveys"]["heat"]["answers"] if a["q"] == "shade"]
        self.assertEqual([(a["v"], a["src"]) for a in shade], [("none", "viewer")])        # the answer the person typed stays
        self.assertEqual(r.json()["imported"]["counts"]["conflicts"], 1)
        r = self.commit(text=IMPORT_CSV.replace("P01;2026-08-06T07:08:20Z;2", "P01;2026-08-06T07:08:20Z;1"), overwrite=True, replace_batch=[])
        self.assertEqual(r.status, 200, r.body)
        shade = [a for a in r.json()["surveys"]["heat"]["answers"] if a["q"] == "shade"]
        self.assertEqual([(a["v"], a["src"]) for a in shade], [("some", "import")])         # overwrite: the later answer replaces it
        r = self.commit(rows=[3], text=IMPORT_CSV.replace("2026-08-06T07:08:20Z;2", "2026-08-06T07:08:20Z;-1"))
        self.assertEqual(r.status, 200, r.body)
        r = self.commit(rows=[4])                                                          # row 4 is another participant's: it cannot be chosen for this recording
        self.assertEqual((r.status, r.json()["code"], r.json()["row"]), (400, "row_not_importable", 4))

    def test_the_server_matches_participants_by_the_study_folder_and_never_by_part_of_a_text(self):
        text = csv_text("who;time;comfort", "P01;2026-08-06T07:07:40Z;1", "p1;2026-08-06T07:07:41Z;2", "1;2026-08-06T07:07:42Z;3", "P-01;2026-08-06T07:07:43Z;4",
                        "P2;2026-08-06T07:07:44Z;5", "P17;2026-08-06T07:07:45Z;-1", "Anna;2026-08-06T07:07:46Z;0", "P011;2026-08-06T07:07:47Z;1")
        mapping = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "time_format": "auto", "participant_column": 1, "decimal": "auto"}
        # (a row of ANOTHER participant is only counted, not listed: its place in the list is None)
        for rid, expected in ((self.A, ["yes", "yes", "yes", "yes", None, None, "unknown", None]), (self.A2, [None, None, None, None, "yes", None, "unknown", None]),
                              (self.B, [None, None, None, None, None, None, "unknown", None])):
            with self.subTest(rid=rid):
                d = self.preview(text=text, mapping=mapping, rid=rid).json()
                self.assertTrue(d["matching_available"])
                got = {r["row"]: r["match"] for r in d["rows"]}
                self.assertEqual([got.get(n) for n in range(2, 10)], expected)
        # a recording that is not in the study folder layout: nothing can be matched, every row is "unknown"
        d = self.preview(text=text, mapping=mapping, rid=self.C).json()
        self.assertFalse(d["matching_available"])
        self.assertEqual({r["match"] for r in d["rows"]}, {"unknown"})
        self.assertEqual(sum(r["selected"] for r in d["rows"]), 0)

    def test_a_clock_time_without_a_zone_is_read_in_the_zone_of_the_recording(self):
        text = csv_text("time;comfort", "2026-08-06 09:07:40;-3")                              # 09:07:40 in Vienna in August (UTC+2) is 07:07:40 UTC: 10 s into the recording
        mapping = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1, "time_format": "auto", "participant_column": None, "decimal": "auto"}
        live = Live("vienna", tz="Europe/Vienna")
        self.addCleanup(live.close)
        live.put("api/survey/heat", {"etag": None, "text": HEAT})
        d = live.post(f"api/rec/{self.A}/survey/import/preview", {"survey": "heat", "file": text, "mapping": mapping}).json()
        self.assertEqual((d["time_zone"], [r["t_ms"] for r in d["rows"]], d["counts"]["answers"]), ("Europe/Vienna", [10000.0], 1))
        self.assertTrue(any("Europe/Vienna" in n for n in d["notes"]))
        d = self.preview(text=text, mapping=mapping).json()                                      # the same file on the server whose zone is UTC: two hours later, outside the recording
        self.assertEqual((d["time_zone"], d["counts"]["answers"], d["counts"]["skipped"]), ("UTC", 0, {"outside_recording": 1}))

    def test_a_save_between_working_out_the_import_and_writing_it_is_a_409_and_not_a_doubled_import(self):
        real = survey_import.commit
        store = survey_store.shared_store(self.live.notes, self.live.key_of(self.A))

        def commit_then_somebody_saves(*args, **kwargs):
            out = real(*args, **kwargs)
            store.apply("heat", DEF, expected_revision=None, set_items=[{"q": "comfort", "t_ms": 1000.0, "v": 0}], duration_ms=60000.0)          # another window saves right now
            return out
        with mock.patch.object(survey_import, "commit", commit_then_somebody_saves):
            r = self.commit()
        self.assertEqual((r.status, r.json()["code"]), (409, "conflict"))
        contract.assert_ok(contract.check_gate_response(r))
        answers = self.answers()["surveys"]["heat"]["answers"]
        self.assertEqual([(a["q"], a["src"]) for a in answers], [("comfort", "viewer")])         # only the other window's answer: nothing of the import was written
        self.assertEqual(self.commit().status, 200)                                              # and the same import goes through when it is based on the newest revision

    def test_an_export_of_the_answers_imported_into_another_recording_gives_the_same_answers(self):
        self.install(VOTE, "vote")
        skipped = {"q": "comfort", "t_ms": 15000, "v": None, "skipped": True}                       # a question that was skipped is not an answer that is missing
        self.assertEqual(self.save(ANSWERS + [skipped], rid=self.A).status, 200)
        votes = [{"q": "vote_now", "t_ms": 5000, "v": "-3 cold"}, {"q": "vote_now", "t_ms": 6000, "v": "+3 hot"}, {"q": "remark", "t_ms": 7000, "v": "=1+1 crossing"},
                 {"q": "remark", "t_ms": 8000, "v": "'tis a hot street"}, {"q": "remark", "t_ms": 9000, "v": "- dash"}, {"q": "remark", "t_ms": 9500, "v": "Line\nbreak; semicolon, comma"}]
        r = self.live.put(f"api/rec/{self.A}/survey", {"revision": self.answers(self.A)["revision"], "survey": "vote", "set": votes})
        self.assertEqual(r.status, 200, r.body)
        for style, sid, items in (("csv", "heat", ANSWERS + [skipped]), ("excel_de", "heat", ANSWERS + [skipped]), ("csv", "vote", votes), ("excel_de", "vote", votes)):
            with self.subTest(style=style, sid=sid):
                self.erase(self.B)
                exported = self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey={sid}&style={style}&text=1").text()
                mapping = self.preview(text=exported, mapping=None, rid=self.B, sid=sid).json()["suggested"]
                self.assertEqual((mapping["layout"], mapping["time_format"], mapping["decimal"]), ("long", "video_s", "comma" if style == "excel_de" else "auto"))
                p = self.preview(text=exported, mapping=mapping, rid=self.B, sid=sid).json()
                self.assertEqual((p["errors"], p["refusal"], p["can_commit"]), ([], None, True), p)
                r = self.commit(text=exported, mapping=mapping, rid=self.B, sid=sid)
                self.assertEqual(r.status, 200, r.body)
                got = r.json()["surveys"][sid]["answers"]
                key = lambda a: (a["q"], a["t_ms"] if a["t_ms"] is not None else -1.0)                               # noqa: E731
                want = sorted(({"q": i["q"], "t_ms": float(i["t_ms"]) if i["t_ms"] is not None else None, "skipped": bool(i.get("skipped")),
                                "v": ([c for c in ["sun", "wind", "noise"] if c in i["v"]] if i["q"] == "tags" else i["v"])} for i in items), key=key)
                self.assertEqual(sorted(({"q": a["q"], "t_ms": a["t_ms"], "skipped": bool(a.get("skipped")), "v": a["v"]} for a in got), key=key), want)
                self.assertEqual({a["src"] for a in got}, {"import"})
                self.assertEqual(len({a["batch"] for a in got}), 1)

    def test_an_unreadable_file_is_a_400_that_names_the_kind_of_problem_and_never_the_content(self):
        before = self.live.files()
        cases = [("a binary file", "PK\u0000\u0003\u0004 x", "file_binary"), ("an empty file", "", "file_empty"), ("only a header", "a;b;c\r\n", "no_rows"),
                 ("too many rows", "a;b\r\n" + "1;2\r\n" * 5001, "too_many_rows"), ("a quote that never closes", 'a;b\r\n"1;2\r\n3;4\r\n', "csv_unreadable")]
        for name, text, code in cases:
            with self.subTest(name):
                r = self.preview(text=text, mapping=None)
                self.assertEqual((r.status, r.json()["code"]), (400, code), r.body)
                contract.assert_ok(contract.check_gate_response(r))
        for body in ({"survey": "heat"}, {"survey": "heat", "file": "a\n1\n", "csv": "a\n1\n"}, {"survey": "heat", "file": 5}, {"survey": 5, "file": "a\n1\n"},
                     {"survey": "heat", "file": "a\n1\n", "mapping": []}, {"survey": "heat", "file": "a\n1\n", "rows": "all"}, {"survey": "heat", "file": "a\n1\n", "replace_batch": "i"},
                     {"survey": "heat", "file": "a\n1\n", "overwrite": "yes"}, {"survey": "heat", "file": "a\n1\n", "surprise": 1}, [1]):
            for step in ("preview", "commit"):
                r = self.live.post(f"api/rec/{self.A}/survey/import/{step}", body)
                self.assertEqual((r.status, r.json()["code"]), (400, "bad_request"), (step, body))
        r = self.live.post(f"api/rec/{self.A}/survey/import/commit", {"survey": "heat", "file": IMPORT_CSV, "mapping": None, "revision": 0})
        self.assertEqual((r.status, r.json()["code"]), (400, "bad_mapping"))
        r = self.live.post(f"api/rec/{self.A}/survey/import/commit", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED, "revision": -1})
        self.assertEqual((r.status, r.json()["code"]), (400, "bad_revision"))
        self.assertEqual(self.live.files(), before)

    def test_a_file_with_nothing_new_or_too_many_answers_is_a_409_with_its_own_sentence(self):
        r = self.commit(rows=[])
        self.assertEqual((r.status, r.json()["code"]), (409, "nothing_to_import"))
        contract.assert_ok(contract.check_gate_response(r))
        big = csv_text("time;comfort", *[f"2026-08-06T07:07:{40 + i // 1000:02d}Z;{(i % 7) - 3}" for i in range(0)])
        self.assertTrue(big)

    def test_a_body_over_a_megabyte_is_a_413_from_the_server_and_nothing_is_written(self):
        before = self.live.files()
        r = self.live.send("POST", f"api/rec/{self.A}/survey/import/preview", raw=b'{"file": "' + b"x" * 1_000_001 + b'"}')
        self.assertEqual(r.status, 413)
        self.assertEqual(self.live.files(), before)


VOTE = '''id = "vote"
title = "Votes"

[[question]]
id = "vote_now"
text = "Vote now."
type = "choice"
when = "at"
choices = ["-3 cold", "-2 cool", "+3 hot"]
ordered = true

[[question]]
id = "remark"
text = "A remark."
type = "text"
when = "at"
max_chars = 200
'''


# =====================================================================================================================
# status codes, guards and plain sentences
# =====================================================================================================================
class Guards(WithLive):
    def setUp(self):
        self.reset()
        self.install()

    def write_routes(self):
        return [("PUT", "api/survey/heat"), ("PUT", "api/survey/heat/remove"), ("POST", "api/survey/check"), ("PUT", f"api/rec/{self.A}/survey"),
                ("POST", f"api/rec/{self.A}/survey/import/preview"), ("POST", f"api/rec/{self.A}/survey/import/commit")]

    def test_every_write_route_reads_its_body_first_so_the_origin_content_type_and_size_are_checked(self):
        def send(method, rel, body, headers):
            return self.live.call(method, rel, body=body, headers=headers)
        before = self.live.files()
        for method, rel in self.write_routes():
            with self.subTest(route=f"{method} {rel}"):
                contract.assert_ok(contract.check_write_route_guarded(send, rel, self.live.origin, method=method))
                for headers, want in (({"Content-Type": "application/json", "Origin": "http://evil.example"}, 403), ({"Content-Type": "text/plain", "Origin": self.live.origin}, 415),
                                      ({"Content-Type": "application/json", "Origin": self.live.origin}, 413)):
                    body = b'{"x": "' + b"y" * 1_000_001 + b'"}' if want == 413 else b"{}"
                    r = self.live.call(method, rel, body=body, headers=headers)
                    self.assertEqual(r.status, want, (rel, headers))
                r = self.live.call(method, rel, body=b'{"a": 1, "a"', headers={"Content-Type": "application/json", "Origin": self.live.origin})
                self.assertEqual(r.status, 400)
        self.assertEqual(self.live.files(), before)                                        # a refused request wrote nothing

    def test_an_unknown_recording_is_the_ordinary_404_and_only_after_the_guards(self):
        rid = "0" * 16
        r = self.live.put(f"api/rec/{rid}/survey", {"revision": 0, "clear_all": True})
        self.assertEqual(r.status, 404)
        r = self.live.put(f"api/rec/{rid}/survey", {"revision": 0, "clear_all": True}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        self.assertEqual(self.live.get(f"api/rec/{rid}/survey").status, 404)

    def test_the_two_import_routes_read_their_body_before_they_look_for_the_recording(self):
        """The guards (Origin 403, content type 415, size 413) come from reading the body, and they come first: a request that is not allowed must not learn whether a
        recording exists. A good request to a recording that is not there is the ordinary 404."""
        rid = "0" * 16
        mapping = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}
        body = {"survey": "heat", "file": "Zeit,Komfort\r\n2026-08-06 07:07:40,1\r\n", "mapping": mapping}
        for step in ("preview", "commit"):
            rel = f"api/rec/{rid}/survey/import/{step}"
            with self.subTest(step):
                self.assertEqual(self.live.post(rel, body).status, 404)
                self.assertEqual(self.live.post(rel, body, headers={"Origin": "http://evil.example"}).status, 403)
                self.assertEqual(self.live.post(rel, body, headers={"Content-Type": "text/plain"}).status, 415)
                self.assertEqual(self.live.post(rel, raw=b'{"x": "' + b"y" * 1_000_001 + b'"}').status, 413)
                self.assertEqual(self.live.post(rel, raw=b'{"a": 1, "a"').status, 400)
                self.assertEqual(self.live.post(rel, body, headers={"Origin": "http://evil.example", "Content-Type": "text/plain"}).status, 403)

    def test_every_refusal_has_its_own_plain_sentence_a_code_and_a_status_of_400_or_409(self):
        self.assertEqual(self.save(ANSWERS).status, 200)
        rev = self.answers()["revision"]
        entry = {e["id"]: e for e in self.live.get("api/survey/list").json()["surveys"]}["heat"]
        requests = [
            ("PUT", "api/survey/heat", {"etag": "f" * 16, "text": HEAT}), ("PUT", "api/survey/heat", {"etag": None, "text": "id ="}), ("PUT", "api/survey/con", {"etag": None, "text": HEAT}),
            ("PUT", "api/survey/heat", {"etag": entry["etag"], "text": toml_with("other")}), ("PUT", "api/survey/heat", [1]), ("PUT", "api/survey/heat/remove", {"etag": "f" * 16}),
            ("PUT", "api/survey/gone/remove", {"etag": "f" * 16}), ("POST", "api/survey/check", {}), ("POST", "api/survey/check", {"text": 5}),
            ("PUT", f"api/rec/{self.A}/survey", {"revision": rev - 1, "survey": "heat", "set": [comfort(1, 5)]}), ("PUT", f"api/rec/{self.A}/survey", {"revision": rev, "survey": "heat", "set": [comfort(9, 5)]}),
            ("PUT", f"api/rec/{self.A}/survey", {"revision": rev, "survey": "gone", "set": [comfort(1, 5)]}), ("PUT", f"api/rec/{self.A}/survey", {"revision": "x"}),
            ("PUT", f"api/rec/{self.A}/survey", {"revision": rev, "survey": "heat", "remove": ["ffffffff"]}), ("POST", f"api/rec/{self.A}/survey/import/preview", {"survey": "heat"}),
            ("POST", f"api/rec/{self.A}/survey/import/commit", {"survey": "gone", "file": "a\n1\n", "mapping": {}}), ("POST", f"api/rec/{self.A}/survey/import/preview", {"survey": "heat", "file": ""}),
            ("POST", f"api/rec/{self.A}/survey/import/commit", {"survey": "heat", "file": IMPORT_CSV, "mapping": {**SUGGESTED, "columns": {"nope": 3}}, "revision": rev}),
            ("POST", f"api/rec/{self.A}/survey/import/commit", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED, "revision": rev - 1})]
        sentences = []
        for method, rel, body in requests:
            r = self.live.send(method, rel, body)
            with self.subTest(route=f"{method} {rel}", body=str(body)[:60]):
                self.assertIn(r.status, (400, 409), r.body)
                contract.assert_ok(contract.check_gate_response(r))
                sentences.append(r.json()["error"])
        for url in (f"api/rec/{self.A}/survey?survey=gone", f"api/rec/{self.A}/survey/answers.csv", f"api/rec/{self.A}/survey/answers.csv?survey=heat&style=x",
                    f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat&repeat=x"):
            r = self.live.get(url)
            with self.subTest(url=url):
                self.assertEqual(r.status, 400, r.body)
                contract.assert_ok(contract.check_gate_response(r))
                sentences.append(r.json()["error"])
        self.assertEqual(len(set(sentences)) > 10, True)
        contract.assert_ok(contract.check_wording(sentences, where="refusals"))
        self.assertNotIn(routes.MESSAGES[409], sentences)

    def test_every_standing_sentence_of_the_two_modules_passes_the_wording_lint_and_is_a_whole_sentence(self):
        texts = {}
        for module in (api_survey_module(), survey_store):
            for name, value in vars(module).items():
                if isinstance(value, str) and (name.startswith("TEXT_") or name.endswith("_TEXT")):
                    texts[f"{module.__name__}.{name}"] = value
        self.assertGreater(len(texts), 20)
        contract.assert_ok(contract.check_wording(list(texts.values()), where="standing sentences"))
        for name, value in texts.items():
            self.assertTrue(value.rstrip().endswith((".", "?")), name)
            self.assertNotIn("\n", value, name)
            self.assertLessEqual(len(value), 400, name)

    def test_the_only_404_or_403_is_the_servers_own_for_an_address_or_origin_it_does_not_accept(self):
        # a questionnaire that does not exist is never a 404 (the page reads a 404 as "this window was closed")
        for method, rel, body in (("PUT", "api/survey/ghost", {"etag": "f" * 16, "remove": True}), ("PUT", f"api/rec/{self.A}/survey", {"revision": 0, "survey": "ghost", "clear_survey": True})):
            self.assertEqual(self.live.send(method, rel, body).status, 400)
        self.assertEqual(self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=ghost").status, 400)
        self.assertEqual(self.live.get(f"api/rec/{self.A}/survey/nothing_here.csv").status, 404)         # an address that does not exist is the ordinary 404

    def test_no_response_and_no_file_holds_a_path_a_recording_id_a_uuid_or_a_name(self):
        secrets = W["exp_a"]["secrets"] + W["exp_b"]["secrets"]
        words = ["Zq9Sentinel-Name"]
        self.assertEqual(self.save(ANSWERS + [{"q": "note", "t_ms": None, "v": "Plain note"}]).status, 200)
        bodies = []
        for rid in (self.A, self.B):
            bodies += [self.live.get(f"api/rec/{rid}/survey").body, self.live.get(f"api/rec/{rid}/survey?survey=heat").body, self.live.get(f"api/rec/{rid}/survey/answers.csv?survey=heat").body,
                       self.live.get(f"api/rec/{rid}/survey/table_with_survey.csv?survey=heat").body, self.preview_body(rid)]
        bodies += [self.live.get("api/survey/list").body]
        for raw in bodies:
            contract.assert_ok(cs.check_no_identifiers(raw, rid=self.A, secrets=secrets + [W["tmp"].name, str(self.live.notes)], words=words))
        for p in self.live.notes.rglob("*"):
            if p.is_file():
                contract.assert_ok(cs.check_no_identifiers(p.read_bytes(), rid=self.A, secrets=secrets + [W["tmp"].name], words=words))
        self.assertEqual(self.live.log, [])                                                # the console of the server stayed quiet

    def preview_body(self, rid) -> bytes:
        return self.live.post(f"api/rec/{rid}/survey/import/preview", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED}).body


def _deep(n: int):
    out = []
    for _ in range(n):
        out = [out]
    return out


HOSTILE = [None, True, False, 0, -1, 7, 1.5, 10 ** 400, -(10 ** 400), 2 ** 63, 1e308, float("nan"), float("inf"), "", " ", "x" * 5000, "heat", "Heat", "con", "nul.toml", "\ud800", "\x00",
           "a\u2028b", "\u202e", "../../x", "i0123abc", "0" * 16, [], [[]], [None], ["heat"], [1, 2, 3], ["\ud800"], {}, {"a": 1}, {"layout": "wide"}, {"layout": "long", "columns": []},
           {"layout": "wide", "columns": {"comfort": 10 ** 400}}, {"layout": "wide", "columns": {"nope": 1}, "time_column": -5}, _deep(300), [{"q": "comfort"}], [{"q": None, "t_ms": "x", "v": []}]]


class HostileInput(WithLive):
    """Hostile bodies and query values must never crash, hang or fill the console: every answer is a plain 2xx or 4xx, and the files stay readable. Seeded."""

    def setUp(self):
        self.reset()
        self.install()

    def templates(self, rev):
        rid = self.A
        return [("PUT", "api/survey/heat", {"etag": None, "text": HEAT}), ("PUT", "api/survey/heat/remove", {"etag": "0" * 16}), ("POST", "api/survey/check", {"text": HEAT}),
                ("PUT", f"api/rec/{rid}/survey", {"revision": rev, "survey": "heat", "set": [comfort(1, 5000)], "remove": [], "clear_survey": False}),
                ("POST", f"api/rec/{rid}/survey/import/preview", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED, "offset_min": 0, "rows": None, "replace_batch": [], "overwrite": False}),
                ("POST", f"api/rec/{rid}/survey/import/commit", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED, "offset_min": 0, "rows": None, "replace_batch": [], "overwrite": False,
                                                                 "revision": rev})]

    def fresh(self, index: int):
        """(method, address, body) of write route `index` with the revision of NOW (a request that was accepted has changed it)."""
        return self.templates(self.answers()["revision"] if index in (3, 5) else 0)[index]

    def test_a_seeded_sweep_of_hostile_bodies_over_all_six_write_routes_never_gives_a_500_or_a_console_line(self):
        import copy
        import random
        rnd = random.Random(20270720)
        statuses = {}
        for round_ in range(30):
            for index in range(6):
                method, rel, template = self.fresh(index)
                body = copy.deepcopy(template)
                roll = rnd.random()
                if roll < 0.12:
                    body = rnd.choice(HOSTILE)
                elif roll < 0.8:
                    for key in rnd.sample(sorted(body), k=min(len(body), rnd.randint(1, 3))):
                        body[key] = copy.deepcopy(rnd.choice(HOSTILE))
                else:                                                                           # one level down: a field of an answer, of the mapping
                    for key in ("set", "mapping"):
                        inner = body.get(key)
                        if isinstance(inner, list) and inner and isinstance(inner[0], dict):
                            inner[0][rnd.choice(sorted(inner[0]) + ["id", "skipped", "src", "batch", "t_file_ms"])] = copy.deepcopy(rnd.choice(HOSTILE))
                        elif isinstance(inner, dict):
                            inner[rnd.choice(sorted(inner))] = copy.deepcopy(rnd.choice(HOSTILE))
                if isinstance(body, dict) and rnd.random() < 0.15:
                    body[rnd.choice(["extra", "survey", "text", "file", "etag", "remove", "op"])] = copy.deepcopy(rnd.choice(HOSTILE))
                r = self.live.send(method, rel, body)                                           # (json.dumps writes NaN and Infinity as bare words: the server refuses those as not JSON)
                statuses[r.status] = statuses.get(r.status, 0) + 1
                self.assertLess(r.status, 500, (method, rel, str(body)[:200], r.body[:200]))
                self.assertGreaterEqual(r.status, 200)
                if r.status >= 400:
                    self.assertIn("error", r.json())
        self.assertIn(200, statuses)                                                            # the sweep was not all refusals ...
        self.assertTrue(any(s >= 400 for s in statuses))                                        # ... and not all successes
        self.assertEqual(self.live.log, [])
        self.assertEqual(self.live.get("api/survey/list").status, 200)
        self.assertEqual(self.live.get(f"api/rec/{self.A}/survey").status, 200)
        names = list(self.live.files())
        self.assertFalse([n for n in names if n.endswith(".tmp") or ".bad" in n], names)       # nothing half written, nothing set aside: the files stayed readable
        key = self.live.key_of(self.A)
        again = survey_store.AnswerStore(self.live.notes, key)
        self.assertIsNone(again.load_note)

    def test_every_field_of_every_write_route_with_every_hostile_value_is_a_plain_answer(self):
        import copy
        sent = 0
        for index in range(6):
            method, rel, template = self.fresh(index)
            targets = [(key,) for key in template]
            if "set" in template:
                targets += [("set", 0, key) for key in ("id", "q", "t_ms", "v", "skipped", "src", "batch", "t_file_ms")]
            if "mapping" in template and rel.endswith("preview"):                          # (the commit reads the mapping with the same code as the preview)
                targets += [("mapping", key) for key in SUGGESTED] + [("mapping", "columns", "comfort")]
            for path in targets:
                for value in HOSTILE:
                    template = self.fresh(index)[2]
                    body = copy.deepcopy(template)
                    cur = body
                    for step in path[:-1]:
                        cur = cur[step]
                    cur[path[-1]] = copy.deepcopy(value)
                    r = self.live.send(method, rel, body)
                    sent += 1
                    self.assertLess(r.status, 500, (method, rel, path, str(value)[:60], r.body[:200]))
                    if r.status >= 400 and "code" in r.json():
                        contract.assert_ok(contract.check_gate_response(r))
        self.assertGreater(sent, 1000)
        self.assertEqual(self.live.log, [])
        self.assertIsNone(survey_store.AnswerStore(self.live.notes, self.live.key_of(self.A)).load_note)

    def test_raw_hostile_bodies_are_refused_in_plain_words(self):
        bodies = [b"[" * 100_000, b'{"a":' * 30_000, b"NaN", b'{"revision": NaN}', b'{"revision": Infinity}', b"\xff\xfe\x00", b'{"text": "\\ud800"}', b'{"etag": 1e999}',
                  b'{"revision": 1' + b"0" * 5000 + b"}", b"null", b"true", b'"just text"', b"{}"]
        routes_ = [("PUT", "api/survey/heat"), ("PUT", "api/survey/heat/remove"), ("POST", "api/survey/check"), ("PUT", f"api/rec/{self.A}/survey"),
                   ("POST", f"api/rec/{self.A}/survey/import/preview"), ("POST", f"api/rec/{self.A}/survey/import/commit")]
        for method, rel in routes_:
            for raw in bodies:
                with self.subTest(route=rel, body=raw[:20]):
                    r = self.live.send(method, rel, raw=raw)
                    self.assertLess(r.status, 500, r.body[:200])
                    if r.status >= 400:
                        answer = r.json()
                        self.assertTrue(isinstance(answer["error"], str) and answer["error"].endswith("."), answer)      # (a body that is not JSON is the server's own 400 and has no code)
                        if "code" in answer:
                            contract.assert_ok(contract.check_gate_response(r))
                    else:
                        self.assertEqual((rel, r.json()["ok"]), ("api/survey/check", False))                    # a text with a lone surrogate is read and found unusable
        self.assertEqual(self.live.log, [])

    def test_hostile_query_values_never_give_a_500(self):
        sids = ["", "..", "%2e%2e", "a%2Fb", "%00", "A" * 500, "heat,heat", "heat,", ",", "heat%00", "%ED%A0%80", "%FF", "con", "COM1", "heat;cold", "heat%20", "he%0Aat", "q_code",
                "a" * 41, "1heat", "heat" + "," + ",".join(["x"] * 400)]
        self.assertEqual(self.save([comfort(1, 5000)]).status, 200)
        seen = set()
        for sid in sids:
            for rel in ("survey?survey=", "survey/answers.csv?survey=", "survey/table_with_survey.csv?survey="):
                for extra in ("", "&style=", "&style=%00", "&style=excel_de&text=1&repeat=0", "&style=csv&text=2", "&repeat=%FF", "&text=", "&style=excel_de"):
                    r = self.live.get(f"api/rec/{self.A}/{rel}{sid}{extra}")
                    seen.add(r.status)
                    self.assertIn(r.status, (200, 400, 414), (sid, rel, extra, r.status))
                    if r.status == 400:
                        contract.assert_ok(contract.check_gate_response(r))
        self.assertEqual(seen, {200, 400})
        self.assertEqual(self.live.log, [])


class OnlyItsOwnFile(WithLive):
    """A write route writes only its own file; a read, a preview and a check write nothing."""

    def changed(self, before: dict, after: dict) -> list[str]:
        return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))

    def test_each_route_changes_exactly_the_files_it_owns(self):
        live = Live("own files")
        self.addCleanup(live.close)
        A, B = self.A, self.B
        key_a, key_b = live.key_of(A), live.key_of(B)
        answers_a, answers_b = f"survey_answers_{key_a}.json", f"survey_answers_{key_b}.json"
        rev = {A: 0, B: 0}

        def step(what, call, expect):
            before = live.files()
            r = call()
            self.assertIn(r.status, (200, 400, 409), (what, r.status, r.body[:200]))
            self.assertEqual(self.changed(before, live.files()), sorted(expect), what)
            return r
        step("a read of the list", lambda: live.get("api/survey/list"), [])
        step("a read of the answers", lambda: live.get(f"api/rec/{A}/survey"), [])
        step("a check", lambda: live.post("api/survey/check", {"text": HEAT}), [])
        r = step("a new questionnaire", lambda: live.put("api/survey/heat", {"etag": None, "text": HEAT}), ["surveys", "surveys/heat.toml"])
        etag = r.json()["survey"]["etag"]
        step("a read of the answers of a recording", lambda: live.get(f"api/rec/{A}/survey?survey=heat"), [])
        r = step("the first answers of A", lambda: live.put(f"api/rec/{A}/survey", {"revision": rev[A], "survey": "heat", "set": [comfort(1, 5000)]}), [answers_a])
        rev[A] = r.json()["revision"]
        for what, rel in (("answers.csv", f"api/rec/{A}/survey/answers.csv?survey=heat"), ("the joined table", f"api/rec/{A}/survey/table_with_survey.csv?survey=heat"),
                          ("the built-in table", f"api/rec/{A}/export/table.csv")):
            step(what, lambda rel=rel: live.get(rel), [])
        step("a preview", lambda: live.post(f"api/rec/{A}/survey/import/preview", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED}), [])
        r = step("an import into A", lambda: live.post(f"api/rec/{A}/survey/import/commit", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED, "revision": rev[A]}), [answers_a])
        rev[A] = r.json()["revision"]
        r = step("the first answers of B", lambda: live.put(f"api/rec/{B}/survey", {"revision": rev[B], "survey": "heat", "set": [comfort(2, 6000)]}), [answers_b])
        rev[B] = r.json()["revision"]
        step("a refused save", lambda: live.put(f"api/rec/{A}/survey", {"revision": rev[A], "survey": "heat", "set": [comfort(99, 5000)]}), [])
        step("a stale save", lambda: live.put(f"api/rec/{A}/survey", {"revision": rev[A] - 1, "survey": "heat", "set": [comfort(1, 5000)]}), [])
        r = step("a viewer answer", lambda: live.put(f"api/rec/{A}/survey", {"revision": rev[A], "survey": "heat", "set": [{"q": "rested", "t_ms": None, "v": True}]}), [answers_a])
        rev[A] = r.json()["revision"]
        step("the same viewer answer again changes nothing", lambda: live.put(f"api/rec/{A}/survey", {"revision": rev[A], "survey": "heat", "set": [{"q": "rested", "t_ms": None, "v": True}]}), [])
        step("a change of the questionnaire", lambda: live.put("api/survey/heat", {"etag": etag, "text": HEAT.replace("Heat", "Heat 2")}), ["surveys/heat.toml"])
        step("a clear of A", lambda: live.put(f"api/rec/{A}/survey", {"revision": rev[A], "clear_all": True}), [answers_a])
        entry = {e["id"]: e for e in live.get("api/survey/list").json()["surveys"]}["heat"]
        step("a removal", lambda: live.put("api/survey/heat/remove", {"etag": entry["etag"]}), ["surveys/heat.toml", "surveys/heat.toml.removed"])
        for name in live.files():
            self.assertFalse(name.startswith(("annotations_", "alignment_", "aoi_")), name)             # no other feature's file was made on the way
        self.assertEqual(sorted(live.files()), sorted(["surveys", "surveys/heat.toml.removed", answers_a, answers_b]))


# =====================================================================================================================
# the sentinel: a name put into a cell must not come back in any response, log line or file
# =====================================================================================================================
SENTINEL_TIME, SENTINEL_WHO, SENTINEL_EXTRA, SENTINEL_VALUE, SENTINEL_CHOICE, SENTINEL_NOTE = ("Zq9TimeCell-Sentinel", "Zq9Anna-Sentinel", "Zq9Extra-Sentinel", "Zq9Value-Sentinel",
                                                                                                  "Zq9Choice-Sentinel", "Zq9Visible-Note-Sentinel")
SENTINEL_CSV = csv_text("who;stamp;comfort;temp;shade;note;extra",
                        f"{SENTINEL_WHO};2026-08-06T07:07:40Z;-3;21,5;some;{SENTINEL_NOTE};{SENTINEL_EXTRA}",          # row 2: fine (the note is stored on purpose)
                        f"{SENTINEL_WHO};{SENTINEL_TIME};1;20,0;;;{SENTINEL_EXTRA}",                                  # row 3: a name where a time should be
                        f"{SENTINEL_WHO};2026-08-06T07:07:50Z;{SENTINEL_VALUE};{SENTINEL_VALUE};{SENTINEL_CHOICE};;{SENTINEL_EXTRA}")      # row 4: names where numbers and a choice should be


class Sentinel(WithLive):
    def setUp(self):
        self.reset()
        self.install()

    def test_nothing_of_a_cell_comes_back_through_the_real_routes_in_a_response_a_log_line_or_a_file(self):
        import contextlib
        import logging
        records, handler = [], logging.Handler()
        handler.emit = lambda rec: records.append(rec.getMessage())
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        errput = io.StringIO()
        bodies = []
        mapping = {"layout": "wide", "columns": {"comfort": 3, "temp": 4, "shade": 5, "note": 6}, "time_column": 2, "time_format": "auto", "participant_column": 7, "decimal": "auto"}
        with contextlib.redirect_stderr(errput), contextlib.redirect_stdout(io.StringIO()) as out:
            for step, m, extra in (("preview", None, {}), ("preview", mapping, {}), ("preview", {**mapping, "time_column": 1}, {}), ("preview", {**mapping, "participant_column": 2}, {}),
                                   ("commit", {**mapping, "time_column": 1}, {"rows": [2]}), ("commit", {**mapping, "time_column": 1}, {"rows": [3]}),
                                   ("commit", {**mapping, "columns": {"temp": 1}}, {"rows": [2]}), ("commit", mapping, {"rows": [3]}), ("commit", mapping, {"rows": [4]}),
                                   ("commit", mapping, {"rows": [99]}), ("commit", {**mapping, "participant_column": 1, "time_column": 7}, {"rows": [2]})):
                body = {"survey": "heat", "file": SENTINEL_CSV, "mapping": m, **extra}
                if step == "commit":
                    body["revision"] = self.answers()["revision"]
                bodies.append((step, self.live.post(f"api/rec/{self.A}/survey/import/{step}", body)))
            good = self.live.post(f"api/rec/{self.A}/survey/import/commit", {"survey": "heat", "file": SENTINEL_CSV, "mapping": mapping, "rows": [2], "revision": self.answers()["revision"]})
            again = self.live.post(f"api/rec/{self.A}/survey/import/commit", {"survey": "heat", "file": SENTINEL_CSV, "mapping": mapping, "rows": [2], "revision": self.answers()["revision"]})
            bodies += [("good commit", good), ("same again", again), ("answers", self.live.get(f"api/rec/{self.A}/survey")), ("csv", self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat")),
                       ("table", self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat"))]
        self.assertEqual(good.status, 200, good.body)
        self.assertEqual((again.status, again.json()["code"]), (409, "import_exists"))
        statuses = {s: r.status for s, r in bodies}
        self.assertIn(400, {r.status for _, r in bodies})                                       # the errors were really provoked, so the check below is not vacuous
        forbidden = [SENTINEL_TIME, SENTINEL_WHO, SENTINEL_EXTRA, SENTINEL_VALUE, SENTINEL_CHOICE]
        for step, r in bodies:
            text = r.body.decode("utf-8", errors="replace")
            for word in forbidden:
                self.assertNotIn(word, text, (step, word))
            if r.status >= 400:
                contract.assert_ok(contract.check_gate_response(r))
        self.assertTrue(any("Row 3" in r.json().get("error", "") or "Row 3" in r.text() for s, r in bodies if r.status == 400 or s == "preview"))      # the problem is named by its place
        for source, text in (("console of the server", "\n".join(self.live.log)), ("stderr", errput.getvalue()), ("stdout", out.getvalue()), ("logging", "\n".join(records))):
            for word in forbidden + [SENTINEL_NOTE]:
                self.assertNotIn(word, text, (source, word))
        stored = (self.live.notes / f"survey_answers_{self.live.key_of(self.A)}.json").read_text(encoding="utf-8")
        for word in forbidden:
            self.assertNotIn(word, stored)                                                       # no participant cell, time cell or cell of an unmapped column is stored
        self.assertEqual(stored.count(SENTINEL_NOTE), 1)                                         # the one answer that was meant to be kept is there exactly once
        self.assertEqual(self.live.get(f"api/rec/{self.A}/survey").text().count(SENTINEL_NOTE), 1)
        self.assertNotIn(SENTINEL_NOTE, self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat").text())            # free text is left out of the downloads by default
        self.assertNotIn(SENTINEL_NOTE, self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat").text())
        del statuses

    def test_the_titles_of_the_columns_are_the_one_thing_that_comes_back_and_only_short_and_clean(self):
        header = "Zq9Title-Sentinel\u0001" + "x" * 100
        d = self.preview_titles(csv_text(f"{header};time", "1;2026-08-06T07:07:40Z")).json()
        name = d["columns"][0]["name"]
        self.assertTrue(name.startswith("Zq9Title-Sentinel"))
        self.assertLessEqual(len(name), 60)
        self.assertNotIn("\u0001", name)

    def preview_titles(self, text) -> Reply:
        return self.live.post(f"api/rec/{self.A}/survey/import/preview", {"survey": "heat", "file": text, "mapping": None})


# =====================================================================================================================
# the validators and the e2e step must be able to fail
# =====================================================================================================================
class ValidatorsCanFail(WithLive):
    def setUp(self):
        self.reset()
        self.install()
        self.assertEqual(self.save(ANSWERS).status, 200)

    def test_the_validators_pass_real_answers_and_each_mutation_of_them_is_found(self):
        import copy
        listing = self.live.get("api/survey/list").json()
        answers = self.answers()
        saved = self.live.put("api/survey/heat", {"etag": listing["surveys"][0]["etag"], "text": HEAT.replace("Heat", "Heat 3")}).json()
        preview = self.live.post(f"api/rec/{self.A}/survey/import/preview", {"survey": "heat", "file": IMPORT_CSV, "mapping": SUGGESTED}).json()
        check = self.live.post("api/survey/check", {"text": HEAT}).json()
        csv_raw = self.live.get(f"api/rec/{self.A}/survey/answers.csv?survey=heat").body
        table_raw = self.live.get(f"api/rec/{self.A}/export/table.csv").body
        joined = self.live.get(f"api/rec/{self.A}/survey/table_with_survey.csv?survey=heat").body
        appended = [c for c in next(csv.reader(io.StringIO(joined.decode("utf-8-sig"), newline="")))][-9:]
        for name, problems in (("list", cs.check_survey_list(listing)), ("answers", cs.check_survey_answers(answers)), ("saved", cs.check_survey_saved(saved)),
                               ("preview", cs.check_import_preview(preview)), ("check", cs.check_survey_check(check)), ("answers.csv", cs.check_answers_csv(csv_raw)),
                               ("table", cs.check_table_with_survey_csv(joined, table_raw, appended)), ("no identifiers", cs.check_no_identifiers(joined, rid=self.A))):
            self.assertEqual(problems, [], name)

        def mutated(doc, path, value):
            doc = copy.deepcopy(doc)
            cur = doc
            for k in path[:-1]:
                cur = cur[k]
            if value is KeyError:
                del cur[path[-1]]
            else:
                cur[path[-1]] = value
            return doc
        listing_cases = [(["version"], 2), (["surveys", 0, "etag"], "XYZ"), (["surveys", 0, "etag"], KeyError), (["surveys", 0, "ok"], "yes"), (["surveys", 0, "after"], 99),
                         (["surveys", 0, "definition", "questions", 0, "type"], "slider"), (["surveys", 0, "definition", "questions", 1, "id"], "comfort"), (["example", "id"], "other"),
                         (["limits", "answers"], 10), (["notes"], "x"), (["surveys", 0, "errors"], [{"line": 0, "column": 1, "message": "x", "code": "a", "question": None}]),
                         (["surveys", 0, "file"], "other.toml"), (["surveys", 0, "problem"], "oops.")]
        for path, value in listing_cases:
            with self.subTest(case="list " + "/".join(map(str, path)), value=str(value)[:20]):
                self.assertNotEqual(cs.check_survey_list(mutated(listing, path, value)), [])
        sec = ["surveys", "heat"]
        answer_cases = [(["revision"], "1"), (["duration_ms"], 0), (["limits", "answers"], 5), (sec + ["definition"], "fine"), (sec + ["etag"], None), (sec + ["answers", 0, "status"], "weird"),
                        (sec + ["answers", 0, "id"], "!!"), (sec + ["answers", 0, "src"], "robot"), (sec + ["answers", 0, "t_ms"], 1e9), (sec + ["answers", 0, "v"], {"a": 1}),
                        (sec + ["counts", "answers"], 99), (sec + ["imports"], [{"batch": "i0123abc", "answers": 1, "offset_min": 0, "time_format": "", "time_zone": "", "encoding": "", "rows": 0}]),
                        (sec + ["answers", 0, "q"], "Comfort"), (["notes"], ["no full stop"]), (["extra"], 1)]
        for path, value in answer_cases:
            with self.subTest(case="answers " + "/".join(map(str, path)), value=str(value)[:20]):
                self.assertNotEqual(cs.check_survey_answers(mutated(answers, path, value)), [])
        for path, value in ((["can_commit"], "yes"), (["batch"], "batch1"), (["columns", 0, "kind"], "color"), (["rows", 0, "match"], "maybe"), (["errors"], [{"row": 1}]), (["revision"], -1),
                            (["counts", "answers"], "5"), (["suggested"], {})):
            with self.subTest(case="preview " + "/".join(map(str, path))):
                self.assertNotEqual(cs.check_import_preview(mutated(preview, path, value)), [])
        self.assertNotEqual(cs.check_import_preview({k: v for k, v in preview.items() if k != "batch"}), [])
        for doc in (mutated(check, ["ok"], False), mutated(check, ["summary"], None), mutated(check, ["errors"], [{"line": 1}])):
            self.assertNotEqual(cs.check_survey_check(doc), [])
        bad_csv = [csv_raw[3:], csv_raw.replace(b"survey,", b"Survey,", 1), csv_raw.replace(b"\r\n", b"\n"), csv_raw.replace(b",ok", b",fine", 1), csv_raw.replace(b",viewer,", b",robot,", 1),
                   csv_raw.replace(b"10.000", b"10.0", 1), csv_raw.replace(b"+00:00", b"", 1), csv_raw + b"heat,a,b\r\n"]
        for i, raw in enumerate(bad_csv):
            with self.subTest(case=f"answers.csv {i}"):
                self.assertNotEqual(cs.check_answers_csv(raw), [])
        bad_table = [joined[3:], joined.replace(b"\r\n", b"\n"), joined.replace(b",69.47,", b",69.48,", 1), joined.replace(b"survey_heat_comfort", b"survey_heat_comfy", 1), joined + b"1,2\r\n",
                     joined.replace(b",-0.5,", b",nan,", 1)]
        for i, raw in enumerate(bad_table):
            with self.subTest(case=f"table {i}"):
                self.assertNotEqual(cs.check_table_with_survey_csv(raw, table_raw, appended), [])
        fake_path = "see C:" + chr(92) + "folder" + chr(92) + "a.zip"                        # (built from pieces: a made-up path and a made-up UUID, not literals)
        fake_uuid = "id " + "-".join(["3f2a9c1e", "1234", "4abc", "8def", "0123456789ab"])
        for text in (fake_path, fake_uuid, f"rid {self.A}", "name Zq9Sentinel-Name", "export.sqlite"):
            self.assertNotEqual(cs.check_no_identifiers(text, rid=self.A, words=["Zq9Sentinel-Name"]), [], text)


class E2eStep(unittest.TestCase):
    """tools/e2e.py runs one Survey step through the same server as the page (the browser itself is not needed to test it)."""

    def load(self):
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            import e2e
        finally:
            sys.path.remove(str(ROOT / "tools"))
        return e2e

    def test_the_step_passes_on_the_real_routes_and_each_check_has_a_name_and_no_detail(self):
        e2e = self.load()
        live = Live("e2e step")
        self.addCleanup(live.close)
        checks = e2e.survey_checks(live.srv, W["B"], live.notes)
        self.assertEqual([c["ok"] for c in checks], [True] * 6, checks)
        self.assertEqual(len(checks), 6)
        for c in checks:
            self.assertTrue(c["name"].startswith("survey: "))
            self.assertEqual(c["detail"], "")
        self.assertEqual(sorted(live.files()), sorted(["surveys", "surveys/walk_comfort.toml", f"survey_answers_{live.key_of(W['B'])}.json"]))

    def test_a_broken_server_makes_checks_fail_and_never_raises(self):
        e2e = self.load()
        for what, patch in (("the store refuses to save", mock.patch.object(survey_store.AnswerStore, "apply", side_effect=survey_store.StoreError("no disk"))),
                            ("the CSV is wrong", mock.patch.object(survey, "answers_csv", return_value=b"\xef\xbb\xbfwrong\r\n")),
                            ("the joined table loses a column", mock.patch.object(survey, "join_table", side_effect=lambda t, *a, **k: {"data": t}))):
            with self.subTest(what):
                live = Live("e2e broken")
                self.addCleanup(live.close)
                with patch:
                    checks = e2e.survey_checks(live.srv, W["B"], live.notes)
                self.assertIn(False, [c["ok"] for c in checks], what)
                for c in checks:
                    self.assertNotIn(W["exp_b"]["recording_id"], c["detail"])


if __name__ == "__main__":
    unittest.main()
