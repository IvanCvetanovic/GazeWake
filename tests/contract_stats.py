"""Validators for the shapes of the Statistics feature (gazewake/api_stats.py, api_stats_compare.py, tidy.py; docs/FEATURES_SPEC.md): the JSON of api/rec/<rid>/stats,
api/stats/variables, api/stats/labels and the answer of POST api/stats/compare, and the files tidy_long.csv, walks_wide.csv, codebook.csv and bundle.zip, plus the
checks that no answer carries an identifier or a path and that no computed sentence uses a word the feature must not use. Pure functions, standard library only; each
`check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises AssertionError listing them. The expectations are WRITTEN OUT here on
purpose (the keys, their order, the header lists, the 24 fixed variable names, the twelve statistics of a signal, the 14 area numbers), not imported from gazewake, so
that a change in the program is noticed.

    import contract, contract_stats
    contract.assert_ok(contract_stats.check_stats(json))
    contract.assert_ok(contract_stats.check_compare(json, "groups"))
    contract.assert_ok(contract_stats.check_tables(long_bytes, wide_bytes, codebook_bytes, "csv"))
    contract.assert_ok(contract_stats.check_bundle(zip_bytes))
    contract.assert_ok(contract_stats.check_no_identifiers(text, rids=[...], secrets=truth["secrets"]))
    contract.assert_ok(contract_stats.check_stats_wording(json))

check_gate_response of tests/contract.py judges the refusals (400 with a sentence and a code).
"""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from decimal import Decimal

import contract

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.(?:sqlite|mp4|gpx)\b|export\.zip)")

STATS_KEYS = ["window", "signals", "numbers", "areas", "segments", "notes", "how", "limits"]
WINDOW_KEYS = ["t0_ms", "t1_ms", "duration_s", "start_local", "end_local"]
SIGNAL_KEYS = ["id", "label", "unit", "group", "source", "kind", "n", "missing", "coverage", "mean", "sd", "median", "q1", "q3", "min", "max", "first", "last",
               "mean_weighted_by_time"]
NUMBER_KEYS = ["name", "label", "unit", "group", "value"]
AREA_BLOCK_KEYS = ["number", "label", "values"]
SEGMENTS_KEYS = ["max", "total", "shown", "left_out", "rows"]
SEGMENT_ROW_KEYS = ["segment_id", "label", "kind", "start_video_s", "end_video_s", "duration_s", "flag"]
HOW_KEYS = ["eye", "route", "signals", "spread"]
FIXED_NAMES = ["gaze_samples", "worn_fraction", "valid_fraction", "fixation_count", "fixations_per_min", "fixation_mean_ms", "fixation_median_ms", "saccade_count",
               "saccade_mean_amplitude_deg", "saccade_mean_peak_velocity_px_s", "blink_count", "blinks_per_min", "blink_mean_ms", "pupil_left_mm", "pupil_right_mm",
               "gaze_mean_x_px", "gaze_mean_y_px", "gaze_sd_x_px", "gaze_sd_y_px", "route_fixes", "route_coverage_fraction", "route_distance_m", "route_mean_speed_ms",
               "route_max_speed_ms"]
SIGNAL_SUFFIXES = ["mean", "sd", "median", "q1", "q3", "min", "max", "first", "last", "n", "missing", "coverage"]
AOI_FIELDS = ["present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms", "fixations_while_present", "total_fixations",
              "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits"]
LEFT_OUT = "segments_left_out"

LONG_HEAD = ["walk_key", "walk_no", "walk_label", "group", "segment_id", "segment", "kind", "start_video_s", "end_video_s", "start_local", "duration_s", "area_no", "area",
             "variable", "value", "unit", "flag"]
WIDE_FIXED = ["walk_key", "walk_no", "walk_label", "group", "segment_id", "segment", "kind", "start_video_s", "end_video_s", "start_local", "duration_s", "flag"]
CODEBOOK_HEAD = ["name", "role", "label", "unit", "group", "statistic", "source", "files", "pooling", "definition", "missing", "alignment"]
NUMBER_COLUMNS = ("walk_no", "start_video_s", "end_video_s", "duration_s", "area_no", "value")
FLAG_WORDS = ("point_mark_5s", "window_cut", "outside_recording", "no_walk", "walk_outside_whole_recording", "not_computed", "areas_left_out")
BUNDLE_NAMES = ["README.txt", "tidy_long.csv", "walks_wide.csv", "codebook.csv", "read_in_R.R", "read_in_SPSS.sps"]

COMPARE_KEYS = ["design", "unit", "stretch", "walks", "variables", "holm", "p_values", "intervals", "notes", "warnings", "limits"]
COMPARE_VARIABLE_KEYS = ["variable", "label", "unit", "poolable", "status", "message", "values", "comparison"]
GROUPS_KEYS = ["design", "unit", "n_a", "n_b", "left_out_a", "left_out_b", "a", "b", "difference", "effect", "tier", "floor", "p_floor_max", "p", "p_exact", "p_adjusted",
               "p_label", "splits", "floor_text", "p_text", "p_adjusted_text", "flags", "notes"]
PAIRS_KEYS = ["design", "unit", "n", "left_out", "n_nonzero", "a", "b", "difference", "effect", "tier", "floor", "p_floor_max", "p", "p_exact", "p_adjusted", "p_label",
              "splits", "floor_text", "p_text", "p_adjusted_text", "flags", "notes"]
DESCRIBE_KEYS = ["n", "missing", "coverage", "mean", "sd", "median", "q1", "q3", "min", "max"]
WARNING_CODES = ("repeated_participant", "participant_in_both_groups", "participant_unknown", "same_recording", "walk_failed", "not_poolable", "no_stretch", "overlap")
TIERS = ("values_only", "size_only", "exploratory_p")

# Words the feature never uses in a sentence it builds: no claim of "significance", no proof, no verbal size of an effect, no normality test.
STATS_BANNED = re.compile(r"(?<![A-Za-z])(?:significan\w*|prov(?:e|es|ed|en|ing)|proof|(?:small|medium|large|huge|tiny|negligible)\s+(?:effects?|differences?|sizes?)"
                          r"|normality|shapiro\w*|kolmogorov\w*|normally\s+distributed|no\s+difference\s+(?:was\s+)?found)(?![A-Za-z])", re.IGNORECASE)

_num = contract._num
_numnull = contract._numnull


def _keys(d, names, where, p: list[str]) -> bool:
    if not isinstance(d, dict) or list(d) != list(names):
        p.append(f"{where}: needs exactly the keys {list(names)}, got {list(d) if isinstance(d, dict) else type(d).__name__}")
        return False
    return True


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _sentences(items, where: str, p: list[str]) -> None:
    if not (isinstance(items, list) and all(isinstance(s, str) and s.strip() for s in items)):
        p.append(f"{where} must be a list of non-empty sentences")
    elif len(items) != len(set(items)):
        p.append(f"{where}: the same sentence twice")


# ---------------------------------------------------------------------------------------------------------------------------------
# GET stats, variables, labels
# ---------------------------------------------------------------------------------------------------------------------------------
def check_stats(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, STATS_KEYS, "stats", p):
        return p
    w = d["window"]
    if _keys(w, WINDOW_KEYS, "stats.window", p) and not (_num(w["t0_ms"]) and _num(w["t1_ms"]) and w["t1_ms"] >= w["t0_ms"] and _num(w["duration_s"])):
        p.append("stats.window: t0_ms <= t1_ms and duration_s must be numbers")
    if not isinstance(d["signals"], list):
        p.append("stats.signals must be a list")
    for i, s in enumerate(d["signals"] if isinstance(d["signals"], list) else []):
        where = f"stats.signals[{i}]"
        if not _keys(s, SIGNAL_KEYS, where, p):
            continue
        if not (isinstance(s["id"], str) and re.fullmatch(r"[a-z0-9_.-]+", s["id"])) or s["kind"] not in ("step", "line") or not isinstance(s["mean_weighted_by_time"], bool):
            p.append(f"{where}: bad id, kind or mean_weighted_by_time")
        if not (_count(s["n"]) and _count(s["missing"])):
            p.append(f"{where}: n and missing must be whole numbers >= 0")
        if not all(_numnull(s[k]) for k in SIGNAL_KEYS[8:18]):
            p.append(f"{where}: the numbers must be finite or null")
        if s["coverage"] is not None and not 0 <= s["coverage"] <= 1 + 1e-9:
            p.append(f"{where}: coverage must be between 0 and 1")
        if s["n"] == 0 and any(s[k] is not None for k in ("mean", "sd", "median", "q1", "q3", "min", "max", "first", "last")):
            p.append(f"{where}: no value (n = 0) but a statistic is given")
        if s["n"] and s["sd"] is not None and s["n"] < 2:
            p.append(f"{where}: a spread needs 2 values")
        if None not in (s["q1"], s["median"], s["q3"]) and not s["q1"] <= s["median"] <= s["q3"]:
            p.append(f"{where}: q1 <= median <= q3 violated")
        if None not in (s["min"], s["mean"], s["max"]) and not s["min"] - 1e-9 * (1 + abs(s["min"])) <= s["mean"] <= s["max"] + 1e-9 * (1 + abs(s["max"])):
            p.append(f"{where}: min <= mean <= max violated")
    nums = d["numbers"]
    if not (isinstance(nums, list) and [n.get("name") for n in nums if isinstance(n, dict)] == FIXED_NAMES):
        p.append(f"stats.numbers must be the {len(FIXED_NAMES)} fixed variables in order")
    else:
        for n in nums:
            if _keys(n, NUMBER_KEYS, "stats.numbers[]", p) and not _numnull(n["value"]):
                p.append(f"stats.numbers[{n['name']}]: value must be finite or null")
    for a in d["areas"] if isinstance(d["areas"], list) else p.append("stats.areas must be a list") or []:
        if _keys(a, AREA_BLOCK_KEYS, "stats.areas[]", p):
            if list(a["values"]) != AOI_FIELDS or not all(_numnull(v) for v in a["values"].values()):
                p.append(f"stats.areas[{a['number']}].values must have the {len(AOI_FIELDS)} area numbers in order")
    seg = d["segments"]
    if _keys(seg, SEGMENTS_KEYS, "stats.segments", p):
        if not (_count(seg["max"]) and _count(seg["total"]) and _count(seg["shown"]) and seg["shown"] <= seg["max"] and seg["shown"] == len(seg["rows"])
                and seg["left_out"] == seg["total"] - seg["shown"]):
            p.append("stats.segments: shown <= max, shown = number of rows, left_out = total - shown")
        for r in seg["rows"]:
            _keys(r, SEGMENT_ROW_KEYS, "stats.segments.rows[]", p)
        ids = [r.get("segment_id") for r in seg["rows"] if isinstance(r, dict)]
        if len(set(ids)) != len(ids) or ids[:2] != ["recording", "walk"][:len(ids)]:
            p.append("stats.segments.rows: the recording and the walk come first, ids are unique")
    _sentences(d["notes"], "stats.notes", p)
    _keys(d["how"], HOW_KEYS, "stats.how", p)
    if not isinstance(d["limits"], dict) or d["limits"].get("max_segments") != 200:
        p.append("stats.limits.max_segments must be 200")
    p += check_finite(d, "stats")
    return p


def check_finite(obj, where: str) -> list[str]:
    if isinstance(obj, float):
        return [] if math.isfinite(obj) else [f"{where}: a number is not finite"]
    if isinstance(obj, dict):
        return [x for k, v in obj.items() for x in check_finite(v, f"{where}.{k}")]
    if isinstance(obj, list):
        return [x for i, v in enumerate(obj) for x in check_finite(v, f"{where}[{i}]")]
    return []


def check_variables(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, ["variables", "signal", "limits", "p_values", "intervals", "sentences", "styles", "files"], "variables", p):
        return p
    names = [v.get("name") for v in d["variables"]]
    if names != FIXED_NAMES:
        p.append("variables.variables must be the fixed names in order")
    for v in d["variables"]:
        if not (isinstance(v.get("poolable"), bool) and all(isinstance(v.get(k), str) and v[k] for k in ("label", "pooling", "definition", "group"))):
            p.append(f"variables.variables[{v.get('name')}]: label, group, pooling and definition must be sentences, poolable a bool")
    if d["limits"] != {"max_walks": 40, "max_variables": 12, "max_segments": 200, "max_label_chars": 200}:
        p.append(f"variables.limits: {d['limits']}")
    pv = d["p_values"]
    if not (isinstance(pv, dict) and set(pv) == {"on", "floor_max", "recommended", "ceiling", "label"} and pv["recommended"] == 0.01 and pv["ceiling"] == 0.05
            and pv["label"] == "p (exploratory)" and isinstance(pv["on"], bool) and (pv["floor_max"] is None or 0 <= pv["floor_max"] <= 0.05)):
        p.append(f"variables.p_values: {pv}")
    elif pv["on"] != (pv["floor_max"] is not None and pv["floor_max"] > 0):
        p.append("variables.p_values.on must say whether floor_max is above 0")
    iv = d["intervals"]
    if not (isinstance(iv, dict) and set(iv) == {"cross_checked", "sentence"} and isinstance(iv["cross_checked"], bool) and (iv["sentence"] is None) == iv["cross_checked"]):
        p.append(f"variables.intervals: {iv}")
    if [s.get("id") for s in d["styles"]] != ["csv", "excel_de"] or [f.get("id") for f in d["files"]] != ["tidy_long", "walks_wide", "codebook", "bundle"]:
        p.append("variables.styles / files: ids")
    return p


def check_labels(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, ["labels", "walks_checked", "walks_unavailable", "walks_left_out", "note"], "labels", p):
        return p
    for r in d["labels"]:
        if not (_keys(r, ["label", "walks", "stretches"], "labels[]", p) and isinstance(r["label"], str) and _count(r["walks"]) and _count(r["stretches"])
                and r["walks"] <= r["stretches"]):
            p.append(f"labels[]: {r}")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# POST compare
# ---------------------------------------------------------------------------------------------------------------------------------
def _check_difference(c, where: str) -> list[str]:
    """The difference and its interval: nothing under values_only; with no spread (flag zero_spread) a difference but NO interval, no effect size and no t (a '95 % interval'
    of width 0 would claim a certainty that a few walks cannot give); otherwise an interval [lo, hi] that holds the difference."""
    p: list[str] = []
    diff, eff = c["difference"], c["effect"]
    if not (_keys(diff, ["label", "value", "se", "t", "df", "conf", "ci"], f"{where}.difference", p) and _keys(eff, ["kind", "d", "j", "g", "d_ci", "g_ci"], f"{where}.effect", p)):
        return p
    if diff["label"] != "A minus B":
        p.append(f"{where}.difference: the label must say which way it runs")
    if c["tier"] == "values_only":
        if any(diff[k] is not None for k in ("value", "se", "t", "df", "conf", "ci")) or any(eff[k] is not None for k in ("d", "j", "g", "d_ci", "g_ci")):
            p.append(f"{where}: values_only has no difference, interval or effect size")
        return p
    if diff["value"] is None:
        p.append(f"{where}: a tier above values_only has a difference")
    if "zero_spread" in c["flags"]:
        if diff["ci"] is not None or diff["t"] is not None or any(eff[k] is not None for k in ("d", "g", "d_ci", "g_ci")):
            p.append(f"{where}: no spread, so no interval, no t and no effect size")
    elif diff["ci"] is None:
        p.append(f"{where}: a difference with a spread has an interval")
    elif not (isinstance(diff["ci"], list) and len(diff["ci"]) == 2 and all(_num(x) for x in diff["ci"]) and diff["ci"][0] < diff["ci"][1]):
        p.append(f"{where}: the interval must be two finite numbers, the first below the second: {diff['ci']}")
    elif diff["value"] is not None and not diff["ci"][0] <= diff["value"] <= diff["ci"][1]:
        p.append(f"{where}: the interval {diff['ci']} does not hold the difference {diff['value']}")
    return p


def check_comparison(c, design: str, where: str, *, p_on=None) -> list[str]:
    p: list[str] = []
    if not _keys(c, GROUPS_KEYS if design == "groups" else PAIRS_KEYS, where, p):
        return p
    for k in ("a", "b"):
        _keys(c[k], DESCRIBE_KEYS, f"{where}.{k}", p)
    if c["tier"] not in TIERS or c["unit"] != "walk" or c["design"] != design:
        p.append(f"{where}: tier, unit or design")
    if c["p_label"] != "p (exploratory)":
        p.append(f"{where}: the label of a p-value must be 'p (exploratory)'")
    tier = c["tier"]
    if tier == "values_only":
        if any(c[k] is not None for k in ("floor", "p", "p_exact", "p_adjusted", "floor_text", "p_text", "splits")):
            p.append(f"{where}: values_only has no floor and no p")
    elif tier == "size_only":
        if c["floor"] is None or c["p"] is not None or c["p_text"] is not None:
            p.append(f"{where}: size_only has a floor and no p")
    elif c["p"] is None or c["floor"] is None or c["p_exact"] is None:
        p.append(f"{where}: exploratory_p needs a floor and a p")
    if p_on is False and (c["p"] is not None or tier == "exploratory_p"):
        p.append(f"{where}: p-values are switched off but one is shown")
    if c["floor_text"] is not None and c["p_text"] is not None and Decimal(c["p_text"]) < Decimal(c["floor_text"]):
        p.append(f"{where}: the p shown ({c['p_text']}) is below the floor shown ({c['floor_text']})")
    if c["p_text"] is not None and c["p_adjusted_text"] is not None and Decimal(c["p_adjusted_text"]) < Decimal(c["p_text"]):
        p.append(f"{where}: the adjusted p is below the p")
    if c["p"] is not None and c["floor"] is not None and c["p"] < c["floor"]:
        p.append(f"{where}: p < floor")
    for text in (c["floor_text"], c["p_text"], c["p_adjusted_text"]):
        if text is not None and not re.fullmatch(r"\d+(\.\d+)?", text):
            p.append(f"{where}: a p or floor text must be a plain decimal: {text!r}")
    p += _check_difference(c, where)
    _sentences(c["notes"], f"{where}.notes", p)
    if tier != "values_only" and not c["notes"]:
        p.append(f"{where}: the tier sentence must come first in notes")
    p += check_finite(c, where)
    return p


def check_compare(d, design: str, *, n_walks: int | None = None, n_variables: int | None = None) -> list[str]:
    p: list[str] = []
    if not _keys(d, COMPARE_KEYS + (["csv"] if isinstance(d, dict) and "csv" in d else []), "compare", p):
        return p
    if d["design"] != design or d["unit"] != "walk":
        p.append("compare: design / unit")
    if not (d["stretch"] == {"kind": "walk"} or (isinstance(d["stretch"], dict) and d["stretch"].get("kind") == "label" and isinstance(d["stretch"].get("label"), str))):
        p.append(f"compare.stretch: {d['stretch']}")
    walks = d["walks"]
    if n_walks is not None and len(walks) != n_walks:
        p.append(f"compare.walks: {len(walks)} walks, expected {n_walks}")
    for i, w in enumerate(walks):
        if not (_keys(w, ["slot", "pair", "label", "participant", "stretches", "notes"], f"compare.walks[{i}]", p) and w["slot"] in ("a", "b") and isinstance(w["label"], str)
                and _count(w["stretches"]) and (w["participant"] is None or isinstance(w["participant"], str))):
            p.append(f"compare.walks[{i}]: {w}")
        elif (design == "paired") != isinstance(w["pair"], int):
            p.append(f"compare.walks[{i}]: pair is a number for pairs and null for groups")
    if n_variables is not None and len(d["variables"]) != n_variables:
        p.append(f"compare.variables: {len(d['variables'])}, expected {n_variables}")
    on = d["p_values"].get("on") if isinstance(d["p_values"], dict) else None
    ok = 0
    for i, v in enumerate(d["variables"]):
        where = f"compare.variables[{i}]"
        if not _keys(v, COMPARE_VARIABLE_KEYS, where, p):
            continue
        if v["status"] not in ("ok", "refused", "failed") or not isinstance(v["poolable"], bool):
            p.append(f"{where}: status / poolable")
        if not (isinstance(v["values"], list) and len(v["values"]) == len(walks) and all(_numnull(x) for x in v["values"])):
            p.append(f"{where}: values must be one finite number or null per walk")
        if v["status"] == "ok":
            ok += 1
            if v["message"] is not None:
                p.append(f"{where}: an ok measure has no message")
            p += check_comparison(v["comparison"], design, f"{where}.comparison", p_on=on)
        else:
            if v["comparison"] is not None or not (isinstance(v["message"], str) and v["message"].strip()[-1:] in ".!?"):
                p.append(f"{where}: a refused or failed measure has a sentence and no comparison")
    h = d["holm"]
    if not (isinstance(h, dict) and h == {"method": "Holm", "family_size": ok, "adjusted": ok > 1}):
        p.append(f"compare.holm: {h} for {ok} measures")
    for k in ("on", "floor_max", "recommended", "ceiling", "label"):
        if k not in d["p_values"]:
            p.append(f"compare.p_values lacks {k}")
    iv = d["intervals"]
    if not (isinstance(iv, dict) and (iv["sentence"] is None) == iv["cross_checked"]):
        p.append(f"compare.intervals: {iv}")
    _sentences(d["notes"], "compare.notes", p)
    for i, w in enumerate(d["warnings"]):
        if not (isinstance(w, dict) and list(w) == ["code", "text"] and w["code"] in WARNING_CODES and isinstance(w["text"], str) and w["text"].strip()):
            p.append(f"compare.warnings[{i}]: {w}")
    if d["limits"] != {"max_walks": 40, "max_variables": 12, "max_stretches": 200, "max_label_chars": 200}:
        p.append(f"compare.limits: {d['limits']}")
    p += check_finite(d, "compare")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# the files
# ---------------------------------------------------------------------------------------------------------------------------------
STYLE = {"csv": (",", r"-?\d+(\.\d+)?([eE][+-]?\d+)?"), "excel_de": (";", r"-?\d+(,\d+)?([eE][+-]?\d+)?")}
FORMULA = ("=", "+", "-", "@", "\t", "\r")


def parse_table(data: bytes, style: str, name: str, p: list[str]) -> list[list[str]]:
    if not data.startswith(b"\xef\xbb\xbf"):
        p.append(f"{name}: no UTF-8 byte-order mark")
        return []
    text = data[3:].decode("utf-8")
    outside = re.sub(r'"(?:[^"]|"")*"', "", text, flags=re.DOTALL).replace("\r\n", "")      # a line break INSIDE a quoted cell is the cell's own
    if "\n" in outside or "\r" in outside:
        p.append(f"{name}: line ends must be CRLF")
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=STYLE[style][0]))


def check_table_cells(rows, name: str, style: str, p: list[str], number_columns) -> None:
    """Header row first. A number column holds a plain number or nothing and never an apostrophe; a text column never starts with a formula character."""
    head = rows[0]
    pattern = re.compile(STYLE[style][1])
    for n, row in enumerate(rows[1:], 1):
        if len(row) != len(head):
            p.append(f"{name} row {n}: {len(row)} cells, the header has {len(head)}")
            continue
        for col, cell in zip(head, row):
            if col in number_columns:
                if cell and not pattern.fullmatch(cell):
                    p.append(f"{name} row {n}, {col}: {cell[:30]!r} is not a plain number of the style {style}")
            elif cell[:1] in FORMULA:
                p.append(f"{name} row {n}, {col}: a text cell starts with a formula character: {cell[:30]!r}")


def check_long(data: bytes, style: str = "csv") -> list[str]:
    p: list[str] = []
    rows = parse_table(data, style, "long", p)
    if not rows:
        return p
    if rows[0] != LONG_HEAD:
        return p + [f"long: the header is {rows[0]}"]
    check_table_cells(rows, "long", style, p, NUMBER_COLUMNS)
    i_flag, i_var, i_area_no, i_area = LONG_HEAD.index("flag"), LONG_HEAD.index("variable"), LONG_HEAD.index("area_no"), LONG_HEAD.index("area")
    for n, row in enumerate(rows[1:], 1):
        if len(row) != len(LONG_HEAD):
            continue
        bad = [w for w in row[i_flag].split() if w not in FLAG_WORDS]
        if bad:
            p.append(f"long row {n}: unknown flag words {bad}")
        if not row[i_var]:
            p.append(f"long row {n}: no variable")
        if bool(row[i_area_no]) != row[i_var].startswith("aoi_"):
            p.append(f"long row {n}: area_no is given exactly for the aoi_ variables")
        if row[i_area] and not row[i_area_no]:
            p.append(f"long row {n}: an area name without a number")
    return p


def check_wide(data: bytes, style: str = "csv") -> list[str]:
    p: list[str] = []
    rows = parse_table(data, style, "wide", p)
    if not rows:
        return p
    head = rows[0]
    if head[:len(WIDE_FIXED)] != WIDE_FIXED:
        return p + [f"wide: the header starts with {head[:len(WIDE_FIXED)]}"]
    if head[len(WIDE_FIXED):len(WIDE_FIXED) + len(FIXED_NAMES)] != FIXED_NAMES or head[len(WIDE_FIXED) + len(FIXED_NAMES)] != LEFT_OUT:
        p.append("wide: the fixed variables and segments_left_out come right after the fixed columns")
    if len(set(head)) != len(head):
        p.append("wide: a column name twice")
    if any(len(c) > 32 or not re.fullmatch(r"[a-z][a-z0-9_]*", c) for c in head):
        p.append("wide: every column name must be lower case [a-z0-9_], start with a letter, at most 32 characters")
    if any(c.startswith("aoi_") for c in head):
        p.append("wide: no area-of-interest columns")
    check_table_cells(rows, "wide", style, p, set(head[len(WIDE_FIXED):]) | {"walk_no", "start_video_s", "end_video_s", "duration_s"})
    return p


def check_codebook(data: bytes, style: str = "csv") -> list[str]:
    p: list[str] = []
    rows = parse_table(data, style, "codebook", p)
    if not rows:
        return p
    if rows[0] != CODEBOOK_HEAD:
        return p + [f"codebook: the header is {rows[0]}"]
    names = [r[0] for r in rows[1:]]
    if len(set(names)) != len(names):
        p.append("codebook: a name twice (exactly one row per column and per variable)")
    roles = {r[0]: r[1] for r in rows[1:]}
    if sorted(n for n in names if roles[n] != "measure") != sorted(LONG_HEAD):
        p.append("codebook: one row for every column of the long file that is not a variable")
    for r in rows[1:]:
        if len(r) != len(CODEBOOK_HEAD) or not r[2] or not r[9]:
            p.append(f"codebook row {r[0] if r else '?'}: a label and a definition are needed")
        elif r[1] not in ("identifier", "column", "measure"):
            p.append(f"codebook row {r[0]}: role {r[1]!r}")
        elif r[1] == "measure" and not (r[8] and r[10]):
            p.append(f"codebook row {r[0]}: a measure needs a pooling sentence and a rule for when it is empty")
        if r and r[1] == "measure" and (len(r[0]) > 32 or not re.fullmatch(r"[a-z][a-z0-9_]*", r[0])):
            p.append(f"codebook row {r[0]}: a name must be lower case [a-z0-9_], at most 32 characters")
    walk_key = next((r for r in rows[1:] if r[0] == "walk_key"), None)
    walk_no = next((r for r in rows[1:] if r[0] == "walk_no"), None)
    if not walk_key or "annotation" not in walk_key[9].lower() or "join" not in walk_key[9].lower():
        p.append("codebook: walk_key must explain the stable key (the key of GazeWake's notes file; use it to join)")
    if not walk_no or "not stable" not in walk_no[2].lower() or "changes" not in walk_no[9].lower():
        p.append("codebook: walk_no must be shown as NOT stable")
    return p


def check_tables(long_bytes: bytes, wide_bytes: bytes, codebook_bytes: bytes, style: str = "csv") -> list[str]:
    """Each file on its own, and that the codebook has exactly one row for every variable of the long file and every column of the wide file, and nothing else."""
    p = check_long(long_bytes, style) + check_wide(wide_bytes, style) + check_codebook(codebook_bytes, style)
    if p:
        return p
    long_rows = list(csv.reader(io.StringIO(long_bytes[3:].decode("utf-8"), newline=""), delimiter=STYLE[style][0]))[1:]
    wide_head = next(csv.reader(io.StringIO(wide_bytes[3:].decode("utf-8"), newline=""), delimiter=STYLE[style][0]))
    book = list(csv.reader(io.StringIO(codebook_bytes[3:].decode("utf-8"), newline=""), delimiter=STYLE[style][0]))[1:]
    measures = [r[0] for r in book if r[1] == "measure"]
    in_long = {r[LONG_HEAD.index("variable")] for r in long_rows}
    in_wide = set(wide_head[len(WIDE_FIXED):])
    if set(measures) != in_long | in_wide:
        p.append(f"codebook: the measures {sorted(set(measures) ^ (in_long | in_wide))[:5]} are in the codebook or in the files, not in both")
    for r in book:
        if r[1] == "measure":
            where = {x for x, s in (("long", in_long), ("wide", in_wide)) if r[0] in s}
            if where != {w.strip() for w in r[7].split(",")}:
                p.append(f"codebook row {r[0]}: the column 'files' says {r[7]!r} but the variable is in {sorted(where)}")
    units = {r[0]: r[3] for r in book}
    for r in long_rows:
        if r[LONG_HEAD.index("unit")] != units.get(r[LONG_HEAD.index("variable")]):
            p.append(f"long: the unit of {r[LONG_HEAD.index('variable')]} differs from the codebook")
            break
    return p


def check_bundle(data: bytes) -> list[str]:
    p: list[str] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return ["bundle: not a zip"]
    if zf.testzip() is not None:
        p.append("bundle: testzip found a bad member")
    if [i.filename for i in zf.infolist()] != BUNDLE_NAMES:
        p.append(f"bundle: members {[i.filename for i in zf.infolist()]}")
    for i in zf.infolist():
        if i.date_time != (2000, 1, 1, 0, 0, 0) or i.filename != i.filename.strip() or "/" in i.filename or "\\" in i.filename or ".." in i.filename or i.filename.startswith("."):
            p.append(f"bundle: member {i.filename!r} has a time stamp or a name that is not plain")
    for name in ("read_in_R.R", "read_in_SPSS.sps"):
        if name in zf.namelist() and "NOT TESTED" not in zf.read(name).decode("utf-8")[:600]:
            p.append(f"bundle: {name} must say NOT TESTED at its top")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# identifiers and words
# ---------------------------------------------------------------------------------------------------------------------------------
def check_no_identifiers(text: str, *, rids=(), secrets=(), where: str = "output") -> list[str]:
    """No recording id of the library (`rids`), no identifier-like string that the generator wrote into the export (`secrets`), no UUID and no path or file name."""
    p: list[str] = []
    for rid in rids:
        if rid and rid in text:
            p.append(f"{where}: holds a recording id (rid)")
    for s in secrets:
        if s and str(s) in text:
            p.append(f"{where}: holds the identifier {str(s)[:6]}...")
    m = UUID_RE.search(text)
    if m:
        p.append(f"{where}: holds a UUID {m.group(0)[:9]}...")
    m = PATH_RE.search(text)
    if m:
        p.append(f"{where}: holds a path or file name near {text[max(0, m.start() - 15):m.end() + 15]!r}")
    return p


def check_stats_wording(obj, *, where: str = "output", exempt=(), hedge_exempt=(), hedge: bool = True) -> list[str]:
    """The banned words of tests/contract.py (emotion, feeling, stress ...) and this feature's own (significant, prove, a verbal size of an effect, normality) in every
    string of a JSON value, and a hedge in every sentence that interprets the data. `exempt`: static caveats cut out before the check; `hedge_exempt`: sentences that are
    definitions, not readings of data (cut out of the hedge check only)."""
    texts = contract.strings_of(obj)
    p = contract.check_banned_words(texts, where=where, exempt=exempt)
    for i, t in enumerate(texts):
        m = STATS_BANNED.search(contract._without(t, exempt))
        if m:
            p.append(f"{where}[{i}]: '{m.group(0)}' must not appear in a sentence of this feature: {t[:70]!r}")
    if hedge:
        p += contract.check_hedged(texts, where=where, exempt=tuple(exempt) + tuple(hedge_exempt))
    return p
