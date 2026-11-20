"""The routes of the face add-on ("face", gazewake/api_face.py), judged on a REAL HTTP server over loopback in this process, with made-up recordings (tests/synthetic.py), made-up tables of numbers
(tests/face_oracle.py: a table in the style of the usual action-unit tables, every column of positions filled with a CANARY number) and a FAKE program starter (tests/face_io_world.py): the real
runner (gazewake/face_engine.py) is not used here; it has its own tests. No picture, no face, no engine: a "recording that a program has to read" is random bytes with the name of a video.

WHAT IS JUDGED. The status document of every state (tests/contract_face.py, written out by hand); THE GATE (before a matching confirmation nothing but the fingerprint blocks of the file are read and no
program is started; start, attach and the download refuse with 412, a wrong mark, an old text and a wrong reference with 409/409/400); WHAT VOIDS A CONFIRMATION (a file that is longer, touched, or
changed in its first block under the same size and time, a table that is overwritten while it is read, a program whose description or file changed): the answer says so, the numbers and the saved
files are gone and the lines are out of the session (read from the real session, not from a flag); THE SCENE VIDEO (a byte-identical copy of the scene video of the recording, of another recording,
a zip file, a copy of a zip file, a link to a zip file: refused at the listing, at the confirmation and again at the start, when the file is swapped between the two); the guards of every write
route including cancel and forget (Origin 403, content type 415, size 413, the body read before anything else, an unknown recording is an ordinary 404 after them); bodies with lone surrogates,
1e400, NaN, 5000-digit numbers and wrong types; the revision rules; the numbers (a hand-worked table and a seeded one against the independent oracle of tests/face_oracle.py: found = 0 and
low-confidence bins are gaps, never 0; no landmark, gaze or pose number anywhere; the shift of the Alignment tab; face lines never reach metrics, segments or the table); a job that runs, is
stopped, is forgotten or is withdrawn while it starts (no dead end); forget (idempotent, files, lines and note); a first run where neither the home folder nor the notes folder exists; and that no answer,
note, file or console line holds the canary file name, the canary program folder, a path, the id of the recording or the secret address.

THE CHECKS CAN FAIL. The central checks (the chk_ functions, which take a Kit built on the module that is judged) are run on the real module AND on copies of api_face.py with ONE deliberate fault
each (class Mutations); every mutant must be found by an ASSERTION of the check named for it (a mutant that makes the check crash with another error is not counted as caught), the text to change must
occur exactly once (asserted OUTSIDE the try, so a stale anchor is not counted as caught), and every check has a mutant. Pinned: every sentence the module writes, word for word, and the status of every
refusal. No sleeps and no wall clock: events and monotonic waits only. EVERYTHING HERE IS MADE UP. Run:  python -I -B -X utf8 tests/test_face_routes.py
"""
import contextlib
import gc
import json
import os
import random
import re
import shutil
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
import contract_face as cf  # noqa: E402
import face_io_world as FW  # noqa: E402
import face_oracle as O  # noqa: E402
from gazewake import api_face, face, face_io, library, routes  # noqa: E402

W: dict = {}
SOURCE = (ROOT / "gazewake" / "api_face.py").read_text(encoding="utf-8")
WRITES = ("confirm", "revoke", "start", "cancel", "attach", "forget")
GIVEN = FW.GIVEN
REFERENCE = FW.REFERENCE
STEM = FW.CANARY_STEM
# the sentences (pinned word for word: a mutant that says the opposite must not pass)
NO_FILE = "No face file was found. Put a table of numbers that another program wrote about the face recording in a folder called face_camera, next to the recording's zip file."
SEVERAL_FILES = "More than one file was found in the folder called face_camera. Keep only one."
NOT_CONFIRMED = "Please confirm first that the person in the recording has agreed. Until you do, GazeWake does not analyse the face file (it only looks at its size, date and a few small pieces of it, to tell it from other files)."
FILE_CHANGED = ("The face file is not the one that was confirmed (it was replaced or changed), so the confirmation no longer applies. Please look at the file again and confirm again.")
ENGINE_CHANGED = "The program is not the one that was confirmed (its description or its file changed), so the confirmation no longer applies. Please confirm again."
CONFIRMATION_VERSION = "The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again."
LICENCE_UNCHECKED = "Please also confirm that the licence of this program, as declared by whoever set it up, allows your use."
SCENE_VIDEO = "This looks like the scene camera video of a recording. Face analysis is only for a separate face-camera file."
ZIP_FILE = "This is a zip file or the file of a recording, not a face-camera file. Nothing was read."
SEVERAL_RECORDINGS = ("Several recordings are stored in the same folder, so GazeWake cannot tell which one the face file belongs to. Nothing was read. Put each recording in a folder of its own.")
BAD_BODY = "The request does not have the shape GazeWake expects. Reload the page and try again."
BAD_CONFIRM = "To confirm, send the number of the confirmation text, the mark of the file that was shown, the form or file number and, for a recording that a program reads, the program."
JOB_RUNNING = "The reading is still running. Stop it first."
BUSY = "A reading is already running. Stop it, or wait until it has finished."
NO_RESULT = "There are no numbers to show. Read the numbers first; if the file was replaced, confirm it again."
REVISION_CHANGED = "The saved face data were changed somewhere else. Please look at the page again."
DELETE_FAILED = "GazeWake could not delete all the saved face data from this PC, because another program may be using the files. Close that program and try again."
ENGINE_REQUIRED = "Please choose the program that should read this recording."
ENGINE_NOT_NEEDED = "A table of numbers is read by GazeWake itself. No program is needed."
ENGINE_UNKNOWN = "The program you chose is not there any more. Please look at the list again."
CONFIRMATION_WITHDRAWN = "The confirmation was withdrawn before the analysis was finished. Nothing was kept. Please confirm again."
EXPERIMENTAL = "Experimental: not validated on real recordings."


def setUpModule():
    W["tmp"] = tempfile.TemporaryDirectory(prefix="gw_face_routes_", ignore_cleanup_errors=True)
    W["root"] = Path(W["tmp"].name)
    W["n"] = 0


def tearDownModule():
    W["tmp"].cleanup()


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers (each failure is an AssertionError: a mutant is "found" only by one)
# ---------------------------------------------------------------------------------------------------------------------------------
def ok(srv, state=None, rid=None) -> dict:
    """The status of a recording, judged by the contract (and, when `state` is given, in that state)."""
    r = srv.get("", rid)
    assert r.status == 200, r.body
    doc = r.json()
    problems = cf.check_status(doc, state=state)
    assert problems == [], problems
    return doc


def refusal(r, status: int, code: str, text: str | None = None) -> dict:
    body = r.json()
    assert (r.status, body.get("code")) == (status, code), (r.status, body)
    problems = cf.check_refusal(r.status, body)
    assert problems == [], problems
    if text is not None:
        assert body["error"] == text, body["error"]
    return body


def session_doc(srv, rid=None) -> dict:
    r = srv.api(f"api/rec/{rid or srv.rid}/session")
    assert r.status == 200, r.body
    return r.json()


def face_ids(srv) -> list:
    return [t["id"] for t in session_doc(srv)["tracks"] if t["id"].startswith("face_")]


def face_notes(srv) -> list:
    return [n for n in session_doc(srv)["notes"] if n.startswith("Face analysis")]


def store_files(w) -> list:
    """The names of everything of the add-on in the notes folder (documents, results, set-aside files), not the scratch folder face_tmp (judged on its own)."""
    return sorted(p.name for p in w.notes.glob("face_*") if p.name != face_io.TEMP_FOLDER) if w.notes.is_dir() else []


def download(srv, rid=None):
    return srv.api(f"api/rec/{rid or srv.rid}/export/face.csv")


def csv_rows(body: bytes) -> list:
    import csv
    text = body.decode("utf-8-sig")
    return list(csv.reader(text.split("\r\n")[:-1]))


def engine_confirm(srv, **change):
    """The confirmation of a recording that a program reads: the id and the mark of the first usable program."""
    doc = srv.status()
    e = next(e for e in doc["engines"] if e["usable"])
    body = {"version": doc["confirmation"]["version"], "mark": e["mark"], "engine": e["id"], "reference": REFERENCE, "licence_checked": False}
    body.update(change)
    return srv.post("/confirm", body)


class Reads:
    """opener(path, "rb") for api_face.configure(opener=...): opens the real file and counts, for each real path, the opens and the bytes that were read from it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.opens: dict = {}
        self.bytes: dict = {}
        self.modes: list = []

    @staticmethod
    def key(path) -> str:
        return os.path.normcase(os.path.realpath(path))

    def __call__(self, path, mode="rb"):
        key = self.key(path)
        with self.lock:
            self.opens[key] = self.opens.get(key, 0) + 1
            self.modes.append(mode)
        return _Counted(open(path, mode), self, key)

    def add(self, key, n):
        with self.lock:
            self.bytes[key] = self.bytes.get(key, 0) + n

    def of(self, path) -> tuple:
        key = self.key(path)
        with self.lock:
            return self.opens.get(key, 0), self.bytes.get(key, 0)


class _Counted:
    def __init__(self, f, reads, key):
        self._f, self._reads, self._key = f, reads, key

    def read(self, n=-1):
        data = self._f.read(n)
        self._reads.add(self._key, len(data))
        return data

    def __getattr__(self, name):
        return getattr(self._f, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._f.close()
        return False

    def close(self):
        self._f.close()


class Kit:
    """What a check needs: worlds, servers and counters, all closed afterwards; `mod` is the module that is judged (api_face, or a copy with a fault). One server at a time: starting the next
    one closes the one before (the environment is patched and restored in order)."""

    def __init__(self, mod=None):
        self.mod = mod or api_face
        self.stack = contextlib.ExitStack()
        self.made: list = []

    def addCleanup(self, fn, *args, **kw):
        self.stack.callback(fn, *args, **kw)

    def world(self, files=None, **kw) -> FW.World:
        W["n"] += 1
        return FW.World(W["root"], f"w{W['n']}", files, **kw)

    def start(self, files=None, *, threaded=False, make=None, engine=False, manifest=None, gate_hook=None, job_hook=None, second=False, no_home=False, second_spelling=None, also=(), **world_kw):
        if self.made:
            self.made[-1][1].close()
        world = self.world(files, **world_kw)
        reads, starter = Reads(), FW.Starter(make)
        if engine:
            FW.engine_folder(world.home, manifest=manifest)
        extra = []
        if second:
            shutil.copy(world.rec / "export.zip", world.rec / "second.zip")
            path = world.rec / "second.zip" if second_spelling is None else second_spelling(world)
            extra = [library.make_entry(path, label="Recording 2")]
        extra += [other.entry for other in also]                                         # recordings of other folders in the same library
        if no_home:
            world.home.rmdir()
        srv = FW.Srv(self, world, module=self.mod, extra_entries=extra, starter=starter, opener=reads, gate_hook=gate_hook, job_hook=job_hook, threaded=threaded, now=lambda: GIVEN)
        srv.rid2 = extra[0].rid if extra else None
        self.made.append((world, srv))
        return world, srv, starter, reads

    def crashes(self) -> list:
        """The requests that the server answered with a status of 500 or more (a crash of a route is never a plain answer)."""
        return [f"{method} {rel} ({status})" for _world, srv in self.made for method, rel, status, _body in srv.seen if status >= 500]

    def close(self):
        try:
            self.stack.close()
        finally:
            problems = [f"the server crashed: {c}" for c in self.crashes()][:3]
            for world, srv in self.made:
                secrets = world.secrets() + [srv.srv.token, O.CANARY_NUMBER, O.CANARY_NAME, O.CANARY_GEO_NAME]
                mine = [body for _method, rel, _status, body in srv.seen if "/face" in rel]
                problems += [p for p in srv.leaks(secrets) if "/session" not in p and "/tracks" not in p]
                problems += cf.check_no_leaks(mine, [s for s in secrets if s != world.rid] + [])
                problems += [f"console: {line[:80]}" for line in srv.lines if "Traceback" in line]
            left = [t.name for t in threading.enumerate() if t.name == face_io.THREAD_NAME and t.is_alive()]
            if left:
                problems.append(f"a job thread is left: {left}")
            assert problems == [], problems[:3]


def video_bytes(n: int, seed: int = 7) -> bytes:
    """Made-up bytes that stand for a recording that a program has to read (no picture, no face), the same on every run."""
    return random.Random(seed).randbytes(n)


def table(kind="ramp", n=200, seed=3, **kw) -> str:
    return FW.table_text(kind, seed, n, **kw)


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_status_documents(kit):
    """The status of every state the folder can be in, judged by the contract and by the words."""
    w, srv, st, rd = kit.start(with_folder=False)
    doc = ok(srv, "no_file")
    assert doc["text"] == NO_FILE and doc["file"] is None and doc["files"] == [] and doc["result"] is None and doc["job"] is None, doc["text"]
    assert not any(doc["can"].values()), doc["can"]
    assert doc["experimental"] == EXPERIMENTAL and doc["confirmation"]["given"] is False
    assert doc["confirmation"]["version"] == face.CONFIRMATION_VERSION and doc["confirmation"]["text"] == face.CONFIRMATION_TEXT
    assert doc["alignment"] == {"source": "face camera", "label": "Face camera (estimated)", "hint": face.ALIGN_TEXT}
    assert srv.get("/progress").json() == api_face.NO_PROGRESS
    # an empty folder, and a file of another kind (not a candidate at all)
    w, srv, st, rd = kit.start({})
    assert ok(srv, "no_file")["text"] == NO_FILE
    w.put("notes.txt", "not a face file")
    assert ok(srv, "no_file")["files"] == []
    # one table: it can be confirmed; its mark is 12 hex characters
    w, srv, st, rd = kit.start()
    doc = ok(srv, "needs_confirmation")
    assert doc["file"]["kind"] == "table" and re.fullmatch(r"[0-9a-f]{12}", doc["file"]["mark"]) and doc["can"] == {**{k: False for k in cf.CAN_KEYS}, "confirm": True}, doc["can"]
    assert [f["usable"] for f in doc["files"]] == [True] and doc["text"] == face.STATE_TEXT["needs_confirmation"]
    assert doc["text"] != face.NO_ENGINE_TEXT
    # two usable files
    w.put("second_table.csv", table(seed=4))
    doc = ok(srv, "several_files")
    assert doc["text"] == SEVERAL_FILES and not any(doc["can"].values()) and len(doc["files"]) == 2, doc["text"]
    refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12, "reference": REFERENCE}), 409, "several_files", SEVERAL_FILES)
    # a file with no line in it
    w, srv, st, rd = kit.start({"empty.csv": ""})
    doc = ok(srv, "unreadable")
    assert doc["problem"]["code"] == "no_rows" and doc["files"][0]["usable"] is False
    # two recordings in one folder: nothing is read, nothing can be confirmed
    w, srv, st, rd = kit.start(second=True)
    doc = ok(srv, "several_files")
    assert doc["problem"] == {"code": "several_recordings", "text": SEVERAL_RECORDINGS}, doc["problem"]
    assert rd.of(w.first()) == (0, 0), "a folder that two recordings share was looked into"
    refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12, "reference": REFERENCE}), 409, "several_recordings", SEVERAL_RECORDINGS)
    assert ok(srv, rid=srv.rid2)["state"] == "several_files"
    # the same zip file under two spellings of its folder is ONE recording
    w, srv, st, rd = kit.start(second=True, second_spelling=lambda w: Path(str(w.rec).upper()) / "EXPORT.ZIP")
    assert ok(srv)["state"] == "needs_confirmation", "two names of one file counted as two recordings"
    # a recording that a program has to read, and no program installed
    w, srv, st, rd = kit.start({"clip.mp4": video_bytes(6000)})
    doc = ok(srv, "needs_confirmation")
    assert doc["file"]["kind"] == "video" and doc["file"]["mark"] is None and doc["engines"] == []
    assert doc["text"] == face.NO_ENGINE_TEXT and doc["can"]["confirm"] is False, doc["text"]
    assert doc["notes"]["no_engine"] == face.NO_ENGINE_TEXT


def chk_gate(kit):
    """Nothing is read and nothing started before a matching confirmation; start, attach and the download refuse; the confirmation refuses what it must."""
    w, srv, st, rd = kit.start({STEM + ".csv": table(n=200)})
    path = w.first()
    assert path.stat().st_size > face.MAX_FINGERPRINT_BYTES, "the table must be bigger than the blocks of the fingerprint"
    doc = ok(srv, "needs_confirmation")
    refusal(srv.post("/start"), 412, "not_confirmed", NOT_CONFIRMED)
    refusal(srv.post("/attach"), 412, "not_confirmed", NOT_CONFIRMED)
    refusal(download(srv), 412, "not_confirmed", NOT_CONFIRMED)
    opens, got = rd.of(path)
    assert opens >= 1 and got <= opens * face.MAX_FINGERPRINT_BYTES, f"more than the fingerprint blocks were read before the confirmation: {opens} opens, {got} bytes"
    assert st.requests == [] and not w.notes.exists(), "something was started or saved before the confirmation"
    assert srv.mod.current().gate.counts()["confirm"] == 0
    mark, ver = doc["file"]["mark"], doc["confirmation"]["version"]
    body = {"version": ver, "mark": mark, "engine": None, "reference": REFERENCE, "licence_checked": False}
    refusal(srv.post("/confirm", {**body, "version": ver + 1}), 409, "confirmation_version", CONFIRMATION_VERSION)
    refusal(srv.post("/confirm", {**body, "mark": "0" * 12}), 409, "file_changed", FILE_CHANGED)
    refusal(srv.post("/confirm", {**body, "engine": "0" * 8}), 400, "engine_not_needed", ENGINE_NOT_NEEDED)
    for ref in ("A1", "", "Participant", "x" * 80, "1" * 81, "Form 12 <b>", "Form\n12"):
        refusal(srv.post("/confirm", {**body, "reference": ref}), 400, "reference_invalid", face.SENTENCES["reference_invalid"])
    assert not w.notes.exists() and srv.mod.current().gate.counts()["confirm"] == 0, "a refused confirmation left a trace"
    # the limits of the reference, exactly: 3 and 80 characters pass
    for ref, want in (("A12", 200), ("1" * 80, 200)):
        r = srv.post("/confirm", {**body, "reference": ref})
        assert r.status == want, (ref, r.status, r.body[:120])
        assert srv.status()["confirmation"]["reference"] == ref
    r = srv.post("/confirm", body)
    assert r.status == 200
    doc = ok(srv, "ready")
    assert doc["confirmation"]["given"] is True and doc["confirmation"]["given_utc"] == GIVEN and doc["confirmation"]["reference"] == REFERENCE and doc["text"] == face.STATE_TEXT["ready"]
    assert doc["can"]["start"] is True and doc["can"]["attach"] is False and doc["can"]["download"] is False and doc["can"]["revoke"] is True
    refusal(srv.post("/attach"), 409, "no_result", NO_RESULT)
    refusal(download(srv), 409, "no_result", NO_RESULT)
    assert st.requests == [] and rd.of(path)[1] <= 2 * face.MAX_FINGERPRINT_BYTES * rd.of(path)[0], "the numbers were read before the start"
    # start: the job reads the whole file once, on the opened handle
    before_opens = rd.of(path)[0]
    r = srv.post("/start")
    assert r.status == 200, r.body[:200]
    doc = ok(srv, "done")
    assert doc["result"]["source"] == "table" and doc["result"]["rows"] == 200 and doc["text"] == face.STATE_TEXT["done"] and doc["can"]["attach"] and doc["can"]["download"]
    opens, got = rd.of(path)
    assert opens > before_opens and got >= path.stat().st_size, "the job did not read the file"
    assert doc["result"]["stamp"] is None and doc["result"]["attached"] is True and len(face_ids(srv)) == 4, "the job did not put its numbers into the session"
    # a withdrawn confirmation: the numbers are deleted, nothing works again before a new confirmation
    r = srv.post("/revoke")
    assert r.status == 200
    doc = ok(srv, "needs_confirmation")
    assert doc["confirmation"]["given"] is False and doc["result"] is None and store_files(w) == [], store_files(w)
    refusal(srv.post("/start"), 412, "not_confirmed", NOT_CONFIRMED)
    refusal(download(srv), 412, "not_confirmed", NOT_CONFIRMED)
    refusal(srv.post("/attach"), 412, "not_confirmed", NOT_CONFIRMED)
    # a program that is not permissive needs the second box (412), a bad pair of program and file needs the right words
    w, srv, st, rd = kit.start({"clip.mp4": video_bytes(6000)}, engine=True, manifest=FW.program_text(licence_class="copyleft", licence="Made-up copyleft"))
    r = engine_confirm(srv)
    refusal(r, 412, "licence_unchecked", LICENCE_UNCHECKED)
    assert not w.notes.exists()
    assert engine_confirm(srv, licence_checked=True).status == 200
    assert ok(srv, "ready")["confirmation"]["engine"] is not None


def chk_swap_and_void(kit):
    """A file that is swapped (longer, touched, changed in its first block under the same size and time) or a program that changed voids the confirmation: the saved numbers, the files and the lines are
    gone (read from the session), nothing starts, and a new confirmation of the file as it is now works."""
    w, srv, st, rd = kit.start()
    path = w.first()
    contact_by = {"longer": "start", "touched": "download"}                                             # the other cases are noticed by the status
    for how in ("longer", "touched", "first block, same size and time", "removed and put back"):
        assert srv.confirm().status == 200, how
        assert srv.post("/start").status == 200 and srv.post("/attach").status == 200, how
        assert len(face_ids(srv)) == 4 and len(face_notes(srv)) == 1 and len(store_files(w)) == 2, how
        stat = path.stat()
        data = path.read_bytes()
        if how == "longer":
            path.write_bytes(data + b"\r\n")
        elif how == "touched":
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 7_000_000_000))
        elif how == "first block, same size and time":
            i = data.index(b"7777.5") + 5
            path.write_bytes(data[:i] + b"6" + data[i + 1:])
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            assert path.stat().st_size == stat.st_size and path.stat().st_mtime_ns == stat.st_mtime_ns
        else:
            path.unlink()
            assert ok(srv, "no_file")["can"]["start"] is False
            path.write_bytes(data)
            assert ok(srv)["state"] == "needs_confirmation", how
            assert face_ids(srv) == [] and face_notes(srv) == [] and store_files(w) == [], f"{how}: numbers are still there"
            continue
        if contact_by.get(how) == "start":
            refusal(srv.post("/start"), 409, "file_changed", FILE_CHANGED)                              # a request that is not the status is the first to notice: the void is complete by itself
            assert face_ids(srv) == [] and face_notes(srv) == [] and store_files(w) == [], f"{how}: a request that noticed the change left numbers behind"
        elif contact_by.get(how) == "download":
            refusal(download(srv), 409, "file_changed", FILE_CHANGED)
            assert face_ids(srv) == [] and face_notes(srv) == [] and store_files(w) == [], f"{how}: a request that noticed the change left numbers behind"
        doc = ok(srv, "needs_confirmation")                                                         # the contact that notices it
        assert doc["notice"] == {"code": "file_changed", "text": FILE_CHANGED}, (how, doc["notice"])
        assert doc["result"] is None and doc["confirmation"]["given"] is False and doc["can"]["start"] is False, how
        assert face_ids(srv) == [] and face_notes(srv) == [], f"{how}: the lines are still served"
        assert store_files(w) == [], f"{how}: files are left {store_files(w)}"
        refusal(srv.post("/start"), 412, "not_confirmed", NOT_CONFIRMED)
        refusal(srv.post("/attach"), 412, "not_confirmed", NOT_CONFIRMED)
        refusal(download(srv), 412, "not_confirmed", NOT_CONFIRMED)
        mark_now = doc["file"]["mark"]
        refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12, "reference": REFERENCE}), 409, "file_changed", FILE_CHANGED)
        assert srv.post("/confirm", {"version": 1, "mark": mark_now, "reference": REFERENCE}).status == 200, f"{how}: no way forward"
        assert ok(srv, "ready")["notice"] is None
        srv.post("/revoke")
    # the file is overwritten in place WHILE it is read: nothing is kept
    seen, answered = {}, threading.Event()

    def hook(name):
        if name == "read" and not seen:
            seen["done"] = True
            assert answered.wait(60)                                                                    # (the start has been answered: the notice of the job is the one that stays)
            path.write_bytes(path.read_bytes() + b"1,2,3\r\n")
    w, srv, st, rd = kit.start(job_hook=hook, threaded=True)
    path = w.first()
    assert srv.confirm().status == 200
    try:
        assert srv.post("/start").status == 202
    finally:
        answered.set()
    srv.finish()
    doc = ok(srv, "needs_confirmation")
    assert doc["notice"] == {"code": "file_changed", "text": FILE_CHANGED}, doc["notice"]
    assert doc["result"] is None and doc["outcome"] is None and doc["can"]["confirm"] is True and store_files(w) == [], "a file that changed while it was read left something"
    assert face_ids(srv) == [] and face_notes(srv) == []
    assert srv.get("/progress").json() == api_face.NO_PROGRESS
    # a withdrawal that lands while the job starts: the answer is a plain sentence, and there is a way forward
    w, srv, st, rd = kit.start()
    path = w.first()

    def revoke_in_between(name):
        if name == "opened":
            assert srv.post("/revoke").status == 200
    srv.mod.configure(starter=st, opener=rd, job_hook=revoke_in_between, threaded=False, now=lambda: GIVEN)
    assert srv.confirm().status == 200
    refusal(srv.post("/start"), 409, "confirmation_withdrawn", CONFIRMATION_WITHDRAWN)
    doc = ok(srv, "needs_confirmation")
    assert doc["can"]["confirm"] is True and doc["outcome"] is None and doc["result"] is None and srv.get("/progress").json() == api_face.NO_PROGRESS, "a dead end after a withdrawal"
    # a program: its description or its file changed
    w, srv, st, rd = kit.start({"clip.mp4": video_bytes(6000)}, engine=True)
    folder = Path(w.home) / face_io.ENGINES_FOLDER / FW.CANARY_ENGINE
    for how in ("description", "file"):
        assert engine_confirm(srv).status == 200, how
        assert srv.post("/start").status == 200 and srv.post("/attach").status == 200 and len(face_ids(srv)) == 4, how
        if how == "description":
            m = json.loads((folder / "engine.json").read_text(encoding="utf-8"))
            m["version"] = "9.9"
            (folder / "engine.json").write_text(json.dumps(m), encoding="utf-8")
        else:
            (folder / "run.py").write_bytes(b"print('another program')\n" * 4)
        doc = ok(srv)
        assert doc["notice"]["code"] == "engine_changed" and doc["notice"]["text"] == ENGINE_CHANGED, (how, doc["notice"])
        assert face_ids(srv) == [] and face_notes(srv) == [] and store_files(w) == [], how
        assert doc["state"] == "needs_confirmation" and doc["confirmation"]["given"] is False
        refusal(srv.post("/start"), 412, "not_confirmed", NOT_CONFIRMED)
        m = json.loads((folder / "engine.json").read_text(encoding="utf-8"))
        m["version"] = "1.0"
        (folder / "engine.json").write_text(json.dumps(m), encoding="utf-8")
        (folder / "run.py").write_bytes(b"print('made up')\n")


def chk_scene_video(kit):
    """The scene video of any recording, a zip file and a copy of one can never be a face file: refused at the listing, at the confirmation and at the start."""
    w, srv, st, rd = kit.start({})
    scene = w.scene_video()
    assert len(scene) > face.MAX_FINGERPRINT_BYTES
    cases = {"a copy of the scene video": ("copy_of_scene.mp4", scene, "scene_video", SCENE_VIDEO), "a copy under the name of a table": ("copy_of_scene.csv", scene, "scene_video", SCENE_VIDEO),
             "a zip file": ("anything.zip", b"PK\x03\x04 not really", "zip_file", ZIP_FILE), "a copy of the zip file of the recording": ("copy_of_zip.mp4", (w.rec / "export.zip").read_bytes(), "zip_file", ZIP_FILE),
             "a copy of the zip file under a table's name": ("copy_of_zip.csv", (w.rec / "export.zip").read_bytes(), "zip_file", ZIP_FILE)}
    for label, (name, data, code, text) in cases.items():
        for old in list(w.face.iterdir()):
            old.unlink()
        w.put(name, data)
        doc = ok(srv, "refused")
        assert doc["problem"] == {"code": code, "text": text}, (label, doc["problem"])
        assert [f["usable"] for f in doc["files"]] == [False] and doc["files"][0]["why_not"] == text and doc["files"][0]["mark"] is None, label
        assert doc["file"] is None and not any(doc["can"].values()) and doc["text"] == text, label
        body = {"version": 1, "mark": "0" * 12, "reference": REFERENCE}
        refusal(srv.post("/confirm", body), 409, code, text)
        refusal(srv.post("/confirm", {**body, "engine": "0" * 8}), 409, code, text)
        refusal(srv.post("/start"), 409, code, text)
        refusal(srv.post("/attach"), 409, code, text)
        refusal(download(srv), 409, code, text)
        assert st.requests == [] and not w.notes.exists(), label
    opens, got = rd.of(w.first())
    assert got <= opens * face.MAX_FINGERPRINT_BYTES, "a refused file was read beyond its fingerprint blocks"
    # the scene video of ANOTHER recording of the library (not this one) is refused as well
    other = kit.world({}, seconds=25, seed=9)
    w, srv, st, rd = kit.start({}, also=[other])
    w.put("other_scene.mp4", other.scene_video())
    assert other.scene_video() != scene
    doc = ok(srv, "refused")
    assert doc["problem"]["code"] == "scene_video", doc["problem"]
    # a link to the zip file of the library (when this PC makes links without a privilege)
    link = w.face / "linked.csv"
    w.face.joinpath("other_scene.mp4").unlink()
    made = make_link(link, w.rec / "export.zip")
    if made:
        doc = ok(srv, "refused")
        assert doc["problem"]["code"] == "zip_file", doc["problem"]
        refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12, "reference": REFERENCE}), 409, "zip_file", ZIP_FILE)
        link.unlink()
    # a good table next to a refused file: only the good one counts, and the refused one is listed as not usable
    w.put("copy_of_scene.mp4", scene)
    w.put("good.csv", table())
    doc = ok(srv, "needs_confirmation")
    assert sorted(f["usable"] for f in doc["files"]) == [False, True] and doc["file"]["kind"] == "table", doc["files"]
    assert srv.confirm().status == 200 and srv.post("/start").status == 200 and st.requests == []
    # the file is swapped for a scene copy between the request and the start of the job: refused again at the start
    swapped = {}
    w, srv, st, rd = kit.start()
    scene = w.scene_video()
    face_file = w.first()

    def swap(name):
        if name == "reserved" and not swapped:
            swapped["done"] = True
            face_file.write_bytes(scene)
    srv.mod.configure(starter=st, opener=rd, job_hook=swap, threaded=False, now=lambda: GIVEN)
    assert srv.confirm().status == 200
    refusal(srv.post("/start"), 409, "scene_video", SCENE_VIDEO)
    assert st.requests == [] and face_ids(srv) == [] and ok(srv, "refused")["problem"]["code"] == "scene_video"
    assert not [n for n in store_files(w) if re.fullmatch(r"face_[0-9a-f]{16}_[0-9a-f]{8}\.json", n)], "numbers were kept"
    # an export that a Mac repacked holds a second member that ends in .mp4 (`__MACOSX/.../._name.mp4`); the library lists and plays it, so a copy of ITS scene video is refused too: at the listing,
    # at the confirmation and at the start (before the junk member was counted, the status said needs_confirmation and the start gave the scene video to the program)
    w, srv, st, rd = kit.start({}, engine=True, faults=("mac_junk",))
    w.put("copy_of_scene.mp4", w.scene_video())
    doc = ok(srv, "refused")
    assert doc["problem"] == {"code": "scene_video", "text": SCENE_VIDEO} and not any(doc["can"].values()) and doc["file"] is None, doc["problem"]
    body = {"version": 1, "mark": "0" * 12, "reference": REFERENCE}
    refusal(srv.post("/confirm", {**body, "engine": face.engine_id(FW.CANARY_ENGINE)}), 409, "scene_video", SCENE_VIDEO)
    refusal(srv.post("/start"), 409, "scene_video", SCENE_VIDEO)
    assert st.requests == [] and not w.notes.exists()


def make_link(link: Path, target: Path) -> bool:
    """A symbolic link to a file, or False when this PC does not allow one without a privilege."""
    try:
        os.symlink(target, link)
        return True
    except (OSError, NotImplementedError):
        return False


def chk_engine(kit):
    """A recording that a program reads: the program and its mark are part of the confirmation, the program gets only a path from the folder, and what it says is cut and prefixed."""
    w, srv, st, rd = kit.start({"clip.mp4": video_bytes(6000)}, engine=True)
    doc = ok(srv, "needs_confirmation")
    e = doc["engines"][0]
    assert e["name"] == "Made-up program" and e["usable"] and e["licence_class"] == "permissive" and e["declared"] == "declared by whoever set it up" and re.fullmatch(r"[0-9a-f]{12}", e["mark"])
    assert doc["file"]["kind"] == "video" and doc["can"]["confirm"] is True and doc["text"] == face.STATE_TEXT["needs_confirmation"]
    body = {"version": 1, "mark": e["mark"], "engine": e["id"], "reference": REFERENCE, "licence_checked": False}
    refusal(srv.post("/confirm", {**body, "engine": None}), 400, "engine_required", ENGINE_REQUIRED)
    refusal(srv.post("/confirm", {**body, "engine": "0" * 8}), 409, "engine_unknown", ENGINE_UNKNOWN)
    refusal(srv.post("/confirm", {**body, "mark": "0" * 12}), 409, "file_changed", FILE_CHANGED)
    for extra in ({"path": "C:\\somewhere\\x.mp4"}, {"video": "x.mp4"}, {"command": ["x"]}):
        refusal(srv.post("/confirm", {**body, **extra}), 400, "request_invalid", BAD_BODY)
        refusal(srv.post("/start", extra), 400, "request_invalid", BAD_BODY)
    assert st.requests == [] and not w.notes.exists()
    assert srv.post("/confirm", body).status == 200
    doc = ok(srv, "ready")
    assert doc["confirmation"]["engine"] == e["id"] and doc["can"]["start"] is True
    seen = {}

    def make(request):
        seen["video"] = request.video_path
        seen["dir"] = request.engine_dir
        seen["live"] = request.permit.live()
        seen["scratch"] = request.scratch_dir
        seen["scratch_exists"] = bool(request.scratch_dir) and os.path.isdir(request.scratch_dir)
        seen["name"] = request.manifest.name
        return FW.FakeEngineJob(FW.Starter.default_result(), release=FW._SET)
    st.make = make
    r = srv.post("/start")
    assert r.status == 200, r.body[:200]
    assert len(st.requests) == 1 and seen["live"] is True and seen["name"] == "Made-up program"
    assert os.path.normcase(os.path.realpath(seen["video"])) == os.path.normcase(os.path.realpath(w.first())), "the program got another file than the one that was confirmed"
    assert face_io.inside(os.path.normcase(os.path.realpath(seen["video"])), os.path.normcase(os.path.realpath(w.face))) is True
    assert seen["scratch_exists"] and not os.path.isdir(seen["scratch"]), "the scratch folder is not removed after the job"
    doc = ok(srv, "done")
    assert doc["result"]["source"] == "program" and "Made-up program" in doc["result"]["stamp"] and "declared by whoever set it up" in doc["result"]["stamp"], doc["result"]["stamp"]
    assert srv.post("/attach").status == 200
    rows = csv_rows(download(srv).body)
    assert rows[1][-2] == doc["result"]["stamp"], "the program is stamped on every row"
    for secret in (STEM, FW.CANARY_ENGINE, w.base.name, w.base.parent.name):
        assert secret not in json.dumps(session_doc(srv)), f"the session holds {secret}"
    # a program that fails: nothing is kept, the words are cut and prefixed, and its own text is plain text
    long_words = "boom " * 100 + "\x00<script>alert(1)</script>"
    st.make = lambda request: FW.FakeEngineJob(error=face.FaceError("engine_error"), release=FW._SET, says=long_words)
    srv.post("/revoke")
    assert engine_confirm(srv).status == 200
    r = srv.post("/start")
    doc = r.json()
    assert doc["state"] == "failed" and doc["outcome"]["state"] == "failed" and doc["outcome"]["code"] == "engine_error" and doc["result"] is None, (r.status, doc["state"])
    says = doc["outcome"]["says"]
    assert says.startswith(face.ENGINE_SAYS) and len(says) <= len(face.ENGINE_SAYS) + face.MAX_MESSAGE_CHARS and "\x00" not in says, says[:80]
    assert face_ids(srv) == [], "a failed reading left lines in the session"
    assert all(re.fullmatch(r"face_[0-9a-f]{16}\.json", n) for n in store_files(w) if n != face_io.TEMP_FOLDER), f"a failed reading kept numbers: {store_files(w)}"
    assert not list((w.notes / face_io.TEMP_FOLDER).iterdir()), "the scratch folder of a job is left behind"
    assert ok(srv, "failed")["can"]["start"] is True, "no way forward after a failure"
    # a program that cannot be used (no licence in its description) and the second box for a program whose class is not permissive
    FW.engine_folder(w.home, "OtherFolderQ", {**FW.program_text(), "licence": ""})
    doc = ok(srv)
    bad = next(x for x in doc["engines"] if not x["usable"])
    assert bad["why_not"] and bad["mark"] is None
    refusal(srv.post("/confirm", {**body, "engine": bad["id"], "mark": e["mark"]}), 409, "engine_unusable")
    # a program with a hostile name reaches the page as plain text: no control or format character, at most 80 characters, and a name that is too long makes the program unusable (the page puts it
    # in with textContent: tools/selftest_face.py judges that part)
    import unicodedata
    for i, name in enumerate(("<img src=x onerror=alert(1)>", "bad\u202ename\x00\x07", "x" * 200, "Name\r\nSet-Cookie: x", "=1+1")):
        FW.engine_folder(w.home, f"HostileQ{i}", {**FW.program_text(), "name": name})
    doc = ok(srv)
    names = [x["name"] for x in doc["engines"]]
    assert len(names) == 7 and all(len(n) <= 80 and not any(unicodedata.category(c).startswith("C") for c in n) for n in names), names
    assert "<img src=x onerror=alert(1)>" in names and "badname" in names and any(not x["usable"] and "name" in x["why_not"] for x in doc["engines"]), names
    for x in doc["engines"]:
        assert FW.CANARY_ENGINE not in json.dumps(x) and "HostileQ" not in json.dumps(x), "the name of the folder of a program reached the page"
    # with no starter given (the program as it runs), the module finds the runner itself: gazewake.face_engine.start_engine_job, imported only when a program is to be started. Here that one function is
    # replaced by a fake (the real runner has its own tests): it must be the one that is called, with the file of the folder
    from gazewake import face_engine
    assert srv.post("/forget").status == 200
    seen_by_runner = []

    def fake_runner(request):
        seen_by_runner.append(request)
        return FW.FakeEngineJob(FW.Starter.default_result(), release=FW._SET)
    srv.mod.configure(opener=rd, threaded=False, now=lambda: GIVEN)                                  # no starter
    with mock.patch.object(face_engine, "start_engine_job", fake_runner):
        assert engine_confirm(srv).status == 200
        assert ok(srv, "ready")["can"]["start"] is True
        r = srv.post("/start")
        assert r.status == 200, (r.status, r.body[:160])
        assert len(seen_by_runner) == 1 and os.path.normcase(os.path.realpath(seen_by_runner[0].video_path)) == os.path.normcase(os.path.realpath(w.first())), "the runner of the program was not used"
        assert ok(srv, "done")["result"]["source"] == "program"


def chk_guards(kit):
    """Every write route: the Origin and the content type are checked before anything is done (a foreign page cannot confirm, withdraw, start, stop, attach or forget), size and method too."""
    w, srv, st, rd = kit.start()
    mark = ok(srv)["file"]["mark"]
    foreign = {"Content-Type": "application/json", "Origin": "http://evil.example"}
    for write in WRITES:
        body = json.dumps({"version": 1, "mark": mark, "reference": REFERENCE}) if write == "confirm" else "{}"
        problems = contract.check_write_route_guarded(lambda m, rel, b, h: srv.call(m, rel, body=b, headers=h), srv.rel("/" + write), srv.origin)
        assert problems == [], problems
    states = ("not confirmed", "confirmed", "numbers kept and attached")
    for step in states:
        if step == "confirmed":
            assert srv.confirm().status == 200
        elif step == "numbers kept and attached":
            assert srv.post("/start").status == 200 and srv.post("/attach").status == 200
        before, ids = srv.get("").body, face_ids(srv)
        for write in WRITES:
            r = srv.call("POST", srv.rel("/" + write), body=json.dumps({"version": 1, "mark": mark, "reference": REFERENCE}), headers=foreign)
            assert r.status == 403, (step, write, r.status)
        assert srv.get("").body == before and face_ids(srv) == ids, f"a request from another page changed something ({step})"
    wrong = {"Origin": srv.origin}
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "application/json; charset=latin-1", "multipart/form-data; boundary=x", "application/jsonx", ""):
        for write in WRITES:
            h = {**wrong, **({"Content-Type": ctype} if ctype else {})}
            assert srv.call("POST", srv.rel("/" + write), body="{}", headers=h).status == 415, (ctype, write)
    assert srv.get("").json()["result"] is not None and face_ids(srv), "a request that was refused changed the numbers"
    for write in WRITES:
        assert srv.call("POST", srv.rel("/" + write), body=" " * 1_000_001, headers={"Content-Type": "application/json", "Origin": srv.origin}).status == 413, write
        r = srv.call("GET", srv.rel("/" + write))
        assert r.status == 405 and r.headers["allow"] == "POST", (write, r.status, r.headers.get("allow"))
    for read in ("", "/progress"):
        r = srv.call("POST", srv.rel(read), body="{}", headers={"Content-Type": "application/json", "Origin": srv.origin})
        assert r.status == 405 and "GET" in r.headers["allow"], (read, r.status)
    r = srv.call("POST", f"api/rec/{srv.rid}/export/face.csv", body="{}", headers={"Content-Type": "application/json", "Origin": srv.origin})
    assert r.status == 405 and "GET" in r.headers["allow"]
    assert srv.call("PUT", srv.rel("/start"), body="{}", headers={"Content-Type": "application/json", "Origin": srv.origin}).status == 405
    assert srv.call("DELETE", srv.rel(""), headers={"Origin": srv.origin}).status == 405


def chk_order(kit):
    """The body is read before the recording is looked up (a foreign page learns nothing about which recordings exist), an unknown recording is the ordinary 404 after it, and the folder is judged
    before the confirmation."""
    w, srv, st, rd = kit.start(with_folder=False)
    unknown = "0123456789abcdef"
    own = {"Content-Type": "application/json", "Origin": srv.origin}
    for write in WRITES:
        rel = srv.rel("/" + write, unknown)
        assert srv.call("POST", rel, body="{}", headers={"Content-Type": "application/json", "Origin": "http://evil.example"}).status == 403, write
        assert srv.call("POST", rel, body="{}", headers={"Origin": srv.origin, "Content-Type": "text/plain"}).status == 415, write
        assert srv.call("POST", rel, body="[]", headers=own).status == 400, write
        r = srv.call("POST", rel, body="{}" if write != "confirm" else json.dumps({"version": 1, "mark": "0" * 12, "reference": REFERENCE}), headers=own)
        assert r.status == 404, (write, r.status)
    for tail in ("", "/progress"):
        assert srv.get(tail, unknown).status == 404, tail
    assert srv.api(f"api/rec/{unknown}/export/face.csv").status == 404
    # a known recording: the shape of the body is judged first, then the folder, then the confirmation
    refusal(srv.post("/confirm", {"version": 1}), 400, "request_invalid", BAD_CONFIRM)
    refusal(srv.post("/confirm", {"version": 1, "mark": "0" * 12, "reference": REFERENCE}), 409, "no_file", NO_FILE)
    refusal(srv.post("/start"), 409, "no_file", NO_FILE)
    refusal(srv.post("/attach"), 409, "no_file", NO_FILE)
    refusal(download(srv), 409, "no_file", NO_FILE)
    assert srv.post("/revoke").status == 200 and srv.post("/cancel").status == 200 and srv.post("/forget").status == 200
    w.put(STEM + ".csv", table())
    refusal(srv.post("/start"), 412, "not_confirmed", NOT_CONFIRMED)
    assert srv.get("/progress").json() == api_face.NO_PROGRESS


def chk_bodies(kit):
    """Odd bodies are a plain 400, never a 500, and never change anything."""
    w, srv, st, rd = kit.start()
    doc = ok(srv)
    mark, ver = doc["file"]["mark"], doc["confirmation"]["version"]
    for write in WRITES:
        for raw in ("[]", "null", "1", '"x"', "true", '{"extra": 1}', '{"\\ud800": 1}', '{"path": "C:\\\\x.mp4"}'):
            refusal(srv.post("/" + write, raw=raw), 400, "request_invalid", BAD_BODY)
        for raw in ("", "{", "{}x", "NaN", '{"a": NaN}', '{"a": Infinity}', "\xff", "[" * 100_000, '{"a": ' + "9" * 5000 + "}"):
            r = srv.post("/" + write, raw=raw.encode("utf-8", "surrogatepass") if isinstance(raw, str) else raw)
            assert r.status in (400, 411), (write, raw[:20], r.status, r.body[:100])
            assert r.json()["error"] and "Traceback" not in r.text()
        r = srv.post("/" + write, raw=b'{"revision": "\xed\xa0\x80"}')                                  # a lone surrogate as raw bytes (not valid UTF-8)
        assert r.status == 400 and r.json()["error"], (write, r.status)
    good = {"version": ver, "mark": mark, "engine": None, "reference": REFERENCE, "licence_checked": False}
    variants = []
    for key in ("version", "mark", "reference"):
        variants.append({k: v for k, v in good.items() if k != key})
    for value in ("1", 1.0, True, None, [1], {"a": 1}):
        variants.append({**good, "version": value})
    for value in (12, None, mark.upper(), mark + "0", mark[:-1], "z" * 12, mark + "\n", "9" * 20000, "\u0000" + mark[1:]):
        variants.append({**good, "mark": value})
    for value in (12, None, ["Form 12"], {"a": 1}, True):
        variants.append({**good, "reference": value})
    for value in ("true", 1, 0, None, [True]):
        variants.append({**good, "licence_checked": value})
    for value in (5, "xyz", "ABCDEF12", "0123456789", True, ["0" * 8]):
        variants.append({**good, "engine": value})
    for variant in variants:
        refusal(srv.post("/confirm", variant), 400, "request_invalid", BAD_CONFIRM)
    for raw in ('{"version": 1e400, "mark": "%s", "reference": "Form 12"}' % mark, '{"version": -1e400, "mark": "%s", "reference": "Form 12"}' % mark,
                '{"version": %s, "mark": "%s", "reference": "Form 12"}' % ("9" * 5000, mark), '{"version": 1, "mark": "\\ud800", "reference": "Form 12"}',
                '{"version": 1, "mark": "%s", "reference": "Form 12", "revision": 1e400}' % mark):
        r = srv.post("/confirm", raw=raw)
        assert r.status in (400, 413), (raw[:60], r.status)
        assert r.json()["error"] and "Traceback" not in r.text(), raw[:60]
    for value in ("\ud800", "\u0000Form 12", "Form\u00a012", "F" * 5000, "\u0661\u0662\u0663", "Form 12\u202e"):         # the reference: a lone surrogate, NUL, other spaces, far too long, other digits, a direction mark
        r = srv.post("/confirm", raw=json.dumps({**good, "reference": value}, ensure_ascii=True).encode("ascii"))
        assert r.status in (400, 413), (repr(value)[:30], r.status, r.body[:100])
        assert r.json()["error"] and "Traceback" not in r.text()
    for value in (True, "1", 1.5, [1], {"a": 1}):
        for write, body in (("start", {}), ("attach", {}), ("forget", {}), ("confirm", good)):
            r = srv.post("/" + write, raw=json.dumps({**body, "revision": value}, allow_nan=True).encode("ascii"))
            assert (r.status, r.json().get("code")) == (400, "request_invalid"), (write, value, r.status, r.body[:100])
    for value in ("yes", 1, [], None):
        refusal(srv.post("/forget", {"confirm": value}), 400, "request_invalid", BAD_BODY)
    assert ok(srv, "needs_confirmation")["confirmation"]["given"] is False, "a malformed confirmation confirmed something"
    refusal(srv.post("/confirm", {**good, "version": 0}), 409, "confirmation_version")
    refusal(srv.post("/confirm", {**good, "version": -1}), 409, "confirmation_version")
    refusal(srv.post("/confirm", {**good, "version": 10 ** 29}), 409, "confirmation_version")
    assert st.requests == [] and not w.notes.exists() and rd.of(w.first())[1] <= rd.of(w.first())[0] * face.MAX_FINGERPRINT_BYTES


def chk_revision(kit):
    """The revision of the saved face data: a stale one is a conflict with the newest number, a wrong type is a bad request."""
    w, srv, st, rd = kit.start()
    assert ok(srv)["revision"] == 0
    body = {"version": 1, "mark": ok(srv)["file"]["mark"], "engine": None, "reference": REFERENCE, "licence_checked": False}
    refusal(srv.post("/confirm", {**body, "revision": 5}), 409, "revision_changed", REVISION_CHANGED)
    assert not w.notes.exists() and ok(srv)["confirmation"]["given"] is False, "a refused confirmation was saved"
    assert srv.post("/confirm", {**body, "revision": 0}).status == 200
    assert ok(srv, "ready")["revision"] == 1
    r = srv.post("/confirm", {**body, "revision": 0})
    assert refusal(r, 409, "revision_changed", REVISION_CHANGED).get("revision") == 1, "the conflict does not say which revision is the newest"
    refusal(srv.post("/start", {"revision": 0}), 409, "revision_changed", REVISION_CHANGED)
    refusal(srv.post("/start", {"revision": 7}), 409, "revision_changed", REVISION_CHANGED)
    assert srv.post("/start", {"revision": 1}).status == 200
    now = ok(srv, "done")["revision"]
    refusal(srv.post("/attach", {"revision": now + 1}), 409, "revision_changed")
    assert srv.post("/attach", {"revision": now}).status == 200 and face_ids(srv)
    refusal(srv.post("/forget", {"revision": now + 3}), 409, "revision_changed")
    assert face_ids(srv) and store_files(w), "a stale forget deleted something"
    assert srv.post("/forget", {"revision": now}).status == 200 and not face_ids(srv) and store_files(w) == []
    assert ok(srv, "needs_confirmation")["revision"] == 0
    # another window saved the SAME revision number with other content: a start or a forget that carries that revision is refused as well (the page never saw that content); the refusal clears it
    for write in ("start", "forget"):
        assert srv.post("/confirm", {**body, "reference": "Form 5 " + write, "revision": 0}).status == 200 and ok(srv, "ready")["revision"] == 1
        saved = next(w.notes.glob("face_????????????????.json"))
        other = json.loads(saved.read_text(encoding="utf-8"))
        other["confirmation"]["reference"] = "Form 99 " + write                                           # (a record that the gate has not met: one that it has met and ended stays ended)
        saved.write_text(json.dumps(other, indent=1), encoding="utf-8")
        assert other["revision"] == 1
        refusal(srv.post("/" + write, {"revision": 1}), 409, "revision_changed", REVISION_CHANGED)
        assert store_files(w) and json.loads(saved.read_text(encoding="utf-8"))["confirmation"]["reference"] == "Form 99 " + write, "a refused " + write + " changed the saved data"
        assert srv.get("").status == 200                                                                  # the page looks again: a read whose answer goes to a page shows it the other content
        again = srv.post("/" + write, {"revision": 1})
        assert again.json().get("code") != "revision_changed", "after the page was shown the new content, a " + write + " based on that revision is refused again"
        assert srv.post("/forget").status == 200 and store_files(w) == []
    for write in ("confirm", "start", "attach", "forget"):                                               # the routes that document a revision
        r = srv.post("/" + write, {**body, "revision": True} if write == "confirm" else {"revision": True})
        assert (r.status, r.json().get("code")) == (400, "request_invalid"), (write, r.status)
    refusal(srv.post("/cancel", {"revision": 0}), 400, "request_invalid", BAD_BODY)                      # cancel takes no field at all
    refusal(srv.post("/revoke", {"revision": 0}), 400, "request_invalid", BAD_BODY)                      # nor does revoke


def chk_numbers(kit):
    """The numbers end to end: a hand-worked table, a seeded one against the independent oracle, no number of a landmark, gaze or head anywhere, the shift of the Alignment tab, and face lines never
    reach the metrics, the segments or the table of the recording."""
    hand = [{"t": "0.000", "found": "1", "conf": "1.0", "r": ["1.0", "4.0"], "c": ["1"]}, {"t": "0.100", "found": "1", "conf": "0.5", "r": ["3.0", "2.0"], "c": ["0"]},
            {"t": "0.250", "found": "0", "conf": "1.0", "r": ["2.5", "2.5"], "c": ["1"]}, {"t": "0.450", "found": "1", "conf": "0.4999", "r": ["2.5", "2.5"], "c": ["1"]},
            {"t": "0.600", "found": "1", "conf": "0.9", "r": ["0.5", "0.25"], "c": ["1"]}]
    w, srv, st, rd = kit.start({STEM + ".csv": O.openface_csv(hand, (1, 12), (12,))})
    assert srv.confirm().status == 200 and srv.post("/start").status == 200
    doc = ok(srv, "done")
    assert doc["result"]["steps"] == 4 and doc["result"]["rows"] == 5 and doc["result"]["rows_usable"] == 3 and doc["result"]["bin_ms"] == 200, doc["result"]
    assert [s["id"] for s in doc["result"]["series"]] == ["face_au01_r_est", "face_au12_r_est", "face_au12_c_est", "face_usable_est"]
    assert srv.post("/attach").status == 200
    rows = csv_rows(download(srv).body)
    # bins: 0 [0.0, 0.2) holds t = 0.0 and 0.1 (both usable: the confidence 0.5 is enough); 0.25 is found = 0 and 0.45 has a confidence below one half: gaps, never zeros; 0.6 is a step of its own
    assert [r[0] for r in rows[1:]] == ["0.000", "200.000", "400.000", "600.000"], rows
    assert [r[2:6] for r in rows[1:]] == [["2.000", "3.000", "0.500", "1.000"], ["", "", "", "0.000"], ["", "", "", "0.000"], ["0.500", "0.250", "1.000", "1.000"]], [r[2:6] for r in rows[1:]]
    assert cf.check_csv_response(download(srv).headers, download(srv).body, rows=4) == []
    assert {r[-2] for r in rows[1:]} == {face_io.IMPORT_STAMP} and {r[-1] for r in rows[1:]} == {face.ESTIMATE_SENTENCE}, "the program and the note are on every row"
    assert [s["n_numbers"] for s in doc["result"]["series"]] == [2, 2, 2, 4] and (doc["result"]["series"][0]["min"], doc["result"]["series"][0]["max"]) == (0.5, 2.0)
    # a seeded table against the oracle (found = 0 and low-confidence stretches are gaps)
    kinds = (("dropout", 11), ("low_conf", 12), ("gappy", 13), ("ramp", 14), ("constant", 15), ("spikes", 16), ("all_nan", 17), ("one_row", 18), ("duplicates", 19), ("vfr", 20), ("late", 21),
             ("garbage", 22))
    for kind, seed in kinds:
        lines = O.signal_rows(kind, seed, 150, n_r=2, n_c=1)
        w, srv, st, rd = kit.start({STEM + ".csv": O.openface_csv(lines, (1, 12), (12,))})
        assert srv.confirm().status == 200, kind
        r = srv.post("/start")
        assert r.status == 200, (kind, r.status, r.body[:100])
        doc = srv.status()
        if doc["state"] == "failed":                                                                  # a table that holds nothing usable: a plain sentence, nothing kept
            assert doc["outcome"]["code"] in face.CODES and doc["outcome"]["text"] and doc["result"] is None and face_ids(srv) == [], (kind, doc["outcome"])
            refusal(srv.post("/attach"), 409, "no_result", NO_RESULT)
            refusal(download(srv), 409, "no_result", NO_RESULT)
            assert kind in ("all_nan", "one_row", "garbage"), f"{kind}: a table with usable numbers was refused: {doc['outcome']}"
            continue
        assert doc["state"] == "done", (kind, doc["state"])
        assert srv.post("/attach").status == 200, kind
        first, bins = O.oracle_bins(O.lines_for_oracle(lines, [(0, 5), (0, 5), (0, 1)], 2), [(0, 5), (0, 5), (0, 1)])
        steps, cols, share = O.expected_series(first, bins, 3)
        got = csv_rows(download(srv).body)[1:]
        assert [float(r[0]) for r in got] == [s * 200.0 for s in steps], kind
        for i, want in enumerate(cols + [share]):
            have = [float("nan") if r[2 + i] == "" else float(r[2 + i]) for r in got]
            assert O.same_numbers(have, want), (kind, i, have[:6], want[:6])
        if kind in ("dropout", "low_conf", "gappy"):
            assert any(r[2] == "" for r in got), f"{kind}: no gap was left where a step has no usable line"
        assert not any(r[2 + i] in ("nan", "NaN", "inf") for r in got for i in range(4)), kind
    # no landmark, gaze or head number anywhere: not in the file, not in the lines of the session, not in a note
    body = download(srv).body.decode("utf-8")
    head = body.split(chr(13) + chr(10))[0]
    assert O.CANARY_NUMBER not in body and "7777" not in body and not re.search(r"lmk|pose_|gaze_|eye_|p_scale|canary", body, re.I), "a number or a name of a landmark, gaze or head column reached the file"
    assert all(h.startswith("face_") or h in ("time_ms", "time_local", "program", "note") for h in [c.split(" [")[0] for c in head.lstrip(chr(0xFEFF)).split(",")]), head
    session = session_doc(srv)
    assert O.CANARY_NUMBER not in json.dumps(session) and "7777" not in json.dumps(session)
    for secret in (STEM, FW.CANARY_ENGINE, w.base.name, w.base.parent.name):
        assert secret not in json.dumps(session), f"the session holds {secret}"
    lines = [t for t in session["tracks"] if t["id"].startswith("face_")]
    assert [t["id"] for t in lines] == ["face_au01_r_est", "face_au12_r_est", "face_au12_c_est", "face_usable_est"] and all(t["group"] == "Face camera (estimated)" and t["source"] == "face camera" for t in lines), lines
    assert all("estimated" in t["label"].lower() for t in lines), [t["label"] for t in lines]
    assert len(face_notes(srv)) == 1 and face_notes(srv)[0] == face.session_note(GIVEN, None)
    # attached twice is the same as once; the lines are restricted: never in the metrics, the segments, the table or a comparison
    assert srv.post("/attach").status == 200 and len(face_ids(srv)) == 4 and len(face_notes(srv)) == 1
    for rel in ("metrics", "export/table.csv", "export/segments.csv"):
        r = srv.api(f"api/rec/{srv.rid}/{rel}")
        assert r.status == 200 and b"face_" not in r.body and b"Face camera" not in r.body and b"face camera" not in r.body, rel
    # the shift of the Alignment tab is applied to the file, and a shift saved before the numbers are attached again is applied after it
    a = srv.api(f"api/rec/{srv.rid}/alignment").json()
    assert any(s["source"] == "face camera" for s in a["sources"]), a
    r = srv.call("PUT", f"api/rec/{srv.rid}/alignment", body=json.dumps({"revision": a["revision"], "offsets_s": {"face camera": 2.5}}), headers={"Content-Type": "application/json", "Origin": srv.origin})
    assert r.status == 200, r.body
    shifted = csv_rows(download(srv).body)[1:]
    assert [float(r[0]) for r in shifted] == [s * 200.0 + 2500.0 for s in steps], "the shift is not applied to the file"
    assert srv.post("/forget").status == 200 and face_ids(srv) == []
    assert srv.confirm().status == 200 and srv.post("/start").status == 200 and srv.post("/attach").status == 200
    again = srv.api(f"api/rec/{srv.rid}/alignment").json()
    assert again["offsets_s"].get("face camera") == 2.5, again
    assert [float(r[0]) for r in csv_rows(download(srv).body)[1:]] == [s * 200.0 + 2500.0 for s in steps], "a shift saved before the attach is not applied after it"


def chk_forget(kit):
    """Forget (and revoke) delete the files, the lines and the note, and do so again without harm; the face file itself is never touched."""
    w, srv, st, rd = kit.start(no_home=True)
    assert not w.home.exists() and not w.notes.exists()
    for tail in ("/forget", "/forget", "/revoke", "/cancel"):
        assert srv.post(tail).status == 200, tail
    assert not w.home.exists() and not w.notes.exists(), "a forget made a folder"
    path = w.first()
    data, stat = path.read_bytes(), path.stat()
    assert srv.confirm().status == 200 and srv.post("/start").status == 200 and srv.post("/attach").status == 200
    assert len(store_files(w)) == 2 and len(face_ids(srv)) == 4 and len(face_notes(srv)) == 1
    assert ok(srv, "done")["can"]["forget"] is True
    for tail in ("/forget", "/forget"):
        r = srv.post(tail)
        assert r.status == 200, tail
        doc = ok(srv, "needs_confirmation")
        assert doc["result"] is None and doc["confirmation"]["given"] is False and doc["notice"] is None and doc["can"]["forget"] is False and doc["revision"] == 0, tail
        assert store_files(w) == [] and face_ids(srv) == [] and face_notes(srv) == [], (tail, store_files(w))
    assert (path.read_bytes(), path.stat().st_mtime_ns) == (data, stat.st_mtime_ns), "the face file of the owner was touched"
    # a damaged result is set aside and the notice says so; forget deletes that file as well
    assert srv.confirm().status == 200 and srv.post("/start").status == 200
    result = next(w.notes.glob("face_*_*.json"))
    result.write_bytes(b'{"not": "numbers"')
    doc = ok(srv)
    assert (doc["notice"] or {}).get("code") == "result_invalid" and doc["result"] is None and any(n.endswith(".bad") for n in store_files(w)), (doc["notice"], store_files(w))
    assert srv.post("/forget").status == 200
    assert store_files(w) == [], store_files(w)
    # revoke does the same
    assert srv.confirm().status == 200 and srv.post("/start").status == 200 and srv.post("/attach").status == 200
    assert srv.post("/revoke").status == 200 and store_files(w) == [] and face_ids(srv) == [] and face_notes(srv) == []


def chk_running(kit):
    """A reading that runs: no file is read while it runs, a second one is busy, a confirmation cannot be changed under it, forget stops it and keeps nothing; stop works on a program."""
    started, release = threading.Event(), threading.Event()
    holder = {}

    def hook(name):
        if name == "read":
            holder["job"] = srv.mod.current().jobs.current()
            started.set()
            assert holder["job"] is not None
            release.wait(60)
    w, srv, st, rd = kit.start(threaded=True, job_hook=hook, second=False)
    path = w.first()
    try:
        assert srv.confirm().status == 200
        barrier, results = threading.Barrier(6), []                                                   # six presses of the same button at once: ONE reading, five plain refusals

        def press():
            barrier.wait(60)
            r = srv.post("/start")
            results.append((r.status, r.json().get("code")))
        presses = [threading.Thread(target=press) for _ in range(6)]
        for th in presses:
            th.start()
        for th in presses:
            th.join(120)
        assert sorted(results, key=str) == sorted([(202, None)] + [(409, "busy")] * 5, key=str), results
        assert started.wait(60)
        assert sum(1 for t_ in threading.enumerate() if t_.name == face_io.THREAD_NAME) == 1, "more than one reading thread"
        doc = ok(srv, "running")
        assert doc["job"]["state"] == "running" and 0.0 <= doc["job"]["fraction"] < 1.0 and doc["can"]["cancel"] is True and doc["can"]["start"] is False and doc["can"]["attach"] is False
        assert doc["can"]["download"] is False and doc["can"]["forget"] is True and doc["can"]["revoke"] is True and doc["text"] == face.STATE_TEXT["running"]
        opens = rd.of(path)[0]
        for _ in range(3):
            assert srv.get("").status == 200 and srv.get("/progress").json()["state"] == "running"
        assert rd.of(path)[0] == opens, "a status request read a file while a reading ran"
        assert not store_files(w) or all(re.fullmatch(r"face_[0-9a-f]{16}(\.json)?", n) for n in store_files(w))
        refusal(srv.post("/start"), 409, "busy", BUSY)
        refusal(srv.post("/attach"), 409, "job_running", JOB_RUNNING)
        refusal(download(srv), 409, "job_running", JOB_RUNNING)
        body = {"version": 1, "mark": "0" * 12, "reference": REFERENCE}
        refusal(srv.post("/confirm", body), 409, "job_running", JOB_RUNNING)
    finally:
        release.set()
    assert srv.finish() is None
    doc = ok(srv, "done")
    assert doc["result"]["rows"] == 60, doc["result"]["rows"]
    assert srv.get("/progress").json()["state"] == "done" and srv.get("/progress").json()["fraction"] == 1.0, srv.get("/progress").json()
    # forget while a reading runs: it is stopped and keeps nothing, and nothing is attached afterwards
    started.clear()
    release2 = threading.Event()

    holder2 = {}

    def hook2(name):
        if name == "read":
            job = holder2["job"] = srv.mod.current().jobs.current()
            started.set()
            job.cancel_event.wait(60)
            release2.wait(60)
    srv.mod.configure(starter=st, opener=rd, job_hook=hook2, threaded=True, now=lambda: GIVEN)
    assert srv.post("/forget").status == 200
    assert srv.confirm().status == 200 and srv.post("/start").status == 202 and started.wait(60)
    release2.set()
    assert srv.post("/forget").status == 200
    assert holder2["job"].cancel_event.is_set() and holder2["job"].withdrawn, "forget did not tell the running job to stop"
    srv.finish()
    doc = ok(srv, "needs_confirmation")
    assert doc["result"] is None and doc["outcome"] is None and face_ids(srv) == [] and store_files(w) == [], (store_files(w), doc["outcome"])
    assert srv.get("/progress").json() == api_face.NO_PROGRESS, "a reading that was forgotten left an outcome"
    # a program is stopped by cancel: nothing is kept, there is a way forward
    ev = threading.Event()
    w, srv, st, rd = kit.start({"clip.mp4": video_bytes(6000)}, engine=True, threaded=True, make=lambda request: FW.FakeEngineJob(FW.Starter.default_result(), release=ev))
    try:
        assert engine_confirm(srv).status == 200
        assert srv.post("/start").status == 202
        doc = ok(srv, "running")
        assert srv.post("/cancel").status == 200
        srv.finish()
    finally:
        ev.set()
    doc = ok(srv, "cancelled")
    assert doc["outcome"] == {"state": "cancelled", "code": "cancelled", "text": face_io.sentence_of("cancelled"), "says": None}, doc["outcome"]
    assert doc["result"] is None and face_ids(srv) == [] and doc["can"]["start"] is True and doc["text"] == face_io.sentence_of("cancelled")
    refusal(srv.post("/attach"), 409, "no_result", NO_RESULT)
    assert srv.post("/cancel").status == 200, "stopping what does not run is a 200 as well"


def chk_first_run(kit):
    """A first run: neither the home folder nor the notes folder exists. Looking, withdrawing, forgetting and stopping make nothing; a confirmation makes only the saved record."""
    w, srv, st, rd = kit.start(no_home=True)
    assert not w.home.exists() and not w.notes.exists()
    ok(srv, "needs_confirmation")
    srv.get("/progress")
    for tail in ("/revoke", "/cancel", "/forget"):
        assert srv.post(tail).status == 200
    refusal(srv.post("/start"), 412, "not_confirmed")
    refusal(srv.post("/attach"), 412, "not_confirmed")
    refusal(download(srv), 412, "not_confirmed")
    assert not w.home.exists() and not w.notes.exists(), "a request that only looks made a folder"
    assert srv.confirm().status == 200
    assert not w.home.exists(), "the home folder was made"
    assert [n for n in store_files(w)] and all(re.fullmatch(r"face_[0-9a-f]{16}\.json", n) for n in store_files(w)), store_files(w)
    assert srv.post("/start").status == 200 and srv.post("/attach").status == 200
    assert all(re.fullmatch(r"face_[0-9a-f]{16}(_[0-9a-f]{8})?\.json", n) for n in store_files(w)) and not w.home.exists(), store_files(w)
    assert sorted(p.name for p in w.notes.iterdir() if not p.name.startswith("face_")) == [], "something else was made in the notes folder"
    assert srv.post("/forget").status == 200 and store_files(w) == []


def chk_leaks(kit):
    """Every answer holds a fixed sentence, never a path or a name: Kit.close judges every body of the add-on (also the file of numbers) for the canary file name, the canary program folder, the
    id of the recording, the secret address and anything shaped like a path or a traceback."""
    w, srv, st, rd = kit.start({STEM + ".csv": table(), STEM + "_lib.zip": b"PK"})
    doc = ok(srv)
    assert doc["state"] == "needs_confirmation" and [f["usable"] for f in doc["files"]] == [True, False], doc["files"]
    for f in doc["files"]:
        assert set(f) == cf.FILE_KEYS and STEM not in json.dumps(f), f
    w.put("nothing.csv", "")
    w.put("scene_copy.mp4", w.scene_video())
    ok(srv)
    assert srv.confirm().status == 200 and srv.post("/start").status == 200 and srv.post("/attach").status == 200
    ok(srv, "done")
    assert download(srv).status == 200
    srv.post("/confirm", {"version": 1, "mark": "0" * 12, "reference": REFERENCE})
    srv.post("/revoke")
    srv.post("/forget")
    w, srv, st, rd = kit.start({"clip.mp4": video_bytes(6000), STEM + ".mp4": video_bytes(7000, 8)}, engine=True)
    doc = ok(srv)
    assert doc["state"] == "several_files"
    for f in doc["files"]:
        assert set(f) == cf.FILE_KEYS
    st.make = lambda request: FW.FakeEngineJob(error=face.FaceError("engine_error"), release=FW._SET, says="the input could not be opened")
    (w.face / (STEM + ".mp4")).unlink()
    assert engine_confirm(srv).status == 200
    r = srv.post("/start")
    assert r.json()["outcome"]["says"] is not None
    for tail in ("", "/progress"):
        srv.get(tail)
    srv.post("/forget")


def chk_void_in_start(kit):
    """A job that ends in a void inside its own start (the file grew while it was read; the job runs inside the request, which is what a very fast job thread comes to) keeps the notice of the void."""
    seen = {}

    def hook(name):
        if name == "read" and not seen:
            seen["x"] = True
            w.first().write_bytes(w.first().read_bytes() + b"1,2,3\r\n")
    w, srv, st, rd = kit.start(job_hook=hook)
    assert srv.confirm().status == 200
    doc = srv.post("/start").json()
    assert doc["state"] == "needs_confirmation" and (doc["notice"] or {}).get("code") == "file_changed" and doc["notice"]["text"] == face.SENTENCES["file_changed"], doc.get("notice")
    assert not face_ids(srv) and store_files(w) == [], "a void left lines or files"


def chk_old_notice(kit):
    """An older notice (the saved numbers could not be read) is gone as soon as a reading has started, and is still there after a start that was refused (the reading that is already running)."""
    gate = {"hold": False}
    started, release = threading.Event(), threading.Event()

    def hook(name):
        if name == "read" and gate["hold"]:
            started.set()
            release.wait(60)
    w, srv, st, rd = kit.start(threaded=True, job_hook=hook)
    try:
        assert srv.confirm().status == 200 and srv.post("/start").status in (200, 202)
        assert srv.finish() is None
        ok(srv, "done")
        result = next(w.notes.glob("face_????????????????_????????.json"))
        result.write_bytes(b"{ cut off")                                                                   # numbers that cannot be read again
        doc = srv.get("").json()
        assert (doc["notice"] or {}).get("code") == "result_invalid" and doc["state"] == "ready", (doc["state"], doc.get("notice"))
        gate["hold"] = True
        answer = srv.post("/start")
        assert answer.status == 202 and answer.json()["notice"] is None, "the old notice is still shown by the reading that has just started"
        assert started.wait(60)
        name = next(n for n in store_files(w) if re.fullmatch(r"face_[0-9a-f]{16}\.json", n))
        key = name[len("face_"):-len(".json")]
        svc = srv.mod.current()
        svc.notices[key] = ("result_invalid", face.SENTENCES["result_invalid"])                           # an older notice, put there while the reading runs
        refusal(srv.post("/start"), 409, "busy", BUSY)
        assert svc.notices.get(key) == ("result_invalid", face.SENTENCES["result_invalid"]), "a start that was refused took the older notice away"
    finally:
        release.set()
    assert srv.finish() is None


def chk_delete_failed(kit):
    """A forget (or revoke) that cannot delete a saved file (another program holds it): the answer is the refusal delete_failed, never 'deleted'; the numbers are not served; the way forward stays; after
    a restart the withdrawn record is not valid again (the document was overwritten in place); and a later forget works when the program has let go."""
    def done_and_held(hold_blank=False):
        w, srv, st, rd = kit.start()
        assert srv.confirm().status == 200 and srv.post("/start").status in (200, 202)
        assert srv.status()["state"] == "done" and len(face_ids(srv)) == 4
        saved = sorted(p.name for p in w.notes.glob("face_*.json"))
        assert len(saved) == 2, saved
        key = next(re.fullmatch(r"face_([0-9a-f]{16})\.json", n).group(1) for n in saved if re.fullmatch(r"face_[0-9a-f]{16}\.json", n))
        store = face_io.shared_store(w.notes, key)

        def held(path):
            raise PermissionError(13, "in use by another program")
        store._unlink = held
        if hold_blank:
            store._blank = lambda name: False
        return w, srv, st, rd, store
    w, srv, st, rd, store = done_and_held()
    with mock.patch.object(face_io, "DELETE_BACKOFF_S", 0):
        r = srv.post("/forget", {})
    assert (r.status, r.json().get("code"), r.json().get("error")) == (409, "delete_failed", DELETE_FAILED), r.body[:200]
    assert len(list(w.notes.glob("face_*.json"))) == 2, "the files are still on the disk, and the answer said so"
    assert face_ids(srv) == [], "the numbers are not served meanwhile"
    doc = srv.status()
    assert (doc["state"], doc["result"], doc["confirmation"]["given"], doc["can"]["forget"]) == ("needs_confirmation", None, False, True), doc["can"]
    assert doc["notice"] == {"code": "delete_failed", "text": DELETE_FAILED}, doc["notice"]
    srv.close()                                                                                  # a restart: the memory of the withdrawal is gone; the record in the file must not be valid again
    srv2 = FW.Srv(kit, w, module=kit.mod, starter=st, opener=rd, threaded=False, now=lambda: GIVEN)
    doc = srv2.status()
    assert doc["state"] != "done" and (doc["confirmation"]["given"], doc["result"]) == (False, None), doc["state"]
    assert not any(doc["can"][k] for k in ("attach", "download", "start")), doc["can"]
    for r in (srv2.post("/attach"), download(srv2), srv2.post("/start")):
        assert (r.status, r.json().get("code")) == (412, "not_confirmed"), r.body[:200]
    assert face_ids(srv2) == []
    assert [p.stat().st_size for p in w.notes.glob("face_*_*.json")] == [0], "the numbers file was emptied in place"
    # nothing can even be overwritten: the answer still does not say 'deleted', the status keeps the notice (the withdrawn record that comes back from the disk is not 'the file changed'), and a
    # forget that comes after the other program let go deletes everything
    w, srv, st, rd, store = done_and_held(hold_blank=True)
    with mock.patch.object(face_io, "DELETE_BACKOFF_S", 0):
        r = srv.post("/revoke", {})                                                              # (revoke is a forget: the same code)
    assert (r.status, r.json().get("code")) == (409, "delete_failed"), r.body[:200]
    assert face_ids(srv) == []
    with mock.patch.object(face_io, "DELETE_BACKOFF_S", 0):
        doc = srv.status()
    assert doc["can"]["forget"] and doc["notice"] == {"code": "delete_failed", "text": DELETE_FAILED}, doc["notice"]
    store._unlink = os.unlink                                                                    # the other program lets go
    del store._blank
    r = srv.post("/forget", {})
    assert r.status == 200 and not list(w.notes.glob("face_*")), r.body[:200]
    doc = r.json()
    assert (doc["state"], doc["notice"], doc["can"]["forget"]) == ("needs_confirmation", None, False), doc["notice"]


CHECKS = {"status_documents": chk_status_documents, "gate": chk_gate, "swap_and_void": chk_swap_and_void, "scene_video": chk_scene_video, "engine": chk_engine, "guards": chk_guards,
          "order": chk_order, "bodies": chk_bodies, "revision": chk_revision, "numbers": chk_numbers, "forget": chk_forget, "running": chk_running, "first_run": chk_first_run,
          "leaks": chk_leaks, "void_in_start": chk_void_in_start, "old_notice": chk_old_notice, "delete_failed": chk_delete_failed}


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
# the same checks on copies with ONE deliberate fault each
# =====================================================================================================================
def module_of(source: str):
    module = types.ModuleType("gazewake.api_face_mutant")
    module.__dict__["__package__"] = "gazewake"
    exec(compile(source, "api_face_mutant.py", "exec"), module.__dict__)
    return module


class MutantCrashed(Exception):
    """The mutant made the server answer 5xx where the check did not expect a crash: the mutant is broken, it was not found."""


def run_on_mutant(needle: str, replacement: str, check, crash_ok: bool = False) -> None:
    """Put the routes of a mutated copy in place of the real ones, run `check` on a Kit of the mutated module, and put the real ones back whatever happens. The text to change is counted OUTSIDE
    the try that judges the check: a stale anchor is an error, never a mutant that was caught."""
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    saved, names = list(routes._ROUTES), set(routes.FEATURES)
    kit = None
    try:
        routes._ROUTES[:] = [r for r in saved if "/face" not in r.regex.pattern]
        module = module_of(SOURCE.replace(needle, replacement))
        kit = Kit(module)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)
            try:
                try:
                    check(kit)
                except AssertionError:
                    if kit.crashes() and not crash_ok:
                        raise MutantCrashed(f"the mutant crashed the server instead of being found: {kit.crashes()[:2]}") from None
                    raise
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


def route_head(route: str, *, with_entry: bool):
    """The first lines of the route function `route`: (the match, its signature line, the line that reads the body, the line that looks the recording up)."""
    m = re.search(r"(def " + route + r"\(req: Request\) -> Response:\n)(    (?:body = )?_body\([^\n]*\n)(    rid = _entry\(req\)\n)", SOURCE)
    assert m, route
    return m


def guard_drop(route: str) -> tuple:
    """A mutant whose route function `route` never reads the body (so it never checks the Origin and the content type)."""
    m = route_head(route, with_entry=True)
    return ("guards", m.group(0), m.group(1) + ("    body = {}\n" if m.group(2).lstrip().startswith("body =") else "    pass\n") + m.group(3))


def swap_body_and_entry(route: str) -> tuple:
    """A mutant that looks the recording up BEFORE it reads the body, in the route function `route`."""
    m = route_head(route, with_entry=True)
    return ("order", m.group(0), m.group(1) + m.group(3) + m.group(2))


def drop_lookup(route: str) -> tuple:
    """A mutant whose read route `route` takes the id from the address without asking whether the recording exists."""
    m = re.search(r"(def " + route + r"\(req: Request\) -> Response:\n)    rid = _entry\(req\)\n", SOURCE)
    assert m, route
    return ("order", m.group(0), m.group(1) + '    rid = req.params["rid"]\n', True)           # (a route that does not look the recording up crashes: that is the change)


def wrap(*lines: str) -> str:
    return "".join(line + "\n" for line in lines)


MUTATIONS = [
    # the states and the words of the status
    ("status_documents", '        state = "ready" if valid else "needs_confirmation"', '        state = "ready"'),
    ("gate", '"download": valid and have_numbers and not running}', '"download": valid and not running}'),                  # (the state "ready": confirmed, no numbers yet)
    ("gate", '"attach": valid and have_numbers and not running,', '"attach": valid and not running,'),
    ("status_documents", '    if face_io.recordings_share_folder(ctx.rid, req.entries):\n', '    if False:\n'),
    ("status_documents", '"hint": face.ALIGN_TEXT}', '"hint": face.RELOAD_NOTE}'),
    # the gate
    ("gate", '    _require(j)\n    entry = ctx.store.document()["result"]', '    entry = ctx.store.document()["result"]'),
    ("gate", 'seen_mark=mark, licence_checked=licence)', 'seen_mark=None, licence_checked=licence)'),
    ("gate", 'seen_mark=mark, licence_checked=licence)', 'seen_mark=mark, licence_checked=True)'),
    ("gate", '        if j.record is None or v is None or not v.valid:\n            _require(j)', '        if False:\n            _require(j)'),
    ("bodies", 'raise _refuse(400, BAD_CONFIRM_TEXT, "request_invalid")', 'raise _refuse(400, BAD_CONFIRM_TEXT, "reference_invalid")'),
    # what voids a confirmation
    ("swap_and_void", '    if v.void:\n        svc.drop(', '    if False:\n        svc.drop('),
    ("swap_and_void", '            ctx_store.delete_all()\n            self.remove_lines(ctx_store.key, session)', '            self.remove_lines(ctx_store.key, session)'),
    ("swap_and_void", '            self.remove_lines(ctx_store.key, session)\n            if rid is not None:\n                self.jobs.forget(rid)', '            if rid is not None:\n                self.jobs.forget(rid)'),
    ("swap_and_void", 'session=session or ctx.session, notice=(v.code, v.text))', 'session=session or ctx.session, notice=None)'),
    # the scene video
    ("scene_video", 'lambda: svc.scenes.snapshot(req.entries)', 'lambda: face_io.SceneSet((), (), ())'),
    # a recording that a program reads
    ("engine", '        if engine_id is None:\n', '        if False:\n'),
    ("gate", '    elif engine_id is not None:\n', '    elif False:\n'),
    ("engine", '        if not engine.check.usable:\n', '        if False:\n'),
    ("engine", '        if engine is None:\n            raise _from(Refusal("engine_unknown"))', '        if False:\n            raise _from(Refusal("engine_unknown"))', True),     # (a program that is not there: the route crashes)
    ("engine", 'starter=_runner(svc) if kind == "video" else None)', 'starter=None)'),                                                     # (no starter given: the runner of the program is the only source)
    ("engine", '    if svc.s.starter is not None:\n        return svc.s.starter\n    try:\n        if importlib.util.find_spec("gazewake.face_engine") is None:', '    if svc.s.starter is not None:\n        return svc.s.starter\n    try:\n        if True:'),
    # the guards and the order: one mutant for each write route
    *[guard_drop(r) for r in ("post_confirm", "post_revoke", "post_forget", "post_start", "post_cancel", "post_attach")],
    *[swap_body_and_entry(r) for r in ("post_confirm", "post_revoke", "post_forget", "post_start", "post_cancel", "post_attach")],
    drop_lookup("get_status"), drop_lookup("get_progress"), drop_lookup("get_csv"),
    # odd bodies
    ("bodies", '    if type(body) is not dict or set(body) - allowed:', '    if type(body) is not dict:'),
    ("bodies", 'MARK_RE.fullmatch(mark) is None', 'False'),
    ("bodies", 'type(reference) is not str', 'False'),
    ("bodies", 'type(licence) is not bool', 'False'),
    ("bodies", 'ENGINE_RE.fullmatch(engine_id) is not None', 'True'),
    ("bodies", 'type(version) is not int or', 'False or'),
    # the revision
    ("revision", '    if unseen or wanted != now:', '    if False:'),
    ("revision", '    if unseen or wanted != now:', '    if wanted != now:'),
    ("revision", '    now, unseen = ctx.store.look()', '    now, unseen = ctx.store.look()[0], False'),
    ("void_in_start", '    running = svc.jobs.job_of(rid)\n    return _answer(svc, req, ctx, 202 if running is job else 200)',
     '    with svc.mutex:\n        svc.notices.pop(ctx.key, None)\n    running = svc.jobs.job_of(rid)\n    return _answer(svc, req, ctx, 202 if running is job else 200)'),
    ("old_notice", '        held = svc.notices.pop(ctx.key, None)', '        held = None'),
    ("old_notice", '            svc.notices.setdefault(ctx.key, held)', '            pass'),
    # a forget that cannot delete a file
    ("delete_failed", '    if left:\n        raise _from(Refusal("delete_failed"))', '    if False:\n        raise _from(Refusal("delete_failed"))'),
    ("delete_failed", '"forget": record is not None or have_numbers or running or attached or doc["result"] is not None or bool(ctx.store.left_over), "download"', '"forget": record is not None or have_numbers or running or attached or doc["result"] is not None, "download"'),
    ("delete_failed", '            svc.notices[ctx.key] = ("delete_failed", face_io.sentence_of("delete_failed"))', '            pass'),
    ("delete_failed", '                notice = prior if ctx_store.left_over else None', '                pass'),
    ("delete_failed", '            if notice is not None and notice[0] == "confirmation_voided" and prior is not None and prior[0] == "delete_failed":', '            if False:'),
    ("revision", 'def post_revoke(req: Request) -> Response:\n    _body(req, set())', 'def post_revoke(req: Request) -> Response:\n    _body(req, {"revision"})'),
    ("revision", '    if type(wanted) is not int:', '    if False:'),
    ("revision", 'raise _refuse(409, face_io.sentence_of("revision_changed"), "revision_changed", revision=now)', 'raise _refuse(409, face_io.sentence_of("revision_changed"), "revision_changed")'),
    # the numbers
    ("numbers", 'shift_s=shift,', 'shift_s=0.0,'),
    ("numbers", 'alignment.attach_tracks(session, ctx.notes.folder, ctx.notes.key, tracks, source=face.SOURCE, ', 'session.add_tracks(tracks, source=face.SOURCE, '),
    ("numbers", 'note=face.session_note(record["given_utc"], entry.get("stamp")))', 'note=None)'),
    ("numbers", 'return Response.csv(data, CSV_NAME)', 'return Response.csv(data, os.path.basename(ctx.entry.zip_path))'),
    ("numbers", 'tracks = face_io.build_tracks(result)', 'tracks = face_io.build_tracks(result)\n            tracks = [t._replace(restricted=False) for t in tracks]'),
    # forget
    ("running", '        if rid is not None:\n            self.jobs.withdraw(rid)', '        if rid is not None:\n            pass'),
    ("running", '    svc.drop(ctx.store, ctx.rid, ctx.bkey, record, session=ctx.session)\n    if job is not None:', '    if job is not None:'),
    ("forget", '    _check_revision(body, ctx)\n    _forget(svc, ctx)\n    return _answer(svc, req, ctx)', '    _check_revision(body, ctx)\n    return _answer(svc, req, ctx)'),
    ("forget", '    ctx = _context(svc, req, rid)\n    _forget(svc, ctx)\n    return _answer(svc, req, ctx)', '    ctx = _context(svc, req, rid)\n    return _answer(svc, req, ctx)'),
    ("forget", '            svc.notices[ctx.key] = ("result_invalid", face.SENTENCES["result_invalid"])', '            pass'),
    # a reading that runs
    ("running", '    if svc.jobs.job_of(rid) is not None:\n        raise _from(Refusal("job_running"))\n    looked = _look(svc, req, ctx)', '    looked = _look(svc, req, ctx)'),
    ("running", '    if svc.jobs.job_of(ctx.rid) is not None:\n        raise _from(Refusal("job_running"))\n    looked = _look(svc, req, ctx)', '    looked = _look(svc, req, ctx)'),
    ("running", '        raise _from(Refusal("busy")) from None', '        raise _from(Refusal("job_running")) from None'),
    ("running", 'return _answer(svc, req, ctx, 202 if running is job else 200)', 'return _answer(svc, req, ctx, 200)'),
    ("running", '    svc.jobs.cancel(rid)\n', '    pass\n'),
    # a first run
    ("first_run", '    doc = ctx.store.document()\n    engines = face_io.discover_engines()\n    problem = None', '    doc = ctx.store.document()\n    ctx.store.folder.mkdir(parents=True, exist_ok=True)\n    engines = face_io.discover_engines()\n    problem = None'),
    ("first_run", '        raise HttpError(500, str(e) if isinstance(e, StoreError) else "GazeWake could not open the saved face data.") from None\n    return Ctx(',
     '        raise HttpError(500, str(e) if isinstance(e, StoreError) else "GazeWake could not open the saved face data.") from None\n    os.makedirs(os.path.join(os.environ.get("GAZEWAKE_HOME", "."), "face_engines"), exist_ok=True)\n    return Ctx('),
    # what must not leak
    ("leaks", 'else face_io.sentence_of(seen.code), "mark": mark}', 'else face_io.sentence_of(seen.code) + " (" + c.path + ")", "mark": mark}'),
    ("leaks", '"name": c.name or "A program that cannot be used"', '"name": e.folder'),
]


class Mutations(unittest.TestCase):
    """The checks of the routes are worth something only if they can fail."""

    def test_every_mutant_is_caught_by_an_assertion_of_the_check_named_for_it(self):
        names = {m[0] for m in MUTATIONS}
        self.assertTrue(names <= set(CHECKS), names - set(CHECKS))
        stale = [(m[0], m[1][:70]) for m in MUTATIONS if SOURCE.count(m[1]) != 1]
        self.assertEqual(stale, [], "the text to change must occur once in the source (a broken anchor must not count as a mutant that was caught)")
        for name, needle, replacement, *more in MUTATIONS:
            with self.subTest(f"{name}: {needle[:70]!r}"):
                try:
                    run_on_mutant(needle, replacement, CHECKS[name], bool(more and more[0]))
                except AssertionError:
                    continue                                                       # the check (or the judgement of the bodies that were seen) found the change
                except (SyntaxError, NameError, ImportError, MutantCrashed):
                    raise                                                          # the mutant itself is broken
                except Exception as e:                                             # noqa: BLE001 - a crash of the check is not a check that found the change
                    self.fail(f"the mutant broke the check {name!r} with {type(e).__name__}: {e}; make the check assert instead: {replacement[:60]!r}")
                self.fail(f"the check {name!r} did not notice the change {replacement[:60]!r}")

    def test_every_central_check_has_a_mutant(self):
        self.assertEqual(sorted(set(CHECKS) - {m[0] for m in MUTATIONS}), [], "a central check that no mutant is aimed at")

    def test_the_mutated_copy_is_cut_from_the_real_file_and_the_real_routes_are_back_afterwards(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "api_face.py").read_text(encoding="utf-8"))
        self.assertEqual(Path(api_face.__file__).resolve(), (ROOT / "gazewake" / "api_face.py").resolve())
        before = sorted(r.regex.pattern for r in routes._ROUTES)
        with self.assertRaises(AssertionError):
            run_on_mutant('return Response.csv(data, CSV_NAME)', 'return Response.csv(data, "x.csv")', chk_numbers)
        self.assertEqual(sorted(r.regex.pattern for r in routes._ROUTES), before)
        self.assertIn("face", routes.FEATURES)

    def test_a_stale_anchor_and_a_change_that_changes_nothing_are_refused_by_the_harness(self):
        with self.assertRaises(AssertionError) as caught:
            run_on_mutant("this text is nowhere in the module", "x", chk_gate)
        self.assertIn("must occur once", str(caught.exception))
        with self.assertRaises(AssertionError):
            run_on_mutant("CSV_NAME = ", "CSV_NAME = ", chk_gate)

    def test_a_mutant_that_merely_breaks_is_not_counted_as_caught(self):
        with self.assertRaises(MutantCrashed):                                   # (the server turns the NameError of the route into a 500: that is a crash, not a find)
            run_on_mutant('return Response.csv(data, CSV_NAME)', 'return Response.csv(data, NOT_DEFINED_ANYWHERE)', chk_numbers)


# =====================================================================================================================
# the words and the routes, pinned
# =====================================================================================================================
class Words(unittest.TestCase):
    def test_the_sentences_that_the_checks_pin_are_the_ones_of_the_modules(self):
        self.assertEqual(api_face.BAD_CONFIRM_TEXT, BAD_CONFIRM)
        self.assertEqual(api_face.NO_PROGRESS, {"version": 1, "state": "none", "fraction": 0.0, "rows": 0, "stopping": False, "code": None, "text": None, "says": None})
        self.assertEqual((api_face.CSV_NAME, api_face.ALIGNMENT_LABEL), ("face_estimates.csv", "Face camera (estimated)"))
        for code, text in (("not_confirmed", NOT_CONFIRMED), ("file_changed", FILE_CHANGED), ("engine_changed", ENGINE_CHANGED), ("confirmation_version", CONFIRMATION_VERSION),
                           ("licence_unchecked", LICENCE_UNCHECKED), ("scene_video", SCENE_VIDEO), ("zip_file", ZIP_FILE), ("confirmation_withdrawn", CONFIRMATION_WITHDRAWN)):
            self.assertEqual(face.SENTENCES[code], text, code)
        for code, text in (("several_recordings", SEVERAL_RECORDINGS), ("request_invalid", BAD_BODY), ("job_running", JOB_RUNNING), ("busy", BUSY), ("no_result", NO_RESULT),
                           ("revision_changed", REVISION_CHANGED), ("delete_failed", DELETE_FAILED), ("engine_required", ENGINE_REQUIRED), ("engine_not_needed", ENGINE_NOT_NEEDED), ("engine_unknown", ENGINE_UNKNOWN)):
            self.assertEqual(face_io.LOCAL[code][1], text, code)
        self.assertEqual((face.STATE_TEXT["no_file"], face.STATE_TEXT["several_files"], face.EXPERIMENTAL_TEXT), (NO_FILE, SEVERAL_FILES, EXPERIMENTAL))

    def test_every_string_of_the_module_passes_the_wording_lint_and_the_source_guard(self):
        import ast
        strings = [n.value for n in ast.walk(ast.parse(SOURCE)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertEqual(O.wording_problems(strings, where="api_face.py"), [])
        self.assertEqual(O.source_problems(SOURCE, "api_face.py"), [])
        self.assertNotIn("consent", SOURCE.lower())
        for sentence in (BAD_BODY, BAD_CONFIRM, JOB_RUNNING, NO_RESULT, BUSY, REVISION_CHANGED, ENGINE_REQUIRED, ENGINE_UNKNOWN, ENGINE_NOT_NEEDED):
            self.assertEqual(O.wording_problems(sentence), [], sentence)
            self.assertTrue(cf._sentence(sentence), sentence)

    def test_the_routes_are_exactly_these_and_the_module_registers_only_its_own_feature(self):
        rid = r"api/rec/(?P<rid>[0-9a-f]{16})"
        mine = sorted(r.regex.pattern for r in routes._ROUTES if "/face" in r.regex.pattern)
        self.assertEqual(mine, sorted([rid + "/face", rid + "/face/progress", rid + "/face/confirm", rid + "/face/revoke", rid + "/face/start", rid + "/face/cancel", rid + "/face/attach",
                                       rid + "/face/forget", rid + r"/export/face\.csv"]))
        methods = {r.regex.pattern.removeprefix(rid): r.methods for r in routes._ROUTES if "/face" in r.regex.pattern}
        self.assertEqual(sorted(k for k, v in methods.items() if v == ("POST",)), sorted("/face/" + w for w in WRITES))
        self.assertEqual(sorted(k for k, v in methods.items() if v == ("GET",)), ["/export/face\\.csv", "/face", "/face/progress"])
        self.assertIn("face", routes.FEATURES)

    def test_the_status_codes_of_the_refusals_are_never_403_or_404(self):
        for code, status in face.STATUS_OF_CODE.items():
            self.assertNotIn(status, (403, 404), code)
        for code, (status, text) in face_io.LOCAL.items():
            self.assertIn(status, (400, 409, 412, 413), code)
            self.assertNotIn(status, (403, 404), code)
            self.assertEqual(O.wording_problems(text), [], code)
        self.assertEqual(sorted({s for s in face.STATUS_OF_CODE.values()}), [400, 409, 412, 413])


# =====================================================================================================================
# things the draft does not (yet) do as its own documents say: each is pinned on its own and each is a report to the person who owns api_face.py
# =====================================================================================================================
class Findings(unittest.TestCase):
    """Each test here states what the document of the module (or the contract of the status) says. They were reports of defects found while the routes were judged; all are fixed, and each test
    now holds the plain statement (no wrapper): a defect that comes back fails it."""

    def kit_start(self, **kw):
        kit = Kit()
        self.addCleanup(kit.close)
        return kit.start(**kw)

    def test_the_file_of_the_status_has_the_documented_keys(self):
        w, srv, st, rd = self.kit_start()
        doc = srv.status()
        self.assertEqual(sorted(doc["file"]), sorted(cf.ONE_FILE_KEYS), "api_face.py documents {kind, size_bytes, modified, mark} for `file` (the entries of `files` also have usable and why_not)")
        self.assertEqual(cf.check_status(doc, state="needs_confirmation"), [])

    def test_a_confirmation_that_is_saved_over_another_windows_save_of_the_same_revision_is_a_conflict(self):
        """Another window saved a document with the SAME revision number but other content between the page's last look and its confirmation: the store's own rule is a conflict."""
        w, srv, st, rd = self.kit_start()
        body = {"version": 1, "mark": srv.status()["file"]["mark"], "engine": None, "reference": REFERENCE, "licence_checked": False}
        assert srv.post("/confirm", body).status == 200
        saved = next(w.notes.glob("face_????????????????.json"))
        doc = json.loads(saved.read_text(encoding="utf-8"))
        doc["confirmation"]["reference"] = "Form 99"
        self.assertEqual(doc["revision"], 1)
        saved.write_text(json.dumps(doc, indent=1), encoding="utf-8")                                   # what a second window could have written: revision 1, other content
        r = srv.post("/confirm", {**body, "reference": "Form 77", "revision": 1})
        self.assertEqual((r.status, r.json().get("code")), (409, "revision_changed"), r.body[:200])
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8"))["confirmation"]["reference"], "Form 99", "the other window's document was left as it was")

    def test_a_job_that_ends_in_a_void_inside_its_start_keeps_the_notice_of_the_void(self):
        """The job's own thread may end before post_start looks at the notices again: the notice of a void must survive that (here the job runs inside the request, which is the same thing)."""
        seen = {}

        def hook(name):
            if name == "read" and not seen:
                seen["x"] = True
                w.first().write_bytes(w.first().read_bytes() + b"1,2,3\r\n")
        w, srv, st, rd = self.kit_start(job_hook=hook)
        assert srv.confirm().status == 200
        doc = srv.post("/start").json()
        self.assertEqual(doc["state"], "needs_confirmation")
        self.assertEqual((doc["notice"] or {}).get("code"), "file_changed", "the notice of the void was dropped by the start that ran the job")

    def test_a_field_that_revoke_does_not_document_is_refused(self):
        """api_face.py documents `revoke {}`: a body with a `revision` (which the route would ignore) is not the shape it expects, as for cancel."""
        w, srv, st, rd = self.kit_start()
        r = srv.post("/revoke", {"revision": True})
        self.assertEqual((r.status, r.json().get("code")), (400, "request_invalid"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
