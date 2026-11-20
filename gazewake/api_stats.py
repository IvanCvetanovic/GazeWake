"""The routes of the Statistics tab (docs/FEATURES_SPEC.md, Statistics). Importing this module registers them (see routes.py) and tells the page that the "stats"
feature exists. "stats" is a built-in feature, not behind the optional switch (features.FEATURE_MODULES). The maths is gazewake/stats.py (pure), the files are
made by gazewake/tidy.py (pure), the comparison of walks is gazewake/api_stats_compare.py (imported here; read its text for POST api/stats/compare).

    GET  api/rec/<rid>/stats?t0=<ms>&t1=<ms>                            the descriptive numbers of ONE walk for one stretch
    GET  api/rec/<rid>/export/tidy_long.csv | walks_wide.csv | codebook.csv | bundle.zip      this walk as files for R, SPSS and Excel
    GET  api/stats/tidy_long.csv | walks_wide.csv | codebook.csv | bundle.zip                 the same for all walks (at most 40)
    GET  api/stats/variables                                            the measures a comparison may use, the limits and the standing sentences
    GET  api/stats/labels                                               the labels of the saved marks of all walks, with the number of walks that have each
    POST api/stats/compare                                              two groups of walks, or pairs of walks (api_stats_compare.py)

Nothing is written to disk by any of them (the downloads are bytes for the browser). No answer holds a recording id, a path or a UUID. Every refusal is a plain sentence
with a short code: 400 {"error", "code"} (docs/INTERFACES.md section 9), never 403 or 404 for a gate; an unknown recording in the address is the ordinary 404.

GET stats -> {"window": {"t0_ms", "t1_ms", "duration_s", "start_local", "end_local"},                 the stretch cut to the recording, as in the Metrics tab
              "signals": [{"id", "label", "unit", "group", "source", "kind": "step"|"line", "n", "missing", "coverage", "mean", "sd", "median", "q1", "q3", "min", "max",
                           "first", "last", "mean_weighted_by_time": bool}],                           one row per signal track; every number may be null
              "numbers": [{"name", "label", "unit", "group", "value"}],                                the eye and route numbers of the stretch (tidy.FIXED)
              "areas": [{"number", "label", "values": {<the 14 numbers of aoi.AREA_FIELDS>}}],        [] when the recording has no usable areas
              "segments": {"max": 200, "total": n, "shown": k, "left_out": n - k,
                           "rows": [{"segment_id", "label", "kind", "start_video_s", "end_video_s", "duration_s", "flag"}]},   the stretches that the downloads hold
              "notes": [...], "how": {"eye", "route", "signals", "spread"}, "limits": {"max_segments": 200}}
    n, mean, coverage, min, max, first and last are those of the Metrics tab for the same stretch (carried over from metrics.compute, so the app has ONE mean per signal and
    stretch); sd, median and the inclusive quartiles (R type 7 = Excel QUARTILE.INC) are worked out from the same values (tidy.signal_values) and are null if their count
    would not be the count of the Metrics tab. `missing` = steps or samples in the stretch without a number. For a step track the mean is weighted by the time each step
    lies inside the stretch (mean_weighted_by_time), sd/median/quartiles count each step once; the notes say so. t0 and t1 are milliseconds since the recording start;
    left out = the counted walk, else the whole recording (the rule of api_metrics). A stretch whose end is not after its start is a 400 (code "bad_stretch").

Downloads. Query: style=csv|excel_de (default csv; code "bad_style"), without_names=0|1 (default 0; code "bad_option"), and for the all-walks files a=<rid,rid,...>
and b=<rid,...> (optional: only these walks, put in group A or B in the column `group`; unknown id: "unknown_walk", a walk in both: "walk_in_both_groups", more than 40:
"too_many_walks"). Without a and b all walks are used (at most 40: more is a 400 "too_many_walks"). The files are described in gazewake/tidy.py; the names are
gazewake_tidy_long.csv, gazewake_walks_wide.csv, gazewake_codebook.csv, gazewake_statistics_bundle.zip (gazewake_one_walk_* for a single walk). A walk that cannot
be opened or worked out stays in the file as one row with the flag not_computed. At most 1,500,000 rows (400 "too_large"); Excel opens at most 1,048,576 rows and
16,384 columns, and the README of the bundle (tidy.readme_text) says so, and says it loudly when the long file or the wide file is larger. With without_names=1 the
walk labels and clock times are empty, a saved mark is numbered (annotation:1 ...) instead of carrying the id the page made from the moment of typing, and an imported
signals file is named by its position (signals_of), so that no file name reaches the variable names, the codebook or the SPSS syntax. The all-walks files open every
recording one after the other: the page walks through them first (api/rec/<rid>/session) so that the progress is visible.

GET variables -> {"variables": [{"name", "label", "unit", "group", "poolable", "pooling", "definition"}], "signal": {"pattern": "signal:<track id>", "label", "pooling"},
                  "limits": {"max_walks", "max_variables", "max_segments", "max_label_chars"}, "p_values": {"on", "floor_max", "recommended", "ceiling", "label"},
                  "intervals": {"cross_checked", "sentence"}, "sentences": {"unit", "variance", "independence", "many_measures", "pairs", "groups"},
                  "styles": [{"id", "name"}], "files": [{"id", "name", "text"}]}
GET labels    -> {"labels": [{"label", "walks", "stretches"}], "walks_checked": n, "walks_unavailable": n, "walks_left_out": n, "note": null | "<sentence>"}
                 labels are matched after trimming, collapsing spaces and ignoring capitals (no fuzzy matching); the spelling shown is the first one found.
"""
from __future__ import annotations

import re

from . import api_stats_compare as cmp
from . import metrics, routes, stats, tidy
from .api_stats_compare import refuse, report
from .neon import NeonError
from .routes import HttpError, Request, Response, route

routes.feature("stats")

RID = r"(?P<rid>[0-9a-f]{16})"
LIMIT_MS = 1e10                                    # about 115 days: more than any recording (the annotation store and api_metrics use the same bound)
MAX_ROWS = 1_500_000
MAX_AOI_WORK_FACTOR_NOTE = "The area-of-interest numbers of some stretches were left out because they would have taken too long to work out."
STEP_MEAN_NOTE = ("For a signal with one value per step the mean is weighted by how much of each step lies inside the stretch (as in the Metrics tab), "
                  "so it can differ a little from the plain mean of the values behind the spread.")
SPREAD_NOTE = ("Spread, median and quartiles count each step or sample once. The quartiles are the inclusive ones (R type 7, Excel QUARTILE.INC); "
               "other programs may use another rule with few values.")
NO_INTERVAL_NOTE = "No interval is given for a mean in a stretch: neighbouring samples and minutes of one walk are not independent of each other."
FILE_NAMES = {"tidy_long": "gazewake_tidy_long.csv", "walks_wide": "gazewake_walks_wide.csv", "codebook": "gazewake_codebook.csv", "bundle": "gazewake_statistics_bundle.zip"}
FLAG_OF = {metrics.SEGMENT_POINT_NOTE: "point_mark_5s", metrics.SEGMENT_CLIPPED_NOTE: "window_cut", metrics.SEGMENT_OUTSIDE_NOTE: "outside_recording",
           metrics.SEGMENT_NO_WALK_NOTE: "no_walk", metrics.WALK_OUTSIDE_NOTE: "walk_outside_whole_recording", metrics.WALK_POINT_NOTE: "walk_outside_whole_recording",
           metrics.WALK_CLIPPED_NOTE: "window_cut"}
FILE_TEXT = {"tidy_long": "One row per walk, stretch and variable. The best file for R and for plots.",
             "walks_wide": "One row per walk and stretch, one column per variable. Easier for Excel and SPSS. No area-of-interest numbers.",
             "codebook": "What every column and variable is, its unit, how it is worked out and when it is empty.",
             "bundle": "All of the above in one zip, with a README, a script for R and syntax for SPSS (both NOT TESTED)."}


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def _seconds(ms):
    return None if ms is None else round(ms / 1000.0, 3)


def _flags(seg: metrics.SegmentWindow, extra: str = "") -> str:
    words = [flag for sentence, flag in FLAG_OF.items() if sentence in (seg.window_note or "")]
    return " ".join(dict.fromkeys(words + ([extra] if extra else [])))


def _query_number(req: Request, key: str, default: float) -> float:
    try:
        return req.num(key, default, -LIMIT_MS, LIMIT_MS)
    except HttpError as e:                                   # the sentence of req.num, with a code
        raise refuse("bad_value", e.message or "The value must be a number.") from None


def _stretch(req: Request, session) -> tuple[float, float, str | None]:
    """(start, end, the sentence about the walk or None): a missing t0 / t1 is the matching end of the default stretch (metrics.default_window: the counted walk, else
    the whole recording); the sentence (metrics.walk_note) is given only when such a default was used, and only if the walk is not counted as a whole. Written out
    again on purpose, as in api_aoi.py: the files do not depend on each other."""
    first, last = metrics.default_window(session)
    defaulted = req.query.get("t0") in (None, "") or req.query.get("t1") in (None, "")
    t0, t1 = _query_number(req, "t0", first), _query_number(req, "t1", last)
    if not t1 > t0:
        raise refuse("bad_stretch", "The end of the stretch must come after its start.")
    return t0, t1, metrics.walk_note(session) if defaulted else None


def _style(req: Request) -> str:
    style = req.query.get("style") or tidy.DEFAULT_STYLE
    if style not in tidy.STYLES:
        raise refuse("bad_style", "The style must be csv (comma and decimal point) or excel_de (semicolon and decimal comma).")
    return style


def _without_names(req: Request) -> bool:
    raw = req.query.get("without_names")
    if raw in (None, "", "0"):
        return False
    if raw == "1":
        return True
    raise refuse("bad_option", "The option 'without_names' must be 0 or 1.")


# ---------------------------------------------------------------------------------------------------------------------------------
# the areas of interest (Phase 1), if that feature is there
# ---------------------------------------------------------------------------------------------------------------------------------
class AoiSource:
    """The area-of-interest numbers of one walk for any number of stretches, through the same cached functions as the Areas tab (api_aoi.py). Silent when the feature
    is not loaded or the recording has no areas; a walk whose areas cannot be used (drawn on a picture of another size, or not valid) or whose stretch needs too much
    work gets empty numbers and the flag areas_left_out. Never raises."""

    def __init__(self, req: Request, session):
        self.req, self.session, self.saved, self.broken = req, session, None, False
        self.api = self.engine = None
        self.spent = 0
        try:
            from . import aoi, api_aoi
        except Exception:                                    # noqa: BLE001 - the feature is not there: no area numbers, and no complaint
            return
        self.api, self.engine = api_aoi, aoi
        try:
            saved = api_aoi._saved(req, session)
            self.saved = saved if saved.areas else None
        except HttpError as e:                               # areas drawn on another picture size, or not valid (400): say so in the flag; no picture to read (500): no areas
            self.broken = e.status == 400
        except Exception as e:                               # noqa: BLE001
            report("the areas of a recording could not be read for the statistics", e)
            self.broken = True

    @property
    def has_areas(self) -> bool:
        return self.saved is not None

    def _empty(self) -> tuple:
        return tuple(tidy.AreaRow(n, self.engine.display_name(a.label), {f: None for f in tidy.AOI_FIELDS}) for n, a in enumerate(self.saved.areas, 1))

    def rows(self, window, has_stretch: bool = True) -> tuple[tuple, str]:
        """(AreaRow ..., flag word or "") for the stretch `window` = (t0, t1) as asked for (not cut)."""
        if self.broken:
            return (), "areas_left_out"
        if self.saved is None:
            return (), ""
        if not has_stretch:
            return self._empty(), ""
        try:
            index = self.api._index(self.session)
            work = self.engine.work_estimate(index, self.saved.areas, *window)
            if work > self.engine.MAX_PRESENCE_SAMPLES or self.spent + work > self.api.CSV_WORK_FACTOR * self.engine.MAX_PRESENCE_SAMPLES:
                return self._empty(), "areas_left_out"
            self.spent += work
            result = self.api._numbers(self.session, self.saved, *window)
            return tuple(tidy.AreaRow(n, self.engine.display_name(a.label), {f: r.get(f) for f in tidy.AOI_FIELDS})
                         for n, (a, r) in enumerate(zip(self.saved.areas, result["areas"]), 1)), ""
        except HttpError:
            return self._empty(), "areas_left_out"
        except Exception as e:                               # noqa: BLE001
            report("the area numbers of a stretch could not be worked out for the statistics", e)
            return self._empty(), "areas_left_out"


# ---------------------------------------------------------------------------------------------------------------------------------
# one walk as tidy data
# ---------------------------------------------------------------------------------------------------------------------------------
def _signal_of(track) -> tidy.Signal:
    return tidy.Signal(track.id, tidy.safe_base(track.id), track.label, track.unit, track.group, track.source, track.align, track.kind)


def signals_of(tracks, without_names: bool = False) -> tuple:
    """The tidy.Signal of each track, in the order of `tracks`. The name of an imported signals file is in the id, the group and the source of its tracks, and it
    can be a person's name. A file made 'without names and clock times' therefore names such a track by the POSITION of its file among the imported files of the walk
    (id imported_<n>_<column>, group and source "Imported file <n>"): no stem reaches the variable names, the codebook or the SPSS syntax. (The column titles of the
    file stay, as labels; the README says so.)"""
    if not without_names:
        return tuple(_signal_of(t) for t in tracks)
    from .session import IMPORTED
    files: dict[str, int] = {}
    taken: set[str] = set()
    out = []
    for t in tracks:
        if not str(t.source).startswith(IMPORTED):
            out.append(_signal_of(t))
            continue
        n = files.setdefault(t.group, len(files) + 1)
        column = re.sub(r"[^a-z0-9]+", "_", str(t.label).lower()).strip("_") or "column"
        sid, k = f"imported_{n}_{column}", 2
        while sid in taken:
            sid, k = f"imported_{n}_{column}_{k}", k + 1
        taken.add(sid)
        out.append(tidy.Signal(sid, tidy.safe_base(sid), t.label, t.unit, f"Imported file {n}", f"imported file {n}", t.align, t.kind))
    return tuple(out)


def _segment(session, seg: metrics.SegmentWindow, tracks, signals, aoi: AoiSource) -> tidy.Segment:
    """One row of the tidy tables: the numbers of metrics.compute for the stretch (the same call as segments.csv), the descriptive numbers of the signals, the areas."""
    flag = _flags(seg)
    if seg.cut is None:                                      # no stretch to count (no walk, or an empty recording): the row says so
        areas, extra = aoi.rows(seg.window, has_stretch=False)
        return tidy.Segment(seg.segment_id, seg.label, seg.kind, None, None, "", None, " ".join(w for w in (flag, extra) if w), {}, areas)
    try:
        m = metrics.compute(session, *seg.window)
        w = m["window"]
        values = tidy.metric_cells(m)
        by_id = {s["id"]: s for s in m["signals"]}
        for track, sig in zip(tracks, signals):
            values.update(tidy.signal_cells(tidy.signal_row(track, w, by_id.get(track.id)), sig))
    except Exception as e:                                   # noqa: BLE001 - this stretch has empty numbers and says so; the others are not affected
        report("a stretch could not be worked out for the tidy files", e)
        return tidy.Segment(seg.segment_id, seg.label, seg.kind, None, None, "", None, " ".join(x for x in (flag, "not_computed") if x), {}, ())
    areas, extra = aoi.rows(seg.window)
    return tidy.Segment(seg.segment_id, seg.label, seg.kind, _seconds(w["t0_ms"]), _seconds(w["t1_ms"]), w["start_local"] or "", round(w["duration_s"], 6),
                        " ".join(x for x in (flag, extra) if x), values, areas)


def collect_walk(req: Request, entry, session, number: int, group: str = "", without_names: bool = False) -> tidy.Walk:
    """The tidy data of one opened walk: at most tidy.MAX_SEGMENTS stretches (the recording and the walk first), the signals, the areas. `without_names`: the
    imported signal files are named by position (signals_of)."""
    sub = cmp.for_request(req, entry.rid)
    problems: list[str] = []
    key, items = "", []
    try:
        store = sub.store()
        key, items = store.key, store.items()
    except HttpError as e:                                   # no identifier to name the notes file after: the walk has no key and no marks
        problems.append(e.message or "The notes of this recording could not be read.")
    tracks = metrics.signal_tracks(session)
    signals = signals_of(tracks, without_names)
    try:
        segs = metrics.segment_windows(session, items)
    except ValueError:
        problems.append("A saved mark has no usable start time, so the marks of this recording are left out.")
        segs = metrics.segment_windows(session, [])
    kept = segs[:tidy.MAX_SEGMENTS]
    aoi = AoiSource(sub, session)
    rows = [_segment(session, seg, tracks, signals, aoi) for seg in kept]
    left_out = len(segs) - len(kept)
    if rows and rows[0].kind == "recording":
        rows[0] = rows[0]._replace(values={**rows[0].values, tidy.LEFT_OUT.name: left_out})
    return tidy.Walk(number, key, entry.label, group, signals, tuple(rows), left_out, tuple(problems))


def placeholder_walk(entry, number: int, group: str, reason: str) -> tidy.Walk:
    """A walk that could not be opened: one row that says so, so that the file shows it was asked for."""
    row = tidy.Segment("recording", "Whole recording", "recording", None, None, "", None, "not_computed", {}, ())
    return tidy.Walk(number, "", entry.label, group, (), (row,), 0, (reason,))


def _rid_list(req: Request, name: str, entries) -> list[str]:
    raw = req.query.get(name) or ""
    out = [part.strip() for part in raw.split(",") if part.strip()]
    for rid in out:
        if rid not in entries:
            raise refuse("unknown_walk", "One of the walks is not in the list of recordings. Please reload the page and choose the walks again.")
    if len(set(out)) != len(out):
        raise refuse("repeated_walk", "A walk can be in a group only once.")
    return out


def _chosen(req: Request) -> list[tuple]:
    """[(entry, number, group)] in library order for an all-walks download."""
    entries = req.registry.entries
    numbers = {e.rid: i for i, e in enumerate(req.entries, 1)}
    a, b = _rid_list(req, "a", entries), _rid_list(req, "b", entries)
    if set(a) & set(b):
        raise refuse("walk_in_both_groups", "A walk cannot be in both groups.")
    if a or b:
        groups = {**{r: tidy.GROUP_NAMES["a"] for r in a}, **{r: tidy.GROUP_NAMES["b"] for r in b}}
        chosen = [(e, numbers[e.rid], groups[e.rid]) for e in req.entries if e.rid in groups]
    else:
        chosen = [(e, numbers[e.rid], "") for e in req.entries]
    if len(chosen) > stats.MAX_WALKS:
        raise refuse("too_many_walks", f"GazeWake exports at most {stats.MAX_WALKS} walks at a time. Choose the walks you want in the Statistics tab.")
    if not chosen:
        raise refuse("no_walks", "There are no recordings to export.")
    return chosen


def _all_walks(req: Request, without_names: bool = False) -> list[tidy.Walk]:
    walks = []
    for entry, number, group in _chosen(req):
        session, reason = cmp.open_one(req, entry)
        walks.append(placeholder_walk(entry, number, group, reason) if session is None else collect_walk(req, entry, session, number, group, without_names))
    rows = sum(len(w.segments) * len(tidy.walk_variable_names(w)) + sum(len(s.areas) for s in w.segments) * len(tidy.AOI_FIELDS) for w in walks)
    if rows > MAX_ROWS:
        raise refuse("too_large", "The file would be too large. Choose fewer walks in the Statistics tab.")
    return walks


def _answer(kind: str, walks, style: str, without_names: bool, *, one: bool = False, walks_left_out: int = 0) -> Response:
    prefix = FILE_NAMES[kind].replace("gazewake_", "gazewake_one_walk_") if one else FILE_NAMES[kind]
    if kind == "bundle":
        data = tidy.build_bundle(walks, style, without_names=without_names, walks_left_out=walks_left_out)
        return Response(200, data, "application/zip", {"Content-Disposition": f'attachment; filename="{prefix}"'})
    variables = tidy.variables_for(walks)
    if kind == "tidy_long":
        data = tidy.long_csv(walks, variables, style, without_names=without_names)
    elif kind == "walks_wide":
        data = tidy.wide_csv(walks, variables, style, without_names=without_names)
    else:
        data = tidy.codebook_csv(variables, style)
    return Response.csv(data, prefix)


# ---------------------------------------------------------------------------------------------------------------------------------
# GET stats
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/rec/" + RID + r"/stats")
def stats_route(req: Request) -> Response:
    session = req.session()
    t0, t1, walk_note = _stretch(req, session)
    try:
        m = metrics.compute(session, t0, t1)
    except ValueError as e:                                  # a start or an end that is not a number: the message is a plain sentence
        raise refuse("bad_stretch", str(e)) from None
    except NeonError as e:
        raise HttpError(500, str(e)) from None
    by_id = {s["id"]: s for s in m["signals"]}
    tracks = metrics.signal_tracks(session)
    signals = [tidy.signal_row(t, m["window"], by_id.get(t.id)) for t in tracks]
    cells = tidy.metric_cells(m)
    numbers = [{"name": n, "label": label, "unit": unit, "group": group, "value": cells[n]} for n, label, unit, group, *_ in tidy.FIXED]
    notes = ([walk_note] if walk_note and walk_note not in m["notes"] else []) + list(m["notes"])
    if any(s["n"] and s["mean_weighted_by_time"] for s in signals):
        notes.append(STEP_MEAN_NOTE)
    notes += [SPREAD_NOTE, NO_INTERVAL_NOTE]
    items, problem = [], None
    try:
        items = req.store().items()
    except HttpError as e:
        problem = e.message
    try:
        segs = metrics.segment_windows(session, items)
    except ValueError:
        segs = metrics.segment_windows(session, [])
        notes.append("A saved mark has no usable start time, so the marks of this recording are not listed.")
    shown = segs[:tidy.MAX_SEGMENTS]
    rows = []
    for seg in shown:
        start, end = (_seconds(seg.cut[0]), _seconds(seg.cut[1])) if seg.cut is not None else (None, None)
        rows.append({"segment_id": seg.segment_id, "label": seg.label, "kind": seg.kind, "start_video_s": start, "end_video_s": end,
                     "duration_s": None if start is None else round((seg.cut[1] - seg.cut[0]) / 1000.0, 6), "flag": _flags(seg)})
    if problem:
        notes.append(problem)
    areas = []
    aoi = AoiSource(req, session)
    if aoi.has_areas:
        rows_, flag = aoi.rows((t0, t1))
        areas = [{"number": a.number, "label": a.label, "values": a.values} for a in rows_]
        if flag:
            notes.append(MAX_AOI_WORK_FACTOR_NOTE)
    elif aoi.broken:
        notes.append("The saved areas cannot be used for this recording (they were drawn on a picture of another size, or are not valid), so no area numbers are given.")
    return Response.json({
        "window": m["window"], "signals": signals, "numbers": numbers, "areas": areas,
        "segments": {"max": tidy.MAX_SEGMENTS, "total": len(segs), "shown": len(shown), "left_out": len(segs) - len(shown), "rows": rows},
        "notes": list(dict.fromkeys(notes)),
        "how": {"eye": metrics.HOW_COMPUTED["eye"], "route": metrics.HOW_COMPUTED["route"], "signals": metrics.HOW_COMPUTED["signals"], "spread": SPREAD_NOTE},
        "limits": {"max_segments": tidy.MAX_SEGMENTS},
    })


# ---------------------------------------------------------------------------------------------------------------------------------
# the downloads
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/rec/" + RID + r"/export/(?P<what>tidy_long\.csv|walks_wide\.csv|codebook\.csv|bundle\.zip)")
def one_walk_file(req: Request) -> Response:
    style, without_names = _style(req), _without_names(req)
    session = req.session()
    rid = req.params["rid"]
    number = next(i for i, e in enumerate(req.entries, 1) if e.rid == rid)
    walk = collect_walk(req, req.registry.entries[rid], session, number, "", without_names)
    return _answer(req.params["what"].rsplit(".", 1)[0], [walk], style, without_names, one=True)


@route("GET", r"api/stats/(?P<what>tidy_long\.csv|walks_wide\.csv|codebook\.csv|bundle\.zip)")
def all_walks_file(req: Request) -> Response:
    style, without_names = _style(req), _without_names(req)
    walks = _all_walks(req, without_names)
    return _answer(req.params["what"].rsplit(".", 1)[0], walks, style, without_names)


# ---------------------------------------------------------------------------------------------------------------------------------
# the picker
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/stats/variables")
def variables_route(req: Request) -> Response:
    try:
        limit = stats.effective_p_floor_max()
        p_values = {"on": limit > 0, "floor_max": float(limit)}
    except stats.StatsError:
        p_values = {"on": False, "floor_max": None}
    p_values.update(recommended=stats.P_FLOOR_RECOMMENDED, ceiling=stats.P_FLOOR_CEILING, label=stats.P_LABEL)
    return Response.json({
        "variables": tidy.compare_variables(),
        "signal": {"pattern": cmp.SIGNAL_PREFIX + "<track id>", "label": "Mean of a signal track (for example heart rate) during the walk",
                   "pooling": tidy.POOLING_TEXT["coverage_weighted_mean"]},
        "limits": {"max_walks": stats.MAX_WALKS, "max_variables": cmp.MAX_VARIABLES, "max_segments": tidy.MAX_SEGMENTS, "max_label_chars": cmp.MAX_LABEL_CHARS},
        "p_values": p_values,
        "intervals": {"cross_checked": bool(stats.INTERVALS_CROSS_CHECKED), "sentence": None if stats.INTERVALS_CROSS_CHECKED else stats.INTERVALS_STATUS_SENTENCE},
        "sentences": {"unit": stats.UNIT_SENTENCE, "variance": stats.VARIANCE_SENTENCE, "independence": stats.INDEPENDENCE_SENTENCE,
                      "many_measures": stats.MANY_MEASURES_SENTENCE, "pairs": stats.PAIRS_MEANING_SENTENCE, "groups": stats.GROUPS_MEANING_SENTENCE},
        "styles": [{"id": s, "name": tidy.STYLE_INFO[s]["name"]} for s in tidy.STYLES],
        "files": [{"id": k, "name": FILE_NAMES[k], "text": FILE_TEXT[k]} for k in FILE_NAMES],
    })


@route("GET", r"api/stats/labels")
def labels_route(req: Request) -> Response:
    found: dict[str, dict] = {}
    checked = unavailable = 0
    entries = req.entries
    for entry in entries[:stats.MAX_WALKS]:
        session, _reason = cmp.open_one(req, entry)
        if session is None:
            unavailable += 1
            continue
        try:
            items = cmp.for_request(req, entry.rid).store().items()
            segs = metrics.segment_windows(session, items)
        except (HttpError, ValueError):
            unavailable += 1
            continue
        checked += 1
        seen = set()
        for seg in segs:
            if seg.kind != "annotation":
                continue
            key = cmp.norm_label(seg.label)
            row = found.setdefault(key, {"label": seg.label, "walks": 0, "stretches": 0})
            row["stretches"] += 1
            if key not in seen:
                seen.add(key)
                row["walks"] += 1
    left_out = max(0, len(entries) - stats.MAX_WALKS)
    note = f"GazeWake looks at the first {stats.MAX_WALKS} recordings only; {left_out} more were not looked at." if left_out else None
    labels = sorted(found.values(), key=lambda r: (-r["walks"], cmp.norm_label(r["label"])))
    return Response.json({"labels": labels, "walks_checked": checked, "walks_unavailable": unavailable, "walks_left_out": left_out, "note": note})
