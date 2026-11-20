"""Validators for the shape of the answer of the clap search, part 2 (gazewake/api_motion_match.py, gazewake/motion_match.py): the JSON of
POST api/rec/<rid>/clap/match. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises.
The expectations are WRITTEN OUT here on purpose (keys, constants, the rules of the confidence, the sentences that must be there), not imported from gazewake, so that a
change in the program is noticed. The rules are checked against the numbers IN the answer (the shift must be the median of the matched pairs' shifts, 'clear' needs two
pairs that agree, ...), so an answer that contradicts itself fails.

    import contract, contract_motion_match as cm
    contract.assert_ok(cm.check_answer(json))               contract.assert_ok(cm.check_wording(json))
    contract.assert_ok(cm.check_no_identifiers(raw, rid=rid, secrets=secrets, words=[...]))        contract.assert_ok(cm.check_finite(json))

contract.check_gate_response judges the refusals (400 with a sentence and a code); REFUSAL_CODES lists the codes the route may use.
"""
from __future__ import annotations

import math
import statistics

import contract
import contract_clap_sync as cc

OFFSET_NOTE = "Audio-to-video offset of this recording: not measured."
STATIC_NOTE = "This search was built and tested on made-up movement files; it has not yet seen a real one."
ANSWER_KEYS = ["version", "source", "label", "status", "shift_s", "current_shift_s", "alignment_revision", "confidence", "confidence_reason", "text", "resolution_s", "spread_s",
               "tolerance_s", "search_s", "rate_hz", "matched", "alternatives", "motion_events", "tracks", "parameters", "notes"]
MATCHED_KEYS = ["t_video_ms", "t_file_ms", "shift_s", "sound_score", "motion_z"]
ALTERNATIVE_KEYS = ["sounds", "events", "pairs", "rival_shift_s", "runner_up_ratio", "coincidences_expected", "others_near"]
PARAMETER_KEYS = ["min_rate_hz", "gap_factor", "baseline_s", "block_s", "floor_steps", "z_min", "z_cap", "z_full", "min_event_gap_ms", "max_events", "use_sounds", "sound_score_min",
                  "tolerance_min_s", "tolerance_periods", "default_search_s", "max_shift_s", "rival_ratio_min", "coincidence_max", "isolation_pad_s", "isolation_max_share"]
PARAMETER_VALUES = {"min_rate_hz": 8.0, "gap_factor": 3.0, "baseline_s": 15.0, "block_s": 5.0, "floor_steps": 1.0, "z_min": 8.0, "z_cap": 100.0, "z_full": 20.0, "min_event_gap_ms": 300.0,
                    "max_events": 200, "use_sounds": 60, "sound_score_min": 0.3, "tolerance_min_s": 0.15, "tolerance_periods": 3.0, "default_search_s": 180.0, "max_shift_s": 3600.0,
                    "rival_ratio_min": 1.5, "coincidence_max": 0.003, "isolation_pad_s": 5.0, "isolation_max_share": 0.5}
REFUSAL_CODES = {"bad_request", "unknown_field", "missing_field", "bad_source", "unknown_source", "eye_clock", "not_imported", "bad_sounds", "too_many_sounds", "bad_search",
                 "search_too_wide", "bad_tracks", "too_slow", "too_few_values", "unusable_numbers"}
MAX_SHIFT_S = 3600.0

_num = contract._num


def _keys(d, names, where: str, p: list[str]) -> bool:
    if not isinstance(d, dict):
        p.append(f"{where}: not an object")
        return False
    if sorted(d) != sorted(names):
        p.append(f"{where}: keys are {sorted(d)}, expected {sorted(names)}")
        return False
    return True


def check_finite(obj, where: str = "answer") -> list[str]:
    """Every number inside a JSON-like value is finite (a NaN or an infinity would be a 500 on the way out)."""
    if isinstance(obj, bool):
        return []
    if isinstance(obj, float):
        return [] if math.isfinite(obj) else [f"{where} is {obj!r}"]
    if isinstance(obj, dict):
        return [q for k, v in obj.items() for q in check_finite(v, f"{where}.{k}")]
    if isinstance(obj, (list, tuple)):
        return [q for i, v in enumerate(obj) for q in check_finite(v, f"{where}[{i}]")]
    return []


def _sentence(text, where: str, p: list[str]) -> None:
    if not (isinstance(text, str) and text.strip() and text.strip()[-1] in ".!?" and " " in text.strip() and "\n" not in text):
        p.append(f"{where}: must be plain sentences ending in a full stop, got {text!r:.80}")


def check_answer(d, *, source: str | None = None, current_shift_s: float | None = None) -> list[str]:
    p: list[str] = []
    if not _keys(d, ANSWER_KEYS, "answer", p):
        return p
    p += check_finite(d)
    if d["version"] != 1:
        p.append("answer.version must be 1")
    if source is not None and d["source"] != source:
        p.append(f"answer.source is {d['source']!r}")
    if not (isinstance(d["source"], str) and d["source"].startswith("imported: ")):
        p.append("answer.source must be the name of an imported file")
    if not (isinstance(d["label"], str) and d["label"]):
        p.append("answer.label must be text")
    if d["status"] not in ("suggestion", "none"):
        p.append(f"answer.status is {d['status']!r}")
    if d["confidence"] not in ("clear", "unclear", "none"):
        p.append(f"answer.confidence is {d['confidence']!r}")
    if not (_num(d["current_shift_s"]) and (current_shift_s is None or d["current_shift_s"] == current_shift_s)):
        p.append(f"answer.current_shift_s is {d['current_shift_s']!r}")
    if not (isinstance(d["alignment_revision"], int) and not isinstance(d["alignment_revision"], bool) and d["alignment_revision"] >= 0):
        p.append("answer.alignment_revision must be a whole number of at least 0")
    for k in ("resolution_s", "tolerance_s", "search_s", "rate_hz"):
        if not (_num(d[k]) and d[k] > 0):
            p.append(f"answer.{k} must be a positive number")
    if _num(d["resolution_s"]) and not (d["resolution_s"] < 1 and abs(d["resolution_s"] * 100 - round(d["resolution_s"] * 100)) < 1e-6):
        p.append("answer.resolution_s is what the method can resolve, in whole hundredths of a second")
    if _num(d["tolerance_s"]) and d["tolerance_s"] < 0.15:
        p.append("answer.tolerance_s is at least 0.15 s")
    if _num(d["search_s"]) and d["search_s"] > MAX_SHIFT_S:
        p.append("answer.search_s is at most 3600")
    if _num(d["rate_hz"]) and d["rate_hz"] < 8:
        p.append("answer.rate_hz: a source slower than 8 Hz is refused, never answered")
    # ---- parameters, notes, sentences
    if _keys(d["parameters"], PARAMETER_KEYS, "answer.parameters", p) and d["parameters"] != PARAMETER_VALUES:
        p.append(f"answer.parameters differ from the documented ones: {d['parameters']}")
    if d["notes"] != [OFFSET_NOTE, STATIC_NOTE]:
        p.append("answer.notes must say that the audio-to-video offset is not measured and that the search was built on made-up files")
    for k in ("confidence_reason", "text"):
        _sentence(d[k], f"answer.{k}", p)
    if not (isinstance(d["tracks"], list) and d["tracks"] and all(isinstance(t, dict) and sorted(t) == ["id", "label"] and all(isinstance(v, str) for v in t.values()) for t in d["tracks"])):
        p.append("answer.tracks must list the signals that were read, as {id, label}")
    # ---- alternatives
    alt = d["alternatives"]
    if _keys(alt, ALTERNATIVE_KEYS, "answer.alternatives", p):
        for k in ("sounds", "events", "pairs", "others_near"):
            if not (isinstance(alt[k], int) and not isinstance(alt[k], bool) and alt[k] >= 0):
                p.append(f"answer.alternatives.{k} must be a whole number of at least 0")
        for k in ("rival_shift_s", "runner_up_ratio"):
            if alt[k] is not None and not _num(alt[k]):
                p.append(f"answer.alternatives.{k} must be a number or null")
        if not (_num(alt["coincidences_expected"]) and alt["coincidences_expected"] >= 0):
            p.append("answer.alternatives.coincidences_expected must be a number of at least 0")
    # ---- the events shown
    ev = d["motion_events"]
    if not (isinstance(ev, list) and len(ev) <= 10):
        p.append("answer.motion_events: at most 10")
    else:
        for i, e in enumerate(ev):
            if _keys(e, ["t_file_ms", "z"], f"answer.motion_events[{i}]", p) and not (_num(e["t_file_ms"]) and _num(e["z"]) and 8 <= e["z"] <= 100):
                p.append(f"answer.motion_events[{i}]: z is a number from 8 to 100")
    # ---- the two kinds of answer
    m = d["matched"]
    if d["status"] == "none":
        if d["shift_s"] is not None or d["spread_s"] is not None or m or d["confidence"] != "none":
            p.append("a 'none' answer has no shift, no spread, no matched pairs and confidence 'none'")
        return p
    if d["confidence"] == "none" or not _num(d["shift_s"]) or not _num(d["spread_s"]) or not isinstance(m, list) or not m:
        return p + ["a 'suggestion' needs a shift, a spread, matched pairs and a confidence of clear or unclear"]
    if abs(d["shift_s"]) > MAX_SHIFT_S:
        p.append("a shift above 3600 s is never proposed")
    shifts = []
    for i, pair in enumerate(m):
        if _keys(pair, MATCHED_KEYS, f"answer.matched[{i}]", p):
            if not all(_num(pair[k]) for k in MATCHED_KEYS):
                p.append(f"answer.matched[{i}]: every value must be a finite number")
            elif not (0.3 <= pair["sound_score"] <= 1.0 and 8 <= pair["motion_z"] <= 100):
                p.append(f"answer.matched[{i}]: sound_score 0.3 to 1, motion_z 8 to 100")
            else:
                shifts.append(pair["shift_s"])
                if abs((pair["t_video_ms"] - pair["t_file_ms"]) / 1000.0 - pair["shift_s"]) > 0.0006:
                    p.append(f"answer.matched[{i}].shift_s is not the video time minus the file time")
    if len(shifts) == len(m):
        if abs(statistics.median(shifts) - d["shift_s"]) > 0.0051:
            p.append(f"answer.shift_s {d['shift_s']} is not the median ({statistics.median(shifts)}) of the shifts of the matched pairs")
        if abs((max(shifts) - min(shifts)) - d["spread_s"]) > 0.0021:
            p.append("answer.spread_s is not the largest minus the smallest shift of the matched pairs")
        # the rules of the confidence, written out
        ratio, expected = alt.get("runner_up_ratio") if isinstance(alt, dict) else None, alt.get("coincidences_expected") if isinstance(alt, dict) else None
        if d["confidence"] == "clear":
            if len(m) < 2:
                p.append("'clear' needs at least two matched pairs: one pair can always be a coincidence")
            if d["spread_s"] > d["tolerance_s"] + 1e-9:
                p.append("'clear' needs the matched pairs to agree within the tolerance")
            if ratio is not None and len(m) == 2:
                p.append("'clear' with two pairs needs that no other shift fits two pairs as well")
            if ratio is not None and ratio < 1.5:
                p.append("'clear' needs the best fit to score at least 1.5 times any other fit with as many pairs, more than 2 tolerances away")
            if _num(expected) and expected >= 0.003:
                p.append("'clear' needs a fit that would be expected by coincidence less than 0.003 times")
            if isinstance(alt, dict) and isinstance(alt.get("others_near"), int) and alt["others_near"] > 0.5 * len(m):
                p.append("'clear' needs little else around the match: at most half as many other sounds and movements within 5 seconds of it as there are matched pairs")
        if not d["confidence_reason"].startswith(d["confidence"].capitalize() + ": "):
            p.append("answer.confidence_reason must start with the category and say why")
    if "about" not in d["text"] or "Suggested shift: " not in d["text"]:
        p.append("answer.text must carry the suggested shift and the resolution, hedged ('about')")
    if "If these are the same claps" not in d["text"]:
        p.append("answer.text must be conditional ('If these are the same claps ...')")
    return p


def check_wording(obj) -> list[str]:
    """Banned words everywhere, a hedge in every interpreting sentence, and nothing that reads as an error bar, a probability or a claim about a person (the clap search's rules)."""
    return cc.check_wording(obj)


def check_no_identifiers(data, *, rid: str | None = None, secrets=(), words=()) -> list[str]:
    return cc.check_no_identifiers(data, rid=rid, secrets=secrets, words=words)
