"""Tests of what GazeWake keeps on disk for the Survey (gazewake/survey_store.py): the questionnaire files (surveys/<id>.toml: etag, one lock, atomic write, removal by
rename, hand-dropped files, Windows device names, nothing created by a read) and the answers file (survey_answers_<key>.json: operations, revision, conflict, a
damaged file set aside as .bad, created by the first save only, orphaned answers kept, imports with their batch, limits, threads). Synthetic data only. Every
expectation is written out in the test (arithmetic in a comment) or comes from the test's own hashlib / json, never from the code under test.
Run:  python -I -B -X utf8 tests/test_survey_store.py"""
import hashlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
from gazewake import annotations, survey, survey_store  # noqa: E402
from gazewake.survey_store import AnswerStore, DefinitionConflict, DefinitionFolder, InvalidDefinition, Refused  # noqa: E402

KEY = "0123456789abcdef"                                  # an arbitrary store key (16 hex characters)
KEY2 = "fedcba9876543210"
SECRET = "gw-survey-secret-folder"

TOML = '''# my questionnaire (this comment must survive a save, byte for byte)
id = "heat"
title = "Heat"

[[question]]
id = "comfort"
text = "How warm is it?"
type = "scale"
when = "at"
min = -3
max = 3

[[question]]
id = "shade"
text = "How much shade?"
type = "choice"
when = "after"
choices = ["none", "some", "much"]
ordered = true

[[question]]
id = "tags"
text = "What did you notice?"
type = "multi"
when = "after"
choices = ["sun", "wind", "noise"]

[[question]]
id = "temp"
text = "Temperature?"
type = "number"
when = "at"
low = 0
high = 50

[[question]]
id = "note"
text = "Anything else?"
type = "text"
when = "after"

[[question]]
id = "rested"
text = "Did you rest?"
type = "yesno"
when = "after"
'''
DEF = survey.parse_definition(TOML)["definition"]
DURATION = 60_000.0


def etag(data: bytes) -> str:
    """The test's own idea of the etag: the first 16 hex characters of the SHA-256."""
    return hashlib.sha256(data).hexdigest()[:16]


def tree(root: Path) -> list[str]:
    """Every file and folder below root (relative, sorted); [] when root does not exist."""
    if not root.exists():
        return []
    return sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*"))


def toml_with(sid: str, title: str = "T") -> str:
    return f'id = "{sid}"\ntitle = "{title}"\n\n[[question]]\nid = "q1"\ntext = "Question?"\ntype = "yesno"\nwhen = "after"\n'


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gw survey store ")
        self.addCleanup(self.tmp.cleanup)
        self.notes = Path(self.tmp.name) / SECRET
        self.folder = self.notes / "surveys"


# =====================================================================================================================
# the questionnaire files
# =====================================================================================================================
class Definitions(Scratch):
    def make(self) -> DefinitionFolder:
        return DefinitionFolder(self.notes)

    def drop(self, name: str, data: bytes) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.folder / name
        p.write_bytes(data)
        return p

    # ---- reading creates nothing
    def test_listing_and_reading_create_nothing_not_even_the_folders(self):
        f = self.make()
        self.assertEqual(f.list(), {"surveys": [], "notes": []})
        self.assertIsNone(f.read("heat"))
        self.assertEqual(tree(Path(self.tmp.name)), [])                      # the notes folder was not made either
        self.notes.mkdir()
        f.list()
        f.read("heat")
        self.assertEqual(tree(self.notes), [])                               # an existing notes folder gets no surveys folder from a read

    # ---- saving
    def test_a_new_questionnaire_is_written_exactly_as_typed_and_the_answer_describes_it(self):
        data = TOML.encode("utf-8")
        entry = self.make().save("heat", TOML, None)
        self.assertEqual((self.folder / "heat.toml").read_bytes(), data)      # comments and all, byte for byte
        self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml"])
        self.assertEqual(entry["etag"], etag(data))
        self.assertEqual(sorted(entry), sorted(["id", "file", "ok", "etag", "title", "questions", "after", "at", "size", "text", "definition", "errors", "problem"]))
        self.assertEqual((entry["id"], entry["file"], entry["ok"], entry["title"], entry["problem"], entry["errors"]), ("heat", "heat.toml", True, "Heat", None, []))
        self.assertEqual((entry["questions"], entry["after"], entry["at"], entry["size"], entry["text"]), (6, 4, 2, len(data), TOML))   # 6 questions: 2 at, 4 after
        self.assertEqual(entry["definition"], DEF)
        self.assertEqual(self.make().read("heat"), entry)                      # what is read back is what was answered
        self.assertEqual(self.make().list()["surveys"], [entry])

    def test_a_save_over_the_current_etag_replaces_the_file_and_gives_the_new_etag(self):
        f = self.make()
        first = f.save("heat", TOML, None)
        newer = TOML.replace('title = "Heat"', 'title = "Heat 2"')
        second = f.save("heat", newer, first["etag"])
        self.assertEqual(second["etag"], etag(newer.encode("utf-8")))
        self.assertNotEqual(first["etag"], second["etag"])
        self.assertEqual((self.folder / "heat.toml").read_bytes(), newer.encode("utf-8"))
        self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml"])   # no temporary file left behind

    def test_a_stale_etag_is_a_conflict_that_names_the_etag_now_and_changes_nothing(self):
        f = self.make()
        first = f.save("heat", TOML, None)
        f.save("heat", TOML.replace("Heat", "Heat B"), first["etag"])
        before = (self.folder / "heat.toml").read_bytes()
        with self.assertRaises(DefinitionConflict) as caught:
            f.save("heat", TOML.replace("Heat", "Heat C"), first["etag"])
        self.assertEqual(caught.exception.etag, etag(before))
        self.assertEqual((self.folder / "heat.toml").read_bytes(), before)
        self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml"])

    def test_null_means_new_and_never_replaces_a_file_that_is_there_also_not_a_hand_dropped_one(self):
        hand = self.drop("heat.toml", TOML.encode("utf-8"))
        with self.assertRaises(DefinitionConflict) as caught:
            self.make().save("heat", TOML.replace("Heat", "Mine"), None)
        self.assertEqual(caught.exception.etag, etag(TOML.encode("utf-8")))
        self.assertEqual(hand.read_bytes(), TOML.encode("utf-8"))

    def test_an_etag_for_a_file_that_is_gone_is_a_conflict_too(self):
        f = self.make()
        first = f.save("heat", TOML, None)
        (self.folder / "heat.toml").unlink()                                  # removed by hand
        with self.assertRaises(DefinitionConflict) as caught:
            f.save("heat", TOML, first["etag"])
        self.assertIsNone(caught.exception.etag)
        self.assertEqual(tree(self.notes), ["surveys"])

    def test_an_edit_in_notepad_between_load_and_save_is_caught(self):
        f = self.make()
        loaded = f.save("heat", TOML, None)
        notepad = TOML.replace("How warm is it?", "How hot is it?").encode("utf-8")
        (self.folder / "heat.toml").write_bytes(notepad)                      # the person saves in Notepad while the page is open
        with self.assertRaises(DefinitionConflict):
            f.save("heat", TOML.replace("Heat", "Page"), loaded["etag"])
        self.assertEqual((self.folder / "heat.toml").read_bytes(), notepad)   # the hand edit is not lost

    def test_the_text_is_checked_and_a_refused_save_makes_no_folder_and_no_file(self):
        f = self.make()
        with self.assertRaises(InvalidDefinition) as caught:
            f.save("heat", 'id = "heat"\n[[question]]\nid = "a"\ntext = "x"\ntype = "oops"\n', None)
        self.assertTrue(caught.exception.errors)
        self.assertEqual(caught.exception.errors[0]["code"], "bad_value")
        self.assertIn("The questionnaire cannot be saved as it is.", str(caught.exception))
        for sid, text, etag_, code in (("heat", toml_with("other"), None, "id_mismatch"), ("heat", 5, None, "bad_text"), ("heat", toml_with("heat"), 7, "bad_etag"),
                                       ("heat", "\ud800", None, "bad_text"), ("Heat", toml_with("heat"), None, "bad_id"), ("heat", "", None, None)):
            with self.subTest(sid=sid, code=code):
                with self.assertRaises(Refused) as caught:
                    f.save(sid, text, etag_)
                self.assertEqual(caught.exception.code, code or "invalid_questionnaire")        # (an empty text: the reading says so)
                if code is None:
                    self.assertEqual(caught.exception.errors[0]["code"], "empty")
        self.assertEqual(tree(Path(self.tmp.name)), [])

    def test_a_questionnaire_with_a_byte_order_mark_is_kept_as_typed_and_read(self):
        text = "\ufeff" + TOML
        entry = self.make().save("heat", text, None)
        self.assertEqual((self.folder / "heat.toml").read_bytes(), text.encode("utf-8"))
        self.assertTrue(entry["ok"])
        self.assertEqual(entry["text"], TOML)                                  # the editor gets the text without the mark

    # ---- Windows device names
    def test_a_device_name_is_refused_everywhere_and_the_file_system_is_not_touched(self):
        f = self.make()
        names = ["con", "prn", "aux", "nul"] + [f"com{i}" for i in range(1, 10)] + [f"lpt{i}" for i in range(1, 10)]
        boom = AssertionError("the file system was touched for a device name")
        with mock.patch("builtins.open", side_effect=boom), mock.patch.object(os, "lstat", side_effect=boom), mock.patch.object(os, "scandir", side_effect=boom), \
                mock.patch.object(os, "replace", side_effect=boom), mock.patch.object(os, "rename", side_effect=boom), mock.patch.object(Path, "mkdir", side_effect=boom):
            for name in names:
                with self.subTest(name=name):
                    self.assertRaises(Refused, f.save, name, toml_with(name), None)
                    self.assertRaises(Refused, f.read, name)
                    self.assertRaises(Refused, f.remove, name, "0" * 16)
                    try:
                        f.save(name, toml_with(name), None)
                    except Refused as e:
                        self.assertEqual(e.code, "bad_id")
                        self.assertIn("Windows", str(e))
        self.assertEqual(tree(Path(self.tmp.name)), [])

    def test_a_listed_file_with_a_device_name_is_shown_as_unusable_and_never_opened(self):
        # (such a file cannot be made with an ordinary open on Windows: the entries are made up)
        class Fake:
            def __init__(self, name, mode=stat.S_IFREG, attrs=0):
                self.name, self.path, self._st = name, os.path.join(str(SECRET), name), SimpleNamespace(st_mode=mode, st_file_attributes=attrs, st_size=3, st_mtime=0)

            def stat(self, follow_symlinks=True):
                return self._st
        entries = [Fake("con.toml"), Fake("nul.toml"), Fake("lpt1.toml"), Fake("Heat.toml"), Fake("my questionnaire.toml"), Fake("a.b.toml")]
        with mock.patch.object(os, "scandir", return_value=entries), mock.patch("builtins.open", side_effect=AssertionError("opened")):
            listing = self.make().list()["surveys"]
        self.assertEqual([e["file"] for e in listing], ["Heat.toml", "a.b.toml", "con.toml", "lpt1.toml", "my questionnaire.toml", "nul.toml"])
        for e in listing:
            self.assertFalse(e["ok"])
            self.assertIsNone(e["id"])
            self.assertIsNone(e["etag"])
            self.assertEqual(e["errors"][0]["code"], "bad_file_name")
            self.assertEqual(e["definition"], None)
            self.assertEqual(e["text"], "")

    # ---- the listing
    def test_the_listing_skips_temporary_removed_and_other_files_and_does_not_follow_links(self):
        self.drop("heat.toml", TOML.encode("utf-8"))
        self.drop("heat.toml.abc123.tmp", b"half")
        self.drop("heat.toml.removed", TOML.encode("utf-8"))
        self.drop("heat.toml.removed2", TOML.encode("utf-8"))
        self.drop("heat.toml.removed17", TOML.encode("utf-8"))
        self.drop("readme.txt", b"hello")
        self.drop("heat.toml.bad", b"x")
        (self.folder / "folder.toml").mkdir()                                  # a folder with a questionnaire name
        names = [e["file"] for e in self.make().list()["surveys"]]
        self.assertEqual(names, ["heat.toml"])
        # a link and a reparse point (a junction, a cloud placeholder) are skipped; the entries are made up so that no privilege is needed
        link = SimpleNamespace(name="linked.toml", path="x", stat=lambda follow_symlinks=True: SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0, st_size=1, st_mtime=0))
        reparse = SimpleNamespace(name="reparse.toml", path="y", stat=lambda follow_symlinks=True: SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400, st_size=1, st_mtime=0))
        with mock.patch.object(os, "scandir", return_value=[link, reparse]), mock.patch("builtins.open", side_effect=AssertionError("opened")):
            self.assertEqual(self.make().list()["surveys"], [])

    def test_a_file_that_ends_in_toml_txt_is_not_read_and_a_note_says_why(self):
        self.drop("heat.toml.txt", TOML.encode("utf-8"))                       # Notepad adds .txt and Windows hides it
        self.drop("sea.TOML.txt", TOML.encode("utf-8"))
        listing = self.make().list()
        self.assertEqual(listing["surveys"], [])
        self.assertEqual(len(listing["notes"]), 1)
        self.assertIn("2 files", listing["notes"][0])
        self.assertIn("end in .toml.txt", listing["notes"][0])
        self.assertIn(".toml only", listing["notes"][0])
        one = self.make()
        self.drop("x.toml.txt", b"1")
        self.drop("heat.toml", b"")
        self.assertIn("3 files", one.list()["notes"][0])

    def test_a_hand_dropped_valid_file_is_listed_and_a_hand_dropped_invalid_one_is_listed_with_its_problems_and_left_alone(self):
        good = self.drop("heat.toml", TOML.encode("utf-8"))
        bad_bytes = b'id = "broken"\n[[question]]\nid = "a"\ntext = "x"\ntype = "scale"\nmin = 5\nmax = 1\n'
        bad = self.drop("broken.toml", bad_bytes)
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (good, bad)}
        listing = self.make().list()["surveys"]
        self.assertEqual([e["id"] for e in listing], ["broken", "heat"])
        broken, heat = listing
        self.assertTrue(heat["ok"] and heat["definition"] == DEF)
        self.assertFalse(broken["ok"])
        self.assertIsNone(broken["definition"])
        self.assertEqual(broken["etag"], etag(bad_bytes))
        self.assertEqual(broken["text"], bad_bytes.decode("utf-8"))
        self.assertTrue(broken["errors"] and broken["problem"] == broken["errors"][0]["message"])
        for e in broken["errors"]:
            self.assertEqual(sorted(e), ["code", "column", "line", "message", "question"])
        # saving ANOTHER questionnaire, listing and reading change neither file
        self.make().save("other", toml_with("other"), None)
        self.make().read("broken")
        for p, (data, mtime) in before.items():
            self.assertEqual((p.read_bytes(), p.stat().st_mtime_ns), (data, mtime))

    def test_a_file_whose_inner_id_differs_from_its_name_is_not_usable(self):
        self.drop("heat.toml", toml_with("cold").encode("utf-8"))
        e = self.make().read("heat")
        self.assertFalse(e["ok"])
        self.assertIsNone(e["definition"])
        self.assertEqual([x["code"] for x in e["errors"]], ["id_mismatch"])

    def test_odd_encodings_and_huge_files_are_listed_with_a_problem_and_never_crash(self):
        self.drop("utf16.toml", TOML.encode("utf-16"))
        self.drop("latin.toml", b'id = "latin"\ntitle = "caf\xe9"\n')
        huge = self.drop("huge.toml", b"# " + b"x" * 200_000)
        self.drop("empty.toml", b"")
        self.drop("deep.toml", b"a = " + b"[" * 60_000)                           # 60,000 opening brackets: a RecursionError inside the TOML reader
        self.drop("braces.toml", b"a = " + b"{b=" * 20_000)
        self.drop("dates.toml", b'id = "dates"\ntitle = 2027-07-20\n')
        self.drop("notanumber.toml", b'id = "notanumber"\ntitle = nan\n')
        self.drop("bignumber.toml", b'id = "bignumber"\ntitle = "x"\n[[question]]\nid = "a"\ntext = "t"\ntype = "number"\nlow = ' + b"9" * 4000 + b"\n")
        got = {e["id"]: e for e in self.make().list()["surveys"]}
        self.assertEqual({k: v["errors"][0]["code"] for k, v in got.items()}, {"utf16": "bad_encoding", "latin": "bad_encoding", "huge": "too_big", "empty": "empty", "deep": "too_deep",
                                                                              "braces": "too_deep", "dates": "bad_value", "notanumber": "bad_value", "bignumber": "bad_value"})
        for entry in got.values():
            self.assertFalse(entry["ok"])
            self.assertIsNone(entry["definition"])
            json.dumps(entry, allow_nan=False)                                    # whatever the file held, the entry can be sent to the page
        self.assertEqual(got["huge"]["size"], survey.MAX_DEFINITION_BYTES + 1)         # only as much as the limit was read
        self.assertEqual(got["huge"]["text"], "")
        self.assertEqual(huge.stat().st_size, 200_002)

    def test_the_listing_stops_at_fifty_and_a_new_questionnaire_number_fifty_one_is_refused(self):
        f = self.make()
        for i in range(52):
            self.drop(f"s{i:02d}.toml", toml_with(f"s{i:02d}").encode("utf-8"))
        listing = f.list()
        self.assertEqual(len(listing["surveys"]), 50)
        self.assertEqual(listing["surveys"][0]["id"], "s00")
        self.assertEqual(listing["surveys"][-1]["id"], "s49")
        self.assertEqual(len(listing["notes"]), 1)
        self.assertIn("more than 50", listing["notes"][0])
        with self.assertRaises(Refused) as caught:
            f.save("extra", toml_with("extra"), None)
        self.assertEqual(caught.exception.code, "too_many_surveys")
        self.assertFalse((self.folder / "extra.toml").exists())
        entry = f.read("s05")
        self.assertEqual(f.save("s05", toml_with("s05", "Changed"), entry["etag"])["title"], "Changed")      # changing one of the fifty is fine

    def test_a_link_or_folder_in_the_place_of_a_questionnaire_is_not_written_over(self):
        (self.folder / "heat.toml").mkdir(parents=True)
        with self.assertRaises(Refused) as caught:
            self.make().save("heat", TOML, None)
        self.assertEqual(caught.exception.code, "file_blocked")
        self.assertTrue((self.folder / "heat.toml").is_dir())
        self.assertIsNone(self.make().read("heat"))

    # ---- removal by rename
    def test_remove_renames_and_keeps_the_bytes_and_a_later_removal_gets_the_next_name(self):
        f = self.make()
        for n, suffix in enumerate((".removed", ".removed2", ".removed3"), 1):
            text = TOML.replace("Heat", f"Heat {n}")
            entry = f.save("heat", text, None)
            f.remove("heat", entry["etag"])
            self.assertEqual((self.folder / f"heat.toml{suffix}").read_bytes(), text.encode("utf-8"))
            self.assertFalse((self.folder / "heat.toml").exists())
            self.assertEqual(f.list()["surveys"], [])
            self.assertIsNone(f.read("heat"))
        self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml.removed", "surveys/heat.toml.removed2", "surveys/heat.toml.removed3"])

    def test_remove_needs_the_current_etag_and_an_existing_questionnaire(self):
        f = self.make()
        entry = f.save("heat", TOML, None)
        with self.assertRaises(DefinitionConflict) as caught:
            f.remove("heat", "0" * 16)
        self.assertEqual(caught.exception.etag, entry["etag"])
        self.assertTrue((self.folder / "heat.toml").exists())
        for args, code in ((("heat", None), "bad_etag"), (("heat", 5), "bad_etag"), (("nosuch", entry["etag"]), "unknown_survey"), (("Heat", entry["etag"]), "bad_id")):
            with self.subTest(args=args):
                with self.assertRaises(Refused) as r:
                    f.remove(*args)
                self.assertEqual(r.exception.code, code)
        self.assertTrue((self.folder / "heat.toml").exists())
        f.remove("heat", entry["etag"])

    # ---- the housekeeping
    def test_old_leftovers_of_a_crash_are_cleaned_on_the_next_save_and_young_ones_are_left(self):
        f = self.make()
        entry = f.save("heat", TOML, None)
        stale = self.drop("heat.toml.abc12345.tmp", b"partial")                 # what tempfile.mkstemp makes: <id>.toml.<8 characters>.tmp
        fresh = self.drop("heat.toml.def45678.tmp", b"partial")
        other = self.drop("notes.tmp", b"not ours")
        old = time.time() - 3600
        os.utime(stale, (old, old))
        os.utime(other, (old, old))
        self.assertEqual([e["id"] for e in f.list()["surveys"]], ["heat"])      # a leftover is not a questionnaire
        f.save("heat", TOML.replace("Heat", "Heat 3"), entry["etag"])
        self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml", "surveys/heat.toml.def45678.tmp", "surveys/notes.tmp"])

    def test_only_a_name_that_mkstemp_makes_is_ever_cleaned_up_a_backup_that_looks_alike_stays(self):
        """A person's own file in the folder (a backup, a copy from a sync program, an editor's swap file) may end in .tmp and hold '.toml.' in its name. It is never deleted,
        however old it is: only <id>.toml.<8 characters of a-z 0-9 _>.tmp is a leftover of ours."""
        f = self.make()
        entry = f.save("heat", TOML, None)
        keep = ["heat.toml.tmp", "my notes.toml.old.tmp", "heat.toml.abc123.tmp", "heat.toml.abc123456.tmp", "heat.toml.ABCD5678.tmp", "heat.toml.abcd-123.tmp",
                "9heat.toml.abcd1234.tmp", "heat.toml.abcd1234.tmp.bak", "x.toml.abcd1234.TMP"]
        gone = ["heat.toml.abcd1234.tmp", "a.toml.a_b_c_d9.tmp"]
        old = time.time() - 3600
        for name in keep + gone:
            os.utime(self.drop(name, b"x"), (old, old))
        f.save("heat", TOML.replace("Heat", "Heat 3"), entry["etag"])
        left = sorted(e.name for e in self.folder.iterdir())
        self.assertEqual(left, sorted(["heat.toml"] + keep))

    def test_a_failed_write_leaves_the_old_file_the_old_etag_no_temporary_file_and_no_path_in_the_message(self):
        f = self.make()
        entry = f.save("heat", TOML, None)
        before = (self.folder / "heat.toml").read_bytes()
        secret = r"C:\secret\place\of\the\disk"
        for what in ("the swap fails", "the data cannot be written"):
            with self.subTest(what):
                patch = (mock.patch.object(annotations, "_replace", side_effect=OSError(secret)) if what == "the swap fails"
                         else mock.patch.object(annotations.os, "fsync", side_effect=OSError(secret)))
                with patch, self.assertRaises(survey_store.StoreError) as caught:
                    f.save("heat", TOML.replace("Heat", "New"), entry["etag"])
                message = str(caught.exception)
                self.assertNotIn("secret", message)
                self.assertNotIn(SECRET, message)
                self.assertTrue(message.endswith("."))
                self.assertEqual((self.folder / "heat.toml").read_bytes(), before)
                self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml"])
        self.assertEqual(f.save("heat", TOML.replace("Heat", "New"), entry["etag"])["title"], "New")      # the disk is back: the same save works

    def test_a_failed_removal_leaves_the_file_where_it_is(self):
        f = self.make()
        entry = f.save("heat", TOML, None)
        with mock.patch.object(survey_store, "_replace", side_effect=OSError(r"C:\secret")):
            with self.assertRaises(survey_store.StoreError) as caught:
                f.remove("heat", entry["etag"])
        self.assertNotIn("secret", str(caught.exception))
        self.assertTrue((self.folder / "heat.toml").exists())

    def test_eight_saves_with_one_etag_at_once_one_wins_and_seven_are_conflicts(self):
        f = self.make()
        entry = f.save("heat", TOML, None)
        results, barrier = [], threading.Barrier(8)

        def work(i):
            barrier.wait()
            try:
                results.append(("ok", self.make().save("heat", TOML.replace("Heat", f"Writer {i}"), entry["etag"])["title"]))
            except DefinitionConflict:
                results.append(("conflict", None))
        real = survey_store.atomic_write

        def slow_write(path, data):                                           # a slow disk: without the lock every thread would have compared the etag before anybody wrote
            time.sleep(0.05)
            real(path, data)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        with mock.patch.object(survey_store, "atomic_write", slow_write):
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(sorted(r[0] for r in results), ["conflict"] * 7 + ["ok"])
        winner = next(r[1] for r in results if r[0] == "ok")
        self.assertEqual(f.read("heat")["title"], winner)
        self.assertEqual(tree(self.notes), ["surveys", "surveys/heat.toml"])

    def test_eight_new_questionnaires_with_one_name_at_once_one_wins(self):
        results, barrier = [], threading.Barrier(8)

        def work(i):
            barrier.wait()
            try:
                self.make().save("heat", TOML.replace("Heat", f"Writer {i}"), None)
                results.append("ok")
            except DefinitionConflict:
                results.append("conflict")
        real = survey_store.atomic_write

        def slow_write(path, data):
            time.sleep(0.05)
            real(path, data)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        with mock.patch.object(survey_store, "atomic_write", slow_write):
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(sorted(results), ["conflict"] * 7 + ["ok"])

    def test_the_notes_folder_must_not_be_inside_the_program_folder_and_the_message_has_no_path(self):
        with self.assertRaises(survey_store.StoreError) as caught:
            DefinitionFolder(ROOT / "gazewake" / "notes")
        self.assertNotIn(str(ROOT), str(caught.exception))

    def test_every_sentence_of_the_definition_store_passes_the_wording_lint(self):
        texts = [survey_store.TEXT_NOT_TEXT, survey_store.TEXT_BAD_CHAR, survey_store.TEXT_INVALID, survey_store.TEXT_ID_MISMATCH, survey_store.TEXT_CHANGED_ELSEWHERE,
                 survey_store.TEXT_TOO_MANY, survey_store.TEXT_NOT_A_FILE, survey_store.TEXT_BAD_ETAG, survey_store.TEXT_BAD_FILE_NAME, survey_store.TEXT_UNREADABLE,
                 survey_store.TEXT_ID_FILE, survey_store.TEXT_FOLDER_UNREADABLE, survey_store.TEXT_NOT_WRITTEN, survey_store.TEXT_NOT_REMOVED, survey_store.TEXT_MORE_FILES,
                 survey_store.TEXT_TXT_HINT.format(n=2, s="s", e="", are="are"), survey_store.TEXT_TXT_HINT.format(n=1, s="", e="s", are="is")]
        contract.assert_ok(contract.check_wording(texts, where="definition store"))
        for t in texts:
            self.assertTrue(t.endswith("."), t)
            self.assertNotIn(SECRET, t)


# =====================================================================================================================
# the answers file
# =====================================================================================================================
def put(store: AnswerStore, items, *, sid="heat", revision=None, **kw) -> int:
    return store.apply(sid, DEF, expected_revision=revision, set_items=items, duration_ms=DURATION, **kw)


def comfort(v, t=1000.0):
    return {"q": "comfort", "t_ms": t, "v": v}


def without_ids(document: dict, sid: str = "heat") -> list[dict]:
    return [{k: v for k, v in a.items() if k != "id"} for a in document["surveys"][sid]["answers"]]


class Answers(Scratch):
    def setUp(self):
        super().setUp()
        self.path = self.notes / f"survey_answers_{KEY}.json"
        self.store = AnswerStore(self.notes, KEY)

    def listing(self) -> list[str]:
        return tree(self.notes)

    def disk(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    # ---- the file is made by the first save only
    def test_a_new_store_is_empty_and_reading_creates_nothing_not_even_the_folder(self):
        self.assertEqual(self.store.document(), {"version": 1, "revision": 0, "surveys": {}})
        self.assertEqual((self.store.current_revision(), self.store.revision, self.store.load_note), (0, 0, None))
        survey_store.shared_store(self.notes, KEY).document()
        self.assertFalse(self.notes.exists())
        self.notes.mkdir()
        AnswerStore(self.notes, KEY).document()
        self.assertEqual(self.listing(), [])

    def test_the_first_save_makes_the_documented_file_and_nothing_else(self):
        rev = put(self.store, [comfort(2, 1234.5), {"q": "shade", "t_ms": None, "v": "some"}, {"q": "tags", "t_ms": None, "v": ["noise", "sun"]},
                               {"q": "rested", "t_ms": None, "v": True}, {"q": "temp", "t_ms": 5000.0, "v": 21.5},
                               {"q": "note", "t_ms": None, "v": "Shady street"}])
        self.assertEqual(rev, 1)
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])        # one file, no temporary file
        disk = self.disk()
        self.assertEqual(sorted(disk), ["revision", "surveys", "version"])
        self.assertEqual((disk["version"], disk["revision"]), (1, 1))
        answers = disk["surveys"]["heat"]["answers"]
        for a in answers:
            self.assertRegex(a["id"], r"^[0-9a-f]{8}$")
        self.assertEqual(len({a["id"] for a in answers}), 6)
        self.assertEqual(without_ids(self.store.document()), [
            {"q": "comfort", "t_ms": 1234.0, "v": 2, "src": "viewer"},                       # 1234.5 ms is cut to 1234 (a whole millisecond, the resolution of the exports)
            {"q": "shade", "t_ms": None, "v": "some", "src": "viewer"},
            {"q": "tags", "t_ms": None, "v": ["sun", "noise"], "src": "viewer"},              # kept in the order of the choices of the question
            {"q": "rested", "t_ms": None, "v": True, "src": "viewer"},
            {"q": "temp", "t_ms": 5000.0, "v": 21.5, "src": "viewer"},
            {"q": "note", "t_ms": None, "v": "Shady street", "src": "viewer"}])
        self.assertEqual(disk["surveys"]["heat"]["imports"], {})
        self.assertNotIn(KEY, self.path.read_text(encoding="utf-8"))
        self.assertNotIn(SECRET, self.path.read_text(encoding="utf-8"))
        # the file is the one a second store reads
        again = AnswerStore(self.notes, KEY)
        self.assertEqual(again.document(), self.store.document())
        self.assertEqual(again.revision, 1)

    def test_a_save_that_changes_nothing_writes_nothing_and_keeps_the_revision(self):
        self.assertEqual(self.store.apply("heat", DEF, expected_revision=0, clear=True), 0)       # nothing to clear: no file
        self.assertEqual(self.store.apply("heat", None, expected_revision=0, remove_ids=[]), 0)
        self.assertEqual(self.listing(), [])
        put(self.store, [{"q": "shade", "t_ms": None, "v": "some"}], revision=0)
        before = self.path.read_bytes()
        mtime = self.path.stat().st_mtime_ns
        self.assertEqual(put(self.store, [{"q": "shade", "t_ms": None, "v": "some"}], revision=1), 1)   # the same answer to a question asked once: same id, same content
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), (before, mtime))

    # ---- the rules of the operations
    def test_a_question_asked_once_keeps_one_answer_and_a_question_at_a_moment_collects_many(self):
        put(self.store, [{"q": "shade", "t_ms": None, "v": "none"}])
        first_id = self.store.document()["surveys"]["heat"]["answers"][0]["id"]
        put(self.store, [{"q": "shade", "t_ms": None, "v": "much"}])
        answers = self.store.document()["surveys"]["heat"]["answers"]
        self.assertEqual([(a["id"], a["v"]) for a in answers], [(first_id, "much")])        # replaced in place, same id
        put(self.store, [comfort(1, 100.0), comfort(-3, 100.0), comfort(0, 9000.0)])
        self.assertEqual([(a["q"], a["t_ms"], a["v"]) for a in self.store.document()["surveys"]["heat"]["answers"]],
                         [("shade", None, "much"), ("comfort", 100.0, 1), ("comfort", 100.0, -3), ("comfort", 9000.0, 0)])      # a -3 vote stays -3
        put(self.store, [{"q": "shade", "t_ms": None, "v": "some"}, {"q": "shade", "t_ms": None, "v": "none"}])                   # two in one request: the later wins
        self.assertEqual([a["v"] for a in self.store.document()["surveys"]["heat"]["answers"] if a["q"] == "shade"], ["none"])

    def test_an_answer_can_be_replaced_by_its_id_and_a_removed_or_foreign_id_is_refused(self):
        put(self.store, [comfort(1, 100.0), comfort(2, 200.0)])
        a, b = self.store.document()["surveys"]["heat"]["answers"]
        put(self.store, [{"id": a["id"], "q": "comfort", "t_ms": 150.0, "v": -1}])
        got = self.store.document()["surveys"]["heat"]["answers"]
        self.assertEqual([(x["id"], x["t_ms"], x["v"]) for x in got], [(a["id"], 150.0, -1), (b["id"], 200.0, 2)])
        before = self.path.read_bytes()
        for item, code in (({"id": "ffffffff", "q": "comfort", "t_ms": 1.0, "v": 1}, "unknown_answer"), ({"id": 5, "q": "comfort", "t_ms": 1.0, "v": 1}, "unknown_answer"),
                           ({"id": a["id"], "q": "temp", "t_ms": 1.0, "v": 1}, "bad_request")):
            with self.subTest(code=code):
                with self.assertRaises(Refused) as caught:
                    put(self.store, [item])
                self.assertEqual((caught.exception.code, caught.exception.fields), (code, {"index": 0}))
        self.assertEqual(self.path.read_bytes(), before)

    def test_remove_and_clear_work_without_a_usable_questionnaire(self):
        put(self.store, [comfort(1, 100.0), comfort(2, 200.0), {"q": "shade", "t_ms": None, "v": "none"}])
        ids = [a["id"] for a in self.store.document()["surveys"]["heat"]["answers"]]
        self.assertEqual(self.store.apply("heat", None, expected_revision=1, remove_ids=[ids[0]]), 2)       # no definition at all (the questionnaire was removed)
        self.assertEqual([a["id"] for a in self.store.document()["surveys"]["heat"]["answers"]], ids[1:])
        before = self.path.read_bytes()
        with self.assertRaises(Refused) as caught:
            self.store.apply("heat", None, expected_revision=2, remove_ids=[ids[0]])                       # already gone
        self.assertEqual(caught.exception.code, "unknown_answer")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.apply("heat", None, expected_revision=2, clear=True), 3)
        self.assertEqual(self.store.document()["surveys"], {})                                             # an empty questionnaire leaves no section
        self.assertEqual(self.disk()["surveys"], {})

    def test_clear_takes_every_answer_of_one_questionnaire_and_leaves_the_others(self):
        other = survey.parse_definition(toml_with("cold"))["definition"]
        put(self.store, [comfort(1)])
        self.store.apply("cold", other, expected_revision=1, set_items=[{"q": "q1", "t_ms": None, "v": False}], duration_ms=DURATION)
        self.assertEqual(sorted(self.store.document()["surveys"]), ["cold", "heat"])
        self.store.apply("heat", DEF, expected_revision=2, clear=True, set_items=[comfort(3, 7.0)], duration_ms=DURATION)          # clear, then set: a replacement of everything
        doc = self.store.document()
        self.assertEqual([(a["q"], a["v"]) for a in doc["surveys"]["heat"]["answers"]], [("comfort", 3)])
        self.assertEqual([a["v"] for a in doc["surveys"]["cold"]["answers"]], [False])
        self.assertEqual(self.store.clear_all(3), 4)
        self.assertEqual((self.store.document()["surveys"], self.disk()["revision"]), ({}, 4))

    def test_clear_all_and_apply_refuse_a_revision_that_is_not_the_current_one_in_either_direction(self):
        """409 means: somebody saved in between. A window that last saw revision 1 must not erase a recording that is at revision 2, and a revision from the future is
        just as wrong (the page never holds one)."""
        put(self.store, [comfort(1)], revision=0)
        put(self.store, [comfort(2)], revision=1)
        before = self.path.read_bytes()
        with self.assertRaises(annotations.Conflict) as caught:
            self.store.clear_all(1)                                                     # stale
        self.assertEqual(caught.exception.revision, 2)
        self.assertEqual(self.path.read_bytes(), before)
        with self.assertRaises(annotations.Conflict) as caught:
            self.store.clear_all(7)                                                     # from the future
        self.assertEqual(caught.exception.revision, 2)
        for wrong in (3, 7, 100, 1, 0):
            with self.subTest(wrong=wrong):
                with self.assertRaises(annotations.Conflict) as caught:
                    put(self.store, [comfort(3)], revision=wrong)
                self.assertEqual(caught.exception.revision, 2)
                with self.assertRaises(annotations.Conflict):
                    self.store.apply("heat", None, expected_revision=wrong, clear=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.clear_all(2), 3)                                    # the current one works
        self.assertEqual(self.store.document()["surveys"], {})

    def test_clear_all_on_a_recording_without_answers_makes_no_file(self):
        self.assertEqual(self.store.clear_all(0), 0)
        self.assertEqual(self.listing(), [])
        self.assertRaises(Refused, self.store.clear_all, "0")

    def test_a_skipped_question_is_kept_apart_from_an_unanswered_one(self):
        put(self.store, [{"q": "shade", "t_ms": None, "v": None, "skipped": True}, {"q": "comfort", "t_ms": 5.0, "v": None, "skipped": True}])
        self.assertEqual(without_ids(self.store.document()), [{"q": "shade", "t_ms": None, "v": None, "skipped": True, "src": "viewer"},
                                                              {"q": "comfort", "t_ms": 5.0, "v": None, "skipped": True, "src": "viewer"}])

    # ---- refusals
    def test_every_refusal_has_a_code_a_plain_sentence_and_the_position_and_changes_nothing(self):
        put(self.store, [comfort(1)])
        before = self.path.read_bytes()
        cases = [
            ("a text for a scale", comfort("2"), "wrong_type"),
            ("a bool for a scale", comfort(True), "wrong_type"),
            ("a half for a scale", comfort(1.5), "not_whole"),
            ("outside the scale", comfort(4), "out_of_range"),
            ("a time before the start", comfort(1, -1.0), "bad_time"),
            ("a time after the end", comfort(1, DURATION + 0.5), "bad_time"),
            ("no time for a moment", {"q": "comfort", "t_ms": None, "v": 1}, "needs_time"),
            ("a time for after the walk", {"q": "shade", "t_ms": 5.0, "v": "none"}, "has_time"),
            ("an unknown question", {"q": "nope", "t_ms": None, "v": 1}, "unknown_question"),
            ("a label that is not a choice", {"q": "shade", "t_ms": None, "v": "all"}, "not_a_choice"),
            ("a choice twice", {"q": "tags", "t_ms": None, "v": ["sun", "sun"]}, "duplicate_choice"),
            ("a number over the high bound", {"q": "temp", "t_ms": 1.0, "v": 51}, "out_of_range"),
            ("infinity", {"q": "temp", "t_ms": 1.0, "v": float("inf")}, "not_finite"),
            ("an empty text", {"q": "note", "t_ms": None, "v": ""}, "empty"),
            ("a text that is too long", {"q": "note", "t_ms": None, "v": "x" * 501}, "too_long"),
            ("a control character", {"q": "note", "t_ms": None, "v": "a\x00b"}, "bad_characters"),
            ("a yes that is a text", {"q": "rested", "t_ms": None, "v": "yes"}, "wrong_type"),
            ("a skipped answer with a value", {"q": "shade", "t_ms": None, "v": "none", "skipped": True}, "bad_record"),
            ("a skipped that is not true or false", {"q": "shade", "t_ms": None, "v": None, "skipped": "yes"}, "bad_record"),
            ("not an object", "comfort", "bad_request"),
            ("a field that does not exist", {"q": "comfort", "t_ms": 1.0, "v": 1, "colour": "red"}, "bad_request"),
        ]
        for name, item, code in cases:
            with self.subTest(name):
                with self.assertRaises(Refused) as caught:
                    put(self.store, [comfort(2, 10.0), item], revision=1)
                e = caught.exception
                self.assertEqual((e.code, e.fields), (code, {"index": 1}))
                self.assertTrue(str(e).endswith((".", "?")), str(e))
                self.assertNotIn("x" * 20, str(e))
                self.assertEqual(self.path.read_bytes(), before)                   # all or nothing: the good first answer was not kept either
                self.assertEqual(self.store.revision, 1)
                self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])

    def test_the_viewer_cannot_set_the_source_the_batch_or_the_file_time(self):
        for extra in ({"src": "import"}, {"batch": "i0123abc"}, {"t_file_ms": 5.0}, {"src": "viewer"}):
            with self.subTest(extra=extra):
                with self.assertRaises(Refused) as caught:
                    put(self.store, [{**comfort(1), **extra}])
                self.assertEqual(caught.exception.code, "bad_request")
        self.assertEqual(self.listing(), [])

    def test_bad_arguments_are_refused(self):
        for kw, code in (({"expected_revision": "1"}, "bad_revision"), ({"expected_revision": True}, "bad_revision"), ({"expected_revision": 1.0}, "bad_revision")):
            with self.assertRaises(Refused) as caught:
                self.store.apply("heat", DEF, set_items=[comfort(1)], duration_ms=DURATION, **kw)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(Refused) as caught:
            self.store.apply("Heat", DEF, expected_revision=None, set_items=[comfort(1)])
        self.assertEqual(caught.exception.code, "bad_id")
        with self.assertRaises(Refused) as caught:
            self.store.apply("heat", None, expected_revision=None, set_items=[comfort(1)])
        self.assertEqual(caught.exception.code, "survey_invalid")
        with self.assertRaises(Refused) as caught:
            self.store.apply("cold", DEF, expected_revision=None, set_items=[comfort(1)])                # the definition is another questionnaire's
        self.assertEqual(caught.exception.code, "survey_invalid")
        with self.assertRaises(Refused) as caught:
            put(self.store, [comfort(1)] * (survey_store.MAX_SET_ITEMS + 1))
        self.assertEqual(caught.exception.code, "too_many_items")
        self.assertEqual(self.listing(), [])

    # ---- revision and conflict
    def test_a_stale_revision_is_a_conflict_that_names_the_current_one(self):
        put(self.store, [comfort(1)], revision=0)
        put(self.store, [comfort(2)], revision=1)
        before = self.path.read_bytes()
        with self.assertRaises(annotations.Conflict) as caught:
            put(self.store, [comfort(3)], revision=1)
        self.assertEqual(caught.exception.revision, 2)
        self.assertIs(survey_store.Conflict, annotations.Conflict)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(put(self.store, [comfort(3)], revision=None), 3)               # None: no check, but the new revision builds on the newest

    def test_another_window_saves_and_a_save_based_on_the_old_view_is_refused_even_with_the_same_number(self):
        other = AnswerStore(self.notes, KEY)                                            # another GazeWake window: its own store on the same file
        put(self.store, [comfort(1)], revision=0)
        other.document()                                                                # that window reloads and sees revision 1
        put(other, [comfort(2)], revision=1)
        with self.assertRaises(annotations.Conflict) as caught:
            put(self.store, [comfort(3)], revision=1)                                   # this store had revision 1 in memory; the file is at 2
        self.assertEqual(caught.exception.revision, 2)
        self.assertEqual([a["v"] for a in self.store.document()["surveys"]["heat"]["answers"]], [1, 2])      # the read took the other window's work over
        # same revision NUMBER but different content (a hand edit of the file): also a conflict
        doc = self.disk()
        doc["surveys"]["heat"]["answers"][0]["v"] = 3
        self.path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(annotations.Conflict):
            put(other, [comfort(0)], revision=2)

    def test_eight_threads_each_adding_an_answer_get_eight_revisions_and_lose_nothing(self):
        barrier, revisions = threading.Barrier(8), []

        def work(i):
            barrier.wait()
            revisions.append(put(self.store, [comfort(i - 3 if i < 7 else 3, 1000.0 + i)], revision=None))
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(revisions), list(range(1, 9)))
        self.assertEqual(len(self.store.document()["surveys"]["heat"]["answers"]), 8)
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])

    def test_eight_threads_all_based_on_revision_zero_exactly_one_wins(self):
        barrier, outcomes = threading.Barrier(8), []

        def work(i):
            barrier.wait()
            try:
                put(self.store, [comfort(1, 100.0 + i)], revision=0)
                outcomes.append("ok")
            except annotations.Conflict:
                outcomes.append("conflict")
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(outcomes), ["conflict"] * 7 + ["ok"])
        self.assertEqual(len(self.store.document()["surveys"]["heat"]["answers"]), 1)

    # ---- a damaged file
    def test_a_damaged_file_is_set_aside_as_bad_with_a_plain_note_and_kept_byte_for_byte(self):
        good_answer = {"id": "abcd1234", "q": "comfort", "t_ms": 5.0, "v": 1, "src": "viewer"}

        def file_with(**changes):
            d = {"version": 1, "revision": 1, "surveys": {"heat": {"answers": [dict(good_answer)], "imports": {}}}}
            d.update(changes)
            return json.dumps(d).encode("utf-8")

        def with_answer(**changes):
            a = {**good_answer, **changes}
            return file_with(surveys={"heat": {"answers": [a], "imports": {}}})
        cases = {
            "not json": b"{not json at all", "empty": b"", "binary": bytes(range(256)), "a list": b"[1, 2, 3]", "not utf-8": b'{"version": 1, "revision": 1, "x": "\xff\xfe"}',
            "NaN": file_with().replace(b'"t_ms": 5.0', b'"t_ms": NaN'), "Infinity": file_with().replace(b'"v": 1', b'"v": Infinity'),
            "version 2": file_with(version=2), "version true": file_with(version=True), "no revision": json.dumps({"version": 1, "surveys": {}}).encode("utf-8"),
            "revision -1": file_with(revision=-1), "revision true": file_with(revision=True), "revision 1.0": file_with(revision=1.0),
            "an unknown top-level field": file_with(colour="red"), "surveys is a list": file_with(surveys=[]),
            "an id with capitals": file_with(surveys={"Heat": {"answers": [], "imports": {}}}), "an unknown section field": file_with(surveys={"heat": {"answers": [], "x": 1}}),
            "answers is not a list": file_with(surveys={"heat": {"answers": {}, "imports": {}}}),
            "a bad answer id": with_answer(id="!!"), "an answer id that is not text": with_answer(id=5), "a question id with capitals": with_answer(q="Comfort"),
            "a time that is text": with_answer(t_ms="5"), "a time over the bound": with_answer(t_ms=1e11), "a value that is an object": with_answer(v={"a": 1}),
            "a value that is a list of numbers": with_answer(v=[1, 2]), "a text over 2000 characters": with_answer(v="x" * 2001), "a control character": with_answer(v="a\x01b"),
            "a time that is a whole number too large for a float": with_answer(t_ms=10 ** 400), "a file time too large for a float": with_answer(src="import", batch="i0123abc", t_file_ms=10 ** 400),
            "a value too large for a float": with_answer(v=10 ** 400), "a negative time too large for a float": with_answer(t_ms=-(10 ** 400)),
            "a text with a lone surrogate": with_answer(v="\ud800"), "a list with a lone surrogate": with_answer(v=["ok", "\udfff"]),
            "a lone surrogate in the description of an import": file_with(surveys={"heat": {"answers": [], "imports": {"i0123abc": {"time_zone": "\ud800"}}}}),
            "a revision too large for a float": file_with(revision=10 ** 400),
            "a number over a billion": with_answer(v=2_000_000_000), "skipped with a value": with_answer(skipped=True), "skipped that is text": with_answer(skipped="yes"),
            "no source": file_with(surveys={"heat": {"answers": [{k: v for k, v in good_answer.items() if k != "src"}], "imports": {}}}),
            "an unknown source": with_answer(src="robot"), "an import without a batch": with_answer(src="import"),
            "a viewer answer with a batch": with_answer(batch="i0123abc"), "an unknown answer field": with_answer(colour=1),
            "an import with a bad batch": with_answer(src="import", batch="batch1", t_file_ms=None),
            "two answers with one id": file_with(surveys={"heat": {"answers": [good_answer, dict(good_answer)], "imports": {}}}),
            "imports that is a list": file_with(surveys={"heat": {"answers": [], "imports": []}}),
            "a bad import description": file_with(surveys={"heat": {"answers": [], "imports": {"i0123abc": {"offset_min": "5"}}}}),
            "an import batch id that is wrong": file_with(surveys={"heat": {"answers": [], "imports": {"nope": {}}}}),
            "21 questionnaires": file_with(surveys={f"s{i:02d}": {"answers": [dict(good_answer, id=f"a{i:07d}")], "imports": {}} for i in range(21)}),
            "3001 answers": file_with(surveys={"heat": {"answers": [dict(good_answer, id=f"{i:08x}") for i in range(3001)], "imports": {}}}),
            "deeply nested": b"[" * 100_000,
            "a good document padded beyond any size": file_with() + b" " * survey_store.MAX_FILE_BYTES,
        }
        control = Path(self.tmp.name) / "control"                                    # the same file without a defect is read, not set aside
        control.mkdir()
        (control / f"survey_answers_{KEY}.json").write_bytes(file_with())
        good = AnswerStore(control, KEY)
        self.assertEqual((good.revision, good.document()["surveys"]["heat"]["answers"][0]["v"], good.load_note), (1, 1, None))
        self.assertEqual(tree(control), [f"survey_answers_{KEY}.json"])
        for number, (name, content) in enumerate(cases.items()):
            with self.subTest(name):
                folder = Path(self.tmp.name) / f"damaged {number}"
                folder.mkdir()
                path = folder / f"survey_answers_{KEY}.json"
                path.write_bytes(content)
                store = AnswerStore(folder, KEY)
                self.assertEqual(store.document(), {"version": 1, "revision": 0, "surveys": {}})
                self.assertIn(".bad", store.load_note)
                self.assertIn("starts empty", store.load_note)
                self.assertEqual(store.load_note.count(". "), 1)                       # two sentences: what happened, and where the file is
                self.assertNotIn(str(folder), store.load_note)
                self.assertEqual(tree(folder), [f"survey_answers_{KEY}.json.bad"])
                self.assertEqual((folder / f"survey_answers_{KEY}.json.bad").read_bytes(), content)      # kept byte for byte, never dropped
                self.assertEqual(put(store, [comfort(2)]), 1)                         # the next save starts a new file
                self.assertEqual(tree(folder), [f"survey_answers_{KEY}.json", f"survey_answers_{KEY}.json.bad"])

    def test_a_second_damaged_file_gets_its_own_bad_name(self):
        put(self.store, [comfort(1)])
        self.path.write_bytes(b"junk 1")
        self.store.document()
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json.bad"])
        self.assertIn("answers from before are kept", self.store.load_note)                  # the store still holds the work, so the note says so
        put(self.store, [comfort(2)], revision=None)
        self.assertEqual(self.store.document()["surveys"]["heat"]["answers"][0]["v"], 1)       # the first answer survived in memory and was written out again
        self.path.write_bytes(b"junk 2")
        self.store.document()
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json.bad", f"survey_answers_{KEY}.json.bad2"])
        self.assertEqual((self.notes / f"survey_answers_{KEY}.json.bad2").read_bytes(), b"junk 2")

    def test_a_file_that_vanishes_leaves_the_work_in_memory_and_the_next_save_writes_it_again(self):
        put(self.store, [comfort(1)])
        self.path.unlink()
        self.assertEqual(self.store.document()["surveys"]["heat"]["answers"][0]["v"], 1)
        put(self.store, [comfort(2)])
        self.assertEqual([a["v"] for a in AnswerStore(self.notes, KEY).document()["surveys"]["heat"]["answers"]], [1, 2])

    def test_a_hand_edited_file_with_a_bom_and_indentation_is_read(self):
        put(self.store, [comfort(1)])
        text = json.dumps(self.disk(), indent=2)
        self.path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        again = AnswerStore(self.notes, KEY)
        self.assertEqual((again.revision, again.load_note), (1, None))
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])

    # ---- orphans
    def test_answers_of_a_question_that_is_gone_or_changed_stay_in_the_file_untouched_by_other_saves(self):
        put(self.store, [comfort(2, 1000.0), {"q": "shade", "t_ms": None, "v": "some"}])
        newer = survey.parse_definition(TOML.replace('id = "comfort"', 'id = "heat_now"').replace('choices = ["none", "some", "much"]', 'choices = ["none", "much"]'))["definition"]
        self.assertEqual(survey.answer_status(newer, self.store.document()["surveys"]["heat"]["answers"][0]), "not_in_questionnaire")
        self.store.apply("heat", newer, expected_revision=1, set_items=[{"q": "heat_now", "t_ms": 3.0, "v": 1}], duration_ms=DURATION)
        answers = self.store.document()["surveys"]["heat"]["answers"]
        self.assertEqual([(a["q"], a["v"]) for a in answers], [("comfort", 2), ("shade", "some"), ("heat_now", 1)])        # all three kept
        self.assertEqual([survey.answer_status(newer, a) for a in answers], ["not_in_questionnaire", "no_longer_fits", "ok"])
        self.assertEqual(without_ids(AnswerStore(self.notes, KEY).document())[:2], without_ids(self.store.document())[:2])        # and read back after a restart

    def test_reading_the_file_never_looks_at_a_questionnaire(self):
        # an answers file for questionnaires and questions that exist nowhere is read, not set aside
        doc = {"version": 1, "revision": 4, "surveys": {"gone": {"answers": [{"id": "abcd1234", "q": "whatever", "t_ms": None, "v": ["x"], "src": "viewer"}], "imports": {}}}}
        self.notes.mkdir()
        self.path.write_text(json.dumps(doc), encoding="utf-8")
        store = AnswerStore(self.notes, KEY)
        self.assertEqual((store.revision, store.load_note), (4, None))
        self.assertEqual(store.document()["surveys"]["gone"]["answers"][0]["q"], "whatever")

    # ---- limits
    def test_three_thousand_answers_in_all_and_not_one_more(self):
        other = survey.parse_definition(toml_with("cold"))["definition"]
        for i in range(0, 3000, 500):
            put(self.store, [comfort(0, float(i + j)) for j in range(500)], revision=None)
        self.assertEqual(len(self.store.document()["surveys"]["heat"]["answers"]), 3000)
        before = self.path.read_bytes()
        for sid, d, item in (("heat", DEF, comfort(1, 5.0)), ("cold", other, {"q": "q1", "t_ms": None, "v": True})):
            with self.subTest(sid):
                with self.assertRaises(Refused) as caught:
                    self.store.apply(sid, d, expected_revision=None, set_items=[item], duration_ms=DURATION)
                self.assertEqual(caught.exception.code, "too_many_answers")
        self.assertEqual(self.path.read_bytes(), before)
        ids = [a["id"] for a in self.store.document()["surveys"]["heat"]["answers"]][:10]
        self.assertGreater(self.store.apply("heat", DEF, expected_revision=None, remove_ids=ids, set_items=[comfort(1, 5.0)] * 10, duration_ms=DURATION), 6)       # swapping ten for ten is fine

    def test_twenty_questionnaires_with_answers_and_not_a_twenty_first(self):
        for i in range(20):
            sid = f"s{i:02d}"
            self.store.apply(sid, survey.parse_definition(toml_with(sid))["definition"], expected_revision=None, set_items=[{"q": "q1", "t_ms": None, "v": True}])
        self.assertEqual(len(self.store.document()["surveys"]), 20)
        with self.assertRaises(Refused) as caught:
            self.store.apply("s20", survey.parse_definition(toml_with("s20"))["definition"], expected_revision=None, set_items=[{"q": "q1", "t_ms": None, "v": True}])
        self.assertEqual(caught.exception.code, "too_many_surveys")
        self.assertEqual(len(AnswerStore(self.notes, KEY).document()["surveys"]), 20)

    def test_a_file_over_four_megabytes_is_never_written_so_that_it_is_never_set_aside(self):
        long_text = "x" * 2000
        d2 = survey.parse_definition('id = "heat"\n[[question]]\nid = "free"\ntext = "Say."\ntype = "text"\nwhen = "at"\nmax_chars = 2000\n')["definition"]
        written = 0
        refused = None
        for n in range(0, 3000, 100):
            try:
                self.store.apply("heat", d2, expected_revision=None, set_items=[{"q": "free", "t_ms": float(n + j), "v": long_text} for j in range(100)], duration_ms=DURATION)
                written += 100
            except Refused as e:
                refused = e
                break
        self.assertIsNotNone(refused)
        self.assertEqual(refused.code, "too_large")
        self.assertLessEqual(self.path.stat().st_size, survey_store.MAX_FILE_BYTES)
        self.assertGreater(self.path.stat().st_size, survey_store.MAX_FILE_BYTES - 250_000)        # the last good save was close to the limit
        self.assertEqual(AnswerStore(self.notes, KEY).revision, self.store.revision)               # and it reads fine (nothing was set aside)
        self.assertGreater(written, 1000)                                                           # about 4 MB of 2000-character answers: some hundreds fit
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])

    # ---- imports
    def import_record(self, q="comfort", t=1000.0, v=1, batch="i0123abc", t_file=900.0, **more):
        return {"q": q, "t_ms": t, "v": v, "src": "import", "batch": batch, "t_file_ms": t_file, **more}

    INFO = {"offset_min": 5, "time_format": "auto", "time_zone": "Europe/Vienna", "encoding": "utf-8", "rows": 2}

    def test_imported_answers_carry_their_batch_and_the_time_in_the_file_and_the_batch_is_remembered(self):
        rev = self.store.apply("heat", DEF, expected_revision=0, set_items=[self.import_record(), self.import_record(t=2000.5, v=-2, t_file=1900.25),
                                                                            self.import_record(q="shade", t=None, v="much", t_file=None)],
                               duration_ms=DURATION, imports={"i0123abc": self.INFO}, from_import=True)
        self.assertEqual(rev, 1)
        doc = self.store.document()
        self.assertEqual(without_ids(doc), [
            {"q": "comfort", "t_ms": 1000.0, "v": 1, "src": "import", "batch": "i0123abc", "t_file_ms": 900.0},
            {"q": "comfort", "t_ms": 2000.0, "v": -2, "src": "import", "batch": "i0123abc", "t_file_ms": 1900.25},            # the time is cut to a whole millisecond, the file time is not
            {"q": "shade", "t_ms": None, "v": "much", "src": "import", "batch": "i0123abc", "t_file_ms": None}])
        self.assertEqual(doc["surveys"]["heat"]["imports"], {"i0123abc": self.INFO})
        self.assertEqual(AnswerStore(self.notes, KEY).document(), doc)
        self.assertNotIn("participant", self.path.read_text(encoding="utf-8"))

    def test_fifty_imports_fit_a_fifty_first_is_refused_and_everything_written_reads_back(self):
        """The reader sets a file aside as damaged when a questionnaire holds more than 50 imports; the writer must therefore never produce one. (The check was missing: 52
        imports were saved, and the next start showed an empty list with the file set aside as .bad.)"""
        limit = survey_store.MAX_IMPORTS
        self.assertEqual(limit, 50)
        for n in range(50):
            self.store.apply("heat", DEF, expected_revision=None, set_items=[self.import_record(t=1000.0 + n, batch=f"i{n:07x}")], duration_ms=DURATION,
                             imports={f"i{n:07x}": self.INFO}, from_import=True)
        before = self.path.read_bytes()
        with self.assertRaises(Refused) as caught:
            self.store.apply("heat", DEF, expected_revision=None, set_items=[self.import_record(t=5000.0, batch="i00000ff")], duration_ms=DURATION,
                             imports={"i00000ff": self.INFO}, from_import=True)
        self.assertEqual(caught.exception.code, "too_many_imports")
        self.assertIn("50", str(caught.exception))
        contract.assert_ok(contract.check_banned_words([str(caught.exception)], where="store sentence") + contract.check_hedged([str(caught.exception)], where="store sentence"))
        self.assertEqual(self.path.read_bytes(), before)                                # nothing was written
        again = AnswerStore(self.notes, KEY)
        doc = again.document()
        self.assertEqual((doc["revision"], len(doc["surveys"]["heat"]["answers"]), len(doc["surveys"]["heat"]["imports"]), again.load_note), (50, 50, 50, None))
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])                # no .bad
        # replacing one of the fifty (its answers go, a new import comes) stays at fifty and is allowed
        first = [a["id"] for a in doc["surveys"]["heat"]["answers"] if a["batch"] == "i0000000"]
        self.store.apply("heat", DEF, expected_revision=None, remove_ids=first, set_items=[self.import_record(t=5000.0, batch="i00000ff")], duration_ms=DURATION,
                         imports={"i00000ff": self.INFO}, from_import=True)
        fresh = AnswerStore(self.notes, KEY).document()
        self.assertEqual((len(fresh["surveys"]["heat"]["imports"]), "i0000000" in fresh["surveys"]["heat"]["imports"], self.store.load_note), (50, False, None))
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])

    def test_replacing_a_batch_removes_the_old_answers_and_the_old_description_in_one_write(self):
        self.store.apply("heat", DEF, expected_revision=0, set_items=[self.import_record(), self.import_record(t=2000.0, v=2)], duration_ms=DURATION,
                         imports={"i0123abc": self.INFO}, from_import=True)
        ids = [a["id"] for a in self.store.document()["surveys"]["heat"]["answers"]]
        info2 = {**self.INFO, "offset_min": 60}
        rev = self.store.apply("heat", DEF, expected_revision=1, remove_ids=ids, set_items=[self.import_record(t=61000.0 - 1000.0, v=1, batch="i0123abd")], duration_ms=DURATION,
                               imports={"i0123abd": info2}, from_import=True)
        self.assertEqual(rev, 2)
        sec = self.store.document()["surveys"]["heat"]
        self.assertEqual([(a["batch"], a["v"]) for a in sec["answers"]], [("i0123abd", 1)])
        self.assertEqual(sec["imports"], {"i0123abd": info2})                              # the description of the replaced import is gone with its answers
        self.assertTrue(set(ids).isdisjoint({a["id"] for a in sec["answers"]}))

    def test_editing_an_imported_answer_makes_it_the_viewers_own_and_the_batch_is_dropped_from_it(self):
        self.store.apply("heat", DEF, expected_revision=0, set_items=[self.import_record(), self.import_record(t=2000.0, v=2)], duration_ms=DURATION,
                         imports={"i0123abc": self.INFO}, from_import=True)
        first = self.store.document()["surveys"]["heat"]["answers"][0]["id"]
        put(self.store, [{"id": first, "q": "comfort", "t_ms": 1000.0, "v": 3}])
        answers = self.store.document()["surveys"]["heat"]["answers"]
        self.assertEqual(without_ids(self.store.document()), [{"q": "comfort", "t_ms": 1000.0, "v": 3, "src": "viewer"},
                                                              {"q": "comfort", "t_ms": 2000.0, "v": 2, "src": "import", "batch": "i0123abc", "t_file_ms": 900.0}])
        self.assertEqual(answers[0]["id"], first)

    def test_an_import_cannot_put_a_second_answer_on_a_question_asked_once(self):
        put(self.store, [{"q": "shade", "t_ms": None, "v": "none"}])
        before = self.path.read_bytes()
        with self.assertRaises(Refused) as caught:
            self.store.apply("heat", DEF, expected_revision=1, set_items=[self.import_record(q="shade", t=None, v="much", t_file=None)], duration_ms=DURATION,
                             imports={"i0123abc": self.INFO}, from_import=True)
        self.assertEqual(caught.exception.code, "after_exists")
        self.assertEqual(self.path.read_bytes(), before)

    def test_an_import_is_checked_like_a_viewer_answer_and_its_keys_are_checked_too(self):
        for rec, code in ((self.import_record(v=9), "out_of_range"), (self.import_record(t=DURATION + 1), "bad_time"), (self.import_record(batch="nope"), "bad_request"),
                          (self.import_record(src="viewer"), "bad_request"), (self.import_record(t_file=float("nan")), "bad_request"), ({"q": "comfort", "t_ms": 1.0, "v": 1}, "bad_request"),
                          (self.import_record(id="abcd1234"), "bad_request")):
            with self.subTest(code=code, rec=rec):
                with self.assertRaises(Refused) as caught:
                    self.store.apply("heat", DEF, expected_revision=None, set_items=[rec], duration_ms=DURATION, imports={"i0123abc": self.INFO}, from_import=True)
                self.assertEqual(caught.exception.code, code)
        with self.assertRaises(Refused):
            self.store.apply("heat", DEF, expected_revision=None, set_items=[self.import_record()], duration_ms=DURATION, imports={"i0123abc": {"offset_min": "5"}}, from_import=True)
        with self.assertRaises(Refused):
            self.store.apply("heat", DEF, expected_revision=None, set_items=[self.import_record()], duration_ms=DURATION, imports={"nope": self.INFO}, from_import=True)
        self.assertEqual(self.listing(), [])

    def test_an_import_is_written_against_the_revision_it_was_worked_out_from(self):
        put(self.store, [comfort(1)])
        snapshot = self.store.document()["revision"]
        put(AnswerStore(self.notes, KEY), [comfort(2)], revision=None)                  # somebody saves between the preview and the commit
        with self.assertRaises(annotations.Conflict):
            self.store.apply("heat", DEF, expected_revision=snapshot, set_items=[self.import_record()], duration_ms=DURATION, imports={"i0123abc": self.INFO}, from_import=True)
        self.assertEqual(len(self.store.document()["surveys"]["heat"]["answers"]), 2)    # nothing of the import was written

    # ---- housekeeping and sharing
    def test_a_write_that_never_finished_is_ignored_and_cleaned_up_when_old_enough(self):
        put(self.store, [comfort(1)])
        stale = self.notes / f"survey_answers_{KEY}.json.abc123.tmp"
        fresh = self.notes / f"survey_answers_{KEY}.json.def456.tmp"
        stale.write_bytes(b'{"version":1,"revision":9,"sur')
        fresh.write_bytes(b'{"version":1,"revi')
        old = time.time() - 3600
        os.utime(stale, (old, old))
        again = AnswerStore(self.notes, KEY)
        self.assertEqual((again.revision, again.load_note), (1, None))                  # the partial file is not read
        put(again, [comfort(2)], revision=1)
        self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json", fresh.name])     # the old leftover is gone, the young one is left alone

    def test_an_interrupted_write_leaves_the_old_file_the_old_state_and_no_path_in_the_message(self):
        put(self.store, [comfort(1)])
        before = self.path.read_bytes()
        secret = r"C:\secret\place\of\the\disk"
        for what in ("the swap fails", "the data cannot be written"):
            with self.subTest(what):
                patch = (mock.patch.object(annotations, "_replace", side_effect=OSError(secret)) if what == "the swap fails"
                         else mock.patch.object(annotations.os, "fsync", side_effect=OSError(secret)))
                with patch, self.assertRaises(survey_store.StoreError) as caught:
                    put(self.store, [comfort(2)], revision=1)
                message = str(caught.exception)
                self.assertNotIn("secret", message)
                self.assertNotIn(SECRET, message)
                self.assertTrue(message.endswith("."))
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(self.listing(), [f"survey_answers_{KEY}.json"])
                self.assertEqual((self.store.revision, len(self.store.document()["surveys"]["heat"]["answers"])), (1, 1))
        self.assertEqual(put(self.store, [comfort(2)], revision=1), 2)

    def test_two_entries_of_one_export_share_one_store(self):
        a = survey_store.shared_store(self.notes, KEY)
        b = survey_store.shared_store(str(self.notes).upper() if os.name == "nt" else self.notes, KEY)
        self.assertIs(a, b)
        self.assertIsNot(a, survey_store.shared_store(self.notes, KEY2))

    def test_a_key_must_be_16_lowercase_hex_characters(self):
        for bad in ("", "abc", "0123456789ABCDEF", "0123456789abcdeg", "0123456789abcdef0", None, 5):
            with self.assertRaises(ValueError):
                AnswerStore(self.notes, bad)

    def test_the_notes_folder_must_not_be_inside_the_program_folder_and_the_message_has_no_path(self):
        with self.assertRaises(survey_store.StoreError) as caught:
            AnswerStore(ROOT / "gazewake" / "notes", KEY)
        self.assertNotIn(str(ROOT), str(caught.exception))

    def test_no_message_of_the_answers_store_holds_a_path_a_key_or_the_text_of_an_answer(self):
        sentinel = "Zq9Name-Sentinel"
        messages = []
        for item in ({"q": "note", "t_ms": None, "v": sentinel + "\x00"}, {"q": "temp", "t_ms": 1.0, "v": sentinel}, {"q": "shade", "t_ms": None, "v": sentinel},
                     {"q": sentinel, "t_ms": None, "v": 1}, {"q": "tags", "t_ms": None, "v": [sentinel, sentinel]}, {sentinel: 1}):
            try:
                put(self.store, [item])
            except Refused as e:
                messages.append(str(e))
        self.assertEqual(len(messages), 6)
        for m in messages:
            self.assertNotIn(sentinel, m)
            self.assertNotIn(SECRET, m)
            self.assertNotIn(KEY, m)
        contract.assert_ok(contract.check_wording(messages, where="answers store"))

    def test_every_other_sentence_of_the_answers_store_passes_the_wording_lint(self):
        texts = []
        for call in (lambda: self.store.apply("heat", DEF, expected_revision="x"), lambda: self.store.apply("Heat", DEF, expected_revision=None),
                     lambda: self.store.apply("heat", None, expected_revision=None, set_items=[comfort(1)]),
                     lambda: put(self.store, [comfort(1)] * 501), lambda: self.store.apply("heat", DEF, expected_revision=None, remove_ids=["ffffffff"]),
                     lambda: self.store.clear_all("x")):
            try:
                call()
            except Refused as e:
                texts.append(str(e))
        self.assertEqual(len(texts), 6)
        put(self.store, [comfort(1)])
        self.path.write_bytes(b"junk")
        self.store.document()
        texts.append(self.store.load_note)
        contract.assert_ok(contract.check_wording(texts, where="answers store"))
        for t in texts:
            self.assertTrue(t.endswith("."), t)


if __name__ == "__main__":
    unittest.main()
