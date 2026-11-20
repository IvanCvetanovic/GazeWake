// Shared by the "Metrics" and the "Gaze" tab of the analysis drawer (docs/FEATURES_SPEC.md section 1):
//   * the segment picker: a keyboard-operable list of the stretches one can look at (the walk, the whole recording, the span that is selected
//     right now, every saved annotation), and which one is chosen. The choice is shared by both tabs.
//   * a requester that asks the server for the numbers of the chosen stretch without ever showing an answer that a newer question has replaced.
//   * the plain-language texts, the number formatting and the stylesheet link the two tabs have in common.
// Nothing here talks to the page except through ctx (session, bus, selection, api, fmt).
import { isStale } from "./api.js";
import { WALK_OUTSIDE_DETAIL, WALK_OUTSIDE_NOTE, countedWalk, rawWalk, walkOutside } from "./walk.js";

export const POINT_WINDOW_MS = 5000;
export const POINT_NOTE = "A mark without an end: the 5 seconds after it are used.";
export const NO_DATA = "no data";

// The short "how this is computed" sentence of each group. gazewake/metrics.py has the same sentences (HOW_COMPUTED); a test compares them.
export const HOW = {
  "eye": "Fixations, saccades and blinks are counted when they start inside the stretch; a rate divides the count by the length of the stretch in minutes (not given below 5 seconds). Pupil size and gaze position use only the moments when the glasses were worn, the eyes were found and no blink was going on (the export still lists a gaze position and a pupil size during a blink, but they mean nothing); the spread is the sample standard deviation (divided by n - 1).",
  "route": "Distance adds up the straight-line distances between GPS points one second apart (on a sphere of radius 6371 km); the part of a step inside the stretch counts in proportion to its time. Gaps of 5 seconds or more, and points without a position (a phone without a fix reports 0, 0), are not counted and lower the coverage. Mean speed is the distance divided by the time covered; top speed is the fastest single step. GPS noise can make the distance too long, as well as the top speed too high.",
  "signals": "A signal with one value per step (for example per minute) is averaged with each value weighted by how much of its step lies inside the stretch; coverage is the part of the stretch the values cover. A signal with many samples uses the samples inside the stretch. First and last are the values at the start and at the end. The pupil lines of the eye tracker are not listed here: the pupil size under eye movement is their mean for the moments the glasses were worn and no blink was going on.",
  "gaze": "Each cell counts the gaze samples that fell on that part of the camera picture while the glasses were worn, the eyes were found and no blink was going on; a sample outside the picture is left out. The dots are the fixations that start inside the stretch."
};

/** What "px" means in the tables (said once under the eye table; the sentence is page-only, it is not one of the server's HOW sentences). */
export const PX_NOTE = "px means pixels of the camera picture.";

const STYLE_URL = new URL("../css/metrics.css", import.meta.url).href;

/** Adds the stylesheet of the two tabs to the page once (like js/map.js does for its own). -> the <link> element (its `sheet` is null until loaded). */
export function appendStylesheet(doc = document) {
  const have = Array.from(doc.querySelectorAll('link[rel~="stylesheet"]')).find((l) => l.href === STYLE_URL);
  if (have) return have;
  const link = doc.createElement("link");
  link.rel = "stylesheet";
  link.href = STYLE_URL;
  doc.head.appendChild(link);
  return link;
}

export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// ---------------------------------------------------------------- numbers and times for people

/**
 * A number for people, never "NaN" or "-0". Without `decimals` the number is rounded by its size (the same rule as the comparison page): 100 or more
 * without decimals, 10 up to 100 with one, below 10 with two, trailing zeros dropped ("10169", "73.2", "1.31"); a value that is not zero but would
 * round to zero keeps two significant digits instead ("0.004"). With `decimals` (counts, percentages) at most that many decimals.
 */
export function formatNumber(x, decimals) {
  if (typeof x !== "number" || !Number.isFinite(x)) return NO_DATA;
  const auto = decimals === undefined;
  const places = auto ? (Math.abs(x) >= 100 ? 0 : Math.abs(x) >= 10 ? 1 : 2) : decimals;
  const scale = 10 ** places;
  const r = Math.round(x * scale) / scale;
  if (!Number.isFinite(r)) return x.toExponential(2);               // too large to round: still a number, not "Infinity"
  if (r === 0) return auto && x !== 0 ? String(Number(x.toPrecision(2))) : "0";
  return String(r);
}

/** A number with its unit ("12.5 m/s"); the unit is left out when there is no number. */
export function withUnit(x, unit) {
  const n = formatNumber(x);
  return n === NO_DATA || !unit ? n : `${n} ${unit}`;
}

/** A share between 0 and 1 as a percentage with one decimal: "98.5 %". */
export function formatPercent(fraction, decimals = 1) {
  if (typeof fraction !== "number" || !Number.isFinite(fraction)) return NO_DATA;
  return `${formatNumber(fraction * 100, decimals)} %`;
}

/** A length of time in seconds as "37 s", "2 min 5 s" or "1 h 3 min". */
export function formatSeconds(seconds) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) return NO_DATA;
  if (seconds < 60) return `${formatNumber(seconds, seconds < 10 ? 2 : 1)} s`;
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
  if (h) return `${h} h ${m} min`;
  return s ? `${m} min ${s} s` : `${m} min`;
}

/** "14:05:33 to 14:06:10 CEST" for a stretch (ms since the recording start). */
export function clockSpan(fmt, t0, t1) {
  try {
    return `${fmt.local(t0)} to ${fmt.local(t1)} ${fmt.zone(t0)}`.trim();
  } catch (e) {
    return "";
  }
}

/**
 * The words for the stretch the numbers belong to, the same in the Metrics and the Gaze tab: "From 14:05:33 to 14:06:10 CEST (37 s)", or
 * "Outside the recording" when nothing of it lies inside the recording (an empty window). `seconds` is the length when the server has given one.
 */
export function windowText(fmt, t0, t1, seconds) {
  if (!(Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0)) return "Outside the recording";
  const span = clockSpan(fmt, t0, t1);
  return `${span ? `From ${span}` : "Stretch"} (${formatSeconds(Number.isFinite(seconds) ? seconds : (t1 - t0) / 1000)})`;
}

// ---------------------------------------------------------------- the stretches one can look at

/** The query string that asks the server for a stretch ("" = the server's own default, the counted walk). */
function queryFor(t0, t1) {
  return `?t0=${encodeURIComponent(t0)}&t1=${encodeURIComponent(t1)}`;
}

/**
 * The choices, in the order they are listed: the walk, the whole recording, the selected span, then every annotation in time order.
 * -> [{id, kind, label, detail, t0_ms, t1_ms, point, query}]  (t0_ms / t1_ms: the stretch that is looked at; a point gets POINT_WINDOW_MS)
 * "The walk" is the COUNTED walk (js/walk.js: the walk cut to the recording): its times, its detail and the numbers behind it are that window, and
 * the question to the server stays empty (the server's own default is the same window). A walk that lies wholly outside the recording is still
 * listed, with a detail that says so (`outside: true`); asking for it sends the walk's own times, and the server answers that nothing of it lies
 * inside the recording, instead of the numbers of the whole recording under the walk's name.
 */
export function segmentList({ session, annotations = [], selection = null, fmt }) {
  const out = [];
  const span = (t0, t1) => `${fmt.local(t0)} - ${fmt.local(t1)}`;
  const raw = rawWalk(session);
  const counted = countedWalk(session);
  if (counted) {
    const cut = counted.t0_ms > raw.start_ms || counted.t1_ms < raw.end_ms;
    out.push({ id: "walk", kind: "walk", label: "The walk", detail: span(counted.t0_ms, counted.t1_ms), t0_ms: counted.t0_ms, t1_ms: counted.t1_ms, point: false, query: "",
      hint: cut ? "The walk reaches outside the recording; only the part inside the recording is counted." : "" });
  } else if (raw) {
    out.push({ id: "walk", kind: "walk", label: "The walk", detail: WALK_OUTSIDE_DETAIL, t0_ms: raw.start_ms, t1_ms: raw.end_ms, point: false, query: queryFor(raw.start_ms, raw.end_ms), outside: true, hint: "" });
  }
  out.push({ id: "recording", kind: "recording", label: "Whole recording", detail: span(0, session.duration_ms), t0_ms: 0, t1_ms: session.duration_ms, point: false, query: queryFor(0, session.duration_ms) });
  const sorted = [...annotations].filter((a) => a && typeof a.id === "string" && Number.isFinite(a.t0_ms)).sort((a, b) => a.t0_ms - b.t0_ms || (a.id < b.id ? -1 : 1));
  // a selection that is exactly one of the annotations is that annotation, not a second entry
  if (selection && Number.isFinite(selection.t0_ms) && Number.isFinite(selection.t1_ms) && !sorted.some((a) => sameSpan(a, selection))) {
    const point = !(selection.t1_ms > selection.t0_ms);
    const t0 = selection.t0_ms, t1 = point ? t0 + POINT_WINDOW_MS : selection.t1_ms;
    out.push({ id: "selection", kind: "selection", label: point ? "Selected moment" : "Selected span", detail: point ? `${fmt.local(t0)}, 5 seconds from here` : span(t0, t1), t0_ms: t0, t1_ms: t1, point, query: queryFor(t0, t1) });
  }
  for (const a of sorted) {
    const point = !(Number.isFinite(a.t1_ms) && a.t1_ms > a.t0_ms);
    const t1 = point ? a.t0_ms + POINT_WINDOW_MS : a.t1_ms;
    out.push({ id: `annotation:${a.id}`, kind: "annotation", label: a.label ? String(a.label) : "(no label)", detail: point ? `${fmt.local(a.t0_ms)}, 5 seconds from here` : span(a.t0_ms, t1), t0_ms: a.t0_ms, t1_ms: t1, point, query: queryFor(a.t0_ms, t1) });
  }
  return out;
}

const sameSpan = (a, sel) => Math.abs(a.t0_ms - sel.t0_ms) < 0.5
  && (Number.isFinite(a.t1_ms) && a.t1_ms > a.t0_ms ? Math.abs(a.t1_ms - sel.t1_ms) < 0.5 : sel.t1_ms - sel.t0_ms < 0.5);

// ---------------------------------------------------------------- the choice, shared by both tabs

const states = new WeakMap();

/** A clock-time formatter that remembers its answers: a list of thousands of annotations is worked out again at every change of the list. */
function memoFmt(fmt) {
  const seen = new Map();
  return {
    ...fmt,
    local(ms) {
      let text = seen.get(ms);
      if (text === undefined) {
        if (seen.size > 40000) seen.clear();
        text = fmt.local(ms);
        seen.set(ms, text);
      }
      return text;
    },
  };
}

function makeState(ctx) {
  const { bus, session } = ctx;
  const events = new EventTarget();
  const fmt = memoFmt(ctx.fmt);
  // byDefault: the choice is the automatic one (the walk, or the whole recording when the walk lies outside the recording) and follows it when the
  // walk moves; a choice the person made (or the selection made for them) stays. `before` is what to go back to when a selection is cleared.
  const st = { events, refs: 0, annotations: [], list: [], byId: new Map(), sig: "", chosen: null, auto: false, before: null, beforeDefault: true, byDefault: true, key: "", stop: () => {} };
  let heard = false, gone = false;

  const defaultId = () => (countedWalk(session) ? "walk" : "recording");
  const current = () => st.byId.get(st.chosen) || null;
  const keyOf = (s) => (s ? `${s.id}|${s.t0_ms}|${s.t1_ms}|${s.query}` : "");
  const sigOf = (list) => list.map((s) => `${s.id}\u0001${s.label}\u0001${s.detail}\u0001${s.hint || ""}`).join("\u0002");

  /** Applies the choice to the list that is there, and tells the pickers (`list`: changed or not) and the tabs (`change`: the stretch to ask for). */
  function commit(reason, recomputed) {
    if (st.byDefault && !st.auto) st.chosen = defaultId();
    if (!current()) {
      const back = st.before && st.byId.has(st.before) ? st.before : null;
      st.chosen = back || defaultId();
      st.byDefault = back ? st.beforeDefault : true;
      st.auto = false;
      reason = reason === "start" ? reason : "gone";
    }
    const sig = recomputed ? sigOf(st.list) : st.sig;
    const changed = sig !== st.sig;
    st.sig = sig;
    events.dispatchEvent(new CustomEvent("list", { detail: { changed } }));
    const seg = current();
    const key = keyOf(seg);
    if (key !== st.key) {
      st.key = key;
      events.dispatchEvent(new CustomEvent("change", { detail: { segment: seg, reason } }));
    }
  }

  /** The list of choices is worked out again (annotations, selection or walk changed). A change of the choice alone does not come here. */
  function recompute(reason) {
    st.list = segmentList({ session, annotations: st.annotations, selection: ctx.selection ? ctx.selection.get() : null, fmt });
    st.byId = new Map(st.list.map((s) => [s.id, s]));
    commit(reason, true);
  }

  function onSelection() {
    const sel = ctx.selection ? ctx.selection.get() : null;
    const wasAuto = st.auto;
    if (sel && (sel.t1_ms > sel.t0_ms || sel.source === "annotations")) {   // a marked span, an annotation, the hottest minute: look at it
      const match = st.annotations.find((a) => sameSpan(a, sel));
      if (!wasAuto) { st.before = st.chosen; st.beforeDefault = st.byDefault; }
      st.chosen = match ? `annotation:${match.id}` : "selection";
      st.auto = true;
      st.byDefault = false;
    } else if (!sel && wasAuto) {                                             // the selection was cleared: back to what was chosen before it
      st.chosen = st.before;
      st.byDefault = st.beforeDefault;
      st.auto = false;
    }
    recompute("selection");
  }

  function onAnnotations(ev) {
    heard = true;
    st.annotations = ev.detail && Array.isArray(ev.detail.items) ? ev.detail.items : [];
    recompute("annotations");
  }

  // The Alignment tab moves ctx.session.walk IN PLACE and then says 'data:reloaded': the walk entry (its times, its detail, whether it overlaps the
  // recording at all) is worked out again, and a tab that asks for the walk asks again when the window changed.
  const onReloaded = () => recompute("reloaded");

  bus.addEventListener("annotations:changed", onAnnotations);
  bus.addEventListener("data:reloaded", onReloaded);
  if (ctx.selection) ctx.selection.on(onSelection);
  st.stop = () => {
    gone = true;
    bus.removeEventListener("annotations:changed", onAnnotations);
    bus.removeEventListener("data:reloaded", onReloaded);
    if (ctx.selection) ctx.selection.off(onSelection);
  };
  st.choose = (id, reason = "user") => {
    if (!st.byId.has(id)) return;
    st.chosen = id;
    st.auto = false;
    st.byDefault = false;
    commit(reason, false);                                                    // only the choice changed: the list is not worked out again
  };
  /** The note that goes with the automatic choice when it fell back from the walk to the whole recording ("" otherwise). */
  st.note = () => (st.byDefault && !st.auto && st.chosen === "recording" && walkOutside(session) ? WALK_OUTSIDE_NOTE : "");
  // The tabs are loaded when they are first shown: the annotations were announced long before, so ask for them.
  st.chosen = defaultId();
  const sel0 = ctx.selection ? ctx.selection.get() : null;
  if (sel0) onSelection(); else recompute("start");
  Promise.resolve().then(() => ctx.api.getJson(`api/rec/${session.rid}/annotations`)).then((doc) => {
    if (gone || heard || !doc || !Array.isArray(doc.items)) return;           // an event that came meanwhile is newer than this answer
    st.annotations = doc.items;
    recompute("annotations");
  }).catch(() => { /* without the saved list the picker simply offers the walk, the recording and the selection */ });
  return st;
}

function attach(ctx) {
  let st = states.get(ctx);
  if (!st) {
    st = makeState(ctx);
    states.set(ctx, st);
  }
  st.refs += 1;
  return {
    st,
    release() {
      st.refs -= 1;
      if (st.refs <= 0) {
        st.stop();
        states.delete(ctx);
      }
    },
  };
}

/**
 * The picker: a list box in `host`. onChange(segment, reason) is called when the chosen stretch (or its times) changes; reason is one of
 * "start", "user", "selection", "annotations", "reloaded", "gone". -> {get(), note(), focus(), destroy()}
 * The list is drawn again only when its entries changed; a move of the choice alone changes two attributes (a list of thousands of annotations
 * must not be rebuilt at every key press).
 */
export function createPicker(host, ctx, { onChange = () => {}, title = "Stretch to look at" } = {}) {
  const { st, release } = attach(ctx);
  const uid = `sg-${Math.random().toString(36).slice(2, 8)}`;
  const root = el("div", "sg-picker");
  const heading = el("div", "sg-title", title);
  heading.id = `${uid}-title`;
  const list = el("ul", "sg-list");
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-labelledby", heading.id);
  list.tabIndex = 0;
  root.append(heading, list);
  host.appendChild(root);

  const optionId = (seg) => `${uid}-${seg.id.replace(/[^A-Za-z0-9_-]/g, "_")}`;
  const nodes = new Map();                                                     // choice id -> its <li>
  let marked = null;                                                           // the choice id that carries aria-selected="true"

  function markChosen() {
    const was = marked !== null && marked !== st.chosen ? nodes.get(marked) : null;
    if (was) was.setAttribute("aria-selected", "false");
    const li = nodes.get(st.chosen);
    marked = st.chosen;
    if (li) {
      li.setAttribute("aria-selected", "true");
      list.setAttribute("aria-activedescendant", li.id);
      if (li.scrollIntoView && document.activeElement === list) li.scrollIntoView({ block: "nearest" });      // only while the person is using the list
    } else {
      list.removeAttribute("aria-activedescendant");
    }
  }

  function render() {
    list.textContent = "";
    nodes.clear();
    const frag = document.createDocumentFragment();
    for (const seg of st.list) {
      const li = el("li", "sg-option");
      li.id = optionId(seg);
      li.setAttribute("role", "option");
      li.dataset.id = seg.id;
      li.dataset.kind = seg.kind;
      if (seg.outside) li.dataset.outside = "true";
      if (seg.hint) li.title = seg.hint;
      li.setAttribute("aria-selected", "false");
      li.append(el("span", "sg-label", seg.label), el("span", "sg-detail", seg.detail));
      nodes.set(seg.id, li);
      frag.appendChild(li);
    }
    list.appendChild(frag);
    marked = null;
    markChosen();
  }

  const move = (delta) => {
    const at = st.list.findIndex((s) => s.id === st.chosen);
    const to = Math.min(st.list.length - 1, Math.max(0, at + delta));
    if (st.list[to]) st.choose(st.list[to].id, "user");
  };
  const onKey = (ev) => {
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
    let handled = true;
    if (ev.key === "ArrowDown") move(1);
    else if (ev.key === "ArrowUp") move(-1);
    else if (ev.key === "PageDown") move(5);
    else if (ev.key === "PageUp") move(-5);
    else if (ev.key === "Home") move(-st.list.length);
    else if (ev.key === "End") move(st.list.length);
    else if (ev.key === " " || ev.key === "Enter") { /* the list follows the focus: the chosen stretch is already the one shown */ } else handled = false;
    if (handled) ev.preventDefault();                                           // the page's own keys (speed, start, end, play) must not act as well
  };
  const onClick = (ev) => {
    const li = ev.target.closest && ev.target.closest(".sg-option");
    if (li && li.dataset.id) {
      st.choose(li.dataset.id, "user");
      list.focus({ preventScroll: true });
    }
  };
  const onList = (ev) => { if (ev.detail && ev.detail.changed === false) markChosen(); else render(); };
  const onSegment = (ev) => onChange(ev.detail.segment, ev.detail.reason);
  list.addEventListener("keydown", onKey);
  list.addEventListener("click", onClick);
  st.events.addEventListener("list", onList);
  st.events.addEventListener("change", onSegment);
  render();

  return {
    get: () => st.byId.get(st.chosen) || null,
    note: () => st.note(),
    focus: () => list.focus({ preventScroll: true }),
    destroy() {
      list.removeEventListener("keydown", onKey);
      list.removeEventListener("click", onClick);
      st.events.removeEventListener("list", onList);
      st.events.removeEventListener("change", onSegment);
      release();
      root.remove();
    },
  };
}

// ---------------------------------------------------------------- asking the server

/**
 * Asks for the numbers of the chosen stretch and shows only the answer to the newest question.
 *   get()       -> Promise of the answer (reads the chosen stretch when it is called)
 *   onStart()   something is being computed; onData(answer); onError(error)
 *   request()   (re)ask after a short pause (many quick changes make one question); setVisible(false) stops all work, setVisible(true) asks again
 *               when something changed meanwhile; destroy() drops everything that is still on its way.
 */
export function createRequester({ get, onStart, onData, onError, delay = 100 }) {
  let seq = 0, timer = 0, visible = true, dirty = false, destroyed = false;
  async function go() {
    timer = 0;
    dirty = false;
    const mine = ++seq;
    let answer;
    try {
      answer = await get();
    } catch (e) {
      if (mine === seq && !destroyed) onError(e);
      return;
    }
    if (mine !== seq || destroyed) return;
    try {
      onData(answer);
    } catch (e) {                                                  // a fault in showing the answer: the person gets a plain sentence, the console gets the detail
      console.error("GazeWake: the numbers could not be shown", e);
      onError(e);
    }
  }
  return {
    request() {
      if (destroyed) return;
      dirty = true;
      if (!visible) return;
      clearTimeout(timer);
      seq += 1;                                                 // whatever is still on its way is out of date now
      onStart();
      timer = setTimeout(go, delay);
    },
    setVisible(on) {
      visible = !!on;
      if (!visible) {
        clearTimeout(timer);
        timer = 0;
        seq += 1;                                               // an answer that arrives while hidden is dropped; the question is asked again on show
        dirty = true;
      } else if (dirty && !destroyed) {
        this.request();
      }
    },
    get pending() { return dirty; },
    destroy() {
      destroyed = true;
      clearTimeout(timer);
      seq += 1;
    },
  };
}

/** The sentence that says what went wrong, without a stack trace or a name of anything internal. */
export function plainError(e) {
  const text = e && typeof e.message === "string" && e.name === "ApiError" ? e.message.trim() : "";
  return text || "The numbers could not be computed. Try again; if it happens again, restart GazeWake.";
}

/** True when the answer means "this page is out of date" (GazeWake was closed or restarted): trying again cannot help, only a new start can. */
export const isStaleError = (e) => isStale(e);
