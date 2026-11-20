"""Validators for the JSON / binary shapes of docs/INTERFACES.md section 2. Pure functions, standard library only.

Every backend that serves the viewer (the real server and tools/serve_mock.py) must produce output that passes these checks; the front end can
rely on them. Each `check_*` returns a list of problems (empty = fine). `assert_ok(problems)` raises AssertionError listing them.
"""
from __future__ import annotations

import math
import re
import struct
import unicodedata
from http import HTTPStatus
from typing import NamedTuple

HEX16 = re.compile(r"^[0-9a-f]{16}$")
ID_RE = re.compile(r"^[a-z0-9_.-]+$")
DTYPES = {"float64": ("d", 8), "float32": ("f", 4), "uint8": ("B", 1)}


def assert_ok(problems: list[str]) -> None:
    if problems:
        raise AssertionError("contract violations:\n  - " + "\n  - ".join(problems))


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _numnull(x) -> bool:
    return x is None or _num(x)


def check_library(d) -> list[str]:
    p: list[str] = []
    if not isinstance(d, list):
        return ["library: not a list"]
    for i, e in enumerate(d):
        if not (isinstance(e, dict) and set(e) >= {"rid", "label", "has_db"}):
            p.append(f"library[{i}]: needs rid, label, has_db")
        elif not HEX16.match(str(e["rid"])) or not isinstance(e["label"], str) or not isinstance(e["has_db"], bool):
            p.append(f"library[{i}]: bad rid / label / has_db")
    return p


def check_session(d) -> list[str]:
    p: list[str] = []
    need = {"rid", "label", "tz", "t0_ns", "t0_iso", "duration_ms", "video", "gaze", "tracks", "lanes", "route", "walk", "annotations", "notes"}
    if not isinstance(d, dict) or not need <= set(d):
        return [f"session: missing keys {sorted(need - set(d)) if isinstance(d, dict) else 'not an object'}"]
    if not HEX16.match(str(d["rid"])):
        p.append("session.rid must be 16 lowercase hex characters")
    if not (isinstance(d["t0_ns"], str) and d["t0_ns"].isdigit()):
        p.append("session.t0_ns must be a decimal string")
    if not (isinstance(d["t0_iso"], str) and d["t0_iso"].endswith("Z")):
        p.append("session.t0_iso must be ISO 8601 UTC with Z")
    if not (_num(d["duration_ms"]) and d["duration_ms"] > 0):
        p.append("session.duration_ms must be a positive number")
    v = d["video"]
    if not (isinstance(v, dict) and isinstance(v.get("url"), str) and v["url"].startswith("video/") and _num(v.get("width")) and _num(v.get("height"))):
        p.append("session.video needs url ('video/...'), width, height (fps, frames optional numbers)")
    g = d["gaze"]
    if not (isinstance(g, dict) and isinstance(g.get("manifest"), dict) and isinstance(g["manifest"].get("columns"), list)):
        p.append("session.gaze needs url, width_px, height_px, first_ms, last_ms, manifest{n, columns[]}")
    else:
        names = [c.get("name") for c in g["manifest"]["columns"]]
        if names != ["t_ms", "x", "y", "worn"]:
            p.append(f"session.gaze.manifest.columns must be t_ms, x, y, worn (got {names})")
        for c in g["manifest"]["columns"]:
            if c.get("dtype") not in DTYPES or not isinstance(c.get("offset"), int) or c["offset"] % 8:
                p.append(f"gaze column {c.get('name')}: dtype must be one of {sorted(DTYPES)} and offset a multiple of 8")
    ids = set()
    for t in d["tracks"]:
        if not (isinstance(t, dict) and set(t) >= {"id", "group", "label", "unit", "kind", "dt_ms", "source", "align", "description", "n"}):
            p.append(f"track needs id, group, label, unit, kind, dt_ms, source, align, description, n: {t!r:.80}")
            continue
        if not ID_RE.match(t["id"]) or t["id"] in ids:
            p.append(f"track id {t['id']!r}: must match [a-z0-9_.-]+ and be unique")
        ids.add(t["id"])
        if t["kind"] not in ("step", "line"):
            p.append(f"track {t['id']}: kind must be step or line")
        if t["kind"] == "step" and not _num(t["dt_ms"]):
            p.append(f"track {t['id']}: a step track needs dt_ms")
    for ln in d["lanes"]:
        if not (isinstance(ln, dict) and set(ln) >= {"id", "group", "label", "n"}):
            p.append(f"lane needs id, group, label, n: {ln!r:.80}")
    if d["route"] is not None and not (isinstance(d["route"], dict) and isinstance(d["route"].get("n"), int)):
        p.append("session.route must be null or {n}")
    if d["walk"] is not None and not (isinstance(d["walk"], dict) and _num(d["walk"].get("start_ms")) and _num(d["walk"].get("end_ms"))):
        p.append("session.walk must be null or {start_ms, end_ms}")
    if not (isinstance(d["annotations"], dict) and isinstance(d["annotations"].get("revision"), int)):
        p.append("session.annotations needs revision (int)")
    if not (isinstance(d["notes"], list) and all(isinstance(n, str) for n in d["notes"])):
        p.append("session.notes must be a list of strings")
    for forbidden in ("recording_id", "wearer", "serial", "zip_path", "path"):
        if forbidden in repr(d).lower():
            p.append(f"session JSON must not contain {forbidden!r} (identifiers and paths never reach the browser)")
    return p


def check_world(d) -> list[str]:
    if not (isinstance(d, dict) and isinstance(d.get("start_ns"), str) and isinstance(d.get("offsets_ns"), list)):
        return ["world: needs start_ns (string) and offsets_ns (list)"]
    o = d["offsets_ns"]
    return [] if all(isinstance(x, int) for x in o) and all(b > a for a, b in zip(o, o[1:])) else ["world.offsets_ns must be strictly increasing integers"]


def check_tracks(d, session) -> list[str]:
    p: list[str] = []
    if not isinstance(d, dict):
        return ["tracks: not an object"]
    for t in session["tracks"]:
        e = d.get(t["id"])
        if not (isinstance(e, dict) and isinstance(e.get("t_ms"), list) and isinstance(e.get("v"), list) and len(e["t_ms"]) == len(e["v"]) == t["n"]):
            p.append(f"tracks[{t['id']}]: needs t_ms and v lists of length n={t['n']}")
            continue
        if not all(_num(x) for x in e["t_ms"]) or not all(b >= a for a, b in zip(e["t_ms"], e["t_ms"][1:])):
            p.append(f"tracks[{t['id']}].t_ms must be finite and non-decreasing")
        if not all(_numnull(x) for x in e["v"]):
            p.append(f"tracks[{t['id']}].v must be numbers or null")
    return p


def check_lanes(d, session) -> list[str]:
    p: list[str] = []
    for ln in session["lanes"]:
        e = d.get(ln["id"]) if isinstance(d, dict) else None
        if not (isinstance(e, dict) and isinstance(e.get("t0_ms"), list) and isinstance(e.get("t1_ms"), list) and len(e["t0_ms"]) == len(e["t1_ms"]) == ln["n"]):
            p.append(f"lanes[{ln['id']}]: needs t0_ms and t1_ms lists of length n={ln['n']}")
            continue
        if any(b < a for a, b in zip(e["t0_ms"], e["t1_ms"])):
            p.append(f"lanes[{ln['id']}]: t1_ms must be >= t0_ms")
        for k, col in (e.get("extra") or {}).items():
            if len(col) != ln["n"]:
                p.append(f"lanes[{ln['id']}].extra[{k}]: length must be n")
    return p


def check_route(d, session) -> list[str]:
    if session["route"] is None:
        return [] if d is None else ["route: session says null but data present"]
    n = session["route"]["n"]
    if not (isinstance(d, dict) and all(isinstance(d.get(k), list) and len(d[k]) == n for k in ("t_ms", "lat", "lon", "speed_ms", "hacc_m"))):
        return [f"route: needs t_ms, lat, lon, speed_ms, hacc_m lists of length n={n}"]
    return [] if all(_num(x) and -90 <= x <= 90 for x in d["lat"]) and all(_num(x) and -180 <= x <= 180 for x in d["lon"]) else ["route: lat/lon out of range"]


def check_gaze_bin(manifest: dict, blob: bytes) -> list[str]:
    p: list[str] = []
    n = manifest["n"]
    end = 0
    for c in manifest["columns"]:
        fmt, size = DTYPES[c["dtype"]]
        if c["offset"] < end:
            p.append(f"gaze column {c['name']} overlaps the previous one")
        end = c["offset"] + n * size
    if len(blob) < end:
        p.append(f"gaze.bin is {len(blob)} bytes, the manifest needs {end}")
        return p
    c0 = manifest["columns"][0]
    t = struct.unpack_from(f"<{n}d", blob, c0["offset"])
    if not all(b >= a for a, b in zip(t, t[1:])):
        p.append("gaze t_ms must be non-decreasing")
    return p


def check_annotations(d) -> list[str]:
    if not (isinstance(d, dict) and d.get("version") == 1 and isinstance(d.get("revision"), int) and isinstance(d.get("items"), list)):
        return ["annotations: needs version 1, revision (int), items (list)"]
    p = []
    for i, a in enumerate(d["items"]):
        if not (isinstance(a, dict) and isinstance(a.get("id"), str) and isinstance(a.get("lane"), str) and isinstance(a.get("label"), str)
                and _num(a.get("t0_ms")) and _numnull(a.get("t1_ms")) and isinstance(a.get("note", ""), str)):
            p.append(f"annotations.items[{i}]: needs id, lane, label (strings), t0_ms (number), t1_ms (number|null), note (string)")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# Wording lint for COMPUTED sentences and labels (docs/FEATURES_SPEC.md, "Dormant (opt-in) features"; used by every later feature's tests)
#
# What is covered: the strings a program BUILDS from data - notes, summary sentences, labels, and the names of columns and fields that carry a number.
# What is not covered: static caveats, the fixed sentences a feature always shows word for word (for example "it says nothing about how the person felt"),
# and the help text of the page. A caveat that must say a banned word is written once, passed in `exempt`, and cut out before the check; better still,
# it is worded without the word. The check cannot know which of your strings are computed: the test chooses what to pass.
# ---------------------------------------------------------------------------------------------------------------------------------
class BannedRule(NamedTuple):
    name: str
    pattern: str                 # the alternatives of one rule; a match must be a whole word (letters on neither side), see banned_hits
    reason: str


# Spatial use of the verb "lie" ("The walk lies outside the recording") is everywhere in the program's own notes and is not deception.
_NOT_SPATIAL = (r"(?![A-Za-z])(?!\s+(?:wholly|completely|entirely|partly|partially|mostly|far|well|just|right|only|outside|inside|within|between|before|after"
                r"|beyond|near|close|in|on|at|below|above|under|over|along|across|behind|ahead)(?![A-Za-z]))")
_CANNOT_SAY = "GazeWake measures eyes, positions and sensors; it cannot say "
BANNED_WORDS = (
    BannedRule("emotion", r"emotions?|emotional(?:ly)?", _CANNOT_SAY + "which emotion a person had."),
    BannedRule("feeling", r"feel|feels|feeling|feelings|felt", _CANNOT_SAY + "what a person felt."),
    BannedRule("mood", r"moods?|moody", _CANNOT_SAY + "a person's mood."),
    BannedRule("stress", r"(?:di)?stress(?:es|ed|ful|ors?)?", _CANNOT_SAY + "that a person was under stress; a rising signal has other causes too (heat, movement, a hill)."),
    BannedRule("anxiety", r"anxiety|anxious(?:ly)?|nervous(?:ly|ness)?|worr(?:y|ies|ied|ying)|panic(?:s|ked|king)?", _CANNOT_SAY + "that a person was anxious."),
    BannedRule("affect", r"happy|happiness|sad|sadness|angry|anger|fear|fears|fearful|afraid|scared|joy|joyful|excited|excitement|bored|boredom|upset|frustrated|frustration",
               _CANNOT_SAY + "how a person felt."),
    BannedRule("arousal", r"arousal|aroused", "'Arousal' reads an inner state into a skin or heart signal, which the data cannot show."),
    BannedRule("deception", r"(?:lie|lies|lying)" + _NOT_SPATIAL + r"|lied|liars?|deceiv(?:e|es|ed|ing)|deception|deceptive|dishonest(?:y)?|truthful(?:ness)?",
               "Nothing in a recording can show whether a person told the truth. ('lies outside', 'lies between' ... in the sense of a place is allowed: see _NOT_SPATIAL "
               "for the words; for any other sentence about a place write 'is' or 'is located'.)"),
    BannedRule("clinical", r"diagnos(?:e|es|ed|is|tic|tics)|disorders?|depress(?:ed|ion|ive)|syndrome", "GazeWake is not a medical tool and must not suggest a diagnosis."),
)
_INVISIBLE = re.compile("[­​-‍⁠﻿]")


def _normal(text: str) -> str:
    """The text as the lint reads it: compatibility forms folded (full-width letters), invisible characters dropped, a camelCase or snake_case name split into
    words, so that `StressLevel`, `stress_level` and `stress level` are the same to every rule. A run of capitals is split before the last one when a lower-case
    letter follows (`HRVStress` -> `HRV Stress`, `GSRArousal` -> `GSR Arousal`)."""
    t = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    t = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", t)
    return re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", t).replace("_", " ")


def _compiled(rule: BannedRule):
    return re.compile(r"(?<![A-Za-z])(?:" + rule.pattern + r")(?![A-Za-z])", re.IGNORECASE)


_COMPILED = {rule.name: _compiled(rule) for rule in BANNED_WORDS}


def _without(text: str, exempt) -> str:
    for caveat in exempt:
        text = text.replace(caveat, " ")
    return text


def banned_hits(text: str, rules=BANNED_WORDS) -> list[tuple[str, str]]:
    """[(rule name, the words found)] in one string. A word counts only as a whole: 'client', 'believe', 'applies', 'seamstress' and 'demotion' pass; 'stressed
    out', 'stress_level', 'MoodScore' and 'a lie detector' do not."""
    t = _normal(text)
    return [(r.name, m.group(0)) for r in rules for m in (_COMPILED.get(r.name) or _compiled(r)).finditer(t)]


def strings_of(obj, *, keys: bool = False) -> list[str]:
    """Every string inside a JSON-like value (text values; with keys=True also the names of the fields), in order."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in ((strings_of(k) if keys else []) + strings_of(v, keys=keys))]
    if isinstance(obj, (list, tuple)):
        return [s for v in obj for s in strings_of(v, keys=keys)]
    return []


def _texts(texts) -> list:
    return [texts] if isinstance(texts, str) else list(texts)


def check_banned_words(texts, *, where: str = "text", exempt=(), rules=BANNED_WORDS) -> list[str]:
    """Problems for the computed sentences / labels in `texts` (one string or many) that contain a banned word (see BANNED_WORDS for the words and the reasons).
    `exempt`: static caveats that may appear inside a string; they are cut out before the check."""
    reasons = {r.name: r.reason for r in rules}
    problems = []
    for i, text in enumerate(_texts(texts)):
        if not isinstance(text, str):
            problems.append(f"{where}[{i}]: not a text")
            continue
        for name, word in banned_hits(_without(text, exempt), rules):
            problems.append(f"{where}[{i}]: '{word}' must not appear in a computed sentence or label ({name}: {reasons[name]}) in {text[:70]!r}")
    return problems


# The words a sentence about data may use to say that it is a reading, not a fact. Taken from the sentences the program already accepts ("inferred", "not
# measured", "about 20 %", "may be too short", "can make the distance too long"), plus the usual ones. Only a lower-case "may" counts: "May" is a month.
# A HEURISTIC, and a loose one: it proves that a hedge word is PRESENT in the sentence, not that the word hedges the claim ("about the sign" and "can be seen on
# the map" count, because "about" and "can" are in the list). It catches the careless sentence that says nothing of the kind; it cannot judge a careful-looking one.
# The list is the owner's to approve (tests/test_contract_lint.py pins the words).
HEDGE_WORDS = re.compile(r"(?<![A-Za-z])(?:may|(?i:might|could|can|about|around|roughly|approximately|approx|nearly|inferred|estimated|estimate|est|likely|unlikely"
                         r"|possibly|possible|perhaps|probably|appears?|seems?|suggests?|not\s+measured|not\s+verified|guess(?:ed)?|assumed))(?![A-Za-z])")
# Words that make a sentence an INTERPRETATION of data (a cause, a meaning, a state of the person) rather than a number or a plain count. A heuristic: a test that
# knows a sentence interprets passes only_interpreting=False and every sentence it hands over must then be hedged.
INTERPRETING_CUES = re.compile(r"(?<![A-Za-z])(?:because|due\s+to|caused?|causes|causing|reasons?|means|meaning|indicat\w*|reflect\w*|reveal\w*|impl(?:y|ies|ied)"
                               r"|explain\w*|shows?\s+that|evidence|signs?\s+of|therefore|as\s+a\s+result|attention|interest(?:ed|ing)?|engag\w*|react\w*"
                               r"|respon(?:d|ds|ded|se)|notic\w*|aware\w*|distract\w*|tired|fatigue\w*|alert\w*|effort|workload)(?![A-Za-z])", re.IGNORECASE)


def has_hedge(sentence: str) -> bool:
    return HEDGE_WORDS.search(_normal(sentence)) is not None


def is_interpreting(sentence: str) -> bool:
    return INTERPRETING_CUES.search(_normal(sentence)) is not None


def sentences(text: str) -> list[str]:
    """The sentences of a text (split after . ! ? and a space)."""
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def check_hedged(texts, *, where: str = "text", only_interpreting: bool = True, exempt=()) -> list[str]:
    """Problems for sentences that interpret data without a hedge word in the SAME sentence. With only_interpreting (the default) a sentence is judged only when
    it holds a cue of INTERPRETING_CUES; with only_interpreting=False every sentence in `texts` must carry a hedge word. `exempt` as in check_banned_words."""
    problems = []
    for i, text in enumerate(_texts(texts)):
        if not isinstance(text, str):
            problems.append(f"{where}[{i}]: not a text")
            continue
        for s in sentences(_without(text, exempt)):
            if (not only_interpreting or is_interpreting(s)) and not has_hedge(s):
                problems.append(f"{where}[{i}]: a sentence that interprets the data needs a hedge word (may, can, about, inferred, estimated, not measured ...): {s[:90]!r}")
    return problems


def check_wording(obj, *, where: str = "output", exempt=(), hedge: bool = True, keys: bool = False) -> list[str]:
    """Both checks for every string in a JSON-like value (see strings_of): banned words everywhere, a hedge in every interpreting sentence. Pass the COMPUTED
    parts only (see the heading of this section), or the static caveats in `exempt`."""
    texts = strings_of(obj, keys=keys)
    return check_banned_words(texts, where=where, exempt=exempt) + (check_hedged(texts, where=where, exempt=exempt) if hedge else [])


# ---------------------------------------------------------------------------------------------------------------------------------
# Status codes of the optional features (docs/INTERFACES.md, "Status codes of refusals")
# ---------------------------------------------------------------------------------------------------------------------------------
GATE_STATUSES = (400, 409, 412, 413)      # a request the program refuses on purpose: bad body, state conflict, a condition not met, something too big (a log, a sound file)
SWITCHED_OFF_STATUS = 503                 # additionally allowed, only for a route that exists but whose function is stopped or paused while the program runs
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,59}$")


def _stock_sentences() -> set[str]:
    """Texts that are not a feature's own words: the name of any HTTP status ('Precondition Failed', which is what the server says when an HttpError has no
    message and routes.MESSAGES has no sentence for the status) and the program's default for 409, which is about the annotations."""
    stock = {status.phrase.lower() for status in HTTPStatus}
    try:
        from gazewake import routes                           # the sentence lives in one place; without the package on the path only the phrases are checked
        stock.add(routes.MESSAGES[409].lower())
    except (ImportError, KeyError):
        pass
    return stock


def check_gate_refusal(status, body, *, switched_off: bool = False) -> list[str]:
    """Problems for the answer to a request that a gate refused. The rule: status 400, 409, 412 or 413 (503 only with switched_off=True: a route that exists but whose
    function is stopped or paused while the program runs; a feature that is off at the start has no routes at all), never 403 or 404 (the page turns
    both into 'this window was closed or restarted'), and a JSON body {"error": a plain sentence, "code": a short snake_case word}; other fields (such as
    "revision") are allowed. `body` is the parsed JSON."""
    p: list[str] = []
    if status in (403, 404):
        p.append(f"status {status} is not allowed for a gate refusal: the page shows 'this window was closed or restarted' instead of the sentence; use 400, 409, 412 or 413")
    elif status == SWITCHED_OFF_STATUS:
        if not switched_off:
            p.append("status 503 is only for 'switched off'; use 400, 409, 412 or 413 for a refusal")
    elif status not in GATE_STATUSES:
        p.append(f"status {status!r} is not one of {GATE_STATUSES} (503 for 'switched off')")
    if not isinstance(body, dict):
        return p + ["the answer must be a JSON object {error, code}"]
    error, code = body.get("error"), body.get("code")
    if not (isinstance(error, str) and error.strip()):
        p.append("error must be a plain sentence (non-empty text)")
    elif len(error) > 400 or "traceback" in error.lower() or "\n" in error.strip():
        p.append("error must be one short sentence (at most 400 characters, no traceback)")
    elif error.strip().lower() in _stock_sentences():
        p.append(f"error {error.strip()!r} is not the feature's own sentence (it is the name of a status or the program's default for the annotations): "
                 "give the HttpError a message that says what the person can do")
    elif " " not in error.strip() or error.strip()[-1] not in ".!?":
        p.append(f"error must be a whole sentence (several words, ending in . ! or ?): {error.strip()[:60]!r}")
    if not (isinstance(code, str) and CODE_RE.match(code)):
        p.append("code must be a short word in lower case with underscores, such as 'not_confirmed'")
    return p


def check_gate_response(response, *, switched_off: bool = False) -> list[str]:
    """check_gate_refusal for an answer object that has .status and .json() (the Response of tests/test_routes.py)."""
    try:
        body = response.json()
    except ValueError:
        body = None
    return check_gate_refusal(response.status, body, switched_off=switched_off)


def check_write_route_guarded(send, rel: str, own_origin: str, *, method: str = "POST", foreign_origin: str = "http://evil.example") -> list[str]:
    """Problems for a write route (POST / PUT) that does not call `req.json()` first. `req.json()` is what checks the Origin and the content type: a route that
    acts without reading a body can be started by any web page the person has open, because a body-less POST never reaches the Origin check. So the page
    always sends a body ({}) and the route always reads it first.
    `send(method, rel, body, headers)` returns an answer with .status and .json(); `own_origin` is the program's own origin. Three requests are sent: a foreign
    Origin with a valid body and a foreign Origin without any body (both must be answered 403), and the right Origin without a body (400, 411 or 415).
    What it cannot see: a route that reads its body late (after it has looked up the recording, say) still gets these three answers when the recording exists,
    so the rule "read the body before you act" is kept by the author. The two write routes of 0.4.0 (annotations, alignment) look the recording up first."""
    json_head = {"Content-Type": "application/json"}
    p: list[str] = []
    for what, body, headers, allowed in (
            ("a foreign Origin with a valid body", "{}", {**json_head, "Origin": foreign_origin}, (403,)),
            ("a foreign Origin and no body", None, {"Origin": foreign_origin}, (403,)),
            ("the right Origin and no body", None, {"Origin": own_origin}, (400, 411, 415))):
        status = send(method, rel, body, headers).status
        if status not in allowed:
            p.append(f"{method} {rel} with {what} was answered {status}, expected {' or '.join(map(str, allowed))}: the route must call req.json() before it acts")
    return p
