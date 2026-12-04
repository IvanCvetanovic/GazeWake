"""The settings of a study that the person can choose in the program: the two time zones. They are kept in <study folder>/_gazewake/settings.json, the file that
study_scan.read_settings reads. The data files are never changed. No Qt, standard library and gazewake only.

    zone_names()                                        -> the names of the time zones that are offered (the PC's own list, else a built-in one), UTC first
    check_zone(name, offered=None)                      -> the name as it is to be saved (trimmed, spelled as offered)         StudyError: the sentence of timeutil
    now_in_force(root, data_folder)                     -> ZoneState: the two zones, where each comes from and what saved time changes there are    StudyError
    save_zones(root, data_folder, local_tz, air_tz)     -> study_model.StudySettings that are in force afterwards             StudyError
    where_from(origin)                                  -> a plain phrase for "own", "older" or "default"

THE FILE       one JSON object in UTF-8. The names of study_model.StudySettings are the names in it (tuples are lists, None is null); other names that the person or
               another program wrote there stay as they are.
THE RULES      study_scan reads this file OR the older database program's, never both. So the first save writes ALL the settings that are in force (those of the
               older program's file too), and every later save keeps what the file holds. A file that cannot be used (damaged, a link, not a file, too large, a value
               that is not right, text in it that cannot be written down again) is never replaced: the sentence says so and nothing is written. Nothing is written either when the two zones are the ones in force
               already. The file is written the way study_corrections writes corrections.json: the study folder and _gazewake are checked first (a link or a
               network place is refused), the file is read again while a lock is held, it is made under another name and put in place in one step. A _gazewake
               that this save made and that stays empty is removed again.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
from pathlib import Path

from gazewake import timeutil
from gazewake.annotations import SaveLock, StoreError, atomic_write

from . import study_corrections, study_scan
from .study_model import DEFAULT_ZONE, SOURCE_NAMES, StudyError, StudySettings

__all__ = ["FILE_NAME", "LOCK_NAME", "ZONE_NAMES", "COMMON_ZONES", "SAVING_WORDS", "OLDER_WORDS", "ZoneState", "zone_names", "check_zone", "now_in_force", "save_zones", "where_from",
           "saved_changes", "changes_words"]

FILE_NAME = "settings.json"
LOCK_NAME = "settings.json.lock"                             # there only while a save is under way
ZONE_NAMES = ("local_tz", "air_tz")                          # the settings that can be chosen
_NAME = re.compile(r"[A-Za-z0-9_+\-/]+")                     # what timeutil accepts as the spelling of a zone
_WHERE = {"own": "this study's own settings file", "older": "the settings file of the older database program", "default": f"the program's default ({DEFAULT_ZONE})"}

SAVING_WORDS = (
    "The times of every participant are read again with the new zones, and the prepared file study.sqlite is built again.",
    "Saved time changes (\"Fix time\") stay as they are. Each belongs to a participant, or to the air sensor, and to a day, named as the day folder is named, and "
    "moves the times of that device by a fixed number of seconds. None is renamed, moved or worked out again, so each still acts on the same files. A change that "
    "was made only because a zone was wrong may no longer be right: look at it again with \"Fix time\".",
    "The dates that are shown follow the clock of the people. A recording close to midnight may therefore show on the next or the earlier date, although it stays "
    "in its day folder and with its participant. The data check counts the air-sensor and weather data of a day from midnight to midnight on that clock. Files "
    "that are added later are put under the day on that clock.")

# Said as well when the study has no settings file of its own and the older database program's file is the one that is read: the first save changes that.
OLDER_WORDS = ("This study has no settings file of its own yet, only that of the older database program. Saving a different choice makes one: every setting that the study has now (for "
               "example the weather stations) is copied into settings.json, and from then on the file of the older database program is no longer read for this study. "
               "That file is left exactly as it is.")

# The zones that are offered when the PC has no list of its own (Python for Windows brings no time zone data; the rules themselves come from Windows, through
# timeutil). Any other name that timeutil knows can still be typed.
COMMON_ZONES = (
    "UTC",
    "Europe/Vienna", "Europe/Berlin", "Europe/Zurich", "Europe/Prague", "Europe/Budapest", "Europe/Bratislava", "Europe/Warsaw", "Europe/Ljubljana", "Europe/Zagreb",
    "Europe/Belgrade", "Europe/Sarajevo", "Europe/Skopje", "Europe/Rome", "Europe/Madrid", "Europe/Paris", "Europe/Brussels", "Europe/Amsterdam", "Europe/Luxembourg",
    "Europe/Copenhagen", "Europe/Oslo", "Europe/Stockholm", "Europe/Helsinki", "Europe/Tallinn", "Europe/Riga", "Europe/Vilnius", "Europe/London", "Europe/Dublin",
    "Europe/Lisbon", "Atlantic/Reykjavik", "Atlantic/Azores", "Atlantic/Canary", "Europe/Athens", "Europe/Bucharest", "Europe/Sofia", "Europe/Kyiv", "Europe/Chisinau",
    "Europe/Istanbul", "Europe/Moscow", "Europe/Minsk", "Europe/Malta", "Europe/Tirane",
    "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu", "America/Toronto",
    "America/Vancouver", "America/Edmonton", "America/Winnipeg", "America/Halifax", "America/St_Johns", "America/Mexico_City", "America/Bogota", "America/Lima",
    "America/Santiago", "America/Argentina/Buenos_Aires", "America/Sao_Paulo", "America/Caracas", "America/Havana", "America/Panama", "America/Montevideo",
    "Asia/Tokyo", "Asia/Seoul", "Asia/Shanghai", "Asia/Hong_Kong", "Asia/Taipei", "Asia/Singapore", "Asia/Kuala_Lumpur", "Asia/Bangkok", "Asia/Jakarta", "Asia/Manila",
    "Asia/Ho_Chi_Minh", "Asia/Kolkata", "Asia/Dhaka", "Asia/Karachi", "Asia/Kathmandu", "Asia/Colombo", "Asia/Dubai", "Asia/Tehran", "Asia/Baghdad", "Asia/Riyadh",
    "Asia/Jerusalem", "Asia/Beirut", "Asia/Tbilisi", "Asia/Yerevan", "Asia/Baku", "Asia/Tashkent", "Asia/Almaty", "Asia/Yekaterinburg", "Asia/Novosibirsk",
    "Asia/Vladivostok",
    "Africa/Cairo", "Africa/Lagos", "Africa/Nairobi", "Africa/Johannesburg", "Africa/Casablanca", "Africa/Algiers", "Africa/Tunis", "Africa/Accra", "Africa/Addis_Ababa",
    "Australia/Sydney", "Australia/Melbourne", "Australia/Brisbane", "Australia/Perth", "Australia/Adelaide", "Australia/Darwin", "Australia/Hobart", "Pacific/Auckland",
    "Pacific/Fiji", "Pacific/Guam")


@dataclasses.dataclass(frozen=True)
class ZoneState:
    """What the study has now: the two zones, where each comes from ("own", "older" or "default") and the saved time changes in force."""
    local_tz: str
    air_tz: str
    local_from: str
    air_from: str
    changes: dict                                            # source ("gps", "wrist", "air") -> how many saved time changes are in force; {} when there is none
    changes_problem: str = ""                                # the sentence that says why the saved time changes could not be counted ("" when they could)
    source: str = "default"                                  # the file that the settings are read from: "own" (_gazewake/settings.json), "older" (the older program's) or "default"


# ------------------------------------------------------------------------------------------------------------------ the names
def _names_of_the_pc() -> list:
    """The time zone names that the PC's own database lists. Empty when there is none (Python for Windows has none): the one place that asks, so that a test can
    stand in for a PC without a list."""
    try:
        import zoneinfo
        return sorted(zoneinfo.available_timezones())
    except Exception:                                        # noqa: BLE001 - no data, a damaged data folder ...: then the built-in list serves
        return []


def zone_names() -> list:
    """The names that are offered, "UTC" first, each once: the PC's own list, else the built-in one."""
    own = [name for name in _names_of_the_pc() if isinstance(name, str) and _NAME.fullmatch(name) and len(name) <= 64]
    offered = own or list(COMMON_ZONES)
    return ["UTC"] + [name for name in offered if name != "UTC"]


def check_zone(name, offered=None) -> str:
    """The zone `name` as it is to be saved: trimmed, and spelled as the list `offered` (default: zone_names()) spells it when only the capitals differ
    ("europe/budapest"). StudyError with the sentence of timeutil for a name that is not a time zone, and with a sentence of its own for none."""
    if not isinstance(name, str) or not name.strip():
        raise StudyError("No time zone was chosen. Choose one from the list, or type its name, for example Europe/Budapest or UTC.")
    text = name.strip()
    spelled = {known.casefold(): known for known in (zone_names() if offered is None else offered)}.get(text.casefold())
    try:
        return timeutil.validate_tz(spelled or text)
    except timeutil.TimeZoneError as e:
        raise StudyError(str(e)) from None


def changes_words(changes: dict, problem: str = "") -> str:
    """Whether the study has saved time changes ("Fix time"), in plain words; `changes` is {source: how many}, `problem` the sentence of a file that cannot be read."""
    if problem:
        return f"Saved time changes: they could not be counted. {problem}"
    if not changes:
        return "Saved time changes in this study: none."
    parts = ", ".join(f"{SOURCE_NAMES.get(source, source).lower()} {n}" for source, n in sorted(changes.items()))
    return f"Saved time changes in this study: {sum(changes.values())} ({parts}). They stay, as described below."


def where_from(origin: str) -> str:
    """"own", "older" or "default" in plain words."""
    return _WHERE.get(origin, _WHERE["default"])


# ------------------------------------------------------------------------------------------------------------------ what is in force
def saved_changes(root) -> dict:
    """The saved time changes (Fix time) that are in force in the study, counted by source: {"gps": 1, "air": 2}; {} when there is none. StudyError when the file
    of the changes cannot be used."""
    counts: dict = {}
    for change in study_corrections.active(study_corrections.load(root)):
        counts[change.source] = counts.get(change.source, 0) + 1
    return counts


def now_in_force(root, data_folder) -> ZoneState:
    """The zones of the study as they are on disk now. StudyError when the settings cannot be used; a file of saved time changes that cannot be used is told in
    `changes_problem`, because the zones can be chosen all the same."""
    found = study_scan.read_settings(root, data_folder)
    try:
        changes, problem = saved_changes(root), ""
    except StudyError as e:
        changes, problem = {}, str(e)
    return ZoneState(found.settings.local_tz, found.settings.air_tz, found.origin["local_tz"], found.origin["air_tz"], changes, problem, found.source)


# ------------------------------------------------------------------------------------------------------------------ saving
def _plain(value):
    return list(value) if isinstance(value, tuple) else value


def _refused(error: StudyError) -> StudyError:
    return StudyError(f"{error} Nothing was saved, and no file was changed.")


def _not_saved() -> StudyError:
    return StudyError(f"The time zones could not be saved in the folder {study_corrections.OWN_FOLDER} of the study. Check that you may write there, that the "
                      f"drive is not full and that no other program has the file {FILE_NAME} open. Nothing was changed.")


def _already(settings: StudySettings, wanted: dict) -> bool:
    return all(getattr(settings, name) == zone for name, zone in wanted.items())


def save_zones(root, data_folder, local_tz: str, air_tz: str) -> StudySettings:
    """Make `local_tz` (the clock of the people) and `air_tz` (the zone of the air sensor's time stamps) the zones of the study: the settings that are in force
    are saved in <study folder>/_gazewake/settings.json with these two changed (see the top of this module). Nothing at all is written, and no folder made, when
    they are the zones in force already. Returns the settings in force afterwards. StudyError, a plain sentence, for a name that is not a time zone, for settings or
    a place that cannot be used and for a file that cannot be saved; nothing is changed then."""
    wanted = {"local_tz": check_zone(local_tz), "air_tz": check_zone(air_tz)}              # before any file is asked
    try:
        before = study_scan.read_settings(root, data_folder)
    except StudyError as e:
        raise _refused(e) from None
    if _already(before.settings, wanted):
        return before.settings
    folder = study_corrections.own_folder(root)                                          # the study folder, and a _gazewake that is no link
    existed = os.path.lexists(folder)
    folder = study_corrections.own_folder(root, create=True)
    lock_path = os.path.join(folder, LOCK_NAME)
    if study_corrections.is_link(lock_path):
        raise StudyError(f"The file {study_corrections.OWN_FOLDER}/{LOCK_NAME} is a link to another place, which is not followed. Remove that link.")
    lock = SaveLock(lock_path)
    written = False
    try:
        try:
            lock.acquire()
        except StoreError:
            raise StudyError("Another GazeWake window is saving the settings of this study right now. Try again in a moment.") from None
        try:
            now = study_scan.read_settings(root, data_folder)                            # again: what was there before the lock may have changed
        except StudyError as e:
            raise _refused(e) from None
        if _already(now.settings, wanted):
            return now.settings
        merged = dict(now.own or {})                                                     # what the file holds stays, the names that are not known too
        for name, value in dataclasses.asdict(now.settings).items():
            merged[name] = _plain(value)
        merged.update(wanted)
        try:
            data = (json.dumps(merged, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        except (ValueError, RecursionError):                                             # what was read cannot be written down again: text that is no text, a depth ...
            raise _refused(StudyError(f"The settings file {study_corrections.OWN_FOLDER}/{FILE_NAME} holds text that cannot be written down again (a character in a "
                                      f"name or a value that is not valid text).")) from None
        if len(data) > study_scan.MAX_SETTINGS_BYTES:
            raise StudyError(f"The settings file {study_corrections.OWN_FOLDER}/{FILE_NAME} would become larger than 1 MB. Nothing was saved.")
        try:
            atomic_write(Path(folder, FILE_NAME), data)
        except OSError:
            raise _not_saved() from None
        written = True
        return dataclasses.replace(now.settings, **wanted)
    finally:
        lock.release()
        if not existed and not written:                                                  # a folder that this call made for nothing
            try:
                os.rmdir(folder)
            except OSError:
                pass
