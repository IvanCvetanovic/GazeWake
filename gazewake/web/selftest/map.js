// Check page for the map panel (js/map.js), run by tools/selftest_map.py in headless Edge against the MOCK server (made-up data only).
//   .../static/selftest/map.html                      development harness: the panel next to stand-ins for Clock and View (docs/INTERFACES.md section 3)
//   .../static/selftest/map.html?autotest=1           runs every check and POSTs {rows: [...]} to api/selftest
//   .../static/selftest/map.html?shot=1&variant=gap&theme=dark&t=45000&colour=emp_hr_bpm&tiles=1&follow=1&w=700&h=480   one fixed scene for screenshots
// The page may sit at any depth below /t/<token>/: the address base is taken from location.pathname.
const base = location.pathname.match(/^\/t\/[^/]+\//)[0];
const q = new URLSearchParams(location.search);
const logEl = document.getElementById("log");
const stage = document.getElementById("stage");
const log = (s) => { logEl.textContent += "\n" + s; };

let M;
try { M = await import("../js/map.js"); } catch (e) { logEl.textContent = "The map module could not be loaded: " + e; await post({ ok: false, rows: [], errors: ["import: " + e] }); throw e; }

// =====================================================================================================================================
// Stand-ins for the shell (Clock, View, ctx), built from the mock server's JSON
// =====================================================================================================================================
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const frames = (k = 2) => new Promise((r) => { let c = 0; const f = () => (++c >= k ? r() : requestAnimationFrame(f)); requestAnimationFrame(f); });
const getJson = async (p) => { const r = await fetch(base + p); if (!r.ok) throw new Error(p + " -> HTTP " + r.status); return r.json(); };
async function post(result) {
  await fetch(base + "api/selftest", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(result) });
}
const f64 = (a) => Float64Array.from(a, (v) => (v === null ? NaN : v));

class Clock extends EventTarget {
  constructor(duration) {
    super();
    this.t = 0; this.playing = false; this.rate = 1; this.duration = duration;
    this.seeks = []; this.listeners = 0; this._raf = 0;
  }
  addEventListener(type, fn, opt) { this.listeners++; super.addEventListener(type, fn, opt); }
  removeEventListener(type, fn, opt) { this.listeners--; super.removeEventListener(type, fn, opt); }
  seek(t, source) {
    this.seeks.push({ t, source });
    this.t = Math.min(this.duration, Math.max(0, t));
    this.dispatchEvent(new CustomEvent("seek", { detail: { t: this.t, source } }));
    this.dispatchEvent(new CustomEvent("time", { detail: { t: this.t } }));
  }
  play() {
    if (this.playing) return;
    this.playing = true;
    let last = performance.now();
    const step = (now) => {
      if (!this.playing) return;
      this.t = Math.min(this.duration, this.t + (now - last) * this.rate); last = now;
      this.dispatchEvent(new CustomEvent("time", { detail: { t: this.t } }));
      if (this.t >= this.duration) this.playing = false; else this._raf = requestAnimationFrame(step);
    };
    this._raf = requestAnimationFrame(step);
  }
  pause() { this.playing = false; cancelAnimationFrame(this._raf); }
  toggle() { if (this.playing) this.pause(); else this.play(); }
  setRate(r) { this.rate = r; }
  stepFrame() {}
  attachVideo() {}
}
class View extends EventTarget {
  constructor(duration) { super(); this.t0 = 0; this.t1 = duration; this.follow = true; }
  set(t0, t1) { this.t0 = Math.max(0, t0); this.t1 = Math.min(Infinity, Math.max(t0 + 1000, t1)); this.dispatchEvent(new CustomEvent("view")); }
}

async function loadMock() {
  const rid = (await getJson("api/library"))[0].rid;
  const [session, tracks, route, world] = await Promise.all([getJson(`api/rec/${rid}/session`), getJson(`api/rec/${rid}/tracks`), getJson(`api/rec/${rid}/route`), getJson(`api/rec/${rid}/world`)]);
  return { rid, session, tracks, route, world };
}

const LAT0 = 46.5, LON0 = 7.5;   // synthetic-ok (the mock's made-up place, used by the dense variant)

/** Plain-JSON variants of the mock session. */
function variantData(mock, name) {
  const session = structuredClone(mock.session), tracks = structuredClone(mock.tracks);
  let route = structuredClone(mock.route);
  const cut = (keep) => { for (const k of Object.keys(route)) route[k] = route[k].filter((_, i) => keep(i)); session.route = { n: route.t_ms.length }; };
  if (name === "walkwindow") session.walk = { start_ms: 30000, end_ms: 60000 };
  else if (name === "gap") { const t = mock.route.t_ms; cut((i) => !(t[i] > 40000 && t[i] < 50000)); }
  else if (name === "open") cut((i) => i < 45);
  else if (name === "single") cut((i) => i === 10);
  else if (name === "empty") { cut(() => false); }
  else if (name === "noroute") { route = null; session.route = null; session.walk = null; }
  else if (name === "novalues") {
    session.tracks.push({ id: "late_signal", group: "Other", label: "Late signal", unit: "u", kind: "step", dt_ms: 10000, source: "x", align: "x", description: "x", n: 3 });
    tracks.late_signal = { t_ms: [200000, 210000, 220000], v: [1, 2, 3] };
  } else if (name === "dense") {
    const N = 3000, t = [], lat = [], lon = [], sp = [], ha = [];
    for (let i = 0; i < N; i++) {
      const u = i / N;
      t.push(5000 + i * 1000);
      lat.push(LAT0 + 0.004 * Math.sin(2 * Math.PI * 3 * u) + 0.002 * Math.sin(2 * Math.PI * 11 * u));
      lon.push(LON0 + 0.006 * Math.cos(2 * Math.PI * 2 * u) + 0.002 * Math.cos(2 * Math.PI * 7 * u));
      sp.push(1.3 + 0.3 * Math.sin(i / 50)); ha.push(5);
    }
    route = { t_ms: t, lat, lon, speed_ms: sp, hacc_m: ha };
    session.route = { n: N }; session.duration_ms = 3010000; session.walk = { start_ms: 5000, end_ms: 5000 + (N - 1) * 1000 };
    session.tracks = [
      { id: "perf_line", group: "Perf", label: "Line signal", unit: "u", kind: "line", dt_ms: null, source: "x", align: "x", description: "x", n: 3011 },
      { id: "perf_step", group: "Perf", label: "Step signal", unit: "u", kind: "step", dt_ms: 60000, source: "x", align: "x", description: "x", n: 52 },
    ];
    for (const k of Object.keys(tracks)) delete tracks[k];
    const lt = Array.from({ length: 3011 }, (_, i) => i * 1000);
    tracks.perf_line = { t_ms: lt, v: lt.map((x) => 20 + 10 * Math.sin(x / 200000)) };
    const st = Array.from({ length: 52 }, (_, i) => -60000 + i * 60000);
    tracks.perf_step = { t_ms: st, v: st.map((x, i) => (i % 17 === 5 ? null : 60 + 20 * Math.sin(x / 300000))) };
  } else if (name !== "mock") throw new Error("unknown variant " + name);
  return { session, tracks, route };
}

/** A ctx like the one main.js builds (docs/INTERFACES.md section 3), plus recorders for what the panel does to the clock and the bus. */
function makeCtx(mock, variant = "mock") {
  const v = variantData(mock, variant);
  const duration = v.session.duration_ms;
  const clock = new Clock(duration), view = new View(duration), bus = new EventTarget();
  const t0Ms = Number(BigInt(v.session.t0_ns) / 1000000n);
  const hms = new Intl.DateTimeFormat("en-GB", { timeZone: v.session.tz, hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const rec = { selects: [], statuses: [] };
  bus.addEventListener("select", (e) => rec.selects.push(e.detail));
  bus.addEventListener("status", (e) => rec.statuses.push(e.detail));
  const data = {
    world: f64(mock.world.offsets_ns.map((n) => n / 1e6)), gaze: null, lanes: {},         // not used by the map panel
    tracks: Object.fromEntries(Object.entries(v.tracks).map(([id, d]) => [id, { t_ms: f64(d.t_ms), v: f64(d.v) }])),
    route: v.route && { t_ms: f64(v.route.t_ms), lat: f64(v.route.lat), lon: f64(v.route.lon), speed_ms: f64(v.route.speed_ms), hacc_m: f64(v.route.hacc_m) },
  };
  const ctx = {
    session: v.session, data, clock, view, bus, api: { base }, visible: { ids: [] },
    fmt: { local: (ms) => hms.format(new Date(t0Ms + ms)), localMs: (ms) => hms.format(new Date(t0Ms + ms)) + ".000", video: (ms) => (ms / 1000).toFixed(3) },
  };
  return { ctx, clock, bus, rec, raw: v };
}

// =====================================================================================================================================
// Little helpers for the checks
// =====================================================================================================================================
class Fail extends Error {}
const ok = (c, msg) => { if (!c) throw new Fail(msg); };
const eq = (a, b, msg) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Fail(`${msg}: got ${JSON.stringify(a)}, wanted ${JSON.stringify(b)}`); };
const near = (a, b, tol, msg) => { if (!(Math.abs(a - b) <= tol)) throw new Fail(`${msg}: got ${a}, wanted ${b} (tolerance ${tol})`); };

function resetStage(w = 700, h = 480) {
  stage.replaceChildren();
  stage.style.width = w + "px";
  stage.style.height = h + "px";
  return stage;
}
async function mountPanel(variant = "mock", opts = {}, size = [700, 480]) {
  const mock = await mockPromise;
  const c = makeCtx(mock, variant);
  const host = resetStage(...size);
  try { localStorage.removeItem(M.TILE_KEY); } catch (e) { /* storage may be blocked */ }
  const h = M.mount(host, c.ctx, opts);
  await h.ready;
  await frames(3);
  return { ...c, h, host, mock };
}
const done = (p) => { try { p.h.destroy(); } catch (e) { /* the check reports its own result */ } };

/** The simple, slow reference for the position at time t: walk through the fixes in order. */
function expectedPos(r, t) {
  const T = r.t_ms, n = T.length;
  if (t < T[0]) return { state: "before", lat: r.lat[0], lon: r.lon[0] };
  if (t > T[n - 1]) return { state: "after", lat: r.lat[n - 1], lon: r.lon[n - 1] };
  for (let i = 0; i < n - 1; i++) {
    if (T[i] <= t && t < T[i + 1]) {
      const span = T[i + 1] - T[i];
      if (span >= 5000) return { state: "stale", lat: r.lat[i], lon: r.lon[i] };
      const f = (t - T[i]) / span;
      return { state: "live", lat: r.lat[i] + (r.lat[i + 1] - r.lat[i]) * f, lon: r.lon[i] + (r.lon[i + 1] - r.lon[i]) * f };
    }
  }
  return { state: "live", lat: r.lat[n - 1], lon: r.lon[n - 1] };
}
/** The step value covering time t, found by scanning (reference for the colours). */
function stepAt(track, dt, t) {
  for (let i = 0; i < track.t_ms.length; i++) if (track.t_ms[i] <= t && t < track.t_ms[i] + dt) return track.v[i] === null ? NaN : track.v[i];
  return NaN;
}
const rgb = (css) => { const m = css.match(/rgba?\(([^)]+)\)/); const p = m[1].split(",").map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
const contrast = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
const over = (fg, bg) => ({ r: fg.r * fg.a + bg.r * (1 - fg.a), g: fg.g * fg.a + bg.g * (1 - fg.a), b: fg.b * fg.a + bg.b * (1 - fg.a), a: 1 });
const hexRgb = (h) => ({ r: parseInt(h.slice(1, 3), 16), g: parseInt(h.slice(3, 5), 16), b: parseInt(h.slice(5, 7), 16), a: 1 });
const liveCentre = () => { const r = stage.querySelector("path.gw-live").getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; };
const origin = (p) => { const r = p.h.map.getContainer().getBoundingClientRect(); return { x: r.left, y: r.top }; };
function fire(type, x, y) {
  const target = document.elementFromPoint(x, y);
  if (!target) throw new Fail(`nothing at ${x.toFixed(0)},${y.toFixed(0)} (window ${innerWidth} x ${innerHeight})`);
  target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, view: window, button: 0 }));
  return target;
}
/** Client position of a fix that lies on the open map (not under a control), moved sideways (at a right angle to the route) by `side` pixels. */
function openFixPoint(p, k0, side = 0) {
  const o = origin(p), t = p.raw.route, at = (k) => p.h.map.latLngToContainerPoint([t.lat[k], t.lon[k]]);
  for (let k = Math.max(1, k0); k < t.t_ms.length - 1; k++) {
    const c = at(k), a = at(k - 1), b = at(k + 1), len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
    const x = o.x + c.x + (-(b.y - a.y) / len) * side, y = o.y + c.y + ((b.x - a.x) / len) * side, el = document.elementFromPoint(x, y);
    if (el && !el.closest(".leaflet-control") && p.h.map.getContainer().contains(el)) return { k, x, y };
  }
  throw new Fail("no fix lies on the open map");
}
/** A client position on the open map, not under a control and at least 45 px from every fix (a place where a click must do nothing). */
function emptyPoint(p) {
  const o = origin(p), t = p.raw.route, size = p.h.map.getSize();
  const px = t.t_ms.map((_, i) => p.h.map.latLngToContainerPoint([t.lat[i], t.lon[i]]));
  for (let fy = 0.2; fy < 0.9; fy += 0.1) for (let fx = 0.08; fx < 0.9; fx += 0.08) {
    const x = size.x * fx, y = size.y * fy, el = document.elementFromPoint(o.x + x, o.y + y);
    if (el && !el.closest(".leaflet-control") && p.h.map.getContainer().contains(el) && px.every((q) => Math.hypot(q.x - x, q.y - y) > 45)) return { x: o.x + x, y: o.y + y };
  }
  throw new Fail("no empty place on the map");
}
const tileHits = () => performance.getEntriesByType("resource").filter((r) => /tile\.openstreetmap\.org|\/selftest-tiles\//.test(r.name));

// 16-pixel PNG-free tile: an SVG data address with the tile numbers in it (works offline, passes the page's img-src rule)
const DATA_TILES = "data:image/svg+xml;utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='256' height='256'%3E%3Crect width='256' height='256' fill='%23dde8d0' stroke='%23999'/%3E%3Ctext x='8' y='20' font-size='12'%3E{z}/{x}/{y}%3C/text%3E%3C/svg%3E";
const MISSING_TILES = () => `${base}static/selftest-tiles/{z}/{x}/{y}.png`;        // the server answers 404: the tile layer must report an error

// =====================================================================================================================================
// The checks
// =====================================================================================================================================
const checks = [];
const check = (name, fn) => checks.push({ name, fn });

check("pure: colour ramp (ends, lightness order, both modes)", async () => {
  eq(M.rampColour("light", 0), M.PALETTE.light.ramp[0], "light low end");
  eq(M.rampColour("light", 1), M.PALETTE.light.ramp[9], "light high end");
  eq(M.rampColour("dark", 0), M.PALETTE.dark.ramp[0], "dark low end");
  eq(M.rampColour("dark", 1), M.PALETTE.dark.ramp[9], "dark high end");
  eq(M.rampColour("light", -3), M.rampColour("light", 0), "below 0 is clamped");
  eq(M.rampColour("light", 7), M.rampColour("light", 1), "above 1 is clamped");
  const dist = (a, b) => Math.max(...[1, 3, 5].map((i) => Math.abs(parseInt(a.slice(i, i + 2), 16) - parseInt(b.slice(i, i + 2), 16))));
  ok(dist(M.rampColour("light", 1 / 9), M.PALETTE.light.ramp[1]) <= 1, "a stop position gives the stop colour");
  ok(dist(M.rampColour("light", 0.5 / 9), "#7aafee") <= 1, "halfway between the first two light stops");
  for (const mode of ["light", "dark"]) {
    let prev = null;
    for (let i = 0; i <= 40; i++) {
      const L_ = lum(hexRgb(M.rampColour(mode, i / 40)));
      if (prev !== null) ok(mode === "light" ? L_ <= prev + 1e-9 : L_ >= prev - 1e-9, `${mode}: lightness must change in one direction (step ${i})`);
      prev = L_;
    }
  }
});

check("pure: scale fractions, colour steps, no-value grey, number text", async () => {
  eq(M.scaleFraction(5, 0, 10), 0.5, "middle");
  eq(M.scaleFraction(-5, 0, 10), 0, "clamped low");
  eq(M.scaleFraction(50, 0, 10), 1, "clamped high");
  eq(M.scaleFraction(3, 3, 3), 0.5, "no spread: middle colour");
  ok(Number.isNaN(M.scaleFraction(NaN, 0, 10)), "NaN stays NaN");
  eq(M.binOf(NaN), -1, "no value");
  eq(M.binOf(0), 0, "bin of 0");
  eq(M.binOf(1), M.BINS - 1, "bin of 1");
  eq(M.binOf(0.5), M.BINS / 2, "bin of 0.5");
  eq(M.binColour("light", -1), M.PALETTE.light.novalue, "grey for no value");
  eq(M.binColour("dark", -1), M.PALETTE.dark.novalue, "grey for no value (dark)");
  eq(M.binColour("light", 0), M.PALETTE.light.ramp[0], "first step is the first stop");
  eq(M.binColour("light", M.BINS - 1), M.PALETTE.light.ramp[9], "last step is the last stop");
  eq(M.formatValue(87.4, 60, 110), "87", "wide range: whole numbers");
  eq(M.formatValue(31.04, 29, 34.5), "31.0", "range 5.5: one decimal");
  eq(M.formatValue(0.512, 0.4, 0.9), "0.51", "range 0.5: two decimals");
  eq(M.formatValue(0.1234, 0.12, 0.13), "0.123", "tiny range: three decimals");
  eq(M.formatValue(-0.0001, -5, 40), "0", "minus zero never shows");
  eq(M.formatValue(1200, 1200, 1200), "1200", "constant big value");
});

check("pure: route cleaning (bad rows dropped, sorted, empty -> null)", async () => {
  eq(M.cleanRoute(null), null, "null");
  eq(M.cleanRoute({ t_ms: new Float64Array(0), lat: new Float64Array(0), lon: new Float64Array(0) }), null, "empty");
  const lat = Float64Array.of(46.51, 46.5, 46.5, 46.505, NaN, 95), lon = Float64Array.of(7.52, 7.5, 7.5, 7.51, 7.5, 7.5);   // synthetic-ok
  const r = M.cleanRoute({ t_ms: Float64Array.of(3000, 1000, NaN, 2000, 4000, 5000), lat, lon, speed_ms: Float64Array.of(1, 2, 3, 4, 5, 6), hacc_m: undefined });
  eq(r.n, 3, "rows kept");
  eq(Array.from(r.t), [1000, 2000, 3000], "sorted by time");
  eq(Array.from(r.speed), [2, 4, 1], "speed follows its row");
  ok(Number.isNaN(r.hacc[0]), "missing accuracy is NaN");
  eq(M.cleanRoute({ t_ms: [1], lat: [200], lon: [0] }), null, "only invalid rows -> null");
});

check("pure: position at a time (before / after / live / hole of 5 s = stale)", async () => {
  const R = M.cleanRoute({ t_ms: Float64Array.of(1000, 2000, 3000, 8000, 9000, 9000, 10000), lat: Float64Array.of(0, 1, 2, 3, 4, 5, 6), lon: Float64Array.of(10, 11, 12, 13, 14, 15, 16), speed_ms: null, hacc_m: null });
  const at = (t) => M.positionAt(R, t);
  eq([at(0).state, at(0).lat], ["before", 0], "before the first fix");
  eq([at(999.9).state], ["before"], "just before");
  eq([at(1000).state, at(1000).lat], ["live", 0], "exactly the first fix");
  near(at(1500).lat, 0.5, 1e-12, "half way (lat)");
  near(at(1500).lon, 10.5, 1e-12, "half way (lon)");
  eq([at(3000).state, at(3000).lat], ["live", 2], "exactly a fix");
  eq([at(3001).state, at(3001).lat, at(3001).i], ["stale", 2, 2], "inside the 5 s hole: held at the fix before it");
  eq(at(7999).gap_ms, 5000, "the length of the hole is reported");
  eq([at(8000).state, at(8000).lat], ["live", 3], "the hole ends at the next fix");
  eq(M.positionAt(R, 3500, 5001).state, "live", "a hole of exactly 5000 ms is stale only when the limit is 5000");
  eq(M.positionAt(R, 3500, 5000).state, "stale", "5000 ms apart = stale (the rule is: interpolate only when LESS than 5 s apart)");
  eq(at(9000).lat, 5, "two fixes at the same time: no division by zero, the later one");
  eq([at(10000).state, at(10000).lat], ["live", 6], "exactly the last fix");
  eq([at(10000.5).state, at(10000.5).lat], ["after", 6], "after the last fix");
  eq(at(Infinity).state, "after", "infinity");
  eq(at(NaN).state, "before", "NaN is treated like 'before' (no crash)");
});

check("pure: nearest fix (pixels)", async () => {
  const xy = Float64Array.of(0, 0, 10, 0, 20, 0, 20, 10);
  const a = M.nearestFix(xy, 4, 12, 3);
  eq([a.index, a.fixDist.toFixed(2), a.routeDist.toFixed(2)], [1, "3.61", "3.00"], "between fixes: nearest fix, distance to the line");
  const b = M.nearestFix(xy, 4, 21, 9);
  eq([b.index, b.routeDist.toFixed(2)], [3, "1.00"], "beside the last leg");
  const c = M.nearestFix(xy, 4, 100, 100);
  ok(c.routeDist > 80, "far away is far");
  const d = M.nearestFix(Float64Array.of(5, 5), 1, 8, 9);
  eq([d.index, d.routeDist], [0, 5], "a single fix");
  eq(M.nearestFix(Float64Array.of(1, 1, 1, 1), 2, 1, 1).index, 0, "a tie goes to the earlier fix");
});

check("pure: track value at a time (steps, lines, holes, gaps)", async () => {
  const step = M.prepareTrack({ kind: "step", dt_ms: 10000 }, { t_ms: Float64Array.of(0, 10000, 20000, 40000), v: Float64Array.of(1, NaN, 3, 4) });
  const sv = (t) => M.trackValueAt(step, t);
  eq(sv(0), 1, "first step starts"); eq(sv(9999), 1, "inside the step"); ok(Number.isNaN(sv(10000)), "a missing value stays missing");
  eq(sv(20000), 3, "next step"); ok(Number.isNaN(sv(30000)), "no step covers 30 s"); eq(sv(49999), 4, "last step"); ok(Number.isNaN(sv(50000)), "after the last step");
  ok(Number.isNaN(sv(-1)), "before the first step");
  const line = M.prepareTrack({ kind: "line", dt_ms: null }, { t_ms: Float64Array.of(0, 1000, 2000, 3000, 60000), v: Float64Array.of(0, 10, NaN, 30, 40) });
  const lv = (t) => M.trackValueAt(line, t);
  eq(lv(500), 5, "linear"); eq(lv(1000), 10, "at a sample"); ok(Number.isNaN(lv(1500)), "next to a missing value: nothing");
  ok(Number.isNaN(lv(30000)), "a hole far larger than the usual spacing is not bridged"); eq(lv(60000), 40, "the last sample"); ok(Number.isNaN(lv(60001)), "after the last sample");
  ok(Number.isNaN(M.trackValueAt(step, NaN)), "NaN time");
});

check("builds without map tiles; scale bar, legend, route and marker are there", async () => {
  const p = await mountPanel();
  try {
    const s = p.h.state();
    ok(s.built && s.route, "built");
    eq(s.tiles, false, "tiles off by default");
    eq(stage.querySelectorAll(".leaflet-tile").length, 0, "no tile images in the page");
    ok(!stage.querySelector(".leaflet-tile-pane img"), "no tile image");
    ok(stage.querySelector(".leaflet-control-scale-line"), "scale bar");
    ok(stage.querySelector(".gw-legend"), "legend");
    ok(stage.querySelector("canvas"), "route is drawn on a canvas");
    ok(stage.querySelector("path.gw-live"), "position marker");
    ok(stage.querySelector("path.gw-start") && stage.querySelector("path.gw-end"), "start and end markers");
    const r = p.raw.route, b = p.h.map.getBounds();
    ok(r.t_ms.every((_, i) => b.contains([r.lat[i], r.lon[i]])), "every fix is inside the view after fitBounds");
    const sz = p.h.map.getSize(), pts = r.t_ms.map((_, i) => p.h.map.latLngToContainerPoint([r.lat[i], r.lon[i]]));
    const w = Math.max(...pts.map((a) => a.x)) - Math.min(...pts.map((a) => a.x)), h = Math.max(...pts.map((a) => a.y)) - Math.min(...pts.map((a) => a.y));
    ok(w > 0.5 * sz.x || h > 0.5 * sz.y, `the route fills the view (route ${w.toFixed(0)} x ${h.toFixed(0)} px in ${sz.x} x ${sz.y})`);
    eq(stage.querySelector(".gw-map-foot label").textContent, "Show map background (loads tiles from OpenStreetMap - needs internet and tells OpenStreetMap which area you look at)", "tile label text");
    ok(!stage.querySelector(".gw-map-foot input").checked, "tile switch is off");
    const link = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).filter((l) => l.href.endsWith("/css/map.css"));
    eq(link.length, 1, "the stylesheet is linked once (no duplicate added by the module)");
  } finally { done(p); }
});

check("no map tile request while the switch is off", async () => {
  const p = await mountPanel();
  try {
    await sleep(700);
    eq(tileHits().length, 0, "tile requests seen by PerformanceResourceTiming");
    eq(localStorage.getItem(M.TILE_KEY), null, "nothing stored before the user decides");
    eq(p.h.state().tileLayer, null, "no tile layer object either");
  } finally { done(p); }
});

check("marker position = interpolated position (lat/lon and pixels) at many times", async () => {
  const p = await mountPanel();
  try {
    const r = p.raw.route;
    const times = [12000, 12001, 12500, 20250.5, 30000, 47123.4, 60999.9, 79500, 80000];
    for (const t of times) {
      p.clock.seek(t, "test");
      const want = expectedPos(r, t), s = p.h.state();
      eq(s.position.state, "live", `state at ${t}`);
      near(s.position.lat, want.lat, 1e-9, `lat at ${t}`);
      near(s.position.lon, want.lon, 1e-9, `lon at ${t}`);
      const o = origin(p), c = p.h.map.latLngToContainerPoint([want.lat, want.lon]), got = liveCentre();
      near(got.x, o.x + c.x, 1.5, `pixel x at ${t}`);
      near(got.y, o.y + c.y, 1.5, `pixel y at ${t}`);
      eq(stage.querySelector("path.gw-live").getAttribute("data-state"), "live", `marker style at ${t}`);
      eq(stage.querySelector("path.gw-live").getAttribute("fill"), M.PALETTE.light.live, `marker colour at ${t}`);
    }
    eq(p.h.state().note, "", "no note while the position is live");
  } finally { done(p); }
});

check("before the first fix / after the last fix: grey 'last known' marker, no live marker", async () => {
  const p = await mountPanel();
  try {
    const r = p.raw.route, n = r.t_ms.length;
    p.clock.seek(3000, "test");
    let s = p.h.state();
    eq(s.position.state, "before", "state before");
    near(s.position.lat, r.lat[0], 1e-12, "held at the first fix");
    eq(stage.querySelector("path.gw-live").getAttribute("fill"), M.PALETTE.light.stale, "grey before the start");
    ok(/first known position/.test(s.note), "plain note before the start: " + s.note);
    p.clock.seek(85000, "test");
    s = p.h.state();
    eq(s.position.state, "after", "state after");
    near(s.position.lon, r.lon[n - 1], 1e-12, "held at the last fix");
    ok(/last known position/.test(s.note), "plain note after the end: " + s.note);
    p.clock.seek(80000, "test");
    eq(p.h.state().position.state, "live", "live again at the last fix");
    eq(p.h.state().note, "", "note gone");
  } finally { done(p); }
});

check("a hole of 10 s in the route: marker holds at the last fix and is marked stale", async () => {
  const p = await mountPanel("gap");
  try {
    const r = p.raw.route;
    ok(r.t_ms.includes(40000) && r.t_ms.includes(50000) && !r.t_ms.includes(45000), "the variant has a hole from 40 s to 50 s");
    const i = r.t_ms.indexOf(40000);
    p.clock.seek(39999, "test");
    eq(p.h.state().position.state, "live", "just before the hole");
    for (const t of [40000.5, 45000, 49999]) {
      p.clock.seek(t, "test");
      const s = p.h.state();
      eq(s.position.state, "stale", `state at ${t}`);
      near(s.position.lat, r.lat[i], 1e-12, `held lat at ${t}`);
      near(s.position.lon, r.lon[i], 1e-12, `held lon at ${t}`);
      ok(s.stale, "stale flag");
      ok(/No GPS signal for 10 s/.test(s.note), "the note says how long: " + s.note);
      eq(stage.querySelector("path.gw-live").getAttribute("fill"), M.PALETTE.light.stale, "grey while stale");
    }
    p.clock.seek(50000, "test");
    eq(p.h.state().position.state, "live", "live again at the fix after the hole");
    ok(p.h.state().runs.some((x) => x.dashed), "the hole is drawn as a dashed line");
    ok(/GPS gap \(5 s or more\)/.test(stage.querySelector(".gw-legend").textContent), "the legend explains the dashed line");
  } finally { done(p); }
});

check("click on or near the route: clock.seek(time of the nearest fix) + bus 'select'", async () => {
  const p = await mountPanel();
  try {
    const o = origin(p), r = p.raw.route;
    for (const [k0, side] of [[5, 0], [20, 3], [33, -4], [50, 5]]) {
      const pt = openFixPoint(p, k0, side);
      const before = p.clock.seeks.length;
      fire("click", pt.x, pt.y);
      eq(p.clock.seeks.length, before + 1, `a click ${side} px beside fix ${pt.k} seeks`);
      let best = 0, bd = Infinity;                                 // reference: nearest fix in unrounded map pixels (Leaflet's own container points are rounded)
      const at = p.h.map.project(p.h.map.containerPointToLatLng([pt.x - o.x, pt.y - o.y]));
      r.t_ms.forEach((_, i) => { const c = p.h.map.project([r.lat[i], r.lon[i]]); const d = Math.hypot(c.x - at.x, c.y - at.y); if (d < bd) { bd = d; best = i; } });
      eq(best, pt.k, "the fix the click was aimed at is the nearest one");
      eq(p.clock.seeks.at(-1).t, r.t_ms[best], `seek time = time of the nearest fix (${best})`);
      eq(p.clock.seeks.at(-1).source, "map", "seek source");
      eq(p.rec.selects.at(-1), { t0_ms: r.t_ms[best], t1_ms: r.t_ms[best], source: "map" }, "select event");
      eq(p.clock.t, r.t_ms[best], "clock moved");
      near(p.h.state().position.lat, r.lat[best], 1e-12, "the marker is at that fix");
    }
    const before = p.clock.seeks.length, sel = p.rec.selects.length;
    const empty = emptyPoint(p);
    fire("click", empty.x, empty.y);
    eq(p.clock.seeks.length, before, "a click far from the route does nothing");
    const zoomIn = stage.querySelector(".leaflet-control-zoom-in").getBoundingClientRect();
    const zoomBefore = p.h.map.getZoom();
    fire("click", zoomIn.left + 5, zoomIn.top + 5);
    await sleep(450);
    ok(p.h.map.getZoom() > zoomBefore, "the zoom button works (and does not seek)");
    const lg = stage.querySelector(".gw-legend").getBoundingClientRect();
    const zoom0 = p.h.map.getZoom();
    fire("click", lg.left + 5, lg.top + 5);
    fire("dblclick", lg.left + 5, lg.top + 5);
    await sleep(450);
    eq(p.clock.seeks.length, before, "clicks on the buttons or the legend never seek");
    eq(p.rec.selects.length, sel, "... and never emit select");
    eq(p.h.map.getZoom(), zoom0, "a double click on the legend does not zoom the map underneath");
  } finally { done(p); }
});

check("hover shows the clock time and the speed; leaving the route hides it", async () => {
  const p = await mountPanel();
  try {
    const r = p.raw.route, pt = openFixPoint(p, 25);
    fire("mousemove", pt.x, pt.y);
    await frames(3);
    const tip = stage.querySelector(".gw-tip-hover");
    ok(tip, "tooltip appears");
    ok(tip.textContent.includes(p.ctx.fmt.local(r.t_ms[pt.k])), `the time of fix ${pt.k} (${p.ctx.fmt.local(r.t_ms[pt.k])}): ${tip.textContent}`);
    ok(tip.textContent.includes(r.speed_ms[pt.k].toFixed(1) + " m/s"), "the speed: " + tip.textContent);
    ok(tip.textContent.includes("km/h"), "speed also in km/h");
    const acc = r.hacc_m[pt.k];
    ok(acc === null ? !tip.textContent.includes("±") : tip.textContent.includes(`GPS ±${Math.round(acc)} m`), `GPS accuracy only when known (${acc}): ` + tip.textContent);
    eq(p.h.state().hover, pt.k, "hover index");
    ok(stage.querySelector(".gw-map-view").classList.contains("gw-over-route"), "pointer cursor on the route");
    const empty = emptyPoint(p);
    fire("mousemove", empty.x, empty.y);
    await sleep(350);                                                // Leaflet fades a tooltip out for 200 ms before it removes it
    ok(!stage.querySelector(".gw-tip-hover"), "tooltip gone away from the route");
    eq(p.h.state().hover, -1, "hover index reset");
  } finally { done(p); }
});

check("follow toggle keeps the marker centred; dragging the map switches it off", async () => {
  const p = await mountPanel();
  try {
    const box = stage.querySelector(".gw-map-follow input");
    ok(!box.checked, "off by default");
    box.checked = true; box.dispatchEvent(new Event("change"));
    eq(p.h.state().follow, true, "follow on");
    for (const t of [15000, 33000, 61234, 79000]) {
      p.clock.seek(t, "test");
      const s = p.h.state();
      near(s.markerPx.x, s.size.w / 2, 1.5, `marker x centred at ${t}`);
      near(s.markerPx.y, s.size.h / 2, 1.5, `marker y centred at ${t}`);
    }
    eq(p.h.map.options.scrollWheelZoom, "center", "wheel zoom keeps the centre while following");
    p.h.map.fire("dragstart");
    eq(p.h.state().follow, false, "dragging switches follow off");
    ok(!box.checked, "the box is unticked");
    eq(p.h.map.options.scrollWheelZoom, true, "wheel zoom normal again");
  } finally { done(p); }
});

check("tile switch: off by default, on adds tiles + attribution + remembers, off removes", async () => {
  const p = await mountPanel("mock", { tileUrl: DATA_TILES });
  try {
    const box = stage.querySelector(".gw-map-foot input");
    ok(!box.checked && !p.h.state().tiles, "off at the start");
    box.checked = true; box.dispatchEvent(new Event("change"));
    await sleep(500);
    const s = p.h.state();
    ok(s.tiles, "state says on");
    eq(localStorage.getItem(M.TILE_KEY), "1", "remembered as 1");
    ok(stage.querySelectorAll(".leaflet-tile").length > 0, "tile images are in the page");
    ok(s.tileLayer.counts.loaded > 0 && s.tileLayer.counts.failed === 0, "tiles loaded: " + JSON.stringify(s.tileLayer.counts));
    const at = stage.querySelector(".leaflet-control-attribution"), rr = at.getBoundingClientRect();
    ok(at && rr.width > 0 && rr.height > 0, "attribution is visible");
    ok(/OpenStreetMap contributors/.test(at.textContent) && at.textContent.includes("©"), "attribution text: " + at.textContent);
    const a = at.querySelector("a");
    ok(a && a.target === "_blank" && /noopener/.test(a.rel) && /noreferrer/.test(a.rel), "the attribution link opens a new tab without sending the address along");
    eq(s.tileLayer.referrerPolicy, "origin", "tile layer option referrerPolicy");
    eq(s.tileLayer.maxZoom, 19, "max zoom 19");
    eq(stage.querySelector(".leaflet-tile").getAttribute("referrerpolicy"), "origin", "every tile <img> carries referrerpolicy=origin");
    eq(s.tileMessage, "", "no complaint");
    ok(Number.isInteger(s.zoom) && p.h.map.options.zoomSnap === 1, `whole zoom levels while tiles are shown (zoom ${s.zoom}): scaled tiles show white seams`);
    const rr2 = p.raw.route, bb = p.h.map.getBounds();
    ok(rr2.t_ms.every((_, i) => bb.contains([rr2.lat[i], rr2.lon[i]])), "the whole route is still in view at the whole zoom level");
    box.checked = false; box.dispatchEvent(new Event("change"));
    await frames(3);
    ok(!p.h.state().tiles, "state says off");
    eq(p.h.map.options.zoomSnap, 0.25, "fine zoom steps again without tiles");
    eq(localStorage.getItem(M.TILE_KEY), "0", "remembered as 0");
    eq(stage.querySelectorAll(".leaflet-tile").length, 0, "tile images removed");
    ok(!stage.querySelector(".leaflet-control-attribution"), "attribution removed with the tiles");
  } finally { done(p); }
});

check("tile switch is remembered: a new panel starts with tiles on when 'gazewake.tiles' is 1", async () => {
  const mock = await mockPromise;
  const c = makeCtx(mock);
  localStorage.setItem(M.TILE_KEY, "1");
  const h = M.mount(resetStage(), c.ctx, { tileUrl: DATA_TILES });
  try {
    await h.ready; await sleep(400);
    ok(h.state().tiles && stage.querySelector(".gw-map-foot input").checked, "started with tiles on");
    ok(stage.querySelector(".leaflet-control-attribution"), "attribution shown from the start");
  } finally { h.destroy(); localStorage.removeItem(M.TILE_KEY); }
  localStorage.setItem(M.TILE_KEY, "0");
  const h2 = M.mount(resetStage(), makeCtx(mock).ctx);
  try { await h2.ready; ok(!h2.state().tiles, "0 means off"); } finally { h2.destroy(); localStorage.removeItem(M.TILE_KEY); }
});

check("blocked localStorage (private window, site data blocked): everything works, the choice is just not remembered", async () => {
  const mock = await mockPromise;
  const proto = Storage.prototype, getItem = proto.getItem, setItem = proto.setItem;
  const blocked = () => { throw new DOMException("storage is blocked", "SecurityError"); };
  proto.getItem = blocked; proto.setItem = blocked;
  let h = null;
  try {
    h = M.mount(resetStage(), makeCtx(mock).ctx, { tileUrl: DATA_TILES });
    await h.ready;
    ok(h.state().built && !h.state().tiles, "built, background off by default when the setting cannot be read");
    const box = stage.querySelector(".gw-map-foot input");
    box.checked = true; box.dispatchEvent(new Event("change"));
    await sleep(300);
    ok(h.state().tiles && stage.querySelectorAll(".leaflet-tile").length > 0, "the switch still turns the background on");
    box.checked = false; box.dispatchEvent(new Event("change"));
    await frames(3);
    ok(!h.state().tiles && stage.querySelectorAll(".leaflet-tile").length === 0, "and off again");
  } finally {
    proto.getItem = getItem; proto.setItem = setItem;                  // always put the real storage back
    if (h) h.destroy();
  }
  eq(localStorage.getItem(M.TILE_KEY), null, "nothing was stored while the storage was blocked");
});

check("tiles that cannot be loaded: plain message, route still works", async () => {
  const p = await mountPanel("mock", { tileUrl: MISSING_TILES() });
  try {
    const box = stage.querySelector(".gw-map-foot input");
    box.checked = true; box.dispatchEvent(new Event("change"));
    for (let i = 0; i < 40 && !p.h.state().tileMessage; i++) await sleep(100);
    eq(p.h.state().tileMessage, "The map background could not be loaded. Check the internet connection, or switch the background off to use the plain route.", "message");
    eq(p.rec.statuses.at(-1).level, "warn", "bus status level");
    ok(/could not be loaded/.test(p.rec.statuses.at(-1).text), "bus status text");
    ok(stage.querySelector(".gw-map-note").textContent.length > 0, "message is on the page");
    p.clock.seek(30000, "test");
    eq(p.h.state().position.state, "live", "the marker still works");
    box.checked = false; box.dispatchEvent(new Event("change"));
    eq(p.h.state().tileMessage, "", "message cleared when the background is switched off");
  } finally { done(p); }
});

check("switching tiles on requests tiles for the final zoom level only (nothing for a level that is dropped)", async () => {
  const p = await mountPanel("mock", { tileUrl: MISSING_TILES() });
  try {
    const mark = performance.now();
    const box = stage.querySelector(".gw-map-foot input");
    box.checked = true; box.dispatchEvent(new Event("change"));
    await sleep(700);
    const hits = tileHits().filter((r) => r.startTime >= mark);
    const zooms = new Set(hits.map((r) => +r.name.match(/selftest-tiles\/(\d+)\//)[1]));
    ok(zooms.size === 1, "tile requests per zoom level: " + Array.from(zooms).join(", "));
    eq(Array.from(zooms)[0], p.h.state().zoom, "the zoom level of the requests is the map's zoom level");
    ok(hits.length >= 2, "and there were requests at all: " + hits.length);
  } finally { done(p); }
});

check("a panel mounted while its host is hidden fits itself when the host is shown", async () => {
  const mock = await mockPromise;
  const c = makeCtx(mock);
  const host = resetStage();
  host.style.display = "none";
  const h = M.mount(host, c.ctx);
  try {
    await h.ready;
    c.clock.seek(30000, "test");                                     // nothing may break while the map has no size
    host.style.display = "";
    await sleep(400);
    const r = c.raw.route, b = h.map.getBounds();
    ok(h.state().size.w > 300 && h.state().size.h > 200, "the map has its size: " + JSON.stringify(h.state().size));
    ok(r.t_ms.every((_, i) => b.contains([r.lat[i], r.lon[i]])), "the whole route is in view after the host was shown");
    ok(h.state().zoom > 10, "a sensible zoom: " + h.state().zoom);
  } finally { h.destroy(); }
});

check("default tile address (OpenStreetMap) fails politely when the network is blocked", async () => {
  if (q.get("blocked") !== "1") return "skipped (the driver did not block tile.openstreetmap.org)";
  const p = await mountPanel();
  try {
    stage.querySelector(".gw-map-foot input").click();
    eq(p.h.state().tileLayer.url, "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "default tile address");
    for (let i = 0; i < 60 && !p.h.state().tileMessage; i++) await sleep(100);
    ok(/could not be loaded/.test(p.h.state().tileMessage), "message: " + p.h.state().tileMessage);
  } finally { done(p); }
});

check("real OpenStreetMap tiles load (only with --online)", async () => {
  if (q.get("online") !== "1") return "skipped (needs --online)";
  const p = await mountPanel();
  try {
    stage.querySelector(".gw-map-foot input").click();
    for (let i = 0; i < 150 && p.h.state().tileLayer.counts.loaded === 0 && !p.h.state().tileMessage; i++) await sleep(100);
    const s = p.h.state();
    ok(s.tileLayer.counts.loaded > 0 && !s.tileMessage, "tiles loaded: " + JSON.stringify(s.tileLayer.counts) + " " + s.tileMessage);
    return `${s.tileLayer.counts.loaded} tiles loaded`;
  } finally { done(p); }
});

check("route colouring: choices, legend min/max/unit, colour of every segment, grey for missing", async () => {
  const p = await mountPanel();
  try {
    const sel = stage.querySelector(".gw-map-colour select");
    const labels = Array.from(sel.options).map((o) => o.textContent);
    eq(labels[0], "Nothing", "first choice");
    eq(sel.value, "", "default is Nothing");
    eq(labels.length, 1 + p.raw.session.tracks.length, "one choice per track that has data");
    ok(labels.includes("Heart rate (bpm)"), "choice text with unit");
    eq(p.h.state().runs.length <= 2 ? "plain" : "many", "plain", "plain route = one or two lines");
    sel.value = "emp_hr_bpm"; sel.dispatchEvent(new Event("change"));
    const trk = p.raw.tracks.emp_hr_bpm, r = p.raw.route;
    const vals = r.t_ms.map((t) => stepAt(trk, 10000, t));
    const fin = vals.filter(Number.isFinite), min = Math.min(...fin), max = Math.max(...fin);
    const s = p.h.state();
    eq([s.colour.min, s.colour.max], [min, max], "min / max of the values along the route");
    const text = s.legend;
    ok(text.includes("Heart rate"), "legend title: " + text);
    ok(text.includes(`${M.formatValue(min, min, max)} bpm`) && text.includes(`${M.formatValue(max, min, max)} bpm`), `legend min/max with unit (${min} .. ${max}): ` + text);
    ok(/No value/.test(text), "legend explains grey");
    let grey = 0, coloured = 0;
    for (const run of s.runs) {
      if (run.dashed) continue;
      for (let i = run.from; i < run.to; i++) {
        const want = M.binColour("light", M.binOf(M.scaleFraction(vals[i], min, max)));
        eq(run.color, want, `segment ${i} (value ${vals[i]}) colour`);
        if (want === M.PALETTE.light.novalue) grey++; else coloured++;
      }
    }
    ok(grey > 0 && coloured > 0, `missing values are grey (${grey}) and the rest coloured (${coloured})`);
    ok(s.runs.length < r.t_ms.length - 1, "neighbouring segments of one colour are joined into one line");
    const bar = stage.querySelector(".gw-legend-bar");
    ok(bar && /linear-gradient/.test(bar.style.background), "gradient bar");
    sel.value = ""; sel.dispatchEvent(new Event("change"));
    ok(p.h.state().runs.length <= 2 && !p.h.state().colour, "back to Nothing");
    ok(!stage.querySelector(".gw-legend-bar"), "gradient gone");
    // line track (needs interpolation) and the constant-value track
    sel.value = "gps_speed_1hz"; sel.dispatchEvent(new Event("change"));
    const s2 = p.h.state(), lt = p.raw.tracks.gps_speed_1hz;
    const lv = r.t_ms.map((t) => { const i = Math.floor(t / 1000); return lt.v[i] + (lt.v[i + 1] - lt.v[i]) * ((t - lt.t_ms[i]) / 1000); });
    near(s2.colour.min, Math.min(...lv), 1e-9, "line track min"); near(s2.colour.max, Math.max(...lv), 1e-9, "line track max");
  } finally { done(p); }
});

check("units (F14c): the colour choices, the legend and the tooltip write 'degC' as the degree sign and C", async () => {
  const p = await mountPanel();
  try {
    const sel = stage.querySelector(".gw-map-colour select");
    const labels = Array.from(sel.options).map((o) => o.textContent);
    ok(labels.includes("Air temperature (°C)") && !labels.some((l) => /degC/.test(l)), "choice text: " + labels.join(" | "));
    sel.value = "atmo_temp_c"; sel.dispatchEvent(new Event("change"));
    const s = p.h.state();
    eq(s.colour.unit, "°C", "unit of the colour scale");
    ok(s.legend.includes("°C") && !/degC/.test(s.legend), "legend: " + s.legend);
  } finally { done(p); }
});

check("route (F17): a fix at latitude 0 and longitude 0 (a phone without a position) is no fix", async () => {
  const lat = Float64Array.of(0, 46.5, 0, 46.51), lon = Float64Array.of(0, 7.5, 0, 7.52);   // synthetic-ok
  const r = M.cleanRoute({ t_ms: Float64Array.of(1000, 2000, 3000, 4000), lat, lon, speed_ms: null, hacc_m: null });
  eq(r.n, 2, "only the real fixes are kept");
  eq(Array.from(r.t), [2000, 4000], "and they are the right ones");
  eq(M.cleanRoute({ t_ms: Float64Array.of(1000, 2000), lat: Float64Array.of(0, 0), lon: Float64Array.of(0, 0), speed_ms: null, hacc_m: null }), null, "a route of nothing but (0, 0) is no route");
  eq(M.cleanRoute({ t_ms: Float64Array.of(1000, 2000), lat: Float64Array.of(0, 0), lon: Float64Array.of(3, 4), speed_ms: null, hacc_m: null }).n, 2, "latitude 0 alone is a real place (the equator)");
});

check("route colouring: a signal without values along the route says so", async () => {
  const p = await mountPanel("novalues");
  try {
    const sel = stage.querySelector(".gw-map-colour select");
    sel.value = "late_signal"; sel.dispatchEvent(new Event("change"));
    const s = p.h.state();
    eq(s.colour.any, false, "no values");
    ok(/No values for this signal along the route/.test(s.legend), "legend: " + s.legend);
    ok(s.runs.every((r) => r.color === M.PALETTE.light.novalue || r.dashed), "route is grey");
  } finally { done(p); }
});

check("walk window: the walk is emphasised, the rest faded (plain and coloured)", async () => {
  const p = await mountPanel("walkwindow");
  try {
    const r = p.raw.route, mid = (i) => (r.t_ms[i] + r.t_ms[i + 1]) / 2, inside = (i) => mid(i) >= 30000 && mid(i) <= 60000;
    const check_ = (s, coloured) => {
      for (const run of s.runs) for (let i = run.from; i < run.to; i++) {
        eq(run.weight, inside(i) ? 5 : 3, `segment ${i} weight`);
        if (coloured) eq(run.opacity, inside(i) ? 1 : 0.5, `segment ${i} opacity`);
        else eq(run.color, inside(i) ? M.PALETTE.light.route : M.PALETTE.light.faint, `segment ${i} colour`);
      }
    };
    const s = p.h.state();
    ok(s.runs.length === 3, `three lines (before, walk, after): ${s.runs.length}`);
    check_(s, false);
    ok(/Walk/.test(s.legend) && /Before \/ after the walk/.test(s.legend), "legend names both: " + s.legend);
    const sel = stage.querySelector(".gw-map-colour select");
    sel.value = "emp_hr_bpm"; sel.dispatchEvent(new Event("change"));
    check_(p.h.state(), true);
    ok(/Faded: outside the walk/.test(p.h.state().legend), "legend for the faded part");
  } finally { done(p); }
});

check("start and end: separate labels on an open route, one label on a loop", async () => {
  let p = await mountPanel("open");
  try {
    const tips = Array.from(stage.querySelectorAll(".leaflet-tooltip.gw-tip")).map((t) => t.textContent).sort();
    eq(tips, ["end", "start"], "labels on an open route");
  } finally { done(p); }
  p = await mountPanel("mock");
  try {
    const tips = Array.from(stage.querySelectorAll(".leaflet-tooltip.gw-tip")).map((t) => t.textContent);
    eq(tips, ["start / end"], "one label when start and end are on top of each other (a loop)");
  } finally { done(p); }
});

check("a single fix and a route without fixes", async () => {
  let p = await mountPanel("single");
  try {
    const s = p.h.state();
    ok(s.built && s.n === 1, "built for one fix");
    eq(s.runs.length, 0, "nothing to join");
    near(s.zoom, 17, 0.01, "zoom for a single point");
    p.clock.seek(0, "test");
    eq(p.h.state().position.state, "before", "before the only fix");
    p.clock.seek(p.raw.route.t_ms[0], "test");
    eq(p.h.state().position.state, "live", "live at the only fix");
    eq(Array.from(stage.querySelectorAll(".leaflet-tooltip.gw-tip")).map((t) => t.textContent), ["start / end"], "label");
  } finally { done(p); }
  for (const variant of ["noroute", "empty"]) {
    p = await mountPanel(variant);
    try {
      eq(stage.querySelector(".gw-map-empty-title").textContent, "No GPS route for this recording", `message (${variant})`);
      ok(!stage.querySelector(".leaflet-container"), "no map is built");
      ok(!p.h.state().built, "state");
      p.clock.seek(1000, "test");
      p.h.resize();
    } finally { done(p); }
    eq(stage.children.length, 0, "destroy cleans up");
  }
});

check("resize: the map follows the panel size (with and without resize()), small panels get a compact legend", async () => {
  const p = await mountPanel();
  try {
    const sizeOf = () => ({ w: p.h.map.getContainer().clientWidth, h: p.h.map.getContainer().clientHeight });
    eq(p.h.state().size, { w: sizeOf().w, h: sizeOf().h }, "size at the start");
    ok(!stage.querySelector(".gw-map").hasAttribute("data-compact"), "not compact at 700 x 480");
    stage.style.width = "430px"; stage.style.height = "320px";
    p.h.resize();
    const s = p.h.state();
    eq(s.size, sizeOf(), "size after resize()");
    ok(sizeOf().w < 440 && sizeOf().h < 320, "the map really got smaller");
    ok(stage.querySelector(".gw-map").hasAttribute("data-compact"), "compact at 430 x 320");
    const extra = stage.querySelector(".gw-legend-extra");
    ok(extra && getComputedStyle(extra).display === "none", "compact legend hides the marker explanations");
    const r = p.raw.route, b = p.h.map.getBounds();
    ok(r.t_ms.every((_, i) => b.contains([r.lat[i], r.lon[i]])), "the whole route is still in view (it was refitted)");
    stage.style.width = "600px"; stage.style.height = "420px";             // no call to resize(): the panel notices by itself
    await sleep(300);
    eq(p.h.state().size, sizeOf(), "size follows the host without resize()");
    p.h.map.setZoom(p.h.map.getZoom() + 1, { animate: false });          // the user zoomed: a later resize must not throw the view away
    const zoom = p.h.map.getZoom();
    stage.style.width = "560px";
    await sleep(300);
    near(p.h.map.getZoom(), zoom, 1e-9, "zoom chosen by the user is kept on resize");
    const fitButton = stage.querySelector(".gw-map-fit");
    ok(fitButton && fitButton.closest(".leaflet-control") && fitButton.title === "Show the whole route", "the fit button is a control on the map");
    fitButton.click();
    ok(p.h.map.getZoom() < zoom, "'Fit' shows the whole route again");
  } finally { done(p); }
});

check("resize (G2): a low panel gets tight bars, a map lower than 170 px has no legend, a narrow panel has shorter toolbar words (the full words stay the name of the check box)", async () => {
  const p = await mountPanel();
  try {
    const root = stage.querySelector(".gw-map");
    const shown = (sel) => { const e = stage.querySelector(sel); return !!e && getComputedStyle(e).display !== "none"; };
    stage.style.width = "700px"; stage.style.height = "480px";
    p.h.resize();
    ok(!root.hasAttribute("data-tiny") && !root.hasAttribute("data-narrow") && !root.hasAttribute("data-nolegend"), "a roomy panel has none of the three marks");
    ok(shown(".gw-map-follow .gw-long") && !shown(".gw-map-follow .gw-short") && shown(".gw-legend"), "the long words and the legend are there");
    stage.style.width = "360px"; stage.style.height = "256px";                 // low (tight bars) but the map itself is still 170 px or more
    p.h.resize();
    ok(root.hasAttribute("data-tiny") && root.hasAttribute("data-narrow") && !root.hasAttribute("data-nolegend"), "a low and narrow panel: tight bars and short words, the legend still fits");
    ok(!shown(".gw-map-follow .gw-long") && shown(".gw-map-follow .gw-short") && stage.querySelector(".gw-map-follow .gw-short").textContent === "Follow", "the short word replaces 'Follow the marker'");
    const box = stage.querySelector(".gw-map-follow input");
    eq(box.getAttribute("aria-label"), "Follow the marker", "the check box keeps its full name for screen readers");
    eq(stage.querySelector(".gw-map-bar").getBoundingClientRect().height < 40, true, "the toolbar is one line in a narrow panel");
    stage.style.height = "190px";
    p.h.resize();
    ok(p.h.map.getContainer().clientHeight < 170 && root.hasAttribute("data-nolegend") && !shown(".gw-legend"), `no legend over a map of ${p.h.map.getContainer().clientHeight} px`);
    ok(stage.querySelector(".gw-map-foot").getBoundingClientRect().bottom <= stage.querySelector(".gw-map").getBoundingClientRect().bottom + 0.5, "the footer with the privacy sentence is whole");
    stage.style.width = "700px"; stage.style.height = "480px";
    p.h.resize();
    ok(!root.hasAttribute("data-tiny") && !root.hasAttribute("data-narrow") && !root.hasAttribute("data-nolegend") && shown(".gw-legend"), "the marks go away again in a roomy panel");
  } finally { done(p); }
});

check("dark mode: colours switch with data-theme, legend text stays readable; tiles keep light map colours", async () => {
  const html = document.documentElement;
  const p = await mountPanel("walkwindow");
  try {
    const sel = stage.querySelector(".gw-map-colour select");
    sel.value = "emp_hr_bpm"; sel.dispatchEvent(new Event("change"));
    const measure = () => {
      const lg = stage.querySelector(".gw-legend"), cs = getComputedStyle(lg), view = getComputedStyle(stage.querySelector(".gw-map-view"));
      const bg = over(rgb(cs.backgroundColor), rgb(view.backgroundColor));
      return { text: contrast(rgb(cs.color), bg), view: view.backgroundColor, panel: cs.backgroundColor };
    };
    html.removeAttribute("data-theme");
    await sleep(150);
    ok(p.h.state().mode === "light", "light mode at the start");
    const light = measure();
    ok(light.text >= 7, `light legend text contrast ${light.text.toFixed(1)}`);
    html.setAttribute("data-theme", "dark");
    await sleep(250);
    p.clock.seek(30000, "test");
    const s = p.h.state(), dark = measure();
    eq(s.mode, "dark", "mode follows data-theme");
    ok(dark.text >= 7, `dark legend text contrast ${dark.text.toFixed(1)}`);
    ok(light.view !== dark.view, "the map background changed: " + light.view + " -> " + dark.view);
    ok(s.runs.some((r) => r.color === M.binColour("dark", 0)) || s.runs.some((r) => r.color === M.binColour("dark", M.BINS - 1)), "route uses the dark ramp");
    ok(/184f95/i.test(stage.querySelector(".gw-legend-bar").style.background.replace(/rgb\((\d+), (\d+), (\d+)\)/g, (m, a, b, c) => "#" + [a, b, c].map((x) => (+x).toString(16).padStart(2, "0")).join(""))), "legend gradient starts with the dark ramp's first colour");
    eq(stage.querySelector("path.gw-live").getAttribute("fill"), M.PALETTE.dark.live, "marker colour (dark)");
    const box = stage.querySelector(".gw-map-foot input");
    box.checked = true; box.dispatchEvent(new Event("change"));
    await sleep(150);
    eq(p.h.state().mode, "light", "with tiles the drawn colours are light even in a dark page");
    eq(measure().text >= 7, true, "legend still readable with tiles in the dark page");
    box.checked = false; box.dispatchEvent(new Event("change"));
    await sleep(150);
    eq(p.h.state().mode, "dark", "back to dark without tiles");
    html.setAttribute("data-theme", "light");
    await sleep(250);
    eq(p.h.state().mode, "light", "data-theme=light wins");
  } finally { done(p); document.documentElement.removeAttribute("data-theme"); localStorage.removeItem(M.TILE_KEY); }
});

check("dark mode from the system setting (prefers-color-scheme)", async () => {
  if (q.get("dark_media") !== "1") return "skipped (the driver runs this page once with the system set to dark)";
  document.documentElement.removeAttribute("data-theme");
  const p = await mountPanel();
  try {
    ok(matchMedia("(prefers-color-scheme: dark)").matches, "the browser is set to dark");
    eq(p.h.state().mode, "dark", "panel follows the system");
    document.documentElement.setAttribute("data-theme", "light");
    await sleep(250);
    eq(p.h.state().mode, "light", "a page stamped light beats the system setting");
  } finally { done(p); document.documentElement.removeAttribute("data-theme"); }
});

check("a span selected elsewhere is highlighted on the route; a click clears it", async () => {
  const p = await mountPanel();
  try {
    p.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 20000, t1_ms: 30500 } }));
    eq(p.h.state().highlight, [20000, 30500], "highlight set");
    p.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 85000, t1_ms: 89000 } }));
    eq(p.h.state().highlight, null, "a span outside the route highlights nothing");
    p.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 20000, t1_ms: 30500 } }));
    p.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 5000, t1_ms: 5000 } }));
    eq(p.h.state().highlight, null, "a single instant clears the highlight");
  } finally { done(p); }
});

check("Leaflet is configured so the shell's keys keep working; no default picture is requested", async () => {
  const p = await mountPanel();
  try {
    eq(p.h.map.options.keyboard, false, "Leaflet keyboard handler off (arrow keys belong to the shell)");
    const c = p.h.map.getContainer();
    ok(c.tabIndex < 0, "the map element does not take keyboard focus");
    const centre = p.h.map.getCenter();
    c.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", keyCode: 37, bubbles: true }));
    await frames(2);
    near(p.h.map.getCenter().lng, centre.lng, 1e-12, "arrow key does not pan the map");
    const probe = document.createElement("div");
    probe.className = "leaflet-default-icon-path";
    stage.appendChild(probe);
    eq(getComputedStyle(probe).backgroundImage, "none", "the stylesheet's missing marker picture is switched off");
    const toggle = document.createElement("a");
    toggle.className = "leaflet-control-layers-toggle";
    stage.appendChild(toggle);
    eq(getComputedStyle(toggle).backgroundImage, "none", "the missing layers-button picture is switched off");
    probe.remove(); toggle.remove();
  } finally { done(p); }
});

check("3000 fixes stay smooth: build, colouring, 300 marker updates, zoom and pan", async () => {
  const t0 = performance.now();
  const p = await mountPanel("dense");
  try {
    const build = performance.now() - t0;
    eq(p.h.state().n, 3000, "3000 fixes");
    ok(build < 4000, `mount took ${build.toFixed(0)} ms (limit 4000)`);
    const sel = stage.querySelector(".gw-map-colour select");
    const out = [];
    for (const id of ["perf_line", "perf_step"]) {
      const a = performance.now();
      sel.value = id; sel.dispatchEvent(new Event("change"));
      await frames(2);
      const s = p.h.state();
      out.push(`${id}: ${s.colourMs.toFixed(0)} ms, ${s.runs.length} lines`);
      ok(s.colourMs < 1500, `colouring by ${id} took ${s.colourMs.toFixed(0)} ms (limit 1500)`);
      ok(s.runs.length < 1500, `lines drawn: ${s.runs.length} (batched, far fewer than 2999 segments)`);
      ok(performance.now() - a < 3000, "colour + paint under 3 s");
    }
    const m0 = performance.now();
    for (let i = 0; i < 300; i++) p.clock.seek(5000 + ((i * 9973) % 2990000), "test");
    const upd = (performance.now() - m0) / 300;
    ok(upd < 8, `a marker update takes ${upd.toFixed(2)} ms on average (limit 8)`);
    const z0 = performance.now();
    p.h.map.setZoom(p.h.map.getZoom() + 1, { animate: false });
    p.h.map.panBy([120, 80], { animate: false });
    await frames(2);
    const redraw = performance.now() - z0;
    ok(redraw < 1500, `zoom + pan + repaint ${redraw.toFixed(0)} ms (limit 1500)`);
    const hover0 = performance.now();
    const pt = openFixPoint(p, 1500);
    for (let i = 0; i < 50; i++) fire("mousemove", pt.x + (i % 3), pt.y);
    await frames(2);
    const hov = performance.now() - hover0;
    ok(hov < 1500, `50 mouse moves took ${hov.toFixed(0)} ms (limit 1500)`);
    return `mount ${build.toFixed(0)} ms; ${out.join("; ")}; update ${upd.toFixed(2)} ms; zoom+pan ${redraw.toFixed(0)} ms; 50 hovers ${hov.toFixed(0)} ms`;
  } finally { done(p); }
});

check("destroy removes everything (DOM, clock and bus listeners)", async () => {
  const mock = await mockPromise;
  const c = makeCtx(mock);
  const base0 = c.clock.listeners;
  const h = M.mount(resetStage(), c.ctx);
  await h.ready; await frames(2);
  ok(c.clock.listeners > base0, "the panel listens to the clock");
  h.destroy();
  eq(c.clock.listeners, base0, "all clock listeners removed");
  eq(stage.children.length, 0, "DOM removed");
  c.clock.seek(30000, "test");
  c.bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 1, t1_ms: 2 } }));
  h.destroy();                                                     // a second call does no harm
  const h2 = M.mount(resetStage(), makeCtx(mock).ctx);             // destroyed before the map was built
  h2.destroy();
  await h2.ready;
});

check("every file the panel asked this server for was found (no 404 from Leaflet's missing pictures)", async () => {
  await sleep(200);
  const bad = performance.getEntriesByType("resource").filter((r) => r.name.startsWith(location.origin) && !r.name.includes("selftest-tiles") && r.responseStatus >= 400);
  eq(bad.map((r) => r.name + " -> " + r.responseStatus), [], "requests answered with an error");
  const same = performance.getEntriesByType("resource").filter((r) => r.name.startsWith(location.origin));
  ok(same.some((r) => r.name.endsWith("/leaflet.js")) && same.some((r) => r.name.endsWith("/leaflet.css")) && same.some((r) => r.name.endsWith("/map.css")), "Leaflet and the panel's files were loaded from this server");
  return `${same.length} same-origin requests, none failed`;
});

// =====================================================================================================================================
// Run
// =====================================================================================================================================
performance.setResourceTimingBufferSize(2000);
const mockPromise = loadMock();

async function autotest() {
  const only = (q.get("only") || "").split(",").filter(Boolean);
  const rows = [];
  for (const c of checks) {
    if (only.length && !only.some((o) => c.name.includes(o))) continue;
    const t0 = performance.now();
    let row;
    try {
      const note = await c.fn();
      row = { name: c.name, ok: true, detail: note || "", ms: Math.round(performance.now() - t0) };
    } catch (e) {
      row = { name: c.name, ok: false, detail: String(e && e.message || e) + (e instanceof Fail ? "" : "  [unexpected: " + (e && e.stack || "").split("\n").slice(0, 3).join(" | ") + "]"), ms: Math.round(performance.now() - t0) };
    }
    rows.push(row);
    log(`${row.ok ? "PASS" : "FAIL"}  ${row.name}  ${row.detail}`);
  }
  await post({ ok: rows.every((r) => r.ok), rows, userAgent: navigator.userAgent });
}

async function scene() {                                              // one fixed state for a screenshot
  const html = document.documentElement;
  if (q.get("theme")) html.setAttribute("data-theme", q.get("theme"));
  const mock = await mockPromise;
  const c = makeCtx(mock, q.get("variant") || "mock");
  resetStage(+(q.get("w") || 700), +(q.get("h") || 480));
  try { if (q.get("tiles") === "1") localStorage.setItem(M.TILE_KEY, "1"); else localStorage.removeItem(M.TILE_KEY); } catch (e) { /* storage may be blocked */ }
  const h = M.mount(stage, c.ctx);
  await h.ready;
  if (q.get("colour")) { const sel = stage.querySelector(".gw-map-colour select"); sel.value = q.get("colour"); sel.dispatchEvent(new Event("change")); }
  if (q.get("follow") === "1") { const b = stage.querySelector(".gw-map-follow input"); b.checked = true; b.dispatchEvent(new Event("change")); }
  if (q.get("zoom")) h.map.setZoom(+q.get("zoom"), { animate: false });
  if (q.get("hover")) { await frames(2); const pt = openFixPoint({ h, raw: c.raw }, +q.get("hover")); fire("mousemove", pt.x, pt.y); }
  c.clock.seek(+(q.get("t") || 40000), "scene");
  logEl.textContent = "scene ready: " + JSON.stringify(h.state().position);
  document.title = "scene ready";
  localStorage.removeItem(M.TILE_KEY);
}

async function playground() {                                         // manual use: scrub / play against the mock
  document.getElementById("controls").hidden = false;
  const variants = ["mock", "walkwindow", "gap", "open", "single", "noroute", "dense", "novalues"];
  const vSel = document.getElementById("variant"), tSel = document.getElementById("theme"), time = document.getElementById("time"), txt = document.getElementById("timeText");
  variants.forEach((v) => vSel.append(new Option(v, v)));
  const mock = await mockPromise;
  let cur = null;
  const open = () => {
    if (cur) cur.h.destroy();
    const c = makeCtx(mock, vSel.value);
    cur = { ...c, h: M.mount(resetStage(), c.ctx) };
    time.max = c.clock.duration;
    const show = () => { time.value = c.clock.t; txt.textContent = c.ctx.fmt.local(c.clock.t); };
    c.clock.addEventListener("time", show);
    show();
  };
  vSel.onchange = open;
  tSel.onchange = () => document.documentElement.setAttribute("data-theme", tSel.value);
  time.oninput = () => cur.clock.seek(+time.value, "slider");
  document.getElementById("play").onclick = () => cur.clock.toggle();
  open();
  logEl.textContent = "Move the slider, press Play, click or hover the route. Add ?autotest=1 for the automatic checks.";
}

try {
  if (q.has("autotest")) await autotest();
  else if (q.has("shot")) await scene();
  else await playground();
} catch (e) {
  logEl.textContent += "\nERROR: " + e;
  if (q.has("autotest")) await post({ ok: false, rows: [], errors: [String(e)] });
}
