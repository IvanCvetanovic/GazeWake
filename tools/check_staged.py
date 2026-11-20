"""Refuse a commit (or a folder of delivered files) that would put personal research data into git history.

    python -I -B -X utf8 tools/check_staged.py                  # checks what is STAGED in git (run by .githooks/pre-commit)
    python -I -B -X utf8 tools/check_staged.py --scan <folder>  # checks every file below a folder, without git (for deliveries)
    python -I -B -X utf8 tools/check_staged.py --install-hook   # once per clone: tells git to run the check before every commit
(the first two also read the optional local blocklist of rule 9, when the file exists, and the manifest of the pictures of rule 4)

Reads staged files from the git index, never opens anything outside the repository (or the folder given to --scan) except the one optional blocklist file
next to this script (rule 9), standard library only.
Exit 0 = fine, 1 = blocked, 2 = could not check (also blocks).

Rules (a line containing the marker "synthetic-ok" is exempt from the text rules - use it only for made-up values in test fixtures and examples):
  1. file types that hold recordings or personal data are never allowed, even if forced with git add -f: video, audio, zip and other archives, gpx / tcx /
     kml / geojson tracks, sqlite databases, parquet / numpy / pickle / hdf5 / matlab dumps, spreadsheets (xlsx, xls, ods) and shortcuts - also when
     the name only HIDES the type: walk.gpx.bak, scene.mp4.old, export.zip.001, data.sqlite-wal;
  2. nothing below data/, cache/ or tmp/;
  3. no file larger than 300 KB (vendored JavaScript libraries below a folder called vendor/ may be up to 2 MB);
  4. only text files: a binary file is refused. The one narrow exception is a picture of MADE-UP data that a person has looked at, a screenshot for the README:
     assets/screenshots/<name>.png, listed in the text file assets/screenshots/MANIFEST.txt. That file has one line per picture,
         <sha256 hex of the file>  <file name>  <width>x<height>  <bytes>
     and '#' lines are comments (its header says that each picture shows MADE-UP demo data only, was made by tools/make_screenshots.py and was looked at by the
     maintainer before it was listed). A picture is accepted only if ALL of this holds: its name is one plain file name (letters, digits, - and _, then .png) directly in
     assets/screenshots/, in exactly that letter case; it is a real PNG (signature, IHDR first and once, at least one IDAT, IEND last, nothing after IEND, every length
     and checksum right) made of the chunks IHDR, PLTE, tRNS, IDAT, IEND, sRGB, gAMA, cHRM and pHYs only (so no tEXt, iTXt, zTXt, eXIf, iCCP, tIME or any other
     metadata); every one of those chunks holds exactly what its type holds and nothing else (sRGB 1 byte, gAMA 4, cHRM 32, pHYs 9, a palette only in a picture with
     a palette, tRNS as its colour type says, each of them once and before the picture data), and the picture data is one sound zlib stream that unpacks to exactly the
     rows its width, height and colour type need (every row starting with a filter byte of 0 to 4), with nothing after the stream: no text, comment or file can sit in
     a chunk of its own, in a chunk that is too long or behind the picture data. What is left, the pixels and a palette, is picture data that no rule can tell from
     a picture: that is what the manifest and the look of a person are for. Its width and height are at most 3000 pixels; rule 3 (300 KB) still holds; and the
     manifest lists it with the same sha256, size and dimensions. In a
     commit the manifest is read from the git index (what will be committed), never from the working folder; with --scan it is read from the scanned folder. Every
     other picture or binary file stays refused, wherever it lies, and so does a symbolic link anywhere. The manifest is a text file like any other: the text rules
     apply to it, and a line it cannot be read as is a problem. A picture can still show something it should not; the manifest is only the record that a person has
     looked at it. The functions png_facts, manifest_line and manifest_text below are for tools/make_screenshots.py;
  5. files that hold secrets (.env, private keys, .netrc ...) and the Mac's .DS_Store;
  6. tables of numbers: a .csv / .tsv / .dat / .ndjson / .jsonl file of more than 50 lines or 20 KB, and a line with 40 or more numbers in a row in a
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
import hashlib
import re
import struct
import subprocess
import sys
import zlib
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
SCREENSHOT_DIR = "assets/screenshots/"                                                    # rule 4: the one folder that may hold pictures (PNG files only) ...
SCREENSHOT_MANIFEST = SCREENSHOT_DIR + "MANIFEST.txt"                                      # ... and only those that this text file lists
SCREENSHOT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.png")                       # one plain file name, no path part, no dot but the last, no colon (an NTFS stream)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHUNKS = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"sRGB", b"gAMA", b"cHRM", b"pHYs")     # nothing that can carry text or metadata (tEXt, iTXt, zTXt, eXIf, iCCP, tIME ...)
PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}    # colour type -> the bit depths the PNG standard allows
MAX_PICTURE_SIDE = 3000                                                                   # pixels, width and height
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}                                                # colour type -> numbers per pixel
PNG_ONCE_BEFORE_DATA = (b"PLTE", b"tRNS", b"sRGB", b"gAMA", b"cHRM", b"pHYs")                    # these may come once, and only before the first IDAT
PNG_FIXED_LENGTH = {b"sRGB": 1, b"gAMA": 4, b"cHRM": 32, b"pHYs": 9}                              # their exact size in bytes: no room for text
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))      # (first column, first row, column step, row step) of the seven passes
PNG_READ_STEP = 1 << 20                                                                           # bytes unpacked at a time: a small file never makes a big buffer
MANIFEST_HEADER = ("# Pictures that may be committed (rule 4 of tools/check_staged.py). Each picture shows MADE-UP demo data only, was made by tools/make_screenshots.py",
                   "# and was looked at by the maintainer before it was listed. Change a picture and its line has to be written again, after somebody has looked at it again.",
                   "# One line per picture: <sha256 hex of the file>  <file name>  <width>x<height>  <bytes>")
MANIFEST_LINE = re.compile(r"([0-9a-f]{64}) +(\S+) +(\d{1,5})x(\d{1,5}) +(\d{1,9})")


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


# ---- rule 4: the pictures of assets/screenshots/ (pure functions: no file, no git; tools/make_screenshots.py uses them too)
def png_row_sizes(width: int, height: int, colour: int, depth: int, interlace: int) -> list[int]:
    """The size in bytes of every row of the unpacked picture data (its filter byte included), in the order in which the rows are stored."""
    bits = depth * PNG_CHANNELS[colour]
    sizes: list[int] = []
    for x0, y0, dx, dy in (ADAM7 if interlace else ((0, 0, 1, 1),)):
        w, h = -(-(width - x0) // dx), -(-(height - y0) // dy)
        if w > 0 and h > 0:
            sizes += [1 + (w * bits + 7) // 8] * h
    return sizes


def png_data_problem(data: bytes, sizes: list[int]) -> str | None:
    """None when the zlib stream `data` (the IDAT chunks joined) unpacks to exactly the rows of `sizes`, each starting with a filter byte of 0 to 4, with nothing after the
    stream; else what is wrong. At most PNG_READ_STEP bytes are held at a time and nothing beyond the expected size is unpacked, so a small file cannot swell."""
    rows, got, left, pending = iter(sizes), 0, 0, data
    unpacker = zlib.decompressobj()
    try:
        while True:
            out = unpacker.decompress(pending, PNG_READ_STEP)
            pending = unpacker.unconsumed_tail
            pos = 0
            while pos < len(out):
                if left == 0:
                    left = next(rows, 0)
                    if left == 0:
                        return "the picture data unpacks to more bytes than the size of the picture needs"
                    if out[pos] > 4:
                        return "a row of the picture data starts with a filter byte that does not exist (only 0 to 4 do)"
                step = min(left, len(out) - pos)
                pos, left, got = pos + step, left - step, got + step
            if unpacker.eof or not (out or pending):
                break
    except zlib.error:
        return "the picture data (IDAT) is not a sound zlib stream"
    if not unpacker.eof:
        return "the picture data (IDAT) ends before its zlib stream does"
    if unpacker.unused_data or pending:
        return "bytes follow the zlib stream inside the picture data (IDAT)"
    if got != sum(sizes):
        return f"the picture data unpacks to {got} bytes where the size of the picture needs {sum(sizes)}"
    return None


def png_chunk_problem(kind: bytes, body: bytes, colour: int, depth: int, palette: int) -> str | None:
    """What is wrong with the content of one of the chunks of PNG_ONCE_BEFORE_DATA in a picture of this colour type and bit depth (`palette` = entries of its PLTE so far), else None."""
    label = kind.decode("ascii", "replace")
    if kind in PNG_FIXED_LENGTH and len(body) != PNG_FIXED_LENGTH[kind]:
        return f"the chunk {label} is {len(body)} bytes long, a {label} chunk is exactly {PNG_FIXED_LENGTH[kind]}"
    if (kind == b"sRGB" and body[0] > 3) or (kind == b"pHYs" and body[8] > 1):
        return f"the chunk {label} holds a value that the PNG standard does not know"
    if kind == b"PLTE":
        if colour != 3:
            return "a PLTE chunk (palette) is only for a picture with a palette"
        if len(body) % 3 or not 3 <= len(body) <= 3 * 2 ** depth:
            return f"the PLTE chunk is not between 1 and {2 ** depth} colours of 3 bytes"
    if kind == b"tRNS":
        wanted = {0: (2, 2), 2: (6, 6), 3: (1, palette)}.get(colour)
        if wanted is None:
            return "a tRNS chunk is not for a picture that has an alpha channel"
        if not wanted[0] <= len(body) <= wanted[1]:
            return f"the tRNS chunk is {len(body)} bytes long, which does not fit this colour type"
    return None


def png_facts(data: bytes) -> tuple[tuple[int, int] | None, list[str]]:
    """((width, height), problems) of a PNG file, read chunk by chunk; the size is None when the file cannot be read as a PNG. The problems are plain phrases without the
    file name. A picture is sound when the list is empty: signature, IHDR first and once (13 bytes, sensible fields, both sides 1 to MAX_PICTURE_SIDE), only the chunks
    of PNG_CHUNKS, every length inside the file and every checksum right, the chunks of PNG_ONCE_BEFORE_DATA once each, before the picture data and with the content their
    type has (png_chunk_problem), the IDAT chunks in one piece and their data a sound zlib stream of exactly the rows the size needs (png_data_problem), IEND once and last,
    and not one byte after it."""
    if data[:8] != PNG_SIGNATURE:
        return None, ["it does not start with the PNG signature"]
    problems: list[str] = []
    size: tuple[int, int] | None = None
    header: tuple[int, int, int, int, int] | None = None                    # width, height, bit depth, colour type, interlace: set when all of it is sensible
    pos, count, ended, palette, closed = 8, 0, False, 0, False
    seen: set[bytes] = set()
    idat: list[bytes] = []
    while pos < len(data) and not ended:
        if pos + 12 > len(data):
            return None, ["it is cut short inside a chunk"]
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 12 + length
        if end > len(data):
            return None, ["a chunk is longer than the file"]
        body = data[pos + 8:pos + 8 + length]
        label = kind.decode("ascii", "replace") if kind.isalpha() else "?"
        if struct.unpack(">I", data[end - 4:end])[0] != zlib.crc32(kind + body):
            problems.append(f"the checksum of the chunk {label} is wrong")
        if kind not in PNG_CHUNKS:
            problems.append(f"the chunk {label} is not allowed (only " + ", ".join(k.decode() for k in PNG_CHUNKS) + "; text and metadata chunks are refused)")
        if count == 0:
            if kind != b"IHDR" or length != 13:
                return None, ["the first chunk is not an IHDR of 13 bytes"]
            width, height, depth, colour, compression, filtering, interlace = struct.unpack(">IIBBBBB", body)
            sides = 1 <= width <= MAX_PICTURE_SIDE and 1 <= height <= MAX_PICTURE_SIDE
            if not sides:
                problems.append(f"it is {width} x {height} pixels; at most {MAX_PICTURE_SIDE} x {MAX_PICTURE_SIDE} are allowed")
            known = depth in PNG_DEPTHS.get(colour, ()) and compression == 0 and filtering == 0 and interlace in (0, 1)
            if not known:
                problems.append("the IHDR holds a combination that the PNG standard does not know")
            if sides and known:
                header = (width, height, depth, colour, interlace)
            size = (width, height)
        elif kind == b"IHDR":
            problems.append("it has a second IHDR")
        if kind in PNG_ONCE_BEFORE_DATA:
            if kind in seen:
                problems.append(f"the chunk {label} comes more than once")
            if idat:
                problems.append(f"the chunk {label} comes after the picture data")
            seen.add(kind)
            if header is not None:
                if kind == b"PLTE":
                    palette = len(body) // 3
                found = png_chunk_problem(kind, body, header[3], header[2], palette)
                if found:
                    problems.append(found)
        if kind == b"IDAT":
            if closed:
                problems.append("the picture data (IDAT chunks) is not in one piece")
            idat.append(body)
        elif idat:
            closed = True
        if kind == b"IEND":
            ended = True
            if length:
                problems.append("the IEND chunk is not empty")
        count += 1
        pos = end
    if not ended:
        return None, ["there is no IEND chunk at the end"]
    if pos != len(data):
        problems.append(f"{len(data) - pos} bytes follow the IEND chunk")
    if not idat:
        problems.append("it has no picture data (IDAT)")
    if header is not None and header[3] == 3 and b"PLTE" not in seen:
        problems.append("a picture with a palette has no PLTE chunk")
    if header is not None and idat:
        found = png_data_problem(b"".join(idat), png_row_sizes(header[0], header[1], header[3], header[2], header[4]))
        if found:
            problems.append(found)
    return size, problems


def manifest_line(name: str, data: bytes) -> str:
    """The line of assets/screenshots/MANIFEST.txt for a picture: <sha256 hex>  <name>  <width>x<height>  <bytes>. ValueError, saying why, if the picture would be refused."""
    size, problems = png_facts(data)
    if not SCREENSHOT_NAME.fullmatch(name):
        raise ValueError(f"{name} is not a plain file name of the form <name>.png")
    if problems or size is None:
        raise ValueError(f"{name}: " + "; ".join(problems))
    return f"{hashlib.sha256(data).hexdigest()}  {name}  {size[0]}x{size[1]}  {len(data)}"


def manifest_text(pictures: dict[str, bytes]) -> str:
    """The whole text of assets/screenshots/MANIFEST.txt for pictures (file name -> bytes): the header and one line per picture in name order, with LF line ends."""
    return "\n".join([*MANIFEST_HEADER, *(manifest_line(name, pictures[name]) for name in sorted(pictures))]) + "\n"


def parse_manifest(text: str) -> tuple[dict[str, tuple[str, int, int, int]], list[tuple[int, str]]]:
    """(name -> (sha256, width, height, bytes), [(line number, problem)]) of the text of the manifest. Blank lines and '#' lines are skipped. A line that cannot be read, a
    name that is not a plain <name>.png and a name that is listed twice (which of the two would count?) are problems, and none of those names is listed."""
    entries: dict[str, tuple[str, int, int, int]] = {}
    problems: list[tuple[int, str]] = []
    twice: set[str] = set()
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = MANIFEST_LINE.fullmatch(line)
        if not m:
            problems.append((lineno, "not <sha256 hex (64 small letters or digits)>  <file name>  <width>x<height>  <bytes>"))
        elif not SCREENSHOT_NAME.fullmatch(m[2]):
            problems.append((lineno, "the file name is not one plain name of the form <name>.png"))
        elif m[2] in entries or m[2] in twice:
            problems.append((lineno, "this file name is listed twice"))
            entries.pop(m[2], None)
            twice.add(m[2])
        else:
            entries[m[2]] = (m[1], int(m[3]), int(m[4]), int(m[5]))
    return entries, problems


def check_picture(name: str, blob: bytes, manifest: dict | None) -> list[str]:
    """Rule 4 for one file whose name ends in .png. `manifest` is the first part of parse_manifest (None or empty: nothing is listed, so nothing is allowed)."""
    refusal = (f"{name}: binary file - only text files are allowed. The one exception is a picture of made-up data as {SCREENSHOT_DIR}<name>.png "
               f"that {SCREENSHOT_MANIFEST} lists (see rule 4 at the top of tools/check_staged.py)")
    if not name.startswith(SCREENSHOT_DIR):
        return [refusal]
    base = name[len(SCREENSHOT_DIR):]
    if not SCREENSHOT_NAME.fullmatch(base):
        return [f"{name}: a picture below {SCREENSHOT_DIR} must be one plain file name of the form <name>.png (letters, digits, - and _), not a path, not a subfolder, and with .png in small letters"]
    size, problems = png_facts(blob)
    if problems or size is None:
        return [f"{name}: not an acceptable PNG: " + "; ".join(problems)]
    entry = (manifest or {}).get(base)
    if entry is None:
        return [f"{name}: not listed in {SCREENSHOT_MANIFEST}. A picture is listed only after a person has looked at it: run tools/make_screenshots.py and read CONTRIBUTING.md"]
    sha, width, height, length = entry
    differs = [what for what, ok in (("sha256", hashlib.sha256(blob).hexdigest() == sha), ("size in bytes", len(blob) == length), ("width and height", size == (width, height))) if not ok]
    if differs:
        return [f"{name}: it is not the picture that {SCREENSHOT_MANIFEST} lists (the {', '.join(differs)} differ) - a changed picture has to be looked at again and listed again"]
    return []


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


def check_file(name: str, blob_reader, size: int | None = None, blocklist=(), manifest: dict | None = None) -> list[str]:
    """Problems of one file. `name` uses forward slashes; `blob_reader()` returns its bytes (called only when the name and size are acceptable).
    `blocklist` is the list that load_blocklist() returns (rule 9); the default, nothing, applies the public rules only.
    `manifest` is the first part of parse_manifest() for assets/screenshots/MANIFEST.txt (rule 4); the default, nothing, lets no picture through (the release builder
    passes none: the release holds no picture)."""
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
    if low.endswith(".png"):
        return check_picture(name, blob, manifest)                                # the one kind of non-text file there may be (rule 4); a .png that is not allowed is refused in there
    if b"\0" in blob[:4096]:
        return [f"{name}: binary file - only text files are allowed (a picture of made-up data is allowed only as {SCREENSHOT_DIR}<name>.png, listed in {SCREENSHOT_MANIFEST}; see rule 4)"]
    lines = blob.decode("utf-8", "replace").splitlines()
    if ext in TABLE_EXT and (len(lines) > MAX_TABLE_LINES or len(blob) > MAX_TABLE_BYTES):
        return [f"{name}: a table of {len(lines)} lines - exports of real data look like this (allowed: {MAX_TABLE_LINES} lines); make test tables at run time"]
    data_like = ext in DATA_LIKE_EXT
    problems = []
    if name == SCREENSHOT_MANIFEST:
        problems += [f"{name}, line {lineno}: {what}" for lineno, what in parse_manifest(blob.decode("utf-8", "replace"))[1]]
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


SYMLINK_PROBLEM = "a symbolic link - a link can point at a file anywhere; put the file itself there (rule 4)"


def scan_folder(folder: Path, blocklist: list[tuple] | None = None) -> int:
    """Check every file below a folder. `blocklist` None means: the entries of the local blocklist file next to this script, when there is one.
    The pictures of rule 4 are judged against the manifest in the folder itself (assets/screenshots/MANIFEST.txt below it); a symbolic link is refused."""
    if blocklist is None:
        try:
            blocklist = load_blocklist()
        except BlocklistError as e:
            print(f"GazeWake data check: {e}, so the folder cannot be checked.")
            return 2
    manifest_path = folder / SCREENSHOT_MANIFEST
    manifest: dict = {}
    try:
        if manifest_path.is_file() and not manifest_path.is_symlink():
            manifest = parse_manifest(manifest_path.read_bytes().decode("utf-8", "replace"))[0]
    except OSError as e:
        print(f"GazeWake data check: could not read {SCREENSHOT_MANIFEST} ({e.__class__.__name__}), so the folder cannot be checked.")
        return 2
    problems = []
    n = 0
    for p in sorted(folder.rglob("*")):
        parts = p.relative_to(folder).parts
        if ".git" in parts or "__pycache__" in parts:
            continue
        if p.is_symlink():
            n += 1
            problems.append(f"{p.relative_to(folder).as_posix()}: {SYMLINK_PROBLEM}")
        elif p.is_file():
            n += 1
            rel = p.relative_to(folder).as_posix()
            problems += check_file(rel, p.read_bytes, p.stat().st_size, blocklist, manifest)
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
        names = [n for n in git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z").decode("utf-8", "replace").split("\0") if n]
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"GazeWake data check: could not ask git what is staged ({e}). Commit refused to be safe.")
        return 2
    try:
        blocklist = load_blocklist()
    except BlocklistError as e:
        print(f"GazeWake data check: {e}. Commit refused to be safe.")
        return 2
    problems = []
    try:
        modes = {}
        if names:
            for record in git("ls-files", "-s", "-z").decode("utf-8", "replace").split("\0"):      # the mode of every file in the index: 120000 is a symbolic link
                meta, _tab, path = record.partition("\t")
                if path:
                    modes[path] = meta.split()[0]
        manifest: dict = {}
        if any(n.startswith(SCREENSHOT_DIR) for n in names) and modes.get(SCREENSHOT_MANIFEST) in ("100644", "100755"):
            manifest = parse_manifest(git("show", f":{SCREENSHOT_MANIFEST}").decode("utf-8", "replace"))[0]      # the INDEX holds what will be committed: never the working folder
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"GazeWake data check: could not read the index ({e}). Commit refused to be safe.")
        return 2
    for name in names:
        if modes.get(name) == "120000":
            problems.append(f"{name}: {SYMLINK_PROBLEM}")
            continue
        try:
            problems += check_file(name, lambda n=name: git("show", f":{n}"), None, blocklist, manifest)
        except (OSError, subprocess.CalledProcessError) as e:
            print(f"GazeWake data check: could not read {name} from the index ({e}). Commit refused to be safe.")
            return 2
    return report(problems)


if __name__ == "__main__":
    sys.exit(main())
