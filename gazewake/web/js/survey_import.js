// The import wizard of the "Survey" tab (js/survey.js): answers that were collected somewhere else (a CSV file) into the questionnaire that is open.
//
//   mountImport(host, env) -> { destroy(), reset(), state() }
//     env = { api, fmt, paths: {preview, commit}, survey() -> {id, definition} | null, revision() -> number | null, afterImport(result) -> Promise, onConflict() -> Promise,
//             say(level, text) }       (paths: the two addresses; survey.js holds every address of the tab in one block)
//
// WHAT THE PAGE DOES. It reads the picked file here (File.arrayBuffer, a strict UTF-8 decoder, then Windows-1252 for a file that Excel saved with an old code page),
// measures the JSON body it is about to send against the server's limit and, when it is too big, says "split the file" WITHOUT sending anything, and then asks
// the server in steps. The import is STATELESS: the file travels again with every request, nothing is kept on the server between a preview and the import.
//   1. preview with no mapping      -> the columns (number and title) and a suggested mapping;
//   2. preview with the mapping     -> what would be imported: counts, notes, problems by row and column NUMBER, the rows, earlier imports, the reason for a refusal;
//   3. commit                       -> the import. The tab then loads the saved answers again (afterImport).
// WHAT THE PAGE NEVER DOES. It never sends a request before the person asked for it (no preview per key press: a change of any choice only marks the preview as out
// of date), it never shows a cell of the file except the titles of the columns and the answers of the rows that are ready (the server sends exactly these), it never
// keeps the name of the file, and it never offers to tick rows when the preview could not list all of them (then the server's own choice of rows is used).
//
// THE SERVER (gazewake/api_survey.py; the functions readPreview and wireBody are the ONE place to change when its answers differ; the text of gazewake/survey_import.py
// is the truth for the shapes of preview and commit):
//   POST api/rec/<rid>/survey/import/preview   body { survey: <id>, file: <text>, mapping: null | {...}, offset_min: <int>, rows: null | [row numbers],
//                                                    replace_batch: [batch ids], overwrite: <bool> }
//        answer: survey_import.preview(...) plus { survey, revision, matching_available }   { encoding, delimiter, header_row, rows_in_file, columns: [{n, name, filled, kind}], suggested, mapping, batch,
//                rows: [{row, state, reason, match, selected, t_ms, answers: [{q, v, skipped?}]}], rows_more, errors: [{row, column, code, message}], errors_total,
//                counts: {rows_in_file, rows_ready, rows_error, skipped, rows, answers, duplicates, conflicts, removed}, conflicts, earlier_imports: [{batch, answers,
//                same_file}], notes, time_zone, can_commit, refusal: null | {code, message, row, column} }
//   POST api/rec/<rid>/survey/import/commit   the same body plus  revision  (the revision the PREVIEW worked from); 409 {code: "conflict"} when the answers changed since;
//        answer: the answers document of the recording (as api/rec/<rid>/survey) plus  imported: {batch, counts: {rows, answers, duplicates, conflicts, removed}, conflicts, notes}.
//        `revision` is where this page differs from the tab: the commit asks for the revision of the answers the preview was worked out from, so a save in between is a 409.
// A refusal is 400 { error, code } (409 for a clash with the saved answers); the sentence is shown word for word.
export const MAX_BODY_BYTES = 1000000;             // the server refuses a request body above this (gazewake/server.py MAX_BODY); the page measures the JSON itself
export const MAX_OFFSET_MIN = 1440;                // gazewake/survey_import.py MAX_OFFSET_MIN
export const MAX_LISTED_ROWS = 500;
export const TIME_FORMATS = ["auto", "unix_s", "unix_ms", "video_s"];
export const DECIMALS = ["auto", "point", "comma"];
export const KNOWN_REASONS = {
  not_this_participant: "Another participant",
  outside_recording: "Time outside the recording",
  no_answers: "No answer in the chosen columns",
  other_survey: "Another questionnaire",
  question_not_in_questionnaire: "Question not in the questionnaire",
};

export const TEXT = {
  title: "Import answers from a spreadsheet",
  lead: "Use this when answers were collected somewhere else and saved as a CSV file (in Excel: Save as, then CSV UTF-8). GazeWake reads the file on this PC and sends it only "
    + "to GazeWake on this PC. The file is not kept: it is sent again with each step.",
  participants: "If the file has a column with participant names or numbers, choose it below. GazeWake uses it only to pick the rows of this recording and does not keep it.",
  chooseFile: "CSV file",
  noQuestionnaire: "Choose a questionnaire first. The import puts the answers into the questionnaire that is open.",
  reading: "Reading the file ...",
  asking: "Checking the file ...",
  working: "Working out what would be imported ...",
  importing: "Importing ...",
  split: "This file is too big to send in one go (the limit is about 700 KB of CSV text). Split it into smaller files, for example one file per day, and import them one after the other.",
  utf16: "The file is saved as UTF-16 ('Unicode text'). Save it again as 'CSV UTF-8' and try again.",
  binary: "This is not a text file. If it is an Excel workbook, use 'Save as' in Excel and choose 'CSV UTF-8'.",
  empty: "The file is empty.",
  unreadable: "GazeWake could not read that file. Check that it is still there, then try again.",
  layoutLegend: "How the file is laid out",
  wide: "One row per person, one column per question (the usual export of a survey tool)",
  long: "One row per answer (a file that GazeWake saved)",
  questionColumn: "Column for this question",
  notInFile: "(not in the file)",
  noneChosen: "(none)",
  allRows: "(none: every row is for this recording)",
  surveyColumn: "Column with the questionnaire (if there is one)",
  questionIdColumn: "Column with the question",
  answerColumn: "Column with the answer",
  skippedColumn: "Column that says skipped (if there is one)",
  timeColumn: "Column with the time of the answer",
  timeHint: "Needed for questions that are asked at a moment in the video.",
  timeFormat: "The times are written as",
  formats: { auto: "Dates and times like 2027-07-20 14:30", unix_s: "Seconds since 1970", unix_ms: "Milliseconds since 1970", video_s: "Seconds from the start of the video" },
  participantColumn: "Column with the participant (optional)",
  decimal: "Numbers are written with",
  decimals: { auto: "Let GazeWake find out", point: "A decimal point (3.5)", comma: "A decimal comma (3,5)" },
  offset: "Move the times in the file by",
  offsetUnits: { minutes: "minutes", hours: "hours" },
  offsetHint: "Use this when the clock of the device that wrote the times was off, for example by a whole hour. Times in a file are only as good as that clock. "
    + "A time can be moved by 24 hours at most, either way.",
  show: "Show what would be imported",
  stale: "You changed a choice. Press \"Show what would be imported\" to see what it does before you import.",
  doImport: (n) => `Import ${n} answer${n === 1 ? "" : "s"}`,
  startAgain: "Choose another file",
  earlierLegend: "Earlier imports in this recording",
  replaceEarlier: (n, same) => `Replace the earlier import of ${n} answer${n === 1 ? "" : "s"}${same ? " (this same file)" : ""}`,
  overwrite: "Replace the answers that are saved already for questions that are asked once after the walk",
  rowsTitle: "Rows",
  rowsMore: "The file has more rows than can be listed here, so all rows of this recording are imported. To import fewer, split the file.",
  rowsHint: "Tick the rows to import. Rows with a problem cannot be ticked.",
  matchWords: { yes: "This recording", no: "Another participant", unknown: "Not clear" },
  problemsTitle: "Problems",
  problemsMore: (n) => `${n} more problem${n === 1 ? "" : "s"} are not listed.`,
  unknownColumns: "The server's answer did not list the columns of the file. Try again.",
  tickWord: "Import this row",
  refusalTitle: "This cannot be imported yet:",
  duplicateColumn: "Each column can be used for one thing only. Change one of the choices.",
  noAnswerColumn: "Choose at least one column that holds answers.",
  noQuestionOrAnswer: "Choose the column with the question and the column with the answer.",
  needTime: "Some of the chosen questions are asked at a moment in the video. Choose the column that holds the time.",
  offsetBad: "The shift must be a whole number, at most 24 hours either way.",
  offsetNotForVideo: "A shift is for clock times. Leave it empty for times counted from the start of the video.",
  imported: (n, removed) => `Imported ${n} answer${n === 1 ? "" : "s"}${removed ? `; ${removed} from the earlier import ${removed === 1 ? "was" : "were"} replaced` : ""}. They are in the list of saved answers.`,
  conflict: "The answers of this recording were changed somewhere else in the meantime, so GazeWake loaded the newer ones. Nothing was imported. Check the preview again and import once more.",
  noMatching: "GazeWake cannot tell which rows belong to this recording: its folder is not named like the folders of the study. Tick the rows yourself.",
};

// ---------------------------------------------------------------- helpers that need no page

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/** How many bytes the JSON of `body` takes on the wire (UTF-8), the way js/api.js writes it. Infinity when the body cannot be written as JSON. */
export function bodyBytes(body) {
  try {
    const text = JSON.stringify(body);
    return typeof text === "string" ? new TextEncoder().encode(text).length : Infinity;
  } catch (e) {
    return Infinity;
  }
}

/** True when the server would refuse the body for its size, or when it cannot be sent at all. A small margin keeps clear of the exact limit. */
export function tooBig(body) {
  return bodyBytes(body) > MAX_BODY_BYTES - 64;
}

export class FileProblem extends Error {
  constructor(message) {
    super(message);
    this.name = "FileProblem";
  }
}

/**
 * The text of a picked file: UTF-8 (a byte-order mark is dropped), or, when the bytes are not valid UTF-8, Windows-1252 (what an older Excel writes).
 * -> { text, encoding: "utf-8" | "windows-1252" }; throws FileProblem with a plain sentence for an empty file, UTF-16, a binary file and one that is far too big.
 */
export function decodeFile(buffer) {
  const bytes = new Uint8Array(buffer);
  if (bytes.length === 0) throw new FileProblem(TEXT.empty);
  if (bytes.length > MAX_BODY_BYTES) throw new FileProblem(TEXT.split);
  if (bytes.length >= 2 && ((bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0xfe && bytes[1] === 0xff))) throw new FileProblem(TEXT.utf16);
  if (bytes.includes(0)) throw new FileProblem(TEXT.binary);
  try {
    return { text: new TextDecoder("utf-8", { fatal: true }).decode(bytes), encoding: "utf-8" };
  } catch (e) {
    return { text: new TextDecoder("windows-1252").decode(bytes), encoding: "windows-1252" };
  }
}

/** The shift in whole minutes: {minutes} or {message}. An empty field is no shift. */
export function offsetMinutes(text, unit) {
  const t = String(text ?? "").trim();
  if (t === "") return { minutes: 0 };
  if (!/^[+-]?\d{1,5}$/.test(t)) return { message: TEXT.offsetBad };
  const minutes = Number(t) * (unit === "hours" ? 60 : 1);
  if (!Number.isSafeInteger(minutes) || Math.abs(minutes) > MAX_OFFSET_MIN) return { message: TEXT.offsetBad };
  return { minutes: minutes === 0 ? 0 : minutes };
}

const toColumn = (v) => (Number.isInteger(v) && v >= 1 ? v : null);

/** The mapping the page edits, from the server's suggestion: { layout, columns: {question id: column}, survey_column, question_column, answer_column, skipped_column, time_column, time_format, participant_column, decimal }. */
export function modelFrom(suggested, definition) {
  const s = suggested && typeof suggested === "object" ? suggested : {};
  const known = new Set(((definition && definition.questions) || []).map((q) => q.id));
  const columns = {};
  if (s.columns && typeof s.columns === "object") for (const [qid, n] of Object.entries(s.columns)) if (known.has(qid) && toColumn(n)) columns[qid] = n;
  return {
    layout: s.layout === "long" ? "long" : "wide",
    columns,
    survey_column: toColumn(s.survey_column), question_column: toColumn(s.question_column), answer_column: toColumn(s.answer_column), skipped_column: toColumn(s.skipped_column),
    time_column: toColumn(s.time_column),
    time_format: TIME_FORMATS.includes(s.time_format) ? s.time_format : "auto",
    participant_column: toColumn(s.participant_column),
    decimal: DECIMALS.includes(s.decimal) ? s.decimal : "auto",
  };
}

/** The mapping as the server reads it: only the keys of the layout. */
export function wireMapping(model) {
  const common = { time_column: model.time_column, time_format: model.time_format, participant_column: model.participant_column, decimal: model.decimal };
  if (model.layout === "long") {
    return { layout: "long", survey_column: model.survey_column, question_column: model.question_column, answer_column: model.answer_column, skipped_column: model.skipped_column, ...common };
  }
  const columns = {};
  for (const [qid, n] of Object.entries(model.columns)) if (toColumn(n)) columns[qid] = n;
  return { layout: "wide", columns, ...common };
}

/** A plain sentence for a choice of columns that cannot work (the server checks again), or "" when it can. */
export function modelProblem(model, definition) {
  const used = [];
  if (model.layout === "long") {
    if (!model.question_column || !model.answer_column) return TEXT.noQuestionOrAnswer;
    used.push(model.survey_column, model.question_column, model.answer_column, model.skipped_column);
  } else {
    const chosen = Object.entries(model.columns).filter(([, n]) => toColumn(n));
    if (!chosen.length) return TEXT.noAnswerColumn;
    used.push(...chosen.map(([, n]) => n));
    const asked = new Map(((definition && definition.questions) || []).map((q) => [q.id, q.when]));
    if (!model.time_column && chosen.some(([qid]) => asked.get(qid) === "at")) return TEXT.needTime;
  }
  used.push(model.time_column, model.participant_column);
  const given = used.filter((n) => toColumn(n));
  if (new Set(given).size !== given.length) return TEXT.duplicateColumn;
  return "";
}

/** The body of a preview or a commit. `rows` stays null unless the person changed a tick (the server then chooses the rows). */
export function wireBody({ survey, text, model, offsetMin = 0, rows = null, replaceBatch = [], overwrite = false, revision, asCommit = false }) {
  const body = { survey, file: text, mapping: model ? wireMapping(model) : null, offset_min: offsetMin, rows, replace_batch: [...replaceBatch], overwrite: !!overwrite };
  if (asCommit) body.revision = Number.isInteger(revision) ? revision : null;
  return body;
}

const int = (v) => (Number.isInteger(v) && v >= 0 ? v : 0);
const sentence = (v) => (typeof v === "string" ? v : "");

/** The answer of a preview in a fixed shape (missing parts become empty), or throws when it is not an answer of a preview at all. */
export function readPreview(raw) {
  if (!raw || typeof raw !== "object" || !Array.isArray(raw.columns)) throw new FileProblem(TEXT.unknownColumns);
  const counts = raw.counts && typeof raw.counts === "object" ? raw.counts : {};
  return {
    encoding: sentence(raw.encoding),
    rowsInFile: int(raw.rows_in_file),
    columns: raw.columns.filter((c) => c && Number.isInteger(c.n) && c.n >= 1).map((c) => ({ n: c.n, name: sentence(c.name), filled: int(c.filled), kind: sentence(c.kind) })),
    suggested: raw.suggested && typeof raw.suggested === "object" ? raw.suggested : null,
    mapped: !!raw.mapping && typeof raw.mapping === "object",
    batch: sentence(raw.batch),
    revision: Number.isInteger(raw.revision) && raw.revision >= 0 ? raw.revision : null,
    matchingAvailable: raw.matching_available !== false,
    rows: (Array.isArray(raw.rows) ? raw.rows : []).filter((r) => r && Number.isInteger(r.row)).map((r) => ({
      row: r.row, state: sentence(r.state), reason: sentence(r.reason), match: ["yes", "no", "unknown"].includes(r.match) ? r.match : null, selected: !!r.selected,
      t_ms: Number.isFinite(r.t_ms) ? r.t_ms : null, answers: Array.isArray(r.answers) ? r.answers.filter((a) => a && typeof a.q === "string") : [],
    })),
    rowsMore: int(raw.rows_more),
    errors: (Array.isArray(raw.errors) ? raw.errors : []).filter((e) => e && typeof e.message === "string").map((e) => ({ row: e.row, column: e.column, code: sentence(e.code), message: e.message })),
    errorsTotal: int(raw.errors_total),
    counts: {
      rowsInFile: int(counts.rows_in_file), rowsReady: int(counts.rows_ready), rowsError: int(counts.rows_error), rows: int(counts.rows), answers: int(counts.answers),
      duplicates: int(counts.duplicates), conflicts: int(counts.conflicts), removed: int(counts.removed),
    },
    conflicts: Array.isArray(raw.conflicts) ? raw.conflicts : [],
    earlier: (Array.isArray(raw.earlier_imports) ? raw.earlier_imports : []).filter((e) => e && typeof e.batch === "string").map((e) => ({ batch: e.batch, answers: int(e.answers), sameFile: !!e.same_file })),
    notes: (Array.isArray(raw.notes) ? raw.notes : []).filter((n) => typeof n === "string"),
    canCommit: raw.can_commit === true,
    refusal: raw.refusal && typeof raw.refusal === "object" && typeof raw.refusal.message === "string" ? { code: sentence(raw.refusal.code), message: raw.refusal.message } : null,
  };
}

/** The counts of a preview as a sentence for people. */
export function countsText(c) {
  const parts = [`The file has ${c.rowsInFile} row${c.rowsInFile === 1 ? "" : "s"}; ${c.rowsReady} can be imported`];
  if (c.rowsError) parts.push(`${c.rowsError} ${c.rowsError === 1 ? "has a problem and is" : "have a problem and are"} left out`);
  const tail = [`this import adds ${c.answers} answer${c.answers === 1 ? "" : "s"}`];
  if (c.duplicates) tail.push(`${c.duplicates} ${c.duplicates === 1 ? "is" : "are"} in the recording already`);
  if (c.removed) tail.push(`${c.removed} from an earlier import ${c.removed === 1 ? "is" : "are"} replaced`);
  if (c.conflicts) tail.push(`${c.conflicts} ${c.conflicts === 1 ? "clashes" : "clash"} with an answer that is saved already`);
  return `${parts.join("; ")}. ${tail[0][0].toUpperCase()}${tail[0].slice(1)}${tail.length > 1 ? `; ${tail.slice(1).join("; ")}` : ""}.`;
}

/** One answer of a previewed row as text: "air_now: 2", "rest_stop: yes", "comments: a long text ...". */
export function answerText(a) {
  if (a.skipped) return `${a.q}: skipped`;
  let v = a.v;
  if (typeof v === "boolean") v = v ? "yes" : "no";
  else if (Array.isArray(v)) v = v.join("; ");
  else if (typeof v === "string" && v.length > 60) v = `${v.slice(0, 60)} ...`;
  return `${a.q}: ${v}`;
}

// ---------------------------------------------------------------- the wizard

/**
 * Builds the wizard inside `host`. See the top of the file for `env`. Every request that fails is caught and shown in plain words; nothing is thrown out of here.
 * -> { destroy(), reset(), state() }  (state() is read only, for the self-test)
 */
export function mountImport(host, env) {
  const uid = `svi-${Math.random().toString(36).slice(2, 8)}`;
  let destroyed = false;
  let serial = 0;                                  // the latest request wins: an older answer is thrown away
  let counter = 0;
  const s = {
    text: "", encoding: "", fileEncoding: "", columns: [], model: null, definition: null, surveyId: "", preview: null, stale: false, busy: "", reading: false,
    chosen: new Set(), ticksEdited: false, replace: new Set(), overwrite: false, offsetText: "", offsetUnit: "minutes", message: "", messageKind: "idle", problem: "", done: "",
  };

  const root = el("div", "sv-import");
  const lead = el("p", "sv-hint", TEXT.lead);
  const names = el("p", "sv-hint", TEXT.participants);
  const status = el("p", "sv-status sv-import-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  status.dataset.state = "idle";
  const fileId = `${uid}-file`;
  const fileRow = el("div", "sv-field");
  const fileLabel = el("label", "", TEXT.chooseFile);
  fileLabel.htmlFor = fileId;
  const file = el("input", "sv-input");
  file.type = "file";
  file.id = fileId;
  file.accept = ".csv,.txt,text/csv,text/plain";
  fileRow.append(fileLabel, file);
  const mapBox = el("div", "sv-fields");
  mapBox.hidden = true;
  const resultBox = el("div", "sv-import-result sv-fields");
  resultBox.hidden = true;
  root.append(lead, names, status, fileRow, mapBox, resultBox);
  host.append(root);

  const sayStatus = (state, text) => {
    s.messageKind = state;
    s.message = text;
    status.dataset.state = state;
    status.textContent = text;
  };

  /** What went wrong, in the server's own sentence when there is one. */
  const plain = (e) => (e && typeof e.message === "string" && e.message ? e.message : TEXT.unreadable);

  function current() {
    const c = env.survey();
    return c && c.definition && typeof c.id === "string" ? c : null;
  }

  // ---- the mapping form
  function field(label, control, hint) {
    const box = el("div", "sv-field");
    const id = `${uid}-f${++counter}`;
    const l = el("label", "", label);
    l.htmlFor = id;
    control.id = id;
    box.append(l, control);
    if (hint) {
      const h = el("span", "sv-hint", hint);
      h.id = `${id}-hint`;
      control.setAttribute("aria-describedby", h.id);
      box.append(h);
    }
    return box;
  }

  function columnSelect(value, none, onPick) {
    const sel = el("select", "sv-select");
    const first = el("option", "", none);
    first.value = "";
    sel.append(first);
    for (const c of s.columns) {
      const o = el("option", "", `${c.n}: ${c.name || `Column ${c.n}`}`);
      o.value = String(c.n);
      sel.append(o);
    }
    sel.value = value ? String(value) : "";
    sel.addEventListener("change", () => { onPick(sel.value === "" ? null : Number(sel.value)); markStale(); });
    return sel;
  }

  function simpleSelect(options, value, onPick) {
    const sel = el("select", "sv-select");
    for (const [v, t] of options) {
      const o = el("option", "", t);
      o.value = v;
      sel.append(o);
    }
    sel.value = value;
    sel.addEventListener("change", () => { onPick(sel.value); markStale(); });
    return sel;
  }

  function buildMap() {
    mapBox.textContent = "";
    if (!s.model || !s.columns.length) { mapBox.hidden = true; return; }
    const def = s.definition;
    const m = s.model;
    const fs = el("fieldset", "sv-fieldset");
    fs.append(el("legend", "sv-legend", TEXT.layoutLegend));
    for (const [value, text] of [["wide", TEXT.wide], ["long", TEXT.long]]) {
      const l = el("label", "sv-choice");
      const r = el("input");
      r.type = "radio";
      r.name = `${uid}-layout`;
      r.value = value;
      r.checked = m.layout === value;
      r.addEventListener("change", () => { if (r.checked) { m.layout = value; buildMap(); markStale(); } });
      l.append(r, el("span", "", text));
      fs.append(l);
    }
    mapBox.append(fs);
    if (m.layout === "long") {
      mapBox.append(field(TEXT.surveyColumn, columnSelect(m.survey_column, TEXT.noneChosen, (n) => { m.survey_column = n; })));
      mapBox.append(field(TEXT.questionIdColumn, columnSelect(m.question_column, TEXT.noneChosen, (n) => { m.question_column = n; })));
      mapBox.append(field(TEXT.answerColumn, columnSelect(m.answer_column, TEXT.noneChosen, (n) => { m.answer_column = n; })));
      mapBox.append(field(TEXT.skippedColumn, columnSelect(m.skipped_column, TEXT.noneChosen, (n) => { m.skipped_column = n; })));
    } else {
      for (const q of (def && def.questions) || []) {
        const sel = columnSelect(m.columns[q.id], TEXT.notInFile, (n) => { if (n) m.columns[q.id] = n; else delete m.columns[q.id]; });
        sel.setAttribute("aria-label", `${TEXT.questionColumn}: ${q.text}`);
        const box = el("div", "sv-field");
        box.append(el("span", "sv-field-label", q.text), sel);
        mapBox.append(box);
      }
    }
    mapBox.append(field(TEXT.timeColumn, columnSelect(m.time_column, TEXT.noneChosen, (n) => { m.time_column = n; }), TEXT.timeHint));
    mapBox.append(field(TEXT.timeFormat, simpleSelect(TIME_FORMATS.map((f) => [f, TEXT.formats[f]]), m.time_format, (v) => { m.time_format = v; syncOffset(); })));
    mapBox.append(field(TEXT.participantColumn, columnSelect(m.participant_column, TEXT.allRows, (n) => { m.participant_column = n; })));
    mapBox.append(field(TEXT.decimal, simpleSelect(DECIMALS.map((d) => [d, TEXT.decimals[d]]), m.decimal, (v) => { m.decimal = v; })));
    // the shift of the times
    const shift = el("div", "sv-field");
    const offId = `${uid}-offset`;
    const offLabel = el("label", "", TEXT.offset);
    offLabel.htmlFor = offId;
    offsetInput = el("input", "sv-input");
    offsetInput.id = offId;
    offsetInput.type = "text";
    offsetInput.inputMode = "numeric";
    offsetInput.value = s.offsetText;
    offsetInput.setAttribute("aria-describedby", `${offId}-hint`);
    offsetInput.addEventListener("input", () => { s.offsetText = offsetInput.value; markStale(); });
    offsetUnit = simpleSelect(Object.entries(TEXT.offsetUnits), s.offsetUnit, (v) => { s.offsetUnit = v; });
    offsetUnit.setAttribute("aria-label", "Unit of the shift");
    const offHint = el("span", "sv-hint", TEXT.offsetHint);
    offHint.id = `${offId}-hint`;
    shift.append(offLabel, offsetInput, offsetUnit, offHint);
    mapBox.append(shift);
    mapError = el("p", "sv-error");
    mapError.setAttribute("role", "alert");
    mapError.hidden = true;
    const actions = el("div", "sv-actions");
    showButton = el("button", "sv-btn sv-primary", TEXT.show);
    showButton.type = "button";
    showButton.addEventListener("click", () => { runPreview(true); });
    actions.append(showButton);
    mapBox.append(mapError, actions);
    mapBox.hidden = false;
    syncOffset();
  }
  let offsetInput = null, offsetUnit = null, mapError = null, showButton = null;

  function syncOffset() {
    if (!offsetInput || !s.model) return;
    const video = s.model.time_format === "video_s";
    offsetInput.disabled = video;
    offsetUnit.disabled = video;
    if (video) { s.offsetText = ""; offsetInput.value = ""; }
  }

  function showMapError(text) {
    if (!mapError) return;
    mapError.textContent = text;
    mapError.hidden = !text;
  }

  function markStale() {
    if (!s.preview || !s.preview.mapped) return;
    s.stale = true;
    renderResult();
  }

  // ---- the result
  function renderResult() {
    resultBox.textContent = "";
    const p = s.preview;
    if (!p || !p.mapped) { resultBox.hidden = true; return; }
    resultBox.hidden = false;
    if (s.stale) resultBox.append(el("p", "sv-stale", TEXT.stale));
    resultBox.dataset.stale = s.stale ? "true" : "false";
    resultBox.append(el("p", "sv-counts", countsText(p.counts)));
    if (p.refusal) {
      const r = el("p", "sv-refusal", `${TEXT.refusalTitle} ${p.refusal.message}`);
      r.setAttribute("role", "alert");
      resultBox.append(r);
    }
    if (!p.matchingAvailable && s.model && s.model.participant_column) resultBox.append(el("p", "sv-note", TEXT.noMatching));
    if (p.notes.length) {
      const ul = el("ul", "sv-lines");
      for (const n of p.notes) ul.append(el("li", "", n));
      resultBox.append(ul);
    }
    if (p.errors.length) {
      resultBox.append(el("h4", "sv-subtitle", TEXT.problemsTitle));
      const ul = el("ul", "sv-lines sv-import-errors");
      for (const e of p.errors) ul.append(el("li", "", e.message));
      resultBox.append(ul);
      if (p.errorsTotal > p.errors.length) resultBox.append(el("p", "sv-hint", TEXT.problemsMore(p.errorsTotal - p.errors.length)));
    }
    // earlier imports: the person decides whether a new import replaces them
    if (p.earlier.length) {
      const fs = el("fieldset", "sv-fieldset");
      fs.append(el("legend", "sv-legend", TEXT.earlierLegend));
      for (const e of p.earlier) {
        const l = el("label", "sv-choice");
        const c = el("input");
        c.type = "checkbox";
        c.value = e.batch;
        c.checked = s.replace.has(e.batch);
        c.addEventListener("change", () => { if (c.checked) s.replace.add(e.batch); else s.replace.delete(e.batch); markStale(); });
        l.append(c, el("span", "", TEXT.replaceEarlier(e.answers, e.sameFile)));
        fs.append(l);
      }
      resultBox.append(fs);
    }
    if (p.conflicts.length || p.counts.conflicts) {
      const l = el("label", "sv-choice");
      const c = el("input");
      c.type = "checkbox";
      c.checked = s.overwrite;
      c.addEventListener("change", () => { s.overwrite = c.checked; markStale(); });
      l.append(c, el("span", "", TEXT.overwrite));
      resultBox.append(l);
    }
    // the rows (a tick is offered only when every row could be listed)
    if (p.rows.length) {
      resultBox.append(el("h4", "sv-subtitle", TEXT.rowsTitle));
      const tickable = p.rowsMore === 0;
      resultBox.append(el("p", "sv-hint", tickable ? TEXT.rowsHint : TEXT.rowsMore));
      const wrap = el("div", "sv-scroll");
      wrap.tabIndex = 0;
      wrap.setAttribute("role", "region");
      wrap.setAttribute("aria-label", TEXT.rowsTitle);
      const table = el("table", "sv-table");
      const head = el("tr");
      for (const h of ["Import", "Row", "Participant", "State", "Time", "Answers"]) { const th = el("th", "", h); th.scope = "col"; head.append(th); }
      const thead = el("thead");
      thead.append(head);
      const tbody = el("tbody");
      for (const r of p.rows) {
        const tr = el("tr");
        const tick = el("td");
        const box = el("input");
        box.type = "checkbox";
        box.checked = s.chosen.has(r.row);
        box.disabled = !tickable || r.state !== "ready";
        box.setAttribute("aria-label", `${TEXT.tickWord}: row ${r.row}`);
        box.addEventListener("change", () => { if (box.checked) s.chosen.add(r.row); else s.chosen.delete(r.row); s.ticksEdited = true; markStale(); });
        tick.append(box);
        const state = r.state === "ready" ? "Ready" : r.state === "error" ? "Problem" : (KNOWN_REASONS[r.reason] || "Left out");
        tr.append(tick, el("td", "", String(r.row)), el("td", "", r.match ? TEXT.matchWords[r.match] : ""), el("td", "", state),
          el("td", "", r.t_ms === null || !env.fmt ? "" : env.fmt.video(r.t_ms)), el("td", "", r.answers.map(answerText).join("; ")));
        tbody.append(tr);
      }
      table.append(thead, tbody);
      wrap.append(table);
      resultBox.append(wrap);
    }
    const actions = el("div", "sv-actions");
    const go = el("button", "sv-btn sv-primary", TEXT.doImport(p.counts.answers));
    go.type = "button";
    go.disabled = !p.canCommit || s.stale || !!s.busy;
    go.addEventListener("click", () => { runCommit(); });
    const again = el("button", "sv-btn", TEXT.startAgain);
    again.type = "button";
    again.addEventListener("click", () => { reset(); file.focus(); });
    actions.append(go, again);
    resultBox.append(actions);
  }

  // ---- requests
  function currentOffset() {
    const o = offsetMinutes(s.offsetText, s.offsetUnit);
    if ("message" in o) return o;
    if (o.minutes !== 0 && s.model && s.model.time_format === "video_s") return { message: TEXT.offsetNotForVideo };
    return o;
  }

  function busy(kind) {
    s.busy = kind;
    if (showButton) showButton.disabled = !!kind;
    file.disabled = !!kind;
  }

  async function ask(path, body, kind, working) {
    if (tooBig(body)) { sayStatus("error", TEXT.split); return null; }          // nothing is sent
    const mine = ++serial;
    busy(kind);
    sayStatus("loading", working);
    try {
      const raw = await env.api.postJson(path, body);
      if (destroyed || mine !== serial) return null;
      return { raw };
    } catch (e) {
      if (destroyed || mine !== serial) return null;
      return { error: e };
    } finally {
      if (!destroyed && mine === serial) busy("");
    }
  }

  async function runPreview(withMapping) {
    const c = current();
    if (!c) { sayStatus("error", TEXT.noQuestionnaire); return; }
    s.definition = c.definition;
    s.surveyId = c.id;
    let offsetMin = 0;
    if (withMapping) {
      const problem = modelProblem(s.model, c.definition);
      if (problem) { showMapError(problem); return; }
      const o = currentOffset();
      if ("message" in o) { showMapError(o.message); return; }
      showMapError("");
      offsetMin = o.minutes;
    }
    const body = wireBody({
      survey: c.id, text: s.text, model: withMapping ? s.model : null, offsetMin, rows: withMapping && s.ticksEdited ? [...s.chosen].sort((a, b) => a - b) : null,
      replaceBatch: [...s.replace], overwrite: s.overwrite,
    });
    const got = await ask(env.paths.preview, body, "preview", withMapping ? TEXT.working : TEXT.asking);
    if (!got) return;
    if (got.error) { sayStatus("error", plain(got.error)); return; }
    let p;
    try { p = readPreview(got.raw); } catch (e) { sayStatus("error", plain(e)); return; }
    s.preview = p;
    s.stale = false;
    if (!withMapping) {
      s.columns = p.columns;
      s.model = modelFrom(p.suggested, c.definition);
      s.chosen = new Set();
      s.ticksEdited = false;
      s.replace = new Set();
      s.overwrite = false;
      s.encoding = s.fileEncoding || p.encoding;                    // the page decoded the file and sends text, so the server only knows "text": the page knows which it was
      buildMap();
      sayStatus("idle", `The file has ${p.rowsInFile} row${p.rowsInFile === 1 ? "" : "s"} and ${p.columns.length} column${p.columns.length === 1 ? "" : "s"}${s.encoding ? `; it was read as ${s.encoding === "windows-1252" ? "Windows-1252 text" : "UTF-8 text"}` : ""}. Check the choice of columns, then press "${TEXT.show}".`);
      renderResult();
      // the suggestion is shown at once: the person sees what it would do without a second press
      if (s.model && !modelProblem(s.model, c.definition)) await runPreview(true);
      return;
    }
    if (!s.ticksEdited) s.chosen = new Set(p.rows.filter((r) => r.selected && r.state === "ready").map((r) => r.row));
    renderResult();
    sayStatus(p.canCommit ? "idle" : "error", p.canCommit ? `Ready: ${p.counts.answers} answer${p.counts.answers === 1 ? "" : "s"} would be imported.` : (p.refusal ? p.refusal.message : "Nothing can be imported with these choices yet."));
  }

  async function runCommit() {
    const c = current();
    if (!c || !s.preview || !s.preview.canCommit || s.stale || s.busy) return;
    const o = currentOffset();
    if ("message" in o) { showMapError(o.message); return; }
    const body = wireBody({
      survey: c.id, text: s.text, model: s.model, offsetMin: o.minutes, rows: s.ticksEdited ? [...s.chosen].sort((a, b) => a - b) : null,
      replaceBatch: [...s.replace], overwrite: s.overwrite, revision: s.preview.revision !== null ? s.preview.revision : env.revision(), asCommit: true,
    });
    const got = await ask(env.paths.commit, body, "commit", TEXT.importing);
    if (!got) return;
    if (got.error) {
      const e = got.error;
      if (e && e.status === 409 && (!e.body || !e.body.code || e.body.code === "revision" || e.body.code === "conflict")) {
        sayStatus("conflict", TEXT.conflict);
        s.stale = true;
        renderResult();
        try { await env.onConflict(); } catch (err) { /* the tab says what went wrong */ }
        return;
      }
      sayStatus("error", plain(e));
      renderResult();
      return;
    }
    const info = got.raw && typeof got.raw === "object" && got.raw.imported && typeof got.raw.imported === "object" ? got.raw.imported : (got.raw || {});
    const counts = info.counts && typeof info.counts === "object" ? info.counts : {};
    const added = int(counts.answers), removed = int(counts.removed);
    try { await env.afterImport(got.raw); } catch (err) { /* the tab says what went wrong */ }
    if (destroyed) return;
    reset();
    s.done = TEXT.imported(added, removed);
    sayStatus("saved", s.done);
    env.say("info", s.done);
  }

  async function onFile() {
    const f = file.files && file.files[0];
    if (!f) return;
    const c = current();
    if (!c) { sayStatus("error", TEXT.noQuestionnaire); return; }
    s.reading = true;
    s.done = "";
    sayStatus("loading", TEXT.reading);
    if (f.size > MAX_BODY_BYTES) { s.reading = false; sayStatus("error", TEXT.split); file.value = ""; return; }
    let decoded;
    try {
      decoded = decodeFile(await f.arrayBuffer());
    } catch (e) {
      s.reading = false;
      if (destroyed) return;
      sayStatus("error", e instanceof FileProblem ? e.message : TEXT.unreadable);
      file.value = "";
      return;
    }
    s.reading = false;
    if (destroyed) return;
    s.text = decoded.text;
    s.fileEncoding = decoded.encoding;
    s.preview = null;
    s.columns = [];
    s.model = null;
    s.definition = c.definition;
    s.ticksEdited = false;
    buildMap();
    renderResult();
    await runPreview(false);
    if (!s.columns.length) { s.text = ""; file.value = ""; }
  }
  file.addEventListener("change", () => { onFile().catch(() => { sayStatus("error", TEXT.unreadable); }); });

  function reset() {
    serial += 1;                                   // an answer that is still on its way is not wanted any more
    s.text = ""; s.encoding = ""; s.fileEncoding = ""; s.columns = []; s.model = null; s.preview = null; s.stale = false; s.chosen = new Set(); s.ticksEdited = false;
    s.replace = new Set(); s.overwrite = false; s.offsetText = ""; s.offsetUnit = "minutes"; s.definition = null;
    busy("");
    file.value = "";
    mapBox.textContent = "";
    mapBox.hidden = true;
    resultBox.textContent = "";
    resultBox.hidden = true;
    offsetInput = offsetUnit = mapError = showButton = null;
    sayStatus("idle", "");
  }

  sayStatus("idle", "");
  return {
    destroy() { destroyed = true; serial += 1; root.remove(); },
    reset,
    /** For the self-test: what the wizard holds, read only. */
    state() {
      return {
        busy: s.busy, stale: s.stale, hasFile: s.text !== "", columns: s.columns.length, layout: s.model ? s.model.layout : null, mapping: s.model ? wireMapping(s.model) : null,
        canCommit: !!(s.preview && s.preview.canCommit && !s.stale), chosen: [...s.chosen], ticksEdited: s.ticksEdited, replace: [...s.replace], overwrite: s.overwrite,
        status: s.message, statusKind: s.messageKind, offsetText: s.offsetText, offsetUnit: s.offsetUnit, done: s.done, encoding: s.encoding,
      };
    },
  };
}
