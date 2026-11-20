// The page that compares the walks (compare.html, docs/FEATURES_SPEC.md section 2).
//
//   import { mount } from "./compare.js";   const page = mount(hostElement, {tileUrl});   page.ready (a Promise);   page.destroy();
//
// It is a page of its own: it does not use the viewer's shell (main.js). It asks api/library, then api/rec/<rid>/compare for every recording, ONE AFTER THE
// OTHER (a recording that cannot be opened is listed with the plain reason, the others still show), and draws
//   * a map with all routes on one shared colour scale (or one colour per walk),
//   * a table of the walks that can be sorted, and
//   * one small plot per walk, all with the same scales, of the chosen signal against the minutes since the walk started.
// Times in the data are milliseconds SINCE THE WALK START (the server did that), so routes and signals of different days lie on top of each other. "The walk" is
// the COUNTED walk, the walk cut to the recording: the duration, the shading of the plots and the hottest minute all use it (countedWindow()). The hottest minute
// is always that of ONE air temperature signal (the page's default) for every walk. A 404 or 403 means the page is out of date: it stops and says so once.
// Everything the server sends is data: it is put on the page with textContent, never as HTML.
import "../vendor/leaflet/leaflet.js";                         // plain script that sets window.L (map.js loads it too; a module is run once)
import { STALE_TEXT, base, getJson, isStale, url } from "./api.js";
import {
  BINS, GAP_MS, PALETTE, TILE_KEY, TILE_URL, binColour, binOf, cleanRoute, formatValue, nearestFix, prepareTrack, scaleFraction, trackValueAt,
} from "./map.js";
import { hottestStep } from "./sidebar.js";
import { unitLabel } from "./units.js";

const L = window.L;

export const MAX_WALKS = 40;
export const LIMITS_TEXT = "The values come from sensors whose clocks are lined up only to about a minute; compare minutes, not seconds.";
const NO_DATA = "no data";
const PICK_TOLERANCE_PX = 14;                                  // a click or hover within this many pixels of a route counts as "on the route"
const PAD_MS = 120000;                                         // the server keeps the signals this long before and after the walk
// The next three texts are the viewer's own (js/map.js), word for word: the same switch must say the same thing on both pages.
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors';
const TILE_LABEL = "Show map background (loads tiles from OpenStreetMap - needs internet and tells OpenStreetMap which area you look at)";
const TILE_FAILED = "The map background could not be loaded. Check the internet connection, or switch the background off to use the plain route.";
const TILE_REFERRER_POLICY = "origin";                       // the page's origin only, never the secret path (as in the viewer)

// The chart palette's eight categorical slots, in their fixed order (a walk keeps its slot whatever else is shown). A ninth walk is not given a ninth
// hue: it is grey, and the table, the hover text and the selection tell it apart.
export const CATEGORICAL = {
  light: ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"],
  dark: ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"],
};

const WARMUP = /warm.?up/i;
const TEMPERATURE = /temp/i;
const AIR = /air|ambient|atmo|weather|station|outdoor/i;
const NOT_AIR = /skin|wrist/i;                                 // the wristband measures the skin, not the air
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// =====================================================================================================================================
// Pure helpers (no DOM, no Leaflet)
// =====================================================================================================================================
const finite = (x) => typeof x === "number" && Number.isFinite(x);
const text = (t) => `${t.id} ${t.label}`;

/** True for the 0/1 signal that says "the air sensor is still warming up". */
export function isWarmup(meta) { return WARMUP.test(text(meta)); }

/** The id of the signal the page colours by at first: an air temperature that is not the warm-up flag. null when no signal is one. */
export function airTemperatureId(metas) {
  const hit = metas.find((m) => TEMPERATURE.test(text(m)) && !isWarmup(m) && AIR.test(`${text(m)} ${m.group || ""}`) && !NOT_AIR.test(text(m)));
  return hit ? hit.id : null;
}

/** "no data" for a missing number, else the number with a sensible number of decimals (at most 2; 0 from 100 up) and no trailing zeros. */
export function fmtNumber(v) {
  if (!finite(v)) return NO_DATA;
  const a = Math.abs(v);
  const s = a >= 100 ? v.toFixed(0) : a >= 10 ? v.toFixed(1) : v.toFixed(2);
  return String(parseFloat(s)).replace(/^-0$/, "0");
}
/** A value with its unit ("31.2 °C"); "no data" without a value. */
export function fmtValue(v, unit) {
  if (!finite(v)) return NO_DATA;
  const u = unitLabel(unit);
  return u ? `${fmtNumber(v)} ${u}` : fmtNumber(v);
}
export function fmtDistance(m) {
  if (!finite(m)) return NO_DATA;
  return m >= 1000 ? `${parseFloat((m / 1000).toFixed(2))} km` : `${Math.round(m)} m`;
}
export function fmtSpeed(ms) { return finite(ms) ? `${fmtNumber(ms)} m/s` : NO_DATA; }
export function fmtRate(perMinute) { return finite(perMinute) ? `${fmtNumber(perMinute)} per min` : NO_DATA; }
/** "42 s", "5 min 07 s", "1 h 05 min". */
export function fmtDuration(ms) {
  if (!finite(ms) || ms < 0) return NO_DATA;
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")} min`;
}
/** Minutes since the walk started: "4.2 min" (whole numbers without decimals). */
export function fmtMinutes(ms) {
  if (!finite(ms)) return NO_DATA;
  return `${parseFloat((ms / 60000).toFixed(1))} min`;
}
/** '2026-08-06T09:07:40+02:00' -> '6 Aug 2026, 09:07' (the clock time as it was on the wall where the walk took place); '' when it cannot be read. */
export function fmtLocalStart(iso) {
  const m = typeof iso === "string" ? /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso) : null;
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1] || ""} ${m[1]}, ${m[4]}:${m[5]}` : "";
}

/** The colour of a walk in "one colour per walk" mode: its fixed slot, or grey from the ninth walk on. */
export function walkColour(mode, index) {
  return index < CATEGORICAL[mode].length ? CATEGORICAL[mode][index] : PALETTE[mode].novalue;
}

/** Fixes this far apart or more are not joined: 5 s as in the viewer, but at least 5 times the usual spacing (a long walk's route is thinned by the server). */
export function gapThresholdMs(times) {
  const n = times.length;
  if (n < 2) return GAP_MS;
  const d = [];
  for (let i = 0; i + 1 < n; i++) d.push(times[i + 1] - times[i]);
  d.sort((a, b) => a - b);
  return Math.max(GAP_MS, 5 * d[d.length >> 1]);
}

/**
 * The shared colour scale of one signal over ALL walks: the signal's value at every fix of every route (the step that covers the time; none outside the data),
 * and the smallest and largest of them. The legend and the colours both read this one result. -> {id, min, max, any, values: Map(rid -> Float64Array)}
 */
export function signalScale(walks, id) {
  let min = Infinity, max = -Infinity;
  const values = new Map();
  for (const w of walks) {
    if (!w.route) continue;
    const trk = w.tracks.get(id);
    const vals = new Float64Array(w.route.n).fill(NaN);
    if (trk) {
      for (let i = 0; i < w.route.n; i++) {
        const v = trackValueAt(trk.prepared, w.route.t[i]);
        if (finite(v)) { vals[i] = v; if (v < min) min = v; if (v > max) max = v; }
      }
    }
    values.set(w.rid, vals);
  }
  return { id, min, max, any: min <= max, values };
}

/** The colour step 0..BINS-1 of a value on a scale, -1 for no value (or a scale without any value). */
export function scaleBin(scale, v) { return scale && scale.any ? binOf(scaleFraction(v, scale.min, scale.max)) : -1; }

/** The set of step starts (rounded to whole ms) in which the air sensor was warming up: the warm-up flag above 0. */
export function warmupStarts(tracks) {
  const out = new Set();
  for (const [, trk] of tracks) {
    if (!isWarmup(trk.meta)) continue;
    for (let i = 0; i < trk.t.length; i++) if (trk.v[i] > 0) out.add(Math.round(trk.t[i]));
  }
  return out;
}

/**
 * The hottest step of a signal during the counted walk, leaving out the warm-up steps: {value, start_ms, end_ms} or null. `win` is the counted walk in ms since
 * the walk's own start, {start, end} (a number is taken as the length of a walk that starts at 0).
 */
export function hottestMinute(trk, win, skip) {
  if (!trk) return null;
  const w = typeof win === "number" ? { start: 0, end: win } : win;
  const best = hottestStep({ t_ms: trk.t, v: trk.v }, trk.meta.dt_ms, { start_ms: w.start, end_ms: w.end }, Infinity, skip && skip.size ? (s) => skip.has(Math.round(s)) : null);
  return best ? { value: best.value, start_ms: best.start_ms, end_ms: best.end_ms } : null;
}

/**
 * The stretch the numbers of a walk belong to, in ms since the walk's own start (the time every route fix and signal step of the answer is counted from): the
 * walk cut to the recording [0, duration_ms] -> {start, end}. The server already sends the walk cut like this; the page does it once more, so that a walk that
 * reaches past the recording can never be shown (its duration, its shading in the plots, its hottest minute) as longer than the part that was counted. No walk
 * means the whole recording. (A walk that lies wholly outside the recording is never sent; if one came, its length is used as it is.)
 */
export function countedWindow(data) {
  const w = data && data.walk, length = data && data.duration_ms;
  if (!w || !finite(w.start_ms) || !finite(w.end_ms) || !(w.end_ms > w.start_ms)) return { start: 0, end: finite(length) ? length : 0 };
  const span = w.end_ms - w.start_ms;
  if (!finite(length)) return { start: 0, end: span };
  const start = Math.max(0, -w.start_ms), end = Math.min(span, length - w.start_ms);
  return end > start ? { start, end } : { start: 0, end: span };
}

const RID = /^[0-9a-f]{16}$/;
/**
 * Where "Back to the viewer" leads: to the recording the person came from when the address of this page says which one (compare?rid=...), else to the viewer's
 * start. With `library` (the list the server gave) an id that is not in it is not used either.
 */
export function viewerHref(search, library = null) {
  let rid = null;
  try { rid = new URLSearchParams(search || "").get("rid"); } catch (e) { rid = null; }
  const known = rid && RID.test(rid) && (!Array.isArray(library) || library.some((e) => e && e.rid === rid));
  return known ? `./?rid=${rid}` : "./";
}

export const NOTE_HOT_MISSING = "There are no values for the air temperature that the other walks use, so the hottest minute is shown as 'no data'.";
export const NOTE_HOT_NONE = "There is no air temperature signal, so the hottest minute is shown as 'no data'.";
/** The sentences the page adds for one walk when its hottest minute (always of the air temperature `airId` that every walk uses) cannot be given. */
export function hotNotes(w, airId) {
  if (airId && w.tracks.has(airId)) return [];
  return [airId ? NOTE_HOT_MISSING : NOTE_HOT_NONE];
}

/** Rows sorted by `key` (a number or text getter result): rows without a value always come last, equal rows keep their order. dir 1 = up, -1 = down. */
export function sortRows(rows, getter, dir) {
  const keyed = rows.map((row, i) => ({ row, i, k: getter(row) }));
  const missing = (k) => k === null || k === undefined || (typeof k === "number" && !Number.isFinite(k)) || k === "";
  keyed.sort((a, b) => {
    const ma = missing(a.k), mb = missing(b.k);
    if (ma || mb) return ma === mb ? a.i - b.i : ma ? 1 : -1;
    const c = typeof a.k === "string" ? a.k.localeCompare(b.k, "en", { numeric: true, sensitivity: "base" }) : a.k - b.k;
    return c * dir || a.i - b.i;
  });
  return keyed.map((x) => x.row);
}

/** A tick step in minutes for an axis of `spanMin` minutes with about six labels. */
export function tickStepMin(spanMin) {
  return [1, 2, 5, 10, 15, 30, 60, 120, 240].find((s) => spanMin / s <= 6) || 480;
}

/**
 * The sentences under a small plot. `sig` is the signal's meta, `entry` its numbers during the walk (from the metrics, or null), `hot` the hottest
 * step without warm-up (or null), `counts` {with, total}: steps of the walk that have a value / steps that overlap the walk.
 */
export function plotSummary(sig, entry, hot, counts) {
  if (!sig) return "There is no signal to show.";
  if (!counts.total || !counts.with) return `No ${sig.label.toLowerCase()} values during this walk.`;
  const parts = [];
  if (entry && finite(entry.mean)) parts.push(`mean ${fmtValue(entry.mean, sig.unit)}`);
  if (entry && finite(entry.max)) parts.push(`highest ${fmtValue(entry.max, sig.unit)}`);
  if (hot) parts.push(`hottest minute without warm-up ${fmtValue(hot.value, sig.unit)} at ${fmtMinutes(hot.start_ms)}`);
  const word = sig.dt_ms === 60000 ? "minutes" : "time steps";
  return `${parts.length ? `${sig.label}: ${parts.join(", ")}.` : `${sig.label}.`} ${counts.with} of ${counts.total} ${word} have a value.`;
}

/**
 * The numbers of one walk for the table, for the signal `sigId` (or none). All may be null: "no data". `airId` is the ONE air temperature signal that the hottest
 * minute is taken from for every walk (the page's default signal): a walk that does not have it gets no hottest minute, never the value of another sensor.
 */
export function walkRow(w, sigId, airId = null) {
  const m = w.metrics && typeof w.metrics === "object" ? w.metrics : null;
  const dig = (...keys) => keys.reduce((d, k) => (d && typeof d === "object" ? d[k] : undefined), m);
  const num = (v) => (finite(v) ? v : null);
  const entry = sigId && m && Array.isArray(m.signals) ? m.signals.find((s) => s && s.id === sigId) || null : null;
  const air = airId ? w.tracks.get(airId) || null : null;
  return {
    w, label: w.label, started: fmtLocalStart(w.data.walk ? w.data.walk.start_local : w.data.start_local), durationMs: w.walkLen,
    distance: num(dig("route", "distance_m")), speed: num(dig("route", "mean_speed_ms")), mean: entry ? num(entry.mean) : null, max: entry ? num(entry.max) : null,
    hot: hottestMinute(air, { start: w.walkStart, end: w.walkEnd }, w.warm), fixations: num(dig("eye", "fixations", "per_minute")), entry,
  };
}

/**
 * The plain sentences about the walks (the server's notes and the notes of the numbers, then what `extra(walk)` adds: sentences of the page itself), each
 * sentence once: {text, who: [labels], all}. `all` is true when the sentence holds for every walk that is shown (and there are at least two), so that a
 * sentence such as the one about clocks is not repeated per walk.
 */
export function collectNotes(walks, extra = null) {
  const byText = new Map();
  for (const w of walks) {
    const own = [...(w.notes || []), ...(w.metrics && Array.isArray(w.metrics.notes) ? w.metrics.notes : []), ...(extra ? extra(w) : [])].filter((n) => typeof n === "string" && n.trim());
    for (const text of new Set(own)) {
      if (!byText.has(text)) byText.set(text, []);
      byText.get(text).push(w.label);
    }
  }
  return [...byText].map(([text, who]) => ({ text, who, all: walks.length > 1 && who.length === walks.length }));
}

/** Everything the page keeps of one recording: typed arrays, the cleaned route, the prepared tracks. */
export function prepareWalk(index, entry, data) {
  const tracks = new Map();
  for (const t of data.tracks || []) {
    const n = Math.min(t.t_ms.length, t.v.length);
    const ts = new Float64Array(n), vs = new Float64Array(n);
    for (let i = 0; i < n; i++) { ts[i] = t.t_ms[i]; vs[i] = finite(t.v[i]) ? t.v[i] : NaN; }       // null must become NaN: a typed array would make it 0
    tracks.set(t.id, { meta: t, t: ts, v: vs, prepared: prepareTrack(t, { t_ms: ts, v: vs }) });
  }
  const route = data.route ? cleanRoute(data.route) : null;
  const win = countedWindow(data);
  return {
    index, rid: entry.rid, label: data.label || entry.label, data, route, tracks, metrics: data.metrics, notes: data.notes || [],
    walkStart: win.start, walkEnd: win.end, walkLen: win.end - win.start, warm: warmupStarts(tracks), gapMs: route ? gapThresholdMs(route.t) : GAP_MS,
    xy: null, xyZoom: NaN,
  };
}

// =====================================================================================================================================
// Drawing one small plot (canvas)
// =====================================================================================================================================
/** The colours of the plots, from the page's CSS variables (so that light, dark and the theme switch work as everywhere else). */
export function plotColours(node) {
  const cs = getComputedStyle(node);
  const get = (name) => cs.getPropertyValue(name).trim();
  return { line: get("--plot-line"), grid: get("--plot-grid"), axis: get("--plot-axis"), text: get("--plot-text"), band: get("--plot-band"), warm: get("--plot-warm"), mark: get("--plot-mark") };
}

/**
 * Draws a step plot on `canvas`. spec = {x0, x1 (ms since the walk start), y0, y1, walkStart (0 when absent), walkLen (the counted walk), steps: [{t, dt, v}], warm: [{t, dt}], colour,
 * hot: {t, v} | null, colours}.
 * Returns the pixel box of the plot {left, top, width, height} (the self-test checks that the scales are shared).
 */
export function drawPlot(canvas, spec) {
  const cssW = canvas.clientWidth, cssH = canvas.clientHeight;
  if (!cssW || !cssH) return null;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(cssW * dpr);
  canvas.height = Math.round(cssH * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);
  const c = spec.colours;
  const box = { left: 40, top: 8, width: cssW - 40 - 8, height: cssH - 8 - 20 };
  const X = (t) => box.left + ((t - spec.x0) / (spec.x1 - spec.x0)) * box.width;
  const Y = (v) => box.top + (1 - (v - spec.y0) / (spec.y1 - spec.y0)) * box.height;
  ctx.font = "11px 'Segoe UI', system-ui, sans-serif";
  // the walk itself (the signals the server sends reach a little before and after it)
  const walkFrom = spec.walkStart || 0;
  ctx.fillStyle = c.band;
  ctx.fillRect(X(walkFrom), box.top, Math.max(1, X(walkFrom + spec.walkLen) - X(walkFrom)), box.height);
  ctx.fillStyle = c.warm;
  for (const s of spec.warm) ctx.fillRect(X(s.t), box.top, Math.max(1, X(s.t + s.dt) - X(s.t)), box.height);
  // grid and labels
  ctx.lineWidth = 1;
  ctx.strokeStyle = c.grid;
  ctx.fillStyle = c.text;
  ctx.textAlign = "right";
  for (const [v, baseline] of [[spec.y1, "top"], [(spec.y0 + spec.y1) / 2, "middle"], [spec.y0, "bottom"]]) {         // the lowest label sits above the axis, clear of the minute labels
    const y = Math.round(Y(v)) + 0.5;
    ctx.beginPath(); ctx.moveTo(box.left, y); ctx.lineTo(box.left + box.width, y); ctx.stroke();
    ctx.textBaseline = baseline;
    ctx.fillText(formatValue(v, spec.y0, spec.y1), box.left - 5, y);
  }
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const step = tickStepMin((spec.x1 - spec.x0) / 60000);
  for (let m = Math.ceil(spec.x0 / 60000 / step) * step; m * 60000 <= spec.x1; m += step) {
    const x = Math.round(X(m * 60000)) + 0.5;
    ctx.strokeStyle = c.grid;
    ctx.beginPath(); ctx.moveTo(x, box.top); ctx.lineTo(x, box.top + box.height); ctx.stroke();
    ctx.fillText(String(m), x, box.top + box.height + 4);
  }
  ctx.strokeStyle = c.axis;
  ctx.beginPath(); ctx.moveTo(box.left, box.top + box.height + 0.5); ctx.lineTo(box.left + box.width, box.top + box.height + 0.5); ctx.stroke();
  // the signal: one flat piece per step, joined to the next step when it follows directly
  ctx.strokeStyle = spec.colour;
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let end = NaN;
  for (const s of spec.steps) {
    const y = Y(s.v), a = X(s.t), b = X(s.t + s.dt);
    if (a <= end + 0.5 && Number.isFinite(end)) ctx.lineTo(a, y); else ctx.moveTo(a, y);
    ctx.lineTo(b, y);
    end = b;
  }
  ctx.stroke();
  if (spec.hot) {
    ctx.fillStyle = spec.colour;
    ctx.strokeStyle = c.mark;
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(X(spec.hot.t), Y(spec.hot.v), 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  }
  return box;
}

// =====================================================================================================================================
// The page
// =====================================================================================================================================
function el(tag, cls, content) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (content !== undefined) e.textContent = content;
  return e;
}

function readTilePref() {
  try { return localStorage.getItem(TILE_KEY) === "1"; } catch (e) { return false; }        // blocked storage: the default (off) applies
}
function writeTilePref(on) {
  try { localStorage.setItem(TILE_KEY, on ? "1" : "0"); } catch (e) { /* blocked storage: the choice just is not remembered */ }
}

/** Calls go() once the page's stylesheet is in effect (or after 3 s regardless), so that Leaflet measures a laid-out container. */
function whenStyled(root, go) {
  let tries = 0, timer = 0;
  const tick = () => {
    timer = 0;
    if (getComputedStyle(root).getPropertyValue("--cmp-theme").trim() !== "" || ++tries > 120) go(); else timer = setTimeout(tick, 25);
  };
  tick();
  return () => clearTimeout(timer);
}

const COLUMNS = [
  { key: "label", title: "Walk", get: (r) => r.label },
  { key: "duration", title: "Duration", get: (r) => r.durationMs },
  { key: "distance", title: "Distance", get: (r) => r.distance },
  { key: "speed", title: "Mean speed", get: (r) => r.speed },
  { key: "mean", title: "", get: (r) => r.mean },                                  // titles of the two signal columns follow the chosen signal
  { key: "max", title: "", get: (r) => r.max },
  { key: "hot", title: "Hottest minute (air temperature, without warm-up)", get: (r) => (r.hot ? r.hot.value : null) },
  { key: "fixations", title: "Fixations", get: (r) => r.fixations },
];

export function mount(host, options = {}) {
  const tileUrl = options.tileUrl || TILE_URL;
  const backLink = options.backLink || null;                     // the page's "Back to the viewer" link (outside `host`): it leads to the walk the person came from
  const search = options.search !== undefined ? options.search : location.search;
  const setBackLink = (list = null) => { if (backLink) backLink.setAttribute("href", viewerHref(search, list)); };
  setBackLink();
  const walks = [];                    // the recordings that were read, in library order
  const failed = [];                   // {label, reason}
  const problems = [];                 // what went wrong inside this page (never shown to the person; the self-test reads it)
  const progressLog = [];
  const rows = new Map(), cards = new Map(), observers = [];
  let library = [], phase = "loading", userChoice = null, selected = null, sort = { key: "order", dir: 1 };
  let defaultSignal = null, scale = null, mode = "light", destroyed = false, loadError = "";
  let map = null, routeRenderer = null, markerRenderer = null, layers = [], markers = [], runInfo = [], hoverRing = null, hoverKey = "", pending = null, raf = 0;
  let tileLayer = null, attribution = null, tilesOn = false, tileCounts = { loaded: 0, failed: 0 }, autoFit = true, busy = 0, cancelStyled = null;
  let resolveReady = null, resolveMapBuilt = null;
  const ready = new Promise((resolve) => { resolveReady = resolve; });
  const mapBuilt = new Promise((resolve) => { resolveMapBuilt = resolve; });

  // ---- the page
  const root = el("div", "cmp");
  root.dataset.state = "loading";
  host.appendChild(root);
  const controls = el("section", "cmp-controls");
  controls.setAttribute("aria-label", "Choices");
  const colourLabel = el("label", "cmp-field");
  const colourSelect = el("select");
  colourSelect.id = "cmp-colour";
  colourLabel.append(el("span", "", "Colour by"), colourSelect);
  const csv = el("a", "cmp-button", "Download comparison (CSV)");
  try {
    csv.href = url("api/compare.csv");
    csv.setAttribute("download", "gazewake_comparison.csv");
  } catch (e) {
    csv.hidden = true;                                           // not opened from GazeWake's own address: load() below says so in plain words
  }
  controls.append(colourLabel, csv);
  const limits = el("p", "cmp-limits", LIMITS_TEXT);

  const progressBox = el("div", "cmp-progress");
  const bar = el("progress");
  bar.max = 1;
  bar.value = 0;
  bar.setAttribute("aria-label", "Reading the walks");
  const status = el("p", "cmp-status");
  status.setAttribute("role", "status");
  progressBox.append(bar, status);
  const alertBox = el("p", "cmp-alert");
  alertBox.setAttribute("role", "alert");
  alertBox.hidden = true;
  const infoBox = el("p", "cmp-info");
  infoBox.hidden = true;
  const failedBox = el("section", "cmp-failed");
  failedBox.hidden = true;
  const failedList = el("ul");
  failedBox.append(el("h2", "", "Walks that could not be read"), failedList);

  const mapSection = el("section", "cmp-panel");
  mapSection.setAttribute("aria-labelledby", "cmp-h-map");
  const mapHead = el("h2", "", "Map of all routes");
  mapHead.id = "cmp-h-map";
  const mapBody = el("div", "cmp-map");
  const view = el("div", "cmp-map-view leaflet-container");
  view.setAttribute("role", "region");
  view.setAttribute("aria-label", "Map with the route of every walk. The table below has the same walks as text.");
  view.hidden = true;
  const mapEmpty = el("p", "cmp-map-empty", "The map appears as soon as a walk with a GPS route has been read.");
  mapBody.append(view, mapEmpty);
  const legend = el("div", "cmp-legend");
  legend.setAttribute("role", "group");
  legend.setAttribute("aria-label", "Legend");
  const foot = el("div", "cmp-map-foot");
  const tileLabel = el("label", "cmp-tiles");
  const tileBox = el("input");
  tileBox.type = "checkbox";
  tileBox.disabled = true;
  tileLabel.append(tileBox, el("span", "", TILE_LABEL));
  const tileNote = el("p", "cmp-tile-note");
  tileNote.setAttribute("role", "status");
  foot.append(tileLabel, tileNote);
  const selectedBox = el("p", "cmp-selected");
  selectedBox.setAttribute("role", "status");
  selectedBox.hidden = true;
  const selectedName = el("strong");
  const openLink = el("a", "cmp-button", "Open this walk in the viewer");
  const clearButton = el("button", "cmp-button", "Clear the selection");
  clearButton.type = "button";
  selectedBox.append("Selected: ", selectedName, " ", openLink, " ", clearButton);
  mapSection.append(mapHead, mapBody, selectedBox, legend, foot);               // the selection (and its link to the viewer) sits right under the map, where a route is clicked

  const tableSection = el("section", "cmp-panel");
  tableSection.setAttribute("aria-labelledby", "cmp-h-table");
  const tableHead = el("h2", "", "The walks side by side");
  tableHead.id = "cmp-h-table";
  const wrap = el("div", "cmp-table-wrap");
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Table of the walks (scrolls sideways when it is wide)");
  const table = el("table", "cmp-table");
  const caption = el("caption", "", "One row per walk. Press a column name to sort. The two signal columns follow the signal chosen above.");
  const thead = el("thead");
  const headRow = el("tr");
  const headers = new Map();
  for (const col of COLUMNS) {
    const th = el("th");
    th.scope = "col";
    th.setAttribute("aria-sort", "none");
    const button = el("button", "cmp-sort");
    button.type = "button";
    button.dataset.key = col.key;
    const name = el("span", "cmp-sort-name", col.title);
    const markEl = el("span", "cmp-sort-mark");
    markEl.setAttribute("aria-hidden", "true");
    button.append(name, markEl);
    button.addEventListener("click", () => setSort(col.key));
    th.appendChild(button);
    headRow.appendChild(th);
    headers.set(col.key, { th, name, button, markEl });
  }
  const viewerHead = el("th");
  viewerHead.scope = "col";
  viewerHead.append(el("span", "cmp-plain-head", "Viewer"));
  headRow.appendChild(viewerHead);
  thead.appendChild(headRow);
  const tbody = el("tbody");
  table.append(caption, thead, tbody);
  wrap.appendChild(table);
  tableSection.append(tableHead, wrap);

  const notesSection = el("section", "cmp-panel");
  notesSection.setAttribute("aria-labelledby", "cmp-h-notes");
  notesSection.hidden = true;
  const notesHead = el("h2", "", "Notes on the numbers");
  notesHead.id = "cmp-h-notes";
  const notesList = el("ul", "cmp-notes");
  notesSection.append(notesHead, notesList);

  const plotSection = el("section", "cmp-panel");
  plotSection.setAttribute("aria-labelledby", "cmp-h-plots");
  const plotHead = el("h2", "", "The chosen signal in every walk");
  plotHead.id = "cmp-h-plots";
  const plotNote = el("p", "cmp-plot-note");
  const grid = el("div", "cmp-grid");
  plotSection.append(plotHead, plotNote, grid);

  root.append(controls, limits, progressBox, alertBox, infoBox, failedBox, mapSection, tableSection, notesSection, plotSection);

  // ---- theme
  const themeMode = () => (getComputedStyle(document.documentElement).getPropertyValue("--cmp-theme").trim() === "dark" ? "dark" : "light");
  const drawMode = () => (tilesOn ? "light" : themeMode());               // tiles stay light even in a dark page, so the route colours stay light too

  // ---- signals: every signal that at least one walk has
  const signalMetas = () => {
    const seen = new Map();
    for (const w of walks) for (const [id, trk] of w.tracks) if (!seen.has(id)) seen.set(id, trk.meta);
    return [...seen.values()];
  };
  /** The signal the routes are coloured by: the person's choice, else the air temperature; null = one colour per walk. */
  const colourSignal = () => {
    const id = userChoice === null ? defaultSignal : userChoice;
    return id ? signalMetas().find((m) => m.id === id) || null : null;
  };
  /** The signal the table and the plots show: the colour signal, or the air temperature when the routes are coloured by walk. */
  const shownSignal = () => colourSignal() || (defaultSignal ? signalMetas().find((m) => m.id === defaultSignal) || null : null);

  let choiceKey = "";
  /** (Re)builds the 'Colour by' list, but only when the signals on offer changed: a walk that adds nothing new must not close a list the person has open. */
  function fillColourChoices() {
    const metas = signalMetas();
    const key = JSON.stringify(metas.map((m) => [m.id, m.label, m.unit, m.group]));
    if (key !== choiceKey) {
      choiceKey = key;
      colourSelect.replaceChildren(new Option("One colour per walk", ""));
      const groups = new Map();
      for (const m of metas) {
        const name = m.group || "Other";
        if (!groups.has(name)) { const g = el("optgroup"); g.label = name; groups.set(name, g); colourSelect.append(g); }
        groups.get(name).append(new Option(m.unit ? `${m.label} (${unitLabel(m.unit)})` : m.label, m.id));
      }
    }
    const wanted = userChoice === null ? defaultSignal || "" : userChoice;
    const value = [...colourSelect.options].some((o) => o.value === wanted) ? wanted : "";
    if (colourSelect.value !== value) colourSelect.value = value;
  }

  function say(line) {
    status.textContent = line;
    if (progressLog[progressLog.length - 1] !== line) progressLog.push(line);
  }

  /** The colour that tells a walk apart in the table and the plots; null when the routes are coloured by a signal (then walks are told apart by their names). */
  const swatchColour = (w) => (colourSignal() ? null : walkColour(mode, w.index));
  function paintSwatch(node, w) {
    const c = swatchColour(w);
    node.hidden = !c;
    node.style.background = c || "";
  }

  // ---- the table
  function ensureRow(w) {
    if (rows.has(w.rid)) return rows.get(w.rid);
    const tr = el("tr");
    tr.dataset.rid = w.rid;
    const cells = {};
    const first = el("th");
    first.scope = "row";
    const pick = el("button", "cmp-pick");
    pick.type = "button";
    pick.setAttribute("aria-pressed", "false");
    pick.title = "Highlight this walk on the map";
    const swatch = el("span", "cmp-swatch");
    swatch.setAttribute("aria-hidden", "true");
    pick.append(swatch, el("span", "cmp-pick-name", w.label));
    pick.addEventListener("click", () => select(selected === w.rid ? null : w.rid));
    const started = el("span", "cmp-started");
    first.append(pick, started);
    tr.appendChild(first);
    for (const col of COLUMNS.slice(1)) { const td = el("td"); td.dataset.key = col.key; cells[col.key] = td; tr.appendChild(td); }
    const link = el("a", "cmp-link", "Open");
    link.href = url(`?rid=${w.rid}`);
    link.setAttribute("aria-label", `Open ${w.label} in the viewer`);
    const last = el("td");
    last.appendChild(link);
    tr.appendChild(last);
    const row = { tr, cells, pick, started, swatch };
    rows.set(w.rid, row);
    return row;
  }

  function updateTable() {
    const sig = shownSignal();
    const sigName = sig ? sig.label : "Signal";
    headers.get("mean").name.textContent = `${sigName}: mean`;
    headers.get("max").name.textContent = `${sigName}: highest`;
    const data = walks.map((w) => walkRow(w, sig ? sig.id : null, defaultSignal));
    const col = COLUMNS.find((c) => c.key === sort.key);
    const ordered = col ? sortRows(data, col.get, sort.dir) : data;
    for (const r of data) {
      const row = ensureRow(r.w);
      row.started.textContent = r.started;
      paintSwatch(row.swatch, r.w);
      row.cells.duration.textContent = fmtDuration(r.durationMs);
      row.cells.distance.textContent = fmtDistance(r.distance);
      row.cells.speed.textContent = fmtSpeed(r.speed);
      row.cells.mean.textContent = sig ? fmtValue(r.mean, sig.unit) : NO_DATA;
      row.cells.max.textContent = sig ? fmtValue(r.max, sig.unit) : NO_DATA;
      const air = defaultSignal && r.w.tracks.has(defaultSignal) ? r.w.tracks.get(defaultSignal).meta : null;          // one sensor for every walk, never another one instead
      row.cells.hot.textContent = r.hot && air ? `${fmtValue(r.hot.value, air.unit)} at ${fmtMinutes(r.hot.start_ms)}` : NO_DATA;
      row.cells.hot.title = air ? "" : "This walk has no values for the air temperature that the other walks use.";
      row.cells.fixations.textContent = fmtRate(r.fixations);
    }
    const current = [...tbody.children];
    if (ordered.length !== current.length || ordered.some((r, i) => current[i] !== rows.get(r.w.rid).tr)) {
      tbody.replaceChildren(...ordered.map((r) => rows.get(r.w.rid).tr));
    }
    for (const [key, h] of headers) {
      const on = key === sort.key;
      h.th.setAttribute("aria-sort", on ? (sort.dir === 1 ? "ascending" : "descending") : "none");
      h.markEl.textContent = on ? (sort.dir === 1 ? " ▲" : " ▼") : "";
    }
  }

  function setSort(key) {
    sort = sort.key === key ? { key, dir: -sort.dir } : { key, dir: 1 };
    updateTable();
  }

  // ---- selection: a click on a route or a table row highlights that walk, the others fade
  function applySelection() {
    const w = walks.find((x) => x.rid === selected);
    selectedBox.hidden = !w;
    if (w) {
      selectedName.textContent = w.label;
      openLink.href = url(`?rid=${w.rid}`);
      openLink.setAttribute("aria-label", `Open ${w.label} in the viewer`);
    }
    for (const [rid, row] of rows) {
      row.tr.classList.toggle("is-selected", rid === selected);
      row.pick.setAttribute("aria-pressed", String(rid === selected));
    }
    for (const [rid, card] of cards) {
      card.fig.classList.toggle("is-selected", rid === selected);
      card.fig.classList.toggle("is-faded", !!selected && rid !== selected);
    }
  }
  function select(rid) {
    selected = rid && walks.some((w) => w.rid === rid) ? rid : null;
    applySelection();
    drawRoutes();
  }
  clearButton.addEventListener("click", () => select(null));
  const onKey = (e) => {
    if (e.key === "Escape" && selected && !(e.target && e.target.closest && e.target.closest("select"))) select(null);
  };
  document.addEventListener("keydown", onKey);

  // ---- the map
  function ensureMap() {
    if (map || cancelStyled || !walks.some((w) => w.route)) return;
    mapEmpty.hidden = true;
    view.hidden = false;
    cancelStyled = whenStyled(root, build);
  }

  function build() {
    if (destroyed) return;
    mode = drawMode();
    map = L.map(view, { zoomControl: true, attributionControl: false, keyboard: false, minZoom: 1, maxZoom: 19, zoomSnap: 0.25, zoomDelta: 0.5, wheelPxPerZoomLevel: 100 });
    routeRenderer = L.canvas({ padding: 0.3 });
    markerRenderer = L.svg({ pane: "markerPane", padding: 0.3 });
    const first = walks.find((w) => w.route).route;
    map.setView([first.lat[0], first.lon[0]], 15, { animate: false });
    L.control.scale({ position: "bottomleft", imperial: false, maxWidth: 110 }).addTo(map);
    const FitButton = L.Control.extend({
      onAdd() {
        const box = el("div", "leaflet-bar cmp-fitbar");
        const button = el("button", "cmp-fit", "Fit");
        button.type = "button";
        button.title = "Show all routes";
        button.setAttribute("aria-label", "Show all routes");
        button.addEventListener("click", () => fit());
        box.append(button);
        L.DomEvent.disableClickPropagation(box);
        return box;
      },
    });
    new FitButton({ position: "topleft" }).addTo(map);
    hoverRing = L.circleMarker([0, 0], { renderer: markerRenderer, interactive: false, radius: 7, weight: 2.5, fill: false, color: PALETTE[mode].hover, className: "cmp-hover" });
    hoverRing.bindTooltip("", { permanent: true, direction: "top", offset: [0, -8], className: "cmp-tip", opacity: 1 });
    map.on("click", onMapClick);
    map.on("mousemove", (e) => { pending = e; if (!raf) raf = requestAnimationFrame(onHoverFrame); });
    view.addEventListener("mouseleave", hideHover);
    map.on("dragstart", () => { autoFit = false; });
    map.on("zoomstart", () => { if (!busy) autoFit = false; });
    if (typeof ResizeObserver === "function") { const ro = new ResizeObserver(() => resizeAll()); ro.observe(view); observers.push(() => ro.disconnect()); }
    tileBox.disabled = false;
    fit();
    drawRoutes();
    renderLegend();
    if (readTilePref()) setTiles(true, false);
    resolveMapBuilt();
  }

  function fit() {
    if (!map) return;
    const size = map.getSize();
    if (size.x < 60 || size.y < 60) return;
    const pts = [];
    for (const w of walks) if (w.route) for (let i = 0; i < w.route.n; i++) pts.push([w.route.lat[i], w.route.lon[i]]);
    if (!pts.length) return;
    busy++;
    try {
      const b = L.latLngBounds(pts);
      if (b.getNorthEast().lat - b.getSouthWest().lat < 1e-6 && b.getNorthEast().lng - b.getSouthWest().lng < 1e-6) map.setView(pts[0], 17, { animate: false });
      else map.fitBounds(b, { paddingTopLeft: [30, 30], paddingBottomRight: [30, 34], maxZoom: 18, animate: false });
    } finally { busy--; }
    autoFit = true;
  }

  function segmentStyle(w, i, vals, faded, isSel) {
    const P = PALETTE[mode];
    if (w.route.t[i + 1] - w.route.t[i] >= w.gapMs) return { key: "gap", color: P.gap, weight: 2, opacity: faded ? 0.25 : 0.9, dashArray: "3 6" };
    const weight = isSel ? 6 : faded ? 3 : 4;
    const opacity = faded ? 0.3 : 1;
    if (vals) {
      const bin = scaleBin(scale, vals[i]);
      return { key: `b${bin}`, color: binColour(mode, bin), weight, opacity, bin };
    }
    return { key: "w", color: walkColour(mode, w.index), weight, opacity };
  }

  /** Draws every route again (colours, selection). The shared colour scale was worked out by redrawAll(). */
  function drawRoutes() {
    if (!map || destroyed) return;
    for (const l of layers) l.remove();
    for (const m of markers) m.remove();
    layers = [];
    markers = [];
    runInfo = [];
    const P = PALETTE[mode];
    const ordered = walks.filter((w) => w.route).sort((a, b) => (selected === a.rid) - (selected === b.rid) || a.index - b.index);        // the selected walk last, on top
    for (const w of ordered) {
      const r = w.route;
      const isSel = selected === w.rid, faded = !!selected && !isSel;
      const vals = scale ? scale.values.get(w.rid) : null;
      if (!w.latlngs) w.latlngs = Array.from({ length: r.n }, (_, i) => L.latLng(r.lat[i], r.lon[i]));
      const latlngs = w.latlngs;
      const base = { renderer: routeRenderer, interactive: false, lineCap: "round", lineJoin: "round", smoothFactor: 0.8 };
      const parts = [], runs = [];
      let curPart = null, cur = null;
      for (let i = 0; i + 1 < r.n; i++) {
        const st = segmentStyle(w, i, vals, faded, isSel);
        if (st.key === "gap") curPart = null;
        else { if (!curPart) { curPart = [latlngs[i]]; parts.push(curPart); } curPart.push(latlngs[i + 1]); }
        if (cur && cur.style.key === st.key) cur.pts.push(latlngs[i + 1]);
        else { cur = { style: st, pts: [latlngs[i], latlngs[i + 1]] }; runs.push(cur); }
      }
      if (isSel) layers.push(L.polyline(latlngs, { ...base, color: P.highlight, weight: 16, opacity: 0.55 }).addTo(map));
      if (!faded) layers.push(L.polyline(parts, { ...base, color: P.casing, weight: isSel ? 11 : 8, opacity: 1 }).addTo(map));
      for (const run of runs) {
        const s = run.style;
        layers.push(L.polyline(run.pts, { ...base, color: s.color, weight: s.weight, opacity: s.opacity, dashArray: s.dashArray || null }).addTo(map));
        runInfo.push({ rid: w.rid, color: s.color, bin: s.bin === undefined ? null : s.bin, weight: s.weight, opacity: s.opacity, dashed: !!s.dashArray, points: run.pts.length });
      }
      const fade = faded ? 0.3 : 1;
      const dot = (ll, radius, fill, ring) => L.circleMarker(ll, { renderer: markerRenderer, interactive: false, radius, weight: 3, fillOpacity: fade, opacity: fade, color: ring, fillColor: fill }).addTo(map);
      markers.push(dot(latlngs[r.n - 1], 7, P.ring, P.end), dot(latlngs[0], 5, P.start, P.ring));
    }
    hoverRing.setStyle({ color: P.hover });
  }

  function onMapClick(e) {
    if (e.originalEvent && e.originalEvent.target && e.originalEvent.target.closest && e.originalEvent.target.closest(".leaflet-control")) return;
    const hit = pickAll(e.latlng);
    select(hit ? hit.w.rid : null);
  }

  /** The route fix nearest to the pointer over ALL routes (a hand-made pick: one handler for the whole map, positions projected once per zoom level). */
  function pickAll(latlng) {
    const z = map.getZoom();
    const m = map.project(latlng, z);
    let best = null;
    for (const w of walks) {
      if (!w.route) continue;
      if (w.xyZoom !== z) {
        w.xy = new Float64Array(2 * w.route.n);
        for (let i = 0; i < w.route.n; i++) { const p = map.project([w.route.lat[i], w.route.lon[i]], z); w.xy[2 * i] = p.x; w.xy[2 * i + 1] = p.y; }
        w.xyZoom = z;
      }
      const hit = nearestFix(w.xy, w.route.n, m.x, m.y);
      if (hit.index >= 0 && hit.routeDist <= PICK_TOLERANCE_PX && (!best || hit.routeDist < best.dist)) best = { w, index: hit.index, dist: hit.routeDist };
    }
    return best;
  }

  function onHoverFrame() {
    raf = 0;
    if (!map || !pending || destroyed) return;
    const e = pending;
    pending = null;
    if (e.originalEvent && e.originalEvent.target && e.originalEvent.target.closest && e.originalEvent.target.closest(".leaflet-control")) return hideHover();
    const hit = pickAll(e.latlng);
    if (!hit) return hideHover();
    const key = `${hit.w.rid}:${hit.index}`;
    if (key === hoverKey) return;
    hoverKey = key;
    const w = hit.w;
    hoverRing.setLatLng([w.route.lat[hit.index], w.route.lon[hit.index]]);
    if (!map.hasLayer(hoverRing)) hoverRing.addTo(map);
    const tip = el("div", "cmp-tip-hover");
    tip.append(el("b", "", w.label), ` · ${fmtMinutes(w.route.t[hit.index])} since the start`);
    const sig = colourSignal();
    if (sig && scale) {
      const v = scale.values.get(w.rid)[hit.index];
      tip.append(` · ${sig.label} ${finite(v) ? fmtValue(v, sig.unit) : "no value"}`);
    }
    hoverRing.setTooltipContent(tip);
    view.classList.add("is-over-route");
  }

  function hideHover() {
    hoverKey = "";
    if (map && hoverRing && map.hasLayer(hoverRing)) hoverRing.remove();
    view.classList.remove("is-over-route");
  }

  // ---- map background (OpenStreetMap), exactly as in the viewer: off until the person switches it on
  function setTiles(on, persist) {
    tilesOn = on;
    tileBox.checked = on;
    root.classList.toggle("cmp-tiles-on", on);
    tileNote.textContent = "";
    map.options.zoomSnap = on ? 1 : 0.25;                       // tiles at a fractional zoom show white seams: whole zoom levels while they are on
    map.options.zoomDelta = on ? 1 : 0.5;
    if (autoFit) fit(); else map.setZoom(map.getZoom(), { animate: false });
    if (on) {
      if (!tileLayer) {
        tileLayer = L.tileLayer(tileUrl, { maxZoom: 19, attribution: ATTRIBUTION, referrerPolicy: TILE_REFERRER_POLICY });
        tileLayer.on("loading", () => { tileCounts = { loaded: 0, failed: 0 }; });
        tileLayer.on("tileload", () => { tileCounts.loaded++; });
        tileLayer.on("tileerror", () => { tileCounts.failed++; });
        tileLayer.on("load", () => {
          if (!tilesOn) return;
          if (tileCounts.loaded === 0 && tileCounts.failed > 0) tileNote.textContent = TILE_FAILED;
          else if (tileCounts.loaded > 0) tileNote.textContent = "";
        });
      }
      tileLayer.addTo(map);
      tileLayer.bringToBack();
      attribution = L.control.attribution({ prefix: false, position: "bottomright" }).addTo(map);
    } else {
      if (tileLayer) tileLayer.remove();
      if (attribution) { attribution.remove(); attribution = null; }
    }
    if (persist) writeTilePref(on);
    redrawAll();
  }
  tileBox.addEventListener("change", () => { if (map) setTiles(tileBox.checked, true); });

  // ---- legend
  function renderLegend() {
    const P = PALETTE[mode];
    legend.replaceChildren();
    if (!walks.some((w) => w.route)) return;
    const sig = colourSignal();
    if (sig && scale) {
      const box = el("div", "cmp-legend-colour");
      box.append(el("div", "cmp-legend-title", sig.unit ? `${sig.label} (${unitLabel(sig.unit)})` : sig.label));
      if (!scale.any) {
        box.append(el("div", "cmp-legend-hint", "No values for this signal along the routes."));
      } else {
        const barEl = el("div", "cmp-legend-bar");
        barEl.style.background = `linear-gradient(to right, ${Array.from({ length: 10 }, (_, i) => binColour(mode, Math.round((i / 9) * (BINS - 1)))).join(", ")})`;
        const unit = sig.unit ? " " + unitLabel(sig.unit) : "";
        const scaleRow = el("div", "cmp-legend-scale");
        if (scale.max > scale.min) scaleRow.append(el("span", "cmp-legend-min", formatValue(scale.min, scale.min, scale.max) + unit), el("span", "cmp-legend-max", formatValue(scale.max, scale.min, scale.max) + unit));
        else scaleRow.append(el("span", "cmp-legend-min", formatValue(scale.min, scale.min, scale.max) + unit + " (no change)"));
        box.append(barEl, scaleRow);
        const without = walks.filter((w) => w.route && !w.tracks.has(sig.id)).length;
        if ([...scale.values.values()].some((vals) => vals.some(Number.isNaN))) {
          box.append(el("div", "cmp-legend-hint", `Grey: no value${without ? ` (${without} walk${without === 1 ? " has" : "s have"} none for this signal)` : ""}.`));
        }
      }
      legend.append(box);
    } else {
      const list = el("ul", "cmp-legend-walks");
      for (const w of walks.filter((x) => x.route)) {
        const li = el("li");
        const dot = el("span", "cmp-swatch");
        dot.style.background = walkColour(mode, w.index);
        dot.setAttribute("aria-hidden", "true");
        li.append(dot, el("span", "", w.label));
        list.append(li);
      }
      legend.append(el("div", "cmp-legend-title", "One colour per walk"), list);
      const extra = walks.filter((w) => w.route && w.index >= CATEGORICAL[mode].length).length;
      if (extra) legend.append(el("div", "cmp-legend-hint", `${extra} more walk${extra === 1 ? " is" : "s are"} grey: there are colours for eight walks only. Click a route or a table row to see which walk it is.`));
    }
    const keys = el("div", "cmp-legend-keys");
    const key = (fill, ring, label) => {
      const s = el("span", "cmp-dot");
      s.style.background = fill;
      s.style.borderColor = ring;
      s.setAttribute("aria-hidden", "true");
      const k = el("span", "cmp-key");
      k.append(s, label);
      return k;
    };
    keys.append(key(P.start, P.ring, "start"), key(P.ring, P.end, "end"));
    legend.append(keys);
  }

  // ---- small plots
  function ensureCard(w) {
    if (cards.has(w.rid)) return cards.get(w.rid);
    const fig = el("figure", "cmp-card");
    fig.dataset.rid = w.rid;
    const head = el("figcaption", "cmp-card-head");
    const swatch = el("span", "cmp-swatch");
    swatch.setAttribute("aria-hidden", "true");
    head.append(swatch, el("strong", "", w.label));
    const canvas = el("canvas");
    canvas.setAttribute("role", "img");
    const summary = el("p", "cmp-card-text");
    fig.append(head, canvas, summary);
    grid.appendChild(fig);
    fig.addEventListener("click", (e) => { if (!(e.target.closest && e.target.closest("a"))) select(selected === w.rid ? null : w.rid); });
    const card = { fig, canvas, summary, swatch, spec: null, box: null, empty: false };
    cards.set(w.rid, card);
    return card;
  }

  function drawPlots() {
    const sig = shownSignal();
    plotNote.textContent = sig
      ? `${sig.label}${sig.unit ? ` (${unitLabel(sig.unit)})` : ""} against the minutes since each walk started. Every plot has the same scales. The shaded part is the walk itself; the signal reaches a little before and after it.`
      : "There is no signal to show.";
    let lo = Infinity, hi = -Infinity, longest = 0;
    for (const w of walks) {
      longest = Math.max(longest, w.walkEnd);
      const trk = sig ? w.tracks.get(sig.id) : null;
      if (trk) for (let i = 0; i < trk.v.length; i++) if (finite(trk.v[i])) { lo = Math.min(lo, trk.v[i]); hi = Math.max(hi, trk.v[i]); }
    }
    if (!(hi >= lo)) { lo = 0; hi = 1; }
    const pad = hi > lo ? (hi - lo) * 0.06 : 1;
    const colours = plotColours(grid);
    for (const w of walks) {
      const card = ensureCard(w);
      const trk = sig ? w.tracks.get(sig.id) : null;
      paintSwatch(card.swatch, w);
      const steps = [];
      let withValue = 0, total = 0;
      if (trk) {
        const dt = trk.meta.dt_ms;
        for (let i = 0; i < trk.t.length; i++) {
          const inWalk = trk.t[i] + dt > w.walkStart && trk.t[i] < w.walkEnd;
          if (inWalk) total++;
          if (finite(trk.v[i])) { steps.push({ t: trk.t[i], dt, v: trk.v[i] }); if (inWalk) withValue++; }
        }
      }
      const hot = hottestMinute(trk, { start: w.walkStart, end: w.walkEnd }, w.warm);
      const flag = [...w.tracks.values()].find((x) => isWarmup(x.meta));
      const warm = flag ? [...w.warm].map((t) => ({ t, dt: flag.meta.dt_ms })) : [];
      const line = plotSummary(sig, walkRow(w, sig ? sig.id : null, defaultSignal).entry, hot, { with: withValue, total });
      card.summary.textContent = line;
      card.canvas.setAttribute("aria-label", `${w.label}. ${line}`);
      card.spec = {
        x0: -PAD_MS, x1: longest + PAD_MS, y0: lo - pad, y1: hi + pad, walkStart: w.walkStart, walkLen: w.walkLen, steps, warm,
        colour: colourSignal() ? colours.line : walkColour(mode, w.index),
        hot: hot && trk ? { t: hot.start_ms + (hot.end_ms - hot.start_ms) / 2, v: hot.value } : null, colours,
      };
      card.box = drawPlot(card.canvas, card.spec);
      card.empty = !trk;
      card.fig.classList.toggle("is-empty", !trk);
    }
  }

  // ---- redrawing: when data arrive, the colour choice changes, the theme changes or the size changes
  function redrawAll() {
    mode = drawMode();
    const sig = colourSignal();
    scale = sig ? signalScale(walks, sig.id) : null;
    drawRoutes();
    renderLegend();
    updateTable();
    updateNotes();
    drawPlots();
    applySelection();
  }
  function updateNotes() {
    const notes = collectNotes(walks, (w) => hotNotes(w, defaultSignal));
    notesSection.hidden = !notes.length;
    notesList.replaceChildren(...notes.map((n) => {
      const li = el("li");
      li.append(el("strong", "", `${n.all ? "All walks" : n.who.join(", ")}: `), n.text);
      return li;
    }));
  }
  function resizeAll() {
    if (map && !destroyed) { map.invalidateSize({ animate: false }); if (autoFit) fit(); }
    for (const card of cards.values()) if (card.spec) card.box = drawPlot(card.canvas, card.spec);
  }
  const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const onScheme = () => { if (drawMode() !== mode) redrawAll(); };
  if (mq) mq.addEventListener("change", onScheme);
  const mo = new MutationObserver(onScheme);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
  if (typeof ResizeObserver === "function") {
    const ro = new ResizeObserver(() => { for (const card of cards.values()) if (card.spec) card.box = drawPlot(card.canvas, card.spec); });
    ro.observe(grid);
    observers.push(() => ro.disconnect());
  }

  colourSelect.addEventListener("change", () => {
    userChoice = colourSelect.value;
    redrawAll();
  });

  // ---- loading: the library, then every recording one after the other
  function refresh() {
    defaultSignal = defaultSignal || airTemperatureId(signalMetas());
    fillColourChoices();
    ensureMap();
    redrawAll();
    if (map && autoFit) fit();
  }

  async function load() {
    say("Looking for walks ...");
    try {
      library = await getJson("api/library");
      setBackLink(library);
    } catch (e) {
      loadError = e.message;
      alertBox.textContent = e.message;
      alertBox.hidden = false;
      phase = "error";
      progressBox.hidden = true;
      return;
    }
    if (!Array.isArray(library) || !library.length) {
      say("GazeWake has no recordings to compare. Start it with a folder that holds eye tracker exports.");
      phase = "done";
      progressBox.hidden = true;
      return;
    }
    const entries = library.slice(0, MAX_WALKS);
    if (library.length > MAX_WALKS) {
      infoBox.textContent = `GazeWake compares at most ${MAX_WALKS} walks. The first ${MAX_WALKS} of ${library.length} are shown.`;
      infoBox.hidden = false;
    }
    bar.max = entries.length;
    let stale = false;
    for (let i = 0; i < entries.length && !destroyed; i++) {
      const entry = entries[i];
      bar.value = i;
      say(`Reading ${i + 1} of ${entries.length} walks ...`);
      let data;
      try {
        data = await getJson(`api/rec/${entry.rid}/compare`);
      } catch (e) {
        if (isStale(e)) { stale = true; break; }                  // 404 / 403: this page belongs to a GazeWake window that is gone; the other walks would answer the same
        listFailure(entry.label, e.message);
        continue;
      }
      let w = null;
      try {
        w = prepareWalk(i, entry, data);
        walks.push(w);
        refresh();
      } catch (e) {
        problems.push(String(e && e.stack || e));
        if (w) dropWalk(w);
        listFailure(entry.label, "GazeWake could not show this walk. The other walks are not affected.");
      }
    }
    if (destroyed) return;
    bar.value = entries.length;
    progressBox.hidden = true;
    const ok = walks.length;
    if (stale) {                                                   // said once, not once per walk
      alertBox.textContent = STALE_TEXT;
      alertBox.hidden = false;
      phase = "error";
      say(!ok ? "No walk could be read." : `${ok} of ${entries.length} walks were read before this page went out of date.`);
      if (!ok) mapEmpty.textContent = "There is no walk to show on the map.";
      return;
    }
    phase = "done";
    say(!ok ? "No walk could be read." : failed.length
      ? `${ok} of ${entries.length} walks are shown. ${failed.length} could not be read (see the list above).`
      : `All ${ok} walk${ok === 1 ? " is" : "s are"} shown.`);
    if (ok === 1 && !failed.length) {
      infoBox.textContent = "Only one walk was found, so there is nothing to compare it with yet.";
      infoBox.hidden = false;
    }
    if (!ok) mapEmpty.textContent = "There is no walk to show on the map.";
    else if (!walks.some((w) => w.route)) mapEmpty.textContent = "None of these walks has a GPS route, so there is no map. The table and the plots still work.";
  }

  /** Takes a walk that could not be shown out of the page again (its row, its plot, its place in the list). */
  function dropWalk(w) {
    const at = walks.indexOf(w);
    if (at >= 0) walks.splice(at, 1);
    const row = rows.get(w.rid), card = cards.get(w.rid);
    if (row) row.tr.remove();
    if (card) card.fig.remove();
    rows.delete(w.rid);
    cards.delete(w.rid);
    if (selected === w.rid) selected = null;
    try { refresh(); } catch (e) { problems.push(String(e && e.stack || e)); }
  }

  function listFailure(label, reason) {
    failed.push({ label, reason });
    const li = el("li");
    li.append(el("strong", "", label), `: ${reason}`);
    failedList.append(li);
    failedBox.hidden = false;
  }

  load().then(async () => {
    if (map || cancelStyled) await mapBuilt;
  }).catch((e) => {
    problems.push(String(e && e.stack || e));
    alertBox.textContent = "GazeWake could not show the comparison. Reload this page; if it happens again, restart GazeWake.";
    alertBox.hidden = false;
    phase = "error";
  }).finally(() => {
    root.dataset.state = phase === "error" ? "error" : "ready";           // everything is read and the map is built (or there is nothing to build)
    resolveReady();
  });

  return {
    ready,
    resize: resizeAll,
    select,
    setColour(id) { colourSelect.value = id; colourSelect.dispatchEvent(new Event("change")); },
    setTiles(on) { tileBox.checked = on; tileBox.dispatchEvent(new Event("change")); },
    get map() { return map; },
    destroy() {
      destroyed = true;
      resolveReady();
      if (cancelStyled) cancelStyled();
      if (raf) cancelAnimationFrame(raf);
      document.removeEventListener("keydown", onKey);
      if (mq) mq.removeEventListener("change", onScheme);
      mo.disconnect();
      observers.forEach((off) => off());
      if (map) { map.off(); map.remove(); map = null; }
      root.remove();
    },
    /** A read-only snapshot of what the page shows (for the self-test). */
    state() {
      const sig = colourSignal();
      return {
        phase, loadError, problems: [...problems], progressLog: [...progressLog], status: status.textContent, progressVisible: !progressBox.hidden, libraryCount: library.length,
        walks: walks.map((w) => ({ rid: w.rid, label: w.label, index: w.index, hasRoute: !!w.route, routePoints: w.route ? w.route.n : 0, walkStart: w.walkStart, walkEnd: w.walkEnd, walkLen: w.walkLen,
          air: defaultSignal && w.tracks.has(defaultSignal) ? defaultSignal : null })),
        failed: failed.map((f) => ({ ...f })), failedShown: !failedBox.hidden, failedText: failedBox.hidden ? "" : failedBox.textContent,
        info: infoBox.hidden ? "" : infoBox.textContent, alert: alertBox.hidden ? "" : alertBox.textContent, backHref: backLink ? backLink.getAttribute("href") : null,
        notes: notesSection.hidden ? null : [...notesList.children].map((li) => ({ who: li.firstChild.textContent.replace(/: $/, ""), text: li.lastChild.textContent })),
        order: [...tbody.children].map((tr) => tr.dataset.rid),
        table: [...tbody.children].map((tr) => ({
          rid: tr.dataset.rid, label: tr.querySelector(".cmp-pick-name").textContent, selected: tr.classList.contains("is-selected"),
          pressed: tr.querySelector(".cmp-pick").getAttribute("aria-pressed"), href: tr.querySelector("a").getAttribute("href"), started: tr.querySelector(".cmp-started").textContent,
          cells: Object.fromEntries([...tr.querySelectorAll("td[data-key]")].map((td) => [td.dataset.key, td.textContent])),
        })),
        headers: COLUMNS.map((c) => ({ key: c.key, text: headers.get(c.key).name.textContent, sort: headers.get(c.key).th.getAttribute("aria-sort") })),
        sort: { ...sort }, choice: colourSelect.value, signal: sig ? sig.id : null, shownSignal: (shownSignal() || {}).id || null, defaultSignal,
        options: [...colourSelect.options].map((o) => ({ value: o.value, text: o.textContent, group: o.parentElement.tagName === "OPTGROUP" ? o.parentElement.label : "" })),
        colour: scale && sig ? { id: sig.id, min: scale.min, max: scale.max, any: scale.any } : null, legend: legend.innerText,
        selected, selectedVisible: !selectedBox.hidden, selectedLink: openLink.getAttribute("href"), selectedName: selectedName.textContent,
        tiles: tilesOn, tileDisabled: tileBox.disabled, tileMessage: tileNote.textContent, tileLabel: tileLabel.textContent, mode, csvHref: csv.getAttribute("href"), limits: limits.textContent,
        tileLayer: tileLayer && { url: tileUrl, referrerPolicy: tileLayer.options.referrerPolicy, attribution: tileLayer.options.attribution, counts: { ...tileCounts } },
        map: map ? { zoom: map.getZoom(), size: map.getSize(), layers: layers.length, markers: markers.length, runs: runInfo.map((r) => ({ ...r })) } : null, mapMessage: mapEmpty.hidden ? "" : mapEmpty.textContent,
        cards: [...cards.entries()].map(([rid, c]) => ({
          rid, text: c.summary.textContent, label: c.canvas.getAttribute("aria-label"), box: c.box, empty: c.empty, faded: c.fig.classList.contains("is-faded"),
          spec: c.spec && { x0: c.spec.x0, x1: c.spec.x1, y0: c.spec.y0, y1: c.spec.y1, walkStart: c.spec.walkStart, walkLen: c.spec.walkLen, steps: c.spec.steps.length, colour: c.spec.colour },
        })),
        base,
      };
    },
  };
}

if (document.body && document.body.dataset.page === "compare") {
  const host = document.getElementById("compare");
  if (host) mount(host, { backLink: document.querySelector(".cmp-back") });
}
