"""Which measurements of the combined per-minute table (study_model.StudyTable) moved together in the same walks, worked out person by person. Everything
here only describes these walks: rank correlations, their median over the people and counts. No Qt, standard library and gazewake only.

    variables(table)                                  -> [Column]: the measurements that can be compared (numbers with at least one value), in table order
    default_overview(table)                           -> [name]: those of DEFAULT_OVERVIEW that are among them, in its order
    value_of(row, name, leave_out_warmup=False)       -> the number of one measurement in one row of the table, or None
    minute_of(row)                                    -> the minute of a row (its start, whole seconds since 1970 UTC), or None
    pairs(table, x, y, selection, lag_min=0)          -> {pid: [(minute_s, x value, y value)]}
    average_ranks(values)                             -> [rank]: 1 for the smallest; equal values share the average of their places
    spearman(xs, ys)                                  -> the rank correlation, -1..+1, or None
    pair_summary(table, x, y, selection, lag_min)     -> PairSummary of two measurements
    overview(table, names, selection, lag_min)        -> {(a, b): PairSummary} for every ordered pair of two different names

THE RULES IN SHORT
    who         the participants of the selection that have rows in the table, in the order of the table
    pairing     x of minute m with y of minute m + lag_min of the same participant; both must be there. Never across participants.
    walk only   both minutes must be minutes of the walk (phase "walk")
    warm-up     with leave_out_warmup, a minute whose atmo_warmup is 1 gives no atmo_ value (its other values stay)
    missing     None, and anything that is not a finite number; nothing is filled in
    per person  a rank correlation (Spearman) for each participant with at least MIN_MINUTES pairs and no side that never changes
    summary     the median of the values of those participants. Minutes of different people are never put together into one correlation: differences
                between people would look like a relation.
"""
from __future__ import annotations

import functools
import math
import statistics
from dataclasses import dataclass
from itertools import accumulate, compress
from operator import add, mul

from gazewake import timeutil

from .study_model import StudyTable

__all__ = ["MIN_MINUTES", "MAX_LAG_MIN", "DEFAULT_OVERVIEW", "LEFT_OUT", "Selection", "PairSummary", "variables", "default_overview", "value_of",
           "minute_of", "pairs", "average_ranks", "spearman", "pair_summary", "overview"]

MIN_MINUTES = 10                        # fewer pairs of one person give no correlation
MAX_LAG_MIN = 30                        # the second value at most this many minutes later (or earlier)
# the measurements that are shown first
DEFAULT_OVERVIEW = ("emp_hr_clean", "emp_eda_scl_us", "emp_skin_temp_c", "emp_steps", "gps_speed_ms", "atmo_temp_c", "atmo_rh_pct", "atmo_pm25",
                    "atmo_co2_ppm", "ref_tl_c", "neon_pupil_left_mm", "neon_n_blinks", "neon_n_fixations")
# columns with numbers that are not compared: counters and running totals, positions, the state of a device and counts of how much data there is
LEFT_OUT = frozenset({"walk_min", "gps_lat", "gps_lon", "gps_n_fix", "gps_cum_dist_m", "emp_min_worn", "atmo_lat", "atmo_lon", "atmo_alt_m",
                      "atmo_pos_err_m", "atmo_battery_pct", "atmo_status_flags", "atmo_warmup", "atmo_min_valid", "atmo_motion", "ref_tl_flag",
                      "neon_n_seconds", "neon_n_worn_samples", "neon_n_events"})
_LEFT_OUT_PREFIX = "atmo_f_"            # the single bits of the air sensor's status code
_AIR_PREFIX = "atmo_"
_NO_DIRECTION = 1e-12                   # a correlation closer to 0 than this is 0: it points neither way


@dataclass(frozen=True)
class Selection:
    """Which minutes are looked at."""
    participants: frozenset | None                   # participant numbers; None: everyone (an empty set: nobody)
    walk_only: bool = True
    leave_out_warmup: bool = False


@dataclass(frozen=True)
class PairSummary:
    """Two measurements, summed up over the people. A positive value: higher values of one came with higher values of the other."""
    per_person: dict                                 # pid -> (rank correlation or None, number of pairs), for every participant of the selection
    median: float | None                             # of the participants' correlations; None when nobody has one
    people: int                                      # participants with a correlation
    same_direction: int                              # those of them whose correlation has the sign of the median (a median of 0: those with 0)
    minutes: int                                     # the pairs of those participants together


# ------------------------------------------------------------------------------------------------------------------ the values of the table
def value_of(row: dict, name: str, leave_out_warmup: bool = False):
    """The number (int or float, as the table holds it) of measurement `name` in one row; None when it is missing or no finite number, and for a value of
    the air sensor in a minute of its warm-up when those are left out."""
    if leave_out_warmup and name.startswith(_AIR_PREFIX) and row.get("atmo_warmup") == 1:
        return None
    value = row.get(name)
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    return None


@functools.lru_cache(maxsize=65536)
def _second(text: str) -> int | None:
    try:
        return timeutil.iso_to_ns(text) // 1_000_000_000
    except ValueError:
        return None


def minute_of(row: dict) -> int | None:
    """The start of the minute of a row, in whole seconds since 1970 UTC (from its column time_utc); None when that cannot be read."""
    text = row.get("time_utc")
    second = _second(text) if isinstance(text, str) else None
    return None if second is None else second - second % 60


def variables(table: StudyTable) -> list:
    """The columns of the table that can be compared, in its order: columns of numbers with at least one value anywhere in the table, without those of
    LEFT_OUT and the status bits of the air sensor."""
    return [column for column in table.columns
            if column.kind in ("int", "real") and column.name not in LEFT_OUT and not column.name.startswith(_LEFT_OUT_PREFIX)
            and any(value_of(row, column.name) is not None for row in table.rows)]


def default_overview(table: StudyTable) -> list:
    """The names of DEFAULT_OVERVIEW that variables(table) holds."""
    there = {column.name for column in variables(table)}
    return [name for name in DEFAULT_OVERVIEW if name in there]


# ------------------------------------------------------------------------------------------------------------------ pairing
def _shift_s(lag_min) -> int:
    if isinstance(lag_min, bool) or not isinstance(lag_min, int) or not -MAX_LAG_MIN <= lag_min <= MAX_LAG_MIN:
        raise ValueError(f"the lag must be a whole number of minutes from {-MAX_LAG_MIN} to {MAX_LAG_MIN}")
    return lag_min * 60


def _people(table: StudyTable, selection: Selection) -> dict:
    """pid -> {minute: row} for the participants of the selection, in the order of the table. With walk_only only the walk minutes are held (a participant
    without any stays, with nothing). Of two rows of one minute the first counts."""
    chosen = selection.participants
    people: dict = {}
    for row in table.rows:
        pid = row.get("participant")
        if pid is None or (chosen is not None and pid not in chosen):
            continue
        minutes = people.setdefault(pid, {})
        if selection.walk_only and row.get("phase") != "walk":
            continue
        minute = minute_of(row)
        if minute is not None:
            minutes.setdefault(minute, row)
    return people


def _matched(minutes: dict, shift_s: int) -> list:
    """[(minute, its row, the row shift_s later)] in time order, for the minutes of one participant that have both."""
    return [(minute, minutes[minute], minutes[minute + shift_s]) for minute in sorted(minutes) if minute + shift_s in minutes]


def pairs(table: StudyTable, x: str, y: str, selection: Selection, lag_min: int = 0) -> dict:
    """{pid: [(minute_s, value of x, value of y)]} in time order: x of the minute that starts at minute_s with y of the minute lag_min minutes later (a
    negative lag: earlier), for the minutes where both are there. Every participant of the selection is named, with an empty list when there is no such
    minute. ValueError for a lag that is not a whole number from -30 to 30."""
    shift = _shift_s(lag_min)
    warmup = selection.leave_out_warmup
    out: dict = {}
    for pid, minutes in _people(table, selection).items():
        found = out[pid] = []
        for minute, first, later in _matched(minutes, shift):
            x_value, y_value = value_of(first, x, warmup), value_of(later, y, warmup)
            if x_value is not None and y_value is not None:
                found.append((minute, x_value, y_value))
    return out


# ------------------------------------------------------------------------------------------------------------------ rank correlation
class _Ordered:
    """A list of values (None where one is missing), sorted once, so that any part of it can be ranked without sorting again: an overview asks for the
    ranks of very many parts."""

    def __init__(self, values: list):
        order = sorted((i for i, value in enumerate(values) if value is not None), key=values.__getitem__)
        below, upto = [0] * len(values), [0] * len(values)                   # for each value: how many are smaller, how many are not larger
        start = 0
        for end in range(1, len(order) + 1):
            if end == len(order) or values[order[end]] != values[order[start]]:
                for i in order[start:end]:
                    below[i], upto[i] = start, end
                start = end
        self.order, self.below, self.upto = order, below, upto

    def ranks(self, marked: bytes) -> list:
        """For the values that `marked` marks (a byte for each place of the list, 1 or 0; only places with a value may be marked), in the order of the
        list: twice the rank among the marked ones, less 1. Equal values share the average of their places, and the numbers stay whole."""
        counted = list(accumulate(map(marked.__getitem__, self.order), initial=0))       # marked values among the first so many in order of size
        return list(compress(map(add, map(counted.__getitem__, self.below), map(counted.__getitem__, self.upto)), marked))


def _squares(u: list) -> int:
    return sum(map(mul, u, u))


def _coefficient(u: list, uu: int, v: list, vv: int) -> float | None:
    """The correlation of the ranks, from _Ordered.ranks of both sides and the sums of their squares; None when one side never changes. The numbers of n
    ranks add up to n * n, which gives the sums about the middle below. All of them are whole numbers: nothing is rounded before the last step."""
    middle = len(u) ** 3
    sx, sy = uu - middle, vv - middle
    if not sx or not sy:
        return None
    return max(-1.0, min(1.0, (sum(map(mul, u, v)) - middle) / math.sqrt(sx * sy)))


def _all_ranks(values: list) -> list:
    if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
        raise ValueError("only finite numbers can be ranked")
    return _Ordered(values).ranks(b"\x01" * len(values))


def average_ranks(values) -> list:
    """The rank of every value: 1 for the smallest, equal values share the average of the places they take. ValueError for what is no finite number."""
    return [(u + 1) / 2 for u in _all_ranks(list(values))]


def spearman(xs, ys) -> float | None:
    """Spearman's rank correlation: the correlation (Pearson) of the average ranks of the two sides, -1..+1. None for fewer than MIN_MINUTES pairs or
    when one side never changes. ValueError for sides of different length and for what is no finite number."""
    xs, ys = list(xs), list(ys)
    if len(xs) != len(ys):
        raise ValueError("the two sides must be equally long")
    u, v = _all_ranks(xs), _all_ranks(ys)
    return None if len(xs) < MIN_MINUTES else _coefficient(u, _squares(u), v, _squares(v))


# ------------------------------------------------------------------------------------------------------------------ over the people
class _Side:
    """The values of one side (the minutes of x, or the later minutes of y) of one participant, for several measurements, and the ranks already made."""

    def __init__(self, rows: list, names: list, leave_out_warmup: bool):
        self.length = len(rows)
        self.ordered: dict = {}
        self.there: dict = {}            # a byte for each minute, 1 where there is a value, held as one number: "both there" is then a single "and"
        for name in names:
            values = [value_of(row, name, leave_out_warmup) for row in rows]
            self.ordered[name] = _Ordered(values)
            self.there[name] = int.from_bytes(bytes([value is not None for value in values]), "big")
        self.known: dict = {}

    def ranked(self, name: str, both: int) -> tuple:
        """(ranks, sum of their squares) of `name` in the minutes that `both` marks. Measurements of one device often miss the same minutes: kept."""
        found = self.known.get((name, both))
        if found is None:
            u = self.ordered[name].ranks(both.to_bytes(self.length, "big"))
            found = self.known[name, both] = (u, _squares(u))
        return found


def _sign(value: float) -> int:
    return 0 if abs(value) < _NO_DIRECTION else 1 if value > 0 else -1


def _summary(per_person: dict) -> PairSummary:
    found = [(rho, n) for rho, n in per_person.values() if rho is not None]
    if not found:
        return PairSummary(per_person, None, 0, 0, 0)
    median = statistics.median(rho for rho, _ in found)
    if not _sign(median):
        median = 0.0
    same = sum(_sign(rho) == _sign(median) for rho, _ in found)
    return PairSummary(per_person, median, len(found), same, sum(n for _, n in found))


def _summaries(table: StudyTable, wanted: list, selection: Selection, lag_min: int) -> dict:
    """(a, b) -> PairSummary for the pairs in `wanted`: one person after the other, each value read and ranked as seldom as possible."""
    shift = _shift_s(lag_min)
    warmup = selection.leave_out_warmup
    firsts = list(dict.fromkeys(a for a, _ in wanted))
    seconds = list(dict.fromkeys(b for _, b in wanted))
    per_pair: dict = {pair: {} for pair in wanted}
    for pid, minutes in _people(table, selection).items():
        matched = _matched(minutes, shift)
        if shift:
            x = _Side([first for _, first, _ in matched], firsts, warmup)
            y = _Side([later for _, _, later in matched], seconds, warmup)
        else:                                                                # the same minutes on both sides
            x = y = _Side([first for _, first, _ in matched], list(dict.fromkeys(firsts + seconds)), warmup)
        for a, b in wanted:
            both = x.there[a] & y.there[b]
            n = both.bit_count()
            rho = None if n < MIN_MINUTES else _coefficient(*x.ranked(a, both), *y.ranked(b, both))
            per_pair[a, b][pid] = (rho, n)
    return {pair: _summary(per_person) for pair, per_person in per_pair.items()}


def pair_summary(table: StudyTable, x: str, y: str, selection: Selection, lag_min: int) -> PairSummary:
    """The rank correlation of x with y (lag_min minutes later) for every participant of the selection, and their median. ValueError for a lag that is
    not a whole number from -30 to 30."""
    return _summaries(table, [(x, y)], selection, lag_min)[x, y]


def overview(table: StudyTable, names, selection: Selection, lag_min: int) -> dict:
    """{(a, b): PairSummary} for every ordered pair of two different names, each equal to pair_summary(table, a, b, selection, lag_min): a in a minute
    with b lag_min minutes later. Without a lag (a, b) and (b, a) say the same (they are one object: do not change it); with a lag they differ.
    A name given twice counts once; fewer than two names give {}."""
    names = list(dict.fromkeys(names))
    same_minute = not _shift_s(lag_min)
    wanted = [(a, b) for i, a in enumerate(names) for j, b in enumerate(names) if (i < j if same_minute else i != j)]
    if not wanted:
        return {}
    found = _summaries(table, wanted, selection, lag_min)
    if same_minute:
        found.update({(b, a): summary for (a, b), summary in list(found.items())})
    return found
