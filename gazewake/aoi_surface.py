"""Areas of interest, stage 4: tables that the eye tracker's own software has already mapped onto a surface (docs/FEATURES_SPEC.md, AOI). DORMANT.

WHAT THIS IS BUILT ON. It was written against MADE-UP files whose column names are ASSUMED from the documentation of Neon Player (Surface Tracker) and of Pupil Cloud
(Marker Mapper) as the design notes of this project read it; no name was checked against a real file, because this program has not seen a real export. The pilot data do
not contain such files. Every sentence the program shows about these numbers says so. The one thing that can confirm or correct the column names is the first line of one real file (ASSUMED_HEADERS below is the only place that
holds them, and the tests spell the same strings out on their own, so that a change here is noticed).

DORMANT. Nothing happens until a folder called `surfaces` exists NEXT TO THE ZIP of a recording and holds at least one *.csv file. Without it nothing is read, no
folder or file is made, nothing is printed, and no answer of the program changes by a byte. Importing this module prints nothing and touches no disk. The folder is
read-only input, like the `signals` folder: GazeWake never copies, moves or writes anything in it.

    scan(zip_path)                                     -> Scan      the folder: which files, what each is, what is wrong with it. Cheap (the first line of each file).
    read_table(file_info)                              -> Table     one file in full (SurfaceError, a plain sentence, when it cannot be used)
    join(index, start_ns, surface, gaze, fixations, gaze_ns=None) -> Joined   the tables laid over the recording's own gaze and fixations
    numbers(session, joined, t0_ms, t1_ms)             -> dict      the numbers of one surface for one stretch, made by the engine of gazewake/aoi.py
    ASSUMED_HEADERS, DEFINITIONS, HOW_COMPUTED, FIELDS, the sentences (MADE_UP_NOTE, ...), the limits, SurfaceError

THE FILES (recognised by their first line, never by their name; the names of the columns are compared without regard to capital letters, and extra spaces
are ignored; a comma, a semicolon or a tab may separate the cells). A table is a GAZE table when its first line holds any of the three columns that only a gaze
table for a surface has, and a FIXATION table when it holds any of the three that only a fixation table has:
    gaze        "timestamp [ns]", "gaze position on surface x [normalized]", "gaze position on surface y [normalized]", "gaze detected on surface"
    fixations   "start timestamp [ns]", "fixation x [normalized]", "fixation y [normalized]", "fixation detected on surface"
A file with one of those columns but not all four is left out with a sentence that names the FIRST missing column. A file with none of them is left out with a
sentence that says what the first line should hold. A header spelled in any OTHER way than the assumed strings (another name for the same thing, the older column names of
Pupil Core, a translation) is not recognised: that file gets the sentence about the missing header. A file with columns of both kinds is left out. All other columns (a Cloud table has ids of the section and the
recording) are never read and never repeated. A gaze table and a fixation table of the same surface are put together when their names agree after the usual
beginnings are taken off ("gaze_positions_on_surface_", "fixations_on_surface_", "gaze", "fixations": so gaze.csv and fixations.csv belong together, and so do
gaze_positions_on_surface_Shop.csv and fixations_on_surface_Shop.csv); otherwise each file is a surface of its own. A surface is called by the rest of the
name when that does not look like an identifier (signals.display_stem), else "Surface 1", "Surface 2" ... in the order of the file names. The name of a file
reaches the page only like that.

THE CELLS. The flag column holds true / false (any capitals) or 1 / 0; an empty flag is accepted only where the position cells are empty too. Empty position cells
(or the word nan) mean "the surface was not found at that moment". A position that is not a number, a flag that is none of the words above, a time that is not a
whole number of nanoseconds, or a row that is too short, makes that row unreadable; it is skipped and counted. A row is
    not found      positions empty                                   -> the surface is not in view
    off surface    positions given, flag false                       -> in view, not a hit
    outside        positions given, flag true, but a position below 0 or above 1 -> in view, not a hit
    on surface     positions given, flag true, 0 <= x <= 1 and 0 <= y <= 1 (both ends included) -> a hit
What "detected" means for a row that has positions but a false flag is not known (the documentation does not say); it is treated as written above.

THE JOIN. Rows are laid over the recording's own gaze samples by the time stamp, in whole nanoseconds: a row belongs to the gaze sample nearest to it, if that is at
most TOLERANCE_NS = 1,000,000 (1 ms; exactly 1 ms counts) away. Rows are sorted by time first. A row with no such sample is "unmatched"; of several rows for one
sample only the nearest is used and the others are "duplicates"; a row whose sample is not counted (a blink, or glasses off) is "not counted". Fixation rows are
laid over the recording's own fixations by their start time in the same way. The counted gaze samples are exactly those of the areas you draw (aoi.build_index: worn,
no blink, a position inside the picture); a counted sample without a row is counted as not on the surface (and the coverage is reported).

THE NUMBERS come from the SAME engine as the areas you draw (gazewake/aoi.py, `compute`), for one area that is "the surface" and has source "imported". This module
only translates the tables into what the engine reads:
  * IN VIEW. A run of consecutive rows with a position (matched to a gaze sample, no "not found" row between them, no two neighbours further apart than
    PRESENCE_GAP_MS = the recording's own dwell cap, max(20 ms, 4 typical gaps)) is a stretch in which the surface is in view; the engine's area has two identical
    keyframes (its first and last row) for every such stretch and `gap_after` between stretches. At most MAX_STRETCHES stretches; more are refused with a sentence.
    A surface that is never in view has one keyframe before the recording, which the engine reads as "never in view in any stretch". Without a gaze table the fixations
    that are on the surface give the stretches (from the start to the end of the recording's fixation).
  * HIT. The importer decides it by the rule above and hands the engine a stand-in position for every counted sample and fixation: the middle of the unit square
    (0.5, 0.5) for a hit, a point beside it (1.5, 1.5) for everything else, in a picture of 2 x 2. (The engine's own edge rule is half-open, which would drop a
    position of exactly 1.)
  * Everything else is the engine's: present_s, valid_samples_present, hit_samples, the two shares, dwell_ms with its capped weights, fixations, TTFF, visits.
    A number that needs a table the surface lacks is None (without a gaze table: the gaze numbers; without a fixation table: the fixation numbers).
Nothing here is ever mixed with the areas you draw: the answers keep them in separate lists, and the area files are not changed.

THE FOLDER AND THE DATA ROOT. library.scan checks the `signals` folder against the data folder chosen at the start (nothing may lead out of it, nothing may be on a network). A
feature module does not see that folder, and library.py is not changed for this, so the same safety is made here from what IS known: `surfaces` must really be a folder
inside the zip's own folder (a link or junction that leads elsewhere is not followed), every file must really lie in `surfaces`, and a link to a network folder, or a
recording on a network, is refused (gazewake/localpath.py) before the file system is asked. Nothing is ever created or written.

LIMITS. At most MAX_FILES files, MAX_BYTES bytes per file and MAX_TOTAL_BYTES in all (the files after that, by name, are left out), MAX_ROWS rows per file, MAX_SURFACES surfaces,
MAX_STRETCHES stretches per surface. A bigger file is left out with a sentence.
MEASURED (dev PC, Python 3.14, made-up tables, one run): two hours at 200 Hz = 1.44 million gaze rows (a 52 MB table of six columns) and 24,000 fixation rows, a surface found and
lost 1,800 times: reading the tables 1.9 s, laying them over the recording 2.0 s (plus 0.2 s for the sample times), the numbers of any stretch 0.2 s or less; the process grew from
131 to 341 MB at the peak (the tables are dropped after the join; what stays is two 4-byte positions per counted sample). A real Cloud table has many more columns (a few hundred
MB for two hours), so reading it takes several times longer. All of it is done once per state of the folder, in the thread of the first request.
Standard library only.
"""
from __future__ import annotations

import array
import bisect
import csv
import dataclasses
import io
import math
import os
from dataclasses import dataclass, field

from . import aoi, localpath
from .signals import display_stem

__all__ = ["ASSUMED_HEADERS", "SURFACES_FOLDER", "TOLERANCE_NS", "MAX_FILES", "MAX_SURFACES", "MAX_BYTES", "MAX_TOTAL_BYTES", "MAX_ROWS", "MAX_STRETCHES", "COVERAGE_NOTE_BELOW", "DEFINITIONS",
           "HOW_COMPUTED", "FIELDS", "MADE_UP_NOTE", "MAPPING_NOTE", "NOT_COUNTED_NOTE", "SurfaceError", "FileInfo", "Surface", "Scan", "Table", "Joined", "scan", "read_table",
           "join", "numbers", "gaze_offsets_ns", "STAND_IN_HIT", "STAND_IN_MISS", "NOT_FOUND", "OFF_SURFACE", "OUTSIDE", "ON_SURFACE"]

SURFACES_FOLDER = "surfaces"

# ---- the header strings this module ASSUMES (documentation, not a file). The only place that holds them.
ASSUMED_HEADERS = {
    "gaze": {"time": "timestamp [ns]", "x": "gaze position on surface x [normalized]", "y": "gaze position on surface y [normalized]",
             "flag": "gaze detected on surface"},
    "fixations": {"time": "start timestamp [ns]", "x": "fixation x [normalized]", "y": "fixation y [normalized]", "flag": "fixation detected on surface"},
}
_ORDER = {"gaze": ("time", "x", "y", "flag"), "fixations": ("time", "x", "y", "flag")}      # the order in which a missing column is named
_SPECIFIC = ("x", "y", "flag")                                                                # the columns that only a surface table has (the time column is shared with other tables)
_KIND_WORD = {"gaze": "gaze", "fixations": "fixation"}
_PREFIXES = ("gaze_positions_on_surface", "fixations_on_surface", "gaze_positions", "gaze", "fixations")

# ---- limits and thresholds (parameters: they are reported in the answers)
TOLERANCE_NS = 1_000_000                 # a row and a gaze sample are the same moment when they are at most this far apart
MAX_FILES = 20
MAX_SURFACES = 10
MAX_BYTES = 400 * 1024 * 1024            # two hours at 200 Hz are about 1.44 million rows, a few hundred bytes each
MAX_TOTAL_BYTES = 1024 * 1024 * 1024     # all tables of the folder together (about 27 MB a second to read: a minute at most)
MAX_ROWS = 5_000_000
INT64_LIMIT = 9_000_000_000_000_000_000  # a time stamp must fit the signed 64-bit array that holds it (gazewake/signals.py uses the same bound)
MAX_STRETCHES = 50_000                   # separate stretches in which the surface is in view, per surface
HEADER_BYTES = 65536
COVERAGE_NOTE_BELOW = 0.9                # a note is added when fewer than this share of the counted gaze samples has a usable row

# ---- what the engine is handed
STAND_IN_HIT = 0.5                       # inside the unit square
STAND_IN_MISS = 1.5                      # beside it, still inside the stand-in picture of 2 x 2
_PICTURE = 2
_UNIT = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]

# ---- the state of a row
NOT_FOUND, OFF_SURFACE, OUTSIDE, ON_SURFACE = 0, 1, 2, 3
_TRUE = frozenset({"true", "1"})
_FALSE = frozenset({"false", "0"})

MADE_UP_NOTE = ("GazeWake expects the column names that the eye tracker's software is assumed to write. It was built and tested on made-up files only "
                "and has not yet seen a real export, so the names it expects may differ from yours and the numbers may be wrong.")
MAPPING_NOTE = ("These numbers rest on the surface positions in your files, which GazeWake takes as given and does not check. They are kept apart from the areas you draw.")
UNREADABLE_NOTE = 'The file "{name}" was left out: GazeWake could not read it.'          # the last resort for a table that fails in a way nobody planned for
UNREADABLE_SURFACE_NOTE = 'The surface "{name}" was left out: GazeWake could not work with its tables.'
NOT_COUNTED_NOTE = "Samples taken during blinks, or while the glasses were off, are not counted."

FIELDS = ("stretches_in_view", *aoi.AREA_FIELDS)                       # the numbers of one surface in an answer, in order
_GAZE_FIELDS = ("valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms")
_FIXATION_FIELDS = ("fixations_while_present", "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms",
                    "visits", "revisits")

DEFINITIONS = {
    "stretches_in_view": "How many separate stretches of the recording the surface was found in: runs of table rows with a position, with no row where it was not found in between.",
    "present_s": "Seconds of the stretch in which the surface is in view, from the first to the last row of each run of rows with a position.",
    "valid_samples_present": "Gaze samples of the stretch that count (glasses worn, eyes found, no blink, position inside the picture) and fall at a moment when the surface is in view.",
    "hit_samples": "Of those samples, the ones whose row says the gaze point is on the surface and has both positions from 0 to 1.",
    "share_of_view_in_area": "hit_samples divided by valid_samples_present; empty when the surface is never in view in the stretch.",
    "gaze_share_fraction": "hit_samples divided by all counted gaze samples of the stretch, whether the surface is in view or not; empty when none counts.",
    "dwell_ms": ("Milliseconds the gaze points on the surface stand for: every such sample counts the time to the next gaze sample, at most the larger of 20 ms and "
                 "4 times the typical gap between samples, so a hole in the data is not counted."),
    "fixations_while_present": "Fixations that start in the stretch, with the centre inside the picture, whose middle falls at a moment when the surface is in view.",
    "total_fixations": "Fixations that start in the stretch and are on the surface: the surface is in view at the middle of the fixation and the fixation table says it is on the surface.",
    "total_fixation_duration_ms": "Sum of the durations of those fixations (each counts in full, even the part after the stretch ends).",
    "average_fixation_duration_ms": "total_fixation_duration_ms divided by total_fixations; empty when there is none.",
    "time_to_first_fixation_ms": ("Milliseconds from ttff_zero_ms to the start of the first such fixation; 0 when that fixation began before the zero moment; "
                                  "empty when there is none."),
    "ttff_zero_ms": ("The zero moment for the previous field: the later of the start of the stretch and the first moment the surface is in view inside it "
                     "(milliseconds since the recording start); empty when the surface is never in view in the stretch."),
    "visits": "Number of runs of consecutive such fixations; a fixation elsewhere, or at a moment when the surface is out of view, ends a run; a blink does not.",
    "revisits": "visits minus 1, but not below 0: how often the gaze came back to the surface after at least one fixation elsewhere.",
}
HOW_COMPUTED = {
    "hits": ("A gaze sample counts when the glasses were worn, the eyes were found, no blink was going on and the point lay inside the camera picture; it is on the surface "
             "when the row of your table for that moment says so and both positions are from 0 to 1. A row belongs to the gaze sample nearest to it, if that is at most "
             "1 ms away. Samples without a row are counted as not on the surface."),
    "dwell": ("Each counted gaze sample stands for the time up to the next gaze sample, but never for more than the larger of 20 ms and 4 times the typical gap "
              "between samples, so a hole in the data is not counted as time on the surface."),
    "fixations": ("A fixation counts when it starts inside the stretch and is tested once, at its middle; the fixation table says whether it was on the surface. "
                  "Time to first fixation counts from the later of the start of the stretch and the first moment the surface is in view."),
}


class SurfaceError(Exception):
    """The message is a plain sentence that says what is wrong with a file. It names the file only as it may be shown (never the folder, never a path)."""


# ---------------------------------------------------------------------------------------------------------------------------------
# the folder
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FileInfo:
    """One csv file of the folder. `path` is INTERNAL: it never goes into an answer. `kind` is "gaze" or "fixations" when the first line is understood, else None, and
    `problem` is then the sentence (the file is left out). `columns` maps "time" / "x" / "y" / "flag" to the index of the column."""
    number: int
    name: str
    path: str = field(repr=False)
    size: int
    mtime_ns: int
    kind: str | None = None
    problem: str | None = None
    columns: tuple = ()
    delimiter: str = ","
    key: str = ""
    stem_rest: str = ""


@dataclass
class Surface:
    id: str
    label: str
    gaze: FileInfo | None = None
    fixations: FileInfo | None = None

    @property
    def tables(self) -> tuple[str, ...]:
        return tuple(k for k, f in (("gaze", self.gaze), ("fixations", self.fixations)) if f is not None)

    @property
    def files(self) -> tuple[FileInfo, ...]:
        return tuple(f for f in (self.gaze, self.fixations) if f is not None)


@dataclass
class Scan:
    """What the folder holds. `visible` is False when there is nothing to show at all (no folder, or no csv file in it): then the program behaves as if this module did
    not exist. `notes` are the plain sentences about the folder and the files that were left out; `surfaces` are the usable ones; `fingerprint` names this state of
    the folder (names, sizes, times of change) for the caches."""
    visible: bool = False
    files: tuple = ()
    surfaces: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    fingerprint: tuple = ()


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _shown(stem: str, number: int) -> str:
    """How a sentence calls a file: its name without the ending when that is fit to be shown (signals.display_stem), else "file 3" (its place among the csv files)."""
    shown = display_stem(stem)
    return f"file {number}" if shown == "signals" else shown


def _norm(cell: str) -> str:
    return " ".join(cell.strip().lower().split())


def _delimiter(line: str) -> str:
    best, count = ",", 0
    for d in (",", ";", "\t"):
        try:
            n = len(next(csv.reader([line], delimiter=d), []))
        except csv.Error:
            n = 0
        if n > count:
            best, count = d, n
    return best


def _pair_key(stem: str) -> tuple[str, str]:
    """(the key two files of one surface share, the rest of the name as it was written) for a file name without its ending."""
    low = stem.lower()
    for prefix in _PREFIXES:
        if low.startswith(prefix) and (len(stem) == len(prefix) or stem[len(prefix)] in "_- ."):          # ("gazelle" does not begin with the word "gaze")
            rest = stem[len(prefix):].strip("_- .")
            return rest.lower(), rest
    return low.strip("_- ."), stem.strip("_- .")


def _classify(path: str, number: int, name: str) -> tuple[str | None, str | None, tuple, str]:
    """(kind, problem, columns, delimiter) from the first line of a file. Reads at most HEADER_BYTES."""
    try:
        with open(path, "rb") as f:
            data = f.read(HEADER_BYTES)
    except OSError:
        return None, f'The file "{name}" was left out: it could not be opened (no permission, or another program is using it).', (), ","
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return None, f'The file "{name}" was left out: it is saved as UTF-16 ("Unicode text"). Save it again as CSV UTF-8 and try again.', (), ","
    if b"\0" in data:
        return None, f'The file "{name}" was left out: it is not a text file (it contains binary data).', (), ","
    text = data.decode("utf-8-sig", errors="replace")
    line = next((ln for ln in text.splitlines() if ln.strip()), None)
    if line is None:
        return None, f'The file "{name}" was left out: it is empty.', (), ","
    if len(data) >= HEADER_BYTES and len(text.splitlines()) < 2:
        return None, f'The file "{name}" was left out: its first line is far too long for a table.', (), ","
    delimiter = _delimiter(line)
    try:
        header = next(csv.reader([line], delimiter=delimiter), [])
    except csv.Error:
        return None, f'The file "{name}" was left out: its first line could not be read as a table.', (), ","
    names = [_norm(c) for c in header]
    first = {}
    for i, c in enumerate(names):
        first.setdefault(c, i)
    found = [k for k, cols in ASSUMED_HEADERS.items() if any(cols[c] in first for c in _SPECIFIC)]
    if not found:
        gaze_flag, fix_flag = ASSUMED_HEADERS["gaze"]["flag"], ASSUMED_HEADERS["fixations"]["flag"]
        return None, (f'The file "{name}" was left out: its first line has neither a column "{gaze_flag}" nor a column "{fix_flag}", '
                      "so GazeWake cannot tell what kind of table it is."), (), delimiter
    if len(found) > 1:
        return None, (f'The file "{name}" was left out: its first line has columns of a gaze table and of a fixation table for a surface. '
                      "GazeWake reads one kind of table per file."), (), delimiter
    kind = found[0]
    wanted = ASSUMED_HEADERS[kind]
    for what in _ORDER[kind]:
        if wanted[what] not in first:
            return None, (f'The file "{name}" was left out: it looks like a {_KIND_WORD[kind]} table for a surface, '
                          f'but its first line has no column called "{wanted[what]}".'), (), delimiter
    return kind, None, tuple((what, first[wanted[what]]) for what in _ORDER[kind]), delimiter


def scan(zip_path) -> Scan:
    """Looks at the folder `surfaces` next to the zip. Silent: it prints nothing, creates nothing, and a folder that is not there (or has no csv file) gives a Scan with
    visible == False. Any trouble with a folder or file that IS there becomes a sentence in `notes`; nothing is raised."""
    try:
        return _scan(zip_path)
    except (OSError, ValueError, TypeError):
        return Scan()


def _scan(zip_path) -> Scan:
    if not zip_path or localpath.is_network_path(zip_path):
        return Scan()
    home = os.path.dirname(os.path.abspath(os.fspath(zip_path)))
    folder = os.path.join(home, SURFACES_FOLDER)
    if localpath.link_points_to_network(folder):                  # looked at before isdir(): that would follow the link and contact the other computer
        return Scan(True, notes=['The folder "surfaces" is a link to a folder on a network, so it was not used.'], fingerprint=("network",))
    if not os.path.isdir(folder):
        return Scan()
    real_home, real_folder = os.path.normcase(os.path.realpath(home)), os.path.normcase(os.path.realpath(folder))
    if real_folder != os.path.join(real_home, SURFACES_FOLDER):
        return Scan(True, notes=['The folder "surfaces" is a link that leads somewhere else, so it was not used.'], fingerprint=("link",))
    try:
        with os.scandir(folder) as it:
            children = sorted((e for e in it if e.name.lower().endswith(".csv")), key=lambda e: e.name.lower())
    except OSError:
        return Scan(True, notes=['The folder "surfaces" could not be read.'], fingerprint=("unreadable",))
    if not children:
        return Scan()
    notes: list[str] = []
    infos: list[FileInfo] = []
    if len(children) > MAX_FILES:
        notes.append(f'The folder "surfaces" holds {len(children)} tables; only the first {MAX_FILES} (by name) are used.')
        children = children[:MAX_FILES]
    for number, e in enumerate(children, 1):
        stem = os.path.splitext(e.name)[0]
        name = _shown(stem, number)
        try:
            if localpath.link_points_to_network(e.path, e):
                infos.append(FileInfo(number, name, e.path, 0, 0, problem=f'The file "{name}" was left out: it is a link to a folder on a network.'))
                continue
            if not e.is_file():
                continue
            st = e.stat()
            real = os.path.normcase(os.path.realpath(e.path))
            if os.path.dirname(real) != real_folder:
                infos.append(FileInfo(number, name, e.path, st.st_size, st.st_mtime_ns, problem=f'The file "{name}" was left out: it is a link that leads out of the folder.'))
                continue
            if st.st_size > MAX_BYTES:
                infos.append(FileInfo(number, name, e.path, st.st_size, st.st_mtime_ns,
                                      problem=f'The file "{name}" was left out: it is larger than {MAX_BYTES // (1024 * 1024)} MB. Cut it into the part you need.'))
                continue
            kind, problem, columns, delimiter = _classify(e.path, number, name)
            key, rest = _pair_key(stem)
            infos.append(FileInfo(number, name, e.path, st.st_size, st.st_mtime_ns, kind, problem, columns, delimiter, key, rest))
        except OSError:
            infos.append(FileInfo(number, name, e.path, 0, 0, problem=f'The file "{name}" was left out: it could not be read.'))
    if not infos:
        return Scan()
    total = 0
    for k, i in enumerate(infos):                                 # the tables together: the ones after the budget (by name) are left out
        if i.kind is None:
            continue
        total += i.size
        if total > MAX_TOTAL_BYTES:
            infos[k] = dataclasses.replace(i, kind=None, problem=(f'The file "{i.name}" was left out: the tables in the folder together are larger than '
                                                                   f"{MAX_TOTAL_BYTES // (1024 * 1024)} MB, which GazeWake does not read in one go."))
    notes += [i.problem for i in infos if i.problem]
    surfaces = _surfaces([i for i in infos if i.kind], notes)
    fingerprint = tuple((i.name, i.size, i.mtime_ns, i.kind) for i in infos)
    return Scan(True, tuple(infos), surfaces, list(dict.fromkeys(notes)), fingerprint)


def _surfaces(usable: list[FileInfo], notes: list[str]) -> list[Surface]:
    """Puts the gaze table and the fixation table of one surface together (the rule of the module text) and names the surfaces."""
    groups: dict[str, Surface] = {}
    order: list[Surface] = []
    for info in usable:
        slot = info.kind
        found = groups.get(info.key)
        if found is None or getattr(found, slot) is not None:        # a second table of the same kind with the same name: a surface of its own
            found = Surface("", "")
            order.append(found)
            if info.key not in groups:
                groups[info.key] = found
        setattr(found, slot, info)
    if len(order) > MAX_SURFACES:
        notes.append(f"Only the first {MAX_SURFACES} surfaces are used; the others were left out.")
        order = order[:MAX_SURFACES]
    taken: dict[str, int] = {}
    for n, s in enumerate(order, 1):
        s.id = f"surf{n}"
        rest = (s.gaze or s.fixations).stem_rest
        shown = display_stem(rest) if rest else "signals"
        label = f"Surface {n}" if shown == "signals" else shown
        taken[label] = taken.get(label, 0) + 1
        s.label = label if taken[label] == 1 else f"{label} ({taken[label]})"
    return order


# ---------------------------------------------------------------------------------------------------------------------------------
# one table
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Table:
    """The rows of one file. t_ns: the time of every readable row (nanoseconds since 1970, in file order); state: NOT_FOUND / OFF_SURFACE / OUTSIDE / ON_SURFACE.
    rows counts every data row (readable or not), unreadable the ones that were skipped."""
    kind: str
    t_ns: array.array
    state: array.array
    rows: int = 0
    unreadable: int = 0


def read_table(info: FileInfo) -> Table:
    """The rows of one recognised file (the rules of the module text). Raises SurfaceError, with a sentence that names the file only as it may be shown."""
    if info.kind is None:
        raise SurfaceError(info.problem or f'The file "{info.name}" was left out.')
    cols = dict(info.columns)
    ti, xi, yi, fi = cols["time"], cols["x"], cols["y"], cols["flag"]
    need = max(ti, xi, yi, fi)
    t_ns, state = array.array("q"), array.array("b")
    rows = bad = 0
    isfinite = math.isfinite
    try:
        with open(info.path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=info.delimiter)
            header_seen = False
            for row in reader:
                if not header_seen:
                    if any(c.strip() for c in row):
                        header_seen = True
                    continue
                if not row or not any(c.strip() for c in row):
                    continue
                rows += 1
                if rows > MAX_ROWS:
                    raise SurfaceError(f'The file "{info.name}" was left out: it has more than {MAX_ROWS:,} rows. Cut it into the part you need.')
                if len(row) <= need:
                    bad += 1
                    continue
                try:
                    ts = int(row[ti].strip())
                except ValueError:
                    bad += 1
                    continue
                if not -INT64_LIMIT < ts < INT64_LIMIT:                 # (a 20-digit number does not fit the 64-bit array that holds the times: an unreadable row like any other)
                    bad += 1
                    continue
                flag_text = row[fi].strip().lower()
                if flag_text in _TRUE:
                    flag = 1
                elif flag_text in _FALSE:
                    flag = 0
                elif flag_text == "":
                    flag = -1
                else:
                    bad += 1
                    continue
                sx, sy = row[xi].strip(), row[yi].strip()
                if sx == "" or sy == "" or sx.lower() == "nan" or sy.lower() == "nan":
                    s = NOT_FOUND
                else:
                    try:
                        x, y = float(sx), float(sy)
                    except ValueError:
                        bad += 1
                        continue
                    if not (isfinite(x) and isfinite(y)) or flag < 0:
                        bad += 1
                        continue
                    s = OFF_SURFACE if flag == 0 else (ON_SURFACE if (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) else OUTSIDE)
                t_ns.append(ts)
                state.append(s)
    except UnicodeDecodeError:
        raise SurfaceError(f'The file "{info.name}" was left out: it is not UTF-8 text. Save it again as CSV UTF-8 and try again.') from None
    except csv.Error:
        raise SurfaceError(f'The file "{info.name}" was left out: it could not be read as a table.') from None
    except OSError:
        raise SurfaceError(f'The file "{info.name}" was left out: it could not be opened (no permission, or another program is using it).') from None
    except MemoryError:
        raise SurfaceError(f'The file "{info.name}" was left out: it is too big to read on this PC. Cut it into the part you need.') from None
    except OverflowError:
        raise SurfaceError(UNREADABLE_NOTE.format(name=info.name)) from None
    return Table(info.kind, t_ns, state, rows, bad)


# ---------------------------------------------------------------------------------------------------------------------------------
# the join
# ---------------------------------------------------------------------------------------------------------------------------------
def gaze_offsets_ns(index: aoi.ValidIndex) -> array.array:
    """The time of every gaze sample of the recording in whole nanoseconds after t0 (the clock of the index is milliseconds; a time of at most a day rounds back exactly)."""
    return array.array("q", (round(t * 1e6) for t in index.gaze_t))


def _match(t_ns, order, start_ns: int, targets, tolerance: int):
    """Lays the rows (in the time order `order`) over `targets` (sorted offsets in ns after t0). -> (row indices, target indices, unmatched, duplicates): one row per target,
    the nearest one (the earlier of two equally near); a row with no target within `tolerance` is unmatched; the others for the same target are duplicates."""
    nt = len(targets)
    rows, tgts = array.array("q"), array.array("q")
    unmatched = dup = 0
    p = 0
    last_d = 0
    for r in order:
        off = t_ns[r] - start_ns
        while p < nt and targets[p] < off - tolerance:
            p += 1
        best, bd, q = -1, tolerance + 1, p
        while q < nt and targets[q] <= off + tolerance:
            d = abs(targets[q] - off)
            if d < bd:
                best, bd = q, d
            q += 1
        if best < 0:
            unmatched += 1
            continue
        if tgts and tgts[-1] == best:
            dup += 1
            if bd < last_d:
                rows[-1] = r
                last_d = bd
            continue
        rows.append(r)
        tgts.append(best)
        last_d = bd
    return rows, tgts, unmatched, dup


def _order(t_ns) -> range | list:
    n = len(t_ns)
    if all(t_ns[i] <= t_ns[i + 1] for i in range(n - 1)):
        return range(n)
    return sorted(range(n), key=t_ns.__getitem__)


def _runs(events, gap_ms: float) -> list[list[float]]:
    """[[first, last], ...] from events (time_a, time_b, present) in time order: a present event joins the run before it when it starts at most gap_ms after that run
    ended; an event where the surface was not found ends the run."""
    runs: list[list[float]] = []
    cur = None
    for ta, tb, present in events:
        if not present:
            cur = None
            continue
        if runs and ta <= runs[-1][1]:                                # (equal stamps, or an event inside the last run)
            runs[-1][1] = max(runs[-1][1], tb)
            cur = runs[-1]
        elif cur is not None and ta - cur[1] <= gap_ms:
            cur[1] = max(cur[1], tb)
        else:
            cur = [ta, tb]
            runs.append(cur)
    return runs


def _make_area(sid: str, label: str, runs) -> aoi.Area:
    """The engine's area for a surface: the unit square, in view for each run (two identical keyframes), out of view between the runs. No run: one keyframe before the
    recording, which the engine reads as never in view inside any stretch."""
    kfs: list[dict] = []
    if not runs:
        kfs.append({"t_ms": -1.0, "gap_after": False, "points": _UNIT})
    for ta, tb in runs:
        if tb > ta:
            kfs.append({"t_ms": ta, "gap_after": False, "points": _UNIT})
            kfs.append({"t_ms": tb, "gap_after": True, "points": _UNIT})
        else:
            kfs.append({"t_ms": ta, "gap_after": True, "points": _UNIT})
    kfs[-1]["gap_after"] = False
    return aoi.compile_area({"id": sid, "label": label, "keyframes": kfs}, "imported")


def _report(table: Table, used_states: list[int], unmatched: int, dup: int, not_counted: int) -> dict:
    counts = [0, 0, 0, 0]
    for s in used_states:
        counts[s] += 1
    return {"rows": table.rows, "unreadable_rows": table.unreadable, "unmatched_rows": unmatched, "duplicate_rows": dup, "rows_not_counted": not_counted,
            "used_rows": sum(counts), "surface_not_found": counts[NOT_FOUND], "off_surface": counts[OFF_SURFACE], "outside_range": counts[OUTSIDE], "on_surface": counts[ON_SURFACE]}


@dataclass
class Joined:
    """A surface laid over the recording, ready for the engine. `index` is the recording's index with the stand-in positions; `area` the engine's area (source "imported");
    `report` the counts per table (see _report); `coverage` the share of the counted gaze samples that have a usable row (None without a gaze table)."""
    id: str
    label: str
    tables: tuple
    index: aoi.ValidIndex
    area: aoi.Area
    stretches: int
    report: dict
    gap_ms: float
    coverage: float | None


def join(index: aoi.ValidIndex, start_ns: int, surface: Surface, gaze: Table | None, fixations: Table | None, gaze_ns=None, tolerance_ns: int = TOLERANCE_NS) -> Joined:
    """Lays the tables of one surface over the recording (module text). `index`: the recording's aoi.ValidIndex; `start_ns`: t0 of the recording (session.neon.start_ns);
    `gaze_ns`: gaze_offsets_ns(index), when the caller has it (it is made here otherwise). Raises SurfaceError (a sentence) when the surface is found and lost too often."""
    gap_ms = index.cap_ms
    nv = len(index.vt)
    vx = array.array("f", [STAND_IN_MISS]) * nv
    vy = array.array("f", [STAND_IN_MISS]) * nv
    fx = fy = None
    report: dict[str, dict] = {}
    events: list[tuple[float, float, bool]] = []
    coverage = None
    if gaze is not None:
        targets = gaze_ns if gaze_ns is not None else gaze_offsets_ns(index)
        rows, tgts, unmatched, dup = _match(gaze.t_ns, _order(gaze.t_ns), start_ns, targets, tolerance_ns)
        gt, vt = index.gaze_t, index.vt
        used: list[int] = []
        not_counted = 0
        j = 0
        for r, g in zip(rows, tgts):
            st = gaze.state[r]
            t = gt[g]
            events.append((t, t, st != NOT_FOUND))
            j = bisect.bisect_left(vt, t, j)
            if j < nv and vt[j] == t:
                used.append(st)
                if st == ON_SURFACE:
                    vx[j] = vy[j] = STAND_IN_HIT
            else:
                not_counted += 1
        report["gaze"] = _report(gaze, used, unmatched, dup, not_counted)
        coverage = report["gaze"]["used_rows"] / nv if nv else None
    if fixations is not None:
        f0, f1 = index.fix_t0, index.fix_t1
        nf = len(f0)
        targets = array.array("q", (round(t * 1e6) for t in f0))
        rows, tgts, unmatched, dup = _match(fixations.t_ns, _order(fixations.t_ns), start_ns, targets, tolerance_ns)
        fx = array.array("f", [STAND_IN_MISS]) * nf
        fy = array.array("f", [STAND_IN_MISS]) * nf
        used = []
        for r, i in zip(rows, tgts):
            st = fixations.state[r]
            used.append(st)
            if st == ON_SURFACE:
                fx[i] = fy[i] = STAND_IN_HIT
            if gaze is None:
                events.append((f0[i], f1[i], st != NOT_FOUND))
        report["fixations"] = _report(fixations, used, unmatched, dup, 0)
    if gaze is None and events:
        events.sort(key=lambda e: e[0])
    runs = _runs(events, gap_ms)
    if len(runs) > MAX_STRETCHES:
        raise SurfaceError(f'The surface "{surface.label}" is found and lost again more than {MAX_STRETCHES:,} times, which is more than GazeWake can follow, so it was left out.')
    area = _make_area(surface.id, surface.label, runs)
    new_index = dataclasses.replace(index, vx=vx, vy=vy, width_px=_PICTURE, height_px=_PICTURE, fix_x=fx, fix_y=fy)
    tables = tuple(k for k, t in (("gaze", gaze), ("fixations", fixations)) if t is not None)           # (a table that could not be read is not one of them)
    return Joined(surface.id, surface.label, tables, new_index, area, len(runs), report, gap_ms, coverage)


# ---------------------------------------------------------------------------------------------------------------------------------
# the numbers
# ---------------------------------------------------------------------------------------------------------------------------------
def _left_out(r: dict, kind: str) -> str | None:
    parts = []
    if r["unreadable_rows"]:
        parts.append(f"{_plural(r['unreadable_rows'], 'row')} could not be read")
    if r["unmatched_rows"]:
        parts.append(f"{_plural(r['unmatched_rows'], 'row')} had no {'gaze sample' if kind == 'gaze' else 'fixation of the recording starting'} within 1 ms")
    if r["duplicate_rows"]:
        parts.append(f"{_plural(r['duplicate_rows'], 'row')} repeated a moment that another row already used")
    return "; ".join(parts) if parts else None


def numbers(session, joined: Joined, t0_ms: float, t1_ms: float, *, max_work: int | None = None) -> dict:
    """The numbers of one surface for the stretch [t0_ms, t1_ms): the engine's `compute` for the surface's area, shaped as
        {"window", "gaze": {"samples", "valid"}, "fixations_in_window", "surface": {"id", "label", "source": "imported", "tables", + FIELDS, "files": {<table>: counts}},
         "notes": [plain sentences]}
    A number that needs a table the surface lacks is None. Raises aoi.TooMuchWork or ValueError as aoi.compute does."""
    res = aoi.compute(session, [joined.area], t0_ms, t1_ms, joined.index, max_work=max_work)
    a = res["areas"][0]
    block: dict = {"id": joined.id, "label": joined.label, "source": "imported", "tables": list(joined.tables), "stretches_in_view": joined.stretches}
    for name in aoi.AREA_FIELDS:
        block[name] = a[name]
    if "gaze" not in joined.tables:
        for name in _GAZE_FIELDS:
            block[name] = None
    if "fixations" not in joined.tables:
        for name in _FIXATION_FIELDS:
            block[name] = None
    block["files"] = {k: dict(v) for k, v in joined.report.items()}
    own = {aoi.area_note(joined.area, a["present_s"], a["valid_samples_present"]), aoi.FIXATION_NOTE}          # sentences about a DRAWN area; not used here
    notes = [n for n in res["notes"] if n not in own]
    window_ok = res["window"]["duration_s"] > 0
    if window_ok and a["present_s"] == 0.0 and a["valid_samples_present"] == 0:
        notes.append(f'The surface "{joined.label}" is not in view in this stretch.')
    for kind, rep in joined.report.items():
        text = _left_out(rep, kind)
        if text:
            notes.append(f'In the {_KIND_WORD[kind]} table for "{joined.label}", {text}.')
    if joined.coverage is not None and joined.coverage < COVERAGE_NOTE_BELOW:
        notes.append(f'The gaze table for "{joined.label}" has a usable row for about {round(100 * joined.coverage)} % of the counted gaze samples. '
                     "Samples without a row are counted as not on the surface, so the shares may be too low.")
    return {"window": res["window"], "gaze": res["gaze"], "fixations_in_window": res["fixations_in_window"], "surface": block, "notes": list(dict.fromkeys(notes))}
