// Browser self-test of the comparison page (js/compare.js) against the test server of tools/selftest_compare.py: the REAL server and routes with made-up
// walks (one cannot be opened, one has no database values, one has no GPS route). The expected texts come from the server (api "selftest-expect") where they
// were written by hand from the made-up numbers; the page's own formatting functions are only used to check themselves against hand-computed values.
// The driver (tools/selftest_compare.py) waits for the result that this page posts to api/selftest, then does the checks that need real keys, real mouse
// clicks, dark mode and screenshots through the DevTools protocol.
import {
  CATEGORICAL, LIMITS_TEXT, MAX_WALKS, NOTE_HOT_MISSING, NOTE_HOT_NONE, airTemperatureId, collectNotes, countedWindow, fmtDistance, fmtDuration, fmtLocalStart, fmtMinutes, fmtNumber,
  fmtRate, fmtSpeed, fmtValue, gapThresholdMs, hotNotes, hottestMinute, mount, plotSummary, sortRows, tickStepMin, viewerHref, walkColour, warmupStarts,
} from "../js/compare.js";
import * as api from "../js/api.js";
import { BINS, PALETTE, binColour, binOf, scaleFraction } from "../js/map.js";

const incidents = [];
document.addEventListener("securitypolicyviolation", (e) => incidents.push(`blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}`));
window.addEventListener("error", (e) => incidents.push(`${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => incidents.push(`unhandled promise failure: ${e.reason && e.reason.message || e.reason}`));

const logBox = document.getElementById("log");
Object.assign(logBox.style, { position: "fixed", right: "8px", bottom: "8px", zIndex: "1000", width: "38vw", maxHeight: "28vh", margin: "0", padding: "6px 8px", overflow: "auto",
  background: "rgba(0,0,0,0.88)", color: "#8f8", font: "11px/1.3 Consolas, monospace", whiteSpace: "pre-wrap" });
const only = (new URLSearchParams(location.search).get("only") || "").toLowerCase();
const results = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { logBox.textContent += `\n${s}`; logBox.scrollTop = logBox.scrollHeight; };
const post = (payload) => fetch(`${api.base}api/selftest`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
const getJson = async (path) => (await fetch(api.base + path)).json();

function check(condition, message) { if (!condition) throw new Error(message); }
/** JSON with the keys of every object in alphabetical order, so that two objects with the same content compare equal whatever order they were built in. */
function canon(x) {
  if (Array.isArray(x)) return x.map(canon);
  if (x && typeof x === "object") return Object.fromEntries(Object.keys(x).sort().map((k) => [k, canon(x[k])]));
  return x;
}
function same(actual, wanted, what) { check(JSON.stringify(canon(actual)) === JSON.stringify(canon(wanted)), `${what}: wanted ${JSON.stringify(wanted)} but got ${JSON.stringify(actual)}`); }
async function until(condition, ms, message) {
  const t0 = performance.now();
  while (!condition()) {
    if (performance.now() - t0 > ms) throw new Error(`timed out: ${message}`);
    await sleep(15);
  }
}
async function test(name, fn) {
  if (only && !name.toLowerCase().includes(only)) return;
  const t0 = performance.now();
  let ok = true, detail = "";
  try { detail = (await fn()) || ""; } catch (e) { ok = false; detail = e && e.message ? e.message : String(e); }
  results.push({ name, ok, detail, ms: Math.round(performance.now() - t0) });
  log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  - ${detail}` : ""}`);
  post({ kind: "progress", text: `${ok ? "PASS" : "FAIL"} ${name}` }).catch(() => {});
}

const host = document.getElementById("host");
let page = null;
async function fresh(options = {}) {
  if (page) page.destroy();
  host.replaceChildren();
  page = mount(host, options);
  await page.ready;
  return page;
}
const st = () => page.state();
const q = (selector) => host.querySelector(selector);
const qa = (selector) => [...host.querySelectorAll(selector)];

/** Runs fn() while window.fetch answers with handler(url, init) where that returns something (a Response, or throws); other requests go to the server. */
async function withFetch(handler, fn) {
  const real = window.fetch;
  window.fetch = async (input, init) => {
    const out = await handler(String(typeof input === "string" ? input : input.url), init);
    return out === undefined ? real(input, init) : out;
  };
  try { return await fn(); } finally { window.fetch = real; }
}
const asJson = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });
/** The page, mounted while the library is `entries` and the answer for a recording is byRid[rid] (a recording that is not there goes to the server). */
function scenario(entries, byRid = {}, tally = { n: 0 }) {
  return withFetch((u) => {
    if (u.endsWith("api/library")) return asJson(entries);
    const m = /api\/rec\/([0-9a-f]{16})\/compare$/.exec(u);
    if (m) tally.n++;
    if (m && byRid[m[1]] !== undefined) return byRid[m[1]] instanceof Response ? byRid[m[1]] : asJson(byRid[m[1]]);
    return undefined;
  }, () => fresh({}));
}
const fakeRid = (n) => n.toString(16).padStart(16, "0");
const DEG = "°C";

/** A small CSV reader (RFC 4180: quotes, doubled quotes, CRLF), independent of the page. */
function parseCsv(text) {
  const rows = [];
  let row = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") { row.push(cell); cell = ""; } else if (c === "\r" && text[i + 1] === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; i++; } else cell += c;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

/** The value of a step track at time t, found by a plain loop (not the page's code). */
function stepValue(track, t) {
  for (let i = 0; i < track.t_ms.length; i++) if (track.t_ms[i] <= t && t < track.t_ms[i] + track.dt_ms) return track.v[i];
  return null;
}

(async function main() {
  const t0 = performance.now();
  if (new URLSearchParams(location.search).get("manual")) {          // the driver clicks, hovers and presses keys itself (tools/selftest_compare.py)
    window.__api = api;
    window.__helpers = { binColour, PALETTE };
    window.__page = mount(host, {});
    return;
  }
  try {
    localStorage.removeItem("gazewake.tiles");
  } catch (e) { /* storage blocked: the page then keeps its default, which is what is tested first */ }
  const expect = await getJson("selftest-expect");
  const library = await getJson("api/library");
  const rid = Object.fromEntries(library.map((e) => [e.label, e.rid]));
  const A = "P01 - synthetic walk A", B = "P02 - synthetic walk B", D = "P04 - synthetic walk D", E = "P05 - synthetic walk E";
  const okLabels = expect.labels.filter((l) => l !== expect.broken.label);
  const apiData = {};
  for (const l of okLabels) apiData[l] = await getJson(`api/rec/${rid[l]}/compare`);

  // ------------------------------------------------------------------ the page's own small functions, against hand-computed values
  await test("helpers: number and time texts", async () => {
    same([fmtNumber(0), fmtNumber(25), fmtNumber(12.34), fmtNumber(1.234), fmtNumber(1234.56), fmtNumber(-0.001), fmtNumber(9.999), fmtNumber(-3.5)],
      ["0", "25", "12.3", "1.23", "1235", "0", "10", "-3.5"], "fmtNumber");
    same([fmtNumber(NaN), fmtNumber(null), fmtNumber(undefined), fmtNumber(Infinity), fmtNumber("3")], Array(5).fill("no data"), "fmtNumber without a number");
    same([fmtValue(31.2, "degC"), fmtValue(80, "bpm"), fmtValue(3, ""), fmtValue(NaN, "degC")], ["31.2 °C", "80 bpm", "3", "no data"], "fmtValue");
    same([fmtDistance(999.4), fmtDistance(1000), fmtDistance(1240), fmtDistance(0), fmtDistance(null)], ["999 m", "1 km", "1.24 km", "0 m", "no data"], "fmtDistance");
    same([fmtDuration(0), fmtDuration(59400), fmtDuration(60000), fmtDuration(367000), fmtDuration(3600000), fmtDuration(5430000), fmtDuration(-1), fmtDuration(NaN)],
      ["0 s", "59 s", "1 min 00 s", "6 min 07 s", "1 h 00 min", "1 h 30 min", "no data", "no data"], "fmtDuration");
    same([fmtMinutes(210000), fmtMinutes(0), fmtMinutes(-60000), fmtMinutes(100000), fmtMinutes(null)], ["3.5 min", "0 min", "-1 min", "1.7 min", "no data"], "fmtMinutes");
    same([fmtSpeed(1.45), fmtSpeed(null), fmtRate(28.4), fmtRate(undefined)], ["1.45 m/s", "no data", "28.4 per min", "no data"], "speed and rate");
    same([fmtLocalStart("2026-08-06T09:07:40+02:00"), fmtLocalStart("2026-12-31T23:59:59+01:00"), fmtLocalStart(null), fmtLocalStart("nonsense")],
      ["6 Aug 2026, 09:07", "31 Dec 2026, 23:59", "", ""], "fmtLocalStart");
  });
  await test("helpers: colours, thresholds, ticks and sorting", async () => {
    same([walkColour("light", 0), walkColour("light", 7), walkColour("dark", 1), walkColour("light", 8), walkColour("dark", 39)],
      ["#2a78d6", "#e34948", "#d95926", PALETTE.light.novalue, PALETTE.dark.novalue], "walkColour");
    check(CATEGORICAL.light.length === 8 && CATEGORICAL.dark.length === 8, "eight categorical slots in both modes");
    same([gapThresholdMs([0, 1000, 2000, 3000]), gapThresholdMs([0, 2000, 4000, 6000]), gapThresholdMs([0]), gapThresholdMs([])], [5000, 10000, 5000, 5000], "gapThresholdMs");
    same([tickStepMin(1), tickStepMin(10), tickStepMin(7), tickStepMin(1000), tickStepMin(5000)], [1, 2, 2, 240, 480], "tickStepMin");
    const rows = [{ id: "a", v: 3 }, { id: "b", v: null }, { id: "c", v: 1 }, { id: "d", v: NaN }, { id: "e", v: 2 }, { id: "f", v: 2 }];
    same(sortRows(rows, (r) => r.v, 1).map((r) => r.id), ["c", "e", "f", "a", "b", "d"], "ascending, missing last, ties keep their order");
    same(sortRows(rows, (r) => r.v, -1).map((r) => r.id), ["a", "e", "f", "c", "b", "d"], "descending, missing still last");
    same(sortRows([{ id: 1, v: "P10" }, { id: 2, v: "P2" }, { id: 3, v: "p1" }], (r) => r.v, 1).map((r) => r.id), [3, 2, 1], "text sorts by number inside, ignoring case");
    const metas = [{ id: "emp_skin_temp_c", label: "Wrist skin temperature", group: "Wristband (Empatica)" }, { id: "atmo_warmup", label: "Warmup", group: "Air sensor (Atmotube)" },
      { id: "atmo_temp_c", label: "Air temperature", group: "Air sensor (Atmotube)" }];
    same([airTemperatureId(metas), airTemperatureId(metas.slice(0, 2)), airTemperatureId([{ id: "ref_tl_c", label: "Station air temperature", group: "Weather station" }]), airTemperatureId([])],
      ["atmo_temp_c", null, "ref_tl_c", null], "airTemperatureId");
    const warm = new Map([["w", { meta: { id: "atmo_warmup", label: "Warmup" }, t: Float64Array.of(0, 60000, 120000), v: Float64Array.of(1, 0, NaN) }]]);
    same([...warmupStarts(warm)], [0], "warm-up steps are those above 0");
    const trk = { meta: { dt_ms: 60000 }, t: Float64Array.of(-60000, 0, 60000, 120000), v: Float64Array.of(50, 30, 40, 35) };
    same(hottestMinute(trk, 180000, null), { value: 40, start_ms: 60000, end_ms: 120000 }, "hottest minute (the step before the walk ends at 0 and does not count)");
    same(hottestMinute(trk, 180000, new Set([60000])), { value: 35, start_ms: 120000, end_ms: 180000 }, "hottest minute without the warm-up step");
    same(hottestMinute(null, 180000, null), null, "no track, no hottest minute");
    same(hottestMinute(trk, { start: 0, end: 90000 }, null), { value: 40, start_ms: 60000, end_ms: 90000 }, "the counted walk is a window: the step that goes on past its end is cut at the end");
    same(hottestMinute(trk, { start: 90000, end: 180000 }, null), { value: 40, start_ms: 90000, end_ms: 120000 }, "and cut at its start");
    same(hottestMinute(trk, { start: 0, end: 50000 }, null), { value: 30, start_ms: 0, end_ms: 50000 }, "a step that lies wholly after the window does not count");
    same([countedWindow({ walk: { start_ms: 100000, end_ms: 400000 }, duration_ms: 300000 }), countedWindow({ walk: { start_ms: -30000, end_ms: 270000 }, duration_ms: 600000 }),
      countedWindow({ walk: { start_ms: 60000, end_ms: 360000 }, duration_ms: 600000 }), countedWindow({ walk: null, duration_ms: 600000 }), countedWindow({ walk: { start_ms: 5, end_ms: 5 }, duration_ms: 90 }),
      countedWindow({ walk: { start_ms: 10, end_ms: 50 } })],
    [{ start: 0, end: 200000 }, { start: 30000, end: 300000 }, { start: 0, end: 300000 }, { start: 0, end: 600000 }, { start: 0, end: 90 }, { start: 0, end: 40 }],
    "countedWindow: the walk cut to the recording, in ms since the walk's own start; no walk means the whole recording");
    const R1 = fakeRid(0x5a3c), R2 = fakeRid(0x9d01);                    // made-up ids, built here
    same([viewerHref(`?rid=${R1}`), viewerHref(`?x=1&rid=${R1}&y`), viewerHref(""), viewerHref(`?rid=${R1.toUpperCase()}`), viewerHref("?rid=zzzz"),
      viewerHref(`?rid=${R1}0`), viewerHref("?rid="), viewerHref("?rid=%3Cscript%3E"), viewerHref(null)],
    [`./?rid=${R1}`, `./?rid=${R1}`, "./", "./", "./", "./", "./", "./", "./"], "viewerHref: only an id of the right shape is passed on");
    same([viewerHref(`?rid=${R1}`, [{ rid: R1 }]), viewerHref(`?rid=${R1}`, [{ rid: R2 }]), viewerHref(`?rid=${R1}`, [])],
      [`./?rid=${R1}`, "./", "./"], "viewerHref: an id that is not in the library is dropped");
    const hotTracks = { has: (id) => id === "atmo_temp_c" };
    same([hotNotes({ tracks: hotTracks }, "atmo_temp_c"), hotNotes({ tracks: hotTracks }, "ref_tl_c"), hotNotes({ tracks: hotTracks }, null)], [[], [NOTE_HOT_MISSING], [NOTE_HOT_NONE]], "hotNotes");
    same(plotSummary(null, null, null, { with: 0, total: 0 }), "There is no signal to show.", "no signal");
    same(plotSummary({ label: "Air temperature", unit: "degC", dt_ms: 60000 }, null, null, { with: 0, total: 3 }), "No air temperature values during this walk.", "no values");
    same(plotSummary({ label: "Air temperature", unit: "degC", dt_ms: 60000 }, { mean: 30, max: 32 }, { value: 31, start_ms: 60000 }, { with: 2, total: 3 }),
      "Air temperature: mean 30 °C, highest 32 °C, hottest minute without warm-up 31 °C at 1 min. 2 of 3 minutes have a value.", "summary");
    check(MAX_WALKS === 40, "at most 40 walks");
    same(collectNotes([{ label: "A", notes: ["x", "y"], metrics: { notes: ["y", "z"] } }, { label: "B", notes: ["x"], metrics: null }]),
      [{ text: "x", who: ["A", "B"], all: true }, { text: "y", who: ["A"], all: false }, { text: "z", who: ["A"], all: false }], "collectNotes: each sentence once, with its walks");
    same(collectNotes([{ label: "A", notes: ["x"] }]), [{ text: "x", who: ["A"], all: false }], "collectNotes: one walk is never 'all walks'");
    same(collectNotes([{ label: "A", notes: [" ", 5, null, "x", "x"], metrics: { notes: "no list" } }]), [{ text: "x", who: ["A"], all: false }], "collectNotes: junk and repeats are dropped");
  });

  // ------------------------------------------------------------------ loading
  const seen = [];
  await test("loading: one walk after the other, with a progress line", async () => {
    host.replaceChildren();
    const before = await getJson("selftest-counts");
    const watch = new MutationObserver(() => { const s = q(".cmp-status"); if (s && seen[seen.length - 1] !== s.textContent) seen.push(s.textContent); });
    watch.observe(host, { childList: true, subtree: true, characterData: true });
    page = mount(host, {});
    await page.ready;
    watch.disconnect();
    const n = expect.labels.length;
    const want = ["Looking for walks ...", ...expect.labels.map((_, i) => `Reading ${i + 1} of ${n} walks ...`), `${n - 1} of ${n} walks are shown. 1 could not be read (see the list above).`];
    same(seen, want, "the status line, as the person sees it");
    same(st().progressLog, want, "the page's own log of it");
    check(!st().progressVisible, "the progress bar goes away when everything is read");
    const counts = await getJson("selftest-counts");
    check(counts.metrics_calls - before.metrics_calls === okLabels.length, `the server worked out ${counts.metrics_calls - before.metrics_calls} walks, wanted ${okLabels.length}`);
    check(counts.max_at_once === 1, `${counts.max_at_once} walks were worked out at the same time: they must be asked for one after the other`);
    return `${n} walks, ${okLabels.length} worked out, never two at once`;
  });
  await test("loading: the walk that cannot be opened is listed with its reason, the others still show", async () => {
    const s = st();
    same(s.failed, [{ label: expect.broken.label, reason: expect.broken.reason }], "failed walks");
    check(s.failedShown && s.failedText.includes(expect.broken.label) && s.failedText.includes(expect.broken.reason), `the list says: ${s.failedText}`);
    check(s.walks.length === okLabels.length, `${s.walks.length} walks shown`);
    check(!s.alert, `an alert is showing: ${s.alert}`);
    check(!s.table.some((r) => r.label === expect.broken.label), "the walk that failed is not in the table");
    check(!/[A-Za-z]:[\\/]|\\\\|\.zip\b|secret/i.test(s.failedText), "no path in the reason");
    same(s.problems, [], "problems inside the page");
  });
  await test("table: one row per walk in the order of the library", async () => {
    same(st().table.map((r) => r.label), okLabels, "rows");
    same(st().order, okLabels.map((l) => rid[l]), "row ids");
  });
  await test("table: the numbers are those of the server", async () => {
    const byLabel = Object.fromEntries(st().table.map((r) => [r.label, r]));
    for (const l of okLabels) {
      const want = expect.cells[l], got = byLabel[l];
      same({ ...got.cells, started: got.started }, want, `row of ${l}`);
    }
    for (const l of okLabels) {                              // and the numbers of the answer that the server gave for that walk (kilometres or metres)
      const m = apiData[l].metrics, got = byLabel[l].cells;
      if (m.route.distance_m === null) { check(got.distance === "no data", `${l}: distance should be 'no data'`); continue; }
      const shown = /km$/.test(got.distance) ? parseFloat(got.distance) * 1000 : parseFloat(got.distance);
      check(Math.abs(shown - m.route.distance_m) <= (/km$/.test(got.distance) ? 5 : 0.5), `${l}: ${got.distance} against ${m.route.distance_m} m`);
      const w = apiData[l].walk;
      check(got.duration.startsWith(String(Math.floor((w.end_ms - w.start_ms) / 60000))), `${l}: duration ${got.duration}`);
    }
  });
  await test("table: the hottest minute leaves out the minutes of the sensor's warm-up", async () => {
    const a = apiData[A];
    const warm = a.tracks.find((t) => t.id === "atmo_warmup"), temp = a.tracks.find((t) => t.id === "atmo_temp_c");
    const len = a.walk.end_ms - a.walk.start_ms;
    let rawMax = -Infinity, rawAt = -1;
    temp.t_ms.forEach((t, i) => { if (t + temp.dt_ms > 0 && t < len && temp.v[i] > rawMax) { rawMax = temp.v[i]; rawAt = t; } });
    check(rawMax === 38 && warm.v[warm.t_ms.indexOf(rawAt)] === 1, `the hottest minute of walk A in the raw data (${rawMax}) must be a warm-up minute for this check to mean anything`);
    const row = st().table.find((r) => r.label === A);
    check(row.cells.hot === "35 °C at 3 min", `walk A shows ${row.cells.hot}`);
    check(st().table.find((r) => r.label === B).cells.hot === "30 °C at 3.5 min", "walk B has no warm-up flag: its hottest minute is its highest step");
  });

  // ------------------------------------------------------------------ colour
  await test("colour by: the air temperature that is not the warm-up flag is chosen at first; every signal is offered, grouped", async () => {
    const s = st();
    same([s.choice, s.signal, s.defaultSignal], ["atmo_temp_c", "atmo_temp_c", "atmo_temp_c"], "choice");
    same(s.options[0], { value: "", text: "One colour per walk", group: "" }, "first option");
    const groups = [...new Set(s.options.slice(1).map((o) => o.group))];
    check(groups.length === 2 && groups.includes("Wristband (Empatica)") && groups.includes("Air sensor (Atmotube)"), `groups: ${groups}`);
    const ids = s.options.slice(1).map((o) => o.value);
    check(["atmo_temp_c", "atmo_warmup", "emp_hr_bpm"].every((i) => ids.includes(i)), `signals offered: ${ids}`);
    check(s.options.find((o) => o.value === "atmo_temp_c").text === "Air temperature (°C)", "the unit shows as a degree sign");
    check(s.shownSignal === "atmo_temp_c", "the table and plots show the same signal");
  });
  const routeWalks = okLabels.filter((l) => apiData[l].route);
  const valueAt = (l, i) => stepValue(apiData[l].tracks.find((t) => t.id === "atmo_temp_c") || { t_ms: [], v: [], dt_ms: 1 }, apiData[l].route.t_ms[i]);
  await test("colour: the legend's minimum and maximum are the smallest and largest value along the routes", async () => {
    let min = Infinity, max = -Infinity;
    for (const l of routeWalks) apiData[l].route.t_ms.forEach((_, i) => { const v = valueAt(l, i); if (v !== null) { min = Math.min(min, v); max = Math.max(max, v); } });
    const c = st().colour;
    same([c.min, c.max, c.any], [min, max, true], "colour scale");
    const numbers = [...st().legend.matchAll(/(-?\d+(?:\.\d+)?)\s*°C/g)].map((m) => parseFloat(m[1]));
    check(numbers.length >= 2 && Math.abs(numbers[0] - min) < 0.06 && Math.abs(numbers[1] - max) < 0.06, `the legend says ${st().legend.replace(/\s+/g, " ")} for ${min} .. ${max}`);
    check(/Air temperature/.test(st().legend) && /start/.test(st().legend) && /end/.test(st().legend), "the legend names the signal and the start and end marks");
    return `${min} .. ${max} degrees`;
  });
  await test("colour: every stretch of every route has the colour of its value on the one shared scale", async () => {
    const c = st().colour;
    const binOfValue = (v) => (v === null ? -1 : Math.min(BINS - 1, Math.floor(scaleFraction(v, c.min, c.max) * BINS)));
    for (const l of routeWalks) {
      const r = apiData[l].route, gap = Math.max(5000, 5 * (r.t_ms[1] - r.t_ms[0]));
      const wantBins = new Set();
      for (let i = 0; i + 1 < r.t_ms.length; i++) if (r.t_ms[i + 1] - r.t_ms[i] < gap) wantBins.add(binOfValue(valueAt(l, i)));
      const runs = st().map.runs.filter((x) => x.rid === rid[l] && !x.dashed);
      same([...new Set(runs.map((x) => x.bin))].sort((a, b) => a - b), [...wantBins].sort((a, b) => a - b), `colour steps of ${l}`);
      for (const run of runs) check(run.color === binColour("light", run.bin), `${l}: step ${run.bin} has colour ${run.color}`);
    }
    const all = st().map.runs.map((x) => x.bin);
    check(all.includes(0) && all.includes(BINS - 1), "the coldest and the hottest point of all walks have the first and the last colour");
    const aRuns = st().map.runs.filter((x) => x.rid === rid[A]);
    check(aRuns.some((x) => x.dashed && x.points === 2), "the hole in walk A's GPS record is drawn as one dashed piece");
    const d = st().map.runs.filter((x) => x.rid === rid[D]);
    check(d.length === 1 && d[0].bin === -1 && d[0].color === PALETTE.light.novalue, "a walk without values for the signal is grey all along");
    check(!st().walks.find((w) => w.rid === rid[E]).hasRoute && !st().map.runs.some((x) => x.rid === rid[E]), "a walk without a GPS route is not on the map");
  });
  await test("colour: one colour per walk gives each walk its own fixed slot and the ninth walk on is grey", async () => {
    page.setColour("");
    const s = st();
    same([s.choice, s.signal, s.colour], ["", null, null], "no signal");
    for (const w of s.walks.filter((x) => x.hasRoute)) {
      const want = walkColour("light", w.index);
      const runs = s.map.runs.filter((x) => x.rid === w.rid);
      const solid = runs.filter((x) => !x.dashed);
      check(solid.length && solid.every((x) => x.color === want), `${w.label} (slot ${w.index}) should be ${want}`);
    }
    const grey = s.walks.filter((w) => w.index >= 8);
    check(grey.length === 3 && grey.every((w) => s.map.runs.filter((x) => x.rid === w.rid && !x.dashed).every((x) => x.color === PALETTE.light.novalue)), "walks 9, 10 and 11 are grey");
    check(/3 more walks are grey/.test(s.legend) && s.legend.includes(A) && s.legend.includes("start"), `legend: ${s.legend.replace(/\s+/g, " ")}`);
    check(s.shownSignal === "atmo_temp_c", "the table and the plots still show the air temperature");
    page.setColour("atmo_temp_c");
    check(st().signal === "atmo_temp_c", "back to the air temperature");
  });
  await test("signal: another signal changes the colours, the legend, the table columns and the plots", async () => {
    page.setColour("emp_hr_bpm");
    const s = st();
    check(s.colour.id === "emp_hr_bpm" && /Heart rate \(bpm\)/.test(s.legend), `legend: ${s.legend.replace(/\s+/g, " ")}`);
    same(s.headers.filter((h) => h.key === "mean" || h.key === "max").map((h) => h.text), ["Heart rate: mean", "Heart rate: highest"], "column titles");
    for (const l of okLabels) same({ mean: s.table.find((r) => r.label === l).cells.mean, max: s.table.find((r) => r.label === l).cells.max }, expect.hr[l], `heart rate of ${l}`);
    check(/none for this signal/.test(s.legend) && /Grey: no value/.test(s.legend), "the legend says that some walks have no heart rate");
    check(s.map.runs.filter((x) => x.rid === rid[D]).every((x) => x.color === PALETTE.light.novalue), "a walk without heart rate is grey");
    check(s.cards.find((c) => c.rid === rid[D]).empty && !s.cards.find((c) => c.rid === rid[A]).empty, "plots follow the signal");
    page.setColour("atmo_temp_c");
  });

  // ------------------------------------------------------------------ selection
  await test("selection: a table row highlights the walk, the others fade, and the viewer link has the right id", async () => {
    q(`tr[data-rid="${rid[B]}"] .cmp-pick`).click();
    let s = st();
    check(s.selected === rid[B] && s.selectedVisible && s.selectedName === B, "walk B is selected");
    same(s.selectedLink, `${api.base}?rid=${rid[B]}`, "the link of the selection");
    check(q(".cmp-selected a").textContent === "Open this walk in the viewer", "the link says what it does");
    same(s.table.filter((r) => r.selected).map((r) => r.label), [B], "selected rows");
    same(s.table.filter((r) => r.pressed === "true").map((r) => r.label), [B], "pressed buttons");
    for (const r of s.table) same(r.href, `${api.base}?rid=${r.rid}`, `the link in the row of ${r.label}`);
    for (const x of s.map.runs) {
      if (x.dashed) continue;
      if (x.rid === rid[B]) check(x.opacity === 1 && x.weight === 6, "the selected walk is drawn bold");
      else check(x.opacity < 0.5 && x.weight < 4, "the others fade");
    }
    check(s.cards.filter((c) => c.faded).length === s.cards.length - 1 && !s.cards.find((c) => c.rid === rid[B]).faded, "plots of the other walks fade");
    q(`tr[data-rid="${rid[B]}"] .cmp-pick`).click();
    check(st().selected === null && !st().selectedVisible, "pressing the same row again clears the selection");
    q(`tr[data-rid="${rid[A]}"] .cmp-pick`).click();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    check(st().selected === null, "Escape clears the selection");
    q(`tr[data-rid="${rid[D]}"] .cmp-pick`).click();
    q(".cmp-selected button").click();
    check(st().selected === null && st().map.runs.every((x) => x.dashed || x.opacity === 1), "'Clear the selection' clears it and the routes return to full strength");
  });

  // ------------------------------------------------------------------ sorting
  await test("table: a column name sorts the rows, again reverses them, walks without a number stay last", async () => {
    const order = () => st().table.map((r) => r.label);
    q('.cmp-sort[data-key="distance"]').click();
    same(order(), [...expect.order_distance, ...expect.no_distance], "distance, ascending");
    same(st().headers.find((h) => h.key === "distance").sort, "ascending", "aria-sort");
    check(st().headers.filter((h) => h.sort !== "none").length === 1, "only one column is marked as sorted");
    q('.cmp-sort[data-key="distance"]').click();
    same(order(), [...expect.order_distance].reverse().concat(expect.no_distance), "distance, descending (no data still last)");
    same(st().headers.find((h) => h.key === "distance").sort, "descending", "aria-sort");
    q('.cmp-sort[data-key="max"]').click();
    q('.cmp-sort[data-key="max"]').click();
    same(order(), expect.order_max_desc, "highest air temperature, descending");
    q('.cmp-sort[data-key="label"]').click();
    same(order(), okLabels, "walk name, ascending");
    same(st().sort, { key: "label", dir: 1 }, "sort state");
    q('.cmp-sort[data-key="label"]').click();
    same(order(), [...okLabels].reverse(), "walk name, descending");
    page.setColour("emp_hr_bpm");                         // the signal columns follow the signal: the order of the rows stays what the person asked for
    same(order(), [...okLabels].reverse(), "the sort survives a change of signal");
    page.setColour("atmo_temp_c");
    q('.cmp-sort[data-key="label"]').click();
  });

  // ------------------------------------------------------------------ plots
  await test("plots: one per walk, the same scales for all, a text under each", async () => {
    const s = st();
    same(s.cards.length, okLabels.length, "number of plots");
    const first = s.cards.find((c) => c.spec);
    for (const c of s.cards) {
      same([c.spec.x0, c.spec.x1, c.spec.y0, c.spec.y1], [first.spec.x0, first.spec.x1, first.spec.y0, first.spec.y1], "x and y scale of every plot");
      same([c.box.left, c.box.width, c.box.height], [first.box.left, first.box.width, first.box.height], "plot area");
    }
    check(first.spec.x0 === -120000 && first.spec.x1 === 300000 + 120000, `x runs from ${first.spec.x0} to ${first.spec.x1} ms (the longest walk is 5 minutes, signals reach 2 minutes beyond)`);
    check(first.spec.y0 < 22 && first.spec.y1 > 38, `y runs from ${first.spec.y0} to ${first.spec.y1}: it must hold 22 .. 38`);
    for (const l of [A, B, D]) {
      const c = s.cards.find((x) => x.rid === rid[l]);
      same(c.text, expect.summary[l], `text under ${l}`);
      same(c.label, `${l}. ${expect.summary[l]}`, `text alternative of the plot of ${l}`);
    }
    check(qa("figure canvas").length === okLabels.length && qa("figure canvas").every((cv) => cv.getAttribute("role") === "img" && cv.getAttribute("aria-label")), "every plot is an image with a text");
    const pixels = (rid2) => {
      const cv = q(`figure[data-rid="${rid2}"] canvas`), d = cv.getContext("2d").getImageData(0, 0, cv.width, cv.height).data;
      let n = 0;
      for (let i = 3; i < d.length; i += 4) if (d[i] > 0) n++;
      return n;
    };
    check(pixels(rid[A]) > 2000, `walk A's plot has ${pixels(rid[A])} painted pixels`);
    check(s.cards.find((c) => c.rid === rid[D]).empty && q(`figure[data-rid="${rid[D]}"]`).classList.contains("is-empty"), "a walk without values shows an empty, dimmed plot");
  });

  // ------------------------------------------------------------------ texts and files
  await test("texts: the limits line is there and nothing shows NaN, undefined or an internal name", async () => {
    same(st().limits, "The values come from sensors whose clocks are lined up only to about a minute; compare minutes, not seconds.", "limits line");
    same(LIMITS_TEXT, st().limits, "the exported text");
    const shown = host.innerText;
    check(!/NaN|undefined|null|\[object|Infinity/.test(shown), `found bad text: ${(shown.match(/.{0,30}(NaN|undefined|null|\[object|Infinity).{0,30}/) || [""])[0]}`);
    check(q("h2#cmp-h-map") && q("h2#cmp-h-table") && q("h2#cmp-h-plots"), "headings for the three parts");
    check(q(".cmp-table-wrap").getAttribute("role") === "region" && q(".cmp-table-wrap").tabIndex === 0, "the wide table can be scrolled with the keyboard");
    check(q(".cmp-table caption") && qa(".cmp-table thead th").filter((th) => th.querySelector("button")).every((th) => th.getAttribute("aria-sort")), "table caption and aria-sort on every sortable header");
  });
  await test("download: the CSV link and the file behind it", async () => {
    same(st().csvHref, `${api.base}api/compare.csv`, "link");
    const a = q("a.cmp-button");
    check(a.textContent === "Download comparison (CSV)" && a.hasAttribute("download"), "the button text and the download attribute");
    const r = await fetch(st().csvHref);
    check(r.status === 200 && /^text\/csv/.test(r.headers.get("content-type")), `status ${r.status} ${r.headers.get("content-type")}`);
    const bytes = new Uint8Array(await r.arrayBuffer());
    check(bytes[0] === 0xEF && bytes[1] === 0xBB && bytes[2] === 0xBF, "UTF-8 byte-order mark");
    const text = new TextDecoder("utf-8").decode(bytes.slice(3));
    check(text.includes("\r\n") && !text.replace(/\r\n/g, "").includes("\n"), "CRLF line ends");
    const rows = parseCsv(text);
    same(rows.map((x) => x[0]).slice(1), expect.labels, "one row per recording in library order");
    same(rows[0].slice(0, 9), expect.csv_fixed, "fixed columns");
    same(rows[0].slice(9, -1), expect.csv_signals, "signal columns");
    const row = (l) => rows.find((x) => x[0] === l);
    same(row(expect.broken.label).slice(1, -1).filter((c) => c !== ""), [], "the walk that failed has only a label and a reason");
    same(row(expect.broken.label).slice(-1), [expect.broken.reason], "its reason");
    same([row(A)[5], row(A)[6], row(A)[7]], expect.csv_a, "numbers of walk A");
    same(row(E)[5], "", "no distance for the walk without a route");
    check(row(E)[row(E).length - 1].includes("no GPS route"), `the note of the walk without a route: ${row(E)[row(E).length - 1]}`);
    check(row(D)[row(D).length - 1].includes("No wristband, air sensor or weather values"), "the note of the walk without a database");
  });

  // ------------------------------------------------------------------ the map background
  const mapJs = await (await fetch(`${api.base}static/js/map.js`)).text();
  const fromViewer = (name) => (mapJs.match(new RegExp(`^const ${name} = (['"])(.*)\\1;$`, "m")) || [])[2];
  const tileCount = () => getJson("mocktile-count");
  await test("map background: off by default, nothing is asked from the map servers, the switch is the viewer's", async () => {
    await fresh({ tileUrl: `${api.base}mocktile/ok/{z}/{x}/{y}.png` });
    const s = st();
    check(s.tiles === false && !s.tileDisabled && q(".cmp-tiles input").checked === false, "the switch is off and can be used");
    check(q(".cmp-tiles span").textContent === fromViewer("TILE_LABEL").replace(/\\'/g, "'"), `the label: ${s.tileLabel}`);
    same(await tileCount(), { ok: 0, missing: 0 }, "tile requests after the page was built");
    check(qa(".leaflet-tile").length === 0 && !q(".leaflet-control-attribution"), "no tile picture and no attribution");
    check(localStorage.getItem("gazewake.tiles") === null, "nothing was stored");
  });
  await test("map background: switching it on loads tiles that carry only the origin, shows the attribution and is remembered; off removes them", async () => {
    page.setTiles(true);
    await until(() => qa(".leaflet-tile").length > 0, 5000, "tile pictures");
    const counts = await tileCount();
    check(counts.ok > 0 && counts.missing === 0, `tile requests: ${JSON.stringify(counts)}`);
    const s = st();
    check(s.tiles && s.mode === "light" && s.tileLayer.referrerPolicy === "origin", `tiles on: ${JSON.stringify(s.tileLayer)}`);
    check(qa(".leaflet-tile").every((t) => t.referrerPolicy === "origin"), "every tile picture is asked for with the origin only as referrer");
    const attribution = q(".leaflet-control-attribution");
    check(attribution && attribution.textContent.includes("OpenStreetMap") && attribution.textContent.includes("contributors"), "attribution is shown");
    check(attribution.querySelector("a").getAttribute("rel") === "noopener noreferrer", "the attribution link does not hand over the page address");
    check(s.tileLayer.attribution === fromViewer("ATTRIBUTION"), "the attribution is the viewer's text");
    check(localStorage.getItem("gazewake.tiles") === "1", "the choice is remembered under the viewer's key");
    check(q(".cmp-tiles input").checked && host.querySelector(".cmp").classList.contains("cmp-tiles-on"), "the switch shows it");
    page.setTiles(false);
    check(qa(".leaflet-tile").length === 0 && !q(".leaflet-control-attribution") && localStorage.getItem("gazewake.tiles") === "0", "off again: no tiles, no attribution, remembered as off");
  });
  await test("map background: a remembered 'on' is applied at once; when the tiles cannot be loaded the viewer's sentence appears", async () => {
    localStorage.setItem("gazewake.tiles", "1");
    await fresh({ tileUrl: `${api.base}mocktile/missing/{z}/{x}/{y}.png` });
    check(st().tiles === true && q(".cmp-tiles input").checked, "the remembered choice was applied");
    await until(() => st().tileMessage !== "", 8000, "the tile warning");
    same(st().tileMessage, fromViewer("TILE_FAILED"), "warning sentence");
    check(st().tileMessage === q(".cmp-tile-note").textContent && q(".cmp-tile-note").getAttribute("role") === "status", "shown in a status line");
    localStorage.removeItem("gazewake.tiles");
  });


  // ------------------------------------------------------------------ errors and strange data
  await test("errors: when GazeWake does not answer, the page says so in plain words", async () => {
    await withFetch((u) => { if (u.endsWith("api/library")) throw new TypeError("network down"); }, () => fresh({}));
    const s = st();
    same(s.alert, "GazeWake did not answer while loading the list of recordings. Check that the GazeWake window is still open, then reload this page.", "alert");
    check(s.phase === "error" && !s.progressVisible && s.table.length === 0, "nothing else is shown, no progress bar is left running");
    check(!/TypeError|network down/.test(host.innerText), "no technical text on the page");
  });
  await test("errors: a closed or restarted GazeWake window is named as the reason", async () => {
    await withFetch((u) => { if (u.endsWith("api/library")) return asJson({ error: "Not found." }, 404); }, () => fresh({}));
    check(st().alert.includes(api.STALE_TEXT), `alert: ${st().alert}`);
  });
  await test("errors: one walk that cannot be read (a server error) is listed, the others show", async () => {
    const a = library.find((e) => e.label === A), b = library.find((e) => e.label === B);
    await scenario([a, b], { [a.rid]: asJson({ error: "GazeWake could not do this." }, 500) });
    const s = st();
    check(s.walks.length === 1 && s.walks[0].label === B && s.failed.length === 1 && s.failed[0].label === A, `walks ${s.walks.map((w) => w.label)}, failed ${s.failed.map((w) => w.label)}`);
    check(s.failed[0].reason === "GazeWake could not do this.", `reason: ${s.failed[0].reason}`);
    same(s.status, "1 of 2 walks are shown. 1 could not be read (see the list above).", "status");
    check(!s.alert && s.phase === "done", "an ordinary failure is no alarm");
  });
  await test("errors: a stale page (404 for the recordings) stops after the first answer and says so once", async () => {
    const entries = Array.from({ length: 12 }, (_, i) => ({ rid: fakeRid(500 + i), label: `Stale walk ${i}`, has_db: true }));
    const tally = { n: 0 };
    await scenario(entries, Object.fromEntries(entries.map((e) => [e.rid, asJson({ error: "Not found." }, 404)])), tally);
    let s = st();
    check(tally.n === 1, `${tally.n} requests were sent; the first stale answer must end it`);
    same(s.alert, api.STALE_TEXT, "the one sentence that is said");
    check(s.phase === "error" && s.failed.length === 0 && !s.failedShown && s.walks.length === 0 && !s.progressVisible, `phase ${s.phase}, failed ${s.failed.length}`);
    same(s.status, "No walk could be read.", "status");
    check(host.innerText.split(api.STALE_TEXT).length === 2, "the sentence stands on the page once, not once per walk");
    const a = library.find((e) => e.label === A), b = library.find((e) => e.label === B), d = library.find((e) => e.label === D);
    const t2 = { n: 0 };
    await scenario([a, b, d], { [b.rid]: asJson({ error: "This request is not allowed." }, 403) }, t2);       // the window went away after the first walk; 403 means the same
    s = st();
    check(t2.n === 2 && s.walks.length === 1 && s.walks[0].label === A, `requests ${t2.n}, walks ${s.walks.map((w) => w.label)}`);
    same([s.alert, s.status, s.phase, s.failed.length], [api.STALE_TEXT, "1 of 3 walks were read before this page went out of date.", "error", 0], "alert, status, phase, failures");
    check(s.table.length === 1, "what was read stays on the page");
  });
  await test("library: no recordings at all", async () => {
    await scenario([]);
    const s = st();
    same(s.status, "GazeWake has no recordings to compare. Start it with a folder that holds eye tracker exports.", "status");
    check(s.phase === "done" && !s.alert && s.table.length === 0 && !s.progressVisible, "nothing to show, no error");
  });
  await test("library: a single walk is shown with a plain note", async () => {
    await scenario([library.find((e) => e.label === A)]);
    const s = st();
    same(s.info, "Only one walk was found, so there is nothing to compare it with yet.", "note");
    check(s.table.length === 1 && s.status === "All 1 walk is shown.", `status ${s.status}`);
  });
  await test("library: at most 40 walks are read and a note says so, with the biggest walks the server sends (1500 fixes, a hole in each)", async () => {
    // The server thins a long route to 1500 fixes, so a 50-minute walk has a fix every 2 s. Each of the 40 walks here has such a route with a 44 s hole in it,
    // a different place, and a signal of 54 one-minute steps. The hole must be drawn as one dashed piece, and the normal 2 s spacing must NOT look like a hole.
    const fixes = 1500, hole = [700, 721];
    const make = (n) => {
      const times = [], lat = [], lon = [];
      for (let i = 0; i < fixes; i++) {
        if (i > hole[0] && i < hole[1]) continue;                                   // fixes 701 .. 720 are missing: one gap of 42 s
        const a = (2 * Math.PI * i) / (fixes - 1);
        times.push(i * 2000);
        lat.push(47.0 + 0.0009 * Math.sin(a) + 0.0006 * (n % 7));                    // synthetic-ok
        lon.push(8.7 + 0.0013 * (Math.cos(a) - 1) / 2 + 0.0009 * Math.floor(n / 7));  // synthetic-ok
      }
      const steps = Array.from({ length: 54 }, (_, k) => k);
      return {
        rid: fakeRid(n), label: `Walk number ${n}`, duration_ms: 3300000, start_local: "2026-08-06T09:06:40+02:00", notes: [],
        walk: { start_ms: 60000, end_ms: 3060000, start_local: "2026-08-06T09:07:40+02:00" }, route: { t_ms: times, lat, lon },
        tracks: [{ id: "atmo_temp_c", group: "Air sensor (Atmotube)", label: "Air temperature", unit: "degC", kind: "step", dt_ms: 60000,
          t_ms: steps.map((k) => k * 60000 - 120000), v: steps.map((k) => 25 + 8 * Math.sin((k + n) / 5)) }],
        metrics: { route: { distance_m: 3000 + n, mean_speed_ms: 1 }, eye: { fixations: { per_minute: 20 } }, signals: [{ id: "atmo_temp_c", mean: 29, max: 33 }], notes: [] },
      };
    };
    const entries = Array.from({ length: 41 }, (_, i) => ({ rid: fakeRid(i + 1), label: `Walk number ${i + 1}`, has_db: true }));
    const byRid = Object.fromEntries(entries.map((e, i) => [e.rid, make(i + 1)]));
    const tally = { n: 0 };
    const t1 = performance.now();
    await scenario(entries, byRid, tally);
    const seconds = (performance.now() - t1) / 1000;
    const asked = tally.n;
    const s = st();
    same(s.info, "GazeWake compares at most 40 walks. The first 40 of 41 are shown.", "note");
    check(s.walks.length === 40 && asked === 40, `${s.walks.length} walks, ${asked} requests`);
    same(s.status, "All 40 walks are shown.", "status");
    check(s.walks[39].label === "Walk number 40" && s.map.runs.some((r) => r.rid === fakeRid(40)), "the 40th walk is drawn");
    check(s.table.length === 40 && s.cards.length === 40, "40 rows and 40 plots");
    check(s.walks.every((w) => w.routePoints === fixes - 20), "every route kept its fixes");
    for (const w of s.walks) {
      const dashed = s.map.runs.filter((r) => r.rid === w.rid && r.dashed);
      check(dashed.length === 1 && dashed[0].points === 2, `${w.label}: ${dashed.length} dashed pieces (wanted exactly the one hole)`);
    }
    same(s.problems, [], "problems");
    const t2 = performance.now();
    page.select(fakeRid(20));
    const selectMs = performance.now() - t2;
    check(st().selected === fakeRid(20), "a walk can still be selected");
    page.select(null);
    return `40 walks of ${fixes} fixes read, drawn and tabulated in ${seconds.toFixed(1)} s (the server answered at once; each arriving walk redraws all); selecting one walk redraws in ${Math.round(selectMs)} ms`;
  });
  await test("notes: each sentence appears once, with the walks it belongs to", async () => {
    await fresh({});
    same(st().notes, expect.notes, "notes");
    check(host.querySelector(".cmp-notes").children.length === expect.notes.length, "one line per sentence");
    check(q("h2#cmp-h-notes") && q("#cmp-h-notes").textContent === "Notes on the numbers", "heading");
    await scenario([library.find((e) => e.label === A)]);
    same(st().notes, [{ who: A, text: expect.notes[0].text }, { who: A, text: expect.notes[1].text }], "a single walk is named, never 'All walks'");
    await scenario([]);
    check(st().notes === null, "no walks, no notes");
    await fresh({});
  });
  await test("map: walks without any GPS route give a plain message instead of a map", async () => {
    await scenario([library.find((e) => e.label === E)]);
    const s = st();
    check(s.map === null && s.tileDisabled && s.walks[0].hasRoute === false, "no map was built, the background switch cannot be used");
    same(s.mapMessage, "None of these walks has a GPS route, so there is no map. The table and the plots still work.", "message");
    check(s.table.length === 1 && s.cards.length === 1 && s.cards[0].spec.steps > 0, "table and plot still work");
  });
  await test("strange data: no signals, no numbers, no walk window, a one-point route, a route that never moves", async () => {
    const odd = { rid: fakeRid(901), label: "Odd walk", duration_ms: 1000, start_local: null, walk: null, route: { t_ms: [0], lat: [47.1], lon: [8.1] }, tracks: [], metrics: null, notes: ["Anything."] };   // synthetic-ok
    const still = { rid: fakeRid(902), label: "Still walk", duration_ms: 3000, start_local: null, walk: null, route: { t_ms: [0, 1000, 2000], lat: [47.2, 47.2, 47.2], lon: [8.2, 8.2, 8.2] }, tracks: [], metrics: {}, notes: [] };   // synthetic-ok
    await scenario([{ rid: odd.rid, label: odd.label, has_db: false }, { rid: still.rid, label: still.label, has_db: false }], { [odd.rid]: odd, [still.rid]: still });
    const s = st();
    same(s.problems, [], "problems");
    check(s.walks.length === 2 && s.walks.every((w) => w.hasRoute) && s.map && s.map.layers > 0, "both walks and their routes are shown");
    same(s.table[0].cells, { duration: "1 s", distance: "no data", speed: "no data", mean: "no data", max: "no data", hot: "no data", fixations: "no data" }, "row of the odd walk");
    same(s.table[1].cells.duration, "3 s", "duration of the still walk");
    same(s.cards.map((c) => c.text), ["There is no signal to show.", "There is no signal to show."], "texts under the plots");
    check(s.signal === null && s.defaultSignal === null && /One colour per walk/.test(s.legend), "no signal: one colour per walk");
    check(!/NaN|undefined|null|Infinity/.test(host.innerText), "no bad words on the page");
  });
  await test("strange data: a signal that never changes, and a signal with no value along the routes", async () => {
    const make = (n, temps) => {
      const d = JSON.parse(JSON.stringify(apiData[A]));
      d.rid = fakeRid(n);
      d.label = `Walk ${n}`;
      d.tracks = d.tracks.filter((t) => t.id === "atmo_temp_c");
      d.tracks[0].v = temps === "same" ? d.tracks[0].v.map(() => 31) : d.tracks[0].v;
      if (temps === "far") d.tracks[0].t_ms = d.tracks[0].t_ms.map((t) => t + 10000000);
      return d;
    };
    const flat = [make(11, "same"), make(12, "same")];
    await scenario(flat.map((d) => ({ rid: d.rid, label: d.label, has_db: true })), Object.fromEntries(flat.map((d) => [d.rid, d])));
    let s = st();
    same([s.colour.min, s.colour.max, s.colour.any], [31, 31, true], "one value everywhere");
    check(/31\.0 \u00B0C \(no change\)/.test(s.legend), `legend: ${s.legend.replace(/\s+/g, " ")}`);
    check(s.map.runs.every((r) => r.dashed || r.bin === 24), "every stretch gets the middle colour (nothing to compare)");
    const far = [make(21, "far")];
    await scenario(far.map((d) => ({ rid: d.rid, label: d.label, has_db: true })), { [far[0].rid]: far[0] });
    s = st();
    check(s.colour.any === false && /No values for this signal along the routes/.test(s.legend), `legend: ${s.legend.replace(/\s+/g, " ")}`);
    check(s.map.runs.every((r) => r.color === PALETTE.light.novalue), "the route is grey");
    same(s.problems, [], "problems");
  });
  await test("strange data: a walk that cannot be shown is listed and does not stop the others", async () => {
    const good = JSON.parse(JSON.stringify(apiData[A]));
    good.rid = fakeRid(31);
    good.label = "Good walk";
    const bad = { ...good, rid: fakeRid(32), label: "Bad walk", tracks: [{ id: "x", label: "X" }] };
    await scenario([good, bad].map((d) => ({ rid: d.rid, label: d.label, has_db: true })), { [good.rid]: good, [bad.rid]: bad });
    const s = st();
    check(s.walks.length === 1 && s.walks[0].label === "Good walk" && s.table.length === 1, "the good walk shows");
    same(s.failed, [{ label: "Bad walk", reason: "GazeWake could not show this walk. The other walks are not affected." }], "failed");
    check(s.problems.length === 1, "the cause is kept for the developer, not shown");
  });

  // ------------------------------------------------------------------ the counted walk, one air sensor for every walk, the way back
  const payload = (n, label, over = {}) => ({
    rid: fakeRid(n), label, duration_ms: 600000, start_local: "2026-08-06T09:06:40+02:00", notes: [], walk: { start_ms: 60000, end_ms: 360000, start_local: "2026-08-06T09:07:40+02:00" },
    route: null, tracks: [], metrics: { route: { distance_m: 100, mean_speed_ms: 1 }, eye: { fixations: { per_minute: 5 } }, signals: [], notes: [] }, ...over,
  });
  const stepsOf = (id, label, v, group = "Air sensor (Atmotube)") => ({ id, group, label, unit: "degC", kind: "step", dt_ms: 60000, t_ms: v.map((_, k) => k * 60000 - 120000), v });
  const open = (docs) => scenario(docs.map((d) => ({ rid: d.rid, label: d.label, has_db: true })), Object.fromEntries(docs.map((d) => [d.rid, d])));
  const cellOf = (label, key) => q(`tr[data-rid="${st().table.find((r) => r.label === label).rid}"] td[data-key="${key}"]`);
  await test("counted walk: a walk that reaches past the recording is shown with the part inside it (duration, hottest minute, plot)", async () => {
    // The recording ends 300 s in and the walk, as this answer describes it, runs from 100 s to 400 s: only its first 200 s lie inside the recording. Since the
    // walk start the steps begin at -120 s, -60 s, 0 s, 60 s ... 240 s; the hottest value (46) is in the step at 240 s, a minute after the recording ended.
    const reach = payload(41, "Reaches past", { duration_ms: 300000, walk: { start_ms: 100000, end_ms: 400000, start_local: "2026-08-06T09:08:20+02:00" },
      tracks: [stepsOf("atmo_temp_c", "Air temperature", [20, 21, 22, 23, 24, 30, 46])] });
    await open([reach]);
    const s = st(), cells = s.table[0].cells;
    same([cells.duration, cells.hot], ["3 min 20 s", `30 ${DEG} at 3 min`], "the counted 200 s, and the hottest minute inside them (the step at 180 s)");
    same([s.walks[0].walkStart, s.walks[0].walkEnd, s.walks[0].walkLen], [0, 200000, 200000], "the page's window");
    same([s.cards[0].spec.walkLen, s.cards[0].spec.x1], [200000, 320000], "the plot: shaded walk and axis end at the counted walk plus the 2 minutes of signal");
    check(/hottest minute without warm-up 30 /.test(s.cards[0].text), `text under the plot: ${s.cards[0].text}`);
    const early = payload(42, "Starts before", { duration_ms: 600000, walk: { start_ms: -30000, end_ms: 270000, start_local: "2026-08-06T09:06:10+02:00" },
      tracks: [stepsOf("atmo_temp_c", "Air temperature", [20, 21, 22, 23, 24, 30, 46])] });
    await open([early]);
    same([st().walks[0].walkStart, st().walks[0].walkEnd, st().table[0].cells.duration], [30000, 300000, "4 min 30 s"], "the part of a walk before the recording is not counted either");
  });
  await test("hottest minute: one air temperature signal for every walk; a walk without it shows 'no data' and a note, never another sensor", async () => {
    const x = payload(51, "With the air sensor", { tracks: [stepsOf("atmo_temp_c", "Air temperature", [20, 25, 30, 35, 28, 27, 26])] });
    const y = payload(52, "Station only", { tracks: [stepsOf("ref_tl_c", "Reference station air temperature", [40, 41, 42, 43, 44, 45, 46], "Weather station")] });
    await open([x, y]);
    let s = st();
    same(s.defaultSignal, "atmo_temp_c", "the one signal is the first air temperature found");
    same(cellOf(x.label, "hot").textContent, `35 ${DEG} at 1 min`, "walk X: the hottest of its steps 30, 35, 28, 27, 26 (since the walk start)");
    same(cellOf(y.label, "hot").textContent, "no data", "walk Y has no air sensor: not the station's 46 degrees");
    check(cellOf(y.label, "hot").title.includes("no values for the air temperature that the other walks use") && cellOf(x.label, "hot").title === "", "a tooltip says why");
    check(s.walks.find((w) => w.label === y.label).air === null && s.walks.find((w) => w.label === x.label).air === "atmo_temp_c", "only walk X has the signal");
    same(s.notes.filter((n) => n.text === NOTE_HOT_MISSING), [{ who: y.label, text: NOTE_HOT_MISSING }], "a note names the walk");
    page.setColour("ref_tl_c");
    same(cellOf(y.label, "hot").textContent, "no data", "choosing the station signal for the colours does not change the hottest-minute column");
    page.setColour("atmo_temp_c");
    const heart = payload(53, "Heart rate only", { tracks: [{ ...stepsOf("emp_hr_bpm", "Heart rate", [70, 71, 72, 73, 74, 75, 76], "Wristband (Empatica)"), unit: "bpm" }] });
    await open([heart]);
    s = st();
    same([s.defaultSignal, cellOf(heart.label, "hot").textContent], [null, "no data"], "no air temperature anywhere: no hottest minute");
    same(s.notes.filter((n) => n.text === NOTE_HOT_NONE), [{ who: heart.label, text: NOTE_HOT_NONE }], "and the note says that");
  });
  await test("back to the viewer: leads to the walk the page was opened from when the address says which, else to the viewer's start", async () => {
    const a = library.find((e) => e.label === A), b = library.find((e) => e.label === B);
    const link = document.createElement("a");
    link.setAttribute("href", "./");
    const opened = async (search, entries) => {
      await withFetch((u) => (u.endsWith("api/library") ? asJson(entries) : undefined), () => fresh({ backLink: link, search }));
      return [st().backHref, link.getAttribute("href")];
    };
    same(await opened(`?rid=${a.rid}`, [a, b]), [`./?rid=${a.rid}`, `./?rid=${a.rid}`], "a known recording");
    same(await opened(`?rid=${a.rid}`, [b]), ["./", "./"], "an id that is not in the library");
    same(await opened("?rid=not-an-id", [a]), ["./", "./"], "something that is no id at all");
    same(await opened("", [a]), ["./", "./"], "no id in the address");
    same((await opened(`?x=1&rid=${b.rid}`, [a, b]))[0], `./?rid=${b.rid}`, "other parts of the address do not matter");
  });

  // ------------------------------------------------------------------ the whole run
  await test("page: no blocked content, no errors, no problems inside the page", async () => {
    await fresh({});
    same(st().problems, [], "problems");
    same(incidents, [], "incidents");
  });
  page.destroy();

  const failed = results.filter((r) => !r.ok);
  await post({ final: true, ok: failed.length === 0, tests: results, userAgent: navigator.userAgent, window: `${innerWidth}x${innerHeight}`, dpr: devicePixelRatio,
    seconds: Math.round((performance.now() - t0) / 100) / 10, fatal: "" });
})().catch((e) => {
  post({ final: true, ok: false, tests: results, userAgent: navigator.userAgent, window: `${innerWidth}x${innerHeight}`, dpr: devicePixelRatio, seconds: 0,
    fatal: String(e && e.stack || e) });
});
