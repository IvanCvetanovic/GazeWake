"""Validators for the shapes of the areas-of-interest feature (gazewake/api_aoi.py, docs/FEATURES_SPEC.md): the JSON of api/rec/<rid>/aoi, of .../aoi/metrics
and .../aoi/heatmap, the file api/rec/<rid>/export/aoi.csv, and the checks that no answer carries an identifier or a path. Pure functions, standard library only;
each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises AssertionError listing them. The expectations are WRITTEN OUT here on
purpose (the keys, their order, the limits, the 28 column names, the block of definitions at the end of the file, the standing sentences), not imported from gazewake, so that a change in the program is noticed.

    import contract, contract_aoi
    contract.assert_ok(contract_aoi.check_aoi_document(json))
    contract.assert_ok(contract_aoi.check_aoi_metrics(json))
    contract.assert_ok(contract_aoi.check_aoi_heatmap(json))
    contract.assert_ok(contract_aoi.check_aoi_csv(raw, n_areas=2))
    contract.assert_ok(contract_aoi.check_no_identifiers(raw, rid=rid, secrets=truth["secrets"]))
    contract.assert_ok(contract_aoi.check_aoi_wording(json))

check_gate_response of tests/contract.py judges the refusals (400 / 409 with a sentence and a code).
"""
from __future__ import annotations

import csv
import io
import math
import re

import contract
import contract_metrics

ISO_LOCAL = contract_metrics.ISO_LOCAL
BAD_WORDS = contract_metrics.BAD_WORDS
ID_RE = re.compile(r"^[a-z0-9]{4,12}$")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|/(?:Users|home|tmp|var|private)/|\.(?:zip|sqlite|mp4)\b)")
LOOKED_AT_RE = re.compile(r"\blook(?:s|ed|ing)?\s+at\b", re.IGNORECASE)
HEX16 = re.compile(r"[0-9a-f]{16}")

LIMITS = {"areas": 30, "points_min": 3, "points_max": 24, "bytes": 900000, "label_chars": 60}
DOCUMENT_KEYS = ["version", "revision", "scene_px", "limits", "areas", "notes"]
METRICS_KEYS = ["window", "scene_px", "gaze", "fixations_in_window", "areas", "notes", "how", "definitions"]
WINDOW_KEYS = ["t0_ms", "t1_ms", "duration_s", "start_local", "end_local"]
AREA_KEYS = ["id", "label", "source", "keyframes", "present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms",
             "fixations_while_present", "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms",
             "visits", "revisits"]
DEFINITION_KEYS = ["keyframes", "present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms", "fixations_while_present",
                   "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits"]
HOW_KEYS = ["hits", "dwell", "fixations"]
HEATMAP_KEYS = ["aoi", "frame", "width_px", "height_px", "bins", "n", "samples_total", "max", "counts", "fixations", "skipped", "note"]
SEGMENT_HEAD = ["segment_id", "segment", "kind", "lane", "note", "start_video_s", "end_video_s", "start_local", "end_local", "duration_s", "window_note"]
CSV_HEAD = SEGMENT_HEAD + ["area_number", "area_label", "present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms",
                           "fixations_while_present", "total_fixations", "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms",
                           "ttff_zero_ms", "visits", "revisits", "row_note"]
BLINK_SENTENCE = "Samples taken during blinks are not counted, even when the yellow dot is inside the outline."
TOO_BIG_SENTENCE = "A value was too large to add up, so one number is left out."
# The label: no control characters, no line / paragraph separators, no characters that change the direction of the text (zero-width joiners ARE allowed)
LABEL_BAD = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
# The block at the end of a file with areas: one blank row, then [name, sentence] rows; the names, in order (written out, not read from the program)
BLOCK_NAMES = ["About these columns", "segment_id to window_note", *CSV_HEAD[11:], "blinks", "picture match"]
CAVEAT_WORDS = ("not yet been checked on real recordings", "may be off")          # the standing caveat must say both; its wording is the program's
ROW_NOTE = 27                                                                    # the index of the last column (the header has 28)
NUMBER_COLUMNS = (11, *range(13, ROW_NOTE))                                      # area_number, then present_s .. revisits (12 is the label)

_num = contract._num
_numnull = contract._numnull


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _keys(d, names, where, p: list[str]) -> bool:
    if not isinstance(d, dict) or list(d) != list(names):
        p.append(f"{where}: needs exactly the keys {list(names)}, got {list(d) if isinstance(d, dict) else type(d).__name__}")
        return False
    return True


def _sentences(items, where: str, p: list[str]) -> None:
    if not (isinstance(items, list) and all(isinstance(s, str) and s.strip() for s in items)):
        p.append(f"{where} must be a list of non-empty sentences")
    elif len(items) != len(set(items)):
        p.append(f"{where}: the same sentence twice")


# ---------------------------------------------------------------------------------------------------------------------------------
# GET / PUT api/rec/<rid>/aoi
# ---------------------------------------------------------------------------------------------------------------------------------
def check_aoi_document(d, scene: tuple[int, int] | None = None) -> list[str]:
    """The JSON of GET and PUT api/rec/<rid>/aoi. `scene`: the recording's picture size, when the test knows it."""
    p: list[str] = []
    if not _keys(d, DOCUMENT_KEYS, "aoi", p):
        return p
    if d["version"] != 1 or isinstance(d["version"], bool):
        p.append("version must be 1")
    if not _count(d["revision"]):
        p.append("revision must be a whole number >= 0")
    sp = d["scene_px"]
    if not (isinstance(sp, list) and len(sp) == 2 and all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in sp)):
        return p + ["scene_px must be [width, height], two positive whole numbers"]
    if scene is not None and tuple(sp) != tuple(scene):
        p.append(f"scene_px {sp} is not the recording's picture size {list(scene)}")
    if d["limits"] != LIMITS:
        p.append(f"limits must be {LIMITS}, got {d['limits']!r}")
    _sentences(d["notes"], "notes", p)
    areas = d["areas"]
    if not isinstance(areas, list) or len(areas) > LIMITS["areas"]:
        return p + [f"areas must be a list of at most {LIMITS['areas']} areas"]
    W, H = sp
    ids = set()
    for i, a in enumerate(areas):
        w = f"areas[{i}]"
        if not _keys(a, ["id", "label", "keyframes"], w, p):
            continue
        if not (isinstance(a["id"], str) and ID_RE.match(a["id"])) or a["id"] in ids:
            p.append(f"{w}.id must be 4 to 12 characters of a-z and 0-9, and unique")
        ids.add(a["id"])
        if not (isinstance(a["label"], str) and len(a["label"]) <= LIMITS["label_chars"] and not LABEL_BAD.search(a["label"])):
            p.append(f"{w}.label must be text of at most {LIMITS['label_chars']} characters without control characters or direction marks")
        kfs = a["keyframes"]
        if not (isinstance(kfs, list) and kfs):
            p.append(f"{w}.keyframes must be a list with at least one keyframe")
            continue
        corners, last = None, None
        for j, k in enumerate(kfs):
            wk = f"{w}.keyframes[{j}]"
            if not _keys(k, ["t_ms", "gap_after", "points"], wk, p):
                continue
            if not _num(k["t_ms"]) or (last is not None and k["t_ms"] <= last):
                p.append(f"{wk}.t_ms must be a finite number, later than the keyframe before")
            last = k["t_ms"] if _num(k["t_ms"]) else last
            if not isinstance(k["gap_after"], bool) or (j == len(kfs) - 1 and k["gap_after"]):
                p.append(f"{wk}.gap_after must be true or false, and false on the last keyframe")
            pts = k["points"]
            if not (isinstance(pts, list) and LIMITS["points_min"] <= len(pts) <= LIMITS["points_max"]):
                p.append(f"{wk}.points must be a list of {LIMITS['points_min']} to {LIMITS['points_max']} corners")
                continue
            corners = len(pts) if corners is None else corners
            if len(pts) != corners:
                p.append(f"{wk}: every keyframe of an area needs the same number of corners")
            for q in pts:
                if not (isinstance(q, list) and len(q) == 2 and all(_num(v) for v in q) and -W <= q[0] <= 2 * W and -H <= q[1] <= 2 * H):
                    p.append(f"{wk}: a corner must be [x, y] within [-{W}, {2 * W}] x [-{H}, {2 * H}]")
                    break
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# GET api/rec/<rid>/aoi/metrics
# ---------------------------------------------------------------------------------------------------------------------------------
def check_aoi_metrics(d) -> list[str]:
    """The JSON of api/rec/<rid>/aoi/metrics."""
    p: list[str] = []
    if not _keys(d, METRICS_KEYS, "aoi metrics", p):
        return p
    w = d["window"]
    if _keys(w, WINDOW_KEYS, "window", p):
        if not (_num(w["t0_ms"]) and _num(w["t1_ms"]) and w["t1_ms"] >= w["t0_ms"] and _num(w["duration_s"]) and w["duration_s"] >= 0):
            p.append("window: t0_ms and t1_ms must be numbers with t1_ms >= t0_ms, duration_s a number >= 0")
        for k in ("start_local", "end_local"):
            if w[k] is not None and not (isinstance(w[k], str) and ISO_LOCAL.match(w[k])):
                p.append(f"window.{k} must be ISO 8601 with a UTC offset (or null)")
    sp = d["scene_px"]
    if not (isinstance(sp, list) and len(sp) == 2 and all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in sp)):
        p.append("scene_px must be [width, height], two positive whole numbers")
    g = d["gaze"]
    if _keys(g, ["samples", "valid"], "gaze", p) and not (_count(g["samples"]) and _count(g["valid"]) and g["valid"] <= g["samples"]):
        p.append("gaze: samples and valid must be counts with valid <= samples")
    if not _count(d["fixations_in_window"]):
        p.append("fixations_in_window must be a count")
    if isinstance(d["areas"], list) and isinstance(g, dict) and isinstance(w, dict):
        for i, a in enumerate(d["areas"]):
            p += _check_area_numbers(a, f"areas[{i}]", d, g, w)
    else:
        p.append("areas must be a list")
    _sentences(d["notes"], "notes", p)
    if isinstance(d["notes"], list):
        if BLINK_SENTENCE not in d["notes"]:
            p.append(f"notes must always hold the blink sentence {BLINK_SENTENCE!r}")
        if not any(all(word in n for word in CAVEAT_WORDS) for n in d["notes"] if isinstance(n, str)):
            p.append(f"notes must always hold the standing caveat (it says {CAVEAT_WORDS})")
    if _keys(d["how"], HOW_KEYS, "how", p) and not all(isinstance(v, str) and v.strip() for v in d["how"].values()):
        p.append("how: every value must be a sentence")
    if _keys(d["definitions"], DEFINITION_KEYS, "definitions", p) and not all(isinstance(v, str) and v.strip() for v in d["definitions"].values()):
        p.append("definitions: every value must be a sentence")
    return p


def _check_area_numbers(a, where: str, d: dict, g: dict, w: dict) -> list[str]:
    p: list[str] = []
    if not _keys(a, AREA_KEYS, where, p):
        return p
    if not (isinstance(a["id"], str) and ID_RE.match(a["id"]) and isinstance(a["label"], str) and a["source"] == "drawn" and _count(a["keyframes"])):
        p.append(f"{where}: id (4 to 12 of a-z0-9), label (text), source ('drawn') and keyframes (count) are needed")
    for k in ("valid_samples_present", "hit_samples", "fixations_while_present", "total_fixations", "visits", "revisits"):
        if not _count(a[k]):
            p.append(f"{where}.{k} must be a count")
            return p
    for k in ("present_s", "dwell_ms"):
        if not (_num(a[k]) and a[k] >= 0):
            p.append(f"{where}.{k} must be a number >= 0")
            return p
    too_big = a["total_fixation_duration_ms"] is None                    # durations too large to add up: the sum and the average are null, and the notes say so
    if too_big:
        if TOO_BIG_SENTENCE not in (d.get("notes") or []):
            p.append(f"{where}.total_fixation_duration_ms may be null only with the sentence {TOO_BIG_SENTENCE!r} in notes")
        if a["total_fixations"] == 0 or a["average_fixation_duration_ms"] is not None:
            p.append(f"{where}: a null total_fixation_duration_ms needs fixations, and a null average_fixation_duration_ms")
    elif not (_num(a["total_fixation_duration_ms"]) and a["total_fixation_duration_ms"] >= 0):
        p.append(f"{where}.total_fixation_duration_ms must be a number >= 0")
        return p
    for k in ("share_of_view_in_area", "gaze_share_fraction", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms"):
        if not _numnull(a[k]):
            p.append(f"{where}.{k} must be a number or null")
            return p
    if not a["hit_samples"] <= a["valid_samples_present"] <= g["valid"]:
        p.append(f"{where}: hit_samples <= valid_samples_present <= gaze.valid is violated")
    if (a["share_of_view_in_area"] is None) != (a["valid_samples_present"] == 0) or (a["share_of_view_in_area"] is not None and not math.isclose(a["share_of_view_in_area"], a["hit_samples"] / a["valid_samples_present"], rel_tol=1e-12)):
        p.append(f"{where}.share_of_view_in_area must be hit_samples / valid_samples_present, null only when valid_samples_present is 0")
    if (a["gaze_share_fraction"] is None) != (g["valid"] == 0) or (a["gaze_share_fraction"] is not None and not math.isclose(a["gaze_share_fraction"], a["hit_samples"] / g["valid"], rel_tol=1e-12)):
        p.append(f"{where}.gaze_share_fraction must be hit_samples / gaze.valid, null only when gaze.valid is 0")
    if a["hit_samples"] == 0 and a["dwell_ms"] != 0:
        p.append(f"{where}: dwell_ms must be 0 when there is no hit")
    if not a["total_fixations"] <= a["fixations_while_present"] <= d["fixations_in_window"]:
        p.append(f"{where}: total_fixations <= fixations_while_present <= fixations_in_window is violated")
    if (a["average_fixation_duration_ms"] is None) != (a["total_fixations"] == 0 or too_big) or (a["time_to_first_fixation_ms"] is None) != (a["total_fixations"] == 0):
        p.append(f"{where}: average_fixation_duration_ms is null exactly when total_fixations is 0 (or the total is null), time_to_first_fixation_ms exactly when total_fixations is 0")
    if a["time_to_first_fixation_ms"] is not None and (a["time_to_first_fixation_ms"] < 0 or a["ttff_zero_ms"] is None):
        p.append(f"{where}: time_to_first_fixation_ms must be >= 0 and needs ttff_zero_ms")
    if a["ttff_zero_ms"] is not None and not w["t0_ms"] <= a["ttff_zero_ms"] <= w["t1_ms"]:
        p.append(f"{where}.ttff_zero_ms must lie inside the stretch")
    if a["revisits"] != max(0, a["visits"] - 1) or a["visits"] > a["total_fixations"] or (a["total_fixations"] > 0) != (a["visits"] > 0):
        p.append(f"{where}: revisits must be max(0, visits - 1), and visits needs fixations (and at most as many visits as fixations)")
    if a["present_s"] > w["duration_s"] + 1e-6:
        p.append(f"{where}.present_s is longer than the stretch")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# GET api/rec/<rid>/aoi/heatmap
# ---------------------------------------------------------------------------------------------------------------------------------
def check_aoi_heatmap(d) -> list[str]:
    """The JSON of api/rec/<rid>/aoi/heatmap: the keys of the gaze map plus the area, the frame ('picture' only) and the count of skipped samples (0)."""
    p: list[str] = []
    if not _keys(d, HEATMAP_KEYS, "aoi heatmap", p):
        return p
    a = d["aoi"]
    if _keys(a, ["id", "label"], "aoi", p) and not (isinstance(a["id"], str) and ID_RE.match(a["id"]) and isinstance(a["label"], str)):
        p.append("aoi: id (4 to 12 of a-z0-9) and label (text) are needed")
    if d["frame"] != "picture":
        p.append("frame must be 'picture' (the box and quad frames are not part of this version)")
    if d["skipped"] != 0 or isinstance(d["skipped"], bool):
        p.append("skipped must be 0")
    gazemap = {k: d[k] for k in ("width_px", "height_px", "bins", "n", "samples_total", "max", "counts", "fixations", "note")}
    return p + contract_metrics.check_gazemap(gazemap)


# ---------------------------------------------------------------------------------------------------------------------------------
# GET api/rec/<rid>/export/aoi.csv
# ---------------------------------------------------------------------------------------------------------------------------------
def _all_rows(raw: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))


def csv_rows(raw: bytes) -> list[list[str]]:
    """The TABLE of aoi.csv: the header and the rows up to the first blank row (the block of definitions that follows it is `csv_block`)."""
    rows = _all_rows(raw)
    return rows[:rows.index([])] if [] in rows else rows


def csv_block(raw: bytes) -> list[list[str]] | None:
    """The block of definitions after the first blank row of aoi.csv ([name, sentence] rows), or None when the file has no blank row."""
    rows = _all_rows(raw)
    return rows[rows.index([]) + 1:] if [] in rows else None


def _check_block(block: list[list[str]]) -> list[str]:
    """The block of definitions that ends a file with areas: [name, sentence] rows in the order of BLOCK_NAMES, every sentence a full sentence."""
    p: list[str] = []
    if [r[0] if r else None for r in block] != BLOCK_NAMES:
        return [f"aoi.csv: the block of definitions must have the rows {BLOCK_NAMES}, got {[r[0] if r else None for r in block]}"]
    for r in block:
        if len(r) != 2 or not r[1].strip().endswith("."):
            p.append(f"aoi.csv: the definition of {r[0]!r} must be one name and one full sentence")
        elif LOOKED_AT_RE.search(r[1]):
            p.append(f"aoi.csv: the definition of {r[0]!r} must not say 'looked at'")
    by_name = {r[0]: r[1] for r in block if len(r) == 2}
    if by_name.get("blinks") != BLINK_SENTENCE:
        p.append(f"aoi.csv: the 'blinks' line of the block must be the blink sentence {BLINK_SENTENCE!r}")
    if not all(word in by_name.get("picture match", "") for word in CAVEAT_WORDS):
        p.append(f"aoi.csv: the 'picture match' line of the block must hold the standing caveat (it says {CAVEAT_WORDS})")
    if "Pupil Cloud" not in by_name.get(BLOCK_NAMES[0], ""):
        p.append("aoi.csv: the first line of the block must say that the file is not a Pupil Cloud export")
    return p


def check_aoi_csv(raw: bytes, *, n_areas: int | None = None, segments_raw: bytes | None = None) -> list[str]:
    """The bytes of aoi.csv. `n_areas`: how many areas the recording has (0 = a header only; each stretch then has that many rows, numbered 1, 2, ...).
    `segments_raw`: the bytes of segments.csv of the SAME recording; the first eleven cells of every row must equal the cells of the row of that stretch there."""
    p: list[str] = []
    if not raw.startswith(b"\xef\xbb\xbf"):
        p.append("aoi.csv must start with a UTF-8 byte-order mark")
    text = raw.decode("utf-8-sig")
    if "\n" in text.replace("\r\n", "") or "\r" in text.replace("\r\n", ""):
        p.append("aoi.csv: line ends must be CRLF")
    rows = _all_rows(raw)
    if not rows or rows[0] != CSV_HEAD:
        return p + [f"aoi.csv: the header must be {CSV_HEAD}; got {rows[0] if rows else None}"]
    after_header = rows[1:]
    block = None
    if [] in after_header:                                   # the first blank row ends the table; the block of definitions follows it
        cut = after_header.index([])
        body, block = after_header[:cut], after_header[cut + 1:]
    else:
        body = after_header
    if n_areas == 0 and (body or block is not None):
        p.append("aoi.csv: a recording without areas gives a header only")
    if n_areas and block is None:
        p.append("aoi.csv: a file with areas must end with a blank row and the block of definitions")
    if block is not None:
        p += _check_block(block)
    seen: list[str] = []
    for i, row in enumerate(body, 2):
        if len(row) != len(CSV_HEAD):
            p.append(f"aoi.csv row {i}: {len(row)} cells, expected {len(CSV_HEAD)}")
            continue
        for j in (5, 6, 9):
            if row[j] != "" and not re.fullmatch(r"-?\d+(\.\d+)?", row[j]):
                p.append(f"aoi.csv row {i}, column {CSV_HEAD[j]}: {row[j]!r} is not a plain number")
        if row[7] != "" and not ISO_LOCAL.match(row[7]):
            p.append(f"aoi.csv row {i}: start_local {row[7]!r} is not ISO 8601 with an offset")
        for j in NUMBER_COLUMNS:
            if row[j] != "" and not re.fullmatch(r"-?\d+(\.\d+)?", row[j]):
                p.append(f"aoi.csv row {i}, column {CSV_HEAD[j]}: {row[j]!r} is not a plain number")
        if not re.fullmatch(r"[1-9]\d*", row[11]):
            p.append(f"aoi.csv row {i}: area_number {row[11]!r} must be a whole number from 1")
        if row[ROW_NOTE] != "" and any(c != "" for c in row[13:ROW_NOTE]) and "0" not in (row[13], row[14]):
            # (present_s or valid_samples_present is 0: the note says why the zeros of the row are not "nothing happened"; any other note stands for empty numbers)
            p.append(f"aoi.csv row {i}: a row with a row_note has empty numbers, or an area that is not in view in the stretch (present_s or valid_samples_present 0)")
        if row[ROW_NOTE] != "" and not row[ROW_NOTE].endswith((".", "!", "?")):
            p.append(f"aoi.csv row {i}: row_note must be a sentence")
        if row[ROW_NOTE] != "" and LOOKED_AT_RE.search(row[ROW_NOTE]):
            p.append(f"aoi.csv row {i}: row_note must not say 'looked at'")
        seen.append(row[0])
    if n_areas:
        by_segment: dict[str, list[list[str]]] = {}
        order: list[str] = []
        for row in body:
            if row[0] not in by_segment:
                order.append(row[0])
            by_segment.setdefault(row[0], []).append(row)
        if [r[0] for r in body] != [s for s in order for _ in by_segment[s]]:
            p.append("aoi.csv: the rows of one stretch must follow each other")
        for sid, group in by_segment.items():
            if [r[11] for r in group] != [str(k) for k in range(1, n_areas + 1)]:
                p.append(f"aoi.csv: stretch {sid!r} must have the areas 1 to {n_areas}, one row each, got {[r[11] for r in group]}")
            if any(r[:11] != group[0][:11] for r in group):
                p.append(f"aoi.csv: the first eleven cells of the rows of stretch {sid!r} must be equal")
    if segments_raw is not None:
        segments = {r[0]: r[:11] for r in csv_rows(segments_raw)[1:]}            # (segments.csv has no blank row)
        if n_areas:
            if list(dict.fromkeys(seen)) != list(segments):
                p.append(f"aoi.csv: the stretches {list(dict.fromkeys(seen))} must be those of segments.csv {list(segments)}, in the same order")
        for i, row in enumerate(body, 2):
            if len(row) == len(CSV_HEAD) and segments.get(row[0]) != row[:11]:
                p.append(f"aoi.csv row {i}: the first eleven cells {row[:11]} differ from segments.csv {segments.get(row[0])}")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# what no answer may hold
# ---------------------------------------------------------------------------------------------------------------------------------
def check_no_identifiers(data, *, rid: str | None = None, secrets=(), words=()) -> list[str]:
    """Problems if `data` (bytes or text of one answer, or its headers as text) holds the recording id of the address (`rid`), any of `secrets` (the ids and names
    the synthetic generator wrote: recording, wearer, device, serial), a UUID, a file path or a file name of the export, or one of `words` (for example a
    key derived from the recording id). It also refuses the sentence 'looked at', and the words of a failed Python (NaN, undefined, Traceback)."""
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data)
    p: list[str] = []
    for what, value in [("the recording id of the address", rid), *[("an identifier of the recording", s) for s in secrets], *[("a word that must not appear", w) for w in words]]:
        if value and str(value) in text:
            p.append(f"the answer holds {what} ({str(value)[:12]}...)")
    if UUID_RE.search(text):
        p.append("the answer holds something shaped like a UUID")
    m = PATH_RE.search(text)
    if m:
        p.append(f"the answer holds something shaped like a file path or file name: {text[max(0, m.start() - 20):m.end() + 20]!r}")
    if LOOKED_AT_RE.search(text):
        p.append("the answer says 'looked at', which a gaze point inside an area does not show")
    p += [f"the answer holds the word {w!r}" for w in BAD_WORDS if re.search(rf"\b{w}\b", text, re.IGNORECASE) and w != "null"]
    return p


def check_aoi_wording(d, *, exempt=()) -> list[str]:
    """The wording lint of tests/contract.py for the computed sentences of a metrics or heat-map answer: its notes (and the note of a heat map). The standing
    sentences are plain statements the program always shows; pass them in `exempt` only if a rule ever has to be waived for one. Labels written by a person are not
    judged: use neutral labels in the test."""
    texts = []
    if isinstance(d, dict):
        texts += list(d.get("notes") or []) if isinstance(d.get("notes"), list) else []
        if isinstance(d.get("note"), str):
            texts.append(d["note"])
    return contract.check_banned_words(texts, where="notes", exempt=exempt) + contract.check_hedged(texts, where="notes", exempt=exempt)
