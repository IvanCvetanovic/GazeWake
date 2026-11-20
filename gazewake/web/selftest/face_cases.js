// Cases for the "Face" tab (gazewake/web/js/face.js, docs/FEATURES_SPEC.md, Face plug-in socket). They run in the browser, driven by the page of the harness (selftest/face.js and face.html; the cases
// build their own hosts, so the page needs no skeleton of the viewer, only the style sheets of app.css, tracks.css, map.css and analysis.css), and use a FAKE server (makeWorld below) that answers
// the routes that the head of js/face.js lists, in the shapes that it describes, so that every answer, delay and failure is under the case's control. The fake refuses what the real server refuses
// (a body with a field it does not know, a confirmation for another version, another file or another program, a start without a confirmation, a reference that is no form number), and a request
// that the real server does not have is a VIOLATION that fails the case. Time is MANUAL: the tab's timers are a list that a case fires (manualTimers): no case waits for a timer to run out and no
// case measures a duration. Every expected number is worked out by hand in the comment beside it.
//
//   import { cases, runCases, collectedTexts, scenes, fake } from "./face_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("delete") runs the cases whose name contains the text)
//
// The cases start with the pure functions (no page needed), then the tab against the fake server, and, as the last case, the wording of everything the tab showed in all the cases before it.
import * as F from "../js/face.js";
import { visibleTabs } from "../js/analysis.js";
import { TABS } from "../js/features.js";
import { defaultVisible } from "../js/sidebar.js";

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

// ---------------------------------------------------------------- the words that are collected for the wording lint of the driver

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

// The words that no sentence of the tab may contain, as WHOLE words in any case: the rules of tests/contract.py (BANNED_WORDS) and tests/face_oracle.py (FACE_RULES), written again here so that the
// page can judge itself. The Python driver lints the same texts again with the real rules. ONE sentence of the server is allowed to hold "feelings": it says that the results are estimates of facial
// movement, not feelings (STATIC_CAVEATS), and it is cut out before the words are looked for. The word for what GazeWake cannot check is written in two pieces, so that no file holds it.
const THAT_WORD = new RegExp(["\\bcon", "sent\\w*"].join(""), "i");
const NOT_SPATIAL = "(?![A-Za-z])(?!\\s+(?:wholly|completely|entirely|partly|partially|mostly|far|well|just|right|only|outside|inside|within|between|before|after|beyond|near|close|in|on|at|below|above|under|over|along|across|behind|ahead)(?![A-Za-z]))";
const word = (body) => new RegExp(`(?<![A-Za-z])(?:${body})(?![A-Za-z])`, "gi");
const RULES = [
  ["emotion", word("emotions?|emotional(?:ly)?")],
  ["feeling", word("feel|feels|feeling|feelings|felt")],
  ["mood", word("moods?|moody")],
  ["stress", word("(?:di)?stress(?:es|ed|ful|ors?)?")],
  ["anxiety", word("anxiety|anxious(?:ly)?|nervous(?:ly|ness)?|worr(?:y|ies|ied|ying)|panic(?:s|ked|king)?")],
  ["affect", word("happy|happiness|sad|sadness|angry|anger|fear|fears|fearful|afraid|scared|joy|joyful|excited|excitement|bored|boredom|upset|frustrated|frustration")],
  ["arousal", word("arousal|aroused")],
  ["deception", word(`(?:lie|lies|lying)${NOT_SPATIAL}|lied|liars?|deceiv(?:e|es|ed|ing)|deception|deceptive|dishonest(?:y)?|truthful(?:ness)?`)],
  ["clinical", word("diagnos(?:e|es|ed|is|tic|tics)|disorders?|depress(?:ed|ion|ive)|syndrome")],
  ["identity", word("identity|identities|identif(?:y|ies|ied|ying|ication)|recogni[sz]\\w+|recognition\\w*|biometric\\w*|look-?alikes?")],
  ["personality", word("personality|personalities|introver\\w+|extrover\\w+|extravert\\w*|neurotic\\w*|charism\\w+|trustworth\\w+|honest\\w*|sincer\\w+|shy|dominan\\w+|aggressi\\w+|hostile|friendly|polite\\w*|sarcas\\w+|sentiment|valence|empath\\w+|enthusias\\w+")],
  ["appearance", word("attractive\\w*|beaut\\w+|handsome|ugly|good-looking")],
  ["truth", word("truths?|untrue|untruth\\w*|veracity")],
  ["demographic", word("genders?|males?|females?|ethnic\\w*|racial|races?|nationalit(?:y|ies)|sex(?:es)?")],
  ["state of mind", word("calm(?:ly|ness)?|relaxed|tense|tension|surpris\\w+|confus\\w+|disgust\\w*|contempt|tired|pleasant\\w*|unpleasant\\w*")],
  ["a claim about the numbers", word("exact(?:ly)?|precise(?:ly)?|accurate(?:ly)?|accuracy|precision|perfect(?:ly)?|guarantee\\w*|proves?|proof|verified|validated|certified|calibrated")],
  ["the word for what GazeWake cannot check", THAT_WORD],
];
const CAVEAT_SENTENCE = "The results are estimates of facial movement, not feelings.";      // gazewake/face.py ESTIMATE_SENTENCE: the one sentence the lint lets through
const LABEL = "not validated on real recordings";                                           // the phrase the feature MUST carry: it holds a word of the claim rule
const normal = (text) => text.normalize("NFKC").replace(/[­​-‍⁠﻿]/g, "").replace(/(?<=[a-z0-9])(?=[A-Z])/g, " ").replace(/(?<=[A-Z])(?=[A-Z][a-z])/g, " ").replace(/_/g, " ");
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const cutOut = (s, exempt) => exempt.reduce((acc, c) => acc.replace(new RegExp(escapeRe(c), "gi"), " "), s);
function wordsIn(list, exempt = [CAVEAT_SENTENCE, LABEL]) {
  const out = [];
  for (const t of list) {
    let s = cutOut(t, exempt);
    s = normal(s);
    for (const [name, re] of RULES) { re.lastIndex = 0; if (re.test(s)) out.push(`${name}: ${t.slice(0, 90)}`); }
  }
  return out;
}
// a sentence that INTERPRETS (a cause, a meaning) needs a word that hedges it in the same sentence (tests/contract.py INTERPRETING_CUES and HEDGE_WORDS)
const CUES = /(?<![A-Za-z])(?:because|due\s+to|caused?|causes|causing|reasons?|means|meaning|indicat\w*|reflect\w*|reveal\w*|impl(?:y|ies|ied)|explain\w*|shows?\s+that|evidence|signs?\s+of|therefore|as\s+a\s+result|attention|interest(?:ed|ing)?|engag\w*|react\w*|respon(?:d|ds|ded|se)|notic\w*|aware\w*|distract\w*|tired|fatigue\w*|alert\w*|effort|workload)(?![A-Za-z])/i;
const HEDGE_MAY = /(?<![A-Za-z])may(?![A-Za-z])/;
const HEDGE = /(?<![A-Za-z])(?:might|could|can|about|around|roughly|approximately|approx|nearly|inferred|estimated|estimate|est|likely|unlikely|possibly|possible|perhaps|probably|appears?|seems?|suggests?|not\s+measured|not\s+verified|guess(?:ed)?|assumed)(?![A-Za-z])/i;
function unhedged(list, exempt = [CAVEAT_SENTENCE, LABEL]) {
  const out = [];
  for (const t of list) {
    const s = cutOut(t, exempt);
    for (const sentence of normal(s).split(/(?<=[.!?])\s+/).filter(Boolean)) if (CUES.test(sentence) && !HEDGE_MAY.test(sentence) && !HEDGE.test(sentence)) out.push(sentence.slice(0, 90));
  }
  return out;
}
const LEAK = /(?:[A-Za-z]:[\\/]|\\\\|%[A-Za-z]+%|\/Users\/|(?:\d{1,3}\.){3}\d{1,3}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\.(?:mp4|mov|m4v|avi|mkv|webm|zip)\b)/i;

// ================================================================= the made-up world: the files, the programs, the confirmation, the job, the numbers

const RID = "0123456789abcdef";
const FILE_MARK = "0a1b2c3d4e5f";                                  // the mark of a table (the file alone)
const ENGINE_A = "a1b2c3d4", ENGINE_B = "b2c3d4e5", ENGINE_C = "c3d4e5f6";
const MARK_A = "1a2b3c4d5e6f", MARK_B = "2b3c4d5e6f70";           // the mark of the file together with program A, and with program B
const ALIGN_TEXT = "The face camera has its own clock. GazeWake placed its start at the start of the recording, but the real difference is not known. Shift it in the Alignment tab only if you know a moment that is visible in both.";
const CONFIRMATION = "I confirm that the person in this face recording has agreed that GazeWake may turn it into estimates of facial movement on this PC, and that this agreement is written down in "
  + "the reference I give (a form or file number, never a name). GazeWake cannot check this; it only keeps my confirmation, together with the results, on this PC until I delete them. "
  + "The recording may also contain other people's faces. " + CAVEAT_SENTENCE;
const LICENCE_STATEMENT = "I have checked that the licence of this program, as declared by whoever set it up, allows my use.";
const CAVEATS = [
  { id: "movement_only", text: CAVEAT_SENTENCE + " A person's inner state is often not shown on the face, and the same movement can go with very different ones." },
  { id: "estimates", text: "A computer program estimated these numbers from video. They are guesses about facial movement, not measurements of muscles, and different programs give different numbers for the same video. Values are 200 ms averages, so a very short movement may be lost." },
  { id: "unchecked_here", text: "Nobody has checked this program against people who rate faces by hand, on recordings like yours. Treat the lines as a first look at the data, not as a finding." },
  { id: "conditions", text: "The estimates may be worse when the head turns or moves, when glasses, a hand, hair, a mask or shadows cover the face, in strong sun or low light, with a small or blurry picture, and for some faces more than for others." },
  { id: "scale", text: "Each number has the scale of the program that made it (for example 0 to 5 for a strength, or 0 or 1 for present or not). Do not compare numbers between programs or between people. A face at rest may already score above zero." },
  { id: "gaps", text: "A gap in a line is a moment when no usable face was found. A still face is not the same as a gap, and gaps are not filled in." },
  { id: "clock", text: ALIGN_TEXT },
  { id: "privacy", text: "A face recording and the numbers made from it are personal data. The recording may also contain other people's faces. Keep both with the study's data and share them only as far as the person agreed." },
];
const NOTES = {
  cannot_check: "GazeWake cannot check that anybody agreed to anything. It only keeps the confirmation of the person who operates it.",
  fingerprint: "GazeWake notes the size of the face file, the time it was last changed and ten small pieces of its bytes, taken from its start, its middle and its end. A change elsewhere in the file that keeps the size and the time is not detected.",
  scene_limit: "GazeWake refuses a file that is a copy of the scene video of a recording, also under another name. A copy that was converted again to another size or format is not detected.",
  engine_limit: "GazeWake never gives the scene video to a program. It starts a program as a separate program and cannot stop it from reading other files or from using the network.",
  no_engine: "GazeWake includes no program that makes estimates of facial movement. A table of numbers that another program wrote can be put in a folder called face_camera, next to the recording's zip file.",
  facs_review: "The names of the action units were entered from memory of the Facial Action Coding System. A person who knows that system has to check them against the manual before anyone relies on them.",
};
const REFERENCE_HINT = "Type a form or file number, never a name or an email address. This is only a rough check: GazeWake cannot tell a number from a name.";
const SERVER_STATE_TEXT = {                                         // gazewake/face.py STATE_TEXT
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
const RELOAD_NOTE = "The lines of the face camera appear in the list of signals, under Face camera (estimated), after the page is reloaded. They are not ticked at first.";
const EXPERIMENTAL = "Experimental: not validated on real recordings.";
const SENTENCE = {                                                  // the refusals of gazewake/face.py SENTENCES that the fake raises (and two of its own)
  engine_error: "The program reported an error. Nothing was kept.",
  confirmation_voided: "The earlier confirmation was voided: the file or the program changed. Please confirm again.",
  file_changed: "The face file is not the one that was confirmed (it was replaced or changed), so the confirmation no longer applies. Please look at the file again and confirm again.",
  engine_changed: "The program is not the one that was confirmed (its description or its file changed), so the confirmation no longer applies. Please confirm again.",
  not_confirmed: "Please confirm first that the person in the recording has agreed. Until you do, GazeWake does not analyse the face file (it only looks at its size, date and a few small pieces of it, to tell it from other files).",
  confirmation_version: "The confirmation text has changed since this page was loaded. Please reload the page, read it again and confirm again.",
  reference_invalid: "Please type a form or file number of 3 to 80 characters (letters, digits, spaces and - _ . / # :) with at least one digit. Never a name or an email address. This is only a rough check: GazeWake cannot tell a number from a name.",
  licence_unchecked: "Please also confirm that the licence of this program, as declared by whoever set it up, allows your use.",
  confirmation_withdrawn: "The confirmation was withdrawn before the analysis was finished. Nothing was kept. Please confirm again.",
  request_invalid: "That request is not valid.",
  busy: "Something is being read. Please wait until it is finished.",
  no_result: "There are no numbers to give out. Read the face file first; if it was replaced, confirm again.",
};
const ENGINES = {
  A: { id: ENGINE_A, name: "Test program", version: "1.2", licence: "MIT", licence_class: "permissive", usable: true, why_not: null, mark: MARK_A },
  B: { id: ENGINE_B, name: "Second program", version: "0.9", licence: "Research use only", licence_class: "research-only", usable: true, why_not: null, mark: MARK_B },
  C: { id: ENGINE_C, name: "Broken program", version: "3", licence: "", licence_class: "unknown", usable: false, why_not: "The description of the program does not say what its licence is (1 to 200 characters). A program without a licence is not used.", mark: null },
};
const SERIES = [
  { id: "face_au12_r_est", label: "AU12 lip corner puller (estimated strength)", unit: "estimated strength (scale 0 to 5)",
    description: "An estimate, made by a program from video, of how strongly AU12 lip corner puller may be showing, on the scale of that program (0 to 5). It is a guess about facial movement, not a measurement of a muscle.",
    lo: 0, hi: 5, n: 450, n_numbers: 420, min: 0, max: 4.5, mean: 1.234 },
  { id: "face_au12_c_est", label: "AU12 lip corner puller (estimated presence)", unit: "estimated presence (share of frames from 0 to 1)",
    description: "An estimate, made by a program from video, of whether AU12 lip corner puller may be present. The value of a 200 ms step is the share of its usable frames in which the program found it, from 0 to 1.",
    lo: 0, hi: 1, n: 450, n_numbers: 420, min: 0, max: 1, mean: 0.25 },
  { id: "face_usable_est", label: "Frames with a usable face (share, estimated)", unit: "share of frames (0 to 1)",
    description: "The share of the frames of each 200 ms step in which the program found a face it could use, from 0 to 1. A step without any frame is a gap.",
    lo: 0, hi: 1, n: 450, n_numbers: 450, min: 0.2, max: 1, mean: 0.93 },
];
// 90 s of recording at 0.2 s a step is 450 steps; the two action-unit lines have a number in 420 of them, so 450 - 420 = 30 have none; the share line has a number in every step
const RESULT_PROGRAM = { source: "program", stamp: "Made by the program Test program 1.2, licence: MIT (permissive, declared by whoever set it up).", analysed_utc: "2026-11-17T10:30:00Z", rows: 2700, rows_usable: 2520,
  bin_ms: 200, duration_s: 90, notes: ["Some times in the file are not evenly spaced; the steps were made from the times that the file gives."], attached: false, series: SERIES };
const RESULT_TABLE = { ...RESULT_PROGRAM, source: "table", stamp: null, rows: 2700, rows_usable: 2520 };
const CSV_TEXT = "﻿time_ms,time_local,face_au12_r_est [estimated strength (scale 0 to 5)],engine,note\r\n0,00:00:00.000,1.25,Test program,\"The results are estimates of facial movement, not feelings.\"\r\n";

/**
 * The fake of api_face.py. `calls` is every request (method, path, the body as sent); `violations` is every request that the real server would refuse for its SHAPE or that nobody expects.
 * opts: fileState ("found" | "no_file" | "several_files" | "refused" | "unreadable"), kind ("table" | "video"), engines (a list of ENGINES), given, givenEngine, attached, text, version.
 * world.advance(fraction, rows) moves the job; world.finish() / failJob(says, text) / endCancelled() end it; world.replaceFile() changes the file under the confirmation (the server then voids the confirmation and says so in `notice`); world.withdrawElsewhere() takes the
 * confirmation away as another window would (no notice); world.foreignRecord() makes the saved confirmation one of another folder (`confirmation.changed`).
 */
function makeWorld(a, opts = {}) {
  const kind = opts.kind || "table";
  const w = {
    calls: [], violations: [], held: new Map(), reached: new Set(), failNext: new Map(), fileState: opts.fileState || "found", kind, engines: clone(opts.engines || (kind === "video" ? [ENGINES.A] : [])),
    fileMark: opts.mark || FILE_MARK, given: !!opts.given, givenEngine: opts.givenEngine ?? (opts.given && kind === "video" ? ENGINE_A : null), changed: false, version: opts.version ?? 1, text: opts.text ?? CONFIRMATION,
    reference: opts.given ? "form 17 A" : null, licenceChecked: false, job: null, outcome: null, result: null, attached: !!opts.attached, bytes: new TextEncoder().encode(CSV_TEXT), override: null,
    caveats: clone(CAVEATS), notes: clone(NOTES), file: { size_bytes: 48213, modified: "2026-11-16T09:30:00Z" }, files: opts.files || null, confirms: [], notice: opts.notice || null, revision: 0,
  };
  const refuse = (status, code) => new a.ApiError(SENTENCE[code], status, { error: SENTENCE[code], code });
  const found = () => w.fileState === "found" || !!w.job;
  const state = () => {
    if (w.job) return "running";
    if (w.fileState !== "found") return w.fileState;
    if (w.given && w.outcome && w.outcome.state !== "done") return w.outcome.state;
    if (w.given && w.outcome && w.result) return "done";
    return w.given ? "ready" : "needs_confirmation";
  };
  w.state = state;
  const expectedMark = (engine) => (w.kind === "table" ? w.fileMark : (w.engines.find((e) => e.id === engine) || {}).mark);
  const filesDoc = () => {
    if (w.files) return clone(w.files);
    if (w.fileState === "no_file") return [];
    const one = { kind: w.kind, size_bytes: w.file.size_bytes, modified: w.file.modified, usable: true, why_not: null };
    if (w.fileState === "several_files") return [one, { ...one, size_bytes: 1000 }];
    if (w.fileState === "refused") return [{ ...one, kind: "video", usable: false, why_not: SERVER_STATE_TEXT.refused }];
    if (w.fileState === "unreadable") return [{ ...one, usable: false, why_not: SERVER_STATE_TEXT.unreadable }];
    return [one];
  };
  const statusDoc = () => {
    const st = state();
    const have = found();
    const hasEngine = w.kind === "table" || w.engines.some((e) => e.usable && e.mark);
    const can = {
      confirm: have && !w.given && !w.job && hasEngine, revoke: w.given, start: have && w.given && !w.job, cancel: !!w.job && !w.job.stopping, attach: w.given && !!w.result && !w.attached && !w.job,
      forget: w.given || !!w.result || !!w.job, download: w.given && !!w.result && !w.job,
    };
    const text = w.outcome && w.given && ["failed", "cancelled"].includes(st) && w.outcome.text ? w.outcome.text : SERVER_STATE_TEXT[st];
    const doc = {
      version: 1, state: st, text, experimental: EXPERIMENTAL, revision: w.revision, problem: null, notice: w.notice ? clone(w.notice) : null, caveats: clone(w.caveats), notes: clone(w.notes),
      files: w.job ? [] : filesDoc(),                                   // (while a job runs the server reads no file and lists none)
      file: have ? { kind: w.kind, size_bytes: w.file.size_bytes, modified: w.file.modified, mark: w.kind === "table" ? w.fileMark : null } : null,
      engines: w.kind === "video" ? clone(w.engines).map((e) => (w.job ? { ...e, mark: null } : e)) : [],       // (no marks while a job runs: the server looks at no file then)
      confirmation: { version: w.version, text: w.text, licence_statement: LICENCE_STATEMENT, reference_hint: REFERENCE_HINT, given: w.given, changed: w.changed && !w.given, given_utc: w.given ? "2026-11-17T10:00:00Z" : null,
        reference: w.given ? w.reference : null, engine: w.given ? w.givenEngine : null },
      job: w.job ? jobDoc() : null, outcome: w.outcome && w.given ? { state: w.outcome.state, code: w.outcome.code || null, text: w.outcome.text || null, says: w.outcome.says || null } : null,
      result: w.given && w.result && !w.job ? { ...clone(w.result), attached: w.attached } : null, can,
      alignment: { source: "face camera", label: "Face camera (estimated)", hint: ALIGN_TEXT }, reload_note: RELOAD_NOTE,
      limits: { bin_ms: 200, min_confidence: 0.5, max_bins: 450000, max_time_s: 90000, max_columns: 40, reference: { min: 3, max: 80 } },
    };
    return w.override ? w.override(doc) : doc;
  };
  const jobDoc = () => ({ version: 1, state: "running", fraction: w.job.fraction, rows: w.job.rows, stopping: w.job.stopping, code: null, text: null, says: w.job.says || null });
  const progressDoc = () => {
    if (w.job) return jobDoc();
    if (w.outcome) return { version: 1, state: w.outcome.state, fraction: w.outcome.state === "done" ? 1 : 0, rows: null, stopping: false, code: w.outcome.code || null, text: w.outcome.text || null, says: w.outcome.says || null };
    return { version: 1, state: "none", fraction: 0, rows: null, stopping: false, code: null, text: null };
  };
  w.statusDoc = statusDoc;
  w.advance = (fraction, rows = null) => { if (w.job) { w.job.fraction = fraction; w.job.rows = rows; } };
  w.finish = (attached = true) => { w.job = null; w.outcome = { state: "done" }; w.result = clone(w.kind === "table" ? RESULT_TABLE : RESULT_PROGRAM); w.attached = attached; };
  w.failJob = (says = null, text = SENTENCE.engine_error) => { w.job = null; w.outcome = { state: "failed", code: "engine_error", text, says }; w.result = null; w.attached = false; };      // text: the server's fixed sentence; says: the program's own words (cut and prefixed by the server)
  w.endCancelled = () => { w.job = null; w.outcome = { state: "cancelled", code: "cancelled", text: SERVER_STATE_TEXT.cancelled }; w.result = null; w.attached = false; };
  w.replaceFile = () => { w.fileMark = `${w.fileMark.slice(0, 11)}${w.fileMark.endsWith("f") ? "0" : "f"}`; for (const e of w.engines) if (e.mark) e.mark = `${e.mark.slice(0, 11)}${e.mark.endsWith("f") ? "0" : "f"}`; if (w.given) w.notice = { code: "file_changed", text: SENTENCE.file_changed }; w.given = false; w.job = null; w.outcome = null; w.result = null; w.attached = false; };
  w.withdrawElsewhere = () => { w.given = false; w.job = null; w.outcome = null; w.result = null; w.attached = false; };
  w.foreignRecord = () => { w.given = false; w.job = null; w.outcome = null; w.result = null; w.attached = false; w.changed = true; };

  const record = (m, path, body) => w.calls.push({ m, path, body: body === undefined ? undefined : clone(body) });
  const gate = async (key) => { const h = w.held.get(key); if (h) { w.reached.add(key); await h; } const f = w.failNext.get(key); if (f && f.n > 0) { f.n--; throw f.err; } };
  const baseOf = `api/rec/${RID}/face`;
  const csvPath = `api/rec/${RID}/export/face.csv`;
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
    if (!ok) { w.violations.push(`${path} was sent with a body that is not {${keys.join(", ")}}: ${JSON.stringify(body)}`); throw refuse(400, "request_invalid"); }
  };
  const postJson = async (path, body) => {
    record("POST", path, body);
    await sleep(0);
    await gate("POST " + path);
    if (path === `${baseOf}/confirm`) {
      needObject(path, body, ["version", "mark", "engine", "reference", "licence_checked"]);
      const typesOk = Number.isInteger(body.version) && typeof body.mark === "string" && (body.engine === null || typeof body.engine === "string") && typeof body.reference === "string" && typeof body.licence_checked === "boolean";
      if (!typesOk) { w.violations.push(`confirm with the wrong types: ${JSON.stringify(body)}`); throw refuse(400, "request_invalid"); }
      if (w.job) throw refuse(409, "busy");
      if (w.fileState !== "found") throw new a.ApiError(SERVER_STATE_TEXT[w.fileState], 409, { error: SERVER_STATE_TEXT[w.fileState], code: w.fileState });
      if (body.version !== w.version) throw refuse(409, "confirmation_version");
      if (w.kind === "table" && body.engine !== null) { w.violations.push("a table was confirmed with a program"); throw refuse(400, "request_invalid"); }
      const engine = w.engines.find((e) => e.id === body.engine);
      if (w.kind === "video" && (!engine || !engine.usable)) { w.violations.push("a recording was confirmed without a usable program"); throw refuse(409, "engine_changed"); }
      if (body.mark !== expectedMark(body.engine)) throw refuse(409, w.kind === "video" && engine.mark !== body.mark && w.engineSwapped ? "engine_changed" : "file_changed");
      const ref = body.reference.trim();
      if (Array.from(ref).length < 3 || Array.from(ref).length > 80 || !/\d/.test(ref)) throw refuse(400, "reference_invalid");
      if (engine && engine.licence_class !== "permissive" && body.licence_checked !== true) throw refuse(412, "licence_unchecked");
      w.confirms.push({ ...clone(body) });
      w.given = true;
      w.changed = false;
      w.notice = null;
      w.givenEngine = body.engine;
      w.reference = ref;
      w.licenceChecked = body.licence_checked;
      return clone(statusDoc());
    }
    if (path === `${baseOf}/revoke`) { needObject(path, body, []); w.withdrawElsewhere(); w.changed = false; w.notice = null; return clone(statusDoc()); }
    if (path === `${baseOf}/start`) {
      needObject(path, body, []);
      if (!w.given) throw refuse(412, "not_confirmed");
      if (w.job) throw refuse(409, "busy");
      w.outcome = null;
      w.result = null;
      w.attached = false;
      w.notice = null;
      w.job = { fraction: 0, rows: 0, stopping: false };
      return clone(statusDoc());
    }
    if (path === `${baseOf}/cancel`) { needObject(path, body, []); if (w.job) w.job.stopping = true; return clone(statusDoc()); }
    if (path === `${baseOf}/attach`) {
      needObject(path, body, []);
      if (!w.given) throw refuse(412, "not_confirmed");
      if (!w.result) throw refuse(409, "no_result");
      w.attached = true;
      return clone(statusDoc());
    }
    if (path === `${baseOf}/forget`) {
      needObject(path, body, ["confirm"]);
      if (body.confirm !== true) { w.violations.push("forget without confirm: true"); throw refuse(400, "request_invalid"); }
      w.job = null; w.outcome = null; w.result = null; w.attached = false; w.given = false; w.changed = false; w.notice = null; w.reference = null;
      return clone(statusDoc());
    }
    w.violations.push(`unexpected POST ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const getBin = async (path) => {
    record("BIN", path);
    await sleep(0);
    await gate("BIN " + path);
    if (path !== csvPath) { w.violations.push(`unexpected download ${path}`); throw new a.ApiError("unexpected", 404); }
    if (!w.given) throw refuse(412, "not_confirmed");
    if (w.job) throw refuse(409, "busy");
    if (!w.result) throw refuse(409, "no_result");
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

/** What the browser is asked to download: every click on an anchor with a `download` attribute is caught (nothing is saved), and every blob that was made is kept (its bytes can be read). */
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

function makeCtx(world, { features = ["face", "metrics"], rid = RID, tracks = [], analysis = true } = {}) {
  const bus = new Bus();
  const events = [];
  bus.addEventListener("status", (e) => events.push({ name: "status", detail: e.detail }));
  const opened = [];
  const ctx = { session: { rid, duration_ms: 120000, features, label: "P01 - made up", tracks }, bus, api: world.api, events, opened };
  if (analysis) ctx.analysis = { open: (id) => opened.push(id), close() {}, toggle() {}, isOpen: true, tab: "face" };
  return ctx;
}

/** The tab, mounted in a box as wide as the drawer of a small laptop window (393 px), with manual timers and a reload that only counts. */
async function mountTab(world, opts = {}) {
  const ctx = makeCtx(world, opts);
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = `${opts.width ?? 393}px`;
  host.style.background = "var(--bg, #fff)";
  document.body.append(host);
  const timers = manualTimers();
  const reloads = [];
  const handle = F.mount(host, ctx, { timers, pollMs: 1000, reload: () => reloads.push(1), ...(opts.options || {}) });
  live.push(() => { if (!opts.noCollect) collect(host); handle.destroy(); host.remove(); });          // (what was on the screen at the end of a case is collected for the wording lint)
  const q = (sel) => host.querySelector(sel);
  const qa = (sel) => [...host.querySelectorAll(sel)];
  const t = {
    host, ctx, handle, world, timers, reloads, bus: ctx.bus, q, qa, events: ctx.events,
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
    async press(x) { t.click(x); await t.settle(); },
  };
  return t;
}

const TICK = ".fc-tick-text", TICK_LICENCE = ".fc-tick-licence", REFERENCE = ".fc-reference";
async function typeInto(t, sel, value) {
  const input = t.q(sel);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await sleep(0);
}
function tick(t, sel, on = true) {
  const box = t.q(sel);
  box.checked = on;
  box.dispatchEvent(new Event("change", { bubbles: true }));
}
/** A heading of the tab by its text (the places the focus goes to: a heading is not a stop and does nothing when it is pressed). */
const headingOf = (t, name) => t.qa("h3, h4").find((h) => h.textContent === name);
/** What a second press of Enter or Space (or a second click that lands on the same place) does to what has the focus now: the number of writes it sends, which must be none. */
async function writesByAnotherPress(t, world) {
  const before = world.posts().length;
  const target = document.activeElement;
  if (target && target !== document.body) target.click();
  await t.settle();
  return world.posts().length - before;
}

/** The person opens the form (when the intro is there), ticks, types the reference and presses Confirm. */
async function confirmFlow(t, reference = "form 17 A", { licence = false } = {}) {
  if (t.visible(t.q(".fc-introbox .fc-primary"))) t.click(".fc-introbox .fc-primary");
  await sleep(0);
  tick(t, TICK);
  if (licence) tick(t, TICK_LICENCE);
  await typeInto(t, REFERENCE, reference);
  await t.press(t.btn("Confirm"));
}

/** A confirmed table whose reading runs: the tab, shown, with the world at a given fraction. */
async function runningTab(world, fraction = 0.25, rows = 675) {
  world.given = true;
  world.reference = "form 17 A";
  world.job = { fraction, rows, stopping: false };
  const t = await mountTab(world);
  await t.show();
  return t;
}
async function doneTab(world, opts = {}) {
  world.given = true;
  world.reference = "form 17 A";
  world.outcome = { state: "done" };
  world.result = clone(world.kind === "table" ? RESULT_TABLE : RESULT_PROGRAM);
  world.attached = opts.attached ?? false;
  const t = await mountTab(world, opts);
  await t.show();
  return t;
}
async function readyTab(world, opts = {}) {
  world.given = true;
  world.reference = "form 17 A";
  const t = await mountTab(world, opts);
  await t.show();
  return t;
}

// ================================================================= PURE

const ELEVEN = ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "stimulus", "live", "voice", "face"];
const ALL_FEATURES = ["metrics", "aoi", "alignment", "stats", "clap_sync", "survey", "stimulus", "live", "voice", "face"];

add("pure: the entry in features.js, the gate of the drawer (the tab is shown only when the session lists the feature), eleven tabs at most, and the nouns of api.js", async () => {
  const entry = TABS.find((x) => x.id === "face");
  eq(entry, { id: "face", label: "Face", module: "./face.js", feature: "face" }, "the entry of features.js");
  eq(TABS.map((x) => x.id), ELEVEN, "the tabs in their order (the Face tab is the last one)");
  check(TABS.length <= 11, "the drawer is built for at most eleven tabs now");
  eq(new Set(TABS.map((x) => x.id)).size, TABS.length, "unique ids");
  eq(visibleTabs(TABS, { features: ["metrics", "live"] }).map((x) => x.id), ["metrics", "gaze", "live"], "without the feature: no Face tab");
  eq(visibleTabs(TABS, { features: ["metrics", "face"] }).map((x) => x.id), ["metrics", "gaze", "face"], "with it");
  eq(visibleTabs(TABS, { features: ALL_FEATURES }).length, 11, "every optional feature on: eleven tabs");
  eq(visibleTabs(TABS, { features: ALL_FEATURES.filter((x) => x !== "face") }).length, 10, "every optional feature but this one: ten tabs");
  eq([F.faceAvailable({ features: ["stimulus"] }), F.faceAvailable({}), F.faceAvailable(null), F.faceAvailable({ features: "face" }), F.faceAvailable({ features: ["face"] })], [false, false, false, false, true], "only a list that holds face is a yes");
  // the plain sentences of api.js for a failure name what was asked for (a request that the server answers with 404 shows the noun)
  const a = await api();
  const e1 = await a.getJson(`api/rec/${RID}/face`).then(() => null, (e) => e);
  const e2 = await a.getJson(`api/rec/${RID}/face/progress`).then(() => null, (e) => e);
  const e3 = await a.getBin(`api/rec/${RID}/export/face.csv`).then(() => null, (e) => e);
  for (const [e, noun] of [[e1, "the face analysis"], [e2, "the face analysis"], [e3, "the file of face estimates"]]) check(e && /^GazeWake could not (?:find|load) /.test(e.message) && e.message.includes(noun), `the sentence names ${noun}: ${e && e.message}`);
});

add("pure: the addresses are the server's (api/rec/<rid>/face ...), the numbers file has none of the person's choices in its address, and nothing else is spelled", () => {
  const R = `api/rec/${RID}/face`;
  eq(F.PATHS.status(RID), R, "status");
  eq([F.PATHS.progress(RID), F.PATHS.confirm(RID), F.PATHS.revoke(RID), F.PATHS.start(RID), F.PATHS.cancel(RID), F.PATHS.attach(RID), F.PATHS.forget(RID)],
    ["progress", "confirm", "revoke", "start", "cancel", "attach", "forget"].map((x) => `${R}/${x}`), "the writes");
  eq(F.PATHS.csv(RID), `api/rec/${RID}/export/face.csv`, "the numbers file: no query, no offset");
  eq(Object.keys(F.PATHS).sort(), ["attach", "cancel", "confirm", "csv", "forget", "progress", "revoke", "start", "status"], "the page spells exactly these addresses");
  eq(F.CSV_NAME, "face_estimates.csv", "the name of the file that is handed to the browser");
});

add("pure: the words for a size, a length and a number (every one worked out by hand)", () => {
  eq([F.formatBytes(0), F.formatBytes(1023), F.formatBytes(1024), F.formatBytes(1536), F.formatBytes(48213), F.formatBytes(1048576), F.formatBytes(5 * 1024 ** 3), F.formatBytes(-4), F.formatBytes("x")],
    ["0 bytes", "1023 bytes", "1.0 KB", "1.5 KB", "47.1 KB", "1.0 MB", "5.0 GB", "0 bytes", "0 bytes"], "bytes (48213 / 1024 = 47.08)");
  eq([F.formatClock(0), F.formatClock(83), F.formatClock(90), F.formatClock(3725), F.formatClock(-5), F.formatClock("x"), F.formatClock(59.9)], ["0:00:00", "0:01:23", "0:01:30", "1:02:05", "0:00:00", "0:00:00", "0:00:59"], "clock (3725 = 1 h 2 min 5 s)");
  eq([F.formatValue(0), F.formatValue(3), F.formatValue(0.5), F.formatValue(1 / 3), F.formatValue(123456.789), F.formatValue(1e6), F.formatValue(0.00001), F.formatValue(-2.5), F.formatValue(1.234)],
    ["0", "3", "0.5", "0.33333", "123460", "1.00e6", "1.00e-5", "-2.5", "1.234"], "values: five significant digits");
  eq([F.formatValue(NaN), F.formatValue(Infinity), F.formatValue("3"), F.formatValue(null), F.formatValue(undefined)], Array(5).fill("no number"), "what is no number");
});

add("pure: readReference takes 3 to 80 characters counted as code points, trims, and leaves the rule about numbers and names to the server", () => {
  const ok = (s) => F.readReference(s).ok;
  eq([ok(""), ok("a"), ok("ab"), ok("abc"), ok("   "), ok("  ab  "), ok("  abc  ")], [false, false, false, true, false, false, true], "the lower limit (2 is not enough, 3 is)");
  eq([ok("x".repeat(79)), ok("x".repeat(80)), ok("x".repeat(81)), ok(` ${"x".repeat(80)} `), ok(` ${"x".repeat(81)} `)], [true, true, false, true, false], "the upper limit (80 is enough, 81 is too much; the spaces around do not count)");
  eq([ok("😀😀"), ok("😀😀😀"), ok("😀".repeat(80)), ok("😀".repeat(81))], [false, true, true, false], "a character outside the first plane counts once (as the server counts)");
  eq([ok(5), ok(null), ok(undefined), ok({}), ok(["abc"])], Array(5).fill(false), "no text, no reference");
  eq(F.readReference("  form 17 A ").text, "form 17 A", "the trimmed text is what goes to the server");
  eq([F.REFERENCE_MIN_CHARS, F.REFERENCE_MAX_CHARS], [3, 80], "the limits of gazewake/face.py REFERENCE_MIN and REFERENCE_MAX");
  check(ok("no digit in here at all") && ok("a name Maria"), "the page does not judge whether it looks like a number: the server does (its sentence reaches the page)");
});

add("pure: readStatus reads the shapes of the server, fails closed on anything else, and keeps text as text", async () => {
  const a = await api();
  const w = makeWorld(a, { kind: "video", engines: [ENGINES.A, ENGINES.B, ENGINES.C] });
  const raw = w.statusDoc();
  const s = F.readStatus(raw);
  eq([s.state, s.text, s.file.kind, s.file.sizeBytes, s.file.modified, s.file.mark, s.files.length], ["needs_confirmation", SERVER_STATE_TEXT.needs_confirmation, "video", 48213, "2026-11-16", null, 1], "state and file");
  eq(s.engines.map((e) => [e.id, e.name, e.version, e.licence, e.licenceClass, e.usable, e.mark]),
    [[ENGINE_A, "Test program", "1.2", "MIT", "permissive", true, MARK_A], [ENGINE_B, "Second program", "0.9", "Research use only", "research-only", true, MARK_B], [ENGINE_C, "Broken program", "3", "", "unknown", false, null]], "programs");
  eq(s.caveats.map((c) => c.id), F.CAVEAT_IDS, "the eight points, in order");
  eq(s.caveats.map((c) => c.text), CAVEATS.map((c) => c.text), "and their words");
  eq([s.confirmation.version, s.confirmation.text === CONFIRMATION, s.confirmation.licenceStatement, s.confirmation.given, s.confirmation.changed, s.confirmation.givenDate, s.confirmation.engineId], [1, true, LICENCE_STATEMENT, false, false, null, null], "confirmation");
  eq([s.notes.cannotCheck, s.notes.fingerprint, s.notes.sceneLimit, s.notes.engineLimit, s.notes.noEngine, s.notes.facsReview], [NOTES.cannot_check, NOTES.fingerprint, NOTES.scene_limit, NOTES.engine_limit, NOTES.no_engine, NOTES.facs_review], "notes");
  eq(s.can, { confirm: true, revoke: false, start: false, cancel: false, attach: false, forget: false, download: false }, "only a confirmation can be made yet (the fake has programs that can be used)");
  // not a usable answer
  for (const bad of [null, undefined, "ready", 42, [], { state: "mystery" }, { state: "" }, { state: null }, { ...raw, state: "READY" }, { ...raw, state: ["ready"] }]) eq(F.readStatus(bad), null, `not usable: ${JSON.stringify(bad)}`);
  // the eight points: exactly those, in that order, each with words; anything else and there are none (the page then shows no numbers and cannot confirm)
  const cav = raw.caveats;
  for (const [name, list] of [["seven", cav.slice(0, 7)], ["reversed", [...cav].reverse()], ["empty text", [...cav.slice(0, 7), { id: "privacy", text: " " }]], ["other id", [...cav.slice(0, 7), { id: "other", text: "x" }]],
    ["nine", [...cav, { id: "extra", text: "x" }]], ["text", "x"], ["null", null], ["twice", [cav[0], cav[0], ...cav.slice(2)]], ["no text", [...cav.slice(0, 7), { id: "privacy" }]], ["number text", [...cav.slice(0, 7), { id: "privacy", text: 7 }]]]) {
    eq(F.readStatus({ ...raw, caveats: list }).caveats, null, `the eight points: ${name}`);
  }
  check(F.readStatus({ ...raw, caveats: cav.map((c) => ({ ...c, text: "x".repeat(5000) })) }).caveats.every((c) => c.text.length === 1000), "a text of the eight points is cut at 1,000 characters");
  // every control is off unless the server says true (exactly true)
  const can = F.readStatus({ ...raw, can: { confirm: "true", revoke: 1, start: true, cancel: "yes", attach: null, forget: [], download: {}, extra: true } }).can;
  eq(can, { confirm: false, revoke: false, start: true, cancel: false, attach: false, forget: false, download: false }, "only the boolean true counts");
  eq(Object.values(F.readStatus({ ...raw, can: undefined }).can), Array(7).fill(false), "no `can`: every control off");
  eq(Object.values(F.readStatus({ ...raw, can: "all" }).can), Array(7).fill(false), "a `can` that is no object: every control off");
  // the file and the programs
  eq(F.readStatus({ ...raw, file: { ...raw.file, kind: "audio" } }).file, null, "a kind that is not known: no file");
  eq(F.readStatus({ ...raw, file: "x" }).file, null, "no object: no file");
  eq(F.readStatus({ ...raw, file: { ...raw.file, mark: "XYZ" } }).file.mark, null, "a mark that is not 12 hex characters is none");
  eq(F.readStatus({ ...raw, file: { ...raw.file, size_bytes: -1 } }).file.sizeBytes, null, "a size below 0 is none");
  eq(F.readStatus({ ...raw, file: { ...raw.file, modified: "yesterday" } }).file.modified, null, "a date that is no date is none");
  eq(F.readStatus({ ...raw, engines: [{ ...raw.engines[0], id: "../x" }, { ...raw.engines[0], id: 7 }, "x", null, { ...raw.engines[1], licence_class: "free" }] }).engines.map((e) => [e.id, e.licenceClass]), [[ENGINE_B, "unknown"]], "ids that are no ids are dropped, an unknown class is 'unknown'");
  const engines = (n) => Array.from({ length: n }, (_, i) => ({ ...raw.engines[0], id: `a1b2c3d${i}` }));
  eq([F.readStatus({ ...raw, engines: engines(8) }).engines.length, F.readStatus({ ...raw, engines: engines(9) }).engines.length, F.readStatus({ ...raw, engines: engines(12) }).engines.length], [8, 8, 8], `no more than ${F.MAX_ENGINES} programs (8 stay, the 9th is dropped)`);
  const files = (n) => Array.from({ length: n }, () => raw.files[0]);
  eq([F.readStatus({ ...raw, files: files(8) }).files.length, F.readStatus({ ...raw, files: files(9) }).files.length], [8, 8], `no more than ${F.MAX_FILES} files (8 stay, the 9th is dropped)`);
  eq([F.MAX_ENGINES, F.MAX_FILES, F.MAX_TRACKS], [8, 8, 60], "the limits");
  eq(F.readStatus({ ...raw, engines: "x", files: 3 }).engines.concat(F.readStatus({ ...raw, engines: "x", files: 3 }).files), [], "no list, no entries");
  // text stays text and is cut
  const evil = "<img src=x onerror=alert(1)>";
  const e2 = F.readStatus({ ...raw, engines: [{ ...raw.engines[0], name: evil + "n".repeat(200), version: "v".repeat(100), licence: "l".repeat(500), why_not: "w".repeat(900) }] }).engines[0];
  eq([e2.name.length, e2.name.startsWith(evil), e2.version.length, e2.licence.length, e2.whyNot.length], [80, true, 40, 200, 400], "a name, version, licence and reason are cut at 80, 40, 200 and 400 characters");
  eq(F.readStatus({ ...raw, engines: [{ ...raw.engines[0], name: "" }] }).engines[0].name, "program", "a program without a name is called 'program'");
  eq(F.readStatus({ ...raw, text: "t".repeat(900) }).text.length, 600, "the sentence of the state is cut at 600");
  eq(F.readStatus({ ...raw, text: 5 }).text, null, "no text, no sentence (the page uses its own words)");
  eq(F.readStatus({ ...raw, confirmation: { ...raw.confirmation, text: "c".repeat(9000), reference: "r".repeat(300), given_utc: "2026-11-17T10:00:00Z" } }).confirmation.text.length, 4000, "the confirmation text is cut at 4,000");
  eq(F.readStatus({ ...raw, confirmation: { ...raw.confirmation, reference: "r".repeat(300), given_utc: "2026-11-17T10:00:00Z", engine: ENGINE_A } }).confirmation.reference.length, 80, "a reference is cut at 80");
  eq(F.readStatus({ ...raw, confirmation: { ...raw.confirmation, given_utc: "2026-11-17T10:00:00Z", engine: "nope" } }).confirmation.givenDate, "2026-11-17", "the date alone is kept");
  eq(F.readStatus({ ...raw, confirmation: { ...raw.confirmation, engine: "nope" } }).confirmation.engineId, null, "an engine id that is no id is none");
  eq(F.readStatus({ ...raw, confirmation: { version: -1, text: 5, given: "yes", changed: 1 } }).confirmation, { version: null, text: "", licenceStatement: null, referenceHint: null, given: false, changed: false, givenDate: null, reference: null, engineId: null }, "a confirmation of rubbish");
  eq([F.readStatus({ ...raw, notes: { facs_review: "x" } }).notes.facsReview, F.readStatus({ ...raw, notes: { facs_review: null } }).notes.facsReview, F.readStatus({ ...raw, notes: {} }).notes.facsReview],
    ["x", null, undefined], "the review note: words, none (it was reviewed), or not said (the page then uses its own words)");
  eq(F.readStatus({ ...raw, problem: { code: "x", text: "p".repeat(900) } }).problem.text.length, 400, "a problem is cut at 400");
  eq([F.readStatus({ ...raw, problem: { code: "x", text: " " } }).problem, F.readStatus({ ...raw, problem: "x" }).problem], [null, null], "a problem without words is none");
  // the progress, the outcome and the result
  const j = F.readStatus({ ...raw, job: { state: "running", fraction: 5, rows: 3.5, stopping: "yes", text: 4 } }).job;
  eq([j.state, j.fraction, j.rows, j.stopping, j.text], ["running", 1, null, false, null], "a job of rubbish: a fraction is held between 0 and 1");
  eq([F.readStatus({ ...raw, job: { state: "odd", fraction: "x" } }).job.state, F.readStatus({ ...raw, job: { state: "odd", fraction: "x" } }).job.fraction, F.readStatus({ ...raw, job: 3 }).job], ["none", 0, null], "an unknown state of a job is none");
  eq([F.readStatus({ ...raw, outcome: { state: "odd" } }).outcome, F.readStatus({ ...raw, outcome: { state: "failed", text: "x".repeat(900) } }).outcome.text.length], [null, 400], "an outcome");
  const done = makeWorld(a, { given: true });
  done.finish(false);
  const r = F.readStatus(done.statusDoc()).result;
  eq([r.source, r.stamp, r.analysed, r.rows, r.rowsUsable, r.binS, r.durationS, r.attached, r.series.length], ["table", null, "2026-11-17", 2700, 2520, 0.2, 90, false, 3], "a result");
  eq(r.series.map((x) => [x.id, x.steps, x.withNumber, x.without, x.lo, x.hi]), [["face_au12_r_est", 450, 420, 30, 0, 5], ["face_au12_c_est", 450, 420, 30, 0, 1], ["face_usable_est", 450, 450, 0, 0, 1]], "the lines: 450 - 420 = 30 steps without a number");
  const base = { ...done.statusDoc().result };
  const withSeries = (list) => F.readStatus({ ...done.statusDoc(), result: { ...base, series: list } }).result.series;
  eq(withSeries([{ ...SERIES[0], id: "face_x" }, { ...SERIES[0], id: "FACE_AU12_R_EST" }, { ...SERIES[0], id: "face_au1_r_est" }, { ...SERIES[0], id: "face_au12_r_est" }, { ...SERIES[0], id: "face_au12_r_est" }, SERIES[1], "x", null]).map((x) => x.id),
    ["face_au12_r_est", "face_au12_c_est"], "ids that are not the ids of face lines, and a second one of the same id, are dropped");
  const lines = (n) => Array.from({ length: n }, (_, i) => ({ ...SERIES[0], id: `face_au${String(i).padStart(2, "0")}_r_est` }));
  eq([withSeries(lines(60)).length, withSeries(lines(61)).length, withSeries(lines(80)).length], [60, 60, 60], `no more than ${F.MAX_TRACKS} lines (60 stay, the 61st is dropped)`);
  eq(withSeries([{ ...SERIES[0], n: 10, n_numbers: 12 }])[0].without, null, "more steps with a number than steps: none");
  eq(withSeries([{ ...SERIES[0], min: NaN, mean: Infinity, max: "3", lo: null, hi: "x" }]).map((x) => [x.min, x.mean, x.max, x.lo, x.hi]), [[null, null, null, null, null]], "numbers that are no numbers are none");
  eq(withSeries([{ ...SERIES[0], label: "", unit: 5, description: "d".repeat(900) }]).map((x) => [x.label, x.unit, x.description.length]), [["face_au12_r_est", "", 500]], "no label: the id; no unit: none; a description is cut at 500");
  eq(F.readStatus({ ...done.statusDoc(), result: { ...base, bin_ms: 0, duration_s: -1, rows: 1.5, source: "other", stamp: "s".repeat(900), notes: ["a", 3, " ", "b"] } }).result.binS, null, "a step of 0 ms is none");
  const odd = F.readStatus({ ...done.statusDoc(), result: { ...base, bin_ms: 0, duration_s: -1, rows: 1.5, source: "other", stamp: "s".repeat(900), notes: ["a", 3, " ", "b"] } }).result;
  eq([odd.durationS, odd.rows, odd.source, odd.stamp.length, odd.notes], [null, null, "table", 500, ["a", "b"]], "a result of rubbish");
  eq(F.readStatus({ ...done.statusDoc(), result: "x" }).result, null, "no result object, no result");
});

add("pure: ownsKey takes the keys typed in a field and a choice of programs and leaves buttons, tick boxes, Space and Enter to the page", () => {
  const field = document.createElement("input");
  field.type = "text";
  const tickBox = document.createElement("input");
  tickBox.type = "checkbox";
  const radio = document.createElement("input");
  radio.type = "radio";
  const button = document.createElement("button");
  const press = (target, key, extra = {}) => F.ownsKey({ key, target, ...extra });
  check(press(field, "a") && press(field, "m") && press(field, "G") && press(field, "5") && press(field, "ArrowLeft") && press(field, "Delete") && press(field, "Home"), "typing in a field belongs to the field");
  check(!press(field, "Escape") && !press(field, " ") && !press(field, "Enter") && !press(field, "Tab") && !press(field, "-") && !press(field, "."), "Escape, Space, Enter, Tab and signs are left alone");
  check(press(tickBox, "ArrowLeft") && !press(tickBox, "a") && !press(tickBox, " ") && !press(tickBox, "5") && !press(tickBox, "Enter"), "a tick box keeps the arrow keys only");
  check(press(radio, "ArrowDown") && press(radio, "ArrowUp") && !press(radio, "a") && !press(radio, " ") && !press(radio, "m"), "a choice of programs keeps the arrow keys only (they move the choice)");
  check(!press(button, "a") && !press(button, "ArrowLeft") && !press(button, " "), "a button keeps nothing");
  check(!press(field, "a", { ctrlKey: true }) && !press(field, "a", { altKey: true }) && !press(field, "a", { metaKey: true }) && !press(field, "a", { isComposing: true }), "a key with Ctrl, Alt or Meta is the browser's");
  check(!F.ownsKey(null) && !F.ownsKey({ key: "a" }) && !F.ownsKey({ key: "a", target: {} }), "no target, no ownership");
});

// ================================================================= THE TAB: the gate and the states that have no usable file

add("pure: the note of a voided confirmation and the words of a program are read as the server's own text (cut, never markup), and anything that is not text is no note", () => {
  const raw = makeWorld({ ApiError: class extends Error {} }).statusDoc();
  eq(F.readStatus(raw).notice, null, "no note when the server sends none");
  eq(F.readStatus({ ...raw, notice: { code: "file_changed", text: SENTENCE.file_changed } }).notice, { code: "file_changed", text: SENTENCE.file_changed }, "a note: its code and its sentence");
  eq(F.readStatus({ ...raw, notice: { code: "x", text: "n".repeat(900) } }).notice.text.length, 600, "a note is cut at 600 characters");
  for (const bad of [null, "text", 5, [], {}, { code: "x" }, { code: "x", text: "" }, { code: "x", text: "   " }, { code: "x", text: 7 }]) eq(F.readStatus({ ...raw, notice: bad }).notice, null, `${JSON.stringify(bad)} is no note`);
  eq(F.readStatus({ ...raw, job: { state: "running", fraction: 0.5, says: "s".repeat(900) } }).job.says.length, 400, "a program's words in the job are cut at 400");
  eq(F.readStatus({ ...raw, outcome: { state: "failed", code: "engine_error", text: "t", says: "The program says: x" } }).outcome, { state: "failed", text: "t", says: "The program says: x" }, "a program's words in the outcome");
  eq([F.readStatus({ ...raw, outcome: { state: "failed", says: 5 } }).outcome.says, F.readStatus({ ...raw, outcome: { state: "failed" } }).outcome.says, F.readStatus({ ...raw, job: { state: "running", says: "" } }).job.says], [null, null, null], "no words, no says");
});

add("pure: the page leaves a restricted track unticked whatever else there is (the face lines are personal numbers: nothing ticks them but the person)", () => {
  const t = (id, label, restricted) => ({ id, label, group: "G", ...(restricted ? { restricted: true } : {}) });
  const face = [t("face_au12_r_est", "AU12 lip corner puller (estimated strength)", true), t("face_usable_est", "Frames with a usable face (share, estimated)", true)];
  eq(defaultVisible([t("a", "A"), t("b", "B"), ...face]), ["a", "b"], "the first four that are not restricted (here two)");
  eq(defaultVisible([...face, t("a", "A")]), ["a"], "restricted lines first in the list: still not picked");
  eq(defaultVisible(face), [], "nothing but restricted lines: nothing is ticked");
  eq(defaultVisible([t("a", "A"), t("b", "B"), t("c", "C"), t("d", "D"), t("e", "E"), ...face]), ["a", "b", "c", "d"], "four of the others, none of ours");
  eq(defaultVisible([t("emp_hr_bpm", "Heart rate"), ...face]), ["emp_hr_bpm"], "heart rate alone, as before");
  eq(defaultVisible([t("x", "X"), { id: "face_hr_est", label: "heart pulse look-alike", group: "G", restricted: true }]), ["x"], "a restricted track that looks like heart rate is not picked for that");
  eq(defaultVisible([t("a", "A"), t("b", "B"), t("c", "C"), t("d", "D"), t("e", "E")]), ["a", "b", "c", "d"], "no restricted track: the old rule (first four)");
});

const visibleButtons = (t) => t.qa("button").filter((b) => t.visible(b)).map((b) => b.textContent.trim());
const visibleInputs = (t) => t.qa("input").filter((b) => t.visible(b));

add("tab: without the feature in the session (or without a recording id) the tab does nothing: no request, no style sheet, no timer", async () => {
  const world = makeWorld(await api());
  const links = () => [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => l.href === F.STYLE_URL).length;
  const before = links();
  for (const opts of [{ features: ["live", "metrics"] }, { features: undefined }, { features: null }, { features: [] }, { features: "face" }]) {
    const host = document.createElement("div");
    document.body.append(host);
    const timers = manualTimers();
    const ctx = makeCtx(world, opts);
    if (opts.features === undefined) delete ctx.session.features;                // (no list at all: an older server)
    const h = F.mount(host, ctx, { timers });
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
  const h2 = F.mount(host, makeCtx(world, { rid: "../../etc" }), { timers: manualTimers() });
  live.push(() => { h2.destroy(); host.remove(); });
  check(host.textContent.includes("cannot tell which recording"), `a recording id that is no id: ${host.textContent}`);
  await settleDom();
  eq([world.calls.length, world.violations, links()], [0, [], before], "no request of any kind, no style sheet link");
});

add("tab: switched on but with no face file and no program: it says so plainly, what the owner can do, and offers one button; nothing is read", async () => {
  const world = makeWorld(await api(), { fileState: "no_file" });
  const t = await mountTab(world);
  await t.show();
  eq(t.state().state, "no_file", "the state");
  eq(t.text(".fc-state"), SERVER_STATE_TEXT.no_file, "the server's own sentence");
  check(t.visible(t.q(".fc-empty")) && t.text(".fc-empty").includes(F.TEXT.emptyHelp), "what the tab reads, and only from where");
  check(t.text(".fc-empty").includes(NOTES.no_engine), "GazeWake includes no program that makes the numbers (the server's words)");
  const owner = t.byText("p", F.TEXT.ownerHelp);
  check(t.visible(owner), "what whoever set up GazeWake can do");
  eq(visibleButtons(t), ["Look at the folder again"], "one button");
  eq(visibleInputs(t).length, 0, "no tick box, no field");
  check(!t.visible(t.q(".fc-formbox")) && !t.visible(t.q(".fc-introbox")) && !t.visible(t.q(".fc-section:has(.fc-progress)")), "no confirmation, no reading");
  check(t.text(".fc-banner") === F.TEXT.banner, "the banner");
  eq([world.count("GET", `api/rec/${RID}/face`), world.posts().length], [1, 0], "one look, no write");
  t.click(t.btn("Look at the folder again"));
  await t.settle();
  eq([world.count("GET", `api/rec/${RID}/face`), world.posts().length, world.violations], [2, 0, []], "looking again is one more look and no write");
});

add("tab: a folder with two files, a copy of the scene video or a file that cannot be read: the server's sentence, what lies there as Face file 1, 2 (never a name), one button, nothing else", async () => {
  const a = await api();
  for (const [st, expectLines] of [
    ["several_files", ["Face file 1: 47.1 KB, last changed 2026-11-16", "Can be used.", "Face file 2: 1000 bytes, last changed 2026-11-16", "Can be used."]],
    ["refused", ["Face file 1: 47.1 KB, last changed 2026-11-16", `Not used. ${SERVER_STATE_TEXT.refused}`]],
    ["unreadable", ["Face file 1: 47.1 KB, last changed 2026-11-16", `Not used. ${SERVER_STATE_TEXT.unreadable}`]],
  ]) {
    const world = makeWorld(a, { fileState: st });
    const t = await mountTab(world);
    await t.show();
    eq(t.text(".fc-state"), SERVER_STATE_TEXT[st], `${st}: the server's sentence`);
    eq(t.qa(".fc-fileslist li span").map((s) => s.textContent), expectLines, `${st}: what lies in the folder`);
    eq(visibleButtons(t), ["Look at the folder again"], `${st}: one button`);
    eq(visibleInputs(t).length, 0, `${st}: nothing to tick or type`);
    check(!t.visible(t.q(".fc-introbox")) && !t.visible(t.q(".fc-formbox")), `${st}: no confirmation`);
    check(!LEAK.test(t.host.textContent), `${st}: no name, no path`);
    eq(world.posts().length, 0, `${st}: no write`);
    cleanup();
  }
  // a state without a usable file shows no confirmation even when the server sends a file with it
  for (const st of ["no_file", "several_files", "refused", "unreadable"]) {
    const world = makeWorld(a);
    world.override = (d) => ({ ...d, state: st, file: { kind: "table", size_bytes: 5, modified: null, mark: FILE_MARK }, can: { ...d.can, confirm: true, start: true } });
    const t = await mountTab(world);
    await t.show();
    check(!t.visible(t.q(".fc-formbox")) && !t.visible(t.q(".fc-introbox")) && visibleInputs(t).length === 0, `${st}: no confirmation, whatever else the server sends`);
    eq(visibleButtons(t), ["Look at the folder again"], `${st}: one button`);
    cleanup();
  }
});

add("tab: a table that waits for a confirmation shows its properties (never a name), what face analysis is and is not, and ONE button; nothing is read, and the form is not there yet", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  eq(t.state().state, "needs_confirmation", "the state");
  eq(t.text(".fc-state"), SERVER_STATE_TEXT.needs_confirmation, "the server's sentence");
  eq(t.qa(".fc-facts dd").slice(0, 4).map((d) => d.textContent), ["Face file 1", "A table of numbers written by another program", "47.1 KB", "2026-11-16"], "the file as Face file 1, its kind, size and date: no name");
  check(t.visible(t.byText("p", F.TEXT.tableNote)), "a table: no program is started");
  check(!t.visible(t.q(".fc-programs")), "no choice of programs for a table");
  check(t.text(".fc-introbox").includes(F.TEXT.introIs) && t.text(".fc-introbox").includes(F.TEXT.introIsNot), "what it is and is not");
  eq(visibleButtons(t), ["Look at the folder again", "Set up face analysis for this recording"], "the buttons: looking again (in the part of the file) and the set-up");
  check(!t.visible(t.q(".fc-formbox")) && visibleInputs(t).length === 0, "the form (text, tick box, field, Confirm) is not there yet");
  check(!t.visible(t.q(".fc-section:has(.fc-progress)")) && !t.visible(t.q(".fc-track")), "no reading, no result");
  check(!LEAK.test(t.host.textContent), "no name, no path, no id");
  eq(world.posts().length, 0, "nothing sent");
  t.click(t.btn("Set up face analysis for this recording"));
  await settleDom();
  check(t.visible(t.q(".fc-formbox")) && !t.visible(t.q(".fc-introbox")), "the form is there now and the introduction is gone");
  same(document.activeElement, headingOf(t, "Confirmation"), "the focus is on the heading of the confirmation (a place, not a button)");
  eq(world.posts().length, 0, "setting up sends nothing");
  eq(await writesByAnotherPress(t, world), 0, "another press of Enter or Space on what has the focus now sends nothing");
  eq(t.state().setupOpen, true, "the page remembers that the form is open");
});

add("tab: the form shows the server's text WORD FOR WORD, its notes, the eight points (never folded), a required reference and Confirm that is off", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  await settleDom();
  eq(t.q(".fc-quote").textContent, CONFIRMATION, "the confirmation text, word for word");
  check(t.q(".fc-quote").textContent.includes(CAVEAT_SENTENCE), "it says that the results are estimates of facial movement, not feelings");
  eq(t.text(".fc-must"), NOTES.cannot_check, "GazeWake cannot check this (the server's words)");
  const notes = t.qa(".fc-formbox .fc-servernotes p").filter((p) => t.visible(p)).map((p) => p.textContent);
  eq(notes, [NOTES.cannot_check, NOTES.fingerprint, NOTES.scene_limit], "the notes: it cannot check, what is sampled of the file, what a copy of the scene video is");
  check(NOTES.fingerprint.includes("ten small pieces") && NOTES.scene_limit.includes("is not detected"), "(the fake's notes are the server's: what is sampled, and the residual limit)");
  const cav = t.qa(".fc-cav .fc-cavitem");
  eq(cav.map((c) => c.dataset.caveat), F.CAVEAT_IDS, "the eight points, in order");
  eq(cav.map((c) => c.textContent), CAVEATS.map((c) => c.text), "and their words");
  check(cav.every((c) => t.visible(c) && c.getBoundingClientRect().height > 8), "every one is on the screen and has a height");
  check(t.qa(".fc-cav details, .fc-cav summary, .fc-cav [aria-expanded], .fc-cav button, .fc-cav input, .fc-cav a").length === 0, "nothing in them folds, opens, closes or links: no details, no summary, no button");
  eq(t.qa("details, summary, [aria-expanded]").length, 0, "no disclosure widget anywhere in the tab");
  eq(getComputedStyle(t.q(".fc-cav")).display, "flex", "(the block is shown by style)");
  eq(t.text(".fc-formbox label.fc-label"), F.TEXT.referenceLabel, "the label of the reference field");
  eq(t.byText("p", REFERENCE_HINT) !== null, true, "the server's hint for the reference");
  eq(t.q(REFERENCE).required, true, "the field is required");
  eq(t.q(REFERENCE).getAttribute("aria-describedby") === t.byText("p", REFERENCE_HINT).id, true, "the hint is the description of the field");
  eq(t.byText("span", F.TEXT.tickLabel).tagName, "SPAN", "the tick box says what is confirmed");
  eq([t.q(TICK).checked, t.btn("Confirm").disabled, t.text("#" + t.q(".fc-form .fc-btn").getAttribute("aria-describedby"))], [false, true, F.TEXT.confirmHint], "nothing is ticked, Confirm is off and says what is missing");
  check(!t.visible(t.q(TICK_LICENCE)), "no licence box for a table");
  check(t.visible(t.q(".fc-banner")) && t.text(".fc-banner").includes("not validated on real recordings"), "the banner is there");
});

add("tab: Confirm needs the tick AND a reference, every time: either alone, a blank or short reference or an unticked box keeps it off, and a click on it sends nothing", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  await settleDom();
  const on = () => !t.btn("Confirm").disabled;
  const steps = [];
  const mark = (name) => steps.push([name, on()]);
  mark("nothing");
  tick(t, TICK); mark("tick only");
  tick(t, TICK, false); await typeInto(t, REFERENCE, "form 17 A"); mark("reference only");
  tick(t, TICK); mark("both");
  await typeInto(t, REFERENCE, "   "); mark("blank reference");
  await typeInto(t, REFERENCE, "ab"); mark("2 characters");
  await typeInto(t, REFERENCE, "abc"); mark("3 characters");
  await typeInto(t, REFERENCE, "x".repeat(80)); mark("80 characters");
  await typeInto(t, REFERENCE, "x".repeat(81)); mark("81 characters");
  await typeInto(t, REFERENCE, "  form 17 A  "); mark("spaces around");
  tick(t, TICK, false); mark("unticked again");
  eq(steps, [["nothing", false], ["tick only", false], ["reference only", false], ["both", true], ["blank reference", false], ["2 characters", false], ["3 characters", true], ["80 characters", true], ["81 characters", false],
    ["spaces around", true], ["unticked again", false]], "Confirm is on only for a tick and a reference of 3 to 80 characters");
  t.click(t.btn("Confirm"));
  await t.handle.internals.doConfirm();
  await settleDom();
  eq(world.posts().length, 0, "a click on Confirm that is off, and the page's own function, send nothing");
  // the server's `can` is the second key: everything filled in and ticked, the server says no
  world.override = (d) => ({ ...d, can: { ...d.can, confirm: false } });
  await t.handle.internals.loadStatus();
  tick(t, TICK);
  await typeInto(t, REFERENCE, "form 17 A");
  eq(on(), false, "the tick and the reference do not turn Confirm on when the server says it may not be done");
  await t.handle.internals.doConfirm();
  eq(world.posts().length, 0, "and the function sends nothing");
  world.override = (d) => ({ ...d, can: undefined });
  await t.handle.internals.loadStatus();
  eq([on(), t.btn("Look at the folder again").disabled], [false, false], "a status without `can`: Confirm is off");
});

add("tab: Confirm sends the version and the mark that were ON THE SCREEN, the program (none for a table), the reference (trimmed) and whether the licence box was ticked, and nothing else; then the form is gone and the focus is on the reading", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  tick(t, TICK);
  await typeInto(t, REFERENCE, "  form 17 A  ");
  t.btn("Confirm").focus();
  t.click(t.btn("Confirm"));
  eq(t.state().busy, true, "busy at once");
  eq(t.btn("Confirm").disabled, true, "off while it is on its way");
  await t.settle();
  eq(world.posts().map((p) => [p.path, p.body]), [[`api/rec/${RID}/face/confirm`, { version: 1, mark: FILE_MARK, engine: null, reference: "form 17 A", licence_checked: false }]], "exactly these five fields");
  eq(Object.keys(world.posts()[0].body), ["version", "mark", "engine", "reference", "licence_checked"], "in this order");
  eq(world.violations, [], "the shape is the one the fake wants");
  eq([t.state().state, t.state().confirmed, t.state().ticked, t.q(REFERENCE).value], ["ready", true, false, ""], "confirmed, the tick and the reference are cleared");
  check(!t.visible(t.q(".fc-form")) && t.visible(t.q(".fc-confirmed")), "the form is gone and the confirmed box is there");
  eq(t.qa(".fc-confirmed p").filter((p) => t.visible(p)).map((p) => p.textContent).slice(0, 3), [F.TEXT.confirmedText, "Confirmed on 2026-11-17.", "Written down in: form 17 A"], "what the box says: the date and the reference");
  same(document.activeElement, headingOf(t, "Reading the numbers"), "the focus is on the heading of the reading (not on Start, which a second press would use)");
  eq(world.count("POST", `api/rec/${RID}/face/start`), 0, "nothing was started by confirming");
  eq(await writesByAnotherPress(t, world), 0, "another press of Enter or Space sends nothing");
  check(!t.btn("Read the numbers").disabled, "Start is there and on");
  eq(t.text(".fc-confirmmessage"), "", "no message");
});

add("tab: Confirm answered twice in a row (a double click) sends one request", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  tick(t, TICK);
  await typeInto(t, REFERENCE, "form 17 A");
  let release;
  world.held.set(`POST api/rec/${RID}/face/confirm`, new Promise((r) => { release = r; }));
  const b = t.btn("Confirm");
  b.click();
  b.click();
  t.handle.internals.doConfirm();
  await world.arrived(`POST api/rec/${RID}/face/confirm`);
  b.click();
  release();
  await t.settle();
  eq(world.count("POST", `api/rec/${RID}/face/confirm`), 1, "one request");
  eq(t.state().state, "ready", "confirmed once");
});

// ================================================================= THE TAB: the program that reads a recording, and what a change under a tick does

const chooseProgram = async (t, id) => {
  const radio = t.qa(".fc-radio").find((r) => r.value === id);
  if (!radio) throw new Error(`no program ${id}: there are ${t.qa(".fc-radio").map((r) => r.value).join(", ")}`);
  radio.checked = true;
  radio.dispatchEvent(new Event("change", { bubbles: true }));
  await sleep(0);
};

add("tab: a recording that a program has to read: the programs are listed with name, version and licence 'declared by whoever set it up'; none is chosen for the person when there are two; an unusable one is only text; the licence box is for a class that is not permissive", async () => {
  const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B, ENGINES.C] });
  const t = await mountTab(world);
  await t.show();
  check(t.visible(t.q(".fc-programs")) && t.text(".fc-programs").includes(F.TEXT.programHelp), "the choice of programs is there, with what GazeWake does with the program");
  eq(t.qa(".fc-facts dd").slice(0, 2).map((d) => d.textContent), ["Face file 1", "A recording that a program has to read"], "the file and its kind");
  eq(t.qa(".fc-radio").map((r) => [r.value, r.checked, r.disabled]), [[ENGINE_A, false, false], [ENGINE_B, false, false]], "two programs, none chosen for the person");
  const lines = t.qa(".fc-engine .fc-pickword").map((s) => s.textContent);
  eq(lines, ["Test program 1.2Licence: MIT (permissive, declared by whoever set it up)", "Second program 0.9Licence: Research use only (research-only, declared by whoever set it up)"], "name, version, licence and class, as declared");
  eq(t.text(".fc-programs .fc-servernotes"), "Broken program 3. Not usable. The description of the program does not say what its licence is (1 to 200 characters). A program without a licence is not used.", "the unusable program is words, not a choice");
  t.click(t.btn("Set up face analysis for this recording"));
  await settleDom();
  check(t.text(".fc-formbox").includes(NOTES.engine_limit), "the note about a program is there for a recording (it cannot be stopped from reading other files)");
  tick(t, TICK);
  await typeInto(t, REFERENCE, "form 17 A");
  eq(t.btn("Confirm").disabled, true, "ticked and filled in, but no program is chosen: Confirm is off");
  eq(t.text(".fc-form .fc-hint:last-of-type") === F.TEXT.confirmHintProgram || t.text("#" + t.btn("Confirm").getAttribute("aria-describedby")) === F.TEXT.confirmHintProgram, true, "and it says that a program has to be chosen");
  await chooseProgram(t, ENGINE_A);
  eq([t.state().choice, t.q(TICK).checked], [ENGINE_A, false], "choosing a program takes the tick away (it was for no program)");
  tick(t, TICK);
  eq([t.btn("Confirm").disabled, t.visible(t.q(TICK_LICENCE).closest("label"))], [false, false], "program A (permissive): on, and no licence box");
  await chooseProgram(t, ENGINE_B);
  eq([t.q(TICK).checked, t.visible(t.q(TICK_LICENCE).closest("label")), t.q(TICK_LICENCE).closest("label").textContent, t.state().choice], [false, true, LICENCE_STATEMENT, ENGINE_B], "another program: the ticks are taken away, the licence box is there with the server's sentence");
  eq(t.q(".fc-sr").textContent.trim(), F.TEXT.changedAgain, "(the change was spoken)");
  tick(t, TICK);
  eq(t.btn("Confirm").disabled, true, "program B (research only): the first box alone is not enough");
  tick(t, TICK_LICENCE);
  eq(t.btn("Confirm").disabled, false, "with the licence box: on");
  await t.press(t.btn("Confirm"));
  eq(world.posts().map((p) => p.body), [{ version: 1, mark: MARK_B, engine: ENGINE_B, reference: "form 17 A", licence_checked: true }], "the mark and the id of program B, and the licence box");
  eq(world.violations, [], "no violation");
  eq(t.qa(".fc-radio").map((r) => [r.value, r.checked, r.disabled]), [[ENGINE_A, false, true], [ENGINE_B, true, true]], "after the confirmation the choice is fixed on the program that was confirmed");
  eq(t.btn("Start the program").disabled, false, "and Start says what it starts");
});

add("tab: while a program reads the recording the server lists no file and sends no marks: the confirmed program is still the one shown (fixed), the others are not listed as 'not usable', and the page does not say that no program was found", async () => {
  const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B], given: true, givenEngine: ENGINE_B });
  world.job = { fraction: 0.3, rows: 400, stopping: false };
  const t = await mountTab(world);
  await t.show();
  eq(world.statusDoc().files, [], "premise: the server lists no file while a job runs");
  eq(world.statusDoc().engines.map((e) => e.mark), [null, null], "premise: and sends no marks");
  eq(t.state().state, "running", "running");
  eq(t.qa(".fc-radio").map((r) => [r.value, r.checked, r.disabled]), [[ENGINE_B, true, true]], "only the confirmed program, fixed");
  check(!t.visible(t.q(".fc-programs .fc-warnline")), "no 'no program was found'");
  eq(t.text(".fc-programs .fc-servernotes"), "", "and nobody is called 'not usable'");
  world.finish();
  await t.round();
  await t.settle();
  eq([t.state().state, t.qa(".fc-radio").map((r) => [r.value, r.checked, r.disabled])], ["done", [[ENGINE_A, false, true], [ENGINE_B, true, true]]], "when the job is over the server sends the marks again: both are listed, the confirmed one is fixed");
});

add("tab: a program that is the only usable one is chosen already, and its mark and id go with Confirm; a licence box is not asked for when the licence is permissive", async () => {
  const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.C] });
  const t = await mountTab(world);
  await t.show();
  eq(t.qa(".fc-radio").map((r) => [r.value, r.checked]), [[ENGINE_A, true]], "chosen already");
  await confirmFlow(t);
  eq(world.posts().map((p) => p.body), [{ version: 1, mark: MARK_A, engine: ENGINE_A, reference: "form 17 A", licence_checked: false }], "program A");
  eq(t.state().state, "ready", "confirmed");
  // a refusal for the licence (the page was wrong about the class: the server says so)
  const w2 = makeWorld(await api(), { kind: "video", engines: [{ ...ENGINES.A, licence_class: "copyleft" }] });
  w2.engines[0].licence_class = "copyleft";
  const t2 = await mountTab(w2);
  await t2.show();
  t2.click(t2.btn("Set up face analysis for this recording"));
  tick(t2, TICK);
  await typeInto(t2, REFERENCE, "form 17 A");
  eq(t2.btn("Confirm").disabled, true, "a class that is not permissive: the licence box is needed too");
  check(t2.visible(t2.q(TICK_LICENCE).closest("label")), "and it is there");
  // the server has no licence sentence: a program that needs one cannot be confirmed
  w2.override = (d) => ({ ...d, confirmation: { ...d.confirmation, licence_statement: null } });
  await t2.handle.internals.loadStatus();
  tick(t2, TICK);
  await typeInto(t2, REFERENCE, "form 17 A");
  check(!t2.visible(t2.q(TICK_LICENCE).closest("label")), "no sentence from the server, no box");
  eq(t2.btn("Confirm").disabled, true, "and no confirmation for a program whose licence class is not permissive");
});

add("tab: a recording with no program that can be used says so plainly and what the owner can do; nothing can be confirmed", async () => {
  const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.C] });
  const t = await mountTab(world);
  await t.show();
  check(t.visible(t.byText("p", F.TEXT.programNone)), "no program that GazeWake can use");
  check(t.text(".fc-programs").includes(NOTES.no_engine), "GazeWake includes none (the server's words)");
  check(t.visible(t.byText("p", F.TEXT.ownerHelp)), "what whoever set up GazeWake can do");
  eq(t.qa(".fc-radio").length, 0, "nothing to choose");
  eq([t.btn("Set up face analysis for this recording").disabled, t.visible(t.byText("p", F.TEXT.setUpNoProgram)), t.qa("p").some((n) => n.textContent.trim() === F.TEXT.setUpHint)], [true, true, false], "no program: the set-up button is off and the page says why, instead of opening a form that cannot be used");
  t.click(t.btn("Set up face analysis for this recording"));
  eq(t.visible(t.q(".fc-formbox")), false, "a press on the set-up button that is off opens nothing");
  tick(t, TICK);
  await typeInto(t, REFERENCE, "form 17 A");
  await t.handle.internals.doConfirm();
  eq(world.posts().length, 0, "nothing is sent");
});

add("tab: a refused confirmation (the file was replaced) shows the server's own sentence, looks again, takes the ticks away because the file is another one now, and keeps what was typed", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  tick(t, TICK);
  await typeInto(t, REFERENCE, "form 17 A");
  const oldMark = world.fileMark;
  world.replaceFile();
  const looks = world.count("GET", `api/rec/${RID}/face`);
  t.click(t.btn("Confirm"));
  await t.settle();
  await until(() => world.count("GET", `api/rec/${RID}/face`) === looks + 1 && !t.state().inFlight, 2000, "the page did not look again");
  eq(t.text(".fc-confirmmessage"), `${F.TEXT.failConfirm} ${SENTENCE.file_changed}`, "the sentence of the server, after ours");
  eq([t.state().state, t.state().ticked, t.q(REFERENCE).value, t.btn("Confirm").disabled], ["needs_confirmation", false, "form 17 A", true], "not confirmed; the tick is gone because the file is another one; the reference stays; Confirm is off");
  tick(t, TICK);
  await t.press(t.btn("Confirm"));
  eq(world.posts().map((p) => p.body.mark), [oldMark, world.fileMark], "the second try carries the mark of the file as it is now");
  eq([t.state().state, t.text(".fc-confirmmessage")], ["ready", ""], "confirmed, and the old refusal is gone");
  eq(world.violations, [], "no violation");
});

add("tab: a refusal for the reference shows the server's sentence and keeps the ticks; a refusal for the text (it changed) takes them away and shows the new text", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  tick(t, TICK);
  await typeInto(t, REFERENCE, "Maria Muster");                      // no digit: the server's rule
  t.click(t.btn("Confirm"));
  await t.settle();
  eq(t.text(".fc-confirmmessage"), `${F.TEXT.failConfirm} ${SENTENCE.reference_invalid}`, "the sentence of the server");
  eq([t.state().ticked, t.q(REFERENCE).value, t.state().state], [true, "Maria Muster", "needs_confirmation"], "the tick and the text stay: the person fixes the reference");
  await typeInto(t, REFERENCE, "form 17 A");
  world.version = 2;
  world.text = `${CONFIRMATION} (Second version.)`;
  t.click(t.btn("Confirm"));
  await t.settle();
  await until(() => !t.state().inFlight && t.q(".fc-quote").textContent.endsWith("(Second version.)"), 2000, "the page did not look again");
  eq(t.text(".fc-confirmmessage"), `${F.TEXT.failConfirm} ${SENTENCE.confirmation_version}`, "the sentence for the version");
  eq(t.state().ticked, false, "the tick is gone: it was for another text");
  eq(t.q(".fc-quote").textContent, `${CONFIRMATION} (Second version.)`, "and the new text is on the screen, word for word");
});

add("tab: a tick is taken away when the text, the file or the program changes under it with no action of the person (and stays when nothing changed)", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  tick(t, TICK);
  await typeInto(t, REFERENCE, "form 17 A");
  await t.handle.internals.loadStatus();
  eq([t.state().ticked, t.btn("Confirm").disabled], [true, false], "a look at the same status keeps the tick (the positive control)");
  world.version = 2;
  world.text = `${CONFIRMATION} Version two.`;
  await t.handle.internals.loadStatus();
  eq(t.state().ticked, false, "the text changed: the tick is gone");
  eq(t.q(".fc-sr").textContent.trim(), F.TEXT.changedAgain, "and the change was spoken");
  eq(t.q(REFERENCE).value, "form 17 A", "the reference stays");
  tick(t, TICK);
  world.replaceFile();
  await t.handle.internals.loadStatus();
  eq(t.state().ticked, false, "the file was replaced: the tick is gone");
  // a program that changes (its file was swapped: its mark changed)
  const w2 = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B] });
  const t2 = await mountTab(w2);
  await t2.show();
  t2.click(t2.btn("Set up face analysis for this recording"));
  await chooseProgram(t2, ENGINE_A);
  tick(t2, TICK);
  w2.engines[0].mark = "9a8b7c6d5e4f";
  await t2.handle.internals.loadStatus();
  eq(t2.state().ticked, false, "the program changed: the tick is gone");
  tick(t2, TICK);
  w2.engines.push({ ...ENGINES.B, id: "d4e5f607", name: "Third program", mark: "4d5e6f708192" });
  await t2.handle.internals.loadStatus();
  eq(t2.state().ticked, false, "a program was added to the list: the tick is gone too (what it was given for is not what is on the screen)");
});

add("tab: a confirmation that the server voided (the file was replaced) is told plainly in the server's own words, the numbers are gone, and the form is open and empty", async () => {
  const world = makeWorld(await api(), { given: true });
  world.outcome = { state: "done" };
  world.result = clone(RESULT_TABLE);
  world.attached = true;
  const t = await mountTab(world);
  await t.show();
  eq([t.state().state, t.state().resultShown], ["done", true], "first the numbers are there");
  world.replaceFile();                                                // the server notices on contact: the confirmation, the numbers and the lines are deleted, and it says why
  await t.press(t.btn("Look at the folder again"));
  eq([t.state().state, t.state().resultShown, t.state().confirmed], ["needs_confirmation", false, false], "not confirmed, no numbers");
  const note = t.q(".fc-notice");
  check(t.visible(note) && note.textContent === SENTENCE.file_changed, `the server's note is on the screen as it is: ${note.textContent}`);
  eq(note.getAttribute("role"), "note", "a note, not an alarm");
  check(t.state().announced >= 1 && t.q(".fc-sr").textContent.trim() === SENTENCE.file_changed, "and it was spoken");
  check(t.visible(t.q(".fc-formbox")) && !t.visible(t.q(".fc-introbox")), "the form is open without the set-up button (a confirmation existed once)");
  check(!t.visible(t.byText("p", F.TEXT.fileChanged)), "the page's own sentence is not said twice");
  check(!t.visible(t.q(".fc-track")) && !t.visible(t.btn("Download face estimates (CSV)")), "no numbers, no download");
  eq([t.state().ticked, t.q(REFERENCE).value, t.btn("Confirm").disabled], [false, "", true], "nothing ticked, nothing typed");
  await confirmFlow(t);
  check(!t.visible(t.q(".fc-notice")), "after the new confirmation the note is gone");
  eq(t.state().state, "ready", "confirmed");
});

add("tab: a saved confirmation of another folder (the server says `changed`) says that the file or the program is not the one that was confirmed, and the form is open", async () => {
  const world = makeWorld(await api(), { given: true });
  world.foreignRecord();
  const t = await mountTab(world);
  await t.show();
  check(t.visible(t.q(".fc-formbox")) && !t.visible(t.q(".fc-introbox")), "the form is open without the set-up button");
  check(t.visible(t.byText("p", F.TEXT.fileChanged)) && !t.visible(t.q(".fc-notice")), "the page's note, and no note of the server's");
  await confirmFlow(t);
  check(!t.visible(t.byText("p", F.TEXT.fileChanged)), "after the new confirmation the note is gone");
});

add("tab: Withdraw sends {}, takes the confirmation and the numbers away, empties the form, opens it for the next confirmation, and puts the focus on the heading", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: true });
  eq(t.state().resultShown, true, "numbers are on the screen");
  check(t.btn("Withdraw the confirmation and delete the saved numbers") && !t.btn("Withdraw the confirmation and delete the saved numbers").disabled, "Withdraw is there and on");
  t.btn("Withdraw the confirmation and delete the saved numbers").focus();
  await t.press(t.btn("Withdraw the confirmation and delete the saved numbers"));
  eq(world.posts().map((p) => [p.path, p.body]), [[`api/rec/${RID}/face/revoke`, {}]], "one request with {}");
  eq([t.state().state, t.state().confirmed, t.state().resultShown, t.state().canDownload], ["needs_confirmation", false, false, false], "not confirmed, no numbers, no download");
  check(!t.visible(t.q(".fc-track")) && !t.visible(t.btn("Download face estimates (CSV)")) && !t.visible(t.q(".fc-confirmed")), "nothing of the numbers or of the confirmation is left on the screen");
  check(t.visible(t.q(".fc-form")), "the form is open for the next confirmation");
  eq([t.state().ticked, t.q(REFERENCE).value, t.btn("Confirm").disabled], [false, "", true], "empty and off");
  same(document.activeElement, headingOf(t, "Confirmation"), "the focus is on the heading of the confirmation");
  eq(await writesByAnotherPress(t, world), 0, "another press sends nothing");
  eq(t.text(".fc-confirmmessage"), F.TEXT.withdrawn, "the page says that the confirmation was withdrawn AND the saved numbers were deleted (the button said so, and so does the answer)");
  // the lines of this page: the server took them out of its session, this page still lists them until it is loaded again
  eq(world.violations, [], "no violation");
});

add("tab: the numbers that this page has loaded go when the lines are taken out of the session: Withdraw, Delete and a void each ask the page's data for the tracks again, once, and only when lines were in the session", async () => {
  const listen = (t) => { const got = []; t.bus.addEventListener("data:reload", (e) => got.push(e.detail)); return got; };
  const WANT = [{ tracks: true, route: false }];                               // (main.js: the tracks only; a face line that the server no longer holds comes back empty)
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: true });
  const got = listen(t);
  await t.press(t.btn("Withdraw the confirmation and delete the saved numbers"));
  eq(got, WANT, "Withdraw: one reload of the tracks, none of the route");
  await t.handle.internals.loadStatus();
  await t.handle.internals.loadStatus();
  eq(got.length, 1, "later looks at the status add none");
  const w2 = makeWorld(await api());
  const t2 = await doneTab(w2, { attached: true });
  const got2 = listen(t2);
  t2.click(t2.btn("Delete face results and my confirmation"));
  await settleDom();
  await t2.press(t2.btn("Yes, delete them"));
  eq(got2, WANT, "Delete: one reload of the tracks");
  const w3 = makeWorld(await api());
  const t3 = await doneTab(w3, { attached: true });
  const got3 = listen(t3);
  w3.withdrawElsewhere();                                                       // a void or a withdrawal in another window: the server holds no line any more
  await t3.handle.internals.loadStatus();
  eq(got3, WANT, "a status that says the lines are gone: one reload of the tracks");
  const w4 = makeWorld(await api());
  const t4 = await doneTab(w4, { attached: false });
  const got4 = listen(t4);
  await t4.press(t4.btn("Withdraw the confirmation and delete the saved numbers"));
  eq([got4, t4.state().state], [[], "needs_confirmation"], "withdrawing a result that was saved but never put into the session asks for nothing (the page holds no such line)");
  const w6 = makeWorld(await api());
  const t6 = await doneTab(w6, { attached: false });
  const got6 = listen(t6);
  await t6.press(t6.btn("Show saved estimates"));
  eq(got6, [], "putting the lines into the session asks for nothing: the page lists them after it is loaded again");
  await t6.press(t6.btn("Withdraw the confirmation and delete the saved numbers"));
  eq(got6, WANT, "withdrawing lines that were put into the session in this page: one reload of the tracks (the lines came back empty then, which is harmless where the page never loaded them)");
  const w5 = makeWorld(await api());
  const t5 = await doneTab(w5, { attached: true });
  const got5 = listen(t5);
  t5.ctx.bus = null;                                                            // (a page that has no bus: the tab still works)
  await t5.press(t5.btn("Withdraw the confirmation and delete the saved numbers"));
  eq([got5, t5.state().state], [[], "needs_confirmation"], "without a bus nothing is asked and nothing breaks");
  eq([world.violations, w2.violations, w3.violations, w4.violations, w5.violations, w6.violations], [[], [], [], [], [], []], "no violation");
});

add("tab: 'Show them now' gives the button back when the page did not go away (the person answered 'Stay' to a question of the browser): the timer is the tab's own, a second press sends nothing more, and it is cleared with the tab", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: true });
  eq(t.timers.pending().length, 0, "no timer before");
  t.click(t.btn("Show them now (reloads this page)"));
  await settleDom();
  eq([t.reloads.length, t.btn("Show them now (reloads this page)").disabled, t.text(".fc-attachmessage"), t.timers.pending().length], [1, true, F.TEXT.reloading, 1], "the page is loading again: the button is off and one timer waits");
  t.handle.internals.doReload();
  eq([t.reloads.length, t.timers.pending().length], [1, 1], "a second press sends no second reload and sets no second timer");
  eq(t.timers.pending()[0].ms, F.RELOAD_GIVE_UP_MS, "the timer waits this long");
  await t.timers.fire();                                                        // the page is still here
  await settleDom();
  eq([t.btn("Show them now (reloads this page)").disabled, t.text(".fc-attachmessage"), t.timers.pending().length], [false, "", 0], "the button is back, the message is gone, no timer is left");
  t.click(t.btn("Show them now (reloads this page)"));
  await settleDom();
  eq([t.reloads.length, t.timers.pending().length], [2, 1], "and it can be pressed again");
  t.handle.destroy();
  eq(t.timers.pending().length, 0, "the timer goes with the tab");
  eq(world.violations, [], "no violation");
});

// ================================================================= THE TAB: reading (start, progress, stop)

add("tab: Start is on only when the SERVER says so: a confirmation on the screen, a tick box or a local state never turn it on, and the page's own function sends nothing then", async () => {
  const world = makeWorld(await api());
  world.override = (d) => ({ ...d, can: { ...d.can, start: false } });
  const t = await readyTab(world);
  eq(t.state().state, "ready", "confirmed");
  eq([t.btn("Read the numbers").disabled, t.state().canStart], [true, false], "the server says no: off");
  await t.handle.internals.doStart();
  t.click(t.btn("Read the numbers"));
  await settleDom();
  eq(world.posts().length, 0, "nothing is sent");
  world.override = (d) => ({ ...d, can: undefined });
  await t.handle.internals.loadStatus();
  eq([t.btn("Read the numbers").disabled, t.btn("Withdraw the confirmation and delete the saved numbers").disabled, t.btn("Look at the folder again").disabled], [true, true, false], "a status without `can`: every control but looking is off");
  // and not before the confirmation
  const w2 = makeWorld(await api());
  w2.override = (d) => ({ ...d, can: { ...d.can, start: true } });
  const t2 = await mountTab(w2);
  await t2.show();
  check(!t2.visible(t2.q(".fc-section:has(.fc-progress)")), "no reading part before a confirmation");
  await t2.handle.internals.doStart();
  eq(w2.posts().length, 0, "and the function sends nothing before it");
  t2.click(t2.btn("Set up face analysis for this recording"));
  check(t2.text(".fc-formbox").length > 100 && !t2.visible(t2.q(".fc-section:has(.fc-progress)")), "the form is open and the reading still hidden");
});

add("tab: Start sends {}, shows the progress at once, makes one timer, puts the focus on the heading of the reading; the progress route moves the bar and the lines read, and a bar never says 100 % while the job runs", async () => {
  const world = makeWorld(await api());
  const t = await readyTab(world);
  t.btn("Read the numbers").focus();
  t.click(t.btn("Read the numbers"));
  eq(t.state().busy, true, "busy at once");
  await t.settle();
  eq(world.posts().map((p) => [p.path, p.body]), [[`api/rec/${RID}/face/start`, {}]], "one request, with {}");
  eq([t.state().state, t.timers.pending().map((x) => x.ms)], ["running", [1000]], "running, one timer, a second");
  check(t.visible(t.q(".fc-progress")) && t.visible(t.btn("Stop reading")) && !t.visible(t.btn("Read the numbers")), "the bar and Stop are there, Start is gone");
  eq([t.q(".fc-progress").value, t.text(".fc-progressline"), t.text(".fc-rows")], [0, "0 % done.", "0 lines read so far."], "0 % at the start");
  same(document.activeElement, headingOf(t, "Reading the numbers"), "the focus is on the heading of the reading (not on Stop, which a second press would use)");
  eq(await writesByAnotherPress(t, world), 0, "another press sends nothing");
  world.advance(0.456, 1231);
  await t.round();
  eq([t.q(".fc-progress").value, t.text(".fc-progressline"), t.text(".fc-rows")], [45, "45 % done.", "1,231 lines read so far."], "0.456 is 45 % (floor), 1231 is 1,231");
  eq(t.timers.pending().length, 1, "one timer again");
  world.advance(1, 2700);
  await t.round();
  eq([t.q(".fc-progress").value, t.text(".fc-progressline")], [99, "99 % done."], "1.0 while the job still runs is shown as 99 %");
  world.advance(0.5, null);
  await t.round();
  eq(t.text(".fc-rows"), F.TEXT.working, "no number of lines yet: the page says it is working");
  eq(world.violations, [], "no violation");
  // a recording that a program reads
  const w2 = makeWorld(await api(), { kind: "video", engines: [ENGINES.A] });
  const t2 = await readyTab(w2);
  await t2.press(t2.btn("Start the program"));
  eq(t2.state().state, "running", "the program was started");
});

add("tab: the progress is asked for only while the tab is the one on the screen, the page is visible and a job runs: hide, show, hide twice, a hidden page and destroy never leave two timers or a request behind", async () => {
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
  world.held.set(`GET api/rec/${RID}/face/progress`, new Promise((r) => { release = r; }));
  const first = t.timers.fire();                                    // a look that does not come back yet
  await world.arrived(`GET api/rec/${RID}/face/progress`);
  eq(t.timers.pending().length, 0, "while it is on its way no timer waits");
  t.handle.internals.ensurePolling();
  eq(t.timers.pending().length, 0, "and nobody makes one");
  t.handle.onHide();
  release();
  await first;
  await settleDom();
  eq(t.timers.pending().length, 0, "hidden while a look was on its way: nothing is scheduled when it ends");
  world.held.delete(`GET api/rec/${RID}/face/progress`);
  t.handle.onShow();
  await t.settle();
  eq(t.timers.pending().length, 1, "shown again: exactly one");
});

add("tab: when the progress route says that the job is over, the tab looks at the status once, shows the numbers, and stops asking; a job that failed shows the server's sentence and no numbers", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world, 0.5, 1350);
  world.finish();
  const statusBefore = world.count("GET", `api/rec/${RID}/face`);
  await t.round();
  await t.settle();
  eq(world.count("GET", `api/rec/${RID}/face`), statusBefore + 1, "one look at the status");
  eq([t.state().state, t.state().resultShown, t.timers.pending().length], ["done", true, 0], "done, the numbers are there, no timer");
  check(!t.visible(t.q(".fc-progress")) && !t.visible(t.btn("Stop reading")), "no bar, no Stop");
  eq(t.text(".fc-state"), SERVER_STATE_TEXT.done, "the sentence");
  check(t.state().announced >= 1, "the end of the job was spoken");
  const asked = world.calls.length;
  t.handle.internals.ensurePolling();
  await settleDom();
  eq(world.calls.length, asked, "nothing more is asked");
  const w2 = makeWorld(await api());
  const t2 = await runningTab(w2, 0.5, 1350);
  w2.failJob("The program says: it did not like the file");
  await t2.round();
  await t2.settle();
  eq([t2.state().state, t2.text(".fc-state"), t2.text(".fc-says"), t2.timers.pending().length], ["failed", SENTENCE.engine_error, "The program says: it did not like the file", 0], "failed: the server's sentence, and the program's own words (prefixed by the server) apart, no timer");
  check(t2.visible(t2.q(".fc-says")), "the program's words are on the screen");
  check(!t2.visible(t2.q(".fc-progress")) && !t2.state().resultShown && t2.qa(".fc-track").filter((x) => t2.visible(x)).length === 0, "no bar and no numbers");
  check(!t2.btn("Start again").disabled, "and it can be started again (the server says so)");
});

add("tab: Stop sends {}, says \"Stopping ...\" at once and keeps saying it while the server's job is stopping, polls until the server says it is over, and then shows nothing of the job; the focus goes to the heading", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world, 0.4, 1080);
  let release;
  world.held.set(`POST api/rec/${RID}/face/cancel`, new Promise((r) => { release = r; }));
  t.btn("Stop reading").focus();
  t.click(t.btn("Stop reading"));
  await world.arrived(`POST api/rec/${RID}/face/cancel`);
  eq([t.btn("Stopping ...").getAttribute("aria-disabled"), t.text(".fc-progressline"), t.state().cancelling, document.activeElement === t.btn("Stopping ...")], ["true", "Stopping ...", true, true], "at once, while the answer is on its way; the button keeps the focus");
  t.click(t.btn("Stopping ..."));
  release();
  await t.settle();
  eq(world.posts().filter((p) => p.path.endsWith("/cancel")), [{ m: "POST", path: `api/rec/${RID}/face/cancel`, body: {} }], "one request");
  eq([t.state().state, t.state().cancelling, t.btn("Stopping ...").getAttribute("aria-disabled")], ["running", false, "true"], "the server's job is stopping: the page says so by the server's word");
  await t.handle.internals.doCancel();
  eq(world.posts().filter((p) => p.path.endsWith("/cancel")).length, 1, "pressing it again sends nothing");
  world.override = (d) => ({ ...d, can: { ...d.can, cancel: true } });                       // even when the server forgets to say that it is stopping already
  await t.handle.internals.loadStatus();
  await t.handle.internals.doCancel();
  eq(world.posts().filter((p) => p.path.endsWith("/cancel")).length, 1, "the page's own word (job.stopping) keeps it from asking twice");
  world.override = null;
  eq(t.timers.pending().length, 1, "and keeps asking");
  await t.round();
  eq(world.count("GET", `api/rec/${RID}/face/progress`), 1, "one look");
  eq(t.text(".fc-progressline"), "Stopping ...", "still stopping (the server has not said that it is over)");
  world.endCancelled();
  await t.round();
  await t.settle();
  eq([t.state().state, t.timers.pending().length, t.text(".fc-state")], ["cancelled", 0, SERVER_STATE_TEXT.cancelled], "over: the server's sentence, no timer");
  check(!t.visible(t.q(".fc-progress")) && !t.visible(t.btn("Stop reading")) && t.text(".fc-runmessage") === "", "no bar, no Stop, no message about the job");
  check(!t.btn("Start again").disabled, "it can be started again");
  same(document.activeElement, headingOf(t, "Reading the numbers"), "the focus went to the heading when Stop was gone (not to Start again, which a second press would use)");
  eq(await writesByAnotherPress(t, world), 0, "a second press of Enter or Space on what has the focus now starts nothing");
});

add("tab: a refused start (the confirmation was withdrawn in another window) shows the server's sentence where the person can see it, looks again, and the form is there to confirm again", async () => {
  const world = makeWorld(await api());
  const t = await readyTab(world);
  world.withdrawElsewhere();                                         // withdrawn elsewhere: the page still thinks it is confirmed
  t.click(t.btn("Read the numbers"));
  await t.settle();
  await until(() => !t.state().inFlight && t.state().state === "needs_confirmation", 2000, "the page did not look again");
  eq(t.text(".fc-confirmmessage"), `${F.TEXT.failStart} ${SENTENCE.not_confirmed}`, "the sentence, in the part that is on the screen now");
  eq(t.state().confirmed, false, "now the page knows it is not confirmed");
  check(t.visible(t.q(".fc-form")) && t.visible(t.q(".fc-formbox")), "the form is open, ready to confirm again");
  await confirmFlow(t);
  eq([t.state().state, t.text(".fc-confirmmessage"), t.text(".fc-runmessage")], ["ready", "", ""], "confirmed again, and the old sentence is gone, here and under the reading");
  eq(world.violations, [], "no violation");
});

// ================================================================= THE TAB: the result, the eight points, and where the lines go

add("tab: the result is NUMBERS ONLY, worked out by the server: the stamp, for every line its unit, scale and counts, the eight points beside them, a flag for the names; no picture, no sound, no media element", async () => {
  const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A] });
  const t = await doneTab(world, { attached: true });
  eq(t.state().state, "done", "done");
  eq(t.qa(".fc-section:has(.fc-tracks) > dl.fc-facts dd").map((d) => d.textContent),
    ["Made by the program Test program 1.2, licence: MIT (permissive, declared by whoever set it up).", "450", "0.2 seconds", "0:01:30", "2,700", "2,520"], "stamp (the program, its licence, 'declared by whoever set it up'), steps (90 s / 0.2 s = 450), one number every 0.2 seconds, 0:01:30, lines read, lines with a usable face");
  eq(t.text(".fc-state"), SERVER_STATE_TEXT.done, "the sentence");
  const cards = t.qa(".fc-track");
  eq(cards.map((c) => c.dataset.track), ["face_au12_r_est", "face_au12_c_est", "face_usable_est"], "the lines, in the order of the server");
  eq(cards.map((c) => c.querySelector("h5").textContent), SERIES.map((s) => s.label), "their names say 'estimated'");
  const facts = (c) => [...c.querySelectorAll("dt")].map((dt, i) => [dt.textContent, c.querySelectorAll("dd")[i].textContent]);
  eq(facts(cards[0]), [["Unit", "estimated strength (scale 0 to 5)"], ["Scale", "0 to 5"], ["Steps with a number", "420"], ["Steps without a number", "30"], ["Lowest", "0"], ["Average", "1.234"], ["Highest", "4.5"]],
    "the first line: its own unit and scale; 450 - 420 = 30 steps without a number");
  eq(facts(cards[1]).slice(0, 2), [["Unit", "estimated presence (share of frames from 0 to 1)"], ["Scale", "0 to 1"]], "a presence line keeps its own scale and unit");
  eq(facts(cards[2]).slice(2, 4), [["Steps with a number", "450"], ["Steps without a number", "0"]], "the share of usable lines has a number in every step");
  eq(cards.map((c) => c.querySelector("p").textContent), SERIES.map((s) => s.description), "the descriptions of the server (hedged)");
  eq(t.text(".fc-tracks + .fc-hint"), NOTES.facs_review, "the flag that the names of the action units have to be checked by a person");
  eq(t.qa(".fc-section:has(.fc-tracks) .fc-servernotes p").map((p) => p.textContent), RESULT_PROGRAM.notes, "the notes of the server");
  const cav = t.qa(".fc-section:has(.fc-tracks) .fc-cav .fc-cavitem");
  eq(cav.map((c) => c.textContent), CAVEATS.map((c) => c.text), "the eight points are beside the numbers, in the server's words");
  check(cav.every((c) => t.visible(c) && c.getBoundingClientRect().height > 8), "and on the screen");
  eq(t.qa(".fc-cav").filter((c) => t.visible(c)).length, 1, "once on the screen (the confirmed part does not repeat them)");
  eq(t.qa("details, summary, [aria-expanded], .fc-cav button").length, 0, "nothing folds them");
  eq(t.qa("img, video, audio, canvas, svg, picture, iframe, object, embed, source, track, a[href], [src]").length, 0, "no picture, no video, no sound, no canvas, no link");
  eq(t.qa("progress").filter((p) => t.visible(p)).length, 0, "no bar once it is over");
  // a table
  const w2 = makeWorld(await api());
  const t2 = await doneTab(w2);
  eq(t2.qa(".fc-section:has(.fc-tracks) > dl.fc-facts dd")[0].textContent, F.TEXT.tableMade, "a table: GazeWake does not know which program made it");
  // the names are not flagged any more when the server says they were reviewed
  w2.notes.facs_review = null;
  await t2.handle.internals.loadStatus();
  check(!t2.visible(t2.q(".fc-tracks + .fc-hint")), "reviewed: no flag");
  w2.override = (d) => { const o = { ...d, notes: { ...d.notes } }; delete o.notes.facs_review; return o; };
  await t2.handle.internals.loadStatus();
  eq(t2.text(".fc-tracks + .fc-hint"), F.TEXT.facsFallback, "not said: the page keeps its own flag");
});

add("tab: without the eight points no numbers are shown and nothing can be confirmed, and the page says why; with them again everything is back", async () => {
  const a = await api();
  const world = makeWorld(a);
  const t = await doneTab(world, { attached: true });
  eq(t.qa(".fc-track").filter((x) => t.visible(x)).length, 3, "(the positive control: three lines)");
  world.caveats = world.caveats.slice(0, 7);
  await t.handle.internals.loadStatus();
  eq([t.state().resultShown, t.qa(".fc-track").filter((x) => t.visible(x)).length, t.visible(t.btn("Download face estimates (CSV)"))], [false, 0, false], "seven of the eight: no numbers, no download");
  check(t.visible(t.byText("p", F.TEXT.noCaveats)), "the page says that the points did not come");
  check(t.visible(t.btn("Delete face results and my confirmation")), "the person can still delete");
  world.caveats = clone(CAVEATS);
  await t.handle.internals.loadStatus();
  eq([t.state().resultShown, t.qa(".fc-track").filter((x) => t.visible(x)).length, t.visible(t.byText("p", F.TEXT.noCaveats))], [true, 3, false], "all eight: the numbers and no note");
  // before a confirmation
  const w2 = makeWorld(a);
  w2.caveats = [];
  const t2 = await mountTab(w2);
  await t2.show();
  t2.click(t2.btn("Set up face analysis for this recording"));
  tick(t2, TICK);
  await typeInto(t2, REFERENCE, "form 17 A");
  eq([t2.btn("Confirm").disabled, t2.q(TICK).disabled, t2.text("#" + t2.btn("Confirm").getAttribute("aria-describedby"))], [true, true, F.TEXT.noCaveats], "ticked and filled in, but Confirm is off and says why");
  check(t2.visible(t2.byText("p", F.TEXT.noCaveats)), "and the note is under the state");
  await t2.handle.internals.doConfirm();
  eq(w2.posts().length, 0, "nothing is sent");
  // without the confirmation text, or without the note that GazeWake cannot check what was confirmed
  for (const [name, change] of [["text", (d) => ({ ...d, confirmation: { ...d.confirmation, text: "" } })], ["version", (d) => ({ ...d, confirmation: { ...d.confirmation, version: null } })],
    ["cannot_check", (d) => ({ ...d, notes: { ...d.notes, cannot_check: "" } })]]) {
    const w3 = makeWorld(a);
    w3.override = change;
    const t3 = await mountTab(w3);
    await t3.show();
    t3.click(t3.btn("Set up face analysis for this recording"));
    tick(t3, TICK);
    await typeInto(t3, REFERENCE, "form 17 A");
    eq([t3.btn("Confirm").disabled, t3.text("#" + t3.btn("Confirm").getAttribute("aria-describedby"))], [true, F.TEXT.noText], `without the ${name}: Confirm is off and says why`);
    cleanup();
  }
});

add("tab: numbers are shown only for a confirmed file: a result that comes without a confirmation, while a job runs or with a state that has no usable file is not shown, whatever the server sends", async () => {
  const a = await api();
  const withResult = (d) => ({ ...d, result: { ...clone(RESULT_TABLE), attached: true } });
  const none = (t) => [t.state().resultShown, t.qa(".fc-track").filter((x) => t.visible(x)).length, t.visible(t.q(".fc-section:has(.fc-tracks)")), t.qa("button").some((b) => t.visible(b) && /Download face estimates/.test(b.textContent))];
  const w1 = makeWorld(a);
  w1.override = withResult;                                          // nothing is confirmed, the server sends numbers anyway
  const t1 = await mountTab(w1);
  await t1.show();
  eq([t1.state().state, ...none(t1)], ["needs_confirmation", false, 0, false, false], "not confirmed: no numbers, no download");
  const w2 = makeWorld(a);
  w2.given = true;
  w2.job = { fraction: 0.2, rows: 5, stopping: false };
  w2.override = withResult;
  const t2 = await mountTab(w2);
  await t2.show();
  eq([t2.state().state, ...none(t2)], ["running", false, 0, false, false], "while a job runs: no numbers");
  const w3 = makeWorld(a, { fileState: "no_file" });
  w3.given = true;
  w3.override = withResult;
  const t3 = await mountTab(w3);
  await t3.show();
  eq([t3.state().state, ...none(t3)], ["no_file", false, 0, false, false], "no usable file: no numbers");
  const w4 = makeWorld(a);
  w4.given = true;
  w4.override = (d) => ({ ...withResult(d), can: { ...d.can, download: false, attach: false } });
  const t4 = await mountTab(w4);
  await t4.show();
  eq([t4.state().state, t4.state().resultShown, t4.state().canDownload, t4.state().canAttach], ["ready", true, false, false], "confirmed with numbers: shown, but the download is off when the server says so");
});

add("tab: where the lines go: saved numbers are put into the session with one press (Show saved estimates), the page says they appear after a reload, unticked, and are shifted in the Alignment tab; Show them now reloads the page once", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: false });
  eq(t.text(".fc-lines > p.fc-p"), F.TEXT.linesSaved, "the numbers are saved but not in the session");
  check(t.visible(t.btn("Show saved estimates")) && !t.btn("Show saved estimates").disabled, "Show saved estimates is there");
  check(!t.visible(t.btn("Show them now (reloads this page)")) && !t.visible(t.btn("Open the Alignment tab")), "the reload and the Alignment button are not");
  eq(t.text(".fc-lines").includes("not ticked at first") && t.text(".fc-lines").includes("Alignment tab") && t.text(".fc-lines").includes("Face camera (estimated)"), true, "the page says: unticked, in the list under that name, shifted in the Alignment tab");
  t.btn("Show saved estimates").focus();
  t.click(t.btn("Show saved estimates"));
  t.click(t.btn("Show saved estimates"));
  await t.settle();
  eq(world.posts().map((p) => [p.path, p.body]), [[`api/rec/${RID}/face/attach`, {}]], "one request with {} (a second click while it was on its way did nothing)");
  eq(t.text(".fc-lines > p.fc-p"), F.TEXT.linesReload, "attached: the lines come into the list when the page is loaded again");
  eq(t.text(".fc-attachmessage"), F.TEXT.attachedNote, "and a message says so");
  same(document.activeElement, headingOf(t, "Result"), "the focus is on the heading of the result");
  eq(await writesByAnotherPress(t, world), 0, "another press sends nothing");
  check(!t.visible(t.btn("Show saved estimates")) && t.visible(t.btn("Show them now (reloads this page)")) && t.visible(t.btn("Open the Alignment tab")), "the reload and the Alignment button are there now");
  t.click(t.btn("Open the Alignment tab"));
  eq(t.ctx.opened, ["alignment"], "the Alignment button opens that tab");
  t.btn("Show them now (reloads this page)").focus();
  t.click(t.btn("Show them now (reloads this page)"));
  t.click(t.btn("Show them now (reloads this page)"));
  t.handle.internals.doReload();
  await settleDom();
  eq(t.reloads.length, 1, "one reload for three presses");
  eq([t.btn("Show them now (reloads this page)").disabled, t.text(".fc-attachmessage")], [true, F.TEXT.reloading], "the button is off and the page says it is loading again");
  eq(world.violations, [], "no violation");
});

add("tab: numbers saved by an earlier run (the program was started again; the file is confirmed, nothing was read in this run) are shown as saved, and one press puts them into the session", async () => {
  const world = makeWorld(await api());
  world.given = true;
  world.reference = "form 17 A";
  world.result = clone(RESULT_TABLE);
  world.attached = false;
  const t = await mountTab(world);
  await t.show();
  eq([t.state().state, t.state().resultShown, t.state().canAttach], ["ready", true, true], "confirmed, numbers saved, not in the session");
  eq(t.qa(".fc-track").map((c) => c.dataset.track), SERIES.map((x) => x.id), "the lines are shown");
  eq(t.text(".fc-lines > p.fc-p"), F.TEXT.linesSaved, "and the page says that they are saved but not in the session");
  check(t.visible(t.btn("Show saved estimates")) && t.visible(t.btn("Read the numbers")), "Show saved estimates and Read the numbers are both there");
  await t.press(t.btn("Show saved estimates"));
  eq([t.state().canAttach, t.text(".fc-lines > p.fc-p")], [false, F.TEXT.linesReload], "attached: the lines come after the page is loaded again");
  // a refusal: the confirmation was withdrawn in another window
  const w2 = makeWorld(await api());
  w2.given = true;
  w2.result = clone(RESULT_TABLE);
  const t2 = await mountTab(w2);
  await t2.show();
  w2.withdrawElsewhere();
  t2.click(t2.btn("Show saved estimates"));
  await t2.settle();
  await until(() => !t2.state().inFlight && t2.state().state === "needs_confirmation", 2000, "the page did not look again");
  check(t2.visible(t2.q(".fc-form")) && !t2.state().resultShown, "the numbers are gone from the screen and the form is there");
  eq(t2.text(".fc-confirmmessage"), `${F.TEXT.failAttach} ${SENTENCE.not_confirmed}`, "and the sentence of the server is where the person can see it");
  eq(w2.violations, [], "no violation");
});

add("tab: the lines that this page lists already (the signal list holds them) need no reload; lines of other sources do not count; some of them are not all", async () => {
  const listed = (ids) => ids.map((id) => ({ id, group: "Face camera (estimated)", label: id, restricted: true }));
  const world = makeWorld(await api());
  const all = listed(SERIES.map((s) => s.id));
  const t = await doneTab(world, { attached: true, tracks: all });
  eq(t.text(".fc-lines > p.fc-p"), F.TEXT.linesListed, "all three are in the list");
  check(!t.visible(t.btn("Show them now (reloads this page)")) && t.visible(t.btn("Open the Alignment tab")), "no reload; the Alignment button is there");
  cleanup();
  const w2 = makeWorld(await api());
  const t2 = await doneTab(w2, { attached: true, tracks: [...listed(["face_au12_r_est", "face_au12_c_est"]), { id: "pupil_left", group: "Eye" }] });
  eq(t2.text(".fc-lines > p.fc-p"), F.TEXT.linesReload, "two of three: the page offers the reload");
  check(t2.visible(t2.btn("Show them now (reloads this page)")), "the reload is there");
  cleanup();
  // lines in the list that the server no longer holds (deleted, withdrawn): the page says so and offers the reload
  const w3 = makeWorld(await api());
  const t3 = await mountTab(w3, { tracks: all });
  await t3.show();
  check(t3.visible(t3.q(".fc-stale")) && t3.text(".fc-stale").includes(F.TEXT.staleLines), "lines that the server does not hold: the page says they stay empty until the page is loaded again");
  t3.click(t3.btn("Reload this page"));
  t3.click(t3.btn("Reload this page"));
  await settleDom();
  eq(t3.reloads.length, 1, "one reload");
  cleanup();
  const w4 = makeWorld(await api());
  const t4 = await mountTab(w4, { tracks: [{ id: "pupil_left", group: "Eye" }] });
  await t4.show();
  check(!t4.visible(t4.q(".fc-stale")), "a signal list without face lines: no note");
  const w5 = makeWorld(await api());
  const t5 = await doneTab(w5, { attached: true, tracks: all });
  check(!t5.visible(t5.q(".fc-stale")), "lines that the server holds: no note");
});

add("tab: the Alignment button is only there when the drawer can open that tab", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: true, analysis: false });
  check(!t.visible(t.btn("Open the Alignment tab")), "no drawer, no button");
  eq(world.violations, [], "no violation");
});

add("tab: the numbers file: one request with no query, the bytes of the server go to the browser as face_estimates.csv, once for a double click, and the focus stays", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: true });
  const got = catchDownloads();
  t.btn("Download face estimates (CSV)").focus();
  t.click(t.btn("Download face estimates (CSV)"));
  t.click(t.btn("Download face estimates (CSV)"));
  eq(t.text(".fc-downloadmessage"), F.TEXT.preparing, "at once: preparing");
  await t.settle();
  eq(world.calls.filter((c) => c.m === "BIN").map((c) => c.path), [`api/rec/${RID}/export/face.csv`], "one request, no query");
  eq(got.clicks.map((c) => c.download), ["face_estimates.csv"], "the browser was handed one file under that name");
  const bytes = new Uint8Array(await got.blobs[0].arrayBuffer());
  eq([bytes[0], bytes[1], bytes[2], bytes.length, got.blobs[0].type], [0xef, 0xbb, 0xbf, world.bytes.length, "text/csv"], "the bytes are the server's, byte for byte (the byte order mark is still there)");
  eq(t.text(".fc-downloadmessage"), F.TEXT.handed, "and the page says so");
  same(document.activeElement, t.btn("Download face estimates (CSV)"), "the focus stays on the button");
  eq(world.violations, [], "no violation");
});

add("tab: a numbers file that cannot be made (no numbers any more, an empty answer, a page that is out of date) says so in the server's words, hands nothing over, and leaves the button usable", async () => {
  const a = await api();
  const world = makeWorld(a);
  const t = await doneTab(world, { attached: true });
  const got = catchDownloads();
  world.failNext.set(`BIN api/rec/${RID}/export/face.csv`, { n: 1, err: new a.ApiError(SENTENCE.no_result, 409, { error: SENTENCE.no_result, code: "no_result" }) });
  await t.press(t.btn("Download face estimates (CSV)"));
  eq(t.text(".fc-downloadmessage"), `${F.TEXT.failDownload} ${SENTENCE.no_result}`, "the sentence of the server");
  eq([got.clicks.length, got.blobs.length, t.btn("Download face estimates (CSV)").disabled], [0, 0, false], "nothing handed over; the button is usable");
  const keep = world.bytes;
  world.bytes = new Uint8Array(0);
  await t.press(t.btn("Download face estimates (CSV)"));
  eq([t.text(".fc-downloadmessage"), got.clicks.length], [`${F.TEXT.failDownload} ${F.TEXT.emptyFile}`, 0], "an empty file is not handed over");
  world.bytes = keep;
  world.failNext.set(`BIN api/rec/${RID}/export/face.csv`, { n: 1, err: new a.ApiError("x", 404) });
  await t.press(t.btn("Download face estimates (CSV)"));
  eq([t.text(".fc-status"), t.state().stale], [a.STALE_TEXT, true], "a page that is out of date: the sentence is at the top and every control is off");
  check(t.qa("button, input").filter((b) => t.visible(b)).length === 0 || t.qa("button, input").filter((b) => t.visible(b)).every((b) => b.disabled), "no control is on");
});

// ================================================================= THE TAB: delete

add("tab: Delete asks first: the question takes the focus (not Yes), Keep and Escape put everything back with nothing sent, Yes sends {confirm: true} once, and the focus goes to the heading of the file", async () => {
  const world = makeWorld(await api());
  const t = await doneTab(world, { attached: true });
  const opener = () => t.btn("Delete face results and my confirmation");
  opener().focus();
  t.click(opener());
  await settleDom();
  const ask = headingOf(t, "Delete the face results?");
  check(t.visible(ask) && t.visible(t.btn("Yes, delete them")) && t.visible(t.btn("Keep them")) && !t.visible(opener()), "the question is there, with both answers, and the opener is gone");
  same(document.activeElement, ask, "the focus is on the question, not on Yes");
  check(t.text(".fc-ask").includes("It does not touch the face file or the scene video."), "what is deleted and what is not");
  eq(world.posts().length, 0, "nothing sent yet");
  eq(await writesByAnotherPress(t, world), 0, "another press of Enter or Space deletes nothing");
  t.click(t.btn("Keep them"));
  await settleDom();
  check(!t.visible(ask) && t.visible(opener()), "Keep: the question is gone and the opener is back");
  same(document.activeElement, opener(), "the focus is on the opener again");
  eq(world.posts().length, 0, "nothing was sent");
  t.click(opener());
  await settleDom();
  ask.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await settleDom();
  check(!t.visible(ask) && t.visible(opener()), "Escape closes the question");
  same(document.activeElement, opener(), "and the focus goes back");
  eq(world.posts().length, 0, "nothing was sent");
  t.click(opener());
  await settleDom();
  t.btn("Yes, delete them").focus();
  t.click(t.btn("Yes, delete them"));
  t.click(t.btn("Yes, delete them"));
  await t.settle();
  eq(world.posts().map((p) => [p.path, p.body]), [[`api/rec/${RID}/face/forget`, { confirm: true }]], "one request with {confirm: true}");
  eq([t.state().state, t.state().resultShown, t.state().forgetAsk, t.state().confirmed], ["needs_confirmation", false, false, false], "back at the start: no numbers, no confirmation, no question");
  check(!t.visible(t.q(".fc-track")) && !t.visible(t.btn("Download face estimates (CSV)")), "no numbers on the screen");
  same(document.activeElement, headingOf(t, "The face file"), "the focus is on the heading of the file");
  eq(t.text(".fc-forgetmessage"), F.TEXT.forgotten, "and the page says that it is deleted");
  eq(await writesByAnotherPress(t, world), 0, "another press sends nothing");
  check(t.visible(t.btn("Set up face analysis for this recording")), "the start of the page is there again");
  t.click(t.btn("Set up face analysis for this recording"));
  await settleDom();
  eq(t.text(".fc-forgetmessage"), "", "the message about the deletion goes when something new begins");
  eq(world.violations, [], "no violation");
});

add("tab: Delete while a job runs is allowed (the server cancels it): the polling stops and nothing of the job is left; the question closes by itself when there is nothing to delete", async () => {
  const world = makeWorld(await api());
  const t = await runningTab(world, 0.3, 810);
  eq(t.timers.pending().length, 1, "polling");
  t.click(t.btn("Delete face results and my confirmation"));
  await settleDom();
  await t.press(t.btn("Yes, delete them"));
  eq(world.posts().map((p) => p.body), [{ confirm: true }], "one request");
  eq([t.state().state, t.timers.pending().length, t.visible(t.q(".fc-progress"))], ["needs_confirmation", 0, false], "no job, no timer, no bar");
  const asked = world.calls.length;
  await settleDom();
  eq(world.calls.length, asked, "nothing more is asked");
  // the question is open, the server's answer to a look says there is nothing to delete any more
  const w2 = makeWorld(await api());
  const t2 = await doneTab(w2, { attached: true });
  t2.click(t2.btn("Delete face results and my confirmation"));
  await settleDom();
  eq(t2.state().forgetAsk, true, "the question is open");
  w2.withdrawElsewhere();
  await t2.handle.internals.loadStatus();
  eq([t2.state().forgetAsk, t2.visible(t2.q(".fc-ask"))], [false, false], "closed by itself");
  const t3 = await doneTab(makeWorld(await api()), { attached: true });
  t3.world.override = (d) => ({ ...d, can: { ...d.can, forget: false } });
  await t3.handle.internals.loadStatus();
  check(!t3.visible(t3.btn("Delete face results and my confirmation")), "the server does not offer a deletion: no button");
});

add("tab: a failed deletion says so in the server's words and the question closes; a forgotten result does not come back from an old answer that arrives later", async () => {
  const a = await api();
  const world = makeWorld(a);
  const t = await doneTab(world, { attached: true });
  world.failNext.set(`POST api/rec/${RID}/face/forget`, { n: 1, err: new a.ApiError("The results could not be removed because the disk says no.", 409, { error: "The results could not be removed because the disk says no.", code: "x" }) });
  t.click(t.btn("Delete face results and my confirmation"));
  await settleDom();
  await t.press(t.btn("Yes, delete them"));
  eq(t.text(".fc-forgetmessage"), `${F.TEXT.failForget} The results could not be removed because the disk says no.`, "the sentence");
  eq([t.state().forgetAsk, t.state().resultShown], [false, true], "the question is closed and the numbers are still there");
  // the late answer
  world.failNext.clear();
  let release;
  world.held.set(`GET api/rec/${RID}/face`, new Promise((r) => { release = r; }));
  const old = t.handle.internals.loadStatus();                      // an old look: the server answered it while the numbers were there, the answer is late
  await world.arrived(`GET api/rec/${RID}/face`);
  world.held.delete(`GET api/rec/${RID}/face`);
  t.click(t.btn("Delete face results and my confirmation"));
  await settleDom();
  t.click(t.btn("Yes, delete them"));
  await until(() => !t.state().busy && world.count("POST", `api/rec/${RID}/face/forget`) === 2, 3000, "the numbers were not deleted");
  eq(t.state().resultShown, false, "deleted");
  release();
  await old;
  await t.settle();
  eq([t.state().resultShown, t.state().state], [false, "needs_confirmation"], "the old answer, which arrived after the newer one, did not bring the numbers back");
});

add("tab: an old answer that arrives after a newer one never replaces it (a look that was on its way while a write was answered)", async () => {
  const world = makeWorld(await api());
  const t = await readyTab(world);
  let release;
  world.held.set(`GET api/rec/${RID}/face`, new Promise((r) => { release = r; }));
  const old = t.handle.internals.loadStatus();                      // asked while the file was "ready": the answer says "ready" and comes late
  await world.arrived(`GET api/rec/${RID}/face`);
  world.held.delete(`GET api/rec/${RID}/face`);
  t.click(t.btn("Read the numbers"));
  await until(() => !t.state().busy && t.state().state === "running", 3000, "the reading did not start");
  release();
  await old;
  await settleDom();
  eq(t.state().state, "running", "the late answer of the older question did not undo it");
  eq(t.timers.pending().length, 1, "and the tab keeps asking for the progress");
});

// ================================================================= THE TAB: failures of the server and of the network

add("tab: an answer that cannot be read leaves every control off and says so; a good answer after it brings the tab back", async () => {
  for (const bad of [{ state: "mystery" }, "ready", [], null, 42]) {
    const world = makeWorld(await api());
    world.override = () => bad;
    const t = await mountTab(world);
    await t.ready();
    check(t.text(".fc-status") === F.TEXT.unreadable, `the sentence for ${JSON.stringify(bad)}: ${t.text(".fc-status")}`);
    eq(t.qa("button, input").filter((b) => t.visible(b)).map((b) => b.textContent.trim() || b.type), ["Try again"], "only Try again");
    eq([t.state().state, t.state().canConfirm, t.state().canStart, t.state().canDownload, t.state().canForget], [null, false, false, false, false], "every control off");
    world.override = null;
    t.click(t.btn("Try again"));
    await t.settle();
    eq([t.state().state, t.text(".fc-status")], ["needs_confirmation", "Ready."], "a good answer brings the tab back");
    cleanup();
  }
  // an answer that was good, then rubbish: the numbers and the controls go
  const w2 = makeWorld(await api());
  const t2 = await doneTab(w2, { attached: true });
  eq(t2.state().resultShown, true, "(numbers)");
  w2.override = () => ({ state: "mystery" });
  await t2.handle.internals.loadStatus();
  eq([t2.state().resultShown, t2.state().canDownload, t2.visible(t2.btn("Download face estimates (CSV)")), t2.qa(".fc-track").filter((x) => t2.visible(x)).length], [false, false, false, 0], "the numbers and every control are gone");
});

add("tab: a page that the server no longer knows (404 or 403) says what to do, goes off, and asks nothing more", async () => {
  const a = await api();
  for (const status of [404, 403]) {
    const world = makeWorld(a);
    world.given = true;
    world.job = { fraction: 0.3, rows: 100, stopping: false };
    const t = await mountTab(world);
    await t.show();
    eq(t.timers.pending().length, 1, "polling");
    world.failNext.set(`GET api/rec/${RID}/face/progress`, { n: 1, err: new a.ApiError("GazeWake could not find the face analysis. This GazeWake window was closed or restarted, so this page is out of date. Close this tab and open GazeWake again.", status) });
    await t.round();
    check(t.text(".fc-status") === a.STALE_TEXT, `the sentence: ${t.text(".fc-status")}`);
    eq([t.state().stale, t.timers.pending().length], [true, 0], "off, no timer");
    check(t.qa("button, input").filter((b) => t.visible(b)).length === 0, "no control");
    const asked = world.calls.length;
    t.handle.onShow();
    t.handle.onHide();
    t.handle.onShow();
    await settleDom();
    check(world.calls.length <= asked + 2, "no polling after it (a look when the tab is shown is the most)");
    cleanup();
  }
});

add("tab: a network failure while a job runs says so, keeps the last numbers it had, asks again later and later (up to 5 s), says \"has not answered\" after three, and recovers by itself", async () => {
  const a = await api();
  const world = makeWorld(a);
  world.given = true;
  world.job = { fraction: 0.3, rows: 810, stopping: false };
  const t = await mountTab(world);
  await t.show();
  world.failNext.set(`GET api/rec/${RID}/face/progress`, { n: 4, err: new a.ApiError("GazeWake did not answer while loading the face analysis. Check that the GazeWake window is still open, then reload this page.") });
  await t.round();
  eq(t.text(".fc-status"), F.TEXT.pollFailed, "once");
  eq(t.q(".fc-progress").value, 30, "the bar keeps what it knew (30 %)");
  await t.round();
  await t.round();
  eq(t.text(".fc-status"), F.TEXT.pollGone, "three in a row");
  await t.round();
  eq(t.timers.delays.slice(1), [2000, 4000, 5000, 5000], "the waits: a second at first, then doubling, never above 5 s (failures 1, 2, 3 and 4)");
  world.advance(0.6, 1620);
  await t.round();
  eq([t.q(".fc-progress").value, t.text(".fc-status"), t.state().failures], [60, "Ready.", 0], "it recovers by itself and says nothing of the trouble any more");
  eq(t.timers.pending().length, 1, "one timer");
  eq(t.timers.delays[t.timers.delays.length - 1], 1000, "a second again");
});

add("tab: a first look that fails says so with Try again, and Try again looks once more", async () => {
  const a = await api();
  const world = makeWorld(a);
  world.failNext.set(`GET api/rec/${RID}/face`, { n: 1, err: new a.ApiError("GazeWake did not answer while loading the face analysis. Check that the GazeWake window is still open, then reload this page.") });
  const t = await mountTab(world);
  await t.ready();
  check(t.text(".fc-status").startsWith("The face add-on could not be loaded. GazeWake did not answer"), `the sentence: ${t.text(".fc-status")}`);
  check(t.visible(t.btn("Try again")), "Try again is there");
  t.click(t.btn("Try again"));
  await t.settle();
  eq([t.state().state, t.text(".fc-status"), t.visible(t.btn("Try again"))], ["needs_confirmation", "Ready.", false], "it worked the second time");
});

// ================================================================= THE TAB: what it never does

const KNOWN_TAGS = new Set(["DIV", "P", "BUTTON", "INPUT", "LABEL", "SPAN", "STRONG", "BR", "H3", "H4", "H5", "OL", "LI", "DL", "DT", "DD", "ARTICLE", "SECTION", "BLOCKQUOTE", "PROGRESS"]);

add("tab: hostile words from the server and from a program are text, never markup: no element is made, nothing runs, nothing is wider than the box, and the text is cut", async () => {
  delete window.__pwned;
  const evil = "<img src=x onerror=window.__pwned=1><script>window.__pwned=2</script><b id=pwned>bold</b>";
  const a = await api();
  const world = makeWorld(a, { kind: "video", engines: [{ ...ENGINES.A, name: evil, version: evil, licence: evil }, { ...ENGINES.B, name: evil, licence: evil }, { ...ENGINES.C, name: evil, why_not: evil }], text: `${evil} ${"long ".repeat(2000)}` });
  world.override = (d) => ({
    ...d, text: evil, problem: { code: "x", text: evil }, notice: { code: "x", text: evil }, notes: Object.fromEntries(Object.entries(d.notes).map(([k, v]) => [k, `${evil} ${v}`])),
    files: [{ ...d.files[0], usable: false, why_not: evil }, { ...d.files[0] }], caveats: d.caveats.map((c) => ({ ...c, text: `${evil} ${c.text}` })),
    confirmation: { ...d.confirmation, licence_statement: evil, reference_hint: evil },
  });
  const t = await mountTab(world, { noCollect: true });
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  await chooseProgram(t, ENGINE_B);
  await settleDom();
  eq(t.qa("img, script, b, iframe, svg, style, object, embed").length, 0, "no element was made from the words");
  check(t.qa("*").every((e) => KNOWN_TAGS.has(e.tagName)), `an element that the page does not make: ${[...new Set(t.qa("*").map((e) => e.tagName))].filter((x) => !KNOWN_TAGS.has(x)).join(", ")}`);
  check(t.qa("*").every((e) => ![...e.attributes].some((x) => /^on/i.test(x.name)) && !e.hasAttribute("src") && !e.hasAttribute("href") && !e.hasAttribute("style")), "no attribute that runs, loads or paints");
  eq(window.__pwned, undefined, "nothing ran");
  check(t.host.textContent.includes("<img src=x onerror=window.__pwned=1>"), "the words are on the screen as words");
  check(t.qa(".fc-engine .fc-pickword").some((s) => s.textContent.startsWith("<img src=x onerror=window.__pwned=1><script>window.__pwned=2</script><b id=pwned>bold</b>".slice(0, 80))), "a program's name is cut at 80 characters and is words");
  check(t.text(".fc-quote").length <= 4000, `the confirmation text is cut at 4,000 characters: ${t.text(".fc-quote").length}`);
  check(t.q(".fc-root").scrollWidth <= t.q(".fc-root").clientWidth + 1, `nothing is wider than the box (${t.q(".fc-root").scrollWidth} in ${t.q(".fc-root").clientWidth})`);
  cleanup();
  // the numbers: a stamp, names, units, descriptions and notes that are markup; a reference that is markup
  const w2 = makeWorld(a, { kind: "video", engines: [ENGINES.A] });
  w2.given = true;
  w2.reference = evil;
  w2.outcome = { state: "done" };
  w2.result = { ...clone(RESULT_PROGRAM), stamp: evil, notes: [evil], series: SERIES.map((s) => ({ ...s, label: evil, unit: evil, description: evil })) };
  const t2 = await mountTab(w2, { noCollect: true });
  await t2.show();
  eq(t2.qa("img, script, b, iframe, svg, style").length, 0, "the numbers: no element from the words");
  check(t2.qa("*").every((e) => KNOWN_TAGS.has(e.tagName)), "the numbers: only elements that the page makes");
  eq(window.__pwned, undefined, "nothing ran");
  check(t2.host.textContent.includes("<img src=x onerror=window.__pwned=1>"), "the numbers: the words are on the screen as words");
  check(t2.qa(".fc-confirmed .fc-hint").some((p) => p.textContent.startsWith("Written down in: <img")), "the reference is words too (cut at 80 characters)");
  cleanup();
  // the words of a program that failed
  const w3 = makeWorld(a, { kind: "video", engines: [ENGINES.A] });
  w3.given = true;
  w3.reference = "form 17 A";
  w3.outcome = { state: "failed", code: "engine_error", text: SENTENCE.engine_error, says: `The program says: ${evil} ${"long ".repeat(200)}` };      // (the server prefixes and cuts the words of a program; the page cuts again)
  const t3 = await mountTab(w3, { noCollect: true });
  await t3.show();
  eq(t3.qa("img, script, b, iframe, svg, style").length, 0, "a failed job: no element from the program's words");
  eq(window.__pwned, undefined, "nothing ran");
  check(t3.text(".fc-says").startsWith("The program says: <img src=x"), `a program's words are shown as words, behind the server's prefix: ${t3.text(".fc-says")}`);
  check(t3.text(".fc-says").length <= 400, `and cut at 400 characters: ${t3.text(".fc-says").length}`);
  eq(t3.text(".fc-state"), SENTENCE.engine_error, "the state line keeps the server's own fixed sentence");
  cleanup();
  // lone surrogates, control characters and enormous numbers
  const w4 = makeWorld(a);
  w4.given = true;
  w4.outcome = { state: "done" };
  w4.result = clone(RESULT_TABLE);
  w4.override = (d) => ({ ...d, text: "𐀀 \ud800 x\u0000y ‮", result: d.result && { ...d.result, rows: 1e400, series: d.result.series.map((s) => ({ ...s, min: 1e308 * 10, mean: NaN, max: -1e400 })) } });
  const t4 = await mountTab(w4);
  await t4.show();
  eq(t4.state().state, "done", "still a tab");
  eq(t4.state().problem, "", "no problem");
  eq(t4.qa(".fc-track dd").filter((d) => d.textContent === "no number").length >= 9, true, "numbers that are not numbers are 'no number'");
});

add("tab: nothing is stored in the browser, no request leaves the page but through its api, and no picture, video or sound is asked for, over a whole walk through the tab", async () => {
  const writes = [];
  const set = Storage.prototype.setItem, remove = Storage.prototype.removeItem, clear = Storage.prototype.clear;
  Storage.prototype.setItem = function (...args) { writes.push(["set", args[0]]); return set.apply(this, args); };
  Storage.prototype.removeItem = function (...args) { writes.push(["remove", args[0]]); return remove.apply(this, args); };
  Storage.prototype.clear = function () { writes.push(["clear"]); return clear.call(this); };
  const opened = [];
  const idbOpen = IDBFactory.prototype.open;
  IDBFactory.prototype.open = function (...args) { opened.push(args[0]); return idbOpen.apply(this, args); };
  live.push(() => { Storage.prototype.setItem = set; Storage.prototype.removeItem = remove; Storage.prototype.clear = clear; IDBFactory.prototype.open = idbOpen; });
  const resources = () => performance.getEntriesByType("resource").filter((e) => ["fetch", "xmlhttprequest", "beacon", "audio", "video", "media", "img", "image"].includes(e.initiatorType)).length;
  const before = resources();
  const got = catchDownloads();
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  await confirmFlow(t);
  await t.press(t.btn("Read the numbers"));
  world.advance(0.5, 1350);
  await t.round();
  world.finish(false);
  await t.round();
  await t.settle();
  await t.press(t.btn("Show saved estimates"));
  await t.press(t.btn("Download face estimates (CSV)"));
  await t.press(t.btn("Withdraw the confirmation and delete the saved numbers"));
  await confirmFlow(t, "form 18 B");
  t.click(t.btn("Delete face results and my confirmation"));
  await settleDom();
  await t.press(t.btn("Yes, delete them"));
  await settleDom();
  eq(writes, [], "nothing written to the browser's storage");
  eq(opened, [], "no database opened");
  eq(resources(), before, "no request of its own (the fake api is the only way out)");
  eq(world.violations, [], "no request that the server does not have");
  eq([...new Set(world.calls.map((c) => c.path.replace(`api/rec/${RID}/face`, "R").replace(`api/rec/${RID}/export/face.csv`, "csv")))].sort(), ["R", "R/attach", "R/confirm", "R/forget", "R/progress", "R/revoke", "R/start", "csv"], "the routes the tab used");
  eq(t.qa("audio, video, canvas, img, source, picture, svg, iframe").length, 0, "no picture, no video, no sound, no canvas");
  eq(got.blobs.length, 1, "one file, the numbers");
  eq(world.confirms.map((c) => c.reference), ["form 17 A", "form 18 B"], "the reference went to the server with each confirmation and nowhere else");
  check(!world.calls.some((c) => c.m === "GET" && /form 1[78]/.test(c.path)), "and in no address");
});

// ================================================================= THE TAB: focus, keys, names

add("tab: what the person typed and where the focus is survive a status that arrives (a poll, a look, a re-render): the reference text, the caret, the focus, the tick", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
  tick(t, TICK);
  await typeInto(t, REFERENCE, "F-1 2345");
  t.q(REFERENCE).focus();
  t.q(REFERENCE).setSelectionRange(1, 3);
  for (let i = 0; i < 3; i++) await t.handle.internals.loadStatus();
  eq([t.q(REFERENCE).value, document.activeElement === t.q(REFERENCE), t.q(REFERENCE).selectionStart, t.q(REFERENCE).selectionEnd, t.q(TICK).checked], ["F-1 2345", true, 1, 3, true], "the field kept its text, its focus and its selection, and the tick stays");
  const nodes = t.qa("button, input");
  await t.handle.internals.loadStatus();
  check(t.qa("button, input").every((n, i) => n === nodes[i]) && t.qa("button, input").length === nodes.length, "the controls are the same nodes after a status");
  // the programs: the focus on a radio button survives a look
  const w2 = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B] });
  const t2 = await mountTab(w2);
  await t2.show();
  t2.click(t2.btn("Set up face analysis for this recording"));
  await chooseProgram(t2, ENGINE_A);
  t2.qa(".fc-radio").find((r) => r.value === ENGINE_A).focus();
  await t2.handle.internals.loadStatus();
  eq([document.activeElement && document.activeElement.value, t2.state().choice], [ENGINE_A, ENGINE_A], "the choice and its focus survive a look");
});

add("tab: every control has a name, a place in the reading order and no tab index above 0; every id is one; every description and label points at something; the live regions exist", async () => {
  const check1 = (t, what) => {
    for (const c of t.qa("button, input").filter((x) => t.visible(x))) {
      const label = c.getAttribute("aria-label") || (c.labels && c.labels.length ? c.labels[0].textContent : "") || c.textContent;
      check(label.trim().length > 2, `${what}: a control without a name: ${c.outerHTML.slice(0, 80)}`);
      check(c.tabIndex <= 0, `${what}: a tab index above 0: ${c.outerHTML.slice(0, 80)}`);
    }
    check(t.qa("input").filter((x) => t.visible(x)).every((i) => i.labels && i.labels.length === 1), `${what}: every field has exactly one label`);
    const ids = t.qa("[id]").map((e) => e.id);
    eq(ids.length, new Set(ids).size, `${what}: ids are unique`);
    for (const e of t.qa("[aria-describedby], [aria-labelledby]")) for (const id of (e.getAttribute("aria-describedby") || e.getAttribute("aria-labelledby")).split(" ")) check(document.getElementById(id), `${what}: a pointer to nothing: ${id}`);
    check(t.qa("[role=status][aria-live=polite]").length >= 7, `${what}: the live regions: ${t.qa("[role=status][aria-live=polite]").length}`);
    check(t.qa("h3").length >= 6 && t.qa("h3").every((h) => h.tabIndex === -1), `${what}: the headings are places for the focus to go, not stops`);
    check(t.qa("section[aria-labelledby]").length >= 6, `${what}: the parts are named regions`);
    eq(t.q(".fc-root").getAttribute("aria-label"), "Face analysis, experimental", `${what}: the tab is named`);
    check(t.qa("progress").every((p) => p.getAttribute("aria-label")), `${what}: the bar has a name`);
    check(t.qa("[tabindex]").every((e) => e.tabIndex === -1), `${what}: nothing but headings was given a tab index`);
  };
  const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B] });
  const t = await doneTab(world, { attached: true });
  t.click(t.btn("Delete face results and my confirmation"));
  await settleDom();
  check1(t, "done, with the question open");
  eq(t.q(".fc-ask").getAttribute("role"), "group", "the question is a named group");
  cleanup();
  const w2 = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B] });
  const t2 = await mountTab(w2);
  await t2.show();
  t2.click(t2.btn("Set up face analysis for this recording"));
  check1(t2, "the form with a choice of programs");
  eq(t2.q("[role=radiogroup]").getAttribute("aria-labelledby") !== null && !!document.getElementById(t2.q("[role=radiogroup]").getAttribute("aria-labelledby")), true, "the choice of programs is a named group");
  cleanup();
  const w3 = makeWorld(await api());
  w3.given = true;
  w3.job = { fraction: 0.5, rows: 10, stopping: false };
  const t3 = await mountTab(w3);
  await t3.show();
  check1(t3, "running");
});

add("tab: a key typed in a field does not reach the player or the drawer, Space and Enter and Escape do", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  t.click(t.btn("Set up face analysis for this recording"));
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
  press(t.btn("Look at the folder again"), "m");
  eq(heard, [" ", "m"], "a tick box and a button leave their keys to the page (M opens the drawer, Space ticks)");
  // the arrow keys move a choice of programs; they are not the player's
  const w2 = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B] });
  const t2 = await mountTab(w2);
  await t2.show();
  t2.click(t2.btn("Set up face analysis for this recording"));
  heard.length = 0;
  press(t2.q(".fc-radio"), "ArrowDown");
  press(t2.q(".fc-radio"), "m");
  eq(heard, ["m"], "an arrow key in the choice of programs stays there; M does not");
});

// ================================================================= THE TAB: layout and style

add("css: the style sheet has its rules for dark and forced colours, uses the page's colour names only, and nothing in it can fold, shrink or hide the eight points", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  const sheet = await until(() => [...document.styleSheets].find((s) => s.href === F.STYLE_URL && s.cssRules.length > 10), 3000, "the style sheet of the tab was not loaded");
  const all = [];
  const walk = (rules, media) => { for (const r of rules) { if (r.cssRules && r.type === CSSRule.MEDIA_RULE) walk(r.cssRules, `${media} ${r.conditionText}`); else if (r.style) all.push({ selector: r.selectorText, media, style: r.style }); } };
  walk([...sheet.cssRules], "");
  const medias = new Set(all.map((x) => x.media.trim()).filter(Boolean));
  check([...medias].some((m) => /forced-colors:\s*active/.test(m)), `a rule for forced colours (${[...medias].join(" | ")})`);
  check([...medias].some((m) => /prefers-color-scheme:\s*dark/.test(m)), "a rule for dark colours");
  const colours = all.flatMap((x) => [...x.style].filter((p) => /color|background|border|outline/.test(p)).map((p) => [x.selector, p, x.style.getPropertyValue(p)]));
  const own = colours.filter(([, , v]) => /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i.test(v));
  eq(own.slice(0, 3), [], "no colour of its own: only the names of app.css and the system colours of forced mode");
  const cav = all.filter((x) => /fc-cav/.test(x.selector));
  check(cav.length >= 3, `rules for the eight points: ${cav.length}`);
  for (const x of cav) {
    for (const p of ["display", "visibility", "overflow", "overflow-y", "max-height", "height", "opacity", "clip", "clip-path", "position"]) {
      const v = x.style.getPropertyValue(p);
      check(!(v === "none" || v === "hidden" || v === "collapse" || (p === "opacity" && v !== "" && Number(v) < 1) || ["max-height", "height", "clip", "clip-path"].includes(p) && v !== "" || (p === "overflow" && v === "auto") || v === "absolute"), `${x.selector} { ${p}: ${v} } could hide or fold the eight points`);
    }
  }
  check(all.some((x) => /fc-btn:disabled/.test(x.selector) && x.style.getPropertyValue("border-style") === "dashed"), "a button that is off is dashed (not only grey)");
  check(all.some((x) => /focus-visible/.test(x.selector) && /outline/.test(x.style.cssText)), "a visible focus ring");
});

add("tab: layout: in a drawer of a small laptop window (393 px) nothing is wider than its box, in every state, the banner and the state line stay at the top; and eleven tabs in the real drawer fit on at most three lines", async () => {
  const a = await api();
  const states = [
    ["no file", (w) => { w.fileState = "no_file"; }],
    ["a table that waits", () => {}],
    ["the form", () => {}, async (t) => { t.click(t.btn("Set up face analysis for this recording")); await settleDom(); }],
    ["two programs", (w) => { w.kind = "video"; w.engines = [ENGINES.A, ENGINES.B, ENGINES.C]; }, async (t) => { t.click(t.btn("Set up face analysis for this recording")); await settleDom(); await chooseProgram(t, ENGINE_B); }],
    ["running", (w) => { w.given = true; w.job = { fraction: 0.42, rows: 1134, stopping: false }; }],
    ["done", (w) => { w.given = true; w.outcome = { state: "done" }; w.result = clone(RESULT_PROGRAM); w.kind = "video"; w.engines = [ENGINES.A]; }],
    ["done, with the question", (w) => { w.given = true; w.outcome = { state: "done" }; w.result = clone(RESULT_TABLE); }, async (t) => { t.click(t.btn("Delete face results and my confirmation")); await settleDom(); }],
  ];
  for (const [name, setup, after] of states) {
    const world = makeWorld(a);
    setup(world);
    const t = await mountTab(world, { width: 393 });
    await t.show();
    if (after) await after(t);
    const root = t.q(".fc-root");
    check(root.scrollWidth <= root.clientWidth + 1, `${name}: the tab is ${root.scrollWidth} px wide in a box of ${root.clientWidth}`);
    const wide = t.qa("*").filter((e) => e.getBoundingClientRect().right > t.host.getBoundingClientRect().right + 1 && getComputedStyle(e).position !== "absolute");
    eq(wide.map((e) => `${e.tagName}.${e.className}`).slice(0, 3), [], `${name}: nothing reaches out of the box`);
    eq(getComputedStyle(t.q(".fc-statusbox")).position, "sticky", `${name}: the state line and the banner are sticky`);
    const small = t.qa("button, input").filter((e) => t.visible(e)).map((e) => (e.type === "checkbox" || e.type === "radio" ? e.labels[0] : e).getBoundingClientRect()).filter((r) => r.height < 24 - 1);          // (the target of a tick box is its label)
    eq(small.length, 0, `${name}: every control is at least 24 px high`);
    const cav = t.qa(".fc-cavitem").filter((e) => t.visible(e));
    check(cav.every((e) => e.getBoundingClientRect().height > 8 && e.getBoundingClientRect().right <= t.host.getBoundingClientRect().right + 1), `${name}: the eight points are whole`);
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

// The sentences of the page, word for word (gazewake/web/js/face.js TEXT). Every sentence is written out here, so that a change of one of them (a claim turned round, a word dropped) is a failure of THIS
// file and has to be made on purpose and looked at: what the page says about what is read, kept, sent and uploaded is not left to a test that compares a sentence with itself. The ones that take a
// number are written for the sample numbers of PINNED_CALLS.
const PINNED = {
  unavailable: "The face add-on is not switched on in this GazeWake, so this tab does nothing.",
  noRecording: "This page cannot tell which recording it belongs to, so this tab does nothing.",
  banner: "Experimental, not validated on real recordings. Every number here is an estimate of facial movement.",
  lead: "Turns a table of numbers about a separate recording of one person's face into lines that estimate how the face may be moving, with one value of each kind for every 0.2 seconds. Another program makes the numbers. GazeWake reads them, and can start such a program if the person who set up GazeWake has installed one.",
  limit: "The lines say nothing about what a person thinks or is like. GazeWake never gives the scene video to a program here. GazeWake itself uploads nothing, and the numbers stay on this PC until you download them. A program that someone installed for GazeWake is a separate program that GazeWake cannot control (see Program, below).",
  loading: "Loading ...",
  ready: "Ready.",
  tryAgain: "Try again",
  pollFailed: "The progress could not be read just now. GazeWake tries again by itself.",
  pollGone: "GazeWake has not answered for a while. Check that the GazeWake window is still open.",
  unreadable: "GazeWake sent something this page cannot read, so nothing can be done here. Reload this page; if it happens again, restart GazeWake.",
  fileTitle: "The face file",
  emptyHelp: "GazeWake reads a face file only from a folder called face_camera, next to the recording's zip file, and only after you have confirmed it. It never uses the scene video.",
  ownerHelp: "Whoever set up GazeWake can put a table of numbers (a CSV file written by another program) into that folder, or install a program for GazeWake to start. Then press the button below.",
  checkAgain: "Look at the folder again",
  filesTitle: "In the folder",
  fileUsable: "Can be used.",
  noDate: "date not known",
  factFile: "File",
  factKind: "Kind",
  factSize: "Size",
  factDate: "Last changed",
  kindTable: "A table of numbers written by another program",
  kindVideo: "A recording that a program has to read",
  programTitle: "Program",
  programHelp: "This recording is read by a separate program. Choose one. GazeWake starts it, gives it only this file, and cannot control what else it does.",
  programNone: "No program that GazeWake can use was found.",
  tableNote: "This is a table of numbers. GazeWake reads it and starts no program.",
  confirmTitle: "Confirmation",
  introIs: "What this is: lines that estimate how a face may be moving, for example how strongly a lip corner may be pulled, made from a separate recording of one person's face.",
  introIsNot: "What this is not: it does not tell what a person experiences, thinks or is like, it does not tell who a person is, and it does not use the scene video.",
  setUp: "Set up face analysis for this recording",
  setUpHint: "Nothing is read until you have confirmed the text that follows.",
  setUpNoProgram: "This recording has to be read by a program, and GazeWake found none that it can use, so there is nothing to confirm yet.",
  confirmLead: "GazeWake does not analyse the face file until the person at this PC has confirmed the text below. Before that it only looks at the size, the date and ten small pieces of the file, to tell it from other files. The text comes from GazeWake. The confirmation is saved on this PC together with the results until you delete them.",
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
  withdraw: "Withdraw the confirmation and delete the saved numbers",
  withdrawNote: "Withdrawing stops a running job and deletes the saved numbers and the confirmation from this PC. Nothing is kept: to read the file again you confirm again and the reading starts from the beginning. GazeWake takes the face lines out of its session at once, this page empties them now, and it drops them from its signal list when it is loaded again.",
  withdrawn: "The confirmation was withdrawn and the saved numbers were deleted.",
  cavTitle: "Keep in mind",
  cavLead: "These eight points belong with the numbers. They cannot be closed.",
  runTitle: "Reading the numbers",
  runHelp: "Reads the table, or lets the chosen program work, and turns the numbers into lines with one value for every 0.2 seconds. A long file takes a while. You can stop it at any time.",
  startTable: "Read the numbers",
  startProgram: "Start the program",
  startAgain: "Start again",
  startAgainNote: "Starting again replaces the numbers shown here. Download them first if you need them.",
  needConfirm: "Confirm first. Until then GazeWake does not analyse the face file.",
  progressLabel: "Progress of the reading",
  working: "Working out how far this has come ...",
  cancel: "Stop reading",
  stopping: "Stopping ...",
  resultTitle: "Result",
  resultLead: "Numbers only, worked out from the whole file. They are estimates of facial movement, each line with its own scale.",
  madeBy: "Made by",
  tableMade: "A table of numbers that another program wrote. GazeWake does not know which program.",
  factSteps: "Steps",
  factStep: "One number every",
  factLength: "Length",
  factRows: "Lines read",
  factUsable: "Lines with a usable face",
  tracksTitle: "The lines that were made",
  trackUnit: "Unit",
  trackScale: "Scale",
  trackWith: "Steps with a number",
  trackWithout: "Steps without a number",
  trackLow: "Lowest",
  trackMean: "Average",
  trackHigh: "Highest",
  noNumber: "no number",
  facsFallback: "The names of the action units were entered from memory of the Facial Action Coding System. A person who knows that system has to check them against the manual before anyone relies on them.",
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
  downloadTitle: "Numbers file",
  downloadLead: "A table with the estimates of every line, the program that made them and a short caution on every row. The times are shifted as in the Alignment tab. It holds numbers about a person's face recording: move it to your protected project folder and delete the download.",
  download: "Download face estimates (CSV)",
  preparing: "Preparing the file ...",
  handed: "The file was handed to your browser. Look in its download folder.",
  emptyFile: "GazeWake sent an empty file, so nothing was saved.",
  deleteTitle: "Delete",
  forget: "Delete face results and my confirmation",
  forgetTitle: "Delete the face results?",
  forgetText: "This deletes the saved numbers and your confirmation from this PC and takes the face lines out of GazeWake's session. It does not touch the face file or the scene video. A time shift that you saved for the face camera in the Alignment tab stays in the shifts file of this recording (it is a number about time, not face data); it is used again if face numbers are attached again.",
  forgetYes: "Yes, delete them",
  forgetNo: "Keep them",
  forgotten: "The face results and your confirmation were deleted. This page empties the face lines now and drops them from its signal list when it is loaded again.",
  failConfirm: "The confirmation was not accepted.",
  failRevoke: "The confirmation could not be withdrawn.",
  failStart: "Nothing was started.",
  failCancel: "The reading could not be stopped.",
  failAttach: "The lines could not be put into the session.",
  failForget: "The results could not be deleted.",
  failDownload: "The file could not be made.",
};
const PINNED_CALLS = {
  loadFailed: ["GazeWake did not answer."],
  fileLine: [1,"47.1 KB","2026-11-16"],
  fileNotUsable: ["It is a copy."],
  programLine: ["Test program","1.2"],
  programLicence: ["MIT","permissive"],
  programNot: ["No licence."],
  confirmedOn: ["2026-11-17"],
  confirmedRef: ["form 17 A"],
  progressLine: [45],
  rowsLine: [1231],
  stepsLine: [450],
  fileName: [1],
  secondsLine: [0.2],
  scaleLine: ["0","5"],
};
const PINNED_OUT = {
  loadFailed: "The face add-on could not be loaded. GazeWake did not answer.",
  fileLine: "Face file 1: 47.1 KB, last changed 2026-11-16",
  fileNotUsable: "Not used. It is a copy.",
  fileName: "Face file 1",
  programLine: "Test program 1.2",
  programLicence: "Licence: MIT (permissive, declared by whoever set it up)",
  programNot: "Not usable. No licence.",
  confirmedOn: "Confirmed on 2026-11-17.",
  confirmedRef: "Written down in: form 17 A",
  progressLine: "45 % done.",
  rowsLine: "1,231 lines read so far.",
  stepsLine: "450",
  secondsLine: "0.2 seconds",
  scaleLine: "0 to 5",
};

add("wording: every sentence of the page is the one that was looked at (they are written out above, word for word), and the page has no other", () => {
  const own = Object.entries(F.TEXT).filter(([, v]) => typeof v === "string");
  const diff = (got, want) => [...new Set([...Object.keys(got), ...Object.keys(want)])].filter((k) => got[k] !== want[k]).map((k) => `${k}: "${String(got[k]).slice(0, 70)}" instead of "${String(want[k]).slice(0, 70)}"`);
  eq(diff(Object.fromEntries(own), PINNED), [], "sentences of the page that are not the ones that were looked at");
  const withNumbers = Object.fromEntries(Object.entries(F.TEXT).filter(([, v]) => typeof v === "function").map(([k, f]) => [k, f(...PINNED_CALLS[k])]));
  eq(diff(withNumbers, PINNED_OUT), [], "sentences with numbers that are not the ones that were looked at");
  eq(diff(F.STATE_FALLBACK, SERVER_STATE_TEXT), [], "the page's words for the states are the server's (gazewake/face.py STATE_TEXT)");
  eq(Object.keys(F.TEXT).length, Object.keys(PINNED).length + Object.keys(PINNED_OUT).length, "the page has no sentence that is not pinned");
  eq(F.CAVEAT_IDS, CAVEATS.map((c) => c.id), "the page knows the eight points by the ids of gazewake/face.py CAVEAT_IDS");
  eq(F.STATES, Object.keys(SERVER_STATE_TEXT), "and the ten states of gazewake/face.py STATES");
  eq(F.LICENCE_CLASSES, ["permissive", "copyleft", "research-only", "commercial", "unknown"], "and the five classes of licence (gazewake/face.py LICENCE_CLASSES)");
});

add("tab: a state that the server sends no sentence for is told in the words of gazewake/face.py STATE_TEXT, in every one of the ten states", async () => {
  const a = await api();
  const setups = {
    no_file: (w) => { w.fileState = "no_file"; }, several_files: (w) => { w.fileState = "several_files"; }, refused: (w) => { w.fileState = "refused"; }, unreadable: (w) => { w.fileState = "unreadable"; },
    needs_confirmation: () => {}, ready: (w) => { w.given = true; }, running: (w) => { w.given = true; w.job = { fraction: 0.5, rows: 5, stopping: false }; }, done: (w) => { w.given = true; w.finish(); },
    failed: (w) => { w.given = true; w.failJob(""); }, cancelled: (w) => { w.given = true; w.endCancelled(); },
  };
  eq(Object.keys(setups), [...F.STATES], "a setup for every state");
  for (const [st, setup] of Object.entries(setups)) {
    const world = makeWorld(a);
    setup(world);
    world.override = (d) => ({ ...d, text: "" });
    const t = await mountTab(world);
    await t.show();
    eq([t.state().state, t.text(".fc-state")], [st, SERVER_STATE_TEXT[st]], `the words for ${st}`);
    cleanup();
  }
});

add("wording: the lint of this page finds what it must (words of feeling, state of mind, identity, character, looks, truth, claims, the word for what GazeWake cannot check) and passes what it must (client, families ...), both ways", () => {
  const bad = ["emotion", "Emotional state", "emotions", "feelings", "how the person felt", "feel", "mood", "MoodScore", "stressed out", "stress_level", "HRVStress", "nervous", "anxious", "happy", "angry", "sad", "AngerScore",
    "fear of heights", "arousal", "a lie detector", "lying", "truthful", "depression", "diagnosis", "identity", "face recognition", "recognised", "Recognition rate", "identify the person", "identification of faces",
    "biometric", "lookalike", "personality", "an introvert", "friendly face", "sentiment score", "trustworthy", "honest", "charisma", "shy", "dominant", "hostile", "polite", "valence", "empathy", "enthusiasm",
    "attractive", "beautiful", "handsome", "ugly", "the truth", "untrue", "gender", "a male face", "female", "ethnicity", "race", "nationality", "sex", "a calm face", "relaxed", "tense", "surprised",
    "confusion", "disgust", "contempt", "tired", "pleasant", "unpleasant", "exactly right", "an accurate estimate", "perfectly clear", "guaranteed", "verified", "validated", "certified", "calibrated",
    ["con", "sent"].join(""), ["Con", "sent given"].join(""), ["with ", "con", "sent"].join("")];
  const good = ["client", "believe", "families", "applies", "relies on it", "reliable", "lies outside the recording", "seamstress", "demotion", "intensity", "tensor", "sexton", "identical", "racecourse",
    "traces", "gendarme", "malevolent", "Estimated strength (scale 0 to 5)", "AU12 lip corner puller (estimated strength)", "AU16 lower lip depressor", "The program estimated these numbers from video.",
    "face_au12_r_est [estimated strength (scale 0 to 5)]", "Gaps are not filled in.", "The recording may also contain other people's faces.", "shyness", "enjoy", "unidentical", "a consensus about it", "Not validated on real recordings.",
    "Experimental, not validated on real recordings."];
  for (const s of bad) check(wordsIn([s], []).length > 0, `the lint missed: ${s}`);
  for (const s of good) eq(wordsIn([s]), [], `the lint refused: ${s}`);
  eq(wordsIn([CAVEAT_SENTENCE]), [], "the one sentence of the server's text is cut out");
  check(wordsIn([`${CAVEAT_SENTENCE} The person was happy and the face was calm.`]).length >= 2, "a sentence that is let through does not excuse the words around it");
  check(THAT_WORD.test(["con", "sent given"].join("")) && THAT_WORD.test(["Con", "sent"].join("")) && !THAT_WORD.test("a consensus about it"), "the test of the one word finds it, in any case, and leaves other words alone");
  // the hedge: a sentence that interprets needs a hedge word
  eq(unhedged(["This means the person is tense."]).length, 1, "'means' without a hedge is found");
  eq(unhedged(["This may mean something, because the face moves."]).length, 0, "with 'may' it passes");
  eq(unhedged(["The numbers are estimated and the cause is not known."]).length, 0, "'estimated' hedges");
  eq(unhedged(["The numbers are estimates and the cause is not known."]).length, 1, "'estimates' is not the word 'estimate': a whole word, as in tests/contract.py");
  eq(unhedged(["A plain sentence about a folder."]).length, 0, "a sentence that does not interpret needs no hedge");
});

add("wording: every sentence of the page's own (TEXT with sample numbers, the states, the fallbacks) passes the lint, names no path, is plain ASCII, and has the hedge that its claims need", () => {
  const strings = [];
  for (const [k, v] of Object.entries(F.TEXT)) strings.push(typeof v === "string" ? v : v(...PINNED_CALLS[k]));
  strings.push(...Object.values(F.STATE_FALLBACK));
  check(strings.length >= 120 && strings.every((s) => typeof s === "string" && s.length >= 1), `${strings.length} sentences, every one a text`);
  eq(wordsIn(strings), [], "words that must not appear in a sentence of the page");
  eq(unhedged(strings), [], "sentences that interpret without a hedge");
  eq(strings.filter((s) => LEAK.test(s)), [], "a path or an identifier in a sentence of the page");
  eq(strings.filter((s) => !/^[\x20-\x7e]*$/.test(s)), [], "a character that is not plain ASCII");
  check(F.TEXT.banner.includes("not validated on real recordings") && F.TEXT.banner.includes("estimate"), "the banner says it is experimental and the numbers are estimates");
  check(F.TEXT.confirmLead.includes("saved on this PC") && F.TEXT.confirmLead.includes("does not analyse the face file") && F.TEXT.confirmLead.includes("ten small pieces"), "the page says that the confirmation is kept, that nothing is analysed before it, and what is looked at");
  check(F.TEXT.limit.includes("GazeWake itself uploads nothing") && F.TEXT.limit.includes("cannot control") && !F.TEXT.limit.includes("Nothing is uploaded"), "the page does not promise more than GazeWake itself can keep: a program is another program");
  check(F.TEXT.withdraw.includes("delete the saved numbers") && F.TEXT.withdrawNote.includes("deletes the saved numbers") && F.TEXT.withdrawn.includes("deleted"), "withdrawing says that it deletes");
  check(F.TEXT.referenceHelp.includes("saves this on this PC") && F.TEXT.referenceHelp.includes("never a name"), "the page says that the reference is kept (this tab sends it), and what it must not be");
  check(F.TEXT.limit.includes("never gives the scene video to a program"), "the scene video is never given to a program");
  check(F.TEXT.programLicence("L", "c").includes("declared by whoever set it up"), "the licence class is shown as declared by whoever set it up");
  check(F.TEXT.cavLead.includes("cannot be closed"), "the eight points cannot be closed");
  check(F.TEXT.linesNote.includes("not ticked at first") && F.TEXT.linesListed.includes("Face camera (estimated)") && F.TEXT.alignNote.includes("Alignment tab"), "unticked, under that name, shifted in the Alignment tab");
  check(F.TEXT.linesReload.includes("loaded again"), "the page says that the lines come after the page is loaded again");
  check(!strings.some((s) => THAT_WORD.test(s)), "the word for what GazeWake cannot check is nowhere");
  const box = document.createElement("div");
  document.body.append(box);
  live.push(() => box.remove());
  for (const s of strings) { const p = document.createElement("p"); p.textContent = s; box.append(p); }
  const list = collect(box);
  check(list.length >= 100, "the sentences that no case shows were in the sweep too");
});

add("scene helpers: the tab can be opened in the states that the drivers look at", async () => {
  for (const name of Object.keys(scenes)) check(typeof scenes[name] === "function", `the scene ${name}`);
  eq(Object.keys(scenes).sort(), ["done", "empty", "form", "needs", "program", "ready", "running"], "the scenes");
});

add("wording: no word of feeling, state of mind, identity, character, looks or truth, no claim about the numbers, no path and not the word for what GazeWake cannot check in anything the tab showed in all the cases before this one", async () => {
  const list = collectedTexts().map((x) => x.text);
  check(list.length > 150, `only ${list.length} different texts were collected - the cases before this one did not show enough`);
  eq(wordsIn(list), [], "words that must not appear");
  eq(unhedged(list), [], "sentences that interpret without a hedge");
  eq(list.filter((x) => LEAK.test(x)).slice(0, 3), [], "texts that look like a path or an identifier");
  eq(list.filter((x) => THAT_WORD.test(x)), [], "the word for what GazeWake cannot check");
  const all = list.join(" ");
  for (const needle of [F.TEXT.banner, F.TEXT.referenceLabel, F.TEXT.referenceHelp, F.TEXT.tickLabel, F.TEXT.fileChanged, F.TEXT.cavTitle, F.TEXT.cavLead, F.TEXT.setUp, F.TEXT.withdraw, F.TEXT.startTable, F.TEXT.startProgram, F.TEXT.cancel,
    F.TEXT.stopping, F.TEXT.attach, F.TEXT.reload, F.TEXT.download, F.TEXT.forget, F.TEXT.forgetTitle, F.TEXT.forgetYes, F.TEXT.forgotten, F.TEXT.checkAgain, F.TEXT.linesNote, F.TEXT.linesListed, F.TEXT.linesReload, F.TEXT.alignNote,
    F.TEXT.linesSaved, F.TEXT.tableNote, F.TEXT.programNone, F.TEXT.ownerHelp, F.TEXT.noCaveats, F.TEXT.noText, F.TEXT.staleLines, F.TEXT.introIs, F.TEXT.introIsNot, F.TEXT.resultLead, F.TEXT.tableMade, F.TEXT.facsFallback,
    F.TEXT.emptyHelp, F.TEXT.pollFailed, F.TEXT.unreadable, F.TEXT.working, "declared by whoever set it up",
    NOTES.cannot_check, NOTES.fingerprint, NOTES.scene_limit, NOTES.engine_limit, NOTES.no_engine, NOTES.facs_review, CONFIRMATION, ...CAVEATS.map((c) => c.text)]) {
    check(all.includes(needle), `the tab never showed: ${needle.slice(0, 100)}`);
  }
  return `${list.length} texts scanned`;
});

/** The fake world, for a driver that wants the documents of the fake (a Python test can hold them against the server's contract: gazewake/face.py and tests/contract_face.py). */
export const fake = { makeWorld, ENGINES, SERIES, CAVEATS, NOTES, CONFIRMATION, LICENCE_STATEMENT, REFERENCE_HINT, SENTENCE, SERVER_STATE_TEXT, RESULT_PROGRAM, RESULT_TABLE, RID, FILE_MARK, MARK_A, MARK_B, CSV_TEXT };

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
  /** The table waits for a confirmation: window.__face = {t, world}. */
  async needs() {
    const world = makeWorld(await api());
    const t = await mountTab(world);
    await t.show();
    window.__face = { t, world };
  },
  /** The form is open. */
  async form() {
    const world = makeWorld(await api());
    const t = await mountTab(world);
    await t.show();
    t.click(t.btn("Set up face analysis for this recording"));
    window.__face = { t, world };
  },
  /** A recording that a program has to read, two programs to choose from, the form open. */
  async program() {
    const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A, ENGINES.B, ENGINES.C] });
    const t = await mountTab(world);
    await t.show();
    t.click(t.btn("Set up face analysis for this recording"));
    window.__face = { t, world };
  },
  /** Confirmed, nothing read yet. */
  async ready() {
    const world = makeWorld(await api());
    const t = await readyTab(world);
    window.__face = { t, world };
  },
  /** A reading that runs, at 42 %. */
  async running() {
    const world = makeWorld(await api());
    const t = await runningTab(world, 0.42, 1134);
    window.__face = { t, world };
  },
  /** A finished reading with its numbers, saved but not in the session. */
  async done() {
    const world = makeWorld(await api(), { kind: "video", engines: [ENGINES.A] });
    const t = await doneTab(world, { attached: false });
    window.__face = { t, world };
  },
  /** Switched on, no face file and no program. */
  async empty() {
    const world = makeWorld(await api(), { fileState: "no_file" });
    const t = await mountTab(world);
    await t.show();
    window.__face = { t, world };
  },
};
