"""Tests of gazewake/survey_import.py: answers from a CSV file into a questionnaire (phase 5, stage 2). Pure functions: the files are generated here from
made-up values, nothing is read from disk, every expected number has its arithmetic beside it or comes from an independent oracle (the calendar module, a
hand-written rule for Central European summer time, a writer of the export format that shares no code with gazewake/survey.py).
Run:  python -I -B -X utf8 tests/test_survey_import.py"""
import ast
import calendar
import contextlib
import csv
import io
import json
import logging
import random
import re
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
from gazewake import survey, survey_import as si, survey_store  # noqa: E402
from gazewake import timeutil  # noqa: E402
from gazewake.survey_import import CellProblem, ImportRefused  # noqa: E402

NS = 1_000_000_000
MIN = 60 * NS


def epoch_ns(y, mo, d, h=0, mi=0, s=0, frac_ns=0) -> int:
    """Nanoseconds since 1970 of a UTC date and time, from the calendar module (independent of the code under test)."""
    return calendar.timegm((y, mo, d, h, mi, s)) * NS + frac_ns


def last_sunday(year: int, month: int) -> int:
    """The day of the month of the last Sunday (calendar.weekday: Monday = 0 ... Sunday = 6)."""
    last = calendar.monthrange(year, month)[1]
    return last - (calendar.weekday(year, month, last) + 1) % 7


def vienna_offset_s(utc_ns: int) -> int:
    """Independent oracle for Central European time: summer time (+2 h) from 01:00 UTC on the last Sunday of March to 01:00 UTC on the last Sunday of October."""
    year = time.gmtime(utc_ns // NS).tm_year
    t0 = epoch_ns(year, 3, last_sunday(year, 3), 1)
    t1 = epoch_ns(year, 10, last_sunday(year, 10), 1)
    return 7200 if t0 <= utc_ns < t1 else 3600


HAS_ICU = True
try:
    timeutil.utc_offset_s(epoch_ns(2027, 7, 20), "Europe/Vienna")
except Exception:                                       # noqa: BLE001 - a PC without the Windows time-zone library
    HAS_ICU = False

START = epoch_ns(2027, 7, 20, 12, 0, 0)                 # the recording starts at 12:00:00 UTC = 14:00:00 in Vienna (summer)
DURATION_MS = 3_600_000.0                               # one hour
FACTS = dict(start_ns=START, duration_ms=DURATION_MS, offset_at=vienna_offset_s)

DEF = {"id": "heat", "questions": [
    {"id": "comfort", "type": "scale", "when": "at", "min": -3, "max": 3, "text": "How warm is it now?"},
    {"id": "temp", "type": "number", "when": "at"},
    {"id": "place", "type": "choice", "when": "after", "choices": ["indoors", "-3 cold", "+2 warm", "outdoors"]},
    {"id": "tags", "type": "multi", "when": "after", "choices": ["shade", "-water", "trees"]},
    {"id": "note", "type": "text", "when": "after"},
    {"id": "rested", "type": "yesno", "when": "after"}]}
DEF2 = {"id": "heat2", "questions": [
    {"id": "temp", "type": "number", "when": "at", "low": 0, "high": 50},
    {"id": "note", "type": "text", "when": "after", "max_chars": 10},
    {"id": "tags", "type": "multi", "when": "after", "choices": ["shade", "trees", "water"]}]}
WIDE = {"layout": "wide", "columns": {"comfort": 3, "temp": 4, "place": 5, "note": 6}, "time_column": 2, "time_format": "auto", "participant_column": 1}
P07 = si.participant_matcher(("P07", None))


def make_csv(rows, delimiter=";", bom=False, newline="\r\n") -> str:
    out = io.StringIO()
    csv.writer(out, delimiter=delimiter, lineterminator=newline).writerows(rows)
    return ("\ufeff" if bom else "") + out.getvalue()


def run_commit(text, mapping=WIDE, definition=DEF, **kw):
    args = dict(FACTS, participant_match=P07)
    args.update(kw)
    return si.commit(text, definition, mapping, **args)


def run_preview(text, mapping=WIDE, definition=DEF, **kw):
    args = dict(FACTS, participant_match=P07)
    args.update(kw)
    return si.preview(text, definition, mapping, **args)


def refusal(fn, *a, **kw) -> ImportRefused:
    try:
        fn(*a, **kw)
    except ImportRefused as e:
        return e
    raise AssertionError("the import was not refused")


def problem(cell, offset_at=vienna_offset_s) -> str:
    try:
        si.parse_clock_ns(cell, offset_at)
    except CellProblem as e:
        return e.code
    raise AssertionError("the time was accepted")


# ================================================================================================ decoding
class Decoding(unittest.TestCase):
    def test_utf8_with_and_without_bom(self):
        plain = si.decode_upload("Zeit;Wert\r\n12:00;1\r\n".encode("utf-8"))
        self.assertEqual((plain.text, plain.encoding), ("Zeit;Wert\r\n12:00;1\r\n", "utf-8"))
        bom = si.decode_upload(b"\xef\xbb\xbf" + "Zeit;Wert\r\n12:00;1\r\n".encode("utf-8"))
        self.assertEqual((bom.text, bom.encoding), ("Zeit;Wert\r\n12:00;1\r\n", "utf-8"))

    def test_bom_has_an_effect_on_the_header(self):
        """A BOM left in the text would be part of the first title and no title would be recognised: look at what the importer makes of the first column."""
        data = b"\xef\xbb\xbf" + b'"time";"comfort"\r\n2027-07-20 14:01:00;1\r\n'          # a quoted first title: with the mark in front, the quotes would stay in the name
        p = si.preview(data, DEF)
        self.assertEqual([c["name"] for c in p["columns"]], ["time", "comfort"])
        self.assertEqual(p["suggested"]["time_column"], 1)
        self.assertEqual(p["suggested"]["columns"], {"comfort": 2})
        again = si.preview("\ufeff" + data.decode("utf-8-sig"), DEF)                        # the page decoded it and left the mark in
        self.assertEqual([c["name"] for c in again["columns"]], ["time", "comfort"])
        self.assertEqual(again["encoding"], "text")
        self.assertEqual(si.decode_upload(data).text[:6], '"time"')

    def test_windows_1252(self):
        text = "Ort;Anmerkung\r\nm\u00fcde \u00e4 \u00f6 \u00fc \u00df \u20ac\r\n"
        got = si.decode_upload(text.encode("cp1252"))
        self.assertEqual((got.text, got.encoding), (text, "windows-1252"))
        self.assertEqual(si.decode_upload(text.encode("utf-8")).encoding, "utf-8")           # the same text in UTF-8 is not taken for Windows-1252

    def test_undefined_windows_1252_byte_is_refused(self):
        for byte in (0x81, 0x8D, 0x8F, 0x90, 0x9D):                                       # the five bytes that Windows-1252 leaves undefined
            e = refusal(si.decode_upload, b"a;b\r\n" + bytes([byte]) + b";1\r\n")
            self.assertEqual(e.code, "file_encoding")

    def test_utf16_is_refused_even_when_nothing_else_looks_wrong(self):
        """Eight euro signs in UTF-16 are the bytes FF FE and AC 20 eight times: no NUL and no control character, so only the mark can tell."""
        self.assertEqual(refusal(si.decode_upload, ("\u20ac" * 8).encode("utf-16")).code, "file_utf16")             # FF FE then little-endian
        self.assertEqual(refusal(si.decode_upload, b"\xfe\xff\x20\xac\x20\xac").code, "file_utf16")               # FE FF then big-endian

    def test_binary_and_empty_and_big(self):
        self.assertEqual(refusal(si.decode_upload, b"PK\x03\x04\x00\x00\x00\x00 a workbook").code, "file_binary")
        self.assertEqual(refusal(si.decode_upload, b"a;b\r\n" + b"\x01" * 50).code, "file_binary")
        lone = b"a;b\r\n" + b"1;2\r\n" * 300                      # one NUL among a thousand characters: too few for the share of control characters
        self.assertEqual(refusal(si.decode_upload, lone + b"\x00").code, "file_binary")
        self.assertEqual(refusal(si.decode_upload, lone.decode() + "\x00").code, "file_binary")
        self.assertEqual(si.decode_upload(lone + b"\x07").encoding, "utf-8")                  # a single bell is a cell problem, not a binary file
        self.assertEqual(refusal(si.decode_upload, b"").code, "file_empty")
        self.assertEqual(refusal(si.decode_upload, b" \r\n\t\r\n").code, "file_empty")
        self.assertEqual(refusal(si.decode_upload, "\x00a;b").code, "file_binary")
        self.assertEqual(refusal(si.decode_upload, b"a" * (si.MAX_BYTES + 1)).code, "file_too_big")
        self.assertEqual(si.decode_upload(b"a" * si.MAX_BYTES).text, "a" * si.MAX_BYTES)       # exactly the limit is fine
        self.assertEqual(refusal(si.decode_upload, "\u00e4" * (si.MAX_BYTES // 2 + 1)).code, "file_too_big")        # the limit counts bytes, not characters
        self.assertEqual(refusal(si.decode_upload, 12345).code, "import_failed")

    def test_dos_end_of_file_mark_is_dropped(self):
        self.assertEqual(si.decode_upload(b"a;b\r\n1;2\r\n\x1a").text, "a;b\r\n1;2\r\n")


# ================================================================================================ reading the table
class Reading(unittest.TestCase):
    def test_delimiters(self):
        for text, delimiter in (("a,b,c\r\n1,2,3\r\n", ","), ("a;b;c\r\n1;2;3\r\n", ";"), ("a\tb\tc\r\n1\t2\t3\r\n", "\t"),
                                ("Zeit;Wert\r\n12:00;1,5\r\n", ";"),                                    # a decimal comma in the data: the header has none
                                ('a,b\r\n"x;y;z",2\r\n', ","),                                         # semicolons inside quotes
                                ("Wie warm, in Grad;Zeit\r\n5;12:00\r\n7;12:05\r\n", ";"),            # a comma in an unquoted title: the data decide
                                ("a\r\n1\r\n2\r\n", ",")):                                             # one column
            self.assertEqual(si.read_table(text).delimiter, delimiter, text)

    def test_row_numbers_count_records_not_lines(self):
        text = 'a;b\r\n1;"x\r\ny"\r\n3;oops\r\n'                       # line 1: header; lines 2-3: one record; line 4: the next record
        t = si.read_table(text)
        self.assertEqual([n for n, _ in t.rows], [2, 3])
        self.assertEqual(t.rows[0][1], ["1", "x\r\ny"])
        t = si.read_table("a;b\r\n\r\n1;2\r\n")                          # a blank row still counts, as in a spreadsheet
        self.assertEqual([n for n, _ in t.rows], [3])
        t = si.read_table("\r\n\r\na;b\r\n1;2\r\n")
        self.assertEqual((t.header_row, [n for n, _ in t.rows]), (3, [4]))

    def test_error_after_a_quoted_newline_names_the_record(self):
        text = make_csv([["P", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1\r\nsecond line"], ["P07", "2027-07-20 14:02:00", "9"]])
        p = run_preview(text, {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1})
        rows = {e["row"] for e in p["errors"]}
        self.assertIn(3, rows)                                           # the record number; the physical line of that row would be 4
        self.assertNotIn(4, rows)

    def test_csv_errors_become_a_plain_row_message(self):
        for text, row in (('a;b\r\n1;"unclosed\r\n2;3', 2), ('a;b\r\n"x"y;2\r\n', 2), ('a;b\r\n1;2\r\n3;"x\r\n', 3), ("a;b\r\n" + "x" * 140000 + ";2\r\n", 2)):
            e = refusal(si.read_table, text)
            self.assertEqual((e.code, e.row), ("csv_unreadable", row), text[:20])
            self.assertTrue(str(e).startswith(f"Row {row}: "))
            self.assertNotIn("x" * 20, str(e))

    def test_caps(self):
        ok = "a\r\n" + "1\r\n" * si.MAX_ROWS
        self.assertEqual(len(si.read_table(ok).rows), si.MAX_ROWS)
        self.assertEqual(refusal(si.read_table, ok + "1\r\n").code, "too_many_rows")
        wide_ok = ",".join(str(i) for i in range(si.MAX_COLUMNS)) + "\r\n1\r\n"
        self.assertEqual(len(si.read_table(wide_ok).header), si.MAX_COLUMNS)
        self.assertEqual(refusal(si.read_table, wide_ok.replace("\r\n", ",x\r\n", 1)).code, "too_many_columns")
        self.assertEqual(refusal(si.read_table, "\r\n \r\n").code, "file_empty")
        self.assertEqual(refusal(si.preview, "a;b\r\n", DEF).code, "no_rows")

    def test_a_row_with_more_cells_than_the_header_is_an_error_not_a_shift(self):
        text = make_csv([["P", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1", "extra"], ["P07", "2027-07-20 14:02:00", "2"]])
        p = run_preview(text, {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1})
        self.assertEqual([(e["row"], e["code"]) for e in p["errors"]], [(2, "row_too_wide")])
        self.assertEqual(p["counts"]["answers"], 1)


# ================================================================================================ numbers
class Numbers(unittest.TestCase):
    def comfort(self, *cells, delimiter=";"):
        rows = [["P", "Zeit", "Komfort", "Temp"]] + [["P07", f"2027-07-20 14:0{i}:00", c, t] for i, (c, t) in enumerate(cells, start=1)]
        return make_csv(rows, delimiter)

    def values(self, text, key="temp", col=4):
        m = {"layout": "wide", "columns": {key: col}, "time_column": 2, "participant_column": 1}
        return [(r["row"], a["v"]) for r in run_preview(text, m)["rows"] if r["state"] == "ready" for a in r["answers"]], run_preview(text, m)["errors"]

    def test_decimal_comma_with_semicolon(self):
        got, errors = self.values(self.comfort(("1", "31,5"), ("2", "0,123"), ("3", "30"), ("-1", "-2,25")))
        self.assertEqual((got, errors), ([(2, 31.5), (3, 0.123), (4, 30), (5, -2.25)], []))

    def test_decimal_point_with_comma(self):
        got, errors = self.values(self.comfort(("1", "31.5"), ("2", "0.123"), ("3", "-2.25e1"), ("0", ".5"), delimiter=","))
        self.assertEqual((got, errors), ([(2, 31.5), (3, 0.123), (4, -22.5), (5, 0.5)], []))

    def test_decimal_point_with_semicolon_is_fine_too(self):
        got, errors = self.values(self.comfort(("1", "31.5"), ("2", "30")))
        self.assertEqual((got, errors), ([(2, 31.5), (3, 30)], []))

    def test_a_comma_number_in_a_comma_file_is_not_a_guess(self):
        got, errors = self.values(self.comfort(("1", "3,5"), ("2", "4"), delimiter=","))          # quoted by the writer: 3,5 under a comma delimiter
        self.assertEqual(got, [(3, 4)])
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in errors], [(2, 4, "value_not_number")])

    def test_ambiguous_thousands_comma_is_refused_not_guessed(self):
        got, errors = self.values(self.comfort(("1", "1,234"), ("2", "5")))
        self.assertEqual(got, [(3, 5)])
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in errors], [(2, 4, "number_ambiguous_comma")])
        got, errors = self.values(self.comfort(("1", "1,234"), ("2", "12,5")))                  # one cell that can only be a decimal comma settles the column
        self.assertEqual((got, errors), ([(2, 1.234), (3, 12.5)], []))

    def test_mixed_marks_are_refused(self):
        got, errors = self.values(self.comfort(("1", "3.5"), ("2", "4,5"), ("3", "7")))
        self.assertEqual(got, [(4, 7)])
        self.assertEqual(sorted((e["row"], e["code"]) for e in errors), [(2, "number_marks_mixed"), (3, "number_marks_mixed")])

    def test_the_person_can_declare_the_decimal_mark(self):
        def vals(cells, decimal, delimiter=";"):
            m = {"layout": "wide", "columns": {"temp": 4}, "time_column": 2, "participant_column": 1, "decimal": decimal}
            p = run_preview(self.comfort(*cells, delimiter=delimiter), m)
            return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]
        self.assertEqual(vals([("1", "1,234"), ("1", "2,345")], "auto"), ([], ["number_ambiguous_comma"] * 2))     # undecided: refused
        self.assertEqual(vals([("1", "1,234"), ("1", "2,345")], "comma"), ([1.234, 2.345], []))                    # declared: a decimal comma
        self.assertEqual(vals([("1", "1,234"), ("1", "5")], "point"), ([5], ["value_not_number"]))                 # declared: a point (a comma is no number)
        self.assertEqual(vals([("1", "1,5"), ("1", "2.5")], "comma"), ([1.5], ["number_marks_mixed"]))             # declared comma, but a point in a cell
        self.assertEqual(vals([("1", "3,5")], "comma", delimiter=","), ([3.5], []))                                # a quoted '3,5' in a comma file, declared
        self.assertEqual(vals([("1", "3,5")], "auto", delimiter=","), ([], ["value_not_number"]))                  # not declared: a comma file has points
        for bad in ("decimal", "", None, 1, ["comma"]):
            m = {"layout": "wide", "columns": {"temp": 4}, "time_column": 2, "decimal": bad}
            self.assertEqual(refusal(run_preview, self.comfort(("1", "5")), m).code, "bad_mapping", bad)

    def test_text_that_python_would_still_read_as_a_number(self):
        for cell in ("1_000", "\u0663", "\uff13", "1e999999", "inf", "-inf", "infinity", "0x10", "1 000", "\u22123", "1.2.3", "1,2,3", "--3", "3-", "\u00bd"):
            got, errors = self.values(self.comfort(("1", cell)))
            self.assertEqual(got, [], cell)
            self.assertEqual(len(errors), 1, cell)
            self.assertIn(errors[0]["code"], ("value_not_number", "value_out_of_range", "number_ambiguous_comma"), cell)
        for cell in ("nan", "NaN", "n/a", "NA", "", "-", "--", "null", "none", "  "):             # the words for 'no value' are no answer, not an error
            self.assertEqual(self.values(self.comfort(("1", cell))), ([], []), cell)

    def test_scale_rules(self):
        m = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}
        def one(cell):
            p = run_preview(self.comfort((cell, "1")), m)
            return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]
        self.assertEqual(one("-3"), ([-3], []))                    # a vote of minus three stays minus three
        self.assertEqual(one("3.0"), ([3], []))
        self.assertEqual(one("3,0"), ([3], []))
        self.assertEqual(one("'-3"), ([-3], []))                   # the spreadsheet guard in front of a number is taken off
        self.assertEqual(one("2.5"), ([], ["value_not_whole"]))
        self.assertEqual(one("4"), ([], ["value_out_of_range"]))
        self.assertEqual(one("-4"), ([], ["value_out_of_range"]))
        self.assertEqual(one("abc"), ([], ["value_not_number"]))
        self.assertTrue(isinstance(one("3.0")[0][0], int))

    def test_number_bounds_and_size(self):
        m = {"layout": "wide", "columns": {"temp": 4}, "time_column": 2, "participant_column": 1}
        def one(cell):
            p = run_preview(self.comfort(("1", cell)), m, DEF2)
            return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]
        self.assertEqual(one("0"), ([0], []))
        self.assertEqual(one("50"), ([50], []))
        self.assertEqual(one("50,01"), ([], ["value_out_of_range"]))
        self.assertEqual(one("-0,1"), ([], ["value_out_of_range"]))
        self.assertEqual(one("9" * 40), ([], ["value_out_of_range"]))
        self.assertEqual(one("9" * 41), ([], ["value_not_number"]))
        self.assertEqual(one("1e9"), ([], ["value_out_of_range"]))                   # above the 50 of this question
        p = run_preview(self.comfort(("1", "1e9"), ("1", "1000000001")), {"layout": "wide", "columns": {"temp": 4}, "time_column": 2, "participant_column": 1})
        self.assertEqual([(a["v"]) for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [1000000000])      # 1e9 is the largest number
        self.assertEqual([e["code"] for e in p["errors"]], ["value_out_of_range"])


# ================================================================================================ times
class Times(unittest.TestCase):
    def test_closed_set_of_forms(self):
        want = epoch_ns(2027, 7, 20, 12, 1, 30)
        for cell in ("2027-07-20T14:01:30+02:00", "2027-07-20 14:01:30+02:00", "2027-07-20T12:01:30Z", "2027-07-20T12:01:30z", "2027-07-20T14:01:30+0200",
                     "2027-07-20T14:01:30+02", "2027-07-20 14:01:30", "2027-07-20T14:01:30", "2027/07/20 14:01:30", "20.07.2027 14:01:30", "20.07.2027, 14:01:30",
                     "2027-07-20T07:01:30-05:00", "  2027-07-20 14:01:30  "):
            self.assertEqual(si.parse_clock_ns(cell, vienna_offset_s), want, cell)
        self.assertEqual(si.parse_clock_ns("20.07.2027 14:01", vienna_offset_s), epoch_ns(2027, 7, 20, 12, 1))
        self.assertEqual(si.parse_clock_ns("2027-07-20 9:05", vienna_offset_s), epoch_ns(2027, 7, 20, 7, 5))
        self.assertEqual(si.parse_clock_ns("2027-01-20 14:01:30", vienna_offset_s), epoch_ns(2027, 1, 20, 13, 1, 30))            # winter: +1 h
        self.assertEqual(si.parse_clock_ns("2027-07-20 12:01:30.25", None, tz="UTC"), want + 250_000_000)
        self.assertEqual(si.parse_clock_ns("2027-07-20 12:01:30,5", None, tz="UTC"), want + 500_000_000)
        self.assertEqual(si.parse_clock_ns("2027-07-20 12:01:30.123456789", None, tz="UTC"), want + 123456789)        # nine digits: nanoseconds, exact
        self.assertEqual(problem("2027-07-20 12:01:30.1234567891"), "time_unreadable")                             # ten digits are no time

    def test_ambiguous_forms_are_refused_and_their_unambiguous_sibling_is_not(self):
        for cell in ("03.04.05", "03.04.05 12:00", "3.4.05", "3-4-05", "03/04/05", "20.07.27 14:30", "04/05/2027 10:00", "13/05/2027 10:00", "1/2/2027"):
            self.assertEqual(problem(cell), "time_ambiguous", cell)
        self.assertEqual(si.parse_clock_ns("03.04.2005 12:00", None, tz="UTC"), epoch_ns(2005, 4, 3, 12))         # with four digits for the year it is clear
        self.assertEqual(si.parse_clock_ns("2005-04-03 12:00", None, tz="UTC"), epoch_ns(2005, 4, 3, 12))

    def test_other_refusals(self):
        self.assertEqual(problem(""), "time_empty")
        self.assertEqual(problem("   "), "time_empty")
        for cell in ("1784548890", "1784548890,5", "12.5", "-3"):
            self.assertEqual(problem(cell), "time_needs_unit", cell)
        for cell in ("14:30", "9:05:10"):
            self.assertEqual(problem(cell), "time_needs_date", cell)
        for cell in ("2027-07-20", "20.07.2027", "yesterday", "2027-07-20 14", "2027-07-20 14:30 CEST", "2027-07-20 14:30:00 +02:00", "x" * 49, "2027-7-20 14:30",
                     "\uff12\uff10\uff12\uff17-07-20 14:30", "\u0662\u0660\u0662\u0667-07-20 14:30", "2027-07-20 14:3\u0660"):
            self.assertEqual(problem(cell), "time_unreadable", cell)
        for cell in ("2027-02-30 10:00", "2027-13-01 10:00", "2027-07-20 24:00", "2027-07-20 12:60", "2027-07-20 12:00:60", "2027-00-10 10:00", "29.02.2027 10:00"):
            self.assertEqual(problem(cell), "time_invalid", cell)
        for cell in ("1969-12-31 23:59", "2101-01-01 00:00", "0000-01-01 00:00", "9999-12-31 23:59"):
            self.assertEqual(problem(cell), "time_out_of_range", cell)
        for cell in ("2027-07-20 14:00+19:00", "2027-07-20 14:00+02:60", "2027-07-20 14:00-19:30"):
            self.assertEqual(problem(cell), "time_offset_unusable", cell)
        self.assertEqual(si.parse_clock_ns("2027-07-20 14:00+18:00", None), epoch_ns(2027, 7, 19, 20))              # the largest offset in use is fine
        self.assertEqual(si.parse_clock_ns("1970-01-01 00:00", None, tz="UTC"), 0)
        self.assertEqual(si.parse_clock_ns("2100-12-31 23:59:59", None, tz="UTC"), epoch_ns(2100, 12, 31, 23, 59, 59))

    def test_the_night_the_clocks_go_forward(self):
        """2026: summer time starts at 01:00 UTC on Sunday 29 March: 02:00:00 to 02:59:59 on the wall never happens."""
        self.assertEqual(si.parse_clock_ns("2026-03-29 01:59:59", vienna_offset_s), epoch_ns(2026, 3, 29, 0, 59, 59))      # still winter time (+1 h)
        self.assertEqual(problem("2026-03-29 02:00:00"), "time_dst_gap")
        self.assertEqual(problem("2026-03-29 02:30:00"), "time_dst_gap")
        self.assertEqual(problem("2026-03-29 02:59:59"), "time_dst_gap")
        self.assertEqual(si.parse_clock_ns("2026-03-29 03:00:00", vienna_offset_s), epoch_ns(2026, 3, 29, 1, 0, 0))         # summer time (+2 h)
        self.assertEqual(problem("2027-03-28 02:30:00"), "time_dst_gap")                                                    # 2027: the last Sunday of March is the 28th
        self.assertEqual(si.parse_clock_ns("2027-03-28 03:00:00", vienna_offset_s), epoch_ns(2027, 3, 28, 1))
        self.assertEqual(si.parse_clock_ns("2026-03-29 02:30:00+01:00", vienna_offset_s), epoch_ns(2026, 3, 29, 1, 30))     # a time with its own offset is exact: never refused

    def test_the_night_the_clocks_go_back(self):
        """2026: summer time ends at 01:00 UTC on Sunday 25 October: 02:00:00 to 02:59:59 on the wall happens twice."""
        self.assertEqual(si.parse_clock_ns("2026-10-25 01:59:59", vienna_offset_s), epoch_ns(2026, 10, 24, 23, 59, 59))     # summer time (+2 h)
        self.assertEqual(problem("2026-10-25 02:00:00"), "time_dst_repeated")
        self.assertEqual(problem("2026-10-25 02:30:00"), "time_dst_repeated")
        self.assertEqual(problem("2026-10-25 02:59:59"), "time_dst_repeated")
        self.assertEqual(si.parse_clock_ns("2026-10-25 03:00:00", vienna_offset_s), epoch_ns(2026, 10, 25, 2))              # winter time (+1 h)
        self.assertEqual(problem("2027-10-31 02:30:00"), "time_dst_repeated")                                               # 2027: the 31st
        self.assertEqual(si.parse_clock_ns("2027-10-31 03:00:00", vienna_offset_s), epoch_ns(2027, 10, 31, 2))
        self.assertEqual(si.parse_clock_ns("2026-10-25 02:30:00+02:00", vienna_offset_s), epoch_ns(2026, 10, 25, 0, 30))    # the two readings, told apart by their offset
        self.assertEqual(si.parse_clock_ns("2026-10-25 02:30:00+01:00", vienna_offset_s), epoch_ns(2026, 10, 25, 1, 30))

    def test_a_zone_without_clock_changes_never_refuses(self):
        for cell, expect in (("2026-03-29 02:30:00", epoch_ns(2026, 3, 29, 1, 30)), ("2026-10-25 02:30:00", epoch_ns(2026, 10, 25, 1, 30))):          # always +1 h
            self.assertEqual(si.parse_clock_ns(cell, lambda ns: 3600), expect)

    @unittest.skipUnless(HAS_ICU, "this PC has no time-zone rules (icu.dll)")
    def test_the_real_time_zone_rules_agree_with_the_hand_rule(self):
        for cell, code in (("2026-03-29 02:30:00", "time_dst_gap"), ("2026-10-25 02:30:00", "time_dst_repeated")):
            with self.assertRaises(CellProblem) as cm:
                si.parse_clock_ns(cell, tz="Europe/Vienna")
            self.assertEqual(cm.exception.code, code)
        for cell, expect in (("2026-03-29 01:59:59", epoch_ns(2026, 3, 29, 0, 59, 59)), ("2026-03-29 03:00:00", epoch_ns(2026, 3, 29, 1)),
                             ("2026-10-25 01:59:59", epoch_ns(2026, 10, 24, 23, 59, 59)), ("2026-10-25 03:00:00", epoch_ns(2026, 10, 25, 2)),
                             ("2027-07-20 14:01:30", epoch_ns(2027, 7, 20, 12, 1, 30)), ("2027-01-20 14:01:30", epoch_ns(2027, 1, 20, 13, 1, 30))):
            self.assertEqual(si.parse_clock_ns(cell, tz="Europe/Vienna"), expect, cell)

    def test_offset_is_applied_after_the_clock_time_is_made_exact(self):
        """The recording starts at 23:00 UTC on 24 October 2026 (01:00 summer time). 01:30 on the wall is 23:30 UTC; 02:30 on the wall is a repeated hour."""
        start = epoch_ns(2026, 10, 24, 23)
        text = make_csv([["Zeit", "Komfort"], ["2026-10-25 01:30:00", "1"]])
        m = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}
        two_hours = 7_200_000.0
        c = si.commit(text, DEF, m, start_ns=start, duration_ms=two_hours, offset_at=vienna_offset_s, offset_min=60)
        self.assertEqual((c["set"][0]["t_file_ms"], c["set"][0]["t_ms"]), (1_800_000.0, 5_400_000.0))                       # 30 minutes in; 90 minutes after the shift
        # if the shift were added to the wall time first, 02:30 would be a repeated hour and be refused; and 03:30 would look like fine:
        bad = make_csv([["Zeit", "Komfort"], ["2026-10-25 02:30:00", "1"]])
        p = si.preview(bad, DEF, m, start_ns=start, duration_ms=two_hours, offset_at=vienna_offset_s, offset_min=60)
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(2, 1, "time_dst_repeated")])
        # 00:30 on the wall is 22:30 UTC, half an hour BEFORE the start; a shift of two hours brings it 90 minutes in (the range is checked after the shift)
        early = si.commit(make_csv([["Zeit", "Komfort"], ["2026-10-25 00:30:00", "1"]]), DEF, m, start_ns=start, duration_ms=two_hours, offset_at=vienna_offset_s,
                          offset_min=120)["set"][0]
        self.assertEqual((early["t_file_ms"], early["t_ms"]), (-1_800_000.0, 5_400_000.0))
        none = si.preview(make_csv([["Zeit", "Komfort"], ["2026-10-25 00:30:00", "1"]]), DEF, m, start_ns=start, duration_ms=two_hours, offset_at=vienna_offset_s)
        self.assertEqual([(r["state"], r["reason"]) for r in none["rows"]], [("skipped", "outside_recording")])

    def test_numeric_time_formats(self):
        base = START // NS
        def at(cells, fmt, delimiter=";", decimal="auto", **kw):
            rows = [["Zeit", "Komfort"]] + [[c, "1"] for c in cells]
            return si.commit(make_csv(rows, delimiter), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1, "time_format": fmt, "decimal": decimal},
                             **dict(FACTS, **kw))
        self.assertEqual([r["t_ms"] for r in at([str(base + 90)], "unix_s")["set"]], [90000.0])
        self.assertEqual([r["t_ms"] for r in at([str(base * 1000 + 90500)], "unix_ms")["set"]], [90500.0])
        self.assertEqual([r["t_ms"] for r in at([f"{base + 90},5"], "unix_s")["set"]], [90500.0])                       # a decimal comma in a semicolon file
        self.assertEqual([r["t_ms"] for r in at([f"{base + 90}.5"], "unix_s", ",")["set"]], [90500.0])
        self.assertEqual([r["t_ms"] for r in at(["12,345", "0,5"], "video_s")["set"]], [12345.0, 500.0])
        self.assertEqual([r["t_ms"] for r in at(["12.345"], "video_s", ",")["set"]], [12345.0])
        self.assertEqual([r["t_file_ms"] for r in at(["12,345"], "video_s", decimal="comma")["set"]], [12345.0])
        self.assertEqual(refusal(at, ["12,345"], "video_s").code, "nothing_to_import")                                 # alone, '12,345' could be 12345: the column is refused
        e = refusal(at, ["-1"], "video_s")                                                                               # before the start: nothing to import
        self.assertEqual(e.code, "nothing_to_import")
        p = si.preview(make_csv([["Zeit", "Komfort"], ["-1", "1"], ["99999", "1"]]), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1,
                                                                                    "time_format": "video_s"}, **FACTS)
        self.assertEqual([(r["row"], r["state"], r["reason"]) for r in p["rows"]], [(2, "skipped", "outside_recording"), (3, "skipped", "outside_recording")])
        p = si.preview(make_csv([["Zeit", "Komfort"], ["99999999999", "1"]]), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1,
                                                                                  "time_format": "unix_s"}, **FACTS)
        self.assertEqual([e["code"] for e in p["errors"]], ["time_out_of_range"])
        p = si.preview(make_csv([["Zeit", "Komfort"], ["1784548890", "1"]]), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1,
                                                                                 "time_format": "auto"}, **FACTS)
        self.assertEqual([e["code"] for e in p["errors"]], ["time_needs_unit"])                                         # a bare number is never guessed

    def test_a_shift_does_not_apply_to_video_time(self):
        m = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1, "time_format": "video_s"}
        self.assertEqual(refusal(si.commit, make_csv([["Zeit", "Komfort"], ["12", "1"]]), DEF, m, offset_min=5, **FACTS).code, "offset_not_for_video_time")
        clock = dict(m, time_format="auto")
        text = make_csv([["Zeit", "Komfort"], ["2027-07-20 14:01:00", "1"]])
        for bad in (si.MAX_OFFSET_MIN + 1, -si.MAX_OFFSET_MIN - 1, 1.5, "5", True, [5]):
            self.assertEqual(refusal(si.commit, text, DEF, clock, offset_min=bad, **FACTS).code, "offset_out_of_range", bad)
        for good in (None, 0, si.MAX_OFFSET_MIN, -si.MAX_OFFSET_MIN):                                # the largest shifts are fine (here they move the row out of the recording)
            p = si.preview(text, DEF, clock, offset_min=good, **FACTS)
            self.assertEqual(p["mapping"]["layout"], "wide")
        self.assertEqual(si.commit(text, DEF, clock, offset_min=-1, **FACTS)["set"][0]["t_ms"], 0.0)                 # 14:01 minus one minute = the start

    def test_zone_failure_is_one_plain_refusal_without_the_cause(self):
        sentinel = "ZONE_SENTINEL_5530"
        def broken(ns):
            raise RuntimeError(sentinel)
        e = refusal(si.commit, make_csv([["Zeit", "Komfort"], ["2027-07-20 14:01:00", "1"]]), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1},
                    start_ns=START, duration_ms=DURATION_MS, offset_at=broken)
        self.assertEqual(e.code, "time_zone_unavailable")
        self.assertNotIn(sentinel, str(e) + repr(e))
        self.assertIsNone(e.__context__)
        e = refusal(si.commit, make_csv([["Zeit", "Komfort"], ["2027-07-20 14:01:00", "1"]]), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1},
                    start_ns=START, duration_ms=DURATION_MS, tz="Not/AZone")
        self.assertEqual(e.code, "time_zone_unavailable")
        # a time with its own offset needs no zone rules at all
        ok = si.commit(make_csv([["Zeit", "Komfort"], ["2027-07-20T14:01:00+02:00", "1"]]), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1},
                       start_ns=START, duration_ms=DURATION_MS, offset_at=broken)
        self.assertEqual(ok["set"][0]["t_ms"], 60000.0)

    def test_missing_recording_facts(self):
        text = make_csv([["Zeit", "Komfort"], ["2027-07-20 14:01:00", "1"]])
        m = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}
        self.assertEqual(refusal(si.commit, text, DEF, m, duration_ms=DURATION_MS, offset_at=vienna_offset_s).code, "recording_unknown")
        self.assertEqual(refusal(si.commit, text, DEF, m, start_ns=START, offset_at=vienna_offset_s).code, "recording_unknown")
        self.assertEqual(refusal(si.commit, text, DEF, m, start_ns="x", duration_ms=1.0).code, "recording_unknown")
        # video time needs no start
        self.assertEqual(si.commit(make_csv([["Zeit", "Komfort"], ["5", "1"]]), DEF, dict(m, time_format="video_s"), duration_ms=DURATION_MS)["set"][0]["t_ms"], 5000.0)


# ================================================================================================ participants
class Participants(unittest.TestCase):
    def test_matcher_compares_the_whole_number(self):
        match = si.participant_matcher(("P07", None))
        for cell in ("P07", "p7", "7", "007", " P 7 ", "P-7", "p_07", "P#7", "0007"):
            self.assertIs(match(cell), True, cell)
        for cell in ("P17", "17", "P70", "P0", "0", "P107", "8", "P1007"):
            self.assertIs(match(cell), False, cell)                                       # never a part of the text: '7' is inside 'P17' and 'P70'
        for cell in ("", "  ", "Anna", "7a", "P07 b", "P7.5", "P", "-7", "\u0667", "P12345", "7" * 40):
            self.assertIsNone(match(cell), cell)
        self.assertIsNone(si.participant_matcher(None)("P07"))
        self.assertIs(si.participant_matcher(("p7", None))("P07"), True)
        self.assertIsNone(si.participant_matcher(("Anna", None))("7"))
        self.assertIsNone(si.participant_matcher(("P07", None))(None))

    def test_preview_states(self):
        text = make_csv([["Wer", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1"], ["P17", "2027-07-20 14:02:00", "x"], ["", "2027-07-20 14:03:00", "2"],
                         ["Anna", "2027-07-20 14:04:00", "3"], ["7", "2027-07-20 14:05:00", "-1"]])
        m = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}
        p = run_preview(text, m)
        self.assertEqual([(r["row"], r["match"], r["state"], r["selected"]) for r in p["rows"]],
                         [(2, "yes", "ready", True), (4, "unknown", "ready", False), (5, "unknown", "ready", False), (6, "yes", "ready", True)])
        self.assertEqual(p["counts"]["skipped"], {"not_this_participant": 1})                  # the row of participant 17 is not even read: its 'x' is no error
        self.assertEqual(p["errors"], [])
        self.assertEqual(p["counts"]["answers"], 2)
        self.assertEqual(sorted({r["q"] for r in run_commit(text, m)["set"]}), ["comfort"])
        chosen = run_commit(text, m, rows=[2, 4, 5])                                          # the person may choose the rows of unknown participants
        self.assertEqual([r["v"] for r in chosen["set"]], [1, 2, 3])
        self.assertEqual(refusal(run_commit, text, m, rows=[3]).code, "row_not_importable")   # the other participant's row cannot be chosen

    def test_no_participant_column_means_every_row(self):
        text = make_csv([["Zeit", "Komfort"], ["2027-07-20 14:01:00", "1"], ["2027-07-20 14:02:00", "2"]])
        c = si.commit(text, DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}, **FACTS)
        self.assertEqual([r["v"] for r in c["set"]], [1, 2])

    def test_a_participant_function_that_misbehaves_means_unknown(self):
        text = make_csv([["Wer", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1"]])
        m = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}
        def boom(cell):
            raise ValueError(cell)
        for fn in (boom, lambda c: "yes", lambda c: 1, lambda c: None, None):
            p = run_preview(text, m, participant_match=fn)
            self.assertEqual([(r["match"], r["selected"]) for r in p["rows"]], [("unknown", False)])
        self.assertEqual(refusal(run_preview, text, m, participant_match="P07").code, "bad_mapping")


# ================================================================================================ the import of a wide file
WIDE_TEXT = make_csv([
    ["Teilnehmer", "Zeit", "Komfort", "Temperatur", "Ort", "Notiz"],
    ["P07", "2027-07-20 14:01:30", "-2", "31,5", "outdoors", "nice\nshade"],            # row 2 (the cell with the line break is still one record)
    ["P08", "2027-07-20 14:02:30", "x", "30,0", "mars", "?"],                            # row 3: another participant; its bad cells are never read
    ["P07", "2027-07-20 14:05:00", "3", "33,25", "", ""],                                # row 4
    ["P07", "2027-07-20 15:30:00", "1", "30,0", "", ""],                                 # row 5: 90 minutes in, the recording lasts 60
    ["P07", "2027-07-20 14:07:00", "5", "31,0", "", ""],                                 # row 6: 5 is not on the scale -3 to 3
    ["P07", "2027-07-20 14:08:00", "", "", "", ""]])                                     # row 7: nothing to import


class WideImport(unittest.TestCase):
    def test_semicolon_decimal_comma_quoted_newline_end_to_end(self):
        c = run_commit(WIDE_TEXT)
        b = c["batch"]
        self.assertEqual(c["set"], [
            {"q": "comfort", "t_ms": 90000.0, "v": -2, "src": "import", "batch": b, "t_file_ms": 90000.0},        # 14:01:30 Vienna = 12:01:30 UTC = 90 s after 12:00
            {"q": "temp", "t_ms": 90000.0, "v": 31.5, "src": "import", "batch": b, "t_file_ms": 90000.0},
            {"q": "place", "t_ms": None, "v": "outdoors", "src": "import", "batch": b, "t_file_ms": None},
            {"q": "note", "t_ms": None, "v": "nice\nshade", "src": "import", "batch": b, "t_file_ms": None},
            {"q": "comfort", "t_ms": 300000.0, "v": 3, "src": "import", "batch": b, "t_file_ms": 300000.0},       # 14:05:00 = 5 minutes
            {"q": "temp", "t_ms": 300000.0, "v": 33.25, "src": "import", "batch": b, "t_file_ms": 300000.0}])
        self.assertEqual(c["remove"], [])
        self.assertEqual(c["counts"], {"rows": 2, "answers": 6, "duplicates": 0, "conflicts": 0, "removed": 0})
        self.assertEqual(c["batch_info"]["offset_min"], 0)
        self.assertTrue(re.fullmatch(r"i[0-9a-f]{7}", b))

    def test_preview_of_the_same_file(self):
        p = run_preview(WIDE_TEXT)
        self.assertEqual((p["encoding"], p["delimiter"], p["header_row"], p["rows_in_file"]), ("text", ";", 1, 6))
        self.assertEqual([(r["row"], r["state"], r["reason"]) for r in p["rows"]],
                         [(2, "ready", None), (4, "ready", None), (5, "skipped", "outside_recording"), (6, "error", "value_out_of_range")])
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(6, 3, "value_out_of_range")])
        self.assertEqual(p["errors"][0]["message"], "Row 6, column 3: the number is outside the range that the question allows.")
        self.assertEqual(p["errors_total"], 1)
        self.assertEqual(p["counts"]["skipped"], {"not_this_participant": 1, "outside_recording": 1, "no_answers": 1})
        self.assertEqual((p["counts"]["rows_ready"], p["counts"]["rows_error"], p["counts"]["answers"]), (2, 1, 6))
        self.assertTrue(p["can_commit"])
        self.assertIsNone(p["refusal"])
        self.assertEqual(p["mapping"]["columns"], {"comfort": 3, "temp": 4, "place": 5, "note": 6})
        self.assertEqual([c["kind"] for c in p["columns"]], ["text", "text", "text", "number", "text", "text"])        # (the 'x' of the other participant makes the third column text)
        self.assertIn("1 row belongs to another participant and is left out.", p["notes"])
        self.assertIn("1 row has a time outside the recording and is left out.", p["notes"])
        self.assertEqual(run_commit(WIDE_TEXT)["batch"], p["batch"])

    def test_the_sentences_built_from_the_file_pass_the_wording_lint(self):
        """The notes are made in the code, from counts: every branch (one row, several rows, a shift, duplicates, the zone) is driven and linted."""
        plural = make_csv([["Wer", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1"], ["P08", "2027-07-20 14:02:00", "1"], ["P09", "2027-07-20 14:03:00", "1"],
                           ["P07", "2027-07-20 16:01:00", "1"], ["P07", "2027-07-20 17:01:00", "1"],
                           ["P07", "2027-07-20 14:05:00", "2"]])
        m = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}
        have = [{"id": "e1", "q": "comfort", "t_ms": 60000.0, "v": 1}]
        notes = []
        for text, kw in ((WIDE_TEXT, dict(tz="Europe/Vienna")), (WIDE_TEXT, dict(offset_min=5)), (plural, dict(existing=have)), (plural, dict(offset_min=-1))):
            args = dict(FACTS, participant_match=P07)
            args.update(kw)
            mapping = WIDE if text is WIDE_TEXT else m
            p = si.preview(text, DEF, mapping, **args)
            notes += p["notes"]
            if p["can_commit"]:
                notes += si.commit(text, DEF, mapping, **args)["notes"]
        joined = " | ".join(notes)
        for part in ("1 row belongs to another participant and is left out.", "1 row has a time outside the recording and is left out.", "2 rows belong to other participants and are left out.",
                     "2 rows have a time outside the recording and are left out.", "Times are used as the file wrote them. They can be off", "moved by 5 minutes",
                     "moved by -1 minutes", "1 answer is in the recording already and is not added twice.", "A time without a UTC offset is read as a clock time in the time zone Europe/Vienna."):
            self.assertIn(part, joined)
        self.assertEqual(contract.check_wording(notes, where="notes"), [])
        self.assertEqual(contract.check_wording([e["message"] for e in si.preview(WIDE_TEXT, DEF, WIDE, **dict(FACTS, participant_match=P07))["errors"]], where="errors"), [])

    def test_the_time_zone_is_named_and_a_strange_one_is_not(self):
        p = run_preview(WIDE_TEXT, tz="Europe/Vienna")
        self.assertEqual(p["time_zone"], "Europe/Vienna")
        self.assertEqual(run_commit(WIDE_TEXT, tz="Europe/Vienna")["batch_info"]["time_zone"], "Europe/Vienna")
        p = run_preview(WIDE_TEXT, tz="x y; DROP TABLE")
        self.assertEqual(p["time_zone"], "")
        self.assertTrue(any("the time zone of the recording" in n for n in p["notes"]))
        self.assertNotIn("DROP", json.dumps(p))
        p = run_preview(make_csv([["Wer", "Zeit", "Komfort"], ["P07", "2027-07-20T14:01:00+02:00", "1"]]), {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2,
                                                                                                           "participant_column": 1, "time_format": "video_s"})
        self.assertFalse(any("UTC offset" in n for n in p["notes"]))

    def test_preview_without_a_mapping_gives_the_file_and_a_suggestion(self):
        p = si.preview(WIDE_TEXT, DEF)
        self.assertEqual((p["mapping"], p["can_commit"], p["delimiter"], p["rows_in_file"]), (None, False, ";", 6))
        self.assertNotIn("rows", p)
        # 'Teilnehmer' and 'Zeit' are known titles; the German titles of the questions are not the ids or the texts of the questionnaire
        self.assertEqual(p["suggested"], {"layout": "wide", "columns": {}, "time_column": 2, "time_format": "auto", "participant_column": 1, "decimal": "auto"})

    def test_rows_chosen_by_number(self):
        c = run_commit(WIDE_TEXT, rows=[4])
        self.assertEqual([(r["q"], r["v"]) for r in c["set"]], [("comfort", 3), ("temp", 33.25)])
        self.assertEqual(refusal(run_commit, WIDE_TEXT, rows=[6]).code, "row_not_importable")           # an error row
        self.assertEqual(refusal(run_commit, WIDE_TEXT, rows=[5]).code, "row_not_importable")           # a skipped row
        self.assertEqual(refusal(run_commit, WIDE_TEXT, rows=[99]).code, "row_not_importable")
        self.assertEqual(refusal(run_commit, WIDE_TEXT, rows=[]).code, "nothing_to_import")
        for bad in ("2", [True], [1.5], ["2"], [None], {"2": 1}, 2):
            self.assertEqual(refusal(run_commit, WIDE_TEXT, rows=bad).code, "bad_mapping", bad)
        e = refusal(run_commit, WIDE_TEXT, rows=[6])
        self.assertEqual((e.row, str(e)), (6, "Row 6: the row cannot be imported. Choose only rows that the preview shows as ready."))

    def test_after_questions_asked_once(self):
        head = ["P", "Zeit", "Ort", "Komfort"]
        t = make_csv([head, ["P07", "2027-07-20 14:01:00", "indoors", "1"], ["P07", "2027-07-20 14:02:00", "indoors", "2"], ["P07", "2027-07-20 14:03:00", "outdoors", "3"]])
        m = {"layout": "wide", "columns": {"place": 3, "comfort": 4}, "time_column": 2, "participant_column": 1}
        e = refusal(run_commit, t, m)
        self.assertEqual((e.code, e.row, e.column), ("after_twice", 4, 3))                      # the third row says something else about the same once-only question
        p = run_preview(t, m)
        self.assertFalse(p["can_commit"])
        self.assertEqual(p["refusal"]["code"], "after_twice")
        self.assertIn((4, 3, "after_twice"), [(x["row"], x["column"], x["code"]) for x in p["errors"]])
        c = run_commit(t, m, rows=[2, 3])                                                      # two rows that agree: one answer, the other counted as a duplicate
        self.assertEqual([(r["q"], r["v"]) for r in c["set"]], [("comfort", 1), ("place", "indoors"), ("comfort", 2)])      # by row, then in the order of the questionnaire
        self.assertEqual(c["counts"]["duplicates"], 1)

    def test_time_is_only_read_for_rows_that_need_it(self):
        t = make_csv([["P", "Zeit", "Ort"], ["P07", "nonsense", "indoors"]])
        c = run_commit(t, {"layout": "wide", "columns": {"place": 3}, "time_column": 2, "participant_column": 1})
        self.assertEqual([(r["q"], r["v"], r["t_ms"]) for r in c["set"]], [("place", "indoors", None)])
        t = make_csv([["P", "Zeit", "Komfort"], ["P07", "nonsense", "1"]])
        p = run_preview(t, {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1})
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(2, 2, "time_unreadable")])
        self.assertEqual(refusal(run_commit, t, {"layout": "wide", "columns": {"comfort": 3}, "participant_column": 1}).code, "time_column_needed")

    def test_choice_multi_and_text(self):
        t = make_csv([["Z", "Ort", "Merkmale", "Notiz"],
                      ["2027-07-20 14:01:00", "-3 cold", "shade; -water", "=1+1"],
                      ["2027-07-20 14:02:00", "'+2 warm", "'-water;trees", "'=cmd"],
                      ["2027-07-20 14:03:00", "OUTDOORS", "trees", "x"],
                      ["2027-07-20 14:04:00", "n/a", "", ""]])
        m = {"layout": "wide", "columns": {"place": 2, "tags": 3, "note": 4}, "time_column": 1}
        p = si.preview(t, DEF, m, **FACTS)
        self.assertEqual([(r["row"], [(a["q"], a["v"]) for a in r["answers"]]) for r in p["rows"] if r["state"] == "ready"],
                         [(2, [("place", "-3 cold"), ("tags", ["shade", "-water"]), ("note", "=1+1")]),
                          (3, [("place", "+2 warm"), ("tags", ["-water", "trees"]), ("note", "=cmd")]),                # the apostrophe in front of the first label is the guard
                          (4, [("place", "outdoors"), ("tags", ["trees"]), ("note", "x")])])
        # these are rows 2, 3 and 4 asking the same once-only questions: the preview says so, and one row can be chosen
        self.assertEqual(p["refusal"]["code"], "after_twice")
        for n, expect in ((2, ["-3 cold", ["shade", "-water"], "=1+1"]), (3, ["+2 warm", ["-water", "trees"], "=cmd"])):
            self.assertEqual([r["v"] for r in si.commit(t, DEF, m, rows=[n], **FACTS)["set"]], expect)

    def test_choice_errors_do_not_name_the_cell(self):
        t = make_csv([["Z", "Ort", "Merkmale"], ["2027-07-20 14:01:00", "mars", "shade;shade"], ["2027-07-20 14:02:00", "indoors", "shade;moon"]])
        p = si.preview(t, DEF, {"layout": "wide", "columns": {"place": 2, "tags": 3}, "time_column": 1}, **FACTS)
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(2, 2, "value_unknown_choice"), (2, 3, "value_choice_twice"), (3, 3, "value_unknown_choice")])

    def test_a_choice_must_be_a_label_not_a_part_of_one(self):
        d = {"id": "x", "questions": [{"id": "c", "type": "choice", "when": "after", "choices": ["indoors", "Hot", "hot", "very cold"]},
                                      {"id": "m", "type": "multi", "when": "after", "choices": ["a", "b"]}]}
        def one(cell, q="c", col=2):
            p = si.preview(make_csv([["Z", "C"], ["2027-07-20 14:01:00", cell]]), d, {"layout": "wide", "columns": {q: col}, "time_column": 1}, **FACTS)
            return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]
        self.assertEqual(one("indoors"), (["indoors"], []))
        self.assertEqual(one("INDOORS"), (["indoors"], []))                           # the one label that equals it ignoring capitals
        self.assertEqual(one("indoor"), ([], ["value_unknown_choice"]))               # a part of a label is no label
        self.assertEqual(one("door"), ([], ["value_unknown_choice"]))
        self.assertEqual(one("cold"), ([], ["value_unknown_choice"]))
        self.assertEqual(one("hot"), (["hot"], []))                                   # exact beats the other spelling
        self.assertEqual(one("Hot"), (["Hot"], []))
        self.assertEqual(one("HOT"), ([], ["value_unknown_choice"]))                  # two labels equal ignoring capitals: not unique, not guessed
        self.assertEqual(one("a;b", "m"), ([["a", "b"]], []))
        self.assertEqual(one("a;", "m"), ([["a"]], []))
        self.assertEqual(one("ab", "m"), ([], ["value_unknown_choice"]))

    def test_yes_no(self):
        def one(cell):
            p = si.preview(make_csv([["Z", "R"], ["2027-07-20 14:01:00", cell]]), DEF, {"layout": "wide", "columns": {"rested": 2}, "time_column": 1}, **FACTS)
            return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]
        for cell in ("yes", "Yes", "YES", " y ", "true", "1", "ja", "j"):
            self.assertEqual(one(cell), ([True], []), cell)
        for cell in ("no", "No", "n", "false", "0", "nein"):
            self.assertEqual(one(cell), ([False], []), cell)
        for cell in ("maybe", "2", "yes;no", "yess", "\u00e4"):
            self.assertEqual(one(cell), ([], ["value_not_yesno"]), cell)
        for cell in ("", "  ", "n/a", "nan", "-", "null"):
            self.assertEqual(one(cell), ([], []), cell)                                   # no answer at all
        self.assertIs(one("yes")[0][0], True)                                             # a bool, not the number 1

    def test_multi_is_kept_in_the_order_of_the_choices(self):
        p = si.preview(make_csv([["Z", "M"], ["2027-07-20 14:01:00", "trees; shade"]]), DEF, {"layout": "wide", "columns": {"tags": 2}, "time_column": 1}, **FACTS)
        self.assertEqual([a["v"] for r in p["rows"] for a in r["answers"]], [["shade", "trees"]])             # the choices are shade, -water, trees
        for cell in (";", " ; ;"):
            p = si.preview(make_csv([["Z", "M"], ["2027-07-20 14:01:00", cell]]), DEF, {"layout": "wide", "columns": {"tags": 2}, "time_column": 1}, **FACTS)
            self.assertEqual([e["code"] for e in p["errors"]], ["value_unknown_choice"], cell)              # a list without a choice is no answer

    def test_text_may_hold_a_line_break_and_nothing_else_that_is_a_control_character(self):
        def one(cell):
            p = si.preview(make_csv([["Z", "N"], ["2027-07-20 14:01:00", cell]]), DEF, {"layout": "wide", "columns": {"note": 2}, "time_column": 1}, **FACTS)
            return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]
        self.assertEqual(one("two\nlines"), (["two\nlines"], []))
        self.assertEqual(one("two\r\nlines"), (["two\nlines"], []))                      # a Windows line break is stored as a line break
        self.assertEqual(one("  keeps its spaces "), (["  keeps its spaces "], []))
        for bad in ("a\tb", "a\x7fb", "a\x85b", "a\x9fb", "a\x01b", "a\x1bb"):
            self.assertEqual(one(bad), ([], ["value_control_chars"]), repr(bad))
        self.assertEqual(one("\u00e4\u20ac\U0001f600 \u2028"), (["\u00e4\u20ac\U0001f600 \u2028"], []))       # other characters are fine
        self.assertEqual(one("   "), ([], []))                                           # only spaces: no answer

    def test_times_are_whole_milliseconds_a_clock_time_rounded_up_and_a_video_time_cut_off(self):
        t = make_csv([["Zeit", "Komfort"], ["2027-07-20 14:01:30.2504", "1"], ["2027-07-20 14:01:31.9999", "2"]])
        c = si.commit(t, DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}, **FACTS)
        # 14:01:30.2504 in Vienna is 12:01:30.2504 UTC, 90.2504 s after the start: 90250.4 ms, which is stored as 90251 (UP: never before the instant that the file wrote);
        # 12:01:31.9999 is 91999.9 ms and is stored as 92000. The pre-shift time keeps its digits.
        self.assertEqual([(r["t_ms"], r["t_file_ms"]) for r in c["set"]], [(90251.0, 90250.4), (92000.0, 91999.9)])
        # the same answers, as an earlier import stored them (whole milliseconds), are the same answers
        have = [{"id": "e1", "q": "comfort", "t_ms": 90251.0, "v": 1}]
        c2 = si.commit(t, DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}, existing=have, **FACTS)
        self.assertEqual((c2["counts"]["duplicates"], [r["v"] for r in c2["set"]]), (1, [2]))
        # a time on the video clock has no clock to line up: it is cut off, as the exported file writes it (90.2504 s -> 90250, 91.9999 s -> 91999)
        v = make_csv([["Zeit", "Komfort"], ["90.2504", "1"], ["91.9999", "2"]])
        cv = si.commit(v, DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1, "time_format": "video_s"}, **FACTS)
        self.assertEqual([(r["t_ms"], r["t_file_ms"]) for r in cv["set"]], [(90250.0, 90250.4), (91999.0, 91999.9)])

    def test_text_limits(self):
        t = make_csv([["Z", "Notiz"], ["2027-07-20 14:01:00", "x" * 11], ["2027-07-20 14:02:00", "bad\x07bell"], ["2027-07-20 14:03:00", "ten chars!"]])
        p = si.preview(t, DEF2, {"layout": "wide", "columns": {"note": 2}, "time_column": 1}, **FACTS)
        self.assertEqual([(e["row"], e["code"]) for e in p["errors"]], [(2, "value_too_long"), (3, "value_control_chars")])
        self.assertIn("10 characters", p["errors"][0]["message"])
        self.assertEqual([a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], ["ten chars!"])

    def test_existing_answers(self):
        base = run_commit(WIDE_TEXT)
        have = [{"id": "e1", "q": "comfort", "t_ms": 90000.0, "v": -2}, {"id": "e2", "q": "place", "t_ms": None, "v": "outdoors"},
                {"id": "e3", "q": "note", "t_ms": None, "v": "something else"}, {"id": "e4", "q": "temp", "t_ms": 90000.0, "v": 99}]
        c = run_commit(WIDE_TEXT, existing=have)
        self.assertEqual([(r["q"], r["v"]) for r in c["set"]], [("temp", 31.5), ("comfort", 3), ("temp", 33.25)])            # e1 and e2 are in already; e4 has another value
        self.assertEqual((c["counts"]["duplicates"], c["counts"]["conflicts"]), (2, 1))
        self.assertEqual(c["conflicts"], [{"row": 2, "column": 6, "code": "after_exists"}])                                    # the note: reported, not overwritten
        self.assertEqual(c["remove"], [])
        c = run_commit(WIDE_TEXT, existing=have, overwrite=True)
        self.assertEqual((c["remove"], c["counts"]["conflicts"]), (["e3"], 0))
        self.assertIn(("note", "nice\nshade"), [(r["q"], r["v"]) for r in c["set"]])
        self.assertEqual(len(base["set"]), 6)

    def test_capacity(self):
        have = [{"id": f"x{i}", "q": "temp", "t_ms": float(1000 + i), "v": 20} for i in range(si.MAX_ANSWERS_PER_RECORDING - 6)]
        self.assertEqual(len(run_commit(WIDE_TEXT, existing=have)["set"]), 6)                            # exactly the limit
        have.append({"id": "one-more", "q": "temp", "t_ms": 5.0, "v": 20})
        e = refusal(run_commit, WIDE_TEXT, existing=have)
        self.assertEqual(e.code, "too_many_answers")
        self.assertIn("3000", str(e))

    def test_everything_already_there_is_not_an_import(self):
        base = run_commit(WIDE_TEXT)
        have = [dict(r, id=f"x{i}") for i, r in enumerate(base["set"])]
        for r in have:
            r.pop("batch")
        e = refusal(run_commit, WIDE_TEXT, existing=have)
        self.assertEqual(e.code, "nothing_to_import")


class AgainstTheRealExporter(unittest.TestCase):
    """The other module's own writer (survey.answers_csv) and reader (survey.parse_definition): what it writes, this importer must read back."""

    def definition(self):
        parsed = survey.parse_definition(survey.EXAMPLE_TOML)
        self.assertTrue(parsed["ok"], parsed["errors"])
        return parsed["definition"]

    RECORDS = [{"q": "air_now", "t_ms": 12345.0, "v": -3}, {"q": "air_now", "t_ms": 61000.0, "v": 2}, {"q": "air_now", "t_ms": 167.5197, "v": 1},
               {"q": "air_now", "t_ms": 99.0, "v": None, "skipped": True},
               {"q": "shade", "t_ms": None, "v": "Some of it"}, {"q": "rest_stop", "t_ms": None, "v": True}, {"q": "water_dl", "t_ms": None, "v": 3.5},
               {"q": "comments", "t_ms": None, "v": "=1+1 was not asked; it was cool.\nA second line, with \"quotes\" and a ; semicolon."}]

    def roundtrip(self, style, **kw):
        d = self.definition()
        data = survey.answers_csv(d, self.RECORDS, t0_ns=START, tz="UTC", style=style, include_text=True)
        p = si.preview(data, d, duration_ms=DURATION_MS)
        mapping = p["suggested"]
        self.assertEqual((mapping["layout"], mapping["time_format"], mapping["decimal"]), ("long", "video_s", "comma" if style == "excel_de" else "auto"))
        return d, data, si.commit(data, d, mapping, duration_ms=DURATION_MS, **kw)

    def expected(self):
        out = []
        for r in self.RECORDS:
            r = dict(r)
            if r["t_ms"] is not None:
                r["t_ms"] = float(int(r["t_ms"]))                                                    # the export cuts to the millisecond
            out.append(r)
        return out

    def test_both_styles_come_back(self):
        for style in ("csv", "excel_de"):
            d, data, c = self.roundtrip(style)
            self.assertEqual(comparable(c["set"]), comparable(self.expected()), style)
            self.assertEqual({r["src"] for r in c["set"]}, {"import"})
            for r in c["set"]:                                                                       # every record is accepted by the store's own check
                verdict = survey.check_answer_record(d, r, DURATION_MS)
                self.assertTrue(verdict["ok"], (style, r, verdict))
            self.assertEqual(survey.snap_t_ms(167.5197), 167.0)

    def test_the_store_has_to_put_the_import_keys_back_after_the_check(self):
        """survey.check_answer_record returns only q, t_ms, v (and skipped): a store that builds its record from the returned one would lose src, batch and t_file_ms,
        and then no earlier import would ever be found (import_exists never fires, a second import doubles the answers). This canary fails when that changes."""
        d, data, c = self.roundtrip("csv")
        for r in c["set"]:
            verdict = survey.check_answer_record(d, r, DURATION_MS)
            self.assertTrue(verdict["ok"])
            self.assertEqual(set(verdict["record"]) - {"skipped"}, {"q", "t_ms", "v"})
            self.assertTrue({"src", "batch", "t_file_ms"} <= set(r))
        # with the keys put back, a second import is recognised as the same file
        store = [dict({**survey.check_answer_record(d, r, DURATION_MS)["record"], **{k: r[k] for k in ("src", "batch", "t_file_ms")}}, id=f"s{i}") for i, r in enumerate(c["set"])]
        mapping = si.preview(data, d, duration_ms=DURATION_MS)["suggested"]
        self.assertEqual(refusal(si.commit, data, d, mapping, duration_ms=DURATION_MS, existing=store).code, "import_exists")
        # without them (a store that kept only the checked record) it is not: the file is seen as duplicates only because the answers are equal
        bare = [dict(survey.check_answer_record(d, r, DURATION_MS)["record"], id=f"s{i}") for i, r in enumerate(c["set"])]
        self.assertEqual(refusal(si.commit, data, d, mapping, duration_ms=DURATION_MS, existing=bare).code, "nothing_to_import")

    def test_the_file_without_text_imports_without_text(self):
        d = self.definition()
        data = survey.answers_csv(d, self.RECORDS, t0_ns=START, tz="UTC", style="csv")               # free text is left out unless asked for
        c = si.commit(data, d, si.preview(data, d, duration_ms=DURATION_MS)["suggested"], duration_ms=DURATION_MS)
        self.assertNotIn("comments", {r["q"] for r in c["set"]})
        self.assertEqual(len(c["set"]), len(self.RECORDS) - 1)

    def test_importing_the_export_into_a_recording_that_has_the_answers_adds_nothing(self):
        d, data, c = self.roundtrip("csv")
        stored = [dict(r, id=f"s{i}") for i, r in enumerate(self.expected())]                       # what a store holds: the same answers, times cut to the millisecond
        again = si.preview(data, d, si.preview(data, d, duration_ms=DURATION_MS)["suggested"], duration_ms=DURATION_MS, existing=stored)
        self.assertEqual((again["can_commit"], again["refusal"]["code"]), (False, "nothing_to_import"))
        self.assertEqual(again["counts"]["duplicates"], 0)                                           # (the refusal comes before the counts of the plan)
        # one answer changed: only that one is new, the rest are duplicates
        stored[0] = dict(stored[0], v=3)
        mapping = si.preview(data, d, duration_ms=DURATION_MS)["suggested"]
        plan = si.commit(data, d, mapping, duration_ms=DURATION_MS, existing=stored)
        self.assertEqual([(r["q"], r["v"]) for r in plan["set"]], [("air_now", -3)])
        self.assertEqual(plan["counts"]["duplicates"], len(self.RECORDS) - 1)

    def test_a_row_the_exporter_marks_as_not_fitting_is_still_checked(self):
        d = self.definition()
        data = survey.answers_csv(d, [{"q": "air_now", "t_ms": 1000.0, "v": 9}, {"q": "gone", "t_ms": None, "v": "x"}, {"q": "air_now", "t_ms": 2000.0, "v": 1}],
                                  t0_ns=START, tz="UTC", include_text=True)
        p = si.preview(data, d, si.preview(data, d, duration_ms=DURATION_MS)["suggested"], duration_ms=DURATION_MS)
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(2, 8, "value_out_of_range")])         # the 9 on a scale of -3 to 3
        self.assertEqual(p["counts"]["skipped"], {"question_not_in_questionnaire": 1})
        self.assertEqual(p["counts"]["answers"], 1)


class Validation(unittest.TestCase):
    def test_bad_mappings_are_refused_without_echo(self):
        text = make_csv([["P", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1"]])
        good = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}
        self.assertEqual(si.commit(text, DEF, good, participant_match=P07, **FACTS)["counts"]["answers"], 1)
        bads = [None, [], "wide", 7, {}, dict(good, layout="tall"), dict(good, extra=1), dict(good, columns={}), dict(good, columns=[3]), dict(good, columns={"nope": 3}),
                dict(good, columns={"comfort": 0}), dict(good, columns={"comfort": 4}), dict(good, columns={"comfort": True}), dict(good, columns={"comfort": "3"}),
                dict(good, columns={"comfort": 3.0}), dict(good, time_column=3), dict(good, time_column=99), dict(good, time_column=False), dict(good, participant_column=3),
                dict(good, time_format="iso"), dict(good, time_format=["auto"]), dict(good, time_column=1, participant_column=1),
                {"layout": "long", "question_column": 1}, {"layout": "long", "question_column": 1, "answer_column": 1}, {"layout": "long", "columns": {"comfort": 3}}]
        for bad in bads:
            e = refusal(si.commit, text, DEF, bad, participant_match=P07, **FACTS)
            self.assertIn(e.code, ("bad_mapping", "no_columns_chosen", "time_column_needed"), bad)
        self.assertEqual(refusal(si.commit, text, DEF, dict(good, columns={}), **FACTS).code, "no_columns_chosen")

    def test_bad_definitions(self):
        text = make_csv([["P", "Zeit", "Komfort"], ["P07", "2027-07-20 14:01:00", "1"]])
        m = {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2}
        q = DEF["questions"][0]
        for bad in (None, [], {}, {"id": 1, "questions": []}, {"id": "x"}, {"id": "x", "questions": "no"}, {"id": "x", "questions": [1]}, {"id": "x", "questions": [dict(q, type="date")]},
                    {"id": "x", "questions": [dict(q, when="sometimes")]}, {"id": "x", "questions": [dict(q, min=3, max=-3)]}, {"id": "x", "questions": [dict(q, min=None)]},
                    {"id": "x", "questions": [q, q]}, {"id": "x", "questions": [{"id": "c", "type": "choice", "choices": []}]},
                    {"id": "x", "questions": [{"id": "c", "type": "choice", "choices": [1]}]}):
            self.assertEqual(refusal(si.preview, text, bad).code, "bad_definition", bad)
        self.assertEqual(refusal(si.suggest_mapping, ["a"], None).code, "bad_definition")

    def test_long_layout_without_the_needed_columns(self):
        text = make_csv([["q", "a"], ["comfort", "1"]])
        e = refusal(si.commit, text, DEF, {"layout": "long", "question_column": 1, "answer_column": 2}, **FACTS)
        self.assertEqual(e.code, "nothing_to_import")                                                 # an 'at' answer without a time column: a row error, not a guess
        p = si.preview(text, DEF, {"layout": "long", "question_column": 1, "answer_column": 2}, **FACTS)
        self.assertEqual([(x["row"], x["code"]) for x in p["errors"]], [(2, "time_column_missing")])


# ================================================================================================ the answers file the program writes (a writer of its own)
EXPORT_HEADER = ["survey", "question_id", "question", "asked", "type", "start_video_s", "time_local", "answer", "answer_code", "skipped", "source", "status"]


def floor_seconds(t_ms: float) -> str:
    whole = int(t_ms // 1)                                           # milliseconds cut off, never rounded: 167.5197 ms is 0.167 s
    return f"{whole // 1000}.{whole % 1000:03d}"


def spreadsheet_guard(text: str) -> str:
    """One apostrophe in front of a text that starts, after any apostrophes, with = + - @ tab or CR."""
    return "'" + text if text.lstrip("'")[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def hand_written_export(definition, records, style="csv") -> str:
    """The long file 'survey_answers.csv' as the design describes it, written here without any code of gazewake/survey.py. style 'excel_de': ';' and a decimal comma."""
    delimiter, comma = (";", True) if style == "excel_de" else (",", False)
    kinds = {q["id"]: q for q in definition["questions"]}
    out = io.StringIO()
    w = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    w.writerow(EXPORT_HEADER)
    for r in records:
        q = kinds[r["q"]]
        v = r["v"]
        if r.get("skipped"):
            cell = ""
        elif isinstance(v, bool):
            cell = "yes" if v else "no"
        elif isinstance(v, list):
            cell = spreadsheet_guard("; ".join(v))
        elif isinstance(v, str):
            cell = spreadsheet_guard(v)
        else:
            cell = str(v).replace(".", ",") if comma else str(v)                       # numbers are never guarded: a vote of -3 is -3
        seconds = "" if r["t_ms"] is None else floor_seconds(r["t_ms"])
        if comma and seconds:
            seconds = seconds.replace(".", ",")
        w.writerow([definition["id"], r["q"], q.get("text", ""), q["when"], q["type"], seconds, "", cell, "", "1" if r.get("skipped") else "0", "viewer", "ok"])
    return "\ufeff" + out.getvalue()


LONG = {"layout": "long", "survey_column": 1, "question_column": 2, "answer_column": 8, "skipped_column": 10, "time_column": 6, "time_format": "video_s"}
ORIGINAL = [
    {"q": "comfort", "t_ms": 12345.0, "v": -3},                                                      # a vote of minus three
    {"q": "comfort", "t_ms": 61000.0, "v": 2},
    {"q": "temp", "t_ms": 12345.0, "v": -3},                                                         # a number -3: unguarded in the file
    {"q": "temp", "t_ms": 99999.0, "v": 31.5},
    {"q": "temp", "t_ms": 150000.0, "v": 0},
    {"q": "comfort", "t_ms": 500.0, "v": None, "skipped": True},
    {"q": "place", "t_ms": None, "v": "-3 cold"},                                                    # guarded in the file, restored here
    {"q": "tags", "t_ms": None, "v": ["-water", "trees"]},                                          # the first label starts with a minus: guarded in the file
    {"q": "note", "t_ms": None, "v": "=HYPERLINK(\"x\")\nsecond line, with \"quotes\"; and a semicolon"},
    {"q": "rested", "t_ms": None, "v": False}]


def comparable(records):
    return sorted(((r["q"], r["t_ms"], json.dumps(r["v"]), bool(r.get("skipped"))) for r in records), key=repr)


class RoundTrip(unittest.TestCase):
    def check(self, style):
        text = hand_written_export(DEF, ORIGINAL, style)
        self.assertIn("'-3 cold", text)                                                              # the guard is really in the file ...
        self.assertRegex(text, r"[,;]-3[,;]")                                                        # ... and the numbers have none
        mapping = dict(LONG, decimal="comma") if style == "excel_de" else LONG
        c = si.commit(text, DEF, mapping, duration_ms=DURATION_MS)
        self.assertEqual(comparable(c["set"]), comparable(ORIGINAL))
        self.assertEqual({r["src"] for r in c["set"]}, {"import"})
        return c

    def test_comma_and_point(self):
        c = self.check("csv")
        self.assertEqual(len({r["batch"] for r in c["set"]}), 1)

    def test_semicolon_and_decimal_comma(self):
        self.check("excel_de")

    def test_decimal_comma_of_the_export_needs_the_declaration_when_every_time_looks_like_a_thousands_comma(self):
        """The export writes the video time with exactly three decimals: '12,345', '61,000' ... which could also be 12345 and 61000. Without a value below one second
        in the column the importer cannot know, and says so; the suggestion for GazeWake's own file (semicolon) already declares the decimal comma."""
        text = hand_written_export(DEF, [{"q": "comfort", "t_ms": 12345.0, "v": 1}, {"q": "comfort", "t_ms": 61000.0, "v": 2}], "excel_de")
        p = si.preview(text, DEF, LONG, duration_ms=DURATION_MS)
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(2, 6, "number_ambiguous_comma"), (3, 6, "number_ambiguous_comma")])
        self.assertEqual(p["suggested"]["decimal"], "comma")
        self.assertEqual(p["suggested"]["time_format"], "video_s")
        c = si.commit(text, DEF, dict(LONG, decimal="comma"), duration_ms=DURATION_MS)
        self.assertEqual(sorted(r["t_ms"] for r in c["set"]), [12345.0, 61000.0])
        c = si.commit(text, DEF, p["suggested"], duration_ms=DURATION_MS)                      # the suggestion as it comes out of the preview
        self.assertEqual(sorted(r["t_ms"] for r in c["set"]), [12345.0, 61000.0])
        # a comma file has no such doubt (a comma is the delimiter) and its suggestion keeps 'auto'
        self.assertEqual(si.preview(hand_written_export(DEF, ORIGINAL[:2], "csv"), DEF)["suggested"]["decimal"], "auto")

    def test_milliseconds_below_one_are_lost_as_the_export_says(self):
        text = hand_written_export(DEF, [{"q": "comfort", "t_ms": 12345.678, "v": 1}, {"q": "comfort", "t_ms": 167.5197, "v": 2}])
        c = si.commit(text, DEF, LONG, duration_ms=DURATION_MS)
        self.assertEqual(sorted(r["t_ms"] for r in c["set"]), [167.0, 12345.0])                       # cut off, not rounded (the export's own rule)

    def test_other_surveys_and_unknown_questions_are_skipped_and_counted(self):
        text = hand_written_export(DEF, ORIGINAL[:2]).replace("heat,comfort,How warm", "other,comfort,How warm", 1)
        text += "\r\n" if not text.endswith("\r\n") else ""
        p = si.preview(text, DEF, LONG, duration_ms=DURATION_MS)
        self.assertEqual(p["counts"]["skipped"], {"other_survey": 1})
        text2 = hand_written_export(DEF, ORIGINAL[:2]).replace(",comfort,", ",gone,", 1)
        p = si.preview(text2, DEF, LONG, duration_ms=DURATION_MS)
        self.assertEqual(p["counts"]["skipped"], {"question_not_in_questionnaire": 1})
        self.assertEqual(p["counts"]["answers"], 1)

    def test_the_skipped_flag(self):
        text = hand_written_export(DEF, [{"q": "comfort", "t_ms": 500.0, "v": None, "skipped": True}])
        self.assertEqual(si.commit(text, DEF, LONG, duration_ms=DURATION_MS)["set"],
                         [{"q": "comfort", "t_ms": 500.0, "v": None, "skipped": True, "src": "import", "batch": si.batch_id_for(text, "heat"), "t_file_ms": 500.0}])
        self.assertIn(",1,viewer", text)                                                          # (GazeWake writes 1 / 0)
        bad = text.replace(",1,viewer", ",maybe,viewer")
        p = si.preview(bad, DEF, LONG, duration_ms=DURATION_MS)
        self.assertEqual([(e["row"], e["column"], e["code"]) for e in p["errors"]], [(2, 10, "value_flag_unreadable")])

    def test_the_guard_rule_is_exact(self):
        self.assertEqual(si.unguard("'-3 cold"), "-3 cold")
        self.assertEqual(si.unguard("''-3"), "'-3")                       # ONE apostrophe is taken off
        self.assertEqual(si.unguard("'''=x"), "''=x")
        self.assertEqual(si.unguard(si.guard("-3")), "-3")
        self.assertEqual(si.unguard("'x"), "'x")                          # not a guard: what follows the apostrophes is no formula character
        self.assertEqual(si.unguard("'tis"), "'tis")
        self.assertEqual(si.unguard("''x"), "''x")
        self.assertEqual(si.unguard("-3"), "-3")
        self.assertEqual(si.unguard("'"), "'")
        self.assertEqual(si.unguard("''"), "''")
        self.assertEqual(si.unguard("'\t"), "\t")
        for c in "=+-@\t\r":
            for pre in ("", "'", "''"):
                self.assertEqual(si.unguard(si.guard(pre + c + "x")), pre + c + "x")        # a bijection: a text that already starts with apostrophes is guarded too
        self.assertEqual(si.guard("'=x"), "''=x")
        self.assertEqual(si.guard("'tis"), "'tis")

    def test_the_guard_agrees_with_the_one_of_the_exporter(self):
        """The two modules were written apart; the rule is the same one. A corpus of texts, each way."""
        corpus = ["", "x", "=1+1", "+2 warm", "-3 cold", "@a", "\tx", "\rx", "'", "''", "'x", "'=x", "''=x", "'''-3", "'tis", "a'=", "=", "-", "'-", "''+", "\u00e4=", " =x", "x\n=y"]
        for text in corpus:
            self.assertEqual(si.guard(text), survey.guard_text(text), text)
            self.assertEqual(si.unguard(text), survey.unguard_text(text), text)
            self.assertEqual(si.unguard(si.guard(text)), text, text)


# ================================================================================================ a second import of the same file
def apply_ops(store, ops):
    """A few lines of a store, written here: remove the ids, add the records with new ids."""
    out = [a for a in store if a["id"] not in set(ops["remove"])]
    out += [dict(r, id=f"n{len(store)}_{i}") for i, r in enumerate(ops["set"])]
    return out


def minute_means(store, q="comfort"):
    """The mean of the answers to q in every minute of the recording (floor of t_ms / 60000), computed here."""
    buckets = {}
    for a in store:
        if a["q"] == q and a.get("t_ms") is not None:
            buckets.setdefault(int(a["t_ms"] // 60000), []).append(a["v"])
    return {m: sum(v) / len(v) for m, v in sorted(buckets.items())}


VOTES = make_csv([["Zeit", "Komfort"], ["2027-07-20 14:00:30", "-1"], ["2027-07-20 14:00:50", "-3"], ["2027-07-20 14:01:10", "2"], ["2027-07-20 14:02:20", "3"]])
VOTES_MAP = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}


class Reimport(unittest.TestCase):
    def go(self, store, offset, **kw):
        return si.commit(VOTES, DEF, VOTES_MAP, offset_min=offset, existing=store, **FACTS, **kw)

    def test_a_second_import_with_another_offset_replaces_the_first(self):
        first = self.go([], 0)
        store = apply_ops([], first)
        self.assertEqual(len(store), 4)
        self.assertEqual(minute_means(store), {0: -2.0, 1: 2.0, 2: 3.0})                      # (-1 + -3) / 2 in minute 0; 2; 3
        self.assertEqual(sorted(a["t_ms"] for a in store), [30000.0, 50000.0, 70000.0, 140000.0])
        # the same file again, 5 minutes later on the clock: refused until the person says 'replace the earlier import'
        self.assertEqual(refusal(self.go, store, 5).code, "import_exists")
        p = si.preview(VOTES, DEF, VOTES_MAP, offset_min=5, existing=store, **FACTS)
        self.assertFalse(p["can_commit"])
        self.assertEqual(p["refusal"]["code"], "import_exists")
        self.assertEqual(p["earlier_imports"], [{"batch": first["batch"], "answers": 4, "same_file": True}])
        second = self.go(store, 5, replace_batch=[first["batch"]])
        self.assertEqual(second["batch"], first["batch"])                                      # the offset is not part of the batch
        self.assertEqual(sorted(second["remove"]), sorted(a["id"] for a in store))
        store = apply_ops(store, second)
        self.assertEqual(len(store), 4)                                                        # not eight
        self.assertEqual(sorted(a["t_ms"] for a in store), [330000.0, 350000.0, 370000.0, 440000.0])        # 5 minutes = 300000 ms later
        self.assertEqual(sorted(a["t_file_ms"] for a in store), [30000.0, 50000.0, 70000.0, 140000.0])       # the time as the file wrote it is kept
        self.assertEqual(minute_means(store), {5: -2.0, 6: 2.0, 7: 3.0})
        # and back
        third = self.go(store, 0, replace_batch=[first["batch"]])
        self.assertEqual(minute_means(apply_ops(store, third)), {0: -2.0, 1: 2.0, 2: 3.0})

    def test_a_replacement_is_counted_by_what_is_left_not_by_what_is_asked(self):
        """The limit is 3000 answers in a recording. Replacing the four answers of an import by four new ones leaves the total as it was, so it must work with the
        recording full, and one answer over must still be refused."""
        first = self.go([], 0)
        mine = apply_ops([], first)
        self.assertEqual(len(mine), 4)
        others = [{"id": f"x{i}", "q": "temp", "t_ms": float(1000 + i), "v": 20} for i in range(si.MAX_ANSWERS_PER_RECORDING - 4)]       # 2996 + 4 = 3000: full
        store = others + mine
        self.assertEqual(len(store), 3000)
        second = self.go(store, 5, replace_batch=[first["batch"]])
        self.assertEqual((len(second["remove"]), len(second["set"])), (4, 4))
        self.assertEqual(len(apply_ops(store, second)), 3000)
        over = store + [{"id": "extra", "q": "temp", "t_ms": 5.0, "v": 20}]                            # 3001 already: 3001 - 4 + 4 is still too many
        e = refusal(self.go, over, 5, replace_batch=[first["batch"]])
        self.assertEqual(e.code, "too_many_answers")

    def test_without_the_replace_the_numbers_would_double_and_the_check_sees_it(self):
        first = self.go([], 0)
        store = apply_ops([], first)
        doubled = apply_ops(store, si.commit(VOTES, DEF, VOTES_MAP, offset_min=5, existing=[], **FACTS))        # what a store would hold if the batch were not replaced
        self.assertEqual(len(doubled), 8)
        self.assertNotEqual(minute_means(doubled), {5: -2.0, 6: 2.0, 7: 3.0})
        self.assertNotEqual(len(doubled), 4)

    def test_other_batches_stay_unless_named(self):
        store = apply_ops([], self.go([], 0))
        other_text = VOTES.replace("-3", "-2")
        other = si.commit(other_text, DEF, VOTES_MAP, existing=store, **FACTS)            # a corrected file is another batch: nothing is replaced by itself
        self.assertNotEqual(other["batch"], store[0]["batch"])
        self.assertEqual(other["remove"], [])
        self.assertEqual(other["counts"]["duplicates"], 3)                                 # the three equal votes are not added twice, the changed one is
        store2 = apply_ops(store, other)
        p = si.preview(other_text, DEF, VOTES_MAP, existing=store2, **FACTS)
        self.assertEqual(sorted((x["same_file"], x["answers"]) for x in p["earlier_imports"]), [(False, 4), (True, 1)])
        e = refusal(si.commit, VOTES, DEF, VOTES_MAP, existing=store, replace_batch=["i0000000"], **FACTS)
        self.assertEqual(e.code, "batch_unknown")
        for bad in ("i0000000", 5, [5], [[]], ["x" * 17], ["i" * 3] * 60):
            self.assertEqual(refusal(si.commit, VOTES, DEF, VOTES_MAP, existing=store, replace_batch=bad, **FACTS).code, "bad_mapping", bad)

    def test_batch_identity(self):
        a = si.batch_id_for(VOTES, "heat")
        self.assertEqual(a, si.batch_id_for(VOTES, "heat"))
        self.assertEqual(a, si.batch_id_for("\ufeff" + VOTES, "heat"))
        self.assertEqual(a, si.batch_id_for(VOTES.replace("\r\n", "\n"), "heat"))
        self.assertNotEqual(a, si.batch_id_for(VOTES + " ", "heat"))
        self.assertNotEqual(a, si.batch_id_for(VOTES, "heat2"))
        self.assertRegex(a, r"^i[0-9a-f]{7}$")
        self.assertFalse(re.search(r"[0-9a-f]{8}", a))                                      # never the shape of an id that the other checks look for


class StoredClockTimes(unittest.TestCase):
    """An answer that the file gives for a time exactly on a minute must be joined to the LATER minute of table_with_survey, however the file writes the time, and even
    when the recording starts a fraction of a millisecond after a whole one (the synthetic recordings of this project start at ...123456789 ns: 0.456789 ms before the
    next whole millisecond). Worked through the real chain: commit, then the answers store (which cuts the time to a whole millisecond again), then join_table.
    Hand arithmetic: the start is 12:00:00.123456789; 12:07:00 is 420 s later, i.e. 419876.543211 ms after the start. Stored as 419876 the instant would be 12:06:59.99999...
    (before the boundary); stored as 419877 it is 12:07:00.000456789 (after it)."""
    START0 = epoch_ns(2027, 7, 20, 12, 0, 0, frac_ns=123_456_789)
    VOTE = survey.parse_definition('id = "heat"\n[[question]]\nid = "vote"\ntext = "Vote"\ntype = "scale"\nwhen = "at"\nmin = -3\nmax = 3\n')["definition"]
    NOON7 = epoch_ns(2027, 7, 20, 12, 7, 0)

    def table(self) -> bytes:
        out = io.StringIO(newline="")
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(["time_utc", "hr_bpm"])
        for k in range(12):                                                   # the minutes 12:00 to 12:11 (UTC)
            w.writerow([f"2027-07-20T12:{k:02d}:00Z", "70"])
        return ("\ufeff" + out.getvalue()).encode("utf-8")

    def landed(self, cell, fmt="auto", offset=0, duration=600_000.0, start=None):
        """(the stored t_ms, the minutes of table_with_survey that got the vote)."""
        start = self.START0 if start is None else start
        facts = dict(FACTS, start_ns=start, duration_ms=duration)
        c = si.commit(make_csv([["Zeit", "Vote"], [cell, "2"]]), self.VOTE, {"layout": "wide", "columns": {"vote": 2}, "time_column": 1, "time_format": fmt}, offset_min=offset, **facts)
        with tempfile.TemporaryDirectory(prefix="gw import time ") as tmp:
            store = survey_store.AnswerStore(Path(tmp), "0123456789abcdef")
            info = c["batch_info"]
            store.apply("heat", self.VOTE, expected_revision=0, set_items=c["set"], remove_ids=c["remove"], duration_ms=duration, from_import=True,
                        imports={c["batch"]: {k: info[k] for k in ("offset_min", "time_format", "time_zone", "encoding", "rows")}})
            answers = store.document()["surveys"]["heat"]["answers"]
        joined = survey.join_table(self.table(), [(self.VOTE, answers)], t0_ns=start, duration_ms=duration)
        rows = list(csv.reader(io.StringIO(joined["data"].decode("utf-8-sig"), newline="")))
        self.assertEqual(rows[0], ["time_utc", "hr_bpm", "survey_heat_vote", "survey_heat_answers_in_minute"])
        return answers[0]["t_ms"], [r[0][11:16] for r in rows[1:] if r[2] == "2"]

    def test_a_time_exactly_on_a_minute_joins_the_later_minute_in_every_form_a_file_can_write_it(self):
        later = (419877.0, ["12:07"])
        cases = [("a time with its own zone", "2027-07-20 12:07:00Z", "auto", 0),
                 ("a clock time in Vienna (summer time, +2 h)", "2027-07-20 14:07", "auto", 0),
                 ("the day-first form", "20.07.2027 14:07:00", "auto", 0),
                 ("seconds since 1970", str(self.NOON7 // NS), "unix_s", 0),
                 ("milliseconds since 1970", str(self.NOON7 // 1_000_000), "unix_ms", 0),
                 ("a shift of one minute", "2027-07-20 12:06:00Z", "auto", 1),
                 ("a shift of minus one hour", "2027-07-20 13:07:00Z", "auto", -60)]
        for name, cell, fmt, offset in cases:
            with self.subTest(name):
                self.assertEqual(self.landed(cell, fmt, offset), later)

    def test_a_time_a_millisecond_before_the_minute_stays_in_the_earlier_one(self):
        # 12:06:59.999 is 419875.543211 ms after the start, stored as 419876: the instant 12:06:59.999456789 is still before 12:07:00
        self.assertEqual(self.landed("2027-07-20 12:06:59.999Z"), (419876.0, ["12:06"]))
        self.assertEqual(self.landed("2027-07-20 12:07:00.001Z"), (419878.0, ["12:07"]))               # 419877.543211 -> 419878

    def test_a_start_on_a_whole_millisecond_changes_nothing(self):
        whole = epoch_ns(2027, 7, 20, 12, 0, 0, frac_ns=123_000_000)
        self.assertEqual(self.landed("2027-07-20 12:07:00Z", start=whole), (419877.0, ["12:07"]))      # 420 s - 0.123 s = 419877 ms exactly
        self.assertEqual(self.landed("2027-07-20 12:07:00Z", start=epoch_ns(2027, 7, 20, 12, 0, 0)), (420000.0, ["12:07"]))

    def test_the_end_of_the_recording_is_the_only_limit_to_rounding_up(self):
        # the recording is 419876.7 ms long; the time is 419876.543211 ms after the start: rounding up would give 419877, past the end, which the store refuses
        self.assertEqual(self.landed("2027-07-20 12:07:00Z", duration=419_876.7), (419876.0, ["12:06"]))

    def test_the_answers_file_comes_back_with_the_same_times_whatever_part_of_a_millisecond_the_recording_starts_after(self):
        """Export the answers (video seconds and local clock time are both in the file), read either column back: the stored times must be the same ones. Seeded; five starts,
        among them 0.999999 ms and 0.000001 ms past a whole millisecond, half a millisecond, and a whole one."""
        rng = random.Random(5)
        for start in (1_786_000_000_123_456_789, 1_786_000_000_999_999_999, 1_786_000_000_000_000_001, 1_786_000_000_500_000_000, 1_786_000_000_123_000_000):
            seen, answers = set(), []
            for _ in range(60):
                a = {"q": "vote", "t_ms": float(rng.randint(0, 590_000)), "v": rng.randint(-3, 3)}
                if (a["t_ms"], a["v"]) not in seen:
                    seen.add((a["t_ms"], a["v"]))
                    answers.append(a)
            text = survey.answers_csv(self.VOTE, answers, t0_ns=start, tz="UTC").decode("utf-8")
            header = si.read_table(text.lstrip("﻿")).header
            for fmt, column in (("video_s", "start_video_s"), ("auto", "time_local")):
                mapping = {"layout": "long", "survey_column": 1, "question_column": 2, "answer_column": 8, "skipped_column": 10, "time_column": header.index(column) + 1,
                           "time_format": fmt, "participant_column": None, "decimal": "point"}
                got = si.commit(text, self.VOTE, mapping, start_ns=start, duration_ms=600_000.0, tz="UTC", offset_at=lambda ns: 0)
                self.assertEqual(sorted((r["t_ms"], r["v"]) for r in got["set"]), sorted((a["t_ms"], a["v"]) for a in answers), (start, fmt))

    def test_a_video_time_is_still_cut_off_so_that_an_exported_file_comes_back_unchanged(self):
        c = si.commit(make_csv([["Zeit", "Vote"], ["419,877", "2"]]), self.VOTE, {"layout": "wide", "columns": {"vote": 2}, "time_column": 1, "time_format": "video_s",
                                                                                    "decimal": "comma"}, **dict(FACTS, start_ns=self.START0))
        self.assertEqual([r["t_ms"] for r in c["set"]], [419877.0])
        c = si.commit(make_csv([["Zeit", "Vote"], ["419,8779", "2"]]), self.VOTE, {"layout": "wide", "columns": {"vote": 2}, "time_column": 1, "time_format": "video_s",
                                                                                     "decimal": "comma"}, **dict(FACTS, start_ns=self.START0))
        self.assertEqual([r["t_ms"] for r in c["set"]], [419877.0])                                    # 419877.9 ms is cut to 419877, not rounded to 419878


class MissingWords(unittest.TestCase):
    """A cell that says "n/a" or "none" is no answer, unless that is what a choice is called: then it is the answer, in whatever capitals the cell writes it."""
    D = {"id": "s", "questions": [
        {"id": "shade", "type": "choice", "when": "after", "choices": ["None", "Some", "Much"]},
        {"id": "ok", "type": "choice", "when": "after", "choices": ["N/A", "fine"]},
        {"id": "tags", "type": "multi", "when": "after", "choices": ["none", "sun"]},
        {"id": "wind", "type": "choice", "when": "after", "choices": ["calm", "strong"]},
        {"id": "n", "type": "number", "when": "after"}]}

    def got(self, qid, cell):
        p = si.preview(make_csv([["Z", "A"], ["2027-07-20 14:01:00", cell]]), self.D, {"layout": "wide", "columns": {qid: 2}, "time_column": 1}, **FACTS)
        return [a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"]], [e["code"] for e in p["errors"]]

    def test_a_label_that_is_a_missing_word_is_an_answer_in_any_capitals(self):
        for cell in ("None", "none", "NONE", " nOnE "):
            self.assertEqual(self.got("shade", cell), (["None"], []), cell)
        for cell in ("N/A", "n/a", "N/a"):
            self.assertEqual(self.got("ok", cell), (["N/A"], []), cell)
        for cell in ("none", "None", "NONE"):
            self.assertEqual(self.got("tags", cell), ([["none"]], []), cell)
        self.assertEqual(self.got("tags", "None; sun"), ([["none", "sun"]], []))
        self.assertEqual(self.got("shade", "some"), (["Some"], []))

    def test_the_missing_words_still_mean_no_answer_where_no_label_has_that_name(self):
        for cell in ("", "na", "N/A", "nan", "NULL", "None", "-", "--"):
            self.assertEqual(self.got("wind", cell), ([], []), cell)
        for cell in ("na", "NaN", "null", "-", "--", "n/a"):
            self.assertEqual(self.got("shade", cell), ([], []), cell)                     # "None" is a label of this question, "na" is not
        for cell in ("none", "NA", "-"):
            self.assertEqual(self.got("n", cell), ([], []), cell)


class HeaderlessFile(unittest.TestCase):
    """The first row of a file is taken for its titles, and the titles are the one thing of a file that comes back (the person must recognise the columns). A file
    without a title row would send its first row of data back; when that row holds a time, a date, a number or a participant code, the columns are named by number."""

    def names(self, rows):
        p = si.preview(make_csv(rows), DEF, None, **FACTS)
        return [c["name"] for c in p["columns"]], json.dumps(p, ensure_ascii=False)

    def test_a_first_row_of_data_is_not_sent_back(self):
        names, everything = self.names([["Probandin_Quarth_77", "2027-07-20 14:01:10", "1", "indoors"], ["Probandin_Quarth_77", "2027-07-20 14:02:10", "2", "outdoors"]])
        self.assertEqual(names, ["Column 1", "Column 2", "Column 3", "Column 4"])
        self.assertNotIn("Quarth", everything)
        self.assertNotIn("14:01:10", everything)
        for first in (["P07", "hot"], ["p-7", "x"], ["x", "3,5"], ["x", "20.07.2027"], ["x", "1700000000"]):
            self.assertEqual(self.names([first, ["a", "b"]])[0], ["Column 1", "Column 2"], first)

    def test_a_row_of_titles_comes_back_as_it_is(self):
        names, _ = self.names([["Wer", "Zeit", "Komfort 1-7", "Ort (innen/aussen)", "Q1"], ["P07", "2027-07-20 14:01:10", "1", "indoors", "3"]])
        self.assertEqual(names, ["Wer", "Zeit", "Komfort 1-7", "Ort (innen/aussen)", "Q1"])
        self.assertEqual(self.names([["Name", "Zeit"], ["Anna", "2027-07-20 14:01:10"]])[0], ["Name", "Zeit"])


# ================================================================================================ nothing of the file comes out
S_TIME, S_PART, S_UNMAPPED, S_SCALE, S_CHOICE, S_NUMBER, S_TOO_LONG, S_MULTI, S_HEADER = (
    f"Zeno_Quarthal_{n}" for n in (1101, 2202, 3303, 4404, 5505, 6606, 7707, 8808, 9909))
S_TEXT = "Ilvira_Marbach_4242"                         # the only one that may come out: the text answer of a row that is ready to be stored
S_VALID_PART = "Probandin_Tessel_5151"
SECRETS = (S_TIME, S_PART, S_UNMAPPED, S_SCALE, S_CHOICE, S_NUMBER, S_TOO_LONG, S_MULTI, S_VALID_PART)


def sentinel_file():
    rows = [["Wer", "Zeit", "Komfort", "Temp", "Ort", "Merkmale", "Notiz", "Sonst"],
            [S_VALID_PART, "2027-07-20 14:01:00", "1", "30,5", "indoors", "shade", S_TEXT, S_UNMAPPED],             # row 2: ready, stored
            [S_PART, "2027-07-20 14:02:00", "2", "31", "indoors", "", "", S_UNMAPPED],                              # row 3: another person
            [S_VALID_PART, S_TIME, "2", "31", "", "", "", S_UNMAPPED],                                              # row 4: the time column holds a name
            [S_VALID_PART, "2027-07-20 14:04:00", S_SCALE, "31", "", "", "", S_UNMAPPED],                           # row 5: the scale column holds a name
            [S_VALID_PART, "2027-07-20 14:05:00", "1", S_NUMBER, "", "", "", S_UNMAPPED],                           # row 6: the number column
            [S_VALID_PART, "2027-07-20 14:06:00", "1", "30", S_CHOICE, S_MULTI + ";shade", "", S_UNMAPPED],         # row 7: choice and multi columns
            [S_VALID_PART, "2027-07-20 14:07:00", "1", "30", "", "", S_TOO_LONG * 3, S_UNMAPPED],                   # row 8: more text than the question allows
            [S_VALID_PART, S_TIME, S_SCALE, S_NUMBER, S_CHOICE, S_MULTI, S_TOO_LONG * 3, S_UNMAPPED]]               # row 9: every column wrong at once
    return make_csv(rows)


SENTINEL_DEF = {"id": "heat", "questions": [
    {"id": "comfort", "type": "scale", "when": "at", "min": -3, "max": 3},
    {"id": "temp", "type": "number", "when": "at"},
    {"id": "place", "type": "choice", "when": "after", "choices": ["indoors", "outdoors"]},
    {"id": "tags", "type": "multi", "when": "after", "choices": ["shade", "trees"]},
    {"id": "note", "type": "text", "when": "after", "max_chars": 30}]}
SENTINEL_MAP = {"layout": "wide", "columns": {"comfort": 3, "temp": 4, "place": 5, "tags": 6, "note": 7}, "time_column": 2, "participant_column": 1}


class Sentinel(unittest.TestCase):
    """Names are put into every column of a file; none may come out in a message, a log line or a return value, except the text answer of the one row that is stored."""

    def capture(self, fn):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(0)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(0)
        out, err = io.StringIO(), io.StringIO()
        try:
            with warnings.catch_warnings(record=True) as caught, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                warnings.simplefilter("always")
                try:
                    result = fn()
                except ImportRefused as e:
                    result = e
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        return result, stream.getvalue() + out.getvalue() + err.getvalue() + " ".join(str(w.message) for w in caught)

    def everywhere(self, result, side) -> str:
        if isinstance(result, ImportRefused):
            chain = []
            e = result
            while e is not None:
                chain += [str(e), repr(e), repr(e.args), repr(vars(e))]
                e = e.__cause__ or e.__context__
            return "\n".join(chain) + side
        return json.dumps(result, ensure_ascii=False) + side

    def facts(self):
        return dict(FACTS, participant_match=lambda cell: cell == S_VALID_PART if cell in (S_VALID_PART, S_PART) else None)

    def test_preview_and_commit(self):
        text = sentinel_file()
        p, side = self.capture(lambda: si.preview(text, SENTINEL_DEF, SENTINEL_MAP, **self.facts()))
        dump = self.everywhere(p, side)
        for secret in SECRETS:
            self.assertNotIn(secret, dump, secret)
        # not vacuous: the file has errors of every kind, and the text answer of the stored row is there
        self.assertEqual(sorted({e["code"] for e in p["errors"]}), ["time_unreadable", "value_not_number", "value_too_long", "value_unknown_choice"])
        self.assertEqual({e["row"] for e in p["errors"]}, {4, 5, 6, 7, 8, 9})
        self.assertEqual(dump.count(S_TEXT), 1)
        self.assertEqual([a["v"] for r in p["rows"] if r["state"] == "ready" for a in r["answers"] if a["q"] == "note"], [S_TEXT])
        c, side = self.capture(lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, **self.facts()))
        dump = self.everywhere(c, side)
        for secret in SECRETS:
            self.assertNotIn(secret, dump, secret)
        self.assertEqual(dump.count(S_TEXT), 1)
        self.assertEqual([r["v"] for r in c["set"] if r["q"] == "note"], [S_TEXT])
        self.assertNotIn(S_VALID_PART, json.dumps(c["set"]))
        self.assertEqual(side.strip(), "")

    def test_refusals_never_quote_the_file(self):
        text = sentinel_file()
        cases = [lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, rows=[4], **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, rows=[2, 4, 5], **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, dict(SENTINEL_MAP, time_column=None), **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, dict(SENTINEL_MAP, columns={"comfort": 99}), **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, {S_UNMAPPED: 1}, **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, dict(SENTINEL_MAP, columns={S_UNMAPPED: 3}), **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, dict(SENTINEL_MAP, time_format=S_UNMAPPED), **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, replace_batch=[S_UNMAPPED[:10]], **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, rows=S_UNMAPPED, **self.facts()),
                 lambda: si.commit(text + '"' + S_UNMAPPED, SENTINEL_DEF, SENTINEL_MAP, **self.facts()),
                 lambda: si.preview("\r\n".join(ln + (";" + S_UNMAPPED if i == 3 else "") for i, ln in enumerate(text.split("\r\n"))), SENTINEL_DEF, SENTINEL_MAP,
                                    **self.facts()),                                                         # one row with a cell too many (row 4)
                 lambda: si.commit(S_UNMAPPED + ";" + S_TIME + "\r\n", SENTINEL_DEF, SENTINEL_MAP, **self.facts()),
                 lambda: si.commit((S_UNMAPPED + "\x00").encode(), SENTINEL_DEF, SENTINEL_MAP, **self.facts()),
                 lambda: si.commit((S_UNMAPPED + ";x\r\n\x81;1").encode("cp1252", "ignore") + b"\x81", SENTINEL_DEF, SENTINEL_MAP, **self.facts()),
                 lambda: si.commit(text, dict(SENTINEL_DEF, id=S_UNMAPPED, questions=[dict(SENTINEL_DEF["questions"][0], type=S_UNMAPPED)]), SENTINEL_MAP, **self.facts()),
                 lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, existing=[{"id": S_UNMAPPED, "q": S_UNMAPPED, "t_ms": S_UNMAPPED, "v": S_UNMAPPED}] * 3, **self.facts())]
        seen = set()
        for i, case in enumerate(cases):
            r, side = self.capture(case)
            dump = self.everywhere(r, side)
            for secret in SECRETS:
                self.assertNotIn(secret, dump, f"case {i}: {secret}")
            self.assertEqual(side.strip(), "", f"case {i}")
            if isinstance(r, ImportRefused):
                seen.add(r.code)
                self.assertIsNone(r.__context__, f"case {i}")
                self.assertIsNone(r.__cause__, f"case {i}")
        self.assertGreaterEqual(len(seen), 7, seen)

    def test_surprises_inside_are_replaced_by_one_plain_sentence(self):
        text = sentinel_file()
        def boom(*a, **k):
            raise ValueError(f"invalid literal for int() with base 10: '{S_SCALE}'")
        with mock.patch.object(si, "_convert", boom):
            r, side = self.capture(lambda: si.preview(text, SENTINEL_DEF, SENTINEL_MAP, **self.facts()))
        self.assertIsInstance(r, ImportRefused)
        self.assertEqual(r.code, "import_failed")
        self.assertNotIn(S_SCALE, self.everywhere(r, side))
        self.assertIsNone(r.__context__)
        with mock.patch.object(si, "_analyse", boom):
            r, side = self.capture(lambda: si.commit(text, SENTINEL_DEF, SENTINEL_MAP, **self.facts()))
        self.assertEqual(r.code, "import_failed")
        self.assertNotIn(S_SCALE, self.everywhere(r, side))

    def test_long_layout(self):
        rows = [["survey", "question_id", "question", "asked", "type", "start_video_s", "time_local", "answer", "x", "skipped"],
                ["heat", "comfort", "", "at", "scale", "12.5", "", "2", "", ""],
                [S_PART, S_UNMAPPED, "", "at", "scale", S_TIME, S_UNMAPPED, S_SCALE, S_UNMAPPED, S_UNMAPPED],
                ["heat", S_UNMAPPED, "", "at", "scale", "13", "", "2", "", ""],
                ["heat", "comfort", "", "at", "scale", S_TIME, "", "2", "", ""],
                ["heat", "comfort", "", "at", "scale", "14", "", S_SCALE, "", S_UNMAPPED],
                ["heat", "comfort", "", "at", "scale", "15", "", S_SCALE, "", "no"]]
        m = {"layout": "long", "survey_column": 1, "question_column": 2, "answer_column": 8, "skipped_column": 10, "time_column": 6, "time_format": "video_s"}
        p, side = self.capture(lambda: si.preview(make_csv(rows), DEF, m, **FACTS))
        dump = self.everywhere(p, side)
        for secret in (S_PART, S_UNMAPPED, S_TIME, S_SCALE):
            self.assertNotIn(secret, dump, secret)
        self.assertEqual(sorted((e["row"], e["column"], e["code"]) for e in p["errors"]),
                         [(5, 6, "time_unreadable"), (6, 10, "value_flag_unreadable"), (7, 8, "value_not_number")])
        self.assertEqual(p["counts"]["skipped"], {"other_survey": 1, "question_not_in_questionnaire": 1})

    def test_titles_are_the_one_thing_that_is_returned_and_only_cleaned_and_short(self):
        title = "Zeit\x0b\u200b" + S_HEADER + " " + "x" * 100
        p = si.preview(make_csv([[title, "b"], ["1", "2"]]), DEF)
        name = p["columns"][0]["name"]
        self.assertLessEqual(len(name), si.MAX_NAME)
        self.assertTrue(name.startswith("Zeit " + S_HEADER))
        self.assertNotRegex(name, r"[\x00-\x1f]")
        rest = json.dumps({k: v for k, v in p.items() if k != "columns"})
        self.assertNotIn(S_HEADER, rest)                                                   # only in columns[i]["name"]; the guesses hold numbers
        e = refusal(si.preview, make_csv([[title, "b"], ["1", "2"]]), DEF, {"layout": "wide", "columns": {"nope": 1}})
        self.assertNotIn(S_HEADER, str(e))


# ================================================================================================ hostile files
class Hostile(unittest.TestCase):
    def test_seeded_fuzz_only_ever_gives_a_result_or_a_plain_refusal(self):
        rng = random.Random(20270720)
        base = WIDE_TEXT.encode("utf-8")
        junk = [b'"', b";", b",", b"\r", b"\n", b"\x00", b"\xff", b"\xe4", b"'", b"=", b"-", b"1e999", b" ", b"\t", b"\x1a", b"9" * 50, b"\xef\xbb\xbf"]
        started = time.time()
        results = refusals = 0
        for i in range(400):
            data = bytearray(base)
            for _ in range(rng.randint(1, 8)):
                pos = rng.randrange(len(data) + 1)
                op = rng.random()
                if op < 0.4:
                    data[pos:pos] = rng.choice(junk)
                elif op < 0.7 and data:
                    del data[pos:pos + rng.randint(1, 12)]
                else:
                    data[pos:pos + 1] = bytes([rng.randrange(256)])
            for fn in (lambda: si.preview(bytes(data), DEF, WIDE, participant_match=P07, **FACTS), lambda: si.commit(bytes(data), DEF, WIDE, participant_match=P07, **FACTS)):
                try:
                    fn()
                    results += 1
                except ImportRefused as e:
                    refusals += 1
                    self.assertIn(e.code, si.MESSAGES)
                    self.assertNotEqual(e.code, "import_failed", "a crash inside the importer is not a refusal")
        self.assertGreater(results, 100)
        self.assertGreater(refusals, 20)
        self.assertLess(time.time() - started, 60)

    def test_junk_in_every_argument(self):
        rng = random.Random(7)
        pool = [None, True, False, 0, -1, 1, 3, 10 ** 30, 1.5, float("nan"), "", "x", "auto", "wide", [], [1], {}, {"a": 1}, (1, 2), b"x", object]
        keys = ["layout", "columns", "time_column", "time_format", "participant_column", "survey_column", "question_column", "answer_column", "skipped_column", "extra"]
        for _ in range(500):
            mapping = {k: rng.choice(pool) for k in rng.sample(keys, rng.randint(0, len(keys)))}
            kw = {k: rng.choice(pool) for k in rng.sample(["offset_min", "rows", "replace_batch", "existing", "overwrite", "start_ns", "duration_ms", "tz"], rng.randint(0, 4))}
            for fn in (si.preview, si.commit):
                try:
                    fn(WIDE_TEXT, DEF, mapping, **kw)
                except ImportRefused as e:
                    self.assertNotEqual(e.code, "import_failed", (mapping, kw))
        # the same junk, but behind a mapping that is good, so that the facts and the lists are really read (the junk above stops at the mapping)
        reached = set()
        for _ in range(600):
            kw = dict(FACTS)
            kw.update({k: rng.choice(pool) for k in rng.sample(["offset_min", "rows", "replace_batch", "existing", "overwrite", "start_ns", "duration_ms", "tz", "participant_match",
                                                                 "offset_at"], rng.randint(1, 4))})
            for fn in (si.preview, si.commit):
                try:
                    fn(WIDE_TEXT, DEF, WIDE, **kw)
                    reached.add("ok")
                except ImportRefused as e:
                    reached.add(e.code)
                    self.assertNotEqual(e.code, "import_failed", kw)
        self.assertTrue({"ok", "recording_unknown", "offset_out_of_range"} <= reached, reached)

    def test_large_and_nasty_files(self):
        for data in (b'"' * 900_000, b"[" * 60_000, b"," * 900_000, b"\r" * 900_000, b"a;" * 400_000, ("a;b\r\n" + "1;" * 150_000 + "\r\n").encode(),
                     b"a\r\n" + b'"' * 5 + b"\r\n" * 3, ("x" * 130_000 + ";" + "y" * 130_000 + "\r\n1;2\r\n").encode(), b"\xff" * 1000,
                     "\u20ac;\u20ac\r\n".encode("utf-16-be") * 100, b"a;b\r\n" + b"1;2\r\n" * 150_000):
            started = time.time()
            for mapping in (None, {"layout": "wide", "columns": {"comfort": 1}, "time_column": 2}, WIDE):
                try:
                    si.preview(data, DEF, mapping, **FACTS)
                    si.commit(data, DEF, mapping, **FACTS) if mapping else None
                except ImportRefused as e:
                    self.assertNotEqual(e.code, "import_failed", data[:10])
            self.assertLess(time.time() - started, 20, data[:10])

    def test_the_largest_table_is_quick(self):
        rows = [["P", "Zeit", "Komfort"] + [f"c{i}" for i in range(77)]]
        for i in range(si.MAX_ROWS):
            rows.append(["P07", f"2027-07-20 14:{i % 60:02d}:{(i // 60) % 60:02d}", str(i % 7 - 3)] + ["1"] * 77)         # 14:00:00 to 14:59:59: inside the hour
        text = make_csv(rows)
        self.assertLessEqual(len(text.encode()), si.MAX_BYTES)
        started = time.time()
        p = si.preview(text, DEF, {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}, participant_match=P07, **FACTS)
        self.assertLess(time.time() - started, 30)
        self.assertEqual((len(p["rows"]), p["rows_more"]), (si.MAX_LISTED_ROWS, si.MAX_ROWS - si.MAX_LISTED_ROWS))
        self.assertEqual((p["counts"]["rows_in_file"], p["counts"]["rows_ready"]), (si.MAX_ROWS, si.MAX_ROWS))
        self.assertEqual(p["refusal"]["code"], "too_many_answers")
        self.assertEqual(refusal(si.commit, text, DEF, {"layout": "wide", "columns": {"comfort": 3}, "time_column": 2, "participant_column": 1}, participant_match=P07,
                                 **FACTS).code, "too_many_answers")                                              # 5000 answers do not fit into 3000

    def test_the_limits_are_these_numbers(self):
        """Written out here, so that a changed limit is a changed test: the tests above read them from the module."""
        self.assertEqual((si.MAX_BYTES, si.MAX_ROWS, si.MAX_COLUMNS, si.MAX_OFFSET_MIN, si.MAX_ANSWERS_PER_RECORDING, si.MAX_TEXT_CHARS, si.MAX_LISTED_ROWS, si.MAX_ERRORS,
                          si.MAX_CONFLICTS, si.MAX_NAME), (1_000_000, 5000, 200, 1440, 3000, 2000, 500, 100, 50, 60))
        wide = ",".join(f"c{i}" for i in range(200)) + "\r\n" + ",".join("1" for _ in range(200)) + "\r\n"
        self.assertEqual(len(si.read_table(wide).header), 200)
        self.assertEqual(refusal(si.read_table, wide.replace("\r\n", ",x\r\n", 1).replace("1\r\n", "1,y\r\n")).code, "too_many_columns")           # 201 columns
        for offset, ok in ((1440, True), (-1440, True), (1441, False), (-1441, False)):
            try:
                si.preview(WIDE_TEXT, DEF, WIDE, **dict(FACTS, participant_match=P07, offset_min=offset))
                self.assertTrue(ok, offset)
            except ImportRefused as e:
                self.assertEqual((ok, e.code), (False, "offset_out_of_range"), offset)

    def test_a_time_exactly_at_the_end_of_the_recording_is_inside_one_millisecond_later_is_not(self):
        """The recording is 3,600,000 ms long (12:00:00 to 13:00:00 UTC). The range is closed at the end, as the store's check of an answer is."""
        mapping = {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}
        at_end = si.commit(make_csv([["Zeit", "Komfort"], ["2027-07-20 13:00:00Z", "1"]]), DEF, mapping, **FACTS)
        self.assertEqual([r["t_ms"] for r in at_end["set"]], [3_600_000.0])
        after_end = si.preview(make_csv([["Zeit", "Komfort"], ["2027-07-20 13:00:00.001Z", "1"]]), DEF, mapping, **FACTS)
        self.assertEqual([(r["state"], r["reason"]) for r in after_end["rows"]], [("skipped", "outside_recording")])
        self.assertEqual(after_end["refusal"]["code"], "nothing_to_import")
        at_start = si.commit(make_csv([["Zeit", "Komfort"], ["2027-07-20 12:00:00Z", "1"]]), DEF, mapping, **FACTS)
        self.assertEqual([r["t_ms"] for r in at_start["set"]], [0.0])
        before = si.preview(make_csv([["Zeit", "Komfort"], ["2027-07-20 11:59:59.999Z", "1"]]), DEF, mapping, **FACTS)
        self.assertEqual([(r["state"], r["reason"]) for r in before["rows"]], [("skipped", "outside_recording")])

    def test_only_fifty_conflicts_are_named_but_all_are_counted(self):
        d = {"id": "many", "questions": [{"id": "stamp", "type": "scale", "when": "at", "min": 0, "max": 9}] + [{"id": f"y{i}", "type": "yesno", "when": "after"} for i in range(60)]}
        header = ["Zeit", "Stamp"] + [f"Y{i}" for i in range(60)]
        mapping = {"layout": "wide", "columns": {"stamp": 2, **{f"y{i}": 3 + i for i in range(60)}}, "time_column": 1}
        text = make_csv([header, ["2027-07-20 12:10:00Z", "3"] + ["no"] * 60])
        have = [{"id": f"h{i}", "q": f"y{i}", "t_ms": None, "v": True} for i in range(60)]                  # sixty questions that already have the answer yes
        p = si.preview(text, d, mapping, existing=have, **FACTS)
        self.assertEqual((p["counts"]["conflicts"], len(p["conflicts"]), p["counts"]["answers"]), (60, 50, 1))
        self.assertEqual([c["code"] for c in p["conflicts"]][:2], ["after_exists", "after_exists"])
        self.assertEqual(p["conflicts"][0]["column"], 3)

    def test_many_errors_are_capped_and_counted(self):
        rows = [["Zeit", "Komfort"]] + [["2027-07-20 14:01:00", "99"] for _ in range(300)]
        p = si.preview(make_csv(rows), DEF, {"layout": "wide", "columns": {"comfort": 2}, "time_column": 1}, **FACTS)
        self.assertEqual((len(p["errors"]), p["errors_total"]), (si.MAX_ERRORS, 300))
        self.assertEqual(p["counts"]["rows_error"], 300)


# ================================================================================================ guesses, words
class Suggestions(unittest.TestCase):
    def test_wide(self):
        s = si.suggest_mapping(["Zeitstempel", "Teilnehmer", "How warm is it now?", "temp", "other"], DEF)
        self.assertEqual(s, {"layout": "wide", "columns": {"comfort": 3, "temp": 4}, "time_column": 1, "time_format": "auto", "participant_column": 2, "decimal": "auto"})

    def test_long_and_video_time(self):
        s = si.suggest_mapping(EXPORT_HEADER, DEF)
        self.assertEqual(s, {"layout": "long", "survey_column": 1, "question_column": 2, "answer_column": 8, "skipped_column": 10, "time_column": 6,
                             "time_format": "video_s", "participant_column": None, "decimal": "auto"})
        self.assertEqual(si.suggest_mapping(EXPORT_HEADER, DEF, ";")["decimal"], "comma")
        self.assertEqual(si.suggest_mapping(EXPORT_HEADER, DEF, ",")["decimal"], "auto")

    def test_unix_and_nothing(self):
        self.assertEqual(si.suggest_mapping(["unix_ms", "x"], DEF)["time_format"], "unix_ms")
        self.assertEqual(si.suggest_mapping(["", "x"], DEF), {"layout": "wide", "columns": {}, "time_column": None, "time_format": "auto", "participant_column": None,
                                                                "decimal": "auto"})
        # a title that is both a question and the time column belongs to the time column
        self.assertEqual(si.suggest_mapping(["time", "comfort"], {"id": "x", "questions": [{"id": "time", "type": "number", "when": "after"}] + DEF["questions"]})["columns"],
                         {"comfort": 2})

    def test_guesses_hold_numbers_only(self):
        s = si.suggest_mapping(["Zeit", S_HEADER, "temp"], DEF)
        self.assertNotIn(S_HEADER, json.dumps(s))


class Words(unittest.TestCase):
    def test_every_message_is_plain_and_passes_the_wording_lint(self):
        self.assertEqual(contract.check_wording(list(si.MESSAGES.values()) + list(si.SKIP_TEXT.values()), where="messages"), [])
        for code, text in {**si.MESSAGES, **si.SKIP_TEXT}.items():
            self.assertTrue(text.endswith("."), code)
            self.assertNotRegex(text, r"[A-Za-z]{2,}Error|Traceback|None\b|\bNaN\b|undefined", code)
            self.assertEqual(set(re.findall(r"\{(\w+)\}", text)) - {"kb", "max"}, set(), code)
        for text in si.SKIP_TEXT.values():
            self.assertNotIn("{", text)

    def test_messages_hold_numbers_and_nothing_else(self):
        for code in si.MESSAGES:
            for text in (si._say(code), si._say(code, 7, 3, max=5), si._say(code, 7), si._say(code, column=3)):
                self.assertNotRegex(re.sub(r"Row \d+|[Cc]olumn \d+|\d+", "", text), r"\{|\}", code)
        self.assertEqual(si._say("time_empty", 7, 3), "Row 7, column 3: the time is empty.")
        self.assertEqual(si._say("time_empty", 7), "Row 7: the time is empty.")
        self.assertEqual(si._say("time_empty"), "The time is empty.")
        self.assertEqual(si._say("file_empty"), "The file is empty.")
        self.assertEqual(si._say("value_too_long", 2, 3, max=500), "Row 2, column 3: the text is longer than the question allows (500 characters).")
        self.assertEqual(si._say("value_too_long", 2, 3, max="500; DROP"), "Row 2, column 3: the text is longer than the question allows (5000 characters).")      # only numbers go in:
        # a text in place of the number is dropped and the default stands

    def test_every_code_the_module_can_give_has_a_message(self):
        tree = ast.parse((ROOT / "gazewake" / "survey_import.py").read_text(encoding="utf-8"))
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
                index = 1 if name == "fail" else 0 if name in ("ImportRefused", "CellProblem", "skip") else None
                if index is not None and len(node.args) > index and isinstance(node.args[index], ast.Constant) and isinstance(node.args[index].value, str):
                    used.add(node.args[index].value)
        self.assertGreater(len(used), 30)
        self.assertEqual(sorted(c for c in used if c not in si.MESSAGES and c not in si.SKIP_TEXT), [])
        self.assertEqual(sorted(c for c in si.CELL_MESSAGES if c not in used and c not in ("after_exists",)), [])         # no message that nothing can give

    def test_the_module_is_pure(self):
        """No file, no network, no log, no process: read from the source with ast, so a word in a sentence does not count."""
        tree = ast.parse((ROOT / "gazewake" / "survey_import.py").read_text(encoding="utf-8"))
        imported, calls = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add("." if node.level else (node.module or "").split(".")[0])                  # "." = a module of gazewake itself
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                calls.add(node.func.id)
        self.assertEqual(imported - {"__future__", "csv", "datetime", "hashlib", "io", "math", "re", "unicodedata", "decimal", "typing"}, {"."})         # (from . import timeutil)
        self.assertEqual(calls & {"open", "print", "exec", "eval", "compile", "__import__", "input", "breakpoint"}, set())


if __name__ == "__main__":
    unittest.main()
