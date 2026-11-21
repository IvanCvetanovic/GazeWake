// GazeWake front end: loads one recording, builds the shared `ctx` (docs/INTERFACES.md section 3), mounts every part and handles the keyboard.
//
// The page (index.html) starts this module by itself. Tests call `start({...})` instead: `api` replaces the server calls, `panels` the
// panel modules, `root` the document.

import * as realApi from "./api.js";
import { shortcutKey } from "./keys.js";
import { Clock, RATES } from "./clock.js";
import { View } from "./view.js";
import { makeFmt, mount as mountTransport } from "./transport.js";
import { mount as mountVideo } from "./video.js";
import { mount as mountSidebar, initialVisible } from "./sidebar.js";
import { mount as mountTopbar } from "./topbar.js";
import { mount as mountAnalysis } from "./analysis.js";

const ApiError = realApi.ApiError;
const RID = /^[0-9a-f]{16}$/;

// The panels written by other parts. Loaded one by one: a part that is missing or broken leaves a plain note in its own box only.
// (The annotation lane is part of lanes.js, which mounts annotations.js itself; mounting it here as well would create a second one.)
export const PANEL_MODULES = {
  tracks: { file: "./tracks.js", host: "tracks-host", title: "the signal tracks" },
  lanes: { file: "./lanes.js", host: "lanes-host", title: "the eye-event lanes" },
  map: { file: "./map.js", host: "panel-map", title: "the map" },
};

// ---------------------------------------------------------------- data

/** Array of numbers / null (JSON) -> Float64Array with NaN for null. */
export function toFloat64(list) {
  const out = new Float64Array(list.length);
  for (let i = 0; i < list.length; i++) out[i] = list[i] === null ? NaN : list[i];
  return out;
}

const COLUMN_TYPES = { float64: [Float64Array, 8], float32: [Float32Array, 4], uint8: [Uint8Array, 1] };

/** The typed arrays of gaze.bin, as laid out by the manifest. */
export function decodeGaze(manifest, buffer) {
  const out = {};
  for (const c of manifest.columns) {
    const type = COLUMN_TYPES[c.dtype];
    if (!type) throw new ApiError("The gaze data are in a format this page does not know. Make sure GazeWake and this page come from the same version.");
    const [Type, size] = type;
    if (c.offset % size || c.offset + manifest.n * size > buffer.byteLength) {
      throw new ApiError("The gaze data are shorter than announced, so the file may be incomplete. Reload this page; if it happens again, restart GazeWake.");
    }
    out[c.name] = new Type(buffer, c.offset, manifest.n);
  }
  for (const name of ["t_ms", "x", "y", "worn"]) {
    if (!out[name]) throw new ApiError("The gaze data are missing a column. Make sure GazeWake and this page come from the same version.");
  }
  return out;
}

function checkSession(s) {
  const ok = s && typeof s === "object" && typeof s.rid === "string" && typeof s.t0_ns === "string" && /^\d+$/.test(s.t0_ns)
    && Number.isFinite(s.duration_ms) && s.duration_ms > 0 && s.video && typeof s.video.url === "string" && s.gaze && typeof s.gaze.url === "string" && s.gaze.manifest
    && Array.isArray(s.gaze.manifest.columns) && Array.isArray(s.tracks) && Array.isArray(s.lanes) && Array.isArray(s.notes);
  if (!ok) throw new ApiError("GazeWake sent recording information this page does not understand. Restart GazeWake and open the page again.");
}

function convertWorld(world) {
  const ms = Float64Array.from(world.offsets_ns, (ns) => ns / 1e6);
  for (let i = 1; i < ms.length; i++) {
    if (!(ms[i] > ms[i - 1])) throw new ApiError("The video frame times are not in order, so frames cannot be matched to the other data. The recording may be damaged.");
  }
  return ms;
}

/** Loads everything of one recording in parallel. `progress(text)` is called while parts arrive. -> {session, data} */
export async function loadRecording(rid, api, progress) {
  progress("Reading the recording information ...");
  const session = await api.getJson(`api/rec/${rid}/session`);
  checkSession(session);
  const q = `api/rec/${rid}/`;
  let done = 0;
  const parts = session.route ? 5 : 4;
  const part = (promise) => promise.then((v) => { progress(`Loading the recording ... (${++done} of ${parts} parts)`); return v; });
  progress(`Loading the recording ... (0 of ${parts} parts)`);
  const [world, gazeBuffer, tracks, lanes, route] = await Promise.all([
    part(api.getJson(`${q}world`)),
    part(api.getBin(session.gaze.url)),
    part(api.getJson(`${q}tracks`)),
    part(api.getJson(`${q}lanes`)),
    session.route ? part(api.getJson(`${q}route`)) : Promise.resolve(null),
  ]);
  const data = {
    world: convertWorld(world),
    gaze: decodeGaze(session.gaze.manifest, gazeBuffer),
    tracks: {},
    lanes: {},
    route: null,
  };
  for (const t of session.tracks) {
    const d = tracks[t.id] || { t_ms: [], v: [] };
    data.tracks[t.id] = { t_ms: toFloat64(d.t_ms), v: toFloat64(d.v) };
  }
  for (const l of session.lanes) {
    const d = lanes[l.id] || { t0_ms: [], t1_ms: [] };
    const extra = {};
    for (const [name, column] of Object.entries(d.extra || {})) extra[name] = toFloat64(column);
    data.lanes[l.id] = { t0_ms: toFloat64(d.t0_ms), t1_ms: toFloat64(d.t1_ms), extra };
  }
  if (route) {
    data.route = {};
    for (const k of ["t_ms", "lat", "lon", "speed_ms", "hacc_m"]) data.route[k] = toFloat64(route[k] || []);
  }
  return { session, data };
}

// ---------------------------------------------------------------- the selection and the reload of data

/** ctx.selection: the span selected anywhere (a marked stretch, an annotation, the hottest minute); get() is null when nothing is selected. */
function makeSelection(bus) {
  let current = null;
  const events = new EventTarget();
  bus.addEventListener("select", (ev) => {
    const d = ev.detail || {};
    current = Number.isFinite(d.t0_ms) && Number.isFinite(d.t1_ms) ? { t0_ms: d.t0_ms, t1_ms: d.t1_ms, source: String(d.source || "") } : null;
    events.dispatchEvent(new Event("selection"));
  });
  return { get: () => (current ? { ...current } : null), on: (fn) => events.addEventListener("selection", fn), off: (fn) => events.removeEventListener("selection", fn) };
}

/** Fetches the tracks and/or the route again and puts them into ctx.data IN PLACE (panels keep their references); then says 'data:reloaded'. */
async function reloadData(ctx, want) {
  const { api, session, data, bus } = ctx;
  const q = `api/rec/${session.rid}/`;
  if (want.tracks) {
    const tracks = await api.getJson(`${q}tracks`);
    for (const t of session.tracks) {
      const d = tracks[t.id] || { t_ms: [], v: [] };
      const target = data.tracks[t.id] || (data.tracks[t.id] = {});
      target.t_ms = toFloat64(d.t_ms);
      target.v = toFloat64(d.v);
    }
  }
  if (want.route && data.route) {
    const route = await api.getJson(`${q}route`);
    for (const k of ["t_ms", "lat", "lon", "speed_ms", "hacc_m"]) data.route[k] = toFloat64(route[k] || []);
  }
  bus.dispatchEvent(new CustomEvent("data:reloaded", { detail: { tracks: !!want.tracks, route: !!want.route } }));
}

// ---------------------------------------------------------------- keyboard

const BUTTON_LIKE_INPUTS = new Set(["button", "checkbox", "radio", "submit", "reset", "image", "file", "color"]);

/** True when the key press belongs to the focused control (a text box, a list, a button ...) and must not be used as a shortcut. */
function belongsToControl(ev) {
  const el = ev.target;
  if (!el || el.nodeType !== 1) return false;
  const tag = el.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable) return true;
  const pressesIt = ev.key === " " || ev.key === "Enter";                // buttons, check boxes and links keep Space and Enter for themselves
  // A radio button also keeps the arrow keys: they move the choice inside its group (only the chosen radio can be reached with Tab, so without them
  // the other choices could not be reached at all, and the arrows would step the video or change the speed instead).
  if (tag === "INPUT" && el.type === "radio" && ev.key.startsWith("Arrow")) return true;
  // A slider (the volume) keeps only the keys that move it; Space and the letters stay shortcuts of the player.
  if (tag === "INPUT" && el.type === "range") return /^(Arrow|Page)|^(Home|End)$/.test(ev.key);
  if (tag === "INPUT") return !BUTTON_LIKE_INPUTS.has(el.type) || pressesIt;
  return (tag === "BUTTON" || tag === "A" || tag === "SUMMARY") && pressesIt;
}

function makeKeyHandler(ctx, panels) {
  const { clock, bus } = ctx;
  return function onKey(ev) {
    if (ev.ctrlKey || ev.altKey || ev.metaKey || ev.defaultPrevented || belongsToControl(ev)) return;
    const key = ev.key;
    const letter = shortcutKey(ev);                         // "a" / "g" also on keyboard layouts without Latin letters (Russian, Greek ...)
    if (ev.repeat && (key === " " || letter === "g" || letter === "a" || letter === "m" || letter === "s")) { ev.preventDefault(); return; }   // holding the key must not flip it back and forth
    let handled = true;
    if (key === " ") clock.toggle();
    else if (key === "ArrowLeft") (ev.shiftKey ? clock.seek(clock.t - 1000, "keyboard") : clock.stepFrame(-1));
    else if (key === "ArrowRight") (ev.shiftKey ? clock.seek(clock.t + 1000, "keyboard") : clock.stepFrame(1));
    else if (key === "ArrowUp" || key === "ArrowDown") {
      const at = RATES.indexOf(clock.rate);
      clock.setRate(RATES[Math.min(RATES.length - 1, Math.max(0, at + (key === "ArrowUp" ? 1 : -1)))]);
    } else if (key === "Home") clock.seek(0, "keyboard");
    else if (key === "End") clock.seek(clock.duration, "keyboard");
    else if (letter === "g") { if (panels.video) panels.video.toggleGaze(); }
    else if (letter === "m") { if (ctx.analysis) ctx.analysis.toggle(); else handled = false; }
    else if (letter === "s") { if (ctx.sound) ctx.sound.toggle(); else handled = false; }
    else if (letter === "a") bus.dispatchEvent(new CustomEvent("annotation:add", { detail: { t_ms: clock.t } }));
    else handled = false;
    if (handled) ev.preventDefault();
  };
}

// ---------------------------------------------------------------- start

const NOOP = { resize() {}, destroy() {} };

function plainMessage(e) {
  if (e instanceof ApiError) return e.message;
  console.error(e);
  return "Something unexpected went wrong while opening the recording. Reload this page; if it happens again, restart GazeWake.";
}

/**
 * Opens the recording and builds the viewer inside `root`. Never rejects: a problem is shown on the page in plain words.
 * -> {ctx, panels, error, destroy()}   (ctx is null and `error` set when loading failed)
 */
export async function start({ root = document, search = location.search, api: apiOverride = {}, panels: panelOverride = {} } = {}) {
  const api = { ...realApi, ...apiOverride };
  const $ = (id) => root.querySelector(`#${id}`);
  const app = $("app");
  const overlay = $("overlay");
  const statusLine = $("statusline");
  const params = new URLSearchParams(search);
  const cleanup = [];
  const handles = {};
  let ctx = null;

  const show = ({ title, text, list = null, reload = false }) => {
    overlay.hidden = false;
    $("overlay-title").textContent = title;
    $("overlay-text").textContent = text;
    const ul = $("overlay-list");
    ul.textContent = "";
    ul.hidden = !list;
    for (const item of list || []) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = `?rid=${item.rid}`;
      a.textContent = item.label;
      li.appendChild(a);
      if (!item.has_db) li.append(" (eye tracker only: no wristband or weather data)");
      ul.appendChild(li);
    }
    $("overlay-reload").hidden = !reload;
    const heading = $("overlay-title");                      // a keyboard or screen-reader user starts at the message, not at the "skip" link behind it
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  };
  const skipLink = root.querySelector(".skip-link");         // "Skip to the signal tracks" leads nowhere while the page is still loading or asking
  const setSkipLink = (on) => { if (skipLink) skipLink.hidden = !on; };
  setSkipLink(false);

  const destroy = () => {
    for (const f of cleanup.splice(0).reverse()) f();
    for (const h of Object.values(handles)) h.destroy();
    for (const id of ["sidebar", "topbar", "panel-video", "transport", "tracks-host", "lanes-host", "panel-map"]) $(id).textContent = "";
    app.dataset.state = "";
    statusLine.textContent = "";
    statusLine.title = "";
    overlay.hidden = true;
    setSkipLink(true);
  };
  const failed = (error) => { app.dataset.state = "error"; return { ctx: null, panels: handles, error, destroy }; };
  // A page whose secret address the server no longer knows (GazeWake was closed or restarted) cannot be repaired by reloading: say what to do instead.
  const showFailure = (e) => {
    const text = plainMessage(e);
    const stale = realApi.isStale(e);
    show({ title: stale ? "This page is out of date" : "GazeWake could not open the recording", text, reload: !stale });
    return failed(text);
  };

  app.dataset.state = "loading";
  show({ title: "Opening the recording", text: "Please wait ..." });
  $("overlay-reload").onclick = () => location.reload();

  let rid = params.get("rid");
  try {
    if (rid !== null && !RID.test(rid)) {
      throw new ApiError("The address contains a recording code that does not look right. Open GazeWake again from its own window, or remove \"?rid=...\" from the address.");
    }
    if (rid === null) {
      const library = await api.getJson("api/library");
      if (!Array.isArray(library) || library.length === 0) {
        throw new ApiError("GazeWake has no recording to show. Start GazeWake again and choose a folder that contains eye-tracker exports (the zip files).");
      }
      if (library.length > 1) {
        app.dataset.state = "choose";
        show({ title: "Choose a recording", text: "GazeWake found several recordings. Click the one you want to look at.", list: library });
        return { ctx: null, panels: handles, error: null, destroy };
      }
      rid = library[0].rid;
    }
  } catch (e) {
    return showFailure(e);
  }

  let loaded;
  try {
    loaded = await loadRecording(rid, api, (text) => { $("overlay-text").textContent = text; });
  } catch (e) {
    return showFailure(e);
  }

  let fmt;
  try {
    fmt = makeFmt(loaded.session);
  } catch (e) {
    return showFailure(e);
  }

  // ---- the shared objects
  const { session, data } = loaded;
  const bus = new EventTarget();
  const clock = new Clock(session.duration_ms);
  const view = new View(clock);
  ctx = { session, data, clock, view, bus, api, visible: { ids: initialVisible(session.tracks) }, fmt };
  ctx.selection = makeSelection(bus);
  const onReload = (ev) => reloadData(ctx, (ev && ev.detail) || {}).catch((e) => bus.dispatchEvent(new CustomEvent("status", {
    detail: { level: "warn", text: e instanceof ApiError ? e.message : "The data could not be reloaded. Reload this page." } })));
  bus.addEventListener("data:reload", onReload);
  cleanup.push(() => bus.removeEventListener("data:reload", onReload));
  cleanup.push(() => { view.destroy(); clock.destroy(); });
  const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));

  // ---- the signal panel asks for room for the signals that are switched on (css/app.css: --tracks-rows)
  const askForRows = () => app.style.setProperty("--tracks-rows", String(Math.max(1, ctx.visible.ids.length)));
  askForRows();
  bus.addEventListener("tracks:visible", askForRows);
  cleanup.push(() => { bus.removeEventListener("tracks:visible", askForRows); app.style.removeProperty("--tracks-rows"); });

  // ---- status line at the bottom (the Messages button of the top bar keeps the history)
  let statusTimer = 0;
  const onStatus = (ev) => {
    const { level, text } = ev.detail || {};
    if (typeof text !== "string") return;
    statusLine.textContent = text;
    statusLine.title = text;                                 // the line is one line high when the message is long (css/app.css): the whole text is in the tooltip
    statusLine.dataset.level = level || "info";
    clearTimeout(statusTimer);
    if (level !== "warn" && level !== "error") statusTimer = setTimeout(() => { statusLine.textContent = ""; statusLine.title = ""; }, 12000);
  };
  bus.addEventListener("status", onStatus);
  cleanup.push(() => { clearTimeout(statusTimer); bus.removeEventListener("status", onStatus); });
  const onProblem = (ev) => say("warn", ev.detail.text);
  clock.addEventListener("problem", onProblem);

  // ---- mount
  const mounters = {
    topbar: { mount: mountTopbar, host: "topbar", title: "the top bar" },                  // first: it keeps every message from the start, and its Escape key must come before the annotation lane's
    analysis: { mount: mountAnalysis, host: "analysis", title: "the analysis panel" },       // first: the side panel's button needs ctx.analysis
    sidebar: { mount: mountSidebar, host: "sidebar", title: "the side panel" },
    video: { mount: mountVideo, host: "panel-video", title: "the video" },
    transport: { mount: mountTransport, host: "transport", title: "the playback controls" },
  };
  const observers = [];
  const place = (name, mount, hostId, title) => {
    const host = $(hostId);
    let handle = NOOP;
    try {
      handle = mount(host, ctx) || NOOP;
    } catch (e) {
      console.error(`GazeWake: ${name} could not start`, e);
      host.textContent = "";
      const note = document.createElement("p");
      note.className = "panel-error";
      note.textContent = `${title[0].toUpperCase()}${title.slice(1)} could not start. The rest of the page still works. Reload this page; if it happens again, tell the person who set up GazeWake.`;
      host.appendChild(note);
      say("warn", `${title[0].toUpperCase()}${title.slice(1)} could not start.`);
    }
    handles[name] = handle;
    let queued = 0;
    const observer = new ResizeObserver(() => {
      if (queued) return;
      queued = requestAnimationFrame(() => { queued = 0; handle.resize(); });
    });
    observer.observe(host);
    observers.push(observer);
  };
  cleanup.push(() => observers.forEach((o) => o.disconnect()));

  for (const [name, m] of Object.entries(mounters)) place(name, panelOverride[name] || m.mount, m.host, m.title);
  for (const [name, m] of Object.entries(PANEL_MODULES)) {
    let mount = panelOverride[name];
    if (!mount) {
      try {
        mount = (await import(m.file)).mount;
        if (typeof mount !== "function") throw new Error("no mount function");
      } catch (e) {
        console.error(`GazeWake: ${name} could not be loaded`, e);
        mount = () => { throw e; };
      }
    }
    place(name, mount, m.host, m.title);
  }

  // ---- keyboard
  const onKey = makeKeyHandler(ctx, handles);
  const doc = root.ownerDocument || root;
  doc.addEventListener("keydown", onKey);
  cleanup.push(() => doc.removeEventListener("keydown", onKey));
  // A click with the mouse must not leave the focus on a button or link: Space would press it again instead of playing or pausing.
  // (Keyboard users still reach every control with Tab.)
  const onMouseDown = (ev) => { if (ev.button === 0 && ev.target.closest && ev.target.closest("button, a, .sb-track")) ev.preventDefault(); };
  doc.addEventListener("mousedown", onMouseDown);
  cleanup.push(() => doc.removeEventListener("mousedown", onMouseDown));
  // The same for check boxes and lists, also those of the other parts (follow playhead, colour the route by ...): after a choice made with the
  // mouse the focus is given up, so that Space and the arrow keys go to the player again. A choice made with the keyboard keeps its focus.
  let byPointer = false;
  const onPointer = () => { byPointer = true; };
  const onKeyPress = () => { byPointer = false; };
  const onChoice = (ev) => { if (byPointer && ev.target.matches && ev.target.matches('input[type="checkbox"], input[type="radio"], input[type="range"], select')) ev.target.blur(); };
  doc.addEventListener("pointerdown", onPointer, true);
  doc.addEventListener("keydown", onKeyPress, true);
  doc.addEventListener("change", onChoice, true);
  cleanup.push(() => {
    doc.removeEventListener("pointerdown", onPointer, true);
    doc.removeEventListener("keydown", onKeyPress, true);
    doc.removeEventListener("change", onChoice, true);
  });
  cleanup.push(() => clock.removeEventListener("problem", onProblem));

  // ---- ready
  doc.title = `${session.label} - GazeWake`;
  app.dataset.state = "ready";
  overlay.hidden = true;
  setSkipLink(true);
  if (params.has("t") && Number.isFinite(Number(params.get("t")))) clock.seek(Number(params.get("t")) * 1000, "address");
  say("info", `Loaded: ${data.world.length} video frames, ${data.gaze.t_ms.length} gaze samples, ${session.tracks.length} signal tracks.`);
  return { ctx, panels: handles, error: null, destroy };
}

if (document.getElementById("app")) {
  start().then(async (app) => {
    // End-to-end check of this very page (tools/e2e.py): only with ?e2e=1 AND a server started in self-test mode (it answers GET api/selftest).
    if (!app || !app.ctx || !new URLSearchParams(location.search).has("e2e")) return;
    try { await realApi.getJson("api/selftest"); } catch (e) { return; }
    (await import("../selftest/e2e.js")).run(app);
  });
}
