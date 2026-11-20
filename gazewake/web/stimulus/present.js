// The presenter page (stimulus/present.html): the study editor, the stage, and the glue between the scheduler (stimulus_core.js, which knows nothing of the page)
// and GazeWake's local routes (api/stimulus/..., through ../js/api.js). It promises only "callbacks logged, gaps flagged".
//
// What stays in this window: the study (in memory only: nothing is kept in the browser's storage), the picture and video files (chosen with the file dialog, shown
// from the file itself through a blob address, released after use, never sent anywhere), and the log until it has been saved.
// What is sent to GazeWake: the study (names only), the display facts, and the log as numbered parts: POST api/stimulus/runs, PUT api/stimulus/runs/<id>/parts/<n>,
// POST api/stimulus/runs/<id>/finish. A part is written once as text and sent again byte for byte if it has to be.
// Keys: only the names advance / stop are logged, never which key it was.

import * as core from "./stimulus_core.js";
import { getJson, postJson, putJson, url, isStale } from "../js/api.js";

const $ = (id) => document.getElementById(id);
const BLANK_BG = "#101010";
const FLASH_BG = "#ffffff";
const LARGE_FILE_BYTES = 25 * 1024 * 1024;

// ---------------------------------------------------------------------------------------------------------------------------------
// small helpers
// ---------------------------------------------------------------------------------------------------------------------------------
function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v !== null && v !== undefined) e.setAttribute(k, String(v));
  }
  for (const kid of kids) if (kid) e.append(kid);
  return e;
}
const kb = (bytes) => Math.max(1, Math.round(bytes / 1000));
const mb = (bytes) => (bytes / (1024 * 1024)).toFixed(1);

function downloadText(name, text, type) {
  const blob = new Blob([text], { type });
  const a = document.createElement("a");
  const href = URL.createObjectURL(blob);
  a.href = href;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10000);
}

function stamp() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}_${p(d.getHours())}-${p(d.getMinutes())}-${p(d.getSeconds())}`;
}

function setStatus(text, kind = "") {
  const s = $("pr-status");
  s.textContent = text;
  if (kind) s.dataset.kind = kind; else delete s.dataset.kind;
}

function browserName() {
  const ua = navigator.userAgent || "";
  const m = /(Edg|Chrome|Firefox|Safari)\/(\d+)/.exec(ua);
  return m ? `${m[1] === "Edg" ? "Edge" : m[1]} ${m[2]}` : "unknown";
}
function osName() {
  const ua = navigator.userAgent || "";
  if (/Windows/.test(ua)) return "Windows";
  if (/Android/.test(ua)) return "Android";
  if (/iPhone|iPad/.test(ua)) return "iOS";
  if (/Mac OS X|Macintosh/.test(ua)) return "macOS";
  if (/Linux/.test(ua)) return "Linux";
  return "unknown";
}

/** The facts about the display that a reader of the log needs to judge it. Taken when asked; nothing here is measured beyond what the browser says. */
function displayFacts(refreshMs, gapsUsed) {
  return {
    refresh_interval_ms: core.r3(refreshMs), refresh_estimate_callbacks: gapsUsed === undefined ? null : gapsUsed,
    window_width_px: window.innerWidth, window_height_px: window.innerHeight, screen_width_px: screen.width, screen_height_px: screen.height,
    device_pixel_ratio: window.devicePixelRatio, fullscreen: !!document.fullscreenElement, browser: browserName(), os: osName(),
  };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the study model (what the editor edits) and the files
// ---------------------------------------------------------------------------------------------------------------------------------
const editor = {
  model: null,
  files: new Map(),                       // file name -> File (this window only)
  phase: "setup",                         // setup | running | check
};

function defaultModel() {
  return {
    title: "My study", label: "", order: "fixed", seed: 1, blank_ms: 500, fixation_ms: 0, flash: true,
    items: [
      { id: "S01", kind: "text", text: "Hello", colour: "#808080", file: "", mode: "ms", ms: 2000, group: "", interval: "" },
      { id: "S02", kind: "colour", text: "", colour: "#808080", file: "", mode: "ms", ms: 1000, group: "", interval: "" },
    ],
  };
}

const num = (v) => (typeof v === "number" ? v : String(v).trim() === "" ? undefined : Number(v));

function modelToRaw(m) {
  const raw = { version: 1, title: m.title, order: m.order, flash: !!m.flash, items: [] };
  for (const [k, v] of [["seed", m.seed], ["blank_ms", m.blank_ms], ["fixation_ms", m.fixation_ms]]) { const n = num(v); if (n !== undefined) raw[k] = n; }
  for (const it of m.items) {
    const r = { id: it.id, kind: it.kind };
    if (it.kind === "text") r.text = it.text;
    else if (it.kind === "colour") r.colour = it.colour;
    else r.file = it.file;
    if (it.mode === "ms") { const n = num(it.ms); if (n !== undefined) r.duration_ms = n; } else r.until = it.mode;
    if (it.group) r.group = it.group;
    const iv = num(it.interval);
    if (iv !== undefined) r.interval_ms = iv;
    raw.items.push(r);
  }
  return raw;
}

function studyToModel(study, label) {
  return {
    title: study.title, label: label === undefined ? editor.model.label : label, order: study.order, seed: study.seed, blank_ms: study.blank_ms, fixation_ms: study.fixation_ms, flash: study.flash,
    items: study.items.map((it) => ({
      id: it.id, kind: it.kind, text: it.text || "", colour: it.colour || "#808080", file: it.file || "", mode: it.until ? it.until : "ms", ms: it.duration_ms === undefined ? 1000 : it.duration_ms,
      group: it.group || "", interval: it.interval_ms === undefined ? "" : it.interval_ms,
    })),
  };
}

function nextId() {
  const used = new Set(editor.model.items.map((i) => i.id));
  for (let n = 1; n < 100000; n++) { const id = "S" + String(n).padStart(2, "0"); if (!used.has(id)) return id; }
  return "S" + Date.now();
}

function addItem(kind) {
  const it = { id: nextId(), kind, text: kind === "text" ? "Text" : "", colour: "#808080", file: "", mode: kind === "video" ? "end" : "ms", ms: 1000, group: "", interval: "" };
  editor.model.items.push(it);
  renderItems(editor.model.items.length - 1, "id");
  refreshCheck();
}

function renderItems(focusRow = -1, focusField = "") {
  const body = $("pr-items");
  body.replaceChildren();
  const items = editor.model.items;
  items.forEach((it, i) => {
    const bind = (field, node, key = "input", conv = (v) => v) => { node.dataset.row = String(i); node.dataset.field = field; node.addEventListener(key, () => { it[field] = conv(node.value); refreshCheck(); }); return node; };
    const rowLabel = (what) => `${what} of item ${i + 1}`;
    const kind = el("select", { class: "pr-input", "aria-label": rowLabel("Kind") },
      ...[["text", "Text"], ["colour", "Colour"], ["image", "Picture"], ["video", "Video"]].map(([v, t]) => el("option", { value: v, text: t })));
    kind.value = it.kind;
    kind.dataset.row = String(i); kind.dataset.field = "kind";
    kind.addEventListener("change", () => {
      it.kind = kind.value;
      if (it.kind === "video" && it.mode === "ms") it.mode = "end";
      if (it.kind !== "video" && it.mode === "end") it.mode = "ms";
      renderItems(i, "kind");
      refreshCheck();
    });
    let what;
    if (it.kind === "text") what = bind("text", el("input", { class: "pr-input pr-cell-what", type: "text", maxlength: 500, value: it.text, "aria-label": rowLabel("Text") }));
    else if (it.kind === "colour") {
      const hex = el("input", { class: "pr-input", type: "text", maxlength: 7, size: 8, value: it.colour, "aria-label": rowLabel("Colour, written like #808080") });
      const pick = el("input", { class: "pr-input", type: "color", value: /^#[0-9a-fA-F]{6}$/.test(it.colour) ? it.colour : "#808080", "aria-label": rowLabel("Colour picker") });
      hex.dataset.row = String(i); hex.dataset.field = "colour";
      hex.addEventListener("input", () => { it.colour = hex.value; if (/^#[0-9a-fA-F]{6}$/.test(hex.value)) pick.value = hex.value; refreshCheck(); });
      pick.addEventListener("input", () => { it.colour = pick.value; hex.value = pick.value; refreshCheck(); });
      what = el("div", { class: "pr-rowbtns" }, pick, hex);
    } else {
      what = bind("file", el("input", { class: "pr-input pr-cell-what", type: "text", maxlength: 120, list: "pr-names", value: it.file, "aria-label": rowLabel("File name"), autocomplete: "off" }));
    }
    const mode = el("select", { class: "pr-input", "aria-label": rowLabel("How long it stays") },
      el("option", { value: "ms", text: "milliseconds" }), el("option", { value: "key", text: "until a key" }), ...(it.kind === "video" ? [el("option", { value: "end", text: "until the end" })] : []));
    mode.value = it.mode;
    mode.dataset.row = String(i); mode.dataset.field = "mode";
    mode.addEventListener("change", () => { it.mode = mode.value; renderItems(i, "mode"); refreshCheck(); });
    const ms = it.mode === "ms" ? bind("ms", el("input", { class: "pr-input pr-cell-ms", type: "number", min: 16, max: 600000, step: 1, value: it.ms, "aria-label": rowLabel("Milliseconds on screen") })) : null;
    const move = (d) => () => { const j = i + d; if (j < 0 || j >= items.length) return; [items[i], items[j]] = [items[j], items[i]]; renderItems(j, "id"); refreshCheck(); };
    const tr = el("tr", { class: "pr-row" },
      el("td", { text: String(i + 1) }),
      el("td", {}, bind("id", el("input", { class: "pr-input pr-cell-name", type: "text", maxlength: 40, value: it.id, "aria-label": rowLabel("Name"), autocomplete: "off" }))),
      el("td", {}, kind),
      el("td", {}, what),
      el("td", {}, el("div", { class: "pr-rowbtns" }, mode, ms)),
      el("td", {}, bind("group", el("input", { class: "pr-input pr-cell-group", type: "text", maxlength: 40, value: it.group, "aria-label": rowLabel("Group"), autocomplete: "off" }))),
      el("td", {}, bind("interval", el("input", { class: "pr-input pr-cell-blank", type: "number", min: 0, max: 60000, step: 1, value: it.interval, placeholder: "usual", "aria-label": rowLabel("Blank time after it in milliseconds") }))),
      el("td", {}, el("div", { class: "pr-rowbtns" },
        el("button", { class: "pr-btn pr-small", type: "button", text: "Up", "aria-label": `Move item ${i + 1} up`, onclick: move(-1) }),
        el("button", { class: "pr-btn pr-small", type: "button", text: "Down", "aria-label": `Move item ${i + 1} down`, onclick: move(1) }),
        el("button", { class: "pr-btn pr-small", type: "button", text: "Remove", "aria-label": `Remove item ${i + 1}`, onclick: () => { items.splice(i, 1); renderItems(Math.min(i, items.length - 1), "id"); refreshCheck(); } }))));
    body.append(tr);
  });
  if (focusRow >= 0) {
    const target = body.querySelector(`[data-row="${focusRow}"][data-field="${focusField}"]`);
    if (target) target.focus();
  }
}

function renderFiles() {
  const list = $("pr-filelist");
  list.replaceChildren();
  const used = new Set(editor.model.items.filter((i) => i.kind === "image" || i.kind === "video").map((i) => i.file));
  for (const [name, f] of editor.files) {
    const large = f.size > LARGE_FILE_BYTES;
    list.append(el("li", { text: `${name} (${mb(f.size)} MB)${large ? " - a large file; it may take a moment to prepare" : ""}${used.has(name) ? "" : " - not used by any item"}` }));
  }
  for (const name of used) if (name && !editor.files.has(name)) list.append(el("li", { class: "pr-miss", text: `${name} - needed by an item, not chosen yet` }));
  const dl = $("pr-names") || el("datalist", { id: "pr-names" });
  dl.replaceChildren(...[...editor.files.keys()].map((n) => el("option", { value: n })));
  if (!dl.isConnected) $("setup").append(dl);
}

// ---------------------------------------------------------------------------------------------------------------------------------
// checking the study before the run
// ---------------------------------------------------------------------------------------------------------------------------------
function currentStudy() {
  const m = editor.model;
  const v = core.validateStudy(modelToRaw(m));
  const problems = v.errors.slice();
  if (v.ok) {
    for (const it of v.study.items) if ((it.kind === "image" || it.kind === "video") && !editor.files.has(it.file)) problems.push(`Item ${it.id} needs the file ${it.file}: choose it under 'Picture and video files'.`);
  }
  if (!m.label || m.label.length <= core.LIMITS.maxLabelChars) { /* fine */ } else problems.push(`The label of the run must be at most ${core.LIMITS.maxLabelChars} characters.`);
  return { ok: v.ok && problems.length === 0, study: v.study, problems };    // study: the cleaned study when it is valid (also when a file is still missing)
}

function approxSeconds(plan, refreshMs = 1000 / 60) {
  let ms = 0, open = 0;
  for (const s of plan.steps) { if (s.mode === "ms") ms += s.ms; else if (s.mode === "frames") ms += s.frames * refreshMs; else open++; }
  return { seconds: Math.round(ms / 1000), open };
}

function refreshCheck() {
  const c = currentStudy();
  const ready = $("pr-ready");
  let est = null;
  if (c.study) {                                            // the size is judged as soon as the study itself is valid, whatever else is still missing
    est = core.estimateLogBytes(c.study);
    if (est.refuse) c.problems.push("The log of this study could grow beyond the limit, so the run is not started. Remove some items.");
    c.ok = c.problems.length === 0;
  }
  $("pr-problems").textContent = c.problems.join("\n");
  if (c.ok) {
    const plan = core.buildPlan(c.study);
    const t = approxSeconds(plan);
    ready.textContent = `Ready: ${c.study.items.length} items, about ${t.seconds} seconds${t.open ? ` plus the ${t.open} item${t.open === 1 ? "" : "s"} that wait for a key or the end of a video` : ""}. `
      + `The log of this study can take at most about ${kb(est.bytes)} KB (the limit is ${kb(core.BUDGET.refuseBytes)} KB).`
      + (est.warn ? " That is more than the presenter likes: you will be asked before it starts." : "");
  } else ready.textContent = "";
  $("pr-start").disabled = !c.ok || editor.phase !== "setup" || c.problems.length > 0;
  $("pr-check").disabled = editor.phase !== "setup";
  renderFiles();
  return c;
}

function applyStudy(obj, source) {
  const v = core.validateStudy(obj);
  if (!v.ok) { setStatus(`That study could not be used: ${v.errors[0]}${v.errors.length > 1 ? ` (and ${v.errors.length - 1} more problem${v.errors.length > 2 ? "s" : ""})` : ""}`, "error"); return false; }
  editor.model = studyToModel(v.study);
  syncFields();
  renderItems();
  refreshCheck();
  setStatus(`The study "${v.study.title || "without a title"}" was loaded (${source}).`);
  return true;
}

function syncFields() {
  const m = editor.model;
  $("pr-title").value = m.title;
  $("pr-label").value = m.label;
  $("pr-order").value = m.order;
  $("pr-seed").value = m.seed;
  $("pr-blank").value = m.blank_ms;
  $("pr-fixation").value = m.fixation_ms;
  $("pr-flash").checked = !!m.flash;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the stage
// ---------------------------------------------------------------------------------------------------------------------------------
const stage = $("stage");
const prepared = new Map();                 // item id -> {item, ready, failed, url, img, video}
let watchToken = null;

function clearContent() { stage.replaceChildren(); }
function resetBackground() { stage.style.backgroundColor = BLANK_BG; }

function prepareItem(item) {
  let e = prepared.get(item.id);
  if (e) return e;
  e = { item, ready: false, failed: false, url: null, img: null, video: null };
  prepared.set(item.id, e);
  const file = editor.files.get(item.file);
  if (!file) { e.failed = true; return e; }
  e.url = URL.createObjectURL(file);
  if (item.kind === "image") {
    const img = new Image();
    img.className = "pr-stage-img";
    img.alt = "";
    img.src = e.url;
    e.img = img;
    img.decode().then(() => { e.ready = true; }, () => { e.failed = true; });
  } else {
    const v = document.createElement("video");
    v.className = "pr-stage-video";
    v.preload = "auto";
    v.playsInline = true;
    e.video = v;
    v.addEventListener("canplaythrough", () => { e.ready = true; }, { once: true });
    v.addEventListener("error", () => { e.failed = true; });
    v.src = e.url;
    v.load();
  }
  return e;
}

function release(id) {
  const e = prepared.get(id);
  if (!e) return;
  prepared.delete(id);
  if (e.video) { try { e.video.pause(); e.video.removeAttribute("src"); e.video.load(); } catch (err) { /* already gone */ } }
  if (e.img) e.img.removeAttribute("src");
  if (e.url) URL.revokeObjectURL(e.url);
}

/** Prepares (decodes) the next two pictures or videos after step `index`: one or two ahead, never the whole set. */
function prefetchAfter(run, index) {
  let n = 0;
  for (let i = index + 1; i < run.plan.steps.length && n < 2; i++) {
    const s = run.plan.steps[i];
    if (s.kind === "stimulus" && (s.item.kind === "image" || s.item.kind === "video")) { prepareItem(s.item); n++; }
  }
}

function showStep(run, step, info = {}) {
  clearContent();
  resetBackground();
  stage.dataset.step = step.id;
  stage.dataset.kind = step.kind === "stimulus" ? step.item.kind : step.kind;
  if (step.kind === "blank") return {};
  if (step.kind === "fixation") { stage.append(el("div", { class: "pr-stage-text pr-stage-cross", text: "+" })); return {}; }
  if (step.kind === "flash") { stage.style.backgroundColor = FLASH_BG; return {}; }
  const item = step.item;
  if (item.kind === "text") { stage.append(el("div", { class: "pr-stage-text", text: item.text })); return {}; }
  if (item.kind === "colour") { stage.style.backgroundColor = item.colour; return {}; }
  const e = prepareItem(item);
  if (e.failed) {                                                  // the scheduler flags the item, and ends a video that waits for its end (nothing would ever end it)
    stage.append(el("div", { class: "pr-stage-text", text: "This file could not be shown." }));
    run.fileProblem = true;
    return { failed: true };
  }
  const late = !e.ready;
  if (item.kind === "image") { stage.append(e.img); return late ? { late: true } : {}; }
  const v = e.video;
  stage.append(v);
  if (!info.resume) { try { v.currentTime = 0; } catch (err) { /* not seekable yet: it starts at the beginning anyway */ } }
  const token = watchVideo(run, v);
  const p = v.play();
  if (p && p.catch) p.catch((err) => {                              // the browser refused to play it (its own words are not shown). Taking the video away pauses it: that is no refusal.
    if (watchToken !== token || (err && err.name === "AbortError")) return;
    run.fileProblem = true;
    run.pres.noteVideoFailed();
  });
  return late ? { late: true } : {};
}

/** Watches the video that is on the stage: its end and its failure first (a step that waits for the end of a video must not depend on the frame callbacks, which some browsers do not have),
 * then its frame callbacks. Returns the token that tells the video's events from those of an earlier one. */
function watchVideo(run, video) {
  const token = {};
  watchToken = token;
  video.addEventListener("ended", () => { if (watchToken === token) run.pres.noteVideoEnded(); }, { once: true });
  video.addEventListener("error", () => { if (watchToken === token) { run.fileProblem = true; run.pres.noteVideoFailed(); } }, { once: true });
  if (!("requestVideoFrameCallback" in video)) { run.noVideoFrames = true; return token; }
  const cb = (now, meta) => {
    if (watchToken !== token) return;
    run.pres.noteVideoFrame({ now_perf_ms: now, presentation_perf_ms: meta.presentationTime, expected_display_perf_ms: meta.expectedDisplayTime, media_time_s: meta.mediaTime, presented_frames: meta.presentedFrames });
    video.requestVideoFrameCallback(cb);
  };
  video.requestVideoFrameCallback(cb);
  return token;
}

function hideStep(step) {
  watchToken = null;
  clearContent();
  resetBackground();
  if (step.kind === "stimulus" && (step.item.kind === "image" || step.item.kind === "video")) release(step.item.id);
}

function showPause() {
  watchToken = null;
  const v = stage.querySelector("video");
  if (v) v.pause();
  stage.replaceChildren(el("div", { class: "pr-stage-pause", text: "Paused: this window was hidden or covered. Press Space to go on, or Escape to stop." }));
  resetBackground();
}

function enterStage(kind) {
  editor.phase = kind;
  document.body.dataset.state = kind;
  stage.hidden = false;
  clearContent();
  resetBackground();
}

function leaveStage() {
  stage.hidden = true;
  clearContent();
  editor.phase = "setup";
  document.body.dataset.state = "setup";
  delete stage.dataset.step;
  delete stage.dataset.kind;
  for (const id of [...prepared.keys()]) release(id);
  try { if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); } catch (err) { /* not in full screen */ }
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the run and its log
// ---------------------------------------------------------------------------------------------------------------------------------
let run = null;

function confirmBox(text, yes = "Go on", no = "Cancel") {
  return new Promise((resolve) => {
    $("pr-confirm-text").textContent = text;
    $("pr-confirm-yes").textContent = yes;
    $("pr-confirm-no").textContent = no;
    $("pr-confirm").hidden = false;
    const done = (v) => { $("pr-confirm").hidden = true; $("pr-confirm-yes").onclick = null; $("pr-confirm-no").onclick = null; resolve(v); };
    $("pr-confirm-yes").onclick = () => done(true);
    $("pr-confirm-no").onclick = () => done(false);
    $("pr-confirm-yes").focus();
  });
}

async function onStart() {
  const c = refreshCheck();
  if (!c.ok || editor.phase !== "setup") return;
  const est = core.estimateLogBytes(c.study);
  if (est.refuse) { setStatus("The log of this study could grow beyond the limit, so the run is not started. Remove some items.", "error"); return; }
  $("pr-start").disabled = true;
  if (est.warn) {
    const go = await confirmBox(`The log of this study can take about ${kb(est.bytes)} KB at most, more than the ${kb(core.BUDGET.warnBytes)} KB the presenter is comfortable with. Start anyway?`, "Start anyway");
    if (!go) { refreshCheck(); return; }
  }
  setStatus("Checking that GazeWake can save the log ...");
  let saving = true;
  try { await getJson("api/stimulus/runs"); } catch (e) { saving = false; }
  if (!saving) {
    const go = await confirmBox("GazeWake does not answer, so the log cannot be saved there now. If you go on, the log stays in this window and you can save a copy at the end. Start anyway?", "Start anyway");
    if (!go) { setStatus("Not started.", "warn"); refreshCheck(); return; }
  }
  beginRun(c.study);
}

function beginRun(study) {
  const plan = core.buildPlan(study);
  const keeper = core.createLogKeeper();
  run = {
    study, plan, keeper, pres: null, label: editor.model.label.trim(), id: null, partLimit: core.BUDGET.partLimitDefault, creating: false, createTries: 0, createBody: null,
    sending: false, failing: false, halted: false, haltReason: "", lastError: "", lastCutPerf: performance.now(), finished: false, summary: null, header: null, finalizing: null,
    fileProblem: false, noVideoFrames: false, display: null, finishedOnServer: false,
  };
  $("pr-result").hidden = true;
  enterStage("running");
  prefetchAfter(run, -1);
  try { document.documentElement.requestFullscreen().catch(() => {}); } catch (err) { /* the browser refused full screen: the run goes on in the window */ }
  run.pres = core.createPresentation({
    plan,
    raf: (cb) => requestAnimationFrame(cb), cancel: (h) => cancelAnimationFrame(h),
    now: () => performance.now(), wall: () => Date.now(),
    show: (step, info) => showStep(run, step, info), hide: (step) => hideStep(step),
    log: (record) => keeper.add(record),
    hooks: {
      onWarm: (info) => onWarm(info),
      onStep: ({ step, index }) => { prefetchAfter(run, index); },
      onBlank: () => checkpoint("blank"),
      onPause: () => showPause(),
      onResume: ({ step }) => { if (step) showStep(run, step, { resume: true }); },
      onDone: (summary) => endRun(summary),
    },
  });
  run.pres.start();
}

function onWarm(info) {
  const r = run;
  r.display = displayFacts(info.refresh_ms, info.gaps_used);
  r.header = {
    format: 1, wording: core.WORDING, study: r.study, plan: { order_ids: r.plan.order_ids, stimuli: r.plan.stimuli, steps: r.plan.steps.length }, display: r.display, label: r.label,
    time_origin_wall_ns: core.wallNs(performance.timeOrigin), started_perf_ms: core.r3(r.pres.summary().started_perf_ms),
  };
  r.createBody = Object.assign({}, r.header, { budget_estimate_bytes: core.estimateLogBytes(r.study).bytes });
  ensureRun();
}

async function ensureRun() {
  const r = run;
  if (!r || r.id || r.creating || r.halted || r.createTries >= 3 || !r.createBody) return;
  r.creating = true;
  r.createTries++;
  try {
    const ans = await postJson("api/stimulus/runs", r.createBody);
    if (ans && typeof ans.run_id === "string" && ans.run_id) {
      r.id = ans.run_id;
      if (Number.isInteger(ans.part_limit) && ans.part_limit > 0) r.partLimit = ans.part_limit;
      r.failing = false;
    } else { r.failing = true; r.lastError = "GazeWake did not give this run a place in the log."; }
  } catch (e) { onSendError(r, e); } finally { r.creating = false; }
}

function onSendError(r, e) {
  if (isStale(e)) { r.halted = true; r.haltReason = "GazeWake was closed or restarted, so this window can no longer save there. Do not close this window before you have saved a copy."; }
  else if (e && e.status === 409) { r.halted = true; r.haltReason = "GazeWake already holds a different version of part of this log, so saving stopped. Save a copy of the log from this window."; }
  else if (e && (e.status === 400 || e.status === 413 || e.status === 415)) { r.halted = true; r.haltReason = `GazeWake did not accept the log: ${e.message}`; }
  else { r.failing = true; r.lastError = e && e.message ? e.message : "GazeWake did not answer."; }
}

/** Cuts the waiting records into numbered parts (and notes in the log that, when and in what situation it was done). */
function cutParts(reason) {
  const made = run.keeper.cut();
  run.lastCutPerf = performance.now();
  if (reason !== "end") for (const p of made) run.keeper.add({ type: "part", n: p.n, sent_perf_ms: core.r3(performance.now()), bytes: p.bytes, records: p.records, during: reason });
  return made;
}

/** Called by the scheduler at the start of a blank interval (nothing is on screen then), and nowhere else while a stimulus can be on. */
function checkpoint(reason) {
  const r = run;
  if (!r || r.finished) return;
  if (!r.id) ensureRun();
  const due = core.checkpointDue({ waitingBytes: r.keeper.waitingBytes(), sinceLastMs: performance.now() - r.lastCutPerf, partsMade: r.keeper.partsMade(), partLimit: r.partLimit });
  if (due) cutParts(reason);
  if (r.keeper.pending().length) pump();
}

/** The window is hidden or is going away: nothing the person watches is disturbed. Cuts what is waiting and tries to send it (no claim that it arrives). */
function sendNow(reason) {
  const r = run;
  if (!r) return;
  if (r.keeper.waitingBytes() > 0 && r.partLimit - r.keeper.partsMade() > 2) cutParts(reason);
  if (!r.id) ensureRun().then(pump); else pump();
}

async function pump() {
  const r = run;
  if (!r || !r.id || r.sending || r.halted) return;
  r.sending = true;
  try {
    for (const part of r.keeper.pending()) {
      try {
        await putJson(`api/stimulus/runs/${r.id}/parts/${part.n}`, JSON.parse(part.text));
        r.keeper.ack(part.n);
        r.failing = false;
      } catch (e) { onSendError(r, e); break; }
    }
  } finally { r.sending = false; }
}

function savedSummary(r) {
  const pending = r.keeper.pending().length;
  if (r.finishedOnServer) return `The log is saved in GazeWake (${r.keeper.partsMade()} part${r.keeper.partsMade() === 1 ? "" : "s"}).`;
  if (r.halted) return `The log is not saved in GazeWake. ${r.haltReason} The log is still in this window: use 'Save a copy of the log'.`;
  if (r.failing || !r.id || pending) return `The log is not saved in GazeWake yet (${r.lastError || "waiting"}). It is still in this window: use 'Save a copy of the log', or try saving again.`;
  return "The log is being saved ...";
}

async function finalize(r) {
  if (r.finishedOnServer) return;
  r.keeper.cut();
  r.lastCutPerf = performance.now();
  for (let attempt = 0; attempt < 4 && !r.halted; attempt++) {
    if (!r.id) await ensureRun();
    if (r.id) await pump();
    if (r.id && r.keeper.pending().length === 0) break;
    await new Promise((res) => setTimeout(res, 700));
    r.createTries = Math.min(r.createTries, 2);
  }
  if (r.id && r.keeper.pending().length === 0 && !r.halted) {
    try {
      await postJson(`api/stimulus/runs/${r.id}/finish`, { summary: Object.assign({}, r.summary, { display: displayFacts(r.summary.refresh_ms) }), parts: r.keeper.partsMade(), events: r.keeper.count() });
      r.finishedOnServer = true;
      r.failing = false;
    } catch (e) { onSendError(r, e); }
  }
  showSaved(r);
}

function showSaved(r) {
  $("pr-saved").textContent = savedSummary(r);
  $("pr-retry").hidden = r.finishedOnServer || r.halted;
  const links = r.finishedOnServer && r.id;
  for (const [id, name] of [["pr-csv", "log.csv"], ["pr-signal", "signal.csv"]]) {
    const a = $(id);
    a.hidden = !links;
    if (links) { try { a.href = url(`api/stimulus/runs/${r.id}/${name}`); } catch (e) { a.hidden = true; } }
  }
}

function endRun(summary) {
  const r = run;
  r.finished = true;
  r.summary = summary;
  leaveStage();
  setStatus(summary.outcome === "complete" ? "The run is finished." : "The run was stopped before the end.", summary.outcome === "complete" ? "" : "warn");
  const records = r.keeper.records();
  const flagged = records.filter((e) => e.type === "off" && e.flags && e.flags.length);
  $("pr-result").hidden = false;
  const gaps = summary.frame_gaps;
  $("pr-result-text").textContent = `${summary.outcome === "complete" ? `All ${summary.stimuli_shown} items were shown` : `${summary.stimuli_shown} items were shown before the stop`}. `
    + `Frame callbacks logged: ${summary.callbacks}, with a refresh interval of ${summary.refresh_ms === null ? "not yet measured" : `about ${summary.refresh_ms} ms`}. Gaps flagged: ${gaps.count} (callbacks that came more than 1.5 refresh intervals after the one before). `
    + `Items with at least one flag: ${summary.stimuli_flagged} of ${summary.stimuli_shown}. `
    + (r.noVideoFrames ? "This browser has no video frame callbacks, so video frames were not logged. " : "")
    + (r.fileProblem ? "A file could not be shown or played; the log marks that item. " : "")
    + "This log says when the page's screen callbacks ran. It does not say when light left the screen or what a person saw.";
  const list = $("pr-result-flags");
  list.replaceChildren();
  const seen = new Set();
  for (const e of flagged.slice(0, 200)) { list.append(el("li", { text: `${e.id}: ${e.flags.join(", ")}` })); for (const f of e.flags) seen.add(f); }
  if (flagged.length > 200) list.append(el("li", { text: `... and ${flagged.length - 200} more items with a flag` }));
  for (const f of core.FLAGS) if (seen.has(f)) list.append(el("li", { text: `${f}: ${core.FLAG_TEXT[f]}` }));
  $("pr-saved").textContent = "The log is being saved ...";
  $("pr-retry").hidden = true;
  $("pr-csv").hidden = true;
  $("pr-signal").hidden = true;
  finalize(r);
  refreshCheck();
}

function onStop() { if (run && !run.finished && run.pres) run.pres.stop(); }

// ---------------------------------------------------------------------------------------------------------------------------------
// the timing check: the numbers of this PC, this window, now. Behind a warning and a confirm; two close greys, a pair of changes once a second.
// ---------------------------------------------------------------------------------------------------------------------------------
let check = null;

function openCheck() { $("pr-tc").hidden = false; $("pr-tc-ok").checked = false; $("pr-tc-go").disabled = true; $("pr-tc-result").textContent = ""; $("pr-tc-ok").focus(); }

function runCheck() {
  if (!$("pr-tc-ok").checked || editor.phase !== "setup") return;
  enterStage("check");
  stage.dataset.step = "timing-check";
  stage.dataset.kind = "check";
  const [a, b] = core.TIMING_CHECK.colours;
  stage.style.backgroundColor = a;
  const c = { stamps: [], hold: null, idx: 0, stopped: false };
  check = c;
  const step = (ts) => {
    if (check !== c) return;
    c.stamps.push(ts);
    if (c.hold === null && c.stamps.length >= 12) {
      const gaps = [];
      for (let i = 1; i < c.stamps.length; i++) gaps.push(c.stamps[i] - c.stamps[i - 1]);
      c.hold = Math.max(1, Math.round(core.TIMING_CHECK.hold_ms / core.median(gaps)));
    }
    if (c.hold && c.stamps.length % c.hold === 0) { c.idx ^= 1; stage.style.backgroundColor = c.idx ? b : a; }
    if (c.stamps.length >= core.TIMING_CHECK.frames) endCheck(c, false);
    else requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function endCheck(c, stopped) {
  if (check !== c) return;
  check = null;
  leaveStage();
  const out = $("pr-tc-result");
  if (stopped || c.stamps.length < 20) { out.textContent = "The timing check was stopped before it had enough callbacks."; return; }
  const s = core.timingCheckStats(c.stamps);
  out.textContent = `Timing check: ${s.callbacks} frame callbacks, refresh interval about ${s.median_ms} ms (median), 95th percentile ${s.p95_ms} ms, largest ${s.max_ms} ms, `
    + `${s.gaps_over_1p5x} gap${s.gaps_over_1p5x === 1 ? "" : "s"} above 1.5 refresh intervals. These numbers apply only to this PC, this window and this moment; they say nothing about when light left the screen.`;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// wiring
// ---------------------------------------------------------------------------------------------------------------------------------
function wire() {
  editor.model = defaultModel();
  const m = () => editor.model;
  $("pr-title").addEventListener("input", (e) => { m().title = e.target.value; refreshCheck(); });
  $("pr-label").addEventListener("input", (e) => { m().label = e.target.value; refreshCheck(); });
  $("pr-order").addEventListener("change", (e) => { m().order = e.target.value; refreshCheck(); });
  $("pr-seed").addEventListener("input", (e) => { m().seed = e.target.value; refreshCheck(); });
  $("pr-blank").addEventListener("input", (e) => { m().blank_ms = e.target.value; refreshCheck(); });
  $("pr-fixation").addEventListener("input", (e) => { m().fixation_ms = e.target.value; refreshCheck(); });
  $("pr-flash").addEventListener("change", (e) => { m().flash = e.target.checked; refreshCheck(); });
  for (const kind of ["text", "colour", "image", "video"]) $("pr-add-" + kind).addEventListener("click", () => addItem(kind));
  $("pr-files").addEventListener("change", (e) => {
    for (const f of e.target.files) editor.files.set(f.name, f);
    e.target.value = "";
    refreshCheck();
    setStatus(`${editor.files.size} file${editor.files.size === 1 ? "" : "s"} chosen.`);
  });
  $("pr-load").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    if (f.size > 2 * 1024 * 1024) { setStatus("That file is too large to be a study file.", "error"); return; }
    try { applyStudy(JSON.parse(await f.text()), "from a file"); } catch (err) { setStatus("That file is not a study file GazeWake can read.", "error"); }
  });
  $("pr-usepaste").addEventListener("click", () => {
    try { applyStudy(JSON.parse($("pr-paste").value), "pasted"); } catch (err) { setStatus("The pasted text is not a study GazeWake can read.", "error"); }
  });
  $("pr-save").addEventListener("click", () => {
    const c = currentStudy();
    if (!c.study) { setStatus("The study has problems, so it cannot be saved as a file yet. They are listed below.", "error"); return; }
    downloadText("gazewake_study.json", JSON.stringify(c.study, null, 2), "application/json");
    setStatus("The study was saved as a file (it holds names of files, not the files).");
  });
  $("pr-start").addEventListener("click", onStart);
  $("pr-check").addEventListener("click", openCheck);
  $("pr-tc-ok").addEventListener("change", (e) => { $("pr-tc-go").disabled = !e.target.checked; });
  $("pr-tc-go").addEventListener("click", runCheck);
  $("pr-tc-cancel").addEventListener("click", () => { $("pr-tc").hidden = true; });
  $("pr-copy").addEventListener("click", () => {
    if (!run) return;
    downloadText(`presenter_log_${stamp()}.json`, run.keeper.copyText(Object.assign({}, run.header, { run_id_known: !!run.id })), "application/json");
  });
  $("pr-retry").addEventListener("click", () => {
    if (!run || !run.finished) return;
    run.halted = false; run.createTries = 0; run.failing = false;
    $("pr-saved").textContent = "Trying to save the log ...";
    finalize(run);
  });

  document.addEventListener("keydown", (e) => {
    if (editor.phase === "check") { if (e.key === "Escape") { e.preventDefault(); endCheck(check, true); } return; }
    if (editor.phase !== "running" || !run || run.finished) return;
    if (e.repeat) return;
    if (e.key === "Escape") { e.preventDefault(); onStop(); return; }
    if (e.key === " " || e.key === "Enter") {
      e.preventDefault();
      if (run.pres.state().phase === "paused") run.pres.resume(); else run.pres.advance();
    }
  });
  document.addEventListener("contextmenu", (e) => { if (editor.phase !== "setup") e.preventDefault(); });
  document.addEventListener("visibilitychange", () => {
    if (check && document.visibilityState === "hidden") { endCheck(check, true); return; }
    if (!run || run.finished || editor.phase !== "running") return;
    if (document.visibilityState === "hidden") { run.pres.pageHidden(); sendNow("hidden"); } else run.pres.pageVisible();
  });
  window.addEventListener("pagehide", () => { if (run && !run.finished) sendNow("leaving"); });
  window.addEventListener("beforeunload", (e) => {
    const r = run;
    const unsaved = !!r && (!r.finished || (r.keeper.unsentBytes() > 0 && (r.halted || r.failing || !r.id || r.keeper.wouldLoseWork({ stale: r.halted, failing: r.failing }))));
    if (!unsaved) return undefined;
    e.preventDefault();
    e.returnValue = "";                                            // the browser asks "Leave site?" with its own words
    return "";
  });
  // a study sent by the viewer's tab: only from the same address
  window.addEventListener("message", (ev) => {
    if (ev.origin !== location.origin || !ev.data || ev.data.type !== "gazewake-study" || !ev.data.study || typeof ev.data.study !== "object") return;
    // the viewer's tab learns whether the study was used: a window that shows a run or a check does not take one (it would change the study under the run)
    const result = editor.phase !== "setup" ? "busy" : applyStudy(ev.data.study, "sent from the viewer") ? "applied" : "invalid";
    try { if (ev.source) ev.source.postMessage({ type: "gazewake-study-result", result }, location.origin); } catch (err) { /* the window that sent it is gone */ }
  });
  try { if (window.opener) window.opener.postMessage({ type: "gazewake-presenter-ready" }, location.origin); } catch (err) { /* no opener: nothing to tell */ }

  syncFields();
  renderItems();
  refreshCheck();
}

wire();
