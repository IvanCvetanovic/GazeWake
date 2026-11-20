// Stacked signal tracks on one canvas with a shared time axis, one red playhead, hover values and the zoom / pan gestures of the shared view.
// Also exports the small helpers that lanes.js uses (layout constants, view gestures, tick maths), so both panels line up exactly.
// Contract: docs/INTERFACES.md section 3 (ctx, Clock, View, bus). Windows 11 / Edge / Chrome only.

import { unitLabel } from "./units.js";

// ------------------------------------------------------------------ shared constants
export const LAYOUT = Object.freeze({
  labelW: 192,      // width of the header column (tracks) / lane header column (lanes), CSS px
  padR: 20,         // free space right of the plot (room for a scroll bar), CSS px
  toolbarH: 28,     // tool strip above the time axis (its buttons are 24 px high)
  axisRowH: 16,     // one row of time labels
  axisH: 60,        // toolbar + clock row + video row
  rowMin: 56, rowMax: 72, rowPad: 5,
  laneH: 22,
});
export const MIN_SPAN_MS = 1000;                       // same minimum window as View.set
const TIME_STEPS = [100, 200, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 900000, 1800000,
  3600000, 7200000, 14400000, 21600000, 43200000, 86400000];

export const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);

/** Small DOM helper: element with a class name and optional text. */
export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

/** CSS custom properties every panel needs (the same numbers in tracks and lanes keep the plots aligned). */
export function applyLayoutVars(node) {
  node.style.setProperty("--gw-label-w", LAYOUT.labelW + "px");
  node.style.setProperty("--gw-pad-r", LAYOUT.padR + "px");
  node.style.setProperty("--gw-axis-h", LAYOUT.axisH + "px");
  node.style.setProperty("--gw-toolbar-h", LAYOUT.toolbarH + "px");
  node.style.setProperty("--gw-lane-h", LAYOUT.laneH + "px");
}

// ------------------------------------------------------------------ search helpers (sorted typed arrays)
/** First index i in [lo, hi) with a[i] >= x. */
export function lowerBound(a, x, lo = 0, hi = a.length) {
  while (lo < hi) { const m = (lo + hi) >>> 1; if (a[m] < x) lo = m + 1; else hi = m; }
  return lo;
}
/** First index i in [lo, hi) with a[i] > x. */
export function upperBound(a, x, lo = 0, hi = a.length) {
  while (lo < hi) { const m = (lo + hi) >>> 1; if (a[m] <= x) lo = m + 1; else hi = m; }
  return lo;
}

// ------------------------------------------------------------------ axis maths
/** A "nice" step (1, 2, 5 times a power of ten) so that about `target` steps cover `range`. */
export function niceStep(range, target) {
  const raw = range / Math.max(1, target);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const f = raw / mag;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag;
}

/** Nice tick values inside [lo, hi]: {ticks, step, decimals}. */
export function niceTicks(lo, hi, target = 3) {
  if (!(hi > lo) || !Number.isFinite(lo) || !Number.isFinite(hi)) return { ticks: [], step: 1, decimals: 0 };
  const step = niceStep(hi - lo, target);
  const decimals = Math.max(0, -Math.floor(Math.log10(step) + 1e-9));
  const f = Math.pow(10, decimals);
  const ticks = [];
  for (let k = Math.ceil(lo / step - 1e-9); k * step <= hi + step * 1e-9 && ticks.length < 50; k++) ticks.push(Math.round(k * step * f) / f);
  return { ticks, step, decimals };
}

/** The tick spacing (ms) for a window: the smallest nice time step that keeps labels at least `minPx` apart. */
export function pickTimeStep(spanMs, plotW, minPx = 88) {
  const need = (spanMs * minPx) / Math.max(1, plotW);
  for (const s of TIME_STEPS) if (s >= need) return s;
  return TIME_STEPS[TIME_STEPS.length - 1];
}

/** Tick times t in [t0, t1] with (t + phase) a multiple of step. `phase` = local time of day at t = 0, so ticks fall on round clock times. */
export function tickTimes(t0, t1, step, phase = 0) {
  const out = [];
  for (let k = Math.ceil((t0 + phase) / step - 1e-9); out.length < 500; k++) {
    const t = k * step - phase;
    if (t > t1 + 1e-6) break;
    out.push(t);
  }
  return out;
}

/** Local time of day (ms) from a "14:05:33.120" style text; NaN when the text has another form. */
export function clockPhaseMs(text) {
  const m = /(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?/.exec(String(text));
  if (!m) return NaN;
  return ((+m[1] * 60 + +m[2]) * 60 + +m[3]) * 1000 + (m[4] ? Math.round(+("0." + m[4]) * 1000) : 0);
}

/** New window [t0, t1] after zooming by `factor` (< 1 = in) so that the time under the pointer (fraction `frac` of the plot width) stays put. */
export function zoomWindow(t0, t1, anchorFrac, factor, duration) {
  const span = t1 - t0;
  if (duration <= MIN_SPAN_MS) return [0, duration];
  const next = clamp(span * factor, MIN_SPAN_MS, duration);
  const anchor = t0 + anchorFrac * span;
  const n0 = clamp(anchor - anchorFrac * next, 0, duration - next);
  return [n0, n0 + next];
}

/** New window after moving by dt ms (the width stays; the window stops at the ends of the recording). */
export function panWindow(t0, t1, dt, duration) {
  const span = t1 - t0;
  const n0 = clamp(t0 + dt, 0, Math.max(0, duration - span));
  return [n0, n0 + span];
}

/** Page-flip follow: when the playhead leaves the window (or reaches its right edge) show it again, 15 % from the left. */
export function followWindow(t0, t1, t, duration) {
  const span = t1 - t0;
  if (t >= t0 && t <= t1 - 0.03 * span) return null;
  const n0 = clamp(t - 0.15 * span, 0, Math.max(0, duration - span));
  return [n0, n0 + span];
}

// ------------------------------------------------------------------ view gestures shared by tracks and lanes
/** Wheel = zoom around the pointer, shift + wheel (or sideways wheel) = move, middle button drag = move, double click = whole recording. */
export function attachViewGestures(node, ctx, opts = {}) {
  const { view, session } = ctx;
  const duration = () => session.duration_ms;
  const set = (w) => view.set(w[0], w[1]);
  let pan = null;
  const rect = () => node.getBoundingClientRect();

  const onWheel = (e) => {
    e.preventDefault();
    const r = rect();
    if (r.width < 10) return;
    const frac = clamp((e.clientX - r.left) / r.width, 0, 1);
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
    const span = view.t1 - view.t0;
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      const d = (e.deltaX || e.deltaY) * unit;
      set(panWindow(view.t0, view.t1, (d / r.width) * span, duration()));
    } else {
      set(zoomWindow(view.t0, view.t1, frac, Math.exp(e.deltaY * unit * 0.0018), duration()));
    }
  };
  const onDown = (e) => {
    if (e.button !== 1) return;
    e.preventDefault();
    pan = { x: e.clientX, t0: view.t0, t1: view.t1 };
    try { node.setPointerCapture(e.pointerId); } catch { /* a synthetic pointer cannot be captured */ }
  };
  const onMove = (e) => {
    if (!pan) return;
    const r = rect();
    set(panWindow(pan.t0, pan.t1, (-(e.clientX - pan.x) / Math.max(1, r.width)) * (pan.t1 - pan.t0), duration()));
  };
  const onUp = () => { pan = null; };
  const onDbl = () => { if (opts.reset !== false) view.set(0, duration()); };

  node.addEventListener("wheel", onWheel, { passive: false });
  node.addEventListener("pointerdown", onDown);
  node.addEventListener("pointermove", onMove);
  node.addEventListener("pointerup", onUp);
  node.addEventListener("pointercancel", onUp);
  node.addEventListener("dblclick", onDbl);
  return () => {
    node.removeEventListener("wheel", onWheel);
    node.removeEventListener("pointerdown", onDown);
    node.removeEventListener("pointermove", onMove);
    node.removeEventListener("pointerup", onUp);
    node.removeEventListener("pointercancel", onUp);
    node.removeEventListener("dblclick", onDbl);
  };
}

// ------------------------------------------------------------------ theme (CSS variables -> canvas colours)
const THEME_DEFAULTS = {
  surface: "#fcfcfb", surfaceAlt: "#f5f4f0", ink: "#0b0b0b", ink2: "#52514e", muted: "#66655f", grid: "#e8e7e1", axis: "#c3c2b7",
  walk: "rgba(42,120,214,0.09)", outside: "rgba(0,0,0,0.10)", playhead: "#d7001f", guide: "rgba(0,0,0,0.45)", select: "rgba(98,80,214,0.18)", selectEdge: "#6250d6",
};
const SERIES_DEFAULTS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];

export function readTheme(node) {
  const cs = getComputedStyle(node);
  const get = (name, dflt) => cs.getPropertyValue(name).trim() || dflt;
  const t = {};
  for (const [k, d] of Object.entries(THEME_DEFAULTS)) t[k] = get("--gw-" + k.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase()), d);
  t.series = SERIES_DEFAULTS.map((d, i) => get(`--gw-s${i + 1}`, d));
  return t;
}

/** The colour with a new alpha. Understands #rgb, #rrggbb and rgb()/rgba(). */
export function withAlpha(color, a) {
  let r, g, b;
  const c = String(color).trim();
  let m = /^#([0-9a-f]{3})$/i.exec(c);
  if (m) { [r, g, b] = m[1].split("").map((x) => parseInt(x + x, 16)); } else if ((m = /^#([0-9a-f]{6})$/i.exec(c))) { r = parseInt(m[1].slice(0, 2), 16); g = parseInt(m[1].slice(2, 4), 16); b = parseInt(m[1].slice(4, 6), 16); } else if ((m = /^rgba?\(\s*([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)/i.exec(c))) { r = +m[1]; g = +m[2]; b = +m[3]; } else return c;
  return `rgba(${Math.round(r)},${Math.round(g)},${Math.round(b)},${a})`;
}

// ------------------------------------------------------------------ series model
const finite = Number.isFinite;

function medianStep(t) {
  const n = t.length;
  const stride = Math.max(1, Math.floor(n / 2000));
  const d = [];
  for (let i = 0; i + 1 < n; i += stride) { const x = t[i + 1] - t[i]; if (x > 0) d.push(x); }
  if (!d.length) return 1000;
  d.sort((a, b) => a - b);
  return d[d.length >> 1];
}

/** Indices [start, end) of the stretches of a line series that are connected: no missing value and no time gap longer than `gap` inside. */
export function lineRuns(t, v, gap) {
  const out = [];
  let a = -1;
  for (let i = 0; i < t.length; i++) {
    const ok = finite(v[i]);
    if (!ok || (a >= 0 && t[i] - t[i - 1] > gap)) { if (a >= 0) { out.push(a, i); a = -1; } }
    if (ok && a < 0) a = i;
  }
  if (a >= 0) out.push(a, t.length);
  return Int32Array.from(out);
}

function decimalsFor(v) {
  let lo = Infinity, hi = -Infinity, allInt = true;
  for (let i = 0; i < v.length; i++) {
    const x = v[i];
    if (!finite(x)) continue;
    if (x < lo) lo = x;
    if (x > hi) hi = x;
    if (allInt && !Number.isInteger(x)) allInt = false;
  }
  if (!finite(lo) || allInt) return 0;
  const span = hi - lo;
  return span >= 100 ? 0 : span >= 2 ? 1 : span >= 0.2 ? 2 : 3;
}

/** Everything the drawing code needs to know about one track. */
export function makeSeries(meta, data, index) {
  const t = data.t_ms, v = data.v;
  const medianDt = medianStep(t);
  const s = { id: meta.id, meta, t, v, kind: meta.kind, label: meta.label, unit: unitLabel(meta.unit), index, n: t.length, medianDt,
              dt: meta.kind === "step" ? (meta.dt_ms > 0 ? meta.dt_ms : medianDt) : 0, gap: meta.kind === "line" ? medianDt * 2.5 : 0,
              decimals: decimalsFor(v) };
  s.runs = s.kind === "line" ? lineRuns(t, v, s.gap) : null;
  return s;
}

/** End of step i: its start plus dt, but never beyond the start of the next step. */
export function stepEnd(s, i) {
  const e = s.t[i] + s.dt;
  return i + 1 < s.n && s.t[i + 1] < e ? s.t[i + 1] : e;
}

/** The value of the track at time t: the step that contains t, or the nearest measurement of a line (within 1.5 sampling periods). NaN = no data. */
export function valueAt(s, t) {
  if (!s.n) return NaN;
  const j = upperBound(s.t, t) - 1;
  if (s.kind === "step") return j >= 0 && t < stepEnd(s, j) ? s.v[j] : NaN;
  let best = -1, bd = Infinity;
  for (const k of [j, j + 1]) {
    if (k < 0 || k >= s.n) continue;
    const d = Math.abs(s.t[k] - t);
    if (d < bd) { bd = d; best = k; }
  }
  return best >= 0 && bd <= 1.5 * s.medianDt ? s.v[best] : NaN;
}

/** Smallest and largest value of the track that is on screen in [tA, tB] (steps count when they overlap the window). */
export function windowStats(s, tA, tB) {
  let i0, i1;
  if (s.kind === "step") { i0 = Math.max(0, upperBound(s.t, tA - s.dt)); i1 = lowerBound(s.t, tB); } else { i0 = lowerBound(s.t, tA); i1 = upperBound(s.t, tB); }
  let min = Infinity, max = -Infinity, count = 0;
  for (let i = i0; i < i1; i++) {
    const x = s.v[i];
    if (!finite(x)) continue;
    if (s.kind === "step" && stepEnd(s, i) <= tA) continue;
    if (x < min) min = x;
    if (x > max) max = x;
    count++;
  }
  return count ? { min, max, count } : { min: NaN, max: NaN, count: 0 };
}

/**
 * Min/max decimation of the points ia..ib-1 of a connected run for a plot `nCols` pixels wide: x = (t - tA) * kx.
 * Returns the indices of the vertices to draw, in time order: per pixel column the first point, the lowest, the highest and the last one
 * (duplicates removed). So the lowest and highest value of every column are always drawn, however many points a column holds.
 * Points left of the plot fall into column -1, points right of it into column nCols.
 */
export function decimateRun(t, v, ia, ib, tA, kx, nCols) {
  const out = new Int32Array(Math.max(0, Math.min(ib - ia, 4 * (nCols + 2))));
  let n = 0, col = NaN, first = -1, last = -1, imin = -1, imax = -1;
  const flush = () => {
    if (first < 0) return;
    const a = Math.min(imin, imax), b = Math.max(imin, imax);
    out[n++] = first;
    if (a > first) out[n++] = a;
    if (b > a) out[n++] = b;
    if (last > b) out[n++] = last;
  };
  for (let i = ia; i < ib; i++) {
    const c = clamp(Math.floor((t[i] - tA) * kx), -1, nCols);
    if (c !== col) { flush(); col = c; first = last = imin = imax = i; continue; }
    if (v[i] < v[imin]) imin = i;
    if (v[i] > v[imax]) imax = i;
    last = i;
  }
  flush();
  return out.subarray(0, n);
}

/** "12.3" with the track's own number of decimals; "-0" never appears. */
export function fmtNum(x, decimals) {
  if (!finite(x)) return "no data";
  const s = x.toFixed(decimals);
  return /^-0(\.0*)?$/.test(s) ? s.slice(1) : s;
}

/** The y range for the numbers on screen: 10 % space above and below; a flat line gets a little room. null when nothing is on screen. */
export function autoRange(min, max) {
  if (!finite(min) || !finite(max)) return null;
  if (max - min < 1e-9 * Math.max(1, Math.abs(max))) { const pad = Math.max(Math.abs(max) * 0.05, 0.5); return [min - pad, max + pad]; }
  const pad = (max - min) * 0.1;
  return [min - pad, max + pad];
}

// ------------------------------------------------------------------ the panel
const AXIS_FONT = '11px "Segoe UI", system-ui, sans-serif';
const AXIS_FONT_BOLD = '600 11px "Segoe UI", system-ui, sans-serif';
const SMALL_FONT = '10px "Segoe UI", system-ui, sans-serif';

export function mount(host, ctx) {
  const { clock, view, bus, session, fmt } = ctx;
  const duration = () => session.duration_ms;

  // ---- DOM
  const root = el("div", "gw-panel gw-tracks");
  applyLayoutVars(root);
  const scroller = el("div", "gw-scroll");
  const sizer = el("div", "gw-sizer");
  const top = el("div", "gw-top");
  const toolbar = el("div", "gw-toolbar");
  const followLabel = el("label", "gw-follow");
  const followBox = el("input"); followBox.type = "checkbox";
  followLabel.append(followBox, document.createTextNode(" Follow playhead"));
  const mkBtn = (text, act, title) => { const b = el("button", "gw-btn", text); b.type = "button"; b.dataset.act = act; b.title = title; b.setAttribute("aria-label", title); return b; };
  const bOut = mkBtn("−", "out", "Zoom out"), bIn = mkBtn("+", "in", "Zoom in"), bAll = mkBtn("Whole recording", "all", "Show the whole recording (same as a double click in the plot)");
  // The hint has two lengths (css/tracks.css picks the one that fits the width of the toolbar, which the analysis drawer narrows; none when even
  // the short one does not fit): a sentence that is cut off in the middle of a word is worse than a shorter one. The tooltip has the whole text.
  const hint = el("span", "gw-hint");
  hint.title = "Wheel: zoom. Shift + wheel or middle mouse button: move. Shift + drag: mark a time span.";
  hint.append(el("span", "gw-hint-long", "Wheel: zoom. Shift + wheel or middle mouse button: move. Shift + drag: mark a time span."),
    el("span", "gw-hint-short", "Wheel: zoom. Shift + wheel: move. Shift + drag: mark."));
  toolbar.append(followLabel, bOut, bIn, bAll, hint);
  const caps = el("div", "gw-axiscap");
  caps.append(el("div", "", `Clock time (${session.tz || "local"})`), el("div", "", "Video time"));
  top.append(toolbar, caps);
  const canvas = el("canvas", "gw-plot");
  canvas.setAttribute("role", "img");
  const heads = el("div", "gw-heads");
  const tip = el("div", "gw-tip"); tip.hidden = true; tip.setAttribute("role", "tooltip");
  sizer.append(top, canvas, heads);
  scroller.append(sizer);
  root.append(scroller, tip);
  host.append(root);
  const g = canvas.getContext("2d");
  const layer = document.createElement("canvas");
  const lg = layer.getContext("2d");

  // ---- state
  const seriesCache = new Map();
  let visibleIds = (ctx.visible && ctx.visible.ids) ? [...ctx.visible.ids] : [];
  let rows = [];                        // {id, s, head, els, y, stats}
  const locked = new Map();             // track id -> [lo, hi]
  let plotW = 100, H = 100, rowH = LAYOUT.rowMax, sx = 1, sy = 1;
  let staticDirty = true, layoutDirty = true, raf = 0, destroyed = false, drawnScroll = -1;
  let theme = readTheme(root);
  let hover = null;                     // {x, y, t}
  let sel = null;                       // {t0, t1} highlighted time span
  let drag = null;
  let pendingSeek = null;
  let lastAxis = { step: 0, local: [], video: [] };
  const phase = (() => { try { const p = clockPhaseMs(fmt.localMs(0)); return finite(p) ? p : 0; } catch { return 0; } })();

  const X = (t) => ((t - view.t0) * plotW) / (view.t1 - view.t0);
  const tAt = (x) => view.t0 + (x / plotW) * (view.t1 - view.t0);
  const request = () => { if (!raf && !destroyed) raf = requestAnimationFrame(() => { raf = 0; draw(); }); };
  const dirty = () => { staticDirty = true; request(); };

  // ---- rows
  function seriesFor(meta, idx) {
    let s = seriesCache.get(meta.id);
    if (!s) { s = makeSeries(meta, ctx.data.tracks[meta.id], idx); seriesCache.set(meta.id, s); }
    return s;
  }

  function rebuildRows() {
    const want = new Set(visibleIds);
    const old = new Map(rows.map((r) => [r.id, r]));
    rows = [];
    session.tracks.forEach((meta, idx) => {
      if (!want.has(meta.id) || !ctx.data.tracks[meta.id]) return;
      const prev = old.get(meta.id);
      rows.push(prev || makeRow(seriesFor(meta, idx)));
    });
    heads.replaceChildren(...rows.map((r) => r.head));
    layoutDirty = true;
    dirty();
  }

  function makeRow(s) {
    const head = el("div", "gw-head");
    head.dataset.id = s.id;
    const sw = el("span", "gw-swatch");
    sw.style.background = `var(--gw-s${(s.index % 8) + 1})`;
    const label = el("span", "gw-head-label", s.label);
    const lock = el("button", "gw-ylock", "auto"); lock.type = "button";
    lock.setAttribute("aria-pressed", "false");
    lock.title = "Vertical scale: automatic. Click to keep it fixed.";
    const l1 = el("div", "gw-head-top"); l1.append(sw, label, lock);
    const num = el("span", "gw-num"), unit = el("span", "gw-unit", s.unit);
    const l2 = el("div", "gw-head-val"); l2.append(num, unit);
    const range = el("div", "gw-head-range");
    head.append(l1, l2, range);
    const row = { id: s.id, s, head, els: { num, unit, range, lock, label }, y: null, stats: null, shown: {} };
    lock.addEventListener("click", () => {
      if (locked.has(s.id)) locked.delete(s.id); else if (row.y) locked.set(s.id, [row.y[0], row.y[1]]);
      lock.textContent = locked.has(s.id) ? "fixed" : "auto";
      lock.setAttribute("aria-pressed", String(locked.has(s.id)));
      lock.title = locked.has(s.id) ? "Vertical scale: fixed. Click to make it automatic again." : "Vertical scale: automatic. Click to keep it fixed.";
      dirty();
    });
    head.addEventListener("pointerenter", () => showHeadTip(row));
    head.addEventListener("pointerleave", hideTip);
    return row;
  }

  // ---- measuring
  function measure() {
    const W = scroller.offsetWidth, Hh = scroller.clientHeight;
    const n = rows.length;
    const nPlotW = Math.max(60, W - LAYOUT.labelW - LAYOUT.padR);
    const nRowH = n ? clamp(Math.floor((Hh - LAYOUT.axisH) / n), LAYOUT.rowMin, LAYOUT.rowMax) : LAYOUT.rowMax;
    const dpr = window.devicePixelRatio || 1;
    const cw = Math.round(nPlotW * dpr), ch = Math.max(1, Math.round(Hh * dpr));
    if (nPlotW !== plotW || Hh !== H || nRowH !== rowH || canvas.width !== cw || canvas.height !== ch) {
      plotW = nPlotW; H = Hh; rowH = nRowH;
      canvas.width = cw; canvas.height = ch; layer.width = cw; layer.height = ch;
      canvas.style.width = plotW + "px"; canvas.style.height = H + "px";
      top.style.height = LAYOUT.axisH + "px";
      staticDirty = true;
    }
    sx = canvas.width / plotW; sy = canvas.height / Math.max(1, H);
    sizer.style.height = LAYOUT.axisH + n * rowH + "px";
    canvas.style.marginLeft = LAYOUT.labelW + "px";
    heads.style.top = LAYOUT.axisH + "px";
    rows.forEach((r, i) => { r.head.style.top = i * rowH + "px"; r.head.style.height = rowH + "px"; });
    canvas.setAttribute("aria-label", rows.length ? `Signal tracks: ${rows.map((r) => r.s.label).join(", ")}` : (session.tracks.length ? "No signal tracks are switched on" : "This recording has no signal tracks"));
    layoutDirty = false;
  }

  // ---- drawing: static layer (everything that does not move with the playhead)
  function computeAxis() {
    const span = view.t1 - view.t0;
    const step = pickTimeStep(span, plotW);
    // Where the zone name (CET / CEST) or the calendar date differs from the tick before, the label says so: after the autumn clock change the
    // axis would otherwise jump back an hour (02:59:50, then 02:00:00 CET), and a walk across midnight would show 23:59:50, 00:00:00 with no new date.
    const zoneAt = (t) => (typeof fmt.zone === "function" ? fmt.zone(t) : "");
    const dateAt = (t) => (typeof fmt.date === "function" ? fmt.date(t) : "");
    let zone = zoneAt(view.t0), day = dateAt(view.t0);
    const cl = tickTimes(view.t0, view.t1, step, phase).map((t) => {
      const base = step < 1000 ? fmt.localMs(t + 0.01) : fmt.local(t + 0.5);
      const z = zoneAt(t + 0.5), d = dateAt(t + 0.5), marks = [];
      if (z !== zone) marks.push(z);
      if (d !== day) marks.push(String(d).replace(/\s\d{4}$/, ""));
      zone = z; day = d;
      return { t, x: X(t), label: marks.length ? `${base} ${marks.join(" ")}` : base, marked: marks.length > 0 };
    });
    const vd = tickTimes(view.t0, view.t1, step, 0).map((t) => ({ t, x: X(t), label: step < 1000 ? fmt.video(t + 0.01) : String(fmt.video(t + 0.5)).replace(/\.\d+$/, "") }));
    lastAxis = { step, local: cl, video: vd };
    return lastAxis;
  }

  function renderStatic() {
    theme = readTheme(root);
    const c = lg;
    c.setTransform(sx, 0, 0, sy, 0, 0);
    c.clearRect(0, 0, plotW, H);
    c.fillStyle = theme.surface; c.fillRect(0, 0, plotW, H);
    const axis = computeAxis();
    const scrollTop = scroller.scrollTop;
    const kx = plotW / (view.t1 - view.t0);
    rows.forEach((r, i) => { r.head.style.visibility = i * rowH < scrollTop - 0.5 ? "hidden" : ""; });
    // rows
    c.save(); c.beginPath(); c.rect(0, LAYOUT.axisH, plotW, H - LAYOUT.axisH); c.clip();
    rows.forEach((r, i) => drawRow(c, r, i, LAYOUT.axisH + i * rowH - scrollTop, axis, kx));
    if (!rows.length) {
      c.fillStyle = theme.muted; c.font = AXIS_FONT; c.textAlign = "center"; c.textBaseline = "middle";
      c.fillText(session.tracks.length ? "No signal tracks are switched on. Tick a signal in the list on the left to see it here." : "This recording has no signal tracks.", plotW / 2, LAYOUT.axisH + 40);
    }
    c.restore();
    drawAxis(c, axis);
    updateRangeTexts();
    staticDirty = false;
    drawnScroll = scrollTop;
  }

  function drawRow(c, r, i, y0, axis, kx) {
    if (y0 + rowH < LAYOUT.axisH || y0 > H) { computeRowRange(r); return; }      // scrolled out of sight: only the header numbers are needed
    const s = r.s;
    c.save();
    c.beginPath(); c.rect(0, y0, plotW, rowH); c.clip();
    c.fillStyle = i % 2 ? theme.surfaceAlt : theme.surface; c.fillRect(0, y0, plotW, rowH);
    // outside of the recording and the walk window
    const xa = X(0), xb = X(duration());
    c.fillStyle = theme.outside;
    if (xa > 0) c.fillRect(0, y0, Math.min(plotW, xa), rowH);
    if (xb < plotW) c.fillRect(Math.max(0, xb), y0, plotW - Math.max(0, xb), rowH);
    if (session.walk) {
      const wa = clamp(X(session.walk.start_ms), 0, plotW), wb = clamp(X(session.walk.end_ms), 0, plotW);
      if (wb > wa) { c.fillStyle = theme.walk; c.fillRect(wa, y0, wb - wa, rowH); }
    }
    // vertical grid (clock ticks)
    c.strokeStyle = theme.grid; c.lineWidth = 1; c.beginPath();
    for (const k of axis.local) { const x = Math.round(k.x * sx) / sx + 0.5 / sx; c.moveTo(x, y0); c.lineTo(x, y0 + rowH); }
    c.stroke();
    const yr = computeRowRange(r);
    const pt = y0 + LAYOUT.rowPad, pb = y0 + rowH - LAYOUT.rowPad;
    if (!yr) {
      c.fillStyle = theme.muted; c.font = AXIS_FONT; c.textAlign = "center"; c.textBaseline = "middle";
      c.fillText("no data in this part of the recording", plotW / 2, y0 + rowH / 2);
    } else {
      const [lo, hi] = yr;
      const Y = (val) => pb - ((val - lo) / (hi - lo)) * (pb - pt);
      // horizontal grid and tick labels
      const nt = niceTicks(lo, hi, rowH >= 64 ? 3 : 2);
      c.font = SMALL_FONT; c.textAlign = "left"; c.textBaseline = "alphabetic";
      for (const v of nt.ticks) {
        const y = Math.round(Y(v) * sy) / sy + 0.5 / sy;
        if (y < y0 + 2 || y > y0 + rowH - 2) continue;
        c.strokeStyle = theme.grid; c.beginPath(); c.moveTo(0, y); c.lineTo(plotW, y); c.stroke();
        if (y - 3 > y0 + 8) {                           // label sits just above its grid line, with a halo so that data lines do not hide it
          const txt = fmtNum(v, nt.decimals);
          c.lineJoin = "round"; c.lineWidth = 3; c.strokeStyle = i % 2 ? theme.surfaceAlt : theme.surface; c.strokeText(txt, 3, y - 2);
          c.lineWidth = 1; c.fillStyle = theme.muted; c.fillText(txt, 3, y - 2);
        }
      }
      const color = theme.series[s.index % theme.series.length];
      if (s.kind === "step") drawSteps(c, s, Y, color, pb); else drawLine(c, s, Y, color, kx);
    }
    c.strokeStyle = theme.axis; c.lineWidth = 1; c.beginPath(); const yb = Math.round((y0 + rowH) * sy) / sy - 0.5 / sy; c.moveTo(0, yb); c.lineTo(plotW, yb); c.stroke();
    c.restore();
  }

  /** The y range of a row for the current window (or its fixed range); also stores the numbers shown in the header. */
  function computeRowRange(r) {
    r.stats = windowStats(r.s, view.t0, view.t1);
    r.y = locked.get(r.id) || autoRange(r.stats.min, r.stats.max);
    return r.y;
  }

  function drawSteps(c, s, Y, color, pb) {
    const t = s.t, v = s.v;
    const i0 = Math.max(0, upperBound(t, view.t0 - s.dt)), i1 = lowerBound(t, view.t1);
    if (i1 - i0 > 1.5 * plotW) {                       // more steps than pixels: one bar from lowest to highest value per pixel column
      const mn = new Float64Array(Math.ceil(plotW) + 1).fill(NaN), mx = new Float64Array(mn.length).fill(NaN);
      for (let i = i0; i < i1; i++) {
        const val = v[i]; if (!finite(val)) continue;
        const a = clamp(Math.floor(X(t[i])), 0, mn.length - 1), b = clamp(Math.floor(X(stepEnd(s, i)) - 1e-6), a, mn.length - 1);
        for (let col = a; col <= b; col++) { if (!(val >= mn[col])) mn[col] = val; if (!(val <= mx[col])) mx[col] = val; }
      }
      c.fillStyle = color;
      for (let col = 0; col < mn.length; col++) { if (!finite(mn[col])) continue; const ya = Y(mx[col]), yb = Y(mn[col]); c.fillRect(col, ya - 0.75, 1, Math.max(1.5, yb - ya + 1.5)); }
      return;
    }
    const fillA = withAlpha(color, 0.16);
    c.beginPath();
    let prevEnd = NaN;
    const rects = [];
    for (let i = i0; i < i1; i++) {
      const val = v[i];
      if (!finite(val)) { prevEnd = NaN; continue; }
      const e0 = stepEnd(s, i), xs = X(t[i]), xe = X(e0), y = Y(val);
      if (Math.abs(prevEnd - t[i]) < 1e-6) c.lineTo(xs, y); else c.moveTo(xs, y);
      c.lineTo(xe, y);
      prevEnd = e0;
      if (y < pb) rects.push(Math.round(xs * sx) / sx, y, Math.round(xe * sx) / sx, pb);
    }
    c.lineWidth = 2; c.lineJoin = "miter"; c.strokeStyle = color; c.stroke();
    c.fillStyle = fillA; c.beginPath();
    for (let k = 0; k < rects.length; k += 4) c.rect(rects[k], rects[k + 1] + 1, rects[k + 2] - rects[k], rects[k + 3] - rects[k + 1] - 1);
    c.fill();
  }

  function drawLine(c, s, Y, color, kx) {
    const t = s.t, v = s.v, runs = s.runs;
    c.strokeStyle = color; c.fillStyle = color; c.lineWidth = 1.5; c.lineJoin = "round"; c.lineCap = "round";
    c.beginPath();
    for (let q = 0; q < runs.length; q += 2) {
      const a = runs[q], b = runs[q + 1];
      if (t[b - 1] < view.t0 - s.gap || t[a] > view.t1 + s.gap) continue;
      const ia = Math.max(a, lowerBound(t, view.t0, a, b) - 1), ib = Math.min(b, upperBound(t, view.t1, a, b) + 1);
      if (ib - ia < 1) continue;
      if (ib - ia === 1) { c.moveTo(X(t[ia]) + 1.2, Y(v[ia])); c.arc(X(t[ia]), Y(v[ia]), 1.2, 0, 6.2832); continue; }
      const idx = decimateRun(t, v, ia, ib, view.t0, kx, Math.ceil(plotW));
      for (let k = 0; k < idx.length; k++) { const j = idx[k]; if (k) c.lineTo(X(t[j]), Y(v[j])); else c.moveTo(X(t[j]), Y(v[j])); }
    }
    c.stroke();
  }

  function drawAxis(c, axis) {
    const y0 = LAYOUT.toolbarH;
    c.save();
    c.beginPath(); c.rect(0, 0, plotW, LAYOUT.axisH); c.clip();
    c.fillStyle = theme.surface; c.fillRect(0, 0, plotW, LAYOUT.axisH);
    c.font = AXIS_FONT; c.textBaseline = "middle";
    const put = (ticks, rowY, tickY) => {
      c.strokeStyle = theme.axis; c.fillStyle = theme.ink2; c.lineWidth = 1;
      c.beginPath();
      for (const k of ticks) { const x = Math.round(k.x * sx) / sx + 0.5 / sx; c.moveTo(x, tickY); c.lineTo(x, tickY + 4); }
      c.stroke();
      // labels left to right; a longer, marked label (clock change, new day) wins over a plain neighbour it would run into
      const placed = [];
      for (const k of ticks) {
        c.font = k.marked ? AXIS_FONT_BOLD : AXIS_FONT;
        const w = c.measureText(k.label).width;
        const x = clamp(k.x - w / 2, 1, plotW - w - 1);
        const last = placed[placed.length - 1];
        if (last && x < last.x + last.w + 4) {
          if (!k.marked) continue;
          if (last.marked) continue;
          placed.pop();
        }
        placed.push({ x, w, label: k.label, marked: !!k.marked });
      }
      c.textAlign = "left";
      for (const p of placed) { c.font = p.marked ? AXIS_FONT_BOLD : AXIS_FONT; c.fillText(p.label, p.x, rowY); }
      c.font = AXIS_FONT;
    };
    put(axis.local, y0 + 7, y0 + 12);
    put(axis.video, y0 + LAYOUT.axisRowH + 7, y0 + LAYOUT.axisRowH + 12);
    if (session.walk) {                                 // the walk window as a bar at the bottom edge of the axis
      const wa = clamp(X(session.walk.start_ms), 0, plotW), wb = clamp(X(session.walk.end_ms), 0, plotW);
      if (wb > wa) { c.fillStyle = theme.selectEdge; c.globalAlpha = 0.55; c.fillRect(wa, LAYOUT.axisH - 3, wb - wa, 3); c.globalAlpha = 1; }
    }
    c.strokeStyle = theme.axis; c.beginPath(); const yb = LAYOUT.axisH - 0.5 / sy; c.moveTo(0, yb); c.lineTo(plotW, yb); c.stroke();
    c.restore();
  }

  function updateRangeTexts() {
    for (const r of rows) {
      const st = r.stats, d = r.s.decimals;
      const txt = st && st.count ? `min ${fmtNum(st.min, d)}  ·  max ${fmtNum(st.max, d)}` : "no data in view";
      if (r.shown.range !== txt) { r.els.range.textContent = txt; r.shown.range = txt; }
    }
  }

  // ---- drawing: the dynamic layer (playhead, hover guide, selected time span)
  function draw() {
    if (destroyed) return;
    flushSeek();
    if (layoutDirty) measure();
    if (H < 20) return;
    if (staticDirty || scroller.scrollTop !== drawnScroll) renderStatic();      // the scroll event may come a frame later than the new offset
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, canvas.width, canvas.height);
    g.drawImage(layer, 0, 0);
    g.setTransform(sx, 0, 0, sy, 0, 0);
    const yEnd = Math.min(H, LAYOUT.axisH + rows.length * rowH - scroller.scrollTop);      // overlays stop below the last row
    const yTop = LAYOUT.toolbarH, hh = yEnd - yTop;
    if (sel) {
      const a = clamp(X(sel.t0), 0, plotW), b = clamp(X(sel.t1), 0, plotW);
      g.fillStyle = theme.select; g.fillRect(a, yTop, Math.max(2, b - a), hh);
      g.fillStyle = theme.selectEdge; g.fillRect(a, yTop, 1, hh); g.fillRect(Math.max(a, b - 1), yTop, 1, hh);
    }
    if (hover && !drag) {
      const x = Math.round(hover.x * sx) / sx + 0.5 / sx;
      g.fillStyle = theme.guide; g.fillRect(x - 0.5 / sx, yTop, 1 / sx, hh);
      rows.forEach((r, i) => {
        const v = valueAt(r.s, hover.t), yr = r.y;
        if (!finite(v) || !yr) return;
        const y0 = LAYOUT.axisH + i * rowH - scroller.scrollTop, pt = y0 + LAYOUT.rowPad, pb = y0 + rowH - LAYOUT.rowPad;
        const y = pb - ((v - yr[0]) / (yr[1] - yr[0])) * (pb - pt);
        if (y < LAYOUT.axisH || y > H) return;
        g.fillStyle = theme.series[r.s.index % theme.series.length]; g.strokeStyle = theme.surface; g.lineWidth = 2;
        g.beginPath(); g.arc(hover.x, clamp(y, y0 + 2, y0 + rowH - 2), 3.5, 0, 6.2832); g.stroke(); g.fill();
      });
    }
    const px = X(clock.t);
    if (px >= -2 && px <= plotW + 2) {
      const dx = Math.round(px * sx);                      // snapped to whole device pixels: the line is exactly 2 device pixels wide
      g.fillStyle = theme.playhead; g.fillRect((dx - 1) / sx, yTop, 2 / sx, hh);
      g.beginPath(); g.moveTo(px - 5, LAYOUT.axisH - 7); g.lineTo(px + 5, LAYOUT.axisH - 7); g.lineTo(px, LAYOUT.axisH - 1); g.closePath(); g.fill();
    }
    updateHeads();
  }

  function updateHeads() {
    const t = clock.t;
    for (const r of rows) {
      const v = valueAt(r.s, t), txt = fmtNum(v, r.s.decimals), empty = !finite(v);
      if (r.shown.num !== txt) { r.els.num.textContent = txt; r.shown.num = txt; r.els.num.classList.toggle("is-empty", empty); r.els.unit.hidden = empty; }
    }
  }

  // ---- tooltips (hover values, alignment notes)
  function placeTip(cx, cy) {
    tip.hidden = false;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    tip.style.left = clamp(cx + 14 + w > vw - 4 ? cx - 14 - w : cx + 14, 4, Math.max(4, vw - w - 4)) + "px";
    tip.style.top = clamp(cy - h / 2, 4, Math.max(4, vh - h - 4)) + "px";
  }
  function hideTip() { tip.hidden = true; }
  function showHeadTip(row) {
    const m = row.s.meta;
    tip.replaceChildren();
    tip.append(el("strong", "", `${m.label}${m.unit ? " (" + unitLabel(m.unit) + ")" : ""}`), el("div", "gw-tip-sub", m.group || ""),
               el("div", "", "Time alignment: " + (m.align || "not stated")));
    if (m.description) tip.append(el("div", "gw-tip-sub", m.description));
    const rc = row.head.getBoundingClientRect();
    placeTip(rc.right, rc.top + rc.height / 2);
  }
  function showHoverTip(e) {
    tip.replaceChildren();
    tip.append(el("strong", "", `${fmt.localMs(hover.t)}  ·  video ${fmt.video(hover.t)}`));
    const rc = canvas.getBoundingClientRect();
    const rowIdx = Math.floor((e.clientY - rc.top - LAYOUT.axisH + scroller.scrollTop) / rowH);
    rows.forEach((r, i) => {
      const v = valueAt(r.s, hover.t);
      const line = el("div", "gw-tip-row" + (i === rowIdx ? " is-current" : ""));
      const sw = el("span", "gw-swatch"); sw.style.background = `var(--gw-s${(r.s.index % 8) + 1})`;
      line.append(sw, el("span", "gw-tip-name", r.s.label), el("span", "gw-tip-val", finite(v) ? `${fmtNum(v, r.s.decimals)} ${r.s.unit}`.trim() : "no data"));
      tip.append(line);
    });
    placeTip(e.clientX, e.clientY);
  }

  // ---- pointer input on the plot
  function xOf(e) { return clamp(e.clientX - canvas.getBoundingClientRect().left, 0, plotW); }
  function seekNow(t) { clock.seek(clamp(t, 0, duration()), "tracks"); }
  function flushSeek() { if (pendingSeek != null) { const t = pendingSeek; pendingSeek = null; seekNow(t); } }
  function setSel(next, announce) {
    sel = next;
    if (announce) bus.dispatchEvent(new CustomEvent("select", { detail: next ? { t0_ms: next.t0, t1_ms: next.t1, source: "tracks" } : { t0_ms: null, t1_ms: null, source: "tracks" } }));
    request();
  }

  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    hideTip();
    const t = tAt(xOf(e));
    try { canvas.setPointerCapture(e.pointerId); } catch { /* a synthetic pointer cannot be captured */ }
    if (e.shiftKey) { drag = { mode: "select", t0: t }; setSel({ t0: t, t1: t }, false); return; }
    drag = { mode: "seek" };
    if (sel) setSel(null, true);
    seekNow(t);
  });
  canvas.addEventListener("pointermove", (e) => {
    const x = xOf(e), t = tAt(x);
    if (drag) {
      if (drag.mode === "seek") { pendingSeek = t; request(); } else { setSel({ t0: Math.min(drag.t0, t), t1: Math.max(drag.t0, t) }, false); }
      return;
    }
    if ((e.buttons & 4) === 4) return;                       // moving with the middle button: view gestures handle it
    hover = { x, t };
    showHoverTip(e);
    request();
  });
  const endDrag = (e) => {
    if (!drag) return;
    const d = drag; drag = null;
    if (d.mode === "seek") { pendingSeek = null; seekNow(tAt(xOf(e))); return; }
    const tn = tAt(xOf(e));
    const a = Math.min(d.t0, tn), b = Math.max(d.t0, tn);
    const minSpan = ((view.t1 - view.t0) / plotW) * 3;
    setSel(b - a >= minSpan ? { t0: Math.max(0, a), t1: Math.min(duration(), b) } : null, true);
  };
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", () => { drag = null; pendingSeek = null; request(); });
  canvas.addEventListener("pointerleave", () => { if (!drag) { hover = null; hideTip(); request(); } });
  const detachGestures = attachViewGestures(canvas, ctx);

  // ---- toolbar
  followBox.checked = !!view.follow;
  followBox.addEventListener("change", () => { view.follow = followBox.checked; if (view.follow) onTime(); });
  toolbar.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-act]");
    if (!b) return;
    const act = b.dataset.act;
    if (act === "all") view.set(0, duration());
    else { const w = zoomWindow(view.t0, view.t1, 0.5, act === "in" ? 0.6 : 1 / 0.6, duration()); view.set(w[0], w[1]); }
  });

  // ---- events from the rest of the app
  function onTime() {
    if (view.follow) {
      const w = followWindow(view.t0, view.t1, clock.t, duration());
      if (w) { view.set(w[0], w[1]); return; }
    }
    request();
  }
  const onView = () => { followBox.checked = !!view.follow; dirty(); };
  const onVisible = (e) => { visibleIds = [...((e.detail && e.detail.ids) || [])]; rebuildRows(); };
  const onSelect = (e) => {
    const d = e.detail || {};
    if (d.source === "tracks") return;
    sel = finite(d.t0_ms) ? { t0: d.t0_ms, t1: finite(d.t1_ms) ? d.t1_ms : d.t0_ms } : null;
    request();
  };
  // The shell replaced the arrays of ctx.data.tracks IN PLACE (data:reload, e.g. after the user shifted a source in the Alignment tab): what was worked out
  // from the old arrays (the series with its time array, step width, runs and number of decimals) is made again; the fixed vertical scales are kept.
  const onReloaded = () => {
    seriesCache.clear();
    for (const r of rows) {
      const data = ctx.data.tracks[r.id];
      if (data) r.s = makeSeries(r.s.meta, data, r.s.index);
      r.shown = {};                                         // the numbers in the header are written again
    }
    dirty();
  };
  const onScroll = () => { staticDirty = true; draw(); };
  const onWindowResize = () => { layoutDirty = true; dirty(); };
  clock.addEventListener("time", onTime);
  clock.addEventListener("seek", request);
  view.addEventListener("view", onView);
  bus.addEventListener("tracks:visible", onVisible);
  bus.addEventListener("select", onSelect);
  bus.addEventListener("data:reloaded", onReloaded);
  scroller.addEventListener("scroll", onScroll);
  window.addEventListener("resize", onWindowResize);
  const ro = new ResizeObserver(() => { layoutDirty = true; dirty(); });
  ro.observe(root);
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  mq.addEventListener("change", dirty);
  const mo = new MutationObserver(dirty);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });

  rebuildRows();

  return {
    resize() { layoutDirty = true; dirty(); },
    destroy() {
      destroyed = true;
      if (raf) cancelAnimationFrame(raf);
      clock.removeEventListener("time", onTime);
      clock.removeEventListener("seek", request);
      view.removeEventListener("view", onView);
      bus.removeEventListener("tracks:visible", onVisible);
      bus.removeEventListener("select", onSelect);
      bus.removeEventListener("data:reloaded", onReloaded);
      window.removeEventListener("resize", onWindowResize);
      mq.removeEventListener("change", dirty);
      ro.disconnect(); mo.disconnect(); detachGestures();
      root.remove();
    },
    /** Used by the self-test only: geometry and a synchronous redraw. */
    probe: {
      canvas, scroller, root, tip, heads,
      flush() { draw(); },
      geometry() {
        return { plotW, H, sx, sy, rowH, axisH: LAYOUT.axisH, scrollTop: scroller.scrollTop, rect: canvas.getBoundingClientRect(),
                 rows: rows.map((r, i) => ({ id: r.id, top: LAYOUT.axisH + i * rowH, height: rowH, y: r.y, stats: r.stats, locked: locked.has(r.id) })) };
      },
      axis() { return lastAxis; },
      series(id) { const r = rows.find((q) => q.id === id); return r ? r.s : null; },
      selection() { return sel; },
      pixel(x, y) { draw(); const d = g.getImageData(Math.round(x * sx), Math.round(y * sy), 1, 1).data; return [d[0], d[1], d[2], d[3]]; },
    },
  };
}
