"""The comparison of walks (docs/FEATURES_SPEC.md, Statistics tab, part B): POST api/stats/compare. Imported by gazewake/api_stats.py, which is the one module
that features.py loads; this module registers its route when it is imported and shares its small helpers with api_stats.py. The maths is gazewake/stats.py.

    POST api/stats/compare   {"design": "groups", "groups": [[rid, ...], [rid, ...]], "variables": [...], "stretch": null, "style": "csv"}
                             {"design": "paired", "pairs": [[rid_a, rid_b], ...],     "variables": [...], "stretch": {"label": "park"}}

THE UNIT IS THE WALK. Every walk gives ONE number per variable and the walks are compared with each other; minutes or gaze samples of different walks are never
pooled. The walks are named by the ids that api/library gives (`rid`). `groups` are two lists (A first, then B); `pairs` are lists of two ids (walk A of the pair
first, then walk B). Between 1 and 40 walks in all, every walk once, no walk in both groups. `variables` (1 to 12, each once): a name of api/stats/variables, or
"signal:<track id>" for the mean of a signal track of the walks (a coverage-weighted mean). `stretch`: null (default) = a walk is its counted walk (the stretch the
Metrics tab shows when none is chosen: metrics.default_window); {"label": "<text>"} = a walk is made of its saved marks with exactly that label (compared after
trimming, collapsing spaces and ignoring capitals; no fuzzy matching). In both cases a walk's value follows the FIXED pooling rules of stats.pool (rate = total count /
total minutes, durations and means weighted by their number of events, signal means weighted by the minutes with data, counts and distances added up), so that the value of
a walk never depends on how the walk is cut. A variable that cannot be built from stretches by such a rule (median, spread, smallest/largest/first/last, gaze position,
pupil size: tidy.compare_variables() says `poolable: false`) is REFUSED, with a plain sentence, whatever the stretch (status "refused", a warning "not_poolable"); its numbers
are in the exported files. `style` (optional, csv or
excel_de): also return the table of results as a CSV text.

The answer (200), every number finite or null:

  {"design": "groups"|"paired", "unit": "walk",
   "stretch": {"kind": "walk"} | {"kind": "label", "label": "<text>"},
   "walks": [{"slot": "a"|"b", "pair": null | 1.., "label": "<the walk's name as the page shows it>", "participant": "P03" | null,
              "stretches": <number of stretches the value was built from>, "notes": ["<plain sentence>", ...]}]       in the order of the request
   "variables": [{"variable": "<as asked>", "label", "unit", "poolable": bool, "status": "ok"|"refused"|"failed", "message": null | "<plain sentence>",
                  "values": [number|null, ...]            one per walk, in the order of "walks" (null = the walk has no value)
                  "comparison": null | <stats.compare_groups / compare_pairs result, see gazewake/stats.py: a, b, difference {label, value, se, t, df, conf, ci},
                                        effect {kind, d, j, g, d_ci, g_ci}, tier, floor, floor_text, p, p_text, p_adjusted, p_adjusted_text, p_label, splits, flags, notes}}],
   "holm": {"method": "Holm", "family_size": n, "adjusted": bool},          the measures that were compared (status ok); adjusted when more than one
   "p_values": {"on": bool, "floor_max": number, "recommended": 0.01, "ceiling": 0.05, "label": "p (exploratory)"},
   "intervals": {"cross_checked": bool, "sentence": null | "<sentence>"},
   "notes": [<unit sentence>, <many-measures sentence when more than one measure>, <independence sentence when a participant repeats>,
             <when a signal measure was compared: the sentences of the Metrics tab that apply to it (its clock is known only to about a minute; a stretch shorter than one
              step of the signal), taken from the metrics answers of the walks, and the sentence that a sensor value says nothing about how the person was doing>],
   "warnings": [{"code": "repeated_participant"|"participant_in_both_groups"|"participant_unknown"|"same_recording"|"walk_failed"|"not_poolable"|"no_stretch"|"overlap",
                 "text": "<plain sentence>"}]          (one person = one participant NUMBER: the folders P3, P03 and p003 are one participant; person_key),
   "limits": {"max_walks": 40, "max_variables": 12, "max_stretches": 200, "max_label_chars": 200},
   "csv": "<text>"                                                         only when "style" was given}

A p-value appears only when the tier says so (stats.py: P_FLOOR_MAX = 0 switches p-values off); show floor_text, p_text and p_adjusted_text, which stats.format_p wrote,
so that a p is never shown below its floor. One walk that cannot be opened or worked out has null values and a sentence in its "notes" and in "warnings"; the rest is
computed. A failure while computing one variable is isolated to it: status "failed" and a plain sentence, no trace and no path.

Refusals: 400 {"error": "<plain sentence>", "code": "<word>"} (docs/INTERFACES.md section 9), never 403 or 404: bad_request, bad_design, bad_groups, bad_pairs,
bad_walk, unknown_walk, repeated_walk, walk_in_both_groups, empty_group, no_pairs, too_many_walks, bad_variables, too_many_variables, unknown_variable, bad_stretch,
bad_style, body_too_large. The body is read FIRST (req.json(): Origin, content type and the 1 MB limit; the server's 413 for a body over 1 MB becomes a 400 with code body_too_large). Nothing is written to disk. The answer
never holds a recording id, a path or a UUID: walks are named by their position and by the label the page shows.
"""
from __future__ import annotations

import os
import re
import sys
import traceback

from . import library, metrics, routes, stats, tidy
from .routes import HttpError, Request, Response, route

RID_RE = re.compile(r"[0-9a-f]{16}")
MAX_VARIABLES = 12
MAX_LABEL_CHARS = 200                  # an annotation label is at most this long (annotations.LIMITS)
MAX_VARIABLE_CHARS = 160               # "signal:" + a track id (an imported signal's id is "sig_" + a file stem of at most 40 + "_" + a column name of at most 60 = 105 characters)
SIGNAL_PREFIX = "signal:"
# The standing sentences of the Metrics tab about signal values (metrics._signals). A comparison of a signal measure repeats them, taken from the answers of
# metrics.compute for the very stretches that were used (the text is not typed again here); tests/test_stats_routes.py pins these beginnings against metrics.
ALIGN_NOTE_START = "Wristband, air sensor and weather values line up with the video"
SHORT_STEP_NOTE_START = "One value per "
SENSOR_SENTENCE = tidy.NOT_CLAIM[1]          # "A sensor value ... says nothing about how the person was doing: a rising level may come from sweating to cool down ..."
FAILED_WALK = "GazeWake could not work out the numbers of this walk. The other walks are not affected."
NOT_OPENED = "GazeWake could not open this recording."
FAILED_VARIABLE = "GazeWake could not compare this measure. The other measures are not affected."
RESULT_COLUMNS = ["variable", "label", "unit", "design", "status", "tier", "n_a", "n_b", "mean_a", "mean_b", "difference_a_minus_b", "ci_low", "ci_high", "effect_kind",
                  "effect_size", "effect_ci_low", "effect_ci_high", "floor", "p", "p_adjusted", "message"]
RESULT_NUMBERS = frozenset({"n_a", "n_b", "mean_a", "mean_b", "difference_a_minus_b", "ci_low", "ci_high", "effect_size", "effect_ci_low", "effect_ci_high", "floor", "p", "p_adjusted"})
WHY_NOT = {"median": "the median of several stretches is not the median of all their values", "sd": "the spread of several stretches cannot be worked out from the spread of each",
           "quartile": "quartiles of several stretches cannot be worked out from those of each", "min": "the smallest of several stretches is not given by the stretches' own numbers alone",
           "max": "the largest of several stretches is not given by the stretches' own numbers alone", "first": "a first value belongs to one stretch only",
           "last": "a last value belongs to one stretch only", "position": "a mean position cannot be weighted without the number of samples behind it",
           "pupil": "the pupil mean cannot be weighted without the number of steps behind it"}


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers shared with api_stats.py
# ---------------------------------------------------------------------------------------------------------------------------------
def refuse(code: str, text: str, status: int = 400) -> HttpError:
    """The one way to refuse (docs/INTERFACES.md section 9): a plain sentence and a short code."""
    return HttpError(status, text, fields={"code": code})


def report(what: str, e: Exception) -> None:
    """One line on the console with the KIND of the problem only (its text could hold a path); the whole story with GAZEWAKE_DEBUG=1."""
    print(f"GazeWake: {what} ({type(e).__name__}). Set GAZEWAKE_DEBUG=1 and try again to see the details.", file=sys.stderr, flush=True)
    if os.environ.get("GAZEWAKE_DEBUG"):
        traceback.print_exception(e)


def open_one(req: Request, entry):
    """(session, "") or (None, plain reason). Never raises: one recording that will not open must not stop the answer."""
    from .server import RecordingUnavailable                 # imported late: server.py imports the feature modules while it loads
    try:
        return req.registry.session(entry.rid), ""
    except RecordingUnavailable as e:
        return None, str(e) or NOT_OPENED
    except Exception as e:                                   # noqa: BLE001
        report("a recording could not be opened for the statistics", e)
        return None, NOT_OPENED


def participant_code(entry) -> str | None:
    """The participant folder of a recording in the study layout (<YYMMDD>/<P01>/eyetracker/), else None (GazeWake then cannot know)."""
    try:
        found = library.study_parts(entry.zip_path)
    except (OSError, ValueError, TypeError):
        return None
    return found[0] if found else None


def person_key(code: str) -> str:
    """The key that makes two folder names one person: P3, P03 and p003 are participant 3 (the rule of library._sort_key, which sorts by the number)."""
    return f"p{int(code[1:])}" if library.PARTICIPANT_FOLDER.fullmatch(code) else code.casefold()


def norm_label(text) -> str:
    """The label as compared: trimmed, white space collapsed, capitals ignored. Nothing fuzzy."""
    return " ".join(str(text).split()).casefold()


def for_request(req: Request, rid: str) -> Request:
    """A Request for the same HTTP call with the route parameter `rid` (the helpers of api_aoi.py and req.store() read it from there)."""
    return Request(req._h, req.method, req.rest, {"rid": rid}, req.query)


# ---------------------------------------------------------------------------------------------------------------------------------
# reading the body
# ---------------------------------------------------------------------------------------------------------------------------------
class Plan:
    """What a valid request asks for: `slots` = [(slot, pair number or None, rid)] in the order of the request."""

    def __init__(self, design, slots, variables, label, style):
        self.design, self.slots, self.variables, self.label, self.style = design, slots, variables, label, style


def _ids(raw, where: str, entries) -> list[str]:
    if not isinstance(raw, list):
        raise refuse("bad_walk", f"{where} must be a list of walks.")
    if len(raw) > stats.MAX_WALKS:
        raise refuse("too_many_walks", f"GazeWake compares at most {stats.MAX_WALKS} walks at a time.")
    out = []
    for item in raw:
        if not isinstance(item, str):
            raise refuse("bad_walk", "Every walk must be given by its id, as text.")
        if not RID_RE.fullmatch(item) or item not in entries:
            raise refuse("unknown_walk", "One of the walks is not in the list of recordings. Please reload the page and choose the walks again.")
        out.append(item)
    return out


def _variables(raw) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise refuse("bad_variables", "Choose at least one measure to compare.")
    if len(raw) > MAX_VARIABLES:
        raise refuse("too_many_variables", f"Compare at most {MAX_VARIABLES} measures at a time: the more measures are compared, the more likely it is that one differs by chance.")
    out = []
    for v in raw:
        if not isinstance(v, str) or not v or len(v) > MAX_VARIABLE_CHARS:
            raise refuse("bad_variables", "Every measure must be given by its name, as text.")
        if v in out:
            raise refuse("bad_variables", "A measure can be chosen only once.")
        if not (v in tidy.FIXED_NAMES or (v.startswith(SIGNAL_PREFIX) and len(v) > len(SIGNAL_PREFIX))):
            raise refuse("unknown_variable", "GazeWake does not know one of the measures. Please reload the page and choose the measures again.")
        out.append(v)
    return out


def parse(body, entries) -> Plan:
    """Check a request body completely, without opening a recording. Raises HttpError 400 {error, code}. `entries` is the dict rid -> entry of the library."""
    if not isinstance(body, dict):
        raise refuse("bad_request", "The request must be a JSON object with a design, the walks and the measures.")
    design = body.get("design")
    if design not in ("groups", "paired"):
        raise refuse("bad_design", "The design must be 'groups' or 'paired'.")
    slots: list[tuple[str, int | None, str]] = []
    if design == "groups":
        groups = body.get("groups")
        if not isinstance(groups, list) or len(groups) != 2:
            raise refuse("bad_groups", "Two groups of walks are needed: a list with the walks of group A and the walks of group B.")
        a, b = _ids(groups[0], "Group A", entries), _ids(groups[1], "Group B", entries)
        if len(a) + len(b) > stats.MAX_WALKS:
            raise refuse("too_many_walks", f"GazeWake compares at most {stats.MAX_WALKS} walks at a time.")
        if not a or not b:
            raise refuse("empty_group", "Each group needs at least one walk.")
        if len(set(a)) != len(a) or len(set(b)) != len(b):
            raise refuse("repeated_walk", "A walk can be in a group only once.")
        if set(a) & set(b):
            raise refuse("walk_in_both_groups", "A walk cannot be in both groups.")
        slots = [("a", None, r) for r in a] + [("b", None, r) for r in b]
    else:
        pairs = body.get("pairs")
        if not isinstance(pairs, list):
            raise refuse("bad_pairs", "The pairs must be a list; each pair holds two walks.")
        if len(pairs) > stats.MAX_WALKS:
            raise refuse("too_many_walks", f"GazeWake compares at most {stats.MAX_WALKS} walks at a time.")
        if not pairs:
            raise refuse("no_pairs", "Choose at least one pair of walks.")
        flat = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 2:
                raise refuse("bad_pairs", "Each pair must hold exactly two walks: the first and the second.")
            flat.append(_ids(pair, "A pair", entries))
        if 2 * len(flat) > stats.MAX_WALKS:
            raise refuse("too_many_walks", f"GazeWake compares at most {stats.MAX_WALKS} walks at a time.")
        every = [r for pair in flat for r in pair]
        if len(set(every)) != len(every):
            raise refuse("repeated_walk", "A walk can be in one pair only once.")
        slots = [(s, i + 1, r) for i, pair in enumerate(flat) for s, r in zip("ab", pair)]
    variables = _variables(body.get("variables"))
    stretch = body.get("stretch")
    label = None
    if stretch is not None:
        text = stretch.get("label") if isinstance(stretch, dict) and set(stretch) <= {"label", "kind"} else None
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_LABEL_CHARS or (isinstance(stretch, dict) and stretch.get("kind", "label") != "label"):
            raise refuse("bad_stretch", f"The stretch must be null (the walk) or hold the label of the marks to use, at most {MAX_LABEL_CHARS} characters.")
        label = text
    style = body.get("style")
    if style is not None and style not in tidy.STYLES:
        raise refuse("bad_style", "The style must be csv or excel_de.")
    return Plan(design, slots, variables, label, style)


# ---------------------------------------------------------------------------------------------------------------------------------
# the number of one walk
# ---------------------------------------------------------------------------------------------------------------------------------
def _label_windows(session, items, wanted: str):
    """([(start, end)] of the saved marks with this label that lie at least partly inside the recording, in time order; [notes]). At most tidy.MAX_SEGMENTS."""
    key = norm_label(wanted)
    segs = [s for s in metrics.segment_windows(session, items) if s.kind == "annotation" and norm_label(s.label) == key]
    notes = []
    inside = [s for s in segs if s.cut is not None and s.cut[1] > s.cut[0]]
    if len(inside) < len(segs):
        notes.append("A mark with this label lies outside the recording and is not used.")
    if len(inside) > tidy.MAX_SEGMENTS:
        inside = inside[:tidy.MAX_SEGMENTS]
        notes.append(f"Only the first {tidy.MAX_SEGMENTS} marks with this label (by start time) are used.")
    windows = [s.window for s in inside]
    cuts = sorted(s.cut for s in inside)
    if any(b[0] < a[1] for a, b in zip(cuts, cuts[1:])):
        notes.append("Two marks with this label overlap, so the time they share is counted twice.")
    return windows, notes


def prepare_walk(req: Request, entry, slot: str, pair, wanted: str | None) -> dict:
    """Everything one walk contributes: the answers of metrics.compute for its stretch(es), or the plain reason why there are none."""
    info = {"slot": slot, "pair": pair, "label": entry.label, "participant": participant_code(entry), "stretches": 0, "notes": [], "answers": [], "failed": False,
            "key": None, "caveats": {}}
    session, reason = open_one(req, entry)
    if session is None:
        info.update(failed=True, notes=[reason or NOT_OPENED])
        return info
    try:
        from .server import store_key_source
        from . import annotations
        info["key"] = annotations.store_key(store_key_source(session))
    except Exception:                                        # noqa: BLE001 - a recording without identifier has no key; that is not a failure of the numbers
        info["key"] = None
    try:
        if wanted is None:
            windows = [metrics.default_window(session)]
            note = metrics.walk_note(session)
            if note:
                info["notes"].append(note)
        else:
            try:
                items = for_request(req, entry.rid).store().items()
            except HttpError as e:
                info.update(failed=True, notes=[e.message or FAILED_WALK])
                return info
            windows, notes = _label_windows(session, items, wanted)
            info["notes"] += notes
        info["answers"] = [metrics.compute(session, *w) for w in windows]
        info["stretches"] = len(info["answers"])
        info["caveats"] = signal_caveats(session, info["answers"])
    except Exception as e:                                   # noqa: BLE001 - a plain sentence, never a trace
        report("a walk could not be worked out for the comparison", e)
        info.update(failed=True, answers=[], stretches=0)
        info["notes"].append(FAILED_WALK)
    return info


def signal_caveats(session, answers: list) -> dict:
    """{signal id: {"align", "short:<step word>"}}: which standing sentences of the Metrics tab apply to a signal that has values in the stretches used (its clock is
    known only to about a minute; the stretch is shorter than one step of the signal). Never raises: a walk without this information simply has no caveat of it."""
    out: dict[str, set] = {}
    if not any(row.get("n") for m in answers for row in (m.get("signals") or ())):
        return out                                           # no signal has a value in these stretches: nothing to warn about
    try:
        tracks = {t.id: t for t in metrics.signal_tracks(session)}
        for m in answers:
            for row in m.get("signals") or ():
                tr = tracks.get(row.get("id"))
                if tr is None or not row.get("n"):
                    continue
                flags = out.setdefault(tr.id, set())
                if tr.source in metrics.ALIGN_SOURCES:
                    flags.add("align")
                dt = tr.dt_ms
                if tr.kind == "step" and dt and m["window"]["duration_s"] * 1000.0 < dt:
                    flags.add("short:" + metrics._step_word(float(dt)))
    except Exception as e:                                   # noqa: BLE001
        report("the alignment of a signal could not be read for the comparison", e)
    return out


def signal_sentences(walks: list[dict], variables: list[str]) -> list[str]:
    """The sentences of the Metrics tab about the signal measures that were compared (taken from the metrics answers of the walks), then the standing sentence that a
    sensor value says nothing about how the person was doing. [] when no signal measure was compared."""
    sids = [v[len(SIGNAL_PREFIX):] for v in variables if v.startswith(SIGNAL_PREFIX)]
    if not sids:
        return []
    wanted = {flag for w in walks for sid in sids for flag in w["caveats"].get(sid, ())}
    starts = ([ALIGN_NOTE_START] if "align" in wanted else []) + [f"{SHORT_STEP_NOTE_START}{flag[6:]}:" for flag in sorted(wanted) if flag.startswith("short:")]
    out = []
    for start in starts:
        for w in walks:
            for m in w["answers"]:
                for note in m.get("notes") or ():
                    if isinstance(note, str) and note.startswith(start) and note not in out:
                        out.append(note)
    return out + [SENSOR_SENTENCE]


def signal_rows(info: dict, sid: str) -> list:
    return [(m, next((s for s in m["signals"] if s["id"] == sid), None)) for m in info["answers"]]


def walk_value(info: dict, variable: str):
    """The walk's number for one variable: the pooled value of its stretches (stats.pool: one fixed rule per variable), or None. A variable that cannot be pooled
    raises stats.NotPoolable (the caller refuses it before it gets here)."""
    if info["failed"] or not info["answers"]:
        return None
    if variable.startswith(SIGNAL_PREFIX):
        parts = [{"value": row["mean"], "coverage": row["coverage_fraction"], "minutes": m["window"]["duration_s"] / 60.0}
                 for m, row in signal_rows(info, variable[len(SIGNAL_PREFIX):]) if row is not None]
        return stats.pool("coverage_weighted_mean", parts)["value"] if parts else None
    kind = tidy.pool_kind(variable)
    return stats.pool(kind, [tidy.pool_part(variable, kind, m) for m in info["answers"]])["value"]


def _variable_header(variable: str, walks: list[dict]) -> tuple[str, str, bool]:
    """(label, unit, poolable) of a variable as the answer shows it."""
    if variable.startswith(SIGNAL_PREFIX):
        sid = variable[len(SIGNAL_PREFIX):]
        for w in walks:
            for _m, row in signal_rows(w, sid):
                if row is not None:
                    return f"{row['label']}: mean", row["unit"], True
        return f"{sid}: mean", "", True
    for v in tidy.compare_variables():
        if v["name"] == variable:
            return v["label"], v["unit"], v["poolable"]
    return variable, "", False


# ---------------------------------------------------------------------------------------------------------------------------------
# warnings about independence
# ---------------------------------------------------------------------------------------------------------------------------------
def _repeat_warnings(plan: Plan, walks: list[dict]) -> list[dict]:
    out = []
    codes = [w["participant"] for w in walks]
    if any(c is None for c in codes):
        n = sum(1 for c in codes if c is None)
        out.append({"code": "participant_unknown", "text": f"GazeWake cannot tell from the folder names who made {n} of the walks ({'it is' if n == 1 else 'they are'} not in the folder layout of the study), "
                                                           "so it cannot warn if walks of one person are among them. Walks of one person are not independent of each other."})
    if plan.design == "groups":
        seen: dict[str, list[str]] = {}
        for w, c in zip(walks, codes):
            if c is not None:
                seen.setdefault(person_key(c), []).append(w["slot"])
        for key, slots in seen.items():
            code = next(c for c in codes if c and person_key(c) == key)
            if "a" in slots and "b" in slots:
                out.append({"code": "participant_in_both_groups", "text": f"Participant {code} has walks in both groups. Walks of one person are not independent of each other, "
                                                                          "so the groups are not independent either."})
            for g in "ab":
                if slots.count(g) > 1:
                    out.append({"code": "repeated_participant", "text": f"Participant {code} has {slots.count(g)} walks in group {g.upper()}. Walks of one person are not "
                                                                         "independent of each other."})
    else:
        seen_pairs: dict[str, list[int]] = {}
        for w, c in zip(walks, codes):
            if c is not None:
                seen_pairs.setdefault(person_key(c), []).append(w["pair"])
        for key, pair_numbers in seen_pairs.items():
            if len(set(pair_numbers)) > 1:
                code = next(c for c in codes if c and person_key(c) == key)
                out.append({"code": "repeated_participant", "text": f"Participant {code} appears in {len(set(pair_numbers))} different pairs. Walks of one person are not "
                                                                    "independent of each other."})
    keys = [w["key"] for w in walks if w["key"]]
    if len(set(keys)) < len(keys):
        out.append({"code": "same_recording", "text": "Two of the walks are the same recording (two copies of one export), so they are not independent."})
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# the comparison
# ---------------------------------------------------------------------------------------------------------------------------------
def _split(plan: Plan, values: list):
    if plan.design == "groups":
        return ([v for (s, _p, _r), v in zip(plan.slots, values) if s == "a"], [v for (s, _p, _r), v in zip(plan.slots, values) if s == "b"])
    return ([v for (s, _p, _r), v in zip(plan.slots, values) if s == "a"], [v for (s, _p, _r), v in zip(plan.slots, values) if s == "b"])


def _finite_or_none(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x - x == 0.0 else None


def compare(req: Request, plan: Plan, entries) -> dict:
    """The answer of POST api/stats/compare (module text) for a request that `parse` accepted."""
    walks = [prepare_walk(req, entries[rid], slot, pair, plan.label) for slot, pair, rid in plan.slots]
    warnings = _repeat_warnings(plan, walks)
    for w in walks:
        if w["failed"]:
            warnings.append({"code": "walk_failed", "text": f"{w['label']}: {w['notes'][0] if w['notes'] else FAILED_WALK}"})
        elif plan.label is not None and not w["answers"]:
            warnings.append({"code": "no_stretch", "text": f"{w['label']} has no saved mark with the label '{plan.label}', so it has no value."})
        for note in w["notes"]:
            if "overlap" in note:
                warnings.append({"code": "overlap", "text": f"{w['label']}: {note}"})
    for variable in plan.variables:
        if variable.startswith(SIGNAL_PREFIX) and not any(row is not None for w in walks for _m, row in signal_rows(w, variable[len(SIGNAL_PREFIX):])):
            if not any(w["answers"] for w in walks):
                continue                                     # nothing could be read at all: the walks' own sentences say why
            raise refuse("unknown_variable", "None of the walks has the signal that was chosen. Please reload the page and choose the measures again.")
    results = []
    for variable in plan.variables:
        label, unit, poolable = _variable_header(variable, walks)
        entry = {"variable": variable, "label": label, "unit": unit, "poolable": poolable, "status": "ok", "message": None, "values": [None] * len(walks), "comparison": None}
        results.append(entry)
        kind = None if variable.startswith(SIGNAL_PREFIX) else tidy.pool_kind(variable)
        if kind is not None and not stats.poolable(kind):
            text = (f"'{label}' is not compared: {WHY_NOT.get(kind, 'it cannot be combined from several stretches')}. GazeWake compares only numbers that follow one "
                    "fixed rule for combining the stretches of a walk, so that the value of a walk does not depend on how the walk is cut. "
                    "Use the exported files for this measure.")
            entry.update(status="refused", message=text)
            warnings.append({"code": "not_poolable", "text": text})
            continue
        try:
            values = [_finite_or_none(walk_value(w, variable)) for w in walks]
            entry["values"] = values
            a, b = _split(plan, values)
            entry["comparison"] = stats.compare_groups(a, b) if plan.design == "groups" else stats.compare_pairs(a, b)
        except stats.StatsError as e:
            entry.update(status="failed", message=str(e), comparison=None)
        except Exception as e:                               # noqa: BLE001 - isolated to this measure, a plain sentence
            report("a measure could not be compared", e)
            entry.update(status="failed", message=FAILED_VARIABLE, comparison=None)
    done = [e for e in results if e["status"] == "ok" and e["comparison"] is not None]
    if done:
        for e, adjusted in zip(done, stats.holm_adjust([e["comparison"] for e in done])):
            e["comparison"] = adjusted
    try:
        limit = stats.effective_p_floor_max()
        p_values = {"on": limit > 0, "floor_max": float(limit)}
    except stats.StatsError:
        p_values = {"on": False, "floor_max": None}
    p_values.update(recommended=stats.P_FLOOR_RECOMMENDED, ceiling=stats.P_FLOOR_CEILING, label=stats.P_LABEL)
    notes = [stats.UNIT_SENTENCE]
    if len(done) > 1:
        notes.append(stats.MANY_MEASURES_SENTENCE)
    if any(w["code"] in ("repeated_participant", "participant_in_both_groups", "same_recording") for w in warnings):
        notes.append(stats.INDEPENDENCE_SENTENCE)
    notes += [n for n in signal_sentences(walks, [e["variable"] for e in done]) if n not in notes]
    out = {
        "design": plan.design, "unit": "walk",
        "stretch": {"kind": "walk"} if plan.label is None else {"kind": "label", "label": plan.label},
        "walks": [{"slot": w["slot"], "pair": w["pair"], "label": w["label"], "participant": w["participant"], "stretches": w["stretches"], "notes": list(dict.fromkeys(w["notes"]))}
                  for w in walks],
        "variables": results,
        "holm": {"method": "Holm", "family_size": len(done), "adjusted": len(done) > 1},
        "p_values": p_values,
        "intervals": {"cross_checked": bool(stats.INTERVALS_CROSS_CHECKED), "sentence": None if stats.INTERVALS_CROSS_CHECKED else stats.INTERVALS_STATUS_SENTENCE},
        "notes": notes,
        "warnings": warnings,
        "limits": {"max_walks": stats.MAX_WALKS, "max_variables": MAX_VARIABLES, "max_stretches": tidy.MAX_SEGMENTS, "max_label_chars": MAX_LABEL_CHARS},
    }
    if plan.style is not None:
        out["csv"] = results_csv(plan.design, results, plan.style).decode("utf-8")
    return out


def results_csv(design: str, results: list[dict], style: str) -> bytes:
    """The table of results as a CSV file (tidy.to_csv: BOM, CRLF, the formula guard on the text columns only)."""
    rows = []
    for e in results:
        c = e["comparison"] or {}
        eff = c.get("effect") or {}
        diff = c.get("difference") or {}
        ci = diff.get("ci") or [None, None]
        g = eff.get("g")
        size, size_ci, kind = (g, eff.get("g_ci"), eff.get("kind")) if g is not None else (eff.get("d"), eff.get("d_ci"), "d" if design == "groups" else "d_z")
        size_ci = size_ci or [None, None]
        n_a = c.get("n_a") if design == "groups" else c.get("n")
        n_b = c.get("n_b") if design == "groups" else c.get("n")
        rows.append([e["variable"], e["label"], e["unit"], design, e["status"], c.get("tier", ""), n_a, n_b, (c.get("a") or {}).get("mean"), (c.get("b") or {}).get("mean"),
                     diff.get("value"), ci[0], ci[1], kind if size is not None else "", size, size_ci[0], size_ci[1], c.get("floor"), c.get("p"), c.get("p_adjusted"),
                     e["message"] or ""])
    return tidy.to_csv(RESULT_COLUMNS, rows, style, number_columns=RESULT_NUMBERS)


@route("POST", r"api/stats/compare")
def compare_route(req: Request) -> Response:
    try:
        body = req.json()                                    # FIRST: this call checks the Origin, the content type and the 1 MB limit
    except HttpError as e:
        if e.status == 413:                                  # the server's own answer to a body over 1 MB: a plain sentence with a code, like every refusal here
            raise refuse("body_too_large", "The request is too large. Choose fewer walks or measures, or a shorter label.") from None
        raise
    plan = parse(body, req.registry.entries)
    return Response.json(compare(req, plan, req.registry.entries))
