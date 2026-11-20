"""Validators for the JSON and the file that the routes of the face add-on ("face", gazewake/api_face.py) answer. Written out by hand and standard library only: nothing here imports the feature, so a
change of the feature that breaks the shape breaks a test. Each `check_*` returns a list of problems (empty = fine); `contract.assert_ok` raises on a list.

The shapes are those of the docstring of gazewake/api_face.py (which follow the reader of the tab, gazewake/web/js/face.js). The rule of the status codes is the one of docs/INTERFACES.md section 9
(400, 409, 412, and for a file that is too big 413; never 403 or 404 for a refusal of the feature); contract.check_gate_refusal is the shared lint.
"""
import math
import re

import contract

STATES = ("no_file", "several_files", "refused", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled")
FILE_STATES = ("no_file", "several_files", "refused", "unreadable")
GIVEN_STATES = ("ready", "running", "done", "failed", "cancelled")
JOB_STATES = ("running", "done", "failed", "cancelled")
CAVEAT_IDS = ("movement_only", "estimates", "unchecked_here", "conditions", "scale", "gaps", "clock", "privacy")
LICENCE_CLASSES = ("permissive", "copyleft", "research-only", "commercial", "unknown")
STATUS_KEYS = {"version", "state", "text", "experimental", "revision", "problem", "notice", "caveats", "notes", "files", "file", "engines", "confirmation", "job", "outcome", "result", "alignment",
               "reload_note", "limits", "can"}
NOTE_KEYS = {"cannot_check", "fingerprint", "scene_limit", "engine_limit", "no_engine", "facs_review"}
FILE_KEYS = {"kind", "size_bytes", "modified", "usable", "why_not", "mark"}
ONE_FILE_KEYS = {"kind", "size_bytes", "modified", "mark"}
ENGINE_KEYS = {"id", "name", "version", "licence", "licence_class", "declared", "usable", "why_not", "mark", "stamp_limit"}
CONFIRMATION_KEYS = {"version", "text", "licence_statement", "reference_hint", "given", "changed", "given_utc", "reference", "engine"}
CAN_KEYS = {"confirm", "revoke", "start", "cancel", "attach", "forget", "download"}
PROGRESS_KEYS = {"version", "state", "fraction", "rows", "stopping", "code", "text", "says"}
RESULT_KEYS = {"source", "stamp", "analysed_utc", "attached", "rows", "rows_usable", "bin_ms", "steps", "duration_s", "notes", "series"}
SERIES_KEYS = {"id", "label", "unit", "description", "lo", "hi", "n", "n_numbers", "min", "max", "mean"}
OUTCOME_KEYS = {"state", "code", "text", "says"}
MARK_RE = re.compile(r"^[0-9a-f]{12}$")
ENGINE_RE = re.compile(r"^[0-9a-f]{8}$")
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,59}$")
TRACK_RE = re.compile(r"^face_(au[0-9]{2}_[rc]_est|usable_est)$")
UTC_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
DECLARED = "declared by whoever set it up"
CSV_NAME = "face_estimates.csv"


def _num(x) -> bool:
    return type(x) in (int, float) and math.isfinite(x)


def _sentence(x) -> bool:
    return isinstance(x, str) and len(x) <= 700 and " " in x.strip() and x.strip()[-1] in ".!?" and "\n" not in x.strip() and "traceback" not in x.lower()


def check_progress(d) -> list[str]:
    if not isinstance(d, dict) or set(d) != PROGRESS_KEYS:
        return [f"progress: the keys must be {sorted(PROGRESS_KEYS)}"]
    p = []
    if d["version"] != 1:
        p.append("progress.version must be 1")
    if d["state"] not in ("none", *JOB_STATES):
        p.append(f"progress.state {d['state']!r}")
    if not (_num(d["fraction"]) and 0 <= d["fraction"] <= 1):
        p.append("progress.fraction must be a number from 0 to 1")
    if not (type(d["rows"]) is int and d["rows"] >= 0):
        p.append("progress.rows must be a whole number of 0 or more")
    if type(d["stopping"]) is not bool or (d["stopping"] and d["state"] != "running"):
        p.append("progress.stopping must be a bool, true only for a running job")
    if (d["code"] is None) != (d["text"] is None) or (d["code"] is not None and not (CODE_RE.match(str(d["code"])) and _sentence(d["text"]))):
        p.append("progress.code and progress.text go together: a short word and a sentence")
    if d["state"] in ("failed", "cancelled") and d["code"] is None:
        p.append("a failed or stopped job says why")
    if d["state"] in ("running", "done", "none") and d["code"] is not None:
        p.append("a job that runs, is done or does not exist has no code")
    if d["says"] is not None and not (isinstance(d["says"], str) and d["says"].startswith("The program says") and len(d["says"]) <= 240 and "\n" not in d["says"]):
        p.append("progress.says is null or 'The program says ...' (at most 240 characters, one line)")
    return p


def check_series(s, steps) -> list[str]:
    if not isinstance(s, dict) or set(s) != SERIES_KEYS:
        return [f"series: the keys must be {sorted(SERIES_KEYS)}"]
    p = []
    if not TRACK_RE.match(str(s["id"])):
        p.append(f"series id {s['id']!r} is not of the form face_au<nn>_<r|c>_est or face_usable_est")
    if not (isinstance(s["label"], str) and "estimated" in s["label"].lower()):
        p.append(f"series {s['id']}: the label must say 'estimated'")
    if not (isinstance(s["unit"], str) and s["unit"] and "estimated" in s["unit"].lower() or s["id"] == "face_usable_est"):
        p.append(f"series {s['id']}: the unit must say 'estimated' (the share of usable frames is a share)")
    if not (isinstance(s["description"], str) and _sentence(s["description"])):
        p.append(f"series {s['id']}: the description is a sentence")
    if not (_num(s["lo"]) and _num(s["hi"]) and s["lo"] < s["hi"]):
        p.append(f"series {s['id']}: lo < hi")
    if s["n"] != steps or not (type(s["n_numbers"]) is int and 0 <= s["n_numbers"] <= s["n"]):
        p.append(f"series {s['id']}: n is the number of steps and n_numbers a count within it")
    stats = (s["min"], s["max"], s["mean"])
    if s["n_numbers"] == 0:
        if any(x is not None for x in stats):
            p.append(f"series {s['id']}: a series without numbers has no min, max or mean")
    elif not all(_num(x) for x in stats) or not (s["min"] <= s["mean"] <= s["max"] or math.isclose(s["mean"], s["min"], abs_tol=0.0006) or math.isclose(s["mean"], s["max"], abs_tol=0.0006)):
        p.append(f"series {s['id']}: min <= mean <= max must hold (to the rounding)")
    elif _num(s["lo"]) and (s["min"] < s["lo"] - 1e-9 or s["max"] > s["hi"] + 1e-9):
        p.append(f"series {s['id']}: the numbers must lie inside the scale")
    return p


def check_result(d) -> list[str]:
    if not isinstance(d, dict) or set(d) != RESULT_KEYS:
        return [f"result: the keys must be {sorted(RESULT_KEYS)}"]
    p = []
    if d["source"] not in ("table", "program"):
        p.append("result.source is 'table' or 'program'")
    if (d["source"] == "table") != (d["stamp"] is None) or (d["stamp"] is not None and not (isinstance(d["stamp"], str) and d["stamp"].startswith("Made by the program") and DECLARED in d["stamp"])):
        p.append("result.stamp: null for a table, else 'Made by the program ...' with the licence class 'declared by whoever set it up'")
    if not (isinstance(d["analysed_utc"], str) and UTC_RE.match(d["analysed_utc"])):
        p.append("result.analysed_utc is a date like 2026-11-17T10:00:00Z")
    if type(d["attached"]) is not bool:
        p.append("result.attached is a bool")
    if not (type(d["rows"]) is int and type(d["rows_usable"]) is int and 0 <= d["rows_usable"] <= d["rows"]) or d["bin_ms"] != 200:
        p.append("result.rows, rows_usable (within rows) and bin_ms (200)")
    if not (type(d["steps"]) is int and d["steps"] >= 0) or not _num(d["duration_s"]) or abs(d["duration_s"] - d["steps"] * 0.2) > 0.0006:
        p.append("result.steps and duration_s (steps times 0.2)")
    if not (isinstance(d["notes"], list) and all(_sentence(n) for n in d["notes"])):
        p.append("result.notes are sentences")
    series = d["series"]
    if not (isinstance(series, list) and 2 <= len(series) <= 41) or not isinstance(d["steps"], int):
        return p + ["result.series is a list of 2 to 41 series"]
    ids = [s.get("id") for s in series if isinstance(s, dict)]
    if ids[-1:] != ["face_usable_est"] or len(set(ids)) != len(ids):
        p.append("the share of usable frames is the last series and no id is used twice")
    for s in series:
        p += check_series(s, d["steps"])
    return p


def check_status(d, *, state=None) -> list[str]:
    """The status document. `state`, when given, is the state it must have."""
    if not isinstance(d, dict) or set(d) != STATUS_KEYS:
        return [f"status: the keys must be exactly {sorted(STATUS_KEYS)}" + ("" if not isinstance(d, dict) else f" (extra {sorted(set(d) - STATUS_KEYS)}, missing {sorted(STATUS_KEYS - set(d))})")]
    p = []
    if d["version"] != 1:
        p.append("status.version must be 1")
    if d["state"] not in STATES:
        return p + [f"status.state {d['state']!r} is not one of {STATES}"]
    if state is not None and d["state"] != state:
        p.append(f"status.state is {d['state']!r}, expected {state!r}")
    st = d["state"]
    if not _sentence(d["text"]) or not _sentence(d["experimental"]):
        p.append("status.text and status.experimental must be plain sentences")
    elif "experimental" not in d["experimental"].lower() or "not validated" not in d["experimental"].lower():
        p.append("status.experimental must say that the add-on is experimental and not validated")
    if type(d["revision"]) is not int or d["revision"] < 0:
        p.append("status.revision is a whole number of 0 or more")
    if d["problem"] is not None and not (isinstance(d["problem"], dict) and set(d["problem"]) == {"code", "text"} and CODE_RE.match(str(d["problem"]["code"])) and _sentence(d["problem"]["text"])):
        p.append("status.problem must be null or {code, text}")
    if d["problem"] is not None and st not in ("unreadable", "refused", "several_files"):
        p.append("a problem of the file belongs to the states 'unreadable', 'refused' and 'several_files'")
    if d["notice"] is not None and not (isinstance(d["notice"], dict) and set(d["notice"]) == {"code", "text"} and CODE_RE.match(str(d["notice"]["code"])) and _sentence(d["notice"]["text"])):
        p.append("status.notice must be null or {code, text}")
    caveats = d["caveats"]
    if not (isinstance(caveats, list) and [c.get("id") for c in caveats if isinstance(c, dict)] == list(CAVEAT_IDS) and all(set(c) == {"id", "text"} and _sentence(c["text"]) for c in caveats)):
        p.append(f"status.caveats must be exactly the eight {CAVEAT_IDS}, each with a sentence")
    notes = d["notes"]
    if not (isinstance(notes, dict) and set(notes) == NOTE_KEYS and all(_sentence(notes[k]) for k in NOTE_KEYS - {"facs_review"}) and (notes["facs_review"] is None or _sentence(notes["facs_review"]))):
        p.append(f"status.notes must hold the sentences {sorted(NOTE_KEYS)} (facs_review may be null)")
    files = d["files"]
    if not (isinstance(files, list) and len(files) <= 24):
        p.append("status.files is a list")
    else:
        for f in files:
            if not (isinstance(f, dict) and set(f) == FILE_KEYS and f["kind"] in ("table", "video", "archive") and type(f["size_bytes"]) is int and f["size_bytes"] >= 0
                    and (f["modified"] is None or DATE_RE.match(str(f["modified"]))) and type(f["usable"]) is bool and (f["usable"] == (f["why_not"] is None))
                    and (f["why_not"] is None or _sentence(f["why_not"])) and (f["mark"] is None or MARK_RE.match(str(f["mark"])))):
                p.append(f"status.files entry {f!r}: kind, size_bytes, modified (a date), usable, why_not (a sentence exactly when not usable), mark")
    one = d["file"]
    if st in FILE_STATES:
        if one is not None:
            p.append(f"state {st}: there is no file to describe")
    elif not (isinstance(one, dict) and set(one) == ONE_FILE_KEYS and one["kind"] in ("table", "video") and type(one["size_bytes"]) is int and (one["modified"] is None or DATE_RE.match(str(one["modified"])))
              and (one["mark"] is None or MARK_RE.match(str(one["mark"]))) and (one["kind"] == "video" or one["mark"] is not None or st == "running")):
        p.append(f"status.file must have exactly the keys {sorted(ONE_FILE_KEYS)} (a table has a mark)")
    engines = d["engines"]
    if not (isinstance(engines, list) and len(engines) <= 8):
        p.append("status.engines is a list of at most 8")
    else:
        for e in engines:
            if not (isinstance(e, dict) and set(e) == ENGINE_KEYS and ENGINE_RE.match(str(e["id"])) and e["licence_class"] in LICENCE_CLASSES and e["declared"] == DECLARED and type(e["usable"]) is bool
                    and (e["usable"] == (e["why_not"] is None)) and (e["mark"] is None or MARK_RE.match(str(e["mark"]))) and all(isinstance(e[k], str) for k in ("name", "version", "licence"))):
                p.append(f"status.engines entry {e!r}")
    c = d["confirmation"]
    if not (isinstance(c, dict) and set(c) == CONFIRMATION_KEYS and c["version"] == 1 and isinstance(c["text"], str) and _sentence(c["licence_statement"]) and _sentence(c["reference_hint"])
            and type(c["given"]) is bool and type(c["changed"]) is bool and not (c["given"] and c["changed"])):
        p.append("status.confirmation must be {version, text, licence_statement, reference_hint, given, changed, given_utc, reference, engine} with given and changed not both true")
    else:
        if c["given"] != (st in GIVEN_STATES):
            p.append(f"state {st}: the confirmation is {'given' if c['given'] else 'not given'}")
        if c["given"] and not (isinstance(c["given_utc"], str) and UTC_RE.match(c["given_utc"]) and isinstance(c["reference"], str) and c["reference"]):
            p.append("a confirmation that is given has its date and its reference")
        if not c["given"] and (c["given_utc"] is not None or c["reference"] is not None or c["engine"] is not None):
            p.append("a confirmation that is not given shows no date, reference or program")
        if c["engine"] is not None and not ENGINE_RE.match(str(c["engine"])):
            p.append("confirmation.engine is null or 8 hex characters")
    if (st == "running") != (d["job"] is not None):
        p.append("status.job is set exactly when the state is 'running'")
    elif d["job"] is not None:
        p += check_progress(d["job"])
        if d["job"]["state"] != "running":
            p.append("the job of the status runs")
    o = d["outcome"]
    if o is not None and not (isinstance(o, dict) and set(o) == OUTCOME_KEYS and o["state"] in ("done", "failed", "cancelled") and (o["code"] is None) == (o["text"] is None)):
        p.append("status.outcome must be {state, code, text, says}")
    if (st in ("failed", "cancelled")) != (o is not None and o.get("state") in ("failed", "cancelled")):
        p.append("status.outcome is set for a failed or stopped reading")
    r = d["result"]
    if st == "done" and r is None:
        p.append("state done has numbers")
    if r is not None:
        p += check_result(r)
        if st in FILE_STATES or st == "needs_confirmation":
            p.append(f"state {st}: numbers are shown only under a confirmation that stands")
    a = d["alignment"]
    if not (isinstance(a, dict) and set(a) == {"source", "label", "hint"} and a["source"] == "face camera" and a["label"] == "Face camera (estimated)" and _sentence(a["hint"])):
        p.append("status.alignment must be {source: 'face camera', label: 'Face camera (estimated)', hint}")
    if not _sentence(d["reload_note"]) or "reload" not in d["reload_note"].lower() or "not ticked" not in d["reload_note"].lower():
        p.append("status.reload_note must say that the lines appear after a reload and are not ticked")
    lim = d["limits"]
    if not (isinstance(lim, dict) and lim.get("bin_ms") == 200 and lim.get("max_columns") == 40 and lim.get("reference") == {"min": 3, "max": 80}):
        p.append("status.limits must hold bin_ms 200, max_columns 40 and the reference limits")
    can = d["can"]
    if not (isinstance(can, dict) and set(can) == CAN_KEYS and all(type(v) is bool for v in can.values())):
        p.append(f"status.can must be bools for {sorted(CAN_KEYS)}")
    else:
        if can["cancel"] != (st == "running" and not (d["job"] or {}).get("stopping")):
            p.append("status.can.cancel: exactly while a job runs and is not stopping")
        if can["confirm"] and st != "needs_confirmation":
            p.append("status.can.confirm in a state that does not ask for it")
        if can["start"] and st not in ("ready", "done", "failed", "cancelled"):
            p.append("status.can.start in a state that cannot start a reading")
        if (can["attach"] or can["download"]) and (r is None or st in FILE_STATES or st in ("needs_confirmation", "running")):
            p.append("status.can.attach and download need numbers under a confirmation that stands, and no running job")
        if can["download"] != can["attach"]:
            p.append("attach and download go together")
        if can["revoke"] != (c["given"] if isinstance(c, dict) and "given" in c else False):
            p.append("status.can.revoke: exactly while a confirmation is given")
        if st in GIVEN_STATES and not can["forget"]:
            p.append("a confirmation that is given can always be deleted")
    return p


def check_refusal(status, body) -> list[str]:
    """A refusal of the feature: 400, 409, 412 or 413 (never 403 or 404) and a body {error: a sentence, code: a word}."""
    p = contract.check_gate_refusal(status, body)
    if status == 413 and isinstance(body, dict) and body.get("code") not in ("file_too_large", "too_many_rows", "too_many_columns", "line_too_long", "output_too_big"):
        p.append(f"413 is for a file that is too big, not for {body.get('code')!r}")
    return p


def check_csv_response(headers, body: bytes, *, series_headers=None, rows=None) -> list[str]:
    """The download: text/csv, an attachment named face_estimates.csv, a byte-order mark, CRLF lines, time_ms and time_local first, then one column per series, then program and note on EVERY row."""
    p = []
    if not headers.get("content-type", "").startswith("text/csv"):
        p.append("the download must be text/csv")
    if headers.get("content-disposition") != f'attachment; filename="{CSV_NAME}"':
        p.append(f"the download must be an attachment named {CSV_NAME}: {headers.get('content-disposition')!r}")
    if not body.startswith(b"\xef\xbb\xbf"):
        return p + ["the file must start with the byte-order mark"]
    try:
        text = body[3:].decode("utf-8")
    except UnicodeDecodeError:
        return p + ["the file must be UTF-8"]
    lines = text.split("\r\n")
    if lines[-1] != "" or "\n" in "".join(lines) or len(lines) < 2:
        return p + ["the lines must end in CRLF and there must be at least one row"]
    import csv as _csv
    table = list(_csv.reader(lines[:-1]))
    head = table[0]
    if head[:2] != ["time_ms [start of each 0.2 second step; each value is the mean of the usable frames of its step]", "time_local"] or head[-2:] != ["program", "note"]:
        p.append(f"the header must start with time_ms (that says it is the start of a step), time_local and end with program, note: {head!r}")
    middle = head[2:-2]
    if not middle or not all(re.match(r"^face_(au[0-9]{2}_[rc]_est|usable_est) \[.+\]$", h) for h in middle):
        p.append(f"the series columns carry the hedge and the unit: {middle!r}")
    if series_headers is not None and middle != list(series_headers):
        p.append("the series columns are not those that were expected")
    if rows is not None and len(table) - 1 != rows:
        p.append(f"{len(table) - 1} rows, expected {rows}")
    last = None
    for i, row in enumerate(table[1:], 1):
        if len(row) != len(head):
            p.append(f"row {i}: {len(row)} cells, the header has {len(head)}")
            break
        if not re.fullmatch(r"-?[0-9]+\.[0-9]{3}", row[0]) or not row[1].strip():
            p.append(f"row {i}: time_ms with three decimals and a local time")
            break
        if last is not None and float(row[0]) <= last:
            p.append(f"row {i}: the times must increase")
            break
        last = float(row[0])
        if any(c and not re.fullmatch(r"-?[0-9]+\.[0-9]{3}", c) for c in row[2:-2]):
            p.append(f"row {i}: a number is written with three decimals, or the cell is empty")
            break
        if not row[-2] or not row[-1] or "estimates of facial movement" not in row[-1]:
            p.append(f"row {i}: the program and the note are on every row")
            break
    return p


_PATH_LIKE = (re.compile(r"[A-Za-z]:[\\/]"), re.compile(r"\\\\"), re.compile(r"(?i)\.csv\b"), re.compile(r"(?i)\.mp4\b"), re.compile(r"(?i)\.zip\b"), re.compile(r"/(?:home|Users|tmp|var)/"),
              re.compile(r"(?i)\btraceback\b"), re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"), re.compile(r"face_tmp"), re.compile(r"face_[0-9a-f]{16}"))


def check_no_leaks(texts, secrets=()) -> list[str]:
    """Problems for the answers (strings, bytes or JSON-like values; JSON text is searched as it was written and as the values it holds): any of `secrets` (a file name stem, an id, the secret
    address, the name of a folder) and anything shaped like a path, a table or video file name, a store file name or a traceback."""
    flat: list[str] = []

    def add(x):
        if isinstance(x, bytes):
            x = x.decode("utf-8", "replace")
        if isinstance(x, str):
            flat.append(x)
        elif isinstance(x, dict):
            for k, v in x.items():
                add(k)
                add(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                add(v)
    add(texts)
    problems = []
    for text in flat:
        unescaped = text.replace("\\\\", "\\")
        for s in secrets:
            if s and (s in text or s in unescaped):
                problems.append(f"an answer holds {s!r}")
        for rx in _PATH_LIKE:
            if rx.search(text) or rx.search(unescaped):
                problems.append(f"an answer holds something shaped like a path, a file name or a traceback ({rx.pattern}): {text[:60]!r}")
    return problems
