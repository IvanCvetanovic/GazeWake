"""The routes of the clap search, part 1 (docs/FEATURES_SPEC.md; planned release 0.6.0). Importing this module registers them (see routes.py) and tells the page
that the "clap_sync" feature exists. It is a built-in feature, not behind the switch for optional ones. The detector is in gazewake/clap_sync.py
(pure; the calculator is in the page), the sound track reader in gazewake/audio_track.py; this module only reads the request and writes the answer.

    GET  api/rec/<rid>/clap/setup                      is there a readable sound track, the envelope and piece rules, the sources of the Alignment tab
    GET  api/rec/<rid>/clap/audio_plan?from_ms=&to_ms= which frames of the sound track cover a stretch of the recording clock (and where the first decoded sample is)
    GET  api/rec/<rid>/clap/audio.aac?first_au=&n_au=  those frames as an ADTS stream (audio/aac), at most 300 s and 8,000,000 bytes, always the whole body (no ranges)
    POST api/rec/<rid>/clap/sound   {start_ms, sample_rate, hop_samples, piece, stretch, hi, lo}   the sound candidates of one piece of loudness curve

THE TAB NEVER WRITES. No route here changes the Alignment store, the annotations, a file or a folder; nothing about the sound is kept: the loudness curve of a POST
is judged in memory and forgotten, the sound itself never reaches this module (the browser decodes it). The shift that the calculator works out is typed into the
Alignment tab by the person.

Refusals are `{"error": "<one plain sentence>", "code": "<snake_case word>"}` with status 400 (docs/INTERFACES.md section 9); never 403 or 404 for a refusal (the
page turns both into "this window was closed"). 'This recording has no usable sound' is a 200 answer of setup and a 400 of the two audio routes (never 404). An
unknown recording is the ordinary 404; the Origin, content type and 1 MB checks are those of req.json(), which the POST calls before anything else (403 / 415 / 413).
No answer holds a path, a recording id or another identifier.

GET setup -> {"version": 1, "has_audio": bool, "reason": sentence | null, "code": word | null, (when has_audio: "codec", "sample_rate", "channels", "frame_samples",
    "frame_count", "start_ms", "end_ms", "regular_timing", "max_window_s", "max_bytes", "preroll_frames"), "recording_ms", "piece_s", "overlap_s", "warmup_s", "tail_s",
    "settle_ms", "merge_ms", "max_candidates", "envelope": clap_sync.ENVELOPE, "limits": {"min_blocks", "max_blocks", "max_piece"}, "offset_note", "statement",
    "sources": [{"source", "label"}], "notes": []}
GET audio_plan -> audio_track.Plan.as_dict() ("from_ms", "to_ms", "first_au", "n_au", "preroll_au", "bytes", "start_ms", "window_start_ms", "end_ms", "ms_per_sample",
    "stretch", "sample_rate", "channels", "clamped", "outside", "drift_ms", "timing_gap") + "notes": [sentences]. A window wholly outside the sound track is a normal
    answer with n_au 0 and "outside" set to "before" or "after".
GET audio.aac -> the bytes; Content-Type audio/aac; Cache-Control no-store (the server's rule for every answer). 400 codes: bad_range (not whole numbers, n_au < 1, frames that
    do not exist), window_too_long, too_many_bytes, and the codes of audio_track.AudioUnavailable (no_audio, he_aac, fragmented, damaged, ...).
POST sound -> clap_sync.analyse(): {"version": 1, "found", "message", "confidence" ('none' | 'weak' | 'clear'), "confidence_reason", "candidates": [{"t_ms", "peak_ms", "over_db",
    "decay_db", "low_rise_db", "strength", "reason", "text"}], "n_blocks", "block_ms", "piece", "covered": {"from_ms", "to_ms"}, "notes": [..]}. 400 codes: bad_envelope,
    unknown_field, missing_field, bad_start, bad_rate, bad_hop, bad_piece, bad_stretch, bad_data, length_mismatch, too_few_blocks, too_many_blocks.
"""
from __future__ import annotations

import re

from . import audio_track, clap_sync, routes
from .routes import HttpError, Request, Response, route

routes.feature("clap_sync")

RID = r"(?P<rid>[0-9a-f]{16})"
LIMIT_MS = 1e12
_WHOLE = re.compile(r"[0-9]{1,9}")
OUTSIDE_TEXT = "There is no sound track in that stretch of the recording."
GAP_TEXT = "The time stamps of the sound track show a gap or a jump inside this stretch, so times found in it may be off by a few milliseconds or more."
CLAMPED_TEXT = "The stretch reaches beyond the sound track, so only the part inside it is read."


def _refuse(status: int, text: str, code: str, **more) -> HttpError:
    """The one way to refuse: a plain sentence and a short code."""
    return HttpError(status, text, fields={"code": code, **more})


def _audio_refusal(e: audio_track.AudioError) -> HttpError:
    return _refuse(400, e.message, e.code)                  # e.message is a plain sentence without a path or an identifier (audio_track.py guarantees it)


def _index(session) -> audio_track.AudioIndex:
    try:
        return audio_track.open_index(session.video)
    except audio_track.AudioUnavailable as e:
        raise _audio_refusal(e) from None


def _window_number(req: Request, key: str) -> float:
    if req.query.get(key) in (None, ""):
        raise _refuse(400, "The request needs 'from_ms' and 'to_ms': the stretch of the recording, in milliseconds from its start.", "bad_window")
    try:
        return req.num(key, None, -LIMIT_MS, LIMIT_MS)
    except HttpError:                                       # the sentence of req.num has no code; this one has
        raise _refuse(400, f"The value '{key}' must be a number of milliseconds.", "bad_window") from None


def _whole_number(req: Request, key: str) -> int:
    raw = req.query.get(key)
    if raw is None or not _WHOLE.fullmatch(raw):
        raise _refuse(400, f"The value '{key}' must be a whole number (no sign, no decimals).", "bad_range")
    return int(raw)


@route("GET", rf"api/rec/{RID}/clap/setup")
def get_setup(req: Request) -> Response:
    session = req.session()
    info = audio_track.setup_info(session.video)           # 'no sound' is a result here, never an error
    return Response.json({
        "version": 1, **info, "recording_ms": session.neon.duration_ns / 1e6,
        "piece_s": clap_sync.PIECE_S, "overlap_s": clap_sync.OVERLAP_S, "warmup_s": clap_sync.WARMUP_S, "tail_s": clap_sync.TAIL_S, "settle_ms": clap_sync.SETTLE_MS,
        "merge_ms": clap_sync.MERGE_MS, "max_candidates": clap_sync.MAX_CANDIDATES, "envelope": clap_sync.ENVELOPE,
        "limits": {"min_blocks": clap_sync.MIN_BLOCKS, "max_blocks": clap_sync.MAX_BLOCKS, "max_piece": clap_sync.MAX_PIECE_INDEX},
        "offset_note": clap_sync.OFFSET_NOTE, "statement": clap_sync.READS_NOT_PLAYS,
        "sources": [{"source": s["source"], "label": s["label"]} for s in session.alignment_sources()], "notes": []})


@route("GET", rf"api/rec/{RID}/clap/audio_plan")
def get_plan(req: Request) -> Response:
    session = req.session()
    from_ms, to_ms = _window_number(req, "from_ms"), _window_number(req, "to_ms")
    index = _index(session)
    try:
        plan = index.plan(from_ms, to_ms)
    except audio_track.AudioError as e:
        raise _audio_refusal(e) from None
    notes = []
    if plan.outside:
        notes.append(OUTSIDE_TEXT)
    else:
        if plan.clamped:
            notes.append(CLAMPED_TEXT)
        if plan.timing_gap:
            notes.append(GAP_TEXT)
    return Response.json({**plan.as_dict(), "notes": notes})


@route("GET", rf"api/rec/{RID}/clap/audio\.aac")
def get_audio(req: Request) -> Response:
    session = req.session()
    first_au, n_au = _whole_number(req, "first_au"), _whole_number(req, "n_au")
    if n_au < 1:
        raise _refuse(400, "The request must ask for at least one frame of the sound track.", "bad_range")
    index = _index(session)
    try:
        body = index.adts(first_au, n_au)
    except audio_track.AudioError as e:
        raise _audio_refusal(e) from None
    return Response.bytes(body, "audio/aac")                 # the whole body, never a range: the page decodes it in one piece


@route("POST", rf"api/rec/{RID}/clap/sound")
def post_sound(req: Request) -> Response:
    body = req.json()                                        # FIRST: this call checks the Origin, the content type and the size (docs/INTERFACES.md section 9)
    session = req.session()
    try:
        envelope = clap_sync.check_envelope(body, duration_ms=session.neon.duration_ns / 1e6)
    except clap_sync.EnvelopeError as e:
        raise _refuse(400, e.message, e.code) from None
    answer = clap_sync.analyse(envelope.hi, envelope.lo, piece=envelope.piece, start_ms=envelope.start_ms, stretch=envelope.stretch)
    return Response.json({"version": 1, **answer})
