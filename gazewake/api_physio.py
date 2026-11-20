"""The routes for skin conductance and beat intervals, part of the Statistics tab (docs/FEATURES_SPEC.md, Statistics, part C). Importing this module registers them
(see routes.py) and tells the page that the "physio" feature exists. It is a built-in feature (features.FEATURE_MODULES), not behind the optional switch, but it is
DORMANT: it shows nothing and does nothing until a signals file with a suitable column exists, and loading it prints nothing, reads nothing and writes nothing. The
maths is gazewake/physio.py (pure).

BUILT ON MADE-UP FILES. No real skin conductance file or file of beat intervals has been seen: the pilot wristband folders hold only per-minute processed values.

THE ONLY PER-WALK INPUT is a CSV file in the folder called `signals` next to the recording's zip file (gazewake/signals.py reads it; its columns become "line" tracks
of an imported source). The --signals option attaches ONE file to EVERY recording of a run, which does not suit the signal of one person's walk, so it is not a route
for this feature (the notes of the candidates say so). The per-minute wristband table (step tracks) never qualifies: a per-minute value cannot show a response or the
variation between beats.

    GET api/rec/<rid>/physio/candidates
    GET api/rec/<rid>/physio/eda?track=<id>[&t0=<ms>&t1=<ms>&thr=<uS>&maxrise=<s>&assume=uS]
    GET api/rec/<rid>/physio/ibi?track=<id>[&t0=<ms>&t1=<ms>]

Every time is read from `session.effective_tracks()`, so the shifts of the Alignment tab apply; each answer carries a sentence that names the SOURCE of the signal and its
own shift (a file has a shift of its own, separate from the wristband columns). Times in answers: `t0_ms`, `t1_ms` are milliseconds since the recording start (the stretch
cut to the recording); `onset_s` and `peak_s` are seconds since the recording start (video time).

A refusal is 400 {"error": sentence, "code": word} (docs/INTERFACES.md section 9), 412 when the unit of a skin conductance signal has not been confirmed; never 403 or 404
for a gate (an unknown recording is the ordinary 404). Nothing is written to disk; no answer holds a path, a recording id or a UUID. The words of the notes are checked by
tests/contract_physio.py (no word about feelings, stress, comfort, arousal or health).

GET candidates -> {"recording_s": seconds,
                   "eda": [{"track", "label", "unit", "unit_known": bool, "needs_unit_confirmation": bool, "rate_hz": float | null, "detection": bool, "inside": bool,
                            "samples_in_recording": n, "text": sentence}],
                   "ibi": [{"track", "label", "unit": "s" | "ms", "inside": bool, "rows_in_recording": n, "text": sentence}],
                   "refused": [{"track", "label", "text": sentence}],                  signals that look like a heart rate or beats but cannot be used, with the reason
                   "alignment": [{"source": label, "shift_s": number, "sentence"}],   one per source of the listed signals
                   "notes": [sentence], "limits": {"max_samples": n}}        (a note says so when a file of the walk was given with --signals)
    All four lists are empty when the session has no imported "line" track that could be skin conductance or beat intervals. A signal none of whose times fall inside the
    recording is listed with inside = false and the text "outside this recording"; it cannot be worked out.
GET eda        -> {"track": {"id", "label", "unit": "uS", "unit_confirmed_by_person": bool}, "window": {"t0_ms", "t1_ms", "duration_s"},
                   "alignment": {"source", "shift_s", "sentence"}, "parameters", "samples", "level", "rate", "quality", "detection", "responses", "notes": [sentence]}
                   (the last six are those of physio.eda; `responses` is null, with the reason in `detection`, when the signal has fewer than 2 values per second)
GET ibi        -> {"track": {"id", "label", "unit"}, "window", "alignment", "parameters", "rows", "beats", "dropped", "artefact_share", "covered_s", "pairs", "gates",
                   "measures", "short_window", "convention", "notes"}   (those of physio.ibi; `measures` is null, with the reasons in `gates`, below the gates)
"""
from __future__ import annotations

import bisect
import math
import os
import sys
import traceback

from . import physio, routes
from .routes import HttpError, Request, Response, route

routes.feature("physio")

RID = r"(?P<rid>[0-9a-f]{16})"
LIMIT_MS = 1e10                                    # about 115 days: more than any recording
MAX_LISTED = 30                                    # most signals listed under one heading
SAMPLE_ROWS = 20_000                               # rows looked at to judge what a signal is

FILES_SENTENCE = ("A signal belongs to this walk only if its file is in the folder named signals next to this recording's zip file. "
                  "A file given with the --signals option is used for every recording, which does not suit the skin conductance or the beats of one person's walk.")
ALIGNMENT_SENTENCE = ("These times follow the Alignment shift of {label} (now {shift} s). Each source has its own shift in the Alignment tab, "
                      "so this signal may be lined up differently from the wristband columns or from another file.")
ARGUMENT_SENTENCE = ("A signals file was given with the --signals option. Such a file is used for every recording of the run, "
                     "so it may not belong to this one walk.")
NO_TRACK_SENTENCE = "Choose a signal first."
UNKNOWN_TRACK_SENTENCE = "This signal is not in this recording. Reload the page and choose it again."
NOT_SKIN_SENTENCE = ("This signal does not look like skin conductance: neither its title nor its unit says so. "
                     "GazeWake works on a signal called EDA, GSR or skin conductance, or one with the unit microsiemens (uS).")
BAD_UNIT_SENTENCE = "The unit can only be confirmed as uS (microsiemens)."
OUTSIDE_STRETCH_SENTENCE = "This stretch lies outside the recording, so there is nothing to work out."
BAD_STRETCH_SENTENCE = "The end of the stretch must come after its start."
TOO_MANY_SENTENCE = "This stretch holds too many values to work out at once. Choose a shorter stretch."
FAILED_SENTENCE = "GazeWake could not work out the numbers of this signal. Try again; if it happens again, restart GazeWake."
OUTSIDE_TEXT = physio.OUTSIDE_SENTENCE

ALL_SENTENCES = (FILES_SENTENCE, ARGUMENT_SENTENCE, NO_TRACK_SENTENCE, UNKNOWN_TRACK_SENTENCE, NOT_SKIN_SENTENCE, BAD_UNIT_SENTENCE, OUTSIDE_STRETCH_SENTENCE, BAD_STRETCH_SENTENCE,
                 TOO_MANY_SENTENCE, FAILED_SENTENCE)


# ---------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------
def _refuse(code: str, text: str, status: int = 400) -> HttpError:
    return HttpError(status, text, fields={"code": code})


def _report(what: str, e: Exception) -> None:
    """One line on the console with the KIND of the problem only (its text could hold a path); the whole story with GAZEWAKE_DEBUG=1."""
    print(f"GazeWake: {what} ({type(e).__name__}). Set GAZEWAKE_DEBUG=1 and try again to see the details.", file=sys.stderr, flush=True)
    if os.environ.get("GAZEWAKE_DEBUG"):
        traceback.print_exception(e)


def _number(req: Request, key: str, default):
    """A finite number from the query, or `default`; a bad one is a 400 with a code and a sentence."""
    try:
        return req.num(key, default, -LIMIT_MS, LIMIT_MS)
    except HttpError as e:
        raise _refuse("bad_value", e.message or "The value must be a number.") from None


def _imported():
    from .session import IMPORTED                   # imported late: session.py imports a lot
    return IMPORTED


def _lines(session) -> list:
    """The imported signals that are lines (the columns of a signals file with times closer than 5 s or irregular), after the user's shifts."""
    imported = _imported()
    return [t for t in session.effective_tracks() if t.kind == "line" and str(t.source).startswith(imported)]


def _signed(x: float) -> str:
    text = f"{x:+.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("+0", "-0", "0") else text


def _alignment(session, track) -> dict:
    """The sentence that names the source of `track` and its own shift (the label is the one the Alignment tab shows)."""
    label = next((s["label"] for s in session.alignment_sources() if s["source"] == track.source), str(track.source))
    shift = float(session.offsets_s.get(track.source, 0.0))
    return {"source": label, "shift_s": shift, "sentence": ALIGNMENT_SENTENCE.format(label=label, shift=_signed(shift))}


def _find(session, req: Request):
    tid = req.query.get("track")
    if not tid:
        raise _refuse("no_track", NO_TRACK_SENTENCE)
    track = next((t for t in _lines(session) if t.id == tid), None)
    if track is None:
        raise _refuse("unknown_track", UNKNOWN_TRACK_SENTENCE)
    if bisect.bisect_right(track.t_ms, session.neon.duration_ns / 1e6) == bisect.bisect_left(track.t_ms, 0.0):
        raise _refuse("outside_this_recording", OUTSIDE_TEXT)
    return track


def _stretch(req: Request, session) -> tuple[float, float, str | None]:
    """(start, end, the sentence about the walk or None) in ms, cut to the recording. A missing t0 or t1 is the matching end of the default stretch (the counted walk, else
    the whole recording: metrics.default_window; written out again on purpose, as in api_stats.py: the files do not depend on each other)."""
    length = session.neon.duration_ns / 1e6
    first, last, note = 0.0, length, None
    try:
        from . import metrics
        first, last = metrics.default_window(session)
        note = metrics.walk_note(session)
    except Exception:                                # noqa: BLE001 - the whole recording will do
        first, last, note = 0.0, length, None
    defaulted = req.query.get("t0") in (None, "") or req.query.get("t1") in (None, "")
    t0, t1 = _number(req, "t0", first), _number(req, "t1", last)
    if not t1 > t0:
        raise _refuse("bad_stretch", BAD_STRETCH_SENTENCE)
    lo, hi = max(t0, 0.0), min(t1, length)
    if not hi > lo:
        raise _refuse("outside_recording", OUTSIDE_STRETCH_SENTENCE)
    return lo, hi, (note if defaulted else None)


def _slice(track, lo_ms: float, hi_ms: float, limit: int | None = None):
    """(times in seconds, values) of the samples of `track` with lo_ms <= time <= hi_ms."""
    a = bisect.bisect_left(track.t_ms, lo_ms)
    b = bisect.bisect_right(track.t_ms, hi_ms)
    if limit is not None and b - a > limit:
        raise _refuse("too_many_samples", TOO_MANY_SENTENCE)
    return [t / 1000.0 for t in track.t_ms[a:b]], list(track.v[a:b])


def _head(track, start: int, n: int):
    """(times in seconds, values) of at most `n` samples of `track` from index `start`: enough to judge what a signal is, whatever its length."""
    return [t / 1000.0 for t in track.t_ms[start:start + n]], list(track.v[start:start + n])


def _rate_text(step) -> str:
    if step is None:
        return ""
    hz = 1.0 / step
    return f"About {hz:.2g} values per second." if hz >= 1 else f"About {1.0 / hz:.2g} seconds between values."


def _window_block(lo: float, hi: float) -> dict:
    return {"t0_ms": lo, "t1_ms": hi, "duration_s": (hi - lo) / 1000.0}


# ---------------------------------------------------------------------------------------------------------------------------------
# candidates
# ---------------------------------------------------------------------------------------------------------------------------------
def _classify(track, length_ms: float):
    """('eda' | 'ibi' | 'refused' | None, entry or None) for one imported line track."""
    unit_kind = physio.unit_kind(track.unit)
    a = bisect.bisect_left(track.t_ms, 0.0)
    b = bisect.bisect_right(track.t_ms, length_ms)
    inside = b > a
    base = {"track": track.id, "label": track.label}
    if unit_kind == "uS" or (physio.eda_name(track.label) and unit_kind not in ("s", "ms", "bpm")):
        ts, vs = _head(track, a if inside else 0, SAMPLE_ROWS)
        step = physio.typical_step(ts)
        fast = physio.fast_enough(step)
        known = unit_kind == "uS"
        parts = [OUTSIDE_TEXT] if not inside else [_rate_text(step), ("Responses and the level can be worked out." if fast else
                                                                       "Only the level can be worked out: responses need about 2 values per second or more.")]
        if not known:
            parts.append(physio.UNIT_SENTENCE)
        return "eda", {**base, "unit": str(track.unit or ""), "unit_known": known, "needs_unit_confirmation": not known,
                       "rate_hz": None if step is None else round(1.0 / step, 3), "detection": bool(fast and inside), "inside": inside,
                       "samples_in_recording": b - a, "text": " ".join(p for p in parts if p)}
    if unit_kind in ("s", "ms"):
        ts, vs = _head(track, a if inside else 0, SAMPLE_ROWS)
        check = physio.check_beats(ts, vs, unit_kind)
        if check["ok"]:
            text = OUTSIDE_TEXT if not inside else f"About {b - a} beat intervals in this recording."
            return "ibi", {**base, "unit": unit_kind, "inside": inside, "rows_in_recording": b - a, "text": text}
        if physio.ibi_name(track.label) or physio.heart_rate_name(track.label) or check["code"] == "heart_rate":
            return "refused", {**base, "text": check["reason"]}
        return None, None
    if unit_kind == "bpm" or physio.heart_rate_name(track.label):
        return "refused", {**base, "text": physio.HEART_RATE_SENTENCE}
    return None, None


def _given_by_argument(req: Request) -> bool:
    """True when a signals file of this recording does not lie in the folder called signals next to its zip file: it was given with --signals (library.attach_signals)."""
    try:
        from . import library
        entry = req.registry.entries[req.params["rid"]]
        own = os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(entry.zip_path), library.SIGNALS_FOLDER)))
        return any(os.path.normcase(os.path.dirname(os.path.abspath(f))) != own for f in entry.signals)
    except Exception:                                  # noqa: BLE001 - only a note: no note rather than a failure
        return False


@route("GET", r"api/rec/" + RID + r"/physio/candidates")
def candidates_route(req: Request) -> Response:
    session = req.session()
    length = session.neon.duration_ns / 1e6
    out: dict[str, list] = {"eda": [], "ibi": [], "refused": []}
    sources: dict[str, object] = {}
    for track in _lines(session):
        try:
            kind, entry = _classify(track, length)
        except HttpError:
            continue
        except Exception as e:                       # noqa: BLE001 - one odd column must not hide the others
            _report("a signal could not be judged for skin conductance or beat intervals", e)
            continue
        if kind is None or len(out[kind]) >= MAX_LISTED:
            continue
        out[kind].append(entry)
        if kind != "refused":
            sources.setdefault(track.source, track)
    alignment = [_alignment(session, t) for t in sources.values()]
    notes = [FILES_SENTENCE, physio.NOT_SEEN_SENTENCE] if (out["eda"] or out["ibi"]) else []
    if notes and _given_by_argument(req):
        notes.insert(1, ARGUMENT_SENTENCE)
    return Response.json({"recording_s": length / 1000.0, **out, "alignment": alignment, "notes": notes, "limits": {"max_samples": physio.MAX_SAMPLES}})


# ---------------------------------------------------------------------------------------------------------------------------------
# skin conductance
# ---------------------------------------------------------------------------------------------------------------------------------
def _eda_notes(result: dict, align: dict, walk_note, confirmed: bool) -> list[str]:
    notes = [align["sentence"]]
    if walk_note:
        notes.append(walk_note)
    notes.append(physio.LEVEL_SENTENCE)
    q = result["quality"]
    if result["detection"]["ran"]:
        r = result["responses"]
        thr = result["parameters"]["threshold"]
        notes.append(f"Only rises of at least {q['floor']:.3g} microsiemens are counted: the larger of the threshold ({thr:g}) and {physio.NOISE_FACTOR:g} times the noise "
                     f"({physio.NOISE_FACTOR * q['noise_sd']:.3g}).")
        notes.append(f"Found: {r['count']} rises counted as responses (a lower bound), in about {q['valid_s'] / 60.0:.3g} minutes of valid data.")
        if r["per_minute_reason"]:
            notes.append(r["per_minute_reason"])
        notes += [physio.LOWER_BOUND_SENTENCE, physio.MOVEMENT_SENTENCE, physio.NOISE_SENTENCE]
        if q["dropped_near_gap"]:
            notes.append(f"{q['dropped_near_gap']} rises next to missing data were left out.")
    elif result["detection"]["reason"]:
        notes.append(result["detection"]["reason"])
    s = result["samples"]
    if s["not_a_number"] or s["out_of_range"]:
        notes.append(f"{s['not_a_number'] + s['out_of_range']} values were left out: not a number, or outside 0 to 100 microsiemens.")
    if confirmed:
        notes.append("You said that this signal is in microsiemens; GazeWake could not check that.")
    notes += [physio.SWEAT_SENTENCE, physio.NOT_SEEN_SENTENCE]
    return notes


@route("GET", r"api/rec/" + RID + r"/physio/eda")
def eda_route(req: Request) -> Response:
    session = req.session()
    assume = req.query.get("assume") or ""
    if assume not in ("", "uS"):
        raise _refuse("bad_unit", BAD_UNIT_SENTENCE)
    thr = _number(req, "thr", physio.THRESHOLD_US)
    rise = _number(req, "maxrise", physio.MAX_RISE_S)
    track = _find(session, req)
    kind = physio.unit_kind(track.unit)
    if not (kind == "uS" or (physio.eda_name(track.label) and kind not in ("s", "ms", "bpm"))):
        raise _refuse("not_skin_conductance", NOT_SKIN_SENTENCE)
    if kind != "uS" and assume != "uS":
        raise _refuse("unit_not_confirmed", physio.UNIT_SENTENCE, 412)
    lo, hi, walk_note = _stretch(req, session)
    times, values = _slice(track, lo, hi, physio.MAX_SAMPLES)
    try:
        result = physio.eda(times, values, window=(lo / 1000.0, hi / 1000.0), threshold=thr, max_rise_s=rise)
    except physio.PhysioError as e:
        raise _refuse(e.code, e.message) from None
    except HttpError:
        raise
    except Exception as e:                           # noqa: BLE001
        _report("the skin conductance numbers of a signal could not be worked out", e)
        raise HttpError(500, FAILED_SENTENCE) from None
    align = _alignment(session, track)
    return Response.json({"track": {"id": track.id, "label": track.label, "unit": "uS", "unit_confirmed_by_person": kind != "uS"}, "window": _window_block(lo, hi),
                          "alignment": align, **result, "notes": _eda_notes(result, align, walk_note, kind != "uS")})


# ---------------------------------------------------------------------------------------------------------------------------------
# beat intervals
# ---------------------------------------------------------------------------------------------------------------------------------
@route("GET", r"api/rec/" + RID + r"/physio/ibi")
def ibi_route(req: Request) -> Response:
    session = req.session()
    track = _find(session, req)
    kind = physio.unit_kind(track.unit)
    if kind == "bpm" or (kind not in ("s", "ms") and physio.heart_rate_name(track.label)):
        raise _refuse("heart_rate", physio.HEART_RATE_SENTENCE)
    if kind not in ("s", "ms"):
        raise _refuse("beat_unit", physio.BEAT_UNIT_SENTENCE)
    lo, hi, walk_note = _stretch(req, session)
    times, values = _slice(track, lo, hi, physio.MAX_BEATS)
    try:
        result = physio.ibi(times, values, kind, window=(lo / 1000.0, hi / 1000.0))
    except physio.PhysioError as e:
        raise _refuse(e.code, e.message) from None
    except HttpError:
        raise
    except Exception as e:                           # noqa: BLE001
        _report("the beat-interval numbers of a signal could not be worked out", e)
        raise HttpError(500, FAILED_SENTENCE) from None
    align = _alignment(session, track)
    notes = [align["sentence"]] + ([walk_note] if walk_note else []) + list(result["gates"]["reasons"]) + result.pop("notes") + [physio.NOT_SEEN_SENTENCE]
    return Response.json({"track": {"id": track.id, "label": track.label, "unit": kind}, "window": _window_block(lo, hi), "alignment": align, **result,
                          "notes": list(dict.fromkeys(notes))})
