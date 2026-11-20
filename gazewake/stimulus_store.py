"""Stimulus: the two things GazeWake keeps on disk for it. No route, no HTTP here (gazewake/api_stimulus.py does that); the checking of a study, of a log and of a
mapping onto a recording is gazewake/stimulus.py, which this module only calls. Standard library only. Imported by api_stimulus.py ONLY: with the feature
switched off (gazewake/features.py) nothing here is imported and nothing is made on disk.

1. THE RUNS (RunStore). One file per run, `run_<16 hex>.json`, in the folder `stimulus` inside GazeWake's own folder (%LOCALAPPDATA%\\GazeWake, or GAZEWAKE_HOME;
   annotations.home_folder()). It does NOT follow --annotations-dir: a run belongs to no recording. The folder is made by the first write and by nothing else:
   listing, reading and every refusal create no file and no folder. The id is made here (secrets.token_hex(8)); the page never chooses it.
   The file is compact JSON, written atomically (temporary file in the same folder, then os.replace; leftovers of a crash are removed on a later write):
       {"version": 1, "revision": n, "run_id": "<16 hex>", "header": <stimulus.validate_header's clean header>,
        "parts": [{"n": 0, "digest": "<32 hex>", "raw": <records as the page sent them>, "events": [<clean records>]}, ...], "finished": null | {"parts": n, "events": n},
        "imported": bool, "digest": null | "<32 hex>"}
   * The log arrives as NUMBERED PARTS (the presenter's own scheme): part n is written once and never changed (append-only). A part is a repeat when the body that
     comes again is the same as the one stored (the comparison is of the body as RECEIVED: its digest is the SHA-256 of its canonical JSON, not of the cleaned copy,
     so a body with a field or a kind of record this version does not know is still the same body when it is sent again). A repeat of a stored part is a success that
     writes nothing; another body for the same number is a refusal (409). Part numbers are 0 to PART_LIMIT - 1.
   * Sizes and counts are capped: at most MAX_RUNS_STORED runs (a 409 for the next one), at most stimulus.MAX_EVENTS records and stimulus.MAX_LOG_BYTES bytes of
     assembled log per run (checked as each part comes, so a run that cannot fit fails at once with a plain sentence, not when it is closed), a part is never held to
     less than the presenter's own size for one (PART_BYTES_HINT is only a figure for the answer), at most MAX_RUNS_LISTED runs are listed (the newest by file time).
   * "finish" closes the run: the parts must be exactly 0 .. parts-1 and the number of RECORDS as sent (the raw count, unknown kinds of record included) must be the
     number the presenter reports; the whole log is then checked once (stimulus.validate_run). Closing twice with the same numbers is a success; other numbers a 409.
     A closed run takes no new part (a repeat of a stored one is still a success).
   * "Open a saved run file" (`create_imported`): the file the presenter's "Save a copy" writes, {"header", "events"}, becomes a closed run of one part. The same log
     opened twice (or a log that the presenter already saved itself) gives the run that exists, never a second one (digest of the cleaned header and records).
   * A file that cannot be read (damaged, hand-edited, too large) is set aside as `*.bad` (`.bad2` ...) with a plain note and counts as not there.
   * Every sentence is plain and names no path, no recording and no run code. The label of a run (it may hold a participant code) is shown only as a label.

2. THE LINK OF A RECORDING (LinkStore). `stimulus_<key>.json` in GazeWake's notes folder, next to annotations_<key>.json and alignment_<key>.json (same key: the first
   16 hex characters of the SHA-256 of the recording id, so the name reveals nothing). {"version": 1, "revision": n, "run_id": "<16 hex>" | null, "basis":
   "wall_clock" | "flash_anchors" | null, "rule": "median" | "nearest", "anchors": [{"flash", "t_ms", "interval_ms", "frame"}]} (anchors: stimulus.validate_anchors). It
   keeps what a person chose, so that it is still there when the page is loaded again; it does NOT say whether notes were written to the timeline (that is derived from
   the notes themselves). It works like alignment.AlignmentStore: atomic write, a revision, a Conflict when somebody saved in between, a fingerprint of the bytes read,
   a damaged file set aside as `.bad`. Made by the first save only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import threading
import time
from pathlib import Path

from . import stimulus
from .annotations import KEY_RE, Conflict, StoreError, _stamp_of, atomic_write, check_folder, home_folder, loads_strict, _replace

__all__ = ["RunStore", "LinkStore", "Refused", "Conflict", "StoreError", "runs_folder", "shared_runs", "shared_link", "limits", "run_digest", "VERSION", "FOLDER", "PART_LIMIT",
           "MAX_RUNS_STORED", "MAX_RUNS_LISTED", "RUN_ID_RE", "PART_BYTES_HINT"]

VERSION = 1
FOLDER = "stimulus"
RUN_PREFIX = "run_"
LINK_PREFIX = "stimulus_"
RUN_ID_RE = re.compile(r"[0-9a-f]{16}")
RUN_FILE_RE = re.compile(r"run_([0-9a-f]{16})\.json")
DIGEST_RE = re.compile(r"[0-9a-f]{32}")
PART_LIMIT = 200                           # part numbers 0 .. 199 (the presenter's BUDGET.partLimitDefault)
PART_BYTES_HINT = 200_000                  # what the presenter cuts a part at (BUDGET.partMaxBytes); the server holds a part to the body limit, not to this
MAX_RUNS_STORED = 1000                     # run files in the folder; the next run is refused (409)
MAX_RUNS_LISTED = 200                      # runs in the list: the newest
MAX_FILE_BYTES = 2_500_000                 # a bigger run file is never parsed (it is set aside as damaged); the biggest the caps allow is about 1.1 MB (log + 200 digests)
MAX_REVISION = 2 ** 53
MAX_NOTES = 5
CACHED_RUNS = 16                           # parsed runs kept in memory (the part that arrives next is nearly always one of them)
TWINS = 32                                 # the last headers a create was answered for (a create whose answer was lost is sent again)
STALE_TEMP_SECONDS = 60
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

TEXT_NO_RUN = "GazeWake has no saved stimulus run like that. Choose one from the list, or open a saved run file."
TEXT_BAD_RUN_ID = "That is not the name of a saved stimulus run. Choose one from the list."
TEXT_DAMAGED = ("The saved copy of this run was damaged, so GazeWake set it aside and cannot go on saving it. Save a copy of the log from the presenter window and open that "
                "file later.")
TEXT_FINISHED = "This run has already been closed, so no new part of the log can be added."
TEXT_PART_DIFFERS = "GazeWake already holds a different version of this part of the log, so nothing was changed."
TEXT_BAD_PART = f"A part of the log needs a whole number from 0 to {PART_LIMIT - 1} and its records."
TEXT_PART_MISMATCH = "The number inside the part is not the number in the address, so nothing was saved."
TEXT_TOO_MANY_RUNS = f"GazeWake keeps at most {MAX_RUNS_STORED:,} stimulus runs. Move some of the run files out of GazeWake's stimulus folder first."
TEXT_BAD_FINISH = "Closing a run needs the number of parts and the number of records, both as whole numbers."
TEXT_FINISH_DIFFERS = "This run was already closed with other numbers, so nothing was changed."
TEXT_EVENTS_DIFFER = "The number of records GazeWake holds is not the number the presenter reports, so the run was not closed."
TEXT_NOT_SAVED = "GazeWake could not save the run (the folder may be read-only, full, or on a drive that was disconnected)."
TEXT_NOT_READABLE = "The saved stimulus runs cannot be read (no permission, or the drive is not there)."
TEXT_BAD_LINK = "The link of a recording to a run needs a run, a basis, a rule and the anchors, and nothing else."
TEXT_LINK_NOT_SAVED = "GazeWake could not save the link to the stimulus run (the folder may be read-only, full, or on a drive that was disconnected)."


def limits() -> dict:
    """The limits of the store in the words of a route's answer."""
    return {"runs_stored": MAX_RUNS_STORED, "runs_listed": MAX_RUNS_LISTED, "parts": PART_LIMIT, "part_bytes": PART_BYTES_HINT, "log_bytes": stimulus.MAX_LOG_BYTES,
            "records": stimulus.MAX_EVENTS, "notes_at_once": stimulus.MAX_GENERATED, "notes_total": stimulus.MAX_TOTAL_NOTES}


class Refused(ValueError):
    """A request the store will not carry out. str() is ONE plain sentence; `.code` a short snake_case word; `.status` 400, 409, 412 or 413 (a refusal is never 403 or 404:
    the page reads those two as "this window was closed"); `.fields` extra numbers for the answer."""

    def __init__(self, code: str, message: str, status: int = 400, **fields):
        super().__init__(message)
        self.code, self.status, self.fields = code, status, fields


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def _plain_folder_error(e: StoreError) -> StoreError:
    """The refusal of a folder, without the folder: the sentence for a network folder quotes the path that was given."""
    lines = str(e).split("\n")
    first = lines[0].split(": ")[0] if " is on a network: " in lines[0] else lines[0]
    return StoreError(" ".join([first if first.endswith(".") else first + "."] + lines[1:]))


def runs_folder() -> Path:
    """The folder of the runs: `stimulus` inside GazeWake's own folder. Nothing is made; raises StoreError (a plain sentence) when it cannot be named."""
    try:
        return check_folder(home_folder() / FOLDER)
    except StoreError as e:
        raise _plain_folder_error(e) from None


def _dumps(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _canonical(obj) -> bytes:
    """The same value always gives the same bytes (keys in order, ASCII only): for a digest of what was received."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _digest(obj) -> str:
    return hashlib.sha256(_canonical(obj)).hexdigest()[:32]


def run_digest(header: dict, events: list) -> str:
    """The identity of a log: the digest of its CLEAN header and CLEAN records (the file a presenter saved and what the server assembled from its parts agree)."""
    return _digest({"header": header, "events": events})


def _is_int(x, lo: int = 0, hi: int = 2 ** 31) -> bool:
    return type(x) is int and lo <= x <= hi


def check_run_id(run_id) -> str:
    if not (isinstance(run_id, str) and RUN_ID_RE.fullmatch(run_id)):
        raise Refused("bad_run_id", TEXT_BAD_RUN_ID)
    return run_id


def _remove_stale_temp_files(folder: Path, pattern: str) -> None:
    """Leftovers of a crash between 'temporary file written' and 'swapped in'. Only old ones: another GazeWake window may be writing right now."""
    try:
        for tmp in folder.glob(pattern):
            try:
                if time.time() - tmp.stat().st_mtime > STALE_TEMP_SECONDS:
                    tmp.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _read_bytes(path: Path, limit: int) -> bytes | None:
    """The bytes of a file (at most limit + 1 of them), or None if there is none. A virus scanner or a sync program may hold it for a moment: a few short retries."""
    for attempt in range(4):
        try:
            with open(path, "rb") as f:
                return f.read(limit + 1)
        except FileNotFoundError:
            return None
        except PermissionError:
            if attempt < 3:
                time.sleep(0.03 * (attempt + 1))
                continue
        except OSError:
            pass
        break
    raise StoreError(TEXT_NOT_READABLE)


def _set_aside(path: Path) -> None:
    bad = path.with_name(path.name + ".bad")
    n = 1
    while bad.exists():
        n += 1
        bad = path.with_name(f"{path.name}.bad{n}")
    try:
        _replace(str(path), bad)
    except OSError:
        raise StoreError("A saved file of the stimulus feature is damaged and could not be set aside.") from None


# ---------------------------------------------------------------------------------------------------------------------------------
# the runs
# ---------------------------------------------------------------------------------------------------------------------------------
class RunStore:
    """The folder of the runs. Several threads use one store (shared_runs); every operation runs under one lock."""

    def __init__(self, folder):
        try:
            self.folder = check_folder(folder)
        except StoreError as e:
            raise _plain_folder_error(e) from None
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[bytes, dict]] = {}          # run id -> (stamp of the bytes, parsed document); the oldest goes first
        self._entries: dict[str, tuple[tuple | None, dict]] = {}  # run id -> ((file time, size) the line was worked out for, the entry of the list)
        self._twins: dict[str, str] = {}                         # digest of a created header -> run id
        self.notes: list[str] = []                               # what happened to damaged files (plain words); the list shows them

    # ---- files
    def path(self, run_id: str) -> Path:
        return self.folder / f"{RUN_PREFIX}{run_id}.json"

    def _files(self) -> list[tuple[int, int, str]]:
        """[(file time in ns, size in bytes, run id)] of the run files that are plain files, newest first. A missing folder is an empty one; nothing is made."""
        out = []
        try:
            with os.scandir(self.folder) as it:
                for e in it:
                    m = RUN_FILE_RE.fullmatch(e.name)
                    if not m:
                        continue
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & _REPARSE:
                        continue
                    out.append((st.st_mtime_ns, st.st_size, m.group(1)))
        except FileNotFoundError:
            return []
        except OSError:
            raise StoreError(TEXT_NOT_READABLE) from None
        out.sort(reverse=True)
        return out

    def _read(self, run_id: str, *, aside: bool = True) -> dict | None:
        """The parsed document of a run, or None when there is no file (or it was damaged and has been set aside). Call with the lock held."""
        path = self.path(run_id)
        raw = _read_bytes(path, MAX_FILE_BYTES)
        if raw is None:
            self._cache.pop(run_id, None)
            return None
        stamp = _stamp_of(raw)
        hit = self._cache.get(run_id)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        doc = self._parse(run_id, raw)
        if doc is None:
            self._cache.pop(run_id, None)
            if aside:
                _set_aside(path)
                self._note("A saved stimulus run could not be read and was set aside; its file name now ends in .bad.")
            return None
        self._remember(run_id, stamp, doc)
        return doc

    def _remember(self, run_id: str, stamp: bytes, doc: dict) -> None:
        self._cache.pop(run_id, None)
        self._cache[run_id] = (stamp, doc)
        while len(self._cache) > CACHED_RUNS:
            self._cache.pop(next(iter(self._cache)))

    def _note(self, text: str) -> None:
        if text not in self.notes and len(self.notes) < MAX_NOTES:
            self.notes.append(text)

    @staticmethod
    def _parse(run_id: str, raw: bytes) -> dict | None:
        """The checked document, or None when the bytes are not one of ours. The records are cleaned again (a hand-edited file cannot slip anything past the checks)."""
        if len(raw) > MAX_FILE_BYTES:
            return None
        try:
            doc = loads_strict(raw.decode("utf-8-sig"))
            if not (isinstance(doc, dict) and set(doc) == {"version", "revision", "run_id", "header", "parts", "finished", "imported", "digest"}
                    and doc["version"] == VERSION and type(doc["version"]) is int and doc["run_id"] == run_id and _is_int(doc["revision"], 0, MAX_REVISION)
                    and isinstance(doc["imported"], bool) and (doc["digest"] is None or (isinstance(doc["digest"], str) and DIGEST_RE.fullmatch(doc["digest"])))
                    and isinstance(doc["parts"], list) and len(doc["parts"]) <= PART_LIMIT):
                return None
            fin = doc["finished"]
            if fin is not None and not (isinstance(fin, dict) and set(fin) == {"parts", "events"} and _is_int(fin["parts"], 0, PART_LIMIT) and _is_int(fin["events"], 0, 10 ** 9)):
                return None
            header = stimulus.validate_header(doc["header"])
            parts, seen = [], set()
            for p in doc["parts"]:
                if not (isinstance(p, dict) and set(p) == {"n", "digest", "raw", "events"} and _is_int(p["n"], 0, PART_LIMIT - 1) and p["n"] not in seen
                        and isinstance(p["digest"], str) and DIGEST_RE.fullmatch(p["digest"]) and _is_int(p["raw"], 0, 10 ** 9)):
                    return None
                seen.add(p["n"])
                events = stimulus.validate_events(p["events"])
                parts.append({"n": p["n"], "digest": p["digest"], "raw": p["raw"], "events": events, "size": len(_dumps(events))})
            parts.sort(key=lambda p: p["n"])
            return {"version": VERSION, "revision": doc["revision"], "run_id": run_id, "header": header, "parts": parts, "finished": fin, "imported": doc["imported"],
                    "digest": doc["digest"]}
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):        # a StimulusError is a ValueError; so is a JSON error
            return None

    def _write(self, run_id: str, doc: dict) -> None:
        """Save a document (call with the lock held): the next revision, atomically. The caches follow what was written."""
        doc = {**doc, "revision": doc["revision"] + 1}
        out = {"version": VERSION, "revision": doc["revision"], "run_id": run_id, "header": doc["header"],
               "parts": [{"n": p["n"], "digest": p["digest"], "raw": p["raw"], "events": p["events"]} for p in doc["parts"]],
               "finished": doc["finished"], "imported": doc["imported"], "digest": doc["digest"]}
        data = _dumps(out)
        if len(data) > MAX_FILE_BYTES:
            raise Refused("run_too_large", _too_large_text(), 413)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            _remove_stale_temp_files(self.folder, f"{RUN_PREFIX}*.json.*.tmp")
            atomic_write(self.path(run_id), data)
        except OSError:
            raise StoreError(TEXT_NOT_SAVED) from None
        self._remember(run_id, _stamp_of(data), doc)
        self._entries.pop(run_id, None)

    def _need(self, run_id: str) -> dict:
        """The document of a run that must be there: Refused unknown_run when there is no file, run_damaged when there was one and it had to be set aside."""
        check_run_id(run_id)
        existed = self.path(run_id).exists()
        doc = self._read(run_id)
        if doc is None:
            if existed:
                raise Refused("run_damaged", TEXT_DAMAGED)
            raise Refused("unknown_run", TEXT_NO_RUN)
        return doc

    def exists(self, run_id: str) -> bool:
        """True when the run is there and can be read (a damaged file is set aside and counts as not there)."""
        with self._lock:
            return RUN_ID_RE.fullmatch(run_id or "") is not None and self._read(run_id) is not None

    def count(self) -> int:
        with self._lock:
            return len(self._files())

    # ---- making runs
    def create(self, header_body) -> dict:
        """Start a run from the header the presenter sends at the end of its warm-up (a flat object; unknown fields such as budget_estimate_bytes are dropped).
        -> {"run_id", "created": bool}. A header that is sent again (the answer was lost) while that run still has no part is answered with the same run:
        created False. Raises stimulus.StimulusError (run_invalid) or Refused (too_many_runs)."""
        header = stimulus.validate_header(header_body)
        key = _digest(header)
        with self._lock:
            twin = self._twins.get(key)
            if twin is not None:
                doc = self._read(twin)
                if doc is not None and not doc["parts"] and doc["finished"] is None:
                    return {"run_id": twin, "created": False}
            if len(self._files()) >= MAX_RUNS_STORED:
                raise Refused("too_many_runs", TEXT_TOO_MANY_RUNS, 409)
            run_id = self._new_id()
            self._write(run_id, {"revision": 0, "header": header, "parts": [], "finished": None, "imported": False, "digest": None})
            self._twins[key] = run_id
            while len(self._twins) > TWINS:
                self._twins.pop(next(iter(self._twins)))
            return {"run_id": run_id, "created": True}

    def create_imported(self, body) -> dict:
        """'Open a saved run file': `body` is {"header", "events"}, what the presenter's 'Save a copy' writes. -> {"run_id", "created": bool, "status"}. The log is checked as a
        whole (stimulus.validate_run) and kept as a closed run of one part. A log that is already stored (same clean header and records) gives that run, created False."""
        run = stimulus.validate_run(body)
        digest = run_digest(run["header"], run["events"])
        with self._lock:
            for _, _, other in self._files():
                doc = self._read(other)
                if doc is not None and doc["digest"] == digest:
                    return {"run_id": other, "created": False, "status": run["status"]}
            if len(self._files()) >= MAX_RUNS_STORED:
                raise Refused("too_many_runs", TEXT_TOO_MANY_RUNS, 409)
            run_id = self._new_id()
            try:
                part_digest = _digest({"n": 0, "events": body["events"]})
            except (ValueError, TypeError, RecursionError):              # a record of a kind that is not known may hold a value that JSON cannot carry (such as 1e400): refused, as put_part does
                raise stimulus.StimulusError("The log holds a value that cannot be written down.", "run_invalid") from None
            part = {"n": 0, "digest": part_digest, "raw": len(body["events"]), "events": run["events"], "size": len(_dumps(run["events"]))}
            self._write(run_id, {"revision": 0, "header": run["header"], "parts": [part], "finished": {"parts": 1, "events": len(body["events"])}, "imported": True,
                                 "digest": digest})
            return {"run_id": run_id, "created": True, "status": run["status"]}

    def _new_id(self) -> str:
        for _ in range(20):
            run_id = secrets.token_hex(8)
            if not self.path(run_id).exists():
                return run_id
        raise StoreError(TEXT_NOT_SAVED)

    # ---- parts and the end
    def put_part(self, run_id: str, n, body) -> dict:
        """Store part `n` (the body {"n", "events"} as the page sent it). -> {"n", "repeat": bool, "parts": stored, "records": clean records stored}. A repeat of a stored part
        (same body) is a success that writes nothing. Raises Refused (bad_part, part_number_mismatch, unknown_run, run_damaged, run_finished, part_differs, run_too_large,
        run_too_many_records) or stimulus.StimulusError (run_invalid: a record that is not one)."""
        check_run_id(run_id)
        if not _is_int(n, 0, PART_LIMIT - 1):
            raise Refused("bad_part", TEXT_BAD_PART)
        if not isinstance(body, dict) or type(body.get("n")) is not int or "events" not in body:
            raise Refused("bad_part", TEXT_BAD_PART)
        if body["n"] != n:
            raise Refused("part_number_mismatch", TEXT_PART_MISMATCH)
        clean = stimulus.validate_part(body)                                      # StimulusError: a record that is not one (checked before anything is looked up or written)
        try:
            digest = _digest(body)
        except (ValueError, TypeError, RecursionError):
            raise stimulus.StimulusError("The part holds a value that cannot be written down.", "run_invalid") from None
        with self._lock:
            doc = self._need(run_id)
            same = next((p for p in doc["parts"] if p["n"] == n), None)
            if same is not None:
                if same["digest"] == digest:
                    return {"n": n, "repeat": True, "parts": len(doc["parts"]), "records": sum(len(p["events"]) for p in doc["parts"])}
                raise Refused("part_differs", TEXT_PART_DIFFERS, 409)
            if doc["finished"] is not None:
                raise Refused("run_finished", TEXT_FINISHED, 409)
            part = {"n": n, "digest": digest, "raw": len(body["events"]), "events": clean["events"], "size": len(_dumps(clean["events"]))}
            parts = sorted([*doc["parts"], part], key=lambda p: p["n"])
            if sum(len(p["events"]) for p in parts) > stimulus.MAX_EVENTS:
                raise Refused("run_too_many_records", f"The log would hold more than {stimulus.MAX_EVENTS:,} records, more than GazeWake keeps for one run, so this part was not saved.", 413)
            if _assembled_size(doc["header"], parts) > stimulus.MAX_LOG_BYTES:
                raise Refused("run_too_large", _too_large_text(), 413)
            self._write(run_id, {**doc, "parts": parts})
            return {"n": n, "repeat": False, "parts": len(parts), "records": sum(len(p["events"]) for p in parts)}

    def finish(self, run_id: str, parts, events) -> dict:
        """Close the run: `parts` parts in all (0 .. parts-1, all there) holding `events` records as the page counted them (raw count). -> {"parts", "events", "repeat",
        "status"}. Raises Refused (bad_finish, unknown_run, run_damaged, finish_differs, parts_missing, events_differ) or stimulus.StimulusError (run_invalid, also a log over the
        size limit)."""
        check_run_id(run_id)
        if not (_is_int(parts, 0, PART_LIMIT) and _is_int(events, 0, 10 ** 9)):
            raise Refused("bad_finish", TEXT_BAD_FINISH)
        with self._lock:
            doc = self._need(run_id)
            fin = doc["finished"]
            if fin is not None:
                if fin == {"parts": parts, "events": events}:
                    return {"parts": parts, "events": events, "repeat": True, "status": self._assembled(doc)["status"]}
                raise Refused("finish_differs", TEXT_FINISH_DIFFERS, 409)
            have = [p["n"] for p in doc["parts"]]
            if have != list(range(parts)):
                raise Refused("parts_missing", f"GazeWake holds {len(have)} part{'' if len(have) == 1 else 's'} of this log, but the presenter reports {parts}. Send the missing "
                                               "parts first, or save a copy of the log from the presenter window.", 409, held=len(have), reported=parts)
            if sum(p["raw"] for p in doc["parts"]) != events:
                raise Refused("events_differ", TEXT_EVENTS_DIFFER, 409)
            run = self._assembled(doc)                                                # StimulusError (run_invalid): the whole log is checked once, here
            digest = run_digest(run["header"], run["events"])
            self._write(run_id, {**doc, "finished": {"parts": parts, "events": events}, "digest": digest})
            return {"parts": parts, "events": events, "repeat": False, "status": run["status"]}

    # ---- reading a run
    def _assembled(self, doc: dict) -> dict:
        """{"header", "events", "status"} of the parts in the order of their numbers, checked as a whole (stimulus.validate_run)."""
        return stimulus.validate_run({"header": doc["header"], "events": [e for p in doc["parts"] for e in p["events"]]})

    def run(self, run_id: str) -> dict:
        """The run as the page gets it: {"run_id", "finished", "imported", "parts", "status", "meta", "header", "events"} (the log is checked as a whole). Raises Refused
        (unknown_run, run_damaged) or stimulus.StimulusError (run_invalid: the parts do not make a whole log yet, for example a part is missing)."""
        with self._lock:
            doc = self._need(run_id)
            run = self._assembled(doc)
            return {"run_id": run_id, "finished": doc["finished"] is not None, "imported": doc["imported"], "parts": len(doc["parts"]), "status": run["status"],
                    "meta": stimulus.run_meta(run), "header": run["header"], "events": run["events"]}

    def log(self, run_id: str) -> dict:
        """The checked log {"header", "events", "status"} of a run: what stimulus.map_run, log_csv and signal_csv take."""
        with self._lock:
            return self._assembled(self._need(run_id))

    # ---- the list
    def entry(self, run_id: str, key=None) -> dict | None:
        """The line of the list for one run (None when the file cannot be read: it is set aside). Never raises for a log that is not usable: that is `ok: False` with the
        sentence in `problem`. `key` is what the folder listing says about the file ((file time, size)): a line that was worked out for the same key is returned as it is,
        WITHOUT opening the file, so a list of 200 runs costs 200 file-system calls and no parsing when nothing changed. Without a key the file is always read."""
        with self._lock:
            hit = self._entries.get(run_id)
            if key is not None and hit is not None and hit[0] == key:
                return hit[1]
            doc = self._read(run_id)
            if doc is None:
                self._entries.pop(run_id, None)
                return None
            head = doc["header"]
            base = {"run_id": run_id, "finished": doc["finished"] is not None, "imported": doc["imported"], "parts": len(doc["parts"]),
                    "bytes": _assembled_size(head, doc["parts"])}
            try:
                meta = stimulus.run_meta(self._assembled(doc))
                entry = {**base, "ok": True, "problem": None, **meta}
            except stimulus.StimulusError as e:
                entry = {**base, "ok": False, "problem": str(e), "label": head["label"], "study_title": head["study"]["title"], "status": None, "n_items": len(head["study"]["items"]),
                         "n_shown": 0, "started_iso": None, "duration_s": None, "flags_count": 0, "flag_counts": {}, "max_gap_ms": None,
                         "refresh_ms_est": head["display"]["refresh_interval_ms"], "notes": []}
            self._entries.pop(run_id, None)
            self._entries[run_id] = (key, entry)
            while len(self._entries) > 4 * MAX_RUNS_LISTED:
                self._entries.pop(next(iter(self._entries)))
            return entry

    def list(self, limit: int = MAX_RUNS_LISTED) -> dict:
        """{"runs": [entry, ...] (the newest `limit` by file time), "total": run files in the folder, "notes": [sentence]}. Makes no file and no folder (a file that cannot
        be read is set aside, with a note)."""
        with self._lock:
            self.notes = []
            files = self._files()
            runs = []
            for mtime, size, run_id in files[:limit]:
                entry = self.entry(run_id, (mtime, size))
                if entry is not None:
                    runs.append(entry)
            notes = list(self.notes)
            if len(files) > limit:
                notes.append(f"GazeWake shows the newest {limit} of {len(files):,} saved runs.")
            return {"runs": runs, "total": len(files), "notes": notes}


def _assembled_size(header: dict, parts: list[dict]) -> int:
    """The size in bytes of the assembled log {"header", "events", "status"} as compact JSON, from the sizes of its parts (a few bytes on the safe side)."""
    n = sum(p["size"] - 2 for p in parts) + max(0, len(parts) - 1)
    return len(_dumps(header)) + max(0, n) + len(b'{"header":,"events":[],"status":"complete"}') + 2


def _too_large_text() -> str:
    return (f"The log of this run would be larger than the {stimulus.MAX_LOG_BYTES // 1000:,} KB that GazeWake keeps for one run, so this part was not saved. Save a copy "
            "of the log from the presenter window.")


# ---------------------------------------------------------------------------------------------------------------------------------
# the link of a recording
# ---------------------------------------------------------------------------------------------------------------------------------
LINK_KEYS = ("run_id", "basis", "rule", "anchors")


def validate_link(link) -> dict:
    """The clean link {"run_id", "basis", "rule", "anchors"}: `run_id` None or 16 hex characters, `basis` None or one of stimulus.BASES, `rule` one of stimulus.ANCHOR_RULES (default
    "median"), `anchors` at most one per flash (stimulus.validate_anchors). Raises Refused (bad_link) or stimulus.StimulusError (anchor_invalid)."""
    if not isinstance(link, dict) or set(link) - set(LINK_KEYS):
        raise Refused("bad_link", TEXT_BAD_LINK)
    run_id, basis, rule = link.get("run_id"), link.get("basis"), link.get("rule", "median")
    if not (run_id is None or (isinstance(run_id, str) and RUN_ID_RE.fullmatch(run_id))):
        raise Refused("bad_link", TEXT_BAD_LINK)
    if not (basis is None or basis in stimulus.BASES) or not (isinstance(rule, str) and rule in stimulus.ANCHOR_RULES):
        raise Refused("bad_link", TEXT_BAD_LINK)
    return {"run_id": run_id, "basis": basis, "rule": rule, "anchors": stimulus.validate_anchors(link.get("anchors", []))}


class LinkStore:
    """`stimulus_<key>.json`: which run a recording is linked to, on which basis, with which flash anchors. The pattern of alignment.AlignmentStore."""

    def __init__(self, folder, key: str):
        if not (isinstance(key, str) and KEY_RE.fullmatch(key)):
            raise ValueError("The store key must be 16 lowercase hex characters.")
        try:
            self.folder = check_folder(folder)
        except StoreError as e:
            raise _plain_folder_error(e) from None
        self.key = key
        self.path = self.folder / f"{LINK_PREFIX}{key}.json"
        self.revision = 0
        self.load_note: str | None = None                   # set when a damaged file was set aside: plain words for the user
        self._link = validate_link({})
        self._stamp = b""
        self._lock = threading.Lock()
        with self._lock:
            self._sync()

    def document(self) -> dict:
        """{"version": 1, "revision": n, "run_id", "basis", "rule", "anchors"} of what is in the file now. Without a file: revision 0, no run, no basis, the rule
        "median", no anchors. Never writes anything, not even the folder."""
        with self._lock:
            self._sync_quietly()
            return {"version": VERSION, "revision": self.revision, **json.loads(json.dumps(self._link))}

    def current_revision(self) -> int:
        with self._lock:
            self._sync_quietly()
            return self.revision

    def _sync_quietly(self) -> None:
        try:
            self._sync()
        except StoreError:
            pass

    def _sync(self) -> bool:
        raw = _read_bytes(self.path, 65536)
        stamp = _stamp_of(raw)
        if stamp == self._stamp:
            return False
        if raw is None:
            self._stamp = stamp
            return False
        parsed = self._parse(raw)
        if parsed is None:
            _set_aside(self.path)
            self._stamp = b""
            self.load_note = ("The saved link to a stimulus run could not be read, so the recording starts without one. The damaged file was kept in GazeWake's notes folder "
                              "with the ending .bad.")
            return False
        self.revision, self._link = parsed
        self._stamp = stamp
        return True

    @staticmethod
    def _parse(raw: bytes) -> tuple[int, dict] | None:
        if len(raw) > 65536:
            return None
        try:
            doc = loads_strict(raw.decode("utf-8-sig"))
            rev = doc.get("revision") if isinstance(doc, dict) else None
            if not (isinstance(doc, dict) and set(doc) == {"version", "revision", *LINK_KEYS} and type(doc.get("version")) is int and doc["version"] == VERSION
                    and _is_int(rev, 0, MAX_REVISION)):
                return None
            return rev, validate_link({k: doc[k] for k in LINK_KEYS})
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            return None

    def replace(self, link, expected_revision: int | None) -> int:
        """Save `link` (checked by validate_link). `expected_revision` is what the caller last saw (None = do not check; the new revision builds on the newest). Raises Refused
        (bad_link, bad_revision), stimulus.StimulusError (anchor_invalid), Conflict (somebody saved in between) or StoreError. Returns the new revision."""
        if expected_revision is not None and not _is_int(expected_revision, 0, MAX_REVISION):
            raise Refused("bad_revision", "The revision must be a whole number or null.")
        clean = validate_link(link)
        with self._lock:
            changed = self._sync()                          # the file first: it is the truth, memory only a copy of it
            if expected_revision is not None and (changed or expected_revision != self.revision):
                raise Conflict(self.revision)
            new = self.revision + 1
            data = _dumps({"version": VERSION, "revision": new, **clean})
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                _remove_stale_temp_files(self.folder, self.path.name + ".*.tmp")
                atomic_write(self.path, data)
            except OSError:
                raise StoreError(TEXT_LINK_NOT_SAVED) from None
            self.revision, self._link, self._stamp = new, clean, _stamp_of(data)
            return new


# ---------------------------------------------------------------------------------------------------------------------------------
# one store per folder (and per file) in this program
# ---------------------------------------------------------------------------------------------------------------------------------
_RUNS: dict[str, RunStore] = {}
_LINKS: dict[tuple[str, str], LinkStore] = {}
_LOCK = threading.Lock()


def shared_runs(folder=None) -> RunStore:
    """The one RunStore of this program for the folder (default: runs_folder())."""
    where = folder if folder is not None else runs_folder()
    key = os.path.normcase(os.path.abspath(where))
    with _LOCK:
        store = _RUNS.get(key)
        if store is None:
            store = _RUNS[key] = RunStore(where)
        return store


def shared_link(folder, key: str) -> LinkStore:
    """The one LinkStore of this program for the file (folder, key): two library entries that are copies of one export share the key, so they share the revision."""
    where = (os.path.normcase(os.path.abspath(folder)), key)
    with _LOCK:
        store = _LINKS.get(where)
        if store is None:
            store = _LINKS[where] = LinkStore(folder, key)
        return store
