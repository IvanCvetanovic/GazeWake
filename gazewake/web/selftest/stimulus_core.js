// Self-test of the presenter's scheduler (gazewake/web/stimulus/stimulus_core.js) against a SCRIPTED frame source: no real frames, no real clock. Everything here is
// made up. Run by tools/selftest_stimulus_core.py, which hands the expected answers of the seeded shuffle in (window.__expected: computed in Python, a different
// language, by code that shares nothing with the scheduler) and reads window.__result afterwards. Every expectation is worked out by hand in the comment above it, or by
// an oracle written here from the scripted time stamps (never from the scheduler's own answer). There is NO threshold on real timing anywhere in this file.
import * as core from "../stimulus/stimulus_core.js";

const checks = [];
const measurements = {};
const logEl = document.getElementById("log");
function say(text) { if (logEl) logEl.textContent += "\n" + text; }

function check(id, name, pass, detail = "") {
  checks.push({ id, name, pass: !!pass, detail: String(detail).slice(0, 700) });
}
const near = (a, b, tol = 0.002) => typeof a === "number" && typeof b === "number" && Math.abs(a - b) <= tol;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const R = 1000 / 60;                                      // a 60 Hz source

// ---------------------------------------------------------------------------------------------------------------------------------
// the scripted frame source
// ---------------------------------------------------------------------------------------------------------------------------------
const colour = (id, ms, extra = {}) => Object.assign({ id, kind: "colour", colour: "#ff0000", duration_ms: ms }, extra);
function studyOf(items, extra = {}) { return Object.assign({ version: 1, title: "t", order: "fixed", seed: 1, blank_ms: 500, fixation_ms: 0, flash: false, items }, extra); }

class Rig {
  /** o: refresh (ms), warm (gaps), start (first stamp), rates(index, ts) -> spacing to the next callback, skips {index: frames}, nowOffset, wallBase, wallSteps, lateIds,
   *  failedIds (steps whose file cannot be shown: show answers {failed: true}), extraFlags(step) -> [flags], before(rig, index, ts), after(rig, index, ts), autoResume, hooks */
  constructor(studyObj, o = {}) {
    const v = core.validateStudy(studyObj);
    if (!v.ok) throw new Error("study: " + v.errors.join(" | "));
    this.o = o;
    this.study = v.study;
    this.plan = core.buildPlan(this.study);
    this.refresh = o.refresh || R;
    this.ts = o.start === undefined ? 100 : o.start;
    this.nowOffset = o.nowOffset === undefined ? 0.4 : o.nowOffset;
    this.nowv = 0;
    this.cb = null;
    this.index = -1;
    this.stamps = [];
    this.events = [];
    this.shows = [];                                      // {id, kind, index, ts}
    this.hides = [];
    this.visible = null;
    this.blankHooks = [];
    this.pauseHooks = [];
    this.warmHooks = [];
    this.wallBase = o.wallBase === undefined ? 1731700000000 : o.wallBase;
    this.wallSteps = o.wallSteps || [];
    this.stop = false;
    const self = this;
    this.pres = core.createPresentation({
      plan: this.plan, raf: (f) => { self.cb = f; return 1; }, cancel: () => { self.cb = null; },
      now: () => self.nowv,
      wall: () => Math.floor(self.wallBase + self.nowv + self.wallSteps.reduce((s, w) => s + (self.nowv >= w.atPerf ? w.ms : 0), 0)),
      show(step) {
        self.visible = step;
        self.shows.push({ id: step.id, kind: step.kind, index: self.index, ts: self.ts });
        const out = {};
        if (o.lateIds && o.lateIds.includes(step.id)) out.late = true;
        if (o.failedIds && o.failedIds.includes(step.id)) out.failed = true;
        if (o.extraFlags) out.flags = o.extraFlags(step);
        return out;
      },
      hide(step) { self.visible = null; self.hides.push({ id: step.id, kind: step.kind, index: self.index, ts: self.ts }); },
      log: (e) => self.events.push(e),
      timing: Object.assign({ warmupGaps: o.warm === undefined ? 10 : o.warm }, o.timing || {}),
      autoResume: !!o.autoResume,
      hooks: {
        onBlank: (info) => self.blankHooks.push({ kind: self.visible ? self.visible.kind : null, ms: info.ms, stimulusOn: !!(self.visible && self.visible.kind === "stimulus") }),
        onPause: (info) => self.pauseHooks.push({ id: info.step ? info.step.id : null, at: self.nowv }),
        onWarm: (info) => self.warmHooks.push(info),
      },
    });
  }

  /** Run until the presentation ends (or `until(rig)` says stop, or maxCallbacks). */
  run(maxCallbacks = 200000, until = null) {
    this.pres.start();
    while (this.cb && this.index < maxCallbacks) {
      this.index++;
      const f = this.cb;
      this.cb = null;
      const ts = this.ts;
      this.nowv = ts + this.nowOffset;
      this.stamps.push(ts);
      if (this.o.before) this.o.before(this, this.index, ts);
      this.nowv = ts + this.nowOffset;
      f(ts);
      const phase = this.pres.state().phase;
      if (this.o.after) this.o.after(this, this.index, ts);
      if (phase === "complete" || phase === "stopped") break;
      const gapped = (this.o.skips && this.o.skips[this.index]) || 0;
      const base = this.o.rates ? this.o.rates(this.index, ts, this) : this.refresh;
      this.ts += base + gapped * this.refresh;
      if (this.jump) { this.ts += this.jump; this.jump = 0; }
      if (until && until(this)) break;
    }
    return this;
  }
  /** Calls fn with the browser clock set to `t` and puts it back. */
  at(t, fn) { const keep = this.nowv; this.nowv = t; try { return fn(); } finally { this.nowv = keep; } }

  showOf(id) { return this.shows.find((s) => s.id === id) || null; }
  hideOf(id) { return this.hides.find((s) => s.id === id) || null; }
  ev(type, pred = null) { return this.events.filter((e) => e.type === type && (!pred || pred(e))); }
  on(id) { return this.events.find((e) => e.type === "on" && e.id === id) || null; }
  off(id) { return this.events.find((e) => e.type === "off" && e.id === id) || null; }
}

function bump(rig, id, atOffset, fn) {                    // call fn once, after the callback `atOffset` callbacks after the one that showed `id`
  const s = rig.showOf(id);
  return s && rig.index === s.index + atOffset ? fn(s) : undefined;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// A. frame rounding and the callback that removes the stimulus
// ---------------------------------------------------------------------------------------------------------------------------------
function caseRounding() {
  // hand-computed: 500 ms / (1000 / hz) = 0.5 * hz, rounded: 24 -> 12, 30 -> 15, 59.94 -> 29.97 -> 30, 60 -> 30, 72 -> 36, 90 -> 45, 120 -> 60, 144 -> 72, 240 -> 120
  const table = [[24, 12], [30, 15], [59.94, 30], [60, 30], [72, 36], [90, 45], [120, 60], [144, 72], [240, 120]];
  for (const [hz, frames] of table) {
    const rig = new Rig(studyOf([colour("S1", 500)]), { refresh: 1000 / hz }).run();
    const on = rig.on("S1"), off = rig.off("S1");
    const s = rig.showOf("S1"), h = rig.hideOf("S1");
    const ok = on && off && on.planned_frames === frames && off.planned_frames === frames && off.actual_frames === frames && h.index - s.index === frames && same(off.flags, []);
    check("A" + String(hz).replace(".", "p"), `${hz} Hz: a 500 ms stimulus is ${frames} frames and is removed in callback number ${frames} after its onset, with no flag`, ok,
      JSON.stringify({ planned: off && off.planned_frames, actual: off && off.actual_frames, hide_after: h && s ? h.index - s.index : null, flags: off && off.flags }));
  }
  // 60 Hz in detail: the removal is in the callback at onset + 500.0 ms; callback 29 (483.3 ms) is below the threshold of 491.67 ms
  const rig = new Rig(studyOf([colour("S1", 500)])).run();
  const s = rig.showOf("S1"), h = rig.hideOf("S1");
  const el = h.ts - s.ts;
  check("A60a", "60 Hz: removed in the callback at onset + 500.0 ms", near(el, 500.0, 0.001), `elapsed ${el}`);
  const c29 = rig.stamps[s.index + 29] - s.ts;
  check("A60b", "60 Hz: callback 29 (483.3 ms after the onset) does not remove the stimulus", near(c29, 483.333, 0.001) && h.index > s.index + 29, `c29 at ${c29}, removed in callback ${h.index - s.index}`);
  const off = rig.off("S1"), on = rig.on("S1");
  check("A60c", "the log says the same: onset and removal stamps 500.0 ms apart, 30 frames, the next callback's stamp is written", near(off.raf_perf_ms - on.raf_perf_ms, 500.0, 0.0011)
    && off.actual_frames === 30 && near(off.next_raf_perf_ms - off.raf_perf_ms, R, 0.0011) && near(off.actual_duration_ms, 500.0, 0.0011), JSON.stringify(off));
  check("A60d", "the field names: _perf_ms for instants, _wall_ns as a decimal string, no t_ms anywhere", (() => {
    const names = new Set(); const walk = (o) => { if (o && typeof o === "object") for (const [k, v] of Object.entries(o)) { names.add(k); walk(v); } };
    walk(rig.events);
    const bad = [...names].filter((k) => /^t[01]?_ms$/.test(k));
    const wall = rig.events.filter((e) => "dom_wall_ns" in e).every((e) => /^[0-9]{19}$/.test(e.dom_wall_ns) && e.dom_wall_ns.endsWith("000000"));
    const perf = rig.events.filter((e) => e.type === "on").every((e) => typeof e.raf_perf_ms === "number" && typeof e.dom_perf_ms === "number");
    return bad.length === 0 && wall && perf;
  })(), "");
  // the refresh estimate: 10 gaps of 16.667 ms
  const rf = rig.ev("refresh")[0];
  check("A60e", "the refresh interval is estimated from the first callbacks (the mean of the ordinary gaps)", rf && near(rf.interval_ms, 16.667, 0.0006) && rf.gaps_used === 10 && rf.reason === "warmup", JSON.stringify(rf));
}

function caseBoundary() {
  // refresh 20.0 ms exactly, a stimulus of 20 ms is 1 frame; its threshold is onset + 20 - 10 = onset + 10 exactly. A callback exactly then removes it (>=), one 0.01 ms earlier does not.
  for (const [spacing, expectFrames, label] of [[10, 1, "exactly at the threshold"], [9.99, 2, "0.01 ms before the threshold"]]) {
    const rig = new Rig(studyOf([colour("S1", 20)]), { refresh: 20, start: 1000, after: (r) => { if (r.showOf("S1") && r.index === r.showOf("S1").index && !r.set) { r.set = true; r.jump = spacing - 20; } } }).run();
    const off = rig.off("S1");
    check("AB" + spacing, `a callback ${label} removes the stimulus ${expectFrames === 1 ? "now" : "one callback later"}`, off && off.actual_frames === expectFrames && off.planned_frames === 1, JSON.stringify(off));
  }
}

function caseShort() {
  // 30 Hz: 16 ms / 33.33 = 0.48 -> rounds to 0 -> one frame (the least there is), flag short_one_frame; 20 ms / 33.33 = 0.6 -> 1, no flag. 60 Hz: 16 ms / 16.67 = 0.96 -> 1, no flag.
  for (const [hz, ms, flags, label] of [[30, 16, ["short_one_frame"], "16 ms at 30 Hz"], [30, 20, [], "20 ms at 30 Hz"], [60, 16, [], "16 ms at 60 Hz"]]) {
    const rig = new Rig(studyOf([colour("S1", ms)]), { refresh: 1000 / hz }).run();
    const off = rig.off("S1");
    check("S" + hz + "_" + ms, `${label}: one frame, flags ${JSON.stringify(flags)}`, off && off.planned_frames === 1 && off.actual_frames === 1 && same(off.flags, flags), JSON.stringify(off));
  }
}

// ---------------------------------------------------------------------------------------------------------------------------------
// B. gaps, a steady slow source, a gap below the threshold
// ---------------------------------------------------------------------------------------------------------------------------------
function caseGaps() {
  // a gap of 5 skipped frames after callback 10 of S1: the next callback is 6 * 16.667 = 100 ms later. The removal is by time (500.0 ms after the onset), so the callbacks
  // counted are 30 - 5 = 25; the stimulus is flagged for the gap and for the count.
  const rig = new Rig(studyOf([colour("S1", 500)]), { skips: {}, after: (r) => { bump(r, "S1", 0, (s) => { r.o.skips[s.index + 10] = 5; }); } }).run();
  const off = rig.off("S1");
  const gap = rig.ev("gap")[0];
  check("B1", "a scripted gap of 5 frames inside a stimulus: planned 30, 25 callbacks counted, both flags, longest gap 100 ms, duration still 500.0 ms",
    off && off.planned_frames === 30 && off.actual_frames === 25 && same(off.flags, ["frame_gap_gt_1p5x", "frame_count_differs"]) && near(off.max_gap_ms, 100.0, 0.0011) && near(off.actual_duration_ms, 500.0, 0.0011),
    JSON.stringify(off));
  check("B2", "the gap is also written as an event with its length and the stimulus it fell in", rig.ev("gap").length === 1 && gap && near(gap.gap_ms, 100.0, 0.0011) && gap.during === "S1", JSON.stringify(rig.ev("gap")));
  // a gap in the blank before the stimulus: the blank is flagged and written as an exception, the stimulus is not touched
  const rig2 = new Rig(studyOf([colour("S1", 500)]), { skips: { 15: 4 } }).run();
  const bl = rig2.ev("blank")[0];
  const off2 = rig2.off("S1");
  check("B3", "a gap in the blank before a stimulus flags the blank (an exception record) and leaves the stimulus clean", bl && bl.role === "lead" && bl.flags.includes("frame_gap_gt_1p5x") && off2 && same(off2.flags, []) && rig2.ev("gap")[0].during === "blank", JSON.stringify([bl, off2]));
  // below the threshold: one callback 1.4 refresh intervals after the one before (no flag, no gap event); one of 1.6 intervals is flagged
  for (const [factor, flagged] of [[1.4, false], [1.6, true]]) {
    const r = new Rig(studyOf([colour("S1", 500)]), { rates: (i, ts, rg) => { const s = rg.showOf("S1"); return s && i === s.index + 10 ? R * factor : R; } }).run();
    const o = r.off("S1");
    check("B4_" + factor, `one gap of ${factor} refresh intervals is ${flagged ? "" : "not "}flagged as a gap`, o && o.flags.includes("frame_gap_gt_1p5x") === flagged && (r.ev("gap").length === 1) === flagged, JSON.stringify(o));
  }
  // the limit itself, on a 50 Hz source (20.0 ms: every number is exact): 30.0 ms is exactly 1.5 refresh intervals, which is NOT more than 1.5; 30.01 ms is
  for (const [spacing, flagged] of [[30, false], [30.01, true]]) {
    const r = new Rig(studyOf([colour("S1", 500)]), { refresh: 20, start: 100, rates: (i, ts, rg) => { const s1 = rg.showOf("S1"); return s1 && i === s1.index + 10 ? spacing : 20; } }).run();
    const o = r.off("S1");
    check("B4e" + spacing, `a gap of ${spacing} ms after a refresh interval of 20 ms (${spacing === 30 ? "exactly" : "just over"} 1.5 intervals) is ${flagged ? "" : "not "}flagged`, o && o.flags.includes("frame_gap_gt_1p5x") === flagged && (r.ev("gap").length === 1) === flagged, JSON.stringify([o, r.ev("gap")]));
  }
  // the summary of the run: the 95th percentile is the value below which 95 % of the gaps lie (nearest rank), not the largest gap. Source of check B1: one gap of 100 ms among about 140.
  const sumRig = new Rig(studyOf([colour("S1", 500)]), { skips: {}, after: (r) => { bump(r, "S1", 0, (s1) => { r.o.skips[s1.index + 10] = 5; }); } }).run();
  const sm = sumRig.pres.summary().interval_ms;
  check("B2b", "the run summary: the median and the 95th percentile of the gaps are one refresh interval (16.667 ms), the maximum is the scripted gap (100.0 ms)", near(sm.median, R, 0.0011) && near(sm.p95, R, 0.0011) && near(sm.max, 100.0, 0.0011) && sm.n > 100, JSON.stringify(sm));
  // a source that is 9 % slower for 2 seconds (about 110 callbacks, the window of 30 fills): below the 10 % limit, no changed refresh; 11 % slower: changed
  for (const [factor, changed] of [[1.09, false], [1.11, true]]) {
    const r = new Rig(studyOf([colour("S1", 2000)]), { rates: (i, ts, rg) => { const s1 = rg.showOf("S1"); return s1 && i >= s1.index ? R * factor : R; } }).run();       // the source changes when S1 comes on
    const o = r.off("S1");
    const rr = r.ev("refresh", (e) => e.reason === "changed");
    check("B6_" + factor, `a steady source ${Math.round((factor - 1) * 100)} % slower for 2 s: the refresh is ${changed ? "" : "not "}reported as changed`,
      o && o.flags.includes("refresh_changed") === changed && (rr.length === 1) === changed && (!changed || near(rr[0].interval_ms, R * factor, 0.002)), JSON.stringify([o && o.flags, rr]));
  }
  // a refresh change is taken as real only when the window of 30 gaps has SETTLED: the quarter point and the three-quarter point lie within 10 % of its median. Here the median is 20 %
  // off the estimate, so without that rule the change would be reported, but one of the two points is far from it: 16 gaps of 1.2 x (median and quarter point 1.2 x, the three-quarter point
  // 2 x), and 14 gaps of 0.5 x then 16 of 1.2 x (the quarter point 0.5 x). The pattern repeats every 30 gaps, so every window of 30 holds the same mix. No change may be reported.
  for (const [id, what, gapsOf] of [["B7a", "the three-quarter point far off", (k) => (k < 16 ? 1.2 : 2.0)], ["B7b", "the quarter point far off", (k) => (k < 14 ? 0.5 : 1.2)]]) {
    // the pattern starts after the 10 gaps of the warm-up (the estimate is 1 x), so that every window of 30 holds the pattern only
    const r = new Rig(studyOf([colour("S1", 3000)]), { rates: (i) => (i < 10 ? R : R * gapsOf((i - 10) % 30)) }).run();
    const flagged = r.events.filter((e) => Array.isArray(e.flags) && e.flags.includes("refresh_changed")).length;
    check(id, `a window that has not settled (${what}) is no change of the refresh, although its median is 20 % off`, flagged === 0 && r.ev("refresh", (e) => e.reason === "changed").length === 0 && r.ev("end").length === 1, JSON.stringify([flagged, r.ev("refresh").slice(0, 3)]));
  }
  // a steady source 9 % slower than the estimate: no gap (1.09 < 1.5), no changed refresh (9 % < 10 %), but 28 callbacks (491.667 / 18.1667 = 27.06 -> the 28th) instead of 30: only frame_count_differs
  const slow = new Rig(studyOf([colour("S1", 500)]), { rates: (i) => (i < 10 ? R : R * 1.09) }).run();
  const so = slow.off("S1");
  check("B5", "a steady source 9 % slower: planned 30, 28 callbacks, the only flag is frame_count_differs", so && so.planned_frames === 30 && so.actual_frames === 28 && same(so.flags, ["frame_count_differs"]) && slow.ev("gap").length === 0, JSON.stringify(so));
}

// ---------------------------------------------------------------------------------------------------------------------------------
// C. a hidden window
// ---------------------------------------------------------------------------------------------------------------------------------
function caseHidden() {
  // S1 is on; after its 10th callback the window is hidden (at 3 ms after that callback), visible again 2000 ms later, and the person goes on 300 ms after that.
  // paused = 2300.0 ms = 138 frames exactly. The 10 callbacks before + the 20 callbacks from the resume callback (number 149 on the 60 Hz grid) to the removal (number 168)
  // = 30 frames; the removal is 2800.0 ms after the onset (168 * 16.6667). The callbacks while paused are not frames of the stimulus.
  let hiddenNow = null, visibleNow = null, resumeNow = null, onTs = null;
  const rig = new Rig(studyOf([colour("S1", 500)]), {
    before(r, i, ts) {
      const s = r.showOf("S1");
      if (!s) return;
      onTs = s.ts;
      if (hiddenNow !== null && visibleNow === null && ts >= hiddenNow + 2000) { visibleNow = hiddenNow + 2000; r.at(visibleNow, () => r.pres.pageVisible()); }
      if (visibleNow !== null && resumeNow === null && ts >= visibleNow + 300) { resumeNow = visibleNow + 300; r.at(resumeNow, () => r.pres.resume()); }
    },
    after(r, i, ts) {
      const s = r.showOf("S1");
      if (s && i === s.index + 10 && hiddenNow === null) { hiddenNow = ts + 3; r.at(hiddenNow, () => r.pres.pageHidden()); }
    },
    rates: (i, ts, r) => (hiddenNow !== null && visibleNow === null && ts + R < hiddenNow + 2000 ? Math.ceil(((hiddenNow + 2000) - ts) / R) * R : R),
  }).run();
  const off = rig.off("S1");
  const pause = rig.ev("pause")[0];
  check("C1", "a hidden window: S1 carries page_hidden and nothing else, the paused time is 2300.0 ms, 30 frames, removed 2800.0 ms after the onset",
    off && same(off.flags, ["page_hidden"]) && near(off.hidden_ms, 2300.0, 0.0011) && off.actual_frames === 30 && near(off.actual_duration_ms, 2800.0, 0.002), JSON.stringify(off));
  check("C2", "one pause record with the three instants and the paused time; the run was told to pause when the window came back",
    rig.ev("pause").length === 1 && pause && near(pause.paused_ms, 2300.0, 0.0011) && near(pause.visible_perf_ms - pause.hidden_perf_ms, 2000.0, 0.0011) && near(pause.resumed_perf_ms - pause.visible_perf_ms, 300.0, 0.0011)
    && rig.pauseHooks.length === 1 && rig.pauseHooks[0].id === "S1", JSON.stringify([pause, rig.pauseHooks]));
  check("C3", "the long silence is not also written as a gap", rig.ev("gap").length === 0 && !off.flags.includes("frame_gap_gt_1p5x"), JSON.stringify(rig.ev("gap")));
  // two hides: the window is hidden at H (3 ms after callback 10 of S1), shown at H + 2000 (the run pauses and waits for the person), hidden AGAIN at H + 2400 and shown at
  // H + 4400, and the person goes on at H + 4700. The pause lasts from the FIRST hide to the go-on: 4700.0 ms = 282 frames exactly; the removal is 500 + 4700 = 5200.0 ms
  // after the onset (callback 312 on the grid), 10 + 20 = 30 frames. (A pause that forgot its first hide at the second show would read the whole age of the page as paused time.)
  let tH = null, tV1 = null, tH2 = null, tV2 = null, tR = null;
  const rig8 = new Rig(studyOf([colour("S1", 500)]), {
    start: 60000,                                                 // the page is a minute old when the run starts: a pause that lost its first hide would show it
    before(r, i, ts) {
      if (!r.showOf("S1")) return;
      if (tH !== null && tV1 === null && ts >= tH + 2000) { tV1 = tH + 2000; r.at(tV1, () => r.pres.pageVisible()); }
      if (tV1 !== null && tH2 === null && ts >= tV1 + 400) { tH2 = tV1 + 400; r.at(tH2, () => r.pres.pageHidden()); }
      if (tH2 !== null && tV2 === null && ts >= tH2 + 2000) { tV2 = tH2 + 2000; r.at(tV2, () => r.pres.pageVisible()); }
      if (tV2 !== null && tR === null && ts >= tV2 + 300) { tR = tV2 + 300; r.at(tR, () => r.pres.resume()); }
    },
    after(r, i, ts) { const s = r.showOf("S1"); if (s && i === s.index + 10 && tH === null) { tH = ts + 3; r.at(tH, () => r.pres.pageHidden()); } },
    rates: (i, ts) => (tH !== null && tV1 === null && ts + R < tH + 2000 ? Math.ceil(((tH + 2000) - ts) / R) * R : R),
  }).run();
  const o8 = rig8.off("S1"), p8 = rig8.ev("pause");
  check("C8", "hidden, shown, hidden again and shown while paused, then the person goes on: ONE pause record that counts from the first hide (4700.0 ms), the item on for 5200.0 ms and 30 frames",
    o8 && p8.length === 1 && near(p8[0].paused_ms, 4700.0, 0.0011) && near(p8[0].hidden_perf_ms, tH, 0.0011) && near(p8[0].visible_perf_ms, tH + 4400, 0.0011) && near(p8[0].resumed_perf_ms, tH + 4700, 0.0011)
    && same(o8.flags, ["page_hidden"]) && near(o8.hidden_ms, 4700.0, 0.0011) && near(o8.actual_duration_ms, 5200.0, 0.002) && o8.actual_frames === 30 && rig8.ev("end")[0].outcome === "complete", JSON.stringify([o8, p8]));

  // hidden during the warm-up: the silence is not part of the refresh estimate and the estimate stays 16.667
  let h2 = false, v2 = false;
  const rig2 = new Rig(studyOf([colour("S1", 100)]), {
    after(r, i, ts) { if (i === 5 && !h2) { h2 = true; r.at(ts + 2, () => r.pres.pageHidden()); r.jump = 3000; } },
    before(r, i, ts) { if (h2 && !v2 && i === 6) { v2 = true; r.at(ts - 1, () => r.pres.pageVisible()); } },
  }).run();
  const rf = rig2.ev("refresh")[0];
  check("C4", "a window hidden during the warm-up does not spoil the refresh estimate (16.667 ms from 10 gaps, none of them the silence)", rf && near(rf.interval_ms, 16.667, 0.0006) && rf.gaps_used === 10 && near(rf.max_gap_ms, 16.667, 0.0006), JSON.stringify(rf));
  // hidden in a blank interval: the blank is flagged
  let hb = false, vb = false, rb = false;
  const rig3 = new Rig(studyOf([colour("S1", 100)]), {
    after(r, i, ts) { if (i === 14 && !hb) { hb = true; r.at(ts + 1, () => r.pres.pageHidden()); r.jump = 600; } },
    before(r, i, ts) {
      if (hb && !vb && i === 15) { vb = true; r.at(ts - 1, () => r.pres.pageVisible()); }
      if (vb && !rb && i === 17) { rb = true; r.at(ts, () => r.pres.resume()); }
    },
  }).run();
  // the person is not asked: the run goes on at once when the window is back (autoResume). The silence of 2000 ms = 120 frames exactly is paused time, not a gap:
  // 10 callbacks before + 20 after (numbers 131 to 150 on the grid; removal at 2491.667 ms after the onset) = 30, and only page_hidden is flagged.
  let hiddenAuto = null, visibleAuto = null;
  const rig4 = new Rig(studyOf([colour("S1", 500)]), {
    autoResume: true,
    after(r, i, ts) { const s = r.showOf("S1"); if (s && i === s.index + 10 && hiddenAuto === null) { hiddenAuto = ts + 3; r.at(hiddenAuto, () => r.pres.pageHidden()); } },
    before(r, i, ts) { if (hiddenAuto !== null && visibleAuto === null && ts >= hiddenAuto + 2000) { visibleAuto = hiddenAuto + 2000; r.at(visibleAuto, () => r.pres.pageVisible()); } },
    rates: (i, ts) => (hiddenAuto !== null && visibleAuto === null && ts + R < hiddenAuto + 2000 ? Math.ceil(((hiddenAuto + 2000) - ts) / R) * R : R),
  }).run();
  const o4 = rig4.off("S1");
  check("C6", "autoResume: the silence of a hidden window is paused time: only page_hidden, 30 frames, no gap, paused 2000.0 ms", o4 && same(o4.flags, ["page_hidden"]) && o4.actual_frames === 30 && near(o4.hidden_ms, 2000.0, 0.0011) && rig4.ev("gap").length === 0, JSON.stringify(o4));
  // stop while the window is hidden: the pause is written with no end, the stimulus carries page_hidden, the run ends stopped
  let hs = false;
  const rig5 = new Rig(studyOf([colour("S1", 5000)]), { after(r, i, ts) { const s = r.showOf("S1"); if (s && i === s.index + 5 && !hs) { hs = true; r.at(ts + 2, () => r.pres.pageHidden()); r.at(ts + 900, () => r.pres.stop()); } } }).run();
  const o5 = rig5.off("S1"), p5 = rig5.ev("pause")[0];
  check("C7", "stopped while hidden: the pause record has no end and the paused time up to the stop; the item carries page_hidden and action stopped", o5 && o5.action === "stopped" && o5.flags.includes("page_hidden") && p5 && p5.resumed_perf_ms === null && near(p5.paused_ms, 898.0, 0.0011) && rig5.ev("end")[0].outcome === "stopped", JSON.stringify([o5, p5]));
  const blank = rig3.ev("blank")[0];
  check("C5", "a window hidden in a blank interval flags that blank (an exception record), not the stimulus", blank && blank.flags.includes("page_hidden") && rig3.off("S1") && !rig3.off("S1").flags.includes("page_hidden"), JSON.stringify(blank));
}

// ---------------------------------------------------------------------------------------------------------------------------------
// D. the PC clock against the browser clock
// ---------------------------------------------------------------------------------------------------------------------------------
function caseClock() {
  // the PC clock is read in whole ms (floor), so a reading can differ by up to 1 ms from the exact sum. A step of 3 ms stays below 5 ms even then; 8 ms and -40 ms are above.
  for (const [ms, flagged] of [[3, false], [8, true], [38, true], [-40, true]]) {
    const rig = new Rig(studyOf([colour("S1", 500)]), { after: (r) => { bump(r, "S1", 0, (s) => { r.wallSteps.push({ atPerf: r.nowv + 200, ms }); }); } }).run();
    const off = rig.off("S1");
    const clocks = rig.ev("clock", (e) => e.step_ms !== null);
    const ok = off && off.flags.includes("clock_step") === flagged && (clocks.length === (flagged ? 1 : 0)) && (!flagged || (Math.abs(clocks[0].step_ms - ms) <= 1.0001 && clocks[0].step_ms * ms > 0));
    check("D" + (ms < 0 ? "m" + -ms : ms), `a step of ${ms} ms in the PC clock is ${flagged ? "" : "not "}flagged ${flagged ? "(and written as a clock record)" : ""}`, ok, JSON.stringify([off && off.flags, clocks]));
  }
  // the limit itself: the PC clock against the browser clock, on a grid where every reading is a whole number of milliseconds (no rounding): 5 ms is not MORE than 5 ms, 6 ms is
  for (const [ms, flagged] of [[4, false], [5, false], [6, true]]) {
    const rigE = new Rig(studyOf([colour("S1", 500)]), { refresh: 20, start: 100, nowOffset: 0, after: (r) => { bump(r, "S1", 0, () => { r.wallSteps.push({ atPerf: r.nowv + 100, ms }); }); } }).run();
    const o = rigE.off("S1");
    check("D8_" + ms, `a step of exactly ${ms} ms in the PC clock is ${flagged ? "" : "not "}flagged (the limit is more than 5 ms)`, o && o.flags.includes("clock_step") === flagged && (rigE.ev("clock", (e) => e.step_ms !== null).length === (flagged ? 1 : 0)), JSON.stringify(o && o.flags));
  }
  // a step before the stimulus starts (in the blank) does not flag the stimulus
  const rig = new Rig(studyOf([colour("S1", 500)]), { wallSteps: [{ atPerf: 300, ms: 40 }] }).run();
  const off = rig.off("S1");
  check("D5", "a step during the blank before a stimulus flags the blank, not the stimulus", off && same(off.flags, []) && rig.ev("blank").some((b) => b.flags.includes("clock_step")), JSON.stringify(rig.ev("blank")));
  // the pairs: every on and off record has a wall reading taken right after the change, and one pair is written at the start and at the end
  const wr = new Rig(studyOf([colour("S1", 500)]), {}).run();
  const on = wr.on("S1"), off1 = wr.off("S1");
  const wallOf = (perf) => BigInt(Math.floor(1731700000000 + perf)) * 1000000n;
  check("D6", "the wall reading of each change is the PC clock at the moment the browser clock was read, as a decimal string of nanoseconds",
    on && off1 && BigInt(on.dom_wall_ns) === wallOf(on.dom_perf_ms) && BigInt(off1.dom_wall_ns) === wallOf(off1.dom_perf_ms), JSON.stringify([on, off1]));
  check("D7", "a pair of clock readings is written at the start and again at the end", wr.ev("clock").length >= 2 && wr.events[0].type === "clock" && wr.ev("end").length === 1, wr.ev("clock").length);
}

// ---------------------------------------------------------------------------------------------------------------------------------
// E. video
// ---------------------------------------------------------------------------------------------------------------------------------
function videoItem(id, ms = 1000, extra = {}) { return Object.assign({ id, kind: "video", file: id + ".mp4", duration_ms: ms }, extra); }
function feed(rig, from, count, jumpAt = [], jumpBy = 3, startFrames = 100) {
  // called from `after`: one frame callback of the video per page callback: presented frames count up by 1, and by `jumpBy` at the callbacks in jumpAt
  return (r, idx) => {
    const s = r.showOf(rig.vid);
    if (!s || idx <= s.index || idx > s.index + count) return;
    const n = idx - s.index - 1;
    let pf = startFrames + n + jumpAt.filter((j) => j <= n).length * (jumpBy - 1);
    r.pres.noteVideoFrame({ now_perf_ms: r.nowv, presentation_perf_ms: r.nowv - 1, expected_display_perf_ms: r.nowv + 5, media_time_s: n / 30, presented_frames: pf });
  };
}
function caseVideo() {
  // presented frames 100,101,102,103,106,...: the jump of 3 at the 5th callback means two frames were missed (104, 105)
  const rig = new Rig(studyOf([videoItem("V1")]), {});
  rig.vid = "V1";
  rig.o.after = feed(rig, 0, 40, [4]);
  rig.run();
  const off = rig.off("V1");
  const vg = rig.ev("video_gap");
  check("E1", "video frames presented 100,101,102,103,106,...: two frames missed, flag video_frames_missed, one video_gap record (frame 106, missed 2)",
    off && off.flags.includes("video_frames_missed") && off.video.missed_total === 2 && off.video.first_presented_frames === 100 && vg.length === 1 && vg[0].presented_frames === 106 && vg[0].missed === 2 && off.video.events_logged === 1 && off.video.events_dropped === 0,
    JSON.stringify([off, vg]));
  check("E2", "the first video frame callback's own times are kept (now, presentation, expected display) and the media time of the first frame", off && near(off.video.first_media_time_s, 0) && near(off.video.first_now_perf_ms - off.video.first_presentation_perf_ms, 1.0, 0.0011) && near(off.video.first_expected_display_perf_ms - off.video.first_now_perf_ms, 5.0, 0.0011), JSON.stringify(off && off.video));
  const clean = new Rig(studyOf([videoItem("V1")]), {});
  clean.vid = "V1"; clean.o.after = feed(clean, 0, 40, []); clean.run();
  check("E3", "video frames presented one after the other: no flag, no record", !clean.off("V1").flags.includes("video_frames_missed") && clean.ev("video_gap").length === 0 && clean.off("V1").video.missed_total === 0, JSON.stringify(clean.off("V1")));
  // caps: 40 jumps at every callback of 5 videos: at most 25 records for one video and 100 for the run; the rest are counted. 5 videos: items 1-4 log 25 each = 100, item 5 logs none:
  // dropped = 15 * 4 + 40 = 100, every missed frame is counted (40 each)
  const items = [1, 2, 3, 4, 5].map((n) => videoItem("V" + n, 800));
  const storm = new Rig(studyOf(items), {
    after(r, idx) {
      const cur = r.pres.state().step;
      if (!cur || cur.kind !== "stimulus") return;
      const s = r.showOf(cur.id);
      if (!s || idx <= s.index) return;
      const n = idx - s.index - 1;
      r.pres.noteVideoFrame({ now_perf_ms: r.nowv, media_time_s: n / 30, presented_frames: 1000 * Number(cur.id.slice(1)) + 2 * n });
    },
  }).run();
  const offs = [1, 2, 3, 4, 5].map((n) => storm.off("V" + n));
  const logged = offs.map((o) => o.video.events_logged), dropped = offs.map((o) => o.video.events_dropped), missed = offs.map((o) => o.video.missed_total);
  const sum = storm.pres.summary();
  const nFrames = offs.map((o) => o.video.callbacks);
  check("E4", "video records are capped at 25 per video and 100 per run, and what is left out is counted",
    storm.ev("video_gap").length === 100 && same(logged, [25, 25, 25, 25, 0]) && sum.video.events_logged === 100 && dropped.every((d, i) => d === missed[i] - logged[i]) && sum.video.events_not_logged === missed.reduce((a, b) => a + b, 0) - 100,
    JSON.stringify({ logged, dropped, missed, nFrames, sum: sum.video }));
  // play to the end: removed in the callback after the end signal, planned_frames null
  const endRig = new Rig(studyOf([videoItem("V1", 1000, { duration_ms: undefined, until: "end" })]), {
    after(r, idx) { bump(r, "V1", 20, () => r.pres.noteVideoEnded()); },
  }).run();
  const eo = endRig.off("V1");
  check("E5", "a video that plays to its end is removed in the callback after the end signal (21 callbacks here), with no planned frame count and no flag", eo && eo.action === "ended" && eo.planned_frames === null && eo.actual_frames === 21 && same(eo.flags, []), JSON.stringify(eo));
  // a video that cannot be played (the page's show() says so): flagged decode_late, and it does NOT wait for an end that never comes: removed in the next callback, action 'ended'
  const failRig = new Rig(studyOf([videoItem("V1", 1000, { duration_ms: undefined, until: "end" }), colour("S2", 100)]), { failedIds: ["V1"] }).run();
  const fo = failRig.off("V1");
  check("E7", "a video that cannot be played (until its end): flagged decode_late, removed in the next callback (1 frame), the run goes on and completes",
    fo && fo.action === "ended" && fo.planned_frames === null && fo.actual_frames === 1 && same(fo.flags, ["decode_late"]) && failRig.off("S2") && failRig.ev("end")[0].outcome === "complete", JSON.stringify([fo, failRig.ev("end")]));
  // the failure comes later (the browser's error event 10 callbacks after the onset): the next callback removes it, 11 frames
  const lateFail = new Rig(studyOf([videoItem("V1", 1000, { duration_ms: undefined, until: "end" })]), { after(r) { bump(r, "V1", 10, () => r.pres.noteVideoFailed()); } }).run();
  const lf = lateFail.off("V1");
  check("E8", "a video that fails 10 callbacks after it came on is removed in the next callback (11 frames), flagged decode_late, action ended", lf && lf.action === "ended" && lf.actual_frames === 11 && same(lf.flags, ["decode_late"]), JSON.stringify(lf));
  // a picture that waits for a key and cannot be shown: flagged, and it still waits for the key (the person decides); nothing ends it earlier
  const keyFail = new Rig(studyOf([{ id: "I1", kind: "image", file: "a.png", until: "key" }]), { failedIds: ["I1"], after(r) { bump(r, "I1", 20, () => r.pres.advance()); } }).run();
  const kf = keyFail.off("I1");
  check("E9", "a picture that waits for a key and cannot be shown is flagged decode_late and stays until the key (21 callbacks here), action advance", kf && kf.action === "advance" && kf.actual_frames === 21 && same(kf.flags, ["decode_late"]), JSON.stringify(kf));
  const lateRig = new Rig(studyOf([colour("S1", 200)]), { lateIds: ["S1"] }).run();
  check("E6", "a picture that was not ready when it was shown is flagged decode_late", same(lateRig.off("S1").flags, ["decode_late"]), JSON.stringify(lateRig.off("S1")));
}

// ---------------------------------------------------------------------------------------------------------------------------------
// Q. time stamps in steps. The browser gives the stamp of a callback rounded to 0.1 ms (Edge) or 1 ms (some browsers). The source here is EXACT (the display runs at exactly hz) and
// only the stamps are rounded to the grid, at several phases. The refresh estimate comes from 60 gaps, as in the page. A bias of the estimate shows as a stimulus of 5 to 10 s whose
// counted frames differ from the planned ones. Hand-computed expectations: frames = hz * seconds (60 Hz, 5 s: 300; 120 Hz, 10 s: 1200; 144 Hz, 6 s: 864; ...). NO threshold on timing.
// ---------------------------------------------------------------------------------------------------------------------------------
function caseQuantized() {
  const quant = (x, q) => Math.round(x / q) * q;
  const table = [[60, 0.1, 5000, 300], [60, 0.1, 10000, 600], [120, 0.1, 5000, 600], [120, 0.1, 10000, 1200], [144, 0.1, 1000, 144], [144, 0.1, 6000, 864], [144, 0.1, 10000, 1440],
    [60, 1, 1000, 60], [60, 1, 5000, 300], [60, 1, 10000, 600]];
  const bad = [];
  let n = 0;
  for (const [hz, q, ms, frames] of table) {
    for (const phase of [0, 0.07, 0.31, 0.5]) {
      n++;
      const P = 1000 / hz;
      const rig = new Rig(studyOf([colour("S1", ms)], { blank_ms: 0 }), { warm: 60, start: quant(1000 + phase, q), rates: (i, ts) => quant(1000 + phase + (i + 1) * P, q) - ts }).run();
      const off = rig.off("S1");
      if (!off || off.planned_frames !== frames || off.actual_frames !== frames || off.flags.length) bad.push(`${hz} Hz, steps of ${q} ms, ${ms} ms, phase ${phase}: planned ${off && off.planned_frames}, counted ${off && off.actual_frames}, flags ${off && off.flags}, estimate ${rig.ev("refresh")[0].interval_ms}`);
    }
  }
  check("Q1", `stamps in steps of 0.1 ms and 1 ms: 5 to 10 s items count exactly the planned frames and carry no flag (${n} runs, 60/120/144 Hz, four phases each)`, bad.length === 0, bad.slice(0, 3).join(" | "));
  // one callback missing in the warm-up (a frame dropped at 25 of 60): its double gap is thrown out, the estimate and the count are not moved
  const P = 1000 / 60;
  const gap = new Rig(studyOf([colour("S1", 10000)], { blank_ms: 0 }), { warm: 60, start: quant(1000, 0.1), rates: (i, ts) => quant(1000 + (i + 1 + (i + 1 >= 25 ? 1 : 0)) * P, 0.1) - ts }).run();
  const go = gap.off("S1");
  check("Q2", "a callback missing in the warm-up (one double gap in 60) does not move the estimate: a 10 s item counts exactly 600 frames, no flag", go && go.planned_frames === 600 && go.actual_frames === 600 && go.flags.length === 0 && near(gap.ev("refresh")[0].interval_ms, P, 0.002), JSON.stringify([go, gap.ev("refresh")[0]]));
  // by hand: gaps 16.6, 16.6, 16.7, 16.7, 16.7, 16.7, 16.6, 50.0 -> median 16.7 (the middle two are 16.7 and 16.7); 50.0 is not within 40 % of it: left out; the mean of the other seven: 116.6 / 7 = 16.657...
  check("Q3", "the estimate by hand: the late gap is left out, the others are averaged (not their median)", near(core.estimateRefresh([16.6, 16.6, 16.7, 16.7, 16.7, 16.7, 16.6, 50.0]), (16.6 * 3 + 16.7 * 4) / 7, 1e-9)
    && core.estimateRefresh([16.7, 16.7, 16.7]) === 16.7 && core.estimateRefresh([]) === null && core.estimateRefresh([5, 40, 90, 200]) === 65 && core.estimateRefresh([5, 40, 90, 200, 1000]) === 90, JSON.stringify(core.estimateRefresh([16.6, 16.6, 16.7, 16.7, 16.7, 16.7, 16.6, 50.0])));
}

// ---------------------------------------------------------------------------------------------------------------------------------
// F. a changed refresh rate, keys, stop, the chance to save
// ---------------------------------------------------------------------------------------------------------------------------------
function caseRefreshKeysStop() {
  // 60 Hz, then (5 callbacks into S1) 120 Hz: after 16 gaps of 8.333 ms the median of the last 30 gaps is 8.333: refresh_changed, once. S2 is planned on the new interval: 60 frames.
  const rig = new Rig(studyOf([colour("S1", 500), colour("S2", 500)]), { rates: (i, ts, r) => { const s = r.showOf("S1"); return s && i >= s.index + 5 ? 1000 / 120 : R; } }).run();
  const o1 = rig.off("S1"), o2 = rig.off("S2");
  const ch = rig.ev("refresh", (e) => e.reason === "changed");
  check("F1", "the screen changes from 60 to 120 Hz inside S1: S1 is flagged refresh_changed (and its count differs), one 'changed' record of 8.333 ms", o1 && o1.flags.includes("refresh_changed") && o1.flags.includes("frame_count_differs") && ch.length === 1 && near(ch[0].interval_ms, 8.333, 0.0006), JSON.stringify([o1, ch]));
  check("F2", "S2 is planned on the new interval: 60 frames, 60 counted, no flag", o2 && o2.planned_frames === 60 && o2.actual_frames === 60 && same(o2.flags, []), JSON.stringify(o2));
  // keys: advance 7 callbacks after the onset: removed in the next callback (8 frames counted), action advance, the time of the advance written, no planned count, no flag
  let advanced = false, early = null;
  const k = new Rig(studyOf([{ id: "K1", kind: "text", text: "Press a key", until: "key" }]), {
    after(r, idx) {
      if (!advanced && r.showOf("K1") === null) early = r.pres.advance();
      bump(r, "K1", 7, () => { advanced = r.pres.advance(); r.keyNow = r.nowv; r.pres.advance(); });
    },
  }).run();
  const ko = k.off("K1");
  check("F3", "a stimulus that waits for a key: removed in the callback after the key (8 callbacks), action advance, the time of the key written, no flag", ko && ko.action === "advance" && ko.actual_frames === 8 && ko.planned_frames === null && same(ko.flags, []) && near(ko.action_perf_ms, k.keyNow, 0.001) && advanced === true, JSON.stringify(ko));
  check("F4", "a key press while nothing waits for one does nothing", early === false, String(early));
  // stop in the middle of a stimulus: the stimulus is closed with action 'stopped' (no flag for that), the end record says stopped, no more callbacks
  const st = new Rig(studyOf([colour("S1", 5000)]), { after(r) { bump(r, "S1", 3, () => r.pres.stop()); } }).run();
  const so = st.off("S1"), end = st.ev("end")[0];
  const types = st.events.map((e) => e.type);
  check("F5", "stop in the middle of a stimulus: its record says 'stopped', the end record says stopped, the callbacks stop", so && so.action === "stopped" && so.raf_perf_ms === null && end && end.outcome === "stopped" && types.lastIndexOf("off") < types.lastIndexOf("end") && st.cb === null && st.pres.state().phase === "stopped", JSON.stringify([so, end]));
  // the chance to save: the hook is called at the start of each blank interval of at least 150 ms, and nothing is on screen then
  const study = studyOf([colour("S1", 300), colour("S2", 300, { interval_ms: 100 }), colour("S3", 300)]);
  const hk = new Rig(study, {}).run();
  const blanks = hk.plan.steps.filter((s) => s.kind === "blank" && s.ms >= 150).length;
  check("F6", "the chance to save a part of the log comes only in blank intervals of 150 ms or more, never while a stimulus is on (lead + S1's + S3's blank = 3 of 4 blanks)", hk.blankHooks.length === blanks && blanks === 3 && hk.blankHooks.every((b) => b.kind === "blank" && !b.stimulusOn), JSON.stringify(hk.blankHooks));
  // the limit itself: a blank of 150 ms offers the chance, 149 ms does not, 151 ms does (the lead blank of 1000 ms comes first)
  const edge = new Rig(studyOf([colour("S1", 300, { interval_ms: 150 }), colour("S2", 300, { interval_ms: 149 }), colour("S3", 300, { interval_ms: 151 })]), {}).run();
  check("F6b", "the chance to save comes at a blank of exactly 150 ms and not at one of 149 ms (blanks of 1000, 150, 149 and 151 ms: the chance at 1000, 150 and 151)", same(edge.blankHooks.map((b) => b.ms), [1000, 150, 151]), JSON.stringify(edge.blankHooks));
  check("F7", "the run ends complete with a summary that counts what was shown", (() => { const s = hk.pres.summary(); return s.outcome === "complete" && s.stimuli_shown === 3 && s.stimuli_flagged === 0 && s.callbacks === hk.stamps.length; })(), JSON.stringify(hk.pres.summary()));
}

// the records of stimuli that follow one another with no blank between them stay in the order of events: on A, off A, on B, off B, ...
function caseOrder() {
  const rig = new Rig(studyOf([colour("A", 100), colour("B", 100), colour("C", 100)], { blank_ms: 0 })).run();
  const seq = rig.events.filter((e) => e.type === "on" || e.type === "off").map((e) => e.type + " " + e.id);
  check("L1", "stimuli with no blank between them: the records stay in order (on A, off A, on B, off B, on C, off C)", same(seq, ["on A", "off A", "on B", "off B", "on C", "off C"]), JSON.stringify(seq));
  const offA = rig.off("A"), onB = rig.on("B");
  check("L2", "the stamp of the callback after a change is written in the record of the change, and the next stimulus starts in that same callback", offA && onB && offA.raf_perf_ms === onB.raf_perf_ms && near(offA.next_raf_perf_ms - offA.raf_perf_ms, R, 0.0011), JSON.stringify([offA, onB]));
}

// ---------------------------------------------------------------------------------------------------------------------------------
// G. deviation implies flag (seeded, scripted; the oracle is built from the scripted stamps, not from the scheduler)
// ---------------------------------------------------------------------------------------------------------------------------------
function caseDeviation() {
  let s = 20240229;                                       // a plain linear congruential generator (not the shuffle generator of the scheduler)
  const rnd = () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  const items = [];
  for (let i = 0; i < 40; i++) items.push(colour("S" + String(i + 1).padStart(2, "0"), 16 + Math.floor(rnd() * 1500)));
  const jit = [];
  const skips = {};
  for (let i = 0; i < 12000; i++) { jit.push((rnd() - 0.5) * 6); if (i > 20 && rnd() < 0.02) skips[i] = 1 + Math.floor(rnd() * 4); }       // +-3 ms noise on each stamp, 2 % of the callbacks late by 1 to 4 frames
  const rig = new Rig(studyOf(items, { blank_ms: 100 }), {
    skips, rates: (i, ts, r) => R + (jit[i + 1] - jit[i]),
  }).run();
  const offs = rig.events.filter((e) => e.type === "off");
  const est = rig.ev("refresh")[0].interval_ms;
  let dev = 0, devNoFlag = 0, gapOracle = 0, missedGap = 0, falseGap = 0, badFrames = 0;
  for (const o of offs) {
    const sh = rig.shows.find((x) => x.id === o.id), hd = rig.hides.find((x) => x.id === o.id);
    if (o.planned_frames !== o.actual_frames) { dev++; if (o.flags.length === 0) devNoFlag++; }
    let realGap = false;
    for (let i = sh.index + 1; i <= hd.index; i++) if (rig.stamps[i] - rig.stamps[i - 1] > 1.5 * est) realGap = true;
    if (realGap) gapOracle++;
    if (realGap && !o.flags.includes("frame_gap_gt_1p5x")) missedGap++;
    if (!realGap && o.flags.includes("frame_gap_gt_1p5x")) falseGap++;
    if (o.actual_frames !== hd.index - sh.index) badFrames++;
  }
  check("G1", "deviation implies flag: every stimulus whose counted frames differ from the plan carries at least one flag", offs.length === 40 && dev >= 3 && devNoFlag === 0, JSON.stringify({ stimuli: offs.length, deviations: dev, withoutFlag: devNoFlag }));
  check("G2", "the gap flag matches an oracle made from the scripted stamps: no gap missed, no gap invented", gapOracle >= 3 && missedGap === 0 && falseGap === 0, JSON.stringify({ stimuli_with_gap: gapOracle, missedGap, falseGap }));
  check("G3", "the frames counted equal the callbacks between the onset and the removal in the scripted source", badFrames === 0, String(badFrames));
  check("G4", "the refresh estimate is within 1 ms of the scripted 16.667 ms although every stamp has noise", near(est, 16.667, 1.0), String(est));
  measurements.deviation_run = JSON.stringify({ stimuli: offs.length, deviations: dev, gap_stimuli: gapOracle, callbacks: rig.stamps.length });
}

// ---------------------------------------------------------------------------------------------------------------------------------
// H. the size of the log
// ---------------------------------------------------------------------------------------------------------------------------------
function caseBudget() {
  // a worst case: huge time stamps, every flag forced on every step, 30 videos with 40-character names, a storm of gaps and of video gaps, a clock step at every step
  const items = [];
  for (let i = 0; i < 60; i++) {
    const id = "ITEM_" + String(i).padStart(3, "0") + "_" + "x".repeat(27);
    items.push(i % 2 ? { id, kind: "video", file: "v" + i + ".mp4", duration_ms: 400 + (i % 5) * 100 } : { id, kind: "image", file: "p" + i + ".png", duration_ms: 400 + (i % 7) * 100 });
  }
  const v = core.validateStudy(studyOf(items, { flash: true, blank_ms: 200, fixation_ms: 150 }));
  const keeper = core.createLogKeeper();
  let stepSum = 0;
  const rig = new Rig(v.study, {
    start: 1.2e9, wallBase: 1731700000000, nowOffset: 0.37,
    extraFlags: () => core.FLAGS.slice(),
    rates: (i) => (i < 12 ? R : (i % 2 ? R * 3 : R)),
    after(r, idx) {
      const cur = r.pres.state().step;
      if (idx % 3 === 0) { stepSum += 11; r.wallSteps.push({ atPerf: r.nowv + 1, ms: 11 }); }
      if (cur && cur.kind === "stimulus" && cur.item.kind === "video") { const s = r.showOf(cur.id); if (s) r.pres.noteVideoFrame({ now_perf_ms: r.nowv, presentation_perf_ms: r.nowv - 1, expected_display_perf_ms: r.nowv + 3, media_time_s: 123456.789, presented_frames: 90000000 + 3 * idx }); }
      if (idx % 25 === 7) { r.at(r.nowv + 1, () => r.pres.pageHidden()); r.at(r.nowv + 2, () => r.pres.pageVisible()); r.at(r.nowv + 400, () => r.pres.resume()); }
    },
  });
  const logged = [];
  const orig = rig.events.push.bind(rig.events);
  rig.events.push = (e) => { keeper.add(e); return orig(e); };
  rig.run(400000);
  const est = core.estimateLogBytes(v.study);
  const sum = rig.pres.summary();
  const real = keeper.totalBytes();
  const kinds = {};
  for (const e of rig.events) kinds[e.type] = (kinds[e.type] || 0) + 1;
  check("H1", "the worst-case size worked out before the start is above the size of a stormy run with every flag forced on (the caps hold)", est.bytes >= real && real > 20000, JSON.stringify({ estimate: est.bytes, real, kinds }));
  check("H2", "the caps hold: at most 100 gap records, 100 blank records, 100 video records, 20 pause records, 100 clock records", (kinds.gap || 0) <= 100 && (kinds.blank || 0) <= 100 && (kinds.video_gap || 0) <= 100 && (kinds.pause || 0) <= 20 && (kinds.clock || 0) <= 100, JSON.stringify(kinds));
  check("H3", "what the caps leave out is counted in the summary, not lost", sum.frame_gaps.count > 100 && sum.frame_gaps.not_logged === sum.frame_gaps.count - sum.frame_gaps.logged && sum.frame_gaps.logged === 100 && sum.video.events_not_logged > 0, JSON.stringify(sum.frame_gaps) + JSON.stringify(sum.video));
  measurements.worst_case_run = JSON.stringify({ estimate: est.bytes, real_bytes: real, ratio: Math.round(100 * real / est.bytes) + " %" });
  // the estimate at the limits
  const big = (n, kind) => core.validateStudy(studyOf(Array.from({ length: n }, (_, i) => (kind === "video" ? { id: "V" + "x".repeat(30) + String(i).padStart(5, "0"), kind: "video", file: "a.mp4" } : { id: "T" + i, kind: "text", text: "hello", duration_ms: 500 })))).study;
  const e1 = core.estimateLogBytes(big(1000, "text")), e2 = core.estimateLogBytes(big(1000, "video")), e3 = core.estimateLogBytes(big(5, "text"));
  check("H4", "the estimate: 5 items is far below the warning; 1000 text items warns but may start; 1000 videos is refused", !e3.warn && !e3.refuse && e1.warn && !e1.refuse && e2.refuse, JSON.stringify([e3.bytes, e1.bytes, e2.bytes]));
  measurements.estimates = JSON.stringify({ items5: e3.bytes, items1000_text: e1.bytes, items1000_video: e2.bytes });
  // the header of the log (the study and the planned order) counts too: 1000 text items of 500 characters differ from 1000 of one character only in the header, by exactly 1000 * 499 bytes
  // (and by 500 more per item when every character takes two bytes in UTF-8); the server refuses a log over 1,000,000 bytes, header included
  const texts = (n, ch) => core.validateStudy(studyOf(Array.from({ length: n }, (_, i) => ({ id: "T" + String(i).padStart(4, "0"), kind: "text", text: ch.repeat(500), duration_ms: 500 })))).study;
  const one = (n, ch) => core.validateStudy(studyOf(Array.from({ length: n }, (_, i) => ({ id: "T" + String(i).padStart(4, "0"), kind: "text", text: ch, duration_ms: 500 })))).study;
  const h1 = core.estimateLogBytes(one(1000, "x")), h500 = core.estimateLogBytes(texts(1000, "x")), h500e = core.estimateLogBytes(texts(1000, "\u00e4"));
  check("H5", "the size counted at the start includes the header: 500 characters per text instead of 1 adds exactly 1000 * 499 bytes, two-byte letters 1000 * 500 more, and 1000 such texts are refused",
    h500.bytes - h1.bytes === 1000 * 499 && h500e.bytes - h500.bytes === 1000 * 500 && h500.refuse && !h1.refuse, JSON.stringify([h1.bytes, h500.bytes, h500e.bytes]));
}

// ---------------------------------------------------------------------------------------------------------------------------------
// I. the log keeper
// ---------------------------------------------------------------------------------------------------------------------------------
function caseKeeper() {
  const enc = new TextEncoder();
  const k = core.createLogKeeper({ partMaxBytes: 1000 });
  const recs = [{ type: "a", v: "\u00e4\u00f6" }, { type: "b", n: 1.5 }, { type: "c", s: "x".repeat(300) }, { type: "d", s: "y".repeat(300) }, { type: "e", s: "z".repeat(300) }];
  for (const r of recs) k.add(r);
  const made = k.cut();
  const parsed = made.map((p) => JSON.parse(p.text));
  const flat = parsed.flatMap((p) => p.events);
  check("I1", "records go into numbered parts that are valid JSON, in order, none above the limit, and nothing is lost", made.length === 2 && parsed.every((p, i) => p.n === i) && same(flat, recs) && made.every((p) => p.bytes <= 1000 && p.bytes === enc.encode(p.text).length), JSON.stringify(made.map((p) => [p.n, p.bytes, p.records])));
  const again = k.pending()[0].text;
  check("I2", "a part that was not delivered is sent again byte for byte", again === made[0].text && k.pending().length === 2, "");
  k.ack(0);
  check("I3", "an acknowledged part is not pending any more; the part numbers go on", k.pending().length === 1 && k.pending()[0].n === 1 && (k.add({ type: "f" }), k.cut()[0].n === 2), "");
  check("I4", "the whole log as text for 'Save a copy' holds every record in order", (() => { const t = JSON.parse(k.copyText({ x: 1 })); return t.header.x === 1 && t.events.length === 6 && t.events[0].type === "a" && t.events[5].type === "f"; })(), "");
  check("I5", "the byte length of a text is the UTF-8 length (checked against the browser's own encoder for plain, accented, CJK and emoji text)", ["abc", "\u00e4\u00f6\u00fc", "\u4e2d\u6587", "\ud83d\ude00x", "\u20ac"].every((t) => core.utf8Length(t) === enc.encode(t).length), "");
  // the rule of the annotation store: leaving loses work when something is unsaved AND (saving fails OR 60,000 bytes or more are waiting)
  const w = core.createLogKeeper();
  const fill = (bytes) => { const k2 = core.createLogKeeper(); let n = 0; while (n < bytes) n += k2.add({ s: "q".repeat(Math.min(900, Math.max(1, bytes - n - 20))) }); return k2; };
  const cases = [
    [w, {}, false, "nothing waiting"], [w, { failing: true }, false, "nothing waiting, saving failing"], [w, { stale: true }, false, "nothing waiting, stale"],
  ];
  const a = core.createLogKeeper(); a.add({ x: 1 });
  cases.push([a, {}, false, "a little waiting"], [a, { failing: true }, true, "a little waiting, saving failing"], [a, { stale: true }, true, "a little waiting, stale"]);
  const b = fill(59000), c = fill(60000);
  cases.push([b, {}, b.unsentBytes() < 60000 ? false : "?", "just below 60,000 bytes waiting"], [c, {}, c.unsentBytes() >= 60000 ? true : "?", "60,000 bytes or more waiting"]);
  const bad = cases.filter(([kp, opt, want]) => kp.wouldLoseWork(opt) !== want);
  check("I6", "wouldLoseWork(): only with something unsaved and (saving failing, stale, or 60,000 bytes or more waiting)", bad.length === 0, JSON.stringify(bad.map((x) => x[3])));
  const exact = core.createLogKeeper({ unsavedWarnBytes: 100 });
  const mk = (n) => { const q = core.createLogKeeper({ unsavedWarnBytes: 100 }); q.add({ s: "a".repeat(n) }); return q; };
  const len = (n) => mk(n).unsentBytes();
  let n99 = 0; while (len(n99 + 1) < 100) n99++;
  check("I7", "the boundary: 99 bytes waiting does not warn, exactly 100 does", !mk(n99).wouldLoseWork() && len(n99) === 99 && len(n99 + 1) === 100 && mk(n99 + 1).wouldLoseWork(), JSON.stringify([len(n99), len(n99 + 1)]));
  check("I8", "a part is cut only in a blank interval, when enough is waiting or enough time passed, and not near the part limit",
    !core.checkpointDue({ waitingBytes: 0, sinceLastMs: 1e9, partsMade: 0, partLimit: 200 }) && !core.checkpointDue({ waitingBytes: 4095, sinceLastMs: 29999, partsMade: 0, partLimit: 200 })
    && core.checkpointDue({ waitingBytes: 4096, sinceLastMs: 0, partsMade: 0, partLimit: 200 }) && core.checkpointDue({ waitingBytes: 10, sinceLastMs: 30000, partsMade: 0, partLimit: 200 })
    && !core.checkpointDue({ waitingBytes: 99999, sinceLastMs: 1e9, partsMade: 198, partLimit: 200 }) && core.checkpointDue({ waitingBytes: 99999, sinceLastMs: 0, partsMade: 197, partLimit: 200 }), "");
}

// ---------------------------------------------------------------------------------------------------------------------------------
// J. the study, the plan, the seeded shuffle
// ---------------------------------------------------------------------------------------------------------------------------------
function caseStudyPlan(expected) {
  const good = studyOf([colour("A", 500), { id: "B", kind: "text", text: "Hello", duration_ms: 16 }, { id: "C", kind: "image", file: "p.png", until: "key" }, { id: "D", kind: "video", file: "v.mp4" }]);
  const v = core.validateStudy(good);
  check("J1", "a good study is accepted; a video without a duration plays to its end", v.ok && v.study.items[3].until === "end" && v.study.items[0].colour === "#ff0000", JSON.stringify(v.errors));
  const bads = [
    ["duration 15", { items: [colour("A", 15)] }], ["duration 600001", { items: [colour("A", 600001)] }], ["duration 16.5", { items: [colour("A", 16.5)] }], ["no duration for a colour", { items: [{ id: "A", kind: "colour", colour: "#000000" }] }],
    ["both ms and until", { items: [{ id: "A", kind: "text", text: "x", duration_ms: 100, until: "key" }] }], ["until end for text", { items: [{ id: "A", kind: "text", text: "x", until: "end" }] }],
    ["duplicate names", { items: [colour("A", 100), colour("A", 100)] }], ["empty list", { items: [] }], ["no items", {}], ["a bad kind", { items: [{ id: "A", kind: "audio", duration_ms: 100 }] }],
    ["a bad colour", { items: [{ id: "A", kind: "colour", colour: "red", duration_ms: 100 }] }], ["empty text", { items: [{ id: "A", kind: "text", text: "  ", duration_ms: 100 }] }],
    ["a folder in a file name", { items: [{ id: "A", kind: "image", file: "a/b.png", duration_ms: 100 }] }], ["a backslash in a file name", { items: [{ id: "A", kind: "image", file: "a\\b.png", duration_ms: 100 }] }],
    ["a drive letter", { items: [{ id: "A", kind: "image", file: "C:b.png", duration_ms: 100 }] }], ["dot dot", { items: [{ id: "A", kind: "image", file: "..", duration_ms: 100 }] }],
    ["a control character", { items: [{ id: "A", kind: "text", text: "a\u0001b", duration_ms: 100 }] }], ["a name with a space", { items: [{ id: "A B", kind: "text", text: "x", duration_ms: 100 }] }],
    ["a name of 41 characters", { items: [{ id: "A".repeat(41), kind: "text", text: "x", duration_ms: 100 }] }], ["NaN", { items: [{ id: "A", kind: "text", text: "x", duration_ms: NaN }] }],
    ["negative blank", { blank_ms: -1, items: [colour("A", 100)] }], ["a bad order", { order: "random", items: [colour("A", 100)] }], ["a bad seed", { seed: -1, items: [colour("A", 100)] }],
    ["1001 items", { items: Array.from({ length: 1001 }, (_, i) => colour("S" + i, 100)) }], ["a string instead of a study", "x"], ["an array instead of a study", []],
  ];
  const wrong = bads.filter(([, s]) => core.validateStudy(s).ok).map((x) => x[0]);
  check("J2", "every one of " + bads.length + " bad studies is refused", wrong.length === 0, JSON.stringify(wrong));
  const edge = core.validateStudy({ items: [colour("A", 16), colour("B", 600000), { id: "C".repeat(40), kind: "text", text: "x".repeat(500), duration_ms: 100 }, { id: "D", kind: "image", file: "x".repeat(120), duration_ms: 100 }] });
  check("J3", "the limits themselves are accepted: 16 ms, 600000 ms, a 40-character name, a 500-character text, a 120-character file name", edge.ok, JSON.stringify(edge.errors));
  const samples = [];
  for (const [, s] of bads) { const r = core.validateStudy(s); for (const e of r.errors) samples.push(e); }
  window.__errorTexts = samples;
  // the plan: lead blank, [fixation] item blank ..., without flash; with the flash: lead blank, FLASH_START, blank, ..., blank, FLASH_END, blank
  const p0 = core.buildPlan(core.validateStudy(studyOf([colour("A", 100), colour("B", 100, { interval_ms: 0 }), colour("C", 100)], { blank_ms: 300 })).study);
  check("J4", "the plan without flash: lead blank, A, blank, B (no blank after it: its interval is 0), C, blank", same(p0.steps.map((s) => s.kind + ":" + s.id), ["blank:blank", "stimulus:A", "blank:blank", "stimulus:B", "stimulus:C", "blank:blank"]), JSON.stringify(p0.steps.map((s) => s.kind + ":" + s.id)));
  const p1 = core.buildPlan(core.validateStudy(studyOf([colour("A", 100)], { flash: true, fixation_ms: 400, blank_ms: 300 })).study);
  check("J5", "the plan with the flash and a fixation cross: lead, start flash (4 frames), blank, cross, A, blank, blank, end flash (4 frames), blank", same(p1.steps.map((s) => s.kind + ":" + s.id), ["blank:blank", "flash:FLASH_START", "blank:blank", "fixation:fixation", "stimulus:A", "blank:blank", "blank:blank", "flash:FLASH_END", "blank:blank"]) && p1.steps[1].frames === 4 && p1.steps[7].frames === 4 && p1.steps.every((s, i) => s.index === i), JSON.stringify(p1.steps.map((s) => s.kind + ":" + s.id)));
  // the seeded shuffle against the references computed in Python
  const e = expected || {};
  const rngOk = (e.rng || []).every((r) => { const g = core.mulberry32(r.seed); return r.values.every((x) => g() === x); });
  check("J6", "the generator (mulberry32) gives the values of the Python reference for " + (e.rng || []).length + " seeds, exactly", (e.rng || []).length >= 6 && rngOk, JSON.stringify((e.rng || []).slice(0, 1)));
  const badShuffle = (e.shuffles || []).filter((x) => !same(core.seededOrder(x.n, x.seed), x.order)).map((x) => [x.n, x.seed]);
  check("J7", "the seeded shuffle equals the Python reference for " + (e.shuffles || []).length + " (size, seed) pairs", (e.shuffles || []).length >= 20 && badShuffle.length === 0, JSON.stringify(badShuffle.slice(0, 3)));
  const badOrder = (e.studies || []).filter((x) => { const st = core.validateStudy(x.study); return !st.ok || !same(core.buildPlan(st.study).order_ids, x.ids); }).map((x) => x.name);
  check("J8", "the order of a whole study ('fixed', 'shuffle', 'blocks') equals the Python reference for " + (e.studies || []).length + " studies", (e.studies || []).length >= 6 && badOrder.length === 0, JSON.stringify(badOrder));
  check("J9", "every shuffle is a permutation and the seed 0 / the largest seed work", [0, 4294967295, 12345].every((sd) => { const o = core.seededOrder(50, sd); return same(o.slice().sort((a, b) => a - b), Array.from({ length: 50 }, (_, i) => i)); }), "");
}

// ---------------------------------------------------------------------------------------------------------------------------------
// K. the rest: the timing check numbers, the pattern, the purity of the core
// ---------------------------------------------------------------------------------------------------------------------------------
async function caseMisc() {
  // stamps 0, 10, 20, 30, 60: gaps 10, 10, 10, 30: median 10, the 95th percentile (nearest rank: ceil(0.95 * 4) = 4th) 30, maximum 30, one gap above 15
  const t = core.timingCheckStats([0, 10, 20, 30, 60]);
  check("K1", "the timing check numbers from the callback stamps 0,10,20,30,60: median 10, 95th percentile 30, maximum 30, one gap above 1.5 x the median", t.median_ms === 10 && t.p95_ms === 30 && t.max_ms === 30 && t.gaps_over_1p5x === 1 && t.callbacks === 5, JSON.stringify(t));
  const stamps = [0]; for (let i = 0; i < 20; i++) stamps.push(stamps[i] + (i === 7 ? 100 : 10));       // 20 gaps: nineteen of 10 ms and one of 100 ms
  const t2 = core.timingCheckStats(stamps);
  check("K1b", "the 95th percentile of 20 gaps (nineteen of 10 ms, one of 100 ms) is the 19th smallest, 10 ms, not the maximum (100 ms); one gap is above 1.5 x the median", t2.median_ms === 10 && t2.p95_ms === 10 && t2.max_ms === 100 && t2.gaps_over_1p5x === 1, JSON.stringify(t2));
  check("K2", "the timing check pattern: two greys, a pair of changes about once a second, 600 frames", core.TIMING_CHECK.frames === 600 && core.TIMING_CHECK.colours.length === 2 && core.TIMING_CHECK.colours[0] !== core.TIMING_CHECK.colours[1] && core.TIMING_CHECK.hold_ms >= 250, JSON.stringify(core.TIMING_CHECK));
  check("K3", "median and quantile by hand: [3,1,2] -> 2; [1,2,3,4] -> 2.5; the 0.95 quantile of 1..20 is 19", core.median([3, 1, 2]) === 2 && core.median([1, 2, 3, 4]) === 2.5 && core.quantile(Array.from({ length: 20 }, (_, i) => i + 1), 0.95) === 19, "");
  // the late gaps 100 and 90 are left out; the other eight are five of 16.7 and three of 16.6: (5 * 16.7 + 3 * 16.6) / 8 = 16.6625
  check("K4", "a refresh estimate is not moved by a few late callbacks (they are left out; the others are averaged)", near(core.estimateRefresh([16.7, 16.6, 16.7, 100, 16.7, 16.6, 90, 16.7, 16.7, 16.6]), 16.6625, 1e-9), String(core.estimateRefresh([16.7, 16.6, 16.7, 100, 16.7, 16.6, 90, 16.7, 16.7, 16.6])));
  check("K5", "the PC clock reading as a decimal string of nanoseconds: 1731700000123 ms -> 1731700000123000000; not a number above 2^53", core.wallNs(1731700000123) === "1731700000123000000" && typeof core.wallNs(1) === "string" && core.wallNs(NaN) === null, "");
  check("K6", "round to a microsecond: 12.34567 -> 12.346, null for what is not a number", core.r3(12.34567) === 12.346 && core.r3(NaN) === null && core.r3(undefined) === null, "");
  // every plain-words text of the core
  const texts = Object.values(core.FLAG_TEXT);
  check("K8", "every flag has a plain phrase, and none of them says what the screen showed or what a person saw (they say what the callbacks did)", core.FLAGS.every((f) => typeof core.FLAG_TEXT[f] === "string" && core.FLAG_TEXT[f].length > 10
    && !/\b(person|participant|saw|seen|viewer|screen)\b/i.test(core.FLAG_TEXT[f]) && !/\bso\b/i.test(core.FLAG_TEXT[f])) && Object.keys(core.FLAG_TEXT).length === core.FLAGS.length, JSON.stringify(core.FLAG_TEXT));
  return texts;
}

// ---------------------------------------------------------------------------------------------------------------------------------
async function main() {
  let expected = null;
  if (new URLSearchParams(location.search).get("wait") === "1") {
    for (let i = 0; i < 400 && !window.__expected; i++) await new Promise((r) => setTimeout(r, 50));
    expected = window.__expected || null;
  }
  const errors = [];
  const run = async (name, fn) => { try { return await fn(); } catch (e) { errors.push(name + ": " + (e && e.stack ? e.stack.split("\n").slice(0, 3).join(" / ") : e)); check("X_" + name, name + " ran without an error", false, String(e && e.message)); return null; } };
  for (const [name, fn] of [["rounding", caseRounding], ["boundary", caseBoundary], ["short", caseShort], ["gaps", caseGaps], ["hidden", caseHidden], ["clock", caseClock], ["video", caseVideo],
    ["quantized", caseQuantized], ["refresh_keys_stop", caseRefreshKeysStop], ["order", caseOrder], ["deviation", caseDeviation], ["budget", caseBudget], ["keeper", caseKeeper]]) await run(name, fn);
  await run("study_plan", () => caseStudyPlan(expected));
  const texts = (await run("misc", caseMisc)) || [];
  window.__result = { done: true, ok: errors.length === 0 && checks.every((c) => c.pass), checks, errors, measurements, texts: texts.concat(window.__errorTexts || []),
    timing_check: { frames: core.TIMING_CHECK.frames, colours: core.TIMING_CHECK.colours.slice(), hold_ms: core.TIMING_CHECK.hold_ms }, expected_given: !!expected, limits: core.LIMITS, timing: core.TIMING };
  window.__done = true;
  say(`${checks.filter((c) => c.pass).length} of ${checks.length} checks passed`);
}
main().catch((e) => { window.__result = { done: true, ok: false, checks, errors: [String(e && e.stack || e)], measurements, texts: [] }; window.__done = true; });
