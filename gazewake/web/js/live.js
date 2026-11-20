// The "Live" tab of the analysis drawer (docs/FEATURES_SPEC.md, Live; an OPTIONAL feature that is off unless the owner switches it on): shows the values that sources send to GazeWake while
// it runs, as small charts drawn by hand, keeps them in files on this PC when a recording is started, and lists the recorded sessions with what is needed to look at one next to a recording.
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state() }
//   options (the self-test only): pollMs (default: the server's poll_interval_ms, which is 250: four times a second), statusMs (default 1000), timers {set(fn, ms) -> id, clear(id)} (default setTimeout
//   and clearTimeout), now() (default performance.now), maxCatchUp (how many answers in a row are asked for without a wait while more is waiting, default 20)
//
// WHAT THE TAB SHOWS (top to bottom)
//   Banner      one sentence, ALWAYS there while any source is listed, never to be closed: the sources are made-up or not yet tested with a real device (kind "simulated" with status "synthetic"
//               is "Made-up data"; every other source is "Unverified", whatever else the server says: this page has no way to show a source as checked).
//   Sources     one card per source in live.json: its state in the server's words, the measured rate, the time since the last value, counts, a Start and a Stop button, the channels of the
//               chart (up to eight at a time), the chart (one strip per channel, one scale each), a table of the latest values (the text version of the chart) and the way the source connects.
//               A hole in a stream is a BREAK in the line: a missing value, a gap that the server reports, a spacing of more than 2.5 times the usual one, and values this page did not get
//               (dropped_before, a new run) are never joined by a line. A reported gap also gets a marker of at least three pixels with dashed edges, so it can be seen in a five-minute window.
//   Record      a label (a participant code, never a name), the sources to record, Start and Stop, then what the server says: elapsed time, bytes saved, free disk, and its plain sentence when
//               space runs low or a write fails.
//   Sessions    the recorded sessions on this PC, newest first (also an interrupted one, with a Rebuild button) and what is needed to look at a session next to a recording.
// WHAT THE TAB NEVER DOES. No claim that a source works with any device or that a time is right. No request of its own (api.js only), no storage of the browser, no markup made from text
// (textContent and values only), no reading of a pixel. It polls only while it is the tab on the screen: onHide, destroy and a hidden page all stop it. It sends nothing to a device: a source
// is started and stopped by its id; hosts, ports and paths never come from this page and never reach it.
//
// THE SERVER. gazewake/api_live.py is the truth (its head lists every route); every address and every reader of an answer is in the first part of this file (PATHS, read*), the ONE place
// to change when the server differs. These are the shapes this tab reads and writes (the shapes of gazewake/live_hub.py build_status and gazewake/live_recorder.py are inside them):
//   GET  api/live/status        { config: {state: "missing"|"empty"|"invalid"|"ok", text, problems: [sentence]}, banner: sentence|null, t0_ns, now_ms, sources: [source], recording: recording|null,
//                                 last_session: id|null, limits: {poll_interval_ms, flag_bits: {repaired, duplicate, late, nonfinite}, label_max, shift_limit_s, ...} }
//   source                      { id, kind, label, kind_info: {kind, title, simulated, verification: {status: "synthetic"|"unverified", verified, text}, network}, channels: [{id, label, unit}],
//                                 rate_hz|null, stall_s, state, state_text, running, run, attempt, problem, last_error, retry_in_s|null, silence_s|null, measured_hz|null, time_basis,
//                                 counters: {rows, repaired, duplicate, late, nonfinite, rejected, gaps, missing}, next_seq, gaps_next_seq, capacity, in_recording }
//   recording                   { id, state: "recording"|"halted", label, problem|null, started_ms, elapsed_s, bytes_saved, bytes_waiting, free_mb, rows_not_saved, streams: {id: {rows, gaps, ...}}, sources: [id] }
//   POST api/live/poll          body { streams: {id: {run: n|null, cursor: n, gaps: n}}, max: 1..2000 }   (only sources that run or have values this page has not read; cursor = `next` of the last answer)
//                               -> { now_ms, recording: recording|null, streams: {id: {run, seq0, next, n, dropped_before, reset, t_ms: [n numbers], flags: [n bit sets], v: [[n numbers or null] per channel],
//                                      gaps: {seq0, next, dropped_before, reset, items: [{kind, t0_ms, t1_ms, missing|null, text}]}, source: source, verification}} }
//                               t_ms, t0_ms, t1_ms and now_ms are milliseconds on ONE clock (since t0_ns of the status): the page only subtracts them. A row with the flag "duplicate" or "late" is in
//                               the answer but is never drawn (it is not in the file for the viewer either); a value of null is no number (the line is cut there).
//   POST api/live/reload        body {} -> the status (live.json read again; 409 while a source or a recording runs)
//   POST api/live/sources/<id>/start and .../stop            body {} -> { source }
//   POST api/live/record/start  body { label, sources: [id] } -> { recording };      POST api/live/record/stop  body {} -> { session: summary, replay }
//   GET  api/live/sessions      { sessions: [summary], total, notes: [sentence] }       GET api/live/sessions/<id> -> { session, replay }        POST api/live/sessions/<id>/rebuild -> { session, replay, warnings }
//   summary (live_recorder.summary): { id, state: "recording"|"closed"|"interrupted"|"damaged", label, started_ms, started_utc, duration_s, stopped_text, problem, maybe_running, contains_simulated,
//                                 all_simulated, signals_state, gap_count, notes: [sentence], streams: [{id, kind, title, label, stem, simulated, verification: {status, text}, rows, exported_rows, gaps, parts, notes}] }
//   replay                      { ready, sources: [{source, label, parts, rows, files: [{name, group}]}], shift_limit_s, how: sentence, notes: [sentence] }: names only, never a path
// A refusal is 400, 409 or 412 with {error, code}; the sentence is shown as it is. 404 and 403 mean "this page is out of date" (api.js).
import { isStale, STALE_TEXT } from "./api.js";
import { shortcutKey } from "./keys.js";

export const FEATURE = "live";
export const POLL_MS = 250;                           // four times a second
export const STATUS_MS = 1000;
export const POLL_MAX = 2000;                         // gazewake/live.py POLL_MAX: the most values of one source in one answer
export const MAX_SOURCES = 8;
export const MAX_CHANNELS = 60;
export const MAX_STRIPS = 8;                          // charts of one source at a time (one colour each, the eight of the viewer's palette)
export const DEFAULT_STRIPS = 4;
export const MAX_CELLS = 600000;                      // values (points x channels) held per source: about 2.4 MB as 32-bit numbers
export const MAX_POINTS = 60000;                      // points held per source (five minutes at 200 values a second)
export const MIN_POINTS = 256;
export const GAP_FACTOR = 2.5;                        // a spacing above this many usual spacings is a hole (the same rule as the viewer's lines and the server's gaps)
export const GAP_EPS_MS = 1e-4;                       // a gap starts at the time of the last value before it (the same number, up to rounding)
export const WINDOWS = [{ ms: 30000, label: "30 seconds" }, { ms: 60000, label: "60 seconds" }, { ms: 300000, label: "5 minutes" }];
export const STYLE_URL = new URL("../css/live.css", import.meta.url).href;
const SOURCE_ID = /^[a-z][a-z0-9_]{0,23}$/;
const SESSION_ID = /^[0-9]{8}-[0-9]{6}(?:-[0-9]{1,2})?$/;
const STATES = ["idle", "connecting", "connected", "receiving", "stalled", "reconnecting", "stopping", "stopped", "failed"];
const GAP_KINDS = ["disconnect", "restart", "stall", "seq_gap", "time_gap"];
export const FLAG_DUPLICATE = 2;                      // the bits of gazewake/live.py (the status says them as limits.flag_bits): a repeated or late row is never drawn
export const FLAG_LATE = 4;
const SESSION_STATES = ["recording", "closed", "interrupted", "damaged"];
export const POLL_GONE_AFTER = 3;                    // polls in a row without any answer before the page says that GazeWake does not answer
const CONFIG_STATES = ["missing", "empty", "invalid", "ok"];

// ---------------------------------------------------------------- the addresses (the server's names; nothing else in this file spells an address)

export const PATHS = {
  status: "api/live/status",
  poll: "api/live/poll",
  start: (id) => `api/live/sources/${id}/start`,
  stop: (id) => `api/live/sources/${id}/stop`,
  recordStart: "api/live/record/start",
  recordStop: "api/live/record/stop",
  sessions: "api/live/sessions",
  session: (id) => `api/live/sessions/${id}`,
  rebuild: (id) => `api/live/sessions/${id}/rebuild`,
  reload: "api/live/reload",
};

// ---------------------------------------------------------------- the words

const BANNER = "Some sources here are made-up or not yet tested with a real device. Timing and values may be wrong. Do not rely on them for a real study until the owner has checked them.";
const UNVERIFIED = "Not yet tested with a real device. Timing and values may be wrong.";
const MADE_UP = "Made-up data from GazeWake's own test generator. It stands for no real device.";
export const FALLBACK_TEXT = { banner: BANNER, unverified: UNVERIFIED, madeUp: MADE_UP };      // (the sentences the page uses when the server sent none)
export const STATE_FALLBACK = {
  idle: "Not started.", connecting: "Connecting to the source.", connected: "Connected. No values have arrived yet.", receiving: "Receiving values.",
  stalled: "Connected, but no values have arrived for a while.", reconnecting: "The connection is down. GazeWake tries again after a short wait.", stopping: "Stopping.",
  stopped: "Stopped.", failed: "This source could not be started, or it can no longer go on.",
};
export const GAP_WORDS = { disconnect: "connection lost", restart: "source restarted", stall: "no values for a while", seq_gap: "numbered values skipped", time_gap: "values late or missing" };
export const BASIS_TEXT = {
  arrival: "Times are the PC clock when each batch of values arrived. Values that came in the same batch are placed one step apart before that moment, by the rate set in live.json.",
  device_mapped: "Times come from the device's own clock, mapped onto the PC clock (an estimate).",
  remote_unix: "Times are the clock of the device as it sent them.",
};
/** The sentence about where the times of a source come from: the basis the server names, and (for the arrival time) whether a rate is set. */
export function basisLine(timeBasis, rateHz) {
  if (timeBasis === "arrival" && (rateHz === null || rateHz === undefined)) return TEXT.basisNoRate;
  return BASIS_TEXT[timeBasis] || "";
}
export const TEXT = {
  unavailable: "Live input is not switched on in this GazeWake, so this tab does nothing.",
  switchedOffTitle: "Live input is switched off",
  switchedOff: "Live input is switched off in this GazeWake. The person who set up GazeWake can switch it on and start GazeWake again.",
  lead: "Shows the values that sources send to GazeWake while it runs, and keeps them in files on this PC when you record. Nothing is uploaded. How each source connects is written on its card.",
  limit: "This tab shows what GazeWake received. It does not check a sensor, and it does not line the values up with a video: the Alignment tab does that afterwards.",
  loading: "Loading ...",
  ready: "Ready.",
  working: "Working ...",
  tryAgain: "Try again",
  listFailed: (why) => `The live input could not be loaded. ${why}`,
  pollFailed: "The live values could not be read just now. GazeWake tries again by itself.",
  pollGone: "GazeWake has not answered for a while. Check that the GazeWake window is still open. If it was closed, a recording that was running is kept up to its last few seconds, and it is listed under Sessions when GazeWake is started again.",
  lastKnown: "(last answer received)",
  pollBack: "The live values are coming in again.",
  unreadable: "GazeWake sent something this page cannot read. Reload this page; if it happens again, restart GazeWake.",
  // sources
  sourcesTitle: "Sources",
  emptyTitle: "No sources listed",
  invalidTitle: "live.json could not be used",
  emptyHelp: "The person who set up GazeWake lists the sources in a file named live.json in GazeWake's own folder. When it is written, GazeWake can read it again with the button below, or it is read the next time GazeWake starts. GazeWake never changes that file.",
  reload: "Read live.json again",
  reloading: "Reading live.json ...",
  reloaded: "live.json was read again.",
  reloadFailed: (why) => `live.json could not be read again. ${why}`,
  problemsTitle: "Notes about live.json",
  windowLabel: "Show the last",
  badgeMadeUp: "Made-up data",
  badgeUnverified: "Unverified",
  start: "Start",
  stop: "Stop",
  starting: "Starting ...",
  stopping: "Stopping ...",
  channelsTitle: (n, m) => `Channels in the chart (${n} of ${m})`,
  channelsHelp: `Up to ${MAX_STRIPS} channels at a time, one strip each. All the channels are kept, so a channel that is added now shows what came in before.`,
  channelsFull: `${MAX_STRIPS} channels are shown. Take one away to add another.`,
  noChannels: "This source lists no channels, so there is nothing to draw.",
  noValues: "No values yet.",
  noValuesStrip: "no values in this stretch",
  holds: (s) => `This page holds the last ${s} of values so far.`,
  latestTitle: "Latest values",
  colChannel: "Channel",
  colValue: "Value",
  colUnit: "Unit",
  noValue: "no value",
  rateLabel: "Values per second",
  rateNone: "not measured yet",
  rateAbout: (m, r) => (r === null ? `about ${m}` : `about ${m} (the source says ${r})`),
  lastLabel: "Last value",
  lastNone: "none yet",
  lastAgo: (a) => `${a} ago`,
  receivedLabel: "Values received",
  gapsLabel: "Gaps",
  gapsNone: "none",
  gapsSome: (n, miss) => `${n === 1 ? "1 gap" : `${n} gaps`}${miss ? `, about ${miss.toLocaleString("en-US")} values missing` : ""}`,
  droppedLabel: "Not shown here",
  droppedNone: "none",
  droppedSome: (n) => `${n.toLocaleString("en-US")} values were not shown in the chart (this page was behind or hidden). That affects only the chart: a recording takes its values from the source, not from this page.`,
  gapLast: (kind, t) => `Last gap in this view: ${GAP_WORDS[kind] || "values missing"}${t ? `, about ${t}` : ""}.`,
  inRecording: "Its values are being recorded.",
  inRecordingStopped: "This source is stopped, so nothing of it is being recorded now.",
  moreTitle: "How this source connects",
  basisNoRate: "Times are the PC clock when each batch of values arrived. No rate is set in live.json, so values that came in the same batch get almost the same time. Set the rate to spread them.",
  countersLine: (c) => `Repeated: ${c.duplicate}. Late: ${c.late}. Without a number: ${c.nonfinite}. Turned away: ${c.rejected}. Times adjusted: ${c.repaired}.`,
  retryIn: (s) => `The next try is in about ${s}.`,
  sourceFailed: (why) => `This source could not be changed. ${why}`,
  // record
  recordTitle: "Record",
  recordHelp: "A recording keeps the values of the sources you tick in files in GazeWake's own folder on this PC. It is not part of the recording that is open in the viewer. Closing this page does not stop it: it stops when you press Stop recording or close GazeWake. Use a participant code as the label, never a name.",
  labelLabel: "Label (a participant code)",
  sourcesLegend: "Sources to record",
  recordNoSources: "There is no source to record.",
  notRunning: " (not running)",
  needRunning: "Start a source first. A recording keeps the values of the sources that are running.",
  recordNothingRunning: "None of the recorded sources is running, so nothing is being saved. Press Stop recording to finish.",
  recordStart: "Start recording",
  recordStop: "Stop recording",
  needSource: "Tick at least one running source first.",
  recordIdle: "Not recording.",
  recordOn: (e) => `Recording for ${e}.`,
  recordHalted: (e) => `The recording stopped itself after ${e}. Press Stop to finish it.`,
  savedLine: (b) => `Saved so far: ${b}.`,
  waitingLine: (b) => `Waiting to be written: ${b}.`,
  freeLine: (mb) => `Free space on the disk: about ${mb.toLocaleString("en-US")} MB.`,
  notSavedLine: (n) => `${n.toLocaleString("en-US")} values could not be saved.`,
  stopped: (e) => `The recording was stopped and saved. It lasted ${e}.`,
  stoppedPlain: "The recording was stopped and saved.",
  recordFailed: (why) => `The recording could not be changed. ${why}`,
  // sessions
  sessionsTitle: "Sessions",
  sessionsEmptyTitle: "No session yet",
  sessionsEmpty: "A session appears here after a recording. It stays on this PC.",
  refresh: "Check for new sessions",
  refreshing: "Looking for sessions ...",
  stateWords: { recording: "Recording now", closed: "Saved", interrupted: "Interrupted", damaged: "Cannot be read" },
  maybeState: "Maybe still recording",
  noLabel: "(no label)",
  sessionFacts: (s) => `${s.streams.length === 1 ? "1 source" : `${s.streams.length} sources`}, ${s.gapCount === 1 ? "1 gap" : `${s.gapCount} gaps`}`,
  interruptedHelp: "GazeWake or the PC stopped before this session was closed. The values that were written are kept. Rebuild makes the files for the viewer from them.",
  damagedHelp: "The summary of this session cannot be read, so it cannot be opened here.",
  maybeRunning: "This session may still be recording in another window. Rebuild it only when that is not so.",
  rebuild: "Rebuild the files",
  rebuildAnyway: "Rebuild anyway",
  rebuilding: "Rebuilding ...",
  rebuilt: "The files for the viewer were made again from the values that were written.",
  rebuildFailed: (why) => `The files could not be rebuilt. ${why}`,
  signalsNone: "No files for the viewer yet.",
  signalsFailed: "The files for the viewer could not be made. The values themselves are kept, and Rebuild can try again.",
  replayTitle: "Looking at it next to a recording",
  replayHelp: "Each source has its own file for the viewer, named as below; a long session is cut into numbered parts. Start GazeWake again with the option --signals and such a file, then move the values in time with the Alignment tab (by up to 3,600 seconds). The person who set up GazeWake knows the folder.",
  fileLine: (names, rows) => `${names}: ${rows.toLocaleString("en-US")} rows`,
  sessionBadgeMadeUp: "Made-up data",
  sessionBadgeMixed: "Includes made-up data",
  sessionBadgeUnverified: "Unverified",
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
const setText = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const setHidden = (node, hidden) => { if (node.hidden !== hidden) node.hidden = hidden; };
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

/** True when the session says that the server has the live part (a list that holds "live"). */
export function liveAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

/**
 * Whether a key press belongs to a control of this tab (it stops there and never reaches the player or the annotation row): the arrow keys, Home, End, Page Up and Down, Delete, the digits
 * and the one-letter shortcuts of the player (A, G, S) while the focus is in a field, a list or a tick box. On a BUTTON nothing is taken. A key with Ctrl, Alt or Meta is the browser's.
 */
export function ownsKey(ev) {
  if (!ev || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return false;
  const target = ev.target;
  if (!target || typeof target.closest !== "function" || !target.closest("input, select, textarea")) return false;
  if (/^(?:Arrow(?:Left|Right|Up|Down)|Home|End|PageUp|PageDown|Delete|[0-9])$/.test(ev.key)) return true;
  const letter = shortcutKey(ev);
  return letter === "a" || letter === "g" || letter === "s";
}

// ---------------------------------------------------------------- numbers and times as words

/** A value for a person: five significant digits at most, no trailing zeros; "no value" for anything that is not a finite number. */
export function formatValue(x) {
  if (typeof x !== "number" || !Number.isFinite(x)) return TEXT.noValue;
  if (x === 0) return "0";
  const a = Math.abs(x);
  if (Number.isInteger(x) && a < 1e6) return String(x);                                // a whole number is written whole (a counter, a beat count)
  if (a >= 1e6 || a < 1e-4) return x.toExponential(2).replace("e+", "e");
  return String(Number(x.toPrecision(5)));
}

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

/** "0.4 s", "12 s", "3 min": the age of a value. */
export function formatAge(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  if (s < 10) return `${s.toFixed(1)} s`;
  if (s < 120) return `${Math.round(s)} s`;
  return `${Math.round(s / 60)} min`;
}

/** "2026-11-15T10:21:00Z" -> "2026-11-15 10:21:00 UTC". */
export function whenText(iso) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}(?::\d{2})?)/.exec(str(iso));
  return m ? `${m[1]} ${m[2]} UTC` : "";
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const channelName = (c) => (c.unit ? `${c.label} (${c.unit})` : c.label);

// ---------------------------------------------------------------- the readers of the server's answers

/** The badge of a source: "made-up" only for the kind "simulated" with the status "synthetic"; EVERYTHING else is "unverified" (a flag "verified" is never read). */
export function badgeOf(kind, status) {
  return kind === "simulated" && status === "synthetic" ? "made-up" : "unverified";
}

function readCounters(c) {
  const o = isObj(c) ? c : {};
  const out = {};
  for (const k of ["rows", "repaired", "duplicate", "late", "nonfinite", "rejected", "gaps", "missing"]) out[k] = nat(o[k]) ?? 0;
  return out;
}

function readChannels(list) {
  const out = [];
  for (const c of (Array.isArray(list) ? list : []).slice(0, MAX_CHANNELS)) {
    const i = out.length;
    if (typeof c === "string") out.push({ id: `c${i + 1}`, label: str(c, 80) || `Channel ${i + 1}`, unit: "" });
    else if (isObj(c)) out.push({ id: str(c.id, 20) || `c${i + 1}`, label: str(c.label, 80) || `Channel ${i + 1}`, unit: str(c.unit, 24) });
  }
  return out;
}

/** One source as the page uses it, or null when it has no usable id. */
export function readSource(o) {
  if (!isObj(o)) return null;
  const id = str(o.id, 40) || str(o.sid, 40);
  if (!SOURCE_ID.test(id)) return null;
  const kind = str(o.kind, 24);
  const info = isObj(o.kind_info) ? o.kind_info : {};
  const ver = isObj(info.verification) ? info.verification : isObj(o.verification) ? o.verification : {};
  const badge = badgeOf(kind, ver.status);
  const state = STATES.includes(o.state) ? o.state : "idle";
  return {
    id, kind, label: str(o.label, 80) || id, title: str(info.title, 120), network: str(info.network, 400), badge,
    verificationText: ver.status === (badge === "made-up" ? "synthetic" : "unverified") && str(ver.text, 300) ? str(ver.text, 300) : badge === "made-up" ? MADE_UP : UNVERIFIED,       // (a text that does not fit the badge is the page's own)
    channels: readChannels(o.channels), rateHz: num(o.rate_hz) !== null && o.rate_hz > 0 ? o.rate_hz : null, stallS: num(o.stall_s),
    state, stateText: str(o.state_text, 300) || STATE_FALLBACK[state], running: o.running === true, run: nat(o.run), attempt: nat(o.attempt) ?? 0,
    problem: str(o.problem, 40) || null, lastError: str(o.last_error, 300) || null, retryInS: num(o.retry_in_s), silenceS: num(o.silence_s), measuredHz: num(o.measured_hz),
    timeBasis: str(o.time_basis, 20), counters: readCounters(o.counters), nextSeq: nat(o.next_seq) ?? 0, gapsNextSeq: nat(o.gaps_next_seq) ?? 0, capacity: nat(o.capacity),
    inRecording: o.in_recording === true,
  };
}

export function readSources(list) {
  const out = [];
  const seen = new Set();
  for (const o of Array.isArray(list) ? list : []) {
    const s = readSource(o);
    if (s && !seen.has(s.id) && out.length < MAX_SOURCES) { seen.add(s.id); out.push(s); }
  }
  return out;
}

/** The recording of the server: null when nothing is recorded. `halted`: the recorder stopped itself (the sentence is in `problem`). */
export function readRecording(d) {
  if (!isObj(d)) return null;
  const state = str(d.state, 20);
  const active = d.active === true || (d.active === undefined && (state === "recording" || state === "halted"));
  if (!active) return null;
  const streams = {};
  if (isObj(d.streams)) for (const [id, s] of Object.entries(d.streams)) if (SOURCE_ID.test(id) && isObj(s)) streams[id] = { rows: nat(s.rows) ?? 0, gaps: nat(s.gaps) ?? 0, rowsNotSaved: nat(s.rows_not_saved) ?? 0 };
  return {
    id: str(d.id, 40), halted: state === "halted", label: str(d.label, 80), problem: str(d.problem, 400) || null, startedMs: num(d.started_ms), elapsedS: num(d.elapsed_s) ?? 0,
    bytesSaved: nat(d.bytes_saved) ?? 0, bytesWaiting: nat(d.bytes_waiting) ?? 0, freeMb: num(d.free_mb), rowsNotSaved: nat(d.rows_not_saved) ?? 0, streams,
    sources: (Array.isArray(d.sources) ? d.sources : []).filter((x) => typeof x === "string" && SOURCE_ID.test(x)).slice(0, MAX_SOURCES),
  };
}

/** The answer of the status route (or the pieces of a poll answer that look like it). */
export function readStatus(d) {
  if (!isObj(d)) return null;
  const config = isObj(d.config) ? d.config : {};
  const sources = readSources(d.sources);
  const cstate = CONFIG_STATES.includes(config.state) ? config.state : sources.length ? "ok" : "missing";
  const limits = isObj(d.limits) ? d.limits : {};
  const bits = isObj(limits.flag_bits) ? limits.flag_bits : {};
  return {
    enabled: d.enabled !== false, nowMs: num(d.now_ms), t0: typeof d.t0_ns === "string" && /^[0-9]{1,20}$/.test(d.t0_ns) ? d.t0_ns : null, banner: str(d.banner, 500) || null, notes: (Array.isArray(d.notes) ? d.notes : []).filter((s) => typeof s === "string" && s).slice(0, 10),
    pollMs: Number.isInteger(limits.poll_interval_ms) && limits.poll_interval_ms >= 100 && limits.poll_interval_ms <= 5000 ? limits.poll_interval_ms : null,
    excludedBits: (Number.isInteger(bits.duplicate) ? bits.duplicate : FLAG_DUPLICATE) | (Number.isInteger(bits.late) ? bits.late : FLAG_LATE), lastSession: str(d.last_session, 40) || null,
    config: { state: cstate, text: str(config.text, 600), problems: (Array.isArray(config.problems) ? config.problems : []).filter((s) => typeof s === "string" && s).slice(0, 20).map((s) => s.slice(0, 400)) },
    sources, hasSources: Array.isArray(d.sources), recording: readRecording(d.recording), hasRecording: d.recording !== undefined,
  };
}

function readGap(g) {
  if (!isObj(g)) return null;
  const t0 = num(g.t0_ms);
  if (t0 === null) return null;
  const t1 = g.t1_ms === null || g.t1_ms === undefined ? null : num(g.t1_ms);
  if (g.t1_ms !== null && g.t1_ms !== undefined && t1 === null) return null;
  const kind = GAP_KINDS.includes(g.kind) ? g.kind : "time_gap";
  return { t0, t1, kind, missing: nat(g.missing), text: str(g.text, 300) };
}

/** The gaps of one answer: {items, next, dropped, reset}. */
export function readGapBlock(o) {
  const b = isObj(o) ? o : {};
  const items = [];
  for (const g of Array.isArray(b.items) ? b.items : []) { const r = readGap(g); if (r) items.push(r); }
  return { items, next: nat(b.next), dropped: nat(b.dropped_before) ?? 0, reset: b.reset === true };
}

/** The values and gaps of one source in a poll answer, or null when they cannot be read (wrong shape or length: nothing of them is used). */
export function readStream(o, nChannels) {
  if (!isObj(o) || !Array.isArray(o.t_ms) || !Array.isArray(o.v)) return null;
  const n = o.t_ms.length;
  if (n > POLL_MAX || o.v.length !== nChannels) return null;
  for (const col of o.v) if (!Array.isArray(col) || col.length !== n) return null;
  if (o.flags !== undefined && (!Array.isArray(o.flags) || o.flags.length !== n)) return null;
  const seq0 = nat(o.seq0);
  if (seq0 === null) return null;
  const gaps = readGapBlock(o.gaps);
  return {
    run: nat(o.run), seq0, next: Math.max(seq0 + n, nat(o.next) ?? 0), n, t: o.t_ms, cols: o.v, flags: Array.isArray(o.flags) ? o.flags : null,
    dropped: nat(o.dropped_before) ?? 0, reset: o.reset === true, gaps: gaps.items, gapsNext: gaps.next, gapsDropped: gaps.dropped, gapsReset: gaps.reset, source: readSource(o.source),
  };
}

/** The rows of an answer that are drawn: all but the first `skip` (already read) and those with a flag in `excluded` (a repeated or late row: it is not in the file for the viewer either). */
export function drawableRows(s, skip = 0, excluded = FLAG_DUPLICATE | FLAG_LATE) {
  const keep = [];
  for (let i = skip; i < s.n; i++) if (!(s.flags && ((Number.isInteger(s.flags[i]) ? s.flags[i] : 0) & excluded))) keep.push(i);
  if (!skip && keep.length === s.n) return { t: s.t, cols: s.cols, flagged: 0 };
  return { t: keep.map((i) => s.t[i]), cols: s.cols.map((col) => keep.map((i) => col[i])), flagged: s.n - skip - keep.length };
}

export function readSession(o) {
  if (!isObj(o)) return null;
  const id = str(o.id, 40);
  if (!SESSION_ID.test(id)) return null;
  const streams = [];
  for (const s of Array.isArray(o.streams) ? o.streams : []) {
    if (!isObj(s) || !SOURCE_ID.test(str(s.id, 40))) continue;
    const ver = isObj(s.verification) ? s.verification : {};
    const kind = str(s.kind, 24);
    streams.push({
      id: str(s.id, 40), kind, title: str(s.title, 120), label: str(s.label, 80), stem: str(s.stem, 60), badge: badgeOf(kind, ver.status), rows: nat(s.rows) ?? 0, exportedRows: nat(s.exported_rows) ?? 0,
      gaps: nat(s.gaps) ?? 0, parts: nat(s.parts) ?? 0, notes: (Array.isArray(s.notes) ? s.notes : []).filter((x) => typeof x === "string" && x).slice(0, 6).map((x) => x.slice(0, 400)),
    });
  }
  return {
    id, state: SESSION_STATES.includes(o.state) ? o.state : "damaged", label: str(o.label, 80), startedUtc: str(o.started_utc, 40), durationS: num(o.duration_s), stoppedText: str(o.stopped_text, 400),
    problem: str(o.problem, 400) || null, maybeRunning: o.maybe_running === true, containsSimulated: o.contains_simulated === true, allSimulated: o.all_simulated === true,
    signalsState: ["none", "ready", "failed"].includes(o.signals_state) ? o.signals_state : "none", gapCount: nat(o.gap_count) ?? 0,
    notes: (Array.isArray(o.notes) ? o.notes : []).filter((x) => typeof x === "string" && x).slice(0, 10).map((x) => x.slice(0, 400)), streams: streams.slice(0, MAX_SOURCES),
  };
}

export function readSessions(d) {
  const list = Array.isArray(d) ? d : isObj(d) && Array.isArray(d.sessions) ? d.sessions : [];
  const out = [];
  for (const o of list) { const s = readSession(o); if (s && out.length < 200) out.push(s); }
  return { sessions: out, notes: isObj(d) && Array.isArray(d.notes) ? d.notes.filter((x) => typeof x === "string" && x).slice(0, 10) : [] };
}

/** The replay information of the server: sentences and the names of the files, never a path. */
export function readReplay(d) {
  const o = isObj(d) ? d : {};
  const sources = [];
  for (const x of Array.isArray(o.sources) ? o.sources : []) {
    if (!isObj(x)) continue;
    const files = (Array.isArray(x.files) ? x.files : []).filter((f) => isObj(f) && typeof f.name === "string" && f.name).slice(0, 999).map((f) => ({ name: str(f.name, 80), group: str(f.group, 120) }));
    sources.push({ source: str(x.source, 40), label: str(x.label, 80), parts: nat(x.parts) ?? 0, rows: nat(x.rows) ?? 0, files });
  }
  return { ready: o.ready === true, how: str(o.how, 600), shiftLimitS: nat(o.shift_limit_s), notes: (Array.isArray(o.notes) ? o.notes : []).filter((x) => typeof x === "string" && x).slice(0, 5).map((x) => x.slice(0, 400)), sources: sources.slice(0, MAX_SOURCES) };
}

/** The names of the files for the viewer that a stream of a session has: "<stem>.csv", or "<stem>_p001.csv" ... when it was cut into parts. */
export function viewerFiles(stream) {
  if (!stream.stem || stream.exportedRows <= 0) return [];
  if (stream.parts <= 1) return [`${stream.stem}.csv`];
  return Array.from({ length: Math.min(stream.parts, 999) }, (_, i) => `${stream.stem}_p${String(i + 1).padStart(3, "0")}.csv`);
}

// ---------------------------------------------------------------- the values this page holds (one store per source)

/**
 * A ring of the newest values of one source: times (64-bit), values (32-bit, NaN for no value), a mark "a break comes before this point" for what only the page knows (values it did not
 * get, a new run), the last finite value of every channel (64-bit, for the table) and the gaps the server reported. It holds at most MAX_CELLS values and MAX_POINTS points, so a chart of
 * any length of session takes the same room. THE LINES ARE NOT DECIDED HERE: chartModel() works them out from what is held, every time a chart is drawn.
 */
export class StreamStore {
  constructor(nChannels, { maxCells = MAX_CELLS, maxPoints = MAX_POINTS } = {}) {
    this.n = Math.max(1, Math.min(MAX_CHANNELS, Math.floor(nChannels) || 1));
    this.cap = Math.max(MIN_POINTS, Math.min(maxPoints, Math.floor(maxCells / this.n)));
    this.t = new Float64Array(this.cap);
    this.v = new Float32Array(this.cap * this.n);
    this.brk = new Uint8Array(this.cap);
    this.clear();
    this.total = 0;                 // values ever added (clear() keeps it)
  }

  clear() {
    this.head = 0;
    this.size = 0;
    this.last = new Array(this.n).fill(null);
    this.lastT = null;
    this.gaps = [];
    this.gapKeys = new Set();
    this.pendingBreak = true;
    this.oddTimes = 0;
  }

  /** The next value starts a new stretch: a line is never drawn from the one before it. */
  markBreak() { this.pendingBreak = true; }

  /** Adds `n` rows: t[i] a time in milliseconds, cols[c][i] a number or null. A time that is not a finite number is skipped; a time that is not later than the one before starts a new stretch. -> rows added. */
  append(t, cols) {
    let added = 0;
    const n = t.length;
    for (let i = 0; i < n; i++) {
      const ti = t[i];
      if (typeof ti !== "number" || !Number.isFinite(ti)) continue;
      let b = this.pendingBreak ? 1 : 0;
      if (this.lastT !== null && ti <= this.lastT) { b = 1; this.oddTimes++; }
      const slot = (this.head + this.size) % this.cap;
      if (this.size === this.cap) this.head = (this.head + 1) % this.cap;
      else this.size++;
      this.t[slot] = ti;
      this.brk[slot] = b;
      this.pendingBreak = false;
      const base = slot * this.n;
      for (let c = 0; c < this.n; c++) {
        const x = cols[c][i];
        const ok = typeof x === "number" && Number.isFinite(x);
        this.v[base + c] = ok ? x : NaN;
        if (ok) this.last[c] = x;
      }
      this.lastT = ti;
      added++;
    }
    this.total += added;
    if (this.size) this.trimGaps();
    return added;
  }

  /** Adds the gaps the server reported (the same gap twice is kept once). */
  addGaps(list) {
    for (const g of list) {
      const key = `${g.kind}|${g.t0}`;
      if (this.gapKeys.has(key)) continue;
      this.gapKeys.add(key);
      this.gaps.push(g);
    }
    this.gaps.sort((a, b) => a.t0 - b.t0);
    if (this.size) this.trimGaps();
  }

  trimGaps() {
    const oldest = this.timeAt(0);
    if (!this.gaps.length || !this.gaps.some((g) => g.t1 !== null && g.t1 < oldest)) return;
    this.gaps = this.gaps.filter((g) => g.t1 === null || g.t1 >= oldest);
    this.gapKeys = new Set(this.gaps.map((g) => `${g.kind}|${g.t0}`));
  }

  slotOf(i) { return (this.head + i) % this.cap; }
  timeAt(i) { return this.t[this.slotOf(i)]; }
  valueAt(i, c) { return this.v[this.slotOf(i) * this.n + c]; }
  breakAt(i) { return this.brk[this.slotOf(i)] === 1; }
  heldCells() { return this.size * this.n; }
  bytes() { return this.t.byteLength + this.v.byteLength + this.brk.byteLength; }
  firstT() { return this.size ? this.timeAt(0) : null; }

  /** The first index whose time is >= t (size when none). */
  lowerBound(t) {
    let lo = 0, hi = this.size;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (this.timeAt(mid) < t) lo = mid + 1; else hi = mid; }
    return lo;
  }

  /** The first index whose time is > t. */
  upperBound(t) {
    let lo = 0, hi = this.size;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (this.timeAt(mid) <= t) lo = mid + 1; else hi = mid; }
    return lo;
  }

  /** The index of the value nearest to time t, or -1 when nothing is held. */
  nearest(t) {
    if (!this.size) return -1;
    const j = this.lowerBound(t);
    if (j === 0) return 0;
    if (j === this.size) return this.size - 1;
    return t - this.timeAt(j - 1) <= this.timeAt(j) - t ? j - 1 : j;
  }
}

/** The usual spacing of a series of times: the median of the positive steps (looked at every few values when there are many), or null with fewer than two values. */
export function medianStep(store, i0, i1) {
  const n = i1 - i0;
  if (n < 2) return null;
  const stride = Math.max(1, Math.floor(n / 2000));
  const d = [];
  for (let i = i0; i + 1 < i1; i += stride) { const x = store.timeAt(i + 1) - store.timeAt(i); if (x > 0) d.push(x); }
  if (!d.length) return null;
  d.sort((a, b) => a - b);
  return d[d.length >> 1];
}

// ---------------------------------------------------------------- the chart: what is drawn (pure) and how (a 2D context)

export const GEOM = { stripH: 56, axisH: 22, left: 54, right: 8, top: 15, bottom: 5, minWidth: 160, minGapPx: 3 };

export function chartGeometry(widthCss, nStrips) {
  const width = Math.max(GEOM.minWidth, Math.floor(widthCss) || GEOM.minWidth);
  const n = Math.max(0, nStrips);
  const strips = Array.from({ length: n }, (_, k) => ({ y0: k * GEOM.stripH, y1: (k + 1) * GEOM.stripH, top: k * GEOM.stripH + GEOM.top, bottom: (k + 1) * GEOM.stripH - GEOM.bottom }));
  return { width, height: n * GEOM.stripH + GEOM.axisH, x0: GEOM.left, x1: width - GEOM.right, strips, axisY: n * GEOM.stripH };
}

/**
 * What is on the chart's time axis and where its lines are cut, worked out from what the store holds: the window [tL, tR] (tR the newest time the server named, else the newest value),
 * the indices [i0, i1) of the values in it (one more on the left, so that a line enters from the edge), `cut[k]` = 1 when no line joins value i0+k to the one before it, and the gaps in
 * view. A line is cut: before the first value, where the page marked a break, where a time does not rise, where a gap that the server reported overlaps the two times, and where the
 * spacing is more than GAP_FACTOR times the usual one (the median of the spacings in view).
 */
export function chartModel(store, windowMs, nowMs) {
  const tR = Number.isFinite(nowMs) ? nowMs : store.lastT !== null ? store.lastT : 0;
  const tL = tR - windowMs;
  const i0 = Math.max(0, store.lowerBound(tL) - 1);
  const i1 = store.upperBound(tR);
  const m = Math.max(0, i1 - i0);
  const cut = new Uint8Array(m);
  const step = medianStep(store, i0, i1);
  if (m) cut[0] = 1;
  for (let k = 1; k < m; k++) {
    const i = i0 + k;
    if (store.breakAt(i)) cut[k] = 1;
    else if (step !== null && store.timeAt(i) - store.timeAt(i - 1) > GAP_FACTOR * step) cut[k] = 1;
  }
  const gaps = [];
  for (const g of store.gaps) {
    const end = g.t1 === null ? Math.max(tR, g.t0) : g.t1;
    if (end < tL || g.t0 > tR) continue;
    gaps.push({ ...g, end });
    const q = store.upperBound(g.t0 + GAP_EPS_MS);            // the first value after the gap began: no line reaches it from the one before
    if (q > i0 && q < i1 && q - 1 >= i0 && store.timeAt(q - 1) < end) cut[q - i0] = 1;
  }
  return { tL, tR, i0, i1, step, cut, gaps };
}

/** The smallest and largest finite value of channel c among the points [i0, i1), or null when there is none. */
export function valueRange(store, c, i0, i1) {
  let lo = Infinity, hi = -Infinity;
  for (let i = i0; i < i1; i++) {
    const x = store.valueAt(i, c);
    if (x === x) { if (x < lo) lo = x; if (x > hi) hi = x; }          // (NaN is the only value that differs from itself)
  }
  return lo <= hi ? [lo, hi] : null;
}

/** The scale of a strip: the range of the values with a margin, never a zero span. */
export function paddedRange(range) {
  if (!range) return null;
  let [lo, hi] = range;
  if (hi - lo < 1e-12 * Math.max(1, Math.abs(hi))) { const d = Math.max(1, Math.abs(hi) * 0.05); lo -= d; hi += d; }
  else { const pad = (hi - lo) * 0.08; lo -= pad; hi += pad; }
  return [lo, hi];
}

/**
 * The lines of one channel: a list of stretches, each {x: [...], y: [...]} in CSS pixels. A stretch ends where the model cuts or the value is missing. Dense values are reduced to the
 * first, the smallest, the largest and the last value of each pixel column, which keeps every peak; a stretch is never reduced across a cut. A stretch of one value is a dot.
 */
export function stripRuns(store, model, c, plot, range) {
  const { tL, tR, i0, i1, cut } = model;
  const runs = [];
  if (!range || !(tR > tL)) return runs;
  const [lo, hi] = range;
  const xOf = (t) => plot.x0 + ((t - tL) / (tR - tL)) * (plot.x1 - plot.x0);
  const yOf = (v) => plot.bottom - ((v - lo) / (hi - lo)) * (plot.bottom - plot.top);
  let run = null;
  let col = null;                                                // the pixel column being collected: {px, first, last, min, max, iMin, iMax}
  const flushColumn = () => {
    if (!col) return;
    const pts = [col.first];
    if (col.count > 1) {
      const a = col.iMin < col.iMax ? [col.min, col.max] : [col.max, col.min];
      for (const p of a) if (p !== pts[pts.length - 1]) pts.push(p);
      if (col.last !== pts[pts.length - 1]) pts.push(col.last);
    }
    for (const v of pts) { run.x.push(col.px); run.y.push(yOf(v)); }
    col = null;
  };
  const endRun = () => { flushColumn(); if (run && run.x.length) runs.push(run); run = null; };
  for (let i = i0; i < i1; i++) {
    const k = i - i0;
    if (cut[k]) endRun();
    const v = store.valueAt(i, c);
    if (v !== v) { endRun(); continue; }
    const t = store.timeAt(i);
    if (t < tL) { if (!(i + 1 < i1 && store.timeAt(i + 1) >= tL && !cut[k + 1])) continue; }     // a value left of the window counts only as the start of the line that enters it
    if (!run) run = { x: [], y: [] };
    const px = Math.round(xOf(t));
    if (col && col.px !== px) flushColumn();
    if (!col) col = { px, first: v, last: v, min: v, max: v, iMin: i, iMax: i, count: 1 };
    else { col.last = v; col.count++; if (v < col.min) { col.min = v; col.iMin = i; } if (v > col.max) { col.max = v; col.iMax = i; } }
  }
  endRun();
  return runs;
}

/** The ticks of the time axis: [{x, text}] for a window of `windowMs` (the right edge is "now"). */
export function timeTicks(windowMs, plot) {
  const step = windowMs <= 30000 ? 10000 : windowMs <= 60000 ? 20000 : 60000;
  const out = [];
  for (let k = 0; k * step <= windowMs; k++) {
    const x = plot.x1 - (k * step / windowMs) * (plot.x1 - plot.x0);
    out.push({ x, text: k === 0 ? "now" : step >= 60000 ? `-${k} min` : `-${(k * step) / 1000} s` });
  }
  return out;
}

const SERIES_FALLBACK = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
const THEME_FALLBACK = { surface: "#fcfcfb", ink: "#0b0b0b", ink2: "#52514e", muted: "#66655f", grid: "#e8e7e1", axis: "#c3c2b7", gapFill: "rgba(179, 38, 30, 0.14)", gapEdge: "#b3261e", guide: "rgba(0, 0, 0, 0.45)" };
export const DASHES = [[], [7, 3], [2, 3], [9, 3, 2, 3], [1, 3], [12, 4], [5, 2, 1, 2], [14, 3, 3, 3]];     // told apart without colour (the colours of the high-contrast mode are all one)

/** The colours of the chart, from the CSS variables --lv-* (light, dark and forced colours are in live.css). A system colour is turned into rgb() through a probe element. */
export function readTheme(node) {
  const cs = getComputedStyle(node);
  const probe = el("span", "lv-probe");
  probe.setAttribute("aria-hidden", "true");
  node.appendChild(probe);
  const get = (name, dflt) => {
    const raw = cs.getPropertyValue(name).trim() || dflt;
    probe.style.color = "";
    probe.style.color = raw;
    const resolved = getComputedStyle(probe).color;
    return resolved && resolved !== "rgba(0, 0, 0, 0)" ? resolved : raw;
  };
  const t = {};
  for (const [k, d] of Object.entries(THEME_FALLBACK)) t[k] = get(`--lv-${k.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}`, d);
  t.series = SERIES_FALLBACK.map((d, i) => get(`--lv-s${i + 1}`, d));
  t.forced = typeof matchMedia === "function" && matchMedia("(forced-colors: active)").matches;
  probe.remove();
  return t;
}

/**
 * Draws one chart on a 2D context `g` (a canvas context, or anything with the same few methods, which is how the checks watch the lines). One strip per channel in `strips` ([{c, label, unit,
 * slot}]), each with its own scale, a shared time axis, the gaps as markers and a guide at `hoverT`. Returns {runs: [per strip: stretches], model}. Nothing is read from the canvas.
 */
export function drawChart(g, geom, store, strips, windowMs, nowMs, theme, hoverT = null, dpr = 1) {
  const model = chartModel(store, windowMs, nowMs);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.fillStyle = theme.surface;
  g.fillRect(0, 0, geom.width, geom.height);
  g.font = "12px 'Segoe UI', system-ui, sans-serif";
  g.textBaseline = "alphabetic";
  const xOf = (t) => geom.x0 + ((t - model.tL) / (model.tR - model.tL)) * (geom.x1 - geom.x0);
  const out = [];
  strips.forEach((s, k) => {
    const sg = geom.strips[k];
    if (!sg) return;
    g.strokeStyle = theme.grid;
    g.lineWidth = 1;
    g.setLineDash([]);
    g.beginPath();
    g.moveTo(0, sg.y1 - 0.5);
    g.lineTo(geom.width, sg.y1 - 0.5);
    g.stroke();
    // the gaps the server reported: a band of at least three pixels with dashed edges (a mark that does not rely on colour)
    for (const gap of model.gaps) {
      let xa = xOf(Math.max(gap.t0, model.tL)), xb = xOf(Math.min(gap.end, model.tR));
      if (xb - xa < GEOM.minGapPx) { const mid = (xa + xb) / 2; xa = mid - GEOM.minGapPx / 2; xb = mid + GEOM.minGapPx / 2; }
      xa = Math.max(geom.x0, xa);
      xb = Math.min(geom.x1, xb);
      if (xb <= xa) continue;
      g.fillStyle = theme.gapFill;
      g.fillRect(xa, sg.top, xb - xa, sg.bottom - sg.top);
      g.strokeStyle = theme.gapEdge;
      g.lineWidth = 1;
      g.setLineDash([3, 2]);
      g.beginPath();
      g.moveTo(xa, sg.top);
      g.lineTo(xa, sg.bottom);
      g.moveTo(xb, sg.top);
      g.lineTo(xb, sg.bottom);
      g.stroke();
      g.setLineDash([]);
    }
    const range = paddedRange(valueRange(store, s.c, model.i0, model.i1));
    const box = { x0: geom.x0, x1: geom.x1, top: sg.top, bottom: sg.bottom };
    const runs = range ? stripRuns(store, model, s.c, box, range) : [];
    out.push(runs);
    g.fillStyle = theme.ink2;
    g.textAlign = "right";
    if (range) {
      g.fillText(formatValue(range[1]), geom.x0 - 5, sg.top + 9);
      g.fillText(formatValue(range[0]), geom.x0 - 5, sg.bottom);
    }
    g.save();                                                   // the line that enters from the left edge is cut at the plot, not drawn over the numbers
    g.beginPath();
    g.rect(geom.x0, sg.y0, geom.x1 - geom.x0, sg.y1 - sg.y0);
    g.clip();
    g.strokeStyle = theme.series[s.slot % theme.series.length];
    g.fillStyle = theme.series[s.slot % theme.series.length];
    g.lineWidth = 2;
    g.lineJoin = "round";
    g.setLineDash(theme.forced ? DASHES[s.slot % DASHES.length] : []);
    for (const r of runs) {
      if (r.x.length === 1) { g.fillRect(r.x[0] - 1.5, r.y[0] - 1.5, 3, 3); continue; }
      g.beginPath();
      g.moveTo(r.x[0], r.y[0]);
      for (let j = 1; j < r.x.length; j++) g.lineTo(r.x[j], r.y[j]);
      g.stroke();
    }
    g.restore();
    g.setLineDash([]);
    g.fillStyle = theme.ink;
    g.textAlign = "left";
    g.fillText(`${channelName(s)}${range ? "" : `: ${TEXT.noValuesStrip}`}`, geom.x0 + 4, sg.y0 + 11);
  });
  // the time axis
  g.strokeStyle = theme.axis;
  g.lineWidth = 1;
  g.beginPath();
  g.moveTo(geom.x0, geom.axisY + 0.5);
  g.lineTo(geom.x1, geom.axisY + 0.5);
  g.stroke();
  g.fillStyle = theme.ink2;
  g.textAlign = "center";
  for (const tk of timeTicks(windowMs, { x0: geom.x0, x1: geom.x1 })) {
    g.beginPath();
    g.moveTo(tk.x, geom.axisY);
    g.lineTo(tk.x, geom.axisY + 4);
    g.stroke();
    g.fillText(tk.text, Math.min(geom.width - 14, Math.max(geom.x0 + 8, tk.x)), geom.axisY + 16);
  }
  if (hoverT !== null && hoverT >= model.tL && hoverT <= model.tR) {
    const x = xOf(hoverT);
    g.strokeStyle = theme.guide;
    g.lineWidth = 1;
    g.setLineDash([2, 2]);
    g.beginPath();
    g.moveTo(x, 0);
    g.lineTo(x, geom.axisY);
    g.stroke();
    g.setLineDash([]);
  }
  return { runs: out, model };
}

// ---------------------------------------------------------------- the questions that go to the server

/** The body of the next poll: the sources that are running or that have values this page has not read. null when there is nothing to ask. */
export function planPoll(entries) {
  const streams = {};
  for (const e of entries) {
    const info = e.info;
    const unread = info.nextSeq > e.cursor || (!e.polled && info.nextSeq > 0);
    if (!info.running && !unread) continue;
    streams[info.id] = { run: e.run, cursor: e.polled ? e.cursor : initialCursor(info), gaps: e.polled ? e.gapCursor : 0 };
  }
  return Object.keys(streams).length ? { streams, max: POLL_MAX } : null;
}

/** Where a source that this page has never read from is first read: the last 30 seconds of what it holds (a page that opens late does not ask for the whole ring). */
export function initialCursor(info) {
  const rate = info.rateHz || 200;
  const rows = Math.min(info.capacity || Infinity, Math.ceil(rate * 30) + 1);
  return Math.max(0, info.nextSeq - rows);
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  const root = el("section", "lv-root");
  root.setAttribute("aria-label", "Live input");
  host.appendChild(root);
  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!liveAvailable(ctx.session)) {                              // the gate comes before the style sheet and before any request: a link is a request too
    root.appendChild(el("p", "lv-unavailable", TEXT.unavailable));
    return handle();
  }
  ensureStyleLink();

  const { api, bus } = ctx;
  const pollFixed = Number.isFinite(options.pollMs);
  let pollEvery = pollFixed ? options.pollMs : POLL_MS;                           // the server's poll_interval_ms is used when the self-test does not say
  const statusMs = Number.isFinite(options.statusMs) ? options.statusMs : STATUS_MS;
  const maxCatchUp = Number.isFinite(options.maxCatchUp) ? options.maxCatchUp : 20;
  const timers = options.timers || { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) };
  const now = typeof options.now === "function" ? options.now : () => performance.now();
  const uid = `lv-${Math.random().toString(36).slice(2, 8)}`;
  let destroyed = false;
  const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));
  const why = (err) => (err && err.message ? String(err.message) : "GazeWake did not answer.");

  const onKeyDown = (ev) => { if (ownsKey(ev)) ev.stopPropagation(); };
  root.addEventListener("keydown", onKeyDown);

  // =========================================================== state
  const entries = new Map();                                      // source id -> entry (see makeEntry)
  let config = { state: "missing", text: "", problems: [] };
  let serverBanner = null;
  let serverNotes = [];
  let enabled = true;
  let nowMs = null;                                               // the newest time that the server named (its clock)
  let t0 = null;                                                  // the clock base of the server's sources (decimal text): another one means that live.json was read again, by another window
  let recording = null;
  let loadState = "loading";                                      // loading | ready | failed
  let windowMs = WINDOWS[0].ms;
  let shown = false;
  let polling = false;
  let timer = null;
  let inFlight = 0;
  let failures = 0;
  let pollFailed = false;
  let pollGone = false;                                           // GazeWake gave no answer at all for POLL_GONE_AFTER polls in a row: what the page shows is the last thing it heard
  let lastStatusAt = -Infinity;
  let lastAnswerIds = new Set();                                  // the sources that the last poll answer was about (their state came with it)
  let excludedBits = FLAG_DUPLICATE | FLAG_LATE;
  const valuesMax = 100000;
  const replays = new Map();                                      // session id -> the replay information of the server
  const replayLoading = new Set();                                // sessions whose replay information is on its way
  const openSessions = new Set();                                 // sessions whose details are open (they stay open when the list is drawn again)
  let busy = false;                                               // a rebuild or a reload of live.json is on its way
  let recBusy = false;                                            // a start or a stop of the recording is on its way
  let theme = null;
  let sessions = [];
  let sessionNotes = [];
  let sessionsState = "loading";
  let hover = null;                                               // {id, t}
  const counts = { poll: 0, status: 0, sessions: 0, drawn: 0 };
  let announced = 0;
  let statusSerial = 0, sessionsSerial = 0;
  let configSig = "";
  let ticking = false;
  let frame = 0;

  // =========================================================== the skeleton
  const status = el("p", "lv-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const retry = el("button", "lv-btn", TEXT.tryAgain);
  retry.type = "button";
  retry.hidden = true;
  const banner = el("p", "lv-banner");
  banner.setAttribute("role", "note");
  banner.hidden = true;
  const statusBox = el("div", "lv-statusbox");
  const statusRow = el("div", "lv-statusrow");
  statusRow.append(status, retry);
  statusBox.append(statusRow, banner);
  const announce = el("p", "lv-sr");                              // spoken, never shown: state changes of the sources and of the recording
  announce.setAttribute("role", "status");
  announce.setAttribute("aria-live", "polite");

  const intro = el("div", "lv-section");
  intro.append(el("p", "lv-lead", TEXT.lead), el("p", "lv-caveat", TEXT.limit));

  const secS = el("section", "lv-section");
  secS.setAttribute("aria-labelledby", `${uid}-stitle`);
  const sTitle = el("h3", "lv-title", TEXT.sourcesTitle);
  sTitle.id = `${uid}-stitle`;
  const configBox = el("div", "lv-empty");
  configBox.hidden = true;
  const problemBox = el("div", "lv-problems");
  problemBox.hidden = true;
  const bReload = el("button", "lv-btn", TEXT.reload);
  bReload.type = "button";
  const reloadMessage = el("p", "lv-hint lv-reloadmessage");
  reloadMessage.setAttribute("role", "status");
  reloadMessage.setAttribute("aria-live", "polite");
  const reloadRow = el("div", "lv-actions");
  reloadRow.hidden = true;
  reloadRow.append(bReload, reloadMessage);
  const windowSelect = el("select", "lv-select");
  windowSelect.id = `${uid}-window`;
  for (const w of WINDOWS) { const o = el("option", "", w.label); o.value = String(w.ms); windowSelect.append(o); }
  const windowLabel = el("label", "lv-label", TEXT.windowLabel);
  windowLabel.htmlFor = windowSelect.id;
  const windowRow = el("div", "lv-field");
  windowRow.append(windowLabel, windowSelect);
  windowRow.hidden = true;
  const cardsBox = el("div", "lv-cards");
  secS.append(sTitle, configBox, problemBox, reloadRow, windowRow, cardsBox);

  // ---- record
  const secR = el("section", "lv-section");
  secR.setAttribute("aria-labelledby", `${uid}-rtitle`);
  const rTitle = el("h3", "lv-title", TEXT.recordTitle);
  rTitle.id = `${uid}-rtitle`;
  const labelInput = el("input", "lv-input");
  labelInput.type = "text";
  labelInput.id = `${uid}-label`;
  labelInput.maxLength = 60;
  labelInput.autocomplete = "off";
  labelInput.spellcheck = false;
  const labelLabel = el("label", "lv-label", TEXT.labelLabel);
  labelLabel.htmlFor = labelInput.id;
  const labelRow = el("div", "lv-field");
  labelRow.append(labelLabel, labelInput);
  const pickSet = el("fieldset", "lv-fieldset");
  pickSet.append(el("legend", "lv-legend", TEXT.sourcesLegend));
  const pickList = el("div", "lv-picks lv-recpicks");
  pickSet.append(pickList);
  const bRecStart = el("button", "lv-btn lv-primary", TEXT.recordStart);
  bRecStart.type = "button";
  bRecStart.setAttribute("aria-describedby", `${uid}-rhint`);                         // (why Start is off, when it is)
  const bRecStop = el("button", "lv-btn", TEXT.recordStop);
  bRecStop.type = "button";
  const recActions = el("div", "lv-actions");
  recActions.append(bRecStart, bRecStop);
  const recState = el("p", "lv-recstate");                        // (not a live region: the elapsed time changes every second; the start and the stop are spoken through `announce`)
  const recFacts = el("ul", "lv-recfacts");
  const recHint = el("p", "lv-hint lv-rechint");
  recHint.id = `${uid}-rhint`;
  const recProblem = el("p", "lv-problem");
  recProblem.setAttribute("role", "alert");
  recProblem.hidden = true;
  const recMessage = el("p", "lv-hint lv-recmessage");
  recMessage.setAttribute("role", "status");
  recMessage.setAttribute("aria-live", "polite");
  secR.append(rTitle, el("p", "lv-hint", TEXT.recordHelp), labelRow, pickSet, recHint, recActions, recState, recFacts, recProblem, recMessage);

  // ---- sessions
  const secH = el("section", "lv-section");
  secH.setAttribute("aria-labelledby", `${uid}-htitle`);
  const hTitle = el("h3", "lv-title", TEXT.sessionsTitle);
  hTitle.id = `${uid}-htitle`;
  const sessionsEmpty = el("div", "lv-empty lv-sessionsempty");
  const sessionsList = el("ul", "lv-sessions");
  const bRefresh = el("button", "lv-btn", TEXT.refresh);
  bRefresh.type = "button";
  const sessionNoteBox = el("div", "lv-servernotes");
  const sessionMessage = el("p", "lv-hint lv-sessionmessage");
  sessionMessage.setAttribute("role", "status");
  sessionMessage.setAttribute("aria-live", "polite");
  secH.append(hTitle, sessionsEmpty, sessionNoteBox, sessionsList, bRefresh, sessionMessage);

  root.append(statusBox, intro, secS, secR, secH, announce);

  // =========================================================== status line, announcements
  let retryWith = null;
  function setStatus(state, text) {
    if (destroyed) return;
    status.dataset.state = state;
    setText(status, text);
  }
  function offerRetry(kind) { retryWith = kind; retry.hidden = !kind; }
  function speak(text) {
    if (destroyed || announced > 100000) return;
    announced++;
    announce.textContent = announced % 2 ? text : `${text} `;       // (the same sentence twice in a row is still spoken)
  }
  retry.addEventListener("click", () => {
    const what = retryWith;
    offerRetry(null);
    if (what === "status") loadStatus();
    else if (what === "sessions") loadSessions();
  });

  // =========================================================== the entries (one per source)
  function makeEntry(info) {
    const e = {
      info, store: new StreamStore(Math.max(1, info.channels.length)), cursor: 0, gapCursor: 0, run: null, polled: false, received: 0, read: 0, flagged: 0, dropped: 0, charted: [], lastGap: null,
      stateSeen: null, card: null, busy: false, message: "", unreadable: 0,
    };
    for (let c = 0; c < Math.min(DEFAULT_STRIPS, info.channels.length); c++) e.charted.push(c);
    e.card = buildCard(e);
    return e;
  }

  function chartedStrips(e) {
    return e.charted.filter((c) => c < e.info.channels.length).sort((a, b) => a - b).map((c) => ({ c, label: e.info.channels[c].label, unit: e.info.channels[c].unit, slot: c }));
  }

  /** The newest status of the sources: new cards for new sources, the text of the others updated in place. */
  function applyStatus(list) {
    const ids = new Set(list.map((s) => s.id));
    for (const [id, e] of [...entries]) if (!ids.has(id)) { e.card.root.remove(); entries.delete(id); }
    for (const info of list) {
      const have = entries.get(info.id);
      if (have && have.info.channels.length === info.channels.length) {
        const before = have.info.state;
        have.info = info;
        if (before !== info.state && have.stateSeen !== null) speak(`${info.label}: ${info.stateText}`);
        have.stateSeen = info.state;
      } else {
        if (have) have.card.root.remove();
        const e = makeEntry(info);
        e.stateSeen = info.state;
        entries.set(info.id, e);
      }
    }
    const order = list.map((info) => entries.get(info.id).card.root);
    if (order.length !== cardsBox.children.length || order.some((node, i) => cardsBox.children[i] !== node)) for (const node of order) cardsBox.append(node);     // (only when the order differs: a node that is moved loses the focus)
    renderAll();
  }

  // =========================================================== the cards
  function buildCard(e) {
    const info = e.info;
    const rootEl = el("article", "lv-card");
    rootEl.dataset.source = info.id;
    const titleId = `${uid}-${info.id}-t`;
    rootEl.setAttribute("aria-labelledby", titleId);
    const head = el("div", "lv-cardhead");
    const title = el("h4", "lv-cardtitle");
    title.id = titleId;
    const badge = el("span", "lv-badge");
    head.append(title, badge);
    const kind = el("p", "lv-hint lv-kind");
    const verification = el("p", "lv-hint lv-verification");
    const stateRow = el("p", "lv-state");
    const dot = el("span", "lv-dot");
    dot.setAttribute("aria-hidden", "true");
    const stateText = el("span", "lv-statetext");
    stateRow.append(dot, stateText);
    const problem = el("p", "lv-problem");
    problem.hidden = true;
    const recorded = el("p", "lv-hint lv-inrecording", TEXT.inRecording);
    recorded.hidden = true;
    const facts = el("dl", "lv-facts");
    const rows = {};
    for (const [key, label] of [["rate", TEXT.rateLabel], ["last", TEXT.lastLabel], ["received", TEXT.receivedLabel], ["gaps", TEXT.gapsLabel], ["dropped", TEXT.droppedLabel]]) {
      const dt = el("dt", "", label);
      const dd = el("dd", "");
      facts.append(dt, dd);
      rows[key] = dd;
    }
    const bStart = el("button", "lv-btn lv-primary", TEXT.start);
    bStart.type = "button";
    const bStop = el("button", "lv-btn", TEXT.stop);
    bStop.type = "button";
    const actions = el("div", "lv-actions");
    actions.append(bStart, bStop);
    const message = el("p", "lv-hint lv-cardmessage");
    message.setAttribute("role", "status");
    message.setAttribute("aria-live", "polite");

    const picker = el("details", "lv-picker");
    const pickerSummary = el("summary", "");
    const pickerBody = el("div", "lv-pickerbody");
    const pickerHelp = el("p", "lv-hint", TEXT.channelsHelp);
    const pickerList = el("div", "lv-picks");
    const pickerFull = el("p", "lv-hint lv-pickfull", TEXT.channelsFull);
    pickerFull.hidden = true;
    pickerBody.append(pickerHelp, pickerList, pickerFull);
    picker.append(pickerSummary, pickerBody);
    const boxes = [];
    info.channels.forEach((c, i) => {
      const wrap = el("label", "lv-choice");
      const box = el("input");
      box.type = "checkbox";
      box.checked = e.charted.includes(i);
      box.addEventListener("change", () => {
        if (box.checked) { if (e.charted.length >= MAX_STRIPS) { box.checked = false; return; } if (!e.charted.includes(i)) e.charted.push(i); }
        else e.charted = e.charted.filter((x) => x !== i);
        renderPicker(e);
        drawCard(e);
        renderLatest(e);
      });
      wrap.append(box, el("span", "", channelName(c)));
      pickerList.append(wrap);
      boxes.push(box);
    });
    picker.hidden = info.channels.length < 2;

    const chartBox = el("div", "lv-chartbox");
    const canvas = el("canvas", "lv-canvas");
    canvas.setAttribute("role", "img");
    const readout = el("p", "lv-readout");
    readout.setAttribute("aria-hidden", "true");
    const chartNote = el("p", "lv-hint lv-chartnote");
    const gapNote = el("p", "lv-hint lv-gapnote");
    chartBox.append(canvas, readout, chartNote, gapNote);

    const latest = el("table", "lv-latest");
    latest.append(el("caption", "lv-caption", TEXT.latestTitle));
    const lhead = el("thead");
    const lrow = el("tr");
    for (const h of [TEXT.colChannel, TEXT.colValue, TEXT.colUnit]) { const th = el("th", "", h); th.scope = "col"; lrow.append(th); }
    lhead.append(lrow);
    const lbody = el("tbody");
    latest.append(lhead, lbody);

    const more = el("details", "lv-more");
    const moreSummary = el("summary", "", TEXT.moreTitle);
    const moreBody = el("div", "lv-pickerbody");
    const network = el("p", "lv-hint");
    const basis = el("p", "lv-hint");
    const counters = el("p", "lv-hint");
    moreBody.append(network, basis, counters);
    more.append(moreSummary, moreBody);

    rootEl.append(head, kind, verification, stateRow, problem, recorded, facts, actions, message, picker, chartBox, latest, more);
    const card = { root: rootEl, title, badge, kind, verification, dot, stateText, problem, recorded, rows, bStart, bStop, message, picker, pickerSummary, pickerFull, boxes, canvas, readout, chartNote, gapNote, lbody, network, basis, counters, lastW: 0, lastH: 0 };

    bStart.addEventListener("click", () => changeSource(e, "start"));
    bStop.addEventListener("click", () => changeSource(e, "stop"));
    const timeAt = (ev) => {
      const r = canvas.getBoundingClientRect();
      const geom = chartGeometry(r.width, chartedStrips(e).length);
      const x = ev.clientX - r.left;
      if (x < geom.x0 || x > geom.x1) return null;
      const tR = Number.isFinite(nowMs) ? nowMs : e.store.lastT;
      return tR === null ? null : tR - windowMs + ((x - geom.x0) / (geom.x1 - geom.x0)) * windowMs;
    };
    canvas.addEventListener("pointermove", (ev) => { hover = { id: info.id, t: timeAt(ev) }; drawCard(e); renderReadout(e); });
    canvas.addEventListener("pointerleave", () => { hover = null; drawCard(e); renderReadout(e); });
    return card;
  }

  const TONE = { receiving: "ok", connected: "busy", connecting: "busy", reconnecting: "warn", stalled: "warn", failed: "warn", stopping: "busy", stopped: "off", idle: "off" };
  const MARK = { ok: "\u25CF", busy: "\u25D0", warn: "\u25B2", off: "\u25CB" };       // a filled circle, a half circle, a triangle, an empty circle: the state is told without colour as well

  function renderPicker(e) {
    const { card, info } = e;
    setText(card.pickerSummary, TEXT.channelsTitle(e.charted.length, info.channels.length));
    const full = e.charted.length >= MAX_STRIPS;
    setHidden(card.pickerFull, !full);
    card.boxes.forEach((box, i) => { const want = full && !e.charted.includes(i); if (box.disabled !== want) box.disabled = want; if (box.checked !== e.charted.includes(i)) box.checked = e.charted.includes(i); });
  }

  /** The text of a card, in place (a node is touched only when its text changed, so that a focused control and an open list stay as they are). */
  function renderCard(e) {
    const { card, info, store } = e;
    setText(card.title, info.label);
    setText(card.badge, info.badge === "made-up" ? TEXT.badgeMadeUp : TEXT.badgeUnverified);
    setAttr(card.badge, "data-badge", info.badge);
    setText(card.kind, info.title);
    setHidden(card.kind, !info.title);
    setText(card.verification, info.verificationText);
    const tone = TONE[info.state] || "off";
    setAttr(card.dot, "data-tone", tone);
    setText(card.dot, MARK[tone]);
    setText(card.stateText, pollGone ? `${info.stateText} ${TEXT.lastKnown}` : info.stateText);                 // (when GazeWake stopped answering, what a card says is the last thing it was told)
    const problem = info.lastError ? (info.retryInS !== null && info.state === "reconnecting" ? `${info.lastError} ${TEXT.retryIn(formatAge(info.retryInS))}` : info.lastError) : "";
    setText(card.problem, problem);
    setHidden(card.problem, !problem);
    setText(card.recorded, info.running ? TEXT.inRecording : TEXT.inRecordingStopped);            // a source that was stopped inside the recording adds nothing to it
    setHidden(card.recorded, !info.inRecording || recording === null || recording.halted);       // only while this page also knows of a recording that keeps values (the last answer about the source can be one answer older than Stop recording); a recording that stopped itself keeps nothing more: the card must not say that it does
    setText(card.rows.rate, info.measuredHz === null ? TEXT.rateNone : TEXT.rateAbout(formatValue(info.measuredHz), info.rateHz === null ? null : formatValue(info.rateHz)));
    setText(card.rows.last, info.silenceS === null ? TEXT.lastNone : TEXT.lastAgo(formatAge(info.silenceS)));
    setText(card.rows.received, info.counters.rows.toLocaleString("en-US"));
    setText(card.rows.gaps, info.counters.gaps ? TEXT.gapsSome(info.counters.gaps, info.counters.missing) : TEXT.gapsNone);
    setText(card.rows.dropped, e.dropped ? TEXT.droppedSome(e.dropped) : TEXT.droppedNone);
    const canStart = !info.running && info.state !== "stopping" && !e.busy;
    const canStop = info.running && info.state !== "stopping" && !e.busy;
    if (card.bStart.disabled !== !canStart) card.bStart.disabled = !canStart;
    if (card.bStop.disabled !== !canStop) card.bStop.disabled = !canStop;
    setAttr(card.bStart, "aria-label", `Start ${info.label}`);
    setAttr(card.bStop, "aria-label", `Stop ${info.label}`);
    setText(card.message, e.message);
    setHidden(card.message, !e.message);
    setText(card.network, info.network);
    setHidden(card.network, !info.network);
    const basisText = basisLine(info.timeBasis, info.rateHz);
    setText(card.basis, basisText);
    setHidden(card.basis, !basisText);
    setText(card.counters, TEXT.countersLine(info.counters));
    renderPicker(e);
    const gapText = store.gaps.length ? gapLine(e) : "";
    setText(card.gapNote, gapText);
    setHidden(card.gapNote, !gapText);
    renderLatest(e);
  }

  function gapLine(e) {
    const g = e.store.gaps[e.store.gaps.length - 1];
    const secs = g.t1 === null ? null : (g.t1 - g.t0) / 1000;
    return TEXT.gapLast(g.kind, secs === null ? "" : formatAge(secs));
  }

  function renderLatest(e) {
    const { card, info, store } = e;
    const strips = chartedStrips(e);
    const body = card.lbody;
    while (body.rows.length > strips.length) body.deleteRow(body.rows.length - 1);
    while (body.rows.length < strips.length) { const r = body.insertRow(); r.insertCell(); r.insertCell(); r.insertCell(); }
    strips.forEach((s, k) => {
      const r = body.rows[k];
      setText(r.cells[0], s.label);
      setText(r.cells[1], formatValue(store.last[s.c]));
      setText(r.cells[2], s.unit);
    });
    const lines = strips.map((s) => `${s.label} ${formatValue(store.last[s.c])}${s.unit ? ` ${s.unit}` : ""}`).join("; ");
    setAttr(card.canvas, "aria-label", `Chart of ${info.label}, last ${windowMs / 1000} seconds. ${lines || TEXT.noChannels}`);
  }

  function renderReadout(e) {
    const { card, store } = e;
    let text = "";
    if (hover && hover.id === e.info.id && hover.t !== null && store.size) {
      const i = store.nearest(hover.t);
      const step = medianStep(store, 0, store.size);
      if (i >= 0 && (step === null || Math.abs(store.timeAt(i) - hover.t) <= GAP_FACTOR * step)) {
        const tR = Number.isFinite(nowMs) ? nowMs : store.lastT;
        const ago = (tR - store.timeAt(i)) / 1000;
        text = `${ago <= 0.05 ? "now" : `${formatAge(ago)} ago`}: ${chartedStrips(e).map((s) => `${s.label} ${formatValue(store.valueAt(i, s.c))}${s.unit ? ` ${s.unit}` : ""}`).join("; ")}`;
      } else text = TEXT.noValue;
    }
    setText(card.readout, text);
    setHidden(card.readout, !text);
  }

  /** The chart of a card, drawn again (when the tab is on the screen and the card has a width). */
  function drawCard(e) {
    if (destroyed || !shown) return null;
    const { card, store } = e;
    const strips = chartedStrips(e);
    let noteText = "";
    if (!e.info.channels.length) noteText = TEXT.noChannels;
    else if (!store.size) noteText = TEXT.noValues;
    else if (Number.isFinite(nowMs) && nowMs - store.firstT() < windowMs - 1000) noteText = TEXT.holds(formatAge((nowMs - store.firstT()) / 1000));        // the left of the chart is empty because nothing older is held, not because of a gap
    setText(card.chartNote, noteText);
    setHidden(card.chartNote, !noteText);
    setHidden(card.canvas, !strips.length);
    if (!strips.length) return null;
    const w = card.canvas.parentElement ? card.canvas.parentElement.clientWidth : 0;
    if (!w) return null;
    const geom = chartGeometry(w, strips.length);
    const dpr = window.devicePixelRatio || 1;
    const pw = Math.round(geom.width * dpr), ph = Math.round(geom.height * dpr);
    if (card.canvas.width !== pw || card.canvas.height !== ph) { card.canvas.width = pw; card.canvas.height = ph; }
    card.canvas.style.width = `${geom.width}px`;
    card.canvas.style.height = `${geom.height}px`;
    if (!theme) theme = readTheme(root);
    const g = card.canvas.getContext("2d");
    if (!g) return null;
    counts.drawn++;
    return drawChart(g, geom, store, strips, windowMs, nowMs, theme, hover && hover.id === e.info.id ? hover.t : null, dpr);
  }

  function renderAll() {
    if (destroyed) return;
    const list = [...entries.values()];
    const sig = JSON.stringify([loadState, enabled, config, serverNotes, list.length]);
    if (sig !== configSig) {                                                       // the empty state and the notes about live.json change rarely: they are built again only then
      configSig = sig;
      const showEmpty = loadState === "ready" && (!enabled || !list.length);
      configBox.textContent = "";
      configBox.hidden = !showEmpty;
      if (showEmpty) {
        if (!enabled) configBox.append(el("p", "lv-empty-title", TEXT.switchedOffTitle), el("p", "lv-p", TEXT.switchedOff));
        else {
          configBox.append(el("p", "lv-empty-title", config.state === "invalid" ? TEXT.invalidTitle : TEXT.emptyTitle));
          if (config.text) configBox.append(el("p", "lv-p", config.text));
          configBox.append(el("p", "lv-hint", TEXT.emptyHelp));
        }
      }
      problemBox.textContent = "";
      const lines = [...config.problems, ...serverNotes];
      problemBox.hidden = !lines.length || !enabled;
      if (lines.length) {
        problemBox.append(el("h4", "lv-subtitle", TEXT.problemsTitle));
        const ul = el("ul", "lv-notes");
        for (const p of lines) ul.append(el("li", "", p));
        problemBox.append(ul);
      }
    }
    setHidden(reloadRow, !(loadState === "ready" && enabled && (!list.length || config.problems.length)));
    const showBanner = list.length > 0;                                            // every source is made-up or not yet tested: the banner is there whenever a source is
    setText(banner, serverBanner || BANNER);
    setHidden(banner, !showBanner);
    setHidden(windowRow, !list.length);
    list.forEach((e) => renderCard(e));
    renderPicks(list);
    renderRecord();
    if (shown) list.forEach((e) => drawCard(e));
  }

  // =========================================================== the data: status, poll
  /** The newest word about one source (from the status or from a poll answer): its card is updated, a change of state is announced once. */
  function applySourceInfo(e, info) {
    if (info.id !== e.info.id || info.channels.length !== e.info.channels.length) return false;
    const before = e.info.state;
    e.info = info;
    if (before !== info.state && e.stateSeen !== null) speak(`${info.label}: ${info.stateText}`);
    e.stateSeen = info.state;
    return true;
  }

  async function loadStatus({ quiet = false } = {}) {
    const serial = ++statusSerial;
    counts.status++;
    lastStatusAt = now();
    try {
      const answer = readStatus(await api.getJson(PATHS.status));
      if (serial !== statusSerial || destroyed) return false;
      if (!answer) throw new Error(TEXT.unreadable);
      absorbStatus(answer);
      loadState = "ready";
      if (!pollFailed && (retryWith === null || retryWith === "status")) { setStatus("ready", enabled ? TEXT.ready : TEXT.switchedOff); offerRetry(null); }       // (a poll that fails keeps its sentence: the status alone does not make things well)
      renderAll();
      if (shown && enabled) startPolling();
      return true;
    } catch (err) {
      if (serial !== statusSerial || destroyed) return false;
      if (quiet && loadState === "ready") return false;
      loadState = "failed";
      if (err && err.status === 503) { enabled = false; setStatus("ready", TEXT.switchedOff); offerRetry(null); renderAll(); return false; }
      setStatus("error", isStale(err) ? STALE_TEXT : TEXT.listFailed(why(err)));
      offerRetry(isStale(err) ? null : "status");
      if (isStale(err)) stopPolling();
      return false;
    }
  }

  /** What the tab holds of the values of the sources (cursors, run numbers, values, counts) belongs to the server's sources as they were: once the server made them anew (the numbers of the runs start at
   *  1 again, the times count from the new start), a cursor or a run number of the old ones would pick up the new ones in the middle, and old and new times would stand side by side in one chart. */
  function forgetHeld() {
    for (const e of entries.values()) {
      e.store.clear();
      Object.assign(e, { cursor: 0, gapCursor: 0, run: null, polled: false, received: 0, read: 0, flagged: 0, dropped: 0, lastGap: null });
    }
  }

  function absorbStatus(answer) {
    if (answer.t0 !== null) {
      if (t0 !== null && t0 !== answer.t0) forgetHeld();
      t0 = answer.t0;
    }
    enabled = answer.enabled;
    if (answer.nowMs !== null) nowMs = answer.nowMs;
    if (!pollFixed && answer.pollMs !== null) pollEvery = answer.pollMs;
    excludedBits = answer.excludedBits;
    config = answer.config;
    serverBanner = answer.banner;
    serverNotes = answer.notes;
    if (answer.hasRecording) recording = answer.recording;
    applyStatus(answer.sources);
    if (!enabled) { setStatus("ready", TEXT.switchedOff); stopPolling(); }
  }

  function pollFailure(err) {
    failures++;
    if (err && isStale(err)) { setStatus("error", STALE_TEXT); offerRetry(null); stopPolling(); return; }
    if (err && err.status === 503) { enabled = false; setStatus("ready", TEXT.switchedOff); stopPolling(); renderAll(); return; }
    const noAnswer = !err || !Number.isInteger(err.status) || err.status === 0;               // the request never got an answer (GazeWake closed, the PC asleep): not a refusal
    if (noAnswer && failures >= POLL_GONE_AFTER) {
      if (!pollGone) { pollGone = true; pollFailed = true; setStatus("error", TEXT.pollGone); offerRetry("status"); speak(TEXT.pollGone); renderAll(); }
      return;
    }
    if (!pollFailed) { pollFailed = true; setStatus("error", TEXT.pollFailed); speak(TEXT.pollFailed); }
  }

  /** The most rows the server gives for one source in one answer (it gives fewer for many channels: at most `valuesMax` numbers). A full answer means that more is waiting. */
  const pageRows = (max, nChannels) => Math.max(1, Math.min(max, Math.floor(valuesMax / Math.max(1, nChannels))));

  /** One poll: asks for what the sources have added, adds it to the stores, draws. -> true when an answer was full (more is waiting), false otherwise, null when nothing was asked. */
  async function pollOnce() {
    const body = planPoll([...entries.values()]);
    if (!body) return null;
    counts.poll++;
    inFlight++;
    let answer;
    try {
      answer = await api.postJson(PATHS.poll, body);
    } catch (err) {
      inFlight--;
      if (!destroyed) pollFailure(err);
      return false;
    }
    inFlight--;
    if (destroyed) return false;
    if (!isObj(answer) || !isObj(answer.streams)) { pollFailure(new Error(TEXT.unreadable)); return false; }
    failures = 0;
    if (pollGone) { pollGone = false; if (retryWith === "status") offerRetry(null); }
    if (pollFailed) { pollFailed = false; setStatus("ready", TEXT.pollBack); }
    if (num(answer.now_ms) !== null) nowMs = answer.now_ms;
    let more = false;
    lastAnswerIds = new Set();
    for (const [id, raw] of Object.entries(answer.streams)) {
      const e = entries.get(id);
      if (!e) continue;
      const st = readStream(raw, e.info.channels.length);
      if (!st) { e.unreadable++; continue; }
      lastAnswerIds.add(id);
      if (st.source) applySourceInfo(e, st.source);                              // (the state and the values of one answer come from the same moment: they cannot disagree)
      absorbStream(e, st);
      if (st.n >= pageRows(body.max, e.info.channels.length) && !(st.source && st.next >= st.source.nextSeq)) more = true;       // a full answer, and the source has more than it gave
    }
    if (answer.recording !== undefined) recording = readRecording(answer.recording);
    renderAll();
    for (const e of entries.values()) renderReadout(e);
    return more;
  }

  function absorbStream(e, s) {
    const store = e.store;
    const newRun = e.run !== null && s.run !== null && s.run !== e.run;
    const fresh = newRun || s.reset;
    if (fresh) {                                                                // another run of the source (or a cursor the server no longer knows): what is held belongs to the one before
      store.clear();
      e.cursor = s.seq0;
      e.gapCursor = 0;
    }
    let skip = 0;                                                               // values at the start of the answer that this page has already
    let missed = 0;                                                             // values between the last one read and the first of the answer: gone before this page asked
    if (!fresh) {
      if (s.seq0 < e.cursor) skip = Math.min(s.n, e.cursor - s.seq0);          // a window that begins before what this page read already: no value is added twice
      if (e.polled) missed = Math.max(s.dropped, s.seq0 > e.cursor ? s.seq0 - e.cursor : 0);      // (the first read of a source is not a loss: values before it were never this page's to show)
    }
    if (missed > 0) { e.dropped += missed; store.markBreak(); speak(`${e.info.label}: ${TEXT.droppedSome(missed)}`); }
    const rows = drawableRows(s, skip, excludedBits);
    e.read += s.n - skip;
    e.flagged += rows.flagged;
    e.received += store.append(rows.t, rows.cols);
    if (s.gaps.length) { store.addGaps(s.gaps); e.lastGap = s.gaps[s.gaps.length - 1]; }
    e.cursor = Math.max(e.cursor, s.next);
    if (s.gapsNext !== null) e.gapCursor = fresh ? s.gapsNext : Math.max(e.gapCursor, s.gapsNext);
    e.run = s.run !== null ? s.run : e.run;
    e.polled = true;
  }

  // =========================================================== the scheduler
  const canPoll = () => !destroyed && shown && polling && document.visibilityState !== "hidden";

  function schedule(ms) {
    if (timer !== null || !canPoll()) return;
    timer = timers.set(tick, ms);
  }

  /** The polls of one round: one, and the next at once while the answers are full (a burst is read without waiting). -> true when at least one poll was made. */
  async function pollLoop() {
    lastAnswerIds = new Set();
    let asked = false, more = true, rounds = 0;
    while (more && rounds < maxCatchUp && canPoll()) {
      const r = await pollOnce();
      if (r !== null) asked = true;
      more = r === true;
      rounds++;
    }
    return asked;
  }

  /** One round of the scheduler: the polls; then, when some source was not in an answer (it does not run) and a second has passed, the status; when that brought news (a source began to run), the polls again. Never two rounds at once. */
  async function tick() {
    timer = null;
    if (ticking || !canPoll()) return;
    ticking = true;
    try {
      const asked = await pollLoop();
      const uncovered = entries.size > 0 && [...entries.keys()].some((id) => !lastAnswerIds.has(id));
      if (canPoll() && uncovered && now() - lastStatusAt >= statusMs) {
        await loadStatus({ quiet: true });
        if (canPoll() && !asked) await pollLoop();
      }
    } finally {
      ticking = false;
    }
    schedule(failures ? Math.min(5000, pollEvery * 2 ** Math.min(failures, 6)) : pollEvery);
  }

  function startPolling() {
    if (polling || destroyed) return;
    polling = true;
    schedule(0);
  }
  function stopPolling() {
    polling = false;
    if (timer !== null) { timers.clear(timer); timer = null; }
  }
  const onVisibility = () => { if (document.visibilityState === "hidden") stopPolling(); else if (shown && !destroyed && enabled) startPolling(); };
  document.addEventListener("visibilitychange", onVisibility);

  // =========================================================== starting and stopping a source
  async function changeSource(e, what) {
    if (e.busy) return;
    const button = what === "start" ? e.card.bStart : e.card.bStop;
    const hadFocus = document.activeElement === button;
    e.busy = true;
    e.message = what === "start" ? TEXT.starting : TEXT.stopping;
    renderCard(e);
    try {
      const answer = await api.postJson(what === "start" ? PATHS.start(e.info.id) : PATHS.stop(e.info.id), {});
      if (destroyed) return;
      const s = readSource(isObj(answer) && isObj(answer.source) ? answer.source : answer);
      if (s && s.id === e.info.id && s.channels.length === e.info.channels.length) { e.info = s; e.stateSeen = s.state; }
      e.message = "";
      lastStatusAt = -Infinity;                                                 // the next tick asks for the status again
    } catch (err) {
      if (destroyed) return;
      e.message = isStale(err) ? STALE_TEXT : TEXT.sourceFailed(why(err));
      speak(e.message);                                                         // (the card's own message region appears together with its text, which a screen reader may not read)
    } finally {
      e.busy = false;
      if (!destroyed) {
        renderCard(e);
        if (hadFocus) { const again = what === "start" ? e.card.bStart : e.card.bStop; const other = what === "start" ? e.card.bStop : e.card.bStart; (again.disabled ? other : again).focus({ preventScroll: true }); }
        if (shown && polling && timer === null && !inFlight) schedule(0);
      }
    }
  }

  // =========================================================== the record panel
  /** The ids ticked in the list (a source that does not run cannot be ticked: a recording keeps the values of running sources). */
  const pickedIds = () => [...pickList.querySelectorAll("input")].filter((b) => b.checked && !b.disabled).map((b) => b.dataset.id);
  let pickedTouched = false;
  const picksLocked = () => recording !== null || recBusy;

  function renderPicks(list) {
    const ids = list.map((e) => e.info.id);
    const have = [...pickList.querySelectorAll("input")].map((b) => b.dataset.id);
    if (have.join(",") !== ids.join(",")) {
      pickList.textContent = "";
      for (const e of list) {
        const wrap = el("label", "lv-choice");
        const box = el("input");
        box.type = "checkbox";
        box.dataset.id = e.info.id;
        box.addEventListener("change", () => { pickedTouched = true; renderRecord(); });
        const word = el("span", "lv-pickword");
        wrap.append(box, word);
        pickList.append(wrap);
      }
      if (!list.length) pickList.append(el("p", "lv-hint", TEXT.recordNoSources));
    }
    for (const box of pickList.querySelectorAll("input")) {
      const e = entries.get(box.dataset.id);
      const running = !!e && e.info.running;
      const on = recording !== null;
      const want = on ? recording.sources.includes(box.dataset.id) : (pickedTouched ? box.checked && running : running);
      if (box.checked !== want) box.checked = want;
      const lock = on || recBusy || !running;
      if (box.disabled !== lock) box.disabled = lock;
      setText(box.nextSibling, e ? `${e.info.label}${running || on ? "" : TEXT.notRunning}` : "");
    }
  }

  function renderRecord() {
    if (destroyed) return;
    const on = recording !== null;
    const has = entries.size > 0;
    setHidden(secR, !has && !on);
    const picks = pickedIds();
    const startOff = recBusy || on || !picks.length;
    if (bRecStart.disabled !== startOff) bRecStart.disabled = startOff;
    const stopOff = recBusy || !on;
    if (bRecStop.disabled !== stopOff) bRecStop.disabled = stopOff;
    if (labelInput.disabled !== (on || recBusy)) labelInput.disabled = on || recBusy;
    const anyRunning = [...entries.values()].some((e) => e.info.running);
    const recordedRunning = on && recording.sources.some((id) => entries.has(id) && entries.get(id).info.running);
    // the one sentence under the label: why Start is off (nothing runs, or nothing is ticked), or that nothing of a running recording is arriving
    const hint = on ? (!recording.halted && !recordedRunning ? TEXT.recordNothingRunning : "") : !anyRunning ? TEXT.needRunning : !picks.length ? TEXT.needSource : "";
    setText(recHint, hint);
    setHidden(recHint, !hint);
    if (!on) {
      setText(recState, TEXT.recordIdle);
      recFacts.textContent = "";
      setHidden(recProblem, true);
      return;
    }
    const elapsed = formatClock(recording.elapsedS);
    const said = recording.halted ? TEXT.recordHalted(elapsed) : TEXT.recordOn(elapsed);
    setText(recState, pollGone ? `${said} ${TEXT.lastKnown}` : said);
    const facts = [TEXT.savedLine(formatBytes(recording.bytesSaved))];
    if (recording.bytesWaiting) facts.push(TEXT.waitingLine(formatBytes(recording.bytesWaiting)));
    if (recording.freeMb !== null) facts.push(TEXT.freeLine(Math.round(recording.freeMb)));
    if (recording.rowsNotSaved) facts.push(TEXT.notSavedLine(recording.rowsNotSaved));
    if (recFacts.children.length !== facts.length || [...recFacts.children].some((li, i) => li.textContent !== facts[i])) {
      recFacts.textContent = "";
      for (const f of facts) recFacts.append(el("li", "", f));
    }
    setText(recProblem, recording.problem || "");
    setHidden(recProblem, !recording.problem);
  }

  bRecStart.addEventListener("click", async () => {
    if (recBusy || recording !== null) return;
    const ids = pickedIds();
    if (!ids.length) { setText(recMessage, TEXT.needSource); return; }
    const hadFocus = document.activeElement === bRecStart;
    recBusy = true;
    setText(recMessage, TEXT.working);
    renderAll();
    try {
      const answer = await api.postJson(PATHS.recordStart, { label: labelInput.value.trim().slice(0, 60), sources: ids });
      if (destroyed) return;
      recording = readRecording(isObj(answer) && isObj(answer.recording) ? answer.recording : answer) || recording;
      setText(recMessage, "");
      speak(TEXT.recordOn(formatClock(0)));
      lastStatusAt = -Infinity;
    } catch (err) {
      if (destroyed) return;
      setText(recMessage, isStale(err) ? STALE_TEXT : TEXT.recordFailed(why(err)));
    } finally {
      recBusy = false;
      if (!destroyed) { renderAll(); if (hadFocus) (bRecStart.disabled ? bRecStop : bRecStart).focus({ preventScroll: true }); loadSessions({ quiet: true }); }
    }
  });

  bRecStop.addEventListener("click", async () => {
    if (recBusy || recording === null) return;
    const hadFocus = document.activeElement === bRecStop;
    recBusy = true;
    setText(recMessage, TEXT.working);
    renderAll();
    try {
      const answer = await api.postJson(PATHS.recordStop, {});
      if (destroyed) return;
      const s = readSession(isObj(answer) && isObj(answer.session) ? answer.session : answer);
      if (s && isObj(answer) && answer.replay !== undefined) replays.set(s.id, readReplay(answer.replay));
      recording = null;
      const text = s && s.durationS !== null ? TEXT.stopped(formatClock(s.durationS)) : TEXT.stoppedPlain;
      setText(recMessage, text);
      speak(text);
      say("info", text);
      lastStatusAt = -Infinity;
    } catch (err) {
      if (destroyed) return;
      setText(recMessage, isStale(err) ? STALE_TEXT : TEXT.recordFailed(why(err)));
    } finally {
      recBusy = false;
      if (!destroyed) { renderAll(); if (hadFocus) (bRecStop.disabled ? bRecStart : bRecStop).focus({ preventScroll: true }); loadSessions({ quiet: true }); }
    }
  });

  // =========================================================== the sessions
  async function loadSessions({ quiet = false } = {}) {
    const serial = ++sessionsSerial;
    counts.sessions++;
    if (!quiet) { sessionsState = "loading"; renderSessions(); }
    try {
      const answer = readSessions(await api.getJson(PATHS.sessions));
      if (serial !== sessionsSerial || destroyed) return false;
      sessions = answer.sessions;
      sessionNotes = answer.notes;
      sessionsState = "ready";
      if (retryWith === "sessions") offerRetry(null);
    } catch (err) {
      if (serial !== sessionsSerial || destroyed) return false;
      if (quiet) return false;
      sessionsState = "failed";
      if (err && err.status === 503) { sessions = []; sessionsState = "ready"; } else { setStatus("error", isStale(err) ? STALE_TEXT : TEXT.listFailed(why(err))); offerRetry(isStale(err) ? null : "sessions"); }
    }
    renderSessions();
    return true;
  }

  function sessionBadge(s) {
    if (s.allSimulated) return TEXT.sessionBadgeMadeUp;
    if (s.containsSimulated) return TEXT.sessionBadgeMixed;
    return TEXT.sessionBadgeUnverified;
  }

  function renderSessions() {
    if (destroyed) return;
    const here = document.activeElement;
    const held = sessionsList.contains(here) && here.dataset ? (here.dataset.rebuild ? ["rebuild", here.dataset.rebuild] : here.dataset.heading ? ["heading", here.dataset.heading] : null) : null;
    sessionsEmpty.textContent = "";
    sessionsEmpty.hidden = !(sessionsState === "ready" && !sessions.length);
    if (!sessionsEmpty.hidden) sessionsEmpty.append(el("p", "lv-empty-title", TEXT.sessionsEmptyTitle), el("p", "lv-p", TEXT.sessionsEmpty));
    sessionNoteBox.textContent = "";
    for (const n of new Set(sessionNotes)) sessionNoteBox.append(el("p", "lv-note", n));
    sessionsList.textContent = "";
    for (const s of sessions) sessionsList.append(sessionItem(s));
    if (held) { const again = sessionsList.querySelector(`[data-${held[0]}="${held[1]}"]`); if (again && !again.disabled) again.focus({ preventScroll: true }); }
  }

  /** What the details of a session say about looking at it next to a recording: the server's sentence and file names when it gave them, else the page's own words and the names worked out from the summary. */
  function fillReplay(body, s) {
    body.textContent = "";
    const r = replays.get(s.id) || null;
    body.append(el("p", "lv-hint", r && r.how ? r.how : TEXT.replayHelp));
    const lines = [];
    if (r) for (const src of r.sources) { if (src.files.length) lines.push(TEXT.fileLine(src.files.length === 1 ? src.files[0].name : `${src.files[0].name} to ${src.files[src.files.length - 1].name}`, src.rows)); }
    else for (const x of s.streams) { const names = viewerFiles(x); if (names.length) lines.push(TEXT.fileLine(names.length === 1 ? names[0] : `${names[0]} to ${names[names.length - 1]}`, x.exportedRows)); }
    if (lines.length) { const ul = el("ul", "lv-notes"); for (const f of lines) ul.append(el("li", "", f)); body.append(ul); } else body.append(el("p", "lv-hint", TEXT.signalsNone));
    for (const n of r ? r.notes : []) body.append(el("p", "lv-hint", n));
    for (const x of s.streams) for (const n of x.notes) body.append(el("p", "lv-hint", n));
  }

  async function loadReplay(s, body) {
    if (replays.has(s.id)) { fillReplay(body, s); return; }
    if (replayLoading.has(s.id)) return;                                        // (one request for a session, however often the details are opened)
    replayLoading.add(s.id);
    body.textContent = TEXT.loading;
    try {
      const answer = await api.getJson(PATHS.session(s.id));
      if (destroyed) return;
      if (isObj(answer) && answer.replay !== undefined) replays.set(s.id, readReplay(answer.replay));
    } catch (err) {
      if (destroyed) return;
      if (isStale(err)) { body.textContent = STALE_TEXT; return; }
    } finally {
      replayLoading.delete(s.id);
    }
    fillReplay(body, s);
  }

  function sessionItem(s) {
    const li = el("li", "lv-session");
    li.dataset.session = s.id;
    const head = el("div", "lv-cardhead");
    const badge = el("span", "lv-badge", sessionBadge(s));
    badge.dataset.badge = s.allSimulated ? "made-up" : "unverified";
    const heading = el("h4", "lv-cardtitle", s.label || TEXT.noLabel);
    heading.tabIndex = -1;                                                      // (a place for the focus to go when a button of this session is gone: the rebuilt session has no Rebuild button)
    heading.dataset.heading = s.id;
    head.append(heading, badge);
    li.append(head);
    const when = whenText(s.startedUtc);
    const elsewhere = s.state === "interrupted" && s.maybeRunning;              // another window of GazeWake may still be writing it
    const word = elsewhere ? TEXT.maybeState : TEXT.stateWords[s.state];
    const facts = [word, when, s.durationS !== null && s.state !== "recording" ? formatClock(s.durationS) : "", s.streams.length ? TEXT.sessionFacts(s) : ""].filter(Boolean);       // (the length of a recording that is still running is in the Record part, not here)
    const state = el("p", "lv-state");
    state.dataset.state = s.state;
    state.append(el("span", "lv-statetext", facts.join(" - ")));
    li.append(state);
    if (s.state === "interrupted") { if (!elsewhere) li.append(el("p", "lv-note", s.stoppedText || TEXT.interruptedHelp)); }
    else if (s.state === "damaged") li.append(el("p", "lv-note", TEXT.damagedHelp));
    else if (s.stoppedText && s.state === "closed" && s.stoppedText !== s.problem) li.append(el("p", "lv-hint", s.stoppedText));          // (a session that stopped itself has its problem as its reason: once is enough)
    if (s.problem) li.append(el("p", "lv-problem", s.problem));
    if (s.signalsState === "failed") li.append(el("p", "lv-note", TEXT.signalsFailed));
    for (const n of s.notes) li.append(el("p", "lv-hint", n));
    if (s.state === "interrupted") {
      if (s.maybeRunning) li.append(el("p", "lv-note", TEXT.maybeRunning));
      const b = el("button", "lv-btn", s.maybeRunning ? TEXT.rebuildAnyway : TEXT.rebuild);
      b.type = "button";
      b.dataset.rebuild = s.id;
      b.setAttribute("aria-label", `${b.textContent}: ${s.label || TEXT.noLabel}, ${when}`);
      b.addEventListener("click", () => rebuild(s, b));
      li.append(b);
    }
    if (s.streams.length && s.state !== "damaged") {
      const d = el("details", "lv-more");
      d.dataset.replay = s.id;
      d.append(el("summary", "", TEXT.replayTitle));
      const body = el("div", "lv-pickerbody");
      d.append(body);
      d.addEventListener("toggle", () => {
        if (d.open) { openSessions.add(s.id); loadReplay(s, body); } else openSessions.delete(s.id);
      });
      li.append(d);
      if (openSessions.has(s.id)) { d.open = true; }
    }
    return li;
  }

  async function rebuild(s, button) {
    if (busy) return;
    const hadFocus = document.activeElement === button;
    busy = true;
    sessionMessage.textContent = TEXT.rebuilding;
    button.disabled = true;
    let warnings = [];
    try {
      const raw = await api.postJson(PATHS.rebuild(s.id), {});
      if (destroyed) return;
      const answer = readSession(isObj(raw) && isObj(raw.session) ? raw.session : raw);
      if (answer && isObj(raw) && raw.replay !== undefined) replays.set(answer.id, readReplay(raw.replay));
      warnings = isObj(raw) && Array.isArray(raw.warnings) ? raw.warnings.filter((x) => typeof x === "string" && x).slice(0, 5) : [];
      sessionMessage.textContent = [TEXT.rebuilt, ...warnings].join(" ");
      if (answer) sessions = sessions.map((x) => (x.id === answer.id ? answer : x));
    } catch (err) {
      if (destroyed) return;
      sessionMessage.textContent = isStale(err) ? STALE_TEXT : TEXT.rebuildFailed(why(err));
    } finally {
      busy = false;
      if (!destroyed) {
        renderSessions();
        renderAll();
        if (hadFocus && !sessionsList.contains(document.activeElement)) {          // a rebuilt session has no Rebuild button any more: the focus goes to the session's own heading, not to the page
          const again = sessionsList.querySelector(`[data-rebuild="${s.id}"]`) || sessionsList.querySelector(`[data-heading="${s.id}"]`);
          if (again) again.focus({ preventScroll: true });
        }
        loadSessions({ quiet: true });
      }
    }
  }

  bReload.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    reloadMessage.textContent = TEXT.reloading;
    bReload.disabled = true;
    try {
      const answer = readStatus(await api.postJson(PATHS.reload, {}));
      if (destroyed) return;
      if (!answer) throw new Error(TEXT.unreadable);
      for (const e of entries.values()) e.card.root.remove();
      entries.clear();
      absorbStatus(answer);
      loadState = "ready";
      reloadMessage.textContent = TEXT.reloaded;
      renderAll();
      if (shown && enabled) startPolling();
    } catch (err) {
      if (destroyed) return;
      reloadMessage.textContent = isStale(err) ? STALE_TEXT : TEXT.reloadFailed(why(err));
    } finally {
      busy = false;
      if (!destroyed) { bReload.disabled = false; bReload.focus({ preventScroll: true }); }
    }
  });

  bRefresh.addEventListener("click", async () => {
    sessionMessage.textContent = TEXT.refreshing;
    await loadSessions();
    if (!destroyed) sessionMessage.textContent = "";
  });

  windowSelect.addEventListener("change", () => {
    windowMs = Number(windowSelect.value) || WINDOWS[0].ms;
    for (const e of entries.values()) { renderLatest(e); drawCard(e); }
  });

  // the colours change with the scheme; the charts change with the width of the drawer
  const queries = typeof matchMedia === "function" ? [matchMedia("(prefers-color-scheme: dark)"), matchMedia("(forced-colors: active)")] : [];
  const onScheme = () => { theme = null; for (const e of entries.values()) drawCard(e); };
  for (const q of queries) q.addEventListener("change", onScheme);
  let lastWidth = 0;
  const watcher = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
    const w = Math.round(root.clientWidth);
    if (w === lastWidth) return;                                                // only a change of WIDTH draws again (drawing changes the height, which must not start a loop)
    lastWidth = w;
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; for (const e of entries.values()) drawCard(e); });
  }) : null;
  if (watcher) watcher.observe(root);

  // =========================================================== start
  setStatus("loading", TEXT.loading);
  renderAll();
  renderSessions();
  loadStatus().then(() => { if (!destroyed && shown && enabled) startPolling(); });
  loadSessions();

  return {
    resize() { for (const e of entries.values()) drawCard(e); },
    onShow() {
      if (destroyed) return;
      shown = true;
      theme = null;
      if (loadState === "ready" && enabled) { lastStatusAt = -Infinity; startPolling(); }
      for (const e of entries.values()) drawCard(e);
      if (sessionsState !== "loading") loadSessions({ quiet: true });
    },
    onHide() { shown = false; stopPolling(); },
    destroy() {
      destroyed = true;
      stopPolling();
      document.removeEventListener("visibilitychange", onVisibility);
      for (const q of queries) q.removeEventListener("change", onScheme);
      if (watcher) watcher.disconnect();
      if (frame) cancelAnimationFrame(frame);
      root.removeEventListener("keydown", onKeyDown);
      root.remove();
    },
    state: () => ({
      available: true, enabled, shown, polling, timerPending: timer !== null, inFlight, failures, pollFailed, pollEvery, requests: { ...counts }, config: config.state, bannerShown: !banner.hidden, windowMs, recording,
      sessions: sessions.length, announced,
      sources: Object.fromEntries([...entries].map(([id, e]) => [id, {
        state: e.info.state, running: e.info.running, run: e.run, cursor: e.cursor, gapCursor: e.gapCursor, polled: e.polled, received: e.received, read: e.read, flagged: e.flagged, dropped: e.dropped, held: e.store.size, cells: e.store.heldCells(),
        cap: e.store.cap, bytes: e.store.bytes(), total: e.store.total, gaps: e.store.gaps.length, charted: [...e.charted], badge: e.info.badge, lastT: e.store.lastT, unreadable: e.unreadable, oddTimes: e.store.oddTimes,
      }])),
    }),
    // for the self-test: the stores and the drawing, so that the lines can be looked at without reading the canvas
    internals: { entries, drawCard, renderAll, pollOnce, loadStatus, loadSessions, tick, startPolling, stopPolling },
  };
}
