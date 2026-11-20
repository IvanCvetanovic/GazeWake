// Cases for the "Stimulus" tab (gazewake/web/js/stimulus.js, docs/FEATURES_SPEC.md, Stimulus) and for the 'annotations:import' handler of the annotation row (gazewake/web/js/annotations.js).
// They run in the browser, driven by the page of the harness (selftest/stimulus.html and stimulus.js; the cases build their own hosts, so the page needs no skeleton of the viewer, only
// the four style sheets), and use a FAKE server (fakeServer below: the
// shapes of the routes as the page reads them, written at the head of stimulus.js), so that every answer, delay and failure is under the case's control. The tab is mounted next to the REAL
// annotation store (js/annotations.js createStore, and for a few cases the real lane), so that "one undo step", "replaces by the prefix", the caps and "cannot be dragged" are shown by the real
// code and not by a stand-in. Everything is made up. Every expected number is worked out by hand in the comment beside it: the tab does no mapping, it lays out what the server sends, so the
// fake server's answers are written out (not computed) and the checks compare the page with those written numbers.
//
//   import { cases, runCases, collectedTexts, scenes } from "./stimulus_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("undo") runs the cases whose name contains the text)
//
// The cases start with the pure functions (no page needed), then the annotation row, then the tab against the fake server, then the presenter window, and, as the last case, the wording of
// everything the tab showed in all the cases before it. Where the real server's answers differ from the fake, the header of stimulus.js is the ONE place to change.
import * as S from "../js/stimulus.js";
import * as A from "../js/annotations.js";
import { visibleTabs } from "../js/analysis.js";
import { TABS } from "../js/features.js";

export const cases = [];
const add = (name, run) => cases.push({ name, run });

// ---------------------------------------------------------------- small tools

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r()));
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
    await sleep(8);
  }
}
const api = async () => import("../js/api.js");

// ---------------------------------------------------------------- the words that are collected for the wording lint of the driver (tests/contract.py)

const texts = new Map();
let currentCase = "";
/** Every piece of text a person can read or hear in `root`: text nodes and the aria-label / title / placeholder of every element. */
function collect(root) {
  const seen = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n.nodeValue.replace(/\s+/g, " ").trim();
    if (t) seen.push(t);
  }
  for (const e of root.querySelectorAll("*")) {
    for (const a of ["aria-label", "title", "placeholder"]) {
      const v = e.getAttribute(a);
      if (v) seen.push(v.replace(/\s+/g, " ").trim());
    }
  }
  for (const t of seen) if (!texts.has(t)) texts.set(t, currentCase);
  return seen;
}
export const collectedTexts = () => [...texts.entries()].map(([text, where]) => ({ text, where }));

// What the tab must never say (whole words, any case). The driver lints the same texts again with tests/contract.py (feelings, stress, arousal and so on).
const FORBIDDEN = [
  ["an inner state of a person", /\b(?:emotion\w*|feel\w*|felt|mood\w*|stress\w*|anxi\w*|arousal|happy|sad|nervous\w*|afraid|scared)\b/i],
  ["a claim about the screen or the person's eyes", /\b(?:exact(?:ly)?|precise(?:ly)?|accurate(?:ly)?|accuracy|precision|perfect(?:ly)?|guarantee\w*|proves?|proof|verified)\b/i],
  ["a verdict about attention", /\b(?:attention|attentive|interest(?:ed|ing)?|engag\w*|notic\w*|aware\w*|distract\w*)\b/i],
  ["a sum of uncertainties", /\b(?:total|combined|overall|altogether)\b|±|\+\/-|\bplus or minus\b/i],
];
const forbiddenIn = (list) => list.flatMap((t) => FORBIDDEN.filter(([, re]) => re.test(t)).map(([name]) => `${name}: ${t.slice(0, 90)}`));

// ================================================================= the made-up recording, runs and answers

const RID = "0123456789abcdef";
const RUN_A = "a1b2c3d4e5f60718";                                  // its notes start with "stim-a1b2c3d4-"
const RUN_B = "0f0e0d0c0b0a0908";                                  // "stim-0f0e0d0c-"
const GROUP_A = "stim-a1b2c3d4-";
const GROUP_B = "stim-0f0e0d0c-";
const DURATION_MS = 120000;                                        // the made-up recording is two minutes long
const WORLD = Float64Array.from({ length: 3001 }, (_, i) => i * 40);   // the scene video: 25 frames a second, frame i at i x 40 ms (3,001 frames, the last at 120,000 ms)
const BASIS_WALL_TEXT = "PC clock assumed equal to the eye-tracker clock, not measured";
const WALL_CONFIRMATION = "I understand that GazeWake assumes the PC clock equals the eye-tracker clock. This was not measured, and the two clocks may differ (the difference can be large).";
const TRACKER = "the difference between the PC clock and the eye-tracker clock (any size; not measured)";
const SCREEN = "the delay between the page changing the screen and light leaving it (not measured)";
const CAMERA = "the scene camera's exposure and the phase of its time stamps (not measured)";
const DRIFT = "how the PC clock moved between the anchors, beyond what the spread shows (not measured)";
const TOO_MANY_301 = "This run would add 301 notes at once; GazeWake adds at most 300 at a time. Nothing was added.";
const NOTE_TIMING = "Logged from the page's frame callbacks; this is not the moment light left the screen.";
const noteOf = (basisText) => `Time basis: ${basisText}. ${NOTE_TIMING}`;

/** The notes the fake server returns for a run whose seven stimuli were shown: the first lies before the recording and the seventh after it (counted, not in the list);
 *  positions 2 to 6 lie inside it. Hand-written: S02 2,000 to 3,500 ms, S03 4,000 to 4,500, S04 5,000 to 7,000, S05 8,000 to 9,500, S06 10,000 to 10,500 (all shifted by `shift`). */
function itemsOf(prefix, shift, basisText) {
  const rows = [[2, "S02 (text)", 2000, 3500], [3, "S03 (colour)", 4000, 4500], [4, "S04 (image)", 5000, 7000], [5, "S05 (video)", 8000, 9500], [6, "S06 (text)", 10000, 10500]];
  return rows.map(([pos, label, t0, t1]) => ({ id: `${prefix}${String(pos).padStart(3, "0")}`, lane: "Stimulus", label, t0_ms: t0 + shift, t1_ms: t1 + shift, note: noteOf(basisText) }));
}
const manyItems = (prefix, n) => Array.from({ length: n }, (_, i) => ({ id: `${prefix}${String(i + 1).padStart(3, "0")}`, lane: "Stimulus", label: `S${i + 1} (text)`, t0_ms: i * 100, t1_ms: i * 100 + 50, note: noteOf(BASIS_WALL_TEXT) }));

const runMeta = (id, over = {}) => ({
  run_id: id, ok: true, problem: null, label: "P01", study_title: "Example study (made-up)", status: "complete", n_items: 7, n_shown: 7, started_iso: "2026-05-28T10:00:00Z", duration_s: 14.5, flags_count: 2,
  flag_counts: { page_hidden: 1, frame_gap_gt_1p5x: 1 }, max_gap_ms: 52.3, refresh_ms_est: 16.7, notes: [], ...over,
});
const runWhole = (id, over = {}) => ({
  status: "complete",
  header: {
    format: 1, wording: "callbacks logged, gaps flagged", label: "P01",
    study: { version: 1, title: "Example study (made-up)", order: "fixed", flash: true, items: ["S01", "S02", "S03", "S04", "S05", "S06", "S07"].map((n, i) => ({ id: n, kind: ["text", "text", "colour", "image", "video", "text", "text"][i] })) },
    display: { refresh_interval_ms: 16.67, refresh_estimate_callbacks: 60, window_width_px: 1920, window_height_px: 1080, screen_width_px: 1920, screen_height_px: 1080, device_pixel_ratio: 1.25, fullscreen: true, browser: "Edge 130", os: "Windows" },
  },
  events: [
    { type: "off", step: 3, id: "S02", frame_no: 10, flags: ["page_hidden"] },
    { type: "off", step: 5, id: "S04", frame_no: 40, flags: ["frame_gap_gt_1p5x", "page_hidden"] },
    { type: "off", step: 7, id: "S05", frame_no: 80, flags: [] },
  ],
  ...over,
});

/** What the fake server answers to a preview. basis, anchors (the saved marks), confirmed, run. */
function previewOf({ basis, anchors, confirmed, run }) {
  const prefix = run.slice(0, 8);
  const group = `stim-${prefix}-`;
  if (basis === "wall_clock") {
    return {
      basis, basis_text: BASIS_WALL_TEXT, offset_ms: 37.5, offset_ns: 37500000, spread_ms: null, n_sources: 3, anchor_rule: null, stimuli: [], n_shown: 7,
      outside: { total: 2, before: 1, after: 1, straddling: 0 }, no_end: 0, uncertainty: { known: [], unmeasured: [TRACKER, SCREEN] },
      notes: ["The PC clock is assumed to equal the eye-tracker clock. This was not measured, and the two may differ (the difference can be large).", "Stimuli outside the recording were left out: 2 of 7 (1 before it, 1 after it, 0 partly inside)."],
      items: confirmed ? itemsOf(group, 0, BASIS_WALL_TEXT) : [], count: 5, group, needs_confirmation: true, confirmation_text: WALL_CONFIRMATION, confirmed, problem: null,
    };
  }
  const two = anchors.length > 1;
  const text = two ? "flash anchors, spread 2.0 ms" : "flash anchors, one anchor, spread not known";
  return {
    basis, basis_text: text, offset_ms: 20, offset_ns: null, spread_ms: two ? 2 : null, n_sources: anchors.length, anchor_rule: "median", stimuli: [], n_shown: 7,
    outside: { total: 2, before: 1, after: 1, straddling: 0 }, no_end: 0,
    uncertainty: {
      known: [...(two ? [{ what: "the spread of the offsets that the flash anchors give", ms: 2 }] : []), { what: "the interval between the video frames at the marked frames (the flash happened somewhere between two frames)", ms: 40 }],
      unmeasured: two ? [SCREEN, CAMERA, DRIFT] : [SCREEN, CAMERA, DRIFT, "whether a second flash would give the same offset (not measured)"],
    },
    notes: two ? [] : ["Only one flash anchor was used, so no spread can be shown; a second anchor from the other flash would show it."],
    items: itemsOf(group, 20, text), count: 5, group, needs_confirmation: false, confirmation_text: null, confirmed: false, problem: null,
  };
}

// ================================================================= the fake server

/**
 * The fake of the routes the tab and the annotation row use. Every request is recorded in `calls`; a path that nobody expects is a violation (and a 404 answer).
 * opts: runs (list of ids, default [RUN_A, RUN_B]), annotations (list), failRuns (an error for the next list), preview(query, st) -> answer, linkFails (PUT of the link answers 500), noLink (GET link answers 404),
 * badRun (an id that is listed with ok false and a problem), listNotes / linkNotes (sentences of the server), link409 (how many PUTs of the link answer 409 first), anchorFails (an error for the next mark).
 * The fake refuses what the real server refuses: a PUT of the link with a field it does not know, a mark from the first frame.
 */
function fakeServer(a, opts = {}) {
  const st = {
    calls: [], violations: [], previews: [], postedRuns: [], held: new Map(),
    runs: (opts.runs ?? [RUN_A, RUN_B]).map((id) => runMeta(id, id === RUN_B ? { label: "P02", flags_count: 0, flag_counts: {} } : {})),
    link: { revision: 0, run_id: null, basis: null, rule: "median", anchors: [] }, linkWrites: [], anchorsAsked: [],
    ann: { revision: 0, items: structuredClone(opts.annotations ?? []) }, annWrites: [], failRuns: opts.failRuns || null, sceneMs: 6040, anchorFails: opts.anchorFails || null, link409: opts.link409 || 0,
  };
  if (opts.badRun) st.runs.push(runMeta(opts.badRun, { ok: false, problem: "This log is damaged: a record has a time that is not a number.", label: "", study_title: "", n_shown: null, n_items: null, flags_count: 0, flag_counts: {} }));
  const linkAnswer = () => ({ version: 1, ...structuredClone(st.link), run_known: st.link.run_id ? true : null, notes: opts.linkNotes ? [...opts.linkNotes] : [] });
  const call = (m, path, body) => st.calls.push({ m, path, body: body === undefined ? undefined : structuredClone(body) });
  const getJson = async (path) => {
    call("GET", path);
    await sleep(0);
    if (path === `api/rec/${RID}/annotations`) return { version: 1, revision: st.ann.revision, items: structuredClone(st.ann.items) };
    if (path === S.PATHS.runs) {
      if (st.failRuns) { const e = st.failRuns; st.failRuns = null; throw e; }
      const h = st.held.get("runs"); if (h) await h;
      return { version: 1, runs: structuredClone(st.runs), total: st.runs.length, limits: {}, notes: opts.listNotes ? [...opts.listNotes] : [] };
    }
    let m = /^api\/stimulus\/runs\/([0-9a-f]{16})$/.exec(path);
    if (m) return runWhole(m[1]);
    if (path === S.PATHS.link(RID)) {
      if (opts.noLink) throw new a.ApiError("GazeWake could not find the stimulus settings of this recording.", 404);
      return linkAnswer();
    }
    m = /^api\/rec\/([0-9a-f]{16})\/stimulus\/anchor\?flash=(start|end)&frame=([0-9]{1,8})$/.exec(path);
    if (m) {
      const frame = Number(m[3]);
      st.anchorsAsked.push({ flash: m[2], frame });
      if (st.anchorFails) { const e = st.anchorFails; st.anchorFails = null; throw e; }
      if (frame === 0) throw new a.ApiError("The first frame has no frame before it, so a flash cannot be placed from it. Mark a later frame.", 400, { error: "The first frame has no frame before it, so a flash cannot be placed from it. Mark a later frame.", code: "anchor_invalid" });
      return { version: 1, flash: m[2], t_ms: (WORLD[frame - 1] + WORLD[frame]) / 2, interval_ms: WORLD[frame] - WORLD[frame - 1], frame };       // the fake's own arithmetic; the checks compare with numbers written by hand
    }
    m = /^api\/rec\/([0-9a-f]{16})\/stimulus\/preview\?run=([0-9a-f]{16})&basis=(wall_clock|flash_anchors)&rule=(median|nearest)&confirmed=([01])(?:&existing_total=([0-9]+)&existing_in_group=([0-9]+))?$/.exec(path);
    if (m) {
      const q = { run: m[2], basis: m[3], rule: m[4], confirmed: m[5] === "1", total: m[6] === undefined ? null : Number(m[6]), inGroup: m[7] === undefined ? null : Number(m[7]) };
      st.previews.push(q);
      const h = st.held.get("preview"); if (h) await h;
      if (opts.preview) return opts.preview(q, st);
      return previewOf({ basis: q.basis, anchors: st.link.anchors, confirmed: q.confirmed, run: q.run });
    }
    st.violations.push(`unexpected GET ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const putJson = async (path, body) => {
    call("PUT", path, body);
    await sleep(0);
    if (path === `api/rec/${RID}/annotations`) {
      if (body.revision !== st.ann.revision) { const e = new a.ApiError("Someone saved a newer version in the meantime.", 409, { error: "x", code: "conflict", revision: st.ann.revision }); throw e; }
      st.ann = { revision: st.ann.revision + 1, items: structuredClone(body.items) };
      st.annWrites.push(structuredClone(body));
      return { revision: st.ann.revision };
    }
    if (path === S.PATHS.link(RID)) {
      const unknown = Object.keys(body).filter((k) => !["revision", "run_id", "basis", "rule", "anchors"].includes(k));
      if (unknown.length) { st.violations.push(`the link was sent with the field ${unknown.join(", ")}`); throw new a.ApiError("The request does not have the shape GazeWake expects. Reload the page and try again.", 400, { error: "x", code: "bad_request" }); }
      if (opts.linkFails) throw new a.ApiError("GazeWake had a problem saving the stimulus settings of this recording.", 500);
      if (st.link409 > 0) { st.link409--; st.link = { ...st.link, revision: st.link.revision + 5 }; }                 // somebody else saved in between
      if (body.revision !== st.link.revision) throw new a.ApiError("Someone saved a newer version in the meantime.", 409, { error: "The link to the stimulus run was changed somewhere else. It has been loaded again; please make your change once more.", code: "conflict", revision: st.link.revision });
      st.link = { revision: st.link.revision + 1, run_id: body.run_id, basis: body.basis, rule: body.rule, anchors: structuredClone(body.anchors) };
      st.linkWrites.push(structuredClone(body));
      return linkAnswer();
    }
    st.violations.push(`unexpected PUT ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const postJson = async (path, body) => {
    call("POST", path, body);
    await sleep(0);
    if (path === S.PATHS.runs) {
      st.postedRuns.push(structuredClone(body));
      if (opts.postFails) throw new a.ApiError(opts.postFails, 400, { error: opts.postFails, code: "run_invalid" });
      const id = "feedfacecafe0001";
      st.runs.unshift(runMeta(id, { label: "From a file" }));
      return { run_id: id };
    }
    st.violations.push(`unexpected POST ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  return { st, api: { base: "/t/fake/", url: (p) => `/t/fake/${p}`, getJson, putJson, postJson, getBin: async (p) => { st.violations.push(`unexpected BIN ${p}`); throw new a.ApiError("unexpected", 404); } } };
}

// ================================================================= the page: the tab next to the real annotation store

class Clock extends EventTarget {
  constructor(duration) { super(); this.t = 0; this.duration = duration; }
  seek(t, source) { this.t = Math.min(this.duration, Math.max(0, t)); this.dispatchEvent(new CustomEvent("seek", { detail: { t: this.t, source } })); }
}
class View extends EventTarget {
  constructor(duration) { super(); this.t0 = 0; this.t1 = duration; }
}
const pad = (n, w = 2) => String(n).padStart(w, "0");
const FMT = {
  video: (ms) => `${pad(Math.floor(ms / 60000))}:${pad(Math.floor(ms / 1000) % 60)}.${pad(Math.floor(ms % 1000), 3)}`,
  local: (ms) => `10:${pad(Math.floor(ms / 60000))}:${pad(Math.floor(ms / 1000) % 60)}`,
  localMs: (ms) => `10:${pad(Math.floor(ms / 60000))}:${pad(Math.floor(ms / 1000) % 60)}.${pad(Math.floor(ms % 1000), 3)}`,
};

const live = [];                                                    // everything a case made, taken down by the next case
function cleanup() {
  for (const f of live.splice(0)) { try { f(); } catch (e) { console.error(e); } }
}

/** A recording's page parts: bus, clock, view, the fake server and (unless store is false) the real annotation store. */
function makeCtx(sim, a, { features = ["stimulus", "metrics"], store = true, scene = true } = {}) {
  const bus = new EventTarget();
  const events = [];
  for (const name of ["status", "annotations:changed", "annotations:import", "select"]) bus.addEventListener(name, (e) => events.push({ name, detail: e.detail }));
  const session = { rid: RID, duration_ms: DURATION_MS, features, label: "P01 - made up" };
  const clock = new Clock(DURATION_MS);
  clock.t = 100000;                                                 // far from the frame that the scene shows: a mark must never be taken from the clock
  const ctx = { session, bus, api: sim.api, clock, view: new View(DURATION_MS), fmt: FMT, data: { world: WORLD }, events };
  if (scene) ctx.scene = { frameMs: () => sim.st.sceneMs };
  if (store) ctx.store = A.createStore(ctx, { debounceMs: 5, retryMs: 50 });
  live.push(() => { if (ctx.store) ctx.store.destroy(); });
  return ctx;
}

/** The tab, mounted in a box as wide as the drawer of a small laptop window (393 px). */
async function mountTab(sim, opts = {}) {
  const a = await api();
  const ctx = makeCtx(sim, a, opts);
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = `${opts.width ?? 393}px`;
  host.style.background = "var(--bg, #fff)";
  document.body.append(host);
  const handle = S.mount(host, ctx, { answerWaitMs: 40, readyWaitMs: opts.readyWaitMs ?? 300 });
  live.push(() => { handle.destroy(); host.remove(); });
  const q = (sel) => host.querySelector(sel);
  const qa = (sel) => [...host.querySelectorAll(sel)];
  const t = {
    host, ctx, handle, sim, bus: ctx.bus, store: ctx.store, q, qa, events: ctx.events,
    text: (sel) => (sel ? (q(sel) ? q(sel).textContent : null) : host.textContent),
    click(x) { const e = typeof x === "string" ? q(x) : x; if (!e) throw new Error(`nothing to click: ${x}`); e.click(); },
    byText(sel, text) { const e = qa(sel).find((n) => n.textContent.trim() === text); if (!e) throw new Error(`no ${sel} with the text "${text}"; there are ${qa(sel).map((n) => n.textContent.trim()).join(" | ")}`); return e; },
    tick(e, on) { e.checked = on; e.dispatchEvent(new Event("change", { bubbles: true })); },
    shown: () => collect(host),
    async ready() {
      if (ctx.store) await until(() => ctx.store.loaded, 3000, "the annotations did not load");
      await until(() => q(".st-unavailable") || (q(".st-status") && ["ready", "error"].includes(q(".st-status").dataset.state)), 3000, "the tab did not show its list");
      await sleep(30);
      return t;
    },
    async chooseRun(id) { t.click(`[data-run="${id}"]`); await until(() => /The presenter's window/.test(q(".st-summary") ? q(".st-summary").textContent : ""), 3000, "no summary"); await sleep(20); },
    basisInput: (v) => q(`input[type=radio][value=${v}]`),
    addButton: () => t.byText("button", "Add to timeline"),
    removeButton: () => t.byText("button", "Remove from timeline"),
    confirmTick: () => q(".st-confirm input[type=checkbox]"),
    ids: () => (ctx.store ? ctx.store.items().map((i) => i.id) : []),
    stimIds: () => (ctx.store ? ctx.store.items().filter((i) => i.id.startsWith("stim-")).map((i) => i.id) : []),
  };
  return t;
}

// ================================================================= PURE

add("pure: the id prefix of a run, the frame of a stamp, the marks the server works out (frames 0, 33.3, 66.7, 100.0 with frame 2 marked give 50.0: gazewake/stimulus.py), the sentences of the server", () => {
  eq(S.groupOf(RUN_A), GROUP_A, "the prefix is stim- and the first 8 digits of the id");
  eq(S.groupOf("A1B2C3D4E5F60718"), null, "an id with capitals is no run id");
  eq(S.groupOf("short"), null, "a short id is no run id");
  eq(S.readAnchor({ flash: "start", t_ms: 50, interval_ms: 33.4, frame: 2, version: 1 }), { flash: "start", t_ms: 50, interval_ms: 33.4, frame: 2 }, "the mark as the server sends it (from [0, 33.3, 66.7, 100.0], frame 2)");
  eq([S.readAnchor({ flash: "middle", t_ms: 1, frame: 1 }), S.readAnchor({ flash: "end", t_ms: "1", frame: 1 }), S.readAnchor({ flash: "end", t_ms: 1, frame: 1.5 }), S.readAnchor(null)], [null, null, null, null], "a mark that is not one");
  eq(S.readNotes({ notes: ["a", "", 5, "b"] }), ["a", "b"], "the server's sentences, only the texts");
  eq([S.frameIndexOf(WORLD, 6040), S.frameIndexOf(WORLD, 6039.9999), S.frameIndexOf(WORLD, 0), S.frameIndexOf(WORLD, 1e9), S.frameIndexOf(new Float64Array(0), 5), S.frameIndexOf(WORLD, NaN)], [151, 150, 0, 3000, -1, -1],
    "the frame whose stamp is the time (6,039.9999 is still frame 150)");
  eq([S.whenText("2026-05-28T10:00:00Z"), S.whenText("2026-05-28T10:00Z"), S.whenText(""), S.whenText(5)], ["2026-05-28 10:00:00 UTC", "2026-05-28 10:00 UTC", "", ""], "the time of a run");
});

add("pure: the readers keep what the page needs and drop what is damaged (a run without a 16-digit id, an unknown flag, a mark without a frame)", () => {
  const runs = S.readRuns({ runs: [runMeta(RUN_A), { run_id: "xyz", label: "bad" }, "nope", runMeta(RUN_B, { status: "odd", flag_counts: { page_hidden: 2, made_up_flag: 4, decode_late: 0 }, flags_count: undefined })] });
  eq(runs.map((r) => r.id), [RUN_A, RUN_B], "two usable runs");
  eq([runs[1].status, runs[1].flagCounts, runs[1].flagsCount], ["running", { page_hidden: 2 }, 2], "an unknown status reads as not finished; an unknown flag and a zero count are dropped; the count is the sum of the known ones");
  eq(S.readRuns([runMeta(RUN_A)]).length, 1, "a bare list is read as well");
  eq(S.readRuns(null), [], "nothing at all");
  const link = S.readLink({ revision: 3, run_id: RUN_A, basis: "flash_anchors", anchors: [{ flash: "start", t_ms: 50, interval_ms: 33.4, frame: 2 }, { flash: "middle", t_ms: 1, frame: 1 }, { flash: "end", t_ms: "x", frame: 1 }, { flash: "end", t_ms: 9, frame: 1.5 }], rule: "nearest" });
  eq([link.revision, link.run, link.basis, link.anchors, link.rule], [3, RUN_A, "flash_anchors", [{ flash: "start", t_ms: 50, interval_ms: 33.4, frame: 2 }], "nearest"], "one usable mark");
  eq(S.readLink({ basis: "x", rule: "y", run_id: "no" }), { revision: null, run: "", basis: "", anchors: [], rule: "median" }, "an empty or unknown link");
  eq(S.readLink({ revision: 0, run_id: null, basis: null, rule: "median", anchors: [] }), { revision: 0, run: "", basis: "", anchors: [], rule: "median" }, "the link of a recording that has none yet (nulls)");
  const damaged = S.readRuns({ runs: [runMeta(RUN_A, { ok: false, problem: "This log is damaged." })] });
  eq([damaged[0].ok, damaged[0].problem], [false, "This log is damaged."], "a run whose log cannot be read keeps the server's reason");
  const pv = S.readPreview(previewOf({ basis: "flash_anchors", anchors: [1, 2], confirmed: false, run: RUN_A }));
  eq([pv.count, pv.nShown, pv.outside, pv.known.length, pv.unmeasured.length, pv.items.length, pv.group, pv.needsConfirmation], [5, 7, { total: 2, before: 1, after: 1, straddling: 0 }, 2, 3, 5, GROUP_A, false], "the preview of two marks");
  eq(S.readPreview({ basis: "nope" }), null, "an unknown basis is no preview");
  const whole = S.readRun(runWhole(RUN_A));
  eq(whole.flagged.map((f) => `${f.id}/${f.kind}/${f.flags.join("+")}`), ["S02/text/page_hidden", "S04/image/frame_gap_gt_1p5x+page_hidden"], "the flagged stimuli, with the kind from the study");
});

add("pure: the study text is checked with the presenter's own checker and the problems are plain sentences (an empty text, a broken text, a bad item)", () => {
  eq(S.checkStudyText("").errors, ["Write or paste a study first."], "empty");
  const broken = S.checkStudyText("{ not json");
  check(!broken.ok && broken.errors.length === 1 && /^The text cannot be read as a study\. Check for a missing comma, quote or bracket/.test(broken.errors[0]), `broken text: ${broken.errors}`);
  const ok = S.checkStudyText(JSON.stringify(S.EXAMPLE_STUDY));
  check(ok.ok && ok.study.items.length === 3 && ok.errors.length === 0, "the example is a good study");
  const bad = S.checkStudyText(JSON.stringify({ items: [{ id: "A", kind: "text", text: "x" }, { id: "A", kind: "colour", colour: "red", duration_ms: 5 }] }));
  check(!bad.ok && bad.errors.length >= 3, `three problems: ${bad.errors}`);
  check(bad.errors.some((e) => /the name A is used twice/.test(e)) && bad.errors.some((e) => /written like #808080/.test(e)) && bad.errors.some((e) => /say how long it stays on screen/.test(e)), `the sentences: ${bad.errors.join(" | ")}`);
});

add("pure: which key presses belong to a field of the tab (a radio, a tick box, a field), and which still go to the player (a button, Ctrl)", () => {
  const radio = document.createElement("input"); radio.type = "radio";
  const box = document.createElement("input"); box.type = "checkbox";
  const area = document.createElement("textarea");
  const button = document.createElement("button");
  const press = (target, key, o = {}) => { const ev = new KeyboardEvent("keydown", { key, bubbles: true, ...o }); Object.defineProperty(ev, "target", { value: target }); return S.ownsKey(ev); };
  for (const k of ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "Delete", "5", "a", "G", "s"]) check(press(radio, k), `${k} on a radio belongs to the tab`);
  check(press(box, "1") && press(area, "ArrowLeft") && press(box, "a"), "a digit or a letter shortcut on a tick box, an arrow in a text box");
  for (const k of ["ArrowLeft", "ArrowRight", "5", "a", "g", "s", "Delete", "Home"]) check(!press(button, k), `${k} on a button goes on to the player (an arrow steps the video, which is how a frame is found)`);
  check(!press(radio, "z", { ctrlKey: true }) && !press(radio, "a", { ctrlKey: true }) && !press(radio, "1", { metaKey: true }) && !press(radio, "ArrowLeft", { altKey: true }), "a key with Ctrl, Meta or Alt is the browser's (Ctrl+Z still undoes in the annotation row)");
  check(!press(radio, "m") && !press(radio, "Escape") && !press(radio, "Tab") && !press(radio, " "), "M, Escape, Tab and Space are left alone");
});

add("tabs: the Stimulus tab is the eighth tab (the Live tab of the other optional feature comes after it) and exists only when the session lists the feature (the tab does not exist otherwise, so the page asks for nothing of it)", () => {
  const BUILT_IN = ["metrics", "alignment", "aoi", "stats", "clap_sync", "survey"];
  eq(TABS.map((t) => t.id), ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "stimulus", "live", "voice", "face"], "the tabs, in order");
  const entry = TABS.find((t) => t.id === "stimulus");
  eq([entry.label, entry.module, entry.feature], ["Stimulus", "./stimulus.js", "stimulus"], "its entry names the feature");
  eq(visibleTabs(TABS, { features: BUILT_IN }).map((t) => t.id), ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"], "without the feature in the session: seven tabs, no Stimulus");
  eq(visibleTabs(TABS, { features: [...BUILT_IN, "stimulus"] }).map((t) => t.id).slice(-2), ["survey", "stimulus"], "with the feature: eight tabs");
  eq(visibleTabs(TABS, { features: [...BUILT_IN, "stimulus"] }).length, 8, "eight");
  eq(visibleTabs(TABS, { features: ["stimulus"] }).map((t) => t.id), ["stimulus"], "the feature alone");
  eq(visibleTabs(TABS, {}).length, 11, "a session without a list of features shows every tab (the self-tests' stand-ins); the real server always sends one");
});

// ================================================================= the annotation row: 'annotations:import'

/** The real store with its own fake server (no tab), and the helper that asks like the tab does. */
async function storeOnly(opts = {}) {
  const sim = fakeServer(await api(), opts);
  const ctx = makeCtx(sim, await api(), { store: true });
  await until(() => ctx.store.loaded, 3000, "the annotations did not load");
  const ask = (detail) => { let answer = "no answer"; ctx.bus.dispatchEvent(new CustomEvent("annotations:import", { detail: { ...detail, done: (r) => { answer = r; } } })); return answer; };
  return { sim, ctx, store: ctx.store, ask, undoDepth: () => ctx.store.state().undo };
}
const mine = (id, t0, t1 = null, label = "mine") => ({ id, lane: "Annotation", label, t0_ms: t0, t1_ms: t1, note: "", created: "2026-05-28T20:30:00Z" });

add("import: five notes arrive under the run's prefix, with the hand-written times, and the answer says so (the first starts at 2,000 ms)", async () => {
  const s = await storeOnly({ annotations: [mine("a1", 1000), mine("a2", 50000, 60000)] });
  const before = s.ctx.events.length;
  const r = s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  eq([r.ok, r.added, r.removed, r.unchanged, r.total, r.generated, r.in_group], [true, 5, 0, false, 7, 5, 5], "the answer: 5 added to the 2 of the person, 7 in all, 5 generated");
  const stim = s.store.items().filter((i) => i.id.startsWith("stim-"));
  eq(stim.map((i) => [i.id, i.t0_ms, i.t1_ms]), [[`${GROUP_A}002`, 2000, 3500], [`${GROUP_A}003`, 4000, 4500], [`${GROUP_A}004`, 5000, 7000], [`${GROUP_A}005`, 8000, 9500], [`${GROUP_A}006`, 10000, 10500]], "the ids and the times as written");
  eq(s.store.items().map((i) => i.id), ["a1", `${GROUP_A}002`, `${GROUP_A}003`, `${GROUP_A}004`, `${GROUP_A}005`, `${GROUP_A}006`, "a2"], "in time order, between the person's own notes");
  check(stim.every((i) => i.lane === "Stimulus" && /^Time basis: PC clock assumed equal to the eye-tracker clock, not measured\./.test(i.note) && typeof i.created === "string" && i.created.length > 10), "every note has the lane, its basis first, and a time of creation");
  eq(s.ctx.events.slice(before).filter((e) => e.name === "annotations:changed").length, 1, "one 'annotations:changed' for the whole import");
  eq(s.store.state().undo, 1, "one undo step for five notes");
});

add("import: one undo takes the whole group away and leaves the person's notes; redo puts it back; the saved list on the server follows", async () => {
  const s = await storeOnly({ annotations: [mine("a1", 1000)] });
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  eq(s.store.items().length, 6, "1 + 5");
  check(s.store.undo(), "one undo");
  eq(s.store.items().map((i) => i.id), ["a1"], "the group is gone, the person's note stays");
  eq(s.store.state().undo, 0, "no undo step is left over: the import was one step");
  check(s.store.redo(), "redo");
  eq(s.store.items().length, 6, "back again");
  await until(() => s.sim.st.annWrites.length >= 1 && s.store.state().status.state === "saved", 3000, "the list was not saved");
  const saved = s.sim.st.ann.items.map((i) => i.id);
  eq(saved.filter((id) => id.startsWith(GROUP_A)).length, 5, "five generated notes were saved with the rest");
  eq(s.sim.st.violations, [], "nothing unexpected asked");
});

add("import: asking again replaces the group by its prefix and keeps the count; a changed time is replaced; the same content is no change and no undo step", async () => {
  const s = await storeOnly({ annotations: [mine("a1", 1000)] });
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  const again = s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  eq([again.ok, again.added, again.removed, again.unchanged, again.in_group], [true, 0, 0, true, 5], "the same notes: nothing changed");
  eq(s.store.state().undo, 1, "and no second undo step");
  const moved = s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 20, "flash anchors, spread 2.0 ms") });
  eq([moved.ok, moved.added, moved.removed, moved.unchanged, moved.in_group, moved.total], [true, 5, 5, false, 5, 6], "a new offset: 5 replace 5, the count stays 5, the total stays 6");
  eq(s.store.items().filter((i) => i.id.startsWith(GROUP_A)).map((i) => i.t0_ms), [2020, 4020, 5020, 8020, 10020], "each start moved by the 20 ms the fake offset says");
  check(s.store.items().every((i) => !i.id.startsWith(GROUP_A) || /^Time basis: flash anchors, spread 2\.0 ms\./.test(i.note)), "the notes carry the new basis");
  eq(s.store.state().undo, 2, "the replacement is one more step");
  s.store.undo();
  eq(s.store.items().filter((i) => i.id.startsWith(GROUP_A)).map((i) => i.t0_ms), [2000, 4000, 5000, 8000, 10000], "one undo brings the first version back");
  const fewer = s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT).slice(0, 3) });
  eq([fewer.added, fewer.removed, fewer.in_group], [3, 5, 3], "a shorter run replaces the longer: no old note is left behind");
  const other = s.ask({ group: GROUP_B, items: itemsOf(GROUP_B, 0, BASIS_WALL_TEXT) });
  eq([other.ok, other.in_group, other.generated, other.total], [true, 5, 8, 9], "another run's notes live beside the first run's");
  const groups = s.ask({ report: true }).groups;
  eq(Object.keys(groups).sort().map((k) => [k, groups[k]]), [[GROUP_B, 5], [GROUP_A, 3]].sort((x, y) => (x[0] < y[0] ? -1 : 1)), "the report counts them by run");
});

add("import: a note that was edited by hand is replaced when the run is added again (the tab says so in advance)", async () => {
  const s = await storeOnly();
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  s.store.update(`${GROUP_A}003`, { label: "my own words" });
  eq(s.store.get(`${GROUP_A}003`).label, "my own words", "the person changed a label");
  const r = s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  eq([r.ok, r.unchanged, r.added, r.removed], [true, false, 5, 5], "an edited note is a difference");
  eq(s.store.get(`${GROUP_A}003`).label, "S03 (colour)", "the generated words are back");
});

add("import: 'Remove from timeline' (group stim- with no notes) clears every run's notes, leaves the person's own, and is one undo step", async () => {
  const s = await storeOnly({ annotations: [mine("a1", 1000), mine("stimulating-note", 2000, null, "a note of mine whose id begins like a word")] });
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  s.ask({ group: GROUP_B, items: itemsOf(GROUP_B, 0, BASIS_WALL_TEXT) });
  eq(s.store.items().length, 12, "2 + 5 + 5");
  const depth = s.undoDepth();
  const r = s.ask({ group: "stim-", items: [] });
  eq([r.ok, r.removed, r.added, r.total, r.generated], [true, 10, 0, 2, 0], "ten removed, two left");
  eq(s.store.items().map((i) => i.id).sort(), ["a1", "stimulating-note"], "the person's notes stay, also the one whose id starts with the letters 'stim' but not with 'stim-<8 digits>-'");
  eq(s.undoDepth(), depth + 1, "one undo step");
  s.store.undo();
  eq(s.store.items().length, 12, "one undo brings both runs back");
  const none = s.ask({ group: "stim-", items: [] });
  eq([none.ok, none.removed], [true, 10], "(removed again)");
  const nothing = s.ask({ group: "stim-", items: [] });
  eq([nothing.ok, nothing.removed, nothing.unchanged, s.undoDepth()], [true, 0, true, depth + 1], "with nothing left to remove nothing changes and no step is added");
});

add("import: more than 300 notes at once is refused in plain words, with the old group still in place; exactly 300 is accepted", async () => {
  const s = await storeOnly();
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  const r = s.ask({ group: GROUP_A, items: manyItems(GROUP_A, 301) });
  eq(r, { ok: false, code: "too_many_notes", error: TOO_MANY_301 }, "the sentence of gazewake/stimulus.py, word for word");
  eq(s.store.items().length, 5, "nothing was changed: the five notes of the first answer are still there");
  const fine = s.ask({ group: GROUP_A, items: manyItems(GROUP_A, 300) });
  eq([fine.ok, fine.added, fine.removed, fine.in_group], [true, 300, 5, 300], "300 are fine");
  s.store.undo();
  eq(s.store.items().length, 5, "and one undo gives the five back");
});

add("import: the recording keeps at most 1,000 notes in all; the sentence names the size the timeline would reach; the old group's notes do not count against the new ones", async () => {
  const mineMany = Array.from({ length: 800 }, (_, i) => mine(`m${i}`, (i * 100) % DURATION_MS));
  const s = await storeOnly({ annotations: mineMany });
  eq(s.store.items().length, 800, "800 notes of the person");
  const ok = s.ask({ group: GROUP_A, items: manyItems(GROUP_A, 200) });
  eq([ok.ok, ok.total], [true, 1000], "800 + 200 = 1,000 is allowed");
  const over = s.ask({ group: GROUP_B, items: manyItems(GROUP_B, 1) });
  eq(over, { ok: false, code: "timeline_full", error: "The timeline would then hold 1,001 notes; GazeWake keeps at most 1,000 on a recording when stimuli are added. Delete some notes first. Nothing was added." }, "1,001 refused in the server's words");
  eq(s.store.items().length, 1000, "nothing was added");
  const swap = s.ask({ group: GROUP_A, items: manyItems(GROUP_A, 150) });
  eq([swap.ok, swap.total], [true, 950], "the group's own 200 are taken out first: 800 + 150 = 950");
  const gone = s.ask({ group: "stim-", items: [] });
  eq(gone.ok, true, "removing is never refused for size");
});

add("import: a request that is wrong in any way changes nothing and says why (group, list, id, duplicate, time, outside the recording, not loaded)", async () => {
  const s = await storeOnly({ annotations: [mine("a1", 1000)] });
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  const snapshot = JSON.stringify(s.store.items());
  const depth = s.undoDepth();
  const good = itemsOf(GROUP_A, 0, BASIS_WALL_TEXT);
  const cases = [
    ["a group without the shape", { group: "stim-xyz", items: [] }, "bad_group"],
    ["a group with capitals", { group: "stim-A1B2C3D4-", items: good }, "bad_group"],
    ["no group", { items: good }, "bad_group"],
    ["the clear-all group with notes", { group: "stim-", items: good }, "bad_group"],
    ["no list", { group: GROUP_A, items: "x" }, "bad_request"],
    ["a note under another run's prefix", { group: GROUP_A, items: [{ ...good[0], id: `${GROUP_B}002` }] }, "bad_item"],
    ["the same id twice", { group: GROUP_A, items: [good[0], good[0]] }, "bad_item"],
    ["a note without an end", { group: GROUP_A, items: [{ ...good[0], t1_ms: null }] }, "bad_item"],
    ["an end before the start", { group: GROUP_A, items: [{ ...good[0], t0_ms: 5000, t1_ms: 4000 }] }, "bad_item"],
    ["a label that is too long", { group: GROUP_A, items: [{ ...good[0], label: "x".repeat(201) }] }, "bad_item"],
    ["a note that starts before the recording", { group: GROUP_A, items: [{ ...good[0], t0_ms: -1 }] }, "outside_recording"],
    ["a note that ends after the recording", { group: GROUP_A, items: [{ ...good[0], t1_ms: DURATION_MS + 1 }] }, "outside_recording"],
  ];
  for (const [what, detail, code] of cases) {
    const r = s.ask(detail);
    check(r && r.ok === false && r.code === code && typeof r.error === "string" && /\.$/.test(r.error), `${what}: ${JSON.stringify(r)}`);
    check(/nothing was (?:changed|added)/i.test(r.error) || /Nothing was/.test(r.error), `${what}: the sentence says that nothing was changed: ${r.error}`);
    eq(JSON.stringify(s.store.items()), snapshot, `${what}: the list is unchanged`);
  }
  eq(s.undoDepth(), depth, "and no undo step was made");
  // a store whose annotations could not be loaded
  const sim2 = fakeServer(await api());
  sim2.st.ann.failGet = true;
  const ctx2 = makeCtx({ st: sim2.st, api: { ...sim2.api, getJson: async () => { throw new Error("The server did not answer."); } } }, await api(), { store: true });
  await sleep(40);
  let answer = null;
  ctx2.bus.dispatchEvent(new CustomEvent("annotations:import", { detail: { group: GROUP_A, items: good, done: (x) => { answer = x; } } }));
  eq([answer && answer.ok, answer && answer.code], [false, "not_loaded"], "an annotation row that has not loaded the saved notes refuses");
  check(/not loaded yet, so nothing was changed/.test(answer.error), `its sentence: ${answer.error}`);
});

add("import: the edges of the recording are inside it (a note from 0 ms, a note that ends exactly at the length, one that fills the whole recording are accepted; one more millisecond is not)", async () => {
  const s = await storeOnly();
  const good = itemsOf(GROUP_A, 0, BASIS_WALL_TEXT);
  for (const [what, t0, t1] of [["from the first millisecond", 0, 1000], ["to the last millisecond", DURATION_MS - 500, DURATION_MS], ["the whole recording", 0, DURATION_MS]]) {
    const r = s.ask({ group: GROUP_A, items: [{ ...good[0], t0_ms: t0, t1_ms: t1 }] });
    check(r && r.ok === true, `${what}: ${JSON.stringify(r)}`);
    const kept = s.store.items().filter((i) => i.id === good[0].id);
    eq(kept.map((i) => [i.t0_ms, i.t1_ms]), [[t0, t1]], `${what}: the note is on the timeline with exactly these times`);
  }
  const over = s.ask({ group: GROUP_A, items: [{ ...good[0], t0_ms: 0, t1_ms: DURATION_MS + 1 }] });
  eq([over.ok, over.code], [false, "outside_recording"], "one millisecond more is outside");
  eq(s.store.items().filter((i) => i.id === good[0].id).map((i) => [i.t0_ms, i.t1_ms]), [[0, DURATION_MS]], "and the refusal left the whole-recording note as it was");
});

add("import: nobody answers when the annotation row is not mounted (the store is gone): done is never called", async () => {
  const s = await storeOnly();
  s.store.destroy();
  eq(s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) }), "no answer", "a destroyed store has left the bus: the sender must say so itself");
  eq(s.ask({ report: true }), "no answer", "also for the question what is on the timeline");
});

add("import: the 'report' question changes nothing and counts the notes by run (a late tab learns what is already on the timeline)", async () => {
  const s = await storeOnly({ annotations: [mine("a1", 1000)] });
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  const depth = s.undoDepth();
  eq(s.ask({ report: true }), { ok: true, total: 6, generated: 5, groups: { [GROUP_A]: 5 } }, "the report");
  eq(s.undoDepth(), depth, "no undo step");
});

add("import: the generated notes are drawn with their own class, without grips, and are not moved or stretched by dragging (the notes made by hand still are)", async () => {
  const a = await api();
  const sim = fakeServer(a, { annotations: [mine("a1", 20000, 30000, "by hand")] });
  const ctx = makeCtx(sim, a, { store: true });
  await until(() => ctx.store.loaded, 3000, "load");
  const panel = document.createElement("div");
  panel.className = "gw-panel";
  panel.style.width = "1000px";
  const lanes = document.createElement("div");
  lanes.className = "gw-lanes";
  lanes.style.setProperty("--gw-label-w", "150px");
  lanes.style.setProperty("--gw-lane-h", "40px");
  lanes.style.setProperty("--gw-pad-r", "8px");
  const row = document.createElement("div");
  row.className = "gw-lane gw-lane-ann";
  lanes.append(row);
  panel.append(lanes);
  document.body.append(panel);
  const lane = A.mount(row, ctx, { store: ctx.store });
  live.push(() => { lane.destroy(); panel.remove(); });
  ctx.view.t0 = 0; ctx.view.t1 = 60000;
  ctx.view.dispatchEvent(new CustomEvent("view"));
  let answer;
  ctx.bus.dispatchEvent(new CustomEvent("annotations:import", { detail: { group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT), done: (r) => { answer = r; } } }));
  eq(answer.ok, true, "imported");
  await nextFrame(); await nextFrame();
  const els = lane.probe.items;
  const gen = els.get(`${GROUP_A}004`), hand = els.get("a1");
  check(gen && hand, "both notes are drawn");
  check(gen.classList.contains("gw-ann-generated") && !hand.classList.contains("gw-ann-generated"), "the class is on the generated note only");
  eq([gen.querySelectorAll(".gw-ann-grip").length, hand.querySelectorAll(".gw-ann-grip").length], [0, 2], "no grips on the generated note, two on the note made by hand");
  check(/Made by the Stimulus tab/.test(gen.title) && /Annotation made by the Stimulus tab/.test(gen.getAttribute("aria-label")), "the title and the spoken label say where it came from");
  check([...document.querySelectorAll('link[rel~="stylesheet"]')].some((l) => /css\/stimulus\.css$/.test(l.href)), "the style sheet of the look is linked when the first generated note is drawn");
  const plot = lane.probe.plot;
  const r = plot.getBoundingClientRect();
  const ptr = (type, node, x, y) => node.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons: type === "pointerup" ? 0 : 1, pointerId: 7, pointerType: "mouse", isPrimary: true }));
  const drag = async (el, dx) => {
    const b = el.getBoundingClientRect();
    const x = b.left + b.width / 2, y = b.top + b.height / 2;
    ptr("pointerdown", el, x, y); ptr("pointermove", plot, x + dx / 2, y); ptr("pointermove", plot, x + dx, y); ptr("pointerup", plot, x + dx, y);
    await nextFrame();
  };
  const depth = ctx.store.state().undo;
  const t0 = ctx.store.get(`${GROUP_A}004`).t0_ms;
  await drag(gen, 120);
  eq([ctx.store.get(`${GROUP_A}004`).t0_ms, ctx.store.get(`${GROUP_A}004`).t1_ms, ctx.store.state().undo], [t0, 7000, depth], "dragging the generated note changed nothing and made no undo step");
  eq(ctx.store.selectedId, `${GROUP_A}004`, "but it is selected by the click");
  await drag(hand, 100);
  check(ctx.store.get("a1").t0_ms !== 20000 && ctx.store.state().undo === depth + 1, "the same drag moves a note made by hand (one undo step)");
  // the resize zone at the edge of the generated note does nothing either
  const b = gen.getBoundingClientRect();
  ptr("pointerdown", gen, b.right - 2, b.top + b.height / 2); ptr("pointermove", plot, b.right + 60, b.top + b.height / 2); ptr("pointerup", plot, b.right + 60, b.top + b.height / 2);
  await nextFrame();
  eq(ctx.store.get(`${GROUP_A}004`).t1_ms, 7000, "the edge of a generated note cannot be pulled");
  void r;
  collect(panel);
});

add("import: a generated note can still be edited in its text and deleted by hand (Delete), and the lane's keys stay as they were", async () => {
  const s = await storeOnly();
  s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) });
  const upd = s.store.update(`${GROUP_A}002`, { note: "my remark" });
  eq(upd.note, "my remark", "its note can be changed");
  check(s.store.remove(`${GROUP_A}005`), "and it can be deleted");
  eq(s.ask({ report: true }).groups, { [GROUP_A]: 4 }, "four are left");
  eq(s.ask({ group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT) }).added, 5, "adding the run again puts all five back");
});

// ================================================================= the tab against the fake server

add("tab: without the feature in the session the tab says so in one sentence and asks for nothing: no request, no style sheet", async () => {
  const sim = fakeServer(await api());
  for (const l of [...document.querySelectorAll('link[rel~="stylesheet"]')]) if (/css\/stimulus\.css$/.test(l.href)) l.remove();          // an earlier case may have linked it
  const links0 = document.querySelectorAll('link[rel~="stylesheet"]').length;
  const t = await mountTab(sim, { features: ["metrics"], store: false });
  eq(t.text(), S.TEXT.unavailable, "the sentence");
  eq(sim.st.calls, [], "no request");
  eq(document.querySelectorAll('link[rel~="stylesheet"]').length, links0, "no style sheet was linked");
  const none = await mountTab(fakeServer(await api()), { features: null, store: false });
  eq(none.text(), S.TEXT.unavailable, "a session without a list of features is not enough either: the tab never guesses that the part exists");
  collect(t.host);
});

add("tab: a calm empty state, then the runs; nothing is written to the server or the timeline by looking (no PUT, no POST, no import)", async () => {
  const sim = fakeServer(await api(), { runs: [] });
  const t = await mountTab(sim);
  await t.ready();
  check(t.q(".st-empty") && /No run yet/.test(t.text(".st-empty")), "the empty state is shown");
  check(/appears here after the presenter has shown a study/.test(t.text(".st-empty")), "and says what to do");
  check(["Open the presenter", "Timing check ...", "Open a saved run file", "Add to timeline", "Remove from timeline"].every((l) => t.qa("button").some((b) => b.textContent.trim() === l)), "the buttons are there");
  eq(t.qa("button").filter((b) => b.textContent.trim() === "Add to timeline").map((b) => b.disabled), [true], "Add is off without a run");
  eq(t.qa("button").filter((b) => b.textContent.trim() === "Remove from timeline").map((b) => b.disabled), [true], "Remove is off while nothing is on the timeline");
  eq(sim.st.calls.filter((c) => c.m !== "GET").length, 0, "nothing but reads");
  eq(t.events.filter((e) => e.name === "annotations:import" && !e.detail.report).length, 0, "no import was asked for, only the report of what is there");
  eq(sim.st.violations, [], "nothing unexpected");
  eq(sim.st.calls.map((c) => c.path).filter((p) => /annotations$/.test(p)).length, 1, "the annotation row read its list once");
  t.shown();
  check(/callbacks logged, gaps flagged/.test(t.text()) && /does not say when light left the screen/.test(t.text()), "the honest wording of the log is on the tab");
  check(/does not show where a person looked/.test(t.text()), "and what the tab cannot show");
});

add("tab: the saved runs are listed with their facts; choosing one shows its summary: the flags in plain words, the display facts, the two downloads", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim);
  await t.ready();
  eq(t.qa(".st-run").length, 2, "two runs");
  const first = t.qa(".st-runbtn")[0].textContent;
  check(/P01/.test(first) && /Example study \(made-up\)/.test(first) && /finished/.test(first) && /7 of 7 stimuli shown/.test(first) && /2026-05-28 10:00:00 UTC/.test(first) && /2 flags/.test(first), `the first run: ${first}`);
  check(/P02/.test(t.qa(".st-runbtn")[1].textContent) && !/flag/.test(t.qa(".st-runbtn")[1].textContent), "the second run has no flags");
  check(t.qa(".st-runbtn").every((b) => b.getAttribute("aria-pressed") === "false"), "none is chosen yet");
  eq(t.q(".st-facts"), null, "no summary before a choice");
  await t.chooseRun(RUN_A);
  eq(t.q(`[data-run="${RUN_A}"]`).getAttribute("aria-pressed"), "true", "the choice is marked");
  const facts = t.text(".st-summary");
  check(/Largest gap between callbacks\s*52\.3 ms/.test(facts) || /52\.3 ms/.test(facts), "the largest gap");
  check(/2 flags from the page\. A flag says that something looked different from the plan; it does not say what the person saw\./.test(facts), `the flag sentence: ${facts.slice(0, 300)}`);
  check(/1 stimulus: the page was hidden\./.test(facts) && /1 stimulus: a gap between callbacks of more than one and a half refreshes\./.test(facts), "each flag in the words of the notes on the timeline (what the callbacks did, nothing about the screen or the person)");
  check(!/\b(person may|screen may|so the)\b/.test(facts.replace("it does not say what the person saw", "")), "and no flag says what the screen showed or what the person saw");
  check(/Window\s*1920 x 1080 px/.test(facts) && /Display scaling\s*1\.25/.test(facts) && /Full screen\s*yes/.test(facts) && /Browser\s*Edge 130/.test(facts) && /Refresh interval \(estimated\)\s*16\.67 ms/.test(facts), "the display facts of the presenter's window");
  check(/S02 \(text\): the page was hidden\./.test(facts) && /S04 \(image\): a gap between callbacks of more than one and a half refreshes, the page was hidden\./.test(facts) && !/S05/.test(facts), "the stimuli that carry a flag, with their kind (S05 has none)");
  const links = t.qa("a.st-link");
  eq(links.map((l) => [l.textContent, l.getAttribute("href")]), [["Download log.csv", `/t/fake/api/stimulus/runs/${RUN_A}/log.csv`], ["Download signal.csv", `/t/fake/api/stimulus/runs/${RUN_A}/signal.csv`]], "the two downloads are plain links");
  eq(sim.st.linkWrites.map((w) => [w.run_id, w.basis]), [[RUN_A, "wall_clock"]], "the choice of the run was kept with the recording (one write, with the revision the server gave)");
  t.shown();
});

add("tab: a failed list gives one plain sentence and 'Try again'; a damaged run file in the list is skipped", async () => {
  const a = await api();
  const sim = fakeServer(a, { failRuns: new a.ApiError("GazeWake did not answer while loading the stimulus runs. Check that the GazeWake window is still open, then reload this page.") });
  const t = await mountTab(sim, { store: false });
  await until(() => t.q(".st-status").dataset.state === "error", 3000, "no error shown");
  check(/The saved runs could not be loaded\. GazeWake did not answer while loading the stimulus runs/.test(t.text(".st-status")), t.text(".st-status"));
  const retry = t.byText("button", "Try again");
  check(!retry.hidden, "the retry button shows");
  t.click(retry);
  await until(() => t.qa(".st-run").length === 2, 3000, "the retry did not load the runs");
  check(retry.hidden && t.q(".st-status").dataset.state === "ready", "after the retry the list is there and the button is gone");
});

add("tab: PC-clock basis: the preview names the basis, lists what was NOT measured, has no number for it, and nothing is added without the tick (no write before the button)", async () => {
  const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "no preview");
  const pv = t.text(".st-preview");
  check(pv.includes(`Time basis: ${BASIS_WALL_TEXT}.`), `the basis is the first thing: ${pv.slice(0, 120)}`);
  check(pv.includes("5 of 7 stimuli would be added to the timeline."), "the count");
  check(pv.includes("2 lie outside the recording and are left out: 1 before it, 1 after it, 0 partly inside it."), "the stimuli outside the recording are counted, not drawn");
  eq(t.qa(".st-unmeasured li").map((x) => x.textContent), [TRACKER, SCREEN], "the list of what was not measured, in the words of the server");
  eq(t.qa(".st-known li").map((x) => x.textContent), ["No part of this basis has a number."], "this basis has no number of its own");
  check(!/\d/.test(t.text(".st-known") + t.text(".st-unmeasured")), "no digit in the two lists of the PC-clock basis: it reports the unmeasured parts and never a number");
  check(!/[±]|\btotal\b|\bcombined\b|\bsum\b|\bin all\b/i.test(pv), "no summed figure anywhere");
  check(t.text(".st-preview").includes("GazeWake does not turn these into one number."), "and it says so");
  const tick = t.confirmTick();
  check(tick && !tick.checked && !t.q(".st-confirm").hidden, "the confirmation is shown, unticked");
  eq(t.text(".st-confirm"), WALL_CONFIRMATION, "the sentence of the server");
  check(t.addButton().disabled, "Add is off without the tick");
  t.addButton().click();                                              // a click on a disabled button does nothing
  await sleep(60);
  eq(t.stimIds(), [], "nothing on the timeline");
  eq(t.events.filter((e) => e.name === "annotations:import" && !e.detail.report).length, 0, "no import was even asked for");
  eq(sim.st.previews.filter((p) => p.confirmed).length, 0, "and no confirmed preview was asked for");
  eq(sim.st.annWrites.length, 0, "nothing saved");
  t.shown();
});

add("tab: after the tick, Add puts the five notes on the timeline: the ids, the hand-written times, the basis in each note, one undo; the applied state is read back from the row", async () => {
  const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "no preview");
  eq(t.text(".st-applied"), "Nothing from this run is on the timeline.", "nothing is applied");
  t.tick(t.confirmTick(), true);
  check(!t.addButton().disabled, "Add is on after the tick");
  eq(sim.st.previews.filter((p) => p.confirmed).length, 0, "ticking asks for nothing");
  const depth = t.store.state().undo;
  t.click(t.addButton());
  await until(() => t.stimIds().length === 5, 3000, "the notes did not arrive");
  eq(sim.st.previews.filter((p) => p.confirmed).map((p) => [p.run, p.basis, p.total, p.inGroup]), [[RUN_A, "wall_clock", 1, 0]], "the press asked for a preview WITH the confirmation, once, saying that the row holds 1 note and none of this run's");
  eq(t.stimIds(), [`${GROUP_A}002`, `${GROUP_A}003`, `${GROUP_A}004`, `${GROUP_A}005`, `${GROUP_A}006`], "the ids: stim-, the first 8 digits of the run, the position + 1");
  eq(t.store.items().filter((i) => i.id.startsWith("stim-")).map((i) => i.t0_ms), [2000, 4000, 5000, 8000, 10000], "the starts as written; the first is at 2,000 ms");
  eq(t.store.state().undo, depth + 1, "one undo step");
  await until(() => /On the timeline: all 5 notes of this run\./.test(t.text(".st-applied")), 3000, "the applied state did not follow");
  check(/Added 5 notes to the Annotations row\. One undo \(Ctrl\+Z\) takes them away again\./.test(t.text(".st-result")), t.text(".st-result"));
  check(t.store.items().filter((i) => i.id.startsWith("stim-")).every((i) => i.note.startsWith(`Time basis: ${BASIS_WALL_TEXT}.`)), "every note carries its basis");
  t.store.undo();
  await until(() => t.stimIds().length === 0, 2000, "undo");
  await until(() => /Nothing from this run is on the timeline\./.test(t.text(".st-applied")), 3000, "the state after the undo");
  eq(t.ids(), ["a1"], "the person's note is untouched");
  t.shown();
});

add("tab: adding again replaces the notes and keeps the count; the second press is 'already there' when nothing changed; deleting a note by hand shows as 'some of the notes'", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "no preview");
  t.tick(t.confirmTick(), true);
  t.click(t.addButton());
  await until(() => t.stimIds().length === 5, 3000, "first add");
  const depth = t.store.state().undo;
  t.click(t.addButton());
  await until(() => /already on the timeline/.test(t.text(".st-result")), 3000, "second add");
  eq([t.stimIds().length, t.store.state().undo], [5, depth], "five notes, no new undo step");
  t.store.remove(`${GROUP_A}004`);
  await until(() => /4 of the 5 notes of this run/.test(t.text(".st-applied")), 3000, "the state after a hand deletion");
  check(/Add again to replace them\./.test(t.text(".st-applied")), "and what to do");
  t.click(t.addButton());
  await until(() => t.stimIds().length === 5, 3000, "re-add");
  await until(() => /all 5 notes of this run/.test(t.text(".st-applied")), 3000, "complete again");
});

add("tab: a second run's notes live beside the first; Remove from timeline clears every run's notes (one undo) and says how many", async () => {
  const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
  const t = await mountTab(sim);
  await t.ready();
  for (const id of [RUN_A, RUN_B]) {
    await t.chooseRun(id);
    await until(() => t.q(".st-confirm") && t.q(".st-counts"), 3000, "preview");
    t.tick(t.confirmTick(), true);
    t.click(t.addButton());
    await until(() => t.stimIds().filter((i) => i.startsWith(`stim-${id.slice(0, 8)}-`)).length === 5, 3000, `the notes of ${id}`);
  }
  eq(t.stimIds().length, 10, "ten generated notes");
  await until(() => /Notes of other runs on the timeline: 5\./.test(t.text(".st-applied")), 3000, "other runs are counted");
  const depth = t.store.state().undo;
  t.click(t.removeButton());
  await until(() => t.stimIds().length === 0, 3000, "removal");
  check(/Removed 10 notes that this tab had made\. One undo \(Ctrl\+Z\) brings them back\./.test(t.text(".st-result")), t.text(".st-result"));
  eq([t.ids(), t.store.state().undo], [["a1"], depth + 1], "only the person's note is left; one undo step");
  await until(() => t.removeButton().disabled, 2000, "Remove is off again");
  t.store.undo();
  await until(() => t.stimIds().length === 10, 2000, "undo brings both back");
  await until(() => !t.removeButton().disabled, 2000, "Remove is on again");
});

add("tab: the tick belongs to one run and one basis: changing either clears it; Add reads the tick at the moment of the press", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "preview");
  t.tick(t.confirmTick(), true);
  await t.chooseRun(RUN_B);
  check(!t.confirmTick().checked && t.addButton().disabled, "another run: the tick is gone and Add is off");
  t.tick(t.confirmTick(), true);
  const flash = t.basisInput("flash_anchors");
  flash.checked = true; flash.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => t.q(".st-marks") && !t.q(".st-marks").hidden, 2000, "the marks panel");
  const wall = t.basisInput("wall_clock");
  wall.checked = true; wall.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => !t.q(".st-confirm").hidden, 2000, "back to the PC clock");
  check(!t.confirmTick().checked, "back on the PC clock the tick is not there any more");
  await until(() => t.q(".st-counts"), 3000, "preview");
  // the tick is unticked between the preview and the press: the press sends nothing
  t.tick(t.confirmTick(), true);
  const add = t.addButton();
  t.confirmTick().checked = false;                                 // without a change event: only the state at the press counts
  add.click();
  await sleep(120);
  eq(t.stimIds(), [], "unticked at the press: nothing was added");
  eq(sim.st.previews.filter((p) => p.confirmed).length, 0, "and no confirmed preview was asked for");
  check(/Tick the sentence above first: nothing was written\./.test(t.text(".st-result")), t.text(".st-result"));
});

add("tab: flash basis: a mark takes the frame that is SHOWING (not the clock), is the middle between it and the frame before, and is kept with the recording; the preview follows", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  const flash = t.basisInput("flash_anchors");
  flash.checked = true; flash.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => t.q(".st-marks") && !t.q(".st-marks").hidden, 2000, "the marks panel");
  check(/Mark the flash in the scene video first\./.test(t.text(".st-preview")), "without a mark the preview says what to do, and asks for nothing");
  eq(sim.st.previews.filter((p) => p.basis === "flash_anchors").length, 0, "no preview request without a mark");
  check(t.addButton().disabled, "Add is off");
  eq(t.ctx.clock.t, 100000, "the clock stands at 100,000 ms");
  sim.st.sceneMs = 6040;                                              // the picture that shows is frame 151 (151 x 40 ms)
  t.click(t.byText("button", "This frame shows the start flash"));
  await until(() => t.qa(".st-mark").length === 1, 3000, "the mark");
  eq(sim.st.anchorsAsked, [{ flash: "start", frame: 151 }], "the server was asked for frame 151 (the picture that shows), not for the frame at the clock (100,000 ms is frame 2500)");
  eq(t.text(".st-marklist"), "Start flash: frame 151, 6020.0 ms into the video (one frame is 40.0 ms)Remove this mark", "frames 150 and 151 are at 6,000 and 6,040 ms: the middle is 6,020 ms, one frame is 40 ms");
  await until(() => sim.st.link.anchors.length === 1, 3000, "the mark was not kept");
  eq(sim.st.linkWrites[sim.st.linkWrites.length - 1].anchors, [{ flash: "start", t_ms: 6020, interval_ms: 40, frame: 151 }], "the saved mark");
  await until(() => t.q(".st-counts"), 3000, "the preview");
  const asked = sim.st.previews.filter((p) => p.basis === "flash_anchors");
  eq(asked.map((p) => p.confirmed), [false], "the preview of the flash basis asks for no confirmation");
  const pv = t.text(".st-preview");
  check(pv.includes("Time basis: flash anchors, one anchor, spread not known."), `the basis of one mark: ${pv.slice(0, 100)}`);
  eq(t.qa(".st-known li").map((x) => x.textContent), ["the interval between the video frames at the marked frames (the flash happened somewhere between two frames): 40.0 ms"], "the one known part, by itself");
  eq(t.qa(".st-unmeasured li").length, 4, "four parts were not measured");
  check(!t.q(".st-confirm") || t.q(".st-confirm").hidden, "no tick is asked for on this basis");
  check(!t.addButton().disabled, "Add is on with one mark");
  // the second mark: the end flash, frame 2,251 at 90,040 ms
  sim.st.sceneMs = 90040;
  t.click(t.byText("button", "This frame shows the end flash"));
  await until(() => t.qa(".st-mark").length === 2, 3000, "second mark");
  eq(t.qa(".st-mark").map((x) => x.firstChild.textContent), ["Start flash: frame 151, 6020.0 ms into the video (one frame is 40.0 ms)", "End flash: frame 2251, 90020.0 ms into the video (one frame is 40.0 ms)"], "two marks, in time order");
  await until(() => /flash anchors, spread 2\.0 ms/.test(t.text(".st-preview")), 3000, "the preview of two marks");
  eq(t.qa(".st-known li").map((x) => x.textContent), ["the spread of the offsets that the flash anchors give: 2.0 ms", "the interval between the video frames at the marked frames (the flash happened somewhere between two frames): 40.0 ms"], "two known parts, each by itself");
  check(!/42\.0|42 ms|38\.0/.test(t.text(".st-preview")), "and no sum or difference of the two (2.0 and 40.0 are never combined)");
  check(!t.q(".st-field").hidden, "the rule is offered with two marks");
  t.click(t.addButton());
  await until(() => t.stimIds().length === 5, 3000, "the notes");
  eq(t.store.items().filter((i) => i.id.startsWith("stim-")).map((i) => i.t0_ms), [2020, 4020, 5020, 8020, 10020], "the notes follow the server's answer for this basis (the fake shifts by 20 ms)");
  check(t.store.items().filter((i) => i.id.startsWith("stim-")).every((i) => i.note.startsWith("Time basis: flash anchors, spread 2.0 ms.")), "each note carries the flash basis and its spread");
  // remove the first mark
  t.click(t.qa(".st-mark button")[0]);
  await until(() => t.qa(".st-mark").length === 1, 2000, "mark removed");
  await until(() => sim.st.link.anchors.length === 1, 3000, "the removal was kept");
  eq(sim.st.link.anchors.map((x) => x.flash), ["end"], "the end mark is the one that is left");
  eq(sim.st.violations, [], "nothing unexpected");
  t.shown();
});

add("tab: a mark cannot be made from the first frame, without a picture, or for a run without a flash; the sentences say what to do", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  const flash = t.basisInput("flash_anchors");
  flash.checked = true; flash.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => !t.q(".st-marks").hidden, 2000, "marks");
  sim.st.sceneMs = 0;
  t.click(t.byText("button", "This frame shows the start flash"));
  check(t.text(".st-marks").includes("The first frame has no frame before it, so a flash cannot be placed from it. Mark a later frame."), t.text(".st-marks"));
  eq([t.qa(".st-mark").length, sim.st.anchorsAsked.length], [0, 0], "no mark was made, and the server was not even asked");
  sim.st.sceneMs = 40;
  sim.st.anchorFails = new (await api()).ApiError("The scene video needs at least two frame time stamps.", 400, { error: "The scene video needs at least two frame time stamps.", code: "anchor_invalid" });
  t.click(t.byText("button", "This frame shows the end flash"));
  await until(() => /The mark could not be made\./.test(t.text(".st-marks")), 3000, "the server's refusal is not shown");
  check(t.text(".st-marks").includes("The mark could not be made. The scene video needs at least two frame time stamps."), t.text(".st-marks"));
  eq([t.qa(".st-mark").length, sim.st.anchorsAsked.length], [0, 1], "the server was asked once, and no mark was kept");
  const none = await mountTab(fakeServer(await api()), { scene: false });
  await none.ready();
  await none.chooseRun(RUN_A);
  const f2 = none.basisInput("flash_anchors");
  f2.checked = true; f2.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => !none.q(".st-marks").hidden, 2000, "marks");
  check(none.byText("button", "This frame shows the start flash").disabled && none.byText("button", "This frame shows the end flash").disabled, "both buttons are off without a picture");
  check(/There is no video picture to read a frame from/.test(none.text(".st-marks")), "and the sentence says why");
});

add("tab: the saved choice comes back: the run, the basis and the marks of this recording are restored when the tab opens (no write on opening)", async () => {
  const sim = fakeServer(await api());
  sim.st.link = { revision: 4, run_id: RUN_B, basis: "flash_anchors", anchors: [{ flash: "start", t_ms: 6020, interval_ms: 40, frame: 151 }], rule: "nearest" };
  const t = await mountTab(sim);
  await t.ready();
  await until(() => t.q(".st-counts"), 3000, "the preview of the saved choice");
  eq(t.q(`[data-run="${RUN_B}"]`).getAttribute("aria-pressed"), "true", "the saved run is in use");
  check(t.basisInput("flash_anchors").checked && !t.basisInput("wall_clock").checked, "the saved basis");
  eq(t.qa(".st-mark").length, 1, "the saved mark");
  eq(sim.st.linkWrites.length, 0, "opening wrote nothing");
  eq(sim.st.previews.map((p) => [p.run, p.basis, p.rule, p.confirmed]), [[RUN_B, "flash_anchors", "nearest", false]], "the preview used the saved rule");
  const gone = fakeServer(await api());
  gone.st.link = { revision: 1, run_id: "1111111111111111", basis: "wall_clock", anchors: [], rule: "median" };
  const t2 = await mountTab(gone);
  await t2.ready();
  eq(t2.qa('.st-runbtn[aria-pressed="true"]').length, 0, "a saved run that is not on the list any more is not chosen");
  const no = fakeServer(await api(), { noLink: true });
  const t3 = await mountTab(no);
  await t3.ready();
  check(t3.qa(".st-run").length === 2, "a server without the saved choice still lists the runs: the choice is kept in the tab only");
});

add("tab: a run saved while the person was in the presenter's window shows up when the viewer window comes back (focus), and by the button; the chosen run stays chosen; nothing is written", async () => {
  const sim = fakeServer(await api(), { runs: [RUN_A] });
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  eq(t.qa(".st-run").length, 1, "one run");
  const writes0 = sim.st.calls.filter((c) => c.m !== "GET").length;
  sim.st.runs.unshift(runMeta(RUN_B, { label: "P02", flags_count: 0, flag_counts: {} }));
  window.dispatchEvent(new Event("focus"));
  await until(() => t.qa(".st-run").length === 2, 3000, "the new run did not appear after the window came back");
  eq(t.q('.st-runbtn[aria-pressed="true"]').dataset.run, RUN_A, "the run in use is still the one in use");
  eq(sim.st.calls.filter((c) => c.m !== "GET").length, writes0, "no write (no PUT, no POST) because of the reload");
  const reads = sim.st.calls.filter((c) => c.path === S.PATHS.runs).length;
  sim.st.runs.unshift(runMeta("0123012301230123", { label: "P03", flags_count: 0, flag_counts: {} }));
  sim.st.held.set("runs", new Promise((resolve) => setTimeout(resolve, 150)));
  window.dispatchEvent(new Event("focus")); window.dispatchEvent(new Event("focus")); document.dispatchEvent(new Event("visibilitychange"));
  await sleep(40);
  eq(sim.st.calls.filter((c) => c.path === S.PATHS.runs).length, reads + 1, "three events in a row ask once while the first answer is still on its way");
  await until(() => t.qa(".st-run").length === 3, 3000, "the third run");
  sim.st.held.delete("runs");
  // not while another tab is on the screen
  t.handle.onHide();
  sim.st.runs.unshift(runMeta("4444444444444444", { label: "P04", flags_count: 0, flag_counts: {} }));
  const n = sim.st.calls.length;
  window.dispatchEvent(new Event("focus"));
  await sleep(60);
  eq(sim.st.calls.length, n, "a tab that is not on the screen asks for nothing");
  t.handle.onShow();
  await until(() => t.qa(".st-run").length === 4, 3000, "shown again: the list is read");
  // the button, with words
  sim.st.runs.unshift(runMeta("5555555555555555", { label: "P05", flags_count: 0, flag_counts: {} }));
  t.click(t.byText("button", "Check for new runs"));
  await until(() => t.qa(".st-hint").some((h) => h.textContent === "1 new run was found and is in the list."), 3000, "the button said nothing");
  t.click(t.byText("button", "Check for new runs"));
  await until(() => t.qa(".st-hint").some((h) => h.textContent === "No new runs."), 3000, "the button did not say that there is nothing new");
  t.shown();
});

add("tab: a reload in the background that fails changes nothing on the screen (the list stays, no error line)", async () => {
  const a = await api();
  const sim = fakeServer(a, {});
  const t = await mountTab(sim, { store: false });
  await t.ready();
  eq(t.qa(".st-run").length, 2, "two runs");
  sim.st.failRuns = new a.ApiError("GazeWake did not answer while loading the stimulus runs.");
  window.dispatchEvent(new Event("focus"));
  await sleep(80);
  eq([t.qa(".st-run").length, t.q(".st-status").dataset.state, t.byText("button", "Try again").hidden], [2, "ready", true], "the list, the state line and the retry button are as they were");
});

add("tab: a run whose log cannot be read is listed with the server's reason and cannot be chosen; the sentences of the server about the list and about the saved choice are shown", async () => {
  const sim = fakeServer(await api(), { badRun: "cafe0000cafe0000", listNotes: ["GazeWake shows the newest 200 of 450 saved runs."], linkNotes: ["The saved link to a stimulus run could not be read, so the recording starts without one."] });
  const t = await mountTab(sim, { store: false });
  await t.ready();
  eq(t.qa(".st-run").length, 3, "three runs are listed");
  const bad = t.q('[data-run="cafe0000cafe0000"]');
  check(bad.disabled && /This log is damaged: a record has a time that is not a number\./.test(bad.textContent) && /Cannot be used/.test(bad.textContent), `the damaged one: ${bad.textContent}`);
  bad.click();
  await sleep(40);
  eq(t.qa('.st-runbtn[aria-pressed="true"]').length, 0, "it is not chosen");
  eq(t.qa(".st-servernotes .st-note").map((n) => n.textContent), ["GazeWake shows the newest 200 of 450 saved runs.", "The saved link to a stimulus run could not be read, so the recording starts without one."], "both sentences are shown");
  t.shown();
});

add("tab: a second window saved the choice first (409): the tab takes the revision the server names and writes its own choice once more; the fields sent are the ones the server knows", async () => {
  const sim = fakeServer(await api(), { link409: 1 });
  const t = await mountTab(sim, { store: false });
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => sim.st.linkWrites.length === 1, 3000, "the choice was not kept after the conflict");
  eq([sim.st.linkWrites[0].run_id, sim.st.linkWrites[0].revision, sim.st.link.revision], [RUN_A, 5, 6], "the second try carried the revision of the 409 (5) and the server is now at 6");
  eq(Object.keys(sim.st.linkWrites[0]).sort(), ["anchors", "basis", "revision", "rule", "run_id"], "exactly the fields of the server");
  eq(sim.st.violations, [], "nothing unexpected");
  const fails = fakeServer(await api(), { linkFails: true });
  const t2 = await mountTab(fails, { store: false });
  await t2.ready();
  await t2.chooseRun(RUN_A);
  await until(() => t2.events.some((e) => e.name === "status" && /could not be kept for this recording; it stays in this tab/.test(e.detail.text)), 3000, "no sentence about the choice that was not kept");
  await until(() => t2.q(".st-counts"), 3000, "the PC-clock preview still comes: it does not need the saved choice");
  check(t2.text(".st-preview").includes(`Time basis: ${BASIS_WALL_TEXT}.`), "the preview is shown");
});

add("tab: a refusal of the preview (nothing inside the recording, the cap) is shown in the server's words and keeps Add off", async () => {
  const sim = fakeServer(await api(), {
    preview: (q) => ({ ...previewOf({ basis: q.basis, anchors: [], confirmed: q.confirmed, run: q.run }), count: 0, items: [], problem: { code: "nothing_inside", error: "No stimulus of this run falls inside the recording, so there is nothing to add." } }),
  });
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "preview");
  check(t.text(".st-preview").includes("No stimulus of this run falls inside the recording, so there is nothing to add."), t.text(".st-preview"));
  t.tick(t.confirmTick(), true);
  check(t.addButton().disabled, "Add stays off");
  const big = fakeServer(await api(), {
    preview: (q) => ({ ...previewOf({ basis: q.basis, anchors: [], confirmed: q.confirmed, run: q.run }), count: 301, items: [], problem: { code: "too_many_notes", error: TOO_MANY_301 } }),
  });
  const t2 = await mountTab(big);
  await t2.ready();
  await t2.chooseRun(RUN_A);
  await until(() => t2.q(".st-counts"), 3000, "preview");
  check(t2.text(".st-preview").includes(TOO_MANY_301), "the cap sentence of the server");
});

add("tab: the row's refusal is shown in its own words (the timeline would hold 1,001 notes); the list is unchanged", async () => {
  const sim = fakeServer(await api(), { annotations: Array.from({ length: 998 }, (_, i) => mine(`m${i}`, (i * 100) % DURATION_MS)) });
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "preview");
  t.tick(t.confirmTick(), true);
  t.click(t.addButton());
  await until(() => /Nothing was added\./.test(t.text(".st-result")), 3000, "no refusal shown");
  eq(t.text(".st-result"), "The timeline would then hold 1,003 notes; GazeWake keeps at most 1,000 on a recording when stimuli are added. Delete some notes first. Nothing was added.", "998 + 5 = 1,003");
  eq(t.stimIds(), [], "nothing was added");
  check(t.events.some((e) => e.name === "status" && e.detail.level === "warn" && /1,003 notes/.test(e.detail.text)), "the status line of the page says it too");
});

add("tab: with no annotation row (nobody answers the bus) Add says so in plain words and Remove too; nothing is claimed as done", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false });
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "preview");
  t.tick(t.confirmTick(), true);
  const t0 = performance.now();
  t.click(t.addButton());
  await until(() => /did not answer/.test(t.text(".st-result")), 3000, "no message");
  eq(t.text(".st-result"), "The annotation row did not answer, so nothing was added. Reload the page.", "the plain sentence");
  check(performance.now() - t0 < 1500, "it does not wait long");
  eq(t.events.filter((e) => e.name === "annotations:import" && !e.detail.report).length, 1, "the request went to the bus once");
  eq(t.text(".st-applied"), "The annotation row is not answering, so GazeWake cannot tell what is on the timeline.", "the applied line says that it cannot tell");
  check(t.removeButton().disabled, "Remove is off: nothing is known to be there");
  t.shown();
});

add("tab: opened AFTER the notes were made (a late mount) it reads what is on the timeline from the row, and a note added by hand does not count", async () => {
  const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
  const ctx0 = makeCtx(sim, await api(), { store: true });
  await until(() => ctx0.store.loaded, 3000, "load");
  ctx0.bus.dispatchEvent(new CustomEvent("annotations:import", { detail: { group: GROUP_A, items: itemsOf(GROUP_A, 0, BASIS_WALL_TEXT), done() {} } }));
  const host = document.createElement("div");
  host.style.width = "393px";
  document.body.append(host);
  const handle = S.mount(host, ctx0, { answerWaitMs: 40 });
  live.push(() => { handle.destroy(); host.remove(); });
  await until(() => host.querySelector(".st-run"), 3000, "runs");
  await until(() => /Notes of other runs on the timeline: 5\./.test(host.querySelector(".st-applied").textContent), 3000, "the late tab did not read the row");
  check([...host.querySelectorAll("button")].find((b) => b.textContent === "Remove from timeline").disabled === false, "Remove is on: something from this tab is on the timeline");
});

add("tab: 'Open the presenter' opens the presenter page in its own window (same address family, not 'noopener') and a blocked window is said plainly", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false });
  await t.ready();
  const real = window.open;
  const calls = [];
  const frame = document.createElement("iframe");
  document.body.append(frame);
  live.push(() => { window.open = real; frame.remove(); });
  window.open = (url, name, features) => { calls.push({ url, name, features }); return frame.contentWindow; };
  t.click(t.byText("button", "Open the presenter"));
  eq(calls, [{ url: "/t/fake/static/stimulus/present.html", name: "gazewake-presenter", features: undefined }], "one window, no 'noopener' feature (the page tells its opener that it is ready)");
  check(/The presenter is open in its own window\./.test(t.text(".st-status")), "said in the status line");
  // a second press while that window is open: it is brought forward and NOT loaded again (window.open with the same name would load the page again: the study, the chosen files and the result there would be lost)
  let focused = 0;
  frame.contentWindow.focus = () => { focused++; };
  window.open = () => { throw new Error("window.open was called although the presenter is open"); };
  t.click(t.byText("button", "Open the presenter"));
  eq(focused, 1, "the open window was brought forward");
  check(/The presenter is already open in its own window\. It was brought to the front and not loaded again, so nothing set up there was lost\./.test(t.text(".st-status")), t.text(".st-status"));
  // closed by the person: the next press opens again, and a blocked window is said plainly
  frame.remove();
  window.open = () => null;
  t.click(t.byText("button", "Open the presenter"));
  check(/The browser blocked the presenter window\. Allow pop-ups for this page and press the button again\./.test(t.text(".st-status")), t.text(".st-status"));
  eq(t.events.filter((e) => e.name === "status" && e.detail.level === "warn").length, 1, "and told to the page's status line as a warning");
});

add("tab: the timing check sits behind the warning about flashing light and a tick: no window opens before both; Cancel closes it all", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false });
  await t.ready();
  const real = window.open;
  const calls = [];
  const frame = document.createElement("iframe");
  document.body.append(frame);
  live.push(() => { window.open = real; frame.remove(); });
  window.open = (url) => { calls.push(url); return frame.contentWindow; };
  const box = t.q('[aria-label="Timing check"]');
  check(box.hidden, "the warning is not shown before the button");
  t.click(t.byText("button", "Timing check ..."));
  check(!box.hidden && /Warning about flashing light\./.test(box.textContent) && /photosensitive epilepsy/.test(box.textContent) && /unless they know and agree/.test(box.textContent), "the warning is shown");
  eq(t.byText("button", "Timing check ...").getAttribute("aria-expanded"), "true", "announced as open");
  const go = t.byText("button", "Open the presenter for the timing check");
  check(go.disabled, "the button is off without the tick");
  go.click();
  eq(calls, [], "a click on it does nothing");
  const tick = box.querySelector("input[type=checkbox]");
  t.tick(tick, true);
  check(!go.disabled, "ticked: the button is on");
  t.tick(tick, false);
  check(go.disabled, "unticked: off again");
  t.click(t.byText("button", "Cancel"));
  check(box.hidden && !tick.checked && calls.length === 0, "Cancel closes the box, clears the tick and opens nothing");
  t.click(t.byText("button", "Timing check ..."));
  check(!box.querySelector("input[type=checkbox]").checked, "the tick does not carry over to the next time");
  t.tick(box.querySelector("input[type=checkbox]"), true);
  go.click();
  eq(calls, ["/t/fake/static/stimulus/present.html"], "ticked and confirmed: the presenter opens, once");
  check(box.hidden && /It asks once more before anything changes colour\./.test(t.text(".st-status")), "the box is closed and the status says that the presenter asks again");
  t.shown();
});

add("tab: the study editor checks the text with the presenter's own checker and sends a good study to the presenter only after the page says it is ready (and only from this origin)", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false, readyWaitMs: 400 });
  await t.ready();
  const real = window.open;
  const opened = [];
  const frame = document.createElement("iframe");
  document.body.append(frame);
  const got = [];
  frame.contentWindow.addEventListener("message", (e) => got.push(e.data));
  live.push(() => { window.open = real; frame.remove(); });
  window.open = (url) => { opened.push(url); return frame.contentWindow; };
  t.q("details.st-edit").open = true;
  const area = t.q("textarea");
  t.click(t.byText("button", "Start from the example"));
  check(/"title": "Example study \(made-up\)"/.test(area.value), "the example is in the box");
  t.click(t.byText("button", "Check the study"));
  check(/No problems found: 3 items\./.test(t.text(".st-studyresult")), t.text(".st-studyresult"));
  area.value = '{"items": [{"id": "A", "kind": "colour", "colour": "red", "duration_ms": 5}]}';
  t.click(t.byText("button", "Open the presenter with this study"));
  check(opened.length === 0, "a bad study opens no window");
  check(area.getAttribute("aria-invalid") === "true" && t.qa(".st-errors li").length >= 2, `plain problems are listed: ${t.text(".st-studyresult")}`);
  check(t.qa(".st-errors li").some((li) => /written like #808080/.test(li.textContent)) && t.qa(".st-errors li").some((li) => /from 16 to 600000/.test(li.textContent)), "named by item and in words");
  area.value = JSON.stringify(S.EXAMPLE_STUDY);
  area.dispatchEvent(new Event("input", { bubbles: true }));
  check(!area.hasAttribute("aria-invalid"), "typing clears the mark");
  t.click(t.byText("button", "Open the presenter with this study"));
  eq(opened.length, 1, "the window opened");
  await sleep(40);
  eq(got.length, 0, "nothing is sent before the page says it is ready");
  window.dispatchEvent(new MessageEvent("message", { data: { type: "gazewake-presenter-ready" }, origin: `${location.origin}.example`, source: frame.contentWindow }));
  window.dispatchEvent(new MessageEvent("message", { data: { type: "gazewake-presenter-ready" }, origin: location.origin, source: window }));
  await sleep(40);
  eq(got.length, 0, "a message from another origin, or from another window, is ignored");
  window.dispatchEvent(new MessageEvent("message", { data: { type: "gazewake-presenter-ready" }, origin: location.origin, source: frame.contentWindow }));
  await until(() => got.length === 1, 2000, "the study was not sent");
  eq([got[0].type, got[0].study.title, got[0].study.items.length], ["gazewake-study", "Example study (made-up)", 3], "the cleaned study");
  check(/The study was sent to the presenter window\./.test(t.text(".st-status")), "said");
  window.dispatchEvent(new MessageEvent("message", { data: { type: "gazewake-presenter-ready" }, origin: location.origin, source: frame.contentWindow }));
  await sleep(40);
  eq(got.length, 1, "a second 'ready' sends nothing more");
  // the page never says ready (a window that was just opened: the first one is closed by the person, so the next press opens another)
  frame.remove();
  const frame2 = document.createElement("iframe");
  document.body.append(frame2);
  live.push(() => frame2.remove());
  window.open = (url) => { opened.push(url); return frame2.contentWindow; };
  t.click(t.byText("button", "Open the presenter with this study"));
  eq(opened.length, 2, "the closed window is opened again");
  await until(() => /did not say that it was ready/.test(t.text(".st-status")), 2000, "no sentence about the missing answer");
  eq(got.length, 1, "and nothing was sent");
  t.shown();
});

add("tab: 'Open the presenter with this study' when the presenter is ALREADY open sends the study at once, loads nothing again, and says what the presenter answers (used, busy) or that it did not answer", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false, readyWaitMs: 300 });
  await t.ready();
  const real = window.open;
  const opened = [];
  const frame = document.createElement("iframe");
  document.body.append(frame);
  const got = [];
  frame.contentWindow.addEventListener("message", (e) => got.push(e.data));
  live.push(() => { window.open = real; frame.remove(); });
  window.open = (url) => { opened.push(url); return frame.contentWindow; };
  t.click(t.byText("button", "Open the presenter"));
  eq(opened.length, 1, "the first press opens the window");
  t.q("details.st-edit").open = true;
  const area = t.q("textarea");
  area.value = JSON.stringify(S.EXAMPLE_STUDY);
  area.dispatchEvent(new Event("input", { bubbles: true }));
  const press = () => t.click(t.byText("button", "Open the presenter with this study"));
  const answer = (result, source = frame.contentWindow) => window.dispatchEvent(new MessageEvent("message", { data: { type: "gazewake-study-result", result }, origin: location.origin, source }));
  press();
  eq(opened.length, 1, "the window is open: no second window.open (it would load the page again and drop what is set up there)");
  await until(() => got.length === 1, 2000, "the study was not sent to the open presenter");
  eq([got[0].type, got[0].study.title, got[0].study.items.length], ["gazewake-study", "Example study (made-up)", 3], "the cleaned study went to the open window at once");
  answer("applied", window);
  check(!/The study was sent to the presenter window\./.test(t.text(".st-status")), "an answer that is not from that window is ignored");
  window.dispatchEvent(new MessageEvent("message", { data: { type: "gazewake-study-result", result: "applied" }, origin: `${location.origin}.example`, source: frame.contentWindow }));
  check(!/The study was sent to the presenter window\./.test(t.text(".st-status")), "nor one from another origin");
  answer("applied");
  check(/The study was sent to the presenter window\./.test(t.text(".st-status")) && t.q(".st-status").dataset.state === "ready", `used: ${t.text(".st-status")}`);
  press();
  await until(() => got.length === 2, 2000, "the second study was not sent");
  answer("busy");
  check(/The presenter is showing a run or a check right now, so the study was not sent\./.test(t.text(".st-status")) && t.q(".st-status").dataset.state === "error", `busy: ${t.text(".st-status")}`);
  press();
  await until(() => got.length === 3, 2000, "the third study was not sent");
  await until(() => /did not say that it was ready/.test(t.text(".st-status")), 2000, "no sentence about the missing answer");
  eq(opened.length, 1, "and no window was opened again at any time");
  t.shown();
});

add("pure: a failed preview of the stimulus tab is called 'the stimulus preview', not 'the import preview' of the areas and the survey", async () => {
  const a = await api();
  const real = window.fetch;
  window.fetch = () => Promise.reject(new TypeError("down"));
  try {
    for (const [path, want, notWant] of [["api/rec/0123456789abcdef/stimulus/preview?run=0123456789abcdef&basis=wall_clock", "the stimulus preview", "the import preview"],
      ["api/rec/0123456789abcdef/survey/import/preview", "the import preview", "the stimulus preview"], ["api/rec/0123456789abcdef/stimulus/anchor?flash=start&frame=3", "the stimulus settings of this recording", "preview"]]) {
      let msg = "";
      try { await a.getJson(path); } catch (e) { msg = e.message; }
      check(msg.includes(`while loading ${want}.`) && !msg.includes(notWant), `${path}: ${msg}`);
    }
  } finally { window.fetch = real; }
});

add("tab: a preview that failed can be tried again (a message and a 'Try again' button), a good answer clears both, and coming back to the tab asks again too", async () => {
  const a = await api();
  let fail = 2;
  const sim = fakeServer(a, { preview: (q, st) => { if (fail > 0) { fail--; throw new a.ApiError("GazeWake did not answer while loading the stimulus preview."); } return previewOf({ basis: q.basis, anchors: st.link.anchors, confirmed: q.confirmed, run: q.run }); } });
  const t = await mountTab(sim, { store: false });
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => /The preview could not be made\./.test(t.text(".st-preview")), 3000, "no failure shown");
  const retry = t.byText("button", "Try again");
  check(!retry.hidden && /The preview could not be made\./.test(t.text(".st-status")) && t.q(".st-status").dataset.state === "error", `the button and the message: ${t.text(".st-status")}`);
  eq(sim.st.previews.length, 1, "one request so far");
  retry.click();
  await until(() => sim.st.previews.length === 2, 3000, "the retry asked for nothing");
  await until(() => !retry.hidden && /The preview could not be made\./.test(t.text(".st-preview")), 3000, "the second failure is shown too");
  t.handle.onShow();                                               // back in the tab: a preview that failed is asked for again
  await until(() => t.q(".st-counts"), 3000, "the preview did not come back");
  eq([sim.st.previews.length, retry.hidden, t.q(".st-status").dataset.state, /The preview could not be made/.test(t.text(".st-preview"))], [3, true, "ready", false], "asked a third time; the button, the message and the failure are gone");
});

add("tab: choosing a run with the keyboard keeps the focus on that run's button (the list is drawn again, the focus must not fall to the page)", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false });
  await t.ready();
  const before = t.q(`[data-run="${RUN_A}"]`);
  before.focus();
  check(document.activeElement === before, "the button has the focus before");
  before.click();
  await until(() => /The presenter's window/.test(t.q(".st-summary") ? t.q(".st-summary").textContent : ""), 3000, "no summary");
  const after = t.q(`[data-run="${RUN_A}"]`);
  check(after !== before && document.activeElement === after, `the focus is on the new button of the same run, not on ${document.activeElement && document.activeElement.tagName}`);
  eq(after.getAttribute("aria-pressed"), "true", "and it says that it is in use");
});

add("tab: 'Open a saved run file' sends the file's header and events to the server, lists the run and chooses it; a file that is too big or not a run is refused before any request", async () => {
  const sim = fakeServer(await api());
  const t = await mountTab(sim, { store: false });
  await t.ready();
  const input = t.q("input[type=file]");
  const give = async (file) => { const dt = new DataTransfer(); dt.items.add(file); input.files = dt.files; input.dispatchEvent(new Event("change", { bubbles: true })); await sleep(80); };
  const header = { format: 1, label: "P09", study: { version: 1, items: [] }, display: {} };
  await give(new File([JSON.stringify({ header, events: [{ type: "end", outcome: "complete" }], extra: "dropped" })], "run.json", { type: "application/json" }));
  await until(() => sim.st.postedRuns.length === 1, 3000, "no POST");
  eq(sim.st.postedRuns[0], { header, events: [{ type: "end", outcome: "complete" }] }, "only the header and the events are sent");
  await until(() => t.qa(".st-run").length === 3, 3000, "the list did not grow");
  await until(() => /^The run file was opened and is in the list\.$/.test(t.text(".st-hint[aria-live]") || "") || t.qa(".st-hint").some((h) => /The run file was opened/.test(h.textContent)), 2000, "no sentence");
  eq(t.q('.st-runbtn[aria-pressed="true"]').dataset.run, "feedfacecafe0001", "the new run is the one in use");
  const calls0 = sim.st.calls.length;
  await give(new File([new Uint8Array(1000001)], "big.json"));
  check(t.qa(".st-hint").some((h) => h.textContent === "This file is larger than 1 MB, which is more than GazeWake accepts for one run."), "too big: the sentence");
  await give(new File(["{ not json"], "x.json"));
  check(t.qa(".st-hint").some((h) => h.textContent === "This file is not a run log that the presenter saved."), "not JSON: the sentence");
  await give(new File([JSON.stringify({ header: {}, events: "no" })], "y.json"));
  await give(new File([JSON.stringify([1, 2])], "z.json"));
  eq(sim.st.calls.length, calls0, "none of the three bad files reached the server");
  const refused = fakeServer(await api(), { postFails: "This run log is not valid: a record has a time that is not a number." });
  const t2 = await mountTab(refused, { store: false });
  await t2.ready();
  const input2 = t2.q("input[type=file]");
  const dt2 = new DataTransfer(); dt2.items.add(new File([JSON.stringify({ header, events: [] })], "w.json")); input2.files = dt2.files; input2.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => t2.qa(".st-hint").some((h) => /This run log is not valid/.test(h.textContent)), 3000, "the server's sentence is not shown");
  eq(t2.qa(".st-run").length, 2, "a refused file adds nothing to the list");
  t.shown();
});

add("tab: keys: a digit, an arrow or a letter shortcut pressed on a radio or a tick box stays in the tab (no note is added, no preset, no video move); on a button the arrows still reach the player; Ctrl+Z still undoes", async () => {
  const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
  const t = await mountTab(sim);
  await t.ready();
  await t.chooseRun(RUN_A);
  await until(() => t.q(".st-counts"), 3000, "preview");
  const reached = [];
  const onKey = (e) => reached.push(e.key);
  document.addEventListener("keydown", onKey);
  live.push(() => document.removeEventListener("keydown", onKey));
  const press = (target, key, o = {}) => target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...o }));
  const radio = t.basisInput("wall_clock");
  for (const k of ["1", "a", "g", "s", "ArrowRight", "Home", "Delete"]) press(radio, k);
  press(t.confirmTick(), "5");
  eq(reached, [], "nothing reached the page's key handlers");
  eq(t.ids(), ["a1"], "no note was added");
  const button = t.byText("button", "Remove from timeline");
  press(button, "ArrowRight"); press(button, "a");
  eq(reached, ["ArrowRight", "a"], "on a button the keys go on (an arrow steps the video: that is how a frame is found for a mark)");
  press(radio, "z", { ctrlKey: true });
  eq(reached, ["ArrowRight", "a", "z"], "Ctrl+Z goes on to the annotation row");
});

add("tab: the layout at the width of the drawer (393 px) with everything open: nothing is wider than the box, every control has a name, buttons are real buttons", async () => {
  const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
  const t = await mountTab(sim, { width: 393 });
  await t.ready();
  await until(() => getComputedStyle(t.q(".st-root")).display === "flex", 4000, "the style sheet of the tab did not load");
  t.q("details.st-edit").open = true;
  t.click(t.byText("button", "Start from the example"));
  t.click(t.byText("button", "Timing check ..."));
  await t.chooseRun(RUN_A);
  const flash = t.basisInput("flash_anchors");
  flash.checked = true; flash.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => !t.q(".st-marks").hidden, 2000, "marks");
  t.click(t.byText("button", "This frame shows the start flash"));
  await until(() => t.q(".st-counts"), 3000, "preview");
  sim.st.sceneMs = 90040;
  t.click(t.byText("button", "This frame shows the end flash"));
  await until(() => t.qa(".st-mark").length === 2, 3000, "marks");
  await sleep(100);
  const box = t.host.getBoundingClientRect();
  check(t.host.scrollWidth <= t.host.clientWidth + 1, `the tab scrolls sideways: scrollWidth ${t.host.scrollWidth} against ${t.host.clientWidth}`);
  const wide = [...t.host.querySelectorAll("*")].filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.right > box.right + 1; }).map((e) => `${e.tagName}.${e.className}`);
  eq(wide, [], "nothing sticks out on the right");
  const unnamed = [...t.host.querySelectorAll("button, input, select, textarea, a")].filter((e) => !(e.textContent.trim() || e.getAttribute("aria-label") || (e.labels && e.labels.length) || e.closest("label") || e.hidden));
  eq(unnamed.map((e) => e.outerHTML.slice(0, 80)), [], "every control has a name");
  check(t.qa('[role="status"], [aria-live]').length >= 6, "the changing lines are announced (aria-live)");
  check(t.qa("h3").length === 4 && t.qa("section").every((s) => s.getAttribute("aria-labelledby") || s === t.q(".st-root")), "four sections, each named by its heading");
  check(!t.qa(".st-btn").some((b) => b.tagName !== "BUTTON" && b.tagName !== "A"), "buttons are buttons (or links to a download)");
  t.shown();
});

add("tab: flagged colours and shapes survive: the style sheet has the dark and the forced-colour rules and its first lines say what it styles", async () => {
  const css = await (await fetch(new URL("../css/stimulus.css", import.meta.url))).text();
  check(/@media \(forced-colors: active\)/.test(css), "forced colours have rules");
  check(/var\(--bg\)/.test(css) && /var\(--fg\)/.test(css) && /var\(--border\)/.test(css), "the colours are the variables of app.css (they have light and dark values there)");
  check(/\.gw-ann\.gw-ann-generated/.test(css), "the look of the generated notes is in it");
  check(!/#[0-9a-fA-F]{3,8}\b/.test(css.replace(/rgba\([^)]*\)/g, "")), "no colour of its own outside the variables (only the white and black veils of the hatch)");
});

// ================================================================= the last case: everything the tab showed

add("words: nothing the tab showed in any of the cases claims exactness, speaks of a person's inner state, or sums an uncertainty; it keeps the honest sentences", () => {
  const list = [...texts.keys()];
  check(list.length > 60, `only ${list.length} different texts were collected - the cases before this one did not show enough`);
  eq(forbiddenIn(list), [], "words that must not appear");
  const all = list.join(" ");
  for (const needle of ["callbacks logged, gaps flagged", "does not say when light left the screen", "PC clock assumed equal to the eye-tracker clock, not measured", "Parts that were not measured", "Warning about flashing light.",
    "Tell the people taking part before they sit down", "does not show where a person looked", "GazeWake does not turn these into one number.", "Nothing is written until you tick the sentence below."]) {
    check(all.includes(needle), `the tab never showed: ${needle}`);
  }
  return `${list.length} texts scanned`;
});

// ================================================================= the runner

export async function runCases(only = "", onResult = () => {}, env = {}) {
  const results = [];
  for (const c of cases) {
    if (only && !c.name.toLowerCase().includes(only.toLowerCase())) continue;
    const t0 = performance.now();
    let ok = true, detail = "";
    currentCase = c.name;
    try {
      detail = String((await c.run(env)) || "");
    } catch (e) {
      ok = false;
      detail = String((e && e.message) || e).slice(0, 500);
    }
    cleanup();
    const r = { name: c.name, ok, detail, ms: Math.round(performance.now() - t0) };
    if (ok && /^SKIPPED/.test(detail)) r.skipped = true;               // a case that did not run: it passed nothing and must not be counted as proof
    results.push(r);
    onResult(r);
  }
  return results;
}

// ================================================================= scenes (for a driver that looks at the tab or presses real keys in it)

export const scenes = {
  /** The tab with a run chosen on the PC-clock basis, ticked and added, next to the real annotation row: window.__stimulus = {t}. */
  async applied() {
    const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
    const t = await mountTab(sim, {});
    await t.ready();
    await t.chooseRun(RUN_A);
    await until(() => t.q(".st-counts"), 3000, "no preview");
    t.tick(t.confirmTick(), true);
    t.click(t.addButton());
    await until(() => t.stimIds().length === 5, 3000, "the notes did not arrive");
    window.__stimulus = { t, sim };
  },
  /** The tab on the flash basis with the start and the end flash marked and the presenter's study editor open: window.__stimulus = {t, sim}. */
  async flash() {
    const sim = fakeServer(await api(), { annotations: [mine("a1", 1000)] });
    const t = await mountTab(sim, {});
    await t.ready();
    await t.chooseRun(RUN_A);
    const flash = t.basisInput("flash_anchors");
    flash.checked = true; flash.dispatchEvent(new Event("change", { bubbles: true }));
    await until(() => !t.q(".st-marks").hidden, 2000, "marks");
    t.click(t.byText("button", "This frame shows the start flash"));
    await until(() => t.qa(".st-mark").length === 1, 3000, "start mark");
    sim.st.sceneMs = 90040;
    t.click(t.byText("button", "This frame shows the end flash"));
    await until(() => t.qa(".st-mark").length === 2, 3000, "end mark");
    await until(() => t.q(".st-counts"), 3000, "preview");
    t.q("details.st-edit").open = true;
    t.click(t.byText("button", "Start from the example"));
    t.click(t.byText("button", "Timing check ..."));
    window.__stimulus = { t, sim };
  },
  /** The tab as it opens, with the runs listed. */
  async runs() {
    const sim = fakeServer(await api(), {});
    const t = await mountTab(sim, {});
    await t.ready();
    window.__stimulus = { t, sim };
  },
  /** The tab with no run yet. */
  async empty() {
    const sim = fakeServer(await api(), { runs: [] });
    const t = await mountTab(sim, {});
    await t.ready();
    window.__stimulus = { t, sim };
  },
};
