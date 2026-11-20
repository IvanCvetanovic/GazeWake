// Browser self-test of the "Metrics" and "Gaze" tabs and their segment picker (docs/FEATURES_SPEC.md section 1).
// Runs on the test server of tools/selftest_metrics.py: the mock session (made-up data) with the real routes of the segment metrics. The tabs are
// mounted in the real analysis drawer, as the page does it. tools/selftest_metrics.py starts the server and Edge, waits for the result that this page
// posts to api/selftest, and prints a PASS / FAIL table. By hand: open .../static/selftest/metrics.html on that server.
// ?only=<part of a name> runs some checks; ?scene=<name> only opens the viewer in a state to look at (screenshots, real key presses).
import { start } from "../js/main.js";
import * as api from "../js/api.js";
import { mount as mountAnalysis } from "../js/analysis.js";
import { HOW, POINT_NOTE, POINT_WINDOW_MS, PX_NOTE, formatNumber, segmentList, withUnit } from "../js/segments.js";
import { WALK_OUTSIDE_DETAIL, WALK_OUTSIDE_NOTE } from "../js/walk.js";
import { buildModel, modelToText } from "../js/metrics.js";
import { summarize } from "../js/gazemap.js";

const incidents = [];
document.addEventListener("securitypolicyviolation", (e) => incidents.push(`blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}`));
window.addEventListener("error", (e) => incidents.push(`${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => incidents.push(`unhandled promise failure: ${e.reason && e.reason.message || e.reason}`));

const logBox = document.getElementById("log");
for (const [k, v] of Object.entries({ position: "fixed", right: "8px", bottom: "8px", zIndex: "1000", width: "40vw", maxHeight: "30vh", margin: "0", padding: "6px 8px", overflow: "auto",
  background: "rgba(0, 0, 0, 0.88)", color: "#8f8", font: "11px/1.3 Consolas, monospace", whiteSpace: "pre-wrap" })) logBox.style[k] = v;       // set by script: the page's policy forbids style text
const params = new URLSearchParams(location.search);
const only = (params.get("only") || "").toLowerCase();
const scene = params.get("scene");
const results = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { logBox.textContent += `\n${s}`; logBox.scrollTop = logBox.scrollHeight; };
const post = (payload) => fetch(`${api.base}api/selftest`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });

function check(condition, message) {
  if (!condition) throw new Error(message);
}
async function until(condition, ms, message) {
  const t0 = performance.now();
  for (;;) {
    const v = condition();
    if (v) return v;
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(15);
  }
}
async function test(name, fn) {
  if (only && !name.toLowerCase().includes(only)) return;
  const t0 = performance.now();
  let ok = true, detail = "";
  try {
    detail = (await fn()) || "";
  } catch (e) {
    ok = false;
    detail = e && e.message ? e.message : String(e);
  }
  results.push({ name, ok, detail, ms: Math.round(performance.now() - t0) });
  log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  - ${detail}` : ""}`);
}
/** Two animation frames: whatever was queued before (promise steps, redraws) has run. */
const nextFrame = () => new Promise((r) => { requestAnimationFrame(() => requestAnimationFrame(r)); setTimeout(r, 300); });
/**
 * A wait for the negative checks ("nothing was asked"). The pages debounce a question by 100 ms with a timer; a timer set LATER with a LONGER delay cannot
 * fire before it, so after this wait a question that was going to be sent has been sent. It is an ordering guarantee of timers, not a hope about speed.
 */
const afterDebounce = () => sleep(250);
const keydown = (key, target = document.body, init = {}) => {
  const ev = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(ev);
  return ev;
};

// ---------------------------------------------------------------- the viewer with the two tabs in the drawer

const TABS = [{ id: "metrics", label: "Metrics", module: "./metrics.js" }, { id: "gaze", label: "Gaze", module: "./gazemap.js" }];
const noopPanel = () => ({ resize() {}, destroy() {} });
const panel = (id) => document.querySelector(`#an-panel-${id}`);
let current = null;

async function buildSkeleton() {
  const html = await (await fetch(api.base)).text();
  const doc = new DOMParser().parseFromString(html, "text/html");
  for (const n of [...doc.body.children].filter((x) => x.tagName !== "SCRIPT" && x.tagName !== "NOSCRIPT").reverse()) document.body.prepend(document.importNode(n, true));
  check(document.getElementById("app") && document.getElementById("analysis"), "index.html lacks the page skeleton or the analysis drawer");
}

/** Opens the viewer with the drawer; `real` names the panels that are not replaced by empty ones; `wrap` replaces parts of the api. */
async function openApp({ tab = "metrics", wrap = {}, real = [], open = true } = {}) {
  if (current) { current.destroy(); current = null; }
  for (const k of ["analysis", "gazemap", "tracks"]) api.prefs.remove(k);
  const panels = { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs: TABS }) };
  for (const name of ["tracks", "lanes", "map"]) if (!real.includes(name)) panels[name] = noopPanel;
  const app = await start({ search: "", api: wrap, panels });
  check(!app.error, `the viewer did not open: ${app.error}`);
  current = app;
  window.__app = app;
  if (open) app.ctx.analysis.open(tab);
  return app;
}
function closeApp() {
  if (current) { current.destroy(); current = null; }
}

/** An api whose answers can be changed: handler(path, real) may return an answer, or call real(). Every path asked for is recorded in `calls`. */
function spy(handler = null) {
  const calls = [];
  const getJson = async (path) => {
    calls.push(path);
    return handler ? handler(path, () => api.getJson(path)) : api.getJson(path);
  };
  return { calls, wrap: { getJson } };
}
const metricsCalls = (s) => s.calls.filter((p) => /\/metrics(\?|$)/.test(p));
const gazeCalls = (s) => s.calls.filter((p) => /\/gazemap(\?|$)/.test(p));

const metricsReady = () => until(() => panel("metrics").querySelector(".mt-result table") && panel("metrics").querySelector(".mt-status").textContent === ""
  && panel("metrics").querySelector(".mt-result").getAttribute("aria-busy") === "false", 8000, "the metrics tab shows no numbers");
const gazeReady = () => until(() => { const w = panel("gaze").querySelector(".gz-summary"); return w && w.textContent !== "" && panel("gaze").querySelector(".gz-status").textContent === ""; }, 8000, "the gaze tab shows no map");
const options = (id) => [...panel(id).querySelectorAll(".sg-option")];
const chosen = (id) => panel(id).querySelector('.sg-option[aria-selected="true"]');
const labelOf = (o) => o.querySelector(".sg-label").textContent;
const pick = (id, text) => { const o = options(id).find((x) => labelOf(x) === text); check(o, `no choice called ${text}`); o.click(); };
const bus = (name, detail) => current.ctx.bus.dispatchEvent(new CustomEvent(name, { detail }));
const ANN = (id, label, t0, t1) => ({ id, lane: "Annotation", label, t0_ms: t0, t1_ms: t1, note: "", created: "2026-05-28T20:30:00Z" });
const MOCK_ANNOTATIONS = [ANN("a1", "crosses a square", 20000, 26000), ANN("a2", "looks at a thermometer", 41000, null)];

// ---------------------------------------------------------------- small independent helpers (not the code under test)

const rnd = (x, d) => { const f = 10 ** d; const r = Math.round(x * f) / f; return String(r === 0 ? 0 : r); };
/** The rule for numbers that are not counts or shares (U13), written out again here: by size, 100 or more none, 10 or more one decimal, else two. */
const mag = (x) => {
  const a = Math.abs(x);
  const s = a >= 100 ? x.toFixed(0) : a >= 10 ? x.toFixed(1) : x.toFixed(2);
  if (parseFloat(s) === 0) return x === 0 ? "0" : String(Number(x.toPrecision(2)));
  return String(parseFloat(s));
};
const hex = (s) => { const t = s.trim(); return [1, 3, 5].map((i) => parseInt(t.slice(i, i + 2), 16)); };
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
function luminance([r, g, b]) {
  const f = (v) => { const c = v / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}
const ratio = (a, b) => { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
const rgbOf = (text) => (text.match(/[\d.]+/g) || []).slice(0, 3).map(Number);
function backgroundOf(node) {
  for (let n = node; n; n = n.parentElement) {
    const c = rgbOf(getComputedStyle(n).backgroundColor);
    const alpha = (getComputedStyle(n).backgroundColor.match(/[\d.]+/g) || [])[3];
    if (c.length === 3 && (alpha === undefined || Number(alpha) > 0.5)) return c;
  }
  return [255, 255, 255];
}
const rowsOf = (section) => [...section.querySelectorAll("tbody tr")].filter((tr) => tr.querySelector("th[scope=row]")).map((tr) => [tr.querySelector("th").textContent, tr.querySelector("td").textContent]);

function knownDensity(n = 126) {
  const counts = Array.from({ length: 6 }, () => Array(8).fill(0));
  if (n) { counts[2][5] = 100; counts[0][0] = 25; counts[5][7] = 1; }
  return { width_px: 1600, height_px: 1200, bins: [8, 6], n, max: n ? 100 : 0, counts, fixations: n ? [{ x: 1200, y: 300, duration_ms: 250 }] : [],
    note: n ? "Based on 126 gaze samples (glasses worn, eyes found)." : "There are no gaze samples in this stretch." };
}
/** A spy whose answers to the heat map are the known density (everything else is real). */
const known = (density = knownDensity()) => spy(async (path, real) => (/\/gazemap/.test(path) ? structuredClone(density) : real()));
const pixel = (canvas, x, y) => Array.from(canvas.getContext("2d").getImageData(x, y, 1, 1).data);
const cell = (canvas, col, row, nx = 8, ny = 6) => pixel(canvas, Math.floor(((col + 0.5) / nx) * canvas.width), Math.floor(((row + 0.5) / ny) * canvas.height));
const near = (p, q, tol = 1) => p.slice(0, 3).every((v, i) => Math.abs(v - q[i]) <= tol);
const same = (p, q) => near(p, q, 0);

// ---------------------------------------------------------------- 1. the picker

async function pickerTests() {
  await test("picker: lists the walk, the whole recording and every annotation by label and time, with list-box roles", async () => {
    const app = await openApp();
    await metricsReady();
    const labels = options("metrics").map(labelOf);
    check(JSON.stringify(labels) === JSON.stringify(["The walk", "Whole recording", "crosses a square", "looks at a thermometer"]), `choices: ${labels.join(" | ")}`);
    const { fmt, session } = app.ctx;
    const detail = (o) => o.querySelector(".sg-detail").textContent;
    check(detail(options("metrics")[0]) === `${fmt.local(session.walk.start_ms)} - ${fmt.local(session.walk.end_ms)}`, `walk detail ${detail(options("metrics")[0])}`);
    check(detail(options("metrics")[2]) === `${fmt.local(20000)} - ${fmt.local(26000)}`, `annotation detail ${detail(options("metrics")[2])}`);
    check(/5 seconds from here/.test(detail(options("metrics")[3])), `a mark without an end says so: ${detail(options("metrics")[3])}`);
    const list = panel("metrics").querySelector(".sg-list");
    check(list.getAttribute("role") === "listbox" && list.tabIndex === 0 && document.getElementById(list.getAttribute("aria-labelledby")), "listbox, focusable, labelled");
    check(options("metrics").every((o) => o.getAttribute("role") === "option") && options("metrics").filter((o) => o.getAttribute("aria-selected") === "true").length === 1, "one chosen option");
    check(list.getAttribute("aria-activedescendant") === chosen("metrics").id && labelOf(chosen("metrics")) === "The walk", "the walk is chosen at first");
    return labels.join(", ");
  });

  await test("picker: follows the annotations (added, moved, removed); a removed choice falls back to the walk", async () => {
    const s = spy();
    await openApp({ wrap: s.wrap });
    await metricsReady();
    const [a1, a2] = MOCK_ANNOTATIONS;
    bus("annotations:changed", { items: [a1, a2, ANN("a3", "new mark", 60000, null)] });
    check(options("metrics").map(labelOf).join("|") === "The walk|Whole recording|crosses a square|looks at a thermometer|new mark", "added annotation listed in time order");
    pick("metrics", "new mark");
    await until(() => metricsCalls(s).some((p) => p.includes("t0=60000&t1=65000")), 4000, "a mark without an end must be asked for with a 5 s window");
    await metricsReady();
    bus("annotations:changed", { items: [a1, a2] });
    check(!options("metrics").some((o) => labelOf(o) === "new mark") && labelOf(chosen("metrics")) === "The walk", "the removed choice is gone, the walk is chosen");
    await until(() => metricsCalls(s).length >= 3 && !/t0=/.test(metricsCalls(s).at(-1)), 4000, "the walk is asked for again (no times: the server's own default)");
    await metricsReady();
    pick("metrics", "crosses a square");
    await until(() => metricsCalls(s).at(-1).includes("t0=20000&t1=26000"), 4000, "request for the annotation");
    await metricsReady();
    const before = metricsCalls(s).length;
    bus("annotations:changed", { items: [ANN("a1", "crosses a square", 22000, 27000), a2] });
    await until(() => metricsCalls(s).length > before && metricsCalls(s).at(-1).includes("t0=22000&t1=27000"), 4000, "a moved annotation is asked for again with its new times");
    check(labelOf(chosen("metrics")) === "crosses a square", "still the same choice");
    await metricsReady();
    bus("annotations:changed", { items: [ANN("a1", "renamed", 22000, 27000), a2] });
    await until(() => options("metrics").some((o) => labelOf(o) === "renamed"), 2000, "a new label is shown");
    const after = metricsCalls(s).length;
    bus("annotations:changed", { items: [ANN("a1", "renamed", 23000, 28000), a2] });                     // positive control: new times must ask
    await until(() => metricsCalls(s).length > after, 4000, "a moved annotation asks");
    check(metricsCalls(s).length === after + 1 && metricsCalls(s).at(-1).includes("t0=23000&t1=28000"), "a new label alone asked for nothing; only the move did");
  });

  await test("picker: a selected span appears and is chosen; clearing it brings back the earlier choice; a clicked moment is only offered", async () => {
    const s = spy();
    await openApp({ wrap: s.wrap });
    await metricsReady();
    pick("metrics", "Whole recording");
    await metricsReady();
    bus("select", { t0_ms: 30000, t1_ms: 40000, source: "tracks" });
    check(labelOf(chosen("metrics")) === "Selected span", `chosen: ${labelOf(chosen("metrics"))}`);
    await until(() => metricsCalls(s).at(-1).includes("t0=30000&t1=40000"), 4000, "request for the selected span");
    await metricsReady();
    bus("select", { t0_ms: 50000, t1_ms: 60000, source: "tracks" });
    check(options("metrics").filter((o) => labelOf(o) === "Selected span").length === 1, "one entry for the selection");
    await until(() => metricsCalls(s).at(-1).includes("t0=50000&t1=60000"), 4000, "the moved selection is asked for again");
    await metricsReady();
    bus("select", { t0_ms: null, t1_ms: null, source: "tracks" });
    check(!options("metrics").some((o) => labelOf(o) === "Selected span") && labelOf(chosen("metrics")) === "Whole recording", "cleared: back to the earlier choice");
    await metricsReady();
    bus("select", { t0_ms: 5000, t1_ms: 5000, source: "map" });
    check(options("metrics").some((o) => labelOf(o) === "Selected moment") && labelOf(chosen("metrics")) === "Whole recording", "a click on the map is offered but does not change the choice");
    bus("select", { t0_ms: null, t1_ms: null, source: "map" });
    bus("select", { t0_ms: 20000, t1_ms: 26000, source: "annotations" });
    check(labelOf(chosen("metrics")) === "crosses a square" && !options("metrics").some((o) => labelOf(o) === "Selected span"), "a selected annotation chooses that annotation, not a second entry");
    bus("select", { t0_ms: null, t1_ms: null, source: "annotations" });
    check(labelOf(chosen("metrics")) === "Whole recording", "and clearing it goes back again");
  });

  await test("picker: both tabs share the choice", async () => {
    await openApp();
    await metricsReady();
    pick("metrics", "Whole recording");
    current.ctx.analysis.open("gaze");
    await until(() => panel("gaze").querySelector(".sg-option"), 4000, "the gaze tab is mounted");
    check(labelOf(chosen("gaze")) === "Whole recording", `gaze tab shows ${labelOf(chosen("gaze"))}`);
    await gazeReady();
    pick("gaze", "looks at a thermometer");
    current.ctx.analysis.open("metrics");
    check(labelOf(chosen("metrics")) === "looks at a thermometer", "metrics tab follows the choice made in the gaze tab");
  });

  await test("picker: the arrow keys, Home, End and Page keys choose; the page's own keys do not act as well", async () => {
    const app = await openApp();
    await metricsReady();
    const list = panel("metrics").querySelector(".sg-list");
    list.focus();
    const { clock } = app.ctx;
    const rate = clock.rate, t = clock.t;
    const order = ["The walk", "Whole recording", "crosses a square", "looks at a thermometer"];
    const press = (key) => { const ev = keydown(key, list); check(ev.defaultPrevented, `${key} must be handled by the list`); return labelOf(chosen("metrics")); };
    check(press("ArrowDown") === order[1] && press("ArrowDown") === order[2], "ArrowDown moves down");
    check(press("ArrowUp") === order[1], "ArrowUp moves up");
    check(press("End") === order[3] && press("ArrowDown") === order[3], "End goes to the last and stays there");
    check(press("Home") === order[0] && press("ArrowUp") === order[0], "Home goes to the first and stays there");
    check(press("PageDown") === order[3] && press("PageUp") === order[0], "Page keys jump");
    check(list.getAttribute("aria-activedescendant") === chosen("metrics").id, "aria-activedescendant follows");
    check(clock.rate === rate && clock.t === t, "the playback speed and position are untouched");
    const other = keydown("x", list);
    check(!other.defaultPrevented, "other keys are left alone");
    await metricsReady();
  });

  await test("picker: segmentList gives a mark without an end (or of zero length) the 5 second window", async () => {
    const app = await openApp({ open: false });
    const list = segmentList({ session: app.ctx.session, annotations: [ANN("p", "point", 1000, null), ANN("z", "zero", 2000, 2000), ANN("s", "span", 3000, 4000)], selection: { t0_ms: 9000, t1_ms: 9000 }, fmt: app.ctx.fmt });
    const by = Object.fromEntries(list.map((x) => [x.id, x]));
    check(POINT_WINDOW_MS === 5000, "5 s");
    check(by["annotation:p"].t1_ms === 6000 && by["annotation:p"].point && by["annotation:z"].t1_ms === 7000 && by["annotation:z"].point, "points get 5 s");
    check(by["annotation:s"].t1_ms === 4000 && !by["annotation:s"].point, "a span keeps its end");
    check(by.selection.point && by.selection.t1_ms === 14000 && by.selection.label === "Selected moment", "a selection of zero length is a moment");
    check(by.walk.query === "" && by.recording.query.startsWith("?t0=0&t1="), "the walk is asked for without times");
    check(list.map((x) => x.id).join() === "walk,recording,selection,annotation:p,annotation:z,annotation:s", `order ${list.map((x) => x.id).join()}`);
  });
}

// ---------------------------------------------------------------- 2. the numbers

async function metricsTests() {
  await test("metrics: the numbers on screen are the numbers of the route", async () => {
    const app = await openApp();
    await metricsReady();
    const expected = await api.getJson(`api/rec/${app.ctx.session.rid}/metrics`);
    const sections = [...panel("metrics").querySelectorAll(".mt-group")];
    check(sections.length === 3, `${sections.length} groups`);
    const e = expected.eye, f = e.fixations, s = e.saccades, b = e.blinks, g = e.gaze_px, r = expected.route;
    const shows = (label, shown, value, d, suffix = "") => {
      const want = value === null ? "no data" : `${d === "auto" ? mag(value) : rnd(value, d)}${suffix}`;
      check(shown === want || shown.startsWith(`${want} `), `${label}: shown "${shown}", the route says ${value}`);
    };
    const eye = Object.fromEntries(rowsOf(sections[0]));
    shows("gaze samples", eye["Gaze samples"], e.gaze_samples, 0);
    shows("worn", eye["Glasses worn"], e.worn_fraction === null ? null : e.worn_fraction * 100, 1, " %");
    shows("valid", eye["Usable gaze (eyes open and found)"], e.valid_fraction === null ? null : e.valid_fraction * 100, 1, " %");
    shows("fixations", eye.Fixations, f.count, 0);
    shows("fixations per minute", eye["Fixations per minute"], f.per_minute, "auto");
    shows("fixation mean", eye["Fixation length, mean"], f.mean_duration_ms, "auto");
    shows("fixation median", eye["Fixation length, median"], f.median_duration_ms, "auto");
    shows("saccades", eye.Saccades, s.count, 0);
    shows("saccade size", eye["Saccade size, mean"], s.mean_amplitude_deg, "auto");
    shows("saccade speed", eye["Saccade peak speed, mean"], s.mean_peak_velocity_px_s, "auto");
    shows("blinks", eye.Blinks, b.count, 0);
    shows("blinks per minute", eye["Blinks per minute"], b.per_minute, "auto");
    shows("blink length", eye["Blink length, mean"], b.mean_duration_ms, "auto");
    shows("pupil left", eye["Pupil size, left eye"], e.pupil_mm.left, "auto");
    shows("pupil right", eye["Pupil size, right eye"], e.pupil_mm.right, "auto");
    shows("mean x", eye["Gaze position, mean x"], g.mean_x, "auto");
    shows("mean y", eye["Gaze position, mean y"], g.mean_y, "auto");
    shows("spread x", eye["Gaze position, spread in x (standard deviation)"], g.sd_x, "auto");
    shows("spread y", eye["Gaze position, spread in y (standard deviation)"], g.sd_y, "auto");
    const route = Object.fromEntries(rowsOf(sections[1]));
    shows("route points", route["GPS points in the stretch"], r.fixes, 0);
    shows("route covered", route["Route covered"], r.coverage_fraction === null ? null : r.coverage_fraction * 100, 1, " %");
    shows("distance", route.Distance, r.distance_m, "auto");
    shows("mean speed", route["Mean speed"], r.mean_speed_ms, "auto");
    shows("top speed", route["Top speed"], r.max_speed_ms, "auto");
    check(route.Distance.endsWith(" m") && route["Mean speed"].endsWith(" m/s") && eye["Pupil size, left eye"].endsWith(" mm"), "units are shown");
    check(/^[0-9.]+$/.test(eye["Fixations per minute"]) && /^[0-9.]+$/.test(eye["Blinks per minute"]), `a row that says "per minute" in its label does not say it again: ${eye["Fixations per minute"]} / ${eye["Blinks per minute"]}`);
    // the signals: one row per track of the session, the numbers of the route
    const rows = [...sections[2].querySelectorAll("tbody tr")].filter((tr) => tr.querySelector("th[scope=row]"));
    check(rows.length === expected.signals.length && rows.length <= app.ctx.session.tracks.length, `${rows.length} signal rows for ${expected.signals.length} signals (the session has ${app.ctx.session.tracks.length} tracks; the server may leave some out of the list)`);
    expected.signals.forEach((sig, i) => {
      const cells = [...rows[i].querySelectorAll("td")].map((td) => td.textContent);
      check(rows[i].querySelector("th").textContent.startsWith(sig.label), `row ${i} is ${rows[i].querySelector("th").textContent}, not ${sig.label}`);
      const want = sig.n ? [rnd(sig.n, 0), `${rnd(sig.coverage_fraction * 100, 0)} %`, ...["mean", "min", "max", "first", "last"].map((k) => mag(sig[k]))] : ["0", ...Array(6).fill("no data")];
      check(JSON.stringify(cells) === JSON.stringify(want), `${sig.id}: shown ${cells.join(" / ")}, the route says ${want.join(" / ")}`);
    });
    return `${rows.length} signals, ${Object.keys(eye).length + Object.keys(route).length} other numbers`;
  });

  await test("metrics: groups have their one-line explanation, tables are named and described, signals sit in their groups", async () => {
    await openApp();
    await metricsReady();
    const sections = [...panel("metrics").querySelectorAll(".mt-group")];
    check(sections.map((x) => x.querySelector("h3").textContent).join() === "Eye movement,Route,Signals", "group titles");
    check(sections.map((x) => x.querySelector(".mt-how").textContent).join("|") === [HOW.eye, HOW.route, HOW.signals].join("|"), "the explanations are the agreed sentences");
    for (const sec of sections) {
      const table = sec.querySelector("table");
      check(document.getElementById(table.getAttribute("aria-labelledby")) === sec.querySelector("h3") && document.getElementById(table.getAttribute("aria-describedby")) === sec.querySelector(".mt-how"), "table named by its heading and described by its sentence");
      check(table.querySelectorAll("th[scope=col]").length > 0 || table.querySelector("thead.sr-only"), "column headers");
    }
    const groups = [...sections[2].querySelectorAll(".mt-groupname th")].map((x) => x.textContent);
    check(groups.length >= 3 && groups.includes("Wristband (Empatica)"), `signal groups: ${groups.join(", ")}`);
    check([...sections[2].querySelectorAll("th[scope=col]")].map((x) => x.textContent).join() === "Signal,Values,Covers,Mean,Min,Max,First,Last", "signal columns");
    const air = [...sections[2].querySelectorAll("tbody tr")].find((tr) => /Air temperature/.test(tr.textContent));
    check(air && air.querySelector(".mt-unit").textContent.trim() === "(°C)", "units are written as people write them (degC -> °C)");
  });

  await test("metrics: nothing says NaN, undefined or null; no cell is empty; 'no data' stands where there is none", async () => {
    const far = [...MOCK_ANNOTATIONS, ANN("far", "after the end", 500000, 520000)];
    const s = spy();
    await openApp({ wrap: s.wrap });
    await metricsReady();
    bus("annotations:changed", { items: far });
    pick("metrics", "after the end");
    await until(() => metricsCalls(s).at(-1).includes("t0=500000"), 4000, "request for the stretch outside the recording");
    await metricsReady();
    const text = panel("metrics").textContent;
    check(!/NaN|undefined|null|Infinity|\[object/.test(text), `bad word in: ${(text.match(/NaN|undefined|null|Infinity|\[object/) || [])[0]}`);
    const cells = [...panel("metrics").querySelectorAll("td, th")];
    check(cells.every((c) => c.textContent.trim() !== ""), "an empty cell");
    check(text.includes("no data"), "'no data' appears");
    const eye = Object.fromEntries(rowsOf(panel("metrics").querySelectorAll(".mt-group")[0]));
    check(eye["Gaze samples"] === "0" && eye["Glasses worn"] === "no data" && eye.Fixations === "0" && eye["Fixations per minute"] === "no data", `empty stretch: ${JSON.stringify(eye).slice(0, 200)}`);
    check(/outside the recording/.test(panel("metrics").querySelector(".mt-notes-box").textContent), "the server's note says why");
    const rows = [...panel("metrics").querySelectorAll(".mt-signals tbody tr")].filter((tr) => tr.querySelector("th[scope=row]"));
    check(rows.every((tr) => tr.classList.contains("is-empty")), "every signal row is marked empty");
  });

  await test("metrics: a stretch of the walk shows the server's notes under the numbers", async () => {
    const app = await openApp();
    await metricsReady();
    const notes = [...panel("metrics").querySelectorAll(".mt-notes li")].map((li) => li.textContent);
    const expected = await api.getJson(`api/rec/${app.ctx.session.rid}/metrics`);
    check(JSON.stringify(notes) === JSON.stringify(expected.notes) && notes.length > 0, `notes: ${notes.length}`);
    check(panel("metrics").querySelector(".mt-notes-box h3").textContent === "Notes about this stretch", "heading of the notes");
    return `${notes.length} notes`;
  });

  await test("metrics: a mark without an end uses the 5 second window and says so", async () => {
    const s = spy();
    await openApp({ wrap: s.wrap });
    await metricsReady();
    check(panel("metrics").querySelector(".mt-pointnote").hidden, "no point note for the walk");
    pick("metrics", "looks at a thermometer");
    await until(() => metricsCalls(s).at(-1).includes("t0=41000&t1=46000"), 4000, "request with t1 = t0 + 5000");
    await metricsReady();
    const note = panel("metrics").querySelector(".mt-pointnote");
    check(!note.hidden && note.textContent === POINT_NOTE, `note: ${note.textContent}`);
    check(/\(5 s\)/.test(panel("metrics").querySelector(".mt-window").textContent), `window line: ${panel("metrics").querySelector(".mt-window").textContent}`);
    check(modelToText(buildModel(await api.getJson(`api/rec/${current.ctx.session.rid}/metrics?t0=41000&t1=46000`), { label: "x", point: true }, current.ctx.fmt)).includes(POINT_NOTE), "the copied text says it too");
  });

  await test("metrics: shows 'Computing ...' while it waits and never shows an answer that a newer question has replaced", async () => {
    let release = null, staleDone = false;
    const gate = new Promise((r) => { release = r; });
    // the walk (asked without times) waits until the test lets it go; the other questions are answered at once
    const s = spy(async (path, real) => { if (/\/metrics$/.test(path)) { await gate; const answer = await real(); staleDone = true; return answer; } return real(); });
    await openApp({ wrap: s.wrap });
    const win = () => panel("metrics").querySelector(".mt-window");
    const seen = [];
    const watch = new MutationObserver(() => seen.push(win().textContent));
    await until(() => panel("metrics").querySelector(".mt-root"), 4000, "mounted");
    watch.observe(win(), { childList: true, characterData: true, subtree: true });
    await until(() => metricsCalls(s).length >= 1, 4000, "the first question");
    const status = panel("metrics").querySelector(".mt-status");
    check(status.textContent === "Computing ..." && panel("metrics").querySelector(".mt-result").getAttribute("aria-busy") === "true" && status.getAttribute("role") === "status", `status "${status.textContent}"`);
    pick("metrics", "Whole recording");
    await until(() => /^Whole recording/.test(win().textContent), 6000, "the answer for the whole recording");
    release();                                                                                           // the slow answer for the walk arrives now; it must be ignored
    await until(() => staleDone, 6000, "the old answer arrives");
    await nextFrame();
    watch.disconnect();
    check(/^Whole recording/.test(win().textContent) && !seen.some((t) => /^The walk/.test(t)), `shown over time: ${seen.join(" | ")}`);
    check(status.textContent === "" && panel("metrics").querySelector(".mt-result").getAttribute("aria-busy") === "false", "computing is over");
    return `${metricsCalls(s).length} questions, the old answer was ignored`;
  });

  await test("metrics: a failure is a plain sentence with a way to try again; nothing technical is shown", async () => {
    let mode = "apierror";
    const s = spy(async (path, real) => {
      if (/\/metrics/.test(path) && mode === "apierror") throw new api.ApiError("GazeWake had a problem reading the numbers. Check that the recording file is still there, then try again.", 500);
      if (/\/metrics/.test(path) && mode === "typeerror") throw new TypeError("Cannot read properties of undefined (reading 'x')");
      return real();
    });
    await openApp({ wrap: s.wrap });
    const box = () => panel("metrics").querySelector(".mt-error");
    await until(() => box() && !box().hidden, 6000, "the failure text");
    check(box().getAttribute("role") === "alert" && /had a problem reading the numbers/.test(box().textContent), `text: ${box().textContent}`);
    check(!/TypeError|undefined|stack|at \w+\(/.test(box().textContent), "nothing technical");
    mode = "typeerror";
    panel("metrics").querySelector(".mt-error .mt-button").click();
    await until(() => metricsCalls(s).length >= 2, 4000, "try again asks again");
    await until(() => /could not be computed/.test(box().textContent), 4000, "a plain sentence for an unexpected fault");
    check(!/TypeError|Cannot read|undefined/.test(box().textContent), `unexpected fault shown as: ${box().textContent}`);
    mode = "ok";
    panel("metrics").querySelector(".mt-error .mt-button").click();
    await metricsReady();
    check(box().hidden, "the failure text goes away");
    // a real refusal of the server: a stretch ending before it starts cannot be asked for by the page, but a wrong address gets the server's own words
    const s2 = spy(async (path, real) => (/\/metrics/.test(path) ? api.getJson(path.replace(/rec\/[0-9a-f]{16}/, "rec/0123456789abcdef")) : real()));      // synthetic-ok (a made-up recording id that the server does not know)
    await openApp({ wrap: s2.wrap });
    await until(() => panel("metrics").querySelector(".mt-error") && !panel("metrics").querySelector(".mt-error").hidden, 6000, "the failure for an unknown recording");
    check(/could not find/.test(panel("metrics").querySelector(".mt-error-text").textContent), panel("metrics").querySelector(".mt-error-text").textContent);
  });

  await test("metrics: 'Copy as text' puts the shown numbers on the clipboard; if the browser refuses, the text is shown selected", async () => {
    await openApp();
    await metricsReady();
    let copied = null;
    Object.defineProperty(navigator, "clipboard", { value: { writeText: async (t) => { copied = t; } }, configurable: true });
    const button = [...panel("metrics").querySelectorAll("button")].find((b) => b.textContent === "Copy as text");
    check(button && !button.disabled, "button");
    button.click();
    await until(() => copied !== null, 3000, "nothing was copied");
    const sections = [...panel("metrics").querySelectorAll(".mt-group")];
    check(copied.startsWith('GazeWake: numbers for "The walk"'), copied.split("\n")[0]);
    for (const sec of sections.slice(0, 2)) for (const [label, text] of rowsOf(sec)) check(copied.includes(`${label}: ${text}\n`), `the text lacks "${label}: ${text}"`);
    const firstSignal = [...sections[2].querySelectorAll("tbody tr")].find((tr) => tr.querySelector("th[scope=row]") && !tr.classList.contains("is-empty"));
    const cells = [...firstSignal.querySelectorAll("td")].map((td) => td.textContent);
    check(copied.includes(`mean ${cells[2]}, lowest ${cells[3]}, highest ${cells[4]}, first ${cells[5]}, last ${cells[6]}; ${cells[0]} value`), "a signal line has the numbers of its row");
    check(copied.includes("\nNotes\n- ") && copied.includes("Eye movement\n") && copied.includes("\nRoute\n") && copied.includes("\nSignals\n") && !/NaN|undefined/.test(copied), "sections and notes");
    check(panel("metrics").querySelector(".mt-fallback").hidden, "no fallback when copying worked");
    Object.defineProperty(navigator, "clipboard", { value: { writeText: async () => { throw new Error("refused"); } }, configurable: true });
    button.click();
    await until(() => !panel("metrics").querySelector(".mt-fallback").hidden, 3000, "the fallback text area");
    const area = panel("metrics").querySelector(".mt-textarea");
    check(area.value === copied && area.readOnly && document.activeElement === area && area.selectionEnd - area.selectionStart === area.value.length, "the text is shown, selected, in a read-only box");
    check(document.querySelector(`label[for="${area.id}"]`), "the box has a label");
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    panel("metrics").querySelector(".mt-fallback").hidden = true;
    button.click();
    await until(() => !panel("metrics").querySelector(".mt-fallback").hidden, 3000, "the fallback when there is no clipboard at all");
    delete navigator.clipboard;
    return `${copied.length} characters`;
  });

  await test("metrics: the download link is the segments table; the file has the agreed header, a byte-order mark and CRLF", async () => {
    const app = await openApp();
    await metricsReady();
    const link = [...panel("metrics").querySelectorAll("a")].find((a) => a.textContent === "Download segments (CSV)");
    check(link && link.getAttribute("href") === `${api.base}api/rec/${app.ctx.session.rid}/export/segments.csv` && link.hasAttribute("download"), `link ${link && link.getAttribute("href")}`);
    check(/protected project folder/.test(panel("metrics").textContent), "the data-policy hint is shown");
    const r = await fetch(link.href);
    const bytes = new Uint8Array(await r.arrayBuffer());
    check(r.status === 200 && bytes[0] === 0xEF && bytes[1] === 0xBB && bytes[2] === 0xBF, "status and byte-order mark");
    const text = new TextDecoder().decode(bytes.slice(3));
    const lines = text.split("\r\n");
    check(lines.at(-1) === "" && !text.replace(/\r\n/g, "").includes("\n"), "CRLF line ends");
    const header = lines[0].split(",");
    const listed = (await api.getJson(`api/rec/${app.ctx.session.rid}/metrics`)).signals.length;                 // one group of six columns for every signal the numbers list
    check(header.slice(0, 3).join() === "segment_id,segment,kind" && header.length === 11 + 24 + 6 * listed, `${header.length} columns for ${listed} listed signals`);
    check(lines[1].startsWith("recording,Whole recording,recording,") && lines[2].startsWith("walk,The walk,walk,"), "the first rows are the recording and the walk");
    check(lines.filter((l) => l.startsWith("annotation:")).length === 2, "one row per saved annotation");
    return `${lines.length - 2} rows`;
  });

  await test("metrics: a tab that is hidden does no work; showing it asks once; the alignment changing the data asks again", async () => {
    const s = spy();
    const app = await openApp({ wrap: s.wrap });
    await metricsReady();
    const base = metricsCalls(s).length;
    app.ctx.analysis.open("gaze");
    await gazeReady();
    const gazeBefore = gazeCalls(s).length;
    bus("select", { t0_ms: 30000, t1_ms: 40000, source: "tracks" });
    await until(() => gazeCalls(s).length > gazeBefore, 4000, "the visible tab does ask");       // the positive control: it asks, so a question of the hidden tab would be out too
    check(metricsCalls(s).length === base && panel("metrics").querySelector(".mt-status").textContent === "", `the hidden tab asked ${metricsCalls(s).length - base} time(s)`);
    app.ctx.analysis.open("metrics");
    await until(() => metricsCalls(s).length === base + 1, 4000, "showing the tab asks once for what changed");
    await metricsReady();
    check(metricsCalls(s).at(-1).includes("t0=30000&t1=40000"), "it asks for the selection made meanwhile");
    app.ctx.analysis.close();
    const closed = metricsCalls(s).length;
    bus("select", { t0_ms: 31000, t1_ms: 41000, source: "tracks" });
    check(panel("metrics").querySelector(".mt-status").textContent === "", "a closed drawer does not even start computing");
    await afterDebounce();
    check(metricsCalls(s).length === closed, "a closed drawer asks for nothing");
    app.ctx.analysis.open("metrics");
    await until(() => metricsCalls(s).length === closed + 1, 4000, "opening the drawer asks once");
    await metricsReady();
    bus("data:reloaded", { tracks: true, route: false });
    await until(() => metricsCalls(s).length === closed + 2, 4000, "new data (alignment) ask again");
  });

  await test("metrics: the tab and the picker clean up every listener when destroyed", async () => {
    const app = await openApp({ open: false });
    const live = { bus: 0, selection: 0, media: 0, observers: 0 };
    const wrapAdd = (target, key, add, remove) => {
      const a = target[add].bind(target), r = target[remove].bind(target);
      target[add] = (...args) => { live[key] += 1; return a(...args); };
      target[remove] = (...args) => { live[key] -= 1; return r(...args); };
    };
    wrapAdd(app.ctx.bus, "bus", "addEventListener", "removeEventListener");
    wrapAdd(app.ctx.selection, "selection", "on", "off");
    const realMedia = window.matchMedia, RealObserver = window.ResizeObserver;
    window.matchMedia = (q) => { const m = realMedia.call(window, q); wrapAdd(m, "media", "addEventListener", "removeEventListener"); return m; };
    window.ResizeObserver = class extends RealObserver {
      constructor(fn) { super(fn); live.observers += 1; }
      disconnect() { live.observers -= 1; super.disconnect(); }
    };
    try {
      const metrics = await import("../js/metrics.js"), gaze = await import("../js/gazemap.js");
      for (let round = 0; round < 3; round++) {
        const hosts = [document.createElement("div"), document.createElement("div")];
        hosts.forEach((h) => document.body.appendChild(h));
        const handles = [metrics.mount(hosts[0], app.ctx), gaze.mount(hosts[1], app.ctx)];
        await until(() => hosts[0].querySelector(".mt-result table") && hosts[1].querySelector(".gz-summary").textContent, 8000, "both tabs show their answer");
        check(live.bus > 0 && live.selection > 0, `listeners are in use: ${JSON.stringify(live)}`);
        handles.forEach((h) => h.destroy());
        hosts.forEach((h) => h.remove());
        check(hosts.every((h) => h.childElementCount === 0), "destroy empties the host");
      }
      check(live.bus === 0 && live.selection === 0 && live.media === 0 && live.observers === 0, `listeners left behind: ${JSON.stringify(live)}`);
      check(document.querySelectorAll('link[href$="css/metrics.css"]').length === 1, "the stylesheet is added once");
    } finally {
      window.matchMedia = realMedia;
      window.ResizeObserver = RealObserver;
    }
  });

  await test("metrics: after destroy nothing is asked and nothing breaks", async () => {
    const s = spy();
    const app = await openApp({ wrap: s.wrap });
    await metricsReady();
    const n = s.calls.length;
    const bus0 = app.ctx.bus;
    app.destroy();
    current = null;
    bus0.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 1000, t1_ms: 9000, source: "tracks" } }));
    bus0.dispatchEvent(new CustomEvent("annotations:changed", { detail: { items: [] } }));
    bus0.dispatchEvent(new CustomEvent("data:reloaded", { detail: {} }));
    await afterDebounce();
    check(s.calls.length === n, `${s.calls.length - n} requests after destroy`);
  });
}

// ---------------------------------------------------------------- 3. the heat map

async function gazeTests() {

  await test("gaze: the canvas paints the busiest cell in the top colour, empty cells as the field, the middle ones in between", async () => {
    const s = known();
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const canvas = panel("gaze").querySelector(".gz-canvas");
    const [r0, r1, r2, r3] = ["--gz-r0", "--gz-r1", "--gz-r2", "--gz-r3"].map((n) => hex(css(n)));
    const field = hex(css("--gz-field"));
    check(same(cell(canvas, 5, 2), r3), `busiest cell ${cell(canvas, 5, 2)} should be ${r3}`);
    check(same(cell(canvas, 3, 3), field) && same(cell(canvas, 6, 4), field), `empty cells ${cell(canvas, 3, 3)} / ${cell(canvas, 6, 4)} should be the field ${field}`);
    // 25 of 100 is a quarter of the way up the ramp of four colours: three quarters of the way from the first to the second
    const quarter = r0.map((v, i) => v + (r1[i] - v) * 0.75);
    check(near(cell(canvas, 0, 0), quarter, 1), `a quarter: ${cell(canvas, 0, 0)} should be about ${quarter.map(Math.round)}`);
    const one = r0.map((v, i) => v + (r1[i] - v) * 0.03);
    check(near(cell(canvas, 7, 5), one, 1), `1 of 100: ${cell(canvas, 7, 5)} should be about ${one.map(Math.round)}`);
    check(luminance(cell(canvas, 5, 2)) !== luminance(field), "the busiest cell differs from the field");
    return `${canvas.width} x ${canvas.height} px`;
  });

  await test("gaze: the frame is 4:3 of the picture, with a cross in the middle, a dot per fixation that can be switched off, and the legend", async () => {
    const s = known();
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const canvas = panel("gaze").querySelector(".gz-canvas");
    check(Math.abs(canvas.width / canvas.height - 4 / 3) < 0.01, `shape ${canvas.width} x ${canvas.height}`);
    const colour = (n) => hex(css(n));
    check(same(pixel(canvas, 0, 0), colour("--gz-frame")), `frame ${pixel(canvas, 0, 0)}`);
    const cx = Math.round(canvas.width / 2), cy = Math.round(canvas.height / 2);
    check(same(pixel(canvas, cx, cy), colour("--gz-cross")), `cross ${pixel(canvas, cx, cy)}`);
    check(same(pixel(canvas, cx - 6, cy), colour("--gz-cross")) || same(pixel(canvas, cx + 6, cy), colour("--gz-cross")), "the arms of the cross");
    const dot = () => pixel(canvas, Math.round(0.75 * canvas.width), Math.round(0.25 * canvas.height));
    check(same(dot(), colour("--gz-dot")), `dot ${dot()} should be ${colour("--gz-dot")}`);
    const box = panel("gaze").querySelector(".gz-check input[type=checkbox]");
    box.click();
    check(!box.checked && same(dot(), colour("--gz-field")), `dots off: ${dot()}`);
    box.click();
    check(box.checked && same(dot(), colour("--gz-dot")), "dots on again");
    const low = panel("gaze").querySelector(".gz-legend-low"), high = panel("gaze").querySelector(".gz-legend-high");
    check(low.textContent === "0" && high.textContent === "100 (busiest cell)", `legend ${low.textContent} .. ${high.textContent}`);
    const share = [...panel("gaze").querySelectorAll("input[type=radio]")].find((r) => r.value === "share");
    share.click();
    check(low.textContent === "0 %" && high.textContent === "79.4 %", `legend in shares: ${low.textContent} .. ${high.textContent}`);       // 100 / 126 = 0.7937
    check(JSON.stringify(api.prefs.get("gazemap", null)) === JSON.stringify({ dots: true, mode: "share" }), "the choices are remembered (choices only)");
    const bar = panel("gaze").querySelector(".gz-legend-bar");
    check(near(pixel(bar, 157, 6), hex(css("--gz-r3")), 6) && near(pixel(bar, 2, 6), hex(css("--gz-r0")), 6), `the legend runs from ${pixel(bar, 2, 6)} to ${pixel(bar, 157, 6)}`);
    api.prefs.remove("gazemap");
  });

  await test("gaze: the text alternative says samples, busiest cell and the share in the middle third", async () => {
    const s = known();
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const summary = panel("gaze").querySelector(".gz-summary").textContent, canvas = panel("gaze").querySelector(".gz-canvas");
    // busiest cell: column 5 of 8, row 2 of 6: its centre is at x = 6.5/8 and y = 3.5/6 ... that is right of the middle (x third 2) and in the middle row (y third 1): "right"
    check(summary === "126 gaze samples could be placed in the picture (glasses worn, eyes open, inside the picture). The busiest cell lies in the right of the picture and holds 79.4 % of the placed samples. About 0 % of them fell in the middle third of the picture.", summary);
    check(canvas.getAttribute("role") === "img" && canvas.getAttribute("aria-label").includes(summary) && canvas.getAttribute("aria-describedby") === panel("gaze").querySelector(".gz-summary").id, "aria-label and description");
    check(/field of view/.test(panel("gaze").querySelector(".gz-lead").textContent) && panel("gaze").querySelector(".gz-lead").textContent === "Where the person looked in the camera's field of view. The camera turns with the head, so this is not a position on the street.", "the sentence about the camera");
    check(panel("gaze").querySelector(".gz-how").textContent === HOW.gaze, "how it is computed");
    // the same function on a grid whose middle third is one cell: 3 x 3 cells, 40 samples in the middle cell and 10 in the corner
    const nine = Array.from({ length: 3 }, () => Array(3).fill(0));
    nine[1][1] = 40;
    nine[0][0] = 10;
    const sum = summarize({ bins: [3, 3], n: 50, max: 40, counts: nine, note: "" });
    check(sum.middle === 0.8 && sum.peak.where === "centre" && sum.text.includes("About 80 % of them fell in the middle third"), `3 x 3: ${sum.text}`);
    const empty = summarize(knownDensity(0));
    check(empty.n === 0 && empty.text === "There are no gaze samples in this stretch.", empty.text);
  });

  await test("gaze: no data gives a blank field with only the frame and the cross, and says why", async () => {
    const s = known(knownDensity(0));
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const canvas = panel("gaze").querySelector(".gz-canvas");
    const allowed = ["--gz-field", "--gz-frame", "--gz-cross", "--gz-ring"].map((n) => hex(css(n)));
    const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    let other = 0, field = 0;
    const f = allowed[0];
    for (let i = 0; i < data.length; i += 4) {
      if (!allowed.some((c) => c[0] === data[i] && c[1] === data[i + 1] && c[2] === data[i + 2])) other++;
      else if (data[i] === f[0] && data[i + 1] === f[1] && data[i + 2] === f[2]) field++;
    }
    check(other === 0 && field > 0.9 * canvas.width * canvas.height, `${other} pixels of another colour, ${field} of the field`);
    check(panel("gaze").querySelector(".gz-summary").textContent === "There are no gaze samples in this stretch." && panel("gaze").querySelector(".gz-legend").hidden, "the words, no legend");
    check(!/NaN|undefined|null/.test(panel("gaze").textContent), "no technical words");
  });

  await test("gaze: the real route gives a map whose words match its counts; a stretch outside the recording is blank", async () => {
    const s = spy();
    const app = await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const d = await api.getJson(`api/rec/${app.ctx.session.rid}/gazemap?bins=32x24`);
    check(gazeCalls(s)[0].endsWith("?bins=32x24"), `the walk is asked for with ${gazeCalls(s)[0]}`);
    const words = panel("gaze").querySelector(".gz-summary").textContent;
    const lead = Number.isFinite(d.samples_total) ? `${d.n} of ${d.samples_total}` : `${d.n}`;                      // the server may or may not say how many samples there are in all
    check(words.startsWith(`${lead} gaze samples could be placed in the picture`), words);
    // own computation of the share of the middle third: cells whose centre lies in [1/3, 2/3] in both directions
    let mid = 0, peak = -1;
    d.counts.forEach((row, j) => row.forEach((c, i) => { if (c > peak) peak = c; const x = (i + 0.5) / 32, y = (j + 0.5) / 24; if (x >= 1 / 3 && x <= 2 / 3 && y >= 1 / 3 && y <= 2 / 3) mid += c; }));
    check(words.includes(`holds ${rnd((peak / d.n) * 100, 1)} % of the placed samples`) && words.includes(`About ${rnd((mid / d.n) * 100, 0)} % of them`), `words: ${words}; peak ${peak}, middle ${mid}, n ${d.n}`);
    const canvas = panel("gaze").querySelector(".gz-canvas");
    const field = hex(css("--gz-field"));
    let painted = 0;
    const px = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    for (let i = 0; i < px.length; i += 4) if (Math.abs(px[i] - field[0]) + Math.abs(px[i + 1] - field[1]) + Math.abs(px[i + 2] - field[2]) > 60) painted++;
    check(painted > 200, `${painted} painted pixels`);
    bus("annotations:changed", { items: [...MOCK_ANNOTATIONS, ANN("far", "after the end", 500000, 520000)] });
    pick("gaze", "after the end");
    await until(() => gazeCalls(s).at(-1).includes("t0=500000"), 4000, "asked for the stretch outside the recording");
    await until(() => /outside the recording/.test(panel("gaze").querySelector(".gz-summary").textContent), 4000, "the words say so");
    check(panel("gaze").querySelector(".gz-window").textContent.includes("Outside the recording"), panel("gaze").querySelector(".gz-window").textContent);
    return `${d.n} samples, ${painted} painted pixels`;
  });

  await test("gaze: pointing at the map names the cell; the tooltip goes away", async () => {
    const s = known();
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const canvas = panel("gaze").querySelector(".gz-canvas"), tip = panel("gaze").querySelector(".gz-tip");
    const box = canvas.getBoundingClientRect();
    canvas.dispatchEvent(new PointerEvent("pointermove", { clientX: box.left + box.width * (5.5 / 8), clientY: box.top + box.height * (2.5 / 6), bubbles: true }));
    check(!tip.hidden && tip.textContent === "100 samples (79.4 %) in column 6 of 8, row 3 of 6", `tooltip: ${tip.textContent}`);
    canvas.dispatchEvent(new PointerEvent("pointerleave", { bubbles: true }));
    check(tip.hidden, "hidden again");
  });

  await test("gaze: the map follows the choice (its own question for each stretch, bins of 32 x 24) and keeps the old picture while it computes", async () => {
    let release = null;
    const gate = new Promise((r) => { release = r; });
    const s = spy(async (path, real) => { if (/t0=0&/.test(path)) await gate; return real(); });          // the whole recording waits until the test lets it go
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const canvas = panel("gaze").querySelector(".gz-canvas");
    pick("gaze", "Whole recording");
    await until(() => gazeCalls(s).some((p) => p.includes("t0=0&t1=") && p.endsWith("&bins=32x24")), 4000, "question for the whole recording");
    check(panel("gaze").querySelector(".gz-status").textContent === "Computing ..." && panel("gaze").querySelector(".gz-root").classList.contains("is-busy") && canvas.width > 0, "computing is shown, the picture stays");
    release();
    await gazeReady();
    check(/^Whole recording/.test(panel("gaze").querySelector(".gz-window").textContent), panel("gaze").querySelector(".gz-window").textContent);
  });

  await test("gaze: a failure is a plain sentence with 'Try again'", async () => {
    let fail = true;
    const s = spy(async (path, real) => { if (/\/gazemap/.test(path) && fail) throw new api.ApiError("GazeWake had a problem reading the gaze data. Try again.", 500); return real(); });
    await openApp({ tab: "gaze", wrap: s.wrap });
    const box = () => panel("gaze").querySelector(".gz-error");
    await until(() => box() && !box().hidden, 6000, "failure text");
    check(box().textContent.startsWith("GazeWake had a problem") && !/undefined|TypeError/.test(box().textContent), box().textContent);
    fail = false;
    panel("gaze").querySelector(".gz-error .gz-button").click();
    await gazeReady();
    check(box().hidden, "gone after trying again");
  });
}

// ---------------------------------------------------------------- 3b. defects found by the review (each check fails on the version before the fix)

/**
 * A spy whose answers to a question WITHOUT times ("the walk": the server's own default) are those of a server whose default is the counted walk of the
 * page's own session.walk (the mock server has its own fixed walk and knows nothing of the shift made in these checks). Questions with times go through.
 */
function walkSpy() {
  return spy(async (path, real) => {
    if (/\/(metrics|gazemap)(\?bins=\d+x\d+)?$/.test(path)) {
      const { walk, duration_ms: D } = current.ctx.session;
      return api.getJson(`${path}${path.includes("?") ? "&" : "?"}t0=${Math.max(0, walk.start_ms)}&t1=${Math.min(D, walk.end_ms)}`);
    }
    return real();
  });
}
const windowWords = (id) => panel(id).querySelector(id === "metrics" ? ".mt-window" : ".gz-window").textContent;
const walkEntry = (id) => options(id).find((o) => labelOf(o) === "The walk");
const entryDetail = (id) => walkEntry(id).querySelector(".sg-detail").textContent;
const reloaded = () => bus("data:reloaded", { tracks: true, route: true });

async function reviewTests() {
  await test("walk (U2): after a shift the list, the Metrics window and the Gaze heading show the new walk, and say the same words", async () => {
    const s = walkSpy();
    const app = await openApp({ wrap: s.wrap });
    await metricsReady();
    app.ctx.analysis.open("gaze");
    await gazeReady();
    const { session, fmt } = app.ctx;
    const walk = session.walk, keep = { ...walk };
    try {
      check(windowWords("metrics") === windowWords("gaze") && windowWords("gaze").includes(fmt.local(keep.start_ms)), `before the shift: ${windowWords("metrics")} | ${windowWords("gaze")}`);
      const asked = gazeCalls(s).length;
      walk.start_ms = keep.start_ms + 5000;                                       // the Alignment tab changes the walk IN PLACE and then says data:reloaded
      walk.end_ms = keep.end_ms + 5000;
      reloaded();
      await until(() => gazeCalls(s).length > asked, 4000, "the Gaze tab asks again");
      await gazeReady();
      check(entryDetail("gaze") === `${fmt.local(walk.start_ms)} - ${fmt.local(walk.end_ms)}`, `the list entry says ${entryDetail("gaze")}`);
      check(windowWords("gaze").includes(`From ${fmt.local(walk.start_ms)} to ${fmt.local(walk.end_ms)}`), `the Gaze heading says ${windowWords("gaze")}`);
      check(!/t0=/.test(gazeCalls(s).at(-1)), "the walk is still asked for without times (the server's default is the same window)");
      app.ctx.analysis.open("metrics");
      await until(() => /The walk - From/.test(windowWords("metrics")) && windowWords("metrics").includes(fmt.local(walk.start_ms)), 4000, "the Metrics tab shows the new window");
      await metricsReady();
      check(windowWords("metrics") === windowWords("gaze"), `one choice, one wording: ${windowWords("metrics")} | ${windowWords("gaze")}`);
      check(entryDetail("metrics") === entryDetail("gaze"), "the entry is the same in both tabs");
    } finally { walk.start_ms = keep.start_ms; walk.end_ms = keep.end_ms; }
  });

  await test("walk (U3): a walk wholly outside the recording stays in the list with a plain detail; the default is the whole recording, with a note; asking for the walk sends its own times", async () => {
    const s = walkSpy();
    const app = await openApp({ wrap: s.wrap });
    await metricsReady();
    app.ctx.analysis.open("gaze");
    await gazeReady();
    const { session, fmt } = app.ctx;
    const D = session.duration_ms;
    const walk = session.walk, keep = { ...walk };
    try {
      walk.start_ms = D + 3613876;                                                // a phone clock one hour off
      walk.end_ms = D + 3675876;
      const asked = gazeCalls(s).length;
      reloaded();
      await until(() => labelOf(chosen("gaze")) === "Whole recording" && gazeCalls(s).length > asked, 4000, "the default falls back to the whole recording");
      await gazeReady();
      const e = walkEntry("gaze");
      check(e && e.dataset.outside === "true" && entryDetail("gaze") === WALK_OUTSIDE_DETAIL, `the walk is listed, saying why it has no numbers: ${e && entryDetail("gaze")}`);
      check(!/\d\d:\d\d:\d\d/.test(entryDetail("gaze")), "and without a clock time that belongs to nothing");
      const note = panel("gaze").querySelector(".gz-walknote");
      check(!note.hidden && note.textContent === WALK_OUTSIDE_NOTE, `the note: ${note.textContent}`);
      check(/^Whole recording - From /.test(windowWords("gaze")) && gazeCalls(s).at(-1).startsWith(`api/rec/${session.rid}/gazemap?t0=0&t1=${D}`), `the default asks for the whole recording: ${gazeCalls(s).at(-1)}`);
      app.ctx.analysis.open("metrics");
      await until(() => /^Whole recording - From/.test(windowWords("metrics")), 4000, "the Metrics tab shows the whole recording");
      await metricsReady();
      const whole = await api.getJson(`api/rec/${session.rid}/metrics?t0=0&t1=${D}`);
      check(rowsOf(panel("metrics").querySelectorAll(".mt-group")[0]).find(([l]) => l === "Gaze samples")[1] === String(whole.eye.gaze_samples), "the numbers are those of the whole recording, under that name");
      check(!panel("metrics").querySelector(".mt-walknote").hidden && panel("metrics").querySelector(".mt-walknote").textContent === WALK_OUTSIDE_NOTE, "the note is in the Metrics tab as well");
      // choosing the walk: its own times go to the server, which says that nothing of it lies inside the recording
      pick("metrics", "The walk");
      await until(() => metricsCalls(s).at(-1).includes(`t0=${walk.start_ms}&t1=${walk.end_ms}`), 4000, "the walk is asked for with its own times");
      await metricsReady();
      check(windowWords("metrics") === "The walk - Outside the recording.", windowWords("metrics"));
      check(rowsOf(panel("metrics").querySelectorAll(".mt-group")[0]).find(([l]) => l === "Gaze samples")[1] === "0", "no whole-recording numbers under the walk's name");
      check(/outside the recording/.test(panel("metrics").querySelector(".mt-notes-box").textContent) && panel("metrics").querySelector(".mt-walknote").hidden, "the server's sentence is shown; the fall-back note is not (nothing fell back)");
      app.ctx.analysis.open("gaze");
      await until(() => windowWords("gaze") === "The walk - Outside the recording.", 4000, "the Gaze tab follows the choice");
      await gazeReady();
      check(windowWords("gaze") === windowWords("metrics") && /outside the recording/.test(panel("gaze").querySelector(".gz-summary").textContent), "the same words in both tabs");
    } finally { walk.start_ms = keep.start_ms; walk.end_ms = keep.end_ms; reloaded(); }
  });

  await test("walk (U3): the automatic choice follows the walk (outside: whole recording; back inside: the walk); a choice of the person is kept", async () => {
    const s = walkSpy();
    const app = await openApp({ wrap: s.wrap });
    await metricsReady();
    const { session } = app.ctx;
    const D = session.duration_ms;
    const walk = session.walk, keep = { ...walk };
    const outside = () => { walk.start_ms = D + 3600000; walk.end_ms = D + 3660000; reloaded(); };
    const inside = () => { walk.start_ms = keep.start_ms; walk.end_ms = keep.end_ms; reloaded(); };
    try {
      check(labelOf(chosen("metrics")) === "The walk" && panel("metrics").querySelector(".mt-walknote").hidden, "the walk is chosen at first, no note");
      outside();
      check(labelOf(chosen("metrics")) === "Whole recording" && !panel("metrics").querySelector(".mt-walknote").hidden, "outside: the whole recording and a note");
      inside();
      await until(() => labelOf(chosen("metrics")) === "The walk", 2000, "back inside: the walk again");
      check(panel("metrics").querySelector(".mt-walknote").hidden, "the note is gone");
      await metricsReady();
      pick("metrics", "Whole recording");                                         // the person's own choice
      outside();
      inside();
      check(labelOf(chosen("metrics")) === "Whole recording" && panel("metrics").querySelector(".mt-walknote").hidden, "a choice of the person is kept, and needs no note");
      pick("metrics", "The walk");
      outside();
      check(labelOf(chosen("metrics")) === "The walk", "the walk, chosen by the person, stays chosen when it moves outside");
      await until(() => metricsCalls(s).at(-1).includes(`t0=${walk.start_ms}`), 4000, "and asks for its own times");
    } finally { inside(); }
  });

  await test("numbers (U13): by size - 100 or more none, 10 or more one decimal, else two; no false precision; no repeated unit; 'px' said once", async () => {
    const cases = [[10169.183, "10169"], [167.419, "167"], [73.236, "73.2"], [315.789, "316"], [1.3149, "1.31"], [9.996, "10"], [99.96, "100"], [0, "0"], [-0, "0"], [5, "5"], [12, "12"],
      [-3.456, "-3.46"], [0.004, "0.004"], [-0.0012, "-0.0012"], [1000.5, "1001"], [0.5, "0.5"], [NaN, "no data"], [null, "no data"], [Infinity, "no data"]];
    for (const [x, want] of cases) check(formatNumber(x) === want, `formatNumber(${x}) is "${formatNumber(x)}", expected "${want}"`);
    check(formatNumber(7, 0) === "7" && formatNumber(98.456, 1) === "98.5" && formatNumber(0.04, 0) === "0", "counts and percentages keep their own decimals");
    check(withUnit(73.236, "m") === "73.2 m" && withUnit(null, "m") === "no data", "a number with its unit");
    // the same on the screen and in the copied text
    const app = await openApp();
    await metricsReady();
    const eye = Object.fromEntries(rowsOf(panel("metrics").querySelectorAll(".mt-group")[0]));
    check(!/per minute per minute|ms ms|mm mm/.test(panel("metrics").textContent), "a unit is not said twice");
    check(!/\.\d{3,}/.test(Object.values(eye).join(" ")), `false precision in ${JSON.stringify(eye).slice(0, 200)}`);
    check(panel("metrics").querySelector(".mt-units") && panel("metrics").querySelector(".mt-units").textContent === PX_NOTE && panel("metrics").textContent.split(PX_NOTE).length === 2, "'px' is explained once");
    let copied = null;
    Object.defineProperty(navigator, "clipboard", { value: { writeText: async (t) => { copied = t; } }, configurable: true });
    [...panel("metrics").querySelectorAll("button")].find((b) => b.textContent === "Copy as text").click();
    await until(() => copied !== null, 3000, "copied");
    delete navigator.clipboard;
    check(copied.includes(`Fixations per minute: ${eye["Fixations per minute"]}\n`) && !/per minute: [0-9.]+ per minute/.test(copied) && copied.split(PX_NOTE).length === 2, "the copied text says the same");
    return `${app.ctx.session.rid ? "on screen and copied" : ""}`;
  });

  await test("gaze (U7): 'gaze samples' means all of them, as in the Metrics tab; the picture says how many could be PLACED; the shares are of the placed ones", async () => {
    const withTotal = { ...knownDensity(), samples_total: 140 };
    const a = summarize(withTotal);
    check(a.text.startsWith("126 of 140 gaze samples could be placed in the picture (glasses worn, eyes open, inside the picture). "), a.text);
    check(summarize(knownDensity()).text.startsWith("126 gaze samples could be placed in the picture ("), "without samples_total (an older server) the sentence still says what the number is");
    check(summarize({ ...knownDensity(), samples_total: 100 }).text.startsWith("126 gaze samples could be placed"), "a total that cannot be right is not shown");
    check(summarize({ ...knownDensity(0), samples_total: 40, note: "No gaze sample in this stretch could be placed on the picture." }).text === "No gaze sample in this stretch could be placed on the picture.", "an empty map says why, in the server's words");
    const s = known(withTotal);
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    check(panel("gaze").querySelector(".gz-summary").textContent.startsWith("126 of 140 gaze samples could be placed in the picture"), panel("gaze").querySelector(".gz-summary").textContent);
    const radioLabels = [...panel("gaze").querySelectorAll(".gz-mode label")].map((l) => l.textContent.trim());
    check(radioLabels.join("|") === "number of samples|share of the placed samples", `the choices: ${radioLabels.join("|")}`);
    [...panel("gaze").querySelectorAll("input[type=radio]")].find((r) => r.value === "share").click();
    check(panel("gaze").querySelector(".gz-legend-name").textContent === "Share of the placed samples in a cell:", panel("gaze").querySelector(".gz-legend-name").textContent);
    api.prefs.remove("gazemap");
  });

  await test("errors (U12): a page whose GazeWake was closed gets the 'close this tab' sentence and no 'Try again'; another failure keeps the button", async () => {
    const stale = (what) => new api.ApiError(`GazeWake could not find ${what}. ${api.STALE_TEXT}`, 404);
    let mode = "stale";
    const s = spy(async (path, real) => {
      if (/\/metrics/.test(path) && mode === "stale") throw stale("the numbers");
      if (/\/gazemap/.test(path) && mode === "stale") throw stale("the gaze map");
      if (/\/(metrics|gazemap)/.test(path) && mode === "broken") throw new api.ApiError("GazeWake had a problem reading the numbers. Try again.", 500);
      return real();
    });
    const app = await openApp({ wrap: s.wrap });
    const shown = (id, sel) => { const box = panel(id).querySelector(sel); return box && !box.hidden; };
    await until(() => shown("metrics", ".mt-error"), 6000, "the failure text");
    const text = panel("metrics").querySelector(".mt-error-text").textContent;
    check(/could not find the numbers\./.test(text) && /Close this tab and open GazeWake again\.$/.test(text) && !/Try again/.test(text), `text: ${text}`);
    const retry = panel("metrics").querySelector(".mt-error .mt-button");
    check(retry.hidden && getComputedStyle(retry).display === "none", "no 'Try again' button: asking again cannot help");
    app.ctx.analysis.open("gaze");
    await until(() => shown("gaze", ".gz-error"), 6000, "the failure text of the Gaze tab");
    check(/could not find the gaze map\./.test(panel("gaze").querySelector(".gz-error-text").textContent) && panel("gaze").querySelector(".gz-error .gz-button").hidden, "the same in the Gaze tab");
    mode = "broken";
    pick("gaze", "Whole recording");
    await until(() => /had a problem/.test(panel("gaze").querySelector(".gz-error-text").textContent), 6000, "another failure");
    check(!panel("gaze").querySelector(".gz-error .gz-button").hidden, "a failure that may pass keeps 'Try again'");
  });

  await test("picker (U16): with 5000 annotations a key press changes a few attributes - it does not rebuild the list - and takes well under 20 ms", async () => {
    const many = Array.from({ length: 5000 }, (_, i) => ANN(`m${i}`, `mark ${i}`, 1000 + 15 * i, 4000 + 15 * i));
    const app = await openApp();
    await metricsReady();
    const t0 = performance.now();
    bus("annotations:changed", { items: many });                                    // (the tab listens from the moment it is built)
    await until(() => options("metrics").length === 5002, 8000, "5000 annotations listed");
    const openMs = performance.now() - t0;
    await metricsReady();
    const list = panel("metrics").querySelector(".sg-list");
    list.focus();
    const records = { child: 0, attr: 0 };
    const watch = new MutationObserver((rs) => { for (const r of rs) { if (r.type === "childList") records.child += r.addedNodes.length + r.removedNodes.length; else records.attr += 1; } });
    watch.observe(list, { childList: true, subtree: true, attributes: true });
    const times = [];
    for (const key of ["ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowUp", "PageDown", "PageDown", "ArrowDown", "End", "Home"]) {
      const t = performance.now();
      keydown(key, list);
      times.push(performance.now() - t);
    }
    await nextFrame();
    const rest = watch.takeRecords();
    for (const r of rest) { if (r.type === "childList") records.child += r.addedNodes.length + r.removedNodes.length; else records.attr += 1; }
    watch.disconnect();
    const median = [...times].sort((p, q) => p - q)[5], worst = Math.max(...times);
    check(records.child === 0, `a key press rebuilt the list (${records.child} nodes added or removed)`);
    check(records.attr <= 3 * times.length, `${records.attr} attribute changes for ${times.length} key presses (three at most: the entry that is left, the entry that is chosen, aria-activedescendant)`);
    check(median < 20 && worst < 60, `key presses took ${times.map((x) => x.toFixed(1)).join(", ")} ms`);
    check(labelOf(chosen("metrics")) === "The walk", "Home chooses the first entry");
    return `5000 annotations listed in ${openMs.toFixed(0)} ms; key press median ${median.toFixed(1)} ms, worst ${worst.toFixed(1)} ms`;
  });

  await test("signals table (U8): no name is broken in the middle of a word (at this drawer width), and a narrower drawer scrolls the table instead", async () => {
    await openApp();
    await metricsReady();
    const r = window.__signalNames();
    check(r.rows >= 5, `${r.rows} signal names looked at`);
    check(r.broken.length === 0, `words broken across lines: ${r.broken.slice(0, 4).join(" | ")}`);
    check(r.overflowWrap !== "anywhere", `overflow-wrap is ${r.overflowWrap}`);
    return `${r.rows} names, name column ${r.nameWidth} px, drawer ${r.drawerWidth} px, ${r.scrolls ? "the table scrolls sideways" : "the table fits"}`;
  });
}

/** For the real-window checks of tools/selftest_metrics.py too: every word of every signal name on one line? -> {rows, broken, overflowWrap, nameWidth, drawerWidth, scrolls} */
window.__signalNames = () => {
  const cells = [...document.querySelectorAll("#an-panel-metrics .mt-signals th[scope=row]")];
  const broken = [];
  for (const th of cells) {
    const walker = document.createTreeWalker(th, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      for (const m of node.data.matchAll(/\S+/g)) {
        const range = document.createRange();
        range.setStart(node, m.index);
        range.setEnd(node, m.index + m[0].length);
        const tops = new Set(Array.from(range.getClientRects(), (rc) => Math.round(rc.top / 3)));
        if (tops.size > 1) broken.push(`${m[0]} (in ${th.textContent.trim().slice(0, 30)})`);
      }
    }
  }
  const wrap = document.querySelector("#an-panel-metrics .mt-scroll");
  return { rows: cells.length, broken, overflowWrap: cells[0] ? getComputedStyle(cells[0]).overflowWrap : "", nameWidth: cells[0] ? Math.round(cells[0].getBoundingClientRect().width) : 0,
    drawerWidth: Math.round(document.querySelector("#analysis").getBoundingClientRect().width), scrolls: !!wrap && wrap.scrollWidth > wrap.clientWidth + 1 };
};

// ---------------------------------------------------------------- 4. look, colours, the real annotation lane

async function pageTests() {
  await test("tabs: both are in the drawer, load on first show, add one stylesheet, and the tab bar works with the arrow keys", async () => {
    const app = await openApp({ open: false });
    check(!panel("metrics").querySelector(".mt-root") && !panel("gaze").querySelector(".gz-root"), "nothing is built before a tab is shown");
    app.ctx.analysis.open("metrics");
    await metricsReady();
    check(!panel("gaze").querySelector(".gz-root"), "the gaze tab is built on first show");
    document.querySelector("#an-tab-metrics").focus();
    keydown("ArrowRight", document.activeElement);
    await until(() => panel("gaze").querySelector(".gz-root"), 4000, "arrow key opens the next tab");
    check(document.querySelectorAll('link[href$="css/metrics.css"]').length === 1, "one stylesheet link");
    await until(() => getComputedStyle(panel("gaze").querySelector(".gz-stage")).position === "relative", 4000, "the stylesheet is not in effect");
  });

  await test("look: no horizontal scrolling in the drawer, nothing overlaps, the numbers' text is readable on its background", async () => {
    const app = await openApp();
    await metricsReady();
    const body = document.querySelector(".an-body");
    check(body.scrollWidth <= body.clientWidth + 1, `the metrics tab is ${body.scrollWidth} px wide in a body of ${body.clientWidth} px`);
    const drawer = document.querySelector("#analysis").getBoundingClientRect(), main = document.querySelector(".main").getBoundingClientRect();
    check(drawer.left >= main.right - 1 && drawer.right <= window.innerWidth + 1, "the drawer sits beside the main area");
    const tableBox = panel("metrics").querySelector(".mt-signals").getBoundingClientRect(), panelBox = panel("metrics").getBoundingClientRect();
    check(tableBox.right <= panelBox.right + 1, "the signals table stays inside the tab");
    const samples = [".sg-detail", ".mt-how", ".mt-nodata", ".mt-small", ".mt-window", ".mt-signalname", ".mt-value", ".sg-title", ".mt-group-title", ".mt-notes li"];
    const lows = [];
    for (const sel of samples) {
      const node = panel("metrics").querySelector(sel);
      if (!node) continue;
      const r = ratio(rgbOf(getComputedStyle(node).color), backgroundOf(node));
      if (r < 4.5) lows.push(`${sel} ${r.toFixed(2)}`);
    }
    const selected = chosen("metrics");
    const r = ratio(rgbOf(getComputedStyle(selected).color), rgbOf(getComputedStyle(selected).backgroundColor));
    if (r < 4.5) lows.push(`chosen option ${r.toFixed(2)}`);
    check(lows.length === 0, `low contrast: ${lows.join(", ")}`);
    const small = [...panel("metrics").querySelectorAll("*")].filter((n) => n.children.length === 0 && n.textContent.trim() && parseFloat(getComputedStyle(n).fontSize) < 11.5);
    check(small.length === 0, `text smaller than 11.5 px: ${small.slice(0, 3).map((n) => n.className).join(", ")}`);
    return `scheme ${matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"}, drawer ${Math.round(drawer.width)} px`;
  });

  await test("look: the heat map colours follow the colour scheme (light and dark values from the stylesheet)", async () => {
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const s = known();
    await openApp({ tab: "gaze", wrap: s.wrap });
    await gazeReady();
    const top = css("--gz-r3"), low = css("--gz-r0");
    check(dark ? top === "#cde2fb" && low === "#184f95" : top === "#0d366b" && low === "#86b6ef", `scheme ${dark ? "dark" : "light"}: ramp from ${low} to ${top}`);
    const luminances = ["--gz-r0", "--gz-r1", "--gz-r2", "--gz-r3"].map((n) => luminance(hex(css(n))));
    check(luminances.every((v, i) => i === 0 || (dark ? v > luminances[i - 1] : v < luminances[i - 1])), "the ramp is monotone: lighter to darker on light screens, darker to lighter on dark ones");
    const field = hex(css("--gz-field"));
    for (const n of ["--gz-r0", "--gz-r3"]) check(ratio(hex(css(n)), field) >= 1.4, `${n} is distinguishable from the field (${ratio(hex(css(n)), field).toFixed(2)})`);
    const canvas = panel("gaze").querySelector(".gz-canvas");
    check(same(cell(canvas, 5, 2), hex(top)) && same(cell(canvas, 3, 3), field), "the canvas uses these values");
    return dark ? "dark" : "light";
  });

  await test("annotations: a mark made with the A key in the real annotation lane shows up in the picker (and in the numbers)", async () => {
    const s = spy();
    const app = await openApp({ real: ["lanes"], wrap: s.wrap });
    await metricsReady();
    await until(() => document.querySelector(".gw-lane, .gw-lanes"), 8000, "the real lanes");
    app.ctx.clock.seek(30000);
    const before = options("metrics").length;
    keydown("a");
    await until(() => options("metrics").length === before + 1, 6000, "the new mark in the list");
    const added = options("metrics").find((o) => !MOCK_ANNOTATIONS.some((a) => a.label === labelOf(o)) && o.dataset.kind === "annotation");
    check(added && labelOf(added) === "(no label)" && /5 seconds from here|-/.test(added.querySelector(".sg-detail").textContent), "the unlabelled mark is listed as such");
    added.click();
    await until(() => metricsCalls(s).at(-1).includes("t0=30000"), 4000, "asked for the new mark");
    await metricsReady();
    check(labelOf(chosen("metrics")) === "(no label)", "chosen");
  });

  await test("main: no content-security-policy violations and no uncaught errors during the checks", async () => {
    await nextFrame();
    check(incidents.length === 0, `${incidents.length} incidents: ${[...new Set(incidents)].slice(0, 4).join(" | ")}`);
  });
}

// ---------------------------------------------------------------- scenes (screenshots, real key presses)

async function runScene(name) {
  logBox.hidden = true;
  const real = ["tracks", "lanes", "map"];
  if (name === "gaze-known") {
    const s = spy(async (path, realCall) => (/\/gazemap/.test(path) ? knownDensity() : realCall()));
    await openApp({ tab: "gaze", wrap: s.wrap, real: [] });
    await gazeReady();
    window.__peak = () => cell(panel("gaze").querySelector(".gz-canvas"), 5, 2);
  } else if (name === "gaze" || name === "gaze-empty" || name === "gaze-end") {
    await openApp({ tab: "gaze", real });
    if (name === "gaze-empty") {
      await until(() => panel("gaze").querySelector(".sg-option"), 8000, "the picker");
      bus("annotations:changed", { items: [...MOCK_ANNOTATIONS, ANN("far", "after the end", 500000, 520000)] });
      pick("gaze", "after the end");
    }
    await gazeReady();
    if (name === "gaze-empty") await until(() => /outside the recording/.test(panel("gaze").querySelector(".gz-summary").textContent), 8000, "the empty map");
    if (name === "gaze-end") document.querySelector(".an-body").scrollTop = 1e6;
  } else {
    await openApp({ tab: "metrics", real });
    await metricsReady();
    if (name === "metrics-annotation") {
      pick("metrics", "crosses a square");
      await until(() => /^crosses a square/.test(panel("metrics").querySelector(".mt-window").textContent), 8000, "the annotation's numbers");
      await metricsReady();
    }
    if (name === "metrics-end") document.querySelector(".an-body").scrollTop = 1e6;
    if (name === "metrics-signals") {
      const t = panel("metrics").querySelector(".mt-signals");
      document.querySelector(".an-body").scrollTop = t.offsetTop - 60;
    }
  }
  await nextFrame();                                                 // the last redraws have happened
  window.__sceneReady = true;
}

// ---------------------------------------------------------------- run

async function main() {
  const started = performance.now();
  let fatal = null;
  try {
    await buildSkeleton();
    if (scene) {
      await runScene(scene);
      return;
    }
    await pickerTests();
    await metricsTests();
    await gazeTests();
    await reviewTests();
    await pageTests();
  } catch (e) {
    fatal = e && e.message ? e.message : String(e);
    window.__sceneError = fatal;
    log(`FATAL: ${fatal}`);
  }
  if (scene) return;                                                 // a scene only shows something; it reports nothing
  closeApp();
  const failed = results.filter((r) => !r.ok);
  log(`done: ${results.length - failed.length} passed, ${failed.length} failed`);
  await post({ kind: "result", final: true, ok: !fatal && failed.length === 0 && results.length > 0, fatal, userAgent: navigator.userAgent, window: `${window.innerWidth}x${window.innerHeight}`,
    dpr: window.devicePixelRatio, seconds: Math.round((performance.now() - started) / 1000), tests: results });
}

main().catch(async (e) => { await post({ kind: "result", final: true, ok: false, fatal: String(e && e.message || e), tests: results }).catch(() => {}); });
