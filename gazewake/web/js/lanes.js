// Event lanes (fixations, saccades, blinks, events) as thin rows that share the visible window and the playhead with the signal tracks,
// plus the annotation lane (js/annotations.js). Contract: docs/INTERFACES.md section 3.
import { LAYOUT, applyLayoutVars, attachViewGestures, clamp, el, lowerBound, upperBound, readTheme } from "./tracks.js";
import * as annotations from "./annotations.js";

const LANE_SLOT = { fixations: 1, saccades: 2, blinks: 8, events: 7 };        // colour slots of the series palette; other lanes cycle from 3

/** Intervals sorted by start with a running maximum of the ends (so a window search stays correct for overlapping intervals). */
export function makeLane(meta, data, index) {
  const n = data.t0_ms.length;
  let sorted = true;
  for (let i = 1; i < n; i++) if (data.t0_ms[i] < data.t0_ms[i - 1]) { sorted = false; break; }
  let t0 = data.t0_ms, t1 = data.t1_ms, src = null;
  if (!sorted) {
    src = Int32Array.from({ length: n }, (_, i) => i).sort((a, b) => data.t0_ms[a] - data.t0_ms[b]);
    t0 = Float64Array.from(src, (i) => data.t0_ms[i]);
    t1 = Float64Array.from(src, (i) => data.t1_ms[i]);
  }
  const prefMax = new Float64Array(n);
  let m = -Infinity, points = n > 0;
  for (let i = 0; i < n; i++) { if (t1[i] > m) m = t1[i]; prefMax[i] = m; if (t1[i] !== t0[i]) points = false; }
  return { id: meta.id, meta, n, t0, t1, src, prefMax, extra: data.extra || {}, points, slot: LANE_SLOT[meta.id] || 3 + (index % 5), on: true };
}

/**
 * Time coverage of every pixel column of a lane: how much of the column is inside an interval (0..1, more for overlaps).
 * Intervals narrower than a pixel are widened to one pixel (zero-length events to two) so that nothing disappears.
 * One pass over the intervals in the window and one over the columns: thousands of intervals cost the same as a few hundred.
 */
export function laneCoverage(lane, tA, tB, w, out) {
  const cov = out && out.length >= w ? out : new Float32Array(w);
  cov.fill(0, 0, w);
  const kx = w / (tB - tA);
  const i0 = lowerBound(lane.prefMax, tA), i1 = upperBound(lane.t0, tB);
  for (let i = i0; i < i1; i++) {
    let a = (lane.t0[i] - tA) * kx, b = (lane.t1[i] - tA) * kx;
    const minW = lane.t1[i] === lane.t0[i] ? 2 : 1;
    if (b - a < minW) { const mid = (a + b) / 2; a = mid - minW / 2; b = mid + minW / 2; }
    if (b <= 0 || a >= w) continue;
    a = Math.max(a, 0); b = Math.min(b, w);
    const c1 = Math.min(w - 1, Math.ceil(b) - 1);
    for (let c = Math.floor(a); c <= c1; c++) cov[c] += Math.min(b, c + 1) - Math.max(a, c);
  }
  return cov;
}

/** Index (in the sorted lane) of the interval under time t, or the nearest one within tolMs; -1 if none. */
export function findInterval(lane, t, tolMs) {
  let best = -1, bd = Infinity;
  for (let k = upperBound(lane.t0, t + tolMs) - 1; k >= 0; k--) {
    if (lane.prefMax[k] < t - tolMs) break;
    const d = t < lane.t0[k] ? lane.t0[k] - t : t > lane.t1[k] ? t - lane.t1[k] : 0;
    if (d < bd) { bd = d; best = k; }
    if (d === 0) break;
  }
  return bd <= tolMs ? best : -1;
}

const fmtDuration = (ms) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`);
const EXTRA_LABELS = { amplitude_deg: ["Amplitude", "deg", 1], peak_velocity_dps: ["Peak speed", "deg/s", 0], mean_velocity_dps: ["Mean speed", "deg/s", 0] };

export function mount(host, ctx) {
  const { clock, view, bus, session, fmt } = ctx;
  const duration = () => session.duration_ms;

  const root = el("div", "gw-panel gw-lanes");
  applyLayoutVars(root);
  host.append(root);
  const tip = el("div", "gw-tip"); tip.hidden = true; tip.setAttribute("role", "tooltip");
  const playhead = el("div", "gw-lanes-line gw-lanes-playhead");
  const guide = el("div", "gw-lanes-line gw-lanes-guide"); guide.hidden = true;
  const selBand = el("div", "gw-lanes-line gw-lanes-sel"); selBand.hidden = true;

  // ---- one row per lane of the session that has data
  const lanes = [];
  session.lanes.forEach((meta, idx) => {
    const data = ctx.data.lanes[meta.id];
    if (!data) return;
    const lane = makeLane(meta, data, idx);
    const row = el("div", "gw-lane"); row.dataset.id = meta.id;
    const head = el("div", "gw-lane-head");
    const toggle = el("label", "gw-lane-toggle"); toggle.title = `${meta.group ? meta.group + ": " : ""}${meta.label}. Untick to hide this lane.`;
    const box = el("input"); box.type = "checkbox"; box.checked = true;
    const count = el("span", "gw-lane-count", String(lane.n));
    toggle.append(box, el("span", "gw-lane-name", meta.label));
    head.append(toggle, count);
    const plot = el("div", "gw-lane-plot");
    const canvas = el("canvas"); canvas.setAttribute("role", "img"); canvas.setAttribute("aria-label", `${meta.label}: ${lane.n} intervals`);
    plot.append(canvas);
    row.append(head, plot);
    box.addEventListener("change", () => { lane.on = box.checked; row.classList.toggle("is-off", !lane.on); layoutDirty = true; request(); });
    Object.assign(lane, { row, plot, canvas, box, count, idx, g: canvas.getContext("2d"), srcT0: data.t0_ms, srcT1: data.t1_ms });   // (srcT0/1: the arrays it was built from)
    lane.detach = attachViewGestures(plot, ctx);
    wirePointer(lane);
    lanes.push(lane);
    root.append(row);
  });

  // ---- the annotation lane
  const annRow = el("div", "gw-lane gw-lane-ann");
  root.append(annRow);
  const ann = annotations.mount(annRow, ctx);
  root.append(selBand, guide, playhead, tip);

  // ---- state
  let plotW = 100, dpr = 1, raf = 0, destroyed = false, layoutDirty = true, drawDirty = true, hover = null, drag = null, pendingSeek = null;
  let theme = readTheme(root);
  let selSpan = null;
  const X = (t) => ((t - view.t0) * plotW) / (view.t1 - view.t0);
  const tAt = (x) => view.t0 + (x / plotW) * (view.t1 - view.t0);
  const request = () => { if (!raf && !destroyed) raf = requestAnimationFrame(() => { raf = 0; draw(); }); };
  const dirty = () => { drawDirty = true; request(); };

  function measure() {
    plotW = Math.max(60, root.clientWidth - LAYOUT.labelW - LAYOUT.padR);
    dpr = window.devicePixelRatio || 1;
    for (const l of lanes) {
      const w = Math.round(plotW * dpr), h = Math.round(LAYOUT.laneH * dpr);
      if (l.canvas.width !== w || l.canvas.height !== h) { l.canvas.width = w; l.canvas.height = h; drawDirty = true; }
      l.canvas.style.width = plotW + "px"; l.canvas.style.height = LAYOUT.laneH + "px";
    }
    layoutDirty = false; drawDirty = true;
  }

  function drawLane(l) {
    const g = l.g, sx = l.canvas.width / plotW, sy = l.canvas.height / LAYOUT.laneH, h = LAYOUT.laneH;
    g.setTransform(sx, 0, 0, sy, 0, 0);
    g.fillStyle = theme.surface; g.fillRect(0, 0, plotW, h);
    const xa = X(0), xb = X(duration());
    g.fillStyle = theme.outside;
    if (xa > 0) g.fillRect(0, 0, Math.min(plotW, xa), h);
    if (xb < plotW) g.fillRect(Math.max(0, xb), 0, plotW - Math.max(0, xb), h);
    const cov = (l.cov = laneCoverage(l, view.t0, view.t1, Math.ceil(plotW), l.cov));
    const y0 = l.points ? 2 : 4, hh = h - 2 * y0;
    const color = theme.series[(l.slot - 1) % theme.series.length];
    g.fillStyle = color;
    let run = -1;
    const flushRun = (end) => { if (run >= 0) { g.globalAlpha = 1; g.fillRect(run, y0, end - run, hh); run = -1; } };
    for (let c = 0; c < Math.ceil(plotW); c++) {
      const a = Math.min(1, cov[c]);
      if (a >= 0.999) { if (run < 0) run = c; continue; }
      flushRun(c);
      if (a > 0.04) { g.globalAlpha = 0.3 + 0.7 * a; g.fillRect(c, y0, 1, hh); }
    }
    flushRun(Math.ceil(plotW));
    g.globalAlpha = 1;
    g.strokeStyle = theme.grid; g.lineWidth = 1; g.beginPath(); g.moveTo(0, h - 0.5 / sy); g.lineTo(plotW, h - 0.5 / sy); g.stroke();
  }

  function draw() {
    if (destroyed) return;
    flushSeek();
    if (layoutDirty) measure();
    if (drawDirty) { theme = readTheme(root); for (const l of lanes) if (l.on) drawLane(l); drawDirty = false; }
    const px = X(clock.t);
    playhead.hidden = !(px >= -2 && px <= plotW + 2);
    playhead.style.left = LAYOUT.labelW + px - 1 + "px";
    if (hover) { guide.hidden = false; guide.style.left = LAYOUT.labelW + hover.x + "px"; } else guide.hidden = true;
    if (selSpan) {
      const a = clamp(X(selSpan.t0), 0, plotW), b = clamp(X(selSpan.t1), 0, plotW);
      selBand.hidden = selSpan.t1 < view.t0 || selSpan.t0 > view.t1;
      selBand.style.left = LAYOUT.labelW + a + "px"; selBand.style.width = Math.max(2, b - a) + "px";
    } else selBand.hidden = true;
  }

  // ---- pointer input per lane: click / drag seek, hover tooltip
  function xIn(l, e) { return clamp(e.clientX - l.plot.getBoundingClientRect().left, 0, plotW); }
  function seekNow(t) { clock.seek(clamp(t, 0, duration()), "lanes"); }
  function flushSeek() { if (pendingSeek != null) { const t = pendingSeek; pendingSeek = null; seekNow(t); } }
  function placeTip(cx, cy) {
    tip.hidden = false;
    const w = tip.offsetWidth, h = tip.offsetHeight, vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    tip.style.left = clamp(cx + 14 + w > vw - 4 ? cx - 14 - w : cx + 14, 4, Math.max(4, vw - w - 4)) + "px";
    tip.style.top = clamp(cy - h - 12, 4, Math.max(4, vh - h - 4)) + "px";
  }
  function describe(l, k) {
    const orig = l.src ? l.src[k] : k;
    tip.replaceChildren();
    tip.append(el("strong", "", `${l.meta.label}: ${orig + 1} of ${l.n}`));
    const d = l.t1[k] - l.t0[k];
    tip.append(el("div", "", `${fmt.localMs(l.t0[k])}  ·  video ${fmt.video(l.t0[k])}`));
    tip.append(el("div", "", d > 0 ? `Duration: ${fmtDuration(d)}` : "A moment (no duration)"));
    const ex = l.extra;
    if (ex.x_px && ex.y_px) tip.append(el("div", "", `Gaze position: x ${Math.round(ex.x_px[orig])} px, y ${Math.round(ex.y_px[orig])} px`));
    for (const key of Object.keys(ex)) {
      if (key === "x_px" || key === "y_px" || key === "duration_ms" || !Number.isFinite(ex[key][orig])) continue;
      const [name, unit, dec] = EXTRA_LABELS[key] || [key.replace(/_/g, " "), "", 2];
      tip.append(el("div", "", `${name}: ${ex[key][orig].toFixed(dec)}${unit ? " " + unit : ""}`));
    }
  }

  function wirePointer(l) {
    const plot = l.plot;
    plot.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      tip.hidden = true;
      try { plot.setPointerCapture(e.pointerId); } catch { /* a synthetic pointer cannot be captured */ }
      drag = true;
      seekNow(tAt(xIn(l, e)));
    });
    plot.addEventListener("pointermove", (e) => {
      const x = xIn(l, e), t = tAt(x);
      if (drag) { pendingSeek = t; request(); return; }
      if ((e.buttons & 4) === 4) return;
      hover = { x, t };
      const k = findInterval(l, t, (3 * (view.t1 - view.t0)) / plotW);
      if (k >= 0) { describe(l, k); placeTip(e.clientX, plot.getBoundingClientRect().top); } else tip.hidden = true;
      request();
    });
    const end = (e) => { if (drag) { drag = null; pendingSeek = null; seekNow(tAt(xIn(l, e))); } };
    plot.addEventListener("pointerup", end);
    plot.addEventListener("pointercancel", () => { drag = null; pendingSeek = null; });
    plot.addEventListener("pointerleave", () => { if (!drag) { hover = null; tip.hidden = true; request(); } });
  }

  // ---- events from the rest of the app
  const onTime = () => { if (!raf) request(); };
  const onView = dirty;
  const onSelect = (e) => {
    const d = e.detail || {};
    selSpan = Number.isFinite(d.t0_ms) ? { t0: d.t0_ms, t1: Number.isFinite(d.t1_ms) ? d.t1_ms : d.t0_ms } : null;
    request();
  };
  // 'data:reloaded' (the shell fetched data again, e.g. after the user shifted a source): the lanes of the eye tracker are never shifted, so normally
  // nothing changes here and this is only a redraw. A lane whose arrays are no longer the ones it was built from (sorted copy, running maximum of the
  // ends) is made again from the new ones.
  const onReloaded = () => {
    for (const l of lanes) {
      const data = ctx.data.lanes[l.id];
      if (!data || (data.t0_ms === l.srcT0 && data.t1_ms === l.srcT1)) continue;
      Object.assign(l, makeLane(l.meta, data, l.idx), { on: l.on, srcT0: data.t0_ms, srcT1: data.t1_ms });
      l.count.textContent = String(l.n);
      l.canvas.setAttribute("aria-label", `${l.meta.label}: ${l.n} intervals`);
    }
    dirty();
  };
  clock.addEventListener("time", onTime);
  view.addEventListener("view", onView);
  bus.addEventListener("select", onSelect);
  bus.addEventListener("data:reloaded", onReloaded);
  const ro = new ResizeObserver(() => { layoutDirty = true; ann.resize(); request(); });
  ro.observe(root);
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  mq.addEventListener("change", dirty);
  const mo = new MutationObserver(dirty);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
  measure(); request();

  return {
    resize() { layoutDirty = true; ann.resize(); request(); },
    destroy() {
      destroyed = true;
      if (raf) cancelAnimationFrame(raf);
      clock.removeEventListener("time", onTime);
      view.removeEventListener("view", onView);
      bus.removeEventListener("select", onSelect);
      bus.removeEventListener("data:reloaded", onReloaded);
      mq.removeEventListener("change", dirty);
      ro.disconnect(); mo.disconnect();
      lanes.forEach((l) => l.detach());
      ann.destroy();
      root.remove();
    },
    annotations: ann,
    /** Used by the self-test only. */
    probe: {
      root, tip, playhead, guide, lanes,
      flush() { drawDirty = true; draw(); },
      geometry() { return { plotW, dpr, laneH: LAYOUT.laneH, rect: lanes.length ? lanes[0].plot.getBoundingClientRect() : null }; },
      pixel(l, x, y) { draw(); const sx = l.canvas.width / plotW, sy = l.canvas.height / LAYOUT.laneH; const d = l.g.getImageData(Math.round(x * sx), Math.round(y * sy), 1, 1).data; return [d[0], d[1], d[2], d[3]]; },
      lane(id) { return lanes.find((l) => l.id === id) || null; },
    },
  };
}
