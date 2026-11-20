// Browser self-test and development page for js/tracks.js (signal tracks), js/lanes.js (event lanes) and js/annotations.js (annotations).
//   .../static/selftest/tracks.html                 interactive page against the made-up mock session (tools/serve_mock.py)
//   .../static/selftest/tracks.html?autotest=1      runs every check and posts the result to api/selftest (tools/selftest_tracks.py reads it)
//   .../static/selftest/tracks.html?scene=<name>    arranges the panel for a screenshot (full, dark, dark-media, zoom, popup, many, lanes-zoom, spike)
// The Clock and View below are minimal stand-ins that follow docs/INTERFACES.md section 3 exactly; the real ones are written by the shell.
// All data are made up. Pixel probes derive their expected positions from the page (view window, DOM rectangles, the data) and not from the code under test.
import * as T from "../js/tracks.js";

const base = location.pathname.match(/^\/t\/[^/]+\//)[0];
const params = new URLSearchParams(location.search);
const AUTOTEST = params.has("autotest");
const SCENE = params.get("scene");
const ONLY = (params.get("only") || "").split(",").filter(Boolean);
const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r()));
if (params.get("theme") === "dark") document.documentElement.dataset.theme = "dark";

// ------------------------------------------------------------------ stand-ins (INTERFACES.md section 3)
class Clock extends EventTarget {
  constructor(duration, world) { super(); this.t = 0; this.playing = false; this.rate = 1; this.duration = duration; this.world = world || new Float64Array(0); }
  seek(t, source) {
    this.t = Math.min(this.duration, Math.max(0, t));
    this.dispatchEvent(new CustomEvent("seek", { detail: { t: this.t, source } }));
    this.dispatchEvent(new CustomEvent("time", { detail: { t: this.t, source } }));
  }
  play() { this.playing = true; }
  pause() { this.playing = false; }
  toggle() { this.playing = !this.playing; }
  setRate(r) { this.rate = r; }
  stepFrame(n) {
    this.pause();
    const w = this.world;
    if (!w.length) return this.seek(this.t + n * 33.3667);
    let i = 0; while (i + 1 < w.length && w[i + 1] <= this.t) i++;
    i = Math.min(w.length - 1, Math.max(0, i + n));
    this.seek(i + 1 < w.length ? (w[i] + w[i + 1]) / 2 : w[i] + 16.7);
  }
}

class View extends EventTarget {
  constructor(duration) { super(); this.duration = duration; this.t0 = 0; this.t1 = duration; this.follow = false; }
  set(t0, t1) {
    let span = Math.max(1000, t1 - t0);
    span = Math.min(span, this.duration);
    t0 = Math.min(Math.max(0, t0), this.duration - span);
    this.t0 = t0; this.t1 = t0 + span;
    this.dispatchEvent(new CustomEvent("view", { detail: { t0: this.t0, t1: this.t1 } }));
  }
}

function makeFmt(session) {
  const t0ms = Number(BigInt(session.t0_ns) / 1000000n);
  const f = new Intl.DateTimeFormat("en-GB", { timeZone: session.tz, hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const pad = (n, w = 2) => String(n).padStart(w, "0");
  const local = (ms) => f.format(new Date(t0ms + Math.floor(ms)));
  const localMs = (ms) => `${local(ms)}.${pad((((t0ms + Math.floor(ms)) % 1000) + 1000) % 1000, 3)}`;
  const video = (ms) => { const neg = ms < 0; const a = Math.abs(ms); return `${neg ? "-" : ""}${pad(Math.floor(a / 60000))}:${pad(Math.floor(a / 1000) % 60)}.${pad(Math.floor(a % 1000), 3)}`; };
  return { local, localMs, video, t0ms };
}

function makeApi(sendHeaders = { "Content-Type": "application/json" }) {
  const fail = async (r, what) => { const e = new Error(`The viewer could not ${what} (the server answered ${r.status}).`); e.status = r.status; try { e.body = await r.json(); } catch { e.body = null; } throw e; };
  return {
    base,
    async getJson(p) { const r = await fetch(base + p); if (!r.ok) await fail(r, "load " + p); return r.json(); },
    async getBin(p) { const r = await fetch(base + p); if (!r.ok) await fail(r, "load " + p); return r.arrayBuffer(); },
    async putJson(p, body) { const r = await fetch(base + p, { method: "PUT", headers: sendHeaders, body: JSON.stringify(body) }); if (!r.ok) await fail(r, "save " + p); return r.json(); },
  };
}

const toF64 = (a) => Float64Array.from(a, (x) => (x == null ? NaN : x));

/** ctx as main.js builds it (null -> NaN in typed arrays). `raw` = {session, tracks, lanes, world, annotations}. */
function buildCtx(raw, { api, visible } = {}) {
  const session = raw.session;
  const data = { world: Float64Array.from(raw.world.offsets_ns, (n) => n / 1e6), gaze: { t_ms: new Float64Array(0), x: new Float32Array(0), y: new Float32Array(0), worn: new Uint8Array(0) },
                 tracks: {}, lanes: {}, route: null };
  for (const [id, e] of Object.entries(raw.tracks)) data.tracks[id] = { t_ms: toF64(e.t_ms), v: toF64(e.v) };
  for (const [id, e] of Object.entries(raw.lanes)) data.lanes[id] = { t0_ms: toF64(e.t0_ms), t1_ms: toF64(e.t1_ms), extra: Object.fromEntries(Object.entries(e.extra || {}).map(([k, c]) => [k, toF64(c)])) };
  const clock = new Clock(session.duration_ms, data.world);
  const view = new View(session.duration_ms);
  const bus = new EventTarget();
  const events = [];
  for (const name of ["annotations:changed", "select", "status", "tracks:visible"]) bus.addEventListener(name, (e) => events.push({ name, detail: e.detail }));
  return { session, data, clock, view, bus, api: api || makeApi(), visible: { ids: visible || session.tracks.map((t) => t.id) }, fmt: makeFmt(session), events };
}

async function loadRaw() {
  const api = makeApi();
  const lib = await api.getJson("api/library");
  const rid = lib[0].rid;
  const [session, tracks, lanes, world, annotations] = await Promise.all(["session", "tracks", "lanes", "world", "annotations"].map((w) => api.getJson(`api/rec/${rid}/${w}`)));
  return { session, tracks, lanes, world, annotations };
}

// ------------------------------------------------------------------ mounting
const mods = { lanes: null, ann: null };
let current = null;      // {ctx, tracks, lanes}

function resetHosts({ width = 1000, trackH = 340 } = {}) {
  for (const id of ["tracks-host", "lanes-host"]) $(id).replaceChildren();
  $("tracks-host").style.cssText = `flex:none;width:${width}px;height:${trackH}px`;
  $("lanes-host").style.cssText = `flex:none;width:${width}px`;
}

async function mountAll(raw, opts = {}) {
  if (current) { try { current.tracks && current.tracks.destroy(); current.lanes && current.lanes.destroy(); } catch (e) { console.error("destroy failed", e); } }
  document.querySelectorAll(".gw-pop, .gw-tip").forEach((n) => n.remove());
  resetHosts(opts);
  const ctx = buildCtx(raw, opts);
  if (opts.mutate) opts.mutate(ctx);
  const tracks = T.mount($("tracks-host"), ctx);
  let lanes = null;
  if (mods.lanes && opts.lanes !== false) lanes = mods.lanes.mount($("lanes-host"), ctx);
  current = { ctx, tracks, lanes };
  await nextFrame();
  return current;
}

// ------------------------------------------------------------------ check runner
const results = [];
const errors = [];
const measurements = {};
function ok(cond, msg) { if (!cond) throw new Error(msg || "check failed"); }
function near(a, b, tol, msg) { if (!(Math.abs(a - b) <= tol)) throw new Error(`${msg || "values differ"}: ${a} vs ${b} (allowed difference ${tol})`); }
async function check(id, name, fn) {
  if (ONLY.length && !ONLY.some((p) => id.startsWith(p))) return;
  try { await fn(); results.push({ id, name, pass: true }); } catch (e) { results.push({ id, name, pass: false, detail: String((e && e.message) || e) }); }
}

// ------------------------------------------------------------------ event helpers (synthetic input)
const ptr = (type, node, x, y, o = {}) => node.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons: type === "pointerup" ? 0 : 1, pointerId: 1, pointerType: "mouse", isPrimary: true, ...o }));
const wheel = (node, x, y, dy, o = {}) => { const e = new WheelEvent("wheel", { bubbles: true, cancelable: true, clientX: x, clientY: y, deltaY: dy, ...o }); node.dispatchEvent(e); return e; };
const key = (k, o = {}, target = document.body) => { const e = new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true, ...o }); target.dispatchEvent(e); return e; };

// ------------------------------------------------------------------ colour helpers for pixel probes
const probeEl = document.createElement("canvas"); probeEl.width = probeEl.height = 1;
const probeG = probeEl.getContext("2d", { willReadFrequently: true });
function rgbOf(css) { probeG.clearRect(0, 0, 1, 1); probeG.fillStyle = "#000"; probeG.fillStyle = css; probeG.fillRect(0, 0, 1, 1); const d = probeG.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2]]; }
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const cssVar = (node, name) => getComputedStyle(node).getPropertyValue(name).trim();
const seriesRgb = (root, idx) => rgbOf(cssVar(root, `--gw-s${(idx % 8) + 1}`));

// ------------------------------------------------------------------ brute-force oracles (independent of the code under test)
function oracleWindow(t, v, kind, dt, tA, tB) {
  let min = Infinity, max = -Infinity;
  for (let i = 0; i < t.length; i++) {
    if (!Number.isFinite(v[i])) continue;
    const inside = kind === "step" ? t[i] + dt > tA && t[i] < tB : t[i] >= tA && t[i] <= tB;
    if (!inside) continue;
    min = Math.min(min, v[i]); max = Math.max(max, v[i]);
  }
  return [min, max];
}
function oracleStepAt(t, v, dt, x) { for (let i = t.length - 1; i >= 0; i--) if (t[i] <= x) return x < t[i] + dt ? v[i] : NaN; return NaN; }

/** Where the page says the plot of row i is: derived from the header element and the canvas rectangle. */
function rowGeometry(cur, id) {
  const tr = cur.tracks.probe, cv = tr.canvas.getBoundingClientRect();
  const head = tr.heads.querySelector(`.gw-head[data-id="${id}"]`);
  ok(head, "header of " + id);
  const hr = head.getBoundingClientRect();
  const row = tr.geometry().rows.find((r) => r.id === id);
  return { cv, hr, top: hr.top - cv.top, h: hr.height, row, plotW: cv.width, view: cur.ctx.view };
}
const xOfT = (g, t) => ((t - g.view.t0) / (g.view.t1 - g.view.t0)) * g.plotW;
const yOfV = (g, v) => { const [lo, hi] = g.row.y; const pad = T.LAYOUT.rowPad; return g.top + g.h - pad - ((v - lo) / (hi - lo)) * (g.h - 2 * pad); };

function bestMatch(probe, x, y, rgb, r = 1, rx = 0) {   // best colour distance within +-r pixels vertically and +-rx horizontally (lines are antialiased)
  let best = 1e9;
  for (let dy = -r; dy <= r; dy++) for (let dx = -rx; dx <= rx; dx++) best = Math.min(best, dist(probe.pixel(x + dx, y + dy).slice(0, 3), rgb));
  return best;
}

/** A 20-minute recording with a 100 ms pupil series (12000 points) and one spike, for the speed and decimation checks. */
function longPupilRaw(raw) {
  const n = 12000, t = [], v = [];
  for (let i = 0; i < n; i++) { t.push(i * 100); v.push(3.2 + 0.6 * Math.sin(i / 50)); }
  v[6007] = 9.5;                                   // not the first point of its pixel column: only min/max decimation keeps it
  const r = structuredClone(raw);
  r.session.duration_ms = 1200000; r.session.walk = null;
  r.session.tracks = [{ ...raw.session.tracks.find((q) => q.id === "gaze_pupil_left_mm"), n }];
  r.tracks = { gaze_pupil_left_mm: { t_ms: t, v } }; r.lanes = {}; r.session.lanes = [];
  return r;
}

async function until(cond, ms = 3000, what = "the expected state") {
  const t0 = performance.now();
  while (performance.now() - t0 < ms) { if (await cond()) return; await sleep(15); }
  throw new Error("timed out waiting for " + what);
}
const settle = async () => { await nextFrame(); await nextFrame(); };
const duration = (raw) => raw.session.duration_ms;

/** An api stand-in with the same calls as js/api.js; PUT outcomes can be scripted ("ok", "409", "error"), and it counts requests in flight. */
function fakeApi(opts = {}) {
  const st = { items: structuredClone(opts.items || []), revision: opts.revision || 0 };
  const log = { gets: 0, puts: [], maxInflight: 0, inflight: 0 };
  const api = {
    base: "/t/fake/", st, log, outcomes: [], putDelay: opts.putDelay || 0, failGet: false,
    async getJson(p) {
      log.gets++; await sleep(0);
      if (api.failGet) { const e = new Error("The viewer could not load " + p + " (the server answered " + (api.failGet === true ? 500 : api.failGet) + ")."); e.status = api.failGet === true ? 500 : api.failGet; throw e; }
      return { version: 1, revision: st.revision, items: structuredClone(st.items) };
    },
    async getBin() { throw new Error("not used"); },
    async putJson(p, body) {
      log.inflight++; log.maxInflight = Math.max(log.maxInflight, log.inflight); log.puts.push({ at: performance.now(), body: structuredClone(body), path: p });
      try {
        await sleep(api.putDelay);
        const o = api.outcomes.shift() || "ok";
        if (o === "409") { const e = new Error("The server refused the change because the annotations were changed meanwhile (409)."); e.status = 409; throw e; }
        if (o === "error") throw new Error("The server did not answer.");
        if (o === "404" || o === "403") { const e = new Error("The server does not know this page (" + o + ")."); e.status = Number(o); throw e; }      // the GazeWake window was closed or restarted
        if (o === "plain") throw new Error("The server did not accept the change.");                      // an error without a status and without the word conflict
        if (o === "lost") { st.items = structuredClone(body.items); st.revision++; throw new Error("The connection was lost."); }       // saved, but the answer never arrived
        if (body.revision !== null && body.revision !== st.revision) { const e = new Error("revision differs (409)"); e.status = 409; throw e; }
        st.items = structuredClone(body.items); st.revision++;
        return { revision: st.revision };
      } finally { log.inflight--; }
    },
  };
  return api;
}
const item = (id, t0, t1, label = "x", note = "") => ({ id, lane: "Annotation", label, t0_ms: t0, t1_ms: t1, note, created: "2026-05-28T20:30:00Z" });
const eventsOf = (cur, name, from = 0) => cur.ctx.events.slice(from).filter((e) => e.name === name);
const xAtTime = (plot, view, t) => { const r = plot.getBoundingClientRect(); return r.left + ((t - view.t0) / (view.t1 - view.t0)) * r.width; };
const itemEl = (ann, id) => ann.probe.plot.querySelector(`.gw-ann[data-id="${id}"]`);
const savePresetsDirect = (list) => localStorage.setItem("gazewake.labelpresets", JSON.stringify(list));


// ================================================================== TRACK CHECKS
async function trackChecks(raw) {
  // ---- pure helpers
  await check("H01", "nice ticks: round values inside the range, about the wanted count", () => {
    const t = (lo, hi, n) => { const r = T.niceTicks(lo, hi, n); return `${r.ticks.join()}|${r.step}|${r.decimals}`; };
    ok(t(0, 100, 4) === "0,50,100|50|0", "0..100, about 4 ticks: " + t(0, 100, 4));
    ok(t(0, 100, 6) === "0,20,40,60,80,100|20|0", "0..100, about 6 ticks: " + t(0, 100, 6));
    ok(t(28.3, 33.9, 3) === "30,32|2|0", "28.3..33.9: " + t(28.3, 33.9, 3));
    ok(t(0.01, 0.05, 3) === "0.02,0.04|0.02|2", "small numbers: " + t(0.01, 0.05, 3));
    ok(t(-3, 3, 3) === "-2,0,2|2|0", "range around zero: " + t(-3, 3, 3));
    ok(t(0, 1, 4) === "0,0.5,1|0.5|1", "fractions: " + t(0, 1, 4));
    ok(T.niceStep(7, 3) === 5 && T.niceStep(70, 3) === 50 && T.niceStep(1.2, 3) === 0.5 && T.niceStep(2500, 5) === 500 && T.niceStep(5, 5) === 1, "nice steps are 1, 2 or 5 times a power of ten");
    ok(T.niceTicks(5, 5, 3).ticks.length === 0 && T.niceTicks(NaN, 1, 3).ticks.length === 0, "empty or invalid range gives no ticks");
  });
  await check("H02", "time ticks: spacing adapts to the zoom and falls on round clock times", () => {
    const f = makeFmt(raw.session);
    const phase = T.clockPhaseMs(f.localMs(0)); ok(Number.isFinite(phase), "phase from a local time text");
    ok(T.pickTimeStep(90000, 800) === 10000, "90 s over 800 px -> " + T.pickTimeStep(90000, 800));
    ok(T.pickTimeStep(1000, 800) === 200, "1 s over 800 px -> " + T.pickTimeStep(1000, 800));
    ok(T.pickTimeStep(7200000, 800) === 900000, "2 h over 800 px -> " + T.pickTimeStep(7200000, 800));
    const ts = T.tickTimes(0, 90000, 15000, phase);
    ok(ts.length >= 5 && ts.every((t) => ((t + phase) / 15000 - Math.round((t + phase) / 15000)) ** 2 < 1e-12), "ticks are multiples of 15 s of local time");
    ok(ts.every((t, i) => i === 0 || t > ts[i - 1]), "increasing");
    for (const t of T.tickTimes(0, 600000, 60000, phase)) ok(/:00$/.test(f.local(t + 0.5)), `a one-minute tick is labelled with :00 seconds (${f.local(t + 0.5)})`);
    ok(T.clockPhaseMs("14:05:33.120") === ((14 * 60 + 5) * 60 + 33) * 1000 + 120 && T.clockPhaseMs("14:05:33") === ((14 * 60 + 5) * 60 + 33) * 1000 && Number.isNaN(T.clockPhaseMs("x")), "clock text parsing");
  });
  await check("H03", "zoom, pan and follow maths", () => {
    const [a, b] = T.zoomWindow(10000, 50000, 0.25, 0.5, 90000);
    near(b - a, 20000, 1e-6, "span halves"); near(a + 0.25 * (b - a), 10000 + 0.25 * 40000, 1e-6, "time under the pointer stays");
    ok(T.zoomWindow(0, 90000, 0.5, 1e-6, 90000)[1] - T.zoomWindow(0, 90000, 0.5, 1e-6, 90000)[0] === T.MIN_SPAN_MS, "never narrower than one second");
    ok(JSON.stringify(T.zoomWindow(0, 90000, 0.5, 5, 90000)) === "[0,90000]", "never wider than the recording");
    const z = T.zoomWindow(0, 20000, 0, 0.5, 90000); ok(z[0] === 0, "stays at the left end");
    const p = T.panWindow(60000, 80000, 50000, 90000); ok(p[1] === 90000 && p[1] - p[0] === 20000, "pan stops at the end");
    ok(T.panWindow(5000, 25000, -50000, 90000)[0] === 0, "pan stops at the start");
    ok(T.followWindow(0, 20000, 10000, 90000) === null && T.followWindow(0, 20000, 25000, 90000) !== null && T.followWindow(0, 20000, 19900, 90000) !== null, "follow triggers outside or at the right edge");
    const w = T.followWindow(0, 20000, 25000, 90000); ok(w[0] < 25000 && w[1] > 25000 && w[1] - w[0] === 20000, "follow keeps the span");
  });
  await check("H04", "decimation keeps the true min and max of every pixel column (12000 points, one spike)", () => {
    const n = 12000, t = new Float64Array(n), v = new Float64Array(n);
    for (let i = 0; i < n; i++) { t[i] = i * 100; v[i] = Math.sin(i / 37) * 3 + Math.sin(i / 5) * 0.7; }
    v[6001] = 55; v[2500] = -40;
    const cols = 900, tA = 0, tB = 1200000, kx = cols / (tB - tA);
    const idx = T.decimateRun(t, v, 0, n, tA, kx, cols);
    ok(idx.length <= 4 * (cols + 2), "at most four vertices per column, got " + idx.length);
    ok(idx.every((j, k) => k === 0 || j > idx[k - 1]), "vertices in time order");
    const trueMin = new Float64Array(cols + 2).fill(Infinity), trueMax = new Float64Array(cols + 2).fill(-Infinity);
    for (let i = 0; i < n; i++) { const c = Math.min(cols, Math.max(-1, Math.floor((t[i] - tA) * kx))) + 1; trueMin[c] = Math.min(trueMin[c], v[i]); trueMax[c] = Math.max(trueMax[c], v[i]); }
    const gotMin = new Float64Array(cols + 2).fill(Infinity), gotMax = new Float64Array(cols + 2).fill(-Infinity);
    for (const j of idx) { const c = Math.min(cols, Math.max(-1, Math.floor((t[j] - tA) * kx))) + 1; gotMin[c] = Math.min(gotMin[c], v[j]); gotMax[c] = Math.max(gotMax[c], v[j]); }
    for (let c = 0; c < cols + 2; c++) { if (trueMin[c] === Infinity) continue; ok(gotMin[c] === trueMin[c] && gotMax[c] === trueMax[c], `column ${c}: min/max ${gotMin[c]}/${gotMax[c]} instead of ${trueMin[c]}/${trueMax[c]}`); }
    ok(idx.includes(6001) && idx.includes(2500), "the spikes survive");
    const sparse = T.decimateRun(t, v, 0, 50, 0, 1 / 100, 500);          // one point per 1/100 ms -> every point is its own column
    ok(sparse.length === 50, "sparse data is drawn point by point (" + sparse.length + ")");
    ok(T.decimateRun(t, v, 3, 3, 0, 1, 10).length === 0, "empty run");
  });
  await check("H05", "value lookup: steps cover [t, t+dt), lines use the nearest measurement, gaps give no data", () => {
    const step = T.makeSeries({ id: "x", kind: "step", dt_ms: 10, label: "x", unit: "" }, { t_ms: Float64Array.from([0, 10, 30]), v: Float64Array.from([1, NaN, 3]) }, 0);
    ok(T.valueAt(step, 0) === 1 && T.valueAt(step, 9.99) === 1, "inside the first step");
    ok(Number.isNaN(T.valueAt(step, 10)) && Number.isNaN(T.valueAt(step, 15)), "a missing value is no data");
    ok(Number.isNaN(T.valueAt(step, 25)) && T.valueAt(step, 30) === 3 && Number.isNaN(T.valueAt(step, 40)) && Number.isNaN(T.valueAt(step, -1)), "between and after the steps there is no data");
    const line = T.makeSeries({ id: "y", kind: "line", dt_ms: null, label: "y", unit: "" }, { t_ms: Float64Array.from([0, 100, 200, 300, 1000, 1100]), v: Float64Array.from([1, 2, NaN, 4, 5, 6]) }, 0);
    ok(T.valueAt(line, 40) === 1 && T.valueAt(line, 60) === 2, "nearest measurement");
    ok(Number.isNaN(T.valueAt(line, 200)), "nearest measurement is missing");
    ok(Number.isNaN(T.valueAt(line, 650)), "far from any measurement (a gap in time)");
    const runs = Array.from(line.runs); ok(JSON.stringify(runs) === "[0,2,3,4,4,6]", "runs break at the missing value and at the time gap: " + runs);
    ok(T.fmtNum(-0.0001, 2) === "0.00" && T.fmtNum(NaN, 1) === "no data" && T.fmtNum(12.345, 1) === "12.3", "number format");
    const st = T.windowStats(step, 5, 35); ok(st.min === 1 && st.max === 3 && st.count === 2, "window stats " + JSON.stringify(st));
    const ar = T.autoRange(5, 5); ok(ar[0] < 5 && ar[1] > 5, "flat range gets room"); ok(T.autoRange(NaN, 1) === null, "no range without data");
  });

  // ---- drawing and layout on the mock session
  let cur = await mountAll(raw, { visible: ["emp_hr_bpm", "emp_steps", "atmo_temp_c", "gaze_pupil_left_mm"] });
  const tr = () => cur.tracks.probe;
  const view = () => cur.ctx.view;
  await check("T01", "one row per switched-on track, in the order of the session, with label, unit and a value", () => {
    const heads = [...tr().heads.querySelectorAll(".gw-head")];
    const want = raw.session.tracks.filter((t) => ["emp_hr_bpm", "emp_steps", "atmo_temp_c", "gaze_pupil_left_mm"].includes(t.id));
    ok(heads.length === 4, "4 headers, got " + heads.length);
    ok(heads.map((h) => h.dataset.id).join() === want.map((t) => t.id).join(), "order " + heads.map((h) => h.dataset.id));
    heads.forEach((h, i) => { ok(h.querySelector(".gw-head-label").textContent === want[i].label, "label of " + want[i].id); ok(h.querySelector(".gw-unit").textContent === ({ degC: "°C" }[want[i].unit] || want[i].unit), "unit of " + want[i].id); });
    const g = tr().geometry(); ok(g.rowH >= 56 && g.rowH <= 72, "row height " + g.rowH);
    const cv = tr().canvas.getBoundingClientRect();
    heads.forEach((h, i) => near(h.getBoundingClientRect().top - cv.top, T.LAYOUT.axisH + i * g.rowH - g.scrollTop, 1, "header " + i + " lines up with its canvas row"));
  });
  await check("T02", "canvas is sharp: pixel size = CSS size x devicePixelRatio", () => {
    const c = tr().canvas, r = c.getBoundingClientRect();
    near(c.width, Math.round(r.width * devicePixelRatio), 1, "canvas width"); near(c.height, Math.round(r.height * devicePixelRatio), 1, "canvas height");
    near(r.width, 1000 - T.LAYOUT.labelW - T.LAYOUT.padR - (tr().scroller.offsetWidth - tr().scroller.clientWidth), 1.5, "plot width leaves the label column and the right margin");
  });
  await check("T03", "a step is drawn flat at its value (top edge), with the area below tinted and nothing above", () => {
    const id = "emp_hr_bpm", g = rowGeometry(cur, id), s = cur.ctx.data.tracks[id];
    ok(g.row.y, "row has a y range");
    const [mn, mx] = oracleWindow(s.t_ms, s.v, "step", 10000, 0, view().t1);
    ok(g.row.y[0] <= mn && g.row.y[1] >= mx, `y range ${g.row.y} covers the data ${mn}..${mx}`);
    const col = seriesRgb(tr().root, raw.session.tracks.findIndex((t) => t.id === id));
    const bgA = rgbOf(cssVar(tr().root, "--gw-surface")), bgB = rgbOf(cssVar(tr().root, "--gw-surface-alt"));
    const tMid = 45000, v = oracleStepAt(s.t_ms, s.v, 10000, tMid);
    ok(Number.isFinite(v), "step value at 45 s");
    const x = xOfT(g, tMid), y = yOfV(g, v);
    ok(bestMatch(tr(), x, y, col, 1) < 45, "the pixel at the step's value has the series colour (distance " + bestMatch(tr(), x, y, col, 1).toFixed(0) + ")");
    const above = tr().pixel(x, y - 10).slice(0, 3);
    ok(Math.min(dist(above, bgA), dist(above, bgB)) < 30, "above the step is background: " + above);
    const below = tr().pixel(x, y + 12).slice(0, 3);
    ok(dist(below, col) > 30 && Math.min(dist(below, bgA), dist(below, bgB)) > 3, "below the step the area is tinted but not solid: " + below);
    const x2 = xOfT(g, 41000), x3 = xOfT(g, 49000);                     // the top edge is flat over the whole step
    ok(bestMatch(tr(), x2, y, col, 1) < 45 && bestMatch(tr(), x3, y, col, 1) < 45, "flat over the whole step");
  });
  await check("T04", "a missing value is a real gap: nothing drawn, no line or fill across it", () => {
    const id = "emp_hr_bpm", g = rowGeometry(cur, id), s = cur.ctx.data.tracks[id];
    const hole = s.t_ms.findIndex((t, i) => !Number.isFinite(s.v[i]) && t >= 0);
    ok(hole >= 0, "the mock series has a hole");
    const col = seriesRgb(tr().root, raw.session.tracks.findIndex((t) => t.id === id));
    const painted = (x) => { let n = 0; for (let y = g.top + 1; y < g.top + g.h - 1; y++) if (dist(tr().pixel(x, y).slice(0, 3), col) < 70) n++; return n; };
    for (const f of [0.1, 0.3, 0.5, 0.7, 0.9]) { const x = xOfT(g, s.t_ms[hole] + f * 10000); ok(painted(x) === 0, `nothing in the series colour inside the gap at ${f * 100}% of it (found ${painted(x)} pixels): no line, no fill, no connector`); }
    const before = oracleStepAt(s.t_ms, s.v, 10000, s.t_ms[hole] - 1), after = oracleStepAt(s.t_ms, s.v, 10000, s.t_ms[hole] + 10000);
    ok(Number.isFinite(before) && Number.isFinite(after), "there are steps on both sides of the gap");
    ok(painted(xOfT(g, s.t_ms[hole] - 5000)) > 0 && painted(xOfT(g, s.t_ms[hole] + 15000)) > 0, "while the neighbouring steps are drawn");
  });
  await check("T05", "header shows the value at the playhead, 'no data' in a gap, and the min/max of the window", async () => {
    const id = "emp_hr_bpm", s = cur.ctx.data.tracks[id], head = tr().heads.querySelector(`.gw-head[data-id="${id}"]`);
    cur.ctx.clock.seek(45000); tr().flush();
    const dec = tr().series(id).decimals;
    const want = oracleStepAt(s.t_ms, s.v, 10000, 45000);
    ok(head.querySelector(".gw-num").textContent === want.toFixed(dec), `value ${head.querySelector(".gw-num").textContent} vs ${want.toFixed(dec)}`);
    const hole = s.t_ms.findIndex((t, i) => !Number.isFinite(s.v[i]) && t >= 0);
    cur.ctx.clock.seek(s.t_ms[hole] + 2000); tr().flush();
    ok(head.querySelector(".gw-num").textContent === "no data", "no data in the hole: " + head.querySelector(".gw-num").textContent);
    view().set(0, 30000); tr().flush();
    const [mn, mx] = oracleWindow(s.t_ms, s.v, "step", 10000, 0, 30000);
    const txt = head.querySelector(".gw-head-range").textContent;
    ok(txt.includes("min " + mn.toFixed(dec)) && txt.includes("max " + mx.toFixed(dec)), `min/max text "${txt}" vs ${mn}..${mx}`);
    view().set(0, raw.session.duration_ms);
  });
  await check("T06", "playhead: a red line at the clock time over every row, 2 device pixels wide", () => {
    const cv = tr().canvas.getBoundingClientRect();
    for (const t of [12345, 60000, 80500]) {
      cur.ctx.clock.seek(t); tr().flush();
      const x = ((t - view().t0) / (view().t1 - view().t0)) * cv.width;
      const g = tr().geometry();
      for (let i = 0; i < g.rows.length; i++) {
        const p = tr().pixel(x, g.rows[i].top + g.rowH / 2);
        ok(p[0] > 170 && p[1] < 90 && p[2] < 100, `playhead at ${t} ms in row ${i}: ${p}`);
      }
      const away = tr().pixel(x + 12, g.rows[0].top + g.rowH / 2); ok(!(away[0] > 170 && away[1] < 90), "not red away from the playhead");
      let red = 0; const sx = tr().geometry().sx;
      for (let i = -8; i <= 8; i++) { const q = tr().pixel(x + i / sx, g.rows[0].top + g.rowH / 2 + 6); if (q[0] > 170 && q[1] < 90 && q[2] < 100) red++; }
      ok(red === 2, `the playhead is exactly 2 device pixels wide (red pixels in a row: ${red})`);
    }
  });
  await check("T07", "walk window is shaded; the part outside it is not", () => {
    const g = rowGeometry(cur, "emp_steps"), w = raw.session.walk, bgA = rgbOf(cssVar(tr().root, "--gw-surface")), bgB = rgbOf(cssVar(tr().root, "--gw-surface-alt"));
    const inside = tr().pixel(xOfT(g, (w.start_ms + w.end_ms) / 2) + 20, g.top + 3).slice(0, 3);
    const outside = tr().pixel(xOfT(g, w.start_ms / 2), g.top + 3).slice(0, 3);
    ok(Math.min(dist(outside, bgA), dist(outside, bgB)) < 4, "before the walk: plain background " + outside);
    ok(dist(inside, outside) > 3, `inside the walk differs from outside: ${inside} vs ${outside}`);
  });
  await check("T08", "axis: ticks are in local clock time and video time, spacing >= 60 px, labels match, adaptive to zoom", () => {
    const f = cur.ctx.fmt;
    view().set(0, raw.session.duration_ms); tr().flush();
    const a = tr().axis(), cv = tr().canvas.getBoundingClientRect();
    ok(a.local.length >= 4 && a.video.length >= 4, "ticks on both rows: " + a.local.length + "/" + a.video.length);
    for (const row of [a.local, a.video]) for (let i = 1; i < row.length; i++) ok(row[i].x - row[i - 1].x >= 60, "spacing " + (row[i].x - row[i - 1].x));
    for (const k of a.local) { ok(k.label === f.local(k.t + 0.5), `clock label ${k.label}`); ok(/^\d\d:\d\d:\d\d$/.test(k.label), "clock label shape " + k.label); }
    ok(a.step === 15000 && a.local.every((k) => /:(00|15|30|45)$/.test(k.label)), "ticks every 15 s fall on round clock seconds: " + a.step + " " + a.local.map((k) => k.label));
    for (const k of a.video) ok(/^\d\d:\d\d$/.test(k.label), "video label shape " + k.label);
    const wide = a.step;
    view().set(20000, 24000); tr().flush();
    const b = tr().axis(); ok(b.step < wide && b.step <= 500, `zoomed in -> finer ticks (${wide} -> ${b.step})`);
    ok(b.local.every((k) => /^\d\d:\d\d:\d\d\.\d{3}$/.test(k.label)), "sub-second labels show milliseconds: " + b.local[0].label);
    view().set(0, raw.session.duration_ms);
  });
  await check("T09", "zoom with the wheel keeps the time under the pointer; shift+wheel pans; middle drag pans; double click resets; the wheel is not passed on", () => {
    const c = tr().canvas, r = c.getBoundingClientRect(), v = view();
    v.set(0, raw.session.duration_ms);
    const px = r.left + r.width * 0.3, py = r.top + 100, tBefore = v.t0 + 0.3 * (v.t1 - v.t0);
    const e = wheel(c, px, py, -200);
    ok(e.defaultPrevented, "the wheel event is cancelled (the page must not scroll)");
    ok(v.t1 - v.t0 < raw.session.duration_ms * 0.8, "zoomed in");
    near(v.t0 + 0.3 * (v.t1 - v.t0), tBefore, (v.t1 - v.t0) / r.width, "time under the pointer stays within one pixel");
    const span = v.t1 - v.t0, t0 = v.t0;
    wheel(c, px, py, 100, { shiftKey: true });
    ok(v.t0 > t0 && near(v.t1 - v.t0, span, 1e-6) === undefined, "shift+wheel pans to the right without zooming");
    const t0b = v.t0;
    ptr("pointerdown", c, px, py, { button: 1, buttons: 4 }); ptr("pointermove", c, px + 100, py, { button: 1, buttons: 4 }); ptr("pointerup", c, px + 100, py, { button: 1 });
    ok(v.t0 < t0b, "middle button drag to the right moves the window back in time");
    near(t0b - v.t0, (100 / r.width) * span, span / r.width * 2, "drag distance maps to time");
    for (let i = 0; i < 40; i++) wheel(c, px, py, -300);
    ok(v.t1 - v.t0 >= 1000 - 1e-6 && v.t1 - v.t0 <= 1000 + 1e-6, "cannot zoom in beyond one second");
    c.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: px, clientY: py }));
    ok(v.t0 === 0 && v.t1 === raw.session.duration_ms, "double click shows the whole recording");
    for (let i = 0; i < 40; i++) wheel(c, px, py, 300);
    ok(v.t0 === 0 && v.t1 === raw.session.duration_ms, "cannot zoom out beyond the recording");
  });
  await check("T10", "click and drag in the plot seek the clock", () => {
    const c = tr().canvas, r = c.getBoundingClientRect(), v = view(), k = cur.ctx.clock;
    v.set(0, raw.session.duration_ms);
    const tAtX = (x) => v.t0 + ((x - r.left) / r.width) * (v.t1 - v.t0);
    ptr("pointerdown", c, r.left + 300, r.top + 120);
    near(k.t, tAtX(r.left + 300), 1, "pressing the button seeks at once"); ptr("pointerup", c, r.left + 300, r.top + 120);
    near(k.t, tAtX(r.left + 300), 1, "click seeks to the time under the pointer");
    ptr("pointerdown", c, r.left + 200, r.top + 120); ptr("pointermove", c, r.left + 450, r.top + 120); tr().flush();
    ptr("pointermove", c, r.left + 500, r.top + 130); ptr("pointerup", c, r.left + 500, r.top + 130);
    near(k.t, tAtX(r.left + 500), 1, "drag ends at the pointer");
    ptr("pointerdown", c, r.left - 40, r.top + 120); ptr("pointerup", c, r.left - 40, r.top + 120);
    ok(k.t === 0, "left of the plot clamps to the start: " + k.t);
  });
  await check("T11", "hover shows a guide and the value of every track at that time", async () => {
    const c = tr().canvas, r = c.getBoundingClientRect(), v = view();
    v.set(0, raw.session.duration_ms);
    const x = r.left + r.width * 0.5, t = v.t0 + 0.5 * (v.t1 - v.t0);
    ptr("pointermove", c, x, r.top + 120, { buttons: 0 }); tr().flush();
    const tip = tr().tip; ok(!tip.hidden, "tooltip shown");
    const rows = [...tip.querySelectorAll(".gw-tip-row")];
    ok(rows.length === 4, "one line per track: " + rows.length);
    for (const row of rows) {
      const name = row.querySelector(".gw-tip-name").textContent, meta = raw.session.tracks.find((q) => q.label === name);
      const s = cur.ctx.data.tracks[meta.id], want = meta.kind === "step" ? oracleStepAt(s.t_ms, s.v, meta.dt_ms, t) : null;
      const txt = row.querySelector(".gw-tip-val").textContent;
      if (want !== null) ok(txt === `${want.toFixed(tr().series(meta.id).decimals)} ${{ degC: "°C" }[meta.unit] || meta.unit}`.trim(), `${name}: "${txt}" vs ${want}`);       // the unit as people write it (F14c)
      else ok(/^-?\d+(\.\d+)? mm$/.test(txt), `${name}: line value "${txt}"`);
    }
    ok(tip.querySelector("strong").textContent.includes(cur.ctx.fmt.localMs(t).slice(0, 8)), "time in the tooltip: " + tip.querySelector("strong").textContent);
    const gx = x - r.left, gy = T.LAYOUT.axisH + 4 * tr().geometry().rowH - 3;               // inside the last row, near its bottom edge
    let best = 0; for (let dx = -1; dx <= 1; dx++) best = Math.max(best, dist(tr().pixel(gx + dx, gy).slice(0, 3), tr().pixel(gx + 9, gy).slice(0, 3)));
    ok(best > 20, "a guide line is drawn at the pointer: the column differs from its neighbour by " + best.toFixed(0));
    c.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false })); ok(tip.hidden, "tooltip hidden after the pointer leaves");
  });
  await check("T12", "header hover shows the alignment note of the track", () => {
    const head = tr().heads.querySelector('.gw-head[data-id="atmo_temp_c"]'), meta = raw.session.tracks.find((q) => q.id === "atmo_temp_c");
    head.dispatchEvent(new PointerEvent("pointerenter", { bubbles: false, clientX: 10, clientY: 10 }));
    ok(!tr().tip.hidden && tr().tip.textContent.includes(meta.align), "tooltip has the alignment note: " + tr().tip.textContent);
    head.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false })); ok(tr().tip.hidden, "hidden again");
  });
  await check("T13", "follow playhead: window moves with the playhead only when switched on", () => {
    const v = view(), k = cur.ctx.clock, box = tr().root.querySelector(".gw-follow input");
    v.follow = false; v.set(0, 20000); k.seek(30000);
    ok(v.t0 === 0 && v.t1 === 20000, "off: the window stays");
    box.checked = true; box.dispatchEvent(new Event("change"));
    ok(v.follow === true, "the toggle sets view.follow");
    ok(v.t0 <= 30000 && v.t1 >= 30000, "on: the playhead is brought back into the window right away");
    const s0 = v.t1 - v.t0;
    k.playing = true; for (let t = 30000; t < 85000; t += 700) { k.seek(t); ok(t >= v.t0 - 1e-6 && t <= v.t1 + 1e-6, "playhead stays inside the window at " + t); }
    near(v.t1 - v.t0, s0, 1e-6, "span is kept"); k.playing = false;
    k.seek(2000); ok(v.t0 <= 2000 && v.t1 >= 2000, "a jump back is followed too");
    box.checked = false; box.dispatchEvent(new Event("change")); v.set(0, raw.session.duration_ms);
  });
  await check("T14", "vertical scale: automatic follows the window; 'fixed' keeps it", () => {
    const id = "emp_hr_bpm", v = view(); v.set(0, raw.session.duration_ms); tr().flush();
    const row = () => tr().geometry().rows.find((r) => r.id === id);
    const full = row().y.slice();
    v.set(20000, 30000); tr().flush();
    const zoomed = row().y.slice();
    ok(Math.abs(zoomed[1] - zoomed[0] - (full[1] - full[0])) > 0.5, `automatic range changes with the window ${full} -> ${zoomed}`);
    const btn = tr().heads.querySelector(`.gw-head[data-id="${id}"] .gw-ylock`);
    btn.click(); tr().flush();
    ok(btn.getAttribute("aria-pressed") === "true" && btn.textContent === "fixed", "button shows the state");
    v.set(60000, 80000); tr().flush();
    ok(row().locked && JSON.stringify(row().y) === JSON.stringify(zoomed), `fixed range stays ${zoomed} (got ${row().y})`);
    btn.click(); tr().flush();
    ok(!row().locked && JSON.stringify(row().y) !== JSON.stringify(zoomed), "automatic again");
    v.set(0, raw.session.duration_ms);
  });
  await check("T15", "select a time span with shift+drag: highlighted, announced on the bus, cleared by a plain click", () => {
    const c = tr().canvas, r = c.getBoundingClientRect(), v = view();
    v.set(0, raw.session.duration_ms);
    const n0 = cur.ctx.events.length;
    ptr("pointerdown", c, r.left + 200, r.top + 120, { shiftKey: true }); ptr("pointermove", c, r.left + 400, r.top + 120, { shiftKey: true }); ptr("pointerup", c, r.left + 400, r.top + 120, { shiftKey: true });
    const ev = cur.ctx.events.slice(n0).filter((e) => e.name === "select");
    ok(ev.length === 1 && ev[0].detail.t1_ms > ev[0].detail.t0_ms, "one select event with a span");
    near(ev[0].detail.t0_ms, (200 / r.width) * v.t1, v.t1 / r.width * 1.5, "start of the span");
    const mid = tr().pixel(300, r.height - 6).slice(0, 3), out = tr().pixel(100, r.height - 6).slice(0, 3);
    ok(dist(mid, out) > 4, "the span is shaded " + mid + " vs " + out);
    ptr("pointerdown", c, r.left + 600, r.top + 120); ptr("pointerup", c, r.left + 600, r.top + 120);
    const ev2 = cur.ctx.events.slice(n0).filter((e) => e.name === "select");
    ok(ev2.length === 2 && ev2[1].detail.t0_ms === null, "a plain click clears the selection");
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 10000, t1_ms: 20000, source: "map" } })); tr().flush();
    ok(tr().selection() && tr().selection().t0 === 10000, "a span chosen elsewhere is shown too");
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: null, t1_ms: null, source: "map" } })); ok(tr().selection() === null, "and can be cleared");
  });
  await check("T16", "switching tracks on and off through the bus rebuilds the rows; unknown ids are ignored; empty state is explained", () => {
    cur.ctx.bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: ["ref_tl_c", "nope", "gps_speed_1hz"] } })); tr().flush();
    ok([...tr().heads.querySelectorAll(".gw-head")].map((h) => h.dataset.id).join() === "ref_tl_c,gps_speed_1hz", "rows follow the list: " + [...tr().heads.querySelectorAll(".gw-head")].map((h) => h.dataset.id));
    cur.ctx.bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: [] } })); tr().flush();
    ok(tr().heads.children.length === 0 && tr().canvas.getAttribute("aria-label") === "No signal tracks are switched on", "no rows, and a screen reader is told why: " + tr().canvas.getAttribute("aria-label"));
    const bg0 = rgbOf(cssVar(tr().root, "--gw-surface")); let ink = 0;
    for (let x = tr().canvas.getBoundingClientRect().width / 2 - 200; x < tr().canvas.getBoundingClientRect().width / 2 + 200; x += 2) for (let y = T.LAYOUT.axisH + 30; y < T.LAYOUT.axisH + 50; y += 2) if (dist(tr().pixel(x, y).slice(0, 3), bg0) > 60) ink++;
    ok(ink > 30, "the plot area explains the empty state in words (text pixels: " + ink + ")");
    cur.ctx.bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: ["emp_hr_bpm", "emp_steps", "atmo_temp_c", "gaze_pupil_left_mm"] } })); tr().flush();
    ok(tr().heads.children.length === 4, "back to four rows");
  });
  await check("T17", "line tracks: a missing stretch is a gap (no line across it); data are drawn between the gaps", async () => {
    const raw2 = structuredClone(raw);
    const pupil = raw2.tracks.gaze_pupil_left_mm; for (let i = 300; i < 340; i++) pupil.v[i] = null;          // 3 s without data at 30 s .. 34 s
    const c2 = await mountAll(raw2, { visible: ["gaze_pupil_left_mm"] }); cur = c2;
    cur.ctx.view.set(25000, 40000); tr().flush();
    const g = rowGeometry(cur, "gaze_pupil_left_mm"), s = cur.ctx.data.tracks.gaze_pupil_left_mm, col = seriesRgb(tr().root, raw.session.tracks.findIndex((q) => q.id === "gaze_pupil_left_mm"));
    const hit = (t) => { const x = xOfT(g, t), i = Math.round(t / 100), y = yOfV(g, s.v[i]); return bestMatch(tr(), x, y, col, 2) < 60; };
    ok(hit(27000) && hit(36500), "line drawn before and after the gap");
    const x = xOfT(g, 32000);
    let painted = 0; for (let y = g.top + 3; y < g.top + g.h - 3; y++) if (dist(tr().pixel(x, y).slice(0, 3), col) < 60) painted++;
    ok(painted === 0, "no line pixels inside the gap, found " + painted);
  });
  await check("T18", "12000-point line (100 ms pupil series of 20 minutes) is drawn quickly and its spike is visible", async () => {
    const dur = 1200000, n = 12000;
    const raw3 = longPupilRaw(raw);
    cur = await mountAll(raw3, { visible: ["gaze_pupil_left_mm"] });
    const k = cur.ctx.clock; k.seek(1000);
    const t0 = performance.now(); let reps = 0;
    for (let i = 0; i < 6; i++) { cur.ctx.view.set(i * 1000, 1200000 - i * 1000); tr().flush(); reps++; }
    const ms = (performance.now() - t0) / reps; measurements.draw_ms_12000_points = +ms.toFixed(1);
    ok(ms < 150, "a full redraw took " + ms.toFixed(0) + " ms");
    cur.ctx.view.set(0, dur); tr().flush();
    const g = rowGeometry(cur, "gaze_pupil_left_mm"), col = seriesRgb(tr().root, raw.session.tracks.findIndex((q) => q.id === "gaze_pupil_left_mm"));
    ok(g.row.y[1] >= 9.5, "range includes the spike " + g.row.y);
    const x = xOfT(g, 600700), y = yOfV(g, 9.5), bgs = [rgbOf(cssVar(tr().root, "--gw-surface")), rgbOf(cssVar(tr().root, "--gw-surface-alt"))];
    let topInk = null;                                                  // highest inked pixel in the spike's column (+-2 px)
    for (let yy = Math.floor(g.top); yy < g.top + g.h && topInk === null; yy++) for (let dx = -2; dx <= 2; dx++) {
      const p = tr().pixel(x + dx, yy).slice(0, 3);
      if (p && bgs.every((b) => dist(p, b) > 45)) { topInk = yy; break; }
    }
    ok(topInk !== null && Math.abs(topInk - y) <= 3, `the tip of the spike is drawn at its value: highest ink at y=${topInk}, expected ${y.toFixed(1)}`);
    near(Number(tr().series("gaze_pupil_left_mm").n), 12000, 0, "all points kept in memory");
  });
  await check("T19", "many tracks scroll vertically; headers and plots stay aligned after scrolling; the axis stays", async () => {
    const raw4 = structuredClone(raw);
    const base0 = raw4.session.tracks.find((q) => q.id === "emp_steps"), ids = [];
    for (let i = 0; i < 9; i++) { const id = "extra_" + i; ids.push(id); raw4.session.tracks.push({ ...base0, id, label: "Extra signal " + i }); raw4.tracks[id] = { t_ms: raw.tracks.emp_steps.t_ms, v: raw.tracks.emp_steps.v.map((x) => x + i * 3) }; }
    cur = await mountAll(raw4, { visible: ["emp_hr_bpm", "emp_steps", ...ids], trackH: 300 });
    const sc = tr().scroller; ok(sc.scrollHeight > sc.clientHeight + 100, "content is taller than the box: " + sc.scrollHeight + " vs " + sc.clientHeight);
    ok(tr().geometry().rowH === 56, "rows use the smallest allowed height when crowded: " + tr().geometry().rowH);
    sc.scrollTop = 150; tr().flush();
    ok(sc.scrollTop > 100, "scrolled");
    const g = tr().geometry(), cv = tr().canvas.getBoundingClientRect();
    for (const id of ["extra_3", "extra_4"]) { const head = tr().heads.querySelector(`.gw-head[data-id="${id}"]`).getBoundingClientRect(), i = g.rows.findIndex((r) => r.id === id); near(head.top - cv.top, g.rows[i].top - g.scrollTop, 1.5, "header of " + id + " lines up after scrolling"); }
    const gg = rowGeometry(cur, "extra_4"); const s = cur.ctx.data.tracks.extra_4, tMid = 45000, v = oracleStepAt(s.t_ms, s.v, 10000, tMid);
    const col = seriesRgb(tr().root, raw4.session.tracks.findIndex((q) => q.id === "extra_4"));
    const dd = bestMatch(tr(), xOfT(gg, tMid), yOfV(gg, v), col, 1);
    ok(dd < 50, `the line of a scrolled row is where its header says (distance ${dd.toFixed(0)}; row top ${gg.top}, y range ${gg.row.y}, value ${v}, expected y ${yOfV(gg, v).toFixed(1)}, scrollTop ${tr().geometry().scrollTop}, canvas ${tr().canvas.getBoundingClientRect().height})`);
    const topbar = tr().root.querySelector(".gw-top").getBoundingClientRect(), root = tr().root.getBoundingClientRect();
    near(topbar.top, root.top, 1, "toolbar and axis stay at the top while scrolling");
    near(tr().axis().local.length > 3 ? 1 : 0, 1, 0, "axis still has ticks");
    sc.scrollTop = 0;
  });
  await check("T20", "colours work in dark mode: surface, series and playhead come from the CSS variables", async () => {
    cur = await mountAll(raw, { visible: ["emp_hr_bpm", "emp_steps"] });
    const wasDark = document.documentElement.dataset.theme;
    document.documentElement.dataset.theme = "dark"; await nextFrame(); await nextFrame(); tr().flush();
    const surf = rgbOf(cssVar(tr().root, "--gw-surface")); ok(surf[0] < 60, "dark surface variable " + surf);
    const g = rowGeometry(cur, "emp_hr_bpm"); const p = tr().pixel(xOfT(g, 5000), g.top + 3).slice(0, 3);
    ok(p[0] < 80 && p[1] < 80, "plot background is dark: " + p);
    cur.ctx.clock.seek(40000); tr().flush();
    const x = (40000 / raw.session.duration_ms) * g.plotW, q = tr().pixel(x, g.top + 30); ok(q[0] > 200 && q[1] < 140, "playhead is still clearly red in dark mode: " + q);
    ok(dist(rgbOf(cssVar(tr().root, "--gw-s1")), [0x39, 0x87, 0xe5]) < 8, "series 1 uses the dark palette step");
    if (wasDark) document.documentElement.dataset.theme = wasDark; else delete document.documentElement.dataset.theme;
    await nextFrame(); tr().flush();
  });
  await check("T22", "data before the start and after the end of the recording are drawn where a window shows them, shaded as outside, and stay inside the plot", async () => {
    class FreeView extends View { set(t0, t1) { this.t0 = t0; this.t1 = t1; this.dispatchEvent(new CustomEvent("view", { detail: { t0, t1 } })); } }
    cur = await mountAll(raw, { visible: ["emp_steps"], mutate: (ctx) => { ctx.view = new FreeView(ctx.session.duration_ms); } });
    const v = cur.ctx.view, s = cur.ctx.data.tracks.emp_steps, dur = raw.session.duration_ms, w0 = tr().canvas.width;
    const col = seriesRgb(tr().root, raw.session.tracks.findIndex((q) => q.id === "emp_steps"));
    const bg = rgbOf(cssVar(tr().root, "--gw-surface"));
    for (const [a, b, tOut, tIn] of [[-18000, 20000, -12000, 6300], [dur - 20000, dur + 18000, dur + 12000, dur - 6300]]) {
      v.set(a, b); tr().flush();
      const g = rowGeometry(cur, "emp_steps"), val = oracleStepAt(s.t_ms, s.v, 10000, tOut);
      ok(Number.isFinite(val), "the mock series reaches " + tOut + " ms");
      ok(bestMatch(tr(), xOfT(g, tOut), yOfV(g, val), col, 1) < 50, `data at ${tOut} ms (outside the recording) is drawn where the window shows it`);
      const o = tr().pixel(xOfT(g, tOut), g.top + 2).slice(0, 3), i = tr().pixel(xOfT(g, tIn), g.top + 2).slice(0, 3);
      ok(dist(i, bg) < 4 && o[0] < i[0] - 15 && o[1] < i[1] - 15, `inside the recording the plain background, outside it darker: ${i} vs ${o}`);
    }
    ok(tr().canvas.width === w0, "the canvas keeps its size (everything is clipped to the plot)");
  });
  await check("T23", "each row has horizontal grid lines at round values and number labels next to them", async () => {
    const raw6 = structuredClone(raw), tk = raw6.session.tracks.find((q) => q.id === "emp_steps");
    raw6.session.tracks = [{ ...tk, n: 10 }]; raw6.session.walk = null; raw6.tracks = { emp_steps: { t_ms: Array.from({ length: 10 }, (_, i) => i * 10000), v: [0, 0, 0, 100, 100, 100, 100, 100, 100, 100] } };
    cur = await mountAll(raw6, { visible: ["emp_steps"], lanes: false });
    cur.ctx.view.set(0, raw.session.duration_ms); tr().flush();
    const g = rowGeometry(cur, "emp_steps"), bgA = rgbOf(cssVar(tr().root, "--gw-surface")), bgB = rgbOf(cssVar(tr().root, "--gw-surface-alt")), grid = rgbOf(cssVar(tr().root, "--gw-grid"));
    ok(g.row.y[0] < 0 && g.row.y[1] > 100, "range around 0..100: " + g.row.y);
    const y50 = yOfV(g, 50), yRef = yOfV(g, 50) + 7;
    let line = 1e9; for (let dy = -1; dy <= 1; dy++) line = Math.min(line, dist(tr().pixel(100, y50 + dy).slice(0, 3), grid));
    ok(line < 12 && dist(tr().pixel(100, y50).slice(0, 3), tr().pixel(100, yRef).slice(0, 3)) > 6, "a grid line at the round value 50 (distance to the grid colour " + line.toFixed(0) + ")");
    let ink = 0; for (let x = 3; x < 22; x++) for (let y = y50 - 11; y < y50 - 2; y++) { const p = tr().pixel(x, y).slice(0, 3); if (dist(p, bgA) > 60 && dist(p, bgB) > 60) ink++; }
    ok(ink >= 8, "a number label sits above the grid line (text pixels: " + ink + ")");
  });
  // ============================================================ defects found by the review (each check fails on the version before the fix)
  await check("F14b", "a recording without any signal says so ('no signal tracks'), not 'tick a signal on the left'", async () => {
    const raw0 = structuredClone(raw); raw0.session.tracks = []; raw0.tracks = {};
    cur = await mountAll(raw0, { visible: [], lanes: false });
    tr().flush();
    ok(tr().canvas.getAttribute("aria-label") === "This recording has no signal tracks", "a screen reader hears it: " + tr().canvas.getAttribute("aria-label"));
    const bg0 = rgbOf(cssVar(tr().root, "--gw-surface")); let ink = 0;
    for (let x = tr().canvas.getBoundingClientRect().width / 2 - 200; x < tr().canvas.getBoundingClientRect().width / 2 + 200; x += 2) for (let y = T.LAYOUT.axisH + 30; y < T.LAYOUT.axisH + 50; y += 2) if (dist(tr().pixel(x, y).slice(0, 3), bg0) > 60) ink++;
    ok(ink > 30, "the plot area has the sentence (text pixels: " + ink + ")");
    cur = await mountAll(raw, { visible: [], lanes: false }); tr().flush();
    ok(tr().canvas.getAttribute("aria-label") === "No signal tracks are switched on", "with signals that are only switched off the old sentence stays");
  });

  await check("F14c", "units: 'degC' is written as the degree sign and C in the header and in its tooltip", async () => {
    cur = await mountAll(raw, { visible: ["emp_hr_bpm", "atmo_temp_c"] }); tr().flush();
    const head = tr().heads.querySelector('.gw-head[data-id="atmo_temp_c"]');
    ok(head.querySelector(".gw-unit").textContent === "°C", "unit in the header: " + head.querySelector(".gw-unit").textContent);
    head.dispatchEvent(new PointerEvent("pointerenter", { bubbles: false, clientX: 20, clientY: 20 }));
    ok(tr().tip.textContent.includes("(°C)") && !tr().tip.textContent.includes("degC"), "tooltip: " + tr().tip.textContent);
    head.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false }));
    const bpm = tr().heads.querySelector('.gw-head[data-id="emp_hr_bpm"] .gw-unit').textContent; ok(bpm === "bpm", "other units are left as they are: " + bpm);
    const c = tr().canvas.getBoundingClientRect();
    tr().canvas.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: c.left + 300, clientY: c.top + T.LAYOUT.axisH + 10, pointerType: "mouse" }));
    ok(tr().tip.textContent.includes("°C") && !tr().tip.textContent.includes("degC"), "hover values: " + tr().tip.textContent);
  });

  await check("F14d", "a header that is scrolled partly under the time axis is hidden (no slivers of its label and button below the caption)", async () => {
    const raw4 = structuredClone(raw), base0 = raw4.session.tracks.find((q) => q.id === "emp_steps");
    for (let i = 0; i < 6; i++) { const id = "extra_" + i; raw4.session.tracks.push({ ...base0, id, label: "Extra signal " + i }); raw4.tracks[id] = { t_ms: raw.tracks.emp_steps.t_ms, v: raw.tracks.emp_steps.v.map((x) => x + i * 3) }; }
    cur = await mountAll(raw4, { visible: raw4.session.tracks.map((t) => t.id), lanes: false, trackH: 260 });
    const g = tr().geometry(), heads = [...tr().heads.querySelectorAll(".gw-head")];
    ok(heads.length >= 7 && tr().scroller.scrollHeight > tr().scroller.clientHeight, "set-up: the tracks scroll");
    const vis = () => heads.map((h) => getComputedStyle(h).visibility);
    tr().scroller.scrollTop = 0; tr().flush(); ok(vis().every((v) => v === "visible"), "nothing is hidden at the top");
    tr().scroller.scrollTop = Math.round(g.rowH * 0.5); tr().flush(); ok(vis()[0] === "hidden" && vis()[1] === "visible", "half a row down: the first header is hidden: " + vis().slice(0, 3));
    tr().scroller.scrollTop = g.rowH; tr().flush(); ok(vis()[0] === "hidden" && vis()[1] === "visible", "exactly one row down: the first is gone, the second fully shown: " + vis().slice(0, 3));
    tr().scroller.scrollTop = Math.round(g.rowH * 1.5); tr().flush(); ok(vis()[0] === "hidden" && vis()[1] === "hidden" && vis()[2] === "visible", "one and a half rows: two hidden: " + vis().slice(0, 4));
    tr().scroller.scrollTop = 0; tr().flush(); ok(vis().every((v) => v === "visible"), "back at the top everything shows again");
  });

  await check("F16", "the time axis names the zone where the clocks change and the date where a new day starts", async () => {
    const { makeFmt } = await import("../js/transport.js");
    const at = (iso) => String(BigInt(Date.parse(iso)) * 1000000n);
    const axisFor = async (iso) => {
      const rawD = structuredClone(raw); rawD.session.t0_ns = at(iso); rawD.session.t0_iso = iso;
      cur = await mountAll(rawD, { visible: ["emp_hr_bpm"], lanes: false, mutate: (ctx) => { ctx.fmt = makeFmt(ctx.session); } });
      cur.ctx.view.set(0, raw.session.duration_ms); tr().flush();
      return tr().axis().local.map((k) => k.label);
    };
    const back = await axisFor("2026-10-25T00:59:30.000Z");              // 02:59:30 CEST ... the clocks go back at 03:00:00 CEST to 02:00:00 CET
    ok(back.some((l) => l === "02:00:00 CET") && back.filter((l) => /CE?S?T/.test(l)).length === 1, "the repeated hour is marked once, with its zone: " + back.join(" | "));
    const before = back.slice(0, back.indexOf("02:00:00 CET"));
    ok(before.length >= 2 && before.every((l) => /^02:59:\d\d$/.test(l)), "the ticks before the change are plain: " + before);
    const fwd = await axisFor("2026-03-29T00:59:30.000Z");               // 01:59:30 CET ... the clocks go forward at 02:00:00 CET to 03:00:00 CEST
    ok(fwd.some((l) => l === "03:00:00 CEST"), "the jump forward is marked: " + fwd.join(" | "));
    const mid = await axisFor("2026-05-28T21:59:30.000Z");               // 23:59:30 CEST ... midnight
    ok(mid.some((l) => /^00:00:00 29 May$/.test(l)) && mid.filter((l) => /May/.test(l)).length === 1, "the new day is marked with its date: " + mid.join(" | "));
    const plain = await axisFor("2026-05-28T20:26:40.000Z");
    ok(plain.every((l) => /^\d\d:\d\d:\d\d$/.test(l)), "an ordinary stretch has no marks: " + plain.join(" | "));
  });
  await check("T21", "destroy removes the DOM and the listeners (no draw after destroy, no errors)", async () => {
    cur = await mountAll(raw, { visible: ["emp_hr_bpm"] });
    const k = cur.ctx.clock, v = cur.ctx.view, host = $("tracks-host");
    cur.tracks.destroy(); cur.tracks = null;
    ok(host.children.length === 0, "DOM removed");
    k.seek(1000); v.set(1000, 20000); cur.ctx.bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: ["emp_hr_bpm", "emp_steps"] } }));
    await nextFrame(); ok(host.children.length === 0, "still nothing after events");
  });
}

// ================================================================== LANE CHECKS
async function laneChecks(raw) {
  const A = await import("../js/annotations.js");
  const L = await import("../js/lanes.js");
  let cur = await mountAll(raw, { api: fakeApi({ items: structuredClone(raw.annotations.items), revision: 0 }) });
  const lv = () => cur.lanes.probe, view = () => cur.ctx.view;
  const laneRaw = (id) => raw.lanes[id];

  await check("L01", "one row per lane with label and count; the checkbox hides and shows the lane", async () => {
    const rows = [...lv().root.querySelectorAll(".gw-lane[data-id]")];
    ok(rows.map((r) => r.dataset.id).join() === raw.session.lanes.map((l) => l.id).join(), "rows follow the session: " + rows.map((r) => r.dataset.id));
    for (const m of raw.session.lanes) {
      const r = lv().root.querySelector(`.gw-lane[data-id="${m.id}"]`);
      ok(r.querySelector(".gw-lane-name").textContent === m.label && r.querySelector(".gw-lane-count").textContent === String(m.n), "label and count of " + m.id);
    }
    const row = lv().root.querySelector('.gw-lane[data-id="blinks"]'), box = row.querySelector("input[type=checkbox]"), h0 = row.getBoundingClientRect().height;
    ok(box.checked && h0 === T.LAYOUT.laneH, "lane height " + h0);
    box.click(); await settle();
    ok(row.classList.contains("is-off") && row.getBoundingClientRect().height < h0 && getComputedStyle(row.querySelector("canvas")).display === "none", "unchecked: collapsed and hidden");
    box.click(); await settle(); lv().flush();
    ok(!row.classList.contains("is-off") && row.getBoundingClientRect().height === h0, "checked again");
  });
  await check("L02", "lane plots line up exactly with the plot of the tracks", () => {
    const a = cur.tracks.probe.canvas.getBoundingClientRect();
    for (const l of lv().lanes) { const b = l.plot.getBoundingClientRect(); near(b.left, a.left, 1, "left edge of " + l.id); near(b.width, a.width, 1.5, "width of " + l.id); }
    const ap = cur.lanes.annotations.probe.plot.getBoundingClientRect(); near(ap.left, a.left, 1, "annotation lane left"); near(ap.width, a.width, 1.5, "annotation lane width");
  });
  await check("L03", "an interval is drawn where its times say (inside = lane colour, gap = background), in the window only", () => {
    view().set(20000, 30000); lv().flush();
    const l = lv().lane("fixations"), r = l.plot.getBoundingClientRect(), lr = laneRaw("fixations");
    const x = (t) => ((t - 20000) / 10000) * r.width;
    const col = seriesRgb(lv().root, 0), bg = rgbOf(cssVar(lv().root, "--gw-surface"));
    let tested = 0;
    for (let i = 1; i < lr.t0_ms.length - 1 && tested < 6; i++) {
      const a = lr.t0_ms[i], b = lr.t1_ms[i];
      if (a < 20500 || b > 29500 || x(b) - x(a) < 8) continue;
      const mid = lv().pixel(l, (x(a) + x(b)) / 2, 10).slice(0, 3);
      ok(dist(mid, col) < 25, `inside fixation ${i}: ${mid} vs ${col}`);
      const prevEnd = lr.t1_ms[i - 1];
      if (x(a) - x(prevEnd) >= 4) { const gap = lv().pixel(l, (x(a) + x(prevEnd)) / 2, 10).slice(0, 3); ok(dist(gap, bg) < 12, `gap before fixation ${i}: ${gap}`); }
      tested++;
    }
    ok(tested >= 4, "enough fixations tested: " + tested);
    const above = lv().pixel(l, 100, 1).slice(0, 3); ok(dist(above, bg) < 12, "the top pixel row of the lane stays empty " + above);
    view().set(0, raw.session.duration_ms);
  });
  await check("L04", "thousands of intervals: fast, empty stretches stay empty, zero-length events stay visible", async () => {
    const n = 8000, t0 = [], t1 = [];
    for (let i = 0; i < n; i++) { const a = i < n / 2 ? i * 100 : 900000 + i * 100; t0.push(a); t1.push(a + 60); }     // 6.7 min of data, a 15 min hole, 6.7 min of data
    const raw5 = structuredClone(raw);
    raw5.session.duration_ms = 1800000; raw5.session.walk = null;
    raw5.session.lanes = [{ id: "fixations", group: "Eye tracker", label: "Fixations", n }, { id: "events", group: "Eye tracker", label: "Recording events", n: 3 }];
    raw5.lanes = { fixations: { t0_ms: t0, t1_ms: t1, extra: {} }, events: { t0_ms: [100000, 900000, 1500000], t1_ms: [100000, 900000, 1500000], extra: {} } };
    raw5.session.tracks = []; raw5.tracks = {};
    cur = await mountAll(raw5, { api: fakeApi() });
    const l = lv().lane("fixations"), ev = lv().lane("events"), r = l.plot.getBoundingClientRect();
    const t00 = performance.now();
    for (let i = 0; i < 5; i++) { cur.ctx.view.set(i * 500, 1800000 - i * 500); lv().flush(); }
    const ms = (performance.now() - t00) / 5; measurements.lane_redraw_ms_8000_intervals = +ms.toFixed(1); ok(ms < 80, "redraw took " + ms.toFixed(0) + " ms");
    cur.ctx.view.set(0, 1800000); lv().flush();
    const bg = rgbOf(cssVar(lv().root, "--gw-surface")), x = (t) => (t / 1800000) * r.width;
    const solid = lv().pixel(l, x(200000), 10).slice(0, 3); ok(dist(solid, bg) > 50, "inside the first dense stretch the lane is painted: " + solid);
    const hole = lv().pixel(l, x(750000), 10).slice(0, 3); ok(dist(hole, bg) < 12, "the hole is empty: " + hole);
    for (const t of [100000, 900000, 1500000]) {
      let hit = false; for (let dx = -2; dx <= 2; dx++) if (dist(lv().pixel(ev, x(t) + dx, 10).slice(0, 3), bg) > 40) hit = true;
      ok(hit, "a zero-length event at " + t + " ms is visible although it is much narrower than a pixel");
    }
  });
  await check("L05", "hover on an interval shows its duration, for fixations the pixel position; between intervals nothing", async () => {
    cur = await mountAll(raw, { api: fakeApi() });
    view().set(20000, 30000); lv().flush();
    const l = lv().lane("fixations"), r = l.plot.getBoundingClientRect(), lr = laneRaw("fixations"), ex = lr.extra;
    const k = lr.t0_ms.findIndex((t, i) => t > 22000 && lr.t1_ms[i] < 28000), tm = (lr.t0_ms[k] + lr.t1_ms[k]) / 2;
    ptr("pointermove", l.plot, r.left + ((tm - 20000) / 10000) * r.width, r.top + 8, { buttons: 0 });
    ok(!lv().tip.hidden, "tooltip shown");
    const txt = lv().tip.textContent;
    ok(txt.includes(`${Math.round(lr.t1_ms[k] - lr.t0_ms[k])} ms`), `duration in "${txt}"`);
    ok(txt.includes(`x ${Math.round(ex.x_px[k])} px, y ${Math.round(ex.y_px[k])} px`), `pixel position in "${txt}"`);
    ok(txt.includes(`${k + 1} of ${lr.t0_ms.length}`), "index in the tooltip");
    lv().flush(); ok(!lv().guide.hidden, "a guide line follows the pointer");
    const kg = lr.t0_ms.findIndex((t, i) => i > 0 && t > 22000 && t - lr.t1_ms[i - 1] >= 30), gap = (lr.t0_ms[kg] + lr.t1_ms[kg - 1]) / 2;
    ok(kg > 0, "test data: a gap of at least 30 ms between two fixations");
    view().set(gap - 1000, gap + 1000); lv().flush();                                                          // 2 s window: the pointer tolerance (3 px) is then about 8 ms
    const r2 = l.plot.getBoundingClientRect();
    ptr("pointermove", l.plot, r2.left + r2.width / 2, r2.top + 8, { buttons: 0 }); ok(lv().tip.hidden, "no tooltip in the gap between two fixations");
    view().set(20000, 30000); lv().flush();
    const s = lv().lane("saccades"), sr = laneRaw("saccades"), ks = sr.t0_ms.findIndex((t) => t > 24000), tms = (sr.t0_ms[ks] + sr.t1_ms[ks]) / 2;
    ptr("pointermove", s.plot, r.left + ((tms - 20000) / 10000) * r.width, r.top + 30, { buttons: 0 });
    ok(!lv().tip.hidden && /Amplitude: \d+\.\d deg/.test(lv().tip.textContent), "saccade tooltip: " + lv().tip.textContent);
    s.plot.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false })); lv().flush(); ok(lv().tip.hidden && lv().guide.hidden, "hidden after the pointer leaves");
  });
  await check("L06", "click and drag in a lane seek; the playhead line follows the clock and hides outside the window", async () => {
    view().set(0, raw.session.duration_ms); lv().flush();
    const l = lv().lane("blinks"), r = l.plot.getBoundingClientRect(), k = cur.ctx.clock;
    ptr("pointerdown", l.plot, r.left + 400, r.top + 8); ptr("pointerup", l.plot, r.left + 400, r.top + 8);
    near(k.t, (400 / r.width) * raw.session.duration_ms, 1, "click seeks"); lv().flush();
    const ph = lv().playhead.getBoundingClientRect(); near(ph.left + 1, r.left + 400, 1.5, "playhead line is at the clock time"); ok(!lv().playhead.hidden, "visible");
    near(ph.width, 2, 0.1, "two pixels wide");
    ptr("pointerdown", l.plot, r.left + 100, r.top + 8); ptr("pointermove", l.plot, r.left + 300, r.top + 8); ptr("pointerup", l.plot, r.left + 300, r.top + 8);
    near(k.t, (300 / r.width) * raw.session.duration_ms, 1, "drag ends where the pointer is");
    view().set(60000, 80000); lv().flush(); ok(lv().playhead.hidden, "hidden when the clock time is outside the window");
    k.seek(70000); lv().flush(); ok(!lv().playhead.hidden, "back when inside");
    const m = getComputedStyle(lv().playhead).backgroundColor.match(/\d+/g).map(Number); ok(m[0] > 170 && m[1] < 90, "red: " + m);
    view().set(0, raw.session.duration_ms);
  });
  await check("L07", "the wheel zooms the lanes too (shared gestures), the page does not scroll", () => {
    const l = lv().lane("fixations"), r = l.plot.getBoundingClientRect(), v = view();
    v.set(0, raw.session.duration_ms);
    const e = wheel(l.plot, r.left + r.width / 2, r.top + 5, -200); ok(e.defaultPrevented && v.t1 - v.t0 < raw.session.duration_ms, "zoomed, event cancelled");
    l.plot.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: r.left + 50, clientY: r.top + 5 })); ok(v.t0 === 0 && v.t1 === raw.session.duration_ms, "double click resets");
  });
  await check("L08", "a time span chosen elsewhere (bus 'select') is shown across the lanes", async () => {
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 30000, t1_ms: 45000, source: "tracks" } })); lv().flush();
    const band = lv().root.querySelector(".gw-lanes-sel"), r = lv().lane("fixations").plot.getBoundingClientRect(), b = band.getBoundingClientRect();
    ok(!band.hidden, "visible"); near(b.left, r.left + (30000 / raw.session.duration_ms) * r.width, 1.5, "left edge"); near(b.width, (15000 / raw.session.duration_ms) * r.width, 2.5, "width");
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: null, t1_ms: null, source: "tracks" } })); lv().flush(); ok(band.hidden, "cleared");
  });
  await check("L09", "lane maths: unsorted and overlapping intervals are found; coverage never loses a narrow interval", () => {
    const meta = { id: "x", label: "x" };
    const lane = L.makeLane(meta, { t0_ms: Float64Array.from([500, 0, 100, 300]), t1_ms: Float64Array.from([600, 1000, 150, 350]), extra: {} }, 0);
    ok(Array.from(lane.t0).join() === "0,100,300,500" && Array.from(lane.src).join() === "1,2,3,0", "sorted with the original index kept");
    ok(L.findInterval(lane, 120, 0) === 1, "inside overlapping intervals finds the latest start");
    ok(lane.t0[L.findInterval(lane, 550, 0)] === 500, "found by time");
    ok(L.findInterval(lane, 2000, 10) === -1, "nothing far away");
    const one = L.makeLane(meta, { t0_ms: Float64Array.from([10, 500]), t1_ms: Float64Array.from([20, 505]), extra: {} }, 0);
    ok(L.findInterval(one, 300, 50) === -1 && L.findInterval(one, 480, 25) === 1 && L.findInterval(one, 25, 6) === 0, "tolerance in time");
    const cov = L.laneCoverage(one, 0, 1000, 100);
    ok(cov[1] > 0.99 && cov[49] + cov[50] > 0.99 && cov[30] === 0, "coverage: wide interval full, 5 ms interval widened to one pixel, empty stays 0: " + [cov[1], cov[49], cov[50], cov[30]]);
    const ev = L.makeLane(meta, { t0_ms: Float64Array.from([500]), t1_ms: Float64Array.from([500]), extra: {} }, 0);
    const c2 = L.laneCoverage(ev, 0, 1000, 100); ok(c2[49] + c2[50] >= 1.99 && ev.points, "a zero-length event covers two pixels");
    ok(L.laneCoverage(one, 2000, 3000, 100).every((x) => x === 0), "nothing in a window without data");
    const part = L.laneCoverage(one, 15, 1015, 100); ok(part[0] > 0.45, "an interval that starts before the window but reaches into it is drawn: " + part[0]);
  });
  await check("L10", "destroy removes everything the lanes added", async () => {
    cur = await mountAll(raw, { api: fakeApi() });
    cur.lanes.destroy(); cur.lanes = null;
    ok($("lanes-host").children.length === 0, "DOM removed");
    cur.ctx.clock.seek(5000); cur.ctx.view.set(1000, 20000); await settle(); ok($("lanes-host").children.length === 0, "nothing comes back");
  });
}

// ================================================================== ANNOTATION CHECKS
async function annotationChecks(raw) {
  const A = await import("../js/annotations.js");
  const base2 = () => [item("a1", 20000, 26000, "crosses a square"), item("a2", 41000, null, "looks at a thermometer", "made up")];
  localStorage.removeItem("gazewake.labelpresets");
  async function start(api, extra = {}) {
    const c = await mountAll(raw, { api, ...extra });
    await until(() => c.lanes.annotations.store.loaded, 3000, "annotations to load"); await settle();
    return c;
  }
  let cur, api, st, ann;
  const reset = async (o = {}) => { api = fakeApi({ items: base2(), ...o }); cur = await start(api); ann = cur.lanes.annotations; st = ann.store; cur.ctx.view.set(0, raw.session.duration_ms); await settle(); };
  const saved = () => until(() => !st.state().dirty && !st.state().saving && st.state().status.state === "saved", 3000, "the save to finish");

  await check("A01", "annotations are loaded from the server, shown in the lane, announced on the bus", async () => {
    await reset();
    ok(api.log.gets === 1, "one GET");
    const ch = eventsOf(cur, "annotations:changed"); ok(ch.length >= 1 && ch[ch.length - 1].detail.items.length === 2, "bus 'annotations:changed' with the 2 items");
    ok(ann.probe.plot.querySelectorAll(".gw-ann").length === 2, "two blocks");
    const e1 = itemEl(ann, "a1"), r = ann.probe.plot.getBoundingClientRect();
    near(e1.getBoundingClientRect().left, xAtTime(ann.probe.plot, cur.ctx.view, 20000), 1.5, "left edge of the interval at its start time");
    near(e1.getBoundingClientRect().width, ((26000 - 20000) / raw.session.duration_ms) * r.width, 1.5, "width of the interval");
    ok(e1.textContent.includes("crosses a square") && itemEl(ann, "a2").classList.contains("gw-ann-point"), "label text, point vs interval");
    ok(ann.probe.statusText.textContent === "saved" && ann.probe.head.querySelector(".gw-ann-count").textContent === "2", "status 'saved', count 2");
  });
  await check("A02", "A adds a point at the playhead; the save waits 400 ms, sends the revision, then says 'saved'", async () => {
    await reset();
    cur.ctx.clock.seek(12345);
    const n0 = cur.ctx.events.length, t0 = performance.now();
    const e = key("a"); ok(e.defaultPrevented, "the key is taken");
    const it = st.items().find((a) => a.t0_ms === 12345); ok(it && it.t1_ms === null && it.lane === "Annotation" && it.label === "" && typeof it.created === "string", "new point at the playhead: " + JSON.stringify(it));
    ok(eventsOf(cur, "annotations:changed", n0).length === 1 && eventsOf(cur, "annotations:changed", n0)[0].detail.items.length === 3, "bus 'annotations:changed' once with 3 items");
    ok(st.selectedId === it.id && eventsOf(cur, "select", n0).some((x) => x.detail.t0_ms === 12345), "the new annotation is selected and announced");
    await settle(); ok(ann.probe.statusText.textContent === "saving...", "status shows 'saving...' straight away: " + ann.probe.statusText.textContent);
    await sleep(200); ok(api.log.puts.length === 0, "nothing is sent within the first 200 ms (debounce)");
    await until(() => api.log.puts.length === 1, 2000, "the PUT");
    const waited = api.log.puts[0].at - t0; ok(waited >= 380 && waited < 900, "the PUT came after the debounce time: " + waited.toFixed(0) + " ms");
    ok(api.log.puts[0].body.revision === 0 && api.log.puts[0].body.items.length === 3, "revision 0 and 3 items sent");
    await saved(); ok(st.state().revision === 1 && ann.probe.statusText.textContent === "saved", "saved, revision 1");
    ok(itemEl(ann, it.id) && itemEl(ann, it.id).classList.contains("is-selected"), "the block is drawn and marked selected");
  });
  await check("A03", "Shift+A makes an interval; a time span chosen elsewhere is used by A once", async () => {
    await reset();
    cur.ctx.clock.seek(30000); key("A", { shiftKey: true });
    let it = st.items().find((a) => a.t0_ms === 30000); ok(it && it.t1_ms === 33000, "interval of 3 s at the playhead: " + JSON.stringify(it));
    await sleep(100); st.select(null);
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 50000, t1_ms: 58000, source: "tracks" } }));
    cur.ctx.clock.seek(10000); key("a");
    it = st.items().find((a) => a.t0_ms === 50000); ok(it && it.t1_ms === 58000, "the selected span became the interval");
    await sleep(100); cur.ctx.clock.seek(11000); key("a");
    ok(st.items().some((a) => a.t0_ms === 11000 && a.t1_ms === null), "the span is used up: the next A is a point at the playhead");
    cur.ctx.clock.seek(duration(raw) - 500); await sleep(100); st.select(null); key("A", { shiftKey: true });
    const last = st.items().find((a) => a.t0_ms > duration(raw) - 3100 && a.t1_ms !== null);
    ok(last && last.t1_ms <= duration(raw) && last.t1_ms - last.t0_ms >= 2900, "near the end the interval is kept inside the recording: " + JSON.stringify(last));
    await saved();
  });
  await check("A04", "the same add request arriving twice at once (key and bus) counts once; later requests count again", async () => {
    await reset();
    cur.ctx.clock.seek(15000);
    cur.ctx.bus.dispatchEvent(new CustomEvent("annotation:add", { detail: {} })); key("a");
    ok(st.items().filter((a) => a.t0_ms === 15000).length === 1, "one annotation, not two");
    await sleep(150); key("a");
    ok(st.items().filter((a) => a.t0_ms === 15000).length === 2, "a deliberate second press counts");
    cur.ctx.bus.dispatchEvent(new CustomEvent("annotation:add", { detail: { t0_ms: 70000, t1_ms: 72000, label: "from bus" } }));
    ok(st.items().some((a) => a.t0_ms === 70000 && a.t1_ms === 72000 && a.label === "from bus"), "bus request with explicit times and label");
    await saved();
  });
  await check("A05", "dragging on empty space of the lane makes an interval; a click there seeks and deselects", async () => {
    await reset();
    const plot = ann.probe.plot, v = cur.ctx.view, r = plot.getBoundingClientRect(), per = (v.t1 - v.t0) / r.width;
    const x1 = xAtTime(plot, v, 60000), x2 = xAtTime(plot, v, 70000), y = r.top + 40;
    ptr("pointerdown", plot, x1, y); ptr("pointermove", plot, x1 + 20, y); ok(!ann.probe.rubber.hidden, "a band shows while dragging"); ptr("pointermove", plot, x2, y); ptr("pointerup", plot, x2, y);
    ok(ann.probe.rubber.hidden, "band gone");
    const it = st.items().find((a) => a.t1_ms !== null && a.t0_ms > 55000);
    ok(it, "an interval was made"); near(it.t0_ms, 60000, per * 1.5, "start from the pointer"); near(it.t1_ms, 70000, per * 1.5, "end from the pointer");
    ok(st.selectedId === it.id, "it is selected");
    const n = st.items().length;
    ptr("pointerdown", plot, xAtTime(plot, v, 80000), y); ptr("pointerup", plot, xAtTime(plot, v, 80000), y);
    ok(st.items().length === n && st.selectedId === null, "a click makes nothing and deselects"); near(cur.ctx.clock.t, 80000, 100, "and seeks");
    ptr("pointerdown", plot, x2, y); ptr("pointermove", plot, x1, y); ptr("pointerup", plot, x1, y);
    const back = st.items().filter((a) => a.t1_ms !== null && a.t0_ms > 55000); ok(back.length === 2 && back.every((a) => a.t1_ms >= a.t0_ms), "dragging leftwards still gives start <= end");
    await saved();
  });
  await check("A06", "click selects (bus 'select'), Delete removes, Ctrl+Z brings it back, Ctrl+Y removes it again", async () => {
    await reset();
    const plot = ann.probe.plot, n0 = cur.ctx.events.length, e1 = itemEl(ann, "a1"), r = e1.getBoundingClientRect();
    ptr("pointerdown", e1, r.left + r.width / 2, r.top + 8); ptr("pointerup", plot, r.left + r.width / 2, r.top + 8);
    ok(st.selectedId === "a1", "selected"); const sel = eventsOf(cur, "select", n0); ok(sel.length === 1 && sel[0].detail.t0_ms === 20000 && sel[0].detail.t1_ms === 26000, "bus 'select' with the span of the annotation");
    ok(cur.tracks.probe.selection() && cur.tracks.probe.selection().t0 === 20000, "the tracks show it as highlighted span");
    await settle(); ok(itemEl(ann, "a1").classList.contains("is-selected"), "drawn as selected");
    const e = key("Delete"); ok(e.defaultPrevented && st.get("a1") === null && st.items().length === 1, "Delete removes the selected annotation");
    ok(st.selectedId === null && eventsOf(cur, "annotations:changed", n0).pop().detail.items.length === 1, "selection cleared, bus told");
    key("Delete"); ok(st.items().length === 1, "Delete without a selection does nothing");
    await saved(); ok(api.st.items.length === 1, "the delete reached the server"); const puts0 = api.log.puts.length;
    key("z", { ctrlKey: true }); ok(st.get("a1") && st.items().length === 2, "Ctrl+Z restores it");
    await until(() => api.log.puts.length === puts0 + 1, 2000, "a new save after the undo"); await saved(); ok(api.st.items.some((a) => a.id === "a1"), "the restored annotation is back on the server");
    key("y", { ctrlKey: true }); ok(st.get("a1") === null, "Ctrl+Y removes it again");
    key("z", { ctrlKey: true }); key("z", { ctrlKey: true }); ok(st.items().length === 2 && !st.state().undo, "undo stack is empty after undoing all");
    ok(key("z", { ctrlKey: true }).defaultPrevented, "Ctrl+Z with nothing to undo is harmless");
    key("z", { ctrlKey: true, shiftKey: true }); ok(st.get("a1") === null, "Ctrl+Shift+Z also redoes");
    await saved(); ok(JSON.stringify(api.st.items.map((a) => a.id)) === '["a2"]', "the server has the final state");
  });
  await check("A07", "double-click or Enter opens a small form: label and note can be changed in one undo step; Escape cancels", async () => {
    await reset();
    const e2 = itemEl(ann, "a2"); e2.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: 5, clientY: 5 }));
    const pop = document.querySelector(".gw-pop"); ok(pop, "form opened");
    const iLabel = pop.querySelector("input[type=text]"), iNote = pop.querySelector("textarea");
    ok(iLabel.value === "looks at a thermometer" && iNote.value === "made up" && document.activeElement === iLabel, "fields filled, focus in the label");
    ok(iLabel.maxLength === 200 && iNote.maxLength === 2000, "limits as on the server");
    ok(!key("a", {}, iLabel).defaultPrevented && st.items().length === 2, "shortcut keys are not taken while typing");
    iLabel.value = "reads a thermometer"; iNote.value = "second note";
    pop.querySelector("button.gw-danger").focus(); const tab = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }); pop.dispatchEvent(tab);
    ok(tab.defaultPrevented && document.activeElement === iLabel, "Tab from the last button goes back to the first field");
    pop.requestSubmit();
    ok(!document.querySelector(".gw-pop"), "closed on Save"); ok(st.get("a2").label === "reads a thermometer" && st.get("a2").note === "second note", "both changed");
    key("z", { ctrlKey: true }); ok(st.get("a2").label === "looks at a thermometer" && st.get("a2").note === "made up", "one undo restores both");
    st.select("a2"); const en = key("Enter"); ok(en.defaultPrevented && document.querySelector(".gw-pop"), "Enter on a selected annotation opens the form");
    document.querySelector(".gw-pop input[type=text]").value = "should not stay";
    key("Escape", {}, document.querySelector(".gw-pop input[type=text]")); ok(!document.querySelector(".gw-pop") && st.get("a2").label === "looks at a thermometer", "Escape cancels without a change");
    ann.openEditor("a1"); document.querySelector(".gw-pop button.gw-danger").click();
    ok(st.get("a1") === null && !document.querySelector(".gw-pop"), "Delete inside the form removes the annotation");
    ann.openEditor("a2"); [...document.querySelectorAll(".gw-pop .gw-pop-presets button")][2].click(); ok(document.querySelector(".gw-pop input[type=text]").value === "Crossing", "a label chip fills the label field");
    document.querySelector(".gw-pop").requestSubmit(); ok(st.get("a2").label === "Crossing", "saved with the chip label");
    const plot = ann.probe.plot, n = st.items().length;
    plot.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: xAtTime(plot, cur.ctx.view, 75000), clientY: plot.getBoundingClientRect().top + 40 }));
    ok(st.items().length === n + 1 && document.querySelector(".gw-pop"), "double-click on empty space adds a point and opens its form");
    document.querySelector(".gw-pop button:not(.gw-primary):not(.gw-danger):not(.gw-pop-presets button)").click();
    await saved();
  });
  await check("A08", "moving and resizing by dragging: exact times, one undo step, the bus is told once at the end", async () => {
    await reset();
    const plot = ann.probe.plot, v = cur.ctx.view, r = plot.getBoundingClientRect(), per = (v.t1 - v.t0) / r.width, n0 = cur.ctx.events.length;
    let e1 = itemEl(ann, "a1"), b = e1.getBoundingClientRect();
    ptr("pointerdown", e1, b.left + b.width / 2, b.top + 8); ptr("pointermove", plot, b.left + b.width / 2 + 100, b.top + 8);
    ok(st.get("a1").t0_ms > 20000 && eventsOf(cur, "annotations:changed", n0).length === 0, "the block follows the pointer while no change is announced yet");
    ptr("pointermove", plot, b.left + b.width / 2 + 150, b.top + 8); ptr("pointerup", plot, b.left + b.width / 2 + 150, b.top + 8);
    near(st.get("a1").t0_ms, 20000 + 150 * per, per * 0.6, "moved by the distance"); near(st.get("a1").t1_ms - st.get("a1").t0_ms, 6000, 1e-6, "length kept");
    ok(eventsOf(cur, "annotations:changed", n0).length === 1, "one 'annotations:changed' for the whole drag");
    key("z", { ctrlKey: true }); ok(st.get("a1").t0_ms === 20000 && st.get("a1").t1_ms === 26000, "one undo puts it back");
    await settle(); e1 = itemEl(ann, "a1"); b = e1.getBoundingClientRect();
    ptr("pointerdown", e1, b.left + 2, b.top + 8); ptr("pointermove", plot, b.left + 2 - 60, b.top + 8); ptr("pointerup", plot, b.left + 2 - 60, b.top + 8);
    near(st.get("a1").t0_ms, 20000 - 60 * per, per * 0.6, "left edge dragged"); ok(st.get("a1").t1_ms === 26000, "right edge unchanged");
    await settle(); e1 = itemEl(ann, "a1"); b = e1.getBoundingClientRect();
    ptr("pointerdown", e1, b.right - 2, b.top + 8); ptr("pointermove", plot, b.right - 2 + 90, b.top + 8); ptr("pointerup", plot, b.right - 2 + 90, b.top + 8);
    near(st.get("a1").t1_ms, 26000 + 90 * per, per * 0.6, "right edge dragged");
    await settle(); e1 = itemEl(ann, "a1"); b = e1.getBoundingClientRect();
    ptr("pointerdown", e1, b.right - 2, b.top + 8); ptr("pointermove", plot, b.left - 400, b.top + 8); ptr("pointerup", plot, b.left - 400, b.top + 8);
    ok(st.get("a1").t1_ms > st.get("a1").t0_ms, "the right edge cannot cross the left one");
    await settle(); const e2 = itemEl(ann, "a2"); b = e2.getBoundingClientRect();
    ptr("pointerdown", e2, b.left + 5, b.top + 8); ptr("pointermove", plot, r.right + 500, b.top + 8); ptr("pointerup", plot, r.right + 500, b.top + 8);
    ok(st.get("a2").t0_ms === raw.session.duration_ms && st.get("a2").t1_ms === null, "a point stops at the end of the recording");
    await settle(); ptr("pointerdown", itemEl(ann, "a2"), r.right - 3, r.top + 8); ptr("pointermove", plot, r.left - 500, r.top + 8); ptr("pointerup", plot, r.left - 500, r.top + 8);
    ok(st.get("a2").t0_ms === 0, "and at the start");
    await settle(); const e3 = itemEl(ann, "a1"), b3 = e3.getBoundingClientRect(), c0 = st.state().undo;
    ptr("pointerdown", e3, b3.left + 20, b3.top + 8); ptr("pointermove", plot, b3.left + 21, b3.top + 8); ptr("pointerup", plot, b3.left + 21, b3.top + 8);
    ok(st.state().undo === c0 && st.selectedId === "a1", "a tiny movement is a click: selects, changes nothing");
    await saved();
  });
  await check("A09", "label presets: keys 1-9 relabel the selected annotation or add a labelled point; stored as labels only", async () => {
    await reset();
    localStorage.removeItem("gazewake.labelpresets"); ok(A.loadPresets().join() === A.DEFAULT_PRESETS.join(), "standard labels without storage");
    savePresetsDirect(["Alpha", "Beta", "", "", "", "", "", "", "Omega"]);
    st.select("a1"); key("2"); ok(st.get("a1").label === "Beta", "key 2 relabels the selected annotation");
    key("2"); ok(st.state().undo === 1, "the same label again is no new change");
    st.select(null); cur.ctx.clock.seek(33000); key("9");
    const it = st.items().find((a) => a.t0_ms === 33000); ok(it && it.label === "Omega" && it.t1_ms === null && st.selectedId === null, "with nothing selected key 9 adds a point labelled Omega (and leaves it unselected)");
    const n0 = cur.ctx.events.length, c = st.items().length; key("3"); ok(st.items().length === c && eventsOf(cur, "status", n0).some((x) => x.detail.level === "info" && /Label 3 is empty/.test(x.detail.text)), "an empty preset says so in plain words");
    const stored = JSON.parse(localStorage.getItem("gazewake.labelpresets")); ok(Array.isArray(stored) && stored.every((x) => typeof x === "string") && !JSON.stringify(stored).includes("a1"), "storage holds labels only");
    A.savePresets(["x".repeat(500), "Two"]); ok(A.loadPresets()[0].length === 200 && A.loadPresets().length === 9 && A.loadPresets()[1] === "Two", "presets are cut to 200 characters and padded to 9");
    const b = ann.probe.head.querySelector("button[title^='Edit the labels']"); b.click();
    const pop = document.querySelector(".gw-pop"); ok(pop && pop.querySelectorAll("input[type=text]").length === 9, "the Labels form has 9 fields");
    pop.querySelectorAll("input[type=text]")[0].value = "Sunny"; pop.requestSubmit(); ok(A.loadPresets()[0] === "Sunny" && !document.querySelector(".gw-pop"), "saved from the form");
    b.click(); document.querySelector(".gw-pop button.gw-danger").click(); ok(A.loadPresets().join() === A.DEFAULT_PRESETS.join(), "'Back to the standard labels'");
    await saved();
  });
  await check("A10", "saves are serialised: never two requests at once, changes during a save are sent after it, the last state wins", async () => {
    await reset({ putDelay: 600 });
    st.select("a1");
    for (let i = 0; i < 6; i++) { st.update("a1", { label: "quick " + i }); await sleep(100); }          // changes closer than 400 ms apart: one save for all of them
    await until(() => api.log.puts.length === 1, 2000, "the first PUT");
    ok(api.log.puts[0].body.items.find((a) => a.id === "a1").label === "quick 5" && api.log.puts[0].body.revision === 0, "six quick changes became one PUT with the final state");
    const t0 = performance.now();
    await sleep(50); st.update("a1", { label: "during save 1" });                                           // while the first PUT is still running
    await sleep(100); st.update("a1", { label: "during save 2" });
    await sleep(Math.max(0, 560 - (performance.now() - t0)));                                              // the 400 ms timer has fired by now, the first PUT is still running
    ok(api.log.puts.length === 1 && api.log.inflight === 1, "no second request while the first one runs (" + api.log.puts.length + " sent, " + api.log.inflight + " running)");
    await until(() => !st.state().dirty && !st.state().saving, 5000, "all saves");
    ok(api.log.maxInflight === 1, "at most one PUT in flight, saw " + api.log.maxInflight);
    ok(api.log.puts.length === 2, "the changes made during the save were sent in one more PUT: " + api.log.puts.length);
    api.log.puts.forEach((p, i) => ok(p.body.revision === i, `PUT ${i} used revision ${p.body.revision}`));
    ok(api.log.puts[1].body.items.find((a) => a.id === "a1").label === "during save 2", "the last PUT has the final state");
    ok(api.st.items.find((a) => a.id === "a1").label === "during save 2" && ann.probe.statusText.textContent === "saved", "server and status agree");
  });
  await check("A11", "a conflict (409): the list is reloaded and combined with my change, the user is told in plain words, the combined list is saved with the new revision", async () => {
    await reset();
    api.st.items = [item("other", 5000, 9000, "from another window")]; api.st.revision = 5;       // the other window removed a1 and a2 and added "other"
    const n0 = cur.ctx.events.length, g0 = api.log.gets;
    key("a"); await until(() => api.log.gets > g0, 3000, "the reload");
    await until(() => st.state().status.state === "saved" && st.state().revision === 6, 4000, "the combined list to be saved");
    ok(api.log.puts.length === 2 && api.log.puts[0].body.revision === 0 && api.log.puts[1].body.revision === 5, "the first PUT carried the old revision 0, the second the server's revision 5");
    ok(JSON.stringify(st.items().map((a) => a.id).sort()) === JSON.stringify(["other", st.items().find((a) => a.id !== "other").id].sort()) && st.items().length === 2 && st.items().some((a) => a.t0_ms === 0), "the list has the other window's annotation and my new point (a1 and a2 stay removed): " + JSON.stringify(st.items().map((a) => a.id)));
    ok(api.st.items.length === 2 && st.state().revision === 6, "the server holds the same");
    const w = eventsOf(cur, "status", n0).find((x) => /changed somewhere else/.test(x.detail.text)); ok(w, "the user is told in plain words");
    ok(/kept/.test(w.detail.text) && !/not saved/.test(w.detail.text), "and that nothing was lost: " + w.detail.text);
    ok(st.state().undo === 0, "the history is cleared");
    cur.ctx.clock.seek(2000); await sleep(100); key("a"); await saved();
    ok(api.log.puts.length === 3 && api.log.puts[2].body.revision === 6 && api.st.items.length === 3, "the next change is saved with revision 6");
  });
  await check("A11b", "a failure without any 'conflict' wording is still recognised when the file has a newer revision", async () => {
    await reset();
    api.st.items = [item("other", 5000, 9000, "from another window")]; api.st.revision = 5; api.outcomes.push("plain");
    const n0 = cur.ctx.events.length;
    key("a"); await until(() => st.state().status.state === "saved" && st.state().revision === 6, 5000, "the reload after the plain error");
    ok(st.items().some((a) => a.id === "other") && st.items().length === 2, "the server's list is shown, with my new point");
    ok(eventsOf(cur, "status", n0).some((x) => x.detail.level !== "error" && /changed somewhere else/.test(x.detail.text)), "the user is told");
    ok(!eventsOf(cur, "status", n0).some((x) => x.detail.level === "error"), "and it is not reported as a failed save");
  });
  await check("A11c", "a save whose answer was lost but that did reach the file is not reported as a problem", async () => {
    await reset();
    api.outcomes.push("lost");
    const n0 = cur.ctx.events.length; cur.ctx.clock.seek(7000); key("a");
    await until(() => st.state().status.state === "saved" && st.state().revision === 1, 4000, "the reload after the lost answer");
    ok(st.items().length === 3 && api.st.items.length === 3 && st.items().some((a) => a.t0_ms === 7000), "the new annotation is in the list and on the server");
    ok(eventsOf(cur, "status", n0).length === 0, "no message at all: " + JSON.stringify(eventsOf(cur, "status", n0).map((x) => x.detail.text)));
  });
  await check("A12", "a failed save shows 'could not save: ...', says so on the bus once, keeps the change and retries by itself", async () => {
    api = fakeApi({ items: base2() });
    const ctx = buildCtx(raw, { api }); const st2 = A.createStore(ctx, { debounceMs: 40, retryMs: 150 });
    await until(() => st2.loaded, 2000, "load");
    api.outcomes.push("error", "error");
    st2.add({ t0_ms: 1000, t1_ms: null, label: "x" });
    await until(() => st2.state().status.state === "error", 2000, "the error state");
    ok(/^could not save: /.test(st2.state().status.text), "status text: " + st2.state().status.text);
    ok(ctx.events.filter((e) => e.name === "status" && e.detail.level === "error").length === 1, "one error message");
    await until(() => api.log.puts.length >= 3, 3000, "the retries"); await until(() => st2.state().status.state === "saved", 3000, "saved after retrying");
    ok(api.st.items.length === 3, "the change arrived on the server");
    ok(ctx.events.filter((e) => e.name === "status" && e.detail.level === "error").length === 1, "still only one error message");
    st2.destroy();
  });
  await check("A13", "annotations that could not be loaded cannot be changed (a stale save must not overwrite the file); 'Try again' reloads", async () => {
    api = fakeApi({ items: base2() }); api.failGet = true;
    cur = await mountAll(raw, { api }); ann = cur.lanes.annotations; st = ann.store;
    await until(() => st.state().status.state === "error", 3000, "load error"); await settle();
    ok(/^could not load: /.test(ann.probe.statusText.textContent), "status: " + ann.probe.statusText.textContent);
    const retryBtn = [...ann.probe.head.querySelectorAll("button")].find((b) => b.textContent === "Try again"); ok(retryBtn && !retryBtn.hidden, "'Try again' is visible");
    ok(eventsOf(cur, "status").some((e) => e.detail.level === "error" && /could not be loaded/.test(e.detail.text)), "plain error on the bus");
    ok(key("a").defaultPrevented && st.items().length === 0 && api.log.puts.length === 0, "adding is refused and nothing is sent");
    ok(eventsOf(cur, "status").some((e) => e.detail.level === "warn" && /nothing can be changed/.test(e.detail.text)), "and the user is told why");
    api.failGet = false; retryBtn.click(); await until(() => st.loaded, 2000, "reload"); await settle();
    ok(st.items().length === 2 && retryBtn.hidden, "after 'Try again' the list is there"); cur.ctx.clock.seek(5000); await sleep(100); key("a"); ok(st.items().length === 3, "and adding works"); await saved();
  });
  await check("A14", "export buttons save first, then open the export URLs", async () => {
    await reset({ putDelay: 100 });
    const hrefs = []; const cap = (e) => { const a = e.target.closest && e.target.closest("a[download]"); if (a) { e.preventDefault(); hrefs.push({ href: a.getAttribute("href"), saved: api.st.items.length }); } };
    document.addEventListener("click", cap, true);
    try {
      cur.ctx.clock.seek(3000); key("a");
      const btns = [...ann.probe.head.querySelectorAll(".gw-ann-buttons button")]; ok(btns.map((b) => b.textContent).join() === "Save notes,Save table", "two buttons with plain names");
      ok(btns.every((b) => /spreadsheet/.test(b.title)), "each says in its tooltip that it makes a spreadsheet file");
      btns[0].click(); await until(() => hrefs.length === 1, 3000, "the first download");
      ok(hrefs[0].href === `/t/fake/api/rec/${raw.session.rid}/export/annotations.csv`, "URL " + hrefs[0].href); ok(hrefs[0].saved === 3, "the new annotation was saved before the export opened");
      btns[1].click(); await until(() => hrefs.length === 2, 3000, "the second download"); ok(hrefs[1].href === `/t/fake/api/rec/${raw.session.rid}/export/table.csv`, "URL " + hrefs[1].href);
    } finally { document.removeEventListener("click", cap, true); }
  });
  await check("A15", "validation mirrors the server: label 200, note 2000, lane 60, end after start", () => {
    const good = item("x", 1, 2); ok(A.validateItem(good) === null && A.validateItem({ ...good, t1_ms: null }) === null, "good items");
    ok(A.validateItem({ ...good, label: "a".repeat(200) }) === null && /200/.test(A.validateItem({ ...good, label: "a".repeat(201) })), "label");
    ok(A.validateItem({ ...good, note: "a".repeat(2000) }) === null && /2000/.test(A.validateItem({ ...good, note: "a".repeat(2001) })), "note");
    ok(A.validateItem({ ...good, lane: "a".repeat(60) }) === null && /60/.test(A.validateItem({ ...good, lane: "a".repeat(61) })), "lane");
    ok(/before the start/.test(A.validateItem({ ...good, t0_ms: 5, t1_ms: 4 })) && A.validateItem({ ...good, t0_ms: 5, t1_ms: 5 }) === null, "end before start");
    ok(A.validateItem({ ...good, t0_ms: NaN }) && A.validateItem({ ...good, t1_ms: undefined }) && A.validateItem({ ...good, id: "" }) && A.validateItem({ ...good, id: "i".repeat(41) }) && A.validateItem(null), "other mistakes");
  });
  await check("A16", "the store cleans what it is given: long text is cut, times are kept inside the recording and in order", async () => {
    await reset();
    const it = st.add({ t0_ms: 90000 + 5000, t1_ms: -50, label: "x".repeat(300), note: "n".repeat(3000), lane: "L".repeat(100) });
    ok(it.label.length === 200 && it.note.length === 2000 && it.lane.length === 60, "texts cut to the limits");
    ok(it.t0_ms === 0 && it.t1_ms === raw.session.duration_ms, "times clamped and put in order: " + it.t0_ms + ".." + it.t1_ms);
    ok(st.update("nope", { label: "x" }) === null && st.remove("nope") === false, "unknown ids are ignored");
    await saved(); ok(api.st.items.every((a) => A.validateItem(a) === null), "everything on the server passes the validation");
  });
  await check("A17", "a click elsewhere (bus 'select' without a span) deselects; Escape deselects", async () => {
    await reset();
    st.select("a2"); cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: null, t1_ms: null, source: "tracks" } }));
    ok(st.selectedId === null && st.items().length === 2, "deselected");
    st.select("a1"); key("Escape"); ok(st.selectedId === null, "Escape deselects");
  });
  await check("A18", "real server: a key press is saved to the server (JSON content type, origin check) and can be read back", async () => {
    const real = makeApi(); const before = await real.getJson(`api/rec/${raw.session.rid}/annotations`);
    cur = await mountAll(raw, {}); ann = cur.lanes.annotations; st = ann.store;
    await until(() => st.loaded, 3000, "load"); ok(st.items().length === before.items.length, "loaded the server's items");
    cur.ctx.clock.seek(61000); key("a");
    await until(() => !st.state().dirty && !st.state().saving && st.state().status.state === "saved", 4000, "saved");
    const after = await real.getJson(`api/rec/${raw.session.rid}/annotations`);
    ok(after.revision === before.revision + 1 && after.items.some((a) => a.t0_ms === 61000), `server has revision ${after.revision} and the new item`);
    ok(after.items.every((a) => typeof a.id === "string" && typeof a.lane === "string" && typeof a.label === "string" && Number.isFinite(a.t0_ms) && (a.t1_ms === null || Number.isFinite(a.t1_ms)) && typeof a.note === "string" && typeof a.created === "string"), "items have the contract's shape");
    key("Delete"); await until(() => !st.state().dirty && !st.state().saving, 4000, "second save");
    const end = await real.getJson(`api/rec/${raw.session.rid}/annotations`); ok(end.items.length === before.items.length && end.revision === before.revision + 2, "the delete was saved too");
  });
  await check("A19", "destroy: no key handling, no popups, no timers left behind", async () => {
    await reset({ putDelay: 10 });
    key("a"); await saved(); ann.openEditor("a1");
    const puts = api.log.puts.length; cur.lanes.destroy(); cur.lanes = null;
    ok(!document.querySelector(".gw-pop") && $("lanes-host").children.length === 0, "popup and DOM removed");
    key("a"); key("Delete"); await sleep(600); ok(api.log.puts.length === puts && st.items().length === 3, "keys do nothing and nothing is sent after destroy");
  });

  // ============================================================ defects found by the review (each check fails on the version before the fix)
  const capturedDownloads = () => {
    const seen = [];
    const cap = (e) => { const a = e.target.closest && e.target.closest("a[download]"); if (a) { e.preventDefault(); seen.push({ href: a.getAttribute("href"), name: a.getAttribute("download") }); } };
    document.addEventListener("click", cap, true);
    return { seen, stop: () => document.removeEventListener("click", cap, true) };
  };
  const popupCount = () => document.querySelectorAll(".gw-pop").length;

  await check("F02", "an annotation block reached with the Tab key is selected; Enter and Space open its form, Delete removes it; Space does not leak to the video", async () => {
    await reset();
    const e1 = itemEl(ann, "a1"), e2 = itemEl(ann, "a2");
    ok(e1.tabIndex === 0 && e1.getAttribute("role") === "button", "a block is a focusable button");
    e2.focus(); ok(document.activeElement === e2 && st.selectedId === "a2", "focusing a block selects it (selected: " + st.selectedId + ")");
    e1.focus(); ok(st.selectedId === "a1", "moving the focus moves the selection");
    const leaked = []; const spy = (ev) => leaked.push(ev.key); document.addEventListener("keydown", spy);
    try {
      const sp = key(" ", {}, e1); ok(sp.defaultPrevented && popupCount() === 1, "Space opens the form"); ok(!leaked.length, "and the key does not reach the rest of the page (it would start the video): " + leaked);
      key("Escape", {}, document.querySelector(".gw-pop input[type=text]")); ok(popupCount() === 0, "Escape closes the form");
      const en = key("Enter", {}, e1); ok(en.defaultPrevented && popupCount() === 1 && !leaked.length, "Enter opens the form too");
      key("Enter", { repeat: true }, e1); ok(popupCount() === 1, "a held-down Enter does not open it again");
      key("Escape", {}, document.querySelector(".gw-pop input[type=text]"));
      const del = key("Delete", {}, e1); ok(del.defaultPrevented && st.get("a1") === null && st.items().length === 1, "Delete removes the focused block");
      ok(document.activeElement === itemEl(ann, "a2") && st.selectedId === "a2", "the focus goes on to the neighbouring annotation (not back to the top of the page)");
      ok(!leaked.length, "no key leaked: " + leaked);
    } finally { document.removeEventListener("keydown", spy); }
    await saved();
  });

  await check("F04", "a span announced by 'Jump to the hottest minute' (source 'sidebar') is not used by A; a span chosen on the tracks still is", async () => {
    await reset();
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 40000, t1_ms: 50000, source: "sidebar" } }));
    cur.ctx.clock.seek(2000); key("a");
    const it = st.items().find((a) => a.t0_ms === 2000);
    ok(it && it.t1_ms === null, "A makes a point at the playhead: " + JSON.stringify(st.items().map((a) => [a.t0_ms, a.t1_ms])));
    ok(!st.items().some((a) => a.t0_ms === 40000), "no annotation at the hottest minute");
    await sleep(100); st.select(null);
    cur.ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 50000, t1_ms: 58000, source: "tracks" } }));
    key("a"); ok(st.items().some((a) => a.t0_ms === 50000 && a.t1_ms === 58000), "a stretch marked on the tracks is used");
    await saved();
  });

  await check("F05", "holding A or a digit key makes one annotation, not one per repeat; the same on a keyboard without Latin letters", async () => {
    await reset();
    cur.ctx.clock.seek(12000);
    const n0 = st.items().length;
    ok(key("a").defaultPrevented, "the first press is taken");
    for (let i = 0; i < 6; i++) { await sleep(90); const e = key("a", { repeat: true }); ok(e.defaultPrevented, "a repeat is taken, so that nothing else reacts to it"); }
    ok(st.items().length === n0 + 1, `one annotation for a held key, got ${st.items().length - n0}`);
    st.select(null); cur.ctx.clock.seek(13000);
    key("1"); for (let i = 0; i < 6; i++) { await sleep(90); key("1", { repeat: true }); }
    ok(st.items().length === n0 + 2, `one labelled point for a held digit, got ${st.items().length - n0 - 1}`);
    cur.ctx.clock.seek(14000); await sleep(100);
    key("ф", { code: "KeyA" }); for (let i = 0; i < 4; i++) { await sleep(90); key("ф", { code: "KeyA", repeat: true }); }
    ok(st.items().length === n0 + 3 && st.items().some((a) => a.t0_ms === 14000), "a Russian A makes one annotation, and its repeats none");
    cur.ctx.clock.seek(15000); await sleep(100);
    key("a", { code: "KeyQ" }); ok(st.items().some((a) => a.t0_ms === 15000), "the letter on the key counts on a French keyboard (A sits on the Q key)");
    key("z", { ctrlKey: true, code: "KeyZ" }); const c = st.items().length;
    key("я", { ctrlKey: true, code: "KeyZ" }); ok(st.items().length === c - 1, "Ctrl+Z on a Russian keyboard undoes");
    await saved();
  });

  await check("F06", "a page whose GazeWake window was closed or restarted (404): no endless retrying, plain words, nothing is thrown away, a copy can be saved", async () => {
    api = fakeApi({ items: base2() });
    const ctx = buildCtx(raw, { api }); const st2 = A.createStore(ctx, { debounceMs: 40, retryMs: 120 });
    await until(() => st2.loaded, 2000, "load");
    api.outcomes.push("404");
    st2.add({ t0_ms: 1000, t1_ms: null, label: "made in a dead window" });
    await until(() => st2.state().stale, 2000, "the page to notice that it is out of date");
    ok(st2.state().status.state === "stale" && /out of date/.test(st2.state().status.text), "status: " + JSON.stringify(st2.state().status));
    const errs = ctx.events.filter((e) => e.name === "status" && e.detail.level === "error");
    ok(errs.length === 1 && /closed or restarted/.test(errs[0].detail.text) && /Save a copy/.test(errs[0].detail.text) && /open GazeWake again/.test(errs[0].detail.text), "one plain error: " + (errs[0] && errs[0].detail.text));
    ok(!/keeps trying|[Rr]eload this page/.test(errs[0].detail.text), "no false promise and no advice to reload");
    await sleep(700);
    ok(api.log.puts.length === 1, "no retries: a 404 can never succeed (" + api.log.puts.length + " requests)");
    st2.add({ t0_ms: 2000, t1_ms: null, label: "second" }); await sleep(300);
    ok(api.log.puts.length === 1, "later changes wait in the tab and are not sent");
    ok(st2.items().length === 4 && st2.state().dirty, "everything stays in the tab");
    ok(st2.wouldLoseWork(), "leaving now would lose work");
    ok((await st2.flush()) === false, "flush says that not everything is saved");
    const text = st2.copyText();
    ok(text.startsWith("\ufeff") && text.includes("made in a dead window") && text.endsWith("\r\n"), "the copy has what the tab holds: " + JSON.stringify(text.slice(0, 120)));
    st2.destroy();
    // the lane: buttons
    api = fakeApi({ items: base2() });
    cur = await mountAll(raw, { api }); ann = cur.lanes.annotations; st = ann.store;
    await until(() => st.loaded, 2000, "load"); cur.ctx.view.set(0, raw.session.duration_ms); await settle();
    const btn = (t) => [...ann.probe.head.querySelectorAll("button")].find((b) => b.textContent === t);
    ok(btn("Save a copy").hidden && btn("Try again").hidden, "no rescue buttons while everything is fine");
    api.outcomes.push("404"); cur.ctx.clock.seek(7000); key("a");
    await until(() => st.state().stale, 3000, "stale"); await settle();
    ok(!btn("Save a copy").hidden && btn("Try again").hidden && btn("Save table").disabled, "stale: 'Save a copy' is offered, 'Try again' is not, the table cannot be made");
    ok(ann.probe.statusText.dataset.state === "stale" && ann.probe.statusText.title.includes("closed or restarted"), "the lane says so");
    const dl = capturedDownloads();
    try {
      btn("Save a copy").click(); await sleep(50);
      ok(dl.seen.length === 1 && /^blob:/.test(dl.seen[0].href) && dl.seen[0].name === "annotations_copy.csv", "a file made in the page is offered: " + JSON.stringify(dl.seen));
      btn("Save notes").click(); await until(() => dl.seen.length === 2, 3000, "the second download");
      ok(/^blob:/.test(dl.seen[1].href), "'Save notes' makes the file in the page too (the server cannot): " + dl.seen[1].href);
    } finally { dl.stop(); }
    const bu = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(bu); ok(bu.defaultPrevented, "the browser is asked before the tab is left");
  });

  await check("F06b", "the CSV a tab makes by itself has the columns, line ends, byte-order mark and spreadsheet-safe cells of the server's file", async () => {
    const { makeFmt } = await import("../js/transport.js");
    const fmt = makeFmt(raw.session);
    const items = [item("b", 5000, null, "=SUM(A1)", "line one\nline two"), item("a", 1000, 2500, "Crossing, with comma", "say \"hi\""), item("c", 9000, null, "+1", ""), item("d", 9500, 9600, "", "@home")];
    const text = A.itemsToCsv(items, fmt);
    ok(text.charCodeAt(0) === 0xFEFF && text.endsWith("\r\n") && !/(^|[^\r])\n/.test(text.replace(/"[^"]*"/g, "")), "BOM and CRLF line ends");
    const rows = text.slice(1).split("\r\n");
    ok(rows[0] === "lane,label,start_video_s,end_video_s,start_local,end_local,note", "header: " + rows[0]);
    ok(rows[1].startsWith('Annotation,"Crossing, with comma",1.000,2.500,') && rows[1].endsWith(',"say ""hi"""'), "comma and quote cells are quoted: " + rows[1]);
    ok(text.includes(",'=SUM(A1),5.000,,") && text.includes(",'+1,9.000,,") && text.includes(",'@home"), "a cell that starts with = + - @ gets a leading apostrophe");
    ok(text.includes('"line one\nline two"'), "a note with a line break is quoted");
    const t0 = fmt.iso(1000); ok(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+0[12]:00$/.test(t0) && rows[1].includes("," + t0 + "," + fmt.iso(2500) + ","), "local times with the UTC offset: " + rows[1]);
    ok(rows[2].includes("=SUM(A1)") && rows[3].includes("'+1") && rows[4].includes("'@home"), "sorted by start time");
  });

  await check("F08", "leaving the page: a waiting change is sent at once (pagehide); the browser is asked before work would be lost, not before every quick reload", async () => {
    await reset();
    const bu = () => { const e = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; };
    cur.ctx.clock.seek(9000); key("a");
    ok(api.log.puts.length === 0 && st.state().dirty, "set-up: the change waits for its 400 ms");
    ok(!bu(), "no question while the change is only waiting and the server is fine (a quick reload must not nag)");
    window.dispatchEvent(new Event("pagehide"));
    ok(api.log.puts.length === 1 && api.log.puts[0].body.items.length === 3, "pagehide sends the waiting change at once, in the same moment (a request cannot be started later)");
    await saved();
    cur.ctx.clock.seek(9500); key("a"); ok(api.log.puts.length === 1, "set-up: waiting again");
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    try { document.dispatchEvent(new Event("visibilitychange")); } finally { delete document.visibilityState; }
    ok(api.log.puts.length === 2, "a tab that is hidden sends it as well");
    await saved();
    api.outcomes.push("error", "error", "error", "error"); cur.ctx.clock.seek(9800); key("a");
    await until(() => st.state().status.state === "error", 3000, "the failing save");
    ok(bu(), "while saving fails the browser is asked before the tab is left");
    ok(st.wouldLoseWork(), "wouldLoseWork says so");
    cur.lanes.destroy(); cur.lanes = null;
    ok(!bu(), "after the lane is destroyed no question is asked any more");
  });

  await check("F09", "when a failed save works again the bus says so, so that the red message does not stay", async () => {
    api = fakeApi({ items: base2() });
    const ctx = buildCtx(raw, { api }); const st2 = A.createStore(ctx, { debounceMs: 40, retryMs: 120 });
    await until(() => st2.loaded, 2000, "load");
    api.outcomes.push("error", "error");
    st2.add({ t0_ms: 1000, t1_ms: null, label: "x" });
    await until(() => st2.state().status.state === "error", 2000, "the error state");
    const bad = ctx.events.filter((e) => e.name === "status" && e.detail.level === "error").length; ok(bad === 1, "one error message");
    await until(() => st2.state().status.state === "saved", 4000, "saved after retrying");
    const last = ctx.events.filter((e) => e.name === "status").pop();
    ok(last.detail.level === "info" && /saved again/.test(last.detail.text), "the last message is the recovery: " + JSON.stringify(last.detail));
    st2.add({ t0_ms: 2000, t1_ms: null, label: "y" }); await sleep(300);
    ok(ctx.events.filter((e) => e.name === "status").length === bad + 1, "an ordinary save after that says nothing");
    st2.destroy();
  });

  await check("F10", "an edit conflict combines my change with the other window's instead of throwing mine away; an open form keeps the typed text", async () => {
    await reset();
    const a0 = [item("a1", 20000, 26000, "crosses a square"), item("a2", 41000, null, "looks at a thermometer", "made up")];
    api.st.items = [...a0, item("other", 5000, 9000, "from another window")]; api.st.revision = 5;           // the other window added one
    const n0 = cur.ctx.events.length;
    cur.ctx.clock.seek(2000); key("a");
    await until(() => st.state().revision === 6 && st.state().status.state === "saved", 5000, "the combined list to be saved");
    const ids = (list) => list.map((a) => a.id).sort().join();
    ok(st.items().length === 4 && st.items().some((a) => a.id === "other") && st.items().some((a) => a.t0_ms === 2000) && api.st.items.length === 4, "my new point and the other window's annotation are both there: " + JSON.stringify(st.items().map((a) => a.id)));
    ok(ids(st.items()) === ids(api.st.items), "the server holds the combined list");
    const msg = eventsOf(cur, "status", n0).find((x) => /changed somewhere else/.test(x.detail.text)); ok(msg && /kept/.test(msg.detail.text) && msg.detail.level === "info", "the user is told that nothing was lost: " + (msg && msg.detail.text));
    // my edit of an annotation wins over my own deletion elsewhere; their deletion of something I did not touch is respected; their edit beats my deletion
    const mine1 = st.items().find((a) => a.t0_ms === 2000);
    api.st.items = [item("a1", 20000, 26000, "crosses a square"), item("a2", 41000, null, "edited elsewhere", "made up"), item("other", 5000, 9000, "from another window"), mine1]; api.st.revision = 9;
    st.add({ t0_ms: 60000, t1_ms: null, label: "mine" }); st.remove("a2");
    await until(() => st.state().status.state === "saved" && st.state().revision === 10, 5000, "the second combination");
    ok(st.get("a2") && st.get("a2").label === "edited elsewhere" && st.items().some((a) => a.label === "mine"), "I deleted a2, but the other window had changed it: it stays, with their change; my new point is kept");
    const warn = eventsOf(cur, "status", n0).filter((x) => /changed somewhere else/.test(x.detail.text)).pop(); ok(warn && warn.detail.level === "warn" && /deletions? was not made/.test(warn.detail.text), "and the user is told: " + (warn && warn.detail.text));
    // an open form: the typed text survives a conflict, also when the annotation was removed in the other window
    ann.openEditor("a1"); const pop = document.querySelector(".gw-pop"); ok(pop, "form opened");
    pop.querySelector("input[type=text]").value = "My careful note about the crossing";
    api.st.items = [item("a2", 41000, null, "edited elsewhere"), item("other", 5000, 9000, "from another window")]; api.st.revision = 20;           // the other window removed a1
    cur.ctx.clock.seek(3000); st.add({ t0_ms: 3000, t1_ms: null, label: "triggers the save" });
    await until(() => st.state().revision === 21 && st.state().status.state === "saved", 5000, "the third combination");
    ok(st.get("a1") === null, "the other window's removal of a1 is respected");
    pop.requestSubmit();
    ok(!document.querySelector(".gw-pop"), "the form accepts the typed text (it did say 'check the label and the note' before)");
    ok(st.get("a1") && st.get("a1").label === "My careful note about the crossing", "the annotation is back with the typed text");
    ok(eventsOf(cur, "status", n0).some((x) => /put back with the text you typed/.test(x.detail.text)), "and the user is told");
    await until(() => st.state().revision === 22 && !st.state().dirty, 5000, "the final save"); ok(api.st.items.some((a) => a.id === "a1" && a.label === "My careful note about the crossing"), "it reached the server");
  });

  await check("F14g", "point annotations with long labels do not run into their neighbours: the block is as wide as the measured label, at most 150 px of text, then '...'", async () => {
    const long = (n) => "Long label number " + n + " about a crossing";
    api = fakeApi({ items: [item("p1", 10000, null, long(1)), item("p2", 30000, null, long(2)), item("p3", 50000, null, long(3)), item("p4", 70000, null, "short")] });
    cur = await mountAll(raw, { api }); ann = cur.lanes.annotations; st = ann.store;
    await until(() => st.loaded, 3000, "load"); cur.ctx.view.set(0, raw.session.duration_ms); await settle();
    const els = ["p1", "p2", "p3", "p4"].map((id) => itemEl(ann, id).getBoundingClientRect());
    for (let i = 0; i + 1 < els.length; i++) ok(els[i].right <= els[i + 1].left + 0.5 || els[i].bottom <= els[i + 1].top + 0.5, `block ${i + 1} (right edge ${els[i].right.toFixed(0)}) overlaps block ${i + 2} (left edge ${els[i + 1].left.toFixed(0)})`);
    ok(els[0].width <= 16 + 150 + 6 + 1, "a long label is held to 150 px of text: " + els[0].width.toFixed(0));
    const text = itemEl(ann, "p1").querySelector(".gw-ann-text"); ok(text.scrollWidth > text.clientWidth || els[0].width < 200, "the text is cut with an ellipsis, not allowed to spill");
    ok(els[3].width < els[0].width, "a short label gets a short block");
  });
}


// ================================================================== PAGE
async function main() {
  const raw = await loadRaw();
  try { mods.lanes = await import("../js/lanes.js"); } catch (e) { if (AUTOTEST) errors.push("lanes.js: " + e.message); mods.lanes = null; }
  try { mods.ann = await import("../js/annotations.js"); } catch (e) { if (AUTOTEST) errors.push("annotations.js: " + e.message); mods.ann = null; }
  $("info").textContent = `${raw.session.label} - ${raw.session.tracks.length} signals, ${raw.session.lanes.length} lanes (made-up data) - dark mode of the system: ${matchMedia("(prefers-color-scheme: dark)").matches ? "yes" : "no"}`;
  window.gw = { raw, T, buildCtx, get current() { return current; } };
  if (AUTOTEST) {
    await trackChecks(raw);
    if (mods.lanes) { await laneChecks(raw); await annotationChecks(raw); }
    await fetch(base + "api/selftest", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ok: errors.length === 0, errors, checks: results, measurements, dpr: devicePixelRatio, userAgent: navigator.userAgent }) });
    return;
  }
  if (SCENE) { await scene(SCENE, raw); return; }
  await mountAll(raw, {});
}

/** Arranges the panel for a screenshot (tools/selftest_tracks.py --shots). */
async function scene(name, raw) {
  const wide = { width: 1400, trackH: 300 };
  if (name === "dark") document.documentElement.dataset.theme = "dark";
  if (name === "spike") { const c = await mountAll(longPupilRaw(raw), { visible: ["gaze_pupil_left_mm"], trackH: 200 }); c.ctx.view.set(580000, 620000); c.ctx.clock.seek(600700); return; }
  if (name === "many") {
    const raw4 = structuredClone(raw), base0 = raw4.session.tracks.find((q) => q.id === "emp_steps");
    for (let i = 0; i < 7; i++) { const id = "extra_" + i; raw4.session.tracks.push({ ...base0, id, label: "Extra signal " + i }); raw4.tracks[id] = { t_ms: raw.tracks.emp_steps.t_ms, v: raw.tracks.emp_steps.v.map((x) => x + i * 3) }; }
    const c = await mountAll(raw4, { ...wide, trackH: 260 });
    c.ctx.clock.seek(52000); c.tracks.probe.scroller.scrollTop = 130; c.tracks.probe.flush();
    return;
  }
  const c = await mountAll(raw, wide);
  const tr = c.tracks.probe, lv = c.lanes && c.lanes.probe;
  c.ctx.clock.seek(name === "zoom" || name === "lanes-zoom" ? 33000 : 47000);
  if (name === "zoom") {
    c.ctx.view.set(24000, 52000); tr.flush();
    const r = tr.canvas.getBoundingClientRect(), x = r.left + r.width * 0.62;
    tr.canvas.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: x, clientY: r.top + 130, pointerType: "mouse" }));
  }
  if (name === "lanes-zoom") {
    c.ctx.view.set(28000, 38000); if (lv) lv.flush();
    const l = lv.lane("fixations"), r = l.plot.getBoundingClientRect();
    const k = l.t0.findIndex((t) => t > 33000), x = r.left + ((l.t0[k] + l.t1[k]) / 2 - 28000) / 10000 * r.width;
    l.plot.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: x, clientY: r.top + 10, pointerType: "mouse" }));
  }
  if (name === "popup") { const a = c.lanes.annotations; a.store.select("a1"); await sleep(50); a.openEditor("a1"); }
  await sleep(100);
}

main().catch(async (e) => {
  errors.push(String((e && e.stack) || e));
  $("log").textContent = errors.join("\n");
  if (AUTOTEST) await fetch(base + "api/selftest", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ok: false, errors, checks: results, dpr: devicePixelRatio, userAgent: navigator.userAgent }) });
});
