// Cases for the "Live" tab (gazewake/web/js/live.js, docs/FEATURES_SPEC.md, Live). They run in the browser, driven by the page of the harness (selftest/live.js and live.html; the cases build
// their own hosts, so the page needs no skeleton of the viewer, only the style sheets of app.css, tracks.css, map.css and analysis.css), and use a FAKE server (makeWorld below) that
// answers the routes of gazewake/api_live.py in the shapes that contract_live.py writes out, so that every answer, delay and failure is under the case's control. The fake refuses what the
// real server refuses (a poll body with a field it does not know, a float for a cursor, more than eight sources: a violation that fails the case). Time is MANUAL: the fake's clock moves
// only when a case moves it (world.advance), and the tab's timers are a list that a case fires (manualTimers): no case waits for a timer to run out, no case measures a duration.
// Every expected number is worked out by hand in the comment beside it. The lines of the charts are checked on a RECORDING of the drawing calls (spyCanvases): which strokes the tab asked
// for, at which pixels, never by reading the picture back.
//
//   import { cases, runCases, collectedTexts, scenes } from "./live_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("gap") runs the cases whose name contains the text)
//
// The cases start with the pure functions (no page needed), then the tab against the fake server, and, as the last case, the wording of everything the tab showed in all the cases before it.
import * as L from "../js/live.js";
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
function near(actual, expected, tol, what) {
  if (!(Math.abs(actual - expected) <= tol)) throw new Error(`${what}: expected ${expected} (within ${tol}), got ${actual}`);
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
const lcg = (seed) => { let s = seed >>> 0; return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; }; };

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

// What the tab must never say (whole words, any case). The driver lints the same texts again with tests/contract.py (feelings, stress, arousal and so on).
const FORBIDDEN = [
  ["an inner state of a person", /\b(?:emotion\w*|feel\w*|felt|mood\w*|stress\w*|anxi\w*|arousal|happy|sad|nervous\w*|afraid|scared)\b/i],
  ["a claim about a time or a sensor", /\b(?:exact(?:ly)?|precise(?:ly)?|accurate(?:ly)?|accuracy|precision|perfect(?:ly)?|guarantee\w*|proves?|proof|verified)\b/i],
  ["a verdict about a person's attention", /\b(?:attention|attentive|interest(?:ed|ing)?|engag\w*|notic\w*|aware\w*|distract\w*)\b/i],
  ["a sum of uncertainties", /\b(?:total|combined|overall|altogether)\b|\u00b1|\+\/-|\bplus or minus\b/i],
  ["a claim that a named device or product works", /\b(?:works? with|supports?|compatible|neon|pupil|empatica|polar|garmin|shimmer|muse|tobii|lsl|bluetooth le)\b/i],
];
const forbiddenIn = (list) => list.flatMap((t) => FORBIDDEN.filter(([, re]) => re.test(t)).map(([name]) => `${name}: ${t.slice(0, 90)}`));
const LEAK = /(?:[A-Za-z]:[\\/]|\\\\|%[A-Za-z]+%|\/Users\/|(?:\d{1,3}\.){3}\d{1,3}|\bCOM\d{1,3}\b|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i;

// ================================================================= the made-up world: the sources, the recording, the sessions

const RID = "0123456789abcdef";
const POLL_VALUES_MAX = 100000;
const BANNER_SERVER = "Some sources here are made-up or not yet tested with a real device. Timing and values may be wrong. Do not rely on them for a real study until the owner has checked them.";
const KIND = {
  simulated: { title: "Made-up test data", network: "No connection of any kind.", status: "synthetic", text: "Made-up data from GazeWake's own test generator. It stands for no real device." },
  serial: { title: "Serial cable connection", network: "No network connection: the cable port of this PC is used.", status: "unverified", text: "Not yet tested with a real device. Timing and values may be wrong." },
  tcp_lines: { title: "Lines of numbers over the local network", network: "GazeWake connects only to an address on this PC or its local network, and checks the address itself before it connects.", status: "unverified", text: "Not yet tested with a real device. Timing and values may be wrong." },
  lsl: { title: "Lab streaming connection", network: "The streaming library opens its own network connections and listens on the local network to find streams. GazeWake does not check them.", status: "unverified", text: "Not yet tested with a real device. Timing and values may be wrong." },
};
const STATE_TEXT = {
  idle: "Not started.", connecting: "Connecting to the source.", connected: "Connected. No values have arrived yet.", receiving: "Receiving values.",
  stalled: "Connected, but no values have arrived for a while.", reconnecting: "The connection is down. GazeWake tries again after a short wait.", stopping: "Stopping.", stopped: "Stopped.",
  failed: "This source could not be started, or it can no longer go on.",
};
const GAP_TEXT = {
  disconnect: "The connection to the source was lost; no values arrived in between.", restart: "The source's own counter started again from a low number, so the source may have been restarted.",
  stall: "The source stayed connected but sent nothing for a while.", seq_gap: "Some numbered values did not arrive: the source's own counter skipped.", time_gap: "Values arrived later than expected, and some may be missing.",
};
const CH = (n, unit = "a.u.") => Array.from({ length: n }, (_, i) => ({ id: `c${i + 1}`, label: `Wave ${String.fromCharCode(65 + (i % 26))}${i >= 26 ? i : ""}`, unit }));

/** The made-up sources of the cases: id, kind, label (the owner's), channels, rate. At 50 values a second one value is 20 ms. */
const DEFS = {
  sine: { id: "sine", kind: "simulated", label: "Test sine", channels: CH(2), rateHz: 50, capacity: 6000 },
  belt: { id: "belt", kind: "serial", label: "Chest belt", channels: [{ id: "c1", label: "Heart rate", unit: "beats per minute" }, { id: "c2", label: "Interval", unit: "ms" }], rateHz: 10, capacity: 2000 },
  wide: { id: "wide", kind: "simulated", label: "Ten waves", channels: CH(10), rateHz: 20, capacity: 2400 },
  net: { id: "net", kind: "tcp_lines", label: "Wi-Fi board", channels: CH(1, "V"), rateHz: 25, capacity: 3000 },
};

/**
 * The fake of api_live.py. `calls` is every request (method, path, the body as sent); `violations` is every request that the real server would refuse or that nobody expects.
 * opts: sources (the ids of DEFS that live.json lists), config ({state, text, problems}), banner (null: the server sends none), capacity (rows a source keeps), sessions (summaries), freeMb.
 * world.advance(ms) moves the clock and makes the rows of the running sources; world.dropRows / stall / flag / nulls make the faults of the cases.
 */
function makeWorld(a, opts = {}) {
  const w = {
    now: opts.start ?? 5000, calls: [], violations: [], held: new Map(), failNext: new Map(), bannerText: opts.banner === undefined ? BANNER_SERVER : opts.banner,
    config: opts.config || { state: "ok", text: "Live input lists sources.", problems: [] }, recording: null, sessions: [], recStart: 0, lowDisk: null, freeMb: opts.freeMb ?? 40000, notes: [],
    rebuildWarnings: [], busyReload: false, produced: new Map(), sourcesOverride: null, replays: new Map(), nextRebuildState: "closed", sessionSeq: 0,
  };
  const ids = opts.sources || ["sine", "belt"];
  w.sources = new Map(ids.map((id) => [id, makeSource({ ...DEFS[id], ...(opts.capacity ? { capacity: opts.capacity } : {}), ...((opts.defs || {})[id] || {}) })]));
  for (const s of opts.sessions || []) w.sessions.push(s);

  function makeSource(def) {
    const n = def.channels.length;
    return {
      def, running: false, state: "idle", run: 0, nextSeq: 0, oldest: 0, cap: def.capacity, period: 1000 / def.rateHz, start: 0, due: 0, lastRowAt: null,
      t: new Float64Array(def.capacity), v: new Float64Array(def.capacity * n), flags: new Uint8Array(def.capacity), gaps: [], gapsOldest: 0, pendingGap: null,
      pendingFlags: [], nullAt: new Set(), counters: { rows: 0, repaired: 0, duplicate: 0, late: 0, nonfinite: 0, rejected: 0, gaps: 0, missing: 0 }, lastT: null, attempt: 0, jitter: null,
    };
  }
  const value = (src, c, k) => Math.sin(2 * Math.PI * k * (c + 1) / src.def.rateHz / 4) * (c + 1) + 10 * c;       // channel c: amplitude c+1, offset 10c, c+1 quarter-hertz waves
  w.value = value;

  // ---- time: rows are made at start + k periods
  w.advance = (ms) => {
    w.now += ms;
    for (const src of w.sources.values()) if (src.running) produce(src);
  };
  function produce(src) {
    const target = Math.floor((w.now - src.start) / src.period + 1e-9);
    while (src.due < target) {
      src.due++;
      const k = src.due;
      if (src.skipUntil !== undefined && k <= src.skipUntil) continue;
      const jitter = src.jitter ? (src.jitter(k) - 0.5) * 0.4 * src.period : 0;           // plus or minus 20 % of a period
      pushRow(src, src.start + k * src.period + jitter, k);
    }
  }
  function pushRow(src, t, k) {
    const slot = src.nextSeq % src.cap;
    const n = src.def.channels.length;
    src.t[slot] = t;
    for (let c = 0; c < n; c++) src.v[slot * n + c] = src.nullAt.has(`${c}:${k}`) ? NaN : value(src, c, k);
    const f = src.pendingFlags.length ? src.pendingFlags.shift() : 0;
    src.flags[slot] = f;
    if (src.pendingGap) {
      const g = src.pendingGap;
      src.pendingGap = null;
      src.gaps.push({ kind: g.kind, t0: src.lastT, t1: t, missing: g.missing, text: GAP_TEXT[g.kind] });
      src.counters.gaps++;
      src.counters.missing += g.missing || 0;
    }
    src.nextSeq++;
    src.lastT = t;
    src.lastRowAt = w.now;
    src.counters.rows++;
    if (src.nextSeq - src.oldest > src.cap) src.oldest = src.nextSeq - src.cap;
    w.produced.set(src.def.id, (w.produced.get(src.def.id) || 0) + 1);
  }
  /** The next `n` rows never arrive (a dropped block): the gap is reported when the next row comes. */
  w.dropRows = (id, n) => { const s = w.sources.get(id); s.skipUntil = s.due + n; s.pendingGap = { kind: "seq_gap", missing: n }; };
  /** Nothing arrives for `ms` while the source stays connected (a stall), then rows come again. */
  w.stall = (id, ms) => { const s = w.sources.get(id); s.skipUntil = s.due + Math.round(ms / s.period); s.pendingGap = { kind: "stall", missing: Math.round(ms / s.period) }; };
  /** The next rows carry these flag bits (2 repeated, 4 late). */
  w.flag = (id, bits) => { w.sources.get(id).pendingFlags.push(...bits); };
  w.jitter = (id, seed) => { const r = lcg(seed); w.sources.get(id).jitter = () => r(); };
  w.start = (id) => { const s = w.sources.get(id); if (s.running) return; s.running = true; s.state = "receiving"; s.run++; s.nextSeq = 0; s.oldest = 0; s.gaps = []; s.gapsOldest = 0; s.start = w.now; s.due = 0; s.lastT = null; s.counters = { rows: 0, repaired: 0, duplicate: 0, late: 0, nonfinite: 0, rejected: 0, gaps: 0, missing: 0 }; };
  w.stop = (id) => { const s = w.sources.get(id); s.running = false; s.state = "stopped"; };

  // ---- the documents
  const sourceDoc = (src) => {
    const d = src.def;
    const k = KIND[d.kind];
    return {
      id: d.id, kind: d.kind, label: d.label, kind_info: { kind: d.kind, title: k.title, simulated: d.kind === "simulated", verification: { status: k.status, verified: d.kind === "simulated", text: k.text }, network: k.network },
      channels: clone(d.channels), rate_hz: d.rateHz, stall_s: 2, state: src.state, state_text: STATE_TEXT[src.state], running: src.running, run: src.run, attempt: src.attempt, problem: null, last_error: null,
      retry_in_s: null, silence_s: src.lastRowAt === null ? null : Math.max(0, (w.now - src.lastRowAt) / 1000), measured_hz: src.running && src.counters.rows > 2 ? d.rateHz : null, time_basis: "arrival",
      counters: { ...src.counters }, source_counters: {}, next_seq: src.nextSeq, gaps_next_seq: src.gaps.length + src.gapsOldest, capacity: src.cap, in_recording: !!w.recording && w.recording.sources.includes(d.id),
    };
  };
  w.sourceDoc = (id) => sourceDoc(w.sources.get(id));
  const recordingDoc = () => {
    if (!w.recording) return null;
    const r = w.recording;
    if (w.lowDisk && r.haltedAt === undefined) r.haltedAt = w.now;                  // the server's elapsed time stops where the recording stopped itself
    if (!w.lowDisk) r.haltedAt = undefined;
    const elapsed = ((r.haltedAt === undefined ? w.now : r.haltedAt) - r.startedAt) / 1000;
    return {
      id: r.id, state: w.lowDisk ? "halted" : "recording", label: r.label, problem: w.lowDisk, started_ms: r.startedAt, elapsed_s: elapsed, bytes_saved: Math.round(elapsed * 4096), bytes_waiting: 512, free_mb: w.freeMb,
      rows_not_saved: 0, streams: Object.fromEntries(r.sources.map((id) => [id, { rows: w.sources.get(id).counters.rows, gaps: w.sources.get(id).counters.gaps, rows_not_saved: 0, last_ms: w.now }])), sources: [...r.sources],
    };
  };
  w.recordingDoc = recordingDoc;
  const statusDoc = () => ({
    version: 1, config: clone(w.config), banner: w.sources.size ? w.bannerText : null, t0_ns: w.t0ns || "1700000000000000000", now_ms: w.now, sources: [...w.sources.values()].map(sourceDoc), recording: recordingDoc(), last_session: null,
    limits: { max_sources: 8, max_channels: 60, poll_default: 1000, poll_max: 2000, poll_values_max: POLL_VALUES_MAX, poll_streams_max: 8, gaps_per_poll: 200, poll_interval_ms: 250, label_max: 60, disk_start_mb: 500, disk_stop_mb: 200,
      shift_limit_s: 3600, sessions_listed: 200, flag_bits: { repaired: 1, duplicate: 2, late: 4, nonfinite: 8 }, gap_kinds: Object.keys(GAP_TEXT) },
  });
  w.statusDoc = statusDoc;

  /** The poll as api_live.parse_poll and live_hub read it (the same refusals, the same ring rules). */
  function pollDoc(body) {
    if (!body || typeof body !== "object" || Array.isArray(body) || Object.keys(body).some((k) => !["streams", "max"].includes(k)) || !body.streams || typeof body.streams !== "object" || Array.isArray(body.streams)) return bad("bad_poll", "The request for new values does not have the shape GazeWake expects. Reload the page and try again.");
    const streams = body.streams;
    if (Object.keys(streams).length > 8) return bad("too_many_streams", "One request can ask for at most 8 sources.");
    const max = body.max === undefined ? 1000 : body.max;
    if (!Number.isInteger(max) || max < 1 || max > 2000) return bad("bad_max", "The number of rows asked for must be a whole number from 1 to 2,000.");
    const whole = (x) => Number.isInteger(x) && x >= 0 && x <= 2 ** 53;
    for (const [id, ask] of Object.entries(streams)) {
      if (!ask || typeof ask !== "object" || Array.isArray(ask) || Object.keys(ask).some((k) => !["run", "cursor", "gaps"].includes(k))) return bad("bad_poll", "The request for new values does not have the shape GazeWake expects. Reload the page and try again.");
      const run = ask.run === undefined ? null : ask.run, cursor = ask.cursor === undefined ? 0 : ask.cursor, gaps = ask.gaps === undefined ? 0 : ask.gaps;
      if ((run !== null && !whole(run)) || !whole(cursor) || !whole(gaps)) return bad("cursor_invalid", "A place to read from, and the number of a run, must be whole numbers of zero or more.");
      if (!w.sources.has(id)) return bad("source_unknown", "That source is not in live.json.");
    }
    const out = {};
    for (const [id, ask] of Object.entries(streams)) {
      const src = w.sources.get(id);
      const n = src.def.channels.length;
      const rows = Math.max(1, Math.min(max, Math.floor(POLL_VALUES_MAX / n)));
      const stale = ask.run !== null && ask.run !== undefined && ask.run !== src.run;                      // another run than the current one, or a cursor ahead of everything: reset
      let start, dropped = 0, reset = false;
      if (stale || ask.cursor > src.nextSeq) { start = src.oldest; reset = true; } else { start = Math.max(ask.cursor, src.oldest); dropped = start - ask.cursor; }
      const end = Math.min(src.nextSeq, start + rows);
      const t = [], flags = [], v = Array.from({ length: n }, () => []);
      for (let q = start; q < end; q++) {
        const slot = q % src.cap;
        t.push(src.t[slot] - 0);
        flags.push(src.flags[slot]);
        for (let c = 0; c < n; c++) { const x = src.v[slot * n + c]; v[c].push(Number.isNaN(x) ? null : x); }
      }
      const gAsk = stale ? 0 : ask.gaps;
      const gStart = Math.max(gAsk, src.gapsOldest);
      const items = src.gaps.slice(gStart - src.gapsOldest, gStart - src.gapsOldest + 200).map((g) => ({ kind: g.kind, t0_ms: g.t0, t1_ms: g.t1, missing: g.missing, text: g.text }));
      out[id] = {
        run: src.run, seq0: start, next: end, n: end - start, dropped_before: dropped, reset, t_ms: t, flags, v,
        gaps: { seq0: gStart, next: gStart + items.length, dropped_before: Math.max(0, gStart - gAsk), reset: false, items }, source: sourceDoc(src), verification: KIND[src.def.kind].status,
      };
    }
    return { version: 1, now_ms: w.now, streams: out, recording: recordingDoc() };
  }
  function bad(code, error, status = 400) { return { __refuse: { status, error, code } }; }
  const refuse = (a_, r) => new a_.ApiError(r.error, r.status, { error: r.error, code: r.code });

  // ---- the sessions
  const summaryOf = (o) => ({
    id: o.id, state: o.state || "closed", label: o.label ?? "P01", started_ms: 1700000000000, started_utc: o.state === "damaged" ? "" : o.startedUtc || "2026-11-15T10:21:00Z", ended_ms: 1700000060000, duration_s: o.state === "damaged" ? null : o.durationS ?? 60, stopped_reason: o.state === "interrupted" ? "interrupted" : "user",
    stopped_text: o.stoppedText ?? null, problem: o.problem ?? null, recovered: false, rebuilds: 0, maybe_running: !!o.maybeRunning, heartbeat_age_s: null, contains_simulated: o.simulated !== false, all_simulated: o.allSimulated ?? o.simulated !== false,
    banner: BANNER_SERVER, signals_state: o.signals || "ready", drift_ms: 0, gap_count: o.gaps ?? 1, notes: o.notes || [], app_version: "0.0.0",
    streams: (o.state === "damaged" ? [] : o.streams || [{ id: "sine", kind: "simulated" }]).map((s) => ({
      id: s.id, kind: s.kind, title: KIND[s.kind].title, label: DEFS[s.id].label, stem: s.kind === "simulated" ? `simulated_${s.id}` : `untested_${s.kind}_${s.id}`, simulated: s.kind === "simulated", verification: { status: KIND[s.kind].status, verified: s.kind === "simulated", text: KIND[s.kind].text },
      time_basis: "arrival", rate_hz: DEFS[s.id].rateHz, channels: DEFS[s.id].channels.length, rows: s.rows ?? 3000, exported_rows: s.exportedRows ?? s.rows ?? 3000, duplicates: 0, late: 0, gaps: 1, gap_kinds: {}, missing: 0, parts: s.parts ?? 1, first_ms: 0, last_ms: 0, rows_not_saved: 0, notes: s.notes || [],
    })),
  });
  w.summaryOf = summaryOf;
  const replayOf = (s) => ({
    ready: s.streams.some((x) => x.parts), how: "To look at a session in the viewer, close GazeWake and start it again with the option --signals pointing at one of these files (the person who set up GazeWake knows how). Then move the track into place in the Alignment tab, by up to 3,600 seconds.",
    shift_limit_s: 3600, notes: s.streams.some((x) => x.parts) ? [] : ["This session has no files for the viewer yet. If it was interrupted, use Rebuild."],
    sources: s.streams.map((x) => ({ source: x.id, label: x.label, simulated: x.simulated, verification: x.verification.status, parts: x.parts, rows: x.exported_rows, channels: x.channels,
      files: Array.from({ length: x.parts }, (_, i) => { const stem = x.parts === 1 ? x.stem : `${x.stem}_p${String(i + 1).padStart(3, "0")}`; return { name: `${stem}.csv`, group: `Imported: ${stem}` }; }) })),
  });
  w.replayOf = replayOf;
  const sessionDocs = () => w.sessions.map((o) => (o.__summary ? o : summaryOf(o)));

  // ---- the routes
  const record = (m, path, body) => w.calls.push({ m, path, body: body === undefined ? undefined : clone(body) });
  const gate = async (key) => { const h = w.held.get(key); if (h) await h; const f = w.failNext.get(key); if (f && f.n > 0) { f.n--; throw f.err; } };
  const getJson = async (path) => {
    record("GET", path);
    await sleep(0);
    await gate("GET " + path);
    if (path === L.PATHS.status) return clone(statusDoc());
    if (path === L.PATHS.sessions) return clone({ version: 1, sessions: sessionDocs(), total: w.sessions.length, notes: w.notes });
    let m = /^api\/live\/sessions\/([^/]+)$/.exec(path);
    if (m) {
      const s = sessionDocs().find((x) => x.id === m[1]);
      if (!s) throw refuse(a, { status: 400, error: "That session is not on this PC.", code: "unknown_session" });
      return clone({ version: 1, session: s, replay: replayOf(s) });
    }
    w.violations.push(`unexpected GET ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  const postJson = async (path, body) => {
    record("POST", path, body);
    await sleep(0);
    await gate("POST " + path);
    if (path === L.PATHS.poll) {
      const r = pollDoc(body);
      if (r.__refuse) { w.violations.push(`the poll was refused: ${r.__refuse.code}`); throw refuse(a, r.__refuse); }
      return clone(r);
    }
    let m = /^api\/live\/sources\/([^/]+)\/(start|stop)$/.exec(path);
    if (m) {
      if (body === null || typeof body !== "object" || Object.keys(body).length) w.violations.push(`a source was ${m[2]}ed with a body that is not {}`);
      const src = w.sources.get(m[1]);
      if (!src) throw refuse(a, { status: 400, error: "That source is not in live.json.", code: "source_unknown" });
      if (m[2] === "start") { if (src.running) throw refuse(a, { status: 409, error: "This source is already running.", code: "source_running" }); w.start(m[1]); } else w.stop(m[1]);
      return clone({ version: 1, source: sourceDoc(src) });
    }
    if (path === L.PATHS.recordStart) {
      if (!body || typeof body !== "object" || Object.keys(body).some((k) => !["label", "sources"].includes(k)) || typeof body.label !== "string" || !Array.isArray(body.sources)) w.violations.push("the recording was started with a body that is not {label, sources}");
      if (w.recording) throw refuse(a, { status: 409, error: "A recording is already running. Stop it first.", code: "recording_running" });
      const ids = body.sources || [];
      if (!ids.length) throw refuse(a, { status: 409, error: "Start at least one source before you record.", code: "no_running_source" });
      if (!ids.every((id) => w.sources.get(id) && w.sources.get(id).running)) throw refuse(a, { status: 409, error: "A recording can only include sources that are running. Start the source first.", code: "source_not_running" });
      w.recording = { id: `20261116-10${String(15 + w.sessionSeq).padStart(2, "0")}00`, label: body.label, startedAt: w.now, sources: [...ids] };
      return clone({ version: 1, recording: recordingDoc() });
    }
    if (path === L.PATHS.recordStop) {
      if (!w.recording) throw refuse(a, { status: 409, error: "No recording is running.", code: "not_recording" });
      const r = w.recording;
      w.recording = null;
      w.lowDisk = null;
      w.sessionSeq++;
      const s = summaryOf({ id: r.id, label: r.label, durationS: Math.round((w.now - r.startedAt) / 1000), streams: r.sources.map((id) => ({ id, kind: w.sources.get(id).def.kind })) });
      w.sessions.unshift({ ...s, __summary: true });
      return clone({ version: 1, session: s, replay: replayOf(s) });
    }
    m = /^api\/live\/sessions\/([^/]+)\/rebuild$/.exec(path);
    if (m) {
      const i = w.sessions.findIndex((x) => x.id === m[1]);
      if (i < 0) throw refuse(a, { status: 400, error: "That session is not on this PC.", code: "unknown_session" });
      const was = sessionDocs()[i];
      const s = { ...was, state: w.nextRebuildState, signals_state: "ready", rebuilds: 1, maybe_running: false, streams: was.streams.map((x) => ({ ...x, parts: x.parts || 1, exported_rows: x.rows })) };
      w.sessions[i] = { ...s, __summary: true };
      return clone({ version: 1, session: s, replay: replayOf(s), warnings: [...w.rebuildWarnings] });
    }
    if (path === L.PATHS.reload) {
      if (w.busyReload) throw refuse(a, { status: 409, error: "A source or a recording is still running. Stop it first, then ask GazeWake to read live.json again.", code: "busy" });
      if (w.afterReload) w.afterReload();
      return clone(statusDoc());
    }
    w.violations.push(`unexpected POST ${path}`);
    throw new a.ApiError("unexpected", 404);
  };
  w.api = { base: "/t/fake/", url: (p) => `/t/fake/${p}`, getJson, postJson, putJson: async (p) => { w.violations.push(`unexpected PUT ${p}`); throw new a.ApiError("unexpected", 404); }, getBin: async (p) => { w.violations.push(`unexpected BIN ${p}`); throw new a.ApiError("unexpected", 404); } };
  w.count = (m, pathOrRegex) => w.calls.filter((c) => c.m === m && (pathOrRegex instanceof RegExp ? pathOrRegex.test(c.path) : c.path === pathOrRegex)).length;
  return w;
}

// ================================================================= the page: the tab, the timers, the recording of the drawing

const live = [];                                                    // everything a case made, taken down by the next case
function cleanup() {
  for (const f of live.splice(0)) { try { f(); } catch (e) { console.error(e); } }
}

/** Timers that a case fires: set(fn, ms) -> id, clear(id), pending (a list of {id, ms}), fire() runs the oldest pending one (and returns what it returns), delays (every ms asked for). */
function manualTimers() {
  const t = { list: [], seq: 0, delays: [] };
  t.set = (fn, ms) => { const id = ++t.seq; t.list.push({ id, fn, ms }); t.delays.push(ms); return id; };
  t.clear = (id) => { t.list = t.list.filter((x) => x.id !== id); };
  t.pending = () => t.list.map((x) => ({ id: x.id, ms: x.ms }));
  t.fire = () => { const x = t.list.shift(); if (!x) throw new Error("no timer is pending"); return x.fn(); };
  return t;
}

/** The 2D contexts of the canvases, recorded: every call and every property set, and the strokes, rectangles and texts of the last drawing (a drawing starts with setTransform). */
function spyCanvases() {
  const real = HTMLCanvasElement.prototype.getContext;
  const spies = new WeakMap();
  HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
    const ctx = real.call(this, kind, ...rest);
    if (kind !== "2d" || !ctx) return ctx;
    if (spies.has(this)) return spies.get(this).proxy;
    const spy = { calls: [], frames: [], state: { strokeStyle: "", fillStyle: "", lineWidth: 1, dash: [] }, canvas: this };
    let frame = null;
    const log = (m, args) => {
      if (m === "setTransform") { frame = { strokes: [], rects: [], texts: [], dashes: [], path: [], clipped: 0, calls: 0 }; spy.frames.push(frame); if (spy.frames.length > 4) spy.frames.shift(); }
      spy.calls.push(m);
      if (!frame) return;
      frame.calls++;
      if (m === "beginPath") frame.path = [];
      else if (m === "moveTo" || m === "lineTo") frame.path.push([args[0], args[1], m]);
      else if (m === "stroke") frame.strokes.push({ pts: frame.path.slice(), style: spy.state.strokeStyle, width: spy.state.lineWidth, dash: [...spy.state.dash] });
      else if (m === "fillRect") frame.rects.push({ x: args[0], y: args[1], w: args[2], h: args[3], style: spy.state.fillStyle });
      else if (m === "fillText") frame.texts.push({ text: args[0], x: args[1], y: args[2] });
      else if (m === "setLineDash") { spy.state.dash = [...args[0]]; frame.dashes.push([...args[0]]); }
      else if (m === "clip") frame.clipped++;
    };
    spy.proxy = new Proxy(ctx, {
      get(target, prop) {
        const v = target[prop];
        if (typeof v === "function") return (...args) => { log(String(prop), args); return v.apply(target, args); };
        return v;
      },
      set(target, prop, value) {
        if (prop === "strokeStyle" || prop === "fillStyle" || prop === "lineWidth") spy.state[prop] = value;
        target[prop] = value;
        return true;
      },
    });
    spies.set(this, spy);
    spy.last = () => spy.frames[spy.frames.length - 1] || null;
    return spy.proxy;
  };
  const get = (canvas) => spies.get(canvas) || null;
  live.push(() => { HTMLCanvasElement.prototype.getContext = real; });
  return { get };
}

class Bus extends EventTarget {}

function makeCtx(world, { features = ["live", "metrics"] } = {}) {
  const bus = new Bus();
  const events = [];
  bus.addEventListener("status", (e) => events.push({ name: "status", detail: e.detail }));
  const session = { rid: RID, duration_ms: 120000, features, label: "P01 - made up" };
  return { session, bus, api: world.api, events };
}

/** The tab, mounted in a box as wide as the drawer of a small laptop window (393 px), with manual timers and a recording of the drawing. */
async function mountTab(world, opts = {}) {
  const ctx = makeCtx(world, opts);
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = `${opts.width ?? 393}px`;
  host.style.background = "var(--bg, #fff)";
  document.body.append(host);
  const timers = opts.realTimers ? null : manualTimers();
  const spy = opts.noSpy ? null : spyCanvases();
  const options = { statusMs: 1000, now: () => world.now, ...(timers ? { timers, pollMs: 250 } : { pollMs: 15, statusMs: 50 }), ...(opts.options || {}) };
  const handle = L.mount(host, ctx, options);
  live.push(() => { handle.destroy(); host.remove(); });
  const q = (sel) => host.querySelector(sel);
  const qa = (sel) => [...host.querySelectorAll(sel)];
  const t = {
    host, ctx, handle, world, timers, spy, bus: ctx.bus, q, qa, events: ctx.events,
    text: (sel) => (sel ? (q(sel) ? q(sel).textContent : null) : host.textContent),
    click(x) { const e = typeof x === "string" ? q(x) : x; if (!e) throw new Error(`nothing to click: ${x}`); e.click(); },
    byText(sel, text) { const e = qa(sel).find((n) => n.textContent.trim() === text); if (!e) throw new Error(`no ${sel} with the text "${text}"; there are ${qa(sel).map((n) => n.textContent.trim()).join(" | ")}`); return e; },
    shown: () => collect(host),
    state: () => handle.state(),
    card: (id) => q(`.lv-card[data-source="${id}"]`),
    /** The status is in the page (the first answer of the fake). */
    async ready() {
      await until(() => q(".lv-status") && ["ready", "error"].includes(q(".lv-status").dataset.state) && handle.state().requests.sessions >= 1 && !handle.state().inFlight, 3000, "the tab did not show its first answer");
      await sleep(0);
      return t;
    },
    /** The tab becomes the one on the screen (what the drawer does) and the first round of the scheduler runs. */
    async show() { handle.onShow(); await t.ready(); if (timers) await settle(); return t; },
    /** Fires the pending timer (one round of the scheduler: the polls, perhaps the status) and waits for it to end. */
    async round() { if (!timers) throw new Error("this tab has real timers"); await timers.fire(); await sleep(0); },
    /** One round after the world moved by `ms`. */
    async step(ms) { world.advance(ms); await t.round(); },
    canvas: (id) => q(`.lv-card[data-source="${id}"] canvas`),
    frame: (id) => { const c = t.canvas(id); const s = spy && spy.get(c); return s ? s.last() : null; },
  };
  async function settle() { for (let i = 0; i < 40 && (handle.state().inFlight || !timers.list.length); i++) await sleep(2); }
  return t;
}

// ---- the lines on the recording of the drawing

/** The strokes of strip `k` of a chart that is `width` css pixels wide: the series lines (width 2), not the grid and the axis. */
const stripStrokes = (frame, k) => (frame ? frame.strokes.filter((s) => s.width === 2 && s.pts.length && s.pts[0][1] >= k * L.GEOM.stripH && s.pts[0][1] < (k + 1) * L.GEOM.stripH) : []);
/** The x of time `t` on a chart of `width` css pixels showing the window [tL, tR]: written out here from the layout (54 px of numbers on the left, 8 px on the right). */
const xAt = (t, tL, tR, width) => 54 + ((t - tL) / (tR - tL)) * (width - 54 - 8);
const widthOf = (canvas) => parseFloat(canvas.style.width);
/** True when a stroke joins a point at or before x0 to a point at or after x1: a line drawn ACROSS the hole between them. */
const crossesHole = (strokes, x0, x1) => strokes.some((s) => s.pts.some((p, i) => i + 1 < s.pts.length && p[0] <= x0 + 0.01 && s.pts[i + 1][0] >= x1 - 0.01));

// ================================================================= PURE

add("pure: the entry in features.js, the gate of the drawer (the tab is shown only when the session lists the feature) and the nouns of api.js", async () => {
  const live1 = TABS.find((x) => x.id === "live");
  eq(live1, { id: "live", label: "Live", module: "./live.js", feature: "live" }, "the entry of features.js");
  eq(TABS.map((x) => x.id), ["metrics", "gaze", "alignment", "aoi", "stats", "clap", "survey", "stimulus", "live", "voice", "face"], "the tabs in their order");
  check(TABS.length <= 11, "the drawer is built for at most eleven tabs now");
  eq(new Set(TABS.map((x) => x.id)).size, TABS.length, "unique ids");
  eq(visibleTabs(TABS, { features: ["metrics", "live"] }).map((x) => x.id), ["metrics", "gaze", "live"], "with the feature");
  eq(visibleTabs(TABS, { features: ["metrics", "stimulus"] }).map((x) => x.id), ["metrics", "gaze", "stimulus"], "without it: no Live tab, and the Stimulus tab is another switch");
  eq(visibleTabs(TABS, { features: ["metrics", "aoi", "alignment", "stats", "clap_sync", "survey", "stimulus", "live", "voice", "face"] }).length, 11, "every optional feature on: eleven tabs");
  eq(L.liveAvailable({ features: ["live"] }), true, "the session says live");
  eq([L.liveAvailable({ features: ["stimulus"] }), L.liveAvailable({}), L.liveAvailable(null), L.liveAvailable({ features: "live" })], [false, false, false, false], "anything else is not a yes");
});

add("pure: the words for numbers, bytes, ages and clocks (written out by hand)", () => {
  eq([L.formatValue(0), L.formatValue(1), L.formatValue(0.5), L.formatValue(123456), L.formatValue(1234567), L.formatValue(0.00001234), L.formatValue(-2.5), L.formatValue(3.14159265)], ["0", "1", "0.5", "123456", "1.23e6", "1.23e-5", "-2.5", "3.1416"], "values with five significant digits at most");
  eq([L.formatValue(NaN), L.formatValue(Infinity), L.formatValue(null), L.formatValue("7"), L.formatValue(undefined)], ["no value", "no value", "no value", "no value", "no value"], "no number is no value");
  eq([L.formatClock(0), L.formatClock(83), L.formatClock(3600), L.formatClock(3725.9), L.formatClock(-4), L.formatClock("x")], ["0:00:00", "0:01:23", "1:00:00", "1:02:05", "0:00:00", "0:00:00"], "clocks");
  eq([L.formatBytes(0), L.formatBytes(1023), L.formatBytes(1024), L.formatBytes(1536), L.formatBytes(1048576), L.formatBytes(5 * 1024 ** 3)], ["0 bytes", "1023 bytes", "1.0 KB", "1.5 KB", "1.0 MB", "5.0 GB"], "bytes");
  eq([L.formatAge(0.04), L.formatAge(9.94), L.formatAge(10), L.formatAge(119.4), L.formatAge(120), L.formatAge(400)], ["0.0 s", "9.9 s", "10 s", "119 s", "2 min", "7 min"], "ages: tenths below ten seconds, whole seconds below two minutes, then minutes");
  eq([L.whenText("2026-11-15T10:21:00Z"), L.whenText("2026-11-15T10:21Z"), L.whenText(""), L.whenText(5)], ["2026-11-15 10:21:00 UTC", "2026-11-15 10:21 UTC", "", ""], "the time of a session");
});

add("pure: a source can only be made-up or unverified: nothing the server sends makes this page say \"checked\" (a table, and a server that claims a real device is verified)", () => {
  const rows = [["simulated", "synthetic", "made-up"], ["simulated", "unverified", "unverified"], ["simulated", "checked", "unverified"], ["simulated", undefined, "unverified"], ["serial", "synthetic", "unverified"],
    ["serial", "unverified", "unverified"], ["serial", "checked", "unverified"], ["tcp_lines", "verified", "unverified"], ["lsl", true, "unverified"], ["", "synthetic", "unverified"], [undefined, "synthetic", "unverified"], ["SIMULATED", "synthetic", "unverified"]];
  for (const [kind, status, want] of rows) eq(L.badgeOf(kind, status), want, `${kind} / ${status}`);
  const hostile = L.readSource({ id: "belt", kind: "serial", label: "Chest belt", kind_info: { kind: "serial", simulated: true, verification: { status: "synthetic", verified: true, text: "Checked." } }, verified: true, channels: [] });
  eq(hostile.badge, "unverified", "a real kind that says synthetic, simulated and verified is still unverified");
  const plain = L.readSource({ id: "sine", kind: "simulated", kind_info: { verification: { status: "synthetic" } } });
  eq([plain.badge, plain.verificationText], ["made-up", "Made-up data from GazeWake's own test generator. It stands for no real device."], "a made-up source without a text of its own gets the page's");
  eq(L.readSource({ id: "belt", kind: "serial" }).verificationText, "Not yet tested with a real device. Timing and values may be wrong.", "an unverified source without a text gets the page's");
});

add("pure: the readers keep what the page needs and drop what is damaged (ids, channels, states, counts, a recording that is not one)", () => {
  eq(L.readSource(null), null, "not an object");
  eq([L.readSource({ id: "Bad Id" }), L.readSource({ id: "9x" }), L.readSource({ id: "a".repeat(25) }), L.readSource({})].map((x) => x), [null, null, null, null], "ids that the server never sends");
  const s = L.readSource({ id: "wide", kind: "simulated", label: "x".repeat(500), state: "weird", channels: [...CH(70), "plain"], rate_hz: -3, retry_in_s: "5", counters: { rows: -1, gaps: 2.5, missing: 7 }, next_seq: 12, run: 3, running: "yes" });
  eq([s.label.length, s.state, s.channels.length, s.rateHz, s.retryInS, s.counters.rows, s.counters.gaps, s.counters.missing, s.nextSeq, s.run, s.running], [80, "idle", 60, null, null, 0, 0, 7, 12, 3, false], "a label is cut, an unknown state is idle, channels are capped at 60, a negative rate is none, counts that are not whole numbers are 0, only true is running");
  eq(L.readSources(Array.from({ length: 12 }, (_, i) => ({ id: `s${i}`, kind: "simulated" }))).length, 8, "at most eight sources");
  eq(L.readSources([{ id: "a", kind: "simulated" }, { id: "a", kind: "simulated" }]).length, 1, "an id twice is one source");
  eq(L.readRecording(null), null, "no recording");
  eq(L.readRecording({ active: false, state: "recording" }), null, "a recording that says it is not active");
  const r = L.readRecording({ id: "20261116-101500", state: "halted", label: "P07", problem: "The disk has only about 150 MB free, so the recording was stopped to keep the files safe. Free some space and start again.", elapsed_s: 83.4, bytes_saved: 5000, free_mb: 150, sources: ["sine", "bad id"], streams: { sine: { rows: 4, gaps: 1 }, "bad id": {} } });
  eq([r.halted, r.label, r.elapsedS, r.bytesSaved, r.freeMb, r.sources, Object.keys(r.streams)], [true, "P07", 83.4, 5000, 150, ["sine"], ["sine"]], "a halted recording keeps its sentence and its numbers");
  eq(L.readStatus("x"), null, "a status that is not one");
  const st = L.readStatus({ config: { state: "weird" }, sources: [] });
  eq([st.config.state, st.enabled, st.excludedBits, st.pollMs], ["missing", true, 6, null], "an unknown config state with no source is missing; the excluded flags are 2 and 4 until the server says");
  eq(L.readStatus({ limits: { poll_interval_ms: 400, flag_bits: { duplicate: 16, late: 32 } }, sources: [{ id: "a", kind: "simulated" }] }).excludedBits, 48, "the flag bits of the server are used");
  eq(L.readStatus({ limits: { poll_interval_ms: 5 }, sources: [] }).pollMs, null, "a poll interval below 100 ms is not used");
});

add("pure: a poll answer is read only when its shape is right (counts, columns, flags), the gaps and the rows with flags are worked out by hand", () => {
  const good = { run: 2, seq0: 10, next: 13, n: 3, dropped_before: 0, reset: false, t_ms: [100, 120, 140], flags: [0, 2, 4], v: [[1, 2, 3], [4, null, 6]], gaps: { next: 5, items: [{ kind: "stall", t0_ms: 100, t1_ms: 120, missing: 1, text: "x" }, { kind: "odd", t0_ms: 5, t1_ms: null }, { kind: "stall", t0_ms: "q", t1_ms: 1 }, { kind: "stall", t0_ms: 5, t1_ms: "q" }] } };
  const s = L.readStream(good, 2);
  eq([s.run, s.seq0, s.next, s.n, s.gaps.length, s.gapsNext], [2, 10, 13, 3, 2, 5], "a good answer; the gap with an unreadable time is dropped, the gap of a kind that is not known is a time gap, an open gap has no end");
  eq(s.gaps.map((g) => [g.kind, g.t0, g.t1]), [["stall", 100, 120], ["time_gap", 5, null]], "the gaps");
  const d = L.drawableRows(s, 0, 6);
  eq([d.t, d.cols, d.flagged], [[100], [[1], [4]], 2], "the repeated row (flag 2) and the late row (flag 4) are not drawn: one row is left");
  const none = L.drawableRows({ ...s, flags: [0, 1, 8] }, 0, 6);
  eq([none.t, none.flagged], [[100, 120, 140], 0], "the flags 1 (times adjusted) and 8 (a value without a number) are drawn");
  const skip = L.drawableRows(s, 1, 6);
  eq([skip.t, skip.flagged], [[], 2], "the first row is skipped (already read), the other two carry flags");
  eq(L.readStream(good, 3), null, "three channels asked, two sent");
  eq(L.readStream({ ...good, v: [[1, 2], [4, null, 6]] }, 2), null, "a column that is too short");
  eq(L.readStream({ ...good, flags: [0, 0] }, 2), null, "flags that are too few");
  eq(L.readStream({ ...good, seq0: -1 }, 2), null, "a position below zero");
  eq(L.readStream({ ...good, t_ms: new Array(2001).fill(1), v: [new Array(2001).fill(1), new Array(2001).fill(1)], flags: undefined }, 2), null, "more than 2,000 rows are not an answer");
  eq(L.readStream({ ...good, flags: undefined }, 2).flags, null, "an answer without flags is read");
  eq(L.readStream(null, 2), null, "nothing");
  eq(L.readGapBlock({ items: "x", next: -4 }), { items: [], next: null, dropped: 0, reset: false }, "a gap block that is not one");
});

add("pure: sessions and replay information are read, the files of a session are named by the same rule as the server (one file: the stem; parts: _p001 ...)", () => {
  const w = { summaryOf: makeWorld({ ApiError: Error }, {}).summaryOf };
  const s = L.readSession(w.summaryOf({ id: "20261115-102100", streams: [{ id: "sine", kind: "simulated", parts: 3, exportedRows: 7 }, { id: "belt", kind: "serial", parts: 1, exportedRows: 9 }] }));
  eq([s.id, s.state, s.durationS, s.allSimulated, s.streams.length, s.streams[1].badge, s.streams[0].badge], ["20261115-102100", "closed", 60, true, 2, "unverified", "made-up"], "the session");
  eq(L.viewerFiles(s.streams[0]), ["simulated_sine_p001.csv", "simulated_sine_p002.csv", "simulated_sine_p003.csv"], "three parts");
  eq(L.viewerFiles(s.streams[1]), ["untested_serial_belt.csv"], "one part: the plain stem");
  eq(L.viewerFiles({ stem: "simulated_sine", parts: 2, exportedRows: 0 }), [], "no rows for the viewer: no files");
  eq(L.viewerFiles({ stem: "", parts: 2, exportedRows: 5 }), [], "no stem");
  eq([L.readSession({ id: "../../x" }), L.readSession({ id: "20261115-1021" }), L.readSession(null)], [null, null, null], "an id that is no session id");
  eq(L.readSession({ id: "20261115-102100", state: "odd" }).state, "damaged", "an unknown state is damaged: nothing is offered for it");
  const r = L.readReplay({ ready: true, how: "How.", shift_limit_s: 3600, notes: ["n", 4], sources: [{ source: "sine", label: "A", parts: 2, rows: 5, files: [{ name: "a.csv", group: "Imported: a" }, { name: 3 }, null] }] });
  eq([r.ready, r.how, r.shiftLimitS, r.notes, r.sources[0].files, r.sources[0].rows], [true, "How.", 3600, ["n"], [{ name: "a.csv", group: "Imported: a" }], 5], "the replay information");
});

add("pure: the store holds a bounded ring in time order, and finds a time like a brute-force search does (400 seeded searches)", () => {
  const st = new L.StreamStore(3, { maxCells: 300, maxPoints: 1000 });
  eq(st.cap, 256, "300 cells over 3 channels is 100 points: not fewer than 256");
  const big = new L.StreamStore(10, { maxCells: 10000, maxPoints: 5000 });
  eq(big.cap, 1000, "10,000 cells over 10 channels: 1,000 points");
  eq(new L.StreamStore(1).cap, 60000, "the defaults: one channel keeps 60,000 points (five minutes at 200 values a second)");
  eq(new L.StreamStore(60).cap, 10000, "60 channels: 600,000 cells over 60 is 10,000 points");
  eq(new L.StreamStore(0).n, 1, "no channel is one");
  const t = [], cols = [[], [], []];
  for (let i = 0; i < 700; i++) { t.push(i * 10 + 3); cols[0].push(i); cols[1].push(-i); cols[2].push(i % 7 === 0 ? null : i / 2); }
  const added = st.append(t, cols);
  eq([added, st.size, st.total, st.heldCells()], [700, 256, 700, 768], "700 rows in, 256 kept, 768 cells (256 x 3)");
  eq([st.timeAt(0), st.timeAt(255), st.valueAt(0, 0), st.valueAt(255, 1)], [444 * 10 + 3, 699 * 10 + 3, 444, -699], "the oldest and the newest of the kept rows (rows 444 to 699)");
  eq([st.last[0], st.last[2]], [699, 699 / 2 === 349.5 ? 349.5 : 0], "the newest values of the channels (699 % 7 is 6: a number)");
  eq(Number.isNaN(st.valueAt(st.lowerBound(448 * 10 + 3 - 1), 2)), true, "a value that was null is NaN (448 is a multiple of 7)");
  const r = lcg(7);
  for (let k = 0; k < 400; k++) {
    const q = 440 * 10 + r() * 270 * 10;
    let lo = st.size;
    for (let i = 0; i < st.size; i++) if (st.timeAt(i) >= q) { lo = i; break; }
    let up = st.size;
    for (let i = 0; i < st.size; i++) if (st.timeAt(i) > q) { up = i; break; }
    let best = 0;
    for (let i = 0; i < st.size; i++) if (Math.abs(st.timeAt(i) - q) < Math.abs(st.timeAt(best) - q)) best = i;
    if (st.lowerBound(q) !== lo || st.upperBound(q) !== up || Math.abs(st.timeAt(st.nearest(q)) - q) > Math.abs(st.timeAt(best) - q) + 1e-9) throw new Error(`the search for ${q} differs from the brute-force one`);
  }
  eq(new L.StreamStore(2).nearest(5), -1, "nothing held");
  eq(st.bytes(), 256 * 8 + 256 * 3 * 4 + 256, "bytes: times (8), values (4 each), break marks (1)");
});

add("pure: the store skips a time that is not a number, marks a time that does not rise, keeps a gap once, drops a gap that is older than everything held, and clear() keeps the count", () => {
  const st = new L.StreamStore(1);
  eq(st.append([1, NaN, "2", Infinity, 3, 3, 2, 10], [[1, 2, 3, 4, 5, 6, 7, 8]]), 5, "five of eight times are numbers");
  eq([st.size, st.oddTimes, st.total], [5, 2, 5], "two times that did not rise (3 after 3, 2 after 3)");
  eq([0, 1, 2, 3, 4].map((i) => st.breakAt(i)), [true, false, true, true, false], "the first row, the repeated time and the time that fell are breaks");
  st.markBreak();
  st.append([20], [[9]]);
  eq(st.breakAt(5), true, "markBreak: the next row starts a new stretch");
  st.addGaps([{ kind: "stall", t0: 3, t1: 5, missing: 1, text: "" }, { kind: "stall", t0: 3, t1: 5, missing: 1, text: "" }, { kind: "seq_gap", t0: 1, t1: 2, missing: null, text: "" }]);
  eq(st.gaps.map((g) => `${g.kind}@${g.t0}`), ["seq_gap@1", "stall@3"], "the same gap twice is once, in time order");
  st.append([30], [[1]]);
  const small = new L.StreamStore(1, { maxCells: 256, maxPoints: 256 });
  small.addGaps([{ kind: "stall", t0: 0, t1: 1, missing: 1, text: "" }, { kind: "stall", t0: 1000, t1: 1001, missing: 1, text: "" }, { kind: "restart", t0: 2000, t1: null, missing: null, text: "" }]);
  small.append(Array.from({ length: 300 }, (_, i) => 500 + i * 10), [Array.from({ length: 300 }, (_, i) => i)]);       // the ring keeps 256 rows: times 1,040 to 3,490
  eq(small.gaps.map((g) => g.t0), [1000, 2000], "the gap that ended before the oldest row held is gone; a gap that is still open stays");
  const total = small.total;
  small.clear();
  eq([small.size, small.total, small.gaps.length, small.lastT, small.last[0]], [0, total, 0, null, null], "clear: empty, but the count of rows ever added stays");
  small.append([1], [[1]]);
  eq(small.breakAt(0), true, "after clear the next row starts a stretch");
});

add("pure: the model cuts a line where no line may go: a break the page marked, a time gap above 2.5 usual steps (both sides of the limit), a gap the server reported (also one that arrives AFTER the rows), a time that does not rise; jitter of plus or minus 20 % cuts nothing", () => {
  const cutsOf = (st, window = 100000, now = null) => { const m = L.chartModel(st, window, now); return [...m.cut].map((c, i) => (c ? m.i0 + i : -1)).filter((i) => i >= 0); };
  const times = (n, step, from = 0) => Array.from({ length: n }, (_, i) => from + i * step);
  const one = (arr) => [arr.map(() => 1)];
  // steady: only the first row starts a line
  let st = new L.StreamStore(1);
  st.append(times(50, 10), one(times(50, 10)));
  eq(cutsOf(st), [0], "a steady stream: one stretch");
  // 25 ms after the row at 490 is exactly 2.5 steps: not a hole; 25.001 is
  st = new L.StreamStore(1);
  st.append([...times(10, 10), 90 + 25, ...times(10, 10, 115 + 10)], one(new Array(21).fill(0)));
  eq(cutsOf(st), [0], "a spacing of exactly 2.5 steps is not a gap");
  st = new L.StreamStore(1);
  st.append([...times(10, 10), 90 + 25.001, ...times(10, 10, 115.001 + 10)], one(new Array(21).fill(0)));
  eq(cutsOf(st), [0, 10], "a spacing of 25.001 with the steps of 10: the line is cut before row 10");
  // jitter of plus or minus 20 % of a step (seeded): no cut
  const r = lcg(11);
  st = new L.StreamStore(1);
  const jittered = times(400, 10).map((x) => x + (r() - 0.5) * 4);
  st.append(jittered, one(jittered));
  eq(cutsOf(st), [0], "jitter of plus or minus 2 ms on steps of 10 ms (a spacing never above 14 ms): no cut");
  st = new L.StreamStore(1);
  const rough = times(400, 10).map((x, i) => x + (i % 2 ? 4 : -4));         // plus or minus 40 %: spacings of 2 and 18
  st.append(rough, one(rough));
  eq(cutsOf(st), [0], "even plus or minus 40 % is no gap (the longest spacing is 18 < 25)");
  // a gap that the server reported, below the time rule (a spacing of 20 with steps of 10), and one that arrives after the rows
  st = new L.StreamStore(1);
  st.append(times(30, 10), one(times(30, 10)));
  eq(cutsOf(st), [0], "before the report: no cut");
  st.addGaps([{ kind: "seq_gap", t0: 140, t1: 160, missing: 1, text: "" }]);
  eq(cutsOf(st), [0, 15], "after the report: the gap from 140 to 160 cuts between row 14 (at 140) and row 16 (at 160)... the first value after 140 is row 15 at 150, so the cut is before it");
  // the reported gap from the last row to the next, as the server writes it (t0 = the time of the last row, t1 = the time of the first row after)
  st = new L.StreamStore(1);
  st.append(times(10, 10), one(times(10, 10)));
  st.append(times(10, 10, 105), one(times(10, 10, 105)));       // rows at 0..90, then 105..195: a spacing of 15 (not above 25)
  eq(cutsOf(st), [0], "a spacing of 15 with steps of 10 is no hole by the time rule");
  st.addGaps([{ kind: "time_gap", t0: 90, t1: 105, missing: null, text: "" }]);
  eq(cutsOf(st), [0, 10], "the report makes it a cut between the row at 90 and the row at 105");
  st.addGaps([{ kind: "time_gap", t0: 90 + 5e-5, t1: 105, missing: null, text: "" }]);
  eq(cutsOf(st), [0, 10], "a start that differs from the row's time by less than a ten-thousandth of a millisecond (rounding) cuts at the same place, and the same gap is not counted twice");
  // a gap before the oldest row held and a gap after the newest do not cut anything
  st = new L.StreamStore(1);
  st.append(times(10, 10), one(times(10, 10)));
  st.addGaps([{ kind: "stall", t0: 1000, t1: 2000, missing: 3, text: "" }]);
  eq(cutsOf(st, 100000, 1500), [0], "a gap after the last row (the next row has not come) cuts no line: the marker is drawn by the chart");
  // a time that does not rise, and a mark of the page
  st = new L.StreamStore(1);
  st.append(times(5, 10), one(times(5, 10)));
  st.append([20], [[1]]);
  st.append(times(5, 10, 30), one(times(5, 10, 30)));
  eq(cutsOf(st), [0, 5], "a time that went back (20 after 40) starts a line; the rows after it (30 to 70, steps of 10) join it");
  st.markBreak();
  st.append(times(3, 10, 80), one(times(3, 10, 80)));
  eq(cutsOf(st), [0, 5, 11], "a break marked by the page (values it did not get) starts a line although the spacing is a usual one");
  // the window: values before it are not in the model, but the one before the window is (a line enters from the edge)
  st = new L.StreamStore(1);
  st.append(times(100, 10), one(times(100, 10)));
  const m = L.chartModel(st, 200, 990);
  eq([m.tL, m.tR, m.i0, m.i1, m.cut.length], [790, 990, 78, 100, 22], "a window of 200 ms ending at 990: the first row at or after 790 is row 79, the model starts one earlier");
  eq(L.chartModel(new L.StreamStore(1), 30000, 5).cut.length, 0, "an empty store");
});

add("pure: the lines of a strip are worked out by hand: positions, a cut that splits the lines, a missing value that splits them, a single value is a dot, nothing is bridged", () => {
  // window 100 ms ending at 100, plot 0..100 px wide, 20..80 px high, values 0..60: x = t, y = 80 - v
  const plot = { x0: 0, x1: 100, top: 20, bottom: 80 };
  const st = new L.StreamStore(2);
  const t = [0, 10, 20, 30, 60, 70, 80, 90, 100];
  const a = [0, 10, 20, 30, 40, 50, 60, 50, 40];
  const b = [5, 5, null, 5, 5, 5, 5, 5, 5];
  st.append(t, [a, b]);
  const m = L.chartModel(st, 100, 100);
  eq([...m.cut].map((c, i) => (c ? i : -1)).filter((i) => i >= 0), [0, 4], "the spacing 30 to 60 is 30 > 2.5 x 10: cut before the fifth row");
  const runs = L.stripRuns(st, m, 0, plot, [0, 60]);
  eq(runs.map((r) => ({ x: r.x, y: r.y })), [{ x: [0, 10, 20, 30], y: [80, 70, 60, 50] }, { x: [60, 70, 80, 90, 100], y: [40, 30, 20, 30, 40] }], "channel A: two stretches, none across 30 to 60 (x = t, y = 80 - v)");
  const runsB = L.stripRuns(st, m, 1, plot, [0, 10]);
  eq(runsB.map((r) => r.x), [[0, 10], [30], [60, 70, 80, 90, 100]], "channel B: a missing value at 20 splits it, the lone value at 30 is a stretch of one (a dot)");
  eq(L.stripRuns(st, m, 0, plot, null), [], "no range: nothing to draw");
  // paddedRange
  eq(L.paddedRange(null), null, "no range");
  eq(L.paddedRange([0, 10]), [-0.8, 10.8], "a margin of 8 % on each side");
  eq(L.paddedRange([5, 5]), [4, 6], "a flat line gets a span of 2 around 5 (1 either side)");
  eq(L.paddedRange([100, 100]), [95, 105], "a flat line at 100: 5 % either side");
  eq(L.valueRange(st, 1, 0, st.size), [5, 5], "the range of channel B: nulls are not values");
  eq(L.valueRange(st, 0, 0, 0), null, "no points: no range");
});

add("pure: a dense series keeps every peak: 10,000 values in 100 pixels reduce to a few points per column; the one spike survives; a hole still splits the lines", () => {
  const st = new L.StreamStore(1);
  const n = 10000, t = Array.from({ length: n }, (_, i) => i), v = t.map((i) => Math.sin(i / 50));
  v[4321] = 9;                                                             // one spike
  st.append(t, [v]);
  const m = L.chartModel(st, 10000, 9999);
  const plot = { x0: 0, x1: 100, top: 0, bottom: 100 };
  const range = L.paddedRange(L.valueRange(st, 0, m.i0, m.i1));
  const runs = L.stripRuns(st, m, 0, plot, range);
  eq(runs.length, 1, "one stretch");
  check(runs[0].x.length <= 4 * 101, `${runs[0].x.length} points for 101 columns`);
  check(runs[0].x.length >= 101, "at least one point per column");
  const yTop = Math.min(...runs[0].y);
  near(yTop, 100 - ((9 - range[0]) / (range[1] - range[0])) * 100, 1e-9, "the spike is the highest point drawn");
  eq([...runs[0].x].every((x, i, arr) => i === 0 || x >= arr[i - 1]), true, "x never goes back");
  // a hole of 100 values splits it even though the columns are dense
  const st2 = new L.StreamStore(1);
  const t2 = [...t.slice(0, 5000), ...t.slice(5100)];
  st2.append(t2, [t2.map((x) => Math.sin(x / 50))]);
  const m2 = L.chartModel(st2, 10000, 9999);
  const runs2 = L.stripRuns(st2, m2, 0, plot, [-1.1, 1.1]);
  eq(runs2.length, 2, "two stretches either side of the hole of 100 values (a spacing of 101 against steps of 1)");
  check(runs2[0].x[runs2[0].x.length - 1] <= 50 && runs2[1].x[0] >= 51, `the stretches end at ${runs2[0].x[runs2[0].x.length - 1]} and begin at ${runs2[1].x[0]}`);
});

add("pure: the first poll of a source starts 30 seconds back, later polls start where the last answer ended; a source that does not run is asked only while it has values this page has not read", () => {
  const info = (o) => ({ id: "s", running: true, nextSeq: 0, rateHz: 50, capacity: 6000, ...o });
  const entry = (o, i) => ({ info: info(i), cursor: 0, gapCursor: 0, run: null, polled: false, ...o });
  eq(L.initialCursor(info({ nextSeq: 5000 })), 5000 - 1501, "50 Hz: 30 s is 1,500 rows and one more: 1,501 rows back");
  eq(L.initialCursor(info({ nextSeq: 100 })), 0, "a young source is read from its start");
  eq(L.initialCursor(info({ nextSeq: 5000, rateHz: null })), 5000 - 6001 < 0 ? 0 : 5000 - 6001, "no rate: 200 a second is assumed (6,001 rows), the source holds fewer");
  eq(L.initialCursor(info({ nextSeq: 90000, rateHz: 1000, capacity: 1000 })), 89000, "never more than the source holds (capacity 1,000)");
  eq(L.planPoll([]), null, "no source: nothing to ask");
  eq(L.planPoll([entry({}, { running: false, nextSeq: 0 })]), null, "a source that never ran: nothing to ask");
  eq(L.planPoll([entry({}, { running: true, nextSeq: 0 })]), { streams: { s: { run: null, cursor: 0, gaps: 0 } }, max: 2000 }, "a source that runs and has nothing yet");
  eq(L.planPoll([entry({}, { running: false, nextSeq: 4000 })]), { streams: { s: { run: null, cursor: 4000 - 1501, gaps: 0 } }, max: 2000 }, "a source that stopped but holds values this page never read");
  eq(L.planPoll([entry({ polled: true, cursor: 4000, gapCursor: 2, run: 3 }, { running: false, nextSeq: 4000 })]), null, "everything is read: nothing to ask");
  eq(L.planPoll([entry({ polled: true, cursor: 3990, gapCursor: 2, run: 3 }, { running: false, nextSeq: 4000 })]), { streams: { s: { run: 3, cursor: 3990, gaps: 2 } }, max: 2000 }, "ten rows are left after a stop: ask for them, with the run and the gap cursor of the last answer");
  const two = [entry({ polled: true, cursor: 7, gapCursor: 1, run: 1 }, { id: "a", nextSeq: 7 }), entry({}, { id: "b", running: true })];
  eq(Object.keys(L.planPoll(two).streams), ["a", "b"], "both sources run");
});

add("pure: the geometry, the ticks of the time axis and the keys that belong to a field are written out by hand", () => {
  const g = L.chartGeometry(393 - 24, 3);
  eq([g.width, g.height, g.x0, g.x1, g.axisY, g.strips.length], [369, 3 * 56 + 22, 54, 369 - 8, 168, 3], "three strips of 56 px and an axis of 22 px");
  eq(g.strips[1], { y0: 56, y1: 112, top: 71, bottom: 107 }, "the second strip: 56 to 112, the plot from 15 px below its top to 5 px above its bottom");
  eq(L.chartGeometry(10, 1).width, 160, "never narrower than 160 px");
  eq(L.chartGeometry(500, 0).height, 22, "no strip: only the axis");
  const tk = (ms) => L.timeTicks(ms, { x0: 54, x1: 354 }).map((t) => [Math.round(t.x), t.text]);
  eq(tk(30000), [[354, "now"], [254, "-10 s"], [154, "-20 s"], [54, "-30 s"]], "30 seconds: a tick every ten");
  eq(tk(60000), [[354, "now"], [254, "-20 s"], [154, "-40 s"], [54, "-60 s"]], "60 seconds: every twenty");
  eq(tk(300000), [[354, "now"], [294, "-1 min"], [234, "-2 min"], [174, "-3 min"], [114, "-4 min"], [54, "-5 min"]], "five minutes: every minute");
  const key = (target, k, extra = {}) => ({ key: k, target, ctrlKey: false, altKey: false, metaKey: false, isComposing: false, ...extra });
  const input = document.createElement("input");
  const button = document.createElement("button");
  document.body.append(input, button);
  live.push(() => { input.remove(); button.remove(); });
  eq(["ArrowLeft", "Home", "3", "Delete", "a", "G", "s", "x", " "].map((k) => L.ownsKey(key(input, k))), [true, true, true, true, true, true, true, false, false], "in a field: the keys of the player are the field's");
  eq(["ArrowLeft", "a", "3"].map((k) => L.ownsKey(key(button, k))), [false, false, false], "on a button nothing is taken");
  eq([L.ownsKey(key(input, "ArrowLeft", { ctrlKey: true })), L.ownsKey(key(input, "a", { altKey: true })), L.ownsKey(key(input, "a", { isComposing: true })), L.ownsKey(null), L.ownsKey({ key: "a" })], [false, false, false, false, false], "with Ctrl or Alt, while composing, or without a target");
});

// ================================================================= THE TAB

add("tab: without the feature in the session the tab says so and asks for nothing (not even for its style sheet)", async () => {
  const world = makeWorld(await api());
  const links = () => document.querySelectorAll('link[href$="live.css"]').length;
  const before = links();
  const t = await mountTab(world, { features: ["metrics"] });
  eq(t.text(".lv-unavailable"), "Live input is not switched on in this GazeWake, so this tab does nothing.", "the sentence");
  eq(t.world.calls.length, 0, "no request");
  eq(links(), before, "no style sheet was added by this tab");
  eq(t.state(), { available: false }, "its state");
  t.handle.onShow();
  t.handle.onHide();
  t.handle.resize();
  eq(t.world.calls.length, 0, "showing it changes nothing");
});

add("tab: switched on but live.json is missing: a calm empty state with the server's sentence, no banner, no card, no record panel, a button to read the file again; the sessions are still listed", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: [], config: { state: "missing", text: "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one.", problems: [] }, sessions: [{ id: "20261115-102100", label: "P01" }] });
  const t = await mountTab(world);
  await t.show();
  eq(t.text(".lv-empty-title"), "No sources listed", "the title");
  check(t.text(".lv-empty").includes("has no live.json yet"), "the server's sentence is shown");
  check(t.text(".lv-empty").includes("GazeWake never changes that file"), "the page says that it never writes the file");
  eq(t.q(".lv-banner").hidden, true, "no banner without a source");
  eq(t.qa(".lv-card").length, 0, "no card");
  eq(t.q(".lv-title ~ .lv-empty") !== null, true, "the empty box is in the Sources section");
  const sections = t.qa(".lv-section");
  eq(sections.map((s) => s.hidden), [false, false, true, false], "the record section is hidden without a source");
  eq(t.byText("button", "Read live.json again").closest("div").hidden, false, "the button is there");
  eq(t.qa(".lv-session").length, 1, "the session of an earlier time is listed");
  eq([t.state().requests.poll, t.world.violations], [0, []], "nothing to poll");
  eq(t.timers.pending().length, 1, "the scheduler is booked");
  await t.round();
  eq([t.state().requests.poll, t.world.count("GET", L.PATHS.status)], [0, 1], "no poll, and no status request while there is no source to follow");
  t.shown();
});

add("tab: live.json that cannot be used: the title says so, the problems are listed as the server sends them, and the file can be read again", async () => {
  const a = await api();
  const problems = ["Source 2: the kind is not one that GazeWake knows.", "Source 3: the id is used twice."];
  const world = makeWorld(a, { sources: [], config: { state: "invalid", text: "Live input is switched on, but live.json could not be used, so no sources are listed. The problems are listed below.", problems } });
  const t = await mountTab(world);
  await t.show();
  eq(t.text(".lv-empty-title"), "live.json could not be used", "the title");
  eq(t.qa(".lv-problems li").map((x) => x.textContent), problems, "the problems");
  eq(t.q(".lv-problems h4").textContent, "Notes about live.json", "the heading");
  world.afterReload = () => { world.sources.set("sine", world.sources.get("sine") || undefined); };
  eq(t.byText("button", "Read live.json again").disabled, false, "the button is on");
});

add("tab: with sources the banner is always there (the server's words, or the page's own when the server sent none), it has no button and cannot be closed, and it stays when the state changes", async () => {
  const world = makeWorld(await api());
  const t = await mountTab(world);
  await t.show();
  const banner = t.q(".lv-banner");
  eq([banner.hidden, banner.textContent], [false, BANNER_SERVER], "the sentence of the server");
  eq([banner.querySelectorAll("button, a, input").length, banner.getAttribute("role"), banner.closest(".lv-statusbox") !== null], [0, "note", true], "no control inside; it sticks to the top with the state line");
  eq(t.state().bannerShown, true, "the state says so");
  world.start("sine");
  world.advance(1000);
  await t.round();
  world.stop("sine");
  await t.round();
  await t.round();
  eq(banner.hidden, false, "still there after a source started and stopped");
  // a server that sends no banner text: the page's own sentence
  const w2 = makeWorld(await api(), { banner: null });
  const t2 = await mountTab(w2);
  await t2.show();
  eq(t2.q(".lv-banner").hidden, false, "the banner is shown even when the server sent no sentence");
  eq(t2.q(".lv-banner").textContent, BANNER_SERVER, "the page's own sentence says the same");
  const w3 = makeWorld(await api(), { sources: ["belt"] });
  const t3 = await mountTab(w3);
  await t3.show();
  eq([t3.q(".lv-banner").hidden, t3.q(".lv-banner").textContent], [false, BANNER_SERVER], "one source that is not made-up: the banner is there");
  t.shown();
  t2.shown();
  t3.shown();
});

add("tab: a card for each source: the owner's label, the kind in plain words, the badge (Made-up data for the simulated kind, Unverified for every other, also when the server claims better), the sentence about the connection, nothing from a device", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine", "belt", "net"] });
  // a hostile server: the real kinds say synthetic and verified
  const orig = world.api.getJson;
  world.api.getJson = async (path) => {
    const r = await orig(path);
    if (path === L.PATHS.status) for (const s of r.sources) if (s.kind !== "simulated") { s.kind_info.verification = { status: "synthetic", verified: true, text: "Checked." }; s.verified = true; }
    return r;
  };
  const t = await mountTab(world);
  await t.show();
  eq(t.qa(".lv-card").map((c) => c.dataset.source), ["sine", "belt", "net"], "one card per source, in the order of live.json");
  eq(t.qa(".lv-cardtitle").map((x) => x.textContent), ["Test sine", "Chest belt", "Wi-Fi board"], "the labels are the owner's");
  eq(t.qa(".lv-badge").map((x) => [x.textContent, x.dataset.badge]), [["Made-up data", "made-up"], ["Unverified", "unverified"], ["Unverified", "unverified"]], "the badges (the real kinds are Unverified although the server said synthetic and verified)");
  eq(t.card("belt").querySelector(".lv-hint").textContent, "Serial cable connection", "the kind in plain words");
  eq(t.card("belt").querySelector(".lv-verification").textContent, "Not yet tested with a real device. Timing and values may be wrong.", "a text of the server that does not fit the badge (\"Checked.\") is replaced by the page's own sentence");
  eq(t.card("sine").querySelector(".lv-verification").textContent, "Made-up data from GazeWake's own test generator. It stands for no real device.", "the made-up source shows the server's sentence");
  check(t.card("net").textContent.includes("checks the address itself before it connects"), "the sentence about how the source connects is in the card");
  check(t.card("sine").textContent.includes("No connection of any kind."), "the made-up source says it connects to nothing");
  eq(/\b(?:checked|verified)\b/i.test(t.card("belt").textContent), false, "nothing in the card of a real kind says checked or verified");
  t.shown();
  const all = t.host.textContent;
  check(!LEAK.test(all), `the card holds something that looks like a path, an address or an identifier: ${(LEAK.exec(all) || [""])[0]}`);
});

add("tab: a hostile answer: markup in a label is text, a source id that is no id is dropped, nine sources are eight cards, 70 channels are 60", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"], defs: { sine: { label: "<img src=x onerror=window.__pwned=1><b>bold</b>" } } });
  const orig = world.api.getJson;
  world.api.getJson = async (path) => {
    const r = await orig(path);
    if (path === L.PATHS.status) {
      const base = r.sources[0];
      r.sources.push({ ...base, id: "Bad Id" }, { ...base, id: "../x" });
      for (let i = 0; i < 9; i++) r.sources.push({ ...base, id: `extra${i}`, label: `Extra ${i}`, channels: CH(70) });
    }
    return r;
  };
  const t = await mountTab(world);
  await t.show();
  eq(t.qa(".lv-card").length, 8, "eight cards at most");
  eq(t.card("sine").querySelector(".lv-cardtitle").textContent, "<img src=x onerror=window.__pwned=1><b>bold</b>", "the label is shown as text");
  eq([t.host.querySelector("img"), t.host.querySelector("b"), window.__pwned], [null, null, undefined], "no element was made from the label and no handler ran");
  eq(t.state().sources.extra0.cap >= 256, true, "a source with 70 channels is held as 60 (the ring is made for 60)");
  eq(t.card("extra0").querySelectorAll(".lv-picks input").length, 60, "60 channels in the picker");
});

add("tab: the facts of a card come from the server's status in plain words: the rate with \"about\", the age of the last value, counts, gaps with the values missing, the connection problem with the time of the next try", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["belt"] });
  const t = await mountTab(world);
  world.start("belt");
  world.advance(5000);
  await t.show();
  const facts = () => Object.fromEntries(t.card("belt").querySelectorAll(".lv-facts dt").length ? [...t.card("belt").querySelectorAll(".lv-facts dt")].map((dt) => [dt.textContent, dt.nextSibling.textContent]) : []);
  eq(facts(), { "Values per second": "about 10 (the source says 10)", "Last value": "0.0 s ago", "Values received": "50", "Gaps": "none", "Not shown here": "none" }, "10 values a second for 5 seconds: 50 values, the newest one just now");
  eq(t.card("belt").querySelector(".lv-statetext").textContent, "Receiving values.", "the state is the server's sentence");
  world.dropRows("belt", 10);
  world.advance(3000);
  await t.round();
  world.advance(1000);
  await t.round();
  eq(facts()["Gaps"], "1 gap, about 10 values missing", "one dropped block of ten values (the server counts it exactly)");
  // a connection that is down: the server's fixed sentence and the time of the next try
  const orig = world.api.postJson;
  world.api.postJson = async (path, body) => {
    const r = await orig(path, body);
    if (path === L.PATHS.poll) { const s = r.streams.belt.source; s.state = "reconnecting"; s.state_text = STATE_TEXT.reconnecting; s.last_error = "The connection to the device was lost."; s.retry_in_s = 4; s.problem = "lost"; s.silence_s = 12.4; s.measured_hz = null; }
    return r;
  };
  await t.round();
  eq(t.card("belt").querySelector(".lv-statetext").textContent, "The connection is down. GazeWake tries again after a short wait.", "reconnecting");
  eq(t.card("belt").querySelector(".lv-problem").textContent, "The connection to the device was lost. The next try is in about 4.0 s.", "the problem and the time of the next try");
  eq([facts()["Values per second"], facts()["Last value"]], ["not measured yet", "12 s ago"], "no rate is shown when none is measured; the age of the last value");
  t.shown();
});

add("tab: polling with manual timers: nothing is asked before the tab is shown; shown: one timer; the first poll's body, the cursors of the second, the next timer after each round; hidden: the timer is gone and a late answer is still added", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.ready();
  eq([t.timers.pending().length, t.state().polling, t.world.count("POST", L.PATHS.poll)], [0, false, 0], "mounted but not shown: no timer, no poll");
  t.handle.onShow();
  t.handle.onShow();
  await t.ready();
  await until(() => t.timers.list.length === 1, 1000, "no timer after onShow");
  eq(t.timers.pending().length, 1, "shown (twice): one timer, not two");
  world.advance(4000);                                                    // 50 values a second for 4 s: 200 rows, the first at 20 ms
  await t.round();
  const polls = () => t.world.calls.filter((c) => c.path === L.PATHS.poll);
  eq(polls()[0].body, { streams: { sine: { run: null, cursor: 0, gaps: 0 } }, max: 2000 }, "the first body: the run is not known, the cursors are zero");
  eq(t.state().sources.sine.cursor, 200, "after 200 rows the cursor is 200");
  eq([t.state().sources.sine.received, t.state().sources.sine.held, t.timers.pending().length], [200, 200, 1], "200 rows held; the next round is booked");
  world.advance(1000);
  await t.round();
  eq(polls()[1].body, { streams: { sine: { run: 1, cursor: 200, gaps: 0 } }, max: 2000 }, "the second body: the run and the cursor of the last answer");
  eq(t.timers.delays.slice(0, 3), [0, 250, 250], "the first round at once, the next ones every 250 ms");
  // hide: the timer is cleared, a fire has nothing to fire
  t.handle.onHide();
  eq([t.timers.pending().length, t.state().polling, t.state().shown], [0, false, false], "hidden: no timer, not polling");
  const before = t.world.calls.length;
  world.advance(2000);
  await sleep(0);
  eq(t.world.calls.length, before, "hidden: no request at all (no timer exists that could ask)");
  // show again: one timer, polling picks up where it stopped, nothing lost
  t.handle.onShow();
  await until(() => t.timers.list.length === 1, 1000, "no timer after the second onShow");
  await t.round();
  eq([t.state().sources.sine.cursor, t.state().sources.sine.received, t.state().sources.sine.dropped], [350, 350, 0], "350 rows after 7 seconds: the 100 rows of the hidden time were read when the tab came back, none were missed");
  eq(t.timers.pending().length, 1, "one timer again");
  // destroy: the timer is gone; an answer that arrives afterwards changes nothing
  t.handle.destroy();
  eq(t.timers.pending().length, 0, "destroyed: no timer");
  t.handle.onShow();
  eq(t.timers.pending().length, 0, "a destroyed tab does not start again");
});

add("tab: a poll that is still on its way is never joined by another, and an answer that comes after the tab was hidden is still added (no value is lost, nothing is asked again)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  let release;
  world.held.set(`POST ${L.PATHS.poll}`, new Promise((r) => { release = r; }));
  world.advance(2000);
  const fired = t.timers.fire();
  await until(() => t.state().inFlight === 1, 1000, "the poll did not start");
  eq(t.world.count("POST", L.PATHS.poll), 1, "one poll on its way");
  const second = t.handle.internals.tick();                              // another round is asked for while the answer is on its way: it must not ask again (a request is counted the moment it is made)
  await sleep(0);
  eq([t.world.count("POST", L.PATHS.poll), t.state().inFlight], [1, 1], "no second poll while the first is on its way");
  t.handle.onHide();
  eq(t.timers.pending().length, 0, "hidden while the answer is on its way: no timer");
  release();
  world.held.delete(`POST ${L.PATHS.poll}`);
  await Promise.all([fired, second]);
  eq([t.state().sources.sine.received, t.timers.pending().length, t.world.count("POST", L.PATHS.poll)], [100, 0, 1], "the 100 rows of the answer were added after the hide; no timer was booked; no second poll");
  t.handle.onShow();
  await until(() => t.timers.list.length === 1, 1000, "no timer after onShow");
  world.advance(1000);
  await t.round();
  eq([t.state().sources.sine.received, t.state().sources.sine.cursor], [150, 150], "the tab goes on from the cursor of that answer");
});

add("tab: a page that is hidden by the browser stops the polling and a page that is shown again starts it (one timer)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  let hidden = false;
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
  live.push(() => { delete document.visibilityState; });
  hidden = true;
  document.dispatchEvent(new Event("visibilitychange"));
  eq([t.timers.pending().length, t.state().polling], [0, false], "the page is hidden: the polling stopped");
  hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  document.dispatchEvent(new Event("visibilitychange"));
  eq([t.timers.pending().length, t.state().polling], [1, true], "the page is back: one timer");
});

add("tab: real timers: the tab polls by itself while it is shown, and stops when it is hidden (the count does not change while a condition waits)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world, { realTimers: true });
  t.handle.onShow();
  await until(() => t.world.count("POST", L.PATHS.poll) >= 3, 3000, "the tab did not poll three times by itself");
  t.handle.onHide();
  await until(() => !t.state().inFlight && !t.state().timerPending, 1000, "the tab still has a timer after the hide");
  const n = t.world.count("POST", L.PATHS.poll);
  await sleep(80);                                                           // the ONE wait of these cases that proves an absence with real timers: several intervals of 15 ms (every other absence is proved with the manual timers)
  eq(t.world.count("POST", L.PATHS.poll), n, "no poll after the hide");
});

add("tab: a chart per charted channel, drawn on the 2D context: a line of points, the label and the unit of each strip, the latest values in a table, the canvas names itself for screen readers", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(4040);                                                    // 202 rows
  const fr = t.frame("sine");
  check(fr, "nothing was drawn");
  const k0 = stripStrokes(fr, 0), k1 = stripStrokes(fr, 1);
  eq([k0.length, k1.length], [1, 1], "one connected line per strip (200 rows, no gap)");
  const columns = Math.round(4000 / 30000 * (widthOf(t.canvas("sine")) - 54 - 8));        // 4 s of the 30 s over the plot: about 41 pixel columns, 1 to 4 points in each
  check(k0[0].pts.length >= columns && k0[0].pts.length <= 4 * (columns + 2), `strip 0 has ${k0[0].pts.length} points for about ${columns} pixel columns`);
  eq(fr.texts.map((x) => x.text).filter((x) => /Wave/.test(x)), ["Wave A (a.u.)", "Wave B (a.u.)"], "the label and the unit of each strip");
  check(fr.texts.some((x) => x.text === "now") && fr.texts.some((x) => x.text === "-30 s"), "the time axis says now and -30 s");
  eq(fr.clipped, 2, "each strip is clipped to its plot (a line that enters from the left edge does not run over the numbers)");
  const canvas = t.canvas("sine");
  const rows = [...t.card("sine").querySelectorAll(".lv-latest tbody tr")].map((r) => [...r.cells].map((c) => c.textContent));
  // row 202: channel 0 = sin(2 pi 202 / 50 / 4) = sin(2 pi x 1.01) = sin(0.0628319) = 0.0627905; channel 1 = sin(2 pi 202 x 2 / 50 / 4) x 2 + 10 = sin(2 pi x 2.02) x 2 + 10 = 0.125333 x 2 + 10 = 10.2507
  eq(rows.map((r) => [r[0], r[1], r[2]]), [["Wave A", "0.062791", "a.u."], ["Wave B", "10.251", "a.u."]], "the newest values with five significant digits (worked out by hand above)");
  eq(canvas.getAttribute("role"), "img", "the canvas is an image for a screen reader");
  eq(canvas.getAttribute("aria-label"), "Chart of Test sine, last 30 seconds. Wave A 0.062791 a.u.; Wave B 10.251 a.u.", "the canvas names itself with the newest values");
  const w = widthOf(canvas);
  near(w, 393 - 2 * 12 - 2 * (1 + 10), 1, "the canvas is as wide as the inside of the card: 393 px, less 12 px of padding of the drawer's panel and 1 px of border and 10 px of padding of the card, on each side (347 px)");
  eq(canvas.height, Math.round((2 * 56 + 22) * (window.devicePixelRatio || 1)), "the canvas has as many pixels as css pixels x the display scaling");
  t.shown();
});

add("tab: a dropped block is a BREAK in the line, never a bridged line: the hole of 50 values (1 s at 50 values a second) splits the line at the pixels of its edges; the gap is marked with a band of at least 3 px and dashed edges; the same with the gap NOT reported (the time rule), at 30 s, 60 s and 5 minutes", async () => {
  const a = await api();
  for (const reported of [true, false]) {
    for (const [windowMs, label] of [[30000, "30 seconds"], [60000, "60 seconds"], [300000, "5 minutes"]]) {
      const world = makeWorld(a, { sources: ["sine"] });
      world.start("sine");
      const t = await mountTab(world);
      await t.show();
      await t.step(4000);                                                // rows 1..200, the last at 4,000 ms after the start
      world.dropRows("sine", 50);                                        // rows 201..250 never arrive: a hole from 4,000 to 5,020 ms after the start (51 steps of 20 ms)
      if (!reported) world.sources.get("sine").pendingGap = null;      // the server says nothing
      world.advance(4000);                                               // rows 251..450 arrive
      await t.round();
      if (windowMs !== 30000) { const sel = t.q(".lv-select"); sel.value = String(windowMs); sel.dispatchEvent(new Event("change", { bubbles: true })); }
      const src = world.sources.get("sine");
      const t0 = src.start + 4000, t1 = src.start + 251 * 20;           // the last row before the hole and the first row after it (server clock)
      const now = world.now;
      const canvas = t.canvas("sine");
      const fr = t.frame("sine");
      const x0 = xAt(t0, now - windowMs, now, widthOf(canvas)), x1 = xAt(t1, now - windowMs, now, widthOf(canvas));
      const strokes = stripStrokes(fr, 0);
      const what = `${label}, gap ${reported ? "reported" : "not reported"}`;
      eq(strokes.length, 2, `${what}: two stretches (before and after the hole)`);
      eq(crossesHole(strokes, x0, x1), false, `${what}: no stroke joins a point at or before x = ${x0.toFixed(1)} to one at or after x = ${x1.toFixed(1)}`);
      near(strokes[0].pts[strokes[0].pts.length - 1][0], x0, windowMs === 300000 ? 2 : 2, `${what}: the first stretch ends at the last row before the hole`);
      near(strokes[1].pts[0][0], x1, 2, `${what}: the second begins at the first row after it`);
      if (reported) {
        const band = fr.rects.filter((r) => r.h > 20 && r.w >= 3 && r.y >= 15 && r.y < 56);
        check(band.length >= 1, `${what}: a band of at least 3 px marks the gap`);
        check(band[0].w >= Math.min(3, x1 - x0) - 0.01 && band[0].w >= 3 - 0.01, `${what}: the band is ${band[0].w} px wide`);
        check(fr.dashes.some((d) => d.length === 2 && d[0] === 3 && d[1] === 2), `${what}: the edges of the band are dashed`);
      } else {
        eq(fr.rects.filter((r) => r.h > 20 && r.y >= 15 && r.y < 56 && r.w < 300).length, 0, `${what}: no band without a report`);
      }
      cleanup();
    }
  }
  // the control of the check: a line that does cross the hole is found
  eq(crossesHole([{ pts: [[10, 5, "moveTo"], [90, 5, "lineTo"]] }], 40, 70), true, "the helper finds a stroke from x = 10 to x = 90 across the hole 40 to 70");
  eq(crossesHole([{ pts: [[10, 5, "moveTo"], [30, 5, "lineTo"]] }, { pts: [[80, 5, "moveTo"], [90, 5, "lineTo"]] }], 40, 70), false, "and does not find two stretches either side");
});

add("tab: a gap that is reported AFTER the rows after it were drawn cuts the line at the next drawing (a gap that arrives late is not a bridged line)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(4000);
  // a small hole that the time rule does not catch (3 steps of a usual 20 ms: 2 missing rows, a spacing of 60 ms is 3 steps: above 2.5, so use 2 missing: 40 ms = 2 steps)
  const src = world.sources.get("sine");
  src.skipUntil = src.due + 1;                                           // one row missing: a spacing of 40 ms = 2 steps: below 2.5, no cut by the time rule
  await t.step(4000);
  const canvas = t.canvas("sine");
  const x = (tt) => xAt(tt, world.now - 30000, world.now, widthOf(canvas));
  const tA = src.start + 4000, tB = src.start + 4000 + 40;
  eq(stripStrokes(t.frame("sine"), 0).length, 1, "a spacing of two steps is one line (the time rule does not cut it)");
  // now the server's report arrives with the next poll
  src.gaps.push({ kind: "seq_gap", t0: tA, t1: tB, missing: 1, text: GAP_TEXT.seq_gap });
  await t.step(20);
  const strokes = stripStrokes(t.frame("sine"), 0);
  eq(strokes.length, 2, "after the report: two lines");
  eq(crossesHole(strokes, x(tA), x(tB)), false, "none of them crosses the hole");
});

add("tab: a gap that is shorter than a pixel in the five-minute window still shows: a marker of three pixels, and the cut", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  const sel = t.q(".lv-select");
  sel.value = "300000";
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  await t.step(8000);
  world.stall("sine", 100);                                              // 100 ms: five steps of 20 ms (5 missing rows), one third of a pixel at 5 minutes over 307 px
  await t.step(4000);
  const fr = t.frame("sine");
  const canvas = t.canvas("sine");
  const src = world.sources.get("sine");
  const t0 = src.start + 8000, t1 = src.start + 8000 + 6 * 20;
  const x0 = xAt(t0, world.now - 300000, world.now, widthOf(canvas)), x1 = xAt(t1, world.now - 300000, world.now, widthOf(canvas));
  check(x1 - x0 < 1, `the hole is ${(x1 - x0).toFixed(2)} px wide: below one pixel`);
  const bands = fr.rects.filter((r) => r.h > 20 && r.y >= 15 && r.y < 56);
  check(bands.length === 1 && bands[0].w >= 3 - 0.01, `a band of ${bands.length ? bands[0].w : 0} px marks it`);
  eq(stripStrokes(fr, 0).length, 2, "and the line is cut there: two stretches (their end points may share a pixel: the hole is below one pixel)");
});

add("tab: the empty left of a young chart is not a gap: the page says how much it holds, and no band is drawn", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(6000);
  eq(t.card("sine").querySelector(".lv-chartnote").textContent, "This page holds the last 6.0 s of values so far.", "6 seconds of 30");
  eq(t.frame("sine").rects.filter((r) => r.h > 20 && r.y >= 15 && r.y < 56).length, 0, "no band");
  await t.step(30000);
  eq(t.card("sine").querySelector(".lv-chartnote").hidden, true, "36 seconds held: the note is gone");
});

add("tab: values that were gone before the page asked (dropped_before) are counted exactly, cut the line and are announced; the very first read is no loss", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"], capacity: 100 });
  world.start("sine");
  world.advance(10000);                                                  // 500 rows are made before the page looks: the ring keeps the last 100 (rows 400 to 499)
  const t = await mountTab(world);
  await t.show();
  await t.round();
  const s = () => t.state().sources.sine;
  eq([s().dropped, s().received, s().cursor], [0, 100, 500], "the first read starts at the oldest row and is no loss (it asked from 0 only because the status said 500 and the page starts 1,501 back: cursor 0, dropped_before 400 is ignored)");
  world.advance(10000);                                                  // 500 more rows: 500..999; the ring keeps 900..999, the page asked from 500
  await t.round();
  eq([s().dropped, s().received, s().cursor], [400, 200, 1000], "the page asked from 500; the ring holds 900 to 999: 400 values are gone, exactly");
  check(t.card("sine").textContent.includes("400 values were not shown in the chart"), "the card says so");
  check(t.q(".lv-sr").textContent.includes("400 values were not shown"), "and the spoken line says so");
  check(t.card("sine").textContent.includes("That affects only the chart: a recording takes its values from the source, not from this page."), "and says that the chart is all that is affected");
  const canvas = t.canvas("sine");
  const src = world.sources.get("sine");
  const tA = src.start + 500 * 20, tB = src.start + 900 * 20;           // the last row before and the first row after
  const x0 = xAt(tA, world.now - 30000, world.now, widthOf(canvas)), x1 = xAt(tB, world.now - 30000, world.now, widthOf(canvas));
  const strokes = stripStrokes(t.frame("sine"), 0);
  eq(crossesHole(strokes, x0, x1), false, "no line joins the rows either side of the 400 that were gone");
  eq(strokes.length, 2, "two lines");
});

add("tab: a source that stopped and started again is a new run: what was held is cleared, the cursor starts at the new run; a cursor that is ahead of everything is a reset; an answer that overlaps what was read is not added twice", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(4000);
  const s = () => t.state().sources.sine;
  eq([s().run, s().held, s().cursor], [1, 200, 200], "run 1: 200 rows");
  world.stop("sine");
  await t.round();
  world.start("sine");                                                   // run 2: the ring starts again
  world.advance(1000);                                                   // 50 rows
  await t.round();
  eq(t.world.calls.filter((c) => c.path === L.PATHS.poll).pop().body.streams.sine.run, 1, "the page still named run 1");
  eq([s().run, s().held, s().cursor, s().received, s().dropped], [2, 50, 50, 250, 0], "run 2: the 200 rows of run 1 are gone from the chart, 50 are held; 250 were received in all; nothing counts as dropped");
  eq(t.world.calls.filter((c) => c.path === L.PATHS.poll).pop().body.streams.sine.cursor, 200, "(the cursor sent was that of run 1; the server reset it)");
  // a cursor ahead of everything (the server was restarted, say)
  const src = world.sources.get("sine");
  src.nextSeq = 10; src.oldest = 0; src.run = 2;                         // the server has less than the page has read
  world.advance(0);
  await t.round();
  eq([s().cursor, s().held], [10, 10], "a cursor ahead of everything is a reset: the page starts again from the oldest row");
  // an overlapping window: the server answers from 5 although the page has read up to 10
  const orig = world.api.postJson;
  world.api.postJson = async (path, body) => {
    const r = await orig(path, body);
    if (path === L.PATHS.poll) { const x = r.streams.sine; return { ...r, streams: { sine: { ...x, seq0: x.seq0 - 5, n: x.n + 5, t_ms: [-4, -3, -2, -1, 0, ...x.t_ms], flags: [0, 0, 0, 0, 0, ...x.flags], v: x.v.map((c) => [1, 1, 1, 1, 1, ...c]) } } }; }
    return r;
  };
  world.advance(100);                                                    // 5 new rows: seq 10..14
  const received = s().received;
  await t.round();
  eq(s().received - received, 5, "the 5 rows that the answer repeated were not added again");
  eq(s().cursor, 15, "the cursor is the end of the answer");
});

add("tab: rows with the flag repeated or late are in the answer but are not drawn (they are not in the file for the viewer either) and cut nothing when only one row is left out at a time; two in a row leave a spacing of three steps, which the time rule cuts as the viewer does; a value that is null cuts that channel's line only", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  const src = world.sources.get("sine");
  world.start("sine");
  world.flag("sine", [0, 0, 2, 0, 0, 0, 0, 0, 0, 4, 0]);               // row 3 is a repeat and row 10 is late: two single rows
  src.nullAt.add("1:100");                                               // channel B has no number at row 100
  const t = await mountTab(world);
  await t.show();
  await t.step(4000);
  const s = () => t.state().sources.sine;
  eq([s().read, s().flagged, s().received, s().held, s().dropped], [200, 2, 198, 198, 0], "200 rows read, 2 flagged and not drawn, 198 held");
  const fr = t.frame("sine");
  eq([stripStrokes(fr, 0).length, stripStrokes(fr, 1).length], [1, 2], "channel A is one line (a spacing of two steps is no hole); channel B has one line more: its missing number cuts only its own line");
  // two flagged rows in a row: a spacing of three steps (60 ms against the usual 20): the time rule cuts, as the viewer's lines do
  world.flag("sine", [2, 4]);
  await t.step(1000);
  eq(stripStrokes(t.frame("sine"), 0).length, 2, "two rows in a row left out: the line is cut there (60 ms is more than 2.5 steps)");
  eq(s().flagged, 4, "four flagged rows in all");
});

add("tab: an answer that cannot be read (a column too short, 3 channels instead of 2) is set aside, counted, and does not move the cursor; the tab goes on with the next one", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(2000);
  const orig = world.api.postJson;
  let spoil = true;
  world.api.postJson = async (path, body) => {
    const r = await orig(path, body);
    if (path === L.PATHS.poll && spoil) { r.streams.sine.v.pop(); }
    return r;
  };
  world.advance(1000);
  await t.round();
  const s = () => t.state().sources.sine;
  eq([s().unreadable, s().cursor, s().received], [1, 100, 100], "one answer was unreadable: nothing of it was used, the cursor stays at 100");
  spoil = false;
  await t.round();
  eq([s().cursor, s().received], [150, 150], "the next answer repeats the rows and adds them");
});

add("tab: a poll that fails is said once (not four times a second), the scheduler waits longer after each failure (250, 500, 1000 ... up to 5000 ms) and says when it works again; 404 and 403 say the window is out of date and stop for good; 503 says it is switched off", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(1000);
  const key = `POST ${L.PATHS.poll}`;
  world.failNext.set(key, { n: 3, err: new a.ApiError("GazeWake had a problem saving the live values.", 500) });
  for (let i = 0; i < 3; i++) { world.advance(250); await t.round(); }
  eq(t.q(".lv-status").textContent, "The live values could not be read just now. GazeWake tries again by itself.", "one calm sentence, not the words of the server's failure");
  eq([t.state().failures, t.state().pollFailed], [3, true], "three failures");
  eq(t.timers.delays.slice(-3), [500, 1000, 2000], "250 x 2, 250 x 4, 250 x 8: the waits after the first, second and third failure");
  check(t.q(".lv-sr").textContent === "The live values could not be read just now. GazeWake tries again by itself." || t.q(".lv-sr").textContent.trim() === "The live values could not be read just now. GazeWake tries again by itself.", "announced once");
  world.advance(250);
  await t.round();
  eq([t.q(".lv-status").textContent, t.state().failures], ["The live values are coming in again.", 0], "it works again");
  eq(t.state().sources.sine.dropped, 0, "nothing was lost in between: the cursor did not move");
  // 404: out of date
  world.failNext.set(key, { n: 1, err: new a.ApiError("GazeWake could not find the live values. This GazeWake window was closed or restarted.", 404) });
  await t.round();
  eq(t.q(".lv-status").textContent, "This GazeWake window was closed or restarted, so this page is out of date. Close this tab and open GazeWake again.", "out of date");
  eq([t.timers.pending().length, t.state().polling], [0, false], "and the polling has stopped");
  // 503 on a second tab
  const w2 = makeWorld(a, { sources: ["sine"] });
  w2.start("sine");
  const t2 = await mountTab(w2);
  await t2.show();
  w2.failNext.set(key, { n: 1, err: new a.ApiError("Switched off.", 503) });
  await t2.round();
  eq([t2.q(".lv-status").textContent, t2.timers.pending().length], ["Live input is switched off in this GazeWake. The person who set up GazeWake can switch it on and start GazeWake again.", 0], "switched off");
  t.shown();
  t2.shown();
});

add("tab: Start and Stop: the routes with an empty body, a busy button is off while it works, the server's refusal is shown in the card, the focus stays on a button that is there", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  const t = await mountTab(world);
  await t.show();
  const start = () => t.byText("button", "Start"), stop = () => t.byText("button", "Stop");
  eq([start().disabled, stop().disabled], [false, true], "idle: Start is on, Stop is off");
  eq([start().getAttribute("aria-label"), stop().getAttribute("aria-label")], ["Start Test sine", "Stop Test sine"], "the buttons name their source");
  start().focus();
  let release;
  world.held.set("POST api/live/sources/sine/start", new Promise((r) => { release = r; }));
  start().click();
  await until(() => t.card("sine").querySelector(".lv-cardmessage").textContent === "Starting ...", 1000, "no Starting");
  eq([start().disabled, stop().disabled], [true, true], "while it works both are off");
  release();
  world.held.delete("POST api/live/sources/sine/start");
  await until(() => !stop().disabled, 2000, "Stop did not come on");
  eq(t.world.calls.filter((c) => /sources\/sine\/start$/.test(c.path)).map((c) => c.body), [{}], "the body is {}");
  eq([start().disabled, stop().disabled, document.activeElement === stop()], [true, false, true], "running: Stop is on, and the focus went to the button that is there");
  eq(t.card("sine").querySelector(".lv-statetext").textContent, "Receiving values.", "the state is the answer's");
  // a refusal
  world.failNext.set("POST api/live/sources/sine/stop", { n: 1, err: new a.ApiError("The source has not stopped yet. It stops as soon as the device lets go.", 409, { error: "The source has not stopped yet. It stops as soon as the device lets go.", code: "source_busy" }) });
  stop().click();
  await until(() => /could not be changed/.test(t.card("sine").textContent), 2000, "no refusal shown");
  eq(t.card("sine").querySelector(".lv-cardmessage").textContent, "This source could not be changed. The source has not stopped yet. It stops as soon as the device lets go.", "the refusal in the server's words");
  eq([start().disabled, stop().disabled], [true, false], "the buttons are as before");
  stop().click();
  await until(() => !start().disabled, 2000, "Start did not come on");
  eq(t.card("sine").querySelector(".lv-cardmessage").hidden, true, "the message is gone after a success");
  t.shown();
});

add("tab: the channels of a chart: four of ten at first, up to eight, the ninth box is off; a channel that is added shows what came in before it was added; the table and the label follow", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["wide"] });
  world.start("wide");
  const t = await mountTab(world);
  await t.show();
  await t.step(5000);                                                    // 100 rows
  const card = t.card("wide");
  const boxes = () => [...card.querySelectorAll(".lv-picker input")];
  eq(card.querySelector(".lv-picker summary").textContent, "Channels in the chart (4 of 10)", "four of ten at first");
  eq(boxes().map((b) => b.checked), [true, true, true, true, false, false, false, false, false, false], "the first four");
  eq(stripStrokes(t.frame("wide"), 3).length, 1, "four strips");
  eq(stripStrokes(t.frame("wide"), 4).length, 0, "no fifth strip");
  for (let i = 4; i < 8; i++) { boxes()[i].checked = true; boxes()[i].dispatchEvent(new Event("change", { bubbles: true })); }
  eq(card.querySelector(".lv-picker summary").textContent, "Channels in the chart (8 of 10)", "eight");
  eq(boxes().map((b) => b.disabled), [false, false, false, false, false, false, false, false, true, true], "the ninth and tenth boxes are off: no more than eight");
  eq([card.querySelector(".lv-pickfull").hidden, card.querySelector(".lv-pickfull").textContent], [false, "8 channels are shown. Take one away to add another."], "and the picker says why");
  const fr = t.frame("wide");
  check(stripStrokes(fr, 7).length === 1 && stripStrokes(fr, 7)[0].pts.length >= 50, "a channel that was added shows the 100 rows that came in before it was added (it draws a line at once)");
  eq([...card.querySelectorAll(".lv-latest tbody tr")].length, 8, "eight rows in the table");
  eq(t.canvas("wide").height, Math.round((8 * 56 + 22) * (window.devicePixelRatio || 1)), "eight strips high");
  boxes()[0].checked = false;
  boxes()[0].dispatchEvent(new Event("change", { bubbles: true }));
  eq([boxes()[8].disabled, card.querySelector(".lv-picker summary").textContent, card.querySelector(".lv-pickfull").hidden], [false, "Channels in the chart (7 of 10)", true], "one taken away: the others can be added again, the sentence is gone");
  t.shown();
});

add("tab: the window of the charts (30 seconds, 60 seconds, 5 minutes) changes the axis and the name of the chart", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(3000);
  const sel = t.q(".lv-select");
  eq([...sel.options].map((o) => [o.value, o.textContent]), [["30000", "30 seconds"], ["60000", "60 seconds"], ["300000", "5 minutes"]], "the choices");
  eq(t.q(".lv-field label").getAttribute("for"), sel.id, "the label belongs to the choice");
  for (const [v, labels, name] of [["60000", ["now", "-20 s", "-40 s", "-60 s"], "60 seconds"], ["300000", ["now", "-1 min", "-2 min", "-3 min", "-4 min", "-5 min"], "300 seconds"], ["30000", ["now", "-10 s", "-20 s", "-30 s"], "30 seconds"]]) {
    sel.value = v;
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    eq(t.frame("sine").texts.map((x) => x.text).filter((x) => /^(now|-\d+ (s|min))$/.test(x)), labels, `the axis for ${name}`);
    check(t.canvas("sine").getAttribute("aria-label").includes(`last ${name}`), `the name of the chart says ${name}`);
  }
});

add("tab: the record panel: only running sources can be ticked, Start is off until one is, the body is {label, sources}, a label is cut at 60 characters, the numbers of the recording come from the server, the focus goes to Stop", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine", "belt"] });
  const t = await mountTab(world);
  await t.show();
  const start = () => t.byText("button", "Start recording"), stop = () => t.byText("button", "Stop recording");
  const boxes = () => t.qa(".lv-recpicks input");
  eq([start().disabled, stop().disabled], [true, true], "nothing runs: no recording can start");
  check(t.text().includes("Start a source first. A recording keeps the values of the sources that are running."), "the hint says why");
  eq([...boxes()].map((b) => b.disabled), [true, true], "both boxes are off");
  check(/Test sine \(not running\)/.test(t.q("fieldset").textContent), "a source that does not run says so");
  world.start("sine");
  world.advance(1000);                                                   // (a second later the tab asks for the status of the sources that no answer carries)
  await t.round();
  eq([...boxes()].map((b) => [b.checked, b.disabled]), [[true, false], [false, true]], "the running source is ticked, the other is off");
  eq(start().disabled, false, "Start is on");
  boxes()[0].checked = false;
  boxes()[0].dispatchEvent(new Event("change", { bubbles: true }));
  eq(start().disabled, true, "nothing ticked: Start is off");
  boxes()[0].checked = true;
  boxes()[0].dispatchEvent(new Event("change", { bubbles: true }));
  const input = t.q('input[type="text"]');
  eq([input.maxLength, input.labels[0].textContent, input.autocomplete], [60, "Label (a participant code)", "off"], "the field: 60 characters, named, no completion by the browser");
  input.value = `P07${"x".repeat(80)}`;
  start().focus();
  start().click();
  await until(() => !stop().disabled, 3000, "Stop did not come on");
  eq(t.world.calls.filter((c) => c.path === L.PATHS.recordStart).map((c) => c.body), [{ label: `P07${"x".repeat(57)}`, sources: ["sine"] }], "the body: the label cut at 60, the ticked source");
  eq([start().disabled, document.activeElement === stop(), input.disabled, boxes()[0].disabled], [true, true, true, true], "recording: Start is off, the focus is on Stop, the label and the sources are locked");
  await t.round();
  eq([t.card("sine").querySelector(".lv-inrecording").hidden, t.card("belt").querySelector(".lv-inrecording").hidden], [false, true], "the card of a recorded source says so; the other does not");
  eq(t.card("sine").querySelector(".lv-inrecording").textContent, "Its values are being recorded.", "in words");
  world.advance(83000);
  await t.round();
  await t.round();
  eq(t.q(".lv-recstate").textContent, "Recording for 0:01:23.", "83 seconds");
  eq([...t.qa(".lv-recfacts li")].map((x) => x.textContent), ["Saved so far: 332.0 KB.", "Waiting to be written: 512 bytes.", "Free space on the disk: about 40,000 MB."], "83 s x 4,096 bytes a second (339,968 bytes = 332.0 KB), the waiting bytes, the free space");
  // the disk runs low: the server's sentence, in an alert, the recording says it stopped itself
  world.freeMb = 150;
  world.lowDisk = "The disk has only about 150 MB free, so the recording was stopped to keep the files safe. Free some space and start again.";
  await t.round();
  await t.round();
  eq(t.q(".lv-recstate").textContent, "The recording stopped itself after 0:01:23. Press Stop to finish it.", "halted");
  eq([t.card("sine").querySelector(".lv-inrecording").hidden, t.world.sourceDoc("sine").in_recording], [true, true], "the server still says in_recording, but the card no longer claims that the values are being recorded");
  eq([t.q(".lv-problem[role=alert]").textContent, t.q(".lv-problem[role=alert]").hidden], [world.lowDisk, false], "the sentence of the server, in an alert");
  // stop
  stop().focus();
  stop().click();
  await until(() => /was stopped and saved/.test(t.q(".lv-recmessage").textContent), 3000, "no stop");
  await until(() => t.qa(".lv-session").length === 1, 3000, "the new session did not come into the list after the stop");
  eq([start().disabled, stop().disabled, input.disabled, t.q(".lv-recstate").textContent], [false, true, false, "Not recording."], "stopped: as before");
  check(/The recording was stopped and saved\. It lasted 0:01:23\./.test(t.text()), "the message says how long it lasted");
  eq(t.qa(".lv-session").length, 1, "the new session is in the list");
  eq([t.world.violations], [[]], "no refused request");
  t.shown();
});

add("tab: a source that is stopped inside a recording says that nothing of it is recorded now; when no recorded source runs, the Record part says that nothing is being saved", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine", "belt"] });
  world.start("sine");
  world.start("belt");
  const t = await mountTab(world);
  await t.show();
  await t.round();
  t.byText("button", "Start recording").click();
  await until(() => t.state().recording !== null, 3000, "the recording did not start");
  await t.round();
  const note = (id) => t.card(id).querySelector(".lv-inrecording");
  const buttons = (id) => [...t.card(id).querySelectorAll(".lv-actions button")];            // [Start, Stop]
  const hint = () => t.q(".lv-rechint");
  eq([note("sine").hidden, note("sine").textContent, hint().hidden], [false, "Its values are being recorded.", true], "both run: both are recorded, the Record part has nothing to add");
  buttons("sine")[1].click();
  await until(() => !t.state().sources.sine.running, 3000, "the source did not stop");
  world.advance(6000);
  await t.round();
  eq([note("sine").hidden, note("sine").textContent], [false, "This source is stopped, so nothing of it is being recorded now."], "the stopped source does not claim that its values are recorded");
  eq([note("belt").textContent, hint().hidden], ["Its values are being recorded.", true], "the other still runs: it is recorded, and nothing is wrong with the recording");
  buttons("belt")[1].click();
  await until(() => !t.state().sources.belt.running, 3000, "the second source did not stop");
  world.advance(6000);
  await t.round();
  eq([hint().hidden, hint().textContent], [false, "None of the recorded sources is running, so nothing is being saved. Press Stop recording to finish."], "no recorded source runs: the Record part says so");
  eq(t.byText("button", "Stop recording").disabled, false, "and Stop recording can be pressed");
  t.shown();
  buttons("sine")[0].click();
  await until(() => t.state().sources.sine.running, 3000, "the source did not start again");
  await t.round();
  eq([note("sine").textContent, hint().hidden], ["Its values are being recorded.", true], "started again inside the recording: recorded again, the hint is gone");
});

add("tab: a recording that stopped itself keeps the time it stopped at (the server's number is not counted on by the page)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.round();
  t.byText("button", "Start recording").click();
  await until(() => t.state().recording !== null, 3000, "the recording did not start");
  world.advance(83000);
  world.lowDisk = "The disk has only about 150 MB free, so the recording was stopped to keep the files safe. Free some space and start again.";
  await t.round();
  eq(t.q(".lv-recstate").textContent, "The recording stopped itself after 0:01:23. Press Stop to finish it.", "83 seconds");
  world.advance(600000);                                                  // ten more minutes with the window open
  await t.round();
  await t.round();
  eq(t.q(".lv-recstate").textContent, "The recording stopped itself after 0:01:23. Press Stop to finish it.", "still 83 seconds: the server stopped counting when the recording stopped");
  t.shown();
});

add("tab: when GazeWake gives no answer to three polls in a row the tab says so, marks what it still shows as the last answer, and is calm again when answers come back; an answer that is a refusal never says this", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.round();
  t.byText("button", "Start recording").click();
  await until(() => t.state().recording !== null, 3000, "the recording did not start");
  await t.step(1000);
  const key = `POST ${L.PATHS.poll}`;
  const calm = "The live values could not be read just now. GazeWake tries again by itself.";
  const gone = "GazeWake has not answered for a while. Check that the GazeWake window is still open. If it was closed, a recording that was running is kept up to its last few seconds, and it is listed under Sessions when GazeWake is started again.";
  const retry = () => t.q(".lv-statusrow .lv-btn");
  eq([t.q(".lv-statetext").textContent, t.q(".lv-recstate").textContent, retry().hidden], ["Receiving values.", "Recording for 0:00:01.", true], "before: as it was");
  const nothing = () => new a.ApiError("GazeWake did not answer while saving the live values. Check that the GazeWake window is still open.");            // (status 0: nothing came back)
  world.failNext.set(key, { n: 4, err: nothing() });
  world.failNext.set(`GET ${L.PATHS.status}`, { n: 100, err: nothing() });                  // (a GazeWake that is gone answers no request at all)
  for (let i = 0; i < 2; i++) { world.advance(250); await t.round(); }
  eq([t.q(".lv-status").textContent, retry().hidden, t.state().failures], [calm, true, 2], "two polls without an answer: the calm sentence, no button");
  world.advance(250);
  await t.round();
  eq([t.q(".lv-status").textContent, retry().hidden, retry().textContent, t.state().failures], [gone, false, "Try again", 3], "the third: GazeWake does not answer; a button to try again");
  eq(t.q(".lv-sr").textContent.trim(), gone, "and it is announced");
  const announced = t.state().announced;
  eq([t.q(".lv-statetext").textContent, t.q(".lv-recstate").textContent], ["Receiving values. (last answer received)", "Recording for 0:00:01. (last answer received)"], "what the cards and the Record part show is marked as the last thing the tab was told");
  world.advance(250);
  await t.round();
  eq([t.q(".lv-status").textContent, t.state().announced, t.state().failures], [gone, announced, 4], "the fourth: the same sentence, not announced again");
  world.failNext.get(`GET ${L.PATHS.status}`).n = 0;
  world.advance(250);
  await t.round();
  eq([t.q(".lv-status").textContent, retry().hidden, t.q(".lv-statetext").textContent, t.q(".lv-recstate").textContent.endsWith("(last answer received)")], ["The live values are coming in again.", true, "Receiving values.", false], "an answer again: calm, the marks are gone, the button is gone");
  // a refusal of the server (status 500) is an answer: it is never 'does not answer', however often it comes
  world.failNext.set(key, { n: 5, err: new a.ApiError("GazeWake had a problem saving the live values.", 500) });
  for (let i = 0; i < 5; i++) { world.advance(250); await t.round(); }
  eq([t.q(".lv-status").textContent, t.state().failures, retry().hidden], [calm, 5, true], "five refusals: still the calm sentence");
  t.shown();
});

add("tab: the Start button of the recording says why it is off when sources run but none is ticked", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.round();
  const start = () => t.byText("button", "Start recording");
  const box = () => t.q(".lv-recpicks input");
  const hint = () => t.q(".lv-rechint");
  eq([start().disabled, hint().hidden], [false, true], "a running source is ticked: nothing to explain");
  box().checked = false;
  box().dispatchEvent(new Event("change", { bubbles: true }));
  eq([start().disabled, hint().hidden, hint().textContent], [true, false, "Tick at least one running source first."], "nothing ticked: the reason is written");
  eq(start().getAttribute("aria-describedby"), hint().id, "and the button points at it");
  check(!!hint().id && t.host.querySelector(`#${hint().id}`) === hint(), "the id is the hint's own");
  box().checked = true;
  box().dispatchEvent(new Event("change", { bubbles: true }));
  eq([start().disabled, hint().hidden], [false, true], "ticked again");
  t.shown();
});

add("tab: a refused Start or Stop of a source is spoken as well as written (the card's own message appears together with its text)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  const t = await mountTab(world);
  await t.show();
  await t.round();
  world.failNext.set(`POST ${L.PATHS.start("sine")}`, { n: 1, err: new a.ApiError("The source has not stopped yet. It stops as soon as the device lets go.", 409, { error: "The source has not stopped yet. It stops as soon as the device lets go.", code: "source_busy" }) });
  t.card("sine").querySelector(".lv-actions button").click();
  await until(() => /could not be changed/.test(t.card("sine").querySelector(".lv-cardmessage").textContent), 3000, "no message");
  const said = "This source could not be changed. The source has not stopped yet. It stops as soon as the device lets go.";
  eq([t.card("sine").querySelector(".lv-cardmessage").textContent, t.q(".lv-sr").textContent.trim()], [said, said], "written on the card and spoken");
  t.shown();
});

add("tab: a rebuild that is under way does not lock Stop recording, and a rebuilt session keeps the focus inside the list of sessions", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"], sessions: [{ id: "20261115-102100", label: "P05", state: "interrupted", durationS: 12 }] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.round();
  t.byText("button", "Start recording").click();
  await until(() => t.state().recording !== null, 3000, "the recording did not start");
  await t.round();
  let release;
  world.held.set(`POST ${L.PATHS.rebuild("20261115-102100")}`, new Promise((r) => { release = r; }));
  const rb = t.byText("button", "Rebuild the files");
  rb.focus();
  rb.click();
  await until(() => world.calls.some((c) => c.path === L.PATHS.rebuild("20261115-102100")), 3000, "the rebuild was not asked for");
  await t.round();
  eq([t.byText("button", "Stop recording").disabled, t.q(".lv-recpicks input").disabled], [false, true], "while a rebuild is under way: Stop recording is on (the ticks are locked by the recording, not by the rebuild)");
  const asked = world.count("GET", L.PATHS.sessions);
  release();
  await until(() => /were made again/.test(t.q(".lv-sessionmessage").textContent), 3000, "no rebuild message");
  const heading = () => t.q('.lv-session [data-heading="20261115-102100"]');
  check(!!heading() && t.q(".lv-session").textContent.startsWith("P05"), "the session is in the list");
  eq([document.activeElement === heading(), document.activeElement === document.body, t.byText("button", "Stop recording").disabled], [true, false, false], "the Rebuild button is gone with the interrupted state: the focus is on the session's heading, not on the page, and Stop recording works");
  await until(() => world.count("GET", L.PATHS.sessions) > asked, 3000, "the list was not read again");
  await sleep(0);
  await sleep(0);
  await sleep(0);
  eq([document.activeElement === heading(), document.activeElement === document.body], [true, false], "the list was drawn again after the quiet reload: the focus is still on the heading");
  t.shown();
});

add("tab: the sessions list says a sentence once, and a recording that still runs shows no length (it is counted in the Record part)", async () => {
  const a = await api();
  const problem = "The disk has only about 150 MB free, so the recording was stopped to keep the files safe. Free some space and start again.";
  const sessions = [
    { id: "20261116-101500", label: "P03", state: "closed", stoppedText: problem, problem, durationS: 83 },
    { id: "20261116-100000", label: "P04", state: "recording", durationS: 0 },
    { id: "20261116-090000", label: "P05", state: "interrupted", maybeRunning: true, stoppedText: "The recording was cut off, for example by a power cut or a closed window. GazeWake rebuilt the files from the lines that were saved." },
  ];
  const world = makeWorld(a, { sources: ["sine"], sessions });
  const t = await mountTab(world);
  await t.show();
  const li = (id) => t.q(`.lv-session[data-session="${id}"]`);
  const said = (node, text) => [...node.querySelectorAll("p")].filter((p) => p.textContent === text).length;
  eq(said(li("20261116-101500"), problem), 1, "the reason that is also the problem is written once");
  eq(li("20261116-100000").querySelector(".lv-statetext").textContent, "Recording now - 2026-11-15 10:21:00 UTC - 1 source, 1 gap", "a recording that runs: no length (it would stay at the last heartbeat)");
  const elsewhere = li("20261116-090000");
  eq(elsewhere.querySelector(".lv-statetext").textContent, "Maybe still recording - 2026-11-15 10:21:00 UTC - 0:01:00 - 1 source, 1 gap", "the state word of a session that another window may still write (its length is the last one saved: it is not running here)");
  eq([said(elsewhere, "This session may still be recording in another window. Rebuild it only when that is not so."), [...elsewhere.querySelectorAll("p")].some((p) => /cut off|PC stopped/.test(p.textContent))], [1, false], "one sentence about the other window, none about GazeWake having stopped");
  eq([...elsewhere.querySelectorAll("button")].map((b) => b.textContent), ["Rebuild anyway"], "and the button says it is a decision");
  t.shown();
});

add("tab: the sentences about where the times come from and where a recording is kept", async () => {
  const a = await api();
  eq(L.basisLine("arrival", 50), "Times are the PC clock when each batch of values arrived. Values that came in the same batch are placed one step apart before that moment, by the rate set in live.json.", "an arrival time with a rate");
  eq(L.basisLine("arrival", null), "Times are the PC clock when each batch of values arrived. No rate is set in live.json, so values that came in the same batch get almost the same time. Set the rate to spread them.", "an arrival time without a rate");
  eq([L.basisLine("device_mapped", null), L.basisLine("remote_unix", 3), L.basisLine("nonsense", 3)], [L.BASIS_TEXT.device_mapped, L.BASIS_TEXT.remote_unix, ""], "the other bases, and nothing for a word that is not one");
  const world = makeWorld(a, { sources: ["sine"] });
  const t = await mountTab(world);
  await t.show();
  eq(t.card("sine").querySelector(".lv-more").textContent.includes(L.basisLine("arrival", 50)), true, "the card says it");
  const help = [...t.qa(".lv-hint")].find((p) => p.textContent.startsWith("A recording keeps the values"));
  eq(help.textContent, "A recording keeps the values of the sources you tick in files in GazeWake's own folder on this PC. It is not part of the recording that is open in the viewer. Closing this page does not stop it: it stops when you press Stop recording or close GazeWake. Use a participant code as the label, never a name.", "where it is kept, and what closing the page does");
  t.shown();
});

add("tab: the record panel refuses nothing by itself but shows the server's refusals in its own words (a recording that runs, a source that is not running, a disk that is too full)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.round();
  const start = () => t.byText("button", "Start recording");
  world.failNext.set(`POST ${L.PATHS.recordStart}`, { n: 1, err: new a.ApiError("The disk has only about 120 MB free. A recording needs at least 500 MB; free some space and try again.", 412, { error: "The disk has only about 120 MB free. A recording needs at least 500 MB; free some space and try again.", code: "disk_low" }) });
  start().click();
  await until(() => /could not be changed/.test(t.text()), 2000, "no refusal");
  eq(t.q(".lv-recmessage").textContent, "The recording could not be changed. The disk has only about 120 MB free. A recording needs at least 500 MB; free some space and try again.", "the refusal in the server's words");
  eq([start().disabled, t.state().recording], [false, null], "Start is on again, nothing is recorded");
  t.shown();
});

add("tab: the sessions: saved, interrupted (with Rebuild) and damaged ones, the made-up badge, the replay details (opened on demand: the files, the server's sentence, nothing that is a path), Rebuild with a warning when it may still be recording", async () => {
  const a = await api();
  const sessions = [
    { id: "20261116-101500", label: "P02", durationS: 3725, streams: [{ id: "sine", kind: "simulated", parts: 2, rows: 400000, exportedRows: 400000 }, { id: "belt", kind: "serial", parts: 1, rows: 9, exportedRows: 9 }], simulated: true, allSimulated: false, gaps: 3 },
    { id: "20261115-102100", label: "P01", state: "interrupted", stoppedText: "GazeWake or the PC stopped before this session was closed. The values that were written are kept.", signals: "none", maybeRunning: true, durationS: 12 },
    { id: "20261114-090000", label: "", state: "damaged" },
  ];
  const world = makeWorld(a, { sources: ["sine"], sessions });
  const t = await mountTab(world);
  await t.show();
  const items = t.qa(".lv-session");
  eq(items.length, 3, "three sessions");
  eq(items.map((x) => x.querySelector(".lv-cardtitle").textContent), ["P02", "P01", "(no label)"], "labels (an empty one is said so)");
  eq(items.map((x) => x.querySelector(".lv-badge").textContent), ["Includes made-up data", "Made-up data", "Made-up data"], "the badges (a mixed session, a made-up one)");
  eq(items.map((x) => x.querySelector(".lv-statetext").textContent), ["Saved - 2026-11-15 10:21:00 UTC - 1:02:05 - 2 sources, 3 gaps", "Maybe still recording - 2026-11-15 10:21:00 UTC - 0:00:12 - 1 source, 1 gap", "Cannot be read"], "the line of facts (a session that another window may still write is not called interrupted)");
  check(!items[1].textContent.includes("GazeWake or the PC stopped before this session was closed."), "it does not say that GazeWake stopped, and in the next sentence that it may still be recording");
  check(items[2].textContent.includes("cannot be read, so it cannot be opened here"), "the damaged one says so");
  eq(items[2].querySelector("details"), null, "a damaged session offers no replay");
  eq(items[0].querySelector("button"), null, "a saved session has no button");
  // the replay details load on demand
  const details = items[0].querySelector("details");
  eq(t.world.count("GET", /^api\/live\/sessions\/[^/]+$/), 0, "nothing is asked for before the details are opened");
  details.open = true;
  details.dispatchEvent(new Event("toggle"));
  await until(() => /simulated_sine_p001\.csv to simulated_sine_p002\.csv: 400,000 rows/.test(details.textContent), 3000, "no files");
  check(details.textContent.includes("untested_serial_belt.csv: 9 rows"), "one part: the plain name");
  check(details.textContent.includes("by up to 3,600 seconds"), "the server's sentence about the shift limit");
  check(!LEAK.test(details.textContent), `the replay information holds a path, an address or an identifier: ${(LEAK.exec(details.textContent) || [""])[0]}`);
  eq(t.world.count("GET", "api/live/sessions/20261116-101500"), 1, "one request, for this session");
  details.open = false;
  details.dispatchEvent(new Event("toggle"));
  details.open = true;
  details.dispatchEvent(new Event("toggle"));
  await sleep(0);
  eq(t.world.count("GET", "api/live/sessions/20261116-101500"), 1, "opened again: no second request");
  // rebuild: the warning and the button of an interrupted session that may still run
  const rb = t.byText("button", "Rebuild anyway");
  check(items[1].textContent.includes("This session may still be recording in another window."), "the warning is shown before the button is pressed");
  t.shown();                                                              // (the words are collected now: after the rebuild the warning is gone)
  eq(rb.getAttribute("aria-label"), "Rebuild anyway: P01, 2026-11-15 10:21:00 UTC", "the button names its session");
  world.rebuildWarnings = ["This session may still be recording in another GazeWake window, so the rebuilt files may not be complete."];
  rb.focus();
  rb.click();
  await until(() => /The files for the viewer were made again/.test(t.q(".lv-sessionmessage").textContent), 3000, "no rebuild message");
  check(t.q(".lv-sessionmessage").textContent.includes("may not be complete"), "the server's warning is shown with it");
  eq(t.world.calls.filter((c) => /rebuild$/.test(c.path)).map((c) => [c.path, c.body]), [["api/live/sessions/20261115-102100/rebuild", {}]], "the route and the body");
  eq(t.qa(".lv-session").map((x) => x.querySelector(".lv-statetext").textContent.split(" - ")[0]), ["Saved", "Saved", "Cannot be read"], "the session is saved now");
  eq(t.byText("button", "Check for new sessions").disabled, false, "the refresh button");
  t.shown();
});

add("tab: sessions are listed and rebuilt without any live.json, and the server's notes about the list are shown", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: [], config: { state: "missing", text: "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one.", problems: [] }, sessions: [{ id: "20261115-102100", label: "P01", state: "interrupted" }] });
  world.notes = ["GazeWake could not find its own folder, so no live sessions are listed."];
  const t = await mountTab(world);
  await t.show();
  eq(t.qa(".lv-session").length, 1, "the session is there");
  eq(t.qa(".lv-servernotes .lv-note").map((x) => x.textContent), world.notes, "the note of the server");
  t.byText("button", "Rebuild the files").click();
  await until(() => /were made again/.test(t.text()), 3000, "no rebuild");
  eq(t.world.violations, [], "nothing unexpected");
  eq(t.qa(".lv-card").length, 0, "still no source");
  // the empty list is a calm sentence
  const w2 = makeWorld(a, { sources: [] });
  const t2 = await mountTab(w2);
  await t2.show();
  eq(t2.q(".lv-sessionsempty .lv-empty-title").textContent, "No session yet", "no session yet");
  check(t2.text().includes("A session appears here after a recording. It stays on this PC."), "and says what happens");
  t.shown();
  t2.shown();
});

add("tab: Read live.json again: the new sources appear as cards, a busy server's refusal is shown in its words, the focus stays on the button", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: [], config: { state: "missing", text: "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one.", problems: [] } });
  const t = await mountTab(world);
  await t.show();
  const btn = () => t.byText("button", "Read live.json again");
  world.busyReload = true;
  btn().focus();
  btn().click();
  await until(() => /live\.json could not be read again/.test(t.text()), 3000, "no refusal");
  check(t.text().includes("A source or a recording is still running."), "the sentence of the server");
  eq(document.activeElement, btn(), "the focus is on the button");
  world.busyReload = false;
  world.afterReload = () => { world.sources.set("sine", world.sources.get("sine")); world.config = { state: "ok", text: "Live input lists 1 source.", problems: [] }; const w2 = makeWorld(a, { sources: ["sine"] }); world.sources.set("sine", w2.sources.get("sine")); };
  btn().click();
  await until(() => t.qa(".lv-card").length === 1, 3000, "no card after the file was read again");
  eq([t.q(".lv-banner").hidden, t.q(".lv-empty").hidden, t.q(".lv-title ~ .lv-actions").hidden], [false, true, true], "the banner is there, the empty state is gone, the button is gone");
  eq(t.world.calls.filter((c) => c.path === L.PATHS.reload).map((c) => c.body), [{}, {}], "the body is {}");
  t.shown();
});

add("tab: when live.json is read again the server's sources are made anew (another clock base, run numbers from 1): what the tab holds of the old ones is dropped, and the next poll asks from nothing", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"], config: { state: "ok", text: "Live input lists 1 source.", problems: ["Source 2: its settings are not usable, so it is left out."] } });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(5000);
  const held = t.state().sources.sine;
  check(held.cursor > 0 && held.run === 1 && held.received > 0 && held.held > 0, `premise: the tab holds values of run 1 (${JSON.stringify([held.cursor, held.run, held.received, held.held])})`);
  world.stop("sine");
  await t.step(1000);
  world.t0ns = "1700000900000000000";                                           // the new service of the server counts from its own start
  world.afterReload = () => { const w2 = makeWorld(a, { sources: ["sine"] }); world.sources.set("sine", w2.sources.get("sine")); };
  t.byText("button", "Read live.json again").click();
  await until(() => /live\.json was read again/.test(t.text()), 3000, "no answer to the reload");
  const after = t.state().sources.sine;
  eq([after.cursor, after.gapCursor, after.run, after.received, after.read, after.dropped, after.held, after.gaps], [0, 0, null, 0, 0, 0, 0, 0], "the old values, cursors and counts are gone");
  world.start("sine");                                                           // run 1 of the new service: the same number as the old run 1
  await t.step(1000);
  const poll = t.world.calls.filter((c) => c.path === L.PATHS.poll).at(-1);
  eq(poll.body.streams.sine, { run: null, cursor: 0, gaps: 0 }, "the poll asks as for a source never read: no run, from the start, no gap seen");
  const now = t.state().sources.sine;
  eq([now.run, now.dropped, now.received === now.held], [1, 0, true], "what is held is the new run only, and nothing counts as lost");
  t.shown();
});

add("tab: a status answer with another clock base (a second window made the server read live.json again) makes the tab drop what it holds of the old sources at once", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(5000);
  const held = t.state().sources.sine;
  check(held.cursor > 0 && held.run === 1 && held.received > 0 && held.held > 0, `premise: the tab holds values of run 1 (${JSON.stringify([held.cursor, held.run, held.received, held.held])})`);
  world.stop("sine");
  await t.step(1000);
  const same = t.state().sources.sine;
  await t.handle.internals.loadStatus({ quiet: true });
  eq([t.state().sources.sine.cursor, t.state().sources.sine.held], [same.cursor, same.held], "the same clock base again: nothing is dropped");
  world.t0ns = "1700000900000000000";                                           // another window: the server made its sources anew (this tab did nothing)
  const w2 = makeWorld(a, { sources: ["sine"] });
  world.sources.set("sine", w2.sources.get("sine"));
  await t.handle.internals.loadStatus({ quiet: true });
  const after = t.state().sources.sine;
  eq([after.cursor, after.gapCursor, after.run, after.received, after.read, after.dropped, after.held, after.gaps, after.polled], [0, 0, null, 0, 0, 0, 0, 0, false], "the old values, cursors and counts are gone");
  world.start("sine");                                                           // run 1 of the new service: the same number as the old run 1
  await t.step(1000);
  const poll = t.world.calls.filter((c) => c.path === L.PATHS.poll).at(-1);
  eq(poll.body.streams.sine, { run: null, cursor: 0, gaps: 0 }, "the poll asks as for a source never read: no run, from the start, no gap seen");
  const now = t.state().sources.sine;
  eq([now.run, now.dropped, now.received === now.held], [1, 0, true], "what is held is the new run only, and nothing counts as lost");
  t.shown();
});

add("tab: the card stops saying that its values are being recorded the moment Stop recording was answered, without waiting for the next answer about the source", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  const start = () => t.byText("button", "Start recording"), stop = () => t.byText("button", "Stop recording");
  const line = () => t.card("sine").querySelector(".lv-inrecording");
  await t.round();
  start().click();
  await until(() => !stop().disabled, 3000, "Stop did not come on");
  await t.round();
  eq(line().hidden, false, "while it records, the card says so");
  const asked = t.world.count("POST", L.PATHS.poll) + t.world.count("GET", L.PATHS.status);
  stop().click();
  await until(() => /was stopped and saved/.test(t.q(".lv-recmessage").textContent), 3000, "no stop");
  eq(t.world.count("POST", L.PATHS.poll) + t.world.count("GET", L.PATHS.status), asked, "premise: no answer about the source has come since (the timers are the test's)");
  eq(line().hidden, true, "the card no longer says that its values are being recorded, although its last answer from the server still said so");
  t.shown();
});

add("tab: the hover shows the values nearest to the pointer in words and the guide in the chart; leaving clears both", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(10000);
  const canvas = t.canvas("sine");
  const r = canvas.getBoundingClientRect();
  const w = widthOf(canvas);
  const x = 54 + (w - 62) * (25 / 30);                                    // five seconds from the right edge of the plot (10 s of values are held)
  canvas.dispatchEvent(new PointerEvent("pointermove", { clientX: r.left + x, clientY: r.top + 20, bubbles: true }));
  const readout = t.card("sine").querySelector(".lv-readout");
  eq(readout.hidden, false, "the readout is there");
  check(/^(?:4\.9|5\.0|5\.1) s ago: Wave A -?\d[\d.e-]* a\.u\.; Wave B -?\d/.test(readout.textContent), `the readout says: ${readout.textContent}`);
  check(t.frame("sine").dashes.some((d) => d.length === 2 && d[0] === 2 && d[1] === 2), "a dashed guide was drawn");
  canvas.dispatchEvent(new PointerEvent("pointerleave", { bubbles: true }));
  eq(readout.hidden, true, "cleared");
  check(!t.frame("sine").dashes.some((d) => d.length === 2 && d[0] === 2 && d[1] === 2), "no guide any more");
});

add("tab: the keys of the player stop at a field of this tab (the arrow keys and the letters A, G and S in the label field), but not at a button", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"] });
  const t = await mountTab(world);
  await t.show();
  let reached = 0;
  const onDoc = () => { reached++; };
  document.addEventListener("keydown", onDoc);
  live.push(() => document.removeEventListener("keydown", onDoc));
  const input = t.q('input[type="text"]');
  for (const key of ["ArrowLeft", "a", "g", "s", "3", "Home"]) input.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  eq(reached, 0, "none of them reached the page");
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "x", bubbles: true }));
  eq(reached, 1, "another letter goes on (the page ignores a field itself)");
  t.byText("button", "Start").dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
  eq(reached, 2, "an arrow key on a button goes on to the player");
});

add("tab: every control has a name, the state lines are live regions, the headings give the page a shape, no control sits where it cannot be reached", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine", "belt"], sessions: [{ id: "20261115-102100", label: "P01", state: "interrupted" }] });
  world.start("sine");
  const t = await mountTab(world);
  await t.show();
  await t.step(2000);
  const nameOf = (e) => (e.getAttribute("aria-label") || (e.labels && e.labels[0] && e.labels[0].textContent) || e.textContent || "").trim();
  const controls = t.qa("button, input, select, summary");
  check(controls.length >= 12, `${controls.length} controls`);
  const unnamed = controls.filter((e) => !nameOf(e));
  eq(unnamed.map((e) => `${e.tagName} ${e.className}`), [], "every control has a name");
  eq(t.qa("[tabindex]").filter((e) => e.getAttribute("tabindex") !== "-1").length, 0, "no tabindex that changes the order: it is the page's order (a -1 only lets the page put the focus on a heading, and is not in the order)");
  check(t.qa("[tabindex]").every((e) => e.matches(".lv-session [data-heading]")), "the only elements with a tabindex are the headings of sessions");
  check(t.qa("[role=status][aria-live=polite]").length >= 6, "the status lines are polite live regions");
  eq(t.qa(".lv-state, .lv-facts, .lv-latest, canvas, .lv-recstate, .lv-recfacts").filter((e) => e.getAttribute("aria-live")).length, 0, "the values that change four times a second and the elapsed time of a recording are not announced");
  eq(t.qa("section.lv-section").every((s) => s.getAttribute("aria-labelledby") && t.q(`#${s.getAttribute("aria-labelledby")}`)), true, "each section is named by its heading");
  eq(t.qa("article.lv-card").every((s) => s.getAttribute("aria-labelledby") && t.q(`#${s.getAttribute("aria-labelledby")}`)), true, "each card is named by its title");
  eq([t.qa("h3").map((x) => x.textContent), t.qa("h4").length > 0], [["Sources", "Record", "Sessions"], true], "the headings");
  eq(t.qa("table").every((x) => x.querySelector("caption") && x.querySelectorAll("th[scope=col]").length === 3), true, "the tables have a caption and column headings");
  const ids = t.qa("[id]").map((x) => x.id);
  eq(ids.length, new Set(ids).size, "no id twice");
  t.shown();
});

add("tab: nothing is stored in the browser, no markup is made from text, no request goes out but through the api object (the fake saw them all; the browser's own list of requests holds none for the live routes)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"], sessions: [{ id: "20261115-102100", label: "<script>window.__x=1</script>" }] });
  world.start("sine");
  const writes = [], reads = [];
  const proto = Storage.prototype, set = proto.setItem, get = proto.getItem;
  proto.setItem = function (k, v) { writes.push(k); return set.call(this, k, v); };
  proto.getItem = function (k) { reads.push(k); return get.call(this, k); };
  live.push(() => { proto.setItem = set; proto.getItem = get; });
  const t = await mountTab(world);
  await t.show();
  await t.step(3000);
  t.byText("button", "Start recording").click();
  await until(() => t.state().recording, 3000, "no recording");
  t.byText("button", "Stop recording").click();
  await until(() => !t.state().recording, 3000, "the recording did not stop");
  eq([writes, reads], [[], []], "no value was written to or read from the browser's storage");
  eq([t.host.querySelector("script"), window.__x], [null, undefined], "a label with markup is text");
  const seen = performance.getEntriesByType("resource").filter((r) => /api\/live\//.test(r.name));
  eq(seen.map((r) => r.name), [], "the browser made no request for a live route: everything went through the api object");
  const css = [...document.querySelectorAll('link[rel~="stylesheet"]')].filter((l) => l.href === L.STYLE_URL);
  eq(css.length, 1, "the style sheet is linked once");
});

add("tab: the colours come from the page (light, dark and forced colours) and the lines are told apart without colour when the colours are forced", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["wide"] });
  world.start("wide");
  const t = await mountTab(world);
  await t.show();
  await t.step(5000);
  const forced = matchMedia("(forced-colors: active)").matches;
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  const theme = L.readTheme(t.host.querySelector(".lv-root"));
  const rgb = (s) => (/^rgb/.test(s) ? s : "?");
  eq([theme.series.length, theme.forced], [8, forced], "eight series colours; the theme knows the colours are forced");
  for (const [k, v] of Object.entries({ surface: theme.surface, ink: theme.ink, grid: theme.grid, gapEdge: theme.gapEdge })) check(/^rgba?\(/.test(v), `${k} is a resolved colour: ${v}`);
  if (!forced) {
    eq([rgb(theme.surface), rgb(theme.ink)], dark ? ["rgb(26, 26, 25)", "rgb(240, 239, 236)"] : ["rgb(252, 252, 251)", "rgb(11, 11, 11)"], `the surface and the ink of the ${dark ? "dark" : "light"} scheme`);
    eq([rgb(theme.series[0]), rgb(theme.series[1])], dark ? ["rgb(57, 135, 229)", "rgb(217, 89, 38)"] : ["rgb(42, 120, 214)", "rgb(235, 104, 52)"], "the first two series colours: blue and orange of the viewer's palette");
    eq(new Set(theme.series).size, 8, "eight colours");
  } else {
    eq(new Set(theme.series).size, 1, "forced colours: one colour for every series");
  }
  const fr = t.frame("wide");
  const strokes = [0, 1, 2, 3].map((k) => stripStrokes(fr, k)[0]);
  if (forced) {
    eq(strokes.map((s) => s.dash), [[], [7, 3], [2, 3], [9, 3, 2, 3]], "forced colours: the first four strips have four different dash patterns");
  } else {
    eq(strokes.map((s) => s.dash), [[], [], [], []], "no dashes in the colour modes");
    eq(new Set(strokes.map((s) => s.style)).size, 4, "four strips, four colours");
  }
  t.shown();
});

add("tab: layout: the tab fits the drawer of a small laptop window (393 px) with eight sources: nothing is wider than its box, the banner and the state line stay at the top, and eleven tabs in the real drawer fit on at most three lines", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine", "belt", "net", "wide"] });
  for (const id of ["sine", "belt", "net", "wide"]) world.start(id);
  const t = await mountTab(world, { width: 393 });
  await t.show();
  await t.step(6000);
  const root = t.q(".lv-root");
  eq(root.scrollWidth <= root.clientWidth + 1, true, `the tab is ${root.scrollWidth} px wide in a box of ${root.clientWidth}`);
  const wide = t.qa("*").filter((e) => e.getBoundingClientRect().right > t.host.getBoundingClientRect().right + 1 && getComputedStyle(e).position !== "absolute");
  eq(wide.map((e) => `${e.tagName}.${e.className}`).slice(0, 3), [], "nothing reaches out of the box");
  const bar = t.q(".lv-statusbox");
  eq(getComputedStyle(bar).position, "sticky", "the state line and the banner are sticky");
  for (const c of t.qa("canvas")) check(c.getBoundingClientRect().width <= t.host.getBoundingClientRect().width, "a canvas is wider than the tab");
  // the real drawer with eleven tabs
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
  t.shown();
});

add("tab: bounded memory, no value lost: four sources at 200 values a second for an hour of the fake's clock, a poll every two seconds of it (3,600 s = 1,800 rounds): everything read is in the count, everything held is within the bound, and the bound was reached and not passed", async () => {
  const a = await api();
  const ids = ["s1", "s2", "s3", "s4"];
  const defs = Object.fromEntries(ids.map((id) => [id, { id, kind: "simulated", label: id.toUpperCase(), channels: CH(1), rateHz: 200, capacity: 24000 }]));
  const world = makeWorld(a, { sources: [], defs });
  for (const id of ids) world.sources.set(id, undefined);
  world.sources.clear();
  // makeWorld takes ids of DEFS: add these by hand
  for (const id of ids) { const w2 = makeWorld(a, { sources: ["sine"], defs: { sine: defs[id] } }); const s = w2.sources.get("sine"); s.def = { ...defs[id] }; world.sources.set(id, s); }
  for (const id of ids) world.start(id);
  const t = await mountTab(world, { noSpy: true });
  await t.show();
  const bytes0 = {};
  let maxCells = 0, sawCap = false;
  const STEP = 2000, STEPS = 1800;
  for (let i = 1; i <= STEPS; i++) {
    world.advance(STEP);
    await t.round();
    if (i % 150 === 0 || i === STEPS) {
      for (const id of ids) {
        const s = t.state().sources[id];
        const produced = world.produced.get(id);
        if (s.read + s.dropped !== produced) throw new Error(`step ${i}, ${id}: ${s.read} read + ${s.dropped} dropped is not the ${produced} made`);
        if (s.held > s.cap || s.cells > s.cap) throw new Error(`step ${i}, ${id}: ${s.held} held in a ring of ${s.cap}`);
        if (s.held === s.cap) sawCap = true;
        maxCells = Math.max(maxCells, s.cells);
        if (s.held === s.cap && bytes0[id] === undefined) bytes0[id] = s.bytes;
        if (bytes0[id] !== undefined && s.bytes !== bytes0[id]) throw new Error(`${id}: the memory of the store changed (${s.bytes} against ${bytes0[id]})`);
      }
    }
  }
  const end = t.state().sources;
  eq(ids.map((id) => end[id].read), ids.map(() => 720000), "3,600 s x 200 values a second = 720,000 values per source, every one of them read");
  eq(ids.map((id) => end[id].dropped), [0, 0, 0, 0], "none dropped: each answer held 400 rows against a limit of 2,000");
  eq(ids.map((id) => end[id].received), ids.map(() => 720000), "and every one of them added");
  eq(sawCap, true, "the ring was full at some check (60,000 points for one channel): the bound was exercised");
  eq(ids.map((id) => end[id].held), ids.map(() => 60000), "60,000 points held per source, not 720,000");
  eq(ids.map((id) => end[id].bytes), ids.map(() => 60000 * 8 + 60000 * 4 + 60000), "540,000 bytes per source, the same at the end as when it first filled");
  check(maxCells <= L.MAX_CELLS, `${maxCells} cells held at most`);
  eq([t.state().requests.poll <= STEPS + 2, t.world.violations], [true, []], "one poll per round, nothing refused");
  eq(t.timers.pending().length, 1, "and one timer");
});

add("tab: a burst: 90,000 rows waiting at 1,000 values a second (a tab that was hidden for 90 s) are read in answers of at most 2,000 rows without waiting between them, and none is lost", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["sine"], capacity: 120000, defs: { sine: { rateHz: 1000 } } });
  world.start("sine");
  const t = await mountTab(world, { noSpy: true, options: { maxCatchUp: 100 } });
  await t.show();
  world.advance(90000);                                                  // 90,000 rows
  const before = t.world.count("POST", L.PATHS.poll);
  await t.round();
  const polls = t.world.count("POST", L.PATHS.poll) - before;
  const s = t.state().sources.sine;
  eq([s.read, s.dropped, s.cursor], [90000, 0, 90000], "all 90,000 read, none dropped");
  eq(polls, 45, "45 answers of 2,000 rows in one round, and no 46th to find out that nothing is left (the source says how far it has got)");
  eq(t.world.calls.filter((c) => c.path === L.PATHS.poll).every((c) => c.body.max === 2000), true, "each asked for at most 2,000");
  eq(s.held, 60000, "60,000 held (the ring of the page)");
  eq(t.world.violations, [], "nothing refused");
});

add("tab: a wide source: 60 channels at 166 values a second fit the memory bound (10,000 points) and the server's limit of 100,000 numbers per answer is respected (1,666 rows)", async () => {
  const a = await api();
  const world = makeWorld(a, { sources: ["wide"], capacity: 20000, defs: { wide: { channels: CH(60), rateHz: 166 } } });
  world.start("wide");
  const t = await mountTab(world, { noSpy: true });
  await t.show();
  world.advance(30000);                                                  // 4,980 rows
  await t.round();
  const s = t.state().sources.wide;
  eq([s.cap, s.read, s.dropped], [10000, 4980, 0], "10,000 points of 60 channels are 600,000 cells");
  world.advance(30000);
  await t.round();
  eq([t.state().sources.wide.read, t.state().sources.wide.held, t.state().sources.wide.cells], [9960, 9960, 597600], "all read; 9,960 held; 597,600 cells: under the bound");
  eq(t.world.violations, [], "nothing refused");
});

add("wording: every sentence of the page's own, shown or not (TEXT with sample numbers, the states, the gap kinds, the connection basis, the fallbacks) goes through the same lint as what the tab showed", () => {
  const strings = [];
  for (const [k, v] of Object.entries(L.TEXT)) {
    if (typeof v === "string") strings.push(v);
    else if (typeof v === "function") strings.push(v(...(k === "sessionFacts" ? [{ streams: [1, 2], gapCount: 3 }] : Array.from({ length: v.length }, () => 3))));
    else if (v && typeof v === "object") strings.push(...Object.values(v));
  }
  for (const group of [L.BASIS_TEXT, L.GAP_WORDS, L.STATE_FALLBACK, L.FALLBACK_TEXT]) strings.push(...Object.values(group));
  check(strings.length >= 120 && strings.every((s) => typeof s === "string" && s.length > 1), `${strings.length} sentences, every one a text`);
  const box = document.createElement("div");
  document.body.append(box);
  live.push(() => box.remove());
  for (const s of strings) { const p = document.createElement("p"); p.textContent = s; box.append(p); }
  const list = collect(box);
  eq(forbiddenIn(list), [], "words that must not appear in a sentence of the page");
  eq(list.filter((x) => LEAK.test(x)), [], "a path, an address or an identifier in a sentence of the page");
  check(strings.some((s) => /Rebuild makes the files/.test(s)) && strings.some((s) => /could not be rebuilt/.test(s)) && strings.some((s) => /Times come from the device's own clock/.test(s)), "the sentences that no case shows were in the sweep");
  return `${list.length} sentences swept`;
});

add("scene helpers: the tab can be opened in the states that the drivers look at", async () => {
  for (const name of Object.keys(scenes)) check(typeof scenes[name] === "function", `the scene ${name}`);
  eq(Object.keys(scenes).sort(), ["empty", "gap", "recording", "running", "sessions"], "the scenes");
});

add("wording: no word of an inner state, no claim about a time or a sensor, no named device or product, no path, address or identifier in anything the tab showed in all the cases before this one", async () => {
  const list = collectedTexts().map((x) => x.text);
  check(list.length > 60, `only ${list.length} different texts were collected - the cases before this one did not show enough`);
  eq(forbiddenIn(list), [], "words that must not appear");
  const leaks = list.filter((x) => LEAK.test(x) && !/^(?:The disk|This file|Free space)/.test(x));
  eq(leaks.slice(0, 3), [], "texts that look like a path, an address or an identifier");
  const all = list.join(" ");
  for (const needle of ["Some sources here are made-up or not yet tested with a real device.", "Made-up data", "Unverified", "Nothing is uploaded. How each source connects is written on its card.", "a recording takes its values from the source, not from this page", "It does not check a sensor",
    "GazeWake never changes that file", "No sources listed", "Latest values", "Start a source first.", "Rebuild", "may still be recording in another window"]) {
    check(all.includes(needle), `the tab never showed: ${needle}`);
  }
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
  /** Two sources that run, a dropped block in the first: window.__live = {t, world}. */
  async running() {
    const world = makeWorld(await api(), { sources: ["sine", "belt"] });
    world.start("sine");
    world.start("belt");
    const t = await mountTab(world, { realTimers: false });
    await t.show();
    await t.step(4000);
    world.dropRows("sine", 50);
    await t.step(5000);
    window.__live = { t, world };
  },
  /** The same, with a gap in the line and a recording that runs. */
  async gap() {
    await scenes.running();
    const { t, world } = window.__live;
    t.byText("button", "Start recording").click();
    await until(() => t.state().recording, 3000, "no recording");
    await t.step(1000);
  },
  /** A recording that runs and a low disk: window.__live = {t, world}. */
  async recording() {
    await scenes.running();
    const { t, world } = window.__live;
    t.byText("button", "Start recording").click();
    await until(() => t.state().recording, 3000, "no recording");
    world.freeMb = 150;
    world.lowDisk = "The disk has only about 150 MB free, so the recording was stopped to keep the files safe. Free some space and start again.";
    await t.step(1000);
    await t.step(1000);
  },
  /** switched on, live.json missing. */
  async empty() {
    const world = makeWorld(await api(), { sources: [], config: { state: "missing", text: "Live input is switched on, but GazeWake's folder has no live.json yet, so no sources are listed. The person who set up GazeWake can add one.", problems: [] } });
    const t = await mountTab(world);
    await t.show();
    window.__live = { t, world };
  },
  /** Saved, interrupted and damaged sessions. */
  async sessions() {
    const world = makeWorld(await api(), { sources: ["sine"], sessions: [
      { id: "20261116-101500", label: "P02", durationS: 3725, streams: [{ id: "sine", kind: "simulated", parts: 2, rows: 400000, exportedRows: 400000 }], gaps: 3 },
      { id: "20261115-102100", label: "P01", state: "interrupted", stoppedText: "GazeWake or the PC stopped before this session was closed. The values that were written are kept.", signals: "none", maybeRunning: true, durationS: 12 },
      { id: "20261114-090000", label: "", state: "damaged" }] });
    const t = await mountTab(world);
    await t.show();
    window.__live = { t, world };
  },
};
