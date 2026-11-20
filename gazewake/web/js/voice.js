// The "Voice" tab of the analysis drawer (docs/FEATURES_SPEC.md, Voice add-on; an OPTIONAL feature that is off unless the owner switches it on, and EXPERIMENTAL: not validated on real
// recordings): works out three NUMBERS from ONE audio file that the owner put into a folder called voice next to the recording's zip file: an estimate of the sound level, of how far the
// sound is above the background, and of the pitch, one value of each for every 0.2 seconds. It gives no text, no words and no judgement about a person, it never reads the sound track
// of the scene video (the Clap tab does that, a different feature), and it decodes no sound at all until the person at this PC has confirmed the text that GazeWake shows.
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state(), internals }
//   options (the self-test only): pollMs (default 1000: once a second, and only while an analysis runs), timers {set(fn, ms) -> id, clear(id)} (default setTimeout and clearTimeout)
//
// WHAT THE TAB SHOWS (top to bottom)
//   Banner       one sentence that never goes away: experimental, not validated on real recordings, every number an estimate.
//   State        the server's own sentence for the state of the file (no file, several files, several recordings in one folder, unreadable, needs confirmation, ready, running, done,
//                failed, cancelled). With no usable file the tab says so plainly and offers "Look at the folder again": nothing else.
//   The file     its properties only (length, sample rate, channels, size). Never a name or a path.
//   Confirmation the server's text, WORD FOR WORD; a field for the place where the agreement is written down (a form or file number, never a name: it is not sent and not kept), a tick
//                box and "Confirm". Once confirmed: "Withdraw the confirmation". It is the operator's statement; GazeWake cannot check it, and the tab never says that it can.
//   Analysis     "Analyse" (on only when the SERVER says it may be started: the tick box alone never turns it on), then a progress bar with the time left and "Stop the analysis".
//   Result       NUMBERS ONLY: for each of the three estimates how many steps have a number, how many have none, the lowest, the average and the highest value, as the server worked them
//                out. No chart, no waveform, no sound: the tab never plays the file and never draws it.
//   Numbers file the offset in seconds between the start of the video and the start of the audio file (REQUIRED: the download stays off until a usable number is typed), then
//                "Download the numbers (CSV)", what to do with the file (signals folder, Alignment tab) and "Forget the results".
// WHAT THE TAB NEVER DOES. No claim that the numbers are right, no word about a person's state, speech or identity. No request of its own (api.js only), no storage of the browser, no
// markup made from text (textContent and values only). It asks about the progress once a second only while it is the tab on the screen AND an analysis runs: onHide, destroy and a hidden
// page stop it. Nothing is sent to the server but what the person did: the version of the confirmation text and the mark of the file that were ON THE SCREEN when "Confirm" was pressed.
//
// THE SERVER. gazewake/api_voice.py is the truth (its head lists every route); every address and every reader of an answer is in the first part of this file (PATHS, read*), the ONE place to
// change when the server differs. R = api/rec/<rid>/voice. A refusal is 400, 409, 412 or 413 with {error, code}; the sentence is shown as it is. 404 and 403 mean "this page is out of date" (api.js).
//   GET  R              the status { version: 1, state: one of STATES, text: sentence, experimental: sentence, problem: null | {code, text},
//                         file: null | {seconds, frames, rate_hz, channels, bits, format, size_bytes, notes: [sentence], mark: 12 hex},        (properties only, never a name or a path)
//                         confirmation: {version: n, text: sentence, given: bool, changed: bool},   (changed: a confirmation exists for ANOTHER version of the file)
//                         job: null | {state, fraction: 0..1, eta_s: n|null, stopping: bool, code, text}, outcome: null | {state, code, text},
//                         result: null | {rows, hop_s, duration_s, engine, series: [{id, label, unit, n, n_numbers, min, max, mean}]},          (the figures are worked out by the server)
//                         alignment: {hint, max_offset_s, file_name, unaligned_file_name}, tracks: [{id, label, unit, header, description}], engine: {name, label, note}, hop_s, limits: {max_audio_s, ...},
//                         can: {confirm, revoke, analyse, cancel, forget, download} }          states: gazewake/voice.py STATES. An answer with another state is NOT used: every control stays off.
//   GET  R/progress     { version, state: "none"|"running"|"done"|"failed"|"cancelled", fraction, eta_s: n|null, stopping, code, text }: reads no file; asked once a second while the state is "running"
//   POST R/confirm      body { version: <of the text on the screen>, mark: <file.mark of the status on the screen> } -> the status;  409 file_changed / confirmation_version
//   POST R/revoke  R/analyse  R/cancel  R/forget     body {} -> the status (analyse: 202, state "running");  412 not_confirmed
//   GET  R/sound_estimates.csv?offset_s=<seconds>    the file of numbers for the signals importer (the explicit offset, -86400 .. 86400); 400 offset_invalid, 409 no_result
// Every write has a JSON body (api.postJson sends {} for none), so the server reads it, and checks the origin, first. Each control is on only when BOTH the page's own rule and the server's
// `can` say so; a status without `can` turns every control off.
import { isStale, STALE_TEXT } from "./api.js";
import { shortcutKey } from "./keys.js";

export const FEATURE = "voice";
export const POLL_MS = 1000;                          // once a second while an analysis runs
export const POLL_BACKOFF_MAX_MS = 5000;
export const POLL_GONE_AFTER = 3;                     // answers that fail in a row before the page says that GazeWake does not answer
export const OFFSET_LIMIT_S = 86400;                  // gazewake/voice.py MAX_OFFSET_S: a day either way
export const OFFSET_MAX_CHARS = 16;
export const REFERENCE_MAX_CHARS = 60;
export const MAX_TRACKS = 8;
export const CSV_NAME = "sound_estimates.csv";        // gazewake/voice.py CSV_STEM (the page uses it when the server names no file)
export const STYLE_URL = new URL("../css/voice.css", import.meta.url).href;
export const STATES = ["no_file", "several_files", "several_recordings", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled"];
export const PROGRESS_STATES = ["none", "running", "done", "failed", "cancelled"];
const NO_FILE_STATES = new Set(["no_file", "several_files", "several_recordings", "unreadable"]);
const RID = /^[A-Za-z0-9_-]{1,64}$/;
const TRACK_ID = /^[a-z][a-z0-9_]{0,40}$/;
const CSV_FILE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,58}\.csv$/;
const MARK = /^[0-9a-f]{12}$/;

// ---------------------------------------------------------------- the addresses (the server's names; nothing else in this file spells an address)

export const PATHS = {
  status: (rid) => `api/rec/${rid}/voice`,
  progress: (rid) => `api/rec/${rid}/voice/progress`,
  confirm: (rid) => `api/rec/${rid}/voice/confirm`,
  revoke: (rid) => `api/rec/${rid}/voice/revoke`,
  analyse: (rid) => `api/rec/${rid}/voice/analyse`,
  cancel: (rid) => `api/rec/${rid}/voice/cancel`,
  forget: (rid) => `api/rec/${rid}/voice/forget`,
  csv: (rid, offsetText) => `api/rec/${rid}/voice/${CSV_NAME}?offset_s=${encodeURIComponent(offsetText)}`,
};

// ---------------------------------------------------------------- the words

export const STATE_FALLBACK = {                       // gazewake/voice.py STATE_TEXT: the sentences the page uses when the server sent none
  no_file: "No audio file was found. Put the participant's WAV file in a folder called voice, next to the recording's zip file.",
  several_files: "More than one audio file was found in the folder called voice. Keep only one.",
  several_recordings: "Several recordings are stored in the same folder, so GazeWake cannot tell which one the audio file belongs to. Nothing was read. Put each recording in a folder of its own.",
  unreadable: "The audio file could not be read.",
  needs_confirmation: "Please read the confirmation and confirm before anything is analysed.",
  ready: "The file is confirmed. You can start the analysis.",
  running: "The analysis is running.",
  done: "The analysis is finished. The numbers are estimates.",
  failed: "The analysis stopped before it was finished. Nothing was kept.",
  cancelled: "The analysis was stopped. Nothing was kept.",
};
export const TEXT = {
  unavailable: "The voice add-on is not switched on in this GazeWake, so this tab does nothing.",
  noRecording: "This page cannot tell which recording it belongs to, so this tab does nothing.",
  banner: "Experimental, not validated on real recordings. Every number here is an estimate.",
  lead: "Works out three numbers from an audio file that was recorded separately from the video: how loud the sound is, how far it rises above the background, and its pitch. It gives one number of each for every 0.2 seconds.",
  limit: "It writes down no words, tells nobody apart and never reads the sound track of the scene video (the Clap tab does that, a different feature). Nothing is uploaded. The numbers stay on this PC until you download them.",
  loading: "Loading ...",
  ready: "Ready.",
  tryAgain: "Try again",
  loadFailed: (why) => `The voice add-on could not be loaded. ${why}`,
  pollFailed: "The progress could not be read just now. GazeWake tries again by itself.",
  pollGone: "GazeWake has not answered for a while. Check that the GazeWake window is still open.",
  unreadable: "GazeWake sent something this page cannot read, so nothing can be done here. Reload this page; if it happens again, restart GazeWake.",
  // the file
  fileTitle: "The audio file",
  emptyHelp: "GazeWake reads an audio file only from a folder called voice next to the recording's zip file, and only after you have confirmed it. It never reads the sound of the video.",
  checkAgain: "Look at the folder again",
  factLength: "Length (hours:minutes:seconds)",
  factRate: "Sample rate",
  factChannels: "Channels",
  factSize: "Size",
  perSecond: (n) => `${n.toLocaleString("en-US")} per second`,
  limitHint: (hours) => `Files of up to ${hours} hours are analysed.`,
  // the confirmation
  confirmTitle: "Confirmation",
  confirmLead: "GazeWake analyses none of the sound until the person at this PC has confirmed the text below. The text comes from GazeWake. GazeWake cannot check what you confirm: it only keeps your confirmation until GazeWake is closed.",
  referenceLabel: "Where the agreement is written down (a form number or a file number, never a name)",
  referenceHelp: "GazeWake does not send or keep this. It is here so that you check that the agreement is written down.",
  tickLabel: "I have read the text above and I confirm it for this file.",
  confirmHint: "To confirm: read the text, enter where the agreement is written down and tick the box.",
  confirmButton: "Confirm",
  noText: "GazeWake did not send the confirmation text, so nothing can be confirmed here.",
  noFacts: "GazeWake did not send the facts of the file, so nothing can be confirmed here.",
  fileChanged: "The file is not the one that was confirmed: it was replaced or changed. Please read the text again and confirm again.",
  changedAgain: "The text or the file changed, so the tick was taken away. Please read it again.",
  confirmedText: "Confirmed for this file. It counts until GazeWake is closed or you withdraw it. GazeWake recognises a different file by its size, its saved time and the parts of it that it samples "
    + "(about 40 KB spread over the file), and then asks for a new confirmation. A change that leaves all of these the same is not seen.",
  withdraw: "Withdraw the confirmation",
  withdrawNote: "Withdrawing also stops a running analysis and throws away the numbers shown here. Download them first if you need them.",
  // the analysis
  runTitle: "Analysis",
  runHelp: "Works out the three numbers for the whole file. A long file takes a while: GazeWake shows how far it is and about how long is left. You can stop it at any time.",
  analyse: "Analyse",
  analyseAgain: "Analyse again",
  analyseAgainNote: "Analysing again replaces the numbers shown here. Download them first if you need them.",
  needConfirm: "Confirm first. Until then GazeWake analyses none of the sound.",
  progressLabel: "Progress of the analysis",
  progressLine: (pct) => `${pct} % done.`,
  etaLine: (eta) => `Time left: ${eta}.`,
  etaUnknown: "Working out how long this takes ...",
  cancel: "Stop the analysis",
  stopping: "Stopping ...",
  // the result
  resultTitle: "Result",
  resultLead: "Numbers only, worked out from the whole file. They are estimates: they count every sound that the microphone picked up, such as wind, traffic and other people's voices.",
  factSteps: "Steps",
  factStep: "One number every",
  factLengthShort: "Length",
  factMethod: "Method",
  stepsLine: (n) => n.toLocaleString("en-US"),
  secondsLine: (s) => `${Number(s.toFixed(3)).toLocaleString("en-US")} seconds`,
  trackWith: "Steps with a number",
  trackWithout: "Steps without a number",
  trackLow: "Lowest",
  trackMean: "Average",
  trackHigh: "Highest",
  noNumber: "no number",
  // the numbers file
  downloadTitle: "Numbers file for the timeline",
  downloadLead: "A file in the signals format that GazeWake can read when it starts, so that the three estimates appear next to the video.",
  offsetLabel: "Offset in seconds",
  offsetHelp: "The audio file has its own clock. Enter how many seconds after the start of the video the audio file starts (a minus sign if it started before). If you do not know it yet, enter your best estimate: the Alignment tab can move the numbers afterwards.",
  offsetNeeded: "Enter the offset first. The download stays off until you do.",
  offsetBad: (limit) => `That is not a usable offset. Use a number of seconds such as 12.5 or -3, between -${limit.toLocaleString("en-US")} and ${limit.toLocaleString("en-US")}.`,
  offsetOk: (s) => `The numbers will be placed ${s === 0 ? "at the start of the video" : `${Math.abs(s)} ${Math.abs(s) === 1 ? "second" : "seconds"} ${s > 0 ? "after" : "before"} the start of the video`}.`,
  download: "Download the numbers (CSV)",
  preparing: "Preparing the file ...",
  handed: "The file was handed to your browser. Look in its download folder.",
  emptyFile: "GazeWake sent an empty file, so nothing was saved.",
  nextTitle: "What to do with the file",
  next1: "Put the file into the signals folder of this recording and start GazeWake again.",
  next2: "Open the Alignment tab and line the numbers up with the video.",
  next3: "The numbers then also appear in the table downloads. They are estimates.",
  where: "The browser saves the file in its download folder. It holds numbers about a person's recording: move it to your protected project folder and delete the download.",
  forget: "Forget the results",
  forgetHelp: "The numbers are held in memory only. Forgetting them does not touch the audio file.",
  // what went wrong, by action
  failConfirm: "The confirmation was not accepted.",
  failRevoke: "The confirmation could not be withdrawn.",
  failAnalyse: "The analysis was not started.",
  failCancel: "The analysis could not be stopped.",
  failForget: "The results could not be forgotten.",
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

/** True when the session says that the server has the voice add-on (a list that holds "voice"). */
export function voiceAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

/**
 * Whether a key press belongs to a control of this tab (it stops there and never reaches the player or the annotation row): every letter, digit and arrow key typed in a text field. A key with
 * Ctrl, Alt or Meta is the browser's. On a button or a tick box only the keys that move a caret or a list are taken; Space and Enter stay the control's own.
 */
export function ownsKey(ev) {
  if (!ev || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return false;
  const target = ev.target;
  if (!target || typeof target.closest !== "function") return false;
  const field = target.closest("input, select, textarea");
  if (!field) return false;
  if (/^(?:Arrow(?:Left|Right|Up|Down)|Home|End|PageUp|PageDown|Delete)$/.test(ev.key)) return true;
  if (field.tagName === "INPUT" && field.type === "checkbox") return false;
  return /^[0-9]$/.test(ev.key) || /^[a-z]$/.test(shortcutKey(ev));
}

// ---------------------------------------------------------------- numbers and times as words

/** "0:01:23" from seconds (hours not padded). */
export function formatClock(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

/** "1.5 MB" (binary units, one decimal from kilobytes on). */
export function formatBytes(n) {
  const b = Math.max(0, Number(n) || 0);
  if (b < 1024) return `${Math.round(b)} bytes`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = b / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(1)} ${units[i]}`;
}

/** The time left as words: "less than a minute", "about 3 minutes", "about 1 hour 5 minutes". "" for anything that is not a time. */
export function formatEta(seconds) {
  const s = Number(seconds);
  if (typeof seconds !== "number" || !Number.isFinite(s) || s < 0) return "";
  if (s < 45) return "less than a minute";
  if (s < 90) return "about a minute";
  const minutes = Math.round(s / 60);
  if (minutes < 60) return `about ${minutes} minutes`;
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return `about ${h} ${h === 1 ? "hour" : "hours"}${m ? ` ${m} ${m === 1 ? "minute" : "minutes"}` : ""}`;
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

/** The hours of a limit in seconds, as words: 19800 -> "5.5". */
export function formatHours(seconds) {
  return String(Number((seconds / 3600).toFixed(2)));
}

/**
 * The offset the person typed: a plain decimal number of seconds ("12", "12.5", "-3", "+4", "0", and "12,5" with a comma), at most OFFSET_MAX_CHARS characters, whose size does not exceed `limit`.
 * -> { ok: true, value, text } (`text` is what goes into the address: a point as the decimal sign, a sign only when it is a minus) or { ok: false, empty: true } for a field with nothing in it
 * (not yet entered: the download stays off, and NO problem is shown), or { ok: false, empty: false } for anything else (not a number, too large, 0x10, 1e3, Infinity ...).
 * A typed 0 is an offset like any other: the field is never filled in for the person.
 */
export function parseOffset(raw, limit = OFFSET_LIMIT_S) {
  const t = typeof raw === "string" ? raw.trim() : "";
  if (t === "") return { ok: false, empty: true };
  if (t.length > OFFSET_MAX_CHARS || !/^[+-]?(?:\d{1,6}(?:[.,]\d{1,6})?|[.,]\d{1,6})$/.test(t)) return { ok: false, empty: false };
  const value = Number(t.replace(",", "."));
  if (!Number.isFinite(value) || Math.abs(value) > limit) return { ok: false, empty: false };
  const clean = value === 0 ? 0 : value;                                       // (-0 is 0)
  return { ok: true, value: clean, text: String(clean) };
}

// ---------------------------------------------------------------- the readers of the server's answers

function readNotes(list, max = 6) {
  return (Array.isArray(list) ? list : []).filter((s) => typeof s === "string" && s.trim()).slice(0, max).map((s) => s.slice(0, 400));
}

function readFile(f) {
  if (!isObj(f)) return null;
  const seconds = num(f.seconds);
  return {
    seconds: seconds !== null && seconds >= 0 ? seconds : null, rateHz: nat(f.rate_hz), channels: nat(f.channels), sizeBytes: nat(f.size_bytes), bits: nat(f.bits),
    mark: MARK.test(str(f.mark, 20)) ? f.mark : null, notes: readNotes(f.notes),
  };
}

/** The progress of a job, from the status ("job") or from the progress route: { state, fraction 0..1, etaS|null, stopping, text|null }. */
function readJob(j) {
  if (!isObj(j)) return null;
  const eta = num(j.eta_s);
  return { state: PROGRESS_STATES.includes(j.state) ? j.state : "none", fraction: unit01(j.fraction), etaS: eta !== null && eta >= 0 ? eta : null, stopping: j.stopping === true, text: str(j.text, 400) || null };
}

function readResult(r, tracksList, engineLabel, engineNote = "") {
  if (!isObj(r)) return null;
  const words = new Map();
  for (const t of Array.isArray(tracksList) ? tracksList : []) if (isObj(t) && TRACK_ID.test(str(t.id, 60))) words.set(t.id, str(t.description, 500));
  const tracks = [];
  const seen = new Set();
  for (const s of Array.isArray(r.series) ? r.series : []) {
    if (!isObj(s)) continue;
    const id = str(s.id, 60);
    if (!TRACK_ID.test(id) || seen.has(id) || tracks.length >= MAX_TRACKS) continue;
    seen.add(id);
    const steps = nat(s.n), withNumber = nat(s.n_numbers);
    tracks.push({
      id, label: str(s.label, 80) || id, unit: str(s.unit, 16), description: words.get(id) || "", steps, withNumber, without: steps !== null && withNumber !== null && withNumber <= steps ? steps - withNumber : null,
      min: num(s.min), mean: num(s.mean), max: num(s.max),
    });
  }
  const hop = num(r.hop_s), duration = num(r.duration_s);
  return { frames: nat(r.rows), hopS: hop !== null && hop > 0 ? hop : null, durationS: duration !== null && duration >= 0 ? duration : null, engine: engineLabel || str(r.engine, 60) || null, engineNote: engineNote || null, tracks };
}

function readCan(c) {
  const o = isObj(c) ? c : {};
  const out = {};
  for (const k of ["confirm", "revoke", "analyse", "cancel", "forget", "download"]) out[k] = o[k] === true;       // anything but true is a no: a status without `can` turns every control off
  return out;
}

/**
 * The answer of the status route as the page uses it, or null when it cannot be used (not an object, or a state that is not one of STATES: the page then fails closed).
 * -> { state, text, file|null {seconds, rateHz, channels, sizeBytes, bits, mark|null, notes}, confirmation {version|null, text, given, changed}, job|null, result|null, alignment {hint|null, maxOffsetS,
 *      fileName|null}, can {confirm, revoke, analyse, cancel, forget, download}, maxAudioS|null }
 */
export function readStatus(d) {
  if (!isObj(d) || !STATES.includes(d.state)) return null;
  const c = isObj(d.confirmation) ? d.confirmation : {};
  const al = isObj(d.alignment) ? d.alignment : {};
  const lim = isObj(d.limits) ? d.limits : {};
  const engine = isObj(d.engine) ? str(d.engine.label, 200) : "";
  const engineNote = isObj(d.engine) ? str(d.engine.note, 400) : "";
  const maxOffset = num(al.max_offset_s), maxAudio = num(lim.max_audio_s);
  const fileName = str(al.file_name, 80);
  return {
    state: d.state, text: str(d.text, 600) || null, file: readFile(d.file),
    confirmation: { version: nat(c.version), text: str(c.text, 4000), given: c.given === true, changed: c.changed === true },
    job: readJob(d.job), result: readResult(d.result, d.tracks, engine, engineNote),
    alignment: { hint: str(al.hint, 600) || null, maxOffsetS: maxOffset !== null && maxOffset > 0 && maxOffset <= 1e7 ? maxOffset : OFFSET_LIMIT_S, fileName: CSV_FILE.test(fileName) ? fileName : null },
    can: readCan(d.can), maxAudioS: maxAudio !== null && maxAudio > 0 ? maxAudio : null,
  };
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  const root = el("section", "vc-root");
  root.setAttribute("aria-label", "Voice add-on, experimental");
  host.appendChild(root);
  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!voiceAvailable(ctx.session)) {                            // the gate comes before the style sheet and before any request: a link is a request too
    root.appendChild(el("p", "vc-unavailable", TEXT.unavailable));
    return handle();
  }
  const rid = ctx.session && typeof ctx.session.rid === "string" && RID.test(ctx.session.rid) ? ctx.session.rid : null;
  if (rid === null) {
    root.appendChild(el("p", "vc-unavailable", TEXT.noRecording));
    return handle();
  }
  ensureStyleLink();

  const { api } = ctx;
  const pollEvery = Number.isFinite(options.pollMs) ? options.pollMs : POLL_MS;
  const timers = options.timers || { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) };
  const uid = `vc-${Math.random().toString(36).slice(2, 8)}`;
  let destroyed = false;
  const why = (err) => (err && err.message ? String(err.message) : "GazeWake did not answer.");

  const onKeyDown = (ev) => { if (ownsKey(ev)) ev.stopPropagation(); };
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
  let busy = false;                                               // a write (confirm, withdraw, analyse, stop, forget) or the download is on its way
  let cancelling = false;                                         // "Stop the analysis" was pressed and its answer has not come yet
  let checking = false;                                           // "Look at the folder again" is on its way
  let statusSerial = 0, appliedSerial = 0;                        // an answer older than one that was applied is thrown away
  let sig = "";                                                   // what the tick box refers to: the version and the text of the confirmation and the facts of the file
  let announced = 0;
  let stale = false;
  const messages = { confirm: "", run: "", download: "", forget: "" };
  const counts = { status: 0, progress: 0, confirm: 0, revoke: 0, analyse: 0, cancel: 0, forget: 0, csv: 0 };

  // =========================================================== the skeleton
  const status = el("p", "vc-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const retry = el("button", "vc-btn", TEXT.tryAgain);
  retry.type = "button";
  retry.hidden = true;
  const banner = el("p", "vc-banner", TEXT.banner);
  banner.setAttribute("role", "note");
  const statusRow = el("div", "vc-statusrow");
  statusRow.append(status, retry);
  const statusBox = el("div", "vc-statusbox");
  statusBox.append(statusRow, banner);
  const announce = el("p", "vc-sr");                              // spoken, never shown: changes of the state
  announce.setAttribute("role", "status");
  announce.setAttribute("aria-live", "polite");

  const intro = el("div", "vc-section");
  intro.append(el("p", "vc-lead", TEXT.lead), el("p", "vc-caveat", TEXT.limit));

  const makeSection = (title, key) => {
    const s = el("section", "vc-section");
    const h = el("h3", "vc-title", title);
    h.id = `${uid}-${key}`;
    h.tabIndex = -1;                                              // (a place for the focus to go when the control that had it is gone)
    s.setAttribute("aria-labelledby", h.id);
    s.append(h);
    return { s, h };
  };
  const message = (cls) => { const p = el("p", `vc-hint vc-message ${cls}`); p.setAttribute("role", "status"); p.setAttribute("aria-live", "polite"); return p; };

  // ---- the state and the file
  const { s: secFile } = makeSection(TEXT.fileTitle, "file");
  const stateLine = el("p", "vc-state");
  const emptyBox = el("div", "vc-empty");
  const bCheck = el("button", "vc-btn", TEXT.checkAgain);
  bCheck.type = "button";
  emptyBox.append(el("p", "vc-hint", TEXT.emptyHelp), bCheck);
  const facts = el("dl", "vc-facts");
  const factDd = {};
  for (const [key, label] of [["length", TEXT.factLength], ["rate", TEXT.factRate], ["channels", TEXT.factChannels], ["size", TEXT.factSize]]) {
    const dd = el("dd", "");
    facts.append(el("dt", "", label), dd);
    factDd[key] = dd;
  }
  const fileNotes = el("div", "vc-servernotes");
  const limitHint = el("p", "vc-hint");
  secFile.append(stateLine, emptyBox, facts, fileNotes, limitHint);

  // ---- the confirmation
  const { s: secConfirm, h: confirmTitle } = makeSection(TEXT.confirmTitle, "confirm");
  const changedNote = el("p", "vc-problem", TEXT.fileChanged);
  changedNote.setAttribute("role", "note");
  const quote = el("blockquote", "vc-quote");
  const confirmForm = el("div", "vc-form");
  const reference = el("input", "vc-input");
  reference.type = "text";
  reference.id = `${uid}-reference`;
  reference.maxLength = REFERENCE_MAX_CHARS;
  reference.autocomplete = "off";
  reference.spellcheck = false;
  reference.setAttribute("aria-describedby", `${uid}-refhelp`);
  const referenceLabel = el("label", "vc-label", TEXT.referenceLabel);
  referenceLabel.htmlFor = reference.id;
  const referenceHelp = el("p", "vc-hint", TEXT.referenceHelp);
  referenceHelp.id = `${uid}-refhelp`;
  const referenceRow = el("div", "vc-field");
  referenceRow.append(referenceLabel, reference, referenceHelp);
  const tickBox = el("input");
  tickBox.type = "checkbox";
  tickBox.id = `${uid}-tick`;
  const tickLabel = el("label", "vc-choice");
  tickLabel.append(tickBox, el("span", "vc-pickword", TEXT.tickLabel));
  const bConfirm = el("button", "vc-btn vc-primary", TEXT.confirmButton);
  bConfirm.type = "button";
  bConfirm.setAttribute("aria-describedby", `${uid}-chint`);
  const confirmHint = el("p", "vc-hint", TEXT.confirmHint);
  confirmHint.id = `${uid}-chint`;
  confirmForm.append(referenceRow, tickLabel, confirmHint, bConfirm);
  const confirmedBox = el("div", "vc-confirmed");
  const bWithdraw = el("button", "vc-btn", TEXT.withdraw);
  bWithdraw.type = "button";
  bWithdraw.setAttribute("aria-describedby", `${uid}-wnote`);
  const withdrawNote = el("p", "vc-hint", TEXT.withdrawNote);
  withdrawNote.id = `${uid}-wnote`;
  confirmedBox.append(el("p", "vc-p", TEXT.confirmedText), bWithdraw, withdrawNote);
  const confirmMessage = message("vc-confirmmessage");
  secConfirm.append(el("p", "vc-p", TEXT.confirmLead), changedNote, quote, confirmForm, confirmedBox, confirmMessage);

  // ---- the analysis
  const { s: secRun, h: runTitle } = makeSection(TEXT.runTitle, "run");
  const bAnalyse = el("button", "vc-btn vc-primary", TEXT.analyse);
  bAnalyse.type = "button";
  bAnalyse.setAttribute("aria-describedby", `${uid}-ahint`);
  const analyseHint = el("p", "vc-hint");
  analyseHint.id = `${uid}-ahint`;
  const bCancel = el("button", "vc-btn", TEXT.cancel);
  bCancel.type = "button";
  const runActions = el("div", "vc-actions");
  runActions.append(bAnalyse, bCancel);
  const progressBox = el("div", "vc-progressbox");
  const progress = el("progress", "vc-progress");
  progress.max = 100;
  progress.value = 0;
  progress.setAttribute("aria-label", TEXT.progressLabel);
  const progressLine = el("p", "vc-p vc-progressline");           // (not a live region: it changes every second)
  const etaLine = el("p", "vc-hint vc-eta");
  progressBox.append(progress, progressLine, etaLine);
  const runMessage = message("vc-runmessage");
  secRun.append(el("p", "vc-hint", TEXT.runHelp), runActions, analyseHint, progressBox, runMessage);

  // ---- the result
  const { s: secResult } = makeSection(TEXT.resultTitle, "result");
  const resultFacts = el("dl", "vc-facts");
  const resultDd = {};
  for (const [key, label] of [["steps", TEXT.factSteps], ["hop", TEXT.factStep], ["length", TEXT.factLengthShort], ["method", TEXT.factMethod]]) {
    const dd = el("dd", "");
    resultFacts.append(el("dt", "", label), dd);
    resultDd[key] = dd;
  }
  const methodNote = el("p", "vc-hint");
  const tracksBox = el("div", "vc-tracks");
  const bForget = el("button", "vc-btn", TEXT.forget);
  bForget.type = "button";
  bForget.setAttribute("aria-describedby", `${uid}-fhint`);
  const forgetHint = el("p", "vc-hint", TEXT.forgetHelp);
  forgetHint.id = `${uid}-fhint`;
  const forgetMessage = message("vc-forgetmessage");
  secResult.append(el("p", "vc-hint", TEXT.resultLead), resultFacts, methodNote, tracksBox, bForget, forgetHint, forgetMessage);

  // ---- the numbers file
  const { s: secDownload, h: downloadTitle } = makeSection(TEXT.downloadTitle, "download");
  const offset = el("input", "vc-input vc-offset");
  offset.type = "text";
  offset.id = `${uid}-offset`;
  offset.maxLength = OFFSET_MAX_CHARS + 8;                        // (room for a few spaces; the check is on the trimmed text)
  offset.autocomplete = "off";
  offset.spellcheck = false;
  offset.setAttribute("aria-describedby", `${uid}-ohelp ${uid}-ostate`);
  const offsetLabel = el("label", "vc-label", TEXT.offsetLabel);
  offsetLabel.htmlFor = offset.id;
  const offsetHelp = el("p", "vc-hint");
  offsetHelp.id = `${uid}-ohelp`;
  const offsetState = el("p", "vc-hint vc-offsetstate");
  offsetState.id = `${uid}-ostate`;
  const offsetRow = el("div", "vc-field");
  offsetRow.append(offsetLabel, offset, offsetHelp, offsetState);
  const bDownload = el("button", "vc-btn vc-primary", TEXT.download);
  bDownload.type = "button";
  bDownload.setAttribute("aria-describedby", `${uid}-ostate`);
  const downloadMessage = message("vc-downloadmessage");
  const nextBox = el("div", "vc-next");
  const nextList = el("ol", "vc-notes");
  for (const t of [TEXT.next1, TEXT.next2, TEXT.next3]) nextList.append(el("li", "", t));
  nextBox.append(el("h4", "vc-subtitle", TEXT.nextTitle), nextList, el("p", "vc-hint", TEXT.where));
  secDownload.append(el("p", "vc-hint", TEXT.downloadLead), offsetRow, bDownload, downloadMessage, nextBox);

  root.append(statusBox, intro, secFile, secConfirm, secRun, secResult, secDownload, announce);

  // =========================================================== what is on the screen follows the status
  const hasFile = () => !!doc && !NO_FILE_STATES.has(doc.state);
  const confirmed = () => hasFile() && doc.confirmation.given && doc.state !== "needs_confirmation";
  const textOk = () => !!doc && doc.confirmation.version !== null && doc.confirmation.text.trim() !== "";
  const factsOk = () => !!doc && !!doc.file && doc.file.mark !== null;
  const running = () => !!doc && doc.state === "running";
  const isStopping = () => cancelling || (running() && !!doc.job && doc.job.stopping);
  const resultShown = () => !!doc && !!doc.result && hasFile() && doc.state !== "running";
  const offsetLimit = () => (doc ? doc.alignment.maxOffsetS : OFFSET_LIMIT_S);
  const canConfirm = () => !busy && hasFile() && doc.can.confirm && doc.state === "needs_confirmation" && textOk() && factsOk() && tickBox.checked && reference.value.trim() !== "";
  const canRevoke = () => !busy && hasFile() && doc.can.revoke;
  const canAnalyse = () => !busy && !cancelling && hasFile() && doc.can.analyse && confirmed();
  const canCancel = () => !busy && !isStopping() && running() && doc.can.cancel;
  const canForget = () => !busy && resultShown() && doc.can.forget;
  const canDownload = () => !busy && resultShown() && doc.can.download && parseOffset(offset.value, offsetLimit()).ok;
  const signature = (d) => JSON.stringify([d.confirmation.version, d.confirmation.text, d.file ? [d.file.seconds, d.file.rateHz, d.file.channels, d.file.sizeBytes, d.file.mark] : null]);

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
    for (const t of list) box.append(el("p", "vc-hint", t));
  }

  function renderFile() {
    setHidden(secFile, !doc);
    if (!doc) return;
    const st = doc.state;
    setText(stateLine, doc.text || STATE_FALLBACK[st]);
    stateLine.dataset.state = st;
    setHidden(emptyBox, !NO_FILE_STATES.has(st));
    const f = doc.file;
    const show = hasFile() && !!f;
    setHidden(facts, !show);
    if (show) {
      setText(factDd.length, f.seconds === null ? TEXT.noNumber : formatClock(f.seconds));
      setText(factDd.rate, f.rateHz === null ? TEXT.noNumber : TEXT.perSecond(f.rateHz));
      setText(factDd.channels, f.channels === null ? TEXT.noNumber : String(f.channels));
      setText(factDd.size, f.sizeBytes === null ? TEXT.noNumber : formatBytes(f.sizeBytes));
    }
    renderNotes(fileNotes, show ? f.notes : []);
    const hours = doc.maxAudioS !== null ? formatHours(doc.maxAudioS) : "";
    setHidden(limitHint, !(hasFile() && hours));
    if (hours) setText(limitHint, TEXT.limitHint(hours));
    setDisabled(bCheck, busy || checking);
  }

  function renderConfirm() {
    const visible = hasFile();
    setHidden(secConfirm, !visible);
    if (!visible) return;
    setText(quote, textOk() ? doc.confirmation.text : TEXT.noText);               // the server's text, word for word
    quote.dataset.empty = textOk() ? "no" : "yes";
    const given = confirmed();
    setHidden(changedNote, !(doc.confirmation.changed && !given));
    setHidden(confirmForm, given);
    setHidden(confirmedBox, !given);
    setText(confirmHint, !textOk() ? TEXT.noText : !factsOk() ? TEXT.noFacts : TEXT.confirmHint);
    setDisabled(reference, busy);
    setDisabled(tickBox, busy || !textOk() || !factsOk());
    setDisabled(bConfirm, !canConfirm());
    setDisabled(bWithdraw, !canRevoke());
    setText(confirmMessage, messages.confirm);
  }

  function renderRun() {
    const visible = hasFile();
    setHidden(secRun, !visible);
    if (!visible) return;
    const isRunning = running();
    setText(bAnalyse, ["done", "failed", "cancelled"].includes(doc.state) ? TEXT.analyseAgain : TEXT.analyse);
    setDisabled(bAnalyse, !canAnalyse());
    setHidden(bAnalyse, isRunning);
    const analyseNote = !confirmed() ? TEXT.needConfirm : doc.state === "done" ? TEXT.analyseAgainNote : "";
    setText(analyseHint, analyseNote);
    setHidden(analyseHint, analyseNote === "");
    setHidden(bCancel, !isRunning);
    setText(bCancel, isStopping() ? TEXT.stopping : TEXT.cancel);
    setAttr(bCancel, "aria-disabled", canCancel() ? "false" : "true");           // (not `disabled`: the button that was pressed keeps the focus while it says "Stopping ...")
    setHidden(progressBox, !isRunning);
    if (isRunning) renderProgress();
    setText(runMessage, messages.run);
  }

  /** The bar, the percentage and the time left (the part that changes every second: nothing else is touched). */
  function renderProgress() {
    if (!running()) return;
    const fraction = doc.job ? doc.job.fraction : 0;
    const pct = Math.min(99, Math.floor(fraction * 100));                      // (never "100 %" while the job still runs)
    if (progress.value !== pct) progress.value = pct;
    setText(progressLine, TEXT.progressLine(pct));
    const eta = doc.job && doc.job.etaS !== null ? formatEta(doc.job.etaS) : "";
    setText(etaLine, isStopping() ? TEXT.stopping : eta ? TEXT.etaLine(eta) : TEXT.etaUnknown);
  }

  let tracksKey = "";
  function renderResult() {
    const visible = resultShown();
    setHidden(secResult, !visible);
    setHidden(secDownload, !visible);
    if (!visible) { tracksKey = ""; return; }
    const r = doc.result;
    setText(resultDd.steps, r.frames === null ? TEXT.noNumber : TEXT.stepsLine(r.frames));
    setText(resultDd.hop, r.hopS === null ? TEXT.noNumber : TEXT.secondsLine(r.hopS));
    setText(resultDd.length, r.durationS === null ? TEXT.noNumber : formatClock(r.durationS));
    setText(resultDd.method, r.engine || TEXT.noNumber);
    setText(methodNote, r.engineNote || "");
    setHidden(methodNote, !r.engineNote);
    const key = JSON.stringify(r.tracks);
    if (key !== tracksKey) {
      tracksKey = key;
      tracksBox.textContent = "";
      for (const t of r.tracks) {
        const card = el("article", "vc-track");
        card.dataset.track = t.id;
        const dl = el("dl", "vc-facts");
        for (const [label, value] of [[TEXT.trackWith, t.withNumber === null ? TEXT.noNumber : TEXT.stepsLine(t.withNumber)], [TEXT.trackWithout, t.without === null ? TEXT.noNumber : TEXT.stepsLine(t.without)],
          [TEXT.trackLow, formatValue(t.min)], [TEXT.trackMean, formatValue(t.mean)], [TEXT.trackHigh, formatValue(t.max)]]) {
          dl.append(el("dt", "", label), el("dd", "", value));
        }
        card.append(el("h4", "vc-subtitle", t.unit ? `${t.label} (${t.unit})` : t.label));
        if (t.description) card.append(el("p", "vc-hint", t.description));
        card.append(dl);
        tracksBox.append(card);
      }
    }
    setDisabled(bForget, !canForget());
    setText(forgetMessage, messages.forget);
    // the numbers file
    setText(offsetHelp, doc.alignment.hint || TEXT.offsetHelp);
    const check = parseOffset(offset.value, offsetLimit());
    setText(offsetState, check.ok ? TEXT.offsetOk(check.value) : check.empty ? TEXT.offsetNeeded : TEXT.offsetBad(offsetLimit()));
    offsetState.dataset.ok = check.ok ? "yes" : "no";
    setAttr(offset, "aria-invalid", !check.ok && !check.empty ? "true" : "false");
    setDisabled(offset, busy);
    setDisabled(bDownload, !canDownload());
    setText(downloadMessage, messages.download);
  }

  function renderAll() {
    if (destroyed) return;
    renderStatus();
    renderFile();
    renderConfirm();
    renderRun();
    renderResult();
  }

  // =========================================================== focus: a control that goes away hands the focus on
  // The focus goes to a HEADING (a place for the focus, not a stop) and never to a control that undoes or repeats what has just been done (Withdraw after Confirm, Stop after Analyse, Analyse
  // after Forget or after a job that ended): a second press of Enter or Space, or a second click that lands on the swapped-in button, would otherwise undo the action or start a new run.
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

  // =========================================================== taking an answer
  /**
   * What a new status changes beyond the text on the screen. The tick box and the reference belong to ONE text and ONE file: when either changes (a file that was replaced, a new version of the
   * text) the tick is taken away and the person is told; they are cleared when the file no longer waits for a confirmation. A message goes when what it spoke about is over.
   */
  function arrive(before, next) {
    const nextSig = signature(next);
    if (tickBox.checked && nextSig !== sig) { tickBox.checked = false; speak(TEXT.changedAgain); }
    sig = nextSig;
    if (next.state !== "needs_confirmation") { tickBox.checked = false; reference.value = ""; }
    if (before && before.state !== next.state) {
      speak(next.text || STATE_FALLBACK[next.state]);
      if ((before.state === "running") !== (next.state === "running")) messages.run = "";           // a job began or ended: what was said about the one before is over
    }
    if (!next.result) { messages.download = ""; messages.forget = ""; offset.value = ""; }          // the offset was typed for THESE numbers: the next ones (another run, another file) get none until it is typed again
    if (next.confirmation.given && before && !before.confirmation.given) messages.confirm = "";
  }

  /**
   * Takes a status that came with `serial`. -> true when it was used. A status older than one already used is thrown away. `keep`: when the control that had the focus is gone after it (the job
   * ended and "Stop" with it), the focus goes on to the next control that can be used; a write (act) does that itself, with the successors of its own button.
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
      offerRetry("status");
      renderAll();
      return false;
    }
    const before = doc;
    doc = next;
    loadState = "ready";
    problem = "";
    failures = 0;
    stale = false;
    offerRetry(null);
    arrive(before, next);
    renderAll();
    if (keep) keepFocus(had, [runTitle, confirmTitle, tickBox, reference, bCheck, retry, bDownload]);
    ensurePolling();
    return true;
  }

  /** The server does not know this page any more (404 or 403): every control goes off, and the person is told what to do. */
  function goStale() {
    stale = true;
    loadState = "stale";
    problem = STALE_TEXT;
    doc = null;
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
      if (explicit) { checking = false; if (!destroyed) { renderAll(); keepFocus(had, [bCheck, tickBox, retry]); } }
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

  // =========================================================== the scheduler: once a second, only while an analysis runs, only while this tab is the one on the screen
  const canPoll = () => !destroyed && shown && !stale && running() && document.visibilityState !== "hidden";

  function schedule(ms) {
    if (timer !== null || !canPoll()) return;
    timer = timers.set(tick, ms);
  }
  function ensurePolling() {
    if (timer === null && !ticking && canPoll()) schedule(pollEvery);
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
   * One write at a time. `send()` -> the answer (the status after the write); `fail` is the sentence in front of the server's own; `successors()` are the controls that take the focus when the
   * one that was pressed goes away. The answer of a write is the newest word of the server: it is numbered when it ARRIVES, so an older answer to a poll can no longer replace it.
   */
  async function act(kind, key, send, fail, successors) {
    if (busy || destroyed) return;
    const had = inside();
    busy = true;
    messages[key] = "";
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
      speak(messages[key]);
    } finally {
      busy = false;
      if (kind === "cancel") cancelling = false;                                  // (from now on the server's own word is `job.stopping`)
      if (!destroyed) {
        const refused = messages[key] !== "";
        renderAll();
        keepFocus(had, successors());
        ensurePolling();
        if (refused && !stale) loadStatus();                                      // a refusal: look again, the page may be out of date (a file that was replaced, a confirmation that was withdrawn)
      }
    }
  }

  function doConfirm() {
    if (!canConfirm()) return Promise.resolve();
    const d = doc;                                                                // the status that is ON THE SCREEN: the version of its text and the mark of its file go back
    const body = { version: d.confirmation.version, mark: d.file.mark };
    return act("confirm", "confirm", () => api.postJson(PATHS.confirm(rid), body), TEXT.failConfirm, () => [confirmTitle, runTitle]);
  }
  function doRevoke() {
    if (!canRevoke() || !confirmed()) return Promise.resolve();
    return act("revoke", "confirm", () => api.postJson(PATHS.revoke(rid), {}), TEXT.failRevoke, () => [tickBox, reference, confirmTitle]);
  }
  function doAnalyse() {
    if (!canAnalyse()) return Promise.resolve();
    return act("analyse", "run", () => api.postJson(PATHS.analyse(rid), {}), TEXT.failAnalyse, () => [runTitle, confirmTitle]);
  }
  function doCancel() {
    if (!canCancel()) return Promise.resolve();
    cancelling = true;                                                            // "Stopping ..." until the server says so itself (job.stopping): the page invents no state
    return act("cancel", "run", () => api.postJson(PATHS.cancel(rid), {}), TEXT.failCancel, () => [runTitle, confirmTitle]);
  }
  function doForget() {
    if (!canForget()) return Promise.resolve();
    return act("forget", "forget", () => api.postJson(PATHS.forget(rid), {}), TEXT.failForget, () => [runTitle, confirmTitle]);
  }

  async function doDownload() {
    const check = parseOffset(offset.value, offsetLimit());
    if (!canDownload() || !check.ok) return;
    const had = inside();
    const name = doc.alignment.fileName || CSV_NAME;                              // the name the server gave
    busy = true;
    messages.download = TEXT.preparing;
    counts.csv++;
    renderAll();
    let url = "";
    try {
      const buffer = await api.getBin(PATHS.csv(rid, check.text));
      if (destroyed) return;
      if (!buffer || !buffer.byteLength) throw new Error(TEXT.emptyFile);
      url = URL.createObjectURL(new Blob([buffer], { type: "text/csv" }));
      const a = el("a");
      a.href = url;
      a.download = name;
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
      speak(messages.download);
    } finally {
      busy = false;
      if (url) setTimeout(() => URL.revokeObjectURL(url), 1000);
      if (!destroyed) { renderAll(); keepFocus(had, [bDownload, offset, downloadTitle]); }
    }
  }

  bConfirm.addEventListener("click", () => { doConfirm(); });
  bWithdraw.addEventListener("click", () => { doRevoke(); });
  bAnalyse.addEventListener("click", () => { doAnalyse(); });
  bCancel.addEventListener("click", () => { doCancel(); });
  bForget.addEventListener("click", () => { doForget(); });
  bDownload.addEventListener("click", () => { doDownload(); });
  tickBox.addEventListener("change", () => { renderConfirm(); });
  reference.addEventListener("input", () => { renderConfirm(); });
  offset.addEventListener("input", () => { renderResult(); });
  offset.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && !ev.isComposing && canDownload()) { ev.preventDefault(); doDownload(); } });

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
      document.removeEventListener("visibilitychange", onVisibility);
      root.removeEventListener("keydown", onKeyDown);
      root.remove();
    },
    state: () => ({
      available: true, shown, timerPending: timer !== null, inFlight, failures, busy, cancelling, loadState, state: doc ? doc.state : null, confirmed: confirmed(), canConfirm: canConfirm(), canAnalyse: canAnalyse(),
      canCancel: canCancel(), canDownload: canDownload(), requests: { ...counts }, pollEvery, ticked: tickBox.checked, announced, resultShown: resultShown(), stale, problem,
    }),
    // for the self-test: the pieces that a case drives directly
    internals: { loadStatus, pollProgress, tick, ensurePolling, stopPolling, doConfirm, doRevoke, doAnalyse, doCancel, doForget, doDownload, renderAll, get doc() { return doc; } },
  };
}
