"""The face add-on end to end, on a REAL GazeWake server in a fresh `python -I` process with GAZEWAKE_FEATURES=face (Phase 9, exit criteria 2, 3 and 5 on the wire).

NOTHING HERE IS REAL. The recordings are made-up export zips (tests/synthetic.py; the scene video is the clip named by GAZEWAKE_TEST_CLIP when it is set, else random bytes), the face tables are
written by tests/face_oracle.py (every column of positions holds a CANARY number), a "recording that a program has to read" is random bytes with a .mp4 name (no picture, no face), and the
program is tests/fake_face_engine.py (15 modes), copied into a made-up engine folder and started by the REAL runner (gazewake/face_engine.py) as a real child process of the server.
A canary file name, folder name, number and word is put everywhere that must not show; the tests look for each of them in every answer, in every saved file and on the console.

WHAT IS CHECKED, over HTTP only (the routes of gazewake/api_face.py as the page uses them):
  the gate         start, attach and download refuse without a matching confirmation (412), a swapped file, a changed description of a program, a changed file of a program (a longer file, and a file
                   with only another time) void it (409) and take the numbers out of the session; the refusals are 400, 409, 412 or 413 with {error, code}, never 403 or 404
  the numbers      a confirmed table is read; the lines are in the session (restricted: byte-identical table.csv, segments.csv, metrics and comparison before and after), the Alignment tab lists the
                   source 'face camera', a shift that was saved is applied again when the lines come back, the download holds the program and the note on every row, forget removes everything
  the exclusion    a byte-identical copy of the scene video (under another name and time), a copy of the zip file of the library, a hard link to it and a .zip file are refused at the listing, at
                   the confirmation and at the start (the real runner is never given them: the program's own report of its argument list proves it)
  the programs     all 15 modes of the made-up program through the real runner: what has to fail fails with a plain sentence and keeps NOTHING, what is hostile and survives keeps only numbers; the
                   environment of the child holds no GAZEWAKE_ and no PYTHON variable but the two that the runner sets, its folder is the engine folder, its input is empty
  stopping         cancel, forget and withdrawal while a program runs end it and what it started (a process id that is polled until it is gone, with a monotonic deadline); one reading at a time
Nothing sleeps for a result: every wait is on a condition with a generous limit that only guards against a hang. Windows only for the programs (the runner is a Windows runner).
Run:  python -I -B -X utf8 tests/test_face_optin.py
"""
import contextlib
import csv
import ctypes
import http.client
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import contract_face as CF  # noqa: E402
import face_io_world as W  # noqa: E402
import face_oracle as O  # noqa: E402
import synthetic  # noqa: E402
from gazewake import face, face_io  # noqa: E402

PACKAGE_ROOT = Path(os.environ.get("GAZEWAKE_FACE_PACKAGE_ROOT") or ROOT)    # the folder whose gazewake package the server runs: a copy with one fault in it, in the harness at the end of this file
WINDOWS = os.name == "nt"
LIMIT_S = 120                                    # how long a wait for a CONDITION may last before the test gives up: a guard against a hang, never an expected time
FAKE = ROOT / "tests" / "fake_face_engine.py"
FACE_ROUTES = ("", "/progress", "/confirm", "/revoke", "/start", "/cancel", "/attach", "/forget")
POST_TAILS = ("/confirm", "/revoke", "/start", "/cancel", "/attach", "/forget")
PAUSE = threading.Event()                        # never set: waiting on it is a pause that can end by time only
TABLE_SECRETS = [W.CANARY_STEM, W.CANARY_STEM.lower(), W.CANARY_ENGINE, W.CANARY_ENGINE.lower(), "WorldFq_", "export.zip", O.CANARY_NUMBER, O.CANARY_NAME, O.CANARY_GEO_NAME]
ENGINE_CANARIES = ["face_box", "embedding", "landmarks", "canary text", "Alice", "DROP TABLE", "7777.5"]
# the numbers of the mode 'ok' of tests/fake_face_engine.py, worked out by hand there (tests/test_face_engine.py checks them against the independent oracle); NaN is a gap
NAN = float("nan")
OK_SERIES = {
    "face_au01_r_est": [0.5, 2.5, 2.0, 1.0, NAN, 0.5, 2.5, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, 2.5, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, 0.45, 0.6, NAN, 1.05, 1.25, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 0.5, 0.0, NAN, 0.5, 0.5, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 1.0, 0.5, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}

CHILD = r"""
import json, os, sys, threading
root, notes, zips, fast = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), sys.argv[4] == "1"
sys.path.insert(0, root)
from gazewake import library, routes, server
if fast:                                         # (the documented seam of the tests: a shorter wait for a program that stays, and a smaller cap on what it may send; everything else is the real runner)
    import functools
    from gazewake import api_face, face, face_engine
    api_face.configure(starter=functools.partial(face_engine.start_engine_job, exit_grace_s=2.0, kill_wait_s=8.0))
    face.MAX_OUTPUT_BYTES = 60000
entries = [library.make_entry(z, label="Recording %d" % i) for i, z in enumerate(zips)]
srv = server.GazeWakeServer(entries, annotations_dir=notes)
lines = []
srv.log = lines.append
srv.start_in_thread()
print(json.dumps({"url": srv.url, "features": sorted(routes.FEATURES), "rids": [e.rid for e in entries]}), flush=True)
sys.stdin.read()
print(json.dumps({"console": lines, "threads": sorted(t.name for t in threading.enumerate())}), flush=True)
"""


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def wait_for(condition, what, limit=LIMIT_S):
    """Wait for a condition (a call that answers something true); the limit only guards against a hang."""
    end = time.monotonic() + limit
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"gave up waiting for {what}")
        PAUSE.wait(0.03)


class Proc:
    """A handle to a process taken while it is alive: it cannot be fooled by a process id that is used again, and asking never ends the process."""
    SYNCHRONIZE, TERMINATE = 0x00100000, 0x0001
    _lib = None

    @classmethod
    def lib(cls):
        if cls._lib is None:
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = ctypes.c_uint32, [ctypes.c_void_p, ctypes.c_uint32]
            k.TerminateProcess.restype, k.TerminateProcess.argtypes = ctypes.c_int, [ctypes.c_void_p, ctypes.c_uint]
            k.CloseHandle.restype, k.CloseHandle.argtypes = ctypes.c_int, [ctypes.c_void_p]
            cls._lib = k
        return cls._lib

    def __init__(self, pid):
        self.pid = pid
        self.handle = self.lib().OpenProcess(self.SYNCHRONIZE | self.TERMINATE, 0, pid)
        assert self.handle, f"could not take a handle to process {pid}: it was gone before the test looked"

    def gone(self, ms=0) -> bool:
        return self.lib().WaitForSingleObject(self.handle, ms) == 0

    def wait_gone(self, limit=LIMIT_S) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if self.gone(100):
                return True
        return self.gone()

    def kill(self):
        self.lib().TerminateProcess(self.handle, 1)

    def close(self):
        if self.handle:
            self.lib().CloseHandle(self.handle)
            self.handle = None


def table_files(text=None):
    return {W.CANARY_STEM + ".csv": text if text is not None else W.table_text("ramp", 3, 60)}


def video_bytes(seed=21, n=60_000):
    return random.Random(seed).randbytes(n)


def make_world(base, name, files, *, seed=1):
    clip = synthetic.test_clip()
    return W.World(base, name, files, seed=seed, video_bytes=clip[0] if clip else None)


def tree_of(*folders) -> dict:
    out = {}
    for folder in folders:
        folder = Path(folder)
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                st = path.stat()
                out[str(path)] = (st.st_size, st.st_mtime_ns)
            else:
                out[str(path)] = None
    return out


class Reply:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, {k.lower(): v for k, v in headers.items()}

    def json(self):
        return json.loads(self.body)

    def text(self):
        return self.body.decode("utf-8")


class Program:
    """GazeWake in a fresh interpreter over the zips of some worlds (GAZEWAKE_FEATURES=face, GAZEWAKE_HOME the home of the first world). Every answer is kept for the search for what must never show."""

    def __init__(self, worlds, *, fast=False, features="face", extra_env=None, zips=None):
        self.worlds = worlds
        env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_")}
        env.update(extra_env or {})
        if features is not None:
            env["GAZEWAKE_FEATURES"] = features
        env["GAZEWAKE_HOME"] = str(worlds[0].home)
        fd, name = tempfile.mkstemp(prefix="gw_face_optin_err_")
        os.close(fd)                                                     # (an open descriptor would keep Windows from deleting the file at the end: 279 were left in %TEMP%)
        self.errfile = Path(name)
        self.err = open(self.errfile, "wb")
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(PACKAGE_ROOT), str(worlds[0].notes), json.dumps([str(z) for z in (zips or [w.rec / "export.zip" for w in worlds])]), "1" if fast else "0"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True, encoding="utf-8", env=env)
        line = self.child.stdout.readline()
        if not line:
            self.child.kill()
            self.err.close()
            said = self.errfile.read_text(encoding="utf-8", errors="replace")[:600]
            with contextlib.suppress(OSError):
                self.errfile.unlink()
            raise AssertionError("the program did not start: " + said)
        self.info = json.loads(line)
        url = self.info["url"]
        self.origin = url.split("/t/")[0]
        self.port = int(self.origin.rsplit(":", 1)[1])
        self.prefix = "/t/" + url.split("/t/")[1]
        self.rids = self.info["rids"]
        self.rid = self.rids[0]
        self.token = self.prefix.split("/")[2]
        self.keys: set = set()                        # the keys that the saved files hold (the key of a recording and the key of the gate): they must reach no answer
        self.seen: list = []
        self.tail: dict = {}
        self.stopped = False

    # ---- asking
    def call(self, method, rel, body=None, headers=None, rid=None) -> Reply:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, self.prefix + rel, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        out = Reply(r.status, data, dict(r.getheaders()))
        c.close()
        self.seen.append((method, rel, out.status, data))
        return out

    def rel(self, tail="", rid=None):
        return f"api/rec/{rid or self.rid}/face{tail}"

    def get(self, tail="", rid=None) -> Reply:
        return self.call("GET", self.rel(tail, rid))

    def api(self, rel) -> Reply:
        return self.call("GET", rel)

    def post(self, tail, obj=None, *, raw=None, headers=None, rid=None) -> Reply:
        h = {"Content-Type": "application/json", "Origin": self.origin}
        h.update(headers or {})
        body = raw if raw is not None else json.dumps({} if obj is None else obj, separators=(",", ":"))
        return self.call("POST", self.rel(tail, rid), body=body, headers=h)

    def status(self, rid=None) -> dict:
        r = self.get("", rid)
        assert r.status == 200, r.body
        return r.json()

    def confirm_body(self, doc=None, *, engine=None, reference=W.REFERENCE, licence_checked=False) -> dict:
        """What the page sends: the version of the text, the mark of the file (of the file AND the program for a recording), the reference and the box."""
        doc = doc or self.status()
        if engine is None:
            mark, eid = doc["file"]["mark"], None
        else:
            row = next(e for e in doc["engines"] if e["id"] == engine)
            mark, eid = row["mark"], engine
        return {"version": doc["confirmation"]["version"], "mark": mark, "engine": eid, "reference": reference, "licence_checked": licence_checked}

    def confirm(self, rid=None, **kw) -> Reply:
        return self.post("/confirm", self.confirm_body(self.status(rid), **kw), rid=rid)

    def wait_job(self, rid=None, limit=LIMIT_S) -> dict:
        """The progress of the job once it is not running (the document of the outcome). A monotonic deadline guards against a hang."""
        end = time.monotonic() + limit
        while True:
            d = self.get("/progress", rid).json()
            if d["state"] != "running":
                return d
            if time.monotonic() > end:
                raise AssertionError("the reading did not end")
            PAUSE.wait(0.05)

    def run_to_end(self, rid=None, **kw) -> dict:
        """Confirm, start, wait: the progress document of the end."""
        r = self.confirm(rid, **kw)
        assert r.status == 200, (r.status, r.body)
        r = self.post("/start", rid=rid)
        assert r.status in (200, 202), (r.status, r.body)
        return self.wait_job(rid)

    def tracks(self, rid=None) -> dict:
        r = self.api(f"api/rec/{rid or self.rid}/tracks")
        assert r.status == 200
        return r.json()

    def face_tracks(self, rid=None) -> list:
        return sorted(k for k in self.tracks(rid) if k.startswith("face_"))

    def alignment(self, rid=None) -> dict:
        r = self.api(f"api/rec/{rid or self.rid}/alignment")
        assert r.status == 200
        return r.json()

    def put_alignment(self, offsets, rid=None) -> dict:
        doc = self.alignment(rid)
        body = json.dumps({"revision": doc["revision"], "offsets_s": offsets})
        r = self.call("PUT", f"api/rec/{rid or self.rid}/alignment", body=body, headers={"Content-Type": "application/json", "Origin": self.origin})
        assert r.status == 200, (r.status, r.body)
        return r.json()

    def other_exports(self, rid=None) -> dict:
        """The answers that must not change when lines of the face camera come or go: table.csv, segments.csv, the metrics and the comparison (bytes)."""
        rid = rid or self.rid
        out = {}
        for name, rel in (("table", f"api/rec/{rid}/export/table.csv"), ("segments", f"api/rec/{rid}/export/segments.csv"), ("metrics", f"api/rec/{rid}/metrics"), ("compare", f"api/rec/{rid}/compare")):
            r = self.api(rel)
            assert r.status == 200, (name, r.status, r.body[:200])
            out[name] = r.body
        return out

    def session_notes(self, rid=None) -> list:
        return list(self.api(f"api/rec/{rid or self.rid}/session").json().get("notes") or [])

    def face_csv(self, rid=None) -> Reply:
        return self.api(f"api/rec/{rid or self.rid}/export/face.csv")

    def face_bodies(self) -> list:
        return [body for method, rel, status, body in self.seen if "/face" in rel or rel.endswith("face.csv")]

    def leaks(self, secrets) -> list:
        return CF.check_no_leaks(self.face_bodies(), secrets)

    def everywhere(self, names) -> list:
        """Plain substring search of EVERY answer that was kept (the data routes too: the session, the lines, the Alignment tab), for the names, the secret address and the keys."""
        problems = []
        for method, rel, status, body in self.seen:
            text = body.decode("utf-8", "replace")
            for name in [*names, self.token, *self.keys]:
                if name and name in text:
                    problems.append(f"{method} {rel.split('?')[0][:60]} ({status}) holds {name[:30]!r}")
        return problems

    def notes_text(self, world) -> str:
        """The text of every file of the add-on in the notes folder (the saved record, the numbers, a set-aside file); the keys that they hold are remembered for the search of the answers."""
        out = []
        for path in sorted(Path(world.notes).glob("face_*")):
            if not path.is_file():
                continue
            raw = path.read_text(encoding="utf-8", errors="replace")
            out.append(raw)
            m = re.match(r"face_([0-9a-f]{16})", path.name)
            if m:
                self.keys.add(m.group(1))
            if path.name.endswith(".json"):
                with contextlib.suppress(ValueError, AttributeError, TypeError):
                    record = json.loads(raw).get("confirmation")
                    if isinstance(record, dict) and isinstance(record.get("key"), str):
                        self.keys.add(record["key"])
        return "\n".join(out)

    def stop(self) -> dict:
        if self.stopped:
            return self.tail
        self.stopped = True
        with contextlib.suppress(OSError):
            self.child.stdin.close()
        try:
            tail = self.child.stdout.readline()
            self.tail = json.loads(tail) if tail else {}
        except (ValueError, OSError):
            self.tail = {}
        try:
            self.child.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait(timeout=30)
        with contextlib.suppress(OSError):
            self.child.stdout.close()
        self.err.close()
        self.tail["stderr"] = self.errfile.read_text(encoding="utf-8", errors="replace")
        with contextlib.suppress(OSError):
            self.errfile.unlink()
        return self.tail


def saved_files(world) -> list:
    """The files of the add-on in the notes folder of a world (face_<key>.json, results, set-aside files, face_tmp)."""
    notes = Path(world.notes)
    return sorted(p.name for p in notes.glob("face_*") if p.is_file()) if notes.is_dir() else []


def scratch_folders(world) -> list:
    base = Path(world.notes) / face_io.TEMP_FOLDER
    return sorted(p.name for p in base.iterdir()) if base.is_dir() else []


def rows_of(csv_bytes: bytes) -> list:
    text = csv_bytes.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def series_of(csv_bytes: bytes) -> dict:
    """{id of the series: [value or nan per row]} of the download (the header is 'id [unit]')."""
    table = rows_of(csv_bytes)
    out = {}
    for i, name in enumerate(table[0]):
        m = re.match(r"(face_[a-z0-9_]+) \[", name)
        if m:
            out[m.group(1)] = [float(r[i]) if r[i] != "" else NAN for r in table[1:]]
    return out


def same(a, b) -> bool:
    return len(a) == len(b) and all((x != x and y != y) or abs(x - y) < 1e-9 for x, y in zip(a, b))


class Base(unittest.TestCase):
    """A temporary folder and the helper to read what a refusal says."""

    @classmethod
    def make_tmp(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="gw_face_optin_", ignore_cleanup_errors=True)
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        cls.secrets = TABLE_SECRETS + [cls.root.name]

    def assert_notes_clean(self, world, prog=None, need=True):
        """The files of the add-on in the notes folder hold no name, path, folder or secret address (a positive control: there is something to read)."""
        prog = prog or self.prog
        text = prog.notes_text(world)
        if need:
            self.assertTrue(text, "there is a saved record to read")
        names = [W.CANARY_STEM, W.CANARY_STEM.lower(), W.CANARY_ENGINE, W.CANARY_ENGINE.lower(), "CanaryFaceVideo", "WorldFq_", self.root.name, "export.zip", "fake_face_engine", "face_camera",
                 prog.token, str(world.base), O.CANARY_NUMBER, O.CANARY_NAME, O.CANARY_GEO_NAME, *getattr(self, "extra_names", ())]
        self.assertEqual([n for n in names if n in text], [])

    @classmethod
    def finish(cls, prog, extra=()):
        """The end of a class: nothing that must not show is in ANY answer, and the console and the error output of the program were empty."""
        names = [W.CANARY_STEM, W.CANARY_STEM.lower(), W.CANARY_ENGINE, W.CANARY_ENGINE.lower(), "CanaryFaceVideo", "WorldFq_", cls.root.name, *extra]
        problems = prog.everywhere(names) + CF.check_no_leaks(prog.face_bodies(), cls.secrets)
        assert problems == [], problems[:5]
        tail = prog.stop()
        assert [t for t in tail["threads"] if "face" in t.lower()] == [], tail["threads"]
        assert tail["console"] == [] and tail["stderr"] == "", (tail["console"][:3], tail["stderr"][:300])

    def refused(self, reply, status, code):
        body = reply.json()
        self.assertEqual((reply.status, body.get("code")), (status, code), reply.body[:300])
        self.assertEqual(CF.check_refusal(reply.status, body), [])
        return body


# =====================================================================================================================
# the gate and the numbers, with a table that another program wrote
# =====================================================================================================================
class Tables(Base):
    @classmethod
    def setUpClass(cls):
        cls.make_tmp()
        cls.world = make_world(cls.root, "a", table_files())
        cls.other = make_world(cls.root, "b", table_files(W.table_text("ramp", 4, 40)), seed=2)
        cls.originals = [{p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in w.face.iterdir()} for w in (cls.world, cls.other)]
        cls.prog = Program([cls.world, cls.other])
        cls.addClassCleanup(cls.prog.stop)
        cls.rid = cls.prog.rid
        cls.secrets += [*cls.prog.rids, *cls.world.info["secrets"], *cls.other.info["secrets"]]
        assert "face" in cls.prog.info["features"], cls.prog.info

    def setUp(self):
        self.prog.post("/forget")
        self.prog.post("/forget", rid=self.prog.rids[1])
        for world, kept in zip((self.world, self.other), self.originals):                     # every test starts from the folder as it was made
            for path in world.face.iterdir():
                if path.name not in kept:
                    path.unlink()
            for name, (data, mtime) in kept.items():
                path = world.face / name
                if not path.exists() or path.read_bytes() != data or path.stat().st_mtime_ns != mtime:
                    path.write_bytes(data)
                    os.utime(path, ns=(mtime, mtime))

    # ---- reading makes nothing
    def test_a_first_run_without_a_home_folder_and_every_read_make_nothing(self):
        w = make_world(self.root, "c", table_files(), seed=3)
        shutil.rmtree(w.home)                                                  # a first run: the folder of the program's own files does not exist yet
        p = Program([w])
        try:
            before = tree_of(w.base)
            self.assertFalse(w.home.exists())
            for tail in ("", "/progress"):
                self.assertEqual(p.get(tail).status, 200)
            self.assertEqual(p.api(f"api/rec/{p.rid}/export/face.csv").status, 412)
            doc = p.status()
            self.assertEqual((doc["state"], doc["engines"], CF.check_status(doc, state="needs_confirmation")), ("needs_confirmation", [], []))
            self.assertEqual(p.post("/cancel").status, 200)
            self.assertEqual(tree_of(w.base), before, "reading, a refusal and a cancel create or change nothing")
            self.assertFalse(w.home.exists())
            self.assertEqual(saved_files(w), [])
        finally:
            tail = p.stop()
        self.assertEqual([t for t in tail["threads"] if "face" in t.lower()], [], "no thread of the add-on before a job")
        self.assertEqual(tail["console"], [])
        self.assertEqual(tail["stderr"], "")

    # ---- the gate refuses
    def test_start_attach_and_download_refuse_without_a_matching_confirmation(self):
        doc = self.prog.status()
        self.assertEqual(CF.check_status(doc, state="needs_confirmation"), [])
        self.assertEqual([f["usable"] for f in doc["files"]], [True])
        for r, code in ((self.prog.post("/start"), "not_confirmed"), (self.prog.post("/attach"), "not_confirmed"), (self.prog.face_csv(), "not_confirmed")):
            body = self.refused(r, 412, code)
            self.assertNotIn(W.CANARY_STEM, body["error"])
        self.assertEqual(self.face_tracks(), [])

    def face_tracks(self):
        return self.prog.face_tracks()

    def test_a_confirmation_that_does_not_match_is_refused_with_a_sentence(self):
        doc = self.prog.status()
        good = self.prog.confirm_body(doc)
        self.refused(self.prog.post("/confirm", {**good, "mark": "0" * 12}), 409, "file_changed")
        self.refused(self.prog.post("/confirm", {**good, "version": good["version"] + 1}), 409, "confirmation_version")
        self.refused(self.prog.post("/confirm", {**good, "reference": "Alice Smith"}), 400, "reference_invalid")
        self.refused(self.prog.post("/confirm", {**good, "reference": "name@example.org 12"}), 400, "reference_invalid")
        self.refused(self.prog.post("/confirm", {**good, "reference": ""}), 400, "reference_invalid")
        self.refused(self.prog.post("/confirm", {**good, "engine": "0123abcd"}), 400, "engine_not_needed")
        self.refused(self.prog.post("/confirm", {**good, "licence_checked": "yes"}), 400, "request_invalid")
        self.refused(self.prog.post("/confirm", {**good, "mark": "XYZ"}), 400, "request_invalid")
        self.refused(self.prog.post("/confirm", {**good, "extra": 1}), 400, "request_invalid")
        self.refused(self.prog.post("/confirm", raw="[1,2]"), 400, "request_invalid")
        self.assertEqual(self.prog.status()["state"], "needs_confirmation", "a refused confirmation changes nothing")

    def test_hostile_bodies_give_a_plain_400_and_never_a_500(self):
        good = self.prog.confirm_body()
        hostile = ['{"version":1,"mark":"%s","engine":null,"reference":"\\ud800 12","licence_checked":false}' % good["mark"],           # a lone surrogate
                   '{"version":1e400,"mark":"%s","engine":null,"reference":"Form 12","licence_checked":false}' % good["mark"],         # not a finite number
                   '{"version":NaN,"mark":"%s","engine":null,"reference":"Form 12","licence_checked":false}' % good["mark"],
                   '{"version":true,"mark":"%s","engine":null,"reference":"Form 12","licence_checked":false}' % good["mark"],
                   '{"version":1,"mark":"%s","engine":null,"reference":"%s","licence_checked":false}' % (good["mark"], "9" * 5000),
                   '{"version":1,"mark":"%s","engine":null,"reference":["Form 12"],"licence_checked":false}' % good["mark"],
                   "{", "", "null", '"x"', "é", "[" * 5000 + "]" * 5000]
        for raw in hostile:
            r = self.prog.post("/confirm", raw=raw.encode("utf-8", "surrogatepass") if isinstance(raw, str) else raw)
            self.assertIn(r.status, (400, 409, 412, 413), (raw[:60], r.status, r.body[:200]))
            body = r.json()
            if "code" in body:
                self.assertEqual(CF.check_refusal(r.status, body), [], raw[:60])
            else:                                                              # (refused by the server before the route: its own sentence, still plain)
                self.assertTrue(isinstance(body.get("error"), str) and " " in body["error"] and "Traceback" not in body["error"], (raw[:60], body))
        for tail in POST_TAILS:
            r = self.prog.post(tail, raw=b'{"revision": 1e400, "confirm": [1]}')
            self.assertIn(r.status, (400, 409, 412), (tail, r.status))
        self.assertEqual(self.prog.status()["state"], "needs_confirmation")

    def test_every_write_route_reads_its_body_first_and_checks_the_origin_and_the_type(self):
        for tail in POST_TAILS:
            send = lambda method, rel, body, headers, tail=tail: self.prog.call(method, rel, body=body, headers=headers)      # noqa: E731
            self.assertEqual(contract.check_write_route_guarded(send, self.prog.rel(tail), self.prog.origin), [], tail)
            r = self.prog.post(tail, headers={"Content-Type": "text/plain"})
            self.assertEqual(r.status, 415, tail)
            r = self.prog.post(tail, headers={"Origin": "http://evil.example"})
            self.assertEqual(r.status, 403, tail)                              # the server's own rule for a foreign page (the one deliberate 403)
        self.assertEqual(saved_files(self.world), [], "a refused request writes nothing")

    def test_revision_of_the_saved_data_is_checked_and_a_stale_one_is_a_conflict(self):
        self.assertEqual(self.prog.confirm().status, 200)
        rev = self.prog.status()["revision"]
        self.refused(self.prog.post("/forget", {"revision": rev + 5}), 409, "revision_changed")
        self.refused(self.prog.post("/attach", {"revision": rev + 5}), 409, "revision_changed")
        self.refused(self.prog.post("/start", {"revision": "x"}), 400, "request_invalid")
        self.assertEqual(self.prog.status()["revision"], rev)
        good = self.prog.confirm_body()
        self.refused(self.prog.post("/confirm", {**good, "revision": rev + 5}), 409, "revision_changed")
        self.assertEqual(self.prog.post("/confirm", {**good, "revision": rev}).status, 200)

    # ---- the numbers
    def test_a_confirmed_table_becomes_lines_that_stay_out_of_every_other_answer(self):
        prog, rid = self.prog, self.rid
        before = prog.other_exports()
        notes_before = prog.session_notes()
        end = prog.run_to_end()
        self.assertEqual((end["state"], end["code"]), ("done", None), end)
        doc = prog.status()
        self.assertEqual(CF.check_status(doc, state="done"), [])
        self.assertTrue(doc["result"]["attached"] and doc["result"]["source"] == "table" and doc["result"]["stamp"] is None)
        self.assertEqual([s["id"] for s in doc["result"]["series"]], ["face_au01_r_est", "face_au12_r_est", "face_au12_c_est", "face_usable_est"])
        self.assertEqual(prog.face_tracks(), ["face_au01_r_est", "face_au12_c_est", "face_au12_r_est", "face_usable_est"])
        self.assertEqual(prog.other_exports(), before, "table.csv, segments.csv, the metrics and the comparison are the same bytes with the face lines in the session")
        for name, body in prog.other_exports().items():
            self.assertNotIn(b"face", body.lower() if name != "metrics" else body.lower().replace(b"face_camera", b""), name)
        self.assertNotIn("face_au", json.dumps(json.loads(before["metrics"])))
        described = prog.api(f"api/rec/{rid}/session").json()
        face_rows = [t for t in described["tracks"] if t["id"].startswith("face_")]
        self.assertEqual((len(face_rows), {t["group"] for t in face_rows}, all(t.get("restricted") is True for t in face_rows)), (4, {"Face camera (estimated)"}, True))
        self.assertFalse(any("restricted" in t for t in described["tracks"] if not t["id"].startswith("face_")), "no other line is restricted")
        sources = {s["source"]: s for s in prog.alignment()["sources"]}
        self.assertIn("face camera", sources)
        self.assertEqual((sources["face camera"]["tracks"], sources["face camera"]["label"] if "label" in sources["face camera"] else None), (4, "Face camera (estimated)"))
        notes = prog.session_notes()
        self.assertEqual(len(notes), len(notes_before) + 1)
        self.assertTrue(any("Face analysis" in n for n in notes) and not any("Face analysis" in n for n in notes_before))
        # the numbers that came out are the numbers of the table: the download holds exactly them, the same hand-checked numbers as the status says
        csv_reply = prog.face_csv()
        self.assertEqual(csv_reply.status, 200)
        self.assertEqual(CF.check_csv_response(csv_reply.headers, csv_reply.body, rows=doc["result"]["steps"]), [])
        table = rows_of(csv_reply.body)
        self.assertTrue(all(r[-2] == face_io.IMPORT_STAMP and r[-1] == face.ESTIMATE_SENTENCE for r in table[1:]), "the program and the note are on every row")
        series = series_of(csv_reply.body)
        for s in doc["result"]["series"]:
            got = [v for v in series[s["id"]] if v == v]
            self.assertEqual((len(got), min(got), max(got)), (s["n_numbers"], s["min"], s["max"]))
            self.assertAlmostEqual(sum(got) / len(got), s["mean"], places=2)
        self.assertEqual(self.prog.leaks(self.secrets), [])
        self.assertNotIn(O.CANARY_NUMBER.encode(), csv_reply.body)
        self.assert_notes_clean(self.world)
        # and one more time through the numbers of the saved result: a second attach changes nothing
        self.assertEqual(prog.post("/attach").status, 200)
        self.assertEqual(prog.face_tracks(), ["face_au01_r_est", "face_au12_c_est", "face_au12_r_est", "face_usable_est"])
        self.assertEqual(len([n for n in prog.session_notes() if "Face analysis" in n]), 1)

    def test_a_shift_that_was_saved_is_applied_again_when_the_lines_come_back(self):
        prog = self.prog
        self.assertEqual(prog.run_to_end()["state"], "done")
        plain = series_of(prog.face_csv().body)
        times_plain = [float(r[0]) for r in rows_of(prog.face_csv().body)[1:]]
        tracks_plain = prog.tracks()["face_au01_r_est"]["t_ms"]
        doc = prog.put_alignment({"face camera": 1.5})
        self.assertEqual(doc["offsets_s"]["face camera"], 1.5)
        shifted = [float(r[0]) for r in rows_of(prog.face_csv().body)[1:]]
        self.assertEqual([round(b - a, 3) for a, b in zip(times_plain, shifted)], [1500.0] * len(times_plain), "the download follows the shift of the Alignment tab")
        moved = prog.tracks()["face_au01_r_est"]["t_ms"]
        self.assertEqual([round(b - a, 3) for a, b in zip(tracks_plain, moved)], [1500.0] * len(moved))
        self.assertTrue(same(series_of(prog.face_csv().body)["face_au01_r_est"], plain["face_au01_r_est"]))
        # everything of the face camera is taken away: the shift is not shown (no such source), but it stays in the saved shifts
        self.assertEqual(prog.post("/forget").status, 200)
        self.assertEqual(prog.face_tracks(), [])
        self.assertNotIn("face camera", prog.alignment()["offsets_s"])
        self.assertNotIn("face camera", [s["source"] for s in prog.alignment()["sources"]])
        # the lines come back: the saved shift is applied before the page sees them
        self.assertEqual(prog.run_to_end()["state"], "done")
        back = prog.tracks()["face_au01_r_est"]["t_ms"]                         # (before the Alignment tab is asked: its GET takes over the saved shifts too)
        self.assertEqual([round(b - a, 3) for a, b in zip(tracks_plain, back)], [1500.0] * len(back))
        self.assertEqual([round(float(r[0]) - a, 3) for a, r in zip(times_plain, rows_of(prog.face_csv().body)[1:])], [1500.0] * len(times_plain))
        self.assertEqual(prog.alignment()["offsets_s"].get("face camera"), 1.5)
        prog.put_alignment({"face camera": 0.0})

    SIGNAL_CLASSES = ("constant", "ramp", "spikes", "dropout", "all_nan", "one_row", "duplicates", "gappy", "vfr", "low_conf", "late", "garbage")
    REFUSED_CODES = ("time_constant", "no_rows", "no_columns", "no_header", "csv_unreadable")

    def test_seeded_signal_classes_come_out_of_the_server_as_the_independent_oracle_says_or_are_refused_plainly(self):
        prog, w = self.prog, self.world
        scales = [(0, 5), (0, 5), (0, 1)]
        done = refused = 0
        for kind in self.SIGNAL_CLASSES:
            for seed in (11, 12):
                with self.subTest(kind=kind, seed=seed):
                    rows = O.signal_rows(kind, seed, 50, n_r=2, n_c=1)
                    w.put(W.CANARY_STEM + ".csv", O.openface_csv(rows, (1, 12), (12,)))
                    prog.post("/forget")
                    end = prog.run_to_end()
                    if end["state"] == "failed":
                        refused += 1
                        self.assertIn(end["code"], self.REFUSED_CODES, end)
                        self.assertEqual(CF.check_progress(end), [])
                        self.assertEqual((prog.status()["result"], prog.face_tracks()), (None, []))
                        continue
                    done += 1
                    self.assertEqual(end["state"], "done", end)
                    first, bins = O.oracle_bins(O.lines_for_oracle(rows, [(0, 5), (0, 5)], 2), scales)
                    steps, cols, share = O.expected_series(first, bins, 3)
                    reply = prog.face_csv()
                    got = series_of(reply.body)
                    self.assertEqual(CF.check_csv_response(reply.headers, reply.body, rows=len(steps)), [], reply.body[:300])
                    for key, expected in (("face_au01_r_est", cols[0]), ("face_au12_r_est", cols[1]), ("face_au12_c_est", cols[2]), ("face_usable_est", share)):
                        self.assertTrue(O.same_numbers(got[key], expected, tol=0.0005), (key, got[key][:6], expected[:6]))
                    self.assertEqual([round(float(r[0]) / 200) for r in rows_of(reply.body)[1:]], steps, "the times are the starts of the 200 ms steps")
                    doc = prog.status()
                    self.assertEqual(CF.check_status(doc, state="done"), [], kind)
        self.assertGreater(done, 12)
        stuck = O.signal_rows("constant", 5, 10, n_r=2, n_c=1)                      # a table whose times never advance cannot be placed on a time line: a plain refusal, nothing kept
        for row in stuck:
            row["t"] = "1.000"
        w.put(W.CANARY_STEM + ".csv", O.openface_csv(stuck, (1, 12), (12,)))
        prog.post("/forget")
        end = prog.run_to_end()
        self.assertEqual((end["state"], end["code"]), ("failed", "time_constant"), end)
        self.assertEqual((prog.status()["result"], prog.face_tracks(), prog.face_csv().status), (None, [], 409))

    def test_forget_removes_the_files_the_lines_the_note_and_the_confirmation_and_is_idempotent(self):
        prog = self.prog
        before_notes = prog.session_notes()
        self.assertEqual(prog.run_to_end()["state"], "done")
        names = saved_files(self.world)
        self.assertEqual(len([n for n in names if face_io.RESULT_NAME_RE.fullmatch(n)]), 1)
        self.assertEqual(len(names), 2, names)
        r = prog.post("/forget")
        self.assertEqual(r.status, 200)
        doc = r.json()
        self.assertEqual((doc["state"], doc["result"], doc["confirmation"]["given"]), ("needs_confirmation", None, False))
        self.assertEqual((saved_files(self.world), prog.face_tracks(), prog.session_notes()), ([], [], before_notes))
        self.assertEqual(prog.post("/forget").status, 200)
        self.assertEqual(prog.post("/revoke").status, 200)
        for r in (prog.post("/start"), prog.post("/attach"), prog.face_csv()):
            self.assertEqual(r.status, 412)
        self.assertEqual(prog.leaks(self.secrets), [])

    def test_a_saved_result_that_cannot_be_read_is_set_aside_and_nothing_of_it_keeps_being_served(self):
        prog = self.prog
        self.assertEqual(prog.run_to_end()["state"], "done")
        self.assertEqual(len(prog.face_tracks()), 4)
        result_file = next(p for p in Path(self.world.notes).glob("face_*.json") if face_io.RESULT_NAME_RE.fullmatch(p.name))
        result_file.write_bytes(b'{"version": 1, "n": 5, "series": [NaN')                       # a file that was cut off
        doc = prog.status()
        self.assertEqual((doc["result"], (doc["notice"] or {}).get("code")), (None, "result_invalid"), doc["text"])
        self.assertEqual(CF.check_status(doc), [])
        self.assertTrue(doc["can"]["start"] and doc["can"]["forget"] and not doc["can"]["attach"] and not doc["can"]["download"], "a way forward: read the file again")
        self.assertEqual(prog.face_tracks(), [], "numbers that the program can no longer read are not served either")
        self.assertTrue(list(Path(self.world.notes).glob("face_*.bad")), "the damaged file is kept aside, not deleted")
        self.assert_notes_clean(self.world)
        self.assertEqual(prog.face_csv().status, 409)
        self.assertEqual(prog.run_to_end()["state"], "done", "reading the file again works")
        self.assertEqual(len(prog.face_tracks()), 4)
        self.assertEqual(prog.post("/forget").status, 200)
        self.assertEqual(saved_files(self.world), [], "forget removes the set-aside file too")

    def test_revoke_does_the_same_as_forget(self):
        prog = self.prog
        self.assertEqual(prog.run_to_end()["state"], "done")
        self.assertEqual(prog.post("/revoke").status, 200)
        self.assertEqual((saved_files(self.world), prog.face_tracks(), prog.status()["state"]), ([], [], "needs_confirmation"))
        self.assertEqual(prog.face_csv().status, 412)

    # ---- the file changes
    def swap_and_look(self, how):
        prog = self.prog
        self.assertEqual(prog.run_to_end()["state"], "done")
        self.assertEqual(len(prog.face_tracks()), 4)
        path = self.world.first()
        st = path.stat()
        how(path, st)
        doc = prog.status()                                                      # noticed on contact
        self.assertEqual(doc["state"], "needs_confirmation", doc["text"])
        self.assertEqual((doc["result"], doc["confirmation"]["given"], (doc["notice"] or {}).get("code")), (None, False, "file_changed"))
        self.assertEqual(CF.check_status(doc, state="needs_confirmation"), [])
        self.assertEqual(prog.face_tracks(), [], "nothing keeps being served")
        self.assertNotIn("face camera", [s["source"] for s in prog.alignment()["sources"]])
        self.assertEqual(saved_files(self.world), [], "the record and the numbers are deleted")
        self.refused(prog.post("/start"), 412, "not_confirmed")
        self.refused(prog.post("/attach"), 412, "not_confirmed")
        self.assertEqual(prog.face_csv().status, 412)
        # a new confirmation of the file as it is now is needed, and then it works
        self.assertEqual(prog.run_to_end()["state"], "done")

    def test_a_file_that_is_longer_voids_the_confirmation(self):
        self.swap_and_look(lambda path, st: path.write_bytes(path.read_bytes() + b"\r\n" + b"x"))

    def test_a_file_with_only_another_time_voids_the_confirmation(self):
        self.swap_and_look(lambda path, st: os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000)))

    def test_a_changed_byte_in_a_sampled_block_voids_it_although_size_and_time_are_the_same(self):
        def flip(path, st):
            data = bytearray(path.read_bytes())
            at = data.index(O.CANARY_NUMBER.encode()) + len(O.CANARY_NUMBER) - 1             # the last digit of a number in a column that is never read: still a table, one byte in the first block
            self.assertLess(at, face.BLOCK_BYTES)
            data[at] = ord("6")
            path.write_bytes(bytes(data))
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
            self.assertEqual((path.stat().st_size, path.stat().st_mtime_ns), (st.st_size, st.st_mtime_ns))
        self.swap_and_look(flip)

    # ---- the scene video
    def test_a_copy_of_the_scene_video_or_a_zip_file_is_refused_at_the_listing_the_confirmation_and_the_start(self):
        prog, w, other = self.prog, self.world, self.other
        scene = w.scene_video()
        zip_bytes = (w.rec / "export.zip").read_bytes()
        os.replace(w.first(), w.rec / "kept.csv.keep")
        try:
            cases = {"CopyOfScene.mp4": (scene, "scene_video"), "ZipCopy.mp4": (zip_bytes, "zip_file"), "Other.csv": (other.scene_video(), "scene_video"),
                     "Archive.zip": (b"PK\x03\x04" + bytes(100), "zip_file"), "ZipAsTable.csv": (zip_bytes, "zip_file")}
            for name, (data, code) in cases.items():
                with self.subTest(name):
                    path = w.put(name, data)
                    later = path.stat().st_mtime_ns + 5_000_000_000
                    os.utime(path, ns=(later, later))                              # another time than the original: a copy is still a copy
                    doc = prog.status()
                    self.assertEqual((doc["state"], (doc["problem"] or {}).get("code"), doc["file"], [f["usable"] for f in doc["files"]]), ("refused", code, None, [False]), doc["text"])
                    self.assertEqual(CF.check_status(doc, state="refused"), [])
                    self.refused(prog.post("/confirm", {"version": doc["confirmation"]["version"], "mark": "0" * 12, "engine": None, "reference": W.REFERENCE, "licence_checked": False}), 409, code)
                    self.refused(prog.post("/start"), 409, code)
                    self.refused(prog.post("/attach"), 409, code)
                    self.assertEqual(prog.face_csv().status, 409)
                    self.assertEqual((saved_files(w), prog.face_tracks()), ([], []))
                    path.unlink()
            symlink = w.face / "SymbolicLinkToTheZip.mp4"
            try:
                os.symlink(w.rec / "export.zip", symlink)                          # (needs a right that a plain Windows user may not have: then this part is not run, the hard link below is)
            except OSError:
                symlink = None
            if symlink is not None:
                doc = prog.status()
                self.assertEqual((doc["state"], (doc["problem"] or {}).get("code")), ("refused", "zip_file"), "a link to the zip file of the library")
                self.refused(prog.post("/start"), 409, "zip_file")
                symlink.unlink()
            elsewhere = self.root / "elsewhere.csv"
            elsewhere.write_bytes(table_files()[W.CANARY_STEM + ".csv"].encode("utf-8"))
            outside = w.face / "LinkToAFileOutside.csv"
            try:
                os.symlink(elsewhere, outside)
            except OSError:
                outside = None
            if outside is not None:
                doc = prog.status()
                self.assertEqual((doc["state"], (doc["problem"] or {}).get("code")), ("refused", "outside_folder"), "a link that leads out of the folder")
                self.refused(prog.post("/start"), 409, "outside_folder")
                outside.unlink()
            if hasattr(os, "link"):
                link = w.face / "HardLinkToTheZip.mp4"
                try:
                    os.link(w.rec / "export.zip", link)
                except OSError:
                    link = None
                if link is not None:
                    doc = prog.status()
                    self.assertEqual((doc["state"], (doc["problem"] or {}).get("code")), ("refused", "zip_file"))
                    self.refused(prog.post("/start"), 409, "zip_file")
                    link.unlink()
        finally:
            os.replace(w.rec / "kept.csv.keep", w.face / (W.CANARY_STEM + ".csv"))
        self.assertEqual(prog.status()["state"], "needs_confirmation", "back to a usable file")
        self.assertEqual(prog.leaks(self.secrets), [])

    def test_a_refused_file_beside_a_usable_one_is_listed_as_not_usable_and_the_usable_one_is_chosen(self):
        prog, w = self.prog, self.world
        w.put("CopyOfScene.mp4", w.scene_video())
        try:
            doc = prog.status()
            self.assertEqual((doc["state"], sorted(f["usable"] for f in doc["files"]), doc["file"]["kind"]), ("needs_confirmation", [False, True], "table"))
            self.assertEqual(prog.run_to_end()["state"], "done")
        finally:
            (w.face / "CopyOfScene.mp4").unlink()

    def test_two_usable_files_are_not_guessed_between(self):
        prog, w = self.prog, self.world
        w.put("Second.csv", W.table_text("ramp", 9, 30))
        try:
            doc = prog.status()
            self.assertEqual((doc["state"], doc["file"]), ("several_files", None))
            self.refused(prog.post("/start"), 409, "several_files")
        finally:
            (w.face / "Second.csv").unlink()

    def test_two_recordings_in_one_folder_cannot_tell_whose_face_file_it_is_and_nothing_is_read(self):
        w = make_world(self.root, "i", table_files(), seed=8)
        second = w.rec / "export_second.zip"
        shutil.copyfile(w.rec / "export.zip", second)                                 # a second library entry in the same folder
        p = Program([w], zips=[w.rec / "export.zip", second])
        try:
            opened = tree_of(w.base)
            for rid in p.rids:
                doc = p.status(rid)
                self.assertEqual((doc["state"], (doc["problem"] or {}).get("code"), doc["files"], doc["file"]), ("several_files", "several_recordings", [], None))
                self.assertEqual(CF.check_status(doc), [])
                self.refused(p.post("/start", rid=rid), 409, "several_recordings")
                self.refused(p.post("/confirm", {"version": doc["confirmation"]["version"], "mark": "0" * 12, "engine": None, "reference": W.REFERENCE, "licence_checked": False}, rid=rid), 409, "several_recordings")
            self.assertEqual(tree_of(w.base), opened, "nothing was read or made")
        finally:
            p.stop()

    def test_an_empty_table_is_a_plain_state_with_a_sentence(self):
        prog, w = self.prog, self.world
        w.put("Empty.csv", b"")
        os.replace(w.first(), w.rec / "kept.csv.keep")
        try:
            doc = prog.status()
            self.assertEqual((doc["state"], (doc["problem"] or {}).get("code"), doc["file"]), ("unreadable", "no_rows", None))
            self.assertEqual(CF.check_status(doc), [])
            self.refused(prog.post("/start"), 400, "no_rows")
        finally:
            (w.face / "Empty.csv").unlink()
            os.replace(w.rec / "kept.csv.keep", w.face / (W.CANARY_STEM + ".csv"))
        self.assertEqual(prog.status()["state"], "needs_confirmation")

    def test_no_face_folder_is_a_calm_state(self):
        w = make_world(self.root, "d", table_files(), seed=4)
        self.assertEqual(w.face.exists(), True)
        shutil.rmtree(w.face)
        p = Program([w])
        try:
            doc = p.status()
            self.assertEqual((doc["state"], doc["file"], doc["files"], CF.check_status(doc, state="no_file")), ("no_file", None, [], []))
            self.refused(p.post("/start"), 409, "no_file")
        finally:
            p.stop()

    @classmethod
    def tearDownClass(cls):
        cls.finish(cls.prog, extra=(O.CANARY_NAME, O.CANARY_GEO_NAME))


# =====================================================================================================================
# a program that the owner installed, started by the real runner (Windows)
# =====================================================================================================================
BADRANGE_SERIES = {
    "face_au01_r_est": [0.5, 3.0, 4.0, 1.0, NAN, 0.5, 2.5, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, 2.5, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, NAN, 0.6, NAN, 1.05, 1.25, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 0.0, 0.0, NAN, 0.5, 0.5, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 0.5, 0.5, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}
STRINGS_SERIES = {
    "face_au01_r_est": [0.5, 2.5, 0.0, NAN, NAN, 0.0, 2.5, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, NAN, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, 0.5, NAN, NAN, 1.0, 1.25, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 1.0, NAN, NAN, 0.0, 0.5, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}
DECREASING_SERIES = {
    "face_au01_r_est": [0.5, 2.5, 4.0, 1.0, NAN, 0.5, 3.0, 2.0, 1.5, 3.5],
    "face_au06_r_est": [2.5, 2.5, 2.5, 2.5, NAN, 2.5, 2.5, 2.5, 2.5, 2.5],
    "face_au12_r_est": [0.05, 0.25, 0.4, 0.6, NAN, 1.05, 1.3, 1.45, 1.65, 1.85],
    "face_au12_c_est": [0.5, 0.5, 0.0, 0.0, NAN, 0.5, 1.0, 0.5, 0.5, 0.5],
    "face_usable_est": [1.0, 1.0, 1.0, 0.5, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}
# mode -> (extra arguments, the numbers that survive) / (extra arguments, the code that the page is told)
SURVIVORS = {"ok": ((), OK_SERIES), "grandchild": ((), OK_SERIES), "slow": ((), OK_SERIES), "leak": ((), OK_SERIES), "badrange": ((), BADRANGE_SERIES), "decreasing": ((), DECREASING_SERIES),
             "strings": ((), STRINGS_SERIES)}
FAILURES = {"crash": ((), "no_done"), "garbage": ((), "too_many_invalid_lines"), "empty": ((), "no_header"), "huge": ((), "line_too_long"), "error": ((), "engine_error"),
            "hang": ((), "no_done"), "exit4": (("--exit-code", "4"), "engine_error")}


@unittest.skipUnless(WINDOWS, "the runner of programs is a Windows runner")
class Engines(Base):
    @classmethod
    def setUpClass(cls):
        cls.make_tmp()
        cls.world = make_world(cls.root, "e", {"CanaryFaceVideo.mp4": video_bytes(21)}, seed=5)
        cls.second = make_world(cls.root, "g", table_files(W.table_text("ramp", 8, 30)), seed=6)
        cls.engine_dir = cls.world.home / face_io.ENGINES_FOLDER / W.CANARY_ENGINE
        cls.video = cls.world.face / "CanaryFaceVideo.mp4"
        cls.original = (cls.video.read_bytes(), cls.video.stat().st_mtime_ns)
        cls.profile = cls.root / "ProfileCanaryZq"                                # (the home of the user is above nothing else of the test: only a list of personal folders can hide it)
        cls.profile.mkdir()
        cls.prog = Program([cls.world, cls.second], extra_env={"USERPROFILE": str(cls.profile)})
        cls.addClassCleanup(cls.prog.stop)
        cls.secrets += [*cls.prog.rids, *cls.world.info["secrets"], *cls.second.info["secrets"], str(cls.profile), "ProfileCanaryZq", "CanaryFaceVideo", "fake_face_engine"]
        cls.procs = {}
        cls.addClassCleanup(cls.close_procs)

    @classmethod
    def close_procs(cls):
        for proc in cls.procs.values():
            if proc.handle and not proc.gone():
                proc.kill()
            proc.wait_gone(10)
            proc.close()

    def setUp(self):
        self.prog.post("/forget")
        self.prog.post("/forget", rid=self.prog.rids[1])
        shutil.rmtree(self.engine_dir.parent, ignore_errors=True)
        for path in self.world.face.iterdir():
            if path != self.video:
                path.unlink()
        self.video.write_bytes(self.original[0])
        os.utime(self.video, ns=(self.original[1], self.original[1]))
        self.addCleanup(self.prog.post, "/forget")

    # ---- the programs
    def set_engine(self, mode="ok", *extra, idle_s=30.0, timeout_s=120.0, licence_class="permissive", name="Made-up program", folder=None, manifest=None) -> Path:
        folder = Path(folder) if folder is not None else self.engine_dir
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FAKE, folder / "fake_face_engine.py")
        if manifest is None:
            command = ["{python}", "-I", "-B", "-X", "utf8", "fake_face_engine.py", mode, "--report", "report.json", *extra, "{video}"]
            manifest = W.program_text(name=name, licence_class=licence_class, command=command, idle_s=idle_s, timeout_s=timeout_s)
        (folder / "engine.json").write_text(manifest if isinstance(manifest, str) else json.dumps(manifest), encoding="utf-8")
        with contextlib.suppress(OSError):
            (folder / "report.json").unlink()
        return folder

    def engine_row(self, doc=None, name="Made-up program"):
        doc = doc or self.prog.status()
        return next(e for e in doc["engines"] if e["name"] == name)

    def report(self, limit=LIMIT_S) -> dict:
        path = self.engine_dir / "report.json"

        def read():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
        data = wait_for(read, "the report of the program", limit)
        for pid in (data["pid"], data["grandchild"]):
            if pid and pid not in self.procs:
                try:
                    self.procs[pid] = Proc(pid)
                except AssertionError:
                    pass                                                       # (it is gone already: there is nothing to wait for)
        return data

    def assert_gone(self, data):
        for pid in (data["pid"], data["grandchild"]):
            if pid and pid in self.procs:
                self.assertTrue(self.procs[pid].wait_gone(), f"process {pid} is still alive")

    def confirm_engine(self, **kw) -> Reply:
        doc = self.prog.status()
        return self.prog.post("/confirm", self.prog.confirm_body(doc, engine=self.engine_row(doc)["id"], **kw))

    def start_engine(self, mode, *extra, **kw) -> Reply:
        self.set_engine(mode, *extra, **kw)
        r = self.confirm_engine()
        self.assertEqual(r.status, 200, r.body[:300])
        r = self.prog.post("/start")
        self.assertIn(r.status, (200, 202), r.body[:300])
        return r

    def finished(self, mode, *extra, **kw) -> dict:
        self.start_engine(mode, *extra, **kw)
        return self.prog.wait_job()

    def nothing_kept(self):
        prog = self.prog
        doc = prog.status()
        self.assertEqual(CF.check_status(doc), [], doc["state"])
        self.assertEqual((doc["result"], prog.face_tracks()), (None, []))
        self.assertEqual([n for n in saved_files(self.world) if face_io.RESULT_NAME_RE.fullmatch(n)], [], "no result file")
        self.assertEqual(scratch_folders(self.world), [], "the scratch folder of the job is gone")
        self.assertEqual(prog.face_csv().status in (409, 412), True)
        self.assertEqual(prog.post("/attach").status in (409, 412), True)
        self.assertNotIn("face camera", [x["source"] for x in prog.alignment()["sources"]])
        self.assertFalse(any("Face analysis" in n for n in prog.session_notes()))
        self.assert_notes_clean(self.world, need=False)
        return doc

    # ---- listing and refusing
    def test_what_a_program_may_be_is_listed_and_the_rest_says_why_not_and_is_never_started(self):
        self.set_engine("ok")
        base = self.engine_dir.parent
        good = {"protocol": 1, "name": "Another program", "version": "1", "licence": "made up", "licence_class": "permissive", "command": ["{python}", "fake_face_engine.py", "ok", "{video}"], "idle_s": 30, "timeout_s": 120}
        broken = {"no_licence": {**good, "name": "Without licence", "licence": ""}, "bat": {**good, "name": "A batch file", "command": ["run.bat", "{video}"]},
                  "partial": {**good, "name": "Partial placeholder", "command": ["{python}", "fake_face_engine.py", "--video={video}"]},
                  "markup": {**good, "name": "<img src=x onerror=alert(1)>", "version": "<b>1</b>"}}
        for folder, manifest in broken.items():
            self.set_engine(folder=base / folder, manifest=manifest)
        self.set_engine(folder=base / "garbage", manifest="{not json")
        doc = self.prog.status()
        self.assertEqual(CF.check_status(doc), [])
        by = {e["name"]: e for e in doc["engines"]}
        self.assertTrue(by["Made-up program"]["usable"] and by["Made-up program"]["declared"] == "declared by whoever set it up")
        for name in ("Without licence", "A batch file", "Partial placeholder"):
            self.assertFalse(by[name]["usable"], name)
            self.assertTrue(by[name]["why_not"] and by[name]["mark"] is None, name)
        self.assertEqual(by["A program that cannot be used"]["usable"], False)
        self.assertIn("<img src=x onerror=alert(1)>", by, "a hostile name is data in the answer, a page shows it as text")
        self.assertNotIn(W.CANARY_ENGINE, json.dumps(doc), "the name of the folder of a program is not sent")
        good_body = self.prog.confirm_body(doc, engine=by["Made-up program"]["id"])
        for name in ("Without licence", "A batch file", "Partial placeholder", "A program that cannot be used"):
            self.refused(self.prog.post("/confirm", {**good_body, "engine": by[name]["id"]}), 409, "engine_unusable")
        self.refused(self.prog.post("/confirm", {**good_body, "engine": "deadbeef"}), 409, "engine_unknown")
        self.refused(self.prog.post("/confirm", {**good_body, "engine": None}), 400, "engine_required")
        self.refused(self.prog.post("/start"), 412, "not_confirmed")
        self.assertFalse((self.engine_dir / "report.json").exists(), "no program was started")
        self.assertEqual(self.prog.leaks(self.secrets), [])

    def test_a_program_of_another_licence_class_needs_the_licence_box(self):
        self.set_engine("ok", licence_class="research-only")
        self.refused(self.confirm_engine(licence_checked=False), 412, "licence_unchecked")
        r = self.confirm_engine(licence_checked=True)
        self.assertEqual(r.status, 200)
        self.assertIn(self.prog.post("/start").status, (200, 202))
        end = self.prog.wait_job()
        self.assertEqual(end["state"], "done", end)
        result = self.prog.status()["result"]
        self.assertEqual(CF.check_result(result), [])
        self.assertIn("declared by whoever set it up", result["stamp"])
        self.assertIn("research-only", result["stamp"])

    def test_start_without_a_confirmation_refuses_and_starts_nothing(self):
        self.set_engine("ok")
        self.refused(self.prog.post("/start"), 412, "not_confirmed")
        self.assertFalse((self.engine_dir / "report.json").exists())
        doc = self.prog.status()
        self.assertEqual((doc["state"], doc["file"]["kind"], doc["file"]["mark"]), ("needs_confirmation", "video", None))

    # ---- all the modes
    def test_the_modes_that_survive_keep_only_numbers_and_the_environment_of_the_program_is_an_allowlist(self):
        for mode, (extra, expected) in SURVIVORS.items():
            with self.subTest(mode):
                self.prog.post("/forget")
                end = self.finished(mode, *extra)
                self.assertEqual((end["state"], end["code"]), ("done", None), end)
                self.assertEqual(CF.check_progress(end), [])
                doc = self.prog.status()
                self.assertEqual(CF.check_status(doc, state="done"), [])
                self.assertEqual(doc["result"]["source"], "program")
                self.assertTrue(doc["result"]["stamp"].startswith("Made by the program") and "declared by whoever set it up" in doc["result"]["stamp"])
                self.assertEqual(self.prog.face_tracks(), sorted(expected))
                reply = self.prog.face_csv()
                self.assertEqual(CF.check_csv_response(reply.headers, reply.body, rows=10), [])
                got = series_of(reply.body)
                for key, wanted in expected.items():
                    self.assertTrue(same(got[key], wanted), (mode, key, got[key]))
                for canary in ENGINE_CANARIES:
                    self.assertNotIn(canary.encode(), reply.body, canary)
                self.assertTrue(all(r[-2] == doc["result"]["stamp"] for r in rows_of(reply.body)[1:]), "the program is named on every row")
                self.assert_notes_clean(self.world)
                data = self.report()
                self.assert_gone(data)
                self.assertEqual(scratch_folders(self.world), [])
                if mode == "grandchild":
                    self.assertTrue(data["grandchild"], "the program did make a grandchild (and it is gone)")
        self.assertEqual(self.prog.leaks(self.secrets + ENGINE_CANARIES), [])

    def test_the_program_gets_an_allowlist_environment_its_own_folder_the_face_file_and_nothing_else(self):
        self.world.put("CopyOfTheSceneVideo.mp4", self.world.scene_video())
        end = self.finished("ok")
        self.assertEqual(end["state"], "done", end)
        report = self.report()
        names = set(report["env"])
        allowed = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "CUDA_PATH", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE"}
        self.assertEqual(sorted(n for n in names if n.upper() not in allowed), [], "only names of the allowlist")
        self.assertEqual(sorted(n for n in names if n.upper().startswith(("GAZEWAKE", "PYTHON")) and n.upper() not in ("PYTHONUTF8", "PYTHONDONTWRITEBYTECODE")), [])
        self.assertTrue({"SYSTEMROOT", "PATH"} <= {n.upper() for n in names}, "the program still gets what Windows programs need")
        self.assertEqual(os.path.normcase(os.path.realpath(report["cwd"])), os.path.normcase(os.path.realpath(self.engine_dir)))
        self.assertTrue(report["stdin_empty"] and report["stdin_kind"] == "char", "no input")
        face_path = os.path.normcase(os.path.realpath(self.video))
        self.assertEqual(os.path.normcase(os.path.realpath(report["argv"][-1])), face_path)
        everything = json.dumps(report["argv"]).lower()
        self.assertNotIn("copyofthescenevideo", everything, "the copy of the scene video is never named to the program")
        self.assertNotIn("export.zip", everything)
        temp = os.path.normcase(report["env_values"]["TEMP"])
        self.assertEqual(os.path.dirname(temp), os.path.normcase(str(Path(self.world.notes) / face_io.TEMP_FOLDER)), "the program's temporary place is a scratch folder under the notes folder")
        self.assertEqual(report["env_values"]["TMP"], report["env_values"]["TEMP"])
        self.assert_gone(report)
        doc = self.prog.status()
        self.assertEqual(sorted(f["usable"] for f in doc["files"]), [False, True], "the copy is listed as a file that cannot be used")

    def test_the_modes_that_fail_keep_nothing_and_say_why_in_a_plain_sentence(self):
        for mode, (extra, code) in FAILURES.items():
            with self.subTest(mode):
                self.prog.post("/forget")
                real_mode = "ok" if mode == "exit4" else mode
                end = self.finished(real_mode, *extra, idle_s=3.0) if mode == "hang" else self.finished(real_mode, *extra)
                self.assertEqual((end["state"], end["code"]), ("failed", code), end)
                self.assertEqual(CF.check_progress(end), [])
                self.assertEqual(end["text"], face_io.sentence_of(code))
                doc = self.nothing_kept()
                self.assertEqual((doc["state"], doc["outcome"]["code"], doc["outcome"]["text"], doc["text"]), ("failed", code, face_io.sentence_of(code), face_io.sentence_of(code)))
                self.assertTrue(doc["can"]["start"] and doc["can"]["forget"] and not doc["can"]["attach"], "a way forward: the reading can be tried again")
                self.assertEqual(self.prog.face_csv().json()["code"], "no_result")
                if mode == "hang":                                                   # (a program that was slow to start may have been stopped before it wrote its report: the outcome is the same)
                    path = self.engine_dir / "report.json"
                    if path.exists():
                        self.assert_gone(self.report())
                else:
                    self.assert_gone(self.report())
                if mode != "error":
                    self.assertIsNone(doc["outcome"]["says"])
        self.assertEqual(self.prog.leaks(self.secrets + ENGINE_CANARIES), [])

    def test_the_words_of_a_program_are_cut_prefixed_plain_and_hide_every_place_it_could_name(self):
        profile = str(self.profile)
        for up in (0, 1, 2, 3, 4, 5, 6):
            with self.subTest(up=up):
                self.prog.post("/forget")
                end = self.finished("error", "--msg-len", "200", "--echo-parent", str(up), "--echo-env", "USERPROFILE")
                says = end["says"]
                self.assertEqual((end["state"], end["code"]), ("failed", "engine_error"))
                self.assertTrue(says.startswith("The program says: ") and len(says) <= len("The program says: ") + 200 and "\n" not in says and "\x07" not in says, says)
                self.assertIn("(hidden)", says)
                for secret in (str(self.world.base), self.world.base.name, str(self.world.rec), str(self.world.face), str(self.video), "CanaryFaceVideo", self.root.name, W.CANARY_ENGINE, profile, str(self.engine_dir)):
                    if secret:
                        self.assertNotIn(secret.lower(), says.lower(), secret)
                self.assertEqual(CF.check_no_leaks([says], []), [], "no path-like text")
                doc = self.nothing_kept()
                self.assertEqual(doc["outcome"]["says"], says)
        self.assertEqual(self.prog.leaks(self.secrets), [])

    # ---- the confirmation is bound to the file and to the program
    def void_check(self, change, code):
        prog = self.prog
        self.set_engine("ok")
        self.assertEqual(self.confirm_engine().status, 200)
        self.assertEqual(prog.status()["state"], "ready")
        change()
        self.refused(prog.post("/start"), 409, code)
        self.assertFalse((self.engine_dir / "report.json").exists(), "nothing was started")
        doc = prog.status()
        self.assertEqual((doc["state"], doc["confirmation"]["given"], (doc["notice"] or {}).get("code")), ("needs_confirmation", False, code))
        self.assertEqual(CF.check_status(doc, state="needs_confirmation"), [])
        self.assertEqual(saved_files(self.world), [], "the record is deleted")
        self.assertEqual(prog.face_tracks(), [])
        self.refused(prog.post("/start"), 412, "not_confirmed")
        r = self.confirm_engine()                                                # a new confirmation of what is there now, and the reading works
        self.assertEqual(r.status, 200, r.body[:200])
        self.assertIn(prog.post("/start").status, (200, 202))
        self.assertEqual(prog.wait_job()["state"], "done")

    def test_a_changed_description_of_the_program_voids_the_confirmation(self):
        def change():
            m = json.loads((self.engine_dir / "engine.json").read_text(encoding="utf-8"))
            m["version"] = "0.2"
            (self.engine_dir / "engine.json").write_text(json.dumps(m), encoding="utf-8")
        self.void_check(change, "engine_changed")

    def test_a_longer_file_of_the_program_voids_the_confirmation(self):
        def change():
            with open(self.engine_dir / "fake_face_engine.py", "ab") as f:
                f.write(b"\n# one more line\n")
        self.void_check(change, "engine_changed")

    def test_a_file_of_the_program_with_only_another_time_voids_the_confirmation(self):
        def change():
            path = self.engine_dir / "fake_face_engine.py"
            st = path.stat()
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 9_000_000_000))
        self.void_check(change, "engine_changed")

    def test_a_swapped_face_file_between_the_confirmation_and_the_start_voids_it(self):
        def change():
            self.video.write_bytes(video_bytes(22))
        self.void_check(change, "file_changed")

    def test_a_confirmation_for_one_program_does_not_hold_for_another_or_for_one_that_is_gone(self):
        self.set_engine("ok")
        other = self.set_engine("ok", folder=self.engine_dir.parent / "second", name="Second program")
        doc = self.prog.status()
        first, second = self.engine_row(doc), self.engine_row(doc, "Second program")
        self.assertNotEqual((first["id"], first["mark"]), (second["id"], second["mark"]))
        self.refused(self.prog.post("/confirm", {**self.prog.confirm_body(doc, engine=first["id"]), "engine": second["id"]}), 409, "file_changed")
        self.assertEqual(self.prog.post("/confirm", self.prog.confirm_body(doc, engine=second["id"])).status, 200)
        shutil.rmtree(other)                                                     # the program that was confirmed is gone
        r = self.prog.post("/start")
        self.assertIn(r.status, (409, 412), r.body[:200])
        self.assertEqual(CF.check_refusal(r.status, r.json()), [])
        self.assertEqual(self.prog.status()["state"], "needs_confirmation")

    def test_a_copy_of_the_scene_video_beside_the_face_file_is_refused_and_the_program_is_given_only_the_face_file(self):
        self.world.put("CopyOfTheSceneVideo.mp4", self.world.scene_video())
        self.world.put("ZipCopy.mp4", (self.world.rec / "export.zip").read_bytes())
        self.world.put("Archive.zip", b"PK\x03\x04" + bytes(80))
        doc = self.prog.status()
        self.assertEqual(sorted(f["usable"] for f in doc["files"]), [False, False, False, True])
        end = self.finished("ok")
        self.assertEqual(end["state"], "done", end)
        report = self.report()
        self.assertEqual(os.path.basename(report["argv"][-1]), "CanaryFaceVideo.mp4")
        self.assertEqual([a for a in report["argv"] if a.lower().endswith((".mp4", ".zip"))], [report["argv"][-1]])
        self.assert_gone(report)
        os.replace(self.video, self.video.with_suffix(".keep"))                  # the copy alone: nothing can be confirmed, nothing is started
        (self.world.face / "ZipCopy.mp4").unlink()
        (self.world.face / "Archive.zip").unlink()
        try:
            self.prog.post("/forget")
            self.set_engine("ok")
            doc = self.prog.status()
            self.assertEqual((doc["state"], (doc["problem"] or {}).get("code"), doc["file"]), ("refused", "scene_video", None))
            self.refused(self.prog.post("/start"), 409, "scene_video")
            body = {"version": doc["confirmation"]["version"], "mark": "0" * 12, "engine": self.engine_row(doc)["id"], "reference": W.REFERENCE, "licence_checked": False}
            self.refused(self.prog.post("/confirm", body), 409, "scene_video")
            self.assertFalse((self.engine_dir / "report.json").exists())
        finally:
            os.replace(self.video.with_suffix(".keep"), self.video)

    # ---- stopping
    def running(self, *extra, **kw) -> dict:
        self.start_engine("hang", *extra, idle_s=60.0, timeout_s=600.0, **kw)
        data = self.report()
        wait_for(lambda: self.prog.get("/progress").json()["state"] == "running", "a running job")
        return data

    def test_cancel_stops_the_program_and_what_it_started_and_keeps_nothing(self):
        data = self.running("--grandchild")
        self.assertTrue(data["pid"] and data["grandchild"], data)
        self.assertEqual(len(scratch_folders(self.world)), 1, "the program works in a scratch folder while it runs")
        doc = self.prog.status()
        self.assertEqual((doc["state"], doc["job"]["state"], doc["can"]["cancel"], doc["file"]["kind"]), ("running", "running", True, "video"))
        self.assertEqual(CF.check_status(doc, state="running"), [])
        r = self.prog.post("/cancel")
        self.assertEqual(r.status, 200)
        end = self.prog.wait_job()
        self.assertEqual((end["state"], end["code"]), ("cancelled", "cancelled"), end)
        self.assert_gone(data)
        self.assertIn(data["pid"], self.procs)
        self.assertIn(data["grandchild"], self.procs)
        doc = self.nothing_kept()
        self.assertEqual((doc["state"], doc["outcome"]["state"]), ("cancelled", "cancelled"))
        self.assertTrue(doc["can"]["start"] and doc["can"]["forget"])
        self.assertEqual(self.prog.post("/cancel").status, 200, "nothing to stop is not an error")

    def test_forget_and_revoke_while_a_program_runs_are_safe_and_the_status_offers_a_way_forward(self):
        for how in ("/forget", "/revoke", "/forget"):
            with self.subTest(how):
                data = self.running("--grandchild")
                r = self.prog.post(how)
                self.assertEqual(r.status, 200, r.body[:200])
                doc = r.json()
                self.assertEqual((doc["state"], doc["job"], doc["result"], doc["confirmation"]["given"]), ("needs_confirmation", None, None, False))
                self.assertTrue(doc["can"]["confirm"], "a way forward")
                self.assert_gone(data)
                self.assertEqual(self.prog.get("/progress").json()["state"], "none", "no outcome is recorded for a confirmation that was withdrawn")
                self.assertEqual(saved_files(self.world), [])
                self.nothing_kept()
                self.assertEqual(self.prog.status()["state"], "needs_confirmation")
        end = self.finished("ok")                                                # and the program can work again
        self.assertEqual(end["state"], "done", end)

    def test_one_reading_at_a_time(self):
        prog = self.prog
        data = self.running()
        other = prog.rids[1]
        self.assertEqual(prog.confirm(other).status, 200, "a confirmation of another recording is not a reading")
        self.refused(prog.post("/start", rid=other), 409, "busy")
        self.refused(prog.post("/start"), 409, "busy")
        self.refused(prog.post("/confirm", {"version": prog.status()["confirmation"]["version"], "mark": "0" * 12, "engine": None, "reference": W.REFERENCE, "licence_checked": False}), 409, "job_running")
        self.refused(prog.post("/attach"), 409, "job_running")
        self.assertEqual(prog.face_csv().status, 409)
        self.assertEqual(prog.status(other)["state"], "ready", "the busy answer did not use the other confirmation up")
        self.assertEqual(prog.post("/cancel").status, 200)
        self.assertEqual(prog.wait_job()["state"], "cancelled")
        self.assert_gone(data)
        self.assertEqual(prog.post("/start", rid=other).status in (200, 202), True, "the place is free again")
        self.assertEqual(prog.wait_job(other)["state"], "done")
        self.assertEqual(len(prog.face_tracks(other)), 4)
        self.assertEqual(prog.face_tracks(), [])

    def test_a_scratch_folder_that_an_earlier_run_left_is_swept_when_the_next_reading_starts(self):
        left = Path(self.world.notes) / face_io.TEMP_FOLDER / "left_by_a_program_that_was_killed"
        left.mkdir(parents=True)
        (left / "x.tmp").write_text("x")
        data = self.running()
        names = scratch_folders(self.world)
        self.assertEqual(len(names), 1, names)
        self.assertNotEqual(names[0], left.name)
        self.assertEqual(self.prog.post("/cancel").status, 200)
        self.assertEqual(self.prog.wait_job()["state"], "cancelled")
        self.assert_gone(data)
        self.assertEqual(scratch_folders(self.world), [])

    def test_the_numbers_of_a_program_are_not_served_after_the_program_changed(self):
        end = self.finished("ok")
        self.assertEqual(end["state"], "done")
        self.assertEqual(len(self.prog.face_tracks()), 5)
        before = self.prog.other_exports()
        with open(self.engine_dir / "fake_face_engine.py", "ab") as f:
            f.write(b"\n# changed after the numbers were made\n")
        self.refused(self.prog.face_csv(), 409, "engine_changed")                # the confirmation no longer applies: the numbers are not handed out any more
        self.assertEqual(self.prog.face_csv().status, 412, "and the next one is told that there is no confirmation")
        self.assertEqual(self.prog.face_tracks(), [], "and nothing keeps being served")
        self.assertEqual(self.prog.other_exports(), before)
        self.assertEqual((self.prog.status()["notice"] or {}).get("code"), "engine_changed")
        self.assertEqual(saved_files(self.world), [])

    @classmethod
    def tearDownClass(cls):
        cls.finish(cls.prog, extra=("fake_face_engine", "ProfileCanaryZq", *ENGINE_CANARIES[:-1]))


class TheSearchesCanFail(unittest.TestCase):
    """The search for what must never show finds what is planted (a search that cannot fail proves nothing)."""

    def test_the_search_of_every_answer_finds_a_name_the_secret_address_and_a_key(self):
        prog = Program.__new__(Program)
        prog.token, prog.keys = "TokenZz9", {"0123456789abcdef", "0123456789abcdef:89abcdef"}
        prog.seen = [("GET", "api/rec/x/session", 200, b'{"notes": ["see CanaryFaceNotes here"]}'), ("GET", "api/rec/x/tracks", 200, b'{"a": 1}'),
                     ("GET", "api/rec/x/alignment", 200, b'{"url": "/t/TokenZz9/x"}'), ("POST", "api/rec/x/face/confirm", 409, b'{"error": "..", "key": "0123456789abcdef:89abcdef"}')]
        found = prog.everywhere([W.CANARY_STEM, W.CANARY_ENGINE])
        self.assertEqual(len(found), 4, found)                                                 # (the key of the gate holds the key of the recording: two finds)
        self.assertTrue(any("session" in f and "CanaryFaceNotes" in f for f in found) and any("TokenZz9" in f for f in found) and any("0123456789abcdef" in f for f in found))
        prog.seen = [("GET", "api/rec/x/session", 200, b'{"notes": []}')]
        self.assertEqual(prog.everywhere([W.CANARY_STEM]), [])

    def test_the_reading_of_the_saved_files_remembers_the_keys_and_sees_every_file_of_the_add_on(self):
        with tempfile.TemporaryDirectory(prefix="gw_face_optin_notes_") as tmp:
            world = type("Wd", (), {"notes": Path(tmp)})()
            (Path(tmp) / "face_0123456789abcdef.json").write_text(json.dumps({"confirmation": {"key": "0123456789abcdef:89abcdef"}, "note": "CanaryFaceNotes"}), encoding="utf-8")
            (Path(tmp) / "face_0123456789abcdef_01234567.json.bad").write_text("a damaged file with CanaryEngineFolderQz in it", encoding="utf-8")
            (Path(tmp) / "annotations_x.json").write_text("not the add-on's: CanaryFaceNotes", encoding="utf-8")
            prog = Program.__new__(Program)
            prog.keys = set()
            text = prog.notes_text(world)
            self.assertIn("CanaryFaceNotes", text)
            self.assertIn("CanaryEngineFolderQz", text, "a set-aside file is read too")
            self.assertNotIn("not the add-on's", text)
            self.assertEqual(prog.keys, {"0123456789abcdef", "0123456789abcdef:89abcdef"})


class EveryMode(unittest.TestCase):
    def test_every_mode_of_the_made_up_program_is_run_over_http_by_one_of_the_classes(self):
        import fake_face_engine
        run_here = set(SURVIVORS) | (set(FAILURES) - {"exit4"}) | {"noexit", "flood"}                  # (noexit and flood: LimitsOfTheRunner)
        self.assertEqual(sorted(run_here), sorted(fake_face_engine.MODES))
        self.assertEqual(len(fake_face_engine.MODES), 15)


@unittest.skipUnless(WINDOWS, "the runner of programs is a Windows runner")
class LimitsOfTheRunner(Base):
    """The two limits that cost minutes on the real values (a program that stays after it said it was done, a program that never stops sending) with the shorter values that a test child may set
    (the same runner, the same route, the same process; only the wait and the cap are shorter)."""

    @classmethod
    def setUpClass(cls):
        cls.make_tmp()
        cls.world = make_world(cls.root, "h", {"CanaryFaceVideo.mp4": video_bytes(23)}, seed=7)
        cls.engine_dir = cls.world.home / face_io.ENGINES_FOLDER / W.CANARY_ENGINE
        cls.prog = Program([cls.world], fast=True)
        cls.addClassCleanup(cls.prog.stop)
        cls.procs = {}
        cls.addClassCleanup(cls.close_procs)

    @classmethod
    def close_procs(cls):
        for proc in cls.procs.values():
            if proc.handle and not proc.gone():
                proc.kill()
            proc.wait_gone(10)
            proc.close()

    def run_mode(self, mode, *extra):
        self.prog.post("/forget")
        folder = self.engine_dir
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FAKE, folder / "fake_face_engine.py")
        command = ["{python}", "-I", "-B", "-X", "utf8", "fake_face_engine.py", mode, "--report", "report.json", *extra, "{video}"]
        (folder / "engine.json").write_text(json.dumps(W.program_text(command=command, idle_s=60.0, timeout_s=600.0)), encoding="utf-8")
        with contextlib.suppress(OSError):
            (folder / "report.json").unlink()
        doc = self.prog.status()
        row = next(e for e in doc["engines"] if e["usable"])
        self.assertEqual(self.prog.post("/confirm", self.prog.confirm_body(doc, engine=row["id"])).status, 200)
        self.assertIn(self.prog.post("/start").status, (200, 202))
        end = self.prog.wait_job()
        data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        if data["pid"]:
            with contextlib.suppress(AssertionError):
                self.procs[data["pid"]] = Proc(data["pid"])
        return end, data

    def kept_nothing(self, data):
        doc = self.prog.status()
        self.assertEqual((doc["result"], self.prog.face_tracks(), [n for n in saved_files(self.world) if face_io.RESULT_NAME_RE.fullmatch(n)]), (None, [], []))
        if data["pid"] in self.procs:
            self.assertTrue(self.procs[data["pid"]].wait_gone())

    def test_a_program_that_stays_after_it_said_it_was_done_is_stopped_and_nothing_is_kept(self):
        end, data = self.run_mode("noexit")
        self.assertEqual((end["state"], end["code"]), ("failed", "engine_error"), end)
        self.kept_nothing(data)

    def test_a_program_that_never_stops_sending_is_cut_off_at_the_cap_and_nothing_is_kept(self):
        for extra in ((), ("--blank",)):
            end, data = self.run_mode("flood", *extra)
            self.assertEqual((end["state"], end["code"]), ("failed", "output_too_big"), (extra, end))
            self.assertEqual(face_io.status_of("output_too_big"), 413)
            self.kept_nothing(data)

    @classmethod
    def tearDownClass(cls):
        cls.finish(cls.prog, extra=("fake_face_engine",))


# =====================================================================================================================
# what the face modules may import
# =====================================================================================================================
class Sources(unittest.TestCase):
    NETWORK = {"socket", "ssl", "urllib", "http", "ftplib", "smtplib", "requests", "asyncio", "socketserver", "xmlrpc", "telnetlib", "imaplib", "poplib", "webbrowser"}
    ENGINES = {"openface", "feat", "py_feat", "hsemotion", "deepface", "mediapipe", "dlib", "cv2", "numpy", "torch", "onnx", "onnxruntime", "tensorflow", "sklearn", "scipy", "PIL"}
    MODULES = ("face", "face_io", "api_face", "face_engine")

    def imports(self, name):
        import ast
        tree = ast.parse((ROOT / "gazewake" / f"{name}.py").read_text(encoding="utf-8"))
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module)
        return found

    def test_no_face_module_imports_the_network_a_program_starter_beyond_the_runner_or_an_engine(self):
        for name in self.MODULES:
            tops = {m.split(".")[0] for m in self.imports(name)}
            self.assertEqual(sorted(tops & self.NETWORK), [], name)
            self.assertEqual(sorted(tops & self.ENGINES), [], name)
            self.assertEqual(sorted(tops - set(sys.stdlib_module_names)), [], name + " imports something that is not the standard library")
            if name != "face_engine":
                self.assertEqual(sorted(tops & {"subprocess", "ctypes", "multiprocessing"}), [], name + " may not start a program or call into the system")
        self.assertIn("subprocess", {m.split(".")[0] for m in self.imports("face_engine")}, "the check can see the runner's import")

    def test_no_face_source_names_an_engine_in_an_import_line_and_no_model_is_in_the_package(self):
        for name in self.MODULES:
            text = (ROOT / "gazewake" / f"{name}.py").read_text(encoding="utf-8")
            for line in text.splitlines():
                if re.match(r"\s*(import|from)\s", line):
                    for word in self.ENGINES:
                        self.assertNotRegex(line.lower(), r"\b" + re.escape(word.lower()) + r"\b", (name, line))
        for path in (ROOT / "gazewake").rglob("*"):
            self.assertNotIn(path.suffix.lower(), (".onnx", ".pt", ".pth", ".tflite", ".pb", ".h5", ".ckpt", ".safetensors", ".caffemodel", ".dat"), str(path))



# =====================================================================================================================
# the checks can fail: a copy of the package with ONE fault in it is run against the test that is named for it (the server of the test then runs the copy)
# =====================================================================================================================
T_TABLE = "Tables.test_a_confirmed_table_becomes_lines_that_stay_out_of_every_other_answer"
T_SHIFT = "Tables.test_a_shift_that_was_saved_is_applied_again_when_the_lines_come_back"
T_SWAP = "Tables.test_a_file_that_is_longer_voids_the_confirmation"
T_SCENE = "Tables.test_a_copy_of_the_scene_video_or_a_zip_file_is_refused_at_the_listing_the_confirmation_and_the_start"
T_ENV = "Engines.test_the_program_gets_an_allowlist_environment_its_own_folder_the_face_file_and_nothing_else"
T_WORDS = "Engines.test_the_words_of_a_program_are_cut_prefixed_plain_and_hide_every_place_it_could_name"
T_SCRATCH = "Engines.test_a_scratch_folder_that_an_earlier_run_left_is_swept_when_the_next_reading_starts"
T_ONE = "Engines.test_one_reading_at_a_time"
T_CHANGED = "Engines.test_the_numbers_of_a_program_are_not_served_after_the_program_changed"
T_DAMAGED = "Tables.test_a_saved_result_that_cannot_be_read_is_set_aside_and_nothing_of_it_keeps_being_served"
MUTANTS = [
    ("metrics.py", "    return bool(getattr(track, \"restricted\", False))", "    return False", T_TABLE),
    ("session.py", "dataclasses.replace(t, source=source, restricted=True, ", "dataclasses.replace(t, source=source, restricted=False, ", T_TABLE),
    ("face_io.py", "    code = face.scene_video_problem(c.place, fp, zip_places=scenes.zip_places, scene_fps=scenes.scene_fps)\n", "    code = None\n", T_SCENE),
    ("face_io.py", "            sweep_temp(plan.notes_folder)", "            pass", T_SCRATCH),
    ("api_face.py", "    if v.void:\n        svc.drop(ctx.store, ctx.rid, ctx.bkey, record, session=session or ctx.session, notice=(v.code, v.text))",
     "    if False:\n        svc.drop(ctx.store, ctx.rid, ctx.bkey, record, session=session or ctx.session, notice=(v.code, v.text))", T_SWAP),
    ("api_face.py", "            ctx_store.delete_all()\n            self.remove_lines(ctx_store.key, session)", "            ctx_store.delete_all()\n            pass", T_CHANGED),
    ("api_face.py", "shift_s=shift,", "shift_s=0.0,", T_SHIFT),
    ("api_face.py", "    _require(j)\n    entry = ctx.store.document()[\"result\"]", "    entry = ctx.store.document()[\"result\"]", T_CHANGED),
    ("api_face.py", "    if svc.jobs.job_of(rid) is not None:\n        raise _from(Refusal(\"job_running\"))\n    looked = _look(svc, req, ctx)\n    seen = _need_file(looked)\n    _check_revision(body, ctx)",
     "    looked = _look(svc, req, ctx)\n    seen = _need_file(looked)\n    _check_revision(body, ctx)", T_ONE),
    ("api_face.py", "if k in ONE_FILE_KEYS}", "if True}", T_TABLE),
    ("api_face.py", "            svc.remove_lines(ctx.key, ctx.session)                                              # numbers that cannot be read again are not served from memory either\n", "            pass\n", T_DAMAGED),
    ("face_engine.py", 'ENV_ALLOWLIST = ("SYSTEMROOT", ', 'ENV_ALLOWLIST = ("GAZEWAKE_HOME", "SYSTEMROOT", ', T_ENV),
    ("face_engine.py", '        out["TEMP"] = out["TMP"] = scratch', "        pass", T_ENV),
    ("face_engine.py", "    for path in (real, root, scratch):\n        while type(path) is str and path:", "    for path in ():\n        while type(path) is str and path:", T_WORDS),
    ("face_engine.py", "    places += [env.get(name) for name in (\"USERPROFILE\", \"LOCALAPPDATA\", \"APPDATA\", \"TEMP\", \"TMP\")]\n", "", T_WORDS),
]


@unittest.skipUnless(WINDOWS, "the programs of the checks are started by the Windows runner")
class Mutations(unittest.TestCase):
    """Each fault is put into a COPY of the package (never into the real files); the test that is named for it is run in a fresh process against the copy and must FAIL with an assertion (not break
    or time out). The anchor of a fault is counted outside the try, so a text that is no longer in the source is a failure of this test, never a 'caught'. A control run (the copy without a fault) must pass."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw_face_optin_mut_", ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.sources = {name: (ROOT / "gazewake" / name).read_text(encoding="utf-8") for name in {m[0] for m in MUTANTS}}

    def copy_with(self, name, text):
        """A copy of the package (without its page files) in which the file `name` holds `text`; returns the folder that the copy's package lies in."""
        root = Path(self.tmp.name) / f"copy{len(list(Path(self.tmp.name).iterdir()))}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "web"))
        if name is not None:
            (root / "gazewake" / name).write_text(text, encoding="utf-8", newline="")
        return root

    def run_test(self, root, selector):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_")}
        env["GAZEWAKE_FACE_PACKAGE_ROOT"] = str(root)
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), selector], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                           stdin=subprocess.DEVNULL, timeout=600)
        return r.returncode, r.stderr + r.stdout

    def test_the_copy_without_a_fault_passes_the_tests_that_the_faults_are_aimed_at(self):
        root = self.copy_with(None, "")
        for selector in sorted({m[3] for m in MUTANTS}):
            code, out = self.run_test(root, selector)
            self.assertEqual(code, 0, out[-1500:])

    def test_every_fault_is_caught_by_the_test_named_for_it(self):
        problems = []
        for name, needle, replacement, selector in MUTANTS:
            self.assertEqual(self.sources[name].count(needle), 1, f"the anchor of a fault must occur exactly once in {name} (a text that is gone is a failure, never a 'caught'): {needle[:70]!r}")
            self.assertNotEqual(needle, replacement)
            code, out = self.run_test(self.copy_with(name, self.sources[name].replace(needle, replacement)), selector)
            if code == 0:
                problems.append(f"{name}: the test {selector} did not notice {replacement[:60]!r}")
            elif not re.search(r"(?m)^(FAIL: test_|ERROR: tearDownClass)", out) or re.search(r"(?m)^ERROR: (setUpClass|test_)", out):
                problems.append(f"{name}: the fault broke the run instead of being caught ({replacement[:50]!r}): {out[-300:]!r}")
        self.assertEqual(problems, [])

    def test_a_stale_anchor_is_refused_by_the_harness(self):
        self.assertEqual(self.sources["face_io.py"].count("this text is not in the module " * 2), 0)
        self.assertGreater(self.sources["face_io.py"].count("self"), 1)
        with self.assertRaises(AssertionError):
            self.assertEqual(self.sources["face_io.py"].count("self"), 1, "an anchor that occurs more than once is refused too")


if __name__ == "__main__":
    unittest.main(verbosity=2)
