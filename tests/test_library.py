"""Tests of the library (gazewake/library.py): finding eye-tracker exports in a folder tree, labels, the database, safety at the folder's edge.
Synthetic folder trees and zips only.   Run:  python -I -B -X utf8 tests/test_library.py"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gazewake import library  # noqa: E402

STORED, DEFLATED = zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED
GOOD = ("info.json", "gaze.csv", "world_timestamps.csv", "scene.mp4")


def make_zip(path, names=GOOD, *, video=STORED, folder="", extra=()):
    """A zip with the given member names (made-up content). The video member is stored unless `video` says otherwise."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for n in tuple(names) + tuple(extra):
            zf.writestr(folder + n, b"made-up " + n.encode(), compress_type=video if n.lower().endswith(".mp4") else DEFLATED)


class CheckExportZip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def problem(self, names=GOOD, **kw):
        make_zip(self.d / "x.zip", names, **kw)
        return library.check_export_zip(self.d / "x.zip")

    def test_a_good_export_passes_whatever_the_folder_inside_the_zip(self):
        self.assertIsNone(self.problem())
        self.assertIsNone(self.problem(folder="2027-07-20_14-00-00-abcd1234/"))
        self.assertIsNone(self.problem(("INFO.JSON", "Gaze.csv", "World_Timestamps.csv", "Scene.MP4"), extra=("sections.csv", "fixations.csv")))

    def test_each_missing_member_is_named(self):
        for gone in ("info.json", "gaze.csv", "world_timestamps.csv"):
            with self.subTest(gone):
                self.assertIn(gone, self.problem([n for n in GOOD if n != gone]))

    def test_the_video_must_be_there_once_and_stored(self):
        self.assertIn("no scene video", self.problem(GOOD[:3]))
        self.assertIn("more than one video", self.problem(GOOD, extra=("other.mp4",)))
        self.assertIn("compressed", self.problem(video=DEFLATED))

    def test_macos_leftovers_are_ignored(self):
        self.assertIsNone(self.problem(GOOD, extra=("__MACOSX/._scene.mp4", "__MACOSX/._info.json")))

    def test_things_that_are_not_zips(self):
        p = self.d / "x.zip"
        p.write_bytes(b"")
        self.assertIn("not a readable zip", library.check_export_zip(p))
        p.write_bytes(b"PK\x03\x04 but then nonsense" * 10)
        self.assertIn("not a readable zip", library.check_export_zip(p))
        self.assertIn("could not be opened", library.check_export_zip(self.d / "missing.zip"))

    def test_a_password_protected_video_is_refused(self):
        make_zip(self.d / "x.zip")
        real = zipfile.ZipFile

        class Locked(real):
            def infolist(self):
                infos = super().infolist()
                for i in infos:
                    if i.filename.endswith(".mp4"):
                        i.flag_bits |= 0x1
                return infos
        with mock.patch.object(library.zipfile, "ZipFile", Locked):
            self.assertIn("password", library.check_export_zip(self.d / "x.zip"))


class Labels(unittest.TestCase):
    def test_the_urban_heat_layout(self):
        label = library.label_for(Path("D:/SampleWalks/270720/P01/eyetracker/whatever.zip"))
        self.assertEqual(label, "P01 - 20 Jul 2027")
        self.assertEqual(library.label_for(Path("D:/x/261231/P12/EyeTracker/a.zip")), "P12 - 31 Dec 2026")
        self.assertEqual(library.label_for(Path("D:/x/260102/p3/eyetracker/a.zip")), "p3 - 2 Jan 2026")

    def test_otherwise_the_name_of_the_zips_folder(self):
        self.assertEqual(library.label_for(Path("D:/Walks/Morning route/a.zip")), "Morning route")
        self.assertEqual(library.label_for(Path("D:/Spazierg\u00e4nge/\u00dcbung 1/a.zip")), "\u00dcbung 1")
        for odd in ("261345/P01/eyetracker/a.zip", "270720/Participant/eyetracker/a.zip", "26081/P01/eyetracker/a.zip", "270720/P01/other/a.zip"):
            with self.subTest(odd):
                self.assertEqual(library.label_for(Path("D:/x") / odd), Path(odd).parent.name)       # impossible date, wrong shape: plain folder name

    def test_a_folder_name_that_looks_like_an_id_is_not_used(self):
        for name in (str(uuid.uuid4()), uuid.uuid4().hex, "2027-07-20_14-00-00-" + uuid.uuid4().hex[:8] + "abcd"):
            with self.subTest(name):
                self.assertEqual(library.label_for(Path("D:/x") / name / "a.zip"), "Recording")
        self.assertEqual(library.label_for(Path("D:/a.zip")), "Recording")                           # directly in the drive root
        self.assertEqual(library.label_for(Path("D:/x/20270720/a.zip")), "20270720")                  # a plain date is not an id
        self.assertEqual(library.label_for(Path("D:/x/Walk 2027-07-20/a.zip")), "Walk 2027-07-20")

    def test_the_zip_file_name_is_never_used(self):
        secret = uuid.uuid4().hex[:8]
        for p in (f"D:/x/{secret}_2026.zip", f"D:/x/270720/P01/eyetracker/{secret}.zip"):
            self.assertNotIn(secret, library.label_for(Path(p)))


class Scan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Data Root"
        self.root.mkdir()
        self.addCleanup(self.tmp.cleanup)

    def zip_at(self, rel, **kw):
        make_zip(self.root / rel, **kw)
        return self.root / rel

    def under_root(self, entries):
        return all(os.path.commonpath([e.zip_path, str(self.root)]) == str(self.root) for e in entries)

    def test_the_urban_heat_layout_end_to_end(self):
        self.zip_at("SampleWalks/270720/P01/eyetracker/a.zip")
        self.zip_at("SampleWalks/270720/P02/eyetracker/b.zip")
        self.zip_at("SampleWalks/270721/P01/eyetracker/c.zip")
        self.zip_at("SampleWalks/270720/P01/phone/track.gpx.zip", names=("track.gpx",))              # a zip that is not an eye-tracker export
        found = library.scan(self.root)
        self.assertEqual([e.label for e in found], ["P01 - 20 Jul 2027", "P01 - 21 Jul 2027", "P02 - 20 Jul 2027"])
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{16}", e.rid) for e in found))
        self.assertEqual(len({e.rid for e in found}), 3)
        self.assertTrue(self.under_root(found))
        self.assertEqual(len(found.skipped), 1)
        self.assertIn("not an eye-tracker export", found.skipped[0])
        self.assertTrue(all(str(self.root) not in s for s in found.skipped))                           # notes show paths relative to the folder
        self.assertIsNone(found.db_path)

    def test_spaces_umlauts_and_odd_characters_in_folder_names(self):
        self.zip_at("Wanderung M\u00fcnchen/\u00dcbung 1 (neu)/a & b.zip")
        self.zip_at("100% sure/x^y!z/c.zip")
        found = library.scan(self.root)
        self.assertEqual(sorted(e.label for e in found), ["x^y!z", "\u00dcbung 1 (neu)"])
        for e in found:
            self.assertTrue(Path(e.zip_path).is_file())

    def test_depth_limit(self):
        for depth in (1, 6, 7):
            self.zip_at("/".join(["d"] * depth + [f"z{depth}.zip"]))
        self.assertEqual(len(library.scan(self.root)), 2)                                                 # six levels are searched, the seventh is not
        self.assertEqual(len(library.scan(self.root, max_depth=1)), 1)
        self.assertEqual(len(library.scan(self.root, max_depth=0)), 0)
        self.zip_at("top.zip")
        self.assertEqual(len(library.scan(self.root, max_depth=0)), 1)

    def test_a_deep_path_is_found_and_a_path_beyond_the_windows_limit_does_not_crash(self):
        deep = "/".join(["a_folder_with_a_long_name_" + str(i) for i in range(5)])
        self.zip_at(deep + "/x.zip")
        self.assertEqual(len(library.scan(self.root)), 1)
        beyond = "/".join(["b" * 60 for _ in range(5)])
        try:
            self.zip_at(beyond + "/y.zip")
        except OSError:
            self.skipTest("this PC does not allow paths beyond 260 characters")
        found = library.scan(self.root)                                                                    # found, or left out with a note - but no exception
        self.assertGreaterEqual(len(found) + len(found.skipped), 1)

    def test_damaged_and_foreign_zips_are_skipped_with_a_note_not_an_error(self):
        self.zip_at("ok/a.zip")
        (self.root / "bad").mkdir()
        (self.root / "bad" / "zero.zip").write_bytes(b"")
        (self.root / "bad" / "text.zip").write_text("not a zip")
        self.zip_at("bad/compressed.zip", video=DEFLATED)
        (self.root / "bad" / "notes.txt").write_text("ignored: not a zip")
        found = library.scan(self.root)
        self.assertEqual([e.label for e in found], ["ok"])
        self.assertEqual(len(found.skipped), 3)

    def test_two_recordings_with_the_same_label_are_told_apart(self):
        self.zip_at("walk/a.zip")
        self.zip_at("walk/b.zip")
        self.zip_at("walk/c.zip")
        self.assertEqual([e.label for e in library.scan(self.root)], ["walk", "walk (2)", "walk (3)"])

    def test_the_order_does_not_depend_on_the_disk(self):
        for n in ("beta", "Alpha", "gamma"):
            self.zip_at(f"{n}/a.zip")
        self.assertEqual([e.label for e in library.scan(self.root)], ["Alpha", "beta", "gamma"])

    def test_the_database_is_found_next_to_the_data_folder_or_inside_it(self):
        self.zip_at("a/a.zip")
        self.assertIsNone(library.scan(self.root).db_path)
        inside = self.root / "database" / "build" / library.DB_NAME
        inside.parent.mkdir(parents=True)
        inside.write_bytes(b"made-up")
        self.assertEqual(Path(library.scan(self.root).db_path), inside)
        sibling = self.root.parent / "database" / "build" / library.DB_NAME
        sibling.parent.mkdir(parents=True)
        sibling.write_bytes(b"made-up")
        found = library.scan(self.root)
        self.assertEqual(Path(found.db_path), sibling)                                                     # the sibling wins over the inside
        self.assertTrue(all(e.db_path == found.db_path for e in found))
        explicit = self.root / "my.sqlite"
        explicit.write_bytes(b"made-up")
        self.assertEqual(Path(library.scan(self.root, db_path=explicit).db_path), explicit)               # --db wins over both
        self.assertEqual(Path(library.scan(self.root / "." / "a" / "..").db_path), sibling)               # a root written with dots still finds its sibling

    def test_a_missing_explicit_database_is_a_plain_error(self):
        self.zip_at("a/a.zip")
        with self.assertRaises(library.LibraryError) as cm:
            library.scan(self.root, db_path=self.root / "nope.sqlite")
        self.assertIn("database file was not found", str(cm.exception))

    def test_an_unusable_root_gives_a_plain_message(self):
        with self.assertRaises(library.LibraryError) as cm:
            library.scan(self.root / "not there")
        self.assertIn("not found", str(cm.exception))
        f = self.root / "file.txt"
        f.write_text("x")
        with self.assertRaises(library.LibraryError) as cm:
            library.scan(f)
        self.assertIn("a file, not a folder", str(cm.exception))
        with mock.patch("os.scandir", side_effect=PermissionError("denied")), self.assertRaises(library.LibraryError) as cm:
            library.scan(self.root)
        self.assertIn("not allowed to read", str(cm.exception))
        with mock.patch("os.scandir", side_effect=OSError("odd")), self.assertRaises(library.LibraryError) as cm:
            library.scan(self.root)
        self.assertIn("cannot be read", str(cm.exception))

    def test_an_unreadable_subfolder_is_skipped_and_the_rest_is_still_found(self):
        self.zip_at("good/a.zip")
        (self.root / "locked").mkdir()
        real = os.scandir

        def scandir(p):
            if os.path.basename(os.fspath(p)) == "locked":
                raise PermissionError("denied")
            return real(p)
        with mock.patch("os.scandir", scandir):
            found = library.scan(self.root)
        self.assertEqual([e.label for e in found], ["good"])
        self.assertTrue(any("no permission" in s for s in found.skipped))

    def make_junction(self, link, target):
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if r.returncode != 0:
            self.skipTest("a junction could not be created here")

    def test_a_junction_that_leaves_the_folder_is_not_followed(self):
        outside = Path(self.tmp.name) / "outside"
        make_zip(outside / "secret" / "a.zip")
        self.zip_at("inside/b.zip")
        self.make_junction(self.root / "link", outside)
        found = library.scan(self.root)
        self.assertEqual([e.label for e in found], ["inside"])
        self.assertTrue(self.under_root(found))
        self.assertTrue(any("not followed" in s for s in found.skipped))
        self.assertEqual([e.label for e in library.scan(outside)], ["secret"])                          # scanning the other folder directly is fine

    def test_a_junction_loop_inside_the_folder_ends(self):
        self.zip_at("a/b.zip")
        self.make_junction(self.root / "a" / "loop", self.root)
        found = library.scan(self.root)
        self.assertEqual(len(found), 1)

    def test_a_link_to_a_zip_outside_is_not_offered(self):
        outside = Path(self.tmp.name) / "elsewhere.zip"
        make_zip(outside)
        try:
            os.symlink(outside, self.root / "linked.zip")
        except OSError:
            self.skipTest("a symbolic link could not be created here (Windows needs developer mode for that)")
        found = library.scan(self.root)
        self.assertEqual(len(found), 0)
        self.assertTrue(any("not followed" in s for s in found.skipped))

    def test_many_zips_are_looked_into_quickly(self):
        for i in range(150):
            self.zip_at(f"p{i % 10}/w{i}/a.zip")
        import time
        t = time.time()
        found = library.scan(self.root)
        self.assertEqual(len(found), 150)
        self.assertLess(time.time() - t, 20)


class Entries(unittest.TestCase):
    def test_make_entry_gives_a_fresh_random_id_and_an_absolute_path(self):
        a, b = library.make_entry("some/where.zip"), library.make_entry("some/where.zip")
        self.assertNotEqual(a.rid, b.rid)
        self.assertTrue(os.path.isabs(a.zip_path))
        self.assertEqual((a.label, a.db_path), ("some", None))
        self.assertEqual(library.make_entry("a.zip", label="Mine", db_path="db").label, "Mine")
        with self.assertRaises(Exception):
            a.rid = "changed"                                                                               # entries are frozen

    def test_find_db_without_a_root(self):
        self.assertIsNone(library.find_db(None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
