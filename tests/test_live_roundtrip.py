"""Round trip of a made-up sine wave through the whole recording chain and into the viewer (exit criterion 5 of the live-input phase):

    a clock that steps every 15.625 ms (Python 3.11 on Windows)  ->  live.AnchoredClock  ->  live.Stream (stamps and repair)  ->  live_recorder.Recorder (the raw record on a real
    disk)  ->  the files for the viewer  ->  signals.parse_signals  ->  Session.open(zip, signals=[...])  ->  the shift of the Alignment tab  ->  web/js/tracks.js (lineRuns, under node)

The hub (live_hub.py) is not in this chain: a small loop below plays its part (one batch every 20 ms, handed to the stream with the arrival time of the anchored clock).
What is judged, and by what:
  * the rows of the signals file: byte for byte against the file that tests/live_oracle.py writes the long way round from the arrival times that the test recorded itself
    (a row of a batch of four is 5 ms before the one after it; the last of a batch has the time of the batch);
  * the sample count, the t_ms of every row, the values, the group text ('Imported: simulated_sine') and the shift: by what the real Session says;
  * the gap row: that the Session holds it as a missing value at the right place, and that web/js/tracks.js breaks the line there (and does not without it).
Synthetic data only; no sleeps; no real clock. Needs node for the lineRuns checks (a visible note on stderr and a skip when it is missing).
Run (3.11 and 3.14 must both pass):  python -I -B -X utf8 tests/test_live_roundtrip.py
"""
import itertools
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import live_oracle as O  # noqa: E402
import synthetic  # noqa: E402
from gazewake import live as L, live_recorder as R, signals  # noqa: E402
from gazewake.session import Session  # noqa: E402

try:
    from gazewake import live_hub, live_sources  # noqa: E402
except ImportError:
    live_hub = live_sources = None
    print("NOTE: gazewake/live_hub.py or live_sources.py is not there: the recorder is NOT run through the real hub in tests/test_live_roundtrip.py.", file=sys.stderr)

NODE = shutil.which("node")
if not NODE:
    print("NOTE: node is not installed: the lineRuns checks of tests/test_live_roundtrip.py are SKIPPED (a gap row is only confirmed to break the line when node is there).", file=sys.stderr)

NS, P = O.NS, O.PERIOD
N, BATCH = 1000, 4                      # 1,000 readings at 200 Hz, delivered in batches of four every 20 ms
SOURCE_ID = "sine"
SOURCES = {"simulated": "sine", "serial": "belt"}
_EXTRA = {"simulated": {}, "serial": {"port_name": "COM3"}}


def make_source(kind="simulated", sid="sine", labels=("Sine",), unit="a.u."):
    doc = {"version": 1, "sources": [{"id": sid, "kind": kind, "rate_hz": 200, "channels": [{"label": x, "unit": unit} for x in labels], **_EXTRA[kind]}]}
    res = L.parse_config(json.dumps(doc))
    assert res.state == "ok", res.problems
    return res.sources[0]


def value_of(m):
    return L.simulated_value("sine", 1.0, 1.0, 0.0, m, 200.0)


class RoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.dir = Path(cls.tmp.name)
        cls.zip = cls.dir / "recording.zip"
        info = synthetic.build_export_zip(cls.zip, seconds=30, start_ns=synthetic.START_NS)
        cls.start = info["start_ns"]
        cls.counter = itertools.count(1)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # ---- the recording: a stand-in for the hub
    def record(self, skip=frozenset(), limits=None, kind="simulated", sid=None, end="stop", label_text="P07", channel=("Sine", "a.u.")):
        """Records the 1,000 readings (those in `skip` never arrive) and returns a dict: home, id, summary (None when the session was cut off instead of stopped), the rows that the
        test expects in the file [(t_ns, value)], the arrival times, the stream."""
        sid = sid or SOURCES[kind]
        home = self.dir / f"home{next(self.counter)}"
        fake = O.FakeClocks(wall_zero=self.start + 10 * NS)                   # the PC's wall clock changes only every 15.625 ms; the performance counter every 100 ns
        clock = L.AnchoredClock(fake.wall, fake.perf)
        cfg = make_source(kind, sid, labels=(channel[0],), unit=channel[1])
        stream = L.Stream.from_config(cfg)
        rec = R.Recorder.start(home, [cfg], label=label_text, clock=clock, limits=limits)
        expected, arrivals, repaired = [], [], 0
        for n in range(0, N, BATCH):
            fake.t = (n // BATCH + 1) * 20_000_000                             # the next batch arrives 20 ms later
            arrival = clock.now_ns()
            got = [m for m in range(n, n + BATCH) if m not in skip]
            if not got:
                continue
            out = stream.feed([L.Reading((value_of(m),), m) for m in got], arrival)
            rec.append_samples(sid, out, arrival)
            rec.append_gaps(sid, stream.take_gaps(), arrival)
            arrivals.append(arrival)
            for j, m in enumerate(got):                                         # the oracle: the last reading of a batch has the time of the batch, the ones before it are 5 ms apart
                expected.append((arrival - (len(got) - 1 - j) * P, value_of(m)))
            repaired += len(got) - 1
        summary = None
        if end == "stop":
            summary = rec.stop("user", streams={sid: stream}, end_ns=clock.now_ns())
        else:                                                                    # the program is gone: what was written stays, the rest is lost
            rec.tick(clock.now_ns() + 5 * NS)
            rec.abandon()
        return {"home": home, "id": rec.id, "summary": summary, "expected": expected, "arrivals": arrivals, "stream": stream, "repaired": repaired, "sid": sid, "kind": kind,
                "stem": L.stem_for(kind, sid), "rec": rec}

    def signals_path(self, run, name=None):
        return next(p for p in R.signal_files(run["home"], run["id"]) if name is None or p.name == name)

    def open_session(self, *paths):
        return Session.open(self.zip, signals=list(paths), tz="Europe/Vienna")

    def imported(self, sess):
        return [t for t in sess.tracks if t.source.startswith("imported")]

    def expected_bytes(self, run, extra_rows=()):
        rows = [(t, (v,)) for t, v in run["expected"]]
        for r in extra_rows:
            rows.append(r)
        rows.sort(key=lambda r: r[0])
        return O.csv_text(["timestamp [ns]", "Sine [a.u.]"], rows).encode("utf-8")

    # ---- no gap
    def test_the_sine_arrives_as_1000_rows_at_their_times_in_a_group_that_says_simulated(self):
        run = self.record()
        s = run["summary"]
        self.assertEqual((s["state"], s["signals_state"], s["gap_count"], s["streams"][0]["rows"], s["streams"][0]["exported_rows"], s["streams"][0]["parts"]), ("closed", "ready", 0, 1000, 1000, 1))
        self.assertEqual(len(run["expected"]), 1000)
        times = [t for t, _ in run["expected"]]
        self.assertTrue(all(b > a for a, b in zip(times, times[1:])), "the oracle's times increase: no two rows share a time although the wall clock only steps every 15.625 ms")
        self.assertEqual(run["stream"].counters()["repaired"], run["repaired"], "750 of the 1,000 rows are spread back from their batch")
        self.assertEqual(run["repaired"], 750)
        # the raw record says the same thing with its own flags
        raw = (run["home"] / "live" / "sessions" / run["id"] / "streams" / "simulated_sine.raw.csv").read_bytes().split(b"\n")[1:-1]
        self.assertEqual(len(raw), 1000)
        self.assertEqual(sum(1 for line in raw if line.split(b",")[5] == b"repaired"), 750)
        # the file for the viewer: byte for byte what the oracle writes
        path = self.signals_path(run)
        self.assertEqual(path.name, "simulated_sine.csv")
        self.assertEqual(path.read_bytes(), self.expected_bytes(run))
        parsed = signals.parse_signals(path, "UTC")
        self.assertEqual((parsed.rows, parsed.notes, parsed.stem), (1000, [], "simulated_sine"))
        sess = self.open_session(path)
        (track,) = self.imported(sess)
        self.assertEqual((track.id, track.group, track.source, track.label, track.unit, track.kind), ("sig_simulated_sine_sine", "Imported: simulated_sine", "imported: simulated_sine", "Sine", "a.u.", "line"))
        self.assertIn("simulated", track.group)
        self.assertEqual(len(track.t_ms), 1000)
        for i, (t, v) in enumerate(run["expected"]):
            self.assertAlmostEqual(track.t_ms[i], (t - self.start) / 1e6, places=6, msg=i)
            self.assertEqual(track.v[i], v, "the number text reads back as the same double")
            self.assertAlmostEqual(track.v[i], O.sine_at(i, 1.0, 200.0), places=9)
        self.assertIn('Signals imported from the file "simulated_sine": 1 signal, 1000 rows. Their times are used as given; use the Alignment tab to shift them.', sess._notes)
        self.assertEqual([n for n in sess._notes if "simulated_sine" in n and ("could not" in n or "same time" in n)], [])

    def test_the_shift_of_the_alignment_tab_applies_exactly_to_every_row(self):
        run = self.record()
        sess = self.open_session(self.signals_path(run))
        source = "imported: simulated_sine"
        self.assertIn(source, {a["source"] for a in sess.alignment_sources()})
        for shift in (2.5, -7.25, 3600.0, -3600.0, 0.0):
            sess.set_offsets({source: shift})
            (track,) = [t for t in sess.effective_tracks() if t.source == source]
            for i in (0, 1, 499, 998, 999):
                t = run["expected"][i][0]
                self.assertAlmostEqual(track.t_ms[i], (t - self.start) / 1e6 + shift * 1000, places=6, msg=(shift, i))
            sent = sess.tracks_json()[track.id]
            self.assertEqual(len(sent["t_ms"]), 1000)
        for too_far in (3600.001, -3601, math.nan):
            with self.assertRaises(ValueError):
                sess.set_offsets({source: too_far})

    # ---- one reading missing
    def test_one_missing_reading_gives_the_gap_row_between_its_neighbours(self):
        run = self.record(skip={500})
        s = run["summary"]
        st = s["streams"][0]
        self.assertEqual((s["gap_count"], st["gap_kinds"], st["missing"], st["rows"], st["exported_rows"]), (1, {"seq_gap": 1}, 1, 999, 1000))
        before = run["expected"][499][0]                                       # the reading before the hole (reading 499 is the last of its batch)
        gap_row = (before + 1, None)
        rows = [(t, (v,)) for t, v in run["expected"][:500]] + [(before + 1, None)] + [(t, (v,)) for t, v in run["expected"][500:]]
        self.assertEqual(self.signals_path(run).read_bytes(), O.csv_text(["timestamp [ns]", "Sine [a.u.]"], rows).encode("utf-8"))
        parsed = signals.parse_signals(self.signals_path(run), "UTC")
        self.assertEqual((parsed.rows, parsed.notes), (1000, []))
        sess = self.open_session(self.signals_path(run))
        (track,) = self.imported(sess)
        self.assertEqual(len(track.t_ms), 1000, "999 values and the gap row")
        self.assertTrue(math.isnan(track.v[500]) and not any(math.isnan(x) for i, x in enumerate(track.v) if i != 500))
        self.assertAlmostEqual(track.t_ms[500], (gap_row[0] - self.start) / 1e6, places=6)
        self.assertAlmostEqual(track.t_ms[501], (run["expected"][500][0] - self.start) / 1e6, places=6)
        self.assertIsNone(sess.tracks_json()[track.id]["v"][500], "the page gets a missing value there")
        self.assertEqual([n for n in sess._notes if "simulated_sine" in n and ("same time" in n or "could not" in n)], [])
        # the shift moves the gap row with the rest
        source = "imported: simulated_sine"
        sess.set_offsets({source: 12.5})
        (shifted,) = [t for t in sess.effective_tracks() if t.source == source]
        self.assertAlmostEqual(shifted.t_ms[500], (gap_row[0] - self.start) / 1e6 + 12_500, places=6)

    def lineruns(self, parsed):
        """The runs that web/js/tracks.js (makeSeries -> lineRuns) draws for the first track of a parsed file: the viewer's own code, copied to a temp folder."""
        t0 = parsed.t_ns[0]
        t_ms = [(ns - t0) / 1e6 for ns in parsed.t_ns]
        v = [None if x != x else x for x in parsed[0].v]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            for name in ("tracks.js", "units.js"):
                shutil.copy(ROOT / "gazewake" / "web" / "js" / name, Path(d) / name)
            (Path(d) / "package.json").write_text('{"type":"module"}', encoding="utf-8")
            script = ("import { makeSeries } from './tracks.js';\nimport { readFileSync } from 'node:fs';\n"
                      "const d = JSON.parse(readFileSync(0, 'utf8'));\n"
                      "const s = makeSeries({ id: 'x', kind: 'line', label: 'x', unit: '', dt_ms: null }, { t_ms: d.t, v: d.v }, 0);\n"
                      "console.log(JSON.stringify(Array.from(s.runs)));\n")
            r = subprocess.run([NODE, "--input-type=module", "-e", script], input=json.dumps({"t": t_ms, "v": v}), capture_output=True, text=True, cwd=d, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        return json.loads(r.stdout)

    @unittest.skipUnless(NODE, "node is not installed: the gap row is NOT confirmed to break the line")
    def test_the_viewer_breaks_the_line_at_the_gap_row_and_only_because_of_it(self):
        run = self.record(skip={500})
        with_row = signals.parse_signals(self.signals_path(run), "UTC")
        self.assertEqual(self.lineruns(with_row), [0, 500, 501, 1000], "the line is cut at row 500, the gap row")
        # the control: the same file with the gap row taken out is drawn straight across the hole (two neighbours 2 periods apart are below the 2.5 that the viewer takes for a break)
        gap_t = run["expected"][499][0] + 1
        text = self.signals_path(run).read_bytes().decode("utf-8")
        kept = [line for line in text.split("\r\n") if not line.startswith(str(gap_t) + ",")]
        self.assertEqual(len(kept), len(text.split("\r\n")) - 1, "exactly the gap row is taken out")
        without = signals.parse_signals("\r\n".join(kept).encode("utf-8"), "UTC", name="simulated_sine")
        self.assertEqual(without.rows, 999)
        self.assertEqual(self.lineruns(without), [0, 999], "no row, no break")
        whole = self.record()
        self.assertEqual(self.lineruns(signals.parse_signals(self.signals_path(whole), "UTC")), [0, 1000], "a session without a hole is one line")

    # ---- a crash, parts, kinds, labels
    def test_a_session_that_was_cut_off_is_rebuilt_into_the_same_files_as_one_that_was_stopped(self):
        clean = self.record(skip={500})
        cut = self.record(skip={500}, end="crash")
        self.assertEqual(R.list_sessions(cut["home"], now_ns=self.start + 10 ** 12)[0]["state"], "interrupted")
        self.assertEqual(R.signal_files(cut["home"], cut["id"]), [])
        s = R.rebuild(cut["home"], cut["id"])
        self.assertEqual((s["state"], s["stopped_reason"], s["recovered"], s["streams"][0]["rows"], s["streams"][0]["exported_rows"]), ("closed", "interrupted", True, 999, 1000))
        self.assertEqual(self.signals_path(cut).read_bytes(), self.signals_path(clean).read_bytes(), "the same bytes, whether the recording was stopped or cut off after its last write")
        sess = self.open_session(self.signals_path(cut))
        (track,) = self.imported(sess)
        self.assertEqual((len(track.t_ms), track.group), (1000, "Imported: simulated_sine"))

    def test_a_long_session_in_parts_opens_with_every_part_read_whole(self):
        run = self.record(limits=R.PartLimits(max_rows=400))
        self.assertEqual(run["summary"]["streams"][0]["parts"], 3)
        paths = R.signal_files(run["home"], run["id"])
        self.assertEqual([p.name for p in paths], ["simulated_sine_p001.csv", "simulated_sine_p002.csv", "simulated_sine_p003.csv"])
        sess = self.open_session(*paths)
        tracks = self.imported(sess)
        self.assertEqual([(t.group, len(t.t_ms)) for t in tracks], [("Imported: simulated_sine_p001", 400), ("Imported: simulated_sine_p002", 400), ("Imported: simulated_sine_p003", 200)])
        self.assertEqual([n for n in sess._notes if "could not" in n or "same time" in n or "not used" in n], [])
        joined = [t for tr in tracks for t in tr.t_ms]
        self.assertTrue(all(b > a for a, b in zip(joined, joined[1:])), "the parts follow one another")
        for i, (t, v) in enumerate(run["expected"]):
            self.assertAlmostEqual(joined[i], (t - self.start) / 1e6, places=6)
        self.assertEqual({a["source"] for a in sess.alignment_sources()} >= {f"imported: simulated_sine_p00{k}" for k in (1, 2, 3)}, True, "each part is shifted by itself")

    def test_a_real_kind_says_untested_in_the_group_and_in_the_names(self):
        run = self.record(kind="serial")
        path = self.signals_path(run)
        self.assertEqual(path.name, "untested_serial_belt.csv")
        sess = self.open_session(path)
        (track,) = self.imported(sess)
        self.assertEqual((track.group, track.source, track.id), ("Imported: untested_serial_belt", "imported: untested_serial_belt", "sig_untested_serial_belt_sine"))
        self.assertEqual(run["summary"]["streams"][0]["verification"]["status"], "unverified")
        self.assertNotIn("simulated", track.group)

    def test_a_label_with_a_unit_and_letters_outside_ascii_reads_back_as_written(self):
        run = self.record(channel=("Gr\u00f6\u00dfe", "\u00b0C"))
        path = self.signals_path(run)
        parsed = signals.parse_signals(path, "UTC")
        self.assertEqual((parsed.notes, parsed[0].label, parsed[0].unit), ([], "Gr\u00f6\u00dfe", "\u00b0C"))
        self.assertEqual(path.read_bytes().split(b"\r\n")[0], "timestamp [ns],Gr\u00f6\u00dfe [\u00b0C]".encode("utf-8"))
        (track,) = self.imported(self.open_session(path))
        self.assertEqual((track.label, track.unit), ("Gr\u00f6\u00dfe", "\u00b0C"))

    def test_the_stopped_session_names_nothing_about_the_person_and_keeps_the_label_in_the_summary(self):
        run = self.record(label_text="P07")
        root = run["home"] / "live"
        self.assertFalse([p for p in root.rglob("*") if "P07" in p.name])
        self.assertEqual(R.list_sessions(run["home"])[0]["label"], "P07")
        self.assertEqual(R.session_summary(run["home"], run["id"])["streams"][0]["stem"], "simulated_sine")


class StampsThatRepeat(unittest.TestCase):
    """The negative control, through the recorder: a source that stamps its rows with the stepping wall clock (and not with live.Stream) repeats times. The viewer would keep
    the first row of a time and silently drop the rest; the recorder leaves such rows out itself and says so in its own words."""

    def test_rows_with_repeated_times_are_left_out_and_counted(self):
        start = 1_700_000_000 * NS
        rows = [L.Sample(O.quantised(start + k * P, O.TICK), (float(k),), 0, 0) for k in range(1, 2001)]     # 2,000 rows at 200 Hz stamped by a clock that steps every 15.625 ms
        distinct = len({s.t_ns for s in rows})
        self.assertEqual(distinct, 641)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            home = Path(d) / "home"

            class Clock:
                def now_ns(self):
                    return start

                def drift_ns(self):
                    return 0
            rec = R.Recorder.start(home, [make_source()], clock=Clock())
            try:
                rec.append_samples("sine", rows, start + NS)
                s = rec.stop("user")
            finally:
                rec.abandon()
            st = s["streams"][0]
            self.assertEqual((st["rows"], st["exported_rows"]), (2000, 641))
            self.assertEqual(st["notes"], ["1359 rows had a time that was not later than the row before, so they were left out of the files for the viewer."])
            path = R.signal_files(home, rec.id)[0]
            parsed = signals.parse_signals(path, "UTC")
            self.assertEqual((parsed.rows, parsed.notes), (641, []), "the file the viewer reads is clean: nothing for the viewer to drop")
            # the control: the raw rows written as they are would have been dropped by the viewer, with its own note
            lines = ["timestamp [ns],Sine [a.u.]"] + [f"{s.t_ns},{s.values[0]!r}" for s in rows]
            direct = signals.parse_signals("\n".join(lines).encode("utf-8"), "UTC", name="x")
            self.assertEqual(direct.rows, 641)
            self.assertTrue(any("1359 rows had the same time" in n for n in direct.notes), direct.notes)


# ---------------------------------------------------------------------------------------------------------------------------------
# through the real hub (live_hub.py), driven by hand with a manual clock
# ---------------------------------------------------------------------------------------------------------------------------------
@unittest.skipUnless(live_hub is not None, "live_hub.py is not there: the recorder is NOT run through the real hub")
class ThroughTheHub(unittest.TestCase):
    """The hub makes the rows and gaps (its own Stream, its own events); a listener of a few lines hands them to the recorder, as the routes will. The same oracle judges the file."""

    class Manual:
        def __init__(self, t):
            self.t = t

        def now_ns(self):
            return self.t

        def drift_ns(self):
            return 0

    @staticmethod
    def make_script(clock, limit):
        class Script(live_sources.Source):
            """Batches of four readings, one per read(), 20 ms apart; `limit` readings in all, then silence."""

            def __init__(self):
                self.n, self.limit, self.arrivals = 0, limit, []

            def read(self, max_wait_s):
                if self.n >= self.limit:
                    clock.t += round(max_wait_s * NS)
                    return []
                clock.t += 20_000_000
                got = list(range(self.n, min(self.n + 4, self.limit)))
                self.arrivals.append((clock.t, got))
                self.n += 4
                return [L.Reading((value_of(m),), m) for m in got]
        return Script()

    def run_hub(self, tell_new_run=True):
        start = 1_700_000_000 * NS
        clock = self.Manual(start)
        script = self.make_script(clock, 500)
        cfg = make_source()
        hub = live_hub.Hub([cfg], clock=clock, wait=lambda stop, seconds: False, factory=lambda c, ctx: script, atexit_hook=False)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "home"
        rec = R.Recorder.start(home, [cfg], label="P07", clock=clock)
        self.addCleanup(rec.abandon)

        def listener(ev):
            if ev.kind == "start":
                if tell_new_run:
                    rec.new_run(ev.source_id)
            else:
                rec.append_gaps(ev.source_id, ev.gaps, ev.at_ns)
                rec.append_samples(ev.source_id, ev.samples, ev.at_ns)

        hub.add_listener(listener)
        first = hub.start("sine", thread=False)
        while script.n < script.limit:
            first.step()
        hub.stop("sine")                                                       # the closing gaps and the end event reach the recorder before the recorder is stopped
        clock.t += 2 * NS                                                       # the source is off for two seconds
        script.limit = 1000
        second = hub.start("sine", thread=False)
        while script.n < script.limit:
            second.step()
        hub.stop("sine")
        summary = rec.stop("user")
        expected = []
        for arrival, got in script.arrivals:
            for j, m in enumerate(got):
                expected.append((arrival - (len(got) - 1 - j) * P, m))
        return home, rec, summary, expected, script

    def test_two_runs_of_one_source_in_one_recording_leave_one_gap_between_them(self):
        home, rec, summary, expected, script = self.run_hub()
        self.assertEqual(len(expected), 1000)
        t_last, t_first = expected[499][0], expected[500][0]
        self.assertEqual(t_first - t_last, 2_005_000_000, "2 s off, and the first row of a batch of four lies 15 ms before the batch")
        missing = (t_first - t_last + P // 2) // P - 1
        self.assertEqual(missing, 400)
        st = summary["streams"][0]
        self.assertEqual((st["rows"], st["exported_rows"], st["gaps"], st["gap_kinds"], st["missing"], st["parts"], st["notes"]), (1000, 1001, 1, {"disconnect": 1}, 400, 1, []))
        rows = [(t, (value_of(m),)) for t, m in expected[:500]] + [(t_last + 1, None)] + [(t, (value_of(m),)) for t, m in expected[500:]]
        path = R.signal_files(home, rec.id)[0]
        self.assertEqual(path.read_bytes(), O.csv_text(["timestamp [ns]", "Sine [a.u.]"], rows).encode("utf-8"))
        gaps = (home / "live" / "sessions" / rec.id / "gaps.csv").read_bytes().decode("utf-8").split("\n")
        self.assertEqual(gaps[1], f"sine,disconnect,{t_last},{t_first},400,The connection to the source was lost; no values arrived in between.")
        parsed = signals.parse_signals(path, "UTC")
        self.assertEqual((parsed.rows, parsed.notes), (1001, []))

    def test_without_new_run_the_hole_between_two_runs_is_not_in_the_list_of_gaps(self):
        """The control, and the trap for the routes: the hub makes a new stream for every start, so only new_run() tells the recorder about the hole."""
        home, rec, summary, expected, script = self.run_hub(tell_new_run=False)
        st = summary["streams"][0]
        self.assertEqual((st["rows"], st["exported_rows"], st["gaps"]), (1000, 1000, 0))


# ---------------------------------------------------------------------------------------------------------------------------------
# the checks above are worth something only if they can fail: mutated copies of the recorder (never the real file) must fail the tests named for them
# ---------------------------------------------------------------------------------------------------------------------------------
SOURCE = (ROOT / "gazewake" / "live_recorder.py").read_text(encoding="utf-8")
MUTATIONS = [
    # (what is broken, text to change, replacement, the tests that must notice)
    ("no gap row", "if cur is not None and cur.data_rows and pending_gap is None:", "if False:",
     ["test_one_missing_reading_gives_the_gap_row_between_its_neighbours", "test_the_viewer_breaks_the_line_at_the_gap_row_and_only_because_of_it"]),
    ("gap row at the wrong time", 'pending_gap = (str(t) + "," * n + "\\r\\n").encode("ascii")', 'pending_gap = (str(t + 1) + "," * n + "\\r\\n").encode("ascii")',
     ["test_one_missing_reading_gives_the_gap_row_between_its_neighbours"]),
    ("six digits for a value", 'line = (",".join([str(t)] + [live.format_value(v) for v in values]) + "\\r\\n").encode("utf-8")',
     'line = (",".join([str(t)] + [("%.6g" % v if v is not None else "") for v in values]) + "\\r\\n").encode("utf-8")',
     ["test_the_sine_arrives_as_1000_rows_at_their_times_in_a_group_that_says_simulated"]),
    ("flags not written", "             live.flags_to_text(s.flags)]", '             ""]', ["test_the_sine_arrives_as_1000_rows_at_their_times_in_a_group_that_says_simulated"]),
    ("arrival time instead of the row's time", "return live.Sample(int(t), tuple(values), f, int(arrival),", "return live.Sample(int(arrival), tuple(values), f, int(arrival),",
     ["test_the_sine_arrives_as_1000_rows_at_their_times_in_a_group_that_says_simulated"]),
    ("the parts are numbered without three digits", "        name = live.part_stem(spec.stem, k, total)", '        name = spec.stem if total == 1 else f"{spec.stem}_{k}"',
     ["test_a_long_session_in_parts_opens_with_every_part_read_whole"]),
    ("the stem is the id", "    stem = live.stem_for(kind, sid)\n    if len(stem)", "    stem = sid\n    if len(stem)",
     ["test_the_sine_arrives_as_1000_rows_at_their_times_in_a_group_that_says_simulated", "test_a_real_kind_says_untested_in_the_group_and_in_the_names"]),
    ("rows with repeated times are not counted", "            if live.is_exportable(s):\n                offered[0] += 1\n", "            if False:\n                offered[0] += 1\n",
     ["test_rows_with_repeated_times_are_left_out_and_counted"]),
    ("a rebuilt session stays 'recording'", '    data["state"] = "closed"\n    data["rebuilds"]', '    data["state"] = "recording"\n    data["rebuilds"]',
     ["test_a_session_that_was_cut_off_is_rebuilt_into_the_same_files_as_one_that_was_stopped"]),
    ("a source started again leaves no gap", "            if st.new_run and not lines:\n", "            if False:\n", ["test_two_runs_of_one_source_in_one_recording_leave_one_gap_between_them"]),
    ("a rebuild forgets the gaps", "    f = files.open_read(session_dir / GAPS_FILE)\n    if f is None:", "    f = None\n    if f is None:",
     ["test_a_session_that_was_cut_off_is_rebuilt_into_the_same_files_as_one_that_was_stopped", "test_one_missing_reading_gives_the_gap_row_between_its_neighbours"]),
]
OWNER = {"test_rows_with_repeated_times_are_left_out_and_counted": "StampsThatRepeat", "test_two_runs_of_one_source_in_one_recording_leave_one_gap_between_them": "ThroughTheHub",
         "test_without_new_run_the_hole_between_two_runs_is_not_in_the_list_of_gaps": "ThroughTheHub"}


def load_mutant(needle, replacement):
    import types
    assert SOURCE.count(needle) == 1, f"the text to change must occur once in the source, found {SOURCE.count(needle)}: {needle[:80]!r}"
    assert needle != replacement
    module = types.ModuleType("gazewake.live_recorder_mutant")
    module.__package__ = "gazewake"
    sys.modules[module.__name__] = module                                        # a NamedTuple looks its module up by name
    try:
        exec(compile(SOURCE.replace(needle, replacement), "live_recorder_mutant.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(module.__name__, None)
    return module


class Mutations(unittest.TestCase):
    def run_named(self, names, mutant):
        import io
        from unittest import mock
        here = sys.modules[__name__]
        ids = [f"{OWNER.get(n, 'RoundTrip')}.{n}" for n in names]
        suite = unittest.defaultTestLoader.loadTestsFromNames(ids, here)
        with mock.patch.object(here, "R", mutant):
            return unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)

    def test_the_tests_pass_on_the_real_recorder(self):
        names = sorted({n for m in MUTATIONS for n in m[3]})
        result = self.run_named(names, R)
        self.assertEqual((result.failures, result.errors), ([], []))
        self.assertEqual(result.testsRun, len(names))

    def test_every_mutant_is_noticed_by_the_tests_named_for_it(self):
        for what, needle, replacement, names in MUTATIONS:
            with self.subTest(what):
                result = self.run_named(names, load_mutant(needle, replacement))
                self.assertEqual(result.testsRun, len(names))
                noticed = {t.id().rsplit(".", 1)[1] for t, _ in result.failures + result.errors}
                skipped = {t.id().rsplit(".", 1)[1] for t, _ in result.skipped}
                need = {n for n in names if n not in skipped}
                self.assertTrue(need, "every test named is skipped")
                self.assertTrue(noticed & need, f"no test noticed: {what}")


if __name__ == "__main__":
    unittest.main()
