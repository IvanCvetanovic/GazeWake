"""Tests of gazewake/survey.py (the pure part of the Survey feature): reading a questionnaire written as TOML text, checking one answer, writing a definition back
as text, the answers CSV and the per-minute table with the answers joined to it. Synthetic data only; no server, no files except a temporary synthetic recording.
Expectations are written out or worked out by hand (the arithmetic is in a comment), or come from the independent oracle tests/survey_oracle.py; a result is never
judged by the code that made it.
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_survey.py
"""
import csv
import datetime as dt
import io
import itertools
import json
import math
import random
import sys
import tempfile
import time
import tomllib
import unittest
import warnings
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import survey_oracle  # noqa: E402
import synthetic  # noqa: E402
from gazewake import survey as S, tidy, timeutil  # noqa: E402
from gazewake.session import Session  # noqa: E402

NS = 1_000_000_000
BOM = "\ufeff"


def utc_ns(y, mo, d, h=0, mi=0, s=0) -> int:
    return int((dt.datetime(y, mo, d, h, mi, s, tzinfo=dt.timezone.utc) - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)).total_seconds()) * NS


def parsed(text):
    r = S.parse_definition(text)
    assert r["ok"], r["errors"]
    return r["definition"]


def errors_of(text):
    r = S.parse_definition(text)
    assert not r["ok"] and r["definition"] is None and r["errors"], r
    return r["errors"]


def rows_of(data: bytes):
    """The rows of a CSV file made by the module (BOM, CRLF), as lists of text."""
    assert data.startswith(b"\xef\xbb\xbf"), "a byte-order mark comes first"
    text = data.decode("utf-8")[1:]
    assert text.endswith("\r\n")
    return list(csv.reader(io.StringIO(text, newline="")))


# a base questionnaire whose line numbers are known: line 1 id, 2 title, 3 empty, 4 [[question]], 5 id, 6 text, 7 type, 8 min, 9 max
BASE = 'id = "q1"\ntitle = "T"\n\n[[question]]\nid = "a"\ntext = "A?"\ntype = "scale"\nmin = 1\nmax = 5\n'
SECOND = '\n[[question]]\nid = "b"\ntext = "B?"\ntype = "yesno"\n'            # lines 10 to 14 when added to BASE


def q_text(**kw):
    """The TOML text of one question of type scale (a base) with the settings changed or added."""
    items = {"id": '"a"', "text": '"A?"', "type": '"scale"', "min": "1", "max": "5"}
    items.update({k: v for k, v in kw.items() if v is not None})
    for k, v in kw.items():
        if v is None:
            items.pop(k, None)
    return 'id = "q1"\n\n[[question]]\n' + "".join(f"{k} = {v}\n" for k, v in items.items())


# ---------------------------------------------------------------------------------------------------------------------------------
# the example
# ---------------------------------------------------------------------------------------------------------------------------------
class Example(unittest.TestCase):
    def test_the_example_reads_and_has_the_kinds_the_task_names(self):
        d = parsed(S.EXAMPLE_TOML)
        self.assertEqual(d["id"], S.EXAMPLE_ID)
        self.assertEqual([(q["id"], q["type"], q["when"]) for q in d["questions"]],
                         [("air_now", "scale", "at"), ("shade", "choice", "after"), ("rest_stop", "yesno", "after"), ("water_dl", "number", "after"),
                          ("comments", "text", "after")])
        scale = d["questions"][0]
        self.assertEqual((scale["min"], scale["max"], scale["min_label"], scale["max_label"]), (-3, 3, "Much too cool", "Much too warm"))
        self.assertEqual(d["questions"][1]["choices"], ["Almost none", "Some of it", "Most of it", "Almost all of it"])
        self.assertIs(d["questions"][1]["ordered"], True)
        self.assertEqual((d["questions"][3]["unit"], d["questions"][3]["low"], d["questions"][3]["high"]), ("dl", 0, 50))
        self.assertEqual(d["questions"][4]["max_chars"], 500)
        self.assertEqual(S.summarize(d), {"id": "walk_comfort", "title": "Comfort during and after the walk", "questions": 5, "after": 4, "at": 1})

    def test_the_example_is_a_code_constant_and_no_toml_file_ships_in_the_package(self):
        self.assertEqual(list((ROOT / "gazewake").rglob("*.toml")), [])
        self.assertLess(len(S.EXAMPLE_TOML.encode("utf-8")), S.MAX_DEFINITION_BYTES // 4)

    def test_the_example_wording_passes_the_lint(self):
        d = parsed(S.EXAMPLE_TOML)
        texts = [d["title"], d["intro"]] + [s for q in d["questions"] for s in [q["text"], q["help"], q.get("min_label", ""), q.get("max_label", "")] if s]
        texts += [c for q in d["questions"] for c in q.get("choices", [])]
        contract.assert_ok(contract.check_banned_words(texts, where="example") + contract.check_hedged(texts, where="example"))
        comments = [line.lstrip("# ") for line in S.EXAMPLE_TOML.splitlines() if line.startswith("#")]
        contract.assert_ok(contract.check_banned_words(comments, where="example comment") + contract.check_hedged(comments, where="example comment"))

    def test_the_example_survives_the_emitter(self):
        d = parsed(S.EXAMPLE_TOML)
        self.assertEqual(parsed(S.emit_definition(d)), d)


# ---------------------------------------------------------------------------------------------------------------------------------
# syntax errors: line and column, the same on 3.11 (message text only) and 3.14 (also attributes)
# ---------------------------------------------------------------------------------------------------------------------------------
# (name, text, line, column, code, a word of the plain sentence). The positions are the ones tomllib reports (it counts from 1; "\n" starts a new line); they are
# worked out here from the text and were checked to be the same on Python 3.11.9 and 3.14.7.
SYNTAX = [
    ("a text without quotes", 'id = walk\n', 1, 6, "syntax", "quotes"),                            # `id = ` is 5 characters: the value starts in column 6
    ("no equals sign", 'id "walk"\n', 1, 4, "syntax", "equals sign"),                              # `id ` is 3 characters
    ("two settings on a line", 'id = "a" title = "b"\n', 1, 10, "syntax", "of its own"),            # `id = "a" ` is 9 characters
    ("unclosed [[ heading", '[[question]\n', 1, 11, "syntax", "closing brackets"),                # the 11th character is the single ]
    ("unclosed [ heading", '[question\n', 1, 10, "syntax", "square brackets"),                    # the line break is the 10th character
    ("a setting twice", 'id = "a"\nid = "b"\n', 2, 9, "syntax", "already set"),                  # reported after the second value: `id = "b"` is 8 characters
    ("a line that starts with =", '= 5\n', 1, 1, "syntax", "cannot read this line"),
    ("a quote not closed on its line", 'id = "abc\n', 1, 10, "syntax", "same line"),               # the line break after `id = "abc` (9 characters) is the 10th
    ("a list that goes on with a setting", 'x = [1,\ny = 2\n', 2, 1, "syntax", "not valid"),
    ("a control character in a text", 'id = "a\x01b"\n', 1, 8, "syntax", "not allowed"),          # `id = "a` is 7 characters
    ("a NUL in a text", 'a = "x\x00"', 1, 7, "syntax", "not allowed"),                              # `a = "x` is 6 characters
    ("a backslash path", 'id = "C:\\Users"\n', 1, 11, "syntax", "hexadecimal"),                    # \U needs 8 hex digits
    ("a date as a value", 'x = 1979-05-27\nid = walk\n', 2, 6, "syntax", "quotes"),                 # the date is fine for tomllib; the second line is the first error
    ("a very short heading", '[\n', 1, 2, "syntax", "letters, digits"),
    ("60,000 opening brackets", "[" * 60000, 1, 3, "syntax", "start"),                              # [[ is a heading, the third [ cannot start a name
]
# the same, but the text ends in the middle of something: the position is just after the last character
ENDS = [
    ("a text not closed at the end", 'id = "abc', 1, 10),                                          # 9 characters: the end is column 10
    ("a list not closed at the end", 'id = "a"\nx = [1,\n', 3, 1),                                 # 9 + 8 characters, ending with a line break: line 3, column 1
    ("a key without a value", 'abc', 1, 4),
    ("an empty value at the end", 'id =', 1, 5),                                                 # 4 characters
    ("a value cut in the middle", 'id = [', 1, 7),                                               # 6 characters
]


class SyntaxErrors(unittest.TestCase):
    def test_every_error_class_has_its_line_and_column_and_a_plain_sentence(self):
        for name, text, line, column, code, word in SYNTAX:
            with self.subTest(name):
                [e] = errors_of(text)[:1]
                self.assertEqual((e["line"], e["column"], e["code"]), (line, column, code), e)
                self.assertIn(word, e["message"])
                self.assertIsNone(e["question"])
                self.assertNotIn("TOML", e["message"])
                self.assertNotIn("line ", e["message"].lower().replace("on the same line", "").replace("own line", "").replace("this line", "").replace("a line", "").replace("the line", ""))

    def test_at_end_of_document_has_its_own_sentence_and_the_position_of_the_end(self):
        for name, text, line, column in ENDS:
            with self.subTest(name):
                [e] = errors_of(text)
                self.assertEqual((e["line"], e["column"], e["code"], e["message"]), (line, column, "ends_early", S.ENDS_EARLY))
        self.assertIn("stops too early", S.ENDS_EARLY)

    def test_a_mistake_on_the_last_line_of_a_file_without_a_final_line_break_is_not_an_unfinished_text(self):
        """tomllib says "(at end of document)" for any mistake that it finds on the last line when there is no line break after it (Notepad saves like that). Only a text
        that really stops in the middle of something gets the sentence about stopping too early; the others get the sentence of their own kind, with the same position."""
        for name, text, sentence, position in (
                ("a name set twice", 'id="x"\nid="y"', "This line sets a name that is already set. Keep only one of them.", (2, 7)),          # `id="y"` is 6 characters: the end is column 7
                ("a line that changes a finished table", 'id = "x"\na = {b = 1}\na.c = 2',
                 "This line changes something that was already finished above. Write each question as its own [[question]] block.", (3, 8))):
            with self.subTest(name):
                [no_break] = errors_of(text)[:1]
                [with_break] = errors_of(text + "\n")[:1]
                self.assertEqual((no_break["code"], no_break["message"], (no_break["line"], no_break["column"])), ("syntax", sentence, position), no_break)
                self.assertEqual((with_break["code"], with_break["message"]), ("syntax", sentence))
        # and every kind of text that stops in the middle of something is still "stops too early", with or without a line break before the end
        for text in ('id = "abc', 'id = [', 'id =', 'abc', 'id = "a"\nx = {a = 1', 'id = "a"\nx = [1, 2'):
            with self.subTest(text):
                self.assertEqual(errors_of(text)[0]["code"], "ends_early")
                self.assertEqual(errors_of(text)[0]["message"], S.ENDS_EARLY)

    def test_the_position_agrees_with_the_attributes_python_3_14_adds(self):
        """On Python 3.14 the error object has lineno and colno: they must be what the message text says. (3.11 has no such attributes: the table above is the proof.)"""
        for name, text, line, column, *_ in SYNTAX:
            try:
                tomllib.loads(text)
            except tomllib.TOMLDecodeError as e:
                if hasattr(e, "lineno"):
                    self.assertEqual((e.lineno, e.colno), (line, column), name)
            except RecursionError:
                pass

    def test_the_message_of_tomllib_is_never_shown_and_every_pattern_has_a_sentence(self):
        corpus = ['a = ', 'a = 1 b = 2', '[[question]', '[x', 'a = 1\na = 2', 'a = 1\n[a]', '[a]\n[a]', 'a.b = 1\na = 2', '[[a]]\n[a]', 'a = {b = 1, b = 2}', 'a = [1,', 'a = {b = 1',
                  'a = "x\\q"', 'a = "\\u12"', 'a = "\\ud800"x', 'a = "x', 'a = "x\ny"', 'a = 2020-13-45', 'a = hello', 'a = 1\x00', '= 1', '"a" "b"', 'a = [1 2]', 'a = {b 1}',
                  '[[a]]\n[[a.b]]\n[a]', 'a = 1\n[a.b]', 'a=[1]\n[[a]]', 'a = {b = 1}\n[a.c]', '[a.b]\n[a]\nc = 1\n[a]']
        seen = set()
        for text in corpus:
            try:
                tomllib.loads(text)
            except tomllib.TOMLDecodeError as e:
                head = str(e.args[0]).rsplit(" (at ", 1)[0]
                seen.add(head.split(" ", 1)[0])
                shown = errors_of(text)[0]["message"]
                with self.subTest(text):
                    if shown != S.ENDS_EARLY:
                        self.assertNotEqual(shown, S.SYNTAX_FALLBACK, head)
                        self.assertNotIn(head, shown)
        self.assertTrue({"Invalid", "Expected", "Cannot", "Unterminated", "Illegal", "Unescaped", "Duplicate", "Unclosed"} <= seen, seen)

    def test_unknown_messages_fall_back_to_a_sentence_without_the_message(self):
        class Odd(tomllib.TOMLDecodeError):
            pass
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            e = Odd("Something new and secret-SENTINEL (at line 3, column 4)")
        r = S._syntax_error(e, "a\nb\nc = 1\n")
        self.assertEqual((r["errors"][0]["line"], r["errors"][0]["column"], r["errors"][0]["message"]), (3, 4, S.SYNTAX_FALLBACK))
        self.assertNotIn("SENTINEL", json.dumps(r))

    def test_a_byte_order_mark_and_windows_line_ends_are_fine(self):
        text = BASE.replace("\n", "\r\n")
        self.assertEqual(parsed(BOM + text), parsed(BASE))
        self.assertEqual(S.parse_definition((BOM + text).encode("utf-8"))["definition"], parsed(BASE))
        e = errors_of(BOM + 'id = "a"\r\nx = ?\r\n')[0]
        self.assertEqual((e["line"], e["column"]), (2, 5))

    def test_bytes_that_are_not_utf8_get_a_plain_sentence(self):
        for raw, word in (("id = 'a'".encode("utf-16"), "UTF-16"), (b"\xff\xfd\xfc", "UTF-8"), ("id = 'a'".encode("utf-16-be"), None)):
            with self.subTest(raw[:4]):
                r = S.parse_definition(raw)
                self.assertFalse(r["ok"])
                self.assertEqual(r["errors"][0]["code"], "bad_encoding" if word else r["errors"][0]["code"])
                if word:
                    self.assertIn(word, r["errors"][0]["message"])
        self.assertEqual(S.parse_definition(b"\xef\xbb\xbf" + BASE.encode("utf-8"))["definition"], parsed(BASE))

    def test_other_inputs_are_refused_politely(self):
        for value in (None, 5, 5.5, ["id"], {"id": 1}, object()):
            with self.subTest(repr(value)[:20]):
                r = S.parse_definition(value)
                self.assertEqual((r["ok"], r["errors"][0]["code"]), (False, "bad_text"))
        for value in ("", "  \n\t\n"):
            self.assertEqual(S.parse_definition(value)["errors"][0]["code"], "empty")
        self.assertEqual(S.parse_definition("id = 'a\ud800'")["errors"][0]["code"], "bad_encoding")        # a lone surrogate cannot be saved


# ---------------------------------------------------------------------------------------------------------------------------------
# hostile input: nothing raises, nothing hangs
# ---------------------------------------------------------------------------------------------------------------------------------
class Hostile(unittest.TestCase):
    def assert_refused(self, text, code=None):
        started = time.time()
        r = S.parse_definition(text)
        self.assertLess(time.time() - started, 5.0)
        self.assertFalse(r["ok"])
        self.assertTrue(r["errors"])
        self.assertNotIn("internal", [e["code"] for e in r["errors"]], "a crash caught by the net is not a refusal: the checks must name the problem")
        if code:
            self.assertEqual(r["errors"][0]["code"], code)
        json.dumps(r, allow_nan=False)
        return r

    def test_sixty_thousand_opening_brackets_in_every_shape(self):
        self.assert_refused("[" * 60000)
        self.assert_refused("a = " + "[" * 60000, "too_deep")                       # RecursionError inside tomllib
        self.assert_refused("a = " + "[" * 30000 + "]" * 30000, "too_deep")
        self.assert_refused("a = " + "{b=" * 3000 + "1" + "}" * 3000, "too_deep")
        self.assert_refused("[[a]]\n" * 8000)                                          # many headings: refused (no question), not slow
        self.assert_refused("[" * 60000 + "]" * 5000)
        self.assert_refused(("[a." * 20000)[:60000])

    def test_a_name_with_very_many_dotted_parts_is_refused_at_once_on_every_python(self):
        """tomllib of Python 3.11 needs time that grows with the SQUARE of the parts of one dotted name (31,800 parts in 63 KB took 16 seconds there; Python 3.14 stops with a
        RecursionError at once, which hides it). The refusal must come from our own check, with its own code and line, before tomllib is asked."""
        for n, unit in ((600, "a."), (31800, "a."), (15000, "a . ")):
            with self.subTest(parts=n, unit=unit):
                text = 'id = "slow"\n' + unit * n + "a = 1\n"
                started = time.time()
                r = self.assert_refused(text, "too_deep")
                self.assertLess(time.time() - started, 1.0)
                self.assertEqual((r["errors"][0]["line"], r["errors"][0]["column"]), (2, 1))
                self.assertIn("dots", r["errors"][0]["message"])
        for text in ('id = "slow"\n' + '"a".' * 12000 + 'a = 1\n', 'id = "slow"\n' + "'a'." * 12000 + 'a = 1\n', 'id = "slow"\n' + "." * 60000 + "\n"):
            started = time.time()
            self.assert_refused(text, "too_deep")
            self.assertLess(time.time() - started, 1.0)
        for text in ("[" + "a." * 20000 + "a]\n", "[[" + "a." * 20000 + "a]]\n", "x = {" + "a." * 20000 + "a = 1}\n"):          # a heading and an inline table are fast in tomllib, but the line is as absurd
            started = time.time()
            self.assert_refused(text, "too_deep")
            self.assertLess(time.time() - started, 1.0)
        # dots that are not parts of a name do not count: in a text, in a comment, in the numbers of a text answer limit
        fine = 'id = "walk"\nintro = "' + "." * 1500 + '"\n# ' + "." * 5000 + '\n\n[[question]]\nid = "a"\ntext = "A?"\nhelp = "' + "." * 480 + '"\ntype = "yesno"\n'
        self.assertTrue(S.parse_definition(fine)["ok"], S.parse_definition(fine)["errors"])
        edge = 'id = "walk"\n' + "a." * 499 + 'a = 1\n'                                                                           # 499 dots: read (and then refused as an unknown setting, not as too deep)
        self.assertNotEqual(S.parse_definition(edge)["errors"][0]["code"], "too_deep")
        edge = 'id = "walk"\n' + "a." * 500 + 'a = 1\n'                                                                           # 500 dots: still allowed; 501 is not
        self.assertNotEqual(S.parse_definition(edge)["errors"][0]["code"], "too_deep")
        edge = 'id = "walk"\n' + "a." * 501 + 'a = 1\n'
        self.assertEqual(S.parse_definition(edge)["errors"][0]["code"], "too_deep")
        self.assertEqual(S.MAX_KEY_PARTS, 500)

    def test_the_largest_legitimate_definitions_are_still_read(self):
        """The new check must never refuse a questionnaire that is within the limits: 200 questions, 30 choices of 100 characters, and a 2000 character introduction whose
        every character is written as a \\u escape on ONE line (12,000 characters, none of them a dot)."""
        intro = "\\u00e4" * 2000
        choices = ", ".join('"' + chr(97 + i % 26) * 99 + chr(48 + i % 10) + '"' for i in range(30))
        blocks = "".join(f'[[question]]\nid = "q{i}"\ntext = "Question {i}. Is it ok. Really."\ntype = "multi"\nchoices = [{choices}]\n' for i in range(14))
        r = S.parse_definition(f'id = "big"\nintro = "{intro}"\n' + blocks)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual((len(r["definition"]["intro"]), len(r["definition"]["questions"]), len(r["definition"]["questions"][0]["choices"])), (2000, 14, 30))
        many = 'id = "big"\n' + "".join(f'[[question]]\nid = "q{i}"\ntext = "Q{i}?"\ntype = "yesno"\n' for i in range(S.MAX_QUESTIONS))
        r = S.parse_definition(many)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(len(r["definition"]["questions"]), 200)
        dotted = 'id = "big"\ntitle = "' + "Dr. Muster, e.g. a.b.c. " * 5 + '"\n[[question]]\nid = "a"\ntext = "' + "x. " * 90 + '"\ntype = "yesno"\n'
        self.assertTrue(S.parse_definition(dotted)["ok"])

    def test_a_text_of_multibyte_characters_is_cut_by_its_bytes_not_by_its_characters(self):
        """65,536 bytes is the limit: 21,845 characters of three bytes are 65,535 bytes and fit the size check, 21,846 are 65,538 and do not; the euro sign is 3 bytes."""
        head = '# '
        ok = head + "\u20ac" * ((S.MAX_DEFINITION_BYTES - len(head)) // 3)
        self.assertLessEqual(len(ok.encode("utf-8")), S.MAX_DEFINITION_BYTES)
        self.assertNotEqual(S.parse_definition(ok)["errors"][0]["code"], "too_big")
        over = head + "\u20ac" * ((S.MAX_DEFINITION_BYTES - len(head)) // 3 + 1)
        self.assertGreater(len(over.encode("utf-8")), S.MAX_DEFINITION_BYTES)
        self.assertLess(len(over), S.MAX_DEFINITION_BYTES)                                   # fewer characters than the limit, more bytes
        self.assertEqual(S.parse_definition(over)["errors"][0]["code"], "too_big")
        self.assertEqual(S.parse_definition(over.encode("utf-8"))["errors"][0]["code"], "too_big")
        exact = "# " + "x" * (S.MAX_DEFINITION_BYTES - 2)
        self.assertNotEqual(S.parse_definition(exact)["errors"][0]["code"], "too_big")       # exactly the limit is allowed
        self.assertEqual(S.parse_definition(exact + "x")["errors"][0]["code"], "too_big")

    def test_dates_times_nan_inf_and_huge_numbers(self):
        head = 'id = "q1"\n\n[[question]]\nid = "a"\ntext = "A?"\n'
        cases = {
            "date": head + 'type = "number"\nlow = 1979-05-27\n',
            "time": head + 'type = "number"\nlow = 07:32:00\n',
            "datetime": head + 'type = "number"\nlow = 1979-05-27T07:32:00Z\n',
            "local datetime": head + 'type = "number"\nhigh = 1979-05-27T07:32:00\n',
            "nan": head + 'type = "number"\nlow = nan\n',
            "inf": head + 'type = "number"\nhigh = inf\n',
            "-inf": head + 'type = "number"\nlow = -inf\n',
            "1e999": head + 'type = "number"\nhigh = 1e999\n',
            "above the limit": head + 'type = "number"\nhigh = 1000000001\n',
            "scale 1e999": head + 'type = "scale"\nmin = 1\nmax = 1e999\n',
            "scale as float": head + 'type = "scale"\nmin = 1.0\nmax = 5\n',
            "scale out of range": head + 'type = "scale"\nmin = -101\nmax = 5\n',
            "a date as id": 'id = 1979-05-27\n',
            "a date as a text": head.replace('text = "A?"', 'text = 1979-05-27') + 'type = "yesno"\n',
            "text as a float": head + 'type = "text"\nmax_chars = 5.5\n',
            "a 4000 digit number": head + 'type = "number"\nhigh = ' + "9" * 4000 + "\n",
            "a 5000 digit number": head + 'type = "number"\nhigh = ' + "9" * 5000 + "\n",
            "hex 3000 digits": head + 'type = "number"\nhigh = 0x' + "f" * 3000 + "\n",
            "a table where a text belongs": head.replace('text = "A?"', 'text = {a = 1}') + 'type = "yesno"\n',
            "a list where a text belongs": head.replace('text = "A?"', 'text = ["x"]') + 'type = "yesno"\n',
        }
        lines = {"date": 7, "time": 7, "datetime": 7, "local datetime": 7, "nan": 7, "inf": 7, "-inf": 7, "1e999": 7, "above the limit": 7, "scale 1e999": 8, "scale as float": 7,
                 "scale out of range": 7, "a date as id": 1, "a date as a text": 5, "text as a float": 7, "a 4000 digit number": 7, "a 5000 digit number": None, "hex 3000 digits": 7,
                 "a table where a text belongs": 5, "a list where a text belongs": 5}          # (the line of the setting that is wrong; the 5000 digit number is refused by tomllib itself)
        self.assertEqual(sorted(lines), sorted(cases))
        for name, text in cases.items():
            with self.subTest(name):
                r = self.assert_refused(text, "bad_value")
                self.assertEqual(r["errors"][0]["line"], lines[name])
        self.assertEqual(self.assert_refused(cases["nan"])["errors"][0]["message"], "Question 1: 'low' is not a usable number.")
        self.assertEqual(self.assert_refused(cases["inf"])["errors"][0]["message"], "Question 1: 'high' is not a usable number.")
        self.assertEqual(self.assert_refused(cases["1e999"])["errors"][0]["message"], "Question 1: 'high' is not a usable number.")
        self.assertIn("date or time", self.assert_refused(cases["date"])["errors"][0]["message"])
        self.assertIn("Put text in quotes", self.assert_refused(cases["a date as a text"])["errors"][0]["message"])

    def test_two_choices_that_differ_only_by_the_apostrophe_a_download_adds_are_refused(self):
        """A download writes the label -3 as '-3 (one apostrophe in front, against a spreadsheet formula). With a second choice called '-3 the importer could not tell
        which one a cell means, so the questionnaire is refused when it is read."""
        q = 'id = "c"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "{}"\nchoices = [{}]\n'
        for kind in ("choice", "multi"):
            for labels in ('"-3", "\'-3", "ok"', '"+x", "\'+x"', '"-3", "\'-3"', '"-A", "\'-a"'):
                with self.subTest(kind=kind, labels=labels):
                    [e] = [x for x in errors_of(q.format(kind, labels)) if x["code"] == "bad_value"][:1]
                    self.assertIn("apostrophe", e["message"])
                    self.assertEqual(e["question"], 1)
        for labels in ('"-3", "\'3"', '"-3", "-4"', '"ab", "\'ab"', '"\'-3", "ok"', '"-3", "\'\'-3x"'):          # not twins: the guard of one is not the other
            with self.subTest(labels):
                self.assertTrue(S.parse_definition(q.format("choice", labels))["ok"], labels)

    def test_odd_characters_everywhere(self):
        head = 'id = "q1"\n\n[[question]]\n'
        for name, value in (("NUL escape", '"x\\u0000y"'), ("DEL escape", '"x\\u007fy"'), ("tab escape", '"x\\ty"'), ("newline escape", '"x\\ny"'), ("lone surrogate", '"\\ud800"'),
                            ("C1", '"x\\u0085y"')):
            with self.subTest(name):
                r = S.parse_definition(head + f'id = "a"\ntext = {value}\ntype = "yesno"\n')
                self.assertFalse(r["ok"])                                           # a control character or lone surrogate in a text is refused
                self.assertIn(r["errors"][0]["code"], ("bad_value", "syntax"))      # (tomllib itself refuses a \\ud800 escape; it reads the others)
        ok = S.parse_definition(head + 'id = "a"\ntext = "Caf\u00e9 \U0001F600 \u2028 # [x] $ % \\\\ \\""\ntype = "yesno"\n')
        self.assertTrue(ok["ok"], ok["errors"])
        self.assertEqual(ok["definition"]["questions"][0]["text"], 'Caf\u00e9 \U0001F600 \u2028 # [x] $ % \\ "')

    def test_a_huge_file_a_huge_line_and_a_huge_name_are_cut_short(self):
        self.assert_refused("# " + "x" * 70000, "too_big")
        self.assert_refused(("# " + "x" * 70000).encode("utf-8"), "too_big")
        self.assert_refused(BASE + "x" * 60000 + " = 1\n")
        long_key = "k" * 500
        [e] = [e for e in errors_of(BASE + f"{long_key} = 1\n") if e["code"] == "unknown_setting"]
        self.assertLess(len(e["message"]), 200)
        self.assertIn("k" * S.MAX_SHOWN_KEY + "...", e["message"])
        self.assertNotIn("k" * (S.MAX_SHOWN_KEY + 1), e["message"])

    def test_the_file_size_limit_is_exact(self):
        pad = "# "
        fits = BASE + pad + "x" * (S.MAX_DEFINITION_BYTES - len(BASE) - len(pad) - 1) + "\n"
        self.assertEqual(len(fits.encode("utf-8")), S.MAX_DEFINITION_BYTES)
        self.assertTrue(S.parse_definition(fits)["ok"])
        self.assertEqual(S.parse_definition(fits + "x")["errors"][0]["code"], "too_big")
        two_byte = BASE + "# " + "\u00e9" * (S.MAX_DEFINITION_BYTES // 2) + "\n"                                  # fewer characters than bytes: the BYTES count
        self.assertEqual(S.parse_definition(two_byte)["errors"][0]["code"], "too_big")

    def test_a_sentinel_in_a_value_is_never_repeated_in_a_message(self):
        sentinel = "ZQXSENTINEL"
        texts = [BASE.replace('"scale"', f'"{sentinel}"'), BASE.replace('type = "scale"', f'type = "scale"\nwhen = "{sentinel}"'),
                 BASE.replace('id = "a"', f'id = "{sentinel}"'), BASE.replace('id = "q1"', f'id = "{sentinel}"'), BASE.replace("min = 1", f'min = "{sentinel}"'),
                 BASE + f'choices = ["{sentinel}", "{sentinel}"]\n', BASE.replace('"scale"', '"choice"') + f'choices = ["{sentinel}", "{sentinel}", "={sentinel}"]\n',
                 BASE.replace('text = "A?"', f'text = {sentinel}'), BASE.replace('title = "T"', f'title = {sentinel}'), BASE + f'required = "{sentinel}"\n',
                 BASE + f'help = ["{sentinel}"]\n', f'id = "q1"\nformat = "{sentinel}"\n[[question]]\nid = "a"\n', BASE.replace('"scale"', '"choice"') + f'choices = "{sentinel}"\n']
        for text in texts:
            r = S.parse_definition(text)
            with self.subTest(text[:60]):
                self.assertFalse(r["ok"])
                self.assertNotIn(sentinel, json.dumps(r))


# ---------------------------------------------------------------------------------------------------------------------------------
# ids
# ---------------------------------------------------------------------------------------------------------------------------------
class Ids(unittest.TestCase):
    GOOD = ["a", "z", "a1", "walk_comfort", "a_b_c", "x9", "a" * 40, "q" + "9" * 39, "a__b", "a_", "console", "nulled", "com", "com10", "lpt", "lpt0", "conx", "xcon",
            "answers", "in_minute", "code", "codes", "x_codes", "after", "repeated", "after_repeat"]
    DEVICES = ["con", "prn", "aux", "nul"] + [f"com{i}" for i in range(1, 10)] + [f"lpt{i}" for i in range(1, 10)]
    RESERVED = ["answers_in_minute", "after_repeated", "x_code", "a_code", "code_code", "vote_code", "q1_code"]
    BAD = ["", " ", "A", "Warm", "1a", "_a", "a b", "a-b", "a.b", "a/b", "a\\b", "a:b", "..", "a" * 41, "\u00e4", "a\u00e4", "a\n", "\na", "a\u0000", "a ", " a", "\u0430", "ａ", "con.txt",
           "a\u202e", None, 5, ["a"], b"a"]

    def test_good_ids(self):
        for v in self.GOOD:
            with self.subTest(v):
                self.assertIsNone(S.check_id(v))

    def test_device_names_are_refused_as_questionnaire_and_as_question_ids(self):
        for v in self.DEVICES:
            with self.subTest(v):
                self.assertIn("devices", S.check_id(v))
                e = errors_of(BASE.replace('id = "q1"', f'id = "{v}"'))[0]
                self.assertEqual((e["code"], e["line"], e["question"]), ("bad_id", 1, None))
                e = errors_of(BASE.replace('id = "a"', f'id = "{v}"'))[0]
                self.assertEqual((e["code"], e["line"], e["question"]), ("bad_id", 5, 1))
        self.assertEqual(len(self.DEVICES), 22)

    def test_reserved_ids_and_the_code_suffix(self):
        for v in self.RESERVED:
            with self.subTest(v):
                self.assertIn("kept for a column", S.check_id(v))
                self.assertEqual(errors_of(BASE.replace('id = "a"', f'id = "{v}"'))[0]["code"], "bad_id")
                self.assertEqual(errors_of(BASE.replace('id = "q1"', f'id = "{v}"'))[0]["code"], "bad_id")

    def test_bad_ids(self):
        for v in self.BAD:
            with self.subTest(repr(v)):
                self.assertIsInstance(S.check_id(v), str)

    def test_a_trailing_line_break_does_not_slip_through(self):
        self.assertIsNotNone(S.check_id("walk\n"))
        e = errors_of(BASE.replace('id = "a"', 'id = "a\\n"'))[0]
        self.assertEqual(e["code"], "bad_id")

    def test_a_usable_id_is_returned_even_when_something_else_is_wrong(self):
        r = S.parse_definition(BASE.replace('type = "scale"', 'type = "nope"'))
        self.assertEqual((r["ok"], r["id"]), (False, "q1"))
        self.assertIsNone(S.parse_definition(BASE.replace('id = "q1"', 'id = "Q1"'))["id"])

    def test_columns_of_every_generated_definition_are_unique(self):
        """The columns the table adds are built from ids: reserved names keep them apart (question ids are unique inside a questionnaire)."""
        rnd = random.Random(5)
        for _ in range(100):
            d = random_definition(rnd)
            cols = S.appended_columns(d, True)
            self.assertEqual(len(cols), len(set(cols)), cols)
            self.assertTrue(all(c.startswith(f"survey_{d['id']}_") for c in cols))


# ---------------------------------------------------------------------------------------------------------------------------------
# semantic errors and limits
# ---------------------------------------------------------------------------------------------------------------------------------
class Semantics(unittest.TestCase):
    def test_a_minimal_definition_per_type_gets_its_defaults(self):
        d = parsed('id = "m"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "scale"\nmin = 1\nmax = 5\n')
        self.assertEqual(d, {"id": "m", "title": "m", "intro": "", "format": 1, "questions": [
            {"id": "a", "text": "A?", "type": "scale", "when": "after", "required": False, "help": "", "min": 1, "max": 5, "min_label": "", "max_label": ""}]})
        full = {"yesno": '', "text": '', "number": '', "multi": 'choices = ["x"]\n', "choice": 'choices = ["x", "y"]\n'}
        got = {t: parsed(f'id = "m"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "{t}"\n{extra}')["questions"][0] for t, extra in full.items()}
        self.assertEqual(got["yesno"], {"id": "a", "text": "A?", "type": "yesno", "when": "after", "required": False, "help": ""})
        self.assertEqual(got["text"]["max_chars"], S.DEFAULT_TEXT_CHARS)
        self.assertEqual((got["number"]["unit"], got["number"]["low"], got["number"]["high"]), ("", None, None))
        self.assertEqual((got["multi"]["choices"], "ordered" in got["multi"]), (["x"], False))
        self.assertEqual((got["choice"]["choices"], got["choice"]["ordered"]), (["x", "y"], False))

    def test_unknown_settings_get_a_did_you_mean(self):
        errs = errors_of(BASE.replace('type = "scale"', 'tpye = "scale"'))
        self.assertEqual([(e["code"], e["question"], e["line"]) for e in errs], [("missing_setting", 1, 4), ("unknown_setting", 1, 7)])
        self.assertEqual(errs[1]["message"], "Question 1 has the setting 'tpye', which GazeWake does not know. Did you mean 'type'?")
        top = errors_of('id = "q"\ntitel = "x"\n' + BASE[BASE.index("[[question]]"):])
        self.assertEqual((top[0]["code"], top[0]["line"], top[0]["question"]), ("unknown_setting", 2, None))
        self.assertIn("Did you mean 'title'?", top[0]["message"])
        qs = errors_of('id = "q"\n[[questions]]\nid = "a"\n')
        self.assertIn("Did you mean 'question'?", qs[0]["message"])
        self.assertNotIn("Did you mean", errors_of(BASE + "zzzzzz = 1\n")[0]["message"])

    def test_a_setting_of_another_type_is_named_as_such(self):
        e = errors_of(BASE + 'choices = ["a", "b"]\n')[0]
        self.assertEqual((e["code"], e["question"], e["line"]), ("unknown_setting", 1, 10))
        self.assertEqual(e["message"], "Question 1 is a scale question, so the setting 'choices' does not belong to it.")

    def test_missing_settings(self):
        for drop, word in (("id", "'id'"), ("text", "'text'"), ("type", "'type'"), ("min", "'min'"), ("max", "'max'")):
            with self.subTest(drop):
                errs = errors_of(q_text(**{drop: None}))
                self.assertEqual((errs[0]["code"], errs[0]["question"], errs[0]["line"]), ("missing_setting", 1, 3))      # the line of [[question]]
                self.assertIn(word, errs[0]["message"])
        self.assertEqual(errors_of('id = "q"\n')[0]["code"], "missing_setting")
        self.assertEqual(errors_of('title = "x"\n[[question]]\nid = "a"\n')[0]["code"], "missing_setting")
        self.assertIn("needs the setting 'choices'", errors_of(q_text(type='"choice"', min=None, max=None))[0]["message"])

    def test_bad_values_by_setting(self):
        cases = [
            ("type is unknown", q_text(type='"scal"'), "Did you mean 'scale'?"),
            ("when is unknown", q_text(when='"later"'), "'when' must be"),
            ("required is a text", q_text(required='"yes"'), "true or false"),
            ("text is empty", q_text(text='"  "'), "empty"),
            ("text is long", q_text(text='"' + "x" * 301 + '"'), "longer than 300"),
            ("help is long", q_text(help='"' + "x" * 501 + '"'), "longer than 500"),
            ("a line break in text", q_text(text='"a\\nb"'), "control character"),
            ("min above max", q_text(min="5", max="1"), "smaller than 'max'"),
            ("min equals max", q_text(min="3", max="3"), "smaller than 'max'"),
            ("min below the limit", q_text(min="-101"), "-100 and 100"),
            ("max above the limit", q_text(max="101"), "-100 and 100"),
            ("a long label", q_text(min_label='"' + "x" * 61 + '"'), "longer than 60"),
            ("format 2", 'id = "q"\nformat = 2\n[[question]]\nid = "a"\ntext = "A?"\ntype = "yesno"\n', "reads format 1"),
            ("title is long", 'id = "q"\ntitle = "' + "x" * 121 + '"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "yesno"\n', "longer than 120"),
            ("intro is long", 'id = "q"\nintro = "' + "x" * 2001 + '"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "yesno"\n', "longer than 2000"),
            ("question as a single table", 'id = "q"\n[question]\nid = "a"\n', "[[question]]"),
            ("question as a number", 'id = "q"\nquestion = 5\n', "[[question]]"),
            ("a question that is not a table", 'id = "q"\nquestion = [1, 2]\n', "not written as a [[question]] block"),
        ]
        for name, text, word in cases:
            with self.subTest(name):
                self.assertTrue(any(word in e["message"] for e in errors_of(text)), (word, errors_of(text)))

    def test_choices_and_their_labels(self):
        def choice(*labels, kind="choice", extra=""):
            items = ", ".join(json.dumps(x) for x in labels)
            return f'id = "q"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "{kind}"\n{extra}choices = [{items}]\n'
        self.assertEqual(parsed(choice(" Yes ", "No"))["questions"][0]["choices"], ["Yes", "No"])               # spaces at the ends are dropped
        self.assertEqual(parsed(choice("-3 cold", "+3 hot"))["questions"][0]["choices"], ["-3 cold", "+3 hot"])  # a leading - or + is fine (the export guards it)
        self.assertEqual(parsed(choice("a;b", "c"))["questions"][0]["choices"], ["a;b", "c"])                  # a semicolon is fine for a single choice
        self.assertEqual(parsed(choice("only", kind="multi"))["questions"][0]["choices"], ["only"])
        for name, text, word in (("one choice", choice("only"), "needs 2 to 30"), ("no choices", choice(), "needs 2 to 30"), ("multi none", choice(kind="multi"), "needs 1 to 30"),
                                 ("31 choices", choice(*[f"c{i}" for i in range(31)]), "needs 2 to 30"), ("duplicate", choice("A", "A"), "same as an earlier"),
                                 ("duplicate by case", choice("Yes", " yes"), "same as an earlier"), ("empty", choice("A", "  "), "is empty"),
                                 ("starts with =", choice("A", "=B"), "starts with ="), ("starts with @", choice("A", "@B"), "starts with @"),
                                 ("a long label", choice("A", "x" * 101), "longer than 100"), ("a number", 'id = "q"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "choice"\nchoices = ["A", 5]\n', "must be text"),
                                 ("semicolon in multi", choice("a;b", "c", kind="multi"), "semicolon"), ("not a list", 'id = "q"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "choice"\nchoices = "A"\n', "list"),
                                 ("a line break", choice("A", "x\ny"), "control character")):
            with self.subTest(name):
                self.assertTrue(any(word in e["message"] for e in errors_of(text)), (word, errors_of(text)))
        self.assertEqual(len(parsed(choice(*[f"c{i}" for i in range(30)]))["questions"][0]["choices"]), 30)
        self.assertEqual(len(parsed(choice("A", "x" * 100))["questions"][0]["choices"][1]), 100)
        self.assertEqual(parsed(choice("A", "B", extra="ordered = true\n"))["questions"][0]["ordered"], True)

    def test_number_bounds_and_text_length_settings(self):
        base = 'id = "q"\n[[question]]\nid = "a"\ntext = "A?"\n'
        d = parsed(base + 'type = "number"\nunit = "dl"\nlow = 0.5\nhigh = 2.0\n')["questions"][0]
        self.assertEqual((d["low"], d["high"], type(d["high"])), (0.5, 2, int))                                # 2.0 is kept as the whole number 2
        d = parsed(base + 'type = "number"\nlow = -1000000000\nhigh = 1000000000\n')["questions"][0]
        self.assertEqual((d["low"], d["high"]), (-10 ** 9, 10 ** 9))
        for text, word in ((base + 'type = "number"\nlow = 3\nhigh = 2\n', "not be larger"), (base + 'type = "number"\nunit = "' + "x" * 21 + '"\n', "longer than 20"),
                           (base + 'type = "text"\nmax_chars = 0\n', "between 1 and 2000"), (base + 'type = "text"\nmax_chars = 2001\n', "between 1 and 2000"),
                           (base + 'type = "number"\nlow = "0"\n', "must be a number")):
            with self.subTest(text[-30:]):
                self.assertTrue(any(word in e["message"] for e in errors_of(text)), errors_of(text))
        self.assertEqual(parsed(base + 'type = "text"\nmax_chars = 2000\n')["questions"][0]["max_chars"], 2000)

    def test_duplicate_question_ids(self):
        e = errors_of(BASE + SECOND.replace('"b"', '"a"'))
        self.assertEqual([(x["code"], x["question"], x["line"]) for x in e], [("duplicate_id", 2, 12)])
        self.assertEqual(e[0]["message"], "Question 2 uses the same id as question 1. Every question needs an id of its own.")

    def test_line_hints_are_given_only_when_they_can_be_trusted(self):
        text = BASE + SECOND.replace('type = "yesno"', 'type = "yesnoo"')
        e = errors_of(text)[0]
        self.assertEqual((e["code"], e["question"], e["line"], e["column"]), ("bad_value", 2, 14, 1))
        tricky = BASE.replace('text = "A?"', 'text = """\n[[question]]\n"""') + SECOND.replace('type = "yesno"', 'type = "yesnoo"')       # a heading inside a text fools the scan
        e = [x for x in errors_of(tricky) if x["question"] == 2][0]
        self.assertEqual((e["code"], e["question"], e["line"]), ("bad_value", 2, None))                         # no line is better than a wrong one

    def test_line_hints_work_for_a_file_with_windows_line_ends(self):
        text = (BASE + SECOND.replace('"b"', '"a"')).replace("\n", "\r\n")                                # what Notepad saves
        e = errors_of(text)
        self.assertEqual([(x["code"], x["question"], x["line"], x["column"]) for x in e], [("duplicate_id", 2, 12, 1)])
        self.assertEqual([(x["code"], x["line"]) for x in errors_of(BOM + text.replace('"a"', '"con"', 1))][0], ("bad_id", 5))

    def test_the_count_limits(self):
        def many(n):
            return 'id = "q"\n' + "".join(f'[[question]]\nid = "q{i}"\ntext = "T"\ntype = "yesno"\n' for i in range(n))
        self.assertEqual(len(parsed(many(S.MAX_QUESTIONS))["questions"]), 200)
        self.assertEqual(errors_of(many(S.MAX_QUESTIONS + 1))[0]["code"], "too_many")
        bad = 'id = "q"\n' + "".join(f'[[question]]\nid = "Q{i}"\ntext = "T"\ntype = "yesno"\n' for i in range(60))
        errs = errors_of(bad)
        self.assertEqual(len(errs), S.MAX_ERRORS + 1)
        self.assertEqual(errs[-1]["code"], "more_errors")

    def test_a_scale_may_be_a_minus_three_to_plus_three_vote(self):
        d = parsed(q_text(min="-3", max="+3"))["questions"][0]
        self.assertEqual((d["min"], d["max"]), (-3, 3))
        d = parsed(q_text(min="-100", max="100"))["questions"][0]
        self.assertEqual((d["min"], d["max"]), (-100, 100))

    def test_every_sentence_passes_the_wording_lint(self):
        sentences = [s for _, s in S._SYNTAX_PLAIN] + [S.ENDS_EARLY, S.SYNTAX_FALLBACK]
        for v in Ids.DEVICES + Ids.RESERVED + Ids.BAD:
            sentences.append(S.check_id(v) or "")
        seen_codes = set()
        sources = [BASE.replace('id = "a"', 'id = "con"'), BASE.replace('type = "scale"', 'tpye = "scale"'), BASE + 'choices = ["a"]\n', q_text(min="5", max="1"), q_text(type='"scal"'), BASE + SECOND.replace('"b"', '"a"'),
                   "", "a = " + "[" * 5000, "# " + "x" * 70000, "id = walk\n", 'id = "abc', 'id = "q"\nformat = 2\n', b"\xff\xfe", None, q_text(text='"' + "x" * 400 + '"'),
                   'id = "q"\nquestion = 5\n', 'id = "q"\n', "a = " + "9" * 5000, q_text(required='"x"'), q_text(when='"x"'), 'id = "q"\n[[question]]\nid = "a"\ntext = "t"\ntype = "number"\nlow = nan\n']
        for src in sources:
            for e in S.parse_definition(src)["errors"]:
                sentences.append(e["message"])
                seen_codes.add(e["code"])
        contract.assert_ok(contract.check_banned_words(sentences, where="survey sentence") + contract.check_hedged(sentences, where="survey sentence"))
        self.assertTrue({"syntax", "ends_early", "too_deep", "too_big", "empty", "bad_text", "bad_encoding", "bad_value", "bad_id", "duplicate_id", "unknown_setting",
                         "missing_setting", "bad_value"} <= seen_codes, seen_codes)
        for s in sentences:
            if s:
                self.assertIn(s[-1], ".?", s)                                   # a sentence, or the "Did you mean ...?" question at the end of one
                self.assertNotIn("\n", s)
                self.assertGreater(s.count(" "), 2, s)


# ---------------------------------------------------------------------------------------------------------------------------------
# validate_answer
# ---------------------------------------------------------------------------------------------------------------------------------
def question(kind, **kw):
    base = {"id": "q", "text": "Q?", "type": kind, "when": "after", "required": False, "help": ""}
    base.update(kw)
    return base


SCALE_5 = question("scale", min=1, max=5, min_label="", max_label="")
SCALE_3 = question("scale", min=-3, max=3, min_label="", max_label="")
CHOICE = question("choice", choices=["A", "B", "C"], ordered=False)
MULTI = question("multi", choices=["A", "B", "C"])
NUM_0_10 = question("number", unit="", low=0, high=10)
NUM_FREE = question("number", unit="", low=None, high=None)
TEXT_10 = question("text", max_chars=10)
YESNO = question("yesno")
NAN, INF = math.nan, math.inf

# (question, value, accepted?, the kept value or the refusal code)
ANSWERS = [
    (SCALE_5, 1, True, 1), (SCALE_5, 5, True, 5), (SCALE_5, 3, True, 3), (SCALE_5, 5.0, True, 5), (SCALE_5, 1.0, True, 1),
    (SCALE_5, 0, False, "out_of_range"), (SCALE_5, 6, False, "out_of_range"), (SCALE_5, -1, False, "out_of_range"), (SCALE_5, 5.5, False, "not_whole"),
    (SCALE_5, 0.5, False, "not_whole"), (SCALE_5, True, False, "wrong_type"), (SCALE_5, False, False, "wrong_type"), (SCALE_5, "5", False, "wrong_type"),
    (SCALE_5, None, False, "wrong_type"), (SCALE_5, [3], False, "wrong_type"), (SCALE_5, NAN, False, "not_finite"), (SCALE_5, INF, False, "not_finite"),
    (SCALE_5, -INF, False, "not_finite"), (SCALE_5, 10 ** 400, False, "out_of_range"), (SCALE_5, 1e400, False, "not_finite"), (SCALE_5, b"3", False, "wrong_type"),
    (SCALE_3, -3, True, -3), (SCALE_3, 3, True, 3), (SCALE_3, 0, True, 0), (SCALE_3, -0.0, True, 0), (SCALE_3, -4, False, "out_of_range"), (SCALE_3, 4, False, "out_of_range"),
    (SCALE_3, -3.0, True, -3), (SCALE_3, "-3", False, "wrong_type"),
    (CHOICE, "A", True, "A"), (CHOICE, "C", True, "C"), (CHOICE, "a", False, "not_a_choice"), (CHOICE, "", False, "not_a_choice"), (CHOICE, "D", False, "not_a_choice"),
    (CHOICE, 1, False, "wrong_type"), (CHOICE, ["A"], False, "wrong_type"), (CHOICE, None, False, "wrong_type"), (CHOICE, True, False, "wrong_type"),
    (MULTI, ["A"], True, ["A"]), (MULTI, ["C", "A"], True, ["A", "C"]), (MULTI, ["A", "B", "C"], True, ["A", "B", "C"]), (MULTI, [], False, "empty"),
    (MULTI, ["A", "A"], False, "duplicate_choice"), (MULTI, ["D"], False, "not_a_choice"), (MULTI, ["A", "D"], False, "not_a_choice"), (MULTI, "A", False, "wrong_type"),
    (MULTI, ["A", 1], False, "wrong_type"), (MULTI, ("A",), False, "wrong_type"), (MULTI, None, False, "wrong_type"),
    (NUM_0_10, 0, True, 0), (NUM_0_10, 10, True, 10), (NUM_0_10, 2.5, True, 2.5), (NUM_0_10, 3.0, True, 3), (NUM_0_10, -0.1, False, "out_of_range"),
    (NUM_0_10, 10.01, False, "out_of_range"), (NUM_0_10, NAN, False, "not_finite"), (NUM_0_10, INF, False, "not_finite"), (NUM_0_10, True, False, "wrong_type"),
    (NUM_0_10, "3", False, "wrong_type"), (NUM_0_10, None, False, "wrong_type"),
    (NUM_FREE, 10 ** 9, True, 10 ** 9), (NUM_FREE, 1e9, True, 10 ** 9), (NUM_FREE, -1e9, True, -10 ** 9), (NUM_FREE, 10 ** 9 + 1, False, "out_of_range"),
    (NUM_FREE, 1e9 + 1000, False, "out_of_range"), (NUM_FREE, 10 ** 400, False, "out_of_range"), (NUM_FREE, 1e-7, True, 1e-07), (NUM_FREE, -2.25, True, -2.25),
    (NUM_FREE, 1e300, False, "out_of_range"),
    (TEXT_10, "hello", True, "hello"), (TEXT_10, "x" * 10, True, "x" * 10), (TEXT_10, "x" * 11, False, "too_long"), (TEXT_10, "", False, "empty"), (TEXT_10, "   ", False, "empty"),
    (TEXT_10, "a\nb", True, "a\nb"), (TEXT_10, "a\tb", False, "bad_characters"), (TEXT_10, "a\x00b", False, "bad_characters"), (TEXT_10, "a\rb", False, "bad_characters"),
    (TEXT_10, "a\x7fb", False, "bad_characters"), (TEXT_10, "\ud800", False, "bad_characters"), (TEXT_10, 5, False, "wrong_type"), (TEXT_10, None, False, "wrong_type"),
    (TEXT_10, "\U0001F600 ok", True, "\U0001F600 ok"), (TEXT_10, "=1+1", True, "=1+1"),
    (YESNO, True, True, True), (YESNO, False, True, False), (YESNO, 1, False, "wrong_type"), (YESNO, 0, False, "wrong_type"), (YESNO, "yes", False, "wrong_type"),
    (YESNO, None, False, "wrong_type"),
]


class ValidateAnswer(unittest.TestCase):
    def test_the_table_of_accepted_and_refused_values(self):
        for q, value, ok, expect in ANSWERS:
            with self.subTest(f"{q['type']} {value!r:.30}"):
                r = S.validate_answer(q, value)
                self.assertEqual(r["ok"], ok, r)
                if ok:
                    self.assertEqual(r["value"], expect)
                    self.assertIs(type(r["value"]), type(expect))
                    self.assertEqual((r["reason"], r["code"]), (None, None))
                else:
                    self.assertEqual((r["value"], r["code"]), (None, expect))
                    self.assertIsInstance(r["reason"], str)
                json.dumps(r, allow_nan=False)

    def test_a_number_question_whose_low_and_high_are_the_same_accepts_exactly_that_number(self):
        text = 'id = "n"\n[[question]]\nid = "a"\ntext = "A?"\ntype = "number"\nlow = {}\nhigh = {}\n'
        d = parsed(text.format(5, 5))["questions"][0]
        self.assertEqual([S.validate_answer(d, v)["ok"] for v in (4, 5, 6, 4.999, 5.001)], [False, True, False, False, False])
        d = parsed(text.format("5.5", "5.5"))["questions"][0]
        self.assertEqual([S.validate_answer(d, v)["ok"] for v in (5, 5.5, 6)], [False, True, False])
        self.assertEqual(errors_of(text.format(5, 4))[0]["message"], "Question 1: 'low' must not be larger than 'high'.")

    def test_the_reasons_are_plain_sentences_with_the_numbers_of_the_question(self):
        self.assertEqual(S.validate_answer(SCALE_3, 4)["reason"], "Choose a whole number from -3 to 3.")
        self.assertEqual(S.validate_answer(NUM_0_10, -1)["reason"], "The number must be at least 0.")
        self.assertEqual(S.validate_answer(NUM_0_10, 11)["reason"], "The number must be at most 10.")
        self.assertEqual(S.validate_answer(TEXT_10, "x" * 11)["reason"], "The text is longer than 10 characters.")
        self.assertEqual(S.validate_answer(YESNO, 1)["reason"], "Answer yes or no.")
        reasons = {S.validate_answer(q, v)["reason"] for q, v, ok, _ in ANSWERS if not ok}
        contract.assert_ok(contract.check_banned_words(sorted(reasons), where="reason") + contract.check_hedged(sorted(reasons), where="reason"))
        self.assertTrue(all(r.endswith(".") for r in reasons))

    def test_the_limit_of_a_text_answer_is_the_smaller_of_the_question_and_2000(self):
        big = question("text", max_chars=S.MAX_TEXT_ANSWER_CHARS)
        self.assertTrue(S.validate_answer(big, "x" * 2000)["ok"])
        self.assertEqual(S.validate_answer(big, "x" * 2001)["code"], "too_long")
        self.assertTrue(S.validate_answer(question("text"), "x" * S.DEFAULT_TEXT_CHARS)["ok"])
        self.assertEqual(S.validate_answer(question("text", max_chars=99999), "x" * 2001)["code"], "too_long")

    def test_it_never_raises(self):
        weird = [object(), {1: 2}, {"a"}, 1j, b"x", bytearray(b"x"), range(3), lambda: 1, float, 10 ** 5000, -10 ** 5000, "\x00" * 5, [[]], [None], {}]
        for q in (SCALE_5, CHOICE, MULTI, NUM_0_10, NUM_FREE, TEXT_10, YESNO, {"type": "nope"}, {}):
            for v in weird:
                r = S.validate_answer(q, v)
                self.assertFalse(r["ok"])

    def test_a_subclass_of_int_or_str_is_not_a_number_or_a_text(self):
        class I(int):
            pass

        class T(str):
            pass
        self.assertFalse(S.validate_answer(SCALE_5, I(3))["ok"])
        self.assertFalse(S.validate_answer(CHOICE, T("A"))["ok"])


class AnswerRecords(unittest.TestCase):
    D = parsed(S.EXAMPLE_TOML)

    def check(self, record, duration=1000.0):
        return S.check_answer_record(self.D, record, duration)

    def test_time_rules(self):
        ok = self.check({"q": "air_now", "t_ms": 500, "v": -3})
        self.assertEqual((ok["ok"], ok["record"]), (True, {"q": "air_now", "t_ms": 500, "v": -3}))
        self.assertTrue(self.check({"q": "air_now", "t_ms": 1000.0, "v": 0})["ok"])                          # the very end is allowed
        self.assertTrue(self.check({"q": "air_now", "t_ms": 0, "v": 0})["ok"])
        for t, code in ((None, "needs_time"), (1000.1, "bad_time"), (-0.1, "bad_time"), (NAN, "bad_time"), (INF, "bad_time"), (True, "bad_time"), ("5", "bad_time"), (1e11, "bad_time")):
            with self.subTest(repr(t)):
                self.assertEqual(self.check({"q": "air_now", "t_ms": t, "v": 0})["code"], code)
        self.assertTrue(S.check_answer_record(self.D, {"q": "air_now", "t_ms": 5e9, "v": 0}, None)["ok"])
        self.assertEqual(S.check_answer_record(self.D, {"q": "air_now", "t_ms": 5e10, "v": 0}, None)["code"], "bad_time")
        self.assertEqual(self.check({"q": "shade", "t_ms": 5, "v": "Most of it"})["code"], "has_time")
        self.assertTrue(self.check({"q": "shade", "t_ms": None, "v": "Most of it"})["ok"])

    def test_questions_values_and_skips(self):
        self.assertEqual(self.check({"q": "nope", "t_ms": None, "v": 1})["code"], "unknown_question")
        self.assertEqual(self.check({"q": 5, "v": 1})["code"], "unknown_question")
        self.assertEqual(self.check({"q": ["shade"], "v": 1})["code"], "unknown_question")
        for bad in ("x", 5, None, [1], ("a",)):
            self.assertEqual(self.check(bad)["code"], "bad_record")
        self.assertEqual(self.check({"q": "air_now", "t_ms": 5, "v": 4})["code"], "out_of_range")
        self.assertEqual(self.check({"q": "shade", "t_ms": None, "v": "Sunny"})["code"], "not_a_choice")
        skipped = self.check({"q": "air_now", "t_ms": 10, "v": None, "skipped": True, "id": "x", "src": "import"})
        self.assertEqual(skipped["record"], {"q": "air_now", "t_ms": 10, "v": None, "skipped": True})             # other keys are not returned
        self.assertEqual(self.check({"q": "air_now", "t_ms": 10, "v": 3, "skipped": True})["code"], "bad_record")
        self.assertEqual(self.check({"q": "air_now", "t_ms": 10, "v": 3, "skipped": "yes"})["code"], "bad_record")
        self.assertEqual(self.check({"q": "air_now", "t_ms": 10, "v": None})["code"], "wrong_type")             # no value and not skipped
        self.assertTrue(self.check({"q": "air_now", "t_ms": 10, "v": 3, "skipped": False})["ok"])
        self.assertEqual(S.check_answer_record({"questions": 5}, {"q": "a"}, 1)["code"], "bad_record")           # never raises
        for r in (self.check({"q": "nope"}), self.check({"q": "air_now", "t_ms": 5, "v": 4})):
            self.assertIsNone(r["record"])
            self.assertTrue(r["reason"].endswith("."))

    def test_status_of_a_stored_answer_after_the_questionnaire_changed(self):
        d = self.D
        self.assertEqual(S.answer_status(d, {"q": "air_now", "t_ms": 5, "v": 3}), "ok")
        self.assertEqual(S.answer_status(d, {"q": "air_now", "t_ms": 5, "v": None, "skipped": True}), "ok")
        self.assertEqual(S.answer_status(d, {"q": "gone", "t_ms": 5, "v": 3}), "not_in_questionnaire")
        self.assertEqual(S.answer_status(d, {"q": "air_now", "t_ms": 5, "v": 9}), "no_longer_fits")                 # the scale is shorter now
        self.assertEqual(S.answer_status(d, {"q": "air_now", "t_ms": None, "v": 1}), "no_longer_fits")             # it was an "after" question
        self.assertEqual(S.answer_status(d, {"q": "shade", "t_ms": 5.0, "v": "Most of it"}), "no_longer_fits")      # and the other way round
        self.assertEqual(S.answer_status(d, {"q": "shade", "t_ms": None, "v": "Gone label"}), "no_longer_fits")
        self.assertEqual(S.answer_status(d, {"q": "comments", "t_ms": None, "v": 5}), "no_longer_fits")
        self.assertEqual(S.answer_status(d, "nonsense"), "no_longer_fits")
        self.assertEqual(S.answer_status({}, {"q": "a"}), "no_longer_fits")


# ---------------------------------------------------------------------------------------------------------------------------------
# the emitter
# ---------------------------------------------------------------------------------------------------------------------------------
STRINGS = ["", "plain", 'say "hi"', "back\\slash", "tab\there", "line\nbreak", "cr\rlf", "crlf\r\nx", "nul\x00char", "del\x7fchar", "bell\x07", "esc\x1b[0m", "emoji \U0001F600 \U0001F469\u200d\U0001F469\u200d\U0001F467",
           "sep\u2028and\u2029", "bom\ufeffinside", "C1\x85\x9f", "# [x] $ % = ' ''' \"\"\"", "trailing\\", "\\u0041 literally", "\u00fcn\u00ef", "\u00a0nbsp", "'single'",
           "\"\"\"triple\"\"\"", "[[question]]", "a = 1\nb = 2", "\u202e", "-3", "=SUM(A1)"]


class Emitter(unittest.TestCase):
    def test_every_string_round_trips_through_tomllib(self):
        for s in STRINGS:
            with self.subTest(repr(s)):
                emitted = S.toml_string(s)
                self.assertEqual(tomllib.loads("a = " + emitted)["a"], s)
                self.assertTrue(all(32 <= ord(c) < 127 or ord(c) > 159 for c in emitted), "no raw control character is written")
                self.assertNotIn("\u2028", emitted)
        self.assertEqual(S.toml_string('a"b\\c\nd'), '"a\\"b\\\\c\\nd"')
        self.assertEqual(S.toml_string("\x00\x7f"), '"\\u0000\\u007f"')
        self.assertEqual(S.toml_string("\U0001F600"), '"\U0001F600"')
        self.assertEqual(S.toml_string("\u2028"), '"\\u2028"')

    def test_every_character_round_trips(self):
        rnd = random.Random(11)
        pool = [chr(c) for c in list(range(0, 0x250)) + [0x2028, 0x2029, 0xFEFF, 0x200D, 0x1F600, 0x10FFFF, 0xFFFD, 0xE000]]
        for _ in range(400):
            s = "".join(rnd.choice(pool) for _ in range(rnd.randint(0, 30)))
            self.assertEqual(tomllib.loads("a = " + S.toml_string(s))["a"], s, repr(s))
        for c in pool:
            self.assertEqual(tomllib.loads("a = " + S.toml_string(c))["a"], c, hex(ord(c)))

    def test_a_lone_surrogate_and_non_text_cannot_be_written(self):
        for bad in ("\ud800", "a\udfffb", None, 5, b"x"):
            with self.subTest(repr(bad)):
                with self.assertRaises(ValueError):
                    S.toml_string(bad)

    def test_the_text_of_a_small_definition_is_exactly_this(self):
        d = {"id": "heat", "title": "Heat \u2013 \"check\"", "intro": "Line one.\nLine two.", "format": 1, "questions": [
            {"id": "vote", "text": "Warm?", "type": "scale", "when": "at", "required": True, "help": "", "min": -3, "max": 3, "min_label": "cool", "max_label": ""},
            {"id": "shade", "text": "Shade?", "type": "choice", "when": "after", "required": False, "help": "Pick one.", "choices": ["-less", "+more"], "ordered": True},
            {"id": "water", "text": "Water", "type": "number", "when": "after", "required": False, "help": "", "unit": "dl", "low": 0, "high": 2.5},
            {"id": "note", "text": "Note", "type": "text", "when": "after", "required": False, "help": "", "max_chars": 80},
            {"id": "rest", "text": "Rest?", "type": "yesno", "when": "after", "required": False, "help": ""}]}
        want = ('id = "heat"\ntitle = "Heat \u2013 \\"check\\""\nintro = "Line one.\\nLine two."\nformat = 1\n'
                '\n[[question]]\nid = "vote"\ntext = "Warm?"\ntype = "scale"\nwhen = "at"\nrequired = true\nmin = -3\nmax = 3\nmin_label = "cool"\n'
                '\n[[question]]\nid = "shade"\ntext = "Shade?"\ntype = "choice"\nwhen = "after"\nhelp = "Pick one."\nordered = true\nchoices = [\n  "-less",\n  "+more",\n]\n'
                '\n[[question]]\nid = "water"\ntext = "Water"\ntype = "number"\nwhen = "after"\nunit = "dl"\nlow = 0\nhigh = 2.5\n'
                '\n[[question]]\nid = "note"\ntext = "Note"\ntype = "text"\nwhen = "after"\nmax_chars = 80\n'
                '\n[[question]]\nid = "rest"\ntext = "Rest?"\ntype = "yesno"\nwhen = "after"\n')
        self.assertEqual(S.emit_definition(d), want)
        self.assertEqual(parsed(want), d)

    def test_every_id_shape_round_trips_in_a_definition(self):
        rnd = random.Random(3)
        alphabet = "abcdefghijklmnopqrstuvwxyz0123456789_"
        ids = ["a", "z", "a" * 40, "q" + "9" * 39, "a_b_9"]
        while len(ids) < 80:
            candidate = rnd.choice("abcdefghijklmnopqrstuvwxyz") + "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 39)))
            if S.check_id(candidate) is None:
                ids.append(candidate)
        for one in ids:
            d = {"id": one, "title": one, "intro": "", "format": 1, "questions": [{"id": one, "text": "T", "type": "yesno", "when": "after", "required": False, "help": ""}]}
            self.assertEqual(parsed(S.emit_definition(d)), d, one)

    def test_random_definitions_round_trip(self):
        rnd = random.Random(2026)
        for i in range(300):
            d = random_definition(rnd)
            text = S.emit_definition(d)
            r = S.parse_definition(text)
            self.assertTrue(r["ok"], (r["errors"], text[:300]))
            self.assertEqual(r["definition"], d)
            self.assertEqual(S.emit_definition(r["definition"]), text)                                              # writing is stable

    def test_what_cannot_be_written_raises_a_value_error(self):
        d = random_definition(random.Random(1))
        d["title"] = "\ud800"
        with self.assertRaises(ValueError):
            S.emit_definition(d)
        d = random_definition(random.Random(1))
        d["questions"] = [{"id": "a", "text": "T", "type": "number", "when": "after", "required": False, "help": "", "unit": "", "low": NAN, "high": None}]
        with self.assertRaises(ValueError):
            S.emit_definition(d)


LINE_TEXTS = ["Warm?", "How warm or cool is the air around you right now?", "Caf\u00e9 \"hot\" \\ square", "Ice \U0001F600", "# [x] $ % ' =", "Zeile\u2028zwei", "50 %", "-3 to +3"]
MULTI_TEXTS = ["", "One line.", "Line one.\nLine two.", "Tab\there", "Quote \" and \\ and \U0001F600\n\nBlank line"]
LABELS = ["Yes", "No", "-less", "+more", "'tis", "Some of it", "Caf\u00e9", "50 %", "x \"q\" y", "\U0001F600", "a\\b", "Very warm", "Cool", "[x]", "a#b"]


def random_definition(rnd: random.Random) -> dict:
    """A valid normalised definition built from the rules (not by the parser): used for round trips, column uniqueness and the join oracle."""
    def an_id():
        while True:
            c = rnd.choice("abcdefghijklmnopqrstuvwxyz") + "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz0123456789_") for _ in range(rnd.randint(0, 12)))
            if S.check_id(c) is None:
                return c
    questions, used = [], set()
    for _ in range(rnd.randint(1, 8)):
        qid = an_id()
        while qid in used:
            qid = an_id()
        used.add(qid)
        kind = rnd.choice(S.TYPES)
        q = {"id": qid, "text": rnd.choice(LINE_TEXTS), "type": kind, "when": rnd.choice(S.WHEN), "required": rnd.random() < 0.3, "help": rnd.choice(MULTI_TEXTS)}
        if kind == "scale":
            lo = rnd.randint(-100, 99)
            q.update(min=lo, max=rnd.randint(lo + 1, 100), min_label=rnd.choice(["", "cool"]), max_label=rnd.choice(["", "warm"]))
        elif kind in ("choice", "multi"):
            q["choices"] = rnd.sample(LABELS, rnd.randint(2 if kind == "choice" else 1, 6))
            if kind == "choice":
                q["ordered"] = rnd.random() < 0.5
        elif kind == "number":
            low = rnd.choice([None, 0, -5, 0.5, -10 ** 9])
            high = None if low is None and rnd.random() < 0.5 else rnd.choice([10, 100.25, 10 ** 9, 1e-7])
            if low is not None and high is not None and low > high:
                low = None
            q.update(unit=rnd.choice(["", "dl", "\u00b0C"]), low=low, high=high)
        elif kind == "text":
            q["max_chars"] = rnd.choice([1, 80, S.DEFAULT_TEXT_CHARS, 2000])
        questions.append(q)
    sid = an_id()
    return {"id": sid, "title": rnd.choice(LINE_TEXTS), "intro": rnd.choice(MULTI_TEXTS), "format": 1, "questions": questions}


# ---------------------------------------------------------------------------------------------------------------------------------
# the formula guard
# ---------------------------------------------------------------------------------------------------------------------------------
class Guard(unittest.TestCase):
    def test_hand_worked_cases(self):
        for text, guarded in (("-3", "'-3"), ("+more", "'+more"), ("=1+1", "'=1+1"), ("@x", "'@x"), ("\tx", "'\tx"), ("\rx", "'\rx"), ("plain", "plain"), ("", ""), ("'tis", "'tis"),
                              ("'-x", "''-x"), ("''=x", "'''=x"), ("a-b", "a-b"), (" -x", " -x"), ("''", "''"), ("'", "'")):
            with self.subTest(text):
                self.assertEqual(S.guard_text(text), guarded)
                self.assertEqual(S.unguard_text(guarded), text)
        self.assertEqual(S.unguard_text("'=HYPERLINK(1)"), "=HYPERLINK(1)")
        self.assertEqual(S.unguard_text("'tis"), "'tis")
        self.assertEqual(S.unguard_text("''-x"), "'-x")

    def test_every_short_string_over_the_tricky_alphabet_comes_back(self):
        alphabet = ["'", "-", "+", "=", "@", "a", "\t", "\r"]
        count = 0
        for n in range(0, 5):
            for chars in itertools.product(alphabet, repeat=n):
                t = "".join(chars)
                g = S.guard_text(t)
                count += 1
                self.assertEqual(S.unguard_text(g), t, repr(t))
                self.assertNotIn(g[:1], S.FORMULA_START, repr(t))             # what a spreadsheet sees first is never a formula character
        self.assertEqual(count, sum(8 ** n for n in range(5)))

    def test_the_guard_is_one_to_one(self):
        alphabet = ["'", "-", "=", "a"]
        seen = {}
        for n in range(0, 6):
            for chars in itertools.product(alphabet, repeat=n):
                t = "".join(chars)
                g = S.guard_text(t)
                self.assertNotIn(g, seen, (t, seen.get(g)))
                seen[g] = t

    def test_a_label_that_starts_with_minus_or_plus_survives_the_csv(self):
        labels = ["-less", "+more", "'-odd", "'tis", "'+x", "plain", "-3", "+3"]
        d = {"id": "s", "title": "S", "intro": "", "format": 1, "questions": [{"id": "c", "text": "C?", "type": "choice", "when": "after", "required": False, "help": "",
                                                                             "choices": labels, "ordered": False}]}
        answers = [{"q": "c", "t_ms": None, "v": label} for label in labels]
        rows = rows_of(S.answers_csv(d, answers, t0_ns=0))
        cells = [r[7] for r in rows[1:]]
        self.assertEqual([S.unguard_text(c) for c in cells], labels)
        self.assertEqual(cells[0], "'-less")
        self.assertEqual(cells[2], "''-odd")
        self.assertEqual(cells[3], "'tis")


# ---------------------------------------------------------------------------------------------------------------------------------
# answers_csv: exact bytes
# ---------------------------------------------------------------------------------------------------------------------------------
HEAT = parsed('''id = "heat"
title = "Heat vote"
[[question]]
id = "vote"
text = "How warm?"
type = "scale"
when = "at"
min = -3
max = 3
[[question]]
id = "shade"
text = "Shade?"
type = "choice"
when = "after"
ordered = true
choices = ["-less", "+more", "Some"]
[[question]]
id = "rest"
text = "Rest?"
type = "yesno"
when = "after"
[[question]]
id = "water"
text = "Water"
type = "number"
when = "after"
unit = "dl"
[[question]]
id = "note"
text = "=SUM(1)"
type = "text"
when = "after"
[[question]]
id = "tags"
text = "Tags"
type = "multi"
when = "after"
choices = ["a", "b"]
''')
T0 = utc_ns(2026, 8, 6, 7, 6, 40)                       # 2026-08-06T07:06:40Z
HYPERLINK = '=HYPERLINK("http://example.invalid","click")'
ANSWERS_IN = [
    {"q": "vote", "t_ms": 167.5197, "v": -3, "src": "viewer"},
    {"q": "vote", "t_ms": 61000.0, "v": 2, "src": "import"},
    {"q": "shade", "t_ms": None, "v": "-less"},
    {"q": "rest", "t_ms": None, "v": True},
    {"q": "water", "t_ms": None, "v": 2.5},
    {"q": "note", "t_ms": None, "v": HYPERLINK},
    {"q": "tags", "t_ms": None, "v": ["b", "a"]},
    {"q": "gone", "t_ms": None, "v": 3},
    {"q": "vote", "t_ms": 5.0, "v": 9},
    {"q": "vote", "t_ms": 9000.0, "v": None, "skipped": True},
    {"q": "gone", "t_ms": None, "v": HYPERLINK},
]
HEADER = "survey,question_id,question,asked,type,start_video_s,time_local,answer,answer_code,skipped,source,status"


class AnswersCsv(unittest.TestCase):
    def test_exact_bytes_free_text_left_out(self):
        want = "\r\n".join([
            HEADER,
            # the scale question, by time: the unfitting 9 (kept as it is, flagged), the -3 vote (floor: 167.5197 ms is 0.167), the skipped one, the import at 61 s
            "heat,vote,How warm?,at,scale,0.005,2026-08-06T07:06:40.005+00:00,9,,0,viewer,no_longer_fits",
            "heat,vote,How warm?,at,scale,0.167,2026-08-06T07:06:40.167+00:00,-3,,0,viewer,ok",
            "heat,vote,How warm?,at,scale,9.000,2026-08-06T07:06:49+00:00,,,1,viewer,ok",
            "heat,vote,How warm?,at,scale,61.000,2026-08-06T07:07:41+00:00,2,,0,import,ok",
            "heat,shade,Shade?,after,choice,,,'-less,1,0,viewer,ok",
            "heat,rest,Rest?,after,yesno,,,yes,1,0,viewer,ok",
            "heat,water,Water,after,number,,,2.5,,0,viewer,ok",
            "heat,tags,Tags,after,multi,,,a; b,,0,viewer,ok",                                # ticked in the order b, a: kept in the order of the choices
            "heat,gone,,,,,,3,,0,viewer,not_in_questionnaire",                                # a gone question: kept and flagged (its text answer is left out)
            ""]).encode("utf-8")
        data = S.answers_csv(HEAT, ANSWERS_IN, t0_ns=T0, tz="UTC")
        self.assertEqual(data, b"\xef\xbb\xbf" + want)
        self.assertNotIn(b"HYPERLINK", data)                                      # the text question and the gone question's text are not in the file by default

    def test_exact_bytes_with_free_text(self):
        want = "\r\n".join([
            HEADER,
            "heat,vote,How warm?,at,scale,0.005,2026-08-06T07:06:40.005+00:00,9,,0,viewer,no_longer_fits",
            "heat,vote,How warm?,at,scale,0.167,2026-08-06T07:06:40.167+00:00,-3,,0,viewer,ok",
            "heat,vote,How warm?,at,scale,9.000,2026-08-06T07:06:49+00:00,,,1,viewer,ok",
            "heat,vote,How warm?,at,scale,61.000,2026-08-06T07:07:41+00:00,2,,0,import,ok",
            "heat,shade,Shade?,after,choice,,,'-less,1,0,viewer,ok",
            "heat,rest,Rest?,after,yesno,,,yes,1,0,viewer,ok",
            "heat,water,Water,after,number,,,2.5,,0,viewer,ok",
            "heat,note,'=SUM(1),after,text,,,\"'=HYPERLINK(\"\"http://example.invalid\"\",\"\"click\"\")\",,0,viewer,ok",         # guarded, then quoted by the CSV rules
            "heat,tags,Tags,after,multi,,,a; b,,0,viewer,ok",
            "heat,gone,,,,,,3,,0,viewer,not_in_questionnaire",
            "heat,gone,,,,,,\"'=HYPERLINK(\"\"http://example.invalid\"\",\"\"click\"\")\",,0,viewer,not_in_questionnaire",
            ""]).encode("utf-8")
        self.assertEqual(S.answers_csv(HEAT, ANSWERS_IN, t0_ns=T0, tz="UTC", include_text=True), b"\xef\xbb\xbf" + want)

    def test_a_minus_three_vote_stays_minus_three_and_text_is_guarded(self):
        rows = rows_of(S.answers_csv(HEAT, ANSWERS_IN, t0_ns=T0, tz="UTC", include_text=True))
        by = {(r[1], r[5]): r for r in rows[1:]}
        self.assertEqual(by[("vote", "0.167")][7], "-3")                         # a number, not '-3
        self.assertEqual(by[("note", "")][7], "'" + HYPERLINK)                    # text: guarded, and the quotes inside survived the CSV rules
        self.assertEqual(S.unguard_text(by[("note", "")][7]), HYPERLINK)
        self.assertEqual(by[("note", "")][2], "'=SUM(1)")                          # the question text too

    def test_a_list_of_labels_that_no_longer_fits_is_guarded_as_one_text(self):
        """A multi answer stored before its question became a choice (or before the question was removed) is a list of labels. It is written as one cell, joined with "; ",
        and guarded like any text: a label may start with - or + (only = and @ are refused), and a spreadsheet may take that cell for a formula."""
        answers = [{"q": "shade", "t_ms": None, "v": ["-cold", "+hot"]}, {"q": "gone", "t_ms": None, "v": ["=x", "b"]}, {"q": "gone", "t_ms": None, "v": ["-a", "b"]},
                   {"q": "=gone", "t_ms": None, "v": 1}, {"q": "shade", "t_ms": None, "v": ["cold", "-hot"]}]
        rows = rows_of(S.answers_csv(HEAT, answers, t0_ns=T0))
        # order: the question of the questionnaire first (shade), then the ids of the questions that are gone, by name ("=gone" before "gone"), then the order given
        self.assertEqual([(r[1], r[7], r[11]) for r in rows[1:]],
                         [("shade", "'-cold; +hot", "no_longer_fits"), ("shade", "cold; -hot", "no_longer_fits"), ("'=gone", "1", "not_in_questionnaire"),
                          ("gone", "'=x; b", "not_in_questionnaire"), ("gone", "'-a; b", "not_in_questionnaire")])
        self.assertEqual(S.unguard_text("'-cold; +hot"), "-cold; +hot")

    def test_a_number_is_written_in_plain_digits_never_in_exponent_form(self):
        """repr(0.00001) is '1e-05'; a spreadsheet in a German locale does not read that as a number, and the file would show a different thing from the answer."""
        for value, text in ((0.00001, "0.00001"), (1.5e-7, "0.00000015"), (-2.5e-10, "-0.00000000025"), (0.5, "0.5"), (1234567.25, "1234567.25"), (-3, "-3"), (2.0, "2")):
            rows = rows_of(S.answers_csv(HEAT, [{"q": "water", "t_ms": None, "v": value}], t0_ns=T0))
            self.assertEqual(rows[1][7], text, value)
        rows = list(csv.reader(io.StringIO(S.answers_csv(HEAT, [{"q": "water", "t_ms": None, "v": 0.00001}], t0_ns=T0, style="excel_de").decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(rows[1][7], "0,00001")
        table = S.join_table(make_table(MINUTES), [(HEAT, [{"q": "water", "t_ms": None, "v": 0.00001}])], t0_ns=A0, duration_ms=60000.0)
        cols = rows_of(table["data"])[0]
        self.assertIn("survey_heat_water", cols)
        self.assertEqual({r[cols.index("survey_heat_water")] for r in rows_of(table["data"])[1:]} - {""}, {"0.00001"})

    def test_the_milliseconds_are_cut_off_never_rounded(self):
        d = HEAT
        for t_ms, text in ((167.5197, "0.167"), (167.9999, "0.167"), (0.0, "0.000"), (999.9999, "0.999"), (1000.0, "1.000"), (59999.9, "59.999"), (3_600_000.5, "3600.000"), (0.0004, "0.000")):
            rows = rows_of(S.answers_csv(d, [{"q": "vote", "t_ms": t_ms, "v": 1}], t0_ns=T0))
            self.assertEqual(rows[1][5], text, t_ms)

    def test_the_excel_style_has_semicolons_and_decimal_commas(self):
        want = "\r\n".join([
            HEADER.replace(",", ";"),
            "heat;vote;How warm?;at;scale;0,005;2026-08-06T07:06:40.005+00:00;9;;0;viewer;no_longer_fits",
            "heat;vote;How warm?;at;scale;0,167;2026-08-06T07:06:40.167+00:00;-3;;0;viewer;ok",
            "heat;vote;How warm?;at;scale;9,000;2026-08-06T07:06:49+00:00;;;1;viewer;ok",
            "heat;vote;How warm?;at;scale;61,000;2026-08-06T07:07:41+00:00;2;;0;import;ok",
            "heat;shade;Shade?;after;choice;;;'-less;1;0;viewer;ok",
            "heat;rest;Rest?;after;yesno;;;yes;1;0;viewer;ok",
            "heat;water;Water;after;number;;;2,5;;0;viewer;ok",
            "heat;tags;Tags;after;multi;;;\"a; b\";;0;viewer;ok",
            "heat;gone;;;;;;3;;0;viewer;not_in_questionnaire",
            ""]).encode("utf-8")
        self.assertEqual(S.answers_csv(HEAT, ANSWERS_IN, t0_ns=T0, tz="UTC", style="excel_de"), b"\xef\xbb\xbf" + want)
        with self.assertRaises(ValueError):
            S.answers_csv(HEAT, [], t0_ns=T0, style="tab")
        with self.assertRaises(timeutil.TimeZoneError):                                          # an unknown zone is an error, not a column of empty cells
            S.answers_csv(HEAT, ANSWERS_IN, t0_ns=T0, tz="Mars/Olympus")
        self.assertEqual(S.STYLE_INFO["csv"]["delimiter"], tidy.STYLE_INFO["csv"]["delimiter"])
        self.assertEqual(S.STYLE_INFO["excel_de"]["delimiter"], tidy.STYLE_INFO["excel_de"]["delimiter"])
        self.assertEqual(S.STYLE_INFO["excel_de"]["decimal"], tidy.STYLE_INFO["excel_de"]["decimal"])

    def test_time_local_follows_the_zone(self):
        try:
            timeutil.validate_tz("Europe/Vienna")
        except timeutil.TimeZoneError:
            self.skipTest("no time zone rules on this PC")
        rows = rows_of(S.answers_csv(HEAT, [{"q": "vote", "t_ms": 167.5197, "v": 1}], t0_ns=T0, tz="Europe/Vienna"))
        self.assertEqual(rows[1][6], "2026-08-06T09:06:40.167+02:00")
        winter = utc_ns(2026, 12, 1, 12, 0, 0)
        rows = rows_of(S.answers_csv(HEAT, [{"q": "vote", "t_ms": 1000.0, "v": 1}], t0_ns=winter, tz="Europe/Vienna"))
        self.assertEqual(rows[1][6], "2026-12-01T13:00:01+01:00")

    def test_nothing_to_write_is_a_header_only_file_and_odd_records_are_skipped(self):
        self.assertEqual(S.answers_csv(HEAT, [], t0_ns=T0), b"\xef\xbb\xbf" + (HEADER + "\r\n").encode("ascii"))
        self.assertEqual(S.answers_csv(HEAT, None, t0_ns=T0), b"\xef\xbb\xbf" + (HEADER + "\r\n").encode("ascii"))
        odd = ["x", 5, None, [1], {"q": ["a"], "t_ms": "x", "v": object()}, {"q": "vote", "t_ms": 1e99, "v": 1}, {"q": "vote", "t_ms": NAN, "v": 1}]
        data = S.answers_csv(HEAT, odd, t0_ns=T0)
        rows = rows_of(data)
        self.assertEqual(rows[0][0], "survey")
        self.assertTrue(all(len(r) == 12 for r in rows))
        for r in rows[1:]:
            self.assertEqual(r[5:7], ["", ""], r)                                   # a time that is not usable is left out of the row, the row itself is kept

    def test_a_question_that_changed_keeps_its_text_out_of_the_default_file(self):
        """A text stored for a question that is now a choice (or gone) may be free text with a name in it: it only goes out with include_text."""
        answers = [{"q": "shade", "t_ms": None, "v": "Anna said it was fine"}, {"q": "gone", "t_ms": None, "v": "Anna"}, {"q": "gone", "t_ms": None, "v": ["x"]},
                   {"q": "vote", "t_ms": 1.0, "v": 1}]
        default = S.answers_csv(HEAT, answers, t0_ns=T0).decode("utf-8")
        self.assertNotIn("Anna", default)
        self.assertIn("gone,,,,,,x,,0,viewer,not_in_questionnaire", default)           # a list of labels is not free text
        self.assertIn("Anna said it was fine", S.answers_csv(HEAT, answers, t0_ns=T0, include_text=True).decode("utf-8"))

    def test_the_order_is_by_question_then_time_then_the_order_given(self):
        a = [{"q": "vote", "t_ms": 5000.0, "v": 1}, {"q": "rest", "t_ms": None, "v": False}, {"q": "vote", "t_ms": 1000.0, "v": 2}, {"q": "zzz", "t_ms": None, "v": 1},
             {"q": "aaa", "t_ms": None, "v": 1}, {"q": "vote", "t_ms": 1000.0, "v": 3}]
        rows = rows_of(S.answers_csv(HEAT, a, t0_ns=T0))
        self.assertEqual([(r[1], r[7]) for r in rows[1:]], [("vote", "2"), ("vote", "3"), ("vote", "1"), ("rest", "no"), ("aaa", "1"), ("zzz", "1")])
        self.assertEqual(rows[4][8], "0")                                                # yes / no: code 1 / 0

    def test_ordered_choice_codes_are_the_position_in_the_choices(self):
        answers = [{"q": "shade", "t_ms": None, "v": "Some"}]
        self.assertEqual(rows_of(S.answers_csv(HEAT, answers, t0_ns=T0))[1][7:9], ["Some", "3"])
        unordered = parsed(S.emit_definition(HEAT).replace("ordered = true\n", ""))
        self.assertEqual(rows_of(S.answers_csv(unordered, answers, t0_ns=T0))[1][7:9], ["Some", ""])

    def test_the_result_is_stable_and_free_of_the_clock(self):
        self.assertEqual(S.answers_csv(HEAT, ANSWERS_IN, t0_ns=T0), S.answers_csv(HEAT, list(ANSWERS_IN), t0_ns=T0))

    def test_a_row_is_never_longer_than_the_header_whatever_the_text(self):
        d = random_definition(random.Random(8))
        nasty = ['a,b', 'a"b', "a\nb", "=x", "\u2028", "a;b", "'", "''=1"]
        answers = [{"q": d["questions"][0]["id"], "t_ms": 1.0 if d["questions"][0]["when"] == "at" else None, "v": v} for v in nasty]
        for style in S.STYLES:
            data = S.answers_csv(d, answers, t0_ns=T0, style=style, include_text=True)
            delimiter = S.STYLE_INFO[style]["delimiter"]
            rows = list(csv.reader(io.StringIO(data.decode("utf-8")[1:], newline=""), delimiter=delimiter))
            self.assertTrue(all(len(r) == 12 for r in rows))


# ---------------------------------------------------------------------------------------------------------------------------------
# join_table
# ---------------------------------------------------------------------------------------------------------------------------------
JOIN_DEF = parsed('''id = "heat"
[[question]]
id = "vote"
text = "Vote"
type = "scale"
when = "at"
min = -3
max = 3
[[question]]
id = "spot"
text = "Spot"
type = "choice"
when = "at"
choices = ["Sunny", "Shady", "-odd"]
[[question]]
id = "rest"
text = "Rest"
type = "yesno"
when = "after"
[[question]]
id = "shade"
text = "Shade"
type = "choice"
when = "after"
ordered = true
choices = ["None", "Some", "Most of it"]
[[question]]
id = "water"
text = "Water"
type = "number"
when = "after"
[[question]]
id = "note"
text = "Note"
type = "text"
when = "after"
''')
JOIN_COLUMNS = ["survey_heat_vote", "survey_heat_spot", "survey_heat_rest", "survey_heat_rest_code", "survey_heat_shade", "survey_heat_shade_code", "survey_heat_water",
                "survey_heat_answers_in_minute", "survey_heat_after_repeated"]
TRICKY_LABEL = 'a, "b"; c\nd'


def make_table(minutes, header=("time_utc", "time_local", "hr_bpm", "annotations"), tricky_at=None) -> bytes:
    """A table in the form Session.table_csv writes: BOM, CRLF, standard quoting. `minutes`: ns of the rows."""
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(header)
    for i, m in enumerate(minutes):
        iso = dt.datetime.fromtimestamp(m // NS, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        w.writerow([iso, iso.replace("Z", "+00:00"), str(70 + i) if i % 3 else "", TRICKY_LABEL if m == tricky_at else ""])
    return (BOM + out.getvalue()).encode("utf-8")


def drop_appended(data: bytes, n: int) -> bytes:
    """The table without its last n columns, written again the way Session.table_csv writes it."""
    rows = [r[:-n] for r in rows_of(data)]
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return (BOM + out.getvalue()).encode("utf-8")


def pick(data: bytes, first_original: int = 4):
    """{time_utc minute 'HH:MM': appended cells} of a joined table."""
    rows = rows_of(data)
    return {r[0][11:16]: r[first_original:] for r in rows[1:]}


A0 = utc_ns(2026, 8, 6, 7, 6, 25)                                     # the recording starts 25 s into the minute 07:06
MIN = 60 * NS
MINUTES = [utc_ns(2026, 8, 6, 7, k) for k in range(4, 12)]            # 07:04 to 07:11; 07:04 and 07:05 and 07:10 and 07:11 are "database minutes"
BLANK = [""] * 9


def at(q, t_ms, v, **kw):
    return {"q": q, "t_ms": t_ms, "v": v, **kw}


def after(q, v, **kw):
    return {"q": q, "t_ms": None, "v": v, **kw}


JOIN_ANSWERS = [
    at("vote", 0.0, -3),                       # 07:06:25.000 -> row 07:06 (the row starts 25 s BEFORE t0)
    at("vote", 34999.9, 2),                    # 07:06:59.9999 -> row 07:06; with the -3 above: (-3 + 2) / 2 = -0.5
    at("vote", 35000.0, 1),                    # exactly 07:07:00 -> the NEXT row
    at("vote", 95000.0, 3),                    # exactly 07:08:00 -> row 07:08
    at("vote", 120000.0, None, skipped=True),  # 07:08:25 skipped: counts for nothing
    at("vote", 130000.0, 99),                  # does not fit the scale: counts for nothing
    at("spot", 50000.0, "Shady"),              # 07:07:15: the LATEST in the minute is "Shady" although "Sunny" comes later in the list
    at("spot", 36000.0, "Sunny"),              # 07:07:01
    at("spot", 100000.0, "Sunny"),             # 07:08:05 and the next one at the same moment: the later one in the list wins
    at("spot", 100000.0, "-odd"),
    at("gone", 1000.0, 5),                     # a question that no longer exists
    after("water", 1.0),
    after("water", 2.5),                       # the last one in the list is the answer
    after("rest", True),
    after("shade", "Most of it"),
    after("note", "Hello"),
]
ROW_06 = ["-0.5", "", "yes", "1", "Most of it", "3", "2.5", "2", "0"]
ROW_07 = ["1", "Shady", "yes", "1", "Most of it", "3", "2.5", "3", "1"]
ROW_08 = ["3", "'-odd", "yes", "1", "Most of it", "3", "2.5", "3", "1"]
ROW_09 = ["", "", "yes", "1", "Most of it", "3", "2.5", "0", "1"]


class JoinTable(unittest.TestCase):
    def join(self, answers=JOIN_ANSWERS, table=None, **kw):
        kw.setdefault("t0_ns", A0)
        kw.setdefault("duration_ms", 210000.0)
        return S.join_table(table or make_table(MINUTES, tricky_at=MINUTES[3]), [(JOIN_DEF, answers)], **kw)

    def test_hand_computed_rows_with_repeat(self):
        r = self.join()
        self.assertEqual(r["columns"], JOIN_COLUMNS)
        self.assertEqual((r["outside"], r["rows"]), (0, 8))
        self.assertEqual(pick(r["data"]), {"07:04": BLANK, "07:05": BLANK, "07:06": ROW_06, "07:07": ROW_07, "07:08": ROW_08, "07:09": ROW_09, "07:10": BLANK, "07:11": BLANK})
        self.assertEqual(rows_of(r["data"])[0], ["time_utc", "time_local", "hr_bpm", "annotations"] + JOIN_COLUMNS)

    def test_dropping_the_appended_columns_gives_the_table_back_byte_for_byte(self):
        table = make_table(MINUTES, tricky_at=MINUTES[3])
        self.assertIn(b'"a, ""b""; c\nd"', table)
        for kw in ({}, {"repeat": False}, {"include_text": True}, {"walk": (60000.0, 400000.0)}):
            with self.subTest(kw):
                r = self.join(table=table, **kw)
                self.assertEqual(drop_appended(r["data"], len(r["columns"])), table)

    def test_a_table_of_more_than_twenty_thousand_rows_is_refused_and_twenty_thousand_are_read(self):
        """A day has 1440 rows; 20,000 is the most join_table reads (a plain sentence, not a half-minute of work). Hand count: 20000 rows pass, 20001 do not."""
        self.assertEqual(S.MAX_TABLE_ROWS, 20000)
        start = utc_ns(2026, 8, 6, 0, 0)
        ok = S.join_table(make_table([start + k * MIN for k in range(20000)]), [(JOIN_DEF, [])], t0_ns=start, duration_ms=60000.0)
        self.assertEqual(ok["rows"], 20000)
        with self.assertRaises(ValueError) as caught:
            S.join_table(make_table([start + k * MIN for k in range(20001)]), [(JOIN_DEF, [])], t0_ns=start, duration_ms=60000.0)
        self.assertIn("not in the form", str(caught.exception))

    def test_a_walk_or_recording_of_no_length_marks_the_one_row_that_holds_its_moment(self):
        """A span of zero length is the single moment lo: it belongs to the row m <= lo < m + 60 s, so a moment exactly on a minute belongs to the row that STARTS there.
        The recording is 0 ms long and starts at 07:06:25 (row 07:06); the walk is the moment 35000 ms later, exactly 07:07:00 (row 07:07, not 07:06)."""
        answers = [after("rest", True)]
        r = self.join(answers, duration_ms=0.0, walk=(35000.0, 35000.0))
        got = {k: (v[2], v[8]) for k, v in pick(r["data"]).items()}
        self.assertEqual(got, {"07:04": ("", ""), "07:05": ("", ""), "07:06": ("yes", "0"), "07:07": ("yes", "1"), "07:08": ("", ""), "07:09": ("", ""),
                               "07:10": ("", ""), "07:11": ("", "")})
        r = self.join(answers, duration_ms=0.0, walk=(150000.0, 150000.0))                  # 07:08:55: the row 07:08
        got = {k: (v[2], v[8]) for k, v in pick(r["data"]).items() if v[2]}
        self.assertEqual(got, {"07:06": ("yes", "0"), "07:08": ("yes", "1")})
        r = self.join(answers, duration_ms=0.0, walk=(95000.0, 95000.0))                    # 07:08:00 exactly: the row 07:08, not 07:07
        self.assertEqual({k: v[8] for k, v in pick(r["data"]).items() if v[2]}, {"07:06": "0", "07:08": "1"})

    def test_repeat_off_writes_the_after_walk_values_on_the_first_row_only(self):
        r = self.join(repeat=False)
        self.assertEqual(pick(r["data"]), {"07:04": BLANK, "07:05": BLANK, "07:06": ROW_06,
                                           "07:07": ["1", "Shady", "", "", "", "", "", "3", ""], "07:08": ["3", "'-odd", "", "", "", "", "", "3", ""],
                                           "07:09": ["", "", "", "", "", "", "", "0", ""], "07:10": BLANK, "07:11": BLANK})

    def test_the_walk_adds_rows_and_its_end_is_half_open(self):
        later = self.join(walk=(60000.0, 400000.0))                                       # 07:07:25 to 07:13:05: the database minutes 07:10 and 07:11 are part of the walk
        self.assertEqual(pick(later["data"])["07:10"], ["", "", "yes", "1", "Most of it", "3", "2.5", "", "1"])
        self.assertEqual(pick(later["data"])["07:11"], ["", "", "yes", "1", "Most of it", "3", "2.5", "", "1"])
        self.assertEqual(pick(later["data"])["07:05"], BLANK)
        ends_on_the_boundary = self.join(walk=(60000.0, 215000.0))                        # the walk ends at exactly 07:10:00: that minute does not overlap
        self.assertEqual(pick(ends_on_the_boundary["data"])["07:10"], BLANK)
        one_ms_more = self.join(walk=(60000.0, 215001.0))
        self.assertEqual(pick(one_ms_more["data"])["07:10"][2], "yes")
        before = self.join(walk=(-120000.0, -30000.0), repeat=False)                     # 07:04:25 to 07:05:55, before the recording: it starts the repeat there
        self.assertEqual(pick(before["data"])["07:04"][2:7], ["yes", "1", "Most of it", "3", "2.5"])
        self.assertEqual(pick(before["data"])["07:04"][8], "0")
        self.assertEqual(pick(before["data"])["07:06"][2:7], [""] * 5)
        self.assertEqual(pick(before["data"])["07:06"][8], "")
        with_repeat = self.join(walk=(-120000.0, -30000.0))
        self.assertEqual([pick(with_repeat["data"])[k][8] for k in ("07:04", "07:05", "07:06", "07:09", "07:10")], ["0", "1", "1", "1", ""])

    def test_a_walk_that_starts_exactly_at_the_end_of_a_minute_does_not_touch_it(self):
        r = self.join(walk=(-30000.0, 0.0), repeat=True)                                  # 07:05:55 to 07:06:25: 07:05 overlaps, 07:04 does not
        self.assertEqual(pick(r["data"])["07:04"], BLANK)
        self.assertEqual(pick(r["data"])["07:05"][8], "0")

    def test_free_text_columns_only_when_asked(self):
        plain = self.join()
        self.assertNotIn(b"survey_heat_note", plain["data"])
        self.assertNotIn(b"Hello", plain["data"])
        with_text = self.join(include_text=True)
        cols = JOIN_COLUMNS[:7] + ["survey_heat_note"] + JOIN_COLUMNS[7:]
        self.assertEqual(with_text["columns"], cols)
        self.assertEqual(pick(with_text["data"])["07:07"], ROW_07[:7] + ["Hello"] + ROW_07[7:])
        self.assertEqual(pick(with_text["data"])["07:05"], [""] * 10)

    def test_an_answer_on_a_minute_boundary_with_a_recording_that_starts_on_one(self):
        t0 = utc_ns(2026, 8, 6, 7, 6)                                                       # starts exactly at 07:06:00.000
        minutes = [utc_ns(2026, 8, 6, 7, k) for k in (5, 6, 7, 8)]
        answers = [at("vote", 0.0, 1), at("vote", 60000.0, 2), at("vote", 119999.999, 3), at("vote", 120000.0, -1), after("rest", False)]
        r = S.join_table(make_table(minutes), [(JOIN_DEF, answers)], t0_ns=t0, duration_ms=120000.0)
        got = pick(r["data"])
        self.assertEqual(got["07:05"], BLANK)                                                # [07:05, 07:06) ends exactly where the recording starts: outside
        self.assertEqual(got["07:06"], ["1", "", "no", "0", "", "", "", "1", "0"])
        self.assertEqual(got["07:07"], ["2.5", "", "no", "0", "", "", "", "2", "1"])        # (2 + 3) / 2: 119999.999 ms is still in 07:07
        self.assertEqual(got["07:08"], ["-1", "", "", "", "", "", "", "1", ""])               # the end of the recording lies on the boundary: next row, outside the recording
        self.assertEqual(r["outside"], 0)
        short = S.join_table(make_table(minutes[:3]), [(JOIN_DEF, answers)], t0_ns=t0, duration_ms=120000.0)
        self.assertEqual(short["outside"], 1)                                                # no row 07:08: the answer at the very end is counted, not lost silently

    def test_two_numeric_answers_are_averaged_exactly(self):
        for values, text in (([1, 2], "1.5"), ([3, 3], "3"), ([-3, 2], "-0.5"), ([-3, -2], "-2.5"), ([1, 1, 2], "1.3333333333333333"), ([0, 0], "0"), ([3], "3")):
            answers = [at("vote", 1000.0 * (i + 1), v) for i, v in enumerate(values)]
            r = self.join(answers)
            self.assertEqual(pick(r["data"])["07:06"][0], text, values)
        number = parsed('id = "n"\n[[question]]\nid = "x"\ntext = "X"\ntype = "number"\nwhen = "at"\n')
        r = S.join_table(make_table(MINUTES), [(number, [at("x", 1000.0, 0.1), at("x", 2000.0, 0.2)])], t0_ns=A0, duration_ms=210000.0)
        self.assertEqual(pick(r["data"])["07:06"][0], "0.15000000000000002")                  # not rounded: 0.1 + 0.2 is 0.30000000000000004; fsum gives 0.3000000000000000166 -> /2

    def test_numbers_are_numbers_and_text_is_guarded(self):
        answers = [at("vote", 1000.0, -3), at("spot", 1000.0, "-odd"), after("shade", "None"), after("water", -0.5)]
        got = pick(self.join(answers)["data"])["07:06"]
        self.assertEqual(got[0], "-3")                                                        # never '-3
        self.assertEqual(got[1], "'-odd")
        self.assertEqual(got[6], "-0.5")
        self.assertEqual(got[4:6], ["None", "1"])

    def test_the_last_by_time_and_a_tie_in_the_list(self):
        a = [at("spot", 50000.0, "Shady"), at("spot", 36000.0, "Sunny")]
        self.assertEqual(pick(self.join(a)["data"])["07:07"][1], "Shady")
        tie = [at("spot", 50000.0, "Shady"), at("spot", 50000.0, "Sunny")]
        self.assertEqual(pick(self.join(tie)["data"])["07:07"][1], "Sunny")
        self.assertEqual(pick(self.join(list(reversed(tie)))["data"])["07:07"][1], "Shady")

    def test_answers_in_the_minute_counts_valid_answers_of_the_included_questions(self):
        got = pick(self.join()["data"])
        self.assertEqual([got[k][7] for k in sorted(got)], ["", "", "2", "3", "3", "0", "", ""])
        text_at = parsed(S.emit_definition(JOIN_DEF).replace('type = "text"\nwhen = "after"', 'type = "text"\nwhen = "at"'))
        r = S.join_table(make_table(MINUTES), [(text_at, [at("note", 1000.0, "hi"), at("vote", 1000.0, 1)])], t0_ns=A0, duration_ms=210000.0)
        self.assertEqual(pick(r["data"])["07:06"][-2], "1")                                   # the hidden free text does not count
        r = S.join_table(make_table(MINUTES), [(text_at, [at("note", 1000.0, "hi"), at("vote", 1000.0, 1)])], t0_ns=A0, duration_ms=210000.0, include_text=True)
        self.assertEqual(pick(r["data"])["07:06"][-2], "2")

    def test_no_after_values_means_no_marker(self):
        r = self.join([at("vote", 1000.0, 1)])
        self.assertEqual(pick(r["data"])["07:06"], ["1", "", "", "", "", "", "", "1", ""])
        self.assertEqual([pick(r["data"])[k][8] for k in sorted(pick(r["data"]))], [""] * 8)

    def test_two_questionnaires_and_one_with_only_after_questions(self):
        only_after = parsed('id = "post"\n[[question]]\nid = "ok"\ntext = "OK?"\ntype = "yesno"\n')
        r = S.join_table(make_table(MINUTES), [(JOIN_DEF, JOIN_ANSWERS), (only_after, [after("ok", True)])], t0_ns=A0, duration_ms=210000.0)
        self.assertEqual(r["columns"], JOIN_COLUMNS + ["survey_post_ok", "survey_post_ok_code", "survey_post_after_repeated"])
        self.assertEqual(pick(r["data"])["07:07"], ROW_07 + ["yes", "1", "1"])
        self.assertEqual(pick(r["data"])["07:04"], BLANK + ["", "", ""])
        with self.assertRaises(ValueError) as cm:
            S.join_table(make_table(MINUTES), [(JOIN_DEF, []), (JOIN_DEF, [])], t0_ns=A0, duration_ms=1.0)
        self.assertEqual(str(cm.exception), "The same questionnaire was given twice.")

    def test_the_table_must_be_what_the_session_writes(self):
        good = make_table(MINUTES)
        for name, bad in (("not bytes", "text"), ("no BOM", good[3:]), ("no CRLF", good.replace(b"\r\n", b"\n")), ("wrong first column", good.replace(b"time_utc", b"time")),
                          ("ragged", good + "x\r\n".encode()), ("not utf-8", good + b"\xff"), ("empty", b""), ("only a BOM", b"\xef\xbb\xbf"),
                          ("quotes that the session would not write", good.replace(b"2026-08-06T07:04:00Z,", b'"2026-08-06T07:04:00Z",')), ("a time that is not a time", good.replace(b"2026-08-06T07:04:00Z", b"yesterday"))):
            with self.subTest(name):
                with self.assertRaises(ValueError) as cm:
                    S.join_table(bad, [(JOIN_DEF, [])], t0_ns=A0, duration_ms=1.0)
                self.assertTrue(str(cm.exception).endswith("."))
        clash = make_table(MINUTES, header=("time_utc", "time_local", "survey_heat_vote", "annotations"))
        with self.assertRaises(ValueError):
            S.join_table(clash, [(JOIN_DEF, [])], t0_ns=A0, duration_ms=1.0)

    def test_a_table_with_only_the_header_and_answers_that_are_junk(self):
        r = S.join_table(make_table([]), [(JOIN_DEF, JOIN_ANSWERS)], t0_ns=A0, duration_ms=1000.0)
        self.assertEqual((r["rows"], r["outside"]), (0, 8))                                   # eight valid "at" answers (four votes, four spots), no row to put them in
        junk = ["x", 5, None, {"q": 5}, {"q": "vote", "t_ms": "x", "v": 1}, {"q": "vote", "t_ms": NAN, "v": 1}, {"q": ["vote"], "t_ms": 1.0, "v": 1}, {"q": "vote", "t_ms": 1e99, "v": 1}]
        r = self.join(junk)
        self.assertEqual(pick(r["data"])["07:06"], ["", "", "", "", "", "", "", "0", ""])

    def test_a_walk_that_cannot_be_used_is_left_out_and_a_bad_start_is_refused(self):
        plain = self.join()
        for walk in ((NAN, 5.0), (None, None), ("a", "b"), (1,), (), (INF, INF), "xy", 5):
            with self.subTest(repr(walk)):
                self.assertEqual(self.join(walk=walk), plain)
        for kw in ({"t0_ns": 1.5e18}, {"t0_ns": "x"}, {"duration_ms": NAN}, {"duration_ms": -1.0}, {"duration_ms": "x"}, {"duration_ms": None}):
            with self.assertRaises(ValueError):
                self.join(**kw)

    def test_the_result_is_stable_and_does_not_change_its_input(self):
        answers = [dict(a) for a in JOIN_ANSWERS]
        before = json.dumps(answers)
        a = self.join(answers)
        b = self.join(answers)
        self.assertEqual(a, b)
        self.assertEqual(json.dumps(answers), before)


# ---------------------------------------------------------------------------------------------------------------------------------
# the invariant against the REAL session table
# ---------------------------------------------------------------------------------------------------------------------------------
_S = {}


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw survey ")
    d = Path(tmp.name)
    export = synthetic.build_export_zip(d / "export.zip", seconds=300, markers=(("synthetic marker", 12.5),))
    db_info = synthetic.build_urban_heat_db(d / "urban heat.sqlite", export=export)
    (d / "walk.gpx").write_bytes(synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=200))
    _S.update(tmp=tmp, export=export, db_info=db_info, full=Session.open(d / "export.zip", db_path=d / "urban heat.sqlite"),
              walk=Session.open(d / "export.zip", db_path=d / "urban heat.sqlite", gpx_path=d / "walk.gpx"))


def tearDownModule():
    _S["tmp"].cleanup()


class RealSessionTable(unittest.TestCase):
    def setUp(self):
        self.s = _S["full"]
        self.t0 = self.s.neon.start_ns
        self.duration_ms = self.s.neon.duration_ns / 1e6
        self.items = [{"label": TRICKY_LABEL + ' "=1+1"', "t0_ms": 70000.0, "t1_ms": None}, {"label": "second", "t0_ms": 1000.0, "t1_ms": 150000.0}]

    def test_dropping_the_survey_columns_gives_session_table_csv_exactly(self):
        table = self.s.table_csv(self.items)
        self.assertIn(b'a, ""b""; c\n', table)
        header = rows_of(table)[0]
        self.assertEqual(self.t0 % MIN != 0, True, "the recording starts inside a minute")
        answers = [at("vote", 0.0, -3), at("vote", 1000.0, 2), at("spot", 61000.0, "Shady"), after("rest", True), after("water", 4)]
        for kw in ({}, {"repeat": False}, {"include_text": True}):
            with self.subTest(kw):
                r = S.join_table(table, [(JOIN_DEF, answers)], t0_ns=self.t0, duration_ms=self.duration_ms, **kw)
                self.assertEqual(drop_appended(r["data"], len(r["columns"])), table)
                self.assertEqual(rows_of(r["data"])[0], header + r["columns"])
                self.assertEqual(r["columns"], S.appended_columns(JOIN_DEF, kw.get("include_text", False)))

    def test_after_walk_values_stay_on_the_rows_of_the_recording_not_on_the_database_minutes(self):
        table = self.s.table_csv([])
        minutes = [utc_to_ns(r[0]) for r in rows_of(table)[1:]]
        in_recording = [m < self.t0 + round(self.duration_ms * 1e6) and m + MIN > self.t0 for m in minutes]
        self.assertTrue(any(not x for x in in_recording), "the synthetic database has minutes outside the recording")
        self.assertEqual(sum(in_recording), 6)                                              # 300 s starting 40 s into a minute: six minutes
        r = S.join_table(table, [(JOIN_DEF, [after("rest", True), at("vote", 0.0, 1)])], t0_ns=self.t0, duration_ms=self.duration_ms)
        rows = rows_of(r["data"])
        col = {name: i for i, name in enumerate(rows[0])}
        for row, inside in zip(rows[1:], in_recording):
            self.assertEqual(row[col["survey_heat_rest"]], "yes" if inside else "", row[0])
            if not inside:
                self.assertEqual(row[col["survey_heat_after_repeated"]], "", row[0])
        flags = [row[col["survey_heat_after_repeated"]] for row, inside in zip(rows[1:], in_recording) if inside]
        self.assertEqual(flags, ["0"] + ["1"] * 5)
        first = rows[1:][in_recording.index(True)]
        self.assertEqual(first[col["survey_heat_vote"]], "1")                                # t_ms 0: the row that starts BEFORE t0
        self.assertLess(utc_to_ns(first[0]), self.t0)

    def test_an_answer_on_the_second_boundary_goes_to_the_next_row(self):
        table = self.s.table_csv([])
        boundary = ((self.t0 // MIN) + 1) * MIN
        t_ms = (boundary - self.t0) / 1e6                                                   # an exact minute boundary on the video clock (t0 has nanoseconds)
        self.assertEqual(round(t_ms * 1e6), boundary - self.t0)
        answers = [at("vote", t_ms, 3), at("vote", t_ms - 0.001, -3)]
        r = S.join_table(table, [(JOIN_DEF, answers)], t0_ns=self.t0, duration_ms=self.duration_ms)
        rows = rows_of(r["data"])
        col = rows[0].index("survey_heat_vote")
        by_minute = {utc_to_ns(row[0]): row[col] for row in rows[1:]}
        self.assertEqual(by_minute[boundary - MIN], "-3")                                    # one microsecond before: the row that holds t0
        self.assertEqual(by_minute[boundary], "3")
        self.assertEqual(r["outside"], 0)

    def test_the_walk_of_the_session_is_the_second_span(self):
        s = _S["walk"]
        walk = s.effective_walk()
        self.assertIsNotNone(walk)
        table = s.table_csv([])
        r = S.join_table(table, [(JOIN_DEF, [after("rest", True)])], t0_ns=s.neon.start_ns, duration_ms=s.neon.duration_ns / 1e6, walk=walk)
        self.assertEqual(drop_appended(r["data"], len(r["columns"])), table)


def utc_to_ns(text: str) -> int:
    return timeutil.iso_to_ns(text, assume_utc=True)


# ---------------------------------------------------------------------------------------------------------------------------------
# the join against the independent oracle
# ---------------------------------------------------------------------------------------------------------------------------------
class JoinAgainstTheOracle(unittest.TestCase):
    def test_random_tables_answers_walks_and_boundaries(self):
        rnd = random.Random(20260814)
        total = 0
        for round_no in range(160):
            definition = random_join_definition(rnd)
            qs = [q for q in definition["questions"] if q["type"] != "text"]
            t0 = utc_ns(2026, 8, 6, 7, rnd.randint(0, 50), rnd.choice([0, 0, 1, 25, 59])) + rnd.choice([0, 0, 123_000_000, 999_000_000])      # whole milliseconds
            duration_ms = float(rnd.choice([1000, 59000, 60000, 120000, 210000, 600000]))
            first = (t0 // MIN) * MIN - MIN * rnd.randint(0, 3)
            last = ((t0 + round(duration_ms * 1e6)) // MIN) * MIN + MIN * rnd.randint(0, 3)
            minutes = [m for m in range(first, last + 1, MIN) if rnd.random() < 0.93]
            walk = rnd.choice([None, None, (rnd.uniform(-100000, 60000), rnd.uniform(60000, 800000)), (30000.0, 30000.0)])
            records = []
            boundary_ms = [(m - t0) / 1e6 for m in minutes]
            for _ in range(rnd.randint(0, 25)):
                q = rnd.choice(definition["questions"])
                record, fits = random_record(rnd, q, duration_ms, boundary_ms)
                records.append((record, fits))
            repeat = rnd.random() < 0.6
            table = make_table(minutes)
            got = S.join_table(table, [(definition, [r for r, _ in records])], t0_ns=t0, duration_ms=duration_ms, walk=walk, repeat=repeat)
            want, outside = survey_oracle.expected(minutes, qs, records, t0_ns=t0, duration_ms=duration_ms, walk=walk, repeat=repeat)
            self.assertEqual(got["outside"], outside, round_no)
            body = [r[4:] for r in rows_of(got["data"])[1:]]
            self.assertEqual(len(body), len(want))
            for i, (row, expect) in enumerate(zip(body, want)):
                self.assertEqual(len(row), len(expect), (round_no, i))
                for cell, exp in zip(row, expect):
                    total += 1
                    if isinstance(exp, Fraction):
                        self.assertAlmostEqual(float(Fraction(cell)), float(exp), places=9, msg=(round_no, i, cell, exp))
                        self.assertNotIn("e", cell.lower())
                    else:
                        self.assertEqual(cell, exp, (round_no, i))
            self.assertEqual(drop_appended(got["data"], len(got["columns"])), table)
        self.assertGreater(total, 3000)

    def test_the_oracle_itself_sees_the_rules(self):
        """The oracle must be able to tell a wrong join from a right one: the same hand case, once with the boundary rule broken, differs."""
        qs = [q for q in JOIN_DEF["questions"] if q["type"] != "text"]
        records = [(a, S.answer_status(JOIN_DEF, a) == "ok") for a in JOIN_ANSWERS]
        want, outside = survey_oracle.expected(MINUTES, qs, records, t0_ns=A0, duration_ms=210000.0, walk=None, repeat=True)
        self.assertEqual(outside, 0)
        self.assertEqual([[c if not isinstance(c, Fraction) else str(float(c)) for c in row] for row in want][2:5], [
            ["-0.5", "", "yes", "1", "Most of it", "3", "2.5", "2", "0"], ["1.0", "Shady", "yes", "1", "Most of it", "3", "2.5", "3", "1"],
            ["3.0", "'-odd", "yes", "1", "Most of it", "3", "2.5", "3", "1"]])
        shifted = survey_oracle.expected(MINUTES, qs, records, t0_ns=A0 + 1, duration_ms=210000.0, walk=None, repeat=True)
        self.assertEqual(shifted[0][3][0], Fraction(1))                                       # unchanged: 35000 ms + 1 ns is still in the same row...
        shifted = survey_oracle.expected(MINUTES, qs, records, t0_ns=A0 - 1, duration_ms=210000.0, walk=None, repeat=True)
        self.assertNotEqual(shifted[0][3][0], Fraction(1))                                    # ...but one nanosecond the other way moves the boundary answer to the row before


def random_join_definition(rnd: random.Random) -> dict:
    kinds = [("vote", "scale", "at"), ("temp", "number", "at"), ("spot", "choice", "at"), ("rank", "choice", "at"), ("tags", "multi", "at"), ("ok_now", "yesno", "at"),
             ("vote2", "scale", "after"), ("how", "choice", "after"), ("rest", "yesno", "after"), ("water", "number", "after"), ("kinds", "multi", "after"), ("note", "text", "after")]
    questions = []
    for qid, kind, when in rnd.sample(kinds, rnd.randint(3, len(kinds))):
        q = {"id": qid, "text": qid.title(), "type": kind, "when": when, "required": False, "help": ""}
        if kind == "scale":
            q.update(min=-3, max=3, min_label="", max_label="")
        elif kind == "number":
            q.update(unit="", low=None, high=None)
        elif kind in ("choice", "multi"):
            q["choices"] = ["-cold", "Mild", "+hot", "Cool"]
            if kind == "choice":
                q["ordered"] = qid in ("rank", "how")
        elif kind == "text":
            q["max_chars"] = 100
        questions.append(q)
    return {"id": "heat", "title": "Heat", "intro": "", "format": 1, "questions": questions}


def random_record(rnd, q, duration_ms, boundary_ms):
    """(record, fits): a random answer to question q; fits says whether it is a good one (the generator knows because it chose to break it)."""
    t = None
    if q["when"] == "at":
        t = rnd.choice(boundary_ms) if boundary_ms and rnd.random() < 0.35 else float(rnd.randint(0, int(duration_ms)))
    fits = rnd.random() > 0.15 and (t is None or t >= 0)               # a time before the recording (from a boundary of an earlier row) is never a good time
    if rnd.random() < 0.1:
        return {"q": q["id"], "t_ms": t, "v": None, "skipped": True}, True
    kind = q["type"]
    if kind == "scale":
        v = rnd.randint(-3, 3) if fits else rnd.choice([9, -4, 2.5, "x", True])
    elif kind == "number":
        v = rnd.choice([0, 1, 2.5, -7.25, 0.1, 0.2, 1000]) if fits else rnd.choice(["x", True, 1e12])
    elif kind == "choice":
        v = rnd.choice(q["choices"]) if fits else rnd.choice(["Warm", 5, None])
    elif kind == "multi":
        v = rnd.sample(q["choices"], rnd.randint(1, 3)) if fits else rnd.choice([[], ["Nope"], "Mild"])
        if fits:
            v = [c for c in q["choices"] if c in v]
    elif kind == "yesno":
        v = rnd.choice([True, False]) if fits else rnd.choice([1, "yes"])
    else:
        v = "free text" if fits else 5
    if fits and q["when"] == "at" and rnd.random() < 0.05:
        return {"q": q["id"], "t_ms": None, "v": v}, False                                 # an "at" answer without a time does not fit
    return {"q": q["id"], "t_ms": t, "v": v}, fits


# ---------------------------------------------------------------------------------------------------------------------------------
# a deterministic fuzz on the example
# ---------------------------------------------------------------------------------------------------------------------------------
class Fuzz(unittest.TestCase):
    CHARS = list('[]{}"\'=#\\.,:;-+@ \t\n\r0123456789abcxyz_') + ["\x00", "\x7f", "\u2028", "\U0001F600", "\u00e9", "\ud800", "nan", "inf", "true", "1979-05-27", "07:32:00", "[[question]]", "\ufeff"]

    def mutate(self, rnd: random.Random, base: str) -> str:
        text = base
        for _ in range(rnd.randint(1, 4)):
            kind = rnd.randrange(8)
            at = rnd.randrange(len(text) + 1)
            if kind == 0:
                text = text[:at]                                                                    # truncation
            elif kind == 1 and text:
                text = text[:at] + rnd.choice(self.CHARS) + text[at + 1:]                           # a flipped character
            elif kind == 2:
                text = text[:at] + rnd.choice(self.CHARS) + text[at:]
            elif kind == 3 and text:
                text = text[:at] + text[at + rnd.randint(1, 20):]                                   # a deletion
            elif kind == 4:
                text = text[:at] + rnd.choice("[{") * rnd.choice([10, 500, 5000, 30000]) + text[at:]   # nesting
            elif kind == 5:
                text = text[:at] + rnd.choice(["9" * 5000, "9" * 400, "1e999", "-1e999", "0x" + "f" * 500, "nan", "-inf", "1" + "0" * 4300]) + text[at:]   # huge numbers
            elif kind == 6 and text:
                j = rnd.randrange(len(text))
                text = text[:at] + text[min(at, j):max(at, j)][:300] + text[at:]                    # a copied piece
            else:
                text = text[:at] + "\n" + text[at:]
        return text

    def check(self, result):
        self.assertIsInstance(result, dict)
        self.assertEqual(set(result), {"ok", "id", "definition", "errors"})
        if result["ok"]:
            self.assertEqual(result["errors"], [])
            d = result["definition"]
            self.assertEqual(parsed(S.emit_definition(d)), d)                                      # whatever was accepted is written and read again as the same
            self.assertIsNone(S.check_id(d["id"]))
            self.assertLessEqual(len(d["questions"]), S.MAX_QUESTIONS)
        else:
            self.assertIsNone(result["definition"])
            self.assertTrue(result["errors"])
            self.assertLessEqual(len(result["errors"]), S.MAX_ERRORS + 1)
            for e in result["errors"]:
                self.assertEqual(set(e), {"line", "column", "message", "code", "question"})
                self.assertNotEqual(e["code"], "internal", "a crash caught by the net: the checks must name the problem")
                self.assertIsInstance(e["message"], str)
                self.assertIn(e["message"][-1], ".?", e["message"])
                self.assertLess(len(e["message"]), 400)
                self.assertTrue(e["line"] is None or (type(e["line"]) is int and e["line"] >= 1))
                self.assertTrue(e["column"] is None or (type(e["column"]) is int and e["column"] >= 1))
        json.dumps(result, allow_nan=False)

    def test_seeded_mutations_of_the_example_never_raise(self):
        rnd = random.Random(1234)
        accepted = refused = 0
        started = time.time()
        for i in range(2500):
            text = self.mutate(rnd, S.EXAMPLE_TOML)
            if i % 3 == 0:
                try:
                    payload = text.encode("utf-8")
                except UnicodeEncodeError:
                    payload = text.encode("utf-8", "surrogatepass")                                 # bytes that are not valid UTF-8 at all
                if i % 6 == 0 and payload:
                    payload = payload[:rnd.randrange(len(payload))] + bytes([rnd.randrange(256)]) + payload[rnd.randrange(len(payload)):]
                result = S.parse_definition(payload)
            else:
                result = S.parse_definition(text)
            self.check(result)
            accepted += result["ok"]
            refused += not result["ok"]
        self.assertGreater(accepted, 50, "some mutations stay valid (a changed text, a flipped comment)")
        self.assertGreater(refused, 1000)
        self.assertLess(time.time() - started, 60)

    def test_seeded_mutations_of_a_second_base(self):
        rnd = random.Random(99)
        base = S.emit_definition(random_definition(random.Random(4))) + BASE_EXTRA
        for _ in range(800):
            self.check(S.parse_definition(self.mutate(rnd, base)))

    def test_the_byte_level_flips_of_the_example(self):
        rnd = random.Random(7)
        raw = S.EXAMPLE_TOML.encode("utf-8")
        for _ in range(800):
            data = bytearray(raw)
            for _ in range(rnd.randint(1, 6)):
                data[rnd.randrange(len(data))] = rnd.randrange(256)
            if rnd.random() < 0.3:
                data = data[:rnd.randrange(len(data))]
            self.check(S.parse_definition(bytes(data)))


BASE_EXTRA = '\n[[question]]\nid = "zz_last"\ntext = "Last?"\ntype = "yesno"\n'


class ModuleShape(unittest.TestCase):
    def test_results_carry_only_json_values(self):
        for result in (S.parse_definition(S.EXAMPLE_TOML), S.parse_definition("x"), S.validate_answer(SCALE_5, 3), S.validate_answer(SCALE_5, "x"),
                       S.check_answer_record(parsed(S.EXAMPLE_TOML), {"q": "air_now", "t_ms": 1, "v": 1}, 10), S.join_table(make_table(MINUTES), [(JOIN_DEF, [])], t0_ns=A0, duration_ms=1.0) | {"data": 0}):
            json.dumps(result, allow_nan=False)

    def test_the_module_imports_only_the_standard_library_and_the_package(self):
        import ast
        tree = ast.parse((ROOT / "gazewake" / "survey.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add("gazewake" if node.level else (node.module or "").split(".")[0])
        self.assertTrue(names <= set(sys.stdlib_module_names) | {"gazewake", "__future__"}, names)
        self.assertFalse(names & {"os", "sys", "socket", "subprocess", "pathlib", "shutil", "tempfile", "urllib", "http", "threading", "time", "random", "logging"}, names)   # pure: no I/O, no clock
        called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(called & {"open", "print", "input", "exec", "eval", "compile", "__import__"}, called)

    def test_a_bug_inside_never_escapes_the_parser_or_the_answer_checks(self):
        """The nets around the public functions: whatever goes wrong inside, a plain problem comes back instead of an exception."""
        with mock.patch.object(S, "_validate", side_effect=ZeroDivisionError("boom ZQXSENTINEL")):
            r = S.parse_definition(BASE)
        self.assertEqual((r["ok"], r["errors"][0]["code"], r["errors"][0]["message"]), (False, "internal", "GazeWake could not read this text."))
        self.assertNotIn("ZQXSENTINEL", json.dumps(r))
        with mock.patch.object(S.tomllib, "loads", side_effect=RuntimeError("deep trouble")):
            self.assertEqual(S.parse_definition(BASE)["errors"][0]["code"], "internal")
        with mock.patch.object(S.tomllib, "loads", side_effect=MemoryError()):
            self.assertEqual(S.parse_definition(BASE)["errors"][0]["code"], "bad_value")
        with mock.patch.object(S, "_validate_answer", side_effect=KeyError("x")):
            self.assertEqual(S.validate_answer(SCALE_5, 3)["ok"], False)
        with mock.patch.object(S, "_check_record", side_effect=KeyError("x")):
            self.assertEqual(S.check_answer_record(parsed(BASE), {"q": "a"})["code"], "bad_record")
        for bad in (None, 5, {}, {"id": "x"}, {"id": "x", "title": "t", "questions": [{}]}):
            with self.assertRaises(ValueError):
                S.emit_definition(bad)

    def test_a_syntax_error_without_any_position_still_gets_a_plain_sentence(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)                      # 3.14 frowns on building the error from a message alone; a future Python might do it
            r = S._syntax_error(tomllib.TOMLDecodeError("Invalid value"), "x = ?")
        e = r["errors"][0]
        self.assertEqual((e["code"], e["line"], e["column"]), ("syntax", None, None))
        self.assertIn("not valid", e["message"])

    def test_a_big_questionnaire_with_many_answers_is_fast(self):
        text = "id = \"big\"\n" + "".join(f'[[question]]\nid = "q{i}"\ntext = "Question {i}?"\ntype = "scale"\nwhen = "{"at" if i % 2 else "after"}"\nmin = 1\nmax = 7\n' for i in range(200))
        d = parsed(text)
        rnd = random.Random(2)
        answers = [{"q": f"q{rnd.randrange(200)}", "t_ms": None, "v": rnd.randint(1, 7)} for _ in range(3000)]
        for a in answers:
            if int(a["q"][1:]) % 2:
                a["t_ms"] = float(rnd.randint(0, 86_000_000))
        minutes = [utc_ns(2026, 8, 6, 0, 0) + k * MIN for k in range(1440)]
        started = time.time()
        r = S.join_table(make_table(minutes), [(d, answers)], t0_ns=minutes[0], duration_ms=86_400_000.0)
        data = S.answers_csv(d, answers, t0_ns=minutes[0], tz="UTC")
        self.assertLess(time.time() - started, 15)
        self.assertEqual(r["rows"], 1440)
        self.assertEqual(len(rows_of(data)) - 1, 3000)

    def test_etag_and_snap(self):
        self.assertEqual(S.etag_of(b"abc"), "ba7816bf8f01cfea")                                  # the first 16 hex characters of SHA-256("abc")
        self.assertEqual(S.etag_of(bytearray(b"abc")), "ba7816bf8f01cfea")
        self.assertEqual((S.snap_t_ms(167.5197), S.snap_t_ms(0.9999), S.snap_t_ms(5.0)), (167.0, 0.0, 5.0))
        self.assertEqual(rows_of(S.answers_csv(HEAT, [at("vote", S.snap_t_ms(167.5197), 1)], t0_ns=T0))[1][5], "0.167")

    def test_the_limits_are_the_ones_the_task_names(self):
        self.assertEqual((S.MAX_DEFINITION_BYTES, S.MAX_QUESTIONS, S.MAX_CHOICES, S.MAX_CHOICE_CHARS, S.MAX_TEXT_ANSWER_CHARS), (65536, 200, 30, 100, 2000))
        json.dumps(S.LIMITS, allow_nan=False)
        self.assertEqual(S.LIMITS["questions"], 200)


if __name__ == "__main__":
    unittest.main()
