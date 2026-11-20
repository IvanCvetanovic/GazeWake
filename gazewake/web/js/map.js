// Map panel: the GPS route on a Leaflet map with a marker that follows the shared clock.
//
//   import { mount } from "./map.js";   const panel = mount(hostElement, ctx);   panel.resize();   panel.destroy();
//
// Rules (docs/INTERFACES.md): the route is drawn WITHOUT map tiles by default (works offline, tells nobody anything); a switch at the bottom
// loads OpenStreetMap tiles on request and remembers the choice (localStorage "gazewake.tiles"). Everything here reads only the contract:
// ctx.session (walk, tracks), ctx.data (route, tracks), ctx.clock (t, seek, events "seek"/"time"), ctx.bus, ctx.fmt.
// Besides mount() the module exports its pure helper functions (colour scale, interpolation, nearest fix) so that they can be tested on their own.
import "../vendor/leaflet/leaflet.js";                     // plain script that sets window.L; importing it keeps mount() synchronous
import { unitLabel } from "./units.js";

const L = window.L;
// Leaflet 1.9.4 can still run a queued canvas redraw after the map was removed ("Cannot read properties of undefined (reading 'save')"); such a
// redraw has nothing left to draw on, so it is skipped.
for (const name of ["_update", "_redraw", "_updatePaths", "_draw"]) {
  const original = L.Canvas.prototype[name];
  if (typeof original === "function") L.Canvas.prototype[name] = function (...args) { return this._ctx ? original.apply(this, args) : undefined; };
}

export const GAP_MS = 5000;                                  // fixes this far apart or more are not joined: the marker holds still and is marked stale
export const TILE_KEY = "gazewake.tiles";                    // localStorage: "1" = show the OpenStreetMap background
export const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
// Measured 2026-10 in Edge 155 against tile.openstreetmap.org from a http://127.0.0.1:<port>/ page (see vendor/leaflet/README.md): every
// combination of page policy (origin / no-referrer / default) and layer option answered 200 with real tiles, so OpenStreetMap does not refuse a
// local page. 'origin' sends the page's origin only, as docs/INTERFACES.md requires, whatever the page itself was served with (the secret
// token is in the path and never leaves the PC). Leaflet 1.9.4 puts the option on every tile <img> as its referrerPolicy.
const TILE_REFERRER_POLICY = "origin";
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors';
const TILE_LABEL = "Show map background (loads tiles from OpenStreetMap - needs internet and tells OpenStreetMap which area you look at)";
const TILE_FAILED = "The map background could not be loaded. Check the internet connection, or switch the background off to use the plain route.";
const PICK_TOLERANCE_PX = 14;                                // a click or hover within this many pixels of the route counts as "on the route"
export const BINS = 48;                                      // colour steps of a coloured route (neighbouring fixes of one step are drawn as one line)

// ---- colours: the project's chart palette. One hue ramp (blue) for magnitude; the dark ramp is flipped so that "more" is always more vivid.
export const PALETTE = {
  light: {
    route: "#2a78d6", faint: "#86b6ef", casing: "rgba(11,11,11,0.28)", live: "#eb6834", ring: "#fcfcfb", stale: "#898781", start: "#008300",
    end: "#0b0b0b", gap: "#898781", novalue: "#898781", hover: "#0b0b0b", highlight: "#eda100",
    ramp: ["#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"],
  },
  dark: {
    route: "#3987e5", faint: "#184f95", casing: "rgba(240,239,236,0.30)", live: "#d95926", ring: "#f0efec", stale: "#898781", start: "#199e70",
    end: "#f0efec", gap: "#898781", novalue: "#898781", hover: "#f0efec", highlight: "#c98500",
    ramp: ["#184f95", "#1c5cab", "#256abf", "#2a78d6", "#3987e5", "#5598e7", "#6da7ec", "#86b6ef", "#9ec5f4", "#b7d3f6"],
  },
};

// =====================================================================================================================================
// Pure helpers (no DOM, no Leaflet)
// =====================================================================================================================================
function parseHex(h) { return [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)); }
function toHex(rgb) { return "#" + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join(""); }

/** Colour of the sequential ramp at position u (0 = lowest value, 1 = highest), by linear mixing between the palette steps. */
export function rampColour(mode, u) {
  const r = PALETTE[mode].ramp;
  const x = Math.min(1, Math.max(0, u)) * (r.length - 1);
  const i = Math.min(r.length - 2, Math.floor(x));
  const a = parseHex(r[i]), b = parseHex(r[i + 1]), f = x - i;
  return toHex(a.map((v, k) => v + (b[k] - v) * f));
}

/** Where v lies between min and max as 0..1 (clamped). NaN for a missing value; 0.5 when min and max are equal (nothing to compare). */
export function scaleFraction(v, min, max) {
  if (!Number.isFinite(v)) return NaN;
  if (!(max > min)) return 0.5;
  return Math.min(1, Math.max(0, (v - min) / (max - min)));
}

/** Colour step 0..BINS-1 of a fraction, or -1 for NaN (no value). */
export function binOf(frac) { return Number.isNaN(frac) ? -1 : Math.min(BINS - 1, Math.floor(frac * BINS)); }

/** Colour of a step; step 0 is exactly the first ramp colour and step BINS-1 exactly the last. Step -1 (no value) is grey. */
export function binColour(mode, bin) { return bin < 0 ? PALETTE[mode].novalue : rampColour(mode, bin / (BINS - 1)); }

/** Number text for the legend: as many decimals as the range needs to tell values apart (-0 never shows). */
export function formatValue(v, min, max) {
  const range = max - min;
  const d = !(range > 0) ? (Math.abs(min) >= 100 ? 0 : 1) : range >= 20 ? 0 : range >= 2 ? 1 : range >= 0.2 ? 2 : 3;
  const s = v.toFixed(d);
  return /^-0(\.0+)?$/.test(s) ? s.slice(1) : s;
}

/** First index whose value is greater than x in a sorted array (binary search). */
export function upperBound(arr, x, n = arr.length) {
  let lo = 0, hi = n;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] <= x) lo = mid + 1; else hi = mid;
  }
  return lo;
}

/** The usable part of ctx.data.route as typed arrays sorted by time: fixes without a time or a valid position are dropped. null when nothing is left. */
export function cleanRoute(raw) {
  if (!raw || !raw.t_ms || !raw.lat || !raw.lon) return null;
  const keep = [];
  for (let i = 0; i < raw.t_ms.length; i++) {
    const la = raw.lat[i], lo = raw.lon[i];
    // (0, 0) is what a phone reports when it has no fix; a walk in Vienna is never there, so such a fix is "no position", not a point off the coast of Africa
    if (Number.isFinite(raw.t_ms[i]) && Number.isFinite(la) && Number.isFinite(lo) && Math.abs(la) <= 90 && Math.abs(lo) <= 180 && !(la === 0 && lo === 0)) keep.push(i);
  }
  if (!keep.length) return null;
  for (let k = 1; k < keep.length; k++) {
    if (raw.t_ms[keep[k]] < raw.t_ms[keep[k - 1]]) { keep.sort((a, b) => raw.t_ms[a] - raw.t_ms[b] || a - b); break; }
  }
  const n = keep.length;
  const out = { n, t: new Float64Array(n), lat: new Float64Array(n), lon: new Float64Array(n), speed: new Float64Array(n), hacc: new Float64Array(n) };
  keep.forEach((src, k) => {
    out.t[k] = raw.t_ms[src]; out.lat[k] = raw.lat[src]; out.lon[k] = raw.lon[src];
    out.speed[k] = raw.speed_ms && Number.isFinite(raw.speed_ms[src]) ? raw.speed_ms[src] : NaN;
    out.hacc[k] = raw.hacc_m && Number.isFinite(raw.hacc_m[src]) ? raw.hacc_m[src] : NaN;
  });
  return out;
}

/**
 * Where the walker is at time t, by linear interpolation between the two fixes around t - but only when they are less than maxGapMs apart.
 * state: "live" (a real or interpolated position), "stale" (inside a longer hole: held at the last fix before it), "before" (t is earlier than the
 * first fix: the first fix is returned), "after" (later than the last fix: the last fix is returned). i = index of the fix at or before t (0 for "before").
 */
export function positionAt(route, t, maxGapMs = GAP_MS) {
  const { n } = route;
  if (!(t >= route.t[0])) return { state: "before", lat: route.lat[0], lon: route.lon[0], i: 0, gap_ms: 0 };
  if (t > route.t[n - 1]) return { state: "after", lat: route.lat[n - 1], lon: route.lon[n - 1], i: n - 1, gap_ms: 0 };
  const i = upperBound(route.t, t, n) - 1;
  if (i >= n - 1) return { state: "live", lat: route.lat[n - 1], lon: route.lon[n - 1], i: n - 1, gap_ms: 0 };
  const span = route.t[i + 1] - route.t[i];
  if (span >= maxGapMs && t > route.t[i]) return { state: "stale", lat: route.lat[i], lon: route.lon[i], i, gap_ms: span };   // exactly at a fix the position is real
  const f = span > 0 ? (t - route.t[i]) / span : 0;
  return { state: "live", lat: route.lat[i] + f * (route.lat[i + 1] - route.lat[i]), lon: route.lon[i] + f * (route.lon[i + 1] - route.lon[i]), i, gap_ms: 0 };
}

/**
 * The fix nearest to the point (mx, my) among fixes at pixel positions xy = [x0, y0, x1, y1, ...]. routeDist is the distance to the drawn route
 * (the polyline through the fixes), fixDist the distance to the nearest fix itself.
 */
export function nearestFix(xy, n, mx, my) {
  let best = -1, bestD2 = Infinity, segD2 = Infinity;
  for (let i = 0; i < n; i++) {
    const x = xy[2 * i], y = xy[2 * i + 1];
    const d2 = (x - mx) * (x - mx) + (y - my) * (y - my);
    if (d2 < bestD2) { bestD2 = d2; best = i; }
    if (i + 1 < n) {
      const dx = xy[2 * i + 2] - x, dy = xy[2 * i + 3] - y, len2 = dx * dx + dy * dy;
      const u = len2 > 0 ? Math.min(1, Math.max(0, ((mx - x) * dx + (my - y) * dy) / len2)) : 0;
      const px = x + u * dx - mx, py = y + u * dy - my;
      segD2 = Math.min(segD2, px * px + py * py);
    }
  }
  return { index: best, fixDist: Math.sqrt(bestD2), routeDist: Math.sqrt(Math.min(segD2, bestD2)) };
}

/** A track (session.tracks entry + ctx.data.tracks entry) ready for trackValueAt. */
export function prepareTrack(meta, data) {
  const n = Math.min(data.t_ms.length, data.v.length);
  let maxGap = Infinity;
  if (meta.kind !== "step" && n > 1) {                      // a line is not drawn across a hole: allow 5x the usual spacing (at least 1 s)
    const d = [], skip = Math.max(1, Math.floor((n - 1) / 400));
    for (let i = 0; i + 1 < n; i += skip) d.push(data.t_ms[i + 1] - data.t_ms[i]);
    d.sort((a, b) => a - b);
    maxGap = Math.max(1000, 5 * d[d.length >> 1]);
  }
  return { kind: meta.kind, dt: Number.isFinite(meta.dt_ms) && meta.dt_ms > 0 ? meta.dt_ms : NaN, t: data.t_ms, v: data.v, n, maxGap };
}

/** Value of a prepared track at time t: step tracks give the value of the step that covers t, line tracks interpolate; NaN where there is nothing. */
export function trackValueAt(trk, t) {
  if (!trk.n || !Number.isFinite(t)) return NaN;
  const i = upperBound(trk.t, t, trk.n) - 1;
  if (i < 0) return NaN;
  if (trk.kind === "step") {
    const width = trk.dt > 0 ? trk.dt : i + 1 < trk.n ? trk.t[i + 1] - trk.t[i] : 0;
    return t < trk.t[i] + width || t === trk.t[i] ? trk.v[i] : NaN;
  }
  if (t === trk.t[i]) return trk.v[i];
  if (i === trk.n - 1) return NaN;
  const a = trk.v[i], b = trk.v[i + 1], span = trk.t[i + 1] - trk.t[i];
  if (!Number.isFinite(a) || !Number.isFinite(b) || span > trk.maxGap) return NaN;
  return span > 0 ? a + ((t - trk.t[i]) / span) * (b - a) : a;
}

// =====================================================================================================================================
// The panel
// =====================================================================================================================================
const STYLE_URL = new URL("../css/map.css", import.meta.url).href;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function ensureStyleLink() {
  const have = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === STYLE_URL);
  if (!have) {
    const link = el("link");
    link.rel = "stylesheet";
    link.href = STYLE_URL;
    document.head.appendChild(link);
  }
}

/** Calls go() once the panel's stylesheets are in effect (or after 3 s regardless), so that Leaflet measures a laid-out container. */
function whenStyled(root, probe, go) {
  let tries = 0, timer = 0;
  const ready = () => getComputedStyle(root).getPropertyValue("--gwmap-theme").trim() !== "" && getComputedStyle(probe).overflow === "hidden";
  const tick = () => {
    timer = 0;
    if (ready() || ++tries > 120) go(); else timer = setTimeout(tick, 25);
  };
  tick();
  return () => clearTimeout(timer);
}

function readTilePref() {
  try { return localStorage.getItem(TILE_KEY) === "1"; } catch (e) { return false; }      // blocked storage: the default (off) applies
}
function writeTilePref(on) {
  try { localStorage.setItem(TILE_KEY, on ? "1" : "0"); } catch (e) { /* blocked storage: the choice just is not remembered */ }
}

/**
 * Mounts the map panel into `host`. Returns {resize, destroy} as the contract demands, plus state() (a read-only snapshot, used by the self-test) and
 * `map` (the Leaflet map once it exists, for debugging). `options.tileUrl` replaces the tile address (self-test only); `ready` is a promise that
 * resolves when the map has been built.
 */
export function mount(host, ctx, options = {}) {
  const route = cleanRoute(ctx.data && ctx.data.route);
  const root = el("div", "gw-map");
  host.appendChild(root);
  ensureStyleLink();

  if (!route) {
    const box = el("div", "gw-map-empty");
    box.setAttribute("role", "status");
    box.append(el("p", "gw-map-empty-title", "No GPS route for this recording"),
      el("p", "gw-map-empty-hint", "The map needs the phone's GPS track. Start GazeWake with the Urban Heat database or a GPS file to see it here."));
    root.appendChild(box);
    return { resize() {}, destroy() { root.remove(); }, state: () => ({ built: false, route: false, message: box.textContent }), ready: Promise.resolve(), map: null };
  }

  const n = route.n;
  const session = ctx.session || {};
  const readWalk = () => (session.walk && Number.isFinite(session.walk.start_ms) && Number.isFinite(session.walk.end_ms) ? session.walk : null);
  let walk = readWalk();                                     // read again on 'data:reloaded': a shifted route moves the walk window
  const tileUrl = options.tileUrl || TILE_URL;
  const fmtLocal = (ms) => (ctx.fmt && ctx.fmt.local ? ctx.fmt.local(ms) : (ms / 1000).toFixed(1) + " s");
  const say = (level, text) => { if (ctx.bus) ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } })); };

  // ---- the page: toolbar, map, footer
  const bar = el("div", "gw-map-bar");
  const colourLabel = el("label", "gw-map-colour");
  const select = el("select");
  colourLabel.append("Colour the route by:", select);
  const followLabel = el("label", "gw-map-follow");
  const followBox = el("input");
  followBox.type = "checkbox";
  followBox.setAttribute("aria-label", "Follow the marker");   // the visible words are shorter in a narrow panel (css/map.css)
  followLabel.title = "Keep the marker in the middle of the map";
  followLabel.append(followBox, el("span", "gw-long", "Follow the marker"), el("span", "gw-short", "Follow"));
  bar.append(colourLabel, followLabel);

  const view = el("div", "gw-map-view leaflet-container");
  const gpsNote = el("div", "gw-legend-note");                 // first thing in the legend: why the marker is grey (only while it is)
  gpsNote.hidden = true;

  const foot = el("div", "gw-map-foot");
  const tileLabel = el("label");
  const tileBox = el("input");
  tileBox.type = "checkbox";
  tileLabel.append(tileBox, el("span", "", TILE_LABEL));
  const note = el("p", "gw-map-note");
  note.setAttribute("role", "status");
  foot.append(tileLabel, note);
  root.append(bar, view, foot);

  // ---- state
  let map = null, destroyed = false, cancelStyled = null, resolveReady = null;
  const ready = new Promise((resolve) => { resolveReady = resolve; });
  let routeRenderer, markerRenderer, casingLayer = null, runLayers = [], runInfo = [];
  let startMarker, endMarker, liveMarker, hoverRing, highlightLayer = null, highlightSpan = null, labelsMode = -1;
  let tileLayer = null, attribution = null, legendEl = null, tilesOn = false, tileCounts = { loaded: 0, failed: 0 };
  let follow = false, autoFit = true, needsFit = false, busy = 0;
  let colour = null;                                         // {id, label, unit, values, min, max, any}
  let mode = "light", current = null, liveState = "", noteKey = "", hoverIndex = -1, pending = null, raf = 0, xy = null, xyZoom = NaN, buildMs = 0, colourMs = 0;
  let latlngs = [], hasOutside = false, hasGap = false, observers = [];

  const palette = () => PALETTE[mode];
  const themeMode = () => (getComputedStyle(root).getPropertyValue("--gwmap-theme").trim() === "dark" ? "dark" : "light");
  const drawMode = () => (tilesOn ? "light" : themeMode());        // tiles stay light even in a dark page, so the map colours stay light too

  // ---- colour choices: tracks that have at least one value
  const tracksWithData = (session.tracks || []).filter((m) => {
    const d = ctx.data && ctx.data.tracks && ctx.data.tracks[m.id];
    return d && d.t_ms && d.v && Array.prototype.some.call(d.v, Number.isFinite);
  });
  select.append(new Option("Nothing", ""));
  const groups = new Map();
  for (const m of tracksWithData) {
    if (!groups.has(m.group)) { const g = el("optgroup"); g.label = m.group || "Other"; groups.set(m.group, g); select.append(g); }
    groups.get(m.group).append(new Option(m.unit ? `${m.label} (${unitLabel(m.unit)})` : m.label, m.id));
  }

  function setColourTrack(id) {
    const t0 = performance.now();
    colour = null;
    const meta = tracksWithData.find((m) => m.id === id);
    if (meta) {
      const trk = prepareTrack(meta, ctx.data.tracks[id]);
      const values = new Float64Array(n);
      let min = Infinity, max = -Infinity;
      for (let i = 0; i < n; i++) {
        const v = trackValueAt(trk, route.t[i]);
        values[i] = v;
        if (Number.isFinite(v)) { if (v < min) min = v; if (v > max) max = v; }
      }
      colour = { id, label: meta.label, unit: unitLabel(meta.unit), values, min, max, any: min <= max };
    }
    if (map) { drawRoute(); renderLegend(); }
    colourMs = performance.now() - t0;
  }

  // ---- drawing the route: casing + runs of equally coloured segments (one polyline per run keeps 3000 fixes light)
  function segmentStyle(i) {
    const P = palette();
    if (route.t[i + 1] - route.t[i] >= GAP_MS) return { key: "gap", color: P.gap, weight: 2, opacity: 0.9, dashArray: "3 6" };
    const inWalk = !walk || (route.t[i] + route.t[i + 1]) / 2 >= walk.start_ms && (route.t[i] + route.t[i + 1]) / 2 <= walk.end_ms;
    if (colour) {
      const bin = colour.any ? binOf(scaleFraction(colour.values[i], colour.min, colour.max)) : -1;      // a signal without any value: the whole route is grey
      return { key: `c${bin}${inWalk}`, color: binColour(mode, bin), weight: inWalk ? 5 : 3, opacity: inWalk ? 1 : 0.5, bin, inWalk };
    }
    return inWalk ? { key: "in", color: P.route, weight: 5, opacity: 1, inWalk } : { key: "out", color: P.faint, weight: 3, opacity: 1, inWalk };
  }

  function drawRoute() {
    if (casingLayer) casingLayer.remove();
    for (const r of runLayers) r.remove();
    runLayers = []; runInfo = []; hasOutside = false; hasGap = false;
    const P = palette();
    const base = { renderer: routeRenderer, interactive: false, lineCap: "round", lineJoin: "round", smoothFactor: 0.8 };
    const parts = [];                                        // casing: the route without its holes
    let cur = null, curPart = null;
    const flush = () => {
      if (!cur) return;
      const style = cur.style;
      runLayers.push(L.polyline(cur.pts, { ...base, color: style.color, weight: style.weight, opacity: style.opacity, dashArray: style.dashArray || null }).addTo(map));
      runInfo.push({ from: cur.from, to: cur.to, color: style.color, weight: style.weight, opacity: style.opacity, dashed: !!style.dashArray, bin: style.bin === undefined ? null : style.bin });
      cur = null;
    };
    for (let i = 0; i + 1 < n; i++) {
      const style = segmentStyle(i);
      if (style.key === "gap") { hasGap = true; curPart = null; } else {
        if (!curPart) { curPart = [latlngs[i]]; parts.push(curPart); }
        curPart.push(latlngs[i + 1]);
        if (!style.inWalk) hasOutside = true;
      }
      if (cur && cur.style.key === style.key) { cur.pts.push(latlngs[i + 1]); cur.to = i + 1; } else {
        flush();
        cur = { style, pts: [latlngs[i], latlngs[i + 1]], from: i, to: i + 1 };
      }
    }
    flush();
    casingLayer = L.polyline(parts, { ...base, color: P.casing, weight: 9, opacity: 1 }).addTo(map);
    casingLayer.bringToBack();
    if (highlightLayer) highlightLayer.bringToBack();
  }

  // ---- markers
  function styleMarkers() {
    const P = palette();
    startMarker.setStyle({ color: P.ring, fillColor: P.start });
    endMarker.setStyle({ color: P.end, fillColor: P.ring });
    hoverRing.setStyle({ color: P.hover });
    if (highlightLayer) highlightLayer.setStyle({ color: P.highlight });
    styleLive(current ? current.state : "live");
  }
  function styleLive(state) {
    const P = palette();
    const live = state === "live";
    liveState = state;
    liveMarker.setStyle(live ? { radius: 8, weight: 3, color: P.ring, fillColor: P.live, fillOpacity: 1 } : { radius: 7, weight: 2.5, color: P.ring, fillColor: P.stale, fillOpacity: 0.95 });
    const path = liveMarker.getElement();
    if (path) path.setAttribute("data-state", state);
  }

  function layoutLabels() {
    const a = map.latLngToContainerPoint(latlngs[0]), b = map.latLngToContainerPoint(latlngs[n - 1]);
    const together = n < 2 || Math.hypot(a.x - b.x, a.y - b.y) < 30;       // a loop: one label instead of two on top of each other
    const want = together ? 1 : 0;
    if (want === labelsMode) return;
    labelsMode = want;
    startMarker.unbindTooltip();
    endMarker.unbindTooltip();
    const opts = (dy) => ({ permanent: true, direction: "top", offset: [0, dy], className: "gw-tip", opacity: 1 });
    startMarker.bindTooltip(together ? "start / end" : "start", opts(-7));
    if (!together) endMarker.bindTooltip("end", opts(-10));
  }

  // ---- following the clock
  const GPS_NOTE = {
    before: () => "No GPS yet. Showing the first known position.",
    after: () => "The GPS record has ended. Showing the last known position.",
    stale: (p) => `No GPS signal for ${Math.round(p.gap_ms / 1000)} s. Showing the last known position.`,
  };
  function update() {
    if (!map || destroyed) return;
    const p = positionAt(route, ctx.clock.t);
    current = { t: ctx.clock.t, ...p };
    liveMarker.setLatLng([p.lat, p.lon]);
    if (p.state !== liveState) styleLive(p.state);
    const key = `${p.state}:${p.state === "stale" ? p.i : ""}`;
    if (key !== noteKey) {
      noteKey = key;
      gpsNote.hidden = p.state === "live";
      gpsNote.textContent = p.state === "live" ? "" : GPS_NOTE[p.state](p);
    }
    if (follow) map.panTo([p.lat, p.lon], { animate: false });
  }

  // ---- picking a fix with the mouse (hand-made: one handler for the whole map, never one per segment)
  function pick(latlng) {
    const z = map.getZoom();
    if (xyZoom !== z) {
      xy = new Float64Array(2 * n);
      for (let i = 0; i < n; i++) { const p = map.project(latlngs[i], z); xy[2 * i] = p.x; xy[2 * i + 1] = p.y; }
      xyZoom = z;
    }
    const m = map.project(latlng, z);
    return nearestFix(xy, n, m.x, m.y);
  }
  const overControl = (e) => !!(e.originalEvent && e.originalEvent.target && e.originalEvent.target.closest && e.originalEvent.target.closest(".leaflet-control"));

  function onClick(e) {
    if (overControl(e)) return;
    const hit = pick(e.latlng);
    if (hit.index < 0 || hit.routeDist > PICK_TOLERANCE_PX) return;
    const t = route.t[hit.index];
    ctx.clock.seek(t, "map");
    if (ctx.bus) ctx.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: t, t1_ms: t, source: "map" } }));
  }
  function showHover(i) {
    hoverIndex = i;
    hoverRing.setLatLng(latlngs[i]);
    if (!map.hasLayer(hoverRing)) hoverRing.addTo(map);
    const tip = el("div", "gw-tip-hover");
    tip.append(el("b", "", fmtLocal(route.t[i])));
    if (Number.isFinite(route.speed[i])) tip.append(` · ${route.speed[i].toFixed(1)} m/s (${(route.speed[i] * 3.6).toFixed(1)} km/h)`);
    if (Number.isFinite(route.hacc[i])) tip.append(` · GPS ±${Math.round(route.hacc[i])} m`);
    if (colour && colour.any && Number.isFinite(colour.values[i])) tip.append(` · ${colour.label} ${formatValue(colour.values[i], colour.min, colour.max)}${colour.unit ? " " + colour.unit : ""}`);
    hoverRing.setTooltipContent(tip);
    view.classList.add("gw-over-route");
  }
  function hideHover() {
    hoverIndex = -1;
    if (map && map.hasLayer(hoverRing)) hoverRing.remove();
    view.classList.remove("gw-over-route");
  }
  function onHoverFrame() {
    raf = 0;
    if (!map || !pending) return;
    const e = pending;
    pending = null;
    if (overControl(e)) return hideHover();
    const hit = pick(e.latlng);
    if (hit.index >= 0 && hit.routeDist <= PICK_TOLERANCE_PX) { if (hit.index !== hoverIndex) showHover(hit.index); } else hideHover();
  }
  function onMouseMove(e) {
    pending = e;
    if (!raf) raf = requestAnimationFrame(onHoverFrame);
  }

  // ---- a span chosen in another panel (annotation, selection): lay a wide halo under that part of the route
  function setHighlight(t0, t1) {
    if (highlightLayer) { highlightLayer.remove(); highlightLayer = null; }
    highlightSpan = null;
    if (!(t1 > t0) || t1 < route.t[0] || t0 > route.t[n - 1]) return;
    const a = positionAt(route, Math.max(t0, route.t[0])), b = positionAt(route, Math.min(t1, route.t[n - 1]));
    const pts = [[a.lat, a.lon]];
    for (let i = upperBound(route.t, t0, n); i < n && route.t[i] < t1; i++) pts.push(latlngs[i]);
    pts.push([b.lat, b.lon]);
    highlightLayer = L.polyline(pts, { renderer: routeRenderer, interactive: false, lineCap: "round", lineJoin: "round", color: palette().highlight, weight: 14, opacity: 0.55 }).addTo(map);
    highlightLayer.bringToBack();
    highlightSpan = [t0, t1];
  }

  // ---- legend
  function renderLegend() {
    if (!legendEl) return;
    const P = palette();
    legendEl.replaceChildren(gpsNote);
    const line = (style, text, extra) => {
      const row = el("div", "gw-legend-row" + (extra ? " gw-legend-extra" : ""));
      const s = el("span", "gw-legend-line");
      s.style.borderTopWidth = style.weight + "px";
      s.style.borderTopColor = style.color;
      s.style.borderTopStyle = style.dashed ? "dashed" : "solid";
      s.style.opacity = style.opacity;
      row.append(s, el("span", "", text));
      legendEl.append(row);
    };
    const dot = (fill, text) => {
      const row = el("div", "gw-legend-row gw-legend-extra");
      const s = el("span", "gw-legend-dot");
      s.style.background = fill;
      s.style.border = `2px solid ${P.ring}`;
      s.style.boxShadow = `0 0 0 1px ${P.casing}`;
      row.append(s, el("span", "", text));
      legendEl.append(row);
    };
    if (!colour) line({ color: P.route, weight: 4, opacity: 1 }, walk && hasOutside ? "Walk" : "Route");
    else if (walk && hasOutside) line({ color: P.route, weight: 3, opacity: 0.5 }, "Faded: outside the walk");
    if (!colour && walk && hasOutside) line({ color: P.faint, weight: 3, opacity: 1 }, "Before / after the walk");
    if (hasGap) line({ color: P.gap, weight: 2, opacity: 0.9, dashed: true }, "GPS gap (5 s or more)");
    dot(P.live, "Position now");
    dot(P.stale, "Last known position");
    if (colour) {
      const box = el("div", "gw-legend-colour");
      box.append(el("div", "gw-legend-title", colour.label));
      if (!colour.any) {
        box.append(el("div", "gw-legend-hint", "No values for this signal along the route."));
      } else {
        const bar = el("div", "gw-legend-bar");
        bar.style.background = `linear-gradient(to right, ${P.ramp.join(", ")})`;
        const unit = colour.unit ? " " + colour.unit : "";
        const scale = el("div", "gw-legend-scale");
        if (colour.max > colour.min) scale.append(el("span", "gw-legend-min", formatValue(colour.min, colour.min, colour.max) + unit), el("span", "gw-legend-max", formatValue(colour.max, colour.min, colour.max) + unit));
        else scale.append(el("span", "gw-legend-min", formatValue(colour.min, colour.min, colour.max) + unit + " (no change)"));
        box.append(bar, scale);
        if (colour.values.some(Number.isNaN)) {
          const hint = el("div", "gw-legend-hint");
          const swatch = el("span", "gw-legend-dot");
          swatch.style.cssText = `display:inline-block;width:10px;height:10px;margin:0 5px 0 0;vertical-align:-1px;background:${P.novalue}`;
          hint.append(swatch, "No value");
          box.append(hint);
        }
      }
      legendEl.append(box);
    }
  }

  // ---- tiles
  function setTiles(on, persist) {
    tilesOn = on;
    tileBox.checked = on;
    root.classList.toggle("gw-tiles", on);
    note.textContent = "";
    // tiles drawn at a fractional zoom show white hairline seams: whole zoom levels while they are on. The view is settled BEFORE the tile layer is added,
    // so that no tiles are requested (and no area revealed) for a zoom level that is dropped a moment later.
    map.options.zoomSnap = on ? 1 : 0.25;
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
          if (tileCounts.loaded === 0 && tileCounts.failed > 0) {
            if (!note.textContent) say("warn", TILE_FAILED);
            note.textContent = TILE_FAILED;
          } else if (tileCounts.loaded > 0) note.textContent = "";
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
    refreshTheme();
  }

  function refreshTheme() {
    const m = drawMode();
    if (m === mode && legendEl && casingLayer) return;
    mode = m;
    if (!map) return;
    styleMarkers();
    drawRoute();
    renderLegend();
  }

  // ---- fit, resize
  function fit() {
    if (!map) return;
    const size = map.getSize();
    if (size.x < 60 || size.y < 60) { needsFit = true; return; }
    needsFit = false;
    busy++;
    try {
      const b = L.latLngBounds(latlngs);
      if (b.getNorthEast().lat - b.getSouthWest().lat < 1e-6 && b.getNorthEast().lng - b.getSouthWest().lng < 1e-6) map.setView(latlngs[0], 17, { animate: false });
      else {                                                 // a little more room at the bottom for the scale bar
        map.fitBounds(b, { paddingTopLeft: [30, 30], paddingBottomRight: [30, 34], maxZoom: 18, animate: false });
      }
    } finally { busy--; }
    autoFit = true;
    layoutLabels();
  }
  const sizeClasses = () => {
    root.toggleAttribute("data-compact", view.clientWidth < 520 || view.clientHeight < 340);
    root.toggleAttribute("data-tiny", root.clientHeight < 260);               // the whole panel (toolbar, map, footer) is low: tighter bars, see css/map.css
    root.toggleAttribute("data-nolegend", view.clientHeight < 170);           // the legend would cover most of a map this low
    root.toggleAttribute("data-narrow", root.clientWidth < 440);              // a narrow panel: shorter words in the toolbar
  };
  function resize() {
    if (!map || destroyed) return;
    sizeClasses();
    map.invalidateSize({ animate: false });
    if (needsFit || autoFit) fit(); else layoutLabels();
    update();
  }

  // ---- build the Leaflet map (once the stylesheets are in effect)
  function build() {
    if (destroyed) return;
    const t0 = performance.now();
    mode = themeMode();
    map = L.map(view, { zoomControl: true, attributionControl: false, keyboard: false, minZoom: 1, maxZoom: 19, zoomSnap: 0.25, zoomDelta: 0.5, wheelPxPerZoomLevel: 100 });
    routeRenderer = L.canvas({ padding: 0.3 });
    markerRenderer = L.svg({ pane: "markerPane", padding: 0.3 });
    latlngs = Array.from({ length: n }, (_, i) => L.latLng(route.lat[i], route.lon[i]));
    map.setView(latlngs[0], 15, { animate: false });
    L.control.scale({ position: "bottomleft", imperial: false, maxWidth: 110 }).addTo(map);
    const Legend = L.Control.extend({
      onAdd() {
        legendEl = el("div", "gw-legend");
        legendEl.setAttribute("role", "group");
        legendEl.setAttribute("aria-label", "Legend");
        L.DomEvent.disableClickPropagation(legendEl);
        L.DomEvent.disableScrollPropagation(legendEl);
        return legendEl;
      },
    });
    new Legend({ position: "topright" }).addTo(map);
    const FitButton = L.Control.extend({                     // under the zoom buttons: saves a row of the toolbar in a small panel
      onAdd() {
        const box = el("div", "leaflet-bar gw-map-fitbar");
        const button = el("button", "gw-map-fit", "Fit");
        button.type = "button";
        button.title = "Show the whole route";
        button.setAttribute("aria-label", "Show the whole route");
        button.addEventListener("click", () => { fit(); update(); });
        box.append(button);
        L.DomEvent.disableClickPropagation(box);
        return box;
      },
    });
    new FitButton({ position: "topleft" }).addTo(map);

    const P = palette();
    const marker = (radius, className) => L.circleMarker(latlngs[0], { renderer: markerRenderer, interactive: false, radius, weight: 3, fillOpacity: 1, className });
    endMarker = marker(9, "gw-end").setLatLng(latlngs[n - 1]);
    startMarker = marker(5, "gw-start");
    hoverRing = L.circleMarker(latlngs[0], { renderer: markerRenderer, interactive: false, radius: 7, weight: 2.5, fill: false, color: P.hover, className: "gw-hover" });
    hoverRing.bindTooltip("", { permanent: true, direction: "top", offset: [0, -8], className: "gw-tip", opacity: 1 });
    liveMarker = marker(8, "gw-live");
    endMarker.addTo(map);
    startMarker.addTo(map);
    liveMarker.addTo(map);
    styleMarkers();
    drawRoute();
    renderLegend();
    select.value = "";

    // user actions
    map.on("click", onClick);
    map.on("mousemove", onMouseMove);
    view.addEventListener("mouseleave", hideHover);
    map.on("dragstart", () => { autoFit = false; if (follow) setFollow(false); });
    map.on("zoomstart", () => { if (!busy) autoFit = false; });
    map.on("zoomend", () => { if (map && !destroyed) layoutLabels(); });
    ctx.clock.addEventListener("time", update);
    ctx.clock.addEventListener("seek", update);
    if (ctx.bus) ctx.bus.addEventListener("select", onSelect);
    if (typeof ResizeObserver === "function") { const ro = new ResizeObserver(() => resize()); ro.observe(view); observers.push(() => ro.disconnect()); }
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", refreshTheme);
    observers.push(() => mq.removeEventListener("change", refreshTheme));
    const mo = new MutationObserver(refreshTheme);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
    observers.push(() => mo.disconnect());

    sizeClasses();
    fit();
    if (readTilePref()) setTiles(true, false);
    update();
    buildMs = performance.now() - t0;
    resolveReady();
  }
  function onSelect(e) {
    const d = e.detail || {};
    if (map) setHighlight(d.t0_ms, d.t1_ms);
  }

  // 'data:reloaded': the shell has replaced the arrays of ctx.data.route and ctx.data.tracks in place (for example after the user shifted the route or a
  // signal in the Alignment tab), and ctx.session.walk may have moved. Everything worked out from them is worked out again: the route's times, the fixes'
  // positions, the colours along the route (from the signal's value at the fix's time), the walk window's part of the route, the highlighted span and
  // the marker. The view (zoom, centre) is left alone.
  function onReloaded() {
    const fresh = cleanRoute(ctx.data && ctx.data.route);
    if (!fresh || fresh.n !== n) { say("warn", "The route on the map changed in a way the map cannot follow. Reload this page to see it."); return; }
    Object.assign(route, fresh);
    walk = readWalk();
    if (!map || destroyed) return;
    latlngs = Array.from({ length: n }, (_, i) => L.latLng(route.lat[i], route.lon[i]));
    xy = null; xyZoom = NaN;
    startMarker.setLatLng(latlngs[0]);
    endMarker.setLatLng(latlngs[n - 1]);
    hideHover();
    if (colour) setColourTrack(colour.id); else { drawRoute(); renderLegend(); }
    if (highlightSpan) setHighlight(highlightSpan[0], highlightSpan[1]);
    noteKey = "";
    update();
  }
  if (ctx.bus) ctx.bus.addEventListener("data:reloaded", onReloaded);

  select.addEventListener("change", () => setColourTrack(select.value));
  function setFollow(on) {
    follow = on;
    followBox.checked = on;
    if (!map) return;
    const anchor = on ? "center" : true;                     // while following, zooming keeps the marker in the middle instead of the mouse position
    map.options.scrollWheelZoom = map.options.doubleClickZoom = map.options.touchZoom = anchor;
    if (on) update();
  }
  followBox.addEventListener("change", () => setFollow(followBox.checked));
  tileBox.addEventListener("change", () => { if (map) setTiles(tileBox.checked, true); });

  cancelStyled = whenStyled(root, view, build);

  return {
    resize,
    destroy() {
      destroyed = true;
      resolveReady();
      if (cancelStyled) cancelStyled();
      if (raf) cancelAnimationFrame(raf);
      ctx.clock.removeEventListener("time", update);
      ctx.clock.removeEventListener("seek", update);
      if (ctx.bus) { ctx.bus.removeEventListener("select", onSelect); ctx.bus.removeEventListener("data:reloaded", onReloaded); }
      observers.forEach((off) => off());
      if (map) { map.off(); map.remove(); map = null; }
      root.remove();
    },
    ready,
    get map() { return map; },
    state() {
      if (!map) return { built: false, route: true };
      const c = map.getCenter(), size = map.getSize(), pt = current ? map.latLngToContainerPoint([current.lat, current.lon]) : null;
      return {
        built: true, route: true, n, t: current && current.t, position: current && { state: current.state, lat: current.lat, lon: current.lon, i: current.i },
        stale: !!current && current.state !== "live", note: gpsNote.hidden ? "" : gpsNote.textContent, markerPx: pt && { x: pt.x, y: pt.y },
        follow, tiles: tilesOn, tileMessage: note.textContent, hover: hoverIndex,
        tileLayer: tileLayer && { url: tileUrl, referrerPolicy: tileLayer.options.referrerPolicy, maxZoom: tileLayer.options.maxZoom, attribution: tileLayer.options.attribution, counts: { ...tileCounts } },
        colour: colour && { id: colour.id, min: colour.min, max: colour.max, unit: colour.unit, any: colour.any },
        legend: legendEl ? legendEl.innerText : "", runs: runInfo.map((r) => ({ ...r })), highlight: highlightSpan,
        zoom: map.getZoom(), center: { lat: c.lat, lng: c.lng }, size: { w: size.x, h: size.y }, mode, buildMs, colourMs,
      };
    },
  };
}
