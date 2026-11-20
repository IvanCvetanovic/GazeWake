// The "Alignment" tab of the analysis drawer (docs/FEATURES_SPEC.md section 3): shift a source whose clock is only known to about a minute.
//
//   mount(host, ctx) -> { resize(), destroy(), onShow(), onHide() }
//
// One row per source the server offers (api/rec/<rid>/alignment): the current shift, four nudge buttons, a number field and "Reset". A change is
// sent at once with the revision of the shifts the page knows; while a save is running, further changes are collected and sent in one go afterwards,
// so quick clicks never conflict with themselves. After a save the page asks the server for the session again, puts the new walk window into
// ctx.session IN PLACE (the map and the tracks hold that object) and then says 'data:reload' {tracks, route} on the bus: main.js fetches the shifted
// data and the panels redraw on 'data:reloaded'. The tab says "Saved" only when that event has come (after 10 s without it: "saved, but reload the
// page"), and the next save starts only after it, so reloads never cross. A 409 (somebody else saved) loads the shifts again and says so.
// A SUGGESTION from the clap search (js/clap_sync.js, docs/FEATURES_SPEC.md) arrives through suggestShift() and waits in MODULE state, so that it exists even before this
// tab has been opened. It shows as a row inside the row of its source ("Use this" / "Dismiss") and is drawn again after every buildRows, onShow and 409. Nothing is saved
// until the person presses "Use this": that sends the ABSOLUTE shift with the revision this tab holds, through the same change() and save() as every other change, so
// that this tab stays the only writer. The suggestion is dropped by "Use this", by "Dismiss", when the saved shifts change (another revision; the status line says so) and when
// the tab is destroyed; if the save that "Use this" started is refused because somebody else saved first (409), the suggestion is given back for the new revision. A new
// hand-over is scrolled into view and gets the focus once, when the tab is on screen.
// The eye tracker is never offered: its video, gaze and events are one clock.
// The state line sticks to the top of the tab (a row far down is used while it stays in view), a success is also said on the bottom status line, and a
// row whose shift is not saved yet (a save is running, or it failed) says so instead of showing the shift as if it were kept.

import { isStale } from "./api.js";

const STYLE_URL = new URL("../css/alignment.css", import.meta.url).href;
export const MAX_SHIFT = 3600;
export const NUDGES = [-10, -1, 1, 10];
const RELOAD_WAIT_MS = 10000;                       // how long to wait for the shifted data before saying that the page must be reloaded

const EXPLAIN_1 = "Use this only when you know a clock is off, for example from a clap or another event you can see in both. Your shifts are saved with the recording "
  + "and used in the numbers and exports. They are guesses until confirmed.";
const EXPLAIN_2 = "A shift of +5 s moves a signal 5 seconds later on the timeline; -5 s moves it earlier. The eye tracker, its video, the gaze point and its events "
  + "share one clock and cannot be shifted.";

// ---------------------------------------------------------------- pure helpers (tested on their own)

/** Seconds rounded to whole milliseconds (so that 0.1 + 0.2 never shows as 0.30000000000000004); -0 becomes 0. */
export function roundShift(x) {
  const r = Math.round(x * 1000) / 1000;
  return r === 0 ? 0 : r;
}

/** "+12 s", "-1.5 s", "no shift". */
export function fmtShift(x) {
  const r = roundShift(x);
  if (!Number.isFinite(r) || r === 0) return "no shift";
  return `${r > 0 ? "+" : "-"}${Math.abs(r)} s`;
}

/** The shifts after changing one source to `seconds`; a shift of 0 removes the entry. -> a new object. */
export function withShift(offsets, source, seconds) {
  const next = { ...offsets };
  const r = roundShift(seconds);
  if (r === 0) delete next[source]; else next[source] = r;
  return next;
}

export function sameShifts(a, b) {
  const ka = Object.keys(a), kb = Object.keys(b);
  return ka.length === kb.length && ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && roundShift(a[k]) === roundShift(b[k]));
}

/** What a number field holds: {value} or {message} (plain words). An empty field is NOT zero. */
export function readField(input) {
  const text = input.value.trim();
  if (input.validity && input.validity.badInput) return { message: "That is not a number. Type the shift in seconds, for example 12 or -3.5." };
  if (text === "") return { message: "Type a number of seconds first, for example 12 or -3.5." };
  const x = Number(text);
  if (!Number.isFinite(x)) return { message: "That is not a number. Type the shift in seconds, for example 12 or -3.5." };
  if (Math.abs(x) > MAX_SHIFT) return { message: `A shift can be at most ${MAX_SHIFT} seconds (one hour) either way.` };
  return { value: roundShift(x) };
}

/** "3 signals", "the map route and 1 signal": what a row moves. */
export function countText(s) {
  const n = `${s.tracks} signal${s.tracks === 1 ? "" : "s"}`;
  if (s.source !== "route") return n;
  return s.tracks ? `the map route and ${n}` : "the map route";
}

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

// ---------------------------------------------------------------- a suggestion from the clap search (module state)

const SUGGEST_STYLE_URL = new URL("../css/motion_match.css", import.meta.url).href;
export const SUGGEST_TEXT = {
  lead: "Suggested by the clap search:",
  saved: (x) => `Saved now: ${fmtShift(x)}. Using the suggestion replaces the saved shift; it is not added to it.`,
  nothingSaved: "Nothing is saved for this source yet.",
  how: (confidence, resolution) => `How clear: ${confidence}.${resolution ? ` The method can only tell times apart to about ${resolution} s.` : ""}`
    + " The offset between the sound and the picture has not been measured, and this search has only been tried on made-up files."
    + " If these are the same claps it may line the source up. Look at the lines afterwards and shift back if they do not fit.",
  use: "Use this",
  dismiss: "Dismiss",
  removed: "The suggestion was removed because the saved shifts changed. Run the clap search again if you still want it.",
  again: "Your last change was not saved. The suggestion is back in its row: press Use this to try again.",
};
let pending = null;                                 // {rid, source, shift, confidence, resolution, revision} or null
let serial = 0;                                     // counts the hand-overs, so that a suggestion handed over again is brought into view again
const listeners = new Set();                        // the mounted tabs (each draws the suggestion again when it changes)

function notifyTabs() {
  for (const draw of [...listeners]) {
    try { draw(); } catch (e) { /* a tab that is going away must not stop the others */ }
  }
}

/**
 * The clap search hands a suggestion over: {rid, source, shift (seconds, the ABSOLUTE shift for that source), confidence ("clear" | "unclear"), resolution (seconds, optional),
 * revision (the alignment revision the shift was worked out under, or null)}. Returns true when it was taken. It only STORES the suggestion; the Alignment tab shows it and the
 * person's click on "Use this" is the only way it becomes a saved shift.
 */
export function suggestShift(s) {
  const ok = s && typeof s === "object" && typeof s.rid === "string" && typeof s.source === "string" && s.source.trim() !== "" && Number.isFinite(s.shift)
    && Math.abs(s.shift) <= MAX_SHIFT && (s.confidence === "clear" || s.confidence === "unclear")
    && (s.revision === null || s.revision === undefined || (Number.isInteger(s.revision) && s.revision >= 0))
    && (s.resolution === undefined || s.resolution === null || (Number.isFinite(s.resolution) && s.resolution >= 0));
  if (!ok) return false;
  pending = {
    rid: s.rid, source: s.source, shift: roundShift(s.shift), confidence: s.confidence, resolution: Number.isFinite(s.resolution) ? s.resolution : null,
    revision: Number.isInteger(s.revision) ? s.revision : null,
  };
  serial += 1;
  notifyTabs();
  return true;
}

/** A copy of the suggestion that waits (for the self-test and for the Clap tab), or null. */
export function pendingSuggestion() {
  return pending ? { ...pending } : null;
}

/** Drops the waiting suggestion (nothing else happens). */
export function clearSuggestion() {
  if (!pending) return;
  pending = null;
  notifyTabs();
}

function ensureSuggestStyle() {
  const have = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === SUGGEST_STYLE_URL);
  if (!have) {
    const link = el("link");
    link.rel = "stylesheet";
    link.href = SUGGEST_STYLE_URL;
    document.head.appendChild(link);
  }
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx) {
  ensureStyleLink();
  const rid = ctx.session.rid;
  const path = `api/rec/${rid}/alignment`;
  const known = ctx.session.alignment || { revision: 0, offsets_s: {} };
  let revision = known.revision || 0;                 // the revision of the shifts file the page last saw
  let saved = { ...(known.offsets_s || {}) };         // what the server holds
  let wanted = { ...saved };                          // what the person has asked for (shown at once)
  let sources = null;                                 // [{source, label, tracks, note}] once loaded
  let pageRevision = revision;                        // the revision of the data the panels show
  let saving = false, again = false, destroyed = false, retryWith = null;      // retryWith: what "Try again" does ("save" | "load"), null = nothing helps
  let pendingReload = null;                           // ends the wait for 'data:reloaded' (destroy)
  let lastUsed = null;                                // the suggestion that "Use this" is saving right now (given back if the save is refused because the shifts changed meanwhile)
  let shownKey = "";                                  // which hand-over was last brought into view (a redraw of the same one does not scroll or move the focus again)
  let dropNote = "";                                  // a sentence to add to the next status line: a suggestion was removed
  const rows = new Map();                             // source -> {row, current, input, error, buttons}

  const root = el("section", "al");
  root.setAttribute("aria-label", "Shift a signal in time");
  const intro = el("div", "al-intro");
  intro.append(el("p", "", EXPLAIN_1), el("p", "", EXPLAIN_2));
  const status = el("p", "al-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const retry = el("button", "al-retry", "Try again");
  retry.type = "button";
  retry.hidden = true;
  const statusBox = el("div", "al-statusbox");
  statusBox.append(status, retry);
  const list = el("ul", "al-list");
  root.append(intro, statusBox, list);
  host.append(root);

  const say = (level, text) => ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));

  /** The sentence, with the one about a removed suggestion after it when a suggestion was removed since the last status line. */
  function withNote(text) {
    const out = dropNote ? `${text} ${dropNote}` : text;
    dropNote = "";
    return out;
  }

  function setStatus(state, text) {
    if (destroyed) return;
    status.dataset.state = state;
    status.textContent = text;
    retry.hidden = state !== "error" || retryWith === null;                  // asking again is offered only when it can help
  }

  // ---- rows
  function buildRows() {
    list.textContent = "";
    rows.clear();
    if (!sources.length) {
      list.append(el("li", "al-none", "This recording has no signal that can be shifted: the eye tracker's own clock is the reference for everything else."));
      return;
    }
    for (const s of sources) {
      const row = el("li", "al-row");
      row.dataset.source = s.source;
      const head = el("div", "al-head");
      head.append(el("h3", "al-label", s.label), el("span", "al-count", countText(s)));
      const note = el("p", "al-note", s.note ? `Time alignment: ${s.note}` : "");
      const current = el("p", "al-current");
      const group = el("div", "al-nudges");
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", `Move ${s.label} in time`);
      const buttons = [];
      for (const d of NUDGES) {
        const b = el("button", "al-nudge", `${d > 0 ? "+" : "-"}${Math.abs(d)} s`);
        b.type = "button";
        b.dataset.delta = String(d);
        b.setAttribute("aria-label", `${b.textContent}, ${s.label}`);       // starts with the visible text ("+10 s"), so that voice control and screen readers find it
        b.title = `Move ${s.label} ${d > 0 ? "later" : "earlier"} by ${Math.abs(d)} second${Math.abs(d) === 1 ? "" : "s"}`;       // read out as the description of the button
        b.addEventListener("click", () => change(s.source, (wanted[s.source] || 0) + d));
        buttons.push(b);
        group.append(b);
      }
      const form = el("div", "al-form");
      const id = `al-in-${rid}-${rows.size}`;
      const label = el("label", "al-field-label", "Shift in seconds");
      label.htmlFor = id;
      const input = el("input", "al-input");
      input.type = "number";
      input.id = id;
      input.step = "any";
      input.min = String(-MAX_SHIFT);
      input.max = String(MAX_SHIFT);
      input.inputMode = "decimal";
      input.setAttribute("aria-describedby", `${id}-hint`);
      const hint = el("span", "al-hint", `-${MAX_SHIFT} to ${MAX_SHIFT}; press Enter to apply`);
      hint.id = `${id}-hint`;
      const set = el("button", "al-set", "Set");
      set.type = "button";
      set.setAttribute("aria-label", `Set the shift of ${s.label}`);
      const reset = el("button", "al-reset", "Reset");
      reset.type = "button";
      reset.setAttribute("aria-label", `Reset the shift of ${s.label} to none`);
      form.append(label, input, set, reset, hint);
      const error = el("p", "al-error");
      error.setAttribute("role", "alert");
      error.hidden = true;
      const apply = () => {
        const r = readField(input);
        if ("message" in r) { showError(s.source, r.message); return; }
        change(s.source, r.value);
      };
      input.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); apply(); return; }
        if (ev.key !== "Escape" || ev.ctrlKey || ev.altKey || ev.metaKey || ev.shiftKey) return;
        // The first Escape leaves the field: what was typed and not applied is dropped (the field shows the shift again) and the focus goes to the
        // tab, still inside the drawer; the next Escape closes the drawer. (The drawer ignores a key that has been used up here.)
        ev.preventDefault();
        showError(s.source, "");
        const now = wanted[s.source] || 0;
        input.value = now === 0 ? "" : String(now);
        const tab = host.getAttribute("aria-labelledby") ? document.getElementById(host.getAttribute("aria-labelledby")) : null;
        if (tab) tab.focus({ preventScroll: true });
        else { root.tabIndex = -1; root.focus({ preventScroll: true }); }
      });
      input.addEventListener("input", () => showError(s.source, ""));
      set.addEventListener("click", apply);
      reset.addEventListener("click", () => change(s.source, 0));
      row.append(head, note, current, group, form, error);
      list.append(row);
      rows.set(s.source, { row, current, input, error, buttons });
    }
    renderValues();
    renderSuggestion();
  }

  // ---- the suggestion row (drawn again after every buildRows, onShow and 409; it exists only while a suggestion for a source of this recording waits)
  function renderSuggestion() {
    for (const r of rows.values()) {
      const old = r.row.querySelector(".al-suggest");
      if (old) old.remove();
    }
    if (!pending) shownKey = "";
    if (destroyed || !pending || pending.rid !== rid) return;
    const r = rows.get(pending.source);
    if (!r) return;
    ensureSuggestStyle();
    const label = r.row.querySelector(".al-label").textContent;
    const box = el("div", "al-suggest");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", `Suggested shift for ${label}`);
    box.dataset.source = pending.source;
    const now = saved[pending.source] || 0;
    const text = el("p", "al-suggest-text", `${SUGGEST_TEXT.lead} ${fmtShift(pending.shift)}.`);
    const detail = el("p", "al-suggest-detail", `${now === 0 ? SUGGEST_TEXT.nothingSaved : SUGGEST_TEXT.saved(now)} ${SUGGEST_TEXT.how(pending.confidence, pending.resolution)}`);
    const buttons = el("div", "al-suggest-buttons");
    const use = el("button", "al-suggest-use", SUGGEST_TEXT.use);
    use.type = "button";
    use.setAttribute("aria-label", `${SUGGEST_TEXT.use}: set the shift of ${label} to ${fmtShift(pending.shift)}`);
    const dismiss = el("button", "al-suggest-dismiss", SUGGEST_TEXT.dismiss);
    dismiss.type = "button";
    dismiss.setAttribute("aria-label", `${SUGGEST_TEXT.dismiss} the suggestion for ${label}`);
    use.addEventListener("click", () => {
      const p = pending;
      if (!p || p.rid !== rid || !rows.has(p.source)) return;
      pending = null;                                                       // first: a second click (or a second tab) finds nothing to use
      lastUsed = p;
      notifyTabs();
      const field = rows.get(p.source);
      if (field) field.input.focus({ preventScroll: true });                // (the button is gone: the focus must not fall to the page)
      change(p.source, p.shift);                                            // the one and only way a suggestion is saved: the tab's own change() and save()
    });
    dismiss.addEventListener("click", () => {
      const field = rows.get(pending ? pending.source : "");
      pending = null;
      notifyTabs();
      if (field) field.input.focus({ preventScroll: true });
    });
    buttons.append(use, dismiss);
    box.append(text, detail, buttons);
    r.current.after(box);
    // A new hand-over is brought into view and given the focus ONCE (with several sources the row can lie below the visible part of the drawer, and a keyboard user would
    // otherwise need many Tab presses to reach "Use this"). Only when the tab is on screen: a hidden tab has nothing to scroll, and the next draw does it.
    const key = `${serial}|${pending.rid}|${pending.source}|${pending.shift}`;
    if (key !== shownKey && root.isConnected && root.getClientRects().length > 0) {
      shownKey = key;
      box.tabIndex = -1;
      box.scrollIntoView({ block: "nearest" });
      box.focus({ preventScroll: true });
    }
  }

  function showError(source, text) {
    const r = rows.get(source);
    if (!r) return;
    r.error.textContent = text;
    r.error.hidden = !text;
    r.input.setAttribute("aria-invalid", text ? "true" : "false");
  }

  function renderValues() {
    for (const [source, r] of rows) {
      const x = wanted[source] || 0;
      // A shift the server has not confirmed (a save is running, or it failed) is shown as asked for but says so: it is not kept yet.
      const unsaved = roundShift(x) !== roundShift(saved[source] || 0);
      const text = x === 0 ? "No shift" : `Shift: ${fmtShift(x)} (moved ${x > 0 ? "later" : "earlier"} on the timeline)`;
      r.current.textContent = unsaved ? `${text} - not saved yet` : text;
      r.row.dataset.shifted = x === 0 ? "false" : "true";
      r.row.dataset.unsaved = unsaved ? "true" : "false";
      if (document.activeElement !== r.input) r.input.value = x === 0 ? "" : String(x);
    }
  }

  // ---- changing and saving
  function change(source, seconds) {
    if (!rows.has(source) || destroyed) return;
    const x = roundShift(seconds);
    if (!Number.isFinite(x) || Math.abs(x) > MAX_SHIFT) { showError(source, `A shift can be at most ${MAX_SHIFT} seconds (one hour) either way.`); return; }
    showError(source, "");
    wanted = withShift(wanted, source, x);
    const r = rows.get(source);
    r.input.value = x === 0 ? "" : String(x);
    renderValues();
    save();
  }

  /** The session JSON again: the walk window follows the route, so it moves in place; the notes and the alignment record follow. */
  async function refreshSession() {
    const fresh = await ctx.api.getJson(`api/rec/${rid}/session`);
    const s = ctx.session;
    if (fresh.walk && s.walk) { s.walk.start_ms = fresh.walk.start_ms; s.walk.end_ms = fresh.walk.end_ms; } else s.walk = fresh.walk || null;
    if (fresh.alignment) { s.alignment = fresh.alignment; pageRevision = fresh.alignment.revision; }
    if (Array.isArray(fresh.notes) && Array.isArray(s.notes)) s.notes.splice(0, s.notes.length, ...fresh.notes);
  }

  /**
   * Asks the shell for the shifted tracks and route and waits until they have arrived ('data:reloaded'). -> true when they did, false after
   * RELOAD_WAIT_MS (main.js only posts a status message when its fetch fails; it sends no 'data:reloaded' then). One reload at a time: the next
   * save starts only after this one, so a late answer to the first can never overwrite the data of the second.
   */
  async function reloadPanels() {
    try { await refreshSession(); } catch (e) {
      say("warn", "The shifts are saved, but the page could not refresh the walk band. Reload this page to see it.");
    }
    if (destroyed) return false;
    return new Promise((resolve) => {
      const done = (ok) => { clearTimeout(timer); ctx.bus.removeEventListener("data:reloaded", on); pendingReload = null; resolve(ok); };
      pendingReload = done;
      const on = () => done(true);
      const timer = setTimeout(() => done(false), RELOAD_WAIT_MS);
      ctx.bus.addEventListener("data:reloaded", on);
      ctx.bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true, route: true } }));
    });
  }

  function staleData() {
    const text = "The shifts are saved, but the signals and the map could not be loaded again. Reload this page to see them.";
    setStatus("stale", text);
    say("warn", text);
  }

  function take(doc) {
    revision = doc.revision;
    saved = { ...doc.offsets_s };
    if (pending && pending.rid === rid && pending.revision !== null && pending.revision !== revision) { pending = null; dropNote = SUGGEST_TEXT.removed; notifyTabs(); }       // the shifts changed since it was worked out
    if (Array.isArray(doc.sources)) {
      const same = sources && JSON.stringify(sources.map((s) => [s.source, s.label, s.tracks, s.note])) === JSON.stringify(doc.sources.map((s) => [s.source, s.label, s.tracks, s.note]));
      sources = doc.sources;
      if (!same) buildRows();
    }
  }

  async function save() {
    if (saving) { again = true; return; }
    saving = true;
    try {
      do {
        again = false;
        if (sameShifts(wanted, saved)) break;
        retryWith = null;
        setStatus("saving", "Saving ...");
        try {
          const doc = await ctx.api.putJson(path, { revision, offsets_s: wanted });
          if (destroyed) return;
          take(doc);
          lastUsed = null;                                                    // saved: nothing to give back
          renderValues();                                                     // the rows that the server now holds lose their "not saved yet"
          const arrived = await reloadPanels();
          if (destroyed) return;
          if (!again) {
            if (arrived) {
              const text = withNote("Saved. The signals and the map now use the shifted times.");
              setStatus("saved", text);
              say("info", text);                                              // also on the status line at the bottom: this tab may be scrolled
            } else staleData();
          }
        } catch (e) {
          if (destroyed) return;
          again = false;
          if (e && e.status === 409) await conflict(); else {
            retryWith = isStale(e) ? null : "save";                           // a page whose GazeWake was closed cannot be helped by trying again
            const text = e && e.message ? e.message : "The shifts could not be saved.";
            setStatus("error", `Not saved. ${text}`);
            say("warn", `The shifts were not saved. ${text}`);
            renderValues();                                                   // the rows that were not saved say so
          }
        }
      } while (again && !destroyed);
    } finally {
      saving = false;
    }
  }

  async function conflict() {
    let giveBack = false;
    try {
      const doc = await ctx.api.getJson(path);
      if (destroyed) return;
      wanted = { ...doc.offsets_s };
      take(doc);
      if (lastUsed && rows.has(lastUsed.source)) {                            // the refused change was a suggestion that "Use this" had taken: it is given back, worked out for the shifts now saved
        pending = { ...lastUsed, revision };
        giveBack = true;
        notifyTabs();
      }
      lastUsed = null;
      renderValues();
      renderSuggestion();
      await reloadPanels();
    } catch (e) {
      wanted = { ...saved };                          // the newer shifts could not be fetched: at least do not show a change that was refused
      renderValues();
    }
    const base = "The shifts were changed somewhere else in the meantime, so they were loaded again. Your last change was not saved: please make it again.";
    const text = withNote(giveBack ? `The shifts were changed somewhere else in the meantime, so they were loaded again. ${SUGGEST_TEXT.again}` : base);
    setStatus("conflict", text);
    say("warn", text);
  }

  retry.addEventListener("click", () => { if (retryWith === "save") save(); else if (retryWith === "load") load(true); });

  // ---- start
  async function load(first) {
    if (first) setStatus("loading", "Loading the shifts ...");
    try {
      const doc = await ctx.api.getJson(path);
      if (destroyed) return;
      if (!saving) wanted = { ...doc.offsets_s };
      take(doc);
      if (!sources) buildRows();
      renderValues();
      if (doc.revision !== pageRevision) await reloadPanels();                // another window saved: the data on this page are older than the file
      if (first || status.dataset.state === "loading" || dropNote) setStatus("idle", withNote(Object.keys(saved).length ? "These shifts are saved for this recording." : "No shifts yet."));
    } catch (e) {
      if (destroyed) return;
      retryWith = isStale(e) ? null : "load";                                 // "Try again" asks for the shifts again (it used to do nothing here)
      setStatus("error", `The shifts could not be loaded. ${e && e.message ? e.message : ""}`.trim());
      if (!sources) { sources = []; buildRows(); }
    }
  }
  load(true);
  listeners.add(renderSuggestion);

  return {
    resize() { /* the layout is fluid */ },
    onShow() { renderSuggestion(); if (!saving && sources) load(false); },
    onHide() { /* nothing to stop */ },
    destroy() {
      destroyed = true;
      listeners.delete(renderSuggestion);
      if (pending && pending.rid === rid) pending = null;                   // module state outlives the viewer: a suggestion for this recording must not appear in the next one
      if (pendingReload) pendingReload(false);
      root.remove();
    },
    /** For the self-test: the state, read only. */
    state() { return { revision, saved: { ...saved }, wanted: { ...wanted }, saving, status: status.dataset.state || "", statusText: status.textContent, sources: sources ? sources.map((s) => s.source) : null }; },
  };
}
