// Checks of the hook ctx.scene of js/video.js (stage, video, rect(), frameMs(), onFrame(fn), onLayout(fn)) in a real browser, on the MOCK session.
// The page builds the viewer like selftest/drawer_tabs.js does and puts the checks on window.__scene.tests; tools/selftest_scene.py calls them one by one
// and changes the window size and the display scaling between them (a page cannot do that to itself). Each check returns a short sentence on success and
// throws an Error with the reason otherwise. Expected values come from this file's own code (the clip's frame time stamps, the picture fitted into the
// stage by its own formula, the geometry the browser reports for the gaze layer), never from the code under test.
// No pixel of the picture or of a canvas is read: only sizes, positions and numbers.
import { start } from "../js/main.js";
import * as api from "../js/api.js";

const params = new URLSearchParams(location.search);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function check(condition, message) {
  if (!condition) throw new Error(message);
}
async function until(condition, ms, message) {
  const t0 = performance.now();
  while (!condition()) {
    if (performance.now() - t0 > ms) throw new Error(`timed out: ${message}`);
    await sleep(15);
  }
}

// own implementation of "last element <= x" in a sorted array
function lastAtOrBefore(arr, x) {
  let lo = 0;
  let hi = arr.length - 1;
  let answer = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] <= x) { answer = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return answer;
}
// own implementation of "index of the element nearest to x"
function nearestSorted(arr, x) {
  const k = lastAtOrBefore(arr, x);
  if (k < 0) return 0;
  return k + 1 < arr.length && Math.abs(arr[k + 1] - x) < Math.abs(arr[k] - x) ? k + 1 : k;
}

// ---------------------------------------------------------------- the viewer

const html = await (await fetch(api.base)).text();
const doc = new DOMParser().parseFromString(html, "text/html");
for (const n of [...doc.body.children].filter((e) => e.tagName !== "SCRIPT" && e.tagName !== "NOSCRIPT").reverse()) document.body.prepend(document.importNode(n, true));
for (const k of ["tracks", "sidebar", "gaze", "trail", "analysis"]) api.prefs.remove(k);
const noVideo = params.has("novideo");
const app = await start({ search: "", ...(noVideo ? { panels: { video: () => null } } : {}) });
window.__app = app;

// the frames the browser presents, by this file's own frame callback (registered after the app's, so that in one frame the app's runs first)
const tracker = { ms: null };
if (!noVideo && app.panels.video.video) {
  const loop = () => app.panels.video.video.requestVideoFrameCallback((now, md) => { tracker.ms = md.mediaTime * 1000; loop(); });
  loop();
}

const ctx = app.ctx;
const world = () => ctx.data.world;
const shownFrame = () => (tracker.ms === null ? -1 : lastAtOrBefore(world(), tracker.ms + 0.5));

/** Pause, move the clock to frame k's stamp plus `offset` ms and wait until the browser has presented frame k. Returns the time asked for. */
async function show(k, offset = 0) {
  const { clock } = ctx;
  clock.pause();
  const target = world()[k] + offset;
  clock.seek(target);
  await until(() => shownFrame() === k, 10000, `the picture to show frame ${k}`);
  return target;
}

/** The geometry of the gaze layer as the browser reports it, relative to the stage. */
function layerGeometry() {
  const stage = document.querySelector(".video-stage");
  const layer = document.querySelector(".gaze-layer");
  const sr = stage.getBoundingClientRect();
  const lr = layer.getBoundingClientRect();
  return {
    measured: { x: lr.left - sr.left - stage.clientLeft, y: lr.top - sr.top - stage.clientTop, w: lr.width, h: lr.height },
    style: { x: parseFloat(layer.style.left), y: parseFloat(layer.style.top), w: parseFloat(layer.style.width), h: parseFloat(layer.style.height) },
    canvas: { w: layer.width, h: layer.height },
    hidden: layer.hidden,
  };
}
const sameBox = (a, b, tol) => ["x", "y", "w", "h"].every((k) => Math.abs(a[k] - b[k]) <= tol);
const fmtBox = (r) => (r ? `(${r.x.toFixed(2)}, ${r.y.toFixed(2)}, ${r.w.toFixed(2)} x ${r.h.toFixed(2)})` : "null");

const tests = {};

// ---------------------------------------------------------------- existence and removal

tests.hook = () => {
  const scene = ctx.scene;
  check(scene && typeof scene === "object", "ctx.scene is missing after mount");
  check(Object.keys(scene).sort().join() === "frameMs,onFrame,onLayout,rect,stage,video", `ctx.scene has the members ${Object.keys(scene).sort().join()}`);
  check(scene.stage === document.querySelector(".video-stage"), "ctx.scene.stage is not the .video-stage element");
  check(scene.video === document.querySelector("video.scene") && scene.video === app.panels.video.video, "ctx.scene.video is not the <video> element");
  for (const f of ["rect", "frameMs", "onFrame", "onLayout"]) check(typeof scene[f] === "function", `ctx.scene.${f} is not a function`);
  check(app.panels.video.scene === scene, "the panel handle does not carry the same scene object");
  const off = scene.onFrame(() => {});
  check(typeof off === "function", "onFrame did not return off()");
  off();
  const off2 = scene.onLayout(() => {});
  check(typeof off2 === "function", "onLayout did not return off()");
  off2();
  check(typeof scene.onFrame(null) === "function", "onFrame(null) must still return an off() function");
  return "ctx.scene = {stage, video, rect, frameMs, onFrame, onLayout}; stage and video are the real elements";
};

tests.absentWithoutVideo = () => {
  check(noVideo, "this check belongs to ?novideo=1");
  check(!("scene" in ctx) && ctx.scene === undefined, "ctx.scene exists although no video part was mounted");
  check(!("sound" in ctx), "ctx.sound exists although no video part was mounted");
  check(!document.querySelector(".gaze-layer") && !document.querySelector("video.scene"), "the video part's elements are on the page");
  return "no video part: ctx.scene is absent (not null, not an empty object)";
};

// ---------------------------------------------------------------- rect()

/** rect() against three independent sources; `dpr` is the display scaling the driver has set. */
tests.rect = (label, dpr) => {
  const scene = ctx.scene;
  const stage = scene.stage;
  const video = scene.video;
  check(video.videoWidth > 0, "the video has no size yet");
  check(Math.abs(window.devicePixelRatio - dpr) < 1e-9, `the window has the display scaling ${window.devicePixelRatio}, not ${dpr}`);
  const r = scene.rect();
  check(r && [r.x, r.y, r.w, r.h].every(Number.isFinite), `rect() is ${JSON.stringify(r)}`);
  // 1. this file's own "contain" fit of the video's size into the stage
  const sw = stage.clientWidth;
  const sh = stage.clientHeight;
  const s = Math.min(sw / video.videoWidth, sh / video.videoHeight);
  const mine = { w: video.videoWidth * s, h: video.videoHeight * s };
  mine.x = (sw - mine.w) / 2;
  mine.y = (sh - mine.h) / 2;
  check(sameBox(r, mine, 0.01), `rect() ${fmtBox(r)} is not the picture fitted into the ${sw} x ${sh} stage by the test's own formula ${fmtBox(mine)}`);
  // 2. what layout() gave the gaze layer: its style, and where the browser really put it
  const g = layerGeometry();
  check(!g.hidden, "the gaze layer is hidden although there is a picture");
  check(sameBox(r, g.style, 0.01), `rect() ${fmtBox(r)} differs from the gaze layer's style ${fmtBox(g.style)}`);
  check(sameBox(r, g.measured, 0.05), `rect() ${fmtBox(r)} differs from where the browser put the gaze layer ${fmtBox(g.measured)}`);
  // 3. the pixel grid of the layer is the picture times the display scaling (a second canvas with the same rect and ratio must have the same size)
  check(g.canvas.w === Math.round(r.w * dpr) && g.canvas.h === Math.round(r.h * dpr), `the gaze layer has ${g.canvas.w} x ${g.canvas.h} pixels, not ${Math.round(r.w * dpr)} x ${Math.round(r.h * dpr)}`);
  // inside the stage, the video's shape
  check(r.x >= -0.01 && r.y >= -0.01 && r.x + r.w <= sw + 0.01 && r.y + r.h <= sh + 0.01, `rect() ${fmtBox(r)} leaves the ${sw} x ${sh} stage`);
  check(Math.abs(r.w / r.h - video.videoWidth / video.videoHeight) < 1e-6, `rect() has the shape ${r.w / r.h}, the video ${video.videoWidth / video.videoHeight}`);
  check(r.w > 100 && r.h > 50, `rect() is only ${fmtBox(r)}`);
  // a copy: changing what rect() returned changes neither the next rect() nor the gaze layer
  const before = { x: r.x, y: r.y, w: r.w, h: r.h };
  r.x += 100; r.w = 1;
  check(sameBox(scene.rect(), before, 0) && sameBox(layerGeometry().style, g.style, 0), "rect() hands out the object the video part itself uses");
  const bars = before.x > 0.5 ? `bars left and right (${before.x.toFixed(1)} px)` : before.y > 0.5 ? `bars above and below (${before.y.toFixed(1)} px)` : "no bars";
  return `${label}: stage ${sw} x ${sh}, ratio ${dpr}: rect ${fmtBox(before)}, ${bars}, layer ${g.canvas.w} x ${g.canvas.h} pixels`;
};

// ---------------------------------------------------------------- frameMs()

tests.frameMsPaused = async () => {
  const { clock } = ctx;
  const scene = ctx.scene;
  const lines = [];
  for (const k of [40, 700, 1500, 2400]) {
    const gap = world()[k + 1] - world()[k];
    const target = await show(k, 0.4 * gap);                         // between two frames: the clock is NOT on a frame stamp
    check(clock.t === target, `the clock is at ${clock.t}, not at ${target}`);
    check(scene.frameMs() === world()[k], `frame ${k} shows: frameMs() is ${scene.frameMs()}, the frame's stamp is ${world()[k]}`);
    check(scene.frameMs() !== clock.t, `frameMs() equals clock.t (${clock.t}) although the clock is ${(0.4 * gap).toFixed(2)} ms after the frame`);
    await sleep(120);
    check(scene.frameMs() === world()[k], "frameMs() changed although nothing moved");
    lines.push(`${k}: ${world()[k].toFixed(3)} vs clock ${clock.t.toFixed(3)}`);
  }
  return `paused on a frame, frameMs() is its stamp and not clock.t (frame: clock) ${lines.join("; ")}`;
};

tests.frameMsAfterSeek = async () => {
  const { clock } = ctx;
  const scene = ctx.scene;
  await show(100, 3);
  check(scene.frameMs() === world()[100], "setup: frame 100 should be showing");
  const far = world()[1800] + 5;
  clock.seek(far);
  // the clock is at the new time at once; the browser has not presented the new frame yet (that happens in a later task)
  const during = scene.frameMs();
  check(clock.t === far, "the clock should be at the new time at once");
  check(during === world()[100], `right after the seek the old frame is still showing: frameMs() should be ${world()[100]}, it is ${during}`);
  check(during !== clock.t, "frameMs() follows clock.t right after a seek");
  await until(() => shownFrame() === 1800, 10000, "frame 1800 to be presented");
  check(scene.frameMs() === world()[1800], `after the new frame is showing frameMs() is ${scene.frameMs()}, not ${world()[1800]}`);
  return `right after a seek frameMs() ${during.toFixed(3)} (old frame) while clock.t ${clock.t.toFixed(3)}; then ${scene.frameMs().toFixed(3)}`;
};

tests.frameMsFallback = async () => {
  // Until a frame has been presented (the 'emptied' event of the element resets this) the frame is looked up from the clock, as for the gaze point.
  const { clock } = ctx;
  const scene = ctx.scene;
  const video = scene.video;
  await show(200, 2);
  const far = world()[2000] + 6;
  video.dispatchEvent(new Event("emptied"));
  clock.seek(far);
  const fromClock = scene.frameMs();
  check(fromClock === world()[2000], `without a presented frame frameMs() is the clock's frame ${world()[2000]}, it is ${fromClock}`);
  await until(() => shownFrame() === 2000, 10000, "frame 2000 to be presented");
  check(scene.frameMs() === world()[2000], "after the frame is presented frameMs() is its stamp");
  return `no presented frame: ${fromClock.toFixed(3)} (the clock's frame); then the presented one`;
};

tests.frameMsStepping = async () => {
  const { clock } = ctx;
  const scene = ctx.scene;
  await show(500, 0);
  const lines = [];
  for (const n of [1, 1, 1, 1, -1, -1]) {
    const before = shownFrame();
    const idx = clock.stepFrame(n);
    check(idx === before + n, `stepFrame(${n}) went from frame ${before} to ${idx}`);
    const during = scene.frameMs();
    check(clock.t === world()[idx], `after stepFrame the clock is at ${clock.t}, not at the new frame's stamp ${world()[idx]}`);
    check(during === world()[before], `right after a step the old frame ${before} is still showing: frameMs() is ${during}, expected ${world()[before]}`);
    check(during !== clock.t, "frameMs() follows clock.t right after a step");
    await until(() => shownFrame() === idx, 10000, `frame ${idx} to be presented`);
    check(scene.frameMs() === world()[idx] && scene.frameMs() === clock.t, `once frame ${idx} shows, frameMs() ${scene.frameMs()} must be its stamp ${world()[idx]} (clock ${clock.t})`);
    lines.push(`${before}->${idx}`);
  }
  return `stepping ${lines.join(", ")}: right after a step frameMs() is the old frame's stamp, afterwards the new one`;
};

tests.frameMsPlaying = async () => {
  const { clock } = ctx;
  const scene = ctx.scene;
  const video = scene.video;
  await show(300, 1);
  const own = [];
  const mine = [];
  const inside = [];
  const loop = () => { if (!watching) return; video.requestVideoFrameCallback((now, md) => { own.push(world()[lastAtOrBefore(world(), md.mediaTime * 1000 + 0.5)]); loop(); }); };
  let watching = true;
  loop();
  const off = scene.onFrame((ms) => { mine.push(ms); inside.push(scene.frameMs()); });
  clock.setRate(1);
  await clock.play();
  await sleep(1000);
  clock.pause();
  await sleep(150);
  off();
  watching = false;
  check(own.length >= 10, `only ${own.length} frames were presented while playing`);
  check(Math.abs(own.length - mine.length) <= 1, `${mine.length} onFrame calls for ${own.length} presented frames`);
  const n = Math.min(own.length, mine.length);
  for (let i = 0; i < n; i++) check(mine[i] === own[i], `call ${i}: onFrame said ${mine[i]}, the presented frame's stamp is ${own[i]}`);
  check(inside.every((x, i) => x === mine[i]), "frameMs() read inside a call differs from the value handed to the call");
  for (let i = 1; i < mine.length; i++) check(mine[i] >= mine[i - 1], "the stamps went backwards while playing");
  return `${mine.length} onFrame calls for ${own.length} presented frames while playing, the same stamps in the same order`;
};

// ---------------------------------------------------------------- onFrame and off()

tests.onFrame = async () => {
  const scene = ctx.scene;
  const stamps = new Set(world());
  await show(300, 4);
  // 1. called after the frame is presented, with the stamp that frameMs() returns inside the call
  const calls = [];
  const off1 = scene.onFrame((ms) => calls.push({ ms, inside: scene.frameMs() }));
  await show(900, 4);
  await sleep(100);
  check(calls.length >= 1, "onFrame was not called after a seek");
  check(calls.every((c) => c.ms === c.inside && stamps.has(c.ms)), `a call carried ${JSON.stringify(calls.find((c) => c.ms !== c.inside || !stamps.has(c.ms)))}`);
  check(calls[calls.length - 1].ms === world()[900], `the last call carried ${calls[calls.length - 1].ms}, not frame 900's stamp ${world()[900]}`);
  // 2. off() ends it; calling it again is harmless
  off1();
  off1();
  const n = calls.length;
  await show(1400, 4);
  await sleep(150);
  check(calls.length === n, `${calls.length - n} calls after off()`);
  check(scene.frameMs() === world()[1400], "the picture did not move, so the missing calls prove nothing");
  // 3. two listeners are independent
  const a = [];
  const b = [];
  const offA = scene.onFrame((ms) => a.push(ms));
  const offB = scene.onFrame((ms) => b.push(ms));
  offA();
  await show(1700, 4);
  await sleep(100);
  check(a.length === 0, "a listener that was switched off was called");
  check(b.length >= 1 && b[b.length - 1] === world()[1700], "the other listener was not called with frame 1700");
  offB();
  // 4. off() from inside a call stops that listener and none of the others
  let c = 0;
  const others = [];
  const offC = scene.onFrame(() => { c++; offC(); });
  const offD = scene.onFrame((ms) => others.push(ms));
  await show(2000, 4);
  await show(2200, 4);
  await sleep(100);
  check(c === 1, `a listener that switched itself off was called ${c} times`);
  check(others.length >= 2, "a listener behind it was not called");
  offD();
  // 5. a listener that throws is reported, does not stop the others, and does not stop the overlay
  const errors = [];
  const onError = (e) => { errors.push(e.message); e.preventDefault(); };
  window.addEventListener("error", onError);
  const good = [];
  const offBad = scene.onFrame(() => { throw new Error("listener failed on purpose"); });
  const offGood = scene.onFrame((ms) => good.push(ms));
  try {
    await show(2300, 4);
    await sleep(100);
    check(errors.some((m) => m.includes("listener failed on purpose")), `the failure of a listener was not reported: ${JSON.stringify(errors)}`);
    check(good.length >= 1, "a listener behind the failing one was not called");
    await show(2400, 4);                                             // the chain of frame callbacks is still alive
    await sleep(100);
    check(good[good.length - 1] === world()[2400], "the frame callbacks stopped after a listener failed");
    const state = app.panels.video.state();
    const expected = nearestSorted(ctx.data.gaze.t_ms, world()[2400]);
    check(state.mode !== "hidden" && state.i === expected, `the gaze overlay no longer follows the picture: ${JSON.stringify(state)}, expected sample ${expected}`);
  } finally {
    offBad();
    offGood();
    window.removeEventListener("error", onError);
  }
  return "called with the showing frame's stamp after each presented frame; off() (also twice, also from inside a call) stops exactly that listener; a failing listener is reported and harms nothing";
};

// ---------------------------------------------------------------- onLayout (the driver changes the window between these calls)

let layoutWatch = null;
tests.layoutStart = () => {
  const scene = ctx.scene;
  const seen = [];
  const off = scene.onLayout((arg) => seen.push({ arg, now: scene.rect(), layer: layerGeometry(), dpr: window.devicePixelRatio }));
  // This file's own observer of the stage was made after the video part's, so in one delivery it runs right after it: by then the call for the new size
  // must have been made (not only in some later layout pass). It logs what it finds at every delivery.
  const stage = scene.stage;
  const sizeAtStart = [stage.clientWidth, stage.clientHeight];
  const deliveries = [];
  const ro = new ResizeObserver(() => deliveries.push({ size: [stage.clientWidth, stage.clientHeight], calls: seen.length, last: seen.length ? seen[seen.length - 1].arg : null, rect: scene.rect() }));
  ro.observe(stage);
  layoutWatch = { seen, off, ro, deliveries, sizeAtStart };
  return "listening";
};
tests.layoutReport = () => {
  check(layoutWatch, "layoutStart was not called");
  const { seen } = layoutWatch;
  const { deliveries, sizeAtStart } = layoutWatch;
  const changed = deliveries.filter((d) => d.size[0] !== sizeAtStart[0] || d.size[1] !== sizeAtStart[1]);
  return { count: seen.length, rect: ctx.scene.rect(), seen: seen.map((s) => ({ arg: s.arg, now: s.now, style: s.layer.style, dpr: s.dpr })), firstDelivery: changed.length ? changed[0] : null };
};
tests.layoutQuiet = () => {
  // asking for a layout when nothing changed tells nobody
  check(layoutWatch, "layoutStart was not called");
  const n = layoutWatch.seen.length;
  app.panels.video.resize();
  app.panels.video.resize();
  check(layoutWatch.seen.length === n, `${layoutWatch.seen.length - n} calls although the picture rectangle did not change`);
  return `resize() twice with an unchanged picture: no call`;
};
tests.layoutStop = () => {
  check(layoutWatch, "layoutStart was not called");
  layoutWatch.off();
  layoutWatch.off();
  layoutWatch.ro.disconnect();
  const count = layoutWatch.seen.length;
  layoutWatch = { seen: layoutWatch.seen, off: () => {} };
  return count;
};
tests.layoutCount = () => (layoutWatch ? layoutWatch.seen.length : -1);
// A new display scaling at the same size in CSS pixels sends no resize event to the page; the video part has to be asked to look again.
tests.callResize = () => { app.panels.video.resize(); return "asked"; };

// ---------------------------------------------------------------- destroy (the last check on this page)

tests.destroy = async () => {
  const { clock } = ctx;
  const old = ctx.scene;
  check(old, "ctx.scene is missing before destroy");
  const calls = [];
  const offF = old.onFrame((ms) => calls.push(["frame", ms]));
  const offL = old.onLayout((r) => calls.push(["layout", r]));
  const handle = app.panels.video;
  handle.destroy();
  check(!("scene" in ctx) && ctx.scene === undefined, "ctx.scene is still there after destroy()");
  check(!("sound" in ctx), "ctx.sound is still there after destroy()");
  check(old.rect() === null && old.frameMs() === null, `a scene object kept past destroy() answers ${JSON.stringify(old.rect())} / ${old.frameMs()} instead of null`);
  const late = old.onFrame(() => calls.push(["late", 0]));
  check(typeof late === "function", "onFrame after destroy() must still return an off() function");
  late();
  offF();
  offL();
  clock.seek(5000);
  clock.seek(9000);
  await sleep(200);
  check(calls.length === 0, `listeners were called after destroy(): ${JSON.stringify(calls)}`);
  // mounting again gives a new, working scene (a part that reads ctx.scene lazily sees it appear)
  const { mount } = await import("../js/video.js");
  const host = document.getElementById("panel-video");
  const again = mount(host, ctx);
  check(ctx.scene && ctx.scene !== old && ctx.scene.stage !== old.stage, "mounting the video part again did not make a new ctx.scene");
  check(ctx.scene.stage === host.querySelector(".video-stage") && ctx.scene.video === again.video, "the new ctx.scene does not belong to the new elements");
  check(ctx.scene.rect() !== null || !again.video.videoWidth, "the new ctx.scene has no rect()");
  again.destroy();
  check(!("scene" in ctx), "ctx.scene is still there after the second destroy()");
  return "destroy() deletes ctx.scene, old listeners and old scene objects fall silent (rect()/frameMs() give null), a new mount makes a new scene, its destroy() deletes it again";
};

window.__scene = { tests, ready: true, noVideo };
document.body.dataset.sceneReady = "1";
