"""Validators for the shapes of the physiology part of the Statistics tab (gazewake/api_physio.py, physio.py; docs/FEATURES_SPEC.md): the JSON of
api/rec/<rid>/physio/candidates, .../eda and .../ibi, the checks that no answer carries an identifier or a path, and the check that no sentence the feature builds uses a
word it must not use. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises
AssertionError listing them. The expectations are WRITTEN OUT here on purpose (the keys, their order, the parameters), not imported from gazewake, so that a change in the
program is noticed.

BUILT ON MADE-UP FILES: the shapes below were checked against synthetic answers only; no real skin conductance file or file of beat intervals has been seen.

    import contract, contract_physio
    contract.assert_ok(contract_physio.check_candidates(json))
    contract.assert_ok(contract_physio.check_eda(json))
    contract.assert_ok(contract_physio.check_ibi(json))
    contract.assert_ok(contract_physio.check_physio_wording(json))
    contract.assert_ok(contract_physio.check_no_identifiers(text, rids=[...], secrets=[...]))

check_gate_response of tests/contract.py judges the refusals (400 with a sentence and a code; 412 for an unconfirmed unit).
"""
from __future__ import annotations

import re

import contract

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.(?:sqlite|mp4|gpx|csv)\b|export\.zip)")

CANDIDATES_KEYS = ["recording_s", "eda", "ibi", "refused", "alignment", "notes", "limits"]
EDA_CANDIDATE_KEYS = ["track", "label", "unit", "unit_known", "needs_unit_confirmation", "rate_hz", "detection", "inside", "samples_in_recording", "text"]
IBI_CANDIDATE_KEYS = ["track", "label", "unit", "inside", "rows_in_recording", "text"]
REFUSED_KEYS = ["track", "label", "text"]
ALIGNMENT_KEYS = ["source", "shift_s", "sentence"]
LIMITS_KEYS = ["max_samples"]
WINDOW_KEYS = ["t0_ms", "t1_ms", "duration_s"]

EDA_KEYS = ["track", "window", "alignment", "parameters", "samples", "level", "rate", "quality", "detection", "responses", "notes"]
EDA_TRACK_KEYS = ["id", "label", "unit", "unit_confirmed_by_person"]
EDA_PARAMETER_KEYS = ["threshold", "noise_factor", "min_rise_s", "max_rise_s", "smoothing_s", "max_gap_s", "gap_margin_s", "climb_window_s", "fall_fraction", "recovery_search_s",
                      "min_valid_s", "range", "min_rate_hz"]
SAMPLES_KEYS = ["in_stretch", "valid", "not_a_number", "out_of_range", "repeated_time"]
LEVEL_KEYS = ["n", "missing", "mean", "sd", "median", "q1", "q3", "min", "max"]
RATE_KEYS = ["step_s", "hz"]
QUALITY_KEYS = ["valid_s", "span_s", "noise_sd", "floor", "floor_set_by", "dropped_near_gap", "peaks_merged"]
DETECTION_KEYS = ["ran", "code", "reason"]
RESPONSES_KEYS = ["count", "count_is_lower_bound", "per_minute", "per_minute_reason", "amplitude", "rise_s", "half_recovery_s", "events", "events_total", "events_shown"]
SPREAD_KEYS = ["n", "mean", "median", "min", "max"]
EVENT_KEYS = ["onset_s", "peak_s", "amplitude", "rise_s", "half_recovery_s"]

IBI_KEYS = ["track", "window", "alignment", "parameters", "rows", "beats", "dropped", "artefact_share", "covered_s", "pairs", "gates", "measures", "short_window", "convention",
            "notes"]
IBI_TRACK_KEYS = ["id", "label", "unit"]
IBI_PARAMETER_KEYS = ["min_interval_ms", "max_interval_ms", "neighbour_limit", "timing_limit", "pnn_limit_ms", "min_intervals", "min_covered_s", "max_artefact_share",
                      "short_window_s"]
GATES_KEYS = ["ok", "reasons"]
MEASURE_KEYS = ["mean_nn_ms", "mean_heart_rate_per_min", "sdnn_ms", "rmssd_ms", "pnn50_percent"]

# On top of tests/contract.py BANNED_WORDS (feelings, mood, stress, arousal, ...): the words of health, comfort and calm, and the words of a verdict.
EXTRA_BANNED = (
    contract.BannedRule("comfort", r"comfort(?:s|able|ably)?|uncomfortable|discomfort|relax(?:ed|es|ing|ation)?|calm(?:s|ed|er|ness|ing)?",
                        "GazeWake cannot say how comfortable a person was."),
    contract.BannedRule("health", r"health\w*|ill|illness|sick(?:ness)?|disease\w*|patholog\w*|symptoms?|fitness|fit|unwell",
                        "A skin or beat signal is not a statement about a person's health."),
    contract.BannedRule("verdict", r"significan\w*|prov(?:e|es|ed|en|ing)|proof", "These numbers describe a made-up signal; they prove nothing."),
    # the page's own list of forbidden words (statistics_cases.js FORBIDDEN) names the verbal sizes; a sentence of this feature must not use them either
    contract.BannedRule("size", r"small|medium|large", "No verbal size for a number (small, medium, large): the number is shown, and the reader judges."),
)
ALL_BANNED = contract.BANNED_WORDS + EXTRA_BANNED

_num = contract._num
_numnull = contract._numnull


def _keys(d, names, where, p: list[str]) -> bool:
    if not isinstance(d, dict) or list(d) != list(names):
        p.append(f"{where}: needs exactly the keys {list(names)}, got {list(d) if isinstance(d, dict) else type(d).__name__}")
        return False
    return True


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _sentence(x) -> bool:
    return isinstance(x, str) and len(x.split()) >= 3 and x.strip()[-1] in ".!?"


def _sentences(items, where: str, p: list[str], unique: bool = True) -> None:
    if not (isinstance(items, list) and all(_sentence(s) for s in items)):
        p.append(f"{where} must be a list of whole sentences")
    elif unique and len(items) != len(set(items)):
        p.append(f"{where}: the same sentence twice")


def _alignment(a, where: str, p: list[str]) -> None:
    if _keys(a, ALIGNMENT_KEYS, where, p):
        if not (isinstance(a["source"], str) and a["source"] and _num(a["shift_s"]) and _sentence(a["sentence"])):
            p.append(f"{where}: needs a source name, a shift in seconds and a sentence")
        elif a["source"] not in a["sentence"]:
            p.append(f"{where}: the sentence must name the source '{a['source']}'")


def _window(w, where: str, p: list[str]) -> None:
    if _keys(w, WINDOW_KEYS, where, p) and not (_num(w["t0_ms"]) and _num(w["t1_ms"]) and w["t1_ms"] > w["t0_ms"] and _num(w["duration_s"])
                                                 and abs(w["duration_s"] - (w["t1_ms"] - w["t0_ms"]) / 1000.0) < 1e-6):
        p.append(f"{where}: t0_ms < t1_ms and duration_s = their difference in seconds")


def _spread(s, where: str, p: list[str]) -> None:
    if _keys(s, SPREAD_KEYS, where, p):
        if not (_count(s["n"]) and all(_numnull(s[k]) for k in SPREAD_KEYS[1:])):
            p.append(f"{where}: n must be a whole number and the others numbers or null")
        elif s["n"] == 0 and any(s[k] is not None for k in SPREAD_KEYS[1:]):
            p.append(f"{where}: no value (n = 0) but a statistic is given")
        elif None not in (s["min"], s["median"], s["max"]) and not s["min"] <= s["median"] <= s["max"]:
            p.append(f"{where}: min <= median <= max violated")


# ---------------------------------------------------------------------------------------------------------------------------------
def check_candidates(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, CANDIDATES_KEYS, "candidates", p):
        return p
    if not (_num(d["recording_s"]) and d["recording_s"] > 0):
        p.append("candidates.recording_s must be a positive number")
    seen: set[str] = set()
    for kind, names in (("eda", EDA_CANDIDATE_KEYS), ("ibi", IBI_CANDIDATE_KEYS), ("refused", REFUSED_KEYS)):
        if not isinstance(d[kind], list):
            p.append(f"candidates.{kind} must be a list")
            continue
        for i, e in enumerate(d[kind]):
            where = f"candidates.{kind}[{i}]"
            if not _keys(e, names, where, p):
                continue
            if not (isinstance(e["track"], str) and re.fullmatch(r"[a-z0-9_.-]+", e["track"]) and isinstance(e["label"], str) and _sentence(e["text"])):
                p.append(f"{where}: bad track id, label or text")
            if kind != "refused" and e["track"] in seen:
                p.append(f"{where}: the same signal listed twice")
            seen.add(e["track"]) if kind != "refused" else None
            if kind == "eda":
                if not (isinstance(e["unit"], str) and all(isinstance(e[k], bool) for k in ("unit_known", "needs_unit_confirmation", "detection", "inside"))
                        and _numnull(e["rate_hz"]) and _count(e["samples_in_recording"])):
                    p.append(f"{where}: bad unit, flags, rate or count")
                elif e["unit_known"] == e["needs_unit_confirmation"]:
                    p.append(f"{where}: a unit is either known or needs confirmation")
                elif e["detection"] and (not e["inside"] or e["rate_hz"] is None or e["rate_hz"] < 1.9):
                    p.append(f"{where}: detection needs a signal inside the recording at about 2 values per second or more")
            elif kind == "ibi":
                if not (e["unit"] in ("s", "ms") and isinstance(e["inside"], bool) and _count(e["rows_in_recording"])):
                    p.append(f"{where}: bad unit, flag or count")
            if kind != "refused" and e["inside"] is False and "outside this recording" not in e["text"]:
                p.append(f"{where}: a signal outside the recording must say 'outside this recording'")
    if isinstance(d["alignment"], list):
        for i, a in enumerate(d["alignment"]):
            _alignment(a, f"candidates.alignment[{i}]", p)
        if (d["eda"] or d["ibi"]) and not d["alignment"]:
            p.append("candidates.alignment: a listed signal needs the sentence about the shift of its source")
    else:
        p.append("candidates.alignment must be a list")
    _sentences(d["notes"], "candidates.notes", p)
    if (d["eda"] or d["ibi"]) and not d["notes"]:
        p.append("candidates.notes: listed signals need the standing notes")
    if not d["eda"] and not d["ibi"] and d["notes"]:
        p.append("candidates.notes: a dormant answer (nothing listed) carries no notes")
    if _keys(d["limits"], LIMITS_KEYS, "candidates.limits", p) and not _count(d["limits"]["max_samples"]):
        p.append("candidates.limits.max_samples must be a whole number")
    return p


def check_eda(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, EDA_KEYS, "eda", p):
        return p
    t = d["track"]
    if _keys(t, EDA_TRACK_KEYS, "eda.track", p) and not (re.fullmatch(r"[a-z0-9_.-]+", t["id"]) and t["unit"] == "uS" and isinstance(t["unit_confirmed_by_person"], bool)):
        p.append("eda.track: bad id, unit (always uS) or confirmation flag")
    _window(d["window"], "eda.window", p)
    _alignment(d["alignment"], "eda.alignment", p)
    if d["alignment"] and isinstance(d["alignment"], dict) and d["alignment"].get("sentence") not in d["notes"]:
        p.append("eda.notes must carry the sentence about the shift of the source")
    par = d["parameters"]
    if _keys(par, EDA_PARAMETER_KEYS, "eda.parameters", p):
        if not all(_num(par[k]) for k in EDA_PARAMETER_KEYS if k != "range") or not (isinstance(par["range"], list) and len(par["range"]) == 2):
            p.append("eda.parameters: every threshold is a number (the range a pair)")
    s = d["samples"]
    if _keys(s, SAMPLES_KEYS, "eda.samples", p):
        if not all(_count(s[k]) for k in SAMPLES_KEYS) or s["valid"] + s["not_a_number"] + s["out_of_range"] + s["repeated_time"] != s["in_stretch"]:
            p.append("eda.samples: the counts must add up to the samples in the stretch")
    lv = d["level"]
    if _keys(lv, LEVEL_KEYS, "eda.level", p):
        if not (_count(lv["n"]) and _count(lv["missing"]) and all(_numnull(lv[k]) for k in LEVEL_KEYS[2:])):
            p.append("eda.level: n and missing are whole numbers, the rest numbers or null")
        elif lv["n"] == 0 and any(lv[k] is not None for k in LEVEL_KEYS[2:]):
            p.append("eda.level: no value but a statistic")
        elif None not in (lv["q1"], lv["median"], lv["q3"]) and not lv["q1"] <= lv["median"] <= lv["q3"]:
            p.append("eda.level: q1 <= median <= q3 violated")
        if isinstance(s, dict) and lv["n"] != s.get("valid"):
            p.append("eda.level.n must be the number of valid samples")
    if _keys(d["rate"], RATE_KEYS, "eda.rate", p) and not all(_numnull(d["rate"][k]) for k in RATE_KEYS):
        p.append("eda.rate: numbers or null")
    q = d["quality"]
    if _keys(q, QUALITY_KEYS, "eda.quality", p):
        if not (all(_numnull(q[k]) for k in ("valid_s", "span_s", "noise_sd", "floor")) and _count(q["dropped_near_gap"]) and _count(q["peaks_merged"])
                and q["floor_set_by"] in (None, "threshold", "noise")):
            p.append("eda.quality: bad numbers or floor_set_by")
        elif q["floor"] is not None and isinstance(par, dict) and q["floor"] + 1e-12 < max(par.get("threshold", 0), par.get("noise_factor", 0) * (q["noise_sd"] or 0)):
            p.append("eda.quality.floor must be at least the threshold and the noise factor times the noise")
        elif q["valid_s"] is not None and q["span_s"] is not None and q["valid_s"] > q["span_s"] + 1.0:
            p.append("eda.quality: valid time cannot be longer than the span")
    det = d["detection"]
    if _keys(det, DETECTION_KEYS, "eda.detection", p):
        if not isinstance(det["ran"], bool) or (det["ran"] and (det["code"] is not None or det["reason"] is not None)) or \
                (not det["ran"] and not (det["code"] in ("too_slow", "too_few") and _sentence(det["reason"]))):
            p.append("eda.detection: ran, or a code (too_slow, too_few) with a sentence")
        if det["ran"] != (d["responses"] is not None):
            p.append("eda.responses is null exactly when detection did not run")
    r = d["responses"]
    if r is not None and _keys(r, RESPONSES_KEYS, "eda.responses", p):
        if not (_count(r["count"]) and r["count_is_lower_bound"] is True and _numnull(r["per_minute"]) and _count(r["events_total"]) and _count(r["events_shown"])):
            p.append("eda.responses: count, count_is_lower_bound (always true), per_minute, events_total, events_shown")
        elif r["events_total"] != r["count"] or r["events_shown"] != len(r["events"]) or r["events_shown"] > r["events_total"] or r["events_shown"] > 500:
            p.append("eda.responses: events_total is the count; events_shown the list length (at most 500)")
        if (r["per_minute"] is None) != _sentence(r["per_minute_reason"]):
            p.append("eda.responses: a missing rate per minute needs its reason, and only then")
        for k in ("amplitude", "rise_s", "half_recovery_s"):
            _spread(r[k], f"eda.responses.{k}", p)
        last = None
        for i, e in enumerate(r["events"]):
            if not _keys(e, EVENT_KEYS, f"eda.responses.events[{i}]", p):
                continue
            if not (all(_num(e[k]) for k in EVENT_KEYS[:4]) and _numnull(e["half_recovery_s"]) and e["peak_s"] > e["onset_s"] and e["amplitude"] > 0
                    and abs((e["peak_s"] - e["onset_s"]) - e["rise_s"]) < 1e-6):
                p.append(f"eda.responses.events[{i}]: onset < peak, positive amplitude, rise = peak - onset")
            if last is not None and e["onset_s"] < last:
                p.append(f"eda.responses.events[{i}]: events must be in time order")
            last = e["onset_s"]
    _sentences(d["notes"], "eda.notes", p)
    return p


def check_ibi(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, IBI_KEYS, "ibi", p):
        return p
    t = d["track"]
    if _keys(t, IBI_TRACK_KEYS, "ibi.track", p) and not (re.fullmatch(r"[a-z0-9_.-]+", t["id"]) and t["unit"] in ("s", "ms")):
        p.append("ibi.track: bad id or unit")
    _window(d["window"], "ibi.window", p)
    _alignment(d["alignment"], "ibi.alignment", p)
    if isinstance(d["alignment"], dict) and d["alignment"].get("sentence") not in d["notes"]:
        p.append("ibi.notes must carry the sentence about the shift of the source")
    if _keys(d["parameters"], IBI_PARAMETER_KEYS, "ibi.parameters", p) and not all(_num(v) for v in d["parameters"].values()):
        p.append("ibi.parameters: numbers")
    if not all(_count(d[k]) for k in ("rows", "beats", "dropped", "pairs")) or d["beats"] + d["dropped"] != d["rows"] or d["pairs"] >= max(d["beats"], 1):
        p.append("ibi: rows = beats + dropped, and fewer pairs than beats")
    if not (_numnull(d["artefact_share"]) and _numnull(d["covered_s"]) and isinstance(d["short_window"], bool) and d["convention"] in ("previous", "next")):
        p.append("ibi: artefact_share and covered_s numbers, short_window a flag, convention previous or next")
    g = d["gates"]
    if _keys(g, GATES_KEYS, "ibi.gates", p):
        _sentences(g["reasons"], "ibi.gates.reasons", p)
        if not isinstance(g["ok"], bool) or g["ok"] == bool(g["reasons"]) or g["ok"] != (d["measures"] is not None):
            p.append("ibi.gates: ok exactly when there is no reason, and then the measures are given")
    m = d["measures"]
    if m is not None and _keys(m, MEASURE_KEYS, "ibi.measures", p):
        if not all(_numnull(m[k]) for k in MEASURE_KEYS) or (m["pnn50_percent"] is not None and not 0 <= m["pnn50_percent"] <= 100):
            p.append("ibi.measures: numbers, pNN50 between 0 and 100")
        elif m["mean_nn_ms"] and abs(m["mean_heart_rate_per_min"] - 60000.0 / m["mean_nn_ms"]) > 1e-6 * m["mean_heart_rate_per_min"]:
            p.append("ibi.measures: mean heart rate = 60000 / mean NN")
    _sentences(d["notes"], "ibi.notes", p)
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
def sentences_of(d) -> list[str]:
    """The sentences the feature BUILT in an answer of one of the three routes (not the labels of columns, the names of sources or the ids)."""
    out: list[str] = []
    if not isinstance(d, dict):
        return out
    out += [s for s in d.get("notes", []) if isinstance(s, str)]
    for e in d.get("eda", []) + d.get("ibi", []) + d.get("refused", []) if isinstance(d.get("eda"), list) else []:
        out.append(e["text"])
    for a in ([d["alignment"]] if isinstance(d.get("alignment"), dict) else d.get("alignment", [])):
        out.append(a["sentence"])
    det = d.get("detection")
    if isinstance(det, dict) and det.get("reason"):
        out.append(det["reason"])
    r = d.get("responses")
    if isinstance(r, dict) and r.get("per_minute_reason"):
        out.append(r["per_minute_reason"])
    if isinstance(d.get("gates"), dict):
        out += d["gates"]["reasons"]
    if isinstance(d.get("error"), str):
        out.append(d["error"])
    return out


def check_physio_wording(d, *, extra=()) -> list[str]:
    """Banned words (feelings, mood, stress, arousal, comfort, health, verdicts ...) and the hedge rule for every sentence the feature built in `d` (an answer, or a
    refusal {error, code}), with no exemption. `extra`: more sentences to judge."""
    texts = sentences_of(d) + list(extra)
    return contract.check_banned_words(texts, where="physio text", rules=ALL_BANNED) + contract.check_hedged(texts, where="physio text")


def check_no_identifiers(text: str, *, rids=(), secrets=()) -> list[str]:
    """No recording id, UUID, path or identifier-like string of the synthetic export in `text` (an answer as text)."""
    p: list[str] = []
    for rid in rids:
        if rid in text:
            p.append(f"the recording id {rid} is in the answer")
    for secret in secrets:
        if secret and secret in text:
            p.append("an identifier of the synthetic export is in the answer")
    if UUID_RE.search(text):
        p.append("a UUID is in the answer")
    if PATH_RE.search(text):
        p.append(f"a path or file name is in the answer: {PATH_RE.search(text).group(0)!r}")
    return p
