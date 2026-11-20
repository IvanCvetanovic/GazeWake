// Cases for the "Statistics" tab (gazewake/web/js/statistics.js, docs/FEATURES_SPEC.md, Statistics). They run in the browser, driven by a page of the harness that builds the
// viewer's skeleton (like clap.js and aoi_tab.js do), and use a FAKE server (fakeServer below: the shapes of gazewake/api_stats.py and gazewake/api_stats_compare.py as the page reads
// them), so that every answer, delay and failure is under the case's control. Everything is made up. Every expected text is worked out by hand in the comment beside it (the
// arithmetic of the numbers that the fake server "computes" is done on paper, never by the code under test); the tab itself does no statistics, it lays out what the server sends.
//
//   import { cases, runCases, collectedTexts, scenes } from "./statistics_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("compare") runs the cases whose name contains the text)
//
// The cases start with the pure functions (no page needed), then the tab against the fake server, then the drawer, the source of the file and, as the last case, the wording of
// everything the tab showed in all the cases before it. Where the real server's answers differ from the fake, the header of statistics.js is the ONE place to change, and these cases
// show where the difference matters.
import * as S from "../js/statistics.js";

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
  ["significant", /significan/i],
  ["proves", /\bprov(?:e|es|ed|ing|en)\b|\bproof\b/i],
  ["a verbal label for an effect size", /\b(?:small|medium|large)\b/i],
  ["a test of normality", /normality|shapiro|kolmogorov|\bnormal(?:ly)? distribut/i],
  ["'no difference found'", /no difference|not different|did not differ/i],
  ["an inner state of a person", /\b(?:emotion\w*|feel\w*|felt|mood\w*|stress\w*|anxi\w*|arousal|happy|sad)\b/i],
];
const forbiddenIn = (list) => list.flatMap((t) => FORBIDDEN.filter(([, re]) => re.test(t)).map(([name]) => `${name}: ${t.slice(0, 80)}`));

// ================================================================= the fake server

const RID = "0123456789abcdef";
const T0_UTC_MS = Date.UTC(2026, 4, 28, 10, 0, 0);                  // the made-up recording starts at 10:00:00 UTC on 28 May 2026
const rid16 = (i) => (i === 0 ? RID : i.toString(16).padStart(16, "0"));
const walkLabel = (i) => `P${String(i + 1).padStart(2, "0")} - ${20 + (i % 9)} Jul 2027`;
const makeLibrary = (n) => Array.from({ length: n }, (_, i) => ({ rid: rid16(i), label: walkLabel(i), has_db: false }));

// the sentences of the server, typed here by hand (not taken from the tab): the first note of a comparison is the sentence of its tier
const STATUS = "Intervals are computed by GazeWake and not cross-checked against R.";
const UNIT = "Every walk counts once: each walk gives one number, and the walks are compared with each other.";
const MANY = "The more measures are compared, the more likely it is that one of them differs by chance. When several p-values are shown they are adjusted together (Holm); a measure picked after looking at many others is not covered by that.";
const INDEPENDENCE = "Walks of the same person are not independent of each other. If a person appears more than once, there are fewer independent walks than the numbers above suggest.";
const MEANING = "A positive difference is one where group A is higher than group B.";
const PAIRS_MEANING = "A positive difference is one where condition A is higher than condition B.";
const VARIANCE = "For two groups the interval of the difference, the effect size and its interval assume that both groups vary equally (one pooled spread).";
const G_NOTE = "Hedges' g is d with a correction for few walks; its interval is the interval of d with the same correction (approximate).";
const OFF_NOTE = "No p-value is shown: p-values are switched off. With 3 and 3 walks the smallest p-value this exact test could give is 0.1. GazeWake shows how big the difference is and how uncertain it is.";
const P_NOTE = "p (exploratory): exact permutation test with 5 and 5 walks; the smallest p-value possible here is 0.00794. Treat it as a rough guide only.";
const VALUES_NOTE = "Each group needs at least 2 walks for an interval or a p-value; GazeWake shows the values only.";
const SPREAD = "Spread, median and quartiles count each step or sample once. The quartiles are the inclusive ones (R type 7, Excel QUARTILE.INC); other programs may use another rule with few values.";

const SIGNALS = [
  { id: "air_temp", label: "Air temperature", unit: "degC", group: "Weather", source: "station", kind: "step", n: 5, missing: 0, coverage: 1, mean: 31.25, sd: 0.5, median: 31.2, q1: 31, q3: 31.6, min: 30.5, max: 32, first: 30.5, last: 32 },
  { id: "heart_rate", label: "Heart rate", unit: "bpm", group: "Wristband", source: "wristband", kind: "line", n: 60, missing: 2, coverage: 0.9677, mean: 152.3456, sd: 12.5, median: 150, q1: 140, q3: 160, min: 120, max: 180, first: 120, last: 180 },
  { id: "skin_temp", label: "Skin temperature", unit: "degC", group: "Weather", source: "wristband", kind: "step", n: 0, missing: 5, coverage: 0, mean: null, sd: null, median: null, q1: null, q3: null, min: null, max: null, first: null, last: null },
];
const NUMBERS = [
  { name: "fixations_per_min", label: "Fixations per minute", unit: "per min", group: "Eye movement", value: 152.3456 },
  { name: "blink_count", label: "Blinks", unit: "count", group: "Eye movement", value: 12 },
  { name: "distance_m", label: "Distance", unit: "m", group: "Route", value: null },
];
const statsAnswer = (extra = {}) => ({
  window: { t0_ms: 1000, t1_ms: 61000, duration_s: 60, start_local: "", end_local: "" }, signals: SIGNALS, numbers: NUMBERS, areas: [],
  segments: { max: 200, total: 3, shown: 3, left_out: 0, rows: [] }, notes: ["Values of 5 steps overlap this stretch."], how: { eye: "", route: "", signals: "", spread: SPREAD }, limits: { max_segments: 200 }, ...extra,
});
const variablesAnswer = (extra = {}) => ({
  variables: [
    { name: "fixations_per_min", label: "Fixations per minute", unit: "per min", group: "Eye movement", poolable: true, pooling: "total count over total minutes", definition: "x" },
    { name: "blink_count", label: "Blinks", unit: "count", group: "Eye movement", poolable: true, pooling: "added up", definition: "x" },
    { name: "fixation_median_ms", label: "Median fixation duration", unit: "ms", group: "Eye movement", poolable: false, pooling: "cannot be pooled", definition: "x" },
  ],
  signal: { pattern: "signal:<track id>", label: "Mean of a signal track", pooling: "x" },
  limits: { max_walks: 40, max_variables: 12, max_segments: 200, max_label_chars: 200 },
  p_values: { on: false, floor_max: 0, recommended: 0.01, ceiling: 0.05, label: "p (exploratory)" },
  intervals: { cross_checked: false, sentence: STATUS },
  sentences: { unit: UNIT, variance: VARIANCE, independence: INDEPENDENCE, many_measures: MANY, pairs: PAIRS_MEANING, groups: MEANING },
  styles: [{ id: "csv", name: "comma and decimal point" }, { id: "excel_de", name: "semicolon and decimal comma" }],
  files: [], ...extra,
});
const desc = (n, mean, sd, median, min, max) => ({ n, missing: 0, coverage: 1, mean, sd, median, q1: null, q3: null, min, max });

/** The comparison of one measure for 3 walks against 3 walks, [1,2,3] against [4,5,6]: difference -3, pooled SD 1, se 0.8165, df 4, interval -3 +- 2.7764 x 0.8165 = -5.267 to -0.733, g = -3 x 0.797885 = -2.3937. */
function sizeOnly(over = {}) {
  return {
    design: "groups", unit: "walk", n_a: 3, n_b: 3, left_out_a: 0, left_out_b: 0, a: desc(3, 2, 1, 2, 1, 3), b: desc(3, 5, 1, 5, 4, 6),
    difference: { label: "A minus B", value: -3, se: 0.8165, t: -3.674, df: 4, conf: 0.95, ci: [-5.267, -0.733] },
    effect: { kind: "hedges_g", d: -3, j: 0.797885, g: -2.393655, d_ci: [-6.1, -0.3], g_ci: [-4.8712, -0.2388] },
    tier: "size_only", floor: 0.1, floor_text: "0.1", p_floor_max: 0, p: null, p_exact: null, p_adjusted: null, p_label: "p (exploratory)", p_text: null, p_adjusted_text: null,
    splits: null, flags: [], notes: [OFF_NOTE, MEANING, VARIANCE, G_NOTE, STATUS], ...over,
  };
}
/** 5 walks against 5 walks with the limit at 0.01: floor 2 / C(10,5) = 2 / 252 = 0.00794; p = 4 / 252 = 0.0159 (two measures: Holm 8 / 252 = 0.0317 and 12 / 252 = 0.0476). */
function exploratory(over = {}) {
  return sizeOnly({
    n_a: 5, n_b: 5, a: desc(5, 2, 1, 2, 1, 3), b: desc(5, 5, 1, 5, 4, 6), tier: "exploratory_p", floor: 0.00794, floor_text: "0.00794", p_floor_max: 0.01, p: 0.015873, p_exact: [4, 252],
    p_text: "0.0159", p_adjusted_text: "0.0317", splits: 252, notes: [P_NOTE, MEANING, VARIANCE, G_NOTE, STATUS], ...over,
  });
}
function valuesOnly(over = {}) {
  return {
    design: "groups", unit: "walk", n_a: 1, n_b: 1, left_out_a: 0, left_out_b: 0, a: desc(1, 2, null, 2, 2, 2), b: desc(1, 5, null, 5, 5, 5),
    difference: { label: "A minus B", value: null, se: null, t: null, df: null, conf: null, ci: null }, effect: { kind: "hedges_g", d: null, j: null, g: null, d_ci: null, g_ci: null },
    tier: "values_only", floor: null, floor_text: null, p_floor_max: 0, p: null, p_exact: null, p_adjusted: null, p_label: "p (exploratory)", p_text: null, p_adjusted_text: null,
    splits: null, flags: [], notes: [VALUES_NOTE], ...over,
  };
}
/** One measure of an answer. */
const entry = (variable, label, unit, comparison, values = [], over = {}) => ({ variable, label, unit, poolable: true, status: comparison ? "ok" : "failed", message: null, values, comparison, ...over });
const AIR = (comparison = sizeOnly(), values = [1, 2, 3, 4, 5, 6], over = {}) => entry("signal:air_temp", "Air temperature: mean", "degC", comparison, values, over);
const FIX = (comparison = sizeOnly(), values = [1, 2, 3, 4, 5, 6], over = {}) => entry("fixations_per_min", "Fixations per minute", "per min", comparison, values, over);
/** The walks of an answer, in the order of the request: slot a, then slot b (or pair numbers). */
const walksOf = (nA, nB) => [...Array.from({ length: nA }, (_, i) => ({ slot: "a", pair: null, label: walkLabel(i), participant: null, stretches: 1, notes: [] })),
  ...Array.from({ length: nB }, (_, i) => ({ slot: "b", pair: null, label: walkLabel(nA + i), participant: null, stretches: 1, notes: [] }))];
const answerOf = (entries, extra = {}) => ({
  design: "groups", unit: "walk", stretch: { kind: "walk" }, walks: walksOf(3, 3), variables: entries, holm: { method: "Holm", family_size: entries.length, adjusted: entries.length > 1 },
  p_values: { on: false, floor_max: 0, recommended: 0.01, ceiling: 0.05, label: "p (exploratory)" }, intervals: { cross_checked: false, sentence: STATUS },
  notes: [UNIT, ...(entries.length > 1 ? [MANY] : [])], warnings: [], limits: { max_walks: 40, max_variables: 12, max_stretches: 200, max_label_chars: 200 }, ...extra,
});

/**
 * The fake of the routes the tab uses. Every request is recorded in `calls`; anything that would write (PUT, any POST but api/stats/compare) or ask for an unknown path is a
 * violation. opts: library (list), stats(path, k) -> answer, variables (answer), labels (answer), annotations (list), session(rid) -> answer, compare(body, k) -> answer, bin(path, k).
 * Held requests: st.held.set("compare", promise) makes the next request of that kind wait; st.faults.set("stats", error) makes the next one fail once.
 */
function fakeServer(a, opts = {}) {
  const st = { calls: [], violations: [], bodies: [], held: new Map(), faults: new Map(), counts: new Map() };
  const library = opts.library ?? makeLibrary(6);
  const bump = (k) => { const n = st.counts.get(k) || 0; st.counts.set(k, n + 1); return n; };
  const hold = async (k) => { const p = st.held.get(k); if (p) { st.calls.push({ m: "HELD", path: k }); await p; } };
  const fault = (k) => { const f = st.faults.get(k); if (f) { st.faults.delete(k); throw f; } };
  const getJson = async (path) => {
    st.calls.push({ m: "GET", path });
    if (path === "api/library") { await hold("library"); fault("library"); return JSON.parse(JSON.stringify(library)); }
    if (path === "api/stats/variables") { await hold("variables"); fault("variables"); return JSON.parse(JSON.stringify(opts.variables ?? variablesAnswer())); }
    if (path === "api/stats/labels") {
      await hold("labels");
      fault("labels");
      return JSON.parse(JSON.stringify(opts.labels ?? { labels: [{ label: "Shade", walks: 3, stretches: 5 }, { label: "Sun", walks: 2, stretches: 4 }], walks_checked: 6, walks_unavailable: 0, walks_left_out: 0, note: null }));
    }
    if (path === `api/rec/${RID}/annotations`) return { items: opts.annotations ?? [] };
    if (new RegExp(`^api/rec/${RID}/stats(\\?|$)`).test(path)) {
      const k = bump("stats");
      await hold("stats");
      fault("stats");
      return opts.stats ? opts.stats(path, k) : statsAnswer();
    }
    const pm = /^api\/rec\/[0-9a-f]{16}\/physio\/(candidates|eda|ibi)(\?.*)?$/.exec(path);
    if (pm) {                                                       // the physiology part (statistics_physio.js): only a case that gives opts.physio may ask
      const k = bump(`physio:${pm[1]}`);
      await hold("physio");
      fault("physio");
      if (!opts.physio) { st.violations.push(`unexpected GET ${path}`); throw new a.ApiError("unexpected", 404); }
      return JSON.parse(JSON.stringify(opts.physio(pm[1], path, k)));
    }
    const m = /^api\/rec\/([0-9a-f]{16})\/session$/.exec(path);
    if (m) {
      const k = bump("session");
      await hold(`session#${k}`);
      await hold("session");
      fault(`session#${k}`);
      fault(`session:${m[1]}`);
      return opts.session ? opts.session(m[1]) : { rid: m[1] };
    }
    st.violations.push(`unexpected GET ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const getBin = async (path) => {
    st.calls.push({ m: "BIN", path });
    const m = /^api\/(?:rec\/[0-9a-f]{16}\/export|stats)\/(tidy_long\.csv|walks_wide\.csv|codebook\.csv|bundle\.zip)\?(.*)$/.exec(path);
    const keys = m ? m[2].split("&").map((x) => x.split("=")[0]) : [];
    if (!m || !keys.includes("style") || keys.some((k) => !["style", "without_names", "a", "b"].includes(k))) {
      st.violations.push(`unexpected BIN ${path}`);
      throw new a.ApiError("unexpected", 404);
    }
    const k = bump("bin");
    await hold("bin");
    fault("bin");
    return opts.bin ? opts.bin(path, k) : Uint8Array.of(0xef, 0xbb, 0xbf, 0x61, 0x3b, 0x62, 0x0d, 0x0a).buffer;      // BOM, "a;b", CR LF
  };
  const postJson = async (path, body) => {
    st.calls.push({ m: "POST", path, body: JSON.parse(JSON.stringify(body)) });
    if (path !== "api/stats/compare") { st.violations.push(`unexpected POST ${path}`); throw new a.ApiError("unexpected", 404); }
    const k = bump("compare");
    st.bodies.push(body);
    await hold("compare");
    fault("compare");
    if (opts.compare) return opts.compare(body, k);
    const nA = body.groups ? body.groups[0].length : body.pairs.length, nB = body.groups ? body.groups[1].length : body.pairs.length;
    const unitOf = (v) => ({ "signal:air_temp": "degC", fixations_per_min: "per min" }[v] || "");
    const labelOf = (v) => ({ "signal:air_temp": "Air temperature: mean", fixations_per_min: "Fixations per minute" }[v] || v);
    const comparison = nA < 2 || nB < 2 ? valuesOnly() : sizeOnly();
    const name = (r) => (library.find((e) => e.rid === r) || {}).label || "Walk";
    const walks = body.pairs ? body.pairs.flatMap(([x, y], i) => [{ slot: "a", pair: i + 1, label: name(x), participant: null, stretches: 1, notes: [] }, { slot: "b", pair: i + 1, label: name(y), participant: null, stretches: 1, notes: [] }]) : walksOf(nA, nB);
    return answerOf(body.variables.map((v) => entry(v, labelOf(v), unitOf(v), comparison, walks.map((_, i) => i + 1))), { design: body.design, walks });
  };
  const putJson = async (path) => { st.calls.push({ m: "PUT", path }); st.violations.push(`PUT ${path}`); throw new a.ApiError("this fake does not save", 400); };
  return { st, library, api: { getJson, getBin, postJson, putJson, url: (p) => p }, of: (m, re) => st.calls.filter((c) => c.m === m && re.test(c.path)) };
}

/** A tab in a box of the width of the drawer, with a context of its own: the real formatter, a bus and a fake server. */
async function mountTab(sim, { features = ["metrics", "stats"], rid = RID, durationMs = 90000, walk = { start_ms: 1000, end_ms: 61000 }, selection = null, hidden = false, tracks = [] } = {}) {
  const [{ mount }, { makeFmt }] = await Promise.all([import("../js/statistics.js"), import("../js/transport.js")]);
  const session = { rid, features, duration_ms: durationMs, tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n), walk, tracks, alignment: { revision: 0, offsets_s: {} } };
  const bus = new EventTarget();
  const events = [];
  bus.addEventListener("status", (ev) => events.push(ev.detail));
  const ctx = { session, bus, api: sim.api, fmt: makeFmt(session), analysis: { open() {}, isOpen: true }, selection: { get: () => selection, on() {}, off() {} } };
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = "393px";
  host.hidden = hidden;                                                // the drawer mounts a tab inside its panel, which is hidden until the tab is shown
  document.body.append(host);
  const handle = mount(host, ctx, {});
  const q = (sel) => host.querySelector(sel);
  const tab = {
    ctx, host, handle, events, q, session,
    all: (sel) => [...host.querySelectorAll(sel)],
    text: (sel) => { const e = q(sel); return e ? e.textContent.replace(/\s+/g, " ").trim() : null; },
    click: (sel) => { const b = typeof sel === "string" ? q(sel) : sel; check(b, `no element ${sel}`); b.click(); },
    ready: () => until(() => handle.state().available === false
      || (!host.querySelector(".st-root").classList.contains("is-busy") && handle.state().libraryState !== "loading" && handle.state().variablesState !== "loading"), 5000, "the tab did not finish loading"),
    pick(select, value) { select.value = value; select.dispatchEvent(new Event("change", { bubbles: true })); },
    walkSelect: (r) => q(`select[data-rid="${r}"]`),
    box: (id) => q(`input[type="checkbox"][value="${id}"]`),
    check(id, on = true) { const b = this.box(id); check(b, `no measure ${id}`); if (b.checked !== on) b.click(); },
    /** Groups: walks 0..nA-1 into A and the next nB into B. */
    groups(nA, nB) { for (let i = 0; i < nA; i++) this.pick(this.walkSelect(rid16(i)), "a"); for (let i = nA; i < nA + nB; i++) this.pick(this.walkSelect(rid16(i)), "b"); },
    done: () => { try { handle.destroy(); } catch (e) { /* already gone */ } host.remove(); },
  };
  collect(host);
  return tab;
}
async function withTab(sim, options, body) {
  const t = await mountTab(sim, options);
  try { return await body(t); } finally { t.done(); }
}
/** The rows of the table of numbers of a card: [[label, text]]. */
const cardRows = (card) => [...card.querySelectorAll(".st-numbers tbody tr")].map((tr) => [tr.querySelector("th").textContent, tr.querySelector("td").textContent]);
const cardOf = (t, id) => t.q(`.st-card[data-id="${id}"]`);
const compareCalls = (sim) => sim.of("POST", /compare/);
const STATS_CALL = /^api\/rec\/[0-9a-f]{16}\/stats(\?|$)/;                 // the numbers of one walk (not api/stats/variables)
const STATS_QUERY_CALL = /^api\/rec\/[0-9a-f]{16}\/stats\?/;
const STATS_PLAIN_CALL = /^api\/rec\/[0-9a-f]{16}\/stats$/;

/** Catches the files that the tab hands to the browser (an anchor with a download name) without letting the browser save them. */
function interceptDownloads() {
  const saved = [];
  const blobs = new Map();
  const realClick = HTMLAnchorElement.prototype.click;
  const realCreate = URL.createObjectURL;
  HTMLAnchorElement.prototype.click = function () {
    if (this.hasAttribute("download")) { saved.push({ name: this.download, blob: blobs.get(this.href) || null }); return undefined; }
    return realClick.call(this);
  };
  URL.createObjectURL = function (blob) { const u = realCreate.call(URL, blob); blobs.set(u, blob); return u; };
  return { saved, restore() { HTMLAnchorElement.prototype.click = realClick; URL.createObjectURL = realCreate; } };
}

// ================================================================= A. the pure functions (no page)

add("pure: the entry in features.js, the gate of the drawer and the nouns of api.js", async () => {
  const [{ TABS }, { visibleTabs }, a] = await Promise.all([import("../js/features.js"), import("../js/analysis.js"), api()]);
  eq(TABS.find((x) => x.id === "stats"), { id: "stats", label: "Statistics", module: "./statistics.js", feature: "stats" }, "the entry of features.js");
  eq(TABS.filter((x) => x.feature === "stats").length, 1, "one entry");
  eq(TABS.map((x) => x.id), ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "stimulus", "live", "voice", "face"], "the tabs in their order");   // "stimulus", "live", "voice" and "face" are the tabs of optional features (Phases 6, 7, 8 and 9): in this list, but shown only when the session names their feature
  eq(new Set(TABS.map((x) => x.id)).size, TABS.length, "unique ids");
  check(TABS.length <= 11, "the drawer is built for at most eleven tabs");
  eq(visibleTabs(TABS, { features: ["metrics", "alignment", "aoi", "clap_sync"] }).map((x) => x.id), ["metrics", "gaze", "alignment", "aoi", "clap"], "without the feature: no Statistics tab");
  eq(visibleTabs(TABS, { features: ["metrics", "stats"] }).map((x) => x.id), ["metrics", "gaze", "stats"], "with it");
  eq(visibleTabs(TABS, {}).map((x) => x.id).includes("stats"), true, "a session without a list shows every tab (the tab then explains itself)");
  eq([S.statsAvailable({ features: ["stats"] }), S.statsAvailable({ features: ["aoi"] }), S.statsAvailable({}), S.statsAvailable(null), S.statsAvailable({ features: "stats" })], [true, false, false, false, false], "the gate of the tab is strict");
  // api.js names the new routes in plain words; a path never appears in a message
  const real = window.fetch;
  try {
    window.fetch = async () => new Response("{}", { status: 404, headers: { "Content-Type": "application/json" } });
    for (const [path, what] of [[`api/rec/${RID}/stats?t0=1&t1=2`, "the statistics"], [`api/rec/${RID}/export/tidy_long.csv?style=csv`, "the long table"], [`api/rec/${RID}/export/walks_wide.csv?style=csv`, "the wide table"],
      [`api/rec/${RID}/export/codebook.csv?style=csv`, "the codebook"], ["api/stats/bundle.zip?style=csv", "the zip file with the tables"], ["api/stats/compare", "the comparison"],
      ["api/stats/variables", "the list of measures"], ["api/stats/labels", "the labels of your marks"]]) {
      let message = "";
      try { await a.getJson(path); } catch (e) { message = e.message; }
      check(message.startsWith(`GazeWake could not find ${what}.`), `${path}: ${message}`);
      check(!message.includes(RID) && !message.includes("api/"), `${path}: the message shows an address: ${message}`);
    }
  } finally {
    window.fetch = real;
  }
});

add("pure: buildStatsModel writes the signals and numbers as plain texts (rounding by size, 'no data' for what is missing, nothing made up from no values)", async () => {
  const { makeFmt } = await import("../js/transport.js");
  const fmt = makeFmt({ tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n) });
  const m = S.buildStatsModel(statsAnswer(), { label: "The walk" }, fmt);
  eq(m.span, "From 10:00:01 to 10:01:01 UTC (1 min)", "the span: 1000 ms and 61000 ms after 10:00:00, 60 s");
  eq(m.rows.map((r) => [r.id, r.name, r.unit, r.group, r.empty]), [["air_temp", "Air temperature", "°C", "Weather", false], ["heart_rate", "Heart rate", "bpm", "Wristband", false], ["skin_temp", "Skin temperature", "°C", "Weather", true]], "the rows");
  // 31.25: between 10 and 100, one decimal, half up: "31.3"; 0.5: two decimals, zeros dropped: "0.5"; 0.9677 of the values are there: "97 %"; 152.3456 is 100 or more: no decimals
  eq(m.rows[0].cells, { n: "5", missing: "0", covers: "100 %", mean: "31.3", sd: "0.5", median: "31.2", q1: "31", q3: "31.6", min: "30.5", max: "32" }, "the first row");
  eq(m.rows[1].cells, { n: "60", missing: "2", covers: "97 %", mean: "152", sd: "12.5", median: "150", q1: "140", q3: "160", min: "120", max: "180" }, "the second row");
  eq(m.rows[2].cells, { n: "0", missing: "5", covers: "no data", mean: "no data", sd: "no data", median: "no data", q1: "no data", q3: "no data", min: "no data", max: "no data" }, "no values: no numbers");
  eq(m.numbers, [{ name: "Fixations per minute", unit: "per min", group: "Eye movement", text: "152" }, { name: "Blinks", unit: "", group: "Eye movement", text: "12" }, { name: "Distance", unit: "m", group: "Route", text: "no data" }],
    "the eye and route numbers ('count' names a kind of number, it is not a unit to print)");
  eq([m.notes, m.how, m.areas, m.maxSegments, m.segmentsTotal, m.segmentsLeftOut], [["Values of 5 steps overlap this stretch."], SPREAD, 0, 200, 3, 0], "notes, the sentence about the spread, areas and the cap of stretches");
  // a damaged answer never gives "NaN", "undefined" or "null" on the screen
  const bad = S.buildStatsModel({ signals: [{ id: "x", n: "7", mean: NaN, sd: Infinity, median: undefined, min: "3", max: {}, q1: null, coverage: "high" }, null, 5] }, null, fmt);
  eq(bad.rows.length, 1, "rows that are not objects are dropped");
  eq(Object.values(bad.rows[0].cells), ["no data", "no data", "no data", "no data", "no data", "no data", "no data", "no data", "no data", "no data"], "numbers that are not numbers are 'no data'");
  eq(S.buildStatsModel(null, null, fmt).rows, [], "no answer, no rows");
  eq(S.buildStatsModel({ rows: [{ id: "v", n: 1, mean: 2 }] }, null, fmt).rows.length, 1, "'rows' is read when 'signals' is missing");
  eq(S.buildStatsModel({ variables: [{ id: "v", n: 1, mean: 2 }] }, null, fmt).rows.length, 1, "'variables' too");
  eq(S.buildStatsModel({ areas: [{}, {}] }, null, fmt).areas, 2, "areas are counted");
  // the cap of stretches per walk, said in the words of the numbers of the server
  eq(S.segmentsSentence(m), "The downloaded files list up to 200 stretches for each walk: the walk, the whole recording and your marks in time order.", "the cap, said once");
  eq(S.segmentsSentence({ maxSegments: 2, segmentsTotal: 5, segmentsLeftOut: 3 }), "This walk has 5 stretches, more than the 2 that the downloaded files list. The last 3 are left out of the files.", "a walk with more stretches than the cap");
  eq(S.segmentsSentence({ maxSegments: 4, segmentsTotal: 5, segmentsLeftOut: 1 }), "This walk has 5 stretches, more than the 4 that the downloaded files list. The last one is left out of the files.", "one left out");
  eq(S.segmentsSentence({ maxSegments: 2, segmentsTotal: 5, segmentsLeftOut: null }), "This walk has 5 stretches, more than the 2 that the downloaded files list. The last 3 are left out of the files.", "5 - 2 = 3 when the server gives no count");
  eq(S.segmentsSentence({ maxSegments: null, segmentsTotal: 5, segmentsLeftOut: 3 }), "", "no cap said: no sentence");
});

add("pure: the measures of a comparison are the fixed ones of the server and the mean of each signal of this walk", () => {
  const list = S.buildVariableList(variablesAnswer(), [{ id: "air_temp", name: "Air temperature", unit: "°C" }, { id: "heart_rate", name: "Heart rate", unit: "bpm" }]);
  eq(list.map((v) => [v.id, v.name, v.unit, v.group, v.poolable]), [
    ["fixations_per_min", "Fixations per minute", "per min", "Eye movement", true], ["blink_count", "Blinks", "", "Eye movement", true], ["fixation_median_ms", "Median fixation duration", "ms", "Eye movement", false],
    ["signal:air_temp", "Air temperature: mean", "°C", "Signals (mean during the walk)", true], ["signal:heart_rate", "Heart rate: mean", "bpm", "Signals (mean during the walk)", true],
  ], "ids are what the server wants in 'variables'; a measure that cannot be built from marks says so");
  eq(S.buildVariableList(null, [{ id: "x", name: "X", unit: "" }]).map((v) => v.id), ["signal:x"], "without the list of the server the signals can still be chosen");
  eq(S.buildVariableList(variablesAnswer(), []).length, 3, "without signals only the fixed ones");
  // a measure the server does not mark is offered; only an explicit false switches it off (the page never guesses that a measure cannot be pooled)
  const odd = S.buildVariableList({ variables: [{ name: "a", label: "A", group: "G" }, { name: "b", label: "B", group: "G", poolable: false }, { name: "c", label: "C", group: "G", poolable: true }] }, []);
  eq(odd.map((v) => [v.id, v.poolable]), [["a", true], ["b", false], ["c", true]], "poolable is false only when the server says false");
});

add("pure: the body of the comparison holds the choice and nothing else", () => {
  const A = [rid16(0), rid16(1)], B = [rid16(2)];
  eq(S.buildCompareBody({ design: "groups", groupA: A, groupB: B, pairs: [{ a: "x", b: "y" }], variables: ["m1", "m2"], style: "excel_de" }),
    { design: "groups", groups: [A, B], variables: ["m1", "m2"], stretch: null, style: "excel_de" }, "groups: no pairs travel with it; the whole walk is stretch null");
  eq(S.buildCompareBody({ design: "paired", groupA: A, groupB: B, pairs: [{ a: rid16(0), b: rid16(1) }, { a: rid16(2), b: rid16(3) }], variables: ["m1"] }),
    { design: "paired", pairs: [[rid16(0), rid16(1)], [rid16(2), rid16(3)]], variables: ["m1"], stretch: null, style: "csv" }, "pairs: no groups travel with it; the style defaults to csv");
  eq(S.buildCompareBody({ design: "groups", groupA: A, groupB: B, variables: ["m"], label: "Shade" }).stretch, { label: "Shade" }, "the marks with a label");
  eq(S.buildCompareBody({ design: "groups", groupA: A, groupB: B, variables: ["m"], label: "   " }).stretch, null, "a label of blanks is no label");
  eq(Object.keys(S.buildCompareBody({ design: "groups", groupA: A, groupB: B, variables: ["m"] })), ["design", "groups", "variables", "stretch", "style"], "the fields, in the order of the server's text");
  const body = S.buildCompareBody({ design: "groups", groupA: A, groupB: B, variables: ["m"] });
  body.groups[0].push("changed");
  eq(A.length, 2, "the body is a copy");
});

add("pure: checkSelection says in plain sentences what is still missing, and ignores empty pair rows", () => {
  const r = [0, 1, 2, 3, 4].map(rid16);
  const ok = (sel) => S.checkSelection(sel);
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [], variables: [] }).problems, ["Choose at least one measure.", "Put at least one walk into group B."], "groups: measure and group B");
  eq(ok({ design: "groups", groupA: [], groupB: [], variables: ["m"] }).problems, ["Put at least one walk into group A.", "Put at least one walk into group B."], "groups: both empty");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[0]], variables: ["m"] }).problems, ["A walk cannot be in both groups."], "the same walk in both groups");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[1]], variables: ["m"] }), { ok: true, problems: [], counts: { a: 1, b: 1, pairs: 0, walks: 2 }, pairs: [] }, "one against one is allowed (the server shows the values only)");
  const many = Array.from({ length: 41 }, (_, i) => rid16(i));
  eq(ok({ design: "groups", groupA: many.slice(0, 21), groupB: many.slice(21), variables: ["m"] }).problems, ["GazeWake compares at most 40 walks at a time. You chose 41."], "41 walks");
  eq(ok({ design: "groups", groupA: many.slice(0, 20), groupB: many.slice(20, 40), variables: ["m"] }).ok, true, "40 walks");
  eq(ok({ design: "groups", groupA: many.slice(0, 3), groupB: many.slice(3, 6), variables: ["m"], maxWalks: 5 }).problems, ["GazeWake compares at most 5 walks at a time. You chose 6."], "the limit of the server is used when it is given");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[1]], variables: ["a", "b", "c"], maxVariables: 2 }).problems, ["Compare at most 2 measures at a time. You chose 3."], "too many measures");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[1]], variables: Array.from({ length: 12 }, (_, i) => `v${i}`) }).ok, true, "12 measures");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[1]], variables: Array.from({ length: 13 }, (_, i) => `v${i}`) }).problems, ["Compare at most 12 measures at a time. You chose 13."], "13 measures");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[1]], variables: ["m"], stretch: "label", label: "" }).problems, ["Choose the label of the marks to use, or choose the whole walk."], "marks without a label");
  eq(ok({ design: "groups", groupA: [r[0]], groupB: [r[1]], variables: ["m"], stretch: "label", label: "Shade" }).ok, true, "marks with a label");
  // pairs
  eq(ok({ design: "paired", pairs: [{ a: "", b: "" }], variables: ["m"] }).problems, ["Add at least one pair with two walks."], "no pair yet");
  eq(ok({ design: "paired", pairs: [{ a: r[0], b: "" }], variables: ["m"] }).problems, ["Pair 1 needs two walks."], "half a pair");
  eq(ok({ design: "paired", pairs: [{ a: r[0], b: r[0] }], variables: ["m"] }).problems, ["Pair 1 has the same walk twice."], "the same walk twice in a pair");
  eq(ok({ design: "paired", pairs: [{ a: r[0], b: r[1] }, { a: r[1], b: r[2] }], variables: ["m"] }).problems, ["A walk can be in one pair only."], "a walk in two pairs");
  const fine = ok({ design: "paired", pairs: [{ a: r[0], b: r[1] }, { a: "", b: "" }, { a: r[2], b: r[3] }], variables: ["m"] });
  eq([fine.ok, fine.counts, fine.pairs], [true, { a: 0, b: 0, pairs: 2, walks: 4 }, [{ a: r[0], b: r[1] }, { a: r[2], b: r[3] }]], "an empty row between two pairs is ignored");
  eq([S.countsSentence("groups", { a: 1, b: 3 }), S.countsSentence("paired", { pairs: 2, walks: 4 }), S.countsSentence("paired", { pairs: 0, walks: 0 })],
    ["Group A: 1 walk. Group B: 3 walks.", "2 pairs (4 walks).", "No pair is complete yet."], "the counts in words");
});

add("pure: a p-value is shown only for the tier that has one, only as the server's text, and never below the floor", () => {
  eq(S.pShown(exploratory()), { p: "0.0159", floor: "0.00794", adjusted: "0.0317" }, "the texts of the server");
  eq(S.pShown(sizeOnly({ p: 0.02, p_text: "0.02", p_adjusted_text: "0.04" })), null, "a p that comes with the size-only tier is not shown");
  eq(S.pShown(valuesOnly({ p_text: "0.5" })), null, "a p that comes with the values-only tier is not shown");
  eq(S.pShown(exploratory({ p_text: null })), null, "no text, no p (the page never writes a p itself)");
  eq(S.pShown(exploratory({ p: 0.0158, p_text: "0.00158" })), { inconsistent: true }, "a p below the floor is not shown");
  eq(S.pShown(exploratory({ p_adjusted_text: "0.0158" })), { inconsistent: true }, "an adjusted p below the p is not shown");
  eq(S.pShown(exploratory({ p_text: "1.5" })), { inconsistent: true }, "a p above 1 is not shown");
  eq(S.pShown(exploratory({ p_text: "abc" })), { inconsistent: true }, "a p that is not a number is not shown");
  eq(S.pShown(exploratory({ floor_text: null, p_adjusted_text: null })), { p: "0.0159", floor: "", adjusted: "" }, "without a floor and an adjusted p the p alone");
  eq(S.pShown(exploratory({ p_text: "0.00794" })), { p: "0.00794", floor: "0.00794", adjusted: "0.0317" }, "a p equal to the floor is allowed");
});

const walks33 = () => walksOf(3, 3);
const request33 = { design: "groups", nA: 3, nB: 3, nPairs: 0 };

add("pure: buildResultModel lays out each tier, isolates a failed or refused measure, says shared sentences once", () => {
  const m = S.buildResultModel(answerOf([AIR()]), request33);
  eq(m.cards.length, 1, "one card");
  const c = m.cards[0];
  eq([c.id, c.name, c.unit, c.state, c.tier, c.tierTitle, c.tierSentence], ["signal:air_temp", "Air temperature: mean", "°C", "ok", "size_only", "Size of the difference, no p-value", OFF_NOTE], "the tier in words, then the sentence of the server");
  eq(c.groups, [{ name: "Group A", n: "3", mean: "2", sd: "1", median: "2", min: "1", max: "3" }, { name: "Group B", n: "3", mean: "5", sd: "1", median: "5", min: "4", max: "6" }], "the two groups");
  eq(c.rows, [
    { label: "Difference, A minus B", text: "-3 °C" }, { label: "95 % interval of the difference", text: "-5.27 to -0.73 °C" },
    { label: "Effect size (Hedges' g)", text: "-2.39" }, { label: "Interval of the effect size", text: "-4.87 to -0.24" },
  ], "difference, interval, effect size, interval: -5.267 -> -5.27, -0.733 -> -0.73, -2.393655 -> -2.39, -4.8712 -> -4.87, -0.2388 -> -0.24");
  eq(c.p, null, "size-only: no p");
  eq(c.notes, [G_NOTE], "the notes that the statements above already say (the meaning, the variance sentence, the status) are not said again; the rest stays with the measure");
  eq(c.values.map((v) => [v.walk, v.side, v.value]), [[walkLabel(0), "Group A", "1 °C"], [walkLabel(1), "Group A", "2 °C"], [walkLabel(2), "Group A", "3 °C"], [walkLabel(3), "Group B", "4 °C"], [walkLabel(4), "Group B", "5 °C"], [walkLabel(5), "Group B", "6 °C"]],
    "the value of each walk, in the order of the request (never sorted)");
  eq(m.statements, ["Two groups of walks are compared: group A has 3 walks, group B has 3 walks.", "Each walk gives its number for the whole walk.", UNIT, VARIANCE, MEANING, STATUS], "the standing statements of a comparison of two groups");
  eq(m.sharedNotes, [], "with one measure nothing is shared (the unit sentence of the server is among the statements)");
  // the status sentence comes from the server when it has one; without one it is said unless the server says the intervals were cross-checked
  eq(S.buildResultModel(answerOf([AIR()], { intervals: { cross_checked: true, sentence: null } }), request33).statements.includes(STATUS), false, "cross-checked: the sentence is left out");
  eq(S.buildResultModel(answerOf([AIR()], { intervals: { cross_checked: false, sentence: null } }), request33).statements.includes(STATUS), true, "not cross-checked and no sentence from the server: the page says it");
  eq(S.buildResultModel(answerOf([AIR()], { intervals: { cross_checked: "yes", sentence: null } }), request33).statements.includes(STATUS), true, "only true counts");
  eq(S.buildResultModel(answerOf([AIR()], { intervals: undefined }), request33).statements.includes(STATUS), true, "no word from the server: the sentence stays");
  eq(S.buildResultModel(answerOf([AIR()], { stretch: { kind: "label", label: "Shade" } }), request33).statements[1], 'Each walk gives its number from its marks with the label "Shade".', "the part of each walk");
  // exploratory: p, adjusted p and floor, in the server's own texts
  const e = S.buildResultModel(answerOf([AIR(exploratory())]), request33).cards[0];
  eq(e.rows.slice(4), [{ label: "p (exploratory)", text: "0.0159" }, { label: "Smallest p-value possible with these walks", text: "0.00794" }], "the p rows of one measure: no adjusted row, the server did not adjust a family of one");
  const family = S.buildResultModel(answerOf([AIR(exploratory()), FIX(exploratory())]), request33).cards[0];
  eq(family.rows.slice(4), [{ label: "p (exploratory)", text: "0.0159" }, { label: "p adjusted for the measures compared together (Holm)", text: "0.0317" }, { label: "Smallest p-value possible with these walks", text: "0.00794" }], "two measures compared together: the p, the adjusted p and the floor");
  eq(e.tierTitle, "Size of the difference, with an exploratory p-value", "the exploratory tier in words");
  // a p that is not allowed
  const wrong = S.buildResultModel(answerOf([AIR(sizeOnly({ p_text: "0.02", p: 0.02 }))]), request33).cards[0];
  eq(wrong.rows.some((r) => /exploratory|Holm|Smallest/.test(r.label)), false, "no p row for a size-only tier");
  const bad = S.buildResultModel(answerOf([AIR(exploratory({ p_text: "0.001" }))]), request33).cards[0];
  eq([bad.p, bad.pProblem, bad.rows.some((r) => r.label === "p (exploratory)")], [null, true, false], "a p below the floor: no p, and a sentence says so");
  // values only
  const v = S.buildResultModel(answerOf([AIR(valuesOnly())]), request33).cards[0];
  eq([v.tierTitle, v.tierSentence, v.rows], ["Values only", VALUES_NOTE, []], "values only: no difference, no interval, no effect size");
  eq(v.groups.map((g) => [g.n, g.mean, g.sd]), [["1", "2", "no data"], ["1", "5", "no data"]], "one walk: the spread is 'no data'");
  // left out walks
  eq(S.buildResultModel(answerOf([AIR(sizeOnly({ left_out_a: 1, left_out_b: 2 }))]), request33).cards[0].leftOut, "Walks left out because they have no value: 1 in group A, 2 in group B.", "walks without a value");
  // a measure that was refused or failed is a card of its own; the others are shown
  const refusal = "'Median fixation duration' is not compared: the median of several stretches is not the median of all their values. GazeWake compares only numbers that follow one fixed rule for combining the stretches of a walk, so that the value of a walk does not depend on how the walk is cut. Use the exported files for this measure.";
  const f = S.buildResultModel(answerOf([entry("fixation_median_ms", "Median fixation duration", "ms", null, [], { status: "refused", message: refusal }),
    entry("blink_count", "Blinks", "count", null, [], { status: "failed", message: "GazeWake could not compare this measure. The other measures are not affected." }), AIR()]), request33);
  eq(f.cards.map((c) => [c.state, c.error, c.tier]), [["refused", refusal, ""], ["failed", "GazeWake could not compare this measure. The other measures are not affected.", ""], ["ok", "", "size_only"]], "the failure stays with its measure");
  // sentences that every measure repeats are said once; one that only one measure has stays with it; the server's notes that are not among the statements are shared
  const special = "Every walk gave the same value, so there is no spread to measure the difference against.";
  const two = S.buildResultModel(answerOf([FIX(), AIR(sizeOnly({ notes: [OFF_NOTE, MEANING, VARIANCE, G_NOTE, special, STATUS] }))]), request33);
  eq([two.sharedNotes, two.cards[0].notes, two.cards[1].notes], [[MANY, G_NOTE], [], [special]], "shared once, special kept; the sentence about chance comes from the server's notes");
  eq(two.cards.map((c) => c.tierSentence), [OFF_NOTE, OFF_NOTE], "the sentence of the tier stays with each measure");
  // the server's sentences (api/stats/variables) win over the page's own
  eq(S.buildResultModel(answerOf([AIR()]), { ...request33, sentences: { unit: "UNIT X", variance: "VARIANCE X", groups: "GROUPS X" } }).statements.slice(2, 5), ["UNIT X", "VARIANCE X", "GROUPS X"], "sentences from the server");
  // warnings, notes of single walks
  const w = walks33();
  w[1].notes = ["A mark with this label lies outside the recording and is not used."];
  w[4].notes = ["A mark with this label lies outside the recording and is not used."];
  const withNotes = S.buildResultModel(answerOf([AIR()], { walks: w, warnings: [{ code: "repeated_participant", text: "Participant P01 has 2 walks in group A. Walks of one person are not independent of each other." }, { code: "x", text: "" }, "A plain sentence." ] }), request33);
  eq(withNotes.warnings, ["Participant P01 has 2 walks in group A. Walks of one person are not independent of each other.", "A plain sentence."], "warnings: the text of each, none empty");
  eq(withNotes.walkNotes, [{ walk: walkLabel(1), text: "A mark with this label lies outside the recording and is not used." }, { walk: walkLabel(4), text: "A mark with this label lies outside the recording and is not used." }], "notes about single walks, with the walk");
  // an answer in a form the page does not know
  eq(S.buildResultModel({ nothing: true }, request33).malformed, true, "no list of measures");
  eq(S.buildResultModel(null, request33).cards, [], "no answer");
  // the unit of a measure is the unit of the measure, 'count' is no unit to print
  eq(S.buildResultModel(answerOf([entry("blink_count", "Blinks", "count", sizeOnly(), [3])]), request33).cards[0].unit, "", "count");
  eq(S.buildResultModel(answerOf([entry("fixations_per_min", "Fixations per minute", "per min", sizeOnly(), [3])]), request33).cards[0].unit, "per min", "per min");
});

add("pure: the adjusted p is shown only when the server adjusted (Holm), never for one measure, where it would be the p itself", () => {
  const rowsOf = (answer) => S.buildResultModel(answer, request33).cards.map((c) => c.rows.map((r) => r.label));
  const adjusted = "p adjusted for the measures compared together (Holm)";
  // one measure: the server fills p_adjusted_text with the p itself and says adjusted: false
  const one = answerOf([AIR(exploratory({ p_adjusted_text: "0.0159" }))], { holm: { method: "Holm", family_size: 1, adjusted: false } });
  eq(rowsOf(one)[0].includes(adjusted), false, "one measure: no adjusted row");
  eq(rowsOf(one)[0].includes("p (exploratory)"), true, "but the p is there");
  // two measures, adjusted: both rows
  const two = answerOf([AIR(exploratory()), FIX(exploratory())], { holm: { method: "Holm", family_size: 2, adjusted: true } });
  eq(rowsOf(two).map((r) => r.includes(adjusted)), [true, true], "two measures, adjusted: shown");
  // the answer says nothing about Holm: decided by the number of measures compared
  const none1 = answerOf([AIR(exploratory({ p_adjusted_text: "0.0159" }))]);
  delete none1.holm;
  eq(rowsOf(none1)[0].includes(adjusted), false, "no word about Holm, one measure: not shown");
  const none2 = answerOf([AIR(exploratory()), FIX(exploratory())]);
  delete none2.holm;
  eq(rowsOf(none2).map((r) => r.includes(adjusted)), [true, true], "no word about Holm, two measures: shown");
  // a refused measure does not count as compared
  const half = answerOf([entry("fixation_median_ms", "Median", "ms", null, [], { status: "refused", message: "No." }), AIR(exploratory({ p_adjusted_text: "0.0159" }))]);
  delete half.holm;
  eq(rowsOf(half)[1].includes(adjusted), false, "one measure compared, one refused: no adjusted row");
});

add("pure: pairs are laid out as pairs (side A and side B, the effect size for pairs, pairs left out, the pair of each walk)", () => {
  const request = { design: "paired", nA: 0, nB: 0, nPairs: 5 };
  const comparison = {
    design: "paired", unit: "walk", n: 5, left_out: 1, n_nonzero: 5, a: desc(5, 4, 1.58, 4, 2, 6), b: desc(5, 1, 1, 1, 0, 2),
    difference: { label: "A minus B", value: 3, se: 0.7071, t: 4.2426, df: 4, conf: 0.95, ci: [1.037, 4.963] },
    effect: { kind: "hedges_g_z", d: 1.897, j: 0.797885, g: 1.5136, d_ci: [0.1, 3.3], g_ci: [0.08, 2.63] },
    tier: "size_only", floor: 0.0625, floor_text: "0.0625", p_floor_max: 0, p: null, p_exact: null, p_adjusted: null, p_label: "p (exploratory)", p_text: null, p_adjusted_text: null, flags: [],
    notes: ["No p-value is shown: p-values are switched off. With 5 walks the smallest p-value this exact test could give is 0.0625. GazeWake shows how big the difference is and how uncertain it is.", PAIRS_MEANING, STATUS],
  };
  const pairWalks = [1, 2, 3, 4, 5].flatMap((p) => [{ slot: "a", pair: p, label: walkLabel(2 * p - 2), participant: null, stretches: 1, notes: [] }, { slot: "b", pair: p, label: walkLabel(2 * p - 1), participant: null, stretches: 1, notes: [] }]);
  const m = S.buildResultModel(answerOf([AIR(comparison, [4, 1, 5, 2, 3, 0, 6, 1, 2, 2])], { design: "paired", walks: pairWalks }), request);
  const c = m.cards[0];
  eq(c.groups.map((g) => [g.name, g.n]), [["A (first walk of each pair)", "5"], ["B (second walk of each pair)", "5"]], "the two sides");
  // the paired example by hand: differences 2 3 1 4 5, mean 3, interval 3 +- 2.7764 x 0.7071 = 1.037 to 4.963, d_z 1.897, g_z 1.514 (the fake's 1.5136 -> 1.51)
  eq(c.rows, [{ label: "Difference, A minus B", text: "3 °C" }, { label: "95 % interval of the difference", text: "1.04 to 4.96 °C" }, { label: "Effect size for pairs (Hedges' g)", text: "1.51" }, { label: "Interval of the effect size", text: "0.08 to 2.63" }], "the rows");
  eq(c.leftOut, "1 pair was left out because a walk of the pair has no value.", "a pair left out");
  eq(c.values.slice(0, 4).map((v) => [v.walk, v.side, v.value]), [[walkLabel(0), "Pair 1, A", "4 °C"], [walkLabel(1), "Pair 1, B", "1 °C"], [walkLabel(2), "Pair 2, A", "5 °C"], [walkLabel(3), "Pair 2, B", "2 °C"]], "each walk with its pair");
  eq(m.statements[0], "5 pairs of walks are compared.", "the design in one sentence (the pairs of the answer, not of the request)");
  eq(m.statements.includes(S.TEXT.pairsVariance), true, "the pairs have their own sentence instead of the variance assumption");
  eq(m.statements.includes(VARIANCE), false, "the equal-spread sentence is for two groups only");
  eq(m.statements.includes(PAIRS_MEANING) && !m.statements.includes(MEANING), true, "the sign of the difference is said for conditions");
  // two pairs: g cannot be given (1 degree of freedom): only d, with its interval
  const two = S.buildResultModel(answerOf([AIR({ ...comparison, effect: { kind: "hedges_g_z", d: 2.5, j: null, g: null, d_ci: [-3.1, 8.4], g_ci: null } })], { design: "paired", walks: pairWalks }), request).cards[0];
  eq(two.rows.slice(2), [{ label: "Effect size for pairs (d)", text: "2.5" }, { label: "Interval of the effect size", text: "-3.1 to 8.4" }], "d when g is not given");
  const none = S.buildResultModel(answerOf([AIR({ ...comparison, difference: { ...comparison.difference, ci: null }, effect: { kind: "hedges_g_z", d: null, g: null, d_ci: null, g_ci: null } })], { design: "paired", walks: pairWalks }), request).cards[0];
  eq(none.rows, [{ label: "Difference, A minus B", text: "3 °C" }, { label: "95 % interval of the difference", text: "not computed" }], "no interval: 'not computed', never a made up one");
});

add("pure: the sentence about the size of a big export says only what follows from the numbers of the server, as a lower bound for the worst case", () => {
  const slow = "Making the files can take a minute or more, because every stretch of every walk has to be worked out. If a file would be too big, GazeWake says so; then choose fewer walks.";
  // 40 walks x 200 stretches = 8000 stretches; each has at least 24 rows (one per fixed measure): 8000 x 24 = 192000 rows in the worst case
  eq(S.workSentence({ walks: 40, maxSegments: 200, perStretch: 24 }),
    `With 40 walks the files can cover up to 8,000 stretches (up to 200 for each walk). Every stretch has at least 24 rows in the long table, and more for each signal, so in the worst case the long table has more than 192,000 rows. ${slow}`, "40 walks");
  // singular words; 1 x 1 x 1 = 1
  eq(S.workSentence({ walks: 1, maxSegments: 1, perStretch: 1 }),
    `With 1 walk the files can cover up to 1 stretches (up to 1 for each walk). Every stretch has at least 1 row in the long table, and more for each signal, so in the worst case the long table has more than 1 rows. ${slow}`, "one of each");
  const general = `With many walks the files can be big. ${slow}`;
  eq(S.workSentence({ walks: 40, maxSegments: null, perStretch: 24 }), general, "without the cap of the server");
  eq(S.workSentence({ walks: 40, maxSegments: 200, perStretch: 0 }), general, "without the number of rows of a stretch");
  eq(S.workSentence({}), general, "nothing known");
  check(!/\bMB\b|bytes|about/.test(S.workSentence({ walks: 40, maxSegments: 200, perStretch: 24 })), "no size in bytes: the page does not know how long a row is");
});

add("pure: the addresses and names of the files, in both styles and both scopes, with the options of the server", () => {
  const long = S.EXPORT_FILES.find((f) => f.key === "tidy_long");
  const zip = S.EXPORT_FILES.find((f) => f.key === "bundle");
  eq(S.EXPORT_FILES.map((f) => f.file), ["tidy_long.csv", "walks_wide.csv", "codebook.csv", "bundle.zip"], "the four files");
  eq(S.exportPath("walk", RID, long, {}), `api/rec/${RID}/export/tidy_long.csv?style=csv`, "this walk");
  eq(S.exportPath("walk", RID, zip, { style: "excel_de" }), `api/rec/${RID}/export/bundle.zip?style=excel_de`, "this walk, Excel style");
  eq(S.exportPath("all", RID, long, { style: "csv" }), "api/stats/tidy_long.csv?style=csv", "all walks: no recording id in the address");
  eq(S.exportPath("walk", RID, long, { style: "anything else" }), `api/rec/${RID}/export/tidy_long.csv?style=csv`, "an unknown style is the plain one");
  eq(S.exportPath("walk", RID, long, { withoutNames: true }), `api/rec/${RID}/export/tidy_long.csv?style=csv&without_names=1`, "without names and clock times");
  eq(S.exportPath("all", RID, long, { style: "excel_de", withoutNames: true, groupA: [rid16(1), rid16(2)], groupB: [rid16(3)] }), `api/stats/tidy_long.csv?style=excel_de&without_names=1&a=${rid16(1)},${rid16(2)}&b=${rid16(3)}`, "only the walks of two groups");
  eq(S.exportPath("all", RID, long, { groupA: [rid16(1)], groupB: [] }), "api/stats/tidy_long.csv?style=csv", "one group alone is not a choice of walks");
  eq(S.exportPath("walk", RID, long, { groupA: [rid16(1)], groupB: [rid16(2)] }), `api/rec/${RID}/export/tidy_long.csv?style=csv`, "the groups never change a file of one walk");
  eq([S.exportFileName("walk", long, "csv"), S.exportFileName("all", long, "excel_de"), S.exportFileName("walk", zip, "csv"), S.exportFileName("all", zip, "excel_de")],
    ["gazewake_one_walk_tidy_long.csv", "gazewake_tidy_long_excel_de.csv", "gazewake_one_walk_statistics_bundle.zip", "gazewake_statistics_bundle_excel_de.zip"], "the names the browser saves (the server's names)");
  check(S.EXPORT_FILES.every((f) => !f.file.includes(RID)), "no file name holds an id");
});

add("pure: the words for a failed comparison, the names of walks in the lists and the labels of marks", async () => {
  const a = await api();
  eq(S.computeErrorText(new a.ApiError("x", 400, { error: "  Walk 3 is in both groups.  ", code: "walk_in_both_groups" })), "Walk 3 is in both groups.", "a refusal: the server's sentence, word for word");
  eq(S.computeErrorText(new a.ApiError("x", 500)), S.TEXT.computeFailed, "a failure: our sentence (api.js would talk of saving and of the disk)");
  eq(S.computeErrorText(new a.ApiError("x", 0)), S.TEXT.computeNoAnswer, "no answer");
  check(S.computeErrorText(new a.ApiError("GazeWake refused this request. out of date", 403)).includes("out of date"), "403: the sentence of api.js");
  eq(S.computeErrorText(new a.ApiError("GazeWake could not find the comparison. This window is out of date.", 404, { error: "Not found." })), "GazeWake could not find the comparison. This window is out of date.", "404: the sentence of api.js, not the body (a 404 means this window was closed)");
  eq(S.computeErrorText(new a.ApiError("That is more data than GazeWake accepts in one go. Try again with less.", 413)), "That is more data than GazeWake accepts in one go. Try again with less.", "413");
  eq(S.computeErrorText(new Error("boom")), S.TEXT.computeFailed, "anything else");
  check(!/disk|saving/i.test(S.TEXT.computeFailed + S.TEXT.computeNoAnswer), "the sentences do not speak of saving or the disk");
  eq(S.displayNames([{ rid: "a", label: "P01" }, { rid: "b", label: "P02" }, { rid: "c", label: "P01" }], "b"), ["P01 (1)", "P02 - this walk", "P01 (2)"], "equal labels are numbered, this walk is marked");
  eq(S.labelChoices({ labels: [{ label: "Shade", walks: 3, stretches: 5 }, { label: "Sun", walks: 1, stretches: 1 }, { label: "", walks: 1, stretches: 1 }, null] }),
    [{ label: "Shade", text: "Shade (3 walks, 5 marks)" }, { label: "Sun", text: "Sun (1 walk, 1 mark)" }], "labels with the number of walks and marks");
  eq(S.labelChoices(null), [], "no answer");
});

add("pure: the words of the tab never give a verdict (no 'significant', 'proves', verbal label of an effect size, normality test, 'no difference')", () => {
  const list = [];
  const walk = (x) => { if (typeof x === "string") list.push(x); else if (Array.isArray(x)) x.forEach(walk); else if (x && typeof x === "object") Object.values(x).forEach(walk); else if (typeof x === "function") list.push(String(x(3))); };
  walk(S.TEXT); walk(S.SERVER_SENTENCES); walk(S.TIER_TITLE);
  for (const f of S.EXPORT_FILES) list.push(f.label, f.hint);
  list.push(S.workSentence({ walks: 40, maxSegments: 200, perStretch: 24 }), S.segmentsSentence({ maxSegments: 5, segmentsTotal: 9, segmentsLeftOut: 4 }));
  check(list.length > 60, `only ${list.length} sentences were scanned`);
  eq(forbiddenIn(list), [], "words that must not appear");
  check(S.P_LABEL === "p (exploratory)", "the label of a p-value");
});

// ================================================================= B. the tab against the fake server

add("tab: without the feature the tab says so in one sentence and asks for nothing", async () => {
  const a = await api();
  for (const features of [[], ["metrics", "aoi"], null]) {
    const sim = fakeServer(a);
    await withTab(sim, { features }, async (t) => {
      eq(t.text(".st-unavailable"), S.TEXT.unavailable, "the sentence");
      eq(t.all("button, input, select").length, 0, "no control");
      eq(sim.st.calls.length, 0, "no request");
      eq(t.handle.state().available, false, "state");
    });
  }
});

add("tab: it asks once for the numbers of the walk (no query for the default stretch) and lays them out as tables with labelled groups", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    eq(sim.of("GET", STATS_CALL).map((c) => c.path), [`api/rec/${RID}/stats`], "one question, with the server's own default stretch");
    eq([sim.of("GET", /^api\/library$/).length, sim.of("GET", /^api\/stats\/variables$/).length, sim.of("GET", /labels/).length], [1, 1, 0], "one question for the library and one for the measures; the labels are asked for only on request");
    t.handle.onShow(); t.handle.onHide(); t.handle.onShow(); t.handle.resize();
    await sleep(60);
    eq(sim.of("GET", STATS_PLAIN_CALL).length, 1, "showing and hiding ask for nothing more");
    const rows = t.all(".st-walk-result .st-table tbody tr:not(.mt-groupname)").map((tr) => [...tr.children].map((c) => c.textContent));
    eq(rows, [
      ["Air temperature (°C)", "5", "0", "100 %", "31.3", "0.5", "31.2", "31", "31.6", "30.5", "32"],
      ["Skin temperature (°C)", "0", "5", "no data", "no data", "no data", "no data", "no data", "no data", "no data", "no data"],
      ["Heart rate (bpm)", "60", "2", "97 %", "152", "12.5", "150", "140", "160", "120", "180"],
    ], "the cells, grouped like the signals of the Metrics tab (the group Weather holds two signals, so they come together before the group Wristband)");
    eq(t.all(".st-walk-result .mt-groupname th").map((th) => th.textContent), ["Weather", "Wristband"], "the signals are grouped");
    eq(t.all(".st-walk-result .st-table thead th").map((th) => th.textContent), S.TABLE_HEAD, "the column names");
    eq(t.all(".st-walk-result .st-table thead th").every((th) => th.getAttribute("scope") === "col"), true, "column headers have a scope");
    eq(t.all(".st-eyenumbers tbody tr").map((tr) => [tr.children[0].textContent, tr.children[1].textContent]), [["Fixations per minute", "152 per min"], ["Blinks", "12"], ["Distance", "no data"]], "the eye and route numbers");
    const box = t.q(".st-walk-result .st-scroll");
    eq([box.getAttribute("role"), box.tabIndex], ["region", 0], "the wide table scrolls in a box that the Tab key reaches");
    check(/From 10:00:01 to 10:01:01 UTC \(1 min\)/.test(t.text(".mt-window")), "the stretch is said in words");
    eq(t.q(".mt-window").getAttribute("aria-live"), "polite", "the stretch line is announced");
    check(t.text(".st-walk-notes").includes("Values of 5 steps overlap this stretch."), "the server's notes are shown");
    check(t.text(".mt-how").includes(SPREAD) && t.text(".mt-how").startsWith("Values is how many values there are."), "the sentence about the spread comes from the server, after ours");
    check(t.text("section").includes("The downloaded files list up to 200 stretches for each walk"), "the cap of stretches is said");
    collect(t.host);
  });
});

add("tab: another stretch asks again with its own times; an answer is never shown for an older question", async () => {
  const a = await api();
  const sim = fakeServer(a, { annotations: [{ id: "a1", lane: "annotations", label: "Park", t0_ms: 10000, t1_ms: 25000, note: "" }] });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    await until(() => t.q('.sg-option[data-id="annotation:a1"]'), 3000, "the annotation is not in the list of stretches");
    t.click('.sg-option[data-id="annotation:a1"]');
    await until(() => sim.of("GET", STATS_QUERY_CALL).length === 1, 3000, "no second question");
    eq(sim.of("GET", STATS_QUERY_CALL)[0].path, `api/rec/${RID}/stats?t0=10000&t1=25000`, "the times of the annotation");
    await t.ready();
    await sleep(40);
    eq(sim.of("GET", STATS_CALL).length, 2, "exactly two questions");
    collect(t.host);
  });
});

add("tab: mounted while hidden it asks for no numbers until it is shown", async () => {
  const a = await api();
  const sim = fakeServer(a);
  const t = await mountTab(sim, { hidden: true });
  try {
    await sleep(160);
    eq(sim.of("GET", STATS_CALL).length, 0, "no question for numbers while the panel is hidden");
    t.host.hidden = false;
    t.handle.onShow();
    await t.ready();
    eq(sim.of("GET", STATS_CALL).length, 1, "one question when it is shown");
  } finally {
    t.done();
  }
});

add("tab: a walk that lies outside the recording says so and the whole recording is used for the numbers", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, { walk: { start_ms: 200000, end_ms: 260000 }, durationMs: 90000 }, async (t) => {
    await t.ready();
    eq(sim.of("GET", STATS_CALL).map((c) => c.path), [`api/rec/${RID}/stats?t0=0&t1=90000`], "the whole recording, with its own times");
    check(t.text(".mt-walknote").startsWith("The walk lies outside the recording"), `the sentence: ${t.text(".mt-walknote")}`);
    collect(t.host);
  });
});

add("tab: a failed question has a plain sentence and a Try again button; a window that was closed has no such button", async () => {
  const a = await api();
  const sim = fakeServer(a);
  sim.st.faults.set("stats", new a.ApiError("GazeWake had a problem reading the statistics. Check that the recording file is still where it was.", 500));
  await withTab(sim, {}, async (t) => {
    await until(() => !t.q(".mt-error").hidden, 3000, "no error shown");
    eq(t.text(".mt-error-text"), "GazeWake had a problem reading the statistics. Check that the recording file is still where it was.", "the sentence of api.js");
    eq(t.q(".mt-error").getAttribute("role"), "alert", "announced");
    collect(t.host);
    t.click(".mt-error .mt-button");
    await until(() => t.q(".mt-error").hidden && t.all(".st-walk-result tbody tr").length > 0, 3000, "no recovery");
  });
  const sim2 = fakeServer(a);
  sim2.st.faults.set("stats", new a.ApiError(`GazeWake could not find the statistics. ${a.STALE_TEXT}`, 404));
  await withTab(sim2, {}, async (t) => {
    await until(() => !t.q(".mt-error").hidden, 3000, "no error shown");
    eq(t.q(".mt-error .mt-button").hidden, true, "asking again cannot help");
    check(t.text(".mt-error-text").includes("closed or restarted"), "the page says what to do");
  });
});

add("tab: leaving the tab stops the questions, coming back asks again once; the tab leaves cleanly", async () => {
  const a = await api();
  const sim = fakeServer(a);
  const t = await mountTab(sim, {});
  try {
    await t.ready();
    t.handle.onHide();
    t.ctx.bus.dispatchEvent(new CustomEvent("data:reloaded"));         // the Alignment tab moved a clock while this tab was hidden
    await sleep(160);
    eq(sim.of("GET", STATS_PLAIN_CALL).length, 1, "nothing is asked while the tab is hidden");
    t.handle.onShow();
    await t.ready();
    eq(sim.of("GET", STATS_PLAIN_CALL).length, 2, "one question when it is shown again");
  } finally {
    t.done();
  }
  check(!t.host.isConnected && !t.q(".st-root"), "destroy removes the tab");
  eq(sim.st.violations, [], "nothing unexpected was asked");
});

add("compare: the library is listed, groups are chosen with one labelled list per walk, and the counts are said", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const rows = t.all(".st-walk");
    eq(rows.length, 6, "one row per walk");
    eq(rows.map((r) => r.querySelector(".st-walkname").textContent), ["P01 - 20 Jul 2027 - this walk", "P02 - 21 Jul 2027", "P03 - 22 Jul 2027", "P04 - 23 Jul 2027", "P05 - 24 Jul 2027", "P06 - 25 Jul 2027"], "the names (the open walk is marked)");
    const first = rows[0].querySelector("select");
    eq([...first.options].map((o) => o.textContent), ["Not used", "Group A", "Group B"], "the choices");
    eq(first.getAttribute("aria-labelledby"), rows[0].querySelector(".st-walkname").id, "the list is named by the walk");
    eq(t.text(".st-counts"), "Group A: 0 walks. Group B: 0 walks.", "counts at the start");
    t.pick(t.walkSelect(rid16(0)), "a");
    t.pick(t.walkSelect(rid16(1)), "a");
    t.pick(t.walkSelect(rid16(5)), "b");
    eq(t.text(".st-counts"), "Group A: 2 walks. Group B: 1 walk.", "counts follow the choices");
    check(t.text(".st-todo").startsWith("To compare you still need to: Choose at least one measure."), `the to-do says what is missing: ${t.text(".st-todo")}`);
    eq(t.all(".st-vargroup-title").map((x) => x.textContent), ["Eye movement", "Signals (mean during the walk)"], "the measures are those of the server and the signals of this walk, in groups");
    eq(t.all(".st-var").map((x) => x.textContent), ["Fixations per minute (per min)", "Blinks", "Median fixation duration (ms) - not compared here (see the files)", "Air temperature: mean (°C)", "Heart rate: mean (bpm)", "Skin temperature: mean (°C)"], "the measures (the median cannot be pooled: the server refuses it, so the page offers it switched off)");
    t.check("signal:air_temp");
    check(t.text(".st-todo") === "", "everything needed is chosen: no to-do");
    t.click(".st-fieldset.st-vars .mt-button");
    eq(t.handle.state().vars, [], "'Choose none' unchecks all");
    t.click(".st-walks-box > .mt-button:last-child");
    eq(t.text(".st-counts"), "Group A: 0 walks. Group B: 0 walks.", "'Clear the choices' empties the groups");
    eq(sim.of("POST", /./).length, 0, "choosing sends nothing");
    collect(t.host);
  });
});

add("compare: two groups are sent as the choice and nothing else, one request for all measures, and the answer is laid out with the tier of each measure", async () => {
  const a = await api();
  const lib = makeLibrary(6);
  const sim = fakeServer(a, { library: lib });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(3, 3);
    t.check("signal:air_temp");
    t.check("fixations_per_min");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result shown");
    eq(compareCalls(sim).length, 1, "one request for both measures (the adjustment for several measures needs them together)");
    eq(sim.st.bodies[0], { design: "groups", groups: [[rid16(0), rid16(1), rid16(2)], [rid16(3), rid16(4), rid16(5)]], variables: ["fixations_per_min", "signal:air_temp"], stretch: null, style: "csv" },
      "the body: the order of the walks and of the measures is the order of the lists");
    eq(Object.keys(sim.st.bodies[0]), ["design", "groups", "variables", "stretch", "style"], "no other field");
    eq(t.all(".st-card-title").map((x) => x.textContent), ["Fixations per minute (per min)", "Air temperature: mean (°C)"], "one card per measure, in the order of the answer");
    const air = cardOf(t, "signal:air_temp");
    eq(air.dataset.tier, "size_only", "the tier");
    check(air.querySelector(".st-tier strong").textContent === "Size of the difference, no p-value" && air.querySelector(".st-tier").textContent.includes(OFF_NOTE), "the tier in words, then the sentence of the server");
    eq(cardRows(air), [["Difference, A minus B", "-3 °C"], ["95 % interval of the difference", "-5.27 to -0.73 °C"], ["Effect size (Hedges' g)", "-2.39"], ["Interval of the effect size", "-4.87 to -0.24"]], "the numbers of the card");
    eq([...air.querySelectorAll(".st-groups tbody tr")].map((tr) => [...tr.children].map((c) => c.textContent)), [["Group A", "3", "2", "1", "2", "1", "3"], ["Group B", "3", "5", "1", "5", "4", "6"]], "n and the spread of each group");
    check(!air.textContent.includes("p (exploratory)"), "no p-value while the tier has none");
    const details = air.querySelector("details.st-values");
    check(details && !details.open, "the value of each walk is there, folded");
    eq(details.querySelector("summary").textContent, "Value of each walk (6)", "how many");
    eq([...details.querySelectorAll("tbody tr")].map((tr) => [...tr.children].map((c) => c.textContent)), [
      [walkLabel(0), "Group A", "1 °C"], [walkLabel(1), "Group A", "2 °C"], [walkLabel(2), "Group A", "3 °C"], [walkLabel(3), "Group B", "4 °C"], [walkLabel(4), "Group B", "5 °C"], [walkLabel(5), "Group B", "6 °C"],
    ], "every walk with its value, in the order of the request");
    const results = t.text(".st-results");
    for (const s of [UNIT, VARIANCE, STATUS, MANY, "Two groups of walks are compared: group A has 3 walks, group B has 3 walks.", "Each walk gives its number for the whole walk."]) check(results.includes(s), `the comparison states: ${s}`);
    eq(results.split(MEANING).length - 1, 1, "the sentence about the sign of the difference is said once, not once per measure");
    eq(results.split(G_NOTE).length - 1, 1, "a sentence every measure repeats is said once");
    eq(results.split(UNIT).length - 1, 1, "the unit sentence of the server is said once");
    check(t.q(".st-results .st-method") && t.q(".st-read"), "how it was made and how to read it are there");
    eq(document.activeElement === t.q(".st-results h4"), true, "the focus moves to the result");
    eq(t.q(".st-status").textContent, "", "the status is empty again");
    eq(t.handle.state().comparing, false, "not busy");
    collect(t.host);
  });
});

add("compare: the standing sentences come from the server when it has them, and the status of the intervals goes only when the server says they were checked", async () => {
  const a = await api();
  await withTab(fakeServer(a), {}, async (t) => {
    await t.ready();
    const standing = t.all(".st-standing li").map((x) => x.textContent);
    eq(standing, [UNIT, VARIANCE, STATUS], "the unit, the variance assumption and the status of the intervals, before any comparison");
    check(t.text(".st-section:nth-of-type(2)").includes("GazeWake can tell that two walks come from the same person only when the recordings are in the study folder layout"), "the limit of the participant check is said");
    check(t.text(".st-section:nth-of-type(2)").includes("a walk counts once, however long it was"), "the unit is said");
    eq(t.q(".st-results").hidden, true, "no result yet");
  });
  const own = fakeServer(a, { variables: variablesAnswer({ sentences: { unit: "UNIT FROM THE SERVER", variance: "VARIANCE FROM THE SERVER" }, intervals: { cross_checked: true, sentence: null } }) });
  await withTab(own, {}, async (t) => {
    await t.ready();
    eq(t.all(".st-standing li").map((x) => x.textContent), ["UNIT FROM THE SERVER", "VARIANCE FROM THE SERVER"], "the sentences of the server, and no status sentence for checked intervals");
  });
  const down = fakeServer(a, { library: makeLibrary(6), compare: () => answerOf([AIR(sizeOnly({ notes: [OFF_NOTE, MEANING, VARIANCE, G_NOTE] }))], { intervals: { cross_checked: true, sentence: null } }) });
  await withTab(down, {}, async (t) => {
    await t.ready();
    t.groups(1, 1); t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    check(!t.text(".st-standing").includes("not cross-checked") && !t.text(".st-results").includes("not cross-checked"), "checked intervals: the sentence is gone everywhere");
  });
  const failing = fakeServer(a);
  failing.st.faults.set("variables", new a.ApiError("GazeWake had a problem reading the list of measures.", 500));
  await withTab(failing, {}, async (t) => {
    await t.ready();
    eq(t.text(".st-vars .st-note"), S.TEXT.varsFailed, "the list of measures could not be loaded: a sentence says so");
    eq(t.all(".st-var").length, 3, "the signals of this walk can still be chosen");
    check(t.all(".st-standing li").map((x) => x.textContent).includes(STATUS), "the page still says what it knows about the intervals");
  });
});

add("compare: a p-value appears only for the exploratory tier, as the server wrote it, with its floor, never for another tier", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(10), compare: () => answerOf([AIR(exploratory()), FIX(sizeOnly({ p: 0.01, p_text: "0.01", p_adjusted_text: "0.02" })),
    entry("blink_count", "Blinks", "count", exploratory({ p_text: "0.001" }))], { walks: walksOf(5, 5) }) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(5, 5);
    ["signal:air_temp", "fixations_per_min", "blink_count"].forEach((id) => t.check(id));
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result shown");
    eq(cardRows(cardOf(t, "signal:air_temp")).slice(4), [["p (exploratory)", "0.0159"], ["p adjusted for the measures compared together (Holm)", "0.0317"], ["Smallest p-value possible with these walks", "0.00794"]], "p, adjusted p and floor: the texts of the server");
    eq(cardOf(t, "signal:air_temp").dataset.tier, "exploratory_p", "tier");
    eq(cardRows(cardOf(t, "fixations_per_min")).some(([l]) => /p \(|Holm|Smallest/.test(l)), false, "a p that arrives with the size-only tier is not shown");
    check(!/\b0\.02\b/.test(cardOf(t, "fixations_per_min").textContent) && !/\b0\.01\b/.test(cardOf(t, "fixations_per_min").textContent), "its numbers are not on the screen at all");
    const bad = cardOf(t, "blink_count");
    eq(cardRows(bad).some(([l]) => l === "p (exploratory)"), false, "a p below the floor (0.001 against 0.00794) is not shown");
    check(bad.textContent.includes(S.TEXT.pInconsistent), "and a sentence says so");
    // read back from the screen: floor <= p <= adjusted p, in the numbers a person reads
    const rows = Object.fromEntries(cardRows(cardOf(t, "signal:air_temp")).map(([l, x]) => [l, Number(x)]));
    const floor = rows["Smallest p-value possible with these walks"], p = rows["p (exploratory)"], adjusted = rows["p adjusted for the measures compared together (Holm)"];
    check(floor <= p && p <= adjusted && adjusted <= 1, `floor ${floor}, p ${p}, adjusted ${adjusted}`);
    collect(t.host);
  });
});

add("compare: one walk against one walk shows the values only - no difference, no interval, no effect size, no p-value - and says why", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(1, 1);
    t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result shown");
    const card = cardOf(t, "signal:air_temp");
    eq(card.dataset.tier, "values_only", "the tier");
    eq(card.querySelector(".st-tier strong").textContent, "Values only", "in words");
    check(card.querySelector(".st-tier").textContent.includes(VALUES_NOTE), "the sentence of the server says why");
    eq(cardRows(card), [], "no difference, no interval, no effect size");
    check(!/p \(exploratory\)|Holm|Smallest p-value/.test(card.textContent), "no p-value");
    eq([...card.querySelectorAll(".st-groups tbody tr")].map((tr) => [...tr.children].map((c) => c.textContent)), [["Group A", "1", "2", "no data", "2", "2", "2"], ["Group B", "1", "5", "no data", "5", "5", "5"]], "the values, the spread is 'no data' for one walk");
    eq(card.querySelector("summary").textContent, "Value of each walk (2)", "and each walk's value is there");
    collect(t.host);
  });
});

add("compare: a measure that fails or is refused stays on its own card, the others are shown, the warnings come first, and a server refusal is shown word for word", async () => {
  const a = await api();
  const refusal = "'Median fixation duration' is not compared: the median of several stretches is not the median of all their values. GazeWake compares only numbers that follow one fixed rule for combining the stretches of a walk, so that the value of a walk does not depend on how the walk is cut. Use the exported files for this measure.";
  const sim = fakeServer(a, { library: makeLibrary(6), compare: () => answerOf([entry("fixation_median_ms", "Median fixation duration", "ms", null, [], { status: "refused", message: refusal, poolable: false }),
    entry("blink_count", "Blinks", "count", null, [], { status: "failed", message: "GazeWake could not compare this measure. The other measures are not affected." }), AIR()],
  { warnings: [{ code: "repeated_participant", text: "Participant P01 has 2 walks in group A. Walks of one person are not independent of each other." }, { code: "not_poolable", text: refusal }], notes: [UNIT, MANY, INDEPENDENCE] }) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(3, 3);
    t.check("fixation_median_ms"); t.check("blink_count"); t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result shown");
    const refused = cardOf(t, "fixation_median_ms"), failed = cardOf(t, "blink_count");
    eq([refused.dataset.state, refused.querySelector(".st-error").textContent], ["refused", refusal], "the refusal and its sentence");
    eq([failed.dataset.state, failed.querySelector(".st-error").textContent], ["failed", "GazeWake could not compare this measure. The other measures are not affected."], "the failure and its sentence");
    check(cardOf(t, "signal:air_temp").querySelector(".st-numbers"), "the other measure is shown");
    // the warning about a participant who appears twice comes BEFORE the numbers
    const warn = t.q(".st-warnings");
    check(warn && warn.textContent.includes("Participant P01 has 2 walks in group A."), "the warning of the server");
    check(warn.compareDocumentPosition(t.q(".st-card")) & Node.DOCUMENT_POSITION_FOLLOWING, "it stands above the first measure");
    check(t.text(".st-shared").includes(INDEPENDENCE), "the sentence about independence comes with it");
    collect(t.host);
  });
  // a refusal
  const refuse = fakeServer(a, { library: makeLibrary(6), compare: () => { throw new a.ApiError("A walk cannot be in both groups.", 400, { error: "A walk cannot be in both groups.", code: "walk_in_both_groups" }); } });
  await withTab(refuse, {}, async (t) => {
    await t.ready();
    t.groups(1, 1); t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => /both groups/.test(t.text(".st-status")), 3000, "no sentence");
    eq(t.text(".st-status"), "A walk cannot be in both groups.", "the sentence of the server, word for word");
    eq(t.q(".st-status").dataset.state, "error", "marked as an error");
    eq(t.q(".st-results").hidden, true, "no result under a refusal");
  });
  // a failure of the server, and silence
  for (const [error, expected] of [[new a.ApiError("GazeWake had a problem saving the comparison. Check that the disk has room and the folder is still there, then try again.", 500), S.TEXT.computeFailed], [new a.ApiError("GazeWake did not answer while saving the comparison.", 0), S.TEXT.computeNoAnswer]]) {
    const broken = fakeServer(a, { library: makeLibrary(6), compare: () => { throw error; } });
    await withTab(broken, {}, async (t) => {
      await t.ready();
      t.groups(1, 1); t.check("signal:air_temp");
      t.click(".st-primary");
      await until(() => t.text(".st-status") === expected, 3000, `the sentence ${expected}`);
      check(!/disk|saving/.test(t.text(".st-status")), "no word about saving or the disk");
    });
  }
  // an answer in a form the page does not know
  const odd = fakeServer(a, { library: makeLibrary(6), compare: () => ({ unexpected: true }) });
  await withTab(odd, {}, async (t) => {
    await t.ready();
    t.groups(1, 1); t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => !t.q(".st-results").hidden, 3000, "nothing shown");
    eq(t.text(".st-results"), S.TEXT.noAnswerShape, "a sentence says that the page does not know this answer");
  });
});

add("compare: a refusal before sending (nothing chosen, more than 40 walks, too many measures) has a plain sentence and sends nothing", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(45) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    eq(t.all(".st-walk").length, 45, "all walks of the library are listed");
    t.click(".st-primary");
    check(t.text(".st-status").startsWith("Not yet. Choose at least one measure."), t.text(".st-status"));
    t.check("signal:air_temp");
    for (let i = 0; i < 41; i++) t.pick(t.walkSelect(rid16(i)), i % 2 ? "a" : "b");
    t.click(".st-primary");
    check(t.text(".st-status").includes("GazeWake compares at most 40 walks at a time. You chose 41."), t.text(".st-status"));
    eq(compareCalls(sim).length, 0, "nothing was sent");
    t.pick(t.walkSelect(rid16(40)), "");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "40 walks are sent");
    eq(sim.st.bodies[0].groups.flat().length, 40, "40 walks");
  });
  const few = fakeServer(a, { library: makeLibrary(6), variables: variablesAnswer({ limits: { max_walks: 40, max_variables: 2, max_segments: 200, max_label_chars: 200 } }) });
  await withTab(few, {}, async (t) => {
    await t.ready();
    t.groups(1, 1);
    ["signal:air_temp", "signal:heart_rate", "fixations_per_min"].forEach((id) => t.check(id));
    t.click(".st-primary");
    eq(t.text(".st-status"), "Not yet. Compare at most 2 measures at a time. You chose 3.", "the limit of the server is used");
    eq(compareCalls(few).length, 0, "nothing was sent");
  });
});

add("compare: after a result, changing a choice marks it out of date and keeps it on the screen; Compare works it out again", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(3, 3);
    t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    eq(t.q(".st-results").dataset.stale, undefined, "fresh");
    t.pick(t.walkSelect(rid16(2)), "");
    eq([t.q(".st-results").dataset.stale, t.text(".st-status")], ["true", S.TEXT.stale], "a changed walk: out of date, said in words");
    check(t.q(".st-card"), "the old numbers stay on the screen");
    eq(t.handle.state().resultStale, true, "state");
    t.click(".st-primary");
    await until(() => t.q(".st-results").dataset.stale === undefined && compareCalls(sim).length === 2, 3000, "no fresh result");
    eq(sim.st.bodies[1].groups[0], [rid16(0), rid16(1)], "the new choice was sent");
    t.check("fixations_per_min");
    eq(t.q(".st-results").dataset.stale, "true", "a changed measure: out of date");
    t.click(".st-primary");
    await until(() => t.q(".st-results").dataset.stale === undefined && compareCalls(sim).length === 3, 3000, "no third result");
    t.ctx.bus.dispatchEvent(new CustomEvent("data:reloaded"));             // a clock was moved in the Alignment tab: every number may have changed
    eq(t.q(".st-results").dataset.stale, "true", "a moved clock: out of date");
  });
});

add("compare: Cancel drops the answer that arrives later; the next Compare works", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(1, 1); t.check("signal:air_temp");
    let release;
    sim.st.held.set("compare", new Promise((r) => { release = r; }));
    t.click(".st-primary");
    await until(() => t.handle.state().comparing, 2000, "not busy");
    eq([t.q(".st-primary").disabled, t.q(".st-results").getAttribute("aria-busy"), t.text(".st-status")], [true, "true", S.TEXT.working], "while it works: the button is off, the area is busy, the status is announced");
    eq(t.q(".st-primary + .mt-button").hidden, false, "Cancel is there");
    t.click(".st-primary + .mt-button");
    eq([t.text(".st-status"), t.q(".st-primary").disabled, t.handle.state().comparing], [S.TEXT.stopped, false, false], "stopped");
    release();
    sim.st.held.delete("compare");
    await sleep(80);
    eq([t.q(".st-card"), t.q(".st-results").hidden], [null, true], "the late answer was dropped");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result after the second try");
  });
});

add("compare: pairs - each pair has two walks, a walk can be in one pair only, empty rows are ignored, the body holds the pairs", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.click('input[type="radio"][value="paired"]');
    eq([t.q(".st-walklist").hidden, t.q(".st-pairs").hidden], [true, false], "the pairs are shown, the groups are hidden");
    check(t.text(".st-standing").includes(S.TEXT.pairsVariance) && !t.text(".st-standing").includes("both groups vary equally"), "the standing statement is the one for pairs");
    const pair = (i, side) => t.q(`select[data-pair="${i}"][data-side="${side}"]`);
    t.pick(pair(0, "a"), rid16(0));
    check(t.text(".st-todo").includes("Pair 1 needs two walks."), t.text(".st-todo"));
    t.pick(pair(0, "b"), rid16(1));
    t.click(".st-pairs > .mt-button");                              // Add a pair
    eq(t.all(".st-pair").length, 2, "a second pair");
    eq(document.activeElement === pair(1, "a"), true, "the focus goes to the new pair");
    const option = (sel, v) => [...sel.options].find((o) => o.value === v);
    eq([option(pair(1, "a"), rid16(0)).disabled, option(pair(1, "b"), rid16(1)).disabled, option(pair(1, "a"), rid16(2)).disabled], [true, true, false], "a walk that is in a pair is not on offer in another");
    t.click(".st-pairs > .mt-button");                              // a third row stays empty
    t.pick(pair(1, "a"), rid16(2));
    t.pick(pair(1, "b"), rid16(3));
    t.check("signal:air_temp");
    eq(t.text(".st-counts"), "2 pairs (4 walks).", "the counts");
    eq(t.all(".st-pairhead .mt-button").map((b) => b.getAttribute("aria-label")), ["Remove pair 1", "Remove pair 2", "Remove pair 3"], "named buttons");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    eq(sim.st.bodies[0], { design: "paired", pairs: [[rid16(0), rid16(1)], [rid16(2), rid16(3)]], variables: ["signal:air_temp"], stretch: null, style: "csv" }, "the body");
    eq(t.text(".st-method li:first-child"), "2 pairs of walks are compared.", "the design in one sentence");
    t.click(".st-pairhead .mt-button");                             // remove pair 1
    eq(t.all(".st-pair").length, 2, "removed");
    eq(option(pair(0, "a"), rid16(0)).disabled, false, "its walks are free again");
    eq(document.activeElement === t.q(".st-pairs > .mt-button"), true, "the focus stays in the pairs");
    collect(t.host);
  });
});

add("compare: the marks of a label - the labels are looked up only on request, a measure that cannot be pooled is off in every stretch, the body holds the label", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    eq(sim.of("GET", /labels/).length, 0, "the labels are not asked for while the whole walk is the stretch");
    eq([t.q(".st-labelrow").hidden, t.q('input[name$="-stretch"][value="walk"]').checked], [true, true], "the whole walk is the default");
    t.groups(2, 2);
    const wholeMedian = t.box("fixation_median_ms");
    eq([wholeMedian.disabled, wholeMedian.checked, wholeMedian.parentElement.textContent], [true, false, "Median fixation duration (ms) - not compared here (see the files)"], "the whole walk: the server refuses a median whatever the stretch, so the page switches it off and says so");
    t.check("fixation_median_ms");
    eq(wholeMedian.checked, false, "and it cannot be ticked");
    t.check("signal:air_temp");
    t.click('input[name$="-stretch"][value="label"]');
    eq(t.q(".st-labelrow").hidden, false, "the label choice is shown");
    eq(sim.of("GET", /labels/).length, 0, "choosing the marks asks for nothing yet");
    const median = t.box("fixation_median_ms");
    eq([median.disabled, median.checked, median.parentElement.textContent], [true, false, "Median fixation duration (ms) - not compared here (see the files)"], "the same for the marks of a label");
    check(t.text(".st-todo").includes("Choose the label of the marks to use, or choose the whole walk."), t.text(".st-todo"));
    t.click(".st-labelrow .mt-button");
    await until(() => !t.q(".st-labelrow .st-pairfield").hidden, 3000, "no labels");
    eq(sim.of("GET", /labels/).length, 1, "one question, on request");
    eq([...t.q(".st-labelrow select").options].map((o) => [o.value, o.textContent]), [["", "Choose a label"], ["Shade", "Shade (3 walks, 5 marks)"], ["Sun", "Sun (2 walks, 4 marks)"]], "the labels with the number of walks and marks");
    t.pick(t.q(".st-labelrow select"), "Shade");
    check(!t.text(".st-todo").includes("label"), "nothing is missing any more");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    eq(sim.st.bodies[0], { design: "groups", groups: [[rid16(0), rid16(1)], [rid16(2), rid16(3)]], variables: ["signal:air_temp"], stretch: { label: "Shade" }, style: "csv" }, "the label travels, and the measure that is off does not");
    // back to the whole walk: the measure is on again, as it was chosen
    t.click('input[name$="-stretch"][value="walk"]');
    eq([t.q(".st-labelrow").hidden, t.box("fixation_median_ms").disabled, t.box("fixation_median_ms").checked], [true, true, false], "the whole walk: still off");
    collect(t.host);
  });
  const none = fakeServer(a, { library: makeLibrary(6), labels: { labels: [], walks_checked: 6, walks_unavailable: 1, walks_left_out: 0, note: "One recording could not be opened, so its marks are not counted." } });
  await withTab(none, {}, async (t) => {
    await t.ready();
    t.click('input[name$="-stretch"][value="label"]');
    t.click(".st-labelrow .mt-button");
    await until(() => /None of the recordings/.test(t.text(".st-labelrow .st-note")), 3000, "no sentence");
    eq(t.text(".st-labelrow .st-note"), `${S.TEXT.labelsNone} One recording could not be opened, so its marks are not counted.`, "no labels: a sentence, with the note of the server");
    eq(t.q(".st-labelrow .st-pairfield").hidden, true, "no list to choose from");
  });
  const failing = fakeServer(a, { library: makeLibrary(6) });
  failing.st.faults.set("labels", new a.ApiError("The labels could not be looked up because the notes of a recording cannot be read.", 500, { error: "The labels could not be looked up because the notes of a recording cannot be read." }));
  await withTab(failing, {}, async (t) => {
    await t.ready();
    t.click('input[name$="-stretch"][value="label"]');
    t.click(".st-labelrow .mt-button");
    await until(() => /could not be looked up/.test(t.text(".st-labelrow .st-note")), 3000, "no sentence");
    eq(t.text(".st-labelrow .st-note"), "The labels could not be looked up because the notes of a recording cannot be read.", "the sentence of the server");
    eq(t.q(".st-labelrow .mt-button").disabled, false, "and the button works again");
  });
});

add("download: the style is remembered, the file is fetched as bytes (the BOM survives), named for its scope and style, and handed to the browser", async () => {
  const a = await api();
  a.prefs.remove("stats.style");
  const sim = fakeServer(a);
  const spy = interceptDownloads();
  try {
    await withTab(sim, {}, async (t) => {
      await t.ready();
      eq([t.q('input[name$="-style"][value="csv"]').checked, t.q('input[name$="-style"][value="excel_de"]').checked], [true, false], "the plain style at first");
      t.click('input[name$="-style"][value="excel_de"]');
      eq(a.prefs.get("stats.style"), "excel_de", "the choice is remembered");
      const button = t.q('.st-filelist button[data-scope="walk"][data-file="tidy_long"]');
      eq(button.textContent, "Long table (CSV)", "the button");
      check(button.getAttribute("aria-describedby") && document.getElementById(button.getAttribute("aria-describedby")).textContent.includes("One row for each stretch and measure"), "the button is described");
      t.click(button);
      await until(() => spy.saved.length === 1, 3000, "nothing was saved");
      eq(sim.of("BIN", /./).map((c) => c.path), [`api/rec/${RID}/export/tidy_long.csv?style=excel_de`], "the address");
      const file = spy.saved[0];
      eq(file.name, "gazewake_one_walk_tidy_long_excel_de.csv", "the name");
      const bytes = new Uint8Array(await file.blob.arrayBuffer());
      eq(Array.from(bytes), [0xef, 0xbb, 0xbf, 0x61, 0x3b, 0x62, 0x0d, 0x0a], "the bytes are the bytes of the server: BOM, a;b, CR LF");
      eq(file.blob.type, "text/csv;charset=utf-8", "the type");
      eq(t.text(".st-section:last-of-type > .st-status"), S.TEXT.saved, "said in words");
      eq(button.disabled, false, "the button works again");
      t.click('.st-filelist button[data-scope="walk"][data-file="bundle"]');
      await until(() => spy.saved.length === 2, 3000, "the zip was not saved");
      eq([spy.saved[1].name, spy.saved[1].blob.type], ["gazewake_one_walk_statistics_bundle_excel_de.zip", "application/zip"], "the zip");
      collect(t.host);
    });
    // a new tab reads the remembered style
    await withTab(fakeServer(a), {}, async (t) => {
      eq(t.q('input[name$="-style"][value="excel_de"]').checked, true, "remembered");
    });
  } finally {
    spy.restore();
    a.prefs.remove("stats.style");
  }
});

add("download: 'without names and clock times' goes into the address, with the sentence that typed text stays; the files of only the chosen walks name the groups", async () => {
  const a = await api();
  a.prefs.remove("stats.style");
  const sim = fakeServer(a, { library: makeLibrary(6) });
  const spy = interceptDownloads();
  try {
    await withTab(sim, {}, async (t) => {
      await t.ready();
      const names = t.q(".st-section:last-of-type > label.st-choice input");
      eq(t.text(".st-section:last-of-type > label.st-choice"), "Leave out the names of the walks and the clock timesText you typed in your marks (and on your areas) and the column titles of imported signal files stay in the files. Look at them before you share a file.", "the option and its warning");
      eq(names.checked, false, "off at the start: the files hold what the page shows");
      t.click('.st-filelist button[data-scope="walk"][data-file="codebook"]');
      await until(() => spy.saved.length === 1, 3000, "no file");
      eq(sim.of("BIN", /./).map((c) => c.path), [`api/rec/${RID}/export/codebook.csv?style=csv`], "without the option the address has none");
      t.click(names);
      t.click('.st-filelist button[data-scope="walk"][data-file="codebook"]');
      await until(() => spy.saved.length === 2, 3000, "no second file");
      eq(sim.of("BIN", /./).map((c) => c.path)[1], `api/rec/${RID}/export/codebook.csv?style=csv&without_names=1`, "with the option");
      // the walks of the comparison
      const only = t.q(".st-files:last-of-type label.st-choice input");
      eq([only.disabled, only.parentElement.hidden], [true, false], "the option is there, and off until both groups have a walk");
      check(t.text(".st-files:last-of-type label.st-choice").includes(S.TEXT.onlyChosenNeed), "and says what is needed");
      t.groups(2, 1);
      eq(only.disabled, false, "both groups have a walk: it can be used");
      t.click(only);
      t.click(".st-files:last-of-type .st-actions .mt-button");
      await until(() => t.handle.state().allReady, 3000, "not open");
      t.click('.st-filelist button[data-scope="all"][data-file="tidy_long"]');
      await until(() => spy.saved.length === 3, 3000, "no third file");
      eq(sim.of("BIN", /./).map((c) => c.path)[2], `api/stats/tidy_long.csv?style=csv&without_names=1&a=${rid16(0)},${rid16(1)}&b=${rid16(2)}`, "the walks of group A and B, in library order");
      t.click('.st-filelist button[data-scope="walk"][data-file="codebook"]');
      await until(() => spy.saved.length === 4, 3000, "no fourth file");
      eq(sim.of("BIN", /./).map((c) => c.path)[3], `api/rec/${RID}/export/codebook.csv?style=csv&without_names=1`, "a file of this walk never lists the groups");
      t.pick(t.walkSelect(rid16(2)), "");
      eq([only.disabled, only.checked], [true, false], "a group became empty: the option is off again");
      t.click('input[type="radio"][value="paired"]');
      eq([only.parentElement.hidden, only.disabled, only.checked], [false, true, false], "pairs: the option is offered, and off until a pair is complete");
      check(t.text(".st-files:last-of-type label.st-choice").includes(S.TEXT.onlyChosenNeedPairs), "and says what is needed");
      t.pick(t.q('select[data-pair="0"][data-side="a"]'), rid16(1));
      eq(only.disabled, true, "half a pair is not a pair");
      t.pick(t.q('select[data-pair="0"][data-side="b"]'), rid16(4));
      eq(only.disabled, false, "a complete pair: the option can be used");
      t.click(only);
      t.click('.st-filelist button[data-scope="all"][data-file="walks_wide"]');
      await until(() => spy.saved.length === 5, 3000, "no fifth file");
      eq(sim.of("BIN", /./).map((c) => c.path)[4], `api/stats/walks_wide.csv?style=csv&without_names=1&a=${rid16(1)}&b=${rid16(4)}`, "pairs: the first walk of each pair is group A, the second group B");
      collect(t.host);
    });
  } finally {
    spy.restore();
  }
});

add("compare: a choice (or a clock) changed while the walks are being worked out marks the answer out of date the moment it arrives, also for the first Compare", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(3, 3);
    t.check("signal:air_temp");
    const hold = () => { let release; sim.st.held.set("compare", new Promise((r) => { release = r; })); return release; };
    const asked = (n) => until(() => sim.st.calls.filter((c) => c.m === "HELD" && c.path === "compare").length === n, 3000, `the request ${n} was not made`);
    // 1. the FIRST Compare (no result on the screen yet): a walk leaves group B while it runs
    let release = hold();
    t.click(".st-primary");
    await asked(1);
    eq(t.handle.state().comparing, true, "working");
    t.pick(t.walkSelect(rid16(5)), "");
    sim.st.held.delete("compare");
    release();
    await until(() => t.q(".st-card"), 3000, "no result");
    eq([t.q(".st-results").dataset.stale, t.text(".st-status"), t.handle.state().resultStale], ["true", S.TEXT.stale, true], "the result of the old groups is shown as out of date, not as current");
    eq(sim.st.bodies[0].groups, [[rid16(0), rid16(1), rid16(2)], [rid16(3), rid16(4), rid16(5)]], "the request carried the choice of the moment it was made");
    // 2. Compare again (3 against 2), and the design is changed while it runs
    t.click(".st-primary");
    await until(() => t.q(".st-results").dataset.stale === undefined && compareCalls(sim).length === 2, 3000, "no fresh result");
    release = hold();
    t.click(".st-primary");
    await asked(2);
    t.click('input[type="radio"][value="paired"]');
    sim.st.held.delete("compare");
    release();
    await until(() => compareCalls(sim).length === 3 && !t.handle.state().comparing, 3000, "no third answer");
    eq([t.q(".st-results").dataset.stale, t.text(".st-status")], ["true", S.TEXT.stale], "a change of the design while the request ran");
    t.click('input[type="radio"][value="groups"]');
    // 3. a moved clock (Alignment tab) while it runs
    release = hold();
    t.click(".st-primary");
    await asked(3);
    t.ctx.bus.dispatchEvent(new CustomEvent("data:reloaded"));
    sim.st.held.delete("compare");
    release();
    await until(() => compareCalls(sim).length === 4 && !t.handle.state().comparing, 3000, "no fourth answer");
    eq(t.q(".st-results").dataset.stale, "true", "a moved clock while the request ran");
    // 4. nothing changes while it runs: the answer is current
    release = hold();
    t.click(".st-primary");
    await asked(4);
    sim.st.held.delete("compare");
    release();
    await until(() => compareCalls(sim).length === 5 && !t.handle.state().comparing, 3000, "no fifth answer");
    eq([t.q(".st-results").dataset.stale, t.handle.state().resultStale], [undefined, false], "an unchanged choice: no warning");
    // a change of the style of the files does not change the numbers
    t.click('input[name$="-style"][value="excel_de"]');
    eq(t.q(".st-results").dataset.stale, undefined, "the style of the files is no reason to say 'out of date'");
    a.prefs.remove("stats.style");
  });
});

add("download: more than 40 recordings - the page says the server refuses the files of all walks, asks for the walks to be chosen, and opens and exports only those (also for pairs)", async () => {
  const a = await api();
  a.prefs.remove("stats.style");
  const sim = fakeServer(a, { library: makeLibrary(41) });
  const spy = interceptDownloads();
  try {
    await withTab(sim, {}, async (t) => {
      await t.ready();
      const only = t.q(".st-files:last-of-type label.st-choice input");
      const open = ".st-files:last-of-type .st-actions .mt-button";
      const status = () => t.text(".st-files:last-of-type > .st-status");
      // 1. nothing chosen: pressing the button opens nothing and says what to do
      t.click(open);
      eq(status(), S.TEXT.tooManyNeed(40), "asks for a choice");
      eq([sim.of("GET", /session$/).length, t.handle.state().allReady, t.handle.state().opening], [0, false, false], "nothing was opened");
      // 2. two groups chosen and the box ticked: only those walks are opened (this walk is open already)
      t.groups(2, 1);
      eq(only.disabled, false, "both groups have a walk");
      t.click(open);
      eq(status(), S.TEXT.tooManyNeed(40), "the box is not ticked yet");
      t.click(only);
      t.click(open);
      await until(() => t.handle.state().allReady, 3000, "not open");
      eq(sim.of("GET", /session$/).map((c) => c.path), [`api/rec/${rid16(1)}/session`, `api/rec/${rid16(2)}/session`], "only the walks chosen were opened");
      t.click('.st-filelist button[data-scope="all"][data-file="tidy_long"]');
      await until(() => spy.saved.length === 1, 3000, "no file");
      eq(sim.of("BIN", /./).map((c) => c.path)[0], `api/stats/tidy_long.csv?style=csv&a=${rid16(0)},${rid16(1)}&b=${rid16(2)}`, "the walks of the groups");
      // 3. the box is cleared after the pass: the page does not send a request that the server must refuse
      t.click(only);
      t.click('.st-filelist button[data-scope="all"][data-file="tidy_long"]');
      eq(t.text(".st-section:last-of-type > .st-status"), S.TEXT.tooManyNeed(40), "said in words");
      eq(sim.of("BIN", /./).length, 1, "no second request");
      // 4. pairs
      t.click('input[type="radio"][value="paired"]');
      eq([only.disabled, only.checked], [true, false], "no complete pair yet");
      t.pick(t.q('select[data-pair="0"][data-side="a"]'), rid16(7));
      t.pick(t.q('select[data-pair="0"][data-side="b"]'), rid16(30));
      t.click(only);
      t.click(open);
      await until(() => !t.handle.state().opening && sim.of("GET", /session$/).length === 4, 3000, "pairs not opened");
      eq(sim.of("GET", /session$/).slice(2).map((c) => c.path), [`api/rec/${rid16(7)}/session`, `api/rec/${rid16(30)}/session`], "the walks of the pair");
      collect(t.host);
    });
  } finally {
    spy.restore();
    a.prefs.remove("stats.style");
  }
});

add("download: a failure has a plain sentence and the button works again; the sentence tells where the files go", async () => {
  const a = await api();
  const sim = fakeServer(a, { bin: () => { throw new a.ApiError("The tables could not be made because the recording could not be read.", 500, { error: "The tables could not be made because the recording could not be read.", code: "export_failed" }); } });
  const spy = interceptDownloads();
  try {
    await withTab(sim, {}, async (t) => {
      await t.ready();
      const button = t.q('.st-filelist button[data-scope="walk"][data-file="codebook"]');
      t.click(button);
      await until(() => /could not be read/.test(t.text(".st-section:last-of-type > .st-status")), 3000, "no sentence");
      eq(t.text(".st-section:last-of-type > .st-status"), "The tables could not be made because the recording could not be read.", "the sentence of the server");
      eq([button.disabled, spy.saved.length], [false, 0], "nothing saved, the button works again");
      const page = t.text(".st-section:last-of-type");
      check(page.includes("move them to your protected project folder and delete the downloads"), "the sentence about the download folder");
      check(page.includes("A missing value is an empty cell."), "missing is an empty cell");
      check(page.includes("Neither script has been tried in R or SPSS yet"), "the scripts are marked untested");
      collect(t.host);
    });
  } finally {
    spy.restore();
  }
});

add("download: the files for all walks are off until every recording has been opened, one after the other; the progress is announced", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(4) });
  const spy = interceptDownloads();
  try {
    await withTab(sim, {}, async (t) => {
      await t.ready();
      const all = t.all('.st-filelist button[data-scope="all"]');
      eq(all.map((b) => b.disabled), [true, true, true, true], "off at the start");
      eq(t.all('.st-filelist button[data-scope="walk"]').map((b) => b.disabled), [false, false, false, false], "the files of this walk work at once");
      eq(sim.of("GET", /session$/).length, 0, "no recording was opened before the button was pressed");
      let release;
      sim.st.held.set("session#1", new Promise((r) => { release = r; }));
      t.click(".st-files:last-of-type .st-actions .mt-button");          // Open all recordings first
      await until(() => sim.st.calls.some((c) => c.m === "HELD"), 3000, "the second recording was not asked for");
      eq(sim.of("GET", /session$/).map((c) => c.path), [rid16(1), rid16(2)].map((r) => `api/rec/${r}/session`), "the open walk is not asked for; the next two are (the second is being waited for)");
      eq([t.text(".st-files:last-of-type > .st-status"), t.q(".st-progress").hidden, t.q(".st-progress").value], ["Opening recording 3 of 4 ...", false, 0.5], "progress: 2 of 4 are open (this walk and the first)");
      eq(all.map((b) => b.disabled), [true, true, true, true], "still off while it works");
      release();
      await until(() => t.handle.state().allReady, 3000, "the files for all walks did not switch on");
      eq(sim.of("GET", /session$/).map((c) => c.path), [rid16(1), rid16(2), rid16(3)].map((r) => `api/rec/${r}/session`), "one after the other, in the order of the list");
      eq([t.q(".st-progress").value, t.text(".st-files:last-of-type > .st-status")], [1, "All 4 recordings are open. You can download the files for all walks."], "done");
      eq(all.map((b) => b.disabled), [false, false, false, false], "on");
      t.click('.st-filelist button[data-scope="all"][data-file="walks_wide"]');
      await until(() => spy.saved.length === 1, 3000, "nothing saved");
      eq(sim.of("BIN", /./).map((c) => c.path), ["api/stats/walks_wide.csv?style=csv"], "the address for all walks");
      eq(spy.saved[0].name, "gazewake_walks_wide.csv", "the name");
      collect(t.host);
    });
  } finally {
    spy.restore();
  }
});

add("download: Cancel stops the pass and drops what arrives later; one recording that cannot be opened is listed and the others still count; a closed window stops it", async () => {
  const a = await api();
  // cancel
  const sim = fakeServer(a, { library: makeLibrary(4) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    let release;
    sim.st.held.set("session#0", new Promise((r) => { release = r; }));
    t.click(".st-files:last-of-type .st-actions .mt-button");
    await until(() => sim.st.calls.some((c) => c.m === "HELD"), 3000, "not asked");
    t.click(".st-files:last-of-type .st-actions .mt-button + .mt-button");           // Cancel
    eq([t.text(".st-files:last-of-type > .st-status"), t.q(".st-progress").hidden, t.handle.state().allReady], [S.TEXT.openStopped, true, false], "stopped");
    const asked = sim.of("GET", /session$/).length;
    release();
    await sleep(80);
    eq([sim.of("GET", /session$/).length, t.handle.state().allReady, t.handle.state().opening], [asked, false, false], "nothing more is asked, nothing switches on");
  });
  // one fails
  const lib = makeLibrary(4);
  const sim2 = fakeServer(a, { library: lib });
  sim2.st.faults.set("session:" + rid16(2), new a.ApiError("This recording could not be opened: the file is not an eye-tracker export.", 500, { error: "This recording could not be opened: the file is not an eye-tracker export." }));
  await withTab(sim2, {}, async (t) => {
    await t.ready();
    t.click(".st-files:last-of-type .st-actions .mt-button");
    await until(() => t.handle.state().allReady, 3000, "no result");
    eq(t.handle.state().failedOpen, ["P03 - 22 Jul 2027"], "the failed recording is named");
    eq(t.text(".st-failed li"), "P03 - 22 Jul 2027: This recording could not be opened: the file is not an eye-tracker export.", "with the plain reason");
    eq(t.text(".st-files:last-of-type > .st-status"), "3 of 4 recordings are open. The ones listed below stay in the files for all walks, with empty numbers.", "said in words");
    eq(t.text(".st-failed .st-method-title"), "Recordings that could not be opened (they are in the files for all walks, with empty numbers and the note not_computed)", "the title does not say they are left out: the server keeps them as rows with the note not_computed");
    collect(t.host);
  });
  // all fail (the open walk is not in the list)
  const lib2 = makeLibrary(3).map((e, i) => ({ ...e, rid: rid16(i + 5) }));
  const sim3 = fakeServer(a, { library: lib2 });
  for (const e of lib2) sim3.st.faults.set("session:" + e.rid, new a.ApiError("This recording could not be opened.", 500, { error: "This recording could not be opened." }));
  await withTab(sim3, {}, async (t) => {
    await t.ready();
    t.click(".st-files:last-of-type .st-actions .mt-button");
    await until(() => !t.handle.state().opening && t.handle.state().failedOpen.length === 3, 3000, "not finished");
    eq([t.handle.state().allReady, t.text(".st-files:last-of-type > .st-status")], [false, S.TEXT.noneOpened], "nothing to download");
  });
  // the window was closed
  const sim4 = fakeServer(a, { library: makeLibrary(3) });
  sim4.st.faults.set("session:" + rid16(1), new a.ApiError(`GazeWake could not find the recording information. ${a.STALE_TEXT}`, 404));
  await withTab(sim4, {}, async (t) => {
    await t.ready();
    t.click(".st-files:last-of-type .st-actions .mt-button");
    await until(() => !t.handle.state().opening, 3000, "still working");
    check(t.text(".st-files:last-of-type > .st-status").includes("closed or restarted"), "the page says what to do");
    eq([sim4.of("GET", /session$/).length, t.handle.state().allReady], [1, false], "it stopped at once and nothing switched on");
  });
});

add("download: the size and work sentence names the walks, the cap of stretches and the rows of a stretch; the 40-walk case is capped at 40", async () => {
  const a = await api();
  const slow = "Making the files can take a minute or more, because every stretch of every walk has to be worked out. If a file would be too big, GazeWake says so; then choose fewer walks.";
  // the made-up answer has 3 fixed numbers per stretch. 6 walks x 200 stretches = 1200 stretches; x 3 = 3600 rows at least
  await withTab(fakeServer(a, { library: makeLibrary(6) }), {}, async (t) => {
    await t.ready();
    const line = [...t.all(".st-files:last-of-type > .st-hint")].map((x) => x.textContent).find((x) => x.startsWith("With "));
    eq(line, `With 6 walks the files can cover up to 1,200 stretches (up to 200 for each walk). Every stretch has at least 3 rows in the long table, and more for each signal, so in the worst case the long table has more than 3,600 rows. ${slow}`, "6 walks");
  });
  // 45 recordings: the files use the first 40. 40 x 200 = 8000 stretches; x 3 = 24000
  await withTab(fakeServer(a, { library: makeLibrary(45) }), {}, async (t) => {
    await t.ready();
    const hints = [...t.all(".st-files:last-of-type > .st-hint")].map((x) => x.textContent);
    check(hints.some((x) => x.startsWith("With 40 walks the files can cover up to 8,000 stretches (up to 200 for each walk). Every stretch has at least 3 rows") && x.includes("more than 24,000 rows")), hints.join(" | "));
    check(hints.some((x) => x.includes("The list has 45 recordings, more than the 40 that GazeWake can put into one set of files. Choose up to 40 walks in the comparison above and tick the box for the walks chosen, below.")), "the cap is said as the server enforces it");
    check(!hints.some((x) => x.includes("first 40")), "the page does not promise the first 40 (the server refuses the files of all walks above 40)");
    collect(t.host);
  });
  // without the cap of the server only the general sentence
  await withTab(fakeServer(a, { library: makeLibrary(6), stats: () => statsAnswer({ segments: undefined, limits: undefined }) }), {}, async (t) => {
    await t.ready();
    const hints = [...t.all(".st-files:last-of-type > .st-hint")].map((x) => x.textContent);
    check(hints.includes(`With many walks the files can be big. ${slow}`), hints.join(" | "));
  });
  // a walk with more stretches than the cap, and a walk with areas
  await withTab(fakeServer(a, { stats: () => statsAnswer({ segments: { max: 200, total: 230, shown: 200, left_out: 30, rows: [] }, areas: [{ number: 1, label: "Shop window", values: {} }] }) }), {}, async (t) => {
    await t.ready();
    const page = t.text(".st-section:last-of-type");
    check(page.includes("This walk has 230 stretches, more than the 200 that the downloaded files list. The last 30 are left out of the files."), "the stretches that are left out");
    check(page.includes("The long table also holds the numbers of your areas (Areas tab)."), "the areas");
    collect(t.host);
  });
});

add("tab: the library cannot be loaded, is empty, or has two walks with the same label - each has a sentence", async () => {
  const a = await api();
  const failing = fakeServer(a);
  failing.st.faults.set("library", new a.ApiError("GazeWake had a problem reading the list of recordings.", 500));
  await withTab(failing, {}, async (t) => {
    await t.ready();
    eq(t.text(".st-walks-box .st-note"), S.TEXT.libraryFailed, "the sentence");
    eq(t.all(".st-walk").length, 0, "no walks");
    t.click(".st-walks-box > .mt-button");
    await until(() => t.all(".st-walk").length === 6, 3000, "Try again did not reload the list");
    eq(t.text(".st-walks-box .st-note"), "", "the sentence is gone");
  });
  await withTab(fakeServer(a, { library: [] }), {}, async (t) => {
    await t.ready();
    eq(t.text(".st-walks-box .st-note"), S.TEXT.noLibrary, "empty list");
    eq(t.q(".st-files:last-of-type .st-actions .mt-button").disabled, true, "nothing to open");
  });
  await withTab(fakeServer(a, { library: [{ rid: rid16(1), label: "Recording" }, { rid: rid16(2), label: "Recording" }] }), {}, async (t) => {
    await t.ready();
    eq(t.all(".st-walkname").map((x) => x.textContent), ["Recording (1)", "Recording (2)"], "equal labels are told apart");
  });
});

add("a11y: every control has a name, groups have legends, results and progress are announced, nothing is reachable only with a mouse", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(6) });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.groups(1, 1); t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    t.click('input[name$="-stretch"][value="label"]');
    const nameOf = (e) => {
      const by = e.getAttribute("aria-labelledby");
      return (e.getAttribute("aria-label") || (by && by.split(" ").map((id) => (document.getElementById(id) || {}).textContent || "").join(" ")) || (e.labels && [...e.labels].map((l) => l.textContent).join(" ")) || (e.tagName === "BUTTON" ? e.textContent : "") || "").trim();
    };
    const controls = t.all("button, select, input, progress, [role='region'][tabindex='0'], textarea, summary");
    check(controls.length > 25, `${controls.length} controls`);
    eq(controls.filter((e) => !nameOf(e) && e.tagName !== "SUMMARY").map((e) => `${e.tagName}.${e.className}`), [], "controls without a name");
    eq(t.all("fieldset").every((f) => f.querySelector(":scope > legend")), true, "every group of choices has a legend");
    eq(t.all("section[aria-labelledby], section[aria-label]").length >= 3, true, "sections are named");
    eq(t.all("section.st-section > h3").length, 3, "three sections, each with a heading");
    eq(t.all("table").every((tb) => tb.querySelector("th")), true, "every table has headers");
    eq(["status", "alert"].every((r) => t.q(`[role="${r}"]`)), true, "live regions exist");
    eq(t.all(".st-status, .mt-status, .st-counts, .mt-window").every((e) => e.getAttribute("role") === "status" || e.getAttribute("aria-live") === "polite"), true, "status lines are announced");
    eq(controls.filter((e) => e.tagName !== "PROGRESS" && e.tabIndex < 0).map((e) => e.className), [], "no control is skipped by the Tab key");
    eq(t.all("[tabindex]").filter((e) => Number(e.getAttribute("tabindex")) > 0).length, 0, "no positive tab index");
    eq(t.all("[onclick], [style]").length, 0, "no inline handlers or styles (the page's policy forbids them)");
    // the keyboard: a native button is pressed with Enter and Space; the page adds nothing that a key would miss
    const button = t.q(".st-primary");
    eq([button.tagName, button.type], ["BUTTON", "button"], "Compare is a real button, not a submit");
    check(t.q("details.st-values summary"), "the value of each walk is a native disclosure: it opens with Enter and Space");
  });
});

add("layout: in a drawer 393 px wide nothing runs over the side, with a long list of walks and a result showing; tables scroll in their own box", async () => {
  const a = await api();
  const sim = fakeServer(a, { library: makeLibrary(40), compare: () => answerOf([FIX(exploratory()), AIR()], { walks: walksOf(20, 20), warnings: [{ code: "repeated_participant", text: "Participant P01 has 3 walks in group A. ".repeat(3) }] }) });
  await withTab(sim, {}, async (t) => {
    await until(() => [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => /statistics\.css|metrics\.css/.test(l.href)).length >= 2 && [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => /statistics\.css|metrics\.css/.test(l.href)).every((l) => l.sheet), 5000, "the style sheets did not load");
    await t.ready();
    t.groups(20, 20);
    t.check("fixations_per_min"); t.check("signal:air_temp");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    t.q("details.st-values").open = true;
    const over = [t.host, ...t.all("*")].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === "visible" && e.getClientRects().length);
    eq(over.map((e) => e.className || e.tagName), [], "elements wider than their box");
    check(t.host.scrollWidth <= 393, `the tab is ${t.host.scrollWidth} px wide`);
    check(getComputedStyle(t.q(".st-walklist")).overflowY !== "visible", "a long list of walks scrolls inside its box");
    check(getComputedStyle(t.q(".st-walk-result .st-scroll")).overflowX !== "visible", "a wide table scrolls inside its box");
    check(t.q(".st-primary").getBoundingClientRect().height >= 26, "buttons are big enough to hit");
    check(t.q(".st-card").getBoundingClientRect().width <= 393, "a card fits");
    const files = t.q(".st-files");
    check(getComputedStyle(files).display === "flex", "a block of files is a flex box ...");
    files.hidden = true;
    eq(getComputedStyle(files).display, "none", "... and [hidden] still hides it, whatever the class says");
    files.hidden = false;
    collect(t.host);
  });
});

add("css: light, dark and forced colours are covered, [hidden] wins over classes, and the file uses the colour variables of the page", async () => {
  const css = await (await fetch(new URL("../css/statistics.css", import.meta.url))).text();
  check(/\.st-root \[hidden\]\s*\{\s*display:\s*none/.test(css), "[hidden] hides");
  check(/@media \(forced-colors: active\)/.test(css), "forced colours are covered");
  for (const v of ["--border", "--accent", "--warn", "--error", "--muted", "--focus", "--panel", "--bg", "--fg"]) check(css.includes(`var(${v})`), `uses ${v}`);
  check(!/#[0-9a-fA-F]{3,8}\b/.test(css.replace(/\/\*[\s\S]*?\*\//g, "")), "no fixed colour outside the variables (they switch with the theme)");
  check(/:focus-visible/.test(css), "a focus ring");
  check(/\[data-stale="true"\]/.test(css) && /forced-colors[\s\S]*data-stale/.test(css), "the out-of-date state does not rely on opacity alone in forced colours");
  check(!/\bcolor:\s*(?:red|green)\b/i.test(css), "no colour names that say good or bad");
});

add("drawer: the real drawer lists the tab only when the server has the feature, loads it when it is opened, and the tab leaves cleanly", async () => {
  const a = await api();
  const [{ mount: mountAnalysis }, { TABS }, { Clock }, { makeFmt }] = await Promise.all([import("../js/analysis.js"), import("../js/features.js"), import("../js/clock.js"), import("../js/transport.js")]);
  const sim = fakeServer(a);
  const session = { rid: RID, features: ["metrics", "alignment", "aoi", "stats", "clap_sync"], duration_ms: 90000, tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n), walk: { start_ms: 1000, end_ms: 61000 }, tracks: [], alignment: { revision: 0, offsets_s: {} } };
  const made = !document.getElementById("app");
  const app = document.getElementById("app") || Object.assign(document.createElement("div"), { id: "app" });
  const host = document.createElement("div");
  host.className = "analysis";
  app.append(host);
  if (made) document.body.append(app);
  const bus = new EventTarget();
  const ctx = { session, clock: new Clock(90000), bus, api: sim.api, fmt: makeFmt(session), selection: { get: () => null, on() {}, off() {} } };
  host.style.width = "393px";                                        // the drawer of a 1366 x 768 screen at 125 %
  const drawer = mountAnalysis(host, ctx, { tabs: TABS });
  try {
    eq([...host.querySelectorAll(".an-tab")].map((b) => b.textContent), ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap"], "the tabs");
    ctx.analysis.open("stats");
    await until(() => host.querySelector(".st-root .st-walk-result tbody tr"), 5000, "the tab did not load");
    const bar = host.querySelector(".an-tabs").getBoundingClientRect();
    const lines = new Set([...host.querySelectorAll(".an-tab")].map((x) => Math.round(x.getBoundingClientRect().top)));
    check(lines.size <= 2, `the six real tabs need ${lines.size} lines in a drawer ${Math.round(bar.width)} px wide`);
    check([...host.querySelectorAll(".an-tab")].every((x) => { const r = x.getBoundingClientRect(); return r.left >= bar.left - 1 && r.right <= bar.right + 1 && x.scrollWidth <= x.clientWidth + 1; }), "every tab lies inside the tab bar, whole");
    eq(host.querySelector("#an-tab-stats").getAttribute("aria-selected"), "true", "selected");
    drawer.destroy();
    eq(host.querySelector(".st-root"), null, "destroy removes the tab");
    eq(sim.st.violations, [], "nothing unexpected was asked");
  } finally {
    host.remove();
    if (made) app.remove();
    a.prefs.remove("analysis");
  }
  // a server without the feature: the tab is not listed at all
  const host2 = document.createElement("div");
  host2.className = "analysis";
  app.append(host2);
  if (made) document.body.append(app);
  const drawer2 = mountAnalysis(host2, { ...ctx, session: { ...session, features: ["metrics", "alignment"] } }, { tabs: TABS });
  try {
    eq([...host2.querySelectorAll(".an-tab")].map((b) => b.textContent), ["Metrics", "Gaze", "Alignment"], "no Statistics tab without the feature");
  } finally {
    drawer2.destroy();
    host2.remove();
    if (made) app.remove();
    a.prefs.remove("analysis");
  }
});

add("source: the files of the tab keep the promises (no markup from text, no request of its own, no storage but the style, no statistics of its own, nothing outside the folder)", async () => {
  const names = ["statistics.js"];
  const sources = {};
  for (const n of names) sources[n] = await (await fetch(new URL(`../js/${n}`, import.meta.url))).text();
  const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/(^|[^:"'\\])\/\/.*$/gm, "$1");
  const banned = [
    ["markup made from text", /innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|DOMParser|srcdoc|\beval\s*\(|new\s+Function/],
    ["a request of its own", /\bfetch\s*\(|XMLHttpRequest|sendBeacon|WebSocket|EventSource|\bnew\s+Image\b|https?:\/\//],
    ["the browser's storage", /localStorage|sessionStorage|indexedDB|\bcaches\b|document\.cookie/],
    ["inline styles", /\.setAttribute\(\s*["']style["']|cssText|<style/],
    ["statistics of its own", /Math\.(?:sqrt|pow|log|exp)\b|\*\*\s*0\.5|\bt_?cdf\b|\bpermut/i],
  ];
  for (const [file, text] of Object.entries(sources)) {
    const code = strip(text);
    for (const [what, re] of banned) { const m = code.match(re); check(!m, `${file} uses ${what}: ${m && m[0]}`); }
    const imports = [...code.matchAll(/\bimport\s*(?:[^'"]*?from\s*)?["']([^"']+)["']/g)].map((m) => m[1]);
    check(imports.every((i) => i.startsWith("./") || i.startsWith("../")), `${file} imports only sibling files: ${imports}`);
  }
  check((sources["statistics.js"].match(/prefs\.(?:get|set)\(/g) || []).length === 2 && !/prefs\.(?:get|set)\(\s*[^S)]/.test(strip(sources["statistics.js"]).replace(/STYLE_KEY/g, "S")), "the only thing kept in the browser is the file style");
  check(/ctx\.api\.postJson\("api\/stats\/compare"/.test(sources["statistics.js"]) && !/ctx\.api\.putJson/.test(sources["statistics.js"]), "it asks to compare, and never saves");
});

// ================================================================= skin conductance and beat intervals (statistics_physio.js): dormant until the walk has a suitable signal
// The fake answers of gazewake/api_physio.py as the page reads them. BUILT ON MADE-UP FILES: no real skin conductance file or file of beat intervals has been seen. Every number the
// page shows is worked out by hand in the comment beside it; the page does no statistics (the server does).

const NO_DATA_TEXT = "no data";
const PH = "sig_walk_skin_conductance", PH_RAW = "sig_walk_eda_raw", PH_IBI = "sig_beats_ibi", PH_HR = "sig_walk_heart_rate";
const PH_LINE = (id = PH, over = {}) => ({ id, group: "Imported: walk", label: "Skin conductance", unit: "uS", kind: "line", dt_ms: null, source: "imported: walk", align: "imported file; times as given (use Alignment to shift)", description: "", n: 360, ...over });
const PH_FEATURES = ["metrics", "stats", "physio"];
const PH_NOT_SEEN = "GazeWake built this on made-up files and has not yet seen a real skin conductance file or a real file of beat intervals, so its settings are untested on real data.";
const PH_HEART_RATE = "This signal looks like a heart rate (beats per minute, or one value per second). Beat-to-beat measures need the time between single beats, which a heart rate cannot give.";
const PH_UNIT = "The unit of this signal is not stated as microsiemens. Tick the box to say that it is, and GazeWake will use the numbers as microsiemens.";
const PH_FILES = "A signal belongs to this walk only if its file is in the folder named signals next to this recording's zip file. A file given with the --signals option is used for every recording, which does not suit the skin conductance or the beats of one person's walk.";
const PH_ALIGN = "These times follow the Alignment shift of Imported file \"walk\" (now 0 s). Each source has its own shift in the Alignment tab, so this signal may be lined up differently from the wristband columns or from another file.";
const PH_LOWER = "Responses that overlap are counted as one, and a response hidden in the tail of an earlier one is not seen, so the number of responses is a lower bound: the true number may be higher.";
const PH_SWEAT = "A rising level may come from sweating to cool down, from movement or from the weather. These numbers say nothing about what the person experienced.";

const candidatesAnswer = (over = {}) => ({
  recording_s: 90,
  eda: [
    { track: PH, label: "Skin conductance", unit: "uS", unit_known: true, needs_unit_confirmation: false, rate_hz: 4, detection: true, inside: true, samples_in_recording: 360, text: "About 4 values per second. Responses and the level can be worked out." },
    { track: PH_RAW, label: "EDA raw", unit: "", unit_known: false, needs_unit_confirmation: true, rate_hz: 4, detection: true, inside: true, samples_in_recording: 360, text: `About 4 values per second. Responses and the level can be worked out. ${PH_UNIT}` },
    { track: "sig_old_skin_conductance", label: "Skin conductance", unit: "uS", unit_known: true, needs_unit_confirmation: false, rate_hz: 4, detection: false, inside: false, samples_in_recording: 0, text: "This signal is outside this recording: none of its times fall inside the recording." },
  ],
  ibi: [{ track: PH_IBI, label: "IBI", unit: "ms", inside: true, rows_in_recording: 100, text: "About 100 beat intervals in this recording." }],
  refused: [{ track: PH_HR, label: "Heart rate", text: PH_HEART_RATE }],
  alignment: [{ source: 'Imported file "walk"', shift_s: 0, sentence: PH_ALIGN }],
  notes: [PH_FILES, PH_NOT_SEEN],
  limits: { max_samples: 600000 },
  ...over,
});
// 360 values, mean 2.5 (SD 0.25, median 2.4, 2 to 3.5); 3 responses (a lower bound), 2.4 per minute (3 in 75 s of valid data would be 2.4), amplitudes 0.25 (median) and 0.5 (largest),
// rise 1.8 s, half-recovery 4.5 s for 2 of the 3; threshold 0.05, noise 0.01 (5 x 0.01 = 0.05, so the floor 0.0525 is set by the noise), valid data 75 s = 1 min 15 s.
const edaAnswer = (over = {}) => ({
  track: { id: PH, label: "Skin conductance", unit: "uS", unit_confirmed_by_person: false },
  window: { t0_ms: 1000, t1_ms: 61000, duration_s: 60 },
  alignment: { source: 'Imported file "walk"', shift_s: 0, sentence: PH_ALIGN },
  parameters: { threshold: 0.05, noise_factor: 5, min_rise_s: 0.5, max_rise_s: 5, smoothing_s: 1, max_gap_s: 2, gap_margin_s: 1, climb_window_s: 30, fall_fraction: 0.25, recovery_search_s: 10, min_valid_s: 30, range: [0, 100], min_rate_hz: 2 },
  samples: { in_stretch: 360, valid: 360, not_a_number: 0, out_of_range: 0, repeated_time: 0 },
  level: { n: 360, missing: 0, mean: 2.5, sd: 0.25, median: 2.4, q1: 2.2, q3: 2.8, min: 2, max: 3.5 },
  rate: { step_s: 0.25, hz: 4 },
  quality: { valid_s: 75, span_s: 75, noise_sd: 0.01, floor: 0.0525, floor_set_by: "noise", dropped_near_gap: 0, peaks_merged: 0 },
  detection: { ran: true, code: null, reason: null },
  responses: {
    count: 3, count_is_lower_bound: true, per_minute: 2.4, per_minute_reason: null, amplitude: { n: 3, mean: 0.3, median: 0.25, min: 0.2, max: 0.5 },
    rise_s: { n: 3, mean: 1.8, median: 1.8, min: 1.6, max: 2 }, half_recovery_s: { n: 2, mean: 4.5, median: 4.5, min: 4, max: 5 },
    events: [{ onset_s: 20, peak_s: 21.8, amplitude: 0.25, rise_s: 1.8, half_recovery_s: 4 }, { onset_s: 40, peak_s: 41.6, amplitude: 0.2, rise_s: 1.6, half_recovery_s: 5 },
      { onset_s: 65, peak_s: 67, amplitude: 0.5, rise_s: 2, half_recovery_s: null }], events_total: 3, events_shown: 3,
  },
  notes: [PH_ALIGN, "Only rises of at least 0.0525 microsiemens are counted: the larger of the threshold (0.05) and 5 times the noise (0.0525).", PH_LOWER, PH_SWEAT, PH_NOT_SEEN],
  ...over,
});
// 100 intervals, none left out; 82 s covered = 1 min 22 s; mean 825 ms; heart rate 60000 / 825 = 72.727 shows as "72.7" (100 or more: no decimal; 10 up to 100: one decimal;
// below 10: two); SDNN 25.1259 -> "25.1"; RMSSD 50; pNN50 0 %
const ibiAnswer = (over = {}) => ({
  track: { id: PH_IBI, label: "IBI", unit: "ms" },
  window: { t0_ms: 1000, t1_ms: 61000, duration_s: 60 },
  alignment: { source: 'Imported file "beats"', shift_s: 0, sentence: PH_ALIGN.replace('"walk"', '"beats"') },
  parameters: { min_interval_ms: 300, max_interval_ms: 2000, neighbour_limit: 0.2, timing_limit: 0.25, pnn_limit_ms: 50, min_intervals: 30, min_covered_s: 60, max_artefact_share: 0.2, short_window_s: 300 },
  rows: 100, beats: 100, dropped: 0, artefact_share: 0, covered_s: 82, pairs: 99, gates: { ok: true, reasons: [] },
  measures: { mean_nn_ms: 825, mean_heart_rate_per_min: 72.7273, sdnn_ms: 25.1259, rmssd_ms: 50, pnn50_percent: 0 },
  short_window: true, convention: "previous",
  notes: [PH_ALIGN.replace('"walk"', '"beats"'), "These numbers describe the variation between beats.", "This is a short window (under 5 minutes); compare only windows of the same length.", PH_NOT_SEEN],
  ...over,
});

/** A fake server that also answers the three routes of the physiology part. `physio(kind, path, k)` -> answer; without it every such question is a violation. */
function physioSim(a, over = {}, opts = {}) {
  const log = [];
  const physio = (kind, path, k) => {
    log.push(path);
    if (kind === "candidates") return over.candidates ? over.candidates(k) : candidatesAnswer();
    if (kind === "eda") return over.eda ? over.eda(path, k) : edaAnswer();
    return over.ibi ? over.ibi(path, k) : ibiAnswer();
  };
  const sim = fakeServer(a, { physio, ...opts });
  sim.physioPaths = log;
  return sim;
}
const physioCalls = (sim) => sim.st.calls.filter((c) => /\/physio\//.test(c.path));
const physioState = (t) => t.handle.state().physio;
async function physioReady(t) {
  await t.ready();
  await until(() => { const s = physioState(t); return s && s.asked && !t.handle.state().physio.running; }, 5000, "the section for skin conductance did not ask");
  await sleep(30);
}
const phSelect = (t, id) => { const sel = t.q(".st-physio-signal"); sel.value = id; sel.dispatchEvent(new Event("change", { bubbles: true })); };
async function phWork(t, sim) {
  const asked = sim.physioPaths.length;
  t.click(".st-physio-work");
  await until(() => sim.physioPaths.length > asked && !t.handle.state().physio.running, 3000, "the question was not asked, or not answered");
  await sleep(20);
  collect(t.host);
}
const phError = (t) => { const e = t.q(".st-physio .mt-error"); return e && !e.hidden ? e.textContent.trim() : null; };      // only what a person can see
const phRows = (t, table) => [...t.all(`.st-physio-result table[aria-label="${table}"] tbody tr`)].map((tr) => [tr.querySelector("th").textContent, tr.querySelector("td").textContent]);

add("physio dormant: with no suitable signal there is no section, no question, not even the file of the section", async () => {
  const a = await api();
  const before = performance.getEntriesByType("resource").filter((e) => /statistics_physio/.test(e.name)).length;
  eq(before, 0, "the file of the section was fetched before any case asked for it");
  const sessions = [
    ["the server does not list the feature", { features: ["metrics", "stats"], tracks: [PH_LINE()] }],
    ["no imported signal at all", { features: PH_FEATURES, tracks: [] }],
    ["an imported signal that is a step, not a line", { features: PH_FEATURES, tracks: [PH_LINE(PH, { kind: "step", dt_ms: 60000 })] }],
    ["a line that is not from a signals file", { features: PH_FEATURES, tracks: [PH_LINE("neon_pupil", { source: "eye tracker" })] }],
  ];
  for (const [what, opts] of sessions) {
    const sim = physioSim(a);
    await withTab(sim, opts, async (t) => {
      await t.ready();
      await sleep(120);
      eq(physioCalls(sim), [], `${what}: no question`);
      eq(t.all(".st-physio").length, 0, `${what}: nothing in the page`);
      eq(t.handle.state().physio, null, `${what}: no section`);
      eq(sim.st.violations, [], `${what}: nothing unexpected`);
    });
  }
  const after = performance.getEntriesByType("resource").filter((e) => /statistics_physio/.test(e.name)).length;
  eq(after, 0, "the file of the section was not fetched while it was dormant");
  return "4 dormant sessions: no question, no element, no file";
});

add("physio pure: the gate of the page, the gate of the section and the list of signals", async () => {
  const P = await import("../js/statistics_physio.js");
  const sessions = [
    [{ features: PH_FEATURES, tracks: [PH_LINE()] }, true], [{ features: ["metrics", "stats"], tracks: [PH_LINE()] }, false], [{ features: PH_FEATURES, tracks: [] }, false],
    [{ features: PH_FEATURES, tracks: [PH_LINE(PH, { kind: "step" })] }, false], [{ features: PH_FEATURES, tracks: [PH_LINE(PH, { source: "wristband" })] }, false],
    [{ tracks: [PH_LINE()] }, false], [null, false], [{ features: PH_FEATURES }, false],
  ];
  for (const [s, want] of sessions) {
    eq(S.wantsPhysio(s), want, `the gate of statistics.js for ${JSON.stringify(s && s.features)}`);
    eq(P.physioGate(s), want, `the gate of the section for ${JSON.stringify(s && s.features)}`);
  }
  // the unit and the title of the imported line decide whether it is worth asking (written out by hand; tests/test_physio.py has the same table and applies the rule of physio.py to it)
  const GATE_ROWS = [["uS", "Skin conductance", true], ["uS", "Value", true], ["", "EDA raw", true], ["", "GSR", true], ["microsiemens", "x", true], ["\u00b5S", "x", true], ["\u03bcS", "x", true],
    ["ms", "IBI", true], ["s", "Interval", true], ["", "Value", false], ["bpm", "Heart rate", false], ["C", "Temperature", false], ["", "Pulse", false], ["bpm", "EDA", false], ["", "Skin_conductance", true],
    ["", "Electrodermal activity", true], ["m/s", "Speed", false], ["", "Pupil", false], ["ms", "Latency", false], ["s", "Elapsed time", false], ["us", "Sample delta", false],
    ["\u00b5s", "Sample delta", false], ["us", "EDA", true], ["ms", "RR", true], ["s", "NN", true], ["ms", "Peak to peak", false], ["ms", "Beat interval", true]];
  for (const [unit, label, want] of GATE_ROWS) {
    const s = { features: PH_FEATURES, tracks: [PH_LINE(PH, { unit, label })] };
    eq([S.wantsPhysio(s), P.physioGate(s)], [want, want], `the gate for unit ${JSON.stringify(unit)} and title ${JSON.stringify(label)}`);
  }
  for (const [s, want] of sessions) {                                   // the section has a gate of its own: mounted by hand for a session that fails it, it adds nothing and asks nothing
    const sim = physioSim(await api());
    const box = document.createElement("div");
    document.body.append(box);
    const handle = P.mountPhysio(box, { session: s || {}, bus: new EventTarget(), api: sim.api, fmt: null }, { rid: RID });
    await sleep(40);
    if (!want) eq([handle.section, box.children.length, physioCalls(sim).length], [null, 0, 0], `a section mounted by hand for ${JSON.stringify(s && s.features)} stays out`);
    handle.destroy();
    box.remove();
  }
  eq([P.FEATURE, P.IMPORTED_PREFIX, P.DEFAULT_THRESHOLD, P.DEFAULT_MAX_RISE], ["physio", "imported: ", 0.05, 5], "the constants");
  const list = P.candidateList(candidatesAnswer());
  eq(list.usable.map((c) => [c.kind, c.id, c.inside, c.needsConfirmation, c.detection]),
    [["eda", PH, true, false, true], ["eda", PH_RAW, true, true, true], ["eda", "sig_old_skin_conductance", false, false, false], ["ibi", PH_IBI, true, false, false]], "the usable signals in order");
  eq(list.refused.map((c) => c.id), [PH_HR], "the refused signal");
  eq(list.notes, [PH_FILES, PH_NOT_SEEN], "the standing notes");
  eq(P.candidateList(null), { usable: [], refused: [], notes: [] }, "nothing");
  eq(P.candidateList({ eda: [null, {}, { track: "" }], ibi: "x" }).usable, [], "junk is left out");
  const rid = RID;
  eq(P.physioPath(rid, "eda", PH), `api/rec/${rid}/physio/eda?track=${PH}`, "the shortest question");
  eq(P.physioPath(rid, "eda", PH, "?t0=1000&t1=61000", { threshold: 0.05, maxRise: 5, assume: true }), `api/rec/${rid}/physio/eda?track=${PH}&t0=1000&t1=61000&thr=0.05&maxrise=5&assume=uS`, "with everything");
  eq(P.physioPath(rid, "ibi", PH_IBI, "", { threshold: 0.05, maxRise: 5, assume: true }), `api/rec/${rid}/physio/ibi?track=${PH_IBI}`, "beats take no settings");
  eq(P.physioPath(rid, "eda", "a b&c=d"), `api/rec/${rid}/physio/eda?track=a%20b%26c%3Dd`, "a name is encoded");
  const { makeFmt } = await import("../js/transport.js");
  const fmt = makeFmt({ tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n) });
  const eda = P.buildEdaModel(edaAnswer(), fmt);
  eq(eda.level.map((r) => [r.label, r.text]), [["Values", "360"], ["Missing", "0"], ["Mean", "2.5 uS"], ["SD", "0.25 uS"], ["Median", "2.4 uS"], ["Lowest", "2 uS"], ["Highest", "3.5 uS"]], "level rows");
  eq(eda.responses.map((r) => [r.label, r.text]), [["Responses found (at least)", "3"], ["Per minute of valid data (at least)", "2.4"], ["Amplitude, median", "0.25 uS"], ["Amplitude, largest", "0.5 uS"],
    ["Rise time, median", "1.8 s"], ["Half-recovery, median", "4.5 s (2 of 3 responses)"]], "response rows");
  eq(eda.settings.map((r) => [r.label, r.text]), [["Threshold", "0.05 uS"], ["Noise (of one value)", "0.01 uS"], ["Smallest rise counted", "0.05 uS"], ["Valid data", "1 min 15 s"]], "settings rows");
  const clock = (s) => new Date(T0_UTC_MS + s * 1000).toISOString().slice(11, 19);
  eq(eda.events.map((e) => [e.when, e.amplitude, e.rise, e.half]), [[clock(20), "0.25", "1.8", "4"], [clock(40), "0.2", "1.6", "5"], [clock(65), "0.5", "2", NO_DATA_TEXT]], "events");
  eq(eda.more, "", "all events listed");
  eq(eda.notes.length, 5, "the server's notes");
  eq(P.buildEdaModel(edaAnswer({ responses: { ...edaAnswer().responses, events: Array.from({ length: 20 }, (_, i) => ({ onset_s: i, peak_s: i + 2, amplitude: 0.1, rise_s: 2, half_recovery_s: null })), events_total: 40 } }), fmt).more,
    "The first 15 of 40 are listed.", "a long list is cut and says so");
  const slow = P.buildEdaModel(edaAnswer({ responses: null, detection: { ran: false, code: "too_slow", reason: "x" } }), fmt);
  eq([slow.responses, slow.events, slow.ran], [[], [], false], "no response rows when the server did not look for responses");
  eq(P.buildEdaModel({}, fmt).level.map((r) => r.text), [NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT], "an empty answer shows no number");
  const ibi = P.buildIbiModel(ibiAnswer(), fmt);
  eq(ibi.rows.map((r) => [r.label, r.text]), [["Intervals used", "100"], ["Intervals left out", "0"], ["Share left out", "0 %"], ["Time covered", "1 min 22 s"], ["Mean interval", "825 ms"],
    ["Mean heart rate", "72.7 per min"], ["SDNN", "25.1 ms"], ["RMSSD", "50 ms"], ["pNN50", "0 %"]], "beat rows");
  eq(P.buildIbiModel(ibiAnswer({ measures: null, gates: { ok: false, reasons: ["x."] } }), fmt).rows.slice(4).map((r) => r.text), [NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT, NO_DATA_TEXT], "below the gates: no number");
});

add("physio: the section appears when the server lists a signal, with the signals, the left-out ones and the standing notes", async () => {
  const a = await api();
  const sim = physioSim(a);
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    eq(sim.physioPaths, [`api/rec/${RID}/physio/candidates`], "one question, about the candidates");
    const s = physioState(t);
    eq([s.asked, s.shown, s.usable, s.refused], [true, true, [PH, PH_RAW, "sig_old_skin_conductance", PH_IBI], [PH_HR]], "state");
    const section = t.q(".st-physio");
    check(section && !section.hidden, "the section is shown");
    eq(section.previousElementSibling && section.previousElementSibling.getAttribute("aria-labelledby") !== null, true, "it sits after the section of this walk");
    eq(t.text(".st-physio h3"), "Skin conductance and beat intervals", "the title");
    const options = t.all(".st-physio-signal option").map((o) => o.textContent);
    eq(options, ["Skin conductance", "EDA raw", "Skin conductance (outside this recording)", "IBI"], "the options");
    eq(t.all(".st-physio-signal optgroup").map((g) => g.label), ["Skin conductance", "Beat intervals"], "two groups");
    eq(t.q(".st-physio-signal").value, PH, "the first signal inside the recording is chosen");
    eq([t.q(".st-physio-confirm").closest("label").hidden, t.q(".st-physio-threshold").closest(".st-physio-settings").hidden], [true, false], "no unit question for a known unit; the settings of skin conductance are shown");
    eq([t.text(".st-physio-left h4"), t.all(".st-physio-left li").map((li) => li.textContent)], ["Signals that cannot be used", [`Heart rate: ${PH_HEART_RATE}`]], "the left-out signal and why");
    eq(t.all(".st-physio-notes li").map((li) => li.textContent), [PH_FILES, PH_NOT_SEEN], "the standing notes are the server's");
    collect(t.host);
    eq(t.q(".st-physio-work").getAttribute("aria-disabled"), null, "Work out is on");
    eq(t.q(".st-physio-threshold").value + "/" + t.q(".st-physio-rise").value, "0.05/5", "the defaults");
    phSelect(t, "sig_old_skin_conductance");
    eq(t.q(".st-physio-work").getAttribute("aria-disabled"), "true", "a signal outside the recording cannot be worked out");
    eq(t.q(".st-physio-work").disabled, false, "(switched off with aria-disabled: a disabled button that holds the focus drops it to the page)");
    eq(t.q(".st-physio-work").title, "This signal is outside this recording: none of its times fall inside the recording.", "and says why");
    eq(sim.st.violations, [], "nothing unexpected");
  });
});

add("physio: a list without a signal, or a failed question, leaves the page as it was", async () => {
  const a = await api();
  const empty = physioSim(a, { candidates: () => candidatesAnswer({ eda: [], ibi: [], refused: [{ track: PH_HR, label: "Heart rate", text: PH_HEART_RATE }], alignment: [], notes: [] }) });
  await withTab(empty, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    eq(empty.physioPaths.length, 1, "asked once");
    check(!t.q(".st-physio") || t.q(".st-physio").hidden, "a heart rate alone shows nothing");
    eq(physioState(t).shown, false, "not shown");
  });
  const broken = physioSim(a);
  broken.st.faults.set("physio", new (a.ApiError)("down", 500));
  await withTab(broken, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    check(!t.q(".st-physio") || t.q(".st-physio").hidden, "a failed question shows nothing");
    eq(t.all(".mt-error:not([hidden])").length, 0, "and no error");
  });
});

add("physio: skin conductance is worked out for the stretch chosen above, with the settings, and the server's numbers and sentences are shown", async () => {
  const a = await api();
  const sim = physioSim(a);
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    t.q(".st-physio-threshold").value = "0.08";
    t.q(".st-physio-rise").value = "6";
    await phWork(t, sim);
    eq(sim.physioPaths.slice(1), [`api/rec/${RID}/physio/eda?track=${PH}&thr=0.08&maxrise=6`], "the question (the default stretch: no stretch in it)");
    eq(phRows(t, "Level of the signal in the stretch"), [["Values", "360"], ["Missing", "0"], ["Mean", "2.5 uS"], ["SD", "0.25 uS"], ["Median", "2.4 uS"], ["Lowest", "2 uS"], ["Highest", "3.5 uS"]], "level");
    eq(phRows(t, "Responses"), [["Responses found (at least)", "3"], ["Per minute of valid data (at least)", "2.4"], ["Amplitude, median", "0.25 uS"], ["Amplitude, largest", "0.5 uS"], ["Rise time, median", "1.8 s"],
      ["Half-recovery, median", "4.5 s (2 of 3 responses)"]], "responses");
    eq(phRows(t, "Settings used").map((r) => r[0]), ["Threshold", "Noise (of one value)", "Smallest rise counted", "Valid data"], "settings");
    eq(t.all(".st-physio-result table[aria-label='Single responses'] tbody tr").length, 3, "three single responses");
    const notes = t.all(".st-physio-result .mt-notes li").map((li) => li.textContent);
    eq(notes, edaAnswer().notes, "the notes are the server's, word for word");
    check(notes.includes(PH_LOWER) && notes.includes(PH_ALIGN) && notes.includes(PH_SWEAT), "the lower-bound sentence, the sentence about the shift and the caveat are shown");
    eq(t.text(".st-physio-result .mt-window"), "From 10:00:01 to 10:01:01 UTC (1 min)", "the stretch");
    eq(physioCalls(sim).filter((c) => c.m !== "GET").length, 0, "nothing but questions");
    eq(sim.st.violations, [], "nothing unexpected");
  });
});

add("physio: a stretch chosen in the picker goes into the question, and a change after the numbers makes them stale", async () => {
  const a = await api();
  const sim = physioSim(a);
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    await phWork(t, sim);
    check(t.q(".st-physio .mt-walknote").hidden, "fresh numbers: no stale line");
    const options = t.all(".sg-option");
    check(options.length >= 2, "the picker offers more than the walk");
    options[1].click();
    await until(() => !t.q(".st-physio .mt-walknote").hidden, 2000, "the stale line did not appear");
    eq(t.text(".st-physio .mt-walknote"), "The stretch or the settings changed after these numbers were worked out. Press Work out to see them again.", "the stale line");
    await phWork(t, sim);
    const last = sim.physioPaths[sim.physioPaths.length - 1];
    check(/\/physio\/eda\?track=sig_walk_skin_conductance&t0=\d+(\.\d+)?&t1=\d+(\.\d+)?&thr=0\.05&maxrise=5$/.test(last), `the stretch is in the question: ${last}`);
    check(t.q(".st-physio .mt-walknote").hidden, "fresh again");
    t.q(".st-physio-threshold").value = "0.1";
    t.q(".st-physio-threshold").dispatchEvent(new Event("change", { bubbles: true }));
    check(!t.q(".st-physio .mt-walknote").hidden, "a changed setting makes the numbers stale too");
  });
});

add("physio: an unknown unit is asked about, the refusal of the server is shown word for word, and the box lets the numbers through", async () => {
  const a = await api();
  const sim = physioSim(a, { eda: (path) => {
    if (!/assume=uS/.test(path)) throw new a.ApiError(PH_UNIT, 412, { error: PH_UNIT, code: "unit_not_confirmed" });
    return edaAnswer({ track: { id: PH_RAW, label: "EDA raw", unit: "uS", unit_confirmed_by_person: true } });
  } });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    phSelect(t, PH_RAW);
    check(!t.q(".st-physio-confirm").closest("label").hidden, "the unit question is shown for this signal");
    eq(t.text(".st-physio-confirm + .st-choice-text"), "This signal is in microsiemens (uS)", "the box");
    await phWork(t, sim);
    eq(phError(t), PH_UNIT, "the sentence of the server, word for word");
    check(!/assume/.test(sim.physioPaths[sim.physioPaths.length - 1]), "no confirmation was sent");
    eq(t.all(".st-physio-result table").length, 0, "no numbers");
    t.q(".st-physio-confirm").click();
    await phWork(t, sim);
    check(/track=sig_walk_eda_raw&thr=0\.05&maxrise=5&assume=uS$/.test(sim.physioPaths[sim.physioPaths.length - 1]), `the confirmation is in the question: ${sim.physioPaths[sim.physioPaths.length - 1]}`);
    check(t.q(".st-physio .mt-error[hidden]"), "no error now");
    check(t.all(".st-physio-result table").length >= 3, "the numbers are shown");
    phSelect(t, PH);
    check(t.q(".st-physio-confirm").closest("label").hidden, "a known unit has no box");
    eq(t.all(".st-physio-result table").length, 0, "another signal clears the numbers");
  });
});

add("physio: beat intervals take no settings and show the measures; below the gates the numbers are empty and the reasons are the server's", async () => {
  const a = await api();
  let gated = false;
  const sim = physioSim(a, { ibi: () => (gated ? ibiAnswer({ measures: null, beats: 20, gates: { ok: false, reasons: ["The numbers are not given: fewer than 30 valid intervals."] }, notes: ["The numbers are not given: fewer than 30 valid intervals."] }) : ibiAnswer()) });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    phSelect(t, PH_IBI);
    check(t.q(".st-physio-threshold").closest(".st-physio-settings").hidden, "no settings for beats");
    await phWork(t, sim);
    eq(sim.physioPaths[sim.physioPaths.length - 1], `api/rec/${RID}/physio/ibi?track=${PH_IBI}`, "the question");
    eq(phRows(t, "Beat intervals in the stretch"), [["Intervals used", "100"], ["Intervals left out", "0"], ["Share left out", "0 %"], ["Time covered", "1 min 22 s"], ["Mean interval", "825 ms"],
      ["Mean heart rate", "72.7 per min"], ["SDNN", "25.1 ms"], ["RMSSD", "50 ms"], ["pNN50", "0 %"]], "the measures");
    gated = true;
    await phWork(t, sim);
    eq(phRows(t, "Beat intervals in the stretch").slice(4).map((r) => r[1]), ["no data", "no data", "no data", "no data", "no data"], "no number below the gates");
    check(t.text(".st-physio-result").includes("The numbers are not given: fewer than 30 valid intervals."), "the reason is shown");
  });
});

add("physio: a refusal of the server is shown word for word, and nothing is left of earlier numbers", async () => {
  const a = await api();
  const SENTENCE = "This signal does not look like skin conductance: neither its title nor its unit says so. GazeWake works on a signal called EDA, GSR or skin conductance, or one with the unit microsiemens (uS).";
  let refuse = false;
  const sim = physioSim(a, { eda: () => { if (refuse) throw new a.ApiError(SENTENCE, 400, { error: SENTENCE, code: "not_skin_conductance" }); return edaAnswer(); } });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    await phWork(t, sim);
    check(t.all(".st-physio-result table").length >= 3, "numbers first");
    refuse = true;
    await phWork(t, sim);
    eq(phError(t), SENTENCE, "the refusal");
    eq(t.all(".st-physio-result table").length, 0, "the old numbers are gone");
  });
});

// two signals of one file with no unit: each needs its own tick
const phTwoRaw = () => candidatesAnswer({ eda: [
  { track: PH_RAW, label: "EDA A", unit: "", unit_known: false, needs_unit_confirmation: true, rate_hz: 4, detection: true, inside: true, samples_in_recording: 360, text: `About 4 values per second. ${PH_UNIT}` },
  { track: "sig_walk_eda_b", label: "EDA B", unit: "", unit_known: false, needs_unit_confirmation: true, rate_hz: 4, detection: true, inside: true, samples_in_recording: 360, text: `About 4 values per second. ${PH_UNIT}` },
], ibi: [], refused: [] });

add("physio: the tick for the unit belongs to ONE signal; the next signal chosen is asked about again", async () => {
  const a = await api();
  const sim = physioSim(a, { candidates: phTwoRaw, eda: (path) => {
    if (!/assume=uS/.test(path)) throw new a.ApiError(PH_UNIT, 412, { error: PH_UNIT, code: "unit_not_confirmed" });
    return edaAnswer();
  } });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    eq(t.q(".st-physio-signal").value, PH_RAW, "the first signal is chosen");
    const box = t.q(".st-physio-confirm");
    eq(box.checked, false, "not ticked at the start");
    box.click();
    await phWork(t, sim);
    check(/track=sig_walk_eda_raw&thr=0\.05&maxrise=5&assume=uS$/.test(sim.physioPaths[sim.physioPaths.length - 1]), `signal A with its tick: ${sim.physioPaths[sim.physioPaths.length - 1]}`);
    phSelect(t, "sig_walk_eda_b");
    eq([box.checked, t.q(".st-physio-confirm").closest("label").hidden], [false, false], "signal B: the box is shown, and it is NOT ticked (the tick was for A)");
    await phWork(t, sim);
    check(!/assume/.test(sim.physioPaths[sim.physioPaths.length - 1]), `signal B was asked without a confirmation: ${sim.physioPaths[sim.physioPaths.length - 1]}`);
    eq(phError(t), PH_UNIT, "and the server's refusal is shown word for word");
    phSelect(t, PH_RAW);
    eq(box.checked, true, "back to A: the tick that was made for A is still there");
    box.click();
    eq(box.checked, false, "unticking A takes it back");
    phSelect(t, "sig_walk_eda_b");
    phSelect(t, PH_RAW);
    eq(box.checked, false, "and it stays off");
  });
});

add("physio: numbers that arrive for the signal chosen BEFORE are not shown under the next one; a change of the stretch on the way is said", async () => {
  const a = await api();
  const sim = physioSim(a, { candidates: phTwoRaw, eda: (path) => edaAnswer({ track: { id: /eda_b/.test(path) ? "sig_walk_eda_b" : PH_RAW, label: /eda_b/.test(path) ? "EDA B" : "EDA A", unit: "uS", unit_confirmed_by_person: true } }) });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    t.q(".st-physio-confirm").click();
    phSelect(t, "sig_walk_eda_b");
    t.q(".st-physio-confirm").click();
    phSelect(t, PH_RAW);
    // 1. Work out for A, then choose B while the answer is on its way
    let release;
    sim.st.held.set("physio", new Promise((r) => { release = r; }));
    const heldBefore = sim.st.calls.filter((c) => c.m === "HELD").length;
    t.click(".st-physio-work");
    await until(() => sim.st.calls.filter((c) => c.m === "HELD").length > heldBefore, 2000, "the question did not reach the server");       // (it waits there: it is on its way)
    phSelect(t, "sig_walk_eda_b");
    eq([t.handle.state().physio.running, t.text(".st-physio .mt-status"), t.q(".st-physio-work").getAttribute("aria-disabled")], [false, "", null], "choosing another signal ends the waiting: Work out is on, no 'working' line");
    release();
    sim.st.held.delete("physio");
    await sleep(350);
    eq(t.all(".st-physio-result table").length, 0, "the numbers of A are not shown under B");
    eq([phError(t), t.handle.state().physio.haveResult], [null, false], "no error, no result");
    // 2. Work out for B, then change the stretch (a setting) while it is on its way: the numbers come, with the line that says they are out of date; and they name their signal
    sim.st.held.set("physio", new Promise((r) => { release = r; }));
    const heldB = sim.st.calls.filter((c) => c.m === "HELD").length;
    t.click(".st-physio-work");
    await until(() => sim.st.calls.filter((c) => c.m === "HELD").length > heldB, 2000, "the question did not reach the server (B)");
    t.q(".st-physio-threshold").value = "0.2";
    t.q(".st-physio-threshold").dispatchEvent(new Event("change", { bubbles: true }));
    release();
    sim.st.held.delete("physio");
    await until(() => t.all(".st-physio-result table").length >= 3, 3000, "the numbers of B did not come");
    check(!t.q(".st-physio .mt-walknote").hidden, "a setting changed on the way: the numbers say they are out of date");
    eq(t.text(".st-physio-result .st-physio-which"), "Signal: EDA B", "the numbers name their signal");
    await phWork(t, sim);
    check(t.q(".st-physio .mt-walknote").hidden, "fresh numbers: no line");
    eq(sim.st.violations, [], "nothing unexpected");
  });
});

add("physio: two signals with the same title are told apart in the list; the table of single responses scrolls inside its box; Work out keeps the keyboard focus", async () => {
  const a = await api();
  const P = await import("../js/statistics_physio.js");
  // the pure part
  const mk = (id, label, rate, inside = true) => ({ id, label, rate, inside });
  eq(P.optionTexts([mk("a", "Skin conductance", 4), mk("b", "Skin conductance", 1), mk("c", "IBI", null)]), ["Skin conductance (4 values per second)", "Skin conductance (1 value per second)", "IBI"], "the rate tells them apart");
  eq(P.optionTexts([mk("a", "Skin conductance", 4), mk("b", "Skin conductance", 4)]), ["Skin conductance (4 values per second) (1 of 2)", "Skin conductance (4 values per second) (2 of 2)"], "and then their place in the list");
  eq(P.optionTexts([mk("a", "X", null), mk("b", "X", null)]), ["X (1 of 2)", "X (2 of 2)"], "without a rate only the place");
  eq(P.optionTexts([mk("a", "Skin conductance", 4), mk("b", "Skin conductance", 4, false)]), ["Skin conductance", "Skin conductance (outside this recording)"], "a signal outside the recording already differs by its words, so nothing is added");
  eq([P.rateText(4), P.rateText(1), P.rateText(0.5), P.rateText(2.5), P.rateText(0), P.rateText(NaN)], ["4 values per second", "1 value per second", "1 value every 2 seconds", "2.5 values per second", "", ""], "the words for a rate");
  // in the page
  const sim = physioSim(a, { candidates: () => candidatesAnswer({ eda: [
    { track: "sig_one_skin_conductance", label: "Skin conductance", unit: "uS", unit_known: true, needs_unit_confirmation: false, rate_hz: 4, detection: true, inside: true, samples_in_recording: 360, text: "four" },
    { track: "sig_two_skin_conductance", label: "Skin conductance", unit: "uS", unit_known: true, needs_unit_confirmation: false, rate_hz: 1, detection: false, inside: true, samples_in_recording: 90, text: "one" },
  ], ibi: [], refused: [] }) });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    eq(t.all(".st-physio-signal option").map((o) => o.textContent), ["Skin conductance (4 values per second)", "Skin conductance (1 value per second)"], "the options of two signals with one title");
    const work = t.q(".st-physio-work");
    work.focus();
    check(document.activeElement === work, "premise: the button has the focus");
    t.click(".st-physio-work");
    await until(() => sim.physioPaths.length > 1 && !t.handle.state().physio.running, 3000, "the question was not answered");
    await sleep(40);
    check(document.activeElement === work, `Work out still has the focus after the numbers came (the focus is on ${document.activeElement && document.activeElement.tagName})`);
    const scroller = t.q(".st-physio-result .mt-scroll");
    check(scroller && scroller.querySelector("table[aria-label='Single responses']"), "the table of single responses lies in a box that scrolls sideways");
    eq(getComputedStyle(scroller).overflowX, "auto", "and the box does scroll");
  });
});

add("physio: the clocks moved in the Alignment tab make the section ask again; leaving the tab ends the questions", async () => {
  const a = await api();
  let k = 0;
  const sim = physioSim(a, { candidates: () => { k += 1; return candidatesAnswer(); } });
  const t = await mountTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] });
  try {
    await physioReady(t);
    await phWork(t, sim);
    const edaBefore = sim.physioPaths.filter((p) => /\/eda\?/.test(p)).length;
    t.ctx.bus.dispatchEvent(new CustomEvent("data:reloaded"));
    await until(() => k >= 2, 3000, "the candidates were not asked again");
    await until(() => sim.physioPaths.filter((p) => /\/eda\?/.test(p)).length > edaBefore, 3000, "the numbers on show were not worked out again");
    eq(physioState(t).usable.length, 4, "the list is still there");
  } finally {
    const asked = sim.physioPaths.length;
    t.done();
    t.ctx.bus.dispatchEvent(new CustomEvent("data:reloaded"));
    await sleep(120);
    eq(sim.physioPaths.length, asked, "no question after the tab was closed");
    eq(document.querySelectorAll(".st-physio").length, 0, "the section left the page");
  }
});

add("physio: an empty list after a move of the clocks takes the section away again", async () => {
  const a = await api();
  let k = 0;
  const sim = physioSim(a, { candidates: () => { k += 1; return k === 1 ? candidatesAnswer() : candidatesAnswer({ eda: [], ibi: [], refused: [], alignment: [], notes: [] }); } });
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    check(!t.q(".st-physio").hidden, "shown at first");
    t.ctx.bus.dispatchEvent(new CustomEvent("data:reloaded"));
    await until(() => k >= 2 && t.q(".st-physio").hidden, 3000, "the section stayed");
  });
});

add("physio: the page only asks; it never saves, never fetches on its own, keeps nothing in the browser", async () => {
  const a = await api();
  const sim = physioSim(a);
  await withTab(sim, { features: PH_FEATURES, tracks: [PH_LINE()] }, async (t) => {
    await physioReady(t);
    for (const id of [PH, PH_RAW, PH_IBI]) { phSelect(t, id); await phWork(t, sim); }
    eq(sim.st.calls.filter((c) => c.m === "PUT" || c.m === "POST").length, 0, "no write");
    eq(sim.st.violations, [], "nothing unexpected");
  });
});

// ================================================================= the last case: everything the tab showed

add("words: nothing the tab showed in any of the cases gives a verdict or speaks of a person's inner state", () => {
  const list = [...texts.keys()];
  check(list.length > 150, `only ${list.length} different texts were collected - the cases before this one did not show enough`);
  eq(forbiddenIn(list), [], "words that must not appear");
  const shownWords = list.join(" ");
  check(shownWords.includes("p (exploratory)") && shownWords.includes("Size of the difference, no p-value") && shownWords.includes("Values only"), "all three tiers were shown in some case");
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
    const r = { name: c.name, ok, detail, ms: Math.round(performance.now() - t0) };
    if (ok && /^SKIPPED/.test(detail)) r.skipped = true;                  // a case that did not run: it passed nothing and must not be counted as proof
    results.push(r);
    onResult(r);
  }
  return results;
}

// ================================================================= scenes (for a driver that looks at the tab or presses real keys in it)

export const scenes = {
  /** The tab with a result of two measures (one with a p-value) in a box of the width of the drawer: window.__stats = {t, sim}. */
  async results() {
    const a = await api();
    const sim = fakeServer(a, { library: makeLibrary(10), compare: () => answerOf([AIR(exploratory()), FIX()], { walks: walksOf(5, 5),
      warnings: [{ code: "repeated_participant", text: "Participant P01 has 2 walks in group A. Walks of one person are not independent of each other." }] }) });
    const t = await mountTab(sim, {});
    await t.ready();
    t.groups(5, 5);
    t.check("signal:air_temp"); t.check("fixations_per_min");
    t.click(".st-primary");
    await until(() => t.q(".st-card"), 3000, "no result");
    window.__stats = { t, sim };
  },
  /** The tab as it opens: the numbers of the walk, the choices, the downloads. */
  async walk() {
    const a = await api();
    const sim = fakeServer(a, { library: makeLibrary(6) });
    const t = await mountTab(sim, {});
    await t.ready();
    window.__stats = { t, sim };
  },
};
