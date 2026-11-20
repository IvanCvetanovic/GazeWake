// The "Areas" tab of the analysis drawer: areas of interest on the scene picture (docs/FEATURES_SPEC.md, Areas). The person outlines a part of the picture
// (a shop window, a sign), GazeWake counts the gaze points that fall inside the outline, per stretch of the walk. This file is the TAB: the list of areas, the
// buttons of the editor, how saving is going, the numbers table, the CSV file and the heat map of one area. The DRAWING on the video is aoi_overlay.js, the document
// and its saving are aoi_model.js, the geometry is aoi_geometry.js; the numbers are made by the server (gazewake/aoi.py).
//
//   mount(host, ctx, options = {}) -> {resize(), destroy(), onShow(), onHide(), model, overlay}      (model and overlay: getters for the self-test and the page that joins the parts)
//   options (all for tests): createOverlay({ctx, model}) -> overlay | Promise, modelOptions (passed to createModel: debounceMs ...), refreshMs, requestDelay
//
// WHAT IT DOES WITH THE PAGE
//   * Gate. The tab shows its plain sentence and makes NO request (not for the areas, not for the annotations that the stretch list reads) unless the session
//     lists the feature: ctx.session.features must be a list that contains "aoi". (Stricter than the drawer, which shows every tab when the session has no list:
//     a tab that asked a server without the feature would print the misleading "this window was closed" text of a 404.)
//   * Video. ctx.scene is read lazily, by the overlay; the tab only asks overlay.state() (noVideo) and says "No video is shown" when there is none. The numbers,
//     the CSV and the heat map work without a video.
//   * Overlay contract (the other half of the editor, aoi_overlay.js; the tab loads it with a dynamic import so that a missing or broken file leaves the numbers working):
//       createOverlay({ ctx, model }) -> overlay          model = the aoi_model.js instance, already created and loaded
//       overlay.setVisible(bool)  beginNewArea()  finish()  cancel()  resize()  destroy()  state()  onState(fn) -> off
//       overlay.actions.sameShapeForStretch(stretch) | addKeyframeHere() | leavesPicture() | removeKeyframe() | prevKeyframe() | nextKeyframe()  -> {ok, message}
//       overlay.state() -> {mode: 'idle'|'drawing'|'editing', selectedId, cornersDrawn, hasKeyframeHere, present, canExtend, noVideo, message}
//       (optional members of the state: canRemoveKeyframe - a keyframe belongs to this frame, which "Remove this keyframe" removes; hasKeyframeHere is used when it is missing;
//        canComeBack; notice + noticeId - the sentence of the last thing that happened and a counter, for the screen reader line)
//     What the tab adds to that contract (all optional for the overlay, see OVERLAY_OPTIONAL; the real overlay has all three):
//       * sameShapeForStretch({t0_ms, t1_ms, label}) gets the stretch that is chosen in the stretch list of this tab (already cut to the recording; the ends are NOT
//         snapped to frame times: the area then covers the whole stretch), and overlay.setStretch({t0_ms, t1_ms} | null) is told whenever that choice changes.
//       * overlay.actions.comesBackHere() with state().canComeBack: the button "Area comes back here" exists only when the overlay has them.
//       * overlay.removeLastCorner() -> {ok, message}: the button "Remove last corner" exists only when the overlay has this function.
//   * Saving is the model's: the tab shows its status in plain words and offers "Try again", and after "saved somewhere else" the choice to put the kept-aside changes back.
//   * Numbers. GET api/rec/<rid>/aoi/metrics for the stretch of the stretch list (the same list as the Metrics tab); asked again when the stretch changes and
//     a little after the areas were SAVED (never while a drag is still being saved). The model flushes first, so the server never counts an older version.
//   * CSV. A button, not a link: the unsent changes are saved first, then the file is fetched through api.js (a failure has plain words) and handed to the browser.
//   * Heat map. GET api/rec/<rid>/aoi/heatmap for the chosen area, drawn with the colours and helpers of gazemap.js (rampColor, readColors, summarize).
//   * Imported areas (stage 4, DORMANT). Only when the server's answer for the areas (GET api/rec/<rid>/aoi, the one the model loads) carries an "imported" block, which it
//     does only when a folder "surfaces" with a table lies next to the recording's zip, the tab shows one more block, "Imported areas", and asks
//     GET api/rec/<rid>/aoi/imported for the numbers of the chosen stretch (the same list of stretches). Without that block the block stays hidden and NOTHING extra
//     is asked for. The numbers of the imported surfaces are never mixed with the areas you draw: they have their own table.
//
// WORDING. A gaze point is "inside the area"; the page never says that anyone "looked at" something. The standing sentences (the numbers rest on a gaze-to-picture
// match that has not been checked on real recordings; blinks are not counted) are written once, here, and left out of the notes that the server sends again.
import { KEEPALIVE_MAX_BYTES } from "./api.js";
import { NO_DATA, appendStylesheet, createPicker, createRequester, el, formatNumber, formatPercent, formatSeconds, isStaleError, plainError, windowText } from "./segments.js";
import { BINS, rampColor, readColors, summarize } from "./gazemap.js";
import { createModel } from "./aoi_model.js";
import { DENSITY_NOTE, MAX_LABEL_CHARS, MAX_POINTS, MIN_POINTS, PALETTE, cleanLabel, colorInfo, definedAtOneMomentOnly, deleteArea, displayName, documentBytes, keyframeCapacity, presenceRuns, renameArea } from "./aoi_geometry.js";

// ---------------------------------------------------------------- the words

/** The two standing sentences. They are the sentences of the server (api_aoi.CAVEAT_NOTE, aoi.BLINK_NOTE); the self-test compares them with a real answer. */
export const CAVEAT = "These numbers rest on a match between the gaze position and the camera picture that has not yet been checked on real recordings, so they may be off by some distance.";
export const BLINK = "Samples taken during blinks are not counted, even when the yellow dot is inside the outline.";

export const TEXT = {
  lead: "Outline a part of the picture, for example a shop window, and GazeWake counts the gaze points that fall inside the outline.",
  unavailable: "This GazeWake has no area tool, so there is nothing to show here. If you expected one, tell the person who set up GazeWake.",
  loading: "Loading your areas ...",
  noVideo: "No video is shown, so areas cannot be drawn or changed here. The numbers below still work.",
  noDrawing: "The drawing tools could not start, so areas cannot be drawn or changed here. The numbers below still work. Reload this page; if it happens again, tell the person who set up GazeWake.",
  noAreas: "You have not drawn an area yet. Pause the video, press \"New area\" and click three or more corners on the picture.",
  naming: "Name areas by what they are (for example \"shop window\"), not by who is there.",
  drawing: (`Click ${MIN_POINTS} to ${MAX_POINTS} corners on the picture, then press Finish or the Enter key. Escape cancels, Backspace removes the last corner. `
    + "Corners are placed and moved with the mouse, a pen or a finger; the keys can only finish, cancel or take back a corner."),
  choose: "Choose an area in the list to change it.",
  noStretch: "The chosen stretch lies outside the recording, so there is nothing to apply the shape to. Choose another stretch in the list further down.",
  actionFailed: "That did not work. Reload this page; if it happens again, tell the person who set up GazeWake.",
  conflict: (n) => `The areas were changed somewhere else (maybe in another GazeWake window), so the newer version has been loaded. Your own latest changes${n ? ` to ${n} area${n === 1 ? "" : "s"}` : ""} were kept aside: you can put them back or leave them out.`,
  pickerTitle: "Stretch of the recording for the numbers",
  noNumbers: "Draw an area to get numbers for it.",
  waitingNumbers: "The numbers are from before your latest change. They are worked out again a moment after the change is saved.",
  csvWhere: "The file is saved by your browser, in its download folder. It describes a real walk and holds the names you gave your areas: move it to your protected project folder and delete the download.",
  csvWhat: "One row for each stretch (the whole recording, the walk and each of your marks) and area, with a list of what the columns mean at the end.",
  csvUnsaved: "Your latest changes could not be saved yet, so the file was made from the last saved version of your areas.",
  heatLead: "Where the gaze points inside one area lay on the camera picture. The camera turns with the head, so this is not a position on the street.",
  heatNone: "Draw an area to see where the gaze points inside it lay on the camera picture.",
  importedTitle: "Imported areas",
  importedLead: "These numbers come from tables that the eye tracker's own software made for a surface it found in the video, for example a poster with markers. They are kept apart from the areas you draw.",
  importedNone: "No surface table could be used, so there are no imported numbers. The notes below say why.",
  help: [
    "An area counts only from its first keyframe to its last keyframe. Before the first and after the last it is not in view. Between two keyframes every corner moves in a straight line.",
    "To keep an area in view longer, go to a later frame and press \"Add keyframe here (copy nearest shape)\".",
    "To make an area leave the picture for a while: add a keyframe at the frame where it is back, then go back to the last frame where it is still in view and press \"Area leaves the picture after this frame\". It stays away until the next keyframe.",
    "To drag a corner: pause on a frame and drag a corner of the outline on the video. That frame becomes a keyframe.",
    "To take back a change to an area, use the Undo button. The keys Ctrl+Z and Ctrl+Y belong to the annotations.",
  ],
};

const FLAG = { instant: "defined at one moment only", absent: "not in view in this stretch" };
const STANDING = new Set([CAVEAT, BLINK]);

/** The names of the members of the overlay contract (the self-test checks the real overlay against these lists). */
export const OVERLAY_MEMBERS = ["setVisible", "beginNewArea", "finish", "cancel", "resize", "destroy", "state", "onState"];
export const OVERLAY_ACTIONS = ["sameShapeForStretch", "addKeyframeHere", "leavesPicture", "removeKeyframe", "prevKeyframe", "nextKeyframe"];
export const OVERLAY_OPTIONAL = ["removeLastCorner", "setStretch", "actions.comesBackHere"];

/** The names of the missing members of an overlay (an empty list when it keeps the contract). */
export function missingOverlayMembers(overlay) {
  if (!overlay || typeof overlay !== "object") return ["(no overlay)"];
  const out = OVERLAY_MEMBERS.filter((name) => typeof overlay[name] !== "function");
  const actions = overlay.actions && typeof overlay.actions === "object" ? overlay.actions : {};
  for (const name of OVERLAY_ACTIONS) if (typeof actions[name] !== "function") out.push(`actions.${name}`);
  return out;
}

/** True when the session says that the server has the areas feature (a list that holds "aoi"). */
export function aoiAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes("aoi");
}

// ---------------------------------------------------------------- the numbers: what is shown (one model for the screen, the copy and the tests)

/** The measures in the order they are shown. `key` is the field of the server's answer and the column of the CSV file (GazeWake's own names); `label` is the plain name. */
export const MEASURES = [
  { key: "keyframes", label: "Keyframes", kind: "count" },
  { key: "present_s", label: "Time in view", kind: "seconds" },
  { key: "valid_samples_present", label: "Counted gaze samples while in view", kind: "count" },
  { key: "hit_samples", label: "Gaze points inside the area", kind: "count" },
  { key: "share_of_view_in_area", label: "Share of the in-view samples that are inside the area", kind: "percent" },
  { key: "gaze_share_fraction", label: "Share of all counted samples that are inside the area", kind: "percent" },
  { key: "dwell_ms", label: "Dwell: time with the gaze point inside (ms)", kind: "number" },
  { key: "fixations_while_present", label: "Fixations while the area is in view", kind: "count" },
  { key: "total_fixations", label: "Fixations inside the area", kind: "count" },
  { key: "total_fixation_duration_ms", label: "Time of the fixations inside (ms)", kind: "number" },
  { key: "average_fixation_duration_ms", label: "Average fixation inside (ms)", kind: "number" },
  { key: "time_to_first_fixation_ms", label: "Time to the first fixation inside (ms)", kind: "number" },
  { key: "ttff_zero_ms", label: "That time is counted from (clock time)", kind: "clock" },
  { key: "visits", label: "Visits", kind: "count" },
  { key: "revisits", label: "Revisits", kind: "count" },
];

/** More areas than this are shown as ROWS (one row per area, the measures as columns); up to this many as COLUMNS. */
export const COLUMN_LIMIT = 3;

/** The measures of an imported surface: the fields of a drawn area without its keyframes, with the number of stretches in view first (the names of the server's answer). */
export const IMPORTED_MEASURES = [{ key: "stretches_in_view", label: "Stretches in view", kind: "count" }, ...MEASURES.filter((m) => m.key !== "keyframes")];

function cellText(measure, value, fmt) {
  if (typeof value !== "number" || !Number.isFinite(value)) return NO_DATA;
  switch (measure.kind) {
    case "count": return formatNumber(value, 0);
    case "seconds": return `${formatNumber(value)} s`;
    case "percent": return formatPercent(value);
    case "clock": {
      try { return fmt.local(value); } catch (e) { return NO_DATA; }
    }
    default: return formatNumber(value);
  }
}

/**
 * Everything that is shown for one answer of api/rec/<rid>/aoi/metrics, as plain texts. `areas` are the areas of the document the person works on (to tell "defined at
 * one moment only"), `colorOf(id)` gives a color key. Areas are matched by id, never by position: an area that is not saved yet is not in the answer.
 * -> {mode: 'columns'|'rows', span, gazeLine, rows: [{id, name, flag, colorKey, cells: [{key, label, text}]}], notes, how: [text], definitions: [{key, label, text}]}
 */
export function buildNumbers(answer, { areas = [], fmt = null, colorOf = () => null } = {}) {
  const local = new Map(areas.map((a) => [a.id, a]));
  const list = Array.isArray(answer.areas) ? answer.areas : [];
  const rows = list.map((a) => {
    const mine = local.get(a.id);
    const instant = mine ? definedAtOneMomentOnly(mine) : (a.keyframes === 1 && a.present_s === 0);
    return {
      id: a.id,
      name: displayName(a.label),
      flag: instant ? FLAG.instant : (a.present_s === 0 ? FLAG.absent : ""),
      colorKey: colorOf(a.id),
      cells: MEASURES.map((m) => ({ key: m.key, label: m.label, text: cellText(m, a[m.key], fmt) })),
    };
  });
  const w = answer.window || {};
  const g = answer.gaze || {};
  const defs = answer.definitions && typeof answer.definitions === "object" ? answer.definitions : {};
  const how = answer.how && typeof answer.how === "object" ? answer.how : {};
  return {
    mode: rows.length > COLUMN_LIMIT ? "rows" : "columns",
    span: fmt ? windowText(fmt, w.t0_ms, w.t1_ms, w.duration_s) : "",
    gazeLine: Number.isFinite(g.samples) && Number.isFinite(g.valid)
      ? `${formatNumber(g.samples, 0)} gaze sample${g.samples === 1 ? "" : "s"} in this stretch; ${formatNumber(g.valid, 0)} count (glasses worn, eyes found, no blink, inside the picture).` : "",
    rows,
    notes: (Array.isArray(answer.notes) ? answer.notes : []).map(String).filter((n) => !STANDING.has(n)),
    how: ["hits", "dwell", "fixations"].map((k) => how[k]).filter((s) => typeof s === "string" && s),
    definitions: MEASURES.filter((m) => typeof defs[m.key] === "string").map((m) => ({ key: m.key, label: m.label, text: defs[m.key] })),
  };
}

/** The same numbers as plain text, for pasting into an email or a document. */
export function numbersToText(num, label) {
  const lines = [`GazeWake: numbers for the areas, stretch "${label}"`, num.span, ""];
  for (const r of num.rows) {
    lines.push(`Area: ${r.name}${r.flag ? ` (${r.flag})` : ""}`);
    for (const c of r.cells) lines.push(`${c.label}: ${c.text}`);
    lines.push("");
  }
  if (num.gazeLine) lines.push(num.gazeLine);
  lines.push(BLINK, CAVEAT);
  for (const n of num.notes) lines.push(`- ${n}`);
  return lines.join("\n") + "\n";
}

/**
 * Everything that is shown for one answer of api/rec/<rid>/aoi/imported, as plain texts (the self-test and the page use this one model).
 * -> {span, gazeLine, rows: [{id, name, cells: [{key, label, text}], files: [text]}], notes, how: [text], definitions: [{key, label, text}]}
 */
export function buildImported(answer, { fmt = null } = {}) {
  const a = answer && typeof answer === "object" ? answer : {};
  const list = Array.isArray(a.surfaces) ? a.surfaces : [];
  const w = a.window || {};
  const g = a.gaze || {};
  const defs = a.definitions && typeof a.definitions === "object" ? a.definitions : {};
  const how = a.how && typeof a.how === "object" ? a.how : {};
  const fileLines = (s) => {
    const out = [];
    const files = s.files && typeof s.files === "object" ? s.files : {};
    for (const [kind, word] of [["gaze", "gaze"], ["fixations", "fixation"]]) {
      const f = files[kind];
      if (!f || typeof f !== "object") continue;
      out.push(`${displayName(s.label)}, ${word} table: ${formatNumber(f.used_rows, 0)} of ${formatNumber(f.rows, 0)} rows used; ${formatNumber(f.on_surface, 0)} of those on the surface.`);
    }
    return out;
  };
  return {
    span: fmt ? windowText(fmt, w.t0_ms, w.t1_ms, w.duration_s) : "",
    gazeLine: Number.isFinite(g.samples) && Number.isFinite(g.valid)
      ? `${formatNumber(g.samples, 0)} gaze sample${g.samples === 1 ? "" : "s"} in this stretch; ${formatNumber(g.valid, 0)} count (glasses worn, eyes found, no blink, inside the picture).` : "",
    rows: list.map((s) => ({
      id: String(s.id),
      name: displayName(s.label),
      cells: IMPORTED_MEASURES.map((m) => ({ key: m.key, label: m.label, text: cellText(m, s[m.key], fmt) })),
      files: fileLines(s),
    })),
    notes: (Array.isArray(a.notes) ? a.notes : []).map(String),
    how: ["hits", "dwell", "fixations"].map((k) => how[k]).filter((t) => typeof t === "string" && t),
    definitions: IMPORTED_MEASURES.filter((m) => typeof defs[m.key] === "string").map((m) => ({ key: m.key, label: m.label, text: defs[m.key] })),
  };
}

// ---------------------------------------------------------------- what the buttons may do (a function of the overlay's state, so that the self-test can drive it)

/** The state of an overlay that is not there (yet). */
const NO_OVERLAY = { mode: "idle", selectedId: null, cornersDrawn: 0, hasKeyframeHere: false, present: false, canExtend: false, noVideo: false, message: "" };

/** The sentence under the buttons: what is true of the frame that is showing, for the selected area. */
export function describeFrame(st, hasSelected) {
  if (st.noVideo) return TEXT.noVideo;
  if (st.mode === "drawing") return st.message || `${TEXT.drawing}${st.cornersDrawn ? ` (${st.cornersDrawn} corner${st.cornersDrawn === 1 ? "" : "s"} so far.)` : ""}`;
  if (!hasSelected) return st.message || TEXT.choose;
  if (st.message) return st.message;
  if (st.hasKeyframeHere) return "This frame is a keyframe of the area. Drag a corner on the video to move it.";
  if (st.present) return "The area is in view at this frame. Drag a corner on the video, or press \"Add keyframe here\", to make this frame a keyframe.";
  return st.canExtend
    ? "The area is not in view at this frame; its nearest shape is drawn dashed. Press \"Add keyframe here (copy nearest shape)\" to bring it into view, or drag a corner of the dashed shape."
    : "The area is not in view at this frame.";
}

// ---------------------------------------------------------------- small helpers

const AOI_STYLE_URL = new URL("../css/aoi.css", import.meta.url).href;

/** Adds the stylesheet of this tab to the page once (like segments.js does for metrics.css). */
function appendAoiStylesheet(doc) {
  const have = Array.from(doc.querySelectorAll('link[rel~="stylesheet"]')).find((l) => l.href === AOI_STYLE_URL);
  if (have) return have;
  const link = doc.createElement("link");
  link.rel = "stylesheet";
  link.href = AOI_STYLE_URL;
  doc.head.appendChild(link);
  return link;
}

/** A small colored square. The colors come from the palette of aoi_geometry.js (the very values the outlines on the video use); the stylesheet picks the light or the dark one. */
function swatch(colorKey) {
  const s = el("span", "ao-swatch");
  const info = colorInfo(colorKey) || PALETTE[0];
  s.style.setProperty("--sw-light", info.light);
  s.style.setProperty("--sw-dark", info.dark);
  s.dataset.color = info.key;
  s.setAttribute("aria-hidden", "true");
  return s;
}

function button(text, action, help) {
  const b = el("button", "mt-button ao-button", text);
  b.type = "button";
  b.dataset.action = action;
  b.dataset.help = help || "";
  if (help) b.title = help;
  return b;
}

const safe = (fn, fallback = "") => { try { return fn(); } catch (e) { return fallback; } };

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  const doc = host.ownerDocument;
  const root = el("div", "ao-root");
  host.appendChild(root);

  // The gate comes before anything is built, and before the style sheets are linked (the one sentence needs none): the stretch list and the model each ask the
  // server for something the moment they exist.
  if (!aoiAvailable(ctx.session)) {
    root.append(el("p", "ao-unavailable", TEXT.unavailable));
    return { resize() {}, onShow() {}, onHide() {}, destroy() { host.textContent = ""; } };
  }
  appendStylesheet(doc);
  const ownSheet = appendAoiStylesheet(doc);

  const uid = `ao-${Math.random().toString(36).slice(2, 8)}`;
  const rid = ctx.session.rid;
  const prefs = ctx.api && ctx.api.prefs;
  const cleanup = [];
  let destroyed = false;
  let visible = !host.closest("[hidden]");
  let overlay = null;
  let overlayFailed = false;
  let picker = null;
  let numbers = null;                  // {num, segment, revision} of the answer on screen
  let numbersRevision = null;          // the revision the last question was asked for
  let heatKey = "";
  let heat = null;                     // {answer, words, area}
  let refreshTimer = 0;
  let renderSig = { list: "", selected: "", notes: "" };
  let nameSynced = null;               // the name the box agrees with: the area's name when the box was last written, or what the person's typing made it
  const refreshMs = options.refreshMs ?? 700;

  // ---- the model (the document, undo, saving). Colors are a view setting; the browser may remember them (ids and color names only, bounded).
  const COLOR_PREF = "aoi.colors";
  const COLOR_MAX = 200;
  const colorStore = prefs ? {
    load: () => { const v = prefs.get(COLOR_PREF, null); return v && typeof v === "object" ? v : null; },
    save: (map) => {
      const merged = { ...(prefs.get(COLOR_PREF, null) || {}), ...map };
      const keys = Object.keys(merged);
      for (const k of keys.slice(0, Math.max(0, keys.length - COLOR_MAX))) delete merged[k];
      prefs.set(COLOR_PREF, merged);
    },
  } : undefined;
  // Stage 4 (dormant): the model keeps only what it needs of the server's answer for the areas, so the answer is looked at on its way through. Without an "imported" block
  // in it (the server adds one only when a folder "surfaces" with a table lies next to the zip) nothing below ever runs or asks for anything.
  const imported = { known: false, signature: "", num: null };
  const aoiPath = `api/rec/${rid}/aoi`;
  const getAreas = async (path) => {
    const answer = await ctx.api.getJson(path);
    if (path === aoiPath) learnImported(answer);
    return answer;
  };
  const model = createModel({ getJson: getAreas, putJson: (path, body) => ctx.api.putJson(path, body), rid, colors: colorStore, ...(options.modelOptions || {}) });

  // ================================================================ the page
  const lead = el("p", "ao-lead", TEXT.lead);
  const caveat = el("p", "ao-caveat", CAVEAT);
  const noVideoNote = el("p", "ao-note ao-novideo", TEXT.noVideo);
  noVideoNote.hidden = true;
  const noDrawingNote = el("p", "ao-note ao-novideo", TEXT.noDrawing);
  noDrawingNote.hidden = true;

  function section(title, cls) {
    const s = el("section", `mt-group ao-group ${cls}`);
    const h = el("h3", "mt-group-title", title);
    h.id = `${uid}-${cls}`;
    s.setAttribute("aria-labelledby", h.id);
    s.appendChild(h);
    return { s, h };
  }

  // ---- the editor
  const edit = section("Draw and change areas", "ao-edit");
  const loadBox = el("div", "ao-loadbox");
  const loadText = el("span", "ao-loadtext");
  const loadRetry = button("Try again", "load-again");
  loadBox.append(loadText, loadRetry);
  loadBox.setAttribute("role", "status");

  const saveLine = el("div", "ao-save");
  const saveText = el("span", "ao-save-text");
  const saveRetry = button("Try again", "save-again", "Send your latest changes to GazeWake again.");
  saveRetry.hidden = true;
  saveLine.append(saveText, saveRetry);
  const live = el("div", "sr-only");                                       // announced: only the settled states, not every "Saving ..."
  live.setAttribute("role", "status");
  live.setAttribute("aria-live", "polite");
  const liveDraw = el("div", "sr-only");                                   // announced: what the drawing tools say after a key (a refusal, a finished area ...); the buttons have their own lines
  liveDraw.setAttribute("role", "status");
  liveDraw.setAttribute("aria-live", "polite");
  const savedNotes = el("div", "ao-modelnotes");                           // what the server says about the saved areas (a damaged file set aside, areas drawn on another picture size)
  savedNotes.setAttribute("role", "status");
  savedNotes.hidden = true;

  const conflictBox = el("div", "ao-conflict");
  conflictBox.setAttribute("role", "alert");
  conflictBox.hidden = true;
  const conflictText = el("p", "ao-conflict-text");
  const conflictButtons = el("div", "ao-buttons");
  const putBack = button("Put my changes back", "put-back", "Combine the changes you kept aside with the newer areas.");
  const leaveOut = button("Leave them out", "leave-out", "Forget the changes you kept aside and keep the newer areas.");
  conflictButtons.append(putBack, leaveOut);
  conflictBox.append(conflictText, conflictButtons);

  const drawBar = el("div", "ao-buttons ao-drawbar");
  drawBar.setAttribute("role", "group");
  drawBar.setAttribute("aria-label", "Draw a new area");
  const bNew = button("New area", "new-area", "Start a new area: click its corners on the picture.");
  const bFinish = button("Finish", "finish", "Close the outline and make the area (the Enter key does the same).");
  const bCancel = button("Cancel drawing", "cancel", "Throw away the corners clicked so far (the Escape key does the same).");
  const bCorner = button("Remove last corner", "remove-corner", "Take back the corner clicked last (the Backspace key does the same).");
  bCorner.hidden = true;
  bFinish.hidden = true;
  bCancel.hidden = true;
  drawBar.append(bNew, bFinish, bCancel, bCorner);

  // What is going on and what the last action answered, in two places: under the drawing buttons (drawing, or no area chosen) and inside the panel of the chosen area.
  // The answer lines are live regions of their own (a line that is moved is not announced); the third one belongs to the file button further down.
  const makeAnswerLine = (place) => { const p = el("p", "ao-feedback"); p.setAttribute("role", "status"); p.hidden = true; p.dataset.place = place; return p; };
  const makeHint = (place) => { const p = el("p", place === "edit" ? "ao-hint ao-keyhint" : "ao-hint"); p.dataset.place = place; return p; };
  const hint = makeHint("draw");
  const feedback = makeAnswerLine("draw");
  const keyHint = makeHint("edit");
  const keyFeedback = makeAnswerLine("edit");
  const csvFeedback = makeAnswerLine("csv");

  const empty = el("p", "ao-empty", TEXT.noAreas);
  empty.hidden = true;
  const list = el("ul", "ao-list");
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", "Your areas");
  list.tabIndex = 0;
  list.hidden = true;
  const nodes = new Map();

  const detail = el("div", "ao-selected");
  detail.hidden = true;
  detail.setAttribute("role", "group");
  detail.setAttribute("aria-label", "The chosen area");
  const nameRow = el("div", "ao-field ao-namerow");
  const nameLabel = el("label", "ao-label", "Name");
  const nameInput = el("input", "ao-input");
  nameInput.type = "text";
  nameInput.id = `${uid}-name`;
  nameInput.autocomplete = "off";
  nameInput.spellcheck = false;
  nameInput.maxLength = MAX_LABEL_CHARS;
  nameLabel.htmlFor = nameInput.id;
  nameRow.append(nameLabel, nameInput);
  const nameHelp = el("p", "mt-small ao-help", TEXT.naming);
  const colorRow = el("div", "ao-field");
  const colorLabel = el("label", "ao-label", "Color");
  const colorSelect = el("select", "ao-select");
  colorSelect.id = `${uid}-color`;
  colorLabel.htmlFor = colorSelect.id;
  for (const c of PALETTE) colorSelect.appendChild(new Option(c.name, c.key));
  const colorSwatchBox = el("span", "ao-swatchbox");
  colorRow.append(colorLabel, colorSelect, colorSwatchBox);

  const keyBar = el("div", "ao-buttons ao-keybar");
  keyBar.setAttribute("role", "group");
  keyBar.setAttribute("aria-label", "Keyframes of the chosen area");
  const bPrev = button("Previous keyframe", "prev-keyframe", "Go to the frame of the keyframe before this one.");
  const bNext = button("Next keyframe", "next-keyframe", "Go to the frame of the next keyframe.");
  const bAdd = button("Add keyframe here (copy nearest shape)", "add-keyframe", "Make this frame a keyframe. Where the area is in view its outline stays as it is; where it is not, the nearest shape is copied.");
  const bSame = button("Same shape for the whole stretch", "same-shape", "Keep the shape of the area unchanged for the whole stretch chosen in the list further down.");
  const bLeaves = button("Area leaves the picture after this frame", "leaves", "From just after this frame the area is out of view until its next keyframe.");
  const bBack = button("Area comes back here", "comes-back", "The area is out of view after its last keyframe and comes back at this frame, with a copy of its last shape.");
  bBack.hidden = true;
  const bRemoveKf = button("Remove this keyframe", "remove-keyframe", "Take away the keyframe at this frame.");
  keyBar.append(bPrev, bNext, bAdd, bSame, bLeaves, bBack, bRemoveKf);
  const stretchHint = el("p", "mt-small ao-stretch");
  const bDelete = button("Delete area", "delete-area", "Delete this area. You can bring it back with Undo.");
  bDelete.classList.add("ao-danger");
  const densityNote = el("p", "mt-small ao-densitynote", DENSITY_NOTE);        // visible where the keyframes are set, not only in the help
  detail.append(nameRow, nameHelp, colorRow, keyHint, keyBar, keyFeedback, stretchHint, densityNote, bDelete);

  const undoBar = el("div", "ao-buttons ao-undobar");
  undoBar.setAttribute("role", "group");
  undoBar.setAttribute("aria-label", "Undo and redo");
  const bUndo = button("Undo", "undo");
  const bRedo = button("Redo", "redo");
  undoBar.append(bUndo, bRedo);

  const helpBox = el("details", "ao-details");
  const helpSummary = el("summary", "", "How keyframes work");
  const helpBody = el("div", "ao-helpbody");
  for (const p of TEXT.help) helpBody.appendChild(el("p", "mt-small", p));
  const densityLine = el("p", "mt-small ao-density");
  helpBody.append(el("p", "mt-small", DENSITY_NOTE), densityLine);
  helpBox.append(helpSummary, helpBody);

  edit.s.append(loadBox, saveLine, savedNotes, live, liveDraw, conflictBox, drawBar, hint, feedback, empty, list, detail, undoBar, helpBox);

  // ---- the numbers
  const numbersGroup = section("Numbers for a stretch of the walk", "ao-numbers");
  const pickHost = el("div", "mt-pick");
  const windowLine = el("p", "mt-window");                                  // (not a live region: it is rewritten after every save, and announcing it each time is noise)
  const walkNote = el("p", "mt-walknote");
  walkNote.hidden = true;
  const status = el("div", "mt-status");                                    // "Computing ..." (not announced: it comes after every save)
  const errorBox = el("div", "mt-error");
  errorBox.setAttribute("role", "alert");
  errorBox.hidden = true;
  const errorText = el("span", "mt-error-text");
  const retry = el("button", "mt-button", "Try again");
  retry.type = "button";
  errorBox.append(errorText, retry);
  const staleLine = el("p", "mt-small ao-stale", TEXT.waitingNumbers);
  staleLine.hidden = true;
  const result = el("div", "mt-result ao-result");
  const gazeLine = el("p", "mt-small ao-gazeline");
  const howBox = el("div", "ao-how");
  const blinkLine = el("p", "mt-small ao-blink", BLINK);
  const notesBox = el("div", "mt-notes-box");
  const defsBox = el("details", "ao-details");
  defsBox.hidden = true;
  const actions = el("div", "mt-actions");
  const copy = el("button", "mt-button", "Copy as text");
  copy.type = "button";
  copy.disabled = true;
  const download = button("Download area numbers (CSV)", "download-csv", TEXT.csvWhat);
  actions.append(copy, download);
  const where = el("p", "mt-small", TEXT.csvWhere);
  const fallback = el("div", "mt-fallback");
  fallback.hidden = true;
  const fallbackLabel = el("label", "", "Your browser did not allow copying. The text is selected: press Ctrl+C to copy it.");
  const area = el("textarea", "mt-textarea");
  area.readOnly = true;
  area.rows = 8;
  area.id = `${uid}-text`;
  fallbackLabel.htmlFor = area.id;
  fallback.append(fallbackLabel, area);
  numbersGroup.s.append(pickHost, windowLine, walkNote, status, errorBox, staleLine, result, gazeLine, howBox, blinkLine, notesBox, defsBox, actions, csvFeedback, where, fallback);

  // ---- the heat map
  const heatGroup = section("Where the gaze points inside an area lay", "ao-heat");
  const heatLead = el("p", "gz-lead", TEXT.heatLead);
  const heatControls = el("div", "ao-field");
  const heatLabel = el("label", "ao-label", "Area");
  const heatSelect = el("select", "ao-select");
  heatSelect.id = `${uid}-heat`;
  heatLabel.htmlFor = heatSelect.id;
  heatControls.append(heatLabel, heatSelect);
  const heatStatus = el("div", "mt-status");
  const heatError = el("div", "mt-error");
  heatError.setAttribute("role", "alert");
  heatError.hidden = true;
  const heatErrorText = el("span", "mt-error-text");
  const heatRetry = el("button", "mt-button", "Try again");
  heatRetry.type = "button";
  heatError.append(heatErrorText, heatRetry);
  const figure = el("figure", "gz-figure ao-figure");
  const stage = el("div", "gz-stage");
  const canvas = el("canvas", "gz-canvas");
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "Heat map of the gaze points inside the area. Not loaded yet.");
  stage.appendChild(canvas);
  const summary = el("figcaption", "gz-summary");
  summary.id = `${uid}-heatsummary`;
  canvas.setAttribute("aria-describedby", summary.id);
  const legend = el("div", "gz-legend");
  const legendName = el("span", "gz-legend-name", "Gaze points in a cell:");
  const legendLow = el("span", "gz-legend-low", "0");
  const bar = el("canvas", "gz-legend-bar");
  bar.width = 160;
  bar.height = 12;
  bar.setAttribute("aria-hidden", "true");
  const legendHigh = el("span", "gz-legend-high");
  legend.append(legendName, legendLow, bar, legendHigh);
  legend.hidden = true;
  figure.append(stage, legend, summary);
  const heatEmpty = el("p", "ao-empty", TEXT.heatNone);
  heatGroup.s.append(heatLead, heatControls, heatStatus, heatError, figure, heatEmpty);

  // ---- the imported surfaces (hidden; shown only when the server says there are some)
  const importedGroup = section(TEXT.importedTitle, "ao-imported");
  importedGroup.s.hidden = true;
  const impLead = el("p", "gz-lead", TEXT.importedLead);
  const impWindow = el("p", "mt-window");
  const impStatus = el("div", "mt-status");
  const impError = el("div", "mt-error");
  impError.setAttribute("role", "alert");
  impError.hidden = true;
  const impErrorText = el("span", "mt-error-text");
  const impRetry = el("button", "mt-button", "Try again");
  impRetry.type = "button";
  impError.append(impErrorText, impRetry);
  const impResult = el("div", "mt-result ao-result");
  const impGaze = el("p", "mt-small ao-gazeline");
  const impHow = el("div", "ao-how");
  const impFiles = el("div", "mt-notes-box");
  const impNotes = el("div", "mt-notes-box");
  const impDefs = el("details", "ao-details");
  impDefs.hidden = true;
  importedGroup.s.append(impLead, impWindow, impStatus, impError, impResult, impGaze, impHow, impFiles, impNotes, impDefs);

  root.append(lead, caveat, noVideoNote, noDrawingNote, edit.s, numbersGroup.s, heatGroup.s, importedGroup.s);

  // ================================================================ the overlay
  const ovState = () => {
    if (!overlay) return { ...NO_OVERLAY, noVideo: !ctx.scene };
    try {
      return { ...NO_OVERLAY, ...overlay.state() };
    } catch (e) {
      console.error("GazeWake: the drawing tools gave no state", e);
      return { ...NO_OVERLAY, noVideo: true };
    }
  };

  let overlayStarting = false;
  let hasRemoveCorner = false;
  let hasComeBack = false;
  let feedbackFrom = "";                // "overlay" while the feedback line shows the answer of an overlay action (it goes when the overlay says something else)
  /** Makes the overlay once the areas are loaded (the contract hands it a loaded model). A failure leaves the rest of the tab working. */
  async function ensureOverlay() {
    if (overlay || overlayStarting || overlayFailed || destroyed || !model.loaded) return;
    overlayStarting = true;
    try {
      let made;
      if (typeof options.createOverlay === "function") made = await options.createOverlay({ ctx, model });
      else made = (await import("./aoi_overlay.js")).createOverlay({ ctx, model });
      if (destroyed) { if (made && typeof made.destroy === "function") made.destroy(); return; }
      const missing = missingOverlayMembers(made);
      if (missing.length) throw new Error(`the drawing tools lack: ${missing.join(", ")}`);
      overlay = made;
      cleanup.push(overlay.onState(() => {
        const st = ovState();
        if (feedbackFrom === "overlay" && st.message !== shownAnswer()) say("");                      // the overlay has moved on: its last answer is old
        updateButtons();
        announce(st);
        followFocus(st);
      }) || (() => {}));
      overlay.setVisible(visible);
      hasRemoveCorner = typeof overlay.removeLastCorner === "function";
      hasComeBack = !!overlay.actions && typeof overlay.actions.comesBackHere === "function";
      pushStretch();
    } catch (e) {
      console.error("GazeWake: the drawing tools could not start", e);
      overlay = null;
      overlayFailed = true;
    } finally {
      overlayStarting = false;
    }
    updateButtons();
  }

  /** What the drawing tools say after a key press (a refusal, a finished area) is read out once; what a button answers is already read out by the line beside the button. */
  let lastNoticeId = 0;
  function announce(st) {
    if (!st.noticeId || st.noticeId === lastNoticeId) return;
    lastNoticeId = st.noticeId;
    const text = st.notice;
    if (!text) return;
    liveDraw.textContent = "";                                              // (the same sentence twice in a row is a change only when the line is emptied first)
    setTimeout(() => { if (!destroyed && text !== shownAnswer()) liveDraw.textContent = text; }, 40);
  }

  /** The canvas takes the keyboard focus while an area is drawn and gives it up when the drawing or the editing ends (to nothing: the page is left at its start). Give it
   *  back to the control the person was at before (the "New area" button, the list), unless they have gone somewhere else meanwhile. */
  let focusMode = "idle";
  let focusBack = null;
  function followFocus(st) {
    const was = focusMode;
    focusMode = st.mode;
    const now = doc.activeElement;
    if (was === "idle" && st.mode !== "idle") {
      focusBack = now && now !== doc.body && !(now.classList && now.classList.contains("aoi-layer")) ? now : null;
    } else if (was !== "idle" && st.mode === "idle") {
      const back = focusBack;
      focusBack = null;
      if (back && back.isConnected && !back.disabled && (!now || now === doc.body)) {
        try { back.focus({ preventScroll: true }); } catch (e) { /* an element that cannot take the focus keeps the page as it is */ }
      }
    }
  }

  // ================================================================ rendering: the editor
  function areaSummary(a) {
    const n = a.keyframes.length;
    const kf = `${n} keyframe${n === 1 ? "" : "s"}`;
    if (definedAtOneMomentOnly(a)) return `${kf}, ${FLAG.instant}`;
    const runs = presenceRuns(a);
    const total = runs.reduce((s, [x, y]) => s + (y - x), 0) / 1000;
    if (runs.length === 1) return `${kf}, in view from ${safe(() => ctx.fmt.local(runs[0][0]), "?")} to ${safe(() => ctx.fmt.local(runs[0][1]), "?")} (${formatSeconds(total)})`;
    return `${kf}, in view in ${runs.length} spans (${formatSeconds(total)} in all)`;
  }

  function renderList() {
    const areas = model.areas;
    const sig = areas.map((a) => `${a.id}|${a.label}|${areaSummary(a)}|${model.colorOf(a.id)}|${a.id === model.selectedId}`).join("\n");
    empty.hidden = areas.length > 0 || !model.loaded;
    list.hidden = !areas.length;
    if (sig === renderSig.list) return;
    renderSig.list = sig;
    list.textContent = "";                                                 // (the rows are made new at once, with no layout in between: the list keeps its scroll position by itself)
    nodes.clear();
    for (const a of areas) {
      const li = el("li", "ao-item");
      li.id = `${uid}-a-${a.id}`;
      li.setAttribute("role", "option");
      li.dataset.id = a.id;
      li.setAttribute("aria-selected", String(a.id === model.selectedId));
      const text = el("span", "ao-item-text");
      text.append(el("strong", "ao-item-name", displayName(a.label)), el("span", "ao-item-detail", areaSummary(a)));
      li.append(swatch(model.colorOf(a.id)), text);
      nodes.set(a.id, li);
      list.appendChild(li);
    }
    const chosen = nodes.get(model.selectedId);
    if (chosen) list.setAttribute("aria-activedescendant", chosen.id);
    else list.removeAttribute("aria-activedescendant");
    revealChosen();
  }

  /** Scrolls the list (not the drawer) just enough for the chosen row to be seen: the box holds about three rows. */
  function revealChosen() {
    const row = nodes.get(model.selectedId);
    if (!row || list.hidden || !list.clientHeight) return;
    const box = list.getBoundingClientRect();
    const at = row.getBoundingClientRect();
    const top = box.top + list.clientTop;
    const bottom = top + list.clientHeight;
    if (at.top < top) list.scrollTop -= top - at.top;
    else if (at.bottom > bottom) list.scrollTop += at.bottom - bottom;
  }

  function renderModelNotes() {
    const sig = model.notes.join("\n");
    if (sig === renderSig.notes) return;
    renderSig.notes = sig;
    savedNotes.textContent = "";
    for (const n of model.notes) savedNotes.appendChild(el("p", "ao-modelnote", n));
    savedNotes.hidden = !model.notes.length;
  }

  function renderSelected() {
    const a = model.selected;
    detail.hidden = !a;
    if (!a) { renderSig.selected = ""; return; }
    const color = model.colorOf(a.id);
    const sig = `${a.id}|${a.label}|${color}`;
    if (sig !== renderSig.selected) {
      renderSig.selected = sig;
      // The box is left alone while the person types in it, unless the area's name changed some other way (a newer version after "saved elsewhere", Undo): then it shows the name the area has.
      if (doc.activeElement !== nameInput || nameInput.dataset.id !== a.id || a.label !== nameSynced) nameInput.value = a.label;
      nameSynced = a.label;
      nameInput.dataset.id = a.id;
      colorSelect.value = color;
      colorSwatchBox.textContent = "";
      colorSwatchBox.appendChild(swatch(color));
    }
  }

  function renderStatus() {
    const s = model.status;
    saveText.textContent = s.text;
    saveLine.dataset.state = s.state;
    saveRetry.hidden = !(s.state === "error" && !model.stale);
    if (s.state === "saved" || s.state === "error" || s.state === "conflict") live.textContent = s.text;
    if (s.state === "saved" && model.loaded) scheduleRefresh(refreshMs);
  }

  function renderConflict() {
    const y = model.yourChanges;
    conflictBox.hidden = !y;
    if (y) conflictText.textContent = TEXT.conflict(y.count);
  }

  function renderLoad() {
    const waiting = !model.loaded;
    loadBox.hidden = !waiting;
    saveLine.hidden = waiting;
    if (!waiting) return;
    loadText.textContent = model.loadError || TEXT.loading;
    loadRetry.hidden = !model.loadError;
    loadBox.classList.toggle("is-error", !!model.loadError);
  }

  function stretch() {
    const seg = picker && picker.get();
    if (!seg) return null;
    const t0 = Math.max(0, seg.t0_ms), t1 = Math.min(ctx.session.duration_ms, seg.t1_ms);
    return t1 > t0 ? { t0_ms: t0, t1_ms: t1, label: seg.label } : null;
  }

  /** Tells the overlay which stretch "Same shape for the whole stretch" uses (it also gets the stretch with every call). */
  function pushStretch() {
    if (overlay && typeof overlay.setStretch === "function") {
      const seg = stretch();
      try { overlay.setStretch(seg ? { t0_ms: seg.t0_ms, t1_ms: seg.t1_ms } : null); } catch (e) { console.error(e); }
    }
  }

  function updateButtons() {
    if (destroyed) return;
    const st = ovState();
    const areas = model.areas;
    const sel = model.selected;
    const drawing = st.mode === "drawing";
    const limits = model.limits || {};
    noVideoNote.hidden = !(st.noVideo && !overlayFailed);
    noDrawingNote.hidden = !overlayFailed;
    const base = !model.loaded ? "The areas have not loaded yet." : overlayFailed ? "The drawing tools could not start." : !overlay ? "The drawing tools are starting." : st.noVideo ? "No video is shown." : "";
    const needArea = !sel ? "Choose an area in the list first." : drawing ? "Finish or cancel the drawing first." : "";
    const set = (b, reason) => {
      b.disabled = !!reason;
      b.title = reason || b.dataset.help || "";
    };
    set(bNew, base || (drawing ? "You are drawing an area already." : (areas.length >= (limits.areas || 30) ? `There are ${areas.length} areas, the most GazeWake keeps. Delete one first.` : "")));
    set(bFinish, base || (drawing ? (st.cornersDrawn < MIN_POINTS ? `Click at least ${MIN_POINTS} corners first.` : "") : "You are not drawing an area."));
    set(bCancel, base || (drawing ? "" : "You are not drawing an area."));
    set(bCorner, base || (drawing ? (st.cornersDrawn ? "" : "No corner has been clicked yet.") : "You are not drawing an area."));
    bFinish.hidden = !drawing;                                             // these three are shown only while an area is being drawn
    bCancel.hidden = !drawing;
    bCorner.hidden = !drawing || !hasRemoveCorner;
    set(bPrev, base || needArea);
    set(bNext, base || needArea);
    set(bAdd, base || needArea || (st.hasKeyframeHere ? "This frame is a keyframe already." : ""));
    set(bSame, base || needArea || (stretch() ? "" : TEXT.noStretch));
    set(bLeaves, base || needArea || (st.present ? "" : "The area is not in view at this frame."));
    bBack.hidden = !hasComeBack;
    set(bBack, base || needArea || (st.canComeBack ? "" : "This works only after the last keyframe of the area."));
    set(bRemoveKf, base || needArea || ((st.canRemoveKeyframe ?? st.hasKeyframeHere) ? "" : "There is no keyframe at this frame."));
    set(bDelete, !sel ? "Choose an area in the list first." : (drawing ? "Finish or cancel the drawing first." : ""));
    nameInput.disabled = !sel || drawing;
    colorSelect.disabled = !sel;
    bUndo.disabled = !model.canUndo;
    bUndo.textContent = model.canUndo && model.undoLabel ? `Undo: ${model.undoLabel}` : "Undo";
    bUndo.title = model.canUndo ? "Take back your last change to the areas. (The keys Ctrl+Z and Ctrl+Y belong to the annotations.)" : "There is nothing to take back.";
    bRedo.disabled = !model.canRedo;
    bRedo.textContent = model.canRedo && model.redoLabel ? `Redo: ${model.redoLabel}` : "Redo";
    bRedo.title = model.canRedo ? "Do again what you took back." : "There is nothing to do again.";
    const sentence = !model.loaded || overlayFailed || (!areas.length && st.mode !== "drawing" && !st.message) ? "" : describeFrame(st, !!sel);
    const here = !drawing && sel ? "edit" : "draw";
    hint.textContent = here === "draw" ? sentence : "";
    keyHint.textContent = here === "edit" ? sentence : "";
    syncHints();
    const seg = stretch();
    stretchHint.textContent = seg ? `"Same shape for the whole stretch" uses the stretch chosen further down: ${seg.label}.` : "";
    stretchHint.hidden = !sel;
  }

  /** How much room the areas take in the saved file (worked out when the areas change, not at every step of the video: the size of a big document costs a few milliseconds). */
  function renderDensity() {
    const used = model.usage();
    densityLine.textContent = used
      ? `About ${formatNumber(keyframeCapacity(4, model.limits), 0)} keyframes of a four-cornered area fit into the saved file (all areas together); ${formatPercent(used.fraction, 0)} of the room is used now.` : "";
  }

  function renderAll() {
    if (destroyed) return;
    renderLoad();
    renderModelNotes();
    renderList();
    renderSelected();
    renderStatus();
    renderConflict();
    updateButtons();
    renderDensity();
    renderHeatChoices();
  }

  /** Where the person is working: "edit" (an area is chosen and nothing is being drawn) or "draw". */
  const workingPlace = () => (ovState().mode !== "drawing" && model.selected ? "edit" : "draw");
  const shownAnswer = () => (!keyFeedback.hidden ? keyFeedback.textContent : (!feedback.hidden ? feedback.textContent : ""));
  /** A hint is not shown when the answer line beside it says the very same sentence, and not when it is empty. */
  function syncHints() {
    hint.hidden = !hint.textContent || (!feedback.hidden && feedback.textContent === hint.textContent);
    keyHint.hidden = !keyHint.textContent || (!keyFeedback.hidden && keyFeedback.textContent === keyHint.textContent);
  }
  /** Writes an answer in the line of `where` ("draw", "edit" or "csv"; the place of the work by default); the lines of the other places are cleared. */
  function say(text, warn = false, from = "", where = workingPlace()) {
    const target = where === "csv" ? csvFeedback : (where === "edit" ? keyFeedback : feedback);
    if (where !== "csv") for (const f of [feedback, keyFeedback]) if (f !== target) { f.textContent = ""; f.hidden = true; }
    target.textContent = text || "";
    target.hidden = !text;
    target.classList.toggle("is-warn", !!warn);
    if (where !== "csv") feedbackFrom = text ? from : "";
    syncHints();
  }

  /** Shows what an action of the overlay or the model answered ({ok, message}); nothing for a plain success without words. */
  function report(r, okText = "", from = "") {
    if (r && r.ok === false) say(r.message || TEXT.actionFailed, true, from);
    else say(r && r.message ? r.message : okText, false, from);
  }

  function act(fn, okText, from = "overlay") {
    try {
      report(fn(), okText, from);
    } catch (e) {
      console.error("GazeWake: an action of the area tool failed", e);
      say(TEXT.actionFailed, true);
    }
    updateButtons();
  }

  function backText(r) {
    let text = "Your changes are back.";
    if (r.dropped) text += ` ${r.dropped} of your areas did not fit next to the newer ones and were left out.`;
    if (r.overridden) text += ` ${r.overridden} area${r.overridden === 1 ? "" : "s"} you had deleted ${r.overridden === 1 ? "was" : "were"} kept because it was changed somewhere else.`;
    return text;
  }

  // ================================================================ events: the editor
  const on = (target, type, fn, opts) => { target.addEventListener(type, fn, opts); cleanup.push(() => target.removeEventListener(type, fn, opts)); };

  on(bNew, "click", () => act(() => overlay.beginNewArea()));
  on(bFinish, "click", () => act(() => overlay.finish()));
  on(bCancel, "click", () => act(() => overlay.cancel()));
  on(bCorner, "click", () => act(() => (overlay && overlay.removeLastCorner ? overlay.removeLastCorner() : null)));
  on(bPrev, "click", () => act(() => overlay.actions.prevKeyframe()));
  on(bNext, "click", () => act(() => overlay.actions.nextKeyframe()));
  on(bAdd, "click", () => act(() => overlay.actions.addKeyframeHere()));
  on(bLeaves, "click", () => act(() => overlay.actions.leavesPicture()));
  on(bBack, "click", () => act(() => overlay.actions.comesBackHere()));
  on(bRemoveKf, "click", () => act(() => overlay.actions.removeKeyframe()));
  on(bSame, "click", () => act(() => {
    const seg = stretch();
    return seg ? overlay.actions.sameShapeForStretch(seg) : { ok: false, message: TEXT.noStretch };
  }));
  on(bDelete, "click", () => {
    const a = model.selected;
    if (!a) return;
    const name = displayName(a.label);
    act(() => {
      const r = model.edit((d) => deleteArea(d, a.id), { label: `Delete "${name}"`, select: null });
      return r.ok ? { ok: true, message: `Deleted the area "${name}". Press Undo to bring it back.` } : r;
    }, "", "tab");
  });
  on(bUndo, "click", () => { const label = model.undoLabel; model.undo(); say(label ? `Undone: ${label}.` : "Undone."); updateButtons(); });
  on(bRedo, "click", () => { const label = model.redoLabel; model.redo(); say(label ? `Done again: ${label}.` : "Done again."); updateButtons(); });
  on(putBack, "click", () => { const r = model.applyYourChanges(); report(r.ok ? { ok: true, message: backText(r) } : r); updateButtons(); });
  on(leaveOut, "click", () => { model.dismissYourChanges(); say("Your kept changes were left out."); });
  on(saveRetry, "click", () => { model.retry(); });
  on(loadRetry, "click", () => { model.load(); });

  // The name is taken over AT EVERY LETTER, not when the box is left: a click on a button never takes the focus from the box (main.js keeps the focus where it is), so no
  // "change" event comes before the button acts, and the file or the numbers would carry the old name. Nothing is ever waiting in the box. The letters of one burst are one
  // undo step. The box itself is not rewritten under the cursor (a trailing space stays until the box is left).
  function commitName(typing = false) {
    const a = model.selected;
    if (!a || nameInput.disabled || nameInput.dataset.id !== a.id) return;
    const clean = cleanLabel(nameInput.value);
    if (clean === a.label) return;
    nameSynced = clean;                                                    // (the model tells the list and the box at once: the box agrees with what it is about to hold)
    const r = model.edit((d) => renameArea(d, a.id, nameInput.value), typing ? { label: "Rename an area", merge: `name-${a.id}` } : { label: "Rename an area" });
    if (!r.ok) say(r.message, true);
  }
  on(nameInput, "input", () => commitName(true));
  on(nameInput, "change", () => {
    const a = model.selected;
    if (!a) return;
    commitName();
    const now = model.selected;
    if (now) nameInput.value = now.label;                                  // as the server will keep it (cleaned)
    renderSig.selected = "";
    renderSelected();
    renderSig.list = "";
    renderList();
  });
  on(colorSelect, "change", () => {
    const a = model.selected;
    if (a) report(model.setColor(a.id, colorSelect.value));
  });

  // the list of areas: one tab stop, the arrow keys choose (they must not reach the player: it steps the video with them)
  const move = (delta) => {
    const ids = model.areas.map((a) => a.id);
    if (!ids.length) return;
    const at = ids.indexOf(model.selectedId);
    const to = at < 0 ? (delta > 0 ? 0 : ids.length - 1) : Math.min(ids.length - 1, Math.max(0, at + delta));
    model.select(ids[to]);
  };
  on(list, "keydown", (ev) => {
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
    let handled = true;
    if (ev.key === "ArrowDown") move(1);
    else if (ev.key === "ArrowUp") move(-1);
    else if (ev.key === "Home") move(-model.areas.length);
    else if (ev.key === "End") move(model.areas.length);
    else if (ev.key === " " || ev.key === "Enter") { /* the list follows the focus */ } else handled = false;
    if (handled) { ev.preventDefault(); ev.stopPropagation(); }
  });
  on(list, "click", (ev) => {
    const li = ev.target.closest && ev.target.closest(".ao-item");
    if (li && li.dataset.id) {
      model.select(li.dataset.id);
      list.focus({ preventScroll: true });
    }
  });
  // While an area is being drawn, Escape in this panel cancels the drawing instead of closing the drawer.
  on(root, "keydown", (ev) => {
    if (ev.key === "Escape" && overlay && ovState().mode === "drawing") {
      ev.preventDefault();
      ev.stopPropagation();
      act(() => overlay.cancel());
    }
  });

  cleanup.push(model.subscribe((kind) => {
    if (destroyed) return;
    if (kind === "doc") {
      renderList(); renderSelected(); updateButtons(); renderDensity(); renderHeatChoices();
      if (!model.areas.length) showNoNumbers();
      else if (!numbers) scheduleRefresh(refreshMs);
      else staleLine.hidden = !numbersStale();
    } else if (kind === "selection") {
      say("");
      renderList(); renderSelected(); updateButtons();
      renderHeatChoices(); requestHeatIfChanged();
    } else if (kind === "status") {
      renderStatus(); updateButtons();
      staleLine.hidden = !numbersStale();
    } else if (kind === "load") {
      renderAll();
      if (model.loaded) ensureOverlay();
      if (model.loaded && numbersRevision === null) refreshNumbers();
    } else if (kind === "colors") {
      renderList(); renderSelected(); renderTableColors();
    } else if (kind === "conflict") {
      renderConflict(); renderStatus();
    } else if (kind === "notes") {
      renderModelNotes();
    }
  }));

  // ================================================================ the numbers
  const numbersStale = () => !!numbers && (model.dirty || model.revision !== numbers.revision);

  function setBusy(on) {
    result.setAttribute("aria-busy", String(on));
    root.classList.toggle("is-busy", on);
    if (on) {
      status.textContent = "Computing ...";
      errorBox.hidden = true;
    }
  }

  function showNoNumbers() {
    numbers = null;
    result.textContent = "";
    result.appendChild(el("p", "mt-nodata", TEXT.noNumbers));
    windowLine.textContent = "";
    gazeLine.textContent = "";
    howBox.textContent = "";
    notesBox.textContent = "";
    defsBox.hidden = true;
    status.textContent = "";
    errorBox.hidden = true;
    staleLine.hidden = true;
    copy.disabled = true;
    root.classList.remove("is-busy");
  }

  function areaHead(r, scope) {
    const th = el("th", "ao-areahead");
    th.scope = scope;
    th.dataset.id = r.id;
    const name = el("span", "ao-areaname");
    name.append(swatch(r.colorKey), el("span", "ao-areatext", r.name));
    th.appendChild(name);
    if (r.flag) th.appendChild(el("span", "ao-flag", r.flag));
    return th;
  }

  function buildTable(num, headingId) {
    const wrap = el("div", "mt-scroll ao-tablewrap");
    wrap.dataset.mode = num.mode;
    const table = el("table", `mt-table ao-table ao-${num.mode}`);
    table.setAttribute("aria-labelledby", headingId);
    const head = el("thead");
    const hr = el("tr");
    const body = el("tbody");
    if (num.mode === "columns") {
      const corner = el("th", "ao-corner", "Measure");
      corner.scope = "col";
      hr.appendChild(corner);
      for (const r of num.rows) hr.appendChild(areaHead(r, "col"));
      MEASURES.forEach((m, i) => {
        const tr = el("tr");
        const th = el("th", "ao-measure", m.label);
        th.scope = "row";
        th.dataset.field = m.key;
        tr.appendChild(th);
        for (const r of num.rows) tr.appendChild(el("td", `mt-num ${r.cells[i].text === NO_DATA ? "mt-nodata" : "mt-value"}`, r.cells[i].text));
        body.appendChild(tr);
      });
    } else {
      const corner = el("th", "ao-corner", "Area");
      corner.scope = "col";
      hr.appendChild(corner);
      for (const m of MEASURES) {
        const th = el("th", "mt-num ao-colhead", m.label);
        th.scope = "col";
        th.dataset.field = m.key;
        hr.appendChild(th);
      }
      for (const r of num.rows) {
        const tr = el("tr");
        tr.appendChild(areaHead(r, "row"));
        for (const c of r.cells) tr.appendChild(el("td", `mt-num ${c.text === NO_DATA ? "mt-nodata" : "mt-value"}`, c.text));
        body.appendChild(tr);
      }
    }
    head.appendChild(hr);
    table.append(head, body);
    wrap.appendChild(table);
    return wrap;
  }

  function renderTableColors() {
    if (!numbers) return;
    for (const head of result.querySelectorAll(".ao-areahead")) {
      const old = head.querySelector(".ao-swatch");
      if (old && head.dataset.id) old.replaceWith(swatch(model.colorOf(head.dataset.id)));
    }
  }

  function renderNumbers(data, segment, revision) {
    const num = buildNumbers(data, { areas: model.areas, fmt: ctx.fmt, colorOf: (id) => model.colorOf(id) });
    numbers = { num, segment, revision };
    status.textContent = "";
    errorBox.hidden = true;
    result.setAttribute("aria-busy", "false");
    root.classList.remove("is-busy");
    windowLine.textContent = "";
    windowLine.append(el("strong", "", segment.label), ` - ${num.span}.`);
    result.textContent = "";
    if (!num.rows.length) result.appendChild(el("p", "mt-nodata", TEXT.noNumbers));
    else result.appendChild(buildTable(num, numbersGroup.h.id));
    gazeLine.textContent = num.gazeLine;
    howBox.textContent = "";
    for (const sentence of num.how) howBox.appendChild(el("p", "mt-how", sentence));
    notesBox.textContent = "";
    if (num.notes.length) {
      notesBox.appendChild(el("h4", "mt-group-title", "Notes about this stretch"));
      const ul = el("ul", "mt-notes");
      for (const n of num.notes) ul.appendChild(el("li", "", n));
      notesBox.appendChild(ul);
    }
    defsBox.textContent = "";
    defsBox.hidden = !num.definitions.length;
    if (num.definitions.length) {
      defsBox.appendChild(el("summary", "", "What each number means"));
      const dl = el("dl", "ao-defs");
      for (const d of num.definitions) {
        const dt = el("dt", "");
        dt.append(el("strong", "", d.label), " (", el("code", "", d.key), ")");
        dl.append(dt, el("dd", "", d.text));
      }
      defsBox.appendChild(dl);
    }
    copy.disabled = !num.rows.length;
    staleLine.hidden = !numbersStale();
  }

  function failNumbers(e) {
    result.setAttribute("aria-busy", "false");
    root.classList.remove("is-busy");
    status.textContent = "";
    errorText.textContent = plainError(e);
    retry.hidden = isStaleError(e);
    errorBox.hidden = false;
  }

  const requester = createRequester({
    get: async () => {
      const segment = picker.get();
      try { await model.flush(); } catch (e) { /* the status line tells; the numbers of the last saved version are still worth showing */ }
      numbersRevision = model.revision;
      const data = await ctx.api.getJson(`api/rec/${rid}/aoi/metrics${segment.query}`);
      return { data, segment, revision: numbersRevision };
    },
    onStart: () => setBusy(true),
    onData: ({ data, segment, revision }) => {
      if (!model.areas.length) { showNoNumbers(); return; }
      renderNumbers(data, segment, revision);
    },
    onError: failNumbers,
    delay: options.requestDelay ?? 100,
  });

  function requestNumbers() {
    if (destroyed || !picker) return;
    if (!model.loaded) return;
    if (!model.areas.length) { showNoNumbers(); return; }
    requester.request();
  }

  function scheduleRefresh(ms) {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => {
      refreshTimer = 0;
      if (destroyed || !model.loaded) return;
      if (numbersRevision === null) { refreshNumbers(); return; }                  // never asked yet (the first area was just made)
      if (model.dirty) return;                                                     // changes are still waiting to be saved: "saved" comes, and asks again
      if (model.revision !== numbersRevision) refreshNumbers(); else requestHeatIfChanged();
    }, ms);
  }

  function refreshNumbers() {
    requestNumbers();
    requestHeat();
  }

  // ================================================================ the CSV file
  on(download, "click", async () => {
    download.disabled = true;
    say("", false, "", "csv");
    let saved = true;
    try { saved = await model.flush(); } catch (e) { saved = false; }
    try {
      const buffer = await ctx.api.getBin(`api/rec/${rid}/export/aoi.csv`);
      const url = URL.createObjectURL(new Blob([buffer], { type: "text/csv;charset=utf-8" }));
      const a = doc.createElement("a");
      a.href = url;
      a.download = "gazewake_aoi.csv";
      a.hidden = true;
      doc.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      say(saved ? "The file was handed to your browser. Look in its download folder." : TEXT.csvUnsaved, !saved, "", "csv");
    } catch (e) {
      say(plainError(e), true, "", "csv");
    } finally {
      download.disabled = false;
    }
  });

  on(copy, "click", async () => {
    if (!numbers) return;
    const text = numbersToText(numbers.num, numbers.segment.label);
    try {
      await navigator.clipboard.writeText(text);
      fallback.hidden = true;
      ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info", text: "The numbers were copied. You can paste them into an email or a document." } }));
    } catch (e) {
      area.value = text;
      fallback.hidden = false;
      area.focus();
      area.select();
    }
  });
  on(retry, "click", () => requestNumbers());

  // ================================================================ the heat map
  const sheetsReady = () => { drawHeat(); };
  const colorQueries = [matchMedia("(prefers-color-scheme: dark)"), matchMedia("(forced-colors: active)")];
  for (const q of colorQueries) { q.addEventListener("change", sheetsReady); cleanup.push(() => q.removeEventListener("change", sheetsReady)); }
  if (!ownSheet.sheet) { ownSheet.addEventListener("load", sheetsReady); cleanup.push(() => ownSheet.removeEventListener("load", sheetsReady)); }
  // (the callback only asks for a redraw in the next frame, and only when the WIDTH changed: drawing changes the height of the canvas, which must not start the observer again)
  let seenWidth = 0;
  const watcher = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
    const w = stage.clientWidth;
    if (w === seenWidth) return;
    seenWidth = w;
    requestAnimationFrame(() => drawHeat());
  }) : null;
  if (watcher) { watcher.observe(stage); cleanup.push(() => watcher.disconnect()); }

  function heatId() {
    const ids = model.areas.map((a) => a.id);
    if (model.selectedId && ids.includes(model.selectedId)) return model.selectedId;
    return ids[0] || null;
  }

  function renderHeatChoices() {
    const areas = model.areas;
    const want = heatId();
    const sig = areas.map((a) => `${a.id}|${displayName(a.label)}`).join("\n");
    if (heatSelect.dataset.sig !== sig) {
      heatSelect.dataset.sig = sig;
      heatSelect.textContent = "";
      for (const a of areas) heatSelect.appendChild(new Option(displayName(a.label), a.id));
    }
    if (want) heatSelect.value = want;
    heatSelect.disabled = !areas.length;
    heatControls.hidden = !areas.length;
    figure.hidden = !areas.length;
    heatEmpty.hidden = areas.length > 0 || !model.loaded;
    if (!areas.length) { heat = null; heatKey = ""; heatStatus.textContent = ""; heatError.hidden = true; }
  }

  on(heatSelect, "change", () => { if (heatSelect.value) model.select(heatSelect.value); });

  function describeHeat(answer, label, d) {
    const n = answer.n;
    if (!n) return answer.note || "No gaze point that counts lay inside this area in this stretch.";
    const total = Number.isFinite(answer.samples_total) && answer.samples_total >= n ? ` (of ${formatNumber(answer.samples_total, 0)} gaze samples in the stretch)` : "";
    return `${formatNumber(n, 0)} gaze point${n === 1 ? "" : "s"} inside the area "${label}"${total}. The busiest cell lies in the ${d.peak.where} of the camera picture and holds ${formatPercent(d.peak.count / n)} of them. `
      + `About ${formatPercent(d.middle, 0)} of them fell in the middle third of the picture.`;
  }

  function drawLegend(c) {
    const g = bar.getContext("2d");
    g.clearRect(0, 0, bar.width, bar.height);
    for (let x = 0; x < bar.width; x++) {
      const color = rampColor(c.ramp, x / (bar.width - 1));
      g.globalAlpha = color ? 1 : 0.15 + 0.85 * (x / (bar.width - 1));
      g.fillStyle = color || c.ramp[3];
      g.fillRect(x, 0, 1, bar.height);
    }
    g.globalAlpha = 1;
    g.strokeStyle = c.frame;
    g.lineWidth = 1;
    g.strokeRect(0.5, 0.5, bar.width - 1, bar.height - 1);
  }

  function drawHeat() {
    if (destroyed || figure.hidden) return;
    const width = stage.clientWidth;
    if (width < 40) return;                                      // hidden or not laid out yet; drawn again by resize() and onShow()
    const answer = heat && heat.answer;
    const ratio = answer ? answer.height_px / answer.width_px : 0.75;
    const cssW = width, cssH = Math.round(width * ratio);
    const dpr = window.devicePixelRatio || 1;
    const W = Math.round(cssW * dpr), H = Math.round(cssH * dpr);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    canvas.style.height = `${cssH}px`;
    const colors = readColors(root);
    const g = canvas.getContext("2d");
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalAlpha = 1;
    g.fillStyle = colors.field;
    g.fillRect(0, 0, W, H);
    if (answer && answer.n > 0) {
      const [nx, ny] = answer.bins;
      const peak = Math.max(1, answer.max);
      for (let j = 0; j < ny; j++) {
        for (let i = 0; i < nx; i++) {
          const c = answer.counts[j][i];
          if (!c) continue;
          const t = c / peak;
          const color = rampColor(colors.ramp, t);
          g.globalAlpha = color ? 1 : 0.2 + 0.8 * t;                                  // a system color (forced colors) cannot be mixed: use its strength
          g.fillStyle = color || colors.ramp[3];
          const x0 = Math.round((i * W) / nx), x1 = Math.round(((i + 1) * W) / nx);
          const y0 = Math.round((j * H) / ny), y1 = Math.round(((j + 1) * H) / ny);
          g.fillRect(x0, y0, x1 - x0, y1 - y0);
        }
      }
      g.globalAlpha = 1;
    }
    const line = Math.max(1, Math.round(dpr));
    g.lineWidth = line;
    g.strokeStyle = colors.frame;
    g.strokeRect(line / 2, line / 2, W - line, H - line);
    drawLegend(colors);
  }

  function renderHeat(answer, label) {
    const d = summarize(answer);
    const words = describeHeat(answer, label, d);
    heat = { answer, words, label };
    heatStatus.textContent = "";
    heatError.hidden = true;
    figure.classList.remove("is-busy");
    legend.hidden = !answer.n;
    if (answer.n) legendHigh.textContent = `${formatNumber(answer.max, 0)} (busiest cell)`;
    summary.textContent = words;
    canvas.setAttribute("aria-label", `Heat map of the gaze points inside the area "${label}" on the camera picture, in a grid of ${answer.bins[0]} by ${answer.bins[1]} cells. ${words}`);
    drawHeat();
  }

  const heatRequester = createRequester({
    get: async () => {
      const segment = picker.get();
      const id = heatId();
      if (!id) return { answer: null, label: "", id: null };            // the last area went away while the question waited
      try { await model.flush(); } catch (e) { /* see the numbers */ }
      const a = model.areas.find((x) => x.id === id);
      const query = `${segment.query ? `${segment.query}&` : "?"}aoi=${encodeURIComponent(id)}&bins=${BINS[0]}x${BINS[1]}`;
      const answer = await ctx.api.getJson(`api/rec/${rid}/aoi/heatmap${query}`);
      return { answer, label: a ? displayName(a.label) : displayName(answer.aoi && answer.aoi.label), id };
    },
    onStart: () => { heatStatus.textContent = "Computing ..."; heatError.hidden = true; figure.classList.add("is-busy"); },
    onData: ({ answer, label, id }) => {
      if (!answer || id !== heatId()) return;                              // the person chose another area meanwhile: its own answer is on its way
      renderHeat(answer, label);
    },
    onError: (e) => {
      figure.classList.remove("is-busy");
      heatStatus.textContent = "";
      heatErrorText.textContent = plainError(e);
      heatRetry.hidden = isStaleError(e);
      heatError.hidden = false;
    },
    delay: options.requestDelay ?? 100,
  });
  on(heatRetry, "click", () => { heatKey = ""; requestHeat(); });

  function heatQueryKey() {
    const segment = picker && picker.get();
    return segment ? `${heatId()}|${segment.query}|${model.revision}` : "";
  }

  function requestHeat() {
    if (destroyed || !picker || !model.loaded) return;
    if (!model.areas.length || !heatId()) return;
    heatKey = heatQueryKey();
    heatRequester.request();
  }

  function requestHeatIfChanged() {
    if (heatQueryKey() !== heatKey) requestHeat();
  }

  // ================================================================ the imported surfaces (stage 4, dormant)
  function buildImportedTable(num, headingId) {
    const wrap = el("div", "mt-scroll ao-tablewrap");
    wrap.dataset.mode = "rows";
    const table = el("table", "mt-table ao-table ao-rows");
    table.setAttribute("aria-labelledby", headingId);
    const head = el("thead");
    const hr = el("tr");
    const body = el("tbody");
    const corner = el("th", "ao-corner", "Surface");
    corner.scope = "col";
    hr.appendChild(corner);
    for (const m of IMPORTED_MEASURES) {
      const th = el("th", "mt-num ao-colhead", m.label);
      th.scope = "col";
      th.dataset.field = m.key;
      hr.appendChild(th);
    }
    for (const r of num.rows) {
      const tr = el("tr");
      tr.dataset.id = r.id;
      const th = el("th", "ao-areahead");
      th.scope = "row";
      th.dataset.id = r.id;
      const name = el("span", "ao-areaname");
      name.appendChild(el("span", "ao-areatext", r.name));
      th.appendChild(name);
      tr.appendChild(th);
      for (const c of r.cells) tr.appendChild(el("td", `mt-num ${c.text === NO_DATA ? "mt-nodata" : "mt-value"}`, c.text));
      body.appendChild(tr);
    }
    head.appendChild(hr);
    table.append(head, body);
    wrap.appendChild(table);
    return wrap;
  }

  function renderImported(data, segment) {
    const num = buildImported(data, { fmt: ctx.fmt });
    imported.num = num;
    impStatus.textContent = "";
    impError.hidden = true;
    impResult.setAttribute("aria-busy", "false");
    impWindow.textContent = "";
    impWindow.append(el("strong", "", segment.label), ` - ${num.span}.`);
    impResult.textContent = "";
    if (!num.rows.length) impResult.appendChild(el("p", "mt-nodata", TEXT.importedNone));
    else impResult.appendChild(buildImportedTable(num, importedGroup.h.id));
    impGaze.textContent = num.rows.length ? num.gazeLine : "";
    impHow.textContent = "";
    for (const sentence of num.rows.length ? num.how : []) impHow.appendChild(el("p", "mt-how", sentence));
    impFiles.textContent = "";
    const lines = num.rows.flatMap((r) => r.files);
    if (lines.length) {
      impFiles.appendChild(el("h4", "mt-group-title", "What was read from the tables"));
      const ul = el("ul", "mt-notes");
      for (const t of lines) ul.appendChild(el("li", "", t));
      impFiles.appendChild(ul);
    }
    impNotes.textContent = "";
    if (num.notes.length) {
      impNotes.appendChild(el("h4", "mt-group-title", "Notes about the imported numbers"));
      const ul = el("ul", "mt-notes");
      for (const n of num.notes) ul.appendChild(el("li", "", n));
      impNotes.appendChild(ul);
    }
    impDefs.textContent = "";
    impDefs.hidden = !num.definitions.length || !num.rows.length;
    if (num.definitions.length) {
      impDefs.appendChild(el("summary", "", "What each imported number means"));
      const dl = el("dl", "ao-defs");
      for (const d of num.definitions) {
        const dt = el("dt", "");
        dt.append(el("strong", "", d.label), " (", el("code", "", d.key), ")");
        dl.append(dt, el("dd", "", d.text));
      }
      impDefs.appendChild(dl);
    }
  }

  function failImported(e) {
    impResult.setAttribute("aria-busy", "false");
    impStatus.textContent = "";
    impErrorText.textContent = plainError(e);
    impRetry.hidden = isStaleError(e);
    impError.hidden = false;
  }

  const impRequester = createRequester({
    get: async () => {
      const segment = picker.get();
      const data = await ctx.api.getJson(`api/rec/${rid}/aoi/imported${segment.query}`);
      return { data, segment };
    },
    onStart: () => { impStatus.textContent = "Computing ..."; impError.hidden = true; impResult.setAttribute("aria-busy", "true"); },
    onData: ({ data, segment }) => renderImported(data, segment),
    onError: failImported,
    delay: options.requestDelay ?? 100,
  });
  on(impRetry, "click", () => requestImported());

  function requestImported() {
    if (destroyed || !picker || !imported.known) return;
    impRequester.request();
  }

  /** Called with every answer for the areas. Shows the block, and asks for its numbers, only when the answer says there are imported surfaces. */
  function learnImported(answer) {
    const block = answer && typeof answer === "object" ? answer.imported : null;
    const known = !!block && typeof block === "object" && Array.isArray(block.surfaces);
    const signature = known ? JSON.stringify(block.surfaces.map((s) => [s && s.id, s && s.label])) : "";
    const changed = known !== imported.known || signature !== imported.signature;
    imported.known = known;
    imported.signature = signature;
    if (destroyed) return;
    importedGroup.s.hidden = !known;
    if (!known) {
      imported.num = null;
      impResult.textContent = "";
      impStatus.textContent = "";
      impError.hidden = true;
      return;
    }
    impRequester.setVisible(visible);                                  // (from now on it follows the tab: a hidden tab asks for nothing until it is shown)
    if (changed) requestImported();
  }

  // ================================================================ start
  function showWalkNote() {
    const text = picker ? picker.note() : "";
    walkNote.textContent = text;
    walkNote.hidden = !text;
  }

  picker = createPicker(pickHost, ctx, { title: TEXT.pickerTitle, onChange: () => { showWalkNote(); pushStretch(); updateButtons(); requestNumbers(); requestHeat(); requestImported(); } });
  cleanup.push(() => picker.destroy());
  showWalkNote();
  requester.setVisible(visible);
  heatRequester.setVisible(visible);

  // leaving the page: send what is waiting at once (the request outlives the page, see api.putJson), and ask only when work would be lost
  const sendNow = () => { if (model.loaded && model.dirty) model.flush(); };
  const onHidden = () => { if (doc.visibilityState === "hidden") sendNow(); };
  const onBeforeUnload = (ev) => {
    const lost = model.loaded && model.dirty && (model.stale || model.status.state === "error" || (model.doc && documentBytes(model.doc) >= KEEPALIVE_MAX_BYTES));
    if (!lost) return undefined;
    ev.preventDefault();
    ev.returnValue = "";
    return "";
  };
  const win = doc.defaultView || window;
  on(doc, "visibilitychange", onHidden);
  on(win, "pagehide", sendNow);
  on(win, "beforeunload", onBeforeUnload);

  renderAll();
  model.load().then(() => ensureOverlay(), () => {});

  return {
    /** For the self-test and the page that joins the parts: the model of the areas and the overlay (null while it is not made). */
    get model() { return model; },
    get overlay() { return overlay; },
    resize() {
      drawHeat();
      if (overlay) overlay.resize();
      updateButtons();
    },
    onShow() {
      visible = true;
      requester.setVisible(true);
      heatRequester.setVisible(true);
      if (imported.known) impRequester.setVisible(true);                 // (a requester that was never asked is not told: showing the tab would make it ask)
      if (overlay) overlay.setVisible(true);
      updateButtons();
      revealChosen();
      drawHeat();
    },
    onHide() {
      visible = false;
      requester.setVisible(false);
      heatRequester.setVisible(false);
      if (imported.known) impRequester.setVisible(false);
      if (overlay) overlay.setVisible(false);
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      clearTimeout(refreshTimer);
      requester.destroy();
      heatRequester.destroy();
      impRequester.destroy();
      for (const off of cleanup.splice(0).reverse()) { try { off(); } catch (e) { console.error(e); } }
      if (overlay) { try { overlay.setVisible(false); overlay.destroy(); } catch (e) { console.error(e); } overlay = null; }
      // What is not sent yet is sent first (the model's destroy() cancels the timer that would send it).
      const finish = () => model.destroy();
      if (model.loaded && model.dirty) model.flush().then(finish, finish); else finish();
      host.textContent = "";
    },
  };
}
