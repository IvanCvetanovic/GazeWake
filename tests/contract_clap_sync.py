"""Validators for the shapes of the clap search (gazewake/api_clap_sync.py, gazewake/clap_sync.py): the JSON of api/rec/<rid>/clap/setup, .../clap/audio_plan and
.../clap/sound, the ADTS body of .../clap/audio.aac, and the checks that no answer carries an identifier, a path, a probability or a claim about a person. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises.
The expectations are WRITTEN OUT here on purpose (keys, constants, the sentences that must be there), not imported from gazewake, so that a change in the program
is noticed.

    import contract, contract_clap_sync as cc
    contract.assert_ok(cc.check_setup(json))                       contract.assert_ok(cc.check_plan(json))
    contract.assert_ok(cc.check_sound(json))
    contract.assert_ok(cc.check_aac_body(raw, n_frames=50))        contract.assert_ok(cc.check_no_identifiers(raw, rid=rid, secrets=secrets))
    contract.assert_ok(cc.check_wording(json))

contract.check_gate_response judges the refusals (400 with a sentence and a code).
"""
from __future__ import annotations

import math
import re

import contract

HEX16 = contract.HEX16
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.(?:zip|sqlite|mp4|csv)\b)")
HEXRUN_RE = re.compile(r"(?<![0-9A-Za-z.])(?=[0-9]*[a-f])[0-9a-f]{12,}(?![0-9A-Za-z])")        # a run with at least one letter: digits alone are a number, not an identifier
OFFSET_NOTE = "Audio-to-video offset of this recording: not measured."
NO_CLAP = "No clap-like sound found in this stretch."
# What must never be said about sound: a figure of accuracy, a probability, a claim about a person or what was said
BAD_CLAIMS = re.compile(r"give or take|plus or minus|±|accura|precis|probab|likelihood|chance|percent|%|speaker|voice|emotion|transcri|who is|said that|words spoken",
                        re.IGNORECASE)

ENVELOPE_KEYS = ["sample_rate", "hop_samples", "block_ms", "blocks_per_second", "q", "bands", "db_floor", "steps_per_db", "eps", "rounding", "mono"]
SETUP_KEYS = ["version", "has_audio", "reason", "code", "recording_ms", "piece_s", "overlap_s", "warmup_s", "tail_s", "settle_ms", "merge_ms", "max_candidates",
              "envelope", "limits", "offset_note", "statement", "sources", "notes"]
INFO_KEYS = ["codec", "sample_rate", "channels", "frame_samples", "frame_count", "start_ms", "end_ms", "regular_timing", "max_window_s", "max_bytes", "preroll_frames"]
PLAN_KEYS = ["from_ms", "to_ms", "first_au", "n_au", "preroll_au", "bytes", "start_ms", "window_start_ms", "end_ms", "ms_per_sample", "stretch", "sample_rate", "channels",
             "clamped", "outside", "drift_ms", "timing_gap", "notes"]
SOUND_KEYS = ["version", "found", "message", "confidence", "confidence_reason", "candidates", "n_blocks", "block_ms", "piece", "covered", "notes"]
CANDIDATE_KEYS = ["t_ms", "peak_ms", "over_db", "decay_db", "low_rise_db", "strength", "reason", "text"]

_num = contract._num


def _keys(d, names, where, p: list[str]) -> bool:
    if not isinstance(d, dict):
        p.append(f"{where}: not an object")
        return False
    if sorted(d) != sorted(names):
        p.append(f"{where}: keys are {sorted(d)}, expected {sorted(names)}")
        return False
    return True


def _sentence(text, where: str, p: list[str]) -> None:
    if not (isinstance(text, str) and text.strip() and text.strip()[-1] in ".!?" and " " in text.strip() and "\n" not in text):
        p.append(f"{where}: must be one plain sentence ending in a full stop, got {text!r:.80}")


def check_setup(d, *, has_audio: bool | None = None) -> list[str]:
    p: list[str] = []
    if not isinstance(d, dict):
        return ["setup: not an object"]
    audio = d.get("has_audio")
    want = SETUP_KEYS + (INFO_KEYS if audio else [])
    if not _keys(d, want, "setup", p):
        return p
    if d["version"] != 1:
        p.append("setup.version must be 1")
    if not isinstance(audio, bool) or (has_audio is not None and audio != has_audio):
        p.append(f"setup.has_audio is {audio!r}")
    if audio:
        if d["reason"] is not None or d["code"] is not None:
            p.append("a readable sound has no reason and no code")
        if d["codec"] != "aac-lc" or d["frame_samples"] != 1024 or d["channels"] not in (1, 2) or d["preroll_frames"] != 2:
            p.append("setup: codec must be aac-lc with 1024-sample frames, 1 or 2 channels and a 2-frame pre-roll")
        if d["max_window_s"] != 300 or d["max_bytes"] != 8_000_000:
            p.append("setup: the caps are 300 s and 8,000,000 bytes")
        for k in ("sample_rate", "frame_count", "start_ms", "end_ms"):
            if not _num(d[k]):
                p.append(f"setup.{k} must be a finite number")
        if not isinstance(d["regular_timing"], bool):
            p.append("setup.regular_timing must be true or false")
    else:
        _sentence(d["reason"], "setup.reason", p)
        if not (isinstance(d["code"], str) and contract.CODE_RE.match(d["code"])):
            p.append("setup.code must be a snake_case word")
    for k, v in (("piece_s", 120), ("overlap_s", 2.5), ("warmup_s", 2), ("tail_s", 0.5), ("settle_ms", 100), ("merge_ms", 150), ("max_candidates", 30)):
        if d[k] != v:
            p.append(f"setup.{k} is {d[k]!r}, expected {v}")
    if not (_num(d["recording_ms"]) and d["recording_ms"] > 0):
        p.append("setup.recording_ms must be a positive number")
    p += check_envelope_spec(d["envelope"])
    if d["limits"] != {"min_blocks": 10, "max_blocks": 61000, "max_piece": 2000}:
        p.append(f"setup.limits is {d['limits']!r}")
    if d["offset_note"] != OFFSET_NOTE:
        p.append("setup.offset_note must say that the audio-to-video offset of this recording is not measured")
    st = d["statement"]
    if not (isinstance(st, str) and all(w in st for w in ("reads the sound track", "does not play the sound", "does not store it", "not designed to be understood as speech"))):
        p.append("setup.statement must say that the sound track is read, not played and not stored, and is not designed to be understood as speech")
    if not (isinstance(d["sources"], list) and all(isinstance(s, dict) and sorted(s) == ["label", "source"] and all(isinstance(v, str) for v in s.values()) for s in d["sources"])):
        p.append("setup.sources must be a list of {source, label}")
    if not (isinstance(d["notes"], list) and all(isinstance(n, str) for n in d["notes"])):
        p.append("setup.notes must be a list of strings")
    return p


def check_envelope_spec(e) -> list[str]:
    """The envelope definition as the setup answer states it (the browser and the program must agree on every number of it)."""
    p: list[str] = []
    if not _keys(e, ENVELOPE_KEYS, "envelope", p):
        return p
    block = 1000.0 * 110 / 22050
    if (e["sample_rate"], e["hop_samples"], e["q"], e["db_floor"], e["steps_per_db"], e["eps"]) != (22050, 110, 0.70711, -100.0, 2, 1e-10):
        p.append("envelope: 22050 Hz, 110 samples, Q 0.70711, floor -100 dB, 2 steps a dB, eps 1e-10")
    if not (_num(e["block_ms"]) and abs(e["block_ms"] - block) < 1e-9 and abs(e["blocks_per_second"] - 22050 / 110) < 1e-9):
        p.append("envelope: a block is 1000*110/22050 ms")
    if e["bands"] != {"hi": {"filter": "high-pass", "cutoff_hz": 2000.0}, "lo": {"filter": "low-pass", "cutoff_hz": 400.0}}:
        p.append("envelope.bands must be hi = high-pass at 2000 Hz and lo = low-pass at 400 Hz")
    return p


def check_plan(d, *, n_au: int | None = None) -> list[str]:
    p: list[str] = []
    if not _keys(d, PLAN_KEYS, "plan", p):
        return p
    for k in ("from_ms", "to_ms", "drift_ms"):
        if not _num(d[k]):
            p.append(f"plan.{k} must be a finite number")
    for k in ("first_au", "n_au", "preroll_au", "bytes", "sample_rate", "channels"):
        if not (isinstance(d[k], int) and not isinstance(d[k], bool) and d[k] >= 0):
            p.append(f"plan.{k} must be a whole number of at least 0")
    if not isinstance(d["notes"], list) or not all(isinstance(n, str) for n in d["notes"]):
        p.append("plan.notes must be a list of strings")
    if d["outside"] is None:
        for k in ("start_ms", "window_start_ms", "end_ms", "ms_per_sample", "stretch"):
            if not _num(d[k]):
                p.append(f"plan.{k} must be a finite number")
        if not (d["n_au"] >= 1 and 0 <= d["preroll_au"] <= 2 and d["bytes"] > 7 * d["n_au"]):
            p.append("plan: n_au >= 1, preroll 0..2, bytes more than the 7-byte headers")
        if d["n_au"] > 0 and _num(d["start_ms"]) and _num(d["end_ms"]) and not d["end_ms"] > d["start_ms"]:
            p.append("plan: end_ms must be after start_ms")
        if _num(d["stretch"]) and not (d["stretch"] > 0 and (d["timing_gap"] or 0.97 <= d["stretch"] <= 1.03)):
            p.append("plan.stretch must be near 1 (a stretch with a gap in its time stamps may be further off)")
    else:
        if d["outside"] not in ("before", "after") or d["n_au"] != 0 or d["bytes"] != 0 or any(d[k] is not None for k in ("start_ms", "window_start_ms", "end_ms", "ms_per_sample", "stretch")):
            p.append("plan: a window outside the sound has outside before/after, n_au 0, bytes 0 and no times")
        if not d["notes"]:
            p.append("plan: a window outside the sound needs a plain note")
    if n_au is not None and d["n_au"] != n_au:
        p.append(f"plan.n_au is {d['n_au']}, expected {n_au}")
    return p


def check_candidate(c, where: str, p: list[str]) -> None:
    if not _keys(c, CANDIDATE_KEYS, where, p):
        return
    for k in ("t_ms", "peak_ms", "over_db", "decay_db", "low_rise_db"):
        if not _num(c[k]):
            p.append(f"{where}.{k} must be a finite number")
    if _num(c["t_ms"]) and _num(c["peak_ms"]) and not 0 <= c["peak_ms"] - c["t_ms"] <= 30:
        p.append(f"{where}: the peak is 0 to 25 ms after the onset")
    if _num(c["over_db"]) and not c["over_db"] >= 15:
        p.append(f"{where}: a candidate stands out by at least 15 dB")
    if _num(c["decay_db"]) and not c["decay_db"] >= 10:
        p.append(f"{where}: a candidate fades by at least 10 dB")
    if c["strength"] not in ("clear", "weak"):
        p.append(f"{where}.strength must be 'clear' or 'weak' (a plain category, never a probability)")
    elif not c["reason"].startswith(c["strength"].capitalize() + ": "):
        p.append(f"{where}.reason must start with the category and say why")
    for k in ("reason", "text"):
        _sentence(c[k], f"{where}.{k}", p)


def check_sound(d, *, n_blocks: int | None = None, piece: int | None = None) -> list[str]:
    p: list[str] = []
    if not _keys(d, SOUND_KEYS, "sound", p):
        return p
    if d["version"] != 1:
        p.append("sound.version must be 1")
    cands = d["candidates"]
    if not isinstance(cands, list):
        return p + ["sound.candidates must be a list"]
    if len(cands) > 30:
        p.append("sound: at most 30 candidates")
    for i, c in enumerate(cands):
        check_candidate(c, f"sound.candidates[{i}]", p)
    times = [c.get("t_ms") for c in cands if isinstance(c, dict)]
    if any(_num(a) and _num(b) and b < a for a, b in zip(times, times[1:])):
        p.append("sound.candidates must be sorted by time")
    if any(_num(a) and _num(b) and b - a < 150 for a, b in zip(times, times[1:])):
        p.append("sound.candidates: two are closer than the merge distance of 150 ms")
    if d["found"] != bool(cands):
        p.append("sound.found must say whether there are candidates")
    if not cands:
        if d["message"] != NO_CLAP or d["confidence"] != "none":
            p.append(f"sound: 'No clap-like sound found' is the result without candidates, with confidence 'none' (got {d['message']!r}, {d['confidence']!r})")
    else:
        best = "clear" if any(isinstance(c, dict) and c.get("strength") == "clear" for c in cands) else "weak"
        if d["confidence"] != best:
            p.append(f"sound.confidence is {d['confidence']!r}, expected {best!r}")
        if not ("may be" in d["message"] and d["message"].endswith(".")):
            p.append("sound.message with candidates must be hedged ('may be')")
    _sentence(d["confidence_reason"], "sound.confidence_reason", p)
    if not (isinstance(d["n_blocks"], int) and d["n_blocks"] >= 10) or (n_blocks is not None and d["n_blocks"] != n_blocks):
        p.append(f"sound.n_blocks is {d['n_blocks']!r}")
    if not (_num(d["block_ms"]) and 4.8 < d["block_ms"] < 5.2):
        p.append("sound.block_ms must be near 4.99")
    if not (isinstance(d["piece"], int) and (piece is None or d["piece"] == piece)):
        p.append(f"sound.piece is {d['piece']!r}")
    cov = d["covered"]
    if not (isinstance(cov, dict) and sorted(cov) == ["from_ms", "to_ms"] and _num(cov["from_ms"]) and _num(cov["to_ms"]) and cov["from_ms"] <= cov["to_ms"]):
        p.append("sound.covered must be {from_ms, to_ms} with from_ms <= to_ms")
    elif cands and not all(isinstance(c, dict) and _num(c.get("t_ms")) and cov["from_ms"] <= c["t_ms"] < cov["to_ms"] for c in cands):
        p.append("sound: every candidate lies in the covered stretch")
    if d["notes"] != [OFFSET_NOTE]:
        p.append("sound.notes must hold the sentence that the audio-to-video offset is not measured")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# the ADTS body of audio.aac, walked frame by frame with its own reader (nothing imported from the program)
# ---------------------------------------------------------------------------------------------------------------------------------
def adts_frames(body: bytes):
    """[(header fields dict, payload bytes)] of an ADTS stream and the number of bytes left over (0 when the stream is whole)."""
    out, pos = [], 0
    while pos + 7 <= len(body):
        h = body[pos:pos + 7]
        if h[0] != 0xFF or (h[1] & 0xF0) != 0xF0:
            break
        v = int.from_bytes(h, "big")                       # 56 bits: sync 12, id 1, layer 2, protection_absent 1, profile 2, freq 4, private 1, channels 3, 4 flag bits, length 13, ...
        fields = {"id": (v >> 43) & 1, "layer": (v >> 41) & 3, "protection_absent": (v >> 40) & 1, "profile": (v >> 38) & 3, "freq": (v >> 34) & 15,
                  "channels": (v >> 30) & 7, "length": (v >> 13) & 0x1FFF, "buffer_fullness": (v >> 2) & 0x7FF, "blocks": v & 3}
        if fields["length"] < 7 or pos + fields["length"] > len(body):
            break
        out.append((fields, body[pos + 7:pos + fields["length"]]))
        pos += fields["length"]
    return out, len(body) - pos


def check_aac_body(body: bytes, *, n_frames: int | None = None, payloads=None, freq_index: int | None = None, channels: int | None = None) -> list[str]:
    p: list[str] = []
    frames, left = adts_frames(body)
    if left:
        p.append(f"the ADTS body has {left} bytes left over after {len(frames)} whole frames")
    if not frames:
        return p + ["the ADTS body holds no frame"]
    for i, (f, _) in enumerate(frames):
        if f["id"] != 0 or f["layer"] != 0 or f["protection_absent"] != 1 or f["profile"] != 1 or f["blocks"] != 0 or f["buffer_fullness"] != 0x7FF:
            p.append(f"frame {i}: not an MPEG-4 AAC-LC ADTS header without CRC ({f})")
            break
        if (freq_index is not None and f["freq"] != freq_index) or (channels is not None and f["channels"] != channels):
            p.append(f"frame {i}: sampling frequency index / channel configuration differ from the recording's")
            break
    if n_frames is not None and len(frames) != n_frames:
        p.append(f"the ADTS body has {len(frames)} frames, expected {n_frames}")
    if payloads is not None and [pl for _, pl in frames] != list(payloads):
        p.append("the payload bytes of the frames are not the stored ones")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# what an answer must not carry; the wording lint
# ---------------------------------------------------------------------------------------------------------------------------------
def check_no_identifiers(data, *, rid: str | None = None, secrets=(), words=()) -> list[str]:
    """Problems when the bytes / text carry a recording id, a UUID, a long hex run, a path or file name, or any of `secrets` / `words` (made-up identifiers of the export)."""
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data)
    p: list[str] = []
    if rid and rid in text:
        p.append("the answer holds the recording id")
    for s in list(secrets) + list(words):
        if s and str(s) in text:
            p.append(f"the answer holds {str(s)[:12]!r}, which identifies the recording")
    for name, rx in (("a UUID", UUID_RE), ("a path or file name", PATH_RE), ("a long hex run", HEXRUN_RE)):
        m = rx.search(text)
        if m:
            p.append(f"the answer holds {name}: {m.group(0)[:40]!r}")
    return p


def check_wording(obj, *, exempt=()) -> list[str]:
    """Banned words everywhere, a hedge in every interpreting sentence (contract.check_wording), and nothing that reads as an accuracy figure, a probability or a claim
    about a person or what was said (BAD_CLAIMS). `exempt`: static caveats that are cut out first."""
    p = contract.check_wording(obj, exempt=exempt)
    for s in contract.strings_of(obj):
        t = s
        for caveat in exempt:
            t = t.replace(caveat, " ")
        m = BAD_CLAIMS.search(t)
        if m:
            p.append(f"{m.group(0)!r} must not appear in what the clap search says: {s[:80]!r}")
    return p
