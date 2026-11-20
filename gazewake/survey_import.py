"""Answers from a table (CSV) into a questionnaire: the pure half of the Survey import (docs/FEATURES_SPEC.md, phase 5, stage 2).

Nothing here opens a file, a folder or the network, writes to disk or logs a line: the functions take the uploaded bytes (or text), the questionnaire as plain
dictionaries and a few facts about the recording, and return plain JSON-like values. The server (api_survey.py) decides what to do with them. The import
is STATELESS: the page sends the same file again for the preview and for the commit.

THE PUBLIC FUNCTIONS (details in each docstring)
    decode_upload(data)          -> Decoded(text, encoding)       bytes or text of the file; UTF-8 (with or without BOM), else Windows-1252, else a plain refusal
    read_table(text)             -> Table                        the cells, the delimiter, row numbers as a spreadsheet shows them (header = row 1)
    suggest_mapping(header, definition) -> dict                   a guess at the mapping, from the titles of the columns (numbers only come out)
    participant_matcher(parts)   -> function(cell) -> True | False | None     for library.study_parts(...)
    parse_clock_ns(cell, offset_at) -> int                       one time cell (the importer's OWN time parser; never repeats the cell)
    preview(file, definition, mapping=None, **facts) -> dict     what would be imported; errors by row and column NUMBER only
    commit(file, definition, mapping, **facts) -> dict           the same inputs; store-ready operations {set, remove, batch, counts, ...}
    batch_id_for(text, survey_id) -> str                         the identity of one import file (the same file always has the same batch)

NEVER A CELL. Every message names row and column NUMBERS and nothing from the file: no cell, no participant, no title. The one exception, on purpose, is
`preview()["columns"][i]["name"]`: the title of a column as the file wrote it (control characters removed, 60 characters at most), because the person has to
recognise the columns to choose the mapping. The first row of a file is taken for its titles; when it holds a time, a date or a number on its own (a file without
titles) the names are "Column 1", "Column 2" ... instead, so that a time or a code of the first row is not sent back. A first row of names only is still echoed (a known, accepted exception).
The other exception is the answers of the rows that are ready to be stored (`preview()["rows"][i]["answers"]`, the records of `commit()`). The cell of the participant column is used for the match and then dropped: it is never returned and never stored. The module never logs, and
every unexpected exception is replaced by one plain ImportRefused("import_failed") without its text (a ValueError of int() or float() quotes the cell).

THE QUESTIONNAIRE (`definition`: the normalised dict of survey.parse_definition(text)["definition"], or any plain dict with these keys; no others are read)
    {"id": "heat", "questions": [{"id": "comfort", "type": "scale", "when": "at", "min": -3, "max": 3},
                                  {"id": "place", "type": "choice", "when": "after", "choices": ["indoors", "-3 cold"]},
                                  {"id": "tags", "type": "multi", "when": "after", "choices": [...]},      # several labels in one cell, joined by ';'
                                  {"id": "temp", "type": "number", "when": "at", "low": 0, "high": 50},   # low and high may be missing or None
                                  {"id": "rested", "type": "yesno", "when": "after"},
                                  {"id": "note", "type": "text", "when": "after", "max_chars": 500}]}     # max_chars may be missing (then MAX_TEXT_CHARS)
`when` is "at" (a moment on the timeline; the answer needs a time) or "after" (once per recording). A type other than the six is refused (bad_definition).

THE MAPPING (`mapping`, a dict from the page; every column is a NUMBER, 1 = the first column; unknown keys are refused)
    {"layout": "wide",                       # "wide": one row per submission, one column per question
     "columns": {"comfort": 3, "place": 4},  # question id -> column
     "time_column": 2, "time_format": "auto",# "auto" (ISO 2027-07-20 14:30[:05][Z|+02:00] and 20.07.2027 14:30), "unix_s", "unix_ms" or "video_s"
     "participant_column": 1,                # None: every row is for this recording
     "decimal": "auto"}                      # "auto" (found from the cells), "point" or "comma": how the numbers of the file are written
    {"layout": "long", "survey_column": 1, "question_column": 2, "answer_column": 8, "skipped_column": 10,   # GazeWake's own answers file (survey.answers_csv)
     "time_column": 6, "time_format": "video_s", "participant_column": None, "decimal": "comma"}
A wide row gets its time (if one of its answers is asked "at" a moment) from time_column. A long row is one answer. `preview(...)["suggested"]` is a mapping guessed
from the titles of the columns (for the long layout with a delimiter that is not a comma it already says decimal "comma": see NUMBERS).

THE FACTS (keyword arguments of preview and commit)
    start_ns     the start of the recording in nanoseconds since 1970, UTC (Session.neon.start_ns); None: only "video_s" times can be placed
    duration_ms  the length of the recording; an answer "at" a moment must lie in [0, duration_ms] after the shift
    tz           the time zone of a time that has no zone of its own (the session's); offset_at(utc_ns) -> seconds replaces it (tests; the oracle of a zone)
    offset_min   a shift of the file's clock times in whole minutes (a whole hour is 60), added AFTER the clock time is made exact; at most MAX_OFFSET_MIN
    participant_match   function(cell) -> True | False | None  (None, an exception or anything else: unknown); see participant_matcher
    existing     the answers already saved for this questionnaire (dicts with at least "id"; "q", "t_ms", "v", "skipped" and "batch" when they have them)
    rows         the row numbers the person chose (None: every ready row of this recording)
    replace_batch  batch ids of earlier imports to replace; overwrite  True: a new value for a question asked once after the walk replaces the old one

NUMBERS. ASCII digits only, a point or a decimal comma (never 1_000, never NaN or infinity, never a cell longer than MAX_NUMBER_CELL). The mark is found per column: a
comma counts as the decimal mark only where the delimiter is not a comma; a column in which every cell with a comma looks like 1,234 is REFUSED (number_ambiguous_comma:
1.234 or 1234?), one cell like 12,5 settles it; a column that uses both marks is refused (number_marks_mixed). `decimal` "point" or "comma" in the mapping is the person's
own declaration and settles it (GazeWake's own file has the video time with three decimals: "12,345" is 12.345 s, so its suggestion declares "comma" when the delimiter
is a semicolon or a tab).

TIMES. A time that has its own zone (Z or +02:00) is exact. A time without one is a clock time in `tz`: one that happens twice (the night the clocks go back)
or never (the night they go forward) is REFUSED, never guessed. The offset is added after that, and the stored answer keeps the time as the file wrote it:
`t_file_ms` (the pre-offset time, milliseconds from the start of the recording, three decimals) next to `t_ms` (after the shift, a whole millisecond: a video time is
cut down like the exported file, survey.snap_t_ms; a clock time is rounded UP, so that a time exactly on a minute is never stored a fraction of a millisecond before it
and joins the later minute of the table). Times are only as good as the clock of the device that wrote them. A shift is refused for "video_s" (a time counted from the start
of the video has no clock to correct). The range is checked after the shift.

THE RECORDS (`commit()["set"]`, the "set" items of the answers PUT; the store gives each one its id)
    {"q": "comfort", "t_ms": 12345.0 | None, "v": 2 | "text" | ["a", "b"] | 12.5 | True | None, "skipped": True (only then; v is None), "src": "import",
     "batch": "i0123abc", "t_file_ms": 12345.0 | None}
`v` is the label for a choice, the list of labels in the order of the question's choices for a multi, an int for a scale (a whole number in [min, max]; 5.0 is accepted,
5.5 is not), an int or a float for a number (an int when whole), a bool for yesno (yes / no / true / false / 1 / 0 / ja / nein), the text for a text (a line break is the
only control character allowed). The spreadsheet guard is taken off a label or a text with exactly the rule of survey.unguard_text (ONE leading apostrophe, when what
follows the apostrophes is = + - @ tab or CR); a test compares the two on a corpus. The record has the keys that survey.check_answer_record reads (q, t_ms, v, skipped)
plus src, batch and t_file_ms, which a store has to keep for an import.

THE BATCH. Every record of one file carries the same `batch`, a short id made from the file's text and the questionnaire's id, NOT from the offset: the same
file imported again has the same batch. Importing a batch that is already in `existing` is refused (import_exists) unless it is named in `replace_batch`; then the
answers of that batch are in `remove` and the new ones in `set`, so counts and per-minute means cannot double. Other batches (a corrected file) are replaced
only when named. Answers that are already there are not added twice (duplicates are counted).

LIMITS. MAX_BYTES, MAX_ROWS, MAX_COLUMNS, MAX_ANSWERS_PER_RECORDING (see below); the csv module's own limit of 131072 characters per cell applies (a longer cell is
reported as an unreadable row). Python's csv.Error is caught and becomes a plain message with a row number.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import math
import re
import unicodedata
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any, Callable, NamedTuple

from . import timeutil

__all__ = ["ImportRefused", "CellProblem", "Decoded", "Table", "decode_upload", "read_table", "suggest_mapping", "participant_matcher", "parse_clock_ns",
           "preview", "commit", "batch_id_for", "guard", "unguard", "MESSAGES", "SKIP_TEXT", "MAX_BYTES", "MAX_ROWS", "MAX_COLUMNS", "MAX_OFFSET_MIN",
           "MAX_ANSWERS_PER_RECORDING", "MAX_TEXT_CHARS", "MAX_LISTED_ROWS", "MAX_ERRORS", "MAX_NAME", "TYPES", "TIME_FORMATS", "DECIMALS"]

# ------------------------------------------------------------------------------------------------ limits and names
MAX_BYTES = 1_000_000                   # the server refuses a request body above this; the page measures the JSON before it sends
MAX_ROWS = 5000                         # rows with data
MAX_COLUMNS = 200
MAX_OFFSET_MIN = 1440                   # the shift of clock times: a day, in minutes (a wrong time zone is a few hours; more is a different problem)
MAX_ANSWERS_PER_RECORDING = 3000        # the store's limit; an import that would pass it is refused
MAX_TEXT_CHARS = 2000                   # a text answer
MAX_TIME_CELL = 48                      # characters of a time cell
MAX_NUMBER_CELL = 40
MAX_LISTED_ROWS = 500                   # rows named one by one in a preview (the counts cover all of them)
MAX_ERRORS = 100                        # errors named one by one (the total is given)
MAX_CONFLICTS = 50
MAX_NAME = 60                           # characters of a column title that are returned
TYPES = ("scale", "choice", "multi", "number", "text", "yesno")
TIME_FORMATS = ("auto", "unix_s", "unix_ms", "video_s")
DECIMALS = ("auto", "point", "comma")
LAYOUTS = ("wide", "long")
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")        # the characters a spreadsheet may take for the start of a formula (tidy.FORMULA_START)
MISSING = frozenset({"", "na", "n/a", "nan", "null", "none", "-", "--"})
YEAR_MIN, YEAR_MAX = 1970, 2100
NUMBER_LIMIT = Decimal(10) ** 9

NS = 1_000_000_000
MINUTE_NS = 60 * NS
DAY_NS = 86_400 * NS
_EPOCH_ORDINAL = dt.date(1970, 1, 1).toordinal()

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?", re.ASCII)
_COMMA_NUMBER = re.compile(r"[+-]?[0-9]+,[0-9]+", re.ASCII)
_AMBIGUOUS_COMMA = re.compile(r"[+-]?[1-9][0-9]{0,2},[0-9]{3}", re.ASCII)          # 1,234  12,345: a decimal comma or a thousands comma? (signals.py's rule)
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ISO = re.compile(r"(?P<y>[0-9]{4})(?P<sep>[-/])(?P<mo>[0-9]{2})(?P=sep)(?P<d>[0-9]{2})[Tt ](?P<h>[0-9]{1,2}):(?P<mi>[0-9]{2})(?::(?P<s>[0-9]{2})(?:[.,](?P<f>[0-9]{1,9}))?)?"
                  r"(?P<z>[Zz]|[+-][0-9]{2}(?::?[0-9]{2})?)?", re.ASCII)
_DMY = re.compile(r"(?P<d>[0-9]{1,2})\.(?P<mo>[0-9]{1,2})\.(?P<y>[0-9]{4}),?\s+(?P<h>[0-9]{1,2}):(?P<mi>[0-9]{2})(?::(?P<s>[0-9]{2})(?:[.,](?P<f>[0-9]{1,9}))?)?"
                  r"(?P<z>[Zz]|[+-][0-9]{2}(?::?[0-9]{2})?)?", re.ASCII)
_TIME_ONLY = re.compile(r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:[.,][0-9]+)?)?", re.ASCII)
_TWO_DIGIT_YEAR = re.compile(r"[0-9]{1,2}[./-][0-9]{1,2}[./-][0-9]{2}(?![0-9]).*", re.ASCII | re.DOTALL)      # 03.04.05  3-4-05  03/04/05 [12:00]
_SLASH_DATE = re.compile(r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}(?![0-9]).*", re.ASCII | re.DOTALL)                   # 04/05/2027: April 5 or May 4?
_BARE_NUMBER = re.compile(r"[+-]?[0-9]+(?:[.,][0-9]+)?", re.ASCII)
_DATA_LIKE = re.compile(r"[0-9][0-9 .,:/+\-TtZz]*|[Pp]\s*[-_#]?\s*[0-9]{1,4}", re.ASCII)      # a cell that is only a number, a date, a time or a participant code: data, not a title
_PARTICIPANT = re.compile(r"\s*(?:[Pp]\s*[-_#]?\s*)?0*([0-9]{1,4})\s*", re.ASCII)


# ------------------------------------------------------------------------------------------------ messages (plain; they hold numbers, never a cell)
FILE_MESSAGES = {
    "file_empty": "The file is empty.",
    "file_too_big": "The file is larger than {kb} KB. Split it into smaller files, for example one file per day, and import them one after the other.",
    "file_binary": "This is not a text file. If it is an Excel workbook, use 'Save as' in Excel and choose 'CSV UTF-8'.",
    "file_utf16": "The file is saved as UTF-16 ('Unicode text'). Save it again as 'CSV UTF-8' and try again.",
    "file_encoding": "The file is neither UTF-8 text nor Windows-1252 text. Save it again as 'CSV UTF-8' and try again.",
    "too_many_rows": "The file has more than {max} rows. Split it into smaller files and import them one after the other.",
    "too_many_columns": "The file has more than {max} columns. Remove the columns you do not need and try again.",
    "no_rows": "The file has a header row but no rows with answers.",
    "bad_definition": "The questionnaire cannot be used for an import.",
    "bad_mapping": "The choice of columns cannot be used. Choose each column only once, and only columns that are in the file.",
    "no_columns_chosen": "Choose at least one column that holds answers.",
    "time_column_needed": "Some of the chosen questions are asked at a moment on the timeline. Choose the column that holds the time.",
    "offset_out_of_range": "The time shift must be a whole number of minutes between -{max} and {max}.",
    "offset_not_for_video_time": "A time shift is for clock times. Times counted from the start of the video are used as they are.",
    "recording_unknown": "The start or the length of the recording is not known, so times cannot be placed on it.",
    "time_zone_unavailable": "GazeWake cannot read the time-zone rules of this PC. Use times with a UTC offset (like +02:00) or times counted from the start of the video.",
    "nothing_to_import": "There is nothing new to import: no row is chosen, or the answers of the chosen rows are in the recording already.",
    "import_exists": "This file was already imported into this recording. To import it again, replace the earlier import.",
    "batch_unknown": "This recording has no earlier import with that number.",
    "too_many_answers": "The import would bring the recording to more than {max} answers.",
    "import_failed": "The file could not be imported. Check that it is a CSV file with a header row and try again.",
}
CELL_MESSAGES = {                       # complete the sentence "Row 7, column 3: ..."
    "csv_unreadable": "this part of the file cannot be read as a table. A quote may be missing, or a cell may be far too long.",
    "row_too_wide": "the row has more cells than the header row. A text that holds the separator needs quotes.",
    "row_not_importable": "the row cannot be imported. Choose only rows that the preview shows as ready.",
    "after_twice": "the row gives a different answer to a question that is asked once after the walk; an earlier row gave one already. Choose only one of the rows.",
    "after_exists": "the question is asked once after the walk and the recording has an answer to it already.",
    "time_column_missing": "the answer is asked at a moment on the timeline, but no column with the time is chosen.",
    "time_empty": "the time is empty.",
    "time_unreadable": "the time is not a date and time like 2027-07-20 14:30 or 20.07.2027 14:30.",
    "time_ambiguous": "the date could be read in more than one way. Write it as 2027-07-20 or as 20.07.2027, with four digits for the year.",
    "time_needs_unit": "a plain number needs to be told what it counts. Choose seconds since 1970, milliseconds since 1970 or seconds from the start of the video.",
    "time_needs_date": "the time has no date.",
    "time_invalid": "the date or the time of day does not exist.",
    "time_out_of_range": "the time is outside the years 1970 to 2100.",
    "time_offset_unusable": "the UTC offset that is part of the time cannot be used.",
    "time_dst_gap": "this clock time does not exist in the time zone: the clocks jump forward then. Use times with a UTC offset (like +02:00).",
    "time_dst_repeated": "this clock time happens twice on the night the clocks go back, so it is not clear which one is meant. Use times with a UTC offset (like +02:00).",
    "value_not_number": "the cell is not a number.",
    "value_not_whole": "the cell is not a whole number.",
    "value_out_of_range": "the number is outside the range that the question allows.",
    "number_ambiguous_comma": "numbers like 1,234 in this column could mean 1.234 or 1234. Write them with a point as the decimal mark and without a thousands comma.",
    "number_marks_mixed": "this column writes some numbers with a point and some with a comma.",
    "value_unknown_choice": "the cell is not one of the choices of the question.",
    "value_choice_twice": "the same choice is given twice.",
    "value_too_long": "the text is longer than the question allows ({max} characters).",
    "value_control_chars": "the text holds characters that cannot be stored.",
    "value_flag_unreadable": "the cell is not a yes or a no.",
    "value_not_yesno": "the cell is not a yes or a no.",
}
MESSAGES = {**FILE_MESSAGES, **CELL_MESSAGES}
SKIP_TEXT = {
    "not_this_participant": "The row belongs to another participant.",
    "outside_recording": "The time of the row is outside the recording.",
    "no_answers": "The row has no answer in the chosen columns.",
    "other_survey": "The row belongs to another questionnaire.",
    "question_not_in_questionnaire": "The question of the row is not in the questionnaire.",
}


class ImportRefused(Exception):
    """The whole import is refused. `.code` is a key of MESSAGES; `.row` and `.column` are numbers or None; str() is the plain sentence (numbers only). The server
    answers 400 {error: str(e), code: e.code}."""

    def __init__(self, code: str, row: int | None = None, column: int | None = None, **numbers: int):
        self.code, self.row, self.column = code, row, column
        self.message = _say(code, row, column, **numbers)
        super().__init__(self.message)


class CellProblem(Exception):
    """One cell cannot be used. Only the code is kept: the cell is never put into the exception."""

    def __init__(self, code: str, **numbers: int):
        self.code, self.numbers = code, numbers
        super().__init__(code)


def _say(code: str, row: int | None = None, column: int | None = None, **numbers: int) -> str:
    """The sentence of a code, filled with numbers. Only integers can be put in: a cell cannot get into a message through here."""
    nums = {"kb": MAX_BYTES // 1000, "max": MAX_ROWS}
    nums.update({k: v for k, v in numbers.items() if type(v) is int})
    if code in FILE_MESSAGES:
        text = FILE_MESSAGES[code].format(**nums) if "{" in FILE_MESSAGES[code] else FILE_MESSAGES[code]
        if row is not None:
            return f"Row {row}: " + text[0].lower() + text[1:]
        return text
    template = CELL_MESSAGES.get(code, "the cell cannot be used.")
    text = template.format(**nums) if "{" in template else template
    where = (f"Row {row}, column {column}" if row is not None and column is not None else f"Row {row}" if row is not None
             else f"Column {column}" if column is not None else "")
    return f"{where}: {text}" if where else text[0].upper() + text[1:]


def guard(text: str) -> str:
    """What the exporter writes for a text (the same rule as survey.guard_text, a bijection on all text): one apostrophe in front of a text that starts like a
    formula, and also in front of a text that starts with apostrophes and then like a formula. Here for the tests; the import itself only needs unguard()."""
    return "'" + text if text.lstrip("'")[:1] in FORMULA_START else text


def unguard(text: str) -> str:
    """The inverse (the same rule as survey.unguard_text): ONE leading apostrophe is taken off when what follows the apostrophes is = + - @ tab or CR. Any other
    text, even one that starts with an apostrophe ("'tis"), stays as it is."""
    return text[1:] if text[:1] == "'" and text[1:].lstrip("'")[:1] in FORMULA_START else text


# ------------------------------------------------------------------------------------------------ decoding the upload
class Decoded(NamedTuple):
    text: str                           # without the byte-order mark
    encoding: str                       # "utf-8", "windows-1252" or "text" (the page had decoded it already)


def decode_upload(data: bytes | str) -> Decoded:
    """The text of an uploaded file. Bytes: UTF-8 with or without a BOM, else Windows-1252 (what Excel writes in Vienna); anything else is refused with a plain
    sentence (UTF-16, a binary file, an undefined Windows-1252 byte, an empty file, more than MAX_BYTES). Text (the page decoded the file): only the checks."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        if len(raw) > MAX_BYTES:
            raise ImportRefused("file_too_big")
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):                      # UTF-16 (and UTF-32 LE, which starts the same way)
            raise ImportRefused("file_utf16")
        if b"\x00" in raw:
            raise ImportRefused("file_binary")
        text = None
        for codec, name in (("utf-8-sig", "utf-8"), ("cp1252", "windows-1252")):
            try:
                text, encoding = raw.decode(codec), name
                break
            except UnicodeDecodeError:
                continue
        if text is None:                                                # (raised here, outside the handlers: the error that quotes the bytes is not kept as its context)
            raise ImportRefused("file_encoding")
    elif isinstance(data, str):
        if len(data.encode("utf-8", "surrogatepass")) > MAX_BYTES:
            raise ImportRefused("file_too_big")
        if "\x00" in data:
            raise ImportRefused("file_binary")
        text, encoding = data[1:] if data[:1] == "\ufeff" else data, "text"
    else:
        raise ImportRefused("import_failed")
    text = text.rstrip("\x1a")                                          # the end-of-file mark of old DOS programs
    if not text.strip():
        raise ImportRefused("file_empty")
    stray = len(_CONTROL.findall(text))
    if stray > 8 and stray * 100 > len(text):                           # more than 1 % control characters (and more than a few stray ones): not text
        raise ImportRefused("file_binary")
    return Decoded(text, encoding)


# ------------------------------------------------------------------------------------------------ the table
class Table(NamedTuple):
    header: list[str]
    header_row: int                                     # the row number of the header (1 when the file starts with it)
    rows: list[tuple[int, list[str]]]                   # (row number, cells) of every row that is not blank; row numbers count records as a spreadsheet does
    delimiter: str


def _blank(rec: list[str]) -> bool:
    return not any(c.strip() for c in rec)


def _sniff_delimiter(text: str) -> str:
    """The one of , ; and tab that splits the first lines into the same number of cells (at least two) most widely; a comma wins a tie."""
    best, best_key = ",", (False, 1)
    broken: str | None = None                       # a delimiter under which the first lines are not valid CSV although its header line is a table
    head = re.match(r"[^\r\n]*", text.lstrip("\r\n")).group(0)                  # (the first line; a record is never cut at other line separators)
    for d in (",", ";", "\t"):
        recs: list[list[str]] = []
        try:
            for rec in csv.reader(io.StringIO(text, newline=""), delimiter=d, strict=True):
                if not _blank(rec):
                    recs.append(rec)
                    if len(recs) >= 30:
                        break
        except csv.Error:
            try:
                if broken is None and len(next(csv.reader([head], delimiter=d), [])) >= 2:
                    broken = d
            except csv.Error:
                pass
            continue
        if not recs:
            continue
        width = len(recs[0])
        share = sum(1 for r in recs if len(r) == width) / len(recs)
        key = (width >= 2 and share >= 0.6, width if share >= 0.6 else 0)
        if key > best_key:
            best, best_key = d, key
    return broken if (broken and not best_key[0]) else best


def read_table(text: str) -> Table:
    """The cells of a CSV text. The delimiter is found from the first lines. The first row with something in it is the header. Row numbers count the records
    (a quoted cell with a line break is one row), blank lines included, the way a spreadsheet numbers its rows. csv.Error becomes ImportRefused('csv_unreadable') with
    a row number. The caps are enforced while reading."""
    delimiter = _sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    header: list[str] | None = None
    header_row = 0
    rows: list[tuple[int, list[str]]] = []
    number = 0
    bad_row = 0
    too_many = ""
    try:
        for rec in reader:
            number += 1
            if _blank(rec):
                continue
            if header is None:
                if len(rec) > MAX_COLUMNS:
                    too_many = "too_many_columns"
                    break
                header, header_row = rec, number
                continue
            if len(rows) >= MAX_ROWS:
                too_many = "too_many_rows"
                break
            rows.append((number, rec))
    except csv.Error:
        bad_row = number + 1
    if bad_row:
        raise ImportRefused("csv_unreadable", row=bad_row)
    if too_many:
        raise ImportRefused(too_many, max=MAX_COLUMNS if too_many == "too_many_columns" else MAX_ROWS)
    if header is None:
        raise ImportRefused("file_empty")
    return Table(header, header_row, rows, delimiter)


def _cell(rec: list[str], col: int) -> str:
    return rec[col - 1] if 0 < col <= len(rec) else ""


def _clean_name(text: str) -> str:
    """A column title as it may be returned: control characters become spaces, runs of space one space, at most MAX_NAME characters."""
    out = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text)
    return " ".join(out.split())[:MAX_NAME]


# ------------------------------------------------------------------------------------------------ numbers
def _number_mode(cells, delimiter: str, decimal: str = "auto") -> str:
    """How the numbers of one column are written: 'point', 'comma' (a decimal comma: found only where the delimiter is not a comma, or declared by the person with
    decimal='comma'), 'ambiguous' (every cell with a comma looks like 1,234: 1.234 or 1234?) or 'mixed' (some cells use a point, some a comma)."""
    if decimal in ("point", "comma"):
        return decimal
    if delimiter == ",":
        return "point"
    commas: list[str] = []
    point = False
    for raw in cells:
        c = unguard(raw).strip()
        if not c or c.casefold() in MISSING or len(c) > MAX_NUMBER_CELL:
            continue
        if "," in c and "." not in c and _COMMA_NUMBER.fullmatch(c):
            commas.append(c)
        elif "." in c and "," not in c and _NUMBER.fullmatch(c):
            point = True
    if not commas:
        return "point"
    if point:
        return "mixed"
    return "ambiguous" if all(_AMBIGUOUS_COMMA.fullmatch(c) for c in commas) else "comma"


def _decimal(raw: str, mode: str) -> Decimal:
    """A number cell as an exact Decimal, or CellProblem. ASCII digits only; a point or (mode 'comma') one comma as the decimal mark; no thousands marks, no
    underscores, no NaN or infinity, no cell longer than MAX_NUMBER_CELL."""
    c = unguard(raw).strip()
    if len(c) > MAX_NUMBER_CELL:
        raise CellProblem("value_not_number")
    if "," in c:
        if mode == "mixed":
            raise CellProblem("number_marks_mixed")
        if mode == "ambiguous" and _AMBIGUOUS_COMMA.fullmatch(c):
            raise CellProblem("number_ambiguous_comma")
        if mode not in ("comma",) or c.count(",") != 1 or "." in c:
            raise CellProblem("value_not_number")
        c = c.replace(",", ".")
    elif "." in c and mode in ("mixed", "comma"):
        raise CellProblem("number_marks_mixed")
    if not _NUMBER.fullmatch(c):
        raise CellProblem("value_not_number")
    try:
        d = Decimal(c)
    except InvalidOperation:
        raise CellProblem("value_not_number") from None
    if not d.is_finite() or d.adjusted() > 12:
        raise CellProblem("value_out_of_range")
    return d


def _plain_number(d: Decimal) -> int | float:
    return int(d) if d == d.to_integral_value() else float(d)


# ------------------------------------------------------------------------------------------------ times
def _zone_seconds(zone: str) -> int:
    if zone in ("Z", "z"):
        return 0
    digits = zone[1:].replace(":", "")
    hh, mm = int(digits[:2]), int(digits[2:4] or 0)
    if hh > 18 or mm > 59:
        raise CellProblem("time_offset_unusable")
    return (hh * 60 + mm) * 60 * (-1 if zone[0] == "-" else 1)


class _ZoneFailure(Exception):
    """The time-zone rules of the PC cannot be read: the whole import is refused (not one row)."""


def _resolve_local(wall_ns: int, offset_at: Callable[[int], int], memo: dict[int, int]) -> int:
    """The offset (seconds) of the zone for a clock reading taken as if it were UTC, or CellProblem for a reading that happens twice or never. Both neighbouring days
    are asked, and an offset is accepted only when the zone really has it at the instant it implies."""
    key = wall_ns // MINUTE_NS
    got = memo.get(key)
    if got is None:
        try:
            before, after = offset_at(wall_ns - DAY_NS), offset_at(wall_ns + DAY_NS)
            fits = [o for o in dict.fromkeys((before, after)) if offset_at(wall_ns - o * NS) == o]
        except Exception:                                           # noqa: BLE001 - the library of the PC failed; its text is not needed
            raise _ZoneFailure() from None
        if not fits:
            raise CellProblem("time_dst_gap")
        if len(fits) > 1:
            raise CellProblem("time_dst_repeated")
        got = memo[key] = fits[0]
    return got


def parse_clock_ns(cell: str, offset_at: Callable[[int], int] | None = None, *, tz: str = "UTC", _memo: dict | None = None) -> int:
    """Nanoseconds since 1970 (UTC) of a time cell, or CellProblem(code). The closed set of forms:
        2027-07-20 14:30   2027-07-20T14:30:05   2027-07-20 14:30:05.25   2027/07/20 14:30   (year, month, day: ISO order)
        20.07.2027 14:30   20.07.2027 14:30:05                                                 (day first, a point between, FOUR digits for the year)
    each with an optional zone of its own at the end: Z, +02, +02:00 or +0200 (then the time is exact). Without a zone the time is a clock time in `tz`
    (or as `offset_at(utc_ns)` says, seconds east of UTC); a clock time that happens twice or never is refused. Refused with their own code: a two-digit year
    (03.04.05), a date with slashes in day-month-year order (04/05/2027), a bare number (the unit is not known), a time without a date, a date without a time.
    The cell is never put into the exception."""
    c = cell.strip()
    if not c:
        raise CellProblem("time_empty")
    if len(c) > MAX_TIME_CELL:
        raise CellProblem("time_unreadable")
    m = _ISO.fullmatch(c) or _DMY.fullmatch(c)
    if m is None:
        if _TIME_ONLY.fullmatch(c):
            raise CellProblem("time_needs_date")
        if _TWO_DIGIT_YEAR.fullmatch(c) or _SLASH_DATE.fullmatch(c):
            raise CellProblem("time_ambiguous")
        if _BARE_NUMBER.fullmatch(c):
            raise CellProblem("time_needs_unit")
        raise CellProblem("time_unreadable")
    y, mo, d, h, mi = (int(m.group(g)) for g in ("y", "mo", "d", "h", "mi"))
    s = int(m.group("s") or 0)
    if not YEAR_MIN <= y <= YEAR_MAX:
        raise CellProblem("time_out_of_range")
    if h > 23 or mi > 59 or s > 59:
        raise CellProblem("time_invalid")
    try:
        days = dt.date(y, mo, d).toordinal() - _EPOCH_ORDINAL
    except ValueError:
        raise CellProblem("time_invalid") from None
    wall = (((days * 24 + h) * 60 + mi) * 60 + s) * NS + int((m.group("f") or "0").ljust(9, "0"))
    zone = m.group("z")
    if zone is not None:                                            # the time says its own offset: it is exact, and never refused for the clocks
        return wall - _zone_seconds(zone) * NS
    fn = offset_at if offset_at is not None else (lambda ns: timeutil.utc_offset_s(ns, tz))
    return wall - _resolve_local(wall, fn, _memo if _memo is not None else {}) * NS


def _numeric_time(raw: str, fmt: str, mode: str) -> tuple[str, Decimal | int]:
    """('ns', whole nanoseconds since 1970) for unix_s / unix_ms, ('ms', Decimal milliseconds from the start of the video) for video_s."""
    if not raw.strip():
        raise CellProblem("time_empty")
    try:
        d = _decimal(raw, mode)
    except CellProblem as e:                                        # a problem of a TIME cell is worded as one (the marks of a number keep their own sentences)
        code = {"value_not_number": "time_unreadable", "value_out_of_range": "time_out_of_range"}.get(e.code)
        if code is None:
            raise
        raise CellProblem(code) from None
    if fmt == "video_s":
        if abs(d) > 10_000_000:
            raise CellProblem("time_out_of_range")
        return "ms", d * 1000
    ns = int((d * (NS if fmt == "unix_s" else 1_000_000)).to_integral_value(ROUND_HALF_EVEN))
    low = (dt.date(YEAR_MIN, 1, 1).toordinal() - _EPOCH_ORDINAL) * 86_400 * NS
    high = (dt.date(YEAR_MAX + 1, 1, 1).toordinal() - _EPOCH_ORDINAL) * 86_400 * NS
    if not low <= ns < high:
        raise CellProblem("time_out_of_range")
    return "ns", ns


# ------------------------------------------------------------------------------------------------ participants
def participant_matcher(parts) -> Callable[[str], bool | None]:
    """A function(cell) for `library.study_parts(zip_path)` (('P07', date) or None). It reads the cell as a participant NUMBER: 'P07', 'p7', 'P-7', '7' and '007' are
    all participant 7 and match the folder P07; 'P17' is participant 17 and does not. A cell that is not such a number (empty, 'Anna', '7a') gives None
    (unknown). With parts None every cell is unknown. Matching is on the whole number, never on a part of the text."""
    wanted = None
    if parts:
        m = _PARTICIPANT.fullmatch(str(parts[0]))
        wanted = int(m.group(1)) if m else None

    def match(cell: str) -> bool | None:
        m = _PARTICIPANT.fullmatch(cell) if isinstance(cell, str) and len(cell) <= 24 else None
        if m is None or wanted is None:
            return None
        return int(m.group(1)) == wanted
    return match


def _match_state(fn, cell: str) -> str:
    try:
        r = fn(cell)
    except Exception:                                               # noqa: BLE001 - a function of the caller; whatever it does, the cell stays unknown
        return "unknown"
    return "yes" if r is True else "no" if r is False else "unknown"


# ------------------------------------------------------------------------------------------------ the questionnaire
class _Q(NamedTuple):
    id: str
    type: str
    when: str
    pos: int
    lo: int | None
    hi: int | None
    low: Decimal | None
    high: Decimal | None
    choices: tuple[str, ...]
    max_chars: int


def _int_or_none(v) -> int | None:
    return v if type(v) is int else None


def _bound(v) -> Decimal | None:
    if type(v) in (int, float) and abs(v) <= 1e12 and v == v:
        return Decimal(repr(v))
    return None


def _questions(definition) -> tuple[str, dict[str, _Q]]:
    """(the id of the questionnaire, {question id: _Q}) from the plain dictionary, or ImportRefused('bad_definition')."""
    ok = isinstance(definition, dict) and isinstance(definition.get("id"), str) and isinstance(definition.get("questions"), list)
    out: dict[str, _Q] = {}
    if ok:
        for pos, q in enumerate(definition["questions"][:200]):
            if not (isinstance(q, dict) and isinstance(q.get("id"), str) and q.get("type") in TYPES and q.get("when", "after") in ("at", "after")):
                ok = False
                break
            lo, hi = _int_or_none(q.get("min")), _int_or_none(q.get("max"))
            choices = q.get("choices", [])
            if (q["type"] == "scale" and (lo is None or hi is None or lo >= hi)) or not (isinstance(choices, list) and all(isinstance(c, str) for c in choices)) \
                    or (q["type"] in ("choice", "multi") and not choices):
                ok = False
                break
            mc = q.get("max_chars")
            out[q["id"]] = _Q(q["id"], q["type"], q.get("when", "after"), pos, lo, hi, _bound(q.get("low")), _bound(q.get("high")), tuple(choices),
                              mc if type(mc) is int and 0 < mc <= MAX_TEXT_CHARS else MAX_TEXT_CHARS)
        ok = ok and len(out) == len(definition["questions"][:200])
    if not ok:
        raise ImportRefused("bad_definition")
    return definition["id"], out


# ------------------------------------------------------------------------------------------------ one cell as an answer
def _is_missing(q: _Q, raw: str) -> bool:
    c = unguard(raw).strip()
    if q.type == "text":
        return not raw.strip()
    if q.type in ("choice", "multi"):                                   # (a label that is a missing-value word, "None" or "n/a", is an answer, however the cell writes its capitals: _label ignores them too)
        labels = {x.casefold() for x in q.choices}
        return c.casefold() in MISSING and c.casefold() not in labels and raw.strip().casefold() not in labels
    return c.casefold() in MISSING


def _label(q: _Q, raw: str) -> str:
    """The label a cell stands for: an exact label, or the label after the guard apostrophe is taken off, else the one label that equals it ignoring capitals."""
    forms = [raw.strip()]
    if unguard(forms[0]) != forms[0]:
        forms.append(unguard(forms[0]))
    for f in forms:
        if f in q.choices:
            return f
    for f in forms:
        hits = [c for c in q.choices if c.casefold() == f.casefold()]
        if len(hits) == 1:
            return hits[0]
    raise CellProblem("value_unknown_choice")


def _convert(q: _Q, raw: str, mode: str):
    """The stored value of a non-empty cell for question q, or CellProblem."""
    if q.type == "scale":
        d = _decimal(raw, mode)
        if d != d.to_integral_value():
            raise CellProblem("value_not_whole")
        n = int(d)
        if not (q.lo <= n <= q.hi):                                 # type: ignore[operator]
            raise CellProblem("value_out_of_range")
        return n
    if q.type == "number":
        d = _decimal(raw, mode)
        if abs(d) > NUMBER_LIMIT or (q.low is not None and d < q.low) or (q.high is not None and d > q.high):
            raise CellProblem("value_out_of_range")
        return _plain_number(d)
    if q.type == "choice":
        return _label(q, raw)
    if q.type == "multi":
        labels = [_label(q, p) for p in raw.split(";") if p.strip()]
        if not labels:
            raise CellProblem("value_unknown_choice")
        if len(set(labels)) != len(labels):
            raise CellProblem("value_choice_twice")
        return [c for c in q.choices if c in labels]                 # in the order of the question's choices, as the store keeps them
    if q.type == "yesno":
        try:
            return _yes_no(raw)
        except CellProblem:
            raise CellProblem("value_not_yesno") from None
    text = unguard(raw).replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > q.max_chars:
        raise CellProblem("value_too_long", max=q.max_chars)
    if any(ch != "\n" and unicodedata.category(ch) in ("Cc", "Cs") for ch in text):      # a line break is the only control character a text answer may hold
        raise CellProblem("value_control_chars")
    return text


def _yes_no(raw: str) -> bool:
    c = unguard(raw).strip().casefold()
    if c in ("yes", "y", "true", "1", "ja", "j", "wahr"):
        return True
    if c in ("no", "n", "false", "0", "nein", "falsch"):
        return False
    raise CellProblem("value_flag_unreadable")


def _truthy(raw: str) -> bool:
    """The 'skipped' cell: 1 / 0 (what GazeWake writes), yes / no, true / false; an empty cell is 'not skipped'."""
    c = raw.strip().casefold()
    if not c:
        return False
    return True if c in ("x", "skipped") else _yes_no(raw)


def _canon(v):
    """A value in a form that compares and hashes alike (1 and 1.0 are the same answer)."""
    if isinstance(v, float) and abs(v) < 1e15 and v == int(v):
        return int(v)
    if isinstance(v, list):
        return tuple(_canon(x) for x in v)
    return v


# ------------------------------------------------------------------------------------------------ the mapping
def _column(v, ncols: int, allow_none=True) -> int | None:
    if v is None and allow_none:
        return None
    if type(v) is int and 1 <= v <= ncols:
        return v
    raise ImportRefused("bad_mapping")


class _Map(NamedTuple):
    layout: str
    columns: dict[str, int]                 # wide: question id -> column
    survey_col: int | None
    question_col: int | None
    answer_col: int | None
    skipped_col: int | None
    time_col: int | None
    time_format: str
    participant_col: int | None
    decimal: str

    def public(self) -> dict:
        d: dict[str, Any] = {"layout": self.layout, "time_column": self.time_col, "time_format": self.time_format, "participant_column": self.participant_col,
                             "decimal": self.decimal}
        if self.layout == "wide":
            d["columns"] = dict(self.columns)
        else:
            d.update(survey_column=self.survey_col, question_column=self.question_col, answer_column=self.answer_col, skipped_column=self.skipped_col)
        return d


_WIDE_KEYS = {"layout", "columns", "time_column", "time_format", "participant_column", "decimal"}
_LONG_KEYS = {"layout", "survey_column", "question_column", "answer_column", "skipped_column", "time_column", "time_format", "participant_column", "decimal"}


def _normalise_mapping(mapping, questions: dict[str, _Q], ncols: int) -> _Map:
    """The mapping checked against the file and the questionnaire. Anything unexpected is ImportRefused('bad_mapping'): the value is not repeated."""
    if not isinstance(mapping, dict) or mapping.get("layout", "wide") not in LAYOUTS:
        raise ImportRefused("bad_mapping")
    layout = mapping.get("layout", "wide")
    if set(mapping) - (_WIDE_KEYS if layout == "wide" else _LONG_KEYS):
        raise ImportRefused("bad_mapping")
    fmt = mapping.get("time_format", "auto")
    decimal = mapping.get("decimal", "auto")
    if fmt not in TIME_FORMATS or decimal not in DECIMALS:
        raise ImportRefused("bad_mapping")
    time_col = _column(mapping.get("time_column"), ncols)
    part_col = _column(mapping.get("participant_column"), ncols)
    columns: dict[str, int] = {}
    survey_col = question_col = answer_col = skipped_col = None
    if layout == "wide":
        given = mapping.get("columns")
        if not isinstance(given, dict) or len(given) > 200:
            raise ImportRefused("bad_mapping")
        for qid, col in given.items():
            if qid not in questions:
                raise ImportRefused("bad_mapping")
            columns[qid] = _column(col, ncols, allow_none=False)               # type: ignore[assignment]
        if not columns:
            raise ImportRefused("no_columns_chosen")
        columns = dict(sorted(columns.items(), key=lambda kv: questions[kv[0]].pos))
        used = list(columns.values())
    else:
        survey_col = _column(mapping.get("survey_column"), ncols)
        question_col = _column(mapping.get("question_column"), ncols, allow_none=False)
        answer_col = _column(mapping.get("answer_column"), ncols, allow_none=False)
        skipped_col = _column(mapping.get("skipped_column"), ncols)
        used = [c for c in (survey_col, question_col, answer_col, skipped_col) if c is not None]
    used += [c for c in (time_col, part_col) if c is not None]
    if len(used) != len(set(used)):
        raise ImportRefused("bad_mapping")
    if layout == "wide" and time_col is None and any(questions[q].when == "at" for q in columns):
        raise ImportRefused("time_column_needed")
    return _Map(layout, columns, survey_col, question_col, answer_col, skipped_col, time_col, fmt, part_col, decimal)


# ------------------------------------------------------------------------------------------------ the analysis of every row
class _Row:
    __slots__ = ("row", "match", "state", "reason", "t_ms", "t_file_ms", "answers", "errors")

    def __init__(self, row: int):
        self.row = row
        self.match: str | None = None
        self.state = "ready"                # "ready" | "error" | "skipped"
        self.reason: str | None = None
        self.t_ms: float | None = None
        self.t_file_ms: float | None = None
        self.answers: list[dict] = []       # {"q", "v", "skipped", "when", "col"}
        self.errors: list[tuple[int | None, str, dict]] = []

    def skip(self, reason: str) -> None:
        self.state, self.reason = "skipped", reason

    def fail(self, col: int | None, code: str, numbers: dict | None = None) -> None:
        if not self.errors:
            self.reason = code
        self.state = "error"
        self.errors.append((col, code, numbers or {}))


class _Facts(NamedTuple):
    start_ns: int | None
    duration_ms: float | None
    offset_min: int
    offset_at: Callable[[int], int]
    participant_match: Callable[[str], Any] | None


def batch_id_for(text: str, survey_id: str) -> str:
    """'i' and seven hex characters, made from the questionnaire's id and the text of the file (without a BOM, with LF line ends). The same file gives the same
    batch whatever the time shift is; another file gives another batch."""
    norm = text[1:] if text[:1] == "\ufeff" else text
    norm = norm.replace("\r\n", "\n").replace("\r", "\n")
    return "i" + hashlib.sha256(survey_id.encode("utf-8") + b"\0" + norm.encode("utf-8", "surrogatepass")).hexdigest()[:7]


def _time_of_row(raw: str, m: _Map, f: _Facts, mode: str, memo: dict) -> tuple[float, float, int | None]:
    """(t_file_ms, t_ms, shifted_ns) of the time cell of a row, or CellProblem. t_file_ms is before the shift. shifted_ns is the exact time after the shift in whole
    nanoseconds from the start of the recording (None for a video time, which has no clock)."""
    if m.time_format == "video_s":
        _kind, ms = _numeric_time(raw, "video_s", mode)
        t = round(float(ms), 3)
        return t, t, None
    if f.start_ns is None:
        raise ImportRefused("recording_unknown")
    if m.time_format in ("unix_s", "unix_ms"):
        _kind, ns = _numeric_time(raw, m.time_format, mode)
    else:
        ns = parse_clock_ns(raw, f.offset_at, _memo=memo)
    shifted = ns + f.offset_min * MINUTE_NS - f.start_ns
    return round((ns - f.start_ns) / 1_000_000, 3), round(shifted / 1_000_000, 3), shifted


class _Analysis(NamedTuple):
    table: Table
    map: _Map
    survey_id: str
    questions: dict[str, _Q]
    rows: list[_Row]
    batch: str
    skipped: dict[str, int]
    clock_used: bool


def _analyse(text: str, questions: dict[str, _Q], survey_id: str, m: _Map, table: Table, f: _Facts) -> _Analysis:
    rows = [_Row(n) for n, _ in table.rows]
    recs = [rec for _, rec in table.rows]
    skipped: dict[str, int] = {}

    # the participant of every row (the cell is compared and dropped)
    if m.participant_col is not None:
        for r, rec in zip(rows, recs):
            r.match = _match_state(f.participant_match, _cell(rec, m.participant_col)) if f.participant_match else "unknown"
            if r.match == "no":
                r.skip("not_this_participant")
    live = [(r, rec) for r, rec in zip(rows, recs) if r.state == "ready"]

    # how the numbers of each used column are written (decided over the rows that are still in play)
    def mode_of(col: int, pick=None) -> str:
        return _number_mode((_cell(rec, col) for r, rec in live if pick is None or pick(rec)), table.delimiter, m.decimal)

    modes: dict[int, str] = {}
    if m.layout == "wide":
        for qid, col in m.columns.items():
            if questions[qid].type in ("scale", "number"):
                modes[col] = mode_of(col)
    else:
        def numeric(rec) -> bool:
            q = questions.get(_cell(rec, m.question_col).strip())                           # type: ignore[arg-type]
            return q is not None and q.type in ("scale", "number")
        modes[m.answer_col] = mode_of(m.answer_col, numeric)                                # type: ignore[index]
    time_mode = "point"
    if m.time_col is not None and m.time_format != "auto":
        time_mode = mode_of(m.time_col)
    memo: dict[int, int] = {}
    width = len(table.header)
    clock_used = False

    for r, rec in live:
        if len(rec) > width and any(c.strip() for c in rec[width:]):
            r.fail(None, "row_too_wide")
            continue
        wanted: list[tuple[_Q, int, bool, str]] = []                # (question, column, skipped flag, raw cell) of the answers this row gives
        if m.layout == "wide":
            for qid, col in m.columns.items():
                q = questions[qid]
                raw = _cell(rec, col)
                if not _is_missing(q, raw):
                    wanted.append((q, col, False, raw))
        else:
            if m.survey_col is not None:
                sv = _cell(rec, m.survey_col).strip()
                if sv and sv != survey_id:
                    r.skip("other_survey")
                    continue
            qid = _cell(rec, m.question_col).strip()                # type: ignore[arg-type]
            q = questions.get(qid)
            if q is None:
                r.skip("question_not_in_questionnaire" if qid else "no_answers")
                continue
            raw = _cell(rec, m.answer_col)                          # type: ignore[arg-type]
            flag = False
            if m.skipped_col is not None:
                try:
                    flag = _truthy(_cell(rec, m.skipped_col))
                except CellProblem as e:
                    r.fail(m.skipped_col, e.code)
                    continue
            if flag or not _is_missing(q, raw):
                wanted.append((q, m.answer_col, flag, raw))         # type: ignore[arg-type]
        if not wanted:
            r.skip("no_answers")
            continue
        for q, col, flag, raw in wanted:
            if flag:
                r.answers.append({"q": q.id, "v": None, "skipped": True, "when": q.when, "col": col})
                continue
            try:
                value = _convert(q, raw, modes.get(col, "point"))
            except CellProblem as e:
                r.fail(col, e.code, e.numbers)
                continue
            r.answers.append({"q": q.id, "v": value, "skipped": False, "when": q.when, "col": col})
        if r.state == "error":
            r.answers = []
            continue
        if any(a["when"] == "at" for a in r.answers):               # the time is read only for a row that needs it
            if m.time_col is None:
                r.fail(None, "time_column_missing")
                r.answers = []
                continue
            try:
                r.t_file_ms, r.t_ms, shifted_ns = _time_of_row(_cell(rec, m.time_col), m, f, time_mode, memo)
            except CellProblem as e:
                r.fail(m.time_col, e.code, e.numbers)
                r.answers = []
                continue
            clock_used = clock_used or m.time_format != "video_s"
            if f.duration_ms is None:
                raise ImportRefused("recording_unknown")
            if not 0 <= r.t_ms <= f.duration_ms:
                r.skip("outside_recording")
                r.answers = []
                continue
            if shifted_ns is None:                                  # a video time: cut to a whole millisecond like the exported file (survey.snap_t_ms), so that a file read back lands on the same time
                r.t_ms = float(math.floor(r.t_ms))
            else:                                                   # a clock time: rounded UP to a whole millisecond, so that the stored instant is never before the instant the file wrote. A time exactly on a minute then stays
                whole = -(-shifted_ns // 1_000_000)                 # in the later minute of the table even when the recording starts part of a millisecond after a whole one; the end of the recording is the only limit
                r.t_ms = float(whole if whole <= f.duration_ms else math.floor(f.duration_ms))
    for r in rows:
        if r.state == "skipped":
            skipped[r.reason] = skipped.get(r.reason, 0) + 1                # type: ignore[index]
    return _Analysis(table, m, survey_id, questions, rows, batch_id_for(text, survey_id), skipped, clock_used)


# ------------------------------------------------------------------------------------------------ the plan: what is added and what is removed
class _Plan(NamedTuple):
    add: list[dict]
    remove: list[str]
    selected: list[int]
    counts: dict
    conflicts: list[dict]


def _existing(existing) -> list[dict]:
    if not isinstance(existing, (list, tuple)):                     # (the server always gives a list; anything else is "no answers yet", never a crash)
        return []
    return [e for e in existing if isinstance(e, dict) and isinstance(e.get("id"), str)][:20000]


def _earlier(existing: list[dict], batch: str) -> list[dict]:
    seen: dict[str, int] = {}
    for e in existing:
        b = e.get("batch")
        if isinstance(b, str):
            seen[b] = seen.get(b, 0) + 1
    return [{"batch": b, "answers": n, "same_file": b == batch} for b, n in sorted(seen.items())]


def _default_selection(an: _Analysis) -> list[int]:
    keep_unknown = an.map.participant_col is None
    return [r.row for r in an.rows if r.state == "ready" and (keep_unknown or r.match == "yes")]


def _plan(an: _Analysis, rows, existing, replace_batch, overwrite: bool) -> _Plan:
    by_row = {r.row: r for r in an.rows}
    if rows is None:
        selected = _default_selection(an)
    else:
        if not isinstance(rows, (list, tuple)) or len(rows) > MAX_ROWS or not all(type(x) is int for x in rows):
            raise ImportRefused("bad_mapping")
        selected = sorted(set(rows))
        for n in selected:
            if n not in by_row or by_row[n].state != "ready":
                raise ImportRefused("row_not_importable", row=n if 0 < n < 10**9 else None)
    ex = _existing(existing)
    given = [] if not replace_batch else replace_batch
    if not isinstance(given, (list, tuple)) or len(given) > 50 or not all(isinstance(b, str) and len(b) <= 16 for b in given):
        raise ImportRefused("bad_mapping")
    replace = list(dict.fromkeys(given))
    have = {e.get("batch") for e in ex if isinstance(e.get("batch"), str)}
    for b in replace:
        if b not in have:
            raise ImportRefused("batch_unknown")
    if an.batch in have and an.batch not in replace:
        raise ImportRefused("import_exists")
    removed = {e["id"] for e in ex if e.get("batch") in replace}
    kept = [e for e in ex if e["id"] not in removed]

    add: list[dict] = []
    conflicts: list[dict] = []
    duplicates = 0
    once: dict[str, tuple[Any, int]] = {}                           # question asked once -> (value, row) of this import
    seen_at: set = set()
    kept_at = {(e.get("q"), _snap(e.get("t_ms")), _json_key(_canon(e.get("v")))) for e in kept if e.get("t_ms") is not None}
    kept_once: dict[str, list[dict]] = {}
    for e in kept:
        if e.get("t_ms") is None and isinstance(e.get("q"), str):
            kept_once.setdefault(e["q"], []).append(e)
    remove = list(removed)
    for n in selected:
        r = by_row[n]
        for a in r.answers:
            v = _canon(a["v"])
            if a["when"] == "after":
                if a["q"] in once:
                    if once[a["q"]][0] == (v, a["skipped"]):
                        duplicates += 1
                        continue
                    raise ImportRefused("after_twice", row=n, column=a["col"])
                once[a["q"]] = ((v, a["skipped"]), n)
                old = kept_once.get(a["q"])
                if old:
                    if any(_canon(e.get("v")) == v and bool(e.get("skipped")) == a["skipped"] for e in old):
                        duplicates += 1
                        continue
                    if not overwrite:
                        conflicts.append({"row": n, "column": a["col"], "code": "after_exists"})
                        continue
                    remove.extend(e["id"] for e in old if e["id"] not in remove)
                add.append(_record(a, None, None, an.batch))
            else:
                key = (a["q"], _snap(r.t_ms), _json_key(v))
                if key in seen_at or key in kept_at:
                    duplicates += 1
                    continue
                seen_at.add(key)
                add.append(_record(a, r.t_ms, r.t_file_ms, an.batch))
    if len(ex) - len(remove) + len(add) > MAX_ANSWERS_PER_RECORDING:
        raise ImportRefused("too_many_answers", max=MAX_ANSWERS_PER_RECORDING)
    if not add and not remove:
        raise ImportRefused("nothing_to_import")
    counts = {"rows": len(selected), "answers": len(add), "duplicates": duplicates, "conflicts": len(conflicts), "removed": len(remove)}
    return _Plan(add, remove, selected, counts, conflicts[:MAX_CONFLICTS])


def _snap(t) -> float | None:
    """A time in whole milliseconds (floor), for comparing a new answer with the stored ones whether or not the store snapped them."""
    return float(math.floor(t)) if isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) else None


def _json_key(v):
    """A hashable form of an answer value."""
    return repr(v)


def _record(a: dict, t_ms, t_file_ms, batch: str) -> dict:
    rec: dict[str, Any] = {"q": a["q"], "t_ms": t_ms, "v": a["v"]}
    if a["skipped"]:
        rec["skipped"] = True
    rec.update(src="import", batch=batch, t_file_ms=t_file_ms)
    return rec


# ------------------------------------------------------------------------------------------------ guesses from the titles
_NAME_WORDS = {
    "time": ("time", "timestamp", "time stamp", "time utc", "time local", "datetime", "date time", "zeit", "zeitstempel", "uhrzeit", "datum", "date", "start time"),
    "unix_s": ("unix s", "unix seconds", "epoch s"),
    "unix_ms": ("unix ms", "unix milliseconds", "epoch ms"),
    "video_s": ("start video s", "video s", "video time s", "video seconds"),
    "participant": ("participant", "participant id", "participant code", "proband", "probandin", "teilnehmer", "teilnehmerin", "vp", "vpn", "subject", "subject id", "proband id"),
}


def _norm_title(text: str) -> str:
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.casefold().replace("_", " ")).split())


def suggest_mapping(header: list[str], definition, delimiter: str | None = None) -> dict:
    """A mapping guessed from the titles of the columns (only column numbers come out, never a title). A title that equals a question's id or its text names
    that question's column; titles like 'time', 'zeit', 'start_video_s' name the time column (with its format); 'participant', 'proband', 'vp' the participant
    column. A header with question_id and answer columns suggests the long layout (GazeWake's own answers file); when the file's delimiter is not a comma that file
    also gets decimal 'comma', because GazeWake writes every start_video_s with three decimals and "12,345" would otherwise look like a thousands comma. The page
    shows the guess as a start; nothing is imported from a guess."""
    _sid, questions = _questions(definition)
    titles = [_norm_title(h) for h in header]
    long_layout = "question id" in titles and "answer" in titles
    out: dict[str, Any] = {"layout": "wide", "columns": {}, "time_column": None, "time_format": "auto", "participant_column": None, "decimal": "auto"}
    if long_layout:
        out = {"layout": "long", "survey_column": titles.index("survey") + 1 if "survey" in titles else None, "question_column": titles.index("question id") + 1,
               "answer_column": titles.index("answer") + 1, "skipped_column": titles.index("skipped") + 1 if "skipped" in titles else None,
               "time_column": None, "time_format": "auto", "participant_column": None, "decimal": "comma" if delimiter in (";", "\t") else "auto"}
    for i, t in enumerate(titles, start=1):
        if not t:
            continue
        for kind, words in _NAME_WORDS.items():
            if t not in words:
                continue
            if kind == "participant":
                if out["participant_column"] is None:
                    out["participant_column"] = i
            elif out["time_column"] is None:
                out["time_column"], out["time_format"] = i, "auto" if kind == "time" else kind
    if not long_layout:
        texts = {}
        for q in definition["questions"]:
            if isinstance(q.get("text"), str):
                texts[_norm_title(q["text"])] = q["id"]
        for i, t in enumerate(titles, start=1):
            qid = next((q for q in questions if _norm_title(q) == t), None) or texts.get(t)
            if t and qid and qid not in out["columns"] and i not in (out["time_column"], out["participant_column"]):
                out["columns"][qid] = i
    return out


def _columns_info(table: Table) -> list[dict]:
    info = []
    names = [_clean_name(n) for n in table.header]
    if any(_DATA_LIKE.fullmatch(n) for n in names):                  # a title row never holds a time or a number alone: this file has no title row, so its first row is data and is not echoed
        names = [f"Column {i}" for i in range(1, len(names) + 1)]
    for i, name in enumerate(names, start=1):
        cells = [c for _, rec in table.rows if (c := _cell(rec, i).strip())]
        cells_seen = cells[:2000]
        mode = _number_mode(cells_seen, table.delimiter)
        kind = "empty"
        if cells:
            kind = "integer"
            for c in cells_seen:
                try:
                    d = _decimal(c, mode)
                except CellProblem:
                    kind = "text"
                    break
                if d != d.to_integral_value():
                    kind = "number"
        info.append({"n": i, "name": name, "filled": len(cells), "kind": kind})
    return info


# ------------------------------------------------------------------------------------------------ the public steps
def _check_offset(m: _Map, offset_min) -> int:
    if offset_min is None:
        offset_min = 0
    if type(offset_min) is not int or abs(offset_min) > MAX_OFFSET_MIN:
        raise ImportRefused("offset_out_of_range", max=MAX_OFFSET_MIN)
    if offset_min and m.time_format == "video_s":
        raise ImportRefused("offset_not_for_video_time")
    return offset_min


def _prepare(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match):
    decoded = decode_upload(file)
    table = read_table(decoded.text)
    if not table.rows:
        raise ImportRefused("no_rows")
    survey_id, questions = _questions(definition)
    if mapping is None:
        return decoded, table, survey_id, questions, None, None
    m = _normalise_mapping(mapping, questions, len(table.header))
    offset_min = _check_offset(m, offset_min)
    if start_ns is not None and type(start_ns) is not int:
        raise ImportRefused("recording_unknown")
    if duration_ms is not None and not (isinstance(duration_ms, (int, float)) and not isinstance(duration_ms, bool) and duration_ms >= 0):
        raise ImportRefused("recording_unknown")
    if not isinstance(tz, str):
        raise ImportRefused("bad_mapping")
    fn = offset_at if offset_at is not None else (lambda ns: timeutil.utc_offset_s(ns, tz))
    if participant_match is not None and not callable(participant_match):
        raise ImportRefused("bad_mapping")
    return decoded, table, survey_id, questions, m, _Facts(start_ns, duration_ms, offset_min, fn, participant_match)


def _error_entries(an: _Analysis) -> tuple[list[dict], int]:
    entries: list[dict] = []
    total = 0
    for r in an.rows:
        for col, code, numbers in r.errors:
            total += 1
            if len(entries) < MAX_ERRORS:
                entries.append({"row": r.row, "column": col, "code": code, "message": _say(code, r.row, col, **numbers)})
    return entries, total


def preview(file, definition, mapping=None, *, start_ns=None, duration_ms=None, tz="UTC", offset_at=None, offset_min=0, participant_match=None,
            existing=(), rows=None, replace_batch=(), overwrite=False) -> dict:
    """What an import would do, without doing it. With `mapping` None only the file's facts come back (encoding, delimiter, columns with the title of each, a
    suggested mapping). With a mapping: the rows (at most MAX_LISTED_ROWS, each {row, state: ready|error|skipped, reason, match: yes|no|unknown|None, selected,
    t_ms, answers}), `errors` ({row, column, code, message}, at most MAX_ERRORS, `errors_total` is the number), `counts`, `earlier_imports`, `notes`, `batch`,
    `can_commit` and, when the import would be refused, `refusal` {code, message}. Raises ImportRefused for a file or a mapping that cannot be used at all.
    Answers are returned only for rows that are ready; no cell of any other kind is returned (see the module text)."""
    failed = False
    try:
        return _preview(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match, existing, rows, replace_batch, overwrite)
    except ImportRefused:
        raise
    except _ZoneFailure:
        pass
    except Exception:                                               # noqa: BLE001 - nothing of a hostile file may come out as an exception text
        failed = True
    raise ImportRefused("import_failed" if failed else "time_zone_unavailable")


def commit(file, definition, mapping, *, start_ns=None, duration_ms=None, tz="UTC", offset_at=None, offset_min=0, participant_match=None,
           existing=(), rows=None, replace_batch=(), overwrite=False) -> dict:
    """The operations that carry out the import, for the answers PUT of the store: {"set": [records], "remove": [ids of existing answers], "batch": id,
    "counts": {rows, answers, duplicates, conflicts, removed}, "conflicts": [{row, column, code}], "notes": [...], "batch_info": {...}}. Refuses (ImportRefused) what
    `preview` reports as `refusal`. Nothing is kept between the two calls."""
    failed = False
    try:
        if mapping is None:
            raise ImportRefused("bad_mapping")
        return _commit(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match, existing, rows, replace_batch, overwrite)
    except ImportRefused:
        raise
    except _ZoneFailure:
        pass
    except Exception:                                               # noqa: BLE001
        failed = True
    raise ImportRefused("import_failed" if failed else "time_zone_unavailable")


def _zone_name(tz) -> str:
    """The time zone as it may be shown: a zone name of the usual letters, else nothing (the value comes from the server, but it is never trusted into a sentence)."""
    return tz if isinstance(tz, str) and re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", tz) else ""


def _notes(an: _Analysis, offset_min: int, counts: dict, tz: str = "") -> list[str]:
    notes: list[str] = []
    n = an.skipped.get("not_this_participant", 0)
    if n:
        notes.append(f"{n} row{' belongs' if n == 1 else 's belong'} to {'another participant' if n == 1 else 'other participants'} and {'is' if n == 1 else 'are'} left out.")
    n = an.skipped.get("outside_recording", 0)
    if n:
        notes.append(f"{n} row{' has' if n == 1 else 's have'} a time outside the recording and {'is' if n == 1 else 'are'} left out.")
    if an.clock_used:
        notes.append("Times are used as the file wrote them" + (f", moved by {offset_min} minutes" if offset_min else "") +
                     ". They can be off if the clock of the device that wrote them was off.")
        if an.map.time_format == "auto":
            notes.append(f"A time without a UTC offset is read as a clock time in {'the time zone ' + tz if tz else 'the time zone of the recording'}.")
    n = counts.get("duplicates", 0)
    if n:
        notes.append(f"{n} answer{' is' if n == 1 else 's are'} in the recording already and {'is' if n == 1 else 'are'} not added twice.")
    return notes


def _preview(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match, existing, rows, replace_batch, overwrite) -> dict:
    decoded, table, survey_id, questions, m, facts = _prepare(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match)
    out: dict[str, Any] = {"encoding": decoded.encoding, "delimiter": table.delimiter, "header_row": table.header_row, "rows_in_file": len(table.rows),
                           "columns": _columns_info(table), "suggested": suggest_mapping(table.header, definition, table.delimiter), "mapping": None, "can_commit": False}
    if m is None:
        return out
    an = _analyse(decoded.text, questions, survey_id, m, table, facts)
    errors, total = _error_entries(an)
    selected_default = set(rows) if isinstance(rows, (list, tuple)) and all(type(x) is int for x in rows) else set(_default_selection(an))
    listed = []
    hidden = 0
    for r in an.rows:
        if r.state == "skipped" and r.reason in ("not_this_participant", "no_answers", "other_survey", "question_not_in_questionnaire"):
            continue
        if len(listed) >= MAX_LISTED_ROWS:
            hidden += 1
            continue
        item: dict[str, Any] = {"row": r.row, "state": r.state, "reason": r.reason, "match": r.match, "selected": r.row in selected_default, "t_ms": r.t_ms}
        item["answers"] = [{"q": a["q"], "v": a["v"], **({"skipped": True} if a["skipped"] else {})} for a in r.answers] if r.state == "ready" else []
        listed.append(item)
    ex = _existing(existing)
    refusal = None
    counts: dict[str, Any] = {"rows_in_file": len(table.rows), "rows_ready": sum(1 for r in an.rows if r.state == "ready"),
                              "rows_error": sum(1 for r in an.rows if r.state == "error"), "skipped": dict(an.skipped), "rows": 0, "answers": 0, "duplicates": 0,
                              "conflicts": 0, "removed": 0}
    conflicts: list[dict] = []
    try:
        plan = _plan(an, rows, ex, replace_batch, bool(overwrite))
        counts.update(plan.counts)
        conflicts = plan.conflicts
        can_commit = True
    except ImportRefused as e:
        refusal, can_commit = {"code": e.code, "message": e.message, "row": e.row, "column": e.column}, False
        if e.code == "after_twice":
            errors = errors[:MAX_ERRORS - 1] + [{"row": e.row, "column": e.column, "code": e.code, "message": e.message}]
            total += 1
    out.update(mapping=m.public(), batch=an.batch, rows=listed, rows_more=hidden, errors=errors, errors_total=total, counts=counts, conflicts=conflicts,
               earlier_imports=_earlier(ex, an.batch), notes=_notes(an, facts.offset_min, counts, _zone_name(tz)), time_zone=_zone_name(tz),
               can_commit=can_commit, refusal=refusal)
    return out


def _commit(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match, existing, rows, replace_batch, overwrite) -> dict:
    decoded, table, survey_id, questions, m, facts = _prepare(file, definition, mapping, start_ns, duration_ms, tz, offset_at, offset_min, participant_match)
    an = _analyse(decoded.text, questions, survey_id, m, table, facts)             # type: ignore[arg-type]
    plan = _plan(an, rows, _existing(existing), replace_batch, bool(overwrite))
    return {"set": plan.add, "remove": plan.remove, "batch": an.batch, "counts": plan.counts, "conflicts": plan.conflicts,
            "notes": _notes(an, facts.offset_min, plan.counts, _zone_name(tz)),
            "batch_info": {"batch": an.batch, "offset_min": facts.offset_min, "time_format": m.time_format, "time_zone": _zone_name(tz), "encoding": decoded.encoding,
                           "rows": plan.counts["rows"],
                           "answers": plan.counts["answers"]}}
