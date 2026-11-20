"""The route of the clap search, part 2 (docs/FEATURES_SPEC.md; planned release 0.8.0): "Look for the matching movement on the other device". Importing this module registers
the route (see routes.py) and tells the page that the "motion_match" feature exists. It is a built-in feature, not behind the switch for optional ones, and it is DORMANT:
it answers nothing until a page asks, the page asks only when an imported file and some sounds that may be claps exist, and loading it prints and creates nothing.

BUILT ON MADE-UP FILES. No real movement file of a second device was available; the route and the detector (gazewake/motion_match.py) were tested on files made up by the
tests. Every answer carries a sentence that says so.

    POST api/rec/<rid>/clap/match   {"source": "imported: <file name>", "sounds": [{"t_ms", "over_db"}, ...], "search_s": 180, "tracks": ["<signal id>", ...]}

        source    the name the Alignment tab lists for an imported file (a source of the eye tracker's clock, a database source and an unknown name are refused)
        sounds    1 to 200 sounds that may be claps, as the Clap tab found them: t_ms on the recording clock, over_db how far the sound stood out
        search_s  optional: how far apart (seconds) the two clocks may be; above 0 and at most 3600 (one hour), default 180
        tracks    optional: the ids of the signals to read; default the signals with a movement word (acc, gyro, imu, motion, move) and, when there are none, all of them

    -> 200 {"version": 1, "source", "label", "status": "suggestion" | "none", "shift_s": number | null, "current_shift_s": the shift saved now, "alignment_revision": n,
            "confidence": "clear" | "unclear" | "none", "confidence_reason", "text", "resolution_s", "spread_s": number | null, "tolerance_s", "search_s", "rate_hz",
            "matched": [{"t_video_ms", "t_file_ms", "shift_s", "sound_score", "motion_z"}], "alternatives": {"sounds", "events", "pairs", "rival_shift_s", "runner_up_ratio",
            "coincidences_expected"}, "motion_events": [{"t_file_ms", "z"}] (the 10 strongest), "tracks": [{"id", "label"}], "parameters": {...}, "notes": [..]}

shift_s is ABSOLUTE: the shift that belongs in the Alignment tab for this source whatever is saved now (the tracks are read with their raw times). A saved shift is shown beside
it (current_shift_s) and changes nothing in it. "Use this" in the Alignment tab replaces the saved shift; it is not added to it. The route never saves anything: it changes no
file, no folder, no shift and no note; the Alignment tab is the only writer and only a click there saves.

Refusals are `{"error": "<one plain sentence>", "code": "<snake_case word>"}` with status 400 (docs/INTERFACES.md section 9); never 403 or 404 for a refusal (the page turns
both into "this window was closed"). An unknown recording is the ordinary 404; the Origin, content type and 1 MB checks are those of req.json(), which is called FIRST
(403 / 415 / 413). Codes: bad_request, unknown_field, missing_field, bad_source, unknown_source, eye_clock, not_imported, bad_sounds, too_many_sounds, bad_search,
search_too_wide, bad_tracks, too_slow, too_few_values, unusable_numbers. "Valid request, nothing found" is a 200 with confidence 'none' and shift_s null. No answer holds a
path, a recording id or another identifier.
"""
from __future__ import annotations

from . import alignment, motion_match, routes
from .routes import HttpError, Request, Response, route
from .session import IMPORTED

routes.feature("motion_match")

RID = r"(?P<rid>[0-9a-f]{16})"
NOT_IMPORTED_TEXT = "Only a file that was added to GazeWake as extra signals can be searched for the movement of a clap; this source is not one."


def _refuse(text: str, code: str) -> HttpError:
    return HttpError(400, text, fields={"code": code})


def _check_source(source: str, session) -> None:
    """The source must be an imported file of this recording: names of the eye tracker's clock and names that are not listed are refused with the sentences of the
    Alignment store (alignment.validate_offsets), and sources that are not imported files (the wristband database, the air sensor, the phone route) with their own."""
    known = {s["source"] for s in session.alignment_sources()}
    try:
        alignment.validate_offsets({source: 1.0}, allowed=known)
    except ValueError as e:
        eye = source.strip().lower() in alignment.EYE_CLOCK_NAMES
        raise _refuse(str(e), "eye_clock" if eye else "unknown_source") from None
    if not source.startswith(IMPORTED):
        raise _refuse(NOT_IMPORTED_TEXT, "not_imported")


@route("POST", rf"api/rec/{RID}/clap/match")
def post_match(req: Request) -> Response:
    body = req.json()                                        # FIRST: this call checks the Origin, the content type and the size (docs/INTERFACES.md section 9)
    session = req.session()
    try:
        request = motion_match.check_request(body, duration_ms=session.neon.duration_ns / 1e6)
    except motion_match.MatchError as e:
        raise _refuse(e.message, e.code) from None
    _check_source(request.source, session)
    tracks = [t for t in session.tracks if t.source == request.source]
    stem = request.source[len(IMPORTED):]
    label = next((s["label"] for s in session.alignment_sources() if s["source"] == request.source), request.source)
    try:
        answer = motion_match.analyse(tracks, request.sounds, search_s=request.search_s, track_ids=request.track_ids, who=f'the imported file "{stem}"')
    except motion_match.MatchError as e:
        raise _refuse(e.message, e.code) from None
    # (the shift is checked by the store's own rule too: "Use this" can never be refused by the PUT)
    if answer["shift_s"] is not None:
        try:
            alignment.validate_offsets({request.source: answer["shift_s"]}, allowed={request.source})
        except ValueError:
            raise _refuse("The best fit would need a shift that GazeWake cannot save.", "unusable_numbers") from None
    current = float(session.offsets_s.get(request.source, 0.0))
    return Response.json({"version": 1, "source": request.source, "label": label, "current_shift_s": current, "alignment_revision": int(session.alignment_revision), **answer})
