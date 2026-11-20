"""Validators for the shapes of the Stimulus feature (gazewake/api_stimulus.py): the JSON of api/stimulus/runs (list, create, part, finish, one run), of
api/rec/<rid>/stimulus (the link), of its anchor and preview answers, the two CSV files of a run, and the checks that nothing carries a path, an identifier or a summed
uncertainty. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises AssertionError listing
them. The expectations are WRITTEN OUT here on purpose (the keys, the limits, the 23 column names of log.csv, the words of the two time bases, what an uncertainty may hold),
not imported from gazewake, so that a change in the program is noticed.

    import contract, contract_stimulus as cs
    contract.assert_ok(cs.check_run_list(json))
    contract.assert_ok(cs.check_run(json))
    contract.assert_ok(cs.check_preview(json, basis="wall_clock", run_id=run_id))
    contract.assert_ok(cs.check_log_csv(raw))

check_gate_response of tests/contract.py judges the refusals (400 / 409 / 412 with a sentence and a code).

NAMING (docs/FEATURES_SPEC.md, Stimulus): a time of the browser clock ends in `_perf_ms`; an instant of the PC clock is a decimal TEXT of nanoseconds that ends in `_wall_ns`;
`t_ms`, `t0_ms` and `t1_ms` are milliseconds since the start of a recording and exist only in what was mapped onto one (the stimuli and items of a preview, an anchor).
UNCERTAINTY is never one number: {"known": [{"what", "ms"}], "unmeasured": [text]}; the wall_clock basis has no known part and no digit anywhere.
"""
from __future__ import annotations

import csv
import io
import math
import re

import contract

HEX16 = re.compile(r"[0-9a-f]{16}")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.(?:zip|sqlite|mp4)\b)")
BAD_TEXT_RE = re.compile(r"\b(?:nan|undefined|traceback|None)\b|Traceback|Infinity", re.IGNORECASE)
WALL_TEXT = re.compile(r"[0-9]{1,19}")
ISO_SECONDS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
ISO_NANOS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{9}Z")
ISO_MILLIS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
NOTE_ID = re.compile(r"stim-[0-9a-f]{8}-\d{3,}")

BASES = ["wall_clock", "flash_anchors"]
STATUSES = ["running", "complete", "aborted"]
FLAGS = ["frame_gap_gt_1p5x", "page_hidden", "clock_step", "video_frames_missed", "decode_late", "refresh_changed", "short_one_frame", "frame_count_differs"]
KINDS = ["text", "colour", "image", "video"]
RULES = ["median", "nearest"]
WALL_BASIS_TEXT = "PC clock assumed equal to the eye-tracker clock, not measured"

LIST_KEYS = ["version", "runs", "total", "limits", "notes"]
LIMITS = {"runs_stored": 1000, "runs_listed": 200, "parts": 200, "part_bytes": 200000, "log_bytes": 1000000, "records": 10000, "notes_at_once": 300, "notes_total": 1000}
ENTRY_KEYS = ["run_id", "finished", "imported", "parts", "bytes", "ok", "problem", "label", "study_title", "status", "n_items", "n_shown", "started_iso", "duration_s",
              "flags_count", "flag_counts", "max_gap_ms", "refresh_ms_est", "notes"]
CREATE_KEYS = ["version", "run_id", "created", "part_limit", "budget"]
IMPORT_KEYS = ["version", "run_id", "created", "imported", "status"]
BUDGET_KEYS = ["log_bytes", "warn_bytes", "part_bytes"]
PART_KEYS = ["version", "n", "repeat", "parts", "records"]
FINISH_KEYS = ["version", "parts", "events", "repeat", "status"]
RUN_KEYS = ["version", "run_id", "finished", "imported", "parts", "status", "meta", "header", "events"]
META_KEYS = ["label", "study_title", "status", "n_items", "n_shown", "started_iso", "duration_s", "flags_count", "flag_counts", "max_gap_ms", "refresh_ms_est", "notes"]
HEADER_KEYS = ["format", "wording", "study", "plan", "display", "label", "time_origin_wall_ns", "started_perf_ms"]
DISPLAY_KEYS = ["refresh_interval_ms", "refresh_estimate_callbacks", "window_width_px", "window_height_px", "screen_width_px", "screen_height_px", "device_pixel_ratio", "fullscreen",
                "browser", "os"]
LINK_KEYS = ["version", "revision", "run_id", "basis", "rule", "anchors", "run_known", "notes"]
ANCHOR_KEYS = ["flash", "t_ms", "interval_ms", "frame"]
ANCHOR_ANSWER_KEYS = ["version", "flash", "t_ms", "interval_ms", "frame"]
PREVIEW_KEYS = ["version", "run_id", "basis", "basis_text", "offset_ms", "offset_ns", "spread_ms", "n_sources", "anchor_rule", "stimuli", "n_shown", "outside", "no_end",
                "uncertainty", "notes", "items", "count", "group", "needs_confirmation", "confirmation_text", "confirmed", "problem"]
STIMULUS_KEYS = ["position", "item_id", "kind", "label", "group", "code", "t0_ms", "t1_ms", "planned_frames", "action", "flags"]
ITEM_KEYS = ["id", "lane", "label", "t0_ms", "t1_ms", "note"]
OUTSIDE_KEYS = ["total", "before", "after", "straddling"]
PROBLEM_CODES = ["too_many_notes", "timeline_full", "nothing_inside"]
LOG_CSV_HEADER = ["position", "step", "id", "kind", "group", "code", "planned_frames", "actual_frames", "on_frame_no", "on_raf_perf_ms", "on_dom_perf_ms", "on_dom_wall_utc",
                  "off_frame_no", "off_raf_perf_ms", "off_dom_perf_ms", "next_raf_perf_ms", "span_raf_perf_ms", "actual_duration_ms", "action", "flags", "max_gap_ms", "hidden_ms",
                  "video_missed_total"]
LOG_CSV_TEXT_COLUMNS = ["id", "kind", "group", "on_dom_wall_utc", "action", "flags"]
SIGNAL_CSV_HEADER = ["time_utc", "stimulus_code_pc_clock"]
SUMMED_WORDS = re.compile(r"total|\bsum\b|summed|combined|overall|altogether|\bin all\b|\btogether\b|plus or minus|±|\ball (?:the )?parts\b", re.IGNORECASE)

_num = contract._num


def _keys(d, want: list[str], where: str) -> list[str]:
    if not isinstance(d, dict):
        return [f"{where} must be an object"]
    if list(d) != want and set(d) != set(want):
        return [f"{where} has the keys {sorted(d)}, expected {sorted(want)}"]
    return []


def _count(x, where: str, lo: int = 0, hi: int | None = None) -> list[str]:
    ok = isinstance(x, int) and not isinstance(x, bool) and x >= lo and (hi is None or x <= hi)
    return [] if ok else [f"{where} must be a whole number >= {lo}: {x!r}"]


def _sentence(x, where: str) -> list[str]:
    if not (isinstance(x, str) and x.strip() and x.strip()[-1] in ".!?" and " " in x.strip()):
        return [f"{where} must be a whole sentence: {x!r}"]
    if BAD_TEXT_RE.search(x):
        return [f"{where} holds nan, undefined, None or a traceback: {x[:60]!r}"]
    return []


def check_no_identifiers(raw, *, rid: str | None = None, secrets=(), paths=()) -> list[str]:
    """Problems when an answer (bytes or text) holds a path, a UUID, the id of a recording or a string the test planted (a recording id, a folder name)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    p = []
    if PATH_RE.search(text):
        p.append(f"a path or a file name of a recording appears: {PATH_RE.search(text).group(0)!r}")
    if UUID_RE.search(text):
        p.append("a UUID appears")
    if rid and rid in text:
        p.append("the id of a recording appears")
    for s in (*secrets, *paths):
        if s and str(s) in text:
            p.append(f"the string {str(s)[:30]!r} appears")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# the runs
# ---------------------------------------------------------------------------------------------------------------------------------
def check_run_entry(e) -> list[str]:
    p = _keys(e, ENTRY_KEYS, "a run entry")
    if p:
        return p
    p += [] if isinstance(e["run_id"], str) and HEX16.fullmatch(e["run_id"]) else ["run_id must be 16 lower-case hex characters"]
    for k in ("finished", "imported", "ok"):
        p += [] if isinstance(e[k], bool) else [f"{k} must be true or false"]
    p += _count(e["parts"], "parts", 0, 200) + _count(e["bytes"], "bytes", 0, 2_000_000)
    p += [] if isinstance(e["label"], str) and len(e["label"]) <= 60 else ["label must be text of at most 60 characters"]
    p += [] if isinstance(e["study_title"], str) and len(e["study_title"]) <= 80 else ["study_title must be text of at most 80 characters"]
    p += _count(e["n_items"], "n_items", 0, 1000) + _count(e["n_shown"], "n_shown", 0, 1000) + _count(e["flags_count"], "flags_count")
    p += [] if e["started_iso"] is None or (isinstance(e["started_iso"], str) and ISO_SECONDS.fullmatch(e["started_iso"])) else ["started_iso must be UTC to the second, or null"]
    for k in ("duration_s", "max_gap_ms", "refresh_ms_est"):
        p += [] if e[k] is None or (_num(e[k]) and math.isfinite(e[k]) and e[k] >= 0) else [f"{k} must be a number >= 0, or null"]
    if not (isinstance(e["flag_counts"], dict) and all(k in FLAGS and isinstance(v, int) and v > 0 for k, v in e["flag_counts"].items())):
        p.append("flag_counts must map known flags to counts")
    elif sum(e["flag_counts"].values()) != e["flags_count"]:
        p.append("flags_count must be the sum of flag_counts")
    if not (isinstance(e["notes"], list) and all(isinstance(n, str) and n for n in e["notes"])):
        p.append("notes must be a list of sentences")
    if e["ok"]:
        p += [] if e["status"] in STATUSES else [f"an usable run has a status of {STATUSES}"]
        p += [] if e["problem"] is None else ["an usable run has no problem"]
    else:
        p += [] if e["status"] is None else ["a run that cannot be used has no status"]
        p += _sentence(e["problem"], "problem")
    if e["imported"] and not e["finished"]:
        p.append("an opened file is a closed run")
    return p


def check_run_list(d) -> list[str]:
    p = _keys(d, LIST_KEYS, "the list of runs")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    if d["limits"] != LIMITS:
        p.append(f"limits must be {LIMITS}, not {d['limits']}")
    p += _count(d["total"], "total")
    if not isinstance(d["runs"], list):
        return p + ["runs must be a list"]
    if len(d["runs"]) > 200 or len(d["runs"]) > d["total"]:
        p.append("a list holds at most 200 runs and no more than the total")
    ids = [e.get("run_id") if isinstance(e, dict) else None for e in d["runs"]]
    if len(set(ids)) != len(ids):
        p.append("a run is listed twice")
    for i, e in enumerate(d["runs"]):
        p += [f"run {i}: {x}" for x in check_run_entry(e)]
    if not (isinstance(d["notes"], list) and all(isinstance(n, str) and n.strip() for n in d["notes"])):
        p.append("notes must be a list of sentences")
    return p


def check_create_answer(d, *, imported: bool = False) -> list[str]:
    p = _keys(d, IMPORT_KEYS if imported else CREATE_KEYS, "the answer to a new run")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += [] if isinstance(d["run_id"], str) and HEX16.fullmatch(d["run_id"]) else ["run_id must be 16 lower-case hex characters"]
    p += [] if isinstance(d["created"], bool) else ["created must be true or false"]
    if imported:
        p += [] if d["imported"] is True else ["imported must be true"]
        p += [] if d["status"] in STATUSES else [f"status must be one of {STATUSES}"]
    else:
        p += [] if d["part_limit"] == 200 else ["part_limit must be 200"]
        p += _keys(d["budget"], BUDGET_KEYS, "budget")
        if isinstance(d["budget"], dict) and not all(_num(v) and v > 0 for v in d["budget"].values()):
            p.append("every figure of the budget must be a positive number")
    return p


def check_part_answer(d, *, n: int | None = None) -> list[str]:
    p = _keys(d, PART_KEYS, "the answer to a part")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += _count(d["n"], "n", 0, 199) + _count(d["parts"], "parts", 1, 200) + _count(d["records"], "records", 0, 10000)
    p += [] if isinstance(d["repeat"], bool) else ["repeat must be true or false"]
    if n is not None and d["n"] != n:
        p.append(f"the answer is for part {d['n']}, not {n}")
    return p


def check_finish_answer(d) -> list[str]:
    p = _keys(d, FINISH_KEYS, "the answer to a finish")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += _count(d["parts"], "parts", 0, 200) + _count(d["events"], "events", 0)
    p += [] if isinstance(d["repeat"], bool) else ["repeat must be true or false"]
    p += [] if d["status"] in STATUSES else [f"status must be one of {STATUSES}"]
    return p


def check_naming(obj, where: str = "run") -> list[str]:
    """The naming rules, over every key at any depth: a key with 'perf' in it ends in _perf_ms and holds a number >= 0 (or null); a key with 'wall' in it ends in _wall_ns and
    holds decimal text (or null); t_ms, t0_ms and t1_ms do not appear."""
    p: list[str] = []

    def walk(x, path):
        if isinstance(x, dict):
            for k, v in x.items():
                here = f"{path}.{k}"
                if k in ("t_ms", "t0_ms", "t1_ms"):
                    p.append(f"{here}: a recording time in a log that was not mapped onto a recording")
                if "perf" in k:
                    if not k.endswith("_perf_ms"):
                        p.append(f"{here}: a browser clock time must be named ..._perf_ms")
                    elif not (v is None or (_num(v) and math.isfinite(v) and v >= 0)):
                        p.append(f"{here}: a browser clock time is a number >= 0 or null")
                if "wall" in k:
                    if not k.endswith("_wall_ns"):
                        p.append(f"{here}: a PC clock instant must be named ..._wall_ns")
                    elif not (v is None or (isinstance(v, str) and WALL_TEXT.fullmatch(v))):
                        p.append(f"{here}: a PC clock instant is decimal text of nanoseconds, never a number")
                walk(v, here)
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")
    walk(obj, where)
    return p


def check_run(d, *, finished: bool | None = None) -> list[str]:
    p = _keys(d, RUN_KEYS, "a run")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += [] if isinstance(d["run_id"], str) and HEX16.fullmatch(d["run_id"]) else ["run_id must be 16 lower-case hex characters"]
    p += [] if d["status"] in STATUSES else [f"status must be one of {STATUSES}"]
    p += _count(d["parts"], "parts", 0, 200)
    if finished is not None and d["finished"] is not finished:
        p.append(f"finished must be {finished}")
    p += _keys(d["meta"], META_KEYS, "meta")
    p += _keys(d["header"], HEADER_KEYS, "header")
    if isinstance(d["header"], dict):
        p += _keys(d["header"].get("display"), DISPLAY_KEYS, "the display facts")
        display = d["header"].get("display") or {}
        for need in ("refresh_interval_ms", "window_width_px", "window_height_px", "device_pixel_ratio", "fullscreen", "browser"):
            if need not in display:
                p.append(f"the display facts lack {need}")
        if d["header"].get("wording") not in ("callbacks logged, gaps flagged",):
            p.append("the log must carry the wording 'callbacks logged, gaps flagged'")
    if not (isinstance(d["events"], list) and all(isinstance(e, dict) and isinstance(e.get("type"), str) for e in d["events"])):
        p.append("events must be a list of records with a type")
    p += check_naming(d["header"], "header") + check_naming(d["events"], "events")
    if isinstance(d["meta"], dict) and d["meta"].get("status") != d["status"]:
        p.append("meta.status must be the status of the run")
    return p


def check_log_csv(raw: bytes, *, rows: int | None = None) -> list[str]:
    """log.csv: UTF-8 with a byte-order mark, CRLF, the 23 columns written out above, one row per stimulus or flash that went on; the PC clock column has the time to the millisecond (it was read in whole
    milliseconds); only the text columns are guarded against a spreadsheet formula (a number that is negative stays a number)."""
    p: list[str] = []
    if not isinstance(raw, (bytes, bytearray)) or not raw.startswith(b"\xef\xbb\xbf"):
        return ["log.csv must start with a byte-order mark"]
    text = raw.decode("utf-8")[1:]
    if not text.endswith("\r\n") or "\n" in text.replace("\r\n", ""):
        p.append("log.csv must end its lines with CRLF")
    table = list(csv.reader(io.StringIO(text, newline="")))
    if not table or table[0] != LOG_CSV_HEADER:
        return p + [f"the header of log.csv must be {','.join(LOG_CSV_HEADER)}"]
    for i, row in enumerate(table[1:], 2):
        if len(row) != len(LOG_CSV_HEADER):
            p.append(f"row {i} has {len(row)} cells")
            continue
        cells = dict(zip(LOG_CSV_HEADER, row))
        for name, cell in cells.items():
            if name in LOG_CSV_TEXT_COLUMNS:
                continue
            if cell and cell[0] == "'":
                p.append(f"row {i}: the number column {name} is guarded like text: {cell!r}")
        if cells["on_dom_wall_utc"] and not ISO_MILLIS.fullmatch(cells["on_dom_wall_utc"].lstrip("'")):
            p.append(f"row {i}: on_dom_wall_utc must be UTC with three decimals (the PC clock is read in whole milliseconds; a finer time would claim more than was measured)")
    if rows is not None and len(table) - 1 != rows:
        p.append(f"log.csv has {len(table) - 1} rows, expected {rows}")
    return p


def check_signal_csv(raw: bytes) -> list[str]:
    """signal.csv: byte-order mark, CRLF, the two columns, times that never go backwards, the code a whole number >= 0, and at least two rows per change (the importer draws a line)."""
    if not isinstance(raw, (bytes, bytearray)) or not raw.startswith(b"\xef\xbb\xbf"):
        return ["signal.csv must start with a byte-order mark"]
    text = raw.decode("utf-8")[1:]
    p: list[str] = []
    if not text.endswith("\r\n") or "\n" in text.replace("\r\n", ""):
        p.append("signal.csv must end its lines with CRLF")
    table = list(csv.reader(io.StringIO(text, newline="")))
    if not table or table[0] != SIGNAL_CSV_HEADER:
        return p + [f"the header of signal.csv must be {','.join(SIGNAL_CSV_HEADER)}"]
    last = ""
    for i, row in enumerate(table[1:], 2):
        if len(row) != 2 or not ISO_NANOS.fullmatch(row[0]) or not re.fullmatch(r"\d{1,4}", row[1]):
            p.append(f"row {i} is not a time with nine decimals and a whole code: {row!r}")
            continue
        if row[0] < last:
            p.append(f"row {i}: the times go backwards")
        last = row[0]
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# a recording and a run
# ---------------------------------------------------------------------------------------------------------------------------------
def check_anchor(a) -> list[str]:
    p = _keys(a, ANCHOR_KEYS, "an anchor")
    if p:
        return p
    p += [] if a["flash"] in ("start", "end") else ["flash must be start or end"]
    p += [] if _num(a["t_ms"]) and math.isfinite(a["t_ms"]) else ["t_ms must be a number"]
    p += [] if a["interval_ms"] is None or (_num(a["interval_ms"]) and a["interval_ms"] > 0) else ["interval_ms must be a number > 0, or null"]
    p += [] if a["frame"] is None or (isinstance(a["frame"], int) and not isinstance(a["frame"], bool) and a["frame"] >= 0) else ["frame must be a whole number, or null"]
    return p


def check_anchor_answer(d, *, flash: str | None = None, frame: int | None = None) -> list[str]:
    p = _keys(d, ANCHOR_ANSWER_KEYS, "the answer to an anchor")
    if p:
        return p
    p += check_anchor({k: d[k] for k in ANCHOR_KEYS})
    if flash and d["flash"] != flash:
        p.append(f"the answer is for the {d['flash']} flash, not the {flash} flash")
    if frame is not None and d["frame"] != frame:
        p.append(f"the answer is for frame {d['frame']}, not {frame}")
    return p


def check_link(d) -> list[str]:
    p = _keys(d, LINK_KEYS, "the link")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += _count(d["revision"], "revision")
    p += [] if d["run_id"] is None or (isinstance(d["run_id"], str) and HEX16.fullmatch(d["run_id"])) else ["run_id must be null or 16 hex characters"]
    p += [] if d["basis"] is None or d["basis"] in BASES else [f"basis must be null or one of {BASES}"]
    p += [] if d["rule"] in RULES else [f"rule must be one of {RULES}"]
    if not isinstance(d["anchors"], list) or len(d["anchors"]) > 2:
        p.append("anchors must be a list of at most two")
    else:
        for a in d["anchors"]:
            p += check_anchor(a)
        if len({a["flash"] for a in d["anchors"] if isinstance(a, dict)}) != len(d["anchors"]):
            p.append("two anchors for one flash")
    if d["run_id"] is None:
        p += [] if d["run_known"] is None else ["run_known is null without a run"]
    else:
        p += [] if isinstance(d["run_known"], bool) else ["run_known must be true or false for a linked run"]
    p += [] if isinstance(d["notes"], list) and all(isinstance(n, str) and n for n in d["notes"]) else ["notes must be a list of sentences"]
    return p


def check_uncertainty(u, basis: str) -> list[str]:
    """The block {"known": [{"what", "ms"}], "unmeasured": [text]}, judged without the program's own validator: no summed field, nothing but those two lists, and for the
    wall_clock basis no known part and no digit anywhere."""
    p = _keys(u, ["known", "unmeasured"], "uncertainty")
    if p:
        return p
    known, unmeasured = u["known"], u["unmeasured"]
    if not isinstance(known, list) or not isinstance(unmeasured, list) or not unmeasured:
        return p + ["known and unmeasured must be lists, and what is not measured must be named"]
    values = []
    for part in known:
        if not (isinstance(part, dict) and set(part) == {"what", "ms"} and isinstance(part["what"], str) and part["what"].strip() and _num(part["ms"]) and math.isfinite(part["ms"])
                and part["ms"] >= 0):
            p.append(f"a known part must be {{what, ms}} with a number: {part!r}")
            continue
        if SUMMED_WORDS.search(part["what"]):
            p.append(f"a known part reads like a sum: {part['what']!r}")
        values.append(part["ms"])
    for i, v in enumerate(values):                                       # a known part that is the sum of two or more of the others is a summed number in disguise
        others = values[:i] + values[i + 1:]
        if len(others) >= 2 and sum(others) > 0 and abs(sum(others) - v) <= 1e-9 * max(1.0, abs(v)):
            p.append(f"the known part {v} is the sum of the others")
    for text in unmeasured:
        if not (isinstance(text, str) and text.strip()):
            p.append("an unmeasured part must be text")
        elif re.search(r"\d", text):
            p.append(f"an unmeasured part carries a number: {text!r}")
        elif SUMMED_WORDS.search(text):
            p.append(f"an unmeasured part reads like a sum: {text!r}")
    if basis == "wall_clock" and known:
        p.append("the wall_clock basis reports no number: known must be empty")
    return p


def check_preview(d, *, basis: str, run_id: str, confirmed: bool = False) -> list[str]:
    p = _keys(d, PREVIEW_KEYS, "the preview")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += [] if d["run_id"] == run_id else ["run_id must be the run asked for"]
    if d["basis"] != basis:
        return p + [f"basis must be {basis}"]
    prefix = f"stim-{run_id[:8]}-"
    p += [] if d["group"] == prefix else [f"group must be {prefix!r}"]
    if basis == "wall_clock":
        p += [] if d["basis_text"] == WALL_BASIS_TEXT else [f"the basis text of the wall clock must be {WALL_BASIS_TEXT!r}"]
        p += [] if d["offset_ns"] is not None and isinstance(d["offset_ns"], int) else ["the wall_clock offset is a whole number of nanoseconds"]
        p += [] if d["needs_confirmation"] is True and isinstance(d["confirmation_text"], str) and d["confirmation_text"].strip() else ["the wall_clock basis needs a confirmation text"]
    else:
        p += [] if re.fullmatch(r"flash anchors, (spread \d+\.\d ms|one anchor, spread not known)", d["basis_text"] or "") else ["the basis text of flash anchors says the spread"]
        p += [] if d["offset_ns"] is None else ["a flash offset has no nanoseconds"]
        p += [] if d["needs_confirmation"] is False and d["confirmation_text"] is None else ["flash anchors need no confirmation"]
    p += check_uncertainty(d["uncertainty"], basis)
    p += [] if isinstance(d["confirmed"], bool) and d["confirmed"] is confirmed else [f"confirmed must be {confirmed}"]
    if not (isinstance(d["notes"], list) and all(isinstance(n, str) and n.strip() for n in d["notes"])):
        p.append("notes must be a list of sentences")
    p += _keys(d["outside"], OUTSIDE_KEYS, "outside")
    p += _count(d["no_end"], "no_end") + _count(d["n_shown"], "n_shown") + _count(d["count"], "count")
    if not isinstance(d["stimuli"], list) or not isinstance(d["items"], list):
        return p + ["stimuli and items must be lists"]
    if d["count"] != len(d["stimuli"]):
        p.append("count must be the number of stimuli on the recording")
    if isinstance(d["outside"], dict) and all(isinstance(d["outside"].get(k), int) for k in OUTSIDE_KEYS):
        o = d["outside"]
        if o["total"] != o["before"] + o["after"] + o["straddling"]:
            p.append("outside.total must be before + after + straddling")
        if d["count"] + o["total"] + d["no_end"] != d["n_shown"]:
            p.append("the stimuli on the recording, those outside it and those with no end must make the stimuli that were shown")
    last = -math.inf
    for i, s in enumerate(d["stimuli"]):
        p += [f"stimulus {i}: {x}" for x in _keys(s, STIMULUS_KEYS, "a stimulus")]
        if isinstance(s, dict) and set(s) == set(STIMULUS_KEYS):
            ok = _num(s["t0_ms"]) and _num(s["t1_ms"]) and math.isfinite(s["t0_ms"]) and math.isfinite(s["t1_ms"]) and 0 <= s["t0_ms"] <= s["t1_ms"]
            p += [] if ok else [f"stimulus {i}: t0_ms and t1_ms must be numbers with 0 <= t0_ms <= t1_ms"]
            p += [] if s["kind"] in KINDS and re.fullmatch(r"[A-Za-z0-9_.-]{1,40} \((text|colour|image|video)\)", s["label"] or "") else [f"stimulus {i}: label must be 'id (kind)'"]
            p += [] if all(f in FLAGS for f in s["flags"]) else [f"stimulus {i}: unknown flag"]
            if ok:
                p += [] if s["t0_ms"] >= last else [f"stimulus {i}: the stimuli must be in the order shown"]
                last = s["t0_ms"]
    if d["items"] and len(d["items"]) != d["count"]:
        p.append("items must hold one note for every stimulus on the recording, or none")
    if len(d["items"]) > 300:
        p.append("a preview holds at most 300 notes")
    ids = set()
    for i, it in enumerate(d["items"]):
        p += [f"item {i}: {x}" for x in _keys(it, ITEM_KEYS, "a note")]
        if not (isinstance(it, dict) and set(it) == set(ITEM_KEYS)):
            continue
        if not (isinstance(it["id"], str) and NOTE_ID.fullmatch(it["id"]) and it["id"].startswith(prefix) and len(it["id"]) <= 40):
            p.append(f"item {i}: the id must be {prefix}NNN")
        if it["id"] in ids:
            p.append(f"item {i}: the id is used twice")
        ids.add(it["id"])
        p += [] if it["lane"] == "Stimulus" else [f"item {i}: the lane must be Stimulus"]
        p += [] if isinstance(it["label"], str) and 0 < len(it["label"]) <= 200 else [f"item {i}: the label must be text of at most 200 characters"]
        p += [] if _num(it["t0_ms"]) and _num(it["t1_ms"]) and it["t0_ms"] <= it["t1_ms"] else [f"item {i}: t0_ms and t1_ms must be numbers, t0_ms first"]
        note = it["note"]
        if not (isinstance(note, str) and note.startswith("Time basis: ") and len(note) <= 2000):
            p.append(f"item {i}: the note must start with 'Time basis: ' and hold at most 2000 characters")
        elif d["basis_text"] not in note:
            p.append(f"item {i}: the note must carry the time basis in full")
        p += [] if basis != "wall_clock" or WALL_BASIS_TEXT in note else [f"item {i}: a wall_clock note must say that the clocks were not compared"]
    if d["problem"] is not None:
        pr = d["problem"]
        if not (isinstance(pr, dict) and set(pr) == {"code", "error"} and pr["code"] in PROBLEM_CODES):
            p.append("problem must be null or {code, error}")
        else:
            p += _sentence(pr["error"], "problem.error")
            if d["items"]:
                p.append("a preview that has a problem holds no notes")
    if basis == "wall_clock" and not confirmed and d["items"]:
        p.append("an unconfirmed wall_clock preview must hold no notes")
    if confirmed and d["problem"] is None and d["stimuli"] and not d["items"]:
        p.append("a confirmed preview without a problem must hold the notes")
    return p
