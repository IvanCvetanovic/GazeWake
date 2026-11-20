"""Validators for the shapes of the Live feature (gazewake/api_live.py): the answers of api/live/status, poll, sources/<id>/start|stop, record/start|stop, sessions, sessions/<id>
and rebuild, the session summary and the replay information, and the checks that no answer holds a path, an address, a port, a device name or an identifier that came from
live.json or from the disk. Pure functions, standard library only; each `check_*` returns a list of problems (empty = fine); `contract.assert_ok(problems)` raises AssertionError
listing them. The expectations are WRITTEN OUT here on purpose (the keys, the limits, the kinds and what each kind may be called), not imported from gazewake, so that a change in
the program is noticed.

    import contract, contract_live as cl
    contract.assert_ok(cl.check_status(json))
    contract.assert_ok(cl.check_poll(json, {"demo": 2}))
    contract.assert_ok(cl.check_no_leaks(json, secrets=planted))

check_gate_response of tests/contract.py judges the refusals (400 / 409 / 412 with a sentence and a code).

THE HONESTY RULE (check_verification): only the kind "simulated" may say "synthetic" and only a made-up source may say verified; every other kind says "unverified" and
verified false, in every answer that holds a source; and `banner` is a sentence whenever a source is listed.
"""
from __future__ import annotations

import math
import re

import contract

HEX16 = re.compile(r"[0-9a-f]{16}")
SESSION_ID = re.compile(r"[0-9]{8}-[0-9]{6}(?:-(?:[2-9]|[1-9][0-9]))?")
SOURCE_ID = re.compile(r"[a-z][a-z0-9_]{0,23}")
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
MAC_RE = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
IPV4_RE = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9])")
IPV6_RE = re.compile(r"(?<![0-9A-Za-z:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![0-9A-Za-z:])")
ISO_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z")
COM_RE = re.compile(r"\bCOM[0-9]{1,3}\b", re.IGNORECASE)
PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|\\|/(?:Users|home|tmp|var|private|dev|etc|mnt)/|%[A-Za-z]+%)")
BAD_TEXT_RE = re.compile(r"\b(?:nan|undefined|traceback|None)\b|Traceback|Infinity", re.IGNORECASE)
# the names a status answer must never carry as a KEY: the settings of a source in live.json
FORBIDDEN_KEYS = {"host", "port", "address", "port_name", "stream_name", "stream_type", "path", "ip", "settings", "baud", "separator", "profile", "device", "device_name", "mac", "uuid", "folder"}

KINDS = ["simulated", "tcp_lines", "lsl", "pupil_realtime", "serial", "ble"]
STATES = ["idle", "connecting", "connected", "receiving", "stalled", "reconnecting", "stopping", "stopped", "failed"]
CONFIG_STATES = ["missing", "empty", "invalid", "ok"]
TIME_BASES = ["arrival", "device_mapped", "remote_unix"]
GAP_KINDS = ["disconnect", "restart", "stall", "seq_gap", "time_gap"]
RECORDING_STATES = ["recording", "halted"]
SESSION_STATES = ["recording", "closed", "interrupted", "damaged"]
SIGNALS_STATES = ["none", "ready", "failed"]
STOP_REASONS = ["user", "exit", "disk_low", "write_error", "interrupted"]
PROBLEMS = ["refused", "timed_out", "unreachable", "closed", "reset", "lost", "name_not_found", "not_local", "not_set_up", "bad_settings", "unexpected"]
STATUS_KEYS = ["version", "config", "banner", "t0_ns", "now_ms", "sources", "recording", "last_session", "limits"]
CONFIG_KEYS = ["state", "text", "problems"]
SOURCE_KEYS = ["id", "kind", "label", "kind_info", "channels", "rate_hz", "stall_s", "state", "state_text", "running", "run", "attempt", "problem", "last_error", "retry_in_s",
               "silence_s", "measured_hz", "time_basis", "counters", "source_counters", "next_seq", "gaps_next_seq", "capacity", "in_recording"]
KIND_INFO_KEYS = ["kind", "title", "simulated", "verification", "network"]
VERIFICATION_KEYS = ["status", "verified", "text"]
COUNTER_KEYS = ["rows", "repaired", "duplicate", "late", "nonfinite", "rejected", "gaps", "missing"]
CHANNEL_KEYS = ["id", "label", "unit"]
RECORDING_KEYS = ["id", "state", "label", "problem", "started_ms", "elapsed_s", "bytes_saved", "bytes_waiting", "free_mb", "rows_not_saved", "streams", "sources"]
REC_STREAM_KEYS = ["rows", "gaps", "rows_not_saved", "last_ms"]
LIMITS = {"max_sources": 8, "max_channels": 60, "poll_default": 1000, "poll_max": 2000, "poll_values_max": 100000, "poll_streams_max": 8, "gaps_per_poll": 200,
          "poll_interval_ms": 250, "label_max": 60, "disk_start_mb": 500, "disk_stop_mb": 200, "shift_limit_s": 3600, "sessions_listed": 200,
          "flag_bits": {"repaired": 1, "duplicate": 2, "late": 4, "nonfinite": 8}, "gap_kinds": GAP_KINDS}
POLL_KEYS = ["version", "now_ms", "streams", "recording"]
STREAM_KEYS = ["run", "seq0", "next", "n", "dropped_before", "reset", "t_ms", "flags", "v", "gaps", "source", "verification"]
STREAM_GAP_KEYS = ["seq0", "next", "dropped_before", "reset", "items"]
GAP_ITEM_KEYS = ["kind", "t0_ms", "t1_ms", "missing", "text"]
SESSIONS_KEYS = ["version", "sessions", "total", "notes"]
SESSION_ANSWER_KEYS = ["version", "session", "replay"]
REBUILD_KEYS = ["version", "session", "replay", "warnings"]
SOURCE_ANSWER_KEYS = ["version", "source"]
RECORD_START_KEYS = ["version", "recording"]
SUMMARY_KEYS = ["id", "state", "label", "started_ms", "started_utc", "ended_ms", "duration_s", "stopped_reason", "stopped_text", "problem", "recovered", "rebuilds", "maybe_running",
                "heartbeat_age_s", "contains_simulated", "all_simulated", "banner", "signals_state", "drift_ms", "gap_count", "streams", "notes", "app_version"]
SUMMARY_STREAM_KEYS = ["id", "kind", "title", "label", "stem", "simulated", "verification", "time_basis", "rate_hz", "channels", "rows", "exported_rows", "duplicates", "late", "gaps",
                       "gap_kinds", "missing", "parts", "first_ms", "last_ms", "rows_not_saved", "notes"]
REPLAY_KEYS = ["ready", "sources", "shift_limit_s", "how", "notes"]
REPLAY_SOURCE_KEYS = ["source", "label", "simulated", "verification", "parts", "rows", "channels", "files"]
REPLAY_FILE_KEYS = ["name", "group"]

_num = contract._num


def _keys(d, want: list[str], where: str) -> list[str]:
    if not isinstance(d, dict):
        return [f"{where} must be an object"]
    if set(d) != set(want):
        return [f"{where} has the keys {sorted(d)}, expected {sorted(want)}"]
    return []


def _count(x, where: str, lo: int = 0, hi: int | None = None) -> list[str]:
    ok = type(x) is int and x >= lo and (hi is None or x <= hi)
    return [] if ok else [f"{where} must be a whole number >= {lo}: {x!r}"]


def _number(x, where: str, null: bool = False, lo: float = -math.inf) -> list[str]:
    if x is None and null:
        return []
    return [] if _num(x) and x >= lo else [f"{where} must be a finite number{' or null' if null else ''} >= {lo}: {x!r}"]


def _sentence(x, where: str) -> list[str]:
    if not (isinstance(x, str) and x.strip() and x.strip()[-1] in ".!?" and " " in x.strip()):
        return [f"{where} must be a whole sentence: {x!r}"]
    if BAD_TEXT_RE.search(x):
        return [f"{where} holds nan, undefined, None or a traceback: {x[:60]!r}"]
    return []


def _short_sentence(x, where: str) -> list[str]:
    """A sentence that may be a single word ('Stopped.'): the fixed state sentences of the hub."""
    if not (isinstance(x, str) and x.strip() and x.strip()[-1] in ".!?"):
        return [f"{where} must be a sentence that ends with a full stop: {x!r}"]
    return [f"{where} holds nan, undefined, None or a traceback: {x[:60]!r}"] if BAD_TEXT_RE.search(x) else []


def _sentence_or_null(x, where: str) -> list[str]:
    return [] if x is None else _sentence(x, where)


# ---------------------------------------------------------------------------------------------------------------------------------
# honesty
# ---------------------------------------------------------------------------------------------------------------------------------
def check_verification(kind: str, v) -> list[str]:
    """The rule: simulated is 'synthetic' (and may be verified = true, which only means made-up); every other kind is 'unverified' and verified false."""
    p = _keys(v, VERIFICATION_KEYS, f"verification of {kind}")
    if p:
        return p
    if kind == "simulated":
        p += [] if v["status"] == "synthetic" else [f"a simulated source must say 'synthetic', not {v['status']!r}"]
    else:
        p += [] if v["status"] == "unverified" else [f"a source of the kind {kind!r} must say 'unverified', not {v['status']!r}"]
        p += [] if v["verified"] is False else [f"a source of the kind {kind!r} must not be marked verified"]
    if v["status"] not in ("synthetic", "unverified"):
        p.append(f"verification.status must be 'synthetic' or 'unverified' ('checked' does not exist): {v['status']!r}")
    p += [] if isinstance(v["verified"], bool) else ["verified must be true or false"]
    return p + _sentence(v["text"], "verification.text")


# ---------------------------------------------------------------------------------------------------------------------------------
# the status
# ---------------------------------------------------------------------------------------------------------------------------------
def check_source(s) -> list[str]:
    p = _keys(s, SOURCE_KEYS, "a source")
    if p:
        return p
    p += [] if SOURCE_ID.fullmatch(s["id"] or "") else [f"id must look like a source id: {s['id']!r}"]
    p += [] if s["kind"] in KINDS else [f"kind must be one of {KINDS}: {s['kind']!r}"]
    p += [] if isinstance(s["label"], str) and 0 < len(s["label"]) <= 60 else ["label must be text of 1 to 60 characters"]
    info = s["kind_info"]
    p += _keys(info, KIND_INFO_KEYS, "kind_info")
    if isinstance(info, dict) and set(info) == set(KIND_INFO_KEYS):
        p += [] if info["kind"] == s["kind"] else ["kind_info.kind must be the kind"]
        p += [] if info["simulated"] is (s["kind"] == "simulated") else ["kind_info.simulated must be true for simulated and for nothing else"]
        p += check_verification(s["kind"], info["verification"])
        p += [] if isinstance(info["title"], str) and info["title"] else ["kind_info.title must be text"]
        p += _sentence(info["network"], "kind_info.network")
    if not (isinstance(s["channels"], list) and 1 <= len(s["channels"]) <= 60):
        p.append("channels must be a list of 1 to 60")
    else:
        for i, c in enumerate(s["channels"]):
            p += _keys(c, CHANNEL_KEYS, f"channel {i}")
            if isinstance(c, dict) and c.get("id") != f"c{i + 1}":
                p.append(f"channel {i} must have the id c{i + 1}")
    p += _number(s["rate_hz"], "rate_hz", null=True, lo=0) + _number(s["stall_s"], "stall_s", lo=0)
    p += [] if s["state"] in STATES else [f"state must be one of {STATES}: {s['state']!r}"]
    p += _short_sentence(s["state_text"], "state_text")
    p += [] if isinstance(s["running"], bool) and isinstance(s["in_recording"], bool) else ["running and in_recording must be true or false"]
    p += _count(s["run"], "run") + _count(s["attempt"], "attempt")
    p += [] if s["problem"] is None or s["problem"] in PROBLEMS else [f"problem must be null or one of {PROBLEMS}"]
    p += _sentence_or_null(s["last_error"], "last_error")
    if (s["problem"] is None) != (s["last_error"] is None):
        p.append("problem and last_error go together")
    for k in ("retry_in_s", "silence_s", "measured_hz"):
        p += _number(s[k], k, null=True, lo=0)
    p += [] if s["time_basis"] in TIME_BASES else [f"time_basis must be one of {TIME_BASES}"]
    p += _keys(s["counters"], COUNTER_KEYS, "counters")
    if isinstance(s["counters"], dict):
        p += [q for k, v in s["counters"].items() for q in _count(v, f"counters.{k}")]
    p += [] if isinstance(s["source_counters"], dict) and all(type(v) is int for v in s["source_counters"].values()) else ["source_counters must map names to whole numbers"]
    p += _count(s["next_seq"], "next_seq") + _count(s["gaps_next_seq"], "gaps_next_seq") + _count(s["capacity"], "capacity")
    if s["state"] == "idle" and (s["run"] != 0 or s["running"]):
        p.append("a source that was never started has run 0 and does not run")
    return p


def check_recording(r) -> list[str]:
    if r is None:
        return []
    p = _keys(r, RECORDING_KEYS, "recording")
    if p:
        return p
    p += [] if SESSION_ID.fullmatch(r["id"]) else [f"recording.id must be a session id: {r['id']!r}"]
    p += [] if r["state"] in RECORDING_STATES else [f"recording.state must be one of {RECORDING_STATES}: {r['state']!r}"]
    p += [] if isinstance(r["label"], str) and len(r["label"]) <= 60 else ["recording.label must be text of at most 60 characters"]
    p += _sentence_or_null(r["problem"], "recording.problem")
    p += _count(r["started_ms"], "started_ms") + _number(r["elapsed_s"], "elapsed_s", lo=0) + _count(r["bytes_saved"], "bytes_saved") + _count(r["bytes_waiting"], "bytes_waiting")
    p += [] if r["free_mb"] is None or type(r["free_mb"]) is int else ["free_mb must be a whole number or null"]
    p += _count(r["rows_not_saved"], "rows_not_saved")
    if not isinstance(r["streams"], dict):
        p.append("recording.streams must be an object")
    else:
        for sid, st in r["streams"].items():
            p += _keys(st, REC_STREAM_KEYS, f"recording.streams.{sid}")
    p += [] if isinstance(r["sources"], list) and r["sources"] and all(SOURCE_ID.fullmatch(x) for x in r["sources"]) else ["recording.sources must list the ids"]
    if isinstance(r["sources"], list) and isinstance(r["streams"], dict) and sorted(r["sources"]) != sorted(r["streams"]):
        p.append("recording.sources must be the ids of recording.streams")
    return p


def check_status(d, *, config_state: str | None = None, sources: list[str] | None = None) -> list[str]:
    p = _keys(d, STATUS_KEYS, "the status")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += _keys(d["config"], CONFIG_KEYS, "config")
    if isinstance(d["config"], dict) and set(d["config"]) == set(CONFIG_KEYS):
        c = d["config"]
        p += [] if c["state"] in CONFIG_STATES else [f"config.state must be one of {CONFIG_STATES}"]
        p += _sentence(c["text"], "config.text")
        p += [] if isinstance(c["problems"], list) and all(isinstance(x, str) and x.strip().endswith((".", "!", "?")) for x in c["problems"]) else ["config.problems must be sentences"]
        if config_state is not None and c["state"] != config_state:
            p.append(f"config.state is {c['state']!r}, expected {config_state!r}")
        if c["state"] != "ok" and d["sources"]:
            p.append("a config that is not ok lists no source")
        if c["state"] == "ok" and not d["sources"]:
            p.append("a config that is ok lists at least one source")
    p += [] if isinstance(d["t0_ns"], str) and d["t0_ns"].isdigit() else ["t0_ns must be a decimal text"]
    p += _number(d["now_ms"], "now_ms")
    if not isinstance(d["sources"], list):
        return p + ["sources must be a list"]
    ids = []
    for i, s in enumerate(d["sources"]):
        p += [f"source {i}: {x}" for x in check_source(s)]
        ids.append(s.get("id") if isinstance(s, dict) else None)
    if len(set(ids)) != len(ids) or len(ids) > 8:
        p.append("the sources have unique ids, at most 8")
    if sources is not None and ids != sources:
        p.append(f"the sources are {ids}, expected {sources}")
    if d["sources"]:
        p += _sentence(d["banner"], "banner")
    elif d["banner"] is not None:
        p.append("a status without sources has no banner")
    p += check_recording(d["recording"])
    p += [] if d["last_session"] is None or SESSION_ID.fullmatch(str(d["last_session"])) else ["last_session must be null or a session id"]
    if d["limits"] != LIMITS:
        p.append(f"limits must be {LIMITS}, not {d['limits']}")
    return p


def check_source_answer(d, sid: str | None = None) -> list[str]:
    p = _keys(d, SOURCE_ANSWER_KEYS, "the answer about a source")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += check_source(d["source"])
    if sid is not None and isinstance(d["source"], dict) and d["source"].get("id") != sid:
        p.append(f"the answer is about {d['source'].get('id')!r}, not {sid!r}")
    return p


def check_record_start_answer(d) -> list[str]:
    p = _keys(d, RECORD_START_KEYS, "the answer to record/start")
    if p:
        return p
    return p + ([] if d["recording"] is not None else ["a recording that was just started is not null"]) + check_recording(d["recording"])


# ---------------------------------------------------------------------------------------------------------------------------------
# the poll
# ---------------------------------------------------------------------------------------------------------------------------------
def check_stream(sid: str, a, n_channels: int | None = None) -> list[str]:
    p = _keys(a, STREAM_KEYS, f"stream {sid}")
    if p:
        return p
    p += _count(a["run"], "run") + _count(a["seq0"], "seq0") + _count(a["next"], "next") + _count(a["n"], "n") + _count(a["dropped_before"], "dropped_before")
    p += [] if isinstance(a["reset"], bool) else ["reset must be true or false"]
    if not (isinstance(a["t_ms"], list) and isinstance(a["flags"], list) and isinstance(a["v"], list)):
        return p + ["t_ms, flags and v must be lists"]
    n = a["n"]
    if type(n) is int:
        if not (len(a["t_ms"]) == len(a["flags"]) == n):
            p.append(f"t_ms ({len(a['t_ms'])}) and flags ({len(a['flags'])}) must have n = {n} entries")
        if a["next"] != a["seq0"] + n:
            p.append("next must be seq0 + n")
        for c, col in enumerate(a["v"]):
            if not isinstance(col, list) or len(col) != n:
                p.append(f"v[{c}] must be a list of n = {n} numbers")
    if n_channels is not None and len(a["v"]) != n_channels:
        p.append(f"v must hold {n_channels} channels, not {len(a['v'])}")
    if not all(_num(t) for t in a["t_ms"]) or any(b < x for x, b in zip(a["t_ms"], a["t_ms"][1:])):
        p.append("t_ms must be finite numbers that never go back")
    if not all(type(f) is int and 0 <= f < 16 for f in a["flags"]):
        p.append("flags must be whole numbers from 0 to 15")
    if not all(v is None or _num(v) for col in a["v"] if isinstance(col, list) for v in col):
        p.append("v must hold numbers or null")
    if a["reset"] and a["dropped_before"] != 0:
        p.append("a reset read reports no dropped rows")
    g = a["gaps"]
    p += _keys(g, STREAM_GAP_KEYS, f"stream {sid} gaps")
    if isinstance(g, dict) and set(g) == set(STREAM_GAP_KEYS):
        p += _count(g["seq0"], "gaps.seq0") + _count(g["next"], "gaps.next") + _count(g["dropped_before"], "gaps.dropped_before")
        if not isinstance(g["items"], list) or g["next"] != g["seq0"] + len(g["items"]):
            p.append("gaps.next must be gaps.seq0 + the number of items")
        else:
            for i, it in enumerate(g["items"]):
                p += _keys(it, GAP_ITEM_KEYS, f"gap {i}")
                if isinstance(it, dict) and set(it) == set(GAP_ITEM_KEYS):
                    p += [] if it["kind"] in GAP_KINDS else [f"gap {i}: kind must be one of {GAP_KINDS}"]
                    p += [] if _num(it["t0_ms"]) and _num(it["t1_ms"]) and it["t0_ms"] < it["t1_ms"] else [f"gap {i}: t0_ms must be before t1_ms"]
                    p += [] if it["missing"] is None or (type(it["missing"]) is int and it["missing"] >= 0) else [f"gap {i}: missing must be null or a count"]
                    p += _sentence(it["text"], f"gap {i}.text")
    p += check_source(a["source"])
    if isinstance(a["source"], dict) and a["source"].get("id") != sid:
        p.append("the source of a stream must be that stream")
    p += [] if a["verification"] in ("synthetic", "unverified") else ["verification must be 'synthetic' or 'unverified'"]
    if isinstance(a["source"], dict) and isinstance(a["source"].get("kind_info"), dict):
        want = a["source"]["kind_info"].get("verification", {}).get("status")
        if a["verification"] != want:
            p.append("a stream says the same about verification as its source")
    return p


def check_poll(d, channels: dict[str, int] | None = None) -> list[str]:
    """`channels`: {id: number of channels} of the streams that were asked for (and no others may be answered)."""
    p = _keys(d, POLL_KEYS, "the poll answer")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += _number(d["now_ms"], "now_ms") + check_recording(d["recording"])
    if not isinstance(d["streams"], dict):
        return p + ["streams must be an object"]
    if channels is not None and sorted(d["streams"]) != sorted(channels):
        p.append(f"the answer holds {sorted(d['streams'])}, expected {sorted(channels)}")
    for sid, a in d["streams"].items():
        p += check_stream(sid, a, None if channels is None else channels.get(sid))
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# sessions and replay
# ---------------------------------------------------------------------------------------------------------------------------------
def check_summary(s) -> list[str]:
    p = _keys(s, SUMMARY_KEYS, "a session summary")
    if p:
        return p
    p += [] if SESSION_ID.fullmatch(str(s["id"])) else [f"id must be a session id: {s['id']!r}"]
    p += [] if s["state"] in SESSION_STATES else [f"state must be one of {SESSION_STATES}: {s['state']!r}"]
    p += [] if isinstance(s["label"], str) and len(s["label"]) <= 60 else ["label must be text of at most 60 characters"]
    if s["state"] == "damaged":
        return p
    p += _count(s["started_ms"], "started_ms")
    p += [] if s["ended_ms"] is None or type(s["ended_ms"]) is int else ["ended_ms must be null or a whole number"]
    p += _number(s["duration_s"], "duration_s", null=True, lo=0)
    p += [] if s["stopped_reason"] is None or s["stopped_reason"] in STOP_REASONS else [f"stopped_reason must be null or one of {STOP_REASONS}"]
    p += _sentence_or_null(s["stopped_text"], "stopped_text") + _sentence_or_null(s["problem"], "problem")
    p += [] if all(isinstance(s[k], bool) for k in ("recovered", "maybe_running", "contains_simulated", "all_simulated")) else ["recovered, maybe_running, contains_simulated and all_simulated must be true or false"]
    p += _count(s["rebuilds"], "rebuilds") + _count(s["gap_count"], "gap_count")
    p += [] if s["signals_state"] in SIGNALS_STATES else [f"signals_state must be one of {SIGNALS_STATES}"]
    p += [] if isinstance(s["notes"], list) and all(isinstance(n, str) for n in s["notes"]) else ["notes must be sentences"]
    if not isinstance(s["streams"], list):
        return p + ["streams must be a list"]
    kinds = []
    for i, st in enumerate(s["streams"]):
        q = _keys(st, SUMMARY_STREAM_KEYS, f"stream {i}")
        p += q
        if q:
            continue
        kinds.append(st["kind"])
        p += check_verification(st["kind"], st["verification"])
        p += [] if st["simulated"] is (st["kind"] == "simulated") else [f"stream {i}: simulated must be true for simulated and for nothing else"]
        stem = st["stem"]
        want = f"simulated_{st['id']}" if st["kind"] == "simulated" else f"untested_{st['kind']}_{st['id']}"
        p += [] if stem == want else [f"stream {i}: the stem must be {want!r}, not {stem!r}"]
        p += [] if len(stem) <= 40 else [f"stream {i}: the stem {stem!r} is longer than 40 characters"]
    if kinds:
        p += [] if s["banner"] and "not yet tested" in s["banner"].lower() else ["a session of sources has the banner"]
        p += [] if s["contains_simulated"] is any(k == "simulated" for k in kinds) else ["contains_simulated must say whether any source is made-up"]
        p += [] if s["all_simulated"] is all(k == "simulated" for k in kinds) else ["all_simulated must say whether every source is made-up"]
    return p


def check_replay(r, summary=None) -> list[str]:
    p = _keys(r, REPLAY_KEYS, "the replay information")
    if p:
        return p
    p += [] if isinstance(r["ready"], bool) else ["ready must be true or false"]
    p += [] if r["shift_limit_s"] == 3600 else ["shift_limit_s must be 3600"]
    p += _sentence(r["how"], "how")
    p += [] if isinstance(r["notes"], list) and all(isinstance(n, str) for n in r["notes"]) else ["notes must be sentences"]
    if not isinstance(r["sources"], list):
        return p + ["sources must be a list"]
    names = []
    for i, s in enumerate(r["sources"]):
        q = _keys(s, REPLAY_SOURCE_KEYS, f"replay source {i}")
        p += q
        if q:
            continue
        p += [] if s["verification"] in ("synthetic", "unverified") else ["verification must be 'synthetic' or 'unverified'"]
        for j, f in enumerate(s["files"]):
            p += _keys(f, REPLAY_FILE_KEYS, f"replay file {i}.{j}")
            if isinstance(f, dict) and set(f) == set(REPLAY_FILE_KEYS):
                names.append(f["name"])
                if not (re.fullmatch(r"[A-Za-z0-9_]{1,40}\.csv", f["name"]) and f["group"] == "Imported: " + f["name"][:-4]):
                    p.append(f"replay file {f['name']!r}: a plain file name of at most 40 characters before .csv, and the group 'Imported: <name>'")
                if s["simulated"] and "simulated" not in f["group"]:
                    p.append(f"the group of a made-up source says so: {f['group']!r}")
                if not s["simulated"] and "untested" not in f["group"]:
                    p.append(f"the group of a real source says 'untested': {f['group']!r}")
        if len(s["files"]) != (s["parts"] or 0):
            p.append(f"replay source {i}: one file for each part")
    if len(set(names)) != len(names):
        p.append("two files have the same name")
    if r["ready"] is not bool(names):
        p.append("ready is true exactly when a file exists")
    if summary is not None and [s["source"] for s in r["sources"]] != [st["id"] for st in summary["streams"]]:
        p.append("the replay sources are the sources of the session")
    return p


def check_sessions(d) -> list[str]:
    p = _keys(d, SESSIONS_KEYS, "the list of sessions")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    if not isinstance(d["sessions"], list) or len(d["sessions"]) > 200 or d["total"] != len(d["sessions"]):
        return p + ["sessions must be a list of at most 200 and total their number"]
    ids = [s.get("id") for s in d["sessions"] if isinstance(s, dict)]
    if ids != sorted(ids, reverse=True) or len(set(ids)) != len(ids):
        p.append("sessions come newest first, each once")
    for i, s in enumerate(d["sessions"]):
        p += [f"session {i}: {x}" for x in check_summary(s)]
    p += [] if isinstance(d["notes"], list) and all(isinstance(n, str) and n.strip() for n in d["notes"]) else ["notes must be sentences"]
    return p


def check_session_answer(d, *, rebuild: bool = False, record_stop: bool = False) -> list[str]:
    p = _keys(d, REBUILD_KEYS if rebuild else SESSION_ANSWER_KEYS, "the answer about a session")
    if p:
        return p
    p += [] if d["version"] == 1 else ["version must be 1"]
    p += check_summary(d["session"]) + check_replay(d["replay"], d["session"] if isinstance(d["session"], dict) and d["session"].get("state") != "damaged" else None)
    if rebuild:
        p += [] if isinstance(d["warnings"], list) and all(isinstance(w, str) for w in d["warnings"]) else ["warnings must be sentences"]
    if record_stop and isinstance(d["session"], dict) and d["session"].get("state") != "closed":
        p.append("a recording that was stopped is closed")
    return p


# ---------------------------------------------------------------------------------------------------------------------------------
# no identifiers
# ---------------------------------------------------------------------------------------------------------------------------------
def _walk(obj, path="$"):
    """(path, key-or-None, value) for every string and every key of a JSON value."""
    if isinstance(obj, str):
        yield path, None, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield path, k, None
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def check_no_leaks(doc, *, secrets=()) -> list[str]:
    """Problems when an answer (a parsed JSON value) holds a path, an address, a port name, a MAC address, a UUID, a key that names a setting of a source, or one of `secrets` (strings the
    test planted in live.json or on the disk). Labels that the owner typed are not secrets: the test plants other strings."""
    p = []
    for where, key, text in _walk(doc):
        if key is not None:
            if key.lower() in FORBIDDEN_KEYS:
                p.append(f"{where}: the key {key!r} names a setting of a source")
            continue
        flat = ISO_TIME.sub(" ", text)
        for what, rx in (("a path", PATH_RE), ("an IPv4 address", IPV4_RE), ("a MAC address", MAC_RE), ("a UUID", UUID_RE), ("a port name", COM_RE)):
            m = rx.search(flat)
            if m:
                p.append(f"{where}: {what} appears: {m.group(0)!r}")
        for m in IPV6_RE.finditer(flat):
            if "::" in m.group(0) or m.group(0).count(":") >= 5:
                p.append(f"{where}: an IPv6 address appears: {m.group(0)!r}")
        for s in secrets:
            if s and str(s).lower() in text.lower():
                p.append(f"{where}: the planted string {str(s)[:24]!r} appears")
    return p


def check_wording_of(doc) -> list[str]:
    """The wording lint (banned words everywhere; a hedge in every sentence that interprets) over every string of an answer."""
    texts = [t for _, k, t in _walk(doc) if k is None]
    return contract.check_banned_words(texts, where="answer") + contract.check_hedged([t for t in texts if " " in t.strip() and t.strip().endswith((".", "!", "?"))], where="answer")
