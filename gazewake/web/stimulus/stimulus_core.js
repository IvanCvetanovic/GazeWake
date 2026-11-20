// The scheduler of the presenter page (gazewake/web/stimulus/present.html). PURE CODE: no import, no global of the page is read here. The page hands in
// everything it needs (the frame source, the two clocks, the functions that show and hide a stimulus, the function that takes a log record), so that exactly
// the same code runs against a scripted frame source in the self-test (gazewake/web/selftest/stimulus_core.html) and against the real window in present.js.
//
// WHAT IT PROMISES (and the only thing): "callbacks logged, gaps flagged". It changes what is shown inside a frame callback, and it writes down WHEN each
// callback ran (the time stamp the browser gave it, and a second reading of the browser clock right after the change) and which callbacks came late. It does
// not know when light left the screen, and nothing here claims it.
//
// FIELD NAMES (the log): an instant read from the browser clock ends in _perf_ms (milliseconds since the page started, rounded to a microsecond); an instant
// of the PC clock ends in _wall_ns (a DECIMAL STRING of nanoseconds since 1970: it is above 2^53, and the PC clock is read in whole milliseconds, so the last six
// digits are always zero); a length of time ends in _ms; a count of frame callbacks is _frames. The name t_ms (and t0_ms, t1_ms) is NOT used: it is reserved for
// time on a recording's own clock, which exists only after a run has been mapped onto a recording (the viewer's Stimulus tab).
//
// THE SEEDED SHUFFLE (pinned here because the log, a test and any other program may need to repeat it): the generator is mulberry32 (a 32-bit generator by
// Tommy Ettinger, public domain) started with the study's seed; an order is made by the Fisher-Yates shuffle from the END of the list: for i = n-1 down to 1, take
// j = floor(next() * (i + 1)) and swap the entries i and j. "blocks": the groups keep the order in which they first appear; the items of each group are shuffled
// one group after the other with the SAME generator (one stream, not one per group).
//
// TIMING MODEL: a refresh interval is estimated as the median of the first ~60 gaps between callbacks (about one second). A duration in milliseconds is rounded
// to whole refresh intervals: planned_frames = max(1, round(ms / refresh)). A stimulus is removed in the first callback whose time stamp is at least
// onset + planned_frames * refresh - refresh / 2. A stimulus that waits for a key (or for the end of a video) is removed in the first callback after the signal.

export const CORE_VERSION = 1;
export const WORDING = "callbacks logged, gaps flagged";

/** Limits of a study (the server checks the same numbers: a study this file accepts is one the server accepts). */
export const LIMITS = Object.freeze({
  minDurationMs: 16, maxDurationMs: 600000, maxItems: 1000, maxIdChars: 40, maxTextChars: 500, maxTitleChars: 80, maxLabelChars: 60, maxGroupChars: 40,
  maxFileNameChars: 120, maxIntervalMs: 60000, maxFixationMs: 5000, maxSeed: 4294967295,
});

/** Numbers of the timing rules. A test may hand in other values for some of them (createPresentation: options.timing). */
export const TIMING = Object.freeze({
  warmupGaps: 60,               // the refresh interval is the median of this many gaps between the first callbacks
  gapFactor: 1.5,               // a gap longer than this many refresh intervals is flagged
  clockStepMs: 5,               // the PC clock against the browser clock between two readings: more than this is a step
  refreshChange: 0.10,          // a median of the recent gaps this far (as a fraction) from the estimate is a changed refresh
  refreshWindow: 30,            // how many recent gaps that median is taken over
  flashFrames: 4,               // the start and the end flash last this many refresh intervals
  leadBlankMs: 1000,            // blank screen before the start flash
  endBlankMs: 1000,             // blank screen before the end flash
  afterFlashBlankMs: 1000,      // blank screen after the start flash
  clockEveryMs: 60000,          // a pair of clock readings is logged at least this often
  checkpointMinBlankMs: 150,    // a blank interval at least this long is a chance to save a part of the log
  maxGapEvents: 100, maxBlankEvents: 100, maxVideoEventsPerItem: 25, maxVideoEventsPerRun: 100, maxPauseEvents: 20, maxClockEvents: 100, maxRefreshEvents: 20,
  maxGapValues: 300000,         // gaps kept for the median, the 95th percentile and the maximum of the whole run
});

export const BUDGET = Object.freeze({
  warnBytes: 700000,            // above this the person is warned at Start
  refuseBytes: 1000000,         // above this the run is not started (the server takes at most 1 MB per request and the assembled log must stay below it)
  unsavedWarnBytes: 60000,      // as in annotations.js: a request this large cannot be sent so that it outlives the page
  partMaxBytes: 200000,         // one numbered part of the log
  partMinBytes: 4096,           // a part is cut only when at least this much is waiting (or the end is reached)
  partLimitDefault: 200,        // how many parts a run may have unless the server says otherwise
  flushEveryMs: 30000,          // a part is also cut when this much time passed since the last one (in a blank interval)
});

export const FLAGS = Object.freeze(["frame_gap_gt_1p5x", "page_hidden", "clock_step", "video_frames_missed", "decode_late", "refresh_changed", "short_one_frame",
  "frame_count_differs"]);

/** What each flag says, in plain words: what the callbacks did, and nothing about the screen or the person. These are EXACTLY the words of the notes that the server writes
 * on the timeline (gazewake/stimulus.py: FLAG_TEXT), so that the tab and the timeline name one flag in one way (tests/test_stimulus_js_guard.py compares the two tables). */
export const FLAG_TEXT = Object.freeze({
  frame_gap_gt_1p5x: "a gap between callbacks of more than one and a half refreshes",
  page_hidden: "the page was hidden",
  clock_step: "the PC clock stepped against the browser clock",
  video_frames_missed: "video frames were missed",
  decode_late: "a late or failed decode of a picture or video",
  refresh_changed: "the refresh interval changed",
  short_one_frame: "shorter than one refresh",
  frame_count_differs: "the number of callbacks differs from the number planned",
});

// ---------------------------------------------------------------------------------------------------------------------------------
// small numbers
// ---------------------------------------------------------------------------------------------------------------------------------
/** Round to a microsecond (the browser clock cannot be read more finely than that, and fewer digits keep the log small). */
export function r3(x) { return typeof x === "number" && Number.isFinite(x) ? Math.round(x * 1000) / 1000 : null; }

export function median(values) {
  if (!values.length) return null;
  const s = values.slice().sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

/** The q-quantile (0..1) by the nearest-rank rule on a sorted copy. */
export function quantile(values, q) {
  if (!values.length) return null;
  const s = values.slice().sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.max(0, Math.ceil(q * s.length) - 1))];
}

/** A duration in milliseconds as whole refresh intervals: {frames, short}. short: the plain rounding gave 0, and one frame is the least there is. */
export function roundFrames(ms, refresh) {
  const raw = Math.round(ms / refresh);
  return { frames: Math.max(1, raw), short: raw < 1 };
}

/** How far from the median of the gaps (as a fraction of it) a gap may lie and still count as an ordinary one in the refresh estimate. */
export const REFRESH_INLIER = 0.4;

/**
 * The refresh interval from the gaps between consecutive callbacks. The median alone is biased: the browser gives time stamps in steps (0.1 ms in Edge, 1 ms in some browsers),
 * so single gaps take only a few values and their median sits on one of them, up to half a step from the true interval; over 300 frames that is a frame. So the median is used
 * only to throw out the late callbacks (a gap that is more than 40 % away from it: a frame skipped or a callback that came half a frame late), and the interval is the MEAN of the others: for consecutive callbacks the sum of the gaps is
 * the time from the first to the last, so the steps of the clock average out. With fewer than half of the gaps near the median the median itself is returned.
 */
export function estimateRefresh(gaps) {
  const m = median(gaps);
  if (m === null) return null;
  const near = gaps.filter((g) => Math.abs(g - m) <= REFRESH_INLIER * m);
  if (near.length * 2 < gaps.length) return m;
  return near.reduce((a, b) => a + b, 0) / near.length;
}

/** The size of a text in bytes as UTF-8 (counted by hand: this file reads no global of the page). */
export function utf8Length(text) {
  let n = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < text.length && (text.charCodeAt(i + 1) & 0xfc00) === 0xdc00) { n += 4; i++; }
    else n += 3;
  }
  return n;
}

/** The PC clock as the log writes it: whole milliseconds since 1970 -> a decimal string of nanoseconds. */
export function wallNs(wallMs) { return Number.isFinite(wallMs) ? (BigInt(Math.round(wallMs)) * 1000000n).toString() : null; }

// ---------------------------------------------------------------------------------------------------------------------------------
// the seeded shuffle (see the header)
// ---------------------------------------------------------------------------------------------------------------------------------
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A permutation of 0..n-1 made by the shuffle of the header, from `next` (a generator) or from a seed. */
export function seededOrder(n, seedOrNext) {
  const next = typeof seedOrNext === "function" ? seedOrNext : mulberry32(seedOrNext);
  const a = Array.from({ length: n }, (_, i) => i);
  for (let i = n - 1; i > 0; i--) {
    const j = Math.floor(next() * (i + 1));
    const t = a[i]; a[i] = a[j]; a[j] = t;
  }
  return a;
}

/** The items of a study in the order they are shown: as written, shuffled, or shuffled inside each group. */
export function orderItems(study) {
  const items = study.items;
  if (study.order === "shuffle") return seededOrder(items.length, study.seed).map((i) => items[i]);
  if (study.order === "blocks") {
    const next = mulberry32(study.seed);
    const groups = [];
    const byName = new Map();
    for (const it of items) {
      const g = it.group || "";
      if (!byName.has(g)) { byName.set(g, []); groups.push(g); }
      byName.get(g).push(it);
    }
    const out = [];
    for (const g of groups) {
      const block = byName.get(g);
      for (const i of seededOrder(block.length, next)) out.push(block[i]);
    }
    return out;
  }
  return items.slice();
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the study
// ---------------------------------------------------------------------------------------------------------------------------------
const ID_RE = /^[A-Za-z0-9_.-]{1,40}$/;
const COLOUR_RE = /^#[0-9a-fA-F]{6}$/;
const KINDS = ["text", "colour", "image", "video"];
const ORDERS = ["fixed", "shuffle", "blocks"];
const CONTROL_RE = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u2028\u2029]/;

function isInt(x, lo, hi) { return typeof x === "number" && Number.isInteger(x) && x >= lo && x <= hi; }

/** True for a plain file name: no folder, no drive letter, no control character (the study stores names only; the files stay in the browser). */
export function plainFileName(name) {
  return typeof name === "string" && name.length >= 1 && name.length <= LIMITS.maxFileNameChars && !/[\\/:*?"<>|]/.test(name) && !CONTROL_RE.test(name)
    && name !== "." && name !== ".." && !/^\s|\s$/.test(name) && !/\.$/.test(name);
}

/**
 * Checks a study (an object from the editor or from a study file) and returns {ok, errors, study}. `errors` are plain sentences for the person who wrote the
 * study. `study` is the cleaned copy (unknown keys are dropped) and exists only when ok.
 *   { version:1, title, order:"fixed"|"shuffle"|"blocks", seed, blank_ms, fixation_ms, flash,
 *     items:[{id, kind:"text"|"colour"|"image"|"video", text | colour | file, duration_ms | until:"key"|"end", group?, interval_ms?}] }
 */
export function validateStudy(raw) {
  const errors = [];
  const bad = (m) => { if (errors.length < 30) errors.push(m); };
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return { ok: false, errors: ["The study is not a list of settings and items."], study: null };
  const study = { version: 1, title: "", order: "fixed", seed: 1, blank_ms: 500, fixation_ms: 0, flash: true, items: [] };
  if (raw.version !== undefined && raw.version !== 1) bad("This study file is from a different version of GazeWake and cannot be read.");
  if (raw.title !== undefined) {
    if (typeof raw.title !== "string" || raw.title.length > LIMITS.maxTitleChars || CONTROL_RE.test(raw.title)) bad(`The title must be text of at most ${LIMITS.maxTitleChars} characters.`);
    else study.title = raw.title.trim();
  }
  if (raw.order !== undefined) {
    if (!ORDERS.includes(raw.order)) bad("The order must be 'fixed' (as written), 'shuffle' or 'blocks'.");
    else study.order = raw.order;
  }
  if (raw.seed !== undefined) {
    if (!isInt(raw.seed, 0, LIMITS.maxSeed)) bad(`The seed must be a whole number from 0 to ${LIMITS.maxSeed}.`);
    else study.seed = raw.seed;
  }
  if (raw.blank_ms !== undefined) {
    if (!isInt(raw.blank_ms, 0, LIMITS.maxIntervalMs)) bad(`The blank time between items must be a whole number of milliseconds from 0 to ${LIMITS.maxIntervalMs}.`);
    else study.blank_ms = raw.blank_ms;
  }
  if (raw.fixation_ms !== undefined) {
    if (!isInt(raw.fixation_ms, 0, LIMITS.maxFixationMs)) bad(`The fixation cross time must be a whole number of milliseconds from 0 to ${LIMITS.maxFixationMs}.`);
    else study.fixation_ms = raw.fixation_ms;
  }
  if (raw.flash !== undefined) {
    if (typeof raw.flash !== "boolean") bad("The start and end flash must be switched on or off.");
    else study.flash = raw.flash;
  }
  if (!Array.isArray(raw.items) || raw.items.length === 0) bad("The study needs at least one item.");
  else if (raw.items.length > LIMITS.maxItems) bad(`The study has ${raw.items.length} items; at most ${LIMITS.maxItems} are allowed.`);
  else {
    const seen = new Set();
    raw.items.forEach((r, i) => {
      const where = `Item ${i + 1}`;
      if (!r || typeof r !== "object" || Array.isArray(r)) return bad(`${where} is not a set of settings.`);
      const it = {};
      if (typeof r.id !== "string" || !ID_RE.test(r.id)) bad(`${where} needs a name of 1 to ${LIMITS.maxIdChars} letters, digits, dots, dashes or underscores.`);
      else if (seen.has(r.id)) bad(`${where}: the name ${r.id} is used twice.`);
      else { seen.add(r.id); it.id = r.id; }
      const name = typeof r.id === "string" && ID_RE.test(r.id) ? `${where} (${r.id})` : where;
      if (!KINDS.includes(r.kind)) bad(`${name}: the kind must be text, colour, image or video.`);
      else it.kind = r.kind;
      if (it.kind === "text") {
        if (typeof r.text !== "string" || r.text.trim() === "" || r.text.length > LIMITS.maxTextChars || CONTROL_RE.test(r.text)) bad(`${name}: the text must be 1 to ${LIMITS.maxTextChars} characters.`);
        else it.text = r.text;
      } else if (it.kind === "colour") {
        if (typeof r.colour !== "string" || !COLOUR_RE.test(r.colour)) bad(`${name}: the colour must be written like #808080.`);
        else it.colour = r.colour.toLowerCase();
      } else if (it.kind === "image" || it.kind === "video") {
        if (!plainFileName(r.file)) bad(`${name}: the file must be a plain file name without a folder or drive letter.`);
        else it.file = r.file;
      }
      const hasMs = r.duration_ms !== undefined && r.duration_ms !== null;
      const hasUntil = r.until !== undefined && r.until !== null;
      if (hasMs && hasUntil) bad(`${name}: give either a time in milliseconds or 'until', not both.`);
      else if (hasMs) {
        if (!isInt(r.duration_ms, LIMITS.minDurationMs, LIMITS.maxDurationMs)) bad(`${name}: the time on screen must be a whole number of milliseconds from ${LIMITS.minDurationMs} to ${LIMITS.maxDurationMs}.`);
        else it.duration_ms = r.duration_ms;
      } else if (hasUntil) {
        if (r.until !== "key" && r.until !== "end") bad(`${name}: 'until' must be 'key' (until a key is pressed) or 'end' (until a video ends).`);
        else if (r.until === "end" && it.kind !== "video") bad(`${name}: 'until end' only works for a video.`);
        else it.until = r.until;
      } else if (it.kind === "video") it.until = "end";
      else bad(`${name}: say how long it stays on screen (milliseconds, or until a key is pressed).`);
      if (r.group !== undefined && r.group !== null && r.group !== "") {
        if (typeof r.group !== "string" || r.group.length > LIMITS.maxGroupChars || CONTROL_RE.test(r.group)) bad(`${name}: the group must be text of at most ${LIMITS.maxGroupChars} characters.`);
        else it.group = r.group;
      }
      if (r.interval_ms !== undefined && r.interval_ms !== null) {
        if (!isInt(r.interval_ms, 0, LIMITS.maxIntervalMs)) bad(`${name}: the blank time after it must be a whole number of milliseconds from 0 to ${LIMITS.maxIntervalMs}.`);
        else it.interval_ms = r.interval_ms;
      }
      study.items.push(it);
    });
  }
  return errors.length ? { ok: false, errors, study: null } : { ok: true, errors: [], study };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the plan: the study as a list of steps
// ---------------------------------------------------------------------------------------------------------------------------------
/**
 * The steps of a run. A step is {index, kind:"blank"|"fixation"|"flash"|"stimulus", id, role?, item?, mode:"ms"|"frames"|"key"|"end", ms?, frames?, logged}.
 * "logged": the step always writes its own records (stimuli and flashes); a blank or a fixation writes one only when it was flagged (an exception).
 * Order: a blank lead-in, the start flash and a blank (if the study has the flash), then for every item [fixation cross] - item - blank, then a blank and the end flash.
 */
export function buildPlan(study) {
  const ordered = orderItems(study);
  const steps = [];
  const push = (s) => { s.index = steps.length; steps.push(s); return s; };
  const blank = (ms, role) => { if (ms > 0) push({ kind: "blank", id: "blank", role, mode: "ms", ms, logged: false }); };
  blank(TIMING.leadBlankMs, "lead");
  if (study.flash) { push({ kind: "flash", id: "FLASH_START", role: "start", mode: "frames", frames: TIMING.flashFrames, logged: true }); blank(TIMING.afterFlashBlankMs, "after_flash"); }
  for (const item of ordered) {
    if (study.fixation_ms > 0) push({ kind: "fixation", id: "fixation", role: "cross", mode: "ms", ms: study.fixation_ms, logged: false });
    const s = { kind: "stimulus", id: item.id, item, logged: true };
    if (item.until) { s.mode = item.until; } else { s.mode = "ms"; s.ms = item.duration_ms; }
    push(s);
    blank(item.interval_ms !== undefined ? item.interval_ms : study.blank_ms, "between");
  }
  if (study.flash) {
    blank(TIMING.endBlankMs, "end");
    push({ kind: "flash", id: "FLASH_END", role: "end", mode: "frames", frames: TIMING.flashFrames, logged: true });
    blank(500, "after_end");
  }
  return { steps, order_ids: ordered.map((i) => i.id), stimuli: ordered.length };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the size of the log: a worst case from the study, worked out before the run starts
// ---------------------------------------------------------------------------------------------------------------------------------
const WORST_NUMBER = 1234567890.123;          // as many digits as a run of several days has
const WORST_WALL = "1900000000000000000";

function worstOn(id, kind) {
  return JSON.stringify({ type: "on", step: 99999, id, kind, frame_no: 99999999, raf_perf_ms: WORST_NUMBER, dom_perf_ms: WORST_NUMBER, dom_wall_ns: WORST_WALL, planned_frames: 99999999 });
}
function worstOff(id, kind) {
  const ev = { type: "off", step: 99999, id, frame_no: 99999999, raf_perf_ms: WORST_NUMBER, dom_perf_ms: WORST_NUMBER, dom_wall_ns: WORST_WALL, next_raf_perf_ms: WORST_NUMBER,
    planned_frames: 99999999, actual_frames: 99999999, actual_duration_ms: WORST_NUMBER, action: "advance", action_perf_ms: WORST_NUMBER, max_gap_ms: WORST_NUMBER,
    hidden_ms: WORST_NUMBER, flags: FLAGS.slice() };
  if (kind === "video") {
    ev.video = { callbacks: 99999999, first_media_time_s: WORST_NUMBER, last_media_time_s: WORST_NUMBER, first_presented_frames: 99999999, last_presented_frames: 99999999,
      missed_total: 99999999, events_logged: 25, events_dropped: 99999999, first_now_perf_ms: WORST_NUMBER, first_presentation_perf_ms: WORST_NUMBER,
      first_expected_display_perf_ms: WORST_NUMBER };
  }
  return JSON.stringify(ev);
}
const WORST_BLANK = JSON.stringify({ type: "blank", step: 99999, role: "after_flash", frame_no: 99999999, raf_perf_ms: WORST_NUMBER, off_raf_perf_ms: WORST_NUMBER, planned_frames: 99999999,
  actual_frames: 99999999, actual_duration_ms: WORST_NUMBER, max_gap_ms: WORST_NUMBER, hidden_ms: WORST_NUMBER, flags: FLAGS.slice() });
const WORST_GAP = JSON.stringify({ type: "gap", frame_no: 99999999, raf_perf_ms: WORST_NUMBER, gap_ms: WORST_NUMBER, during: "x".repeat(LIMITS.maxIdChars) });
const WORST_VIDEO_EVENT = JSON.stringify({ type: "video_gap", id: "x".repeat(LIMITS.maxIdChars), now_perf_ms: WORST_NUMBER, media_time_s: WORST_NUMBER, presented_frames: 99999999, missed: 99999999 });
const WORST_PAUSE = JSON.stringify({ type: "pause", step: 99999, id: "x".repeat(LIMITS.maxIdChars), hidden_perf_ms: WORST_NUMBER, visible_perf_ms: WORST_NUMBER, resumed_perf_ms: WORST_NUMBER, paused_ms: WORST_NUMBER });
const WORST_CLOCK = JSON.stringify({ type: "clock", read_perf_ms: WORST_NUMBER, read_wall_ns: WORST_WALL, step_ms: WORST_NUMBER });
const WORST_REFRESH = JSON.stringify({ type: "refresh", raf_perf_ms: WORST_NUMBER, interval_ms: WORST_NUMBER, gaps_used: 99999999, min_gap_ms: WORST_NUMBER, max_gap_ms: WORST_NUMBER, reason: "changed" });
const WORST_PART = JSON.stringify({ type: "part", n: 99999, sent_perf_ms: WORST_NUMBER, bytes: 99999999, records: 99999999, during: "leaving" });
const WORST_END = JSON.stringify({ type: "end", outcome: "complete", ended_perf_ms: WORST_NUMBER, summary: { callbacks: 99999999 }, padding: "x".repeat(2200) });
const PART_WRAP = utf8Length('{"n":99999,"events":[]}') + 1;
// what the server adds to the records when it counts the assembled log (stimulus_store._assembled_size): the header, and the frame of {"header":..,"events":[..],"status":".."}
const WORST_DISPLAY = { refresh_interval_ms: WORST_NUMBER, refresh_estimate_callbacks: 99999999, window_width_px: 99999, window_height_px: 99999, screen_width_px: 99999, screen_height_px: 99999,
  device_pixel_ratio: 9.123456789012, fullscreen: true, browser: "\u20ac".repeat(80), os: "\u20ac".repeat(80) };
const LOG_FRAME = utf8Length('{"header":,"events":[],"status":"complete"}') + 2;

/** The size in bytes of the header of the log as compact JSON (the study, the planned order, the display facts at their longest, a label at its longest). */
function headerBytes(study, plan) {
  const header = { format: 1, wording: WORDING, study, plan: { order_ids: plan.order_ids, stimuli: plan.stimuli, steps: plan.steps.length }, display: WORST_DISPLAY,
    label: "\u20ac".repeat(LIMITS.maxLabelChars), time_origin_wall_ns: WORST_WALL, started_perf_ms: WORST_NUMBER };
  return utf8Length(JSON.stringify(header)) + LOG_FRAME;
}

/**
 * The most the log of this study can take, in bytes, before a single record is written: every stimulus with the longest numbers and every flag, every capped
 * kind of exception at its cap, the parts' wrappers, and the header (the study itself and the planned order). The run itself keeps to the same caps (see createPresentation),
 * so the log of a real run is below this.
 * -> {bytes, items, per_item_bytes, warn, refuse} (warn above BUDGET.warnBytes, refuse above BUDGET.refuseBytes).
 */
export function estimateLogBytes(study, partLimit = BUDGET.partLimitDefault) {
  const plan = buildPlan(study);
  let bytes = 0;
  let stimuli = 0;
  for (const s of plan.steps) {
    if (s.kind === "stimulus") { stimuli++; bytes += utf8Length(worstOn(s.id, s.item.kind)) + utf8Length(worstOff(s.id, s.item.kind)) + 2; }
    else if (s.kind === "flash") bytes += utf8Length(worstOn(s.id, "flash")) + utf8Length(worstOff(s.id, "flash")) + 2;
  }
  const T = TIMING;
  bytes += (utf8Length(WORST_GAP) + 1) * T.maxGapEvents + (utf8Length(WORST_BLANK) + 1) * T.maxBlankEvents + (utf8Length(WORST_VIDEO_EVENT) + 1) * T.maxVideoEventsPerRun
    + (utf8Length(WORST_PAUSE) + 1) * T.maxPauseEvents + (utf8Length(WORST_CLOCK) + 1) * T.maxClockEvents + (utf8Length(WORST_REFRESH) + 1) * T.maxRefreshEvents
    + (utf8Length(WORST_PART) + 1) * partLimit + utf8Length(WORST_END) + 1 + PART_WRAP * partLimit;
  const per = stimuli ? Math.ceil(bytes / (stimuli + 2)) : 0;
  bytes += headerBytes(study, plan);                                // the server keeps the whole log, header included, below its limit
  return { bytes, items: study.items.length, per_item_bytes: per, warn: bytes > BUDGET.warnBytes, refuse: bytes > BUDGET.refuseBytes };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the log keeper: records in, numbered parts out. A part is written once, as text, and sent again byte for byte if it has to be.
// ---------------------------------------------------------------------------------------------------------------------------------
export function createLogKeeper(options = {}) {
  const maxPart = options.partMaxBytes || BUDGET.partMaxBytes;
  const keepalive = options.unsavedWarnBytes || BUDGET.unsavedWarnBytes;
  const all = [];                    // the text of every record, in order (the whole log, for "Save a copy")
  let waiting = [];                  // texts not yet in a part
  let waitingBytes = 0;
  const parts = [];                  // {n, text, bytes, records, acked}
  let nextN = 0;
  let totalBytes = 0;

  function add(record) {
    const text = JSON.stringify(record);
    const b = utf8Length(text) + 1;
    all.push(text);
    waiting.push({ text, b });
    waitingBytes += b;
    totalBytes += b;
    return b;
  }
  function makePart(batch) {
    const text = `{"n":${nextN},"events":[${batch.map((x) => x.text).join(",")}]}`;
    const part = { n: nextN, text, bytes: utf8Length(text), records: batch.length, acked: false };
    nextN++;
    parts.push(part);
    return part;
  }
  /** Moves everything that is waiting into new parts (none is larger than the limit unless one record is). Returns the new parts. */
  function cut() {
    const made = [];
    let batch = [];
    let size = 0;
    for (const x of waiting) {
      if (batch.length && size + x.b > maxPart) { made.push(makePart(batch)); batch = []; size = 0; }
      batch.push(x);
      size += x.b;
    }
    if (batch.length) made.push(makePart(batch));
    waiting = [];
    waitingBytes = 0;
    return made;
  }
  const pending = () => parts.filter((p) => !p.acked);
  const unsentBytes = () => waitingBytes + pending().reduce((s, p) => s + p.bytes, 0);
  return {
    add, cut, pending,
    ack(n) { const p = parts.find((q) => q.n === n); if (p) p.acked = true; },
    unsentBytes,
    waitingBytes: () => waitingBytes,
    partsMade: () => nextN,
    totalBytes: () => totalBytes,
    count: () => all.length,
    /** The mirror of the annotation store's rule: leaving now would lose log records when something is unsaved AND saving is failing or the rest is too big to
     * be sent so that it outlives the page. (The page makes no claim that anything is delivered after it is closed.) */
    wouldLoseWork({ stale = false, failing = false } = {}) { const u = unsentBytes(); return u > 0 && (stale || failing || u >= keepalive); },
    /** The whole log of this run as text (for "Save a copy"): the run's header, then every record in order. */
    copyText(header) { return `{"header":${JSON.stringify(header)},"events":[${all.join(",")}]}`; },
    records() { return all.map((t) => JSON.parse(t)); },
  };
}

/** True when a part should be cut now: nothing is on screen (the caller only asks in a blank interval), enough is waiting or enough time passed, and the part limit leaves room. */
export function checkpointDue({ waitingBytes, sinceLastMs, partsMade, partLimit }) {
  if (waitingBytes <= 0) return false;
  if (partsMade >= partLimit - 2) return false;                      // the last two numbers are kept for the end of the run
  return waitingBytes >= BUDGET.partMinBytes || sinceLastMs >= BUDGET.flushEveryMs;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the timing check and its pattern
// ---------------------------------------------------------------------------------------------------------------------------------
/** The pattern of the timing check: two greys that differ by about 0.07 in relative luminance (the general-flash rule of WCAG 2.3.1 starts at 0.10), changing
 * every `hold_ms` (a pair of changes once a second), for `frames` frame callbacks. The callbacks are what is measured; a hard flash adds nothing to that. */
export const TIMING_CHECK = Object.freeze({ frames: 600, colours: Object.freeze(["#707070", "#858585"]), hold_ms: 500 });

/** From the time stamps of the callbacks of a timing check: {callbacks, refresh_ms, median_ms, p95_ms, max_ms, gaps_over_1p5x}. */
export function timingCheckStats(stamps) {
  const gaps = [];
  for (let i = 1; i < stamps.length; i++) gaps.push(stamps[i] - stamps[i - 1]);
  if (!gaps.length) return { callbacks: stamps.length, refresh_ms: null, median_ms: null, p95_ms: null, max_ms: null, gaps_over_1p5x: 0 };
  const med = median(gaps);
  return { callbacks: stamps.length, refresh_ms: r3(med), median_ms: r3(med), p95_ms: r3(quantile(gaps, 0.95)), max_ms: r3(Math.max(...gaps)),
    gaps_over_1p5x: gaps.filter((g) => g > TIMING.gapFactor * med).length };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the scheduler
// ---------------------------------------------------------------------------------------------------------------------------------
/**
 * createPresentation({plan, raf, cancel, now, wall, show, hide, log, hooks, timing, autoResume}) -> controller
 *   raf(cb) -> handle; cb(timeStamp) runs in the next frame.  cancel(handle).
 *   now() -> the browser clock in ms (read right after a change).  wall() -> the PC clock in whole ms since 1970.
 *   show(step, info) shows the step (blank: clears the stage); it may return {late: true} or {flags:[...]}.  hide(step) takes it away.
 *   log(record) takes one log record (a plain object).
 *   hooks: onWarm({refresh_ms}), onBlank({step, ms}) (a chance to save), onPause({step}), onResume({step}), onStep({step, index}), onDone(summary).
 * controller: start(), stop(), advance(), resume(), proceed-free; noteVideoFrame(meta), noteVideoEnded(), pageHidden(), pageVisible(), state(), summary().
 */
export function createPresentation(opts) {
  const { plan, raf, now, wall, show, hide, log } = opts;
  const cancel = opts.cancel || (() => {});
  const hooks = opts.hooks || {};
  const T = Object.assign({}, TIMING, opts.timing || {});

  let phase = "idle";                // idle | warmup | run | paused | complete | stopped
  let handle = null;
  let frameNo = 0;
  let callbacks = 0;
  let lastTs = null;
  let skipGap = false;
  let warmGaps = [];
  let refresh = null;
  let recent = [];
  let cur = null;
  let stepIndex = -1;
  let pendingOff = null;           // the 'off' record of the step that just ended: it waits for the next callback, whose stamp it carries
  let held = [];                   // 'on' records written while pendingOff waits: they follow it, so that the log keeps the order of events
  let prevPair = null;
  let lastClockPerf = null;
  let hiddenAt = null;
  let visibleAt = null;
  let startedPerf = null;
  let endedPerf = null;

  const gapStats = { n: 0, sum: 0, max: 0, values: [], truncated: false };
  const counts = { gapEvents: 0, gapsNotLogged: 0, gapsOver: 0, blankEvents: 0, blankNotLogged: 0, videoEvents: 0, videoNotLogged: 0, pauseEvents: 0, clockEvents: 0,
    refreshEvents: 0, stimuli: 0, stimuliFlagged: 0, hiddenMs: 0, videoMissed: 0, videoItems: 0 };
  const flagCounts = {};
  const refreshHistory = [];

  function emit(rec) { log(rec); }

  function readPair() {
    const perf = now();
    const wallMs = wall();
    return { perf, wallMs };
  }

  /** Checks a new pair of readings against the one before: returns the step in ms (PC clock moved against the browser clock), or 0. */
  function pairStep(pair) {
    let step = 0;
    if (prevPair) {
      const d = (pair.wallMs - prevPair.wallMs) - (pair.perf - prevPair.perf);
      if (Math.abs(d) > T.clockStepMs) step = d;
    }
    prevPair = pair;
    return step;
  }

  function logClock(pair, stepMs, force) {
    const due = lastClockPerf === null || pair.perf - lastClockPerf >= T.clockEveryMs || stepMs !== 0 || force;
    if (!due) return;
    lastClockPerf = pair.perf;
    if (counts.clockEvents >= T.maxClockEvents) return;
    counts.clockEvents++;
    emit({ type: "clock", read_perf_ms: r3(pair.perf), read_wall_ns: wallNs(pair.wallMs), step_ms: stepMs === 0 ? null : r3(stepMs) });
  }

  function flag(name) { if (cur) cur.flags.add(name); }

  /** Writes the waiting 'off' record (with the stamp of the callback that followed the change, or none) and then the records that waited behind it. */
  function flushPending(nextTs) {
    if (!pendingOff) return;
    if (nextTs !== null) pendingOff.next_raf_perf_ms = r3(nextTs);
    emit(pendingOff);
    pendingOff = null;
    const later = held;
    held = [];
    for (const r of later) emit(r);
  }

  // ---- gaps between callbacks
  function recordGap(ts, gap) {
    if (phase === "warmup") { warmGaps.push(gap); return; }
    if (phase === "paused") return;
    gapStats.n++; gapStats.sum += gap; if (gap > gapStats.max) gapStats.max = gap;
    if (gapStats.values.length < T.maxGapValues) gapStats.values.push(gap); else gapStats.truncated = true;
    if (refresh !== null && gap > T.gapFactor * refresh) {
      counts.gapsOver++;
      if (cur) { cur.flags.add("frame_gap_gt_1p5x"); cur.gaps++; if (gap > cur.maxGap) cur.maxGap = gap; }
      if (counts.gapEvents < T.maxGapEvents) { counts.gapEvents++; emit({ type: "gap", frame_no: frameNo, raf_perf_ms: r3(ts), gap_ms: r3(gap), during: cur ? cur.step.id : null }); }
      else counts.gapsNotLogged++;
    }
    if (refresh !== null) {
      recent.push(gap);
      if (recent.length > T.refreshWindow) recent.shift();
      if (recent.length >= T.refreshWindow) {
        const med = median(recent);
        // a change is taken as real only when the window has SETTLED: the quarter and three quarters points lie near the median too (in the middle of a switch from
        // one rate to another the median lies between the two rates and means nothing)
        const settled = Math.abs(quantile(recent, 0.25) - med) / med <= T.refreshChange && Math.abs(quantile(recent, 0.75) - med) / med <= T.refreshChange;
        if (settled && Math.abs(med - refresh) / refresh > T.refreshChange) {
          flag("refresh_changed");
          const old = refresh;
          refresh = med;                                        // (the median, not the mean of the window: at the moment of a change the window still holds gaps of the old rate; the run is flagged refresh_changed, and planned frame counts after it are marked as not applying)
          refreshHistory.push({ from_ms: r3(old), to_ms: r3(med) });
          if (counts.refreshEvents < T.maxRefreshEvents) {
            counts.refreshEvents++;
            emit({ type: "refresh", raf_perf_ms: r3(ts), interval_ms: r3(med), gaps_used: recent.length, min_gap_ms: r3(Math.min(...recent)), max_gap_ms: r3(Math.max(...recent)), reason: "changed" });
          }
          recent = [];
        }
      }
    }
  }

  // ---- steps
  function startNextStep(ts) {
    stepIndex++;
    if (stepIndex >= plan.steps.length) { finish("complete", ts); return; }
    const step = plan.steps[stepIndex];
    cur = { step, index: stepIndex, flags: new Set(), gaps: 0, maxGap: 0, hiddenMs: 0, planned: null, deadline: Infinity, advance: false, endSignal: false, actionPerf: null,
      onTs: ts, onFrame: frameNo, pausedFrames: 0, onDomPerf: 0, video: null };
    let info = show(step, { frame_no: frameNo }) || {};
    const pair = readPair();
    const stepMs = pairStep(pair);
    if (stepMs !== 0) cur.flags.add("clock_step");
    logClock(pair, stepMs, false);
    cur.onDomPerf = pair.perf;
    if (info.late) cur.flags.add("decode_late");
    if (info.failed) failStep();                                   // the file cannot be shown or played
    if (Array.isArray(info.flags)) for (const f of info.flags) if (FLAGS.includes(f)) cur.flags.add(f);
    if (step.mode === "ms" || step.mode === "frames") {
      if (step.mode === "ms") {
        const r = roundFrames(step.ms, refresh);
        cur.planned = r.frames;
        if (r.short) cur.flags.add("short_one_frame");
      } else cur.planned = step.frames;
      cur.deadline = ts + cur.planned * refresh - refresh / 2;
    }
    if (step.kind === "stimulus" && step.item.kind === "video") { cur.video = newVideoState(); counts.videoItems++; }
    if (step.logged) {
      const on = { type: "on", step: step.index, id: step.id, kind: step.kind === "stimulus" ? step.item.kind : step.kind, frame_no: frameNo, raf_perf_ms: r3(ts), dom_perf_ms: r3(pair.perf),
        dom_wall_ns: wallNs(pair.wallMs), planned_frames: cur.planned };
      if (step.mode === "key" || step.mode === "end") on.until = step.mode;
      if (pendingOff) held.push(on); else emit(on);
    }
    if (hooks.onStep) hooks.onStep({ step, index: stepIndex });
    if (step.kind === "blank" && step.ms >= T.checkpointMinBlankMs && hooks.onBlank) hooks.onBlank({ step, ms: step.ms });
  }

  /** The picture or video of the step that is on cannot be shown or played: the step is flagged, and one that waits for the end of a video is ended in the next callback. */
  function failStep() {
    if (!cur) return;
    cur.flags.add("decode_late");
    if (cur.step.mode === "end") cur.endSignal = true;
  }

  function newVideoState() {
    return { callbacks: 0, firstMedia: null, lastMedia: null, firstPresented: null, lastPresented: null, missed: 0, logged: 0, dropped: 0, firstNow: null, firstPresentation: null,
      firstExpected: null };
  }

  function endCurrent(ts, action) {
    const c = cur;
    const step = c.step;
    hide(step, { frame_no: frameNo });
    const pair = readPair();
    const stepMs = pairStep(pair);
    if (stepMs !== 0) c.flags.add("clock_step");
    logClock(pair, stepMs, false);
    const actualFrames = frameNo - c.onFrame - c.pausedFrames;
    if (c.planned !== null && actualFrames !== c.planned && action !== "stopped") c.flags.add("frame_count_differs");
    const flags = FLAGS.filter((f) => c.flags.has(f));
    const dur = ts === null ? null : ts - c.onTs;
    for (const f of flags) flagCounts[f] = (flagCounts[f] || 0) + 1;
    if (step.kind === "stimulus" || step.kind === "flash") { counts.stimuli++; if (flags.length) counts.stimuliFlagged++; }
    if (step.logged) {
      const off = { type: "off", step: step.index, id: step.id, frame_no: frameNo, raf_perf_ms: r3(ts), dom_perf_ms: r3(pair.perf), dom_wall_ns: wallNs(pair.wallMs), next_raf_perf_ms: null,
        planned_frames: c.planned, actual_frames: actualFrames, actual_duration_ms: r3(dur), action, flags };
      if (c.actionPerf !== null) off.action_perf_ms = r3(c.actionPerf);
      if (c.gaps) off.max_gap_ms = r3(c.maxGap);
      if (c.hiddenMs) off.hidden_ms = r3(c.hiddenMs);
      if (c.video) off.video = videoSummary(c.video);
      flushPending(null);
      pendingOff = off;
    } else if (flags.length) {
      if (counts.blankEvents < T.maxBlankEvents) {
        counts.blankEvents++;
        const ev = { type: "blank", step: step.index, role: step.role, frame_no: c.onFrame, raf_perf_ms: r3(c.onTs), off_raf_perf_ms: r3(ts), planned_frames: c.planned, actual_frames: actualFrames,
          actual_duration_ms: r3(dur), flags };
        if (c.gaps) ev.max_gap_ms = r3(c.maxGap);
        if (c.hiddenMs) ev.hidden_ms = r3(c.hiddenMs);
        emit(ev);
      } else counts.blankNotLogged++;
    }
    cur = null;
  }

  function videoSummary(v) {
    const s = { callbacks: v.callbacks, first_media_time_s: r3(v.firstMedia), last_media_time_s: r3(v.lastMedia), first_presented_frames: v.firstPresented, last_presented_frames: v.lastPresented,
      missed_total: v.missed, events_logged: v.logged, events_dropped: v.dropped, first_now_perf_ms: r3(v.firstNow), first_presentation_perf_ms: r3(v.firstPresentation),
      first_expected_display_perf_ms: r3(v.firstExpected) };
    return s;
  }

  function runFrame(ts) {
    if (!cur) return;
    const s = cur.step;
    let due = false;
    let action = "timeout";
    if (s.mode === "key") { due = cur.advance; action = "advance"; }
    else if (s.mode === "end") { due = cur.endSignal; action = "ended"; }
    else due = ts >= cur.deadline;
    if (due) { endCurrent(ts, action); startNextStep(ts); }
  }

  function onFrame(ts) {
    handle = null;
    if (phase === "idle" || phase === "complete" || phase === "stopped") return;
    frameNo++;
    callbacks++;
    if (phase === "paused" && cur) cur.pausedFrames++;                       // the stimulus is not on screen while the run is paused: these callbacks are not its frames
    flushPending(ts);
    const gap = lastTs !== null && !skipGap ? ts - lastTs : null;
    skipGap = false;
    lastTs = ts;
    if (gap !== null) recordGap(ts, gap);
    if (phase === "warmup") {
      if (warmGaps.length >= T.warmupGaps) {
        refresh = estimateRefresh(warmGaps);
        counts.refreshEvents++;
        emit({ type: "refresh", raf_perf_ms: r3(ts), interval_ms: r3(refresh), gaps_used: warmGaps.length, min_gap_ms: r3(Math.min(...warmGaps)), max_gap_ms: r3(Math.max(...warmGaps)), reason: "warmup" });
        phase = "run";
        if (hooks.onWarm) hooks.onWarm({ refresh_ms: refresh, gaps_used: warmGaps.length });
        startNextStep(ts);
      }
    } else if (phase === "run") runFrame(ts);
    if (handle === null && (phase === "warmup" || phase === "run" || phase === "paused")) handle = raf(onFrame);
  }

  function finish(outcome, ts) {
    if (phase === "complete" || phase === "stopped") return;
    if (hiddenAt !== null) {                                     // stopped while the window was hidden or the run was paused: the pause has no end, and the record says so
      const gone = now() - hiddenAt;
      counts.hiddenMs += gone;
      if (cur) { cur.flags.add("page_hidden"); cur.hiddenMs += gone; }
      if (counts.pauseEvents < T.maxPauseEvents) {
        counts.pauseEvents++;
        emit({ type: "pause", step: cur ? cur.step.index : null, id: cur ? cur.step.id : null, hidden_perf_ms: r3(hiddenAt), visible_perf_ms: r3(visibleAt), resumed_perf_ms: null, paused_ms: r3(gone) });
      }
      hiddenAt = null;
    }
    if (cur) endCurrent(outcome === "stopped" ? null : ts, outcome === "stopped" ? "stopped" : "timeout");
    flushPending(null);
    const pair = readPair();
    pairStep(pair);
    logClock(pair, 0, true);
    endedPerf = pair.perf;
    phase = outcome;
    if (handle !== null) { cancel(handle); handle = null; }
    const sum = summary();
    emit({ type: "end", outcome, ended_perf_ms: r3(pair.perf), summary: sum });
    if (hooks.onDone) hooks.onDone(sum);
  }

  function summary() {
    const v = gapStats.values;
    return {
      outcome: phase === "complete" || phase === "stopped" ? phase : "running",
      callbacks, refresh_ms: r3(refresh), refresh_changes: refreshHistory.slice(0, 20),
      interval_ms: { n: gapStats.n, median: r3(median(v)), p95: r3(quantile(v, 0.95)), max: r3(gapStats.max), truncated: gapStats.truncated },
      frame_gaps: { count: counts.gapsOver, logged: counts.gapEvents, not_logged: counts.gapsNotLogged },
      stimuli_shown: counts.stimuli, stimuli_flagged: counts.stimuliFlagged, flag_counts: Object.assign({}, flagCounts),
      hidden_ms_total: r3(counts.hiddenMs), blank_events_not_logged: counts.blankNotLogged,
      video: { items: counts.videoItems, missed_total: counts.videoMissed, events_logged: counts.videoEvents, events_not_logged: counts.videoNotLogged },
      started_perf_ms: r3(startedPerf), ended_perf_ms: r3(endedPerf),
    };
  }

  const api = {
    start() {
      if (phase !== "idle") return;
      phase = "warmup";
      startedPerf = now();
      const pair = readPair();
      pairStep(pair);
      logClock(pair, 0, true);
      handle = raf(onFrame);
    },
    /** The person (or a test) says "go on": a step that waits for a key ends in the next callback. Returns true if it was waiting. */
    advance() {
      if (phase !== "run" || !cur || cur.step.mode !== "key") return false;
      if (!cur.advance) { cur.advance = true; cur.actionPerf = now(); }
      return true;
    },
    stop() { finish("stopped", lastTs); },
    pageHidden() {
      if (hiddenAt !== null) return;
      hiddenAt = now();
      if (phase === "warmup") { warmGaps = []; lastTs = null; }
      else if (phase === "run" && cur) cur.flags.add("page_hidden");
    },
    pageVisible() {
      if (hiddenAt === null) return;
      visibleAt = now();
      if (phase === "run") {
        phase = "paused";
        if (hooks.onPause) hooks.onPause({ step: cur ? cur.step : null });
        if (opts.autoResume) api.resume();
      } else if (phase !== "paused") { hiddenAt = null; visibleAt = null; }   // (a run that is already paused keeps the FIRST hide: the pause lasts until the person goes on)
    },
    /** After a pause (the window was hidden): the run goes on and the step that was on gets the time it still had. */
    resume() {
      if (phase !== "paused") return;
      const resumed = now();
      if (hiddenAt === null) hiddenAt = visibleAt !== null ? visibleAt : resumed;      // (cannot happen: a pause always starts with a hide; the pause is then counted from the last reading)
      const pausedMs = resumed - hiddenAt;
      counts.hiddenMs += pausedMs;
      if (cur) { cur.deadline += pausedMs; cur.hiddenMs += pausedMs; cur.flags.add("page_hidden"); }
      if (counts.pauseEvents < T.maxPauseEvents) {
        counts.pauseEvents++;
        emit({ type: "pause", step: cur ? cur.step.index : null, id: cur ? cur.step.id : null, hidden_perf_ms: r3(hiddenAt), visible_perf_ms: r3(visibleAt), resumed_perf_ms: r3(resumed), paused_ms: r3(pausedMs) });
      }
      hiddenAt = null; visibleAt = null;
      skipGap = true;
      phase = "run";
      if (hooks.onResume) hooks.onResume({ step: cur ? cur.step : null });
      if (handle === null) handle = raf(onFrame);
    },
    /** One call of the video's own frame callback: {now_perf_ms, presentation_perf_ms, expected_display_perf_ms, media_time_s, presented_frames}. */
    noteVideoFrame(meta) {
      const v = cur && cur.video;
      if (!v) return;
      v.callbacks++;
      if (v.firstMedia === null) {
        v.firstMedia = meta.media_time_s; v.firstPresented = meta.presented_frames; v.firstNow = meta.now_perf_ms;
        v.firstPresentation = meta.presentation_perf_ms === undefined ? null : meta.presentation_perf_ms;
        v.firstExpected = meta.expected_display_perf_ms === undefined ? null : meta.expected_display_perf_ms;
      } else if (Number.isFinite(meta.presented_frames) && Number.isFinite(v.lastPresented) && meta.presented_frames - v.lastPresented > 1) {
        const missed = meta.presented_frames - v.lastPresented - 1;
        v.missed += missed;
        counts.videoMissed += missed;
        cur.flags.add("video_frames_missed");
        if (v.logged < T.maxVideoEventsPerItem && counts.videoEvents < T.maxVideoEventsPerRun) {
          v.logged++; counts.videoEvents++;
          emit({ type: "video_gap", id: cur.step.id, now_perf_ms: r3(meta.now_perf_ms), media_time_s: r3(meta.media_time_s), presented_frames: meta.presented_frames, missed });
        } else { v.dropped++; counts.videoNotLogged++; }
      }
      v.lastMedia = meta.media_time_s;
      if (Number.isFinite(meta.presented_frames)) v.lastPresented = meta.presented_frames;
    },
    noteVideoEnded() { if (cur && cur.step.mode === "end") cur.endSignal = true; },
    /** The file of the step on screen failed (the browser could not play it): flagged, and a step that waits for the video's end is ended. */
    noteVideoFailed() { failStep(); },
    state() { return { phase, index: stepIndex, step: cur ? cur.step : null, refresh_ms: refresh, frame_no: frameNo, callbacks, shown: !!cur && cur.step.kind === "stimulus" }; },
    summary,
  };
  return api;
}
