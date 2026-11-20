// The "Statistics" tab of the analysis drawer (docs/FEATURES_SPEC.md, Statistics): three stacked sections.
//   1. This walk      the spread of every signal in a stretch of this walk (n, missing, covers, mean, SD, median, quartiles, lowest, highest) and the eye and route numbers.
//   2. Compare walks  two groups of walks, or walks in pairs. THE WALK IS THE UNIT: each walk gives one number per measure; nothing is pooled across walks here.
//                     The page only sends the choice and shows the answer; every number, interval, floor and p-value is made by the server (gazewake/stats.py).
//   3. Download       tables for R, SPSS and Excel (long, wide, codebook, zip) for this walk, and for all walks after a progress pass that opens the recordings.
//
//   mount(host, ctx, options = {}) -> { resize(), destroy(), onShow(), onHide(), state() }
//
// WHAT THE PAGE NEVER DOES
//   * No statistics of its own: no mean, no interval, no ranking of the measures or the walks by size or p-value, no colour that says "better" or "worse".
//   * A p-value, its adjusted form and the floor are shown ONLY as the texts the server wrote (p_text, p_adjusted_text, floor_text), never reformatted (a p written
//     with more digits than the floor could read below it), and ONLY when the tier of that measure is "exploratory_p". A p that comes with any other tier is not shown.
//   * No verdict words: it never says "significant", never calls an effect size small, medium or large, never says that something proves something, and offers no
//     test of normality. The tests (selftest/statistics_cases.js) scan everything the tab shows.
//
// THE SERVER (gazewake/api_stats.py and gazewake/api_stats_compare.py; their module texts are the truth, and the functions below that read an answer are the ONE place to
// change when they change):
//   GET  api/library                      [{rid, label, has_db}]   (the walks of a comparison are named by rid, 16 hex characters)
//   GET  api/rec/<rid>/stats[?t0=&t1=]    { window: {t0_ms, t1_ms, duration_s}, signals: [{id, label, unit, group, n, missing, coverage, mean, sd, median, q1, q3, min, max, ...}],
//                                           numbers: [{name, label, unit, group, value}], areas: [...], segments: {max, total, shown, left_out, rows}, notes: [text],
//                                           how: {eye, route, signals, spread}, limits: {max_segments} }
//   GET  api/stats/variables              { variables: [{name, label, unit, group, poolable, pooling}], limits: {max_walks, max_variables, ...}, p_values: {on, ...},
//                                           intervals: {cross_checked, sentence}, sentences: {unit, variance, independence, many_measures, pairs, groups}, files: [{id, name, text}] }
//   GET  api/stats/labels                 { labels: [{label, walks, stretches}], walks_checked, walks_unavailable, walks_left_out, note }
//   GET  api/rec/<rid>/export/<file>?style=csv|excel_de[&without_names=1]       file = tidy_long.csv | walks_wide.csv | codebook.csv | bundle.zip   (this walk)
//   GET  api/stats/<file>?style=...[&without_names=1][&a=<rid,...>&b=<rid,...>]  the same for all walks (at most 40: with more recordings the server refuses and the walks have to be
//                                         chosen), or only the walks of group A and B (pairs: the first and the second walk of each pair)
//   GET  api/rec/<rid>/session            only to open the recording (the progress pass before the all-walks files)
//   POST api/stats/compare                body  { design: "groups", groups: [[rid, ...], [rid, ...]], variables: [name | "signal:<track id>", ...], stretch: null | {label}, style }
//                                               | { design: "paired", pairs: [[ridA, ridB], ...],      variables: [...],                              stretch: null | {label}, style }
//                                         answer { design, walks: [{slot, pair, label, participant, stretches, notes}],
//                                                  variables: [{variable, label, unit, poolable, status: "ok"|"refused"|"failed", message, values: [one per walk],
//                                                               comparison: the dictionary of stats.compare_groups / compare_pairs (tier, a, b, n_a, n_b | n, left_out_a, left_out_b | left_out,
//                                                               difference{value, ci, conf}, effect{kind, d, g, d_ci, g_ci}, floor_text, p_text, p_adjusted_text, notes[tier sentence first])}],
//                                                  holm, p_values, intervals: {cross_checked, sentence}, notes: [text], warnings: [{code, text}] }
//                                         a refusal is 400 { error, code } with a plain sentence, shown word for word.
import { prefs } from "./api.js";
import { NO_DATA, appendStylesheet, createPicker, createRequester, el, formatNumber, formatPercent, isStaleError, plainError, windowText } from "./segments.js";
import { unitLabel } from "./units.js";

export const FEATURE = "stats";
export const MAX_WALKS = 40;
export const MAX_VARIABLES = 12;
export const P_LABEL = "p (exploratory)";
export const TIERS = ["values_only", "size_only", "exploratory_p"];
export const STYLE_KEY = "stats.style";
export const SIGNAL_PREFIX = "signal:";
export const PHYSIO_FEATURE = "physio";

// What a unit or a title can say about a signal, as far as the page needs to know it. This is the rule of gazewake/physio.py and gazewake/api_physio.py for what they list (the
// same words; tests/test_physio.py runs this file against a hand-written table and against the rule of physio.py), with one deliberate narrowing: a column in seconds or
// milliseconds is worth asking about only when its TITLE also looks like beat intervals (IBI, RR, NN, interval, beat ...); the server would list any such column that behaves like
// beat intervals, but a column called "latency [ms]" or "elapsed [s]" is nothing to ask for, and the section must not ask the server anything when its input does not exist.
// Skin conductance: the unit is microsiemens (capital S: "us" is microseconds), or the title says skin conductance and the unit is not seconds, milliseconds or a heart rate.
// A column of heart rate or temperature alone never asks.
const PHYSIO_SIEMENS = new Set(["microsiemens", "microsiemen", "usiemens", "usiemen"]);
const PHYSIO_SECONDS = new Set(["s", "sec", "secs", "second", "seconds"]);
const PHYSIO_MILLIS = new Set(["ms", "msec", "msecs", "millisecond", "milliseconds"]);
const PHYSIO_RATES = new Set(["hr", "/min", "1/min", "beats/min", "beats/minute", "perminute"]);
const PHYSIO_TITLE = /\b(?:eda|gsr|electrodermal|conductance|scl|scr)\b/;
const PHYSIO_BEAT_TITLE = /\b(?:ibi|ibis|nn|rr|interbeat|inter|beat|beats|interval|intervals)\b/;

/** "uS" | "s" | "ms" | "bpm" | "other" | "" for the unit of a signal, as physio.unit_kind says it (microsiemens needs the capital S or the word). */
export function physioUnitKind(unit) {
  const raw = String(unit ?? "").trim().replace(/[\u00b5\u03bc]/g, "u").replace(/\s+/g, "");
  const u = raw.toLowerCase();
  if (!u) return "";
  if (raw === "uS" || PHYSIO_SIEMENS.has(u)) return "uS";
  if (PHYSIO_SECONDS.has(u)) return "s";
  if (PHYSIO_MILLIS.has(u)) return "ms";
  if (u.includes("bpm") || PHYSIO_RATES.has(u)) return "bpm";
  return "other";
}

/** True when one signal of the session could be skin conductance or beat intervals (see above). */
export function physioCandidate(t) {
  if (!t || t.kind !== "line" || typeof t.source !== "string" || !t.source.startsWith("imported: ")) return false;
  const kind = physioUnitKind(t.unit);
  const title = String(t.label ?? "").toLowerCase().replace(/[^a-z0-9]+/g, " ");
  if (kind === "uS") return true;
  if (kind === "s" || kind === "ms") return PHYSIO_BEAT_TITLE.test(title);
  if (kind === "bpm") return false;
  return PHYSIO_TITLE.test(title);
}

/**
 * True when the section for skin conductance and beat intervals (statistics_physio.js) may be started: the server has the feature and the session holds an imported signal that is a
 * line (a column of a signals file) that physioCandidate accepts. Only then is that file even requested; otherwise the section is dormant: nothing in the page, no question to the
 * server, not even the file of the section.
 */
export function wantsPhysio(session) {
  if (!session || !Array.isArray(session.features) || !session.features.includes(PHYSIO_FEATURE)) return false;
  return asList(session.tracks).some(physioCandidate);
}
const STYLE_URL = new URL("../css/statistics.css", import.meta.url).href;

// ---------------------------------------------------------------- the words

/**
 * Sentences that the server (gazewake/stats.py) also writes, word for word: the standing statements of the tab. The server sends them again in api/stats/variables and in
 * every answer (those are shown when they are there); these are what the page says before it has heard, and a test of the program compares each one with the constant of
 * the same name in stats.py, so that a change on one side cannot go unnoticed.
 */
export const SERVER_SENTENCES = {
  INTERVALS_STATUS_SENTENCE: "Intervals are computed by GazeWake and not cross-checked against R.",
  UNIT_SENTENCE: "Every walk counts once: each walk gives one number, and the walks are compared with each other.",
  VARIANCE_SENTENCE: "For two groups the interval of the difference, the effect size and its interval assume that both groups vary equally (one pooled spread).",
  MANY_MEASURES_SENTENCE: "The more measures are compared, the more likely it is that one of them differs by chance. When several p-values are shown they are adjusted together (Holm); a measure picked after looking at many others is not covered by that.",
  INDEPENDENCE_SENTENCE: "Walks of the same person are not independent of each other. If a person appears more than once, there are fewer independent walks than the numbers above suggest.",
  PAIRS_MEANING_SENTENCE: "A positive difference is one where condition A is higher than condition B.",
  GROUPS_MEANING_SENTENCE: "A positive difference is one where group A is higher than group B.",
};

export const TEXT = {
  unavailable: "This GazeWake has no statistics tool, so there is nothing to show here. If you expected one, tell the person who set up GazeWake.",
  // ---- 1. this walk
  walkTitle: "This walk",
  walkLead: "How many values each signal has in the stretch you choose, and how they are spread. These numbers describe this one walk. They do not say how much walks differ from each other: the comparison below does that.",
  pickerTitle: "Stretch for the numbers",
  signalsTitle: "Signals",
  numbersTitle: "Eye and route numbers of the stretch",
  howTable: "Values is how many values there are. Missing is how many were empty and are left out. Covers is the share of the stretch covered by values, as in the Metrics tab (by time, not by the number of values). The spread (SD) divides by n - 1. "
    + "The quartiles (Q1 and Q3) are worked out the way R (type 7) and the Excel function QUARTILE.INC do it, so the three programs give the same numbers.",
  noRows: "This recording has no signals to describe in this stretch.",
  loading: "Computing ...",
  areasInFiles: "The long table also holds the numbers of your areas (Areas tab).",
  // ---- 2. compare walks
  compareTitle: "Compare walks",
  compareLead: "Compare the walks of two groups, or walks in pairs. Each walk gives one number for each measure, and the walks are what is compared: a walk counts once, however long it was. "
    + "Minutes and gaze points of different walks are not counted as if each were a walk of its own.",
  designLegend: "How are the walks grouped?",
  designGroups: "Two groups of walks",
  designGroupsHint: "Each walk goes into group A, into group B, or stays out.",
  designPairs: "Pairs of walks",
  designPairsHint: "Each pair has one walk for A and one for B, for example the same route walked twice.",
  stretchLegend: "Which part of each walk gives its number?",
  stretchWalk: "The whole walk",
  stretchWalkHint: "One number per measure for the walk, as the Metrics tab shows it when you choose no stretch.",
  stretchLabel: "Only the marks with one label",
  stretchLabelHint: "One number per measure from the marks of the walk that carry this label (for example every mark called shade). Capitals and extra spaces are ignored.",
  labelsLoad: "Look up the labels of your marks",
  labelsHint: "This opens every recording, one after the other. It is quicker after you have pressed \"Open all recordings first\" further down.",
  labelsLoading: "Looking up the labels ...",
  labelsNone: "None of the recordings has a mark with a label.",
  labelsFailed: "The labels of your marks could not be looked up. Try again; if it happens again, restart GazeWake.",
  labelPick: "Label of the marks",
  labelChoose: "Choose a label",
  walksTitle: "Which walks",
  noLibrary: "The list of recordings is empty, so there are no walks to compare.",
  libraryFailed: "The list of recordings could not be loaded, so walks cannot be chosen.",
  varsLegend: "Measures to compare",
  varsHint: "Choose the measures you planned to compare. The more measures you compare, the more likely it is that one of them differs by chance. "
    + "A measure that cannot be worked out from the stretches of a walk by one fixed rule (a median, a spread, the pupil, the gaze position, the top speed) is not compared here, whatever the stretch: its numbers are in the files at the bottom.",
  varsWait: "The list of measures appears when the numbers of this walk (above) have been worked out.",
  varsFailed: "The list of measures could not be loaded, so none can be chosen.",
  varsNone: "Choose none",
  notOffered: "not compared here (see the files)",
  independence: "GazeWake can tell that two walks come from the same person only when the recordings are in the study folder layout (a date folder, then P1, P2 and so on, then eyetracker). "
    + "For other folders it cannot know. Walks of one person are not independent of each other, so put each person in the comparison once if you can.",
  pairsVariance: "The interval and the effect size come from the differences between the two walks of each pair.",
  compare: "Compare",
  working: "Working out the comparison ... This opens every walk you chose, one after the other.",
  cancel: "Cancel",
  stopped: "Stopped. Press Compare to start again.",
  stale: "You changed your choices after these numbers were worked out. Press Compare to work them out again.",
  addPair: "Add a pair",
  clearWalks: "Clear the choices",
  resultsTitle: "Result of the comparison",
  warningsTitle: "Check this before you read the numbers",
  methodTitle: "How the comparison was made",
  notesTitle: "Notes for all measures",
  walkNotesTitle: "Notes about single walks",
  readTitle: "How to read these numbers",
  read: [
    "An interval is the range of differences that fits the numbers of these walks. A wide interval means that these walks say little about the difference.",
    "The effect size (Hedges' g) is the difference measured in units of the spread of the walks. GazeWake gives it as a number and leaves it to you to judge.",
    "A difference between walks may come from the weather, the route, the time of day or the people, not only from what you compare. These numbers do not show why walks differ.",
  ],
  pInconsistent: "GazeWake did not show a p-value for this measure because its numbers did not fit together.",
  noAnswerShape: "GazeWake answered in a form this page does not know. Make sure GazeWake and this page come from the same version.",
  computeFailed: "GazeWake could not work out the comparison. Try again; if it happens again, restart GazeWake.",
  computeNoAnswer: "GazeWake did not answer while it was working out the comparison. Check that the GazeWake window is still open, then press Compare again.",
  // ---- 3. download
  downloadTitle: "Download for R, SPSS and Excel",
  downloadLead: "Tables with the numbers of the walks, to open in R, SPSS or Excel. A missing value is an empty cell.",
  styleLegend: "File style",
  styleCsv: "Comma and decimal point (R, SPSS and most programs)",
  styleDe: "Semicolon and decimal comma (Excel with German or Austrian settings)",
  withoutNames: "Leave out the names of the walks and the clock times",
  withoutNamesHint: "Text you typed in your marks (and on your areas) and the column titles of imported signal files stay in the files. Look at them before you share a file.",
  contents: "The files can hold the label of each walk, clock times, the text of your marks and the file names of imported signal files (the names are left out when you leave out the names of the walks). They hold no paths or ids of the recordings.",
  excelLimit: "Excel opens at most 1,048,576 rows and 16,384 columns of one sheet and drops the rest of a bigger file; use R or SPSS for a bigger one. The README in the zip file says when a file has more rows or columns than Excel can open.",
  where: "The files are saved by your browser, in its download folder. They describe real walks: move them to your protected project folder and delete the downloads.",
  thisWalkTitle: "This walk",
  thisWalkLead: "Every stretch of this walk (the walk, the whole recording and each of your marks), not only the stretch chosen above.",
  allTitle: "All walks in the list",
  onlyChosen: "Only the walks chosen in the comparison above, with their group in a column",
  onlyChosenNeed: "Put at least one walk into each group above to use this.",
  onlyChosenNeedPairs: "Choose at least one complete pair above to use this. The first walk of each pair goes into group A of the files, the second into group B.",
  openAll: "Open all recordings first",
  openLead: "GazeWake first has to open each recording, one after the other. Then the buttons for all walks work.",
  making: "Making the file ... This can take a minute or more for many walks.",
  saved: "The file was handed to your browser. Look in its download folder.",
  downloadFailed: "GazeWake could not make the file. Try again; if it happens again, restart GazeWake.",
  failedTitle: "Recordings that could not be opened (they are in the files for all walks, with empty numbers and the note not_computed)",
  noneOpened: "No recording could be opened, so there is nothing to download for all walks.",
  openStopped: "Stopped. The buttons for all walks stay switched off until all recordings are open.",
  tooMany: (n) => `The list has ${n} recordings, more than the ${MAX_WALKS} that GazeWake can put into one set of files. Choose up to ${MAX_WALKS} walks in the comparison above and tick the box for the walks chosen, below.`,
  tooManyNeed: (max) => `Choose up to ${max} walks in the comparison above (at least one in each group, or one complete pair) and tick the box for the walks chosen first.`,
};

const FILES = [
  { key: "tidy_long", file: "tidy_long.csv", name: "gazewake_tidy_long.csv", label: "Long table (CSV)", type: "text/csv;charset=utf-8",
    hint: "One row for each stretch and measure. The easiest table to use in R." },
  { key: "walks_wide", file: "walks_wide.csv", name: "gazewake_walks_wide.csv", label: "Wide table (CSV)", type: "text/csv;charset=utf-8",
    hint: "One row for each stretch, one column for each measure. The easiest table to use in Excel." },
  { key: "codebook", file: "codebook.csv", name: "gazewake_codebook.csv", label: "Codebook (CSV)", type: "text/csv;charset=utf-8",
    hint: "What each column and each measure means." },
  { key: "bundle", file: "bundle.zip", name: "gazewake_statistics_bundle.zip", label: "Everything in one zip file", type: "application/zip",
    hint: "All of these tables, a README, and a script for R and one for SPSS. Neither script has been tried in R or SPSS yet." },
];
export const EXPORT_FILES = FILES;

/** The plain name of each tier, shown above the numbers of a measure. */
export const TIER_TITLE = {
  values_only: "Values only",
  size_only: "Size of the difference, no p-value",
  exploratory_p: "Size of the difference, with an exploratory p-value",
};
/** What a tier means, for a result whose server notes are missing. (The server's own first note says it with the numbers; this is only the fallback.) */
const TIER_FALLBACK = {
  values_only: "There are too few walks for an interval or a p-value, so only the values are shown.",
  size_only: "No p-value is shown. GazeWake shows how big the difference is and how uncertain it is.",
  exploratory_p: "The p-value is exploratory and only a rough guide.",
};

// ---------------------------------------------------------------- small helpers

const finite = (x) => typeof x === "number" && Number.isFinite(x);
const isText = (x) => typeof x === "string" && x.trim() !== "";
const asList = (x) => (Array.isArray(x) ? x : []);
const texts = (x) => asList(x).map((s) => (typeof s === "string" ? s : s && typeof s.text === "string" ? s.text : "")).map((s) => s.trim()).filter(Boolean);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const thousands = (n) => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
/** A unit that adds something to a number ("count" and "fraction" only name the kind of number). */
const unitShown = (unit) => (isText(unit) && !["count", "fraction"].includes(unit) ? unitLabel(unit) : "");

/** True when the session says that the server has the statistics feature (a list that holds "stats"). */
export function statsAvailable(session) {
  return !!session && Array.isArray(session.features) && session.features.includes(FEATURE);
}

// ---------------------------------------------------------------- 1. this walk: what is shown

const CELL_KEYS = ["n", "missing", "covers", "mean", "sd", "median", "q1", "q3", "min", "max"];
export const TABLE_HEAD = ["Measure", "Values", "Missing", "Covers", "Mean", "SD", "Median", "Q1", "Q3", "Lowest", "Highest"];

/**
 * Everything that is shown for one answer of api/rec/<rid>/stats, as plain texts.
 * -> {span, rows: [{id, name, unit, group, empty, cells}], numbers: [{name, unit, group, text}], areas: number, notes, how, maxSegments, segmentsTotal, segmentsLeftOut}
 * Row cells: n, missing, covers, mean, sd, median, q1, q3, min, max. ("rows" and "variables" are read when "signals" is missing.)
 */
export function buildStatsModel(data, segment, fmt) {
  const d = data && typeof data === "object" ? data : {};
  const w = d.window && typeof d.window === "object" ? d.window : {};
  const source = Array.isArray(d.signals) ? d.signals : Array.isArray(d.rows) ? d.rows : asList(d.variables);
  const seg = d.segments && typeof d.segments === "object" ? d.segments : {};
  const lim = d.limits && typeof d.limits === "object" ? d.limits : {};
  const count = (x) => (finite(x) && x >= 0 ? Math.floor(x) : null);
  const how = d.how && typeof d.how === "object" ? d.how : {};
  return {
    span: windowText(fmt, w.t0_ms, w.t1_ms, w.duration_s),
    rows: source.filter((r) => r && typeof r === "object").map((r) => {
      const empty = !(finite(r.n) && r.n > 0);
      const cells = {
        n: finite(r.n) ? formatNumber(r.n, 0) : NO_DATA,
        missing: finite(r.missing) ? formatNumber(r.missing, 0) : NO_DATA,
        covers: formatPercent(r.coverage, 0),
        mean: formatNumber(r.mean), sd: formatNumber(r.sd), median: formatNumber(r.median),
        q1: formatNumber(r.q1), q3: formatNumber(r.q3), min: formatNumber(r.min), max: formatNumber(r.max),
      };
      if (empty) for (const k of ["covers", "mean", "sd", "median", "q1", "q3", "min", "max"]) cells[k] = NO_DATA;     // nothing to describe: never a number made up from no values
      return { id: String(r.id ?? ""), name: isText(r.label) ? r.label : String(r.id ?? "(no name)"), unit: unitLabel(r.unit), group: isText(r.group) ? r.group : "Other", empty, cells };
    }),
    numbers: asList(d.numbers).filter((r) => r && typeof r === "object").map((r) => ({ name: isText(r.label) ? r.label : String(r.name ?? ""), unit: unitShown(r.unit), group: isText(r.group) ? r.group : "Other",
      text: formatNumber(r.value) })),
    areas: asList(d.areas).length,
    notes: texts(d.notes),
    how: isText(how.spread) ? how.spread.trim() : isText(d.how) ? d.how.trim() : "",
    maxSegments: count(seg.max) ?? count(lim.max_segments) ?? count(d.max_segments),
    segmentsTotal: count(seg.total) ?? count(d.segments_total),
    segmentsLeftOut: count(seg.left_out),
    segment: segment || null,
  };
}

/** The sentence about the cap of stretches per walk in the files ("" when the server did not say). */
export function segmentsSentence(model) {
  if (!model || model.maxSegments === null) return "";
  const left = model.segmentsLeftOut !== null ? model.segmentsLeftOut : (model.segmentsTotal !== null ? Math.max(0, model.segmentsTotal - model.maxSegments) : 0);
  if (left > 0) {
    const total = model.segmentsTotal !== null ? model.segmentsTotal : model.maxSegments + left;
    return `This walk has ${total} stretches, more than the ${model.maxSegments} that the downloaded files list. The ${left === 1 ? "last one is" : `last ${left} are`} left out of the files.`;
  }
  return `The downloaded files list up to ${model.maxSegments} stretches for each walk: the walk, the whole recording and your marks in time order.`;
}

/**
 * The measures a comparison may use: the fixed ones of api/stats/variables, then one "mean of the signal" for every signal of this walk.
 * -> [{id, name, unit, group, poolable}]. Ids are what the server wants in "variables".
 */
export function buildVariableList(variablesAnswer, signalRows) {
  const fixed = asList(variablesAnswer && variablesAnswer.variables).filter((v) => v && isText(v.name)).map((v) => ({
    id: v.name, name: isText(v.label) ? v.label : v.name, unit: unitShown(v.unit), group: isText(v.group) ? v.group : "Other", poolable: v.poolable !== false,
  }));
  const signals = asList(signalRows).filter((r) => r && isText(r.id)).map((r) => ({
    id: SIGNAL_PREFIX + r.id, name: `${r.name}: mean`, unit: r.unit, group: "Signals (mean during the walk)", poolable: true,
  }));
  return fixed.concat(signals);
}

// ---------------------------------------------------------------- 2. compare walks: the request

/**
 * The body of POST api/stats/compare. `groupA`, `groupB`: lists of rids; `pairs`: [{a, b}] with both rids; `variables`: ids; `label`: the label of the marks to use, or ""
 * for the whole walk. Nothing else is sent.
 */
export function buildCompareBody({ design, groupA = [], groupB = [], pairs = [], variables = [], label = "", style = "csv" }) {
  const stretch = isText(label) ? { label } : null;
  if (design === "paired") return { design: "paired", pairs: pairs.map((p) => [p.a, p.b]), variables: [...variables], stretch, style };
  return { design: "groups", groups: [[...groupA], [...groupB]], variables: [...variables], stretch, style };
}

/**
 * Whether the choice can be sent, and if not what is still missing, in plain sentences (the server checks everything again and its sentence is shown word for word).
 * `pairs` may hold empty rows ({a: "", b: ""}); they are ignored. `stretch`: "walk" | "label" with `label` the chosen label.
 * -> {ok, problems: [text], counts: {a, b, pairs, walks}, pairs: [{a, b}] (the filled rows)}
 */
export function checkSelection({ design, groupA = [], groupB = [], pairs = [], variables = [], stretch = "walk", label = "", maxWalks = MAX_WALKS, maxVariables = MAX_VARIABLES }) {
  const problems = [];
  const filled = [];
  let walks = 0;
  if (!variables.length) problems.push("Choose at least one measure.");
  else if (variables.length > maxVariables) problems.push(`Compare at most ${maxVariables} measures at a time. You chose ${variables.length}.`);
  if (stretch === "label" && !isText(label)) problems.push("Choose the label of the marks to use, or choose the whole walk.");
  if (design === "paired") {
    pairs.forEach((p, i) => {
      if (!p.a && !p.b) return;
      if (!p.a || !p.b) { problems.push(`Pair ${i + 1} needs two walks.`); return; }
      if (p.a === p.b) { problems.push(`Pair ${i + 1} has the same walk twice.`); return; }
      filled.push({ a: p.a, b: p.b });
    });
    if (!filled.length && !problems.some((s) => /^Pair/.test(s))) problems.push("Add at least one pair with two walks.");
    const all = filled.flatMap((p) => [p.a, p.b]);
    if (new Set(all).size !== all.length) problems.push("A walk can be in one pair only.");
    walks = all.length;
  } else {
    if (!groupA.length) problems.push("Put at least one walk into group A.");
    if (!groupB.length) problems.push("Put at least one walk into group B.");
    if (groupA.some((r) => groupB.includes(r))) problems.push("A walk cannot be in both groups.");
    walks = groupA.length + groupB.length;
  }
  if (walks > maxWalks) problems.push(`GazeWake compares at most ${maxWalks} walks at a time. You chose ${walks}.`);
  return { ok: problems.length === 0, problems, counts: { a: groupA.length, b: groupB.length, pairs: filled.length, walks }, pairs: filled };
}

/** The line under the walk choices that says how many walks are where. */
export function countsSentence(design, counts) {
  if (design === "paired") return counts.pairs ? `${plural(counts.pairs, "pair", "pairs")} (${plural(counts.walks, "walk", "walks")}).` : "No pair is complete yet.";
  return `Group A: ${plural(counts.a, "walk", "walks")}. Group B: ${plural(counts.b, "walk", "walks")}.`;
}

// ---------------------------------------------------------------- 2. compare walks: the answer

/**
 * The p-value, its adjusted form and the floor as the texts the server wrote, or null when none may be shown. A p is shown ONLY when the tier is exploratory_p and
 * its text is a number that is not below the floor's and not above the adjusted one's. -> {p, floor, adjusted} | {inconsistent: true} | null
 */
export function pShown(r) {
  if (!r || r.tier !== "exploratory_p" || !isText(r.p_text)) return null;
  const p = r.p_text.trim();
  const floor = isText(r.floor_text) ? r.floor_text.trim() : "";
  const adjusted = isText(r.p_adjusted_text) ? r.p_adjusted_text.trim() : "";
  const pn = Number(p);
  if (!(Number.isFinite(pn) && pn >= 0 && pn <= 1)) return { inconsistent: true };
  if (floor) {
    const fn = Number(floor);
    if (!(Number.isFinite(fn) && fn >= 0 && fn <= pn)) return { inconsistent: true };
  }
  if (adjusted) {
    const an = Number(adjusted);
    if (!(Number.isFinite(an) && an >= pn && an <= 1)) return { inconsistent: true };
  }
  return { p, floor, adjusted };
}

const num = (x) => formatNumber(x);
const num2 = (x) => formatNumber(x, 2);
const interval = (ci, f) => (Array.isArray(ci) && ci.length === 2 && finite(ci[0]) && finite(ci[1]) ? `${f(ci[0])} to ${f(ci[1])}` : "");
const withUnitText = (text, unit) => (text === NO_DATA || !unit ? text : `${text} ${unit}`);

function groupRow(name, desc, n) {
  const d = desc && typeof desc === "object" ? desc : {};
  return {
    name, n: finite(n) ? formatNumber(n, 0) : finite(d.n) ? formatNumber(d.n, 0) : NO_DATA,
    mean: num(d.mean), sd: num(d.sd), median: num(d.median), min: num(d.min), max: num(d.max),
  };
}

/** The value of each walk of a measure, in the order of the request (never sorted by size): [{walk, side, value}]. */
function valueRows(values, walks, unit) {
  return asList(values).map((v, i) => {
    const w = walks[i] && typeof walks[i] === "object" ? walks[i] : {};
    const side = w.pair ? `Pair ${w.pair}, ${String(w.slot || "").toUpperCase()}` : w.slot ? `Group ${String(w.slot).toUpperCase()}` : "";
    return { walk: isText(w.label) ? w.label : `Walk ${i + 1}`, side, value: withUnitText(finite(v) ? formatNumber(v) : NO_DATA, unit) };
  });
}

/**
 * One measure of an answer, as plain texts. -> {id, name, unit, state: "ok"|"refused"|"failed", error, tier, tierTitle, tierSentence,
 * groups: [{name, n, mean, sd, median, min, max}], leftOut, rows: [{label, text}], p: {p, floor, adjusted} | null, pProblem, notes: [text], values: [{walk, side, value}]}
 */
function cardOf(e, design, walks, adjustedOn) {
  const unit = unitShown(e.unit);
  const c = e.comparison && typeof e.comparison === "object" ? e.comparison : null;
  const state = e.status === "refused" || e.status === "failed" ? e.status : (c ? "ok" : "failed");
  const card = {
    id: String(e.variable ?? ""), name: isText(e.label) ? e.label : String(e.variable ?? "measure"), unit, state, error: "", tier: "", tierTitle: "", tierSentence: "",
    groups: [], leftOut: "", rows: [], p: null, pProblem: false, notes: [], values: valueRows(e.values, walks, unit),
  };
  if (state !== "ok") {
    card.error = isText(e.message) ? e.message.trim() : TEXT.computeFailed;
    return card;
  }
  card.tier = TIERS.includes(c.tier) ? c.tier : "";
  card.tierTitle = TIER_TITLE[card.tier] || "Result";
  const notes = texts(c.notes);
  card.tierSentence = notes.length ? notes[0] : (TIER_FALLBACK[card.tier] || "");
  card.notes = notes.slice(1);
  const paired = design === "paired";
  if (paired) {
    card.groups = [groupRow("A (first walk of each pair)", c.a, c.n), groupRow("B (second walk of each pair)", c.b, c.n)];
    const left = finite(c.left_out) ? c.left_out : 0;
    if (left > 0) card.leftOut = `${plural(left, "pair was", "pairs were")} left out because a walk of the pair has no value.`;
  } else {
    card.groups = [groupRow("Group A", c.a, c.n_a), groupRow("Group B", c.b, c.n_b)];
    const la = finite(c.left_out_a) ? c.left_out_a : 0, lb = finite(c.left_out_b) ? c.left_out_b : 0;
    if (la + lb > 0) card.leftOut = `Walks left out because they have no value: ${la} in group A, ${lb} in group B.`;
  }
  const diff = c.difference && typeof c.difference === "object" ? c.difference : null;
  if (diff && finite(diff.value)) {
    card.rows.push({ label: "Difference, A minus B", text: withUnitText(num(diff.value), unit) });
    const level = finite(diff.conf) ? Math.round(diff.conf * 100) : 95;
    const iv = interval(diff.ci, num);
    card.rows.push({ label: `${level} % interval of the difference`, text: iv ? withUnitText(iv, unit) : "not computed" });
  }
  const eff = c.effect && typeof c.effect === "object" ? c.effect : null;
  if (eff && (finite(eff.g) || finite(eff.d))) {
    const useG = finite(eff.g);
    const name = useG ? (paired ? "Effect size for pairs (Hedges' g)" : "Effect size (Hedges' g)") : (paired ? "Effect size for pairs (d)" : "Effect size (d)");
    card.rows.push({ label: name, text: num2(useG ? eff.g : eff.d) });
    const iv = interval(useG ? eff.g_ci : eff.d_ci, num2);
    card.rows.push({ label: "Interval of the effect size", text: iv || "not computed" });
  }
  const shown = pShown(c);
  if (shown && shown.inconsistent) {
    card.pProblem = true;
  } else if (shown) {
    card.p = shown;
    card.rows.push({ label: P_LABEL, text: shown.p });
    if (shown.adjusted && adjustedOn) card.rows.push({ label: "p adjusted for the measures compared together (Holm)", text: shown.adjusted });
    if (shown.floor) card.rows.push({ label: "Smallest p-value possible with these walks", text: shown.floor });
  }
  return card;
}

/**
 * Everything that is shown for one answer of api/stats/compare. `request.sentences`: the standing sentences of api/stats/variables (the defaults are used for any that is
 * missing). The sentences of the server that are the same in every card are shown once; a sentence already among the statements is not said twice.
 * -> {design, crossChecked, warnings: [text], statements: [text], cards: [card], sharedNotes: [text], walkNotes: [{walk, text}], malformed}
 */
export function buildResultModel(answer, request = {}) {
  const a = answer && typeof answer === "object" ? answer : {};
  const design = a.design === "paired" || a.design === "groups" ? a.design : (request.design === "paired" ? "paired" : "groups");
  const walks = asList(a.walks);
  const list = Array.isArray(a.variables) ? a.variables : null;
  const entries = (list || []).filter((e) => e && typeof e === "object");
  // Holm is applied to the measures that were compared together; with one measure the "adjusted" p is the p itself, and it is not shown as if it were adjusted.
  const holm = a.holm && typeof a.holm === "object" ? a.holm : {};
  const adjustedOn = typeof holm.adjusted === "boolean" ? holm.adjusted : entries.filter((e) => e.status === "ok" || e.comparison).length > 1;
  const cards = entries.map((e) => cardOf(e, design, walks, adjustedOn));
  const said = (key, fallback) => (request.sentences && isText(request.sentences[key]) ? request.sentences[key] : fallback);
  const intervals = a.intervals && typeof a.intervals === "object" ? a.intervals : {};
  const crossChecked = intervals.cross_checked === true;
  const nA = walks.length ? walks.filter((w) => w && w.slot === "a").length : request.nA || 0;
  const nB = walks.length ? walks.filter((w) => w && w.slot === "b").length : request.nB || 0;
  const nPairs = walks.length ? new Set(walks.filter((w) => w && w.pair).map((w) => w.pair)).size : request.nPairs || 0;
  const stretch = a.stretch && typeof a.stretch === "object" && a.stretch.kind === "label" && isText(a.stretch.label) ? a.stretch.label : "";
  const statements = [];
  statements.push(design === "paired" ? `${plural(nPairs, "pair", "pairs")} of walks are compared.`
    : `Two groups of walks are compared: group A has ${plural(nA, "walk", "walks")}, group B has ${plural(nB, "walk", "walks")}.`);
  statements.push(stretch ? `Each walk gives its number from its marks with the label "${stretch}".` : "Each walk gives its number for the whole walk.");
  statements.push(said("unit", SERVER_SENTENCES.UNIT_SENTENCE));
  statements.push(design === "paired" ? TEXT.pairsVariance : said("variance", SERVER_SENTENCES.VARIANCE_SENTENCE));
  statements.push(design === "paired" ? said("pairs", SERVER_SENTENCES.PAIRS_MEANING_SENTENCE) : said("groups", SERVER_SENTENCES.GROUPS_MEANING_SENTENCE));
  if (isText(intervals.sentence)) statements.push(intervals.sentence.trim());
  else if (!crossChecked) statements.push(SERVER_SENTENCES.INTERVALS_STATUS_SENTENCE);
  const known = new Set(statements);
  const shared = [];
  const inAll = new Map();
  const okCards = cards.filter((c) => c.state === "ok");
  for (const c of okCards) for (const s of new Set(c.notes)) inAll.set(s, (inAll.get(s) || 0) + 1);
  const sharedSet = new Set(okCards.length > 1 ? [...inAll].filter(([, n]) => n === okCards.length).map(([s]) => s) : []);
  for (const s of [...texts(a.notes), ...sharedSet]) if (!known.has(s) && !shared.includes(s)) shared.push(s);
  for (const c of okCards) c.notes = c.notes.filter((s) => !sharedSet.has(s) && !known.has(s));
  const walkNotes = [];
  for (const w of walks) {
    if (!w || typeof w !== "object") continue;
    for (const t of texts(w.notes)) if (!walkNotes.some((x) => x.walk === w.label && x.text === t)) walkNotes.push({ walk: isText(w.label) ? w.label : "A walk", text: t });
  }
  return { design, crossChecked, warnings: texts(a.warnings), statements, cards, sharedNotes: shared, walkNotes, malformed: list === null };
}

// ---------------------------------------------------------------- 3. download

/**
 * Where a file is fetched from. scope "walk": this recording; "all": every recording of the library (or, with both groups given, only those walks).
 * options: {style, withoutNames, groupA, groupB}
 */
export function exportPath(scope, rid, item, { style = "csv", withoutNames = false, groupA = [], groupB = [] } = {}) {
  const query = [`style=${style === "excel_de" ? "excel_de" : "csv"}`];
  if (withoutNames) query.push("without_names=1");
  if (scope === "all") {
    if (groupA.length && groupB.length) query.push(`a=${groupA.join(",")}`, `b=${groupB.join(",")}`);
    return `api/stats/${item.file}?${query.join("&")}`;
  }
  return `api/rec/${rid}/export/${item.file}?${query.join("&")}`;
}

/** The name the browser saves the file under: the name the server gives it (one walk: gazewake_one_walk_...), and "_excel_de" before the dot for that style. */
export function exportFileName(scope, item, style) {
  const base = scope === "all" ? item.name : item.name.replace(/^gazewake_/, "gazewake_one_walk_");
  if (style !== "excel_de") return base;
  const dot = base.lastIndexOf(".");
  return `${base.slice(0, dot)}_excel_de${base.slice(dot)}`;
}

/**
 * The sentence about how big and how slow the files for all walks can be. It says only what follows from numbers the server gave: the most stretches a walk has in the
 * files (maxSegments) and the number of measures every stretch has a row for (perStretch: the fixed measures; a signal adds more rows, so the real table is bigger).
 * It is a lower bound for the worst case (every walk at the cap), never an estimate of the size of the file. Without the numbers only the general sentence is given.
 */
export function workSentence({ walks, maxSegments, perStretch }) {
  const slow = "Making the files can take a minute or more, because every stretch of every walk has to be worked out. If a file would be too big, GazeWake says so; then choose fewer walks.";
  if (!(finite(walks) && walks > 0 && finite(maxSegments) && maxSegments > 0 && finite(perStretch) && perStretch > 0)) return `With many walks the files can be big. ${slow}`;
  const stretches = walks * maxSegments;
  return `With ${plural(walks, "walk", "walks")} the files can cover up to ${thousands(stretches)} stretches (up to ${maxSegments} for each walk). Every stretch has at least ${plural(perStretch, "row", "rows")} in the long table, `
    + `and more for each signal, so in the worst case the long table has more than ${thousands(stretches * perStretch)} rows. ${slow}`;
}

/** The words for an error of the comparison: the server's own sentence for a refusal, ours for a failure or silence (api.js words a POST as "saving"). */
export function computeErrorText(e) {
  if (!e || e.name !== "ApiError") return TEXT.computeFailed;
  if (isStaleError(e) || e.status === 413) return plainError(e);          // a window that was closed, or too much data: api.js has the sentence (whatever the body says)
  if (e.body && isText(e.body.error)) return e.body.error.trim().slice(0, 400);
  if (e.status === 0) return TEXT.computeNoAnswer;
  return TEXT.computeFailed;
}

/** Walk names for the lists: two walks with the same label get a number after it. */
export function displayNames(library, currentRid = null) {
  const total = new Map();
  for (const e of library) total.set(e.label, (total.get(e.label) || 0) + 1);
  const seen = new Map();
  return library.map((e) => {
    let name = e.label;
    if (total.get(e.label) > 1) {
      const n = (seen.get(e.label) || 0) + 1;
      seen.set(e.label, n);
      name = `${e.label} (${n})`;
    }
    return e.rid === currentRid ? `${name} - this walk` : name;
  });
}

/** The labels of api/stats/labels as list entries: [{label, text}] with the number of walks and marks in the text. */
export function labelChoices(answer) {
  return asList(answer && answer.labels).filter((l) => l && isText(l.label)).map((l) => {
    const walks = finite(l.walks) ? l.walks : 0, marks = finite(l.stretches) ? l.stretches : 0;
    return { label: l.label, text: `${l.label} (${plural(walks, "walk", "walks")}, ${plural(marks, "mark", "marks")})` };
  });
}

// ---------------------------------------------------------------- the tab

function ensureStyles(doc) {
  appendStylesheet(doc);                                                  // metrics.css: the tables, the stretch list and the buttons this tab shares
  const have = Array.from(doc.querySelectorAll('link[rel~="stylesheet"]')).some((l) => l.href === STYLE_URL);
  if (have) return;
  const link = doc.createElement("link");
  link.rel = "stylesheet";
  link.href = STYLE_URL;
  doc.head.appendChild(link);
}

function button(text, cls = "") {
  const b = el("button", `mt-button ${cls}`.trim(), text);
  b.type = "button";
  return b;
}

function scrollBox(inner, label) {
  const box = el("div", "mt-scroll st-scroll");
  box.tabIndex = 0;
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", label);
  box.appendChild(inner);
  return box;
}

function statsTable(rows, label) {
  const table = el("table", "mt-table mt-signals st-table");
  table.setAttribute("aria-label", label);
  const head = el("thead");
  const hr = el("tr");
  for (const name of TABLE_HEAD) {
    const th = el("th", name === "Measure" ? "" : "mt-num", name);
    th.scope = "col";
    hr.appendChild(th);
  }
  head.appendChild(hr);
  table.appendChild(head);
  const groups = new Map();
  for (const r of rows) {
    if (!groups.has(r.group)) groups.set(r.group, []);
    groups.get(r.group).push(r);
  }
  for (const [group, list] of groups) {
    const body = el("tbody");
    const gr = el("tr", "mt-groupname");
    const gh = el("th", "", group);
    gh.scope = "colgroup";
    gh.colSpan = TABLE_HEAD.length;
    gr.appendChild(gh);
    body.appendChild(gr);
    for (const r of list) {
      const tr = el("tr", r.empty ? "is-empty" : "");
      const th = el("th", "mt-signalname", r.name);
      th.scope = "row";
      if (r.unit) th.appendChild(el("span", "mt-unit", ` (${r.unit})`));
      tr.appendChild(th);
      for (const key of CELL_KEYS) {
        const text = r.cells[key];
        tr.appendChild(el("td", `mt-num ${text === NO_DATA ? "mt-nodata" : "mt-value"}`, text));
      }
      body.appendChild(tr);
    }
    table.appendChild(body);
  }
  return table;
}

function numbersTable(numbers, label) {
  const table = el("table", "mt-table st-eyenumbers");
  table.setAttribute("aria-label", label);
  const head = el("thead", "sr-only");
  const hr = el("tr");
  hr.append(el("th", "", "Measure"), el("th", "", "Value"));
  head.appendChild(hr);
  const body = el("tbody");
  for (const n of numbers) {
    const tr = el("tr");
    const th = el("th", "", n.name);
    th.scope = "row";
    tr.append(th, el("td", n.text === NO_DATA ? "mt-nodata" : "mt-value", n.unit && n.text !== NO_DATA ? `${n.text} ${n.unit}` : n.text));
    body.appendChild(tr);
  }
  table.append(head, body);
  return table;
}

export function mount(host, ctx, options = {}) {
  const doc = host.ownerDocument;
  ensureStyles(doc);
  const rid = ctx.session.rid;
  const root = el("section", "st-root");
  root.setAttribute("aria-label", "Statistics");
  host.appendChild(root);

  const handle = (extra = {}) => ({ resize() {}, destroy() { root.remove(); }, onShow() {}, onHide() {}, state: () => ({ available: false }), ...extra });
  if (!statsAvailable(ctx.session)) {
    root.appendChild(el("p", "st-unavailable", TEXT.unavailable));
    return handle();
  }

  const uid = `st-${Math.random().toString(36).slice(2, 8)}`;
  const say = (text) => ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info", text } }));
  let destroyed = false;

  // =========================================================== state
  const choice = {
    design: "groups",
    stretch: "walk",                                     // "walk" | "label"
    label: "",                                           // the label of the marks, when stretch is "label"
    assign: new Map(),                                   // rid -> "a" | "b"
    pairs: [{ a: "", b: "" }],
    vars: new Set(),                                     // ids of the measures chosen
    style: prefs.get(STYLE_KEY, "csv") === "excel_de" ? "excel_de" : "csv",
    withoutNames: false,
    onlyChosen: false,
  };
  let library = [];                                      // [{rid, label}] in the order of the server
  let libraryState = "loading";                          // loading | ready | failed | empty
  let variablesAnswer = null;                            // the answer of api/stats/variables
  let variablesState = "loading";                        // loading | ready | failed
  let signalRows = [];                                   // [{id, name, unit}] of this walk, for the "mean of a signal" measures
  let varList = [];                                      // [{id, name, unit, group, poolable}]
  let varSig = "";
  let lastModel = null;                                  // the last answer for the walk, as texts
  let labelsState = "idle", labelChoicesList = [], labelsNote = "", labelsError = "";
  let resultShown = false, resultStale = false, lastCrossChecked = false;
  let compareGen = 0, comparing = false;
  let choiceVersion = 0;                                 // counts every change of a choice (and of the numbers), also while no result is shown or a request is running
  let openGen = 0, opening = false, allReady = false, openedCount = 0, failedOpen = [];

  const el$ = (tag, cls, text, id) => { const e = el(tag, cls, text); if (id) e.id = `${uid}-${id}`; return e; };
  const section = (title, id, lead) => {
    const s = el("section", "st-section");
    s.setAttribute("aria-labelledby", `${uid}-${id}`);
    s.appendChild(el$("h3", "st-title", title, id));
    if (lead) s.appendChild(el("p", "st-lead", lead));
    return s;
  };
  const limits = () => {
    const l = variablesAnswer && variablesAnswer.limits && typeof variablesAnswer.limits === "object" ? variablesAnswer.limits : {};
    return { maxWalks: finite(l.max_walks) && l.max_walks > 0 ? l.max_walks : MAX_WALKS, maxVariables: finite(l.max_variables) && l.max_variables > 0 ? l.max_variables : MAX_VARIABLES };
  };
  const sentences = () => (variablesAnswer && variablesAnswer.sentences && typeof variablesAnswer.sentences === "object" ? variablesAnswer.sentences : {});
  const sentence = (key, fallback) => (isText(sentences()[key]) ? sentences()[key] : fallback);
  const intervalsSentence = () => {
    const i = variablesAnswer && variablesAnswer.intervals && typeof variablesAnswer.intervals === "object" ? variablesAnswer.intervals : {};
    if (isText(i.sentence)) return i.sentence.trim();
    return i.cross_checked === true ? "" : SERVER_SENTENCES.INTERVALS_STATUS_SENTENCE;
  };

  // =========================================================== 1. this walk
  const s1 = section(TEXT.walkTitle, "h1", TEXT.walkLead);
  const pickHost = el("div", "mt-pick");
  const windowLine = el("p", "mt-window");
  windowLine.setAttribute("aria-live", "polite");
  const walkNote = el("p", "mt-walknote");
  walkNote.hidden = true;
  const status = el("div", "mt-status");
  status.setAttribute("role", "status");
  const errorBox = el("div", "mt-error");
  errorBox.setAttribute("role", "alert");
  errorBox.hidden = true;
  const errorText = el("span", "mt-error-text");
  const retry = button("Try again");
  errorBox.append(errorText, retry);
  const result = el("div", "mt-result st-walk-result");
  const how = el("p", "mt-how", TEXT.howTable);
  const notesBox = el("div", "st-walk-notes");
  s1.append(pickHost, windowLine, walkNote, status, errorBox, result, how, notesBox);

  function renderWalk(data, segment) {
    lastModel = buildStatsModel(data, segment, ctx.fmt);
    status.textContent = "";
    errorBox.hidden = true;
    result.setAttribute("aria-busy", "false");
    root.classList.remove("is-busy");
    windowLine.textContent = "";
    windowLine.append(el("strong", "", segment ? segment.label : ""), ` - ${lastModel.span}.`);
    result.textContent = "";
    if (lastModel.rows.length) {
      result.appendChild(el("h4", "st-subtitle", TEXT.signalsTitle));
      result.appendChild(scrollBox(statsTable(lastModel.rows, "The spread of each signal in the chosen stretch"), "Table of the spread of each signal (scrolls sideways when it is wide)"));
    } else {
      result.appendChild(el("p", "mt-nodata", TEXT.noRows));
    }
    if (lastModel.numbers.length) {
      result.appendChild(el("h4", "st-subtitle", TEXT.numbersTitle));
      result.appendChild(numbersTable(lastModel.numbers, TEXT.numbersTitle));
    }
    notesBox.textContent = "";
    if (lastModel.notes.length) {
      const ul = el("ul", "mt-notes");
      for (const n of lastModel.notes) ul.appendChild(el("li", "", n));
      notesBox.appendChild(ul);
    }
    how.textContent = lastModel.how ? `${TEXT.howTable} ${lastModel.how}` : TEXT.howTable;
    signalRows = lastModel.rows.filter((r) => r.id).map((r) => ({ id: r.id, name: r.name, unit: r.unit }));
    updateVariables();
    updateSegments();
    updateWork();
  }

  function failWalk(e) {
    result.setAttribute("aria-busy", "false");
    root.classList.remove("is-busy");
    status.textContent = "";
    errorText.textContent = plainError(e);
    retry.hidden = isStaleError(e);
    errorBox.hidden = false;
  }

  const requester = createRequester({
    get: () => {
      const segment = picker.get();
      return ctx.api.getJson(`api/rec/${rid}/stats${segment ? segment.query : ""}`).then((data) => ({ data, segment }));
    },
    onStart: () => {
      result.setAttribute("aria-busy", "true");
      root.classList.add("is-busy");
      status.textContent = TEXT.loading;
      errorBox.hidden = true;
    },
    onData: ({ data, segment }) => renderWalk(data, segment),
    onError: failWalk,
  });
  const showWalkNote = () => {
    const text = picker ? picker.note() : "";
    walkNote.textContent = text;
    walkNote.hidden = !text;
  };
  let picker = null;
  let physio = null;                                     // the section for skin conductance and beat intervals (statistics_physio.js); null while it is not mounted
  picker = createPicker(pickHost, ctx, { title: TEXT.pickerTitle, onChange: () => { showWalkNote(); requester.request(); if (physio) physio.stale(); } });
  showWalkNote();
  retry.addEventListener("click", () => requester.request());

  // =========================================================== 2. compare walks
  const s2 = section(TEXT.compareTitle, "h2", TEXT.compareLead);
  const standing = el("ul", "st-standing");
  const independence = el("p", "st-caveat", TEXT.independence);

  const radios = (legend, name, options, current, onPick) => {
    const box = el("fieldset", "st-fieldset");
    box.appendChild(el("legend", "st-legend", legend));
    const inputs = {};
    for (const [value, label, hint] of options) {
      const lab = el("label", "st-choice");
      const input = el("input");
      input.type = "radio";
      input.name = `${uid}-${name}`;
      input.value = value;
      input.checked = current === value;
      const text = el("span", "st-choice-text");
      text.appendChild(el("span", "st-choice-label", label));
      if (hint) text.appendChild(el("span", "st-hint", hint));
      lab.append(input, text);
      box.appendChild(lab);
      inputs[value] = input;
      input.addEventListener("change", () => { if (input.checked) onPick(value); });
    }
    return { box, inputs };
  };

  const design = radios(TEXT.designLegend, "design", [["groups", TEXT.designGroups, TEXT.designGroupsHint], ["paired", TEXT.designPairs, TEXT.designPairsHint]], choice.design, (v) => {
    choice.design = v;
    showDesign();
    markStale();
  });
  const stretchBox = radios(TEXT.stretchLegend, "stretch", [["walk", TEXT.stretchWalk, TEXT.stretchWalkHint], ["label", TEXT.stretchLabel, TEXT.stretchLabelHint]], choice.stretch, (v) => {
    choice.stretch = v;
    labelRow.hidden = v !== "label";
    renderVars();
    choiceChanged();
  });
  const labelRow = el("div", "st-labelrow");
  const labelsButton = button(TEXT.labelsLoad);
  const labelsHint = el("p", "st-hint", TEXT.labelsHint);
  const labelsStatus = el("p", "st-note");
  labelsStatus.setAttribute("role", "status");
  const labelField = el("label", "st-pairfield");
  const labelCaption = el$("span", "st-pairlabel", TEXT.labelPick, "labelcap");
  const labelSelect = el("select", "st-select");
  labelSelect.setAttribute("aria-labelledby", labelCaption.id);
  labelField.append(labelCaption, labelSelect);
  labelField.hidden = true;
  labelRow.append(labelsHint, labelsButton, labelsStatus, labelField);
  labelRow.hidden = true;
  stretchBox.box.appendChild(labelRow);

  const walksBox = el("div", "st-walks-box");
  const walksHead = el$("h4", "st-subtitle", TEXT.walksTitle, "walks");
  const libraryNote = el("p", "st-note");
  libraryNote.setAttribute("role", "status");
  const libraryRetry = button("Try again");
  libraryRetry.hidden = true;
  const groupsList = el("ul", "st-walklist");
  groupsList.setAttribute("aria-labelledby", walksHead.id);
  const pairsBox = el("div", "st-pairs");
  pairsBox.setAttribute("role", "group");
  pairsBox.setAttribute("aria-labelledby", walksHead.id);
  const pairsList = el("ol", "st-pairlist");
  const addPair = button(TEXT.addPair);
  pairsBox.append(pairsList, addPair);
  const clearWalks = button(TEXT.clearWalks);
  const counts = el("p", "st-counts");
  counts.setAttribute("aria-live", "polite");
  walksBox.append(walksHead, libraryNote, libraryRetry, groupsList, pairsBox, counts, clearWalks);

  const varsBox = el("fieldset", "st-fieldset st-vars");
  varsBox.appendChild(el("legend", "st-legend", TEXT.varsLegend));
  varsBox.appendChild(el("p", "st-hint", TEXT.varsHint));
  const varsList = el("div", "st-varlist");
  const varsWait = el("p", "st-note", TEXT.varsWait);
  const varsNone = button(TEXT.varsNone);
  varsNone.hidden = true;
  varsBox.append(varsWait, varsList, varsNone);

  const actions = el("div", "st-actions");
  const compareButton = button(TEXT.compare, "st-primary");
  const cancelButton = button(TEXT.cancel);
  cancelButton.hidden = true;
  actions.append(compareButton, cancelButton);
  const todo = el("p", "st-todo");
  const cmpStatus = el("p", "st-status");
  cmpStatus.setAttribute("role", "status");
  const resultsBox = el("div", "st-results");
  resultsBox.hidden = true;
  s2.append(standing, independence, design.box, stretchBox.box, walksBox, varsBox, actions, todo, cmpStatus, resultsBox);

  function renderStanding() {
    standing.textContent = "";
    const items = [sentence("unit", SERVER_SENTENCES.UNIT_SENTENCE), choice.design === "paired" ? TEXT.pairsVariance : sentence("variance", SERVER_SENTENCES.VARIANCE_SENTENCE)];
    const intervals = resultShown && lastCrossChecked ? "" : intervalsSentence();
    if (intervals) items.push(intervals);
    for (const t of items) standing.appendChild(el("li", "", t));
  }

  // ---- the selection
  const names = () => displayNames(library, rid);
  const usedElsewhere = (value, except) => {
    const rids = choice.pairs.flatMap((p, i) => [[p.a, `${i}a`], [p.b, `${i}b`]]).filter(([r, k]) => r && k !== except).map(([r]) => r);
    return rids.includes(value);
  };

  function currentSelection() {
    const inA = [], inB = [];
    for (const e of library) {
      const g = choice.assign.get(e.rid);
      if (g === "a") inA.push(e.rid);
      else if (g === "b") inB.push(e.rid);
    }
    const chosen = varList.filter((v) => choice.vars.has(v.id) && v.poolable).map((v) => v.id);
    return { design: choice.design, groupA: inA, groupB: inB, pairs: choice.pairs, variables: chosen, stretch: choice.stretch, label: choice.label, ...limits() };
  }

  function renderGroups() {
    groupsList.textContent = "";
    const labels = names();
    library.forEach((entry, i) => {
      const li = el("li", "st-walk");
      const label = el$("span", "st-walkname", labels[i], `w${i}`);
      const select = el("select", "st-select");
      select.id = `${uid}-sel${i}`;
      select.setAttribute("aria-labelledby", label.id);
      select.dataset.rid = entry.rid;
      for (const [value, text] of [["", "Not used"], ["a", "Group A"], ["b", "Group B"]]) {
        const o = el("option", "", text);
        o.value = value;
        select.appendChild(o);
      }
      select.value = choice.assign.get(entry.rid) || "";
      select.addEventListener("change", () => {
        if (select.value) choice.assign.set(entry.rid, select.value); else choice.assign.delete(entry.rid);
        choiceChanged();
      });
      li.append(label, select);
      groupsList.appendChild(li);
    });
  }

  function pairSelect(index, side) {
    const labels = names();
    const sideName = side === "a" ? "A" : "B";
    const wrap = el("label", "st-pairfield");
    const caption = el("span", "st-pairlabel", `Walk for ${sideName}`);
    const select = el("select", "st-select");
    select.dataset.pair = String(index);
    select.dataset.side = side;
    const none = el("option", "", "Choose a walk");
    none.value = "";
    select.appendChild(none);
    library.forEach((entry, i) => {
      const o = el("option", "", labels[i]);
      o.value = entry.rid;
      o.disabled = usedElsewhere(entry.rid, `${index}${side}`);
      select.appendChild(o);
    });
    select.value = choice.pairs[index][side];
    select.addEventListener("change", () => {
      choice.pairs[index][side] = select.value;
      choiceChanged(true);
    });
    wrap.append(caption, select);
    return wrap;
  }

  function renderPairs(focusIndex = -1) {
    pairsList.textContent = "";
    choice.pairs.forEach((p, i) => {
      const li = el("li", "st-pair");
      const head = el("div", "st-pairhead");
      head.appendChild(el("span", "st-pairno", `Pair ${i + 1}`));
      const remove = button("Remove");
      remove.setAttribute("aria-label", `Remove pair ${i + 1}`);
      remove.addEventListener("click", () => {
        choice.pairs.splice(i, 1);
        if (!choice.pairs.length) choice.pairs.push({ a: "", b: "" });
        renderPairs();
        choiceChanged();
        addPair.focus({ preventScroll: true });
      });
      head.appendChild(remove);
      li.append(head, pairSelect(i, "a"), pairSelect(i, "b"));
      pairsList.appendChild(li);
    });
    if (focusIndex >= 0) {
      const first = pairsList.querySelector(`select[data-pair="${focusIndex}"]`);
      if (first) first.focus({ preventScroll: false });
    }
  }

  /** The options of the other pair lists change when a walk is taken (it may be in one pair only). */
  function refreshPairOptions() {
    for (const select of pairsList.querySelectorAll("select")) {
      const index = Number(select.dataset.pair), side = select.dataset.side;
      for (const o of select.options) if (o.value) o.disabled = usedElsewhere(o.value, `${index}${side}`);
    }
  }

  function renderVars() {
    varsList.textContent = "";
    varsWait.textContent = variablesState === "failed" ? TEXT.varsFailed : TEXT.varsWait;
    varsWait.hidden = varList.length > 0;
    varsNone.hidden = varList.length === 0;
    const groups = new Map();
    for (const v of varList) {
      if (!groups.has(v.group)) groups.set(v.group, []);
      groups.get(v.group).push(v);
    }
    let g = 0;
    for (const [group, list] of groups) {
      const box = el("div", "st-vargroup");
      box.setAttribute("role", "group");
      const title = el$("span", "st-vargroup-title", group, `vg${g++}`);
      box.setAttribute("aria-labelledby", title.id);
      box.appendChild(title);
      for (const v of list) {
        const lab = el("label", "st-var");
        const input = el("input");
        input.type = "checkbox";
        input.value = v.id;
        const off = !v.poolable;                                         // a measure that cannot be built from the stretches of a walk by one fixed rule: the server refuses it whatever the stretch
        input.checked = choice.vars.has(v.id) && !off;
        input.disabled = off;
        input.addEventListener("change", () => {
          if (input.checked) choice.vars.add(v.id); else choice.vars.delete(v.id);
          choiceChanged();
        });
        lab.append(input, el("span", "", `${v.unit ? `${v.name} (${v.unit})` : v.name}${off ? ` - ${TEXT.notOffered}` : ""}`));
        box.appendChild(lab);
      }
      varsList.appendChild(box);
    }
  }

  function updateVariables() {
    const list = buildVariableList(variablesAnswer, signalRows);
    const sig = JSON.stringify(list.map((v) => [v.id, v.name, v.unit, v.group, v.poolable]));
    if (sig === varSig) return;
    varSig = sig;
    varList = list;
    const known = new Set(list.map((v) => v.id));
    for (const id of [...choice.vars]) if (!known.has(id)) choice.vars.delete(id);
    renderVars();
    refreshTodo();
  }

  function refreshTodo() {
    const check = checkSelection(currentSelection());
    counts.textContent = libraryState === "ready" ? countsSentence(choice.design, check.counts) : "";
    todo.textContent = check.ok ? "" : `To compare you still need to: ${check.problems.join(" ")}`;
    todo.hidden = check.ok;
    refreshOnlyChosen();
    return check;
  }

  function showStale() {
    if (!resultShown) return;
    resultStale = true;
    resultsBox.dataset.stale = "true";
    cmpStatus.textContent = TEXT.stale;
  }

  function markStale() {
    choiceVersion += 1;
    showStale();
  }

  function choiceChanged(pairsOnly = false) {
    if (pairsOnly) refreshPairOptions();
    refreshTodo();
    markStale();
  }

  function showDesign() {
    const paired = choice.design === "paired";
    groupsList.hidden = paired;
    pairsBox.hidden = !paired;
    renderStanding();
    refreshTodo();
  }

  // ---- the labels of the marks
  function renderLabels() {
    labelSelect.textContent = "";
    const none = el("option", "", TEXT.labelChoose);
    none.value = "";
    labelSelect.appendChild(none);
    for (const l of labelChoicesList) {
      const o = el("option", "", l.text);
      o.value = l.label;
      labelSelect.appendChild(o);
    }
    labelSelect.value = labelChoicesList.some((l) => l.label === choice.label) ? choice.label : "";
    choice.label = labelSelect.value;
    labelField.hidden = labelsState !== "ready" || !labelChoicesList.length;
    labelsStatus.textContent = labelsState === "loading" ? TEXT.labelsLoading
      : labelsState === "failed" ? labelsError || TEXT.labelsFailed
        : labelsState === "ready" ? `${labelChoicesList.length ? "" : `${TEXT.labelsNone} `}${labelsNote}`.trim() : "";
    labelsButton.disabled = labelsState === "loading";
  }
  labelSelect.addEventListener("change", () => {
    choice.label = labelSelect.value;
    choiceChanged();
  });
  labelsButton.addEventListener("click", async () => {
    if (labelsState === "loading" || destroyed) return;
    labelsState = "loading";
    renderLabels();
    try {
      const answer = await ctx.api.getJson("api/stats/labels");
      if (destroyed) return;
      labelChoicesList = labelChoices(answer);
      labelsNote = isText(answer && answer.note) ? answer.note.trim() : "";
      labelsState = "ready";
    } catch (e) {
      if (destroyed) return;
      labelsState = "failed";
      labelsError = e && e.name === "ApiError" ? plainError(e) : "";
    }
    renderLabels();
    refreshTodo();
  });

  addPair.addEventListener("click", () => {
    choice.pairs.push({ a: "", b: "" });
    renderPairs(choice.pairs.length - 1);
    choiceChanged();
  });
  clearWalks.addEventListener("click", () => {
    choice.assign.clear();
    choice.pairs = [{ a: "", b: "" }];
    renderGroups();
    renderPairs();
    choiceChanged();
  });
  varsNone.addEventListener("click", () => {
    choice.vars.clear();
    for (const input of varsList.querySelectorAll("input")) input.checked = false;
    choiceChanged();
  });

  async function loadLibrary() {
    libraryState = "loading";
    libraryNote.textContent = "";
    libraryRetry.hidden = true;
    let list;
    try {
      list = await ctx.api.getJson("api/library");
    } catch (e) {
      if (destroyed) return;
      libraryState = "failed";
      libraryNote.textContent = isStaleError(e) ? plainError(e) : TEXT.libraryFailed;
      libraryRetry.hidden = isStaleError(e);
      refreshTodo();
      return;
    }
    if (destroyed) return;
    library = asList(list).filter((e) => e && typeof e.rid === "string").map((e) => ({ rid: e.rid, label: isText(e.label) ? e.label : "Recording" }));
    libraryState = library.length ? "ready" : "empty";
    libraryNote.textContent = library.length ? "" : TEXT.noLibrary;
    renderGroups();
    renderPairs();
    showDesign();
    renderAllWalks();
  }
  libraryRetry.addEventListener("click", loadLibrary);

  async function loadVariables() {
    variablesState = "loading";
    try {
      variablesAnswer = await ctx.api.getJson("api/stats/variables");
      variablesState = "ready";
    } catch (e) {
      if (destroyed) return;
      variablesState = "failed";
      variablesAnswer = null;
    }
    if (destroyed) return;
    varSig = "";
    updateVariables();
    renderVars();
    renderStanding();
    renderAllWalks();
  }

  // ---- the comparison
  function setComparing(on) {
    comparing = on;
    compareButton.disabled = on;
    cancelButton.hidden = !on;
    resultsBox.setAttribute("aria-busy", String(on));
    if (on) cmpStatus.textContent = TEXT.working;
  }

  function renderValues(card) {
    const details = el("details", "st-values");
    details.appendChild(el("summary", "", `Value of each walk (${card.values.length})`));
    const t = el("table", "mt-table st-valuetable");
    t.setAttribute("aria-label", `${card.name}: the value of each walk`);
    const head = el("thead");
    const hr = el("tr");
    for (const name of ["Walk", "Side", "Value"]) {
      const th = el("th", name === "Value" ? "mt-num" : "", name);
      th.scope = "col";
      hr.appendChild(th);
    }
    head.appendChild(hr);
    const body = el("tbody");
    for (const v of card.values) {
      const tr = el("tr");
      const th = el("th", "", v.walk);
      th.scope = "row";
      tr.append(th, el("td", "", v.side), el("td", `mt-num ${v.value === NO_DATA ? "mt-nodata" : "mt-value"}`, v.value));
      body.appendChild(tr);
    }
    t.append(head, body);
    details.appendChild(scrollBox(t, `${card.name}: value of each walk (scrolls sideways when it is wide)`));
    return details;
  }

  function renderCard(card, kind, index) {
    const sec = el("section", "st-card");
    const h = el$("h5", "st-card-title", card.unit ? `${card.name} (${card.unit})` : card.name, `c${index}`);
    sec.setAttribute("aria-labelledby", h.id);
    sec.dataset.id = card.id;
    sec.appendChild(h);
    if (card.state !== "ok") {
      sec.dataset.state = card.state;
      sec.appendChild(el("p", "st-error", card.error));
      if (card.values.length) sec.appendChild(renderValues(card));
      return sec;
    }
    sec.dataset.tier = card.tier || "unknown";
    const tier = el("p", "st-tier");
    tier.append(el("strong", "", card.tierTitle), " ", card.tierSentence);
    sec.appendChild(tier);
    if (card.pProblem) sec.appendChild(el("p", "st-note", TEXT.pInconsistent));
    const g = el("table", "mt-table st-groups");
    g.setAttribute("aria-label", `${card.name}: the two ${kind === "paired" ? "sides of the pairs" : "groups"}`);
    const head = el("thead");
    const hr = el("tr");
    for (const name of [kind === "paired" ? "Side" : "Group", "Walks", "Mean", "SD", "Median", "Lowest", "Highest"]) {
      const th = el("th", name === "Group" || name === "Side" ? "" : "mt-num", name);
      th.scope = "col";
      hr.appendChild(th);
    }
    head.appendChild(hr);
    const body = el("tbody");
    for (const row of card.groups) {
      const tr = el("tr");
      const th = el("th", "", row.name);
      th.scope = "row";
      tr.appendChild(th);
      for (const key of ["n", "mean", "sd", "median", "min", "max"]) tr.appendChild(el("td", `mt-num ${row[key] === NO_DATA ? "mt-nodata" : "mt-value"}`, row[key]));
      body.appendChild(tr);
    }
    g.append(head, body);
    sec.appendChild(scrollBox(g, `${card.name}: numbers of the two ${kind === "paired" ? "sides" : "groups"} (scrolls sideways when it is wide)`));
    if (card.leftOut) sec.appendChild(el("p", "st-hint", card.leftOut));
    if (card.rows.length) {
      const t = el("table", "mt-table st-numbers");
      t.setAttribute("aria-label", `${card.name}: difference and effect size`);
      const tb = el("tbody");
      for (const row of card.rows) {
        const tr = el("tr");
        const th = el("th", "", row.label);
        th.scope = "row";
        tr.append(th, el("td", `mt-value${row.text === "not computed" ? " mt-nodata" : ""}`, row.text));
        tb.appendChild(tr);
      }
      t.appendChild(tb);
      sec.appendChild(t);
    }
    if (card.notes.length) {
      const ul = el("ul", "st-card-notes");
      for (const n of card.notes) ul.appendChild(el("li", "", n));
      sec.appendChild(ul);
    }
    if (card.values.length) sec.appendChild(renderValues(card));
    return sec;
  }

  function listBox(cls, title, items) {
    const box = el("section", cls);
    box.setAttribute("aria-label", title);
    box.appendChild(el("p", "st-method-title", title));
    const ul = el("ul");
    for (const s of items) ul.appendChild(el("li", "", s));
    box.appendChild(ul);
    return box;
  }

  function renderResults(answer, request) {
    const model = buildResultModel(answer, request);
    lastCrossChecked = model.crossChecked;
    resultsBox.textContent = "";
    delete resultsBox.dataset.stale;
    resultStale = false;
    resultShown = true;
    resultsBox.hidden = false;
    renderStanding();
    if (model.malformed) {
      resultsBox.appendChild(el("p", "st-error", TEXT.noAnswerShape));
      return model;
    }
    const heading = el$("h4", "st-subtitle", TEXT.resultsTitle, "results");
    heading.tabIndex = -1;
    resultsBox.appendChild(heading);
    if (model.warnings.length) {
      const warn = listBox("st-warnings", TEXT.warningsTitle, model.warnings);
      warn.querySelector(".st-method-title").className = "st-warnings-title";
      resultsBox.appendChild(warn);
    }
    resultsBox.appendChild(listBox("st-method", TEXT.methodTitle, model.statements));
    if (!model.cards.length) resultsBox.appendChild(el("p", "mt-nodata", "The answer holds no measure."));
    model.cards.forEach((card, i) => resultsBox.appendChild(renderCard(card, model.design, i)));
    if (model.sharedNotes.length) resultsBox.appendChild(listBox("st-shared", TEXT.notesTitle, model.sharedNotes));
    if (model.walkNotes.length) resultsBox.appendChild(listBox("st-shared st-walknotes", TEXT.walkNotesTitle, model.walkNotes.map((n) => `${n.walk}: ${n.text}`)));
    resultsBox.appendChild(listBox("st-read", TEXT.readTitle, TEXT.read));
    return model;
  }

  async function runCompare() {
    if (comparing || destroyed) return;
    const sel = currentSelection();
    const check = refreshTodo();
    if (!check.ok) {
      cmpStatus.textContent = `Not yet. ${check.problems.join(" ")}`;
      return;
    }
    const body = buildCompareBody({ ...sel, pairs: check.pairs, label: sel.stretch === "label" ? sel.label : "", style: choice.style });
    const request = { design: sel.design, nA: sel.groupA.length, nB: sel.groupB.length, nPairs: check.pairs.length, sentences: sentences() };
    const mine = ++compareGen;
    const version = choiceVersion;                                       // the choices this request answers
    setComparing(true);
    try {
      const answer = await ctx.api.postJson("api/stats/compare", body);
      if (mine !== compareGen || destroyed) return;
      cmpStatus.textContent = "";
      delete cmpStatus.dataset.state;
      renderResults(answer, request);
      if (choiceVersion !== version) showStale();                        // a choice (or a clock) changed while the walks were being worked out: this result is already out of date
      const h = resultsBox.querySelector("h4");
      if (h) h.focus();
    } catch (e) {
      if (mine !== compareGen || destroyed) return;
      cmpStatus.textContent = computeErrorText(e);
      cmpStatus.dataset.state = "error";
    } finally {
      if (mine === compareGen) setComparing(false);
    }
  }
  compareButton.addEventListener("click", runCompare);
  cancelButton.addEventListener("click", () => {
    compareGen += 1;
    setComparing(false);
    cmpStatus.textContent = TEXT.stopped;
  });

  // =========================================================== 3. download
  const s3 = section(TEXT.downloadTitle, "h3", TEXT.downloadLead);
  const styleBox = radios(TEXT.styleLegend, "style", [["csv", TEXT.styleCsv, ""], ["excel_de", TEXT.styleDe, ""]], choice.style, (v) => {
    choice.style = v;
    prefs.set(STYLE_KEY, v);
  });
  const nameBox = el("label", "st-choice");
  const nameInput = el("input");
  nameInput.type = "checkbox";
  const nameText = el("span", "st-choice-text");
  nameText.append(el("span", "st-choice-label", TEXT.withoutNames), el("span", "st-hint", TEXT.withoutNamesHint));
  nameBox.append(nameInput, nameText);
  nameInput.addEventListener("change", () => { choice.withoutNames = nameInput.checked; });
  const contents = el("p", "st-caveat", TEXT.contents);
  const where = el("p", "mt-small", TEXT.where);
  const excelLimit = el("p", "mt-small", TEXT.excelLimit);
  const dlStatus = el("p", "st-status");
  dlStatus.setAttribute("role", "status");

  const walkFiles = el("div", "st-files");
  const walkHead = el$("h4", "st-subtitle", TEXT.thisWalkTitle, "dlwalk");
  const walkLead = el("p", "st-hint", TEXT.thisWalkLead);
  const segLine = el("p", "st-hint");
  segLine.hidden = true;
  const areasLine = el("p", "st-hint");
  areasLine.hidden = true;
  const walkList = el("ul", "st-filelist");
  walkList.setAttribute("aria-labelledby", walkHead.id);
  walkFiles.append(walkHead, walkLead, segLine, areasLine, walkList);

  const allFiles = el("div", "st-files");
  const allHead = el$("h4", "st-subtitle", TEXT.allTitle, "dlall");
  const allLead = el("p", "st-hint");
  const workLine = el("p", "st-hint");
  const onlyBox = el("label", "st-choice");
  const onlyInput = el("input");
  onlyInput.type = "checkbox";
  const onlyText = el("span", "st-choice-text");
  const onlyHint = el("span", "st-hint", TEXT.onlyChosenNeed);
  onlyText.append(el("span", "st-choice-label", TEXT.onlyChosen), onlyHint);
  onlyBox.append(onlyInput, onlyText);
  onlyInput.addEventListener("change", () => { choice.onlyChosen = onlyInput.checked; });
  const openRow = el("div", "st-actions");
  const openButton = button(TEXT.openAll);
  const openCancel = button(TEXT.cancel);
  openCancel.hidden = true;
  openRow.append(openButton, openCancel);
  const progress = el("progress", "st-progress");
  progress.max = 1;
  progress.value = 0;
  progress.hidden = true;
  progress.setAttribute("aria-label", "How many recordings are open");
  const openStatus = el("p", "st-status");
  openStatus.setAttribute("role", "status");
  const failedBox = el("div", "st-failed");
  failedBox.hidden = true;
  const allList = el("ul", "st-filelist");
  allList.setAttribute("aria-labelledby", allHead.id);
  allFiles.append(allHead, allLead, workLine, onlyBox, openRow, progress, openStatus, failedBox, allList);
  s3.append(styleBox.box, nameBox, contents, where, excelLimit, walkFiles, allFiles, dlStatus);

  /** The walks of the comparison as two lists for the files: group A and group B (two groups), or the first and the second walk of each complete pair (pairs). */
  function chosenSides() {
    if (choice.design === "paired") {
      const done = choice.pairs.filter((p) => p.a && p.b);
      return { a: done.map((p) => p.a), b: done.map((p) => p.b) };
    }
    const sel = currentSelection();
    return { a: sel.groupA, b: sel.groupB };
  }

  /** The option "only the walks of the comparison" can be used only while both sides have a walk (two groups, or at least one complete pair). */
  function refreshOnlyChosen() {
    const sides = chosenSides();
    const usable = sides.a.length > 0 && sides.b.length > 0;
    onlyInput.disabled = !usable;
    if (!usable) { onlyInput.checked = false; choice.onlyChosen = false; }
    onlyHint.textContent = choice.design === "paired" ? TEXT.onlyChosenNeedPairs : TEXT.onlyChosenNeed;
    onlyHint.hidden = usable;
  }

  const fileButtons = { walk: [], all: [] };
  for (const [scope, list] of [["walk", walkList], ["all", allList]]) {
    for (const item of FILES) {
      const li = el("li", "st-file");
      const b = button(item.label);
      const hint = el$("span", "st-hint", item.hint, `hint-${scope}-${item.key}`);
      b.setAttribute("aria-describedby", hint.id);
      b.dataset.file = item.key;
      b.dataset.scope = scope;
      if (scope === "all") b.disabled = true;
      b.addEventListener("click", () => download(scope, item, b));
      li.append(b, hint);
      list.appendChild(li);
      fileButtons[scope].push(b);
    }
  }

  function setDownloadStatus(text, isError = false) {
    dlStatus.textContent = text;
    if (isError) dlStatus.dataset.state = "error"; else delete dlStatus.dataset.state;
  }

  async function download(scope, item, b) {
    if (destroyed) return;
    if (scope === "all" && library.length > limits().maxWalks && !choice.onlyChosen) {         // the server refuses the files of ALL walks above the limit
      setDownloadStatus(TEXT.tooManyNeed(limits().maxWalks), true);
      return;
    }
    b.disabled = true;
    setDownloadStatus(TEXT.making);
    try {
      const sides = chosenSides();
      const path = exportPath(scope, rid, item, { style: choice.style, withoutNames: choice.withoutNames, groupA: choice.onlyChosen ? sides.a : [], groupB: choice.onlyChosen ? sides.b : [] });
      const buffer = await ctx.api.getBin(path);
      if (destroyed) return;
      const url = URL.createObjectURL(new Blob([buffer], { type: item.type }));
      const a = doc.createElement("a");
      a.href = url;
      a.download = exportFileName(scope, item, choice.style);
      a.hidden = true;
      doc.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      setDownloadStatus(TEXT.saved);
      say(TEXT.saved);
    } catch (e) {
      if (destroyed) return;
      setDownloadStatus(e && e.name === "ApiError" ? plainError(e) : TEXT.downloadFailed, true);
    } finally {
      if (!destroyed) b.disabled = scope === "all" ? !allReady : false;
    }
  }

  function updateSegments() {
    const text = segmentsSentence(lastModel);
    segLine.textContent = text;
    segLine.hidden = !text;
    areasLine.textContent = lastModel && lastModel.areas ? TEXT.areasInFiles : "";
    areasLine.hidden = !(lastModel && lastModel.areas);
  }

  function updateWork() {
    const walks = Math.min(library.length, limits().maxWalks);
    workLine.textContent = workSentence({ walks: walks || limits().maxWalks, maxSegments: lastModel ? lastModel.maxSegments : null, perStretch: lastModel ? lastModel.numbers.length : null });
  }

  // ---- the progress pass: open every recording, one after the other, before the files for all walks
  function renderAllWalks() {
    const n = Math.min(library.length, limits().maxWalks);
    const tooMany = library.length > limits().maxWalks;           // the server refuses the files of ALL walks above the limit: the walks have to be chosen
    const text = !library.length ? TEXT.noLibrary
      : tooMany ? `${TEXT.tooMany(library.length)} ${TEXT.openLead}`
        : `The files for all walks use every recording in the list (${library.length}). ${TEXT.openLead}`;
    allLead.textContent = text;
    openButton.disabled = opening || !n;
    updateWork();
  }

  function setAllReady(on) {
    allReady = on;
    for (const b of fileButtons.all) b.disabled = !on;
  }

  function showFailed() {
    failedBox.textContent = "";
    failedBox.hidden = failedOpen.length === 0;
    if (!failedOpen.length) return;
    failedBox.appendChild(el("p", "st-method-title", TEXT.failedTitle));
    const ul = el("ul");
    for (const f of failedOpen) ul.appendChild(el("li", "", `${f.name}: ${f.reason}`));
    failedBox.appendChild(ul);
  }

  async function openAll() {
    if (opening || destroyed || !library.length) return;
    const max = limits().maxWalks;
    let entries = library.slice(0, max);
    let labels = names();
    if (library.length > max) {                                         // too many for one set of files: only the walks chosen in the comparison are opened (and exported)
      const sides = chosenSides();
      const wanted = new Set([...sides.a, ...sides.b]);
      const picked = library.map((e, i) => ({ e, label: labels[i] })).filter((x) => wanted.has(x.e.rid));
      if (!choice.onlyChosen || !picked.length || picked.length > max) {
        openStatus.textContent = TEXT.tooManyNeed(max);
        return;
      }
      entries = picked.map((x) => x.e);
      labels = picked.map((x) => x.label);
    }
    const mine = ++openGen;
    opening = true;
    setAllReady(false);
    failedOpen = [];
    openedCount = 0;
    showFailed();
    openButton.disabled = true;
    openCancel.hidden = false;
    progress.hidden = false;
    progress.value = 0;
    let stale = false;
    for (let i = 0; i < entries.length; i++) {
      if (mine !== openGen || destroyed) return;
      openStatus.textContent = `Opening recording ${i + 1} of ${entries.length} ...`;
      if (entries[i].rid !== rid) {                                       // this recording is open already
        try {
          await ctx.api.getJson(`api/rec/${entries[i].rid}/session`);
        } catch (e) {
          if (mine !== openGen || destroyed) return;
          if (isStaleError(e)) { openStatus.textContent = plainError(e); stale = true; break; }
          failedOpen.push({ name: labels[i], reason: plainError(e) });
          showFailed();
          progress.value = (i + 1) / entries.length;
          continue;
        }
        if (mine !== openGen || destroyed) return;
      }
      openedCount += 1;
      progress.value = (i + 1) / entries.length;
    }
    if (mine !== openGen || destroyed) return;
    opening = false;
    openCancel.hidden = true;
    openButton.disabled = false;
    if (stale) { progress.hidden = true; return; }
    if (openedCount === 0) openStatus.textContent = TEXT.noneOpened;
    else {
      setAllReady(true);
      openStatus.textContent = failedOpen.length ? `${openedCount} of ${entries.length} recordings are open. The ones listed below stay in the files for all walks, with empty numbers.` : `All ${entries.length} recordings are open. You can download the files for all walks.`;
    }
  }
  openButton.addEventListener("click", openAll);
  openCancel.addEventListener("click", () => {
    openGen += 1;
    opening = false;
    openCancel.hidden = true;
    openButton.disabled = false;
    progress.hidden = true;
    setAllReady(false);
    openStatus.textContent = TEXT.openStopped;
  });

  // =========================================================== joining the parts
  root.append(s1, s2, s3);
  if (wantsPhysio(ctx.session)) {                        // dormant otherwise: nothing in the page, no question to the server, not even the file of the section
    import("./statistics_physio.js").then((m) => { if (!destroyed) physio = m.mountPhysio(root, ctx, { rid, getSegment: () => picker.get(), anchor: s1 }); })
      .catch((e) => console.error("GazeWake: the section for skin conductance and beat intervals could not start", e));
  }
  renderStanding();
  renderLabels();
  showDesign();
  renderAllWalks();
  const onReloaded = () => { requester.request(); markStale(); };           // the user moved a clock (Alignment tab): the numbers change
  ctx.bus.addEventListener("data:reloaded", onReloaded);
  requester.setVisible(!host.closest("[hidden]"));
  requester.request();
  loadLibrary();
  loadVariables();

  return {
    resize() { /* the layout is fluid */ },
    onShow() { requester.setVisible(true); },
    onHide() { requester.setVisible(false); },
    state() {
      return {
        available: true, design: choice.design, stretch: choice.stretch, label: choice.label, style: choice.style, libraryState, variablesState, library: library.map((e) => e.rid),
        vars: [...choice.vars], varList: varList.map((v) => v.id), comparing, resultShown, resultStale, opening, allReady, openedCount, failedOpen: failedOpen.map((f) => f.name),
        labelsState, selection: currentSelection(), physio: physio ? physio.state() : null,
      };
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      compareGen += 1;
      openGen += 1;
      requester.destroy();
      ctx.bus.removeEventListener("data:reloaded", onReloaded);
      if (physio) physio.destroy();
      picker.destroy();
      root.remove();
    },
  };
}
