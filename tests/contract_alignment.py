"""Validators for the shapes of the alignment feature (docs/FEATURES_SPEC.md section 3), in the style of tests/contract.py. Pure functions, standard
library only. Each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises AssertionError listing them.

    check_alignment(doc, session_json=None)       GET / PUT api/rec/<rid>/alignment
    check_session_alignment(session_json)          the "alignment" key of api/rec/<rid>/session
"""
from __future__ import annotations

import math

EYE_NAMES = {"eye tracker", "video", "gaze", "pupil", "fixations", "saccades", "blinks", "events"}
MAX_SHIFT_S = 3600


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _offsets_problems(offsets, where: str) -> list[str]:
    if not isinstance(offsets, dict):
        return [f"{where}: offsets_s must be an object"]
    p = []
    if len(offsets) > 40:
        p.append(f"{where}: more than 40 shifts")
    for name, x in offsets.items():
        if not isinstance(name, str) or not name:
            p.append(f"{where}: a source name must be a non-empty string")
        elif name.lower() in EYE_NAMES:
            p.append(f"{where}: '{name}' is on the eye tracker's clock and can never be shifted")
        if not _num(x) or abs(x) > MAX_SHIFT_S:
            p.append(f"{where}: the shift of {name!r} must be a finite number of at most {MAX_SHIFT_S} seconds, got {x!r}")
    return p


def check_alignment(d, session_json: dict | None = None) -> list[str]:
    if not (isinstance(d, dict) and d.get("version") == 1 and isinstance(d.get("revision"), int) and not isinstance(d.get("revision"), bool)
            and d["revision"] >= 0 and isinstance(d.get("offsets_s"), dict) and isinstance(d.get("sources"), list)):
        return ["alignment: needs version 1, revision (int >= 0), offsets_s (object), sources (list)"]
    p = _offsets_problems(d["offsets_s"], "alignment")
    names = []
    for i, s in enumerate(d["sources"]):
        if not (isinstance(s, dict) and isinstance(s.get("source"), str) and isinstance(s.get("label"), str) and s["label"]
                and isinstance(s.get("tracks"), int) and not isinstance(s.get("tracks"), bool) and s["tracks"] >= 0 and isinstance(s.get("note"), str)):
            p.append(f"alignment.sources[{i}]: needs source (str), label (non-empty str), tracks (int >= 0), note (str)")
            continue
        if s["source"].lower() in EYE_NAMES:
            p.append(f"alignment.sources[{i}]: the eye tracker must not be offered")
        names.append(s["source"])
    if len(names) != len(set(names)):
        p.append("alignment.sources: a source is listed twice")
    for name in d["offsets_s"]:
        if name not in names:
            p.append(f"alignment.offsets_s: '{name}' is not one of the sources")
    if session_json is not None and isinstance(session_json.get("tracks"), list):
        have = {t["source"] for t in session_json["tracks"] if t.get("source") != "eye tracker" and t.get("id") != "gps_speed_1hz"}
        if not have <= set(names):
            p.append(f"alignment.sources lacks {sorted(have - set(names))}")
        if session_json.get("route") is not None and "route" not in names:
            p.append("alignment.sources: the session has a route but 'route' is not offered")
    return p


def check_session_alignment(session_json) -> list[str]:
    a = session_json.get("alignment") if isinstance(session_json, dict) else None
    if not (isinstance(a, dict) and isinstance(a.get("revision"), int) and not isinstance(a.get("revision"), bool) and a["revision"] >= 0):
        return ["session.alignment needs revision (int >= 0) and offsets_s"]
    return _offsets_problems(a.get("offsets_s"), "session.alignment")
