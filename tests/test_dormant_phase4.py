"""Dormancy of the three second halves of Phase 4 (planned release 0.8.0): the clap search part 2 (gazewake/motion_match.py, api_motion_match.py), the imported surfaces of the
Areas tab (gazewake/aoi_surface.py, used by api_aoi.py) and the physiology section of the Statistics tab (gazewake/physio.py, api_physio.py).

EVERYTHING HERE IS MADE UP. The exports, the signals files and the surface tables are written by this test (tests/synthetic.py); no real recording, no real wristband file and no
real surface export was used or exists in the pilot data. What is proven is a property of the program, not of any real file: with none of the three inputs present, the three
features show nothing and do nothing.

WHAT "DORMANT" MEANS HERE (the rules of the phase, each pinned below):
  1. loading the feature modules prints nothing and creates nothing (a fresh process, an empty home folder, an empty working folder);
  2. a real server over exports with NO imported signals, NO surfaces folder and NO physiology track answers every route that existed before Phase 4 with exactly the same bytes
     as the same server built without the new pieces (status, headers and body, with the secret address and the recording ids written out the same way); the ONE allowed
     difference is the list `features` of the session answer, which holds two more names, motion_match and physio;
  3. serving those answers prints nothing and writes nothing that the server without the new pieces would not write;
  4. the new routes answer, when asked, with plain sentences that name nothing (a 412 for the imported surfaces, empty lists for the physiology candidates, a refusal for a source
     that is not there);
  5. the page does not load the files of the new features when it starts (index.html and the modules it imports statically).

HOW THE BASELINE IS BUILT. The same test file runs as a small program (`--probe`, see probe_main) in a fresh Python process, so that gazewake can be loaded in two ways from the
same folder. Baseline: features.FEATURE_MODULES without api_motion_match and api_physio, and the one hook of the surfaces cut out (api_aoi._imported_summary returns None and the
route aoi/imported is taken out of the route table): that is the route set of Phase 3. As shipped: nothing taken out. The probe asks both servers the same requests, records every
answer, and prints nothing itself. Recording ids and the secret address are random per run: they are written as <rid1>, <rid2> and <token> in the records.
WHAT THIS DOES NOT PROVE: the baseline shares every other line of the working tree with the shipped run, so a Phase 4 edit of some OTHER shared file (session.py, library.py ...)
cannot show up here; the probe takes a `--root`, so a one-off run against `git archive HEAD gazewake` (read-only for git) covers that (the person who runs the phase does it once;
it is not a test because it would stop meaning anything the day Phase 4 is committed). "The page asks for nothing" cannot be proven in plain Python: item 5 is a static check, and
tools/selftest_phase4.py proves it in a real browser from the server's request log.

THE CHECKS CAN FAIL. Every judgement goes through judge(); the tests assert that it finds nothing in the real tree AND that it finds the right thing in copies of the package with one
deliberate fault each (a printed line at import, a line on stderr, a folder made at import, a dormant answer that changed, a feature name that leaked); the static check of the page
is run on a damaged copy of the web folder too. A control world WITH the inputs shows that the comparison does see a difference when there is one.

Run:  python -I -B -X utf8 tests/test_dormant_phase4.py
"""
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402  (tests/: no gazewake import at the top: in probe mode gazewake must come from --root)

NEW_FEATURES = {"motion_match", "physio"}                    # the names the session lists in addition once the new modules are loaded; the only allowed difference
DROPPED = "motion_match,physio"                              # the modules left out of the baseline: gazewake.api_motion_match and gazewake.api_physio
NS = 1_000_000_000
# the made-up recordings (study layout: <YYMMDD>/<P..>/eyetracker/export.zip); the first one gets the inputs in the control world
WALKS = (("270720", "P01", 1), ("270721", "P02", 2))
SECONDS = 60

# the header strings the surface reader assumes, spelled out here on their own (a file with other names is left out with a sentence, so a test that copied the program's own
# constants could not notice a change of them)
SURFACE_GAZE_HEAD = "timestamp [ns],gaze position on surface x [normalized],gaze position on surface y [normalized],gaze detected on surface"
SURFACE_FIXATION_HEAD = "start timestamp [ns],fixation x [normalized],fixation y [normalized],fixation detected on surface"


# =====================================================================================================================
# the made-up world
# =====================================================================================================================
def build_world(dst: Path, with_inputs: bool = False) -> dict:
    """<dst>/SampleWalks/<day>/<P..>/eyetracker/export.zip for two walks, <dst>/urban_heat.sqlite for the first, and (with_inputs) next to the zip of P01 a folder `signals` with a
    made-up skin conductance file (4 values per second, unit uS) and a made-up accelerometer file, and a folder `surfaces` with two made-up tables. Returns what was written."""
    infos = []
    for day, part, seed in WALKS:
        folder = dst / "SampleWalks" / day / part / "eyetracker"
        folder.mkdir(parents=True)
        infos.append(synthetic.build_export_zip(folder / "export.zip", seconds=SECONDS, deflate=False, seed=seed))
    synthetic.build_urban_heat_db(dst / "urban_heat.sqlite", export=infos[0])
    first = dst / "SampleWalks" / WALKS[0][0] / WALKS[0][1] / "eyetracker"
    if with_inputs:
        start = infos[0]["start_ns"]
        (first / "signals").mkdir()
        eda = ["timestamp_ns,Skin conductance [uS]"] + [f"{start + k * NS // 4},{2.0 + 0.001 * k:.4f}" for k in range(SECONDS * 4)]
        (first / "signals" / "eda.csv").write_text("\n".join(eda) + "\n", encoding="utf-8")
        swing = ["timestamp_ns,acc x [g],acc y [g],acc z [g]"] + [f"{start + k * NS // 25},{0.1 * (k % 5):.3f},0.0,1.0" for k in range(SECONDS * 25)]
        (first / "signals" / "swing.csv").write_text("\n".join(swing) + "\n", encoding="utf-8")
        (first / "surfaces").mkdir()
        gaze = [SURFACE_GAZE_HEAD] + [f"{ns},0.5,0.5,true" for ns in infos[0]["gaze_ns"][:50]]
        (first / "surfaces" / "table_gaze.csv").write_text("\n".join(gaze) + "\n", encoding="utf-8")
        fix = [SURFACE_FIXATION_HEAD] + [f"{f['start_ns']},0.5,0.5,true" for f in infos[0]["fixations"][:5]]
        (first / "surfaces" / "table_fixations.csv").write_text("\n".join(fix) + "\n", encoding="utf-8")
    return {"infos": infos, "first": first}


# =====================================================================================================================
# the probe: one server, a fixed list of requests, the answers written to a file
# =====================================================================================================================
def probe_main(argv: list[str]) -> int:
    """Runs in a fresh Python process: python -I -B -X utf8 tests/test_dormant_phase4.py --probe <package root> <world> <home> <out.json> <dropped modules> <cut surfaces hook 0|1>.
    Prints NOTHING (the parent judges stdout and stderr): its result is the JSON file."""
    root, world, home, out_path, dropped, cut = argv[0], argv[1], argv[2], argv[3], [x for x in argv[4].split(",") if x], argv[5] == "1"
    sys.path.insert(0, root)
    os.environ["GAZEWAKE_HOME"] = home
    for key in ("GAZEWAKE_FEATURES", "GAZEWAKE_DEBUG", "GAZEWAKE_SELFTEST_WEB", "GAZEWAKE_GUARD_TREE"):
        os.environ.pop(key, None)
    from gazewake import features                                        # (only routes is imported by this)
    features.FEATURE_MODULES = tuple(m for m in features.FEATURE_MODULES if m.rsplit(".", 1)[-1].removeprefix("api_") not in dropped)
    from gazewake import library, routes, server                         # importing server runs features.load() with the list above
    if cut:
        from gazewake import api_aoi
        if hasattr(api_aoi, "_imported_summary"):
            api_aoi._imported_summary = lambda req, session: None       # the one hook of the surfaces in an existing answer (GET aoi)
        routes._ROUTES[:] = [r for r in routes._ROUTES if not r.regex.pattern.endswith("/aoi/imported")]
    entries = library.scan(os.path.join(world, "SampleWalks"), db_path=os.path.join(world, "urban_heat.sqlite"))
    srv = server.GazeWakeServer(list(entries), annotations_dir=os.path.join(home, "notes"))
    srv.start_in_thread()
    port, token = srv.server_address[1], srv.token
    rids = [e.rid for e in entries]
    names = {token: "<token>", f"127.0.0.1:{port}": "<port>"} | {rid: f"<rid{i}>" for i, rid in enumerate(rids, 1)}

    def norm(raw: bytes) -> bytes:
        for real, name in names.items():
            raw = raw.replace(real.encode("utf-8"), name.encode("utf-8"))
        return raw

    answers: dict[str, dict] = {}
    requested: list[tuple[str, str]] = []

    def call(label: str, method: str, rel: str, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
        headers = {"Host": f"127.0.0.1:{port}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
        c.request(method, f"/t/{token}/{rel}", body=data, headers=headers)
        r = c.getresponse()
        raw = r.read()
        shown = {k.lower(): norm(v.encode("utf-8")).decode("utf-8") for k, v in r.getheaders() if k.lower() != "date"}
        c.close()
        requested.append((method, rel.split("?", 1)[0]))
        answers[label] = {"status": r.status, "headers": shown, "body": base64.b64encode(norm(raw)).decode("ascii")}
        return r.status, raw

    r1, r2 = rids[0], rids[1]
    for rel in ("", "compare", "api/library", "api/recordings", "api/compare.csv", "api/stats/tidy_long.csv", "api/stats/walks_wide.csv", "api/stats/codebook.csv", "api/stats/bundle.zip",
                "api/stats/variables", "api/stats/labels", "no/such/page", "api/rec/0123456789abcdef/session", "api/rec/0123456789abcdef/metrics", "api/stats/nothing"):
        call(f"GET {rel}", "GET", rel)
    per_recording = ("session", "world", "tracks", "lanes", "route", "gaze.bin", "meta", "annotations", "export/annotations.csv", "export/table.csv", "metrics",
                     "metrics?t0=5000&t1=25000", "metrics?t0=zzz", "gazemap", "export/segments.csv", "compare", "alignment", "aoi", "aoi/metrics", "aoi/metrics?t0=5000&t1=25000",
                     "aoi/heatmap?aoi=nope", "export/aoi.csv", "clap/setup", "clap/audio_plan", "clap/audio.aac", "stats", "export/tidy_long.csv", "export/walks_wide.csv",
                     "export/codebook.csv", "export/bundle.zip")
    for i, rid in enumerate((r1, r2), 1):
        for rel in per_recording:
            call(f"GET rec{i} {rel}", "GET", f"api/rec/{rid}/{rel}")
    # the writes that existed before Phase 4, and what they change
    call("POST stats compare groups", "POST", "api/stats/compare", {"design": "groups", "groups": [[r1], [r2]], "variables": ["fixations_per_min", "blinks_per_min"]})
    call("POST stats compare paired", "POST", "api/stats/compare", {"design": "paired", "pairs": [[r1, r2]], "variables": ["fixation_count"]})
    call("POST clap/sound with no sound", "POST", f"api/rec/{r1}/clap/sound", {"x": 1})
    call("PUT aoi with no area", "PUT", f"api/rec/{r1}/aoi", {"revision": None, "scene_px": [1600, 1200], "areas": []})
    call("PUT annotations with no item", "PUT", f"api/rec/{r1}/annotations", {"revision": None, "items": []})
    status, raw = call("GET alignment for the save", "GET", f"api/rec/{r1}/alignment")
    doc = json.loads(raw)
    shifts = {s["source"]: 12.5 for s in doc.get("sources", [])[:1]}
    call("PUT alignment", "PUT", f"api/rec/{r1}/alignment", {"revision": doc.get("revision"), "offsets_s": shifts})
    for rel in ("session", "tracks", "metrics", "alignment", "compare", "aoi", "stats", "export/table.csv"):
        call(f"after a saved shift: GET rec1 {rel}", "GET", f"api/rec/{r1}/{rel}")
    # the Survey routes (Phase 5, built in, so they are in the baseline too): reads, and writes that change nothing (an unknown questionnaire, an empty text)
    call("GET survey list", "GET", "api/survey/list")
    for i, rid in enumerate((r1, r2), 1):
        for rel in ("survey", "survey?survey=nothing", "survey/answers.csv?survey=nothing", "survey/table_with_survey.csv?survey=nothing"):
            call(f"GET rec{i} {rel}", "GET", f"api/rec/{rid}/{rel}")
    call("POST survey check", "POST", "api/survey/check", {"text": ""})
    call("PUT survey with no text", "PUT", "api/survey/nothing", {"etag": None, "text": ""})
    call("PUT survey remove of none", "PUT", "api/survey/nothing/remove", {"etag": "0" * 16})
    call("PUT survey answers of an unknown questionnaire", "PUT", f"api/rec/{r1}/survey", {"revision": None, "survey": "nothing", "set": []})
    call("POST survey import preview of none", "POST", f"api/rec/{r1}/survey/import/preview", {"survey": "nothing", "file": ""})
    call("POST survey import commit of none", "POST", f"api/rec/{r1}/survey/import/commit", {"survey": "nothing", "file": ""})
    uncovered = sorted(r.regex.pattern for r in routes._ROUTES
                       if not any(m in r.methods and r.regex.fullmatch(rest) for m, rest in requested))
    result = {"answers": answers, "features": sorted(routes.FEATURES), "routes": sorted(r.regex.pattern for r in routes._ROUTES), "uncovered": uncovered}
    Path(out_path).write_text(json.dumps(result), encoding="utf-8")
    srv.shutdown()
    srv.server_close()
    return 0


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--probe":
    sys.exit(probe_main(sys.argv[2:]))


# =====================================================================================================================
# running the probe and judging it (the parent)
# =====================================================================================================================
def tree(*roots: tuple[str, Path]) -> dict[str, str]:
    """Every file and folder below the given roots: '<label>/<relative path>' -> 'dir' or 'sha1:size'. Reading only."""
    out = {}
    for label, base in roots:
        for p in sorted(Path(base).rglob("*")):
            rel = f"{label}/{p.relative_to(base).as_posix()}"
            out[rel] = "dir" if p.is_dir() else f"{hashlib.sha1(p.read_bytes()).hexdigest()}:{p.stat().st_size}"
    return out


class Run:
    """One probe run: its answers, what it printed, the folders it left behind."""

    def __init__(self, name, root, template: Path, scratch: Path, dropped: str, cut: bool):
        self.name = name
        self.world, self.home = scratch / name / "world", scratch / name / "home"
        shutil.copytree(template, self.world)
        (self.home / "notes").mkdir(parents=True)
        self.before = tree(("world", self.world), ("home", self.home))
        out = scratch / name / "answers.json"
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--probe", str(root), str(self.world), str(self.home), str(out), dropped, "1" if cut else "0"]
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, cwd=str(scratch))
        self.stdout, self.stderr, self.code = done.stdout, done.stderr, done.returncode
        self.data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"answers": {}, "features": [], "routes": [], "uncovered": []}
        self.after = tree(("world", self.world), ("home", self.home))

    @property
    def answers(self) -> dict:
        return self.data["answers"]

    @property
    def features(self) -> list:
        return self.data["features"]

    def created(self) -> dict:
        return {k: v for k, v in self.after.items() if self.before.get(k) != v}


def body_of(answer: dict) -> bytes:
    return base64.b64decode(answer["body"])


def without_new_features(answer: dict) -> tuple[dict, bytes, str]:
    """(headers, body, problem) of a session answer with the two new names taken out of `features`, written the way the server writes JSON. The body is parsed and written
    again with the server's own settings (compact, ASCII); the problem is not empty when the answer is not that."""
    raw = body_of(answer)
    doc = json.loads(raw)
    again = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if again != raw:
        return answer["headers"], raw, "the session answer is not in the server's own JSON form"
    doc["features"] = [f for f in doc["features"] if f not in NEW_FEATURES]
    stripped = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return {k: v for k, v in answer["headers"].items() if k != "content-length"}, stripped, ""


def is_session(label: str) -> bool:
    return label.endswith(" session")


def judge(base: Run, run: Run) -> list[str]:
    """What is wrong with `run` when it is compared with the baseline `base` (an empty list: nothing). Every rule of the module text, one sentence each."""
    problems = []
    for name, got in (("stdout", run.stdout), ("stderr", run.stderr)):
        if got:
            problems.append(f"{run.name}: the server and the requests printed on {name}: {got[:160]!r}")
    if run.code != 0:
        problems.append(f"{run.name}: the probe ended with code {run.code}")
    for label, want in base.answers.items():
        have = run.answers.get(label)
        if have is None:
            problems.append(f"{label}: no answer in {run.name}")
            continue
        if is_session(label):
            headers, body, why = without_new_features(have)
            if why:
                problems.append(f"{label}: {why}")
            want_headers = {k: v for k, v in want["headers"].items() if k != "content-length"}
            if (have["status"], headers, body) != (want["status"], want_headers, body_of(want)):
                problems.append(f"{label}: differs from the baseline in more than the list of features")
        elif have != want:
            same = "status" if have["status"] != want["status"] else "headers" if have["headers"] != want["headers"] else "body"
            problems.append(f"{label}: the {same} differs from the baseline")
    for label in run.answers:
        if label not in base.answers:
            problems.append(f"{label}: asked of {run.name} but not of the baseline")
    added = sorted(set(run.features) - set(base.features))
    if set(added) != NEW_FEATURES or set(base.features) - set(run.features):
        problems.append(f"the feature names differ by {added} (only {sorted(NEW_FEATURES)} may be added), missing {sorted(set(base.features) - set(run.features))}")
    if run.created() != base.created():
        odd = sorted(set(run.created()) ^ set(base.created()))[:5] or sorted(k for k in run.created() if run.created()[k] != base.created().get(k))[:5]
        problems.append(f"the files and folders made or changed differ from the baseline: {odd}")
    return problems


class Probes(unittest.TestCase):
    """The real tree as shipped and as the baseline, twice each (a repeat run shows what differs without any change of the code), on the dormant world."""
    scratch = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw dormant4 ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        cls.written = build_world(cls.template)
        cls.baseline = Run("baseline", ROOT, cls.template, cls.scratch, DROPPED, True)
        cls.baseline2 = Run("baseline2", ROOT, cls.template, cls.scratch, DROPPED, True)
        cls.shipped = Run("shipped", ROOT, cls.template, cls.scratch, "", False)
        cls.shipped2 = Run("shipped2", ROOT, cls.template, cls.scratch, "", False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # ---- the comparison itself must mean something
    def test_the_probe_ran_and_asked_a_lot(self):
        for run in (self.baseline, self.baseline2, self.shipped, self.shipped2):
            self.assertEqual((run.code, run.stdout, run.stderr), (0, "", ""), run.name)
            self.assertGreater(len(run.answers), 85, run.name)
        statuses = {a["status"] for a in self.baseline.answers.values()}
        self.assertTrue({200, 400, 404} <= statuses, statuses)                # answers of every kind are compared: pages, data, files, refusals
        self.assertIn(200, {a["status"] for l, a in self.baseline.answers.items() if l.startswith("POST stats compare")})
        self.assertEqual(self.baseline.answers["GET rec1 session"]["status"], 200)

    def test_two_runs_of_the_same_code_give_the_same_answers(self):
        """CONTROL: nothing but the random ids and the secret address differs between two runs of the same code (they are written as <rid1>, <rid2> and <token>); a comparison
        of different code is only worth something if this holds."""
        for one, two in ((self.baseline, self.baseline2), (self.shipped, self.shipped2)):
            odd = [label for label in one.answers if one.answers[label] != two.answers.get(label)]
            self.assertEqual(odd, [], f"{one.name} against {two.name}: answers that differ without any change of the code")
            self.assertEqual(one.created(), two.created())
            self.assertEqual(one.features, two.features)

    def test_the_baseline_has_the_route_set_of_phase_3_and_the_probe_asked_every_route_of_it(self):
        base_routes = set(self.baseline.data["routes"])
        shipped_routes = set(self.shipped.data["routes"])
        new = sorted(shipped_routes - base_routes)
        self.assertEqual(len(new), 5, new)                                    # clap/match, aoi/imported, physio/candidates, physio/eda, physio/ibi
        for part in ("clap/match", "aoi/imported", "physio/candidates", "physio/eda", "physio/ibi"):
            self.assertEqual(len([p for p in new if p.endswith(part)]), 1, (part, new))
        self.assertEqual(base_routes - shipped_routes, set())
        self.assertEqual(self.baseline.data["uncovered"], [], "a route of the baseline that this test never asks: add a request to probe_main")
        self.assertEqual(sorted(self.shipped.data["uncovered"]), sorted(new), "as shipped, exactly the five new routes are not asked here")

    # ---- the rules
    def test_every_existing_answer_is_identical_to_the_baseline_except_the_list_of_features(self):
        self.assertEqual(judge(self.baseline, self.shipped), [])
        self.assertEqual(judge(self.baseline, self.shipped2), [])

    def test_the_session_lists_exactly_two_more_names(self):
        self.assertEqual(sorted(set(self.shipped.features) - set(self.baseline.features)), ["motion_match", "physio"])
        self.assertEqual(set(self.baseline.features) - set(self.shipped.features), set())
        for rec in ("rec1", "rec2"):
            shown = json.loads(body_of(self.shipped.answers[f"GET {rec} session"]))["features"]
            self.assertTrue(NEW_FEATURES <= set(shown), shown)
            self.assertFalse(NEW_FEATURES & set(json.loads(body_of(self.baseline.answers[f"GET {rec} session"]))["features"]))
        for name in ("surface", "surfaces", "imported", "aoi_surface"):          # the surfaces are not a feature of their own: no new name for them
            self.assertNotIn(name, self.shipped.features)

    def test_nothing_was_printed_while_serving(self):
        for run in (self.baseline, self.shipped, self.shipped2):
            self.assertEqual((run.stdout, run.stderr), ("", ""), run.name)

    def test_no_file_or_folder_was_made_that_the_baseline_does_not_make_too(self):
        self.assertEqual(self.shipped.created(), self.baseline.created())
        names = " ".join(self.shipped.created()).lower()
        for word in ("signals", "surfaces", "physio", "motion", "imported", "aoi_surface", "match"):
            self.assertNotIn(word, names)
        for rel, state in self.shipped.before.items():                          # the made-up world itself is only read
            if rel.startswith("world/"):
                self.assertEqual(self.shipped.after.get(rel), state, rel)
        self.assertFalse(list(self.shipped.world.rglob("surfaces")) or list(self.shipped.world.rglob("signals")))

    def test_the_judge_finds_a_difference_when_there_is_one(self):
        """The judge itself: the same answers with one byte changed, a printed line, a made folder, a leaked name are all found (no package copy needed)."""
        import copy

        def clone(run, **change):
            twin = copy.copy(run)
            twin.data = copy.deepcopy(run.data)
            twin.__dict__.update(change)
            return twin
        self.assertEqual(judge(self.baseline, clone(self.shipped)), [])
        aoi = clone(self.shipped)
        aoi.data["answers"]["GET rec1 aoi"]["body"] = base64.b64encode(body_of(aoi.answers["GET rec1 aoi"]) + b" ").decode("ascii")
        self.assertTrue(any("GET rec1 aoi" in p and "body" in p for p in judge(self.baseline, aoi)))
        self.assertTrue(any("printed on stdout" in p for p in judge(self.baseline, clone(self.shipped, stdout="hello\n"))))
        self.assertTrue(any("printed on stderr" in p for p in judge(self.baseline, clone(self.shipped, stderr="hello\n"))))
        made = clone(self.shipped)
        made.after = {**made.after, "home/physio": "dir"}
        self.assertTrue(any("made or changed" in p for p in judge(self.baseline, made)))
        leak = clone(self.shipped)
        leak.data["features"] = leak.data["features"] + ["aoi_surface"]
        self.assertTrue(any("feature names differ" in p for p in judge(self.baseline, leak)))
        gone = clone(self.shipped)
        gone.data["features"] = [f for f in gone.data["features"] if f != "physio"]
        self.assertTrue(any("feature names differ" in p for p in judge(self.baseline, gone)))
        session = clone(self.shipped)
        doc = json.loads(body_of(session.answers["GET rec1 session"]))
        doc["notes"] = ["an added sentence"]
        session.data["answers"]["GET rec1 session"]["body"] = base64.b64encode(json.dumps(doc, separators=(",", ":")).encode("utf-8")).decode("ascii")
        self.assertTrue(any("more than the list of features" in p for p in judge(self.baseline, session)))
        status = clone(self.shipped)
        status.data["answers"]["GET rec2 stats"]["status"] = 500
        self.assertTrue(any("status differs" in p for p in judge(self.baseline, status)))


class Mutants(unittest.TestCase):
    """The same judgement on copies of the package with ONE deliberate fault each: each must be found, and by the rule it breaks."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw dormant4 mut ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        build_world(cls.template)
        cls.baseline = Run("baseline", ROOT, cls.template, cls.scratch, DROPPED, True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def mutant(self, name: str, changes: dict[str, tuple[str, str]]) -> list[str]:
        """Copies the package, makes the changes ({file: (old text, new text)}; the old text must occur exactly once), runs the probe on the copy and judges it."""
        root = self.scratch / f"root_{name}"
        shutil.copytree(ROOT / "gazewake", root / "gazewake", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for rel, (old, new) in changes.items():
            path = root / "gazewake" / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"the fault for {name} does not fit {rel} any more (the text must occur once): {old!r}")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return judge(self.baseline, Run(name, root, self.template, self.scratch, "", False))

    def test_a_line_printed_when_a_new_module_loads_is_found(self):
        problems = self.mutant("print_at_import", {"api_physio.py": ('routes.feature("physio")', 'routes.feature("physio")\nprint("physio is here")')})
        self.assertTrue(any("printed on stdout" in p for p in problems), problems)

    def test_a_line_on_the_console_when_a_new_module_loads_is_found(self):
        problems = self.mutant("stderr_at_import", {"api_motion_match.py": ('routes.feature("motion_match")', 'routes.feature("motion_match")\nimport sys\nprint("x", file=sys.stderr)')})
        self.assertTrue(any("printed on stderr" in p for p in problems), problems)

    def test_a_folder_made_when_a_new_module_loads_is_found(self):
        problems = self.mutant("folder_at_import", {"api_motion_match.py": ('routes.feature("motion_match")',
                                                                                'routes.feature("motion_match")\n__import__("os").makedirs(__import__("os").path.join(__import__("os").environ["GAZEWAKE_HOME"], "motion"), exist_ok=True)')})
        self.assertTrue(any("made or changed" in p for p in problems), problems)

    def test_a_changed_answer_of_the_areas_without_a_folder_is_found(self):
        problems = self.mutant("aoi_key_without_folder", {"api_aoi.py": ("extra = _imported_summary(req, session)", 'extra = _imported_summary(req, session) or {"surfaces": [], "notes": []}')})
        self.assertTrue(any("GET rec1 aoi" in p for p in problems), problems)

    def test_a_leaked_feature_name_is_found(self):
        problems = self.mutant("leaked_name", {"api_aoi.py": ('routes.feature("aoi")', 'routes.feature("aoi")\nroutes.feature("aoi_surface")')})
        self.assertTrue(any("feature names differ" in p for p in problems), problems)


class ControlWorld(unittest.TestCase):
    """CONTROL: with the inputs present the comparison does see the difference. The world has, next to the zip of P01, signals (skin conductance, an accelerometer) and surfaces."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw dormant4 control ", ignore_cleanup_errors=True)
        cls.scratch = Path(cls.tmp.name)
        cls.template = cls.scratch / "template"
        cls.template.mkdir()
        build_world(cls.template, with_inputs=True)
        cls.baseline = Run("baseline", ROOT, cls.template, cls.scratch, DROPPED, True)
        cls.shipped = Run("shipped", ROOT, cls.template, cls.scratch, "", False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_with_a_surfaces_folder_the_areas_answer_differs_and_nothing_else_does(self):
        problems = judge(self.baseline, self.shipped)
        self.assertTrue(problems and all('aoi' in p for p in problems), problems)
        odd = sorted(label for label in self.baseline.answers if not is_session(label) and self.baseline.answers[label] != self.shipped.answers[label])
        self.assertEqual(odd, ["GET rec1 aoi", "after a saved shift: GET rec1 aoi"])
        key = json.loads(body_of(self.shipped.answers["GET rec1 aoi"]))
        self.assertIn("imported", key)
        self.assertNotIn("imported", json.loads(body_of(self.baseline.answers["GET rec1 aoi"])))
        self.assertNotIn("imported", json.loads(body_of(self.shipped.answers["GET rec2 aoi"])))          # the other walk has no folder: its answer is as before

    def test_the_signals_alone_change_no_existing_answer(self):
        """The signals files are read by code that existed before Phase 4: the tracks, the metrics and the statistics are the same with and without the new modules."""
        for label in ("GET rec1 tracks", "GET rec1 metrics", "GET rec1 stats", "GET rec1 alignment", "GET rec1 compare", "GET rec1 export/tidy_long.csv"):
            self.assertEqual(self.baseline.answers[label], self.shipped.answers[label], label)
        tracks = json.loads(body_of(self.shipped.answers["GET rec1 tracks"]))
        self.assertTrue(any(k.startswith("sig_eda") for k in tracks) and any(k.startswith("sig_swing") for k in tracks), f"the made-up files are part of the walk: {list(tracks)}")
        self.assertFalse(any(k.startswith("sig_") for k in json.loads(body_of(self.shipped.answers["GET rec2 tracks"]))), "the other walk has no signals folder")


# =====================================================================================================================
# loading is silent; the new routes answer in plain sentences that name nothing; the page's start
# =====================================================================================================================
class Loading(unittest.TestCase):
    def run_load(self, env_changes: dict, home_given: bool) -> tuple:
        with tempfile.TemporaryDirectory(prefix="gw dormant4 load ", ignore_cleanup_errors=True) as d:
            home, cwd, out = Path(d) / "home", Path(d) / "cwd", Path(d) / "names.json"
            home.mkdir()
            cwd.mkdir()
            code = ("import json, sys; sys.path.insert(0, sys.argv[1]); from gazewake import features, routes, server; "
                    "failed = features.load(); json.dump({'failed': failed, 'features': sorted(routes.FEATURES)}, open(sys.argv[2], 'w'))")
            env = {k: v for k, v in os.environ.items() if k not in ("GAZEWAKE_FEATURES", "GAZEWAKE_HOME", "LOCALAPPDATA", "GAZEWAKE_DEBUG")}
            env.update(env_changes)
            if home_given:
                env["GAZEWAKE_HOME"] = str(home)
            done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, str(ROOT), str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=120, cwd=str(cwd), env=env)
            return done, json.loads(out.read_text(encoding="utf-8")), sorted(p.name for p in home.iterdir()), sorted(p.name for p in cwd.iterdir())

    def test_loading_the_feature_modules_prints_nothing_and_makes_nothing(self):
        for label, env, given in (("home folder given", {}, True), ("no home folder and no LOCALAPPDATA", {}, False)):
            with self.subTest(label):
                done, found, home_files, cwd_files = self.run_load(env, given)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), label)
                self.assertEqual(found["failed"], [])
                self.assertEqual((home_files, cwd_files), ([], []), label)
                self.assertTrue(NEW_FEATURES <= set(found["features"]), found)

    def test_the_names_are_those_of_the_modules_and_the_surfaces_have_none_of_their_own(self):
        done, found, _, _ = self.run_load({}, True)
        self.assertEqual(found["features"], sorted(found["features"]))
        self.assertEqual(sorted(set(found["features"]) & {"motion_match", "physio", "surface", "surfaces", "imported", "aoi_surface"}), ["motion_match", "physio"])


class DormantAnswers(unittest.TestCase):
    """The new routes, asked of the dormant world on purpose: plain sentences that name nothing, and no 500."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        from gazewake import library, server
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw dormant4 answers ", ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name)
        cls.written = build_world(cls.root)
        (cls.root / "notes").mkdir()
        entries = library.scan(str(cls.root / "SampleWalks"), db_path=str(cls.root / "urban_heat.sqlite"))
        cls.srv = server.GazeWakeServer(list(entries), annotations_dir=str(cls.root / "notes"))
        cls.srv.start_in_thread()
        cls.rid = entries[0].rid
        cls.port, cls.base = cls.srv.server_address[1], f"/t/{cls.srv.token}/"
        cls.before = tree(("root", cls.root))

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def call(self, method, rel, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"})
        c.request(method, self.base + rel, body=data, headers=headers)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, (json.loads(raw) if raw else None), raw.decode("utf-8", "replace")

    def test_the_imported_surfaces_say_there_is_nothing_to_show(self):
        status, doc, _ = self.call("GET", f"api/rec/{self.rid}/aoi/imported")
        self.assertEqual((status, doc), (412, {"error": "There is nothing to show here for this recording.", "code": "nothing_to_show"}))
        self.assertEqual(self.call("GET", f"api/rec/{self.rid}/aoi/imported?t0=5&t1=1")[0], 412)         # the refusal comes before the check of the stretch
        self.assertEqual(self.call("GET", "api/rec/0123456789abcdef/aoi/imported")[0], 404)               # an unknown recording is the ordinary 404

    def test_the_physiology_candidates_are_empty_lists_with_no_sentence(self):
        status, doc, _ = self.call("GET", f"api/rec/{self.rid}/physio/candidates")
        self.assertEqual(status, 200)
        for key in ("eda", "ibi", "refused", "alignment", "notes"):
            self.assertEqual(doc[key], [], key)

    def test_the_physiology_numbers_and_the_match_refuse_a_signal_that_is_not_there(self):
        status, doc, _ = self.call("GET", f"api/rec/{self.rid}/physio/eda?track=sig_nothing_at_all")
        self.assertEqual((status, doc["code"]), (400, "unknown_track"))
        self.assertEqual(self.call("GET", f"api/rec/{self.rid}/physio/ibi")[1]["code"], "no_track")
        status, doc, _ = self.call("POST", f"api/rec/{self.rid}/clap/match", {"source": "imported: swing", "sounds": [{"t_ms": 2000, "over_db": 30}]})
        self.assertEqual((status, doc["code"]), (400, "unknown_source"))
        self.assertEqual(self.call("GET", f"api/rec/{self.rid}/clap/match")[0], 405)

    def test_none_of_these_answers_holds_a_path_an_id_or_a_word_about_the_inputs_beyond_the_refusal(self):
        shown = []
        for method, rel, body in (("GET", f"api/rec/{self.rid}/aoi/imported", None), ("GET", f"api/rec/{self.rid}/physio/candidates", None),
                                  ("GET", f"api/rec/{self.rid}/physio/eda?track=x", None), ("POST", f"api/rec/{self.rid}/clap/match", {"source": "imported: swing", "sounds": [{"t_ms": 1, "over_db": 20}]})):
            shown.append(self.call(method, rel, body)[2])
        text = " ".join(shown)
        for needle in (self.rid, self.srv.token, str(self.root), "SampleWalks", "export.zip", self.written["infos"][0]["recording_id"], self.written["infos"][0]["wearer_id"], "\\\\"):
            self.assertNotIn(needle, text)
        self.assertEqual(self.call("GET", f"api/rec/{self.rid}/aoi")[1].get("imported"), None)

    def test_asking_them_wrote_nothing(self):
        self.test_none_of_these_answers_holds_a_path_an_id_or_a_word_about_the_inputs_beyond_the_refusal()
        self.assertEqual(tree(("root", self.root)), self.before)


# ---------------------------------------------------------------------------------------------------------------------
# the page's start: a static check (the browser proves the rest in tools/selftest_phase4.py)
# ---------------------------------------------------------------------------------------------------------------------
STATIC_IMPORT = re.compile(r"""^[ \t]*(?:import|export)\b[^;'"]*?\bfrom\s*["']([^"']+)["']|^[ \t]*import\s*["']([^"']+)["']""", re.M)
NEW_FILES = ("statistics_physio.js", "motion_match.css", "aoi_surface", "physio", "motion_match")


def static_closure(web: Path, entry: str) -> set[str]:
    """The files that `entry` (a path below web/js) imports statically, directly or through other files. A dynamic import( ) is not followed: it is a request made on purpose."""
    seen, todo = set(), [entry]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        path = web / "js" / name
        if not path.is_file():
            continue
        for m in STATIC_IMPORT.finditer(path.read_text(encoding="utf-8")):
            target = m.group(1) or m.group(2)
            if target.startswith("."):
                todo.append(os.path.normpath(os.path.join(os.path.dirname(name), target)).replace("\\", "/"))
    return seen


def page_start_problems(web: Path) -> list[str]:
    """What is wrong with the start of the page: the shell page and the modules it imports statically must not name the files of the new features."""
    problems = []
    html = (web / "index.html").read_text(encoding="utf-8")
    for needle in NEW_FILES:
        if needle in html:
            problems.append(f"index.html names {needle}")
    for name in sorted(static_closure(web, "main.js")):
        if name.endswith("statistics_physio.js"):
            problems.append(f"{name} is imported when the page starts")
    for css in sorted((web / "css").glob("*.css")):
        if css.name != "motion_match.css" and "motion_match" in css.read_text(encoding="utf-8"):
            problems.append(f"{css.name} imports motion_match.css")
    return problems


class PageStart(unittest.TestCase):
    def test_the_page_does_not_name_or_import_the_files_of_the_new_features_when_it_starts(self):
        self.assertEqual(page_start_problems(ROOT / "gazewake" / "web"), [])

    def test_the_closure_follows_real_imports(self):
        """CONTROL: the closure is not empty and does reach the analysis drawer and the tab list (otherwise the check above could not see anything)."""
        closure = static_closure(ROOT / "gazewake" / "web", "main.js")
        self.assertGreater(len(closure), 8)
        self.assertTrue({"main.js", "analysis.js", "features.js", "api.js"} <= closure, sorted(closure))
        self.assertNotIn("statistics.js", closure)                              # the tabs are loaded when they are shown (a dynamic import), not when the page starts
        self.assertNotIn("alignment.js", closure)

    def test_the_check_fails_on_a_damaged_copy_of_the_web_folder(self):
        with tempfile.TemporaryDirectory(prefix="gw dormant4 web ", ignore_cleanup_errors=True) as d:
            for case in ("link", "static import", "css import"):
                web = Path(d) / case.replace(" ", "_")
                shutil.copytree(ROOT / "gazewake" / "web", web, ignore=shutil.ignore_patterns("selftest", "vendor"))
                if case == "link":
                    p = web / "index.html"
                    p.write_text(p.read_text(encoding="utf-8").replace('<link rel="stylesheet" href="static/css/app.css">',
                                                                          '<link rel="stylesheet" href="static/css/app.css"><link rel="stylesheet" href="static/css/motion_match.css">'),
                                 encoding="utf-8", newline="")
                elif case == "static import":
                    p = web / "js" / "main.js"
                    p.write_text('import "./statistics_physio.js";\n' + p.read_text(encoding="utf-8"), encoding="utf-8", newline="")
                else:
                    p = web / "css" / "app.css"
                    p.write_text('@import "motion_match.css";\n' + p.read_text(encoding="utf-8"), encoding="utf-8", newline="")
                with self.subTest(case):
                    self.assertTrue(page_start_problems(web), case)


if __name__ == "__main__":
    unittest.main(verbosity=2)
