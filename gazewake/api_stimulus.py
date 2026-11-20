"""The routes of the Stimulus feature (docs/FEATURES_SPEC.md, "Stimulus presentation"). Importing this module registers them (see routes.py) and tells the page that the
"stimulus" feature exists. "stimulus" is an OPTIONAL feature (features.OPTIONAL_FEATURE_MODULES): this module is imported only when GAZEWAKE_FEATURES or features.txt
names it, so with the switch off there is no route, no feature name, no console line and no file or folder. The pure parts are gazewake/stimulus.py (checking a study and
a log, the clock arithmetic, the notes for the timeline, the two CSV files); the files on disk are gazewake/stimulus_store.py. The presenter page is the ordinary static
page `static/stimulus/present.html`. The static route serves it, and the other files of the feature (the tab's script and the style sheets, see features.OPTIONAL_FEATURE_STATIC), only
while the feature is on: with the switch off they answer 404, like the routes below.

THE RUNS  (what the presenter page and the Stimulus tab call; none of them needs a recording)
    GET  api/stimulus/runs                         -> {"version": 1, "runs": [entry, ...], "total": n, "limits": {...}, "notes": [sentence]}; the newest 200 by file time. This
                                                      is also the page's "does GazeWake answer?" check before a run starts (any 2xx JSON). Makes no folder.
    POST api/stimulus/runs   {the header}          -> {"version": 1, "run_id", "created": bool, "part_limit": 200, "budget": {...}}   start a run (the presenter's flat body: format, wording,
                                                      study, plan, display, label, time_origin_wall_ns, started_perf_ms; budget_estimate_bytes is ignored). The same header sent
                                                      again while its run has no part is answered with that run (created false): an answer that got lost is not a second run.
    POST api/stimulus/runs   {"header", "events"}  -> {"version": 1, "run_id", "created": bool, "imported": true, "status"}   'Open a saved run file': what 'Save a copy' writes. The
                                                      same log opened again (or a log the presenter saved itself) gives the run that exists, created false.
    PUT  api/stimulus/runs/<run>/parts/<n>  {"n", "events"} -> {"version": 1, "n", "repeat": bool, "parts": stored, "records": stored}   part n (0 .. 199), append-only: the same body
                                                      again is a success that writes nothing; another body for the same n is a 409.
    POST api/stimulus/runs/<run>/finish  {"summary", "parts", "events"} -> {"version": 1, "parts", "events", "repeat": bool, "status": "complete" | "aborted" | "running"}   close
                                                      the run: parts 0 .. parts-1 must all be there and `events` must be the number of records as the page counted them.
    GET  api/stimulus/runs/<run>                   -> {"version": 1, "run_id", "finished", "imported", "parts", "status", "meta": stimulus.run_meta, "header", "events"}
    GET  api/stimulus/runs/<run>/log.csv           the flat table of the run (stimulus.log_csv)         name gazewake_stimulus_<8 hex>_log.csv
    GET  api/stimulus/runs/<run>/signal.csv        the stimulus code as a track for --signals (stimulus.signal_csv)   name gazewake_stimulus_<8 hex>_signal.csv
  entry = {"run_id", "ok", "problem": null | sentence, "finished", "imported", "parts", "bytes", "label", "study_title", "status", "n_items", "n_shown", "started_iso", "duration_s",
           "flags_count", "flag_counts", "max_gap_ms", "refresh_ms_est", "notes": [sentence]}      (the fields of stimulus.run_meta; `ok` false = the log is not usable: `problem` says why)

A RECORDING AND A RUN  (these need a recording; they write the link file only on a PUT, and never the notes: the page writes those, after a button)
    GET  api/rec/<rid>/stimulus                    -> {"version": 1, "revision": n, "run_id": null | id, "basis": null | "wall_clock" | "flash_anchors", "rule": "median" | "nearest",
                                                      "anchors": [{"flash", "t_ms", "interval_ms", "frame"}], "run_known": null | bool, "notes": [sentence]}
    PUT  api/rec/<rid>/stimulus  {"revision": n | null, "run_id", "basis", "rule", "anchors"} -> the same answer; 409 {"error", "code": "conflict", "revision"} when somebody saved in between
    GET  api/rec/<rid>/stimulus/anchor?flash=start|end&frame=<n>  -> {"version": 1, "flash", "t_ms", "interval_ms", "frame"}: the time of a flash from the scene-video frame stamps (the
                                                      midpoint of the marked frame and the one before it; nothing is saved)
    GET  api/rec/<rid>/stimulus/preview?run=<id>&basis=&rule=&confirmed=0|1&existing_total=&existing_in_group=  -> {"version": 1, "run_id", **stimulus.preview(...)}; run, basis and rule
                                                      default to the saved link, the anchors always come from it; the counts of notes default to those in the notes file (the page
                                                      may send its own, which are newer than the file while it is still saving). Nothing is written. `items` stays empty until the
                                                      wall_clock basis is confirmed (confirmed=1), and when a cap refuses (`problem`).

Refusals. Every refusal is a plain sentence with a short "code" (docs/INTERFACES.md section 9): 400 for a request that is wrong as it stands (an unknown run is a 400 "unknown_run",
NEVER a 404: the presenter and the page read a 404 as "this window was closed"), 409 for a clash with the state, 412 for a missing precondition (no confirmation, no anchor, no clock
reading), 413 for a log that would be too large, 500 when the disk refuses. An unknown recording in the address is the ordinary 404. Every PUT and POST reads its body FIRST
(req.json(): Origin 403, content type 415, size 413). Nothing in an answer holds a path, a recording id or a name that was typed into the study; the label of a run (it may hold a
participant code) is shown only as a label.
"""
from __future__ import annotations

import re

from . import stimulus, stimulus_store
from .annotations import Conflict, StoreError
from .routes import HttpError, Request, Response, feature, route
from .stimulus import StimulusError
from .stimulus_store import Refused

feature("stimulus")

RID = r"(?P<rid>[0-9a-f]{16})"
RUN = r"(?P<run>[^/]{1,100})"
BAD_BODY_TEXT = "The request does not have the shape GazeWake expects. Reload the page and try again."
CONFLICT_TEXT = "The link to the stimulus run was changed somewhere else. It has been loaded again; please make your change once more."
NEEDS_RUN_TEXT = "Choose a stimulus run first."
NEEDS_BASIS_TEXT = "Choose how the run is put onto the recording: the PC clock, or a flash in the video."
BAD_NUMBER_TEXT = "The part number must be a whole number from 0 to {last}."
STATUS_OF_CODE = {"study_invalid": 400, "study_too_big": 400, "run_invalid": 400, "basis_invalid": 400, "anchor_invalid": 400, "recording_invalid": 400, "run_id_invalid": 400,
                  "no_clock_pairs": 412, "no_anchors": 412, "not_confirmed": 412, "too_many_notes": 409, "timeline_full": 409}


# ---------------------------------------------------------------------------------------------------------------------------------
# the one way to refuse
# ---------------------------------------------------------------------------------------------------------------------------------
def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    """A plain sentence and a short code (and `more` fields, such as the revision of a 409)."""
    return HttpError(status, text, fields={"code": code, **more})


def _from(e: Refused) -> HttpError:
    return _refuse(e.status, str(e), e.code, **e.fields)


def _from_stimulus(e: StimulusError) -> HttpError:
    code = e.code if e.code in STATUS_OF_CODE else "run_invalid"
    more = {"errors": e.errors} if len(e.errors) > 1 else {}
    return _refuse(STATUS_OF_CODE[code], str(e), code, **more)


def _disk(e: StoreError, code: str = "not_saved") -> HttpError:
    return _refuse(500, str(e), code)


def _body(req: Request, allowed: set[str] | None = None) -> dict:
    """The JSON body of a write route (read FIRST: this call checks the Origin, the content type and the size), as an object (with only known fields when `allowed` is given)."""
    body = req.json()
    if not isinstance(body, dict) or (allowed is not None and set(body) - allowed):
        raise _refuse(400, BAD_BODY_TEXT, "bad_request")
    return body


def _runs() -> stimulus_store.RunStore:
    try:
        return stimulus_store.shared_runs()
    except StoreError as e:
        raise _disk(e, "not_readable") from None


def _run_id(req: Request) -> str:
    try:
        return stimulus_store.check_run_id(req.params["run"])
    except Refused as e:
        raise _from(e) from None


def _short(run_id: str) -> str:
    return run_id[:8]


# ---------------------------------------------------------------------------------------------------------------------------------
# the runs
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/stimulus/runs")
def list_runs(req: Request) -> Response:
    try:
        listing = _runs().list()
    except StoreError as e:
        raise _disk(e, "not_readable") from None
    return Response.json({"version": 1, "runs": listing["runs"], "total": listing["total"], "limits": stimulus_store.limits(), "notes": listing["notes"]})


@route("POST", r"api/stimulus/runs")
def create_run(req: Request) -> Response:
    body = _body(req)                                                          # FIRST: this call checks the Origin, the content type and the size
    store = _runs()
    try:
        if "header" in body and "events" in body:                             # a saved run file ('Save a copy'): {"header", "events"}
            made = store.create_imported(body)
            return Response.json({"version": 1, "run_id": made["run_id"], "created": made["created"], "imported": True, "status": made["status"]})
        made = store.create(body)                                              # the presenter's flat header
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e) from None
    return Response.json({"version": 1, "run_id": made["run_id"], "created": made["created"], "part_limit": stimulus_store.PART_LIMIT,
                          "budget": {"log_bytes": stimulus.MAX_LOG_BYTES, "warn_bytes": stimulus.LOG_BUDGET_BYTES, "part_bytes": stimulus_store.PART_BYTES_HINT}})


@route("PUT", r"api/stimulus/runs/" + RUN + r"/parts/(?P<n>[^/]{1,12})")
def put_part(req: Request) -> Response:
    body = req.json()                                                          # FIRST (the part is checked below, with its number)
    run_id = _run_id(req)
    raw_n = req.params["n"]
    n = int(raw_n) if re.fullmatch(r"[0-9]{1,4}", raw_n) else None
    if n is None or n >= stimulus_store.PART_LIMIT:
        raise _refuse(400, BAD_NUMBER_TEXT.format(last=stimulus_store.PART_LIMIT - 1), "bad_part")
    try:
        made = _runs().put_part(run_id, n, body)
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e) from None
    return Response.json({"version": 1, **made})


@route("POST", r"api/stimulus/runs/" + RUN + r"/finish")
def finish_run(req: Request) -> Response:
    body = _body(req)
    run_id = _run_id(req)
    if "parts" not in body or "events" not in body or not isinstance(body.get("summary", {}), dict):
        raise _refuse(400, stimulus_store.TEXT_BAD_FINISH, "bad_finish")
    try:
        done = _runs().finish(run_id, body["parts"], body["events"])
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e) from None
    return Response.json({"version": 1, **done})


@route("GET", r"api/stimulus/runs/" + RUN)
def get_run(req: Request) -> Response:
    run_id = _run_id(req)
    try:
        run = _runs().run(run_id)
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e, "not_readable") from None
    return Response.json({"version": 1, **run})


def _csv(req: Request, name: str, make) -> Response:
    run_id = _run_id(req)
    try:
        data = make(_runs().log(run_id))
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e, "not_readable") from None
    return Response.csv(data, f"gazewake_stimulus_{_short(run_id)}_{name}")


@route("GET", r"api/stimulus/runs/" + RUN + r"/log\.csv")
def log_file(req: Request) -> Response:
    return _csv(req, "log.csv", stimulus.log_csv)


@route("GET", r"api/stimulus/runs/" + RUN + r"/signal\.csv")
def signal_file(req: Request) -> Response:
    return _csv(req, "signal.csv", stimulus.signal_csv)


# ---------------------------------------------------------------------------------------------------------------------------------
# a recording and a run
# ---------------------------------------------------------------------------------------------------------------------------------
def _link_store(req: Request) -> stimulus_store.LinkStore:
    """The link store of this recording: next to its annotations, under the same key."""
    notes = req.store()
    try:
        return stimulus_store.shared_link(notes.folder, notes.key)
    except StoreError as e:
        raise _disk(e, "not_readable") from None


def _link_answer(store: stimulus_store.LinkStore) -> dict:
    doc = store.document()
    known = None
    if doc["run_id"] is not None:
        try:
            known = _runs().exists(doc["run_id"])
        except StoreError:
            known = None
    return {**doc, "run_known": known, "notes": [store.load_note] if store.load_note else []}


@route("GET", r"api/rec/" + RID + r"/stimulus")
def get_link(req: Request) -> Response:
    req.session()                                                              # an unknown recording is the ordinary 404
    return Response.json(_link_answer(_link_store(req)))


@route("PUT", r"api/rec/" + RID + r"/stimulus")
def put_link(req: Request) -> Response:
    body = _body(req, {"revision", "run_id", "basis", "rule", "anchors"})      # FIRST
    req.session()
    revision = body.get("revision")
    if "revision" not in body or (revision is not None and (type(revision) is not int or revision < 0)):
        raise _refuse(400, "The request needs a 'revision' (a whole number, or null).", "bad_revision")
    link = {k: body[k] for k in ("run_id", "basis", "rule", "anchors") if k in body}
    store = _link_store(req)
    try:
        clean = stimulus_store.validate_link(link)
        if clean["run_id"] is not None and not _runs().exists(clean["run_id"]):
            raise _refuse(400, stimulus_store.TEXT_NO_RUN, "unknown_run")
        store.replace(clean, revision)
    except Conflict as c:                                                      # the page asks again and finds the newest link
        raise _refuse(409, CONFLICT_TEXT, "conflict", revision=c.revision) from None
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e) from None
    return Response.json(_link_answer(store))


@route("GET", r"api/rec/" + RID + r"/stimulus/anchor")
def get_anchor(req: Request) -> Response:
    session = req.session()
    flash = req.query.get("flash")
    if flash not in stimulus.FLASH_NAMES:
        raise _refuse(400, "The flash must be 'start' or 'end'.", "anchor_invalid")
    frame = _whole(req, "frame", 10 ** 8, "anchor_invalid")
    if frame is None:
        raise _refuse(400, "Say which video frame shows the flash.", "anchor_invalid")
    try:
        found = stimulus.flash_anchor(list(session.neon.world_offsets_ns()), frame, unit="ns")
    except StimulusError as e:
        raise _from_stimulus(e) from None
    return Response.json({"version": 1, "flash": flash, **found})


def _whole(req: Request, key: str, hi: int, code: str) -> int | None:
    """A whole number from the query string (None when it is absent); anything else is a refusal of this feature's own (400 with a code), not the stock sentence."""
    try:
        return req.integer(key, None, 0, hi)
    except HttpError:
        raise _refuse(400, f"The value '{key}' must be a whole number from 0 to {hi:,}.", code) from None


def _flag(req: Request, key: str) -> bool:
    raw = req.query.get(key)
    if raw in (None, "", "0"):
        return False
    if raw == "1":
        return True
    raise _refuse(400, f"The value '{key}' must be 0 or 1.", "bad_option")


@route("GET", r"api/rec/" + RID + r"/stimulus/preview")
def get_preview(req: Request) -> Response:
    session = req.session()
    notes = req.store()
    link = _link_store(req).document()
    run_id = req.query.get("run") or link["run_id"]
    if not run_id:
        raise _refuse(400, NEEDS_RUN_TEXT, "run_needed")
    try:
        stimulus_store.check_run_id(run_id)
    except Refused as e:
        raise _from(e) from None
    basis = req.query.get("basis") or link["basis"]
    if not basis:
        raise _refuse(400, NEEDS_BASIS_TEXT, "basis_invalid")
    rule = req.query.get("rule") or link["rule"]
    confirmed = _flag(req, "confirmed")
    items = notes.items()
    prefix = stimulus.group_prefix(run_id)
    total = _whole(req, "existing_total", 10 ** 6, "bad_option")
    group = _whole(req, "existing_in_group", 10 ** 6, "bad_option")
    if total is None:
        total = len(items)
    if group is None:
        group = sum(1 for a in items if a["id"].startswith(prefix))
    try:
        log = _runs().log(run_id)
        result = stimulus.preview(log, basis, run_id=run_id, duration_ms=session.neon.duration_ns / 1e6, start_ns=session.neon.start_ns, anchors=link["anchors"],
                                  anchor_rule=rule, confirmed=confirmed, existing_total=total, existing_in_group=group)
    except Refused as e:
        raise _from(e) from None
    except StimulusError as e:
        raise _from_stimulus(e) from None
    except StoreError as e:
        raise _disk(e, "not_readable") from None
    return Response.json({"version": 1, "run_id": run_id, **result})
