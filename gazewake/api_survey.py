"""The routes of the Survey tab (docs/FEATURES_SPEC.md, Survey). Importing this module registers them (see routes.py) and tells the page that the "survey"
feature exists. "survey" is a built-in feature, not behind the optional switch (features.FEATURE_MODULES). The pure parts are gazewake/survey.py (reading a
questionnaire, checking an answer, the two CSV files) and gazewake/survey_import.py (reading a table of answers); the files on disk are gazewake/survey_store.py.

    GET  api/survey/list                                        the questionnaires in the surveys folder, with their text, and the example
    PUT  api/survey/<id>            {"etag", "text"}            save a questionnaire (the whole text)   |   {"etag", "remove": true}  remove it (a rename)
    PUT  api/survey/<id>/remove     {"etag"}                    the same removal as its own address
    POST api/survey/check           {"text"}                    read a text and say what is wrong with it, without saving anything
    GET  api/rec/<rid>/survey[?survey=<id>]                     the answers of this recording
    PUT  api/rec/<rid>/survey       {"revision", "survey", "set", "remove", "clear_survey"} | {"revision", "clear_all": true}      change the answers
    GET  api/rec/<rid>/survey/answers.csv?survey=<id>&style=csv|excel_de&text=0|1                      the answers of one questionnaire as a long table
    GET  api/rec/<rid>/survey/table_with_survey.csv?survey=<id>[,<id>...]&style=&text=0|1&repeat=0|1   the per-minute table with the answers joined to it
    POST api/rec/<rid>/survey/import/preview | /import/commit  {"survey", "file", "mapping", ...}      answers from a CSV file (nothing is kept between the two)

Nothing is written by a GET or a preview. A questionnaire is a file `surveys/<id>.toml` in GazeWake's notes folder; the answers of a recording are the file
`survey_answers_<key>.json` next to its annotations; both are made by the first save. No answer holds a path, a recording id or a participant name.

Refusals. Every refusal is a plain sentence with a short "code" (docs/INTERFACES.md section 9): 400 {"error", "code"} for a request that is wrong as it stands (a
questionnaire that does not exist is a 400 "unknown_survey", NEVER a 404: the page reads a 404 as "this window was closed"), 409 for a clash with the state, 500
when the disk refuses. An unknown recording in the address is the ordinary 404. Every PUT and POST reads its body FIRST (req.json(): Origin 403, content type 415,
size 413).

THE QUESTIONNAIRE ENTRY  (api/survey/list, and the answer of a PUT)
    {"id": "comfort" | null, "file": "comfort.toml", "ok": bool, "etag": "16 hex" | null, "title": str | null, "questions": n, "after": n, "at": n, "size": n | null,
     "text": "<the file as typed, '' when it cannot be shown>", "definition": <survey.parse_definition's normalised definition> | null,
     "errors": [{"line": n | null, "column": n | null, "message": str, "code": str, "question": n | null}], "problem": <the first message> | null}
    `ok` = the file is a usable questionnaire; then `definition` is set. A file dropped into the folder by hand that cannot be used is listed with its problems
    and is never changed ("id" is null and "etag" null when its name is not `<id>.toml`; it is then not opened). `text` is what the editor shows.
GET list -> {"version": 1, "surveys": [entry, ...], "example": {"id", "text"}, "limits": {survey.LIMITS and "surveys", "answers", "answer_surveys", "file_bytes",
    "set_items"}, "notes": [sentence]}. Needs no folder; makes none. At most 50 entries, by file name.
PUT <id> save {"etag": str | null, "text": str} -> {"version": 1, "survey": entry}. `etag` is the etag the page loaded (null = a new questionnaire; it never
    replaces a file that is there). 400 "invalid_questionnaire" {"error", "code", "errors": [...]} when the text has problems, 400 "id_mismatch" when the id in the text
    is not <id>, "bad_id" (an id that is not one, or a name Windows keeps for devices), "too_many_surveys"; 409 "changed_elsewhere" {"etag": the etag now | null} when
    the file is not the one the page loaded (edited by hand, saved elsewhere, removed, or dropped in); 409 "file_blocked" when a link or folder has the name.
PUT <id> remove {"etag": str, "remove": true} (or PUT <id>/remove {"etag"}) -> {"version": 1, "removed": true, "id": <id>}. The file is renamed to <id>.toml.removed
    (.removed2 ...), never deleted; the answers of that questionnaire stay and are flagged "not_in_questionnaire". 400 "unknown_survey" when there is no such file.
POST check {"text": str} -> {"version": 1, "ok": bool, "id": str | null, "errors": [...], "summary": {"id", "title", "questions", "after", "at"} | null}.

THE ANSWERS  (api/rec/<rid>/survey)
GET -> {"version": 1, "revision": n, "duration_ms": number, "limits": {"answers", "answer_surveys", "set_items", "text_chars"}, "notes": [sentence],
        "surveys": {"<id>": {"definition": "ok" | "invalid" | "missing", "etag": str | null,
                             "answers": [{"id": "8 hex", "q": str, "t_ms": number | null, "v": value | null, "skipped": true (only then), "src": "viewer" | "import",
                                          "batch": "i<7 hex>" (imports), "t_file_ms": number | null (imports),
                                          "status": "ok" | "not_in_questionnaire" | "no_longer_fits" | null}],
                             "counts": {"answers", "not_in_questionnaire", "no_longer_fits"},
                             "imports": [{"batch", "answers", "offset_min", "time_format", "time_zone", "encoding", "rows"}]}}}
    Without `survey` the answer holds every questionnaire that has answers; with `survey=<id>` exactly that one (an empty section when it has none; 400 "unknown_survey"
    when it is neither in the folder nor in the answers). `status` is null when the questionnaire is "invalid" (it cannot judge the answers now); "missing" makes every
    answer "not_in_questionnaire" (the answers are kept, never dropped). `v` per question type: scale int, choice the label, multi a list of labels, number int or float,
    text a string, yesno true/false. A recording without answers: revision 0 and "surveys": {}. Reading creates no file.
PUT -> the same answer (for `survey`; for clear_all {"surveys": {}}). Body: {"revision": n | null, "survey": "<id>", "set": [{"q", "t_ms", "v", "skipped"?, "id"?}],
    "remove": ["<answer id>"], "clear_survey": bool} or {"revision": n | null, "clear_all": true}. Order: clear_survey, then remove, then set. `set` without "id" adds an
    answer, except that a question asked once ("after") keeps ONE answer and the new one replaces it; with "id" it replaces that answer (it then counts as typed
    in the page: src "viewer"). A skipped question is {"q", "t_ms", "v": null, "skipped": true}. "at" answers need t_ms inside the recording and are cut to a whole
    millisecond; "after" answers have t_ms null. The viewer cannot set src, batch or t_file_ms. All or nothing; a request that changes nothing writes nothing. Removing and
    clearing need no usable questionnaire (erasure never waits for a fix). 409 "conflict" {"revision": current} when somebody saved in between; 400 with the codes of
    survey.check_answer_record (wrong_type, not_whole, out_of_range, not_finite, not_a_choice, duplicate_choice, empty, too_long, bad_characters, unknown_question,
    needs_time, has_time, bad_time, bad_record) and "index" (the position in `set`), or "unknown_survey", "survey_invalid", "unknown_answer", "too_many_answers",
    "too_many_surveys", "too_many_imports", "too_large", "bad_revision", "bad_request", "nothing_to_save".

THE DOWNLOADS  (bytes for the browser: UTF-8 with a byte-order mark, CRLF; nothing is written to disk)
    answers.csv       survey.ANSWERS_HEADER, one row per answer, free text left out unless text=1 (the restore format of the import). Name gazewake_survey_<id>_answers.csv.
    table_with_survey.csv   the file of the Table button (Session.table_csv with the annotations) with survey columns appended on the right; with style=csv dropping them
                      gives the table byte for byte. `survey` may name several questionnaires separated by commas (at most 5). repeat=1 (default) writes the after-the-walk
                      answers on every row that overlaps the recording or the walk (never on a database minute outside them) and marks them in survey_<id>_after_repeated,
                      repeat=0 on the first such row only; text=1 adds the free-text questions. Name gazewake_<id>_table_with_survey.csv.
    style=csv (comma, decimal point; default) | excel_de (semicolon, decimal comma; for the table the WHOLE file is written that way: the numbers of the table and of the
    survey, not the times, labels or text). 400 "survey_needed" without `survey`, "unknown_survey", "survey_invalid", "bad_style", "bad_option", "bad_id", and "column_clash" when two of
    the chosen questionnaires would put a column of the same name into the table (survey_<id>_<question> reads alike for the pairs a + b_c and a_b + c).

THE IMPORT  (stateless: the page sends the file again with the commit; the participant column is used for the match and dropped, never returned or stored)
    body {"survey": "<id>", "file": "<the CSV as text>", "mapping": {...} | null, "offset_min": int, "rows": [row numbers] | null, "replace_batch": ["i<7 hex>"],
          "overwrite": bool, "revision": n | null (commit only)}. The key "csv" is accepted for "file". The mapping and every field of the answer are those of
          gazewake/survey_import.py (preview(): "columns", "suggested", "rows", "errors", "counts", "earlier_imports", "notes", "can_commit", "refusal" ...).
    preview -> survey_import.preview's dict plus "survey": "<id>", "revision": n (the revision the commit should send) and "matching_available": bool (the recording is in
        the study folder layout, so rows of other participants can be told apart).
    commit  -> the answer of GET (for `survey`) plus "imported": {"batch", "counts", "conflicts", "notes"}. The answers carry src "import", the import's batch id and
        t_file_ms (the time as the file wrote it). Replacing an earlier import (replace_batch) is one write: counts and means cannot double.
    With "mapping": null the preview gives only the facts of the file (encoding, delimiter, "columns" with their titles, "suggested", no rows) and the commit refuses
    ("bad_mapping"). "rows" are row numbers as a spreadsheet shows them (the header is row 1); the rows of another participant are only counted and cannot be chosen
    ("row_not_importable", 400). The commit is worked out from ONE snapshot of the answers and written against that revision: a save in between is a 409 "conflict",
    never a doubled import. A time without a zone is read in the zone of the RECORDING (not the one of the --signals files); "offset_min" shifts clock times by whole
    minutes (the file's own time stays in t_file_ms).
    A file that cannot be used is a 400 {"error", "code", "row"?, "column"?} (the sentence names a row and column NUMBER, never a cell): the codes of
    survey_import.MESSAGES; 409 for import_exists, batch_unknown, too_many_answers, nothing_to_import and for a revision that is out of date ("conflict").
"""
from __future__ import annotations

import csv
import io

from . import library, routes, survey, survey_import, survey_store
from .annotations import Conflict, StoreError
from .survey_import import ImportRefused
from .survey_store import DefinitionConflict, DefinitionFolder, InvalidDefinition, Refused
from .routes import HttpError, Request, Response, route

routes.feature("survey")

RID = r"(?P<rid>[0-9a-f]{16})"
SID = r"(?P<sid>[^/]{1,100})"
MAX_TABLE_SURVEYS = 5
CLASH_CODES = frozenset({"import_exists", "batch_unknown", "too_many_answers", "nothing_to_import"})
CONFLICT_TEXT = "The survey answers of this recording were changed somewhere else. They have been loaded again; please make your change once more."
NEEDED_TEXT = "Choose a questionnaire first."
UNKNOWN_TEXT = "GazeWake has no questionnaire with that id. Choose one from the list."
INVALID_TEXT = "This questionnaire has problems that must be fixed first (see the Survey tab), so it cannot be used now."
NOTHING_TEXT = "There is nothing to save: the request has no answer to set or remove."
BAD_BODY_TEXT = "The request does not have the shape GazeWake expects. Reload the page and try again."


def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    """The one way to refuse: a plain sentence and a short code (and `more` fields, such as the revision of a 409)."""
    return HttpError(status, text, fields={"code": code, **more})


def _from(e: Refused) -> HttpError:
    """A Refused of the store as the answer: 400 (409 for a name that a link or folder holds), with its code and its extra fields."""
    return _refuse(409 if e.code == "file_blocked" else 400, str(e), e.code, **e.fields)


def _definitions(req: Request) -> DefinitionFolder:
    try:
        return DefinitionFolder(req.registry.annotations_dir)
    except StoreError as e:
        raise _refuse(500, str(e), "not_readable") from None


def _answers_store(req: Request) -> survey_store.AnswerStore:
    """The answers store of this recording: next to its annotations, under the same key."""
    notes = req.store()
    try:
        return survey_store.shared_store(notes.folder, notes.key)
    except StoreError as e:
        raise _refuse(500, str(e), "not_readable") from None


def _body(req: Request, allowed: set[str]) -> dict:
    """The JSON body of a write route (read FIRST: this call checks the Origin, the content type and the size), as an object with only known fields."""
    body = req.json()
    if not isinstance(body, dict) or set(body) - allowed:
        raise _refuse(400, BAD_BODY_TEXT, "bad_request")
    return body


def _entry(req: Request, sid) -> dict | None:
    try:
        return _definitions(req).read(sid)
    except Refused as e:
        raise _from(e) from None
    except StoreError as e:
        raise _refuse(500, str(e), "not_readable") from None


def _usable(req: Request, sid) -> dict:
    """The entry of a questionnaire that exists and can be used, else a 400 (unknown_survey, survey_invalid). Never a 404."""
    entry = _entry(req, sid)
    if entry is None:
        raise _refuse(400, UNKNOWN_TEXT, "unknown_survey")
    if not entry["ok"]:
        raise _refuse(400, INVALID_TEXT, "survey_invalid")
    return entry


def _query_sid(req: Request) -> str | None:
    sid = req.query.get("survey")
    return sid if sid else None


def _flag(req: Request, key: str, default: bool) -> bool:
    raw = req.query.get(key)
    if raw in (None, ""):
        return default
    if raw in ("0", "1"):
        return raw == "1"
    raise _refuse(400, f"The value '{key}' must be 0 or 1.", "bad_option")


def _style(req: Request) -> str:
    style = req.query.get("style") or "csv"
    if style not in survey.STYLES:
        raise _refuse(400, "The style must be csv (comma and decimal point) or excel_de (semicolon and decimal comma).", "bad_style")
    return style


# ---------------------------------------------------------------------------------------------------------------------------------
# the questionnaires
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/survey/list")
def list_route(req: Request) -> Response:
    try:
        listing = _definitions(req).list()
    except StoreError as e:
        raise _refuse(500, str(e), "not_readable") from None
    return Response.json({"version": 1, "surveys": listing["surveys"], "example": {"id": survey.EXAMPLE_ID, "text": survey.EXAMPLE_TOML},
                          "limits": {**survey.LIMITS, **survey_store.limits()}, "notes": listing["notes"]})


def _remove(req: Request, sid: str, etag) -> Response:
    try:
        _definitions(req).remove(sid, etag)
    except Refused as e:
        raise _from(e) from None
    except DefinitionConflict as c:
        raise _refuse(409, survey_store.TEXT_CHANGED_ELSEWHERE, "changed_elsewhere", etag=c.etag) from None
    except StoreError as e:
        raise _refuse(500, str(e), "not_removed") from None
    return Response.json({"version": 1, "removed": True, "id": sid})


@route("PUT", r"api/survey/" + SID)
def put_survey(req: Request) -> Response:
    body = _body(req, {"etag", "text", "remove"})
    sid = req.params["sid"]
    if "etag" not in body or (body.get("remove") is not None and body["remove"] is not True):
        raise _refuse(400, "The request needs the 'etag' of the questionnaire (or null for a new one) and its 'text'.", "bad_request")
    if body.get("remove") is True:
        if "text" in body:
            raise _refuse(400, BAD_BODY_TEXT, "bad_request")
        return _remove(req, sid, body["etag"])
    if "text" not in body:
        raise _refuse(400, "The request needs the 'etag' of the questionnaire (or null for a new one) and its 'text'.", "bad_request")
    try:
        entry = _definitions(req).save(sid, body["text"], body["etag"])
    except InvalidDefinition as e:
        raise _refuse(400, str(e), e.code, errors=e.errors) from None
    except Refused as e:
        raise _from(e) from None
    except DefinitionConflict as c:
        raise _refuse(409, survey_store.TEXT_CHANGED_ELSEWHERE, "changed_elsewhere", etag=c.etag) from None
    except StoreError as e:
        raise _refuse(500, str(e), "not_saved") from None
    return Response.json({"version": 1, "survey": entry})


@route("PUT", r"api/survey/" + SID + r"/remove")
def remove_survey(req: Request) -> Response:
    body = _body(req, {"etag"})
    if "etag" not in body:
        raise _refuse(400, "The request needs the 'etag' of the questionnaire.", "bad_request")
    return _remove(req, req.params["sid"], body["etag"])


@route("POST", r"api/survey/check")
def check_route(req: Request) -> Response:
    body = _body(req, {"text"})
    text = body.get("text")
    if not isinstance(text, str):
        raise _refuse(400, survey_store.TEXT_NOT_TEXT, "bad_text")
    parsed = survey.parse_definition(text)
    problem = survey.check_id(parsed["id"]) if parsed["id"] is not None and parsed["ok"] else None
    errors = list(parsed["errors"])
    if problem is not None:                                              # (parse_definition already refuses these ids: a belt for a future change of either)
        errors.append({"line": None, "column": None, "message": problem, "code": "bad_id", "question": None})
    ok = parsed["ok"] and problem is None
    return Response.json({"version": 1, "ok": ok, "id": parsed["id"], "errors": errors, "summary": survey.summarize(parsed["definition"]) if ok else None})


# ---------------------------------------------------------------------------------------------------------------------------------
# the answers of a recording
# ---------------------------------------------------------------------------------------------------------------------------------
def _duration_ms(session) -> float:
    return float(session.neon.duration_ns) / 1e6


def _section(entry: dict | None, section: dict) -> dict:
    """The answers of one questionnaire as the page gets them: every answer with its status against the questionnaire as it is NOW."""
    state = "missing" if entry is None else "ok" if entry["ok"] else "invalid"
    definition = entry["definition"] if state == "ok" else None
    answers = []
    counts = {"answers": 0, "not_in_questionnaire": 0, "no_longer_fits": 0}
    for a in section["answers"]:
        status = survey.answer_status(definition, a) if definition is not None else (survey.STATUS_ORPHAN if state == "missing" else None)
        answers.append({**a, "status": status})
        counts["answers"] += 1
        if status in (survey.STATUS_ORPHAN, survey.STATUS_NO_FIT):
            counts[status] += 1
    info = section["imports"]
    seen: dict[str, int] = {}
    for a in section["answers"]:
        if a.get("batch"):
            seen[a["batch"]] = seen.get(a["batch"], 0) + 1
    imports = [{"batch": b, "answers": n, **{"offset_min": 0, "time_format": "", "time_zone": "", "encoding": "", "rows": 0, **info.get(b, {})}} for b, n in sorted(seen.items())]
    return {"definition": state, "etag": entry["etag"] if entry is not None else None, "answers": answers, "counts": counts, "imports": imports}


def _answer(req: Request, session, store: survey_store.AnswerStore, only: str | None, strict: bool = True) -> dict:
    """The JSON of GET and PUT: the revision and the answers come from one read of the store. `strict`: a questionnaire that is neither in the folder nor in
    the answers is a 400 (a GET); a PUT that has just erased the last answers of a questionnaire that is gone is not."""
    doc = store.document()
    sids = [only] if only else sorted(doc["surveys"])
    out = {}
    for sid in sids:
        section = doc["surveys"].get(sid)
        entry = _entry(req, sid) if survey.check_id(sid) is None else None           # (an id in the file that cannot be a questionnaire id has no questionnaire)
        if section is None and entry is None and strict:
            raise _refuse(400, UNKNOWN_TEXT, "unknown_survey")
        out[sid] = _section(entry, section or {"answers": [], "imports": {}})
    return {"version": 1, "revision": doc["revision"], "duration_ms": _duration_ms(session),
            "limits": {"answers": survey_store.MAX_ANSWERS, "answer_surveys": survey_store.MAX_ANSWER_SURVEYS, "set_items": survey_store.MAX_SET_ITEMS,
                       "text_chars": survey.MAX_TEXT_ANSWER_CHARS},
            "notes": [store.load_note] if store.load_note else [], "surveys": out}


@route("GET", r"api/rec/" + RID + r"/survey")
def get_answers(req: Request) -> Response:
    session = req.session()
    sid = _query_sid(req)
    if sid is not None:
        problem = survey.check_id(sid)
        if problem is not None:
            raise _refuse(400, problem, "bad_id")
    return Response.json(_answer(req, session, _answers_store(req), sid))


def _revision(body: dict):
    revision = body.get("revision")
    if "revision" not in body or (revision is not None and (type(revision) is not int or revision < 0)):
        raise _refuse(400, "The request needs a 'revision' (a whole number, or null).", "bad_revision")
    return revision


def _flag_in(body: dict, key: str) -> bool:
    value = body.get(key, False)
    if not isinstance(value, bool):
        raise _refuse(400, f"The field '{key}' must be true or false.", "bad_request")
    return value


@route("PUT", r"api/rec/" + RID + r"/survey")
def put_answers(req: Request) -> Response:
    body = _body(req, {"revision", "survey", "set", "remove", "clear_survey", "clear_all"})        # FIRST: this call checks the Origin, the content type and the size
    session = req.session()
    revision = _revision(body)
    store = _answers_store(req)
    try:
        if _flag_in(body, "clear_all"):
            if set(body) - {"revision", "clear_all"}:
                raise _refuse(400, BAD_BODY_TEXT, "bad_request")
            store.clear_all(revision)
            return Response.json(_answer(req, session, store, None))
        sid = body.get("survey")
        if not isinstance(sid, str):
            raise _refuse(400, NEEDED_TEXT, "survey_needed")
        problem = survey.check_id(sid)
        if problem is not None:
            raise _refuse(400, problem, "bad_id")
        items, remove, clear = body.get("set", []), body.get("remove", []), _flag_in(body, "clear_survey")
        if not isinstance(items, list) or not isinstance(remove, list) or not all(isinstance(x, str) for x in remove):
            raise _refuse(400, BAD_BODY_TEXT, "bad_request")
        if not (items or remove or clear):
            raise _refuse(400, NOTHING_TEXT, "nothing_to_save")
        entry = _entry(req, sid)
        if items:
            if entry is None:
                raise _refuse(400, UNKNOWN_TEXT, "unknown_survey")
            if not entry["ok"]:
                raise _refuse(400, INVALID_TEXT, "survey_invalid")
        elif entry is None and sid not in store.document()["surveys"]:
            raise _refuse(400, UNKNOWN_TEXT, "unknown_survey")                  # (erasing and removing need no usable questionnaire, but it must be a known one)
        store.apply(sid, entry["definition"] if entry is not None and entry["ok"] else None, expected_revision=revision, set_items=items, remove_ids=remove,
                    clear=clear, duration_ms=_duration_ms(session))
    except Conflict as c:                                                       # the page asks again and finds the newest answers
        raise _refuse(409, CONFLICT_TEXT, "conflict", revision=c.revision) from None
    except Refused as e:
        raise _from(e) from None
    except StoreError as e:
        raise _refuse(500, str(e), "not_saved") from None
    return Response.json(_answer(req, session, store, sid, strict=False))


# ---------------------------------------------------------------------------------------------------------------------------------
# the two files
# ---------------------------------------------------------------------------------------------------------------------------------
def _records(store: survey_store.AnswerStore, sid: str) -> list[dict]:
    return store.document()["surveys"].get(sid, {"answers": []})["answers"]


@route("GET", r"api/rec/" + RID + r"/survey/answers\.csv")
def answers_file(req: Request) -> Response:
    session = req.session()
    sid = _query_sid(req)
    if sid is None:
        raise _refuse(400, NEEDED_TEXT, "survey_needed")
    style, include_text = _style(req), _flag(req, "text", False)
    entry = _usable(req, sid)
    store = _answers_store(req)
    try:
        data = survey.answers_csv(entry["definition"], _records(store, sid), t0_ns=session.neon.start_ns, tz=session.tz, style=style, include_text=include_text)
    except ValueError:
        raise _refuse(500, "GazeWake could not write the answers of this recording.", "not_written") from None
    return Response.csv(data, f"gazewake_survey_{sid}_answers.csv")


def _numeric_names(entries: list[dict], include_text: bool) -> set[str]:
    """The names of the appended columns that hold numbers (the others hold labels or text): a scale or number question, the code columns, the counts."""
    names: set[str] = set()
    for e in entries:
        d = e["definition"]
        for q in d["questions"]:
            if q["type"] == "text" and not include_text:
                continue
            base = f"survey_{d['id']}_{q['id']}"
            if q["type"] in ("scale", "number"):
                names.add(base)
            names.add(base + "_code")
        names.update((f"survey_{d['id']}_answers_in_minute", f"survey_{d['id']}_after_repeated"))
    return names


def _excel_de(data: bytes, original_columns: int, numeric_appended: set[str]) -> bytes:
    """The joined table for Excel with German or Austrian settings: semicolons between the cells and a decimal comma in every column of numbers (the signal columns
    of the table, between the two times and `annotations`, and the numeric survey columns). Times, labels and text are left as they are."""
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    header = rows[0]
    numeric = set(range(2, original_columns - 1)) | {i for i, name in enumerate(header) if i >= original_columns and name in numeric_appended}
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows[1:]:
        writer.writerow([cell.replace(".", ",") if i in numeric else cell for i, cell in enumerate(row)])
    return (survey.BOM + out.getvalue()).encode("utf-8")


@route("GET", r"api/rec/" + RID + r"/survey/table_with_survey\.csv")
def table_file(req: Request) -> Response:
    session = req.session()
    raw = _query_sid(req)
    if raw is None:
        raise _refuse(400, NEEDED_TEXT, "survey_needed")
    sids = list(dict.fromkeys(raw.split(",")))
    if len(sids) > MAX_TABLE_SURVEYS:
        raise _refuse(400, f"A table can hold the answers of at most {MAX_TABLE_SURVEYS} questionnaires.", "bad_option")
    style = _style(req)
    repeat, include_text = _flag(req, "repeat", True), _flag(req, "text", False)
    entries = []
    for sid in sids:
        problem = survey.check_id(sid)
        if problem is not None:
            raise _refuse(400, problem, "bad_id")
        entries.append(_usable(req, sid))
    owner: dict[str, str] = {}                                                  # column name -> questionnaire: survey_<id>_<question> can read alike for two pairs (a + b_c, a_b + c)
    for e in entries:
        for name in survey.appended_columns(e["definition"], include_text):
            if owner.setdefault(name, e["id"]) != e["id"]:
                raise _refuse(400, f"The questionnaires {owner[name]} and {e['id']} would put a column with the same name into the table. Download them one at a time.", "column_clash")
    store = _answers_store(req)
    doc = store.document()
    try:
        table = session.table_csv(req.store().items())
        table_header = next(csv.reader(io.StringIO(table.decode("utf-8-sig"), newline="")))
        joined = survey.join_table(table, [(e["definition"], doc["surveys"].get(e["id"], {"answers": []})["answers"]) for e in entries], t0_ns=session.neon.start_ns,
                                   duration_ms=_duration_ms(session), walk=session.effective_walk(), repeat=repeat, include_text=include_text)
    except ValueError as e:                                                     # (the sentences of join_table are plain and hold nothing of the data, for example "A column name would appear twice in the table.")
        raise _refuse(500, "GazeWake could not join the answers to the table of this recording. " + str(e), "not_written") from None
    data = joined["data"]
    if style == "excel_de":
        data = _excel_de(data, len(table_header), _numeric_names(entries, include_text))
    return Response.csv(data, f"gazewake_{'_'.join(sids)}_table_with_survey.csv")


# ---------------------------------------------------------------------------------------------------------------------------------
# the import
# ---------------------------------------------------------------------------------------------------------------------------------
def _import_refusal(e: ImportRefused) -> HttpError:
    more = {k: v for k, v in (("row", e.row), ("column", e.column)) if v is not None}
    return _refuse(409 if e.code in CLASH_CODES else 400, str(e), e.code, **more)


@route("POST", r"api/rec/" + RID + r"/survey/import/(?P<step>preview|commit)")
def import_route(req: Request) -> Response:
    body = _body(req, {"survey", "file", "csv", "mapping", "offset_min", "rows", "replace_batch", "overwrite", "revision"})
    step = req.params["step"]
    if ("file" in body) == ("csv" in body):
        raise _refuse(400, "The request needs the text of the file, in the field 'file'.", "bad_request")
    text = body["file"] if "file" in body else body["csv"]
    mapping, offset, rows = body.get("mapping"), body.get("offset_min", 0), body.get("rows")
    replace, overwrite = body.get("replace_batch", []), body.get("overwrite", False)
    sid = body.get("survey")
    if (not isinstance(text, str) or not isinstance(sid, str) or not (mapping is None or isinstance(mapping, dict)) or type(offset) is not int
            or not (rows is None or isinstance(rows, list)) or not isinstance(replace, list) or not isinstance(overwrite, bool)):
        raise _refuse(400, BAD_BODY_TEXT, "bad_request")
    if step == "commit" and mapping is None:
        raise _refuse(400, survey_import.MESSAGES["bad_mapping"], "bad_mapping")
    revision = body.get("revision")
    if revision is not None and (type(revision) is not int or revision < 0):
        raise _refuse(400, "The revision must be a whole number or null.", "bad_revision")
    session = req.session()
    problem = survey.check_id(sid)
    if problem is not None:
        raise _refuse(400, problem, "bad_id")
    entry = _usable(req, sid)
    store = _answers_store(req)
    doc = store.document()                                                      # ONE snapshot: the import is worked out from it and written only if it is still the newest
    existing = doc["surveys"].get(sid, {"answers": []})["answers"]
    if step == "commit" and revision is not None and revision != doc["revision"]:
        raise _refuse(409, CONFLICT_TEXT, "conflict", revision=doc["revision"])
    library_entry = req.registry.entries.get(req.params["rid"])
    parts = library.study_parts(library_entry.zip_path) if library_entry is not None else None
    facts = dict(start_ns=session.neon.start_ns, duration_ms=_duration_ms(session), tz=session.tz, offset_min=offset,
                 participant_match=survey_import.participant_matcher(parts), existing=existing, rows=rows, replace_batch=replace, overwrite=overwrite)
    try:
        if step == "preview":
            out = survey_import.preview(text, entry["definition"], mapping, **facts)
            out.update(survey=sid, revision=doc["revision"], matching_available=parts is not None)
            return Response.json(out)
        result = survey_import.commit(text, entry["definition"], mapping, **facts)
        info = result["batch_info"]
        imports = {result["batch"]: {k: info[k] for k in ("offset_min", "time_format", "time_zone", "encoding", "rows")}}
        store.apply(sid, entry["definition"], expected_revision=doc["revision"], set_items=result["set"], remove_ids=result["remove"], duration_ms=_duration_ms(session),
                    imports=imports, from_import=True)
    except ImportRefused as e:
        raise _import_refusal(e) from None
    except Conflict as c:
        raise _refuse(409, CONFLICT_TEXT, "conflict", revision=c.revision) from None
    except Refused as e:
        raise _from(e) from None
    except StoreError as e:
        raise _refuse(500, str(e), "not_saved") from None
    out = _answer(req, session, store, sid)
    out["imported"] = {"batch": result["batch"], "counts": result["counts"], "conflicts": result["conflicts"], "notes": result["notes"]}
    return Response.json(out)
