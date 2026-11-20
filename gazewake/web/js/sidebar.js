// The collapsible side panel: which signal tracks to show, the alignment notes, a jump to the hottest minute, the keyboard help
// and the status messages of all parts.

import { prefs } from "./api.js";
import { unitLabel } from "./units.js";
import { WALK_OUTSIDE_NOTE, walkOutside } from "./walk.js";

const HEART = /heart|pulse|(^|[_.\s-])hr([_.\s-]|$)/i;
const TEMPERATURE = /temp/i;
const OUTDOOR = /air|ambient|atmo|weather|station|outdoor/i;        // as opposed to the skin temperature of the wristband
const MAX_MESSAGES = 6;

const text = (t) => `${t.id} ${t.label}`;

/** The temperature track used for the "hottest minute": the first one that measures the air (any temperature track when none says so). */
export function findTemperature(tracks) {
  const candidates = tracks.filter((t) => TEMPERATURE.test(text(t)));
  return candidates.find((t) => OUTDOOR.test(`${text(t)} ${t.group}`)) || candidates[0] || null;
}

/** Default selection: heart rate and air temperature when present, else the first four tracks (never a restricted one: see Track.restricted in gazewake/session.py). */
export function defaultVisible(tracks) {
  const list = tracks.filter((t) => !t.restricted);                 // a restricted track (personal numbers made from a face recording, say) is never ticked by the page itself, whatever else there is
  const heart = list.find((t) => HEART.test(text(t)));
  const temp = findTemperature(list);
  const picked = list.filter((t) => t === heart || t === temp);
  return (picked.length ? picked : list.slice(0, 4)).map((t) => t.id);
}

/** The ids to show when the page opens: the remembered choice (track ids only, valid for this recording) or the default. */
export function initialVisible(tracks) {
  const stored = prefs.get("tracks", null);
  if (Array.isArray(stored) && stored.every((x) => typeof x === "string")) {
    if (stored.length === 0) return [];
    const valid = tracks.filter((t) => !t.restricted && stored.includes(t.id)).map((t) => t.id);          // (a restricted line is never ticked by the page: a tick remembered from another recording does not count, and the ids of the face lines are the same in every recording)
    if (valid.length) return valid;
  }
  return defaultVisible(tracks);
}

/**
 * The hottest step of a track inside the walk (or the whole recording): the first step with the largest value among the steps that
 * overlap [walk.start_ms, walk.end_ms) ∩ [0, duration). A step that starts exactly when the walk ends does not overlap it (the server's numbers
 * count a step or a sample only when it starts before the end of the stretch). -> {index, value, start_ms, end_ms} or null when there is no usable value.
 */
export function hottestStep(data, dtMs, walk, duration, skip = null) {
  const lo = Math.max(0, walk ? walk.start_ms : 0);
  const hi = Math.min(duration, walk ? walk.end_ms : duration);
  let best = null;
  for (let i = 0; i < data.v.length; i++) {
    const v = data.v[i];
    if (!Number.isFinite(v)) continue;
    const s = data.t_ms[i];
    if (skip && skip(s)) continue;                           // e.g. minutes in which the air sensor was still warming up: its temperature is not yet the air's
    const e = s + (dtMs || 0);
    if (s >= hi || (dtMs ? e <= lo : s < lo)) continue;
    if (best === null || v > best.value) best = { index: i, value: v, start_ms: Math.max(s, lo), end_ms: Math.min(e, hi) };
  }
  return best;
}

// ---- when the analysis drawer folds the side panel away
// The page is a grid of the side panel (css/app.css --sb-w: 300 px), the main column (video, map, signals, playback bar) and the drawer
// (css/analysis.css --an-w: clamp(360px, 36vw, 540px)). What matters is the width LEFT for the main column when both are open. With the old rule
// "fold below a 1500 px window" that width was 913 px at 1499 px (panel already folded) but only 660 px at exactly 1500 px (panel open): the video,
// the map and the signals were cramped just where the panel came back. So the rule looks at the main column itself: it must keep MIN_MAIN_PX.
export const SIDEBAR_OPEN_PX = 300;
export const MIN_MAIN_PX = 740;
/** The drawer's width in a window of this width (the same clamp as css/analysis.css). */
export const drawerWidthFor = (windowWidth) => Math.min(540, Math.max(360, 0.36 * windowWidth));
/** The width left for the main column when the side panel and the drawer are both open. */
export const mainWidthWithBoth = (windowWidth) => windowWidth - SIDEBAR_OPEN_PX - drawerWidthFor(windowWidth);
/** True when the side panel has to fold away to leave the main column its room while the drawer is open. */
export const shouldFold = (windowWidth) => mainWidthWithBoth(windowWidth) < MIN_MAIN_PX;

const CHEVRON = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false"><path d="M10 3L5 8l5 5" fill="none" stroke="currentColor" stroke-width="2"/></svg>';

const TEMPLATE = `
<div class="sb-bar">
  <button type="button" class="sb-toggle" aria-expanded="true" aria-controls="sb-body" aria-label="Hide the side panel" title="Hide or show the side panel">${CHEVRON}</button>
  <h2 class="sb-title">GazeWake</h2>
</div>
<div class="sb-body" id="sb-body">
  <p class="sb-rec"><strong class="sb-label"></strong><br><span class="sb-when"></span></p>
  <section class="sb-section">
    <h3>Signals</h3>
    <p class="sb-help-text">Tick what you want to see under the video. Point at a name to read how well it lines up in time.</p>
    <div class="sb-groups"></div>
    <button type="button" class="sb-hot">Jump to the hottest minute</button>
  </section>
  <section class="sb-section sb-more" hidden>
    <h3>Analysis</h3>
    <button type="button" class="sb-analysis" aria-controls="analysis" aria-expanded="false" hidden>Open the analysis tools (M)</button>
    <a class="sb-compare" href="compare" hidden>Compare all walks</a>
  </section>
  <section class="sb-section">
    <h3>About the alignment</h3>
    <ul class="sb-notes"></ul>
  </section>
  <section class="sb-section">
    <h3>Keyboard</h3>
    <dl class="sb-keys">
      <dt>Space</dt><dd>play or pause</dd>
      <dt>M</dt><dd>open or close the analysis panel</dd>
      <dt>← →</dt><dd>one frame back or forward</dd>
      <dt>Shift + ← →</dt><dd>one second back or forward</dd>
      <dt>↑ ↓</dt><dd>playback speed</dd>
      <dt>Home End</dt><dd>start or end</dd>
      <dt>G</dt><dd>show or hide the gaze point</dd>
      <dt>S</dt><dd>sound on or off (the video is silent until you turn it on)</dd>
      <dt>A</dt><dd>add an annotation here</dd>
      <dt>1 … 9</dt><dd>label the selected annotation</dd>
      <dt>Delete</dt><dd>remove the selected annotation</dd>
    </dl>
  </section>
  <section class="sb-section">
    <h3>Messages</h3>
    <ul class="sb-status" role="log" aria-live="polite"><li class="level-info">Nothing to report.</li></ul>
  </section>
</div>`;

export function mount(host, ctx) {
  const { session, clock, bus, data, fmt } = ctx;
  host.innerHTML = TEMPLATE;
  const $ = (sel) => host.querySelector(sel);
  const toggle = $(".sb-toggle");
  const groupsBox = $(".sb-groups");
  const hot = $(".sb-hot");
  const more = $(".sb-more"), analysisButton = $(".sb-analysis"), compareLink = $(".sb-compare");
  if (ctx.analysis && ctx.analysis.count) { analysisButton.hidden = false; analysisButton.addEventListener("click", () => ctx.analysis.toggle()); }
  if ((session.features || []).includes("compare")) { compareLink.hidden = false; compareLink.href = `compare?rid=${encodeURIComponent(session.rid)}`; }          // the page's way back leads to this recording
  more.hidden = analysisButton.hidden && compareLink.hidden;
  const status = $(".sb-status");

  $(".sb-label").textContent = session.label;
  $(".sb-when").textContent = `${fmt.date(0)}, starts ${fmt.local(0)} ${fmt.zone(0)}`;
  const renderNotes = () => {                                      // again after the alignment tool changed ctx.session.notes in place
    const list = $(".sb-notes");
    list.textContent = "";
    for (const note of session.notes) list.appendChild(Object.assign(document.createElement("li"), { textContent: note }));
    if (!session.notes.length) list.appendChild(Object.assign(document.createElement("li"), { textContent: "No notes for this recording." }));
  };
  renderNotes();
  bus.addEventListener("data:reloaded", renderNotes);

  // ---- collapse
  // The analysis drawer folds the side panel away while it is open and the window is too narrow for both (not saved: the person's own choice stays).
  // The drawer can already be open when this panel is built (it comes back open after a reload and is mounted first), and the window can be made
  // narrower or wider while it is open: so the state is worked out from "is the drawer open, how wide is the window" at the start, on the open and
  // close events and on every resize, never from the open event alone.
  let chosenCollapsed = prefs.get("sidebar", "open") === "collapsed", folded = false, pinnedOpen = false;
  let drawerIsOpen = !!(ctx.analysis && ctx.analysis.isOpen);
  function render() {
    const on = chosenCollapsed || folded;
    host.dataset.collapsed = String(on);
    toggle.setAttribute("aria-expanded", String(!on));
    const label = on ? "Show the side panel" : "Hide the side panel";
    toggle.setAttribute("aria-label", label);
    analysisButton.setAttribute("aria-expanded", String(drawerIsOpen));
    analysisButton.textContent = drawerIsOpen ? "Close the analysis tools (M)" : "Open the analysis tools (M)";
  }
  /** Folds or unfolds the panel for the state of the drawer and the window. A panel the person opened by hand while the drawer is open stays open. */
  function syncWithDrawer() {
    if (!drawerIsOpen) pinnedOpen = false;
    folded = drawerIsOpen && !chosenCollapsed && !pinnedOpen && shouldFold(window.innerWidth);
    render();
  }
  function setCollapsed(on) {
    chosenCollapsed = on;
    folded = false;
    pinnedOpen = !on && drawerIsOpen;
    render();
    prefs.set("sidebar", on ? "collapsed" : "open");
  }
  const onDrawerOpen = () => { drawerIsOpen = true; pinnedOpen = false; syncWithDrawer(); };
  const onDrawerClose = () => { drawerIsOpen = false; syncWithDrawer(); };
  toggle.addEventListener("click", () => setCollapsed(host.dataset.collapsed !== "true"));
  bus.addEventListener("analysis:open", onDrawerOpen);
  bus.addEventListener("analysis:close", onDrawerClose);
  window.addEventListener("resize", syncWithDrawer);
  syncWithDrawer();
  prefs.set("sidebar", chosenCollapsed ? "collapsed" : "open");

  // ---- track picker
  const groups = new Map();
  for (const t of session.tracks) {
    const group = t.group || "Other";
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(t);
  }
  if (!groups.size) groupsBox.textContent = "This recording has no signal tracks.";
  const boxes = new Map();
  for (const [name, tracks] of groups) {
    const set = document.createElement("fieldset");
    set.className = "sb-group";
    const legend = document.createElement("legend");
    legend.textContent = name;
    set.appendChild(legend);
    for (const t of tracks) {
      const label = document.createElement("label");
      label.className = "sb-track";
      label.title = [t.description, t.align ? `Alignment: ${t.align}` : ""].filter(Boolean).join("\n");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = t.id;
      box.checked = ctx.visible.ids.includes(t.id);
      const nameEl = document.createElement("span");
      nameEl.textContent = t.label;
      label.append(box, nameEl);
      if (t.unit) label.appendChild(Object.assign(document.createElement("small"), { textContent: unitLabel(t.unit) }));
      set.appendChild(label);
      boxes.set(t.id, box);
    }
    groupsBox.appendChild(set);
  }
  groupsBox.addEventListener("change", () => {
    const ids = session.tracks.filter((t) => boxes.get(t.id).checked).map((t) => t.id);
    ctx.visible.ids.splice(0, ctx.visible.ids.length, ...ids);          // same array object: panels that kept it stay current
    prefs.set("tracks", ids);
    bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: [...ids] } }));
  });

  // ---- hottest minute
  const tempTrack = findTemperature(session.tracks.filter((t) => !t.restricted));            // (a restricted track, such as an estimate from a face recording, is nobody's air temperature)
  const tempData = tempTrack ? data.tracks[tempTrack.id] : null;
  const say = (level, message) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text: message } }));
  if (!tempTrack || !tempData) {
    hot.disabled = true;
    hot.title = "This recording has no temperature track.";
  }
  // A track that flags "the air sensor is still warming up" (a 0/1 signal named like warm-up): such minutes are not counted for the hottest minute.
  const warmTrack = session.tracks.filter((t) => !t.restricted).find((t) => /warm.?up/i.test(text(t)));
  const warmupSkipper = () => {                                    // built when the button is pressed: the times may have been shifted by the alignment tool since the page opened
    const d = warmTrack ? data.tracks[warmTrack.id] : null;
    if (!d) return null;
    const at = new Set();
    for (let i = 0; i < d.t_ms.length; i++) if (d.v[i] > 0) at.add(Math.round(d.t_ms[i]));
    return at.size ? (t) => at.has(Math.round(t)) : null;
  };
  hot.addEventListener("click", () => {
    const skipWarmup = warmupSkipper();
    // A walk that lies wholly outside the recording (a wrong shift of the phone GPS) has no counted part: the whole recording is searched, and the
    // message says so (the same rule as the Metrics tab's default).
    const outside = walkOutside(session);
    const best = hottestStep(tempData, tempTrack.dt_ms, outside ? null : session.walk, session.duration_ms, skipWarmup);
    const where = outside ? "the whole recording" : "the walk";
    if (!best) {
      say("warn", `${outside ? `${WALK_OUTSIDE_NOTE} ` : ""}There are no ${tempTrack.label.toLowerCase()} values during ${where}${skipWarmup ? " (apart from those while the air sensor was still warming up)" : ""}, so there is no hottest minute to show.`);
      return;
    }
    clock.seek(best.start_ms, "sidebar");
    // source "sidebar": the span only marks where the jump went; it is not a stretch the person chose, so the A key must not turn it into an annotation
    bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: best.start_ms, t1_ms: best.end_ms, source: "sidebar" } }));
    const unit = unitLabel(tempTrack.unit);
    say("info", `${outside ? `${WALK_OUTSIDE_NOTE} ` : ""}Hottest minute: ${best.value.toFixed(1)} ${unit} (${tempTrack.label.toLowerCase()}) at ${fmt.local(best.start_ms)} ${fmt.zone(best.start_ms)}.` +
        (skipWarmup ? " Minutes while the air sensor was still warming up are not counted." : ""));
  });

  // ---- status messages
  const onStatus = (ev) => {
    const { level, text: message } = ev.detail || {};
    if (typeof message !== "string" || !message) return;
    const first = status.firstElementChild;
    if (first && first.textContent === message) return;
    if (first && first.dataset.empty) status.textContent = "";
    const li = document.createElement("li");
    li.className = `level-${["info", "warn", "error"].includes(level) ? level : "info"}`;
    li.textContent = message;
    status.prepend(li);
    while (status.children.length > MAX_MESSAGES) status.lastElementChild.remove();
  };
  status.firstElementChild.dataset.empty = "1";
  bus.addEventListener("status", onStatus);

  return {
    setCollapsed,
    resize() { /* the panel is fluid: nothing to measure */ },
    destroy() {
      bus.removeEventListener("status", onStatus);
      bus.removeEventListener("data:reloaded", renderNotes);
      bus.removeEventListener("analysis:open", onDrawerOpen);
      bus.removeEventListener("analysis:close", onDrawerClose);
      window.removeEventListener("resize", syncWithDrawer);
      host.textContent = "";
    },
  };
}
