// Browser self-test of the Alignment tab and of the panels' reaction to 'data:reloaded'.
// Runs on the REAL server with a SYNTHETIC export (tools/selftest_alignment.py makes both and starts Edge). The viewer is built here with the Alignment
// tab as the only tool in the drawer; the checks click, type and look at what is drawn. The result is posted to api/selftest.
// ?only=<text> runs the checks whose name contains the text; ?scene=<name> builds one state of the tab and stops (pictures taken by the driver).
import { start } from "../js/main.js";
import * as api from "../js/api.js";
import { mount as mountAnalysis } from "../js/analysis.js";
import { readTheme } from "../js/tracks.js";
import { binOf, scaleFraction, trackValueAt, prepareTrack } from "../js/map.js";
import * as al from "../js/alignment.js";

const incidents = [];
document.addEventListener("securitypolicyviolation", (e) => incidents.push(`blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}`));
window.addEventListener("error", (e) => incidents.push(`${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => incidents.push(`unhandled promise failure: ${e.reason && e.reason.message || e.reason}`));

const params = new URLSearchParams(location.search);
const only = (params.get("only") || "").toLowerCase();
const sceneName = params.get("scene");
const logBox = document.getElementById("log");
const results = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { logBox.textContent += `\n${s}`; logBox.scrollTop = logBox.scrollHeight; };
const post = (payload) => fetch(`${api.base}api/selftest`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });

function check(condition, message) {
  if (!condition) throw new Error(message);
}
const near = (a, b, tol) => Math.abs(a - b) <= tol;

async function until(condition, ms, message) {
  const t0 = performance.now();
  for (;;) {
    const v = condition();
    if (v) return v;
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(15);
  }
}

async function test(name, fn) {
  if (only && !name.toLowerCase().includes(only)) return;
  const t0 = performance.now();
  let ok = true;
  let detail = "";
  try {
    detail = (await fn()) || "";
  } catch (e) {
    ok = false;
    detail = e && e.message ? e.message : String(e);
  }
  results.push({ name, ok, detail, ms: Math.round(performance.now() - t0) });
  log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  - ${detail}` : ""}`);
}

// ---------------------------------------------------------------- the viewer with the Alignment tab

const TABS = [{ id: "alignment", label: "Alignment", module: "./alignment.js" }, { id: "metrics", label: "Metrics", module: "./metrics.js" }, { id: "gaze", label: "Gaze", module: "./gazemap.js" }];
const DEMO = "sig_shiftdemo_demo_signal";                 // the imported file of the driver: steps of 10 s that differ from step to step
const DEMO_SOURCE = "imported: shiftdemo";
let app = null;
let puts = [];                                            // every body the page sent with PUT api/rec/<rid>/alignment
const hooks = { put: (path, body) => api.putJson(path, body), get: (path) => api.getJson(path) };

async function buildSkeleton() {
  const html = await (await fetch(api.base)).text();
  const doc = new DOMParser().parseFromString(html, "text/html");
  const nodes = [...doc.body.children].filter((n) => n.tagName !== "SCRIPT" && n.tagName !== "NOSCRIPT");
  for (const n of nodes.reverse()) document.body.prepend(document.importNode(n, true));
  check(document.getElementById("app") && document.getElementById("analysis"), "index.html lacks the page skeleton");
}

async function openApp() {
  if (app) { app.destroy(); app = null; }
  document.querySelectorAll(".al").forEach((n) => n.remove());
  api.prefs.remove("analysis");
  api.prefs.remove("tracks");
  puts = [];
  hooks.put = (path, body) => api.putJson(path, body);
  hooks.get = (path) => api.getJson(path);
  app = await start({
    search: "",
    api: { putJson: (path, body) => { puts.push(body); return hooks.put(path, body); }, getJson: (path) => hooks.get(path) },
    panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs: TABS }) },
  });
  check(!app.error, `the viewer did not open: ${app.error}`);
  return app;
}

const rid = () => app.ctx.session.rid;
const getDoc = () => api.getJson(`api/rec/${rid()}/alignment`);
const putDoc = (revision, offsets) => api.putJson(`api/rec/${rid()}/alignment`, { revision, offsets_s: offsets });

async function openTab() {
  app.ctx.analysis.open("alignment");
  await until(() => document.querySelector(".al-row, .al-none"), 10000, "the Alignment tab did not show its rows");
  await until(() => document.querySelector(".al-status").dataset.state !== "loading", 5000, "the tab stayed on 'loading'");
}

/** A clean start: no shifts on the server, a new viewer, the tab open, the imported signal and the heart rate in view. */
async function fresh() {
  const [{ rid: only1 }] = await api.getJson("api/library");
  await api.putJson(`api/rec/${only1}/alignment`, { revision: null, offsets_s: {} });
  await openApp();
  await openTab();
  const { ctx } = app;
  ctx.visible.ids.splice(0, ctx.visible.ids.length, DEMO);                  // one row, at the top of the signal panel (the window is only 720 px high)
  ctx.bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: [...ctx.visible.ids] } }));
  ctx.clock.seek(0);
  ctx.view.set(0, 60000);
  return app;
}

const row = (source) => document.querySelector(`.al-row[data-source="${source}"]`);
const reloaded = (bus, ms = 8000) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => { bus.removeEventListener("data:reloaded", on); reject(new Error(`data:reloaded did not come within ${ms} ms`)); }, ms);
  const on = (e) => { clearTimeout(timer); resolve(e.detail); };
  bus.addEventListener("data:reloaded", on, { once: true });
});
const statusState = () => document.querySelector(".al-status").dataset.state;
const nudge = (source, delta) => row(source).querySelector(`.al-nudge[data-delta="${delta}"]`);
const typeAndEnter = (source, text) => {
  const input = row(source).querySelector(".al-input");
  input.value = text;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
};

// ---------------------------------------------------------------- what is drawn

const hex = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));

/** Centres (CSS pixels, from the left edge of the plot) of the vertical strokes of a step track's line: the boundaries between steps. */
function risers(trackId) {
  const tr = app.panels.tracks.probe;
  tr.flush();
  const g = tr.geometry();
  const r = g.rows.find((q) => q.id === trackId);
  check(r, `no row for ${trackId} in the signal panel`);
  const index = g.rows.indexOf(r);
  const theme = readTheme(tr.root);
  const ink = hex(theme.series[tr.series(trackId).index % theme.series.length]);
  const bg = hex(index % 2 ? theme.surfaceAlt : theme.surface);
  const W = tr.canvas.width;
  const top = Math.max(0, Math.round((r.top - g.scrollTop) * g.sy)), h = Math.min(Math.round(r.height * g.sy), tr.canvas.height - top);
  check(h > 20, `the row of ${trackId} is not on screen (the signal panel is ${tr.canvas.height} device px high)`);
  const px = tr.canvas.getContext("2d").getImageData(0, top, W, h).data;
  const l1 = (i, c) => (px[i + 3] < 250 ? Infinity : Math.abs(px[i] - c[0]) + Math.abs(px[i + 1] - c[1]) + Math.abs(px[i + 2] - c[2]));
  const full = Math.abs(ink[0] - bg[0]) + Math.abs(ink[1] - bg[1]) + Math.abs(ink[2] - bg[2]);
  const counts = new Int32Array(W);
  for (let y = 0; y < h; y++) for (let x = 0; x < W; x++) if (l1((y * W + x) * 4, ink) < 0.6 * full) counts[x]++;
  const out = [];
  let x = Math.ceil(50 * g.sx);                           // (the numbers of the vertical scale are drawn at the left edge)
  while (x < W) {
    if (counts[x] >= 0.3 * h) {
      let a = x;
      while (x < W && counts[x] >= 0.3 * h) x++;
      out.push(((a + x - 1) / 2 + 0.5) / g.sx);
    } else x++;
  }
  return { centres: out, plotW: g.plotW, info: `row ${index} of ${g.rows.length}, ${W}x${h} device px, ink ${ink}, background ${bg}, columns with ink ${Array.from(counts, (c, x) => (c >= 8 ? `${x}:${c}` : null)).filter(Boolean).join(' ')}; view ${app.ctx.view.t0}-${app.ctx.view.t1}` };
}

/** Every riser that is still on screen after moving by dx pixels must be found there; at least `min` of them. */
function movedBy(before, after, dx, plotW, min = 3) {
  let matched = 0;
  for (const b of before) {
    const want = b + dx;
    if (want < 55 || want > plotW - 6) continue;
    if (!after.some((a) => near(a, want, 1.6))) throw new Error(`the stroke at ${b.toFixed(1)} px should now be at ${want.toFixed(1)} px, strokes are at ${after.map((a) => a.toFixed(1)).join(", ")}`);
    matched++;
  }
  check(matched >= min, `only ${matched} strokes could be compared (strokes before: ${before.map((a) => a.toFixed(1)).join(", ")})`);
  return matched;
}

const tOf = (id) => Array.from(app.ctx.data.tracks[id].t_ms);

// ---------------------------------------------------------------- colours

function rgb(text) {
  const m = /rgba?\(([^)]+)\)/.exec(text);
  const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
  return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
}
function backdrop(el) {
  for (let e = el; e; e = e.parentElement) {
    const c = rgb(getComputedStyle(e).backgroundColor);
    if (c.a > 0.5) return c;
  }
  return { r: 255, g: 255, b: 255 };
}
const lum = (c) => [c.r, c.g, c.b].reduce((s, v, i) => s + [0.2126, 0.7152, 0.0722][i] * ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4), 0);
function contrast(el) {
  const a = lum(rgb(getComputedStyle(el).color)), b = lum(backdrop(el));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

// ================================================================ the checks

async function helperTests() {
  await test("helpers: rounding, the text of a shift, changing one shift, comparing, what a field holds", async () => {
    check(al.roundShift(0.1 + 0.2) === 0.3 && al.roundShift(-0.0004) === 0 && Object.is(al.roundShift(-0.0004), 0), "roundShift");
    check(al.fmtShift(12) === "+12 s" && al.fmtShift(-1.5) === "-1.5 s" && al.fmtShift(0) === "no shift" && al.fmtShift(0.0001) === "no shift" && al.fmtShift(NaN) === "no shift"
      && al.fmtShift(0.1 + 0.2) === "+0.3 s" && al.fmtShift(3600) === "+3600 s", "fmtShift");
    const a = { x: 1, y: 2 };
    const b = al.withShift(a, "y", 0);
    check(JSON.stringify(b) === '{"x":1}' && a.y === 2 && al.withShift(a, "z", -0.0004).z === undefined && al.withShift(a, "z", 1.2345).z === 1.235, "withShift");
    check(al.sameShifts({ x: 1 }, { x: 1.0004 }) && !al.sameShifts({ x: 1 }, { y: 1 }) && !al.sameShifts({ x: 1 }, {}) && al.sameShifts({}, {}), "sameShifts");
    const field = (value, validity = {}) => al.readField({ value, validity });
    check(field("12").value === 12 && field(" -3.5 ").value === -3.5 && field("+4").value === 4 && field("3600").value === 3600 && field("1e1").value === 10, "readField numbers");
    check(/Type a number of seconds first/.test(field("").message) && /Type a number of seconds first/.test(field("   ").message), "an empty field is not zero");
    check(/not a number/.test(field("", { badInput: true }).message) && /not a number/.test(field("abc").message) && /not a number/.test(field("Infinity").message), "readField text");
    check(/at most 3600 seconds/.test(field("3600.001").message) && /at most 3600/.test(field("-5000").message) && /at most 3600/.test(field("1e9").message), "readField limits");
    check(al.countText({ source: "wristband", tracks: 1 }) === "1 signal" && al.countText({ source: "route", tracks: 0 }) === "the map route"
      && al.countText({ source: "route", tracks: 1 }) === "the map route and 1 signal" && al.countText({ source: "air sensor", tracks: 5 }) === "5 signals", "countText");
  });
}

async function rowTests() {
  await test("rows: one per source the server offers, none for the eye tracker, the plain explanation, a visible state", async () => {
    await fresh();
    const doc = await getDoc();
    const rows = [...document.querySelectorAll(".al-row")];
    check(rows.map((r) => r.dataset.source).join("|") === doc.sources.map((s) => s.source).join("|"), `rows ${rows.map((r) => r.dataset.source)} vs ${doc.sources.map((s) => s.source)}`);
    for (const want of ["wristband", "air sensor", "weather station", "phone GPS", "route", DEMO_SOURCE]) check(doc.sources.some((s) => s.source === want), `${want} is not offered`);
    check(rows.every((r) => !/eye tracker|video|gaze|pupil/i.test(r.querySelector(".al-label").textContent)), "the eye tracker must not be offered");
    for (const r of rows) {
      const s = doc.sources.find((q) => q.source === r.dataset.source);
      check(r.querySelector(".al-label").textContent === s.label, `label of ${s.source}`);
      check([...r.querySelectorAll(".al-nudge")].map((b) => b.textContent).join(",") === "-10 s,-1 s,+1 s,+10 s", `nudge buttons of ${s.source}`);
      const input = r.querySelector(".al-input");
      check(input && input.type === "number" && input.min === "-3600" && input.max === "3600" && r.querySelector(".al-set") && r.querySelector(".al-reset"), `field and buttons of ${s.source}`);
      check(r.querySelector(".al-current").textContent === "No shift", `current shift of ${s.source}: ${r.querySelector(".al-current").textContent}`);
      check(r.querySelector(".al-note").textContent.includes(s.note), `alignment note of ${s.source}`);
    }
    check(row("route").querySelector(".al-count").textContent === "the map route and 1 signal", `route count: ${row("route").querySelector(".al-count").textContent}`);
    check(row(DEMO_SOURCE).querySelector(".al-count").textContent === "1 signal" && row(DEMO_SOURCE).querySelector(".al-label").textContent === 'Imported file "shiftdemo"', "imported file row");
    const text = document.querySelector(".al-intro").textContent;
    for (const part of ["Use this only when you know a clock is off, for example from a clap or another event you can see in both.",
      "Your shifts are saved with the recording and used in the numbers and exports. They are guesses until confirmed.", "+5 s moves a signal 5 seconds later",
      "cannot be shifted"]) check(text.includes(part), `explanation lacks: ${part}`);
    check(statusState() === "idle" && document.querySelector(".al-status").textContent === "No shifts yet.", `status: ${statusState()} ${document.querySelector(".al-status").textContent}`);
    check(document.querySelectorAll('link[href*="alignment.css"]').length === 1, "the stylesheet must be linked exactly once");
    check(!/undefined|NaN|\[object|null/.test(document.querySelector(".al").textContent), "no internal words on screen");
    return `${rows.length} rows: ${rows.map((r) => r.dataset.source).join(", ")}`;
  });

  await test("rows: a tab opened twice (or a second viewer) adds the stylesheet only once; a recording without shiftable sources says so", async () => {
    await openApp();
    await openTab();
    app.destroy();
    app = null;
    await openApp();
    await openTab();
    check(document.querySelectorAll('link[href*="alignment.css"]').length === 1, "one stylesheet link");
    const fake = { rid: "0123456789abcdef", alignment: { revision: 0, offsets_s: {} } };
    const host = document.createElement("div");
    document.body.append(host);
    const handle = al.mount(host, { session: fake, bus: new EventTarget(), api: { getJson: async () => ({ version: 1, revision: 0, offsets_s: {}, sources: [] }), putJson: async () => null } });
    await until(() => host.querySelector(".al-none"), 3000, "no message for a recording without sources");
    check(/no signal that can be shifted/.test(host.textContent) && !/undefined|NaN/.test(host.textContent), host.textContent);
    handle.destroy();
    host.remove();
  });
}

async function shiftTests() {
  await test("nudge: +10 s is sent with the revision, saved, and the tracks are fetched again IN PLACE and moved by exactly 10 s", async () => {
    await fresh();
    const { ctx } = app;
    const objectBefore = ctx.data.tracks[DEMO], before = tOf(DEMO).slice(0, 6), hrBefore = tOf("emp_hr_bpm").slice(0, 3), vBefore = Array.from(objectBefore.v.slice(0, 6));
    const rev0 = (await getDoc()).revision;
    const done = reloaded(ctx.bus);
    nudge(DEMO_SOURCE, 10).click();
    check(statusState() === "saving" && /Saving/.test(document.querySelector(".al-status").textContent), "the state says 'saving' at once");
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "Shift: +10 s (moved later on the timeline) - not saved yet", `the shift is shown at once, as not saved yet: ${row(DEMO_SOURCE).querySelector(".al-current").textContent}`);
    const detail = await done;
    check(detail.tracks === true && detail.route === true, `data:reloaded ${JSON.stringify(detail)}`);
    check(puts.length === 1 && puts[0].revision === rev0 && JSON.stringify(puts[0].offsets_s) === `{"${DEMO_SOURCE}":10}`, `PUT body ${JSON.stringify(puts)}`);
    const doc = await getDoc();
    check(doc.revision === rev0 + 1 && doc.offsets_s[DEMO_SOURCE] === 10, `server ${JSON.stringify(doc)}`);
    check(ctx.data.tracks[DEMO] === objectBefore, "the object the panels hold must stay the same one");
    const after = tOf(DEMO).slice(0, 6);
    check(after.every((t, i) => near(t, before[i] + 10000, 1e-6)), `times ${after} vs ${before}`);
    check(Array.from(objectBefore.v.slice(0, 6)).join() === vBefore.join(), "the values do not change");
    check(tOf("emp_hr_bpm").slice(0, 3).join() === hrBefore.join(), "another source did not move");
    await until(() => statusState() === "saved", 3000, "state 'saved'");
    check(/^Saved\./.test(document.querySelector(".al-status").textContent), document.querySelector(".al-status").textContent);
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "Shift: +10 s (moved later on the timeline)", "once the server has confirmed it, the row is plain");
    check(ctx.session.alignment.revision === doc.revision && ctx.session.alignment.offsets_s[DEMO_SOURCE] === 10, "ctx.session.alignment follows");
    check(row(DEMO_SOURCE).dataset.shifted === "true" && row("wristband").dataset.shifted === "false", "the shifted row is marked");
    check(ctx.session.notes.some((n) => /shifted by \+10 s by you/.test(n)), "the notes of the session carry the sentence");
    check(app.panels.tracks.probe.series(DEMO).t === ctx.data.tracks[DEMO].t_ms, "the signal panel works on the new time array");
  });

  await test("typing: 4.5 and Enter apply; the drawn steps move by 4.5 s worth of pixels; Reset brings them back", async () => {
    await fresh();
    const { ctx } = app;
    const base = risers(DEMO);
    check(base.centres.length >= 4, `only ${base.centres.length} strokes found before: ${base.centres} (${base.info})`);
    const span = ctx.view.t1 - ctx.view.t0, dx = (4500 * base.plotW) / span;
    let done = reloaded(ctx.bus);
    typeAndEnter(DEMO_SOURCE, "4.5");
    await done;
    const shifted = risers(DEMO);
    const n = movedBy(base.centres, shifted.centres, dx, base.plotW);
    check((await getDoc()).offsets_s[DEMO_SOURCE] === 4.5, "the typed number is the saved number");
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "Shift: +4.5 s (moved later on the timeline)", "shown as +4.5 s");
    done = reloaded(ctx.bus);
    row(DEMO_SOURCE).querySelector(".al-reset").click();
    await done;
    const back = risers(DEMO);
    movedBy(shifted.centres, back.centres, -dx, base.plotW);
    check(base.centres.length === back.centres.length && base.centres.every((b, i) => near(b, back.centres[i], 1.2)), `after Reset: ${back.centres} vs ${base.centres}`);
    const doc = await getDoc();
    check(Object.keys(doc.offsets_s).length === 0, `server after Reset ${JSON.stringify(doc)}`);
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "No shift" && row(DEMO_SOURCE).querySelector(".al-input").value === "", "the row shows no shift");
    return `${n} strokes moved by ${dx.toFixed(1)} px and back`;
  });

  await test("typing: a negative shift moves the data earlier; -3600 and 3600 are accepted", async () => {
    await fresh();
    const { ctx } = app;
    const before = tOf(DEMO).slice(0, 3);
    let done = reloaded(ctx.bus);
    typeAndEnter(DEMO_SOURCE, "-2.5");
    await done;
    check(tOf(DEMO).slice(0, 3).every((t, i) => near(t, before[i] - 2500, 1e-6)), "the data are 2.5 s earlier");
    for (const extreme of ["3600", "-3600"]) {
      done = reloaded(ctx.bus);
      typeAndEnter(DEMO_SOURCE, extreme);
      await done;
      check((await getDoc()).offsets_s[DEMO_SOURCE] === Number(extreme) && near(tOf(DEMO)[0], before[0] + Number(extreme) * 1000, 1e-6), `${extreme} s`);
    }
  });

  await test("typing: nothing usable is sent; the message says what to type and the field is marked", async () => {
    await fresh();
    const cases = [["", /Type a number of seconds first/], ["5000", /at most 3600 seconds/], ["-3600.5", /at most 3600 seconds/], ["1e9", /at most 3600/]];
    for (const [text, pattern] of cases) {
      typeAndEnter("wristband", text);
      const err = row("wristband").querySelector(".al-error"), input = row("wristband").querySelector(".al-input");
      check(!err.hidden && pattern.test(err.textContent) && err.getAttribute("role") === "alert" && input.getAttribute("aria-invalid") === "true", `"${text}": ${err.textContent}`);
      input.value = "1";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      check(err.hidden && input.getAttribute("aria-invalid") === "false", "typing clears the message");
    }
    await sleep(200);
    check(puts.length === 0, `${puts.length} requests were sent for input that is not usable`);
    const input = row("wristband").querySelector(".al-input");
    input.value = "1.5";                                              // the Set button reads the same field as Enter
    const done = reloaded(app.ctx.bus);
    row("wristband").querySelector(".al-set").click();
    await done;
    check(puts.length === 1 && puts[0].offsets_s.wristband === 1.5, `Set sent ${JSON.stringify(puts)}`);
  });


  await test("nudge: shifts beyond one hour are refused with a plain message", async () => {
    await fresh();
    typeAndEnter("air sensor", "3600");
    await until(() => statusState() === "saved", 5000, "saved 3600");
    const n = puts.length;
    nudge("air sensor", 1).click();
    const err = row("air sensor").querySelector(".al-error");
    check(!err.hidden && /at most 3600 seconds/.test(err.textContent), `message: ${err.textContent}`);
    await sleep(200);
    check(puts.length === n && row("air sensor").querySelector(".al-current").textContent.startsWith("Shift: +3600 s"), "nothing was sent and the shift stayed");
  });

  await test("coalescing: five quick clicks while a save runs make two requests, never a conflict, and end at +5 s", async () => {
    await fresh();
    const { ctx } = app;
    hooks.put = async (path, body) => { await sleep(250); return api.putJson(path, body); };
    const hr0 = tOf("emp_hr_bpm").slice(0, 3);
    const seen = [];
    const listener = (e) => seen.push(e.detail.text);
    ctx.bus.addEventListener("status", listener);
    for (let i = 0; i < 5; i++) nudge("wristband", 1).click();
    check(row("wristband").querySelector(".al-current").textContent.startsWith("Shift: +5 s"), "all five clicks are shown at once");
    await until(() => statusState() === "saved" && puts.length === 2, 6000, `requests ${puts.length}, state ${statusState()}`);
    ctx.bus.removeEventListener("status", listener);
    // "saved" is only said when the data have arrived: nothing to wait for here
    check(tOf("emp_hr_bpm").slice(0, 3).every((t, i) => near(t, hr0[i] + 5000, 1e-6)), `the data on the page are not those of +5 s: ${tOf("emp_hr_bpm").slice(0, 3)} vs ${hr0}`);
    const doc = await getDoc();
    check(doc.offsets_s.wristband === 5, `server ${JSON.stringify(doc.offsets_s)}`);
    check(puts[0].offsets_s.wristband === 1 && puts[1].offsets_s.wristband === 5 && puts[1].revision === puts[0].revision + 1, `bodies ${JSON.stringify(puts)}`);
    check(!seen.some((t) => /changed somewhere else/.test(t)) && statusState() === "saved", "no conflict with itself");
  });

  await test("reload order: a slow answer for the first save cannot overwrite the data of the second; 'saved' waits for the data", async () => {
    await fresh();
    const { ctx } = app;
    const hr0 = tOf("emp_hr_bpm").slice(0, 3);
    let slowOnce = true;
    hooks.get = async (path) => {
      if (/\/tracks$/.test(path) && slowOnce) { slowOnce = false; await sleep(700); }            // the first fetch of the tracks answers late
      return api.getJson(path);
    };
    nudge("wristband", 1).click();
    await sleep(150);                                                                             // the first save is done, its data are on the way
    check(statusState() === "saving", `'saved' was said before the data arrived (state ${statusState()})`);
    for (let i = 0; i < 4; i++) nudge("wristband", 1).click();                                    // more changes while the first reload is still running
    await until(() => statusState() === "saved" && puts.length === 2, 8000, `requests ${puts.length}, state ${statusState()}`);
    check(tOf("emp_hr_bpm").slice(0, 3).every((t, i) => near(t, hr0[i] + 5000, 1e-6)), `stale data under 'saved': ${tOf("emp_hr_bpm").slice(0, 3)} vs ${hr0}`);
    await sleep(900);                                                                             // and nothing arrives later to spoil it
    check(tOf("emp_hr_bpm").slice(0, 3).every((t, i) => near(t, hr0[i] + 5000, 1e-6)), "the data changed after 'saved'");
  });

  await test("reload order: when the data cannot be fetched the tab says the shifts are saved but the page must be reloaded", async () => {
    await fresh();
    const { ctx } = app;
    const warnings = [];
    ctx.bus.addEventListener("status", (e) => { if (e.detail.level === "warn") warnings.push(e.detail.text); });
    hooks.get = async (path) => { if (/\/tracks$/.test(path)) throw new api.ApiError("The signals could not be read. Try again."); return api.getJson(path); };
    nudge("wristband", 1).click();
    await until(() => statusState() === "stale", 15000, `state ${statusState()}`);
    const text = document.querySelector(".al-status").textContent;
    check(/saved/.test(text) && /Reload this page/.test(text) && document.querySelector(".al-retry").hidden, `message: ${text}`);
    check((await getDoc()).offsets_s.wristband === 1, "the shift itself is saved");
  });

  await test("route: the walk window moves IN PLACE, the route times move, the marker follows, the route colours are worked out again", async () => {
    await fresh();
    const { ctx } = app;
    const map = app.panels.map;
    await map.ready;
    check(map.state().built, "the map was not built");
    const meta = ctx.session.tracks.find((t) => t.id === DEMO);
    const select = document.querySelector(".gw-map-colour select");
    select.value = DEMO;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    const walkObject = ctx.session.walk, walk0 = { ...ctx.session.walk };
    const route0 = { t: Array.from(ctx.data.route.t_ms), lat: Array.from(ctx.data.route.lat) };
    const binsOf = (st) => { const out = []; for (const r of st.runs) if (!r.dashed) for (let i = r.from; i < r.to; i++) out[i] = r.bin; return out; };
    const binsBefore = binsOf(map.state());
    ctx.clock.seek(40000);
    const done = reloaded(ctx.bus);
    nudge("route", 10).click();
    await done;
    check(ctx.session.walk === walkObject && near(walkObject.start_ms, walk0.start_ms + 10000, 1e-6) && near(walkObject.end_ms, walk0.end_ms + 10000, 1e-6), `walk ${JSON.stringify(walkObject)} vs ${JSON.stringify(walk0)}`);
    check(ctx.data.route.t_ms.every((t, i) => near(t, route0.t[i] + 10000, 1e-6)) && ctx.data.route.lat[7] === route0.lat[7], "route times +10 s, positions unchanged");
    await sleep(60);
    const st = map.state();
    // at 40 s the walker is where the unshifted route had him at 30 s (the fixes lie 1 s apart; the hole of the made-up GPS lies later)
    const t = 30000, i = route0.t.findIndex((x, k) => x <= t && route0.t[k + 1] > t);
    const f = (t - route0.t[i]) / (route0.t[i + 1] - route0.t[i]);
    check(st.position.state === "live" && near(st.position.lat, route0.lat[i] + f * (route0.lat[i + 1] - route0.lat[i]), 1e-9), `marker ${JSON.stringify(st.position)}`);
    // the colour of every piece of the route is the signal's value at the NEW time of its fix
    const trk = prepareTrack(meta, ctx.data.tracks[DEMO]);
    const c = st.colour;
    const want = Array.from(ctx.data.route.t_ms, (tt) => binOf(scaleFraction(trackValueAt(trk, tt), c.min, c.max)));
    const got = binsOf(st);
    let compared = 0;
    for (let k = 0; k < got.length; k++) if (got[k] !== undefined) { check(got[k] === want[k], `piece ${k}: colour step ${got[k]}, expected ${want[k]}`); compared++; }
    check(compared > 30, `only ${compared} pieces compared`);
    check(JSON.stringify(binsOf(st)) !== JSON.stringify(binsBefore), "the colours did not change at all: the check cannot tell");
    return `${compared} route pieces recoloured`;
  });

  await test("lanes: a lane whose arrays were replaced is rebuilt on data:reloaded; the lanes stay when nothing changed", async () => {
    await fresh();
    const { ctx } = app;
    const probe = app.panels.lanes.probe;
    const lane = probe.lane("blinks");
    check(lane && lane.n > 3, "no blink lane in the synthetic recording");
    const n0 = lane.n;
    const done = reloaded(ctx.bus);
    ctx.bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true } }));
    await done;
    check(probe.lane("blinks").n === n0, "unchanged lanes stay as they are");
    const d = ctx.data.lanes.blinks;
    ctx.data.lanes.blinks = { t0_ms: d.t0_ms.slice(0, 2), t1_ms: d.t1_ms.slice(0, 2), extra: {} };
    ctx.bus.dispatchEvent(new CustomEvent("data:reloaded", { detail: { tracks: false, route: false } }));
    check(probe.lane("blinks").n === 2 && probe.lane("blinks").t0[1] === d.t0_ms[1], `blinks ${probe.lane("blinks").n}`);
    probe.flush();
  });
}

async function conflictTests() {
  await test("409: when another window saved first, the page loads the newer shifts, says so, does not apply the change and works again", async () => {
    await fresh();
    const { ctx } = app;
    const warnings = [];
    ctx.bus.addEventListener("status", (e) => { if (e.detail.level === "warn") warnings.push(e.detail.text); });
    await putDoc(null, { "air sensor": 7 });                                // "another window" saves: the page still holds the old revision
    const hr0 = tOf("atmo_temp_c").slice(0, 3);
    const done = reloaded(ctx.bus);
    nudge("wristband", 1).click();
    await until(() => statusState() === "conflict", 6000, `state ${statusState()}`);
    await done;
    const text = document.querySelector(".al-status").textContent;
    check(/changed somewhere else/.test(text) && /make it again/.test(text) && warnings.some((w) => /changed somewhere else/.test(w)), `message: ${text}`);
    const doc = await getDoc();
    check(JSON.stringify(doc.offsets_s) === '{"air sensor":7}', `server ${JSON.stringify(doc.offsets_s)}`);
    check(row("air sensor").querySelector(".al-current").textContent.startsWith("Shift: +7 s") && row("wristband").querySelector(".al-current").textContent === "No shift", "the rows show the other window's shifts");
    await until(() => near(tOf("atmo_temp_c")[0], hr0[0] + 7000, 1e-6), 4000, "the air sensor data are loaded with the other window's shift");
    check(ctx.session.alignment.revision === doc.revision, "ctx.session.alignment follows");
    nudge("wristband", 1).click();
    await until(() => statusState() === "saved", 5000, `state ${statusState()} after the second try`);
    const doc2 = await getDoc();
    check(doc2.offsets_s.wristband === 1 && doc2.offsets_s["air sensor"] === 7, `server ${JSON.stringify(doc2.offsets_s)}`);
  });

  await test("error: a failed save says so in plain words, keeps the change on screen, offers 'Try again' and then succeeds", async () => {
    await fresh();
    const { ctx } = app;
    const warnings = [];
    ctx.bus.addEventListener("status", (e) => { if (e.detail.level === "warn") warnings.push(e.detail.text); });
    let fail = true;
    hooks.put = async (path, body) => { if (fail) throw new api.ApiError("GazeWake had a problem saving the time shifts. Check that the disk has room and the folder is still there, then try again.", 500); return api.putJson(path, body); };
    nudge("route", 1).click();
    await until(() => statusState() === "error", 4000, `state ${statusState()}`);
    const text = document.querySelector(".al-status").textContent;
    check(/^Not saved\. GazeWake had a problem saving the time shifts/.test(text) && !/Error|undefined|500/.test(text), `message: ${text}`);
    check(!document.querySelector(".al-retry").hidden && warnings.length === 1, "Try again is offered and the shell is told");
    check(Object.keys((await getDoc()).offsets_s).length === 0, "nothing reached the server");
    check(row("route").querySelector(".al-current").textContent === "Shift: +1 s (moved later on the timeline) - not saved yet", `the change stays on screen, and says that it is not saved: ${row("route").querySelector(".al-current").textContent}`);
    fail = false;
    const done = reloaded(ctx.bus);
    document.querySelector(".al-retry").click();
    await done;
    await until(() => statusState() === "saved", 4000, `state ${statusState()}`);
    check((await getDoc()).offsets_s.route === 1 && document.querySelector(".al-retry").hidden, "saved after Try again");
  });

  await test("tab: showing the tab again picks up shifts another window saved, and the panels follow", async () => {
    await fresh();
    const { ctx } = app;
    ctx.analysis.close();
    await putDoc(null, { wristband: -3 });
    const before = tOf("emp_hr_bpm")[0];
    const done = reloaded(ctx.bus);
    ctx.analysis.open("alignment");
    await done;
    check(row("wristband").querySelector(".al-current").textContent.startsWith("Shift: -3 s"), `row: ${row("wristband").querySelector(".al-current").textContent}`);
    check(near(tOf("emp_hr_bpm")[0], before - 3000, 1e-6), "the data on the page follow the file");
  });
}

async function manners() {
  await test("keyboard and screen readers: real buttons and fields with names, a group per row, a polite status, an alert for mistakes", async () => {
    await fresh();
    const tab = document.querySelector("#an-panel-alignment");
    const controls = [...tab.querySelectorAll("button, input")];
    check(controls.length >= 6 * 7, `${controls.length} controls`);
    for (const c of controls) {
      check(!c.disabled && c.tabIndex >= 0, `${c.className} is not reachable`);
      const name = (c.getAttribute("aria-label") || c.textContent || (c.labels && c.labels[0] && c.labels[0].textContent) || "").trim();
      check(name.length > 0, `${c.className} has no name`);
    }
    for (const r of document.querySelectorAll(".al-row")) {
      const label = r.querySelector(".al-label").textContent;
      const group = r.querySelector('[role="group"]');
      check(group && group.getAttribute("aria-label") === `Move ${label} in time`, `group of ${label}`);
      for (const b of r.querySelectorAll(".al-nudge")) check(b.getAttribute("aria-label") === `${b.textContent}, ${label}` && /^Move .+ (later|earlier) by \d+ seconds?$/.test(b.title), `name of ${b.textContent}: ${b.getAttribute("aria-label")}`);
      const input = r.querySelector(".al-input");
      check(input.labels.length === 1 && input.labels[0].textContent === "Shift in seconds" && document.getElementById(input.getAttribute("aria-describedby")), `field of ${label}`);
      check(r.querySelector(".al-reset").getAttribute("aria-label") === `Reset the shift of ${label} to none`, "Reset name");
    }
    const status = document.querySelector(".al-status");
    check(status.getAttribute("role") === "status" && status.getAttribute("aria-live") === "polite", "the state is announced politely");
    check(tab.getAttribute("role") === "tabpanel" && document.querySelector("#an-tab-alignment").getAttribute("aria-selected") === "true", "the tab is in the tab list");
    const done = reloaded(app.ctx.bus);
    const input = row("weather station").querySelector(".al-input");
    input.focus();
    input.value = "2";
    const ev = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    input.dispatchEvent(ev);
    check(ev.defaultPrevented, "Enter in the field is used up (no form is submitted)");
    await done;
    check((await getDoc()).offsets_s["weather station"] === 2, "Enter applied the number");
    check(document.activeElement === input, "the focus stays in the field after saving");
    return `${controls.length} controls`;
  });

  await test("colours: every text of the tab is readable (contrast 4.5:1 or more) in the colour scheme of this run", async () => {
    await fresh();
    typeAndEnter("wristband", "");                                          // an error message to look at
    const retry = document.querySelector(".al-retry");
    retry.hidden = false;
    const worst = [];
    const things = [".al-intro p", ".al-label", ".al-count", ".al-note", ".al-current", ".al-status", ".al-nudge", ".al-set", ".al-reset", ".al-retry", ".al-field-label", ".al-hint", ".al-input", ".al-error:not([hidden])"];
    for (const sel of things) {
      const e = document.querySelector(`#an-panel-alignment ${sel}`);
      check(e, `${sel} not found`);
      worst.push([sel, contrast(e)]);
    }
    retry.hidden = true;
    const bad = worst.filter(([, c]) => c < 4.5);
    check(!bad.length, bad.map(([s, c]) => `${s} ${c.toFixed(2)}`).join(", "));
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    return `${dark ? "dark" : "light"} scheme; lowest contrast ${Math.min(...worst.map((w) => w[1])).toFixed(2)}`;
  });

  await test("destroy: the tab leaves nothing behind, also when it is destroyed while a save is running", async () => {
    await fresh();
    const { ctx } = app;
    hooks.put = async (path, body) => { await sleep(200); return api.putJson(path, body); };
    nudge("wristband", 1).click();
    app.destroy();
    app = null;
    await sleep(700);
    check(!document.querySelector(".al"), "the tab's elements are gone");
    ctx.bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true } }));       // nobody listens any more; nothing may throw
    await sleep(100);
    const [{ rid: id }] = await api.getJson("api/library");
    await api.putJson(`api/rec/${id}/alignment`, { revision: null, offsets_s: {} });
  });
}

// ================================================================ defects found by the review (each check fails on the version before the fix)

const opt = (id) => [...document.querySelectorAll(`#an-panel-${id} .sg-option`)];
const optLabel = (o) => o.querySelector(".sg-label").textContent;
const walkOption = (id) => opt(id).find((o) => optLabel(o) === "The walk");
const chosenLabel = (id) => optLabel(opt(id).find((o) => o.getAttribute("aria-selected") === "true"));
const windowLine = (id) => document.querySelector(id === "metrics" ? "#an-panel-metrics .mt-window" : "#an-panel-gaze .gz-window").textContent;
const band = () => document.querySelector(".scrub-walk");
const bandAt = () => ({ w0: Number(band().style.getPropertyValue("--w0")), w1: Number(band().style.getPropertyValue("--w1")), hidden: band().hidden, title: band().title });
async function tabsReady() {
  const { ctx } = app;
  ctx.analysis.open("metrics");
  await until(() => document.querySelector("#an-panel-metrics .mt-result table") && document.querySelector("#an-panel-metrics .mt-status").textContent === "", 15000, "the Metrics tab shows numbers");
  ctx.analysis.open("gaze");
  await until(() => { const w = document.querySelector("#an-panel-gaze .gz-summary"); return w && w.textContent !== "" && document.querySelector("#an-panel-gaze .gz-status").textContent === ""; }, 15000, "the Gaze tab shows its map");
  ctx.analysis.open("alignment");
}

async function walkTests() {
  await test("route shift (U1, U2): the walk band on the scrub bar, the stretch list, the Metrics window and the Gaze heading all follow the shifted walk", async () => {
    await fresh();
    await tabsReady();
    const { ctx } = app;
    const { session, fmt } = ctx;
    const D = session.duration_ms;
    const w0 = { ...session.walk };
    check(near(bandAt().w0, w0.start_ms / D, 1e-9) && near(bandAt().w1, w0.end_ms / D, 1e-9), `the band at the start: ${JSON.stringify(bandAt())}`);
    check(windowLine("metrics") === windowLine("gaze"), `at the start: ${windowLine("metrics")} | ${windowLine("gaze")}`);
    const done = reloaded(ctx.bus);
    nudge("route", 10).click();
    await done;
    await until(() => statusState() === "saved", 5000, "saved");
    const w1 = session.walk;
    check(near(w1.start_ms, w0.start_ms + 10000, 1e-6) && near(w1.end_ms, w0.end_ms + 10000, 1e-6) && w1.end_ms < D, `the walk moved by 10 s: ${JSON.stringify(w0)} -> ${JSON.stringify(w1)}`);
    check(near(bandAt().w0, w1.start_ms / D, 1e-9) && near(bandAt().w1, w1.end_ms / D, 1e-9) && !bandAt().hidden, `the band on the scrub bar moved: ${JSON.stringify(bandAt())} for the walk ${JSON.stringify(w1)}`);
    check(bandAt().title.includes(fmt.video(w1.start_ms)) && bandAt().title.includes(fmt.video(w1.end_ms)), `its tooltip: ${bandAt().title}`);
    const detail = `${fmt.local(w1.start_ms)} - ${fmt.local(w1.end_ms)}`;
    ctx.analysis.open("gaze");
    await until(() => walkOption("gaze") && walkOption("gaze").querySelector(".sg-detail").textContent === detail && windowLine("gaze").includes(`From ${fmt.local(w1.start_ms)}`) && document.querySelector("#an-panel-gaze .gz-status").textContent === "", 8000, `the Gaze tab's list says ${detail}`);
    check(windowLine("gaze").includes(`From ${fmt.local(w1.start_ms)} to ${fmt.local(w1.end_ms)}`), `the Gaze heading: ${windowLine("gaze")}`);
    ctx.analysis.open("metrics");
    await until(() => windowLine("metrics").includes(`From ${fmt.local(w1.start_ms)} to ${fmt.local(w1.end_ms)}`) && document.querySelector("#an-panel-metrics .mt-status").textContent === "", 8000, "the Metrics tab shows the new window");
    check(windowLine("metrics") === windowLine("gaze"), `one choice, one wording: ${windowLine("metrics")} | ${windowLine("gaze")}`);
    check(walkOption("metrics").querySelector(".sg-detail").textContent === detail, "the entry of the Metrics tab says the same");
    const server = await api.getJson(`api/rec/${rid()}/metrics`);
    check(near(server.window.t0_ms, w1.start_ms, 1) && near(server.window.t1_ms, w1.end_ms, 1), `the numbers the server computes (${server.window.t0_ms} - ${server.window.t1_ms}) belong to the window the page shows`);
    ctx.analysis.open("alignment");
    const back = reloaded(ctx.bus);
    row("route").querySelector(".al-reset").click();
    await back;
    await until(() => statusState() === "saved", 5000, "saved after Reset");
  });

  await test("wrong shift (U3): a walk shifted wholly outside the recording is still listed, the default is the whole recording with a note, the walk answers 'outside', the band is gone", async () => {
    await fresh();
    await tabsReady();
    const { ctx } = app;
    const { session } = ctx;
    const D = session.duration_ms;
    const done = reloaded(ctx.bus);
    typeAndEnter("route", "3600");                                           // the phone clock is an hour off: the classic mistake
    await done;
    await until(() => statusState() === "saved", 5000, "saved");
    check(session.walk.start_ms > D, `the walk lies after the recording: ${JSON.stringify(session.walk)} (recording ${D} ms)`);
    check(bandAt().hidden, "no band on the scrub bar for a walk that is not in the recording");
    ctx.analysis.open("metrics");
    await until(() => chosenLabel("metrics") === "Whole recording" && document.querySelector("#an-panel-metrics .mt-status").textContent === "" && /^Whole recording - From/.test(windowLine("metrics")), 10000, `the default falls back to the whole recording (chosen: ${chosenLabel("metrics")}, ${windowLine("metrics")})`);
    const e = walkOption("metrics");
    check(e && /lies outside the recording - check the time shift of the phone GPS \(Alignment tab\)/.test(e.querySelector(".sg-detail").textContent), `the walk entry: ${e && e.textContent}`);
    const note = document.querySelector("#an-panel-metrics .mt-walknote");
    check(!note.hidden && /^The walk lies outside the recording \(check the time shift of the phone GPS in the Alignment tab\), so the whole recording is used\.$/.test(note.textContent), `note: ${note.textContent}`);
    const whole = await api.getJson(`api/rec/${rid()}/metrics?t0=0&t1=${D}`);
    const samples = [...document.querySelectorAll("#an-panel-metrics .mt-group")][0].querySelectorAll("tbody tr");
    const shown = [...samples].find((tr) => tr.firstElementChild.textContent === "Gaze samples").lastElementChild.textContent;
    check(shown === String(whole.eye.gaze_samples), `the numbers shown (${shown} gaze samples) are those of the whole recording (${whole.eye.gaze_samples}), under that name`);
    e.click();
    await until(() => windowLine("metrics") === "The walk - Outside the recording." && document.querySelector("#an-panel-metrics .mt-status").textContent === "", 10000, `choosing the walk: ${windowLine("metrics")}`);
    const zero = [...document.querySelectorAll("#an-panel-metrics .mt-group")][0].querySelectorAll("tbody tr");
    check([...zero].find((tr) => tr.firstElementChild.textContent === "Gaze samples").lastElementChild.textContent === "0", "no whole-recording numbers under the walk's name");
    check(/outside the recording/.test(document.querySelector("#an-panel-metrics .mt-notes-box").textContent), "the server says why");
    ctx.analysis.open("gaze");
    await until(() => windowLine("gaze") === "The walk - Outside the recording." && document.querySelector("#an-panel-gaze .gz-status").textContent === "", 10000, `the Gaze tab: ${windowLine("gaze")}`);
    ctx.analysis.open("alignment");
    const back = reloaded(ctx.bus);
    row("route").querySelector(".al-reset").click();
    await back;
    await until(() => statusState() === "saved", 5000, "saved after Reset");
    check(!bandAt().hidden && session.walk.start_ms < D, "the band is back with the walk");
  });
}

async function reviewTests() {
  await test("status (U10): the state line stays in view while a row far down is used; success is said on the bottom status line too; a row that is not saved yet says so", async () => {
    await fresh();
    const { ctx } = app;
    const body = document.querySelector(".an-body");
    const box = document.querySelector(".al-statusbox");
    check(getComputedStyle(box).position === "sticky", `the state line is ${getComputedStyle(box).position}`);
    const rows = [...document.querySelectorAll(".al-row")];
    const last = rows[rows.length - 1];
    last.scrollIntoView({ block: "end" });
    await sleep(60);
    check(body.scrollTop > 0, `the tab did not scroll (${body.scrollHeight} px in a body of ${body.clientHeight} px): the check cannot tell`);
    const inView = () => { const r = box.getBoundingClientRect(), b = body.getBoundingClientRect(); return r.top >= b.top - 1 && r.bottom <= b.bottom + 1; };
    check(inView(), "the state line is out of sight after scrolling down");
    const source = last.dataset.source;
    const done = reloaded(ctx.bus);
    nudge(source, 10).click();
    check(statusState() === "saving" && inView(), "'Saving ...' is in view");
    check(last.querySelector(".al-current").textContent === "Shift: +10 s (moved later on the timeline) - not saved yet" && last.dataset.unsaved === "true", `while saving the row says: ${last.querySelector(".al-current").textContent}`);
    await done;
    await until(() => statusState() === "saved", 5000, "saved");
    check(inView() && /^Saved\./.test(document.querySelector(".al-status").textContent), "'Saved' is in view");
    check(last.querySelector(".al-current").textContent === "Shift: +10 s (moved later on the timeline)" && last.dataset.unsaved === "false", `once saved: ${last.querySelector(".al-current").textContent}`);
    const line = document.querySelector("#statusline");
    check(/^Saved\. /.test(line.textContent) && line.dataset.level === "info", `the bottom status line: ${line.textContent}`);
    const reset = reloaded(ctx.bus);
    last.querySelector(".al-reset").click();
    await reset;
    await until(() => statusState() === "saved", 5000, "reset saved");
  });

  await test("status (U10): a failed save says 'not saved yet' in the row (and marks it), and goes away when the save works", async () => {
    await fresh();
    const { ctx } = app;
    hooks.put = async () => { throw new api.ApiError("GazeWake had a problem saving your time shifts. Check that the disk has room and the folder is still there, then try again.", 500); };
    nudge("wristband", 1).click();
    await until(() => statusState() === "error", 4000, `state ${statusState()}`);
    const r = row("wristband");
    check(r.querySelector(".al-current").textContent === "Shift: +1 s (moved later on the timeline) - not saved yet" && r.dataset.unsaved === "true", `the row after the failure: ${r.querySelector(".al-current").textContent}`);
    check(getComputedStyle(r).borderLeftStyle === "dashed", `a row that is not saved has a dashed edge, not the solid one of a kept shift (${getComputedStyle(r).borderLeftStyle})`);
    check(/problem saving your time shifts/.test(document.querySelector(".al-status").textContent) && !document.querySelector(".al-retry").hidden, "the state line says why and offers Try again");
    hooks.put = (path, body) => api.putJson(path, body);
    const done = reloaded(ctx.bus);
    document.querySelector(".al-retry").click();
    await done;
    await until(() => statusState() === "saved", 5000, "saved after Try again");
    check(r.querySelector(".al-current").textContent === "Shift: +1 s (moved later on the timeline)" && r.dataset.unsaved === "false", "the row is plain again");
    const reset = reloaded(ctx.bus);
    r.querySelector(".al-reset").click();
    await reset;
  });

  await test("errors (U12): a stale page is told to close the tab - no 'Try again'; when the shifts cannot be read, 'Try again' asks for them again", async () => {
    await fresh();
    hooks.put = async () => { throw new api.ApiError(`GazeWake could not find your time shifts. ${api.STALE_TEXT}`, 404); };
    nudge("air sensor", 1).click();
    await until(() => statusState() === "error", 4000, `state ${statusState()}`);
    const text = document.querySelector(".al-status").textContent;
    check(/^Not saved\. GazeWake could not find your time shifts\./.test(text) && /Close this tab and open GazeWake again\.$/.test(text), `message: ${text}`);
    check(document.querySelector(".al-retry").hidden && getComputedStyle(document.querySelector(".al-retry")).display === "none", "no Try again for a page that is out of date");
    check(row("air sensor").dataset.unsaved === "true", "the row says it was not saved");
    // the first read of the shifts fails (not stale): Try again must ask again (the button used to do nothing here)
    hooks.put = (path, body) => api.putJson(path, body);
    let failing = true;
    await openApp();
    hooks.get = async (path) => { if (/\/alignment$/.test(path) && failing) throw new api.ApiError("GazeWake had a problem reading your time shifts. Check that the recording file is still where it was, then reload this page.", 500); return api.getJson(path); };
    app.ctx.analysis.open("alignment");
    const state = () => { const s = document.querySelector(".al-status"); return s ? s.dataset.state : ""; };
    await until(() => state() === "error", 6000, `state ${state()}`);
    check(!document.querySelector(".al-retry").hidden && /could not be loaded/.test(document.querySelector(".al-status").textContent), "the read failed: Try again is offered");
    failing = false;
    document.querySelector(".al-retry").click();
    await until(() => document.querySelector(".al-row") && state() !== "error" && state() !== "loading", 8000, `Try again asks for the shifts again (state ${state()})`);
    check(document.querySelectorAll(".al-row").length > 3 && document.querySelector(".al-retry").hidden, "the rows are there and the button is gone");
  });

  await test("names (U15): every button's accessible name contains its visible text ('+10 s, Wristband'), the description says what it does", async () => {
    await fresh();
    for (const r of document.querySelectorAll(".al-row")) {
      const label = r.querySelector(".al-label").textContent;
      for (const b of r.querySelectorAll(".al-nudge")) {
        check(b.getAttribute("aria-label") === `${b.textContent}, ${label}`, `${b.textContent} in '${label}' is named '${b.getAttribute("aria-label")}'`);
        check(b.title === `Move ${label} ${b.dataset.delta > 0 ? "later" : "earlier"} by ${Math.abs(b.dataset.delta)} second${Math.abs(b.dataset.delta) === 1 ? "" : "s"}`, `its description: ${b.title}`);
      }
      for (const b of r.querySelectorAll("button")) check((b.getAttribute("aria-label") || b.textContent).toLowerCase().includes(b.textContent.trim().toLowerCase()), `'${b.textContent}' is named '${b.getAttribute("aria-label")}'`);
    }
  });
}

// ================================================================ the suggestion row (clap search, part 2): "Use this" / "Dismiss"

// The words are typed here by hand (not taken from the tab). The suggestion is handed over with al.suggestShift(), the call that the Clap tab makes (its own button is
// tested in clap_sync_cases.js); here it is the Alignment tab that is judged: nothing saved before the click, the absolute value with the current revision after it, exactly one request.
const SWING_SOURCE = "imported: swing";                  // a made-up accelerometer file of the driver: three claps at 20.0, 21.7 and 23.0 s of its own clock; the video heard them 19.0 s later
const SWING_CLAPS_MS = [20000, 21700, 23000];
const SWING_SHIFT = 19;
const EXPLAIN_FULL = ["Use this only when you know a clock is off, for example from a clap or another event you can see in both. Your shifts are saved with the recording and used in the numbers and exports. They are guesses until confirmed.",
  "A shift of +5 s moves a signal 5 seconds later on the timeline; -5 s moves it earlier. The eye tracker, its video, the gaze point and its events share one clock and cannot be shifted."];
const suggestionTexts = [];                               // every sentence the suggestion showed: the driver passes them through the banned-word and hedge lint of tests/contract.py
const suggestBox = () => document.querySelector(".al-suggest");
const useButton = () => document.querySelector(".al-suggest-use");
const dismissButton = () => document.querySelector(".al-suggest-dismiss");
const rememberSuggestion = () => { const b = suggestBox(); if (b) for (const e of b.querySelectorAll("p, button")) suggestionTexts.push(e.textContent, e.getAttribute("aria-label") || ""); };
const suggestionOf = async (over = {}) => ({ rid: rid(), source: DEMO_SOURCE, shift: SWING_SHIFT, confidence: "clear", resolution: 0.04, revision: (await getDoc()).revision, ...over });

window.__selftest = {
  al,
  rid: () => rid(),
  suggest: async (shift = SWING_SHIFT, source = DEMO_SOURCE) => al.suggestShift(await suggestionOf({ shift, source })),
};

async function suggestionTests() {
  await test("suggestion: shown inside the row of its source; nothing is saved before the click; it survives showing the tab again, another tab and a rebuilt list; Use this sends the ABSOLUTE value with the current revision, in exactly one request", async () => {
    await fresh();
    const { ctx } = app;
    let done = reloaded(ctx.bus);
    typeAndEnter(DEMO_SOURCE, "5");                                           // +5 s is saved now: the suggestion (+19 s) REPLACES it
    await done;
    await until(() => statusState() === "saved", 5000, "saved +5 s");
    const doc0 = await getDoc();
    check(doc0.offsets_s[DEMO_SOURCE] === 5, `premise: +5 s saved ${JSON.stringify(doc0.offsets_s)}`);
    puts.length = 0;
    const handed = await suggestionOf({ revision: doc0.revision });
    const realSetTimeout = window.setTimeout, laterThings = [];
    window.setTimeout = (fn, ms, ...rest) => { laterThings.push([fn, rest]); return realSetTimeout(fn, ms, ...rest); };          // a spy on the timers that DRAWING the suggestion sets
    try { check(al.suggestShift(handed) === true, "the suggestion was taken"); } finally { window.setTimeout = realSetTimeout; }
    const box = suggestBox();
    check(box && row(DEMO_SOURCE).contains(box) && box.dataset.source === DEMO_SOURCE, "inside the row of its source");
    check(box.previousElementSibling === row(DEMO_SOURCE).querySelector(".al-current") && box.nextElementSibling === row(DEMO_SOURCE).querySelector(".al-nudges"), "between the current shift and the nudge buttons");
    check(box.getAttribute("role") === "group" && box.getAttribute("aria-label") === 'Suggested shift for Imported file "shiftdemo"', `named group: ${box.getAttribute("aria-label")}`);
    check(box.querySelector(".al-suggest-text").textContent === "Suggested by the clap search: +19 s.", box.querySelector(".al-suggest-text").textContent);
    check(box.querySelector(".al-suggest-detail").textContent === "Saved now: +5 s. Using the suggestion replaces the saved shift; it is not added to it. How clear: clear. The method can only tell times apart to about 0.04 s. "
      + "The offset between the sound and the picture has not been measured, and this search has only been tried on made-up files. If these are the same claps it may line the source up. Look at the lines afterwards and shift back if they do not fit.", box.querySelector(".al-suggest-detail").textContent);
    check([...box.querySelectorAll("button")].map((b) => b.textContent).join("|") === "Use this|Dismiss", "the two buttons");
    check(useButton().getAttribute("aria-label") === 'Use this: set the shift of Imported file "shiftdemo" to +19 s' && dismissButton().getAttribute("aria-label") === 'Dismiss the suggestion for Imported file "shiftdemo"', "their names");
    check([...box.querySelectorAll("button")].every((b) => b.type === "button" && (b.getAttribute("aria-label") || "").toLowerCase().includes(b.textContent.toLowerCase())), "the accessible name contains the visible text");
    rememberSuggestion();
    await sleep(350);
    check(puts.length === 0, `${puts.length} requests were sent before the click`);
    // A save that fires LATER (a timer of 2 s, 10 s, an hour) would not be seen by a quiet period of a few seconds: every timer that drawing the suggestion set is fired NOW, as if the
    // time had passed, and still nothing may be sent. (A first version of this check waited 350 ms and missed an automatic "Use this" after 2 s or more.)
    for (const [fn, rest] of laterThings) { try { fn(...rest); } catch (e) { /* a timer of the page that has nothing to do any more */ } }
    await sleep(250);
    check(puts.length === 0, `${puts.length} requests were sent by something the suggestion had scheduled (${laterThings.length} timers were set)`);
    check(suggestBox() && al.pendingSuggestion() !== null, "and the suggestion is still waiting for the person");
    const doc1 = await getDoc();
    check(JSON.stringify(doc1) === JSON.stringify(doc0), `the server changed before the click: ${JSON.stringify(doc1)} vs ${JSON.stringify(doc0)}`);
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "Shift: +5 s (moved later on the timeline)", "the row still shows the saved +5 s");
    // the tab is shown again
    ctx.analysis.close();
    ctx.analysis.open("alignment");
    await until(() => statusState() !== "loading" && suggestBox(), 5000, "the suggestion is gone after the tab was shown again");
    suggestBox().remove();                                                   // a row that was lost from the page (the node itself): showing the tab draws it again
    ctx.analysis.close();
    ctx.analysis.open("alignment");
    await until(() => suggestBox(), 5000, "the suggestion was not drawn again when the tab was shown");
    check(document.querySelectorAll(".al-suggest").length === 1, "exactly one suggestion row after it was drawn again");
    // another tab and back
    ctx.analysis.open("metrics");
    await sleep(120);
    ctx.analysis.open("alignment");
    await sleep(150);
    check(suggestBox() && suggestBox().dataset.source === DEMO_SOURCE, "gone after another tab and back");
    // a rebuilt list: the notes of the sources change, so the rows are built again
    hooks.get = async (path) => {
      const d = await api.getJson(path);
      if (/\/alignment$/.test(path)) d.sources = d.sources.map((s) => ({ ...s, note: `${s.note} (changed)` }));
      return d;
    };
    ctx.analysis.close();
    ctx.analysis.open("alignment");
    await until(() => row(DEMO_SOURCE).querySelector(".al-note").textContent.includes("(changed)"), 5000, "the list was not built again");
    check(suggestBox() && row(DEMO_SOURCE).contains(suggestBox()), "after a rebuild the suggestion is drawn again");
    check(document.querySelectorAll(".al-suggest").length === 1, "exactly one suggestion row");
    hooks.get = (path) => api.getJson(path);
    check(puts.length === 0, `${puts.length} requests were sent while the tab was shown and hidden`);
    // the click
    const rev = doc0.revision;
    done = reloaded(ctx.bus);
    useButton().click();
    check(!suggestBox() && al.pendingSuggestion() === null, "the row is gone at once");
    check(document.activeElement === row(DEMO_SOURCE).querySelector(".al-input"), "the focus is handed to the number field of the row, not lost to the page");
    await done;
    await until(() => statusState() === "saved", 5000, "saved after Use this");
    check(puts.length === 1, `${puts.length} requests after the click (exactly one expected)`);
    check(puts[0].revision === rev && JSON.stringify(puts[0].offsets_s) === JSON.stringify({ [DEMO_SOURCE]: 19 }), `the request: ${JSON.stringify(puts[0])}; expected revision ${rev} and {"${DEMO_SOURCE}": 19} (the absolute value, not 19 + 5)`);
    const doc2 = await getDoc();
    check(doc2.offsets_s[DEMO_SOURCE] === 19 && doc2.revision === rev + 1, `the server: ${JSON.stringify(doc2)}`);
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "Shift: +19 s (moved later on the timeline)", "the row shows +19 s");
    await sleep(250);
    check(puts.length === 1 && !suggestBox(), "and nothing more happens");
    return "+5 s saved, +19 s suggested: one request {revision, +19}";
  });

  await test("suggestion: Dismiss removes it and changes nothing; it does not come back when the tab is shown again", async () => {
    await fresh();
    const { ctx } = app;
    const doc0 = await getDoc();
    al.suggestShift(await suggestionOf({ revision: doc0.revision }));
    check(suggestBox(), "premise: shown");
    check(suggestBox().querySelector(".al-suggest-detail").textContent.startsWith("Nothing is saved for this source yet. How clear: clear."), `a source with no saved shift: ${suggestBox().querySelector(".al-suggest-detail").textContent}`);
    dismissButton().click();
    check(!suggestBox() && al.pendingSuggestion() === null, "gone at once");
    check(document.activeElement === row(DEMO_SOURCE).querySelector(".al-input"), "the focus is handed to the number field of the row");
    ctx.analysis.close();
    ctx.analysis.open("alignment");
    await until(() => statusState() !== "loading", 5000, "the tab loads");
    await sleep(250);
    check(!suggestBox(), "it came back");
    check(puts.length === 0 && JSON.stringify(await getDoc()) === JSON.stringify(doc0), "nothing was sent and nothing changed");
    check(row(DEMO_SOURCE).querySelector(".al-current").textContent === "No shift", "no shift");
  });

  await test("suggestion: it is dropped when the saved shifts change (another window saved; a 409), and nothing is saved by that", async () => {
    await fresh();
    const { ctx } = app;
    let doc = await getDoc();
    al.suggestShift(await suggestionOf({ revision: doc.revision }));
    check(suggestBox(), "premise: shown");
    await putDoc(null, { "air sensor": 7 });                                  // another window saves: a newer revision
    ctx.analysis.close();
    ctx.analysis.open("alignment");
    await until(() => !suggestBox() && al.pendingSuggestion() === null, 6000, "it is still there although the saved shifts have another revision");
    await until(() => /The suggestion was removed because the saved shifts changed\. Run the clap search again if you still want it\.$/.test(document.querySelector(".al-status").textContent), 4000,
      `the status line does not say why the suggestion went: ${document.querySelector(".al-status").textContent}`);
    doc = await getDoc();
    check(JSON.stringify(doc.offsets_s) === '{"air sensor":7}', `the server: ${JSON.stringify(doc.offsets_s)}`);
    check(puts.length === 0, "nothing was sent by this tab");
    // the 409
    al.suggestShift(await suggestionOf({ revision: doc.revision }));
    check(suggestBox(), "premise: shown again");
    await putDoc(null, { "air sensor": 8 });
    nudge("wristband", 1).click();                                            // this tab holds the old revision: 409
    await until(() => statusState() === "conflict", 6000, `state ${statusState()}`);
    await sleep(300);
    check(!suggestBox() && al.pendingSuggestion() === null, "after the 409 the suggestion is gone");
    const doc3 = await getDoc();
    check(JSON.stringify(doc3.offsets_s) === '{"air sensor":8}', `the server: ${JSON.stringify(doc3.offsets_s)}`);
    check(puts.length === 1, `${puts.length} requests (the one nudge that ended in the 409)`);
  });

  await test("suggestion: one without a revision cannot be told to be old: it stays through a 409 and is drawn again when the rows are rebuilt", async () => {
    await fresh();
    const { ctx } = app;
    check(al.suggestShift(await suggestionOf({ revision: null })) === true && suggestBox(), "premise: shown");
    await putDoc(null, { "air sensor": 9 });                                  // another window saves
    hooks.get = async (path) => {                                             // and the notes of the sources differ, so that the 409 builds the rows again
      const d = await api.getJson(path);
      if (/\/alignment$/.test(path)) d.sources = d.sources.map((s) => ({ ...s, note: `${s.note} (changed)` }));
      return d;
    };
    nudge("wristband", 1).click();
    await until(() => statusState() === "conflict", 6000, `state ${statusState()}`);
    await until(() => row(DEMO_SOURCE).querySelector(".al-note").textContent.includes("(changed)"), 4000, "the rows were not built again");
    check(suggestBox() && row(DEMO_SOURCE).contains(suggestBox()) && document.querySelectorAll(".al-suggest").length === 1, "the suggestion is drawn again after the 409");
    check(JSON.stringify((await getDoc()).offsets_s) === '{"air sensor":9}' && puts.length === 1, "and nothing was saved by it");
    hooks.get = (path) => api.getJson(path);
    al.clearSuggestion();
  });

  await test("suggestion: a 'Use this' that is refused because another window saved first gives the suggestion back, for the new revision, and says so; pressing it again saves once", async () => {
    await fresh();
    const doc0 = await getDoc();
    al.suggestShift(await suggestionOf({ revision: doc0.revision }));
    check(suggestBox(), "premise: shown");
    await putDoc(null, { "air sensor": 7 });                                  // another window saves first: this tab holds an old revision
    puts.length = 0;
    useButton().click();
    await until(() => statusState() === "conflict", 6000, `state ${statusState()}`);
    await until(() => suggestBox(), 4000, "the suggestion was not given back");
    const said = document.querySelector(".al-status").textContent;
    check(/The suggestion is back in its row: press Use this to try again\.$/.test(said) && !/please make it again/.test(said), `the words: ${said}`);
    const doc1 = await getDoc();
    check(puts.length === 1 && JSON.stringify(doc1.offsets_s) === '{"air sensor":7}', `one refused request and nothing saved by it: ${puts.length}, ${JSON.stringify(doc1.offsets_s)}`);
    const back = al.pendingSuggestion();
    check(back && back.revision === doc1.revision && back.shift === SWING_SHIFT && back.source === DEMO_SOURCE, `given back for revision ${doc1.revision}: ${JSON.stringify(back)}`);
    const done = reloaded(app.ctx.bus);
    useButton().click();
    await done;
    await until(() => statusState() === "saved", 5000, "saved after the second Use this");
    check(puts.length === 2 && puts[1].revision === doc1.revision && puts[1].offsets_s[DEMO_SOURCE] === SWING_SHIFT && puts[1].offsets_s["air sensor"] === 7, `the second request: ${JSON.stringify(puts[1])}`);
    check(!suggestBox() && al.pendingSuggestion() === null, "used: gone");
  });

  await test("suggestion: a hand-over is scrolled into view and takes the focus ONCE; showing the tab again does not take the focus back", async () => {
    await fresh();
    const { ctx } = app;
    const r = row(DEMO_SOURCE);
    r.style.marginTop = "1500px";                                              // far below the visible part of the drawer, as it is with several sources
    const scroller = (() => { for (let q = r.parentElement; q; q = q.parentElement) { const o = getComputedStyle(q).overflowY; if ((o === "auto" || o === "scroll") && q.scrollHeight > q.clientHeight) return q; } return document.scrollingElement; })();
    scroller.scrollTop = 0;
    al.suggestShift(await suggestionOf());
    const box = suggestBox();
    check(box, "premise: shown");
    check(document.activeElement === box, `the focus is on the suggestion (it is on ${document.activeElement && (document.activeElement.className || document.activeElement.tagName)})`);
    const view = scroller === document.scrollingElement ? { top: 0, bottom: window.innerHeight } : scroller.getBoundingClientRect();
    const at = box.getBoundingClientRect();
    check(at.top >= view.top - 2 && at.top < view.bottom, `in view: the row starts at ${Math.round(at.top)}, the visible part is ${Math.round(view.top)} to ${Math.round(view.bottom)}`);
    row(DEMO_SOURCE).querySelector(".al-input").focus();                       // the person goes to a field
    ctx.analysis.open("metrics");
    await sleep(100);
    ctx.analysis.open("alignment");
    await until(() => statusState() !== "loading" && suggestBox(), 5000, "the suggestion after the tab was shown again");
    check(document.activeElement !== suggestBox(), "the same hand-over does not take the focus again");
    check(puts.length === 0, "nothing was sent");
    // handed over AGAIN: the new hand-over is brought into view again
    r.style.marginTop = "1500px";
    scroller.scrollTop = 0;
    al.suggestShift(await suggestionOf());
    await sleep(50);
    check(document.activeElement === suggestBox(), "a new hand-over takes the focus again");
    al.clearSuggestion();
  });

  await test("suggestion: unusable numbers are refused; a source that is not offered and another recording show nothing; one that waits for a tab that was never opened is shown when it opens", async () => {
    await fresh();
    const good = await suggestionOf();
    const bad = [{ shift: NaN }, { shift: Infinity }, { shift: 3600.001 }, { shift: -3601 }, { shift: "19" }, { shift: null }, { confidence: "certain" }, { confidence: undefined }, { source: "" }, { source: 5 },
      { rid: 5 }, { revision: -1 }, { revision: 1.5 }, { resolution: -1 }, { resolution: NaN }];
    for (const over of bad) check(al.suggestShift({ ...good, ...over }) === false && al.pendingSuggestion() === null && !suggestBox(), `taken: ${JSON.stringify(over)}`);
    check(al.suggestShift(null) === false && al.suggestShift("x") === false && al.suggestShift(undefined) === false, "not objects");
    check(al.suggestShift({ ...good, shift: 3600 }) === true && al.pendingSuggestion().shift === 3600 && al.suggestShift({ ...good, shift: -3600 }) === true, "the limits themselves are fine");
    check(al.suggestShift({ ...good, shift: 19.0004 }) === true && al.pendingSuggestion().shift === 19, "rounded to a millisecond like every shift");
    al.suggestShift({ ...good, source: "imported: nothere" });
    check(!suggestBox(), "a source that this recording does not offer shows nothing");
    al.suggestShift({ ...good, rid: "fedcba9876543210" });
    check(!suggestBox(), "a suggestion for another recording shows nothing");
    al.clearSuggestion();
    check(al.pendingSuggestion() === null, "cleared");
    // a suggestion waits in the module until the tab is opened for the first time
    await openApp();
    const doc = await getDoc();
    check(al.suggestShift({ ...good, revision: doc.revision }) === true, "taken before any tab exists");
    check(!suggestBox(), "no tab yet");
    await openTab();
    await until(() => suggestBox(), 4000, "the tab, once opened, does not show the waiting suggestion");
    check(puts.length === 0, "and nothing was sent");
    al.clearSuggestion();
    check(!suggestBox(), "cleared: the row goes");
  });

  await test("suggestion: destroying the viewer forgets it, so that the next viewer starts clean", async () => {
    await fresh();
    al.suggestShift(await suggestionOf());
    check(suggestBox(), "premise");
    app.destroy();
    app = null;
    check(al.pendingSuggestion() === null, "still waiting after the viewer was destroyed");
    await fresh();
    check(!suggestBox(), "shown in the next viewer");
  });

  await test("suggestion: the pinned explanation is unchanged, the other controls are the same, the colours are readable, and the words are plain", async () => {
    await fresh();
    const intro = [...document.querySelectorAll(".al-intro p")].map((p) => p.textContent);
    check(JSON.stringify(intro) === JSON.stringify(EXPLAIN_FULL), `the explanation changed: ${JSON.stringify(intro)}`);
    const controls = () => document.querySelectorAll("#an-panel-alignment button, #an-panel-alignment input").length;
    const before = controls(), rowsBefore = document.querySelectorAll(".al-row").length;
    al.suggestShift(await suggestionOf());
    check(JSON.stringify([...document.querySelectorAll(".al-intro p")].map((p) => p.textContent)) === JSON.stringify(EXPLAIN_FULL), "the explanation changed when a suggestion arrived");
    check(controls() === before + 2 && document.querySelectorAll(".al-row").length === rowsBefore, `controls ${before} -> ${controls()}, rows ${rowsBefore} -> ${document.querySelectorAll(".al-row").length}`);
    check(document.querySelectorAll('link[href*="alignment.css"]').length === 1 && document.querySelectorAll('link[href*="motion_match.css"]').length === 1, "each style sheet is linked once");
    const worst = [];
    for (const sel of [".al-suggest-text", ".al-suggest-detail", ".al-suggest-use", ".al-suggest-dismiss"]) worst.push([sel, contrast(document.querySelector(sel))]);
    const lowBad = worst.filter(([, c]) => c < 4.5);
    check(!lowBad.length, lowBad.map(([s, c]) => `${s} ${c.toFixed(2)}`).join(", "));
    check(getComputedStyle(suggestBox()).borderTopStyle === "solid" && parseFloat(getComputedStyle(suggestBox()).borderTopWidth) >= 1, "a visible border");
    const text = suggestBox().textContent;
    check(!/undefined|NaN|\[object|null|certain|exact|proves|plus or minus|give or take|±/i.test(text), `words: ${text}`);
    rememberSuggestion();
    al.clearSuggestion();
    return `lowest contrast ${Math.min(...worst.map((w) => w[1])).toFixed(2)}`;
  });

  await test("suggestion: the REAL route's answer for a made-up accelerometer file is handed over, shown, used with one click; asked again it gives the same absolute shift beside the saved one", async () => {
    await fresh();
    const { ctx } = app;
    const doc0 = await getDoc();
    check(doc0.sources.some((s) => s.source === SWING_SOURCE), `premise: the world has ${SWING_SOURCE}`);
    const sounds = SWING_CLAPS_MS.map((t) => ({ t_ms: t + SWING_SHIFT * 1000, over_db: 30 }));
    const ask = () => api.postJson(`api/rec/${rid()}/clap/match`, { source: SWING_SOURCE, sounds });
    const first = await ask();
    check(first.status === "suggestion" && first.confidence === "clear" && Math.abs(first.shift_s - SWING_SHIFT) <= 0.15 && first.current_shift_s === 0, `the route: ${first.status} ${first.confidence} ${first.shift_s}`);
    check(first.alignment_revision === doc0.revision, `the route's revision ${first.alignment_revision} against ${doc0.revision}`);
    check(puts.length === 0 && JSON.stringify(await getDoc()) === JSON.stringify(doc0), "asking saves nothing");
    check(al.suggestShift({ rid: rid(), source: first.source, shift: first.shift_s, confidence: first.confidence, resolution: first.resolution_s, revision: first.alignment_revision }), "handed over");
    await until(() => suggestBox(), 3000, "shown");
    check(suggestBox().dataset.source === SWING_SOURCE && suggestBox().querySelector(".al-suggest-text").textContent === `Suggested by the clap search: +${first.shift_s} s.`, suggestBox().textContent);
    check(/How clear: clear\./.test(suggestBox().textContent) && /about 0\.0[345] s/.test(suggestBox().textContent), "the confidence and the resolution of the route");
    rememberSuggestion();
    const before = Array.from(ctx.data.tracks["sig_swing_acc_x"].t_ms.slice(0, 3));
    const done = reloaded(ctx.bus);
    useButton().click();
    await done;
    await until(() => statusState() === "saved", 5000, "saved");
    check(puts.length === 1 && puts[0].revision === doc0.revision && JSON.stringify(puts[0].offsets_s) === JSON.stringify({ [SWING_SOURCE]: first.shift_s }), `the request: ${JSON.stringify(puts)}`);
    const after = Array.from(ctx.data.tracks["sig_swing_acc_x"].t_ms.slice(0, 3));
    check(after.every((t, i) => near(t, before[i] + first.shift_s * 1000, 1e-6)), `the file's times moved later by ${first.shift_s} s: ${before} -> ${after}`);
    const again = await ask();
    check(again.shift_s === first.shift_s && again.current_shift_s === first.shift_s && again.alignment_revision === doc0.revision + 1, `asked again: ${again.shift_s} (saved ${again.current_shift_s}, revision ${again.alignment_revision})`);
    return `route +${first.shift_s} s -> saved; asked again +${again.shift_s} s with +${again.current_shift_s} s saved`;
  });
}

async function incidentTests() {
  await test("no content-security-policy violations and no uncaught errors during the checks", async () => {
    await sleep(100);
    check(incidents.length === 0, `${incidents.length} incidents: ${[...new Set(incidents)].slice(0, 4).join(" | ")}`);
  });
}

// ================================================================ scenes for the pictures

async function scene(name) {
  document.body.dataset.scene = name;
  await buildSkeleton();
  const [{ rid: id }] = await api.getJson("api/library");
  await api.putJson(`api/rec/${id}/alignment`, { revision: null, offsets_s: {} });
  await openApp();
  await openTab();
  const { ctx } = app;
  ctx.visible.ids.splice(0, ctx.visible.ids.length, DEMO, "emp_hr_bpm", "atmo_temp_c");
  ctx.bus.dispatchEvent(new CustomEvent("tracks:visible", { detail: { ids: [...ctx.visible.ids] } }));
  ctx.view.set(0, 60000);
  ctx.clock.seek(20000);
  if (name === "shift") {
    for (const [source, delta] of [["route", 10], [DEMO_SOURCE, 1], ["wristband", -1], ["wristband", -1]]) {
      const done = reloaded(ctx.bus);
      nudge(source, delta).click();
      await done;
      await until(() => statusState() === "saved", 4000, "saved");
    }
    const done = reloaded(ctx.bus);
    typeAndEnter(DEMO_SOURCE, "4.5");
    await done;
    await until(() => statusState() === "saved", 4000, "saved");
  } else if (name === "invalid") {
    typeAndEnter("air sensor", "5000");
  } else if (name === "error") {
    hooks.put = async () => { throw new api.ApiError("GazeWake had a problem saving the time shifts. Check that the disk has room and the folder is still there, then try again.", 500); };
    nudge("weather station", 10).click();
    await until(() => statusState() === "error", 4000, "error state");
  } else if (name === "suggest") {
    await window.__selftest.suggest(19);
    await sleep(100);
  } else if (name === "conflict") {
    await putDoc(null, { "air sensor": 7 });
    const done = reloaded(ctx.bus);
    nudge("wristband", 1).click();
    await until(() => statusState() === "conflict", 6000, "conflict state");
    await done;
  }
  await sleep(400);
  window.__scene = "ready";
}

// ================================================================ run

async function main() {
  const started = performance.now();
  let fatal = null;
  try {
    await buildSkeleton();
    await helperTests();
    await rowTests();
    await shiftTests();
    await conflictTests();
    await manners();
    await walkTests();
    await reviewTests();
    await suggestionTests();
    await incidentTests();
  } catch (e) {
    fatal = e && e.message ? e.message : String(e);
    log(`FATAL: ${fatal}`);
  }
  if (app) { app.destroy(); app = null; }
  const failed = results.filter((r) => !r.ok);
  const payload = {
    kind: "result", final: true, ok: !fatal && failed.length === 0 && results.length > 0, fatal, userAgent: navigator.userAgent,
    window: `${window.innerWidth}x${window.innerHeight}`, dpr: window.devicePixelRatio, dark: matchMedia("(prefers-color-scheme: dark)").matches,
    seconds: Math.round((performance.now() - started) / 1000), tests: results, texts: [...new Set(suggestionTexts.filter(Boolean))],
  };
  log(`done: ${results.length - failed.length} passed, ${failed.length} failed`);
  await post(payload);
}

if (sceneName) {
  scene(sceneName).catch((e) => { window.__scene = `failed: ${e && e.message || e}`; });
} else {
  main().catch(async (e) => { await post({ kind: "result", final: true, ok: false, fatal: String(e && e.message || e), tests: results }).catch(() => {}); });
}
