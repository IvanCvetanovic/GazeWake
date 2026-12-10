"""Refuse a commit (or a folder of delivered files) that would put personal research data into git history.

    python -I -B -X utf8 tools/check_staged.py                  # checks what is STAGED in git (run by .githooks/pre-commit)
    python -I -B -X utf8 tools/check_staged.py --scan <folder>  # checks every file below a folder, without git (for deliveries)
    python -I -B -X utf8 tools/check_staged.py --install-hook   # once per clone: tells git to run the check before every commit
(the first two also read the optional local blocklist of rule 9, when the file exists)

Reads staged files from the git index, never opens anything outside the repository (or the folder given to --scan) except the one optional blocklist file
next to this script (rule 9), standard library only.
Exit 0 = fine, 1 = blocked, 2 = could not check (also blocks).

Rules (a line containing the marker "synthetic-ok" is exempt from the text rules - use it only for made-up values in test fixtures and examples):
  1. file types that hold recordings or personal data are never allowed, even if forced with git add -f: video, audio, zip and other archives, gpx / tcx /
     kml / geojson tracks, sqlite databases, parquet / numpy / pickle / hdf5 / matlab dumps, spreadsheets (xlsx, xls, ods) and shortcuts - also when
     the name only HIDES the type: walk.gpx.bak, scene.mp4.old, export.zip.001, data.sqlite-wal;
  2. nothing below data/, cache/ or tmp/;
  3. no file larger than 300 KB (vendored JavaScript libraries below a folder called vendor/ may be up to 2 MB);
  4. only text files (a binary file is refused: pictures must be generated and reviewed by a person first);
  5. files that hold secrets (.env, private keys, .netrc ...) and the Mac's .DS_Store;
  6. tables of numbers: a .csv / .tsv / .dat / .ndjson / .jsonl file (also under a name that dresses it up: walk.csv.bak, walk.csv.1, walk.csv.txt) of more
     than 50 lines or 20 KB, and a line with 40 or more numbers in a row in a
     data-like file (.csv .tsv .json .geojson .txt .dat .xml .log .ndjson .jsonl) - exports of real data look like that, code and documents do not;
  7. text that carries binary data: a run of 200 or more base64 characters (an image or a file pasted into text, a data: URI);
  8. text patterns that look like identifiers of real recordings or real people: Empatica participant ids (dddd-d-d-dddddddd), UUIDs (recording /
     section / wearer ids of the eye tracker) and Windows or macOS user-folder paths;
  9. an OPTIONAL local blocklist of the owner of the PC: the file tools/local_blocklist.txt next to this script. It is never committed (.gitignore lists
     it, and this check refuses to stage it or any file named like it), so the real names and places that must never be published are known only on
     the PC that needs the protection. One entry per line; blank lines and lines that start with # are ignored:
        a word or a phrase                          any text line and any file name that contains it, in any letter case (the marker does NOT excuse it)
        box: lat_min lat_max lon_min lon_max        a line with a latitude inside the first range AND a longitude inside the second (numbers with at least
                                                    4 decimals, in any text file; the marker excuses the line)
        box-data: lat_min lat_max lon_min lon_max   the same, but only in the data-like files of rule 6
        box-any: lat_min lat_max lon_min lon_max    a number with at least 4 decimals inside EITHER range is enough (for a small area)
     Without the file only rules 1 to 8 apply. A file that exists but cannot be read, or has a bad line, stops the check (exit 2; the line NUMBER is
     named, the line never is). A message about an entry names its number, never the entry itself.
The patterns are shapes, not real values, so this file itself contains no personal data.
"""
import re
import subprocess
import sys
from pathlib import Path

BLOCKED_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".wav", ".m4a", ".m4v", ".mp3", ".flac", ".ogg", ".aac", ".wmv", ".flv",
               ".zip", ".7z", ".rar", ".gz", ".tgz", ".bz2", ".xz",
               ".gpx", ".tcx", ".fit", ".kml", ".kmz", ".geojson",
               ".sqlite", ".sqlite3", ".db", ".parquet", ".npy", ".npz", ".pkl", ".pickle", ".h5", ".hdf5", ".mat", ".feather", ".rds", ".rdata", ".sav", ".dta",
               ".xlsx", ".xls", ".xlsm", ".ods", ".numbers", ".pst", ".ost", ".lnk"}
BACKUP_EXT = {"bak", "old", "orig", "tmp", "temp", "copy", "save", "backup", "swp", "new", "1", "2", "3"}      # a last extension that hides what the file really is
BLOCKED_DIRS = ("data/", "cache/", "tmp/")
SECRET_NAME = re.compile(r"(?i)^(\.env(\.(?!example$|sample$|template$).*)?|\.netrc|\.npmrc|\.pypirc|\.pgpass|\.ds_store|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|"
                         r".*\.(pem|pfx|p12|key|keystore|kdbx)|credentials(\.[a-z]+)?)$")
SECRET_DIRS = (".ssh/", ".aws/", ".gnupg/")
MAX_BYTES, MAX_BYTES_VENDOR = 300_000, 2_000_000
TABLE_EXT = {".csv", ".tsv", ".dat", ".ndjson", ".jsonl"}
DATA_LIKE_EXT = TABLE_EXT | {".json", ".geojson", ".txt", ".xml", ".log"}
MAX_TABLE_LINES, MAX_TABLE_BYTES = 50, 20_000
NUMBER_RUN = re.compile(r"(?:[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*[,;\t ]\s*){39,}[-+]?\d")
BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
MARKER = "synthetic-ok"
PATTERNS = [
    ("Empatica participant id", re.compile(r"\b\d{4}-\d-\d-\d{8}\b")),
    ("UUID (recording / section / wearer id)", re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")),
    ("user-folder path", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+|/Users/[A-Za-z0-9_.-]+/|/home/[A-Za-z0-9_.-]+/")),
]
BLOCKLIST_FILE = Path(__file__).resolve().parent / "local_blocklist.txt"          # optional (rule 9); never committed: .gitignore, and LOCAL_ONLY_NAME below
LOCAL_ONLY_NAME = re.compile(r"(?i)^local[ _.-]?block[ _.-]?list")                 # the base name of that file and of every copy or backup of it
DECIMAL_NUMBER = re.compile(r"(?<![\w.])-?\d{1,3}\.\d{4,}(?!\w)")                      # a coordinate-like number: at least 4 decimals
BOX_KINDS = ("box", "box-data", "box-any")
BLOCKLIST_ENTRY_MIN = 3                                                                   # a shorter term would match half of every file


class BlocklistError(Exception):
    """The local blocklist exists but cannot be used. The check then stops instead of running without it. The message never holds the text of an entry."""


def load_blocklist(path: Path | None = None) -> list[tuple]:
    """The entries of the owner's local blocklist (rule 9): (line number, "term", folded text) or (line number, kind, lat_min, lat_max, lon_min, lon_max).
    No file means no entries (the public rules only). A file that cannot be read, or a line that cannot be understood, raises BlocklistError."""
    path = BLOCKLIST_FILE if path is None else Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise BlocklistError(f"the local blocklist {path.name} cannot be read ({e.__class__.__name__})") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BlocklistError(f"the local blocklist {path.name} is not UTF-8 text") from None
    entries: list[tuple] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        head, colon, rest = line.partition(":")
        if colon and head.strip().lower() in BOX_KINDS:
            try:
                lat0, lat1, lon0, lon1 = (float(x) for x in rest.replace(",", " ").split())
            except ValueError:
                raise BlocklistError(f"line {lineno} of the local blocklist {path.name} is a {head.strip().lower()}: line without four numbers") from None
            if not (-90 <= lat0 <= lat1 <= 90 and -180 <= lon0 <= lon1 <= 180):
                raise BlocklistError(f"line {lineno} of the local blocklist {path.name} is a box that is not lat_min <= lat_max within 90 and lon_min <= lon_max within 180")
            entries.append((lineno, head.strip().lower(), lat0, lat1, lon0, lon1))
        elif len(line) < BLOCKLIST_ENTRY_MIN:
            raise BlocklistError(f"line {lineno} of the local blocklist {path.name} is shorter than {BLOCKLIST_ENTRY_MIN} characters")
        else:
            entries.append((lineno, "term", line.casefold()))
    return entries


def box_hit(entry: tuple, line: str, data_like: bool) -> bool:
    """Does this text line hold a position (or, for box-any, a single coordinate) inside the box of a blocklist entry?"""
    _, kind, lat0, lat1, lon0, lon1 = entry
    if kind == "box-data" and not data_like:
        return False
    values = [float(x) for x in DECIMAL_NUMBER.findall(line)]
    in_lat = any(lat0 <= v <= lat1 for v in values)
    in_lon = any(lon0 <= v <= lon1 for v in values)
    return (in_lat or in_lon) if kind == "box-any" else (in_lat and in_lon)


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def extension(low: str) -> str:
    return "." + low.rsplit(".", 1)[-1] if "." in low.rsplit("/", 1)[-1] else ""


def hidden_type(low: str) -> str | None:
    """The blocked file type a name stands for, even when it is dressed up: walk.gpx.bak, scene.mp4.old, export.zip.001, data.sqlite-wal, x.db~."""
    segs = low.rsplit("/", 1)[-1].split(".")[1:]
    if not segs:
        return None
    last = re.sub(r"(-wal|-shm|-journal)$|~$", "", segs[-1])
    if "." + last in BLOCKED_EXT:
        return "." + last
    if segs[-1] in BACKUP_EXT or segs[-1].isdigit() or segs[-1].endswith("~"):
        return next(("." + seg for seg in segs[:-1] if "." + seg in BLOCKED_EXT), None)
    return None


def table_like(low: str) -> bool:
    """True for a table file, also when the name dresses it up: walk.csv.bak, walk.csv.1, walk.csv~, walk.csv.txt (a data-like last extension - .txt .json .xml .log - or a backup-like one counts as dress; `low` must already be lower case)."""
    segs = low.rsplit("/", 1)[-1].split(".")[1:]
    if not segs:
        return False
    if "." + segs[-1].rstrip("~") in TABLE_EXT:
        return True
    if segs[-1] in BACKUP_EXT or segs[-1].isdigit() or segs[-1].endswith("~") or "." + segs[-1] in DATA_LIKE_EXT:
        return any("." + seg in TABLE_EXT for seg in segs[:-1])
    return False


def check_file(name: str, blob_reader, size: int | None = None, blocklist=()) -> list[str]:
    """Problems of one file. `name` uses forward slashes; `blob_reader()` returns its bytes (called only when the name and size are acceptable).
    `blocklist` is the list that load_blocklist() returns (rule 9); the default, nothing, applies the public rules only."""
    low = name.lower()
    ext = extension(low)
    if LOCAL_ONLY_NAME.match(low.rsplit("/", 1)[-1]):
        return [f"{name}: a local blocklist (or a copy of one) holds the private words of one PC - never commit it"]
    for entry in blocklist:
        if entry[1] == "term" and entry[2] in name.casefold():
            return [f"{name}: the file name matches entry {entry[0]} of the local blocklist (the entry is not shown) - rename the file"]
    hidden = hidden_type(low)
    if hidden:
        return [f"{name}: file type {hidden} can hold recordings or personal data - never commit it"]
    if low.startswith(BLOCKED_DIRS) or "/data/" in low:
        return [f"{name}: lies in a data/cache/tmp folder - never commit it"]
    base = low.rsplit("/", 1)[-1]
    if SECRET_NAME.match(base) or any(d in "/" + low for d in ("/" + x for x in SECRET_DIRS)):
        return [f"{name}: looks like a file with secrets (keys, passwords, settings of one PC) - never commit it"]
    limit = MAX_BYTES_VENDOR if "/vendor/" in "/" + low else MAX_BYTES
    if size is not None and size > limit:
        return [f"{name}: {size / 1000:.0f} KB is larger than the allowed {limit // 1000} KB - recordings and exports are big, code is small"]
    blob = blob_reader()
    if len(blob) > limit:
        return [f"{name}: {len(blob) / 1000:.0f} KB is larger than the allowed {limit // 1000} KB - recordings and exports are big, code is small"]
    if b"\0" in blob[:4096]:
        return [f"{name}: binary file - only text files are allowed (images for the README must be synthetic: ask first)"]
    lines = blob.decode("utf-8", "replace").splitlines()
    table = table_like(low)
    if table and (len(lines) > MAX_TABLE_LINES or len(blob) > MAX_TABLE_BYTES):
        return [f"{name}: a table of {len(lines)} lines - exports of real data look like this (allowed: {MAX_TABLE_LINES} lines); make test tables at run time"]
    data_like = ext in DATA_LIKE_EXT or table
    problems = []
    for lineno, raw in enumerate(lines, 1):
        exempt = MARKER in raw
        if blocklist:
            folded = raw.casefold()
            for entry in blocklist:
                if entry[1] == "term":
                    if entry[2] in folded:                                      # the marker never excuses a word of the owner's private list
                        problems.append(f"{name}, line {lineno}: matches entry {entry[0]} of the local blocklist (the entry is not shown)")
                elif not exempt and box_hit(entry, raw, data_like):
                    problems.append(f"{name}, line {lineno}: a position inside the area of entry {entry[0]} of the local blocklist (the entry is not shown)")
        if exempt:
            continue
        for label, rx in PATTERNS:
            if rx.search(raw):
                problems.append(f"{name}, line {lineno}: looks like a {label}")
        if BASE64_RUN.search(raw):
            problems.append(f"{name}, line {lineno}: a long run of base64 characters - an image or a file pasted into text?")
        if data_like and NUMBER_RUN.search(raw):
            problems.append(f"{name}, line {lineno}: a row of 40 or more numbers - a table of measurements?")
    return problems


def report(problems: list[str]) -> int:
    if problems:
        print("GazeWake data check: BLOCKED - this looks like personal research data or real identifiers:")
        for p in problems:
            print("  - " + p)
        print("Remove it (in git: git restore --staged <file>). Test data must be made up; mark made-up values with the word 'synthetic-ok'.")
        return 1
    return 0


def scan_folder(folder: Path, blocklist: list[tuple] | None = None) -> int:
    """Check every file below a folder. `blocklist` None means: the entries of the local blocklist file next to this script, when there is one."""
    if blocklist is None:
        try:
            blocklist = load_blocklist()
        except BlocklistError as e:
            print(f"GazeWake data check: {e}, so the folder cannot be checked.")
            return 2
    problems = []
    n = 0
    for p in sorted(folder.rglob("*")):
        if p.is_file() and ".git" not in p.relative_to(folder).parts and "__pycache__" not in p.relative_to(folder).parts:
            n += 1
            rel = p.relative_to(folder).as_posix()
            problems += check_file(rel, p.read_bytes, p.stat().st_size, blocklist)
    rc = report(problems)
    if rc == 0:
        print(f"GazeWake data check: {n} files below {folder.resolve().name} look fine.")
    return rc


def install_hook() -> int:
    """Tell git (for this clone) to run .githooks/pre-commit: git does not do that by itself."""
    try:
        git("config", "core.hooksPath", ".githooks")
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"GazeWake data check: could not switch the commit check on ({e}). Run this inside the repository.")
        return 2
    print("GazeWake data check: switched on. Git now runs .githooks/pre-commit before every commit in this repository.")
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--scan":
        return scan_folder(Path(sys.argv[2]))
    if len(sys.argv) == 2 and sys.argv[1] == "--install-hook":
        return install_hook()
    try:
        names = [n for n in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").decode("utf-8", "replace").split("\0") if n]
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"GazeWake data check: could not ask git what is staged ({e}). Commit refused to be safe.")
        return 2
    try:
        blocklist = load_blocklist()
    except BlocklistError as e:
        print(f"GazeWake data check: {e}. Commit refused to be safe.")
        return 2
    problems = []
    for name in names:
        try:
            problems += check_file(name, lambda n=name: git("show", f":{n}"), None, blocklist)
        except (OSError, subprocess.CalledProcessError) as e:
            print(f"GazeWake data check: could not read {name} from the index ({e}). Commit refused to be safe.")
            return 2
    return report(problems)


if __name__ == "__main__":
    sys.exit(main())
