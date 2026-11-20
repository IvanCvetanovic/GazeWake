// Helper of tests/test_stimulus.py (class RealPresenter): runs the PRESENTER'S OWN code (gazewake/web/stimulus/stimulus_core.js) under node, so that the Python side is
// checked against what the page really writes and accepts, not against a description of it. Optional: the test is skipped when node is not installed.
// usage: node stimulus_wire_driver.mjs <path to a copy of stimulus_core.js named *.mjs>   (the json spec on standard input)
//   spec.mode "run":      {study, refresh_ms, t0, wall0, key_after_frames, max_frames, stop_after_frames}  -> the records of a scripted run (virtual 60 Hz frame source, virtual clocks)
//   spec.mode "validate": {studies: [...]}                                              -> [{ok, study}] by the presenter's validateStudy
//   spec.mode "order":    {cases: [{study}]}                                            -> the order of the ids by the presenter's buildPlan (shuffle, blocks)
//   spec.mode "shuffle":  {cases: [[n, seed], ...]}                                     -> seededOrder(n, seed)
//   spec.mode "keeper":   {records, header, part_max_bytes, cut_after}                   -> {parts: [text, ...], copy: text}: the presenter's own log keeper cuts the records into numbered
//                         parts (cut_after "on": a part is also cut after every "on" record, as at a blank interval) and writes the text of "Save a copy"
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const core = await import(pathToFileURL(process.argv[2]).href);
const spec = JSON.parse(readFileSync(0, "utf8"));                 // the spec comes on standard input: a corpus is too long for a command line

function run() {
  const v = core.validateStudy(spec.study);
  if (!v.ok) return { ok: false, errors: v.errors };
  const plan = core.buildPlan(v.study);
  const refresh = spec.refresh_ms || 1000 / 60;
  let t = spec.t0 || 1000.0;                       // the virtual browser clock
  const wall0 = spec.wall0 || 1700000000000;       // the virtual PC clock at t = 0
  const records = [];
  let pending = null;
  const pres = core.createPresentation({
    plan,
    raf: (cb) => { pending = cb; return 1; },
    cancel: () => { pending = null; },
    now: () => t + 0.123,
    wall: () => Math.floor(wall0 + t + 0.123),
    show: () => ({}),
    hide: () => {},
    log: (rec) => records.push(JSON.parse(JSON.stringify(rec))),
    hooks: {},
  });
  pres.start();
  let frames = 0;
  let waited = 0;
  const keyEvery = spec.key_after_frames || 5;
  while (pending && frames < (spec.max_frames || 20000)) {
    t += refresh;
    frames++;
    const cb = pending; pending = null;
    cb(t);
    if (spec.stop_after_frames && frames >= spec.stop_after_frames) { pres.stop(); break; }
    const st = pres.state();
    if (st.step && st.step.mode === "key") { waited++; if (waited >= keyEvery) { pres.advance(); waited = 0; } }
    if (st.step && st.step.mode === "end") {
      waited++;
      if (waited >= keyEvery) {
        pres.noteVideoFrame({ now_perf_ms: t, presentation_perf_ms: t - 5, expected_display_perf_ms: t + 8, media_time_s: 0.0, presented_frames: 1 });
        pres.noteVideoFrame({ now_perf_ms: t, presentation_perf_ms: t - 4, expected_display_perf_ms: t + 9, media_time_s: 0.04, presented_frames: 4 });
        pres.noteVideoEnded();
        waited = 0;
      }
    }
  }
  return { ok: true, study: v.study, plan: { order_ids: plan.order_ids, stimuli: plan.stimuli, steps: plan.steps.length }, records, frames };
}

let out;
if (spec.mode === "run") out = run();
else if (spec.mode === "validate") out = spec.studies.map((s) => { const v = core.validateStudy(s); return { ok: v.ok, study: v.study }; });
else if (spec.mode === "order") out = spec.cases.map((c) => { const v = core.validateStudy(c.study); return v.ok ? core.buildPlan(v.study).order_ids : null; });
else if (spec.mode === "shuffle") out = spec.cases.map(([n, seed]) => core.seededOrder(n, seed));
else if (spec.mode === "keeper") {
  const keeper = core.createLogKeeper({ partMaxBytes: spec.part_max_bytes });
  const parts = [];
  for (const rec of spec.records) {
    keeper.add(rec);
    if (spec.cut_after === "on" && rec.type === "on") for (const p of keeper.cut()) parts.push(p.text);
  }
  for (const p of keeper.cut()) parts.push(p.text);
  out = { parts, copy: keeper.copyText(spec.header) };
}
else throw new Error("unknown mode");
console.log(JSON.stringify(out));
