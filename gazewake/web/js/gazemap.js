// The "Gaze" tab of the analysis drawer: where the person looked in the camera's field of view, for one stretch of the walk
// (docs/FEATURES_SPEC.md section 1). A heat map of the counts from api/rec/<rid>/gazemap on a neutral field with the 4:3 frame of the camera, the
// fixations as dots (switchable), a cross at the middle of the picture, a colour scale, and a text that says the same in words.
//
//   mount(host, ctx) -> {resize(), destroy(), onShow(), onHide()}
// The colours come from the CSS variables --gz-* (css/metrics.css; light, dark and forced-colours values), read again whenever the scheme changes.
import { HOW, POINT_NOTE, appendStylesheet, createPicker, createRequester, el, formatNumber, formatPercent, isStaleError, plainError, windowText } from "./segments.js";

export const LEAD = "Where the person looked in the camera's field of view. The camera turns with the head, so this is not a position on the street.";
export const BINS = [32, 24];
const REGION = [["upper left", "top", "upper right"], ["left", "centre", "right"], ["lower left", "bottom", "lower right"]];
const PREF = "gazemap";

// ---------------------------------------------------------------- colours

/** [r, g, b] of "#rgb", "#rrggbb" or "rgb(r, g, b)"; null for anything else (a system colour of the forced-colours mode, for example). */
export function parseColor(text) {
  const t = String(text).trim();
  let m = /^#([0-9a-f]{3})$/i.exec(t);
  if (m) return [...m[1]].map((c) => parseInt(c + c, 16));
  m = /^#([0-9a-f]{6})$/i.exec(t);
  if (m) return [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16));
  m = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i.exec(t);
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

/** The colour at position t (0 = lowest, 1 = highest) of a ramp of colour stops, as "rgb(r, g, b)"; null when a stop cannot be read. */
export function rampColor(stops, t) {
  const rgb = stops.map(parseColor);
  if (rgb.some((c) => !c)) return null;
  const x = Math.min(1, Math.max(0, t)) * (rgb.length - 1);
  const i = Math.min(rgb.length - 2, Math.floor(x));
  const f = x - i;
  const c = rgb[i].map((v, k) => Math.round(v + (rgb[i + 1][k] - v) * f));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}

export function readColors(node) {
  const cs = getComputedStyle(node);
  const v = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
  return {
    field: v("--gz-field", "#e2e2de"), frame: v("--gz-frame", "#6e6e6e"), cross: v("--gz-cross", "#111111"), dot: v("--gz-dot", "#eb6834"), ring: v("--gz-ring", "#ffffff"),
    ramp: ["--gz-r0", "--gz-r1", "--gz-r2", "--gz-r3"].map((n, i) => v(n, ["#86b6ef", "#3987e5", "#1c5cab", "#0d366b"][i])),
  };
}

// ---------------------------------------------------------------- the words

/**
 * What the map says in words: {n, text, peak: {count, col, row, where}, middle}. `middle` = share of the placed samples in the middle third (about).
 * "Gaze samples" means the same thing here as in the Metrics tab: ALL the samples of the stretch (`samples_total` of the answer, when the server gives
 * it); the map counts only those that could be PLACED in the picture (`n`), and the sentence says so.
 */
export function summarize(d) {
  const [nx, ny] = d.bins;
  if (!d.n) return { n: 0, text: d.note || "There are no gaze samples in this stretch.", peak: null, middle: null };
  const total = Number.isFinite(d.samples_total) && d.samples_total >= d.n ? d.samples_total : null;
  let peak = { count: -1, col: 0, row: 0 };
  let inMiddle = 0;
  for (let j = 0; j < ny; j++) {
    for (let i = 0; i < nx; i++) {
      const c = d.counts[j][i];
      if (c > peak.count) peak = { count: c, col: i, row: j };
      const cx = (i + 0.5) / nx, cy = (j + 0.5) / ny;
      if (cx >= 1 / 3 && cx <= 2 / 3 && cy >= 1 / 3 && cy <= 2 / 3) inMiddle += c;
    }
  }
  const third = (k, n) => Math.min(2, Math.floor(((k + 0.5) / n) * 3));
  peak.where = REGION[third(peak.row, ny)][third(peak.col, nx)];
  const middle = inMiddle / d.n;
  const text = `${total === null ? formatNumber(d.n, 0) : `${formatNumber(d.n, 0)} of ${formatNumber(total, 0)}`} gaze samples could be placed in the picture (glasses worn, eyes open, inside the picture). `
    + `The busiest cell lies in the ${peak.where} of the picture and holds ${formatPercent(peak.count / d.n)} of the placed samples. `
    + `About ${formatPercent(middle, 0)} of them fell in the middle third of the picture.`;
  return { n: d.n, text, peak, middle };
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx) {
  const sheet = appendStylesheet(host.ownerDocument);
  const uid = `gz-${Math.random().toString(36).slice(2, 8)}`;
  const prefs = ctx.api && ctx.api.prefs;
  const saved = (prefs && prefs.get(PREF, null)) || {};
  const options = { dots: saved.dots !== false, mode: saved.mode === "share" ? "share" : "count" };
  const save = () => { if (prefs) prefs.set(PREF, { dots: options.dots, mode: options.mode }); };

  const root = el("div", "gz-root");
  const pickHost = el("div", "gz-pick");
  const windowLine = el("p", "gz-window");
  windowLine.setAttribute("aria-live", "polite");
  const walkNote = el("p", "gz-walknote");                        // "The walk lies outside the recording ..., so the whole recording is used."
  walkNote.hidden = true;
  const pointLine = el("p", "gz-pointnote");
  pointLine.hidden = true;
  const status = el("div", "gz-status");
  status.setAttribute("role", "status");
  const errorBox = el("div", "gz-error");
  errorBox.setAttribute("role", "alert");
  errorBox.hidden = true;
  const errorText = el("span", "gz-error-text");
  const retry = el("button", "gz-button", "Try again");
  retry.type = "button";
  errorBox.append(errorText, retry);
  const lead = el("p", "gz-lead", LEAD);

  const figure = el("figure", "gz-figure");
  const stage = el("div", "gz-stage");
  const canvas = el("canvas", "gz-canvas");
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "Heat map of where the person looked. Not loaded yet.");
  const tip = el("div", "gz-tip");
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  stage.append(canvas, tip);
  const summary = el("figcaption", "gz-summary");
  summary.id = `${uid}-summary`;
  canvas.setAttribute("aria-describedby", summary.id);
  figure.append(stage);

  const legend = el("div", "gz-legend");
  const legendLow = el("span", "gz-legend-low", "0");
  const bar = el("canvas", "gz-legend-bar");
  bar.width = 160;
  bar.height = 12;
  bar.setAttribute("aria-hidden", "true");
  const legendHigh = el("span", "gz-legend-high");
  const legendName = el("span", "gz-legend-name");
  legend.append(legendName, legendLow, bar, legendHigh);

  const controls = el("div", "gz-controls");
  const dotsLabel = el("label", "gz-check");
  const dotsBox = el("input");
  dotsBox.type = "checkbox";
  dotsBox.checked = options.dots;
  dotsLabel.append(dotsBox, el("span", "", " Show fixations (dots)"));
  const modeSet = el("fieldset", "gz-mode");
  modeSet.appendChild(el("legend", "", "Colour scale shows"));
  const radios = {};
  for (const [value, text] of [["count", "number of samples"], ["share", "share of the placed samples"]]) {
    const label = el("label", "gz-check");
    const r = el("input");
    r.type = "radio";
    r.name = `${uid}-mode`;
    r.value = value;
    r.checked = options.mode === value;
    radios[value] = r;
    label.append(r, el("span", "", ` ${text}`));
    modeSet.appendChild(label);
  }
  controls.append(dotsLabel, modeSet);
  const how = el("p", "gz-how", HOW.gaze);
  figure.append(legend, summary);
  root.append(pickHost, windowLine, walkNote, pointLine, status, errorBox, lead, figure, controls, how);
  host.appendChild(root);

  let data = null;
  let words = null;
  let destroyed = false;
  let picker = null;

  function setBusy(on) {
    root.classList.toggle("is-busy", on);
    if (on) {
      status.textContent = "Computing ...";
      errorBox.hidden = true;
    }
  }

  // ---- drawing
  function drawLegend(c) {
    const g = bar.getContext("2d");
    g.clearRect(0, 0, bar.width, bar.height);
    for (let x = 0; x < bar.width; x++) {
      const color = rampColor(c.ramp, x / (bar.width - 1));
      g.globalAlpha = color ? 1 : 0.15 + 0.85 * (x / (bar.width - 1));
      g.fillStyle = color || c.ramp[3];
      g.fillRect(x, 0, 1, bar.height);
    }
    g.globalAlpha = 1;
    g.strokeStyle = c.frame;
    g.lineWidth = 1;
    g.strokeRect(0.5, 0.5, bar.width - 1, bar.height - 1);
  }

  function draw() {
    if (destroyed) return;
    const width = stage.clientWidth;
    if (width < 40) return;                                      // hidden or not laid out yet; drawn again by resize() / onShow()
    const ratio = data ? data.height_px / data.width_px : 0.75;
    const cssW = width, cssH = Math.round(width * ratio);
    const dpr = window.devicePixelRatio || 1;
    const W = Math.round(cssW * dpr), H = Math.round(cssH * dpr);
    if (canvas.width !== W || canvas.height !== H) {
      canvas.width = W;
      canvas.height = H;
    }
    canvas.style.height = `${cssH}px`;
    const colors = readColors(root);
    const g = canvas.getContext("2d");
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalAlpha = 1;
    g.fillStyle = colors.field;
    g.fillRect(0, 0, W, H);
    if (data && data.n > 0) {
      const [nx, ny] = data.bins;
      const peak = Math.max(1, data.max);
      for (let j = 0; j < ny; j++) {
        for (let i = 0; i < nx; i++) {
          const c = data.counts[j][i];
          if (!c) continue;
          const t = c / peak;
          const color = rampColor(colors.ramp, t);
          g.globalAlpha = color ? 1 : 0.2 + 0.8 * t;                                    // a system colour (forced colours) cannot be mixed: use its strength
          g.fillStyle = color || colors.ramp[3];
          const x0 = Math.round((i * W) / nx), x1 = Math.round(((i + 1) * W) / nx);
          const y0 = Math.round((j * H) / ny), y1 = Math.round(((j + 1) * H) / ny);
          g.fillRect(x0, y0, x1 - x0, y1 - y0);
        }
      }
      g.globalAlpha = 1;
    }
    // the frame of the camera picture and the cross at its middle
    g.lineWidth = Math.max(1, Math.round(dpr));
    g.strokeStyle = colors.frame;
    g.strokeRect(g.lineWidth / 2, g.lineWidth / 2, W - g.lineWidth, H - g.lineWidth);
    const arm = Math.round(Math.min(W, H) * 0.04);
    const cx = Math.round(W / 2), cy = Math.round(H / 2);
    const line = Math.max(1, Math.round(dpr));
    const half = (line % 2) / 2;                                                            // an odd line width is crisp only on the middle of a pixel
    for (const [color, width] of [[colors.ring, line * 3], [colors.cross, line]]) {         // a halo first, so that the cross shows on dark and on light cells
      g.strokeStyle = color;
      g.lineWidth = width;
      g.beginPath();
      g.moveTo(cx - arm, cy + half);
      g.lineTo(cx + arm + 1, cy + half);
      g.moveTo(cx + half, cy - arm);
      g.lineTo(cx + half, cy + arm + 1);
      g.stroke();
    }
    if (data && options.dots) {
      const r = Math.max(3, Math.round(3.5 * dpr));
      for (const d of data.fixations) {
        const x = (d.x / data.width_px) * W, y = (d.y / data.height_px) * H;
        if (x < 0 || y < 0 || x > W || y > H) continue;
        g.beginPath();
        g.arc(x, y, r, 0, 2 * Math.PI);
        g.fillStyle = colors.dot;
        g.fill();
        g.lineWidth = Math.max(1, Math.round(dpr));
        g.strokeStyle = colors.ring;
        g.stroke();
      }
    }
    drawLegend(colors);
  }

  function describe() {
    if (!data) return;
    const hasData = data.n > 0;
    legend.hidden = !hasData;
    if (hasData) {
      const share = options.mode === "share";
      legendName.textContent = share ? "Share of the placed samples in a cell:" : "Samples in a cell:";
      legendLow.textContent = share ? "0 %" : "0";
      legendHigh.textContent = share ? formatPercent(data.max / data.n) : `${formatNumber(data.max, 0)} (busiest cell)`;
    }
    summary.textContent = words.text;
    canvas.setAttribute("aria-label", `Heat map of where the person looked in the camera picture, in a grid of ${data.bins[0]} by ${data.bins[1]} cells. ${words.text}`);
  }

  function render(answer, segment, span) {
    data = answer;
    words = summarize(data);
    status.textContent = "";
    errorBox.hidden = true;
    root.classList.remove("is-busy");
    windowLine.textContent = "";
    windowLine.append(el("strong", "", segment.label), ` - ${span}.`);
    pointLine.textContent = segment.point ? POINT_NOTE : "";
    pointLine.hidden = !segment.point;
    describe();
    draw();
  }

  function fail(e) {
    root.classList.remove("is-busy");
    status.textContent = "";
    errorText.textContent = plainError(e);
    retry.hidden = isStaleError(e);                                 // a page whose GazeWake was closed cannot be helped by asking again: the sentence says what to do
    errorBox.hidden = false;
  }

  const requester = createRequester({
    get: async () => {
      const segment = picker.get();
      const query = `${segment.query ? `${segment.query}&` : "?"}bins=${BINS[0]}x${BINS[1]}`;
      const answer = await ctx.api.getJson(`api/rec/${ctx.session.rid}/gazemap${query}`);
      // the answer does not repeat the stretch; the words use the chosen one, cut to the recording as the server cuts it (the same words as the Metrics tab)
      const t0 = Math.max(0, segment.t0_ms), t1 = Math.min(ctx.session.duration_ms, segment.t1_ms);
      return { answer, segment, span: windowText(ctx.fmt, t0, t1) };
    },
    onStart: () => setBusy(true),
    onData: ({ answer, segment, span }) => render(answer, segment, span),
    onError: fail,
  });

  // ---- reading the map with the pointer (the text above says the same in words)
  const onMove = (ev) => {
    if (!data || !data.n) { tip.hidden = true; return; }
    const box = canvas.getBoundingClientRect();
    const fx = (ev.clientX - box.left) / box.width, fy = (ev.clientY - box.top) / box.height;
    if (fx < 0 || fx >= 1 || fy < 0 || fy >= 1) { tip.hidden = true; return; }
    const [nx, ny] = data.bins;
    const i = Math.floor(fx * nx), j = Math.floor(fy * ny);
    const c = data.counts[j][i];
    tip.textContent = `${formatNumber(c, 0)} sample${c === 1 ? "" : "s"} (${formatPercent(c / data.n)}) in column ${i + 1} of ${nx}, row ${j + 1} of ${ny}`;
    tip.hidden = false;
    tip.style.left = `${Math.min(ev.clientX - box.left + 12, Math.max(0, box.width - 200))}px`;
    tip.style.top = `${Math.max(0, ev.clientY - box.top - 34)}px`;
  };
  const onLeave = () => { tip.hidden = true; };
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerleave", onLeave);
  dotsBox.addEventListener("change", () => { options.dots = dotsBox.checked; save(); draw(); });
  for (const [value, r] of Object.entries(radios)) r.addEventListener("change", () => { if (r.checked) { options.mode = value; save(); describe(); } });
  retry.addEventListener("click", () => requester.request());
  const onReloaded = () => requester.request();
  ctx.bus.addEventListener("data:reloaded", onReloaded);

  // ---- the colours change with the scheme; the picture changes with the width of the drawer
  const queries = [matchMedia("(prefers-color-scheme: dark)"), matchMedia("(forced-colors: active)")];
  const onScheme = () => draw();
  for (const q of queries) q.addEventListener("change", onScheme);
  if (!sheet.sheet) sheet.addEventListener("load", onScheme);                // the colours are known only once the stylesheet is in effect
  const watcher = typeof ResizeObserver === "function" ? new ResizeObserver(() => draw()) : null;
  if (watcher) watcher.observe(stage);

  const showWalkNote = () => {
    const text = picker ? picker.note() : "";
    walkNote.textContent = text;
    walkNote.hidden = !text;
  };
  picker = createPicker(pickHost, ctx, { onChange: () => { showWalkNote(); requester.request(); } });
  showWalkNote();
  requester.setVisible(!host.closest("[hidden]"));
  requester.request();
  draw();

  return {
    resize() { draw(); },
    onShow() { requester.setVisible(true); draw(); },
    onHide() { requester.setVisible(false); },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      requester.destroy();
      ctx.bus.removeEventListener("data:reloaded", onReloaded);
      for (const q of queries) q.removeEventListener("change", onScheme);
      sheet.removeEventListener("load", onScheme);
      if (watcher) watcher.disconnect();
      canvas.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("pointerleave", onLeave);
      picker.destroy();
      host.textContent = "";
    },
  };
}
