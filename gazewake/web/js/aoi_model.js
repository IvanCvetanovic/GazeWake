// Areas of interest: the model of the editor. It holds the document the person is working on, applies the pure edits of aoi_geometry.js with undo and redo,
// saves it (a debounced PUT, never two at once), and says in plain words how the saving is going.
//
// It does no input and output of its own: the page hands in getJson and putJson (api.js's functions, which take a path below the page's address), a clock
// (`now`) and a timer (`setTimeout`, optionally `clearTimeout`), so the self-test drives it without a server and without waiting. It never calls fetch.
//
//   const model = createModel({ getJson, putJson, rid, now, setTimeout });
//   await model.load();                                  // GET api/rec/<rid>/aoi
//   model.createArea({ points, tMs });                   // "Finish": the clicked corners (scene pixels) and the showing frame's time
//   model.edit((doc) => moveVertex(doc, id, t, 2, pt), { label: "Move a corner", merge: "drag" });
//   model.undo(); model.redo(); await model.flush();     // flush: resolves when everything is on the server (use it before a download or a request for numbers)
//   const off = model.subscribe((kind) => redraw());     // kind: "doc" | "selection" | "status" | "load" | "colors" | "conflict" | "notes"
//
// SAVING. Every change that alters the areas (not a color, not the selection) marks the document as changed (a counter, so that what the server answers is
// never compared with what was sent) and starts a timer of 400 ms; another change within that time restarts it. When it runs out ONE request is sent:
// PUT {revision, scene_px, areas} (the revision of the last answer, never null). While a request is out the next is not started; changes made meanwhile are sent
// by ONE request after it, with the newest revision. The status says what is going on: "idle" | "saving" | "saved" | "error" | "conflict", each with a
// short word (`short`) and a plain sentence (`text`).
//
// "SAVED SOMEWHERE ELSE" (409). Another window saved in between. The model then loads the newer areas (they become the document, the undo steps are dropped) and keeps
// MY areas aside as `yourChanges`; nothing is sent by itself. applyYourChanges() puts them back, combined with the newer ones area by area (aoi_geometry.mergeAreas),
// as ONE edit that undo can take back; dismissYourChanges() leaves them out. When the newer areas turn out to be exactly mine (an answer that was lost on the way) there is
// nothing to put back and the status is "saved".
//
// A refused change (more than 30 areas, a document over the size limit, ...) throws nothing: edit() answers {ok: false, message} with a plain sentence, applies
// nothing and leaves no undo step.
import {
  AoiRefusal, LIMITS, budgetOf, documentProblem, finishArea, firstUnusedColor, mergeAreas, newAreaId, readDocument, sameAreas,
  setColor as setColorIn, colorInfo, colorOf as colorIn, toWire,
} from "./aoi_geometry.js";

const TEXT = {
  idle: "Your areas are saved by themselves as you work.",
  saving: "Saving ...",
  saved: "All changes are saved.",
  conflict: ("The areas were changed somewhere else (maybe in another GazeWake window), so the newer version has been loaded. "
    + "Your own latest changes were kept aside: you can put them back or leave them out."),
  stale: ("This GazeWake window was closed or restarted, so the areas cannot be saved from this page any more. "
    + "Your changes stay in this tab until you close it; close it and open GazeWake again."),
  notLoaded: "The areas have not been loaded yet.",
};
const SHORT = { idle: "", saving: "Saving ...", saved: "Saved", error: "Could not save", conflict: "Saved elsewhere" };

/** An error as one plain clause without a closing full stop. */
const why = (err) => String((err && err.message) || "the server did not answer").trim().replace(/\.\s*$/, "");

export function createModel(opts = {}) {
  const { getJson, putJson, rid } = opts;
  if (typeof getJson !== "function" || typeof putJson !== "function") throw new TypeError("createModel needs getJson and putJson.");
  const now = typeof opts.now === "function" ? opts.now : () => Date.now();
  const setTimer = typeof opts.setTimeout === "function" ? opts.setTimeout : (fn, ms) => globalThis.setTimeout(fn, ms);
  const clearTimer = typeof opts.clearTimeout === "function" ? opts.clearTimeout : (typeof opts.setTimeout === "function" ? null : (h) => globalThis.clearTimeout(h));
  const random = typeof opts.random === "function" ? opts.random : Math.random;
  const debounceMs = opts.debounceMs ?? 400;
  const retryMs = opts.retryMs ?? 5000;
  const mergeMs = opts.mergeMs ?? 1500;
  const maxUndo = opts.maxUndo ?? 100;
  const colorStore = opts.colors && typeof opts.colors.load === "function" ? opts.colors : null;       // optional { load() -> {id: key} | null, save(map) }
  const path = `api/rec/${rid}/aoi`;

  let doc = null;                      // the document being worked on: {version, revision, scene_px, areas}; replaced, never changed in place
  let synced = [];                     // the areas as the server last confirmed them (the base for combining after "saved elsewhere")
  let limits = { ...LIMITS };
  let notes = [];
  let colors = {};
  let selectedId = null;
  let loaded = false, loading = false, loadError = null, destroyed = false;
  let stale = false;                   // the server no longer knows this page: nothing can be sent
  let blocked = false;                 // the server refused this document as it is (a 400): no automatic retry until something changes
  let editSeq = 0, savedSeq = 0;       // a counter of changes that alter the areas, and the value of it that the server has
  let inflight = null;
  let timerToken = 0, timerPending = false, timerHandle = null;
  let yourChanges = null;              // { areas, base, count }: my areas, put aside after "saved elsewhere"
  const undoStack = [];
  const redoStack = [];
  let status = { state: "idle", short: SHORT.idle, text: TEXT.idle, savedAt: null };
  const subs = new Set();

  function notify(kind) {
    for (const f of [...subs]) {
      try { f(kind); } catch (e) { queueMicrotask(() => { throw e; }); }                // a failing listener must not stop the model; the mistake still shows in the console
    }
  }

  function setStatus(state, text, extra = {}) {
    const next = { state, short: SHORT[state] ?? "", text: text ?? TEXT[state] ?? "", savedAt: state === "saved" ? now() : status.savedAt, ...extra };
    const same = next.state === status.state && next.text === status.text && next.stale === status.stale;
    status = next;
    if (!same) notify("status");
  }

  // ---- timers: a generation token cancels (a fake clock needs no clearTimeout)
  function cancelTimer() {
    timerToken++;
    timerPending = false;
    if (timerHandle !== null && clearTimer) clearTimer(timerHandle);
    timerHandle = null;
  }

  function schedule(ms, fn) {
    cancelTimer();
    const mine = timerToken;
    timerPending = true;
    timerHandle = setTimer(() => {
      if (mine !== timerToken || destroyed) return;
      timerPending = false;
      timerHandle = null;
      fn();
    }, ms);
  }

  const dirty = () => editSeq !== savedSeq;

  // ---- colors: a view setting of this page (the server keeps no color); optionally remembered through opts.colors
  function persistColors() {
    if (!colorStore || typeof colorStore.save !== "function") return;
    try { colorStore.save({ ...colors }); } catch (e) { /* the browser may refuse to remember: the colors then last until the page is reloaded */ }
  }

  function loadColors() {
    let stored = null;
    try { stored = colorStore ? colorStore.load() : null; } catch (e) { stored = null; }
    if (stored && typeof stored === "object") for (const [id, key] of Object.entries(stored)) if (colorInfo(key)) colors[id] = key;
  }

  /** Every area gets a color: its remembered one, else the first color not yet used by the areas before it. */
  function assignColors() {
    const seen = [];
    let changed = false;
    for (const a of doc.areas) {
      if (!colorInfo(colors[a.id])) {
        colors = { ...colors, [a.id]: firstUnusedColor(colors, seen) };
        changed = true;
      }
      seen.push(a.id);
    }
    if (changed) persistColors();
  }

  // ---- loading
  function readAnswer(d) {
    const document = readDocument(d);
    const lim = { ...LIMITS };
    if (d && d.limits && typeof d.limits === "object") for (const k of Object.keys(LIMITS)) if (Number.isFinite(d.limits[k])) lim[k] = d.limits[k];
    return { document, limits: lim, notes: Array.isArray(d.notes) ? d.notes.filter((s) => typeof s === "string") : [] };
  }

  /** The notes of the server's last answer (a damaged file that was set aside, areas drawn on a picture of another size); "notes" is told when they change. */
  function setNotes(next) {
    if (next.length === notes.length && next.every((s, i) => s === notes[i])) return;
    notes = next;
    notify("notes");
  }

  function fixSelection() {
    if (selectedId !== null && !doc.areas.some((a) => a.id === selectedId)) selectedId = null;
  }

  /** The newer document of the server becomes the document; the undo steps are dropped; nothing is waiting to be saved. */
  function adopt(fresh) {
    doc = fresh.document;
    synced = doc.areas;
    limits = fresh.limits;
    notes = fresh.notes;
    undoStack.length = 0;
    redoStack.length = 0;
    editSeq++;
    savedSeq = editSeq;
    blocked = false;
    assignColors();
    fixSelection();
  }

  /** Loads the areas. The first time (or after a failure) they simply become the document. With changes that are not saved yet they are treated as after "saved
   *  somewhere else": the newer areas become the document and mine are kept aside. -> true when the areas are loaded. */
  async function load() {
    if (destroyed) return false;
    loading = true;
    loadError = null;
    notify("load");
    let fresh;
    try {
      fresh = readAnswer(await getJson(path));
    } catch (err) {
      loading = false;
      loadError = `The areas could not be loaded: ${why(err)}.`;
      if (!loaded) setStatus("error", loadError);
      notify("load");
      return false;
    }
    loading = false;
    if (destroyed) return false;
    if (!loaded) loadColors();
    if (loaded && dirty() && !sameAreas(doc.areas, fresh.document.areas)) {
      keepAside(fresh);
    } else {
      adopt(fresh);
      loaded = true;
      stale = false;
      if (status.state !== "saved") setStatus("idle");
    }
    notify("load");
    notify("doc");
    return true;
  }

  /** My areas aside, the newer ones in place. */
  function keepAside(fresh) {
    const mine = doc.areas;
    const base = synced;
    const count = mine.filter((a) => !base.some((b) => sameAreas([a], [b]))).length + base.filter((b) => !mine.some((a) => a.id === b.id)).length;
    yourChanges = { areas: mine, base, count };
    adopt(fresh);
    setStatus("conflict");
    notify("conflict");
  }

  // ---- saving
  function changed() {
    editSeq++;
    blocked = false;
    if (stale) return;
    setStatus("saving");
    schedule(debounceMs, pump);
  }

  function scheduleRetry() {
    schedule(retryMs, pump);
  }

  async function pump() {
    if (inflight || destroyed || stale || blocked || !loaded || !dirty()) return;
    const seq = editSeq;
    const sentAreas = doc.areas;
    const body = toWire(doc);
    setStatus("saving");
    inflight = (async () => {
      try {
        const answer = await putJson(path, body);
        if (destroyed) return;
        const revision = Number.isInteger(answer && answer.revision) ? answer.revision : body.revision + 1;
        doc = { ...doc, revision };
        synced = sentAreas;
        savedSeq = seq;
        if (answer && Array.isArray(answer.areas) && editSeq === seq) {                // nothing changed meanwhile: what the server kept is the truth
          try {
            const back = readDocument({ areas: answer.areas, scene_px: doc.scene_px, revision });
            if (!sameAreas(back.areas, doc.areas)) { doc = { ...doc, areas: back.areas }; synced = back.areas; fixSelection(); notify("doc"); }
          } catch (e) { /* an answer this page cannot read: keep what is shown */ }
        }
        if (answer && answer.limits && typeof answer.limits === "object") for (const k of Object.keys(LIMITS)) if (Number.isFinite(answer.limits[k])) limits[k] = answer.limits[k];
        if (answer && Array.isArray(answer.notes)) setNotes(answer.notes.filter((s) => typeof s === "string"));       // (saved areas replace those that were drawn on another picture)
        if (!dirty()) setStatus("saved");
      } catch (err) {
        if (destroyed) return;
        const code = err && err.status;
        if (code === 409) {
          await resolveConflict();
        } else if (code === 404 || code === 403) {
          stale = true;
          setStatus("error", TEXT.stale, { stale: true });
        } else if (code === 400 || code === 413 || code === 422) {
          blocked = true;
          setStatus("error", `Your changes could not be saved: ${why(err)}.`);
        } else {
          setStatus("error", `Your changes could not be saved yet: ${why(err)}. GazeWake keeps trying.`);
          scheduleRetry();
        }
      }
    })();
    await inflight;
    inflight = null;
    if (!destroyed && !stale && !blocked && dirty() && status.state !== "error" && status.state !== "conflict" && !timerPending) await pump();
  }

  async function resolveConflict() {
    let fresh;
    try {
      fresh = readAnswer(await getJson(path));
    } catch (err) {
      setStatus("error", `Your changes could not be saved yet, and the newer areas could not be loaded: ${why(err)}. GazeWake keeps trying.`);
      scheduleRetry();
      return;
    }
    if (destroyed) return;
    if (sameAreas(doc.areas, fresh.document.areas)) {                                 // the earlier request did reach the file (only its answer was lost)
      doc = { ...doc, revision: fresh.document.revision };
      synced = fresh.document.areas;
      limits = fresh.limits;
      savedSeq = editSeq;
      setStatus("saved");
      return;
    }
    keepAside(fresh);
    notify("doc");
  }

  /** Resolves true when everything is on the server (the places that need the saved areas, a download or a request for numbers, wait for this first). */
  async function flush() {
    cancelTimer();
    for (let guard = 0; guard < 8; guard++) {
      if (inflight) { await inflight; continue; }
      if (!loaded || !dirty() || stale || blocked) break;
      await pump();
      if (status.state === "error" || status.state === "conflict") break;
    }
    return loaded && !dirty() && !inflight;
  }

  /** After "could not save": try again now. */
  function retry() {
    blocked = false;
    if (stale || destroyed) return Promise.resolve(false);
    if (!loaded) return load();
    cancelTimer();
    return pump().then(() => !dirty());
  }

  // ---- editing
  /** Applies a pure edit `fn(doc) -> new doc` (the functions of aoi_geometry.js). Options: label (what undo calls it), merge (a key: consecutive edits with the same key within
   *  1.5 s are ONE undo step, for a drag), select (the id to select afterwards). -> {ok: true, changed} or {ok: false, message, code}; a refused edit changes nothing. */
  function edit(fn, o = {}) {
    if (!loaded || !doc) return { ok: false, message: TEXT.notLoaded, code: "not_loaded" };
    let next;
    try {
      next = fn(doc);
    } catch (e) {
      if (e instanceof AoiRefusal) return { ok: false, message: e.message, code: e.code };
      throw e;
    }
    if (!next || next === doc) return { ok: true, changed: false };
    const problem = documentProblem(next, limits);
    if (problem) return { ok: false, message: problem, code: "invalid" };
    const t = now();
    const top = undoStack[undoStack.length - 1];
    if (o.merge != null && top && top.merge === o.merge && t - top.at < mergeMs) {
      top.at = t;
    } else {
      undoStack.push({ areas: doc.areas, selectedId, label: o.label || "", merge: o.merge ?? null, at: t });
      if (undoStack.length > maxUndo) undoStack.shift();
    }
    redoStack.length = 0;
    doc = { ...next, revision: doc.revision };
    if (o.select !== undefined) selectedId = o.select;
    fixSelection();
    changed();
    notify("doc");
    return { ok: true, changed: true };
  }

  function step(from, to) {
    if (!from.length || !loaded) return false;
    const entry = from.pop();
    to.push({ areas: doc.areas, selectedId, label: entry.label, merge: null, at: now() });
    doc = { ...doc, areas: entry.areas };
    selectedId = entry.selectedId;
    fixSelection();
    changed();
    notify("doc");
    return true;
  }

  const undo = () => step(undoStack, redoStack);
  const redo = () => step(redoStack, undoStack);

  function select(id) {
    const next = id != null && doc && doc.areas.some((a) => a.id === id) ? id : null;
    if (next === selectedId) return;
    selectedId = next;
    notify("selection");
  }

  /** "Finish": a new area from the clicked corners (scene pixels) with its first keyframe at tMs (pass roundMs of the showing frame's stamp). Makes the id, the default
   *  label and the next free color, selects the area. -> {ok, id} or {ok: false, message}. One undo step. */
  function createArea({ points, tMs, label } = {}) {
    if (!loaded) return { ok: false, message: TEXT.notLoaded, code: "not_loaded" };
    const ids = doc.areas.map((a) => a.id);
    const id = newAreaId(random, ids);
    const before = colors;
    colors = { ...colors, [id]: firstUnusedColor(colors, ids) };
    const r = edit((d) => finishArea(d, { id, label, t_ms: tMs, points }), { label: "Add an area", select: id });
    if (!r.ok) { colors = before; return r; }
    persistColors();
    notify("colors");
    return { ...r, id };
  }

  /** Sets an area's color (a view setting: not saved to the server, not an undo step). */
  function setColor(id, key) {
    if (!doc || !doc.areas.some((a) => a.id === id)) return { ok: false, message: "That area does not exist any more.", code: "unknown_area" };
    try {
      colors = setColorIn(colors, id, key);
    } catch (e) {
      if (e instanceof AoiRefusal) return { ok: false, message: e.message, code: e.code };
      throw e;
    }
    persistColors();
    notify("colors");
    return { ok: true };
  }

  const colorOf = (id) => colorIn(colors, id);

  // ---- after "saved somewhere else"
  /** Puts my aside-kept changes back, combined with the newer areas. One undoable edit; it is saved like any other. -> {ok, overridden, dropped, message?} */
  function applyYourChanges() {
    if (!yourChanges) return { ok: false, message: "There are no changes to put back.", code: "nothing" };
    const merged = mergeAreas(yourChanges.base, yourChanges.areas, doc.areas, limits.areas);
    if (sameAreas(merged.areas, doc.areas)) {
      yourChanges = null;
      notify("conflict");
      return { ok: true, overridden: merged.overridden, dropped: merged.dropped, changed: false };
    }
    const r = edit((d) => ({ ...d, areas: merged.areas }), { label: "Put my changes back" });
    if (r.ok) { yourChanges = null; notify("conflict"); }
    return { ...r, overridden: merged.overridden, dropped: merged.dropped };
  }

  /** Leaves my aside-kept changes out. */
  function dismissYourChanges() {
    if (!yourChanges) return;
    yourChanges = null;
    if (status.state === "conflict") setStatus(dirty() ? "saving" : "saved");
    notify("conflict");
  }

  function destroy() {
    destroyed = true;
    cancelTimer();
    subs.clear();
  }

  const model = {
    load, edit, undo, redo, select, createArea, setColor, colorOf, flush, retry, applyYourChanges, dismissYourChanges, destroy,
    /** Calls fn(kind) after every change; kind: "doc" | "selection" | "status" | "load" | "colors" | "conflict" | "notes". -> a function that stops it. */
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
    newAreaId: () => newAreaId(random, doc ? doc.areas.map((a) => a.id) : []),
    /** How much of the space for areas is used: {bytes, limit, fraction, over, sentence}. */
    usage: () => (doc ? budgetOf(doc, limits) : null),
    get doc() { return doc; },
    get areas() { return doc ? doc.areas : []; },
    get revision() { return doc ? doc.revision : null; },
    get scenePx() { return doc ? doc.scene_px : null; },
    get loaded() { return loaded; },
    get loading() { return loading; },
    get loadError() { return loadError; },
    get selectedId() { return selectedId; },
    get selected() { return doc && selectedId !== null ? doc.areas.find((a) => a.id === selectedId) || null : null; },
    get status() { return status; },
    get notes() { return notes; },
    get limits() { return limits; },
    get colors() { return colors; },
    get yourChanges() { return yourChanges; },
    get dirty() { return loaded && dirty(); },
    get stale() { return stale; },
    get canUndo() { return undoStack.length > 0; },
    get canRedo() { return redoStack.length > 0; },
    get undoLabel() { return undoStack.length ? undoStack[undoStack.length - 1].label : ""; },
    get redoLabel() { return redoStack.length ? redoStack[redoStack.length - 1].label : ""; },
    /** Everything the page needs to draw itself, as plain values. */
    state() {
      return {
        loaded, loading, loadError, revision: doc ? doc.revision : null, areas: doc ? doc.areas : [], selectedId, status, notes, limits, yourChanges, stale,
        dirty: loaded && dirty(), canUndo: undoStack.length > 0, canRedo: redoStack.length > 0,
      };
    },
  };
  return model;
}
