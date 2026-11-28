"""The work behind the buttons of the study window, without Qt. "Open participant": the prepared data of all participants (the study database, study_db.py) are
brought up to date, so that the viewer shows the times with the saved changes, and it is decided what the viewer shows and what the person is told. "Export
table...": the same preparation, then the combined table as a CSV file. "Compare values...": the same preparation, then the table and the names of its values for
the "Compare values" window; and what its "Show this moment in the video" shows of a recording. Standard library and gazewake only.

    changes_in_force(info, participant)                  -> the saved time changes that move a device of this participant on this day
    changes_are_current(info)                            -> are the saved time changes still the ones that `info` was read with?
    prepare_participant(info, participant, ...)          -> Prepared                                  study_scan.StudyCancelled
    link_of(database, recording_id, participant)         -> Link: does this database give the viewer this participant's data for this recording?
    after_opening(label, link, changes, gpx_path, ...)   -> (open the GPS file in the viewer?, what the person is told)
    viewer_shift_sentence(shifts)                        -> about the time shifts that the viewer saved itself and adds on top
    refused_sentence(label, failure)                     -> why a participant with time changes is not opened when nothing could be prepared
    opened_without(label, failure, older_database, gpx)  -> what the person is told after opening without the prepared data
    export_table(info, path, style, ...)                 -> (table file, notes file)                  StudyError, study_scan.StudyCancelled
    default_export_name(root)                            -> "<study folder name> per minute.csv"
    data_stamp(info)                                     -> a short text that changes with the data of the study; None when it cannot be told
    prepare_comparison(info, ...)                        -> Comparison: the table of all participants     StudyError, study_scan.StudyCancelled
    place_in_video(minute_s, start_ns, duration_ms)      -> (time in the video in ms, where the minute lies in or beside the recording)
    moment_sentence(where, minute, ...)                  -> what the person is told the video shows
    not_moved_sentence(minute, kind)                     -> the same when the video could not be moved
    with_moment(text, sentence, look)                    -> the sentences about the viewer with the one about the moment

THE VIEWER AND THE DATABASE   The viewer finds out itself whose recording it holds (urbanheat.UrbanHeatDb.participant_for_recording) and then shows that
participant's wristband, air sensor and weather lines and route. A database that would give it the data of somebody else (the same recording number listed for
another participant, or the same participant number of another day) is therefore not handed to the viewer at all. The GPS file is opened in the viewer only
when the database brings no route for this recording and no time change of the GPS track is saved: a raw GPS file never replaces a corrected route and is
never shown as if it were corrected.

CHANGES SAVED ELSEWHERE   A second GazeWake window (or anything else) can save or take back a time change after the study was read. The prepared data would
then be made from what was read before. So all three jobs compare the saved changes with those of `info`, before and after the data are prepared: when they
differ, nothing is opened (Prepared.outdated), exported or compared (StudyError with CHANGED_ELSEWHERE), and the study has to be read again.

THE STAMP OF THE DATA   `data_stamp(info)` is another text whenever something that the prepared data are made of is another one: the settings, the saved time
changes, the participants, or the size or time of change of a file. The study window keeps the stamp of the numbers that are compared and of the viewer that is
open, to know whether the two show the same data.

The study modules that read files (study_db, study_export) are imported when they are needed, on the worker thread, never when this module is imported.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

from . import study_corrections
from .study_model import CORRECTABLE, StudyError

__all__ = ["Prepared", "Link", "Gate", "Comparison", "changes_in_force", "changes_are_current", "change_lines", "prepare_participant", "link_of",
           "after_opening", "viewer_shift_sentence", "with_viewer_shifts", "refused_sentence", "opened_without", "export_table", "default_export_name",
           "data_stamp", "prepare_comparison", "place_in_video", "moment_sentence", "not_moved_sentence", "with_moment", "PREPARING", "EXPORTING", "COMPARING",
           "CHANGED_ELSEWHERE", "OUTSIDE"]

PREPARING = "Preparing the data of all participants..."
EXPORTING = "Exporting the table..."
COMPARING = "Preparing the values of all participants..."
OUTSIDE = ("before", "after")                                 # of place_in_video: nothing of the minute was recorded
NO_MEMORY = "There is not enough free memory on this PC. Close other programs and try again."
CHANGED_ELSEWHERE = ("The saved time changes of this study are not the ones that were read: they were changed outside this window (for example in a second "
                     "GazeWake window), or their file can no longer be read.")
_NAMES = {"gps": "Phone GPS", "wrist": "Wristband", "air": "Air sensor (everyone of that day)"}
_DEVICE = {"wrist": "wristband", "air": "air sensor"}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_NOT_IN_A_FILE_NAME = '<>:"/\\|?*'
_PREPARE_SHARE = 0.9                                          # of the progress of an export or a comparison: preparing; the rest is reading (and saving) the table
_MINUTE_MS = 60_000


@dataclass
class Prepared:
    """What preparing the data for one participant gave."""
    database: str | None = None                               # the study database that is up to date now; None when it could not be prepared
    failure: str = ""                                         # why it could not be prepared (a plain sentence)
    viewer_database: str | None = None                        # what the viewer is given: `database`, or None when it must not read it (see link_of)
    outdated: bool = False                                    # the saved time changes are other ones than those that were read: nothing may be opened
    stamp: str | None = None                                  # data_stamp of what it was prepared from (the study window fills it in)


@dataclass
class Comparison:
    """What preparing the data for "Compare values..." gave."""
    table: object                                             # the study_model.StudyTable read back from the study database
    names: dict                                               # {column: (name, unit)}: the names the viewer gives its lines (study_db.track_names)
    stamp: str | None = None                                  # data_stamp of what the table was made from


@dataclass(frozen=True)
class Link:
    """What a study database gives the viewer for one recording of one participant."""
    linked: bool = False                                      # the viewer shows this participant's wristband, air sensor and weather values from it
    route: bool = False                                       # ... and a route
    withhold: bool = False                                    # it must not be handed to the viewer (it would show other data as this participant's)
    why: str = ""                                             # when not linked: why, in words that follow "because "


class Gate:
    """Decides, under one lock, between stopping a job and saving its files: after `commit()` said yes, `cancel()` says no, and the other way round."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = self._committed = False

    def cancel(self) -> bool:
        """True when the job will save nothing; False when the files are being saved already."""
        with self._lock:
            if not self._committed:
                self._cancelled = True
            return self._cancelled

    def commit(self) -> bool:
        """True when the files may be saved now; False when the job was cancelled first."""
        with self._lock:
            if not self._cancelled:
                self._committed = True
            return self._committed


def _check(cancelled) -> None:
    if cancelled is not None and cancelled():
        from .study_scan import StudyCancelled
        raise StudyCancelled()


def _day_words(day) -> str:
    """"2031-03-04" -> "4 Mar 2031"."""
    try:
        year, month, number = (int(x) for x in str(day).split("-"))
        return f"{number} {_MONTHS[month - 1]} {year}"
    except (ValueError, IndexError):
        return str(day)


# ------------------------------------------------------------------------------------------------------------------ the saved changes
def changes_in_force(info, participant) -> list:
    """The saved time changes that move a device of this participant on this day: the phone GPS and wristband of the participant, and the air sensor file of
    the day, which everyone of that day shares. Oldest first."""
    found = [c for c in info.corrections
             if c.removed_utc is None and c.source in CORRECTABLE and c.day == participant.day and (c.source == "air" or c.pid == participant.pid)]
    return sorted(found, key=lambda c: c.made_utc)


def changes_are_current(info) -> bool:
    """Are the time changes saved in the study now exactly those in force when `info` was read? False too when their file cannot be read."""
    try:
        saved = study_corrections.active(study_corrections.load(info.root))
    except StudyError:
        return False
    return set(saved) == set(study_corrections.active(info.corrections))


def change_lines(changes) -> list:
    """One plain line for each change, for example "Wristband: moved 1 hour later (reason: ...)"."""
    return [f"{_NAMES.get(c.source, c.source)}: moved {study_corrections.shift_text(c.shift_s)} (reason: {c.reason})" for c in changes]


# ------------------------------------------------------------------------------------------------------------------ opening a participant
def _unlisted(database, recording_id: str, participant) -> str:
    """Why the database lists nobody for this recording."""
    from . import study_db
    pid = participant.pid
    held = study_db.participant_day(database, pid)
    if held is None:
        return f"{pid} is not in the prepared data (the walk is not known: the GPS track is missing or cannot be used)"
    if held != participant.day:
        return f"the number {pid} is used for more than one participant folder, and the prepared data hold the {pid} of {_day_words(held)}"
    if not recording_id:
        return "its eye-tracker export carries no recording number, so no data can be matched to it"
    return f"the prepared data do not connect this recording with {pid}"


def link_of(database, recording_id, participant) -> Link:
    """What the viewer will show from `database` for a recording with this number, opened for `participant`. Decided with the viewer's own lookup
    (urbanheat.UrbanHeatDb.participant_for_recording); the day of the participant in the database must be this one too. Never raises."""
    from gazewake.urbanheat import UrbanHeatDb
    from . import study_db
    try:
        db = UrbanHeatDb(str(database))
        owner = db.participant_for_recording(recording_id)
        if owner is None:
            return Link(why=_unlisted(database, recording_id, participant))
        if owner != participant.pid:
            return Link(withhold=True, why=f"the same recording number is listed for {owner}, whose values would be shown in its place")
        held = study_db.participant_day(database, owner)
        if held != participant.day:
            return Link(withhold=True, why=f"the number {owner} is used for more than one participant folder, and this recording number belongs to the {owner} of "
                                           f"{_day_words(held)} in the prepared data")
        return Link(linked=True, route=db.route(owner) is not None)
    except Exception as e:                                                   # noqa: BLE001 - whatever a damaged or unreadable database brings
        return Link(withhold=True, why=f"the prepared data cannot be read ({type(e).__name__})")


def prepare_participant(info, participant, progress=None, cancelled=None, ensure=None) -> Prepared:
    """Bring the study database up to date (study_db.ensure_database) and find out whether the viewer may read it for this participant. A preparation that
    fails is not an error of this function: `failure` says why. `outdated` when the saved time changes are not those of `info` any more, whether the
    preparation worked or not. study_scan.StudyCancelled when `cancelled()` answers True."""
    from .study_scan import StudyCancelled
    outdated = Prepared(failure=CHANGED_ELSEWHERE, outdated=True)
    if not changes_are_current(info):
        return outdated
    database, failure = None, ""
    try:
        if ensure is None:
            from . import study_db
            ensure = study_db.ensure_database
        database = ensure(info, progress=progress, cancelled=cancelled)[0]
    except StudyCancelled:
        raise
    except StudyError as e:
        failure = str(e)
    except MemoryError:
        failure = NO_MEMORY
    except Exception as e:                                                   # noqa: BLE001 - what nobody foresaw is said, and the rules for a failure apply
        failure = f"An unexpected error stopped it ({type(e).__name__})."
    _check(cancelled)
    if not changes_are_current(info):                                        # saved while the data were prepared
        return outdated
    if failure:
        return Prepared(failure=failure)
    try:
        from gazewake.neon import NeonExport
        recording_id = NeonExport(str(participant.zip_path)).recording_id    # read as the viewer reads it
    except Exception:                                                        # noqa: BLE001 - the viewer says what is wrong with the export
        return Prepared(database=database)
    link = link_of(database, recording_id, participant)
    _check(cancelled)
    return Prepared(database=database, viewer_database=None if link.withhold else database)


def viewer_shift_sentence(shifts) -> str:
    """For the time shifts that the viewer saved for this recording itself ({source: seconds}, "route" for the line on the map): it adds them on top of what
    the study gives it. "" for none."""
    if not shifts:
        return ""
    listed = ", ".join(f"{name} " + f"{round(x, 3) + 0.0:+.3f}".rstrip("0").rstrip(".") + " s" for name, x in sorted(shifts.items()))
    several = len(shifts) > 1
    others = any(name != "route" for name in shifts)
    remove = "remove the other shifts" if "route" in shifts else "remove " + ("them" if several else "it")
    ways = ["set the route shift in the viewer to 0"] if "route" in shifts else []
    if others:
        ways.append(f"{remove} in the browser viewer (tab \"Alignment\")")
    return (f"The viewer has {'time shifts' if several else 'a time shift'} of its own saved for this recording ({listed}). "
            f"{'They are' if several else 'It is'} added on top of the study's times. If that is not meant, {', and '.join(ways)}.")


def with_viewer_shifts(text: str, shifts, changed: bool) -> str:
    """The sentences for the person with the one about the viewer's own shifts added, marked as one to look at ("[!]" when time changes are saved too)."""
    extra = viewer_shift_sentence(shifts)
    if not extra:
        return text
    mark = "" if text.startswith("[") else "[!] " if changed else "[?] "
    return f"{mark}{text} {extra}"


def after_opening(label: str, link: Link, changes, gpx_path, viewer_shifts=None) -> tuple:
    """(whether the GPS file is to be opened in the viewer, the sentences for the person) once the viewer is open and the prepared data are up to date.
    `viewer_shifts`: the time shifts that the viewer saved for this recording itself, for the values it shows ({source: seconds})."""
    use_gpx, text = _after_opening(label, link, changes, gpx_path)
    shifts = {name: x for name, x in (viewer_shifts or {}).items() if name != "route" or use_gpx or (link.linked and link.route)}
    if shifts and link.linked and link.route:                                # the times are then not simply those with the saved changes
        text = f"{label} is open in the viewer window."
    return use_gpx, with_viewer_shifts(text, shifts, bool(changes))


def _after_opening(label: str, link: Link, changes, gpx_path) -> tuple:
    moved = {c.source for c in changes}
    opened = f"{label} is open in the viewer window."
    if link.linked and link.route:
        return False, opened + (" It shows the times with your saved time changes. The files were not changed." if moved else "")
    others = [_DEVICE[s] for s in ("wrist", "air") if s in moved]
    use_gpx = "gps" not in moved and bool(gpx_path)
    if link.linked:                                                          # its other values are shown; only the route is missing
        if "gps" in moved:
            return False, (f"[!] {opened} The corrected route cannot be shown for this recording, because the prepared data hold no route for it. The route in the "
                           "GPS file is not shown, because its times are not corrected.")
        route = "so the route comes from the GPS file." if use_gpx else "and there is no GPS file to take one from."
        return use_gpx, f"{opened} The prepared data hold no route for this recording, {route}"
    why = link.why or "the prepared data do not hold them"
    if "gps" in moved:
        text = (f"[!] {opened} The corrected route cannot be shown for this recording, because {why}. The route in the GPS file is not shown, because its times "
                "are not corrected. The wristband, air sensor and weather values cannot be shown either.")
    else:
        route = "The route comes from the GPS file." if use_gpx else "There is no single GPS file, so no route is shown."
        text = f"[?] {opened} {route} The wristband, air sensor and weather values cannot be shown for this recording, because {why}."
    if others:
        what = " and ".join(f"the {name}" for name in others)
        text += f" So your saved time change of {what} cannot be seen here."
    return use_gpx, text


def refused_sentence(label: str, failure: str) -> str:
    """For a participant with saved time changes when the data could not be prepared: it is not opened."""
    return (f"[!] {label} was not opened, because the data of all participants could not be prepared. {failure} Time changes are saved for this participant, and "
            "without the prepared data the viewer would show the times without them.")


def opened_without(label: str, failure: str, older_database: bool, gpx_path) -> str:
    """For a participant without time changes who was opened although the data could not be prepared."""
    if older_database:
        how = "with the older study database" + (" and the GPS file" if gpx_path else "")
    elif gpx_path:
        how = "with the GPS file only, so no wristband, air sensor or weather values are shown"
    else:
        how = "without a route and without wristband, air sensor and weather values"
    return f"[!] {label} is open in the viewer window, but the data of all participants could not be prepared. {failure} It was opened as before: {how}."


# ------------------------------------------------------------------------------------------------------------------ exporting
def export_table(info, path, style: str, progress=None, cancelled=None, gate: Gate | None = None, ensure=None, replace=()) -> tuple:
    """Prepare the data of all participants, read the table back from the study database and save it (study_export.export_csv). Returns (table file, notes
    file). `gate` is committed just before the files are saved: from then on the job cannot be cancelled. StudyError(CHANGED_ELSEWHERE), and nothing saved,
    when the saved time changes are not those of `info` any more. `replace`: the files that the person agreed to replace; a file that is there when the table
    is saved and is not among them is not replaced (StudyError)."""
    from . import study_db, study_export

    def require_current() -> None:
        if not changes_are_current(info):
            raise StudyError(CHANGED_ELSEWHERE)
    require_current()
    ensure = ensure if ensure is not None else study_db.ensure_database
    report = None if progress is None else (lambda fraction, sentence: progress(_PREPARE_SHARE * fraction, sentence))
    database = ensure(info, progress=report, cancelled=cancelled)[0]
    _check(cancelled)
    if progress is not None:
        progress(_PREPARE_SHARE, "Reading the prepared table")
    table = study_db.load_table(database)
    _check(cancelled)
    require_current()
    if gate is not None and not gate.commit():
        from .study_scan import StudyCancelled
        raise StudyCancelled()
    if progress is not None:
        progress((1.0 + _PREPARE_SHARE) / 2.0, "Saving the table")
    return study_export.export_csv(table, path, style, info, replace)


def default_export_name(root) -> str:
    """The name suggested for the exported table: "<study folder name> per minute.csv" ("study per minute.csv" for a whole drive)."""
    name = os.path.basename(os.path.normpath(str(root)))
    name = "".join("_" if c in _NOT_IN_A_FILE_NAME or ord(c) < 32 else c for c in name).strip(" .")
    return f"{name or 'study'} per minute.csv"


# ------------------------------------------------------------------------------------------------------------------ comparing
def data_stamp(info) -> str | None:
    """The stamp of the data that `info` would be prepared from now (study_db.fingerprint: it looks at the size and time of change of every file that is read);
    None when it cannot be told."""
    try:
        from . import study_db
        return study_db.fingerprint(info)
    except Exception:                                                        # noqa: BLE001 - not known counts as changed wherever it is asked
        return None


def prepare_comparison(info, progress=None, cancelled=None, ensure=None) -> Comparison:
    """Bring the study database up to date (study_db.ensure_database) and read back what "Compare values..." shows: the table and the names of its values.
    StudyError(CHANGED_ELSEWHERE) when the saved time changes are not those of `info`, before or after, whether the preparation worked or not; any other error
    of the preparation is passed on. study_scan.StudyCancelled when `cancelled()` answers True."""
    from . import study_db
    from .study_scan import StudyCancelled

    def require_current() -> None:
        if not changes_are_current(info):
            raise StudyError(CHANGED_ELSEWHERE)
    require_current()
    stamp = data_stamp(info)                                                 # before the files are read: a change during the reading shows next time
    ensure = ensure if ensure is not None else study_db.ensure_database
    report = None if progress is None else (lambda fraction, sentence: progress(_PREPARE_SHARE * fraction, sentence))
    try:
        database = ensure(info, progress=report, cancelled=cancelled)[0]
        _check(cancelled)
        if progress is not None:
            progress(_PREPARE_SHARE, "Reading the prepared table")
        table = study_db.load_table(database)
        _check(cancelled)
        names = study_db.track_names(database)
    except StudyCancelled:
        raise
    except Exception:
        require_current()                                                    # a change saved meanwhile is what the person has to hear first
        raise
    _check(cancelled)
    require_current()
    return Comparison(table, names, stamp)


# ------------------------------------------------------------------------------------------------------------------ one moment in the video
def place_in_video(minute_s, start_ns, duration_ms) -> tuple:
    """(the time of the video to show, in ms from its beginning; where the minute that begins at `minute_s`, seconds since 1970 UTC, lies) for a recording that
    began at `start_ns` and lasts `duration_ms`: "inside" (the minute begins during the recording: its start is shown), "begins" (the recording begins during
    the minute: the first picture), "before" or "after" (nothing of the minute was recorded: the first or the last picture)."""
    ms = (int(minute_s) * 1_000_000_000 - int(start_ns)) / 1e6
    if ms >= duration_ms:
        return float(duration_ms), "after"
    if ms >= 0:
        return ms, "inside"
    return 0.0, "begins" if ms + _MINUTE_MS > 0 else "before"


def moment_sentence(where: str, minute: str, begins: str, ends: str, position: str) -> str:
    """What the video shows after "Show this moment": `where` as place_in_video gives it, the clock time `minute` ("10:03") that was asked for, the clock times
    at which the recording `begins` and `ends`, and the `position` in the video ("2:30")."""
    if where == "before":
        return f"The minute {minute} is not in the video: the recording began only at {begins}. The video shows its first picture."
    if where == "after":
        return f"The minute {minute} is not in the video: the recording had ended at {ends}. The video shows its last picture."
    if where == "begins":
        return f"The recording began at {begins}, during the minute {minute}, so the video shows its first picture."
    return f"The video is at {position}, where the minute {minute} begins."


def not_moved_sentence(minute: str, kind: str) -> str:
    return f"The video could not be moved to the minute {minute} ({kind})."


def with_moment(text: str, sentence: str, look: str = "") -> str:
    """The sentences about the viewer with the one about the moment after them. `look`: "[?]" or "[!]" when the person has to notice that one (the whole is then
    marked, unless it is already, and so also stands in a box on the viewer)."""
    mark = "" if not look or text.startswith("[") else f"{look} "
    return f"{mark}{text} {sentence}"
