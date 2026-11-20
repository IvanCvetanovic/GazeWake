"""The routes of the sound-estimate add-on, called "voice" by the switch (Phase 8, planned release 0.12.0). EXPERIMENTAL: built and tested on made-up sound only. Importing this module
registers the routes (see routes.py) and tells the page that the "voice" feature exists. "voice" is an OPTIONAL feature (features.OPTIONAL_FEATURE_MODULES): this module is imported only when
GAZEWAKE_FEATURES or features.txt names it, so with the switch off there is no route, no feature name, no console line, no thread, no folder listing and no file, and the files of the tab
(features.OPTIONAL_FEATURE_STATIC) answer 404. Switched on, importing it still starts nothing and reads nothing: the service is made on the FIRST REQUEST.

WHAT IT DOES. It analyses ONE sound file that the owner put in a folder called voice next to a recording's zip file, and returns NUMBERS only: three estimates for every 0.2 s step (the sound
level, how far the sound is above the background, the pitch). It gives no text, no words and no names, and it never reads the sound track of the scene video. The numbers can be downloaded
as a signals file that the viewer already reads. THE GATE: nothing is decoded before the operator has confirmed, for this very file, what voice.CONFIRMATION_TEXT says (GazeWake cannot
check it; it only keeps the confirmation in memory until the program is closed). The pure parts are gazewake/voice.py (interface, validator, gate, the file of numbers), voice_wav.py (the
reader), voice_engine.py (the baseline engine) and voice_job.py (the folder, the file, the job thread); this module is the routes and the glue.

THE ROUTES (JSON; every POST reads its body FIRST with req.json(): the Origin 403, the content type 415 and the size 413 are the server's. A refusal of this feature is 400, 409, 412 or 413 with
{"error": one plain sentence, "code": a short word}, never 403 or 404; an unknown recording in the address is the ordinary 404. A wrong method is the server's 405 with Allow.)

    GET  api/rec/<rid>/voice                 -> the status document (below). It lists the folder called voice (nothing else), reads at most 40,960 bytes of the file for its fingerprint and
                                                the header, and decodes nothing. While a job of this recording runs it reads no file at all.
    POST api/rec/<rid>/voice/confirm {"version": 1, "mark": "<12 hex>"}
                                             -> the status document. `version` is voice.CONFIRMATION_VERSION of the text that was shown, `mark` is file.mark of the status that showed the
                                                file. 400 request_invalid (the shape), 409 confirmation_version, 409 file_changed (the file is not the one the page showed), 409
                                                no_file / several_files / several_recordings / unreadable, 413 audio_too_long / work_too_big, 400 for the other faults of the file, 409 job_running.
    POST api/rec/<rid>/voice/revoke {}       -> the status document, after the confirmation was withdrawn, the job (if any) was stopped and the numbers were dropped.
    POST api/rec/<rid>/voice/analyse {}      -> 202 with the status document (state "running"). 412 not_confirmed, 409 file_changed / confirmation_version, 409 busy (another analysis runs),
                                                and the refusals of the file as for confirm. The step is always voice.DEFAULT_HOP_S.
    POST api/rec/<rid>/voice/cancel {}       -> the status document. Asks the job to stop (state "running" with job.stopping true until the thread has ended); nothing to stop is a 200 too.
    POST api/rec/<rid>/voice/forget {}       -> the status document, after the numbers and the outcome were dropped. 409 job_running while the analysis runs.
    GET  api/rec/<rid>/voice/progress        -> {"version": 1, "state": "none" | "running" | "done" | "failed" | "cancelled", "fraction": 0..1, "eta_s": seconds | null, "stopping": bool, "code",
                                                "text"}. Reads no file: this is what the page asks every second while the analysis runs.
    GET  api/rec/<rid>/voice/result          -> {"version": 1, "rows", "hop_s", "duration_s", "engine", "series": [{"id", "label", "unit", "n", "n_numbers", "min", "max", "mean"}],
                                                "tracks": [...], "preview": {"points", "t_s": [...], "series": {id: [number | null]}}} (at most 600 points). 409 no_result when there are none.
                                                The page does not call this route (it shows the summary of the status document); the tests and tools/selftest_voice.py do.
    GET  api/rec/<rid>/voice/sound_estimates.csv[?offset_s=<number>]
                                             -> the signals file (voice.to_signals_csv) with the hedge in its column names. `offset_s` is the time of the recording at which the audio file
                                                starts, from -86,400 to 86,400; without it the file is named sound_estimates_unaligned.csv and the Alignment entry says so. 400
                                                offset_invalid, 409 no_result, and the server's own sentence when the recording cannot be opened (it gives the start time of the numbers).

THE STATUS DOCUMENT  {"version": 1, "state": one of voice.STATES, "text": sentence, "experimental": sentence, "problem": null | {"code", "text"}, "file": null | {"seconds", "frames", "rate_hz",
"channels", "bits", "format", "size_bytes", "notes": [sentence], "mark"}, "confirmation": {"version", "text", "given", "changed"}, "job": null | progress, "outcome": null | {"state", "code",
"text"}, "result": null | {"rows", "hop_s", "duration_s", "engine", "series"}, "alignment": {"hint", "max_offset_s", "file_name", "unaligned_file_name"}, "tracks": [{"id", "label", "unit",
"header", "description"}], "engine": {"name", "label", "note"}, "hop_s", "limits": voice.limits(), "can": {"confirm", "revoke", "analyse", "cancel", "forget", "download"}}.
No answer holds a path, a file name, the id of the recording, the secret address or an engine's own words: every sentence is fixed (voice.SENTENCES, voice.STATE_TEXT, the texts below).

A CONFIRMATION THAT IS GONE leaves no outcome and no numbers on the screen: a job whose confirmation was withdrawn while it started, or a status asked after the gate dropped the record,
shows the question again (state needs_confirmation, can.confirm true), never a failure that no action can lead out of; GET result and the numbers file answer 409 no_result until the file
is confirmed again.

THE ORDER OF THE REFUSALS (tests pin it): the body (Origin, content type, size, shape), the recording in the address (404), the files (several recordings in one folder, no file, several files,
a file that cannot be used, a file beyond the limits), the confirmation (412 / 409), then the one place for a job (409 busy), then, inside the job's start, the opened handle (file_changed,
path_changed, confirmation_withdrawn). Nothing is decoded and no engine is called before the last of them has passed.

TESTS AND HARNESSES: configure(engine_factory=..., opener=..., gate_hook=..., threaded=..., max_results=...) replaces how the service is made, and close_all() ends it. The program itself never
calls them.
"""
from __future__ import annotations

import math
import os
import re
import threading
from typing import NamedTuple

from . import localpath, voice, voice_engine, voice_job
from .routes import HttpError, Request, Response, feature, route
from .voice import VoiceError

feature("voice")

RID = r"(?P<rid>[0-9a-f]{16})"
BASE = r"api/rec/" + RID + r"/voice"
MARK_RE = re.compile(r"[0-9a-f]{12}")
NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")

BAD_BODY_TEXT = "The request does not have the shape GazeWake expects. Reload the page and try again."
BAD_CONFIRM_TEXT = "To confirm, send the number of the confirmation text and the mark of the file that was shown."
RUNNING_TEXT = "The analysis is still running. Stop it first."
NO_RESULT_TEXT = "There are no numbers to show. Run the analysis first; if the file was replaced, confirm it again."
BUSY_TEXT = voice_job.BUSY_TEXT
NO_PROGRESS = {"version": 1, "state": "none", "fraction": 0.0, "eta_s": None, "stopping": False, "code": None, "text": None}


# ---------------------------------------------------------------------------------------------------------------------------------
# the one way to refuse
# ---------------------------------------------------------------------------------------------------------------------------------
def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    """A plain sentence and a short code (and `more` fields)."""
    return HttpError(status, text, fields={"code": code, **more})


def _from_voice(e: VoiceError) -> HttpError:
    return _refuse(e.status, str(e), e.code)


def _body(req: Request, allowed: set[str]) -> dict:
    """The JSON body of a POST (read FIRST: this call checks the Origin, the content type and the size), as an object with only the known fields."""
    body = req.json()
    if type(body) is not dict or set(body) - allowed:
        raise _refuse(400, BAD_BODY_TEXT, "request_invalid")
    return body


# ---------------------------------------------------------------------------------------------------------------------------------
# how the service is made (the seam of the tests)
# ---------------------------------------------------------------------------------------------------------------------------------
class Settings(NamedTuple):
    engine_factory: object          # makes a fresh engine for every job
    opener: object                  # opener(path, "rb") -> a file object
    gate_hook: object               # None, or a function called with the name of each step of the gate (for counting)
    threaded: bool                  # False: a job runs inside the request that starts it
    max_results: int


def make_settings(engine_factory=None, opener=None, gate_hook=None, threaded: bool = True, max_results: int | None = None) -> Settings:
    return Settings(engine_factory or voice_engine.BaselineEngine, opener or open, gate_hook, bool(threaded), voice_job.MAX_RESULTS if max_results is None else int(max_results))


_SETTINGS = make_settings()
_LOCK = threading.Lock()
_SERVICE: "_Service | None" = None


class _Service:
    """The gate (ONE for the whole program: it is where the confirmations are kept) and the jobs. Made on the first request."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.gate = voice.Gate(settings.gate_hook)
        self.jobs = voice_job.Jobs(self.gate, engine_factory=settings.engine_factory, opener=settings.opener, threaded=settings.threaded, max_results=settings.max_results)


def current() -> _Service:
    """The service of this run of the program (made on the first call)."""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = _Service(_SETTINGS)
        return _SERVICE


def close_all() -> None:
    """Stop the job, drop every confirmation and every number (tests; the program ends them by ending)."""
    global _SERVICE
    with _LOCK:
        service, _SERVICE = _SERVICE, None
    if service is not None:
        service.jobs.close()
        service.gate.clear()


def configure(*, engine_factory=None, opener=None, gate_hook=None, threaded: bool = True, max_results: int | None = None) -> None:
    """Replace how the service is made, after ending the one that exists. For tests and harnesses."""
    global _SETTINGS
    close_all()
    _SETTINGS = make_settings(engine_factory, opener, gate_hook, threaded, max_results)


# ---------------------------------------------------------------------------------------------------------------------------------
# looking at the recording's file
# ---------------------------------------------------------------------------------------------------------------------------------
class View(NamedTuple):
    """`state` is 'found' (one file that can be analysed: `located` and `examined` are set), 'several_recordings', 'no_file', 'several_files' or 'unreadable' (`examined.problem` says why when the
    file itself is the trouble)."""
    state: str
    located: voice_job.Located | None
    examined: voice_job.Examined | None


def _entry(req: Request) -> str:
    rid = req.params["rid"]
    if rid not in req.registry.entries:
        raise HttpError(404)                    # an unknown recording in the address: the ordinary 404 (not a gate)
    return rid


def _real_folder(zip_path: str) -> str:
    """The folder of a zip file as the place it really is (links and junctions resolved, letter case folded), so that two names for one folder are one folder. A folder on a network, or a link
    to one, is not resolved (asking a network for the real path of a folder that belongs to ANOTHER recording could stall this request): its own text stands."""
    folder = os.path.dirname(zip_path)
    try:
        if localpath.is_network_path(folder) or localpath.link_points_to_network(folder):
            return os.path.normcase(os.path.abspath(folder))
        return os.path.normcase(os.path.realpath(folder))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(folder))


def _look(svc: _Service, req: Request, rid: str) -> View:
    """The state of the file of recording `rid`: lists the folder called voice (unless several recordings share their folder, under whatever name: then nothing is read) and examines the one file."""
    real = {e.rid: _real_folder(e.zip_path) for e in req.entries}
    if voice.recordings_share_folder(rid, real):
        return View("several_recordings", None, None)
    located = voice_job.locate(next(os.path.dirname(e.zip_path) for e in req.entries if e.rid == rid))
    if located.state != "found":
        return View(located.state, located, None)
    examined = voice_job.examine(located.path, opener=svc.settings.opener)
    return View("unreadable" if examined.problem is not None else "found", located, examined)


def _need_file(view: View) -> None:
    """Refuse (409, or the status of the problem of the file) unless the file can be analysed."""
    if view.state == "found":
        return
    if view.examined is not None and view.examined.problem is not None:
        p = view.examined.problem
        raise _refuse(p.status, p.text, p.code)
    raise _refuse(409, voice.STATE_TEXT[view.state], view.state)


# ---------------------------------------------------------------------------------------------------------------------------------
# the documents
# ---------------------------------------------------------------------------------------------------------------------------------
def _tracks_doc() -> list[dict]:
    return [{"id": t.id, "label": t.label, "unit": t.unit, "header": t.header, "description": t.description} for t in voice.TRACKS]


def _build(svc: _Service, rid: str, view: View | None, job) -> dict:
    """The status document of recording `rid`. `job` is its running job (then `view` is not needed and no file is read) or None."""
    facts = fp = problem = outcome = result = None
    gate_state = "none"
    if job is not None:
        state, facts, fp = "running", job.facts, job.fp
    else:
        state = view.state
        if view.state == "found":
            fp = view.examined.fp
            facts = voice_job.facts_of(view.examined.info, fp)
        elif view.examined is not None and view.examined.problem is not None:
            problem = {"code": view.examined.problem.code, "text": view.examined.problem.text}
    if fp is not None:
        gate_state = svc.gate.state(rid, fp)
        if job is None:
            outcome = svc.jobs.outcome_of(rid, fp)
            result = svc.jobs.result_of(rid, fp)
            if gate_state != "given":
                outcome = result = None         # the confirmation they were made under is gone (withdrawn while the job started, or dropped): only the question is shown, and answering it shows them again
            if outcome is not None and outcome.state in ("failed", "cancelled"):
                state = outcome.state
            elif outcome is not None and outcome.state == "done" and result is not None:
                state = "done"
            else:
                result = None
                state = "ready" if gate_state == "given" else "needs_confirmation"
    text = voice.STATE_TEXT[state]
    if problem is not None:
        text = problem["text"]
    elif outcome is not None and state in ("failed", "cancelled") and outcome.code:
        text = voice.SENTENCES[outcome.code]
    given = gate_state == "given"
    can = {"confirm": state == "needs_confirmation", "revoke": gate_state != "none" or state == "running",
           "analyse": state in ("ready", "done", "failed", "cancelled") and given, "cancel": job is not None and not job.stopping(),
           "forget": state in ("done", "failed", "cancelled"), "download": state == "done"}
    return {"version": 1, "state": state, "text": text, "experimental": voice.EXPERIMENTAL_TEXT, "problem": problem, "file": facts,
            "confirmation": {**voice.confirmation_info(), "given": given, "changed": gate_state == "changed"},
            "job": job.progress_doc() if job is not None else None,
            "outcome": None if outcome is None else {"state": outcome.state, "code": outcome.code, "text": voice.SENTENCES[outcome.code] if outcome.code else None},
            "result": None if result is None else result.summary,
            "alignment": {"hint": voice.ALIGNMENT_HINT, "max_offset_s": voice.MAX_OFFSET_S, "file_name": voice.CSV_STEM + ".csv", "unaligned_file_name": voice.CSV_STEM_UNALIGNED + ".csv"},
            "tracks": _tracks_doc(), "engine": {"name": voice_engine.NAME, "label": voice_engine.LABEL, "note": voice_engine.NOTE}, "hop_s": voice.DEFAULT_HOP_S,
            "limits": voice.limits(), "can": can}


def _status(svc: _Service, req: Request, rid: str) -> dict:
    job = svc.jobs.job_of(rid)
    return _build(svc, rid, None if job is not None else _look(svc, req, rid), job)


# ---------------------------------------------------------------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", BASE)
def get_status(req: Request) -> Response:
    rid = _entry(req)
    return Response.json(_status(current(), req, rid))


@route("GET", BASE + r"/progress")
def get_progress(req: Request) -> Response:
    rid = _entry(req)
    return Response.json(current().jobs.progress_of(rid) or NO_PROGRESS)


@route("POST", BASE + r"/confirm")
def post_confirm(req: Request) -> Response:
    body = _body(req, {"version", "mark"})                                        # FIRST
    rid = _entry(req)
    version, mark = body.get("version"), body.get("mark")
    if type(version) is not int or type(mark) is not str or MARK_RE.fullmatch(mark) is None:
        raise _refuse(400, BAD_CONFIRM_TEXT, "request_invalid")
    svc = current()
    if svc.jobs.job_of(rid) is not None:
        raise _refuse(409, RUNNING_TEXT, "job_running")
    view = _look(svc, req, rid)
    _need_file(view)
    try:
        svc.gate.confirm(rid, view.examined.fp, version, seen_mark=mark)
    except VoiceError as e:
        raise _from_voice(e) from None
    return Response.json(_build(svc, rid, view, None))


@route("POST", BASE + r"/revoke")
def post_revoke(req: Request) -> Response:
    _body(req, set())                                                             # FIRST
    rid = _entry(req)
    svc = current()
    svc.jobs.withdraw(rid)                                                        # a running job stops and keeps nothing, not even its outcome
    svc.gate.revoke(rid)
    svc.jobs.forget(rid)
    return Response.json(_status(svc, req, rid))


@route("POST", BASE + r"/analyse")
def post_analyse(req: Request) -> Response:
    _body(req, set())                                                             # FIRST
    rid = _entry(req)
    svc = current()
    view = _look(svc, req, rid)
    _need_file(view)
    try:
        permit = svc.gate.authorize(rid, view.examined.fp, view.examined.place)   # not_confirmed (412), file_changed, confirmation_version: nothing was decoded, no engine was made
    except VoiceError as e:
        raise _from_voice(e) from None
    try:
        job = svc.jobs.start(rid, permit, view.located.path, view.located.folder)
    except voice_job.BusyError:
        svc.gate.end(permit)
        raise _refuse(409, BUSY_TEXT, "busy") from None
    except VoiceError as e:
        raise _from_voice(e) from None
    running = svc.jobs.job_of(rid)                                                # (a job that has already ended is shown by the ordinary status)
    return Response.json(_build(svc, rid, None, running) if running is job else _status(svc, req, rid), 202)


@route("POST", BASE + r"/cancel")
def post_cancel(req: Request) -> Response:
    _body(req, set())                                                             # FIRST
    rid = _entry(req)
    svc = current()
    svc.jobs.cancel(rid)
    return Response.json(_status(svc, req, rid))


@route("POST", BASE + r"/forget")
def post_forget(req: Request) -> Response:
    _body(req, set())                                                             # FIRST
    rid = _entry(req)
    svc = current()
    if svc.jobs.job_of(rid) is not None:
        raise _refuse(409, RUNNING_TEXT, "job_running")
    svc.jobs.forget(rid)
    return Response.json(_status(svc, req, rid))


def _numbers_of(svc: _Service, req: Request, rid: str):
    """The finished numbers of the file that is there now, or a refusal."""
    if svc.jobs.job_of(rid) is not None:
        raise _refuse(409, RUNNING_TEXT, "job_running")
    view = _look(svc, req, rid)
    _need_file(view)
    if svc.gate.state(rid, view.examined.fp) != "given":
        raise _refuse(409, NO_RESULT_TEXT, "no_result")                          # numbers are shown and handed out only while the confirmation for this file stands
    result = svc.jobs.result_of(rid, view.examined.fp)
    if result is None:
        raise _refuse(409, NO_RESULT_TEXT, "no_result")
    return result


@route("GET", BASE + r"/result")
def get_result(req: Request) -> Response:
    rid = _entry(req)
    result = _numbers_of(current(), req, rid)
    return Response.json({"version": 1, **result.summary, "tracks": _tracks_doc(), "preview": voice_job.preview(result.validated)})


def _offset(req: Request):
    """None (no offset given: unaligned) or the offset in seconds; anything that is not a finite number of at most a day is a 400 with its own code."""
    raw = req.query.get("offset_s")
    if raw is None or raw.strip() == "":
        return None
    raw = raw.strip()
    x = float(raw) if NUMBER_RE.fullmatch(raw) else math.nan
    if not math.isfinite(x) or abs(x) > voice.MAX_OFFSET_S:
        raise _refuse(400, voice.SENTENCES["offset_invalid"], "offset_invalid")
    return x


@route("GET", BASE + r"/sound_estimates\.csv")
def get_csv(req: Request) -> Response:
    rid = _entry(req)
    offset = _offset(req)
    result = _numbers_of(current(), req, rid)
    start_ns = req.session().neon.start_ns                                          # the start of the recording: the times of the numbers are relative to it
    try:
        out = voice.to_signals_csv(result.validated, start_ns=start_ns, offset_s=offset)
    except VoiceError as e:
        raise _from_voice(e) from None
    return Response.csv(out.text, out.filename)
