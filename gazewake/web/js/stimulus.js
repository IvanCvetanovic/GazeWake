// The "Stimulus" tab of the analysis drawer (docs/FEATURES_SPEC.md, Stimulus; an OPTIONAL feature that is off unless the owner switches it on): show texts, colours, pictures
// and videos in a window of their own (the presenter page, gazewake/web/stimulus/), keep the log of what that page's screen callbacks did, and put the stimuli of a saved run
// on the timeline of THIS recording as notes in the Annotations row.
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state() }
//   options (the self-test only): answerWaitMs (how long to wait for the annotation row, default 400 ms), readyWaitMs (how long to wait for the presenter window, default 15 s)
//
// WHAT THE TAB SHOWS (top to bottom)
//   Presenter        "Open the presenter" (the window itself is gazewake/web/stimulus/present.html), "Timing check ..." (a warning about flashing light and a tick first; the presenter
//                    asks once more), and a small study editor: a text box with the plain problems of a study, "Open the presenter with this study".
//   Runs             the runs saved on this PC (a calm empty state first), "Open a saved run file" (the file the presenter's "Save a copy" wrote; it is sent to the server and listed).
//   This run         the facts of the chosen run: how it ended, how many stimuli were shown, the display facts of the presenter's window, the flags in plain words, the two CSV files.
//   On the timeline  the time basis (the PC clock, assumed equal to the eye-tracker clock; or the flash in the scene video), the marks of the flash, a PREVIEW (the number of notes, the
//                    stimuli outside the recording, the LISTS of what is known and what was not measured: never one summed number), "Add to timeline" and "Remove from timeline".
// NOTHING IS WRITTEN TO THE TIMELINE UNTIL A BUTTON IS PRESSED. The preview only reads. On the PC-clock basis the button also needs the tick next to the sentence that says the two clocks
// were not compared. The notes are handed to the annotation row on the bus ('annotations:import', js/annotations.js): they replace the notes of the same run, as one undo step, and carry
// the ids "stim-<run8>-NNN". What is on the timeline is read back from the annotation row (it is never remembered here), so a note that was deleted by hand shows as missing.
//
// WHAT THE TAB NEVER DOES. No claim about when light left the screen or what a person saw or where a person looked. No sum of uncertainties. No storage of the browser, no request of its own
// (api.js only), no markup made from text (textContent and values only). It reads no pixel of the picture. The study is checked with the presenter's own checker (stimulus_core.js).
//
// THE SERVER. gazewake/api_stimulus.py is the truth (its head lists every route); every address and every reader of an answer is in the first part of this file (PATHS, read*), the ONE place
// to change when the server differs. These are the shapes this tab reads and writes:
//   GET  api/stimulus/runs                 { runs: [{run_id, ok, problem, label, study_title, status: "running"|"complete"|"aborted", n_items, n_shown, started_iso, duration_s,
//                                            flags_count, flag_counts: {code: n}, max_gap_ms, refresh_ms_est, notes: [sentence]}], notes: [sentence] }      newest first; ok false = unusable
//   GET  api/stimulus/runs/<id>            { header: {study, display, plan, label, ...}, events: [record, ...], status, meta }       the assembled log (the file "Save a copy" writes)
//   POST api/stimulus/runs                 body { header, events } (a saved run file) -> { run_id, created, imported, status }     400 { error, code } when the file is not a run log
//   GET  api/stimulus/runs/<id>/log.csv  and  .../signal.csv                     downloads (plain links)
//   GET  api/rec/<rid>/stimulus            { revision, run_id | null, basis | null, rule: "median"|"nearest", anchors: [{flash: "start"|"end", t_ms, interval_ms, frame}], notes: [sentence] }
//   PUT  api/rec/<rid>/stimulus            body { revision, run_id, basis, rule, anchors } -> the same document; 409 { error, code: "conflict", revision }
//   GET  api/rec/<rid>/stimulus/anchor?flash=start|end&frame=<n>      { flash, t_ms, interval_ms, frame }: the middle between the stamp of the frame before and the stamp of the frame
//                                          marked (gazewake/stimulus.py flash_anchor, from the scene video's own frame stamps); 400 { error, code: "anchor_invalid" } for the first frame
//   GET  api/rec/<rid>/stimulus/preview?run=<id>&basis=wall_clock|flash_anchors&rule=median|nearest&confirmed=0|1&existing_total=<n>&existing_in_group=<n>
//                                          gazewake/stimulus.py preview(): { basis, basis_text, offset_ms, spread_ms, n_sources, anchor_rule, stimuli, n_shown, outside: {total, before, after,
//                                            straddling}, no_end, uncertainty: {known: [{what, ms}], unmeasured: [text]}, notes, items, count, group, needs_confirmation,
//                                            confirmation_text, confirmed, problem: {code, error} | null }. It reads the marks from the saved choice and writes nothing; the two counts are
//                                            the notes now in the annotation row (they are newer than the file while the row is still saving).
// The frame of a mark is the one that is SHOWING (ctx.scene.frameMs()), never the clock's time.
import { isStale, STALE_TEXT } from "./api.js";
import { shortcutKey } from "./keys.js";
import { FLAG_TEXT, validateStudy } from "../stimulus/stimulus_core.js";

export const FEATURE = "stimulus";
export const LANE_PREFIX = "stim-";
export const BASES = ["wall_clock", "flash_anchors"];
export const RULES = ["median", "nearest"];
export const MAX_RUN_FILE_BYTES = 1000000;
const STYLE_URL = new URL("../css/stimulus.css", import.meta.url).href;
const RUN_ID = /^[0-9a-f]{16}$/;
const FLASHES = ["start", "end"];

// ---------------------------------------------------------------- the addresses (the server's names; nothing else in this file spells an address)

export const PATHS = {
  runs: "api/stimulus/runs",
  run: (id) => `api/stimulus/runs/${id}`,
  file: (id, kind) => `api/stimulus/runs/${id}/${kind === "signal" ? "signal.csv" : "log.csv"}`,
  link: (rid) => `api/rec/${rid}/stimulus`,
  anchor: (rid, flash, frame) => `api/rec/${rid}/stimulus/anchor?flash=${flash}&frame=${frame}`,
  preview: (rid, q) => `api/rec/${rid}/stimulus/preview?run=${q.run}&basis=${q.basis}&rule=${q.rule}&confirmed=${q.confirmed ? 1 : 0}`
    + `${Number.isInteger(q.total) ? `&existing_total=${q.total}&existing_in_group=${Number.isInteger(q.inGroup) ? q.inGroup : 0}` : ""}`,
  presenter: "static/stimulus/present.html",
};

// ---------------------------------------------------------------- the words

export const TEXT = {
  unavailable: "The stimulus part is not switched on in this GazeWake, so this tab does nothing.",
  lead: "Show texts, colours, pictures and videos on a screen in a window of their own, keep a log of what that page's screen callbacks did, and put the stimuli of a run on the timeline of this recording. Everything stays on this PC.",
  limit: "This tab shows when each stimulus was on the presenter's screen. It does not show where a person looked on it: gaze here is in scene-camera pixels, and the camera moves with the head.",
  wording: "The log is callbacks logged, gaps flagged. It does not say when light left the screen, and it does not say what a person saw.",
  loading: "Loading ...",
  ready: "Ready.",
  working: "Working it out ...",
  tryAgain: "Try again",
  listFailed: (why) => `The saved runs could not be loaded. ${why}`,
  runFailed: (why) => `This run could not be loaded. ${why}`,
  previewFailed: (why) => `The preview could not be made. ${why}`,
  linkNotKept: (why) => `Your choice could not be kept for this recording; it stays in this tab. ${why}`,
  // presenter
  presenterTitle: "Presenter",
  presenterHelp: "The presenter opens in its own window, best on the screen that the person looks at. Your pictures and videos stay in that browser window: they are chosen there with the file dialog and never sent anywhere.",
  openPresenter: "Open the presenter",
  openWithStudy: "Open the presenter with this study",
  popupBlocked: "The browser blocked the presenter window. Allow pop-ups for this page and press the button again.",
  presenterOpened: "The presenter is open in its own window.",
  presenterAlready: "The presenter is already open in its own window. It was brought to the front and not loaded again, so nothing set up there was lost.",
  studyBusy: "The presenter is showing a run or a check right now, so the study was not sent. Finish or stop it there, then press the button again.",
  studyRefused: "The presenter could not use this study. Its own window says why.",
  studySent: "The study was sent to the presenter window.",
  studyNotSent: "The presenter window did not say that it was ready, so the study was not sent. Paste it into the presenter instead (\"Paste a study instead\").",
  timingButton: "Timing check ...",
  timingWarning: "Warning about flashing light. The timing check changes the colour of the whole presenter window about twice a second, for 600 screen refreshes (about 10 seconds on a 60 Hz screen, about 4 seconds on a 144 Hz screen), between two greys that are close together. That is much gentler than a black and white flash, but any change of light can matter to someone with photosensitive epilepsy. Do not run it while a person is looking at the screen unless they know and agree.",
  timingTick: "I have read this and I want to open the timing check",
  timingGo: "Open the presenter for the timing check",
  timingAfter: "In the presenter window press \"Timing check ...\". It asks once more before anything changes colour. The numbers it prints are for that PC, that window and that moment only.",
  cancel: "Cancel",
  flashBriefing: "A study can show one white flash of four screen refreshes (about 70 ms at 60 Hz) at its start and one at its end, so that the flash can be found in the scene video later. Tell the people taking part before they sit down, and do not use it with anyone who has told you that flashing light is a problem for them.",
  editorSummary: "Write a study",
  editorHelp: "A study is a small list of items written as text. Start from the example and change it. The presenter has the same editor with buttons for each item.",
  editorLabel: "Text of the study",
  example: "Start from the example",
  check: "Check the study",
  checkFine: (n) => `No problems found: ${n} item${n === 1 ? "" : "s"}.`,
  notStudyText: (why) => `The text cannot be read as a study. Check for a missing comma, quote or bracket (the browser says: ${why}).`,
  emptyStudy: "Write or paste a study first.",
  // runs
  runsTitle: "Runs",
  emptyTitle: "No run yet",
  emptyText: "A run appears here after the presenter has shown a study and saved its log. If the run was saved on another PC, open its file below.",
  openFile: "Open a saved run file",
  refresh: "Check for new runs",
  refreshing: "Looking for new runs ...",
  newRuns: (n) => `${n} new run${n === 1 ? " was" : "s were"} found and ${n === 1 ? "is" : "are"} in the list.`,
  noNewRuns: "No new runs.",
  fileHelp: "This is the file that \"Save a copy\" wrote in the presenter. It is sent to GazeWake on this PC and listed here.",
  fileTooBig: "This file is larger than 1 MB, which is more than GazeWake accepts for one run.",
  fileNotRun: "This file is not a run log that the presenter saved.",
  fileOpened: "The run file was opened and is in the list.",
  chooseRun: "Use this run",
  runChosen: "In use",
  unusable: "This run's log cannot be read.",
  unusableState: "Cannot be used",
  noLabel: "(no label)",
  noTitle: "(no title)",
  statusWords: { complete: "finished", aborted: "stopped before the end", running: "not finished" },
  // this run
  runTitle: "This run",
  shown: (n, m) => `${n} of ${m} stimuli shown`,
  flagsNone: "No flags: no gap between callbacks above 1.5 refresh intervals and nothing else that the page watches for was seen.",
  flagsSome: (n) => `${n} flag${n === 1 ? "" : "s"} from the page. A flag says that something looked different from the plan; it does not say what the person saw.`,
  flaggedMore: (n) => `... and ${n} more.`,
  displayTitle: "The presenter's window",
  csv: "Download log.csv",
  signalCsv: "Download signal.csv",
  csvHelp: "log.csv is one row per stimulus with the browser's own clock readings. signal.csv is a code line (0 between stimuli) on the PC clock that the Alignment tab can import.",
  // timeline
  timelineTitle: "On the timeline",
  basisLegend: "How to put the run on the recording's time",
  basisWall: "The PC clock, assumed equal to the eye-tracker clock",
  basisWallHelp: "Fast, but the two clocks were not compared: they may differ by a second or more. Nothing is written until you tick the sentence below.",
  basisFlash: "The flash in the scene video",
  basisFlashHelp: "You mark the frame in which the start flash (and the end flash) is first bright. This needs a run with the flash switched on and a screen that the scene camera can see.",
  marksTitle: "Marks of the flash",
  marksHelp: "Step the video to the first frame in which the whole screen is bright, then press the button for that flash. The mark is the middle between that frame and the one before it.",
  markStart: "This frame shows the start flash",
  markEnd: "This frame shows the end flash",
  markNoVideo: "There is no video picture to read a frame from, so a mark cannot be made.",
  markFirst: "The first frame has no frame before it, so a flash cannot be placed from it. Mark a later frame.",
  markFailed: (why) => `The mark could not be made. ${why}`,
  markNoFlash: "This run had no flash, so there is nothing to mark.",
  noMarks: "No mark yet.",
  removeMark: "Remove this mark",
  markLine: (flash, a) => `${flash === "start" ? "Start flash" : "End flash"}: frame ${a.frame}, ${Number(a.t_ms).toFixed(1)} ms into the video (one frame is ${a.interval_ms === null || a.interval_ms === undefined ? "?" : Number(a.interval_ms).toFixed(1)} ms)`,
  ruleLabel: "With two marks, use",
  ruleMedian: "their median",
  ruleNearest: "the nearer mark for each stimulus",
  needMark: "Mark the flash in the scene video first.",
  chooseRunFirst: "Choose a run first.",
  previewTitle: "What would be added",
  basisLine: (text) => `Time basis: ${text}.`,
  countLine: (n, m) => `${n} of ${m} stimuli would be added to the timeline.`,
  outsideLine: (o) => `${o.total} lie outside the recording and are left out: ${o.before} before it, ${o.after} after it, ${o.straddling} partly inside it.`,
  noEndLine: (n) => `${n} have no end in the log and are left out.`,
  knownTitle: "Parts that the data shows (each by itself)",
  unmeasuredTitle: "Parts that were not measured",
  unreadable: "GazeWake sent something this page cannot read. Reload this page; if it happens again, restart GazeWake.",
  knownNone: "No part of this basis has a number.",
  unitMs: (x) => `${Number(x).toFixed(1)} ms`,
  separate: "GazeWake does not turn these into one number.",
  confirmWall: "I understand that GazeWake assumes the PC clock equals the eye-tracker clock. This was not measured, and the two clocks may differ (the difference can be large).",
  replaceNote: "Adding a run again replaces the notes it made before, including any change you made to their text. Copy such text first.",
  add: "Add to timeline",
  remove: "Remove from timeline",
  adding: "Adding ...",
  removing: "Removing ...",
  added: (n) => `Added ${n} note${n === 1 ? "" : "s"} to the Annotations row. One undo (Ctrl+Z) takes them away again.`,
  addedSame: "These notes were already on the timeline, so nothing changed.",
  removed: (n) => `Removed ${n} note${n === 1 ? "" : "s"} that this tab had made. One undo (Ctrl+Z) brings them back.`,
  removedNone: "There was nothing from this tab on the timeline.",
  needTick: "Tick the sentence above first: nothing was written.",
  noAnswerAdd: "The annotation row did not answer, so nothing was added. Reload the page.",
  noAnswerRemove: "The annotation row did not answer, so nothing was removed. Reload the page.",
  noAnswerKnown: "The annotation row is not answering, so GazeWake cannot tell what is on the timeline.",
  appliedNone: "Nothing from this run is on the timeline.",
  appliedAll: (n) => `On the timeline: all ${n} notes of this run.`,
  appliedSome: (m, n) => `On the timeline: ${m} of the ${n} notes of this run (some were deleted or the preview has changed). Add again to replace them.`,
  appliedOther: (n) => `Notes of other runs on the timeline: ${n}.`,
  loadingRow: "The annotation row is still loading.",
  stale: STALE_TEXT,
};

// ---------------------------------------------------------------- small tools

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const str = (x) => (typeof x === "string" ? x : "");
const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function ensureStyleLink() {
  const have = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === STYLE_URL);
  if (!have) {
    const link = el("link");
    link.rel = "stylesheet";
    link.href = STYLE_URL;
    document.head.appendChild(link);
  }
}

/** True when the session says that the server has the stimulus part (a list that holds "stimulus"). */
export function stimulusAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

/**
 * Whether a key press belongs to a control of this tab (it stops there and never reaches the player or the annotation row): the arrow keys, Home, End, Page Up and Down, Delete, the digits
 * and the one-letter shortcuts of the player (A, G, S) while the focus is in a field, a list or a tick box. On a BUTTON nothing is taken: the arrow keys still step the video, which is how a
 * frame is found for a mark. A key with Ctrl, Alt or Meta is the browser's (Ctrl+Z still undoes in the annotation row).
 */
export function ownsKey(ev) {
  if (!ev || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return false;
  const target = ev.target;
  if (!target || typeof target.closest !== "function" || !target.closest("input, select, textarea")) return false;
  if (/^(?:Arrow(?:Left|Right|Up|Down)|Home|End|PageUp|PageDown|Delete|[0-9])$/.test(ev.key)) return true;
  const letter = shortcutKey(ev);
  return letter === "a" || letter === "g" || letter === "s";
}

/** "stim-<first 8 digits of the run id>-": the start of the ids of this run's notes (gazewake/stimulus.py group_prefix). */
export function groupOf(runId) {
  return RUN_ID.test(runId) ? `${LANE_PREFIX}${runId.slice(0, 8)}-` : null;
}

/** The index of the frame whose time stamp is `ms` (an entry of data.world), or the frame showing at `ms` when none is exactly there; -1 without frames. */
export function frameIndexOf(world, ms) {
  const n = world ? world.length : 0;
  if (!n || !Number.isFinite(ms)) return -1;
  let lo = 0, hi = n - 1;
  while (lo < hi) {                                      // the last frame whose stamp is not after ms
    const mid = (lo + hi + 1) >> 1;
    if (world[mid] <= ms + 1e-6) lo = mid; else hi = mid - 1;
  }
  return lo;
}

/** "2026-11-15T10:21:00Z" -> "2026-11-15 10:21:00 UTC". */
export function whenText(iso) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}(?::\d{2})?)/.exec(str(iso));
  return m ? `${m[1]} ${m[2]} UTC` : "";
}

// ---------------------------------------------------------------- the readers of the server's answers

export function readRuns(d) {
  const list = Array.isArray(d) ? d : isObj(d) && Array.isArray(d.runs) ? d.runs : [];
  const out = [];
  for (const r of list) {
    if (!isObj(r)) continue;
    const id = str(r.run_id) || str(r.id);
    if (!RUN_ID.test(id)) continue;
    const counts = {};
    if (isObj(r.flag_counts)) for (const [k, v] of Object.entries(r.flag_counts)) if (Number.isInteger(v) && v > 0 && FLAG_TEXT[k]) counts[k] = v;
    out.push({
      id, ok: r.ok !== false, problem: str(r.problem), label: str(r.label), title: str(r.study_title) || str(r.title), status: ["complete", "aborted", "running"].includes(r.status) ? r.status : "running",
      nItems: Number.isInteger(r.n_items) ? r.n_items : null, nShown: Number.isInteger(r.n_shown) ? r.n_shown : null, started: str(r.started_iso), durationS: num(r.duration_s),
      flagsCount: Number.isInteger(r.flags_count) ? r.flags_count : Object.values(counts).reduce((a, b) => a + b, 0), flagCounts: counts, maxGapMs: num(r.max_gap_ms),
      refreshMs: num(r.refresh_ms_est), notes: Array.isArray(r.notes) ? r.notes.filter((s) => typeof s === "string") : [],
    });
  }
  return out;
}

/** The parts of a whole run that the summary shows: the display facts of the presenter's window and the stimuli that carry a flag, in order. */
export function readRun(d) {
  const run = isObj(d) && isObj(d.run) ? d.run : d;
  const header = isObj(run) && isObj(run.header) ? run.header : {};
  const events = isObj(run) && Array.isArray(run.events) ? run.events : [];
  const study = isObj(header.study) ? header.study : {};
  const kinds = new Map((Array.isArray(study.items) ? study.items : []).filter(isObj).map((i) => [str(i.id), str(i.kind)]));
  const display = isObj(header.display) ? header.display : {};
  const flagged = [];
  for (const e of events) {
    if (!isObj(e) || e.type !== "off" || !Array.isArray(e.flags) || !e.flags.length) continue;
    const flags = e.flags.filter((f) => typeof f === "string" && FLAG_TEXT[f]);
    if (flags.length) flagged.push({ id: str(e.id), kind: kinds.get(str(e.id)) || "", flags });
  }
  return { hasFlash: study.flash !== false, display, flagged, title: str(study.title), label: str(header.label) };
}

/** The sentences the server adds about the list of runs and about the saved choice (a damaged file that was set aside, only the newest runs shown ...). */
export function readNotes(d) {
  return isObj(d) && Array.isArray(d.notes) ? d.notes.filter((x) => typeof x === "string" && x) : [];
}

/** The mark that the server worked out: {flash, t_ms, interval_ms, frame}, or null. */
export function readAnchor(d) {
  return isObj(d) && FLASHES.includes(d.flash) && num(d.t_ms) !== null && Number.isInteger(d.frame) ? { flash: d.flash, t_ms: d.t_ms, interval_ms: num(d.interval_ms), frame: d.frame } : null;
}

export function readLink(d) {
  const o = isObj(d) ? d : {};
  const anchors = [];
  for (const a of Array.isArray(o.anchors) ? o.anchors : []) {
    if (isObj(a) && FLASHES.includes(a.flash) && num(a.t_ms) !== null && Number.isInteger(a.frame)) anchors.push({ flash: a.flash, t_ms: a.t_ms, interval_ms: num(a.interval_ms), frame: a.frame });
  }
  return { revision: Number.isInteger(o.revision) ? o.revision : null, run: RUN_ID.test(str(o.run_id)) ? o.run_id : "", basis: BASES.includes(o.basis) ? o.basis : "", anchors, rule: RULES.includes(o.rule) ? o.rule : "median" };
}

export function readPreview(d) {
  if (!isObj(d) || !BASES.includes(d.basis)) return null;
  const out = isObj(d.outside) ? d.outside : {};
  const unc = isObj(d.uncertainty) ? d.uncertainty : {};
  const known = (Array.isArray(unc.known) ? unc.known : []).filter((k) => isObj(k) && typeof k.what === "string" && num(k.ms) !== null).map((k) => ({ what: k.what, ms: k.ms }));
  const problem = isObj(d.problem) && typeof d.problem.error === "string" ? { code: str(d.problem.code), error: d.problem.error } : null;
  return {
    basis: d.basis, basisText: str(d.basis_text), count: Number.isInteger(d.count) ? d.count : 0, nShown: Number.isInteger(d.n_shown) ? d.n_shown : 0,
    outside: { total: Number(out.total) || 0, before: Number(out.before) || 0, after: Number(out.after) || 0, straddling: Number(out.straddling) || 0 }, noEnd: Number(d.no_end) || 0,
    known, unmeasured: (Array.isArray(unc.unmeasured) ? unc.unmeasured : []).filter((s) => typeof s === "string"), notes: (Array.isArray(d.notes) ? d.notes : []).filter((s) => typeof s === "string"),
    items: Array.isArray(d.items) ? d.items : [], group: str(d.group), needsConfirmation: d.needs_confirmation === true, confirmationText: str(d.confirmation_text), confirmed: d.confirmed === true, problem,
  };
}

/** The study text of the editor as {ok, errors, study} (the presenter's own checker; a text that is not even a list of settings gives one plain sentence). */
export function checkStudyText(text) {
  const t = String(text ?? "").trim();
  if (!t) return { ok: false, errors: [TEXT.emptyStudy], study: null };
  let raw;
  try { raw = JSON.parse(t); } catch (e) { return { ok: false, errors: [TEXT.notStudyText(String(e && e.message ? e.message : "unknown problem").slice(0, 120))], study: null }; }
  return validateStudy(raw);
}

export const EXAMPLE_STUDY = {
  version: 1, title: "Example study (made-up)", order: "fixed", seed: 1, blank_ms: 500, fixation_ms: 0, flash: true,
  items: [
    { id: "S01", kind: "text", text: "Get ready", duration_ms: 1500 },
    { id: "S02", kind: "colour", colour: "#808080", duration_ms: 1000 },
    { id: "S03", kind: "text", text: "Press Space to go on", until: "key" },
  ],
};

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  const root = el("section", "st-root");
  root.setAttribute("aria-label", "Stimulus");
  host.appendChild(root);
  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!stimulusAvailable(ctx.session)) {                          // the gate comes before the style sheet and before any request: a link is a request too
    root.appendChild(el("p", "st-unavailable", TEXT.unavailable));
    return handle();
  }
  ensureStyleLink();

  const { api, bus } = ctx;
  const rid = ctx.session.rid;
  const answerWaitMs = Number.isFinite(options.answerWaitMs) ? options.answerWaitMs : 400;
  const readyWaitMs = Number.isFinite(options.readyWaitMs) ? options.readyWaitMs : 15000;
  const uid = `st-${Math.random().toString(36).slice(2, 8)}`;
  let destroyed = false;
  const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));

  // the keys of the player and of the annotation row stop at a control of this tab that uses them (a list moves with the arrow keys, a field takes digits)
  const onKeyDown = (ev) => { if (ownsKey(ev)) ev.stopPropagation(); };
  root.addEventListener("keydown", onKeyDown);

  // =========================================================== state
  let runs = [];
  let runNotes = [];                                              // the sentences of the server about the list of runs
  let linkNotes = [];                                             // ... and about the saved choice of this recording
  let runsState = "loading";                                      // loading | ready | failed
  let currentId = "";                                             // the run in use
  let detail = null;                                              // readRun() of the run in use (null while it loads or failed)
  let detailState = "idle";                                       // idle | loading | ready | failed
  let basis = "wall_clock";
  let rule = "median";
  let anchors = [];
  let revision = null;                                            // of the link of this recording
  let preview = null;                                             // readPreview() of the last preview
  let previewState = "idle";                                      // idle | loading | ready | failed
  let previewWhy = "";
  let applied = { known: false, loading: false, noAnswer: false, total: 0, generated: 0, groups: {} };
  let busy = false;
  let runsSerial = 0, detailSerial = 0, previewSerial = 0;
  let runsBusy = false;                                           // a read of the list is under way
  let shown = true;                                               // this tab is the one on the screen (the drawer calls onShow and onHide)
  let chain = Promise.resolve();                                  // one write of the link at a time
  let pendingPresenter = null;                                    // { win, study, timer } while a study waits for the presenter to say that it is ready
  let timingWin = null;
  let presenterWin = null;                                        // the presenter window that this tab opened (its handle, so that a second press does not load the page again)

  // =========================================================== the skeleton
  const status = el("p", "st-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const retry = el("button", "st-btn", TEXT.tryAgain);
  retry.type = "button";
  retry.hidden = true;
  const statusBox = el("div", "st-statusbox");
  statusBox.append(status, retry);

  const intro = el("div", "st-section");
  const notesBox = el("div", "st-servernotes");
  intro.append(el("p", "st-lead", TEXT.lead), el("p", "st-caveat", TEXT.limit), el("p", "st-hint", TEXT.wording), notesBox);

  // ---- presenter
  const secP = el("section", "st-section");
  secP.setAttribute("aria-labelledby", `${uid}-ptitle`);
  const pTitle = el("h3", "st-title", TEXT.presenterTitle);
  pTitle.id = `${uid}-ptitle`;
  const bOpen = el("button", "st-btn st-primary", TEXT.openPresenter);
  bOpen.type = "button";
  const bTiming = el("button", "st-btn", TEXT.timingButton);
  bTiming.type = "button";
  bTiming.setAttribute("aria-expanded", "false");
  const presenterButtons = el("div", "st-actions");
  presenterButtons.append(bOpen, bTiming);
  const timingBox = el("div", "st-box");
  timingBox.hidden = true;
  timingBox.setAttribute("role", "group");
  timingBox.setAttribute("aria-label", "Timing check");
  const timingTick = el("input");
  timingTick.type = "checkbox";
  timingTick.id = `${uid}-ttick`;
  const timingTickLabel = el("label", "st-check", TEXT.timingTick);
  timingTickLabel.htmlFor = timingTick.id;
  const timingGo = el("button", "st-btn st-primary", TEXT.timingGo);
  timingGo.type = "button";
  timingGo.disabled = true;
  const timingCancel = el("button", "st-btn", TEXT.cancel);
  timingCancel.type = "button";
  const timingActions = el("div", "st-actions");
  timingActions.append(timingGo, timingCancel);
  const tickRow = el("div", "st-tickrow");
  tickRow.append(timingTick, timingTickLabel);
  timingBox.append(el("p", "st-warning", TEXT.timingWarning), tickRow, timingActions);

  const editor = el("details", "st-edit");
  const editorSummary = el("summary", "", TEXT.editorSummary);
  const editorBody = el("div", "st-edit-body");
  const studyArea = el("textarea", "st-textarea st-code");
  studyArea.rows = 10;
  studyArea.spellcheck = false;
  studyArea.id = `${uid}-study`;
  studyArea.setAttribute("autocomplete", "off");
  const studyLabel = el("label", "st-label", TEXT.editorLabel);
  studyLabel.htmlFor = studyArea.id;
  const bExample = el("button", "st-btn", TEXT.example);
  bExample.type = "button";
  const bCheck = el("button", "st-btn", TEXT.check);
  bCheck.type = "button";
  const bWith = el("button", "st-btn st-primary", TEXT.openWithStudy);
  bWith.type = "button";
  const studyActions = el("div", "st-actions");
  studyActions.append(bExample, bCheck, bWith);
  const studyResult = el("div", "st-studyresult");
  studyResult.setAttribute("role", "status");
  studyResult.setAttribute("aria-live", "polite");
  editorBody.append(el("p", "st-hint", TEXT.editorHelp), studyLabel, studyArea, studyActions, studyResult);
  editor.append(editorSummary, editorBody);
  secP.append(pTitle, el("p", "st-p", TEXT.presenterHelp), presenterButtons, timingBox, el("p", "st-hint", TEXT.flashBriefing), editor);

  // ---- runs
  const secR = el("section", "st-section");
  secR.setAttribute("aria-labelledby", `${uid}-rtitle`);
  const rTitle = el("h3", "st-title", TEXT.runsTitle);
  rTitle.id = `${uid}-rtitle`;
  const emptyBox = el("div", "st-empty");
  const runList = el("ul", "st-runs");
  const bFile = el("button", "st-btn", TEXT.openFile);
  bFile.type = "button";
  const fileInput = el("input");
  fileInput.type = "file";
  fileInput.accept = ".json,application/json";
  fileInput.hidden = true;
  fileInput.setAttribute("aria-label", TEXT.openFile);
  const fileStatus = el("p", "st-hint");
  fileStatus.setAttribute("role", "status");
  fileStatus.setAttribute("aria-live", "polite");
  const bRefresh = el("button", "st-btn", TEXT.refresh);
  bRefresh.type = "button";
  const fileActions = el("div", "st-actions");
  fileActions.append(bFile, bRefresh, fileInput);
  secR.append(rTitle, emptyBox, runList, fileActions, el("p", "st-hint", TEXT.fileHelp), fileStatus);

  // ---- this run
  const secS = el("section", "st-section");
  secS.setAttribute("aria-labelledby", `${uid}-stitle`);
  const sTitle = el("h3", "st-title", TEXT.runTitle);
  sTitle.id = `${uid}-stitle`;
  const summaryBox = el("div", "st-summary");
  secS.append(sTitle, summaryBox);
  secS.hidden = true;

  // ---- on the timeline
  const secT = el("section", "st-section");
  secT.setAttribute("aria-labelledby", `${uid}-ttitle`);
  const tTitle = el("h3", "st-title", TEXT.timelineTitle);
  tTitle.id = `${uid}-ttitle`;
  const basisSet = el("fieldset", "st-fieldset");
  basisSet.append(el("legend", "st-legend", TEXT.basisLegend));
  const basisInputs = {};
  for (const [value, label, help] of [["wall_clock", TEXT.basisWall, TEXT.basisWallHelp], ["flash_anchors", TEXT.basisFlash, TEXT.basisFlashHelp]]) {
    const wrap = el("label", "st-choice");
    const input = el("input");
    input.type = "radio";
    input.name = `${uid}-basis`;
    input.value = value;
    const words = el("span", "st-choice-words");
    words.append(el("span", "st-choice-label", label), el("span", "st-hint", help));
    wrap.append(input, words);
    basisSet.append(wrap);
    basisInputs[value] = input;
  }
  const marksBox = el("div", "st-marks");
  marksBox.hidden = true;
  const marksTitle = el("h4", "st-subtitle", TEXT.marksTitle);
  const bMarkStart = el("button", "st-btn", TEXT.markStart);
  bMarkStart.type = "button";
  const bMarkEnd = el("button", "st-btn", TEXT.markEnd);
  bMarkEnd.type = "button";
  const markButtons = el("div", "st-actions");
  markButtons.append(bMarkStart, bMarkEnd);
  const markList = el("ul", "st-marklist");
  const markMessage = el("p", "st-hint");
  markMessage.setAttribute("role", "status");
  markMessage.setAttribute("aria-live", "polite");
  const ruleSelect = el("select", "st-select");
  ruleSelect.id = `${uid}-rule`;
  for (const [v, t] of [["median", TEXT.ruleMedian], ["nearest", TEXT.ruleNearest]]) { const o = el("option", "", t); o.value = v; ruleSelect.append(o); }
  const ruleLabel = el("label", "st-label", TEXT.ruleLabel);
  ruleLabel.htmlFor = ruleSelect.id;
  const ruleRow = el("div", "st-field");
  ruleRow.append(ruleLabel, ruleSelect);
  ruleRow.hidden = true;
  marksBox.append(marksTitle, el("p", "st-hint", TEXT.marksHelp), markButtons, markMessage, markList, ruleRow);

  const previewTitle = el("h4", "st-subtitle", TEXT.previewTitle);
  const previewBox = el("div", "st-preview");
  previewBox.setAttribute("aria-live", "polite");
  const confirmBox = el("div", "st-confirm");
  confirmBox.hidden = true;
  const confirmTick = el("input");
  confirmTick.type = "checkbox";
  confirmTick.id = `${uid}-confirm`;
  const confirmLabel = el("label", "st-check", TEXT.confirmWall);
  confirmLabel.htmlFor = confirmTick.id;
  const confirmRow = el("div", "st-tickrow");
  confirmRow.append(confirmTick, confirmLabel);
  confirmBox.append(confirmRow);
  const bAdd = el("button", "st-btn st-primary", TEXT.add);
  bAdd.type = "button";
  const bRemove = el("button", "st-btn", TEXT.remove);
  bRemove.type = "button";
  const applyActions = el("div", "st-actions");
  applyActions.append(bAdd, bRemove);
  const appliedLine = el("p", "st-applied");
  appliedLine.setAttribute("role", "status");
  appliedLine.setAttribute("aria-live", "polite");
  const resultLine = el("p", "st-result");
  resultLine.setAttribute("role", "status");
  resultLine.setAttribute("aria-live", "polite");
  secT.append(tTitle, basisSet, marksBox, previewTitle, previewBox, confirmBox, el("p", "st-hint", TEXT.replaceNote), applyActions, appliedLine, resultLine);

  root.append(statusBox, intro, secP, secR, secS, secT);

  /** The sentences the server adds (for example that a damaged file was set aside). */
  function renderServerNotes() {
    notesBox.textContent = "";
    for (const n of new Set([...runNotes, ...linkNotes])) notesBox.append(el("p", "st-note", n));
  }

  // =========================================================== the status line
  let retryWith = null;
  function setStatus(state, text) {
    if (destroyed) return;
    status.dataset.state = state;
    status.textContent = text;
  }
  function offerRetry(kind) { retryWith = kind; retry.hidden = !kind; }
  const why = (err) => (err && err.message ? String(err.message) : "GazeWake did not answer.");
  retry.addEventListener("click", () => {
    const what = retryWith;
    offerRetry(null);
    if (what === "list") loadRuns();
    else if (what === "run") loadDetail(currentId);
    else if (what === "preview") refreshPreview();
  });

  // =========================================================== the runs
  /**
   * Reads the list of runs. `quiet` (a reload in the background, when the window comes back into view): the list on the screen stays as it is until the answer is there, a failure says
   * nothing (the list is as it was), and a reload that is already under way is not asked for again. -> how many runs are new on the list (null when there was no answer).
   */
  async function loadRuns({ quiet = false } = {}) {
    if (quiet && runsBusy) return null;
    const serial = ++runsSerial;
    runsBusy = true;
    const before = new Set(runs.map((r) => r.id));
    if (!quiet) { runsState = "loading"; renderRuns(); }
    let fresh = null;
    try {
      const answer = await api.getJson(PATHS.runs);
      const list = readRuns(answer);
      if (serial !== runsSerial || destroyed) return null;
      runs = list;
      runNotes = readNotes(answer);
      renderServerNotes();
      runsState = "ready";
      fresh = list.filter((r) => !before.has(r.id)).length;
      if (currentId && !runs.some((r) => r.id === currentId)) chooseRun("");              // the run in use is not on the list (any more)
      if (retryWith === null || retryWith === "list") { setStatus("ready", TEXT.ready); offerRetry(null); }       // (a failed preview or run keeps its message and its button)
    } catch (err) {
      if (serial !== runsSerial || destroyed) return null;
      if (quiet) return null;
      runsState = "failed";
      setStatus("error", isStale(err) ? STALE_TEXT : TEXT.listFailed(why(err)));
      offerRetry(isStale(err) ? null : "list");
    } finally {
      if (serial === runsSerial) runsBusy = false;
    }
    renderRuns();
    return fresh;
  }

  const runOf = (id) => runs.find((r) => r.id === id) || null;

  function renderRuns() {
    const held = runList.contains(document.activeElement) && document.activeElement.dataset ? document.activeElement.dataset.run : null;      // the button that has the focus: it is drawn again below
    emptyBox.textContent = "";
    runList.textContent = "";
    emptyBox.hidden = !(runsState === "ready" && !runs.length);
    if (!emptyBox.hidden) emptyBox.append(el("p", "st-empty-title", TEXT.emptyTitle), el("p", "st-p", TEXT.emptyText));
    if (runsState === "loading" && !runs.length) emptyBox.hidden = true;
    for (const r of runs) {
      const li = el("li", "st-run");
      const b = el("button", "st-btn st-runbtn");
      b.type = "button";
      b.dataset.run = r.id;
      b.setAttribute("aria-pressed", String(r.id === currentId));
      const main = el("span", "st-run-main");
      main.append(el("span", "st-run-label", r.label || TEXT.noLabel), el("span", "st-run-title", r.title || TEXT.noTitle));
      if (!r.ok) {                                                // a log that cannot be read: listed with the server's reason, and not to be chosen
        b.disabled = true;
        main.append(el("span", "st-note", r.problem || TEXT.unusable));
        b.append(main, el("span", "st-run-state", TEXT.unusableState));
        li.append(b);
        runList.append(li);
        continue;
      }
      const facts = [TEXT.statusWords[r.status] || ""];
      if (r.nShown !== null && r.nItems !== null) facts.push(TEXT.shown(r.nShown, r.nItems));
      if (r.started) facts.push(whenText(r.started));
      if (r.flagsCount) facts.push(plural(r.flagsCount, "flag", "flags"));
      main.append(el("span", "st-hint", facts.filter(Boolean).join(", ")));
      b.append(main, el("span", "st-run-state", r.id === currentId ? TEXT.runChosen : TEXT.chooseRun));
      b.addEventListener("click", () => chooseRun(r.id));
      li.append(b);
      runList.append(li);
    }
    if (held) { const again = runList.querySelector(`[data-run="${held}"]`); if (again && !again.disabled) again.focus({ preventScroll: true }); }
  }

  function chooseRun(id, { save = true } = {}) {
    if (id === currentId) return;
    currentId = id;
    detail = null;
    detailState = "idle";
    confirmTick.checked = false;                                  // a tick belongs to one run and one basis: it never carries over
    preview = null;
    previewState = "idle";
    renderRuns();
    renderSummary();
    renderTimeline();
    if (id) loadDetail(id);
    refreshPreview(id && save ? saveLink() : undefined);
  }

  async function loadDetail(id) {
    if (!id) return;
    const serial = ++detailSerial;
    detailState = "loading";
    renderSummary();
    try {
      const d = readRun(await api.getJson(PATHS.run(id)));
      if (serial !== detailSerial || destroyed || id !== currentId) return;
      detail = d;
      detailState = "ready";
    } catch (err) {
      if (serial !== detailSerial || destroyed || id !== currentId) return;
      detailState = "failed";
      setStatus("error", isStale(err) ? STALE_TEXT : TEXT.runFailed(why(err)));
      offerRetry(isStale(err) ? null : "run");
    }
    renderSummary();
    renderTimeline();
  }

  function renderSummary() {
    summaryBox.textContent = "";
    secS.hidden = !currentId;
    if (!currentId) return;
    const r = runOf(currentId);
    const dl = el("dl", "st-facts");
    const fact = (k, v) => { if (v === "" || v === null || v === undefined) return; dl.append(el("dt", "", k), el("dd", "", String(v))); };
    if (r) {
      fact("Label", r.label || TEXT.noLabel);
      fact("Study", r.title || TEXT.noTitle);
      fact("How it ended", TEXT.statusWords[r.status] || "");
      if (r.nShown !== null && r.nItems !== null) fact("Shown", TEXT.shown(r.nShown, r.nItems));
      fact("Started", whenText(r.started));
      if (r.durationS !== null) fact("Length", `${r.durationS} s from the first stimulus to the last record`);
      if (r.maxGapMs !== null) fact("Largest gap between callbacks", `${Number(r.maxGapMs).toFixed(1)} ms`);
    }
    summaryBox.append(dl);
    if (r && r.notes.length) { const ul = el("ul", "st-notes"); for (const n of r.notes) ul.append(el("li", "", n)); summaryBox.append(ul); }
    if (r) {
      const flags = Object.entries(r.flagCounts);
      summaryBox.append(el("p", flags.length ? "st-note" : "st-hint", flags.length ? TEXT.flagsSome(r.flagsCount) : TEXT.flagsNone));
      if (flags.length) {
        const ul = el("ul", "st-flags");
        for (const [code, n] of flags) ul.append(el("li", "", `${plural(n, "stimulus", "stimuli")}: ${FLAG_TEXT[code]}.`));
        summaryBox.append(ul);
      }
    }
    if (detailState === "loading") summaryBox.append(el("p", "st-hint", TEXT.loading));
    if (detail) {
      const d = detail.display;
      const facts = el("dl", "st-facts");
      const add = (k, v) => { if (v === null || v === undefined || v === "") return; facts.append(el("dt", "", k), el("dd", "", String(v))); };
      add("Refresh interval (estimated)", num(d.refresh_interval_ms) !== null ? `${Number(d.refresh_interval_ms).toFixed(2)} ms` : "not estimated");
      add("Window", num(d.window_width_px) !== null ? `${d.window_width_px} x ${d.window_height_px} px` : "");
      add("Screen", num(d.screen_width_px) !== null ? `${d.screen_width_px} x ${d.screen_height_px} px` : "");
      add("Display scaling", num(d.device_pixel_ratio));
      add("Full screen", typeof d.fullscreen === "boolean" ? (d.fullscreen ? "yes" : "no") : "");
      add("Browser", str(d.browser));
      add("System", str(d.os));
      if (facts.children.length) summaryBox.append(el("h4", "st-subtitle", TEXT.displayTitle), facts);
      if (detail.flagged.length) {
        const ul = el("ul", "st-flagged");
        for (const f of detail.flagged.slice(0, 20)) ul.append(el("li", "", `${f.id}${f.kind ? ` (${f.kind})` : ""}: ${f.flags.map((c) => FLAG_TEXT[c]).join(", ")}.`));
        if (detail.flagged.length > 20) ul.append(el("li", "st-hint", TEXT.flaggedMore(detail.flagged.length - 20)));
        summaryBox.append(ul);
      }
    }
    const links = el("div", "st-actions");
    for (const [kind, label] of [["log", TEXT.csv], ["signal", TEXT.signalCsv]]) {
      const a = el("a", "st-btn st-link", label);
      a.href = api.url(PATHS.file(currentId, kind));
      a.download = "";
      a.rel = "noopener";
      links.append(a);
    }
    summaryBox.append(links, el("p", "st-hint", TEXT.csvHelp));
  }

  // =========================================================== open a saved run file
  bFile.addEventListener("click", () => fileInput.click());
  bRefresh.addEventListener("click", async () => {
    fileStatus.textContent = TEXT.refreshing;
    const n = await loadRuns();
    if (!destroyed) fileStatus.textContent = n === null ? "" : n > 0 ? TEXT.newRuns(n) : TEXT.noNewRuns;
  });
  // The run is made in the presenter's window, so the person comes back to this window: the list is read again then (in the background), not only when the tab is opened.
  const onBack = () => { if (!destroyed && shown && document.visibilityState !== "hidden") loadRuns({ quiet: true }); };
  window.addEventListener("focus", onBack);
  document.addEventListener("visibilitychange", onBack);
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files && fileInput.files[0];
    fileInput.value = "";
    if (!file) return;
    fileStatus.textContent = "";
    if (file.size > MAX_RUN_FILE_BYTES) { fileStatus.textContent = TEXT.fileTooBig; return; }
    let parsed;
    try { parsed = JSON.parse(await file.text()); } catch { fileStatus.textContent = TEXT.fileNotRun; return; }
    if (!isObj(parsed) || !isObj(parsed.header) || !Array.isArray(parsed.events)) { fileStatus.textContent = TEXT.fileNotRun; return; }
    fileStatus.textContent = TEXT.working;
    try {
      const answer = await api.postJson(PATHS.runs, { header: parsed.header, events: parsed.events });
      if (destroyed) return;
      fileStatus.textContent = TEXT.fileOpened;
      await loadRuns();
      const id = isObj(answer) ? str(answer.run_id) : "";
      if (RUN_ID.test(id)) chooseRun(id);
    } catch (err) {
      if (destroyed) return;
      fileStatus.textContent = isStale(err) ? STALE_TEXT : why(err);
    }
  });

  // =========================================================== the presenter window
  const presenterIsOpen = () => { try { return !!presenterWin && !presenterWin.closed; } catch { return false; } };
  /** Opens the presenter, or brings it forward when this tab opened it and it is still there (window.open with the same name would LOAD THE PAGE AGAIN in that window: the study,
   * the chosen picture and video files and the last result are kept in that page only). -> { win, fresh } (fresh: a window that was just opened), or null when the browser blocked it. */
  function openPresenter() {
    if (presenterIsOpen()) {
      try { presenterWin.focus(); } catch { /* the browser may not move a window forward */ }
      setStatus("ready", TEXT.presenterAlready);
      return { win: presenterWin, fresh: false };
    }
    const win = window.open(api.url(PATHS.presenter), "gazewake-presenter");                  // not "noopener": the page tells its opener that it is ready (window.opener)
    if (!win) { say("warn", TEXT.popupBlocked); setStatus("error", TEXT.popupBlocked); return null; }
    presenterWin = win;
    setStatus("ready", TEXT.presenterOpened);
    return { win, fresh: true };
  }
  function clearPending() { if (pendingPresenter) { clearTimeout(pendingPresenter.timer); pendingPresenter = null; } }
  const onMessage = (ev) => {
    if (!pendingPresenter || ev.origin !== location.origin || ev.source !== pendingPresenter.win || !isObj(ev.data)) return;
    if (ev.data.type === "gazewake-study-result" && pendingPresenter.sent) {                    // an open presenter says whether it could use the study
      clearPending();
      setStatus(ev.data.result === "applied" ? "ready" : "error", ev.data.result === "applied" ? TEXT.studySent : ev.data.result === "busy" ? TEXT.studyBusy : TEXT.studyRefused);
      return;
    }
    if (ev.data.type !== "gazewake-presenter-ready" || pendingPresenter.sent) return;
    const { win, study } = pendingPresenter;
    clearPending();
    try { win.postMessage({ type: "gazewake-study", study }, location.origin); setStatus("ready", TEXT.studySent); } catch { setStatus("error", TEXT.studyNotSent); }
  };
  window.addEventListener("message", onMessage);

  bOpen.addEventListener("click", () => { openPresenter(); });
  bTiming.addEventListener("click", () => {
    const open = timingBox.hidden;
    timingBox.hidden = !open;
    bTiming.setAttribute("aria-expanded", String(open));
    timingTick.checked = false;
    timingGo.disabled = true;
    if (open) timingTick.focus();
  });
  timingTick.addEventListener("change", () => { timingGo.disabled = !timingTick.checked; });
  timingCancel.addEventListener("click", () => {
    timingBox.hidden = true;
    timingTick.checked = false;
    timingGo.disabled = true;
    bTiming.setAttribute("aria-expanded", "false");
    bTiming.focus();
  });
  timingGo.addEventListener("click", () => {
    if (!timingTick.checked) return;                              // the button is disabled without the tick; this is the second lock
    const opened = openPresenter();
    timingWin = opened ? opened.win : null;
    timingBox.hidden = true;
    timingTick.checked = false;
    timingGo.disabled = true;
    bTiming.setAttribute("aria-expanded", "false");
    bTiming.focus({ preventScroll: true });                      // the box is gone: the focus goes back to the button that opened it
    if (timingWin) setStatus("ready", TEXT.timingAfter);
  });

  function showStudyResult(r) {
    studyResult.textContent = "";
    if (r.ok) { studyResult.append(el("p", "st-ok", TEXT.checkFine(r.study.items.length))); return; }
    const ul = el("ul", "st-errors");
    for (const e of r.errors) ul.append(el("li", "", e));
    studyResult.append(ul);
    studyArea.setAttribute("aria-invalid", "true");
  }
  studyArea.addEventListener("input", () => { studyArea.removeAttribute("aria-invalid"); studyResult.textContent = ""; });
  bExample.addEventListener("click", () => {
    studyArea.value = JSON.stringify(EXAMPLE_STUDY, null, 2);
    studyArea.removeAttribute("aria-invalid");
    studyResult.textContent = "";
    studyArea.focus();
  });
  bCheck.addEventListener("click", () => { studyArea.removeAttribute("aria-invalid"); showStudyResult(checkStudyText(studyArea.value)); });
  bWith.addEventListener("click", () => {
    studyArea.removeAttribute("aria-invalid");
    const r = checkStudyText(studyArea.value);
    showStudyResult(r);
    if (!r.ok) { studyArea.focus(); return; }
    const opened = openPresenter();
    if (!opened) return;
    const { win, fresh } = opened;
    clearPending();
    pendingPresenter = { win, study: r.study, sent: !fresh, timer: setTimeout(() => { pendingPresenter = null; setStatus("error", TEXT.studyNotSent); }, readyWaitMs) };
    if (!fresh) {                                                 // a presenter that is already open does not announce itself again: the study goes now, and its answer says whether it could use it
      try { win.postMessage({ type: "gazewake-study", study: r.study }, location.origin); } catch { clearPending(); setStatus("error", TEXT.studyNotSent); }
    }
  });

  // =========================================================== the link of this recording (the run, the basis and the marks)
  function linkBody() { return { revision, run_id: currentId, basis, rule, anchors: anchors.map((a) => ({ ...a })) }; }

  /** Writes the choice; resolves true when the server has it. One write at a time; a 409 takes the revision it names and tries once more (the choice is this tab's to make). */
  function saveLink() {
    const job = async () => {
      if (destroyed || !currentId) return true;                    // nothing to keep before a run is chosen
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const answer = await api.putJson(PATHS.link(rid), linkBody());
          const d = readLink(answer);
          if (d.revision !== null) revision = d.revision;
          linkNotes = readNotes(answer);
          renderServerNotes();
          return true;
        } catch (err) {
          if (err && err.status === 409 && isObj(err.body) && Number.isInteger(err.body.revision) && attempt === 0) { revision = err.body.revision; continue; }
          if (!destroyed) say("warn", isStale(err) ? STALE_TEXT : TEXT.linkNotKept(why(err)));
          return false;
        }
      }
      return false;
    };
    chain = chain.then(job, job);
    return chain;
  }

  /** The choice saved with this recording: the basis, the marks and the rule come back at once; the run is chosen again when the list has it. -> the saved run id, or "". */
  async function loadLink() {
    let saved = "";
    try {
      const answer = await api.getJson(PATHS.link(rid));
      const d = readLink(answer);
      if (destroyed) return "";
      linkNotes = readNotes(answer);
      renderServerNotes();
      revision = d.revision;
      anchors = d.anchors;
      rule = d.rule;
      if (d.basis) basis = d.basis;
      saved = d.run;
    } catch { /* a recording without a saved choice answers with an empty one; any other failure leaves the choice in this tab only (a page that is out of date is told by the list of runs) */ }
    renderTimeline();
    return saved;
  }

  // =========================================================== the marks of the flash
  function sceneFrame() {
    const scene = ctx.scene;
    const world = ctx.data && ctx.data.world;
    if (!scene || typeof scene.frameMs !== "function" || !world || !world.length) return null;
    const ms = scene.frameMs();
    if (!Number.isFinite(ms)) return null;
    return { index: frameIndexOf(world, ms), world };
  }
  /** The mark for `flash` from the frame that is showing: the server works out its time from the video's own frame stamps (one rule, in gazewake/stimulus.py). */
  async function mark(flash) {
    markMessage.textContent = "";
    if (!currentId) { markMessage.textContent = TEXT.chooseRunFirst; return; }
    if (detail && !detail.hasFlash) { markMessage.textContent = TEXT.markNoFlash; return; }
    const f = sceneFrame();
    if (!f) { markMessage.textContent = TEXT.markNoVideo; return; }
    if (f.index < 1) { markMessage.textContent = TEXT.markFirst; return; }
    let m = null;
    try { m = readAnchor(await api.getJson(PATHS.anchor(rid, flash, f.index))); } catch (err) { if (!destroyed) markMessage.textContent = isStale(err) ? STALE_TEXT : TEXT.markFailed(why(err)); return; }
    if (destroyed) return;
    if (!m) { markMessage.textContent = TEXT.markFailed(TEXT.unreadable); return; }
    anchors = [...anchors.filter((a) => a.flash !== flash), m].sort((a, b) => a.t_ms - b.t_ms);
    afterMarksChanged();
  }
  function unmark(flash) {
    anchors = anchors.filter((a) => a.flash !== flash);
    afterMarksChanged();
  }
  function afterMarksChanged() {
    confirmTick.checked = false;
    preview = null;
    renderMarks();
    renderPreview();
    refreshPreview(saveLink());
  }
  bMarkStart.addEventListener("click", () => mark("start"));
  bMarkEnd.addEventListener("click", () => mark("end"));
  ruleSelect.addEventListener("change", () => {
    rule = RULES.includes(ruleSelect.value) ? ruleSelect.value : "median";
    refreshPreview(saveLink());
  });
  for (const [value, input] of Object.entries(basisInputs)) {
    input.addEventListener("change", () => {
      if (!input.checked || basis === value) return;
      basis = value;
      confirmTick.checked = false;                                // a tick belongs to one basis
      preview = null;
      renderTimeline();
      refreshPreview(saveLink());
    });
  }

  function renderMarks() {
    markList.textContent = "";
    marksBox.hidden = basis !== "flash_anchors";
    if (marksBox.hidden) return;
    if (!anchors.length) markList.append(el("li", "st-hint", TEXT.noMarks));
    for (const a of anchors) {
      const li = el("li", "st-mark");
      li.append(el("span", "", TEXT.markLine(a.flash, a)));
      const b = el("button", "st-btn", TEXT.removeMark);
      b.type = "button";
      b.setAttribute("aria-label", `${TEXT.removeMark}: ${a.flash === "start" ? "start flash" : "end flash"}`);
      b.addEventListener("click", () => unmark(a.flash));
      li.append(b);
      markList.append(li);
    }
    ruleRow.hidden = anchors.length < 2;
    ruleSelect.value = rule;
    const noVideo = !sceneFrame();
    bMarkStart.disabled = noVideo;
    bMarkEnd.disabled = noVideo;
    if (noVideo) markMessage.textContent = TEXT.markNoVideo;
  }

  // =========================================================== the preview (reads only)
  /** What a preview is asked with: the run, the basis, the rule, the tick, and (when the annotation row has answered) how many notes it holds now and how many of them are this run's. */
  function previewQuery(confirmed) {
    const here = applied.known ? Number(applied.groups[groupOf(currentId)]) || 0 : 0;
    return { run: currentId, basis, rule, confirmed, total: applied.known ? applied.total : null, inGroup: here };
  }

  /** Asks for the preview of the run in use. `after` (a promise) is waited for first: the server reads the marks from the saved choice. */
  async function refreshPreview(after) {
    const serial = ++previewSerial;
    if (!currentId) { previewState = "idle"; preview = null; renderPreview(); renderButtons(); return null; }
    if (basis === "flash_anchors" && !anchors.length) { previewState = "idle"; preview = null; renderPreview(); renderButtons(); return null; }
    previewState = "loading";
    renderPreview();
    renderButtons();
    try {
      if (after && (await after) === false && basis === "flash_anchors") throw new Error("The marks could not be kept, so the preview cannot use them.");
      if (!after) await chain;                                    // a write of the choice that is under way finishes first
      const d = readPreview(await api.getJson(PATHS.preview(rid, previewQuery(confirmTick.checked && basis === "wall_clock"))));
      if (serial !== previewSerial || destroyed) return null;
      if (!d) throw new Error("GazeWake sent a preview that this page cannot read. Reload this page; if it happens again, restart GazeWake.");
      preview = d;
      previewState = "ready";
      previewWhy = "";
      if (retryWith === "preview") { offerRetry(null); setStatus("ready", TEXT.ready); }
      renderPreview();
      renderButtons();
      return d;
    } catch (err) {
      if (serial !== previewSerial || destroyed) return null;
      preview = null;
      previewState = "failed";
      previewWhy = isStale(err) ? STALE_TEXT : TEXT.previewFailed(why(err));
      setStatus("error", previewWhy);
      offerRetry(isStale(err) ? null : "preview");
      renderPreview();
      renderButtons();
      return null;
    }
  }

  function list(title, items, cls) {
    const box = el("div", cls);
    box.append(el("h5", "st-minititle", title));
    const ul = el("ul", "st-parts");
    for (const t of items) ul.append(el("li", "", t));
    box.append(ul);
    return box;
  }

  function renderPreview() {
    previewBox.textContent = "";
    if (!currentId) { previewBox.append(el("p", "st-hint", TEXT.chooseRunFirst)); return; }
    if (basis === "flash_anchors" && !anchors.length) { previewBox.append(el("p", "st-hint", TEXT.needMark)); return; }
    if (previewState === "loading") { previewBox.append(el("p", "st-hint", TEXT.working)); return; }
    if (previewState === "failed") { previewBox.append(el("p", "st-error", previewWhy)); return; }
    if (!preview) return;
    const p = preview;
    previewBox.append(el("p", "st-basis", TEXT.basisLine(p.basisText)));
    previewBox.append(el("p", "st-counts", TEXT.countLine(p.count, p.nShown)));
    if (p.outside.total) previewBox.append(el("p", "st-p", TEXT.outsideLine(p.outside)));
    if (p.noEnd) previewBox.append(el("p", "st-p", TEXT.noEndLine(p.noEnd)));
    if (p.problem) previewBox.append(el("p", "st-error", p.problem.error));
    // the uncertainty is TWO LISTS, each part by itself; there is no sum anywhere
    previewBox.append(list(TEXT.knownTitle, p.known.length ? p.known.map((k) => `${k.what}: ${TEXT.unitMs(k.ms)}`) : [TEXT.knownNone], "st-known"));
    previewBox.append(list(TEXT.unmeasuredTitle, p.unmeasured, "st-unmeasured"));
    previewBox.append(el("p", "st-hint", TEXT.separate));
    if (p.notes.length) { const ul = el("ul", "st-notes"); for (const n of p.notes) ul.append(el("li", "", n)); previewBox.append(ul); }
  }

  function renderTimeline() {
    for (const [value, input] of Object.entries(basisInputs)) input.checked = basis === value;
    renderMarks();
    renderPreview();
    renderButtons();
    renderApplied();
  }

  /** The buttons follow what is known now: nothing can be added without a preview that has notes and no refusal, and (on the PC-clock basis) the tick. */
  function renderButtons() {
    const wall = basis === "wall_clock";
    confirmBox.hidden = !(wall && currentId);
    if (preview && wall && preview.confirmationText) confirmLabel.textContent = preview.confirmationText;
    const ready = !!preview && previewState === "ready" && preview.count > 0 && !preview.problem;
    bAdd.disabled = busy || !ready || (wall && !confirmTick.checked);
    bRemove.disabled = busy || !(applied.generated > 0);
  }
  confirmTick.addEventListener("change", () => { renderButtons(); });

  // =========================================================== what is on the timeline (read back from the annotation row)
  /** Hands a request to the annotation row. Resolves with its answer; a row that does not answer gives {ok: false, code: "no_answer", error}. */
  function askRow(detailOfEvent, noAnswerText) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (r) => { if (settled) return; settled = true; clearTimeout(timer); resolve(isObj(r) ? r : { ok: false, code: "no_answer", error: noAnswerText }); };
      const timer = setTimeout(() => finish({ ok: false, code: "no_answer", error: noAnswerText }), answerWaitMs);
      bus.dispatchEvent(new CustomEvent("annotations:import", { detail: { ...detailOfEvent, done: finish } }));
    });
  }

  async function refreshApplied() {
    const r = await askRow({ report: true }, TEXT.noAnswerKnown);
    if (destroyed) return;
    if (r.ok) applied = { known: true, loading: false, noAnswer: false, total: Number(r.total) || 0, generated: Number(r.generated) || 0, groups: isObj(r.groups) ? r.groups : {} };
    else applied = { known: false, loading: r.code === "not_loaded", noAnswer: r.code === "no_answer", total: 0, generated: 0, groups: {} };
    renderApplied();
    renderButtons();
  }
  const onChanged = () => { refreshApplied(); };
  bus.addEventListener("annotations:changed", onChanged);

  function renderApplied() {
    appliedLine.textContent = "";
    if (!applied.known) { appliedLine.textContent = applied.loading ? TEXT.loadingRow : applied.noAnswer ? TEXT.noAnswerKnown : ""; return; }
    const group = groupOf(currentId);
    const here = group && Number(applied.groups[group]) || 0;
    const others = applied.generated - here;
    const parts = [];
    if (currentId) {
      if (!here) parts.push(TEXT.appliedNone);
      else if (preview && preview.count === here) parts.push(TEXT.appliedAll(here));
      else if (preview) parts.push(TEXT.appliedSome(here, preview.count));
      else parts.push(`On the timeline: ${plural(here, "note", "notes")} of this run.`);
    }
    if (others > 0) parts.push(TEXT.appliedOther(others));
    appliedLine.textContent = parts.join(" ");
    appliedLine.dataset.state = here ? "on" : "off";
  }

  bAdd.addEventListener("click", async () => {
    if (busy || !currentId) return;
    resultLine.textContent = "";
    const wall = basis === "wall_clock";
    const confirmed = wall && confirmTick.checked;                // read now: the tick at the moment of the press is the one that counts
    if (wall && !confirmed) { resultLine.textContent = TEXT.needTick; return; }
    const hadFocus = document.activeElement === bAdd;               // a button that is switched off while it works loses the focus: it gets it back below
    busy = true;
    renderButtons();
    resultLine.textContent = TEXT.adding;
    try {
      if (basis === "flash_anchors") await chain;
      const d = readPreview(await api.getJson(PATHS.preview(rid, previewQuery(confirmed))));
      if (destroyed) return;
      if (!d) throw new Error("GazeWake sent a preview that this page cannot read.");
      preview = d;
      previewState = "ready";
      renderPreview();
      if (d.problem) { resultLine.textContent = d.problem.error; return; }
      if (d.needsConfirmation && !d.confirmed) { resultLine.textContent = TEXT.needTick; return; }
      const group = d.group || groupOf(currentId);
      const r = await askRow({ group, items: d.items }, TEXT.noAnswerAdd);
      if (destroyed) return;
      if (!r.ok) { resultLine.textContent = r.error; say("warn", r.error); return; }
      const text = r.unchanged ? TEXT.addedSame : TEXT.added(r.added);
      resultLine.textContent = text;
      say("info", text);
    } catch (err) {
      if (destroyed) return;
      resultLine.textContent = isStale(err) ? STALE_TEXT : TEXT.previewFailed(why(err));
    } finally {
      busy = false;
      if (!destroyed) { await refreshApplied(); renderApplied(); renderButtons(); if (hadFocus && !bAdd.disabled) bAdd.focus({ preventScroll: true }); }
    }
  });

  bRemove.addEventListener("click", async () => {
    if (busy) return;
    resultLine.textContent = "";
    const hadFocus = document.activeElement === bRemove;
    busy = true;
    renderButtons();
    resultLine.textContent = TEXT.removing;
    try {
      const r = await askRow({ group: LANE_PREFIX, items: [] }, TEXT.noAnswerRemove);
      if (destroyed) return;
      if (!r.ok) { resultLine.textContent = r.error; say("warn", r.error); return; }
      const text = r.removed ? TEXT.removed(r.removed) : TEXT.removedNone;
      resultLine.textContent = text;
      say("info", text);
    } finally {
      busy = false;
      if (!destroyed) { await refreshApplied(); renderApplied(); renderButtons(); if (hadFocus && !bRemove.disabled) bRemove.focus({ preventScroll: true }); }
    }
  });

  // =========================================================== start
  setStatus("loading", TEXT.loading);
  renderRuns();
  renderTimeline();
  Promise.all([loadRuns(), loadLink()]).then(([, saved]) => {
    if (destroyed) return;
    if (saved && !currentId && runs.some((r) => r.id === saved)) chooseRun(saved, { save: false });
    refreshApplied();
  });

  return {
    resize() {},
    onShow() { shown = true; if (!destroyed) { loadRuns(); refreshApplied(); if (previewState === "failed") refreshPreview(); } },
    onHide() { shown = false; },
    destroy() {
      destroyed = true;
      clearPending();
      bus.removeEventListener("annotations:changed", onChanged);
      window.removeEventListener("message", onMessage);
      window.removeEventListener("focus", onBack);
      document.removeEventListener("visibilitychange", onBack);
      root.removeEventListener("keydown", onKeyDown);
      root.remove();
    },
    state: () => ({ available: true, run: currentId, basis, anchors: anchors.map((a) => ({ ...a })), rule, revision, preview, previewState, applied: { ...applied }, runs: runs.length }),
  };
}
