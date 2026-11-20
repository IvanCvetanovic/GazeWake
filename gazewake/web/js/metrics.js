// The "Metrics" tab of the analysis drawer: the numbers of one stretch of the walk (docs/FEATURES_SPEC.md section 1), grouped as small tables
// (eye movement, route, signals), each with one plain sentence on how it is computed, the server's notes under them, "Copy as text" and
// "Download segments (CSV)". The numbers come from api/rec/<rid>/metrics (gazewake/metrics.py); this file only lays them out.
//
//   mount(host, ctx) -> {resize(), destroy(), onShow(), onHide()}
import { unitLabel } from "./units.js";
import { HOW, NO_DATA, POINT_NOTE, PX_NOTE, appendStylesheet, createPicker, createRequester, el, formatNumber, formatPercent, isStaleError, plainError, windowText, withUnit } from "./segments.js";

// ---------------------------------------------------------------- what is shown (one model for the screen and for "Copy as text")

const count = (n) => formatNumber(n, 0);

/** The rows of the eye-movement table: [label, text]. */
function eyeRows(eye) {
  const f = eye.fixations, s = eye.saccades, b = eye.blinks, g = eye.gaze_px;
  return [
    // "Gaze samples" is always ALL the gaze samples of the stretch; the Gaze tab says how many of them could be placed in the picture
    ["Gaze samples", count(eye.gaze_samples)],
    ["Glasses worn", formatPercent(eye.worn_fraction)],
    ["Usable gaze (eyes open and found)", formatPercent(eye.valid_fraction)],
    ["Fixations", count(f.count)],
    ["Fixations per minute", formatNumber(f.per_minute)],                      // the label already says "per minute"
    ["Fixation length, mean", withUnit(f.mean_duration_ms, "ms")],
    ["Fixation length, median", withUnit(f.median_duration_ms, "ms")],
    ["Saccades", count(s.count)],
    ["Saccade size, mean", withUnit(s.mean_amplitude_deg, "degrees")],
    ["Saccade peak speed, mean", withUnit(s.mean_peak_velocity_px_s, "px/s")],
    ["Blinks", count(b.count)],
    ["Blinks per minute", formatNumber(b.per_minute)],
    ["Blink length, mean", withUnit(b.mean_duration_ms, "ms")],
    ["Pupil size, left eye", withUnit(eye.pupil_mm.left, "mm")],
    ["Pupil size, right eye", withUnit(eye.pupil_mm.right, "mm")],
    ["Gaze position, mean x", withUnit(g.mean_x, "px")],
    ["Gaze position, mean y", withUnit(g.mean_y, "px")],
    ["Gaze position, spread in x (standard deviation)", withUnit(g.sd_x, "px")],
    ["Gaze position, spread in y (standard deviation)", withUnit(g.sd_y, "px")],
  ];
}

function routeRows(r) {
  return [
    ["GPS points in the stretch", count(r.fixes)],
    ["Route covered", formatPercent(r.coverage_fraction)],
    ["Distance", withUnit(r.distance_m, "m")],
    ["Mean speed", withUnit(r.mean_speed_ms, "m/s")],
    ["Top speed", withUnit(r.max_speed_ms, "m/s")],
  ];
}

/** One signal as texts: {name, unit, group, cells: {n, covers, mean, min, max, first, last}}. */
function signalRow(s) {
  const unit = unitLabel(s.unit);
  return {
    name: s.label || s.id, unit, group: s.group || "Other", empty: !s.n,
    cells: { n: count(s.n), covers: formatPercent(s.coverage_fraction, 0), mean: formatNumber(s.mean), min: formatNumber(s.min), max: formatNumber(s.max), first: formatNumber(s.first), last: formatNumber(s.last) },
  };
}

/**
 * Everything that is shown for one answer of the server, as plain texts. `segment` is the choice the answer belongs to.
 * -> {label, span, pointNote, unitNote, eye: [[label, text]], route: [[label, text]], signals: [{name, unit, group, empty, cells}], notes: [text]}
 */
export function buildModel(data, segment, fmt) {
  const w = data.window;
  return {
    label: segment ? segment.label : "",
    span: windowText(fmt, w.t0_ms, w.t1_ms, w.duration_s),                      // the same words as the Gaze tab
    pointNote: segment && segment.point ? POINT_NOTE : "",
    unitNote: PX_NOTE,
    eye: eyeRows(data.eye),
    route: routeRows(data.route),
    signals: data.signals.map(signalRow),
    notes: data.notes.map(String),
  };
}

/** The same numbers as plain text, for pasting into an email or a document. */
export function modelToText(m) {
  const lines = [`GazeWake: numbers for "${m.label}"`, m.span + (m.pointNote ? `. ${m.pointNote}` : ""), "", "Eye movement"];
  for (const [label, text] of m.eye) lines.push(`${label}: ${text}`);
  if (m.unitNote) lines.push(m.unitNote);
  lines.push("", "Route");
  for (const [label, text] of m.route) lines.push(`${label}: ${text}`);
  lines.push("", "Signals");
  if (!m.signals.length) lines.push(NO_DATA);
  for (const s of m.signals) {
    const c = s.cells;
    const u = s.unit ? ` (${s.unit})` : "";
    lines.push(s.empty ? `${s.name}${u}: ${NO_DATA}` : `${s.name}${u}: mean ${c.mean}, lowest ${c.min}, highest ${c.max}, first ${c.first}, last ${c.last}; ${c.n} value${c.n === "1" ? "" : "s"}, covers ${c.covers}`);
  }
  if (m.notes.length) {
    lines.push("", "Notes");
    for (const n of m.notes) lines.push(`- ${n}`);
  }
  return lines.join("\n") + "\n";
}

// ---------------------------------------------------------------- the tab

const SIGNAL_HEAD = ["Signal", "Values", "Covers", "Mean", "Min", "Max", "First", "Last"];

function pairTable(rows) {
  const table = el("table", "mt-table");
  const head = el("thead", "sr-only");
  const hr = el("tr");
  hr.append(el("th", "", "Measure"), el("th", "", "Value"));
  head.appendChild(hr);
  const body = el("tbody");
  for (const [label, text] of rows) {
    const tr = el("tr");
    const th = el("th", "", label);
    th.scope = "row";
    tr.append(th, el("td", text === NO_DATA ? "mt-nodata" : "mt-value", text));
    body.appendChild(tr);
  }
  table.append(head, body);
  return table;
}

function signalTable(signals) {
  const table = el("table", "mt-table mt-signals");
  const wrap = el("div", "mt-scroll");                      // a very narrow drawer scrolls the table, never the whole tab
  wrap.appendChild(table);
  const head = el("thead");
  const hr = el("tr");
  for (const name of SIGNAL_HEAD) {
    const th = el("th", name === "Signal" ? "" : "mt-num", name);
    th.scope = "col";
    hr.appendChild(th);
  }
  head.appendChild(hr);
  table.appendChild(head);
  const groups = new Map();
  for (const s of signals) {
    if (!groups.has(s.group)) groups.set(s.group, []);
    groups.get(s.group).push(s);
  }
  for (const [group, list] of groups) {
    const body = el("tbody");
    const gr = el("tr", "mt-groupname");
    const gh = el("th", "", group);
    gh.scope = "colgroup";
    gh.colSpan = SIGNAL_HEAD.length;
    gr.appendChild(gh);
    body.appendChild(gr);
    for (const s of list) {
      const tr = el("tr", s.empty ? "is-empty" : "");
      const th = el("th", "mt-signalname", s.name);
      th.scope = "row";
      if (s.unit) th.appendChild(el("span", "mt-unit", ` (${s.unit})`));
      tr.appendChild(th);
      const c = s.cells;
      const shown = s.empty ? { n: "0", covers: NO_DATA, mean: NO_DATA, min: NO_DATA, max: NO_DATA, first: NO_DATA, last: NO_DATA } : c;
      for (const key of ["n", "covers", "mean", "min", "max", "first", "last"]) {
        const text = shown[key];
        tr.appendChild(el("td", `mt-num ${text === NO_DATA ? "mt-nodata" : "mt-value"}`, text));
      }
      body.appendChild(tr);
    }
    table.appendChild(body);
  }
  return wrap;
}

export function mount(host, ctx) {
  appendStylesheet(host.ownerDocument);
  const uid = `mt-${Math.random().toString(36).slice(2, 8)}`;
  const root = el("div", "mt-root");
  const pickHost = el("div", "mt-pick");
  const windowLine = el("p", "mt-window");
  windowLine.setAttribute("aria-live", "polite");
  const walkNote = el("p", "mt-walknote");                        // "The walk lies outside the recording ..., so the whole recording is used."
  walkNote.hidden = true;
  const pointLine = el("p", "mt-pointnote");
  const status = el("div", "mt-status");
  status.setAttribute("role", "status");
  const errorBox = el("div", "mt-error");
  errorBox.setAttribute("role", "alert");
  errorBox.hidden = true;
  const errorText = el("span", "mt-error-text");
  const retry = el("button", "mt-button", "Try again");
  retry.type = "button";
  errorBox.append(errorText, retry);
  const result = el("div", "mt-result");
  const notesBox = el("section", "mt-notes-box");
  const actions = el("div", "mt-actions");
  const copy = el("button", "mt-button", "Copy as text");
  copy.type = "button";
  copy.disabled = true;
  const download = el("a", "mt-button", "Download segments (CSV)");
  download.setAttribute("download", "gazewake_segments.csv");
  try {
    download.href = ctx.api.url(`api/rec/${ctx.session.rid}/export/segments.csv`);
  } catch (e) {
    download.setAttribute("aria-disabled", "true");                 // the page was not opened from GazeWake's own address: there is nothing to download
  }
  download.title = "One table with a row for the whole recording, the walk and each of your annotations.";
  const where = el("p", "mt-small", "The file is saved by your browser, in its download folder. It describes a real walk: move it to your protected project folder and delete the download.");
  const fallback = el("div", "mt-fallback");
  fallback.hidden = true;
  const fallbackLabel = el("label", "", "Your browser did not allow copying. The text is selected: press Ctrl+C to copy it.");
  const area = el("textarea", "mt-textarea");
  area.readOnly = true;
  area.rows = 8;
  area.id = `${uid}-text`;
  fallbackLabel.htmlFor = area.id;
  fallback.append(fallbackLabel, area);
  actions.append(copy, download);
  root.append(pickHost, windowLine, walkNote, pointLine, status, errorBox, result, notesBox, actions, where, fallback);
  host.appendChild(root);

  let model = null;
  let destroyed = false;
  let picker = null;
  const say = (text) => ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info", text } }));

  function setBusy(on) {
    result.setAttribute("aria-busy", String(on));
    root.classList.toggle("is-busy", on);
    if (on) {
      status.textContent = "Computing ...";
      errorBox.hidden = true;
    }
  }

  function render(data, segment) {
    model = buildModel(data, segment, ctx.fmt);
    status.textContent = "";
    errorBox.hidden = true;
    result.setAttribute("aria-busy", "false");
    root.classList.remove("is-busy");
    windowLine.textContent = "";
    windowLine.append(el("strong", "", model.label), ` - ${model.span}.`);
    pointLine.textContent = model.pointNote;
    pointLine.hidden = !model.pointNote;
    result.textContent = "";
    const groups = [["Eye movement", HOW.eye, pairTable(model.eye)], ["Route", HOW.route, pairTable(model.route)], ["Signals", HOW.signals, null]];
    groups.forEach(([title, how, table], i) => {
      const unitNote = i === 0 && model.unitNote ? el("p", "mt-small mt-units", model.unitNote) : null;       // "px" is explained once, under the eye table
      const section = el("section", "mt-group");
      const h = el("h3", "mt-group-title", title);
      h.id = `${uid}-g${i}`;
      const p = el("p", "mt-how", how);
      p.id = `${uid}-h${i}`;
      const t = table || (model.signals.length ? signalTable(model.signals) : el("p", "mt-nodata", NO_DATA));
      const inner = t.tagName === "TABLE" ? t : t.querySelector("table");
      if (inner) {
        inner.setAttribute("aria-labelledby", h.id);
        inner.setAttribute("aria-describedby", p.id);
      }
      section.append(h, p, t);
      if (unitNote) section.appendChild(unitNote);
      result.appendChild(section);
    });
    notesBox.textContent = "";
    if (model.notes.length) {
      notesBox.appendChild(el("h3", "mt-group-title", "Notes about this stretch"));
      const ul = el("ul", "mt-notes");
      for (const n of model.notes) ul.appendChild(el("li", "", n));
      notesBox.appendChild(ul);
    }
    copy.disabled = false;
  }

  function fail(e) {
    result.setAttribute("aria-busy", "false");
    root.classList.remove("is-busy");
    status.textContent = "";
    errorText.textContent = plainError(e);
    retry.hidden = isStaleError(e);                                 // a page whose GazeWake was closed cannot be helped by asking again: the sentence says what to do
    errorBox.hidden = false;
  }

  const requester = createRequester({
    get: () => {
      const segment = picker.get();
      return ctx.api.getJson(`api/rec/${ctx.session.rid}/metrics${segment.query}`).then((data) => ({ data, segment }));
    },
    onStart: () => setBusy(true),
    onData: ({ data, segment }) => render(data, segment),
    onError: fail,
  });

  const showWalkNote = () => {
    const text = picker ? picker.note() : "";
    walkNote.textContent = text;
    walkNote.hidden = !text;
  };
  picker = createPicker(pickHost, ctx, { onChange: () => { showWalkNote(); requester.request(); } });
  showWalkNote();
  retry.addEventListener("click", () => requester.request());
  copy.addEventListener("click", async () => {
    if (!model) return;
    const text = modelToText(model);
    try {
      await navigator.clipboard.writeText(text);
      fallback.hidden = true;
      say("The numbers were copied. You can paste them into an email or a document.");
    } catch (e) {
      area.value = text;
      fallback.hidden = false;
      area.focus();
      area.select();
    }
  });
  const onReloaded = () => requester.request();                  // the user moved a clock (Alignment tab): the numbers change
  ctx.bus.addEventListener("data:reloaded", onReloaded);

  requester.setVisible(!host.closest("[hidden]"));
  requester.request();

  return {
    resize() { /* the layout is fluid */ },
    onShow() { requester.setVisible(true); },
    onHide() { requester.setVisible(false); },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      requester.destroy();
      ctx.bus.removeEventListener("data:reloaded", onReloaded);
      picker.destroy();
      host.textContent = "";
    },
  };
}
