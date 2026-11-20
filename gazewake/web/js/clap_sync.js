// The "Clap" tab of the analysis drawer: find a clap in the sound track and turn two clap times into a time shift (docs/FEATURES_SPEC.md, clap search, part 1).
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state() }
//   options (for tests): decode(bytes, rate) -> Promise<{channels: [Float32Array ...], sampleRate}>  (default: Web Audio decodeAudioData), yieldMs
//
// TWO PARTS, NEITHER CHANGES ANYTHING
//   * The SEARCH. A button press (and only that) makes the tab read the sound track of the recording, piece by piece: it asks the program for a plan (which sound frames
//     belong to a stretch of the recording clock), fetches those frames (api/rec/<rid>/clap/audio.aac, ADTS), has the browser decode them OFFLINE (an
//     OfflineAudioContext: nothing is played, no permission is asked), turns the samples into a rough two-band loudness summary (clap_sync_dsp.js) and posts only that
//     summary (api/rec/<rid>/clap/sound). The program answers with short, sharp sounds that might be claps. The page lists them with a Jump button; the PERSON checks
//     them by ear with the sound button of the player (key S). This tab never plays sound, never stores any (no file, no localStorage, no cache beyond the request: the
//     decoded samples live in one variable until the summary is made) and never sends the samples anywhere.
//   * The CALCULATOR. "The clock time that the other device showed for the clap" and "the moment of the clap in the video" give the shift to type in the Alignment tab
//     (+d moves that device's data LATER: the video clock minus the device clock). It never writes to the Alignment store; it only offers to open that tab.
//
// WHAT THE TAB DOES NOT KNOW. The audio-to-video offset of a recording is not measured anywhere; the tab says so (TEXT.notMeasured). Times of sounds are times on the
// recording clock of the SOUND, not proven times of the picture.
//
// SPEED AND CANCEL. One piece is decoded at a time (about 11 MB of samples for 120 s). api.js requests take no abort signal, so Cancel works with a generation number that
// every step checks after every wait: an answer that arrives after Cancel, after the tab was hidden or after destroy() is dropped. Leaving the tab (onHide) cancels.
//
// REQUESTS. Only through ctx.api. Nothing is requested when the tab is mounted, shown or hidden, except the list of devices for the calculator (the read-only GET of the
// Alignment tab). The sound routes are asked only after the button was pressed.
import { MAX_SHIFT, fmtShift, roundShift, suggestShift } from "./alignment.js";
import { SPEC, blockTimeMs, buildSoundBody, candidatesFromAnswer, computeEnvelope, firstBlockAtOrAfter, mergeCandidates, mixToMono, splitPieces } from "./clap_sync_dsp.js";

const STYLE_URL = new URL("../css/clap_sync.css", import.meta.url).href;
export const FEATURE = "clap_sync";
export const SOURCE = "clap";                          // the name this tab gives the shared clock when it moves the playhead
export const JUMP_LEAD_MS = 1500;                      // Jump goes this far BEFORE the sound, so that it can be played and heard arriving
export const FIRST_MS = 10 * 60 * 1000;                // "the first 10 minutes"
export const AROUND_MS = 10 * 60 * 1000;               // "10 minutes around the playhead"
export const MAX_SHOWN = 40;                           // the list shows the sounds that stand out most; the rest is counted
const DAY_MS = 24 * 3600 * 1000;

// ---------------------------------------------------------------- the words

export const TEXT = {
  lead: "A clap that you can hear in the sound track, and that another device also recorded, can line up that device's clock with this video. Press the button to look for "
    + "short, sharp sounds that might be claps, check each one by ear, then use the calculator further down.",
  reads: "Pressing the button makes GazeWake read the sound track of this recording. It does not play the sound and does not store it. Only a rough loudness summary, which is "
    + "not designed to be understood as speech, is passed to the GazeWake program on this PC. Sound tracks can hold other people's voices, so use this only on recordings "
    + "that you may listen to.",
  notMeasured: "Known limit: audio-to-video offset of this recording: not measured. A clap heard in the sound may therefore be a fraction of a second away from the picture "
    + "in which the hands meet.",
  nothingChanged: "Nothing is changed from this tab: your time shifts and notes stay as they are.",
  unavailable: "This GazeWake has no clap search, so there is nothing to show here. If you expected one, tell the person who set up GazeWake.",
  start: "Look for clap-like sounds",
  cancel: "Cancel",
  whereLabel: "Where to look",
  checkByEar: "To check a sound by ear: press Jump, press S to switch the sound on, then play the video at normal speed (the Space key, or the Play button). This tab never plays sound itself.",
  checking: "Checking the sound track ...",
  finished: "Finished.",
  stopped: "Stopped. Press the button to start again.",
  stoppedHidden: "Stopped because you left this tab. Press the button to start again.",
  partial: "The search was stopped, so this list may be incomplete.",
  nothingBeforeStop: "Nothing that might be a clap was found before the search was stopped.",
  noSoundTrack: "This recording has no sound track that GazeWake can read.",
  nothingToRead: "The chosen stretch lies outside the sound track, so there is nothing to read there.",
  decodeFailed: "This browser could not read the sound of this recording. The sound may be in a format it cannot decode. The rest of GazeWake still works.",
  rateWrong: "This browser read the sound at a different rate than GazeWake expects, so the search was stopped. Please use a current Microsoft Edge or Chrome.",
  noWebAudio: "This browser cannot read sound in the background, so the search cannot run. Please use a current Microsoft Edge or Chrome.",
  badAnswer: "GazeWake answered in a form this page does not know. Make sure GazeWake and this page come from the same version.",
  unexpected: "Something unexpected went wrong while reading the sound. Reload this page; if it happens again, restart GazeWake.",
  noAnswer: "GazeWake did not answer while the sound was being read. Check that the GazeWake window is still open, then press the button again.",
  unevenTime: "In part of the sound track the time stamps are uneven (a dropped piece of sound, for example), so times found there may be off.",
  unevenSize: (ms) => `In this search the time stamps stray from an even pace by up to ${Math.ceil(ms)} ms, so a time found there can be off by about that much.`,
  outsideParts: "Part of the chosen stretch lies outside the sound track and was left out.",
  tooShort: "A piece of the sound was too short to use and was left out.",
  zoneLabel: "The clock of the other device shows",
  zoneVideo: (tz) => `The same time zone as the video clock (${tz})`,
  zoneUtc: "UTC",
  zoneNote: (tz) => `The other device's time was read as UTC, the video's clock time is shown in ${tz}.`,
  noNone: " That does not rule out a clap: it may lie outside this stretch, be quiet, or be covered by other sounds.",
  edges: "The first moments (about a tenth of a second) and the last moments (about a sixth of a second) of the chosen stretch are not searched, so a clap right at an edge can be missed. "
    + "Choose a little more on both sides if the clap was near an edge.",
  calcTitle: "Turn two clap times into a time shift",
  calcLead: "If another device, for example a wristband, also recorded the clap, the difference between the two clock times may show how far that device's clock is off. "
    + "This only works out a number. You type it into the Alignment tab yourself.",
  deviceTime: "Clock time on the other device at the clap",
  deviceHint: "Type it as that device shows it, on a 24-hour clock: hours:minutes:seconds, for example 10:04:12 or 10:04:12.5.",
  momentLabel: "Moment of the clap in the video",
  momentNone: "Not chosen yet",
  momentHint: "Pause on the picture of the clap and press the button, or press \"Use this time\" beside a sound in the list above. Check the sound by ear first.",
  useScreen: "Use the moment on screen",
  deviceWhich: "Which device is it?",
  deviceAny: "(not chosen)",
  resultLabel: "Shift to type in the Alignment tab (seconds)",
  sign: "A plus sign moves that device's data later on the timeline, a minus sign earlier: the same rule as the Alignment tab. A shift is a guess until you have checked that the lines fit.",
  needBoth: "Choose a moment in the video and type the clock time of the other device to get a number.",
  copy: "Copy the number",
  openAlignment: "Open the Alignment tab",
  copied: (v) => `Copied: ${v}`,
  copyFailed: "The browser did not allow copying. Select the number in the box and press Ctrl+C.",
  emptyTime: "Type the clock time of the other device first, for example 10:04:12.",
  keepTyping: "Keep typing the clock time of the other device, for example 10:04:12.",
  badTime: "That does not look like a clock time. Type hours:minutes:seconds on a 24-hour clock, for example 10:04:12.",
  ampm: "Please use a 24-hour clock, for example 14:04:12 instead of 2:04:12 pm.",
  tooFar: (seconds) => `The two times are ${Math.abs(seconds)} seconds apart. A shift can be at most ${MAX_SHIFT} seconds (one hour) either way, so this cannot be typed into the Alignment tab. `
    + "Check that both times were read at the same clap, on the same day and in the same time zone.",
};

// ---------------------------------------------------------------- pure helpers (tested on their own)

/** True when the session says that the server has the clap search (a list that holds "clap_sync"). */
export function clapAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

/**
 * A clock time of day as typed: "10:04:12", "10:04", "9:04:12.5", "10:04:12,25" -> {ms} (milliseconds since midnight, may be fractional) or {message} (plain words).
 * An empty text is NOT midnight; a 12-hour clock (am/pm) is refused instead of guessed.
 */
export function parseClockTime(text) {
  const t = typeof text === "string" ? text.trim() : "";
  if (t === "") return { message: TEXT.emptyTime };
  if (/[ap]\.?m\.?\s*$/i.test(t)) return { message: TEXT.ampm };
  const m = /^(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,6}))?)?$/.exec(t);
  if (!m) return { message: TEXT.badTime };
  const h = Number(m[1]), min = Number(m[2]), s = m[3] === undefined ? 0 : Number(m[3]);
  if (h > 23 || min > 59 || s > 59) return { message: TEXT.badTime };
  const fraction = m[4] === undefined ? 0 : Number(`0.${m[4]}`);
  return { ms: ((h * 60 + min) * 60 + s + fraction) * 1000 };
}

/** True when `text` could still become a clock time by typing more ("1", "10:", "10:04:1", "10:04:12.") and false when it cannot ("abc", "25", "10:61", "10:04:60", "10.04"). */
export function couldBecomeClockTime(text) {
  const m = /^(\d{0,2})(?::(\d{0,2})(?::(\d{0,2})(?:[.,]\d{0,6})?)?)?$/.exec(typeof text === "string" ? text.trim() : "");
  if (!m) return false;
  const [, h, min, sec] = m;
  return !((h.length === 2 && Number(h) > 23) || (min && min.length === 2 && Number(min) > 59) || (sec && sec.length === 2 && Number(sec) > 59));
}

/**
 * The shift in seconds that moves a device's clock onto the video's: video clock minus device clock, both as milliseconds since midnight. Times of day carry no date, so
 * the difference is taken the short way round (23:59:50 against 00:00:10 is 20 seconds, not 24 hours) and lies in [-12 h, 12 h). A plus moves the data later.
 */
export function shiftBetween(videoMs, deviceMs) {
  const raw = videoMs - deviceMs;
  const wrapped = ((((raw + DAY_MS / 2) % DAY_MS) + DAY_MS) % DAY_MS) - DAY_MS / 2;
  return roundShift(wrapped / 1000);
}

/** The clock time of day in UTC (milliseconds since midnight) of the moment `ms` after the start of a recording that began at `t0Ns` nanoseconds after 1970. null when unusable. */
export function utcClockMs(t0Ns, ms) {
  try {
    const instant = Number((BigInt(t0Ns) + BigInt(Math.round(ms * 1e6))) / 1000000n);          // (whole milliseconds, like ctx.fmt.localMs)
    return Number.isFinite(instant) ? ((instant % DAY_MS) + DAY_MS) % DAY_MS : null;
  } catch (e) {
    return null;
  }
}

/** "10:04:31.250" (what ctx.fmt.localMs gives) -> milliseconds since midnight, or null. */
export function clockOfDayMs(text) {
  const r = parseClockTime(text);
  return "ms" in r ? r.ms : null;
}

/** The sentence under the number. `who` is the plain name of the device ("the other device" or its label); `seconds` is a rounded shift within the limit. */
export function shiftSentence(seconds, who = "the other device") {
  const x = roundShift(seconds);
  if (x === 0) return `The two times are the same, so ${who} may need no shift.`;
  const size = Math.abs(x);
  const unit = size === 1 ? "second" : "seconds";
  return x > 0
    ? `If both times belong to the same clap, the clock of ${who} may be ${size} ${unit} behind the video's clock, so its data would move ${size} ${unit} later. Shift to type in the Alignment tab: ${fmtShift(x)}.`
    : `If both times belong to the same clap, the clock of ${who} may be ${size} ${unit} ahead of the video's clock, so its data would move ${size} ${unit} earlier. Shift to type in the Alignment tab: ${fmtShift(x)}.`;
}

/** The stretch to search, in milliseconds on the recording clock: {from_ms, to_ms, label} or null when nothing of it lies inside [startMs, endMs]. */
export function chooseWindow(scope, { startMs, endMs, playheadMs = 0, selection = null }) {
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || !(endMs > startMs)) return null;
  let from, to, label;
  if (scope === "playhead") {
    from = playheadMs - AROUND_MS / 2; to = playheadMs + AROUND_MS / 2; label = "the 10 minutes around the playhead";
  } else if (scope === "selection") {
    if (!selection || !(selection.t1_ms > selection.t0_ms)) return null;
    from = selection.t0_ms; to = selection.t1_ms; label = "the marked stretch";
  } else if (scope === "whole") {
    from = startMs; to = endMs; label = "the whole recording";
  } else {
    from = startMs; to = startMs + FIRST_MS; label = "the first 10 minutes";
  }
  from = Math.max(from, startMs);
  to = Math.min(to, endMs);
  return to > from ? { from_ms: from, to_ms: to, label } : null;
}

/** How far a sound stands out, as a phrase for a sentence ("by about 24 dB"), or "" when unknown. */
function standsOut(overDb) {
  return typeof overDb === "number" && Number.isFinite(overDb) ? `stands out by about ${Math.round(overDb)} dB` : "";
}

/** The plain, hedged sentence for one candidate: when it is, how far it stands out. `fmt` is ctx.fmt. */
export function candidateText(c, fmt) {
  const clock = `${fmt.local(c.t_ms)} ${fmt.zone(c.t_ms)}`.trim();
  const where = `Sound at ${clock} (${fmt.video(c.t_ms)} into the video)`;
  const out = standsOut(c.over_db);
  return `${where}: a short, sharp sound that ${out ? `${out} and ` : ""}fades quickly, as a clap might. A knock or a door could sound much the same.`;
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

function ensureMotionStyle() {
  const have = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === MOTION_STYLE_URL);
  if (!have) {
    const link = el("link");
    link.rel = "stylesheet";
    link.href = MOTION_STYLE_URL;
    document.head.appendChild(link);
  }
}

/** A problem with a plain sentence of its own (as opposed to an ApiError, which carries the server's sentence, or anything unexpected). */
class SoundProblem extends Error {
  constructor(message) {
    super(message);
    this.name = "SoundProblem";
  }
}

/** The default decoder: the browser decodes the frames OFFLINE at the rate of the summary. Nothing is played and no permission is needed. */
function browserDecoder() {
  let context = null;
  return async function decode(bytes, rate) {
    const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    if (typeof Offline !== "function") throw new SoundProblem(TEXT.noWebAudio);
    if (!context) context = new Offline(1, 1, rate);
    let buffer;
    try {
      buffer = await context.decodeAudioData(bytes);
    } catch (e) {
      throw new SoundProblem(TEXT.decodeFailed);
    }
    const channels = [];
    for (let c = 0; c < buffer.numberOfChannels; c++) channels.push(buffer.getChannelData(c));
    return { channels, sampleRate: buffer.sampleRate };
  };
}

const finite = (x) => typeof x === "number" && Number.isFinite(x);

/** The `n` sounds that stand out most (then fade most, then come first), in time order. */
export function strongest(list, n) {
  const level = (v) => (v === null || v === undefined ? -Infinity : v);
  return [...list].sort((a, b) => (level(b.over_db) - level(a.over_db)) || (level(b.decay_db) - level(a.decay_db)) || a.t_ms - b.t_ms).slice(0, n).sort((a, b) => a.t_ms - b.t_ms);
}
const urlNumber = (x) => String(Math.round(x * 1000) / 1000);

// ---------------------------------------------------------------- the movement match (clap search, part 2)
//
// "Look for the matching movement on the other device": the sounds listed above are sent to the program (api/rec/<rid>/clap/match) together with the name of an IMPORTED file;
// the program compares them with the sharp movements in that file (gazewake/motion_match.py) and answers with a suggested shift, how clear it is and why. The block exists only
// when the server lists the feature "motion_match", is shown only when sounds were found AND an imported file exists (the list of devices that this tab reads anyway), and
// asks for nothing before the button is pressed. Nothing is saved from here: "Show this in the Alignment tab" hands the suggestion to that tab (suggestShift), where the person
// presses "Use this" or "Dismiss". Built on made-up movement files; it has not seen a real one.

export const MOTION_FEATURE = "motion_match";
export const IMPORTED_PREFIX = "imported: ";
export const MAX_SOUNDS_SENT = 200;
export const MOTION_TEXT = {
  title: "The same clap on another device",
  lead: "If another device, for example a wristband, also recorded the clap as a sharp movement, GazeWake can compare the sounds in the list above with that movement file and "
    + "suggest a time shift. A suggestion is only a guess: it is shown in the Alignment tab, and nothing is saved until you press Use this there.",
  whichFile: "Which file holds the movement?",
  button: "Look for the matching movement on the other device",
  working: "Looking for the matching movement ...",
  compared: (n) => `${n} ${n === 1 ? "sound" : "sounds"} from the list above ${n === 1 ? "was" : "were"} compared with the movement.`,
  nothingSaved: "Nothing is saved for this device yet.",
  outOfDate: "The saved shifts have changed since this search, so the suggestion above is out of date. Run the search again if you still want a suggestion.",
  savedNow: (x) => `Saved now for this device: ${fmtShift(x)}. The suggestion would replace it; it would not be added to it.`,
  show: "Show this in the Alignment tab",
  handed: "The suggestion is waiting in the Alignment tab. Nothing is saved until you press Use this there.",
  notTaken: "The suggestion could not be handed to the Alignment tab.",
  built: "This search was built and tested on made-up movement files; it has not yet seen a real one.",
  noAnswer: "GazeWake did not answer. Check that the GazeWake window is still open, then press the button again.",
  unexpected: "Something unexpected went wrong while looking for the movement. Reload this page; if it happens again, restart GazeWake.",
  badAnswer: "GazeWake answered in a form this page does not know. Make sure GazeWake and this page come from the same version.",
};
const MOTION_STYLE_URL = new URL("../css/motion_match.css", import.meta.url).href;

/** True when the session says that the server has the movement match (a list that holds "motion_match"). */
export function motionAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(MOTION_FEATURE);
}

/** The sounds for the request: the ones that stand out most first, at most `limit`, as {t_ms, over_db} (a sound without a number for how far it stood out is left out). */
export function soundsForMatch(list, limit = MAX_SOUNDS_SENT) {
  return [...list].filter((c) => c && finite(c.t_ms) && finite(c.over_db) && c.over_db >= 0)
    .sort((a, b) => (b.over_db - a.over_db) || (a.t_ms - b.t_ms)).slice(0, limit).map((c) => ({ t_ms: c.t_ms, over_db: c.over_db }));
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  ensureStyleLink();
  const rid = ctx.session.rid;
  const base = `api/rec/${rid}/clap`;
  const root = el("section", "cs-root");
  root.setAttribute("aria-label", "Find a clap in the sound track");
  host.append(root);

  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!clapAvailable(ctx.session)) {
    root.append(el("p", "cs-unavailable", TEXT.unavailable));
    return handle();
  }

  const say = (level, text) => ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));
  const uid = `cs-${rid}`;
  const decodeFn = options.decode || null;
  const yieldMs = options.yieldMs ?? 0;
  let generation = 0, running = false, destroyed = false;
  let found = [];                                       // merged candidates (recording clock), newest search only
  let foundMeta = null;                                 // {where, partial, notes}
  let piecesRead = 0;                                   // how many pieces of the running search were read to the end (a stopped search with none shows nothing)
  let stretchLabel = "";                                // what is being searched, in words (for a stopped search that did not get to say it)
  let moment = null;                                    // {ms, how} the video moment of the calculator
  let devices = [];                                     // [{source, label}] the Alignment tab's sources
  let saved = {};                                       // source -> seconds saved now
  let lastCopy = "";

  // ---- the search part
  const search = el("div", "cs-search");
  const lead = el("p", "cs-lead", TEXT.lead);
  const reads = el("p", "cs-reads", TEXT.reads);
  const limit = el("p", "cs-limit", TEXT.notMeasured);
  const unchanged = el("p", "cs-unchanged", TEXT.nothingChanged);

  const whereRow = el("div", "cs-field");
  const whereLabel = el("label", "cs-label", TEXT.whereLabel);
  whereLabel.htmlFor = `${uid}-where`;
  const where = el("select", "cs-select");
  where.id = `${uid}-where`;
  for (const [value, text] of [["first", "The first 10 minutes"], ["playhead", "10 minutes around the playhead"], ["selection", "The marked stretch"], ["whole", "The whole recording (takes longer)"]]) {
    const o = el("option", "", text);
    o.value = value;
    where.append(o);
  }
  whereRow.append(whereLabel, where);

  const actions = el("div", "cs-actions");
  const startButton = el("button", "cs-start", TEXT.start);
  startButton.type = "button";
  const cancelButton = el("button", "cs-cancel", TEXT.cancel);
  cancelButton.type = "button";
  cancelButton.hidden = true;
  actions.append(startButton, cancelButton);

  const progress = el("progress", "cs-progress");
  progress.max = 1;
  progress.value = 0;
  progress.hidden = true;
  progress.setAttribute("aria-label", "How much of the chosen stretch has been read");
  const status = el("p", "cs-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");

  const results = el("div", "cs-results");
  results.hidden = true;
  const resultsTitle = el("h3", "cs-title", "Sounds that might be claps");
  const summary = el("p", "cs-summary");
  const notes = el("div", "cs-notes");
  const list = el("ul", "cs-list");
  list.setAttribute("aria-label", "Sounds that might be claps");
  const how = el("p", "cs-how", TEXT.checkByEar);
  results.append(resultsTitle, summary, notes, list, how);
  search.append(lead, reads, limit, unchanged, whereRow, actions, progress, status, results);

  // ---- the movement match (built only when the server has the feature; hidden until sounds were found and an imported file exists)
  let motion = null;
  let motionGen = 0, matching = false;
  let shownAnswer = null;                               // {revision, saved, button}: the answer on screen that offers a suggestion (its sentence about the saved shift is true only until the shifts change)
  if (motionAvailable(ctx.session)) {
    const block = el("div", "cs-motion");
    block.hidden = true;
    block.setAttribute("role", "group");
    const title = el("h3", "cs-title", MOTION_TEXT.title);
    title.id = `${uid}-motion-title`;
    block.setAttribute("aria-labelledby", title.id);
    const whichRow = el("div", "cs-field");
    const whichLabel = el("label", "cs-label", MOTION_TEXT.whichFile);
    whichLabel.htmlFor = `${uid}-motion-file`;
    const which = el("select", "cs-select");
    which.id = `${uid}-motion-file`;
    whichRow.append(whichLabel, which);
    whichRow.hidden = true;
    const go = el("button", "cs-motion-go", MOTION_TEXT.button);
    go.type = "button";
    const answerBox = el("div", "cs-motion-result");
    answerBox.setAttribute("role", "status");
    answerBox.setAttribute("aria-live", "polite");
    block.append(title, el("p", "cs-motion-lead", MOTION_TEXT.lead), whichRow, go, answerBox, el("p", "cs-motion-built", MOTION_TEXT.built));
    results.append(block);
    motion = { block, which, whichRow, go, answerBox };
  }

  // ---- the calculator
  const calc = el("div", "cs-calc");
  const calcTitle = el("h3", "cs-title", TEXT.calcTitle);
  calcTitle.id = `${uid}-calc`;
  calc.setAttribute("role", "group");
  calc.setAttribute("aria-labelledby", calcTitle.id);
  const calcLead = el("p", "cs-calclead", TEXT.calcLead);

  const timeRow = el("div", "cs-field");
  const timeLabel = el("label", "cs-label", TEXT.deviceTime);
  timeLabel.htmlFor = `${uid}-time`;
  const timeInput = el("input", "cs-input cs-time");
  timeInput.type = "text";
  timeInput.id = `${uid}-time`;
  timeInput.placeholder = "10:04:12";
  timeInput.autocomplete = "off";
  timeInput.spellcheck = false;
  timeInput.setAttribute("inputmode", "decimal");
  const timeHint = el("span", "cs-hint", TEXT.deviceHint);
  timeHint.id = `${uid}-time-hint`;
  timeInput.setAttribute("aria-describedby", timeHint.id);
  timeRow.append(timeLabel, timeInput, timeHint);

  const momentRow = el("div", "cs-field");
  const momentLabel = el("span", "cs-label", TEXT.momentLabel);
  momentLabel.id = `${uid}-moment-label`;
  const momentOut = el("output", "cs-moment");
  momentOut.value = TEXT.momentNone;
  momentOut.id = `${uid}-moment`;
  momentOut.setAttribute("aria-labelledby", momentLabel.id);
  const useScreen = el("button", "cs-use-screen", TEXT.useScreen);
  useScreen.type = "button";
  const momentHint = el("span", "cs-hint", TEXT.momentHint);
  momentRow.append(momentLabel, momentOut, useScreen, momentHint);

  const zoneRow = el("div", "cs-field");
  const zoneLabel = el("label", "cs-label", TEXT.zoneLabel);
  zoneLabel.htmlFor = `${uid}-zone`;
  const zoneSelect = el("select", "cs-select cs-zone");
  zoneSelect.id = `${uid}-zone`;
  for (const [value, text] of [["video", TEXT.zoneVideo(ctx.fmt.tz)], ["utc", TEXT.zoneUtc]]) {
    const o = el("option", "", text);
    o.value = value;
    zoneSelect.append(o);
  }
  zoneRow.append(zoneLabel, zoneSelect);

  const deviceRow = el("div", "cs-field");
  const deviceLabel = el("label", "cs-label", TEXT.deviceWhich);
  deviceLabel.htmlFor = `${uid}-device`;
  const deviceSelect = el("select", "cs-select");
  deviceSelect.id = `${uid}-device`;
  deviceRow.append(deviceLabel, deviceSelect);
  deviceRow.hidden = true;

  const resultRow = el("div", "cs-field");
  const resultLabel = el("label", "cs-label", TEXT.resultLabel);
  resultLabel.htmlFor = `${uid}-shift`;
  const shiftOut = el("input", "cs-shift");
  shiftOut.type = "text";
  shiftOut.readOnly = true;
  shiftOut.id = `${uid}-shift`;
  shiftOut.value = "";
  const copyButton = el("button", "cs-copy", TEXT.copy);
  copyButton.type = "button";
  copyButton.disabled = true;
  resultRow.append(resultLabel, shiftOut, copyButton);

  const sentence = el("p", "cs-sentence", TEXT.needBoth);
  sentence.setAttribute("role", "status");
  sentence.setAttribute("aria-live", "polite");
  const savedLine = el("p", "cs-saved");
  savedLine.hidden = true;
  const signLine = el("p", "cs-sign", TEXT.sign);
  const alignRow = el("div", "cs-actions");
  const openAlign = el("button", "cs-open-alignment", TEXT.openAlignment);
  openAlign.type = "button";
  openAlign.hidden = !ctx.analysis;
  alignRow.append(openAlign);
  const zoneLine = el("p", "cs-zone-note");
  zoneLine.hidden = true;
  calc.append(calcTitle, calcLead, timeRow, zoneRow, momentRow, deviceRow, resultRow, sentence, zoneLine, savedLine, signLine, el("p", "cs-limit", TEXT.notMeasured), alignRow);

  root.append(search, calc);

  // ---------------------------------------------------------------- the search
  function setStatus(text) { status.textContent = text; }

  function showRunning(on) {
    running = on;
    // A button that is switched off or hidden while it holds the focus drops the focus to the page, and the keys of the drawer (Escape) are then not heard. So the focus is
    // handed on first: to Cancel when the search starts from the start button, and back to the start button when the search ends or is stopped from Cancel. (Only when the
    // focus was on that very button; a person who has gone elsewhere is not pulled back.)
    const focused = document.activeElement;
    if (on) {
      cancelButton.hidden = false;
      if (focused === startButton) cancelButton.focus({ preventScroll: true });
      startButton.disabled = true;
    } else {
      startButton.disabled = false;
      if (focused === cancelButton) startButton.focus({ preventScroll: true });
      cancelButton.hidden = true;
    }
    startButton.setAttribute("aria-disabled", on ? "true" : "false");
    where.disabled = on;
    progress.hidden = !on;
  }

  function updateSelectionOption() {
    const sel = ctx.selection && ctx.selection.get ? ctx.selection.get() : null;
    const usable = !!sel && sel.t1_ms > sel.t0_ms;
    const option = Array.from(where.options).find((o) => o.value === "selection");
    option.disabled = !usable;
    if (!usable && where.value === "selection") where.value = "first";
  }

  function cancel(text) {
    generation += 1;                                      // every wait in the run notices and drops its answer
    if (!running) return;
    showRunning(false);
    if (found.length || piecesRead) renderFound({ ...(foundMeta || { where: stretchLabel }), partial: true });
    setStatus(text);
  }

  function failure(e) {
    if (e instanceof SoundProblem) return e.message;
    if (e && e.name === "ApiError" && e.status === 0) return TEXT.noAnswer;                 // (api.js words a lost connection as one about "saving" for a POST: not here)
    if (e && e.name === "ApiError" && typeof e.message === "string" && e.message.trim()) return e.message.trim();
    console.error("GazeWake: the clap search failed", e);
    return TEXT.unexpected;
  }

  async function run() {
    if (running || destroyed) return;
    const gen = ++generation;
    const alive = () => gen === generation && !destroyed;
    found = [];
    foundMeta = null;
    piecesRead = 0;
    stretchLabel = "";
    results.hidden = true;
    clearMotion();
    list.textContent = "";
    showRunning(true);
    progress.value = 0;
    setStatus(TEXT.checking);
    const collected = [];
    const notesOut = [];
    let where_ = "";
    try {
      const setup = await ctx.api.getJson(`${base}/setup`);
      if (!alive()) return;
      if (!setup || typeof setup !== "object") throw new SoundProblem(TEXT.badAnswer);
      if (!setup.has_audio) {
        showRunning(false);
        setStatus(typeof setup.reason === "string" && setup.reason.trim() ? setup.reason.trim() : TEXT.noSoundTrack);
        return;
      }
      const startMs = finite(setup.start_ms) ? setup.start_ms : 0;
      const endMs = finite(setup.end_ms) ? setup.end_ms : ctx.session.duration_ms;
      const sel = ctx.selection && ctx.selection.get ? ctx.selection.get() : null;
      const window_ = chooseWindow(where.value, { startMs, endMs, playheadMs: ctx.clock.t, selection: sel });
      if (!window_) {
        showRunning(false);
        setStatus(TEXT.nothingToRead);
        return;
      }
      where_ = window_.label;
      stretchLabel = where_;
      const pieces = splitPieces(window_.from_ms, window_.to_ms);
      const decode = decodeFn || browserDecoder();
      let outside = 0, tooShort = 0, uneven = false, worstStray = 0;
      for (const piece of pieces) {
        if (!alive()) return;
        progress.value = piece.index / pieces.length;
        setStatus(`Reading part ${piece.index + 1} of ${pieces.length} of the sound track ...`);
        const plan = await ctx.api.getJson(`${base}/audio_plan?from_ms=${urlNumber(piece.from_ms)}&to_ms=${urlNumber(piece.to_ms)}`);
        if (!alive()) return;
        if (!plan || typeof plan !== "object") throw new SoundProblem(TEXT.badAnswer);
        if (plan.outside || !(plan.n_au > 0)) { outside += 1; continue; }
        if (!finite(plan.start_ms) || !finite(plan.window_start_ms) || !(plan.stretch > 0) || !Number.isInteger(plan.first_au)) throw new SoundProblem(TEXT.badAnswer);
        if (plan.timing_gap) { uneven = true; if (finite(plan.drift_ms) && plan.drift_ms > worstStray) worstStray = plan.drift_ms; }
        let bytes = await ctx.api.getBin(`${base}/audio.aac?first_au=${plan.first_au}&n_au=${plan.n_au}`);
        if (!alive()) return;
        let decoded;
        try {
          decoded = await decode(bytes, SPEC.sampleRate);
        } catch (e) {
          throw e instanceof SoundProblem ? e : new SoundProblem(TEXT.decodeFailed);
        }
        bytes = null;
        if (!alive()) return;
        if (!decoded || !Array.isArray(decoded.channels) || !decoded.channels.length) throw new SoundProblem(TEXT.decodeFailed);
        if (decoded.sampleRate !== SPEC.sampleRate) throw new SoundProblem(TEXT.rateWrong);
        let mono = mixToMono(decoded.channels);                 // (the decoded samples are dropped as soon as the summary exists)
        decoded.channels = null;
        decoded = null;
        const envelope = computeEnvelope(mono);
        mono = null;
        const first = firstBlockAtOrAfter(plan.window_start_ms, plan.start_ms, plan.stretch, SPEC.sampleRate, SPEC.hopSamples, envelope.blocks);
        if (envelope.blocks - first < SPEC.minBlocks) { tooShort += 1; continue; }
        const hi = envelope.hi.subarray(first), lo = envelope.lo.subarray(first);
        const sentStart = blockTimeMs(plan.start_ms, plan.stretch, SPEC.sampleRate, SPEC.hopSamples, first);
        const answer = await ctx.api.postJson(`${base}/sound`, buildSoundBody({ startMs: sentStart, piece: piece.index, hi, lo }));
        if (!alive()) return;
        if (!answer || typeof answer !== "object" || !Array.isArray(answer.candidates)) throw new SoundProblem(TEXT.badAnswer);
        collected.push(...candidatesFromAnswer(answer, { startMs: sentStart, stretch: plan.stretch, piece: piece.index }));
        found = mergeCandidates(collected);
        piecesRead += 1;
        if (yieldMs >= 0) await new Promise((r) => setTimeout(r, yieldMs));        // let the page breathe (and Cancel be heard) between pieces
        if (!alive()) return;
      }
      if (outside) notesOut.push(TEXT.outsideParts);
      if (tooShort) notesOut.push(TEXT.tooShort);
      if (uneven) { notesOut.push(TEXT.unevenTime); if (worstStray > 0) notesOut.push(TEXT.unevenSize(worstStray)); }
      progress.value = 1;
      showRunning(false);
      foundMeta = { where: where_, partial: false, notes: notesOut };
      renderFound(foundMeta);
      setStatus(TEXT.finished);                                   // (the result itself is in the box below and, for a screen reader, on the status line of the page)
      say("info", found.length ? foundSentence(found.length) : `No clap-like sound found in ${where_}.`);
    } catch (e) {
      if (!alive()) return;
      showRunning(false);
      foundMeta = { where: where_, partial: true, notes: notesOut };
      if (found.length || piecesRead) renderFound(foundMeta);
      setStatus(failure(e));
    }
  }

  function foundSentence(n) {
    return n === 1 ? "1 sound might be a clap." : `${n} sounds might be claps.`;
  }

  function renderFound(meta) {
    results.hidden = false;
    list.textContent = "";
    notes.textContent = "";
    const total = found.length;
    const shown = total > MAX_SHOWN ? strongest(found, MAX_SHOWN) : found;
    if (!total) {
      summary.textContent = meta.partial ? TEXT.nothingBeforeStop : `No clap-like sound found in ${meta.where}.${TEXT.noNone}`;
    } else {
      summary.textContent = foundSentence(total) + (total > shown.length ? ` The list shows the ${shown.length} that stand out most.` : "");
    }
    const extra = [...(meta.notes || [])];
    if (meta.partial) extra.push(TEXT.partial);
    extra.push(TEXT.edges);                                   // (true of every search: the edges of the stretch are not searched, see clap_sync.py)
    for (const text of extra) notes.append(el("p", "cs-note", text));
    for (const c of shown) {
      const li = el("li", "cs-item");
      li.dataset.t = String(c.t_ms);
      const text = el("p", "cs-item-text", candidateText(c, ctx.fmt));
      const detail = c.reason ? el("p", "cs-item-reason", c.reason) : null;
      const buttons = el("div", "cs-item-buttons");
      const at = ctx.fmt.video(c.t_ms);
      const jump = el("button", "cs-jump", "Jump");
      jump.type = "button";
      jump.setAttribute("aria-label", `Jump to ${(JUMP_LEAD_MS / 1000)} seconds before the sound at ${at}`);
      jump.title = `Moves the video ${JUMP_LEAD_MS / 1000} seconds before this sound, so that you can play it and hear it arrive`;
      jump.addEventListener("click", () => {
        ctx.clock.seek(Math.max(0, c.t_ms - JUMP_LEAD_MS), SOURCE);
        // The focus is given up after EVERY Jump, made with the mouse or with the keyboard: main.js leaves Space and Enter to a focused button, so with the focus still on Jump
        // the Space key (which this tab tells the person to press next, to play the video) would press Jump again and the video would never play. With the focus on the page,
        // S and Space reach the player, and Tab carries on from where Jump was (to "Use this time"), so a person with only a keyboard does not lose their place in the list.
        const held = document.activeElement;
        if (held && held !== document.body && typeof held.blur === "function") held.blur();
        say("info", "The video is now a little before the sound. Press S to switch the sound on, then play the video (Space or the Play button).");
      });
      const use = el("button", "cs-use", "Use this time");
      use.type = "button";
      use.setAttribute("aria-label", `Use the time of the sound at ${at} in the calculator`);
      use.addEventListener("click", () => setMoment(c.t_ms, "sound"));
      buttons.append(jump, use);
      li.append(text);
      if (detail) li.append(detail);
      li.append(buttons);
      list.append(li);
    }
    updateMotion();
  }

  // ---------------------------------------------------------------- the movement match
  function importedFiles() {
    return devices.filter((d) => d.source.startsWith(IMPORTED_PREFIX));
  }

  /** Shows the block when there are sounds in the list AND an imported file; keeps the choice of file while the list of files stays the same. */
  function updateMotion() {
    if (!motion) return;
    const files = importedFiles();
    motion.block.hidden = !(files.length > 0 && found.length > 0);
    if (!motion.block.hidden) ensureMotionStyle();                      // (the style sheet is asked for when the block is first shown, not before)
    const options = Array.from(motion.which.options);
    if (!(files.length === options.length && files.every((d, i) => options[i].value === d.source))) {
      const keep = motion.which.value;
      motion.which.textContent = "";
      for (const d of files) {
        const o = el("option", "", d.label);
        o.value = d.source;
        motion.which.append(o);
      }
      if (files.some((d) => d.source === keep)) motion.which.value = keep;
    }
    motion.whichRow.hidden = files.length < 2;
  }

  /** Forgets the last answer (a new search, or a lost recording): a late answer to an older request is dropped too. */
  function clearMotion() {
    if (!motion) return;
    motionGen += 1;
    matching = false;
    shownAnswer = null;
    motion.go.removeAttribute("aria-disabled");
    motion.answerBox.textContent = "";
    motion.block.hidden = true;
  }

  function motionFailure(e) {
    if (e && e.name === "ApiError" && e.status === 0) return MOTION_TEXT.noAnswer;
    if (e && e.name === "ApiError" && typeof e.message === "string" && e.message.trim()) return e.message.trim();
    console.error("GazeWake: the movement match failed", e);
    return MOTION_TEXT.unexpected;
  }

  function handOver(answer, source) {
    const taken = suggestShift({
      rid, source, shift: answer.shift_s, confidence: answer.confidence === "clear" ? "clear" : "unclear",
      resolution: finite(answer.resolution_s) ? answer.resolution_s : null, revision: Number.isInteger(answer.alignment_revision) ? answer.alignment_revision : null,
    });
    if (!taken) { say("warn", MOTION_TEXT.notTaken); return; }
    say("info", MOTION_TEXT.handed);
    if (ctx.analysis && typeof ctx.analysis.open === "function") ctx.analysis.open("alignment");
  }

  /** The shifts were saved again (by the Alignment tab, or another window) since the answer on screen was worked out: its sentence about the saved shift is not true any more, and the
   *  button would hand over a suggestion that the Alignment tab drops at once. Both are replaced by one sentence. */
  function markAnswerOld(revision) {
    const a = shownAnswer;
    if (!a || !Number.isInteger(revision) || a.revision === null || revision === a.revision) return;
    a.saved.textContent = MOTION_TEXT.outOfDate;
    a.saved.dataset.state = "old";
    if (a.button) a.button.remove();
    shownAnswer = null;
  }

  function showMotion(answer, source, sent) {
    const box = motion.answerBox;
    box.textContent = "";
    shownAnswer = null;
    if (!answer || typeof answer !== "object" || typeof answer.text !== "string" || typeof answer.confidence !== "string") {
      box.append(el("p", "cs-motion-answer", MOTION_TEXT.badAnswer));
      return;
    }
    const main = el("p", "cs-motion-answer", answer.text);
    main.dataset.state = answer.status === "suggestion" ? "ok" : "none";
    box.append(main);
    if (typeof answer.confidence_reason === "string" && answer.confidence_reason.trim() && answer.confidence_reason !== answer.text) box.append(el("p", "cs-motion-reason", answer.confidence_reason));
    box.append(el("p", "cs-motion-compared", MOTION_TEXT.compared(sent)));
    if (answer.status === "suggestion" && finite(answer.shift_s) && Math.abs(answer.shift_s) <= MAX_SHIFT) {
      const now = finite(answer.current_shift_s) ? answer.current_shift_s : 0;
      const savedLine = el("p", "cs-motion-saved", now === 0 ? MOTION_TEXT.nothingSaved : MOTION_TEXT.savedNow(now));
      box.append(savedLine);
      const show = el("button", "cs-motion-show", MOTION_TEXT.show);
      show.type = "button";
      show.addEventListener("click", () => handOver(answer, source));
      box.append(show);
      shownAnswer = { revision: Number.isInteger(answer.alignment_revision) ? answer.alignment_revision : null, saved: savedLine, button: show };
    }
    for (const note of Array.isArray(answer.notes) ? answer.notes : []) {
      if (typeof note === "string" && note && note !== MOTION_TEXT.built) box.append(el("p", "cs-note", note));            // (the line under the answer says that one already)
    }
  }

  async function runMatch() {
    if (!motion || matching || destroyed) return;
    const source = motion.which.value;
    const sounds = soundsForMatch(found);
    if (!source || !sounds.length) return;
    const mine = ++motionGen;
    matching = true;
    motion.go.setAttribute("aria-disabled", "true");                      // (not disabled: a button that is switched off while it holds the focus drops the focus to the page)
    motion.answerBox.textContent = "";
    motion.answerBox.append(el("p", "cs-motion-working", MOTION_TEXT.working));
    try {
      const answer = await ctx.api.postJson(`${base}/match`, { source, sounds });
      if (mine !== motionGen || destroyed) return;
      showMotion(answer, source, sounds.length);
    } catch (e) {
      if (mine !== motionGen || destroyed) return;
      motion.answerBox.textContent = "";
      const p = el("p", "cs-motion-answer", motionFailure(e));
      p.dataset.state = "refused";
      motion.answerBox.append(p);
    } finally {
      if (mine === motionGen) {
        matching = false;
        motion.go.removeAttribute("aria-disabled");
      }
    }
  }

  // ---------------------------------------------------------------- the calculator
  function momentText(ms) {
    return `${ctx.fmt.localMs(ms)} ${ctx.fmt.zone(ms)} (${ctx.fmt.video(ms)} into the video)`.replace(/\s+/g, " ");
  }

  function setMoment(ms, how) {
    if (!finite(ms)) return;
    const rounded = Math.round(ms * 1000) / 1000;                 // (a time worked out in floating point may be 19999.999999999996: that is 20 s)
    moment = { ms: rounded, how };
    momentOut.value = momentText(rounded);
    recalc();
  }

  function whoText() {
    const d = devices.find((x) => x.source === deviceSelect.value);
    return d ? d.label : "the other device";
  }

  /** The sentence under the number. The same words are not written again (a screen reader that watches this line would read them again). */
  function setSentence(text, state) {
    if (sentence.textContent !== text) sentence.textContent = text;
    sentence.dataset.state = state;
  }

  /**
   * Works the number out again. `typing` is true while a time is being typed (an "input" event, or the time box still has the focus): a text that could still become a time
   * ("1", "10:", "10:04:1") is then met with a friendly "keep typing", not with the complaint that it is not a time; the complaint comes when the box is left or Enter is pressed
   * (the "change" event), or at once when the text can no longer become a time ("abc", "25", "10:04:60").
   */
  function recalc(typing = document.activeElement === timeInput) {
    lastCopy = "";
    shiftOut.value = "";
    copyButton.disabled = true;
    savedLine.hidden = true;
    zoneLine.hidden = true;
    const typed = timeInput.value.trim();
    if (!moment) return setSentence(TEXT.needBoth, "idle");
    const dev = parseClockTime(timeInput.value);
    if ("message" in dev) {
      if (typed === "") return setSentence(TEXT.needBoth, "idle");
      if (typing && couldBecomeClockTime(typed)) return setSentence(TEXT.keepTyping, "idle");
      return setSentence(dev.message, "error");
    }
    const utc = zoneSelect.value === "utc";
    const video = utc ? utcClockMs(ctx.session.t0_ns, moment.ms) : clockOfDayMs(ctx.fmt.localMs(moment.ms));
    if (video === null) return setSentence(TEXT.needBoth, "idle");
    const seconds = shiftBetween(video, dev.ms);
    if (Math.abs(seconds) > MAX_SHIFT) return setSentence(TEXT.tooFar(seconds), "error");
    lastCopy = String(seconds);
    shiftOut.value = lastCopy;
    copyButton.disabled = false;
    setSentence(shiftSentence(seconds, whoText()), "ok");
    zoneLine.hidden = !utc;
    zoneLine.textContent = utc ? TEXT.zoneNote(ctx.fmt.tz) : "";
    const key = deviceSelect.value;
    if (key && Object.prototype.hasOwnProperty.call(saved, key)) {
      savedLine.hidden = false;
      savedLine.textContent = `Saved now for this device: ${fmtShift(saved[key])}. The number above is the whole shift, so it replaces the saved one; it is not added to it.`;
    }
  }

  function takeDevices(doc) {
    const list_ = doc && Array.isArray(doc.sources) ? doc.sources.filter((s) => s && typeof s.source === "string" && typeof s.label === "string") : [];
    saved = doc && doc.offsets_s && typeof doc.offsets_s === "object" ? { ...doc.offsets_s } : {};
    const keep = deviceSelect.value;
    devices = list_.map((s) => ({ source: s.source, label: s.label }));
    deviceSelect.textContent = "";
    const none = el("option", "", TEXT.deviceAny);
    none.value = "";
    deviceSelect.append(none);
    for (const d of devices) {
      const o = el("option", "", d.label);
      o.value = d.source;
      deviceSelect.append(o);
    }
    deviceSelect.value = devices.some((d) => d.source === keep) ? keep : "";
    deviceRow.hidden = devices.length === 0;
    recalc();
    updateMotion();
    markAnswerOld(doc && Number.isInteger(doc.revision) ? doc.revision : null);
  }

  async function loadDevices() {
    try {
      const doc = await ctx.api.getJson(`api/rec/${rid}/alignment`);
      if (!destroyed) takeDevices(doc);
    } catch (e) { /* the list of devices is a convenience: without it the calculator still works */ }
  }

  async function copyNumber() {
    if (!lastCopy) return;
    try {
      await navigator.clipboard.writeText(lastCopy);
      say("info", TEXT.copied(lastCopy));
    } catch (e) {
      say("warn", TEXT.copyFailed);
      shiftOut.focus({ preventScroll: true });
      shiftOut.select();
    }
  }

  // ---------------------------------------------------------------- wiring
  startButton.addEventListener("click", () => { run().catch((e) => { console.error(e); showRunning(false); setStatus(TEXT.unexpected); }); });
  cancelButton.addEventListener("click", () => cancel(TEXT.stopped));
  useScreen.addEventListener("click", () => {
    const frame = ctx.scene && typeof ctx.scene.frameMs === "function" ? ctx.scene.frameMs() : null;
    setMoment(finite(frame) ? frame : ctx.clock.t, "screen");
  });
  timeInput.addEventListener("input", () => recalc(true));
  timeInput.addEventListener("change", () => recalc(false));           // (the box was left, or Enter was pressed: say now what is wrong with it)
  timeInput.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || ev.ctrlKey || ev.altKey || ev.metaKey || ev.shiftKey) return;
    // The first Escape leaves the box (the focus goes to the tab, still inside the drawer); the next Escape closes the drawer, as in the Alignment tab.
    ev.preventDefault();
    const tab = host.getAttribute("aria-labelledby") ? document.getElementById(host.getAttribute("aria-labelledby")) : null;
    if (tab) tab.focus({ preventScroll: true });
    else { root.tabIndex = -1; root.focus({ preventScroll: true }); }
  });
  deviceSelect.addEventListener("change", () => recalc());
  zoneSelect.addEventListener("change", () => recalc());
  copyButton.addEventListener("click", copyNumber);
  openAlign.addEventListener("click", () => { if (ctx.analysis && typeof ctx.analysis.open === "function") ctx.analysis.open("alignment"); });
  if (motion) motion.go.addEventListener("click", () => { runMatch().catch((e) => { console.error(e); matching = false; motion.go.removeAttribute("aria-disabled"); }); });
  const onSelection = () => updateSelectionOption();
  if (ctx.selection && ctx.selection.on) ctx.selection.on(onSelection);
  updateSelectionOption();
  loadDevices();

  return handle({
    resize() {},
    onShow() { updateSelectionOption(); openAlign.hidden = !ctx.analysis; loadDevices(); },
    onHide() { cancel(TEXT.stoppedHidden); if (matching) clearMotion(); },
    destroy() {
      destroyed = true;
      generation += 1;
      motionGen += 1;
      running = false;
      found = [];
      foundMeta = null;
      if (ctx.selection && ctx.selection.off) ctx.selection.off(onSelection);
      root.remove();
    },
    state: () => ({
      available: true, running, found: found.map((c) => ({ ...c })), moment: moment ? { ...moment } : null, status: status.textContent, copy: lastCopy,
      device: deviceSelect.value, sentence: sentence.textContent,
    }),
  });
}
