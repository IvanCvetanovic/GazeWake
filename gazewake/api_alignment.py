"""The routes of the Alignment tab (docs/FEATURES_SPEC.md section 3):

    GET api/rec/<rid>/alignment   ->  {"version": 1, "revision": n, "offsets_s": {"<source>": seconds}, "sources": [{"source", "label", "tracks", "note"}]}
    PUT api/rec/<rid>/alignment   {"revision": n | null, "offsets_s": {...}}  ->  the same answer; 409 {"error", "revision"} when somebody saved in between

A shift of +d seconds moves the data of a source later by d seconds. After a successful PUT the session answers with the shifted times
(Session.set_offsets), so the page only has to ask for the tracks and the route again. The shifts are kept in `alignment_<key>.json` next to the
annotations of the recording (gazewake/alignment.py). Shifts of sources this run does not have (an imported file that was not given this time) stay in
the file when the others are changed; they are neither shown nor used.
"""
from __future__ import annotations

from . import alignment
from .alignment import AlignmentStore, Conflict, StoreError
from .routes import HttpError, Request, Response, feature, route

feature("alignment")

_CHANGE = alignment.CHANGE_LOCK                  # file and sessions change together: two saves at once must not leave a session older than the file
CONFLICT_TEXT = "The time shifts were changed somewhere else. They have been loaded again; please make your change once more."


def _store(req: Request) -> AlignmentStore:
    """The store of this recording: next to its annotations, under the same key."""
    notes = req.store()
    try:
        return alignment.shared_store(notes.folder, notes.key)
    except StoreError as e:
        raise HttpError(500, str(e)) from None


def _known(session) -> set[str]:
    return {s["source"] for s in session.alignment_sources()}


def _answer(session, doc: dict) -> Response:
    sources = session.alignment_sources()
    known = {s["source"] for s in sources}
    return Response.json({"version": 1, "revision": doc["revision"], "offsets_s": {k: v for k, v in doc["offsets_s"].items() if k in known}, "sources": sources})


def _bring_up_to_date(req: Request, session, doc: dict) -> None:
    """The file is the truth: this session, and every other opened session of the same recording (two library entries can be copies of one export and
    share one file), take over its revision and shifts."""
    alignment.bring_up_to_date(session, doc)
    req.registry.share_shifts(req.params["rid"], doc)


@route("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/alignment")
def get_alignment(req: Request) -> Response:
    session = req.session()
    store = _store(req)
    with _CHANGE:
        doc = store.document()
        _bring_up_to_date(req, session, doc)
    return _answer(session, doc)


@route("PUT", r"api/rec/(?P<rid>[0-9a-f]{16})/alignment")
def put_alignment(req: Request) -> Response:
    session = req.session()
    body = req.json()
    if not (isinstance(body, dict) and "revision" in body and "offsets_s" in body):
        raise HttpError(400, "The request needs a 'revision' (a number or null) and the 'offsets_s' (the shifts in seconds).")
    revision = body["revision"]
    if revision is not None and (not isinstance(revision, int) or isinstance(revision, bool)):
        raise HttpError(400, "The revision must be a whole number or null.")
    known = _known(session)
    try:
        wanted = alignment.validate_offsets(body["offsets_s"], allowed=known)
    except ValueError as e:
        raise HttpError(400, str(e)) from None
    store = _store(req)
    with _CHANGE:
        kept = {name: x for name, x in store.offsets().items() if name not in known}
        try:
            new = store.replace({**kept, **wanted}, revision)
        except Conflict as c:
            _bring_up_to_date(req, session, store.document())        # the page asks again and finds the newest shifts in the session as well
            raise HttpError(409, CONFLICT_TEXT, fields={"revision": c.revision}) from None
        except ValueError as e:
            raise HttpError(400, str(e)) from None
        except StoreError as e:
            raise HttpError(500, str(e)) from None
        session.set_offsets(wanted, revision=new, drop_unknown=True)        # (the file is saved: a source that went since `known` was read, a face remove, is left out of the session, not an error)
        doc = store.document()
        req.registry.share_shifts(req.params["rid"], doc)           # the other entries of this export see the new shifts in every answer, not only in their Alignment tab
    return _answer(session, doc)
