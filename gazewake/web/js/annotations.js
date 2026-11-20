// Hand annotations: the model (a store with undo/redo and a serialised, debounced save with revision check) and the annotation lane (items as
// DOM blocks on the shared time window, drag to create / move / resize, an editing popup, label presets, CSV export buttons).
// Contract: docs/INTERFACES.md sections 1-3. Item: {id, lane, label, t0_ms, t1_ms|null, note, created}; limits mirror the server (annotations.py):
// id <= 40, lane <= 60, label <= 200, note <= 2000 characters, t1_ms >= t0_ms.

import { isStale, KEEPALIVE_MAX_BYTES } from "./api.js";
import { shortcutKey } from "./keys.js";

export const LIMITS = Object.freeze({ id: 40, lane: 60, label: 200, note: 2000 });
export const DEFAULT_LANE = "Annotation";

// Notes made by a program part instead of by hand (the Stimulus tab, js/stimulus.js) arrive on the bus as 'annotations:import' and are told apart by the start of their id:
//   bus.dispatchEvent(new CustomEvent("annotations:import", { detail: { group, items, done } }))
//     group  "stim-<8 hex digits>-" (the prefix of one run's notes) with items = the notes to hold under it, or "stim-" (every group) with items = [] to remove them all;
//     items  [{id, lane, label, t0_ms, t1_ms, note}], every id starting with `group`; all of the group's old notes go and these come, as ONE undo step;
//     done   done(result) is called, in the same moment and always: {ok: true, added, removed, unchanged, total, generated, in_group} or {ok: false, code, error}
//            (error is one plain sentence; code is one of not_loaded, bad_request, bad_group, bad_item, outside_recording, too_many_notes, timeline_full).
//   detail.report = true (no items) changes nothing and answers {ok: true, total, generated, groups: {<prefix>: count}}.
// Nothing is changed when the answer is not ok. An event that nobody answers means that this part is not mounted: the sender says so in plain words.
export const GENERATED_PREFIX = "stim-";
export const GENERATED_GROUP = /^stim-[0-9a-f]{8}-$/;
export const IMPORT_LIMITS = Object.freeze({ perImport: 300, total: 1000 });
export const isGenerated = (id) => typeof id === "string" && id.startsWith(GENERATED_PREFIX);
/** The sentences of the two caps (the words of gazewake/stimulus.py cap_problem, so that the server and the page refuse in the same words). */
export const capSentence = {
  tooMany: (n) => `This run would add ${Number(n).toLocaleString("en-US")} notes at once; GazeWake adds at most ${IMPORT_LIMITS.perImport.toLocaleString("en-US")} at a time. Nothing was added.`,
  full: (n) => `The timeline would then hold ${Number(n).toLocaleString("en-US")} notes; GazeWake keeps at most ${IMPORT_LIMITS.total.toLocaleString("en-US")} on a recording when stimuli are added. Delete some notes first. Nothing was added.`,
};
const GENERATED_STYLE = new URL("../css/stimulus.css", import.meta.url).href;
/** The look of the generated notes is in the Stimulus tab's style sheet; it is linked when a generated note is drawn, so that nothing is asked for before. */
function ensureGeneratedStyle() {
  if (Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === GENERATED_STYLE)) return;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = GENERATED_STYLE;
  document.head.appendChild(link);
}
export const PRESET_KEY = "gazewake.labelpresets";
export const DEFAULT_PRESETS = Object.freeze(["Sun", "Shade", "Crossing", "Waiting", "Indoors", "Talking", "Phone", "Rest", "Other"]);
const DEFAULT_SPAN_MS = 3000;          // length of an interval made with Shift + A
const DEDUPE_MS = 80;                  // the same add request twice within this time (two key handlers) counts once

const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
const clone = (x) => structuredClone(x);
function mk(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

/** null when the annotation is fine, else a plain-language reason (the same rules as the server). */
export function validateItem(a) {
  if (!a || typeof a !== "object") return "This is not an annotation.";
  if (typeof a.id !== "string" || !a.id || a.id.length > LIMITS.id) return "The annotation has no valid id.";
  if (typeof a.lane !== "string" || a.lane.length > LIMITS.lane) return `The lane name is longer than ${LIMITS.lane} characters.`;
  if (typeof a.label !== "string" || a.label.length > LIMITS.label) return `The label is longer than ${LIMITS.label} characters.`;
  if (typeof a.note !== "string" || a.note.length > LIMITS.note) return `The note is longer than ${LIMITS.note} characters.`;
  if (!Number.isFinite(a.t0_ms)) return "The start time is not a number.";
  if (a.t1_ms !== null && !Number.isFinite(a.t1_ms)) return "The end time is not a number.";
  if (a.t1_ms !== null && a.t1_ms < a.t0_ms) return "The end is before the start.";
  return null;
}

/** Label presets for the keys 1..9, kept in localStorage as a list of labels only. */
export function loadPresets() {
  try {
    const a = JSON.parse(localStorage.getItem(PRESET_KEY));
    if (Array.isArray(a)) return Array.from({ length: 9 }, (_, i) => (typeof a[i] === "string" ? a[i].slice(0, LIMITS.label) : ""));
  } catch { /* no storage, or damaged: use the defaults */ }
  return [...DEFAULT_PRESETS];
}
export function savePresets(list) {
  try { localStorage.setItem(PRESET_KEY, JSON.stringify(Array.from({ length: 9 }, (_, i) => String(list[i] || "").slice(0, LIMITS.label)))); return true; } catch { return false; }
}
export function resetPresets() { try { localStorage.removeItem(PRESET_KEY); } catch { /* nothing to remove */ } }

// What the person reads when this page belongs to a GazeWake window that was closed or restarted (the server answers 404 or 403 to everything).
export const STALE_SAVE_TEXT = "This GazeWake window was closed or restarted, so this page is out of date and your latest annotations in this tab could not be saved. " +
  "Press \"Save a copy\" in the annotation lane to keep them, then close this tab and open GazeWake again.";
export const STALE_LOAD_TEXT = "This GazeWake window was closed or restarted, so this page is out of date. Close this tab and open GazeWake again.";

/** A spreadsheet cell: quoted when it holds a comma, a quote or a line break; a leading = + - @ would be read as a formula, so a ' is put before it (as the server does). */
function csvCell(text) {
  let c = String(text ?? "");
  if (c && "=+-@\t\r".includes(c[0])) c = "'" + c;
  return /[",\r\n]/.test(c) ? `"${c.replace(/"/g, '""')}"` : c;
}

/**
 * The annotations as the text of a CSV file made in the browser: the columns, the line ends (CRLF), the byte-order mark and the cell rules of the file
 * the server makes (docs/INTERFACES.md section 5), so that a copy made when the server cannot be reached opens in Excel the same way.
 * `fmt` = ctx.fmt (its `iso(ms)` gives the local clock time with the UTC offset; without it the plain clock time is used).
 */
export function itemsToCsv(items, fmt) {
  const local = (ms) => (ms === null ? "" : typeof fmt.iso === "function" ? fmt.iso(ms) : `${fmt.localMs(ms)}`);
  const secs = (ms) => (ms === null ? "" : (ms / 1000).toFixed(3));
  const rows = [["lane", "label", "start_video_s", "end_video_s", "start_local", "end_local", "note"]];
  for (const a of [...items].sort((x, y) => x.t0_ms - y.t0_ms || String(x.id).localeCompare(String(y.id)))) {
    rows.push([csvCell(a.lane), csvCell(a.label), secs(a.t0_ms), secs(a.t1_ms), local(a.t0_ms), local(a.t1_ms), csvCell(a.note)]);
  }
  return "﻿" + rows.map((r) => r.join(",")).join("\r\n") + "\r\n";
}

/** Hands `text` to the browser as a downloaded file (made here, in the page; nothing is sent anywhere). */
function downloadText(name, text, mime) {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  const a = mk("a"); a.href = url; a.download = name; a.hidden = true;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

const newId = () => "a" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const why = (err) => String((err && err.message) || "the server did not answer").replace(/\.\s*$/, "");
const isConflict = (err) => !!err && (err.status === 409 || /\b409\b/.test(String(err.message)));

/** The model. Everything the lane and the keyboard do goes through here. Emits bus 'annotations:changed' {items} after every change. */
export function createStore(ctx, opts = {}) {
  const { bus, clock, session } = ctx;
  const debounceMs = opts.debounceMs ?? 400, retryMs = opts.retryMs ?? 5000;
  const path = `api/rec/${session.rid}/annotations`;
  const duration = () => session.duration_ms;
  const subs = new Set();
  let items = [], revision = null, loaded = false, destroyed = false;
  let selectedId = null, selRange = null, live = null;
  const undoStack = [], redoStack = [];
  let status = { state: "loading", text: "loading..." };
  let dirty = false, inflight = null, timer = 0, retryTimer = 0, errorShown = false, lastAdd = { at: -1e9, key: "" };
  let stale = false;            // the server no longer knows this page (closed or restarted): nothing can be saved here
  let synced = [];              // the list as the server last confirmed it: the base for combining after an edit conflict

  const notify = (kind) => { for (const f of subs) f(kind); };
  const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));
  const emitChanged = () => bus.dispatchEvent(new CustomEvent("annotations:changed", { detail: { items: clone(items) } }));
  const setStatus = (state, text) => { status = { state, text: text || { saved: "saved", saving: "saving...", loading: "loading..." }[state] || "" }; notify("status"); };
  const byIndex = (id) => items.findIndex((a) => a.id === id);
  const sortItems = () => items.sort((a, b) => a.t0_ms - b.t0_ms || String(a.created).localeCompare(String(b.created)) || a.id.localeCompare(b.id));

  /** Cleans up what the user or a caller gave: limits, clamped times, start before end. */
  function build(p) {
    let t0 = clamp(Number(p.t0_ms), 0, duration());
    let t1 = p.t1_ms == null ? null : clamp(Number(p.t1_ms), 0, duration());
    if (t1 !== null && t1 < t0) [t0, t1] = [t1, t0];
    return { id: p.id || newId(), lane: String(p.lane || DEFAULT_LANE).slice(0, LIMITS.lane), label: String(p.label ?? "").slice(0, LIMITS.label),
             t0_ms: t0, t1_ms: t1, note: String(p.note ?? "").slice(0, LIMITS.note), created: p.created || new Date().toISOString() };
  }

  // ---- loading and saving
  function parse(d) {
    const raw = d && Array.isArray(d.items) ? d.items : [];
    const out = [];
    for (const r of raw) {
      if (!r || !Number.isFinite(r.t0_ms) || typeof r.id !== "string") continue;
      const it = build({ ...r, t1_ms: Number.isFinite(r.t1_ms) ? r.t1_ms : null });
      if (!validateItem(it)) out.push(it);
    }
    return { items: out, dropped: raw.length - out.length, revision: Number.isInteger(d && d.revision) ? d.revision : 0 };
  }

  const sortedById = (list) => [...list].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const sameSet = (a, b) => same(sortedById(a), sortedById(b));

  /**
   * Combines my list with the list on the server after somebody else saved in between (a conflict). `base` is the list as the server last confirmed it
   * to me. Nothing I did is thrown away: what I added or edited stays (my edit wins over an edit of the other window); what I deleted stays deleted,
   * unless the other window changed that annotation meanwhile (then it stays, and `overridden` counts it); what only the other window has stays.
   */
  function mergeLists(base, mine, server) {
    const byId = (list) => new Map(list.map((a) => [a.id, a]));
    const B = byId(base), M = byId(mine), S = byId(server);
    const out = [];
    let overridden = 0;
    for (const id of new Set([...B.keys(), ...M.keys(), ...S.keys()])) {
      const b = B.get(id), m = M.get(id), s = S.get(id);
      let pick;
      if (m && !b) pick = m;                                                     // I added it
      else if (m) pick = same(m, b) ? s : m;                                     // untouched by me: the server's version (or its removal); edited by me: mine
      else if (b) { pick = s && !same(s, b) ? s : null; if (pick) overridden++; } // I deleted it
      else pick = s;                                                             // only the other window has it
      if (pick) out.push(pick);
    }
    return { items: out, overridden };
  }

  /** This page's secret address is not known to the server any more (it was closed or restarted): nothing can be saved or loaded here. Keep what is unsaved. */
  function goStale() {
    stale = true;
    clearTimeout(timer); timer = 0; clearTimeout(retryTimer); retryTimer = 0;
    if (loaded) dirty = true;
    setStatus("stale", "page out of date");
    say("error", loaded ? STALE_SAVE_TEXT : STALE_LOAD_TEXT);
    notify("items");
  }

  async function load(reason) {
    setStatus("loading");
    try {
      const p = parse(await ctx.api.getJson(path));
      clearTimeout(timer); timer = 0; live = null;
      let next = p.items, overridden = 0;
      if (reason === "conflict") ({ items: next, overridden } = mergeLists(synced, items, p.items));
      const toSend = reason === "conflict" && !sameSet(next, p.items);          // my changes are not on the server yet (when they are, it was only the lost answer of a save that did reach the file)
      items = next; sortItems(); revision = p.revision; loaded = true; dirty = false; synced = clone(p.items);
      undoStack.length = 0; redoStack.length = 0;
      if (selectedId && byIndex(selectedId) < 0) selectedId = null;
      setStatus("saved");
      if (p.dropped) say("warn", `${p.dropped} saved annotation${p.dropped > 1 ? "s were" : " was"} damaged and cannot be shown.`);
      if (toSend || overridden) {
        const parts = ["The annotations were changed somewhere else (maybe in another GazeWake window)."];
        if (toSend) parts.push("Your change was kept and added to them.");
        if (overridden) parts.push("One of your deletions was not made, because the other window had changed that annotation.");
        say(overridden ? "warn" : "info", parts.join(" "));
      }
      emitChanged(); notify("items");
      if (toSend) markDirty();                                                   // save the combined list
      return true;
    } catch (err) {
      if (isStale(err)) { goStale(); return false; }
      if (reason === "conflict") dirty = true;                                   // the unsaved change is still unsaved: try again by itself
      setStatus("error", `could not load: ${why(err)}`);
      say("error", `The annotations could not be loaded: ${why(err)}. New annotations cannot be added until this works. Use "Try again" in the annotation lane.`);
      if (reason === "conflict") scheduleRetry();
      notify("items");
      return false;
    }
  }

  function markDirty() {
    if (!loaded || destroyed) return;
    dirty = true;
    if (stale) return;                                                           // nothing can be sent: the change waits in this tab (and can be saved as a copy)
    setStatus("saving");
    clearTimeout(timer);
    timer = setTimeout(() => { timer = 0; pump(); }, debounceMs);
  }

  /** After a save failed without a clear "conflict" answer: has the file got a newer revision meanwhile? */
  async function serverMoved() {
    try { const d = await ctx.api.getJson(path); return Number.isInteger(d && d.revision) && d.revision !== revision; } catch { return false; }
  }

  function scheduleRetry() { clearTimeout(retryTimer); retryTimer = setTimeout(() => { retryTimer = 0; pump(); }, retryMs); }

  /** Sends the current list. Never two requests at once: a change that arrives while one is running is sent right after it. */
  async function pump() {
    if (inflight || !dirty || !loaded || destroyed || stale) return;
    dirty = false; setStatus("saving");
    const body = { revision, items: clone(items) };
    let saved = false;
    inflight = (async () => {
      try {
        const res = await ctx.api.putJson(path, body);
        revision = Number.isInteger(res && res.revision) ? res.revision : (revision ?? 0) + 1;
        synced = clone(body.items);
        if (errorShown) say("info", "Your annotations are saved again.");          // replaces the red "could not be saved" line
        errorShown = false; saved = true;
      } catch (err) {
        if (isStale(err)) { goStale(); return; }                                 // before the conflict check: a 404 can never become a success
        if (isConflict(err) || await serverMoved()) { await load("conflict"); return; }
        dirty = true;
        setStatus("error", `could not save: ${why(err)}`);
        if (!errorShown) { errorShown = true; say("error", `Your annotations could not be saved: ${why(err)}. GazeWake keeps trying.`); }
        scheduleRetry();
      }
    })();
    await inflight;
    inflight = null;
    if (destroyed || !saved) return;
    if (dirty) { if (!timer) pump(); } else setStatus("saved");
  }

  /** Resolves true when everything is on disk (used before an export). */
  async function flush() {
    clearTimeout(timer); timer = 0;
    if (stale) return !dirty;
    for (let guard = 0; guard < 6 && (dirty || inflight); guard++) {
      if (inflight) await inflight; else await pump();
      if (status.state === "error" || stale) break;
    }
    return !dirty && !inflight;
  }

  function retry() {
    if (stale) return Promise.resolve(false);                                    // reloading cannot help; the page offers a copy instead
    clearTimeout(retryTimer); retryTimer = 0;
    if (!loaded) return load();
    return pump();
  }

  // ---- leaving the page: send what is waiting at once (the request survives the page: see putJson), and ask before work would be lost
  function sendNow() { clearTimeout(timer); timer = 0; if (dirty && !inflight && !stale) pump(); }
  const bodyBytes = () => new TextEncoder().encode(JSON.stringify({ revision, items })).length;
  /** True when leaving the page now would lose annotations: saving fails or is impossible, or the list is too big for a request that outlives the page. */
  function wouldLoseWork() {
    return loaded && (dirty || !!inflight) && (stale || status.state === "error" || bodyBytes() >= KEEPALIVE_MAX_BYTES);
  }
  const onHidden = () => { if (document.visibilityState === "hidden") sendNow(); };
  const onBeforeUnload = (e) => {
    if (!wouldLoseWork()) return undefined;
    e.preventDefault();
    e.returnValue = "";                                                          // the browser asks "Leave site?" with its own words
    return "";
  };
  document.addEventListener("visibilitychange", onHidden);
  window.addEventListener("pagehide", sendNow);
  window.addEventListener("beforeunload", onBeforeUnload);

  /** The annotations of this tab as a CSV file made here (for when the server cannot save or export them). */
  function saveCopy() {
    downloadText("annotations_copy.csv", itemsToCsv(items, ctx.fmt), "text/csv;charset=utf-8");
    say("info", "A copy of the annotations in this tab was downloaded as annotations_copy.csv. It opens in Excel.");
    return true;
  }

  // ---- changes (each one is one undo step, one 'annotations:changed', one save)
  const snapshot = () => clone(items);
  function commit(before) {
    undoStack.push(before); if (undoStack.length > 200) undoStack.shift();
    redoStack.length = 0;
    sortItems(); emitChanged(); markDirty(); notify("items");
  }
  function refuse() { say("warn", "The saved annotations could not be loaded, so nothing can be changed right now. Use \"Try again\" in the annotation lane."); return null; }

  function add(p, o = {}) {
    if (!loaded) return refuse();
    const it = build(p), err = validateItem(it);
    if (err) { say("warn", err); return null; }
    const before = snapshot();
    items.push(it);
    commit(before);
    if (o.select !== false) select(it.id);
    return it;
  }

  function update(id, patch) {
    if (!loaded) return refuse();
    const i = byIndex(id);
    if (i < 0) return null;
    const next = build({ ...items[i], ...patch, id });
    const err = validateItem(next);
    if (err) { say("warn", err); return null; }
    if (same(items[i], next)) return items[i];
    const before = snapshot();
    items[i] = next;
    commit(before);
    return next;
  }

  function remove(id) {
    if (!loaded) return refuse();
    const i = byIndex(id);
    if (i < 0) return false;
    const before = snapshot();
    items.splice(i, 1);
    if (selectedId === id) select(null);
    commit(before);
    return true;
  }

  // a drag changes an item many times but counts as one change
  function beginLive() { if (!live && loaded) live = { before: snapshot() }; }
  function patchLive(id, patch) {
    const i = byIndex(id);
    if (!live || i < 0) return;
    const next = build({ ...items[i], ...patch, id });
    if (!validateItem(next)) { items[i] = next; notify("items"); }
  }
  function endLive() {
    if (!live) return;
    const before = live.before; live = null;
    if (same(before, items)) return;
    commit(before);
  }

  function applyHistory(list) {
    items = list;
    if (selectedId && byIndex(selectedId) < 0) select(null);
    emitChanged(); markDirty(); notify("items");
  }
  function undo() { if (!loaded || !undoStack.length) return false; live = null; redoStack.push(snapshot()); applyHistory(undoStack.pop()); return true; }
  function redo() { if (!loaded || !redoStack.length) return false; live = null; undoStack.push(snapshot()); applyHistory(redoStack.pop()); return true; }

  // ---- selection (also told to the other panels as a time span)
  function select(id) {
    if (selectedId === id) return;
    selectedId = id;
    const it = id ? items[byIndex(id)] : null;
    bus.dispatchEvent(new CustomEvent("select", { detail: it ? { t0_ms: it.t0_ms, t1_ms: it.t1_ms ?? it.t0_ms, source: "annotations" } : { t0_ms: null, t1_ms: null, source: "annotations" } }));
    notify("selection");
  }
  function onBusSelect(e) {
    const d = e.detail || {};
    if (d.source === "annotations") return;
    if (d.source === "sidebar") return;          // "Jump to the hottest minute" only marks where it went: it is not a stretch the person chose to annotate
    if (Number.isFinite(d.t0_ms)) selRange = { t0: d.t0_ms, t1: Number.isFinite(d.t1_ms) ? d.t1_ms : d.t0_ms };
    else { selRange = null; if (selectedId) { selectedId = null; notify("selection"); } }
  }

  // ---- what the keyboard and the bus ask for
  /** 'A': a point at the playhead; with Shift (or detail.interval) an interval of a few seconds; with a time span selected somewhere, that span. */
  function requestAdd(detail = {}, shift = false) {
    let t0, t1 = null, usedRange = false;
    if (Number.isFinite(detail.t0_ms)) { t0 = detail.t0_ms; if (Number.isFinite(detail.t1_ms) && detail.t1_ms > t0) t1 = detail.t1_ms; }
    else if (selRange && selRange.t1 > selRange.t0) { t0 = selRange.t0; t1 = selRange.t1; usedRange = true; }
    else {
      t0 = clock.t;
      if (shift || detail.interval) { t1 = Math.min(duration(), t0 + DEFAULT_SPAN_MS); if (t1 - t0 < DEFAULT_SPAN_MS / 2) t0 = Math.max(0, t1 - DEFAULT_SPAN_MS); }
    }
    const key = `${Math.round(t0)}|${t1 === null ? "" : Math.round(t1)}`, now = performance.now();
    if (now - lastAdd.at < DEDUPE_MS && lastAdd.key === key) return null;
    lastAdd = { at: now, key };
    const it = add({ t0_ms: t0, t1_ms: t1, label: detail.label ?? "" });
    if (it && usedRange) selRange = null;
    return it;
  }

  /** Key 1..9: gives the selected annotation the label of that preset; with nothing selected it makes a point with that label at the playhead. */
  function applyPreset(n) {
    const label = loadPresets()[n - 1];
    if (!label) { say("info", `Label ${n} is empty. Use "Labels" in the annotation lane to set it.`); return null; }
    if (selectedId) return update(selectedId, { label });
    const now = performance.now(), key = `p${n}|${Math.round(clock.t)}`;
    if (now - lastAdd.at < DEDUPE_MS && lastAdd.key === key) return null;
    lastAdd = { at: now, key };
    return add({ t0_ms: clock.t, t1_ms: null, label }, { select: false });
  }

  // ---- notes made by a program part ('annotations:import', see the head of this file): one group at a time, replaced as a whole, one undo step
  const countGroups = () => {
    const groups = {};
    for (const a of items) {
      if (!isGenerated(a.id)) continue;
      const m = /^(stim-[0-9a-f]{8}-)/.exec(a.id);
      const key = m ? m[1] : GENERATED_PREFIX;
      groups[key] = (groups[key] || 0) + 1;
    }
    return groups;
  };
  const generatedCount = () => items.reduce((n, a) => n + (isGenerated(a.id) ? 1 : 0), 0);
  const noEnd = (a) => ({ id: a.id, lane: a.lane, label: a.label, t0_ms: a.t0_ms, t1_ms: a.t1_ms, note: a.note });   // an item without its `created` (a second application of the same run is not a change)
  const refuseImport = (code, error) => ({ ok: false, code, error });

  /** Puts `incoming` in place of every note whose id starts with `group`. Never changes anything unless the whole group is fine; one undo step. -> the answer of 'annotations:import'. */
  function importGenerated(group, incoming) {
    if (!loaded) return refuseImport("not_loaded", "The saved annotations are not loaded yet, so nothing was changed. Wait a moment and try again.");
    const clearAll = group === GENERATED_PREFIX;
    if (typeof group !== "string" || !(GENERATED_GROUP.test(group) || clearAll)) return refuseImport("bad_group", "This request names no group of notes that GazeWake made, so nothing was changed.");
    if (!Array.isArray(incoming)) return refuseImport("bad_request", "This request holds no list of notes, so nothing was changed.");
    if (clearAll && incoming.length) return refuseImport("bad_group", "Notes can only be added one run at a time, so nothing was changed.");
    if (incoming.length > IMPORT_LIMITS.perImport) return refuseImport("too_many_notes", capSentence.tooMany(incoming.length));
    const seen = new Set(), built = [], created = new Date().toISOString();
    for (const p of incoming) {
      if (!p || typeof p !== "object" || typeof p.id !== "string" || !p.id.startsWith(group) || seen.has(p.id)) return refuseImport("bad_item", "A note in this request does not belong to its group or is listed twice, so nothing was changed.");
      seen.add(p.id);
      const usable = Number.isFinite(p.t0_ms) && Number.isFinite(p.t1_ms) && p.t1_ms >= p.t0_ms;
      if (!usable) return refuseImport("bad_item", "A note in this request has no usable time, so nothing was changed.");
      if (p.t0_ms < 0 || p.t1_ms > duration()) return refuseImport("outside_recording", "A note in this request lies outside the recording, so nothing was changed.");   // build() would clamp it to the edge and show a made-up stretch
      const raw = { id: p.id, lane: p.lane, label: p.label, t0_ms: p.t0_ms, t1_ms: p.t1_ms, note: p.note };
      if (validateItem(raw)) return refuseImport("bad_item", "A note in this request is too long or has no usable text, so nothing was changed.");        // the same limits as the server; build() would cut a text silently
      built.push(build({ ...raw, created }));
    }
    const old = items.filter((a) => a.id.startsWith(group));
    const after = items.length - old.length + built.length;
    if (built.length && after > IMPORT_LIMITS.total) return refuseImport("timeline_full", capSentence.full(after));
    const answer = (extra) => ({ ok: true, group, total: items.length, generated: generatedCount(), in_group: group === GENERATED_PREFIX ? 0 : items.filter((a) => a.id.startsWith(group)).length, ...extra });
    if (same(sortedById(old).map(noEnd), sortedById(built).map(noEnd))) return answer({ added: 0, removed: 0, unchanged: true });
    const before = snapshot();
    items = items.filter((a) => !a.id.startsWith(group));
    items.push(...built);
    if (selectedId && byIndex(selectedId) < 0) select(null);
    commit(before);
    return answer({ added: built.length, removed: old.length, unchanged: false });
  }

  const onBusImport = (e) => {
    const d = (e && e.detail) || {};
    let result;
    try {
      result = d.report === true ? { ok: true, total: items.length, generated: generatedCount(), groups: countGroups() } : importGenerated(d.group, d.items);
    } catch (err) {                                                                // a refusal in plain words rather than a half-made change
      result = refuseImport("bad_request", "The notes could not be added because of a problem in this page. Reload the page and try again.");
      if (typeof reportError === "function") reportError(err);
    }
    if (typeof d.done === "function") { try { d.done(result); } catch (err) { if (typeof reportError === "function") reportError(err); } }
  };

  const onBusAdd = (e) => { requestAdd(e.detail || {}, !!(e.detail && e.detail.interval)); };
  bus.addEventListener("annotation:add", onBusAdd);
  bus.addEventListener("select", onBusSelect);
  bus.addEventListener("annotations:import", onBusImport);

  // ---- export (the files are made by the server from what is saved, so save first)
  const exportUrl = (kind) => `${ctx.api.base.replace(/\/?$/, "/")}api/rec/${session.rid}/export/${kind === "table" ? "table" : "annotations"}.csv`;
  async function exportFile(kind) {
    const saved = await flush();
    if (kind === "annotations" && (!saved || stale)) {            // the server cannot give the file now: make it here, from what this tab holds
      say("warn", "The annotations could not be saved on this computer just now, so the file was made from what this tab holds.");
      saveCopy();
      return;
    }
    if (stale) { say("warn", "The table cannot be made because this page is out of date. Close this tab and open GazeWake again."); return; }
    if (!saved) say("warn", "Some changes could not be saved yet, so the file may miss them.");
    const a = mk("a"); a.href = exportUrl(kind); a.download = ""; a.hidden = true;
    document.body.append(a); a.click(); a.remove();
  }

  load();

  return {
    path,
    items: () => items.slice(), get: (id) => items[byIndex(id)] || null, get selectedId() { return selectedId; }, get loaded() { return loaded; },
    state: () => ({ loaded, revision, dirty, stale, saving: !!inflight, status: { ...status }, undo: undoStack.length, redo: redoStack.length }),
    subscribe(f) { subs.add(f); return () => subs.delete(f); },
    add, update, remove, select, undo, redo, beginLive, patchLive, endLive, requestAdd, applyPreset, flush, retry, exportUrl, exportFile,
    saveCopy, wouldLoseWork, copyText: () => itemsToCsv(items, ctx.fmt),
    importGenerated, generatedGroups: countGroups,
    destroy() {
      destroyed = true; clearTimeout(timer); clearTimeout(retryTimer);
      bus.removeEventListener("annotation:add", onBusAdd); bus.removeEventListener("select", onBusSelect); bus.removeEventListener("annotations:import", onBusImport);
      document.removeEventListener("visibilitychange", onHidden);
      window.removeEventListener("pagehide", sendNow); window.removeEventListener("beforeunload", onBeforeUnload);
      subs.clear();
    },
  };
}

// ====================================================================== the annotation lane
const LEVELS = 3, LEVEL_H = 19;
const NO_LABEL = "(no label)";

// The width of a label in the font the blocks use (11 px), measured once per text.
const textWidth = (() => {
  const cache = new Map();
  let g = null;
  return (text) => {
    if (cache.has(text)) return cache.get(text);
    try {
      if (!g) { g = document.createElement("canvas").getContext("2d"); g.font = '11px "Segoe UI", system-ui, sans-serif'; }
      const w = Math.ceil(g.measureText(text).width);
      if (cache.size > 500) cache.clear();
      cache.set(text, w);
      return w;
    } catch { return text.length * 6.3; }
  };
})();

function isTextEntry(node) {
  if (!(node instanceof Element)) return false;
  const e = node.closest("input, textarea, select, [contenteditable]");
  if (!e) return false;
  if (e.tagName === "INPUT") return !["checkbox", "radio", "button", "submit", "reset", "range", "color", "file"].includes(e.type);
  return true;
}

/** Mounts the annotation row into `host` (a .gw-lane element: header column + plot). Returns {resize, destroy, store}. */
export function mount(host, ctx, opts = {}) {
  const { view, clock, session, fmt, bus } = ctx;
  const store = opts.store || createStore(ctx, opts);
  const duration = () => session.duration_ms;
  const popups = new Set();

  // ---- DOM
  const head = mk("div", "gw-lane-head gw-ann-head");
  // three rows: the title with the save state ("saved"), the buttons that matter while saving fails, and the two download buttons
  const title = mk("div", "gw-ann-title"); const count = mk("span", "gw-ann-count", "0");
  const statusText = mk("span", "gw-ann-status"); statusText.setAttribute("role", "status"); statusText.setAttribute("aria-live", "polite");
  title.append(mk("span", "", "Annotations"), count, statusText);
  const actions = mk("div", "gw-ann-actions");
  const bRetry = mk("button", "gw-btn", "Try again"); bRetry.type = "button"; bRetry.hidden = true;
  const bCopy = mk("button", "gw-btn", "Save a copy"); bCopy.type = "button"; bCopy.hidden = true;
  bCopy.title = "Save the annotations of this tab as a spreadsheet file (CSV, opens in Excel), made here without the help of GazeWake's window";
  const bLabels = mk("button", "gw-btn", "Labels..."); bLabels.type = "button"; bLabels.title = "Edit the labels of the keys 1 to 9";
  actions.append(bRetry, bCopy, bLabels);
  const buttons = mk("div", "gw-ann-buttons");
  const bCsv = mk("button", "gw-btn", "Save notes"); bCsv.type = "button";
  bCsv.title = "Save your annotations as a spreadsheet file (CSV, opens in Excel)";
  const bTable = mk("button", "gw-btn", "Save table"); bTable.type = "button";
  const tableHint = "Save the table of all signals, minute by minute, with your annotations next to them, as a spreadsheet file (CSV, opens in Excel)";
  bTable.title = tableHint;
  buttons.append(bCsv, bTable);
  head.append(title, actions, buttons);
  const plot = mk("div", "gw-ann-plot");
  plot.title = "Drag to make an interval. Double-click to add a point. Press A for a point at the playhead.";
  const rubber = mk("div", "gw-ann-rubber"); rubber.hidden = true;
  plot.append(rubber);
  host.append(head, plot);

  const els = new Map();       // id -> element
  let raf = 0, destroyed = false, drag = null;
  const plotW = () => plot.clientWidth;
  const tAtClient = (cx) => { const r = plot.getBoundingClientRect(); return view.t0 + (clamp(cx - r.left, 0, r.width) / Math.max(1, r.width)) * (view.t1 - view.t0); };
  const request = () => { if (!raf && !destroyed) raf = requestAnimationFrame(() => { raf = 0; render(); }); };

  function timeText(it) {
    const a = `${fmt.video(it.t0_ms)}`, la = fmt.local(it.t0_ms);
    return it.t1_ms === null ? `${a} (${la})` : `${a} - ${fmt.video(it.t1_ms)} (${la} - ${fmt.local(it.t1_ms)})`;
  }

  function render() {
    if (destroyed) return;
    const w = plotW();
    if (!w) return;
    const kx = w / (view.t1 - view.t0), list = store.items(), seen = new Set(), ends = [];
    for (const it of list) {
      const x0 = (it.t0_ms - view.t0) * kx, point = it.t1_ms === null;
      // a point is as wide as its label (measured), at most 150 px of text: a longer label is cut with "..." instead of running into the next annotation
      const wpx = point ? 16 + Math.min(150, textWidth(it.label || NO_LABEL) + 6) : Math.max((it.t1_ms - it.t0_ms) * kx, 10);
      const start = point ? x0 - 6 : x0;
      let level = -1;
      for (let l = 0; l < LEVELS && level < 0; l++) if ((ends[l] ?? -1e9) <= start) level = l;
      if (level < 0) level = LEVELS - 1;
      ends[level] = start + wpx + 3;
      if (start + wpx < -2 || start > w + 2) continue;
      seen.add(it.id);
      let e = els.get(it.id);
      if (!e) { e = makeItemEl(it); els.set(it.id, e); plot.append(e); }
      fillItemEl(e, it);
      e.style.left = Math.round(x0 * 10) / 10 + "px";
      e.style.top = 3 + level * LEVEL_H + "px";
      e.style.width = wpx + "px";
      e.classList.toggle("is-selected", it.id === store.selectedId);
      e.setAttribute("aria-pressed", String(it.id === store.selectedId));
    }
    for (const [id, e] of els) if (!seen.has(id)) { e.remove(); els.delete(id); }
    count.textContent = String(list.length);
  }

  function makeItemEl(it) {
    const e = mk("div", "gw-ann");
    e.dataset.id = it.id; e.tabIndex = 0; e.setAttribute("role", "button");
    // A block that was reached with the Tab key is the selected one (as after a click), so that the keys below and Delete work on it.
    e.addEventListener("focus", () => store.select(e.dataset.id));
    e.addEventListener("keydown", (ev) => {
      if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.isComposing) return;
      const id = e.dataset.id;
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ev.stopPropagation(); if (!ev.repeat) openEditor(id); }       // Space must not start the video
      else if (ev.key === "Delete") {
        ev.preventDefault(); ev.stopPropagation();
        if (ev.repeat) return;
        const list = store.items(), at = list.findIndex((a) => a.id === id), next = list[at + 1] || list[at - 1];
        store.remove(id);
        const nextEl = next && els.get(next.id);                // the focus goes on to the neighbour in time, not back to the top of the page
        if (nextEl) nextEl.focus({ preventScroll: true });
      }
    });
    return e;
  }
  function fillItemEl(e, it) {
    const point = it.t1_ms === null, made = isGenerated(it.id), sig = `${point}|${made}|${it.label}|${it.note}|${it.t0_ms}|${it.t1_ms}`;
    if (e._sig === sig) return;
    e._sig = sig;
    e.className = "gw-ann " + (point ? "gw-ann-point" : "gw-ann-interval") + (made ? " gw-ann-generated" : "");
    e.replaceChildren();
    if (point) e.append(mk("span", "gw-ann-pin"));
    else if (!made) e.append(mk("span", "gw-ann-grip gw-ann-grip-l"));        // a note made by the Stimulus tab has no grips: it is not moved or stretched by hand
    e.append(mk("span", "gw-ann-text" + (it.label ? "" : " is-empty"), it.label || NO_LABEL));
    if (!point && !made) e.append(mk("span", "gw-ann-grip gw-ann-grip-r"));
    e.setAttribute("aria-label", `${made ? "Annotation made by the Stimulus tab" : "Annotation"}: ${it.label || "no label"}, ${timeText(it)}${it.note ? ", note: " + it.note : ""}`);
    const hint = made ? "Made by the Stimulus tab: it cannot be dragged. Double-click or press Enter to edit its text. Delete removes it." : "Double-click or press Enter to edit. Delete removes it.";
    e.title = `${it.label || "(no label)"}\n${timeText(it)}${it.note ? "\n" + it.note : ""}\n${hint}`;
    if (made) ensureGeneratedStyle();
  }

  const unsub = store.subscribe((kind) => {
    if (kind === "status") updateStatus(); else { request(); updateStatus(); }      // the copy button depends on whether there is anything to copy
  });
  function updateStatus() {
    const s = store.state().status;
    if (statusText.textContent !== s.text) statusText.textContent = s.text;        // not rewritten when unchanged: a screen reader would read it again
    statusText.dataset.state = s.state;
    statusText.title = s.state === "stale" ? STALE_SAVE_TEXT : s.text;
    bRetry.hidden = s.state !== "error";                                           // reloading a page that is out of date cannot help: no "Try again" then
    bCopy.hidden = !((s.state === "error" || s.state === "stale") && store.items().length > 0);
    bTable.disabled = s.state === "stale";                                         // the table is made by the server
    bTable.title = s.state === "stale" ? "This page is out of date, so the table cannot be made. Close this tab and open GazeWake again." : tableHint;
  }

  // ---- pointer: create, move, resize
  plot.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const itemEl = e.target.closest(".gw-ann");
    try { plot.setPointerCapture(e.pointerId); } catch { /* a synthetic pointer cannot be captured */ }
    if (itemEl) {
      const id = itemEl.dataset.id, it = store.get(id);
      if (!it) return;
      store.select(id);
      if (isGenerated(id)) return;                                 // made by the Stimulus tab: it can be selected, edited and deleted, but never moved or stretched
      const r = itemEl.getBoundingClientRect();
      const zone = it.t1_ms !== null && e.clientX - r.left <= 6 ? "l" : it.t1_ms !== null && r.right - e.clientX <= 6 ? "r" : "move";
      drag = { kind: "item", id, zone, x0: e.clientX, t0: it.t0_ms, t1: it.t1_ms, moved: false };
      return;
    }
    drag = { kind: "create", x0: e.clientX, t0: tAtClient(e.clientX), moved: false };
  });
  plot.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x0, span = view.t1 - view.t0, w = plotW();
    if (!drag.moved && Math.abs(dx) < (drag.kind === "create" ? 4 : 3)) return;
    if (drag.kind === "create") {
      drag.moved = true;
      const a = Math.min(drag.x0, e.clientX) - plot.getBoundingClientRect().left, b = Math.max(drag.x0, e.clientX) - plot.getBoundingClientRect().left;
      rubber.hidden = false; rubber.style.left = clamp(a, 0, w) + "px"; rubber.style.width = Math.max(1, clamp(b, 0, w) - clamp(a, 0, w)) + "px";
      return;
    }
    if (!drag.moved) { drag.moved = true; store.beginLive(); const el = els.get(drag.id); if (el) el.classList.add("is-dragging"); }
    const dt = (dx / Math.max(1, w)) * span, minLen = Math.max(50, (2 * span) / Math.max(1, w));
    let t0 = drag.t0, t1 = drag.t1;
    if (drag.zone === "move") {
      const len = t1 === null ? 0 : t1 - t0;
      t0 = clamp(drag.t0 + dt, 0, duration() - len); t1 = t1 === null ? null : t0 + len;
    } else if (drag.zone === "l") t0 = clamp(drag.t0 + dt, 0, t1 - minLen);
    else t1 = clamp(drag.t1 + dt, t0 + minLen, duration());
    store.patchLive(drag.id, { t0_ms: t0, t1_ms: t1 });
  });
  const finish = (e, cancelled) => {
    const d = drag; drag = null;
    rubber.hidden = true;
    if (!d) return;
    if (d.kind === "item") { const el = els.get(d.id); if (el) el.classList.remove("is-dragging"); if (d.moved) store.endLive(); return; }
    if (cancelled) return;
    if (d.moved) {
      const t1 = tAtClient(e.clientX);
      store.add({ t0_ms: Math.min(d.t0, t1), t1_ms: Math.max(d.t0, t1) });
    } else { clock.seek(clamp(d.t0, 0, duration()), "annotations"); store.select(null); }
  };
  plot.addEventListener("pointerup", (e) => finish(e, false));
  plot.addEventListener("pointercancel", (e) => finish(e, true));
  plot.addEventListener("dblclick", (e) => {
    const itemEl = e.target.closest(".gw-ann");
    if (itemEl) { openEditor(itemEl.dataset.id); return; }
    const it = store.add({ t0_ms: tAtClient(e.clientX), t1_ms: null });
    if (it) openEditor(it.id);
  });

  // ---- popups (plain HTML, keyboard friendly)
  function closePopups(restoreFocus = true) {
    for (const p of popups) { const back = p._back; p.remove(); popups.delete(p); if (restoreFocus && back && back.isConnected) back.focus({ preventScroll: true }); }
  }
  function place(pop, anchor) {
    document.body.append(pop);
    const w = pop.offsetWidth, h = pop.offsetHeight, vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    const top = anchor.top - h - 8 >= 8 ? anchor.top - h - 8 : Math.min(anchor.bottom + 8, vh - h - 8);
    pop.style.left = clamp(anchor.left, 8, Math.max(8, vw - w - 8)) + "px";
    pop.style.top = Math.max(8, top) + "px";
  }
  function trapTab(pop, e) {
    if (e.key !== "Tab") return;
    const f = [...pop.querySelectorAll("button, input, textarea")].filter((x) => !x.disabled && !x.hidden);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  function openEditor(id) {
    const it = store.get(id);
    if (!it) return;
    closePopups(false);
    const back = document.activeElement;
    const pop = mk("form", "gw-panel gw-pop"); pop._back = els.get(id) || back;
    pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Edit annotation");
    pop.append(mk("h3", "", it.t1_ms === null ? "Point annotation" : "Interval annotation"), mk("div", "gw-pop-time", timeText(it)));
    const lLabel = mk("label", "", "Label"); const iLabel = mk("input"); iLabel.type = "text"; iLabel.maxLength = LIMITS.label; iLabel.value = it.label; iLabel.autocomplete = "off";
    lLabel.append(iLabel);
    const presets = mk("div", "gw-pop-presets");
    loadPresets().forEach((p, i) => { if (!p) return; const b = mk("button", "gw-btn", `${i + 1} ${p}`); b.type = "button"; b.title = `Use "${p}" as the label`; b.addEventListener("click", () => { iLabel.value = p; iLabel.focus(); }); presets.append(b); });
    const lNote = mk("label", "", "Note"); const iNote = mk("textarea"); iNote.maxLength = LIMITS.note; iNote.rows = 3; iNote.value = it.note; lNote.append(iNote);
    const err = mk("div", "gw-pop-error"); err.setAttribute("role", "alert");
    const bar = mk("div", "gw-pop-buttons");
    const bSave = mk("button", "gw-btn gw-primary", "Save"); bSave.type = "submit";
    const bCancel = mk("button", "gw-btn", "Cancel"); bCancel.type = "button";
    const bDelete = mk("button", "gw-btn gw-danger", "Delete"); bDelete.type = "button";
    bar.append(bSave, bCancel, bDelete);
    pop.append(lLabel, presets, lNote, err, bar);
    const snapshot = structuredClone(it);                       // what the annotation was when the form was opened
    pop.addEventListener("submit", (e) => {
      e.preventDefault();
      let r;
      if (store.get(id)) r = store.update(id, { label: iLabel.value, note: iNote.value });
      else {                                                    // the annotation was removed meanwhile (in another window): keep what was typed, put it back
        r = store.add({ ...snapshot, label: iLabel.value, note: iNote.value }, { select: false });
        if (r) bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info", text: "This annotation had been removed in another window. It was put back with the text you typed." } }));
      }
      if (r) closePopups(); else err.textContent = "This could not be saved. Please check the label and the note.";
    });
    bCancel.addEventListener("click", () => closePopups());
    bDelete.addEventListener("click", () => { store.remove(id); closePopups(false); });
    pop.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); closePopups(); } else if (e.key === "Enter" && e.ctrlKey) { e.preventDefault(); pop.requestSubmit(); } else trapTab(pop, e);
    });
    popups.add(pop);
    const anchor = (els.get(id) || plot).getBoundingClientRect();
    place(pop, anchor);
    iLabel.focus(); iLabel.select();
    return pop;
  }

  function openPresets() {
    closePopups(false);
    const pop = mk("form", "gw-panel gw-pop"); pop._back = bLabels;
    pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Labels for the keys 1 to 9");
    pop.append(mk("h3", "", "Labels for the keys 1 to 9"), mk("div", "gw-pop-time", "Press a key while watching to add a point with this label. With an annotation selected the key changes its label."));
    const grid = mk("div", "gw-pop-grid"), inputs = [];
    loadPresets().forEach((p, i) => {
      const l = mk("label", "", String(i + 1)); const inp = mk("input"); inp.type = "text"; inp.maxLength = LIMITS.label; inp.value = p; inp.id = `gw-preset-${i + 1}`; l.htmlFor = inp.id;
      inputs.push(inp); grid.append(l, inp);
    });
    const bar = mk("div", "gw-pop-buttons");
    const bSave = mk("button", "gw-btn gw-primary", "Save"); bSave.type = "submit";
    const bCancel = mk("button", "gw-btn", "Cancel"); bCancel.type = "button";
    const bReset = mk("button", "gw-btn gw-danger", "Back to the standard labels"); bReset.type = "button";
    bar.append(bSave, bCancel, bReset);
    pop.append(grid, bar);
    pop.addEventListener("submit", (e) => { e.preventDefault(); if (!savePresets(inputs.map((i) => i.value))) bus.dispatchEvent(new CustomEvent("status", { detail: { level: "warn", text: "The labels could not be remembered by this browser." } })); closePopups(); });
    bCancel.addEventListener("click", () => closePopups());
    bReset.addEventListener("click", () => { resetPresets(); closePopups(); });
    pop.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") { e.preventDefault(); closePopups(); } else trapTab(pop, e); });
    popups.add(pop);
    place(pop, bLabels.getBoundingClientRect());
    inputs[0].focus();
  }

  bLabels.addEventListener("click", openPresets);
  bRetry.addEventListener("click", () => store.retry());
  bCopy.addEventListener("click", () => store.saveCopy());
  bCsv.addEventListener("click", () => store.exportFile("annotations"));
  bTable.addEventListener("click", () => store.exportFile("table"));

  // ---- keyboard
  function onKey(e) {
    if (e.defaultPrevented || e.isComposing || isTextEntry(e.target)) return;
    const mod = e.ctrlKey || e.metaKey, k = shortcutKey(e);        // "a", "z" ... also on keyboards whose letters are not Latin (Russian, Greek ...)
    if (mod && !e.altKey) {
      if (k === "z" && !e.shiftKey) { e.preventDefault(); store.undo(); } else if (k === "y" || (k === "z" && e.shiftKey)) { e.preventDefault(); store.redo(); }
      return;
    }
    if (mod || e.altKey) return;
    // A key held down repeats: one press is one annotation (the repeats are taken, so that nothing else reacts to them either).
    if (e.repeat && (k === "a" || /^[1-9]$/.test(k))) { e.preventDefault(); return; }
    if (k === "a") { e.preventDefault(); store.requestAdd({}, e.shiftKey); } else if (/^[1-9]$/.test(k)) { e.preventDefault(); store.applyPreset(+k); } else if (k === "Delete") {
      if (store.selectedId) { e.preventDefault(); store.remove(store.selectedId); }
    } else if (k === "Enter") {
      const t = e.target instanceof Element ? e.target.closest("button, a, summary, input, select") : null;
      if (store.selectedId && !t) { e.preventDefault(); openEditor(store.selectedId); }
    } else if (k === "Escape") store.select(null);
  }
  document.addEventListener("keydown", onKey);

  const onView = request;
  view.addEventListener("view", onView);
  const ro = new ResizeObserver(request);
  ro.observe(plot);
  updateStatus(); request();

  return {
    store,
    resize: request,
    openEditor, openPresets, closePopups,
    destroy() {
      destroyed = true;
      if (raf) cancelAnimationFrame(raf);
      document.removeEventListener("keydown", onKey);
      view.removeEventListener("view", onView);
      ro.disconnect(); unsub(); closePopups(false);
      if (!opts.store) store.destroy();
      head.remove(); plot.remove();
    },
    probe: { plot, head, statusText, rubber, items: els, render() { render(); } },
  };
}
