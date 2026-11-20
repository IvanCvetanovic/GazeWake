"""Questionnaires: the pure part. Reading a questionnaire that a person wrote as small TOML text, checking one answer, writing a definition back as text,
the two CSV files (the answers; the per-minute table with the answers joined to it). No file, no network, no clock: everything here takes its input as an
argument and returns plain Python values (dicts, lists, text, numbers, bytes) that JSON can carry. Standard library only.

A questionnaire is a text like EXAMPLE_TOML below. It is stored as typed (comments stay); GazeWake reads it with tomllib. Answers belong to a RECORDING,
not to a person: nothing in this module knows a participant, a path or a recording id.

PUBLIC FUNCTIONS (shapes are written out in each docstring)
    parse_definition(text)                       -> {"ok", "id", "definition", "errors"}          text or bytes of a questionnaire; never raises
    validate_answer(question, value)             -> {"ok", "value", "reason", "code"}             one value against one question
    check_answer_record(definition, record, duration_ms=None) -> {"ok", "record", "reason", "code"}   one answer {q, t_ms, v, skipped} against a questionnaire
    answer_status(definition, record)            -> "ok" | "not_in_questionnaire" | "no_longer_fits"
    emit_definition(definition) / toml_string(text)   a definition (or one text) written back as TOML text that parse_definition reads again
    answers_csv(definition, answers, t0_ns=, tz=, style=, include_text=)  -> bytes                the long file (it is also the restore format of the import)
    join_table(table, surveys, t0_ns=, duration_ms=, walk=, repeat=, include_text=) -> {"data", "columns", "outside", "rows"}   the per-minute table plus survey columns
    guard_text / unguard_text                    the spreadsheet-formula guard (a bijection on all text) and its inverse
    check_id(value) / etag_of(data) / snap_t_ms(t_ms) / summarize(definition) / appended_columns(definition, include_text)

ANSWER VALUES (the "v" of a stored answer)
    scale   a whole number from min to max (a -3 vote stays -3)        number  a finite number, |x| <= 1e9, inside low..high when those are set
    choice  one label of the question's choices, as text               multi   a list of labels, each at most once, kept in the order of the choices
    text    free text, at most 2000 characters, no control characters except a line break
    yesno   true or false (CSV and table say yes / no; the code column says 1 / 0)
    A skipped question is {"v": null, "skipped": true}: different from a question that was never answered.

LIMITS (constants below) are checked while reading; nothing here allocates more than they allow.
"""
from __future__ import annotations

import bisect
import csv
import datetime
import difflib
import hashlib
import io
import math
import re
import tomllib
from decimal import Decimal

from . import timeutil

__all__ = ["parse_definition", "validate_answer", "check_answer_record", "answer_status", "emit_definition", "toml_string", "answers_csv", "join_table",
           "guard_text", "unguard_text", "check_id", "etag_of", "snap_t_ms", "summarize", "appended_columns", "EXAMPLE_TOML", "EXAMPLE_ID"]

# ---------------------------------------------------------------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------------------------------------------------------------
SURVEY_FORMAT = 1
TYPES = ("scale", "choice", "multi", "number", "text", "yesno")
WHEN = ("after", "at")                            # "after": asked once for the recording (after the walk); "at": a moment on the timeline, may repeat
STYLES = ("csv", "excel_de")                      # the same two styles as the tidy files: comma and decimal point; semicolon and decimal comma
STYLE_INFO = {"csv": {"delimiter": ",", "decimal": "."}, "excel_de": {"delimiter": ";", "decimal": ","}}
BOM = "﻿"
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")  # a spreadsheet reads a text cell that starts like this as a formula

MAX_DEFINITION_BYTES = 64 * 1024                  # the text of one questionnaire, in UTF-8 bytes
MAX_QUESTIONS = 200
MIN_CHOICES, MAX_CHOICES = 2, 30                  # a "choice" question needs at least two; a "multi" question at least one
MAX_CHOICE_CHARS = 100
MAX_ID_CHARS = 40
MAX_TITLE_CHARS = 120
MAX_QUESTION_CHARS = 300
MAX_HELP_CHARS = 500
MAX_INTRO_CHARS = 2000
MAX_LABEL_CHARS = 60                              # min_label and max_label of a scale
MAX_UNIT_CHARS = 20
SCALE_LIMIT = 100                                 # scale min and max lie in -100 .. 100 (a -3 .. +3 vote fits)
NUMBER_LIMIT = 1e9                                # |number answer| and the bounds low / high
MAX_TEXT_ANSWER_CHARS = 2000
DEFAULT_TEXT_CHARS = 500
MAX_T_MS = 1e10                                   # the same bound as annotations (about 115 days)
MAX_ERRORS = 25                                   # a list of problems is cut here (the last one says there are more)
MAX_SHOWN_KEY = 30                                # a setting name from the file is shown at most this long
MAX_TABLE_ROWS = 20000                            # join_table reads at most this many rows (a day is 1440)
MAX_KEY_PARTS = 500                               # dots in one line outside quotes: tomllib on Python 3.11 needs time that grows with the SQUARE of the parts of one dotted name

LIMITS = {"definition_bytes": MAX_DEFINITION_BYTES, "questions": MAX_QUESTIONS, "choices": MAX_CHOICES, "choice_chars": MAX_CHOICE_CHARS, "id_chars": MAX_ID_CHARS,
          "title_chars": MAX_TITLE_CHARS, "question_chars": MAX_QUESTION_CHARS, "help_chars": MAX_HELP_CHARS, "intro_chars": MAX_INTRO_CHARS,
          "text_answer_chars": MAX_TEXT_ANSWER_CHARS, "scale_limit": SCALE_LIMIT, "number_limit": NUMBER_LIMIT}      # for a page that shows them (plain numbers, JSON-safe)
ID_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")       # fullmatch only: "$" would let a trailing newline through
DEVICE_NAMES = frozenset({"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)})   # Windows opens these instead of a file
RESERVED_IDS = frozenset({"answers_in_minute", "after_repeated"})      # names of the two columns the table adds for every questionnaire
CODE_SUFFIX = "_code"                             # <question>_code is the column of the code of an ordered choice or a yes / no question

STATUS_OK, STATUS_ORPHAN, STATUS_NO_FIT = "ok", "not_in_questionnaire", "no_longer_fits"
ANSWERS_HEADER = ("survey", "question_id", "question", "asked", "type", "start_video_s", "time_local", "answer", "answer_code", "skipped", "source", "status")

TOP_KEYS = ("id", "title", "intro", "format", "question")
COMMON_KEYS = ("id", "text", "type", "when", "required", "help")
TYPE_KEYS = {"scale": ("min", "max", "min_label", "max_label"), "choice": ("choices", "ordered"), "multi": ("choices",),
             "number": ("unit", "low", "high"), "text": ("max_chars",), "yesno": ()}

NS = 1_000_000_000
MINUTE_NS = 60 * NS

# ---------------------------------------------------------------------------------------------------------------------------------
# the example (original wording; no published questionnaire or scale is used or copied)
# ---------------------------------------------------------------------------------------------------------------------------------
EXAMPLE_ID = "walk_comfort"
EXAMPLE_TOML = '''# An example questionnaire. All the wording is made up for this example: change it, delete what you do not need, and keep your own copy.
# A line that starts with # is a note for you; GazeWake skips it.
# Please do not ask for names or for anything else that identifies a person.

id = "walk_comfort"
title = "Comfort during and after the walk"
intro = "A few quick questions. Choose the answer that fits best."

# A question with  when = "at"  is answered at one moment of the video (the button "Answer at this moment").
[[question]]
id = "air_now"
text = "Right now, how warm or cool is the air around you?"
type = "scale"
when = "at"
min = -3
max = 3
min_label = "Much too cool"
max_label = "Much too warm"
help = "Pick the number that fits best. 0 is neither warm nor cool."

# Questions with  when = "after"  are answered once for the whole recording, after the walk.
[[question]]
id = "shade"
text = "How much of the walk was in the shade?"
type = "choice"
when = "after"
ordered = true
choices = ["Almost none", "Some of it", "Most of it", "Almost all of it"]

[[question]]
id = "rest_stop"
text = "Did you stop to rest during the walk?"
type = "yesno"
when = "after"

[[question]]
id = "water_dl"
text = "How much water did you drink during the walk?"
type = "number"
when = "after"
unit = "dl"
low = 0
high = 50

[[question]]
id = "comments"
text = "Is there anything else you want to say about the walk?"
type = "text"
when = "after"
max_chars = 500
help = "Please do not type names."
'''


# ---------------------------------------------------------------------------------------------------------------------------------
# ids
# ---------------------------------------------------------------------------------------------------------------------------------
def check_id(value) -> str | None:
    """None when `value` may be the id of a questionnaire or of a question, else a plain sentence that says what is wrong. An id is a lower-case letter, then
    lower-case letters, digits and _, at most 40 characters in all (so it is safe in a file name and as a column name). Refused as well: the names Windows
    opens as devices (con, prn, aux, nul, com1 .. com9, lpt1 .. lpt9), `answers_in_minute` and `after_repeated` (columns the table adds) and every id
    that ends in _code (the code column of a question)."""
    if type(value) is not str or not value:
        return "The id is missing. Use lower-case letters, digits and _, starting with a letter."
    if len(value) > MAX_ID_CHARS:
        return f"An id can have at most {MAX_ID_CHARS} characters."
    if not ID_RE.fullmatch(value):
        return "An id uses lower-case letters a to z, digits and _, and starts with a letter. No spaces, capitals, dots or accents."
    if value in DEVICE_NAMES:
        return "That id is a name that Windows keeps for devices (con, prn, aux, nul, com1 to com9, lpt1 to lpt9). Choose another id."
    if value in RESERVED_IDS or value.endswith(CODE_SUFFIX):
        return "That id is kept for a column that GazeWake adds to the table (answers_in_minute, after_repeated, or an id that ends in _code). Choose another id."
    return None


def etag_of(data: bytes) -> str:
    """The first 16 hex characters of the SHA-256 of the bytes of a stored definition."""
    return hashlib.sha256(bytes(data)).hexdigest()[:16]


def snap_t_ms(t_ms) -> float:
    """A time in milliseconds cut down to a whole millisecond (floor), the resolution of the exported files: 167.5197 -> 167.0. A store may snap at save, so
    that an exported file read back in lands on the same time and is seen as the same answer."""
    return float(math.floor(t_ms))


# ---------------------------------------------------------------------------------------------------------------------------------
# reading a definition
# ---------------------------------------------------------------------------------------------------------------------------------
# tomllib's own message (its first words) -> a sentence for someone who has never seen TOML. The message is never shown: it may repeat text from the file.
# The same table works on Python 3.11 and 3.14 (3.11 puts the position only in the message text, 3.14 also in the attributes).
_SYNTAX_PLAIN = (
    (r"Invalid statement", "GazeWake cannot read this line. A line is a setting such as name = \"text\" or size = 5, or the words [[question]] alone on a line to begin a question."),
    (r"Expected newline or end of document after a statement", "There is more text after the value on this line. Write every setting on a line of its own."),
    (r"Expected '=' after a key", "A setting needs an equals sign, like name = \"text\"."),
    (r"Expected '\]\]' at the end of an array declaration", "The words [[question]] need two closing brackets."),
    (r"Expected '\]' at the end of a table declaration", "A heading in square brackets is not closed. For a question write [[question]]."),
    (r"Expected ", "Something is missing here, such as a closing bracket, a comma or an equals sign."),
    (r"Found invalid character", "This character is not allowed here. Look for a stray symbol, or for a text without quotes."),
    (r"Cannot declare .* twice", "The same name is used twice in the same place. Keep only one of them."),
    (r"Cannot overwrite a value", "This line sets a name that is already set. Keep only one of them."),
    (r"Cannot (?:mutate immutable|redefine) namespace", "This line changes something that was already finished above. Write each question as its own [[question]] block."),
    (r"Duplicate inline table key", "A name is used twice inside the braces. Keep only one of them."),
    (r"Invalid initial character for a key part", "A name can use letters, digits, _ and -. Check how this line starts."),
    (r"Unclosed array", "A list in square brackets is not closed. Add the closing bracket."),
    (r"Unclosed inline table", "A group in curly braces is not closed. Add the closing brace."),
    (r"Unescaped '\\' in a string", "A backslash inside a text begins a special character. Write two backslashes to get one, or put the text in single quotes."),
    (r"Invalid hex value", "A \\u or \\U code in a text needs four or eight hexadecimal digits."),
    (r"Escaped character is not a Unicode scalar value", "A \\u code in a text does not name a real character."),
    (r"Unterminated string", "A text in quotes is not closed. Add the closing quote."),
    (r"Illegal character '\\[nr]'", "A text in quotes must be closed on the same line. Add the closing quote."),
    (r"Illegal character", "This character is not allowed inside a text. Remove it, or write it with a backslash code."),
    (r"Invalid date or datetime", "Dates and times are not used in a questionnaire. Put the value in quotes if it is text."),
    (r"Invalid value", "This value is not valid. Text needs quotes (\"like this\"), numbers are written plainly (5 or -3), and true or false have no quotes."),
)
_SYNTAX_COMPILED = tuple((re.compile(p), s) for p, s in _SYNTAX_PLAIN)
SYNTAX_FALLBACK = "GazeWake cannot read this part of the text."
ENDS_EARLY = "The text stops too early. Something is still open or unfinished at the end: a quote, a bracket, or a value after an equals sign."
_UNFINISHED = re.compile(r"Unterminated string|Unclosed (?:array|inline table)|Expected |Invalid value")      # what tomllib says when the text ends in the middle of something
_AT = re.compile(r"\(at (?:line (\d+), column (\d+)|end of document)\)\s*$")


def _fail(code: str, message: str, line=None, column=None) -> dict:
    return {"ok": False, "id": None, "definition": None, "errors": [{"line": line, "column": column, "message": message, "code": code, "question": None}]}


def _end_position(text: str) -> tuple[int, int]:
    """(line, column) just after the last character, the way tomllib counts them."""
    return text.count("\n") + 1, len(text) - (text.rfind("\n") + 1) + 1


def _syntax_error(e: Exception, text: str) -> dict:
    """The plain error for a TOMLDecodeError. Python 3.11 has no lineno; both versions put '(at line L, column C)' or '(at end of document)' in the message."""
    message = str(e.args[0]) if e.args else ""
    m = _AT.search(message)
    head = message[:m.start()].strip() if m else message
    at_end = m is not None and m.group(1) is None or (m is None and isinstance(getattr(e, "pos", None), int) and e.pos >= len(text))
    if at_end and (m is None or _UNFINISHED.match(head)):                    # (a mistake on the last line of a file without a final line break, such as a name set twice, is not an unfinished text)
        line, column = _end_position(text)
        return _fail("ends_early", ENDS_EARLY, line, column)
    line = column = None
    if at_end:
        line, column = _end_position(text)
    elif m is not None:
        line, column = int(m.group(1)), int(m.group(2))
    elif isinstance(getattr(e, "lineno", None), int) and isinstance(getattr(e, "colno", None), int):
        line, column = e.lineno, e.colno
    sentence = next((s for rx, s in _SYNTAX_COMPILED if rx.match(head)), SYNTAX_FALLBACK)
    return _fail("syntax", sentence, line, column)


def _dotted_line(text: str) -> int | None:
    """The number of the first line that has more than MAX_KEY_PARTS dots outside quoted text and comments, else None. Python 3.11's tomllib reads `a.a.a. ... a = 1`
    in time that grows with the square of the parts (31,800 parts in a text of 64 KB took 16 seconds), and the size cap alone does not stop that. A questionnaire needs no
    dotted name at all, so the limit is generous; the scan is one pass and does nothing for a line with fewer dots than the limit."""
    for number, line in enumerate(text.split("\n"), 1):
        if line.count(".") <= MAX_KEY_PARTS:
            continue
        dots, quote, i, n = 0, "", 0, len(line)
        while i < n:
            c = line[i]
            if quote:
                if c == "\\" and quote == '"':
                    i += 1
                elif c == quote:
                    quote = ""
            elif c == '"' or c == "'":
                quote = c
            elif c == ".":
                dots += 1
            elif c == "#":
                break
            i += 1
        if dots > MAX_KEY_PARTS:
            return number
    return None


_HEADER_Q = re.compile(r"[ \t]*\[\[[ \t]*question[ \t]*\]\][ \t]*(?:#.*)?")
_HEADER_ANY = re.compile(r"[ \t]*\[")
_KEY_LINE = re.compile(r"""([ \t]*)(?:([A-Za-z0-9_-]+)|"([^"\n]*)"|'([^'\n]*)')[ \t]*=""")


def _scan_lines(text: str):
    """(top, blocks): where the settings sit, found by looking at the lines. top = {key: (line, column)}; blocks = one dict per [[question]] heading, in order,
    {key: (line, column)} plus "_head" for the heading itself. Only a hint for the error messages (a text that spans several lines can fool it), which is
    why the caller uses it only when the number of headings equals the number of questions that were read."""
    top: dict = {}
    blocks: list = []
    target = top
    for number, line in enumerate(text.split("\n"), 1):                  # (tomllib counts lines by "\n" too, so a Windows file "\r\n" has the same numbers)
        line = line.rstrip("\r")
        if _HEADER_Q.fullmatch(line):
            target = {"_head": (number, len(line) - len(line.lstrip(" \t")) + 1)}
            blocks.append(target)
        elif _HEADER_ANY.match(line):
            target = {}
        else:
            m = _KEY_LINE.match(line)
            if m:
                key = m.group(2) or m.group(3) or m.group(4) or ""
                target.setdefault(key, (number, len(m.group(1)) + 1))
    return top, blocks


def _shown(key) -> str:
    """A name from the file for a message: cut short, without control characters."""
    s = key if type(key) is str else "?"
    s = "".join(c if c.isprintable() else "?" for c in s[:MAX_SHOWN_KEY])
    return s + ("..." if type(key) is str and len(key) > MAX_SHOWN_KEY else "")


class _Errors:
    """Collects the problems of one definition (at most MAX_ERRORS) with the best line hint."""

    def __init__(self, scan):
        self.scan, self.items, self.cut = scan, [], False

    def add(self, code: str, message: str, q: int | None = None, key: str | None = None) -> None:
        if len(self.items) >= MAX_ERRORS:
            self.cut = True
            return
        place = None
        if self.scan is not None:
            top, blocks = self.scan
            if q is None:
                place = top.get(key) if key else None
            elif 1 <= q <= len(blocks):
                place = blocks[q - 1].get(key) if key else None
                place = place or blocks[q - 1].get("_head")
        self.items.append({"line": place[0] if place else None, "column": place[1] if place else None, "message": message, "code": code, "question": q})

    def result(self) -> list:
        if self.cut:
            self.items.append({"line": None, "column": None, "message": "There are more problems. Fix these first, then check again.", "code": "more_errors", "question": None})
        return self.items


def _kind_of(v) -> str:
    """What a value read from the text is, by its exact Python type (a subclass or a date never passes as a number or a text)."""
    t = type(v)
    if t is str:
        return "text"
    if t is bool:
        return "bool"
    if t is int:
        return "whole"
    if t is float:
        return "number"
    if t is list:
        return "list"
    if t is dict:
        return "table"
    if t in (datetime.date, datetime.time, datetime.datetime):
        return "date"
    return "other"


_EXPECTED = {"text": "text in quotes, like \"this\"", "whole": "a whole number, like 5 or -3", "number": "a number, like 2.5 or -3", "bool": "true or false (without quotes)",
             "list": "a list in square brackets, like [\"a\", \"b\"]"}


def _text_problem(s: str, limit: int, multiline: bool = False) -> str | None:
    """None when the text is usable, else what is wrong, as the end of a sentence ("is longer than 300 characters")."""
    if len(s) > limit:
        return f"is longer than {limit} characters"
    for ch in s:
        o = ord(ch)
        if 0xD800 <= o <= 0xDFFF:
            return "has a character that cannot be saved"
        if o < 32 or 127 <= o < 160:
            if multiline and ch in "\n\t":
                continue
            return "has a control character, such as a line break or a tab, which is not allowed there" if not multiline else "has a control character that is not allowed"
    return None


def _suggest(key, allowed) -> str:
    near = difflib.get_close_matches(key[:MAX_SHOWN_KEY], list(allowed), n=1, cutoff=0.6) if type(key) is str else []
    return f" Did you mean '{near[0]}'?" if near else ""


def _number_value(v):
    """An int or float read from the text as the value to keep: a whole float becomes an int, so that it is the same after being written and read again."""
    if type(v) is float and v == math.floor(v) and abs(v) < 1e15:
        return int(v)
    return v


def _pick(data: dict, key: str, kinds: tuple, errs: _Errors, where: str, q, *, default, limit=None, multiline=False, required=False, label=None):
    """Reads one optional (or required) setting of a given kind with the common checks; returns the value, or `default` when missing; problems go to errs."""
    if key not in data:
        if required:
            errs.add("missing_setting", f"{where} needs the setting '{key}'.", q, None)
        return default
    v = data[key]
    kind = _kind_of(v)
    if kind not in kinds:
        if kind == "date":
            errs.add("bad_value", f"{where}: '{key}' holds a date or time, which is not used here." + (" Put text in quotes." if "text" in kinds else ""), q, key)
        else:
            errs.add("bad_value", f"{where}: '{key}' must be {_EXPECTED[kinds[0]]}.", q, key)
        return default
    if kind == "text":
        problem = _text_problem(v, limit, multiline) if limit else None
        if problem:
            errs.add("bad_value", f"{where}: the setting '{key}' {problem}.", q, key)
            return default
    return v


def _check_choices(data: dict, kind: str, errs: _Errors, where: str, q) -> list | None:
    if "choices" not in data:
        errs.add("missing_setting", f"{where} needs the setting 'choices', a list of the answers to choose from.", q)
        return None
    raw = data["choices"]
    if _kind_of(raw) != "list":
        errs.add("bad_value", f"{where}: 'choices' must be {_EXPECTED['list']}.", q, "choices")
        return None
    smallest = MIN_CHOICES if kind == "choice" else 1
    if not smallest <= len(raw) <= MAX_CHOICES:
        errs.add("bad_value", f"{where}: 'choices' needs {smallest} to {MAX_CHOICES} entries.", q, "choices")
        return None
    out, seen = [], set()
    for i, item in enumerate(raw, 1):
        if _kind_of(item) != "text":
            errs.add("bad_value", f"{where}: choice {i} must be text in quotes.", q, "choices")
            return None
        label = item.strip()
        problem = _text_problem(label, MAX_CHOICE_CHARS)
        if problem:
            errs.add("bad_value", f"{where}: choice {i} {problem}.", q, "choices")
        elif not label:
            errs.add("bad_value", f"{where}: choice {i} is empty.", q, "choices")
        elif label[0] in ("=", "@"):
            errs.add("bad_value", f"{where}: choice {i} starts with {label[0]}, which a spreadsheet would read as a formula. Start it with another character.", q, "choices")
        elif kind == "multi" and ";" in label:
            errs.add("bad_value", f"{where}: choice {i} contains a semicolon, which is used to join the ticked choices. Leave it out.", q, "choices")
        elif label.casefold() in seen:
            errs.add("bad_value", f"{where}: choice {i} is the same as an earlier choice.", q, "choices")
        else:
            seen.add(label.casefold())
            out.append(label)
    if len(out) != len(raw):
        return None
    for i, label in enumerate(out, 1):                    # a download writes a label that starts with - or + behind an apostrophe; another label must not look like that
        if guard_text(label) != label and guard_text(label).casefold() in seen:
            errs.add("bad_value", f"{where}: choice {i} is the same as another choice once an apostrophe is put in front of it (downloads do that to a label that starts with - or +). Change one of them.", q, "choices")
            return None
    return out


def _check_bound(v, key, errs: _Errors, where: str, q):
    """A low / high bound: a finite number, |x| <= NUMBER_LIMIT; returns it (a whole float as an int) or None when it is missing or refused."""
    kind = _kind_of(v)
    if kind not in ("whole", "number"):
        errs.add("bad_value", f"{where}: '{key}' holds a date or time, which is not used here." if kind == "date" else f"{where}: '{key}' must be {_EXPECTED['number']}.", q, key)
        return None
    if kind == "number" and not math.isfinite(v):
        errs.add("bad_value", f"{where}: '{key}' is not a usable number.", q, key)
        return None
    if abs(v) > NUMBER_LIMIT:
        errs.add("bad_value", f"{where}: '{key}' must lie between -1000000000 and 1000000000.", q, key)
        return None
    return _number_value(v)


def _check_question(n: int, raw, errs: _Errors, ids: dict) -> dict | None:
    where = f"Question {n}"
    if type(raw) is not dict:
        errs.add("bad_value", f"{where} is not written as a [[question]] block.", n)
        return None
    before = len(errs.items)
    qtype = _pick(raw, "type", ("text",), errs, where, n, default=None, required=True)
    if qtype is not None and qtype not in TYPES:
        errs.add("bad_value", f"{where}: the type must be one of {', '.join(TYPES)}." + _suggest(qtype, TYPES), n, "type")
        qtype = None
    allowed = COMMON_KEYS + TYPE_KEYS.get(qtype, ()) if qtype else COMMON_KEYS + tuple(k for ks in TYPE_KEYS.values() for k in ks)
    for key in raw:
        if key in allowed:
            continue
        other = next((t for t, ks in TYPE_KEYS.items() if key in ks), None)
        if qtype and other:
            errs.add("unknown_setting", f"{where} is a {qtype} question, so the setting '{_shown(key)}' does not belong to it.", n, key)
        else:
            errs.add("unknown_setting", f"{where} has the setting '{_shown(key)}', which GazeWake does not know." + _suggest(key, allowed), n, key)
    qid = _pick(raw, "id", ("text",), errs, where, n, default=None, required=True)
    if qid is not None:
        problem = check_id(qid)
        if problem:
            errs.add("bad_id", f"{where}: {problem}", n, "id")
            qid = None
        elif qid in ids:
            errs.add("duplicate_id", f"{where} uses the same id as question {ids[qid]}. Every question needs an id of its own.", n, "id")
            qid = None
        else:
            ids[qid] = n
    text = _pick(raw, "text", ("text",), errs, where, n, default=None, limit=MAX_QUESTION_CHARS, required=True)
    if text is not None and not text.strip():
        errs.add("bad_value", f"{where}: the setting 'text' is empty.", n, "text")
        text = None
    when = _pick(raw, "when", ("text",), errs, where, n, default="after")
    if when not in WHEN:
        errs.add("bad_value", f"{where}: 'when' must be \"after\" (once, after the walk) or \"at\" (at a moment of the video).", n, "when")
        when = None
    required = _pick(raw, "required", ("bool",), errs, where, n, default=False)
    help_text = _pick(raw, "help", ("text",), errs, where, n, default="", limit=MAX_HELP_CHARS, multiline=True)
    out = {"id": qid, "text": text, "type": qtype, "when": when, "required": required, "help": help_text}
    if qtype == "scale":
        lo = _pick(raw, "min", ("whole",), errs, where, n, default=None, required=True)
        hi = _pick(raw, "max", ("whole",), errs, where, n, default=None, required=True)
        for key, v in (("min", lo), ("max", hi)):
            if v is not None and abs(v) > SCALE_LIMIT:
                errs.add("bad_value", f"{where}: '{key}' must lie between -{SCALE_LIMIT} and {SCALE_LIMIT}.", n, key)
                if key == "min":
                    lo = None
                else:
                    hi = None
        if lo is not None and hi is not None and not lo < hi:
            errs.add("bad_value", f"{where}: 'min' must be smaller than 'max'.", n, "min")
        out.update({"min": lo, "max": hi, "min_label": _pick(raw, "min_label", ("text",), errs, where, n, default="", limit=MAX_LABEL_CHARS),
                    "max_label": _pick(raw, "max_label", ("text",), errs, where, n, default="", limit=MAX_LABEL_CHARS)})
    elif qtype in ("choice", "multi"):
        out["choices"] = _check_choices(raw, qtype, errs, where, n)
        if qtype == "choice":
            out["ordered"] = _pick(raw, "ordered", ("bool",), errs, where, n, default=False)
    elif qtype == "number":
        low = _check_bound(raw["low"], "low", errs, where, n) if "low" in raw else None
        high = _check_bound(raw["high"], "high", errs, where, n) if "high" in raw else None
        if low is not None and high is not None and low > high:
            errs.add("bad_value", f"{where}: 'low' must not be larger than 'high'.", n, "low")
        out.update({"unit": _pick(raw, "unit", ("text",), errs, where, n, default="", limit=MAX_UNIT_CHARS), "low": low, "high": high})
    elif qtype == "text":
        chars = _pick(raw, "max_chars", ("whole",), errs, where, n, default=DEFAULT_TEXT_CHARS)
        if not 1 <= chars <= MAX_TEXT_ANSWER_CHARS:
            errs.add("bad_value", f"{where}: 'max_chars' must lie between 1 and {MAX_TEXT_ANSWER_CHARS}.", n, "max_chars")
        out["max_chars"] = chars
    if len(errs.items) > before or errs.cut:
        return None
    return out


def _validate(data: dict, text: str) -> dict:
    questions_raw = data.get("question")
    scan = _scan_lines(text)
    if type(questions_raw) is list and len(scan[1]) != len(questions_raw):
        scan = None                                   # the line hints do not agree with what was read: better no line than a wrong one
    errs = _Errors(scan)
    for key in data:
        if key not in TOP_KEYS:
            errs.add("unknown_setting", f"The questionnaire has the setting '{_shown(key)}', which GazeWake does not know." + _suggest(key, TOP_KEYS), None, key)
    qid = _pick(data, "id", ("text",), errs, "The questionnaire", None, default=None, required=True)
    if qid is not None:
        problem = check_id(qid)
        if problem:
            errs.add("bad_id", f"The questionnaire id: {problem}", None, "id")
            qid = None
    title = _pick(data, "title", ("text",), errs, "The questionnaire", None, default=None, limit=MAX_TITLE_CHARS)
    title = title.strip() or None if title is not None else None
    intro = _pick(data, "intro", ("text",), errs, "The questionnaire", None, default="", limit=MAX_INTRO_CHARS, multiline=True)
    fmt = _pick(data, "format", ("whole",), errs, "The questionnaire", None, default=SURVEY_FORMAT)
    if fmt != SURVEY_FORMAT:
        errs.add("bad_value", f"The questionnaire says format = {fmt if type(fmt) is int and abs(fmt) < 10**6 else '?'}; this version of GazeWake reads format {SURVEY_FORMAT}.", None, "format")
    questions: list = []
    if "question" not in data:
        errs.add("missing_setting", "The questionnaire has no questions. Add at least one block that starts with [[question]].")
    elif type(questions_raw) is not list:
        errs.add("bad_value", "Write each question as [[question]] with two brackets on each side, not as a single setting.", None, "question")
    elif not questions_raw:
        errs.add("missing_setting", "The questionnaire has no questions. Add at least one block that starts with [[question]].")
    elif len(questions_raw) > MAX_QUESTIONS:
        errs.add("too_many", f"The questionnaire has {len(questions_raw)} questions; the most GazeWake reads is {MAX_QUESTIONS}.")
    else:
        ids: dict = {}
        questions = [_check_question(n, raw, errs, ids) for n, raw in enumerate(questions_raw, 1)]
    errors = errs.result()
    if errors or any(q is None for q in questions):
        return {"ok": False, "id": qid, "definition": None, "errors": errors}
    return {"ok": True, "id": qid, "errors": [], "definition": {"id": qid, "title": title if title is not None else qid, "intro": intro, "format": SURVEY_FORMAT,
                                                              "questions": questions}}


def parse_definition(text) -> dict:
    """Reads a questionnaire. `text` is the text (or its UTF-8 bytes) of a definition; a byte-order mark is skipped. Never raises: whatever the input is, even
    60,000 opening brackets, a date, nan or a number of 5000 digits, the answer is
        {"ok": True,  "id": <the questionnaire id>, "definition": {...normalised...}, "errors": []}
        {"ok": False, "id": <the id when it is usable, else None>, "definition": None, "errors": [{"line", "column", "message", "code", "question"}, ...]}
    line / column are 1-based numbers or None where they are not known; `question` is the number (1-based) of the question the problem is about, or None; `message`
    is a plain sentence that never repeats text from the file except a setting name cut to 30 characters; `code` is a short word: too_big, empty, bad_text,
    bad_encoding, syntax, ends_early, too_deep, bad_value, bad_id, duplicate_id, unknown_setting, missing_setting, too_many, more_errors, internal. At most
    MAX_ERRORS problems are listed.
    The normalised definition is {"id", "title", "intro", "format": 1, "questions": [question, ...]}; every question has "id", "text", "type", "when" ("after"|"at"),
    "required" (advisory: the form shows what is missing but never refuses a save), "help" and the settings of its type:
        scale   "min", "max" (whole numbers, min < max), "min_label", "max_label"           choice  "choices" (2..30 labels), "ordered" (bool)
        multi   "choices" (1..30 labels, no ';')                                            number  "unit", "low", "high" (numbers or null)
        text    "max_chars" (1..2000, default 500)                                          yesno   no more settings
    Labels are stripped of spaces at both ends; a label may not start with = or @ (a leading - or + is fine: the export guards it and the import undoes that)."""
    try:
        return _read(text)
    except Exception:                                  # whatever happens inside, the caller gets a plain problem, never an exception
        return _fail("internal", "GazeWake could not read this text.")


def _read(text) -> dict:
    if isinstance(text, (bytes, bytearray)):
        raw = bytes(text)
        if len(raw) > MAX_DEFINITION_BYTES:
            return _fail("too_big", f"The text is longer than {MAX_DEFINITION_BYTES // 1024} KB, which is more than GazeWake reads for one questionnaire.")
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return _fail("bad_encoding", "The file is saved as UTF-16. Save it again as UTF-8 (in Notepad: Save as, then choose the encoding UTF-8).")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return _fail("bad_encoding", "The file is not saved as UTF-8. Save it again as UTF-8 (in Notepad: Save as, then choose the encoding UTF-8).")
    if not isinstance(text, str):
        return _fail("bad_text", "There is no text to read.")
    text = str(text)
    if text.startswith(BOM):
        text = text[1:]
    if len(text) > MAX_DEFINITION_BYTES:
        return _fail("too_big", f"The text is longer than {MAX_DEFINITION_BYTES // 1024} KB, which is more than GazeWake reads for one questionnaire.")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        return _fail("bad_encoding", "The text has a character that cannot be saved.")
    if size > MAX_DEFINITION_BYTES:
        return _fail("too_big", f"The text is longer than {MAX_DEFINITION_BYTES // 1024} KB, which is more than GazeWake reads for one questionnaire.")
    if not text.strip():
        return _fail("empty", "The text is empty. Write a questionnaire, or start from the example.")
    crowded = _dotted_line(text)
    if crowded is not None:
        return _fail("too_deep", "A name on this line has far too many parts joined by dots. A questionnaire needs none: write each setting as name = value.", crowded, 1)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return _syntax_error(e, text)
    except RecursionError:
        return _fail("too_deep", "The text has too many brackets inside each other.")
    except (ValueError, OverflowError, MemoryError):
        return _fail("bad_value", "A number in the text has too many digits, or a value is not valid.")
    return _validate(data, text)


def summarize(definition: dict) -> dict:
    """{"id", "title", "questions": n, "after": n, "at": n} of a normalised definition (for a list of questionnaires)."""
    qs = definition["questions"]
    return {"id": definition["id"], "title": definition["title"], "questions": len(qs), "after": sum(q["when"] == "after" for q in qs), "at": sum(q["when"] == "at" for q in qs)}


# ---------------------------------------------------------------------------------------------------------------------------------
# one answer
# ---------------------------------------------------------------------------------------------------------------------------------
def _verdict(ok: bool, value=None, reason: str | None = None, code: str | None = None) -> dict:
    return {"ok": ok, "value": value, "reason": reason, "code": code}


def _is_finite_number(v) -> bool:
    if type(v) is int:
        return True
    return type(v) is float and math.isfinite(v)


def validate_answer(question: dict, value) -> dict:
    """One value against one question of a normalised definition. Returns {"ok": True, "value": <the value to keep>, "reason": None, "code": None} or
    {"ok": False, "value": None, "reason": <a plain sentence>, "code": wrong_type | not_whole | out_of_range | not_finite | not_a_choice | duplicate_choice | empty |
    too_long | bad_characters}. Kept values: scale -> an int (5.0 becomes 5); number -> an int when it is whole (21.0 becomes 21), else a float; choice -> the label;
    multi -> the list in the order of the question's choices; text -> the text as typed; yesno -> a bool. True and False are never numbers; a number given as text
    ("5") is refused; nan and infinity are refused. `required` is not looked at (it is advisory). Never raises for any value."""
    try:
        return _validate_answer(question, value)
    except Exception:
        return _verdict(False, None, "This answer cannot be used.", "wrong_type")


def _validate_answer(question: dict, value) -> dict:
    kind = question["type"]
    if kind == "scale":
        lo, hi = question["min"], question["max"]
        sentence = f"Choose a whole number from {lo} to {hi}."
        if not _is_finite_number(value):
            return _verdict(False, None, sentence, "not_finite" if type(value) is float else "wrong_type")
        if type(value) is float:
            if value != math.floor(value):
                return _verdict(False, None, sentence, "not_whole")
            value = int(value)
        if not lo <= value <= hi:
            return _verdict(False, None, sentence, "out_of_range")
        return _verdict(True, value)
    if kind == "number":
        if type(value) is float and not math.isfinite(value):
            return _verdict(False, None, "The number is not a usable number.", "not_finite")
        if not _is_finite_number(value):
            return _verdict(False, None, "A number is needed.", "wrong_type")
        if abs(value) > NUMBER_LIMIT:
            return _verdict(False, None, "The number is too large.", "out_of_range")
        value = _number_value(value)
        low, high = question.get("low"), question.get("high")
        if low is not None and value < low:
            return _verdict(False, None, f"The number must be at least {low}.", "out_of_range")
        if high is not None and value > high:
            return _verdict(False, None, f"The number must be at most {high}.", "out_of_range")
        return _verdict(True, value)
    if kind == "choice":
        if type(value) is not str:
            return _verdict(False, None, "Choose one of the listed choices.", "wrong_type")
        if value not in question["choices"]:
            return _verdict(False, None, "That is not one of the listed choices.", "not_a_choice")
        return _verdict(True, value)
    if kind == "multi":
        if type(value) is not list or any(type(x) is not str for x in value):
            return _verdict(False, None, "Choose one or more of the listed choices.", "wrong_type")
        if not value:
            return _verdict(False, None, "Choose at least one of the listed choices, or skip the question.", "empty")
        if len(set(value)) != len(value):
            return _verdict(False, None, "A choice is ticked more than once.", "duplicate_choice")
        if any(x not in question["choices"] for x in value):
            return _verdict(False, None, "That is not one of the listed choices.", "not_a_choice")
        return _verdict(True, [c for c in question["choices"] if c in value])
    if kind == "text":
        if type(value) is not str:
            return _verdict(False, None, "A text answer needs text.", "wrong_type")
        if not value.strip():
            return _verdict(False, None, "The text is empty. Type something, or skip the question.", "empty")
        limit = min(question.get("max_chars", DEFAULT_TEXT_CHARS), MAX_TEXT_ANSWER_CHARS)
        if len(value) > limit:
            return _verdict(False, None, f"The text is longer than {limit} characters.", "too_long")
        if _text_problem(value, limit, True) is not None or "\t" in value:
            return _verdict(False, None, "The text has a character that cannot be saved.", "bad_characters")
        return _verdict(True, value)
    if kind == "yesno":
        if type(value) is not bool:
            return _verdict(False, None, "Answer yes or no.", "wrong_type")
        return _verdict(True, value)
    return _verdict(False, None, "This question has a type that GazeWake does not know.", "wrong_type")


def _t_ms_ok(t) -> bool:
    return _is_finite_number(t) and 0 <= t <= MAX_T_MS


def check_answer_record(definition: dict, record, duration_ms=None) -> dict:
    """One stored answer {"q": question id, "t_ms": number | null, "v": value, "skipped": bool (optional)} against a normalised definition. Returns
    {"ok": True, "record": {"q", "t_ms", "v"[, "skipped": True]}, "reason": None, "code": None} or {"ok": False, "record": None, "reason": <plain sentence>, "code": ...}
    with the codes of validate_answer and unknown_question | needs_time | has_time | bad_time | bad_record. Rules: an "after" question has t_ms null; an "at" question has
    0 <= t_ms <= duration_ms (when duration_ms is given; always <= 1e10); a skipped answer has v null. Other keys of the record (id, src ...) are not looked at and
    not returned. The time is returned as given (a store may snap it with snap_t_ms)."""
    try:
        return _check_record(definition, record, duration_ms)
    except Exception:
        return {"ok": False, "record": None, "reason": "This answer cannot be used.", "code": "bad_record"}


def _bad(reason: str, code: str) -> dict:
    return {"ok": False, "record": None, "reason": reason, "code": code}


def _check_record(definition: dict, record, duration_ms) -> dict:
    if type(record) is not dict:
        return _bad("An answer must be an object with q, t_ms and v.", "bad_record")
    question = next((q for q in definition["questions"] if q["id"] == record.get("q")), None) if type(record.get("q")) is str else None
    if question is None:
        return _bad("This questionnaire has no question with that id.", "unknown_question")
    t = record.get("t_ms")
    if question["when"] == "after":
        if t is not None:
            return _bad("A question for after the walk has no time.", "has_time")
    else:
        if t is None:
            return _bad("A question for a moment of the video needs the time of that moment.", "needs_time")
        limit = MAX_T_MS if duration_ms is None else min(float(duration_ms), MAX_T_MS)
        if not _t_ms_ok(t) or t > limit:
            return _bad("The time is not inside the recording.", "bad_time")
    skipped = record.get("skipped")
    if skipped is not None and type(skipped) is not bool:
        return _bad("skipped must be true or false.", "bad_record")
    if skipped:
        if record.get("v") is not None:
            return _bad("A skipped question has no value.", "bad_record")
        return {"ok": True, "record": {"q": question["id"], "t_ms": t, "v": None, "skipped": True}, "reason": None, "code": None}
    verdict = validate_answer(question, record.get("v"))
    if not verdict["ok"]:
        return _bad(verdict["reason"], verdict["code"])
    return {"ok": True, "record": {"q": question["id"], "t_ms": t, "v": verdict["value"]}, "reason": None, "code": None}


def _fit(question: dict | None, record) -> tuple[str, object]:
    """(status, value) of a stored answer against the current question: status is STATUS_OK, STATUS_ORPHAN (no such question now) or STATUS_NO_FIT (the question
    changed so that the answer no longer fits); value is the checked value for STATUS_OK (None for a skipped answer)."""
    if question is None:
        return STATUS_ORPHAN, None
    t = record.get("t_ms")
    if question["when"] == "after" and t is not None or question["when"] == "at" and not _t_ms_ok(t):
        return STATUS_NO_FIT, None
    if record.get("skipped") is True:
        return STATUS_OK, None
    verdict = validate_answer(question, record.get("v"))
    return (STATUS_OK, verdict["value"]) if verdict["ok"] else (STATUS_NO_FIT, None)


def answer_status(definition: dict, record) -> str:
    """STATUS_OK "ok", STATUS_ORPHAN "not_in_questionnaire" (the question is gone) or STATUS_NO_FIT "no_longer_fits" (the question changed: another type, a
    shorter scale, a choice that was removed, or it moved between after and at). Never raises."""
    try:
        if type(record) is not dict:
            return STATUS_NO_FIT
        question = next((q for q in definition["questions"] if q["id"] == record.get("q")), None)
        return _fit(question, record)[0]
    except Exception:
        return STATUS_NO_FIT


# ---------------------------------------------------------------------------------------------------------------------------------
# writing TOML
# ---------------------------------------------------------------------------------------------------------------------------------
_SHORT_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def toml_string(s: str) -> str:
    """`s` as a TOML basic string, with the quotes: " and \\ are escaped, control characters (NUL, tab, line breaks, DEL ...), the line and paragraph separators
    U+2028 / U+2029 and a byte-order mark are written as \\u codes, everything else (accents, emoji) as it is. tomllib reads the result back as `s`.
    A lone surrogate cannot be written as a character: ValueError."""
    if type(s) is not str:
        raise ValueError("a text is needed")
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch in _SHORT_ESCAPES:
            out.append(_SHORT_ESCAPES[ch])
        elif o < 32 or 127 <= o < 160 or o in (0x2028, 0x2029, 0xFEFF):
            out.append(f"\\u{o:04x}")
        elif 0xD800 <= o <= 0xDFFF:
            raise ValueError("the text has a character that cannot be saved")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _toml_number(v) -> str:
    if type(v) is int:
        return str(v)
    if type(v) is float and math.isfinite(v):
        return repr(v)
    raise ValueError("a finite number is needed")


def emit_definition(definition: dict) -> str:
    """A normalised definition as TOML text that parse_definition reads back as the same definition (the round trip is tested). Settings that hold their default
    (required = false, help = "", ordered = false, labels, unit, low, high, the default max_chars) are left out. No comments (they live in the text a person typed,
    which is stored as typed and never rewritten by this function). Raises ValueError for a value that cannot be written (a lone surrogate, nan) and for something that is
    not a normalised definition."""
    try:
        return _emit(definition)
    except (KeyError, TypeError, AttributeError):
        raise ValueError("This is not a questionnaire that GazeWake can write.") from None


def _emit(definition: dict) -> str:
    lines = [f"id = {toml_string(definition['id'])}", f"title = {toml_string(definition['title'])}"]
    if definition.get("intro"):
        lines.append(f"intro = {toml_string(definition['intro'])}")
    lines.append(f"format = {int(definition.get('format', SURVEY_FORMAT))}")
    for q in definition["questions"]:
        lines += ["", "[[question]]", f"id = {toml_string(q['id'])}", f"text = {toml_string(q['text'])}", f"type = {toml_string(q['type'])}", f"when = {toml_string(q['when'])}"]
        if q.get("required"):
            lines.append("required = true")
        if q.get("help"):
            lines.append(f"help = {toml_string(q['help'])}")
        kind = q["type"]
        if kind == "scale":
            lines += [f"min = {_toml_number(q['min'])}", f"max = {_toml_number(q['max'])}"]
            for key in ("min_label", "max_label"):
                if q.get(key):
                    lines.append(f"{key} = {toml_string(q[key])}")
        elif kind in ("choice", "multi"):
            if kind == "choice" and q.get("ordered"):
                lines.append("ordered = true")
            lines += ["choices = ["] + [f"  {toml_string(c)}," for c in q["choices"]] + ["]"]
        elif kind == "number":
            if q.get("unit"):
                lines.append(f"unit = {toml_string(q['unit'])}")
            for key in ("low", "high"):
                if q.get(key) is not None:
                    lines.append(f"{key} = {_toml_number(q[key])}")
        elif kind == "text" and q.get("max_chars", DEFAULT_TEXT_CHARS) != DEFAULT_TEXT_CHARS:
            lines.append(f"max_chars = {_toml_number(q['max_chars'])}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def guard_text(text: str) -> str:
    """The spreadsheet-formula guard for TEXT cells: one apostrophe in front of a text that starts with = + - @ tab or carriage return, and also in front of a text
    that starts with apostrophes and then one of those (so that a text that already begins with an apostrophe cannot be mistaken for a guarded one). A bijection
    on all text: unguard_text(guard_text(t)) == t for every t. Numbers are never passed through here (a -3 vote stays -3)."""
    return "'" + text if text.lstrip("'")[:1] in FORMULA_START else text


def unguard_text(cell: str) -> str:
    """The inverse of guard_text: removes ONE leading apostrophe when what follows the apostrophes is a formula character (= + - @ tab CR); any other text,
    even one that starts with an apostrophe ("'tis"), is returned as it is. The import must use exactly this rule."""
    return cell[1:] if cell[:1] == "'" and cell[1:].lstrip("'")[:1] in FORMULA_START else cell


def _plain_number(v, decimal: str = ".") -> str:
    """A number answer as text: whole numbers without a point, others with the digits of repr() and never in exponent form; `decimal` is the decimal sign."""
    if type(v) is int:
        text = str(v)
    elif v == math.floor(v) and abs(v) < 1e15:
        text = str(int(v))
    else:
        text = repr(float(v))
        if "e" in text or "E" in text:
            text = format(Decimal(text), "f")
    return text.replace(".", decimal) if decimal != "." else text


def _video_seconds(ms: float, decimal: str = ".") -> str:
    """Seconds on the video clock with three decimals, the milliseconds CUT OFF (floor): 167.5197 ms is 0.167."""
    whole = math.floor(ms)
    seconds, rest = divmod(abs(whole), 1000)
    return f"{'-' if whole < 0 else ''}{seconds}{decimal}{rest:03d}"


def _loose_text(v, decimal: str) -> str:
    """Best-effort text of a value that does not fit its question (or whose question is gone): kept in the file so nothing is lost."""
    try:
        if type(v) is bool:
            return "yes" if v else "no"
        if _is_finite_number(v):
            return _plain_number(v, decimal)
        if type(v) is str:
            return guard_text(v)
        if type(v) is list and all(type(x) is str for x in v):
            return guard_text("; ".join(v))
    except Exception:
        pass
    return ""


def _answer_cells(q: dict, value, decimal: str) -> tuple[str, str]:
    """(answer cell, code cell) of a checked value."""
    kind = q["type"]
    if kind in ("scale", "number"):
        return _plain_number(value, decimal), ""
    if kind == "choice":
        return guard_text(value), (str(q["choices"].index(value) + 1) if q.get("ordered") else "")
    if kind == "multi":
        return guard_text("; ".join(value)), ""
    if kind == "yesno":
        return ("yes" if value else "no"), ("1" if value else "0")
    return guard_text(value), ""


def _by_id(definition: dict) -> dict:
    return {q["id"]: q for q in definition["questions"]}


def _check_style(style: str) -> dict:
    if style not in STYLE_INFO:
        raise ValueError("The style must be csv or excel_de.")
    return STYLE_INFO[style]


def answers_csv(definition: dict, answers, *, t0_ns: int, tz: str = "UTC", style: str = "csv", include_text: bool = False) -> bytes:
    """The answers of ONE questionnaire for one recording as a long CSV (UTF-8 with a byte-order mark, CRLF; style "csv": comma and decimal point, "excel_de":
    semicolon and decimal comma). One row per stored answer, columns ANSWERS_HEADER:
        survey (the questionnaire id), question_id, question (its text now; empty when the question is gone), asked ("after" | "at"), type,
        start_video_s (seconds on the video clock, the milliseconds cut off: 167.5197 ms -> 0.167; empty for "after"), time_local (ISO 8601 with the UTC offset in `tz`,
        from t0_ns + t_ms), answer (a number as a plain number, never guarded; yes / no; a label or a text, guarded against spreadsheet formulas), answer_code
        (1-based position of an ordered choice; 1 / 0 for yes / no), skipped (1 / 0), source (viewer | import), status (ok | not_in_questionnaire | no_longer_fits).
    Rows are ordered by the questions of the questionnaire, then by time, then in the order given; answers of a question that is gone come last. Free text is LEFT
    OUT unless include_text is true (the rows of text questions, and any row whose value is text but does not fit its question, or whose question is gone: they may hold names). This is also the restore format of the
    import. `answers` is the list of stored records {q, t_ms, v, skipped?, src?}; records that are not objects are ignored."""
    info = _check_style(style)
    delimiter, decimal = info["delimiter"], info["decimal"]
    timeutil.validate_tz(tz)                         # an unknown zone is an error here (TimeZoneError, a ValueError), not a column of empty cells
    questions = _by_id(definition)
    order = {q["id"]: i for i, q in enumerate(definition["questions"])}
    rows = []
    for index, r in enumerate(answers or []):
        if type(r) is not dict:
            continue
        qid = r.get("q") if type(r.get("q")) is str else ""
        q = questions.get(qid)
        status, value = _fit(q, r)
        if not include_text and (q is not None and q["type"] == "text" or status != STATUS_OK and type(r.get("v")) is str):
            continue                                       # free text, or a text of unknown nature (the question changed or is gone): it may hold a name
        t = r.get("t_ms")
        timed = _t_ms_ok(t)
        key = (order.get(qid, len(order)), "" if q is not None else qid[:80], t if timed else -1.0, index)
        rows.append((key, r, q, status, value, t if timed else None))
    rows.sort(key=lambda x: x[0])
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow(ANSWERS_HEADER)
    for _, r, q, status, value, t in rows:
        skipped = r.get("skipped") is True
        if q is not None and status == STATUS_OK and not skipped:
            answer, code = _answer_cells(q, value, decimal)
        elif status == STATUS_OK:
            answer = code = ""
        else:
            answer, code = _loose_text(r.get("v"), decimal), ""
        try:
            local = "" if t is None else timeutil.local_text(t0_ns + round(t * 1e6), tz)
        except (OverflowError, ValueError):
            local = ""
        writer.writerow([definition["id"], guard_text(r["q"][:80] if type(r.get("q")) is str else ""), guard_text(q["text"]) if q else "", q["when"] if q else "", q["type"] if q else "",
                         "" if t is None else _video_seconds(t, decimal), local, answer, code, "1" if skipped else "0",
                         r.get("src") if r.get("src") in ("viewer", "import") else "viewer", status])
    return (BOM + out.getvalue()).encode("utf-8")


# ---------------------------------------------------------------------------------------------------------------------------------
# the per-minute table with the answers joined to it
# ---------------------------------------------------------------------------------------------------------------------------------
def _included(definition: dict, include_text: bool) -> list:
    return [q for q in definition["questions"] if include_text or q["type"] != "text"]


def appended_columns(definition: dict, include_text: bool = False) -> list:
    """The names of the columns join_table appends for one questionnaire, in order: for every question (free-text questions only when include_text)
    `survey_<id>_<question>`, then `survey_<id>_<question>_code` for an ordered choice and for a yes / no question; then `survey_<id>_answers_in_minute` when
    there is an "at" question and `survey_<id>_after_repeated` when there is an "after" question. They come from the definition, not from the data: the
    header is the same for every recording."""
    sid, cols = definition["id"], []
    qs = _included(definition, include_text)
    for q in qs:
        cols.append(f"survey_{sid}_{q['id']}")
        if q["type"] == "yesno" or q["type"] == "choice" and q.get("ordered"):
            cols.append(f"survey_{sid}_{q['id']}{CODE_SUFFIX}")
    if any(q["when"] == "at" for q in qs):
        cols.append(f"survey_{sid}_answers_in_minute")
    if any(q["when"] == "after" for q in qs):
        cols.append(f"survey_{sid}_after_repeated")
    return cols


def _read_table(table) -> tuple[list, list]:
    plain = "The table is not in the form that GazeWake writes."
    if not isinstance(table, (bytes, bytearray)):
        raise ValueError(plain)
    try:
        text = bytes(table).decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(plain) from None
    if not text.startswith(BOM):
        raise ValueError(plain)
    try:
        rows = list(csv.reader(io.StringIO(text[1:], newline="")))
    except csv.Error:
        raise ValueError(plain) from None
    if not rows or not rows[0] or rows[0][0] != "time_utc" or len(rows) > MAX_TABLE_ROWS + 1 or any(len(r) != len(rows[0]) for r in rows):
        raise ValueError(plain)
    return rows[0], rows[1:]


def _write_rows(rows) -> bytes:
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return (BOM + out.getvalue()).encode("utf-8")


def _cell_number(v) -> str:
    return _plain_number(v)


def _last(items):
    """The answer that counts when several fall in one minute: the latest time; at the same time the one that comes later in the list."""
    return max(items, key=lambda x: (x[0], x[1]))


def join_table(table: bytes, surveys, *, t0_ns: int, duration_ms: float, walk=None, repeat: bool = True, include_text: bool = False) -> dict:
    """The per-minute table (the bytes of Session.table_csv) with the columns of one or more questionnaires appended on the right. Everything that was in the table is
    kept exactly: dropping the appended columns gives the same bytes again (a ValueError is raised if `table` is not in the form table_csv writes).
      table        bytes of Session.table_csv(...)                       surveys   a list of (definition, answers) pairs (normalised definition; stored records)
      t0_ns        the recording's start (Session.neon.start_ns)          duration_ms   the recording's length (Session.neon.duration_ns / 1e6)
      walk         None or (start_ms, end_ms) on the recording clock: pass Session.effective_walk() (the table uses SHIFTED times)
      repeat       True: the answers for "after the walk" are written on EVERY row that overlaps the recording or the walk; False: on the first such row only
      include_text True: the free-text questions get a column too (default: they are left out)
    Returns {"data": bytes, "columns": [appended names], "outside": n, "rows": n}; `outside` counts the "at" answers that fall in no row of the table (an answer
    exactly at the end of the recording on a minute boundary, say).
    RULES (fixed here, tested by hand-computed cases)
      * A row is the half-open minute [m, m + 60 s) on the time_utc of the row, measured from t0_ns: row 0 usually starts BEFORE t0. An answer at t_ms belongs to the
        row with m <= t0_ns + round(t_ms * 1e6) < m + 60 s, so an answer exactly on a minute boundary goes to the NEXT row. All in whole nanoseconds.
      * "at" answers: for a scale or number question the MEAN of the minute's answers (a minute with -3 and 2 shows -0.5); for every other type the LAST by time (the
        later one in the list at the same time). A skipped answer, an answer that no longer fits its question and an answer of a gone question count for nothing.
      * `survey_<id>_answers_in_minute`: the number of answers behind the "at" columns in that minute (every included "at" question, skipped ones not counted): 0 on a
        row that overlaps the recording, empty on the other rows (a database minute outside the recording) unless an answer lies in it.
      * "after" answers: one value per question (the last in the list). With repeat it is written on every row that overlaps the recording [0, duration) or the walk
        [start, end) - half-open, so a minute that ends exactly when the recording starts is outside - and never on other rows; without repeat on the first such row only.
        `survey_<id>_after_repeated` is 1 on a row where the after-walk values repeat those of an earlier row, 0 on the first row that carries them, empty elsewhere: the
        value is the person's one answer, not a measurement of that minute.
      * Numbers are written as numbers (a -3 stays -3, never '-3); labels and text are guarded against spreadsheet formulas (guard_text); yes / no as yes / no with the code 1 / 0."""
    header, body = _read_table(table)
    if _write_rows([header] + body) != bytes(table):
        raise ValueError("The table is not in the form that GazeWake writes.")
    times = []
    for r in body:
        try:
            times.append(timeutil.iso_to_ns(r[0], assume_utc=True))
        except ValueError:
            raise ValueError("The table has a time that cannot be read.") from None
    order = sorted(range(len(body)), key=lambda i: times[i])
    sorted_times = [times[i] for i in order]
    if type(t0_ns) is not int or not _is_finite_number(duration_ms) or duration_ms < 0:
        raise ValueError("The start and the length of the recording are needed.")
    rec_lo, rec_hi = t0_ns, t0_ns + round(float(duration_ms) * 1e6)
    spans = [(rec_lo, rec_hi)]
    try:
        spans.append((t0_ns + round(float(walk[0]) * 1e6), t0_ns + round(float(walk[1]) * 1e6)))
    except (TypeError, ValueError, OverflowError, IndexError):
        pass                                          # no walk, or one that cannot be used (nan ...): the recording alone decides

    def overlaps(m: int, lo: int, hi: int) -> bool:
        return (m < hi and m + MINUTE_NS > lo) if hi > lo else (m <= lo < m + MINUTE_NS)

    on_span = [any(overlaps(m, lo, hi) for lo, hi in spans) for m in times]
    in_recording = [overlaps(m, rec_lo, rec_hi) for m in times]
    first_carrier = next((i for i in range(len(body)) if on_span[i]), None)
    new_header: list = []
    new_cells: list = [[] for _ in body]
    outside = 0
    seen_sids: set = set()
    for definition, answers in surveys:
        sid = definition["id"]
        if sid in seen_sids:
            raise ValueError("The same questionnaire was given twice.")
        seen_sids.add(sid)
        qs = _included(definition, include_text)
        qs_ids = {q["id"] for q in qs}
        names = appended_columns(definition, include_text)
        new_header += names
        questions = _by_id(definition)
        at_hits: dict = {}                                   # (row index, question id) -> [(t_ms, list position, value)]
        after_value: dict = {}
        for index, rec in enumerate(answers or []):
            if type(rec) is not dict or type(rec.get("q")) is not str:
                continue
            q = questions.get(rec["q"])
            if q is None or q["id"] not in qs_ids:
                continue
            status, value = _fit(q, rec)
            if status != STATUS_OK or rec.get("skipped") is True:
                continue
            if q["when"] == "after":
                after_value[q["id"]] = value                 # the last in the list wins
                continue
            ns = t0_ns + round(rec["t_ms"] * 1e6)
            j = bisect.bisect_right(sorted_times, ns) - 1
            if j < 0 or ns >= sorted_times[j] + MINUTE_NS:
                outside += 1
                continue
            at_hits.setdefault((order[j], q["id"]), []).append((rec["t_ms"], index, value))
        has_at = any(q["when"] == "at" for q in qs)
        has_after = any(q["when"] == "after" for q in qs)
        after_cells = {q["id"]: _answer_cells(q, after_value[q["id"]], ".") for q in qs if q["when"] == "after" and q["id"] in after_value}       # worked out once, not per row
        for i in range(len(body)):
            cells = []
            count = 0
            for q in qs:
                value_cell = code_cell = ""
                has_code = q["type"] == "yesno" or q["type"] == "choice" and q.get("ordered")
                if q["when"] == "at":
                    hits = at_hits.get((i, q["id"]))
                    if hits:
                        count += len(hits)
                        if q["type"] in ("scale", "number"):
                            value_cell = _cell_number(math.fsum(h[2] for h in hits) / len(hits))
                        else:
                            value_cell, code_cell = _answer_cells(q, _last(hits)[2], ".")
                elif q["id"] in after_cells and on_span[i] and (repeat or i == first_carrier):
                    value_cell, code_cell = after_cells[q["id"]]
                cells.append(value_cell)
                if has_code:
                    cells.append(code_cell)
            if has_at:
                cells.append(str(count) if in_recording[i] or count else "")
            if has_after:
                carries = bool(after_value) and on_span[i] and (repeat or i == first_carrier)
                cells.append("" if not carries else ("0" if i == first_carrier else "1"))
            new_cells[i] += cells
    if len(set(header + new_header)) != len(header + new_header):
        raise ValueError("A column name would appear twice in the table.")
    data = _write_rows([header + new_header] + [r + c for r, c in zip(body, new_cells)])
    return {"data": data, "columns": new_header, "outside": outside, "rows": len(body)}
