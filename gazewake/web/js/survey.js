// The "Survey" tab of the analysis drawer (docs/FEATURES_SPEC.md, Survey): questions that a researcher writes as a small text file, answered against the open
// recording, with the answers saved with that recording on this PC.
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state() }
//
// WHAT THE TAB SHOWS (top to bottom)
//   Questionnaire   the questionnaires in GazeWake's own notes folder (a calm empty state with the example and "Create the example" when there is none), a text box to
//                   write or change one with the plain problems listed by line, and the files that cannot be used, each with its problem.
//   Answers         the form for the chosen questionnaire against THIS recording. Questions asked once ("after the walk") are answered in the form and kept with "Save answer".
//                   A question asked at a moment ("at") opens an answer sheet with "Answer at this moment": the sheet takes the time of the video when it is OPENED and keeps
//                   it, however long the answer takes. Every stored answer is listed, with "Jump to this moment" (the playhead only: clock.seek, no bus event), Edit and Delete.
//   Download        the answers (long file, the format the import reads back) and the table of the recording with the answers added, in two styles.
//   Import          js/survey_import.js: answers from a spreadsheet (CSV).
// NOTHING IS SAVED BY ARROWING OR TYPING. A change is sent only when a button says so (Save answer, Skip, Delete, Import): a radio group fires `change` at every arrow
// press, and an autosave would write a pile of answers. One write at a time; each one carries the revision that the answer to the one before it brought.
//
// WHAT THE TAB NEVER DOES. No score, no sum, no judgement of an answer (it shows what was typed). No name of a person (the form says so under every free-text question).
// Answers go to the server and nowhere else: no storage of the browser, no request of its own (api.js only), no markup made from text (textContent and values only).
// Keys: the one-letter shortcuts of the player (A, G, S), the arrow keys, Home, End, the digits and Delete belong to the form while the focus is in this tab (they move a
// radio, type a number, delete a letter) and do not reach the player or the annotation lane. M, Escape and Tab are left alone.
//
// THE SERVER. gazewake/api_survey.py is the truth; every address and every reader of an answer is in the first part of this file (PATHS, read*), the ONE place to change
// when the server differs. These are the shapes this tab reads and writes (the module text of api_survey.py has the full list):
//   GET  api/survey/list          { surveys: [{id, file, ok, etag, title, questions, after, at, text, definition, errors: [{line, column, message, code, question}], problem}],
//                                   example: {id, text}, notes: [sentence] }      a file that cannot be used has ok false, its text and its errors; id is null when its
//                                 name is not <id>.toml (then it is only listed). Reading creates no folder.
//   POST api/survey/check         body { text }  -> { ok, id, errors, summary }   checks a text and saves nothing
//   PUT  api/survey/<id>          body { etag, text } (etag null: a new file)  -> { survey: <entry> }
//                                 body { etag, remove: true }  renames the file away (it is not deleted)
//                                 400 { error, code, errors? } when the text cannot be used; 409 { error, code: "changed_elsewhere", etag } when the file changed since it was loaded
//   GET  api/rec/<rid>/survey     { revision, notes: [sentence], surveys: { <id>: { answers: [{id, q, t_ms, v, skipped?, src, status}] } } }  creates nothing
//                                 `status` is "ok", "not_in_questionnaire", "no_longer_fits" or null; `t_ms` is null for a question asked once
//   PUT  api/rec/<rid>/survey     body { revision, survey: <id>, set: [{id?, q, t_ms, v, skipped?}], remove: [ids] } -> the same document as the GET
//                                 (the first save creates the file); 400 { error, code }; 409 { error, code: "conflict", revision } when somebody saved in between
//   GET  api/rec/<rid>/survey/answers.csv?survey=<id>&style=csv|excel_de          the long file (free text left out)
//   GET  api/rec/<rid>/survey/table_with_survey.csv?survey=<id>&style=csv|excel_de  the table of the recording with the answers added (free text left out)
//   POST api/rec/<rid>/survey/import/preview | import/commit     see js/survey_import.js
// The values: scale = whole number, choice = the label, multi = list of labels, number = number, yesno = true/false, text = string. A skipped answer is {v: null, skipped: true}.
import { prefs } from "./api.js";
import { shortcutKey } from "./keys.js";
import { mountImport } from "./survey_import.js";

export const FEATURE = "survey";
export const STYLE_KEY = "survey.style";
export const TYPES = ["scale", "choice", "multi", "number", "text", "yesno"];
export const ID_RE = /^[a-z][a-z0-9_]{0,39}$/;
export const MAX_RADIO_STEPS = 21;                 // a scale with more steps is a number field
export const MAX_RADIO_CHOICES = 8;                // a choice with more labels is a list
export const DEFAULT_TEXT_CHARS = 500;
export const MAX_TEXT_CHARS = 2000;
const STYLE_URL = new URL("../css/survey.css", import.meta.url).href;

// ---------------------------------------------------------------- the addresses (the server's names; nothing else in this file spells an address)

export const PATHS = {
  list: "api/survey/list",
  check: "api/survey/check",
  one: (sid) => `api/survey/${sid}`,
  answers: (rid) => `api/rec/${rid}/survey`,
  file: (rid, kind, sid, style) => `api/rec/${rid}/survey/${kind === "table" ? "table_with_survey.csv" : "answers.csv"}?survey=${sid}&style=${style === "excel_de" ? "excel_de" : "csv"}`,
  importPreview: (rid) => `api/rec/${rid}/survey/import/preview`,
  importCommit: (rid) => `api/rec/${rid}/survey/import/commit`,
};

// ---------------------------------------------------------------- the words

export const TEXT = {
  unavailable: "The survey part did not load; the rest works. Restart GazeWake.",
  lead: "Questions that you write yourself, answered for this recording. The answers are saved on this PC, in GazeWake's notes folder, linked to this recording. They are not part of the recording's own files, and they are not sent anywhere.",
  linkNote: "Answers belong to this recording, not to a person. If the same person walked twice, answer once for each walk. Please do not ask for names or for anything else that identifies a person.",
  loading: "Loading ...",
  saving: "Saving ...",
  saved: "Saved.",
  couldNot: (why) => `Could not save. ${why}`,
  elsewhere: "Saved elsewhere. The answers of this recording were changed somewhere else in the meantime, so GazeWake loaded the newer ones. Your last change was not saved: please make it again.",
  listFailed: (why) => `The questionnaires could not be loaded. ${why}`,
  answersFailed: (why) => `The answers could not be loaded. ${why}`,
  answersNotLoaded: "The saved answers of this recording are not loaded yet, so nothing was saved. Wait a moment and try again.",
  unreadable: "GazeWake sent something this page cannot read. Reload this page; if it happens again, restart GazeWake.",
  tryAgain: "Try again",
  // the questionnaires
  questionnaireTitle: "Questionnaire",
  emptyTitle: "No questionnaire yet",
  emptyText: "A questionnaire is a short list of questions that you write as a small text file. This is an example with made-up wording. You can create it and change it, or write your own.",
  exampleLabel: "The example",
  createExample: "Create the example",
  writeOwn: "Write a questionnaire",
  pickLabel: "Questionnaire to answer",
  edit: "Edit the questions",
  newOne: "New questionnaire",
  problemsTitle: "Files that cannot be used",
  problemOpen: "Open in the editor",
  fileIssue: (name) => `${name} has a problem:`,
  unusedQuestions: (n) => `${n} question${n === 1 ? " is" : "s are"} not shown: this page does not know ${n === 1 ? "its" : "their"} kind.`,
  // the editor
  editorSummary: "Write or change a questionnaire",
  editorHelp: "A questionnaire is a small text file. A line that starts with # is a note for you. Start from the example and change it. Please do not ask for names or for anything else that identifies a person.",
  editorLabel: "Text of the questionnaire",
  fromExample: "Start from the example",
  check: "Check",
  save: "Save questions",
  remove: "Remove this questionnaire",
  checking: "Checking ...",
  fine: (n) => `No problems found${n ? `: ${n}.` : "."}`,
  savedFile: "Saved. The questionnaire is in the list.",
  removedFile: "Removed. The file was renamed, not deleted; the answers stay on this PC, linked to the recording.",
  askRemove: "Remove this questionnaire? The file is renamed, not deleted, and the answers already saved stay on this PC, linked to the recording.",
  askReplaceText: "Replace the text in the box with the example?",
  yesRemove: "Yes, remove it",
  yesReplace: "Yes, replace it",
  keep: "Keep it",
  needId: "The text needs a line like  id = \"my_questionnaire\"  at the top, before the first question. The id has small letters, digits and _ only.",
  fileChanged: "The questionnaire file was changed outside GazeWake after you opened it. Your text is still in the box. Press \"Load the newer file\" to see the newer text, or copy your text somewhere safe first.",
  loadNewer: "Load the newer file",
  fileGone: "The questionnaire file is not there any more. Your text is still in the box; press Save questions to write it again.",
  line: (l, c) => (l ? `Line ${l}${c ? `, column ${c}` : ""}: ` : ""),
  goToLine: "Go to this line",
  // the form
  answersTitle: "Answers for this recording",
  afterTitle: "After the walk",
  atTitle: "At a moment in the video",
  afterHint: "These questions are answered once for the whole recording.",
  atHint: "Pause the video at the moment you want to answer for, then press \"Answer at this moment\". The moment is kept while you answer.",
  notAnswered: "Not answered yet.",
  neededMark: " This question is marked as needed.",
  savedAnswer: (t) => `Saved answer: ${t}`,
  savedSkipped: "Saved: skipped.",
  notSavedYet: " You changed the answer: press Save answer to keep it.",
  saveAnswer: "Save answer",
  skip: "Skip",
  deleteAnswer: "Delete answer",
  answerNow: "Answer at this moment",
  momentLabel: "Moment",
  cancel: "Cancel",
  saveChange: "Save change",
  finishFirst: "Save or cancel the answer you are writing before you open another.",
  changedUnder: "The questionnaire was changed after this page loaded, so the form was loaded again. Please answer again.",
  formRebuilt: "The questionnaire was changed, so the form was built again. Answers that you had typed but not saved were cleared.",
  noAtAnswers: "No answers at a moment yet.",
  atCount: (n) => `${n} answer${n === 1 ? "" : "s"} at a moment: see the list below.`,
  missing: (n) => `${n} question${n === 1 ? " that is" : "s that are"} marked as needed ${n === 1 ? "has" : "have"} no answer yet. This is a reminder only; nothing is blocked.`,
  chooseOne: "Choose an answer first.",
  pickMany: "Tick at least one answer, or skip the question.",
  typeNumber: "Type a number first.",
  notANumber: "That is not a number.",
  notWhole: "Type a whole number.",
  typeText: "Type an answer first, or skip the question.",
  tooLong: (n) => `Use at most ${n} characters.`,
  range: (low, high) => (low !== null && high !== null ? `Type a number from ${low} to ${high}.` : low !== null ? `Type a number of ${low} or more.` : `Type a number of ${high} or less.`),
  chooseHere: "Choose an answer",
  yes: "Yes",
  no: "No",
  noNames: "Please do not type names.",
  maxChars: (n) => `At most ${n} characters.`,
  // the saved answers
  listTitle: "Saved answers",
  listNone: "No answers saved yet for this recording.",
  afterWalk: "After the walk",
  noTime: "No time",
  imported: "Imported",
  statusFlags: { not_in_questionnaire: "Not in the questionnaire now", no_longer_fits: "No longer fits the question" },
  jump: "Jump to this moment",
  edit1: "Edit",
  delete1: "Delete",
  askDelete1: "Delete this answer?",
  yesDelete: "Yes, delete",
  goneQuestion: (id) => `Question ${id}`,
  skippedValue: "Skipped",
  editHint: "Change the answer above, then press Save answer.",
  // erasure
  eraseTitle: "Delete the answers of this questionnaire",
  eraseAll: "Delete all answers of this questionnaire for this recording",
  askErase: (n) => `Delete ${n} answer${n === 1 ? "" : "s"} of this questionnaire from this recording? This cannot be undone.`,
  yesErase: "Yes, delete them",
  othersTitle: "Answers of questionnaires that are not in the list",
  othersText: (sid, n) => `The questionnaire ${sid} is not in the list now. Its ${n} answer${n === 1 ? " is" : "s are"} still saved on this PC, linked to this recording.`,
  othersDelete: "Delete these answers",
  // downloads
  downloadTitle: "Download",
  downloadLead: "Two files for R, SPSS and Excel: the answers, and the table of this recording (one row for each minute) with the answers added.",
  styleLegend: "File style",
  styleCsv: "Comma and decimal point (R, SPSS and most programs)",
  styleDe: "Semicolon and decimal comma (Excel with German or Austrian settings)",
  repeated: "Answers given after the walk are repeated on every row of the recording or the walk. They are one answer from the person, not a value that was measured every minute.",
  textLeftOut: "Free-text answers are left out of both files.",
  where: "The files are saved by your browser, in its download folder. They hold answers that people gave: move them to your protected project folder and delete the downloads.",
  answersFile: "Download the answers (CSV)",
  tableFile: "Download the table with the answers (CSV)",
  handed: "The file was handed to your browser. Look in its download folder.",
  downloadFailed: "GazeWake could not make the file. Try again; if it happens again, restart GazeWake.",
  chooseFirst: "Choose a questionnaire first.",
  importTitle: "Import answers",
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
const finiteOrNull = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);

function ensureStyleLink() {
  const have = Array.from(document.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === STYLE_URL);
  if (!have) {
    const link = el("link");
    link.rel = "stylesheet";
    link.href = STYLE_URL;
    document.head.appendChild(link);
  }
}

/** True when the session says that the server has the survey part (a list that holds "survey"). */
export function surveyAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

/**
 * Whether a key press belongs to the survey form (the tab stops it from going further): the arrow keys, Home, End, Page Up and Down, Delete, the digits and the
 * one-letter shortcuts of the player (A adds an annotation, G the gaze, S the sound). M, Escape, Tab, Space and Enter are not here: M opens and closes the drawer,
 * Escape leaves it, Tab moves, Space and Enter belong to the focused control already. A key with Ctrl, Alt or Meta is the browser's.
 */
export function ownsKey(ev) {
  if (!ev || ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return false;
  if (/^(?:Arrow(?:Left|Right|Up|Down)|Home|End|PageUp|PageDown|Delete|[0-9])$/.test(ev.key)) return true;
  const letter = shortcutKey(ev);
  return letter === "a" || letter === "g" || letter === "s";
}

/** "05:33.120 in the video (14:05:33 on the clock)". */
export function momentText(fmt, t) {
  if (!Number.isFinite(t)) return TEXT.noTime;
  return `${fmt.video(t)} in the video (${fmt.local(t)} on the clock)`;
}

/** A stored value as text for people. */
export function valueText(q, a) {
  if (a.skipped) return TEXT.skippedValue;
  const v = a.v;
  if (v === null || v === undefined) return "";
  if (typeof v === "boolean") return v ? TEXT.yes : TEXT.no;
  if (Array.isArray(v)) return v.map(String).join("; ");
  if (typeof v === "number") return q && q.type === "number" && q.unit ? `${v === 0 ? 0 : v} ${q.unit}` : String(v === 0 ? 0 : v);
  return String(v);
}

export function exportFileName(kind, sid, style) {
  const base = kind === "table" ? `gazewake_${sid}_table_with_survey` : `gazewake_survey_${sid}_answers`;       // the names gazewake/api_survey.py gives the files
  return `${base}${style === "excel_de" ? "_excel_de" : ""}.csv`;
}

/** The id of a questionnaire from its text: the line  id = "name"  before the first question; null when there is none. */
export function idOfText(text) {
  const head = String(text).split(/^\s*\[\[/m)[0];
  const m = /^[ \t]*id[ \t]*=[ \t]*"([^"\r\n]*)"[ \t]*(?:#.*)?$/m.exec(head);
  return m && ID_RE.test(m[1]) ? m[1] : null;
}

/** The character offset of the start of line `n` (1 is the first) in `text`, for "Go to this line". */
export function lineStart(text, n) {
  let at = 0;
  for (let i = 1; i < n; i++) {
    const next = text.indexOf("\n", at);
    if (next < 0) return text.length;
    at = next + 1;
  }
  return at;
}

function plainError(e) {
  return e && typeof e.message === "string" && e.message ? e.message : TEXT.unreadable;
}

// ---------------------------------------------------------------- the readers (what the server sends -> a fixed shape)

export function readErrors(list) {
  if (!Array.isArray(list)) return [];
  return list.filter((e) => isObj(e) && typeof e.message === "string").map((e) => ({
    line: Number.isInteger(e.line) ? e.line : null, column: Number.isInteger(e.column) ? e.column : null, message: e.message, code: str(e.code), question: Number.isInteger(e.question) ? e.question : null,
  }));
}

/** One question of a normalised definition; null for a kind this page does not know or a question that cannot be shown. */
export function readQuestion(q) {
  if (!isObj(q) || typeof q.id !== "string" || !ID_RE.test(q.id) || !TYPES.includes(q.type)) return null;
  const base = { id: q.id, text: str(q.text) || q.id, type: q.type, when: q.when === "at" ? "at" : "after", required: q.required === true, help: str(q.help) };
  if (q.type === "scale") {
    if (!Number.isInteger(q.min) || !Number.isInteger(q.max) || q.min >= q.max) return null;
    return { ...base, min: q.min, max: q.max, min_label: str(q.min_label), max_label: str(q.max_label) };
  }
  if (q.type === "choice" || q.type === "multi") {
    if (!Array.isArray(q.choices) || q.choices.length < 2 || !q.choices.every((c) => typeof c === "string" && c !== "")) return null;
    return { ...base, choices: q.choices.slice(), ordered: q.ordered === true };
  }
  if (q.type === "number") return { ...base, unit: str(q.unit), low: finiteOrNull(q.low), high: finiteOrNull(q.high) };
  if (q.type === "text") return { ...base, max_chars: Number.isInteger(q.max_chars) && q.max_chars > 0 ? Math.min(q.max_chars, MAX_TEXT_CHARS) : DEFAULT_TEXT_CHARS };
  return base;
}

/** A normalised definition -> { id, title, intro, questions, hidden } (hidden: how many questions could not be shown), or null. */
export function readDefinition(d) {
  if (!isObj(d) || typeof d.id !== "string" || !ID_RE.test(d.id) || !Array.isArray(d.questions)) return null;
  const questions = d.questions.map(readQuestion);
  return { id: d.id, title: str(d.title) || d.id, intro: str(d.intro), questions: questions.filter(Boolean), hidden: questions.filter((q) => !q).length };
}

function readEntry(e) {
  if (!isObj(e)) return null;
  const errors = readErrors(e.errors);
  if (typeof e.problem === "string" && e.problem) errors.push({ line: null, column: null, message: e.problem, code: "", question: null });
  const id = typeof e.id === "string" ? e.id : "";
  const definition = e.definition === undefined || e.definition === null ? null : readDefinition(e.definition);
  return {
    id, file: str(e.file) || id, title: str(e.title) || id, etag: str(e.etag) || null, questions: Number.isInteger(e.questions) ? e.questions : (definition ? definition.questions.length : 0),
    ok: e.ok !== false && errors.length === 0 && ID_RE.test(id), errors, text: typeof e.text === "string" ? e.text : null, definition,
  };
}

const readNotes = (x) => (Array.isArray(x) ? x.filter((n) => typeof n === "string" && n) : []);

/** The answer of the list route -> { surveys: [entry], example: {id, text}, notes }. Throws when it is not a list. */
export function readList(raw) {
  if (!isObj(raw) || !Array.isArray(raw.surveys)) throw new Error("list");
  const ex = isObj(raw.example) ? { id: str(raw.example.id), text: str(raw.example.text) } : { id: "", text: str(raw.example) };
  return { surveys: raw.surveys.map(readEntry).filter(Boolean), example: ex, notes: readNotes(raw.notes) };
}

/** The answers document -> { revision, notes, surveys: { id: [answer] } }. Throws when it is not one. */
export function readDoc(raw) {
  if (!isObj(raw) || !Number.isInteger(raw.revision) || raw.revision < 0 || !isObj(raw.surveys)) throw new Error("answers");
  const surveys = {};
  for (const [sid, s] of Object.entries(raw.surveys)) {
    if (!isObj(s) || !Array.isArray(s.answers)) continue;
    surveys[sid] = s.answers.filter((a) => isObj(a) && typeof a.id === "string" && a.id && typeof a.q === "string").map((a) => ({
      id: a.id, q: a.q, t_ms: finiteOrNull(a.t_ms), v: a.v === undefined ? null : a.v, skipped: a.skipped === true, src: a.src === "import" ? "import" : "viewer",
      status: ["not_in_questionnaire", "no_longer_fits"].includes(a.status) ? a.status : "ok",
    }));
  }
  return { revision: raw.revision, notes: readNotes(raw.notes), surveys };
}

// ---------------------------------------------------------------- the answer controls

function radioGroup(name, options, boxClass, optionClass, textFirst) {
  const box = el("div", boxClass);
  const inputs = [];
  for (const o of options) {
    const label = el("label", optionClass);
    const input = el("input");
    input.type = "radio";
    input.name = name;
    input.value = o.value;
    const text = el("span", "", o.text);
    if (textFirst) label.append(text, input); else label.append(input, text);
    box.append(label);
    inputs.push(input);
  }
  return {
    box, inputs,
    get: () => { const c = inputs.find((i) => i.checked); return c ? c.value : null; },
    set: (v) => { for (const i of inputs) i.checked = v !== null && v !== undefined && i.value === String(v); },
  };
}

function readNumberField(input, q, whole) {
  if (input.validity && input.validity.badInput) return { message: TEXT.notANumber };
  const t = input.value.trim();
  if (t === "") return { message: TEXT.typeNumber };
  const x = Number(t);
  if (!Number.isFinite(x)) return { message: TEXT.notANumber };
  if (whole && !Number.isInteger(x)) return { message: TEXT.notWhole };
  const low = q.type === "scale" ? q.min : q.low, high = q.type === "scale" ? q.max : q.high;
  if ((low !== null && x < low) || (high !== null && x > high)) return { message: TEXT.range(low, high) };
  return { value: x === 0 ? 0 : x };
}

/**
 * The control for one question. -> { box, read() -> {value} | {message}, write(value), focus(), onInput(fn) }.
 * `name` makes the radio groups of this tab unique (two tabs of the same page, two questions).
 */
export function makeControl(q, name) {
  const box = el("div", "sv-control");
  const listeners = [];
  const changed = () => listeners.forEach((f) => f());
  box.addEventListener("input", changed);
  box.addEventListener("change", changed);
  let read, write, focus;
  if (q.type === "scale" && q.max - q.min + 1 <= MAX_RADIO_STEPS) {
    const steps = [];
    for (let v = q.min; v <= q.max; v++) steps.push({ value: String(v), text: String(v) });
    const g = radioGroup(name, steps, "sv-scale", "sv-scale-opt", true);
    box.append(g.box);
    if (q.min_label || q.max_label) {
      const ends = el("div", "sv-scale-ends");
      ends.setAttribute("aria-hidden", "true");                    // said by the first and the last button instead (a screen reader would hear it twice)
      ends.append(el("span", "", `${q.min}: ${q.min_label}`.replace(/: $/, "")), el("span", "", `${q.max}: ${q.max_label}`.replace(/: $/, "")));
      box.append(ends);
      if (q.min_label) g.inputs[0].setAttribute("aria-label", `${q.min}: ${q.min_label}`);
      if (q.max_label) g.inputs[g.inputs.length - 1].setAttribute("aria-label", `${q.max}: ${q.max_label}`);
    }
    read = () => { const v = g.get(); return v === null ? { message: TEXT.chooseOne } : { value: Number(v) }; };
    write = (v) => g.set(v);
    focus = () => (g.inputs.find((i) => i.checked) || g.inputs[0]).focus();
  } else if (q.type === "scale" || q.type === "number") {
    const input = el("input", "sv-input");
    input.type = "number";
    input.step = q.type === "scale" ? "1" : "any";
    input.inputMode = "decimal";
    const low = q.type === "scale" ? q.min : q.low, high = q.type === "scale" ? q.max : q.high;
    if (low !== null) input.min = String(low);
    if (high !== null) input.max = String(high);
    input.setAttribute("aria-label", q.text);
    const line = el("div", "sv-inline");
    line.append(input);
    if (q.type === "number" && q.unit) line.append(el("span", "sv-unit", q.unit));
    box.append(line);
    if (q.type === "scale" && (q.min_label || q.max_label)) box.append(el("span", "sv-hint", `${q.min}: ${q.min_label} - ${q.max}: ${q.max_label}`));
    read = () => readNumberField(input, q, q.type === "scale");
    write = (v) => { input.value = typeof v === "number" ? String(v) : ""; };
    focus = () => input.focus();
  } else if (q.type === "choice" && q.choices.length <= MAX_RADIO_CHOICES) {
    const g = radioGroup(name, q.choices.map((c) => ({ value: c, text: c })), "sv-choices", "sv-choice", false);
    box.append(g.box);
    read = () => { const v = g.get(); return v === null ? { message: TEXT.chooseOne } : { value: v }; };
    write = (v) => g.set(v);
    focus = () => (g.inputs.find((i) => i.checked) || g.inputs[0]).focus();
  } else if (q.type === "choice") {
    const sel = el("select", "sv-select");
    const first = el("option", "", TEXT.chooseHere);
    first.value = "";
    sel.append(first);
    for (const c of q.choices) { const o = el("option", "", c); o.value = c; sel.append(o); }
    sel.setAttribute("aria-label", q.text);
    box.append(sel);
    read = () => (sel.value === "" ? { message: TEXT.chooseOne } : { value: sel.value });
    write = (v) => { sel.value = typeof v === "string" && q.choices.includes(v) ? v : ""; };
    focus = () => sel.focus();
  } else if (q.type === "multi") {
    const group = el("div", "sv-choices");
    const boxes = [];
    for (const c of q.choices) {
      const label = el("label", "sv-choice");
      const input = el("input");
      input.type = "checkbox";
      input.value = c;
      label.append(input, el("span", "", c));
      group.append(label);
      boxes.push(input);
    }
    box.append(group);
    read = () => { const v = boxes.filter((b) => b.checked).map((b) => b.value); return v.length ? { value: v } : { message: TEXT.pickMany }; };
    write = (v) => { const set = new Set(Array.isArray(v) ? v : []); for (const b of boxes) b.checked = set.has(b.value); };
    focus = () => boxes[0].focus();
  } else if (q.type === "yesno") {
    const g = radioGroup(name, [{ value: "yes", text: TEXT.yes }, { value: "no", text: TEXT.no }], "sv-choices", "sv-choice", false);
    box.append(g.box);
    read = () => { const v = g.get(); return v === null ? { message: TEXT.chooseOne } : { value: v === "yes" }; };
    write = (v) => g.set(v === true ? "yes" : v === false ? "no" : null);
    focus = () => (g.inputs.find((i) => i.checked) || g.inputs[0]).focus();
  } else {
    const area = el("textarea", "sv-textarea");
    area.rows = 3;
    area.maxLength = q.max_chars;
    area.setAttribute("aria-label", q.text);
    area.spellcheck = false;                                       // a browser's own spelling service may send the text away; this tab says that nothing is sent
    area.setAttribute("autocomplete", "off");
    box.append(area, el("p", "sv-hint", q.help.includes(TEXT.noNames) ? TEXT.maxChars(q.max_chars) : `${TEXT.noNames} ${TEXT.maxChars(q.max_chars)}`));       // (said once when the question's own help says it)
    read = () => {
      const t = area.value.trim();
      if (t === "") return { message: TEXT.typeText };
      if (t.length > q.max_chars) return { message: TEXT.tooLong(q.max_chars) };
      return { value: t };
    };
    write = (v) => { area.value = typeof v === "string" ? v : ""; };
    focus = () => area.focus();
  }
  return { box, read, write, focus, onInput: (fn) => listeners.push(fn) };
}

// ---------------------------------------------------------------- the tab

export function mount(host, ctx, options = {}) {
  ensureStyleLink();
  const rid = ctx.session.rid;
  const root = el("section", "sv-root");
  root.setAttribute("aria-label", "Survey");
  host.appendChild(root);
  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!surveyAvailable(ctx.session)) {
    root.appendChild(el("p", "sv-unavailable", TEXT.unavailable));
    return handle();
  }

  const uid = `sv-${Math.random().toString(36).slice(2, 8)}`;
  let destroyed = false;
  let uniq = 0;
  const say = (level, text) => ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));

  // the keys of the player, the annotation lane and the drawer stop at this tab's root (a radio group moves with the arrow keys, a number field takes digits)
  const onKeyDown = (ev) => { if (ownsKey(ev)) ev.stopPropagation(); };
  root.addEventListener("keydown", onKeyDown);

  // =========================================================== state
  let listState = "loading";                        // loading | ready | failed
  let entries = [];                                 // the questionnaires of the list
  let example = { id: "", text: "" };
  let listNotes = [];
  let currentId = null;                             // the questionnaire that is open
  let current = null;                               // { id, etag, text, definition } of the open one
  let docState = "loading";                         // loading | ready | failed
  let doc = { revision: 0, notes: [], surveys: {} };           // the answers as the server last said
  let style = prefs.get(STYLE_KEY, "csv") === "excel_de" ? "excel_de" : "csv";
  let saving = 0;
  let touched = 0;                                   // presses and focus moves of the person anywhere on the page, counted: a focus that is given back after a save is never taken from where the person put it meanwhile
  const onTouch = () => { touched += 1; };
  document.addEventListener("pointerdown", onTouch, true);
  document.addEventListener("focusin", onTouch, true);
  let listSerial = 0, docSerial = 0, openSerial = 0;
  let chain = Promise.resolve();                    // one write at a time
  const blocks = new Map();                         // question id -> block of the form
  let formFor = "";                                 // which definition the form was built for (id + etag)
  let importHandle = null;
  const editor = { sid: null, etag: null, conflict: false, loaded: "" };

  // =========================================================== the skeleton
  const status = el("p", "sv-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const retry = el("button", "sv-btn", TEXT.tryAgain);
  retry.type = "button";
  retry.hidden = true;
  const statusBox = el("div", "sv-statusbox");
  statusBox.append(status, retry);
  const intro = el("div", "sv-section");
  const notesBox = el("div", "sv-notes");
  intro.append(el("p", "sv-lead", TEXT.lead), el("p", "sv-hint", TEXT.linkNote), notesBox);

  const secQ = el("section", "sv-section");
  secQ.setAttribute("aria-labelledby", `${uid}-qtitle`);
  const qTitle = el("h3", "sv-title", TEXT.questionnaireTitle);
  qTitle.id = `${uid}-qtitle`;
  const pickerBox = el("div", "sv-picker");
  const emptyBox = el("div", "sv-empty");
  const problemsBox = el("div", "sv-problems-box");
  const editorBox = el("details", "sv-edit");
  secQ.append(qTitle, pickerBox, emptyBox, problemsBox, editorBox);

  const secA = el("section", "sv-section");
  secA.setAttribute("aria-labelledby", `${uid}-atitle`);
  const aTitle = el("h3", "sv-title", TEXT.answersTitle);
  aTitle.id = `${uid}-atitle`;
  const formIntro = el("p", "sv-intro");
  const missingLine = el("p", "sv-missing");
  const formBox = el("div", "sv-form");
  const listTitle = el("h4", "sv-subtitle", TEXT.listTitle);
  listTitle.tabIndex = -1;
  const listBox = el("ul", "sv-list");
  const eraseBox = el("div", "sv-actions");
  secA.append(aTitle, formIntro, missingLine, formBox, listTitle, listBox, eraseBox);

  const secD = el("section", "sv-section");
  secD.setAttribute("aria-labelledby", `${uid}-dtitle`);
  const dTitle = el("h3", "sv-title", TEXT.downloadTitle);
  dTitle.id = `${uid}-dtitle`;
  const dlStatus = el("p", "sv-hint");
  dlStatus.setAttribute("role", "status");
  dlStatus.setAttribute("aria-live", "polite");
  const styleBox = el("fieldset", "sv-fieldset");
  const dlButtons = el("div", "sv-actions");
  secD.append(dTitle, el("p", "sv-p", TEXT.downloadLead), styleBox, el("p", "sv-caveat", TEXT.repeated), el("p", "sv-hint", TEXT.textLeftOut), dlButtons, dlStatus, el("p", "sv-hint", TEXT.where));

  const secI = el("section", "sv-section");
  secI.setAttribute("aria-labelledby", `${uid}-ititle`);
  const iTitle = el("h3", "sv-title", TEXT.importTitle);
  iTitle.id = `${uid}-ititle`;
  const importHost = el("div", "sv-import-host");
  secI.append(iTitle, importHost);

  const secO = el("section", "sv-section");
  const othersBox = el("div", "sv-fields sv-others");
  secO.append(othersBox);

  root.append(statusBox, intro, secQ, secA, secD, secI, secO);

  /** The sentences the server adds about the files (for example that a damaged answers file was set aside). */
  function renderNotes() {
    notesBox.textContent = "";
    for (const n of new Set([...listNotes, ...doc.notes])) notesBox.append(el("p", "sv-note", n));
  }

  function setStatus(state, text) {
    if (destroyed) return;
    status.dataset.state = state;
    status.textContent = text;
  }
  let retryWith = null;
  function offerRetry(kind) {
    retryWith = kind;
    retry.hidden = !kind;
  }
  retry.addEventListener("click", () => {
    const what = retryWith;
    offerRetry(null);
    if (what === "list") loadList(true);
    else if (what === "answers") loadAnswers(true);
  });

  function btn(text, cls, onClick, label) {
    const b = el("button", `sv-btn ${cls || ""}`.trim(), text);
    b.type = "button";
    if (label) b.setAttribute("aria-label", label);
    b.addEventListener("click", onClick);
    return b;
  }

  /** A button that asks again before it acts: returns a container; the first press shows the question and two buttons. */
  function confirmable(label, ask, yesText, onYes, cls, ariaLabel) {
    const wrap = el("span", "sv-actions");
    const first = btn(label, cls, () => show(true), ariaLabel);
    const question = el("span", "sv-p", ask);
    question.hidden = true;
    const yes = btn(yesText, "sv-danger", () => { show(false); first.focus(); onYes(); });
    const no = btn(TEXT.keep, "", () => { show(false); first.focus(); });
    yes.hidden = no.hidden = true;
    function show(on) {
      first.hidden = on;
      question.hidden = yes.hidden = no.hidden = !on;
      if (on) no.focus();
    }
    wrap.append(first, question, yes, no);
    return wrap;
  }

  // =========================================================== loading
  const answersOf = (sid) => (sid && doc.surveys[sid]) || [];
  const questionOf = (qid) => (current ? current.definition.questions.find((q) => q.id === qid) || null : null);

  async function loadList(first) {
    const mine = ++listSerial;
    if (first) setStatus("loading", TEXT.loading);
    try {
      const next = readList(await ctx.api.getJson(PATHS.list));
      if (destroyed || mine !== listSerial) return;
      const before = JSON.stringify(entries.map((e) => [e.id, e.etag, e.ok, e.title, e.errors.length]));
      const changed = before !== JSON.stringify(next.surveys.map((e) => [e.id, e.etag, e.ok, e.title, e.errors.length])) || listState !== "ready";
      listState = "ready";
      entries = next.surveys;
      example = next.example;
      listNotes = next.notes;
      if (changed) await chooseCurrent();
      if (destroyed || mine !== listSerial) return;
      renderQuestionnaires();
      renderNotes();
      if (status.dataset.state === "loading") setStatus("idle", "");
    } catch (e) {
      if (destroyed || mine !== listSerial) return;
      listState = "failed";
      const text = e && e.name === "ApiError" ? plainError(e) : TEXT.unreadable;
      setStatus("error", TEXT.listFailed(text));
      offerRetry("list");
      renderQuestionnaires();
    }
  }

  async function loadAnswers(first) {
    const mine = ++docSerial;
    try {
      const next = readDoc(await ctx.api.getJson(PATHS.answers(rid)));
      if (destroyed || mine !== docSerial) return false;
      const was = docState;
      const same = was === "ready" && next.revision === doc.revision;
      docState = "ready";
      doc = next;
      if (!same) renderAnswers();
      if (first && status.dataset.state === "loading") setStatus("idle", "");
      return true;
    } catch (e) {
      if (destroyed || mine !== docSerial) return false;
      docState = "failed";
      setStatus("error", TEXT.answersFailed(e && e.name === "ApiError" ? plainError(e) : TEXT.unreadable));
      offerRetry("answers");
      return false;
    }
  }

  /** Keeps the questionnaire that is open when it is still there and usable, else opens the first usable one. */
  async function chooseCurrent() {
    const usable = entries.filter((e) => e.ok);
    const want = usable.find((e) => e.id === currentId) || usable[0] || null;
    const etagChanged = want && current && current.etag !== want.etag;
    if (etagChanged && want.id === currentId && JSON.stringify(current.definition) === JSON.stringify(want.definition)) {
      current = { id: want.id, etag: want.etag, text: want.text || "", definition: want.definition };         // only a comment or a space changed: the form, and what was typed into it, stay
      formFor = `${current.id}|${current.etag}`;
      return;
    }
    if ((want ? want.id : null) !== currentId || etagChanged || (want && !current)) await openSurvey(want ? want.id : null);
  }

  async function openSurvey(id) {
    const mine = ++openSerial;
    const lost = formFor !== "" && id !== null && id === currentId && [...blocks.values()].some((b) => (b.kind === "after" && b.dirty) || (b.kind === "at" && b.sheet));
    currentId = id;
    current = null;
    closeAllSheets();
    if (importHandle) importHandle.reset();
    if (!id) { renderAll(); return; }
    const entry = entries.find((e) => e.id === id);
    const found = entry && entry.ok && entry.definition ? { id, etag: entry.etag, text: entry.text || "", definition: entry.definition } : null;
    if (destroyed || mine !== openSerial) return;
    current = found;
    if (!found) currentId = null;
    renderAll();
    if (lost && found) setStatus("conflict", TEXT.formRebuilt);
  }

  // =========================================================== writing (one at a time, always with the revision the last answer brought)
  function write(sid, ops) {
    if (docState !== "ready") return Promise.resolve({ ok: false, message: TEXT.answersNotLoaded });          // the revision is not known: nothing is sent
    const run = () => doWrite(sid, ops);
    const p = chain.then(run, run);
    chain = p.catch(() => {});
    return p;
  }

  /**
   * Takes the answer of a write (the PUT and the commit of an import answer with the section of the ONE questionnaire they changed): that section is replaced, the sections of
   * the other questionnaires stay as they were, and the revision is the new one. (A GET answers with every section and replaces the whole document.) Throws when the answer is no document.
   */
  function takeWrite(raw, sid) {
    const next = readDoc(raw);
    doc = { revision: next.revision, notes: next.notes, surveys: { ...doc.surveys, [sid]: next.surveys[sid] || [] } };
    docState = "ready";
    docSerial += 1;                                  // an older GET that is still on its way must not bring back older answers
  }

  const STALE_CODES = new Set(["unknown_question", "not_a_choice", "wrong_type", "out_of_range", "not_whole", "duplicate_choice", "too_long", "needs_time", "has_time"]);      // what the server says when the form was made from an older text of the questionnaire
  const isConflict = (e) => !!e && e.status === 409 && (!e.body || !e.body.code || e.body.code === "revision" || e.body.code === "conflict");

  async function doWrite(sid, ops) {
    if (destroyed) return { ok: false };
    saving += 1;
    setStatus("saving", TEXT.saving);
    try {
      const raw = await ctx.api.putJson(PATHS.answers(rid), { revision: doc.revision, survey: sid, set: ops.set || [], remove: ops.remove || [] });
      if (destroyed) return { ok: false };
      try {
        takeWrite(raw, sid);
      } catch (e) {
        await loadAnswers(false);
      }
      renderAnswers();
      setStatus("saved", TEXT.saved);
      say("info", TEXT.saved);
      return { ok: true };
    } catch (e) {
      if (destroyed) return { ok: false };
      if (isConflict(e)) {
        await loadAnswers(false);
        renderAnswers();
        setStatus("conflict", TEXT.elsewhere);
        say("warn", TEXT.elsewhere);
        return { ok: false, conflict: true, message: TEXT.elsewhere };
      }
      if (e && e.status === 400 && e.body && STALE_CODES.has(e.body.code) && current) {
        const was = current.etag;
        await loadList(false);                                      // the questionnaire may have been edited in another program since this page loaded it
        if (destroyed) return { ok: false };
        if (!current || current.etag !== was) {
          setStatus("conflict", TEXT.changedUnder);
          say("warn", TEXT.changedUnder);
          return { ok: false, message: TEXT.changedUnder };
        }
      }
      const why = plainError(e);
      setStatus("error", TEXT.couldNot(why));
      say("warn", TEXT.couldNot(why));
      return { ok: false, message: why };
    } finally {
      saving -= 1;
    }
  }

  // =========================================================== the questionnaires
  let pickSel = null, pickSig = "";

  function renderQuestionnaires() {
    emptyBox.textContent = "";
    problemsBox.textContent = "";
    const usable = entries.filter((e) => e.ok);
    const broken = entries.filter((e) => !e.ok);
    emptyBox.hidden = !(listState === "ready" && entries.length === 0);
    if (!emptyBox.hidden) {
      emptyBox.append(el("h4", "sv-subtitle", TEXT.emptyTitle), el("p", "sv-p", TEXT.emptyText));
      const ex = el("pre", "sv-example", example.text);
      ex.tabIndex = 0;
      ex.setAttribute("aria-label", TEXT.exampleLabel);
      const actions = el("div", "sv-actions");
      const create = btn(TEXT.createExample, "sv-primary", () => createExample(create));
      create.disabled = example.text === "" || !ID_RE.test(example.id);
      actions.append(create, btn(TEXT.writeOwn, "", () => openEditor({ sid: null, etag: null, text: example.text })));
      emptyBox.append(ex, actions);
    }
    // the picker is rebuilt only when the list changed: a keyboard user who is choosing keeps the focus on the list
    const sig = JSON.stringify(entries.map((e) => [e.id, e.title, e.ok]));
    if (sig !== pickSig) {
      pickSig = sig;
      pickerBox.textContent = "";
      pickSel = null;
      if (usable.length) {
        const id = `${uid}-pick`;
        const label = el("label", "", TEXT.pickLabel);
        label.htmlFor = id;
        pickSel = el("select", "sv-select");
        pickSel.id = id;
        for (const e of usable) { const o = el("option", "", e.title); o.value = e.id; pickSel.append(o); }
        const chosen = pickSel;
        chosen.addEventListener("change", () => { openSurvey(chosen.value); });
        pickerBox.append(label, chosen, btn(TEXT.edit, "", () => { if (current) openEditor({ sid: current.id, etag: current.etag, text: current.text }); }, `${TEXT.edit} of the chosen questionnaire`));
      }
      if (usable.length || broken.length) pickerBox.append(btn(TEXT.newOne, "", () => openEditor({ sid: null, etag: null, text: example.text })));
    }
    if (pickSel && currentId && pickSel.value !== currentId) pickSel.value = currentId;
    pickerBox.hidden = pickerBox.childNodes.length === 0;
    if (broken.length) {
      problemsBox.append(el("h4", "sv-subtitle", TEXT.problemsTitle));
      const ul = el("ul", "sv-problems");
      for (const e of broken) {
        const li = el("li", "sv-problem");
        li.append(el("p", "sv-p", TEXT.fileIssue(e.file || e.id || "A questionnaire file")));
        const lines = el("ul", "sv-errors");
        for (const er of e.errors) lines.append(el("li", "", `${TEXT.line(er.line, er.column)}${er.message}`));
        li.append(lines);
        if (ID_RE.test(e.id)) li.append(btn(TEXT.problemOpen, "", () => openBroken(e.id), `${TEXT.problemOpen}: ${e.file || e.id}`));
        ul.append(li);
      }
      problemsBox.append(ul);
    }
    problemsBox.hidden = broken.length === 0;
    renderEditorShell();
  }

  async function createExample(button) {
    const sid = ID_RE.test(example.id) ? example.id : idOfText(example.text);
    if (!sid) { setStatus("error", TEXT.needId); return; }
    button.disabled = true;
    const ok = await saveFile(sid, example.text, null);
    if (!destroyed) button.disabled = false;
    if (ok && !destroyed) setStatus("saved", TEXT.savedFile);
  }

  /** Saves the text of a questionnaire (etag null: a new file). -> true when it was saved. A problem is shown in the editor, and on the status line when the editor is shut. */
  async function saveFile(sid, text, etag) {
    const existing = etag !== null;
    try {
      const answer = await ctx.api.putJson(PATHS.one(sid), { text, etag });
      if (destroyed) return false;
      currentId = sid;
      await loadList(false);
      if (destroyed) return false;
      const entry = entries.find((x) => x.id === sid);
      editor.etag = isObj(answer) && isObj(answer.survey) && typeof answer.survey.etag === "string" ? answer.survey.etag : (entry && entry.etag) || editor.etag;
      if (!current || current.id !== sid || (entry && entry.etag && current.etag !== entry.etag)) await openSurvey(sid);
      return true;
    } catch (e) {
      if (destroyed) return false;
      const problems = e && e.body ? readErrors(e.body.errors) : [];
      if (e && e.status === 409 && existing) {
        editor.conflict = true;
        showEditorMessage("error", TEXT.fileChanged);
        renderEditorErrors([]);
      } else {
        showEditorMessage("error", plainError(e));
        renderEditorErrors(problems);
        if (!editorBox.open || !problems.length) setStatus("error", plainError(e));
      }
      updateEditorButtons();
      return false;
    }
  }

  // ---- the editor (built once and kept: it holds the text the person is writing)
  let eArea = null, eStatus = null, eErrors = null, eFromDirect = null, eFromAsk = null, eRemove = null, eNewer = null;

  function renderEditorShell() {
    if (eArea) return;
    const summary = el("summary", "", TEXT.editorSummary);
    const body = el("div", "sv-edit-body");
    body.append(el("p", "sv-hint", TEXT.editorHelp));
    const id = `${uid}-text`;
    const label = el("label", "sv-field-label", TEXT.editorLabel);
    label.htmlFor = id;
    eArea = el("textarea", "sv-textarea sv-code");
    eArea.id = id;
    eArea.rows = 14;
    eArea.spellcheck = false;
    eArea.wrap = "off";
    eArea.addEventListener("input", () => updateEditorButtons());
    eStatus = el("p", "sv-status");
    eStatus.setAttribute("role", "status");
    eStatus.setAttribute("aria-live", "polite");
    eErrors = el("ul", "sv-errors");
    const buttons = el("div", "sv-actions");
    const fill = () => { eArea.value = example.text; updateEditorButtons(); eArea.focus(); };
    eFromDirect = btn(TEXT.fromExample, "", fill);
    eFromAsk = confirmable(TEXT.fromExample, TEXT.askReplaceText, TEXT.yesReplace, fill);
    eRemove = confirmable(TEXT.remove, TEXT.askRemove, TEXT.yesRemove, () => removeFile(), "sv-danger");
    eNewer = btn(TEXT.loadNewer, "", () => loadNewer());
    buttons.append(btn(TEXT.check, "", () => checkText()), btn(TEXT.save, "sv-primary", () => saveText()), eFromDirect, eFromAsk, eRemove, eNewer);
    body.append(label, eArea, eStatus, eErrors, buttons);
    editorBox.append(summary, body);
    updateEditorButtons();
  }

  function updateEditorButtons() {
    if (!eArea) return;
    const plain = eArea.value.trim() === "" || eArea.value === editor.loaded;       // nothing the person wrote would be lost
    eFromDirect.hidden = !example.text || !plain;
    eFromAsk.hidden = !example.text || plain;
    eRemove.hidden = !(editor.sid && editor.etag);
    eNewer.hidden = !(editor.conflict && editor.sid);
  }

  function showEditorMessage(state, text) {
    if (!eStatus) return;
    eStatus.dataset.state = state;
    eStatus.textContent = text;
  }

  function renderEditorErrors(errors) {
    if (!eErrors) return;
    eErrors.textContent = "";
    for (const er of errors) {
      const li = el("li");
      li.append(el("span", "", `${TEXT.line(er.line, er.column)}${er.message}`));
      if (er.line) li.append(btn(TEXT.goToLine, "sv-linkbtn", () => { const at = lineStart(eArea.value, er.line); eArea.focus(); eArea.setSelectionRange(at, at); }, `${TEXT.goToLine} ${er.line}`));
      eErrors.append(li);
    }
  }

  function openEditor({ sid, etag, text }) {
    renderEditorShell();
    editor.sid = sid;
    editor.etag = etag;
    editor.conflict = false;
    editor.loaded = text;
    eArea.value = text;
    renderEditorErrors([]);
    showEditorMessage("idle", "");
    editorBox.open = true;
    updateEditorButtons();
    eArea.focus();
  }

  async function openBroken(sid) {
    const entry = entries.find((e) => e.id === sid);
    if (!entry) return;
    openEditor({ sid, etag: entry.etag, text: entry.text || "" });
    renderEditorErrors(entry.errors);
  }

  async function checkText() {
    showEditorMessage("loading", TEXT.checking);
    try {
      const answer = await ctx.api.postJson(PATHS.check, { text: eArea.value });
      if (destroyed) return;
      const errors = readErrors(isObj(answer) ? answer.errors : []);
      const ok = isObj(answer) && answer.ok !== false && errors.length === 0;
      renderEditorErrors(errors);
      const s = isObj(answer) && isObj(answer.summary) ? answer.summary : null;
      const sum = s && Number.isInteger(s.questions) ? `${s.questions} question${s.questions === 1 ? "" : "s"}${Number.isInteger(s.after) && Number.isInteger(s.at) ? ` (${s.after} after the walk, ${s.at} at a moment)` : ""}` : "";
      showEditorMessage(ok ? "idle" : "error", ok ? TEXT.fine(sum) : `${errors.length} problem${errors.length === 1 ? "" : "s"} found.`);
    } catch (e) {
      if (destroyed) return;
      renderEditorErrors(e && e.body ? readErrors(e.body.errors) : []);
      showEditorMessage("error", plainError(e));
    }
  }

  async function saveText() {
    const text = eArea.value;
    const sid = editor.sid || idOfText(text);
    if (!sid) { showEditorMessage("error", TEXT.needId); renderEditorErrors([]); return; }
    showEditorMessage("loading", TEXT.saving);
    renderEditorErrors([]);
    const ok = await saveFile(sid, text, editor.sid ? editor.etag : null);
    if (ok && !destroyed) {
      editor.sid = sid;
      editor.conflict = false;
      editor.loaded = text;
      showEditorMessage("saved", TEXT.savedFile);
      updateEditorButtons();
    }
  }

  async function removeFile() {
    const sid = editor.sid;
    if (!sid) return;
    try {
      await ctx.api.putJson(PATHS.one(sid), { remove: true, etag: editor.etag });
      if (destroyed) return;
      editor.sid = null;
      editor.etag = null;
      editor.conflict = false;
      eArea.value = "";
      editor.loaded = "";
      if (currentId === sid) { currentId = null; current = null; }
      showEditorMessage("saved", TEXT.removedFile);
      await loadList(false);
      if (destroyed) return;
      const next = entries.find((e) => e.ok);
      await openSurvey(next ? next.id : null);
      updateEditorButtons();
    } catch (e) {
      if (destroyed) return;
      if (e && e.status === 409) { editor.conflict = true; showEditorMessage("error", TEXT.fileChanged); } else showEditorMessage("error", plainError(e));
      updateEditorButtons();
    }
  }

  async function loadNewer() {
    await loadList(false);
    if (destroyed) return;
    const entry = entries.find((e) => e.id === editor.sid);
    if (!entry) { showEditorMessage("error", TEXT.fileGone); return; }
    editor.etag = entry.etag;
    editor.conflict = false;
    editor.loaded = entry.text || "";
    eArea.value = editor.loaded;
    renderEditorErrors(entry.errors);
    showEditorMessage("idle", "");
    updateEditorButtons();
  }

  // =========================================================== the form
  function renderAll() {
    renderQuestionnaires();
    buildForm();
    renderAnswers();
    renderDownloads();
  }

  function buildForm() {
    const key = current ? `${current.id}|${current.etag}` : "";
    secA.hidden = !current;
    if (!current) { formFor = ""; formBox.textContent = ""; blocks.clear(); return; }
    if (key === formFor) return;
    formFor = key;
    formBox.textContent = "";
    blocks.clear();
    const def = current.definition;
    formIntro.textContent = def.intro;
    formIntro.hidden = def.intro === "";
    const after = def.questions.filter((q) => q.when === "after");
    const at = def.questions.filter((q) => q.when === "at");
    if (def.hidden) formBox.append(el("p", "sv-note", TEXT.unusedQuestions(def.hidden)));
    if (after.length) {
      formBox.append(el("h4", "sv-subtitle", TEXT.afterTitle), el("p", "sv-hint", TEXT.afterHint));
      for (const q of after) formBox.append(afterBlock(q).fieldset);
    }
    if (at.length) {
      formBox.append(el("h4", "sv-subtitle", TEXT.atTitle), el("p", "sv-hint", TEXT.atHint));
      for (const q of at) formBox.append(atBlock(q).fieldset);
    }
  }

  function questionShell(q) {
    // a group named by its question (not a fieldset: the legend of a long question breaks across the border of the box)
    const fieldset = el("div", "sv-q");
    fieldset.setAttribute("role", "group");
    fieldset.dataset.q = q.id;
    const label = el("p", "sv-q-text", q.text);
    label.id = `${uid}-${++uniq}-q`;
    fieldset.setAttribute("aria-labelledby", label.id);
    fieldset.append(label);
    if (q.help) fieldset.append(el("p", "sv-q-help", q.help));
    return fieldset;
  }

  function afterBlock(q) {
    const fieldset = questionShell(q);
    const control = makeControl(q, `${uid}-${++uniq}-${q.id}`);
    const stateLine = el("p", "sv-q-state");
    const error = el("p", "sv-error");
    error.setAttribute("role", "alert");
    error.hidden = true;
    const block = { q, kind: "after", fieldset, control, stateLine, error, dirty: false, saved: null, busy: false, buttons: el("div", "sv-actions") };
    const save = btn(TEXT.saveAnswer, "sv-primary", () => saveAfter(block, false), `${TEXT.saveAnswer}: ${q.text}`);
    const skip = btn(TEXT.skip, "", () => saveAfter(block, true), `${TEXT.skip}: ${q.text}`);
    const erase = btn(TEXT.deleteAnswer, "", () => removeAnswer(block.saved, block), `${TEXT.deleteAnswer}: ${q.text}`);
    block.save = save; block.skip = skip; block.erase = erase;
    block.buttons.append(save, skip, erase);
    control.onInput(() => { block.dirty = true; showError(block, ""); refreshBlock(block); });
    fieldset.append(control.box, error, block.buttons, stateLine);
    blocks.set(q.id, block);
    return block;
  }

  function atBlock(q) {
    const fieldset = questionShell(q);
    const stateLine = el("p", "sv-q-state");
    const sheetHost = el("div", "sv-sheet-host");
    const block = { q, kind: "at", fieldset, stateLine, sheetHost, sheet: null, buttons: el("div", "sv-actions") };
    const open = btn(TEXT.answerNow, "sv-primary", () => openSheet(block, null), `${TEXT.answerNow}: ${q.text}`);
    block.open = open;
    block.buttons.append(open);
    fieldset.append(block.buttons, sheetHost, stateLine);
    blocks.set(q.id, block);
    return block;
  }

  /** A button that is switched off while its answer is on the way drops the keyboard focus to the page, where A, G, S, the digits and the arrows belong to the player:
   *  the element that had the focus when the save began gets it back when the save is over (if the focus is still lost, the element is still there and on, and the person has
   *  neither pressed nor moved the focus anywhere in the meantime). */
  function restoreFocus(had, mark) {
    const now = document.activeElement;
    if (mark === touched && had && had !== document.body && had.isConnected && !had.disabled && !had.hidden && !had.closest("[hidden]") && (!now || now === document.body)) had.focus({ preventScroll: true });
  }

  function showError(block, text) {
    block.error.textContent = text;
    block.error.hidden = !text;
  }

  /** The last saved answer of a question that is asked once. */
  function savedAfter(qid) {
    const list = answersOf(currentId).filter((a) => a.q === qid && a.t_ms === null);
    return list.length ? list[list.length - 1] : null;
  }

  function refreshBlock(block) {
    const q = block.q;
    if (block.kind === "after") {
      const saved = savedAfter(q.id);
      block.saved = saved;
      block.fieldset.dataset.answered = saved ? "true" : "false";
      block.fieldset.dataset.missing = !saved && q.required ? "true" : "false";
      let line = saved ? (saved.skipped ? TEXT.savedSkipped : TEXT.savedAnswer(valueText(q, saved))) : `${TEXT.notAnswered}${q.required ? TEXT.neededMark : ""}`;
      if (block.dirty) line += TEXT.notSavedYet;
      block.stateLine.textContent = line;
      block.erase.hidden = !saved;
      block.save.disabled = block.busy;
      block.skip.disabled = block.busy;
      block.erase.disabled = block.busy;
    } else {
      const n = answersOf(currentId).filter((a) => a.q === q.id).length;
      block.stateLine.textContent = n ? TEXT.atCount(n) : TEXT.noAtAnswers;
    }
  }

  /** Puts the saved answers into the controls that the person has not changed. */
  function syncControls() {
    for (const block of blocks.values()) {
      if (block.kind !== "after") continue;
      const saved = savedAfter(block.q.id);
      if (!block.dirty) block.control.write(saved && !saved.skipped ? saved.v : null);
      refreshBlock(block);
    }
  }

  async function saveAfter(block, skip) {
    if (block.busy || !current) return;
    const q = block.q;
    let record;
    if (skip) record = { q: q.id, t_ms: null, v: null, skipped: true };
    else {
      const r = block.control.read();
      if ("message" in r) { showError(block, r.message); block.control.focus(); return; }
      record = { q: q.id, t_ms: null, v: r.value };
    }
    showError(block, "");
    if (block.saved) record.id = block.saved.id;
    const had = document.activeElement, mark = touched;
    block.busy = true;
    refreshBlock(block);
    const res = await write(currentId, { set: [record] });
    block.busy = false;
    if (destroyed) return;
    if (res.ok) block.dirty = false; else if (res.message && !res.conflict) showError(block, res.message);
    syncControls();
    restoreFocus(had, mark);
  }

  async function removeAnswer(record, block) {
    if (!record || (block && block.busy)) return;
    const had = document.activeElement, mark = touched;
    if (block) { block.busy = true; refreshBlock(block); }
    const res = await write(currentId, { remove: [record.id] });
    if (block) block.busy = false;
    if (destroyed) return;
    if (res.ok && block) { block.dirty = false; block.control.write(null); }
    syncControls();
    if (res.ok) listTitle.focus({ preventScroll: true }); else restoreFocus(had, mark);
  }

  // ---- the answer sheet of a question that is asked at a moment
  function openSheet(block, record) {
    if (!current) return;
    if (block.sheet) {
      const same = !record || (block.sheet.record && block.sheet.record.id === record.id);
      if (same) {
        if (!record && !block.sheet.record) {         // pressed again: the moment of THIS press is the one
          block.sheet.t = ctx.clock.t;
          block.sheet.time.textContent = `${TEXT.momentLabel}: ${momentText(ctx.fmt, block.sheet.t)}`;
        }
        block.sheet.control.focus();
        return;
      }
      if (block.sheet.busy || block.sheet.dirty) {    // an answer on its way or half written is never thrown away by a press on another Edit
        block.sheet.error.textContent = TEXT.finishFirst;
        block.sheet.error.hidden = false;
        block.sheet.control.focus();
        return;
      }
      closeSheet(block, false);                       // another answer is to be changed: its sheet replaces this one
    }
    const q = block.q;
    const t = record ? record.t_ms : ctx.clock.t;       // taken NOW, when the sheet opens, not when the answer is saved
    const sheet = { t, record, control: makeControl(q, `${uid}-${++uniq}-${q.id}`), busy: false, dirty: false };
    const box = el("div", "sv-sheet");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", `${TEXT.answerNow}: ${q.text}`);
    sheet.time = el("p", "sv-sheet-time", `${TEXT.momentLabel}: ${momentText(ctx.fmt, t)}`);
    sheet.time.id = `${uid}-${++uniq}-t`;
    box.setAttribute("aria-describedby", sheet.time.id);            // the moment that this sheet keeps is read with the name of the group
    sheet.error = el("p", "sv-error");
    sheet.error.setAttribute("role", "alert");
    sheet.error.hidden = true;
    if (record) sheet.control.write(record.skipped ? null : record.v);
    sheet.control.onInput(() => { sheet.error.hidden = true; sheet.dirty = true; });
    const save = btn(record ? TEXT.saveChange : TEXT.saveAnswer, "sv-primary", () => saveSheet(block), `${record ? TEXT.saveChange : TEXT.saveAnswer}: ${q.text}`);
    const cancel = btn(TEXT.cancel, "", () => closeSheet(block, true), `${TEXT.cancel}: ${q.text}`);
    sheet.save = save; sheet.cancel = cancel;
    const actions = el("div", "sv-actions");
    actions.append(save, cancel);
    box.append(sheet.time, sheet.control.box, sheet.error, actions);
    sheet.box = box;
    block.sheet = sheet;
    block.sheetHost.append(box);
    sheet.control.focus();
  }

  function closeSheet(block, focusBack) {
    if (!block.sheet) return;
    block.sheet.box.remove();
    block.sheet = null;
    if (focusBack) block.open.focus();
  }

  function closeAllSheets() {
    for (const block of blocks.values()) if (block.kind === "at") closeSheet(block, false);
  }

  async function saveSheet(block) {
    const sheet = block.sheet;
    if (!sheet || sheet.busy || !current) return;
    const r = sheet.control.read();
    if ("message" in r) { sheet.error.textContent = r.message; sheet.error.hidden = false; sheet.control.focus(); return; }
    const record = { q: block.q.id, t_ms: sheet.t, v: r.value };
    if (sheet.record) record.id = sheet.record.id;
    const had = document.activeElement, mark = touched;
    sheet.busy = true;
    sheet.save.disabled = true;
    block.open.disabled = true;                       // pressing "Answer at this moment" while this save runs would only change the label of a sheet that is about to close
    const res = await write(currentId, { set: [record] });
    if (destroyed) return;
    sheet.busy = false;
    sheet.save.disabled = false;
    block.open.disabled = false;
    if (block.sheet !== sheet) return;                // the form was built again meanwhile: this sheet is gone, and no other sheet is touched
    if (res.ok) closeSheet(block, true);
    else {
      if (res.message) { sheet.error.textContent = res.conflict ? TEXT.elsewhere : res.message; sheet.error.hidden = false; }      // the typed answer and the moment stay for another try
      restoreFocus(had, mark);
    }
  }

  // =========================================================== the saved answers
  function renderAnswers() {
    if (destroyed) return;
    renderNotes();
    syncControls();
    for (const block of blocks.values()) if (block.kind === "at") refreshBlock(block);
    const list = answersOf(currentId);
    const order = current ? new Map(current.definition.questions.map((q, i) => [q.id, i])) : new Map();
    const sorted = list.map((a, i) => ({ a, i })).sort((x, y) => (order.has(x.a.q) ? order.get(x.a.q) : 1e9) - (order.has(y.a.q) ? order.get(y.a.q) : 1e9)
      || (x.a.t_ms === null ? -1 : x.a.t_ms) - (y.a.t_ms === null ? -1 : y.a.t_ms) || x.i - y.i).map((x) => x.a);
    listBox.textContent = "";
    if (!sorted.length) listBox.append(el("li", "sv-none", TEXT.listNone));
    for (const a of sorted) listBox.append(answerRow(a));
    // reminder for questions marked as needed (advisory only)
    let missing = 0;
    if (current) for (const q of current.definition.questions) if (q.required && !list.some((a) => a.q === q.id)) missing += 1;
    missingLine.textContent = missing ? TEXT.missing(missing) : "";
    missingLine.hidden = !missing;
    // delete all
    eraseBox.textContent = "";
    if (list.length) eraseBox.append(confirmable(TEXT.eraseAll, TEXT.askErase(list.length), TEXT.yesErase, () => eraseAll(currentId, list.map((a) => a.id)), "sv-danger"));
    renderOthers();
  }

  function answerRow(a) {
    const q = questionOf(a.q);
    const li = el("li", "sv-answer");
    li.dataset.id = a.id;
    li.dataset.flag = a.status !== "ok" || !q ? "true" : "false";
    const main = el("div", "sv-answer-main");
    main.append(el("span", "sv-answer-q", q ? q.text : TEXT.goneQuestion(a.q)), el("span", "sv-answer-v", q ? valueText(q, a) : valueText(null, a)));
    const meta = el("div", "sv-answer-meta");
    meta.append(el("span", "", a.t_ms === null ? TEXT.afterWalk : momentText(ctx.fmt, a.t_ms)));
    if (a.src === "import") meta.append(el("span", "sv-chip", TEXT.imported));
    const flag = !q ? "not_in_questionnaire" : a.status;
    if (flag !== "ok") { const chip = el("span", "sv-chip", TEXT.statusFlags[flag]); chip.dataset.kind = "flag"; meta.append(chip); }
    const actions = el("div", "sv-actions");
    const what = q ? q.text : TEXT.goneQuestion(a.q);
    if (a.t_ms !== null) actions.append(btn(TEXT.jump, "", () => ctx.clock.seek(a.t_ms, "survey"), `${TEXT.jump}: ${what}`));
    if (q) actions.append(btn(TEXT.edit1, "", () => editAnswer(a), `${TEXT.edit1}: ${what}`));
    actions.append(confirmable(TEXT.delete1, TEXT.askDelete1, TEXT.yesDelete, () => removeAnswer(a, blocks.get(a.q) && blocks.get(a.q).kind === "after" ? blocks.get(a.q) : null), "", `${TEXT.delete1}: ${what}`));
    li.append(main, meta, actions);
    return li;
  }

  function editAnswer(a) {
    const block = blocks.get(a.q);
    if (!block) return;
    if (block.kind === "at") {
      openSheet(block, a);
      return;
    }
    block.control.write(a.skipped ? null : a.v);
    block.dirty = true;
    refreshBlock(block);
    block.fieldset.scrollIntoView({ block: "nearest" });
    block.control.focus();
    setStatus("idle", TEXT.editHint);
  }

  async function eraseAll(sid, ids) {
    const res = await write(sid, { remove: ids });
    if (destroyed) return;
    if (res.ok) {
      for (const block of blocks.values()) if (block.kind === "after") { block.dirty = false; block.control.write(null); }
      syncControls();
      listTitle.focus({ preventScroll: true });
    }
  }

  function renderOthers() {
    othersBox.textContent = "";
    const known = new Set(entries.filter((e) => e.ok).map((e) => e.id));
    const gone = Object.entries(doc.surveys).filter(([sid, list]) => !known.has(sid) && list.length);
    secO.hidden = gone.length === 0;
    if (!gone.length) return;
    othersBox.append(el("h3", "sv-title", TEXT.othersTitle));
    for (const [sid, list] of gone) {
      const row = el("div", "sv-field");
      row.append(el("p", "sv-p", TEXT.othersText(sid, list.length)));
      row.append(confirmable(TEXT.othersDelete, TEXT.askErase(list.length), TEXT.yesErase, () => write(sid, { remove: list.map((a) => a.id) }), "sv-danger"));
      othersBox.append(row);
    }
  }

  // =========================================================== download
  function renderStyle() {
    styleBox.textContent = "";
    styleBox.append(el("legend", "sv-legend", TEXT.styleLegend));
    for (const [value, text] of [["csv", TEXT.styleCsv], ["excel_de", TEXT.styleDe]]) {
      const label = el("label", "sv-choice");
      const r = el("input");
      r.type = "radio";
      r.name = `${uid}-style`;
      r.value = value;
      r.checked = style === value;
      r.addEventListener("change", () => { if (r.checked) { style = value; prefs.set(STYLE_KEY, value); } });
      label.append(r, el("span", "", text));
      styleBox.append(label);
    }
  }

  let dlButtonsBuilt = false;
  function renderDownloads() {
    if (!dlButtonsBuilt) {
      dlButtonsBuilt = true;
      renderStyle();
      dlButtons.append(btn(TEXT.answersFile, "", () => download("answers")), btn(TEXT.tableFile, "", () => download("table")));
    }
    for (const b of dlButtons.querySelectorAll("button")) b.disabled = !current;
    secD.hidden = !current;
    secI.hidden = !current;
  }

  async function download(kind) {
    if (!current) { dlStatus.textContent = TEXT.chooseFirst; return; }
    dlStatus.textContent = "";
    let url = "";
    try {
      const buffer = await ctx.api.getBin(PATHS.file(rid, kind, current.id, style));
      if (destroyed) return;
      url = URL.createObjectURL(new Blob([buffer], { type: "text/csv" }));
      const a = el("a");
      a.href = url;
      a.download = exportFileName(kind, current.id, style);
      a.hidden = true;
      document.body.append(a);
      a.click();
      a.remove();
      dlStatus.textContent = TEXT.handed;
    } catch (e) {
      if (!destroyed) dlStatus.textContent = e && e.name === "ApiError" ? plainError(e) : TEXT.downloadFailed;
    } finally {
      if (url) setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  }

  // =========================================================== the import
  importHandle = mountImport(importHost, {
    api: ctx.api, fmt: ctx.fmt, paths: { preview: PATHS.importPreview(rid), commit: PATHS.importCommit(rid) },
    survey: () => (current ? { id: current.id, definition: current.definition } : null),
    revision: () => doc.revision,
    afterImport: async (raw) => {
      try {
        takeWrite(raw, current ? current.id : "");    // the commit answers with the document of the questionnaire it changed
      } catch (e) {
        await loadAnswers(false);
      }
      renderAnswers();
    },
    onConflict: async () => { await loadAnswers(false); renderAnswers(); setStatus("conflict", TEXT.elsewhere); say("warn", TEXT.elsewhere); },
    say,
  });

  // =========================================================== start
  renderAll();
  loadList(true);
  loadAnswers(true);

  return {
    resize() { /* the layout is fluid */ },
    onShow() { if (!saving) { loadList(false); loadAnswers(false); } },
    onHide() { /* nothing to stop */ },
    destroy() {
      destroyed = true;
      listSerial += 1; docSerial += 1; openSerial += 1;
      root.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onTouch, true);
      document.removeEventListener("focusin", onTouch, true);
      if (importHandle) importHandle.destroy();
      root.remove();
    },
    /** For the self-test: what the tab holds, read only. */
    state() {
      return {
        available: true, listState, docState, currentId, revision: doc.revision, saving: saving > 0, style, status: status.dataset.state || "", statusText: status.textContent,
        answers: answersOf(currentId).length, entries: entries.map((e) => e.id), editorOpen: editorBox.open, import: importHandle ? importHandle.state() : null,
        sheets: [...blocks.values()].filter((b) => b.sheet).map((b) => ({ q: b.q.id, t: b.sheet.t, edit: !!b.sheet.record })),
      };
    },
  };
}
