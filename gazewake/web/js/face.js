// The "Face" tab of the analysis drawer (docs/FEATURES_SPEC.md, Face plug-in socket; an OPTIONAL feature that is off unless the owner switches it on, and EXPERIMENTAL: not validated on real
// recordings). It turns ONE separately recorded face file into lines of NUMBERS that estimate how a face may be moving: a table of numbers that another program wrote (a CSV in a folder called
// face_camera next to the recording's zip file) or the output of a program that the person who set up GazeWake has installed and that GazeWake starts. The numbers appear in the list of signals
// under "Face camera (estimated)". GazeWake ships no such program. The tab gives no word for a state of mind, no judgement about a person, it never uses the scene video, it shows no picture and no
// frame of the face (there is no picture, video or canvas element in this file), and nothing is read until the person at this PC has confirmed the text that GazeWake shows.
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state(), internals }
//   options (the self-test only): pollMs (default 1000: once a second, and only while a job runs), timers {set(fn, ms) -> id, clear(id)} (default setTimeout and clearTimeout),
//                                 reload () -> void (default: location.reload())
//
// WHAT THE TAB SHOWS (top to bottom)
//   Banner        one sentence that never goes away: experimental, not validated on real recordings, every number an estimate.
//   The face file the server's own sentence for the state, the server's own note when an earlier confirmation was voided (a replaced file), what lies in the folder (Face file 1, 2 ...: kind, size, date;
//                 never a name or a path), the one that would be read, and, for a recording
//                 that needs a program, the programs to choose from (name, version, licence and its class "declared by whoever set it up"). A name made of markup is only text.
//   Confirmation  "Set up face analysis for this recording" (what it is and is not), then the server's confirmation text WORD FOR WORD, the notes of the server (GazeWake cannot check this; what is
//                 sampled of the file; a re-encoded copy of the scene video is not caught; a program cannot be stopped from reading other files), the eight cautions (NOT collapsible), a REQUIRED
//                 reference (a form or file number, never a name: it is saved with the confirmation), the tick boxes, "Confirm". Confirm is off until everything is ticked and filled. Once
//                 confirmed: "Withdraw the confirmation". It is the operator's statement; GazeWake cannot check it and the tab never says that it can.
//   Reading       "Read the numbers" / "Start the program" (on only when the SERVER says it may be started), a progress bar and "Stop reading".
//   Result        NUMBERS ONLY, worked out by the server: the program's stamp, the eight cautions again, for every line its scale and unit, how many steps have a number, how many have none, the
//                 lowest, the average and the highest. Where the lines appear (unticked, in the signal list under "Face camera (estimated)", after the page is loaded again; shifted in the Alignment
//                 tab), "Show saved estimates" (attach), "Show them now (reloads this page)", "Download face estimates (CSV)".
//   Delete        "Delete face results and my confirmation", with a question first.
// WHAT THE TAB NEVER DOES. No claim that the numbers are right, no word about a person's state. No request of its own (api.js only), no storage of the browser, no markup made from text (textContent and
// values only). It asks about the progress once a second only while it is the tab on the screen AND a job runs: onHide, destroy and a hidden page stop it. What it sends is what the person did: the
// version of the confirmation text and the mark of the file (and program) that were ON THE SCREEN when "Confirm" was pressed, the reference the person typed, whether the licence box was ticked.
//
// THE SERVER. gazewake/api_face.py decides; every address and every reader of an answer is in the first part of this file (PATHS, read*), the ONE place to change when the server differs.
// R = api/rec/<rid>/face. A refusal is 400, 409, 412 or 413 with {error, code}; the sentence is shown as it is. 404 and 403 mean "this page is out of date" (api.js).
//   GET  R              the status { version: 1, state: one of STATES, text: sentence, problem: null | {code, text},
//                         notice: null | {code, text}, (an earlier confirmation stopped counting, say because the file was replaced, and its numbers were deleted: the server's own sentence, shown as it is)
//                         caveats: [{id, text}] (EXACTLY the eight ids of CAVEAT_IDS, in that order: anything else and the page shows no numbers and cannot confirm),
//                         notes: { cannot_check, fingerprint, scene_limit, engine_limit, no_engine, facs_review },  (the fixed sentences of gazewake/face.py; facs_review null = reviewed)
//                         files: [{kind: "table"|"video", size_bytes, modified: "YYYY-MM-DD..."|null, usable: bool, why_not: sentence|null}]   (what lies in face_camera: never a name),
//                         file: null | {kind, size_bytes, modified, mark: 12 hex | null},   (the one that would be read; mark = Binding.mark() of the file for a table)
//                         engines: [{id: 8 hex, name, version, licence, licence_class, usable: bool, why_not: sentence|null, mark: 12 hex | null}],  (mark = Binding.mark() of file AND program)
//                         confirmation: { version: n, text: sentence, licence_statement: null | sentence, reference_hint: sentence, given: bool, changed: bool, given_utc: null | "...Z",
//                                         reference: null | text, engine: null | 8 hex },   (changed: a confirmation exists for ANOTHER file or program or text)
//                         job: null | {state, fraction: 0..1, rows: n, stopping: bool, code, text, says}, outcome: null | {state: "done"|"failed"|"cancelled", code, text, says},   (text: the server's own fixed
//                         sentence; says: the words of a program, already prefixed "The program says" and cut by the server: shown as text only, cut again at 400 characters)
//                         result: null | {source: "table"|"program", stamp: text | null, analysed_utc, rows, rows_usable, bin_ms, duration_s, notes: [sentence], attached: bool,
//                                          series: [{id: face_au<nn>_<r|c>_est | face_usable_est, label, unit, description, lo, hi, n, n_numbers, min, max, mean}]},
//                         can: { confirm, revoke, start, cancel, attach, forget, download } }
//   GET  R/progress     { version, state: "none"|"running"|"done"|"failed"|"cancelled", fraction, rows, stopping, code, text, says }: reads no file; asked once a second while the state is "running"
//   POST R/confirm      body { version, mark, engine: 8 hex | null, reference, licence_checked } -> the status;  409 file_changed / engine_changed / confirmation_version, 400 reference_invalid,
//                       412 licence_unchecked
//   POST R/revoke  R/start  R/cancel  R/attach   body {} -> the status (start: 202, state "running");  412 not_confirmed
//   POST R/forget       body { confirm: true } -> the status (cancels a running job, deletes the results and the confirmation, takes the lines out of the session)
//   GET  api/rec/<rid>/export/face.csv    the file of estimates (the shift of the Alignment tab is applied by the server); 412 not_confirmed, 409 no_result
// Every write has a JSON body (api.postJson sends {} for none), so the server reads it, and checks the origin, first. Each control is on only when BOTH the page's own rule and the server's `can`
// say so; a status without `can` turns every control off.
import { isStale, STALE_TEXT } from "./api.js";
import { shortcutKey } from "./keys.js";

export const FEATURE = "face";
export const POLL_MS = 1000;                          // once a second while a job runs
export const POLL_BACKOFF_MAX_MS = 5000;
export const RELOAD_GIVE_UP_MS = 5000;                  // "Show them now" reloads the page; when a question of the browser ("Leave this page?") is answered with Stay, the button comes back after this long
export const POLL_GONE_AFTER = 3;                     // answers that fail in a row before the page says that GazeWake does not answer
export const REFERENCE_MIN_CHARS = 3;                 // gazewake/face.py REFERENCE_MIN, REFERENCE_MAX: the page only keeps an empty or absurd text from being sent; the server's rules decide
export const REFERENCE_MAX_CHARS = 80;
export const MAX_FILES = 8;
export const MAX_ENGINES = 8;
export const MAX_TRACKS = 60;                         // gazewake/face.py MAX_COLUMNS (40) plus the share of usable lines, with room
export const CSV_NAME = "face_estimates.csv";
export const STYLE_URL = new URL("../css/face.css", import.meta.url).href;
export const STATES = ["no_file", "several_files", "refused", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled"];
export const PROGRESS_STATES = ["none", "running", "done", "failed", "cancelled"];
export const CAVEAT_IDS = ["movement_only", "estimates", "unchecked_here", "conditions", "scale", "gaps", "clock", "privacy"];
export const LICENCE_CLASSES = ["permissive", "copyleft", "research-only", "commercial", "unknown"];
export const KINDS = ["table", "video"];
const NO_FILE_STATES = new Set(["no_file", "several_files", "refused", "unreadable"]);
const RID = /^[A-Za-z0-9_-]{1,64}$/;
const TRACK_ID = /^face_(?:au\d{2}_[rc]_est|usable_est)$/;
const ENGINE_ID = /^[0-9a-f]{8}$/;
const MARK = /^[0-9a-f]{12}$/;
const DATE = /^(\d{4}-\d{2}-\d{2})/;

// ---------------------------------------------------------------- the addresses (the server's names; nothing else in this file spells an address)

export const PATHS = {
  status: (rid) => `api/rec/${rid}/face`,
  progress: (rid) => `api/rec/${rid}/face/progress`,
  confirm: (rid) => `api/rec/${rid}/face/confirm`,
  revoke: (rid) => `api/rec/${rid}/face/revoke`,
  start: (rid) => `api/rec/${rid}/face/start`,
  cancel: (rid) => `api/rec/${rid}/face/cancel`,
  attach: (rid) => `api/rec/${rid}/face/attach`,
  forget: (rid) => `api/rec/${rid}/face/forget`,
  csv: (rid) => `api/rec/${rid}/export/face.csv`,
};

// ---------------------------------------------------------------- the words

export const STATE_FALLBACK = {                       // gazewake/face.py STATE_TEXT: the sentences the page uses when the server sent none
  no_file: "No face file was found. Put a table of numbers that another program wrote about the face recording in a folder called face_camera, next to the recording's zip file.",
  several_files: "More than one file was found in the folder called face_camera. Keep only one.",
  refused: "This looks like the scene camera video of a recording. Face analysis is only for a separate face-camera file.",
  unreadable: "The face file could not be read.",
  needs_confirmation: "Please read the confirmation and confirm before anything is read.",
  ready: "The file is confirmed. You can read it now.",
  running: "The numbers are being read.",
  done: "The numbers are read and saved on this PC. They are estimates.",
  failed: "The numbers could not be read. Nothing was kept.",
  cancelled: "The reading was stopped. Nothing was kept.",
};
export const TEXT = {
  unavailable: "The face add-on is not switched on in this GazeWake, so this tab does nothing.",
  noRecording: "This page cannot tell which recording it belongs to, so this tab does nothing.",
  banner: "Experimental, not validated on real recordings. Every number here is an estimate of facial movement.",
  lead: "Turns a table of numbers about a separate recording of one person's face into lines that estimate how the face may be moving, with one value of each kind for every 0.2 seconds. "
    + "Another program makes the numbers. GazeWake reads them, and can start such a program if the person who set up GazeWake has installed one.",
  limit: "The lines say nothing about what a person thinks or is like. GazeWake never gives the scene video to a program here. GazeWake itself uploads nothing, and the numbers stay on this PC until you download them. A program that someone installed for GazeWake is a separate program that GazeWake cannot control (see Program, below).",
  loading: "Loading ...",
  ready: "Ready.",
  tryAgain: "Try again",
  loadFailed: (why) => `The face add-on could not be loaded. ${why}`,
  pollFailed: "The progress could not be read just now. GazeWake tries again by itself.",
  pollGone: "GazeWake has not answered for a while. Check that the GazeWake window is still open.",
  unreadable: "GazeWake sent something this page cannot read, so nothing can be done here. Reload this page; if it happens again, restart GazeWake.",
  // the file
  fileTitle: "The face file",
  emptyHelp: "GazeWake reads a face file only from a folder called face_camera, next to the recording's zip file, and only after you have confirmed it. It never uses the scene video.",
  ownerHelp: "Whoever set up GazeWake can put a table of numbers (a CSV file written by another program) into that folder, or install a program for GazeWake to start. Then press the button below.",
  checkAgain: "Look at the folder again",
  filesTitle: "In the folder",
  fileLine: (n, size, date) => `Face file ${n}: ${size}, last changed ${date}`,
  fileUsable: "Can be used.",
  fileNotUsable: (why) => `Not used. ${why}`,
  noDate: "date not known",
  factFile: "File",
  fileName: (n) => `Face file ${n}`,
  factKind: "Kind",
  factSize: "Size",
  factDate: "Last changed",
  kindTable: "A table of numbers written by another program",
  kindVideo: "A recording that a program has to read",
  programTitle: "Program",
  programHelp: "This recording is read by a separate program. Choose one. GazeWake starts it, gives it only this file, and cannot control what else it does.",
  programNone: "No program that GazeWake can use was found.",
  programLine: (name, version) => `${name} ${version}`,
  programLicence: (licence, cls) => `Licence: ${licence} (${cls}, declared by whoever set it up)`,
  programNot: (why) => `Not usable. ${why}`,
  tableNote: "This is a table of numbers. GazeWake reads it and starts no program.",
  // the confirmation
  confirmTitle: "Confirmation",
  introIs: "What this is: lines that estimate how a face may be moving, for example how strongly a lip corner may be pulled, made from a separate recording of one person's face.",
  introIsNot: "What this is not: it does not tell what a person experiences, thinks or is like, it does not tell who a person is, and it does not use the scene video.",
  setUp: "Set up face analysis for this recording",
  setUpHint: "Nothing is read until you have confirmed the text that follows.",
  setUpNoProgram: "This recording has to be read by a program, and GazeWake found none that it can use, so there is nothing to confirm yet.",
  confirmLead: "GazeWake does not analyse the face file until the person at this PC has confirmed the text below. Before that it only looks at the size, the date and ten small pieces of the file, to tell it from other files. "
    + "The text comes from GazeWake. The confirmation is saved on this PC together with the results until you delete them.",
  referenceLabel: "Where the agreement is written down (a form number or a file number, never a name)",
  referenceHelp: "GazeWake saves this on this PC with your confirmation. Type only a form or file number, never a name or an email address.",
  tickLabel: "I have read the text above and I confirm it for the face file shown here.",
  confirmHint: "To confirm: read the text, enter where the agreement is written down and tick every box.",
  confirmHintProgram: "To confirm: choose the program, read the text, enter where the agreement is written down and tick every box.",
  confirmButton: "Confirm",
  noText: "GazeWake did not send the whole confirmation (its text and its notes), so nothing can be confirmed here.",
  noCaveats: "GazeWake did not send the eight points that belong with these numbers, so nothing can be confirmed or shown here.",
  noFacts: "GazeWake did not send the facts of the face file, so nothing can be confirmed here.",
  fileChanged: "The file or the program is not the one that was confirmed: it was replaced or changed. Please read the text again and confirm again.",
  changedAgain: "The text, the file or the program changed, so the ticks were taken away. Please read it again.",
  confirmedText: "Confirmed for this face file. GazeWake asks again if it can tell that the file or the program has changed; the note above says what it looks at.",
  confirmedOn: (date) => `Confirmed on ${date}.`,
  confirmedRef: (ref) => `Written down in: ${ref}`,
  withdraw: "Withdraw the confirmation and delete the saved numbers",
  withdrawNote: "Withdrawing stops a running job and deletes the saved numbers and the confirmation from this PC. Nothing is kept: to read the file again you confirm again and the reading starts from the beginning. "
    + "GazeWake takes the face lines out of its session at once, this page empties them now, and it drops them from its signal list when it is loaded again.",
  withdrawn: "The confirmation was withdrawn and the saved numbers were deleted.",
  // the eight points that travel with the numbers
  cavTitle: "Keep in mind",
  cavLead: "These eight points belong with the numbers. They cannot be closed.",
  // the reading
  runTitle: "Reading the numbers",
  runHelp: "Reads the table, or lets the chosen program work, and turns the numbers into lines with one value for every 0.2 seconds. A long file takes a while. You can stop it at any time.",
  startTable: "Read the numbers",
  startProgram: "Start the program",
  startAgain: "Start again",
  startAgainNote: "Starting again replaces the numbers shown here. Download them first if you need them.",
  needConfirm: "Confirm first. Until then GazeWake does not analyse the face file.",
  progressLabel: "Progress of the reading",
  progressLine: (pct) => `${pct} % done.`,
  rowsLine: (n) => `${n.toLocaleString("en-US")} lines read so far.`,
  working: "Working out how far this has come ...",
  cancel: "Stop reading",
  stopping: "Stopping ...",
  // the result
  resultTitle: "Result",
  resultLead: "Numbers only, worked out from the whole file. They are estimates of facial movement, each line with its own scale.",
  madeBy: "Made by",
  tableMade: "A table of numbers that another program wrote. GazeWake does not know which program.",
  factSteps: "Steps",
  factStep: "One number every",
  factLength: "Length",
  factRows: "Lines read",
  factUsable: "Lines with a usable face",
  stepsLine: (n) => n.toLocaleString("en-US"),
  secondsLine: (s) => `${Number(s.toFixed(3)).toLocaleString("en-US")} seconds`,
  tracksTitle: "The lines that were made",
  trackUnit: "Unit",
  trackScale: "Scale",
  scaleLine: (lo, hi) => `${lo} to ${hi}`,
  trackWith: "Steps with a number",
  trackWithout: "Steps without a number",
  trackLow: "Lowest",
  trackMean: "Average",
  trackHigh: "Highest",
  noNumber: "no number",
  facsFallback: "The names of the action units were entered from memory of the Facial Action Coding System. A person who knows that system has to check them against the manual before anyone relies on them.",
  // where the lines go
  linesTitle: "Where the lines appear",
  linesNote: "The lines appear in the list of signals under 'Face camera (estimated)'. They are not ticked at first: tick the ones you want to see.",
  linesListed: "The lines are in the list of signals on this page already, under 'Face camera (estimated)'.",
  linesReload: "They come into the list of signals when this page is loaded again.",
  linesSaved: "The numbers are saved on this PC but are not in the session yet. Press 'Show saved estimates' to put the lines there.",
  alignNote: "The face camera has its own clock. To line the lines up with the video, use the row 'Face camera (estimated)' in the Alignment tab.",
  openAlign: "Open the Alignment tab",
  attach: "Show saved estimates",
  attachedNote: "The lines are in the session now. Press 'Show them now' to see them in the list of signals.",
  reload: "Show them now (reloads this page)",
  reloading: "Reloading this page ...",
  staleLines: "This page still lists face lines that GazeWake no longer holds. They stay empty until this page is loaded again.",
  reloadOnly: "Reload this page",
  // the numbers file
  downloadTitle: "Numbers file",
  downloadLead: "A table with the estimates of every line, the program that made them and a short caution on every row. The times are shifted as in the Alignment tab. It holds numbers about a person's "
    + "face recording: move it to your protected project folder and delete the download.",
  download: "Download face estimates (CSV)",
  preparing: "Preparing the file ...",
  handed: "The file was handed to your browser. Look in its download folder.",
  emptyFile: "GazeWake sent an empty file, so nothing was saved.",
  // delete
  deleteTitle: "Delete",
  forget: "Delete face results and my confirmation",
  forgetTitle: "Delete the face results?",
  forgetText: "This deletes the saved numbers and your confirmation from this PC and takes the face lines out of GazeWake's session. It does not touch the face file or the scene video. A time shift that you saved for the face camera "
    + "in the Alignment tab stays in the shifts file of this recording (it is a number about time, not face data); it is used again if face numbers are attached again.",
  forgetYes: "Yes, delete them",
  forgetNo: "Keep them",
  forgotten: "The face results and your confirmation were deleted. This page empties the face lines now and drops them from its signal list when it is loaded again.",
  // what went wrong, by action
  failConfirm: "The confirmation was not accepted.",
  failRevoke: "The confirmation could not be withdrawn.",
  failStart: "Nothing was started.",
  failCancel: "The reading could not be stopped.",
  failAttach: "The lines could not be put into the session.",
  failForget: "The results could not be deleted.",
  failDownload: "The file could not be made.",
};

// ---------------------------------------------------------------- small tools

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const str = (x, max = 400) => (typeof x === "string" ? x.slice(0, max) : "");
const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
const nat = (x) => (Number.isInteger(x) && x >= 0 ? x : null);
const unit01 = (x) => (num(x) === null ? 0 : Math.min(1, Math.max(0, x)));
const dateOf = (x) => { const m = DATE.exec(typeof x === "string" ? x : ""); return m ? m[1] : null; };
const setText = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const setHidden = (node, hidden) => { if (node.hidden !== hidden) node.hidden = hidden; };
const setDisabled = (node, disabled) => { if (node.disabled !== disabled) node.disabled = disabled; };
const setAttr = (node, name, value) => { if (node.getAttribute(name) !== value) node.setAttribute(name, value); };

function ensureStyleLink() {
  const have = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === STYLE_URL);
  if (!have) {
    const link = el("link");
    link.rel = "stylesheet";
    link.href = STYLE_URL;
    document.head.appendChild(link);
  }
}

/** True when the session says that the server has the face add-on (a list that holds "face"). */
export function faceAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

/**
 * Whether a key press belongs to a control of this tab (it stops there and never reaches the player or the annotation row): every letter, digit and arrow key typed in a text field or a choice of
 * programs. A key with Ctrl, Alt or Meta is the browser's. On a button or a tick box only the keys that move a caret or a list are taken; Space and Enter stay the control's own.
 */
export function ownsKey(ev) {
  if (!ev || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return false;
  const target = ev.target;
  if (!target || typeof target.closest !== "function") return false;
  const field = target.closest("input, select, textarea");
  if (!field) return false;
  if (/^(?:Arrow(?:Left|Right|Up|Down)|Home|End|PageUp|PageDown|Delete)$/.test(ev.key)) return true;
  if (field.tagName === "INPUT" && (field.type === "checkbox" || field.type === "radio")) return false;
  return /^[0-9]$/.test(ev.key) || /^[a-z]$/.test(shortcutKey(ev));
}

// ---------------------------------------------------------------- numbers and times as words

/** "1.5 MB" (binary units, one decimal from kilobytes on). */
export function formatBytes(n) {
  const b = Math.max(0, Number(n) || 0);
  if (b < 1024) return `${Math.round(b)} bytes`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = b / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(1)} ${units[i]}`;
}

/** "0:01:23" from seconds (hours not padded). */
export function formatClock(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

/** A value for a person: five significant digits at most, no trailing zeros; "no number" for anything that is not a finite number. */
export function formatValue(x) {
  if (typeof x !== "number" || !Number.isFinite(x)) return TEXT.noNumber;
  if (x === 0) return "0";
  const a = Math.abs(x);
  if (Number.isInteger(x) && a < 1e6) return String(x);
  if (a >= 1e6 || a < 1e-4) return x.toExponential(2).replace("e+", "e");
  return String(Number(x.toPrecision(5)));
}

/**
 * What the person typed in the reference field, judged only as far as the page may: -> { ok, text } where `text` is the trimmed text. It is ok from REFERENCE_MIN_CHARS to REFERENCE_MAX_CHARS
 * characters (counted as the server counts them: code points). Whether it LOOKS like a form or file number is the server's to say (its sentence reaches the page); the page does not repeat that rule.
 */
export function readReference(raw) {
  const text = typeof raw === "string" ? raw.trim() : "";
  const n = Array.from(text).length;
  return { ok: n >= REFERENCE_MIN_CHARS && n <= REFERENCE_MAX_CHARS, text };
}

// ---------------------------------------------------------------- the readers of the server's answers

function readNotesList(list, max = 6) {
  return (Array.isArray(list) ? list : []).filter((s) => typeof s === "string" && s.trim()).slice(0, max).map((s) => s.slice(0, 400));
}

function readFileEntry(f) {
  if (!isObj(f)) return null;
  return {
    kind: KINDS.includes(f.kind) ? f.kind : null, sizeBytes: nat(f.size_bytes), modified: dateOf(f.modified), usable: f.usable === true, whyNot: str(f.why_not, 400) || null,
    mark: MARK.test(str(f.mark, 20)) ? f.mark : null,
  };
}

function readEngine(e) {
  if (!isObj(e) || !ENGINE_ID.test(str(e.id, 20))) return null;
  const cls = str(e.licence_class, 20);
  return {
    id: e.id, name: str(e.name, 80) || "program", version: str(e.version, 40), licence: str(e.licence, 200), licenceClass: LICENCE_CLASSES.includes(cls) ? cls : "unknown", usable: e.usable === true,
    whyNot: str(e.why_not, 400) || null, mark: MARK.test(str(e.mark, 20)) ? e.mark : null,
  };
}

/** The eight cautions, or null when they are not exactly the eight of CAVEAT_IDS in that order, each with a text: the page then shows no numbers and cannot confirm (it fails closed). */
function readCaveats(list) {
  if (!Array.isArray(list) || list.length !== CAVEAT_IDS.length) return null;
  const out = [];
  for (let i = 0; i < list.length; i++) {
    const c = list[i];
    if (!isObj(c) || c.id !== CAVEAT_IDS[i] || typeof c.text !== "string" || !c.text.trim()) return null;
    out.push({ id: c.id, text: c.text.slice(0, 1000) });
  }
  return out;
}

/** The progress of a job, from the status ("job") or from the progress route: { state, fraction 0..1, rows|null, stopping, text|null }. */
function readJob(j) {
  if (!isObj(j)) return null;
  return { state: PROGRESS_STATES.includes(j.state) ? j.state : "none", fraction: unit01(j.fraction), rows: nat(j.rows), stopping: j.stopping === true, text: str(j.text, 400) || null, says: str(j.says, 400) || null };
}

/** The server's note that an earlier confirmation stopped counting (a swapped file, a changed program, a result that could not be used): { code, text } or null. Its sentence is the server's own. */
function readNotice(n) {
  if (!isObj(n) || typeof n.text !== "string" || !n.text.trim()) return null;
  return { code: str(n.code, 60), text: n.text.slice(0, 600) };
}

function readOutcome(o) {
  if (!isObj(o) || !["done", "failed", "cancelled"].includes(o.state)) return null;
  return { state: o.state, text: str(o.text, 400) || null, says: str(o.says, 400) || null };
}

function readResult(r) {
  if (!isObj(r)) return null;
  const series = [];
  const seen = new Set();
  for (const s of Array.isArray(r.series) ? r.series : []) {
    if (!isObj(s)) continue;
    const id = str(s.id, 60);
    if (!TRACK_ID.test(id) || seen.has(id) || series.length >= MAX_TRACKS) continue;
    seen.add(id);
    const steps = nat(s.n), withNumber = nat(s.n_numbers);
    series.push({
      id, label: str(s.label, 120) || id, unit: str(s.unit, 80), description: str(s.description, 500), lo: num(s.lo), hi: num(s.hi), steps, withNumber,
      without: steps !== null && withNumber !== null && withNumber <= steps ? steps - withNumber : null, min: num(s.min), mean: num(s.mean), max: num(s.max),
    });
  }
  const bin = num(r.bin_ms), duration = num(r.duration_s);
  return {
    source: r.source === "program" ? "program" : "table", stamp: str(r.stamp, 500) || null, analysed: dateOf(r.analysed_utc), rows: nat(r.rows), rowsUsable: nat(r.rows_usable),
    binS: bin !== null && bin > 0 ? bin / 1000 : null, durationS: duration !== null && duration >= 0 ? duration : null, notes: readNotesList(r.notes), attached: r.attached === true, series,
  };
}

function readCan(c) {
  const o = isObj(c) ? c : {};
  const out = {};
  for (const k of ["confirm", "revoke", "start", "cancel", "attach", "forget", "download"]) out[k] = o[k] === true;       // anything but true is a no: a status without `can` turns every control off
  return out;
}

/**
 * The answer of the status route as the page uses it, or null when it cannot be used (not an object, or a state that is not one of STATES: the page then fails closed).
 * -> { state, text, problem|null, caveats|null, notes {cannotCheck, fingerprint, sceneLimit, engineLimit, noEngine, facsReview|null|undefined}, files [{kind, sizeBytes, modified, usable, whyNot}],
 *      file|null {kind, sizeBytes, modified, mark|null}, engines [{id, name, version, licence, licenceClass, usable, whyNot, mark|null}], confirmation {version|null, text, licenceStatement|null,
 *      referenceHint|null, given, changed, givenDate|null, reference|null, engineId|null}, job|null, outcome|null, result|null, can {confirm, revoke, start, cancel, attach, forget, download} }
 */
export function readStatus(d) {
  if (!isObj(d) || !STATES.includes(d.state)) return null;
  const c = isObj(d.confirmation) ? d.confirmation : {};
  const n = isObj(d.notes) ? d.notes : {};
  const problem = isObj(d.problem) && typeof d.problem.text === "string" && d.problem.text.trim() ? { code: str(d.problem.code, 60), text: d.problem.text.slice(0, 400) } : null;
  const file = readFileEntry(d.file);
  return {
    state: d.state, text: str(d.text, 600) || null, problem, notice: readNotice(d.notice), caveats: readCaveats(d.caveats),
    notes: {
      cannotCheck: str(n.cannot_check, 600), fingerprint: str(n.fingerprint, 800), sceneLimit: str(n.scene_limit, 600), engineLimit: str(n.engine_limit, 600), noEngine: str(n.no_engine, 600),
      facsReview: typeof n.facs_review === "string" ? n.facs_review.slice(0, 600) : n.facs_review === null ? null : undefined,
    },
    files: (Array.isArray(d.files) ? d.files : []).slice(0, MAX_FILES).map(readFileEntry).filter((f) => f !== null),
    file: file && file.kind !== null ? file : null,
    engines: (Array.isArray(d.engines) ? d.engines : []).slice(0, MAX_ENGINES).map(readEngine).filter((e) => e !== null),
    confirmation: {
      version: nat(c.version), text: str(c.text, 4000), licenceStatement: str(c.licence_statement, 400) || null, referenceHint: str(c.reference_hint, 400) || null, given: c.given === true,
      changed: c.changed === true, givenDate: dateOf(c.given_utc), reference: str(c.reference, REFERENCE_MAX_CHARS) || null, engineId: ENGINE_ID.test(str(c.engine, 20)) ? c.engine : null,
    },
    job: readJob(d.job), outcome: readOutcome(d.outcome), result: readResult(d.result), can: readCan(d.can),
  };
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  const root = el("section", "fc-root");
  root.setAttribute("aria-label", "Face analysis, experimental");
  host.appendChild(root);
  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!faceAvailable(ctx.session)) {                             // the gate comes before the style sheet and before any request: a link is a request too
    root.appendChild(el("p", "fc-unavailable", TEXT.unavailable));
    return handle();
  }
  const rid = ctx.session && typeof ctx.session.rid === "string" && RID.test(ctx.session.rid) ? ctx.session.rid : null;
  if (rid === null) {
    root.appendChild(el("p", "fc-unavailable", TEXT.noRecording));
    return handle();
  }
  ensureStyleLink();

  const { api } = ctx;
  const pollEvery = Number.isFinite(options.pollMs) ? options.pollMs : POLL_MS;
  const timers = options.timers || { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) };
  const reloadPage = typeof options.reload === "function" ? options.reload : () => location.reload();
  const uid = `fc-${Math.random().toString(36).slice(2, 8)}`;
  let destroyed = false;
  const why = (err) => (err && err.message ? String(err.message) : "GazeWake did not answer.");

  const onKeyDown = (ev) => {
    if (ownsKey(ev)) ev.stopPropagation();
    else if (ev.key === "Escape" && forgetAsk && !busy && root.contains(ev.target)) { ev.stopPropagation(); closeForgetAsk(true); }
  };
  root.addEventListener("keydown", onKeyDown);

  // =========================================================== state
  let doc = null;                                                 // the last status that could be read (null: none yet, or the last answer could not be used)
  let loadState = "loading";                                      // loading | ready | failed | stale | unreadable
  let problem = "";                                               // the sentence of the status line when talking to GazeWake went wrong ("" = nothing)
  let shown = false;
  let timer = null;
  let ticking = false;
  let inFlight = 0;
  let failures = 0;
  let busy = false;                                               // a write or the download is on its way
  let cancelling = false;                                         // "Stop reading" was pressed and its answer has not come yet
  let checking = false;                                           // "Look at the folder again" is on its way
  let reloading = false;                                          // "Show them now" was pressed: the page is about to be loaded again
  let reloadTimer = null;                                         // gives the button back when the page did not go away (the person stayed)
  let setupOpen = false;                                          // "Set up face analysis for this recording" was pressed (or a confirmation existed once)
  let forgetAsk = false;                                          // the question "Delete the face results?" is open
  let choice = null;                                              // the id of the program that is chosen (a recording that a program has to read)
  let statusSerial = 0, appliedSerial = 0;                        // an answer older than one that was applied is thrown away
  let sig = "";                                                   // what the ticks refer to: the version and the text of the confirmation, the facts of the file, the program chosen
  let announced = 0;
  let stale = false;
  const messages = { confirm: "", run: "", attach: "", download: "", forget: "" };
  const refused = new Set();                                      // the keys of `messages` that hold a refusal (it explains why something is gone, so it outlives the numbers it was about)
  const counts = { status: 0, progress: 0, confirm: 0, revoke: 0, start: 0, cancel: 0, attach: 0, forget: 0, csv: 0, reload: 0 };

  // =========================================================== the skeleton
  const status = el("p", "fc-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const retry = el("button", "fc-btn", TEXT.tryAgain);
  retry.type = "button";
  retry.hidden = true;
  const banner = el("p", "fc-banner", TEXT.banner);
  banner.setAttribute("role", "note");
  const statusRow = el("div", "fc-statusrow");
  statusRow.append(status, retry);
  const statusBox = el("div", "fc-statusbox");
  statusBox.append(statusRow, banner);
  const announce = el("p", "fc-sr");                              // spoken, never shown: changes of the state
  announce.setAttribute("role", "status");
  announce.setAttribute("aria-live", "polite");

  const intro = el("div", "fc-section");
  intro.append(el("p", "fc-lead", TEXT.lead), el("p", "fc-caveat", TEXT.limit));

  const makeSection = (title, key) => {
    const s = el("section", "fc-section");
    const h = el("h3", "fc-title", title);
    h.id = `${uid}-${key}`;
    h.tabIndex = -1;                                              // (a place for the focus to go when the control that had it is gone)
    s.setAttribute("aria-labelledby", h.id);
    s.append(h);
    return { s, h };
  };
  const message = (cls) => { const p = el("p", `fc-hint fc-message ${cls}`); p.setAttribute("role", "status"); p.setAttribute("aria-live", "polite"); return p; };

  /** The eight points that travel with the numbers: a list that is always open (no disclosure widget, nothing to click). */
  const makeCaveatBlock = (key) => {
    const box = el("section", "fc-cav");
    const h = el("h4", "fc-subtitle", TEXT.cavTitle);
    h.id = `${uid}-${key}-cav`;
    box.setAttribute("aria-labelledby", h.id);
    const list = el("ol", "fc-cavlist");
    box.append(h, el("p", "fc-hint", TEXT.cavLead), list);
    let have = "";
    return {
      box,
      update(items) {
        const key2 = JSON.stringify(items);
        if (key2 === have) return;
        have = key2;
        list.textContent = "";
        for (const c of items || []) {
          const li = el("li", "fc-cavitem", c.text);
          li.dataset.caveat = c.id;
          list.append(li);
        }
      },
    };
  };

  // ---- the state and the file
  const { s: secFile, h: fileTitle } = makeSection(TEXT.fileTitle, "file");
  const stateLine = el("p", "fc-state");
  const problemLine = el("p", "fc-problem");
  problemLine.setAttribute("role", "note");
  const noticeLine = el("p", "fc-problem fc-notice");                            // the server's note that an earlier confirmation stopped counting (and what was deleted with it)
  noticeLine.setAttribute("role", "note");
  const capNote = el("p", "fc-problem", TEXT.noCaveats);
  capNote.setAttribute("role", "note");
  const emptyBox = el("div", "fc-empty");
  const emptyNoEngine = el("p", "fc-hint");
  emptyBox.append(el("p", "fc-hint", TEXT.emptyHelp), emptyNoEngine);
  const ownerLine = el("p", "fc-hint", TEXT.ownerHelp);
  const filesBox = el("div", "fc-files");
  const filesTitle = el("h4", "fc-subtitle", TEXT.filesTitle);
  const filesList = el("ol", "fc-fileslist");
  filesBox.append(filesTitle, filesList);
  const facts = el("dl", "fc-facts");
  const factDd = {};
  for (const [key, label] of [["file", TEXT.factFile], ["kind", TEXT.factKind], ["size", TEXT.factSize], ["date", TEXT.factDate]]) {
    const dd = el("dd", "");
    facts.append(el("dt", "", label), dd);
    factDd[key] = dd;
  }
  const programBox = el("div", "fc-programs");
  const programTitle = el("h4", "fc-subtitle", TEXT.programTitle);
  const programHelp = el("p", "fc-hint", TEXT.programHelp);
  const programNone = el("p", "fc-hint fc-warnline", TEXT.programNone);
  const programNoEngine = el("p", "fc-hint");
  const programList = el("div", "fc-programlist");
  programList.setAttribute("role", "radiogroup");
  programList.setAttribute("aria-labelledby", `${uid}-programtitle`);
  programTitle.id = `${uid}-programtitle`;
  const programNot = el("div", "fc-servernotes");
  programBox.append(programTitle, programHelp, programNone, programNoEngine, programList, programNot);
  const tableNote = el("p", "fc-hint", TEXT.tableNote);
  const bCheck = el("button", "fc-btn", TEXT.checkAgain);
  bCheck.type = "button";
  secFile.append(stateLine, problemLine, noticeLine, capNote, emptyBox, filesBox, facts, tableNote, programBox, ownerLine, bCheck);

  // ---- the confirmation
  const { s: secConfirm, h: confirmTitle } = makeSection(TEXT.confirmTitle, "confirm");
  const introBox = el("div", "fc-introbox");
  const bSetUp = el("button", "fc-btn fc-primary", TEXT.setUp);
  bSetUp.type = "button";
  bSetUp.setAttribute("aria-describedby", `${uid}-setuphint`);
  const setUpHint = el("p", "fc-hint", TEXT.setUpHint);
  setUpHint.id = `${uid}-setuphint`;
  introBox.append(el("p", "fc-p", TEXT.introIs), el("p", "fc-p", TEXT.introIsNot), bSetUp, setUpHint);
  const formBox = el("div", "fc-formbox");
  const changedNote = el("p", "fc-problem", TEXT.fileChanged);
  changedNote.setAttribute("role", "note");
  const quote = el("blockquote", "fc-quote");
  const confirmNotes = el("div", "fc-servernotes");
  const cannotLine = el("p", "fc-must");
  const fingerprintLine = el("p", "fc-hint");
  const sceneLine = el("p", "fc-hint");
  const engineLine = el("p", "fc-hint");
  confirmNotes.append(cannotLine, fingerprintLine, sceneLine, engineLine);
  const cavConfirm = makeCaveatBlock("confirm");
  const confirmForm = el("div", "fc-form");
  const reference = el("input", "fc-input fc-reference");
  reference.type = "text";
  reference.id = `${uid}-reference`;
  reference.maxLength = REFERENCE_MAX_CHARS + 20;                // (room for spaces around it: the check is on the trimmed text)
  reference.autocomplete = "off";
  reference.spellcheck = false;
  reference.required = true;
  reference.setAttribute("aria-describedby", `${uid}-refhelp`);
  const referenceLabel = el("label", "fc-label", TEXT.referenceLabel);
  referenceLabel.htmlFor = reference.id;
  const referenceHelp = el("p", "fc-hint", TEXT.referenceHelp);
  referenceHelp.id = `${uid}-refhelp`;
  const referenceRow = el("div", "fc-field");
  referenceRow.append(referenceLabel, reference, referenceHelp);
  const tickText = el("input", "fc-tick fc-tick-text");
  tickText.type = "checkbox";
  tickText.id = `${uid}-tick`;
  const tickTextLabel = el("label", "fc-choice");
  tickTextLabel.append(tickText, el("span", "fc-pickword", TEXT.tickLabel));
  const tickLicence = el("input", "fc-tick fc-tick-licence");
  tickLicence.type = "checkbox";
  tickLicence.id = `${uid}-ticklicence`;
  const tickLicenceWord = el("span", "fc-pickword");
  const tickLicenceLabel = el("label", "fc-choice");
  tickLicenceLabel.append(tickLicence, tickLicenceWord);
  const bConfirm = el("button", "fc-btn fc-primary", TEXT.confirmButton);
  bConfirm.type = "button";
  bConfirm.setAttribute("aria-describedby", `${uid}-chint`);
  const confirmHint = el("p", "fc-hint", TEXT.confirmHint);
  confirmHint.id = `${uid}-chint`;
  confirmForm.append(referenceRow, tickTextLabel, tickLicenceLabel, confirmHint, bConfirm);
  const confirmedBox = el("div", "fc-confirmed");
  const confirmedLine = el("p", "fc-p", TEXT.confirmedText);
  const confirmedOn = el("p", "fc-hint");
  const confirmedRef = el("p", "fc-hint");
  const bWithdraw = el("button", "fc-btn", TEXT.withdraw);
  bWithdraw.type = "button";
  bWithdraw.setAttribute("aria-describedby", `${uid}-wnote`);
  const withdrawNote = el("p", "fc-hint", TEXT.withdrawNote);
  withdrawNote.id = `${uid}-wnote`;
  confirmedBox.append(confirmedLine, confirmedOn, confirmedRef, bWithdraw, withdrawNote);
  const confirmMessage = message("fc-confirmmessage");
  formBox.append(el("p", "fc-p", TEXT.confirmLead), changedNote, quote, confirmNotes, cavConfirm.box, confirmForm, confirmedBox, confirmMessage);
  secConfirm.append(introBox, formBox);

  // ---- the reading
  const { s: secRun, h: runTitle } = makeSection(TEXT.runTitle, "run");
  const bStart = el("button", "fc-btn fc-primary", TEXT.startTable);
  bStart.type = "button";
  bStart.setAttribute("aria-describedby", `${uid}-shint`);
  const startHint = el("p", "fc-hint");
  startHint.id = `${uid}-shint`;
  const bCancel = el("button", "fc-btn", TEXT.cancel);
  bCancel.type = "button";
  const runActions = el("div", "fc-actions");
  runActions.append(bStart, bCancel);
  const progressBox = el("div", "fc-progressbox");
  const progress = el("progress", "fc-progress");
  progress.max = 100;
  progress.value = 0;
  progress.setAttribute("aria-label", TEXT.progressLabel);
  const progressLine = el("p", "fc-p fc-progressline");           // (not a live region: it changes every second)
  const rowsLine = el("p", "fc-hint fc-rows");
  progressBox.append(progress, progressLine, rowsLine);
  const runMessage = message("fc-runmessage");
  const runSays = el("p", "fc-hint fc-says");                     // the words of a program (the server prefixes and cuts them): text only
  secRun.append(el("p", "fc-hint", TEXT.runHelp), runActions, startHint, progressBox, runMessage, runSays);

  // ---- the result
  const { s: secResult, h: resultTitle } = makeSection(TEXT.resultTitle, "result");
  const resultFacts = el("dl", "fc-facts");
  const resultDd = {};
  for (const [key, label] of [["made", TEXT.madeBy], ["steps", TEXT.factSteps], ["step", TEXT.factStep], ["length", TEXT.factLength], ["rows", TEXT.factRows], ["usable", TEXT.factUsable]]) {
    const dd = el("dd", "");
    resultFacts.append(el("dt", "", label), dd);
    resultDd[key] = dd;
  }
  const resultNotes = el("div", "fc-servernotes");
  const cavResult = makeCaveatBlock("result");
  const tracksTitle = el("h4", "fc-subtitle", TEXT.tracksTitle);
  const tracksBox = el("div", "fc-tracks");
  const facsNote = el("p", "fc-hint");
  const linesBox = el("div", "fc-lines");
  const linesTitle = el("h4", "fc-subtitle", TEXT.linesTitle);
  const linesState = el("p", "fc-p");
  const linesNote = el("p", "fc-hint", TEXT.linesNote);
  const alignNote = el("p", "fc-hint", TEXT.alignNote);
  const bAttach = el("button", "fc-btn fc-primary", TEXT.attach);
  bAttach.type = "button";
  const bReload = el("button", "fc-btn fc-primary", TEXT.reload);
  bReload.type = "button";
  const bAlign = el("button", "fc-btn", TEXT.openAlign);
  bAlign.type = "button";
  const linesActions = el("div", "fc-actions");
  linesActions.append(bAttach, bReload, bAlign);
  const attachMessage = message("fc-attachmessage");
  linesBox.append(linesTitle, linesState, linesNote, alignNote, linesActions, attachMessage);
  secResult.append(el("p", "fc-hint", TEXT.resultLead), resultFacts, resultNotes, cavResult.box, tracksTitle, tracksBox, facsNote, linesBox);

  // ---- the stale lines (this page lists face lines that the server no longer holds)
  const staleBox = el("div", "fc-section fc-stale");
  const staleText = el("p", "fc-problem", TEXT.staleLines);
  staleText.setAttribute("role", "note");
  const bStaleReload = el("button", "fc-btn", TEXT.reloadOnly);
  bStaleReload.type = "button";
  staleBox.append(staleText, bStaleReload);

  // ---- the numbers file
  const { s: secDownload } = makeSection(TEXT.downloadTitle, "download");
  const bDownload = el("button", "fc-btn fc-primary", TEXT.download);
  bDownload.type = "button";
  const downloadMessage = message("fc-downloadmessage");
  secDownload.append(el("p", "fc-hint", TEXT.downloadLead), bDownload, downloadMessage);

  // ---- delete
  const { s: secDelete } = makeSection(TEXT.deleteTitle, "delete");
  const bForget = el("button", "fc-btn", TEXT.forget);
  bForget.type = "button";
  const askBox = el("div", "fc-ask");
  askBox.setAttribute("role", "group");
  const askTitle = el("h4", "fc-subtitle", TEXT.forgetTitle);
  askTitle.id = `${uid}-asktitle`;
  askTitle.tabIndex = -1;
  askBox.setAttribute("aria-labelledby", askTitle.id);
  const bForgetNo = el("button", "fc-btn", TEXT.forgetNo);
  bForgetNo.type = "button";
  const bForgetYes = el("button", "fc-btn fc-danger", TEXT.forgetYes);
  bForgetYes.type = "button";
  const askActions = el("div", "fc-actions");
  askActions.append(bForgetNo, bForgetYes);
  askBox.append(askTitle, el("p", "fc-p", TEXT.forgetText), askActions);
  const forgetMessage = message("fc-forgetmessage");
  secDelete.append(bForget, askBox, forgetMessage);

  root.append(statusBox, intro, secFile, secConfirm, secRun, secResult, staleBox, secDownload, secDelete, announce);

  // =========================================================== what is on the screen follows the status
  const hasFile = () => !!doc && !!doc.file && !NO_FILE_STATES.has(doc.state);
  const given = () => hasFile() && doc.confirmation.given && doc.state !== "needs_confirmation";
  const isVideo = () => hasFile() && doc.file.kind === "video";
  const usableEngines = () => (doc ? doc.engines.filter((e) => e.usable && (e.mark !== null || (given() && e.id === doc.confirmation.engineId))) : []);   // (while a job runs the server sends no marks: the confirmed program is still the one)
  /** The program that is chosen: for a recording that a program has to read, the one the person chose or (once confirmed) the one the confirmation names; else null. */
  const chosenEngine = () => {
    if (!isVideo()) return null;
    const id = given() ? doc.confirmation.engineId : choice;
    return doc.engines.find((e) => e.id === id) || null;
  };
  /** The mark of what is on the screen: the file for a table, the file together with the program for a recording. null when there is nothing to confirm yet. */
  const markFor = () => {
    if (!hasFile()) return null;
    if (doc.file.kind === "table") return doc.file.mark;
    const e = chosenEngine();
    return e && e.usable ? e.mark : null;
  };
  const needsLicence = () => { const e = chosenEngine(); return !!e && e.licenceClass !== "permissive"; };
  const textOk = () => !!doc && doc.confirmation.version !== null && doc.confirmation.text.trim() !== "" && doc.notes.cannotCheck.trim() !== "";
  const caveatsOk = () => !!doc && doc.caveats !== null;
  const licenceOk = () => !needsLicence() || (!!doc.confirmation.licenceStatement && tickLicence.checked);
  const running = () => !!doc && doc.state === "running";
  const isStopping = () => cancelling || (running() && !!doc.job && doc.job.stopping);
  const resultShown = () => !!doc && !!doc.result && given() && caveatsOk() && doc.state !== "running";
  const listedLines = () => (ctx.session && Array.isArray(ctx.session.tracks) ? ctx.session.tracks.filter((t) => isObj(t) && typeof t.id === "string" && t.id.startsWith("face_")) : []);
  const allListed = () => resultShown() && doc.result.series.length > 0 && doc.result.series.every((s) => listedLines().some((t) => t.id === s.id));
  const referenceOk = () => readReference(reference.value).ok;
  const canConfirm = () => !busy && hasFile() && !given() && doc.can.confirm && textOk() && caveatsOk() && markFor() !== null && tickText.checked && licenceOk() && referenceOk();
  const canRevoke = () => !busy && hasFile() && doc.can.revoke;
  const canStart = () => !busy && !cancelling && hasFile() && doc.can.start && given();
  const canCancel = () => !busy && !isStopping() && running() && doc.can.cancel;
  const canAttach = () => !busy && resultShown() && !doc.result.attached && doc.can.attach;
  const canDownload = () => !busy && resultShown() && doc.can.download;
  const canForgetOpen = () => !busy && !!doc && doc.can.forget;
  const signature = (d) => JSON.stringify([d.confirmation.version, d.confirmation.text, d.file ? [d.file.kind, d.file.sizeBytes, d.file.modified, d.file.mark] : null,
    d.engines.map((e) => [e.id, e.usable, e.mark]), choice]);

  function speak(text) {
    if (destroyed || announced > 100000 || !text) return;
    announced++;
    announce.textContent = announced % 2 ? text : `${text} `;       // (the same sentence twice in a row is still spoken)
  }
  function offerRetry(kind) { retry.hidden = !kind; }

  function renderStatus() {
    const kind = loadState === "loading" ? "loading" : problem ? "error" : "ready";
    status.dataset.state = kind;
    setText(status, kind === "loading" ? TEXT.loading : kind === "error" ? problem : TEXT.ready);
  }

  function renderNotes(box, list) {
    const have = [...box.children].map((n) => n.textContent);
    if (have.length === list.length && have.every((t, i) => t === list[i])) return;
    box.textContent = "";
    for (const t of list) box.append(el("p", "fc-hint", t));
  }

  /** The number of the file that would be read among the files in the folder ("Face file 2"): the first one that can be used and is this one; 1 when the server lists none. */
  const fileNumber = () => {
    const f = hasFile() ? doc.file : null;
    const i = f ? doc.files.findIndex((x) => x.usable && x.kind === f.kind && x.sizeBytes === f.sizeBytes && x.modified === f.modified) : -1;
    return i >= 0 ? i + 1 : 1;
  };
  let filesKey = "";
  function renderFile() {
    setHidden(secFile, !doc);
    if (!doc) return;
    const st = doc.state;
    setText(stateLine, doc.text || STATE_FALLBACK[st]);
    stateLine.dataset.state = st;
    setText(problemLine, doc.problem ? doc.problem.text : "");
    setHidden(problemLine, !doc.problem);
    setText(noticeLine, doc.notice ? doc.notice.text : "");
    setHidden(noticeLine, !doc.notice);
    setHidden(capNote, caveatsOk() || !hasFile());                              // (the eight points are missing: no numbers, no confirmation)
    const empty = NO_FILE_STATES.has(st);
    setHidden(emptyBox, !empty);
    setText(emptyNoEngine, doc.notes.noEngine);
    setHidden(emptyNoEngine, !(empty && doc.engines.filter((e) => e.usable).length === 0 && doc.notes.noEngine !== ""));
    setHidden(ownerLine, !(empty || (isVideo() && usableEngines().length === 0)));
    // what lies in the folder (never a name): shown when it holds something that the person should know about
    const listKey = JSON.stringify(doc.files);
    setHidden(filesBox, !(doc.files.length > 0 && (empty || doc.files.length > 1 || doc.files.some((f) => !f.usable))));
    if (listKey !== filesKey) {
      filesKey = listKey;
      filesList.textContent = "";
      doc.files.forEach((f, i) => {
        const li = el("li", "fc-fileitem");
        li.dataset.usable = f.usable ? "yes" : "no";
        li.append(el("span", "fc-fileline", TEXT.fileLine(i + 1, f.sizeBytes === null ? TEXT.noNumber : formatBytes(f.sizeBytes), f.modified || TEXT.noDate)));
        li.append(el("span", "fc-filewhy", f.usable ? TEXT.fileUsable : TEXT.fileNotUsable(f.whyNot || "")));
        filesList.append(li);
      });
    }
    const f = hasFile() ? doc.file : null;
    setHidden(facts, !f);
    if (f) {
      setText(factDd.file, TEXT.fileName(fileNumber()));
      setText(factDd.kind, f.kind === "table" ? TEXT.kindTable : TEXT.kindVideo);
      setText(factDd.size, f.sizeBytes === null ? TEXT.noNumber : formatBytes(f.sizeBytes));
      setText(factDd.date, f.modified || TEXT.noDate);
    }
    setHidden(tableNote, !(f && f.kind === "table"));
    renderPrograms();
    setDisabled(bCheck, busy || checking);
  }

  let programsKey = "";
  function renderPrograms() {
    const video = isVideo();
    setHidden(programBox, !video);
    if (!video) return;
    const usable = usableEngines();
    setHidden(programNone, usable.length > 0);
    setText(programNoEngine, doc.notes.noEngine);
    setHidden(programNoEngine, !(usable.length === 0 && doc.notes.noEngine !== "" && doc.text !== doc.notes.noEngine));          // (once: the state line says it already when it is the same sentence)
    const lockedId = given() ? doc.confirmation.engineId : null;
    const key = JSON.stringify([doc.engines, choice, lockedId]);
    if (key !== programsKey) {
      programsKey = key;
      const hadFocus = programList.contains(document.activeElement) ? document.activeElement.value : null;
      programList.textContent = "";
      const notes = [];
      for (const e of doc.engines) {
        if (lockedId !== null && e.mark === null && e.id !== lockedId) continue;   // (while a job runs the server sends no marks: only the program that was confirmed is listed then)
        if (!e.usable || (e.mark === null && e.id !== lockedId)) {
          notes.push(`${TEXT.programLine(e.name, e.version)}. ${TEXT.programNot(e.whyNot || "")}`);
          continue;
        }
        const radio = el("input", "fc-radio");
        radio.type = "radio";
        radio.name = `${uid}-engine`;
        radio.value = e.id;
        radio.checked = (lockedId !== null ? lockedId : choice) === e.id;
        radio.disabled = lockedId !== null;
        radio.addEventListener("change", () => { if (radio.checked) onChoice(e.id); });
        const label = el("label", "fc-choice fc-engine");
        const text = el("span", "fc-pickword");
        text.append(el("strong", "", TEXT.programLine(e.name, e.version)), el("br"), document.createTextNode(TEXT.programLicence(e.licence, e.licenceClass)));
        label.append(radio, text);
        programList.append(label);
        if (hadFocus === e.id) radio.focus({ preventScroll: true });
      }
      renderNotes(programNot, notes);
    }
    for (const radio of programList.querySelectorAll("input")) setDisabled(radio, busy || lockedId !== null);
  }

  function renderConfirm() {
    const visible = hasFile();
    setHidden(secConfirm, !visible);
    if (!visible) return;
    const g = given();
    const open = setupOpen || g || doc.confirmation.changed;
    setHidden(introBox, open);
    setHidden(formBox, !open);
    const mayConfirm = !!doc.can && doc.can.confirm === true;
    setDisabled(bSetUp, busy || !mayConfirm);
    setText(setUpHint, !mayConfirm && isVideo() && usableEngines().length === 0 ? TEXT.setUpNoProgram : TEXT.setUpHint);          // (no program: nothing can be confirmed yet, and the page says so instead of offering a form that cannot be used)
    if (!open) return;
    setText(quote, textOk() ? doc.confirmation.text : TEXT.noText);               // the server's text, word for word
    quote.dataset.empty = textOk() ? "no" : "yes";
    setHidden(changedNote, !(doc.confirmation.changed && !g && !doc.notice));          // (the server's own note says more: it is shown instead)
    setText(cannotLine, doc.notes.cannotCheck);
    setHidden(cannotLine, doc.notes.cannotCheck === "");
    setText(fingerprintLine, doc.notes.fingerprint);
    setHidden(fingerprintLine, doc.notes.fingerprint === "");
    setText(sceneLine, doc.notes.sceneLimit);
    setHidden(sceneLine, doc.notes.sceneLimit === "");
    setText(engineLine, doc.notes.engineLimit);
    setHidden(engineLine, !(doc.notes.engineLimit !== "" && isVideo()));
    cavConfirm.update(doc.caveats || []);
    setHidden(cavConfirm.box, !caveatsOk() || g);
    setHidden(confirmForm, g);
    setHidden(confirmedBox, !g);
    const hint = !textOk() ? TEXT.noText : !caveatsOk() ? TEXT.noCaveats : markFor() === null && !isVideo() ? TEXT.noFacts : isVideo() ? TEXT.confirmHintProgram : TEXT.confirmHint;
    setText(confirmHint, hint);
    const refHelp = doc.confirmation.referenceHint || TEXT.referenceHelp;
    setText(referenceHelp, refHelp);
    const licenceText = needsLicence() && doc.confirmation.licenceStatement ? doc.confirmation.licenceStatement : "";
    setHidden(tickLicenceLabel, licenceText === "");
    setText(tickLicenceWord, licenceText);
    if (licenceText === "" && tickLicence.checked) tickLicence.checked = false;
    setDisabled(reference, busy);
    setDisabled(tickText, busy || !textOk() || !caveatsOk() || markFor() === null);
    setDisabled(tickLicence, busy || licenceText === "");
    setDisabled(bConfirm, !canConfirm());
    setDisabled(bWithdraw, !canRevoke());
    if (g) {
      setText(confirmedOn, doc.confirmation.givenDate ? TEXT.confirmedOn(doc.confirmation.givenDate) : "");
      setHidden(confirmedOn, !doc.confirmation.givenDate);
      setText(confirmedRef, doc.confirmation.reference ? TEXT.confirmedRef(doc.confirmation.reference) : "");
      setHidden(confirmedRef, !doc.confirmation.reference);
    }
    setText(confirmMessage, messages.confirm || (g ? "" : messages.run || messages.attach || messages.download));      // (a refusal that ended the confirmation is told here: the part it was about is gone with it)
  }

  function renderRun() {
    const visible = hasFile() && given();
    setHidden(secRun, !visible);
    if (!visible) return;
    const isRunning = running();
    const again = ["done", "failed", "cancelled"].includes(doc.state);
    setText(bStart, again ? TEXT.startAgain : isVideo() ? TEXT.startProgram : TEXT.startTable);
    setDisabled(bStart, !canStart());
    setHidden(bStart, isRunning);
    const note = doc.state === "done" ? TEXT.startAgainNote : "";
    setText(startHint, note);
    setHidden(startHint, note === "");
    setHidden(bCancel, !isRunning);
    setText(bCancel, isStopping() ? TEXT.stopping : TEXT.cancel);
    setAttr(bCancel, "aria-disabled", canCancel() ? "false" : "true");           // (not `disabled`: the button that was pressed keeps the focus while it says "Stopping ...")
    setHidden(progressBox, !isRunning);
    if (isRunning) renderProgress();
    setText(runMessage, messages.run);
    const says = (doc.job && doc.job.says) || (doc.outcome && doc.outcome.says) || "";
    setText(runSays, says);
    setHidden(runSays, says === "");
  }

  /** The bar, the percentage and the lines read (the part that changes every second: nothing else is touched). */
  function renderProgress() {
    if (!running()) return;
    const fraction = doc.job ? doc.job.fraction : 0;
    const pct = Math.min(99, Math.floor(fraction * 100));                      // (never "100 %" while the job still runs)
    if (progress.value !== pct) progress.value = pct;
    setText(progressLine, isStopping() ? TEXT.stopping : TEXT.progressLine(pct));
    const rows = doc.job && doc.job.rows !== null ? doc.job.rows : null;
    setText(rowsLine, rows === null ? TEXT.working : TEXT.rowsLine(rows));
  }

  let tracksKey = "";
  function renderResult() {
    const visible = resultShown();
    setHidden(secResult, !visible);
    setHidden(secDownload, !visible);
    if (!visible) { tracksKey = ""; renderStale(); return; }
    const r = doc.result;
    setText(resultDd.made, r.source === "program" && r.stamp ? r.stamp : r.source === "table" ? TEXT.tableMade : r.stamp || TEXT.noNumber);
    setText(resultDd.steps, r.series.length && r.series[0].steps !== null ? TEXT.stepsLine(r.series[0].steps) : TEXT.noNumber);
    setText(resultDd.step, r.binS === null ? TEXT.noNumber : TEXT.secondsLine(r.binS));
    setText(resultDd.length, r.durationS === null ? TEXT.noNumber : formatClock(r.durationS));
    setText(resultDd.rows, r.rows === null ? TEXT.noNumber : TEXT.stepsLine(r.rows));
    setText(resultDd.usable, r.rowsUsable === null ? TEXT.noNumber : TEXT.stepsLine(r.rowsUsable));
    renderNotes(resultNotes, r.notes);
    cavResult.update(doc.caveats || []);
    const key = JSON.stringify(r.series);
    if (key !== tracksKey) {
      tracksKey = key;
      tracksBox.textContent = "";
      for (const t of r.series) {
        const card = el("article", "fc-track");
        card.dataset.track = t.id;
        const rows = [];
        if (t.unit) rows.push([TEXT.trackUnit, t.unit]);
        if (t.lo !== null && t.hi !== null) rows.push([TEXT.trackScale, TEXT.scaleLine(formatValue(t.lo), formatValue(t.hi))]);
        rows.push([TEXT.trackWith, t.withNumber === null ? TEXT.noNumber : TEXT.stepsLine(t.withNumber)], [TEXT.trackWithout, t.without === null ? TEXT.noNumber : TEXT.stepsLine(t.without)],
          [TEXT.trackLow, formatValue(t.min)], [TEXT.trackMean, formatValue(t.mean)], [TEXT.trackHigh, formatValue(t.max)]);
        const dl = el("dl", "fc-facts");
        for (const [label, value] of rows) dl.append(el("dt", "", label), el("dd", "", value));
        card.append(el("h5", "fc-trackname", t.label));
        if (t.description) card.append(el("p", "fc-hint", t.description));
        card.append(dl);
        tracksBox.append(card);
      }
    }
    const facs = doc.notes.facsReview === undefined ? TEXT.facsFallback : doc.notes.facsReview || "";
    setText(facsNote, facs);
    setHidden(facsNote, facs === "");
    // where the lines go
    const listed = allListed();
    const attached = doc.result.attached;
    setText(linesState, listed ? TEXT.linesListed : attached ? TEXT.linesReload : TEXT.linesSaved);
    setHidden(linesNote, false);
    setHidden(bAttach, attached);
    setDisabled(bAttach, !canAttach());
    setHidden(bReload, !(attached && !listed));
    setDisabled(bReload, busy || reloading);
    setHidden(bAlign, !(attached && !!ctx.analysis && typeof ctx.analysis.open === "function"));
    setText(attachMessage, messages.attach);
    setDisabled(bDownload, !canDownload());
    setText(downloadMessage, messages.download);
    renderStale();
  }

  function renderStale() {
    const lines = listedLines().length > 0 && !!doc && !(doc.result && doc.result.attached && given());
    setHidden(staleBox, !lines);
    setDisabled(bStaleReload, reloading);
  }

  function renderDelete() {
    if (forgetAsk && !busy && !(doc && doc.can.forget)) forgetAsk = false;           // (the server no longer has anything to delete)
    const may = !!doc && doc.can.forget;
    setHidden(secDelete, !(may || forgetAsk) && messages.forget === "");
    setHidden(bForget, forgetAsk || !may);
    setDisabled(bForget, !canForgetOpen());
    setHidden(askBox, !forgetAsk);
    setDisabled(bForgetYes, busy);
    setDisabled(bForgetNo, busy);
    setText(forgetMessage, messages.forget);
  }

  function renderAll() {
    if (destroyed) return;
    renderStatus();
    renderFile();
    renderConfirm();
    renderRun();
    renderResult();
    renderDelete();
  }

  // =========================================================== focus: a control that goes away hands the focus on
  // The focus goes to a HEADING (a place for the focus, not a stop) and never to a control that undoes or repeats what has just been done (Withdraw after Confirm, Stop after Start, Start after
  // Delete or after a job that ended, Yes after the question): a second press of Enter or Space, or a second click that lands on the swapped-in button, would otherwise undo the action or run it again.
  const usable = (n) => !!n && n.isConnected && !n.disabled && !n.closest("[hidden]");
  function focusFirst(list) {
    for (const n of list) if (usable(n)) { n.focus({ preventScroll: true }); return true; }
    return false;
  }
  const inside = () => root.contains(document.activeElement) && document.activeElement !== root;
  /** The control that had the focus is gone: hidden or switched off (a browser that has a window with the focus has already moved the focus to the page by then), or taken out of the page. */
  function focusLost() {
    const a = document.activeElement;
    return !a || a === document.body || a === document.documentElement || (root.contains(a) && !usable(a));
  }
  function keepFocus(had, successors) {
    if (had && focusLost()) focusFirst(successors);
  }
  const headings = () => [runTitle, resultTitle, confirmTitle, fileTitle];

  // =========================================================== taking an answer
  const clearForm = () => { tickText.checked = false; tickLicence.checked = false; reference.value = ""; };

  /**
   * What a new status changes beyond the text on the screen. The ticks and the reference belong to ONE text, ONE file and ONE program: when any of them changes the ticks are taken away and the
   * person is told; the form is emptied when the file is confirmed, when a confirmation ended (withdrawn, voided) and when there is no file. A message goes when what it spoke about is over.
   */
  function arrive(before, next) {
    const hasF = !!next.file && !NO_FILE_STATES.has(next.state);
    const usableIds = next.engines.filter((e) => e.usable && e.mark !== null).map((e) => e.id);
    if (!(hasF && next.file.kind === "video")) choice = null;
    else if (next.confirmation.given && next.confirmation.engineId !== null) choice = next.confirmation.engineId;
    else if (choice === null || !usableIds.includes(choice)) choice = usableIds.length === 1 ? usableIds[0] : null;
    const nextSig = signature(next);
    if ((tickText.checked || tickLicence.checked) && nextSig !== sig) { tickText.checked = false; tickLicence.checked = false; speak(TEXT.changedAgain); }
    sig = nextSig;
    const nextGiven = hasF && next.confirmation.given && next.state !== "needs_confirmation";
    const beforeGiven = !!before && !!before.file && !NO_FILE_STATES.has(before.state) && before.confirmation.given && before.state !== "needs_confirmation";
    if (nextGiven || !hasF || (beforeGiven && !nextGiven)) clearForm();
    if (!hasF) setupOpen = false;
    else if ((next.confirmation.changed || next.notice || beforeGiven) && !next.confirmation.given) setupOpen = true;       // (a confirmation that is gone: the form is open for the next one)
    const noticeNew = !!next.notice && (!before || !before.notice || before.notice.text !== next.notice.text);
    if (noticeNew) speak(next.notice.text);                                       // (the note says more than the state's sentence: it is the one that is spoken)
    if (before && before.state !== next.state) {
      if (!noticeNew) speak(next.text || STATE_FALLBACK[next.state]);
      if ((before.state === "running") !== (next.state === "running")) messages.run = "";           // a job began or ended: what was said about the one before is over
    }
    if (nextGiven && !beforeGiven) { for (const k of ["confirm", "run", "attach", "download"]) messages[k] = ""; refused.clear(); }      // a confirmation began: what was said about the one before is over
    if (!next.result) for (const k of ["download", "attach"]) if (!refused.has(k)) messages[k] = "";
    if (next.result && before && before.result && before.result.attached !== next.result.attached) messages.attach = "";
    if (!next.can.forget && !next.result && !nextGiven) forgetAsk = false;
  }

  /**
   * Takes a status that came with `serial`. -> true when it was used. A status older than one already used is thrown away. `keep`: when the control that had the focus is gone after it (the job
   * ended and "Stop" with it), the focus goes on to the next place that can be used; a write (act) does that itself, with the successors of its own button.
   */
  function take(raw, serial, keep = true) {
    if (destroyed || serial < appliedSerial) return false;
    appliedSerial = serial;
    const had = inside();
    const next = readStatus(raw);
    if (!next) {                                                                  // an answer that cannot be used: every control goes off (the page fails closed)
      doc = null;
      loadState = "unreadable";
      problem = TEXT.unreadable;
      failures = 0;
      forgetAsk = false;
      offerRetry("status");
      renderAll();
      return false;
    }
    const before = doc;
    doc = next;
    if (before && before.result && before.result.attached && !(next.result && next.result.attached)) reloadLines();       // (the lines were taken out of the session: the numbers already loaded in this page go too)
    loadState = "ready";
    problem = "";
    failures = 0;
    stale = false;
    offerRetry(null);
    arrive(before, next);
    renderAll();
    if (keep) keepFocus(had, [...headings(), reference, bCheck, retry]);
    ensurePolling();
    return true;
  }

  /**
   * Tells the page's data to fetch the tracks again (main.js: 'data:reload'). A face line that GazeWake no longer holds then comes back empty: the numbers of a confirmation that was withdrawn, deleted
   * or voided are not drawn or read out in this page any more. No request of this tab's own: the page does it.
   */
  function reloadLines() {
    if (ctx && ctx.bus && typeof ctx.bus.dispatchEvent === "function") ctx.bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true, route: false } }));
  }

  /** The server does not know this page any more (404 or 403): every control goes off, and the person is told what to do. */
  function goStale() {
    stale = true;
    loadState = "stale";
    problem = STALE_TEXT;
    doc = null;
    forgetAsk = false;
    stopPolling();
    offerRetry(null);
  }

  /** An answer that did not come (or came with an error): the page says so, in words, and keeps what it knew. */
  function failed(err) {
    if (isStale(err)) { goStale(); return; }
    failures++;
    if (doc === null) { loadState = "failed"; problem = TEXT.loadFailed(why(err)); offerRetry("status"); }
    else problem = failures >= POLL_GONE_AFTER ? TEXT.pollGone : TEXT.pollFailed;
  }

  async function loadStatus({ explicit = false } = {}) {
    if (destroyed) return;
    const serial = ++statusSerial;
    const had = inside();
    inFlight++;
    counts.status++;
    if (explicit) { checking = true; renderAll(); }
    try {
      const raw = await api.getJson(PATHS.status(rid));
      if (destroyed) return;
      take(raw, serial);
    } catch (err) {
      if (destroyed) return;
      failed(err);
      renderAll();
    } finally {
      inFlight--;
      if (explicit) { checking = false; if (!destroyed) { renderAll(); keepFocus(had, [...headings(), bCheck, retry]); } }
    }
  }
  retry.addEventListener("click", () => { offerRetry(null); loadStatus({ explicit: true }); });
  bCheck.addEventListener("click", () => { if (!checking) loadStatus({ explicit: true }); });

  /** One look at the progress (the route reads no file). The bar moves while the job runs; when it says that the job is over, or the page was behind, the status says how it ended. */
  async function pollProgress() {
    if (destroyed) return;
    const serial = ++statusSerial;
    inFlight++;
    counts.progress++;
    let over = false;
    try {
      const raw = await api.getJson(PATHS.progress(rid));
      if (destroyed) return;
      const p = readJob(raw);
      if (serial >= appliedSerial) {                                              // (a newer status that was taken while this one was on its way wins)
        if (p === null || !running() || p.state !== "running") over = true;
        else {
          failures = 0;
          if (problem === TEXT.pollFailed || problem === TEXT.pollGone) problem = "";
          doc.job = p;
          renderStatus();
          renderProgress();
          renderRun();
        }
      }
    } catch (err) {
      if (destroyed) return;
      failed(err);
      renderAll();
    } finally {
      inFlight--;
    }
    if (over && !destroyed) await loadStatus();
  }

  // =========================================================== the scheduler: once a second, only while a job runs, only while this tab is the one on the screen
  const canPoll = () => !destroyed && shown && !stale && running() && document.visibilityState !== "hidden";

  function schedule(ms) {
    if (timer !== null || !canPoll()) return;
    timer = timers.set(tick, ms);
  }
  function ensurePolling() {
    if (!canPoll()) { stopPolling(); return; }                                    // (a job that ended some other way: the timer that waits is taken away, not left to fire)
    if (timer === null && !ticking) schedule(pollEvery);
  }
  function stopPolling() {
    if (timer !== null) { timers.clear(timer); timer = null; }
  }
  async function tick() {
    timer = null;
    if (ticking || !canPoll()) return;
    ticking = true;
    try {
      if (!busy) await pollProgress();                                            // (while a write is on its way, its own answer brings the newest status)
    } finally {
      ticking = false;
    }
    schedule(failures ? Math.min(POLL_BACKOFF_MAX_MS, pollEvery * 2 ** Math.min(failures, 6)) : pollEvery);
  }
  const onVisibility = () => { if (document.visibilityState === "hidden") stopPolling(); else if (shown && !destroyed) ensurePolling(); };
  document.addEventListener("visibilitychange", onVisibility);

  // =========================================================== the things a person does
  /**
   * One write at a time. `send()` -> the answer (the status after the write); `fail` is the sentence in front of the server's own; `successors()` are the places that take the focus when the
   * control that was pressed goes away. The answer of a write is the newest word of the server: it is numbered when it ARRIVES, so an older answer to a poll can no longer replace it.
   */
  async function act(kind, key, send, fail, successors) {
    if (busy || destroyed) return;
    const had = inside();
    busy = true;
    messages[key] = "";
    refused.delete(key);
    if (kind !== "forget") messages.forget = "";                                  // (what was said about a deletion is over as soon as something else is done)
    counts[kind]++;
    renderAll();
    try {
      const raw = await send();
      if (destroyed) return;
      take(raw, ++statusSerial, false);
    } catch (err) {
      if (destroyed) return;
      if (isStale(err)) goStale();
      messages[key] = isStale(err) ? STALE_TEXT : `${fail} ${why(err)}`;
      refused.add(key);
      speak(messages[key]);
    } finally {
      busy = false;
      if (kind === "cancel") cancelling = false;                                  // (from now on the server's own word is `job.stopping`)
      if (kind === "forget") { forgetAsk = false; setupOpen = false; }               // (nothing is confirmed any more: the start of the page again)
      if (kind === "revoke") setupOpen = true;                                        // (the person who withdraws is asked to confirm again, with the form open)
      if (!destroyed) {
        const refused = messages[key] !== "";
        renderAll();
        keepFocus(had, successors());
        ensurePolling();
        if (refused && !stale) loadStatus();                                      // a refusal: look again, the page may be out of date (a file that was replaced, a confirmation that was withdrawn)
      }
    }
  }

  function onChoice(id) {
    if (busy || given() || choice === id) return;
    choice = id;
    if (tickText.checked || tickLicence.checked) { tickText.checked = false; tickLicence.checked = false; speak(TEXT.changedAgain); }
    sig = doc ? signature(doc) : sig;
    renderAll();
  }

  function doSetUp() {
    if (busy || !hasFile() || given() || setupOpen) return;
    setupOpen = true;
    messages.forget = "";
    renderAll();
    focusFirst([confirmTitle]);
  }
  function doConfirm() {
    if (!canConfirm()) return Promise.resolve();
    const d = doc;                                                                // the status that is ON THE SCREEN: the version of its text and the mark of its file (and program) go back
    const body = { version: d.confirmation.version, mark: markFor(), engine: isVideo() ? choice : null, reference: readReference(reference.value).text, licence_checked: needsLicence() && tickLicence.checked };
    return act("confirm", "confirm", () => api.postJson(PATHS.confirm(rid), body), TEXT.failConfirm, () => [runTitle, confirmTitle]);
  }
  function doRevoke() {
    if (!canRevoke() || !given()) return Promise.resolve();
    return act("revoke", "confirm", () => api.postJson(PATHS.revoke(rid), {}), TEXT.failRevoke, () => [confirmTitle, fileTitle]).then(() => {
      if (!destroyed && messages.confirm === "") { messages.confirm = TEXT.withdrawn; renderAll(); speak(TEXT.withdrawn); }
    });
  }
  function doStart() {
    if (!canStart()) return Promise.resolve();
    return act("start", "run", () => api.postJson(PATHS.start(rid), {}), TEXT.failStart, () => [runTitle, confirmTitle]);
  }
  function doCancel() {
    if (!canCancel()) return Promise.resolve();
    cancelling = true;                                                            // "Stopping ..." until the server says so itself (job.stopping): the page invents no state
    return act("cancel", "run", () => api.postJson(PATHS.cancel(rid), {}), TEXT.failCancel, () => [runTitle, confirmTitle]);
  }
  function doAttach() {
    if (!canAttach()) return Promise.resolve();
    return act("attach", "attach", () => api.postJson(PATHS.attach(rid), {}), TEXT.failAttach, () => [resultTitle, runTitle]).then(() => {
      if (!destroyed && messages.attach === "" && doc && doc.result && doc.result.attached) { messages.attach = TEXT.attachedNote; setText(attachMessage, messages.attach); speak(TEXT.attachedNote); }
    });
  }
  function openForgetAsk() {
    if (!canForgetOpen() || forgetAsk) return;
    forgetAsk = true;
    renderAll();
    focusFirst([askTitle]);                                                       // the question, not "Yes, delete them": one more press of Enter must not delete
  }
  function closeForgetAsk(toOpener) {
    if (!forgetAsk || busy) return;
    forgetAsk = false;
    renderAll();
    if (toOpener) focusFirst([bForget, ...headings()]);
  }
  function doForget() {
    if (!forgetAsk || !canForgetOpen()) return Promise.resolve();
    return act("forget", "forget", () => api.postJson(PATHS.forget(rid), { confirm: true }), TEXT.failForget, () => [fileTitle, confirmTitle]).then(() => {
      if (!destroyed && messages.forget === "") { messages.forget = TEXT.forgotten; renderAll(); speak(TEXT.forgotten); }
    });
  }
  function doReload() {
    if (reloading || busy || destroyed) return;
    reloading = true;
    counts.reload++;
    messages.attach = TEXT.reloading;
    renderAll();
    speak(TEXT.reloading);
    reloadPage();
    if (reloadTimer === null) {
      reloadTimer = timers.set(() => {
        reloadTimer = null;
        if (destroyed) return;
        reloading = false;                                                          // the page is still here (the person stayed): the buttons come back
        if (messages.attach === TEXT.reloading) messages.attach = "";
        renderAll();
      }, RELOAD_GIVE_UP_MS);
    }
  }
  function doOpenAlignment() {
    if (ctx.analysis && typeof ctx.analysis.open === "function") ctx.analysis.open("alignment");
  }

  async function doDownload() {
    if (!canDownload()) return;
    const had = inside();
    busy = true;
    messages.download = TEXT.preparing;
    counts.csv++;
    renderAll();
    let url = "";
    refused.delete("download");
    try {
      const buffer = await api.getBin(PATHS.csv(rid));
      if (destroyed) return;
      if (!buffer || !buffer.byteLength) throw new Error(TEXT.emptyFile);
      url = URL.createObjectURL(new Blob([buffer], { type: "text/csv" }));
      const a = el("a");
      a.href = url;
      a.download = CSV_NAME;
      a.hidden = true;
      document.body.append(a);
      a.click();
      a.remove();
      messages.download = TEXT.handed;
      speak(TEXT.handed);
    } catch (err) {
      if (destroyed) return;
      if (isStale(err)) goStale();
      messages.download = isStale(err) ? STALE_TEXT : `${TEXT.failDownload} ${why(err)}`;
      refused.add("download");
      speak(messages.download);
    } finally {
      busy = false;
      if (url) setTimeout(() => URL.revokeObjectURL(url), 1000);
      if (!destroyed) { renderAll(); keepFocus(had, [bDownload, ...headings()]); }
    }
  }

  bSetUp.addEventListener("click", () => { doSetUp(); });
  bConfirm.addEventListener("click", () => { doConfirm(); });
  bWithdraw.addEventListener("click", () => { doRevoke(); });
  bStart.addEventListener("click", () => { doStart(); });
  bCancel.addEventListener("click", () => { doCancel(); });
  bAttach.addEventListener("click", () => { doAttach(); });
  bReload.addEventListener("click", () => { doReload(); });
  bStaleReload.addEventListener("click", () => { doReload(); });
  bAlign.addEventListener("click", () => { doOpenAlignment(); });
  bDownload.addEventListener("click", () => { doDownload(); });
  bForget.addEventListener("click", () => { openForgetAsk(); });
  bForgetNo.addEventListener("click", () => { closeForgetAsk(true); });
  bForgetYes.addEventListener("click", () => { doForget(); });
  tickText.addEventListener("change", () => { renderConfirm(); });
  tickLicence.addEventListener("change", () => { renderConfirm(); });
  reference.addEventListener("input", () => { renderConfirm(); });

  // =========================================================== start
  renderAll();
  loadStatus();

  return {
    resize() {},
    onShow() {
      if (destroyed) return;
      shown = true;
      if (loadState !== "loading" && !inFlight && !busy) loadStatus();            // one look when the tab comes to the front (the folder may have changed); not a poll
      ensurePolling();
    },
    onHide() { shown = false; stopPolling(); },
    destroy() {
      destroyed = true;
      stopPolling();
      if (reloadTimer !== null) { timers.clear(reloadTimer); reloadTimer = null; }
      document.removeEventListener("visibilitychange", onVisibility);
      root.removeEventListener("keydown", onKeyDown);
      root.remove();
    },
    state: () => ({
      available: true, shown, timerPending: timer !== null, inFlight, failures, busy, cancelling, reloading, loadState, state: doc ? doc.state : null, confirmed: given(), canConfirm: canConfirm(),
      canStart: canStart(), canCancel: canCancel(), canAttach: canAttach(), canDownload: canDownload(), canForget: canForgetOpen(), requests: { ...counts }, pollEvery, ticked: tickText.checked,
      setupOpen, forgetAsk, choice, announced, resultShown: resultShown(), stale, problem,
    }),
    // for the self-test: the pieces that a case drives directly
    internals: { loadStatus, pollProgress, tick, ensurePolling, stopPolling, doSetUp, doConfirm, doRevoke, doStart, doCancel, doAttach, doForget, doReload, doDownload, openForgetAsk, closeForgetAsk, renderAll, get doc() { return doc; } },
  };
}
