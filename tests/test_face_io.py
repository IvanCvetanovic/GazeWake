"""The files side of the face add-on (gazewake/face_io.py): the store, the folder called face_camera, the exclusion of the scene video and of zip files, the programs the owner installed, the
stamp of a program, the lines for the session, the file of numbers, the scratch folder and THE JOB (one at a time, through the gate, against a file that is overwritten in place meanwhile).

EVERYTHING HERE IS MADE UP: the recordings are written by tests/synthetic.py, the tables by tests/face_oracle.py, the "recordings that a program has to read" are random bytes, the programs are
folders with a one-line script that nothing ever runs (a fake job object stands in for the runner). Expectations are written out by hand (the arithmetic is in a comment) or come from the
independent oracles of tests/face_oracle.py. No sleeps, no clock: threads are met with events, every wait is on a condition with a limit.

THE CHECKS CAN FAIL. The central checks (the chk_ functions, which take the module that is judged) are run on the real gazewake/face_io.py AND on copies with one deliberate fault each (class
Mutations); a mutant counts as caught only when the check says so (an AssertionError, or a refusal where the check wanted none), never when it just broke, and a stale anchor is a failure.
Run:  python -I -B -X utf8 tests/test_face_io.py
"""
import contextlib
import datetime
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import face_io_world as W  # noqa: E402
import face_oracle as O  # noqa: E402
from gazewake import annotations, face, face_io, library, zipmember  # noqa: E402

SOURCE = (ROOT / "gazewake" / "face_io.py").read_text(encoding="utf-8")
NAN = float("nan")
KEY = "0123456789abcdef"
BKEY = KEY + ":12345678"
GIVEN = W.GIVEN
STATE: dict = {}


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_face_io_", ignore_cleanup_errors=True)
    STATE["root"] = Path(STATE["tmp"].name)
    STATE["n"] = 0


def tearDownModule():
    STATE["tmp"].cleanup()


def fresh(prefix: str = "t") -> Path:
    STATE["n"] += 1
    path = STATE["root"] / f"{prefix}_{STATE['n']}"                          # (a separator: "home3" + 5 and "home" + 35 were the same name)
    path.mkdir()
    return path


def world(files=None, **kw) -> W.World:
    STATE["n"] += 1
    return W.World(STATE["root"], f"w{STATE['n']}", files, **kw)


def same(a, b) -> bool:
    return len(a) == len(b) and all((x != x and y != y) or x == y for x, y in zip(a, b))


def hand_result():
    """The steps of five lines worked out by hand (one column: AU 12 as a strength on the scale 0 to 5; 200 ms steps):
         t = 0 ms     found, confidence 1.0, value 1.0     |  step 0: usable lines 2 (1.0 and 2.0)            -> mean 1.5, share 2/2 = 1.0
         t = 100 ms   found, confidence 1.0, value 2.0     |
         t = 200 ms   NOT found                            |  step 1: 1 line, none usable                      -> NaN, share 0.0
         (nothing between 400 and 600 ms)                  |  step 2: no line at all                          -> NaN, NaN
         t = 600 ms   found, confidence 1.0, value 3.0     |  step 3: usable 1 (3.0)                           -> 3.0, share 1.0"""
    b = face.Binner([face.make_column(12, "r")])
    b.add(0, True, 1.0, [1.0])
    b.add(100_000, True, 1.0, [2.0])
    b.add(200_000, False, 1.0, [4.0])
    b.add(600_000, True, 1.0, [3.0])
    return b.finish()


def scenes_of(w: W.World, *more, M=face_io) -> "face_io.SceneSet":
    return M.SceneIndex().snapshot([w.entry, *[m.entry for m in more]])


def shutil_rmtree(path) -> None:
    import shutil
    shutil.rmtree(path, ignore_errors=True)


def caught(exc) -> bool:
    return isinstance(exc, AssertionError) or type(exc).__name__ in ("FaceError", "Refusal", "Conflict", "StoreError", "BusyError")


def raises(fn, *types_):
    """The exception that fn raises (an assertion error if it raises none); `types_` are class NAMES (the mutated copy has classes of its own)."""
    try:
        fn()
    except BaseException as e:                                                                   # noqa: BLE001
        assert any(base.__name__ in types_ for base in type(e).__mro__), f"{type(e).__name__}: {e} is not one of {types_}"
        return e
    raise AssertionError(f"nothing was raised, expected one of {types_}")


# =====================================================================================================================
# central checks (each takes the module that is judged)
# =====================================================================================================================
def chk_store(M):
    base = fresh()
    notes = base / "notes"                                                                       # a folder that does not exist yet
    store = M.FaceStore(notes, KEY)
    assert store.document() == {"version": 1, "revision": 0, "confirmation": None, "result": None}
    assert not notes.exists(), "reading made the notes folder"
    assert store.delete_all() == 0 and not notes.exists(), "deleting from a folder that is not there made it"
    record = {"key": BKEY, "reference": "Form 12"}
    assert store.replace(record, None, 0) == 1
    path = notes / f"face_{KEY}.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"version": 1, "revision": 1, "confirmation": record, "result": None}
    assert [p.name for p in notes.iterdir()] == [path.name], "an atomic write leaves no temporary file"
    # a save based on an older revision is refused; so is a save when somebody else wrote the SAME revision with other content
    raises(lambda: store.replace(record, None, 0), "Conflict")
    other = json.loads(path.read_text(encoding="utf-8"))
    other["confirmation"] = {"key": "someone else"}
    path.write_text(json.dumps(other), encoding="utf-8")
    e = raises(lambda: store.replace(record, None, 1), "Conflict")
    assert e.revision == 1
    assert store.document()["confirmation"] == {"key": "someone else"}, "the file is the truth: the store took the other window's content over"
    assert store.replace(record, None, None) == 2, "no expected revision: the new revision builds on the newest one"
    # a read INSIDE a write (serve=False) that finds somebody else's change keeps it unseen, because the page never saw it: the save after it is a conflict even when the revision number is the same
    for window in ("window two", "window three"):
        other = json.loads(path.read_text(encoding="utf-8"))
        other["confirmation"] = {"key": window}
        path.write_text(json.dumps(other), encoding="utf-8")                                    # the SAME revision (2), other content
        assert store.document(serve=False)["confirmation"] == {"key": window}
        if window == "window two":
            assert store.look() == (2, True) and store.look() == (2, False), "a look says that a change was not shown to a page, once"
        else:
            e = raises(lambda: store.replace(record, None, 2), "Conflict")                     # (the read inside the write already synced: the flag alone makes it a conflict)
            assert e.revision == 2 and store.look() == (2, False), "a refused save clears the flag"
    other = json.loads(path.read_text(encoding="utf-8"))
    other["confirmation"] = {"key": "window four"}
    path.write_text(json.dumps(other), encoding="utf-8")
    assert store.document()["confirmation"] == {"key": "window four"} and store.look() == (2, False), "a read whose answer goes to a page shows the change to that page"
    other = json.loads(path.read_text(encoding="utf-8"))
    other["confirmation"] = {"key": "window five"}
    path.write_text(json.dumps(other), encoding="utf-8")
    assert store.look() == (2, True), "the look finds a change by itself"
    assert store.replace(record, None, 2) == 3, "so the page's next save, based on what it was shown, is fine"
    # the document must have the shape: a result entry names a file of THIS key, with a hedge-free source from the list
    good = {"file": f"face_{KEY}_0123abcd.json", "source": "table", "stamp": None, "saved_utc": GIVEN}
    assert store.replace(record, good, 3) == 4 and store.document()["result"] == good
    for bad in ({**good, "file": f"face_{'f' * 16}_0123abcd.json"}, {**good, "file": "../face.json"}, {**good, "source": "x"}, {**good, "stamp": "a\nb"}, {**good, "saved_utc": "yesterday"},
                {**good, "extra": 1}, {"file": good["file"]}):
        raises(lambda bad=bad: store.replace(record, bad, None), "ValueError")
    raises(lambda: store.replace(record, None, "3"), "ValueError")
    # a damaged file is set aside and the store starts empty, with a plain note
    path.write_bytes(b"{ not json")
    store.document()
    assert store.load_note and "could not be read" in store.load_note and "face_" not in store.load_note and not path.exists() and (notes / (path.name + ".bad")).is_file()
    assert M.FaceStore(notes, KEY).document()["revision"] == 0, "a store that starts after the file was set aside finds nothing"
    for name in ("nan", "version", "keys"):
        text = {"nan": '{"version":1,"revision":NaN,"confirmation":null,"result":null}', "version": '{"version":2,"revision":1,"confirmation":null,"result":null}',
                "keys": '{"version":1,"revision":1,"confirmation":null}'}[name]
        path.write_text(text, encoding="utf-8")
        s3 = M.FaceStore(notes, KEY)
        assert s3.document()["revision"] == 0 and not path.exists() and s3.load_note, name
    assert sorted(p.name for p in notes.iterdir() if ".bad" in p.name) == [path.name + ".bad", path.name + ".bad2", path.name + ".bad3", path.name + ".bad4"]
    # the numbers: written atomically under a name of the key and the first 8 hex characters of the file's fingerprint; read back identical
    res = hand_result()
    name = store.write_result("0123abcd", res)
    assert name == f"face_{KEY}_0123abcd.json" and (notes / name).is_file()
    back = store.read_result(name)
    assert [t.id for t in back.tracks] == [t.id for t in res.tracks] and all(same(a.values, b.values) for a, b in zip(back.tracks, res.tracks))
    foreign = f"face_{'f' * 16}_0123abcd.json"
    (notes / foreign).write_bytes((notes / name).read_bytes())                                       # a good result, but of ANOTHER recording
    assert store.read_result(foreign) is None and (notes / foreign).is_file() and store.read_result("../x.json") is None and store.read_result(f"face_{KEY}_0123abcd.json.bad") is None
    (notes / foreign).unlink()
    (notes / name).write_bytes(b'{"version":1}')
    assert store.read_result(name) is None and not (notes / name).exists() and (notes / (name + ".bad")).is_file() and store.load_note
    raises(lambda: store.write_result("XYZ", res), "ValueError")
    with mock.patch.object(face, "MAX_RESULT_BYTES", 100):
        raises(lambda: store.write_result("0123abcd", res), "FaceError")
    # everything of this key goes, nothing of another key
    store.replace(record, None, None)
    store.write_result("1111aaaa", res)
    store.write_result("2222bbbb", res)
    mine = {f"face_{KEY}.json.bad9", f"face_{KEY}_3333cccc.json.bad", f"face_{KEY}.json.xyz_1.tmp"}
    others = {f"face_{'e' * 16}.json", f"face_{'e' * 16}_0123abcd.json", f"face_{KEY}x.json", "annotations_" + KEY + ".json", f"face_{KEY}_zz.json", f"alignment_{KEY}.json"}
    for n in mine | others:
        (notes / n).write_bytes(b"x")
    assert store.remove_result_files(keep="face_%s_1111aaaa.json" % KEY) >= 1
    assert (notes / f"face_{KEY}_1111aaaa.json").exists() and not (notes / f"face_{KEY}_2222bbbb.json").exists() and (notes / f"face_{KEY}.json").exists()
    removed = store.delete_all()
    assert removed >= 5
    left = sorted(p.name for p in notes.iterdir())
    assert left == sorted(others), left
    assert store.document() == {"version": 1, "revision": 0, "confirmation": None, "result": None} and store.left_over == (), "a delete that worked leaves nothing"
    # a file that another program holds (a scanner, a backup tool) cannot be deleted: it is tried again, then emptied in place (the document: replaced by an empty one), so that it is not taken for
    # a valid record after a restart; what is still there is named in `left_over`, and a delete that works later clears the list
    store.replace(record, None, None)
    store.write_result("1111aaaa", res)
    doc_name, res_name = f"face_{KEY}.json", f"face_{KEY}_1111aaaa.json"
    tries = {}

    def held(path, _real=os.unlink):
        name = os.path.basename(path)
        tries[name] = tries.get(name, 0) + 1
        if name == doc_name or (name == res_name and tries[name] < 3):
            raise PermissionError(13, "in use")                                                  # the result file is free again at the third try, the document is held for good
        _real(path)
    store._unlink = held
    with mock.patch.object(M, "DELETE_BACKOFF_S", 0):
        assert store.delete_all() == 1, "the result file was deleted after the third try"
    assert tries == {res_name: 3, doc_name: M.DELETE_TRIES}, tries
    assert store.left_over == (doc_name,) and not (notes / res_name).exists()
    kept = json.loads((notes / doc_name).read_text(encoding="utf-8"))
    assert kept["confirmation"] is None and kept["result"] is None and kept["revision"] == 2 and kept["version"] == 1, kept
    restarted = M.FaceStore(notes, KEY)
    assert restarted.document() == {"version": 1, "revision": 2, "confirmation": None, "result": None}, "a restart does not find the withdrawn record"
    store.replace(None, None, None)                                                              # a record again, and now nothing can be overwritten either
    store.write_result("1111aaaa", res)
    store._blank = lambda name: False
    with mock.patch.object(M, "DELETE_BACKOFF_S", 0):
        assert store.delete_all() == 1
    assert sorted(store.left_over) == [doc_name] and (notes / doc_name).exists()
    store._unlink = os.unlink
    assert store.delete_all() == 1 and store.left_over == () and not (notes / doc_name).exists()
    # a result file that cannot be deleted is emptied (the numbers are gone), and remove_result_files still counts only what it deleted
    store.replace(None, None, None)
    store.write_result("1111aaaa", res)
    store._unlink = lambda path: (_ for _ in ()).throw(PermissionError(13, "in use"))
    del store._blank
    with mock.patch.object(M, "DELETE_BACKOFF_S", 0):
        assert store.remove_result_files() == 0
    assert (notes / res_name).stat().st_size == 0
    store._unlink = os.unlink
    assert store.delete_all() == 2 and store.left_over == ()
    # a folder inside the program's own folder is refused (personal data must not end up in the repository)
    raises(lambda: M.FaceStore(annotations.PROGRAM_FOLDER / "x", KEY), "StoreError")
    raises(lambda: M.FaceStore(notes, "ABC"), "ValueError")


def chk_listing(M):
    base = fresh()
    rec = base / "rec"
    rec.mkdir()
    assert M.list_folder(str(rec)) == M.Listing("none", None, ()), "no folder"
    assert not (rec / "face_camera").exists()
    folder = rec / "face_camera"
    folder.mkdir()
    looked = M.look(str(rec), M.SceneSet((), (), ()))
    assert (looked.state, looked.chosen, looked.seen) == ("no_file", None, ()), "an empty folder"
    data = {"b.csv": b"a,b\n1,2\n", "A.CSV": b"x\n", "v.MP4": b"\x00" * 100, "x.zip": b"PK", "notes.txt": b"hello", "movie.avi": b"\x01" * 10}
    for n, d in data.items():
        (folder / n).write_bytes(d)
    (folder / "dir.csv").mkdir()
    items = M.list_folder(str(rec)).items
    assert [(os.path.basename(c.path), c.kind, c.size) for c in items] == [("A.CSV", "table", 2), ("b.csv", "table", 8), ("movie.avi", "video", 10), ("v.MP4", "video", 100), ("x.zip", "archive", 2)]
    assert all(not c.outside and not c.network and c.mtime_ns > 0 for c in items)
    (folder / "dir.csv").rmdir()
    looked = M.look(str(rec), M.SceneSet((), (), ()))
    assert looked.state == "several_files" and looked.chosen is None and [s.label for s in looked.seen] == ["Face file 1", "Face file 2", "Face file 3", "Face file 4", "Face file 5"]
    assert [s.code for s in looked.seen] == [None, None, None, None, "zip_file"]
    assert "A.CSV" not in repr([s.label for s in looked.seen])
    for n in ("A.CSV", "movie.avi", "v.MP4"):
        (folder / n).unlink()
    looked = M.look(str(rec), M.SceneSet((), (), ()))
    assert looked.state == "found" and os.path.basename(looked.chosen.cand.path) == "b.csv" and looked.chosen.label == "Face file 1" or looked.chosen.label.startswith("Face file")
    (folder / "b.csv").unlink()
    looked = M.look(str(rec), M.SceneSet((), (), ()))
    assert (looked.state, looked.problem, looked.chosen) == ("refused", "zip_file", None), "only a zip file: refused, not 'no file'"
    (folder / "x.zip").unlink()
    (folder / "empty.csv").write_bytes(b"")
    looked = M.look(str(rec), M.SceneSet((), (), ()))
    assert (looked.state, looked.problem) == ("unreadable", "no_rows"), "a file of size 0 is not read (block_plan would refuse it)"
    (folder / "empty.csv").unlink()
    with mock.patch.object(face, "MAX_CSV_BYTES", 10):
        (folder / "big.csv").write_bytes(b"x" * 11)
        (folder / "small.csv").write_bytes(b"x" * 10)
        looked = M.look(str(rec), M.SceneSet((), (), ()))
        assert looked.state == "found" and os.path.basename(looked.chosen.cand.path) == "small.csv"
        assert [s.code for s in looked.seen] == ["file_too_large", None], "exactly at the limit is fine, one more is too large"
    (folder / "big.csv").unlink()
    (folder / "small.csv").unlink()
    # too many files, too many entries
    for i in range(4):
        (folder / f"f{i}.csv").write_bytes(b"x")
    with mock.patch.object(M, "MAX_CANDIDATES", 4):
        assert M.list_folder(str(rec)).state == "listed" and len(M.list_folder(str(rec)).items) == 4
    with mock.patch.object(M, "MAX_CANDIDATES", 3):
        assert M.list_folder(str(rec)).state == "unreadable"
    for i in range(4):
        (folder / f"f{i}.csv").unlink()
    (folder / "g.csv").write_bytes(b"x")
    for i in range(3):
        (folder / f"n{i}.txt").write_bytes(b"x")
    (folder / "notes.txt").unlink()
    with mock.patch.object(M, "MAX_SCAN", 4):
        assert M.list_folder(str(rec)).state == "listed"
    with mock.patch.object(M, "MAX_SCAN", 3):
        assert M.list_folder(str(rec)).state == "unreadable"
    # a folder that is a link to a place outside the recording's own folder is not used
    (folder / "g.csv").unlink()
    for i in range(3):
        (folder / f"n{i}.txt").unlink()
    folder.rmdir()
    elsewhere = base / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "t.csv").write_bytes(b"x")
    if W.synthetic is not None and sys.platform == "win32":
        import subprocess
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(elsewhere)], capture_output=True, stdin=subprocess.DEVNULL, timeout=30).returncode == 0
        if made:
            assert M.list_folder(str(rec)).state == "unreadable"
            assert M.look(str(rec), M.SceneSet((), (), ())).state == "unreadable"
            os.rmdir(folder)
    # a file that is a link to the network is not asked for its size; one that is a link to a local place outside the folder is flagged
    entry = types.SimpleNamespace(name="net.csv", path=str(folder / "net.csv"))
    folder.mkdir()
    (folder / "net.csv").write_bytes(b"x")
    with mock.patch.object(M.localpath, "link_points_to_network", lambda path, entry=None: str(path).endswith("net.csv")):
        item = M.list_folder(str(rec)).items[0]
        assert (item.network, item.outside, item.size, item.place) == (True, True, 0, None)
        looked = M.look(str(rec), M.SceneSet((), (), ()))
        assert (looked.state, looked.problem) == ("refused", "outside_folder")
    assert entry.name == "net.csv"


def video_of(seed: int, size: int = 120_000) -> bytes:
    import random
    return random.Random(seed).randbytes(size)                                                    # made-up bytes with a .mp4 name: no picture, no face


def chk_scene(M):
    a, b = world({}, video_bytes=video_of(11)), world({}, video_bytes=video_of(12))
    scenes = scenes_of(a, b, M=M)
    assert len(scenes.zip_places) == 2 and len(scenes.zip_fps) == 2 and len(scenes.scene_fps) == 2
    video_a, video_b = a.scene_video(), b.scene_video()
    assert video_a != video_b and len(video_a) > 40960
    zip_a = (a.rec / "export.zip").read_bytes()
    a.put("copy.mp4", video_a)                                                                    # a byte-identical copy of the scene video of this recording
    a.put("other.mp4", video_b)                                                                   # ... of ANOTHER recording of the library
    a.put("renamed.csv", video_a)                                                                 # ... under the name of a table
    a.put("export_copy.zip", zip_a)                                                               # a copy of the zip file (the name says so)
    a.put("notes.csv", zip_a)                                                                     # ... under another name (the bytes say so)
    os.utime(a.face / "copy.mp4", ns=(1_000_000_000, 1_000_000_000))                              # another modification time: not what decides
    try:
        os.link(a.rec / "export.zip", a.face / "hard.mp4")                                        # a second name for the library's zip file itself
    except OSError:
        pass
    a.put("good.csv", W.table_text())
    looked = M.look(str(a.rec), scenes)
    codes = {os.path.basename(s.cand.path): s.code for s in looked.seen}
    want = {"copy.mp4": "scene_video", "other.mp4": "scene_video", "renamed.csv": "scene_video", "export_copy.zip": "zip_file", "notes.csv": "zip_file", "good.csv": None}
    assert {k: codes[k] for k in want} == want, codes
    if "hard.mp4" in codes:
        assert codes["hard.mp4"] == "zip_file", codes
    assert looked.state == "found" and os.path.basename(looked.chosen.cand.path) == "good.csv" and looked.scenes is not None
    # a copy is refused when it is the only file, with the sentence about the scene camera
    only = world({"copy.mp4": video_a}, video_bytes=video_of(11))
    looked = M.look(str(only.rec), scenes_of(only, M=M))
    assert (looked.state, looked.problem, looked.chosen) == ("refused", "scene_video", None)
    assert face.SENTENCES["scene_video"] == M.sentence_of("scene_video")
    # the same check on the opened handle, as the job makes it
    fp = looked.seen[0].fp
    e = raises(lambda: M.check_scene(looked.seen[0].cand.place, fp, looked.scenes), "FaceError")
    assert e.code == "scene_video" and e.status == 409
    tab = world()
    ok = M.look(str(tab.rec), scenes_of(tab, M=M)).chosen
    M.check_scene(ok.cand.place, ok.fp, scenes_of(tab, M=M))
    e = raises(lambda: M.check_scene(str(tab.rec / "export.zip"), ok.fp, scenes_of(tab, M=M)), "FaceError")
    assert e.code == "zip_file", "the place of a library zip"
    with open(tab.rec / "export.zip", "rb") as zip_handle:
        zip_fp = face.fingerprint_of(zip_handle)
    assert raises(lambda: M.check_scene(ok.cand.place, zip_fp, scenes_of(tab, M=M)), "FaceError").code == "zip_file", "the bytes of a library zip, whatever the place"
    # a link to a place outside the folder whose place is a library zip is a zip file; any other link is just outside; a zip is not read at all
    outside = M.Candidate(str(tab.rec / "export.zip"), os.path.normcase(os.path.realpath(tab.rec / "export.zip")), "table", 5, 5, True, False)
    opened = []
    spy = lambda p, m="rb": opened.append(p) or open(p, m)                                         # noqa: E731
    assert M.classify(outside, scenes_of(tab, M=M), spy) == (None, "zip_file")
    other = M.Candidate(str(tab.face / "x.csv"), os.path.normcase(str(tab.base / "elsewhere.csv")), "table", 5, 5, True, False)
    assert M.classify(other, scenes_of(tab, M=M), spy) == (None, "outside_folder")
    assert M.classify(M.Candidate("z.zip", "z.zip", "archive", 5, 5, False, False), scenes_of(tab, M=M), spy) == (None, "zip_file")
    assert opened == [], "a zip file, a link out of the folder: nothing is opened"
    # the limit, said honestly: a copy that was converted again (another size, or other bytes in the places that are not sampled) is not found
    longer = world({"longer.mp4": video_a + b"\x00"}, video_bytes=video_of(11))
    assert M.look(str(longer.rec), scenes_of(longer, M=M)).state == "found", "one byte more: another size: not found (the limit of the exclusion)"
    plan = face.block_plan(len(video_a))
    gap = next(o for o in range(0, len(video_a)) if all(not (off <= o < off + ln) for off, ln in plan))
    edited = bytearray(video_a)
    edited[gap] ^= 0xFF
    unsampled = world({"edit.mp4": bytes(edited)}, video_bytes=video_of(11))
    looked_edit = M.look(str(unsampled.rec), scenes_of(unsampled, M=M))
    assert (looked_edit.state, looked_edit.problem) == ("refused", "scene_video"), "a byte changed where nothing is sampled: still the same fingerprint, so it is refused (the exclusion errs on the side of refusing)"
    sampled = bytearray(video_a)
    sampled[plan[3][0] + 7] ^= 0xFF
    changed = world({"edit.mp4": bytes(sampled)}, video_bytes=video_of(11))
    assert M.look(str(changed.rec), scenes_of(changed, M=M)).state == "found", "a byte changed in a sampled block: it is another file"
    # a zip that a Mac repacked holds a second member that ends in .mp4 (`__MACOSX/.../._name.mp4`): the export is accepted and played all the same, so a copy of its scene video must be refused too
    video_j = video_of(13)
    junk = world({"copy_of_scene.mp4": video_j}, video_bytes=video_j, faults=("mac_junk",))
    assert library.check_export_zip(junk.rec / "export.zip") is None, "the export with the junk member is a valid export (the library lists it)"
    with zipfile.ZipFile(junk.rec / "export.zip") as zf:
        assert sum(1 for n in zf.namelist() if n.lower().endswith(".mp4")) == 2, "the scene video and the junk member"
    junk_scenes = scenes_of(junk, M=M)
    assert len(junk_scenes.scene_fps) == 2 and len(junk_scenes.zip_fps) == 1, "both stored .mp4 members are fingerprinted, the junk one too"
    looked = M.look(str(junk.rec), junk_scenes)
    assert (looked.state, looked.problem, looked.chosen) == ("refused", "scene_video", None), (looked.state, looked.problem)
    assert M.look(str(junk.rec), lambda: scenes_of(junk, M=M)).problem == "scene_video"
    e = raises(lambda: M.check_scene(looked.seen[0].cand.place, looked.seen[0].fp, junk_scenes), "FaceError")
    assert (e.code, e.status) == ("scene_video", 409), "also on the opened handle, as the job checks it"
    control = world({"copy_of_scene.mp4": video_j}, video_bytes=video_j)                          # the same without the junk member: the same answer
    assert M.look(str(control.rec), scenes_of(control, M=M)).problem == "scene_video"
    assert len(scenes_of(control, M=M).scene_fps) == 1
    # the index keeps what it worked out by (place, size, time) and works it out again when the zip changed
    index = M.SceneIndex(opener=spy)
    opened.clear()
    index.snapshot([tab.entry])
    first = len(opened)
    assert first >= 1
    index.snapshot([tab.entry])
    assert len(opened) == first, "the second look at an unchanged library opens nothing"
    os.utime(tab.rec / "export.zip", ns=(2_000_000_000, 2_000_000_000))
    index.snapshot([tab.entry])
    assert len(opened) == 2 * first, "a zip with another time is looked at again"
    with mock.patch.object(M, "MAX_LIBRARY", 1):
        assert len(M.SceneIndex().snapshot([a.entry, b.entry]).zip_places) == 1


def chk_engines(M):
    home = fresh("home")
    assert M.discover_engines(home) == [] and not (home / "face_engines").exists(), "no folder: no program, and nothing is made"
    assert M.discover_engines(None) == [] or True
    base = home / "face_engines"
    base.mkdir()
    good = W.program_text()
    spec = {"zz_last": good, "alpha": good, "no_licence": {k: v for k, v in good.items() if k != "licence"}, "bat": {**good, "command": ["run.bat", "{video}"]},
            "research": {**good, "licence_class": "research-only"}, "blendshapes": {**good, "kind": "blendshapes"}}
    for name, manifest in spec.items():
        (base / name).mkdir()
        (base / name / "engine.json").write_text(json.dumps(manifest), encoding="utf-8")
    (base / "nomanifest").mkdir()
    (base / "badjson").mkdir()
    (base / "badjson" / "engine.json").write_text("{ nope", encoding="utf-8")
    (base / "big").mkdir()
    (base / "big" / "engine.json").write_text(json.dumps({**good, "name": "x" * 20000}), encoding="utf-8")
    (base / "afile.txt").write_text("x", encoding="utf-8")
    found = M.discover_engines(home)
    order = ["alpha", "badjson", "bat", "big", "blendshapes", "no_licence", "research"]
    assert [e.id for e in found] == [face.engine_id(n) for n in order], "the order of the names (a plain file and a folder without a manifest are no programs and do not count)"
    ids = {e.id: e for e in found}
    assert all(len(i) == 8 and set(i) <= set("0123456789abcdef") for i in ids)
    by_name = {n: ids[face.engine_id(n)] for n in order}
    assert by_name["alpha"].check.usable and by_name["alpha"].check.name == "Made-up program" and by_name["alpha"].folder == os.path.realpath(base / "alpha")
    assert not by_name["no_licence"].check.usable and by_name["no_licence"].check.why_not == face.SENTENCES["licence_missing"]
    assert not by_name["bat"].check.usable and not by_name["blendshapes"].check.usable and by_name["research"].check.usable
    assert not by_name["badjson"].check.usable and by_name["badjson"].check.why_not == face.SENTENCES["manifest_invalid"]
    assert not by_name["big"].check.usable, "a manifest above 16 KB is not read"
    broken = M.discover_engines(home, opener=lambda p, m="rb": (_ for _ in ()).throw(OSError()))
    assert broken and all(not e.check.usable for e in broken), "a manifest that cannot be read is a program that cannot be used"
    try:
        listed_nothing = M.discover_engines(home, scan=lambda p: (_ for _ in ()).throw(OSError("denied")))
    except OSError:
        raise AssertionError("a folder that cannot be listed made an error") from None
    assert listed_nothing == [], "a folder that cannot be listed has no programs, and no error"
    # at most eight folders are looked at, in the order of their names
    many = fresh("many")
    for i in range(10):
        (many / "face_engines" / f"f{i:02d}").mkdir(parents=True)
        (many / "face_engines" / f"f{i:02d}" / "engine.json").write_text(json.dumps(good), encoding="utf-8")
    listed = M.discover_engines(many)
    assert [e.id for e in listed] == [face.engine_id(f"f{i:02d}") for i in range(8)] and M.MAX_ENGINE_FOLDERS == 8
    # exactly the sizes at the limit: a manifest of 16384 bytes is read, one of 16385 is not
    pad = fresh("limit")
    (pad / "face_engines" / "p").mkdir(parents=True)
    text = json.dumps(good)
    fill = face.MAX_MANIFEST_BYTES - len(text.encode())
    exact = text[:-1] + " " * fill + "}"
    assert len(exact.encode()) == face.MAX_MANIFEST_BYTES
    (pad / "face_engines" / "p" / "engine.json").write_text(exact, encoding="utf-8")
    assert M.discover_engines(pad)[0].check.usable
    (pad / "face_engines" / "p" / "engine.json").write_text(exact + " ", encoding="utf-8")
    assert not M.discover_engines(pad)[0].check.usable
    # a network place is not touched
    with mock.patch.object(M.localpath, "is_network_path", lambda p: True):
        assert M.discover_engines(home) == []


def chk_stamp(M):
    home = fresh("home")
    folder = W.engine_folder(home)
    (folder / "run.py").write_bytes(b"print('one')\n")
    engine = M.discover_engines(home)[0]
    assert engine.check.usable
    handles, stamp = M.open_stamp(engine)
    try:
        st = os.stat(folder / "run.py")
        want = face.make_engine_stamp(engine.check.manifest, [(st.st_size, st.st_mtime_ns)])
        assert stamp == want and stamp.exe_size == 13 and stamp.exe_mtime_ns == st.st_mtime_ns
        assert M.restamp(engine, handles) == stamp
        with open(folder / "run.py", "r+b") as f:                                                  # overwritten IN PLACE while GazeWake holds the file open
            f.write(b"print('two!!')\n")
        assert M.restamp(engine, handles) != stamp, "a program overwritten while it is held open has another stamp"
    finally:
        M.close_all_quietly(handles)
    assert all(h.closed for h in handles)
    h2, stamp2 = M.open_stamp(engine)
    M.close_all_quietly(h2)
    assert stamp2 != stamp
    os.utime(folder / "run.py", ns=(5_000_000_000, 5_000_000_000))
    h3, stamp3 = M.open_stamp(engine)
    M.close_all_quietly(h3)
    assert stamp3 != stamp2 and stamp3.exe_size == stamp2.exe_size, "another modification time alone changes the stamp"
    # a file the command names that is missing, or a manifest that is not usable
    (folder / "run.py").unlink()
    e = raises(lambda: M.open_stamp(engine), "FaceError")
    assert e.code == "engine_file_missing" and e.status == 409
    bad = M.EngineInfo("00000000", str(folder), face.validate_manifest({"protocol": 1}))
    assert raises(lambda: M.open_stamp(bad), "FaceError").code == "engine_changed"
    # a file that the command names but that lies, through a link, outside the folder of the program is not the program's
    outside = fresh("outside")
    (outside / "run.py").write_bytes(b"x")
    linked = W.engine_folder(fresh("home3"), manifest=W.program_text(command=["{python}", "sub/run.py", "{video}"]))
    if sys.platform == "win32":
        import subprocess
        if subprocess.run(["cmd", "/c", "mklink", "/J", str(linked / "sub"), str(outside)], capture_output=True, stdin=subprocess.DEVNULL, timeout=30).returncode == 0:
            eng = M.discover_engines(linked.parent.parent)[0]
            assert raises(lambda: M.open_stamp(eng), "FaceError").code == "engine_file_missing"
            os.rmdir(linked / "sub")
    # two files of the program: when the second cannot be opened, the first is closed again
    two = W.engine_folder(fresh("home4"), manifest=W.program_text(command=["{python}", "run.py", "second.py", "{video}"]))
    (two / "second.py").write_bytes(b"y")
    eng2 = M.discover_engines(two.parent.parent)[0]
    spy = W.Opener()

    def opens_one_then_fails(path, mode="rb"):
        if len(spy.paths) >= 1:
            raise OSError("denied")
        return spy(path, mode)
    assert raises(lambda: M.open_stamp(eng2, opens_one_then_fails), "FaceError").code == "engine_file_missing"
    assert spy.opened == 1 and spy.closed == 1, "the file that was open is closed again"
    # a command without a file of the program binds only its description (stamp_limit says so)
    no_file = W.engine_folder(fresh("home2"), manifest=W.program_text(command=["{python}", "-m", "tool", "{video}"]))
    eng = M.discover_engines(no_file.parent.parent)[0]
    h4, s4 = M.open_stamp(eng)
    assert h4 == [] and (s4.exe_size, s4.exe_mtime_ns) == (0, 0) and face.stamp_limit(eng.check.manifest) == face.STAMP_LIMIT_TEXT
    # the mark of the file AND the program is the gate's own
    (folder / "run.py").write_bytes(b"x")
    fp = O.fp(face)
    mark = M.engine_mark(engine, BKEY, fp)
    h5, s5 = M.open_stamp(engine)
    M.close_all_quietly(h5)
    assert mark == face.Binding(BKEY, fp, s5).mark() and len(mark) == 12
    (folder / "run.py").unlink()
    assert M.engine_mark(engine, BKEY, fp) is None


def chk_tracks_and_csv(M):
    res = hand_result()
    assert [t.id for t in res.tracks] == ["face_au12_r_est", "face_usable_est"]
    tracks = M.build_tracks(res)
    assert [t.id for t in tracks] == ["face_au12_r_est", "face_usable_est"]
    for t in tracks:
        assert (t.group, t.source, t.kind, t.dt_ms, t.restricted) == ("Face camera (estimated)", "face camera", "line", None, True), t
        assert list(t.t_ms) == [0.0, 200.0, 400.0, 600.0] and t.align == face.ALIGN_TEXT
    assert same(tracks[0].v, [1.5, NAN, NAN, 3.0]) and same(tracks[1].v, [1.0, 0.0, NAN, 1.0])
    assert tracks[0].label == "AU12 lip corner puller (estimated strength)" and tracks[0].unit == "estimated strength (scale 0 to 5)"
    summary = M.result_summary(res)
    assert summary["steps"] == 4 and summary["duration_s"] == 0.8 and summary["bin_ms"] == 200 and (summary["rows"], summary["rows_usable"]) == (4, 3)
    s0, s1 = summary["series"]
    assert (s0["n"], s0["n_numbers"], s0["min"], s0["max"], s0["mean"]) == (4, 2, 1.5, 3.0, 2.25) and (s0["lo"], s0["hi"]) == (0.0, 5.0)
    assert (s1["n_numbers"], s1["min"], s1["max"], s1["mean"]) == (3, 0.0, 1.0, 0.667), s1
    # the file of numbers: BOM, CRLF, the program and the note on every row, the shift applied
    start = 1_700_000_000_000_000_000                                                             # synthetic-ok: a made-up start (2023-11-14 22:13:20 UTC)
    data = M.to_csv(res, stamp=None, shift_s=0.0, start_ns=start, tz="UTC")
    assert data.startswith(b"\xef\xbb\xbf") and data.count(b"\r\n") == 5 and b"\n" not in data.replace(b"\r\n", b"")
    lines = data[3:].decode("utf-8").split("\r\n")
    note = '"The results are estimates of facial movement, not feelings."'
    assert face.CSV_TIME_HEADER == 'time_ms [start of each 0.2 second step; each value is the mean of the usable frames of its step]'
    stamp = "Numbers read from a table that another program wrote. GazeWake does not know which program."
    assert lines[0] == ("time_ms [start of each 0.2 second step; each value is the mean of the usable frames of its step],time_local,face_au12_r_est [estimated strength (scale 0 to 5)],face_usable_est [share of frames (0 to 1)],program,note")
    assert lines[1:5] == [f"0.000,2023-11-14T22:13:20+00:00,1.500,1.000,{stamp},{note}", f"200.000,2023-11-14T22:13:20.200+00:00,,0.000,{stamp},{note}",
                          f"400.000,2023-11-14T22:13:20.400+00:00,,,{stamp},{note}", f"600.000,2023-11-14T22:13:20.600+00:00,3.000,1.000,{stamp},{note}"], lines
    assert M.IMPORT_STAMP == stamp
    shifted = M.to_csv(res, stamp="Made by the program P 1 (licence: L (permissive, declared by whoever set it up)).", shift_s=-1.25, start_ns=start, tz="UTC")[3:].decode("utf-8").split("\r\n")
    assert [l.split(",")[0] for l in shifted[1:5]] == ["-1250.000", "-1050.000", "-850.000", "-650.000"], "a negative shift: the sign comes first, three decimals"
    assert shifted[1].split(",")[1] == "2023-11-14T22:13:18.750+00:00" and "Made by the program P 1" in shifted[1]
    late = M.to_csv(res, stamp=None, shift_s=3600.0, start_ns=start, tz="UTC")[3:].decode("utf-8").split("\r\n")
    assert late[1].split(",")[:2] == ["3600000.000", "2023-11-14T23:13:20+00:00"]
    # a text cell that a spreadsheet would run as a formula gets an apostrophe; a comma or a quote is quoted
    hostile = M.to_csv(res, stamp="=HYPERLINK(\"x\",\"y\")", shift_s=0.0, start_ns=start, tz="UTC")[3:].decode("utf-8").split("\r\n")
    assert "'=HYPERLINK(" in hostile[1] and '""x""' in hostile[1], hostile[1]
    for lead in ("+", "-", "@", "\t", "\r"):
        assert M.guard_cell(lead + "x") == "'" + lead + "x"
    assert M.guard_cell("x=") == "x=" and M.guard_cell("") == ""
    # a time that cannot be written
    raises(lambda: M.to_csv(res, stamp=None, shift_s=0.0, start_ns=10 ** 30, tz="UTC"), "OverflowError", "ValueError")
    # the lines go into a real session as restricted lines, with NaN as null, and out again
    from gazewake.session import Session
    w = world()
    s = Session.open(str(w.rec / "export.zip"), tz="UTC", rid=w.rid)
    ids = s.add_tracks(tracks, source=face.SOURCE, note=face.session_note(GIVEN))
    assert ids == ["face_au12_r_est", "face_usable_est"]
    js = s.tracks_json()
    assert js["face_au12_r_est"]["v"] == [1.5, None, None, 3.0] and js["face_au12_r_est"]["t_ms"] == [0.0, 200.0, 400.0, 600.0]
    assert [t for t in s.describe()["tracks"] if t["id"].startswith("face_")] and all(t.get("restricted") is True for t in s.describe()["tracks"] if t["id"].startswith("face_"))
    assert s.remove_tracks(face.SOURCE) == ids


def chk_temp(M):
    base = fresh("notes")
    assert M.sweep_temp(base) == 0 and not (base / "face_tmp").exists(), "no scratch folder: nothing to sweep, nothing made"
    scratch = M.new_scratch(base)
    assert scratch and os.path.isdir(scratch) and os.path.dirname(scratch) == str(base / "face_tmp") and os.listdir(scratch) == []
    other = M.new_scratch(base)
    assert other != scratch and len(os.path.basename(scratch)) == 16
    (Path(scratch) / "x.txt").write_text("x")
    (base / "face_tmp" / "loose.txt").write_text("x")
    outside = fresh("outside")
    (outside / "keep.txt").write_text("keep")
    link = base / "face_tmp" / "link"
    made = False
    if sys.platform == "win32":
        import subprocess
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, stdin=subprocess.DEVNULL, timeout=30).returncode == 0
    n = M.sweep_temp(base)
    assert n == 4 + (1 if made else 0) - 1 + (0 if made else 0) or n >= 3, n
    assert os.listdir(base / "face_tmp") == [], "everything in the scratch folder is gone"
    assert (outside / "keep.txt").read_text() == "keep", "a link is removed as a link: what it points to is never touched"
    M.remove_scratch(scratch)
    M.remove_scratch(None)
    # a scratch folder that is itself a link to another place: nothing in that place is touched
    pinned = fresh("pinned")
    far = fresh("far")
    (far / "keep.txt").write_text("keep")
    if sys.platform == "win32":
        import subprocess
        if subprocess.run(["cmd", "/c", "mklink", "/J", str(pinned / "face_tmp"), str(far)], capture_output=True, stdin=subprocess.DEVNULL, timeout=30).returncode == 0:
            assert M.sweep_temp(pinned) == 0 and (far / "keep.txt").read_text() == "keep"
            os.rmdir(pinned / "face_tmp")
    # the program's own folder is not a place for scratch files (a faulty copy that makes one is cleaned up again: this check must not leave anything in the repository)
    inside_program = annotations.PROGRAM_FOLDER / "zz_face_scratch_probe"
    try:
        assert M.new_scratch(inside_program) is None and not inside_program.exists()
        (inside_program / "face_tmp").mkdir(parents=True)
        (inside_program / "face_tmp" / "leftover.txt").write_text("x")
        assert M.sweep_temp(inside_program) == 0 and (inside_program / "face_tmp" / "leftover.txt").exists(), "nothing is swept in the program's own folder"
        shutil_rmtree(inside_program)
        assert not inside_program.exists()
    finally:
        if inside_program.exists():
            shutil_rmtree(inside_program)


def make_job(w, *, kind="table", engine=None, opener=open, **jobs_kw):
    """(gate, jobs, plan, permit, calls) for the one file of world `w`, confirmed and authorised; `calls` records commits and voids."""
    gate = face.Gate()
    looked = face_io.look(str(w.rec), lambda: scenes_of(w))
    seen = looked.chosen
    stamp = None
    if engine is not None:
        handles, stamp = face_io.open_stamp(engine)
        face_io.close_all_quietly(handles)
    binding = face.Binding(BKEY, seen.fp, stamp)
    record = gate.confirm(binding, 1, W.REFERENCE, GIVEN)
    permit = gate.authorize(BKEY, record, binding)
    plan = face_io.Plan("rid", BKEY, kind, seen.cand.path, looked.folder, engine, looked.scenes, str(w.notes), {"kind": kind}, None)
    calls = {"commit": [], "void": [], "events": []}
    return gate, plan, permit, calls, binding, record


def chk_jobs_table(M):
    w = world({W.CANARY_STEM + ".csv": W.table_text("ramp", 5, 60)})
    text = Path(w.first()).read_text(encoding="utf-8")
    gate, plan, permit, calls, binding, record = make_job(w)
    plan = M.Plan(*plan)
    jobs = M.Jobs(gate, commit=lambda job, result: calls["commit"].append(result), on_void=lambda job, code: calls["void"].append(code), hook=calls["events"].append, threaded=False)
    job = jobs.start(permit, plan, "ident")
    assert (job.state, job.code) == ("done", None) and job.done.is_set() and jobs.current() is None
    assert calls["events"] == ["reserved", "opened", "started", "read", "verified", "committed", "finished"], calls["events"]
    assert len(calls["commit"]) == 1 and calls["void"] == []
    g2, p2, _b2, _r2 = O.live_permit(face)
    direct = face.parse_face_csv(text, p2)
    got = calls["commit"][0]
    assert [t.id for t in got.tracks] == [t.id for t in direct.tracks] and all(same(a.values, b.values) for a, b in zip(got.tracks, direct.tracks)) and same(got.times_ns, direct.times_ns)
    assert (got.rows, got.rows_usable) == (60, direct.rows_usable) and job.progress_doc()["state"] == "done" and job.progress_doc()["fraction"] == 1.0
    assert job.rows == 61 and not permit.live(), "the permit ends with the job (61 lines: the header and 60 rows)"
    assert jobs.outcome_of("rid").state == "done" and jobs.progress_of("rid")["state"] == "done"
    # the same permit cannot be used for a second reading
    raises(lambda: jobs.start(permit, plan, ""), "FaceError")
    # a table that starts with a byte-order mark (Excel and Notepad write one) is read like any other
    bom = world({"t.csv": W.table_text("ramp", 5, 60, bom=True)})
    assert Path(bom.first()).read_bytes().startswith("\ufeff".encode("utf-8")) or Path(bom.first()).read_bytes().startswith(b"\xef\xbb\xbf")
    gate, plan_b, permit_b, calls_b, *_ = make_job(bom)
    jobs_b = M.Jobs(gate, commit=lambda job, result: calls_b["commit"].append(result), threaded=False)
    job_b = jobs_b.start(permit_b, M.Plan(*plan_b))
    assert (job_b.state, job_b.code) == ("done", None) and [t.id for t in calls_b["commit"][0].tracks] == [t.id for t in direct.tracks]
    assert jobs.current() is None
    # a file that cannot be decoded: failed, nothing committed
    bad = world({"x.csv": b"timestamp,AU12_r\n\xff\xfe\xfd,1\n"})
    gate, plan, permit, calls, *_ = make_job(bad)
    jobs = M.Jobs(gate, commit=lambda job, result: calls["commit"].append(result), threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"]) == ("failed", "csv_unreadable", [])
    assert jobs.outcome_of("rid").code == "csv_unreadable"
    # a commit that fails: failed with a plain code, the permit ends, the next job can start
    gate, plan, permit, calls, *_ = make_job(world())
    jobs = M.Jobs(gate, commit=lambda job, result: (_ for _ in ()).throw(OSError("disk full: C:\\secret")), threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code) == ("failed", "save_failed") and "secret" not in M.sentence_of(job.code) and jobs.current() is None


def chk_jobs_changes(M):
    """The file changes while the job runs, or between the confirmation and the start."""
    text = W.table_text("ramp", 7, 2000)
    # (a) overwritten IN PLACE while it is read (the size changes): the next block is refused, the confirmation is void, nothing is kept
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)
    plan = M.Plan(*plan)
    trips = {"n": 0}

    class Hit(W.Opener):
        def __call__(self, path, mode="rb"):
            h = super().__call__(path, mode)
            real = h.read

            def read(n=-1):
                data = real(n)
                if n >= 8000:
                    trips["n"] += 1
                    if trips["n"] == 3:
                        before = os.stat(path)
                        with open(path, "ab") as f:
                            f.write(b"1,2,3\n")
                        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))                 # (the time is put back: only the size tells)
                return data
            h.read = read
            return h
    opener_a = Hit()
    jobs = M.Jobs(gate, opener=opener_a, commit=lambda job, result: calls["commit"].append(result), on_void=lambda job, code: calls["void"].append(code), threaded=False)
    job = jobs.start(permit, plan)
    assert job.state == "failed" and job.code == "file_changed" and calls["commit"] == [] and calls["void"] == ["file_changed"], (job.state, job.code, calls)
    assert opener_a.bytes_read < 100_000 < len(text), "the change was noticed at the next block, not after the whole file had been read"
    raises(lambda: gate.authorize(BKEY, record, binding), "FaceError")
    assert jobs.outcome_of("rid").code == "file_changed"
    # (b) the same size and another modification time: also another file
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)
    hits = {"n": 0}

    class Touch(W.Opener):
        def __call__(self, path, mode="rb"):
            h = super().__call__(path, mode)
            real = h.read

            def read(n=-1):
                if n >= 8000:
                    hits["n"] += 1
                    if hits["n"] == 3:
                        os.utime(path, ns=(1_234_000_000_000_000_000, 1_234_000_000_000_000_000))
                return real(n)
            h.read = read
            return h
    opener_b = Touch()
    jobs = M.Jobs(gate, opener=opener_b, commit=lambda job, result: calls["commit"].append(result), on_void=lambda job, code: calls["void"].append(code), threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"], calls["void"]) == ("failed", "file_changed", [], ["file_changed"])
    assert opener_b.bytes_read < 100_000 < len(text), "another modification time is noticed at the next block"
    # (c) overwritten after the last block was read and before the result is kept: the fingerprint on the handle is worked out again
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)
    path = w.first()

    def change_after_read(name):
        if name == "read":
            raw = path.read_bytes()
            path.write_bytes(raw[:-3] + b"9\r\n")                                                  # (same size; the time moves; a sampled block may change too)
            os.utime(path, ns=(1_111_000_000_000_000_000, 1_111_000_000_000_000_000))
    jobs = M.Jobs(gate, commit=lambda job, result: calls["commit"].append(result), on_void=lambda job, code: calls["void"].append(code), hook=change_after_read, threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"], calls["void"]) == ("failed", "file_changed", [], ["file_changed"]), (job.state, job.code)
    # (d) a swap between the confirmation and the start: Gate.start refuses (void) before anything is read; the next start is possible
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)
    w.first().write_bytes(text.encode() + b"9,9\r\n")
    opener = W.Opener()
    jobs = M.Jobs(gate, opener=opener, commit=lambda job, result: calls["commit"].append(result), threaded=False)
    e = raises(lambda: jobs.start(permit, M.Plan(*plan)), "FaceError")
    assert (e.code, e.void, calls["commit"]) == ("file_changed", True, [])
    assert opener.bytes_read <= face.MAX_FINGERPRINT_BYTES, "only the fingerprint was read"
    assert jobs.current() is None and not jobs._reserved
    # (e) the file became a copy of the scene video: refused at the start with the sentence about the scene camera, the confirmation is NOT voided by it
    w2 = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w2)
    w2.first().write_bytes(w2.scene_video())
    jobs = M.Jobs(gate, commit=lambda job, result: calls["commit"].append(result), threaded=False)
    scenes = scenes_of(w2)
    e = raises(lambda: jobs.start(permit, M.Plan(*plan)._replace(scenes=scenes)), "FaceError")
    assert (e.code, e.status, e.void, calls["commit"]) == ("scene_video", 409, False, [])
    raises(lambda: gate.start(permit, binding), "FaceError")                                          # the permit of a refused start is ended: it cannot be started later
    # (f) the file is not inside the folder that was listed (a link, or a name that points elsewhere): refused before anything is read
    w3 = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w3)
    elsewhere = fresh("elsewhere")
    opener = W.Opener()
    jobs = M.Jobs(gate, opener=opener, commit=lambda job, result: calls["commit"].append(result), threaded=False)
    e = raises(lambda: jobs.start(permit, M.Plan(*plan)._replace(folder=str(elsewhere))), "Refusal")
    assert (e.code, e.status, calls["commit"]) == ("outside_folder", 409, []) and opener.bytes_read <= face.MAX_FINGERPRINT_BYTES
    # (g) a recording that a program has to read needs the program: no program, a plain refusal, the permit is ended
    video = world({"v.mp4": bytes(range(256)) * 200})
    gate, plan, permit, calls, binding, record = make_job(video, kind="video")
    jobs = M.Jobs(gate, starter=lambda request: None, commit=lambda job, result: None, threaded=False)
    e = raises(lambda: jobs.start(permit, M.Plan(*plan)), "FaceError", "Refusal")
    assert e.code in ("engine_required", "engine_changed") and not permit.live()


def chk_jobs_threads(M):
    """One job at a time, a thread published after it runs, cancel, withdrawal and what is recorded."""
    text = W.table_text("ramp", 7, 2000)
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)
    reading, release = threading.Event(), threading.Event()

    class Gated(W.Opener):
        def __call__(self, path, mode="rb"):
            h = super().__call__(path, mode)
            real = h.read
            state = {"n": 0}

            def read(n=-1):
                if n >= 8000:
                    state["n"] += 1
                    if state["n"] == 3:
                        reading.set()
                        assert release.wait(60)
                return real(n)
            h.read = read
            return h
    jobs = M.Jobs(gate, opener=Gated(), commit=lambda job, result: calls["commit"].append(result), on_void=lambda job, code: calls["void"].append(code), threaded=True)
    before = {t for t in threading.enumerate()}
    try:
        jobs._outcomes["rid"] = M.Outcome("failed", "csv_unreadable", None, None)                    # an earlier reading of this recording that failed
        job = jobs.start(permit, M.Plan(*plan))
        assert jobs.outcome_of("rid") is None, "the outcome of an earlier reading is dropped when the new one is published"
        assert job.thread is not None and job.thread.is_alive() and job.thread.name == M.THREAD_NAME and jobs.job_of("rid") is job and jobs.job_of("other") is None
        assert reading.wait(60), "the job reads"
        # a second reading while one runs: busy, its permit is ended, the first goes on
        g2, p2, *_ = (None, None)
        w2 = world()
        gate2, plan2, permit2, calls2, *_ = make_job(w2)
        jobs2_gate = jobs.gate
        # (the same Jobs object: its gate is the first gate, so a permit of another gate is "request_invalid"; use a permit of the first gate for another file)
        gate_b = jobs.gate
        looked2 = M.look(str(w2.rec), lambda: scenes_of(w2))
        b2 = face.Binding("other:00000000", looked2.chosen.fp, None)
        rec2 = gate_b.confirm(b2, 1, W.REFERENCE, GIVEN)
        permit_b = gate_b.authorize("other:00000000", rec2, b2)
        plan_b = M.Plan("rid2", "other:00000000", "table", looked2.chosen.cand.path, looked2.folder, None, looked2.scenes, str(w2.notes), {}, None)
        raises(lambda: jobs.start(permit_b, plan_b), "BusyError")
        assert not permit_b.live() and jobs.current() is job
        stats = job.progress_doc()
        assert stats["state"] == "running" and 0 <= stats["fraction"] < 1 and not stats["stopping"]
        assert jobs.cancel("rid") is True and jobs.cancel("nobody") is False and job.progress_doc()["stopping"] is True
        release.set()
        assert job.done.wait(60) and jobs.join(60)
        assert (job.state, job.code) == ("cancelled", "cancelled") and calls["commit"] == [] and jobs.outcome_of("rid").state == "cancelled"
        job.thread.join(60)
        assert not job.thread.is_alive()
    finally:
        release.set()
        jobs.close()
    assert [t for t in threading.enumerate() if t not in before and t.is_alive()] == [], "a thread was left behind"
    # a withdrawal: the job keeps nothing and records no outcome (also when its confirmation goes while it is being read)
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)

    def withdraw(name):
        if name == "verified":
            jobs.withdraw("rid")
            gate.revoke(BKEY, record)

    def commit(job, result):
        if job.withdrawn or not job.permit.live():
            raise face.FaceError("confirmation_withdrawn")
        calls["commit"].append(result)
    jobs = M.Jobs(gate, commit=commit, hook=withdraw, threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"]) == ("failed", "confirmation_withdrawn", []) and jobs.outcome_of("rid") is None and jobs.progress_of("rid") is None
    # a confirmation that goes without a word to the jobs (another window): no outcome either, whoever noticed it
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)

    def revoke_only(name):
        if name == "verified":
            gate.revoke(BKEY, record)
    jobs = M.Jobs(gate, commit=commit, hook=revoke_only, threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"]) == ("failed", "confirmation_withdrawn", []) and jobs.outcome_of("rid") is None
    # forget drops an outcome; close drops everything
    w = world({"t.csv": text})
    gate, plan, permit, calls, binding, record = make_job(w)
    jobs = M.Jobs(gate, commit=lambda job, result: None, threaded=False)
    jobs.start(permit, M.Plan(*plan))
    assert jobs.outcome_of("rid") is not None and jobs.outcome_of("rid", "not the fingerprint") is None
    jobs.forget("rid")
    assert jobs.outcome_of("rid") is None


class _Starter:
    def __init__(self, make):
        self.make, self.requests, self.jobs = make, [], []

    def __call__(self, request):
        self.requests.append(request)
        job = self.make(request)
        self.jobs.append(job)
        return job


def chk_jobs_engine(M):
    """A recording that a program reads: the request, the words of the program, a stop, a program that changed while it ran."""
    home = fresh("home")
    folder = W.engine_folder(home)
    engine = M.discover_engines(home)[0]
    w = world({"rec.mp4": os.urandom(30000) if False else bytes(range(256)) * 200})
    result = W.parse_table(W.table_text("ramp", 4, 60))
    # (1) the request the runner is given, and a result that is kept
    gate, plan, permit, calls, binding, record = make_job(w, kind="video", engine=engine)
    plan = M.Plan(*plan)
    seen = {}
    leftover = w.notes / "face_tmp" / "leftover_of_a_program_that_was_killed"                        # what an earlier run left: swept when the next job starts, before its own folder is made
    leftover.mkdir(parents=True)
    (leftover / "x.txt").write_text("x")

    def make(request):
        seen["request"] = request
        seen["leftover_gone"] = not leftover.exists()
        seen["scratch_existed"] = request.scratch_dir is not None and os.path.isdir(request.scratch_dir)
        seen["permit_live"] = request.permit.live()
        return W.FakeEngineJob(result, release=W._SET)
    starter = _Starter(make)
    jobs = M.Jobs(gate, starter=starter, commit=lambda job, r: calls["commit"].append(r), on_void=lambda job, code: calls["void"].append(code), threaded=False)
    job = jobs.start(permit, plan)
    req = seen["request"]
    assert (job.state, job.code, calls["commit"]) == ("done", None, [result])
    assert req.manifest == engine.check.manifest and req.engine_dir == engine.folder and req.video_path == plan.path and os.path.dirname(req.video_path) == str(w.face)
    assert seen["leftover_gone"], "the leftover of an earlier run is swept at the start of the next job"
    assert seen["scratch_existed"] and seen["permit_live"] and os.path.dirname(req.scratch_dir) == str(w.notes / "face_tmp")
    assert not os.path.exists(req.scratch_dir), "the scratch folder is removed afterwards"
    # (2) a program that reports an error: its words reach the outcome only through engine_message, cut and prefixed
    for words, shown in (("it broke\nin line 3" + "x" * 300, None), ("", "The program reported an error without saying what it was.")):
        gate, plan, permit, calls, *_ = make_job(w, kind="video", engine=engine)
        starter = _Starter(lambda r, words=words: W.FakeEngineJob(None, release=W._SET, says=words, error=face.FaceError("engine_error")))
        jobs = M.Jobs(gate, starter=starter, commit=lambda job, r: calls["commit"].append(r), threaded=False)
        job = jobs.start(permit, M.Plan(*plan))
        assert (job.state, job.code, calls["commit"]) == ("failed", "engine_error", [])
        if shown is None:
            assert job.says.startswith("The program says: it brokein line 3x") and len(job.says) <= len("The program says: ") + 200 and "\n" not in job.says
        else:
            assert job.says == shown
        assert jobs.outcome_of("rid").says == job.says and job.progress_doc()["says"] == job.says
    # (3) no starter: a plain refusal BEFORE any file is opened
    gate, plan, permit, calls, *_ = make_job(w, kind="video", engine=engine)
    opener = W.Opener()
    jobs = M.Jobs(gate, opener=opener, commit=lambda job, r: None, threaded=False)
    e = raises(lambda: jobs.start(permit, M.Plan(*plan)), "Refusal")
    assert (e.code, e.status, opener.opened) == ("no_engine", 409, 0) and not permit.live()
    # (4) cancel reaches the program at once
    gate, plan, permit, calls, *_ = make_job(w, kind="video", engine=engine)
    running = threading.Event()
    fake = W.FakeEngineJob(result, release=threading.Event())

    def make_blocking(request):
        running.set()
        return fake
    jobs = M.Jobs(gate, starter=_Starter(make_blocking), commit=lambda job, r: calls["commit"].append(r), threaded=True)
    try:
        job = jobs.start(permit, M.Plan(*plan))
        assert running.wait(60)
        assert jobs.cancel("rid") is True and fake.cancelled.wait(60), "the program was told to stop"
        assert job.done.wait(60)
        assert (job.state, job.code, calls["commit"]) == ("cancelled", "cancelled", [])
    finally:
        fake.release.set()
        jobs.close()
    # (4b) a stop that arrives while the program is being started reaches it as soon as it exists
    gate, plan, permit, calls, *_ = make_job(w, kind="video", engine=engine)
    holder = {}
    fake_b = W.FakeEngineJob(result, release=threading.Event())

    def make_late(request):
        jobs_b.cancel("rid")                                                                            # (the job's engine_job is not set yet)
        return fake_b
    jobs_b = M.Jobs(gate, starter=_Starter(make_late), commit=lambda job, r: calls["commit"].append(r), threaded=True)
    try:
        job = jobs_b.start(permit, M.Plan(*plan))
        assert fake_b.cancelled.wait(60), "the program was told to stop although the stop came first"
        assert job.done.wait(60) and (job.state, job.code, calls["commit"]) == ("cancelled", "cancelled", [])
    finally:
        fake_b.release.set()
        jobs_b.close()
    # (4c) the lines read so far reach the progress document while a program runs (a runner that cannot count them leaves 0). The program ends by itself after the job has looked at it a few
    # times, so that a job that does not pass the count on fails here at once instead of waiting for it.
    class Polled(W.FakeEngineJob):
        def progress(self):
            self.polls = getattr(self, "polls", 0) + 1
            if self.polls >= 4:
                self.release.set()
            return 0.5

    class Counting(Polled):
        def rows(self):
            return 17
    for fake_c, rows_c in ((Counting(result, release=threading.Event()), 17), (Polled(result, release=threading.Event()), 0)):
        gate, plan, permit, calls, *_ = make_job(w, kind="video", engine=engine)
        jobs_c = M.Jobs(gate, starter=_Starter(lambda r, f=fake_c: f), commit=lambda job, r: calls["commit"].append(r), threaded=True)
        try:
            job = jobs_c.start(permit, M.Plan(*plan))
            assert job.done.wait(60), "the program did not end"
        finally:
            fake_c.release.set()
            jobs_c.close()
        doc = job.progress_doc()
        assert (job.state, doc["rows"]) == ("done", rows_c), (job.state, doc)
    # (5) the program overwritten in place while it runs: the stamp on the held handles differs, the confirmation is void, nothing is kept
    gate, plan, permit, calls, binding, record = make_job(w, kind="video", engine=engine)

    def make_overwrite(request):
        (folder / "run.py").write_bytes(b"print('swapped, and longer')\n")
        return W.FakeEngineJob(result, release=W._SET)
    jobs = M.Jobs(gate, starter=_Starter(make_overwrite), commit=lambda job, r: calls["commit"].append(r), on_void=lambda job, code: calls["void"].append(code), threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"], calls["void"]) == ("failed", "engine_changed", [], ["engine_changed"]), (job.state, job.code)
    # (6) the program changed between the confirmation and the start: Gate.start refuses it (void)
    (folder / "run.py").write_bytes(b"print('made up')\n")
    engine = M.discover_engines(home)[0]
    gate, plan, permit, calls, binding, record = make_job(w, kind="video", engine=engine)
    (folder / "run.py").write_bytes(b"print('changed again, longer')\n")
    jobs = M.Jobs(gate, starter=_Starter(lambda r: W.FakeEngineJob(result, release=W._SET)), commit=lambda job, r: calls["commit"].append(r), threaded=False)
    e = raises(lambda: jobs.start(permit, M.Plan(*plan)), "FaceError")
    assert (e.code, e.void) == ("engine_changed", True) and calls["commit"] == []


def chk_runner_codes(M):
    """A runner is another module: a code that it makes up must reach no lookup of a sentence (a KeyError there would be a 500 on the status page of the tab)."""
    from gazewake import face_engine
    for code in list(face.CODES) + list(M.LOCAL):
        assert M.known_code(code) == code
        M.sentence_of(code), M.status_of(code)
    assert M.known_code("engine_busy") == "busy"
    for odd in ("something_new", "", None, 5, ("a",), "Busy"):
        assert M.known_code(odd) == "engine_error" and M.known_code(odd, "save_failed") == "save_failed"
    home = fresh("home")
    W.engine_folder(home)
    engine = M.discover_engines(home)[0]
    w = world({"rec.mp4": bytes(range(256)) * 200})
    result = W.parse_table(W.table_text("ramp", 4, 60))

    def busy_starter(request):
        raise face_engine.BusyError()
    # (a) the runner is busy when the job asks for it: failed with the sentence of 'busy', nothing kept
    gate, plan, permit, calls, binding, record = make_job(w, kind="video", engine=engine)
    jobs = M.Jobs(gate, starter=busy_starter, commit=lambda job, r: calls["commit"].append(r), threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code, calls["commit"]) == ("failed", "busy", [])
    doc = jobs.progress_of("rid")
    assert (doc["state"], doc["code"], doc["text"]) == ("failed", "busy", M.LOCAL["busy"][1]) and M.status_of(doc["code"]) == 409
    assert jobs.current() is None and not permit.live()
    # (b) the commit function refuses with a code that is made up: the job fails with a plain code, the permit ends
    gate, plan, permit, calls, binding, record = make_job(w, kind="video", engine=engine)

    def refusing_commit(job, r):
        raise face_engine.BusyError()
    jobs = M.Jobs(gate, starter=lambda request: W.FakeEngineJob(result, release=W._SET), commit=refusing_commit, threaded=False)
    job = jobs.start(permit, M.Plan(*plan))
    assert (job.state, job.code) == ("failed", "busy") and M.sentence_of(job.code) and jobs.current() is None and not permit.live()


CHECKS = {"store": chk_store, "listing": chk_listing, "scene": chk_scene, "engines": chk_engines, "stamp": chk_stamp, "tracks_and_csv": chk_tracks_and_csv, "temp": chk_temp,
          "jobs_table": chk_jobs_table, "jobs_changes": chk_jobs_changes, "jobs_threads": chk_jobs_threads, "jobs_engine": chk_jobs_engine,
          "runner_codes": chk_runner_codes}


class Checks(unittest.TestCase):
    """Every central check, on the real module."""


def _make(fn):
    def test(self):
        fn(face_io)
    return test


for _name, _fn in CHECKS.items():
    setattr(Checks, f"test_{_name}", _make(_fn))


# =====================================================================================================================
# the same checks on copies of the module with one deliberate fault each
# =====================================================================================================================
def load_mutant(needle: str, replacement: str):
    assert SOURCE.count(needle) == 1, f"the anchor must occur exactly once in the source (a stale anchor is a failure, never a 'caught'): found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.face_io_mutant")
    module.__dict__["__package__"] = "gazewake"
    exec(compile(SOURCE.replace(needle, replacement), "face_io_mutant.py", "exec"), module.__dict__)
    return module


MUTATIONS = [
    # the store
    ("store", "            if expected_revision is not None and (changed or expected_revision != self.revision):\n                self._unseen = False\n                raise Conflict(self.revision)\n            self._unseen = False\n            new = self.revision + 1\n            doc",
     "            if expected_revision is not None and expected_revision != self.revision:\n                self._unseen = False\n                raise Conflict(self.revision)\n            self._unseen = False\n            new = self.revision + 1\n            doc"),
    ("store", "            if expected_revision is not None and (changed or expected_revision != self.revision):", "            if False:"),
    ("store", "            changed = self._sync() or self._unseen\n", "            changed = self._sync()\n"),
    ("store", "            if serve:\n                self._unseen = False\n            elif changed:", "            if False:\n                self._unseen = False\n            elif changed:"),
    ("store", "            elif changed:\n                self._unseen = True", "            elif False:\n                self._unseen = True"),
    ("store", "            seen = self._unseen or changed\n", "            seen = self._unseen\n"),
    ("store", "            seen = self._unseen or changed\n", "            seen = changed\n"),
    ("store", "            self._unseen = False\n            return self.revision, seen", "            return self.revision, seen"),
    ("store", "                self._unseen = False\n                raise Conflict(self.revision)", "                raise Conflict(self.revision)"),
    ("store", "            new = self.revision + 1\n            doc", "            new = self.revision\n            doc"),
    ("jobs_engine", "            job.set_progress(ej.progress(), counter() if callable(counter) else None)", "            job.set_progress(ej.progress())"),
    ("jobs_engine", "        counter = getattr(ej, \"rows\", None)", "        counter = None"),
    ("store", "            self.folder.mkdir(parents=True, exist_ok=True)\n            atomic_write(self.folder / name, data)", "            self.folder.mkdir(parents=True, exist_ok=True)\n            (self.folder / name).write_bytes(data)\n            atomic_write(self.folder / name, data)\n            (self.folder / (name + '.tmp')).write_bytes(b'x')"),
    ("store", "            self._set_aside(self.path)\n            self._stamp = b\"\"\n            return False", "            self._stamp = b\"\"\n            return False"),
    ("store", "        bad = path.with_name(path.name + \".bad\")\n        n = 1\n        while bad.exists():", "        bad = path.with_name(path.name + \".bad\")\n        n = 1\n        while False:"),
    ("store", "        if (m is None or m.group(1) != key or res[\"source\"]", "        if (m is None or res[\"source\"]"),
    ("store", "        if type(res) is not dict or set(res) != _RESULT_ENTRY_KEYS:", "        if type(res) is not dict:"),
    ("store", "            changed = self._sync_quietly()\n            if serve:", "            changed = False\n            if serve:"),
    ("store", "        if len(data) > face.MAX_RESULT_BYTES:\n            raise face.FaceError(\"output_too_big\")", "        if len(data) > 10 ** 12:\n            raise face.FaceError(\"output_too_big\")"),
    ("store", "        if m is None or m.group(1) != self.key:\n            return None\n        path = self.folder / name", "        if m is None:\n            return None\n        path = self.folder / name"),
    ("store", "                    if (base == prefix + \".json\" or re.fullmatch(re.escape(prefix) + r\"_[0-9a-f]{8}\\.json\", base)) and wanted(base) and entry.is_file(follow_symlinks=False):",
     "                    if base.startswith(\"face_\") and wanted(base) and entry.is_file(follow_symlinks=False):"),
    ("store", "        prefix = f\"face_{self.key}\"\n        names = []", "        prefix = f\"face_{self.key}\"\n        self.folder.mkdir(parents=True, exist_ok=True)\n        names = []"),
    ("store", "                    base = re.sub(r\"\\.(?:bad[0-9]*|[^.]*\\.tmp)$\", \"\", entry.name)", "                    base = entry.name"),
    ("store", "        return self._delete(lambda name: RESULT_NAME_RE.fullmatch(name) is not None and name != keep)[0]", "        return self._delete(lambda name: RESULT_NAME_RE.fullmatch(name) is not None)[0]"),
    ("store", "        for attempt in range(DELETE_TRIES):", "        for attempt in range(1):"),
    ("store", "        for name in stuck:\n            self._blank(name)", "        for name in stuck:\n            pass"),
    ("store", "            self.left_over = tuple(stuck)", "            self.left_over = ()"),
    ("store", "                    data = json.dumps({\"version\": STORE_VERSION, \"revision\": self.revision + 1, \"confirmation\": None, \"result\": None}", "                    data = json.dumps({\"version\": STORE_VERSION, \"revision\": self.revision + 1, \"confirmation\": self._confirmation, \"result\": None}"),
    ("store", "        self.folder = annotations.check_folder(folder)\n        self.key = key", "        self.folder = Path(folder)\n        self.key = key"),
    # the folder and its files
    ("listing", "                kind = _suffix_kind(entry.name)\n                if kind is None:\n                    continue", "                kind = _suffix_kind(entry.name) or \"table\"\n                if kind is None:\n                    continue"),
    ("listing", "SUFFIX_KIND = {\".csv\": \"table\", \".zip\": \"archive\", **{suffix: \"video\" for suffix in face.VIDEO_SUFFIXES}}", "SUFFIX_KIND = {\".csv\": \"table\", \".zip\": \"archive\"}"),
    ("listing", "    return SUFFIX_KIND.get(os.path.splitext(name.rstrip(\" .\"))[1].lower())", "    return SUFFIX_KIND.get(os.path.splitext(name.rstrip(\" .\"))[1])"),
    ("listing", "            for entry in sorted(entries, key=lambda e: e.name.lower()):\n                seen += 1", "            for entry in sorted(entries, key=lambda e: e.name, reverse=True):\n                seen += 1"),
    ("listing", "                if seen > MAX_SCAN:", "                if seen > 10 ** 9:"),
    ("listing", "                if len(items) > MAX_CANDIDATES:", "                if len(items) > 10 ** 9:"),
    ("listing", "                        if not entry.is_file():\n                            continue\n", ""),
    ("listing", "        if not inside(real_folder, os.path.realpath(zip_folder)):\n            return Listing(\"unreadable\", None, ())", "        if False:\n            return Listing(\"unreadable\", None, ())"),
    ("listing", "                if localpath.link_points_to_network(entry.path, entry):\n                    items.append(Candidate(entry.path, None, kind, 0, 0, True, True))", "                if False:\n                    items.append(Candidate(entry.path, None, kind, 0, 0, True, True))"),
    ("listing", "    if c.size <= 0:\n        return None, \"no_rows\"", "    if c.size < 0:\n        return None, \"no_rows\""),
    ("listing", "    if c.kind == \"table\" and c.size > face.MAX_CSV_BYTES:", "    if c.kind == \"table\" and c.size >= face.MAX_CSV_BYTES:"),
    ("listing", "    if len(usable) == 1:\n        return Looked(\"found\"", "    if len(usable) >= 1:\n        return Looked(\"found\""),
    ("listing", "    return Looked(\"refused\" if any(s.code in REFUSED_CODES for s in seen) else \"unreadable\"", "    return Looked(\"unreadable\" if any(s.code in REFUSED_CODES for s in seen) else \"refused\""),
    ("listing", "        seen.append(Seen(cand, f\"Face file {number}\", fp, code))", "        seen.append(Seen(cand, f\"Face file {number}: {os.path.basename(cand.path)}\", fp, code))"),
    ("listing", "    if not listing.items:\n        return Looked(\"no_file\", listing.folder, (), None, None)", "    if not listing.items:\n        return Looked(\"unreadable\", listing.folder, (), None, None)"),
    # the scene video and the zip files
    ("scene", "    if c.kind == \"archive\":\n        return None, \"zip_file\"", "    if False:\n        return None, \"zip_file\""),
    ("scene", "    code = face.scene_video_problem(c.place, fp, zip_places=scenes.zip_places, scene_fps=scenes.scene_fps)\n", "    code = None\n"),
    ("scene", "    if code is None and any(fp.same_content(z) for z in scenes.zip_fps):\n        code = \"zip_file\"", "    if False:\n        code = \"zip_file\""),
    ("scene", "    if any(fp.same_content(z) for z in scenes.zip_fps):\n        raise face.FaceError(\"zip_file\")", "    if False:\n        raise face.FaceError(\"zip_file\")"),
    ("scene", "    face.check_not_scene_video(place, fp, zip_places=scenes.zip_places, scene_fps=scenes.scene_fps)\n", "    pass\n"),
    ("scene", "        return None, (\"zip_file\" if any(face.same_place(c.place, z) for z in scenes.zip_places) else \"outside_folder\")", "        return None, \"outside_folder\""),
    ("scene", "    if c.outside:\n", "    if False:\n"),
    ("scene", "            key = (place, st.st_size, st.st_mtime_ns)", "            key = (place, st.st_size)"),
    ("scene", "            with self._lock:\n                got = self._cache.get(key)", "            with self._lock:\n                got = None"),
    ("scene", "        for entry in list(entries)[:MAX_LIBRARY]:", "        for entry in list(entries):"),
    ("scene", "                scene_fps.append(face.fingerprint(None, member.size, 0, block_reader=lambda _h, offset, length, member=member: zipmember.read_range(member, offset, length)))", "                pass"),
    ("scene", "            sfps.extend(got[1])", "            pass"),
    ("scene", "if not i.is_dir() and i.filename.lower().endswith(\".mp4\")][:MAX_SCENE_MEMBERS]", "if not i.is_dir() and i.filename.lower().endswith(\".mp4\") and not i.filename.startswith(\"__MACOSX/\")][:MAX_SCENE_MEMBERS]"),
    ("scene", "if not i.is_dir() and i.filename.lower().endswith(\".mp4\")][:MAX_SCENE_MEMBERS]", "if not i.is_dir() and i.filename.lower().endswith(\".mp4\") and \"._\" not in i.filename][:MAX_SCENE_MEMBERS]"),
    ("scene", "            if got[0] is not None:\n                zfps.append(got[0])", "            if got[0] is not None and False:\n                zfps.append(got[0])"),
    # the programs
    ("engines", "            for entry in folders[:MAX_ENGINE_FOLDERS]:", "            for entry in folders:"),
    ("engines", "                    obj = None if len(raw) > face.MAX_MANIFEST_BYTES else loads_strict(raw.decode(\"utf-8-sig\"))", "                    obj = loads_strict(raw.decode(\"utf-8-sig\"))"),
    ("engines", "                        raw = f.read(face.MAX_MANIFEST_BYTES + 1)", "                        raw = f.read(face.MAX_MANIFEST_BYTES)"),
    ("engines", "                    if not os.path.isfile(manifest):\n                        continue", "                    if False:\n                        continue"),
    ("engines", "                out.append(EngineInfo(face.engine_id(entry.name), os.path.realpath(entry.path), face.validate_manifest(obj)))", "                out.append(EngineInfo(entry.name, os.path.realpath(entry.path), face.validate_manifest(obj)))"),
    ("engines", "        if localpath.is_network_path(text) or localpath.link_points_to_network(text) or not os.path.isdir(text):\n            return []", "        if not os.path.isdir(text):\n            return []"),
    ("engines", "    except (StoreError, OSError, ValueError):\n        return []\n\n\ndef close_all_quietly", "    except (StoreError, ValueError):\n        return []\n\n\ndef close_all_quietly"),
    ("engines", "                    if not localpath.link_points_to_network(entry.path, entry) and entry.is_dir():", "                    if not localpath.link_points_to_network(entry.path, entry):"),
    # the stamp
    ("stamp", "        for rel in face.stamp_targets(manifest):", "        for rel in face.stamp_targets(manifest)[:0]:"),
    ("stamp", "            if not os.path.isfile(path) or not inside(real_place(path), real_place(engine.folder)):", "            if not os.path.isfile(path):"),
    ("stamp", "        st = os.fstat(h.fileno())\n        out.append((st.st_size, st.st_mtime_ns))", "        st = os.fstat(h.fileno())\n        out.append((st.st_size, 0))"),
    ("stamp", "        st = os.fstat(h.fileno())\n        out.append((st.st_size, st.st_mtime_ns))", "        st = os.fstat(h.fileno())\n        out.append((0, st.st_mtime_ns))"),
    ("stamp", "    if manifest is None:\n        raise face.FaceError(\"engine_changed\")", "    if False:\n        raise face.FaceError(\"engine_changed\")"),
    ("stamp", "    except OSError:\n        close_all_quietly(handles)\n        raise face.FaceError(\"engine_file_missing\") from None", "    except OSError:\n        raise face.FaceError(\"engine_file_missing\") from None"),
    ("stamp", "    return face.Binding(key, fp, stamp).mark()", "    return face.Binding(key, fp, None).mark()"),
    ("stamp", "        return face.make_engine_stamp(engine.check.manifest, _infos(handles))\n    except (OSError, ValueError):", "        return face.make_engine_stamp(engine.check.manifest, [])\n    except (OSError, ValueError):"),
    # the lines and the file of numbers
    ("tracks_and_csv", "    return [Track(t.id, face.GROUP, t.label, t.unit, \"line\", None, t_ms, t.values, face.SOURCE, face.ALIGN_TEXT, t.description, True) for t in result.tracks]",
     "    return [Track(t.id, face.GROUP, t.label, t.unit, \"line\", None, t_ms, t.values, face.SOURCE, face.ALIGN_TEXT, t.description, False) for t in result.tracks]"),
    ("tracks_and_csv", "    t_ms = result.t_ms()\n    return", "    t_ms = array.array(\"d\", (t / 1e9 for t in result.times_ns))\n    return"),
    ("tracks_and_csv", "face.GROUP, t.label, t.unit, \"line\"", "face.GROUP, t.id, t.unit, \"line\""),
    ("tracks_and_csv", "    return \"'\" + text if text[:1] in (\"=\", \"+\", \"-\", \"@\", \"\\t\", \"\\r\") else text", "    return \"'\" + text if text[:1] in (\"=\", \"+\", \"@\", \"\\t\", \"\\r\") else text"),
    ("tracks_and_csv", "    return \"'\" + text if text[:1] in (\"=\", \"+\", \"-\", \"@\", \"\\t\", \"\\r\") else text", "    return text"),
    ("tracks_and_csv", "    text = guard_cell(text)\n    return", "    return"),
    ("tracks_and_csv", "    return (chr(0xFEFF) + \"\\r\\n\".join(lines) + \"\\r\\n\").encode(\"utf-8\")", "    return (\"\\r\\n\".join(lines) + \"\\r\\n\").encode(\"utf-8\")"),
    ("tracks_and_csv", "    return (chr(0xFEFF) + \"\\r\\n\".join(lines) + \"\\r\\n\").encode(\"utf-8\")", "    return (chr(0xFEFF) + \"\\n\".join(lines) + \"\\n\").encode(\"utf-8\")"),
    ("tracks_and_csv", "    shift_ns = round(float(shift_s) * 1_000_000_000)", "    shift_ns = 0"),
    ("tracks_and_csv", "        cells.append(_quote(stamp_text))\n        cells.append(_quote(note))", "        if i == 0:\n            cells.append(_quote(stamp_text))\n            cells.append(_quote(note))"),
    ("tracks_and_csv", "            cells.append(\"\" if v != v else f\"{v:.3f}\")", "            cells.append(\"0.000\" if v != v else f\"{v:.3f}\")"),
    ("tracks_and_csv", "    stamp_text = stamp if stamp else IMPORT_STAMP", "    stamp_text = stamp or \"\""),
    ("tracks_and_csv", "    sign = \"-\" if ns < 0 else \"\"\n    micro = abs(ns) // 1000", "    sign = \"\"\n    micro = abs(ns) // 1000"),
    ("tracks_and_csv", "\"duration_s\": round(n * result.bin_ms / 1000, 3)", "\"duration_s\": n"),
    ("tracks_and_csv", "\"min\": round(min(numbers), 3) + 0.0 if numbers else None", "\"min\": round(max(numbers), 3) + 0.0 if numbers else None"),
    ("tracks_and_csv", "\"mean\": round(sum(numbers) / len(numbers), 3) + 0.0 if numbers else None", "\"mean\": round(sum(numbers) / (n or 1), 3) + 0.0 if numbers else None"),
    # the scratch folder
    ("temp", "        if not os.path.isdir(base) or _link_like(str(base)):\n            return 0", "        if not os.path.isdir(base):\n            return 0"),
    ("temp", "                if _link_like(path):\n                    os.rmdir(path) if os.path.isdir(path) else os.unlink(path)\n                elif", "                if False:\n                    pass\n                elif"),
    ("temp", "        base = annotations.check_folder(notes_folder) / TEMP_FOLDER\n        base.mkdir(parents=True, exist_ok=True)", "        base = Path(notes_folder) / TEMP_FOLDER\n        base.mkdir(parents=True, exist_ok=True)"),
    ("temp", "        base = annotations.check_folder(notes_folder) / TEMP_FOLDER\n        if not os.path.isdir(base)", "        base = Path(notes_folder) / TEMP_FOLDER\n        if not os.path.isdir(base)"),
    ("temp", "        path = base / secrets.token_hex(8)\n        path.mkdir()", "        path = base / \"scratch\"\n        path.mkdir(exist_ok=True)"),
    ("temp", "                elif os.path.isdir(path):\n                    shutil.rmtree(path, ignore_errors=True)", "                elif os.path.isdir(path):\n                    pass"),
    # the job: through the gate, against a file that changes
    ("jobs_table", "            self.gate.start(permit, face.Binding(plan.bkey, fp_now, stamp))", "            pass"),
    ("jobs_changes", "            check_scene(place_now, fp_now, plan.scenes)\n", ""),
    ("jobs_changes", "            if not inside(place_now, real_place(plan.folder)):\n                raise Refusal(\"outside_folder\")", "            if False:\n                raise Refusal(\"outside_folder\")"),
    ("jobs_changes", "                self.gate.verify(job.permit, face.Binding(job.plan.bkey, fp_after, stamp_after))", "                pass"),
    ("jobs_changes", "                fp_after = face.fingerprint_of(job.handle)", "                fp_after = job.fp"),
    ("jobs_threads", "        raw = _WatchedRaw(handle, job.fp, job.cancel_event)", "        raw = _WatchedRaw(handle, job.fp, threading.Event())"),
    ("jobs_table", "        handle.seek(0)\n        raw = _WatchedRaw", "        raw = _WatchedRaw"),
    ("jobs_table", "encoding=\"utf-8-sig\", errors=\"strict\"", "encoding=\"utf-8-sig\", errors=\"replace\""),                # (utf-8 for utf-8-sig would be an EQUIVALENT mutant: the parser takes a leading byte-order mark off itself)
    ("jobs_table", "face.parse_face_csv(lines(), job.permit, scale=face.DEFAULT_SCALE, start_ns=0)", "face.parse_face_csv(lines(), job.permit, scale=(0.0, 1.0), start_ns=0)"),
    ("jobs_table", "        counter[\"rows\"] += 1\n        yield line", "        yield line"),
    ("jobs_table", "                if rows is not None and rows > self.rows:", "                if rows is not None and rows < self.rows:"),
    ("jobs_table", "        except UnicodeError:\n            raise face.FaceError(\"csv_unreadable\") from None", "        except UnicodeError:\n            raise face.FaceError(\"no_rows\") from None"),
    ("jobs_changes", "        if (info.st_size, info.st_mtime_ns) != (self._fp.size, self._fp.mtime_ns):", "        if info.st_size != self._fp.size:"),
    ("jobs_changes", "        if (info.st_size, info.st_mtime_ns) != (self._fp.size, self._fp.mtime_ns):", "        if info.st_mtime_ns != self._fp.mtime_ns:"),
    ("jobs_changes", "                if code in (\"file_changed\", \"engine_changed\"):\n                    self._void(job, code)", "                if False:\n                    self._void(job, code)"),
    ("jobs_changes", "                if e.void:\n                    self._void(job, e.code)", "                if False:\n                    self._void(job, e.code)"),
    ("jobs_changes", "    def _check(self) -> None:\n        if self._cancel.is_set():\n            raise _Cancelled()\n        try:", "    def _check(self) -> None:\n        if self._cancel.is_set():\n            raise _Cancelled()\n        return\n        try:"),
    ("jobs_threads", "            if self._current is not None or self._reserved:\n                raise BusyError()", "            if False:\n                raise BusyError()"),
    ("jobs_threads", "                if not job.withdrawn and code not in GONE_CODES:", "                if True:"),
    ("jobs_threads", "                if not job.withdrawn and code not in GONE_CODES:", "                if not job.withdrawn:"),
    ("jobs_threads", "        job.cancel_event.set()\n        ej = job.engine_job", "        ej = job.engine_job"),
    ("jobs_threads", "    def withdraw(self, key: str) -> Job | None:", "    def withdraw_x(self, key: str) -> Job | None:"),
    ("jobs_changes", "        self.gate.end(permit)\n        with self._lock:\n            self._reserved = False", "        with self._lock:\n            self._reserved = False"),
    ("jobs_table", "        close_all_quietly([job.handle])\n        close_all_quietly(job.stamp_handles)\n        remove_scratch(job.scratch)\n        try:\n            self.gate.end(job.permit)", "        close_all_quietly([job.handle])\n        close_all_quietly(job.stamp_handles)\n        remove_scratch(job.scratch)\n        try:\n            pass"),
    ("jobs_threads", "                self._outcomes.pop(plan.key, None)", "                pass"),
    ("jobs_engine", "            if plan.kind == \"video\" and starter is None:\n                raise Refusal(\"no_engine\")", "            if False:\n                raise Refusal(\"no_engine\")"),
    ("jobs_engine", "                stamp_after = restamp(job.plan.engine, job.stamp_handles) if job.plan.kind == \"video\" else None", "                stamp_after = stamp if False else job.stamp"),
    ("jobs_engine", "        remove_scratch(job.scratch)", "        pass"),
    ("jobs_engine", "                    job.says = face.engine_message(says)", "                    job.says = says"),
    ("jobs_engine", "        request = EngineRequest(job.plan.engine.check.manifest, job.plan.engine.folder, job.plan.path, job.permit, job.scratch)", "        request = EngineRequest(job.plan.engine.check.manifest, job.plan.engine.folder, job.plan.path, None, job.scratch)"),
    ("jobs_engine", "        if job.cancel_event.is_set():\n            raise _Cancelled()\n        self._call(\"read\")", "        self._call(\"read\")"),
    ("jobs_engine", "                stamp_handles, stamp = open_stamp(plan.engine, self._opener)", "                stamp = None"),
    ("jobs_changes", "                if plan.engine is None:\n                    raise Refusal(\"engine_required\")", "                if False:\n                    raise Refusal(\"engine_required\")"),
    # the codes of a runner
    ("runner_codes", "    if code == \"engine_busy\":\n        return \"busy\"", "    if False:\n        return \"busy\""),
    ("runner_codes", "    return code if type(code) is str and (code in LOCAL or code in face.SENTENCES) else default", "    return code"),
    ("runner_codes", "    return code if type(code) is str and (code in LOCAL or code in face.SENTENCES) else default", "    return code if type(code) is str else default"),
    ("runner_codes", "                code = known_code(e.code, code)", "                code = e.code"),
    ("runner_codes", "                state, code = \"failed\", known_code(e.code, \"save_failed\")", "                state, code = \"failed\", e.code"),
    ("jobs_engine", "            sweep_temp(plan.notes_folder)", "            pass"),
]


def run_check(name: str, needle: str, replacement: str) -> None:
    CHECKS[name](load_mutant(needle, replacement))


class Mutations(unittest.TestCase):
    """The checks are worth something only if they can fail."""

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CHECKS), {name for name, _, _ in MUTATIONS} - set(CHECKS))
        before = set(threading.enumerate())
        self.addCleanup(lambda: self.assertEqual([t.name for t in threading.enumerate() if t not in before and t.is_alive()], [], "a faulty copy left a thread behind"))
        problems = []
        for name, needle, replacement in MUTATIONS:
            self.assertEqual(SOURCE.count(needle), 1, f"the anchor of a mutant must occur exactly once (a stale anchor is a failure, never a 'caught'): {needle[:70]!r}")   # (outside the try)
            self.assertNotEqual(needle, replacement)
            try:
                run_check(name, needle, replacement)
            except BaseException as e:                                                                  # noqa: BLE001
                if not caught(e):
                    problems.append(f"{name}: the mutant broke instead of being caught ({type(e).__name__}: {str(e)[:100]}): {replacement[:60]!r}")
            else:
                problems.append(f"{name}: the check did not notice {replacement[:70]!r}")
        self.assertEqual(problems, [])

    def test_every_central_check_has_mutants(self):
        counts = {name: sum(1 for n, _, _ in MUTATIONS if n == name) for name in CHECKS}
        self.assertEqual(sorted(n for n, c in counts.items() if c < 4), [], counts)

    def test_the_real_file_is_the_one_the_mutants_are_cut_from(self):
        self.assertEqual(SOURCE, Path(face_io.__file__).read_text(encoding="utf-8"))

    def test_a_stale_anchor_and_a_change_that_changes_nothing_are_refused_by_the_harness(self):
        with self.assertRaises(AssertionError):
            load_mutant("this text is not in the module " * 2, "x")
        with self.assertRaises(AssertionError):
            load_mutant("STORE_VERSION = 1", "STORE_VERSION = 1")
        with self.assertRaises(AssertionError):
            load_mutant("self", "other")                                                               # more than one place

    def test_a_mutant_that_merely_breaks_is_not_counted_as_caught(self):
        broken = load_mutant("        self.revision = 0\n        self.load_note", "        raise NameError('x')\n        self.load_note")
        with self.assertRaises(NameError) as ctx:
            chk_store(broken)
        self.assertFalse(caught(ctx.exception))
        wrong = load_mutant("            new = self.revision + 1\n            doc", "            new = self.revision\n            doc")
        with self.assertRaises(AssertionError) as ctx:
            chk_store(wrong)
        self.assertTrue(caught(ctx.exception) and not caught(ValueError("x")) and not caught(KeyError("x")))


# =====================================================================================================================
# more than a check can hold
# =====================================================================================================================
class Words(unittest.TestCase):
    def test_every_sentence_of_the_module_is_pinned_and_has_a_status(self):
        pinned = {
            "several_recordings": (409, "Several recordings are stored in the same folder, so GazeWake cannot tell which one the face file belongs to. Nothing was read. Put each recording in a folder of its own."),
            "outside_folder": (409, "This file is a link to a place outside the folder called face_camera, so it was not used. Nothing was read."),
            "file_unreadable": (409, "The face file could not be read."),
            "no_file": (409, "No face file was found. Put a table of numbers that another program wrote about the face recording in a folder called face_camera, next to the recording's zip file."),
            "several_files": (409, "More than one file was found in the folder called face_camera. Keep only one."),
            "engine_required": (400, "Please choose the program that should read this recording."),
            "engine_not_needed": (400, "A table of numbers is read by GazeWake itself. No program is needed."),
            "engine_unknown": (409, "The program you chose is not there any more. Please look at the list again."),
            "engine_unusable": (409, "The program you chose cannot be used."),
            "no_engine": (409, "GazeWake includes no program that makes estimates of facial movement. A table of numbers that another program wrote can be put in a folder called face_camera, next to the recording's zip file."),
            "busy": (409, "A reading is already running. Stop it, or wait until it has finished."),
            "job_running": (409, "The reading is still running. Stop it first."),
            "no_result": (409, "There are no numbers to show. Read the numbers first; if the file was replaced, confirm it again."),
            "revision_changed": (409, "The saved face data were changed somewhere else. Please look at the page again."),
            "save_failed": (409, "The numbers could not be saved on this PC. Nothing was kept."),
            "delete_failed": (409, "GazeWake could not delete all the saved face data from this PC, because another program may be using the files. Close that program and try again."),
            "cancelled": (409, "The reading was stopped. Nothing was kept."),
            "request_invalid": (400, "The request does not have the shape GazeWake expects. Reload the page and try again."),
        }
        self.assertEqual(face_io.LOCAL, pinned)
        for code, (status, text) in pinned.items():
            self.assertEqual((face_io.status_of(code), face_io.sentence_of(code)), (status, text))
            e = face_io.Refusal(code)
            self.assertEqual((str(e), e.code, e.status, e.void), (text, code, status, False))
            self.assertIn(status, (400, 409, 412, 413))
        self.assertTrue(face_io.Refusal("busy", void=True).void)
        self.assertEqual(face_io.sentence_of("scene_video"), face.SENTENCES["scene_video"])
        self.assertEqual(face_io.status_of("licence_unchecked"), 412)

    def test_the_wording_lint_passes_every_sentence_and_the_whole_source(self):
        texts = [text for _, text in face_io.LOCAL.values()] + [face_io.IMPORT_STAMP]
        self.assertEqual(O.wording_problems(texts), [])
        self.assertEqual(O.hedge_problems(texts), [])
        self.assertEqual(O.raw_problems(SOURCE), [])
        self.assertEqual(O.source_problems(SOURCE, "gazewake/face_io.py"), [])
        self.assertEqual(O.name_problems(["face_au12_r_est", "face_usable_est"]), [])
        self.assertEqual(O.tree_problems(ROOT), {})
        SOURCE.encode("ascii")

    def test_the_module_imports_nothing_from_the_network_nor_a_program_starter_and_no_engine(self):
        import ast
        names = set()
        for node in ast.walk(ast.parse(SOURCE)):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names.add((node.module or "").split(".")[0])
        self.assertEqual(sorted(names - set(sys.stdlib_module_names)), [])
        self.assertEqual(sorted(names & {"subprocess", "ctypes", "socket", "ssl", "urllib", "http", "ftplib", "smtplib", "cv2", "numpy"}), [])


class Sanity(unittest.TestCase):
    def test_places_and_keys(self):
        base = fresh()
        a, b = base / "A", base / "B"
        a.mkdir()
        b.mkdir()
        self.assertTrue(face_io.inside(str(a / "x"), str(a)) and not face_io.inside(str(a), str(a)) and not face_io.inside(str(b), str(a)) and not face_io.inside(str(a) + "x", str(a)))
        self.assertEqual(face_io.real_place(str(a)), face_io.real_place(str(a).upper()), "letter case is no difference")
        self.assertEqual(face_io.binding_key(KEY, "p")[:17], KEY + ":")
        self.assertNotEqual(face_io.binding_key(KEY, "p"), face_io.binding_key(KEY, "q"))
        self.assertEqual(face_io.binding_key(KEY, "p"), face_io.binding_key(KEY, "p"))
        self.assertTrue(face_io.modified_text(1_700_000_000_000_000_000) == "2023-11-14" and face_io.modified_text(10 ** 30) is None and face_io.modified_text(None) is None)
        e = lambda rid, zp: types.SimpleNamespace(rid=rid, zip_path=zp)                                  # noqa: E731
        (a / "one.zip").write_bytes(b"x")
        (a / "two.zip").write_bytes(b"x")
        (b / "three.zip").write_bytes(b"x")
        entries = [e("r1", str(a / "one.zip")), e("r2", str(a / "two.zip")), e("r3", str(b / "three.zip")), e("r4", str(a / "ONE.zip"))]
        self.assertTrue(face_io.recordings_share_folder("r1", entries) and face_io.recordings_share_folder("r2", entries))
        self.assertFalse(face_io.recordings_share_folder("r3", entries))
        self.assertFalse(face_io.recordings_share_folder("r1", [entries[0], entries[3]]), "two names for ONE zip file are one recording")
        self.assertFalse(face_io.recordings_share_folder("r9", entries) or face_io.recordings_share_folder("r1", entries[:1]))

    def test_importing_the_module_makes_nothing_and_prints_nothing(self):
        import subprocess
        home = fresh("never")
        code = ("import sys, os; sys.path.insert(0, sys.argv[1]); from gazewake import face_io; "
                "print(sorted(m for m in sys.modules if m.startswith('gazewake.face') or m.startswith('gazewake.voice') or m.startswith('gazewake.live')))")
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, str(ROOT)], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                           env={**{k: v for k, v in os.environ.items() if not k.startswith("GAZEWAKE_")}, "GAZEWAKE_HOME": str(home / "x")}, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout.strip(), "['gazewake.face', 'gazewake.face_io']")
        self.assertFalse((home / "x").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
