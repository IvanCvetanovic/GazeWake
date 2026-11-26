"""Coverage and checks of a study folder: the stretches of time each source has data for, and the findings in plain words. Pure functions on what the readers
return (study_model); nothing here opens a file. No Qt, standard library only.

All instants are whole seconds since 1970-01-01 UTC. Clock times in the sentences are those of the zone `tz`; `day` ("YYYY-MM-DD") is the participant's day, so
that a time on another day is written with its date.

THE RULES IN SHORT
    position ("fix")  a second of the GPS track with a latitude and a longitude; 0, 0 (what a device writes when it has no position) does not count
    walk              from the first fix to the last one + 1 s; none with fewer than 10 fixes or when they cover less than 60 s
    walk minutes      every clock minute that the walk touches
    weather           a 10-minute station value stamped T covers T to T + 10 minutes
    a shift           `suggestion_s` is what would have to be ADDED to the times of that source (+ later). It is only ever a suggestion.
    air clock         the air sensor writes down where it is. A shift of whole hours (none included) FITS a walk when at least 70 % of at least 5 of those
                      places are within 100 m of the phone at the same moment. One file has one clock, so the walks that share a file decide together: the shift
                      that fits the most of them wins, and no shift wins a tie. Hours are only suggested from the coverage of a file that holds no places.
"""
from __future__ import annotations

import bisect
import datetime as dt
import functools
import math

from gazewake import timeutil

from .study_model import SOURCE_NAMES, Finding, Span

__all__ = ["wall_to_utc", "day_bounds", "clock_text", "date_text", "range_text", "length_text", "merge_spans", "clip_spans", "eye_spans", "gps_fixes",
           "gps_spans", "walk_of", "wrist_minutes", "wrist_spans", "air_minutes", "air_spans", "weather_spans", "walk_minutes", "walk_share", "overlap_s",
           "overlap_share", "suggest_hours", "check_gps", "check_eye", "check_wrist", "check_air", "air_positions", "check_air_clock",
           "check_walk_sources", "missing_finding", "duplicate_findings", "source_status", "HOUR_SHIFTS"]

NS = 1_000_000_000
GPS_SPLIT_S = 120                  # fixes further apart than this: two stretches of the track, and a gap that is reported
GPS_LONG_GAP_S = 600               # a gap longer than this is a problem, a shorter one a note
GPS_MIN_FIXES = 10
GPS_MIN_S = 60
AIR_SPLIT_S = 120                  # air-sensor rows further apart than this (start to start): two stretches
WEATHER_LABEL_S = 600
EYE_MIN_OVERLAP_S = 60
LOW_SHARE = 0.5                    # less of the walk than this is "little"
SUGGEST_SHARE = 0.8                # a shift is only suggested when it covers at least this much ...
SUGGEST_GAIN = 0.3                 # ... and at least this much more than without a shift
HOUR_SHIFTS = tuple(sign * hours for hours in range(1, 15) for sign in (1, -1))       # nearest to zero first, later before earlier
POSITION_NEAR_M = 100.0            # a place the air sensor wrote down fits when it is this close to the phone at the same moment
POSITION_SHARE = 0.7               # ... a shift fits a walk when at least this share of the places fit
POSITION_MIN = 5                   # ... of at least this many
POSITION_FAR_M = 500.0             # the sensor was "somewhere else" when the median distance during the walk is more than this
POSITION_PAIR_S = 90               # a position is compared with a fix at most this far away in time
EARTH_RADIUS_M = 6371000.0
_ROUNDING = 1e-9
_DAY_S = 86400
_EPOCH_ORDINAL = dt.date(1970, 1, 1).toordinal()
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_MISSING = {
    "eye": ("check", "No eye-tracker export (a .zip file) was found for this participant."),
    "gps": ("problem", "No GPS file (.gpx) was found for this participant. The walk cannot be placed without the GPS track."),
    "wrist": ("check", "No wristband files (.csv) were found for this participant."),
    "air": ("check", "No air sensor file (.csv) was found for this day."),
    "weather": ("check", "No weather values were found for this day."),
}


# ------------------------------------------------------------------------------------------------------------------ clock times
@functools.lru_cache(maxsize=8192)
def _offset_of_quarter(quarter: int, tz: str) -> int:
    try:
        return timeutil.utc_offset_s(quarter * 900 * NS, tz)
    except Exception:                                                        # noqa: BLE001 - an instant the zone service cannot answer for
        return 0


def _offset(t: int, tz: str) -> int:
    """Seconds to add to UTC for the clock time at `t` (zone rules change on quarter hours, so one question per quarter hour is enough)."""
    return _offset_of_quarter(t // 900, tz)


def wall_to_utc(wall_s: int, tz: str) -> int:
    """The instant of a clock time of zone `tz`, given as seconds since 1970 read as if it were UTC. The hour that happens twice gives its first run; a time
    that the clocks jumped over gives the instant as much after the jump."""
    candidates = {_offset(wall_s - _DAY_S, tz), _offset(wall_s + _DAY_S, tz)}
    valid = [o for o in candidates if _offset(wall_s - o, tz) == o]
    return wall_s - (max(valid) if valid else min(candidates))


def day_bounds(day: str, tz: str) -> tuple[int, int]:
    """(start, end) of the local day "YYYY-MM-DD": 23, 24 or 25 hours."""
    wall = (dt.date.fromisoformat(day).toordinal() - _EPOCH_ORDINAL) * _DAY_S
    return wall_to_utc(wall, tz), wall_to_utc(wall + _DAY_S, tz)


def _local_date(t: int, tz: str) -> dt.date:
    ordinal = (t + _offset(t, tz)) // _DAY_S + _EPOCH_ORDINAL
    return dt.date.fromordinal(min(max(ordinal, 1), dt.date.max.toordinal()))


def clock_text(t: int, tz: str) -> str:
    """"09:45": the clock time at `t`."""
    minutes = (t + _offset(t, tz)) % _DAY_S // 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def date_text(day) -> str:
    """"4 Mar 2031" for a date or "YYYY-MM-DD"."""
    if isinstance(day, str):
        try:
            day = dt.date.fromisoformat(day)
        except ValueError:
            return day
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def _moment_text(t: int, tz: str, day: str, end: bool = False) -> str:
    """The clock time, with its date when it is not on `day`; the midnight that ends the day is written 24:00."""
    date, clock = _local_date(t, tz), clock_text(t, tz)
    if end and clock == "00:00" and _local_date(t - 1, tz).isoformat() == day:
        return "24:00"
    return clock if date.isoformat() == day else f"{date.day} {_MONTHS[date.month - 1]} {clock}"


def range_text(start: int, end: int, tz: str, day: str) -> str:
    """"09:45 to 09:59"; both ends with their full date when they lie in different years (a device that wrote a time without having a clock)."""
    first, last = _local_date(start, tz), _local_date(end, tz)
    if first.year != last.year:
        return f"{date_text(first)} {clock_text(start, tz)} to {date_text(last)} {clock_text(end, tz)}"
    return f"{_moment_text(start, tz, day)} to {_moment_text(end, tz, day, end=True)}"


def length_text(seconds: float) -> str:
    """"14 min", "8 h 5 min", "40 s"."""
    if seconds < 60:
        return f"{int(max(0, seconds))} s"
    minutes = int(seconds / 60 + 0.5)
    if minutes < 120:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _hours_text(shift_s: int) -> str:
    hours = abs(shift_s) // 3600
    return "1 hour" if hours == 1 else f"{hours} hours"


def _moved_text(shift_s: int) -> str:
    return f"moved {_hours_text(shift_s)} {'later' if shift_s > 0 else 'earlier'}"


def _distance_text(metres: float) -> str:
    return f"{metres / 1000:.1f} km" if metres >= 950 else f"{int(round(metres / 10.0)) * 10} m"


# ------------------------------------------------------------------------------------------------------------------ coverage
def merge_spans(intervals, kind: str = "data", max_gap: int = 0) -> list:
    """Spans of (start, end) pairs: pairs that overlap, touch or lie at most `max_gap` seconds apart become one."""
    out: list = []
    for start, end in sorted(intervals):
        if out and start - out[-1][1] <= max_gap:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [Span(start, end, kind) for start, end in out]


def clip_spans(spans, start_s: int, end_s: int) -> list:
    """The parts of the spans inside start_s .. end_s."""
    return [Span(max(s.start_s, start_s), min(s.end_s, end_s), s.kind) for s in spans if s.end_s > start_s and s.start_s < end_s]


def eye_spans(info) -> list:
    """The one stretch of an eye-tracker recording (the start rounded down and the end rounded up to whole seconds)."""
    return [Span(info.start_ns // NS, -(-(info.start_ns + info.duration_ns) // NS))]


def gps_fixes(gps) -> list:
    """[(second, latitude, longitude), ...] of the seconds that have a position."""
    return [(row["t_s"], row["lat"], row["lon"]) for row in gps.seconds
            if row["lat"] is not None and row["lon"] is not None and not (row["lat"] == 0 and row["lon"] == 0)]


def gps_spans(fixes) -> list:
    """The runs of the track, split where two fixes are more than 120 s apart."""
    return merge_spans([(t, t + 1) for t, _, _ in fixes], max_gap=GPS_SPLIT_S - 1)


def walk_of(fixes) -> Span | None:
    """The walk (kind "walk"), None when the track is too short to place one."""
    if len(fixes) < GPS_MIN_FIXES or fixes[-1][0] - fixes[0][0] < GPS_MIN_S:
        return None
    return Span(fixes[0][0], fixes[-1][0] + 1, "walk")


def wrist_minutes(wrist) -> tuple[set, set]:
    """(minutes with heart rate, minutes worn on the wrist), each as the set of the clock-minute starts."""
    heart = {t - t % 60 for t, values in wrist.minutes.items() if values.get("hr_bpm") is not None}
    worn = {t - t % 60 for t, values in wrist.minutes.items() if values.get("wear_pct") == 100}
    return heart, worn


def wrist_spans(wrist) -> list:
    """The stretches worn on the wrist (kind "worn") and the stretches with heart rate (kind "data"), in time order."""
    heart = [(t, t + 60) for t, values in wrist.minutes.items() if values.get("hr_bpm") is not None]
    worn = [(t, t + 60) for t, values in wrist.minutes.items() if values.get("wear_pct") == 100]
    spans = merge_spans(heart, "data") + merge_spans(worn, "worn")
    return sorted(spans, key=lambda s: (s.start_s, s.end_s, s.kind))


def _measured(air) -> list:
    return [row for row in air.rows if not row["is_placeholder"]]


def air_minutes(air) -> set:
    """The clock minutes with a row that holds a measurement (a placeholder row holds none)."""
    return {row["row_start_s"] - row["row_start_s"] % 60 for row in _measured(air)}


def air_spans(air, day_start_s: int, day_end_s: int) -> list:
    """The stretches with measurements, cut to the day."""
    spans = merge_spans([(row["row_start_s"], row["row_start_s"] + 60) for row in _measured(air)], max_gap=AIR_SPLIT_S - 60)
    return clip_spans(spans, day_start_s, day_end_s)


def weather_spans(stations: dict, day_start_s: int, day_end_s: int) -> list:
    """The stretches of the day for which some station has an air temperature. `stations` is WeatherData.stations."""
    intervals = {(label, label + WEATHER_LABEL_S) for values in stations.values() for label, row in values.items()
                 if row.get("tl_c") is not None and label + WEATHER_LABEL_S > day_start_s and label < day_end_s}
    return clip_spans(merge_spans(intervals), day_start_s, day_end_s)


# ------------------------------------------------------------------------------------------------------------------ shares and shifts
def walk_minutes(walk: Span) -> range:
    return range(walk.start_s - walk.start_s % 60, walk.end_s, 60)


def walk_share(minutes: set, walk: Span, shift_s: int = 0) -> tuple[int, int]:
    """(walk minutes that a source covers after its times are shifted by `shift_s`, a whole number of minutes; all walk minutes)."""
    wanted = walk_minutes(walk)
    # over the minutes of the source, not of the walk: one wrong time stamp in a track can make a "walk" of years, which must not be counted one by one
    return sum(1 for m in minutes if m + shift_s in wanted), len(wanted)


def overlap_s(moved: Span, fixed: Span, shift_s: int = 0) -> int:
    """The seconds that `moved`, shifted by `shift_s`, shares with `fixed`."""
    return max(0, min(moved.end_s + shift_s, fixed.end_s) - max(moved.start_s + shift_s, fixed.start_s))


def overlap_share(moved: Span, fixed: Span, shift_s: int = 0) -> float:
    """The shared time as a share of the shorter of the two."""
    shorter = min(moved.end_s - moved.start_s, fixed.end_s - fixed.start_s)
    return overlap_s(moved, fixed, shift_s) / shorter if shorter > 0 else 0.0


def suggest_hours(score) -> int | None:
    """The whole number of hours (-14 .. 14, not 0) by which a source fits best, or None. `score(hours)` is the share (0..1) after that shift. Of equally good
    shifts the one nearest to zero wins, and later before earlier. It is only suggested when it scores at least 0.8 and at least 0.3 more than no shift."""
    unshifted = score(0)
    best_hours, best = None, -1.0
    for hours in HOUR_SHIFTS:
        value = score(hours)
        if value > best:
            best_hours, best = hours, value
    if best >= SUGGEST_SHARE - _ROUNDING and best - unshifted >= SUGGEST_GAIN - _ROUNDING:
        return best_hours
    return None


# ------------------------------------------------------------------------------------------------------------------ findings
def missing_finding(source: str) -> Finding:
    """What is said when there is nothing to read for a source."""
    severity, text = _MISSING[source]
    return Finding(severity, f"{source.upper()}_MISSING", text, source)


def check_gps(fixes: list, tz: str, day: str) -> list:
    """A track that is too short, and gaps in it."""
    found = []
    if not fixes:
        found.append(Finding("problem", "GPS_TOO_SHORT", "The GPS file holds no position at all, so the walk cannot be placed.", "gps"))
    elif walk_of(fixes) is None:
        found.append(Finding("problem", "GPS_TOO_SHORT", f"The GPS track is too short to place the walk: it has {len(fixes)} "
                             f"{'position' if len(fixes) == 1 else 'positions'} over {length_text(fixes[-1][0] - fixes[0][0])} (at least {GPS_MIN_FIXES} "
                             "positions over 1 minute are needed).", "gps"))
    gaps = [(b[0] - a[0], a[0], b[0]) for a, b in zip(fixes, fixes[1:]) if b[0] - a[0] > GPS_SPLIT_S]
    for severity, chosen, limit in (("problem", [g for g in gaps if g[0] > GPS_LONG_GAP_S], "10 minutes"),
                                    ("note", [g for g in gaps if g[0] <= GPS_LONG_GAP_S], "2 minutes")):
        if not chosen:
            continue
        length, start, end = max(chosen, key=lambda g: (g[0], -g[1]))
        where = f"{length_text(length)}, from {range_text(start, end, tz, day)}"
        if len(chosen) == 1:
            text = f"The GPS track has a gap without any position: {where}."
        else:
            text = f"The GPS track has {len(chosen)} gaps of more than {limit} without any position. The longest one: {where}."
        found.append(Finding(severity, "GPS_GAP", text, "gps"))
    return found


def check_eye(eye: Span, walk: Span, tz: str, day: str) -> list:
    """Does the eye recording lie on the walk? A suggested shift is given twice, once for each of the two files: only the person can tell which one is wrong."""
    shared, shorter = overlap_s(eye, walk), min(eye.end_s - eye.start_s, walk.end_s - walk.start_s)
    both = f"The eye recording ({range_text(eye.start_s, eye.end_s, tz, day)}) and the walk in the GPS track ({range_text(walk.start_s, walk.end_s, tz, day)})"
    if shared < EYE_MIN_OVERLAP_S:
        severity, code, text = "problem", "EYE_NO_OVERLAP", f"{both} have less than 1 minute in common."
    elif shared < LOW_SHARE * shorter:
        severity, code, text = "check", "EYE_LITTLE_OVERLAP", f"{both} have only {length_text(shared)} in common, less than half of the shorter one."
    else:
        return []
    eye_hours = suggest_hours(lambda hours: overlap_share(eye, walk, hours * 3600))
    gps_hours = suggest_hours(lambda hours: overlap_share(walk, eye, hours * 3600))
    if eye_hours is None:
        text += " One of the two files may belong to another walk or have a wrong time."
    else:
        shift = eye_hours * 3600
        text += (f" The eye recording may be shifted by about {_hours_text(shift)}: {_moved_text(shift)}, it would fit the GPS track. The GPS file may be the "
                 "wrong one instead; only you can tell which of the two it is.")
    found = [Finding(severity, code, text, "eye", None if eye_hours is None else eye_hours * 3600)]
    if gps_hours is not None:
        shift = gps_hours * 3600
        found.append(Finding("check", "GPS_SHIFT", f"The GPS track may be shifted by about {_hours_text(shift)}: {_moved_text(shift)}, it would fit the eye "
                             "recording. The eye recording may be the wrong one instead; only you can tell which of the two it is.", "gps", shift))
    return found


def check_wrist(wrist, walk: Span) -> list:
    """Is there heart rate for at least half of the walk?"""
    heart, worn = wrist_minutes(wrist)
    covered, total = walk_share(heart, walk)
    if covered >= LOW_SHARE * total:
        return []
    text = f"The wristband has a heart rate for only {covered} of the {total} minutes of the walk."
    if "pulse-rate" not in wrist.streams:
        text += " No heart rate file (pulse-rate) is among its files."
    wearing_known = any(values.get("wear_pct") is not None for values in wrist.minutes.values())
    if wearing_known and walk_share(worn, walk)[0] < LOW_SHARE * total:
        text += " The band may not have been worn during the walk."
    hours = suggest_hours(lambda h: walk_share(heart, walk, h * 3600)[0] / total)
    shift = None
    if hours is not None:
        shift = hours * 3600
        text += f" Its times may be shifted by about {_hours_text(shift)}: {_moved_text(shift)}, they would fit the walk."
    return [Finding("check", "WRIST_LITTLE", text, "wrist", shift)]


def check_air(air, walk: Span) -> list:
    """Are there measurements for at least half of the walk?"""
    minutes = air_minutes(air)
    covered, total = walk_share(minutes, walk)
    if covered >= LOW_SHARE * total:
        return []
    text = (f"The air sensor has measurements for only {covered} of the {total} minutes of the walk. It may not have been running, or the file may belong to "
            "another day.")
    # a file with places is judged by check_air_clock: that another hour happens to hold rows says nothing about the clock
    hours = None if len(air_positions(air)) >= POSITION_MIN else suggest_hours(lambda h: walk_share(minutes, walk, h * 3600)[0] / total)
    shift = None
    if hours is not None:
        shift = hours * 3600
        text += f" Its times may be shifted by about {_hours_text(shift)}: {_moved_text(shift)}, they would fit the walk."
    return [Finding("check", "AIR_LITTLE", text, "air", shift)]


def _distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def _median(values: list) -> float:
    ordered, middle = sorted(values), len(values) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def air_positions(air) -> list:
    """[(row start, latitude, longitude), ...] of the rows with a place, in time order (0, 0 is no place)."""
    return sorted((row["row_start_s"], row["lat"], row["lon"]) for row in air.rows
                  if row.get("lat") is not None and row.get("lon") is not None and not (row["lat"] == 0 and row["lon"] == 0)
                  and -90 <= row["lat"] <= 90 and -180 <= row["lon"] <= 180)


def _distances(positions: list, times: list, fixes: list, walk: Span, shift_s: int) -> list:
    """For every place that falls into the walk after the shift: the metres to the fix nearest in time (at most 90 s away)."""
    out = []
    for i in range(bisect.bisect_left(times, walk.start_s - shift_s), bisect.bisect_left(times, walk.end_s - shift_s)):
        moment = times[i] + shift_s
        j = bisect.bisect_left(fixes, (moment,))
        near = min((k for k in (j - 1, j) if 0 <= k < len(fixes)), key=lambda k: abs(fixes[k][0] - moment))
        if abs(fixes[near][0] - moment) <= POSITION_PAIR_S:
            out.append(_distance_m(positions[i][1], positions[i][2], fixes[near][1], fixes[near][2]))
    return out


def check_air_clock(air, walks: list) -> list:
    """Is the air sensor's clock right? `walks`: [(fixes, walk Span), ...] of everyone whose values come from this one file. Returns one list of findings for
    each of them. A file that covers the whole day shows a wrong clock only through the places it wrote down, and one walk alone can mislead (the sensor may
    have gone the same way at another hour), so all walks decide together (see THE RULES IN SHORT)."""
    positions = air_positions(air)
    times = [p[0] for p in positions]
    walks = [(fixes, walk) for fixes, walk in walks]
    found: list = [[] for _ in walks]
    fitting: dict = {}                                                       # hours -> the share of fitting places, one for each walk that it fits
    unshifted: list = [[] for _ in walks]                                    # the distances without a shift
    for hours in (0,) + HOUR_SHIFTS:
        for index, (fixes, walk) in enumerate(walks):
            if not fixes:
                continue
            metres = _distances(positions, times, fixes, walk, hours * 3600)
            if hours == 0:
                unshifted[index] = metres
            if len(metres) >= POSITION_MIN:
                share = sum(m <= POSITION_NEAR_M for m in metres) / len(metres)
                if share >= POSITION_SHARE - _ROUNDING:
                    fitting.setdefault(hours, []).append(share)
    # most walks; then no shift; then the closer fit; then the shift nearest to zero, later before earlier (the order they were tried in)
    best = max(fitting, key=lambda h: (len(fitting[h]), h == 0, sum(fitting[h]), -abs(h)), default=0)
    if best:
        shift = best * 3600
        text = (f"The places the air sensor wrote down match the phone's GPS track only when the sensor's times are {_moved_text(shift)}. Its clock may be "
                f"off by about {_hours_text(shift)}.")
        text += (" If the GPS file has a wrong time instead, the sensor is right." if len(walks) == 1 else
                 f" This was judged from all {len(walks)} walks that share this file.")
        return [[Finding("check", "AIR_CLOCK", text, "air", shift)] for _ in walks]
    for index, metres in enumerate(unshifted):
        if len(metres) >= POSITION_MIN and _median(metres) > POSITION_FAR_M:
            found[index].append(Finding("check", "AIR_ELSEWHERE", "During the walk the places the air sensor wrote down are about "
                                        f"{_distance_text(_median(metres))} away from the phone's GPS track. The sensor may not have been with this "
                                        "participant, or one of the two files has a wrong time. Please check before you use its values for this walk.", "air"))
    return found


def check_walk_sources(walk: Span, fixes: list, tz: str, day: str, eye: Span | None = None, wrist=None, air=None) -> list:
    """Every check that compares one source of one participant with the walk (the air sensor's clock, which a whole day shares, is check_air_clock's). `eye`
    is the stretch of the recording, `wrist` a WristData, `air` an AirData; None: nothing to compare."""
    found = []
    if eye is not None:
        found += check_eye(eye, walk, tz, day)
    if wrist is not None:
        found += check_wrist(wrist, walk)
    if air is not None:
        found += check_air(air, walk)
    return found


def duplicate_findings(entries: list) -> None:
    """Adds a DUPLICATE problem to every participant that shares the id of its eye recording or of its wristband with another one.
    `entries`: [(ParticipantInfo, eye recording id, wristband id), ...]; an empty id says nothing and is never compared."""
    for index, source, what, phrase in ((1, "eye", "eye recording", "The same eye recording (the same recording id)"),
                                        (2, "wrist", "wristband", "The same wristband data (the same wristband id)")):
        groups: dict = {}
        for entry in entries:
            key = (entry[index] or "").strip().casefold()
            if key:
                groups.setdefault(key, []).append(entry[0])
        for people in groups.values():
            if len(people) < 2:
                continue
            for person in people:
                others = ", ".join(f"{p.pid} ({date_text(p.day)})" for p in people if p is not person)
                person.findings.append(Finding("problem", "DUPLICATE", f"{phrase} is also found for {others}. A file of this {what} may have been copied "
                                               "into the wrong participant folder.", source))


def source_status(source: str, present: bool, broken: bool, findings: list) -> str:
    """The state of one source of a participant: "problem" when a file cannot be read or is not clear, else "missing" when there is nothing to read, else the
    worst of the findings about this source ("problem", then "check"), else "ok" (a note changes nothing)."""
    if source not in SOURCE_NAMES:
        raise ValueError(f"unknown source {source!r}")
    if broken:
        return "problem"
    if not present:
        return "missing"
    severities = {f.severity for f in findings if f.source == source}
    if "problem" in severities:
        return "problem"
    return "check" if "check" in severities else "ok"
