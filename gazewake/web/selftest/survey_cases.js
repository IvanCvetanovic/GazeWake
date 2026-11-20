// Cases for the "Survey" tab (gazewake/web/js/survey.js and survey_import.js, docs/FEATURES_SPEC.md, Survey). They run in the browser, driven by a page of the harness that
// builds the viewer's skeleton (like stats.js and aoi_tab.js do), and use a FAKE server (fakeServer below: the shapes of gazewake/api_survey.py as the page reads them), so that
// every answer, delay and failure is under the case's control. Everything is made up (original wording, no instrument). Every expected value is worked out by hand in the comment
// beside it, never taken from the code under test: the tab sends what a person chose and shows what the server holds; it does no scoring and no statistics.
//
//   import { cases, runCases, collectedTexts, scenes } from "./survey_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("import") runs the cases whose name contains the text)
//
// The cases start with the pure functions (no page needed), then the tab against the fake server (the questionnaires, the form, every way a save can go, the downloads,
// the import wizard), then the keys, and, as the last case, the wording of everything the tab showed in all the cases before it. Where the real server's answers differ from the
// fake, the first part of survey.js (PATHS and the read* functions) and survey_import.js (readPreview, wireBody) are the ONE place to change, and these cases show where it matters.
//
// THE KEYS. One case sends keys through the REAL main.js with the REAL annotation lane mounted (that is where a digit would make an annotation) to the Survey tab in the
// real analysis drawer, and the same keys to the page outside the tab as the control that proves the check can fail. The events are made by script (the page cannot press
// real keys); the driver of the self-test sends real key presses to the real page as well.
import { start } from "../js/main.js";
import * as realApi from "../js/api.js";
import * as S from "../js/survey.js";
import * as I from "../js/survey_import.js";

export const cases = [];
const add = (name, run) => cases.push({ name, run });

// ---------------------------------------------------------------- small tools

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function check(cond, message) { if (!cond) throw new Error(message); }
const canon = (v) => (Array.isArray(v) ? v.map(canon) : v && typeof v === "object" ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, canon(v[k])])) : v);
function eq(actual, expected, what) {
  const a = JSON.stringify(canon(actual)), b = JSON.stringify(canon(expected));
  if (a !== b) throw new Error(`${what}: expected ${b}, got ${a}`);
}
async function until(condition, ms, message) {
  const t0 = performance.now();
  for (;;) {
    const v = await condition();
    if (v) return v;
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(8);
  }
}
const clone = (v) => JSON.parse(JSON.stringify(v));
const api = async () => import("../js/api.js");

// ---------------------------------------------------------------- the words that are collected for the wording lint of the driver (tests/contract.py)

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

// What the tab must never say (whole words, any case). The driver lints the same texts again with tests/contract.py.
const FORBIDDEN = [
  ["an emotion", /\bemotion(?:s|al|ally)?\b/i],
  ["a feeling", /\b(?:feel|feels|feeling|feelings|felt)\b/i],
  ["a mood", /\bmoods?\b|\bmoody\b/i],
  ["stress", /\b(?:di)?stress(?:es|ed|ful|ors?)?\b/i],
  ["anxiety", /\b(?:anxiety|anxious|nervous|panic)\w*|\bworr(?:y|ies|ied|ying)\b/i],
  ["a named feeling", /\b(?:happy|happiness|sad|sadness|angry|anger|fear|fears|fearful|afraid|scared|joy|joyful|excited|excitement|bored|boredom|upset|frustrated|frustration)\b/i],
  ["arousal", /\barous\w*\b/i],
  ["lying", /\b(?:lie|lies|lying|lied|liars?|deceiv\w*|deception|deceptive|dishonest\w*)\b/i],
  ["a diagnosis", /\b(?:diagnos\w*|disorders?|depress\w*|syndrome)\b/i],
  ["a score", /\bscor(?:e|es|ed|ing)\b|\bsum scale\b|\breverse cod\w*/i],
  ["a validated instrument", /\bvalidated\b|\binstrument\b/i],
  ["the sentence that was reversed", /\bruns no surveys\b/i],
];
const forbiddenIn = (list) => list.flatMap((t) => FORBIDDEN.filter(([, re]) => re.test(t)).map(([name]) => `${name}: ${t.slice(0, 80)}`));

// ================================================================= the made-up questionnaires

const RID = "0123456789abcdef";
const T0_UTC_MS = Date.UTC(2026, 4, 28, 10, 0, 0);                  // the made-up recording starts at 10:00:00 UTC on 28 May 2026
const DURATION = 90000;

const EXAMPLE_DEF = {
  id: "walk_comfort", title: "Comfort during and after the walk", intro: "A few quick questions. Choose the answer that fits best.", format: 1,
  questions: [
    { id: "air_now", text: "Right now, how warm or cool is the air around you?", type: "scale", when: "at", required: false, help: "Pick the number that fits best. 0 is neither warm nor cool.",
      min: -3, max: 3, min_label: "Much too cool", max_label: "Much too warm" },
    { id: "shade", text: "How much of the walk was in the shade?", type: "choice", when: "after", required: true, help: "", choices: ["Almost none", "Some of it", "Most of it", "Almost all of it"], ordered: true },
    { id: "rest_stop", text: "Did you stop to rest during the walk?", type: "yesno", when: "after", required: false, help: "" },
    { id: "water_dl", text: "How much water did you drink during the walk?", type: "number", when: "after", required: false, help: "", unit: "dl", low: 0, high: 50 },
    { id: "comments", text: "Is there anything else you want to say about the walk?", type: "text", when: "after", required: false, help: "Please do not type names.", max_chars: 500 },
  ],
};
const EXAMPLE_TEXT = [
  "# An example with made-up wording. Lines that start with # are notes for you.",
  'id = "walk_comfort"',
  'title = "Comfort during and after the walk"',
  'intro = "A few quick questions. Choose the answer that fits best."',
  "",
  "[[question]]",
  'id = "air_now"',
  'text = "Right now, how warm or cool is the air around you?"',
  'type = "scale"',
  'when = "at"',
  "min = -3",
  "max = 3",
  "",
  "[[question]]",
  'id = "shade"',
  'text = "How much of the walk was in the shade?"',
  'type = "choice"',
  'choices = ["Almost none", "Some of it", "Most of it", "Almost all of it"]',
].join("\n");

const KINDS_DEF = {
  id: "all_kinds", title: "Every kind of question", intro: "", format: 1,
  questions: [
    { id: "q_scale7", text: "Scale from 1 to 7", type: "scale", when: "after", required: false, help: "", min: 1, max: 7, min_label: "", max_label: "" },
    { id: "q_wide", text: "Scale from -100 to 100", type: "scale", when: "after", required: false, help: "", min: -100, max: 100, min_label: "Lowest", max_label: "Highest" },
    { id: "q_pick4", text: "Pick one of four", type: "choice", when: "after", required: false, help: "", choices: ["Red", "Green", "Blue", "Grey"], ordered: false },
    { id: "q_pick10", text: "Pick one of ten", type: "choice", when: "after", required: false, help: "", choices: ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "A10"], ordered: false },
    { id: "q_many", text: "Pick as many as you like", type: "multi", when: "after", required: false, help: "", choices: ["Hat", "Water", "Umbrella"] },
    { id: "q_num", text: "A number at a moment", type: "number", when: "at", required: false, help: "", unit: "", low: null, high: null },
    { id: "q_yn", text: "Yes or no at a moment", type: "yesno", when: "at", required: false, help: "" },
    { id: "q_text", text: "A few words at a moment", type: "text", when: "at", required: false, help: "", max_chars: 20 },
  ],
};
const DEFS = { walk_comfort: EXAMPLE_DEF, all_kinds: KINDS_DEF };
const genericDef = (id) => ({ id, title: id, intro: "", format: 1, questions: [{ id: "q1", text: "A question", type: "yesno", when: "after", required: false, help: "" }] });

function entryOf(def, text, etag, over = {}) {
  return {
    id: def.id, file: `${def.id}.toml`, ok: true, etag, title: def.title, questions: def.questions.length, after: def.questions.filter((q) => q.when === "after").length,
    at: def.questions.filter((q) => q.when === "at").length, size: text.length, text, definition: clone(def), errors: [], problem: null, ...over,
  };
}

// ================================================================= the fake server

/**
 * The fake of the routes the tab uses (the shapes of gazewake/api_survey.py). Every request is recorded in `calls`; anything unknown is a violation. It keeps the questionnaires
 * (st.entries) and the answers (st.answers) and applies a save the way the real store does: the revision must be the current one (else 409 conflict), an answer with an id is
 * replaced, a question asked once keeps one answer, ids are made by the server. opts: files (entries), answers, revision, notes, listNotes, example ({id, text}), parse(text),
 * preview(body, k), commit(body), bin(path, k), misfit(answer).
 * Held and failing requests: st.held.set("put", promise) makes the next such request wait; st.faults.set("put", error) makes the next one fail once.
 * Kinds: list, doc, put, save, check, preview, commit, bin.
 */
function fakeServer(a, opts = {}) {
  const rid = opts.rid ?? RID;
  const st = {
    calls: [], violations: [], writes: [], saves: [], checks: [], previews: [], commits: [], inflight: 0, maxInflight: 0, held: new Map(), faults: new Map(), counts: new Map(),
    revision: opts.revision ?? 0, answers: clone(opts.answers ?? []), entries: clone(opts.files ?? [entryOf(EXAMPLE_DEF, EXAMPLE_TEXT, "e1")]), nextId: 1, etag: 1,
    notes: opts.notes ?? [], listNotes: opts.listNotes ?? [], example: opts.example ?? { id: "walk_comfort", text: EXAMPLE_TEXT },
  };
  const bump = (k) => { const n = st.counts.get(k) || 0; st.counts.set(k, n + 1); return n; };
  const hold = async (k) => { const p = st.held.get(k); if (p) { st.held.delete(k); st.calls.push({ m: "HELD", path: k }); await p; } };
  const fault = (k) => { const f = st.faults.get(k); if (f) { st.faults.delete(k); throw f; } };
  const entryOfId = (sid) => st.entries.find((e) => e.id === sid) || null;
  const statusOf = (x) => {
    const e = entryOfId(x.sid);
    if (!e || !e.ok) return e ? null : "not_in_questionnaire";
    if (!e.definition.questions.some((q) => q.id === x.q)) return "not_in_questionnaire";
    return opts.misfit && opts.misfit(x) ? "no_longer_fits" : "ok";
  };
  const outAnswer = (x) => { const { sid, ...rest } = x; return { ...rest, status: statusOf(x) }; };
  const docOf = (only) => {
    const sids = only ? [only] : [...new Set(st.answers.map((x) => x.sid))].sort();
    const surveys = {};
    for (const sid of sids) {
      const e = entryOfId(sid);
      surveys[sid] = { definition: e ? (e.ok ? "ok" : "invalid") : "missing", etag: e ? e.etag : null, answers: st.answers.filter((x) => x.sid === sid).map(outAnswer), counts: {}, imports: [] };
    }
    return clone({ version: 1, revision: st.revision, duration_ms: DURATION, limits: {}, notes: st.notes, surveys });
  };
  const parseText = (text) => {
    if (opts.parse) return opts.parse(text);
    const m = /^id = "([a-z][a-z0-9_]*)"/m.exec(text);
    if (/BROKEN/.test(text)) return { ok: false, id: m ? m[1] : null, errors: [{ line: 2, column: 5, message: "This line needs a name, an equals sign and a value.", code: "syntax", question: null }], definition: null };
    if (!m) return { ok: false, id: null, errors: [{ line: null, column: null, message: "The text needs a line like  id = \"name\"  before the first question.", code: "missing_setting", question: null }], definition: null };
    return { ok: true, id: m[1], errors: [], definition: DEFS[m[1]] ? clone(DEFS[m[1]]) : genericDef(m[1]) };
  };
  const failure = (message, status, code, more = {}) => new a.ApiError(message, status, { error: message, code, ...more });

  const getJson = async (path) => {
    st.calls.push({ m: "GET", path });
    if (path === "api/survey/list") {
      bump("list");
      await hold("list");
      fault("list");
      return clone({ version: 1, surveys: st.entries, example: st.example, limits: {}, notes: st.listNotes });
    }
    if (path === `api/rec/${rid}/survey`) {
      bump("doc");
      await hold("doc");
      fault("doc");
      return opts.doc ? opts.doc(docOf(null)) : docOf(null);
    }
    st.violations.push(`unexpected GET ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const getBin = async (path) => {
    st.calls.push({ m: "BIN", path });
    if (!new RegExp(`^api/rec/${rid}/survey/(?:answers|table_with_survey)\\.csv\\?survey=[a-z][a-z0-9_]*&style=(?:csv|excel_de)$`).test(path)) {
      st.violations.push(`unexpected BIN ${path}`);
      throw new a.ApiError("unexpected", 404);
    }
    const k = bump("bin");
    await hold("bin");
    fault("bin");
    return opts.bin ? opts.bin(path, k) : Uint8Array.of(0xef, 0xbb, 0xbf, 0x61, 0x3b, 0x62, 0x0d, 0x0a).buffer;      // BOM, "a;b", CR LF
  };

  function applyAnswers(body) {
    for (const id of body.remove || []) st.answers = st.answers.filter((x) => !(x.sid === body.survey && x.id === id));
    const def = entryOfId(body.survey) && entryOfId(body.survey).definition;
    for (const item of body.set || []) {
      const q = def && def.questions.find((x) => x.id === item.q);
      if (!q) throw failure("That question is not in the questionnaire.", 400, "unknown_question");
      const rec = { sid: body.survey, id: "", q: item.q, t_ms: item.t_ms, v: item.v, src: "viewer" };
      if (item.skipped) rec.skipped = true;
      if (item.id) {
        const at = st.answers.findIndex((x) => x.sid === body.survey && x.id === item.id);
        if (at < 0) throw failure("That answer is not saved in this recording.", 400, "unknown_answer");
        st.answers[at] = { ...rec, id: item.id };
      } else {
        if (q.when === "after") st.answers = st.answers.filter((x) => !(x.sid === body.survey && x.q === item.q));
        st.answers.push({ ...rec, id: (st.nextId++).toString(16).padStart(8, "0") });
      }
    }
    st.revision += 1;
  }

  const putAnswers = async (body) => {
    st.writes.push(clone(body));
    st.inflight += 1;
    st.maxInflight = Math.max(st.maxInflight, st.inflight);
    try {
      bump("put");
      await hold("put");
      fault("put");
      if (body.revision !== st.revision) throw failure("The survey answers of this recording were changed somewhere else. They have been loaded again; please make your change once more.", 409, "conflict", { revision: st.revision });
      applyAnswers(body);
      return docOf(body.survey);
    } finally {
      st.inflight -= 1;
    }
  };

  const saveFile = async (sid, body) => {
    st.saves.push({ sid, body: clone(body) });
    await hold("save");
    fault("save");
    const cur = entryOfId(sid);
    if (body.remove === true) {
      if (!cur) throw failure("GazeWake has no questionnaire with that id. Choose one from the list.", 400, "unknown_survey");
      if (body.etag !== cur.etag) throw failure("The questionnaire file was changed outside GazeWake.", 409, "changed_elsewhere", { etag: cur.etag });
      st.entries = st.entries.filter((e) => e.id !== sid);
      return { version: 1, removed: true, id: sid };
    }
    if (cur && body.etag !== cur.etag) throw failure("The questionnaire file was changed outside GazeWake.", 409, "changed_elsewhere", { etag: cur.etag });
    if (!cur && body.etag !== null) throw failure("GazeWake has no questionnaire with that id. Choose one from the list.", 400, "unknown_survey");
    const parsed = parseText(body.text);
    if (!parsed.ok) throw failure("The questionnaire has problems. Fix them and save again.", 400, "invalid_questionnaire", { errors: parsed.errors });
    if (parsed.id !== sid) throw failure("The id in the text is not the id of this questionnaire.", 400, "id_mismatch");
    st.etag += 1;
    const entry = entryOf(parsed.definition, body.text, `e${st.etag}`);
    st.entries = cur ? st.entries.map((e) => (e.id === sid ? entry : e)) : [...st.entries, entry];
    return { version: 1, survey: clone(entry) };
  };

  const preview = async (body, step) => {
    const k = bump(step);
    (step === "preview" ? st.previews : st.commits).push(clone(body));
    await hold(step);
    fault(step);
    if (opts[step]) return opts[step](body, k);
    if (step === "preview") return body.mapping === null ? clone(FIRST_PREVIEW) : clone(MAPPED_PREVIEW);
    if (body.revision !== st.revision) throw failure("The survey answers of this recording were changed somewhere else. They have been loaded again; please make your change once more.", 409, "conflict", { revision: st.revision });
    for (const item of [{ q: "air_now", t_ms: 1000, v: 2 }, { q: "shade", t_ms: null, v: "Some of it" }]) {
      st.answers.push({ sid: body.survey, id: (st.nextId++).toString(16).padStart(8, "0"), ...item, src: "import", batch: "i0123abc" });
    }
    st.revision += 1;
    return { ...docOf(body.survey), imported: { batch: "i0123abc", counts: { rows: 1, answers: 2, duplicates: 0, conflicts: 0, removed: 0 }, conflicts: [], notes: [] } };
  };

  const putJson = async (path, body) => {
    st.calls.push({ m: "PUT", path, body: clone(body) });
    if (path === `api/rec/${rid}/survey`) return putAnswers(body);
    const m = /^api\/survey\/([a-z][a-z0-9_]{0,39})$/.exec(path);
    if (m) return saveFile(m[1], body);
    st.violations.push(`unexpected PUT ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const postJson = async (path, body) => {
    st.calls.push({ m: "POST", path, body: clone(body) });
    if (path === "api/survey/check") {
      st.checks.push(clone(body));
      await hold("check");
      fault("check");
      const p = parseText(body.text);
      const def = p.definition;
      return { version: 1, ok: p.ok, id: p.id, errors: p.errors, summary: p.ok ? { id: p.id, title: def.title, questions: def.questions.length, after: def.questions.filter((q) => q.when === "after").length, at: def.questions.filter((q) => q.when === "at").length } : null };
    }
    const m = new RegExp(`^api/rec/${rid}/survey/import/(preview|commit)$`).exec(path);
    if (m) return preview(body, m[1]);
    st.violations.push(`unexpected POST ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  return { st, api: { getJson, getBin, postJson, putJson, url: (p) => p }, of: (m, re) => st.calls.filter((c) => c.m === m && re.test(c.path)), puts: () => st.calls.filter((c) => c.m === "PUT" && c.path === `api/rec/${rid}/survey`) };
}

// the answers of the fake import: a file with a participant column, a time column and two questions
const COLUMNS = [{ n: 1, name: "Participant", filled: 3, kind: "text" }, { n: 2, name: "Time", filled: 3, kind: "text" }, { n: 3, name: "Air now", filled: 3, kind: "integer" }, { n: 4, name: "Shade", filled: 3, kind: "text" }];
const SUGGESTED = { layout: "wide", columns: { air_now: 3, shade: 4 }, time_column: 2, time_format: "auto", participant_column: 1, decimal: "auto" };
const FIRST_PREVIEW = {
  encoding: "utf-8", delimiter: ";", header_row: 1, rows_in_file: 3, columns: COLUMNS, suggested: SUGGESTED, mapping: null, can_commit: false, survey: "walk_comfort", revision: 0, matching_available: true,
};
const MAPPED_PREVIEW = {
  ...FIRST_PREVIEW, mapping: SUGGESTED, batch: "i0123abc",
  rows: [
    { row: 2, state: "ready", reason: null, match: "yes", selected: true, t_ms: 1000, answers: [{ q: "air_now", v: 2 }, { q: "shade", v: "Some of it" }] },
    { row: 3, state: "ready", reason: null, match: "no", selected: false, t_ms: 2000, answers: [{ q: "air_now", v: -1 }] },
    { row: 4, state: "error", reason: "time_unreadable", match: "yes", selected: false, t_ms: null, answers: [] },
  ],
  rows_more: 0,
  errors: [{ row: 4, column: 2, code: "time_unreadable", message: "Row 4, column 2: the time is not a date and time like 2027-07-20 14:30 or 20.07.2027 14:30." }], errors_total: 1,
  counts: { rows_in_file: 3, rows_ready: 2, rows_error: 1, skipped: {}, rows: 1, answers: 2, duplicates: 0, conflicts: 0, removed: 0 },
  conflicts: [], earlier_imports: [], notes: ["1 row belongs to another participant and is left out."], time_zone: "UTC", can_commit: true, refusal: null,
};

// ================================================================= the tab in a box of the width of the drawer

async function mountTab(sim, { features = ["metrics", "survey"], rid = RID, durationMs = DURATION, hidden = false, at = 0 } = {}) {
  const [{ mount }, { makeFmt }, { Clock }] = await Promise.all([import("../js/survey.js"), import("../js/transport.js"), import("../js/clock.js")]);
  const session = { rid, features, duration_ms: durationMs, tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n) };
  const bus = new EventTarget();
  const events = [], selects = [];
  bus.addEventListener("status", (ev) => events.push(ev.detail));
  bus.addEventListener("select", (ev) => selects.push(ev.detail));
  const clock = new Clock(durationMs);
  const seeks = [];
  const realSeek = clock.seek.bind(clock);
  clock.seek = (t, source) => { seeks.push({ t, source }); return realSeek(t, source); };
  if (at) realSeek(at, "test");
  seeks.length = 0;
  const ctx = { session, bus, api: sim.api, fmt: makeFmt(session), clock, analysis: { open() {}, isOpen: true } };
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = "393px";
  host.hidden = hidden;                                                // the drawer mounts a tab inside its panel, which is hidden until the tab is shown
  document.body.append(host);
  const handle = mount(host, ctx, {});
  const q = (sel) => host.querySelector(sel);
  const tab = {
    ctx, host, handle, events, selects, seeks, clock, q, bus,
    all: (sel) => [...host.querySelectorAll(sel)],
    text: (sel) => { const e = q(sel); return e ? e.textContent.replace(/\s+/g, " ").trim() : null; },
    state: () => handle.state(),
    status: () => q(".sv-statusbox .sv-status"),
    ready: () => until(() => { const s = handle.state(); return s.available === false || (s.listState === "ready" && s.docState === "ready" && (s.entries.length === 0 || s.currentId)); }, 5000, "the tab did not finish loading"),
    block: (id) => { const b = q(`.sv-q[data-q="${id}"]`); check(b, `no question ${id} in the form`); return b; },
    /** The visible button with exactly this text inside `scope`. */
    btn(scope, text) {
      const found = [...scope.querySelectorAll("button")].filter((b) => b.textContent.trim() === text && !b.hidden && !b.closest("[hidden]"));
      check(found.length >= 1, `no button "${text}" in ${scope.className || scope.tagName} (buttons: ${[...scope.querySelectorAll("button")].filter((b) => !b.closest("[hidden]")).map((b) => b.textContent.trim()).join(" | ")})`);
      return found[0];
    },
    click(scope, text) { const b = this.btn(scope, text); check(!b.disabled, `the button "${text}" is switched off`); b.click(); return b; },
    radio(scope, value) { const r = [...scope.querySelectorAll('input[type="radio"]')].find((i) => i.value === String(value)); check(r, `no radio ${value}`); r.click(); return r; },
    type(input, value) { input.value = value; input.dispatchEvent(new Event("input", { bubbles: true })); },
    answers: () => sim.st.answers.map((x) => x),
    done: () => { try { handle.destroy(); } catch (e) { /* already gone */ } host.remove(); },
  };
  collect(host);
  return tab;
}
async function withTab(sim, options, body) {
  const t = await mountTab(sim, options);
  try { return await body(t); } finally { collect(t.host); t.done(); }
}

/** Catches the files that the tab hands to the browser (an anchor with a download name) without letting the browser save them. */
function interceptDownloads() {
  const saved = [];
  const blobs = new Map();
  const realClick = HTMLAnchorElement.prototype.click;
  const realCreate = URL.createObjectURL;
  const realRevoke = URL.revokeObjectURL;
  const revoked = [];
  HTMLAnchorElement.prototype.click = function () {
    if (this.hasAttribute("download")) { saved.push({ name: this.download, blob: blobs.get(this.href) || null }); return undefined; }
    return realClick.call(this);
  };
  URL.createObjectURL = function (blob) { const u = realCreate.call(URL, blob); blobs.set(u, blob); return u; };
  URL.revokeObjectURL = function (u) { revoked.push(u); return realRevoke.call(URL, u); };
  return { saved, revoked, restore() { HTMLAnchorElement.prototype.click = realClick; URL.createObjectURL = realCreate; URL.revokeObjectURL = realRevoke; } };
}

/** Puts a file into a file input the way a person's choice does, and says "change". */
function chooseFile(input, content, name = "answers.csv") {
  const dt = new DataTransfer();
  dt.items.add(new File([content], name, { type: "text/csv" }));
  input.files = dt.files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

// ================================================================= A. the pure functions (no page)

add("pure: the entry in features.js, the gate of the drawer and the nouns of api.js", async () => {
  const [{ TABS }, { visibleTabs }, a] = await Promise.all([import("../js/features.js"), import("../js/analysis.js"), api()]);
  eq(TABS.find((x) => x.id === "survey"), { id: "survey", label: "Survey", module: "./survey.js", feature: "survey" }, "the entry of features.js");
  eq(TABS.filter((x) => x.feature === "survey").length, 1, "one entry");
  eq(TABS[TABS.findIndex((x) => x.id === "clap") + 1].id, "survey", "the Survey tab comes right after Clap");   // (the Stimulus tab of an optional feature, Phase 6, comes after it)
  eq(new Set(TABS.map((x) => x.id)).size, TABS.length, "unique ids");
  check(TABS.length <= 11, "the drawer is built for at most eleven tabs");
  const others = TABS.filter((x) => x.id !== "survey").map((x) => x.feature);
  eq(visibleTabs(TABS, { features: others }).map((x) => x.id).includes("survey"), false, "without the feature: no Survey tab");
  eq(visibleTabs(TABS, { features: [...others, "survey"] }).map((x) => x.id).includes("survey"), true, "with it");
  eq(visibleTabs(TABS, {}).map((x) => x.id).includes("survey"), true, "a session without a list shows every tab (the tab then explains itself)");
  eq([S.surveyAvailable({ features: ["survey"] }), S.surveyAvailable({ features: ["aoi"] }), S.surveyAvailable({}), S.surveyAvailable(null), S.surveyAvailable({ features: "survey" })], [true, false, false, false, false], "the gate of the tab is strict");
  // api.js names the new routes in plain words; a path never appears in a message
  const real = window.fetch;
  try {
    window.fetch = async () => new Response("{}", { status: 404, headers: { "Content-Type": "application/json" } });
    for (const [path, what] of [["api/survey/list", "the survey"], ["api/survey/walk_comfort", "the survey"], [`api/rec/${RID}/survey`, "the survey"],
      [`api/rec/${RID}/survey/answers.csv?survey=walk_comfort&style=csv`, "the survey answers"], [`api/rec/${RID}/survey/table_with_survey.csv?survey=walk_comfort&style=csv`, "the table with the survey answers"],
      ["api/survey/check", "the questionnaire check"], [`api/rec/${RID}/survey/import/preview`, "the import preview"], [`api/rec/${RID}/survey/import/commit`, "the import"]]) {
      let message = "";
      try { await a.getJson(path); } catch (e) { message = e.message; }
      check(message.startsWith(`GazeWake could not find ${what}.`), `${path}: ${message}`);
      check(!message.includes(RID) && !message.includes("api/") && !message.includes("walk_comfort"), `${path}: the message shows an address: ${message}`);
    }
  } finally {
    window.fetch = real;
  }
});

add("pure: the readers refuse what is not the shape, drop what cannot be shown, and keep the rest", () => {
  // questions: hand-made hostile and ordinary cases
  const ok = { id: "q", text: "T", type: "scale", min: 1, max: 5 };
  eq(S.readQuestion(ok), { id: "q", text: "T", type: "scale", when: "after", required: false, help: "", min: 1, max: 5, min_label: "", max_label: "" }, "a scale gets its defaults");
  for (const bad of [null, "x", [], { id: "Q", text: "T", type: "scale", min: 1, max: 5 }, { id: "q", type: "essay" }, { id: "q", type: "scale", min: 5, max: 5 }, { id: "q", type: "scale", min: 1.5, max: 5 },
    { id: "q", type: "choice", choices: ["only one"] }, { id: "q", type: "choice", choices: ["a", ""] }, { id: "q", type: "multi" }, { id: "../x", type: "yesno" }, { id: "con ", type: "yesno" }]) {
    eq(S.readQuestion(bad), null, `refused: ${JSON.stringify(bad)}`);
  }
  eq(S.readQuestion({ id: "t", type: "text" }).max_chars, 500, "a text question without a limit holds 500 characters");
  eq(S.readQuestion({ id: "t", type: "text", max_chars: 99999 }).max_chars, 2000, "and never more than 2000");
  eq(S.readQuestion({ id: "n", type: "number", low: "x", high: 4 }), { id: "n", text: "n", type: "number", when: "after", required: false, help: "", unit: "", low: null, high: 4 }, "a number limit that is not a number is no limit");
  eq(S.readQuestion({ id: "y", type: "yesno", when: "soon" }).when, "after", "an unknown 'when' is read as after the walk");
  // definitions
  const d = S.readDefinition({ id: "d", title: "", questions: [ok, { id: "x", type: "essay" }] });
  eq([d.title, d.questions.length, d.hidden], ["d", 1, 1], "the title falls back on the id and a question of an unknown kind is counted, not shown");
  eq(S.readDefinition({ id: "D", questions: [] }), null, "a bad id");
  eq(S.readDefinition({ id: "d" }), null, "no questions list");
  // the list
  for (const bad of [null, {}, { surveys: "x" }, []]) { let threw = false; try { S.readList(bad); } catch (e) { threw = true; } check(threw, `readList refuses ${JSON.stringify(bad)}`); }
  const list = S.readList({ surveys: [null, 3, { id: null, file: "Name.TOML", ok: false, errors: [{ line: 1, message: "Bad." }], text: "" }, { id: "a_b", ok: true, etag: "e", title: "T", problem: "" }], example: "plain", notes: ["n", 4, ""] });
  eq(list.surveys.length, 2, "entries that are not objects are dropped");
  eq([list.surveys[0].ok, list.surveys[0].id, list.surveys[0].file], [false, "", "Name.TOML"], "a file without an id is listed, not usable");
  eq(list.surveys[1].ok, true, "an entry without errors is usable");
  eq(list.example, { id: "", text: "plain" }, "a plain text example is read too");
  eq(list.notes, ["n"], "notes are sentences");
  eq(S.readList({ surveys: [{ id: "a", ok: true, problem: "It is broken." }] }).surveys[0].ok, false, "a problem makes the entry unusable");
  // the answers document
  for (const bad of [null, {}, { revision: "1", surveys: {} }, { revision: -1, surveys: {} }, { revision: 1.5, surveys: {} }, { revision: 1 }, { revision: 1, surveys: [] }]) {
    let threw = false;
    try { S.readDoc(bad); } catch (e) { threw = true; }
    check(threw, `readDoc refuses ${JSON.stringify(bad)}`);
  }
  const doc = S.readDoc({ revision: 4, notes: ["Damaged."], surveys: { s: { answers: [
    { id: "a1", q: "x", t_ms: 5, v: 2, src: "import", status: "no_longer_fits" },
    { id: "a2", q: "x", t_ms: "5", v: undefined, src: "other", status: null, skipped: true },
    { q: "x" }, { id: "a3" }, null,
    { id: "a4", q: "y", t_ms: null, v: [1, 2] },
  ] }, bad: "x" } });
  eq(doc.surveys.s.length, 3, "answers without an id or a question are dropped");
  eq(doc.surveys.s[0], { id: "a1", q: "x", t_ms: 5, v: 2, skipped: false, src: "import", status: "no_longer_fits" }, "a full answer");
  eq(doc.surveys.s[1], { id: "a2", q: "x", t_ms: null, v: null, skipped: true, src: "viewer", status: "ok" }, "a time that is not a number is none, an unknown source is the viewer, no status is ok");
  eq([doc.revision, doc.notes, "bad" in doc.surveys], [4, ["Damaged."], false], "the revision, the notes, and a section that is not a section is dropped");
  eq(S.readErrors([{ line: 3, column: 7, message: "M", code: "c", question: 2 }, { message: 4 }, { line: "3", message: "N" }]), [
    { line: 3, column: 7, message: "M", code: "c", question: 2 }, { line: null, column: null, message: "N", code: "", question: null }], "errors: a message is needed, a position only when it is a whole number");
});

add("pure: the texts of values, moments and file names; the id of a text; the start of a line", async () => {
  const { makeFmt } = await import("../js/transport.js");
  const fmt = makeFmt({ tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n) });
  // 5000 ms after 10:00:00 UTC is 10:00:05 and 00:05.000 in the video; 65432 ms is 10:01:05 and 01:05.432
  eq(S.momentText(fmt, 5000), "00:05.000 in the video (10:00:05 on the clock)", "5 s");
  eq(S.momentText(fmt, 65432), "01:05.432 in the video (10:01:05 on the clock)", "65.432 s");
  eq(S.momentText(fmt, NaN), "No time", "no time");
  const scale = { type: "scale" }, num = { type: "number", unit: "dl" };
  eq([S.valueText(scale, { v: -3 }), S.valueText(scale, { v: 0 }), S.valueText(num, { v: 12.5 }), S.valueText(num, { v: 0 }), S.valueText({ type: "number", unit: "" }, { v: 3 })],
    ["-3", "0", "12.5 dl", "0 dl", "3"], "numbers (a vote of -3 stays -3)");
  eq([S.valueText(null, { v: true }), S.valueText(null, { v: false }), S.valueText(null, { v: ["a", "b"] }), S.valueText(null, { v: "text" }), S.valueText(null, { v: null }), S.valueText(null, { v: 2, skipped: true })],
    ["Yes", "No", "a; b", "text", "", "Skipped"], "other kinds");
  eq([S.exportFileName("answers", "walk_comfort", "csv"), S.exportFileName("answers", "walk_comfort", "excel_de"), S.exportFileName("table", "walk_comfort", "csv"), S.exportFileName("table", "walk_comfort", "excel_de")],
    ["gazewake_survey_walk_comfort_answers.csv", "gazewake_survey_walk_comfort_answers_excel_de.csv", "gazewake_walk_comfort_table_with_survey.csv", "gazewake_walk_comfort_table_with_survey_excel_de.csv"], "file names");
  eq(S.idOfText('# a note\nid = "walk_comfort"\n[[question]]\nid = "other"'), "walk_comfort", "the id before the first question");
  eq(S.idOfText('[[question]]\nid = "other"'), null, "an id after the first question is a question's");
  eq([S.idOfText('id = "Walk"'), S.idOfText('id = ""'), S.idOfText("id = 5"), S.idOfText('title = "x"')], [null, null, null, null], "an id that is not one");
  eq(S.idOfText('id = "ok_1"   # a note'), "ok_1", "a note after the id");
  eq([S.lineStart("ab\ncd\nef", 1), S.lineStart("ab\ncd\nef", 2), S.lineStart("ab\ncd\nef", 3), S.lineStart("ab\ncd\nef", 9)], [0, 3, 6, 8], "the start of a line (past the end: the end)");
});

add("pure: which keys belong to the form (the arrows, Home, End, digits, Delete and the player's A, G and S) and which stay free (M, Escape, Tab, Space, Enter, Ctrl)", () => {
  const own = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown", "Delete", "0", "1", "5", "9"];
  for (const key of own) check(S.ownsKey({ key }), `${key} belongs to the form`);
  for (const key of ["a", "A", "g", "G", "s", "S"]) check(S.ownsKey({ key }), `${key} belongs to the form`);
  check(S.ownsKey({ key: "ф", code: "KeyA" }) && S.ownsKey({ key: "ы", code: "KeyS" }), "the player's letters on a Russian keyboard too (the place of the key decides)");
  for (const key of ["m", "M", "Escape", "Tab", " ", "Enter", "x", "Backspace", "F5", "Shift"]) check(!S.ownsKey({ key }), `${key} stays free`);
  check(!S.ownsKey({ key: "ф", code: "KeyM" }), "M on a Russian keyboard stays free");
  for (const mod of ["ctrlKey", "altKey", "metaKey"]) check(!S.ownsKey({ key: "a", [mod]: true }) && !S.ownsKey({ key: "1", [mod]: true }) && !S.ownsKey({ key: "ArrowLeft", [mod]: true }), `a key with ${mod} is the browser's`);
  check(!S.ownsKey({ key: "a", isComposing: true }), "a key press that composes a character is not a shortcut");
  check(!S.ownsKey(null) && !S.ownsKey({}), "nothing, no key");
});

add("pure: the import helpers (size of the JSON, the decoding of a file, the shift of times, the choice of columns, the sentence of the counts)", async () => {
  // the size of the JSON as api.js sends it: {"a":"é"} is 5 + 2 + 3 characters... counted by hand: {"a":" = 6 bytes, é = 2 bytes, "} = 2 bytes
  eq(I.bodyBytes({ a: "é" }), 10, "UTF-8 bytes of {\"a\":\"é\"}");
  eq(I.bodyBytes({ a: '"' }), 10, "a quote is written as \\\" : 2 bytes");
  eq(I.bodyBytes({ a: "\r\n" }), 12, "a CR LF is written as \\r\\n : 4 bytes");
  eq(I.bodyBytes(1n), Infinity, "what cannot be written is infinitely big");
  check(!I.tooBig({ file: "x".repeat(900000) }) && I.tooBig({ file: "x".repeat(1000000) }) && I.tooBig({ file: '"'.repeat(600000) }), "900 000 plain characters go, a million do not, 600 000 quotes (1 200 000 bytes) do not");
  // decoding
  const enc = (s) => new TextEncoder().encode(s);
  eq(I.decodeFile(enc("a;b\r\n1;2").buffer), { text: "a;b\r\n1;2", encoding: "utf-8" }, "plain UTF-8");
  eq(I.decodeFile(Uint8Array.of(0xef, 0xbb, 0xbf, 0x61, 0x3b, 0x62).buffer), { text: "a;b", encoding: "utf-8" }, "a byte-order mark is dropped");
  eq(I.decodeFile(Uint8Array.of(0x6a, 0xe4, 0x20, 0x80).buffer), { text: "jä €", encoding: "windows-1252" }, "bytes that are not UTF-8 are Windows-1252 (E4 is a-umlaut, 80 is the euro sign)");
  for (const [bytes, part] of [[[], "empty"], [[0xff, 0xfe, 0x61, 0x00], "UTF-16"], [[0xfe, 0xff, 0x00, 0x61], "UTF-16"], [[0x61, 0x00, 0x62], "not a text file"]]) {
    let message = "";
    try { I.decodeFile(Uint8Array.from(bytes).buffer); } catch (e) { check(e instanceof I.FileProblem, "a FileProblem"); message = e.message; }
    check(message.includes(part), `${JSON.stringify(bytes)}: ${message}`);
  }
  let big = "";
  try { I.decodeFile(new Uint8Array(1000001).fill(0x61).buffer); } catch (e) { big = e.message; }
  check(big.includes("Split") && big.includes("700 KB"), `a file over a million bytes: ${big}`);
  // the shift
  eq([I.offsetMinutes("", "minutes"), I.offsetMinutes("  ", "hours"), I.offsetMinutes("5", "minutes"), I.offsetMinutes("-2", "hours"), I.offsetMinutes("+1", "hours"), I.offsetMinutes("24", "hours"), I.offsetMinutes("-1440", "minutes"), I.offsetMinutes("0", "hours")],
    [{ minutes: 0 }, { minutes: 0 }, { minutes: 5 }, { minutes: -120 }, { minutes: 60 }, { minutes: 1440 }, { minutes: -1440 }, { minutes: 0 }], "whole minutes or hours, at most a day");
  for (const bad of ["1.5", "1,5", "abc", "25", "1441", "-1441", "1e3", "٣", "99999999"]) {
    const unit = bad === "25" ? "hours" : "minutes";
    check("message" in I.offsetMinutes(bad, unit), `${bad} (${unit}) is refused`);
  }
  // the model of the mapping
  const def = { questions: [{ id: "air_now", when: "at" }, { id: "shade", when: "after" }] };
  eq(I.modelFrom(SUGGESTED, def), { layout: "wide", columns: { air_now: 3, shade: 4 }, survey_column: null, question_column: null, answer_column: null, skipped_column: null, time_column: 2, time_format: "auto", participant_column: 1, decimal: "auto" }, "the suggestion");
  eq(I.modelFrom({ layout: "other", columns: { ghost: 1, shade: 0 }, time_format: "weird", decimal: "x" }, def), { layout: "wide", columns: {}, survey_column: null, question_column: null, answer_column: null, skipped_column: null, time_column: null, time_format: "auto", participant_column: null, decimal: "auto" }, "a suggestion that makes no sense is cleaned");
  eq(I.wireMapping(I.modelFrom(SUGGESTED, def)), { layout: "wide", columns: { air_now: 3, shade: 4 }, time_column: 2, time_format: "auto", participant_column: 1, decimal: "auto" }, "the wide mapping holds only the keys of the wide layout");
  const long = { ...I.modelFrom({}, def), layout: "long", question_column: 2, answer_column: 3, time_column: 1, time_format: "video_s", decimal: "comma" };
  eq(I.wireMapping(long), { layout: "long", survey_column: null, question_column: 2, answer_column: 3, skipped_column: null, time_column: 1, time_format: "video_s", participant_column: null, decimal: "comma" }, "the long mapping holds only the keys of the long layout");
  const m = I.modelFrom(SUGGESTED, def);
  eq(I.modelProblem(m, def), "", "the suggestion can work");
  check(I.modelProblem({ ...m, columns: {} }, def).includes("at least one column"), "no answer column chosen");
  check(I.modelProblem({ ...m, time_column: null }, def).includes("column that holds the time"), "a question asked at a moment needs the time column");
  eq(I.modelProblem({ ...m, time_column: null, columns: { shade: 4 } }, def), "", "but a question asked after the walk does not");
  check(I.modelProblem({ ...m, participant_column: 3 }, def).includes("one thing only"), "a column used twice");
  check(I.modelProblem({ ...long, question_column: null }, def).includes("column with the question"), "the long layout needs the question and the answer column");
  // the body of a request
  eq(I.wireBody({ survey: "s", text: "t", model: null }), { survey: "s", file: "t", mapping: null, offset_min: 0, rows: null, replace_batch: [], overwrite: false }, "a preview of the file only");
  eq(I.wireBody({ survey: "s", text: "t", model: m, offsetMin: -60, rows: [2, 3], replaceBatch: ["i1"], overwrite: true, revision: 4, asCommit: true }),
    { survey: "s", file: "t", mapping: I.wireMapping(m), offset_min: -60, rows: [2, 3], replace_batch: ["i1"], overwrite: true, revision: 4 }, "a commit also carries the revision");
  eq(I.wireBody({ survey: "s", text: "t", model: m, asCommit: true }).revision, null, "a commit without a known revision says null");
  // the sentence of the counts, worked out by hand
  const counts = { rowsInFile: 12, rowsReady: 9, rowsError: 2, rows: 8, answers: 31, duplicates: 0, conflicts: 0, removed: 0 };
  eq(I.countsText(counts), "The file has 12 rows; 9 can be imported; 2 have a problem and are left out. This import adds 31 answers.", "plain");
  eq(I.countsText({ ...counts, rowsInFile: 1, rowsReady: 1, rowsError: 1, answers: 1, duplicates: 1, removed: 5, conflicts: 2 }),
    "The file has 1 row; 1 can be imported; 1 has a problem and is left out. This import adds 1 answer; 1 is in the recording already; 5 from an earlier import are replaced; 2 clash with an answer that is saved already.", "with every part");
  eq([I.answerText({ q: "air_now", v: -3 }), I.answerText({ q: "q", v: true }), I.answerText({ q: "q", v: ["a", "b"] }), I.answerText({ q: "q", skipped: true, v: null }), I.answerText({ q: "q", v: "x".repeat(70) })],
    ["air_now: -3", "q: yes", "q: a; b", "q: skipped", `q: ${"x".repeat(60)} ...`], "the answers of a previewed row");
});

// ================================================================= B. the tab: the questionnaires

add("gate: without the feature in the session the tab says so and asks the server for nothing", async () => {
  const a = await api();
  const sim = fakeServer(a);
  const t = await mountTab(sim, { features: ["metrics"] });
  try {
    eq(t.state(), { available: false }, "the state");
    eq(t.text(".sv-unavailable"), "The survey part did not load; the rest works. Restart GazeWake.", "the note");
    await sleep(80);
    eq(sim.st.calls, [], "no request at all");
    t.handle.onShow();
    await sleep(40);
    eq(sim.st.calls, [], "and none when it is shown");
  } finally {
    collect(t.host);
    t.done();
  }
});

add("empty: a calm empty state with the example and 'Create the example'; opening the tab only reads, and nothing exists until it is asked for", async () => {
  const a = await api();
  const sim = fakeServer(a, { files: [] });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    eq(sim.st.calls.map((c) => `${c.m} ${c.path}`).sort(), [`GET api/rec/${RID}/survey`, "GET api/survey/list"].sort(), "opening reads the list and the answers, nothing else");
    eq(t.text(".sv-empty h4"), "No questionnaire yet", "the title");
    check(t.text(".sv-empty .sv-p").includes("short list of questions that you write as a small text file"), "what it is");
    eq(t.q(".sv-example").textContent, EXAMPLE_TEXT, "the example text, as the server sent it");
    eq([...t.q(".sv-empty").querySelectorAll("button")].map((b) => b.textContent), ["Create the example", "Write a questionnaire"], "the two ways on");
    eq(t.all(".sv-q").length, 0, "no form");
    for (const sec of t.all("section.sv-section")) check(sec.hidden || sec.querySelector(".sv-empty") || sec.querySelector(".sv-edit"), `a section that has nothing to show is hidden: ${sec.className}`);
    check(t.q('section[aria-labelledby$="-atitle"]').hidden && t.q('section[aria-labelledby$="-dtitle"]').hidden && t.q('section[aria-labelledby$="-ititle"]').hidden, "no answers, download or import section");
    eq(sim.st.calls.filter((c) => c.m === "PUT" || c.m === "POST").length, 0, "nothing was written");
    t.click(t.q(".sv-empty"), "Create the example");
    await until(() => t.state().currentId === "walk_comfort" && t.all(".sv-q").length === 5, 3000, "the example was not created and opened");
    eq(sim.st.saves, [{ sid: "walk_comfort", body: { text: EXAMPLE_TEXT, etag: null } }], "one save, of the example, as a new file");
    check(t.q(".sv-empty").hidden, "the empty state is gone");
    eq(sim.of("GET", /list$/).length, 2, "the list was read again after the save");
  });
});

add("list: the questionnaires are chosen from a list; files that cannot be used are listed with their problems and left alone", async () => {
  const a = await api();
  const second = entryOf(KINDS_DEF, 'id = "all_kinds"', "e2");
  const broken = { id: "broken_one", file: "broken_one.toml", ok: false, etag: "e3", title: "broken_one", questions: 0, after: 0, at: 0, size: 20, text: 'id = "broken_one"\nBROKEN', definition: null,
    errors: [{ line: 2, column: 5, message: "This line needs a name, an equals sign and a value.", code: "syntax", question: null }], problem: "This line needs a name, an equals sign and a value." };
  const stray = { id: null, file: "Name.TOML", ok: false, etag: null, title: null, questions: 0, after: 0, at: 0, size: 5, text: "", definition: null, errors: [{ line: null, column: null, message: "The file name must be the id of the questionnaire and .toml.", code: "bad_name", question: null }], problem: "x" };
  const sim = fakeServer(a, { files: [entryOf(EXAMPLE_DEF, EXAMPLE_TEXT, "e1"), second, broken, stray], listNotes: ["One file could not be read."] });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const pick = t.q(".sv-picker select");
    eq([...pick.options].map((o) => [o.value, o.textContent]), [["walk_comfort", "Comfort during and after the walk"], ["all_kinds", "Every kind of question"]], "only usable files can be chosen");
    eq(pick.value, "walk_comfort", "the first one is open");
    eq(t.all(".sv-q").length, 5, "its five questions");
    const problems = t.all(".sv-problem");
    eq(problems.length, 2, "both files that cannot be used are listed");
    check(problems[0].textContent.includes("broken_one.toml has a problem:") && problems[0].textContent.includes("Line 2, column 5: This line needs a name, an equals sign and a value."), `the problem by line: ${problems[0].textContent}`);
    check(problems[1].textContent.includes("Name.TOML has a problem:") && problems[1].textContent.includes("The file name must be the id"), `the stray file: ${problems[1].textContent}`);
    eq(problems[0].querySelectorAll("button").length, 1, "a file with an id can be opened in the editor");
    eq(problems[1].querySelectorAll("button").length, 0, "a file without an id can not");
    check(t.text(".sv-notes").includes("One file could not be read."), "the server's own note is shown");
    pick.value = "all_kinds";
    pick.dispatchEvent(new Event("change", { bubbles: true }));
    await until(() => t.state().currentId === "all_kinds" && t.all(".sv-q").length === 8, 3000, "the other questionnaire did not open");
    eq(sim.st.saves, [], "choosing writes nothing");
    t.click(problems[0], "Open in the editor");
    check(t.q("details.sv-edit").open && t.q(".sv-code").value === 'id = "broken_one"\nBROKEN', "the editor holds the text of the file");
    check(t.text(".sv-edit .sv-errors").includes("Line 2, column 5"), "and its problem");
  });
});

add("editor: check lists problems by line (and goes to the line), save sends the etag, a changed file is not overwritten, a new questionnaire takes its id from its text, remove asks first", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.click(t.q(".sv-picker"), "Edit the questions");
    const area = t.q(".sv-code");
    check(t.q("details.sv-edit").open, "the editor is open");
    eq(area.value, EXAMPLE_TEXT, "it holds the file as it is");
    check(t.text(".sv-edit-body .sv-hint").includes("Please do not ask for names"), "the editor says so");
    // check: a problem on line 2
    const edited = EXAMPLE_TEXT.replace('title = "Comfort during and after the walk"', "BROKEN");
    area.value = edited;
    area.dispatchEvent(new Event("input", { bubbles: true }));
    t.click(t.q(".sv-edit-body"), "Check");
    await until(() => t.q(".sv-edit .sv-errors li"), 3000, "no problem was listed");
    eq(sim.st.checks, [{ text: edited }], "the text was sent to the check");
    eq(t.text(".sv-edit .sv-errors li span"), "Line 2, column 5: This line needs a name, an equals sign and a value.", "the problem by line and column");
    eq(t.text(".sv-edit-body > .sv-status"), "1 problem found.", "and how many");
    t.click(t.q(".sv-errors"), "Go to this line");
    eq([document.activeElement === area, area.selectionStart], [true, EXAMPLE_TEXT.indexOf("\n") + 1], "the caret is at the start of line 2");
    // a text without problems
    area.value = EXAMPLE_TEXT;
    t.click(t.q(".sv-edit-body"), "Check");
    await until(() => /No problems found/.test(t.text(".sv-edit-body > .sv-status")), 3000, "no all-clear");
    eq(t.text(".sv-edit-body > .sv-status"), "No problems found: 5 questions (4 after the walk, 1 at a moment).", "the all-clear with the numbers of the server");
    eq(t.all(".sv-edit .sv-errors li").length, 0, "no problem is left on the screen");
    eq(sim.st.saves, [], "checking saves nothing");
    // save: the etag the page loaded travels with the text
    const changed = `${EXAMPLE_TEXT}\n# a note`;
    area.value = changed;
    t.click(t.q(".sv-edit-body"), "Save questions");
    await until(() => sim.st.saves.length === 1 && t.text(".sv-edit-body > .sv-status").startsWith("Saved"), 3000, "not saved");
    eq(sim.st.saves[0], { sid: "walk_comfort", body: { text: changed, etag: "e1" } }, "the save carries the etag of the file as it was loaded");
    // the next save carries the NEW etag
    area.value = `${changed}\n# two`;
    t.click(t.q(".sv-edit-body"), "Save questions");
    await until(() => sim.st.saves.length === 2 && t.q(".sv-edit-body > .sv-status").dataset.state === "saved", 3000, "no second save");
    eq(sim.st.saves[1].body.etag, "e2", "the etag the server gave for the first save");
    // somebody changed the file in Notepad: 409, the text stays, the newer file can be loaded
    sim.st.entries[0] = { ...sim.st.entries[0], etag: "e9", text: "NEWER" };
    area.value = `${changed}\n# three`;
    t.click(t.q(".sv-edit-body"), "Save questions");
    await until(() => /changed outside GazeWake/.test(t.text(".sv-edit-body > .sv-status")), 3000, `no sign of the changed file: ${t.text(".sv-edit-body > .sv-status")}`);
    check(t.text(".sv-edit-body > .sv-status").includes("Your text is still in the box"), "it says the text is kept");
    eq(area.value, `${changed}\n# three`, "the text is still there");
    t.click(t.q(".sv-edit-body"), "Load the newer file");
    await until(() => area.value === "NEWER", 3000, "the newer file was not loaded");
    area.value = EXAMPLE_TEXT;
    t.click(t.q(".sv-edit-body"), "Save questions");
    await until(() => sim.st.saves.length === 4, 3000, "no save after loading");
    eq(sim.st.saves[3].body.etag, "e9", "now with the etag of the newer file");
    // a questionnaire that is not saved yet: the id comes from its text
    t.click(t.q(".sv-picker"), "New questionnaire");
    eq(area.value, EXAMPLE_TEXT, "a new one starts from the example");
    area.value = 'title = "No id here"';
    t.click(t.q(".sv-edit-body"), "Save questions");
    check(/line like\s+id = "my_questionnaire"/.test(t.text(".sv-edit-body > .sv-status")), "a text without an id is not sent");
    eq(sim.st.saves.length, 4, "nothing was sent");
    area.value = 'id = "my_form"\ntitle = "Mine"';
    t.click(t.q(".sv-edit-body"), "Save questions");
    await until(() => sim.st.saves.length === 5, 3000, "the new questionnaire was not saved");
    eq(sim.st.saves[4], { sid: "my_form", body: { text: 'id = "my_form"\ntitle = "Mine"', etag: null } }, "a new file: etag null, the id of the text in the address");
    await until(() => t.state().currentId === "my_form", 3000, "the new questionnaire did not open");
    // remove: asks first
    const removeWrap = [...t.q(".sv-edit-body").querySelectorAll(".sv-actions")].find((w) => w.textContent.includes("Remove this questionnaire"));
    t.click(removeWrap, "Remove this questionnaire");
    check(removeWrap.textContent.includes("renamed, not deleted"), "it says what removing does");
    t.click(removeWrap, "Keep it");
    eq(sim.st.saves.length, 5, "'Keep it' removes nothing");
    t.click(removeWrap, "Remove this questionnaire");
    t.click(removeWrap, "Yes, remove it");
    await until(() => sim.st.saves.length === 6, 3000, "no removal");
    eq(sim.st.saves[5], { sid: "my_form", body: { etag: sim.st.saves[4] && "e" + sim.st.etag, remove: true } }, "the removal carries the etag");
    await until(() => !sim.st.entries.some((e) => e.id === "my_form") && t.state().currentId !== "my_form", 3000, "the questionnaire is still open");
  });
});

add("editor: a text with problems is refused by the server and the problems are shown by line", async () => {
  const a = await api();
  const sim = fakeServer(a, { files: [] });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    t.click(t.q(".sv-empty"), "Write a questionnaire");
    const area = t.q(".sv-code");
    area.value = 'id = "oops"\nBROKEN';
    t.click(t.q(".sv-edit-body"), "Save questions");
    await until(() => t.q(".sv-edit .sv-errors li"), 3000, "the problem was not listed");
    eq(t.text(".sv-edit .sv-errors li span"), "Line 2, column 5: This line needs a name, an equals sign and a value.", "the problem of the server by line");
    eq(t.text(".sv-edit-body > .sv-status"), "The questionnaire has problems. Fix them and save again.", "its own sentence, word for word");
    eq(sim.st.entries.length, 0, "nothing was created");
    eq(t.state().currentId, null, "and nothing opened");
  });
});

// ================================================================= C. the tab: the form and the answers

add("form: every kind of question gets its control; a radio group has a name of its own; a wide scale is a number field; free text says 'Please do not type names.'", async () => {
  const a = await api();
  const sim = fakeServer(a, { files: [entryOf(KINDS_DEF, 'id = "all_kinds"', "e1")] });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const names = (b) => [...new Set([...b.querySelectorAll('input[type="radio"]')].map((r) => r.name))];
    const s7 = t.block("q_scale7");
    eq([...s7.querySelectorAll('input[type="radio"]')].map((r) => r.value), ["1", "2", "3", "4", "5", "6", "7"], "a scale from 1 to 7: seven radio buttons");
    eq(names(s7).length, 1, "in one group, so that the arrow keys move inside it");
    const wide = t.block("q_wide");
    eq(wide.querySelectorAll('input[type="radio"]').length, 0, "a scale of 201 steps has no 201 radio buttons");
    const field = wide.querySelector('input[type="number"]');
    eq([field.min, field.max, field.step], ["-100", "100", "1"], "it is a number field with the limits");
    check(wide.textContent.includes("-100: Lowest - 100: Highest"), "and the words at its ends");
    eq(t.block("q_pick4").querySelectorAll('input[type="radio"]').length, 4, "four choices: radio buttons");
    const sel = t.block("q_pick10").querySelector("select");
    eq([...sel.options].map((o) => o.textContent).slice(0, 3), ["Choose an answer", "A1", "A2"], "ten choices: a list with a first line that chooses nothing");
    eq(t.block("q_many").querySelectorAll('input[type="checkbox"]').length, 3, "several answers: check boxes");
    const groups = [...t.all('input[type="radio"]')].map((r) => r.name);
    const distinct = new Set(groups);
    eq([distinct.size, groups.length], [3, 13], "three groups of radio buttons (7, 4 and the 2 of the open yes/no sheet) with a name each");
    // a question asked at a moment: a button, and a sheet with the control
    const num = t.block("q_num");
    eq([...num.querySelectorAll("button")].map((b) => b.textContent), ["Answer at this moment"], "a question at a moment shows one button");
    t.click(num, "Answer at this moment");
    eq(num.querySelector(".sv-sheet input[type=number]").step, "any", "a number: any step");
    const yn = t.block("q_yn");
    t.click(yn, "Answer at this moment");
    eq([...yn.querySelectorAll(".sv-sheet input[type=radio]")].map((r) => r.value), ["yes", "no"], "yes or no");
    const tx = t.block("q_text");
    t.click(tx, "Answer at this moment");
    const area = tx.querySelector(".sv-sheet textarea");
    eq(area.maxLength, 20, "free text holds what the questionnaire says");
    check(tx.textContent.includes("Please do not type names.") && tx.textContent.includes("At most 20 characters."), "free text says 'Please do not type names.' and the limit");
    eq(t.all(".sv-sheet").length, 3, "three sheets are open, each with its own moment");
    // two tabs on one page: the groups do not mix
    const second = await mountTab(fakeServer(a, { files: [entryOf(KINDS_DEF, 'id = "all_kinds"', "e1")] }), {});
    try {
      await second.ready();
      const other = new Set([...second.all('input[type="radio"]')].map((r) => r.name));
      eq([...other].filter((n) => distinct.has(n)), [], "another tab has other group names");
    } finally {
      second.done();
    }
  });
});

add("after the walk: choosing sends nothing; Save answer sends ONE request with the revision; a second save replaces by id; Skip and Delete; a wrong number is refused here", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const shade = t.block("shade");
    t.radio(shade, "Most of it");
    t.radio(shade, "Some of it");
    t.radio(shade, "Most of it");
    await sleep(60);
    eq(sim.puts().length, 0, "choosing (arrowing through a group) sends nothing");
    eq(t.text(".sv-form .sv-q[data-q=shade] .sv-q-state"), "Not answered yet. This question is marked as needed. You changed the answer: press Save answer to keep it.", "the state line");
    eq(t.text(".sv-missing"), "1 question that is marked as needed has no answer yet. This is a reminder only; nothing is blocked.", "the reminder");
    t.click(shade, "Save answer");
    await until(() => t.state().revision === 1, 3000, "not saved");
    eq(sim.st.writes, [{ revision: 0, survey: "walk_comfort", set: [{ q: "shade", t_ms: null, v: "Most of it" }], remove: [] }], "one request: the revision the page knew, the survey, one answer without an id");
    eq([t.status().dataset.state, t.status().textContent], ["saved", "Saved."], "the state line says Saved");
    check(t.events.some((e) => e.level === "info" && e.text === "Saved."), "and so does the status line of the page");
    eq(t.text(".sv-q[data-q=shade] .sv-q-state"), "Saved answer: Most of it", "the question says what is saved");
    eq([shade.dataset.answered, shade.dataset.missing], ["true", "false"], "marked as answered");
    check(t.q(".sv-missing").hidden, "the reminder is gone");
    eq(t.all(".sv-answer").length, 1, "one saved answer in the list");
    check(t.text(".sv-answer").includes("How much of the walk was in the shade?") && t.text(".sv-answer").includes("Most of it") && t.text(".sv-answer").includes("After the walk"), `the row: ${t.text(".sv-answer")}`);
    // a second save replaces: it carries the id the server made and the new revision
    t.radio(shade, "Some of it");
    t.click(shade, "Save answer");
    await until(() => t.state().revision === 2, 3000, "no second save");
    eq(sim.st.writes[1], { revision: 1, survey: "walk_comfort", set: [{ q: "shade", t_ms: null, v: "Some of it", id: "00000001" }], remove: [] }, "the second save names the answer it replaces");
    eq(sim.st.answers.length, 1, "the server still has one answer for the question");
    // yes or no: false is an answer
    const rest = t.block("rest_stop");
    t.radio(rest, "no");
    t.click(rest, "Save answer");
    await until(() => t.state().revision === 3, 3000, "yes/no not saved");
    eq(sim.st.writes[2].set, [{ q: "rest_stop", t_ms: null, v: false }], "'No' is false, not an empty answer");
    eq(t.text(".sv-q[data-q=rest_stop] .sv-q-state"), "Saved answer: No", "shown as No");
    // a number outside the limits is refused here, with the limits in words
    const water = t.block("water_dl");
    const input = water.querySelector("input[type=number]");
    eq([input.min, input.max], ["0", "50"], "the limits of the question");
    t.type(input, "60");
    t.click(water, "Save answer");
    await sleep(40);
    eq(sim.puts().length, 3, "nothing was sent");
    eq(water.querySelector(".sv-error").textContent, "Type a number from 0 to 50.", "the sentence");
    t.type(input, "");
    t.click(water, "Save answer");
    eq(water.querySelector(".sv-error").textContent, "Type a number first.", "an empty field is not zero");
    t.type(input, "12.5");
    check(water.querySelector(".sv-error").hidden, "typing takes the message away");
    t.click(water, "Save answer");
    await until(() => t.state().revision === 4, 3000, "number not saved");
    eq(sim.st.writes[3].set, [{ q: "water_dl", t_ms: null, v: 12.5 }], "a number is a number");
    eq(t.text(".sv-q[data-q=water_dl] .sv-q-state"), "Saved answer: 12.5 dl", "with its unit");
    // free text: trimmed, never empty
    const note = t.block("comments");
    t.click(note, "Save answer");
    eq(note.querySelector(".sv-error").textContent, "Type an answer first, or skip the question.", "empty text");
    check(note.textContent.includes("Please do not type names."), "the question says it");
    note.querySelector("textarea").value = "  Shady near the lake  ";
    note.querySelector("textarea").dispatchEvent(new Event("input", { bubbles: true }));
    t.click(note, "Save answer");
    await until(() => t.state().revision === 5, 3000, "text not saved");
    eq(sim.st.writes[4].set, [{ q: "comments", t_ms: null, v: "Shady near the lake" }], "the text without the spaces around it");
    // skip replaces the answer by a skipped one
    t.click(note, "Skip");
    await until(() => t.state().revision === 6, 3000, "skip not saved");
    eq(sim.st.writes[5].set, [{ q: "comments", t_ms: null, v: null, skipped: true, id: sim.st.answers.find((x) => x.q === "comments").id }], "a skipped question is v null and skipped");
    eq(t.text(".sv-q[data-q=comments] .sv-q-state"), "Saved: skipped.", "shown as skipped");
    // delete
    t.click(shade, "Delete answer");
    await until(() => t.state().revision === 7, 3000, "delete not saved");
    eq(sim.st.writes[6], { revision: 6, survey: "walk_comfort", set: [], remove: ["00000001"] }, "the delete names the answer");
    eq([...shade.querySelectorAll('input[type="radio"]')].some((r) => r.checked), false, "the choice is cleared");
    eq(t.text(".sv-q[data-q=shade] .sv-q-state"), "Not answered yet. This question is marked as needed.", "and it says so");
    eq(sim.st.maxInflight, 1, "one request at a time");
  });
});

add("at a moment: the moment is taken when the sheet OPENS, kept while the person answers and when a save fails; pressing the button again takes the new moment; an edit keeps its own", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, { at: 5000 }, async (t) => {
    await t.ready();
    const air = t.block("air_now");
    t.click(air, "Answer at this moment");
    eq(t.text(".sv-sheet-time"), "Moment: 00:05.000 in the video (10:00:05 on the clock)", "the moment of the press");
    t.clock.seek(9000, "test");                                       // the person looks around while they think
    t.radio(air, "2");
    t.click(air, "Save answer");
    await until(() => t.state().revision === 1, 3000, "not saved");
    eq(sim.st.writes[0], { revision: 0, survey: "walk_comfort", set: [{ q: "air_now", t_ms: 5000, v: 2 }], remove: [] }, "saved at 5000 ms, not at the 9000 ms of the clock when Save was pressed");
    eq(air.querySelectorAll(".sv-sheet").length, 0, "the sheet is closed");
    check(t.text(".sv-answer").includes("00:05.000 in the video (10:00:05 on the clock)") && t.text(".sv-answer").includes("Right now, how warm"), `the row: ${t.text(".sv-answer")}`);
    eq(t.text(".sv-q[data-q=air_now] .sv-q-state"), "1 answer at a moment: see the list below.", "the question counts its answers");
    // the button again with the sheet open: the moment of THIS press
    t.click(air, "Answer at this moment");
    eq(t.text(".sv-sheet-time"), "Moment: 00:09.000 in the video (10:00:09 on the clock)", "the clock was at 9000 ms");
    t.clock.seek(12345.678, "test");
    t.click(air, "Answer at this moment");
    eq(t.all(".sv-sheet").length, 1, "still one sheet");
    eq(t.text(".sv-sheet-time"), "Moment: 00:12.345 in the video (10:00:12 on the clock)", "pressing again takes the new moment (the video shows whole milliseconds)");
    t.radio(air, "-1");
    t.click(air, "Save answer");
    await until(() => t.state().revision === 2, 3000, "second not saved");
    eq(sim.st.writes[1].set, [{ q: "air_now", t_ms: 12345.678, v: -1 }], "the time as the clock had it, and a vote of -1 stays -1");
    eq(t.all(".sv-answer").length, 2, "two answers at moments of the same question");
    // edit the first: it keeps ITS moment, the clock is somewhere else
    const first = t.all(".sv-answer")[0];
    t.click(first, "Edit");
    eq(t.text(".sv-sheet-time"), "Moment: 00:05.000 in the video (10:00:05 on the clock)", "the sheet of an edit shows the moment of the answer");
    check([...air.querySelectorAll("input[type=radio]")].find((r) => r.checked).value === "2", "with the answer in it");
    t.radio(air, "1");
    t.click(air, "Save change");
    await until(() => t.state().revision === 3, 3000, "edit not saved");
    eq(sim.st.writes[2].set, [{ q: "air_now", t_ms: 5000, v: 1, id: "00000001" }], "the change names the answer and keeps its moment");
    // a failed save keeps the sheet, the typed answer and the moment
    t.clock.seek(20000, "test");
    t.click(air, "Answer at this moment");
    t.radio(air, "3");
    sim.st.faults.set("put", new (await api()).ApiError("GazeWake had a problem saving the survey. Check that the disk has room and the folder is still there, then try again.", 500));
    t.click(air, "Save answer");
    await until(() => t.status().dataset.state === "error", 3000, "no sign of the failure");
    eq(t.status().textContent, "Could not save. GazeWake had a problem saving the survey. Check that the disk has room and the folder is still there, then try again.", "the state line says so, with the sentence of the page");
    eq(air.querySelector(".sv-sheet .sv-error").textContent, "GazeWake had a problem saving the survey. Check that the disk has room and the folder is still there, then try again.", "and the sheet");
    eq([air.querySelectorAll(".sv-sheet").length, [...air.querySelectorAll("input[type=radio]")].find((r) => r.checked).value, t.text(".sv-sheet-time")], [1, "3", "Moment: 00:20.000 in the video (10:00:20 on the clock)"], "the sheet, the answer and the moment are still there");
    check(t.events.some((e) => e.level === "warn" && e.text.startsWith("Could not save.")), "the status line of the page warns");
    t.clock.seek(30000, "test");
    t.click(air, "Save answer");
    await until(() => t.state().revision === 4, 3000, "the retry did not work");
    eq(sim.st.writes.slice(-2).map((w) => [w.revision, w.set[0].t_ms, w.set[0].v]), [[3, 20000, 3], [3, 20000, 3]], "the retry sends the same revision, moment and answer");
    check(t.status().dataset.state === "saved", "and says Saved");
  });
});

add("at a moment: while the first answer is on its way to the server the button 'Answer at this moment' is switched off (a second press would only change the label of a sheet that is about to close); it is on again when the save ends, also when it fails", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, { at: 5000 }, async (t) => {
    await t.ready();
    const air = t.block("air_now");
    const open = t.btn(air, "Answer at this moment");
    check(!open.disabled, "the button is on to begin with");
    let release;
    sim.st.held.set("put", new Promise((r) => { release = r; }));
    t.click(air, "Answer at this moment");
    t.radio(air, "2");
    t.click(air, "Save answer");
    await until(() => t.status().dataset.state === "saving", 2000, "no Saving");
    check(open.disabled, "the button that opens a sheet is switched off while the answer is on its way");
    open.click();                                                     // (a click on a switched-off button does nothing)
    eq(t.all(".sv-sheet").length, 1, "still the one sheet, saving");
    release();
    await until(() => t.state().revision === 1 && !t.state().saving, 3000, "not saved");
    check(!open.disabled, "the button is on again when the answer is saved");
    eq([t.all(".sv-sheet").length, sim.st.writes.length], [0, 1], "the sheet is closed and exactly one write was sent");
    // a save that fails: the sheet stays, and the button is on again (the person may cancel and start again)
    t.clock.seek(9000, "test");
    t.click(air, "Answer at this moment");
    t.radio(air, "-1");
    sim.st.faults.set("put", new (await api()).ApiError("GazeWake had a problem saving the survey. Check that the disk has room and the folder is still there, then try again.", 500));
    t.click(air, "Save answer");
    await until(() => t.status().dataset.state === "error", 3000, "no sign of the failure");
    check(!open.disabled, "the button is on again after a failed save");
    eq(t.all(".sv-sheet").length, 1, "and the sheet with the typed answer is still there");
  });
});

add("at a moment: Edit on another answer never replaces a sheet that is on its way to the server or has an answer written in it (the save that ends later touched the wrong sheet and the typed answer was lost)", async () => {
  const a = await api();
  const sim = fakeServer(a, { answers: [{ sid: "walk_comfort", id: "00000001", q: "air_now", t_ms: 5000, v: 2, src: "viewer" }, { sid: "walk_comfort", id: "00000002", q: "air_now", t_ms: 9000, v: -1, src: "viewer" }], revision: 2 });
  await withTab(sim, { at: 30000 }, async (t) => {
    await t.ready();
    const air = t.block("air_now");
    const FINISH = "Save or cancel the answer you are writing before you open another.";
    // (1) the first answer is being saved: Edit on the second changes nothing, and the sheet that ends is the sheet that was saved
    const [first, second] = t.all(".sv-answer");
    t.click(first, "Edit");
    t.radio(air, "3");
    let release;
    sim.st.held.set("put", new Promise((r) => { release = r; }));
    t.click(air, "Save change");
    await until(() => t.status().dataset.state === "saving", 2000, "no Saving");
    t.click(second, "Edit");
    eq(t.all(".sv-sheet").length, 1, "still the one sheet, the one that is being saved");
    eq(air.querySelector(".sv-sheet .sv-error").textContent, FINISH, "and it says why nothing else opened");
    eq(air.querySelector(".sv-sheet-time").textContent.startsWith("Moment: 00:05.000"), true, "it is the sheet of the first answer");
    release();
    await until(() => t.state().revision === 3 && !t.state().saving, 3000, "not saved");
    eq(t.all(".sv-sheet").length, 0, "the sheet of the saved answer is closed");
    eq(sim.st.writes[0].set, [{ q: "air_now", t_ms: 5000, v: 3, id: "00000001" }], "the write is the first answer, changed");
    // (2) a new answer is half written: Edit on a saved answer leaves it, its moment and its choice alone
    t.clock.seek(20000, "test");
    t.click(air, "Answer at this moment");
    t.radio(air, "2");
    t.click(t.all(".sv-answer")[0], "Edit");
    eq(t.all(".sv-sheet").length, 1, "one sheet");
    eq([air.querySelector(".sv-sheet-time").textContent.startsWith("Moment: 00:20.000"), [...air.querySelectorAll("input[type=radio]")].find((r) => r.checked).value], [true, "2"], "the new answer, with its moment and the choice");
    eq(air.querySelector(".sv-sheet .sv-error").textContent, FINISH, "and the sentence says why");
    // an untouched sheet is replaced without a word, and a cancelled one makes room
    t.click(air.querySelector(".sv-sheet"), "Cancel");
    t.click(t.all(".sv-answer")[0], "Edit");
    eq(air.querySelector(".sv-sheet-time").textContent.startsWith("Moment: 00:05.000"), true, "after Cancel the edit opens");
    t.click(t.all(".sv-answer")[1], "Edit");
    eq([t.all(".sv-sheet").length, air.querySelector(".sv-sheet-time").textContent.startsWith("Moment: 00:09.000")], [1, true], "a sheet with nothing typed in it is replaced by the one asked for");
  });
});

add("keys: the keyboard focus is back on the button that was pressed when its answer is saved (a button that is switched off drops the focus to the page, where the arrows, digits, A, G and S belong to the player)", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    for (const [qid, label, pick] of [["rest_stop", "Save answer", "yes"], ["shade", "Skip", null]]) {
      const block = t.block(qid);
      if (pick) t.radio(block, pick);
      const button = t.btn(block, label);
      button.focus();
      check(document.activeElement === button, `the page cannot give ${label} the focus here`);
      let release;
      sim.st.held.set("put", new Promise((r) => { release = r; }));
      const before = t.state().revision;
      button.click();
      await until(() => t.status().dataset.state === "saving", 2000, "no Saving");
      await sleep(120);                                               // the browser moves the focus off a switched-off button when it next draws the page
      release();
      await until(() => t.state().revision === before + 1 && !t.state().saving, 3000, "not saved");
      check(document.activeElement === button, `${label}: the focus is on ${document.activeElement && (document.activeElement.tagName + "." + document.activeElement.className)}, not on the button`);
    }
    // the person clicked somewhere else while the answer was on its way: the focus is not taken from there
    {
      const block = t.block("rest_stop");
      t.radio(block, "no");
      const button = t.btn(block, "Save answer");
      button.focus();
      let release;
      sim.st.held.set("put", new Promise((r) => { release = r; }));
      const before = t.state().revision;
      button.click();
      await until(() => t.status().dataset.state === "saving", 2000, "no Saving");
      await sleep(120);
      document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
      release();
      await until(() => t.state().revision === before + 1 && !t.state().saving, 3000, "not saved");
      check(document.activeElement !== button, "the focus was pulled back to the button although the person had clicked elsewhere");
    }
    // a sheet: a save that fails leaves the focus on Save answer
    t.click(t.block("air_now"), "Answer at this moment");
    t.radio(t.block("air_now"), "1");
    const save = t.btn(t.block("air_now"), "Save answer");
    save.focus();
    sim.st.faults.set("put", new (await api()).ApiError("GazeWake had a problem saving the survey. Check that the disk has room and the folder is still there, then try again.", 500));
    let hold;
    sim.st.held.set("put", new Promise((r) => { hold = r; }));
    save.click();
    await until(() => t.status().dataset.state === "saving", 2000, "no Saving");
    await sleep(120);
    hold();
    await until(() => t.status().dataset.state === "error", 3000, "no sign of the failure");
    check(document.activeElement === save, "after a failed save the focus is on Save answer");
  });
});

add("accessibility and privacy: the ends of a scale are said by its first and last button, the sheet is described by its moment, and the text box does not use a spelling service of the browser", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, { at: 5000 }, async (t) => {
    await t.ready();
    const air = t.block("air_now");
    t.click(air, "Answer at this moment");
    const radios = [...air.querySelectorAll('.sv-sheet input[type="radio"]')];
    eq(radios.map((r) => r.getAttribute("aria-label")), ["-3: Much too cool", null, null, null, null, null, "3: Much too warm"], "only the two ends carry the words of the questionnaire");
    eq(air.querySelector(".sv-scale-ends").getAttribute("aria-hidden"), "true", "the same words on the page are not read twice");
    const sheet = air.querySelector(".sv-sheet");
    const time = sheet.querySelector(".sv-sheet-time");
    check(time.id !== "" && sheet.getAttribute("aria-describedby") === time.id, "the group of the sheet is described by its moment");
    const area = t.block("comments").querySelector("textarea");
    eq([area.spellcheck, area.getAttribute("autocomplete")], [false, "off"], "no spelling service, no autofill");
  });
});

add("saving: a questionnaire that was edited behind the open page: the refusal is explained, the list is read again, the form is built again and the person is told to answer again", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const def = clone(EXAMPLE_DEF);
    def.questions = def.questions.filter((q) => q.id !== "rest_stop");
    sim.st.entries = [entryOf(def, `${EXAMPLE_TEXT}\n# edited in another program`, "e9")];
    t.radio(t.block("rest_stop"), "yes");
    t.click(t.block("rest_stop"), "Save answer");
    const CHANGED = "The questionnaire was changed after this page loaded, so the form was loaded again. Please answer again.";
    await until(() => t.status().textContent === CHANGED, 3000, `no explanation: ${t.status().textContent}`);
    check(!t.q('.sv-q[data-q="rest_stop"]'), "the question that is gone is not in the form any more");
    check(t.q('.sv-q[data-q="shade"]'), "the others are");
    eq(sim.st.writes.length, 1, "only the one refused write was sent");
    check(t.events.some((e) => e.level === "warn" && e.text === CHANGED), "the status line of the page says so too");
    // a refusal that has nothing to do with a changed file is not blamed on one
    sim.st.faults.set("put", new (await api()).ApiError("That is not one of the listed choices.", 400, { error: "That is not one of the listed choices.", code: "not_a_choice" }));
    t.radio(t.block("shade"), "Some of it");
    t.click(t.block("shade"), "Save answer");
    await until(() => t.status().dataset.state === "error", 3000, "no sign of the refusal");
    eq(t.status().textContent, "Could not save. That is not one of the listed choices.", "the sentence of the server, unchanged, when the file is the same");
  });
});

add("the questionnaire file changes only in a comment: the form keeps what was typed and the open sheet; a changed question builds the form again and says that typed answers were cleared", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, { at: 5000 }, async (t) => {
    await t.ready();
    const area = t.block("comments").querySelector("textarea");
    t.type(area, "typed words");
    t.click(t.block("air_now"), "Answer at this moment");
    t.radio(t.block("air_now"), "2");
    sim.st.entries = [entryOf(EXAMPLE_DEF, `${EXAMPLE_TEXT}\n# only a note`, "e2")];                  // the same questions, a new etag
    const listsBefore = sim.st.counts.get("list") || 0;
    t.handle.onShow();
    await until(() => (sim.st.counts.get("list") || 0) > listsBefore && !t.state().saving, 3000, "the list was not read again");
    await sleep(80);
    eq([t.block("comments").querySelector("textarea") === area, area.value, t.all(".sv-sheet").length], [true, "typed words", 1], "the same box with the same words, and the sheet is still open");
    eq([[...t.block("air_now").querySelectorAll("input[type=radio]")].find((r) => r.checked).value, t.status().dataset.state === "conflict"], ["2", false], "the choice is kept and nothing is said");
    // a question that changed: the form is built again and the person is told
    const def = clone(EXAMPLE_DEF);
    def.questions = def.questions.map((q) => (q.id === "shade" ? { ...q, choices: ["None", "Some", "Most", "All"] } : q));
    sim.st.entries = [entryOf(def, `${EXAMPLE_TEXT}\n# shade changed`, "e3")];
    const lists = sim.st.counts.get("list") || 0;
    t.handle.onShow();
    await until(() => (sim.st.counts.get("list") || 0) > lists && t.status().dataset.state === "conflict", 3000, `no sentence about the cleared answers: ${t.status().textContent}`);
    eq(t.status().textContent, "The questionnaire was changed, so the form was built again. Answers that you had typed but not saved were cleared.", "the sentence");
    eq([t.block("comments").querySelector("textarea").value, t.all(".sv-sheet").length], ["", 0], "the form is new");
  });
});

add("jump: the button moves the playhead with clock.seek and says nothing on the bus (no 'select', so the annotation lane is not asked)", async () => {
  const a = await api();
  const sim = fakeServer(a, { answers: [{ sid: "walk_comfort", id: "00000001", q: "air_now", t_ms: 5000, v: 2, src: "viewer" }, { sid: "walk_comfort", id: "00000002", q: "shade", t_ms: null, v: "Some of it", src: "viewer" }], revision: 2 });
  await withTab(sim, { at: 30000 }, async (t) => {
    await t.ready();
    const rows = t.all(".sv-answer");
    eq(rows.length, 2, "two saved answers");
    eq([...rows[1].querySelectorAll("button")].filter((b) => !b.hidden).map((b) => b.textContent), ["Edit", "Delete"], "a question asked once has no moment to jump to");
    const events = [];
    t.bus.addEventListener("select", (e) => events.push(e.detail));
    t.bus.addEventListener("annotation:add", (e) => events.push(e.detail));
    t.bus.addEventListener("annotations:changed", (e) => events.push(e.detail));
    t.click(rows[0], "Jump to this moment");
    eq(t.seeks, [{ t: 5000, source: "survey" }], "one seek, to the moment of the answer");
    eq(t.clock.t, 5000, "the playhead is there");
    eq([t.selects, events], [[], []], "no 'select', no annotation event");
    t.click(rows[0], "Edit");
    t.seeks.length = 0;
    t.click(t.q(".sv-sheet"), "Cancel");
    eq([t.seeks, t.all(".sv-sheet").length], [[], 0], "editing and cancelling do not move the playhead");
  });
});

add("saving: the state line says Saving, then Saved; one write at a time, each with the revision the answer before it brought; nothing is sent before the answers are loaded", async () => {
  const a = await api();
  // two saves pressed while the first is on its way
  let sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    let release;
    sim.st.held.set("put", new Promise((r) => { release = r; }));
    t.radio(t.block("rest_stop"), "yes");
    t.click(t.block("rest_stop"), "Save answer");
    t.radio(t.block("shade"), "Most of it");
    t.click(t.block("shade"), "Save answer");
    await until(() => t.status().dataset.state === "saving", 2000, "no Saving");
    eq(t.status().textContent, "Saving ...", "the words");
    await sleep(80);
    eq(sim.puts().length, 1, "the second save waits for the first");
    release();
    await until(() => sim.puts().length === 2 && t.state().revision === 2 && !t.state().saving, 3000, "both were not saved");
    eq(sim.st.writes.map((w) => [w.revision, w.set[0].q]), [[0, "rest_stop"], [1, "shade"]], "the second carries the revision the first brought");
    eq(sim.st.maxInflight, 1, "never two writes at the same time");
    eq(t.status().textContent, "Saved.", "Saved at the end");
  });
  // the answers are not loaded yet: nothing is sent, and the sentence says why
  sim = fakeServer(a);
  let release;
  sim.st.held.set("doc", new Promise((r) => { release = r; }));
  const t = await mountTab(sim, {});
  try {
    await until(() => t.state().currentId === "walk_comfort", 3000, "the form did not open");
    eq(t.state().docState, "loading", "the answers are still on their way");
    t.radio(t.block("shade"), "Most of it");
    t.click(t.block("shade"), "Save answer");
    await sleep(50);
    eq(sim.puts().length, 0, "nothing is sent without a revision");
    eq(t.block("shade").querySelector(".sv-error").textContent, "The saved answers of this recording are not loaded yet, so nothing was saved. Wait a moment and try again.", "and it says why");
    release();
    await t.ready();
    t.click(t.block("shade"), "Save answer");
    await until(() => sim.puts().length === 1, 3000, "the save after loading");
    eq(sim.st.writes[0].revision, 0, "now it is sent");
  } finally {
    collect(t.host);
    t.done();
  }
});

add("saved elsewhere: a 409 loads the newer answers, says so, and does NOT replay the change; the typed answer stays and the next Save uses the new revision", async () => {
  const a = await api();
  const sim = fakeServer(a, { answers: [{ sid: "walk_comfort", id: "0000000a", q: "rest_stop", t_ms: null, v: true, src: "viewer" }], revision: 3 });
  sim.st.nextId = 11;
  await withTab(sim, {}, async (t) => {
    await t.ready();
    eq(t.state().revision, 3, "the page knows revision 3");
    // somebody else saves meanwhile
    sim.st.answers.push({ sid: "walk_comfort", id: "0000000b", q: "shade", t_ms: null, v: "Almost none", src: "viewer" });
    sim.st.revision = 5;
    const water = t.block("water_dl");
    t.type(water.querySelector("input[type=number]"), "7");
    t.click(water, "Save answer");
    await until(() => t.status().dataset.state === "conflict", 3000, "no sign of the clash");
    check(t.status().textContent.startsWith("Saved elsewhere."), t.status().textContent);
    check(t.status().textContent.includes("Your last change was not saved: please make it again."), "it says the change was not saved");
    eq(sim.puts().length, 1, "the change was not sent again by itself");
    eq(sim.st.writes[0].revision, 3, "it was sent with the revision the page knew");
    eq(t.state().revision, 5, "the newer answers were loaded");
    check(t.text(".sv-list").includes("Almost none"), "and shown");
    eq(water.querySelector("input[type=number]").value, "7", "what the person typed is still there");
    check(water.querySelector(".sv-error").hidden, "no error under the question");
    check(t.events.some((e) => e.level === "warn" && e.text.startsWith("Saved elsewhere.")), "the status line of the page warns");
    t.click(water, "Save answer");
    await until(() => t.state().revision === 6, 3000, "the second try did not work");
    eq(sim.st.writes[1].revision, 5, "the second try carries the new revision");
    eq(sim.st.writes[1].set, [{ q: "water_dl", t_ms: null, v: 7 }], "the same answer");
  });
});

add("flags: an answer to a question that is gone or no longer fits is kept, flagged and can be deleted; imported answers say so", async () => {
  const a = await api();
  const answers = [
    { sid: "walk_comfort", id: "00000001", q: "shade", t_ms: null, v: "Not a label any more", src: "viewer" },
    { sid: "walk_comfort", id: "00000002", q: "ghost", t_ms: null, v: 5, src: "import", batch: "i1" },
    { sid: "walk_comfort", id: "00000003", q: "air_now", t_ms: 7000, v: 3, src: "import", batch: "i1" },
  ];
  const sim = fakeServer(a, { answers, revision: 3, misfit: (x) => x.id === "00000001" });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const rows = t.all(".sv-answer");
    eq(rows.length, 3, "all three are listed");
    eq(rows.map((r) => r.querySelector(".sv-answer-q").textContent), ["Right now, how warm or cool is the air around you?", "How much of the walk was in the shade?", "Question ghost"], "in the order of the questionnaire, a gone question last");
    eq(rows.map((r) => r.dataset.flag), ["false", "true", "true"], "the two that do not fit are flagged");
    eq([...rows[0].querySelectorAll(".sv-chip")].map((c) => c.textContent), ["Imported"], "an imported answer says so");
    eq([...rows[1].querySelectorAll(".sv-chip")].map((c) => c.textContent), ["No longer fits the question"], "an answer that does not fit says so");
    eq([...rows[2].querySelectorAll(".sv-chip")].map((c) => c.textContent), ["Imported", "Not in the questionnaire now"], "an answer to a question that is gone says so");
    eq([...rows[2].querySelectorAll("button")].filter((b) => !b.hidden).map((b) => b.textContent), ["Delete"], "and cannot be edited, only deleted");
    eq([...rows[0].querySelectorAll("button")].filter((b) => !b.hidden).map((b) => b.textContent), ["Jump to this moment", "Edit", "Delete"], "an answer at a moment can be jumped to");
    // delete asks first
    t.click(rows[2], "Delete");
    check(rows[2].textContent.includes("Delete this answer?"), "it asks");
    t.click(rows[2], "Keep it");
    await sleep(40);
    eq(sim.puts().length, 0, "'Keep it' deletes nothing");
    t.click(rows[2], "Delete");
    t.click(rows[2], "Yes, delete");
    await until(() => t.state().revision === 4, 3000, "no delete");
    eq(sim.st.writes[0], { revision: 3, survey: "walk_comfort", set: [], remove: ["00000002"] }, "the delete names the answer");
    eq(t.all(".sv-answer").length, 2, "two are left");
  });
});

add("erase: all answers of a questionnaire go with one question and one write; answers of a questionnaire that is not in the list can be deleted too", async () => {
  const a = await api();
  const answers = [
    { sid: "walk_comfort", id: "00000001", q: "shade", t_ms: null, v: "Some of it", src: "viewer" },
    { sid: "walk_comfort", id: "00000002", q: "air_now", t_ms: 3000, v: 1, src: "viewer" },
    { sid: "old_form", id: "00000003", q: "x", t_ms: null, v: 1, src: "viewer" },
    { sid: "old_form", id: "00000004", q: "y", t_ms: null, v: 2, src: "viewer" },
  ];
  const sim = fakeServer(a, { answers, revision: 4, files: [entryOf(EXAMPLE_DEF, EXAMPLE_TEXT, "e1")] });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const box = t.all("button").find((b) => b.textContent === "Delete all answers of this questionnaire for this recording").closest(".sv-actions");
    t.click(box, "Delete all answers of this questionnaire for this recording");
    check(box.textContent.includes("Delete 2 answers of this questionnaire from this recording? This cannot be undone."), `the question: ${box.textContent}`);
    t.click(box, "Keep it");
    await sleep(40);
    eq(sim.puts().length, 0, "'Keep it' deletes nothing");
    const other = t.q(".sv-others");
    check(other.textContent.includes("The questionnaire old_form is not in the list now. Its 2 answers are still saved on this PC, linked to this recording."), `the others: ${other.textContent}`);
    t.click(box, "Delete all answers of this questionnaire for this recording");
    t.click(box, "Yes, delete them");
    await until(() => t.state().revision === 5, 3000, "no erasure");
    eq(sim.st.writes[0], { revision: 4, survey: "walk_comfort", set: [], remove: ["00000001", "00000002"] }, "one write that names both answers");
    eq(sim.st.answers.map((x) => x.sid), ["old_form", "old_form"], "only that questionnaire's answers went");
    eq(t.all(".sv-answer").length, 0, "the list is empty");
    check(t.text(".sv-list").includes("No answers saved yet for this recording."), "and says so");
    t.click(t.q(".sv-others"), "Delete these answers");
    t.click(t.q(".sv-others"), "Yes, delete them");
    await until(() => t.state().revision === 6, 3000, "the other questionnaire was not erased");
    eq(sim.st.writes[1], { revision: 5, survey: "old_form", set: [], remove: ["00000003", "00000004"] }, "the answers of the questionnaire that is gone");
    check(t.q(".sv-others").parentElement.hidden, "and the part about them is gone");
  });
});

add("show: coming back to the tab reads again without redrawing what did not change, and shows what another window saved", async () => {
  const a = await api();
  const sim = fakeServer(a, { answers: [{ sid: "walk_comfort", id: "00000001", q: "shade", t_ms: null, v: "Some of it", src: "viewer" }], revision: 1 });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const row = t.q(".sv-answer");
    const select = t.q(".sv-picker select");
    const calls = sim.st.calls.length;
    t.handle.onShow();
    await until(() => sim.st.calls.length >= calls + 2, 2000, "no reading");
    await sleep(30);
    eq(sim.st.calls.slice(calls).map((c) => `${c.m} ${c.path}`).sort(), [`GET api/rec/${RID}/survey`, "GET api/survey/list"].sort(), "it reads the list and the answers");
    check(t.q(".sv-answer") === row && t.q(".sv-picker select") === select, "nothing that did not change is drawn again");
    sim.st.answers.push({ sid: "walk_comfort", id: "00000002", q: "rest_stop", t_ms: null, v: true, src: "viewer" });
    sim.st.revision = 2;
    t.handle.onShow();
    await until(() => t.all(".sv-answer").length === 2, 3000, "the new answer is not shown");
    eq(t.text(".sv-q[data-q=rest_stop] .sv-q-state"), "Saved answer: Yes", "and the question says so");
    t.handle.onHide();
  });
});

// ================================================================= D. the tab: download

add("download: two files in the chosen style through a Blob (the address is revoked again), with names that hold no walk and no person; the style is remembered", async () => {
  const a = await api();
  const spy = interceptDownloads();
  const sim = fakeServer(a);
  realApi.prefs.remove("survey.style");
  try {
    await withTab(sim, {}, async (t) => {
      await t.ready();
      const section = t.q('section[aria-labelledby$="-dtitle"]');
      check(section.textContent.includes("Answers given after the walk are repeated on every row of the recording or the walk. They are one answer from the person, not a value that was measured every minute."), "the sentence about the repeated answers");
      check(section.textContent.includes("Free-text answers are left out of both files."), "and about free text");
      check(section.textContent.includes("move them to your protected project folder and delete the downloads"), "and about the download folder");
      eq([...section.querySelectorAll("input[type=radio]")].map((r) => [r.value, r.checked]), [["csv", true], ["excel_de", false]], "the style starts as comma and point");
      t.click(section, "Download the answers (CSV)");
      await until(() => spy.saved.length === 1, 3000, "no file");
      eq(sim.of("BIN", /./).map((c) => c.path), [`api/rec/${RID}/survey/answers.csv?survey=walk_comfort&style=csv`], "the address of the answers");
      eq(spy.saved[0].name, "gazewake_survey_walk_comfort_answers.csv", "the name");
      eq([...new Uint8Array(await spy.saved[0].blob.arrayBuffer())], [0xef, 0xbb, 0xbf, 0x61, 0x3b, 0x62, 0x0d, 0x0a], "byte for byte what the server sent");
      eq(t.text('section[aria-labelledby$="-dtitle"] > .sv-hint[role=status]'), "The file was handed to your browser. Look in its download folder.", "it says so");
      const radios = [...section.querySelectorAll("input[type=radio]")];
      radios[1].click();
      eq(realApi.prefs.get("survey.style", null), "excel_de", "the style is remembered");
      t.click(section, "Download the table with the answers (CSV)");
      await until(() => spy.saved.length === 2, 3000, "no second file");
      eq(sim.of("BIN", /./).map((c) => c.path)[1], `api/rec/${RID}/survey/table_with_survey.csv?survey=walk_comfort&style=excel_de`, "the table, in the other style");
      eq(spy.saved[1].name, "gazewake_walk_comfort_table_with_survey_excel_de.csv", "its name");
      for (const f of spy.saved) check(!f.name.includes(RID) && !/P\d\d|[A-Z]/.test(f.name), `the name holds no recording and no person: ${f.name}`);
      await until(() => spy.revoked.length === 2, 4000, "the addresses were not revoked");
      // a failure says why and saves nothing
      sim.st.faults.set("bin", new (await api()).ApiError("This questionnaire has problems that must be fixed first (see the Survey tab), so it cannot be used now.", 400, { code: "survey_invalid" }));
      t.click(section, "Download the answers (CSV)");
      await until(() => /problems that must be fixed/.test(t.text('section[aria-labelledby$="-dtitle"] > .sv-hint[role=status]') || ""), 3000, "no sentence");
      eq(spy.saved.length, 2, "nothing was saved");
    });
    await withTab(fakeServer(a), {}, async (t) => {
      await t.ready();
      eq([...t.q('section[aria-labelledby$="-dtitle"]').querySelectorAll("input[type=radio]")].map((r) => r.checked), [false, true], "a new tab starts with the style that was chosen");
    });
  } finally {
    spy.restore();
    realApi.prefs.remove("survey.style");
  }
});

// ================================================================= E. the tab: the import

const CSV = "Participant;Time;Air now;Shade\r\nZoltan Quimby;2027-07-20 14:30;2;Some of it\r\nZoltan Quimby;2027-07-20 14:31;-1;\r\nZoltan Quimby;not a time;3;Most of it\r\n";

add("import: a file is read here and checked in steps; nothing is sent before it is chosen; the answer of the wizard is the suggestion shown at once; the commit asks for the revision of the preview and the page loads nothing twice", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const section = t.q('section[aria-labelledby$="-ititle"]');
    const input = section.querySelector('input[type="file"]');
    check(section.textContent.includes("sends it only to GazeWake on this PC"), "what happens to the file");
    eq([sim.st.previews.length, sim.st.commits.length], [0, 0], "nothing yet");
    chooseFile(input, CSV);
    await until(() => sim.st.previews.length === 2 && t.state().import.canCommit, 5000, "the preview did not come");
    eq(sim.st.previews[0], { survey: "walk_comfort", file: CSV, mapping: null, offset_min: 0, rows: null, replace_batch: [], overwrite: false }, "the first request: the file alone");
    eq(sim.st.previews[1], { survey: "walk_comfort", file: CSV, mapping: { layout: "wide", columns: { air_now: 3, shade: 4 }, time_column: 2, time_format: "auto", participant_column: 1, decimal: "auto" },
      offset_min: 0, rows: null, replace_batch: [], overwrite: false }, "the second: the suggested mapping, the server's choice of rows (null)");
    eq(section.querySelector(".sv-counts").textContent, "The file has 3 rows; 2 can be imported; 1 has a problem and is left out. This import adds 2 answers.", "the counts, in words");
    eq([...section.querySelectorAll(".sv-import-errors li")].map((li) => li.textContent), ["Row 4, column 2: the time is not a date and time like 2027-07-20 14:30 or 20.07.2027 14:30."], "the problem by row and column, the server's own sentence");
    check(section.textContent.includes("1 row belongs to another participant and is left out."), "the server's note");
    const rows = [...section.querySelectorAll(".sv-table tbody tr")].map((tr) => [...tr.children].map((td) => (td.querySelector("input") ? [td.querySelector("input").checked, td.querySelector("input").disabled] : td.textContent)));
    eq(rows, [[[true, false], "2", "This recording", "Ready", "00:01.000", "air_now: 2; shade: Some of it"], [[false, false], "3", "Another participant", "Ready", "00:02.000", "air_now: -1"], [[false, true], "4", "This recording", "Problem", "", ""]],
      "the rows: ticks (the server's choice), the match, the state, the moment, the answers; a row with a problem cannot be ticked");
    const go = [...section.querySelectorAll("button")].find((b) => b.textContent === "Import 2 answers");
    check(go && !go.disabled, "Import 2 answers is on");
    check(!/Zoltan|Quimby/.test(t.host.textContent), "a name in the file is shown nowhere");
    collect(t.host);
    const docReads = sim.of("GET", /survey$/).length;
    go.click();
    await until(() => sim.st.commits.length === 1 && t.state().revision === 1, 3000, "the commit did not go through");
    eq(sim.st.commits[0], { survey: "walk_comfort", file: CSV, mapping: sim.st.previews[1].mapping, offset_min: 0, rows: null, replace_batch: [], overwrite: false, revision: 0 }, "the commit: the same body and the revision of the preview");
    eq(sim.of("GET", /survey$/).length, docReads, "the answers came with the commit: no second reading");
    eq(t.all(".sv-answer").length, 2, "two imported answers are in the list");
    eq(t.all(".sv-answer .sv-chip").map((c) => c.textContent), ["Imported", "Imported"], "marked as imported");
    eq(section.querySelector(".sv-import-status").textContent, "Imported 2 answers. They are in the list of saved answers.", "the wizard says so");
    check(t.events.some((e) => e.text === "Imported 2 answers. They are in the list of saved answers."), "and the status line of the page");
    check(section.querySelector(".sv-fields") === null || section.querySelector(".sv-fields").hidden, "the wizard is ready for the next file");
    check(!/Zoltan|Quimby/.test(t.host.textContent) && !t.events.some((e) => /Zoltan|Quimby/.test(e.text)), "no name anywhere, in the page or on the status line");
    check(!/Zoltan|Quimby/.test(JSON.stringify(Object.fromEntries(Object.keys(localStorage).map((k) => [k, localStorage.getItem(k)])))), "and none in the storage of the browser");
  });
});

add("import: ticks, shift and layout. Rows are sent only when a tick was changed; a change marks the preview out of date; a wrong shift is refused here", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const section = t.q('section[aria-labelledby$="-ititle"]');
    chooseFile(section.querySelector('input[type="file"]'), CSV);
    await until(() => sim.st.previews.length === 2 && t.state().import.canCommit, 5000, "no preview");
    const show = () => t.click(section, "Show what would be imported");
    const go = () => [...section.querySelectorAll("button")].find((b) => /^Import \d+ answers?$/.test(b.textContent));
    // a tick
    const ticks = [...section.querySelectorAll(".sv-table tbody input[type=checkbox]")];
    ticks[1].click();
    check(section.querySelector(".sv-stale").textContent.includes("You changed a choice"), "the preview is out of date");
    check(go().disabled, "and Import is off");
    show();
    await until(() => sim.st.previews.length === 3 && t.state().import.canCommit && !t.state().import.busy, 3000, "no new preview");
    eq(sim.st.previews[2].rows, [2, 3], "the ticked rows are sent");
    check([...section.querySelectorAll(".sv-table tbody input[type=checkbox]")].map((c) => c.checked).join() === "true,true,false", "and stay ticked");
    // the shift: whole hours or minutes
    const offset = section.querySelector('input[inputmode="numeric"]');
    const unit = section.querySelector('select[aria-label="Unit of the shift"]');
    t.type(offset, "1.5");
    show();
    await sleep(40);
    eq(sim.st.previews.length, 3, "a shift that is not a whole number is not sent");
    eq(section.querySelector(".sv-error").textContent, "The shift must be a whole number, at most 24 hours either way.", "the sentence");
    t.type(offset, "-2");
    unit.value = "hours";
    unit.dispatchEvent(new Event("change", { bubbles: true }));
    show();
    await until(() => sim.st.previews.length === 4 && !t.state().import.busy, 3000, "no preview with the shift");
    eq(sim.st.previews[3].offset_min, -120, "-2 hours are -120 minutes");
    check(section.querySelector(".sv-error").hidden, "the message went");
    // the time format: counted from the start of the video there is no clock to shift
    const format = [...section.querySelectorAll("select")].find((s) => [...s.options].some((o) => o.value === "video_s"));
    format.value = "video_s";
    format.dispatchEvent(new Event("change", { bubbles: true }));
    eq([offset.disabled, offset.value, unit.disabled], [true, "", true], "the shift is off and empty for video times");
    show();
    await until(() => sim.st.previews.length === 5 && !t.state().import.busy, 3000, "no preview for video times");
    eq([sim.st.previews[4].offset_min, sim.st.previews[4].mapping.time_format], [0, "video_s"], "sent as no shift");
    // two questions in one column are refused here
    const selects = [...section.querySelectorAll(".sv-fields > .sv-field select")];
    const air = selects.find((s) => s.getAttribute("aria-label") && s.getAttribute("aria-label").includes("Right now"));
    air.value = "4";
    air.dispatchEvent(new Event("change", { bubbles: true }));
    show();
    await sleep(40);
    eq(sim.st.previews.length, 5, "a column used twice is not sent");
    check(section.querySelector(".sv-error").textContent.includes("one thing only"), "the sentence");
    // the other layout needs the question column and the answer column
    const layout = [...section.querySelectorAll("input[type=radio]")].find((r) => r.value === "long");
    layout.click();
    show();
    await sleep(40);
    eq(sim.st.previews.length, 5, "nothing is sent");
    check(section.querySelector(".sv-error").textContent.includes("column with the question and the column with the answer"), "the sentence for the long layout");
    eq(t.state().import.layout, "long", "the layout changed");
  });
});

add("import: a refusal is shown word for word and Import stays off; replacing an earlier import is the person's choice and goes in replace_batch; a clash with an answer that is saved already is the person's choice too", async () => {
  const a = await api();
  const sim = fakeServer(a, { preview: (body) => {
    if (body.mapping === null) return clone(FIRST_PREVIEW);
    const replaced = body.replace_batch.length > 0;
    return { ...clone(MAPPED_PREVIEW), can_commit: replaced && body.overwrite, matching_available: false,
      refusal: replaced ? null : { code: "import_exists", message: "This file was already imported into this recording. To import it again, replace the earlier import." },
      earlier_imports: [{ batch: "i0123abc", answers: 2, same_file: true }, { batch: "i0777777", answers: 1, same_file: false }],
      counts: { ...MAPPED_PREVIEW.counts, conflicts: 1, removed: replaced ? 2 : 0 }, conflicts: [{ row: 2, column: 3, code: "after_exists" }] };
  } });
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const section = t.q('section[aria-labelledby$="-ititle"]');
    chooseFile(section.querySelector('input[type="file"]'), CSV);
    await until(() => sim.st.previews.length === 2, 5000, "no preview");
    await until(() => section.querySelector(".sv-refusal"), 3000, "no refusal");
    eq(section.querySelector(".sv-refusal").textContent, "This cannot be imported yet: This file was already imported into this recording. To import it again, replace the earlier import.", "the refusal, word for word");
    check(section.querySelector(".sv-import-status").textContent.startsWith("This file was already imported"), "and on the state line");
    check([...section.querySelectorAll("button")].find((b) => /^Import \d/.test(b.textContent)).disabled, "Import is off");
    check(section.textContent.includes("cannot tell which rows belong to this recording"), "no way to tell the rows apart: the page says so");
    eq([...section.querySelectorAll("fieldset .sv-choice span")].map((s) => s.textContent).filter((x) => /earlier import/.test(x)), ["Replace the earlier import of 2 answers (this same file)", "Replace the earlier import of 1 answer"], "the earlier imports are offered");
    const boxes = [...section.querySelectorAll("fieldset input[type=checkbox]")];
    eq(boxes.map((b) => b.checked), [false, false], "none is replaced unless the person says so");
    boxes[0].click();
    t.click(section, "Show what would be imported");
    await until(() => sim.st.previews.length === 3 && !t.state().import.busy, 3000, "no preview");
    eq(sim.st.previews[2].replace_batch, ["i0123abc"], "the chosen batch is named");
    check(!section.querySelector(".sv-refusal"), "the refusal is gone");
    const overwrite = [...section.querySelectorAll(".sv-choice")].find((l) => l.textContent.includes("Replace the answers that are saved already"));
    check(overwrite, "a clash with a saved answer asks the person");
    eq(overwrite.querySelector("input").checked, false, "off by default");
    check([...section.querySelectorAll("button")].find((b) => /^Import \d/.test(b.textContent)).disabled, "Import is still off: the clash is not settled");
    overwrite.querySelector("input").click();
    t.click(section, "Show what would be imported");
    await until(() => sim.st.previews.length === 4 && t.state().import.canCommit && !t.state().import.busy, 3000, "no preview");
    eq([sim.st.previews[3].overwrite, sim.st.previews[3].replace_batch], [true, ["i0123abc"]], "both choices travel");
  });
});

add("import: the size of the JSON is measured here: a file that cannot fit is not sent, however it is made (plain size, quotes that double, UTF-16, not text)", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const section = t.q('section[aria-labelledby$="-ititle"]');
    const input = section.querySelector('input[type="file"]');
    const status = () => section.querySelector(".sv-import-status");
    const SPLIT = "This file is too big to send in one go (the limit is about 700 KB of CSV text). Split it into smaller files, for example one file per day, and import them one after the other.";
    chooseFile(input, "x".repeat(1000001));
    await until(() => status().textContent === SPLIT, 3000, "no sentence for a plain big file");
    chooseFile(input, '"'.repeat(520000));                                   // 520 000 bytes of CSV, but every quote is written as two characters in the JSON
    await until(() => status().textContent === SPLIT && status().dataset.state === "error", 5000, "no sentence for the quotes");
    check(status().dataset.state === "error", "an error");
    chooseFile(input, Uint8Array.of(0xff, 0xfe, 0x61, 0x00));
    await until(() => status().textContent.includes("UTF-16"), 3000, "no sentence for UTF-16");
    chooseFile(input, Uint8Array.of(0x61, 0x00, 0x62));
    await until(() => status().textContent.includes("not a text file"), 3000, "no sentence for a binary file");
    chooseFile(input, new Uint8Array(0));
    await until(() => status().textContent === "The file is empty.", 3000, "no sentence for an empty file");
    await sleep(60);
    eq([sim.st.previews.length, sim.st.commits.length], [0, 0], "not one request was sent");
    // a file from an old Excel is read as Windows-1252 and sent as text; the sentence says which it was (the server only gets text, the page knows)
    const sentences = [];
    const watcher = new MutationObserver((records) => {                    // (a sentence that is replaced in the same turn is still in the removed nodes)
      for (const r of records) for (const n of r.removedNodes) sentences.push(n.textContent);
      sentences.push(status().textContent);
    });
    watcher.observe(status(), { childList: true, characterData: true, subtree: true });
    chooseFile(input, Uint8Array.of(0x41, 0x3b, 0x42, 0x0d, 0x0a, 0xe4, 0x3b, 0x31));
    await until(() => sim.st.previews.length >= 1, 3000, "the Windows-1252 file was not sent");
    eq(sim.st.previews[0].file, "A;B\r\nä;1", "decoded as Windows-1252 (E4 is a-umlaut)");
    await until(() => t.state().import.encoding === "windows-1252", 3000, "the wizard does not know that the file was Windows-1252");
    check(sentences.some((x) => x.includes("it was read as Windows-1252 text") && !x.includes("UTF-8")), `no sentence names Windows-1252: ${JSON.stringify(sentences)}`);
    await until(() => !t.state().import.busy, 3000, "still busy");
    sentences.length = 0;
    chooseFile(input, "A;B\r\n1;2");                                                // a plain UTF-8 file says UTF-8
    await until(() => t.state().import.encoding === "utf-8", 3000, "the wizard does not know that the file was UTF-8");
    check(sentences.some((x) => x.includes("it was read as UTF-8 text") && !x.includes("Windows-1252")), `no sentence names UTF-8: ${JSON.stringify(sentences)}`);
    watcher.disconnect();
    // a file with a byte-order mark is sent without it
    await until(() => !t.state().import.busy, 3000, "still busy");
    chooseFile(input, Uint8Array.of(0xef, 0xbb, 0xbf, 0x41, 0x3b, 0x42));
    await until(() => sim.st.previews.length >= 3 && sim.st.previews[sim.st.previews.length - 1].file === "A;B", 3000, "the file with a mark was not sent as text");
  });
});

add("import: the commit is refused when the answers changed meanwhile: the newer answers are loaded, nothing is replayed, and the preview must be looked at again", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const section = t.q('section[aria-labelledby$="-ititle"]');
    chooseFile(section.querySelector('input[type="file"]'), CSV);
    await until(() => sim.st.previews.length === 2 && t.state().import.canCommit, 5000, "no preview");
    sim.st.answers.push({ sid: "walk_comfort", id: "0000000f", q: "rest_stop", t_ms: null, v: true, src: "viewer" });
    sim.st.revision = 4;                                                    // another window saved after the preview
    [...section.querySelectorAll("button")].find((b) => b.textContent === "Import 2 answers").click();
    await until(() => t.status().dataset.state === "conflict", 3000, "no sign of the clash");
    eq(sim.st.commits.length, 1, "one request, not repeated");
    eq(section.querySelector(".sv-import-status").textContent, "The answers of this recording were changed somewhere else in the meantime, so GazeWake loaded the newer ones. Nothing was imported. Check the preview again and import once more.", "the wizard says so");
    eq(t.state().revision, 4, "the newer answers were loaded");
    check(t.status().textContent.startsWith("Saved elsewhere."), "and the tab says so");
    check([...section.querySelectorAll("button")].find((b) => /^Import \d/.test(b.textContent)).disabled, "Import is off until the preview is looked at again");
    t.click(section, "Show what would be imported");
    await until(() => t.state().import.canCommit, 3000, "no new preview");
    // the preview of the fake answers revision 0: a commit would be refused again, which proves the page sends what the PREVIEW said
    eq(sim.st.previews.length, 3, "a new preview was asked for");
  });
});

add("import: a mapping that makes sense is built from the suggestion and the person's choices; the decoder keeps the Windows-1252 file's marks; Choose another file starts again", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const section = t.q('section[aria-labelledby$="-ititle"]');
    chooseFile(section.querySelector('input[type="file"]'), CSV);
    await until(() => sim.st.previews.length === 2 && t.state().import.canCommit, 5000, "no preview");
    const questionSelects = [...section.querySelectorAll(".sv-fields > .sv-field select")].filter((s) => (s.getAttribute("aria-label") || "").startsWith("Column for this question"));
    eq(questionSelects.length, 5, "one choice of column for each question of the questionnaire");
    eq(questionSelects.map((s) => s.value), ["3", "4", "", "", ""], "the suggestion is in place; the others are not in the file");
    eq([...questionSelects[0].options].map((o) => o.textContent), ["(not in the file)", "1: Participant", "2: Time", "3: Air now", "4: Shade"], "the columns are named by number and title");
    const participant = [...section.querySelectorAll("select")].find((s) => [...s.options].some((o) => o.textContent.startsWith("(none: every row")));
    participant.value = "";
    participant.dispatchEvent(new Event("change", { bubbles: true }));
    t.click(section, "Show what would be imported");
    await until(() => sim.st.previews.length === 3 && !t.state().import.busy, 3000, "no preview");
    eq(sim.st.previews[2].mapping.participant_column, null, "no participant column is sent as null");
    t.click(section, "Choose another file");
    eq([t.state().import.hasFile, t.state().import.columns], [false, 0], "everything of the file is forgotten");
    check(section.querySelector(".sv-counts") === null, "and nothing of it is shown");
  });
});

// ================================================================= F. the keys

const ALL_STOPPED = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown", "Delete", "0", "1", "3", "9", "a", "A", "g", "G", "s", "S"];
const press = (target, key, init = {}) => {
  const ev = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(ev);
  return ev;
};

add("keys: what belongs to the form stops at the tab and is never prevented; M, Escape, Tab, Space, Enter and Ctrl combinations go on; the same keys outside the tab arrive (so the check can fail)", async () => {
  const a = await api();
  const sim = fakeServer(a);
  await withTab(sim, {}, async (t) => {
    await t.ready();
    const radio = t.block("shade").querySelector('input[type="radio"]');
    const area = t.block("comments").querySelector("textarea");
    const number = t.block("water_dl").querySelector("input[type=number]");
    const seen = [];
    const onDoc = (ev) => seen.push(ev.key);
    document.addEventListener("keydown", onDoc);
    try {
      for (const target of [radio, area, number, t.block("shade"), t.q(".sv-picker select")]) {
        for (const key of ALL_STOPPED) check(!press(target, key).defaultPrevented, `${key} is never prevented (a radio group moves, a field takes digits)`);
        check(!press(target, "ф", { code: "KeyA" }).defaultPrevented, "the player's A on a Russian keyboard is not prevented");
      }
      eq(seen, [], "none of them reached the page");
      const free = ["m", "M", "Escape", "Tab", " ", "Enter", "x"];
      for (const key of free) press(radio, key);
      eq(seen, free, "these go on");
      seen.length = 0;
      for (const mod of ["ctrlKey", "altKey", "metaKey"]) press(radio, "a", { [mod]: true });
      eq(seen, ["a", "a", "a"], "a key with Ctrl, Alt or Meta is the browser's and goes on");
      seen.length = 0;
      for (const key of ALL_STOPPED) press(document.body, key);
      eq(seen, ALL_STOPPED, "the same keys outside the tab are seen: the check above can fail");
    } finally {
      document.removeEventListener("keydown", onDoc);
    }
  });
});

/**
 * Starts the REAL viewer (main.js, the drawer, the lanes ...) on the first recording of the server, with the routes of the survey answered by the fake and the Survey feature
 * listed in the session (the server of a run may not have the routes yet; `features`: the whole list to give instead). The annotations of the run stay in memory: nothing is written
 * to the server. -> {app, sim, rid}
 */
async function realViewer(a, panels, features = null) {
  const library = await a.getJson("api/library");
  check(Array.isArray(library) && library.length >= 1, "the server has no recording to open");
  const rid = library[0].rid;
  const sim = fakeServer(a, { rid });
  const isSurvey = (path) => path.startsWith("api/survey/") || path === `api/rec/${rid}/survey` || path.startsWith(`api/rec/${rid}/survey/`) || path.startsWith(`api/rec/${rid}/survey?`);
  const isNotes = (path) => path === `api/rec/${rid}/annotations`;
  let notes = { items: [], revision: 0 };
  const override = {
    getJson: async (path) => {
      if (isSurvey(path)) return sim.api.getJson(path);
      if (isNotes(path)) return clone(notes);
      const r = await a.getJson(path);
      return new RegExp(`/${rid}/session$`).test(path) ? { ...r, features: features || [...(Array.isArray(r.features) ? r.features : []), "survey"] } : r;
    },
    putJson: async (path, body) => {
      if (isSurvey(path)) return sim.api.putJson(path, body);
      if (isNotes(path)) { notes = { items: clone(body.items), revision: (body.revision || 0) + 1 }; return clone(notes); }
      return a.putJson(path, body);
    },
    postJson: (path, body) => (isSurvey(path) ? sim.api.postJson(path, body) : a.postJson(path, body)),
    getBin: (path) => (isSurvey(path) ? sim.api.getBin(path) : a.getBin(path)),
  };
  const app = await start({ search: `?rid=${rid}`, api: override, panels });
  return { app, sim, rid };
}

add("keys: in the REAL page (main.js, the annotation lane, the transport) the keys typed in the Survey tab move no video and make no annotation, M and Escape still work, and the same keys outside the tab do act", async () => {
  const a = await api();
  const quiet = () => ({ resize() {}, destroy() {} });
  const { app } = await realViewer(a, { tracks: quiet, map: quiet });
  try {
    check(app.ctx, `the viewer did not start: ${app.error}`);
    const { ctx } = app;
    const changes = [];
    ctx.bus.addEventListener("annotations:changed", (ev) => changes.push(ev.detail.items.length));
    ctx.analysis.open("survey");
    const panel = await until(() => document.querySelector("#an-panel-survey .sv-root"), 8000, "the Survey tab did not open in the drawer");
    await until(() => panel.querySelector(".sv-q"), 5000, "the form did not appear");
    await sleep(500);                                                           // the annotation lane has loaded its (empty) list by now
    const radio = panel.querySelector('input[type="radio"]');
    const area = panel.querySelector("textarea");
    check(ctx.analysis.isOpen && ctx.analysis.tab === "survey", "the Survey tab is open");
    const mid = Math.min(30000, ctx.clock.duration / 2);
    ctx.clock.seek(mid, "test");
    const before = { t: ctx.clock.t, notes: changes.length, items: document.querySelectorAll(".gw-ann").length };
    radio.focus();
    check(document.activeElement === radio, "the radio button has the focus");
    const prevented = [];
    for (const key of ALL_STOPPED) { if (press(radio, key).defaultPrevented) prevented.push(key); }
    area.focus();
    for (const key of ["Delete", "Home", "End", "3", "a"]) { if (press(area, key).defaultPrevented) prevented.push(`${key} in the text box`); }
    await sleep(150);
    eq(prevented, [], "no key typed in the tab was taken by the page");
    eq([ctx.clock.t, changes.length, document.querySelectorAll(".gw-ann").length], [before.t, before.notes, before.items], "the playhead did not move and no annotation was made");
    // M and Escape are the drawer's and stay free
    radio.focus();
    press(radio, "m");
    check(!ctx.analysis.isOpen, "M closes the drawer from inside the form");
    ctx.analysis.open("survey");
    await sleep(60);
    radio.focus();
    press(radio, "Escape");
    check(!ctx.analysis.isOpen, "Escape closes the drawer from inside the form");
    // the control: the same keys outside the tab do act
    ctx.analysis.open("survey");
    ctx.clock.seek(mid, "test");
    await sleep(60);
    document.body.focus();
    const acted = [];
    for (const key of ["ArrowRight", "ArrowLeft", "Home", "End", "3", "a", "g"]) { if (press(document.body, key).defaultPrevented) acted.push(key); }
    await sleep(300);
    eq(acted, ["ArrowRight", "ArrowLeft", "Home", "End", "3", "a", "g"], "outside the tab the page takes these keys");
    check(ctx.clock.t !== before.t, "Home and End moved the playhead");
    check(changes.length > before.notes, `the digit and A made annotations (${changes.join(",")})`);
  } finally {
    app.destroy();
  }
});

// ================================================================= G. layout, style, leaving

add("drawer: the real drawer with the real list of tabs and the Survey tab open meets the layout targets of the page (the tabs fit, the open tool keeps its room, nothing overlaps)", async () => {
  const a = await api();
  const { measureLayout, judgeLayout } = await import("./layout.js");
  const { app } = await realViewer(a, {}, ["metrics", "alignment", "aoi", "stats", "clap_sync", "survey"]);
  try {
    check(app.ctx, `the viewer did not start: ${app.error}`);
    const { ctx } = app;
    ctx.analysis.open("survey");
    const panel = await until(() => document.querySelector("#an-panel-survey .sv-root"), 8000, "the Survey tab did not open in the drawer");
    await until(() => panel.querySelector(".sv-q"), 5000, "the form did not appear");
    await sleep(600);
    eq(ctx.analysis.tabs, ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey"], "the tabs of the drawer");
    const m = measureLayout({ appOnly: true });
    eq(m.drawerTabs.count, 7, "seven tabs");
    const bad = judgeLayout(m).filter((r) => !r.ok);
    eq(bad.map((r) => `${r.name}: ${r.got} (needed ${r.need})`), [], "targets that are not met");
    check(m.drawerTabs.lines <= 3, `${m.drawerTabs.lines} lines of tabs`);
    const tab = document.getElementById("an-tab-survey");
    eq([tab.textContent, tab.getAttribute("role"), tab.getAttribute("aria-controls"), tab.getAttribute("aria-selected")], ["Survey", "tab", "an-panel-survey", "true"], "the tab is a tab of the list");
    collect(document.querySelector("#an-panel-survey"));
  } finally {
    app.destroy();
  }
});

add("layout: in a drawer 393 px wide nothing runs over the side, with every kind of question, open sheets, long answers and the import showing; long texts scroll in their own box", async () => {
  const a = await api();
  const long = "A very long answer that goes on and on and on, with a_word_that_has_no_space_in_it_at_all_and_keeps_going_to_the_end ".repeat(3);
  const answers = [
    { sid: "all_kinds", id: "00000001", q: "q_text", t_ms: 8000, v: long, src: "viewer" },
    { sid: "all_kinds", id: "00000002", q: "q_many", t_ms: null, v: ["Hat", "Water", "Umbrella"], src: "import", batch: "i1" },
    { sid: "all_kinds", id: "00000003", q: "ghost_with_a_rather_long_name_that_wraps", t_ms: null, v: long, src: "viewer" },
  ];
  const suggested = { layout: "wide", columns: { q_scale7: 3, q_pick4: 4 }, time_column: 2, time_format: "auto", participant_column: 1, decimal: "auto" };
  const sim = fakeServer(a, { files: [entryOf(KINDS_DEF, EXAMPLE_TEXT, "e1"), entryOf(EXAMPLE_DEF, EXAMPLE_TEXT, "e2")], answers, revision: 3,
    preview: (body) => (body.mapping === null ? { ...clone(FIRST_PREVIEW), suggested, survey: "all_kinds" } : { ...clone(MAPPED_PREVIEW), mapping: suggested, survey: "all_kinds" }) });
  await withTab(sim, { at: 4000 }, async (t) => {
    await until(() => document.querySelectorAll('link[rel~="stylesheet"]').length > 0 && [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => /survey\.css/.test(l.href)).every((l) => l.sheet), 5000, "the style sheet did not load");
    await t.ready();
    for (const id of ["q_num", "q_yn", "q_text"]) t.click(t.block(id), "Answer at this moment");
    t.q("details.sv-edit").open = true;
    t.q(".sv-code").value = `${EXAMPLE_TEXT}\n# ${"a very long line ".repeat(30)}`;
    chooseFile(t.q('input[type="file"]'), CSV);
    await until(() => t.state().import.canCommit && !t.state().import.busy, 5000, "no preview");
    t.all("details").forEach((d) => { d.open = true; });
    const over = [t.host, ...t.all("*")].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === "visible" && e.getClientRects().length);
    eq(over.map((e) => e.className || e.tagName), [], "elements wider than their box");
    check(t.host.scrollWidth <= 393, `the tab is ${t.host.scrollWidth} px wide`);
    for (const b of t.all("button")) { if (b.getClientRects().length) check(b.getBoundingClientRect().height >= 26, `a button is big enough to hit: ${b.textContent}`); }
    check(getComputedStyle(t.q(".sv-scroll")).overflowX !== "visible", "the table of rows scrolls in its own box");
    check(getComputedStyle(t.q(".sv-code")).overflowX !== "visible" || t.q(".sv-code").wrap === "off", "the text of a questionnaire scrolls in its own box");
    const radios = t.block("q_scale7").querySelectorAll('input[type="radio"]');
    const tops = new Set([...radios].map((r) => Math.round(r.getBoundingClientRect().top)));
    check(tops.size <= 2, `a scale of seven steps takes at most two lines (${tops.size})`);
    const hid = t.q(".sv-import");
    hid.hidden = true;
    eq(getComputedStyle(hid).display, "none", "[hidden] hides what a class makes a flex box");
    hid.hidden = false;
    for (const sec of t.all(".sv-actions")) { sec.hidden = true; eq(getComputedStyle(sec).display, "none", "[hidden] hides a row of buttons"); sec.hidden = false; }
    collect(t.host);
  });
});

add("css: one style sheet for the tab, light, dark and forced colours covered, [hidden] wins over classes, the colours are the variables of the page", async () => {
  const css = await (await fetch(new URL("../css/survey.css", import.meta.url))).text();
  check(/\.sv-root \[hidden\]\s*\{\s*display:\s*none/.test(css), "[hidden] hides");
  check(/@media \(forced-colors: active\)/.test(css), "forced colours are covered");
  for (const v of ["--border", "--accent", "--warn", "--error", "--muted", "--focus", "--panel", "--bg", "--fg"]) check(css.includes(`var(${v})`), `uses ${v}`);
  check(!/#[0-9a-fA-F]{3,8}\b/.test(css.replace(/\/\*[\s\S]*?\*\//g, "")), "no fixed colour outside the variables (they switch with the theme)");
  check(/:focus-visible/.test(css), "a focus ring");
  check(!/\bcolor:\s*(?:red|green)\b/i.test(css), "no colour names that say good or bad");
  const sim = fakeServer(await api());
  const one = await mountTab(sim, {}), two = await mountTab(fakeServer(await api()), {});
  try {
    const links = [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => /css\/survey\.css$/.test(l.href));
    eq(links.length, 1, "the style sheet is linked once, however many tabs there are");
    await until(() => links[0].sheet, 5000, "the sheet did not load");
    const media = [...links[0].sheet.cssRules].filter((r) => r.type === CSSRule.MEDIA_RULE).map((r) => r.conditionText);
    check(media.some((m) => /forced-colors/.test(m)), "the loaded sheet has the forced-colours rules");
    // the rules take hold: a question box has a border and the sticky status line is sticky
    await one.ready();
    eq(getComputedStyle(one.block("shade")).borderTopStyle, "solid", "a question has a border");
    eq(getComputedStyle(one.q(".sv-statusbox")).position, "sticky", "the state line sticks to the top");
  } finally {
    one.done();
    two.done();
  }
});

add("leave: destroying the tab while requests are on their way leaves nothing behind and throws nothing afterwards", async () => {
  const a = await api();
  const sim = fakeServer(a);
  let releaseList, releaseDoc, releasePut;
  sim.st.held.set("list", new Promise((r) => { releaseList = r; }));
  sim.st.held.set("doc", new Promise((r) => { releaseDoc = r; }));
  const t = await mountTab(sim, {});
  t.handle.destroy();
  eq(t.host.children.length, 0, "the tab took its part of the page with it");
  releaseList();
  releaseDoc();
  await sleep(80);
  eq(t.host.children.length, 0, "and nothing came back when the answers arrived");
  t.host.remove();
  // a save on its way
  const sim2 = fakeServer(a);
  const t2 = await mountTab(sim2, {});
  await t2.ready();
  sim2.st.held.set("put", new Promise((r) => { releasePut = r; }));
  t2.radio(t2.block("rest_stop"), "yes");
  t2.click(t2.block("rest_stop"), "Save answer");
  await until(() => sim2.st.inflight === 1, 2000, "the save did not start");
  t2.handle.destroy();
  releasePut();
  await sleep(80);
  eq(t2.host.children.length, 0, "a save that ends after the tab is gone draws nothing");
  eq(t2.events.filter((e) => e.text === "Saved.").length, 0, "and says nothing");
  t2.host.remove();
  eq(sim.st.violations.concat(sim2.st.violations), [], "nothing unexpected");
});

add("privacy: nothing the person answers or imports goes to the bus, the address, the storage of the browser or the annotation lane", async () => {
  const a = await api();
  const sim = fakeServer(a);
  const before = JSON.stringify(Object.fromEntries(Object.keys(localStorage).map((k) => [k, localStorage.getItem(k)])));
  await withTab(sim, { at: 4000 }, async (t) => {
    await t.ready();
    const busEvents = [];
    for (const type of ["select", "annotation:add", "annotations:changed", "data:reload", "tracks:visible"]) t.bus.addEventListener(type, (e) => busEvents.push([type, e.detail]));
    t.click(t.block("air_now"), "Answer at this moment");
    t.radio(t.block("air_now"), "3");
    t.click(t.block("air_now"), "Save answer");
    await until(() => t.state().revision === 1, 3000, "not saved");
    t.block("comments").querySelector("textarea").value = "Quentin Marlow was with me";
    t.block("comments").querySelector("textarea").dispatchEvent(new Event("input", { bubbles: true }));
    t.click(t.block("comments"), "Save answer");
    await until(() => t.state().revision === 2, 3000, "text not saved");
    eq(busEvents, [], "no bus event of any kind carries an answer");
    const stored = JSON.stringify(Object.fromEntries(Object.keys(localStorage).map((k) => [k, localStorage.getItem(k)])));
    eq(stored, before, "the storage of the browser is untouched");
    check(!location.href.includes("Quentin") && !location.search && !location.hash.includes("Quentin"), "and so is the address");
    check(!t.events.some((e) => /Quentin/.test(e.text)), "the status line never repeats an answer");
    check(t.events.every((e) => !/api\/|walk_comfort|0123456789abcdef/.test(e.text)), "and never an address or an id");
  });
});

// ================================================================= the last case: everything the tab showed

add("words: nothing the tab showed in any of the cases scores, judges or speaks of a person's inner state; the promises are in words", () => {
  const list = [...texts.keys()];
  check(list.length > 120, `only ${list.length} different texts were collected - the cases before this one did not show enough`);
  eq(forbiddenIn(list), [], "words that must not appear");
  const shown = list.join(" ");
  for (const sentence of [
    "Please do not type names.",
    "Answers belong to this recording, not to a person.",
    "The answers are saved on this PC, in GazeWake's notes folder, linked to this recording. They are not part of the recording's own files, and they are not sent anywhere.",
    "Answers given after the walk are repeated on every row of the recording or the walk. They are one answer from the person, not a value that was measured every minute.",
    "Free-text answers are left out of both files.",
    "The file is not kept: it is sent again with each step.",
    "This is a reminder only; nothing is blocked.",
  ]) check(shown.includes(sentence), `the tab never said: ${sentence}`);
  return `${list.length} texts scanned`;
});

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
    const r = { name: c.name, ok, detail, ms: Math.round(performance.now() - t0) };
    if (ok && /^SKIPPED/.test(detail)) r.skipped = true;                  // a case that did not run: it passed nothing and must not be counted as proof
    results.push(r);
    onResult(r);
  }
  return results;
}

// ================================================================= scenes (for a driver that looks at the tab or presses real keys in it)

export const scenes = {
  /** The tab with a questionnaire, a few answers and a sheet open, in a box of the width of the drawer: window.__survey = {t, sim}. */
  async form() {
    const a = await api();
    const sim = fakeServer(a, { answers: [{ sid: "walk_comfort", id: "00000001", q: "air_now", t_ms: 5000, v: 2, src: "viewer" }, { sid: "walk_comfort", id: "00000002", q: "shade", t_ms: null, v: "Some of it", src: "viewer" }], revision: 2 });
    const t = await mountTab(sim, { at: 9000 });
    await t.ready();
    window.__survey = { t, sim };
  },
  /** The tab with no questionnaire yet. */
  async empty() {
    const a = await api();
    const sim = fakeServer(a, { files: [] });
    const t = await mountTab(sim, {});
    await t.ready();
    window.__survey = { t, sim };
  },
  /** The tab with the import wizard showing a preview. */
  async import() {
    const a = await api();
    const sim = fakeServer(a);
    const t = await mountTab(sim, {});
    await t.ready();
    chooseFile(t.q('input[type="file"]'), CSV);
    await until(() => t.state().import.canCommit, 5000, "no preview");
    window.__survey = { t, sim };
  },
};
