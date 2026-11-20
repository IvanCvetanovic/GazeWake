"""Survey: the two things GazeWake keeps on disk for it. No route, no HTTP here (gazewake/api_survey.py does that); the arithmetic and the checks of one
answer are gazewake/survey.py, the CSV reading is gazewake/survey_import.py.

1. THE QUESTIONNAIRES (DefinitionFolder). One small text per questionnaire, `surveys/<id>.toml`, in the `surveys` folder inside GazeWake's own notes folder
   (the folder of annotations_<key>.json). The text is kept exactly as the person typed it (comments stay). The folder is made by the first save and by nothing
   else: listing, reading and every refusal create no file and no folder.
     * etag = the first 16 hex characters of the SHA-256 of the file's bytes (survey.etag_of). A save carries the etag it loaded; None means "this is new" and
       never overwrites a file that is there (also not one a person dropped into the folder by hand). A different etag is a DefinitionConflict.
     * compare-etag-then-write happens under ONE lock per folder, the write is atomic (temporary file, then os.replace) and leftovers of a crash (a file named exactly
       `<id>.toml.<8 random characters>.tmp` and older than a minute; any other name is left alone) are cleaned up on the next save.
     * "Remove" renames the file to `<id>.toml.removed` (`.removed2`, `.removed3` ... when that name is taken); nothing is deleted. The listing does not show
       `.tmp`, `.removed` and `.removed<n>` files, a file whose name is not `<id>.toml` is listed as unusable (not opened), a link is not followed and at most
       MAX_SURVEYS files are listed.
     * A file a person dropped into the folder is read, never written (unless the person saves it in the page). One that cannot be used is listed with its
       problems in plain words and its bytes stay as they are. An id that Windows keeps for devices (con, prn, aux, nul, com1..9, lpt1..9) is never opened:
       Windows would open the device, not a file.
     * Every read parses the bytes again (survey.parse_definition never raises); nothing is cached.

2. THE ANSWERS (AnswerStore). `survey_answers_<key>.json` in the notes folder, next to annotations_<key>.json (same key: the first 16 hex characters of the
   SHA-256 of the recording id, so the name reveals nothing). Answers belong to a RECORDING, not to a person; no path, id of a recording, UUID or participant
   name is ever stored. Compact JSON:
       {"version": 1, "revision": n,
        "surveys": {"<questionnaire id>": {"answers": [{"id": "8 hex", "q": "<question id>", "t_ms": null | number, "v": <value>, "skipped": true (only then),
                                                       "src": "viewer" | "import", "batch": "i<7 hex>" (imports), "t_file_ms": number | null (imports)}, ...],
                                           "imports": {"<batch>": {"offset_min", "time_format", "time_zone", "encoding", "rows"}}}}}
   * The file is made by the FIRST SAVE only. Reading (also of a recording that has no file) writes nothing, not even the folder.
   * Writes are OPERATIONS, applied all or nothing against the questionnaire as it is now (AnswerStore.apply): clear a questionnaire, remove answers by id, set
     answers (new, or replacing an id; a question asked once "after the walk" has one answer and a new one replaces it). Each answer goes through
     survey.check_answer_record, a time is cut to a whole millisecond (survey.snap_t_ms: the exports have that resolution, so re-importing an export gives
     the same time) and the store keeps id, src, batch and t_file_ms itself. A viewer can never set src, batch or t_file_ms; only the import can.
   * A revision number (a conflict, Conflict, when somebody saved in between, also another GazeWake window or a hand edit), a fingerprint of the bytes read,
     an atomic write that leaves no `.tmp`, and a file that cannot be read set aside as `*.bad` with a plain note: the pattern of annotations and alignment.
   * Reading the file checks its STRUCTURE only (ids, finite numbers, JSON types, sizes), never against the questionnaire, so editing a questionnaire can
     never put the answers aside. Answers of a question that is gone, or that no longer fits, stay and are flagged (survey.answer_status) when they are shown.
   * Limits: MAX_ANSWERS answers in all (3000), MAX_ANSWER_SURVEYS questionnaires with answers (20), MAX_FILE_BYTES (4 MB), a text answer 2000 characters.
Standard library only. Messages are plain sentences without a path, a key or the text of an answer.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from pathlib import Path

from . import survey
from .annotations import (CONTROL_MULTILINE_RE, KEY_RE, MAX_T_MS, AnnotationStore, Conflict, StoreError, _replace, _stamp_of, atomic_write, check_folder,
                          loads_strict)

__all__ = ["DefinitionFolder", "DefinitionConflict", "InvalidDefinition", "Refused", "AnswerStore", "Conflict", "StoreError", "shared_store", "limits",
           "VERSION", "SURVEYS_FOLDER", "MAX_SURVEYS", "MAX_ANSWERS", "MAX_ANSWER_SURVEYS", "MAX_FILE_BYTES", "MAX_SET_ITEMS", "ID_RE", "BATCH_RE"]

VERSION = 1
SURVEYS_FOLDER = "surveys"
ANSWERS_PREFIX = "survey_answers_"
MAX_SURVEYS = 50                          # questionnaires in the surveys folder (more files are not listed)
MAX_ANSWER_SURVEYS = 20                   # questionnaires with answers in one recording
MAX_ANSWERS = 3000                        # answers in one recording, all questionnaires together
MAX_FILE_BYTES = 4_000_000                # a bigger answers file is never parsed (it is set aside as damaged); a save that would make one is refused
MAX_SET_ITEMS = 500                       # answers set in one request
MAX_REVISION = 2 ** 53                    # the page reads the revision as a JSON number: beyond this it would no longer be exact
MAX_IMPORTS = 50                          # import batches remembered per questionnaire
MAX_NAME_SHOWN = 40                       # a file name in a listing is cut here
STALE_TEMP_SECONDS = 60
ID_RE = re.compile(r"[0-9a-z]{4,16}")     # the id of one answer (made here: 8 hex characters)
BATCH_RE = re.compile(r"i[0-9a-f]{7}")    # the id of one import (survey_import.batch_id_for)
SID_RE = survey.ID_RE
_TOML_NAME = re.compile(r"(.*)\.toml", re.IGNORECASE | re.DOTALL)
_STALE_TEMP_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}\.toml\.[a-z0-9_]{8}\.tmp")      # exactly what tempfile.mkstemp makes for `<id>.toml` (8 random characters of a-z, 0-9 and _): a backup or a sync file whose name only looks alike is not ours
_HINT_NAME = re.compile(r".*\.toml\.txt", re.IGNORECASE | re.DOTALL)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

TEXT_NOT_TEXT = "The questionnaire must come as text."
TEXT_BAD_CHAR = "The text has a character that cannot be saved."
TEXT_INVALID = "The questionnaire cannot be saved as it is."
TEXT_ID_MISMATCH = ("The id in the text is not the id this questionnaire is saved under. To rename a questionnaire, save the text under its new id and then "
                    "remove the old one.")
TEXT_CHANGED_ELSEWHERE = ("The questionnaire was changed somewhere else, for example by editing its file. It has been loaded again; please make your change "
                          "once more.")
TEXT_TOO_MANY = f"GazeWake keeps at most {MAX_SURVEYS} questionnaires. Remove one that you do not need first."
TEXT_NOT_A_FILE = ("The file of this questionnaire is a link or a folder, so GazeWake does not write over it. Rename or remove it in the surveys folder first.")
TEXT_BAD_ETAG = "The etag must be text, or null for a new questionnaire."
TEXT_BAD_FILE_NAME = "This file is not read. Its name must be the id of the questionnaire in small letters, followed by .toml, like comfort.toml."
TEXT_UNREADABLE = "This file cannot be read now. It may be open in another program."
TEXT_ID_FILE = "The id in the text is not the same as the name of the file, so this questionnaire cannot be used. Rename the file or change the id in the text."
TEXT_FOLDER_UNREADABLE = "The surveys folder cannot be read (no permission, or the drive is not there)."
TEXT_NOT_WRITTEN = "GazeWake could not save the questionnaire (the folder may be read-only, full, or on a drive that was disconnected)."
TEXT_NOT_REMOVED = "GazeWake could not remove the questionnaire (the folder may be read-only, or the file is open in another program)."
TEXT_TXT_HINT = ("{n} file{s} in the surveys folder end{e} in .toml.txt and {are} not read. Windows hides the real ending: save the file again with the ending "
                 ".toml only (in Notepad, choose 'All files' as the type).")
TEXT_MORE_FILES = f"The surveys folder holds more than {MAX_SURVEYS} questionnaire files. Only the first {MAX_SURVEYS} are shown."


def limits() -> dict:
    """The limits of the store in the words of a route's answer."""
    return {"surveys": MAX_SURVEYS, "answers": MAX_ANSWERS, "answer_surveys": MAX_ANSWER_SURVEYS, "file_bytes": MAX_FILE_BYTES, "set_items": MAX_SET_ITEMS}


# ---------------------------------------------------------------------------------------------------------------------------------
# refusals
# ---------------------------------------------------------------------------------------------------------------------------------
class Refused(ValueError):
    """A request the store will not carry out. str() is ONE plain sentence; `.code` is a short snake_case word; `.fields` holds extra numbers or words for the
    answer (for example the position `index` of the answer that was refused). A route answers 400 with it."""

    def __init__(self, code: str, message: str, **fields):
        super().__init__(message)
        self.code, self.fields = code, fields


class InvalidDefinition(Refused):
    """A questionnaire text that survey.parse_definition does not accept. `.errors` is its list of problems ({line, column, message, code, question})."""

    def __init__(self, errors: list, message: str = TEXT_INVALID):
        super().__init__("invalid_questionnaire", message)
        self.errors = errors


class DefinitionConflict(Exception):
    """The questionnaire file is not the one the caller loaded (changed by hand, saved in another window, removed or dropped in). `.etag` is the etag of the
    file now, None when there is none."""

    def __init__(self, etag: str | None):
        super().__init__(TEXT_CHANGED_ELSEWHERE)
        self.etag = etag


def _plain_folder_error(e: StoreError) -> StoreError:
    """The refusal of a folder, without the folder: the sentence for a network folder quotes the path that was given."""
    lines = str(e).split("\n")
    first = lines[0].split(": ")[0] if " is on a network: " in lines[0] else lines[0]
    return StoreError(" ".join([first if first.endswith(".") else first + "."] + lines[1:]))


def _checked_folder(folder) -> Path:
    try:
        return check_folder(folder)
    except StoreError as e:
        raise _plain_folder_error(e) from None


def _shown(name: str) -> str:
    return _CONTROL.sub("?", name)[:MAX_NAME_SHOWN]


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _finite(x) -> bool:
    """A real number that is not NaN or infinity. (A whole number too large for a float, 10 ** 400, which a hand-edited file can hold, makes math.isfinite raise
    OverflowError: AnswerStore._parse catches that, so such a file is set aside like any other damaged one.)"""
    return _is_number(x) and math.isfinite(x)


def _encodable(s: str) -> bool:
    """False for a text with a lone surrogate (a hand-edited file can hold one in a JSON escape): it cannot be written out as UTF-8."""
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


# ---------------------------------------------------------------------------------------------------------------------------------
# 1. the questionnaires
# ---------------------------------------------------------------------------------------------------------------------------------
_FOLDER_LOCKS: dict[str, threading.RLock] = {}
_FOLDER_LOCKS_GUARD = threading.Lock()


def _folder_lock(folder: Path) -> threading.RLock:
    """The ONE lock of a surveys folder in this program (compare the etag, then write, must not interleave with another save or a remove)."""
    where = os.path.normcase(os.path.abspath(folder))
    with _FOLDER_LOCKS_GUARD:
        lock = _FOLDER_LOCKS.get(where)
        if lock is None:
            lock = _FOLDER_LOCKS[where] = threading.RLock()
        return lock


def _plain_file(st: os.stat_result) -> bool:
    """True for an ordinary file: not a folder, not a link, not another reparse point (a junction or a cloud placeholder)."""
    return stat.S_ISREG(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & _REPARSE)


def _entry_error(message: str, code: str) -> dict:
    return {"line": None, "column": None, "message": message, "code": code, "question": None}


class DefinitionFolder:
    """The surveys folder of one notes folder. Cheap to make (nothing is read until a method is called); one lock per folder serves all instances."""

    def __init__(self, notes_folder):
        self.notes = _checked_folder(notes_folder)
        self.folder = self.notes / SURVEYS_FOLDER

    # ---- reading
    def _read_bytes(self, path: Path) -> bytes | None:
        """At most MAX_DEFINITION_BYTES + 1 bytes of the file, or None when there is none. A virus scanner or a sync program may hold it for a moment: a few
        short retries. Raises OSError when it stays unreadable."""
        last: OSError | None = None
        for attempt in range(4):
            try:
                with open(path, "rb") as f:
                    return f.read(survey.MAX_DEFINITION_BYTES + 1)
            except FileNotFoundError:
                return None
            except PermissionError as e:
                last = e
                if attempt < 3:
                    time.sleep(0.03 * (attempt + 1))
                    continue
            except OSError as e:
                last = e
            break
        raise last if last is not None else OSError()

    @staticmethod
    def entry_from_bytes(sid: str, raw: bytes) -> dict:
        """The description of a questionnaire from the bytes of its file (see api_survey for the shape). Never raises."""
        parsed = survey.parse_definition(raw)
        errors = list(parsed["errors"])
        definition = parsed["definition"] if parsed["ok"] else None
        if definition is not None and definition["id"] != sid:
            definition, errors = None, [_entry_error(TEXT_ID_FILE, "id_mismatch")]
        try:
            text = raw.decode("utf-8-sig") if len(raw) <= survey.MAX_DEFINITION_BYTES else ""
        except UnicodeDecodeError:
            text = ""
        counts = survey.summarize(definition) if definition is not None else {"title": None, "questions": 0, "after": 0, "at": 0}
        return {"id": sid, "file": f"{sid}.toml", "ok": definition is not None, "etag": survey.etag_of(raw), "title": counts["title"], "questions": counts["questions"],
                "after": counts["after"], "at": counts["at"], "size": len(raw), "text": text, "definition": definition, "errors": errors,
                "problem": errors[0]["message"] if errors else None}

    def _unusable_name(self, name: str) -> dict:
        return {"id": None, "file": _shown(name), "ok": False, "etag": None, "title": None, "questions": 0, "after": 0, "at": 0, "size": None, "text": "",
                "definition": None, "errors": [_entry_error(TEXT_BAD_FILE_NAME, "bad_file_name")], "problem": TEXT_BAD_FILE_NAME}

    def list(self) -> dict:
        """{"surveys": [entry, ...], "notes": [sentence, ...]}: every `.toml` file of the folder, by name, at most MAX_SURVEYS. Creates nothing (also not the
        folder). A file with an unusable name is listed but not opened; a link is skipped; `.tmp`, `.removed` and `.removed<n>` files are not listed."""
        try:
            scan = list(os.scandir(self.folder))
        except (FileNotFoundError, NotADirectoryError):
            return {"surveys": [], "notes": []}
        except OSError:
            raise StoreError(TEXT_FOLDER_UNREADABLE) from None
        names: list[tuple[str, os.DirEntry]] = []
        hints = 0
        for e in scan:
            name = e.name                                            # (only a name that ENDS in .toml is a questionnaire: `<id>.toml.<random>.tmp`, `.toml.removed<n>` and `.bad` are not)
            if _HINT_NAME.fullmatch(name):
                hints += 1
                continue
            if _TOML_NAME.fullmatch(name):
                names.append((name, e))
        names.sort(key=lambda t: t[0])
        notes: list[str] = []
        if hints:
            notes.append(TEXT_TXT_HINT.format(n=hints, s="" if hints == 1 else "s", e="s" if hints == 1 else "", are="is" if hints == 1 else "are"))
        out: list[dict] = []
        for name, e in names:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if not _plain_file(st):
                continue                                              # a folder or a link: not followed
            if len(out) >= MAX_SURVEYS:
                notes.append(TEXT_MORE_FILES)
                break
            sid = name[:-5]
            if not name.endswith(".toml") or survey.check_id(sid) is not None:
                out.append(self._unusable_name(name))                  # never opened: the name could be a device name, or hold anything
                continue
            try:
                raw = self._read_bytes(Path(e.path))
            except OSError:
                out.append({**self._unusable_name(name), "id": sid, "file": name, "errors": [_entry_error(TEXT_UNREADABLE, "unreadable")], "problem": TEXT_UNREADABLE})
                continue
            if raw is not None:
                out.append(self.entry_from_bytes(sid, raw))
        return {"surveys": out, "notes": notes}

    def read(self, sid: str) -> dict | None:
        """The entry of one questionnaire, or None when there is no (usable) file of that id. Raises Refused for an id that is not one, StoreError when the
        file cannot be read."""
        problem = survey.check_id(sid)
        if problem is not None:
            raise Refused("bad_id", problem)
        path = self.folder / f"{sid}.toml"
        try:
            st = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            raise StoreError(TEXT_FOLDER_UNREADABLE) from None
        if not _plain_file(st):
            return None
        try:
            raw = self._read_bytes(path)
        except OSError:
            raise StoreError(TEXT_UNREADABLE) from None
        return None if raw is None else self.entry_from_bytes(sid, raw)

    # ---- writing
    def _current(self, sid: str) -> tuple[Path, bytes | None]:
        """(path, the bytes now or None when there is no file). Raises Refused when the name is taken by a link or a folder, StoreError when unreadable."""
        path = self.folder / f"{sid}.toml"
        try:
            st = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return path, None
        except OSError:
            raise StoreError(TEXT_FOLDER_UNREADABLE) from None
        if not _plain_file(st):
            raise Refused("file_blocked", TEXT_NOT_A_FILE)
        try:
            return path, self._read_bytes(path)
        except OSError:
            raise StoreError(TEXT_UNREADABLE) from None

    def _count_files(self) -> int:
        try:
            return sum(1 for e in os.scandir(self.folder) if _TOML_NAME.fullmatch(e.name))
        except OSError:
            return 0

    def _remove_stale_temp_files(self) -> None:
        """Leftovers of a crash between 'temporary file written' and 'swapped in' (`<id>.toml.<random>.tmp`). Only old ones: another save may be writing."""
        try:
            for e in os.scandir(self.folder):
                if _STALE_TEMP_NAME.fullmatch(e.name):
                    try:
                        if time.time() - e.stat(follow_symlinks=False).st_mtime > STALE_TEMP_SECONDS:
                            os.unlink(e.path)
                    except OSError:
                        pass
        except OSError:
            pass

    def save(self, sid: str, text, etag) -> dict:
        """Save `text` as the questionnaire `sid`; `etag` is the etag of the file as the caller loaded it, or None for a new questionnaire (which never
        replaces a file that is there). Returns the entry of what was written. Raises Refused (a bad id, a text that is not text, the id of the text is not
        `sid`, too many questionnaires, the name is taken by a link), InvalidDefinition (the text has problems), DefinitionConflict (the file is not the one
        the caller loaded) or StoreError (disk). Nothing is written, and no folder made, when it raises."""
        problem = survey.check_id(sid)
        if problem is not None:
            raise Refused("bad_id", problem)
        if etag is not None and not isinstance(etag, str):
            raise Refused("bad_etag", TEXT_BAD_ETAG)
        if not isinstance(text, str):
            raise Refused("bad_text", TEXT_NOT_TEXT)
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            raise Refused("bad_text", TEXT_BAD_CHAR) from None
        parsed = survey.parse_definition(data)
        if not parsed["ok"]:
            errors = parsed["errors"]
            raise InvalidDefinition(errors, (TEXT_INVALID + " " + errors[0]["message"]) if errors and len(errors[0]["message"]) < 300 else TEXT_INVALID)
        if parsed["definition"]["id"] != sid:
            raise Refused("id_mismatch", TEXT_ID_MISMATCH)
        with _folder_lock(self.folder):
            path, current = self._current(sid)
            if (None if current is None else survey.etag_of(current)) != etag:
                raise DefinitionConflict(None if current is None else survey.etag_of(current))
            if current is None and self._count_files() >= MAX_SURVEYS:
                raise Refused("too_many_surveys", TEXT_TOO_MANY)
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._remove_stale_temp_files()
                atomic_write(path, data)
            except OSError:
                raise StoreError(TEXT_NOT_WRITTEN) from None
        return self.entry_from_bytes(sid, data)

    def remove(self, sid: str, etag) -> None:
        """Take the questionnaire out of the list by RENAMING its file to `<id>.toml.removed` (`.removed2`, ... when the name is taken); nothing is deleted.
        `etag` must be the etag the caller loaded. Raises Refused (bad id; no such questionnaire: code "unknown_survey"), DefinitionConflict or StoreError."""
        problem = survey.check_id(sid)
        if problem is not None:
            raise Refused("bad_id", problem)
        if not isinstance(etag, str):
            raise Refused("bad_etag", "The etag of the questionnaire is needed to remove it.")
        with _folder_lock(self.folder):
            path, current = self._current(sid)
            if current is None:
                raise Refused("unknown_survey", "GazeWake has no questionnaire with that id.")
            if survey.etag_of(current) != etag:
                raise DefinitionConflict(survey.etag_of(current))
            for n in range(1, 1000):
                target = path.with_name(path.name + (".removed" if n == 1 else f".removed{n}"))
                if os.path.lexists(target):
                    continue
                try:
                    _replace(str(path), target)
                except OSError:
                    raise StoreError(TEXT_NOT_REMOVED) from None
                return
            raise StoreError(TEXT_NOT_REMOVED)


# ---------------------------------------------------------------------------------------------------------------------------------
# 2. the answers
# ---------------------------------------------------------------------------------------------------------------------------------
def _clean_value(v):
    """The stored value `v` when it has a shape an answer can have (None, bool, a finite number, short text, a list of short texts), else the marker _BAD."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if abs(v) <= survey.NUMBER_LIMIT else _BAD
    if isinstance(v, float):
        return v if math.isfinite(v) and abs(v) <= survey.NUMBER_LIMIT else _BAD
    if isinstance(v, str):
        return v if len(v) <= survey.MAX_TEXT_ANSWER_CHARS and not CONTROL_MULTILINE_RE.search(v) and _encodable(v) else _BAD
    if isinstance(v, list):
        if len(v) > survey.MAX_CHOICES or not all(isinstance(x, str) and len(x) <= 2 * survey.MAX_CHOICE_CHARS and not CONTROL_MULTILINE_RE.search(x) and _encodable(x) for x in v):
            return _BAD
        return list(v)
    return _BAD


_BAD = object()
_RECORD_KEYS = {"id", "q", "t_ms", "v", "skipped", "src", "batch", "t_file_ms"}
_INFO_FIELDS = {"offset_min": (int, 10 ** 6), "rows": (int, 10 ** 6)}
_INFO_TEXT = {"time_format": 16, "time_zone": 64, "encoding": 20}


def _clean_record(r) -> dict | None:
    """One stored answer in the fixed key order, or None when it is not a well-formed one. STRUCTURE only: it is not judged against a questionnaire."""
    if type(r) is not dict or set(r) - _RECORD_KEYS:
        return None
    rid, q, t, v = r.get("id"), r.get("q"), r.get("t_ms"), _clean_value(r.get("v"))
    if not (isinstance(rid, str) and ID_RE.fullmatch(rid) and isinstance(q, str) and SID_RE.fullmatch(q) and v is not _BAD):
        return None
    if t is not None and not (_finite(t) and abs(t) <= MAX_T_MS):
        return None
    skipped = r.get("skipped", False)
    if not isinstance(skipped, bool) or (skipped and v is not None):
        return None
    src = r.get("src")
    if src not in ("viewer", "import"):
        return None
    out = {"id": rid, "q": q, "t_ms": None if t is None else float(t), "v": v}
    if skipped:
        out["skipped"] = True
    out["src"] = src
    batch, t_file = r.get("batch"), r.get("t_file_ms")
    if src == "import":
        if not (isinstance(batch, str) and BATCH_RE.fullmatch(batch)) or (t_file is not None and not (_finite(t_file) and abs(t_file) <= MAX_T_MS)):
            return None
        out["batch"] = batch
        out["t_file_ms"] = None if t_file is None else float(t_file)
    elif "batch" in r or "t_file_ms" in r:
        return None
    return out


def _clean_info(info) -> dict | None:
    if type(info) is not dict or set(info) - set(_INFO_FIELDS) - set(_INFO_TEXT):
        return None
    out = {}
    for key, (kind, bound) in _INFO_FIELDS.items():
        v = info.get(key, 0)
        if type(v) is not kind or abs(v) > bound:
            return None
        out[key] = v
    for key, n in _INFO_TEXT.items():
        v = info.get(key, "")
        if not isinstance(v, str) or len(v) > n or _CONTROL.search(v) or not _encodable(v):
            return None
        out[key] = v
    return out


def _clean_sections(raw) -> dict | None:
    """{"<sid>": {"answers": [...], "imports": {...}}} cleaned, or None when anything is not well formed (the file is then set aside)."""
    if type(raw) is not dict or len(raw) > MAX_ANSWER_SURVEYS:
        return None
    out: dict = {}
    total = 0
    for sid, section in raw.items():
        if not (isinstance(sid, str) and SID_RE.fullmatch(sid) and type(section) is dict and set(section) <= {"answers", "imports"}):
            return None
        answers, imports = section.get("answers"), section.get("imports", {})
        if not isinstance(answers, list) or type(imports) is not dict or len(imports) > MAX_IMPORTS:
            return None
        total += len(answers)
        if total > MAX_ANSWERS:
            return None
        clean, seen = [], set()
        for a in answers:
            c = _clean_record(a)
            if c is None or c["id"] in seen:
                return None
            seen.add(c["id"])
            clean.append(c)
        info = {}
        for batch, i in imports.items():
            ci = _clean_info(i)
            if not (isinstance(batch, str) and BATCH_RE.fullmatch(batch)) or ci is None:
                return None
            info[batch] = ci
        if clean or info:
            out[sid] = {"answers": clean, "imports": info}
    return out


class AnswerStore:
    """The answers file of one recording. Several threads (and several library entries that are copies of one export, through shared_store) use one store."""

    def __init__(self, folder, key: str):
        if not (isinstance(key, str) and KEY_RE.fullmatch(key)):
            raise ValueError("The store key must be 16 lowercase hex characters.")
        self.folder = _checked_folder(folder)
        self.key = key
        self.path = self.folder / f"{ANSWERS_PREFIX}{key}.json"
        self.revision = 0
        self.load_note: str | None = None                    # set when a damaged file was set aside: plain words for the user
        self._sections: dict = {}
        self._stamp = b""                                    # fingerprint of the file as this store last read or wrote it
        self._lock = threading.Lock()
        with self._lock:
            self._sync()

    # ---- reading
    def document(self) -> dict:
        """{"version": 1, "revision": n, "surveys": {sid: {"answers": [...], "imports": {...}}}} of what is in the file now, as a copy the caller may change.
        Without a file: revision 0 and no questionnaires. Never writes anything, not even the folder."""
        with self._lock:
            self._sync_quietly()
            return {"version": VERSION, "revision": self.revision, "surveys": copy.deepcopy(self._sections)}

    def current_revision(self) -> int:
        with self._lock:
            self._sync_quietly()
            return self.revision

    def _sync_quietly(self) -> None:
        """For answering a read: when the file cannot be read right now, serve what is held in memory instead of failing."""
        try:
            self._sync()
        except StoreError:
            pass

    def _read_file(self) -> bytes | None:
        """The bytes of the file (at most MAX_FILE_BYTES + 1 of them), or None if there is none. A virus scanner or a sync program may hold it for a moment."""
        for attempt in range(4):
            try:
                with open(self.path, "rb") as f:
                    return f.read(MAX_FILE_BYTES + 1)
            except FileNotFoundError:
                return None
            except PermissionError:
                if attempt < 3:
                    time.sleep(0.03 * (attempt + 1))
                    continue
            except OSError:
                pass
            break
        raise StoreError("The saved survey answers for this recording cannot be read (no permission, or the file is in use).")

    def _sync(self) -> bool:
        """Bring memory up to date with the file (call with the lock held). Returns True when the file holds something new (another window saved). A file
        that vanished or became unreadable leaves what this store holds untouched; the next save writes it out again."""
        raw = self._read_file()
        stamp = _stamp_of(raw)
        if stamp == self._stamp:
            return False
        if raw is None:
            self._stamp = stamp
            return False
        parsed = self._parse(raw)
        if parsed is None:
            self._set_aside()
            self._stamp = b""
            return False
        self.revision, self._sections = parsed
        self._stamp = stamp
        return True

    @staticmethod
    def _parse(raw: bytes) -> tuple[int, dict] | None:
        if len(raw) > MAX_FILE_BYTES:
            return None
        try:
            doc = loads_strict(raw.decode("utf-8-sig"))
            rev = doc.get("revision") if isinstance(doc, dict) else None
            if not (isinstance(doc, dict) and set(doc) <= {"version", "revision", "surveys"} and type(doc.get("version")) is int and doc["version"] == VERSION
                    and type(rev) is int and 0 <= rev <= MAX_REVISION):
                return None
            sections = _clean_sections(doc.get("surveys", {}))
            return None if sections is None else (rev, sections)
        except (ValueError, RecursionError, OverflowError):    # UnicodeDecodeError is a ValueError; so is JSONDecodeError
            return None

    def _set_aside(self) -> None:
        bad = self.path.with_name(self.path.name + ".bad")
        n = 1
        while bad.exists():
            n += 1
            bad = self.path.with_name(f"{self.path.name}.bad{n}")
        try:
            _replace(str(self.path), bad)                     # (retries a few times: a virus scanner or a sync program may still hold the file it has just read)
        except OSError:
            raise StoreError("The saved survey answers for this recording are damaged and could not be set aside.") from None
        held = self.revision > 0 or bool(self._sections)
        self.load_note = ("The saved survey answers for this recording could not be read, so " + ("the answers from before are kept. " if held else "the list starts empty. ")
                          + "The damaged file was kept in GazeWake's notes folder with the ending .bad.")

    # ---- writing
    def apply(self, sid: str, definition: dict | None, *, expected_revision: int | None, set_items=(), remove_ids=(), clear: bool = False,
              duration_ms: float | None = None, imports: dict | None = None, from_import: bool = False) -> int:
        """Carry out one request on the answers of the questionnaire `sid`, all or nothing, and return the revision (a request that changes nothing writes
        nothing and returns the current revision). Order: `clear` (every answer of the questionnaire goes), then `remove_ids`, then `set_items`.
          definition        the questionnaire as it is now (survey.parse_definition(...)["definition"]); needed for `set_items`, not for clearing or removing
          expected_revision what the caller last saw (None = do not check, the new revision still builds on the newest one)
          set_items         a viewer's answers {"q", "t_ms", "v", "skipped"?, "id"?}: with "id" that answer is replaced (it becomes the viewer's own; its import
                            batch is dropped), without one a new answer is added, except that a question asked once after the walk keeps ONE answer: the new one
                            replaces it. With from_import=True the items are those of survey_import.commit()["set"] (they carry src, batch and t_file_ms, and
                            are always new)
          imports           {batch: {"offset_min", "time_format", "time_zone", "encoding", "rows"}} of the import(s) in `set_items`
        Raises Refused (code and sentence; `.fields["index"]` is the position of the item in `set_items`), Conflict (somebody saved in between) or StoreError."""
        if expected_revision is not None and not (type(expected_revision) is int):
            raise Refused("bad_revision", "The revision must be a whole number or null.")
        if not (isinstance(sid, str) and SID_RE.fullmatch(sid)):
            raise Refused("bad_id", survey.check_id(sid) or "The id of the questionnaire cannot be used.")
        remove = list(dict.fromkeys(remove_ids))
        if len(set_items) > (MAX_ANSWERS if from_import else MAX_SET_ITEMS) or len(remove) > MAX_ANSWERS:
            raise Refused("too_many_items", f"A request can change at most {MAX_SET_ITEMS} answers at a time.")
        if set_items and (definition is None or definition.get("id") != sid):
            raise Refused("survey_invalid", "The questionnaire cannot be used at the moment, so no answer can be added.")
        clean_imports = {}
        for batch, info in (imports or {}).items():
            ci = _clean_info(info)
            if not (isinstance(batch, str) and BATCH_RE.fullmatch(batch)) or ci is None:
                raise Refused("bad_request", "The description of the import cannot be used.")
            clean_imports[batch] = ci
        with self._lock:
            changed = self._sync()                           # the file first: it is the truth, memory only a copy of it
            if expected_revision is not None and (changed or expected_revision != self.revision):
                raise Conflict(self.revision)
            sections = copy.deepcopy(self._sections)
            section = sections.get(sid) or {"answers": [], "imports": {}}
            answers: list[dict] = section["answers"]
            if clear:
                answers = []
            else:
                have = {a["id"] for a in answers}
                for rid in remove:
                    if rid not in have:
                        raise Refused("unknown_answer", "An answer that you want to remove is not in this recording any more. Load the page again.")
                gone = set(remove)
                answers = [a for a in answers if a["id"] not in gone]
            taken = {a["id"] for s in sections.values() for a in s["answers"]}
            for index, item in enumerate(set_items):
                answers = self._set_one(answers, item, index, definition, duration_ms, from_import, taken)
            imp = {**section["imports"], **clean_imports}
            used = {a.get("batch") for a in answers}
            imp = {b: i for b, i in imp.items() if b in used}
            if answers or imp:
                sections[sid] = {"answers": answers, "imports": imp}
            else:
                sections.pop(sid, None)
            if sections == self._sections:
                return self.revision                         # nothing changes: no new file, no new revision
            return self._write(sections)

    def clear_all(self, expected_revision: int | None) -> int:
        """Erase the answers of EVERY questionnaire of this recording (the file stays, with nothing in it, and the revision goes up). Raises Conflict or
        StoreError; a recording without answers is left alone (no file is made) and the current revision is returned."""
        if expected_revision is not None and not (type(expected_revision) is int):
            raise Refused("bad_revision", "The revision must be a whole number or null.")
        with self._lock:
            changed = self._sync()
            if expected_revision is not None and (changed or expected_revision != self.revision):
                raise Conflict(self.revision)
            return self._write({}) if self._sections else self.revision

    def _write(self, sections: dict) -> int:
        """Save `sections` as the new content (call with the lock held, after the file was read and the revision checked). Returns the new revision."""
        if len(sections) > MAX_ANSWER_SURVEYS:
            raise Refused("too_many_surveys", f"A recording keeps answers for at most {MAX_ANSWER_SURVEYS} questionnaires.")
        if sum(len(s["answers"]) for s in sections.values()) > MAX_ANSWERS:
            raise Refused("too_many_answers", f"A recording keeps at most {MAX_ANSWERS} survey answers.")
        if any(len(s["imports"]) > MAX_IMPORTS for s in sections.values()):          # (the reader refuses such a file as damaged: never write one)
            raise Refused("too_many_imports", f"A questionnaire keeps at most {MAX_IMPORTS} imported files for one recording. Replace an earlier import, or remove its answers, first.")
        new = self.revision + 1
        try:
            data = json.dumps({"version": VERSION, "revision": new, "surveys": sections}, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except ValueError:                                    # (UnicodeEncodeError is one: a text with a lone surrogate; the checks before this make it unreachable, this is the last net)
            raise Refused("bad_characters", "An answer has a character that cannot be saved.") from None
        if len(data) > MAX_FILE_BYTES:
            raise Refused("too_large", "The survey answers of this recording are too large to save. Remove some text answers first.")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            AnnotationStore._remove_stale_temp_files(self)        # (only needs .folder and .path: the same housekeeping as for the annotations)
            atomic_write(self.path, data)
        except OSError:
            raise StoreError("GazeWake could not save the survey answers (the folder may be read-only, full, or on a drive that was disconnected).") from None
        self.revision, self._sections, self._stamp = new, sections, _stamp_of(data)
        return new

    @staticmethod
    def _new_id(taken: set) -> str:
        while True:
            rid = secrets.token_hex(4)
            if rid not in taken:
                taken.add(rid)
                return rid

    def _set_one(self, answers: list, item, index: int, definition: dict, duration_ms, from_import: bool, taken: set) -> list:
        allowed = {"q", "t_ms", "v", "skipped", "src", "batch", "t_file_ms"} if from_import else {"id", "q", "t_ms", "v", "skipped"}
        if type(item) is not dict or set(item) - allowed:
            raise Refused("bad_request", "An answer needs the fields q, t_ms and v (and skipped, or id to change an answer), and no others.", index=index)
        core = {k: item[k] for k in ("q", "t_ms", "v", "skipped") if k in item}
        verdict = survey.check_answer_record(definition, core, duration_ms)
        if not verdict["ok"]:
            raise Refused(verdict["code"] or "bad_record", verdict["reason"] or "This answer cannot be used.", index=index)
        rec = dict(verdict["record"])
        if rec["t_ms"] is not None:
            rec["t_ms"] = survey.snap_t_ms(rec["t_ms"])
        question = next(q for q in definition["questions"] if q["id"] == rec["q"])
        if from_import:
            batch, t_file = item.get("batch"), item.get("t_file_ms")
            if item.get("src") != "import" or not (isinstance(batch, str) and BATCH_RE.fullmatch(batch)) or (t_file is not None and not (_finite(t_file) and abs(t_file) <= MAX_T_MS)):
                raise Refused("bad_request", "An imported answer needs the number of its import and the time as the file wrote it.", index=index)
            if question["when"] == "after" and any(a["q"] == rec["q"] and a["t_ms"] is None for a in answers):
                raise Refused("after_exists", "A question that is asked once after the walk has an answer already.", index=index)
            rec.update(id=self._new_id(taken), src="import", batch=batch, t_file_ms=None if t_file is None else float(t_file))
            return answers + [self._ordered(rec)]
        rec["src"] = "viewer"
        wanted = item.get("id")
        if wanted is not None:
            if not (isinstance(wanted, str) and wanted in {a["id"] for a in answers}):
                raise Refused("unknown_answer", "An answer that you want to change is not in this recording any more. Load the page again.", index=index)
            if any(a["id"] == wanted and a["q"] != rec["q"] for a in answers):
                raise Refused("bad_request", "An answer cannot be moved to another question.", index=index)
            rec["id"] = wanted
            return [self._ordered(rec) if a["id"] == wanted else a for a in answers]
        if question["when"] == "after":
            same = [i for i, a in enumerate(answers) if a["q"] == rec["q"] and a["t_ms"] is None]
            if same:
                rec["id"] = answers[same[0]]["id"]
                out = [a for i, a in enumerate(answers) if i not in same[1:]]
                return [self._ordered(rec) if a["id"] == rec["id"] else a for a in out]
        rec["id"] = self._new_id(taken)
        return answers + [self._ordered(rec)]

    @staticmethod
    def _ordered(rec: dict) -> dict:
        """The record in the fixed key order of the file."""
        out = {"id": rec["id"], "q": rec["q"], "t_ms": rec["t_ms"], "v": rec["v"]}
        if rec.get("skipped"):
            out["skipped"] = True
        out["src"] = rec["src"]
        if rec["src"] == "import":
            out["batch"], out["t_file_ms"] = rec["batch"], rec["t_file_ms"]
        return out


# ---------------------------------------------------------------------------------------------------------------------------------
# one store per file in this program
# ---------------------------------------------------------------------------------------------------------------------------------
_STORES: dict[tuple[str, str], AnswerStore] = {}
_STORES_LOCK = threading.Lock()


def shared_store(folder, key: str) -> AnswerStore:
    """The one AnswerStore of this program for the file (folder, key): two library entries that are copies of one export share the key, so they share the
    store, its revision and its lock."""
    where = (os.path.normcase(os.path.abspath(folder)), key)
    with _STORES_LOCK:
        store = _STORES.get(where)
        if store is None:
            store = _STORES[where] = AnswerStore(folder, key)
        return store
