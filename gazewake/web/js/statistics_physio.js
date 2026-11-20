// The section "Skin conductance and beat intervals" of the Statistics tab (docs/FEATURES_SPEC.md, Statistics, part C). A file that grows out of statistics.js, which mounts it.
//
// BUILT ON MADE-UP FILES. No real skin conductance file or file of beat intervals has been seen; the pilot wristband folders hold only per-minute values.
//
// DORMANT. The section shows nothing and asks for nothing until the walk has a signals file with a column that could be skin conductance or beat intervals:
//   1. the session lists the feature "physio" (the server has the module), and
//   2. the session holds an imported signal that is a line (a column of a file in the folder named signals next to the recording's zip) whose unit is microsiemens, or whose title
//      says skin conductance, or whose unit is seconds or milliseconds and whose title looks like beat intervals (statistics.js wantsPhysio: that rule is applied before this file
//      is even requested),
//   only then the page asks api/rec/<rid>/physio/candidates, once (and again when the clocks were moved in the Alignment tab). The section is shown when that list holds a
//   signal of either kind; with nothing in it the section stays out of the page. A failed question leaves it out as well (no message: the feature was not asked for).
//
//   mountPhysio(root, ctx, { rid, getSegment, anchor }) -> { section, state(), refresh(), stale(), destroy() }
//
// THE SERVER (gazewake/api_physio.py; its module text is the truth, the functions below that read an answer are the ONE place to change when it changes):
//   GET api/rec/<rid>/physio/candidates   { recording_s, eda: [{track, label, unit, unit_known, needs_unit_confirmation, rate_hz, detection, inside, samples_in_recording, text}],
//                                           ibi: [{track, label, unit, inside, rows_in_recording, text}], refused: [{track, label, text}], alignment: [{source, shift_s, sentence}],
//                                           notes: [text], limits }
//   GET api/rec/<rid>/physio/eda?track=&t0=&t1=&thr=&maxrise=&assume=uS    { track, window, alignment, parameters, samples, level, rate, quality, detection, responses, notes }
//   GET api/rec/<rid>/physio/ibi?track=&t0=&t1=                            { track, window, alignment, rows, beats, dropped, artefact_share, covered_s, pairs, gates, measures, notes }
// A refusal is 400 { error, code } (412 for a unit that was not confirmed) and its sentence is shown word for word. EVERY sentence about what the numbers mean comes from the
// server (the notes); the page holds only titles, labels of fields and rows, and numbers. The page does no statistics of its own.
import { NO_DATA, createRequester, el, formatNumber, formatPercent, formatSeconds, plainError, windowText } from "./segments.js";
import { wantsPhysio } from "./statistics.js";

export const FEATURE = "physio";
export const IMPORTED_PREFIX = "imported: ";                   // the source of a column of a signals file (session.py IMPORTED)
export const DEFAULT_THRESHOLD = 0.05;                         // microsiemens: those of physio.THRESHOLD_US and physio.MAX_RISE_S (tests/test_physio.py compares them)
export const DEFAULT_MAX_RISE = 5;                             // seconds
export const MAX_EVENTS_SHOWN = 15;

export const TEXT = {
  title: "Skin conductance and beat intervals",
  lead: "Numbers from the signals files that belong to this walk. Choose a signal, choose the stretch above, then press Work out.",
  signal: "Signal",
  groupEda: "Skin conductance",
  groupIbi: "Beat intervals",
  confirm: "This signal is in microsiemens (uS)",
  threshold: "Threshold (uS)",
  maxRise: "Longest rise (seconds)",
  work: "Work out",
  working: "Working out ...",
  none: "Choose a signal first.",
  left: "Signals that cannot be used",
  stale: "The stretch or the settings changed after these numbers were worked out. Press Work out to see them again.",
  level: "Level of the signal in the stretch",
  levelRow: { n: "Values", missing: "Missing", mean: "Mean", sd: "SD", median: "Median", min: "Lowest", max: "Highest" },
  responses: "Responses",
  settings: "Settings used",
  events: "Single responses",
  eventsHead: ["When", "Amplitude (uS)", "Rise (s)", "Half-recovery (s)"],
  more: (shown, total) => `The first ${shown} of ${total} are listed.`,
  beats: "Beat intervals in the stretch",
  notes: "Notes",
};

const finite = (x) => typeof x === "number" && Number.isFinite(x);
const isText = (x) => typeof x === "string" && x.trim() !== "";
const asList = (x) => (Array.isArray(x) ? x : []);
const texts = (x) => asList(x).map((s) => (typeof s === "string" ? s.trim() : "")).filter(Boolean);
const num = (x, d) => (finite(x) ? formatNumber(x, d) : NO_DATA);

/** True when the page may ask the server about this session at all (the one rule of statistics.js, which decides before this file is even requested). */
export const physioGate = wantsPhysio;

/** The signals of an answer of .../candidates as the page lists them: { usable: [{kind, id, label, unit, text, inside, needsConfirmation, detection}], refused: [{id, label, text}] }. */
export function candidateList(answer) {
  const d = answer && typeof answer === "object" ? answer : {};
  const usable = [];
  for (const e of asList(d.eda)) {
    if (e && isText(e.track)) usable.push({ kind: "eda", id: e.track, label: isText(e.label) ? e.label : e.track, unit: String(e.unit ?? ""), text: isText(e.text) ? e.text.trim() : "",
      inside: e.inside !== false, needsConfirmation: e.needs_unit_confirmation === true, detection: e.detection === true, rate: finite(e.rate_hz) && e.rate_hz > 0 ? e.rate_hz : null });
  }
  for (const e of asList(d.ibi)) {
    if (e && isText(e.track)) usable.push({ kind: "ibi", id: e.track, label: isText(e.label) ? e.label : e.track, unit: String(e.unit ?? ""), text: isText(e.text) ? e.text.trim() : "",
      inside: e.inside !== false, needsConfirmation: false, detection: false, rate: null });
  }
  const refused = asList(d.refused).filter((e) => e && isText(e.track)).map((e) => ({ id: e.track, label: isText(e.label) ? e.label : e.track, text: isText(e.text) ? e.text.trim() : "" }));
  return { usable, refused, notes: texts(d.notes) };
}

/** "4 values per second", "1 value per second", "1 value every 2 seconds" for a rate in Hz. */
export function rateText(hz) {
  if (!finite(hz) || hz <= 0) return "";
  if (hz >= 1) { const n = Math.round(hz * 100) / 100; return `${n} ${n === 1 ? "value" : "values"} per second`; }
  const every = Math.round((1 / hz) * 100) / 100;
  return `1 value every ${every} seconds`;
}

/** The text of every option of the list of signals: the title, and, only where two signals have the same title, what tells them apart (their rate, then their place in the list). */
export function optionTexts(usable) {
  const base = usable.map((c) => (c.inside ? c.label : `${c.label} (outside this recording)`));
  const count = new Map();
  for (const t of base) count.set(t, (count.get(t) || 0) + 1);
  const withRate = base.map((t, i) => (count.get(t) > 1 && usable[i].rate ? `${t} (${rateText(usable[i].rate)})` : t));
  const again = new Map();
  for (const t of withRate) again.set(t, (again.get(t) || 0) + 1);
  const seen = new Map();
  return withRate.map((t) => {
    if (again.get(t) === 1) return t;
    const n = (seen.get(t) || 0) + 1;
    seen.set(t, n);
    return `${t} (${n} of ${again.get(t)})`;
  });
}

/** The path of a question: kind "eda" or "ibi", the stretch as the picker of the tab gives it ("" = the server's own default, or "?t0=..&t1=.."). */
export function physioPath(rid, kind, track, segmentQuery = "", { threshold = null, maxRise = null, assume = false } = {}) {
  const parts = [`track=${encodeURIComponent(track)}`];
  const stretch = String(segmentQuery || "").replace(/^\?/, "");
  if (stretch) parts.push(stretch);
  if (kind === "eda") {
    if (finite(threshold)) parts.push(`thr=${encodeURIComponent(String(threshold))}`);
    if (finite(maxRise)) parts.push(`maxrise=${encodeURIComponent(String(maxRise))}`);
    if (assume) parts.push("assume=uS");
  }
  return `api/rec/${rid}/physio/${kind}?${parts.join("&")}`;
}

/** [{label, text}] for a table of rows: a number or NO_DATA, with its unit. */
function row(label, value, unit = "") {
  const text = value === null || value === undefined || value === NO_DATA ? NO_DATA : String(value);
  return { label, text: unit && text !== NO_DATA ? `${text} ${unit}` : text };
}

/** The page's model of an answer of .../eda: tables of rows, the single responses, and the notes (the server's sentences). */
export function buildEdaModel(answer, fmt) {
  const d = answer && typeof answer === "object" ? answer : {};
  const lv = d.level && typeof d.level === "object" ? d.level : {};
  const q = d.quality && typeof d.quality === "object" ? d.quality : {};
  const par = d.parameters && typeof d.parameters === "object" ? d.parameters : {};
  const r = d.responses && typeof d.responses === "object" ? d.responses : null;
  const w = d.window && typeof d.window === "object" ? d.window : {};
  const level = [row(TEXT.levelRow.n, num(lv.n, 0)), row(TEXT.levelRow.missing, num(lv.missing, 0)), row(TEXT.levelRow.mean, num(lv.mean), "uS"), row(TEXT.levelRow.sd, num(lv.sd), "uS"),
    row(TEXT.levelRow.median, num(lv.median), "uS"), row(TEXT.levelRow.min, num(lv.min), "uS"), row(TEXT.levelRow.max, num(lv.max), "uS")];
  let responses = [];
  let events = [];
  let more = "";
  if (r) {
    const amp = r.amplitude && typeof r.amplitude === "object" ? r.amplitude : {};
    const rise = r.rise_s && typeof r.rise_s === "object" ? r.rise_s : {};
    const half = r.half_recovery_s && typeof r.half_recovery_s === "object" ? r.half_recovery_s : {};
    responses = [row("Responses found (at least)", num(r.count, 0)), row("Per minute of valid data (at least)", num(r.per_minute)), row("Amplitude, median", num(amp.median), "uS"),
      row("Amplitude, largest", num(amp.max), "uS"), row("Rise time, median", num(rise.median), "s"),
      row("Half-recovery, median", finite(half.n) && half.n > 0 ? `${num(half.median)} s (${num(half.n, 0)} of ${num(r.count, 0)} responses)` : NO_DATA)];
    events = asList(r.events).slice(0, MAX_EVENTS_SHOWN).map((e) => ({ when: finite(e.onset_s) && fmt ? fmt.local(e.onset_s * 1000) : NO_DATA, amplitude: num(e.amplitude), rise: num(e.rise_s),
      half: num(e.half_recovery_s) }));
    if (finite(r.events_total) && r.events_total > events.length) more = TEXT.more(events.length, r.events_total);
  }
  const settings = [row("Threshold", num(par.threshold), "uS"), row("Noise (of one value)", num(q.noise_sd), "uS"), row("Smallest rise counted", num(q.floor), "uS"),
    row("Valid data", finite(q.valid_s) ? formatSeconds(q.valid_s) : NO_DATA)];
  return {
    span: windowText(fmt, w.t0_ms, w.t1_ms, w.duration_s), level, responses, events, more, settings, ran: !!(d.detection && d.detection.ran === true),
    notes: texts(d.notes), unitConfirmed: !!(d.track && d.track.unit_confirmed_by_person === true), signal: d.track && isText(d.track.label) ? d.track.label.trim() : "",
  };
}

/** The page's model of an answer of .../ibi. */
export function buildIbiModel(answer, fmt) {
  const d = answer && typeof answer === "object" ? answer : {};
  const m = d.measures && typeof d.measures === "object" ? d.measures : {};
  const w = d.window && typeof d.window === "object" ? d.window : {};
  const rows = [row("Intervals used", num(d.beats, 0)), row("Intervals left out", num(d.dropped, 0)), row("Share left out", finite(d.artefact_share) ? formatPercent(d.artefact_share, 1) : NO_DATA),
    row("Time covered", finite(d.covered_s) ? formatSeconds(d.covered_s) : NO_DATA), row("Mean interval", num(m.mean_nn_ms), "ms"), row("Mean heart rate", num(m.mean_heart_rate_per_min), "per min"),
    row("SDNN", num(m.sdnn_ms), "ms"), row("RMSSD", num(m.rmssd_ms), "ms"), row("pNN50", finite(m.pnn50_percent) ? `${formatNumber(m.pnn50_percent, 1)} %` : NO_DATA)];
  return { span: windowText(fmt, w.t0_ms, w.t1_ms, w.duration_s), rows, given: d.measures !== null && d.measures !== undefined, notes: texts(d.notes),
    signal: d.track && isText(d.track.label) ? d.track.label.trim() : "" };
}

// ---------------------------------------------------------------- the page

function table(rows, label) {
  const t = el("table", "mt-table st-physio-table");
  t.setAttribute("aria-label", label);
  const body = el("tbody");
  for (const r of rows) {
    const tr = el("tr");
    const th = el("th", "", r.label);
    th.scope = "row";
    tr.append(th, el("td", `mt-num ${r.text === NO_DATA ? "mt-nodata" : "mt-value"}`, r.text));
    body.appendChild(tr);
  }
  t.appendChild(body);
  return t;
}

function eventsTable(events, label) {
  const t = el("table", "mt-table st-physio-table");   // (four columns that do not wrap: the caller puts it in a box that scrolls sideways, as the Areas tab does)
  t.setAttribute("aria-label", label);
  const head = el("thead");
  const hr = el("tr");
  for (const name of TEXT.eventsHead) {
    const th = el("th", name === TEXT.eventsHead[0] ? "" : "mt-num", name);
    th.scope = "col";
    hr.appendChild(th);
  }
  head.appendChild(hr);
  const body = el("tbody");
  for (const e of events) {
    const tr = el("tr");
    tr.append(el("td", "", e.when), el("td", "mt-num", e.amplitude), el("td", "mt-num", e.rise), el("td", "mt-num", e.half));
    body.appendChild(tr);
  }
  t.append(head, body);
  return t;
}

export function mountPhysio(root, ctx, { rid, getSegment = () => null, anchor = null } = {}) {
  const idle = { section: null, state: () => ({ asked: false, shown: false }), refresh() {}, stale() {}, destroy() {} };
  if (!physioGate(ctx.session)) return idle;                       // dormant: no element, no request

  const doc = root.ownerDocument;
  const uid = `ph-${Math.random().toString(36).slice(2, 8)}`;
  const section = el("section", "st-section st-physio");
  section.hidden = true;
  section.setAttribute("aria-labelledby", `${uid}-title`);
  const title = el("h3", "st-title", TEXT.title);
  title.id = `${uid}-title`;
  const lead = el("p", "st-lead", TEXT.lead);
  const form = el("div", "st-physio-form");
  const pickLabel = el("label", "st-legend", TEXT.signal);
  pickLabel.htmlFor = `${uid}-signal`;
  const select = el("select", "st-physio-signal");
  select.id = `${uid}-signal`;
  const confirmRow = el("label", "st-choice");
  const confirmBox = el("input");
  confirmBox.type = "checkbox";
  confirmBox.className = "st-physio-confirm";
  confirmRow.append(confirmBox, el("span", "st-choice-text", TEXT.confirm));
  const settingsRow = el("div", "st-physio-settings");
  const field = (labelText, value, step, min, max) => {
    const label = el("label", "st-choice");
    const input = el("input");
    input.type = "number";
    input.step = String(step);
    input.min = String(min);
    input.max = String(max);
    input.value = String(value);
    label.append(el("span", "st-choice-text", labelText), input);
    return { label, input };
  };
  const thrField = field(TEXT.threshold, DEFAULT_THRESHOLD, 0.01, 0.01, 1);
  const riseField = field(TEXT.maxRise, DEFAULT_MAX_RISE, 1, 1, 15);
  thrField.input.className = "st-physio-threshold";
  riseField.input.className = "st-physio-rise";
  settingsRow.append(thrField.label, riseField.label);
  const work = el("button", "mt-button st-physio-work", TEXT.work);
  work.type = "button";
  form.append(pickLabel, select, confirmRow, settingsRow, work);
  const status = el("div", "mt-status");
  status.setAttribute("role", "status");
  const errorBox = el("div", "mt-error");
  errorBox.setAttribute("role", "alert");
  errorBox.hidden = true;
  const staleLine = el("p", "mt-walknote", TEXT.stale);
  staleLine.hidden = true;
  const result = el("div", "mt-result st-physio-result");
  result.setAttribute("aria-live", "polite");
  const leftBox = el("div", "st-physio-left");
  const notesBox = el("div", "st-physio-notes");
  section.append(title, lead, form, status, errorBox, staleLine, result, leftBox, notesBox);

  let list = { usable: [], refused: [], notes: [] };
  let asked = false, shown = false, destroyed = false, haveResult = false, running = false;
  let gen = 0;
  const confirmed = new Set();                                     // the signals whose unit the person confirmed: a tick belongs to ONE signal, never to the next one chosen

  const chosen = () => list.usable.find((c) => c.id === select.value) || null;

  function showControls() {
    const c = chosen();
    confirmRow.hidden = !(c && c.needsConfirmation);
    confirmBox.checked = !!(c && confirmed.has(c.id));
    settingsRow.hidden = !(c && c.kind === "eda");
    // aria-disabled, not disabled: a button that is switched off while it holds the focus drops the focus to the page (a keyboard user would lose their place)
    if (!c || !c.inside || running) work.setAttribute("aria-disabled", "true");
    else work.removeAttribute("aria-disabled");
    if (c && !c.inside) work.title = c.text;
    else work.removeAttribute("title");
  }

  /** The path of the question the controls ask now (the same text for the same question). */
  function currentPath() {
    const c = chosen();
    if (!c) return "";
    const segment = getSegment();
    return physioPath(rid, c.kind, c.id, segment ? segment.query : "", c.kind === "eda"
      ? { threshold: Number(thrField.input.value), maxRise: Number(riseField.input.value), assume: c.needsConfirmation && confirmed.has(c.id) }
      : {});
  }

  function renderList(next) {
    list = next;
    const keep = select.value;
    const texts_ = optionTexts(list.usable);
    const labels = new Map(list.usable.map((c, i) => [c.id, texts_[i]]));
    select.textContent = "";
    for (const [kind, name] of [["eda", TEXT.groupEda], ["ibi", TEXT.groupIbi]]) {
      const own = list.usable.filter((c) => c.kind === kind);
      if (!own.length) continue;
      const group = doc.createElement("optgroup");
      group.label = name;
      for (const c of own) {
        const o = doc.createElement("option");
        o.value = c.id;
        o.textContent = labels.get(c.id);
        o.title = c.text;
        group.appendChild(o);
      }
      select.appendChild(group);
    }
    if (list.usable.some((c) => c.id === keep)) select.value = keep;
    else if (list.usable.length) select.value = (list.usable.find((c) => c.inside) || list.usable[0]).id;
    leftBox.textContent = "";
    if (list.refused.length) {
      leftBox.appendChild(el("h4", "st-subtitle", TEXT.left));
      const ul = el("ul", "mt-notes");
      for (const r of list.refused) ul.appendChild(el("li", "", `${r.label}: ${r.text}`));
      leftBox.appendChild(ul);
    }
    notesBox.textContent = "";
    if (list.notes.length) {
      const ul = el("ul", "mt-notes");
      for (const n of list.notes) ul.appendChild(el("li", "", n));
      notesBox.appendChild(ul);
    }
    showControls();
  }

  function reveal() {
    if (shown) return;
    shown = true;
    section.hidden = false;
    if (anchor && anchor.isConnected) anchor.after(section);
    else root.appendChild(section);
  }

  async function loadCandidates() {
    const mine = ++gen;
    asked = true;
    let answer;
    try {
      answer = await ctx.api.getJson(`api/rec/${rid}/physio/candidates`);
    } catch (e) {
      if (mine === gen && !destroyed && shown) { section.hidden = true; shown = false; }          // no message: the section was never asked for
      return;
    }
    if (mine !== gen || destroyed) return;
    const next = candidateList(answer);
    if (!next.usable.length) {
      list = next;
      if (shown) { section.hidden = true; shown = false; }
      return;
    }
    renderList(next);
    if (!shown) reveal();
    else section.hidden = false;
    if (haveResult) run();
  }

  function clearResult() {
    result.textContent = "";
    haveResult = false;
    staleLine.hidden = true;
  }

  function renderEda(model) {
    result.textContent = "";
    if (model.signal) result.appendChild(el("p", "st-physio-which", `Signal: ${model.signal}`));
    result.appendChild(el("p", "mt-window", model.span));
    result.appendChild(el("h4", "st-subtitle", TEXT.level));
    result.appendChild(table(model.level, TEXT.level));
    if (model.responses.length) {
      result.appendChild(el("h4", "st-subtitle", TEXT.responses));
      result.appendChild(table(model.responses, TEXT.responses));
      result.appendChild(el("h4", "st-subtitle", TEXT.settings));
      result.appendChild(table(model.settings, TEXT.settings));
      if (model.events.length) {
        result.appendChild(el("h4", "st-subtitle", TEXT.events));
        const scroll = el("div", "mt-scroll");
        scroll.appendChild(eventsTable(model.events, TEXT.events));
        result.appendChild(scroll);
        if (model.more) result.appendChild(el("p", "mt-how", model.more));
      }
    }
    const ul = el("ul", "mt-notes");
    for (const n of model.notes) ul.appendChild(el("li", "", n));
    result.appendChild(el("h4", "st-subtitle", TEXT.notes));
    result.appendChild(ul);
  }

  function renderIbi(model) {
    result.textContent = "";
    if (model.signal) result.appendChild(el("p", "st-physio-which", `Signal: ${model.signal}`));
    result.appendChild(el("p", "mt-window", model.span));
    result.appendChild(el("h4", "st-subtitle", TEXT.beats));
    result.appendChild(table(model.rows, TEXT.beats));
    const ul = el("ul", "mt-notes");
    for (const n of model.notes) ul.appendChild(el("li", "", n));
    result.appendChild(el("h4", "st-subtitle", TEXT.notes));
    result.appendChild(ul);
  }

  const requester = createRequester({
    get: () => {
      const c = chosen();
      if (!c) return Promise.reject(new Error(TEXT.none));
      const path = currentPath();
      // The answer is handed on with the signal and the question it belongs to: whatever the person has chosen or changed while it was on its way decides what is done with it.
      return ctx.api.getJson(path).then((answer) => ({ answer, kind: c.kind, id: c.id, path }), (e) => { if (e && typeof e === "object") e.forSignal = c.id; throw e; });
    },
    onStart: () => { running = true; status.textContent = TEXT.working; errorBox.hidden = true; work.setAttribute("aria-disabled", "true"); },
    onData: ({ answer, kind, id, path }) => {
      running = false;
      status.textContent = "";
      const now = chosen();
      if (!now || now.id !== id) { showControls(); return; }        // another signal was chosen while this one was worked out: these are not its numbers, so they are not shown
      errorBox.hidden = true;
      haveResult = true;
      if (kind === "eda") renderEda(buildEdaModel(answer, ctx.fmt));
      else renderIbi(buildIbiModel(answer, ctx.fmt));
      staleLine.hidden = path === currentPath();                    // the stretch or a setting changed on the way: the numbers are shown (they name their stretch) with the line that says so
      showControls();
    },
    onError: (e) => {
      running = false;
      status.textContent = "";
      const now = chosen();
      if (e && e.forSignal && (!now || now.id !== e.forSignal)) { showControls(); return; }      // (the same: an error about a signal that is no longer the chosen one)
      errorBox.textContent = plainError(e);
      errorBox.hidden = false;
      clearResult();
      showControls();
    },
  });

  function run() {
    if (destroyed) return;
    requester.request();
  }

  select.addEventListener("change", () => {
    clearResult();
    errorBox.hidden = true;
    running = false;                                                // a question about the signal before is no longer waited for (its answer is dropped when it comes)
    status.textContent = "";
    showControls();
  });
  confirmBox.addEventListener("change", () => {
    const c = chosen();
    if (c) { if (confirmBox.checked) confirmed.add(c.id); else confirmed.delete(c.id); }
    if (haveResult) staleLine.hidden = false;
  });
  work.addEventListener("click", () => { if (work.getAttribute("aria-disabled") === "true") return; run(); });
  for (const input of [thrField.input, riseField.input]) input.addEventListener("change", () => { if (haveResult) staleLine.hidden = false; });
  const onReloaded = () => { if (asked && !destroyed) loadCandidates(); };
  ctx.bus.addEventListener("data:reloaded", onReloaded);
  loadCandidates();

  return {
    section,
    state: () => ({ asked, shown, usable: list.usable.map((c) => c.id), refused: list.refused.map((c) => c.id), chosen: select.value || null, haveResult, running }),
    refresh: () => { if (!destroyed) loadCandidates(); },
    stale() { if (haveResult) staleLine.hidden = false; },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      gen += 1;
      requester.destroy();
      ctx.bus.removeEventListener("data:reloaded", onReloaded);
      section.remove();
    },
  };
}
