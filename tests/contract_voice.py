"""Validators for the JSON and the file that the routes of the sound-estimate add-on ("voice", gazewake/api_voice.py) answer. Written out by hand and standard library only: nothing here
imports the feature, so a change of the feature that breaks the shape breaks a test. Each `check_*` returns a list of problems (empty = fine); `contract.assert_ok` raises on a list.

The shapes are those of the docstring of gazewake/api_voice.py. The rule of the status codes is the one of docs/INTERFACES.md section 9 (400, 409, 412, and for a file that is too long or too
heavy 413; never 403 or 404 for a refusal of the feature); contract.check_gate_refusal knows 400, 409, 412 and 413 (the shared lint), so check_refusal passes the status on as it is and checks the
413 itself.
"""
import math
import re

import contract

STATES = ("no_file", "several_files", "several_recordings", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled")
FILE_STATES = ("no_file", "several_files", "several_recordings", "unreadable")
JOB_STATES = ("running", "done", "failed", "cancelled")
TRACK_IDS = ("sound_level_est", "sound_above_background_est", "pitch_est")
TRACK_HEADERS = ("sound_level_est [dBFS]", "sound_above_background_est [0-1]", "pitch_est [Hz]")
STATUS_KEYS = {"version", "state", "text", "experimental", "problem", "file", "confirmation", "job", "outcome", "result", "alignment", "tracks", "engine", "hop_s", "limits", "can"}
FILE_KEYS = {"seconds", "frames", "rate_hz", "channels", "bits", "format", "size_bytes", "notes", "mark"}
CAN_KEYS = {"confirm", "revoke", "analyse", "cancel", "forget", "download"}
PROGRESS_KEYS = {"version", "state", "fraction", "eta_s", "stopping", "code", "text"}
SERIES_KEYS = {"id", "label", "unit", "n", "n_numbers", "min", "max", "mean"}
SUMMARY_KEYS = {"rows", "hop_s", "duration_s", "engine", "series"}
RESULT_KEYS = SUMMARY_KEYS | {"version", "tracks", "preview"}
MARK_RE = re.compile(r"^[0-9a-f]{12}$")
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,59}$")
PREVIEW_MAX = 600


def _num(x) -> bool:
    return type(x) in (int, float) and math.isfinite(x)


def _sentence(x) -> bool:
    return isinstance(x, str) and len(x) <= 400 and " " in x.strip() and x.strip()[-1] in ".!?" and "\n" not in x.strip() and "traceback" not in x.lower()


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
    if not (d["eta_s"] is None or (_num(d["eta_s"]) and d["eta_s"] >= 0)):
        p.append("progress.eta_s must be null or a number of seconds of zero or more")
    if d["eta_s"] is not None and (d["state"] != "running" or d["stopping"]):
        p.append("progress.eta_s must be null unless the job runs and is not stopping")
    if type(d["stopping"]) is not bool or (d["stopping"] and d["state"] != "running"):
        p.append("progress.stopping must be a bool, true only for a running job")
    if (d["code"] is None) != (d["text"] is None) or (d["code"] is not None and not (CODE_RE.match(str(d["code"])) and _sentence(d["text"]))):
        p.append("progress.code and progress.text go together: a short word and a sentence")
    if d["state"] in ("failed", "cancelled") and d["code"] is None:
        p.append("a failed or stopped job says why")
    if d["state"] in ("running", "done", "none") and d["code"] is not None:
        p.append("a job that runs, is done or does not exist has no code")
    return p


def check_summary(d, rows=None) -> list[str]:
    if not isinstance(d, dict) or not SUMMARY_KEYS <= set(d):
        return [f"result: missing keys {sorted(SUMMARY_KEYS - set(d)) if isinstance(d, dict) else 'not an object'}"]
    p = []
    if not (type(d["rows"]) is int and d["rows"] >= 1) or (rows is not None and d["rows"] != rows):
        p.append(f"result.rows must be a whole number of one or more{'' if rows is None else f' ({rows})'}")
    if d["hop_s"] != 0.2:
        p.append("result.hop_s must be 0.2")
    if not (_num(d["duration_s"]) and d["duration_s"] > 0) or not isinstance(d["engine"], str):
        p.append("result.duration_s and result.engine")
    series = d["series"]
    if not (isinstance(series, list) and [s.get("id") for s in series if isinstance(s, dict)] == list(TRACK_IDS)):
        return p + [f"result.series must hold exactly the ids {TRACK_IDS} in this order"]
    for s in series:
        if set(s) != SERIES_KEYS:
            p.append(f"result.series[{s.get('id')}]: the keys must be {sorted(SERIES_KEYS)}")
            continue
        if s["n"] != d["rows"] or not (type(s["n_numbers"]) is int and 0 <= s["n_numbers"] <= s["n"]):
            p.append(f"{s['id']}: n must be the number of rows and n_numbers a count within it")
        stats = (s["min"], s["max"], s["mean"])
        if s["n_numbers"] == 0:
            if any(x is not None for x in stats):
                p.append(f"{s['id']}: a series without numbers has no min, max or mean")
        elif not all(_num(x) for x in stats) or not (s["min"] <= s["mean"] <= s["max"] or math.isclose(s["mean"], s["min"], abs_tol=0.0051) or math.isclose(s["mean"], s["max"], abs_tol=0.0051)):
            p.append(f"{s['id']}: min <= mean <= max must hold (to the rounding)")
    return p


def check_status(d, *, state=None) -> list[str]:
    """The status document. `state`, when given, is the state it must have."""
    if not isinstance(d, dict) or set(d) != STATUS_KEYS:
        return [f"status: the keys must be exactly {sorted(STATUS_KEYS)}"]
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
    if "experimental" not in d["experimental"].lower() and "not validated" not in d["experimental"].lower():
        p.append("status.experimental must say that the add-on is experimental")
    if d["problem"] is not None and not (isinstance(d["problem"], dict) and set(d["problem"]) == {"code", "text"} and CODE_RE.match(str(d["problem"]["code"])) and _sentence(d["problem"]["text"])):
        p.append("status.problem must be null or {code, text}")
    if d["problem"] is not None and st != "unreadable":
        p.append("a problem of the file belongs to the state 'unreadable'")
    f = d["file"]
    if st in FILE_STATES:
        if f is not None:
            p.append(f"state {st}: there is no file to describe")
    else:
        if not (isinstance(f, dict) and set(f) == FILE_KEYS):
            p.append(f"status.file must have exactly the keys {sorted(FILE_KEYS)}")
        else:
            if not (type(f["frames"]) is int and f["frames"] > 0 and type(f["rate_hz"]) is int and type(f["channels"]) is int and type(f["bits"]) is int and type(f["size_bytes"]) is int):
                p.append("status.file: frames, rate_hz, channels, bits and size_bytes are whole numbers")
            if not _num(f["seconds"]) or not (isinstance(f["format"], str) and re.fullmatch(r"(pcm|float)(8|16|24|32|64)", f["format"])):
                p.append("status.file: seconds and format")
            if not (isinstance(f["notes"], list) and all(_sentence(n) for n in f["notes"])) or not (isinstance(f["mark"], str) and MARK_RE.match(f["mark"])):
                p.append("status.file: notes are sentences and the mark is 12 hex characters")
    c = d["confirmation"]
    if not (isinstance(c, dict) and set(c) == {"version", "text", "given", "changed"} and type(c["version"]) is int and isinstance(c["text"], str) and type(c["given"]) is bool
            and type(c["changed"]) is bool and not (c["given"] and c["changed"])):
        p.append("status.confirmation must be {version, text, given, changed} with given and changed not both true")
    elif st in ("ready", "running", "done", "failed", "cancelled") and not c["given"]:
        p.append(f"state {st} needs a confirmation that is given")
    elif st == "needs_confirmation" and c["given"]:
        p.append("a confirmation that is given leaves the state 'needs_confirmation'")
    if (st == "running") != (d["job"] is not None):
        p.append("status.job is set exactly when the state is 'running'")
    elif d["job"] is not None:
        p += check_progress(d["job"])
        if d["job"]["state"] != "running":
            p.append("the job of the status runs")
    o = d["outcome"]
    if (st in ("failed", "cancelled")) != (o is not None and o.get("state") in ("failed", "cancelled")) and st != "done":
        p.append("status.outcome is set for a failed or stopped analysis")
    if o is not None and not (isinstance(o, dict) and set(o) == {"state", "code", "text"} and o["state"] in ("done", "failed", "cancelled")):
        p.append("status.outcome must be {state, code, text}")
    if (st == "done") != (d["result"] is not None):
        p.append("status.result is set exactly when the state is 'done'")
    elif d["result"] is not None:
        p += check_summary(d["result"])
    a = d["alignment"]
    if not (isinstance(a, dict) and set(a) == {"hint", "max_offset_s", "file_name", "unaligned_file_name"} and a["max_offset_s"] == 86400.0 and a["file_name"] == "sound_estimates.csv"
            and a["unaligned_file_name"] == "sound_estimates_unaligned.csv" and _sentence(a["hint"])):
        p.append("status.alignment must be {hint, max_offset_s: 86400, file_name, unaligned_file_name}")
    t = d["tracks"]
    if not (isinstance(t, list) and [x.get("id") for x in t] == list(TRACK_IDS) and [x.get("header") for x in t] == list(TRACK_HEADERS)
            and all(set(x) == {"id", "label", "unit", "header", "description"} and _sentence(x["description"]) for x in t)):
        p.append("status.tracks must describe the three series with the hedged header names")
    e = d["engine"]
    if not (isinstance(e, dict) and set(e) == {"name", "label", "note"} and all(isinstance(v, str) for v in e.values()) and "experimental" in e["label"].lower()):
        p.append("status.engine must be {name, label, note} and its label must say 'experimental'")
    if d["hop_s"] != 0.2:
        p.append("status.hop_s must be 0.2")
    lim = d["limits"]
    if not (isinstance(lim, dict) and lim.get("max_audio_s") == 19800.0 and lim.get("max_frames") == 200000):
        p.append("status.limits must hold max_audio_s 19800 and max_frames 200000")
    can = d["can"]
    if not (isinstance(can, dict) and set(can) == CAN_KEYS and all(type(v) is bool for v in can.values())):
        p.append(f"status.can must be bools for {sorted(CAN_KEYS)}")
    else:
        if can["download"] != (st == "done") or can["cancel"] and st != "running" or can["confirm"] != (st == "needs_confirmation"):
            p.append("status.can: download only when done, cancel only while running, confirm exactly when the state asks for it")
        if can["analyse"] and st not in ("ready", "done", "failed", "cancelled"):
            p.append("status.can.analyse in a state that cannot start an analysis")
    return p


def check_result(d, rows=None) -> list[str]:
    if not isinstance(d, dict) or set(d) != RESULT_KEYS:
        return [f"result answer: the keys must be {sorted(RESULT_KEYS)}"]
    p = check_summary(d, rows) + ([] if d["version"] == 1 else ["version must be 1"])
    t = d["tracks"]
    if not (isinstance(t, list) and [x.get("id") for x in t] == list(TRACK_IDS) and [x.get("header") for x in t] == list(TRACK_HEADERS)):
        p.append("result.tracks must describe the three series with the hedged header names")
    v = d["preview"]
    if not (isinstance(v, dict) and set(v) == {"points", "t_s", "series"} and type(v["points"]) is int and 1 <= v["points"] <= PREVIEW_MAX):
        return p + ["preview must be {points (1 to 600), t_s, series}"]
    if not (isinstance(v["t_s"], list) and len(v["t_s"]) == v["points"] and all(_num(x) for x in v["t_s"]) and all(b > a for a, b in zip(v["t_s"], v["t_s"][1:]))):
        p.append("preview.t_s must be one increasing time for each point")
    if not (isinstance(v["series"], dict) and list(v["series"]) == list(TRACK_IDS)):
        return p + ["preview.series must hold the three ids in order"]
    for i, col in v["series"].items():
        if not (isinstance(col, list) and len(col) == v["points"] and all(x is None or _num(x) for x in col)):
            p.append(f"preview.series[{i}] must be a number or null for each point")
    return p


def check_refusal(status, body) -> list[str]:
    """A refusal of the feature: 400, 409, 412 or 413 (never 403 or 404) and a body {error: a sentence, code: a word}."""
    p = contract.check_gate_refusal(status, body)
    if status == 413 and isinstance(body, dict) and body.get("code") not in ("audio_too_long", "work_too_big"):
        p.append(f"413 is for a file that is too long or too heavy, not for {body.get('code')!r}")
    return p


def check_csv_response(headers, body: bytes, *, name: str) -> list[str]:
    """The download: text/csv, an attachment with the file name `name`, plain ASCII, CRLF lines, the exact header of the three hedged columns."""
    p = []
    if not headers.get("content-type", "").startswith("text/csv"):
        p.append("the download must be text/csv")
    if headers.get("content-disposition") != f'attachment; filename="{name}"':
        p.append(f"the download must be an attachment named {name}: {headers.get('content-disposition')!r}")
    try:
        text = body.decode("ascii")
    except UnicodeDecodeError:
        return p + ["the file of numbers must be plain ASCII"]
    lines = text.split("\r\n")
    if lines[-1] != "" or "\n" in "".join(lines) or len(lines) < 2:
        p.append("the lines must end in CRLF and there must be at least one row")
    elif lines[0] != "timestamp_ns," + ",".join(TRACK_HEADERS):
        p.append(f"the header of the file is {lines[0]!r}")
    last = None
    for i, line in enumerate(lines[1:-1], 1):
        cells = line.split(",")
        if len(cells) != 4 or not re.fullmatch(r"[0-9]{1,19}", cells[0]):
            p.append(f"row {i}: four cells and a whole number of nanoseconds first")
            break
        if last is not None and int(cells[0]) <= last:
            p.append(f"row {i}: the times must increase")
            break
        last = int(cells[0])
        if any(c and not re.fullmatch(r"-?[0-9]+\.[0-9]+", c) for c in cells[1:]):
            p.append(f"row {i}: a number is written with a decimal point, or the cell is empty")
            break
    return p


_PATH_LIKE = (re.compile(r"[A-Za-z]:[\\/]"), re.compile(r"\\\\"), re.compile(r"(?i)\.wav\b"), re.compile(r"(?i)\.zip\b"), re.compile(r"/(?:home|Users|tmp|var)/"), re.compile(r"(?i)\btraceback\b"),
              re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"))


def check_no_leaks(texts, secrets=()) -> list[str]:
    """Problems for the answers (strings, bytes or JSON-like values; JSON text is searched as it was written and as the values it holds): any of `secrets` (a file name stem, an id, the secret
    address, the name of a folder) and anything shaped like a path, a sound file or a recording file name or a traceback."""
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
