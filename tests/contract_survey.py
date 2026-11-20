"""Validators for the shapes of the Survey feature (gazewake/api_survey.py, docs/FEATURES_SPEC.md): the JSON of api/survey/list, of a saved questionnaire, of
api/survey/check, of api/rec/<rid>/survey, of the import preview and commit, the two downloads (answers.csv and table_with_survey.csv) and the checks that no answer
carries an identifier, a path or a participant name. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine);
`contract.assert_ok(problems)` raises AssertionError listing them. The expectations are WRITTEN OUT here on purpose (the keys, the limits, the 12 column names of the
answers file, the vocabulary of the status and the source), not imported from gazewake, so that a change in the program is noticed.

    import contract, contract_survey
    contract.assert_ok(contract_survey.check_survey_list(json))
    contract.assert_ok(contract_survey.check_survey_entry(json["surveys"][0]))
    contract.assert_ok(contract_survey.check_survey_answers(json, duration_ms=60000))
    contract.assert_ok(contract_survey.check_import_preview(json))
    contract.assert_ok(contract_survey.check_answers_csv(raw))
    contract.assert_ok(contract_survey.check_table_with_survey_csv(raw, table_raw, appended))
    contract.assert_ok(contract_survey.check_no_identifiers(raw, rid=rid, secrets=truth["secrets"]))

check_gate_response of tests/contract.py judges the refusals (400 / 409 with a sentence and a code).
"""
from __future__ import annotations

import csv
import io
import math
import re

import contract

HEX16 = re.compile(r"[0-9a-f]{16}")
ANSWER_ID = re.compile(r"[0-9a-z]{4,16}")
BATCH = re.compile(r"i[0-9a-f]{7}")
SID = re.compile(r"[a-z][a-z0-9_]{0,39}")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.(?:zip|sqlite|mp4)\b)")
BAD_TEXT_RE = re.compile(r"\b(?:nan|undefined|traceback|None)\b|Traceback|Infinity", re.IGNORECASE)
ISO_LOCAL = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")

TYPES = ["scale", "choice", "multi", "number", "text", "yesno"]
WHEN = ["after", "at"]
STATUSES = ["ok", "not_in_questionnaire", "no_longer_fits"]
SOURCES = ["viewer", "import"]
DEFINITION_STATES = ["ok", "invalid", "missing"]
ENTRY_KEYS = ["id", "file", "ok", "etag", "title", "questions", "after", "at", "size", "text", "definition", "errors", "problem"]
ERROR_KEYS = ["line", "column", "message", "code", "question"]
LIST_KEYS = ["version", "surveys", "example", "limits", "notes"]
LIST_LIMIT_KEYS = ["definition_bytes", "questions", "choices", "choice_chars", "id_chars", "title_chars", "question_chars", "help_chars", "intro_chars", "text_answer_chars",
                   "scale_limit", "number_limit", "surveys", "answers", "answer_surveys", "file_bytes", "set_items"]
ANSWERS_KEYS = ["version", "revision", "duration_ms", "limits", "notes", "surveys"]
ANSWERS_LIMIT_KEYS = ["answers", "answer_surveys", "set_items", "text_chars"]
SECTION_KEYS = ["definition", "etag", "answers", "counts", "imports"]
COUNT_KEYS = ["answers", "not_in_questionnaire", "no_longer_fits"]
IMPORT_KEYS = ["batch", "answers", "offset_min", "time_format", "time_zone", "encoding", "rows"]
PREVIEW_KEYS = {"encoding", "delimiter", "header_row", "rows_in_file", "columns", "suggested", "mapping", "can_commit", "survey", "revision", "matching_available"}
PREVIEW_MAPPING_KEYS = {"batch", "rows", "rows_more", "errors", "errors_total", "counts", "conflicts", "earlier_imports", "notes", "time_zone", "refusal"}
COMMIT_EXTRA_KEYS = ["batch", "counts", "conflicts", "notes"]
ANSWERS_HEADER = ["survey", "question_id", "question", "asked", "type", "start_video_s", "time_local", "answer", "answer_code", "skipped", "source", "status"]
STYLES = {"csv": (",", "."), "excel_de": (";", ",")}
LIMITS = {"definition_bytes": 65536, "questions": 200, "choices": 30, "surveys": 50, "answers": 3000, "answer_surveys": 20, "file_bytes": 4000000, "set_items": 500,
          "text_answer_chars": 2000}

_num = contract._num


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _keys(d, names, where, p: list[str]) -> bool:
    if not isinstance(d, dict) or list(d) != list(names):
        p.append(f"{where}: needs exactly the keys {list(names)}, got {list(d) if isinstance(d, dict) else type(d).__name__}")
        return False
    return True


def _sentences(items, where: str, p: list[str]) -> None:
    if not (isinstance(items, list) and all(isinstance(s, str) and s.strip() and s.strip()[-1] in ".!?" for s in items)):
        p.append(f"{where} must be a list of sentences (non-empty, ending in . ! or ?)")


def _no_bad_text(obj, where: str, p: list[str], skip_keys=("text", "v", "title", "question", "name", "label")) -> None:
    """No 'nan', 'undefined', 'traceback' or 'None' in a sentence; the fields that hold the person's own words are not looked at."""
    if isinstance(obj, str):
        if BAD_TEXT_RE.search(obj):
            p.append(f"{where}: the text {obj[:60]!r} holds nan / undefined / traceback / None")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k not in skip_keys:
                _no_bad_text(v, f"{where}.{k}", p, skip_keys)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _no_bad_text(v, f"{where}[{i}]", p, skip_keys)


def check_errors(errors, where: str) -> list[str]:
    p: list[str] = []
    if not isinstance(errors, list):
        return [f"{where}: errors must be a list"]
    for i, e in enumerate(errors):
        if not _keys(e, ERROR_KEYS, f"{where}[{i}]", p):
            continue
        if not (isinstance(e["message"], str) and e["message"].strip() and e["message"].rstrip()[-1] in ".?"):
            p.append(f"{where}[{i}].message must be a plain sentence ending in . or ?")
        if not (isinstance(e["code"], str) and re.fullmatch(r"[a-z][a-z_]{1,30}", e["code"])):
            p.append(f"{where}[{i}].code must be a short snake_case word")
        for k in ("line", "column", "question"):
            if e[k] is not None and not (isinstance(e[k], int) and not isinstance(e[k], bool) and e[k] >= 1):
                p.append(f"{where}[{i}].{k} must be null or a whole number from 1")
    return p


def check_definition(d, where: str = "definition") -> list[str]:
    p: list[str] = []
    if not _keys(d, ["id", "title", "intro", "format", "questions"], where, p):
        return p
    if not (isinstance(d["id"], str) and SID.fullmatch(d["id"]) and isinstance(d["title"], str) and isinstance(d["intro"], str) and d["format"] == 1):
        p.append(f"{where}: id (a-z, digits, _), title, intro (text) and format 1 are needed")
    if not (isinstance(d["questions"], list) and len(d["questions"]) <= LIMITS["questions"]):
        return p + [f"{where}.questions must be a list of at most {LIMITS['questions']}"]
    seen = set()
    common = ["id", "text", "type", "when", "required", "help"]
    settings = {"scale": ["min", "max", "min_label", "max_label"], "choice": ["choices", "ordered"], "multi": ["choices"], "number": ["unit", "low", "high"], "text": ["max_chars"],
                "yesno": []}
    for i, q in enumerate(d["questions"]):
        at = f"{where}.questions[{i}]"
        if not isinstance(q, dict) or q.get("type") not in TYPES:
            p.append(f"{at}: needs a type from {TYPES}")
            continue
        if not _keys(q, common + settings[q["type"]], at, p):
            continue
        if not (isinstance(q["id"], str) and SID.fullmatch(q["id"]) and q["id"] not in seen and not q["id"].endswith("_code") and q["id"] not in ("answers_in_minute", "after_repeated")):
            p.append(f"{at}.id must be a unique id that is not reserved")
        seen.add(q["id"])
        if q["when"] not in WHEN or not isinstance(q["required"], bool) or not isinstance(q["text"], str) or not q["text"] or not isinstance(q["help"], str):
            p.append(f"{at}: when must be after or at, required true or false, text and help text")
        if q["type"] == "scale" and not (isinstance(q["min"], int) and isinstance(q["max"], int) and -100 <= q["min"] < q["max"] <= 100):
            p.append(f"{at}: a scale needs whole numbers min < max inside -100 .. 100")
        if q["type"] in ("choice", "multi") and not (isinstance(q["choices"], list) and 1 <= len(q["choices"]) <= 30 and all(isinstance(c, str) and c for c in q["choices"])
                                                      and len(set(q["choices"])) == len(q["choices"])):
            p.append(f"{at}: choices must be 1 to 30 different labels")
        if q["type"] == "number" and not all(q[k] is None or _num(q[k]) for k in ("low", "high")):
            p.append(f"{at}: low and high must be numbers or null")
        if q["type"] == "text" and not (isinstance(q["max_chars"], int) and 1 <= q["max_chars"] <= 2000):
            p.append(f"{at}: max_chars must be 1 .. 2000")
    return p


def check_survey_entry(e, where: str = "survey") -> list[str]:
    p: list[str] = []
    if not _keys(e, ENTRY_KEYS, where, p):
        return p
    if not isinstance(e["ok"], bool) or not isinstance(e["file"], str) or not e["file"]:
        p.append(f"{where}: ok must be true or false and file a name")
    if e["id"] is not None and not (isinstance(e["id"], str) and SID.fullmatch(e["id"]) and e["file"] == e["id"] + ".toml"):
        p.append(f"{where}: id must be null or an id, and the file `<id>.toml`")
    if e["etag"] is not None and not (isinstance(e["etag"], str) and HEX16.fullmatch(e["etag"])):
        p.append(f"{where}: etag must be null or 16 lowercase hex characters")
    if e["id"] is None and (e["ok"] or e["etag"] is not None):
        p.append(f"{where}: a file with an unusable name is not ok and has no etag")
    if not all(_count(e[k]) for k in ("questions", "after", "at")) or e["after"] + e["at"] != e["questions"]:
        p.append(f"{where}: questions = after + at, whole numbers")
    if not (e["size"] is None or _count(e["size"])) or not isinstance(e["text"], str):
        p.append(f"{where}: size is null or a number, text is text")
    p += check_errors(e["errors"], f"{where}.errors")
    if e["ok"]:
        if e["errors"] or e["problem"] is not None or e["definition"] is None:
            p.append(f"{where}: a usable questionnaire has a definition and no errors")
        else:
            p += check_definition(e["definition"], f"{where}.definition")
            if e["definition"]["id"] != e["id"] or e["title"] != e["definition"]["title"] or e["questions"] != len(e["definition"]["questions"]):
                p.append(f"{where}: id, title and the number of questions must be those of the definition")
    else:
        if e["definition"] is not None or not e["errors"] or e["problem"] != (e["errors"][0]["message"] if e["errors"] else None):
            p.append(f"{where}: a questionnaire that is not usable has no definition, its errors, and the first message as its problem")
        if (e["title"], e["questions"], e["after"], e["at"]) != (None, 0, 0, 0):
            p.append(f"{where}: a questionnaire that is not usable has no title and no questions")
    _no_bad_text({k: v for k, v in e.items() if k not in ("definition",)}, where, p)
    return p


def check_survey_list(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, LIST_KEYS, "survey list", p):
        return p
    if d["version"] != 1 or not isinstance(d["surveys"], list) or len(d["surveys"]) > LIMITS["surveys"]:
        p.append("survey list: version 1 and a list of at most 50 questionnaires")
    else:
        for i, e in enumerate(d["surveys"]):
            p += check_survey_entry(e, f"survey list.surveys[{i}]")
        names = [e["file"] for e in d["surveys"] if isinstance(e, dict)]
        if names != sorted(names) or len(set(names)) != len(names):
            p.append("survey list: the files must be listed by name, once each")
    ex = d["example"]
    if not (isinstance(ex, dict) and list(ex) == ["id", "text"] and isinstance(ex["id"], str) and SID.fullmatch(ex["id"]) and isinstance(ex["text"], str) and f'id = "{ex["id"]}"' in ex["text"]):
        p.append("survey list: the example is {id, text} and the text holds that id")
    lim = d["limits"]
    if not (isinstance(lim, dict) and set(lim) == set(LIST_LIMIT_KEYS)):
        p.append(f"survey list: limits needs exactly the keys {LIST_LIMIT_KEYS}")
    else:
        for k, v in LIMITS.items():
            if lim.get(k) != v:
                p.append(f"survey list: limits.{k} must be {v}, got {lim.get(k)!r}")
    _sentences(d["notes"], "survey list.notes", p)
    return p


def check_survey_saved(d) -> list[str]:
    """The answer of a PUT of a questionnaire: {version, survey: entry} that is usable."""
    p: list[str] = []
    if not _keys(d, ["version", "survey"], "saved questionnaire", p):
        return p
    p += check_survey_entry(d["survey"], "saved questionnaire.survey")
    if isinstance(d["survey"], dict) and d["survey"].get("ok") is not True:
        p.append("saved questionnaire: a saved questionnaire is usable")
    return p


def check_survey_check(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, ["version", "ok", "id", "errors", "summary"], "check", p):
        return p
    p += check_errors(d["errors"], "check.errors")
    if d["ok"] is True:
        s = d["summary"]
        if d["errors"] or not (isinstance(s, dict) and list(s) == ["id", "title", "questions", "after", "at"] and s["id"] == d["id"] and s["after"] + s["at"] == s["questions"]):
            p.append("check: ok means no errors and a summary {id, title, questions, after, at}")
    elif d["ok"] is False:
        if d["summary"] is not None or not d["errors"]:
            p.append("check: not ok means errors and no summary")
    else:
        p.append("check: ok must be true or false")
    return p


def _value_ok(q_type: str | None, v) -> bool:
    if v is None:
        return True
    if q_type in (None, "choice", "text"):
        return isinstance(v, (str, int, float, bool, list)) and (not isinstance(v, float) or math.isfinite(v))
    if q_type == "yesno":
        return isinstance(v, bool)
    if q_type == "multi":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    return _num(v)


def check_survey_answers(d, duration_ms: float | None = None) -> list[str]:
    p: list[str] = []
    if not _keys(d, ANSWERS_KEYS, "survey answers", p):
        return p
    if d["version"] != 1 or not _count(d["revision"]) or not (_num(d["duration_ms"]) and d["duration_ms"] > 0):
        p.append("survey answers: version 1, revision (whole number), duration_ms (positive number)")
    elif duration_ms is not None and abs(d["duration_ms"] - duration_ms) > 0.01:
        p.append(f"survey answers: duration_ms is {d['duration_ms']}, expected {duration_ms}")
    if not _keys(d["limits"], ANSWERS_LIMIT_KEYS, "survey answers.limits", p) or (d["limits"]["answers"], d["limits"]["answer_surveys"], d["limits"]["set_items"], d["limits"]["text_chars"]) != (3000, 20, 500, 2000):
        p.append("survey answers: limits are 3000 answers, 20 questionnaires, 500 items, 2000 text characters")
    _sentences(d["notes"], "survey answers.notes", p)
    if not isinstance(d["surveys"], dict) or len(d["surveys"]) > LIMITS["answer_surveys"]:
        return p + ["survey answers: surveys must be an object of at most 20 questionnaires"]
    total, ids = 0, set()
    for sid, sec in d["surveys"].items():
        at = f"survey answers.surveys[{sid}]"
        if not SID.fullmatch(sid) or not _keys(sec, SECTION_KEYS, at, p):
            p.append(f"{at}: bad id or keys")
            continue
        if sec["definition"] not in DEFINITION_STATES or not (sec["etag"] is None or (isinstance(sec["etag"], str) and HEX16.fullmatch(sec["etag"]))):
            p.append(f"{at}: definition must be one of {DEFINITION_STATES}; etag null or 16 hex")
        if (sec["definition"] == "missing") != (sec["etag"] is None):
            p.append(f"{at}: a missing questionnaire has no etag, the others have one")
        counts = {"answers": 0, "not_in_questionnaire": 0, "no_longer_fits": 0}
        for i, a in enumerate(sec["answers"]):
            where = f"{at}.answers[{i}]"
            base = ["id", "q", "t_ms", "v"] + (["skipped"] if isinstance(a, dict) and "skipped" in a else []) + ["src"]
            names = base + (["batch", "t_file_ms"] if isinstance(a, dict) and a.get("src") == "import" else []) + ["status"]
            if not _keys(a, names, where, p):
                continue
            if not (isinstance(a["id"], str) and ANSWER_ID.fullmatch(a["id"])) or a["id"] in ids or not SID.fullmatch(a["q"]):
                p.append(f"{where}: id must be unique, q an id")
            ids.add(a["id"])
            if not (a["t_ms"] is None or (_num(a["t_ms"]) and 0 <= a["t_ms"] <= (d["duration_ms"] if _num(d["duration_ms"]) else 1e10))):
                p.append(f"{where}: t_ms must be null or inside the recording")
            if a["src"] not in SOURCES or a["status"] not in STATUSES + [None]:
                p.append(f"{where}: src one of {SOURCES}, status one of {STATUSES} or null")
            if "skipped" in a and (a["skipped"] is not True or a["v"] is not None):
                p.append(f"{where}: skipped is true and the value null")
            if not _value_ok(None, a["v"]):
                p.append(f"{where}: the value has a shape no answer has")
            if a["src"] == "import" and not (BATCH.fullmatch(a["batch"]) and (a["t_file_ms"] is None or _num(a["t_file_ms"]))):
                p.append(f"{where}: an import answer has its batch (i + 7 hex) and the time of the file")
            if sec["definition"] != "ok" and a["status"] not in (None, "not_in_questionnaire"):
                p.append(f"{where}: without a usable questionnaire the status is null or not_in_questionnaire")
            counts["answers"] += 1
            if a["status"] in ("not_in_questionnaire", "no_longer_fits"):
                counts[a["status"]] += 1
        total += counts["answers"]
        if sec["counts"] != counts:
            p.append(f"{at}.counts is {sec['counts']}, the answers say {counts}")
        batches = {}
        for a in sec["answers"]:
            if isinstance(a, dict) and a.get("batch"):
                batches[a["batch"]] = batches.get(a["batch"], 0) + 1
        got = {}
        for i, imp in enumerate(sec["imports"]):
            if _keys(imp, IMPORT_KEYS, f"{at}.imports[{i}]", p):
                got[imp["batch"]] = imp["answers"]
                if not (isinstance(imp["offset_min"], int) and not isinstance(imp["offset_min"], bool)) or not _count(imp["rows"]):
                    p.append(f"{at}.imports[{i}]: offset_min and rows are whole numbers")
        if got != batches:
            p.append(f"{at}.imports lists {got}, the answers carry {batches}")
    if total > LIMITS["answers"]:
        p.append("survey answers: more than 3000 answers")
    _no_bad_text({"notes": d["notes"], "etags": [s.get("etag") for s in d["surveys"].values() if isinstance(s, dict)]}, "survey answers", p)
    return p


def check_import_preview(d, with_mapping: bool = True) -> list[str]:
    p: list[str] = []
    if not isinstance(d, dict):
        return ["import preview: not an object"]
    want = PREVIEW_KEYS | (PREVIEW_MAPPING_KEYS if with_mapping else set())
    if set(d) != want:
        return [f"import preview: needs exactly the keys {sorted(want)}, got {sorted(d)}"]
    if not (isinstance(d["survey"], str) and SID.fullmatch(d["survey"]) and _count(d["revision"]) and isinstance(d["matching_available"], bool) and isinstance(d["can_commit"], bool)):
        p.append("import preview: survey (id), revision (number), matching_available and can_commit (true or false)")
    if not (isinstance(d["columns"], list) and all(isinstance(c, dict) and set(c) == {"n", "name", "filled", "kind"} and c["kind"] in ("empty", "integer", "number", "text")
                                                    and isinstance(c["name"], str) and len(c["name"]) <= 60 for c in d["columns"])):
        p.append("import preview: columns are {n, name (at most 60 characters), filled, kind}")
    if not (isinstance(d["suggested"], dict) and d["suggested"].get("layout") in ("wide", "long")):
        p.append("import preview: suggested is a mapping with a layout")
    if with_mapping:
        if not (isinstance(d["batch"], str) and BATCH.fullmatch(d["batch"])):
            p.append("import preview: the batch is i + 7 hex")
        for i, e in enumerate(d["errors"]):
            if not (isinstance(e, dict) and set(e) == {"row", "column", "code", "message"} and isinstance(e["message"], str) and e["message"].endswith(".")):
                p.append(f"import preview.errors[{i}]: needs row, column, code and a message that ends in a full stop")
            elif re.search(r"[\"'\u201c\u201d]", e["message"]):
                p.append(f"import preview.errors[{i}]: a message names row and column numbers and has no quoted cell")
        if d["can_commit"] and d["refusal"] is not None or (not d["can_commit"] and d["refusal"] is None and d["counts"].get("answers")):
            p.append("import preview: can_commit and refusal contradict each other")
        for k in ("rows_in_file", "rows_ready", "rows_error", "rows", "answers", "duplicates", "conflicts", "removed"):
            if not _count(d["counts"].get(k)):
                p.append(f"import preview.counts.{k} must be a whole number")
        for i, r in enumerate(d["rows"]):
            if not (isinstance(r, dict) and set(r) == {"row", "state", "reason", "match", "selected", "t_ms", "answers"} and r["state"] in ("ready", "error", "skipped")
                    and r["match"] in ("yes", "no", "unknown", None)):
                p.append(f"import preview.rows[{i}]: needs row, state, reason, match (yes/no/unknown), selected, t_ms, answers")
    _no_bad_text({k: d[k] for k in ("errors", "notes", "refusal", "time_zone") if k in d}, "import preview", p)
    return p


def check_import_commit(d, duration_ms: float | None = None) -> list[str]:
    p = check_survey_answers({k: v for k, v in d.items() if k != "imported"}, duration_ms) if isinstance(d, dict) else ["import commit: not an object"]
    if isinstance(d, dict):
        imp = d.get("imported")
        if not (isinstance(imp, dict) and list(imp) == COMMIT_EXTRA_KEYS and BATCH.fullmatch(str(imp.get("batch"))) and isinstance(imp.get("counts"), dict)
                and set(imp["counts"]) == {"rows", "answers", "duplicates", "conflicts", "removed"} and isinstance(imp.get("notes"), list)):
            p.append(f"import commit: imported needs {COMMIT_EXTRA_KEYS} with the counts rows, answers, duplicates, conflicts, removed")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# the files
# ---------------------------------------------------------------------------------------------------------------------------------
def _rows(raw: bytes, style: str, p: list[str], where: str) -> list[list[str]]:
    if not raw.startswith(b"\xef\xbb\xbf"):
        p.append(f"{where}: the file must start with a byte-order mark")
    text = raw.decode("utf-8-sig", errors="replace")
    if "\n" in text.replace("\r\n", ""):
        p.append(f"{where}: line ends must be CRLF")
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=STYLES[style][0]))


def check_answers_csv(raw: bytes, style: str = "csv") -> list[str]:
    """The long file (survey.answers_csv): BOM, CRLF, the 12 columns in order, one questionnaire id, only the vocabulary of the program."""
    p: list[str] = []
    rows = _rows(raw, style, p, "answers.csv")
    if not rows or rows[0] != ANSWERS_HEADER:
        return p + [f"answers.csv: the header must be {ANSWERS_HEADER}, got {rows[0] if rows else None}"]
    decimal = STYLES[style][1]
    surveys = set()
    for n, r in enumerate(rows[1:], 2):
        if len(r) != 12:
            p.append(f"answers.csv row {n}: {len(r)} cells, expected 12")
            continue
        sid, qid, _, asked, qtype, start, local, answer, code, skipped, source, status = r
        surveys.add(sid)
        if not SID.fullmatch(sid) or (qid and not SID.fullmatch(qid.lstrip("'"))):
            p.append(f"answers.csv row {n}: survey and question_id must be ids")
        if asked not in WHEN + [""] or qtype not in TYPES + [""] or skipped not in ("0", "1") or source not in SOURCES or status not in STATUSES:
            p.append(f"answers.csv row {n}: asked, type, skipped (0/1), source and status must come from the program's words")
        if start and not re.fullmatch(r"-?\d+" + re.escape(decimal) + r"\d{3}", start):
            p.append(f"answers.csv row {n}: start_video_s must be seconds with three decimals and the decimal mark of the style")
        if local and not ISO_LOCAL.fullmatch(local):
            p.append(f"answers.csv row {n}: time_local must be ISO 8601 with the UTC offset")
        if code and not re.fullmatch(r"\d+", code):
            p.append(f"answers.csv row {n}: answer_code must be a whole number")
        if re.search(r"\b(?:nan|inf|undefined|traceback)\b", answer + local, re.IGNORECASE) and qtype != "text":
            p.append(f"answers.csv row {n}: the answer holds nan / inf / undefined")
    if len(surveys) > 1:
        p.append("answers.csv: one file holds one questionnaire")
    return p


def check_table_with_survey_csv(raw: bytes, table_raw: bytes, appended: list[str], style: str = "csv") -> list[str]:
    """The joined table: for style csv the bytes of `table_raw` (the Table button's file) with `appended` columns on the right, nothing else changed; for excel_de the
    same cells with ; between them and a decimal comma in the columns of numbers."""
    p: list[str] = []
    rows = _rows(raw, style, p, "table_with_survey.csv")
    base = _rows(table_raw, "csv", [], "table.csv")
    if not rows or not base:
        return p + ["table_with_survey.csv: empty file"]
    head = len(base[0])
    if rows[0] != base[0] + appended:
        return p + [f"table_with_survey.csv: the header must be the table's header plus {appended}, got {rows[0][head:]}"]
    if len(rows) != len(base):
        return p + [f"table_with_survey.csv: {len(rows)} rows, the table has {len(base)}"]
    for n, (r, b) in enumerate(zip(rows[1:], base[1:]), 2):
        if len(r) != head + len(appended):
            p.append(f"table_with_survey.csv row {n}: {len(r)} cells, expected {head + len(appended)}")
        elif style == "csv" and r[:head] != b:
            p.append(f"table_with_survey.csv row {n}: the cells of the table were changed")
        elif style == "excel_de":
            for i, (x, y) in enumerate(zip(r[:head], b)):
                if x != y and not (i >= 2 and x == y.replace(".", ",")):
                    p.append(f"table_with_survey.csv row {n} column {i + 1}: {x!r} is not {y!r} with a decimal comma")
        if any(re.fullmatch(r"(?i)nan|inf|-inf|undefined|none", c) for c in r[head:]):
            p.append(f"table_with_survey.csv row {n}: a survey cell holds nan / inf / undefined / None")
    if style == "csv" and raw.replace(b"\r\n", b"\n").count(b"\n") != table_raw.replace(b"\r\n", b"\n").count(b"\n"):
        p.append("table_with_survey.csv: the number of lines differs from the table")
    return p


def check_no_identifiers(raw, *, rid: str | None = None, secrets=(), words=()) -> list[str]:
    """An answer (JSON text, bytes or a parsed value) holds no recording id, no UUID, no path of the disk, no `.zip`, `.sqlite` or `.mp4` name, none of `secrets` (ids,
    names of the made-up recording) and none of `words` (a sentinel that stands for a participant name)."""
    if not isinstance(raw, (str, bytes)):
        import json
        raw = json.dumps(raw, ensure_ascii=False)
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    p: list[str] = []
    if UUID_RE.search(text):
        p.append(f"an identifier like a UUID: {UUID_RE.search(text).group(0)!r}")
    if PATH_RE.search(text):
        p.append(f"a path or file name of the disk: {PATH_RE.search(text).group(0)!r}")
    for s in ([rid] if rid else []) + list(secrets) + list(words):
        if s and str(s) in text:
            p.append(f"the text holds {str(s)[:12]!r}...")
    return p
