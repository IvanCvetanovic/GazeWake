"""The files of the Stimulus feature (gazewake/stimulus_store.py): the run store (run_<id>.json, numbered parts, finish, list, a damaged file set aside) and the link of a
recording to a run (stimulus_<key>.json). No server here (tests/test_stimulus_routes.py has that); a made-up run, in the presenter's wire format, goes through a RunStore
in a throw-away folder. Synthetic data only: no recording, no real run log, nothing below the pilot folder.

Every expectation is worked out in this file from the fixtures by hand (the order of the records, the counts, the sizes, which file names exist). The pure part (what a record
is, what a study is, the mapping onto a recording) is judged in tests/test_stimulus.py and is only USED here.

THE CHECKS CAN FAIL: the central checks (chk_*) are run on the real module and then on mutated copies of its source (never the real file), each of which must fail the check
named for it (class Mutations).
Run:  python -I -B -X utf8 tests/test_stimulus_store.py
"""
import ast
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))                         # the isolated mode (-I) does not add the repository to the import path
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
from gazewake import annotations, stimulus, stimulus_store as S  # noqa: E402

NS = 1_000_000_000
START = 1_700_000_000 * NS                            # a made-up recording start: 2023-11-14T22:13:20Z
SOURCE = (ROOT / "gazewake" / "stimulus_store.py").read_text(encoding="utf-8")
FLAGS = ["frame_gap_gt_1p5x", "page_hidden", "clock_step", "video_frames_missed", "decode_late", "refresh_changed", "short_one_frame", "frame_count_differs"]
VIDEO = {"callbacks": 90, "first_media_time_s": 0.0, "last_media_time_s": 3.0, "first_presented_frames": 1, "last_presented_frames": 90, "missed_total": 3, "events_logged": 3,
         "events_dropped": 0, "first_now_perf_ms": 9500.1, "first_presentation_perf_ms": 9510.2, "first_expected_display_perf_ms": 9516.9}


# ---------------------------------------------------------------------------------------------------------------------------------
# made-up logs in the presenter's wire format (written here, not taken from the program under test)
# ---------------------------------------------------------------------------------------------------------------------------------
def display(**over):
    d = {"refresh_interval_ms": 16.667, "refresh_estimate_callbacks": 60, "window_width_px": 1280, "window_height_px": 720, "screen_width_px": 1920, "screen_height_px": 1080,
         "device_pixel_ratio": 1, "fullscreen": True, "browser": "Edge 130", "os": "Windows"}
    d.update(over)
    return d


def header(**over):
    study = {"version": 1, "title": "T", "order": "fixed", "seed": 1, "blank_ms": 500, "fixation_ms": 0, "flash": True,
             "items": [{"id": "S01", "kind": "text", "text": "Hello", "duration_ms": 1000}, {"id": "S02", "kind": "colour", "colour": "#ff0000", "duration_ms": 500},
                       {"id": "S03", "kind": "image", "file": "a.png", "until": "key"}, {"id": "S04", "kind": "video", "file": "c.mp4", "until": "end"}]}
    h = {"format": 1, "wording": "callbacks logged, gaps flagged", "study": study, "plan": {"order_ids": ["S01", "S02", "S03", "S04"], "stimuli": 4, "steps": 13},
         "label": "P07", "display": display(), "time_origin_wall_ns": str(START), "started_perf_ms": 0.5}
    h.update(over)
    return h


def on(step, id_, kind, frame, raf, **more):
    return {"type": "on", "step": step, "id": id_, "kind": kind, "frame_no": frame, "raf_perf_ms": raf, **more}


def off(step, id_, frame, raf, **more):
    return {"type": "off", "step": step, "id": id_, "frame_no": frame, "raf_perf_ms": raf, "action": "timeout", "flags": [], **more}


def clock(perf, wall):
    return {"type": "clock", "read_perf_ms": perf, "read_wall_ns": str(wall), "step_ms": None}


def events():
    """16 records in the order the page wrote them: a clock reading, the start flash, four stimuli (S02 carries one flag), the end flash, two more readings, the end."""
    return [clock(1000.0, START + 2 * NS),
            {"type": "refresh", "raf_perf_ms": 1100.0, "interval_ms": 16.667, "gaps_used": 60, "min_gap_ms": 16.6, "max_gap_ms": 16.7, "reason": "warmup"},
            on(1, "FLASH_START", "flash", 10, 1500.0, planned_frames=4), off(1, "FLASH_START", 14, 1566.667, planned_frames=4, actual_frames=4),
            on(3, "S01", "text", 300, 5000.0, planned_frames=60), off(3, "S01", 360, 6000.0, planned_frames=60, actual_frames=60),
            on(5, "S02", "colour", 390, 6500.0, planned_frames=30), off(5, "S02", 420, 7000.0, planned_frames=30, actual_frames=30, flags=["frame_gap_gt_1p5x"], max_gap_ms=41.5),
            on(7, "S03", "image", 450, 7500.5, until="key"), off(7, "S03", 540, 9000.25, actual_frames=90, action="advance"),
            on(9, "S04", "video", 570, 9500.0, until="end"), off(9, "S04", 660, 12500.0, actual_frames=180, action="ended", video=VIDEO),
            on(12, "FLASH_END", "flash", 900, 13000.0, planned_frames=4), off(12, "FLASH_END", 904, 13066.667, planned_frames=4, actual_frames=4),
            clock(31000.25, START + 32_000_250_000 + 4_000_000), {"type": "end", "outcome": "complete", "ended_perf_ms": 61100.0}]


CUTS = (6, 10, None)                                  # the three parts of events(): [0:6], [6:10], [10:]


def parts_of(evs=None, cuts=CUTS):
    evs = events() if evs is None else evs
    out, a = [], 0
    for n, b in enumerate(cuts):
        out.append({"n": n, "events": evs[a:b]})
        a = b if b is not None else len(evs)
    return out


def compact(obj) -> int:
    """The size of the compact UTF-8 JSON of obj: the test's own count, apart from the program's."""
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def big_run(n_items: int, *, all_flags: bool = True):
    """(header, events) of a run of n_items text stimuli, each with every flag and a video summary (the worst the page can write per stimulus), in the presenter's wire format."""
    items = [{"id": f"S{i:04d}", "kind": "text", "text": "word " * 4, "duration_ms": 100} for i in range(n_items)]
    study = {"version": 1, "title": "Big", "order": "fixed", "seed": 1, "blank_ms": 0, "fixation_ms": 0, "flash": False, "items": items}
    evs = [clock(10.0, START)]
    perf = 100.0
    for i in range(n_items):
        sid = f"S{i:04d}"
        evs.append(on(i + 1, sid, "text", 10 * i, perf, dom_perf_ms=perf + 0.2, dom_wall_ns=str(START + int(perf * 1e6) // 1_000_000 * 1_000_000), planned_frames=6))
        evs.append(off(i + 1, sid, 10 * i + 6, perf + 100.0, dom_perf_ms=perf + 100.2, dom_wall_ns=str(START + int(perf * 1e6) // 1_000_000 * 1_000_000 + 100_000_000),
                       next_raf_perf_ms=perf + 116.7, planned_frames=6, actual_frames=6, actual_duration_ms=100.0, action_perf_ms=perf + 100.0, max_gap_ms=41.5, hidden_ms=0,
                       flags=list(FLAGS) if all_flags else [], video=dict(VIDEO) if all_flags else None))
        perf += 150.0
    evs.append({"type": "end", "outcome": "complete", "ended_perf_ms": perf})
    h = header(study=study, plan={"order_ids": [it["id"] for it in items], "stimuli": n_items, "steps": 2 * n_items})
    return h, evs


def cut_into_parts(evs, per_part: int):
    return [{"n": n, "events": evs[a:a + per_part]} for n, a in enumerate(range(0, len(evs), per_part))]


def clean_events(evs):
    return stimulus.validate_events(evs)


@contextlib.contextmanager
def store_in_temp(M=S):
    with tempfile.TemporaryDirectory(prefix="gw stimulus store ", ignore_cleanup_errors=True) as tmp:
        yield M.RunStore(Path(tmp) / "stimulus"), Path(tmp) / "stimulus"


def forget(st) -> None:
    """What another window of the program that rewrites a file leaves behind for THIS store: nothing it can see without looking. A store keeps the runs it parsed and the lines of
    the list it worked out (a line is kept for the file time and size the folder showed); a test that tampers with a file at once, within one tick of the file clock and at the same
    size, must make the store look again."""
    st._cache.clear()
    st._entries.clear()


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def fingerprint(path: Path):
    st = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), st.st_mtime_ns, st.st_size


def refusal(fn, *args, **kw):
    """(code, status, sentence) of the Refused that fn raises (a failure of the test when it raises none, or another kind)."""
    try:
        fn(*args, **kw)
    except Exception as e:                                          # noqa: BLE001 - by name: a mutated copy of the module has a Refused class of its own
        if type(e).__name__ == "Refused" and hasattr(e, "status") and hasattr(e, "code"):
            return e.code, e.status, str(e)
        raise
    raise AssertionError("no Refused was raised")


def stim_code(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except stimulus.StimulusError as e:
        return e.code
    raise AssertionError("no StimulusError was raised")


def saved_run(store, evs=None, cuts=CUTS, h=None):
    """create + every part + finish; -> run id."""
    evs = events() if evs is None else evs
    run_id = store.create(header() if h is None else h)["run_id"]
    for p in parts_of(evs, cuts):
        store.put_part(run_id, p["n"], p)
    store.finish(run_id, len(cuts), len(evs))
    return run_id


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks (each takes the module, so that a mutated copy can be put to the same test)
# ---------------------------------------------------------------------------------------------------------------------------------
def chk_order_of_parts(M):
    """Parts that arrive in the wrong order make the log in the order of their NUMBERS."""
    with store_in_temp(M) as (st, _):
        run_id = st.create(header())["run_id"]
        for p in reversed(parts_of()):
            st.put_part(run_id, p["n"], p)
        st.finish(run_id, 3, 16)
        got = st.run(run_id)["events"]
        want = clean_events(events())
        assert got == want, "the records are not in the order of the part numbers"
        assert [p["n"] for p in json.loads(st.path(run_id).read_text(encoding="utf-8"))["parts"]] == [0, 1, 2], "the parts are not kept in the order of their numbers"
        assert [e["type"] for e in got][:3] == ["clock", "refresh", "on"]


def chk_repeat_writes_nothing(M):
    """The same part again is a success that changes nothing on disk."""
    with store_in_temp(M) as (st, folder):
        run_id = st.create(header())["run_id"]
        p = parts_of()[0]
        first = st.put_part(run_id, 0, p)
        before = fingerprint(st.path(run_id))
        again = st.put_part(run_id, 0, p)
        assert (first["repeat"], again["repeat"]) == (False, True)
        assert fingerprint(st.path(run_id)) == before, "a repeated part rewrote the file"


def chk_other_body_same_number(M):
    """Another body for a stored number is a 409 and nothing changes (the part is append-only)."""
    with store_in_temp(M) as (st, folder):
        run_id = st.create(header())["run_id"]
        p = parts_of()[0]
        st.put_part(run_id, 0, p)
        before = fingerprint(st.path(run_id))
        other = {"n": 0, "events": p["events"][:-1]}
        code, status, _ = refusal(st.put_part, run_id, 0, other)
        assert (code, status) == ("part_differs", 409), (code, status)
        assert fingerprint(st.path(run_id)) == before


def chk_repeat_with_unknown_things(M):
    """A body with a field and a kind of record that this version does not know is the same body when it is sent again: judged by what was RECEIVED, not by the cleaned copy."""
    body = {"n": 0, "events": [clock(1000.0, START + 2 * NS), {"type": "mystery_record", "x": 1}, {**clock(1100.0, START + 2 * NS + 100_000_000), "zzz": "later version"}]}
    with store_in_temp(M) as (st, _):
        run_id = st.create(header())["run_id"]
        st.put_part(run_id, 0, body)
        assert st.put_part(run_id, 0, json.loads(json.dumps(body)))["repeat"] is True
        assert st.run(run_id)["parts"] == 1
        changed = json.loads(json.dumps(body))
        changed["events"][1]["x"] = 2                      # only an unknown field differs: still another body
        assert refusal(st.put_part, run_id, 0, changed)[0] == "part_differs"


def chk_finish_counts_received_records(M):
    """finish compares the number of records as RECEIVED (unknown kinds of record included), not the number kept."""
    body = {"n": 0, "events": [clock(1000.0, START + 2 * NS), {"type": "mystery_record"}, clock(1100.0, START + 2 * NS + 100_000_000)]}
    with store_in_temp(M) as (st, _):
        run_id = st.create(header())["run_id"]
        st.put_part(run_id, 0, body)
        assert refusal(st.finish, run_id, 1, 2)[0] == "events_differ"          # the two that were kept
        assert st.finish(run_id, 1, 3)["parts"] == 1                              # the three that were sent


def chk_finish_needs_every_part(M):
    with store_in_temp(M) as (st, _):
        run_id = st.create(header())["run_id"]
        ps = parts_of()
        st.put_part(run_id, 0, ps[0])
        st.put_part(run_id, 2, ps[2])                                             # part 1 never came
        code, status, text = refusal(st.finish, run_id, 3, 16)
        assert (code, status) == ("parts_missing", 409), (code, status)
        assert "holds 2 parts" in text and "reports 3" in text, text
        st.put_part(run_id, 1, ps[1])
        assert st.finish(run_id, 3, 16)["status"] == "complete"


def chk_finish_twice(M):
    with store_in_temp(M) as (st, _):
        run_id = saved_run_in(st)
        before = fingerprint(st.path(run_id))
        assert st.finish(run_id, 3, 16)["repeat"] is True
        assert fingerprint(st.path(run_id)) == before
        assert refusal(st.finish, run_id, 3, 15)[0] == "finish_differs"
        assert refusal(st.finish, run_id, 2, 16)[0] == "finish_differs"


def saved_run_in(st):
    return saved_run(st)


def chk_closed_run_takes_no_new_part(M):
    with store_in_temp(M) as (st, _):
        run_id = saved_run_in(st)
        code, status, _ = refusal(st.put_part, run_id, 3, {"n": 3, "events": [clock(2000.0, START + 3 * NS)]})
        assert (code, status) == ("run_finished", 409)
        assert st.put_part(run_id, 1, parts_of()[1])["repeat"] is True               # a repeat of a stored part is still a success


def chk_part_numbers(M):
    with store_in_temp(M) as (st, _):
        run_id = st.create(header())["run_id"]
        one = {"n": 0, "events": [clock(1.0, START)]}
        for bad in (-1, 200, 10 ** 6, True, False, 1.0, "1", None):
            assert refusal(st.put_part, run_id, bad, one)[0] == "bad_part", bad
        assert refusal(st.put_part, run_id, 1, one)[0] == "part_number_mismatch"
        assert st.put_part(run_id, 199, {"n": 199, "events": [clock(1.0, START)]})["parts"] == 1
        assert st.put_part(run_id, 0, one)["parts"] == 2


def chk_size_and_record_caps(M):
    """A part that would take the log over the records cap or over the size cap is refused at once (413), and nothing of it is written."""
    h, _ = big_run(3)
    with store_in_temp(M) as (st, _):                                              # the records cap: 6,000 + 6,000 is more than 10,000
        run_id = st.create(h)["run_id"]
        tiny = [{"type": "gap"} for _ in range(6000)]
        st.put_part(run_id, 0, {"n": 0, "events": tiny})
        before = fingerprint(st.path(run_id))
        code, status, text = refusal(st.put_part, run_id, 1, {"n": 1, "events": tiny})
        assert (code, status) == ("run_too_many_records", 413), (code, status)
        assert fingerprint(st.path(run_id)) == before, "a refused part was written"
        assert "10,000" in text
    with store_in_temp(M) as (st, _):                                              # the size cap: two parts of about 500 KB are fine, a third one is not
        run_id = st.create(h)["run_id"]
        block = [{"type": "gap", "frame_no": i, "raf_perf_ms": 1.0 + i, "gap_ms": 40.0, "during": "y" * 80} for i in range(3000)]
        assert 440_000 < compact(clean_events(block)) < 480_000, compact(clean_events(block))
        st.put_part(run_id, 0, {"n": 0, "events": block})
        st.put_part(run_id, 1, {"n": 1, "events": block})
        before = fingerprint(st.path(run_id))
        code, status, text = refusal(st.put_part, run_id, 2, {"n": 2, "events": block})                     # 9,000 records in all: under the records cap, over the size cap
        assert (code, status) == ("run_too_large", 413), (code, status)
        assert fingerprint(st.path(run_id)) == before, "a refused part was written"
        assert "1,000 KB" in text, text


def chk_damaged_file_is_set_aside(M):
    with store_in_temp(M) as (st, folder):
        run_id = saved_run_in(st)
        good = st.path(run_id).read_bytes()
        forget(st)
        st.path(run_id).write_bytes(good[:len(good) // 2])                          # a file cut in the middle
        assert st.list()["runs"] == []
        assert files(folder) == [f"run_{run_id}.json.bad"], files(folder)
        assert (folder / f"run_{run_id}.json.bad").read_bytes() == good[:len(good) // 2]       # kept as it was
        assert any(".bad" in n for n in st.notes), st.notes
        assert refusal(st.put_part, run_id, 5, {"n": 5, "events": []})[0] == "unknown_run"
        again = saved_run_in(st)
        assert again != run_id


def chk_damage_while_saving(M):
    """A part for a run whose file was damaged between two parts is answered run_damaged (400), the file is set aside, and nothing new is written in its place."""
    with store_in_temp(M) as (st, folder):
        run_id = st.create(header())["run_id"]
        ps = parts_of()
        st.put_part(run_id, 0, ps[0])
        forget(st)
        st.path(run_id).write_bytes(b"\xff\xfenot json at all")
        code, status, _ = refusal(st.put_part, run_id, 1, ps[1])
        assert (code, status) == ("run_damaged", 400), (code, status)
        assert files(folder) == [f"run_{run_id}.json.bad"], files(folder)


def chk_atomic_write(M):
    """A write that fails half-way leaves the old file as it was and no temporary file."""
    with store_in_temp(M) as (st, folder):
        run_id = st.create(header())["run_id"]
        p0, p1 = parts_of()[:2]
        st.put_part(run_id, 0, p0)
        before = fingerprint(st.path(run_id))

        def broken(path, data):
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")      # what a crash half-way leaves: a half-written temporary file ...
            os.write(fd, data[: len(data) // 2])
            os.close(fd)
            os.unlink(tmp)                                                                          # ... which the real writer removes again; the old file was never touched
            raise OSError("the disk is full")
        with mock.patch.object(M, "atomic_write", broken):
            try:
                st.put_part(run_id, 1, p1)
            except M.StoreError as e:
                assert "could not save" in str(e)
            else:
                raise AssertionError("a failed write was not reported")
        assert fingerprint(st.path(run_id)) == before
        assert files(folder) == [f"run_{run_id}.json"], files(folder)
        forget(st)
        assert st.put_part(run_id, 1, p1)["parts"] == 2                           # and the next try works


def chk_twin_create(M):
    with store_in_temp(M) as (st, folder):
        a = st.create(header())
        b = st.create({**header(), "budget_estimate_bytes": 123456})              # the same run asked for again (its answer was lost); the extra field is dropped
        assert (a["created"], b["created"], a["run_id"] == b["run_id"]) == (True, False, True)
        assert len(files(folder)) == 1
        st.put_part(a["run_id"], 0, parts_of()[0])
        c = st.create(header())                                                   # now it has a part: another run
        assert c["created"] is True and c["run_id"] != a["run_id"]
        d = st.create(header(label="P08"))
        assert d["created"] is True and d["run_id"] not in (a["run_id"], c["run_id"])


def chk_import_same_log_once(M):
    with store_in_temp(M) as (st, folder):
        run_id = saved_run_in(st)
        again = st.create_imported({"header": header(), "events": events()})
        assert (again["run_id"], again["created"]) == (run_id, False), "the log the server saved itself was stored a second time"
        other = events()
        other[5] = {**other[5], "raf_perf_ms": 6001.0}
        new = st.create_imported({"header": header(), "events": other})
        assert new["created"] is True and new["run_id"] != run_id
        assert st.create_imported({"header": header(), "events": other})["run_id"] == new["run_id"]
        assert len(files(folder)) == 2


def chk_too_many_runs(M):
    with store_in_temp(M) as (st, folder):
        with mock.patch.object(M, "MAX_RUNS_STORED", 3):
            for i in range(3):
                st.create(header(label=f"P{i}"))
            code, status, text = refusal(st.create, header(label="P9"))
            assert (code, status) == ("too_many_runs", 409)
            assert len(files(folder)) == 3
            assert refusal(st.create_imported, {"header": header(label="Q"), "events": events()})[0] == "too_many_runs"


def chk_nothing_made_by_reading(M):
    with tempfile.TemporaryDirectory(prefix="gw stimulus read ", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp) / "stimulus"
        st = M.RunStore(folder)
        assert st.list() == {"runs": [], "total": 0, "notes": []}
        assert st.exists("0123456789abcdef") is False
        assert refusal(st.run, "0123456789abcdef")[0] == "unknown_run"
        assert refusal(st.run, "../../etc/x")[0] == "bad_run_id"
        assert stim_code(st.create, {"format": 1}) == "run_invalid"
        assert not folder.exists(), "reading or refusing made the folder"
        assert files(Path(tmp)) == []


def chk_list_order_and_total(M):
    with store_in_temp(M) as (st, folder):
        ids = [st.create(header(label=f"P{i}"))["run_id"] for i in range(5)]
        for k, rid in enumerate(ids):                                              # file times: ids[3] newest, then ids[1], ids[0], ids[4], ids[2]
            when = (1_700_000_000 + [30, 40, 10, 50, 20][k])
            os.utime(st.path(rid), (when, when))
        st._entries.clear()
        listing = st.list(limit=3)
        assert [e["run_id"] for e in listing["runs"]] == [ids[3], ids[1], ids[0]]
        assert listing["total"] == 5
        assert any("newest 3 of 5" in n for n in listing["notes"]), listing["notes"]


def chk_list_flags_a_log_that_cannot_be_used(M):
    with store_in_temp(M) as (st, folder):
        run_id = st.create(header())["run_id"]
        st.put_part(run_id, 1, parts_of(cuts=(5, 10, None))[1])                     # part 0 never came: this part starts with the 'off' of S01, whose 'on' was in part 0
        good = saved_run_in(st)
        by_id = {e["run_id"]: e for e in st.list()["runs"]}
        bad, ok = by_id[run_id], by_id[good]
        assert (bad["ok"], ok["ok"]) == (False, True)
        assert isinstance(bad["problem"], str) and bad["problem"].endswith("."), bad["problem"]
        assert ok["problem"] is None and ok["status"] == "complete" and ok["n_shown"] == 4
        assert set(bad) == set(ok), set(bad) ^ set(ok)
        assert bad["label"] == "P07" and bad["status"] is None


def chk_list_does_not_parse_again(M):
    """The list asks the presenter's page before every Start: with 40 runs (more than the parsed runs kept in memory) a second list must not open or parse any file, and a run that
    another window changed is parsed again, once, and shown as changed."""
    with store_in_temp(M) as (st, folder):
        ids = [st.create(header(label=f"P{i}"))["run_id"] for i in range(40)]
        first = st.list()
        assert len(first["runs"]) == 40 and first["total"] == 40
        calls = []
        real = M.RunStore._parse

        def counting(run_id, raw):
            calls.append(run_id)
            return real(run_id, raw)
        with mock.patch.object(M.RunStore, "_parse", staticmethod(counting)):
            second = st.list()
            assert calls == [], f"a list that had not changed parsed {len(calls)} files"
            assert second == first
            other = M.RunStore(folder)                                            # another window of the program saves a part of one run
            other.put_part(ids[8], 0, parts_of()[0])
            calls.clear()                                                           # (the other window parsed the file itself: that is not what is counted)
            third = st.list()
            assert calls == [ids[8]], calls
            by_id = {e["run_id"]: e for e in third["runs"]}
            assert by_id[ids[8]]["parts"] == 1 and by_id[ids[9]]["parts"] == 0, "the list did not follow a change that was made elsewhere"
            st.put_part(ids[9], 0, parts_of()[0])                                 # a change made here is seen at once too, and needs no parsing (the run is held in memory)
            assert {e["run_id"]: e for e in st.list()["runs"]}[ids[9]]["parts"] == 1
            assert calls == [ids[8]], calls


class Folder(unittest.TestCase):
    def test_reading_and_refusing_make_no_file_and_no_folder(self):
        chk_nothing_made_by_reading(S)

    def test_the_first_write_makes_the_folder_with_exactly_one_file_named_after_the_run(self):
        with store_in_temp() as (st, folder):
            made = st.create(header())
            self.assertRegex(made["run_id"], r"^[0-9a-f]{16}$")
            self.assertEqual(files(folder), [f"run_{made['run_id']}.json"])

    def test_the_folder_is_stimulus_in_the_home_folder_and_follows_gazewake_home(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus home ", ignore_cleanup_errors=True) as tmp, mock.patch.dict(os.environ, {"GAZEWAKE_HOME": tmp}):
            self.assertEqual(S.runs_folder(), Path(tmp) / "stimulus")
            self.assertEqual(S.FOLDER, "stimulus")
            self.assertFalse((Path(tmp) / "stimulus").exists())

    def test_a_network_home_is_refused_in_plain_words_that_do_not_name_it(self):
        with mock.patch.dict(os.environ, {"GAZEWAKE_HOME": "\\\\gazewake-test.invalid\\share\\home"}):
            with self.assertRaises(S.StoreError) as ctx:
                S.runs_folder()
        text = str(ctx.exception)
        self.assertNotIn("gazewake-test.invalid", text)
        self.assertNotIn("\\\\", text)
        self.assertEqual(contract.check_wording(text), [])

    def test_a_folder_inside_the_program_folder_is_refused(self):
        with self.assertRaises(S.StoreError):
            S.RunStore(ROOT / "gazewake" / "stimulus_runs_test")
        self.assertFalse((ROOT / "gazewake" / "stimulus_runs_test").exists())

    def test_the_id_is_made_by_the_store_and_is_random(self):
        with store_in_temp() as (st, _):
            ids = {st.create(header(label=f"P{i}"))["run_id"] for i in range(20)}
            self.assertEqual(len(ids), 20)
            self.assertTrue(all(re.fullmatch(r"[0-9a-f]{16}", i) for i in ids))

    def test_only_run_files_are_listed_and_a_link_or_a_stray_file_is_not_one(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            (folder / "run_zzzzzzzzzzzzzzzz.json").write_text("{}", encoding="utf-8")
            (folder / "notes.txt").write_text("x", encoding="utf-8")
            (folder / f"run_{run_id}.json.bad").write_text("x", encoding="utf-8")
            (folder / "run_0123456789abcdef.json").mkdir()
            self.assertEqual([e["run_id"] for e in st.list()["runs"]], [run_id])


class Parts(unittest.TestCase):
    def test_parts_make_the_log_in_the_order_of_their_numbers_whatever_the_order_they_came_in(self):
        chk_order_of_parts(S)

    def test_the_run_as_the_page_gets_it_is_what_was_sent_and_what_the_list_says(self):
        with store_in_temp() as (st, _):
            run_id = saved_run(st)
            run = st.run(run_id)
            self.assertEqual((run["finished"], run["imported"], run["parts"], run["status"]), (True, False, 3, "complete"))
            self.assertEqual(run["events"], clean_events(events()))
            self.assertEqual(run["header"], stimulus.validate_header(header()))
            self.assertEqual(run["meta"]["n_shown"], 4)
            self.assertEqual((run["meta"]["label"], run["meta"]["study_title"], run["meta"]["flags_count"]), ("P07", "T", 1))
            entry = st.list()["runs"][0]
            self.assertEqual((entry["run_id"], entry["parts"], entry["finished"], entry["ok"], entry["flag_counts"]), (run_id, 3, True, True, {"frame_gap_gt_1p5x": 1}))

    def test_a_part_again_writes_nothing(self):
        chk_repeat_writes_nothing(S)

    def test_another_body_for_a_stored_number_is_a_409_and_changes_nothing(self):
        chk_other_body_same_number(S)

    def test_a_body_with_things_this_version_does_not_know_is_the_same_body_when_sent_again(self):
        chk_repeat_with_unknown_things(S)

    def test_the_number_of_records_is_the_number_received(self):
        chk_finish_counts_received_records(S)

    def test_every_part_must_be_there_to_close_the_run(self):
        chk_finish_needs_every_part(S)

    def test_closing_twice_is_a_success_only_with_the_same_numbers(self):
        chk_finish_twice(S)

    def test_a_closed_run_takes_no_new_part_but_a_repeat_is_still_a_success(self):
        chk_closed_run_takes_no_new_part(S)

    def test_part_numbers_run_from_0_to_199_and_the_number_in_the_body_must_agree(self):
        chk_part_numbers(S)

    def test_an_unknown_record_does_not_stop_the_part_and_a_bad_one_does_before_anything_is_written(self):
        with store_in_temp() as (st, folder):
            run_id = st.create(header())["run_id"]
            before = fingerprint(st.path(run_id))
            for label, bad in {"a record that is not an object": [1], "a negative browser time": [clock(-1.0, START)], "a wall time that is not digits": [{**clock(1.0, START), "read_wall_ns": "12x"}],
                               "a stimulus id that is not one": [on(1, "S 01", "text", 1, 1.0)], "an unknown flag only": None}.items():
                if bad is None:
                    continue
                with self.subTest(label):
                    self.assertEqual(stim_code(st.put_part, run_id, 0, {"n": 0, "events": bad}), "run_invalid")
                    self.assertEqual(fingerprint(st.path(run_id)), before)
            self.assertEqual(st.put_part(run_id, 0, {"n": 0, "events": [{"type": "from_the_future", "a": 1}]})["records"], 0)       # kept out, counted as received

    def test_the_size_and_the_records_cap_refuse_a_part_at_once_with_a_plain_sentence(self):
        chk_size_and_record_caps(S)

    def test_a_part_with_more_than_the_records_cap_alone_is_refused_as_a_log_that_is_not_valid(self):
        with store_in_temp() as (st, _):
            run_id = st.create(header())["run_id"]
            self.assertEqual(stim_code(st.put_part, run_id, 0, {"n": 0, "events": [{"type": "gap"}] * 10_001}), "run_invalid")

    def test_all_200_numbers_can_be_used(self):
        with store_in_temp() as (st, _):
            run_id = st.create(header())["run_id"]
            for n in range(S.PART_LIMIT):
                st.put_part(run_id, n, {"n": n, "events": [{"type": "gap", "frame_no": n}]})
            self.assertEqual(st.finish(run_id, S.PART_LIMIT, S.PART_LIMIT)["parts"], 200)
            self.assertEqual(len(st.run(run_id)["events"]), 200)
            self.assertEqual([e["frame_no"] for e in st.run(run_id)["events"]], list(range(200)))

    def test_a_worst_case_run_goes_through_in_parts_and_stays_under_the_limit(self):
        """1,000 stimuli, every one with all eight flags and a video summary: counted here by the test's own JSON size, not by the program."""
        h, evs = big_run(1000)
        full = {"header": stimulus.validate_header(h), "events": clean_events(evs), "status": "complete"}
        size = compact(full)
        self.assertLess(size, 1_000_000)
        self.assertGreater(size, 900_000, "the case is meant to be a large one")
        self.assertEqual(sum(1 for e in evs if e.get("flags") == FLAGS), 1000)
        with store_in_temp() as (st, folder):
            run_id = st.create(h)["run_id"]
            parts = cut_into_parts(evs, 400)
            self.assertGreater(len(parts), 4)
            for p in parts:
                st.put_part(run_id, p["n"], p)
            done = st.finish(run_id, len(parts), len(evs))
            self.assertEqual(done["status"], "complete")
            self.assertEqual(st.run(run_id)["events"], full["events"])
            entry = st.list()["runs"][0]
            self.assertTrue(entry["ok"] and entry["n_shown"] == 1000 and entry["flags_count"] == 8000, entry)
            self.assertLessEqual(abs(entry["bytes"] - size), 8)                                  # the program's size of the log is the test's, within the few bytes of its safety margin
            self.assertLess((folder / f"run_{run_id}.json").stat().st_size, S.MAX_FILE_BYTES)
            self.assertEqual(stimulus.validate_run(st.run(run_id))["status"], "complete")

    def test_a_log_over_the_limit_is_refused_when_the_part_comes_not_when_the_run_is_closed(self):
        """The limit is judged against the test's own count of the assembled log: the last part taken in keeps it at or under 1,000,000 bytes, the first part refused would not."""
        h, evs = big_run(1000)
        clean_header = stimulus.validate_header(h)
        filler = [{"type": "gap", "frame_no": i, "raf_perf_ms": 1.0 + i, "gap_ms": 40.0, "during": "z" * 80} for i in range(200)]
        parts = cut_into_parts(evs, 400) + [{"n": 6, "events": filler[:40]}, {"n": 7, "events": filler[40:80]}]
        self.assertEqual([p["n"] for p in parts], list(range(8)))
        taken: list = []

        def assembled(more):
            return compact({"header": clean_header, "events": [e for p in [*taken, more] for e in clean_events(p["events"])], "status": "complete"})
        with store_in_temp() as (st, folder):
            run_id = st.create(h)["run_id"]
            refused = None
            for p in parts:
                try:
                    st.put_part(run_id, p["n"], p)
                except S.Refused as e:
                    refused = (e.code, e.status, str(e), p)
                    break
                taken.append(p)
            self.assertIsNotNone(refused, "an oversize log was taken in full")
            self.assertEqual(refused[:2], ("run_too_large", 413))
            self.assertEqual(len(taken), 7, "the part that crosses the limit is the eighth")
            self.assertLessEqual(compact({"header": clean_header, "events": [e for p in taken for e in clean_events(p["events"])], "status": "complete"}), 1_000_000)
            self.assertGreater(assembled(refused[3]), 1_000_000 - 3)                                  # (the program's own count errs on the safe side by about two bytes)
            self.assertEqual([p["n"] for p in st._read(run_id)["parts"]], list(range(7)))
            self.assertIn("1,000 KB", refused[2])
            self.assertEqual(contract.check_wording(refused[2]), [])


class Closing(unittest.TestCase):
    def test_a_log_that_is_not_a_whole_one_is_not_closed(self):
        with store_in_temp() as (st, _):
            run_id = st.create(header())["run_id"]
            st.put_part(run_id, 0, {"n": 0, "events": events()[:6]})
            st.put_part(run_id, 1, {"n": 1, "events": [off(99, "S01", 1, 7000.0)]})                   # an 'off' of a step that never went on
            self.assertEqual(stim_code(st.finish, run_id, 2, 7), "run_invalid")
            self.assertEqual(st.list()["runs"][0]["finished"], False)
            self.assertEqual(st.list()["runs"][0]["ok"], False)

    def test_a_run_without_any_part_can_be_closed_and_has_status_running(self):
        with store_in_temp() as (st, _):
            run_id = st.create(header())["run_id"]
            self.assertEqual(st.finish(run_id, 0, 0)["status"], "running")
            self.assertEqual(st.run(run_id)["events"], [])

    def test_a_log_that_was_stopped_is_aborted(self):
        with store_in_temp() as (st, _):
            evs = events()[:-1] + [{"type": "end", "outcome": "stopped", "ended_perf_ms": 61100.0}]
            run_id = saved_run(st, evs)
            self.assertEqual(st.run(run_id)["status"], "aborted")

    def test_bad_numbers_in_finish_are_refused(self):
        with store_in_temp() as (st, _):
            run_id = st.create(header())["run_id"]
            for parts, evs in ((-1, 0), (0, -1), (201, 0), ("2", 5), (2, "5"), (True, 0), (1.0, 0), (None, 0)):
                with self.subTest((parts, evs)):
                    self.assertEqual(refusal(st.finish, run_id, parts, evs)[:2], ("bad_finish", 400))

    def test_the_other_refusals_name_the_right_run_state(self):
        with store_in_temp() as (st, _):
            self.assertEqual(refusal(st.finish, "0123456789abcdef", 0, 0)[:2], ("unknown_run", 400))
            self.assertEqual(refusal(st.put_part, "0123456789abcdef", 0, {"n": 0, "events": []})[:2], ("unknown_run", 400))
            self.assertEqual(refusal(st.finish, "NOT-A-RUN", 0, 0)[:2], ("bad_run_id", 400))
            self.assertEqual(refusal(st.run, "x" * 16)[:2], ("bad_run_id", 400))


class Create(unittest.TestCase):
    def test_a_header_sent_again_while_its_run_has_no_part_gives_the_same_run(self):
        chk_twin_create(S)

    def test_the_same_log_opened_twice_is_one_run_and_a_log_the_server_saved_itself_is_found(self):
        chk_import_same_log_once(S)

    def test_a_saved_file_becomes_a_closed_run_of_one_part_that_is_marked_as_opened(self):
        with store_in_temp() as (st, _):
            made = st.create_imported({"header": header(), "events": events(), "extra": "ignored"})
            self.assertEqual((made["created"], made["status"]), (True, "complete"))
            run = st.run(made["run_id"])
            self.assertEqual((run["finished"], run["imported"], run["parts"]), (True, True, 1))
            self.assertEqual(run["events"], clean_events(events()))

    def test_a_saved_file_that_is_not_a_run_writes_nothing(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus bad ", ignore_cleanup_errors=True) as tmp:
            st = S.RunStore(Path(tmp) / "stimulus")
            for label, body in {"no events": {"header": header()}, "no header": {"events": events()}, "a study with no stimulus": {"header": header(study={"items": []}), "events": []},
                                "a record that is not one": {"header": header(), "events": ["x"]}, "an end twice": {"header": header(), "events": [events()[-1], events()[-1]]}}.items():
                with self.subTest(label):
                    self.assertEqual(stim_code(st.create_imported, body), "run_invalid")
            self.assertFalse((Path(tmp) / "stimulus").exists())

    def test_too_many_runs_are_refused_with_a_409(self):
        chk_too_many_runs(S)

    def test_the_header_the_presenter_sends_is_kept_clean_and_the_extra_field_is_dropped(self):
        with store_in_temp() as (st, _):
            run_id = st.create({**header(label="P1\u0007X"), "budget_estimate_bytes": 99, "run_id_known": True})["run_id"]
            doc = json.loads(st.path(run_id).read_text(encoding="utf-8"))
            self.assertEqual(set(doc["header"]), {"format", "wording", "study", "plan", "display", "label", "time_origin_wall_ns", "started_perf_ms"})
            self.assertEqual(doc["header"]["label"], "P1 X")
            self.assertEqual(stimulus.validate_header(doc["header"]), doc["header"])               # cleaning is idempotent: what is stored reads back as itself
            self.assertEqual(set(doc), {"version", "revision", "run_id", "header", "parts", "finished", "imported", "digest"})
            self.assertEqual((doc["version"], doc["revision"], doc["run_id"], doc["finished"], doc["imported"]), (1, 1, run_id, None, False))


class Files(unittest.TestCase):
    def test_a_damaged_file_is_set_aside_with_a_note_and_the_next_one_gets_another_name(self):
        chk_damaged_file_is_set_aside(S)

    def test_a_file_that_is_json_but_not_ours_is_damaged_too(self):
        cases = {"an empty object": b"{}", "a list": b"[]", "another run id inside": None, "a part with a bad record": None, "a part number twice": None, "a negative revision": None,
                 "a header that is not one": None, "an extra key": None, "NaN": b'{"version":1,"revision":NaN}'}
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            good = json.loads(st.path(run_id).read_text(encoding="utf-8"))

            def variant(label):
                d = json.loads(json.dumps(good))
                if label == "another run id inside":
                    d["run_id"] = "f" * 16
                elif label == "a part with a bad record":
                    d["parts"][0]["events"][0]["read_wall_ns"] = "12x"
                elif label == "a part number twice":
                    d["parts"][1]["n"] = 0
                elif label == "a negative revision":
                    d["revision"] = -1
                elif label == "a header that is not one":
                    d["header"] = {"study": 1}
                elif label == "an extra key":
                    d["note"] = "x"
                return json.dumps(d).encode("utf-8")
            for label, raw in cases.items():
                with self.subTest(label):
                    forget(st)
                    st.path(run_id).write_bytes(raw if raw is not None else variant(label))
                    self.assertEqual(st.list()["runs"], [])
                    self.assertEqual([n for n in files(folder) if n.endswith(".json")], [], files(folder))
                    for bad in [n for n in files(folder) if ".bad" in n]:
                        (folder / bad).unlink()
                    st.path(run_id).write_text(json.dumps(good), encoding="utf-8")                  # put the good one back for the next case
                    forget(st)
                    self.assertEqual(len(st.list()["runs"]), 1)

    def test_a_file_that_is_too_large_to_be_a_run_is_set_aside_not_parsed(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            forget(st)
            st.path(run_id).write_bytes(b" " * (S.MAX_FILE_BYTES + 5))
            self.assertEqual(st.list()["runs"], [])
            self.assertEqual(files(folder), [f"run_{run_id}.json.bad"])

    def test_a_damaged_run_is_answered_run_damaged_when_a_part_comes(self):
        chk_damage_while_saving(S)

    def test_a_write_that_fails_halfway_leaves_the_old_file_and_no_temporary_file(self):
        chk_atomic_write(S)

    def test_an_ordinary_run_leaves_only_its_one_file_behind(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            self.assertEqual(files(folder), [f"run_{run_id}.json"])

    def test_old_temporary_files_of_a_crash_are_removed_by_the_next_write_but_not_other_files(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            old, fresh, other = folder / f"run_{run_id}.json.abcd1234.tmp", folder / f"run_{run_id}.json.new00000.tmp", folder / "unrelated.tmp"
            for p in (old, fresh, other):
                p.write_text("x", encoding="utf-8")
            long_ago = time.time() - 3600
            os.utime(old, (long_ago, long_ago))
            os.utime(other, (long_ago, long_ago))
            st.create(header(label="next"))
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists() and other.exists())

    def test_two_threads_putting_parts_of_two_runs_lose_nothing(self):
        with store_in_temp() as (st, folder):
            ids = [st.create(header(label=f"P{i}"))["run_id"] for i in range(2)]
            errors = []

            def work(run_id):
                try:
                    for p in parts_of():
                        st.put_part(run_id, p["n"], p)
                    st.finish(run_id, 3, 16)
                except Exception as e:                                                 # noqa: BLE001 - reported below
                    errors.append(repr(e))
            threads = [threading.Thread(target=work, args=(i,)) for i in ids]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
            self.assertEqual(errors, [])
            for run_id in ids:
                self.assertEqual(st.run(run_id)["parts"], 3)

    def test_the_run_files_hold_no_path_and_no_recording_id(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            text = st.path(run_id).read_text(encoding="utf-8")
            for p in (str(folder), str(folder.parent), "C:\\", "Users", "\\\\"):
                self.assertNotIn(p.replace("\\", "\\\\"), text)
            self.assertNotRegex(text, r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class List(unittest.TestCase):
    def test_the_list_is_newest_first_by_file_time_with_its_total(self):
        chk_list_order_and_total(S)

    def test_a_log_that_is_not_whole_is_listed_as_unusable_with_the_same_keys(self):
        chk_list_flags_a_log_that_cannot_be_used(S)

    def test_a_list_that_has_not_changed_opens_and_parses_no_file(self):
        chk_list_does_not_parse_again(S)

    def test_the_list_follows_a_write_that_a_cached_line_would_hide(self):
        with store_in_temp() as (st, _):
            run_id = st.create(header())["run_id"]
            self.assertEqual(st.list()["runs"][0]["n_shown"], 0)
            for p in parts_of():
                st.put_part(run_id, p["n"], p)
            self.assertEqual(st.list()["runs"][0]["n_shown"], 4)
            self.assertEqual(st.list()["runs"][0]["parts"], 3)
            st.finish(run_id, 3, 16)
            self.assertEqual(st.list()["runs"][0]["finished"], True)

    def test_a_second_store_on_the_same_folder_sees_what_the_first_wrote_and_the_other_way_round(self):
        with store_in_temp() as (st, folder):
            run_id = st.create(header())["run_id"]
            other = S.RunStore(folder)
            st.put_part(run_id, 0, parts_of()[0])
            self.assertEqual(other.list()["runs"][0]["parts"], 1)
            other.put_part(run_id, 1, parts_of()[1])
            self.assertEqual(st.list()["runs"][0]["parts"], 2)                                     # the file is the truth, not the memory of one store
            self.assertEqual(refusal(st.put_part, run_id, 1, {"n": 1, "events": []})[0], "part_differs")

    def test_a_label_may_be_a_participant_code_and_is_only_a_label(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st, h=header(label="P23"))
            self.assertEqual(st.list()["runs"][0]["label"], "P23")
            self.assertNotIn("P23", (st.path(run_id)).name)
            self.assertNotIn("P23", run_id)


# ---------------------------------------------------------------------------------------------------------------------------------
# the link of a recording
# ---------------------------------------------------------------------------------------------------------------------------------
KEY = "0123456789abcdef"
ANCHOR_START = {"flash": "start", "t_ms": 2000.0, "interval_ms": 33.3, "frame": 61}
ANCHOR_END = {"flash": "end", "t_ms": 10304.0, "interval_ms": 33.4, "frame": 309}
RUN_ID = "0123456789abcdef"


def chk_link_revision(M):
    with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
        notes = Path(tmp) / "notes"
        a = M.LinkStore(notes, KEY)
        assert a.document() == {"version": 1, "revision": 0, "run_id": None, "basis": None, "rule": "median", "anchors": []}
        assert not notes.exists(), "reading made the folder"
        assert a.replace({"run_id": RUN_ID, "basis": "flash_anchors", "anchors": [ANCHOR_START]}, 0) == 1
        b = M.LinkStore(notes, KEY)                                                   # another window
        assert b.document()["anchors"] == [ANCHOR_START] and b.revision == 1
        assert b.replace({"run_id": RUN_ID, "basis": "flash_anchors", "rule": "nearest", "anchors": [ANCHOR_START, ANCHOR_END]}, 1) == 2
        try:
            a.replace({"run_id": None, "basis": None}, 1)                              # a saved what it saw at revision 1 (b has saved since)
        except M.Conflict as c:
            assert c.revision == 2
        else:
            raise AssertionError("a stale save was accepted")
        assert a.replace({"run_id": None, "basis": None}, None) == 3                   # null = do not check; builds on the newest
        assert files(notes) == [f"stimulus_{KEY}.json"], files(notes)
        # another program window rewrote the file and its revision number is the one `a` expects, but its content is not the one `a` saved: the number alone says nothing
        path = notes / f"stimulus_{KEY}.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["revision"] == 3 and doc["rule"] == "median"
        doc["rule"] = "nearest"
        path.write_text(json.dumps(doc), encoding="utf-8")
        try:
            a.replace({"run_id": None, "basis": None}, 3)
        except M.Conflict as c:
            assert c.revision == 3
        else:
            raise AssertionError("a save over another window's change with the same revision number was accepted")
        assert json.loads(path.read_text(encoding="utf-8"))["rule"] == "nearest", "the other window's change was overwritten"


def chk_link_validation(M):
    with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
        st = M.LinkStore(Path(tmp) / "notes", KEY)
        for label, link in {"a run id that is not one": {"run_id": "xyz"}, "a basis that is not one": {"basis": "gps"}, "a rule that is not one": {"rule": "mean"},
                            "an unknown key": {"note": "x"}, "not an object": [], "a run id as a number": {"run_id": 5}}.items():
            try:
                st.replace(link, None)
            except M.Refused as e:
                assert e.code == "bad_link" and e.status == 400, label
            else:
                raise AssertionError(f"accepted: {label}")
        for label, anchors in {"three anchors": [ANCHOR_START, ANCHOR_END, ANCHOR_END], "two of one flash": [ANCHOR_START, {**ANCHOR_START, "t_ms": 5.0}],
                               "a flash that is not one": [{**ANCHOR_START, "flash": "middle"}], "no time": [{"flash": "start"}]}.items():
            try:
                st.replace({"run_id": None, "anchors": anchors}, None)
            except M.stimulus.StimulusError as e:
                assert e.code == "anchor_invalid", (label, e.code)
            else:
                raise AssertionError(f"accepted: {label}")
        assert st.revision == 0 and not (Path(tmp) / "notes").exists(), "a refused link was written"


def chk_first_write_in_a_home_that_is_not_there_yet(M):
    """A fresh PC: the home folder of the program is not made yet, so the first run and the first link must make the folders above their own as well, and nothing else."""
    with tempfile.TemporaryDirectory(prefix="gw stimulus first ", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp) / "GazeWake not made yet"
        st = M.RunStore(home / "stimulus")
        assert files(Path(tmp)) == [] and not home.exists()
        made = st.create(header())
        assert made["created"] is True
        assert files(home) == ["stimulus"] and files(home / "stimulus") == [f"run_{made['run_id']}.json"], (files(home), files(home / "stimulus"))
        other = Path(tmp) / "another home not made yet"
        link = M.LinkStore(other / "notes", KEY)
        assert link.replace({"run_id": RUN_ID, "basis": None}, 0) == 1
        assert files(other) == ["notes"] and files(other / "notes") == [f"stimulus_{KEY}.json"], (files(other), files(other / "notes"))


def chk_import_with_a_value_json_cannot_carry(M):
    """A saved log whose record of an unknown kind holds 1e400 (read as infinity) is refused in plain words like a part is, not with a crash; nothing is written."""
    with store_in_temp(M) as (st, folder):
        bad = events() + [{"type": "zzz", "v": float("inf")}]
        assert stim_code(st.create_imported, {"header": header(), "events": bad}) == "run_invalid"
        assert files(folder) == [] and not folder.exists(), files(folder)
        assert st.create_imported({"header": header(), "events": events()})["created"] is True, "an ordinary log is still taken"


class Link(unittest.TestCase):
    def test_a_link_has_a_revision_a_conflict_and_is_made_by_the_first_save_only(self):
        chk_link_revision(S)

    def test_a_bad_link_is_refused_before_anything_is_written(self):
        chk_link_validation(S)

    def test_the_file_name_holds_the_key_and_nothing_else_of_the_recording(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
            st = S.LinkStore(Path(tmp), KEY)
            st.replace({"run_id": RUN_ID}, None)
            self.assertEqual(files(Path(tmp)), [f"stimulus_{KEY}.json"])
            doc = json.loads((Path(tmp) / f"stimulus_{KEY}.json").read_text(encoding="utf-8"))
            self.assertEqual(set(doc), {"version", "revision", "run_id", "basis", "rule", "anchors"})
            with self.assertRaises(ValueError):
                S.LinkStore(Path(tmp), "not a key")

    def test_a_damaged_link_is_set_aside_with_a_plain_note(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
            folder = Path(tmp)
            (folder / f"stimulus_{KEY}.json").write_bytes(b"{not json")
            st = S.LinkStore(folder, KEY)
            self.assertEqual(files(folder), [f"stimulus_{KEY}.json.bad"])
            self.assertIn(".bad", st.load_note)
            self.assertEqual(st.document()["run_id"], None)
            self.assertEqual(contract.check_wording(st.load_note), [])
            self.assertEqual(st.replace({"run_id": RUN_ID}, 0), 1)

    def test_a_link_that_looks_right_but_holds_a_wrong_anchor_is_damaged(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
            folder = Path(tmp)
            bad = {"version": 1, "revision": 3, "run_id": None, "basis": None, "rule": "median", "anchors": [{"flash": "start", "t_ms": "later"}]}
            (folder / f"stimulus_{KEY}.json").write_text(json.dumps(bad), encoding="utf-8")
            st = S.LinkStore(folder, KEY)
            self.assertEqual((st.revision, st.document()["anchors"]), (0, []))
            self.assertEqual(files(folder), [f"stimulus_{KEY}.json.bad"])

    def test_a_failed_write_leaves_the_old_link(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
            st = S.LinkStore(Path(tmp), KEY)
            st.replace({"run_id": RUN_ID, "basis": "wall_clock"}, 0)
            before = fingerprint(Path(tmp) / f"stimulus_{KEY}.json")
            with mock.patch.object(S, "atomic_write", side_effect=OSError("the disk is full")):
                with self.assertRaises(S.StoreError) as ctx:
                    st.replace({"run_id": None}, 1)
            self.assertIn("could not save", str(ctx.exception))
            self.assertEqual(fingerprint(Path(tmp) / f"stimulus_{KEY}.json"), before)
            self.assertEqual(files(Path(tmp)), [f"stimulus_{KEY}.json"])
            self.assertEqual(st.document()["run_id"], RUN_ID)

    def test_two_library_entries_with_one_key_share_one_store(self):
        with tempfile.TemporaryDirectory(prefix="gw stimulus link ", ignore_cleanup_errors=True) as tmp:
            self.assertIs(S.shared_link(tmp, KEY), S.shared_link(tmp, KEY))
            self.assertIsNot(S.shared_link(tmp, KEY), S.shared_link(tmp, "f" * 16))
            self.assertIs(S.shared_runs(Path(tmp) / "stimulus"), S.shared_runs(Path(tmp) / "stimulus"))


# ---------------------------------------------------------------------------------------------------------------------------------
# sentences, and what imports what
# ---------------------------------------------------------------------------------------------------------------------------------
ALL_REFUSALS = ("TEXT_NO_RUN", "TEXT_BAD_RUN_ID", "TEXT_DAMAGED", "TEXT_FINISHED", "TEXT_PART_DIFFERS", "TEXT_BAD_PART", "TEXT_PART_MISMATCH", "TEXT_TOO_MANY_RUNS", "TEXT_BAD_FINISH",
                "TEXT_FINISH_DIFFERS", "TEXT_EVENTS_DIFFER", "TEXT_NOT_SAVED", "TEXT_NOT_READABLE", "TEXT_BAD_LINK", "TEXT_LINK_NOT_SAVED")


def collect_refusals() -> list[tuple[str, int, str]]:
    """Every refusal the store can make, produced by really asking for it: (code, status, sentence)."""
    out = []

    def add(fn, *a, **k):
        out.append(refusal(fn, *a, **k))
    with store_in_temp() as (st, folder):
        run_id = saved_run(st)
        open_run = st.create(header(label="open"))["run_id"]
        add(st.run, "0123456789abcdef")
        add(st.run, "zz")
        add(st.put_part, run_id, 3, {"n": 3, "events": [clock(1.0, START)]})
        add(st.put_part, open_run, 400, {"n": 400, "events": []})
        add(st.put_part, open_run, 1, {"n": 0, "events": []})
        st.put_part(open_run, 0, {"n": 0, "events": [clock(1.0, START)]})
        add(st.put_part, open_run, 0, {"n": 0, "events": [clock(2.0, START)]})
        add(st.finish, open_run, 2, 9)
        add(st.finish, open_run, "x", 9)
        add(st.finish, run_id, 3, 1)
        with mock.patch.object(S, "MAX_RUNS_STORED", 1):
            add(st.create, header(label="again"))
        tiny = [{"type": "gap"} for _ in range(6000)]
        big = st.create(header(label="big"))["run_id"]
        st.put_part(big, 0, {"n": 0, "events": tiny})
        add(st.put_part, big, 1, {"n": 1, "events": tiny})
        block = [{"type": "gap", "frame_no": i, "raf_perf_ms": 1.0 + i, "gap_ms": 40.0, "during": "y" * 80} for i in range(3000)]
        wide = st.create(header(label="wide"))["run_id"]
        st.put_part(wide, 0, {"n": 0, "events": block})
        st.put_part(wide, 1, {"n": 1, "events": block})
        add(st.put_part, wide, 2, {"n": 2, "events": block})
        forget(st)
        st.path(open_run).write_bytes(b"x")
        add(st.put_part, open_run, 5, {"n": 5, "events": []})
    return out


class Wording(unittest.TestCase):
    def test_every_refusal_is_a_gate_refusal_with_a_plain_sentence_of_its_own(self):
        found = collect_refusals()
        self.assertGreaterEqual(len({c for c, _, _ in found}), 11, sorted({c for c, _, _ in found}))
        for code, status, text in found:
            with self.subTest(code):
                self.assertIn(status, (400, 409, 413))
                if status != 413:                                                       # 413 is not one of the gate statuses of INTERFACES section 9; the presenter treats it like them
                    contract.assert_ok(contract.check_gate_refusal(status, {"error": text, "code": code}))
                else:
                    self.assertTrue(text.endswith(".") and " " in text and len(text) <= 400)
                self.assertEqual(contract.check_wording(text), [])
                self.assertNotRegex(text, r"[0-9a-f]{16}")
                self.assertNotRegex(text, r"[A-Za-z]:[\\/]|\\\\|/Users/|\.json|\.bad\b")

    def test_every_sentence_the_store_owns_passes_the_wording_lint_and_names_nothing(self):
        for name in ALL_REFUSALS:
            text = getattr(S, name)
            with self.subTest(name):
                self.assertTrue(text.endswith(".") and len(text) <= 400, text)
                self.assertEqual(contract.check_wording(text), [])
                self.assertNotRegex(text, r"[A-Za-z]:[\\/]|\\\\|/Users/|[0-9a-f]{16}")

    def test_the_notes_of_a_listing_are_plain_too(self):
        with store_in_temp() as (st, folder):
            run_id = saved_run(st)
            forget(st)
            st.path(run_id).write_bytes(b"damaged")
            for _ in range(3):
                saved_run(st)
            listing = st.list(limit=2)
            self.assertTrue(listing["notes"])
            for note in listing["notes"]:
                self.assertEqual(contract.check_wording(note), [])
                self.assertNotIn(run_id, note)


class Imports(unittest.TestCase):
    """The module is imported by api_stimulus only, and api_stimulus by features.load() only when the switch is on: nothing else may import it."""

    def test_only_the_two_server_modules_import_the_stimulus_modules_and_they_import_only_the_standard_library_besides_gazewake(self):
        importers = {}
        for p in sorted((ROOT / "gazewake").glob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.ImportFrom):
                    names = [("." * node.level) + (node.module or "")] + [("." * node.level) + (node.module or "") + "." + a.name for a in node.names]
                elif isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                if any(re.search(r"(^|\.)(stimulus|stimulus_store|api_stimulus)$", n) for n in names):
                    importers.setdefault(p.name, set()).add(node.lineno)
        self.assertEqual(sorted(importers), ["api_stimulus.py", "stimulus_store.py"], importers)
        stdlib = set(sys.stdlib_module_names)
        for name in ("stimulus_store.py", "api_stimulus.py"):
            tree = ast.parse((ROOT / "gazewake" / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertIn(a.name.split(".")[0], stdlib, name)
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    self.assertIn((node.module or "").split(".")[0], stdlib, name)

    def test_neither_module_does_anything_at_import_except_define_and_register(self):
        """A module-level statement that opens a file, makes a folder or prints would break the promise of a quiet start."""
        for name in ("stimulus_store.py", "api_stimulus.py"):
            tree = ast.parse((ROOT / "gazewake" / name).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    func = ast.unparse(node.value.func)
                    self.assertIn(func, ("feature",), f"{name}: {ast.unparse(node)[:60]}")
                self.assertNotIsInstance(node, (ast.With, ast.For, ast.While), name)
        banned = re.compile(r"\bprint\(|\bopen\(|mkdir\(|makedirs\(|sys\.stderr|sys\.stdout")
        for name in ("api_stimulus.py",):
            top = [ast.unparse(n) for n in ast.parse((ROOT / "gazewake" / name).read_text(encoding="utf-8")).body if not isinstance(n, (ast.FunctionDef, ast.ClassDef))]
            self.assertEqual([t for t in top if banned.search(t)], [])


# ---------------------------------------------------------------------------------------------------------------------------------
# the central checks can fail
# ---------------------------------------------------------------------------------------------------------------------------------
CENTRAL = {name[4:]: fn for name, fn in sorted(globals().items()) if name.startswith("chk_") and name != "chk_link_revision" and name != "chk_link_validation"}
CENTRAL["link_revision"] = chk_link_revision
CENTRAL["link_validation"] = chk_link_validation

# (check that must fail, the text to change (it must occur once in the source), what it is changed to)
MUTATIONS = [
    ("order_of_parts", 'parts = sorted([*doc["parts"], part], key=lambda p: p["n"])', 'parts = [*doc["parts"], part]'),
    ("repeat_writes_nothing", 'return {"n": n, "repeat": True, "parts": len(doc["parts"]), "records": sum(len(p["events"]) for p in doc["parts"])}',
     'self._write(run_id, doc); return {"n": n, "repeat": True, "parts": len(doc["parts"]), "records": sum(len(p["events"]) for p in doc["parts"])}'),
    ("other_body_same_number", 'raise Refused("part_differs", TEXT_PART_DIFFERS, 409)', 'return {"n": n, "repeat": True, "parts": len(doc["parts"]), "records": 0}'),
    ("repeat_with_unknown_things", 'digest = _digest(body)\n', 'digest = _digest(clean)\n'),
    ("finish_counts_received_records", 'if sum(p["raw"] for p in doc["parts"]) != events:', 'if sum(len(p["events"]) for p in doc["parts"]) != events:'),
    ("finish_needs_every_part", 'if have != list(range(parts)):', 'if False:'),
    ("finish_twice", 'raise Refused("finish_differs", TEXT_FINISH_DIFFERS, 409)', 'return {"parts": parts, "events": events, "repeat": True, "status": "complete"}'),
    ("closed_run_takes_no_new_part", 'if doc["finished"] is not None:\n                raise Refused("run_finished", TEXT_FINISHED, 409)', 'if False:\n                raise Refused("run_finished", TEXT_FINISHED, 409)'),
    ("part_numbers", 'if not _is_int(n, 0, PART_LIMIT - 1):', 'if not isinstance(n, int):'),
    ("part_numbers", 'if body["n"] != n:', 'if False:'),
    ("size_and_record_caps", 'if _assembled_size(doc["header"], parts) > stimulus.MAX_LOG_BYTES:', 'if False:'),
    ("size_and_record_caps", 'if sum(len(p["events"]) for p in parts) > stimulus.MAX_EVENTS:', 'if False:'),
    ("damaged_file_is_set_aside", 'if aside:\n                _set_aside(path)', 'if False:\n                _set_aside(path)'),
    ("damage_while_saving", 'if existed:\n                raise Refused("run_damaged", TEXT_DAMAGED)', 'if False:\n                raise Refused("run_damaged", TEXT_DAMAGED)'),
    ("atomic_write", 'atomic_write(self.path(run_id), data)', 'self.path(run_id).write_bytes(data)'),
    ("twin_create", 'if doc is not None and not doc["parts"] and doc["finished"] is None:', 'if False:'),
    ("twin_create", 'doc is not None and not doc["parts"] and doc["finished"] is None', 'doc is not None'),
    ("import_same_log_once", 'if doc is not None and doc["digest"] == digest:', 'if False:'),
    ("too_many_runs", 'if len(self._files()) >= MAX_RUNS_STORED:\n                raise Refused("too_many_runs", TEXT_TOO_MANY_RUNS, 409)\n            run_id = self._new_id()\n            self._write(run_id, {"revision": 0, "header": header,',
     'if False:\n                raise Refused("too_many_runs", TEXT_TOO_MANY_RUNS, 409)\n            run_id = self._new_id()\n            self._write(run_id, {"revision": 0, "header": header,'),
    ("nothing_made_by_reading", 'self.folder = check_folder(folder)\n        except StoreError as e:\n            raise _plain_folder_error(e) from None\n        self._lock = threading.RLock()',
     'self.folder = check_folder(folder)\n            self.folder.mkdir(parents=True, exist_ok=True)\n        except StoreError as e:\n            raise _plain_folder_error(e) from None\n        self._lock = threading.RLock()'),
    ("list_order_and_total", 'out.sort(reverse=True)', 'out.sort()'),
    ("list_order_and_total", 'if len(files) > limit:', 'if False:'),
    ("list_does_not_parse_again", 'if key is not None and hit is not None and hit[0] == key:', 'if False:'),
    ("list_does_not_parse_again", 'entry = self.entry(run_id, (mtime, size))', 'entry = self.entry(run_id)'),
    ("list_does_not_parse_again", 'entry = self.entry(run_id, (mtime, size))', 'entry = self.entry(run_id, (0, 0))'),
    ("list_flags_a_log_that_cannot_be_used",'except stimulus.StimulusError as e:\n                entry = {**base, "ok": False,', 'except ZeroDivisionError as e:\n                entry = {**base, "ok": False,'),
    ("link_revision", 'if expected_revision is not None and (changed or expected_revision != self.revision):\n                raise Conflict(self.revision)\n            new = self.revision + 1\n            data = _dumps({"version": VERSION, "revision": new, **clean})',
     'if False:\n                raise Conflict(self.revision)\n            new = self.revision + 1\n            data = _dumps({"version": VERSION, "revision": new, **clean})'),
    ("link_revision", 'if expected_revision is not None and (changed or expected_revision != self.revision):', 'if expected_revision is not None and expected_revision != self.revision:'),
    ("link_validation", 'if not isinstance(link, dict) or set(link) - set(LINK_KEYS):', 'if not isinstance(link, dict):'),
    ("first_write_in_a_home_that_is_not_there_yet", 'self.folder.mkdir(parents=True, exist_ok=True)\n            _remove_stale_temp_files(self.folder, f"{RUN_PREFIX}',
     'self.folder.mkdir(parents=False, exist_ok=True)\n            _remove_stale_temp_files(self.folder, f"{RUN_PREFIX}'),
    ("first_write_in_a_home_that_is_not_there_yet", 'self.folder.mkdir(parents=True, exist_ok=True)\n                _remove_stale_temp_files(self.folder, self.path.name',
     'self.folder.mkdir(parents=False, exist_ok=True)\n                _remove_stale_temp_files(self.folder, self.path.name'),
    ("import_with_a_value_json_cannot_carry", 'try:\n                part_digest = _digest({"n": 0, "events": body["events"]})\n            except (ValueError, TypeError, RecursionError):',
     'try:\n                part_digest = _digest({"n": 0, "events": body["events"]})\n            except KeyError:'),
    ("link_validation", 'if not (basis is None or basis in stimulus.BASES) or not (isinstance(rule, str) and rule in stimulus.ANCHOR_RULES):', 'if False:'),
]


def load_mutant(needle, replacement):
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:70]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.stimulus_store_mutant")
    module.__dict__["__package__"] = "gazewake"
    exec(compile(SOURCE.replace(needle, replacement), "stimulus_store_mutant.py", "exec"), module.__dict__)
    return module


class Mutations(unittest.TestCase):
    """The checks above are worth something only if they can fail: a mutated copy of the module (never the real file) must fail the check named for it."""

    def test_every_central_check_passes_on_the_real_module(self):
        for name, fn in CENTRAL.items():
            with self.subTest(name):
                fn(S)

    def test_every_mutant_is_caught_by_the_check_named_for_it(self):
        self.assertTrue({name for name, _, _ in MUTATIONS} <= set(CENTRAL), {name for name, _, _ in MUTATIONS} - set(CENTRAL))
        for name, needle, replacement in MUTATIONS:
            with self.subTest(f"{name}: {needle[:60]}"):
                mutant = load_mutant(needle, replacement)
                with self.assertRaises(Exception, msg=f"the check {name!r} did not notice the change {replacement[:60]!r}"):
                    CENTRAL[name](mutant)

    def test_the_mutated_copy_is_made_from_the_real_file(self):
        self.assertEqual(SOURCE, (ROOT / "gazewake" / "stimulus_store.py").read_text(encoding="utf-8"))
        self.assertEqual(Path(S.__file__).resolve(), (ROOT / "gazewake" / "stimulus_store.py").resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
