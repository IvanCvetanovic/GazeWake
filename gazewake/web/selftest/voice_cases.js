// Cases for the "Voice" tab (gazewake/web/js/voice.js, docs/FEATURES_SPEC.md, Voice add-on). They run in the browser, driven by the page of the harness (selftest/voice.js and voice.html; the cases build
// their own hosts, so the page needs no skeleton of the viewer, only the style sheets of app.css, tracks.css, map.css and analysis.css), and use a FAKE server (makeWorld below) that answers the
// routes of gazewake/api_voice.py in the shapes that its head describes, so that every answer, delay and failure is under the case's control. The fake refuses what the real server refuses (a body
// with a field it does not know, a confirmation for another version or another file, an analysis without a confirmation, an offset that is no number), and a request that the real server does not
// have is a VIOLATION that fails the case. Time is MANUAL: the tab's timers are a list that a case fires (manualTimers): no case waits for a timer to run out, no case measures a duration.
// Every expected number is worked out by hand in the comment beside it.
//
//   import { cases, runCases, collectedTexts, scenes } from "./voice_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("offset") runs the cases whose name contains the text)
//
// The cases start with the pure functions (no page needed), then the tab against the fake server, and, as the last case, the wording of everything the tab showed in all the cases before it.
import * as V from "../js/voice.js";
import { visibleTabs } from "../js/analysis.js";
import { TABS } from "../js/features.js";

export const cases = [];
const add = (name, run) => cases.push({ name, run });

// ---------------------------------------------------------------- small tools

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function check(cond, message) { if (!cond) throw new Error(message); }
function eq(actual, expected, what) {
  const a = JSON.stringify(actual), b = JSON.stringify(expected);
  if (a !== b) throw new Error(`${what}: expected ${b}, got ${a}`);
}
/** Two things are THE SAME thing (an element, say: eq() reads both as {}). */
function same(actual, expected, what) {
  if (actual !== expected) throw new Error(`${what}: not the same ${actual && actual.nodeType === 1 ? `element (it is <${actual.tagName.toLowerCase()}> "${actual.textContent.trim().slice(0, 40)}")` : "thing"}`);
}
async function until(condition, ms, message) {
  const t0 = performance.now();
  for (;;) {
    const v = await condition();
    if (v) return v;
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(4);
  }
}
const api = async () => import("../js/api.js");
const clone = (x) => JSON.parse(JSON.stringify(x));
/** Lets everything that is queued run (promises, the tasks of the fake's answers): a SETTLE for a case that looks for what did NOT happen, never a time that a thing must be done within. */
async function settleDom(rounds = 4) { for (let i = 0; i < rounds; i++) await sleep(0); }

// ---------------------------------------------------------------- the words that are collected for the wording lint of the driver (tests/contract.py, tests/voice_oracle.py)

const texts = new Map();
let currentCase = "";
/** Every piece of text a person can read or hear in `root`: text nodes and the aria-label / title / placeholder of every element. */
function collect(root) {
  const seen = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n.nodeValue.replace(/\s+/g, " ").trim();
    if (t) seen.push(t);
  }
  for (const e of root.querySelectorAll("*")) {
    for (const a of ["aria-label", "title", "placeholder"]) {
      const v = e.getAttribute(a);
      if (v) seen.push(v.replace(/\s+/g, " ").trim());
    }
  }
  for (const t of seen) if (!texts.has(t)) texts.set(t, currentCase);
  return seen;
}
export const collectedTexts = () => [...texts.entries()].map(([text, where]) => ({ text, where }));

// The words that no sentence of the tab may contain, as WHOLE words in any case: the rules of tests/contract.py (BANNED_WORDS) and tests/voice_oracle.py (VOICE_RULES) in short, so that the page can
// judge itself. The Python driver lints the same texts again with the real rules. ONE sentence of the server is allowed to hold "feelings" (the confirmation text says that the results are estimates,
// not feelings): STATIC_CAVEATS, cut out before the words are looked for.
const word = (body) => new RegExp(`(?<![A-Za-z])(?:${body})(?![A-Za-z])`, "i");
const RULES = [
  ["emotion", word("emotions?|emotional(?:ly)?")],
  ["feeling", word("feel|feels|feeling|feelings|felt")],
  ["mood", word("moods?|moody")],
  ["stress", word("(?:di)?stress(?:es|ed|ful|ors?)?")],
  ["anxiety", word("anxiety|anxious(?:ly)?|nervous(?:ly|ness)?|worr(?:y|ies|ied|ying)|panic(?:s|ked|king)?")],
  ["affect", word("happy|happiness|sad|sadness|angry|anger|fear|fears|fearful|afraid|scared|joy|joyful|excited|excitement|bored|boredom|upset|frustrated|frustration")],
  ["arousal", word("arousal|aroused")],
  ["deception", word("lied|liars?|lying|deceiv(?:e|es|ed|ing)|deception|deceptive|dishonest(?:y)?|truthful(?:ness)?")],
  ["clinical", word("diagnos(?:e|es|ed|is|tic|tics)|disorders?|depress(?:ed|ion|ive)|syndrome")],
  ["transcript", word("transcripts?|transcrib(?:e|es|ed|ing)|transcription|dictation|dictate[sd]?|speech[ -]to[ -]text|subtitles?|lyrics")],
  ["speaker identity", word("speakers?|speaking|spoken|talkers?|diari[sz]\\w*|voice[ -]?prints?|identity|identities|identif(?:y|ies|ied|ying|ication)")],
  ["language", word("languages?|dialects?|accents?|nationalit(?:y|ies)|ethnic\\w*|genders?|males?|females?")],
  ["personality", word("personality|personalities|introver\\w+|extrover\\w+|extravert\\w*|neurotic\\w*|charism\\w+|trustworth\\w+|honest\\w*|sincer\\w+|shy|confident|dominan\\w+|aggressi\\w+|hostile|friendly|polite\\w*|sarcas\\w+|sentiment|valence|empath\\w+|enthusias\\w+")],
  ["calm", word("calm(?:ly|ness)?|relaxed|tense|tension|surpris\\w+|confus\\w+|disgust\\w*|contempt")],
  ["a claim about the numbers", word("exact(?:ly)?|precise(?:ly)?|accurate(?:ly)?|accuracy|precision|perfect(?:ly)?|guarantee\\w*|proves?|proof|verified|certified|calibrated")],
];
const CAVEATS = ["The results are estimates, not feelings."];
// The one word that the page and the server must never use for what the operator does, because GazeWake cannot check what it names. Written in two pieces, so that a search of the sources for the
// word finds only a use of it and not this test of its absence.
const THAT_WORD = new RegExp(["\\bcon", "sent\\b"].join(""), "i");
const normal = (text) => text.normalize("NFKC").replace(/(?<=[a-z0-9])(?=[A-Z])/g, " ").replace(/(?<=[A-Z])(?=[A-Z][a-z])/g, " ").replace(/_/g, " ");       // (a name is read as words: MoodScore, stress_level, HRVStress)
function wordsIn(list) {
  const out = [];
  for (const t of list) {
    let s = t;
    for (const c of CAVEATS) s = s.split(c).join(" ");
    s = normal(s);
    for (const [name, re] of RULES) if (re.test(s)) out.push(`${name}: ${t.slice(0, 90)}`);
  }
  return out;
}
const LEAK = /(?:[A-Za-z]:[\\/]|\\\\|%[A-Za-z]+%|\/Users\/|(?:\d{1,3}\.){3}\d{1,3}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\.wav\b|\.mp4\b)/i;

// ================================================================= the made-up world: the file, the confirmation, the job, the numbers

const RID = "0123456789abcdef";
const MARK = "0a1b2c3d4e5f";
const CONFIRMATION = "I confirm that the person who made this recording has agreed that GazeWake may analyse it on this PC, and that this agreement is written down somewhere (for example a form or "
  + "a file number, never a name). GazeWake cannot check this; it only keeps my confirmation until I close the program. The analysis gives estimates of the sound level, of how "
  + "far the sound is above the background, and of pitch, one number for every 0.2 seconds. It does not write down what is said and it does not tell people apart. The recording "
  + "may also contain other people's voices. The results are estimates, not feelings.";
const SENTENCE = {
  file_changed: "The file is not the one that was confirmed (it was replaced or changed). Please look at the file again and confirm again.",
  not_confirmed: "Please confirm first that the person in the recording has agreed. Until you do, GazeWake analyses none of the sound.",
  confirmation_version: "The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again.",
  busy: "Another analysis is running. Please wait until it is finished.",
  job_running: "The analysis is still running. Stop it first.",
  no_result: "There are no numbers to show. Run the analysis first; if the file was replaced, confirm it again.",
  offset_invalid: "The offset must be a number of seconds, at most 24 hours before or after the start of the recording.",
};
const TRACKS = [
  { id: "sound_level_est", label: "Sound level (estimate)", unit: "dBFS", header: "sound_level_est [dBFS]", description: "An estimate of the sound level in decibels below full scale. It counts every sound the microphone picked up, such as wind, traffic and other people." },
  { id: "sound_above_background_est", label: "Sound above the background (estimate)", unit: "0-1", header: "sound_above_background_est [0-1]", description: "An estimate, from 0 to 1, of how far the sound rises above the background. It may come from the participant, but also from breathing, wind, traffic or other people." },
  { id: "pitch_est", label: "Pitch (estimate)", unit: "Hz", header: "pitch_est [Hz]", description: "An estimate of the pitch in hertz, only where a clear pitch was found. Jumps by an octave are common, so it may be wrong." },
];
// 1234.5 s at 0.2 s a step: 6172.5 steps, the last one partial, so 6,173 steps; the pitch has a number in 1,480 of them, so 6,173 - 1,480 = 4,693 have none
const SUMMARY = {
  rows: 6173, hop_s: 0.2, duration_s: 1234.5, engine: "baseline",
  series: [
    { id: "sound_level_est", label: "Sound level (estimate)", unit: "dBFS", n: 6173, n_numbers: 6173, min: -71.25, max: -3.5, mean: -38.7 },
    { id: "sound_above_background_est", label: "Sound above the background (estimate)", unit: "0-1", n: 6173, n_numbers: 6173, min: 0, max: 1, mean: 0.214 },
    { id: "pitch_est", label: "Pitch (estimate)", unit: "Hz", n: 6173, n_numbers: 1480, min: 78.4, max: 391.2, mean: 164.9 },
  ],
};
const CSV_TEXT = "timestamp_ns,sound_level_est [dBFS],sound_above_background_est [0-1],pitch_est [Hz]\r\n1700000000000000000,-40.12,0.1,\r\n1700000000200000000,-39.5,0.2,120.5\r\n";

/**
 * The fake of api_voice.py. `calls` is every request (method, path, the body as sent); `violations` is every request that the real server would refuse for its SHAPE or that nobody expects.
 * opts: fileState ("found" | "no_file" | "several_files" | "several_recordings" | "unreadable"), given (the file is confirmed already), text, version.
 * world.advance(fraction, etaS) moves the job; world.finish() / failJob() / endCancelled() end it; world.replaceFile() changes the file under the confirmation.
 */
function makeWorld(a, opts = {}) {
  const w = {
    calls: [], violations: [], held: new Map(), reached: new Set(), failNext: new Map(), fileState: opts.fileState || "found", given: !!opts.given, changed: false, mark: opts.mark || MARK,
    version: opts.version ?? 1, text: opts.text ?? CONFIRMATION, job: null, outcome: null, result: null, fileName: "sound_estimates.csv", engineLabel: "Baseline estimates (experimental, not validated on real recordings)",
    fileNotes: [], bytes: new TextEncoder().encode(CSV_TEXT), offsets: [], file: { seconds: 1234.5, frames: 54445000, rate_hz: 44100, channels: 2, bits: 16, format: "pcm16", size_bytes: 217780044 },
    override: null, engineNote: "Plain arithmetic, no model. Checked on made-up sound only; it may be wrong on a real recording.",
  };
  const refuse = (status, code) => new a.ApiError(SENTENCE[code], status, { error: SENTENCE[code], code });
  const state = () => {
    if (w.job) return "running";
    if (w.fileState !== "found") return w.fileState;
    if (w.outcome && w.outcome.state !== "done") return w.outcome.state;
    if (w.outcome && w.result) return "done";
    return w.given ? "ready" : "needs_confirmation";
  };
  w.state = state;
  const statusDoc = () => {
    const st = state();
    const found = w.fileState === "found" || !!w.job;
    const can = { confirm: st === "needs_confirmation", revoke: w.given || st === "running", analyse: ["ready", "done", "failed", "cancelled"].includes(st) && w.given, cancel: !!w.job && !w.job.stopping, forget: ["done", "failed", "cancelled"].includes(st), download: st === "done" };
    const text = w.outcome && ["failed", "cancelled"].includes(st) ? w.outcome.text : SERVER_STATE_TEXT[st];
    const doc = {
      version: 1, state: st, text, experimental: "Experimental: not validated on real recordings.", problem: null,
      file: found ? { ...w.file, notes: [...w.fileNotes], mark: w.mark } : null,
      confirmation: { version: w.version, text: w.text, given: w.given, changed: w.changed && !w.given },
      job: w.job ? jobDoc() : null, outcome: w.outcome ? { state: w.outcome.state, code: w.outcome.code || null, text: w.outcome.text || null } : null,
      result: st === "done" && w.result ? clone(w.result) : null,
      alignment: { hint: "The audio file has its own clock. Enter how many seconds after the start of the video the audio file starts. Without an offset the numbers are marked unaligned and are placed at the start of the recording.",
        max_offset_s: 86400, file_name: w.fileName, unaligned_file_name: "sound_estimates_unaligned.csv" },
      tracks: clone(TRACKS), engine: { name: "baseline", label: w.engineLabel, note: w.engineNote }, hop_s: 0.2, limits: { max_audio_s: 19800, max_frames: 200000, max_offset_s: 86400 }, can,
    };
    return w.override ? w.override(doc) : doc;
  };
  const jobDoc = () => ({ version: 1, state: "running", fraction: w.job.fraction, eta_s: w.job.stopping ? null : w.job.eta, stopping: w.job.stopping, code: null, text: null });
  const progressDoc = () => {
    if (w.job) return jobDoc();
    if (w.outcome) return { version: 1, state: w.outcome.state, fraction: w.outcome.state === "done" ? 1 : 0, eta_s: null, stopping: false, code: w.outcome.code || null, text: w.outcome.text || null };
    return { version: 1, state: "none", fraction: 0, eta_s: null, stopping: false, code: null, text: null };
  };
  w.statusDoc = statusDoc;
  w.advance = (fraction, eta = null) => { if (w.job) { w.job.fraction = fraction; w.job.eta = eta; } };
  w.finish = () => { w.job = null; w.outcome = { state: "done" }; w.result = clone(SUMMARY); };
  w.failJob = () => { w.job = null; w.outcome = { state: "failed", code: "engine_failed", text: "The analysis stopped before it was finished. Nothing was kept." }; w.result = null; };
  w.endCancelled = () => { w.job = null; w.outcome = { state: "cancelled", code: "cancelled", text: "The analysis was stopped. Nothing was kept." }; w.result = null; };
  w.replaceFile = () => { w.mark = `${w.mark.slice(0, 11)}${w.mark.endsWith("f") ? "0" : "f"}`; if (w.given) w.changed = true; w.given = false; w.job = null; w.outcome = null; w.result = null; };

  const record = (m, path, body) => w.calls.push({ m, path, body: body === undefined ? undefined : clone(body) });
  const gate = async (key) => { const h = w.held.get(key); if (h) { w.reached.add(key); await h; } const f = w.failNext.get(key); if (f && f.n > 0) { f.n--; throw f.err; } };
  const baseOf = `api/rec/${RID}/voice`;
  const getJson = async (path) => {
    record("GET", path);
    await sleep(0);
    const known = path === baseOf || path === `${baseOf}/progress`;
    const answer = path === baseOf ? clone(statusDoc()) : path === `${baseOf}/progress` ? clone(progressDoc()) : null;      // (the server answers with the state of NOW; the answer may be held up on its way)
    await gate("GET " + path);
    if (known) return answer;
    w.violations.push(`unexpected GET ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const needObject = (path, body, keys) => {
    const ok = body !== null && typeof body === "object" && !Array.isArray(body) && Object.keys(body).length === keys.length && keys.every((k) => k in body);
    if (!ok) { w.violations.push(`${path} was sent with a body that is not {${keys.join(", ")}}: ${JSON.stringify(body)}`); throw new a.ApiError("The request does not have the shape GazeWake expects.", 400, { error: "x", code: "request_invalid" }); }
  };
  const postJson = async (path, body) => {
    record("POST", path, body);
    await sleep(0);
    await gate("POST " + path);
    if (path === `${baseOf}/confirm`) {
      needObject(path, body, ["version", "mark"]);
      if (w.job) throw refuse(409, "job_running");
      if (w.fileState !== "found") throw new a.ApiError(SERVER_STATE_TEXT[w.fileState], 409, { error: SERVER_STATE_TEXT[w.fileState], code: w.fileState });
      if (!Number.isInteger(body.version) || typeof body.mark !== "string") { w.violations.push("confirm with the wrong types"); throw new a.ApiError("bad", 400, null); }
      if (body.version !== w.version) throw refuse(409, "confirmation_version");
      if (body.mark !== w.mark) throw refuse(409, "file_changed");
      w.given = true;
      w.changed = false;
      return clone(statusDoc());
    }
    if (path === `${baseOf}/revoke`) { needObject(path, body, []); w.given = false; w.job = null; w.outcome = null; w.result = null; return clone(statusDoc()); }
    if (path === `${baseOf}/analyse`) {
      needObject(path, body, []);
      if (!w.given) throw refuse(412, "not_confirmed");
      if (w.job) throw refuse(409, "busy");
      w.outcome = null;
      w.result = null;
      w.job = { fraction: 0, eta: null, stopping: false };
      return clone(statusDoc());
    }
    if (path === `${baseOf}/cancel`) { needObject(path, body, []); if (w.job) w.job.stopping = true; return clone(statusDoc()); }
    if (path === `${baseOf}/forget`) { needObject(path, body, []); if (w.job) throw refuse(409, "job_running"); w.outcome = null; w.result = null; return clone(statusDoc()); }
    w.violations.push(`unexpected POST ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const getBin = async (path) => {
    record("BIN", path);
    await sleep(0);
    await gate("BIN " + path);
    const m = /^api\/rec\/([0-9a-f]{16})\/voice\/sound_estimates\.csv\?offset_s=([^&]*)$/.exec(path);
    if (!m) { w.violations.push(`unexpected download ${path}`); throw new a.ApiError("unexpected", 404); }
    const raw = decodeURIComponent(m[2]);
    if (!/^-?\d+(?:\.\d+)?$/.test(raw) || Math.abs(Number(raw)) > 86400) throw refuse(400, "offset_invalid");
    if (w.job) throw refuse(409, "job_running");
    if (!w.result) throw refuse(409, "no_result");
    w.offsets.push(raw);
    return w.bytes.buffer.slice(0);
  };
  w.api = { base: "/t/fake/", url: (p) => `/t/fake/${p}`, getJson, postJson, getBin, putJson: async (p) => { w.violations.push(`unexpected PUT ${p}`); throw new a.ApiError("unexpected", 404); } };
  /** Resolves when a request that is held (world.held) has reached its hold: the case then knows that it is on its way, without waiting for a time. */
  w.arrived = (key) => until(() => w.reached.has(key), 3000, `the request ${key} did not arrive`);
  w.count = (m, path) => w.calls.filter((c) => c.m === m && (path instanceof RegExp ? path.test(c.path) : c.path === path)).length;
  w.posts = () => w.calls.filter((c) => c.m === "POST");
  return w;
}

// ================================================================= the page: the tab, the timers, the downloads

const live = [];                                                    // everything a case made, taken down by the next case
function cleanup() {
  for (const f of live.splice(0)) { try { f(); } catch (e) { console.error(e); } }
}

/** Timers that a case fires: set(fn, ms) -> id, clear(id), pending (a list of {id, ms}), fire() runs the oldest pending one (and returns what it returns), delays (every ms asked for). */
function manualTimers() {
  const t = { list: [], seq: 0, delays: [], made: 0 };
  t.set = (fn, ms) => { const id = ++t.seq; t.made++; t.list.push({ id, fn, ms }); t.delays.push(ms); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  t.pending = () => t.list.map((x) => ({ id: x.id, ms: x.ms }));
  t.fire = () => { const x = t.list.shift(); if (!x) throw new Error("no timer is pending"); return x.fn(); };
  return t;
}

/** What the browser is asked to download: every click on an anchor with a `download` attribute is caught (nothing is saved), and every blob that was made is kept (its text can be read). */
function catchDownloads() {
  const got = { clicks: [], blobs: [] };
  const onClick = (ev) => {
    const a = ev.target && ev.target.closest ? ev.target.closest("a[download]") : null;
    if (a) { got.clicks.push({ download: a.getAttribute("download"), href: a.href }); ev.preventDefault(); }
  };
  document.addEventListener("click", onClick, true);
  const made = URL.createObjectURL;
  URL.createObjectURL = function (blob) { got.blobs.push(blob); return made.call(URL, blob); };
  live.push(() => { document.removeEventListener("click", onClick, true); URL.createObjectURL = made; });
  return got;
}

class Bus extends EventTarget {}

function makeCtx(world, { features = ["voice", "metrics"], rid = RID } = {}) {
  const bus = new Bus();
  const events = [];
  bus.addEventListener("status", (e) => events.push({ name: "status", detail: e.detail }));
  return { session: { rid, duration_ms: 120000, features, label: "P01 - made up" }, bus, api: world.api, events };
}

/** The tab, mounted in a box as wide as the drawer of a small laptop window (393 px), with manual timers. */
async function mountTab(world, opts = {}) {
  const ctx = makeCtx(world, opts);
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = `${opts.width ?? 393}px`;
  host.style.background = "var(--bg, #fff)";
  document.body.append(host);
  const timers = manualTimers();
  const handle = V.mount(host, ctx, { timers, pollMs: 1000, ...(opts.options || {}) });
  live.push(() => { if (!opts.noCollect) collect(host); handle.destroy(); host.remove(); });          // (what was on the screen at the end of a case is collected for the wording lint)
  const q = (sel) => host.querySelector(sel);
  const qa = (sel) => [...host.querySelectorAll(sel)];
  const t = {
    host, ctx, handle, world, timers, bus: ctx.bus, q, qa, events: ctx.events,
    text: (sel) => (sel ? (q(sel) ? q(sel).textContent : null) : host.textContent),
    click(x) { const e = typeof x === "string" ? q(x) : x; if (!e) throw new Error(`nothing to click: ${x}`); e.click(); },
    byText(sel, text) { const e = qa(sel).find((n) => n.textContent.trim() === text); if (!e) throw new Error(`no ${sel} with the text "${text}"; there are ${qa(sel).map((n) => n.textContent.trim()).join(" | ")}`); return e; },
    btn: (text) => t.byText("button", text),
    shown: () => collect(host),
    state: () => handle.state(),
    visible: (el) => !!el && !el.closest("[hidden]") && getComputedStyle(el).display !== "none",
    /** The first answer of the fake is in the page. */
    async ready() {
      await until(() => handle.state().loadState !== "loading" && !handle.state().inFlight && !handle.state().busy, 3000, "the tab did not show its first answer");
      await sleep(0);
      return t;
    },
    /** The tab becomes the one on the screen (what the drawer does). */
    async show() { handle.onShow(); await t.ready(); await sleep(0); return t; },
    /** Fires the pending timer (one look at the progress, perhaps the status) and waits for it to end. */
    async round() { await timers.fire(); await until(() => !handle.state().inFlight, 3000, "a look did not end"); await sleep(0); },
    /** Waits until no request is on its way and no write is busy. */
    async settle() { await until(() => !handle.state().inFlight && !handle.state().busy, 3000, "the tab did not settle"); await sleep(0); },
    async press(sel) { t.click(sel); await t.settle(); },
  };
  return t;
}

/** A confirmed file whose analysis runs: the tab, shown, with the world at a given fraction. */
async function runningTab(world, fraction = 0.25, eta = 200) {
  world.given = true;
  world.job = { fraction, eta, stopping: false };
  const t = await mountTab(world);
  await t.show();
  return t;
}
async function doneTab(world) {
  world.given = true;
  world.outcome = { state: "done" };
  world.result = clone(SUMMARY);
  const t = await mountTab(world);
  await t.show();
  return t;
}

const TICK = ".vc-choice input", REFERENCE = ".vc-input:not(.vc-offset)", OFFSET = ".vc-offset";
async function typeInto(t, sel, value) {
  const input = t.q(sel);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await sleep(0);
}
/** A heading of the tab by its text (the places the focus goes to: a heading is not a stop and does nothing when it is pressed). */
const headingOf = (t, name) => t.qa("h3").find((h) => h.textContent === name);
/** What a second press of Enter or Space (or a second click that lands on the same place) does to what has the focus now: the number of writes it sends, which must be none. */
async function writesByAnotherPress(t, world) {
  const before = world.posts().length;
  const target = document.activeElement;
  if (target && target !== document.body) target.click();
  await t.settle();
  return world.posts().length - before;
}

async function confirmFlow(t, reference = "form 17 A") {
  t.q(TICK).checked = true;
  t.q(TICK).dispatchEvent(new Event("change", { bubbles: true }));
  await typeInto(t, REFERENCE, reference);
  await t.press(".vc-form .vc-primary");
}

// ================================================================= the sentences of the page, word for word (gazewake/web/js/voice.js TEXT and STATE_FALLBACK)
// Every sentence is written out here, so that a change of one of them (a claim turned round, a word dropped) is a failure of THIS file and has to be made on purpose and looked at: what the page says
// about what is read, kept, sent and uploaded is not left to a test that compares a sentence with itself. The ones that take a number are written for the sample numbers of PINNED_CALLS.
const PINNED = {
  unavailable: "The voice add-on is not switched on in this GazeWake, so this tab does nothing.",
  noRecording: "This page cannot tell which recording it belongs to, so this tab does nothing.",
  banner: "Experimental, not validated on real recordings. Every number here is an estimate.",
  lead: "Works out three numbers from an audio file that was recorded separately from the video: how loud the sound is, how far it rises above the background, and its pitch. It gives one number of each for every 0.2 seconds.",
  limit: "It writes down no words, tells nobody apart and never reads the sound track of the scene video (the Clap tab does that, a different feature). Nothing is uploaded. The numbers stay on this PC until you download them.",
  loading: "Loading ...",
  ready: "Ready.",
  tryAgain: "Try again",
  pollFailed: "The progress could not be read just now. GazeWake tries again by itself.",
  pollGone: "GazeWake has not answered for a while. Check that the GazeWake window is still open.",
  unreadable: "GazeWake sent something this page cannot read, so nothing can be done here. Reload this page; if it happens again, restart GazeWake.",
  fileTitle: "The audio file",
  emptyHelp: "GazeWake reads an audio file only from a folder called voice next to the recording's zip file, and only after you have confirmed it. It never reads the sound of the video.",
  checkAgain: "Look at the folder again",
  factLength: "Length (hours:minutes:seconds)",
  factRate: "Sample rate",
  factChannels: "Channels",
  factSize: "Size",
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
  confirmedText: "Confirmed for this file. It counts until GazeWake is closed or you withdraw it. GazeWake recognises a different file by its size, its saved time and the parts of it that it samples (about 40 KB spread over the file), and then asks for a new confirmation. A change that leaves all of these the same is not seen.",
  withdraw: "Withdraw the confirmation",
  withdrawNote: "Withdrawing also stops a running analysis and throws away the numbers shown here. Download them first if you need them.",
  runTitle: "Analysis",
  runHelp: "Works out the three numbers for the whole file. A long file takes a while: GazeWake shows how far it is and about how long is left. You can stop it at any time.",
  analyse: "Analyse",
  analyseAgain: "Analyse again",
  analyseAgainNote: "Analysing again replaces the numbers shown here. Download them first if you need them.",
  needConfirm: "Confirm first. Until then GazeWake analyses none of the sound.",
  progressLabel: "Progress of the analysis",
  etaUnknown: "Working out how long this takes ...",
  cancel: "Stop the analysis",
  stopping: "Stopping ...",
  resultTitle: "Result",
  resultLead: "Numbers only, worked out from the whole file. They are estimates: they count every sound that the microphone picked up, such as wind, traffic and other people's voices.",
  factSteps: "Steps",
  factStep: "One number every",
  factLengthShort: "Length",
  factMethod: "Method",
  trackWith: "Steps with a number",
  trackWithout: "Steps without a number",
  trackLow: "Lowest",
  trackMean: "Average",
  trackHigh: "Highest",
  noNumber: "no number",
  downloadTitle: "Numbers file for the timeline",
  downloadLead: "A file in the signals format that GazeWake can read when it starts, so that the three estimates appear next to the video.",
  offsetLabel: "Offset in seconds",
  offsetHelp: "The audio file has its own clock. Enter how many seconds after the start of the video the audio file starts (a minus sign if it started before). If you do not know it yet, enter your best estimate: the Alignment tab can move the numbers afterwards.",
  offsetNeeded: "Enter the offset first. The download stays off until you do.",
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
  failConfirm: "The confirmation was not accepted.",
  failRevoke: "The confirmation could not be withdrawn.",
  failAnalyse: "The analysis was not started.",
  failCancel: "The analysis could not be stopped.",
  failForget: "The results could not be forgotten.",
  failDownload: "The file could not be made.",
};
const PINNED_CALLS = {"perSecond": [44100], "limitHint": ["5.5"], "progressLine": [37], "etaLine": ["about 3 minutes"], "stepsLine": [6173], "secondsLine": [0.2], "offsetBad": [86400], "offsetOk": [-2.5], "loadFailed": ["It did not answer."]};
const PINNED_OUT = {
  loadFailed: "The voice add-on could not be loaded. It did not answer.",
  perSecond: "44,100 per second",
  limitHint: "Files of up to 5.5 hours are analysed.",
  progressLine: "37 % done.",
  etaLine: "Time left: about 3 minutes.",
  stepsLine: "6,173",
  secondsLine: "0.2 seconds",
  offsetBad: "That is not a usable offset. Use a number of seconds such as 12.5 or -3, between -86,400 and 86,400.",
  offsetOk: "The numbers will be placed 2.5 seconds before the start of the video.",
};
// gazewake/voice.py STATE_TEXT, word for word (the page uses these when the server sends no sentence of its own)
const SERVER_STATE_TEXT = {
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

// ================================================================= PURE

add("pure: the entry in features.js, the gate of the drawer (the tab is shown only when the session lists the feature), ten tabs at most, and the nouns of api.js", async () => {
  const entry = TABS.find((x) => x.id === "voice");
  eq(entry, { id: "voice", label: "Voice", module: "./voice.js", feature: "voice" }, "the entry of features.js");
  eq(TABS.map((x) => x.id), ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "stimulus", "live", "voice", "face"], "the tabs in their order");
  check(TABS.length <= 11, "the drawer is built for at most eleven tabs now");
  eq(new Set(TABS.map((x) => x.id)).size, TABS.length, "unique ids");
  eq(visibleTabs(TABS, { features: ["metrics", "live"] }).map((x) => x.id), ["metrics", "gaze", "live"], "without the feature: no Voice tab");
  eq(visibleTabs(TABS, { features: ["metrics", "voice"] }).map((x) => x.id), ["metrics", "gaze", "voice"], "with it");
  eq(visibleTabs(TABS, { features: ["metrics", "aoi", "alignment", "stats", "clap_sync", "survey", "stimulus", "live", "voice", "face"] }).length, 11, "every optional feature on: eleven tabs");
  eq([V.voiceAvailable({ features: ["stimulus"] }), V.voiceAvailable({}), V.voiceAvailable(null), V.voiceAvailable({ features: "voice" }), V.voiceAvailable({ features: ["voice"] })], [false, false, false, false, true], "only a list that holds voice is a yes");
  // the plain sentences of api.js for a failure name what was asked for (a request that the server answers with 404 shows the noun)
  const a = await api();
  const e1 = await a.getJson(`api/rec/${RID}/voice`).then(() => null, (e) => e);
  const e2 = await a.getBin(`api/rec/${RID}/voice/sound_estimates.csv?offset_s=1`).then(() => null, (e) => e);
  for (const [e, noun] of [[e1, "the voice add-on"], [e2, "the file of sound numbers"]]) check(e && /^GazeWake could not (?:find|load) /.test(e.message) && e.message.includes(noun), `the sentence names ${noun}: ${e && e.message}`);
});

add("pure: the addresses are the server's (api/rec/<rid>/voice ...), and the offset is the only thing in a query", () => {
  eq([V.PATHS.status(RID), V.PATHS.progress(RID), V.PATHS.confirm(RID), V.PATHS.revoke(RID), V.PATHS.analyse(RID), V.PATHS.cancel(RID), V.PATHS.forget(RID)],
    ["api/rec/0123456789abcdef/voice", "api/rec/0123456789abcdef/voice/progress", "api/rec/0123456789abcdef/voice/confirm", "api/rec/0123456789abcdef/voice/revoke", "api/rec/0123456789abcdef/voice/analyse",
      "api/rec/0123456789abcdef/voice/cancel", "api/rec/0123456789abcdef/voice/forget"], "the routes");
  eq([V.PATHS.csv(RID, "12.5"), V.PATHS.csv(RID, "-3"), V.PATHS.csv(RID, "0")], ["api/rec/0123456789abcdef/voice/sound_estimates.csv?offset_s=12.5", "api/rec/0123456789abcdef/voice/sound_estimates.csv?offset_s=-3",
    "api/rec/0123456789abcdef/voice/sound_estimates.csv?offset_s=0"], "the file of numbers");
  eq(V.CSV_NAME, "sound_estimates.csv", "the name when the server names none");
  eq(Object.keys(V.STATE_FALLBACK), [...V.STATES], "a sentence for every state, in the order of gazewake/voice.py STATES");
  eq(V.STATES, ["no_file", "several_files", "several_recordings", "unreadable", "needs_confirmation", "ready", "running", "done", "failed", "cancelled"], "the states");
  eq([V.OFFSET_LIMIT_S, V.POLL_MS], [86400, 1000], "a day either way, once a second");
});

add("pure: parseOffset takes a plain number of seconds, at the limit and not beyond it, and nothing that only looks like one", () => {
  const ok = (raw, value, text) => eq(V.parseOffset(raw), { ok: true, value, text }, `"${raw}"`);
  const no = (raw, empty = false, limit) => eq(V.parseOffset(raw, limit), { ok: false, empty }, `"${raw}"`);
  ok("0", 0, "0");
  ok("-0", 0, "0");                                              // (-0 is 0: the address never says "-0")
  check(Object.is(V.parseOffset("-0").value, 0) && Object.is(V.parseOffset("-0,0").value, 0), "and the number is a plain 0, not -0");
  ok("+4", 4, "4");
  ok("12", 12, "12");
  ok("12.5", 12.5, "12.5");
  ok("12,5", 12.5, "12.5");                                      // (a comma as the decimal sign, as typed on a German keyboard)
  ok("-3", -3, "-3");
  ok(".5", 0.5, "0.5");
  ok(" 7 ", 7, "7");
  ok("0.123456", 0.123456, "0.123456");                          // (six places: the most the field takes)
  ok("86400", 86400, "86400");                                   // exactly the limit: allowed
  ok("-86400", -86400, "-86400");
  ok("86399.999999", 86399.999999, "86399.999999");
  no("86400.000001");                                            // one micro-second beyond it: not
  no("-86400.000001");
  no("86401");
  no("999999");
  no("1234567");                                                 // seven digits
  no("0.1234567");                                               // seven places
  no("   ", true);
  no("", true);
  for (const bad of ["abc", "1e3", "0x10", "Infinity", "-Infinity", "NaN", "--1", "+-1", "1 2", "5.", "1.2.3", "1,2,3", "1.2,3", "٣", "١٢", "\ud800", "12\u0000", "1_000", "0b1", "- 1", "$5", "5s", "٫5"]) no(bad);
  no("1".repeat(17));                                            // more than 16 characters
  eq(V.parseOffset(undefined), { ok: false, empty: true }, "undefined is nothing typed");
  eq(V.parseOffset(5), { ok: false, empty: true }, "a number is not what a field holds");
  eq(V.parseOffset("10", 10), { ok: true, value: 10, text: "10" }, "a lower limit of the server: at it");
  eq(V.parseOffset("10.1", 10), { ok: false, empty: false }, "a lower limit of the server: beyond it");
});

add("pure: the words for a time, a size and a number (every one worked out by hand)", () => {
  eq([V.formatClock(0), V.formatClock(59.9), V.formatClock(1234.5), V.formatClock(3600), V.formatClock(19800), V.formatClock(-5), V.formatClock("x")], ["0:00:00", "0:00:59", "0:20:34", "1:00:00", "5:30:00", "0:00:00", "0:00:00"], "formatClock");
  eq([V.formatBytes(0), V.formatBytes(1023), V.formatBytes(1024), V.formatBytes(217780044), V.formatBytes(1536)], ["0 bytes", "1023 bytes", "1.0 KB", "207.7 MB", "1.5 KB"], "formatBytes (217,780,044 / 1,048,576 = 207.68 MB)");
  eq([V.formatEta(0), V.formatEta(44.9), V.formatEta(45), V.formatEta(89.9), V.formatEta(90), V.formatEta(200), V.formatEta(3599), V.formatEta(3600), V.formatEta(3900), V.formatEta(7200), V.formatEta(7260)],
    ["less than a minute", "less than a minute", "about a minute", "about a minute", "about 2 minutes", "about 3 minutes", "about 1 hour", "about 1 hour", "about 1 hour 5 minutes", "about 2 hours", "about 2 hours 1 minute"], "formatEta");
  eq([V.formatEta(-1), V.formatEta(NaN), V.formatEta(Infinity), V.formatEta(null), V.formatEta("30"), V.formatEta(undefined)], ["", "", "", "", "", ""], "formatEta: not a time");
  eq([V.formatValue(-71.25), V.formatValue(0), V.formatValue(1), V.formatValue(0.214), V.formatValue(164.9), V.formatValue(1234567), V.formatValue(0.00001234), V.formatValue(123.456789), V.formatValue(NaN), V.formatValue(null), V.formatValue("5")],
    ["-71.25", "0", "1", "0.214", "164.9", "1.23e6", "1.23e-5", "123.46", "no number", "no number", "no number"], "formatValue");
  eq([V.formatHours(19800), V.formatHours(3600), V.formatHours(5400)], ["5.5", "1", "1.5"], "formatHours");
});

add("pure: readStatus reads the shapes of api_voice.py, fails closed on anything else, and keeps text as text", () => {
  const world = makeWorld({ ApiError: class extends Error {} }, { given: true });
  const d = V.readStatus(clone(world.statusDoc()));
  eq([d.state, d.text, d.confirmation.version, d.confirmation.text === CONFIRMATION, d.confirmation.given, d.confirmation.changed], ["ready", SERVER_STATE_TEXT.ready, 1, true, true, false], "state and confirmation");
  eq(d.file, { seconds: 1234.5, rateHz: 44100, channels: 2, sizeBytes: 217780044, bits: 16, mark: MARK, notes: [] }, "the file");
  eq([d.can, d.maxAudioS, d.alignment.maxOffsetS, d.alignment.fileName, d.job, d.result], [{ confirm: false, revoke: true, analyse: true, cancel: false, forget: false, download: false }, 19800, 86400, "sound_estimates.csv", null, null], "can, limits, the rest");
  world.finish();
  const r = V.readStatus(clone(world.statusDoc())).result;
  eq([r.frames, r.hopS, r.durationS, r.engine.slice(0, 8)], [6173, 0.2, 1234.5, "Baseline"], "the result");
  eq(r.tracks.map((t) => [t.id, t.steps, t.withNumber, t.without, t.min, t.mean, t.max]), [["sound_level_est", 6173, 6173, 0, -71.25, -38.7, -3.5], ["sound_above_background_est", 6173, 6173, 0, 0, 0.214, 1], ["pitch_est", 6173, 1480, 4693, 78.4, 164.9, 391.2]], "the three estimates (6173 - 1480 = 4693)");
  check(r.tracks[2].description.startsWith("An estimate of the pitch"), "the description of a track comes from `tracks`");
  // fail closed
  for (const bad of [null, undefined, 5, "ready", [], [{ state: "ready" }], {}, { state: "mystery" }, { state: "READY" }, { state: 7 }, { state: "ready", can: null }.state]) eq(V.readStatus(bad), null, `not a status: ${JSON.stringify(bad)}`);
  const noCan = V.readStatus({ state: "ready" });
  eq(noCan.can, { confirm: false, revoke: false, analyse: false, cancel: false, forget: false, download: false }, "a status without `can` turns every control off");
  eq(V.readStatus({ state: "ready", can: { analyse: "yes", confirm: 1, revoke: "true" } }).can, { confirm: false, revoke: false, analyse: false, cancel: false, forget: false, download: false }, "only true is a yes");
  eq(V.readStatus({ state: "ready", confirmation: { given: "true", changed: 1, version: 1.5, text: 7 } }).confirmation, { version: null, text: "", given: false, changed: false }, "a confirmation that is not one");
  eq(V.readStatus({ state: "ready", file: { mark: "XYZ", seconds: -1, rate_hz: 4.5, channels: "2", size_bytes: NaN } }).file, { seconds: null, rateHz: null, channels: null, sizeBytes: null, bits: null, mark: null, notes: [] }, "a file of nonsense");
  eq(V.readStatus({ state: "running", job: { state: "running", fraction: 7, eta_s: -3 } }).job, { state: "running", fraction: 1, etaS: null, stopping: false, text: null }, "a fraction above 1 is 1, a time left below 0 is none");
  eq(V.readStatus({ state: "running", job: { fraction: -2, eta_s: 12.5, stopping: "yes" } }).job, { state: "none", fraction: 0, etaS: 12.5, stopping: false, text: null }, "below 0 is 0; stopping only when true");
  eq(V.readStatus({ state: "running", job: { fraction: NaN, eta_s: Infinity } }).job.fraction, 0, "not a number");
  eq(V.readStatus({ state: "done", alignment: { max_offset_s: 1e12, file_name: "../x.csv" } }).alignment, { hint: null, maxOffsetS: 86400, fileName: null }, "a limit beyond reason and a file name with a path are not used");
  eq(V.readStatus({ state: "done", alignment: { max_offset_s: 3600, file_name: "sound_estimates_x.csv" } }).alignment, { hint: null, maxOffsetS: 3600, fileName: "sound_estimates_x.csv" }, "the server's own limit and file name");
  const many = Array.from({ length: 20 }, (_, i) => ({ id: `s${i}`, label: `L${i}`, unit: "u", n: 10, n_numbers: 4, min: 1, max: 2, mean: 1.5 }));
  eq(V.readStatus({ state: "done", result: { rows: 10, hop_s: 0.2, duration_s: 2, series: many } }).result.tracks.length, 8, "at most eight tracks");
  eq(V.readStatus({ state: "done", result: { series: [{ id: "BAD ID", n: 1 }, { id: "a", n: 1, n_numbers: 5 }, { id: "a", n: 2 }, 7, null] } }).result.tracks.map((t) => [t.id, t.without]), [["a", null]], "an id that is no id, a repeated id and a count that is more than the steps are not used");
  eq(V.readStatus({ state: "ready", text: "x".repeat(5000) }).text.length, 600, "a sentence is cut at 600 characters");
  eq(V.readStatus({ state: "ready", confirmation: { text: "y".repeat(9000), version: 1 } }).confirmation.text.length, 4000, "the confirmation text at 4,000");
  eq(V.readStatus({ state: "ready", file: { notes: [1, "", "  ", "a", ...Array.from({ length: 20 }, (_, i) => `n${i}`)] } }).file.notes.length, 6, "at most six notes, texts only");
});

add("pure: ownsKey takes the keys typed in a text field and leaves buttons, tick boxes, Space and Enter to the page", () => {
  const field = document.createElement("input");
  field.type = "text";
  const tick = document.createElement("input");
  tick.type = "checkbox";
  const button = document.createElement("button");
  const press = (target, key, extra = {}) => V.ownsKey({ key, target, ...extra });
  check(press(field, "a") && press(field, "m") && press(field, "G") && press(field, "5") && press(field, "ArrowLeft") && press(field, "Delete") && press(field, "Home"), "typing in a field belongs to the field");
  check(!press(field, "Escape") && !press(field, " ") && !press(field, "Enter") && !press(field, "Tab") && !press(field, "-") && !press(field, "."), "Escape, Space, Enter, Tab and signs are left alone");
  check(press(tick, "ArrowLeft") && !press(tick, "a") && !press(tick, " ") && !press(tick, "5") && !press(tick, "Enter"), "a tick box keeps the arrow keys only");
  check(!press(button, "a") && !press(button, "ArrowLeft") && !press(button, " "), "a button keeps nothing");
  check(!press(field, "a", { ctrlKey: true }) && !press(field, "a", { altKey: true }) && !press(field, "a", { metaKey: true }) && !press(field, "a", { isComposing: true }), "a key with Ctrl, Alt or Meta is the browser's");
  check(!V.ownsKey(null) && !V.ownsKey({ key: "a" }) && !V.ownsKey({ key: "a", target: {} }), "no target, no ownership");
});

// ================================================================= THE TAB: the gate and the states that have no usable file

add("tab: without the feature in the session (or without a recording id) the tab does nothing: no request, no style sheet, no timer", async () => {
  const world = makeWorld(await api());
  const links = () => [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => l.href === V.STYLE_URL).length;
  const before = links();
  for (const opts of [{ features: ["live", "metrics"] }, { features: undefined }, { features: null }, { features: [] }, { features: "voice" }]) {
    const host = document.createElement("div");
    document.body.append(host);
    const timers = manualTimers();
    const ctx = makeCtx(world, opts);
    if (opts.features === undefined) delete ctx.session.features;                // (no list at all: an older server)
    const h = V.mount(host, ctx, { timers });
    live.push(() => { h.destroy(); host.remove(); });
    h.onShow();
    check(host.textContent.includes("not switched on in this GazeWake"), `the sentence for ${JSON.stringify(opts.features)}: ${host.textContent}`);
    eq(h.state(), { available: false }, "the state");
    check(host.querySelectorAll("button, input").length === 0 && timers.made === 0, "no control, no timer");
    h.onHide();
    h.destroy();
  }
  const host = document.createElement("div");
  document.body.append(host);
  const h2 = V.mount(host, makeCtx(world, { rid: "../../etc" }), { timers: manualTimers() });
  live.push(() => { h2.destroy(); host.remove(); });
  check(host.textContent.includes("cannot tell which recording"), `a recording id that is no id: ${host.textContent}`);
  await settleDom();
  eq([world.calls.length, world.violations, links()], [0, [], before], "no request of any kind, no style sheet link");
});

add("tab: the states without a usable file say so plainly with the server's own sentence, offer to look again, and show nothing else (no tick box, no button that acts)", async () => {
  for (const st of ["no_file", "several_files", "several_recordings", "unreadable"]) {
    const world = makeWorld(await api(), { fileState: st });
    const t = await mountTab(world);
    await t.show();
    eq(t.text(".vc-state"), SERVER_STATE_TEXT[st], `the sentence of ${st}`);
    eq(t.q(".vc-state").dataset.state, st, "the state is on the line");
    check(t.visible(t.q(".vc-empty")) && t.visible(t.q(".vc-banner")), "the empty state and the banner are shown");
    check(t.text(".vc-banner").includes("not validated on real recordings"), "the banner says it");
    for (const hidden of [".vc-facts", ".vc-form", ".vc-quote"]) check(!t.visible(t.q(hidden)), `${hidden} is hidden in ${st}`);
    check(t.qa("button, input").filter((b) => t.visible(b)).map((b) => b.textContent.trim()).join("|") === "Look at the folder again", `only the check button: ${t.qa("button, input").filter((b) => t.visible(b)).map((b) => b.textContent).join("|")}`);
    eq(t.world.posts().length, 0, "nothing was sent");
    // "Look at the folder again": one more look, the focus stays on the button, and a file that appeared is shown
    t.q(".vc-empty .vc-btn").focus();
    const looks = t.world.count("GET", `api/rec/${RID}/voice`);
    world.fileState = "found";
    t.click(".vc-empty .vc-btn");
    await t.settle();
    eq(t.world.count("GET", `api/rec/${RID}/voice`), looks + 1, "one more look");
    eq(t.state().state, "needs_confirmation", "the file that appeared");
    check(t.visible(t.q(".vc-form")) && !t.visible(t.q(".vc-empty")), "the confirmation is there now");
    check(t.q(".vc-root").contains(document.activeElement) && document.activeElement !== document.body, "the focus did not fall to the page");
    t.shown();
    cleanup();
  }
});

add("tab: a confirmation that is not usable (no text, no mark, no `can`) leaves every control off and says why", async () => {
  const world = makeWorld(await api());
  world.override = (d) => ({ ...d, confirmation: { ...d.confirmation, text: "" } });
  let t = await mountTab(world);
  await t.show();
  check(t.text(".vc-quote").includes("did not send the confirmation text") && t.q(".vc-form .vc-primary").disabled && t.q(TICK).disabled, "no text: nothing to confirm");
  cleanup();
  world.override = (d) => ({ ...d, file: { ...d.file, mark: "not-a-mark" } });
  t = await mountTab(world);
  await t.show();
  check(t.text(".vc-form .vc-hint:last-of-type").includes("did not send the facts") || t.text(".vc-form").includes("did not send the facts"), "no mark: nothing to confirm");
  check(t.q(TICK).disabled && t.q(".vc-form .vc-primary").disabled, "no mark: tick and button are off");
  cleanup();
  world.override = (d) => { const { can, ...rest } = d; return rest; };
  t = await mountTab(world);
  await t.show();
  await typeInto(t, REFERENCE, "x");
  t.q(TICK).checked = true;
  t.q(TICK).dispatchEvent(new Event("change", { bubbles: true }));
  check(t.q(".vc-form .vc-primary").disabled, "without `can` the Confirm button stays off although the page's own rule is met");
  t.q(".vc-form .vc-primary").click();
  await settleDom();
  eq(t.world.posts().length, 0, "and nothing is sent");
});

// ================================================================= THE TAB: the confirmation

add("tab: a file that waits for a confirmation shows its properties (never a name), the server's text WORD FOR WORD, the experimental note, and Analyse is off", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  eq(t.state().state, "needs_confirmation", "the state");
  eq(t.text(".vc-state"), SERVER_STATE_TEXT.needs_confirmation, "the state sentence");
  eq([...t.qa(".vc-facts")[0].querySelectorAll("dd")].map((d) => d.textContent), ["0:20:34", "44,100 per second", "2", "207.7 MB"], "length 1234.5 s, rate, channels, size 217,780,044 bytes");
  eq(t.text(".vc-quote"), CONFIRMATION, "the confirmation text, exactly as the server sent it");
  check(t.text(".vc-quote").includes("The results are estimates, not feelings."), "the text keeps its own caveat");
  check(t.text(".vc-lead").includes("one number of each for every 0.2 seconds") && t.text(".vc-caveat").includes("never reads the sound track of the scene video"), "what the add-on is and is not");
  check(/not validated on real recordings/.test(t.text(".vc-banner")), "the banner");
  check(t.text().includes("never a name") && t.text(".vc-field").includes("does not send or keep this"), "the reference is a form or file number, never a name, and is not kept");
  check(t.text(".vc-confirmed") !== null && !t.visible(t.q(".vc-confirmed")), "the confirmed box is hidden");
  const analyse = t.btn("Analyse");
  check(analyse.disabled, "Analyse is off");
  check(analyse.getAttribute("aria-describedby") && document.getElementById(analyse.getAttribute("aria-describedby")).textContent.includes("Confirm first"), "and says why");
  check(t.q(".vc-form .vc-primary").disabled, "Confirm is off");
  check(!/\.wav|\.mp4|[A-Za-z]:\\|\/Users\//i.test(t.text()), "no name or path anywhere");
  t.shown();
});

add("tab: Confirm needs the tick AND a reference, every time: either alone, an empty or blank reference, or an unticked box keeps it off, and a click on it sends nothing", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  const confirm = () => t.q(".vc-form .vc-primary");
  eq([t.q(TICK).checked, t.q(REFERENCE).value], [false, ""], "the tick box and the reference are never filled in for the person");
  const tick = (on) => { t.q(TICK).checked = on; t.q(TICK).dispatchEvent(new Event("change", { bubbles: true })); };
  check(confirm().disabled, "nothing: off");
  tick(true);
  check(confirm().disabled, "the tick alone: off");
  tick(false);
  await typeInto(t, REFERENCE, "form 17 A");
  check(confirm().disabled, "the reference alone: off");
  tick(true);
  check(!confirm().disabled, "both: on");
  await typeInto(t, REFERENCE, "   ");
  check(confirm().disabled, "a blank reference: off");
  await typeInto(t, REFERENCE, "F-17");
  check(!confirm().disabled, "on again");
  tick(false);
  check(confirm().disabled, "the tick taken away: off");
  t.q(".vc-form .vc-primary").click();                              // (a click on a disabled button does nothing)
  await t.handle.internals.doConfirm();
  await settleDom();
  eq(t.world.posts().length, 0, "nothing was sent, not even by the page's own function");
  eq(t.q(REFERENCE).maxLength, 60, "the reference is at most 60 characters");
});

add("tab: Confirm sends the version of the text on the screen and the mark of the file on the screen, and NOTHING else (the reference is never sent); afterwards the form is gone, the tick and the reference are cleared and the focus is on the heading of the confirmation", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.q(".vc-form .vc-primary").focus();
  t.q(TICK).checked = true;
  t.q(TICK).dispatchEvent(new Event("change", { bubbles: true }));
  await typeInto(t, REFERENCE, "form 17 A");
  t.q(".vc-form .vc-primary").focus();
  t.click(".vc-form .vc-primary");
  await t.settle();
  eq(world.posts(), [{ m: "POST", path: `api/rec/${RID}/voice/confirm`, body: { version: 1, mark: MARK } }], "exactly one request, with the version and the mark");
  check(!JSON.stringify(world.calls).includes("form 17"), "the reference went nowhere");
  eq(t.state().state, "ready", "the server's word: ready");
  check(!t.visible(t.q(".vc-form")) && t.visible(t.q(".vc-confirmed")), "the form is gone, the confirmed box is there");
  eq([t.q(TICK).checked, t.q(REFERENCE).value], [false, ""], "tick and reference are cleared");
  eq(t.text(".vc-state"), SERVER_STATE_TEXT.ready, "the state sentence");
  check(t.text(".vc-quote") === CONFIRMATION, "the text that was confirmed stays on the screen");
  same(document.activeElement, headingOf(t, "Confirmation"), "the focus went to the heading of the confirmation (the button that was pressed is gone; Withdraw, which would undo it, does not have the focus)");
  eq(await writesByAnotherPress(t, world), 0, "a second press of Enter or Space on what has the focus now sends nothing");
  eq(t.state().state, "ready", "and the confirmation stands");
  check(!t.btn("Analyse").disabled, "Analyse is on now: the server says so");
  check(t.text(".vc-confirmed").includes("until GazeWake is closed or you withdraw it") && t.text(".vc-confirmed").includes("asks for a new confirmation") && t.text(".vc-confirmed").includes("leaves all of these the same is not seen"), "what the confirmation covers, and what it does not see");
  check(t.text(".vc-confirmed").includes("Withdrawing also stops a running analysis and throws away the numbers shown here"), "what Withdraw does besides");
  eq(world.violations, [], "no violation");
  // another version of the text, another mark: the ones on the screen go back
  cleanup();
  const w7 = makeWorld(await api(), { version: 7, mark: "ffffffffffff", text: `${CONFIRMATION} (seventh)` });
  const t7 = await mountTab(w7);
  await t7.show();
  await confirmFlow(t7);
  eq(w7.posts().map((p) => p.body), [{ version: 7, mark: "ffffffffffff" }], "the version and the mark of THIS text and THIS file");
  eq(t7.state().state, "ready", "accepted");
});

add("tab: Confirm answered twice in a row (a double click) sends one request", async () => {
  const world = makeWorld(await api());
  let release;
  world.held.set(`POST api/rec/${RID}/voice/confirm`, new Promise((r) => { release = r; }));
  const t = await mountTab(world);
  await t.show();
  await confirmFlowStart(t);
  t.click(".vc-form .vc-primary");
  await world.arrived(`POST api/rec/${RID}/voice/confirm`);
  t.click(".vc-form .vc-primary");
  t.handle.internals.doConfirm();
  await settleDom();
  eq(world.count("POST", `api/rec/${RID}/voice/confirm`), 1, "one request while the first is on its way");
  check(t.state().busy && t.q(".vc-form .vc-primary").disabled && t.q(TICK).disabled && t.q(REFERENCE).disabled, "everything is off while it is on its way");
  release();
  await t.settle();
  eq([world.count("POST", `api/rec/${RID}/voice/confirm`), t.state().state], [1, "ready"], "still one, and confirmed");
});
async function confirmFlowStart(t) {
  t.q(TICK).checked = true;
  t.q(TICK).dispatchEvent(new Event("change", { bubbles: true }));
  await typeInto(t, REFERENCE, "F-1");
}

add("tab: a refused confirmation (the file was replaced) shows the server's own sentence, looks again, and takes the tick away because the file is another one now", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  await confirmFlowStart(t);
  world.replaceFile();                                               // between looking and pressing: the file under the page is another one now
  t.click(".vc-form .vc-primary");
  await t.settle();
  await until(() => t.state().requests.status >= 2 && !t.state().inFlight, 2000, "the page did not look again");
  check(t.text(".vc-confirmmessage").includes(SENTENCE.file_changed), `the server's sentence: ${t.text(".vc-confirmmessage")}`);
  check(t.text(".vc-confirmmessage").startsWith("The confirmation was not accepted."), "and what it was about");
  eq([t.state().state, t.q(TICK).checked, t.state().confirmed], ["needs_confirmation", false, false], "still not confirmed, and the tick is gone: it was for another file");
  check(t.state().announced >= 1, "and it was spoken");
  eq(world.violations, [], "no violation");
  // a text of another version: the same, with the other sentence
  const w2 = makeWorld(await api());
  const t2 = await mountTab(w2);
  await t2.show();
  await confirmFlowStart(t2);
  w2.version = 2;
  w2.text = `${CONFIRMATION} (second version)`;
  t2.click(".vc-form .vc-primary");
  await t2.settle();
  await until(() => !t2.state().inFlight && t2.text(".vc-quote").includes("second version"), 2000, "the page did not show the new text");
  check(t2.text(".vc-confirmmessage").includes(SENTENCE.confirmation_version), "the sentence of the other version");
  eq(t2.q(TICK).checked, false, "the tick is gone: the text changed");
  eq(t2.state().state, "needs_confirmation", "not confirmed");
});

add("tab: a tick is taken away when the text or the file changes under it, with no action of the person (and when the file no longer waits for a confirmation)", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  await confirmFlowStart(t);
  const spoken = t.state().announced;
  await t.handle.internals.loadStatus();
  eq([t.q(TICK).checked, t.q(REFERENCE).value], [true, "F-1"], "an unchanged status leaves the tick and the reference alone");
  world.text = `${CONFIRMATION} Changed.`;
  await t.handle.internals.loadStatus();
  eq(t.q(TICK).checked, false, "another text: the tick is gone");
  eq(t.text(".vc-sr").trim(), "The text or the file changed, so the tick was taken away. Please read it again.", "and what is said to the person");
  check(t.state().announced > spoken, "and the person is told");
  check(t.text(".vc-quote").endsWith("Changed."), "the new text is on the screen");
  await confirmFlowStart(t);
  world.replaceFile();
  await t.handle.internals.loadStatus();
  eq(t.q(TICK).checked, false, "another file (another mark): the tick is gone");
  await confirmFlowStart(t);
  world.fileState = "no_file";
  await t.handle.internals.loadStatus();
  world.fileState = "found";
  await t.handle.internals.loadStatus();
  eq([t.q(TICK).checked, t.q(REFERENCE).value], [false, ""], "a file that was gone in between: nothing is kept for it");
});

add("tab: a confirmation that existed for another version of the file says so, and the form is there again", async () => {
  const world = makeWorld(await api(), { given: true });
  const t = await mountTab(world);
  await t.show();
  eq(t.state().state, "ready", "confirmed");
  check(!t.visible(t.q(".vc-problem")), "no note while the confirmation counts");
  world.replaceFile();
  await t.handle.internals.loadStatus();
  eq([t.state().state, t.state().confirmed], ["needs_confirmation", false], "the file is another one: not confirmed");
  check(t.visible(t.q(".vc-problem")) && t.text(".vc-problem") === "The file is not the one that was confirmed: it was replaced or changed. Please read the text again and confirm again.", `the note: ${t.text(".vc-problem")}`);
  t.shown();
  check(t.visible(t.q(".vc-form")) && t.btn("Analyse").disabled, "the form is back, Analyse is off");
});

add("tab: Withdraw is off when the server says that there is nothing to withdraw, and the status is looked at once when the tab comes to the front", async () => {
  const world = makeWorld(await api(), { given: true });
  world.override = (d) => ({ ...d, can: { ...d.can, revoke: false } });
  const t = await mountTab(world);
  await t.show();
  check(t.btn("Withdraw the confirmation").disabled, "can.revoke is false: off");
  await t.handle.internals.doRevoke();
  eq(world.posts().length, 0, "and the page's own function sends nothing");
  cleanup();
  // the folder changes while the tab is not the one on the screen: it is looked at when the tab is shown again
  const w2 = makeWorld(await api(), { fileState: "no_file" });
  const t2 = await mountTab(w2);
  await t2.show();
  eq(t2.state().state, "no_file", "no file at first");
  t2.handle.onHide();
  w2.fileState = "found";
  const looks = w2.count("GET", `api/rec/${RID}/voice`);
  t2.handle.onShow();
  await t2.settle();
  eq([w2.count("GET", `api/rec/${RID}/voice`), t2.state().state], [looks + 1, "needs_confirmation"], "one look when the tab is shown again, and the file that came is there");
  t2.handle.onShow();
  await t2.settle();
  eq(w2.count("GET", `api/rec/${RID}/voice`), looks + 2, "once for each time it is shown, never a poll");
  eq(t2.timers.pending().length, 0, "and no timer while nothing runs");
});

add("tab: Withdraw sends {}, takes the confirmation and the numbers away, unticks everything, and gives the focus to the tick box", async () => {
  const world = makeWorld(await api(), { given: true });
  world.outcome = { state: "done" };
  world.result = clone(SUMMARY);
  const t = await mountTab(world);
  await t.show();
  eq(t.state().state, "done", "a finished analysis of a confirmed file");
  t.btn("Withdraw the confirmation").focus();
  t.click(t.btn("Withdraw the confirmation"));
  await t.settle();
  eq(world.posts(), [{ m: "POST", path: `api/rec/${RID}/voice/revoke`, body: {} }], "one request with an empty body");
  eq([t.state().state, t.state().confirmed, t.state().resultShown, t.q(TICK).checked, t.q(REFERENCE).value], ["needs_confirmation", false, false, false, ""], "back to the start");
  check(t.btn("Analyse").disabled && !t.visible(t.q(".vc-track")), "no Analyse, no numbers");
  same(document.activeElement, t.q(TICK), "the focus is in the form, on the tick box");
  eq(world.violations, [], "no violation");
});

// ================================================================= THE TAB: Analyse, the progress, Stop

add("tab: Analyse is on only when the SERVER says so: a tick box, a local state or a confirmation without `can` never turn it on, and the page's own function sends nothing then", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  await confirmFlowStart(t);
  check(t.btn("Analyse").disabled, "ticked and typed, not confirmed: off");
  await t.handle.internals.doAnalyse();
  eq(world.posts().length, 0, "no request");
  cleanup();
  const w2 = makeWorld(await api(), { given: true });
  w2.override = (d) => ({ ...d, can: { ...d.can, analyse: false } });
  const t2 = await mountTab(w2);
  await t2.show();
  eq(t2.state().state, "ready", "confirmed");
  check(t2.btn("Analyse").disabled, "confirmed but the server's `can.analyse` is false: off");
  await t2.handle.internals.doAnalyse();
  eq(w2.posts().length, 0, "no request");
  cleanup();
  const w3 = makeWorld(await api());
  w3.override = (d) => ({ ...d, can: { ...d.can, analyse: true } });                       // a server that says yes although the confirmation is not given
  const t3 = await mountTab(w3);
  await t3.show();
  check(t3.btn("Analyse").disabled, "`can.analyse` without a given confirmation: off (both must say yes)");
  await t3.handle.internals.doAnalyse();
  eq(w3.posts().length, 0, "no request");
});

add("tab: a control that goes away hands the focus on even when the browser has moved the focus to the page already (a window that has the focus does that when a control is hidden)", async () => {
  const world = makeWorld(await api(), { given: true });
  const t = await mountTab(world);
  await t.show();
  let release;
  world.held.set(`POST api/rec/${RID}/voice/analyse`, new Promise((r) => { release = r; }));
  t.btn("Analyse").focus();
  t.click(t.btn("Analyse"));
  await world.arrived(`POST api/rec/${RID}/voice/analyse`);
  document.activeElement.blur();                                    // what the browser does when it hides the focused control: the focus is on the page
  same(document.activeElement, document.body, "the focus is on the page");
  release();
  await t.settle();
  same(document.activeElement, headingOf(t, "Analysis"), "the focus went on to the heading of the analysis");
  // a person who moved the focus to another control of the page in the meantime is left alone
  const other = document.createElement("button");
  other.textContent = "elsewhere";
  document.body.append(other);
  live.push(() => other.remove());
  world.held.set(`POST api/rec/${RID}/voice/cancel`, new Promise((r) => { release = r; }));
  t.btn("Stop the analysis").focus();
  t.click(t.btn("Stop the analysis"));
  await world.arrived(`POST api/rec/${RID}/voice/cancel`);
  other.focus();
  release();
  await t.settle();
  same(document.activeElement, other, "the focus stays where the person put it");
});

add("tab: Analyse sends {}, shows the progress at once, one timer at most, the focus on the heading of the analysis; the progress route moves the bar, the percentage and the time left", async () => {
  const world = makeWorld(await api(), { given: true });
  const t = await mountTab(world);
  await t.show();
  eq(t.timers.pending().length, 0, "no timer while nothing runs");
  eq(world.count("GET", `api/rec/${RID}/voice/progress`), 0, "no progress request while nothing runs");
  t.btn("Analyse").focus();
  t.click(t.btn("Analyse"));
  await t.settle();
  eq(world.posts(), [{ m: "POST", path: `api/rec/${RID}/voice/analyse`, body: {} }], "one request with an empty body");
  eq(t.state().state, "running", "the server's word");
  check(t.visible(t.q(".vc-progress")) && t.visible(t.btn("Stop the analysis")) && !t.visible(t.q(".vc-actions .vc-primary")), "progress and Stop, no Analyse");
  check(!t.visible(t.btn("Forget the results")) && !t.visible(t.q(OFFSET)) && !t.visible(t.btn("Download the numbers (CSV)")), "no numbers and no numbers file while it runs");
  t.shown();
  same(document.activeElement, headingOf(t, "Analysis"), "the focus moved to the heading of the analysis, not to Stop (a second press would stop the job that was just started)");
  eq(await writesByAnotherPress(t, world), 0, "a second press of Enter or Space on what has the focus now sends nothing");
  eq(t.state().state, "running", "and the job runs");
  eq(t.timers.pending().map((x) => x.ms), [1000], "exactly one timer, a second away");
  eq([t.q(".vc-progress").value, t.text(".vc-progressline"), t.text(".vc-eta")], [0, "0 % done.", "Working out how long this takes ..."], "at the start: no time left known");
  world.advance(0.375, 200);
  await t.round();
  eq(world.count("GET", `api/rec/${RID}/voice/progress`), 1, "one look at the progress");
  eq([t.q(".vc-progress").value, t.text(".vc-progressline"), t.text(".vc-eta")], [37, "37 % done.", "Time left: about 3 minutes."], "0.375 is 37 % (rounded down), 200 s is about 3 minutes");
  eq(t.timers.pending().length, 1, "the next look is waiting: one timer");
  world.advance(0.999, 20);
  await t.round();
  eq([t.q(".vc-progress").value, t.text(".vc-progressline"), t.text(".vc-eta")], [99, "99 % done.", "Time left: less than a minute."], "0.999 is 99 %, never 100 while it runs");
  world.advance(1, 0);
  await t.round();
  eq([t.q(".vc-progress").value, t.text(".vc-progressline")], [99, "99 % done."], "a job that says 1 is still 99 % while the server says that it runs");
  eq(t.q(".vc-progress").getAttribute("aria-label"), "Progress of the analysis", "the bar has a name");
  eq(world.violations, [], "no violation");
});

add("tab: the progress is asked for only while the tab is the one on the screen, the page is visible and an analysis runs: hide, show, hide twice, a hidden page and destroy never leave two timers or a request behind", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world);
  eq(t.timers.pending().length, 1, "one timer after the first show");
  t.handle.onShow();
  t.handle.onShow();
  await t.settle();
  eq(t.timers.pending().length, 1, "showing again does not make a second timer");
  t.handle.onHide();
  eq(t.timers.pending().length, 0, "hidden: no timer");
  const asked = world.calls.length;
  t.handle.internals.ensurePolling();
  eq(t.timers.pending().length, 0, "hidden: nothing starts it again");
  await settleDom();
  eq(world.calls.length, asked, "hidden: no request");
  t.handle.onHide();
  eq(t.timers.pending().length, 0, "hidden twice: still none");
  t.handle.onShow();
  await t.settle();
  eq([t.timers.pending().length, t.state().shown], [1, true], "shown again: one timer");
  // a hidden page (another browser tab)
  const hide = (hidden) => { Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") }); document.dispatchEvent(new Event("visibilitychange")); };
  live.push(() => { delete document.visibilityState; });
  hide(true);
  eq(t.timers.pending().length, 0, "a hidden page: no timer");
  t.handle.internals.ensurePolling();
  eq(t.timers.pending().length, 0, "a hidden page: nothing starts one");
  hide(false);
  eq(t.timers.pending().length, 1, "a page that is shown again: one timer");
  hide(false);
  eq(t.timers.pending().length, 1, "and again: still one");
  const added = [], removed = [];
  const addL = document.addEventListener, removeL = document.removeEventListener;
  document.addEventListener = function (type, ...rest) { if (type === "visibilitychange") added.push(rest[0]); return addL.call(this, type, ...rest); };
  document.removeEventListener = function (type, ...rest) { if (type === "visibilitychange") removed.push(rest[0]); return removeL.call(this, type, ...rest); };
  live.push(() => { delete document.addEventListener; delete document.removeEventListener; });
  const w2 = makeWorld(await api());
  const t2 = await mountTab(w2);
  t2.handle.destroy();
  delete document.addEventListener;
  delete document.removeEventListener;
  eq([added.length, removed.length, removed[0] === added[0]], [1, 1, true], "a tab that is destroyed takes its visibility listener away (the same function that it added)");
  t.handle.destroy();
  eq(t.timers.pending().length, 0, "destroyed while a timer was waiting: no timer");
  hide(true);
  hide(false);
  eq(t.timers.pending().length, 0, "destroyed: the visibility event does nothing");
  const after = world.calls.length;
  await settleDom();
  eq(world.calls.length, after, "destroyed: no request");
  delete document.visibilityState;
});

add("tab: a timer that fires after the tab was hidden, or while a look is still on its way, does nothing and makes no second timer", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world);
  let release;
  world.held.set(`GET api/rec/${RID}/voice/progress`, new Promise((r) => { release = r; }));
  const first = t.timers.fire();                                    // a look that does not come back yet
  await world.arrived(`GET api/rec/${RID}/voice/progress`);
  eq(t.timers.pending().length, 0, "while it is on its way no timer waits");
  t.handle.internals.ensurePolling();
  eq(t.timers.pending().length, 0, "and nobody makes one");
  t.handle.onHide();
  release();
  await first;
  await settleDom();
  eq(t.timers.pending().length, 0, "hidden while a look was on its way: nothing is scheduled when it ends");
  world.held.delete(`GET api/rec/${RID}/voice/progress`);
  t.handle.onShow();
  await t.settle();
  eq(t.timers.pending().length, 1, "shown again: exactly one");
});

add("tab: when the progress route says that the job is over, the tab looks at the status once, shows the numbers, and stops asking", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world, 0.5, 60);
  world.finish();
  const statusBefore = world.count("GET", `api/rec/${RID}/voice`);
  await t.round();
  await t.settle();
  eq(world.count("GET", `api/rec/${RID}/voice`), statusBefore + 1, "one look at the status");
  eq([t.state().state, t.state().resultShown, t.timers.pending().length], ["done", true, 0], "done, the numbers are there, no timer");
  check(!t.visible(t.q(".vc-progress")) && !t.visible(t.btn("Stop the analysis")), "no bar, no Stop");
  eq(t.text(".vc-state"), SERVER_STATE_TEXT.done, "the sentence");
  check(t.state().announced >= 1, "the end of the job was spoken");
  const asked = world.calls.length;
  t.handle.internals.ensurePolling();
  await settleDom();
  eq(world.calls.length, asked, "nothing more is asked");
  // a job that fails
  const w2 = makeWorld(await api());
  const t2 = await runningTab(w2, 0.5, 60);
  w2.failJob();
  await t2.round();
  await t2.settle();
  eq([t2.state().state, t2.text(".vc-state"), t2.timers.pending().length], ["failed", "The analysis stopped before it was finished. Nothing was kept.", 0], "failed: the server's sentence, no timer");
  check(!t2.visible(t2.q(".vc-progress")) && !t2.state().resultShown && !/%/.test(t2.q(".vc-section:nth-of-type(4)").textContent), "no bar, no numbers, no percentage left");
  check(!t2.btn("Analyse again").disabled, "and the file can be analysed again (the server says so)");
});

add("tab: Stop sends {}, says \"Stopping ...\" at once and keeps saying it while the server's job is stopping, polls until the server says it is over, and then shows nothing of the job", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world, 0.4, 100);
  let release;
  world.held.set(`POST api/rec/${RID}/voice/cancel`, new Promise((r) => { release = r; }));
  t.btn("Stop the analysis").focus();
  t.click(t.btn("Stop the analysis"));
  await world.arrived(`POST api/rec/${RID}/voice/cancel`);
  eq([t.btn("Stopping ...").getAttribute("aria-disabled"), t.text(".vc-eta"), t.state().cancelling, document.activeElement === t.btn("Stopping ...")], ["true", "Stopping ...", true, true], "at once, while the answer is on its way; the button keeps the focus");
  t.shown();
  t.click(t.btn("Stopping ..."));
  release();
  await t.settle();
  eq(world.posts().filter((p) => p.path.endsWith("/cancel")), [{ m: "POST", path: `api/rec/${RID}/voice/cancel`, body: {} }], "one request");
  eq([t.state().state, t.state().cancelling, t.text(".vc-eta"), t.btn("Stopping ...").getAttribute("aria-disabled")], ["running", false, "Stopping ...", "true"], "the server's job is stopping: the page says so by the server's word");
  check(document.activeElement === t.btn("Stopping ..."), "the focus is still on the button that was pressed");
  await t.handle.internals.doCancel();
  eq(world.posts().filter((p) => p.path.endsWith("/cancel")).length, 1, "pressing it again sends nothing");
  world.override = (d) => ({ ...d, can: { ...d.can, cancel: true } });                       // even when the server forgets to say that it is stopping already
  await t.handle.internals.loadStatus();
  await t.handle.internals.doCancel();
  eq(world.posts().filter((p) => p.path.endsWith("/cancel")).length, 1, "the page's own word (job.stopping) keeps it from asking twice");
  world.override = null;
  eq(t.timers.pending().length, 1, "and keeps asking");
  await t.round();
  eq(world.count("GET", `api/rec/${RID}/voice/progress`), 1, "one look");
  check(t.text(".vc-eta") === "Stopping ...", "still stopping (the server has not said that it is over)");
  world.endCancelled();
  await t.round();
  await t.settle();
  eq([t.state().state, t.timers.pending().length, t.text(".vc-state")], ["cancelled", 0, "The analysis was stopped. Nothing was kept."], "over: the server's sentence, no timer");
  check(!t.visible(t.q(".vc-progress")) && !t.visible(t.btn("Stop the analysis")) && t.text(".vc-runmessage") === "", "no bar, no Stop, no message about the job");
  check(!t.btn("Analyse again").disabled, "the file can be analysed again");
  same(document.activeElement, headingOf(t, "Analysis"), "the focus went on to the heading of the analysis when Stop was gone (it did not fall to the page, and not to Analyse again, which a second press would start)");
  eq(await writesByAnotherPress(t, world), 0, "a second press of Enter or Space on what has the focus now starts nothing");
});

add("tab: a refused analysis (the confirmation was withdrawn in another window) shows the server's sentence under the analysis and looks again, and the sentence stays until the next action", async () => {
  const world = makeWorld(await api(), { given: true });
  const t = await mountTab(world);
  await t.show();
  world.given = false;                                               // withdrawn elsewhere: the page still thinks it is confirmed
  t.click(t.btn("Analyse"));
  await t.settle();
  await until(() => !t.state().inFlight && t.state().state === "needs_confirmation", 2000, "the page did not look again");
  check(t.text(".vc-runmessage").includes(SENTENCE.not_confirmed) && t.text(".vc-runmessage").startsWith("The analysis was not started."), `the sentence: ${t.text(".vc-runmessage")}`);
  eq(t.state().confirmed, false, "now the page knows it is not confirmed");
  check(t.btn("Analyse").disabled, "Analyse is off again");
  eq(world.violations, [], "no violation");
});

// ================================================================= THE TAB: the result and the numbers file

add("tab: the result is NUMBERS ONLY, worked out by the server: three estimates with their counts, lowest, average and highest, the step, the length and the method; no picture, no sound, no media element", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world);
  eq(t.state().state, "done", "done");
  const facts = [...t.qa(".vc-section")[4].querySelectorAll(":scope > .vc-facts dd")].map((d) => d.textContent);
  eq(facts, ["6,173", "0.2 seconds", "0:20:34", "Baseline estimates (experimental, not validated on real recordings)"], "steps, one number every, length, method");
  check(t.text().includes("Checked on made-up sound only; it may be wrong on a real recording."), "the method's own note is on the screen");
  const cards = t.qa(".vc-track").map((c) => [c.querySelector("h4").textContent, ...[...c.querySelectorAll("dd")].map((d) => d.textContent)]);
  eq(cards, [
    ["Sound level (estimate) (dBFS)", "6,173", "0", "-71.25", "-38.7", "-3.5"],
    ["Sound above the background (estimate) (0-1)", "6,173", "0", "0", "0.214", "1"],
    ["Pitch (estimate) (Hz)", "1,480", "4,693", "78.4", "164.9", "391.2"],
  ], "each estimate: steps with a number, without, lowest, average, highest");
  eq(t.qa(".vc-track dt").slice(0, 5).map((d) => d.textContent), ["Steps with a number", "Steps without a number", "Lowest", "Average", "Highest"], "the words");
  check(t.text(".vc-track:nth-of-type(3) .vc-hint").startsWith("An estimate of the pitch in hertz, only where a clear pitch was found"), "the server's hedged description of each estimate");
  eq(t.qa("canvas, audio, video, img, svg, picture, source, track, iframe, object, embed, script, style").length, 0, "no picture, no sound, no media element, no script");
  check(t.qa("*").every((e) => !["CANVAS", "AUDIO", "VIDEO", "IMG", "SVG"].includes(e.tagName.toUpperCase())), "nothing of the kind");
  check(t.text().includes("Numbers only, worked out from the whole file. They are estimates") && t.text().includes("other people's voices"), "the numbers are called estimates, and other people's voices are named");
  t.shown();
  check(t.visible(t.btn("Forget the results")) && t.visible(t.q(".vc-offset")) && t.visible(t.btn("Download the numbers (CSV)")), "forget, offset and download are there");
});

add("tab: the download needs an offset that is a number of seconds: off while the field is empty (with the reason), off and marked wrong for anything else, on at 0, at the limits and not beyond them", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world);
  const download = () => t.btn("Download the numbers (CSV)");
  const state = () => t.text(".vc-offsetstate");
  check(download().disabled && state() === "Enter the offset first. The download stays off until you do.", `empty: ${state()}`);
  eq(t.q(OFFSET).value, "", "the field is never filled in for the person (0 is an answer, not a default)");
  eq(t.q(OFFSET).getAttribute("aria-invalid"), "false", "an empty field is not an error");
  const table = [
    ["abc", false, "That is not a usable offset. Use a number of seconds such as 12.5 or -3, between -86,400 and 86,400."],
    ["12,5", true, "The numbers will be placed 12.5 seconds after the start of the video."],
    ["-3", true, "The numbers will be placed 3 seconds before the start of the video."],
    ["1", true, "The numbers will be placed 1 second after the start of the video."],
    ["-1", true, "The numbers will be placed 1 second before the start of the video."],
    ["0", true, "The numbers will be placed at the start of the video."],
    ["86400", true, "The numbers will be placed 86400 seconds after the start of the video."],
    ["-86400", true, "The numbers will be placed 86400 seconds before the start of the video."],
    ["86400.5", false, null],
    ["-86401", false, null],
    ["1e3", false, null],
    ["", false, "Enter the offset first. The download stays off until you do."],
  ];
  for (const [text, on, sentence] of table) {
    await typeInto(t, OFFSET, text);
    eq([text, !download().disabled], [text, on], "the button");
    if (sentence !== null) eq([text, state()], [text, sentence], "the sentence");
    eq([text, t.q(OFFSET).getAttribute("aria-invalid")], [text, on || text === "" ? "false" : "true"], "marked wrong only when it is wrong");
  }
  const d = download().getAttribute("aria-describedby");
  check(d && document.getElementById(d.split(" ")[0]) && document.getElementById(d).textContent === state(), "the button names its reason");
  await typeInto(t, OFFSET, "5");
  check(!download().disabled, "a usable offset: on");
  world.override = (doc) => ({ ...doc, can: { ...doc.can, download: false } });
  await t.handle.internals.loadStatus();
  check(download().disabled, "the server's can.download is false: off, although the offset is fine");
  await t.handle.internals.doDownload();
  eq(world.calls.filter((c) => c.m === "BIN").length, 0, "and the page's own function asks for nothing");
  eq(world.calls.filter((c) => c.m === "BIN").length, 0, "nothing was downloaded by typing");
});

add("tab: the download asks for the file with the typed offset (a point as the decimal sign), hands the server's bytes to the browser under the server's file name, once for a double click or Enter, and keeps the focus", async () => {
  const world = makeWorld(await api());
  const got = catchDownloads();
  const t = await doneTab(world);
  await typeInto(t, OFFSET, "-12,5");
  t.q(OFFSET).focus();
  t.q(OFFSET).dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  t.click(t.btn("Download the numbers (CSV)"));
  await t.settle();
  await until(() => got.clicks.length >= 1, 2000, "no download was handed over");
  eq(world.calls.filter((c) => c.m === "BIN").map((c) => c.path), [`api/rec/${RID}/voice/sound_estimates.csv?offset_s=-12.5`], "one request with the offset (a double click and Enter made one)");
  eq(world.offsets, ["-12.5"], "the server saw -12.5");
  eq(got.clicks.map((c) => c.download), ["sound_estimates.csv"], "the name the server gave");
  eq(got.blobs.length, 1, "one file");
  eq(await got.blobs[0].text(), CSV_TEXT, "the server's bytes, as they were");
  eq(got.blobs[0].type, "text/csv", "of the kind CSV");
  check(t.text(".vc-downloadmessage") === "The file was handed to your browser. Look in its download folder.", `the message: ${t.text(".vc-downloadmessage")}`);
  check(t.text(".vc-next").includes("signals folder") && t.text(".vc-next").includes("Alignment tab") && t.text(".vc-next").includes("download folder"), "what to do next, and where the browser saved it");
  check(document.activeElement !== document.body, "the focus did not fall to the page");
  // the server names the file differently: the page uses that name; a name that is no file name is not used
  world.fileName = "sound_estimates_unaligned.csv";
  await t.handle.internals.loadStatus();
  await t.press(t.btn("Download the numbers (CSV)"));
  await until(() => got.clicks.length >= 2, 2000, "no second download");
  eq(got.clicks[1].download, "sound_estimates_unaligned.csv", "the server's name, whatever it is");
  world.fileName = "../x.csv";
  await t.handle.internals.loadStatus();
  await t.press(t.btn("Download the numbers (CSV)"));
  await until(() => got.clicks.length >= 3, 2000, "no third download");
  eq(got.clicks[2].download, "sound_estimates.csv", "a name with a path in it is not used");
  eq(world.violations, [], "no violation");
});

add("tab: a download that fails (no numbers any more, an empty answer, a page that is out of date) says so in the server's words, hands nothing over, and leaves the button usable", async () => {
  const a = await api();
  const world = makeWorld(a);
  const got = catchDownloads();
  const t = await doneTab(world);
  await typeInto(t, OFFSET, "5");
  world.result = null;                                              // forgotten in another window
  await t.press(t.btn("Download the numbers (CSV)"));
  check(t.text(".vc-downloadmessage") === `The file could not be made. ${SENTENCE.no_result}`, `the sentence: ${t.text(".vc-downloadmessage")}`);
  eq(got.clicks.length, 0, "nothing was handed over");
  check(!t.btn("Download the numbers (CSV)").disabled || !t.state().resultShown, "usable, or the numbers are gone");
  cleanup();
  const w2 = makeWorld(a);
  const got2 = catchDownloads();
  const t2 = await doneTab(w2);
  await typeInto(t2, OFFSET, "5");
  w2.bytes = new Uint8Array(0);
  await t2.press(t2.btn("Download the numbers (CSV)"));
  check(t2.text(".vc-downloadmessage") === "The file could not be made. GazeWake sent an empty file, so nothing was saved.", `the sentence: ${t2.text(".vc-downloadmessage")}`);
  eq(got2.clicks.length, 0, "nothing was handed over");
  cleanup();
  const w3 = makeWorld(a);
  const t3 = await doneTab(w3);
  await typeInto(t3, OFFSET, "5");
  w3.failNext.set(`BIN api/rec/${RID}/voice/sound_estimates.csv?offset_s=5`, { n: 1, err: new a.ApiError("GazeWake could not find the file of sound numbers. This GazeWake window was closed or restarted, so this page is out of date. Close this tab and open GazeWake again.", 404) });
  await t3.press(t3.btn("Download the numbers (CSV)"));
  check(t3.text(".vc-status").includes("out of date"), "the page says that it is out of date");
  eq(t3.state().stale, true, "and goes off");
});

add("tab: an offset belongs to the numbers it was typed for: forgotten, withdrawn, replaced or analysed again, the next numbers start with an empty field and a download that is off", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world);
  const download = () => t.btn("Download the numbers (CSV)");
  await typeInto(t, OFFSET, "12.5");
  check(!download().disabled, "typed: on");
  // forgotten, analysed again
  await t.press(t.btn("Forget the results"));
  eq(t.q(OFFSET).value, "", "forgotten: the field is empty");
  await t.press(t.btn("Analyse"));
  eq(t.state().state, "running", "running again");
  world.finish();
  await t.round();
  await t.settle();
  eq([t.state().state, t.state().resultShown], ["done", true], "the new numbers are there");
  eq([t.q(OFFSET).value, download().disabled, t.text(".vc-offsetstate")], ["", true, "Enter the offset first. The download stays off until you do."], "and they start with no offset, and the download off");
  // the file is replaced under the numbers, confirmed and analysed again
  await typeInto(t, OFFSET, "-3");
  world.replaceFile();
  await t.handle.internals.loadStatus();
  eq([t.state().state, t.state().resultShown, t.q(OFFSET).value], ["needs_confirmation", false, ""], "replaced: the numbers and the offset are gone");
  await confirmFlow(t);
  await t.press(t.btn("Analyse"));
  world.finish();
  await t.round();
  await t.settle();
  eq([t.state().state, t.q(OFFSET).value, download().disabled], ["done", "", true], "the numbers of the new file start with no offset");
  // withdrawn
  await typeInto(t, OFFSET, "7");
  await t.press(t.btn("Withdraw the confirmation"));
  eq(t.q(OFFSET).value, "", "withdrawn: the field is empty");
  // a status that still has the numbers keeps what was typed (it is for these numbers)
  const w2 = makeWorld(await api());
  const t2 = await doneTab(w2);
  await typeInto(t2, OFFSET, "4");
  await t2.handle.internals.loadStatus();
  eq(t2.q(OFFSET).value, "4", "the same numbers: the offset stays");
});

add("tab: Forget sends {}, takes the numbers and the numbers file away with their messages, and moves the focus to a control that is still there", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world);
  await typeInto(t, OFFSET, "5");
  t.btn("Forget the results").focus();
  t.click(t.btn("Forget the results"));
  await t.settle();
  eq(world.posts(), [{ m: "POST", path: `api/rec/${RID}/voice/forget`, body: {} }], "one request with an empty body");
  eq([t.state().resultShown, t.state().state], [false, "ready"], "the numbers are gone, the file is confirmed still");
  check(!t.visible(t.q(".vc-track")) && !t.visible(t.q(".vc-offset")) && t.text(".vc-forgetmessage") === "" && t.text(".vc-downloadmessage") === "", "no numbers, no numbers file, no old message");
  check(document.activeElement && document.activeElement !== document.body && t.q(".vc-root").contains(document.activeElement) && !document.activeElement.disabled, `the focus is on ${document.activeElement && (document.activeElement.textContent || document.activeElement.tagName)}`);
  same(document.activeElement, headingOf(t, "Analysis"), "on the heading of the analysis (Analyse, the next thing to do, is one Tab away: a second press must not start a whole new run)");
  eq(await writesByAnotherPress(t, world), 0, "a second press of Enter or Space on what has the focus now sends nothing");
});

add("tab: a forgotten result does not come back from an old answer that arrives later", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world);
  let release;
  world.held.set(`GET api/rec/${RID}/voice`, new Promise((r) => { release = r; }));
  const old = t.handle.internals.loadStatus();                      // an old look: the server answered it while the analysis was finished (the numbers are in it), the answer is late
  await world.arrived(`GET api/rec/${RID}/voice`);
  world.held.delete(`GET api/rec/${RID}/voice`);
  t.click(t.btn("Forget the results"));
  await until(() => !t.state().busy && world.count("POST", `api/rec/${RID}/voice/forget`) === 1, 3000, "the numbers were not forgotten");
  eq(t.state().resultShown, false, "forgotten");
  release();
  await old;
  await t.settle();
  eq([t.state().resultShown, t.state().state], [false, "ready"], "the old answer, which arrived after the newer one, did not bring the numbers back");
});

// ================================================================= THE TAB: failures of the server and of the network

add("tab: an answer that cannot be read leaves every control off and says so; a good answer after it brings the tab back", async () => {
  for (const bad of [{ state: "mystery" }, "ready", [], null, { state: "ready", extra: 1, can: undefined }.state, 42]) {
    const world = makeWorld(await api(), { given: true });
    world.override = () => bad;
    const t = await mountTab(world);
    await t.show();
    eq(t.state().state, null, `no usable state for ${JSON.stringify(bad)}`);
    check(t.text(".vc-status").startsWith("GazeWake sent something this page cannot read"), `the status line: ${t.text(".vc-status")}`);
    t.shown();
    check(t.qa("button, input").filter((b) => t.visible(b)).map((b) => b.textContent.trim()).join("|") === "Try again", `only Try again is on the screen: ${t.qa("button, input").filter((b) => t.visible(b)).map((b) => b.textContent.trim()).join("|")}`);
    check(!t.visible(t.q(".vc-form")) && !t.visible(t.q(".vc-quote")) && !t.visible(t.q(".vc-offset")), "no form, no text, no offset");
    await t.handle.internals.doAnalyse();
    await t.handle.internals.doConfirm();
    await t.handle.internals.doRevoke();
    eq(world.posts().length, 0, "the page's own functions send nothing either");
    world.override = null;
    t.click(t.btn("Try again"));
    await t.settle();
    eq([t.state().state, t.state().problem, t.visible(t.btn("Try again"))], ["ready", "", false], "the tab is back");
    cleanup();
  }
});

add("tab: a page that the server no longer knows (404 or 403) says what to do, goes off, and asks nothing more", async () => {
  const a = await api();
  for (const status of [404, 403]) {
    const world = makeWorld(a, { given: true });
    world.job = { fraction: 0.3, eta: 50, stopping: false };
    const t = await mountTab(world);
    await t.show();
    eq(t.timers.pending().length, 1, "polling");
    world.failNext.set(`GET api/rec/${RID}/voice/progress`, { n: 1, err: new a.ApiError("GazeWake could not find the voice add-on. This GazeWake window was closed or restarted, so this page is out of date. Close this tab and open GazeWake again.", status) });
    await t.round();
    check(t.text(".vc-status") === a.STALE_TEXT, `the sentence: ${t.text(".vc-status")}`);
    eq([t.state().stale, t.timers.pending().length], [true, 0], "off, no timer");
    check(!t.visible(t.q(".vc-form")) && t.qa("button").filter((b) => t.visible(b)).length === 0, "no control");
    const asked = world.calls.length;
    t.handle.onShow();
    t.handle.onHide();
    t.handle.onShow();
    await settleDom();
    check(world.calls.length <= asked + 2, "no polling after it (a look when the tab is shown is the most)");
    cleanup();
  }
});

add("tab: a network failure while an analysis runs says so, keeps the last numbers it had, asks again later and later (up to 5 s), says \"has not answered\" after three, and recovers by itself", async () => {
  const a = await api();
  const world = makeWorld(a, { given: true });
  world.job = { fraction: 0.3, eta: 50, stopping: false };
  const t = await mountTab(world);
  await t.show();
  world.failNext.set(`GET api/rec/${RID}/voice/progress`, { n: 4, err: new a.ApiError("GazeWake did not answer while loading the progress of the analysis. Check that the GazeWake window is still open, then reload this page.") });
  await t.round();
  check(t.text(".vc-status") === V.TEXT.pollFailed, `once: ${t.text(".vc-status")}`);
  t.shown();
  eq(t.q(".vc-progress").value, 30, "the bar keeps what it knew (30 %)");
  await t.round();
  await t.round();
  check(t.text(".vc-status") === V.TEXT.pollGone, `three in a row: ${t.text(".vc-status")}`);
  t.shown();
  await t.round();
  eq(t.timers.delays.slice(1), [2000, 4000, 5000, 5000], "the waits: a second at first, then doubling, never above 5 s (failures 1, 2, 3 and 4)");
  world.advance(0.6, 30);
  await t.round();
  eq([t.q(".vc-progress").value, t.text(".vc-status"), t.state().failures], [60, "Ready.", 0], "it recovers by itself and says nothing of the trouble any more");
  eq(t.timers.pending().length, 1, "one timer");
  eq(t.timers.delays[t.timers.delays.length - 1], 1000, "a second again");
});

add("tab: a first look that fails says so with Try again, and Try again looks once more", async () => {
  const a = await api();
  const world = makeWorld(a);
  world.failNext.set(`GET api/rec/${RID}/voice`, { n: 1, err: new a.ApiError("GazeWake did not answer while loading the voice add-on. Check that the GazeWake window is still open, then reload this page.") });
  const t = await mountTab(world);
  await t.ready();
  check(t.text(".vc-status").startsWith("The voice add-on could not be loaded. GazeWake did not answer"), `the sentence: ${t.text(".vc-status")}`);
  check(t.visible(t.btn("Try again")), "Try again is there");
  t.click(t.btn("Try again"));
  await t.settle();
  eq([t.state().state, t.text(".vc-status"), t.visible(t.btn("Try again"))], ["needs_confirmation", "Ready.", false], "it worked the second time");
});

add("tab: an old answer that arrives after a newer one never replaces it (a look that was on its way while a write was answered)", async () => {
  const world = makeWorld(await api(), { given: true });
  const t = await mountTab(world);
  await t.show();
  let release;
  world.held.set(`GET api/rec/${RID}/voice`, new Promise((r) => { release = r; }));
  const old = t.handle.internals.loadStatus();                      // asked while the file was "ready": the answer says "ready" and comes late
  await world.arrived(`GET api/rec/${RID}/voice`);
  world.held.delete(`GET api/rec/${RID}/voice`);
  t.click(t.btn("Analyse"));
  await until(() => !t.state().busy && t.state().state === "running", 3000, "the analysis did not start");
  release();
  await old;
  await settleDom();
  eq(t.state().state, "running", "the late answer of the older question did not undo it");
  eq(t.timers.pending().length, 1, "and the tab keeps asking for the progress");
});

// ================================================================= THE TAB: what it never does

add("tab: hostile words from the server are text, never markup: no element is made, nothing runs, nothing is wider than the box, and the text is cut", async () => {
  delete window.__pwned;
  const evil = "<img src=x onerror=window.__pwned=1><script>window.__pwned=2</script><b>bold</b>";
  const world = makeWorld(await api(), { text: `${evil} ${"long ".repeat(2000)}` });
  world.override = (d) => ({ ...d, text: evil, file: { ...d.file, notes: [evil, "ok"] }, engine: { ...d.engine, label: evil }, alignment: { ...d.alignment, hint: evil },
    tracks: d.tracks.map((x) => ({ ...x, description: evil })) });
  world.given = true;
  world.outcome = { state: "done" };
  world.result = { ...clone(SUMMARY), series: SUMMARY.series.map((s) => ({ ...s, label: evil, unit: evil })) };
  const t = await mountTab(world, { noCollect: true });
  await t.show();
  eq(t.qa("img, script, b, iframe, svg, style").length, 0, "no element was made from the words");
  await settleDom();
  eq(window.__pwned, undefined, "nothing ran");
  check(t.host.textContent.includes("<img src=x onerror=window.__pwned=1>"), "the words are on the screen as words");
  check(t.text(".vc-quote").length <= 4000, `the confirmation text is cut at 4,000 characters: ${t.text(".vc-quote").length}`);
  check(t.q(".vc-root").scrollWidth <= t.q(".vc-root").clientWidth + 1, `nothing is wider than the box (${t.q(".vc-root").scrollWidth} in ${t.q(".vc-root").clientWidth})`);
  // lone surrogates, control characters and enormous numbers
  world.override = (d) => ({ ...d, text: "𐀀 \ud800 x\u0000y ‮", result: d.result && { ...d.result, rows: 1e400, series: d.result.series.map((s) => ({ ...s, min: 1e308 * 10, mean: NaN })) } });
  await t.handle.internals.loadStatus();
  eq(t.state().state, "done", "still a tab");
  check(t.state().problem === "", "no problem");
  t.shown();
});

add("tab: nothing is stored in the browser, no request leaves the page but through its api, and no sound is asked for, over a whole walk through the tab", async () => {
  const writes = [];
  const set = Storage.prototype.setItem, remove = Storage.prototype.removeItem, clear = Storage.prototype.clear;
  Storage.prototype.setItem = function (...args) { writes.push(["set", args[0]]); return set.apply(this, args); };
  Storage.prototype.removeItem = function (...args) { writes.push(["remove", args[0]]); return remove.apply(this, args); };
  Storage.prototype.clear = function () { writes.push(["clear"]); return clear.call(this); };
  live.push(() => { Storage.prototype.setItem = set; Storage.prototype.removeItem = remove; Storage.prototype.clear = clear; });
  const resources = () => performance.getEntriesByType("resource").filter((e) => ["fetch", "xmlhttprequest", "beacon", "audio", "video", "media", "img", "image"].includes(e.initiatorType)).length;
  const before = resources();
  const got = catchDownloads();
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  await confirmFlow(t);
  await t.press(t.btn("Analyse"));
  world.advance(0.5, 30);
  await t.round();
  world.finish();
  await t.round();
  await t.settle();
  await typeInto(t, OFFSET, "3");
  await t.press(t.btn("Download the numbers (CSV)"));
  await t.press(t.btn("Forget the results"));
  await t.press(t.btn("Withdraw the confirmation"));
  await settleDom();
  eq(writes, [], "nothing written to the browser's storage");
  eq(resources(), before, "no request of its own (the fake api is the only way out)");
  eq(world.violations, [], "no request that the server does not have");
  eq([...new Set(world.calls.map((c) => c.path.replace(/\?.*$/, "").replace(`api/rec/${RID}/voice`, "R")))].sort(), ["R", "R/analyse", "R/confirm", "R/forget", "R/progress", "R/revoke", "R/sound_estimates.csv"], "the routes the tab used");
  eq(t.qa("audio, video, canvas, img, source").length, 0, "no sound, no picture, no canvas");
  eq(got.blobs.length, 1, "one file, the numbers");
});

// ================================================================= THE TAB: focus, keys, names

add("tab: what the person typed and where the focus is survive a status that arrives (a poll, a look, a re-render): the offset text, the caret, the focus", async () => {
  const world = makeWorld(await api(), { given: true });
  world.outcome = { state: "done" };
  world.result = clone(SUMMARY);
  const t = await mountTab(world);
  await t.show();
  await typeInto(t, OFFSET, "12.5");
  t.q(OFFSET).focus();
  t.q(OFFSET).setSelectionRange(1, 3);
  for (let i = 0; i < 3; i++) await t.handle.internals.loadStatus();
  eq([t.q(OFFSET).value, document.activeElement === t.q(OFFSET), t.q(OFFSET).selectionStart, t.q(OFFSET).selectionEnd], ["12.5", true, 1, 3], "the field kept its text, its focus and its selection");
  // the tree is the same nodes: nothing was rebuilt
  const nodes = t.qa("button, input");
  await t.handle.internals.loadStatus();
  check(t.qa("button, input").every((n, i) => n === nodes[i]) && t.qa("button, input").length === nodes.length, "the controls are the same nodes after a status");
  // the confirmation form
  const w2 = makeWorld(await api());
  const t2 = await mountTab(w2);
  await t2.show();
  await confirmFlowStart(t2);
  t2.q(REFERENCE).focus();
  await t2.handle.internals.loadStatus();
  eq([document.activeElement === t2.q(REFERENCE), t2.q(REFERENCE).value, t2.q(TICK).checked], [true, "F-1", true], "the reference and the tick survive a look");
});

add("tab: every control has a name, a place in the reading order and no tab index above 0; every id is one; every description and label points at something; the live regions exist", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world);
  for (const c of t.qa("button, input")) {
    const label = c.getAttribute("aria-label") || (c.labels && c.labels.length ? c.labels[0].textContent : "") || c.textContent;
    check(label.trim().length > 2, `a control without a name: ${c.outerHTML.slice(0, 80)}`);
    check(c.tabIndex <= 0, `a tab index above 0: ${c.outerHTML.slice(0, 80)}`);
  }
  check(t.qa("input").every((i) => i.labels && i.labels.length === 1), "every field has exactly one label");
  const ids = t.qa("[id]").map((e) => e.id);
  eq(ids.length, new Set(ids).size, "ids are unique");
  for (const e of t.qa("[aria-describedby], [aria-labelledby]")) for (const id of (e.getAttribute("aria-describedby") || e.getAttribute("aria-labelledby")).split(" ")) check(document.getElementById(id), `a pointer to nothing: ${id}`);
  check(t.qa("[role=status][aria-live=polite]").length >= 6, `the live regions: ${t.qa("[role=status][aria-live=polite]").length}`);
  check(t.q("progress") === null || t.q("progress").getAttribute("aria-label"), "the bar has a name");
  check(t.qa("h3").length >= 5 && t.qa("h3").every((h) => h.tabIndex === -1), "the headings are places for the focus to go, not stops");
  check(t.qa("section[aria-labelledby]").length >= 5, "the parts are named regions");
  eq(t.q(".vc-root").getAttribute("aria-label"), "Voice add-on, experimental", "the tab is named");
});

add("tab: a key typed in a field does not reach the player or the drawer, Space and Enter and Escape do", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  const heard = [];
  const spy = (ev) => heard.push(ev.key);
  document.addEventListener("keydown", spy);
  live.push(() => document.removeEventListener("keydown", spy));
  const press = (el, key) => el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  for (const key of ["m", "a", "g", "s", "5", "ArrowLeft"]) press(t.q(REFERENCE), key);
  eq(heard, [], "typed in the reference: nothing reaches the page");
  for (const key of [" ", "Enter", "Escape", "Tab"]) press(t.q(REFERENCE), key);
  eq(heard, [" ", "Enter", "Escape", "Tab"], "Space, Enter, Escape and Tab do");
  heard.length = 0;
  press(t.q(TICK), " ");
  press(t.btn("Look at the folder again") || t.q(TICK), "m");
  eq(heard, [" ", "m"], "a tick box and a button leave their keys to the page (M opens the drawer, Space ticks)");
});

// ================================================================= THE TAB: layout

add("tab: layout: in a drawer of a small laptop window (393 px) nothing is wider than its box, in every state, the banner and the state line stay at the top; and eleven tabs in the real drawer fit on at most three lines", async () => {
  const a = await api();
  const states = [
    ["no file", (w) => { w.fileState = "no_file"; }],
    ["needs confirmation", () => {}],
    ["running", (w) => { w.given = true; w.job = { fraction: 0.42, eta: 4000, stopping: false }; }],
    ["done", (w) => { w.given = true; w.outcome = { state: "done" }; w.result = clone(SUMMARY); }],
  ];
  for (const [name, setup] of states) {
    const world = makeWorld(a);
    setup(world);
    const t = await mountTab(world, { width: 393 });
    await t.show();
    if (name === "done") await typeInto(t, OFFSET, "-86400");
    const root = t.q(".vc-root");
    check(root.scrollWidth <= root.clientWidth + 1, `${name}: the tab is ${root.scrollWidth} px wide in a box of ${root.clientWidth}`);
    const wide = t.qa("*").filter((e) => e.getBoundingClientRect().right > t.host.getBoundingClientRect().right + 1 && getComputedStyle(e).position !== "absolute");
    eq(wide.map((e) => `${e.tagName}.${e.className}`).slice(0, 3), [], `${name}: nothing reaches out of the box`);
    eq(getComputedStyle(t.q(".vc-statusbox")).position, "sticky", `${name}: the state line and the banner are sticky`);
    const small = t.qa("button, input").filter((e) => t.visible(e)).map((e) => (e.type === "checkbox" ? e.labels[0] : e).getBoundingClientRect()).filter((r) => r.height < 24 - 1);          // (the target of a tick box is its label)
    eq(small.length, 0, `${name}: every control is at least 24 px high`);
    cleanup();
  }
  const world = makeWorld(a);
  const t = await mountTab(world, { width: 393 });
  await t.show();
  const app = document.createElement("div");
  app.id = "app";
  app.className = "app";
  const aside = document.createElement("aside");
  aside.id = "analysis";
  aside.className = "analysis";
  aside.style.width = "393px";
  app.append(aside);
  document.body.append(app);
  live.push(() => app.remove());
  const { mount: mountAnalysis } = await import("../js/analysis.js");
  const probe = "../selftest/drawer_probe.js";
  const labels = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey", "Stimulus", "Live", "Voice", "Face"];
  const ctx = { ...t.ctx, session: { ...t.ctx.session, features: undefined } };
  const drawer = mountAnalysis(aside, ctx, { tabs: labels.map((label) => ({ id: label.toLowerCase(), label, module: probe })) });
  live.push(() => drawer.destroy());
  ctx.analysis.open("metrics");
  await until(() => !aside.hidden && aside.querySelectorAll(".an-tab").length === 11, 2000, "the drawer did not open with eleven tabs");
  const tabs = [...aside.querySelectorAll(".an-tab")];
  eq(tabs.length, 11, "eleven tabs");
  const lines = new Set(tabs.map((x) => Math.round(x.getBoundingClientRect().top))).size;
  check(lines <= 3, `${lines} lines of tabs`);
  const barBox = aside.querySelector(".an-tabs").getBoundingClientRect();
  check(tabs.every((x) => { const r = x.getBoundingClientRect(); return r.left >= barBox.left - 1 && r.right <= barBox.right + 1 && x.scrollWidth <= x.clientWidth + 1; }), "every tab is inside the bar and whole");
});

// ================================================================= WORDING

add("wording: every sentence of the page is the one that was looked at (they are written out in this file, word for word), and the page has no other", () => {
  const own = Object.entries(V.TEXT).filter(([, v]) => typeof v === "string");
  const diff = (got, want) => [...new Set([...Object.keys(got), ...Object.keys(want)])].filter((k) => got[k] !== want[k]).map((k) => `${k}: "${String(got[k]).slice(0, 70)}" instead of "${String(want[k]).slice(0, 70)}"`);
  eq(diff(Object.fromEntries(own), PINNED), [], "sentences of the page that are not the ones that were looked at");
  const withNumbers = Object.fromEntries(Object.entries(V.TEXT).filter(([, v]) => typeof v === "function").map(([k, f]) => [k, f(...PINNED_CALLS[k])]));
  eq(diff(withNumbers, PINNED_OUT), [], "sentences with numbers that are not the ones that were looked at");
  eq(diff(V.STATE_FALLBACK, SERVER_STATE_TEXT), [], "the page's words for the states are the server's (gazewake/voice.py STATE_TEXT)");
  eq(Object.keys(V.TEXT).length, Object.keys(PINNED).length + Object.keys(PINNED_OUT).length, "the page has no sentence that is not pinned");
});

add("tab: a state that the server sends no sentence for is told in the words of gazewake/voice.py STATE_TEXT, in every one of the ten states", async () => {
  const a = await api();
  const setups = {
    no_file: (w) => { w.fileState = "no_file"; }, several_files: (w) => { w.fileState = "several_files"; }, several_recordings: (w) => { w.fileState = "several_recordings"; },
    unreadable: (w) => { w.fileState = "unreadable"; }, needs_confirmation: () => {}, ready: (w) => { w.given = true; },
    running: (w) => { w.given = true; w.job = { fraction: 0.5, eta: 5, stopping: false }; }, done: (w) => { w.given = true; w.finish(); },
    failed: (w) => { w.given = true; w.failJob(); }, cancelled: (w) => { w.given = true; w.endCancelled(); },
  };
  eq(Object.keys(setups), [...V.STATES], "a setup for every state");
  for (const [st, setup] of Object.entries(setups)) {
    const world = makeWorld(a);
    setup(world);
    world.override = (d) => ({ ...d, text: "" });
    const t = await mountTab(world);
    await t.show();
    eq([t.state().state, t.text(".vc-state")], [st, SERVER_STATE_TEXT[st]], `the words for ${st}`);
    cleanup();
  }
});

add("wording: the lint of this page finds what it must (words of speech, identity, language, feeling, mood, calm and claims) and passes what it must (client, loudspeaker, families ...), both ways", () => {
  const bad = ["transcript", "Transcript of the walk", "it was transcribed", "speech to text", "the speaker", "Speakers 1 and 2", "who is speaking", "voiceprint", "diarisation", "identify the person", "an identity",
    "the language of the voice", "a male voice", "female", "personality of the person", "an introvert", "a confident voice", "friendly tone", "sentiment score", "a calm voice", "tension in the sound", "relaxed",
    "emotion", "Emotional state", "feelings", "how the person felt", "feel", "mood", "MoodScore", "stressed out", "stress_level", "HRVStress", "nervous", "anxious", "arousal", "lying", "truthful",
    "exactly right", "an accurate pitch", "perfectly clear", "guaranteed", "verified", "certified"];
  const good = ["client", "loudspeaker", "loudspeakers", "confidential", "families", "applies", "believe", "relies on it", "reliable", "lies outside the recording", "seamstress", "Sound level (estimate)",
    "It does not write down what is said and it does not tell people apart.", "The file is not the one that was confirmed.", "sound_above_background_est [0-1]", "timestamp_ns", "pitch_est [Hz]", "The recording may also contain other people's voices.",
    "Not validated on real recordings.", "estimates"];
  for (const s of bad) check(wordsIn([s]).length > 0, `the lint missed: ${s}`);
  for (const s of good) eq(wordsIn([s]), [], `the lint refused: ${s}`);
  eq(wordsIn(["The results are estimates, not feelings."]), [], "the one caveat of the server's text is cut out");
  check(wordsIn(["The results are estimates, not feelings, and the speaker was calm."]).length >= 2, "a caveat does not excuse the words around it");
  check(THAT_WORD.test(["con", "sent given"].join("")) && THAT_WORD.test(["Con", "sent"].join("")) && !THAT_WORD.test("a consensus about it"), "the test of the one word finds it, in any case, and leaves other words alone");
});

add("wording: every sentence of the page's own (TEXT with sample numbers, the states, the fallbacks) passes the lint, names no path, and has the hedge that its claims need", () => {
  const strings = [];
  for (const [k, v] of Object.entries(V.TEXT)) {
    if (typeof v === "string") strings.push(v);
    else if (typeof v === "function") strings.push(v(...(k === "offsetOk" ? [-2.5] : k === "offsetBad" ? [86400] : k === "limitHint" ? ["5.5"] : k === "secondsLine" ? [0.2] : Array.from({ length: v.length }, () => 3))));
  }
  strings.push(...Object.values(V.STATE_FALLBACK));
  check(strings.length >= 70 && strings.every((s) => typeof s === "string" && s.length >= 1), `${strings.length} sentences, every one a text`);
  eq(wordsIn(strings), [], "words that must not appear in a sentence of the page");
  eq(strings.filter((s) => LEAK.test(s)), [], "a path or an identifier in a sentence of the page");
  check(V.TEXT.banner.includes("not validated on real recordings") && V.TEXT.banner.includes("estimate"), "the banner says it is experimental and the numbers are estimates");
  check(V.TEXT.confirmedText.includes("until GazeWake is closed") && V.TEXT.confirmLead.includes("cannot check what you confirm"), "the page says what the confirmation is not");
  check(!strings.some((s) => THAT_WORD.test(s)), "the word for what GazeWake cannot check is nowhere");
  const box = document.createElement("div");
  document.body.append(box);
  live.push(() => box.remove());
  for (const s of strings) { const p = document.createElement("p"); p.textContent = s; box.append(p); }
  const list = collect(box);
  check(list.length >= 60, "the sentences that no case shows were in the sweep too");
});

add("scene helpers: the tab can be opened in the states that the drivers look at", async () => {
  for (const name of Object.keys(scenes)) check(typeof scenes[name] === "function", `the scene ${name}`);
  eq(Object.keys(scenes).sort(), ["done", "empty", "needs", "ready", "running"], "the scenes");
});

add("wording: no word of speech, identity, language or feeling, no claim about the numbers, no path and not the word for what GazeWake cannot check in anything the tab showed in all the cases before this one", async () => {
  const list = collectedTexts().map((x) => x.text);
  check(list.length > 60, `only ${list.length} different texts were collected - the cases before this one did not show enough`);
  eq(wordsIn(list), [], "words that must not appear");
  const leaks = list.filter((x) => LEAK.test(x));
  eq(leaks.slice(0, 3), [], "texts that look like a path or an identifier");
  eq(list.filter((x) => THAT_WORD.test(x)), [], "the word for what GazeWake cannot check");
  const all = list.join(" ");
  for (const needle of ["Experimental, not validated on real recordings.", "Where the agreement is written down (a form number or a file number, never a name)", "GazeWake does not send or keep this.",
    "GazeWake cannot check what you confirm", "never reads the sound track of the scene video", "Confirm first. Until then GazeWake analyses none of the sound.", "Withdraw the confirmation", "Stop the analysis", "Stopping ...",
    "Numbers only, worked out from the whole file.", "Enter the offset first. The download stays off until you do.", "Download the numbers (CSV)", "Forget the results", "Steps without a number",
    "Look at the folder again", "Put the file into the signals folder", "GazeWake sent something this page cannot read", "Working out how long this takes ...",
    "GazeWake reads an audio file only from a folder called voice next to the recording's zip file, and only after you have confirmed it. It never reads the sound of the video.",
    "Nothing is uploaded. The numbers stay on this PC until you download them.", "It writes down no words, tells nobody apart", "Forgetting them does not touch the audio file.",
    "The numbers are held in memory only.", "GazeWake does not send or keep this. It is here so that you check that the agreement is written down.",
    "The browser saves the file in its download folder. It holds numbers about a person's recording: move it to your protected project folder and delete the download."]) {
    check(all.includes(needle), `the tab never showed: ${needle}`);
  }
  return `${list.length} texts scanned`;
});

/** The fake world, for a driver that wants the documents of the fake (a Python test can hold them against the server's contract: tests/contract_voice.py). */
export const fake = { makeWorld, SUMMARY, CONFIRMATION, RID, TRACKS };

// ================================================================= the runner

export async function runCases(only = "", onResult = () => {}, env = {}) {
  const results = [];
  for (const c of cases) {
    if (only && !c.name.toLowerCase().includes(only.toLowerCase())) continue;
    const t0 = performance.now();
    let ok = true, detail = "";
    currentCase = c.name;
    try {
      detail = String((await c.run(env)) || "");
    } catch (e) {
      ok = false;
      detail = String((e && e.message) || e).slice(0, 500);
    }
    cleanup();
    const r = { name: c.name, ok, detail, ms: Math.round(performance.now() - t0) };
    if (ok && /^SKIPPED/.test(detail)) r.skipped = true;               // a case that did not run: it passed nothing and must not be counted as proof
    results.push(r);
    onResult(r);
  }
  return results;
}

// ================================================================= scenes (for a driver that looks at the tab or presses real keys in it)

export const scenes = {
  /** The file waits for a confirmation: window.__voice = {t, world}. */
  async needs() {
    const world = makeWorld(await api());
    const t = await mountTab(world);
    await t.show();
    window.__voice = { t, world };
  },
  /** Confirmed, nothing analysed yet. */
  async ready() {
    const world = makeWorld(await api(), { given: true });
    const t = await mountTab(world);
    await t.show();
    window.__voice = { t, world };
  },
  /** An analysis that runs, at 42 %. */
  async running() {
    const world = makeWorld(await api());
    const t = await runningTab(world, 0.42, 300);
    window.__voice = { t, world };
  },
  /** A finished analysis with its numbers. */
  async done() {
    const world = makeWorld(await api());
    const t = await doneTab(world);
    window.__voice = { t, world };
  },
  /** Switched on, no audio file in the folder. */
  async empty() {
    const world = makeWorld(await api(), { fileState: "no_file" });
    const t = await mountTab(world);
    await t.show();
    window.__voice = { t, world };
  },
};
