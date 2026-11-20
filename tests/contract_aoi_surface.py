"""Validators for the imported surfaces (gazewake/aoi_surface.py, gazewake/api_aoi.py, docs/FEATURES_SPEC.md, AOI stage 4): the "imported" block that GET api/rec/<rid>/aoi
gains when a folder `surfaces` lies next to the recording's zip, the answer of GET api/rec/<rid>/aoi/imported, and the refusal of that route when the folder is not there.
Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises AssertionError listing them.

The expectations are WRITTEN OUT here on purpose (the header strings of the tables, the keys and their order, the count names, the standing sentences), not imported from
gazewake, so that a change in the program is noticed. THE HEADER STRINGS ARE ASSUMED: they come from the documentation of Neon Player and Pupil Cloud, not from a real file
(no real file was ever seen). Until somebody shows the first line of one, the strings below are what the tests believe.

    import contract, contract_aoi_surface as cs
    contract.assert_ok(cs.check_document_with_imported(json))       # GET aoi WITH the block
    contract.assert_ok(cs.check_imported_answer(json))              # GET aoi/imported
    contract.assert_ok(cs.check_imported_wording(json))
    contract.assert_ok(contract.check_gate_response(response))      # the refusal without the folder (412 {error, code}); cs.check_dormant_refusal adds "names nothing"
"""
from __future__ import annotations

import math
import re

import contract
import contract_aoi

# ---- the assumed header strings (documentation, not a file)
GAZE_HEADER = ["timestamp [ns]", "gaze position on surface x [normalized]", "gaze position on surface y [normalized]", "gaze detected on surface"]
FIXATION_HEADER = ["start timestamp [ns]", "fixation x [normalized]", "fixation y [normalized]", "fixation detected on surface"]

SUMMARY_KEYS = ["surfaces", "notes"]
SUMMARY_ITEM_KEYS = ["id", "label", "source", "tables"]
ANSWER_KEYS = ["version", "window", "gaze", "fixations_in_window", "surfaces", "parameters", "notes", "how", "definitions"]
GAZE_NUMBERS = ["valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms"]
FIXATION_NUMBERS = ["fixations_while_present", "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits"]
FIELDS = ["stretches_in_view", "present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms", "fixations_while_present",
          "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits"]
SURFACE_KEYS = ["id", "label", "source", "tables", *FIELDS, "files"]
FILE_KEYS = ["rows", "unreadable_rows", "unmatched_rows", "duplicate_rows", "rows_not_counted", "used_rows", "surface_not_found", "off_surface", "outside_range", "on_surface"]
PARAMETER_KEYS = ["tolerance_ms", "presence_gap_ms", "hit_range", "coverage_note_below"]
HOW_KEYS = ["hits", "dwell", "fixations"]
SURFACE_ID = re.compile(r"^surf[0-9]{1,2}$")
# Pieces of the three standing sentences that every answer carries (written out; each one is a plain statement, and the third one says what the module text says: made-up files only)
STANDING_PIECES = (("blinks", "glasses were off", "not counted"), ("takes as given", "does not check", "areas you draw"), ("made-up files only", "not yet seen a real export", "may be wrong"))

_num = contract._num
_numnull = contract._numnull
_count = contract_aoi._count
_keys = contract_aoi._keys
_sentences = contract_aoi._sentences


# ---------------------------------------------------------------------------------------------------------------------------------
# GET api/rec/<rid>/aoi with the block
# ---------------------------------------------------------------------------------------------------------------------------------
def check_imported_summary(d) -> list[str]:
    """The block "imported" of GET aoi: {"surfaces": [{"id", "label", "source": "imported", "tables"}], "notes": [...]}."""
    p: list[str] = []
    if not _keys(d, SUMMARY_KEYS, "imported", p):
        return p
    _sentences(d["notes"], "imported.notes", p)
    if not isinstance(d["surfaces"], list):
        return p + ["imported.surfaces must be a list"]
    ids = []
    for i, s in enumerate(d["surfaces"]):
        w = f"imported.surfaces[{i}]"
        if not _keys(s, SUMMARY_ITEM_KEYS, w, p):
            continue
        p += _check_identity(s, w)
        ids.append(s["id"])
    if len(ids) != len(set(ids)):
        p.append("imported.surfaces: the same id twice")
    return p


def _check_identity(s: dict, w: str) -> list[str]:
    p: list[str] = []
    if not (isinstance(s["id"], str) and SURFACE_ID.match(s["id"])):
        p.append(f"{w}.id must look like surf1 .. surf99")
    if not (isinstance(s["label"], str) and s["label"].strip() and len(s["label"]) <= 60 and not contract_aoi.LABEL_BAD.search(s["label"])):
        p.append(f"{w}.label must be text of 1 to 60 characters without control characters")
    elif contract_aoi.UUID_RE.search(s["label"]) or re.search(r"[0-9a-fA-F]{8,}", s["label"]):
        p.append(f"{w}.label must not look like an identifier")
    if s["source"] != "imported":
        p.append(f"{w}.source must be 'imported'")
    t = s["tables"]
    if not (isinstance(t, list) and t and all(x in ("gaze", "fixations") for x in t) and t == [x for x in ("gaze", "fixations") if x in t]):
        p.append(f"{w}.tables must be ['gaze'], ['fixations'] or ['gaze', 'fixations']")
    return p


def check_document_with_imported(d, scene: tuple[int, int] | None = None) -> list[str]:
    """GET aoi WITH the "imported" block: the rest of the answer is exactly the document of contract_aoi.check_aoi_document (the block is added at the end)."""
    if not isinstance(d, dict) or "imported" not in d:
        return ["the answer has no 'imported' block"]
    if list(d)[-1] != "imported":
        return ["the 'imported' block must come last"]
    rest = {k: v for k, v in d.items() if k != "imported"}
    return contract_aoi.check_aoi_document(rest, scene) + check_imported_summary(d["imported"])


# ---------------------------------------------------------------------------------------------------------------------------------
# GET api/rec/<rid>/aoi/imported
# ---------------------------------------------------------------------------------------------------------------------------------
def check_imported_answer(d) -> list[str]:
    p: list[str] = []
    if not _keys(d, ANSWER_KEYS, "imported answer", p):
        return p
    if d["version"] != 1 or isinstance(d["version"], bool):
        p.append("version must be 1")
    w = d["window"]
    if _keys(w, contract_aoi.WINDOW_KEYS, "window", p):
        if not (_num(w["t0_ms"]) and _num(w["t1_ms"]) and w["t1_ms"] >= w["t0_ms"] and _num(w["duration_s"]) and w["duration_s"] >= 0):
            p.append("window: t0_ms and t1_ms must be numbers with t1_ms >= t0_ms, duration_s a number >= 0")
        for k in ("start_local", "end_local"):
            if w[k] is not None and not (isinstance(w[k], str) and contract_aoi.ISO_LOCAL.match(w[k])):
                p.append(f"window.{k} must be ISO 8601 with a UTC offset (or null)")
    g = d["gaze"]
    if _keys(g, ["samples", "valid"], "gaze", p) and not (_count(g["samples"]) and _count(g["valid"]) and g["valid"] <= g["samples"]):
        p.append("gaze: samples and valid must be counts with valid <= samples")
    if not _count(d["fixations_in_window"]):
        p.append("fixations_in_window must be a count")
    par = d["parameters"]
    if _keys(par, PARAMETER_KEYS, "parameters", p):
        if not (_num(par["tolerance_ms"]) and par["tolerance_ms"] == 1.0):
            p.append("parameters.tolerance_ms must be 1.0")
        if not (_num(par["presence_gap_ms"]) and par["presence_gap_ms"] >= 20.0):
            p.append("parameters.presence_gap_ms must be a number of at least 20")
        if par["hit_range"] != [0.0, 1.0]:
            p.append("parameters.hit_range must be [0.0, 1.0]")
        if not (_num(par["coverage_note_below"]) and par["coverage_note_below"] == 0.9):
            p.append("parameters.coverage_note_below must be 0.9")
    if isinstance(d["surfaces"], list) and isinstance(g, dict) and isinstance(w, dict):
        ids = []
        for i, s in enumerate(d["surfaces"]):
            p += _check_surface(s, f"surfaces[{i}]", d, g, w)
            ids.append(s.get("id") if isinstance(s, dict) else None)
        if len(ids) != len(set(ids)):
            p.append("surfaces: the same id twice")
    else:
        p.append("surfaces must be a list")
    _sentences(d["notes"], "notes", p)
    if isinstance(d["notes"], list):
        for piece in STANDING_PIECES:
            if not any(all(word in n for word in piece) for n in d["notes"] if isinstance(n, str)):
                p.append(f"notes must always hold the standing sentence that says {piece}")
    if _keys(d["how"], HOW_KEYS, "how", p) and not all(isinstance(v, str) and v.strip() for v in d["how"].values()):
        p.append("how: every value must be a sentence")
    if _keys(d["definitions"], FIELDS, "definitions", p) and not all(isinstance(v, str) and v.strip() for v in d["definitions"].values()):
        p.append("definitions: every value must be a sentence")
    return p


def _check_surface(s, where: str, d: dict, g: dict, w: dict) -> list[str]:
    p: list[str] = []
    if not _keys(s, SURFACE_KEYS, where, p):
        return p
    p += _check_identity(s, where)
    if not _count(s["stretches_in_view"]):
        return p + [f"{where}.stretches_in_view must be a count"]
    if not (_num(s["present_s"]) and s["present_s"] >= 0):
        return p + [f"{where}.present_s must be a number >= 0"]
    if s["present_s"] > w["duration_s"] + 1e-6:
        p.append(f"{where}.present_s is longer than the stretch")
    if (s["present_s"] > 0) and s["stretches_in_view"] == 0:
        p.append(f"{where}: time in view without a stretch in view")
    tables = s["tables"] if isinstance(s["tables"], list) else []
    # the files: one block of counts per table, and the rows add up: every readable row is unmatched, a duplicate, not counted or used; the rest is unreadable
    files = s["files"]
    if not (isinstance(files, dict) and list(files) == tables):
        p.append(f"{where}.files must have exactly one block per table, in the order of tables")
    else:
        for kind, counts in files.items():
            wk = f"{where}.files.{kind}"
            if not _keys(counts, FILE_KEYS, wk, p):
                continue
            if not all(_count(counts[k]) for k in FILE_KEYS):
                p.append(f"{wk}: every value must be a count")
                continue
            if counts["rows"] != counts["unreadable_rows"] + counts["unmatched_rows"] + counts["duplicate_rows"] + counts["rows_not_counted"] + counts["used_rows"]:
                p.append(f"{wk}: rows must be unreadable + unmatched + duplicate + not counted + used")
            if counts["used_rows"] != counts["surface_not_found"] + counts["off_surface"] + counts["outside_range"] + counts["on_surface"]:
                p.append(f"{wk}: used_rows must be the four states added up")
            if kind == "fixations" and counts["rows_not_counted"] != 0:
                p.append(f"{wk}: a fixation row is always counted")
    on_gaze = files.get("gaze", {}).get("on_surface") if isinstance(files, dict) and isinstance(files.get("gaze"), dict) else None
    # the numbers that need a table the surface lacks are null; the others are numbers or null by the rules of the drawn areas
    if "gaze" not in tables:
        if any(s[k] is not None for k in GAZE_NUMBERS):
            p.append(f"{where}: without a gaze table the gaze numbers must be null")
    else:
        for k in ("valid_samples_present", "hit_samples"):
            if not _count(s[k]):
                return p + [f"{where}.{k} must be a count"]
        if not _num(s["dwell_ms"]) or s["dwell_ms"] < 0:
            return p + [f"{where}.dwell_ms must be a number >= 0"]
        if not s["hit_samples"] <= s["valid_samples_present"] <= g["valid"]:
            p.append(f"{where}: hit_samples <= valid_samples_present <= gaze.valid is violated")
        if on_gaze is not None and s["hit_samples"] > on_gaze:
            p.append(f"{where}: more hits than rows on the surface")
        if (s["share_of_view_in_area"] is None) != (s["valid_samples_present"] == 0) or (s["share_of_view_in_area"] is not None and not math.isclose(
                s["share_of_view_in_area"], s["hit_samples"] / s["valid_samples_present"], rel_tol=1e-12)):
            p.append(f"{where}.share_of_view_in_area must be hit_samples / valid_samples_present, null only when valid_samples_present is 0")
        if (s["gaze_share_fraction"] is None) != (g["valid"] == 0) or (s["gaze_share_fraction"] is not None and not math.isclose(
                s["gaze_share_fraction"], s["hit_samples"] / g["valid"], rel_tol=1e-12)):
            p.append(f"{where}.gaze_share_fraction must be hit_samples / gaze.valid, null only when gaze.valid is 0")
        if s["hit_samples"] == 0 and s["dwell_ms"] != 0:
            p.append(f"{where}: dwell_ms must be 0 when there is no hit")
    if "fixations" not in tables:
        if any(s[k] is not None for k in FIXATION_NUMBERS):
            p.append(f"{where}: without a fixation table the fixation numbers must be null")
    else:
        for k in ("fixations_while_present", "total_fixations", "visits", "revisits"):
            if not _count(s[k]):
                return p + [f"{where}.{k} must be a count"]
        for k in ("total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms"):
            if not _numnull(s[k]):
                return p + [f"{where}.{k} must be a number or null"]
        if not s["total_fixations"] <= s["fixations_while_present"] <= d["fixations_in_window"]:
            p.append(f"{where}: total_fixations <= fixations_while_present <= fixations_in_window is violated")
        if (s["average_fixation_duration_ms"] is None) != (s["total_fixations"] == 0) or (s["time_to_first_fixation_ms"] is None) != (s["total_fixations"] == 0):
            p.append(f"{where}: average_fixation_duration_ms and time_to_first_fixation_ms are null exactly when total_fixations is 0")
        if s["time_to_first_fixation_ms"] is not None and (s["time_to_first_fixation_ms"] < 0 or s["ttff_zero_ms"] is None):
            p.append(f"{where}: time_to_first_fixation_ms must be >= 0 and needs ttff_zero_ms")
        if s["ttff_zero_ms"] is not None and not w["t0_ms"] <= s["ttff_zero_ms"] <= w["t1_ms"]:
            p.append(f"{where}.ttff_zero_ms must lie inside the stretch")
        if s["revisits"] != max(0, s["visits"] - 1) or s["visits"] > s["total_fixations"] or (s["total_fixations"] > 0) != (s["visits"] > 0):
            p.append(f"{where}: revisits must be max(0, visits - 1), and visits needs fixations (and at most as many visits as fixations)")
        on_fix = files.get("fixations", {}).get("on_surface") if isinstance(files, dict) and isinstance(files.get("fixations"), dict) else None
        if on_fix is not None and s["total_fixations"] > on_fix:
            p.append(f"{where}: more fixations on the surface than rows on the surface")
    return p


def check_imported_wording(d, *, extra=()) -> list[str]:
    """The wording lint of tests/contract.py for every computed sentence of the answer: its notes, the sentences of how and definitions (the labels of surfaces come from a
    person's file names and are not judged: use neutral names in the test). `extra`: more sentences (the notes of GET aoi's block, a refusal ...)."""
    texts = []
    if isinstance(d, dict):
        texts += [n for n in d.get("notes") or [] if isinstance(n, str)]
        texts += [v for v in (d.get("how") or {}).values() if isinstance(v, str)]
        texts += [v for v in (d.get("definitions") or {}).values() if isinstance(v, str)]
    texts += list(extra)
    return contract.check_banned_words(texts, where="imported sentences") + contract.check_hedged(texts, where="imported sentences")


def check_dormant_refusal(status, body) -> list[str]:
    """The answer of GET aoi/imported when there is no folder: a gate refusal (412 and {error, code}) that names nothing of the feature."""
    p = contract.check_gate_refusal(status, body)
    if status != 412:
        p.append(f"the route without a folder must answer 412, got {status}")
    if isinstance(body, dict) and re.search(r"imported|surface", str(body.get("error", "")) + str(body.get("code", "")), re.IGNORECASE):
        p.append("the refusal without a folder must not name the feature")
    return p
