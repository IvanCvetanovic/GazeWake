// The analysis drawer: a panel on the right with tabs for the analysis features (docs/FEATURES_SPEC.md, section 0).
//
//   ctx.analysis = { open(tabId?), close(), toggle(), isOpen, tab }
//   bus events: 'analysis:open' {tab}, 'analysis:close'
//
// A tab module is loaded the first time its tab is shown. A module that cannot be loaded or started leaves a plain note in its own tab only.
// A tab that names a feature (features.js: `feature`) is shown only when ctx.session.features lists it; a session without that list (the mock server of
// the self-tests, an older server) shows every tab, and so does a tab without a `feature` (the tabs the self-tests pass in `options.tabs`).
// The drawer is closed on a first visit and comes back open or closed as it was left (the choice is kept in the browser); it is opened by the side
// panel's button or by the key M. Because it is mounted before the side panel, a drawer restored as open announces 'analysis:open' before anybody
// listens: parts that care ask ctx.analysis.isOpen when they start.
import { prefs } from "./api.js";
import { TABS } from "./features.js";
import { shortcutKey } from "./keys.js";

const NOTE = {
  none: "No analysis tools are installed in this version of GazeWake.",
  failed: "This tool could not start. The rest of the page still works. Reload this page; if it happens again, tell the person who set up GazeWake.",
};

/** The tabs to show for this session: those without `feature`, and those whose feature the server lists. No `features` list in the session: all of them. */
export function visibleTabs(tabs, session) {
  const listed = session && Array.isArray(session.features) ? session.features : null;
  return listed ? tabs.filter((def) => !def.feature || listed.includes(def.feature)) : tabs.slice();
}

export function mount(host, ctx, options = {}) {
  const tabs = visibleTabs(options.tabs || TABS, ctx.session);
  const doc = host.ownerDocument;
  const app = host.closest("#app") || doc.getElementById("app");
  host.innerHTML = `
    <div class="an-bar">
      <h2 class="an-title" id="an-title">Analysis</h2>
      <button type="button" class="an-close" aria-label="Close the analysis panel" title="Close (M)">&times;</button>
    </div>
    <div class="an-tabs" role="tablist" aria-label="Analysis tools"></div>
    <div class="an-body"></div>`;
  const tabBar = host.querySelector(".an-tabs");
  const body = host.querySelector(".an-body");
  const closeButton = host.querySelector(".an-close");

  const items = new Map();                                 // id -> {tab, panel, loaded, handle, def}
  let current = null;
  let isOpen = false;
  let opener = null;

  function say(level, text) { ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } })); }

  if (!tabs.length) {
    const p = doc.createElement("p");
    p.className = "an-note";
    p.textContent = NOTE.none;
    body.appendChild(p);
  }
  for (const def of tabs) {
    const tab = doc.createElement("button");
    tab.type = "button";
    tab.className = "an-tab";
    tab.id = `an-tab-${def.id}`;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", "false");
    tab.setAttribute("aria-controls", `an-panel-${def.id}`);
    tab.tabIndex = -1;
    tab.textContent = def.label;
    const panel = doc.createElement("div");
    panel.className = "an-panel";
    panel.id = `an-panel-${def.id}`;
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", tab.id);
    panel.hidden = true;
    tabBar.appendChild(tab);
    body.appendChild(panel);
    items.set(def.id, { tab, panel, loaded: false, handle: null, def });
    // The page keeps a mouse press from moving the focus onto buttons (main.js), so the tab that was clicked takes it here: the focus ring and the
    // selected tab must be the same one (Space and the arrow keys then act on the tab the person sees).
    tab.addEventListener("click", () => { select(def.id); tab.focus({ preventScroll: true }); });
  }

  async function load(item) {
    if (item.loaded) return;
    item.loaded = true;
    try {
      const mod = await import(item.def.module);
      if (typeof mod.mount !== "function") throw new Error("no mount function");
      item.handle = mod.mount(item.panel, ctx) || null;
    } catch (e) {
      console.error(`GazeWake: the analysis tool '${item.def.id}' could not start`, e);
      item.panel.textContent = "";
      const p = doc.createElement("p");
      p.className = "an-note an-note-error";
      p.textContent = NOTE.failed;
      item.panel.appendChild(p);
      say("warn", `The analysis tool "${item.def.label}" could not start.`);
    }
  }

  async function select(id) {
    const item = items.get(id);
    if (!item) return;
    if (current && current !== item) {
      current.tab.setAttribute("aria-selected", "false");
      current.tab.tabIndex = -1;
      current.panel.hidden = true;
      if (current.handle && current.handle.onHide) current.handle.onHide();
    }
    current = item;
    item.tab.setAttribute("aria-selected", "true");
    item.tab.tabIndex = 0;
    item.panel.hidden = false;
    prefs.set("analysis", { open: isOpen, tab: id });
    await load(item);
    if (current !== item) return;
    if (item.handle) { if (item.handle.resize) item.handle.resize(); if (isOpen && item.handle.onShow) item.handle.onShow(); }
  }

  function open(id) {
    const wanted = id && items.has(id) ? id : (current ? current.def.id : (prefs.get("analysis", {}) || {}).tab);
    const first = items.has(wanted) ? wanted : (items.size ? items.keys().next().value : null);
    if (!isOpen) {
      isOpen = true;
      opener = doc.activeElement;
      host.hidden = false;
      app.dataset.analysis = "open";
      ctx.bus.dispatchEvent(new CustomEvent("analysis:open", { detail: { tab: first } }));
    }
    if (first) select(first);
    else prefs.set("analysis", { open: true, tab: null });
    if (first && !(id && !items.has(id))) host.querySelector(`#an-tab-${first}`)?.focus({ preventScroll: true });
    else closeButton.focus({ preventScroll: true });
  }

  function close() {
    if (!isOpen) return;
    isOpen = false;
    if (current && current.handle && current.handle.onHide) current.handle.onHide();
    host.hidden = true;
    app.dataset.analysis = "closed";
    prefs.set("analysis", { open: false, tab: current ? current.def.id : null });
    ctx.bus.dispatchEvent(new CustomEvent("analysis:close"));
    if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus({ preventScroll: true });
    opener = null;
  }

  closeButton.addEventListener("click", close);
  tabBar.addEventListener("keydown", (ev) => {
    const ids = [...items.keys()];
    const at = current ? ids.indexOf(current.def.id) : 0;
    let to = -1;
    if (ev.key === "ArrowRight") to = (at + 1) % ids.length;
    else if (ev.key === "ArrowLeft") to = (at - 1 + ids.length) % ids.length;
    else if (ev.key === "Home") to = 0;
    else if (ev.key === "End") to = ids.length - 1;
    if (to < 0 || !ids.length) return;
    ev.preventDefault();
    select(ids[to]);
    items.get(ids[to]).tab.focus();
  });
  const onKey = (ev) => {
    if (ev.ctrlKey || ev.altKey || ev.metaKey || ev.defaultPrevented) return;
    if (ev.key === "Escape" && isOpen && host.contains(doc.activeElement)) { ev.preventDefault(); close(); }
  };
  doc.addEventListener("keydown", onKey);

  ctx.analysis = {
    open, close,
    toggle: () => { if (isOpen) close(); else if (items.size) open(); },          // with no tools installed there is nothing to open
    get isOpen() { return isOpen; },
    get tab() { return current ? current.def.id : null; },
    get count() { return items.size; },
    get tabs() { return [...items.keys()]; },
    shortcut: (ev) => shortcutKey(ev) === "m",
  };

  host.hidden = true;
  app.dataset.analysis = "closed";
  const saved = prefs.get("analysis", null);
  if (saved && saved.open && items.size) open(saved.tab);

  return {
    resize() { if (current && current.handle && current.handle.resize) current.handle.resize(); },
    destroy() {
      doc.removeEventListener("keydown", onKey);
      for (const item of items.values()) if (item.handle && item.handle.destroy) { try { item.handle.destroy(); } catch (e) { console.error(e); } }
      delete app.dataset.analysis;
      delete ctx.analysis;
      host.textContent = "";
    },
  };
}
