"""The routes of the face add-on (Phase 9, planned release 0.13.0), called "face" by the switch. EXPERIMENTAL: built and tested on made-up numbers only. Importing this module registers the routes
(see routes.py) and tells the page that the "face" feature exists. "face" is an OPTIONAL feature (features.OPTIONAL_FEATURE_MODULES): this module is imported only when GAZEWAKE_FEATURES or
features.txt names it, so with the switch off there is no route, no feature name, no console line, no thread, no folder listing and no file, and the files of the tab
(features.OPTIONAL_FEATURE_STATIC) answer 404. Switched on, importing it still starts nothing and reads nothing: the service is made on the FIRST REQUEST.

WHAT IT DOES. It turns ONE face file that the owner put in a folder called face_camera next to a recording's zip file into ordinary lines of NUMBERS: estimates of facial movement, one number
for every 0.2 s step, each series with its own scale. The file is a table that ANOTHER program wrote (a CSV in the style of the action-unit tables of OpenFace; GazeWake reads it by column names), or a
recording that a program the owner installed (<home>/face_engines/<folder>/engine.json) reads: GazeWake ships no such program and no model. The scene video is never an input. THE GATE: nothing is read
before the operator has confirmed, for this very file (and program), what face.CONFIRMATION_TEXT says (GazeWake cannot check it; it keeps the confirmation WITH the results, in the notes folder).
The pure parts are gazewake/face.py (parser, binner, gate, words) and gazewake/face_io.py (store, folder, programs, job); this module is the routes and the glue.

THE ROUTES (JSON; every POST reads its body FIRST with req.json(): the Origin 403, the content type 415 and the size 413 are the server's. A refusal of this feature is 400, 409, 412 or 413 with
{"error": one plain sentence, "code": a short word}, never 403 or 404; an unknown recording in the address is the ordinary 404. A wrong method is the server's 405 with Allow.)

    GET  api/rec/<rid>/face               -> the status document (below). It lists the folder called face_camera (nothing else), reads at most 40,960 bytes of each file in it, the zip files of the
                                             library (fingerprints, kept) and the manifests of the programs. While a job of this recording runs it reads no file at all.
    POST api/rec/<rid>/face/confirm {"version": 1, "mark": "<12 hex>", "engine": null | "<8 hex>", "reference": "<form or file number>", "licence_checked": bool, "revision"?: n}
                                          -> the status document. `version` is face.CONFIRMATION_VERSION of the text that was shown, `mark` the mark of the file (a table: files' mark) or of the file AND
                                             program (a recording: the program's mark) that the status showed. 400 request_invalid / reference_invalid / engine_required / engine_not_needed, 409
                                             confirmation_version / file_changed / job_running / no_file / several_files / several_recordings / unreadable-and-refused codes / engine_unknown / engine_unusable /
                                             revision_changed, 412 licence_unchecked.
    POST api/rec/<rid>/face/revoke {}      -> the status document, after the confirmation was withdrawn, the job (if any) was stopped, the numbers and the saved record were deleted and the
                                             lines were taken out of the session. (revoke and forget do the same: a confirmation cannot outlive its numbers.)
    POST api/rec/<rid>/face/start {"revision"?: n}
                                          -> 202 with the status document (state "running"). 412 not_confirmed / licence_unchecked, 409 file_changed / engine_changed / confirmation_voided /
                                             confirmation_version / busy / no_engine, and the refusals of the file as for confirm.
    POST api/rec/<rid>/face/cancel {}      -> the status document. Asks the job to stop; nothing to stop is a 200 too.
    POST api/rec/<rid>/face/attach {"revision"?: n}
                                          -> the status document, after the saved numbers were put into the session as lines (restricted: they appear in the list of signals after the page is loaded again, unticked).
                                             412 not_confirmed (also: voided), 409 no_result / job_running and the refusals of the file.
    POST api/rec/<rid>/face/forget {"confirm"?: bool, "revision"?: n}
                                          -> the status document, after everything of this recording was deleted (idempotent; also while a job runs: it is stopped and keeps nothing).
    GET  api/rec/<rid>/face/progress       -> {"version": 1, "state": "none" | "running" | "done" | "failed" | "cancelled", "fraction": 0..1, "rows", "stopping", "code", "text", "says"}. Reads no file.
    GET  api/rec/<rid>/export/face.csv     -> the file of estimates (face_io.to_csv): needs a matching confirmation and numbers (412 / 409).

THE STATUS DOCUMENT  {"version": 1, "state": one of STATES, "text": sentence, "experimental", "revision", "problem": null | {"code", "text"}, "notice": null | {"code", "text"} (the earlier confirmation
was voided, the numbers were not valid), "caveats": the eight [{"id", "text"}], "notes": {"cannot_check", "fingerprint", "scene_limit", "engine_limit", "no_engine", "facs_review"}, "files": [{"kind",
"size_bytes", "modified", "usable", "why_not", "mark"}], "file": null | {"kind", "size_bytes", "modified", "mark"}, "engines": [{"id", "name", "version", "licence", "licence_class", "declared",
"usable", "why_not", "mark", "stamp_limit"}], "confirmation": {"version", "text", "licence_statement", "reference_hint", "given", "changed", "given_utc", "reference", "engine"}, "job": null | progress,
"outcome": null | {"state", "code", "text", "says"}, "result": null | {"source", "stamp", "analysed_utc", "rows", "rows_usable", "bin_ms", "steps", "duration_s", "notes", "attached", "series": [...]},
"alignment": {"source", "label", "hint"}, "reload_note", "limits", "can": {"confirm", "revoke", "start", "cancel", "attach", "forget", "download"}}.
No answer holds a path, a file name, the key or the id of the recording, the secret address, the name of a program's folder or a program's own words except as `says` (already prefixed 'The program
says' and cut): every sentence is fixed (face.SENTENCES, face.STATE_TEXT, face_io.LOCAL, the texts below). The page does not see the saved record's key.

THE ORDER OF THE REFUSALS (tests pin it): the body (Origin, content type, size, shape), the recording in the address (404), the files (several recordings in one folder, no file, several files, a file
that cannot be used or is a scene video or a zip file), the confirmation (412 / 409), the program, then the one place for a job (409 busy), then, inside the job's start, the opened handle
(file_changed, engine_changed, confirmation_withdrawn) and the scene exclusion once more. Nothing is read and no program is started before the last of them has passed.

WHEN A CONFIRMATION STOPS COUNTING (a swapped file, a changed description or file of a program, a changed text, a withdrawal): the saved record and the numbers are deleted, the lines are taken out
of every session that holds them, a running job is stopped and keeps nothing, and the earlier ones are remembered as voided. This is noticed ON CONTACT: by the next request of the face routes (the status
too), not by a watch on the folder. Until then the session may still show lines that were attached under the old confirmation. A saved result that cannot be read again is set aside (*.bad), its lines are taken out of
the session and the status says so (notice result_invalid): numbers that the program can no longer read are not served from memory either.

TESTS AND HARNESSES: configure(starter=..., opener=..., gate_hook=..., job_hook=..., threaded=..., now=...) replaces how the service is made, and close_all() ends it. The program itself never calls them.
"""
from __future__ import annotations

import datetime
import importlib.util
import os
import re
import threading
from collections import OrderedDict
from typing import NamedTuple

from . import alignment, annotations, face, face_io
from .annotations import Conflict, StoreError
from .face import FaceError
from .face_io import ERRORS, BusyError, Refusal
from .routes import HttpError, Request, Response, feature, route

feature("face")

RID = r"(?P<rid>[0-9a-f]{16})"
BASE = r"api/rec/" + RID + r"/face"
MARK_RE = re.compile(r"[0-9a-f]{12}")
ENGINE_RE = re.compile(r"[0-9a-f]{8}")
CSV_NAME = "face_estimates.csv"
NO_PROGRESS = {"version": 1, "state": "none", "fraction": 0.0, "rows": 0, "stopping": False, "code": None, "text": None, "says": None}
BAD_CONFIRM_TEXT = "To confirm, send the number of the confirmation text, the mark of the file that was shown, the form or file number and, for a recording that a program reads, the program."
STATES_PAGE = face.STATES                                                                # the states the page knows (several recordings in one folder is shown as several_files with a problem)
ALIGNMENT_LABEL = "Face camera (estimated)"
ONE_FILE_KEYS = ("kind", "size_bytes", "modified", "mark")                               # what the status says of THE file that a reading is about
DEAD_STAMP = face.EngineStamp("0" * 64, 0, 0, "unknown", "0" * 64)                       # stands for a program that is gone or cannot be stamped: it never equals a confirmed one


# ---------------------------------------------------------------------------------------------------------------------------------
# the one way to refuse
# ---------------------------------------------------------------------------------------------------------------------------------
def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    return HttpError(status, text, fields={"code": code, **more})


def _from(e) -> HttpError:
    """The HttpError of a FaceError or a Refusal: its fixed sentence, its code, its status."""
    return _refuse(e.status, str(e), e.code)


def _body(req: Request, allowed: set[str]) -> dict:
    """The JSON body of a POST (read FIRST: this call checks the Origin, the content type and the size), as an object with only the known fields."""
    body = req.json()
    if type(body) is not dict or set(body) - allowed:
        raise _from(Refusal("request_invalid"))
    return body


# ---------------------------------------------------------------------------------------------------------------------------------
# how the service is made (the seam of the tests)
# ---------------------------------------------------------------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Settings(NamedTuple):
    starter: object                 # starts a program: EngineRequest -> EngineJob; None = gazewake.face_engine.start_engine_job if that module exists
    opener: object                  # opener(path, "rb") -> a file object
    gate_hook: object               # None, or a function called with the name of each step of the gate
    job_hook: object                # None, or a function called with the name of each step of a job
    threaded: bool                  # False: a job runs inside the request that starts it
    now: object                     # () -> "YYYY-MM-DDTHH:MM:SSZ" (the time of a confirmation; the program's own clock is not read anywhere else)


def make_settings(starter=None, opener=None, gate_hook=None, job_hook=None, threaded: bool = True, now=None) -> Settings:
    return Settings(starter, opener or open, gate_hook, job_hook, bool(threaded), now or _utc_now)


_SETTINGS = make_settings()
_LOCK = threading.Lock()
_SERVICE: "_Service | None" = None


class Ctx(NamedTuple):
    """The recording a request is about: `rid`, its library entry, the annotation store (folder and key), the key of the gate, the FaceStore, the opened session and the real place of its folder."""
    rid: str
    entry: object
    notes: object
    key: str
    bkey: str
    store: face_io.FaceStore
    session: object
    place: str


class _Service:
    """The gate (ONE for the whole program: it is where the confirmations are kept), the jobs, the index of the library's scene videos and the lines that were attached. Made on the first request."""

    def __init__(self, settings: Settings):
        self.s = settings
        self.gate = face.Gate(settings.gate_hook)
        self.mutex = threading.RLock()                                  # the commit of a result, a confirmation that replaces one, and everything that deletes
        self.scenes = face_io.SceneIndex(opener=settings.opener)
        self.jobs = face_io.Jobs(self.gate, opener=settings.opener, starter=settings.starter, commit=self.commit, on_void=self.on_void, hook=settings.job_hook, threaded=settings.threaded)
        self.sessions: dict[str, list] = {}                             # store key -> the sessions that hold attached lines
        self.notices: dict[str, tuple] = {}                             # store key -> (code, sentence) of a voided confirmation
        self.summaries: OrderedDict = OrderedDict()                     # (folder, name, size, time) -> the summary of a saved result

    # ---- the lines
    def remove_lines(self, key: str, session=None) -> None:
        """Take the lines of the face camera out of every session that holds them (and out of `session`)."""
        with self.mutex:
            holders = self.sessions.pop(key, [])
        if session is not None and all(session is not s for s in holders):
            holders = holders + [session]
        for s in holders:
            s.remove_tracks(face.SOURCE)

    def attach(self, ctx: Ctx, result, record: dict, entry: dict) -> None:
        """Put the numbers into the session as lines (restricted, the note derived from the date of the confirmation) with the saved shift of the face camera, in ONE swap of the session (lines that
        were attached before are replaced in it): a reader never sees the lines without their shift, or no lines at all. Call with the mutex held."""
        session = ctx.session
        try:
            tracks = face_io.build_tracks(result)
            alignment.attach_tracks(session, ctx.notes.folder, ctx.notes.key, tracks, source=face.SOURCE, note=face.session_note(record["given_utc"], entry.get("stamp")))
        except ValueError:
            raise Refusal("save_failed") from None
        if all(session is not s for s in self.sessions.setdefault(ctx.key, [])):
            self.sessions[ctx.key].append(session)
        alignment.follow_file(session, ctx.notes.folder, ctx.notes.key)

    # ---- the end of a confirmation
    def drop(self, ctx_store: face_io.FaceStore, rid: str | None, bkey: str, record, *, session=None, notice: tuple | None = None) -> None:
        """Everything that belongs to a confirmation that is void or withdrawn: a running job is stopped (and keeps nothing), the gate remembers the record as voided, the saved record and numbers are
        deleted, the lines are taken out of the sessions. Idempotent. Does not wait for the job."""
        if rid is not None:
            self.jobs.withdraw(rid)
        self.gate.revoke(bkey, record)
        with self.mutex:
            ctx_store.delete_all()
            self.remove_lines(ctx_store.key, session)
            if rid is not None:
                self.jobs.forget(rid)
            prior = self.notices.get(ctx_store.key)
            if notice is not None and notice[0] == "confirmation_voided" and prior is not None and prior[0] == "delete_failed":
                notice = prior if ctx_store.left_over else None                  # (the record of a withdrawal that could not be finished came back from the disk: that is not a change of the file or the program)
            if notice is None:
                self.notices.pop(ctx_store.key, None)
            else:
                self.notices[ctx_store.key] = notice
            self.summaries.clear()

    def on_void(self, job, code: str) -> None:
        """A job found that the file or the program changed: drop everything (the job's own thread)."""
        ctx: Ctx = job.plan.context
        try:
            record = ctx.store.document()["confirmation"]
        except StoreError:
            record = None
        self.drop(ctx.store, job.plan.key, ctx.bkey, record, session=ctx.session, notice=(code, face_io.sentence_of(code)))

    def commit(self, job, result) -> None:
        """Keep a finished result (the job's thread, after Gate.verify): saved and attached under the mutex, which a withdrawal also takes, after the permit and `withdrawn` were looked at again. A
        withdrawal that comes later deletes what was written here."""
        ctx: Ctx = job.plan.context
        with self.mutex:
            if job.withdrawn or not job.permit.live():
                raise FaceError("confirmation_withdrawn")
            record = ctx.store.document()["confirmation"]
            if record is None or record.get("key") != ctx.bkey:
                raise FaceError("confirmation_withdrawn")
            engine = job.plan.engine
            stamp = face.engine_stamp_text(engine.check.manifest) if job.plan.kind == "video" else None
            name = ctx.store.write_result(job.fp.digest[:8], result)
            entry = {"file": name, "source": face_io.SOURCE_PROGRAM if job.plan.kind == "video" else face_io.SOURCE_TABLE, "stamp": stamp, "saved_utc": self.s.now()}
            ctx.store.replace(record, entry, None)
            ctx.store.remove_result_files(keep=name)
            self.summaries.clear()
            self.notices.pop(ctx.key, None)
            self.attach(ctx, result, record, entry)


def current() -> _Service:
    """The service of this run of the program (made on the first call)."""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = _Service(_SETTINGS)
        return _SERVICE


def close_all() -> None:
    """Stop the job, drop every confirmation in memory and every kept summary (tests; the program ends them by ending). Saved files are not touched."""
    global _SERVICE
    with _LOCK:
        service, _SERVICE = _SERVICE, None
    if service is not None:
        service.jobs.close()
    face_io.forget_stores()


def configure(*, starter=None, opener=None, gate_hook=None, job_hook=None, threaded: bool = True, now=None) -> None:
    """Replace how the service is made, after ending the one that exists. For tests and harnesses."""
    global _SETTINGS
    close_all()
    _SETTINGS = make_settings(starter, opener, gate_hook, job_hook, threaded, now)


def _runner(svc: _Service):
    """The starter of programs: the one given to configure(), else gazewake.face_engine.start_engine_job if that module exists (it is imported only here, when a program is to be started), else None."""
    if svc.s.starter is not None:
        return svc.s.starter
    try:
        if importlib.util.find_spec("gazewake.face_engine") is None:
            return None
        from . import face_engine
        return getattr(face_engine, "start_engine_job", None)
    except Exception:                                                                     # noqa: BLE001 - a runner that cannot be loaded is no runner
        return None


def _has_runner(svc: _Service) -> bool:
    if svc.s.starter is not None:
        return True
    try:
        return importlib.util.find_spec("gazewake.face_engine") is not None
    except Exception:                                                                     # noqa: BLE001
        return False


# ---------------------------------------------------------------------------------------------------------------------------------
# the recording of a request, and what is next to it
# ---------------------------------------------------------------------------------------------------------------------------------
def _entry(req: Request) -> str:
    rid = req.params["rid"]
    if rid not in req.registry.entries:
        raise HttpError(404)                    # an unknown recording in the address: the ordinary 404 (not a gate)
    return rid


def _context(svc: _Service, req: Request, rid: str) -> Ctx:
    entry = req.registry.entries[rid]
    session = req.session()
    notes = req.store()
    place = face_io.real_place(os.path.dirname(entry.zip_path))
    try:
        store = face_io.shared_store(notes.folder, notes.key)
    except (StoreError, ValueError) as e:
        raise HttpError(500, str(e) if isinstance(e, StoreError) else "GazeWake could not open the saved face data.") from None
    return Ctx(rid, entry, notes, notes.key, face_io.binding_key(notes.key, place), store, session, place)


def _look(svc: _Service, req: Request, ctx: Ctx) -> face_io.Looked:
    """The state of the folder called face_camera of this recording: lists it (unless several recordings share their folder: then nothing is read) and judges every file in it."""
    if face_io.recordings_share_folder(ctx.rid, req.entries):
        return face_io.Looked("several_files", None, (), None, "several_recordings")
    return face_io.look(os.path.dirname(ctx.entry.zip_path), lambda: svc.scenes.snapshot(req.entries), opener=svc.s.opener)


def _need_file(looked: face_io.Looked) -> face_io.Seen:
    """The one file that can be used, or a refusal that says what is wrong with the folder."""
    if looked.state == "found":
        return looked.chosen
    code = looked.problem or looked.state
    raise _refuse(face_io.status_of(code), face_io.sentence_of(code), code)


def _record_of(ctx: Ctx, doc: dict):
    """The saved confirmation, if it is the confirmation of THIS folder (a record of another folder is nobody's business here), else None."""
    record = doc["confirmation"]
    return record if isinstance(record, dict) and record.get("key") == ctx.bkey else None


def _binding_for(svc: _Service, ctx: Ctx, record, seen: face_io.Seen, engines) -> tuple[face.Binding, "face_io.EngineInfo | None"]:
    """The binding of the file as it is now (and, for a record made for a program, of that program as it is now). A program that is gone, changed or cannot be stamped gives DEAD_STAMP, which equals
    no confirmed one: the gate then answers engine_changed."""
    engine_rec = record.get("engine") if isinstance(record, dict) else None
    if not isinstance(engine_rec, dict):
        return face.Binding(ctx.bkey, seen.fp, None), None
    want = engine_rec.get("manifest")
    match = next((e for e in engines if e.check.usable and face.manifest_hash(e.check.manifest) == want), None)
    if match is None:
        return face.Binding(ctx.bkey, seen.fp, DEAD_STAMP), None
    try:
        handles, stamp = face_io.open_stamp(match, svc.s.opener)
    except ERRORS:
        return face.Binding(ctx.bkey, seen.fp, DEAD_STAMP), None
    face_io.close_all_quietly(handles)
    return face.Binding(ctx.bkey, seen.fp, stamp), match


class Judged(NamedTuple):
    verdict: "face.Verdict | None"
    record: dict | None
    binding: "face.Binding | None"
    engine: "face_io.EngineInfo | None"
    foreign: bool


def _judge(svc: _Service, ctx: Ctx, doc: dict, seen: "face_io.Seen | None", engines, session=None) -> Judged:
    """The gate's verdict on the saved record for the file as it is now. A verdict that ends the confirmation (void) has its effects done here: the saved record and the numbers are deleted, the
    lines are taken out of the session, the gate remembers it. No file: no verdict (nothing is changed)."""
    record = _record_of(ctx, doc)
    foreign = doc["confirmation"] is not None and record is None
    if seen is None or record is None:
        return Judged(None, record, None, None, foreign)
    binding, engine = _binding_for(svc, ctx, record, seen, engines)
    v = svc.gate.verdict(ctx.bkey, record, binding)
    if v.void:
        svc.drop(ctx.store, ctx.rid, ctx.bkey, record, session=session or ctx.session, notice=(v.code, v.text))
        record = None
    return Judged(v, record, binding, engine, foreign)


def _require(j: Judged) -> None:
    """Refuse (412 / 409 with the gate's sentence) unless the verdict says that the confirmation applies."""
    if j.record is None and j.verdict is None:
        raise _from(FaceError("not_confirmed"))
    v = j.verdict
    if v is None or not v.valid:
        code = v.code if v is not None and v.code else "not_confirmed"
        raise _from(FaceError(code))


def _check_revision(body: dict, ctx: Ctx) -> None:
    wanted = body.get("revision")
    if wanted is None:
        return
    if type(wanted) is not int:
        raise _from(Refusal("request_invalid"))
    now, unseen = ctx.store.look()                                                           # (one look inside a write: another window may have saved the SAME revision number with other content, which this page never saw)
    if unseen or wanted != now:
        raise _refuse(409, face_io.sentence_of("revision_changed"), "revision_changed", revision=now)


def _put_back(svc: "_Service", ctx: Ctx, held) -> None:
    """A notice taken out for a start that did not happen is still true: it goes back (unless a newer one was written meanwhile)."""
    if held is not None:
        with svc.mutex:
            svc.notices.setdefault(ctx.key, held)


# ---------------------------------------------------------------------------------------------------------------------------------
# the documents
# ---------------------------------------------------------------------------------------------------------------------------------
def _file_doc(seen: face_io.Seen, bkey: str) -> dict:
    c = seen.cand
    mark = face.Binding(bkey, seen.fp, None).mark() if seen.fp is not None and c.kind == "table" and seen.code is None else None
    return {"kind": c.kind, "size_bytes": max(0, c.size), "modified": face_io.modified_text(c.mtime_ns) if not c.network else None, "usable": seen.code is None,
            "why_not": None if seen.code is None else face_io.sentence_of(seen.code), "mark": mark}


def _engine_docs(svc: _Service, ctx: Ctx, engines, chosen: "face_io.Seen | None") -> list:
    out = []
    for e in engines:
        c = e.check
        mark = None
        if c.usable and chosen is not None and chosen.cand.kind == "video" and chosen.fp is not None:
            mark = face_io.engine_mark(e, ctx.bkey, chosen.fp, svc.s.opener)
        out.append({"id": e.id, "name": c.name or "A program that cannot be used", "version": c.version or "", "licence": c.licence or "", "licence_class": c.licence_class or "unknown",
                    "declared": face.DECLARED_TEXT, "usable": c.usable, "why_not": c.why_not, "mark": mark, "stamp_limit": face.stamp_limit(c.manifest) if c.usable else None})
    return out


def _summary_of(svc: _Service, ctx: Ctx, doc: dict):
    """(summary or None, doc): the summary of the saved numbers. A result file that cannot be used is set aside, the entry is taken out of the document, and `svc.notices` says so."""
    entry = doc["result"]
    if entry is None:
        return None, doc
    path = ctx.store.folder / entry["file"]
    try:
        st = os.stat(path)
        key = (str(ctx.store.folder), entry["file"], st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    with svc.mutex:
        cached = svc.summaries.get(key) if key else None
    if cached is not None:
        return cached, doc
    result = ctx.store.read_result(entry["file"])
    if result is None:
        with svc.mutex:
            doc2 = ctx.store.document()
            if doc2["result"] is not None and doc2["result"]["file"] == entry["file"]:
                ctx.store.replace(doc2["confirmation"], None, None)
            svc.remove_lines(ctx.key, ctx.session)                                              # numbers that cannot be read again are not served from memory either
            svc.notices[ctx.key] = ("result_invalid", face.SENTENCES["result_invalid"])
        return None, ctx.store.document()
    summary = face_io.result_summary(result)
    with svc.mutex:
        if key:
            svc.summaries[key] = summary
            while len(svc.summaries) > 8:
                svc.summaries.popitem(last=False)
    return summary, doc


def _attached(ctx: Ctx) -> bool:
    return any(t.source == face.SOURCE for t in ctx.session.tracks)


def _outcome_doc(o) -> dict | None:
    if o is None:
        return None
    return {"state": o.state, "code": o.code, "text": face_io.sentence_of(o.code) if o.code else None, "says": o.says}


def _status(svc: _Service, req: Request, ctx: Ctx) -> dict:
    job = svc.jobs.job_of(ctx.rid)
    doc = ctx.store.document()
    engines = face_io.discover_engines()
    problem = None
    seen = None
    looked = None
    if job is not None:                                                                       # a job runs: no file is read
        state, file_doc, files = "running", dict(job.facts), []
        record = _record_of(ctx, doc)
        j = Judged(None, record, None, None, False)
        valid = record is not None
    else:
        looked = _look(svc, req, ctx)
        seen = looked.chosen
        files = [_file_doc(s, ctx.bkey) for s in looked.seen]
        if looked.state != "found":
            state = looked.state if looked.state in STATES_PAGE else "unreadable"
            code = looked.problem
            if code is not None:
                problem = {"code": code, "text": face_io.sentence_of(code)}
            file_doc = None
            j = Judged(None, _record_of(ctx, doc), None, None, doc["confirmation"] is not None and _record_of(ctx, doc) is None)
            valid = False
        else:
            file_doc = {k: v for k, v in _file_doc(seen, ctx.bkey).items() if k in ONE_FILE_KEYS}                       # (`files` says more of each file: whether it can be used, and why not)
            j = _judge(svc, ctx, doc, seen, engines)
            valid = j.verdict is not None and j.verdict.valid
            doc = ctx.store.document() if j.verdict is not None and j.verdict.void else doc
            state = "ready" if valid else "needs_confirmation"
    summary = None
    if valid or (job is not None and doc["result"] is not None):
        summary, doc = _summary_of(svc, ctx, doc)
    outcome = None
    if job is None and valid:
        outcome = svc.jobs.outcome_of(ctx.rid, seen.fp)
        if outcome is not None and outcome.state in ("failed", "cancelled"):
            state = outcome.state
        elif summary is not None:
            state = "done"
        else:
            outcome = None
    attached = _attached(ctx)
    if not valid and job is None and attached and looked is not None and looked.state == "found":
        svc.remove_lines(ctx.key, ctx.session)                                                # lines of a confirmation that does not apply are not served
        attached = False
    chosen_kind = (file_doc or {}).get("kind")
    usable_engines = [e for e in engines if e.check.usable]
    text = problem["text"] if problem is not None else face.STATE_TEXT.get(state, face.STATE_TEXT["unreadable"])
    if outcome is not None and outcome.code:
        text = face_io.sentence_of(outcome.code)
    elif state == "needs_confirmation" and chosen_kind == "video" and not usable_engines:
        text = face.NO_ENGINE_TEXT
    record = j.record
    given = valid or (job is not None and record is not None)
    engine_id = None
    if record is not None and isinstance(record.get("engine"), dict):
        want = record["engine"].get("manifest")
        engine_id = next((e.id for e in engines if e.check.usable and face.manifest_hash(e.check.manifest) == want), None)
    can_start_video = chosen_kind != "video" or (j.engine is not None and _has_runner(svc))
    running = job is not None
    have_numbers = summary is not None
    can = {"confirm": state == "needs_confirmation" and seen is not None and (chosen_kind == "table" or bool(usable_engines)),
           "revoke": given or running, "start": state in ("ready", "done", "failed", "cancelled") and valid and can_start_video, "cancel": running and not job.stopping(),
           "attach": valid and have_numbers and not running, "forget": record is not None or have_numbers or running or attached or doc["result"] is not None or bool(ctx.store.left_over), "download": valid and have_numbers and not running}
    result_doc = None
    if summary is not None and doc["result"] is not None:
        entry = doc["result"]
        result_doc = {"source": entry["source"], "stamp": entry["stamp"], "analysed_utc": entry["saved_utc"], "attached": attached, **summary}
    foreign = j.foreign
    notice = svc.notices.get(ctx.key)
    return {"version": 1, "state": state, "text": text, "experimental": face.EXPERIMENTAL_TEXT, "revision": doc["revision"], "problem": problem,
            "notice": None if notice is None else {"code": notice[0], "text": notice[1]}, "caveats": face.caveats(),
            "notes": {"cannot_check": face.CANNOT_CHECK_TEXT, "fingerprint": face.FINGERPRINT_NOTE, "scene_limit": face.SCENE_LIMIT_TEXT, "engine_limit": face.ENGINE_LIMIT_TEXT,
                      "no_engine": face.NO_ENGINE_TEXT, "facs_review": None if face.FACS_REVIEWED else face.FACS_REVIEW_NOTE},
            "files": files, "file": file_doc, "engines": _engine_docs(svc, ctx, engines, seen),
            "confirmation": {"version": face.CONFIRMATION_VERSION, "text": face.CONFIRMATION_TEXT, "licence_statement": face.LICENCE_STATEMENT, "reference_hint": face.REFERENCE_HINT,
                             "given": given, "changed": foreign, "given_utc": record.get("given_utc") if given and record else None,
                             "reference": record.get("reference") if given and record else None, "engine": engine_id if given else None},
            "job": job.progress_doc() if job is not None else None, "outcome": _outcome_doc(outcome), "result": result_doc,
            "alignment": {"source": face.SOURCE, "label": ALIGNMENT_LABEL, "hint": face.ALIGN_TEXT}, "reload_note": face.RELOAD_NOTE, "limits": face.limits(), "can": can}


def _answer(svc: _Service, req: Request, ctx: Ctx, status: int = 200) -> Response:
    return Response.json(_status(svc, req, ctx), status)


# ---------------------------------------------------------------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", BASE)
def get_status(req: Request) -> Response:
    rid = _entry(req)
    svc = current()
    return _answer(svc, req, _context(svc, req, rid))


@route("GET", BASE + r"/progress")
def get_progress(req: Request) -> Response:
    rid = _entry(req)
    return Response.json(current().jobs.progress_of(rid) or NO_PROGRESS)


@route("POST", BASE + r"/confirm")
def post_confirm(req: Request) -> Response:
    body = _body(req, {"version", "mark", "engine", "reference", "licence_checked", "revision"})          # FIRST
    rid = _entry(req)
    version, mark, engine_id, reference, licence = body.get("version"), body.get("mark"), body.get("engine"), body.get("reference"), body.get("licence_checked", False)
    if (type(version) is not int or type(mark) is not str or MARK_RE.fullmatch(mark) is None or type(reference) is not str or type(licence) is not bool
            or not (engine_id is None or (type(engine_id) is str and ENGINE_RE.fullmatch(engine_id) is not None))):
        raise _refuse(400, BAD_CONFIRM_TEXT, "request_invalid")
    svc = current()
    ctx = _context(svc, req, rid)
    if svc.jobs.job_of(rid) is not None:
        raise _from(Refusal("job_running"))
    looked = _look(svc, req, ctx)
    seen = _need_file(looked)
    _check_revision(body, ctx)
    engine = stamp = None
    if seen.cand.kind == "video":
        if engine_id is None:
            raise _from(Refusal("engine_required"))
        engine = next((e for e in face_io.discover_engines() if e.id == engine_id), None)
        if engine is None:
            raise _from(Refusal("engine_unknown"))
        if not engine.check.usable:
            raise _refuse(409, engine.check.why_not, "engine_unusable")
        try:
            handles, stamp = face_io.open_stamp(engine, svc.s.opener)
        except FaceError as e:
            raise _from(e) from None
        face_io.close_all_quietly(handles)
    elif engine_id is not None:
        raise _from(Refusal("engine_not_needed"))
    try:
        face_io.check_scene(seen.cand.place, seen.fp, looked.scenes)                           # (once more, at the confirmation)
        binding = face.Binding(ctx.bkey, seen.fp, stamp)
        record = svc.gate.confirm(binding, version, reference, svc.s.now(), seen_mark=mark, licence_checked=licence)
    except ERRORS as e:
        raise _from(e) from None
    try:
        with svc.mutex:
            doc = ctx.store.document(serve=False)
            old = doc["confirmation"]
            same =isinstance(old, dict) and old.get("key") == record["key"] and old.get("file") == record["file"] and old.get("engine") == record["engine"]
            ctx.store.replace(record, doc["result"] if same else None, body.get("revision"))
            if not same:
                ctx.store.remove_result_files()
                svc.remove_lines(ctx.key, ctx.session)
                svc.summaries.clear()
            svc.jobs.forget(rid)
            svc.notices.pop(ctx.key, None)
    except Conflict as c:
        svc.gate.revoke(ctx.bkey, record)
        raise _refuse(409, face_io.sentence_of("revision_changed"), "revision_changed", revision=c.revision) from None
    except (StoreError, ValueError) as e:
        svc.gate.revoke(ctx.bkey, record)
        raise HttpError(500, str(e) if isinstance(e, StoreError) else "GazeWake could not save the confirmation.") from None
    return _answer(svc, req, ctx)


@route("POST", BASE + r"/revoke")
def post_revoke(req: Request) -> Response:
    _body(req, set())                                                                                 # FIRST
    rid = _entry(req)
    svc = current()
    ctx = _context(svc, req, rid)
    _forget(svc, ctx)
    return _answer(svc, req, ctx)


@route("POST", BASE + r"/forget")
def post_forget(req: Request) -> Response:
    body = _body(req, {"confirm", "revision"})                                                        # FIRST
    rid = _entry(req)
    if "confirm" in body and type(body["confirm"]) is not bool:
        raise _from(Refusal("request_invalid"))
    svc = current()
    ctx = _context(svc, req, rid)
    _check_revision(body, ctx)
    _forget(svc, ctx)
    return _answer(svc, req, ctx)


def _forget(svc: _Service, ctx: Ctx) -> None:
    """Withdraw the confirmation and delete everything (see _Service.drop). A running job is stopped; the call waits a little for it to end (not for ever: the job keeps nothing either way). When a
    saved file could not be deleted (another program holds it) the lines are gone and the record is void all the same, but the answer is the refusal delete_failed (409): the page never hears
    'deleted' of data that are still on the disk."""
    job = svc.jobs.job_of(ctx.rid)
    record = ctx.store.document()["confirmation"]
    svc.drop(ctx.store, ctx.rid, ctx.bkey, record, session=ctx.session)
    if job is not None:
        job.done.wait(face_io.JOIN_S)
    with svc.mutex:                                                                                   # (a job that ended meanwhile may have written before it saw the withdrawal)
        ctx.store.delete_all()
        svc.remove_lines(ctx.key, ctx.session)
        svc.jobs.forget(ctx.rid)
        svc.notices.pop(ctx.key, None)
        left = ctx.store.left_over
        if left:
            svc.notices[ctx.key] = ("delete_failed", face_io.sentence_of("delete_failed"))                # (the status keeps saying it until a later delete works or a new confirmation is made)
    if left:
        raise _from(Refusal("delete_failed"))


@route("POST", BASE + r"/start")
def post_start(req: Request) -> Response:
    body = _body(req, {"revision"})                                                                   # FIRST
    rid = _entry(req)
    svc = current()
    ctx = _context(svc, req, rid)
    _check_revision(body, ctx)
    looked = _look(svc, req, ctx)
    seen = _need_file(looked)
    doc = ctx.store.document()
    engines = face_io.discover_engines()
    j = _judge(svc, ctx, doc, seen, engines)
    try:
        v = j.verdict
        if j.record is None or v is None or not v.valid:
            _require(j)
        face_io.check_scene(seen.cand.place, seen.fp, looked.scenes)
        permit = svc.gate.authorize(ctx.bkey, j.record, j.binding)
    except ERRORS as e:
        if getattr(e, "void", False):
            svc.drop(ctx.store, ctx.rid, ctx.bkey, j.record, session=ctx.session, notice=(e.code, str(e)))
        raise _from(e) from None
    kind = seen.cand.kind if seen.cand.kind in ("table", "video") else "table"
    plan = face_io.Plan(rid, ctx.bkey, kind, seen.cand.path, looked.folder, j.engine if kind == "video" else None, looked.scenes, str(ctx.store.folder),
                        {"kind": kind, "size_bytes": seen.cand.size, "modified": face_io.modified_text(seen.cand.mtime_ns), "mark": face.Binding(ctx.bkey, seen.fp, None).mark() if kind == "table" else None}, ctx)
    with svc.mutex:                                                                                   # (taken out BEFORE the job exists: the job may end in a void of its own before start returns, and that notice must stay)
        held = svc.notices.pop(ctx.key, None)
    try:
        job = svc.jobs.start(permit, plan, face.record_ident(j.record), starter=_runner(svc) if kind == "video" else None)
    except BusyError:
        svc.gate.end(permit)
        _put_back(svc, ctx, held)
        raise _from(Refusal("busy")) from None
    except ERRORS as e:
        if getattr(e, "void", False):
            svc.drop(ctx.store, ctx.rid, ctx.bkey, j.record, session=ctx.session, notice=(e.code, str(e)))
        else:
            _put_back(svc, ctx, held)
        raise _from(e) from None
    running = svc.jobs.job_of(rid)
    return _answer(svc, req, ctx, 202 if running is job else 200)


@route("POST", BASE + r"/cancel")
def post_cancel(req: Request) -> Response:
    _body(req, set())                                                                                 # FIRST
    rid = _entry(req)
    svc = current()
    ctx = _context(svc, req, rid)
    svc.jobs.cancel(rid)
    return _answer(svc, req, ctx)


def _numbers(svc: _Service, req: Request, ctx: Ctx):
    """(result, entry, record) for a request that hands the numbers out: no job runs, the file is there and matches the confirmation, and there are numbers."""
    if svc.jobs.job_of(ctx.rid) is not None:
        raise _from(Refusal("job_running"))
    looked = _look(svc, req, ctx)
    seen = _need_file(looked)
    doc = ctx.store.document()
    j = _judge(svc, ctx, doc, seen, face_io.discover_engines())
    _require(j)
    entry = ctx.store.document()["result"]
    result = None if entry is None else ctx.store.read_result(entry["file"])
    if result is None:
        raise _from(Refusal("no_result"))
    return result, entry, j.record


@route("POST", BASE + r"/attach")
def post_attach(req: Request) -> Response:
    body = _body(req, {"revision"})                                                                   # FIRST
    rid = _entry(req)
    svc = current()
    ctx = _context(svc, req, rid)
    _check_revision(body, ctx)
    result, entry, record = _numbers(svc, req, ctx)
    try:
        with svc.mutex:
            svc.attach(ctx, result, record, entry)
    except ERRORS as e:
        raise _from(e) from None
    return _answer(svc, req, ctx)


@route("GET", r"api/rec/" + RID + r"/export/face\.csv")
def get_csv(req: Request) -> Response:
    rid = _entry(req)
    svc = current()
    ctx = _context(svc, req, rid)
    result, entry, record = _numbers(svc, req, ctx)
    try:
        shift = alignment.shared_store(ctx.notes.folder, ctx.notes.key).offsets().get(face.SOURCE, 0.0)
    except (StoreError, ValueError) as e:
        raise HttpError(500, str(e)) from None
    try:
        data = face_io.to_csv(result, stamp=entry["stamp"], shift_s=shift, start_ns=ctx.session.neon.start_ns, tz=ctx.session.tz)
    except (OverflowError, ValueError):
        raise _refuse(400, face.SENTENCES["time_out_of_range"], "time_out_of_range") from None
    return Response.csv(data, CSV_NAME)
