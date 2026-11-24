"""Tests of the save lock of the annotation store (gazewake/annotations.py: SaveLock, held by AnnotationStore.replace from "look at the file" to "the new file is in
place"). Standard library only; every note in here is made up and lives in a throw-away folder.

What is proved, and how:
  * TWO REAL PROCESSES, RELEASED TOGETHER. Two separate Python processes hold a store on one folder at one revision. For 100 rounds both are armed, then released by the
    appearance of one file (both spin on it, so they start within microseconds of each other), and each adds its own mark with replace(expected_revision=...) and, when it
    gets Conflict, takes the new content over and adds its mark again (what the browser viewer and the Qt window do). Afterwards no mark is missing from the file and the
    revision counts the 2 saves of every round. Without the lock the second write replaces the first without a Conflict and a mark is lost.
  * A LOCK THAT BELONGS TO A DEAD PROCESS IS GONE. A child process stops inside replace (it holds the lock), a second save gives up with one plain sentence after the
    (here tiny) wait, the child is killed, and the same save then goes through.
  * READS TAKE NO LOCK; the folder holds nothing but the notes between two saves (the lock file is made for a save and removed after it; a leftover of a crash is removed too).
  * The Unix way of locking (flock plus the check that the file locked is still the one at the path) is run here with a stand-in for fcntl that locks through msvcrt.

Run:  python -I -B -X utf8 tests/test_annotations_lock.py        (the rounds can be changed with GAZEWAKE_LOCK_ROUNDS, default 100)
"""
import contextlib
import errno
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                                  # the isolated mode (-I) does not add the repository to the import path

ROUNDS = int(os.environ.get("GAZEWAKE_LOCK_ROUNDS", "100"))
ANSWER_S = 60.0                                                  # a child that does not answer within this time has hung: a failure, never waited out


def mark(ident: str, t0: float = 0.0, label: str = "") -> dict:
    return {"id": ident, "lane": "Annotation", "label": label or ident, "t0_ms": t0, "t1_ms": None, "note": "", "created": "2026-01-01T00:00:00.000Z"}


# ------------------------------------------------------------------------------------------------------------------------------ the child processes
def worker_main(root: str, folder: str, key: str, name: str, gate: str) -> None:
    """Child 1: waits for 'prep' (look at the file), 'go N' (arm, spin on the file gate/goN, then add the mark `name`N) and 'quit'. Answers with one line each."""
    sys.path.insert(0, root)
    from gazewake import annotations as an
    store = an.AnnotationStore(folder, key)
    items, revision = [], 0

    def say(text: str) -> None:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        cmd = line.split()
        if cmd[0] == "prep":
            store.refresh()
            items, revision = store.items(), store.revision
            say(f"ready {revision}")
        elif cmd[0] == "go":
            n = int(cmd[1])
            gofile = os.path.join(gate, f"go{n}")
            mine = mark(f"{name}{n}", 1000.0 * n)
            say("armed")
            spin_until = time.monotonic() + ANSWER_S
            while not os.path.exists(gofile):                    # no sleep: both children leave this loop within microseconds of each other
                if time.monotonic() > spin_until:
                    sys.exit(3)
            conflicts = 0
            while True:
                try:
                    store.replace([*items, mine], expected_revision=revision)
                    break
                except an.Conflict:
                    conflicts += 1
                    doc = store.document()                       # the other window's content
                    revision, items = doc["revision"], [a for a in doc["items"] if a["id"] != mine["id"]]
                    if conflicts > 20:
                        say(f"gave-up {conflicts}")
                        sys.exit(4)
            say(f"done {conflicts}")
        elif cmd[0] == "quit":
            break


def holder_main(root: str, folder: str, key: str) -> None:
    """Child 2: a save that stops inside replace, after the lock was taken and before anything is written, and stays there until it is killed."""
    sys.path.insert(0, root)
    from gazewake import annotations as an
    store = an.AnnotationStore(folder, key)

    def stuck(path, data):
        sys.stdout.write("holding\n")
        sys.stdout.flush()
        threading.Event().wait(120)
        raise OSError("this child is killed long before")

    an.atomic_write = stuck
    store.replace([mark("child")], None)


class Child:
    """A child process of this file with its answers collected by a thread (so that a hang is a timeout, not a frozen test)."""

    def __init__(self, role: str, *args: str, log_dir: str, script: str | None = None):
        """`script`: the file the child runs (default: this file; tests/test_qt_marks.py runs its own, with the same convention: role, repository folder, arguments)."""
        self.role = role
        self.err = open(os.path.join(log_dir, f"{role.strip('-')}_{len(args)}_{id(self)}.err"), "wb")
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", script or str(Path(__file__).resolve()), role, str(ROOT), *args],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err)
        self.answers: "queue.Queue" = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for raw in self.proc.stdout:
            self.answers.put(raw.decode("utf-8", "replace").strip())
        self.answers.put(None)

    def say(self, text: str) -> None:
        self.proc.stdin.write((text + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def expect(self, prefix: str, timeout: float = ANSWER_S) -> str:
        try:
            line = self.answers.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError(f"the {self.role} child did not answer {prefix!r} within {timeout} s (it has hung). stderr: {self.stderr_text()}") from None
        if line is None or not line.startswith(prefix):
            raise AssertionError(f"the {self.role} child answered {line!r} instead of {prefix!r} (exit code {self.proc.poll()}). stderr: {self.stderr_text()}")
        return line

    def stderr_text(self) -> str:
        try:
            self.err.flush()
            return Path(self.err.name).read_text(encoding="utf-8", errors="replace")[-600:]
        except OSError:
            return ""

    def stop(self) -> None:
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            pass
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        self.err.close()


# ------------------------------------------------------------------------------------------------------------------------------ the tests
from gazewake import annotations as an  # noqa: E402

KEY = an.store_key("made-up recording id for the lock tests")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="gw_lock_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.folder = self.root / "notes"
        self.children: list = []
        self.addCleanup(self.stop_children)

    def stop_children(self):
        for c in self.children:
            c.stop()
        for c in self.children:
            self.assertIsNotNone(c.proc.poll(), "a child process is still running")

    def child(self, role, *args):
        c = Child(role, *args, log_dir=str(self.root))
        self.children.append(c)
        return c

    def names(self):
        return sorted(p.name for p in self.folder.iterdir())


class TwoProcesses(Base):
    def test_two_real_processes_released_together_never_lose_a_mark(self):
        gate = self.root / "gate"
        gate.mkdir()
        a, b = (self.child("--worker", str(self.folder), KEY, name, str(gate)) for name in ("A", "B"))
        parent = an.AnnotationStore(self.folder, KEY)
        conflicts, rounds_with_conflict, missing = 0, 0, []
        for n in range(ROUNDS):
            a.say("prep")
            b.say("prep")
            revisions = {a.expect("ready"), b.expect("ready")}
            self.assertEqual(len(revisions), 1, f"round {n}: the two stores are not at one revision: {revisions}")
            a.say(f"go {n}")
            b.say(f"go {n}")
            a.expect("armed")
            b.expect("armed")
            (gate / f"go{n}").write_bytes(b"")                 # both children spin on this file: released together
            c = sum(int(x.expect("done").split()[1]) for x in (a, b))
            conflicts += c
            rounds_with_conflict += 1 if c else 0
            ids = {x["id"] for x in parent.items()}
            for want in (f"A{n}", f"B{n}"):
                if want not in ids:
                    missing.append(want)
        for x in (a, b):
            x.say("quit")
        print(f"  two processes: {ROUNDS} rounds, {rounds_with_conflict} rounds with a conflict, {conflicts} conflicts, {len(missing)} marks missing", flush=True)
        self.assertEqual(missing, [], "marks that two windows saved at the same moment are missing from the file (the second write replaced the first without a Conflict)")
        self.assertEqual(parent.revision, 2 * ROUNDS, "every round is two saves: the winner's and the loser's second try")
        self.assertEqual(len(parent.items()), 2 * ROUNDS)
        self.assertGreater(rounds_with_conflict, 0, "the two processes never overlapped, so this run proved nothing")
        self.assertEqual(self.names(), [f"annotations_{KEY}.json"], "nothing but the notes may stay in the folder")


class DeadAndBusyHolders(Base):
    def start_holder(self):
        holder = self.child("--holder", str(self.folder), KEY)
        holder.expect("holding", 30)
        return holder

    def test_a_save_that_cannot_get_the_lock_says_one_plain_sentence_and_the_lock_of_a_dead_process_is_free(self):
        store = an.AnnotationStore(self.folder, KEY)
        holder = self.start_holder()
        with mock.patch.object(an, "SAVE_LOCK_WAIT_S", 0.3):
            started = time.monotonic()
            with self.assertRaises(an.StoreError) as cm:
                store.replace([mark("mine")], None)
            waited = time.monotonic() - started
        self.assertEqual(str(cm.exception), an.SAVE_BUSY)
        self.assertRegex(an.SAVE_BUSY, r"^Another GazeWake window is saving these notes right now\. Try again in a moment\.$")
        self.assertGreaterEqual(waited, 0.25, "the save gave up before the wait was over")
        self.assertLess(waited, 5.0, "the wait is bounded by the constant")
        self.assertFalse(store.path.exists(), "nothing was written")
        self.assertEqual(store.revision, 0)
        with mock.patch.object(an, "SAVE_LOCK_WAIT_S", 0.3), self.assertRaises(an.StoreError):
            store.replace([mark("mine")], 0)                    # (still held: the same sentence again, nothing queued or half done)
        holder.proc.kill()                                       # the holder dies without letting go
        holder.proc.wait(timeout=20)
        started = time.monotonic()
        new = store.replace([mark("mine")], 0)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertEqual(new, 1)
        self.assertEqual([x["id"] for x in an.AnnotationStore(self.folder, KEY).items()], ["mine"])
        self.assertEqual(self.names(), [f"annotations_{KEY}.json"])

    def test_reads_take_no_lock(self):
        an.AnnotationStore(self.folder, KEY).replace([mark("first")], None)
        holder = self.start_holder()
        done = {}

        def reads():
            other = an.AnnotationStore(self.folder, KEY)         # a new store reads the file at once
            done["items"] = [x["id"] for x in other.items()]
            done["revision"] = other.current_revision()
            done["document"] = other.document()["revision"]
            done["refresh"] = other.refresh()
            done["csv"] = other.to_csv("UTC", 0)

        t = threading.Thread(target=reads, daemon=True)
        t.start()
        t.join(20)
        self.assertFalse(t.is_alive(), "a read waited for the save lock")
        self.assertEqual((done["items"], done["revision"], done["document"], done["refresh"]), (["first"], 1, 1, False))
        self.assertIn(b"first", done["csv"])
        holder.proc.kill()
        holder.proc.wait(timeout=20)


class InOneProcess(Base):
    def test_a_save_between_the_stamp_check_and_a_waiting_save_is_a_conflict_not_an_overwrite(self):
        a = an.AnnotationStore(self.folder, KEY)
        b = an.AnnotationStore(self.folder, KEY)
        a.replace([mark("base")], None)
        b.refresh()
        self.assertEqual((a.revision, b.revision), (1, 1))
        outcome = {}

        def second_save():
            try:
                outcome["revision"] = b.replace([mark("base"), mark("from-b")], 1)
            except an.Conflict as e:
                outcome["conflict"] = e.revision

        with an.SaveLock(a.lock_path) as held:                   # "the other window" is in the middle of its save
            self.assertTrue(held.held)
            t = threading.Thread(target=second_save, daemon=True)
            t.start()
            t.join(0.3)
            self.assertTrue(t.is_alive(), "the second save did not wait for the lock")
            doc = {"version": 1, "revision": 2, "items": an.validate_items([mark("base"), mark("from-a")])}
            an.atomic_write(a.path, json.dumps(doc).encode("utf-8"))   # what the first window writes before it lets go
        t.join(20)
        self.assertFalse(t.is_alive())
        self.assertEqual(outcome, {"conflict": 2}, "the second save has to see the file of the first one and be refused")
        self.assertEqual([x["id"] for x in an.AnnotationStore(self.folder, KEY).items()], ["base", "from-a"])

    def test_the_folder_holds_only_the_notes_between_saves_and_a_leftover_lock_file_is_removed(self):
        store = an.AnnotationStore(self.folder, KEY)
        store.replace([mark("one")], None)
        self.assertEqual(self.names(), [f"annotations_{KEY}.json"])
        self.assertEqual(store.lock_path.name, f"annotations_{KEY}.lock")
        self.assertNotRegex(store.lock_path.name, r"^annotations_.*\.json")                 # a notes-file pattern of the release check never sees it
        self.assertEqual(list(self.folder.glob(store.path.name + ".*.tmp")), [])           # the cleaner of stale temporary files is not the one that handles it
        store.lock_path.write_bytes(b"")                                                      # what a crash between the lock and its removal leaves behind
        store.replace([mark("one"), mark("two")], 1)
        self.assertEqual(self.names(), [f"annotations_{KEY}.json"])
        stale = self.folder / f"annotations_{KEY}.json.abc.tmp"
        stale.write_bytes(b"x")
        old = time.time() - 3600
        os.utime(stale, (old, old))
        store.replace([mark("one")], 2)
        self.assertEqual(self.names(), [f"annotations_{KEY}.json"], "old temporary files still go")

    def test_a_first_save_into_a_folder_that_does_not_exist_yet_makes_it_and_holds_the_lock(self):
        deep = self.root / "a" / "b" / "c"
        store = an.AnnotationStore(deep, KEY)
        self.assertFalse(deep.exists())
        seen = {}
        real = an.atomic_write

        def look(path, data):
            seen["lock_there"] = store.lock_path.exists()
            return real(path, data)

        with mock.patch.object(an, "atomic_write", look):
            store.replace([mark("x")], 0)
        if an.msvcrt is not None or an.fcntl is not None:
            self.assertTrue(seen["lock_there"], "the lock file exists while the notes are written")
        self.assertEqual(sorted(p.name for p in deep.iterdir()), [f"annotations_{KEY}.json"])

    def test_a_save_that_fails_lets_go_of_the_lock(self):
        store = an.AnnotationStore(self.folder, KEY)
        with mock.patch.object(an, "atomic_write", side_effect=OSError("disk full")), self.assertRaises(an.StoreError):
            store.replace([mark("x")], 0)
        with mock.patch.object(an, "SAVE_LOCK_WAIT_S", 0.3):
            self.assertEqual(store.replace([mark("x")], 0), 1)    # would give SAVE_BUSY if the failed save still held the lock
        with self.assertRaises(an.Conflict):
            store.replace([mark("y")], 0)                          # and a refused save lets go too
        with mock.patch.object(an, "SAVE_LOCK_WAIT_S", 0.3):
            self.assertEqual(store.replace([mark("y")], 1), 2)
        self.assertEqual(self.names(), [f"annotations_{KEY}.json"])

    def test_without_any_way_to_lock_a_save_goes_on_as_before(self):
        store = an.AnnotationStore(self.folder, KEY)
        with mock.patch.object(an, "msvcrt", None), mock.patch.object(an, "fcntl", None):
            lock = an.SaveLock(store.lock_path)
            self.assertFalse(lock.acquire())
            self.assertFalse(lock.held)
            self.assertEqual(store.replace([mark("x")], 0), 1)
            self.assertFalse(store.lock_path.exists())
        self.assertRegex(an.SaveLock.__doc__, r"neither msvcrt nor fcntl exists")

    def test_a_lock_file_that_cannot_be_made_means_no_lock_and_not_an_error(self):
        store = an.AnnotationStore(self.folder, KEY)
        with mock.patch.object(an.os, "open", side_effect=OSError(errno.EROFS, "read-only")):
            self.assertFalse(an.SaveLock(store.lock_path).acquire())

    @unittest.skipUnless(an.msvcrt is not None, "the stand-in for fcntl locks through msvcrt (Windows)")
    def test_the_unix_way_of_locking_keeps_two_stores_apart_too(self):
        """flock plus the check that the file locked is the file at the path, run with a stand-in that locks like flock does (through msvcrt) and with msvcrt hidden from SaveLock."""
        real_msvcrt = an.msvcrt

        class StandIn:
            LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

            def flock(self, fd, op):
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    real_msvcrt.locking(fd, real_msvcrt.LK_UNLCK if op & self.LOCK_UN else real_msvcrt.LK_NBLCK, 1)
                except OSError as e:
                    if e.errno in (errno.EACCES, errno.EDEADLK):
                        raise BlockingIOError(errno.EAGAIN, "busy") from None
                    raise

        stores = [an.AnnotationStore(self.folder, KEY) for _ in range(2)]
        lost, failures = [], []
        with mock.patch.object(an, "msvcrt", None), mock.patch.object(an, "fcntl", StandIn()):
            for n in range(30):
                for s in stores:
                    s.refresh()
                barrier = threading.Barrier(2)

                def save(s, name, n=n, barrier=barrier):
                    try:
                        items = s.items()
                        revision = s.revision
                        barrier.wait(20)
                        while True:
                            try:
                                s.replace([*items, mark(f"{name}{n}", n)], revision)
                                return
                            except an.Conflict:
                                doc = s.document()
                                revision, items = doc["revision"], [x for x in doc["items"] if x["id"] != f"{name}{n}"]
                    except Exception as e:                         # noqa: BLE001
                        failures.append(repr(e))

                threads = [threading.Thread(target=save, args=(s, name), daemon=True) for s, name in zip(stores, "AB")]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(30)
                ids = {x["id"] for x in stores[0].items()}
                lost += [w for w in (f"A{n}", f"B{n}") if w not in ids]
        self.assertEqual(failures, [])
        self.assertEqual(lost, [])


class Hygiene(unittest.TestCase):
    def test_the_file_is_plain_ascii_with_lf_line_ends(self):
        raw = Path(__file__).read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")

    def test_the_module_uses_only_the_standard_library(self):
        import ast
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
        self.assertLessEqual(names - {"gazewake"}, set(sys.stdlib_module_names))


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--worker":
        worker_main(sys.argv[2], *sys.argv[3:7])
    elif len(sys.argv) > 2 and sys.argv[1] == "--holder":
        holder_main(sys.argv[2], *sys.argv[3:5])
    else:
        unittest.main(verbosity=1)
