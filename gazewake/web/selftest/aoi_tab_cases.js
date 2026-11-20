// Cases for the "Areas" tab (gazewake/web/js/aoi.js, docs/FEATURES_SPEC.md, Areas). They run in the browser, on the test server of tools/selftest_aoi_tab.py (the mock
// session with the REAL routes of the areas of interest), driven by aoi_tab.js. Everything here is made up, and every expected value is worked out by hand in the comment
// beside it, never computed by the code under test (the few places that use the page's own formatter say so).
//
//   import { cases, runCases, scenes, collectedTexts } from "./aoi_tab_cases.js";
//   const results = await runCases();               // [{name, ok, detail}]  (runCases("gate") runs the cases whose name contains the text)
//
// The tab is mounted three ways:
//   * mountTab(): into a plain box of the width of the drawer, with a FAKE overlay (the contract of js/aoi.js: createFakeOverlay below, made of the pure edits of
//     aoi_geometry.js) and an in-memory server (memoryApi), so that every answer, failure and order of requests is under the case's control;
//   * the same with the real server (realApi = the page's own api), for the numbers, the file and the 409 that only the real routes can give;
//   * in the real analysis drawer (drawerApp), the way the page does it, for the layout and the tab gate.
// The REAL overlay (js/aoi_overlay.js) is tested against the contract in one case and drawn on by the driver's real mouse and key events.
import { start } from "../js/main.js";
import * as api from "../js/api.js";
import { mount as mountAnalysis } from "../js/analysis.js";
import { TABS as REAL_TABS } from "../js/features.js";
import * as AOI from "../js/aoi.js";
import * as G from "../js/aoi_geometry.js";

export const cases = [];
const add = (name, run) => cases.push({ name, run });

// ---------------------------------------------------------------- small tools

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function check(cond, message) { if (!cond) throw new Error(message); }
function eq(actual, expected, what) {
  const a = JSON.stringify(actual), b = JSON.stringify(expected);
  if (a !== b) throw new Error(`${what}: expected ${b}, got ${a}`);
}
async function until(condition, ms, message) {
  const t0 = performance.now();
  for (;;) {
    const v = await condition();
    if (v) return v;
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(12);
  }
}
const nextFrame = () => new Promise((r) => { requestAnimationFrame(() => requestAnimationFrame(r)); setTimeout(r, 300); });
const clone = (v) => JSON.parse(JSON.stringify(v));
const count = (text, part) => text.split(part).length - 1;

// ---------------------------------------------------------------- the words that are collected for the wording lint of the driver (tests/contract.py banned_hits)

const texts = new Map();                                      // text -> the case that first showed it
let currentCase = "";
/** Every piece of text a person can read or hear in `root`: text nodes and the aria-label / title / placeholder of every element. */
function collect(root) {
  const seen = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n.nodeValue.replace(/\s+/g, " ").trim();
    if (t) seen.push(t);
  }
  for (const e of root.querySelectorAll("*")) for (const a of ["aria-label", "title", "placeholder"]) {
    const v = e.getAttribute(a);
    if (v) seen.push(v.replace(/\s+/g, " ").trim());
  }
  for (const t of seen) if (!texts.has(t)) texts.set(t, currentCase);
  return seen;
}
export const collectedTexts = () => [...texts.entries()].map(([text, where]) => ({ text, where }));
const FORBIDDEN = /\b(looked|looking at|look at|hit rate|attention|watched|stared|saw)\b/i;
/** The wording rule: a gaze point is "inside the area"; nobody "looked at" anything. */
function checkWording(root, what) {
  for (const t of collect(root)) {
    const m = t.match(FORBIDDEN);
    if (m) throw new Error(`${what}: the words "${m[0]}" must not appear: ${t.slice(0, 120)}`);
  }
}

// ---------------------------------------------------------------- the viewer, a fake clip-less world

let app = null;
const noop = () => ({ resize() {}, destroy() {} });
/** The shared context of the viewer (the viewer is opened once, with an empty drawer; every tab of these cases gets a context derived from it). */
async function theApp() {
  if (app) return app.ctx;
  api.prefs.remove("analysis");
  app = await start({ search: "", panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs: [] }), tracks: noop, lanes: noop, map: noop } });
  check(!app.error, `the viewer did not open: ${app.error}`);
  window.__app = app;
  return app.ctx;
}
function dropApp() {
  if (app) { app.destroy(); app = null; }
}

/** A context for one tab: the viewer's own (so the stretch list, the formatter and the video are real) with a session whose features and an api that this case chooses. */
function makeCtx(base, { features, api: theApi, scene } = {}) {
  const c = Object.create(base);
  c.session = { ...base.session, features };
  c.api = theApi || base.api;
  if (scene !== undefined) c.scene = scene;                    // an own property: shadows the viewer's (undefined / null = no video is shown)
  return c;
}

// ---------------------------------------------------------------- the in-memory server of the areas

/** The fake of the routes of api_aoi.py. `st` holds the saved document and the faults to inject; every request is recorded in `calls`. Unknown paths go to the real server. */
function memoryApi(base, opts = {}) {
  const real = base.api;
  const rid = base.session.rid;
  const st = {
    revision: opts.revision ?? 0, areas: opts.areas ? clone(opts.areas) : [], notes: opts.notes || [], scene_px: opts.scene_px || [640, 480],
    failGet: [], failPut: [], failMetrics: [], failHeat: [], failBin: [], hold: null, putDelay: 0, metricsDelay: 0, heatDelay: 0,
    imported: opts.imported ?? null, importedAnswer: opts.importedAnswer || ((path, s) => importedFor(s.imported)), failImported: [], importedDelay: 0,
    metrics: opts.metrics || ((path, s) => metricsFor(s.areas)), heat: opts.heat || ((path, s) => heatFor(s.areas, path)), csv: opts.csv || (() => csvBytes("area,x\r\n")),
  };
  const calls = [];
  const fail = (f) => new api.ApiError(f.message || `fault ${f.status}`, f.status, f.body || null);
  const answer = () => ({ version: 1, revision: st.revision, scene_px: st.scene_px, limits: { areas: 30, points_min: 3, points_max: 24, bytes: 900000, label_chars: 60 }, areas: clone(st.areas), notes: [...st.notes], ...(st.imported ? { imported: clone(st.imported) } : {}) });
  const isAoi = (p) => p === `api/rec/${rid}/aoi`;
  const getJson = async (path) => {
    calls.push({ m: "GET", path });
    if (isAoi(path)) {
      if (st.hold) await st.hold;
      const f = st.failGet.shift();
      if (f) throw fail(f);
      return answer();
    }
    if (path.startsWith(`api/rec/${rid}/aoi/metrics`)) {
      const f = st.failMetrics.shift();
      if (f) throw fail(f);
      const answer = clone(st.metrics(path, st));                 // (worked out when the question arrives, like the server)
      if (st.metricsDelay) await sleep(st.metricsDelay);
      return answer;
    }
    if (path.startsWith(`api/rec/${rid}/aoi/imported`)) {
      const f = st.failImported.shift();
      if (f) throw fail(f);
      const answer = clone(st.importedAnswer(path, st));
      if (st.importedDelay) await sleep(st.importedDelay);
      return answer;
    }
    if (path.startsWith(`api/rec/${rid}/aoi/heatmap`)) {
      const f = st.failHeat.shift();
      if (f) throw fail(f);
      const answer = clone(st.heat(path, st));
      if (st.heatDelay) await sleep(st.heatDelay);
      return answer;
    }
    return real.getJson(path);
  };
  const putJson = async (path, body) => {
    calls.push({ m: "PUT", path, body: clone(body) });
    if (!isAoi(path)) return real.putJson(path, body);
    const f = st.failPut.shift();
    if (f) throw fail(f);
    if (body.revision !== st.revision) throw new api.ApiError("The areas were changed somewhere else.", 409, { revision: st.revision, code: "conflict" });
    if (st.putDelay) await sleep(st.putDelay);
    st.revision += 1;
    st.areas = clone(body.areas);
    calls.push({ m: "PUTDONE", path });
    return answer();
  };
  const getBin = async (path) => {
    calls.push({ m: "BIN", path });
    if (path.endsWith("export/aoi.csv")) { const f = st.failBin.shift(); if (f) throw fail(f); return st.csv(); }
    return real.getBin(path);
  };
  return { api: { ...real, getJson, putJson, getBin }, calls, st, rid, of: (m, re) => calls.filter((c) => c.m === m && re.test(c.path)) };
}
const csvBytes = (text) => new TextEncoder().encode(String.fromCharCode(0xfeff) + text).buffer;          // (the file starts with a byte order mark)

const DEFS = {};
for (const m of AOI.MEASURES) DEFS[m.key] = `Definition of ${m.key}.`;
/** A made-up answer of api/rec/<rid>/aoi/metrics for `areas` (the numbers are worked out by hand in the cases that read them: area k has present_s 12.5 + k). */
function metricsFor(areas, over = {}) {
  return {
    window: { t0_ms: 12000, t1_ms: 80000, duration_s: 68, start_local: "", end_local: "" }, scene_px: [640, 480], gaze: { samples: 13600, valid: 12880 }, fixations_in_window: 204,
    areas: areas.map((a, k) => ({
      id: a.id, label: a.label, source: "drawn", keyframes: a.keyframes.length, present_s: 12.5 + k, valid_samples_present: 2500 + k, hit_samples: 2000 + k, share_of_view_in_area: 0.8,
      gaze_share_fraction: 0.155, dwell_ms: 1234.4, fixations_while_present: 40, total_fixations: 33, total_fixation_duration_ms: 9876.5, average_fixation_duration_ms: 299.3,
      time_to_first_fixation_ms: 289.7, ttff_zero_ms: 12000, visits: 3, revisits: 2, ...over,
    })),
    notes: [AOI.CAVEAT, "A made-up note about this stretch.", AOI.BLINK], how: { hits: "HITS sentence.", dwell: "DWELL sentence.", fixations: "FIXATIONS sentence." }, definitions: DEFS,
  };
}
const HEAT_COUNTS = [[0, 0, 0, 0], [0, 8, 2, 0], [0, 0, 4, 0]];          // 4 columns x 3 rows; the busiest cell (8) is column 1, row 1
/** A made-up answer of api/rec/<rid>/aoi/heatmap. */
function heatFor(areas, path) {
  const id = decodeURIComponent((path.match(/[?&]aoi=([^&]*)/) || [])[1] || "");
  const a = areas.find((x) => x.id === id) || areas[0] || { id: "x", label: "x" };
  return { aoi: { id: a.id, label: a.label }, frame: "picture", width_px: 640, height_px: 480, bins: [4, 3], n: 14, samples_total: 100, max: 8, counts: HEAT_COUNTS, fixations: [], skipped: 0, note: "Based on 14 gaze samples." };
}

/** The block that the server adds to the answer for the areas when a folder of surface tables exists (stage 4): two surfaces, one with both tables, one with a gaze table only. */
const IMPORTED_BLOCK = {
  surfaces: [{ id: "surf1", label: "Surface 1", source: "imported", tables: ["gaze", "fixations"] }, { id: "surf2", label: "Shop window", source: "imported", tables: ["gaze"] }],
  notes: [],
};
const IMPORTED_DEFS = {};
for (const m of AOI.IMPORTED_MEASURES) IMPORTED_DEFS[m.key] = `Imported definition of ${m.key}.`;
const IMPORTED_STANDING = ["Samples taken during blinks, or while the glasses were off, are not counted.",
  "These numbers rest on the surface positions in your files, which GazeWake takes as given and does not check. They are kept apart from the areas you draw.",
  "GazeWake expects the column names that the eye tracker's software is assumed to write. It was built and tested on made-up files only and has not yet seen a real export, so the names it expects may differ from yours and the numbers may be wrong."];
/** A made-up answer of api/rec/<rid>/aoi/imported for the surfaces of `block` (surface k has stretches_in_view 3 + k, present_s 20.5 + k, hit_samples 1500 + k; the rest is the same). */
function importedFor(block, over = {}, notes = ["A made-up note about the files."]) {
  const surfaces = (block ? block.surfaces : []).map((sf, k) => ({
    id: sf.id, label: sf.label, source: "imported", tables: sf.tables, stretches_in_view: 3 + k, present_s: 20.5 + k, valid_samples_present: 4000 + k, hit_samples: 1500 + k, share_of_view_in_area: 0.375,
    gaze_share_fraction: 0.1163, dwell_ms: 7500.4, fixations_while_present: 60, total_fixations: 20, total_fixation_duration_ms: 6000.4, average_fixation_duration_ms: 300.025,
    time_to_first_fixation_ms: 120.4, ttff_zero_ms: 12000, visits: 4, revisits: 3,
    files: { gaze: { rows: 13000, unreadable_rows: 0, unmatched_rows: 0, duplicate_rows: 0, rows_not_counted: 100, used_rows: 12880, surface_not_found: 2000, off_surface: 9000, outside_range: 0, on_surface: 1880 } },
    ...over,
  }));
  return {
    version: 1, window: { t0_ms: 12000, t1_ms: 80000, duration_s: 68, start_local: "", end_local: "" }, gaze: { samples: 13600, valid: 12880 }, fixations_in_window: 204, surfaces,
    parameters: { tolerance_ms: 1, presence_gap_ms: 20, hit_range: [0, 1], coverage_note_below: 0.9 }, notes: [...notes, ...IMPORTED_STANDING],
    how: { hits: "IMPORTED HITS sentence.", dwell: "IMPORTED DWELL sentence.", fixations: "IMPORTED FIXATIONS sentence." }, definitions: IMPORTED_DEFS,
  };
}

// ---------------------------------------------------------------- areas made by hand

/** A rectangle area with `times` as keyframes (the same shape; the corners differ by area k). */
function rect(id, label, times, k = 0, extra = {}) {
  const x = 40 + 30 * k;
  return { id, label, keyframes: times.map((t, i) => ({ t_ms: t, gap_after: !!(extra.gaps && extra.gaps.includes(i)), points: [[x, 50], [x + 100, 50], [x + 100, 150], [x, 150]] })) };
}
const idOf = (k) => `a${String(k + 1).padStart(3, "0")}xyz`;
const manyAreas = (n, times = [10000, 40000], long = false) => Array.from({ length: n }, (_, k) => rect(idOf(k), long ? `Area ${k + 1} ${"x".repeat(52)}`.slice(0, 60) : `Area ${k + 1}`, times, k % 8));

// ---------------------------------------------------------------- the fake overlay (the contract of js/aoi.js)

/**
 * An overlay that keeps the contract with the pure edits of aoi_geometry.js: the same edits the real one makes, at a frame time chosen by the case (`env.frame`, ms).
 * `env.force` replaces parts of state(); `env.result[name]` replaces the answer of an action; every call is recorded in `env.log` as [name, ...args].
 */
function createFakeOverlay({ ctx, model }, env) {
  let drawing = false;
  let corners = [];
  let visible = null;
  let last = "";
  const listeners = new Set();
  const t = () => G.roundMs(env.frame);
  const note = (name, ...args) => env.log.push([name, ...args]);
  const state = () => {
    const sel = model.selected;
    const where = sel ? G.shapeAt(sel, t()) : null;
    return {
      mode: drawing ? "drawing" : (sel ? "editing" : "idle"), selectedId: model.selectedId, cornersDrawn: corners.length,
      hasKeyframeHere: !!sel && G.keyframeIndexAt(sel, t()) >= 0, present: !!where && where.present, canExtend: !!where && !where.present, canComeBack: !!where && where.where === "after",
      noVideo: env.noVideo, message: env.message, ...(env.force || {}),
    };
  };
  const emit = () => {
    const next = JSON.stringify(state());
    if (next === last) return;
    last = next;
    for (const f of [...listeners]) f(JSON.parse(next));
  };
  const answer = (name, edit, okMessage, ...args) => {
    note(name, ...args);
    if (env.result[name]) { const r = env.result[name]; emit(); return r; }
    const sel = model.selected;
    if (!sel) return { ok: false, message: "Choose an area first." };
    const r = edit ? model.edit(edit(sel), { label: okMessage }) : { ok: true };
    emit();
    return r.ok ? { ok: true, message: okMessage } : { ok: false, message: r.message };
  };
  model.subscribe(() => emit());
  env.poke = emit;
  const overlay = {
    setVisible(on) { visible = !!on; note("setVisible", !!on); emit(); },
    beginNewArea() {
      note("beginNewArea");
      if (env.result.beginNewArea) return env.result.beginNewArea;
      drawing = true;
      corners = [];
      if (!env.canvas) { env.canvas = document.createElement("canvas"); env.canvas.tabIndex = 0; env.canvas.className = "fake-aoi-layer"; document.body.appendChild(env.canvas); }
      env.canvas.focus();
      emit();
      return { ok: true, message: "Click the corners." };
    },
    finish() {
      note("finish");
      if (env.result.finish) return env.result.finish;
      const r = model.createArea({ points: corners, tMs: t() });
      if (r.ok) { drawing = false; corners = []; }
      emit();
      return r.ok ? { ok: true, message: "Area added.", id: r.id } : { ok: false, message: r.message };
    },
    cancel() { note("cancel"); drawing = false; corners = []; emit(); return { ok: true, message: "Drawing was cancelled." }; },
    resize() { note("resize"); },
    destroy() { note("destroy"); listeners.clear(); if (env.canvas) { env.canvas.remove(); env.canvas = null; } },
    state,
    onState(fn) { listeners.add(fn); last = JSON.stringify(state()); return () => listeners.delete(fn); },
    setStretch(s) { note("setStretch", s); env.stretch = s; },
    actions: {
      sameShapeForStretch(s) { return answer("sameShapeForStretch", (a) => (d) => G.sameShapeForStretch(d, a.id, s.t0_ms, s.t1_ms, t()), "Same shape.", s); },
      addKeyframeHere() { return answer("addKeyframeHere", (a) => (d) => G.addKeyframe(d, a.id, t()), "Keyframe added."); },
      leavesPicture() { return answer("leavesPicture", (a) => (d) => G.setGapAfter(d, a.id, t(), true), "Leaves the picture."); },
      comesBackHere() { return answer("comesBackHere", (a) => (d) => G.addKeyframe(d, a.id, t(), { afterGap: true }), "Comes back."); },
      removeKeyframe() { return answer("removeKeyframe", (a) => (d) => G.removeKeyframe(d, a.id, t()), "Keyframe removed."); },
      prevKeyframe() { return answer("prevKeyframe", null, "Previous."); },
      nextKeyframe() { return answer("nextKeyframe", null, "Next."); },
    },
    click(x, y) { corners.push([x, y]); emit(); },                 // a click on the picture while drawing (scene pixels)
    get visible() { return visible; },
  };
  if (env.withRemoveCorner !== false) overlay.removeLastCorner = () => { note("removeLastCorner"); corners.pop(); emit(); return { ok: true, message: "" }; };
  return overlay;
}

// ---------------------------------------------------------------- mounting the tab

const cleanups = [];
const later = (fn) => cleanups.push(fn);
async function runCleanups() {
  for (const fn of cleanups.splice(0).reverse()) { try { await fn(); } catch (e) { console.error("cleanup failed", e); } }
}

/** A box as wide as the drawer is at 1093 px (393 px), fixed to the right edge of the window. */
function makeBox({ width = 393, hidden = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "ao-testbox";
  Object.assign(wrap.style, { position: "fixed", right: "0", top: "0", width: `${width}px`, height: "100vh", overflow: "auto", zIndex: "800", background: "var(--bg)", borderLeft: "1px solid var(--border)" });
  const host = document.createElement("div");
  host.className = "an-panel";
  host.hidden = hidden;
  wrap.appendChild(host);
  document.body.appendChild(wrap);
  later(() => wrap.remove());
  return { wrap, host };
}

const QUICK = { debounceMs: 20, retryMs: 150, mergeMs: 1500 };

/**
 * Mounts the tab. opts: features (default ["metrics","aoi"]), memory (options of memoryApi) / real (use the page's own api), areas, box, hidden, scene (see makeCtx),
 * overlay: "fake" (default) | "real" | a function(ctx, model, env) | "none", options (passed to mount), env (properties of the fake's env).
 */
async function mountTab(opts = {}) {
  const base = await theApp();
  const mem = opts.real ? null : memoryApi(base, { areas: opts.areas, ...(opts.memory || {}) });
  if (mem) for (const [k, v] of Object.entries(opts.faults || {})) mem.st[k].push(...v);               // faults that are there from the very first request
  const ctx = makeCtx(base, { features: "features" in opts ? opts.features : ["metrics", "aoi"], api: mem ? mem.api : base.api, scene: opts.scene });
  const { wrap, host } = makeBox({ ...(opts.box || {}), hidden: !!opts.hidden });
  const env = { frame: 4000, noVideo: false, message: "", log: [], result: {}, force: null, ...(opts.env || {}) };
  const made = [];
  const overlay = opts.overlay ?? "fake";
  const options = { modelOptions: QUICK, refreshMs: 60, requestDelay: 5, ...(opts.options || {}) };
  if (options.createOverlay) { /* the case brings its own */ } else if (overlay === "fake") options.createOverlay = (a) => { const o = createFakeOverlay(a, env); made.push(a); env.overlay = o; return o; };
  else if (typeof overlay === "function") options.createOverlay = (a) => { made.push(a); return overlay(a.ctx, a.model, env); };
  else if (overlay === "none") options.createOverlay = () => { throw new Error("no overlay in this case"); };
  const handle = AOI.mount(host, ctx, options);
  const t = { base, mem, ctx, host, wrap, handle, env, made, root: host.querySelector(".ao-root"), options };
  t.q = (sel) => t.root.querySelector(sel);
  t.qa = (sel) => [...t.root.querySelectorAll(sel)];
  t.btn = (action) => t.root.querySelector(`[data-action="${action}"]`);
  t.destroy = () => { try { handle.destroy(); } catch (e) { console.error(e); } wrap.remove(); };
  later(() => { try { handle.destroy(); } catch (e) { /* already destroyed */ } });
  return t;
}

/** Waits until the areas are loaded, the overlay is made and (when there are areas) the numbers are on the screen. */
async function settle(t, { numbers = true, ms = 8000 } = {}) {
  await until(() => t.handle.model && t.handle.model.loaded, ms, "the areas did not load");
  if (t.options.createOverlay) await until(() => t.handle.overlay, ms, "the overlay was not made");
  if (numbers && t.handle.model.areas.length) await until(() => t.q(".ao-result table") && t.q(".mt-result").getAttribute("aria-busy") === "false", ms, "no numbers on the screen");
  await sleep(10);
}
const model = (t) => t.handle.model;
const quiet = async (t, ms = 250) => { await until(() => !model(t).dirty && model(t).status.state !== "saving", 4000, "the areas were not saved"); await sleep(ms); };

/** The elements inside `box` that reach beyond its right edge (outside the boxes that scroll by themselves), for the message of a failed check. */
function wideOnes(box) {
  const edge = box.getBoundingClientRect().right;
  const out = [];
  for (const e of box.querySelectorAll("*")) {
    if (e.parentElement && e.parentElement.closest(".mt-scroll, .ao-list, .sg-list")) continue;                // (what scrolls inside its own box may be as wide as it likes; the box itself may not)
    const r = e.getBoundingClientRect();
    if (r.width && r.right > edge + 1) out.push(`${e.tagName.toLowerCase()}.${String(e.className).split(" ")[0]} ${Math.round(r.width)}px`);
  }
  const all = [...box.querySelectorAll("*")].filter((e) => !(e.parentElement && e.parentElement.closest(".mt-scroll, .ao-list, .sg-list"))).map((e) => [e.getBoundingClientRect().right, `${e.tagName.toLowerCase()}.${String(e.className).split(" ")[0]}`]).sort((a, b) => b[0] - a[0]).slice(0, 3);
  return `${out.slice(0, 4).join(", ")} | furthest right: ${all.map(([x, n]) => `${n} ${Math.round(x)}`).join(", ")} | edge ${Math.round(edge)}`;
}

/** The state of a button: "hidden" (it or something around it is hidden), "off" (disabled) or "on". */
function stateOf(b) {
  if (!b) return "missing";
  if (b.closest("[hidden]")) return "hidden";
  return b.disabled ? "off" : "on";
}
function expectButtons(t, spec, what) {
  const got = {};
  for (const name of Object.keys(spec)) got[name] = stateOf(t.btn(name));
  eq(got, spec, what);
}

/** The text of a column/row of the numbers table: text of the cells (td) of the row whose header carries data-field. */
const cellsOf = (t, field) => [...t.q(`.ao-table th[data-field="${field}"]`).parentElement.querySelectorAll("td")].map((td) => td.textContent);

// ================================================================ the cases

// ---------------------------------------------------------------- the gate

add("gate: a session whose features lack 'aoi' shows one plain sentence and makes no request at all", async () => {
  const base = await theApp();
  const mem = memoryApi(base);
  const seen = [];
  const realFetch = window.fetch;
  window.fetch = (...a) => { seen.push(String(a[0])); return realFetch(...a); };
  later(() => { window.fetch = realFetch; });
  const ctx = makeCtx(base, { features: ["metrics", "alignment"], api: mem.api });
  const { host } = makeBox();
  let made = 0;
  const links = document.querySelectorAll("link").length;
  const mine = () => performance.getEntriesByType("resource").filter((e) => /aoi|metrics\.css|annotations|\/metrics|gazemap/.test(e.name)).length;
  const loaded = mine();
  const h = AOI.mount(host, ctx, { createOverlay: () => { made += 1; } });
  await sleep(500);                                           // longer than the model's load, the picker's question for the annotations and every debounce
  eq(document.querySelectorAll("link").length, links, "style sheets linked by a tab that has nothing to show");
  eq(mine(), loaded, "files or answers the page loaded for a tab that has nothing to show (resource timing)");
  check(host.textContent.includes(AOI.TEXT.unavailable), `the plain sentence is missing: ${host.textContent.slice(0, 100)}`);
  eq(mem.calls.length, 0, "requests made through ctx.api");
  eq(seen.filter((u) => /aoi|annotations|metrics|gazemap/.test(u)), [], "raw fetch calls");
  eq(made, 0, "overlays made");
  check(!host.querySelector("button, input, select, .sg-picker, canvas"), "the tab built its controls although the feature is missing");
  h.resize(); h.onShow(); h.onHide();
  h.destroy();
  eq(mem.calls.length, 0, "requests after resize/show/hide/destroy");
  checkWording(host, "gate");
});

add("gate: with 'aoi' in the list the tab asks for the areas and the annotations, and builds its parts", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  check(!t.q(".ao-unavailable"), "the 'not available' sentence is shown");
  check(t.mem.of("GET", /\/aoi$/).length === 1, "the areas were not asked for exactly once");
  check(t.mem.of("GET", /\/annotations$/).length >= 1, "the stretch list did not ask for the annotations");
  check(t.q(".sg-picker") && t.btn("new-area"), "picker or buttons missing");
  eq(t.made.length, 1, "overlays made");
  check(t.made[0].ctx === t.ctx && t.made[0].model === model(t), "the overlay did not get { ctx, model } of this tab");
  check(model(t).loaded, "the model was not loaded when the overlay was made");
});

add("gate: a session without a features list, or with a list that is not a list, is treated as 'no area tool' (stricter than the drawer)", async () => {
  for (const features of [undefined, "aoi", null, {}, []]) {
    const t = await mountTab({ features });
    await sleep(150);
    check(t.host.textContent.includes(AOI.TEXT.unavailable), `features ${JSON.stringify(features)}: no plain sentence`);
    eq(t.mem.calls.length, 0, `requests with features ${JSON.stringify(features)}`);
    t.destroy();
  }
  const t = await mountTab({ features: ["aoi"] });
  await settle(t, { numbers: false });
  check(!t.q(".ao-unavailable"), "a list that holds only 'aoi' must be enough");
});

add("gate: AOI.aoiAvailable and the contract check can fail", async () => {
  check(AOI.aoiAvailable({ features: ["aoi"] }) && !AOI.aoiAvailable({ features: ["aoii"] }) && !AOI.aoiAvailable({}) && !AOI.aoiAvailable(null), "aoiAvailable");
  eq(AOI.missingOverlayMembers({}).length, AOI.OVERLAY_MEMBERS.length + AOI.OVERLAY_ACTIONS.length, "an empty object lacks every member");
  const full = createFakeOverlay({ ctx: {}, model: { subscribe() {}, selected: null } }, { log: [], result: {}, noVideo: false, message: "", frame: 0 });
  eq(AOI.missingOverlayMembers(full), [], "the fake overlay keeps the contract");
  const broken = { ...full, actions: { ...full.actions, leavesPicture: undefined } };
  eq(AOI.missingOverlayMembers(broken), ["actions.leavesPicture"], "a missing action is named");
});

// ---------------------------------------------------------------- loading, the overlay

add("load: the areas are listed with their color, number of keyframes and the time they are in view; nothing is chosen yet", async () => {
  const areas = [rect(idOf(0), "Shop window", [12000, 30000]), rect(idOf(1), "Door", [20000], 1)];
  const t = await mountTab({ areas });
  await settle(t);
  const items = t.qa(".ao-item");
  eq(items.map((i) => i.querySelector(".ao-item-name").textContent), ["Shop window", "Door"], "names");
  const local = (ms) => t.ctx.fmt.local(ms);                    // (the page's own clock formatter: it is not the code under test)
  eq(items[0].querySelector(".ao-item-detail").textContent, `2 keyframes, in view from ${local(12000)} to ${local(30000)} (18 s)`, "detail of the first area");   // 30 s - 12 s = 18 s
  eq(items[1].querySelector(".ao-item-detail").textContent, "1 keyframe, defined at one moment only", "detail of the second area");
  eq(items.map((i) => i.getAttribute("aria-selected")), ["false", "false"], "nothing is chosen");
  check(t.q(".ao-selected").hidden, "the panel of the chosen area is shown although no area is chosen");
  const colors = items.map((i) => i.querySelector(".ao-swatch").dataset.color);
  eq(colors, [model(t).colorOf(idOf(0)), model(t).colorOf(idOf(1))], "swatch colors");
  check(colors[0] !== colors[1], "two areas got the same color");
  check(items[0].querySelector(".ao-swatch").style.getPropertyValue("--sw-light") === G.colorInfo(colors[0]).light, "the swatch does not carry the palette's color");
  checkWording(t.root, "load");
});

add("load: a failure is a plain sentence with 'Try again'; the overlay is made only once the areas are loaded", async () => {
  // the first GET of the areas fails with a 500
  const w = await (async () => {
    const base = await theApp();
    const mem = memoryApi(base, { areas: manyAreas(2) });
    mem.st.failGet.push({ status: 500, message: "GazeWake had a problem reading your areas. Check that the recording file is still where it was." });
    const ctx = makeCtx(base, { features: ["aoi"], api: mem.api });
    const { host } = makeBox();
    const env = { frame: 4000, noVideo: false, message: "", log: [], result: {} };
    let made = 0;
    const h = AOI.mount(host, ctx, { modelOptions: QUICK, refreshMs: 60, requestDelay: 5, createOverlay: (a) => { made += 1; return createFakeOverlay(a, env); } });
    later(() => h.destroy());
    return { mem, host, h, env, made: () => made };
  })();
  await until(() => w.host.querySelector(".ao-loadbox") && !w.host.querySelector(".ao-loadbox").hidden && /could not be loaded/.test(w.host.querySelector(".ao-loadtext").textContent), 5000, "no load failure sentence");
  const text = w.host.querySelector(".ao-loadtext").textContent;
  check(/GazeWake had a problem reading your areas/.test(text), `the server's sentence is missing: ${text}`);
  check(!/undefined|TypeError|\[object/.test(text), `not a plain sentence: ${text}`);
  eq(w.made(), 0, "overlays made before the areas were loaded");
  const again = w.host.querySelector('[data-action="load-again"]');
  check(!again.hidden, "no 'Try again' button");
  again.click();
  await until(() => w.made() === 1, 5000, "the overlay was not made after the second try");
  check(w.host.querySelector(".ao-loadbox").hidden, "the load box is still shown");
  eq(w.host.querySelectorAll(".ao-item").length, 2, "areas after the second try");
});

add("overlay: it is shown with the tab and hidden with it; destroying the tab destroys it", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  const visibleCalls = () => t.env.log.filter((l) => l[0] === "setVisible").map((l) => l[1]);
  eq(visibleCalls().slice(-1), [true], "after mount in a shown tab");
  t.handle.onHide();
  eq(visibleCalls().slice(-1), [false], "after onHide");
  t.handle.onShow();
  eq(visibleCalls().slice(-1), [true], "after onShow");
  t.handle.resize();
  check(t.env.log.some((l) => l[0] === "resize"), "resize() did not reach the overlay");
  const u = await mountTab({ areas: manyAreas(1), hidden: true });
  await settle(u, { numbers: false });
  eq(u.env.log.filter((l) => l[0] === "setVisible").map((l) => l[1]).slice(-1), [false], "a tab mounted hidden must not show outlines");
  u.destroy();
  check(u.env.log.some((l) => l[0] === "destroy"), "destroy() did not destroy the overlay");
  eq(u.env.log.filter((l) => l[0] === "setVisible").map((l) => l[1]).slice(-1), [false], "the last word to the overlay is 'not visible'");
});

add("overlay: a missing or broken drawing tool leaves a plain sentence and the numbers working", async () => {
  for (const [name, factory] of [["throws", () => { throw new Error("boom"); }], ["rejects", async () => { throw new Error("boom"); }], ["lacks members", () => ({ setVisible() {} })]]) {
    const t = await mountTab({ areas: manyAreas(2), options: { createOverlay: factory } });
    await until(() => t.qa(".ao-novideo").some((n) => !n.hidden), 5000, `${name}: no sentence about the drawing tools`);
    await until(() => t.q(".ao-result table"), 5000, `${name}: no numbers`);
    const sentence = t.qa(".ao-novideo").filter((n) => !n.hidden).map((n) => n.textContent).join(" ");
    check(sentence.includes("could not start"), `${name}: ${sentence}`);
    eq(stateOf(t.btn("new-area")), "off", `${name}: New area`);
    check(t.q(".ao-table"), `${name}: the numbers are gone with the drawing tools`);
    check(model(t).areas.length === 2 && t.qa(".ao-item").length === 2, `${name}: the list of areas`);
    t.destroy();
  }
});

// ---------------------------------------------------------------- the buttons follow the overlay's state

const BASE = { mode: "idle", selectedId: null, cornersDrawn: 0, hasKeyframeHere: false, present: false, canExtend: false, canComeBack: false, noVideo: false, message: "" };
const ALL_OFF = { "new-area": "off", finish: "hidden", cancel: "hidden", "remove-corner": "hidden", "prev-keyframe": "off", "next-keyframe": "off", "add-keyframe": "off", "same-shape": "off", leaves: "off", "comes-back": "off",
  "remove-keyframe": "off", "delete-area": "on" };

add("buttons: each one is on or off exactly as the overlay's state says (idle, editing in view, out of view, drawing, no video)", async () => {
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  const set = (force, select) => { t.env.force = force; if (select !== undefined) model(t).select(select); t.env.poke(); };
  // nothing chosen: only "New area" works; the buttons of a chosen area are not even shown
  set({ ...BASE }, null);
  expectButtons(t, { "new-area": "on", finish: "hidden", cancel: "hidden", "remove-corner": "hidden", "prev-keyframe": "hidden", "add-keyframe": "hidden", "same-shape": "hidden", "delete-area": "hidden" }, "idle, nothing chosen");
  const id = idOf(0);
  // a chosen area, this frame is a keyframe
  set({ ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: true, present: true }, id);
  expectButtons(t, { "new-area": "on", "prev-keyframe": "on", "next-keyframe": "on", "add-keyframe": "off", "same-shape": "on", leaves: "on", "comes-back": "off", "remove-keyframe": "on", "delete-area": "on" }, "chosen, on a keyframe");
  // in view between two keyframes, no keyframe here
  set({ ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: false, present: true });
  expectButtons(t, { "add-keyframe": "on", leaves: "on", "remove-keyframe": "off", "comes-back": "off" }, "chosen, in view, no keyframe");
  // out of view before the first keyframe: it can be brought in, but not made to leave
  set({ ...BASE, mode: "editing", selectedId: id, present: false, canExtend: true });
  expectButtons(t, { "add-keyframe": "on", leaves: "off", "remove-keyframe": "off", "comes-back": "off" }, "chosen, out of view");
  // out of view after the last keyframe: it may come back
  set({ ...BASE, mode: "editing", selectedId: id, present: false, canExtend: true, canComeBack: true });
  expectButtons(t, { "add-keyframe": "on", leaves: "off", "comes-back": "on" }, "chosen, after the last keyframe");
  // drawing: 0, 2 and 3 corners
  set({ ...BASE, mode: "drawing", selectedId: id, cornersDrawn: 0 });
  expectButtons(t, { "new-area": "off", finish: "off", cancel: "on", "remove-corner": "off", "add-keyframe": "off", "delete-area": "off" }, "drawing, no corner");
  set({ ...BASE, mode: "drawing", selectedId: id, cornersDrawn: 2 });
  expectButtons(t, { finish: "off", cancel: "on", "remove-corner": "on" }, "drawing, two corners");
  check(/at least 3 corners/.test(t.btn("finish").title), `Finish says why it is off: ${t.btn("finish").title}`);
  set({ ...BASE, mode: "drawing", selectedId: id, cornersDrawn: 3 });
  expectButtons(t, { finish: "on", cancel: "on", "remove-corner": "on" }, "drawing, three corners");
  // no video: nothing that needs the picture works, the sentence says so; deleting an area does not need it
  set({ ...BASE, mode: "editing", selectedId: id, noVideo: true });
  expectButtons(t, { "new-area": "off", "prev-keyframe": "off", "add-keyframe": "off", "same-shape": "off", leaves: "off", "remove-keyframe": "off", "delete-area": "on" }, "no video");
  const note = t.qa(".ao-novideo").find((n) => !n.hidden);
  check(note && note.textContent === AOI.TEXT.noVideo, "no 'No video is shown' sentence");
  check(t.btn("new-area").title === "No video is shown.", `New area says why it is off: ${t.btn("new-area").title}`);
  set(null);
  check(t.qa(".ao-novideo").every((n) => n.hidden), "the 'No video' sentence stays after the video is back");
  // the overlay without removeLastCorner / comesBackHere: those buttons are not offered
  const u = await mountTab({ areas: manyAreas(1), env: { withRemoveCorner: false }, overlay: (ctx, m, env) => { const o = createFakeOverlay({ ctx, model: m }, env); delete o.actions.comesBackHere; return o; } });
  await settle(u);
  u.env.force = { ...BASE, mode: "drawing", cornersDrawn: 2 }; u.env.poke();
  eq(stateOf(u.btn("remove-corner")), "hidden", "Remove last corner without overlay support");
  model(u).select(idOf(0)); u.env.force = { ...BASE, mode: "editing", selectedId: idOf(0), present: false, canComeBack: true }; u.env.poke();
  eq(stateOf(u.btn("comes-back")), "hidden", "Area comes back here without overlay support");
});

add("buttons: Add keyframe here follows a keyframe exactly at this frame, Remove this keyframe the keyframe that belongs to the frame (the two differ for the end of a stretch)", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  const id = idOf(0);
  const set = (force) => { t.env.force = force; t.env.poke(); };
  model(t).select(id);
  // the start of a stretch lies between frames: the frame before it has no keyframe of its own (the area is not in view there yet), but the keyframe belongs to it
  set({ ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: false, canRemoveKeyframe: true, present: false, canExtend: true });
  expectButtons(t, { "add-keyframe": "on", "remove-keyframe": "on" }, "next to a stretch end, not in view");
  check(/not in view at this frame/.test(t.q(".ao-keyhint").textContent), `the sentence follows the frame, not the neighbouring keyframe: ${t.q(".ao-keyhint").textContent}`);
  set({ ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: true, canRemoveKeyframe: true, present: true });
  expectButtons(t, { "add-keyframe": "off", "remove-keyframe": "on" }, "exactly on a keyframe");
  check(t.btn("add-keyframe").title === "This frame is a keyframe already.", t.btn("add-keyframe").title);
  set({ ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: false, canRemoveKeyframe: false, present: true });
  expectButtons(t, { "add-keyframe": "on", "remove-keyframe": "off" }, "in view, no keyframe near");
});

add("buttons: a click does exactly one call of the overlay, with the right method", async () => {
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  const id = idOf(0);
  model(t).select(id);
  t.env.force = { ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: false, present: true, canExtend: false }; t.env.poke();
  const calls = () => t.env.log.filter((l) => !["setVisible", "resize", "setStretch"].includes(l[0])).map((l) => l[0]);
  const expected = [["prev-keyframe", "prevKeyframe"], ["next-keyframe", "nextKeyframe"], ["add-keyframe", "addKeyframeHere"], ["leaves", "leavesPicture"]];
  for (const [action, method] of expected) {
    t.env.log.length = 0;
    t.btn(action).click();
    eq(calls(), [method], `click on ${action}`);
  }
  t.env.force = { ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: true, present: true }; t.env.poke();
  t.env.log.length = 0; t.btn("remove-keyframe").click(); eq(calls(), ["removeKeyframe"], "click on remove-keyframe");
  t.env.force = { ...BASE, mode: "editing", selectedId: id, present: false, canComeBack: true }; t.env.poke();
  t.env.log.length = 0; t.btn("comes-back").click(); eq(calls(), ["comesBackHere"], "click on comes-back");
  t.env.force = { ...BASE, mode: "idle" }; t.env.poke();
  model(t).select(null);
  t.env.log.length = 0; t.btn("new-area").click(); eq(calls(), ["beginNewArea"], "click on New area");
  t.env.force = { ...BASE, mode: "drawing", cornersDrawn: 3 }; t.env.poke();
  t.env.log.length = 0; t.btn("remove-corner").click(); eq(calls(), ["removeLastCorner"], "click on remove-corner");
  t.env.log.length = 0; t.btn("finish").click(); eq(calls(), ["finish"], "click on Finish");
  t.env.log.length = 0; t.btn("cancel").click(); eq(calls(), ["cancel"], "click on Cancel");
});

add("buttons: 'Same shape for the whole stretch' gets the stretch that is chosen in the list (the walk, then the whole recording) and the overlay is told of every change", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  const id = idOf(0);
  model(t).select(id);
  t.env.force = { ...BASE, mode: "editing", selectedId: id, hasKeyframeHere: true, present: true }; t.env.poke();
  t.btn("same-shape").click();
  const call = () => t.env.log.filter((l) => l[0] === "sameShapeForStretch").slice(-1)[0][1];
  eq(call(), { t0_ms: 12000, t1_ms: 80000, label: "The walk" }, "the walk of the mock session (12 s to 80 s)");
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => t.env.stretch && t.env.stretch.t0_ms === 0, 2000, "setStretch was not called for the new choice");
  const duration = t.ctx.session.duration_ms;                  // (the viewer's own number: the mock is 90 s long, minus the last frame)
  eq(t.env.stretch, { t0_ms: 0, t1_ms: duration }, "setStretch after choosing the whole recording");
  t.btn("same-shape").click();
  eq(call(), { t0_ms: 0, t1_ms: duration, label: "Whole recording" }, "the whole recording");
  const kfs = model(t).selected.keyframes.map((k) => k.t_ms);
  eq(kfs, [0, G.roundMs(duration)], "the fake overlay applied the stretch it was given (times are kept to 0.001 ms)");
  // a stretch that lies outside the recording cannot be applied
  t.ctx.bus.dispatchEvent(new CustomEvent("annotations:changed", { detail: { items: [{ id: "far", lane: "Annotation", label: "after the end", t0_ms: 500000, t1_ms: 520000, note: "", created: "2026-05-28T20:30:00Z" }] } }));
  await until(() => t.q('.sg-option[data-id="annotation:far"]'), 2000, "the annotation is not listed");
  t.q('.sg-option[data-id="annotation:far"]').click();
  await until(() => t.btn("same-shape").disabled, 2000, "the button stays on for a stretch outside the recording");
  eq(t.btn("same-shape").title, AOI.TEXT.noStretch, "the reason");
});

add("buttons: what the overlay answers is shown in a live line, once (a refusal as a warning), and goes when the overlay moves on", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  const id = idOf(0);
  model(t).select(id);
  t.env.force = { ...BASE, mode: "editing", selectedId: id, present: true }; t.env.poke();
  const fb = t.q('.ao-feedback[data-place="edit"]');                  // an area is chosen: the answer appears inside its panel
  eq(fb.getAttribute("role"), "status", "role of the answer line");
  check(fb.hidden, "an answer line without an answer");
  t.env.result.addKeyframeHere = { ok: false, message: "Nope. That frame is already a keyframe." };
  t.btn("add-keyframe").click();
  check(!fb.hidden && fb.textContent === "Nope. That frame is already a keyframe." && fb.classList.contains("is-warn"), `refusal: ${fb.textContent}`);
  delete t.env.result.addKeyframeHere;
  t.btn("add-keyframe").click();
  check(fb.textContent === "Keyframe added." && !fb.classList.contains("is-warn"), `success: ${fb.textContent}`);
  // the overlay's own state sentence and the answer are the same sentence: it is shown once
  t.env.force = { ...t.env.force, message: "Keyframe added." };
  t.env.poke();
  check(t.q('.ao-hint[data-place="edit"]').hidden, "the same sentence is shown twice");
  t.env.force = { ...t.env.force, message: "Something else is going on." };
  t.env.poke();
  check(fb.hidden, "the old answer stays although the overlay says something else");
  check(!t.q('.ao-hint[data-place="edit"]').hidden && t.q('.ao-hint[data-place="edit"]').textContent === "Something else is going on.", "the overlay's sentence is not shown above the buttons");
  // the same under the drawing buttons (no area is chosen there)
  const u = await mountTab({ areas: manyAreas(1) });
  await settle(u);
  u.env.force = { ...BASE, message: "Click the corners." }; u.env.poke();
  const drawHint = u.q('.ao-hint[data-place="draw"]');
  check(!drawHint.hidden && drawHint.textContent === "Click the corners.", `the sentence under the drawing buttons: ${drawHint.textContent}`);
  u.btn("new-area").click();                                          // the overlay answers with the very sentence it shows as its state
  eq(u.q('.ao-feedback[data-place="draw"]').textContent, "Click the corners.", "the answer under the drawing buttons");
  check(drawHint.hidden, "the same sentence is shown twice under the drawing buttons");
});

add("keys: Escape in the panel while an area is being drawn cancels the drawing and does not reach the drawer; otherwise the tab leaves Escape alone", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  let reached = 0;
  const spy = () => { reached += 1; };
  document.addEventListener("keydown", spy);
  later(() => document.removeEventListener("keydown", spy));
  t.btn("new-area").click();
  t.env.log.length = 0;
  t.env.poke();
  check(t.env.overlay.state().mode === "drawing", "the fake is not drawing");
  t.btn("cancel").focus();
  const ev = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
  t.btn("cancel").dispatchEvent(ev);
  check(ev.defaultPrevented, "Escape was not taken while drawing");
  eq(t.env.log.filter((l) => l[0] === "cancel").length, 1, "cancel() calls");
  eq(reached, 0, "the document saw the Escape that cancelled a drawing (the drawer would have closed)");
  const ev2 = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
  t.btn("new-area").dispatchEvent(ev2);
  check(!ev2.defaultPrevented && reached === 1, "Escape is taken although nothing is being drawn");
  eq(t.env.log.filter((l) => l[0] === "cancel").length, 1, "cancel() calls after the second Escape");
});

add("keys: the list of areas takes the arrow keys, Home, End, Space and Enter (the player and the annotation editor never see them) and has one tab stop", async () => {
  const t = await mountTab({ areas: manyAreas(3) });
  await settle(t);
  const list = t.q(".ao-list");
  const clock = t.base.clock;
  const before = [clock.t, clock.rate, clock.playing];
  let reached = 0;
  const spy = (e) => { if (!e.defaultPrevented) reached += 1; };
  document.addEventListener("keydown", spy);
  later(() => document.removeEventListener("keydown", spy));
  const press = (key) => { const ev = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }); list.dispatchEvent(ev); return ev; };
  const chosen = () => model(t).selectedId;
  const steps = [["ArrowDown", idOf(0)], ["ArrowDown", idOf(1)], ["ArrowDown", idOf(2)], ["ArrowDown", idOf(2)], ["ArrowUp", idOf(1)], ["Home", idOf(0)], ["End", idOf(2)]];
  for (const [key, want] of steps) {
    const ev = press(key);
    check(ev.defaultPrevented, `${key} was not taken`);
    eq(chosen(), want, `chosen after ${key}`);
  }
  eq(list.getAttribute("aria-activedescendant"), t.q(`.ao-item[data-id="${idOf(2)}"]`).id, "aria-activedescendant");
  for (const key of [" ", "Enter"]) check(press(key).defaultPrevented, `${key} was not taken`);
  eq(reached, 0, "key presses that reached the document without being taken");
  eq([clock.t, clock.rate, clock.playing], before, "the playback changed (t, rate, playing)");
  eq(list.tabIndex, 0, "tab stop of the list");
  eq(t.qa(".ao-item").filter((i) => i.tabIndex >= 0 && i.hasAttribute("tabindex")).length, 0, "the entries of the list must not be tab stops of their own");
  // a click chooses too
  t.q(`.ao-item[data-id="${idOf(0)}"]`).click();
  eq(chosen(), idOf(0), "chosen after a click");
  check(t.q(`.ao-item[data-id="${idOf(0)}"]`).getAttribute("aria-selected") === "true", "aria-selected");
});

// ---------------------------------------------------------------- editing: name, color, delete, undo, keyframes

add("edit: renaming an area cleans the name, saves it, shows it in the list and can be undone", async () => {
  const t = await mountTab({ areas: [rect(idOf(0), "Door", [10000, 40000])] });
  await settle(t);
  model(t).select(idOf(0));
  const input = t.q(".ao-input");
  check(!t.q(".ao-selected").hidden && input.value === "Door", "the name box does not show the name");
  eq(input.maxLength, 60, "the name box accepts at most 60 characters");
  const type = (text) => { input.value = text; input.dispatchEvent(new Event("change", { bubbles: true })); };
  type("  Shop window  ");
  eq(model(t).selected.label, "Shop window", "the name is kept without the spaces around it");
  eq(t.q(".ao-item-name").textContent, "Shop window", "the list");
  eq(input.value, "Shop window", "the box shows what is kept");
  await quiet(t);
  eq(t.mem.st.areas[0].label, "Shop window", "the name on the server");
  eq(t.btn("undo").textContent, "Undo: Rename an area", "the undo button says what it takes back");
  type("   ");
  eq(t.q(".ao-item-name").textContent, "(no label)", "an empty name reads '(no label)'");
  type("y".repeat(80));
  eq(model(t).selected.label.length, 60, "a name is cut at 60 characters");
  t.btn("undo").click(); t.btn("undo").click(); t.btn("undo").click();
  eq(t.q(".ao-item-name").textContent, "Door", "three undos bring back the first name");
  await quiet(t);
  eq(t.mem.st.areas[0].label, "Door", "and the server has it again");
});

add("edit: the color of an area is a view setting: it shows in the list and the panel, is remembered (ids and color names only, bounded) and never sent to the server", async () => {
  api.prefs.remove("aoi.colors");
  later(() => api.prefs.remove("aoi.colors"));
  api.prefs.set("aoi.colors", { [idOf(0)]: "green" });
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  eq(model(t).colorOf(idOf(0)), "green", "the remembered color");
  model(t).select(idOf(1));
  const pick = t.q(".ao-selected .ao-select");
  check(pick, "no color box");
  pick.value = "red";
  pick.dispatchEvent(new Event("change", { bubbles: true }));
  const swatch = t.q(`.ao-item[data-id="${idOf(1)}"] .ao-swatch`);
  eq([swatch.dataset.color, swatch.style.getPropertyValue("--sw-light"), swatch.style.getPropertyValue("--sw-dark")], ["red", "#dc2626", "#f87171"], "the swatch of the list (the palette's red)");   // PALETTE: red = #dc2626 / #f87171
  eq(t.q(".ao-selected .ao-swatch").dataset.color, "red", "the swatch of the panel");
  eq(api.prefs.get("aoi.colors")[idOf(1)], "red", "remembered by the browser");
  await sleep(250);
  eq(t.mem.of("PUT", /aoi$/).length, 0, "a color change must not be saved to the server");
  // the numbers table follows the color
  const head = t.q(`.ao-areahead[data-id="${idOf(1)}"] .ao-swatch`);
  eq(head.dataset.color, "red", "the swatch in the table");
  // the memory is bounded
  const junk = {};
  for (let i = 0; i < 250; i++) junk[`j${String(i).padStart(4, "0")}zz`] = "blue";
  api.prefs.set("aoi.colors", junk);
  pick.value = "violet";
  pick.dispatchEvent(new Event("change", { bubbles: true }));
  const kept = api.prefs.get("aoi.colors");
  check(Object.keys(kept).length <= 200 && kept[idOf(1)] === "violet", `the remembered colors are not bounded: ${Object.keys(kept).length} entries`);
});

add("edit: deleting an area removes it from the list and the server, says so, and Undo brings it back as it was", async () => {
  const areas = manyAreas(3);
  const t = await mountTab({ areas });
  await settle(t);
  model(t).select(idOf(1));
  const color = model(t).colorOf(idOf(1));
  t.btn("delete-area").click();
  eq(t.qa(".ao-item").map((i) => i.dataset.id), [idOf(0), idOf(2)], "the list after the delete");
  const fb = t.q('.ao-feedback[data-place="draw"]');                  // nothing is chosen any more: the answer appears under the drawing buttons, above the list
  eq(fb.textContent, 'Deleted the area "Area 2". Press Undo to bring it back.', "the sentence");
  check(t.q(".ao-selected").hidden, "the panel of the deleted area is still shown");
  eq(t.btn("undo").textContent, 'Undo: Delete "Area 2"', "the undo button");
  await quiet(t);
  eq(t.mem.st.areas.map((a) => a.id), [idOf(0), idOf(2)], "the server after the delete");
  t.btn("undo").click();
  eq(t.qa(".ao-item").map((i) => i.dataset.id), [idOf(0), idOf(1), idOf(2)], "the list after Undo");
  eq(model(t).colorOf(idOf(1)), color, "the color came back");
  await quiet(t);
  check(G.sameAreas(t.mem.st.areas, areas), "the server does not hold the areas as they were");
  check(!t.btn("redo").disabled && /^Redo: /.test(t.btn("redo").textContent), `Redo: ${t.btn("redo").textContent}`);
  t.btn("redo").click();
  eq(t.qa(".ao-item").map((i) => i.dataset.id), [idOf(0), idOf(2)], "the list after Redo: the area is gone again");
  eq(t.q('.ao-feedback[data-place="draw"]').textContent, 'Done again: Delete "Area 2".', "the sentence after Redo");
  check(t.btn("redo").disabled && /^Undo: /.test(t.btn("undo").textContent), "Redo is used up and Undo is back");
  check(/Ctrl\+Z/.test(t.btn("undo").title) && /annotations/.test(t.btn("undo").title), `Undo does not say that the keys Ctrl+Z / Ctrl+Y belong to the annotations: ${t.btn("undo").title}`);
  await quiet(t);
  eq(t.mem.st.areas.map((a) => a.id), [idOf(0), idOf(2)], "the server after Redo");
});

add("edit: extend past the last keyframe and re-enter after a gap work with the buttons (two runs of presence come out)", async () => {
  const t = await mountTab({ areas: [], env: { frame: 2000 } });
  await settle(t);
  t.btn("new-area").click();
  const o = t.env.overlay;
  for (const [x, y] of [[100, 100], [300, 100], [300, 250], [100, 250]]) o.click(x, y);
  eq(stateOf(t.btn("finish")), "on", "Finish after four corners");
  t.btn("finish").click();
  const area = () => model(t).selected;
  eq(model(t).areas.length, 1, "areas after Finish");
  eq(G.presenceRuns(area()), [[2000, 2000]], "a new area exists at its first frame only");
  eq(t.q(".ao-item-detail").textContent, "1 keyframe, defined at one moment only", "and the list says so");
  // extend: later frames, one keyframe each
  for (const ms of [6000, 10000, 14000]) {
    t.env.frame = ms; t.env.poke();
    eq(stateOf(t.btn("add-keyframe")), "on", `Add keyframe at ${ms}`);
    eq(stateOf(t.btn("leaves")), "off", `Leaves at ${ms} (the area is not in view there yet)`);
    t.btn("add-keyframe").click();
  }
  eq(area().keyframes.map((k) => k.t_ms), [2000, 6000, 10000, 14000], "keyframes after extending");
  eq(G.presenceRuns(area()), [[2000, 14000]], "the area stays in view all the way");
  // leave the picture after 6000: it is out of view until the keyframe at 10000
  t.env.frame = 6000; t.env.poke();
  eq(stateOf(t.btn("leaves")), "on", "Leaves at the keyframe at 6000");
  t.btn("leaves").click();
  eq(G.presenceRuns(area()), [[2000, 6000], [10000, 14000]], "presence after 'leaves the picture'");
  check(G.presentAt(area(), 4000) && !G.presentAt(area(), 8000) && G.presentAt(area(), 12000), "in view at 4 s, out of view at 8 s, in view again at 12 s");
  eq(t.q(".ao-item-detail").textContent.includes("2 spans"), true, `the list tells two spans: ${t.q(".ao-item-detail").textContent}`);
  // "comes back here" after the last keyframe of another area
  const u = await mountTab({ areas: [rect(idOf(0), "B", [2000, 6000])], env: { frame: 12000 } });
  await settle(u);
  model(u).select(idOf(0));
  u.env.poke();
  eq(stateOf(u.btn("comes-back")), "on", "Area comes back here after the last keyframe");
  u.btn("comes-back").click();
  eq(G.presenceRuns(model(u).selected), [[2000, 6000], [12000, 12000]], "presence after 'comes back here'");
});

add("edit: choosing an area with the keys keeps its row in view (the list shows about three rows), and a list that was scrolled keeps its place when something else changes", async () => {
  const t = await mountTab({ areas: manyAreas(10) });
  await settle(t);
  const list = t.q(".ao-list");
  check(list.scrollHeight > 2 * list.clientHeight, `premise: ten areas do not fit the list (${list.scrollHeight} against ${list.clientHeight})`);
  const key = (k) => list.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));
  const inView = (id) => {
    const box = list.getBoundingClientRect();
    const row = t.q(`.ao-item[data-id="${id}"]`).getBoundingClientRect();
    const top = box.top + list.clientTop;
    return row.top >= top - 0.5 && row.bottom <= top + list.clientHeight + 0.5;
  };
  t.q(`.ao-item[data-id="${idOf(0)}"]`).click();
  for (let i = 0; i < 7; i++) key("ArrowDown");
  eq(model(t).selectedId, idOf(7), "the chosen area after seven ArrowDown");
  check(inView(idOf(7)), `the chosen row is not in view: scrollTop ${list.scrollTop}, list ${list.clientHeight} px high`);
  key("End");
  eq(model(t).selectedId, idOf(9), "End");
  check(inView(idOf(9)) && list.scrollTop > 0, "the last row is in view");
  key("Home");
  check(inView(idOf(0)) && list.scrollTop === 0, `the first row is in view again: scrollTop ${list.scrollTop}`);
  // by hand: scroll the list down with nothing chosen, then change a name elsewhere (the rows are made new): the list stays where it was
  model(t).select(null);
  list.scrollTop = 90;
  const placed = list.scrollTop;
  check(placed > 0, "premise: the list scrolled");
  model(t).edit((doc) => G.renameArea(doc, idOf(2), "Renamed elsewhere"));
  eq(t.qa(".ao-item-name")[2].textContent, "Renamed elsewhere", "the rows were made new");
  eq(list.scrollTop, placed, "the list jumped back to the top when its rows were made new");
});

add("edit: thirty areas with 60-character names stay inside the drawer's width (the list and the numbers scroll in their own boxes) and New area says why it is off", async () => {
  const t = await mountTab({ areas: manyAreas(30, [10000, 40000], true) });
  await settle(t);
  eq(t.qa(".ao-item").length, 30, "areas listed");
  eq(stateOf(t.btn("new-area")), "off", "New area at the limit");
  check(/30/.test(t.btn("new-area").title), `the reason: ${t.btn("new-area").title}`);
  const list = t.q(".ao-list");
  check(list.scrollHeight > list.clientHeight, "a list of thirty areas must scroll inside its own box");
  check(list.scrollWidth <= list.clientWidth + 1, `the list is wider than its box: ${list.scrollWidth} > ${list.clientWidth}`);
  check(t.wrap.scrollWidth <= t.wrap.clientWidth + 1, `the tab scrolls sideways: ${t.wrap.scrollWidth} > ${t.wrap.clientWidth}`);
  const wrap = t.q(".ao-tablewrap");
  eq(wrap.dataset.mode, "rows", "thirty areas are shown as rows");
  check(wrap.scrollWidth > wrap.clientWidth, "the table of thirty rows with fifteen measures must scroll in its own box");
  eq(getComputedStyle(t.q(".ao-rows .ao-areahead")).position, "sticky", "the area names stay in view while the table scrolls");
  const box = t.wrap.getBoundingClientRect();
  for (const b of t.qa("button")) {
    const r = b.getBoundingClientRect();
    if (r.width) check(r.left >= box.left - 1 && r.right <= box.right + 1, `the button '${b.textContent}' reaches outside the tab (${Math.round(r.right)} > ${Math.round(box.right)})`);
  }
  checkWording(t.root, "thirty areas");
});

// ---------------------------------------------------------------- saving: how it is going, saved elsewhere, leaving the page

const rename = (t, text) => {
  model(t).select(model(t).areas[0].id);
  const input = t.q(".ao-input");
  input.value = text;
  input.dispatchEvent(new Event("change", { bubbles: true }));
};

add("saving: the line says saving, then saved; a failure says so in plain words with 'Try again'; a closed GazeWake and a refused document are told apart", async () => {
  // (no automatic retry and no refresh of the numbers - which flushes - within the case: only the button can send the change again)
  const t = await mountTab({ areas: manyAreas(1), options: { modelOptions: { debounceMs: 20, retryMs: 600000 }, refreshMs: 600000 } });
  await settle(t);
  const line = () => t.q(".ao-save-text").textContent;
  rename(t, "One");
  eq(line(), "Saving ...", "right after the change");
  await until(() => line() === "All changes are saved.", 3000, `never saved: ${line()}`);
  eq(t.q(".ao-save").dataset.state, "saved", "state");
  eq(t.q('[role="status"].sr-only').textContent, "All changes are saved.", "what a screen reader is told");
  check(t.btn("save-again").hidden, "'Try again' while all is saved");
  // the server cannot save (a 500): the program keeps trying, the person can press the button at once
  for (let i = 0; i < 6; i++) t.mem.st.failPut.push({ status: 500, message: "GazeWake had a problem saving your areas. Check that the disk has room and the folder is still there, then try again." });
  rename(t, "Two");
  await until(() => /could not be saved yet/.test(line()), 3000, `no failure sentence: ${line()}`);
  check(/GazeWake had a problem saving your areas/.test(line()) && /keeps trying/.test(line()), `the sentence: ${line()}`);
  check(!t.btn("save-again").hidden && t.q(".ao-save").dataset.state === "error", "no 'Try again' button in the error state");
  t.mem.st.failPut.length = 0;
  t.btn("save-again").click();
  await until(() => line() === "All changes are saved.", 3000, `not saved after Try again: ${line()}`);
  eq(t.mem.st.areas[0].label, "Two", "the server after Try again");
  // GazeWake was closed or restarted: a 404 cannot be repaired by trying again
  t.mem.st.failPut.push({ status: 404, message: api.STALE_TEXT });
  rename(t, "Three");
  await until(() => /closed or restarted/.test(line()), 3000, `no 'closed or restarted' sentence: ${line()}`);
  check(t.btn("save-again").hidden, "'Try again' is offered although the window is out of date");
  eq(t.q(".ao-item-name").textContent, "Three", "the person's change stays on the screen");
  // the document is refused (400): the sentence of the server, no endless retries
  const u = await mountTab({ areas: manyAreas(1) });
  await settle(u);
  u.mem.st.failPut.push({ status: 400, message: "The area 'Area 1' has corners outside the picture." });
  rename(u, "Bad");
  await until(() => /could not be saved:/.test(u.q(".ao-save-text").textContent), 3000, "no refusal sentence");
  check(/corners outside the picture/.test(u.q(".ao-save-text").textContent), u.q(".ao-save-text").textContent);
  checkWording(t.root, "saving");
});

add("saving: saved somewhere else (409) loads the newer areas, keeps mine aside and lets the person put them back or leave them out", async () => {
  const A = rect(idOf(0), "Door", [10000, 40000]), B = rect(idOf(1), "Sign", [10000, 40000], 1), C = rect(idOf(2), "Bench", [10000, 40000], 2);
  for (const choice of ["put-back", "leave-out"]) {
    const t = await mountTab({ areas: [A, B] });
    await settle(t);
    // another window adds the bench
    t.mem.st.areas = [clone(A), clone(B), clone(C)];
    t.mem.st.revision += 1;
    rename(t, "Mine");
    await until(() => !t.q(".ao-conflict").hidden, 4000, `${choice}: no 'saved elsewhere' box`);
    const box = t.q(".ao-conflict");
    eq(box.getAttribute("role"), "alert", "role of the box");
    check(box.textContent.includes("changed somewhere else") && box.textContent.includes("to 1 area"), `the sentence: ${box.textContent}`);
    eq(t.qa(".ao-item-name").map((n) => n.textContent), ["Door", "Sign", "Bench"], `${choice}: the newer areas are shown, not mine`);
    eq(t.q(".ao-save").dataset.state, "conflict", "state of the status line");
    t.btn(choice).click();
    check(t.q(".ao-conflict").hidden, `${choice}: the box stays`);
    await quiet(t);
    if (choice === "put-back") {
      eq(t.qa(".ao-item-name").map((n) => n.textContent), ["Mine", "Sign", "Bench"], "my change is back next to the newer areas");
      eq(t.mem.st.areas.map((a) => a.label), ["Mine", "Sign", "Bench"], "the server holds both");
    } else {
      eq(t.qa(".ao-item-name").map((n) => n.textContent), ["Door", "Sign", "Bench"], "left out: the newer areas stay");
      eq(t.mem.st.areas.map((a) => a.label), ["Door", "Sign", "Bench"], "the server is untouched");
    }
    t.destroy();
  }
});

add("saving: leaving the page sends what waits at once, asks only when work would be lost, and closing the tab sends it too", async () => {
  // (the numbers are not refreshed within the case: a refresh flushes, and would send the second change before the page is hidden)
  const slow = { modelOptions: { debounceMs: 5000, retryMs: 150 }, refreshMs: 600000 };
  const t = await mountTab({ areas: manyAreas(1), options: slow });
  await settle(t);
  const puts = () => t.mem.of("PUT", /aoi$/).length;
  rename(t, "A");
  eq(puts(), 0, "nothing is sent before the pause");
  window.dispatchEvent(new Event("pagehide"));
  await until(() => puts() === 1, 1500, "pagehide did not send the change");
  await until(() => t.handle.model.status.state === "saved", 3000, "the first save did not finish");       // (nothing is in flight now: only the hidden page can send the next change)
  rename(t, "B");
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
  later(() => { delete document.visibilityState; });
  document.dispatchEvent(new Event("visibilitychange"));
  delete document.visibilityState;
  await until(() => puts() === 2, 1500, "a hidden page did not send the change");
  // asks only when the work would be lost
  rename(t, "C");
  const quietLeave = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(quietLeave);
  check(!quietLeave.defaultPrevented, "the page asks before leaving although the change can still be sent");
  for (let i = 0; i < 30; i++) t.mem.st.failPut.push({ status: 500, message: "GazeWake had a problem saving your areas." });
  await t.handle.model.retry();
  await until(() => t.handle.model.status.state === "error", 3000, "the save did not fail");
  const loud = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(loud);
  check(loud.defaultPrevented, "the page does not ask before leaving although the change could not be saved");
  t.mem.st.failPut.length = 0;
  // closing the tab sends what waits (the model's timer would be cancelled by destroy)
  const u = await mountTab({ areas: manyAreas(1), options: slow });
  await settle(u);
  rename(u, "D");
  eq(u.mem.of("PUT", /aoi$/).length, 0, "nothing sent yet");
  u.handle.destroy();
  await until(() => u.mem.of("PUT", /aoi$/).length === 1, 1500, "destroy() lost the change");
  eq(u.mem.st.areas[0].label, "D", "the server");
  const before = u.mem.calls.length;
  window.dispatchEvent(new Event("pagehide"));
  await sleep(300);
  eq(u.mem.calls.length, before, "a destroyed tab still makes requests");
});

add("edit: a name counts while it is typed - no blur of the box is needed (a button never takes the focus), the typed letters are one undo step and the box is not rewritten", async () => {
  const t = await mountTab({ areas: manyAreas(1), options: { modelOptions: { debounceMs: 5000, retryMs: 150 } }, memory: { csv: () => csvBytes("a\r\n") } });
  await settle(t);
  const got = catchDownloads();
  model(t).select(idOf(0));
  const input = t.q(".ao-input");
  input.focus();
  const type = (text) => { input.value = text; input.dispatchEvent(new Event("input", { bubbles: true })); };       // what the browser sends for a letter: input, never change
  for (const text of ["Z", "Ze", "Zeb", "Zebra"]) type(text);
  eq(model(t).selected.label, "Zebra", "the model after typing");
  eq(t.q(".ao-item-name").textContent, "Zebra", "the list after typing");
  type("Zebra ");                                                // a trailing space is cleaned from the name, but the box is not rewritten under the cursor
  eq([model(t).selected.label, input.value], ["Zebra", "Zebra "], "the name and the box with a trailing space");
  eq(t.q(".ao-undobar [data-action=undo]").textContent, "Undo: Rename an area", "the undo step");
  model(t).undo();
  eq(model(t).selected.label, "Area 1", "one Undo takes back all the letters");
  model(t).redo();
  eq([model(t).selected.label, t.q(".ao-input").value], ["Zebra", "Zebra"], "Undo and Redo also write the box, which has the focus");
  type("Zebra ");                                                // the trailing space again: it must survive the button below
  eq(t.mem.of("PUT", /aoi$/).length, 0, "nothing is sent yet (the pause is 5 s)");
  // the file: a real browser click on a button leaves the focus in the box, so no change event comes before the button acts
  eq(document.activeElement === input, true, "premise: the box still has the focus");
  t.btn("download-csv").click();
  await until(() => got.clicks.length === 1, 3000, "no download");
  eq(t.mem.of("PUT", /aoi$/).map((c) => c.body.areas[0].label), ["Zebra"], "the file was fetched before the name was saved");
  eq(t.mem.calls.filter((c) => c.m === "BIN" || (c.m === "PUT" && /aoi$/.test(c.path))).map((c) => c.m), ["PUT", "BIN"], "the save comes first");
  eq(t.q(".ao-input").value, "Zebra ", "the box was rewritten while it had the focus");
  document.activeElement.blur();
  const after = t.q(".ao-input");
  after.dispatchEvent(new Event("change", { bubbles: true }));
  eq(after.value, "Zebra", "after the box is left it shows the name as it is kept");
});

add("edit: when the area's name changes by anything but this box's own typing (a newer version after 'saved somewhere else', Undo) the box shows the name the area has, and nothing brings the refused text back", async () => {
  const A = rect(idOf(0), "Door", [10000, 40000]);
  const t = await mountTab({ areas: [A] });
  await settle(t);
  model(t).select(idOf(0));
  const input = t.q(".ao-input");
  input.focus();
  const type = (text) => { input.value = text; input.dispatchEvent(new Event("input", { bubbles: true })); };
  // another window renames the area; this window types a new name: its save is refused and the newer version is loaded
  t.mem.st.areas = [{ ...clone(A), label: "Newer name" }];
  t.mem.st.revision += 1;
  type("Zed");
  await until(() => !t.q(".ao-conflict").hidden, 4000, "no 'saved elsewhere' box");
  eq(model(t).selected.label, "Newer name", "the newer version is the document");
  eq(input.value, "Newer name", "the box (still focused) shows the name the area has now, not the refused text");
  eq(document.activeElement === input, true, "premise: the box kept the focus");
  // buttons do not take the focus off the box: neither 'Leave them out' nor a new question for the numbers may bring 'Zed' back
  t.btn("leave-out").click();
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => t.mem.of("GET", /aoi\/metrics/).length === 2, 3000, "no second question for the numbers");
  await quiet(t);
  eq(t.mem.st.areas[0].label, "Newer name", "the server after 'Leave them out' and a new question");
  eq(t.mem.of("PUT", /aoi$/).length, 1, "saves (the refused one only)");
  // Undo of a typed name: the box follows the model
  type("Abc");
  eq(model(t).selected.label, "Abc", "typing after the conflict");
  t.btn("undo").click();
  eq([model(t).selected.label, input.value], ["Newer name", "Newer name"], "after Undo the area and the box (which has the focus) say the old name");
});

add("notes: what the server says about the saved areas (a damaged file, areas drawn on another picture size) is shown in plain words, and goes when the person's areas replace them", async () => {
  const damaged = "The saved areas for this recording could not be read, so the list starts empty. The damaged file was kept in the annotations folder with the ending .bad.";
  const t = await mountTab({ areas: [], memory: { notes: [damaged] } });
  await settle(t);
  const box = t.q(".ao-modelnotes");
  check(box && !box.hidden, "no box for the notes of the server");
  eq(t.qa(".ao-modelnote").map((p) => p.textContent), [damaged], "the note, as the server worded it");
  eq(box.getAttribute("role"), "status", "the box is read out");
  check(box.compareDocumentPosition(t.q(".ao-empty")) & Node.DOCUMENT_POSITION_FOLLOWING, "the note comes before the 'no area yet' sentence");
  checkWording(t.root, "notes of the server");
  // areas drawn on a picture of another size: the server says so until the person's own areas replace them
  const mismatch = "The saved areas were drawn on a picture of 320 x 240 pixels, but this recording's picture is 640 x 480 pixels, so they are not shown or counted. Draw them again to replace them.";
  const u = await mountTab({ areas: [], memory: { notes: [mismatch] }, env: { frame: 2000 } });
  await settle(u);
  eq(u.qa(".ao-modelnote").map((p) => p.textContent), [mismatch], "the note about another picture size");
  u.mem.st.notes = [];                                           // the real server stops saying it once the saved file holds areas of this picture
  u.btn("new-area").click();
  for (const [x, y] of [[100, 100], [300, 100], [300, 250], [100, 250]]) u.env.overlay.click(x, y);
  u.btn("finish").click();
  await until(() => u.q(".ao-modelnotes").hidden, 3000, "the note stays on the screen after the person's areas were saved");
  eq(u.qa(".ao-modelnote").length, 0, "the note's lines");
  // and several notes
  const v = await mountTab({ areas: [], memory: { notes: [damaged, mismatch] } });
  await settle(v);
  eq(v.qa(".ao-modelnote").length, 2, "two notes");
});

// ---------------------------------------------------------------- the numbers

add("numbers: asked for the chosen stretch after the unsaved changes were sent, and again when the stretch changes", async () => {
  const t = await mountTab({ areas: manyAreas(2), options: { modelOptions: { debounceMs: 5000, retryMs: 150 } } });
  await settle(t);
  t.mem.st.putDelay = 120;                                       // a save that takes a while: whoever asks before it is done gets the old areas
  const asked = () => t.mem.of("GET", /\/aoi\/metrics/);
  eq(asked().map((c) => c.path), [`api/rec/${t.mem.rid}/aoi/metrics`], "the first question is the walk, which is the server's own default (no query)");
  rename(t, "Changed");                                          // unsaved: the pause before sending is 5 s
  eq(t.mem.of("PUT", /aoi$/).length, 0, "nothing sent yet");
  const mark = t.mem.calls.length;
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => asked().length === 2 && t.mem.of("GET", /aoi\/heatmap/).length === 2, 3000, "no second question for the numbers and the map after the stretch changed");
  const after = t.mem.calls.slice(mark).map((c) => (c.m === "PUT" ? "put" : (c.m === "PUTDONE" ? "done" : (/aoi\/metrics/.test(c.path) ? "metrics" : (/aoi\/heatmap/.test(c.path) ? "heat" : "other")))));
  eq(after.filter((x) => x !== "other")[0], "put", `the first call after the change of the stretch must be the save: ${after.join(",")}`);
  eq(after.filter((x) => x === "put").length, 1, "saves");
  const done = after.indexOf("done");
  check(done >= 0 && after.every((x, i) => (x !== "metrics" && x !== "heat") || i > done), `the numbers and the map must be asked for after the save is DONE: ${after.join(",")}`);
  eq(asked()[1].path, `api/rec/${t.mem.rid}/aoi/metrics?t0=0&t1=${encodeURIComponent(t.ctx.session.duration_ms)}`, "the question for the whole recording");
  const order = t.mem.calls.filter((c) => (c.m === "PUT" && /aoi$/.test(c.path)) || /aoi\/metrics/.test(c.path)).map((c) => (c.m === "PUT" ? "put" : "metrics"));
  eq(order, ["metrics", "put", "metrics"], "the server must hold the change before it is asked for numbers");
  check(t.mem.st.areas[0].label === "Changed", "the numbers were worked out before the change was saved");
});

add("numbers: after a burst of changes (a drag) the areas are saved once and the numbers asked for once, after the pause", async () => {
  const t = await mountTab({ areas: manyAreas(1), options: { modelOptions: { debounceMs: 60, retryMs: 150 }, refreshMs: 150 } });
  await settle(t);
  const asked = () => t.mem.of("GET", /\/aoi\/metrics/).length;
  eq(asked(), 1, "the first question");
  for (let i = 0; i < 8; i++) { rename(t, `N${i}`); await sleep(12); }
  eq(asked(), 1, "a question while the changes still came in");
  await until(() => asked() === 2, 3000, "no question after the burst");
  await sleep(700);
  eq(asked(), 2, "questions after the burst");
  eq(t.mem.of("PUT", /aoi$/).length, 1, "saves for one burst");
  eq(t.mem.st.areas[0].label, "N7", "the last change is the saved one");
});

add("numbers: a refresh that is due after a save leaves the changes made meanwhile to their own pause (nothing is sent early)", async () => {
  const t = await mountTab({ areas: manyAreas(1), options: { modelOptions: { debounceMs: 500, retryMs: 150 }, refreshMs: 250 } });
  await settle(t);
  const puts = () => t.mem.of("PUT", /aoi$/).length;
  const asked = () => t.mem.of("GET", /\/aoi\/metrics/).length;
  rename(t, "One");                                              // saved after the pause of 500 ms; the refresh is due 250 ms after that
  await until(() => puts() === 1 && t.handle.model.status.state === "saved", 3000, "the first change was not saved");
  const savedAt = performance.now();
  await sleep(80);
  rename(t, "Two");                                              // a change while the refresh is waiting: it is sent after ITS pause (500 ms), which ends after the refresh is due (250 ms)
  await sleep(Math.max(0, 350 - (performance.now() - savedAt)));    // the refresh was due 250 ms after the save; the second change is due 580 ms after it
  eq(puts(), 1, "a change made after the save was sent early (by the refresh)");
  eq(asked(), 1, "numbers were asked for while a change was still waiting");
  await until(() => puts() === 2 && t.handle.model.status.state === "saved", 3000, "the second change was not saved");
  await until(() => asked() === 2, 3000, "no numbers after the second save");
  eq(t.mem.st.areas[0].label, "Two", "the saved name");
});

add("numbers: up to three areas are columns, from four on rows; each has its header cells with the right scope", async () => {
  for (const n of [1, 2, 3, 4, 6]) {
    const t = await mountTab({ areas: manyAreas(n) });
    await settle(t);
    const wrap = t.q(".ao-tablewrap");
    const mode = n <= 3 ? "columns" : "rows";
    eq([wrap.dataset.mode, t.q(".ao-table").classList.contains(`ao-${mode}`)], [mode, true], `layout of ${n} area(s)`);
    check(AOI.COLUMN_LIMIT === 3, "COLUMN_LIMIT");
    const head = t.qa(".ao-table thead th");
    check(head.every((th) => th.scope === "col"), `${n}: every header cell of the top row has scope col`);
    const body = t.qa(".ao-table tbody th");
    check(body.every((th) => th.scope === "row"), `${n}: every header cell of the body has scope row`);
    if (mode === "columns") eq([t.qa(".ao-table thead .ao-areahead").length, t.qa(".ao-table tbody tr").length, body.length], [n, 15, 15], `${n}: areas as columns, 15 measures as rows`);
    else eq([t.qa(".ao-table thead [data-field]").length, t.qa(".ao-table tbody tr").length, body.length], [15, n, n], `${n}: 15 measures as columns, areas as rows`);
    eq(t.qa(".ao-table td").length, n * 15, `${n}: number of cells`);
    t.destroy();
  }
});

add("numbers: every cell shows its number worked out by hand; a number the server does not have reads 'no data'", async () => {
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  const clock12 = t.ctx.fmt.local(12000);                           // (the page's own clock formatter: it is not the code under test)
  const want = {
    keyframes: ["2", "2"], present_s: ["12.5 s", "13.5 s"], valid_samples_present: ["2500", "2501"], hit_samples: ["2000", "2001"],
    share_of_view_in_area: ["80 %", "80 %"], gaze_share_fraction: ["15.5 %", "15.5 %"], dwell_ms: ["1234", "1234"], fixations_while_present: ["40", "40"], total_fixations: ["33", "33"],
    total_fixation_duration_ms: ["9877", "9877"], average_fixation_duration_ms: ["299", "299"], time_to_first_fixation_ms: ["290", "290"], ttff_zero_ms: [clock12, clock12],
    visits: ["3", "3"], revisits: ["2", "2"],
  };      // 12.5 + k s; 2000 + k samples; 0.8 -> 80 %; 0.155 -> 15.5 %; 1234.4 -> 1234; 9876.5 -> 9877; 299.3 -> 299; 289.7 -> 290
  for (const [field, cells] of Object.entries(want)) eq(cellsOf(t, field), cells, `row ${field}`);
  const labels = t.qa(".ao-table tbody th").map((th) => th.textContent);
  eq(labels.length, 15, "measures");
  check(labels.every((l) => l.length > 3), `plain names: ${labels.join(" | ")}`);
  eq(t.q(".ao-table thead .ao-areahead .ao-areatext").textContent, "Area 1", "the first area's name");
  const u = await mountTab({ areas: manyAreas(1), memory: { metrics: (path, s) => metricsFor(s.areas, { share_of_view_in_area: null, time_to_first_fixation_ms: null, ttff_zero_ms: null, average_fixation_duration_ms: null, total_fixation_duration_ms: null, gaze_share_fraction: null }) } });
  await settle(u);
  for (const field of ["share_of_view_in_area", "time_to_first_fixation_ms", "ttff_zero_ms", "average_fixation_duration_ms", "total_fixation_duration_ms", "gaze_share_fraction"]) eq(cellsOf(u, field), ["no data"], `empty ${field}`);
  check(u.qa(".ao-table td.mt-nodata").length === 6, "the cells without data are marked");
  checkWording(u.root, "numbers");
});

add("numbers: numbers belong to areas by id, not by place (the answer in another order; one area not saved yet is not in it)", async () => {
  const A = rect(idOf(0), "Door", [10000], 0), B = rect(idOf(1), "Sign", [10000, 40000], 1), C = rect(idOf(2), "Bench", [10000, 40000], 2);
  const reversed = (path, s) => { const m = metricsFor(s.areas); m.areas.reverse(); m.areas.find((a) => a.id === idOf(0)).present_s = 0; return m; };
  const t = await mountTab({ areas: [A, B, C], memory: { metrics: reversed } });
  await settle(t);
  const heads = t.qa(".ao-table thead .ao-areahead");
  eq(heads.map((h) => h.dataset.id), [idOf(2), idOf(1), idOf(0)], "the order of the answer");
  eq(heads.map((h) => h.querySelector(".ao-areatext").textContent), ["Bench", "Sign", "Door"], "names");
  eq(heads.map((h) => (h.querySelector(".ao-flag") || {}).textContent || ""), ["", "", "defined at one moment only"], "the flag belongs to the area that is defined at one moment only (Door)");
  eq(heads.map((h) => h.querySelector(".ao-swatch").dataset.color), [idOf(2), idOf(1), idOf(0)].map((id) => model(t).colorOf(id)), "colors follow the ids");
  // an area that is saved but not yet in the answer
  const u = await mountTab({ areas: [A, B], options: { modelOptions: { debounceMs: 5000, retryMs: 150 } } });
  await settle(u);
  model(u).edit((d) => G.addArea(d, rect(idOf(5), "New one", [10000, 40000], 3)));
  await sleep(100);
  eq(u.qa(".ao-item").length, 3, "the list has the new area at once");
  eq(u.qa(".ao-table thead .ao-areahead").length, 2, `the numbers of an unsaved area are not invented (calls: ${u.mem.calls.map((c) => `${c.m} ${c.path.replace(/^api\/rec\/[0-9a-f]+\//, "")}`).join("; ")})`);
  check(!u.q(".ao-stale").hidden, "no sentence that the numbers are from before the latest change");
});

add("numbers: an area with no time in view says why ('defined at one moment only', 'not in view in this stretch')", async () => {
  const A = rect(idOf(0), "One moment", [10000], 0), B = rect(idOf(1), "Elsewhere", [10000, 20000], 1), C = rect(idOf(2), "Normal", [10000, 40000], 2);
  const t = await mountTab({ areas: [A, B, C], memory: { metrics: (path, s) => { const m = metricsFor(s.areas); m.areas[0].present_s = 0; m.areas[1].present_s = 0; m.areas[0].valid_samples_present = 0; m.areas[1].valid_samples_present = 0; return m; } } });
  await settle(t);
  const flags = t.qa(".ao-table thead .ao-areahead").map((h) => (h.querySelector(".ao-flag") || {}).textContent || "");
  eq(flags, ["defined at one moment only", "not in view in this stretch", ""], "flags");
  eq(cellsOf(t, "present_s")[0], "0 s", "time in view of the area defined at one moment only");
});

add("numbers: the standing sentences (the picture match is unchecked; blinks are not counted) are on the screen once, in every state", async () => {
  const both = (node) => [count(node.textContent, AOI.CAVEAT), count(node.textContent, AOI.BLINK)];
  // no areas
  const a = await mountTab({ areas: [] });
  await settle(a);
  eq(both(a.root), [1, 1], "no areas");
  // loading (the answer of the server is held back)
  const base = await theApp();
  const mem = memoryApi(base, { areas: manyAreas(1) });
  let release;
  mem.st.hold = new Promise((r) => { release = r; });
  const { host } = makeBox();
  const h = AOI.mount(host, makeCtx(base, { features: ["aoi"], api: mem.api }), { modelOptions: QUICK, refreshMs: 60, requestDelay: 5, createOverlay: () => { throw new Error("none"); } });
  later(() => h.destroy());
  await sleep(150);
  check(host.textContent.includes(AOI.TEXT.loading), "no 'Loading' sentence");
  eq(both(host), [1, 1], "loading");
  release();
  // the areas cannot be loaded
  const lost = await mountTab({ areas: manyAreas(1), faults: { failGet: [{ status: 500, message: "GazeWake had a problem reading your areas." }] } });
  await until(() => /could not be loaded/.test(lost.root.textContent), 3000, "no load failure");
  eq(both(lost.root), [1, 1], "load failure");
  // the numbers: answered (the server's notes hold both sentences again, they are not listed twice) and failed
  const ok = await mountTab({ areas: manyAreas(2) });
  await settle(ok);
  check(ok.mem.st.metrics("", ok.mem.st).notes.includes(AOI.CAVEAT) && ok.mem.st.metrics("", ok.mem.st).notes.includes(AOI.BLINK), "the answer of this case must hold both sentences, or it means nothing");
  eq(both(ok.root), [1, 1], "answered");
  const bad = await mountTab({ areas: manyAreas(1), faults: { failMetrics: [{ status: 500, message: "GazeWake had a problem reading the numbers." }] } });
  await until(() => !bad.q(".ao-numbers .mt-error").hidden, 3000, "no failure sentence for the numbers");
  eq(both(bad.root), [1, 1], "failed numbers");
});

add("numbers: the notes of the server are listed (not the two standing sentences again); the explanations and field names come from the answer", async () => {
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  eq(t.qa(".mt-notes li").map((li) => li.textContent), ["A made-up note about this stretch."], "notes");
  eq(t.qa(".ao-how .mt-how").map((p) => p.textContent), ["HITS sentence.", "DWELL sentence.", "FIXATIONS sentence."], "how it is worked out");
  const defs = t.q(".ao-defs");
  eq([...defs.querySelectorAll("dt code")].map((c) => c.textContent), AOI.MEASURES.map((m) => m.key), "GazeWake's own field names, in the order of the table");
  eq([...defs.querySelectorAll("dd")].map((d) => d.textContent), AOI.MEASURES.map((m) => `Definition of ${m.key}.`), "the definitions are the ones of the answer");
  eq([...defs.querySelectorAll("dt strong")].map((s) => s.textContent), AOI.MEASURES.map((m) => m.label), "plain names");
  eq(t.q(".ao-gazeline").textContent, "13600 gaze samples in this stretch; 12880 count (glasses worn, eyes found, no blink, inside the picture).", "the line about the gaze samples");
  eq(t.q(".mt-window").textContent.startsWith("The walk - From "), true, `the window line: ${t.q(".mt-window").textContent}`);
  check(t.q(".mt-window").textContent.endsWith("(1 min 8 s)."), `the length of the stretch: ${t.q(".mt-window").textContent}`);                 // 68 s
});

add("numbers: an answer that arrives while a change is waiting says that it is from before the change", async () => {
  const t = await mountTab({ areas: manyAreas(1), options: { modelOptions: { debounceMs: 5000, retryMs: 150 } } });
  await settle(t);
  check(t.q(".ao-stale").hidden, "the 'from before your latest change' line is shown with nothing waiting");
  t.mem.st.metricsDelay = 250;
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => t.mem.of("GET", /aoi\/metrics/).length === 2, 3000, "no question");
  rename(t, "While the numbers are on their way");                 // not saved (5 s pause): the answer will be older than this change
  await until(() => t.q(".ao-result").getAttribute("aria-busy") === "false" && /^Whole recording/.test(t.q(".mt-window").textContent), 4000, "the numbers did not arrive");
  check(!t.q(".ao-stale").hidden && t.q(".ao-stale").textContent === AOI.TEXT.waitingNumbers, "no sentence that the numbers are from before the change");
});

add("numbers: a failure is a plain sentence with 'Try again'; a closed GazeWake has no button; no areas means no question", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  t.mem.st.failMetrics.push({ status: 500, message: "GazeWake had a problem reading the numbers. Check that the recording file is still where it was." });
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => !t.q(".mt-error").hidden, 3000, "no failure sentence");
  check(/problem reading the numbers/.test(t.q(".mt-error-text").textContent) && !/undefined|TypeError/.test(t.q(".mt-error-text").textContent), t.q(".mt-error-text").textContent);
  const retry = t.q(".ao-numbers .mt-error .mt-button");
  check(!retry.hidden, "no 'Try again'");
  retry.click();
  await until(() => t.q(".mt-error").hidden && t.q(".ao-result table"), 3000, "the numbers did not come back");
  t.mem.st.failMetrics.push({ status: 404, message: api.STALE_TEXT });
  t.q('.sg-option[data-id="walk"]').click();
  await until(() => !t.q(".mt-error").hidden, 3000, "no failure sentence for a 404");
  check(t.q(".ao-numbers .mt-error .mt-button").hidden && /closed or restarted/.test(t.q(".mt-error-text").textContent), "a 404 must say 'closed or restarted' and offer no retry");
  const u = await mountTab({ areas: [] });
  await settle(u);
  await sleep(400);
  eq(u.mem.of("GET", /aoi\/(metrics|heatmap)/).length, 0, "questions for numbers or a map without any area");
  check(u.q(".ao-result").textContent.includes(AOI.TEXT.noNumbers) && !u.q(".ao-empty").hidden && u.q(".ao-empty").textContent === AOI.TEXT.noAreas, "the sentences for 'no area yet'");
  check(u.btn("download-csv") && u.q(".ao-numbers .mt-actions .mt-button").disabled, "'Copy as text' with no numbers");
});

add("numbers: a hidden tab asks for nothing until it is shown", async () => {
  const t = await mountTab({ areas: manyAreas(1), hidden: true });
  await settle(t, { numbers: false });
  await sleep(400);
  eq(t.mem.of("GET", /aoi\/(metrics|heatmap)/).length, 0, "questions while hidden");
  t.handle.onShow();
  await until(() => t.q(".ao-result table"), 3000, "no numbers after the tab was shown");
  check(t.mem.of("GET", /aoi\/metrics/).length >= 1 && t.mem.of("GET", /aoi\/heatmap/).length >= 1, "numbers and map after show");
  t.handle.onHide();
  const before = t.mem.calls.length;
  rename(t, "While hidden");
  await sleep(500);
  eq(t.mem.of("GET", /aoi\/(metrics|heatmap)/).length, 2, "questions while hidden again (the two from before)");
  check(t.mem.calls.filter((c) => c.m !== "PUTDONE").length === before + 1, "only the save is allowed while the tab is hidden");
});

add("numbers: 'Copy as text' copies every number once, and shows the text when the browser refuses", async () => {
  const written = [];
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: (s) => { written.push(s); return Promise.resolve(); } } });
  later(() => { delete navigator.clipboard; });
  const ok = await mountTab({ areas: manyAreas(2) });
  await settle(ok);
  const seen = [];
  ok.ctx.bus.addEventListener("status", (e) => seen.push(e.detail.text));
  [...ok.qa(".mt-actions .mt-button")].find((b) => b.textContent === "Copy as text").click();
  await until(() => written.length === 1, 2000, "nothing was copied");
  eq([count(written[0], AOI.CAVEAT), count(written[0], AOI.BLINK), count(written[0], "Area: Area 1"), count(written[0], "Time in view: 13.5 s")], [1, 1, 1, 1], "the copied text");
  check(written[0].startsWith('GazeWake: numbers for the areas, stretch "The walk"'), written[0].slice(0, 80));
  check(ok.q(".mt-fallback").hidden, "the fallback text is shown although the browser allowed copying");
  await until(() => seen.some((s) => /were copied/.test(s)), 2000, `no sentence that the numbers were copied: ${seen.join(" | ")}`);
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: () => Promise.reject(new Error("refused")) } });
  later(() => { delete navigator.clipboard; });
  const copy = [...t.qa(".mt-actions .mt-button")].find((b) => b.textContent === "Copy as text");
  copy.click();
  await until(() => !t.q(".mt-fallback").hidden, 2000, "no fallback text");
  const text = t.q(".mt-textarea").value;
  check(text.startsWith('GazeWake: numbers for the areas, stretch "The walk"'), text.slice(0, 80));
  eq([count(text, AOI.CAVEAT), count(text, AOI.BLINK), count(text, "Area: Area 1"), count(text, "Area: Area 2"), count(text, "Time in view: 12.5 s"), count(text, "Time in view: 13.5 s")], [1, 1, 1, 1, 1, 1], "pieces of the text");
  check(!/looked|hit rate/i.test(text), "wording of the copied text");
});

add("api: a failure of the area routes names what was asked for in plain words", async () => {
  const realFetch = window.fetch;
  let status = 404;
  window.fetch = async () => new Response("{}", { status });
  later(() => { window.fetch = realFetch; });
  const nouns = [["api/rec/x/aoi", "your areas"], ["api/rec/x/aoi/metrics?t0=1", "the numbers"], ["api/rec/x/aoi/heatmap?aoi=a", "the area heat map"]];
  for (const [path, noun] of nouns) {
    const e = await api.getJson(path).then(() => null, (x) => x);
    check(e && e.message.startsWith(`GazeWake could not find ${noun}.`), `${path}: ${e && e.message}`);
  }
  const e1 = await api.getBin("api/rec/x/export/aoi.csv").then(() => null, (x) => x);
  check(e1 && e1.message.startsWith("GazeWake could not find the area numbers."), `csv: ${e1 && e1.message}`);
  status = 500;
  const e2 = await api.putJson("api/rec/x/aoi", { revision: 1 }).then(() => null, (x) => x);
  check(e2 && e2.message.startsWith("GazeWake had a problem saving your areas."), `put: ${e2 && e2.message}`);
  const e3 = await api.getJson("api/rec/x/aoi/heatmap?aoi=a").then(() => null, (x) => x);
  check(e3 && e3.message.startsWith("GazeWake had a problem reading the area heat map."), `heatmap: ${e3 && e3.message}`);
});

// ---------------------------------------------------------------- the CSV file

/** Takes the click of the temporary link away (no navigation) and keeps what it was told to download. */
function catchDownloads() {
  const got = { clicks: [], blobs: new Map() };
  const click = HTMLAnchorElement.prototype.click;
  const create = URL.createObjectURL;
  HTMLAnchorElement.prototype.click = function () { got.clicks.push({ href: this.href, download: this.download }); };
  URL.createObjectURL = (b) => { const u = create.call(URL, b); got.blobs.set(u, b); return u; };
  later(() => { HTMLAnchorElement.prototype.click = click; URL.createObjectURL = create; });
  got.last = async () => new Uint8Array(await got.blobs.get(got.clicks[got.clicks.length - 1].href).arrayBuffer());
  return got;
}

add("csv: the button saves unsaved changes first, then fetches the file through the page's api and hands exactly its bytes to the browser", async () => {
  const bytes = csvBytes("segment_id,area_label\r\nrecording,Shop\r\n");
  const t = await mountTab({ areas: manyAreas(1), options: { modelOptions: { debounceMs: 5000, retryMs: 150 } }, memory: { csv: () => bytes } });
  await settle(t);
  const got = catchDownloads();
  rename(t, "Unsaved");
  eq(t.mem.of("PUT", /aoi$/).length, 0, "nothing sent yet");
  t.btn("download-csv").click();
  await until(() => got.clicks.length === 1, 3000, "no download");
  const order = t.mem.calls.filter((c) => c.m === "BIN" || (c.m === "PUT" && /aoi$/.test(c.path))).map((c) => c.m);
  eq(order, ["PUT", "BIN"], "the file must be fetched after the save");
  eq(t.mem.of("BIN", /export\/aoi\.csv$/).length, 1, "requests for the file");
  eq([got.clicks[0].download, got.clicks[0].href.startsWith("blob:")], ["gazewake_aoi.csv", true], "the download");
  const sent = await got.last();
  eq([...sent.slice(0, 3)], [0xef, 0xbb, 0xbf], "the byte order mark survives");
  eq(Array.from(sent), Array.from(new Uint8Array(bytes)), "the bytes");
  check(t.btn("download-csv").disabled === false, "the button stays disabled");
  check(/download folder/.test(t.q(".ao-numbers").textContent) && /protected project folder/.test(t.q(".ao-numbers").textContent), "the warning about the download folder");
  // the file cannot be fetched: the sentence of the page's api, not a stack
  t.mem.st.failBin.push({ status: 500, message: "GazeWake had a problem reading the area numbers. Check that the recording file is still where it was." });
  t.btn("download-csv").click();
  await until(() => /problem reading the area numbers/.test(t.q('.ao-feedback[data-place="csv"]').textContent), 3000, "no failure sentence");
  eq(got.clicks.length, 1, "a download was handed over although the file could not be fetched");
  // the changes cannot be saved: the file is made, and the sentence says it is the last saved version
  for (let i = 0; i < 20; i++) t.mem.st.failPut.push({ status: 500, message: "GazeWake had a problem saving your areas." });
  rename(t, "Unsaved again");
  t.btn("download-csv").click();
  await until(() => got.clicks.length === 2, 4000, "no second download");
  await until(() => t.q('.ao-feedback[data-place="csv"]').textContent === AOI.TEXT.csvUnsaved, 3000, `the warning: ${t.q('.ao-feedback[data-place="csv"]').textContent}`);
  t.mem.st.failPut.length = 0;
});

// ---------------------------------------------------------------- the heat map

const probeColor = (root, css) => {
  const d = document.createElement("div");
  d.style.color = css;
  root.appendChild(d);
  const c = getComputedStyle(d).color.match(/[\d.]+/g).slice(0, 3).map(Number);
  d.remove();
  return c;
};
const lerp = (stops, t) => {
  const x = Math.min(1, Math.max(0, t)) * (stops.length - 1);
  const i = Math.min(stops.length - 2, Math.floor(x));
  const f = x - i;
  return stops[i].map((v, k) => v + (stops[i + 1][k] - v) * f);
};

add("heat map: the cells are drawn in the page's ramp colors, the empty ones in the field color, and the words say the same", async () => {
  const t = await mountTab({ areas: [rect(idOf(0), "Shop window", [10000, 40000])] });
  await settle(t);
  const canvas = t.q(".gz-canvas");
  await until(() => canvas.width > 40 && t.q(".gz-summary").textContent, 4000, "no map");
  const W = canvas.width, H = canvas.height;
  check(Math.abs(W / H - 4 / 3) < 0.02, `the picture is 4:3, the canvas is ${W} x ${H}`);
  eq(t.mem.of("GET", /aoi\/heatmap/).map((c) => c.path), [`api/rec/${t.mem.rid}/aoi/heatmap?aoi=${idOf(0)}&bins=32x24`], "the question for the map (the walk is the server's default)");
  const g = canvas.getContext("2d");
  const at = (x, y) => Array.from(g.getImageData(x, y, 1, 1).data.slice(0, 3));            // (the one place where this file reads pixels: the canvas of the heat map, never the video)
  const close = (got, want, what) => check(got.every((v, k) => Math.abs(v - want[k]) <= 2), `${what}: ${got} is not ${want.map(Math.round)}`);
  if (!matchMedia("(forced-colors: active)").matches) {
    const ramp = [0, 1, 2, 3].map((i) => probeColor(t.root, `var(--gz-r${i})`));
    const field = probeColor(t.root, "var(--gz-field)");
    const pixel = (col, row) => at(Math.round(((col + 0.5) / 4) * W), Math.round(((row + 0.5) / 3) * H));
    close(pixel(1, 1), lerp(ramp, 8 / 8), "the busiest cell (8 of 8)");        // column 1, row 1: the top of the ramp
    close(pixel(2, 1), lerp(ramp, 2 / 8), "a cell with 2 of 8");               // 0.25
    close(pixel(2, 2), lerp(ramp, 4 / 8), "a cell with 4 of 8");               // 0.5
    close(pixel(0, 0), field, "an empty cell");
    close(pixel(3, 2), field, "another empty cell");
  }
  // the frame of the camera picture is drawn in the page's frame colour (a custom property that is a system colour in forced colors): the top edge, away from every cell, is one row of it
  close(at(Math.floor(W / 2), 0), probeColor(t.root, "var(--gz-frame)"), "the frame of the picture");
  const sentence = '14 gaze points inside the area "Shop window" (of 100 gaze samples in the stretch). The busiest cell lies in the centre of the camera picture and holds 57.1 % of them. About 71 % of them fell in the middle third of the picture.';
  eq(t.q(".gz-summary").textContent, sentence, "the words");           // 8 / 14 = 57.1 %; cells (1,1) and (2,1) are the middle third: 10 / 14 = 71 %
  eq(canvas.getAttribute("aria-label"), `Heat map of the gaze points inside the area "Shop window" on the camera picture, in a grid of 4 by 3 cells. ${sentence}`, "aria-label");
  eq(t.q(".gz-legend-high").textContent, "8 (busiest cell)", "the legend");
  checkWording(t.root, "heat map");
});

add("heat map: it follows the chosen area (the list and the area box choose together), asks again for it, and says what to do when there is no area", async () => {
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  const asked = () => t.mem.of("GET", /aoi\/heatmap/).map((c) => /aoi=([^&]*)/.exec(c.path)[1]);
  await until(() => asked().length >= 1, 3000, "no map question");
  eq(asked(), [idOf(0)], "with nothing chosen the first area is shown");
  const box = t.q(".ao-heat .ao-select");
  eq([...box.options].map((o) => o.textContent), ["Area 1", "Area 2"], "the area box");
  t.q(`.ao-item[data-id="${idOf(1)}"]`).click();
  await until(() => asked().length === 2, 3000, "no question for the second area");
  eq(asked()[1], idOf(1), "the second area");
  eq(box.value, idOf(1), "the area box follows the list");
  await until(() => /inside the area "Area 2"/.test(t.q(".gz-summary").textContent), 3000, `the words for the second area: ${t.q(".gz-summary").textContent}`);
  box.value = idOf(0);
  box.dispatchEvent(new Event("change", { bubbles: true }));
  eq(model(t).selectedId, idOf(0), "the area box chooses in the list too");
  await until(() => asked().length === 3 && asked()[2] === idOf(0), 3000, "no question for the first area again");
  // a failure of the map does not touch the numbers
  t.mem.st.failHeat.push({ status: 500, message: "GazeWake had a problem reading the area heat map." });
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => !t.q(".ao-heat .mt-error").hidden, 3000, "no failure sentence for the map");
  check(/problem reading the area heat map/.test(t.q(".ao-heat .mt-error-text").textContent), t.q(".ao-heat .mt-error-text").textContent);
  check(t.q(".ao-result table"), "the numbers are gone with the map");
  const again = t.q(".ao-heat .mt-error .mt-button");
  check(again && !again.hidden, "no 'Try again' for the map");
  const askedBefore = asked().length;
  again.click();
  await until(() => t.q(".ao-heat .mt-error").hidden && asked().length === askedBefore + 1 && /inside the area "Area 1"/.test(t.q(".gz-summary").textContent), 3000, `'Try again' did not bring the map back: ${t.q(".gz-summary").textContent}`);
  // no area at all
  const u = await mountTab({ areas: [] });
  await settle(u);
  await sleep(300);
  check(u.q(".ao-heat .ao-figure").hidden && !u.q(".ao-heat .ao-empty").hidden && u.q(".ao-heat .ao-empty").textContent === AOI.TEXT.heatNone, "the sentence for no area");
  eq(u.mem.of("GET", /aoi\/heatmap/).length, 0, "map questions without an area");
});

add("heat map: an answer that arrives after the last area was deleted is not drawn", async () => {
  const heat = (path, s) => ({ ...heatFor(s.areas, path), n: /t0=/.test(path) ? 99 : 14 });
  const t = await mountTab({ areas: manyAreas(1), memory: { heat } });
  await settle(t);
  await until(() => /^14 gaze points/.test(t.q(".gz-summary").textContent), 4000, "the first map");
  t.mem.st.heatDelay = 400;
  t.q('.sg-option[data-id="recording"]').click();                // a new question; its answer (99 points) comes late
  await until(() => t.mem.of("GET", /aoi\/heatmap/).length === 2, 3000, "the second question for the map");
  model(t).select(idOf(0));
  t.btn("delete-area").click();                                  // the last area goes while the answer is on its way
  await sleep(800);
  check(!/99/.test(t.q(".gz-summary").textContent), `a late answer for a deleted area was drawn: ${t.q(".gz-summary").textContent}`);
  check(t.q(".ao-heat .ao-figure").hidden, "the map is shown without an area");
});

// ---------------------------------------------------------------- the real routes (the page's own api, the server's engine)

const SCENE_PATH = (ctx) => `api/rec/${ctx.session.rid}/aoi`;
/** Puts `areas` on the real server as the only areas (an empty list clears them). */
async function seedServer(areas) {
  const ctx = await theApp();
  const cur = await api.getJson(SCENE_PATH(ctx));
  return api.putJson(SCENE_PATH(ctx), { revision: cur.revision, scene_px: cur.scene_px, areas });
}
const whole = (id, label, durationMs, W = 640, H = 480) => ({ id, label, keyframes: [0, G.roundMs(durationMs)].map((t) => ({ t_ms: t, gap_after: false, points: [[0, 0], [W, 0], [W, H], [0, H]] })) });
/** The number of gaze samples that count in [0, end): worn, finite, inside the picture (counted here from the page's own copy of gaze.bin; the mock has no blink column). */
function countedSamples(ctx, end, W, H) {
  const g = ctx.data.gaze;
  let n = 0;
  for (let i = 0; i < g.t_ms.length; i++) {
    const x = g.x[i], y = g.y[i];
    if (g.t_ms[i] >= 0 && g.t_ms[i] < end && g.worn[i] !== 0 && Number.isFinite(x) && Number.isFinite(y) && x >= 0 && x < W && y >= 0 && y < H) n += 1;
  }
  return n;
}
const realReady = async (ctx) => { await seedServer([]); later(() => seedServer([])); return ctx; };

add("real server: an area that covers the picture for the whole recording gets exactly the gaze samples that count, by the page's own count", async () => {
  const base = await realReady(await theApp());
  const t = await mountTab({ real: true, env: { frame: 0 } });
  await settle(t);
  const [W, H] = model(t).scenePx;
  eq([W, H], [640, 480], "the picture of the mock");
  t.btn("new-area").click();
  for (const [x, y] of [[0, 0], [W, 0], [W, H], [0, H]]) t.env.overlay.click(x, y);
  t.btn("finish").click();
  eq(model(t).areas.length, 1, "areas after Finish");
  t.q('.sg-option[data-id="recording"]').click();
  t.btn("same-shape").click();
  const duration = base.session.duration_ms;
  const want = countedSamples(base, duration, W, H);
  check(want > 1000, `the mock should have many counted samples, has ${want}`);
  await until(() => t.q(".ao-table") && cellsOf(t, "hit_samples")[0] === String(want), 8000, `the hit samples: ${t.q(".ao-table") ? cellsOf(t, "hit_samples") : "no table"}, expected ${want}`);
  eq(cellsOf(t, "valid_samples_present"), [String(want)], "counted samples while in view");
  eq(cellsOf(t, "share_of_view_in_area"), ["100 %"], "share of the in-view samples");
  eq(cellsOf(t, "gaze_share_fraction"), ["100 %"], "share of all counted samples");
  eq(cellsOf(t, "present_s"), ["90 s"], "time in view (89.96 s)");
  eq(t.mem, null, "this case must use the real routes");
  // the map of the same area counts the same samples
  await until(() => t.q(".gz-summary").textContent.startsWith(`${want} gaze points inside the area "Area 1"`), 8000, `the map: ${t.q(".gz-summary").textContent}`);
  checkWording(t.root, "real numbers");
});

add("real server: the standing sentences of the page are the server's, and the answer holds every measure the table shows", async () => {
  const base = await realReady(await theApp());
  await seedServer([whole(idOf(0), "Whole picture", base.session.duration_ms)]);
  const a = await api.getJson(`api/rec/${base.session.rid}/aoi/metrics?t0=0&t1=${base.session.duration_ms}`);
  check(a.notes.includes(AOI.CAVEAT), `the server's notes do not hold the page's caveat: ${JSON.stringify(a.notes)}`);
  check(a.notes.includes(AOI.BLINK), `the server's notes do not hold the page's blink sentence: ${JSON.stringify(a.notes)}`);
  for (const m of AOI.MEASURES) {
    check(m.key in a.areas[0], `the answer has no field ${m.key}`);
    check(typeof a.definitions[m.key] === "string" && a.definitions[m.key].length > 20, `no definition of ${m.key}`);
  }
  eq(Object.keys(a.how).sort(), ["dwell", "fixations", "hits"], "the explanations");
  const num = AOI.buildNumbers(a, { areas: [], fmt: base.fmt, colorOf: () => "blue" });
  eq(num.notes.filter((n) => n === AOI.CAVEAT || n === AOI.BLINK), [], "the standing sentences are left out of the notes");
  eq(num.definitions.length, AOI.MEASURES.length, "definitions");
  eq(num.rows[0].cells.map((c) => c.key), AOI.MEASURES.map((m) => m.key), "cells");
});

add("real server: someone else saved in between (a real 409): the newer areas load, mine are kept aside and can be put back", async () => {
  const base = await realReady(await theApp());
  const dur = base.session.duration_ms;
  await seedServer([whole(idOf(0), "Door", dur)]);
  const t = await mountTab({ real: true });
  await settle(t);
  eq(t.qa(".ao-item-name").map((n) => n.textContent), ["Door"], "the seeded area");
  await seedServer([whole(idOf(0), "Door", dur), whole(idOf(1), "Bench", dur)]);          // another window
  rename(t, "Mine");
  await until(() => !t.q(".ao-conflict").hidden, 6000, "no 'saved elsewhere' box");
  eq(t.qa(".ao-item-name").map((n) => n.textContent), ["Door", "Bench"], "the newer areas");
  check(/changed somewhere else/.test(t.q(".ao-conflict-text").textContent), t.q(".ao-conflict-text").textContent);
  t.btn("put-back").click();
  await quiet(t, 400);
  eq(t.qa(".ao-item-name").map((n) => n.textContent), ["Mine", "Bench"], "my change next to the other window's area");
  const stored = await api.getJson(SCENE_PATH(base));
  eq(stored.areas.map((a) => a.label), ["Mine", "Bench"], "the server holds both");
});

add("real server: the CSV button hands over the very file the server writes (byte order mark included)", async () => {
  const base = await realReady(await theApp());
  await seedServer([whole(idOf(0), "Whole picture", base.session.duration_ms)]);
  const t = await mountTab({ real: true });
  await settle(t);
  const got = catchDownloads();
  t.btn("download-csv").click();
  await until(() => got.clicks.length === 1, 6000, "no download");
  const sent = await got.last();
  const direct = new Uint8Array(await api.getBin(`api/rec/${base.session.rid}/export/aoi.csv`));
  eq(Array.from(sent), Array.from(direct), "the bytes of the download and of the server");
  eq([...sent.slice(0, 3)], [0xef, 0xbb, 0xbf], "byte order mark");
  const text = new TextDecoder("utf-8").decode(sent);
  check(text.startsWith("segment_id,segment,kind,lane,note,start_video_s,end_video_s"), `the header: ${text.slice(0, 80)}`);          // (the decoder drops the byte order mark; the bytes above prove it)
  check(text.includes("Whole picture") && text.includes("\r\n") && text.includes("share_of_view_in_area"), "rows, line ends and the explanations of the columns");
});

// ---------------------------------------------------------------- colors, the control names, the real drawer, the real overlay

const rgbOfHex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));

add("colors: the swatches show the palette's light colors on a light page and its dark colors on a dark page (also with forced colors)", async () => {
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  const t = await mountTab({ areas: manyAreas(8) });
  await settle(t);
  G.PALETTE.forEach((c, k) => model(t).setColor(idOf(k), c.key));
  const swatches = t.qa(".ao-item .ao-swatch");
  eq(swatches.length, 8, "swatches");
  swatches.forEach((s, k) => {
    const got = getComputedStyle(s).backgroundColor.match(/[\d.]+/g).slice(0, 3).map(Number);
    eq(got, rgbOfHex(G.PALETTE[k][dark ? "dark" : "light"]), `swatch ${G.PALETTE[k].key} on a ${dark ? "dark" : "light"} page`);
  });
  model(t).select(idOf(0));
  eq([...t.q(".ao-selected .ao-select").options].map((o) => o.value), G.PALETTE.map((c) => c.key), "the color box offers the palette");
});

add("a11y: every control is a real control with a name, the lists have labels, the table has a heading, and only the two lists are extra tab stops", async () => {
  const t = await mountTab({ areas: manyAreas(3) });
  await settle(t);
  model(t).select(idOf(0));
  t.env.poke();
  const name = (e) => (e.getAttribute("aria-label") || e.textContent || "").trim() || (e.labels && e.labels[0] && e.labels[0].textContent.trim()) || "";
  for (const e of t.qa("button, input, select, textarea, summary")) check(name(e), `a control without a name: ${e.outerHTML.slice(0, 100)}`);
  for (const e of t.qa('[role="listbox"]')) check(e.getAttribute("aria-label") || e.getAttribute("aria-labelledby"), "a list without a label");
  for (const e of t.qa('canvas[role="img"]')) check(e.getAttribute("aria-label"), "a picture without words");
  for (const e of t.qa("table")) check(e.getAttribute("aria-labelledby") && document.getElementById(e.getAttribute("aria-labelledby")), "a table without a heading");
  const stops = t.qa("[tabindex]").filter((e) => Number(e.getAttribute("tabindex")) >= 0).map((e) => e.className.split(" ")[0]);
  eq(stops.sort(), ["ao-list", "sg-list"], "tab stops that are not buttons or boxes");
  check(t.qa('[aria-live], [role="status"], [role="alert"]').length >= 4, "too few live areas for the messages");
  // what is rewritten after every save is not read out each time: neither the line with the stretch nor "Computing ..."
  check(!t.q(".ao-numbers .mt-window").hasAttribute("aria-live"), "the line with the stretch is read out again after every save");
  check(t.qa(".ao-numbers .mt-status, .ao-heat .mt-status").length === 2 && t.qa(".ao-numbers .mt-status, .ao-heat .mt-status").every((n) => !n.hasAttribute("role") && !n.hasAttribute("aria-live")), "'Computing ...' is read out");
  eq(t.qa('[role="status"].sr-only').length, 2, "the two lines made for the screen reader (saving, drawing tools)");
  for (const b of t.qa("button")) check(b.type === "button", `a button that could submit a form: ${b.textContent}`);
});

add("drawer: the real list of tabs has 'Areas' only when the session lists 'aoi', and the tab opens in the real drawer with the real overlay", async () => {
  eq(REAL_TABS.find((x) => x.id === "aoi"), { id: "aoi", label: "Areas", module: "./aoi.js", feature: "aoi" }, "the entry of features.js");
  eq(REAL_TABS.filter((x) => x.feature === "aoi").length, 1, "one entry");
  for (const features of [["metrics", "alignment"], ["metrics", "alignment", "aoi"]]) {
    const a = await openDrawerApp({ features, tabs: REAL_TABS });
    const ids = a.ctx.analysis.tabs.join(",");
    eq(ids, features.includes("aoi") ? "metrics,gaze,alignment,aoi" : "metrics,gaze,alignment", `tabs with features ${features}`);
    if (features.includes("aoi")) {
      a.ctx.analysis.open("aoi");
      await until(() => document.querySelector("#an-panel-aoi .ao-root .ao-lead"), 6000, "the Areas tab did not open");
      eq(document.querySelector("#an-tab-aoi").textContent, "Areas", "label of the tab");
      await until(() => document.querySelector("#an-panel-aoi [data-action='new-area']"), 4000, "no buttons");
      await sleep(400);
      check(!document.querySelector("#an-panel-aoi .ao-unavailable"), "the tab says there is no area tool");
    }
    await closeDrawerApp(a);
  }
});

add("drawer: with eight tabs at the width of the drawer nothing reaches outside, the numbers table scrolls in its own box and the tab bar stays at three lines", async () => {
  const a = await openDrawerScene({ n: 6, eight: true, fake: true, select: 1 });
  later(() => seedServer([]));
  const body = document.querySelector(".an-body");
  const drawer = document.querySelector("#analysis").getBoundingClientRect();
  check(body.scrollWidth <= body.clientWidth + 1, `the drawer scrolls sideways: ${body.scrollWidth} > ${body.clientWidth}; wide: ${wideOnes(body)}`);
  const lines = new Set([...document.querySelectorAll(".an-tab")].map((x) => Math.round(x.getBoundingClientRect().top)));
  check(lines.size <= 3, `the tab bar needs ${lines.size} lines`);
  for (const b of document.querySelectorAll("#an-panel-aoi button")) {
    const r = b.getBoundingClientRect();
    if (r.width) check(r.left >= drawer.left - 1 && r.right <= drawer.right + 1, `the button '${b.textContent}' reaches outside the drawer (${Math.round(r.right)} > ${Math.round(drawer.right)})`);
  }
  const wrap = document.querySelector("#an-panel-aoi .ao-tablewrap");
  eq(wrap.dataset.mode, "rows", "six areas are rows");
  check(wrap.scrollWidth > wrap.clientWidth && wrap.clientWidth <= drawer.width, "the table of six areas should scroll in its own box");
  checkWording(document.querySelector("#an-panel-aoi"), "the drawer");
  const width = Math.round(drawer.width);
  await closeDrawerApp(a);
  return `drawer ${width} px wide, window ${innerWidth} x ${innerHeight}`;
});

add("overlay (real): js/aoi_overlay.js keeps the contract that the tab relies on, and the tab drives it", async () => {
  const t = await mountTab({ areas: manyAreas(1), overlay: "real" });
  await until(() => t.handle.overlay, 8000, "the real overlay was not made");
  const o = t.handle.overlay;
  eq(AOI.missingOverlayMembers(o), [], "members of the contract");
  check(typeof o.setStretch === "function" && typeof o.actions.comesBackHere === "function", "the real overlay lacks setStretch or comesBackHere, which the tab uses when they are there");
  const st = o.state();
  for (const k of ["mode", "selectedId", "cornersDrawn", "hasKeyframeHere", "present", "canExtend", "noVideo", "message"]) check(k in st, `state() lacks ${k}`);
  if (st.noVideo) {
    // the stand-in clip has no picture to draw on: the tab says so and offers nothing that needs it
    check(t.qa(".ao-novideo").some((n) => !n.hidden && n.textContent === AOI.TEXT.noVideo), "no 'No video is shown' sentence");
    eq(stateOf(t.btn("new-area")), "off", "New area without a picture");
    return "no picture in this run (stand-in clip): the 'No video is shown' state was checked";
  }
  eq(stateOf(t.btn("new-area")), "on", "New area with a picture");
  t.btn("new-area").click();
  eq(o.state().mode, "drawing", "mode after New area");
  check(o.canvas && o.armed, "the overlay's canvas is not armed");
  check(!t.btn("finish").hidden && t.btn("finish").disabled, "Finish is on before three corners");
  t.btn("cancel").click();
  eq(o.state().mode, "idle", "mode after Cancel");
  eq(o.canvas.style.pointerEvents, "none", "the canvas takes no pointer when nothing is armed");
  t.handle.onHide();
  eq(o.canvas.hidden, true, "the outlines are hidden with the tab");
  t.handle.onShow();
  eq(o.canvas.hidden, false, "and shown with it");
  return "drew on the real picture";
});

add("overlay (real): the keyboard focus goes back to the control it came from when the drawing ends, and a refusal that a key causes is read out once", async () => {
  const t = await mountTab({ areas: manyAreas(1), overlay: "real" });
  await until(() => t.handle.overlay, 8000, "the real overlay was not made");
  const o = t.handle.overlay;
  if (o.state().noVideo) return "no picture in this run (stand-in clip)";
  const key = (k) => o.canvas.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));
  // a person at the keyboard presses Enter on the focused "New area" button; the canvas takes the focus; Escape ends the drawing; the focus must not be lost
  const newArea = t.btn("new-area");
  await until(() => !newArea.disabled, 4000, "New area to be on");
  newArea.focus();
  eq(document.activeElement, newArea, "premise: New area has the focus");
  newArea.click();
  eq(o.state().mode, "drawing", "mode after New area");
  check(document.activeElement === o.canvas, "the canvas takes the focus");
  // a refusal said by the overlay (not by a button): Enter with no corner -> read out on the line for the drawing tools, once
  const lines = () => t.qa('[role="status"].sr-only');
  eq(lines().length, 2, "the two lines for the screen reader (saving, drawing tools)");
  key("Enter");
  await until(() => /needs at least 3 corners/.test(lines()[1].textContent), 2000, `the refusal was not read out: '${lines()[1].textContent}'`);
  eq(lines()[0].textContent === "" || lines()[0].textContent === "All changes are saved.", true, "the line for saving did not change");
  key("Escape");
  eq(o.state().mode, "idle", "mode after Escape");
  check(document.activeElement === newArea, `the focus did not go back to New area: it is on ${document.activeElement && (document.activeElement.dataset.action || document.activeElement.tagName)}`);
  // somebody who has moved the focus elsewhere meanwhile keeps it there
  newArea.click();
  eq(o.state().mode, "drawing", "mode after the second New area");
  const other = t.btn("download-csv");
  other.focus();
  o.cancel();
  check(document.activeElement === other, "the focus was taken away from a control that the person had chosen meanwhile");
});

add("help: the tab says how keyframes work, what density of keyframes the saved file holds, and that fast turns of the head need many keyframes", async () => {
  const t = await mountTab({ areas: manyAreas(1) });
  await settle(t);
  const box = t.q(".ao-edit .ao-details");
  eq(box.querySelector("summary").textContent, "How keyframes work", "the heading");
  const body = box.textContent;
  for (const part of AOI.TEXT.help) check(body.includes(part), `the help lacks: ${part.slice(0, 60)}`);
  check(body.includes(G.DENSITY_NOTE) && /fast turn of the head needs many keyframes/.test(body), "the sentence about fast head turns");
  check(body.includes("About 8181 keyframes of a four-cornered area fit into the saved file (all areas together); 0 % of the room is used now."), `the room that is left: ${body.slice(-200)}`);   // 900000 bytes / 110 bytes of a typical quad keyframe = 8181
  // the order of the steps the help gives for 'leaves the picture for a while' is the one that works (the case above: add the keyframe where it is back, then go back)
  check(AOI.TEXT.help[2].indexOf("add a keyframe at the frame where it is back") < AOI.TEXT.help[2].indexOf("press \"Area leaves the picture after this frame\""), "the order of the steps");
  model(t).select(idOf(0));
  check(t.q(".ao-selected .ao-densitynote").textContent === G.DENSITY_NOTE && !t.q(".ao-selected").hidden, "the sentence about fast head turns is also shown beside the keyframe buttons, not only in the help");
  model(t).edit((d) => G.addArea(d, rect(idOf(9), "Big", [1000, 2000])));
  await sleep(50);
  check(/\d+ % of the room is used now/.test(t.q(".ao-density").textContent), "the room line after a change");
});

add("hint: the sentence under the buttons follows the state of the picture (no video, drawing, nothing chosen, on a keyframe, in view, out of view)", async () => {
  const d = (st, sel = true) => AOI.describeFrame({ ...BASE, ...st }, sel);
  eq(d({ noVideo: true }), AOI.TEXT.noVideo, "no video");
  eq(d({ mode: "drawing", cornersDrawn: 0 }), AOI.TEXT.drawing, "drawing, no corner");
  check(/mouse, a pen or a finger/.test(AOI.TEXT.drawing), "the sentence does not say that corners are placed with a pointer (a keyboard user cannot do it)");
  eq(d({ mode: "drawing", cornersDrawn: 2 }), `${AOI.TEXT.drawing} (2 corners so far.)`, "drawing, 2 corners");
  eq(d({ mode: "drawing", cornersDrawn: 1 }).endsWith("(1 corner so far.)"), true, "singular");
  eq(d({}, false), AOI.TEXT.choose, "nothing chosen");
  eq(d({ message: "From the overlay." }, true), "From the overlay.", "the overlay's own sentence wins");
  check(/is a keyframe of the area/.test(d({ hasKeyframeHere: true, present: true })), "on a keyframe");
  check(/in view at this frame/.test(d({ present: true })), "in view");
  check(/not in view at this frame.*dashed/.test(d({ canExtend: true })), "out of view, can be brought in");
  eq(d({}), "The area is not in view at this frame.", "out of view, nothing to do");
});

add("overlay (real, no picture): without ctx.scene the tab says 'No video is shown', keeps the numbers, and offers drawing as soon as the picture is there", async () => {
  const t = await mountTab({ areas: manyAreas(1), overlay: "real", scene: null });
  await until(() => t.handle.overlay, 8000, "the real overlay was not made");
  await settle(t);
  check(t.qa(".ao-novideo").some((n) => !n.hidden && n.textContent === AOI.TEXT.noVideo), "no 'No video is shown' sentence");
  eq(stateOf(t.btn("new-area")), "off", "New area without a picture");
  check(t.q(".ao-table"), "the numbers are gone with the picture");
  check(t.q(".ao-item"), "the list of areas is gone with the picture");
  const live = t.base.scene && t.base.scene.rect();
  if (!live) return "the stand-in clip has no picture: the second half (the picture appears later) was not run";
  t.ctx.scene = t.base.scene;                                     // the video part is there now (it may be mounted after the tab)
  await until(() => stateOf(t.btn("new-area")) === "on", 6000, "New area stays off although the picture is there now");
  check(t.qa(".ao-novideo").every((n) => n.hidden), "the sentence stays");
  return "the picture appeared later and the tab followed";
});

// ---------------------------------------------------------------- imported surfaces (stage 4, dormant)

const IMPORTED_FIELDS = ["stretches_in_view", "present_s", "valid_samples_present", "hit_samples", "share_of_view_in_area", "gaze_share_fraction", "dwell_ms", "fixations_while_present", "total_fixations",
  "total_fixation_duration_ms", "average_fixation_duration_ms", "time_to_first_fixation_ms", "ttff_zero_ms", "visits", "revisits"];          // (written out: the order of the columns)
const importedRows = (t) => t.qa(".ao-imported tbody tr");
const rowCells = (tr) => [...tr.querySelectorAll("td")].map((td) => td.textContent);

add("imported (dormant): without an 'imported' block in the answer for the areas the block stays hidden, nothing is asked for and no word about surfaces is shown", async () => {
  const t = await mountTab({ areas: manyAreas(2) });
  await settle(t);
  await sleep(400);
  eq(t.q(".ao-imported").hidden, true, "the block is shown although the server said nothing about surfaces");
  eq(t.mem.calls.filter((c) => /imported|surface/i.test(c.path)).length, 0, "requests that name the feature");
  check(!/imported|surface/i.test(t.root.innerText), `a word about imported surfaces is visible: ${t.root.innerText.slice(0, 80)}`);
  t.handle.onHide(); t.handle.onShow();                                       // showing the tab again does not ask either
  await sleep(300);
  eq(t.mem.calls.filter((c) => /imported|surface/i.test(c.path)).map((c) => c.path), [], "requests after hide and show");
  const u = await mountTab({ areas: [] });                                    // and without any drawn area: the same
  await settle(u);
  await sleep(300);
  eq([u.q(".ao-imported").hidden, u.mem.calls.filter((c) => /imported|surface/i.test(c.path)).length], [true, 0], "no area, no block, no question");
  checkWording(t.root, "dormant tab");
});

add("imported (real server, no folder): the answer for the areas has no 'imported' key, the tab shows no block and asks for nothing, and the route itself answers 412 with a plain sentence", async () => {
  const base = await theApp();
  const t = await mountTab({ real: true });
  await until(() => t.handle.model && t.handle.model.loaded, 8000, "the areas did not load");
  await sleep(500);
  const answer = await base.api.getJson(`api/rec/${base.session.rid}/aoi`);
  eq("imported" in answer, false, "the 'imported' key without a folder");
  eq(t.q(".ao-imported").hidden, true, "the block");
  eq(performance.getEntriesByType("resource").filter((e) => /\/aoi\/imported/.test(e.name)).length, 0, "requests for the imported numbers (resource timing)");
  let refused = null;
  try { await base.api.getJson(`api/rec/${base.session.rid}/aoi/imported`); } catch (e) { refused = e; }
  check(refused instanceof api.ApiError, "the route without a folder did not refuse");
  eq([refused.status, refused.body && refused.body.code], [412, "nothing_to_show"], "the answer of the route without a folder");
  check(typeof refused.message === "string" && refused.message && !/imported|surface/i.test(refused.message), `the refusal names the feature: ${refused.message}`);
});

add("imported: with the block the tab asks for the numbers of the chosen stretch once and shows one row per surface, apart from the areas you draw", async () => {
  const t = await mountTab({ areas: manyAreas(2), memory: { imported: IMPORTED_BLOCK } });
  await until(() => t.q(".ao-imported table"), 4000, "no table of imported numbers");
  await settle(t);
  eq(t.q(".ao-imported").hidden, false, "the block is hidden");
  eq(t.q(".ao-imported .mt-group-title").textContent, "Imported areas", "the heading");
  eq(t.mem.of("GET", /aoi\/imported/).length, 1, "questions for the imported numbers");
  eq(t.mem.of("GET", /aoi\/imported/)[0].path.replace("/aoi/imported", "/aoi/metrics"), t.mem.of("GET", /aoi\/metrics/)[0].path, "the stretch of the imported question is the stretch of the numbers");
  eq(t.qa(".ao-imported th[data-field]").map((th) => th.dataset.field), IMPORTED_FIELDS, "the columns");
  eq(importedRows(t).map((tr) => tr.querySelector("th").textContent), ["Surface 1", "Shop window"], "the names of the surfaces");
  // worked out by hand with the page's formatters: stretches 3, 20.5 s (one decimal from 10 up), samples 4000, hits 1500, 0.375 -> 37.5 %, 0.1163 -> 11.6 %, 7500.4 ms -> 7500 (whole from 100 up),
  // 60, 20, 6000.4 -> 6000, 300.025 -> 300, 120.4 -> 120, then the clock time (the page's own formatter), 4 visits, 3 revisits; the second surface has 3 + 1, 20.5 + 1, 4000 + 1, 1500 + 1
  const first = rowCells(importedRows(t)[0]);
  eq([...first.slice(0, 12), ...first.slice(13)], ["3", "20.5 s", "4000", "1500", "37.5 %", "11.6 %", "7500", "60", "20", "6000", "300", "120", "4", "3"], "the numbers of the first surface");
  check(first[12] !== "no data", "the clock time is missing");
  eq(rowCells(importedRows(t)[1]).slice(0, 4), ["4", "21.5 s", "4001", "1501"], "the numbers of the second surface");
  // the drawn areas have their own table: two columns, no surface in it
  const drawn = t.q(".ao-numbers .ao-table");
  eq(drawn.querySelectorAll("thead th.ao-areahead").length, 2, "the columns of the drawn areas");
  check(!/Surface|Shop window/.test(drawn.textContent), "a surface is in the table of the drawn areas");
  eq(t.mem.of("GET", /aoi\/metrics/)[0].path.includes("imported"), false, "the question for the drawn numbers");
  // the sentences of the server are shown as they are, once each
  const notes = [...t.qa(".ao-imported .mt-notes-box")[1].querySelectorAll("li")].map((li) => li.textContent);
  eq(notes, ["A made-up note about the files.", ...IMPORTED_STANDING], "the notes");
  check(t.q(".ao-imported .ao-how").textContent.includes("IMPORTED HITS sentence."), "the sentence how the hits are counted");
  check(t.q(".ao-imported .ao-defs").textContent.includes("Imported definition of hit_samples."), "the definitions");
  const lines = t.qa(".ao-imported .mt-notes-box")[0].textContent;
  check(lines.includes("Surface 1, gaze table: 12880 of 13000 rows used; 1880 of those on the surface."), `what was read from each table: ${lines}`);
  checkWording(t.q(".ao-imported"), "imported block");
});

add("imported: choosing another stretch asks again for that stretch, a hidden tab asks for nothing, and 'Try again' asks again after a failure while the drawn numbers stay", async () => {
  const t = await mountTab({ areas: manyAreas(1), memory: { imported: IMPORTED_BLOCK } });
  await until(() => t.q(".ao-imported table"), 4000, "no table of imported numbers");
  const asked = () => t.mem.of("GET", /aoi\/imported/);
  const metricsAsked = () => t.mem.of("GET", /aoi\/metrics/);
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => asked().length === 2 && metricsAsked().length === 2, 3000, "no second question");
  eq(asked()[1].path.replace("/aoi/imported", "/aoi/metrics"), metricsAsked()[1].path, "the second stretch");
  await until(() => t.q(".ao-imported .mt-window") && /^Whole recording/.test(t.q(".ao-imported .mt-window").textContent), 3000, "the stretch is not named above the imported numbers");
  // a failure: its own sentence, 'Try again' there, and the table of the drawn areas is untouched
  t.mem.st.failImported.push({ status: 500, message: "GazeWake had a problem reading the imported areas. Check that the file is still where it was." });
  t.q('.sg-option[data-id="walk"]').click();
  await until(() => !t.q(".ao-imported .mt-error").hidden, 3000, "no failure sentence");
  check(/problem reading the imported areas/.test(t.q(".ao-imported .mt-error-text").textContent), t.q(".ao-imported .mt-error-text").textContent);
  check(t.q(".ao-numbers .mt-error").hidden && t.q(".ao-numbers .ao-table"), "the drawn numbers must not carry the failure of the imported ones");
  const retry = t.q(".ao-imported .mt-error .mt-button");
  check(!retry.hidden, "no 'Try again'");
  retry.click();
  await until(() => t.q(".ao-imported .mt-error").hidden && t.q(".ao-imported table"), 3000, "the imported numbers did not come back");
  // a 404 means the window is out of date: no button
  t.mem.st.failImported.push({ status: 404, message: api.STALE_TEXT });
  t.q('.sg-option[data-id="recording"]').click();
  await until(() => !t.q(".ao-imported .mt-error").hidden, 3000, "no sentence for a 404");
  check(t.q(".ao-imported .mt-error .mt-button").hidden && /closed or restarted/.test(t.q(".ao-imported .mt-error-text").textContent), "a 404 must say 'closed or restarted' and offer no retry");
  // hidden: nothing is asked
  const u = await mountTab({ areas: manyAreas(1), hidden: true, memory: { imported: IMPORTED_BLOCK } });
  await settle(u, { numbers: false });
  await sleep(400);
  eq(u.mem.of("GET", /aoi\/imported/).length, 0, "questions while hidden");
  u.handle.onShow();
  await until(() => u.q(".ao-imported table"), 3000, "no imported numbers after the tab was shown");
  eq(u.mem.of("GET", /aoi\/imported/).length, 1, "questions after show");
  u.handle.onHide();
  u.q('.sg-option[data-id="recording"]').click();
  await sleep(400);
  eq(u.mem.of("GET", /aoi\/imported/).length, 1, "questions while hidden again");
});

add("imported: ten surfaces with 40-character names, fifteen measures and long notes stay inside the drawer's width (the table scrolls in its own box)", async () => {
  const block = { surfaces: Array.from({ length: 10 }, (_, k) => ({ id: `surf${k + 1}`, label: `Surface ${k + 1} ${"w".repeat(30)}`.slice(0, 40), source: "imported", tables: ["gaze", "fixations"] })), notes: [] };
  const long = "A long made-up note about the files that goes on and on, so that it has to wrap inside the box of the tab and must not make the tab scroll sideways. ".repeat(3).trim();
  const t = await mountTab({ areas: manyAreas(1), memory: { imported: block, importedAnswer: (path, s) => importedFor(s.imported, {}, [long]) } });
  await until(() => t.q(".ao-imported table"), 4000, "no table of imported numbers");
  await settle(t);
  eq(t.qa(".ao-imported tbody tr").length, 10, "rows");
  const wrap = t.q(".ao-imported .ao-tablewrap");
  check(wrap.scrollWidth > wrap.clientWidth, "the table of ten rows with fifteen measures must scroll in its own box");
  check(t.wrap.scrollWidth <= t.wrap.clientWidth + 1, `the tab scrolls sideways: ${t.wrap.scrollWidth} > ${t.wrap.clientWidth}`);
  eq(getComputedStyle(t.q(".ao-imported .ao-rows .ao-areahead")).position, "sticky", "the surface names stay in view while the table scrolls");
  const box = t.wrap.getBoundingClientRect();
  for (const e of t.qa(".ao-imported .mt-notes li, .ao-imported .mt-button, .ao-imported .gz-lead")) {
    const r = e.getBoundingClientRect();
    if (r.width) check(r.left >= box.left - 1 && r.right <= box.right + 1, `'${e.textContent.slice(0, 30)}' reaches outside the tab (${Math.round(r.right)} > ${Math.round(box.right)})`);
  }
  checkWording(t.root, "ten surfaces");
});

add("imported: when no table could be used the block says so and shows the notes of the server; a surface that lacks a table shows 'no data' for the numbers that need it", async () => {
  const none = await mountTab({ areas: manyAreas(1), memory: { imported: { surfaces: [], notes: [] },
    importedAnswer: () => ({ ...importedFor({ surfaces: [] }, {}, ['The file "other" was left out: its first line has neither a column "gaze detected on surface" nor a column "fixation detected on surface", so GazeWake cannot tell what kind of table it is.']) }) } });
  await until(() => none.q(".ao-imported .mt-nodata"), 4000, "no sentence for 'nothing usable'");
  eq(none.q(".ao-imported .mt-nodata").textContent, AOI.TEXT.importedNone, "the sentence");
  check(none.q(".ao-imported .mt-notes").textContent.includes('The file "other" was left out'), "the note of the server");
  eq(none.qa(".ao-imported table").length, 0, "a table without a surface");
  const gazeOnly = await mountTab({ areas: [], memory: { imported: { surfaces: [IMPORTED_BLOCK.surfaces[1]], notes: [] },
    importedAnswer: (path, s) => importedFor(s.imported, { fixations_while_present: null, total_fixations: null, total_fixation_duration_ms: null, average_fixation_duration_ms: null,
      time_to_first_fixation_ms: null, ttff_zero_ms: null, visits: null, revisits: null }) } });
  await until(() => gazeOnly.q(".ao-imported table"), 4000, "no table");
  const cells = rowCells(importedRows(gazeOnly)[0]);
  eq(cells.slice(0, 7), ["3", "20.5 s", "4000", "1500", "37.5 %", "11.6 %", "7500"], "the gaze numbers");
  eq(cells.slice(7), Array(8).fill("no data"), "the fixation numbers of a surface without a fixation table");
});

add("imported (pure model): buildImported turns an answer into texts, ignores what it does not know, and survives an empty or broken answer", async () => {
  const num = AOI.buildImported(importedFor(IMPORTED_BLOCK), { fmt: null });
  eq(num.rows.map((r) => r.name), ["Surface 1", "Shop window"], "names");
  eq(num.rows[0].cells.length, AOI.IMPORTED_MEASURES.length, "cells");
  eq(AOI.IMPORTED_MEASURES.map((m) => m.key), IMPORTED_FIELDS, "the measures");
  eq(num.rows[0].files, ["Surface 1, gaze table: 12880 of 13000 rows used; 1880 of those on the surface."], "the lines about the tables");
  eq(num.gazeLine, "13600 gaze samples in this stretch; 12880 count (glasses worn, eyes found, no blink, inside the picture).", "the line about the gaze samples");
  eq(num.how.length, 3, "how");
  for (const bad of [null, undefined, {}, { surfaces: "x" }, { surfaces: [{ id: 1, label: "", files: 5 }], notes: 5, how: 3, definitions: [] }, 7]) {
    const n = AOI.buildImported(bad, { fmt: null });
    check(Array.isArray(n.rows) && Array.isArray(n.notes) && Array.isArray(n.how), `a broken answer gave ${JSON.stringify(n).slice(0, 80)}`);
  }
  eq(AOI.buildImported({ surfaces: [{ id: "a", label: "   " }] }, { fmt: null }).rows[0].name, "(no label)", "a surface without a visible name");
});

// @@MORE-CASES-4@@

// ---------------------------------------------------------------- the real drawer (also for the scenes of the driver)

/**
 * The real drawer with the Areas tab open: n areas (60-character names, the whole picture for the whole recording) are on the real server; eight tabs (the other four are
 * stand-ins) or the three real ones plus Areas; fake: the fake overlay instead of the real one; select: the index of the area that is chosen (or none).
 */
async function openDrawerScene({ n = 2, eight = false, fake = true, select = null, frame = 4000 } = {}) {
  const base = await theApp();
  const dur = base.session.duration_ms;
  await seedServer(Array.from({ length: n }, (_, k) => ({ ...whole(idOf(k), `Area ${k + 1} ${"w".repeat(52)}`.slice(0, 60), dur), id: idOf(k) })));
  const probe = "../selftest/drawer_probe.js";
  const tabs = [
    { id: "metrics", label: "Metrics", module: "./metrics.js" }, { id: "gaze", label: "Gaze", module: "./gazemap.js" }, { id: "alignment", label: "Alignment", module: "./alignment.js" },
    { id: "aoi", label: "Areas", module: "../selftest/aoi_tab_wrapper.js", feature: "aoi" },
    ...(eight ? ["Statistics", "Clap", "Survey", "Stimulus"].map((label) => ({ id: label.toLowerCase(), label, module: probe })) : []),
  ];
  const env = { frame, noVideo: false, message: "", log: [], result: {} };
  window.__aoiEnv = env;
  window.__aoiOptions = { modelOptions: QUICK, refreshMs: 60, requestDelay: 5, ...(fake ? { createOverlay: (a) => { const o = createFakeOverlay(a, env); env.overlay = o; return o; } } : {}) };
  later(() => { delete window.__aoiOptions; delete window.__aoiEnv; });
  const a = await openDrawerApp({ features: ["metrics", "alignment", "aoi"], tabs });
  a.ctx.analysis.open("aoi");
  await until(() => document.querySelector("#an-panel-aoi .ao-table") || (n === 0 && document.querySelector("#an-panel-aoi .ao-empty")), 8000, "no numbers in the drawer");
  if (select !== null) window.__aoiHandle.model.select(idOf(select));
  await sleep(200);
  return a;
}

/** Opens the viewer with the real analysis drawer and `tabs`; the session says it has `features`. Returns the app (destroy it with closeDrawerApp). */
async function openDrawerApp({ features, tabs }) {
  dropApp();
  api.prefs.remove("analysis");
  const wrapped = { getJson: async (path) => { const r = await api.getJson(path); return /\/session$/.test(path) ? { ...r, features } : r; } };
  const a = await start({ search: "", api: wrapped, panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs }), tracks: noop, lanes: noop, map: noop } });
  check(!a.error, `the viewer with the drawer did not open: ${a.error}`);
  window.__app = a;
  return a;
}
async function closeDrawerApp(a) {
  a.destroy();
  api.prefs.remove("analysis");
  window.__app = null;
}

// ================================================================ running them

/** Runs the cases whose name contains `only` one after the other (each one cleans up after itself). -> [{name, ok, detail, ms}] */
export async function runCases(only = "", onResult = () => {}) {
  const results = [];
  const needle = only.toLowerCase();
  for (const c of cases) {
    if (needle && !c.name.toLowerCase().includes(needle)) continue;
    currentCase = c.name;
    const t0 = performance.now();
    let ok = true, detail = "";
    try {
      detail = (await c.run()) || "";
    } catch (e) {
      ok = false;
      detail = e && e.message ? e.message : String(e);
      const where = String(e && e.stack || "").split("\n").filter((l) => /selftest|js\//.test(l)).slice(0, 2).map((l) => l.trim().replace(/^at\s+/, "").replace(/https?:\/\/[^/]+\/t\/[^/]+\/static\//, "")).join(" <- ");
      if (where) detail += `  [${where}]`;
    }
    await runCleanups();
    const r = { name: c.name, ok, detail, ms: Math.round(performance.now() - t0) };
    results.push(r);
    onResult(r);
  }
  dropApp();
  return results;
}

/**
 * States to look at and to drive with real events (?scene=<name>, tools/selftest_aoi_tab.py): each opens the tab and returns when it is ready.
 *   drawer     the Areas tab in the real drawer. Address parameters: n (areas, default 2), eight=1, real=1 (the real overlay), select=<index>, frame=<ms>.
 */
export const scenes = {
  async drawer() {
    const p = new URLSearchParams(location.search);
    await seedServer([]);
    await openDrawerScene({ n: Number(p.get("n") ?? 2), eight: p.get("eight") === "1", fake: p.get("real") !== "1", select: p.has("select") ? Number(p.get("select")) : null, frame: Number(p.get("frame") ?? 4000) });
  },
};
