// The bar above the video and the map: the name of the recording on the left and, on the right, three buttons that open what the side panel
// used to hold: the notes about the alignment of the clocks, the status messages of all parts and the keyboard help.
// A button opens a small panel under the bar. One panel at a time; the same button, Escape or a click anywhere else closes it.

const MAX_MESSAGES = 6;
const LEVELS = ["info", "warn", "error"];

const TEMPLATE = `
<div class="tb-rec"><strong class="tb-label"></strong><span class="tb-when"></span></div>
<div class="tb-tools" role="group" aria-label="Notes, messages and keyboard help">
  <button type="button" class="tb-btn" data-pop="notes" aria-expanded="false" aria-controls="tb-pop-notes" title="How well the clocks of the devices line up, and what that means for the numbers">About the alignment</button>
  <button type="button" class="tb-btn" data-pop="messages" aria-expanded="false" aria-controls="tb-pop-messages" title="What GazeWake has told you so far">Messages<span class="tb-badge" hidden></span></button>
  <button type="button" class="tb-btn" data-pop="keys" aria-expanded="false" aria-controls="tb-pop-keys" title="Keyboard shortcuts">Keyboard</button>
</div>
<div class="tb-pop" id="tb-pop-notes" data-pop="notes" role="group" aria-labelledby="tb-h-notes" tabindex="-1" hidden>
  <h2 id="tb-h-notes">About the alignment</h2>
  <ul class="tb-notes"></ul>
</div>
<div class="tb-pop" id="tb-pop-messages" data-pop="messages" role="group" aria-labelledby="tb-h-messages" tabindex="-1" hidden>
  <h2 id="tb-h-messages">Messages</h2>
  <ul class="tb-status" role="log" aria-live="polite"><li class="level-info">Nothing to report.</li></ul>
</div>
<div class="tb-pop" id="tb-pop-keys" data-pop="keys" role="group" aria-labelledby="tb-h-keys" tabindex="-1" hidden>
  <h2 id="tb-h-keys">Keyboard</h2>
  <dl class="tb-keys">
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
</div>`;

export function mount(host, ctx) {
  const { session, bus, fmt } = ctx;
  host.innerHTML = TEMPLATE;
  const doc = host.ownerDocument;
  const $ = (sel) => host.querySelector(sel);

  $(".tb-label").textContent = session.label;
  $(".tb-when").textContent = `${fmt.date(0)}, starts ${fmt.local(0)} ${fmt.zone(0)}`;

  // ---- the three panels: built once, shown and hidden (their text can be read, and the messages keep coming, while a panel is closed)
  const buttons = new Map(), pops = new Map();
  for (const b of host.querySelectorAll(".tb-btn")) buttons.set(b.dataset.pop, b);
  for (const p of host.querySelectorAll(".tb-pop")) pops.set(p.dataset.pop, p);
  let openName = null;

  const notesList = $(".tb-notes");
  const renderNotes = () => {                                      // again after the alignment tool changed ctx.session.notes in place
    notesList.textContent = "";
    for (const note of session.notes) notesList.appendChild(Object.assign(document.createElement("li"), { textContent: note }));
    if (!session.notes.length) notesList.appendChild(Object.assign(document.createElement("li"), { textContent: "No notes for this recording." }));
  };
  renderNotes();
  bus.addEventListener("data:reloaded", renderNotes);

  // ---- messages: a warning or an error that arrives while the list is closed is counted on the button (the bottom line of the page shows only the latest)
  const status = $(".tb-status");
  const badge = $(".tb-badge"), messagesButton = buttons.get("messages");
  let unseen = 0, worst = "";
  const renderBadge = () => {
    badge.hidden = unseen === 0;
    badge.textContent = unseen === 0 ? "" : unseen > 9 ? "9+" : String(unseen);
    if (worst) messagesButton.dataset.level = worst; else delete messagesButton.dataset.level;
    messagesButton.setAttribute("aria-label", unseen ? `Messages, ${unseen} new ${unseen === 1 ? "warning or error" : "warnings or errors"}` : "Messages");
  };
  const onStatus = (ev) => {
    const { level, text: message } = ev.detail || {};
    if (typeof message !== "string" || !message) return;
    const first = status.firstElementChild;
    if (first && first.textContent === message) return;
    if (first && first.dataset.empty) status.textContent = "";
    const li = document.createElement("li");
    const shown = LEVELS.includes(level) ? level : "info";
    li.className = `level-${shown}`;
    li.textContent = message;
    status.prepend(li);
    while (status.children.length > MAX_MESSAGES) status.lastElementChild.remove();
    if (shown !== "info" && openName !== "messages") {
      unseen++;
      worst = shown === "error" || worst === "error" ? "error" : "warn";
      renderBadge();
    }
  };
  status.firstElementChild.dataset.empty = "1";
  bus.addEventListener("status", onStatus);

  // ---- open and close
  function show(name) {
    openName = name;
    for (const [n, pop] of pops) {
      pop.hidden = n !== name;
      buttons.get(n).setAttribute("aria-expanded", String(n === name));
    }
    if (name === "messages") { unseen = 0; worst = ""; renderBadge(); }       // seen now
  }
  for (const [name, button] of buttons) {
    button.addEventListener("click", (ev) => {
      const opening = openName !== name;
      show(opening ? name : null);
      if (opening && ev.detail === 0) pops.get(name).focus({ preventScroll: true });          // opened with the keyboard: a screen reader starts at the panel
    });
  }
  // Inside an open panel the keys that move around (arrows, Page, Home, End, Space) scroll it instead of stepping the video; Escape closes it.
  for (const pop of pops.values()) {
    pop.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" || ev.ctrlKey || ev.altKey || ev.metaKey) return;
      if (/^(Arrow|Page)|^(Home|End)$|^ $/.test(ev.key)) ev.stopPropagation();
    });
  }
  const onKey = (ev) => {
    if (ev.key !== "Escape" || !openName || ev.defaultPrevented || ev.ctrlKey || ev.altKey || ev.metaKey || ev.shiftKey) return;
    ev.preventDefault();                                           // used up here: it must not also clear the selected annotation
    const button = buttons.get(openName);
    const inside = host.contains(doc.activeElement) && doc.activeElement !== doc.body;
    show(null);
    if (inside) button.focus();
  };
  doc.addEventListener("keydown", onKey);
  const onPointer = (ev) => { if (openName && !host.contains(ev.target)) show(null); };
  doc.addEventListener("pointerdown", onPointer, true);

  return {
    close: () => show(null),
    get open() { return openName; },
    resize() { /* the bar is fluid: nothing to measure */ },
    destroy() {
      bus.removeEventListener("status", onStatus);
      bus.removeEventListener("data:reloaded", renderNotes);
      doc.removeEventListener("keydown", onKey);
      doc.removeEventListener("pointerdown", onPointer, true);
      host.textContent = "";
    },
  };
}
