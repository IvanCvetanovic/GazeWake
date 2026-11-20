// Cases for the drawing overlay of the areas of interest (gazewake/web/js/aoi_overlay.js) in a real browser, on the viewer of the MOCK session (the synthetic clip).
//
//   import { cases, createInputBridge } from "./aoi_overlay_cases.js";
//   const bridge = createInputBridge();                        // the page keeps it (window.__bridge) and the driver talks to it (see below)
//   await cases[i].run({ ctx, app, input: bridge.input });     // ctx = the viewer's ctx (app.ctx), app = what start() of js/main.js returned
//
// `cases` is a list of { name, run(env) }; run(env) resolves to a short sentence on success and throws an Error with the reason otherwise. Importing this file does nothing.
//
// REAL INPUT. A page cannot make a trusted mouse click, drag or key press, so the cases ask a driver that can (tools/cdp.py: Input.dispatchMouseEvent / dispatchKeyEvent).
// env.input is the page side of that, every call returns a promise that settles when the driver has finished the input:
//     input.click(x, y, count = 1)      a real click at page coordinates (CSS pixels); count 2 = a double click
//     input.move(x, y)  input.down(x, y)  input.up(x, y)      the pointer, the left button
//     input.drag(points, steps = 8)     press on the first point, `steps` moves along each leg, release on the last (points: [[x, y], ...])
//     input.key(key, { repeat })        a key press as event.key names it ("Enter", "Escape", "Backspace", "ArrowRight", " ")
//     input.hold(key, repeats = 3)      a key held down: one key-down, `repeats` auto-repeat key-downs, then the key-up
//     input.viewport(width, height, dpr)   the window size and the display scaling
// createInputBridge() is the page side of the protocol: the driver calls bridge.poll() (-> [{ id, type, ...arguments }], each request once), does what each asks (type is
// click | move | down | up | drag | key | hold | viewport; arguments are named as above, drag has points and steps) and answers with bridge.resolve(id, value) or bridge.reject(id, message).
//
// What the cases compare with comes from their own code, never from the code under test: the picture's place from the stage and the video size (a "contain" fit worked out
// here), the clicked positions in page pixels and the formula scene = (page - picture left) / picture width * width_px, frame time stamps from ctx.data.world, the shape at
// a time from the arithmetic written out in the case, and pixels of the overlay's own canvas. Only the overlay's canvas is ever read (never the picture of the video); this
// file is not guarded by the source guard of the program (tests/test_aoi.py), which scans js/aoi*.js.
import * as G from "../js/aoi_geometry.js";
import { createModel } from "../js/aoi_model.js";
import { createOverlay } from "../js/aoi_overlay.js";

export const cases = [];

// ---------------------------------------------------------------------------------------------------------------------------------
// the input bridge
// ---------------------------------------------------------------------------------------------------------------------------------
export function createInputBridge() {
  let seq = 0;
  const waiting = new Map();
  const outbox = [];
  const request = (cmd) => new Promise((resolve, reject) => {
    const id = ++seq;
    waiting.set(id, { resolve, reject });
    outbox.push({ id, ...cmd });
  });
  return {
    poll: () => outbox.splice(0),
    resolve: (id, value) => { const w = waiting.get(id); waiting.delete(id); if (w) w.resolve(value); },
    reject: (id, message) => { const w = waiting.get(id); waiting.delete(id); if (w) w.reject(new Error(String(message))); },
    input: {
      click: (x, y, count = 1) => request({ type: "click", x, y, count }),
      move: (x, y) => request({ type: "move", x, y }),
      down: (x, y) => request({ type: "down", x, y }),
      up: (x, y) => request({ type: "up", x, y }),
      drag: (points, steps = 8) => request({ type: "drag", points, steps }),
      key: (key, { repeat = false } = {}) => request({ type: "key", key, repeat }),
      hold: (key, repeats = 3) => request({ type: "hold", key, repeats }),
      viewport: (w, h, dpr) => request({ type: "viewport", w, h, dpr }),
    },
  };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// small tools
// ---------------------------------------------------------------------------------------------------------------------------------
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clone = (v) => JSON.parse(JSON.stringify(v));
const show = (v) => { try { return JSON.stringify(v); } catch (e) { return String(v); } };

function ok(cond, what) {
  if (!cond) throw new Error(what);
}
function eq(actual, expected, what = "") {
  if (show(actual) !== show(expected)) throw new Error(`${what ? `${what}: ` : ""}expected ${show(expected)}, got ${show(actual)}`);
}
function near(actual, expected, eps, what = "") {
  if (!(Math.abs(actual - expected) <= eps)) throw new Error(`${what ? `${what}: ` : ""}expected ${expected} (within ${eps}), got ${actual}`);
}
async function until(cond, ms, what) {
  const t0 = performance.now();
  while (!cond()) {
    if (performance.now() - t0 > ms) throw new Error(`timed out waiting for ${what}`);
    await sleep(15);
  }
}
const describe = (el) => (el ? `<${el.tagName.toLowerCase()}${el.className && typeof el.className === "string" ? `.${el.className.split(" ")[0]}` : ""}>` : "nothing");

// ---------------------------------------------------------------------------------------------------------------------------------
// the viewer: frames, the picture's place, waiting
// ---------------------------------------------------------------------------------------------------------------------------------
/** Pause and show frame k; resolves when the browser has PRESENTED it (the overlay's frame is then k). */
async function showFrame(ctx, k) {
  const w = ctx.data.world;
  ctx.clock.pause();
  ctx.clock.seek(k + 1 < w.length ? (w[k] + w[k + 1]) / 2 : w[k] + 10);
  await until(() => ctx.scene && ctx.scene.frameMs() === w[k], 10000, `the picture to show frame ${k}`);
  await sleep(30);
}

/** The picture inside the stage by this file's own "contain" fit, in PAGE coordinates (what the mouse uses). */
function picture(ctx) {
  const stage = ctx.scene.stage;
  const video = ctx.scene.video;
  const sb = stage.getBoundingClientRect();
  const sw = stage.clientWidth;
  const sh = stage.clientHeight;
  const s = Math.min(sw / video.videoWidth, sh / video.videoHeight);
  const w = video.videoWidth * s;
  const h = video.videoHeight * s;
  return { left: sb.left + stage.clientLeft + (sw - w) / 2, top: sb.top + stage.clientTop + (sh - h) / 2, w, h, stage: sb };
}
const sceneSize = (ctx) => [ctx.session.gaze.width_px, ctx.session.gaze.height_px];
/** A scene point -> the page pixel (a whole number) a person would click to hit it. */
function pageOf(ctx, sx, sy) {
  const p = picture(ctx);
  const [W, H] = sceneSize(ctx);
  return [Math.round(p.left + sx / W * p.w), Math.round(p.top + sy / H * p.h)];
}
/** The scene point under a page pixel, by the formula (page - picture left) / picture width * width_px. */
function sceneOf(ctx, px, py) {
  const p = picture(ctx);
  const [W, H] = sceneSize(ctx);
  return [(px - p.left) / p.w * W, (py - p.top) / p.h * H];
}

async function settle(ctx, quiet = 350) {
  let last = "";
  let since = performance.now();
  const end = since + 8000;
  while (performance.now() < end) {
    const r = ctx.scene && ctx.scene.rect();
    const now = `${window.innerWidth}|${window.innerHeight}|${window.devicePixelRatio}|${r ? `${r.x}|${r.y}|${r.w}|${r.h}` : "none"}`;
    if (now !== last) { last = now; since = performance.now(); } else if (performance.now() - since >= quiet) return;
    await sleep(40);
  }
  throw new Error("the window never settled");
}

const frameTime = (ctx, k) => G.roundMs(ctx.data.world[k]);
const wire = (ts) => ts.map((t) => G.roundMs(t));

// ---------------------------------------------------------------------------------------------------------------------------------
// a model against a fake server, and an overlay on the real viewer
// ---------------------------------------------------------------------------------------------------------------------------------
const kf = (t, points, gap = false) => ({ t_ms: G.roundMs(t), gap_after: gap, points: points.map((p) => [p[0], p[1]]) });
const square = (x0, y0, x1, y1) => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
const shift = (pts, dx, dy = 0) => pts.map((p) => [p[0] + dx, p[1] + dy]);

function makeServer(scenePx, areas) {
  const server = { revision: 0, areas: clone(areas), puts: [] };
  const answer = () => ({ version: 1, revision: server.revision, scene_px: scenePx, areas: clone(server.areas), limits: { areas: 30, points_min: 3, points_max: 24, bytes: 900000, label_chars: 60 }, notes: [] });
  server.getJson = async () => answer();
  server.putJson = async (path, body) => {
    server.puts.push(clone(body));
    server.areas = clone(body.areas);
    server.revision += 1;
    return answer();
  };
  return server;
}

async function makeRig(env, { areas = [], visible = true, select = null } = {}) {
  const { ctx } = env;
  const [W, H] = sceneSize(ctx);
  const server = makeServer([W, H], areas);
  const model = createModel({ getJson: server.getJson, putJson: server.putJson, rid: "00112233445566ff" });
  ok(await model.load(), "the fake server's areas did not load");
  const overlay = createOverlay({ ctx, model });
  const states = [];
  overlay.onState((s) => states.push(s));
  if (visible) overlay.setVisible(true);
  if (select) model.select(select);
  return { env, ctx, W, H, server, model, overlay, states };
}

/** A new video part in the viewer (after a case took it away): ctx.scene is there again and the video is loaded. */
async function remountVideo(env) {
  const { ctx, app } = env;
  const { mount } = await import("../js/video.js");
  app.panels.video = mount(document.getElementById("panel-video"), ctx);
  await until(() => ctx.scene && ctx.scene.rect() && ctx.scene.video.readyState >= 2, 10000, "the new video part to show a picture");
}

/** Runs a case with a viewer restored afterwards: paused, no popup, the annotation selection cleared, the window as it was, every rig destroyed. */
function add(name, body) {
  cases.push({
    name,
    async run(env) {
      const made = [];
      const start = { w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio };
      const store = env.app.panels.lanes && env.app.panels.lanes.annotations && env.app.panels.lanes.annotations.store;
      const notes = new Set(store && store.loaded ? store.items().map((n) => n.id) : []);
      const drawerWasOpen = !!(env.ctx.analysis && env.ctx.analysis.isOpen);
      const rig = async (o) => { const r = await makeRig(env, o); made.push(r); return r; };
      try {
        return await body(env, rig);
      } finally {
        for (const r of made) { try { r.overlay.destroy(); r.model.destroy(); } catch (e) { /* the case already failed or destroyed it */ } }
        if (env.ctx.clock) env.ctx.clock.pause();
        for (const p of document.querySelectorAll(".gw-pop")) p.remove();
        if (store && store.loaded) {                                  // the page may be used for the next case: no annotation of this case is left, nothing is selected
          for (const n of store.items()) if (!notes.has(n.id)) store.remove(n.id);
          if (store.selectedId) store.select(null);
        }
        if (env.ctx.analysis && env.ctx.analysis.isOpen !== drawerWasOpen) { if (drawerWasOpen) env.ctx.analysis.open(); else env.ctx.analysis.close(); }
        if (!env.ctx.scene) await remountVideo(env);                  // a case that took the video part away and failed before it put it back
        if (window.innerWidth !== start.w || window.innerHeight !== start.h || window.devicePixelRatio !== start.dpr) {
          await env.input.viewport(start.w, start.h, start.dpr);
          await sleep(300);
        }
      }
    },
  });
}

const layer = (rig) => {
  const c = rig.overlay.canvas;
  ok(c, "the overlay has no canvas yet");
  return c;
};

/** The element a real click at (x, y) would reach must be the overlay's canvas (armed) -- the browser's own hit test. */
function mustHit(rig, x, y, what = "") {
  const el = document.elementFromPoint(x, y);
  ok(el === layer(rig), `${what ? `${what}: ` : ""}at (${x}, ${y}) a click reaches ${describe(el)}, not the area layer`);
}

/** A pixel of the overlay canvas at a scene point: [r, g, b, a]. */
function pixel(rig, sx, sy, dxCss = 0, dyCss = 0) {
  const c = layer(rig);
  const k = c.width / parseFloat(c.style.width);
  const x = Math.round(sx / rig.W * c.width + dxCss * k);
  const y = Math.round(sy / rig.H * c.height + dyCss * k);
  const d = c.getContext("2d").getImageData(x, y, 1, 1).data;
  return [d[0], d[1], d[2], d[3]];
}
const closeTo = (px, rgb, tol) => rgb.every((v, i) => Math.abs(px[i] - v) <= tol);
const ORANGE = [251, 191, 36];                                  // PALETTE[0].dark, the colour of the first area

/** Draws with real clicks on the scene points; leaves the overlay drawing. */
async function clickCorners(rig, points) {
  for (const [sx, sy] of points) {
    const [x, y] = pageOf(rig.ctx, sx, sy);
    mustHit(rig, x, y, "corner click");
    await rig.env.input.click(x, y);
  }
}

const notPlaying = (ctx) => !ctx.clock.playing && ctx.scene.video.paused;

/** A real click on the scrub bar at `fraction` of its width: the video goes to another frame and the focus leaves whatever had it. */
async function scrubClick(env, fraction) {
  const b = document.querySelector(".scrub").getBoundingClientRect();
  await env.input.click(b.left + b.width * fraction, b.top + b.height / 2);
}

/** A point just outside the picture and inside the stage (a black bar beside or above it), or null when the picture fills the stage on every side. */
function barPoint(ctx, gap = 8) {
  const p = picture(ctx);
  const s = p.stage;
  const room = gap + 6;
  if (p.left - s.left > room) return { side: "left", x: Math.round(p.left - gap), y: Math.round(p.top + p.h / 2) };
  if (s.right - (p.left + p.w) > room) return { side: "right", x: Math.round(p.left + p.w + gap), y: Math.round(p.top + p.h / 2) };
  if (p.top - s.top > room) return { side: "above", x: Math.round(p.left + p.w / 2), y: Math.round(p.top - gap) };
  if (s.bottom - (p.top + p.h) > room) return { side: "below", x: Math.round(p.left + p.w / 2), y: Math.round(p.top + p.h + gap) };
  return null;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// drawing: real clicks, the picture's place, the display scaling
// ---------------------------------------------------------------------------------------------------------------------------------
const WINDOWS = [
  ["1093 x 614 at 100 %", 1093, 614, 1],
  ["1093 x 614 at 150 %", 1093, 614, 1.5],
  ["1093 x 614 at 200 %", 1093, 614, 2],
  ["1500 x 1100 at 125 % (bars above and below)", 1500, 1100, 1.25],
  ["1366 x 768 at 150 %", 1366, 768, 1.5],
];

add("real clicks draw a polygon; the saved corners equal the formula (page - picture left) / picture width * width_px; outline pixels are where they belong, at display scaling 1, 1.5 and 2 and with bars", async (env, rig) => {
  const { ctx, input } = env;
  const lines = [];
  for (const [label, w, h, dpr] of WINDOWS) {
    await input.viewport(w, h, dpr);
    await settle(ctx);
    await showFrame(ctx, 30);
    const r = await rig();
    const target = [[100, 100], [300, 100], [300, 250], [100, 250]];
    const began = r.overlay.beginNewArea();
    ok(began.ok, `New area: ${began.message}`);
    ok(r.overlay.state().mode === "drawing" && r.overlay.armed, "after New area the overlay is drawing and armed");
    const c = layer(r);
    ok(!c.hidden && c.style.pointerEvents === "auto", "the armed canvas is shown and takes the pointer");
    // the canvas sits where the gaze layer sits, with the pixel grid of this display scaling
    const gaze = document.querySelector(".gaze-layer");
    for (const k of ["left", "top", "width", "height"]) eq(c.style[k], gaze.style[k], `canvas ${k} against the gaze layer`);
    eq([c.width, c.height], [Math.max(1, Math.round(parseFloat(c.style.width) * dpr)), Math.max(1, Math.round(parseFloat(c.style.height) * dpr))], "canvas pixel size = round(CSS size * display scaling)");
    ok(document.activeElement === c, "New area gives the canvas the keyboard focus");
    const clicks = target.map(([sx, sy]) => pageOf(ctx, sx, sy));
    for (const [x, y] of clicks) { mustHit(r, x, y, label); await input.click(x, y); }
    eq(r.overlay.state().cornersDrawn, 4, "corners drawn");
    ok(notPlaying(ctx), "clicks on the armed canvas must not play the video");
    await input.key("Enter");
    const st = r.overlay.state();
    eq(st.mode, "editing", `${label}: after Enter`);
    eq(r.model.areas.length, 1, "one area after Enter");
    await r.model.flush();
    const saved = r.server.areas[0];
    eq(saved.keyframes.length, 1, "one keyframe");
    eq(saved.keyframes[0].t_ms, frameTime(ctx, 30), "the first keyframe is at the showing frame's stamp");
    clicks.forEach(([x, y], i) => {
      const [ex, ey] = sceneOf(ctx, x, y);
      near(saved.keyframes[0].points[i][0], ex, 0.06, `${label}: corner ${i + 1} x`);
      near(saved.keyframes[0].points[i][1], ey, 0.06, `${label}: corner ${i + 1} y`);
    });
    // pixels: the middle of the top edge is the line's colour, the inside is the faint fill, the outside is clear, a corner has its white ring
    const [ex0, ey0] = [saved.keyframes[0].points[0][0], saved.keyframes[0].points[0][1]];
    const [ex1] = [saved.keyframes[0].points[1][0]];
    const mid = pixel(r, (ex0 + ex1) / 2, ey0);
    ok(closeTo(mid, ORANGE, 14) && mid[3] > 235, `${label}: the middle of the top edge is the outline colour, got ${show(mid)}`);
    const inside = pixel(r, 200, 175);
    ok(inside[3] >= 30 && inside[3] <= 55 && closeTo(inside, ORANGE, 25), `${label}: inside the shape a faint fill of the same colour, got ${show(inside)}`);
    eq(pixel(r, 40, 40)[3], 0, `${label}: outside the shape nothing is drawn`);
    const ring = pixel(r, ex0, ey0, 5, 0);
    ok(closeTo(ring, [255, 255, 255], 8) && ring[3] > 235, `${label}: the corner handle has a white ring, got ${show(ring)}`);
    lines.push(`${label}: canvas ${c.width}x${c.height}`);
    r.overlay.destroy();
  }
  return lines.join("; ");
});

add("clicks on the armed canvas and a double click do not play or pause the video; a click on the idle picture does; the double click is one corner", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 40);
  const r = await rig();
  ok(notPlaying(ctx), "the video should be paused");
  const [x0, y0] = pageOf(ctx, 320, 240);
  // idle: nothing takes the pointer, a click plays
  eq(layer(r).style.pointerEvents, "none", "idle canvas takes no pointer");
  ok(document.elementFromPoint(x0, y0) !== layer(r), "idle: the click reaches the picture, not the layer");
  await input.click(x0, y0);
  await until(() => ctx.clock.playing, 3000, "a click on the idle picture to play the video");
  ctx.clock.pause();
  await until(() => ctx.scene.video.paused, 3000, "the video to pause");
  // armed: a click only draws (and New area stops a video that is playing: the shape is drawn on one picture)
  ctx.clock.play();
  await until(() => ctx.clock.playing, 3000, "the video to play");
  r.overlay.beginNewArea();
  await until(() => !ctx.clock.playing && ctx.scene.video.paused, 3000, "New area to stop the video");
  const heard = [];
  const spy = (e) => heard.push(e.type);
  const spied = ["pointerdown", "mousedown", "click", "dblclick"];
  for (const type of spied) ctx.scene.stage.addEventListener(type, spy);
  mustHit(r, x0, y0, "armed");
  await input.click(x0, y0);
  await sleep(250);
  ok(notPlaying(ctx), "a click on the armed canvas toggled play");
  eq(r.overlay.state().cornersDrawn, 1, "one corner after one click");
  // a double click: the stage must not hear it and it makes ONE corner
  const [x1, y1] = pageOf(ctx, 420, 240);
  await input.click(x1, y1, 2);
  await sleep(250);
  for (const type of spied) ctx.scene.stage.removeEventListener(type, spy);
  eq(heard, [], "the stage heard the pointer, a click or a double click on the armed canvas");
  ok(notPlaying(ctx), "a double click on the armed canvas toggled play");
  eq(r.overlay.state().cornersDrawn, 2, "a double click makes one corner, not two");
  // stops being armed: the click plays again
  r.overlay.cancel();
  eq(layer(r).style.pointerEvents, "none", "after Cancel the canvas takes no pointer");
  await input.click(x0, y0);
  await until(() => ctx.clock.playing, 3000, "play after the overlay was disarmed");
  ctx.clock.pause();
  return "armed: 1 click and 1 double click did not toggle play and the stage heard nothing; idle: a click plays";
});

add("a press on the armed canvas that is released outside it (over the bar) does not play the video, while drawing too; the corner is where the press was", async (env, rig) => {
  const { ctx, input } = env;
  await input.viewport(1500, 1100, 1);
  await settle(ctx);
  await showFrame(ctx, 40);
  const r = await rig();
  const pic = picture(ctx);
  ok(pic.top - pic.stage.top > 30, "this window leaves a bar above the picture");
  r.overlay.beginNewArea();
  const press = pageOf(ctx, 200, 120);
  const bar = [press[0], Math.round(pic.top - 15)];
  mustHit(r, press[0], press[1], "press");
  await input.drag([press, bar], 6);
  await sleep(250);
  ok(notPlaying(ctx), "a press on the canvas released over the bar played the video");
  eq(r.overlay.state().cornersDrawn, 1, "the press made one corner");
  await clickCorners(r, [[400, 120], [300, 300]]);
  ok(r.overlay.finish().ok, "finish");
  await r.model.flush();
  const [ex, ey] = sceneOf(ctx, press[0], press[1]);
  const first = r.server.areas[0].keyframes[0].points[0];
  near(first[0], ex, 0.06, "the first corner is where the press was (x)");
  near(first[1], ey, 0.06, "the first corner is where the press was (y)");
  return "a drag from the picture to the bar made a corner at the press and did not toggle play";
});

add("a click or double click in a black bar beside or above the picture does not play the video while an area is drawn or edited, and says why; the same click on the idle stage plays", async (env, rig) => {
  const { ctx, input } = env;
  const lines = [];
  for (const [label, w, h, dpr] of [["1500 x 1100 at 100 %", 1500, 1100, 1], ["1093 x 614 at 125 %", 1093, 614, 1.25]]) {
    await input.viewport(w, h, dpr);
    await settle(ctx);
    await showFrame(ctx, 20);
    const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }] });
    const bar = barPoint(ctx);
    if (!bar) { lines.push(`${label}: the picture fills the stage`); r.overlay.destroy(); continue; }
    const el = document.elementFromPoint(bar.x, bar.y);
    ok(el && el !== layer(r) && ctx.scene.stage.contains(el), `${label}: the point (${bar.x}, ${bar.y}) lies on the stage beside the picture, got ${describe(el)}`);
    // the control: nothing armed, the click plays (so that the checks below can fail)
    await input.click(bar.x, bar.y);
    await until(() => ctx.clock.playing, 3000, `${label}: a click in the bar on the idle stage to play the video`);
    ctx.clock.pause();
    await until(() => ctx.scene.video.paused, 3000, "the video to pause");
    await showFrame(ctx, 20);
    // drawing
    r.overlay.beginNewArea();
    await clickCorners(r, [[100, 100], [300, 100]]);
    await input.click(bar.x, bar.y);
    await sleep(250);
    ok(notPlaying(ctx), `${label}: a click in the bar (${bar.side}) played the video while an area was being drawn`);
    eq(r.overlay.state().cornersDrawn, 2, `${label}: a click in the bar made a corner`);
    ok(/beside the picture/.test(r.overlay.state().message), `${label}: the sentence for a click beside the picture: ${r.overlay.state().message}`);
    await input.click(bar.x, bar.y, 2);
    await sleep(250);
    ok(notPlaying(ctx), `${label}: a double click in the bar played the video while an area was being drawn`);
    eq(r.overlay.state().cornersDrawn, 2, `${label}: a double click in the bar made a corner`);
    r.overlay.cancel();
    // editing
    r.model.select("area0001");
    ok(r.overlay.armed, `${label}: the area is being edited`);
    await input.click(bar.x, bar.y);
    await sleep(250);
    ok(notPlaying(ctx), `${label}: a click in the bar (${bar.side}) played the video while an area was being edited`);
    eq([r.overlay.state().mode, r.model.selectedId], ["editing", "area0001"], `${label}: the click in the bar ended the editing`);
    // and with nothing armed again
    r.overlay.cancel();
    eq(r.overlay.armed, false, `${label}: disarmed`);
    await input.click(bar.x, bar.y);
    await until(() => ctx.clock.playing, 3000, `${label}: a click in the bar to play again once nothing is armed`);
    ctx.clock.pause();
    r.overlay.destroy();
    lines.push(`${label}: ${bar.side} bar`);
  }
  ok(lines.some((l) => !/fills/.test(l)), "no window had a bar to click in");
  return lines.join("; ");
});

add("the video moves on while an area is drawn (Space): later corners are refused with a sentence, and Finish keeps the picture of the first corner", async (env, rig) => {
  const { ctx, input } = env;
  const w = ctx.data.world;
  await showFrame(ctx, 20);
  const r = await rig();
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [300, 100]]);
  await input.key(" ");                                               // Space plays: main.js, the canvas has the focus and does not take this key
  await until(() => ctx.clock.playing, 3000, "Space to play");
  await sleep(500);
  await input.key(" ");
  await until(() => !ctx.clock.playing && ctx.scene.video.paused, 3000, "Space to pause");
  await sleep(200);
  ok(ctx.scene.frameMs() !== w[20], "premise: the video has moved on");
  const [x, y] = pageOf(ctx, 200, 250);
  await input.click(x, y);
  eq(r.overlay.state().cornersDrawn, 2, "a third corner on another picture was taken");
  ok(/moved on/.test(r.overlay.state().message), `the sentence: ${r.overlay.state().message}`);
  await showFrame(ctx, 20);
  await clickCorners(r, [[200, 250]]);
  eq(r.overlay.state().cornersDrawn, 3, "the corner on the first picture is taken");
  ok(!/moved on/.test(r.overlay.state().message), "the sentence goes when the picture is the first one again");
  await showFrame(ctx, 45);                                           // away again, then Finish
  const fin = r.overlay.finish();
  ok(fin.ok, `finish: ${fin.message}`);
  await r.model.flush();
  eq(r.server.areas[0].keyframes.map((k) => k.t_ms), [frameTime(ctx, 20)], "the first keyframe is at the frame of the first corner");
  ok(/first corner/.test(fin.message), `the sentence says so: ${fin.message}`);
  return "a corner on another frame was refused; Finish from frame 45 kept frame 20";
});

// ---------------------------------------------------------------------------------------------------------------------------------
// keys
// ---------------------------------------------------------------------------------------------------------------------------------
add("Enter finishes the polygon without opening the annotation editor although an annotation is selected; Escape and Backspace stay with the overlay while it is armed", async (env, rig) => {
  const { ctx, input } = env;
  const store = env.app.panels.lanes.annotations.store;
  await until(() => store.loaded, 5000, "the annotations to load");
  await showFrame(ctx, 30);
  const note = store.add({ t0_ms: ctx.data.world[30], t1_ms: null, label: "Sun" });
  ok(note && store.selectedId === note.id, "the annotation is selected");
  const r = await rig();
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [300, 100], [200, 250]]);
  ok(document.activeElement === layer(r), "the canvas has the focus");
  await input.key("Enter");
  await sleep(150);
  eq(document.querySelectorAll(".gw-pop").length, 0, "the annotation editor opened on Enter");
  eq(r.model.areas.length, 1, "Enter finished the polygon");
  eq(store.selectedId, note.id, "the annotation stayed selected");
  await input.key("Enter");                                           // editing now: Enter belongs to the armed canvas, not to the annotation editor
  await sleep(150);
  eq(document.querySelectorAll(".gw-pop").length, 0, "the annotation editor opened on Enter while an area was being edited");
  // Escape: ends a drawing but does not clear the annotation selection or close anything
  r.overlay.beginNewArea();
  await clickCorners(r, [[400, 100], [500, 100]]);
  await input.key("Backspace");
  eq(r.overlay.state().cornersDrawn, 1, "Backspace removed the last corner");
  await input.key("Escape");
  eq(r.overlay.state().mode, "editing", "Escape ended the drawing (the first area is still selected)");
  eq(r.model.areas.length, 1, "Escape drew nothing");
  eq(store.selectedId, note.id, "Escape must not reach the annotations while the overlay is armed");
  // Escape in editing ends the editing; the canvas is disarmed and a further Escape belongs to the page (the annotation is deselected)
  await input.key("Escape");
  eq(r.overlay.state().mode, "idle", "Escape ended the editing");
  eq(store.selectedId, note.id, "that Escape was the overlay's too");
  await input.key("Escape");
  await sleep(80);
  eq(store.selectedId, null, "an Escape with nothing armed goes on to the page and clears the annotation");
  // Enter with nothing armed still opens the editor of a selected annotation (the overlay swallows nothing when idle, even if its canvas holds the focus)
  store.select(note.id);
  layer(r).focus();
  eq(r.overlay.state().mode, "idle", "idle");
  await input.key("Enter");
  await sleep(150);
  eq(document.querySelectorAll(".gw-pop").length, 1, "an idle overlay must leave Enter to the annotations");
  return "Enter finished the polygon, the editor stayed closed; Escape/Backspace were the overlay's; idle, Enter and Escape reach the annotations again";
});

add("Backspace counts only on the focused armed canvas; a text box keeps its Enter, Escape and Backspace while an area is drawn; Space and the arrows still play and step; a held Enter finishes once", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 50);
  const r = await rig();
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [300, 100], [300, 250], [100, 250]]);
  layer(r).blur();
  await input.key("Backspace");
  eq(r.overlay.state().cornersDrawn, 4, "Backspace while the canvas had no focus removed a corner");
  // a control that uses a key keeps it, also while an area is drawn: a text box has Enter, Escape and Backspace for itself
  const box = document.createElement("input");
  box.type = "text";
  box.value = "ab";
  document.body.append(box);
  box.focus();
  try {
    await input.key("Enter");
    await input.key("Escape");
    await input.key("Backspace");
    eq(box.value, "a", "the text box did not get its Backspace");
  } finally {
    box.remove();
  }
  eq([r.overlay.state().mode, r.overlay.state().cornersDrawn, r.model.areas.length], ["drawing", 4, 0], "a text box keeps Enter, Escape and Backspace: the drawing was touched");
  layer(r).focus();
  const before = ctx.clock.t;
  await input.key("ArrowRight");                                   // main.js: one frame forward, even while the canvas has the focus
  await until(() => ctx.clock.t > before, 3000, "ArrowRight to step the video");
  eq(r.overlay.state().cornersDrawn, 4, "stepping a frame must not touch the corners");
  await input.key(" ");
  await until(() => ctx.clock.playing, 3000, "Space to play");
  await input.key(" ");
  await until(() => !ctx.clock.playing, 3000, "Space to pause");
  await showFrame(ctx, 50);
  layer(r).focus();
  await input.key("Enter", { repeat: true });
  eq(r.model.areas.length, 0, "an auto-repeated Enter must not finish");
  await input.key("Enter");
  eq(r.model.areas.length, 1, "Enter finishes");
  await input.key("Enter");
  eq(r.model.areas.length, 1, "a second Enter in editing mode makes nothing");
  return "Backspace without focus did nothing, a text box kept its keys; arrows and Space still drive the video; Enter once = one area";
});

add("Enter, Escape and Backspace are taken completely while the canvas is armed (default prevented, not heard by the document); other keys are left alone", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 30);
  const r = await rig();
  r.overlay.beginNewArea();
  const c = layer(r);
  const onCanvas = [];
  const onDocument = [];
  c.addEventListener("keydown", (e) => onCanvas.push([e.key, e.defaultPrevented]));       // (after the overlay's own listener on the same element)
  const spy = (e) => onDocument.push(e.key);
  document.addEventListener("keydown", spy);
  try {
    await clickCorners(r, [[100, 100], [300, 100], [200, 250]]);
    await input.key("ArrowRight");                                  // not the overlay's: the video steps (to frame 31) and the document hears it
    await until(() => ctx.scene.frameMs() === ctx.data.world[31], 10000, "the picture to step to frame 31");
    await input.key("Backspace");                                    // 2 corners left
    await input.key("Enter");                                        // refused (2 corners), still the overlay's
    eq(r.overlay.state().cornersDrawn, 2, "after Backspace and a refused Enter");
    const [px, py] = pageOf(ctx, 200, 250);                          // a corner on the picture of frame 31, the first two lie on frame 30's: refused with a sentence
    await input.click(px, py);
    eq(r.overlay.state().cornersDrawn, 2, "a corner clicked on another picture than the first corner's");
    ok(/moved on/.test(r.overlay.state().message) && /Cancel drawing/.test(r.overlay.state().message), `the sentence for a corner on another picture: ${r.overlay.state().message}`);
    await input.key("ArrowLeft");                                   // back to frame 30
    await until(() => ctx.scene.frameMs() === ctx.data.world[30], 10000, "the picture to step back to frame 30");
    await clickCorners(r, [[200, 250]]);
    await input.key("Enter");                                        // finishes
    await input.key("Enter");                                        // editing: nothing to do, still the overlay's
    await input.key("Escape");                                       // ends the editing
  } finally {
    document.removeEventListener("keydown", spy);
  }
  eq(onCanvas, [["ArrowRight", false], ["Backspace", true], ["Enter", true], ["ArrowLeft", false], ["Enter", true], ["Enter", true], ["Escape", true]], "the canvas saw these keys, with default prevented for the three");
  eq(onDocument, ["ArrowRight", "ArrowLeft"], "the document heard only the keys that are not the overlay's");
  eq(r.model.areas.length, 1, "one area was made");
  return "Backspace, Enter, Enter, Enter, Escape: default prevented and not heard on the document; ArrowRight and ArrowLeft were; a corner on another frame was refused";
});

add("a click on the scrub bar while an area is drawn takes the focus off the canvas, yet Enter still finishes the area (the editor of the selected annotation stays shut) and Escape still cancels it; the first keyframe belongs to the first corner's picture", async (env, rig) => {
  const { ctx, input } = env;
  const store = env.app.panels.lanes.annotations.store;
  await until(() => store.loaded, 5000, "the annotations to load");
  await showFrame(ctx, 30);
  const note = store.add({ t0_ms: ctx.data.world[30], t1_ms: null, label: "Sun" });
  ok(note && store.selectedId === note.id, "the annotation is selected");
  const r = await rig();
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [300, 100], [200, 250]]);
  await scrubClick(env, 0.8);                                         // a real click: the clock jumps, the picture follows, the focus leaves the canvas
  await until(() => ctx.scene.frameMs() !== ctx.data.world[30], 10000, "the picture to move on");
  ok(document.activeElement !== layer(r), `premise: the focus has left the canvas (it is on ${describe(document.activeElement)})`);
  eq([r.overlay.state().mode, r.overlay.armed], ["drawing", true], "premise: still drawing, still armed");
  await input.key("Backspace");
  eq(r.overlay.state().cornersDrawn, 3, "Backspace needs the focused canvas: it removed a corner although the focus was elsewhere");
  await input.key("Enter");
  await sleep(150);
  eq(document.querySelectorAll(".gw-pop").length, 0, "the annotation editor opened on Enter");
  eq(r.model.areas.length, 1, "Enter finished the polygon although the focus was not on the canvas");
  eq(store.selectedId, note.id, "the annotation stayed selected");
  await r.model.flush();
  eq(r.server.areas[0].keyframes.map((k) => k.t_ms), [frameTime(ctx, 30)], "the first keyframe belongs to the picture where the corners were clicked, not to the one that shows now");
  ok(/where you clicked the first corner/.test(r.overlay.state().message), `the sentence says where the keyframe is: ${r.overlay.state().message}`);
  // Escape: cancels the next drawing, and neither the annotation selection nor anything else hears it
  r.model.select(null);
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100]]);
  const before = ctx.scene.frameMs();
  await scrubClick(env, 0.3);
  await until(() => ctx.scene.frameMs() !== before, 10000, "the picture to move on again");
  await input.key("Escape");
  eq(r.overlay.state().mode, "idle", "Escape cancelled the drawing although the focus was not on the canvas");
  eq(store.selectedId, note.id, "that Escape must not clear the selected annotation");
  eq(r.model.areas.length, 1, "Escape drew nothing");
  // a held Escape: the first press cancels the drawing and disarms the canvas, its auto-repeats must not go on to the page
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100]]);
  await input.hold("Escape", 4);
  await sleep(100);
  eq(r.overlay.state().mode, "idle", "the held Escape cancelled the drawing");
  eq(store.selectedId, note.id, "the auto-repeats of a held Escape reached the annotations");
  await input.key("Escape");                                          // nothing is armed now: this Escape is the page's
  await sleep(80);
  eq(store.selectedId, null, "an Escape with nothing armed clears the annotation");
  return "after a click on the scrub bar: Backspace did nothing, Enter finished at the first corner's frame (no editor), Escape cancelled (annotation kept), a held Escape did one thing";
});

add("a held Escape does one thing: the first press cancels the drawing, its auto-repeats do not also end the editing of the selected area", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 50);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100]]);
  await input.key("Escape");
  eq([r.overlay.state().mode, r.model.selectedId], ["editing", "area0001"], "the first Escape cancels the drawing and leaves the area selected");
  await input.key("Escape", { repeat: true });
  await input.key("Escape", { repeat: true });
  eq([r.overlay.state().mode, r.model.selectedId], ["editing", "area0001"], "an auto-repeated Escape ended the editing as well");
  await input.key("Escape");
  eq([r.overlay.state().mode, r.model.selectedId], ["idle", null], "a new Escape ends the editing");
  return "Escape, Escape (repeat) x2, Escape: drawing cancelled, still editing, editing ended";
});

// ---------------------------------------------------------------------------------------------------------------------------------
// time: keyframes are made at the SHOWING frame
// ---------------------------------------------------------------------------------------------------------------------------------
const TWO = (ctx) => [kf(ctx.data.world[20], square(100, 100, 300, 250)), kf(ctx.data.world[80], shift(square(100, 100, 300, 250), 120))];

add("a keyframe is made at the stamp of the frame that is showing, not at the clock's time", async (env, rig) => {
  const { ctx } = env;
  await showFrame(ctx, 40);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  // the clock moves to frame 55 at once, the picture does not (it needs a moment): the overlay must use the picture's frame
  ctx.clock.seek(ctx.data.world[55] + 3);
  ok(ctx.scene.frameMs() === ctx.data.world[40], "the picture is still showing frame 40 right after the seek");
  const a = r.overlay.actions.addKeyframeHere();
  ok(a.ok, `addKeyframeHere: ${a.message}`);
  eq(r.model.selected.keyframes.map((k) => k.t_ms), wire([ctx.data.world[20], ctx.data.world[40], ctx.data.world[80]]), "keyframe times");
  // and the shape at the new keyframe is the shape that was on screen: the straight-line mix of the two keyframes at that time
  const f = (ctx.data.world[40] - ctx.data.world[20]) / (ctx.data.world[80] - ctx.data.world[20]);
  const mid = r.model.selected.keyframes[1].points;
  near(mid[0][0], G.roundPx(100 + 120 * f), 0.051, "interpolated corner 1 x");
  near(mid[2][0], G.roundPx(300 + 120 * f), 0.051, "interpolated corner 3 x");
  return `keyframe at ${ctx.data.world[40]} ms (frame 40), not at frame 55`;
});

add("dragging a corner with the real mouse makes a keyframe at the showing frame; the other corners keep the shape on screen; undo takes it back", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 50);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  const w = ctx.data.world;
  const f = (w[50] - w[20]) / (w[80] - w[20]);
  const shown = square(100, 100, 300, 250).map(([x, y]) => [x + 120 * f, y]);          // the shape on screen at frame 50 (this case's own arithmetic)
  eq(r.overlay.state().present, true, "the area is in view at frame 50");
  eq(r.overlay.state().hasKeyframeHere, false, "no keyframe at frame 50 yet");
  const from = pageOf(ctx, shown[2][0], shown[2][1]);
  const to = pageOf(ctx, 380, 320);
  mustHit(r, from[0], from[1], "grab");
  await input.drag([from, to], 8);
  await r.model.flush();
  const kfs = r.server.areas[0].keyframes;
  eq(kfs.map((k) => k.t_ms), wire([w[20], w[50], w[80]]), "keyframe times after the drag");
  const [ex, ey] = sceneOf(ctx, to[0], to[1]);
  near(kfs[1].points[2][0], ex, 0.06, "dragged corner x");
  near(kfs[1].points[2][1], ey, 0.06, "dragged corner y");
  for (const i of [0, 1, 3]) {
    near(kfs[1].points[i][0], shown[i][0], 0.051, `corner ${i + 1} x keeps the shape on screen`);
    near(kfs[1].points[i][1], shown[i][1], 0.051, `corner ${i + 1} y keeps the shape on screen`);
  }
  eq(kfs[0].points, square(100, 100, 300, 250), "the first keyframe is untouched");
  eq(r.overlay.state().hasKeyframeHere, true, "now there is a keyframe here");
  ok(notPlaying(ctx), "a drag on the armed canvas must not play the video");
  r.model.undo();
  eq(r.model.selected.keyframes.length, 2, "undo takes the new keyframe back");
  return `keyframe at frame 50 (${w[50]} ms), corner at (${ex.toFixed(1)}, ${ey.toFixed(1)}), the others as on screen`;
});

add("a corner is grabbed within 10 px of its centre and not from 25 px away (real drags)", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 50);
  const w = ctx.data.world;
  const f = (w[50] - w[20]) / (w[80] - w[20]);
  const shown = square(100, 100, 300, 250).map(([x, y]) => [x + 120 * f, y]);
  const corner = pageOf(ctx, shown[2][0], shown[2][1]);
  const keyframes = (r) => r.model.selected.keyframes.length;
  // 7 px away from the centre of the corner: inside the 10 px a corner can be grabbed from, the drag moves it and makes a keyframe at frame 50
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  const near7 = [corner[0] + 7, corner[1]];
  mustHit(r, near7[0], near7[1], "7 px from the corner");
  await input.drag([near7, [near7[0] + 40, near7[1] + 30]], 6);
  eq(keyframes(r), 3, "a press 7 px from a corner did not grab it");
  const [ex, ey] = sceneOf(ctx, near7[0] + 40, near7[1] + 30);
  near(r.model.selected.keyframes[1].points[2][0], ex, 0.06, "the grabbed corner follows the pointer (x)");
  near(r.model.selected.keyframes[1].points[2][1], ey, 0.06, "the grabbed corner follows the pointer (y)");
  r.overlay.destroy();                                                // (two layers on top of each other would take the clicks of the first)
  // 25 px away, on the empty picture: nothing is grabbed (a second area would be chosen if the press were on it; there is none)
  const r2 = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  const far25 = [corner[0] + 25, corner[1]];
  mustHit(r2, far25[0], far25[1], "25 px from the corner");
  await input.drag([far25, [far25[0] + 40, far25[1] + 30]], 6);
  eq(keyframes(r2), 2, "a press 25 px from a corner grabbed it");
  eq(r2.model.canUndo, false, "a press 25 px from a corner changed the areas");
  return "7 px: grabbed (keyframe at frame 50); 25 px: nothing";
});

add("a click on a corner without moving changes nothing; Escape during a drag cancels the move; a drag released outside the picture stops at its edge and does not play the video", async (env, rig) => {
  const { ctx, input } = env;
  await input.viewport(1500, 1100, 1);
  await settle(ctx);
  await showFrame(ctx, 50);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  const w = ctx.data.world;
  const f = (w[50] - w[20]) / (w[80] - w[20]);
  const corner = pageOf(ctx, 100 + 120 * f, 100);
  // a plain click on the corner
  mustHit(r, corner[0], corner[1], "grab");
  await input.click(corner[0], corner[1]);
  eq(r.model.selected.keyframes.length, 2, "a click on a corner made a keyframe");
  eq(r.model.canUndo, false, "a click on a corner is an edit");
  // Escape in the middle of a drag
  await input.move(corner[0], corner[1]);
  await input.down(corner[0], corner[1]);
  await input.move(corner[0] + 30, corner[1] + 30);
  await input.move(corner[0] + 60, corner[1] + 40);
  await input.key("Escape");
  await input.up(corner[0] + 60, corner[1] + 40);
  eq(r.model.selected.keyframes.length, 2, "a cancelled drag made a keyframe");
  eq(r.model.canUndo, false, "a cancelled drag is an edit");
  ok(r.overlay.state().mode === "editing", "Escape during a drag cancels the move only; the area stays selected");
  // released above the picture (over the bar of the stage): the corner stops at the picture's edge
  const pic = picture(ctx);
  ok(pic.top - pic.stage.top > 30, "this window leaves a bar above the picture");
  const bar = [corner[0], Math.round(pic.top - 15)];
  await input.drag([corner, bar], 8);
  await sleep(250);
  ok(notPlaying(ctx), "a drag released over the bar toggled play");
  await r.model.flush();
  const moved = r.server.areas[0].keyframes.find((k) => k.t_ms === G.roundMs(w[50]));
  ok(moved, "the drag made a keyframe at frame 50");
  near(moved.points[0][1], 0, 0.06, "the corner stops at the top edge of the picture");
  const [ex] = sceneOf(ctx, bar[0], bar[1]);
  near(moved.points[0][0], ex, 0.06, "and keeps its x");
  return "click without moving: no edit; Escape cancelled a drag; released over the bar: stopped at y = 0, the video kept its state";
});

// ---------------------------------------------------------------------------------------------------------------------------------
// keyframes: extend past the last one, leave and re-enter, the dashed ghost
// ---------------------------------------------------------------------------------------------------------------------------------
add("extend past the last keyframe and re-enter after a gap work (hand-computed presence runs); the absent area shows a dashed ghost with handles", async (env, rig) => {
  const { ctx, input } = env;
  const w = ctx.data.world;
  const base = square(100, 100, 300, 250);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: [kf(w[30], base), kf(w[60], shift(base, 60))] }], select: "area0001" });
  const area = () => r.model.areas.find((a) => a.id === "area0001");
  const runs = () => G.presenceRuns(area());
  eq(runs(), [[G.roundMs(w[30]), G.roundMs(w[60])]], "start");

  // 1. after the last keyframe: absent, the ghost is the last keyframe's shape, dashed, with handles
  await showFrame(ctx, 90);
  let st = r.overlay.state();
  eq([st.present, st.canExtend, st.hasKeyframeHere, st.canComeBack], [false, true, false, true], "state after the last keyframe");
  const last = shift(base, 60);
  const topY = last[0][1];
  let dashed = 0;
  let solid = 0;
  for (let dx = 14; dx < 14 + 56; dx += 1) {                      // sample along the top edge, away from the handles and the label
    const p = pixel(r, last[0][0], topY, dx, 0);
    if (p[3] > 200) solid += 1; else if (p[3] < 30) dashed += 1;
  }
  ok(solid >= 10 && dashed >= 10, `the ghost's outline is dashed (${solid} line pixels, ${dashed} clear pixels along 56 px)`);
  const ghostHandle = pixel(r, last[2][0], last[2][1], 5, 0);
  ok(closeTo(ghostHandle, [255, 255, 255], 8) && ghostHandle[3] > 235, `the ghost has handles, got ${show(ghostHandle)}`);
  // drag a ghost handle with the real mouse: the area comes back here (extended from its last keyframe), the new shape is the copy with that corner moved
  const from = pageOf(ctx, last[2][0], last[2][1]);
  const to = pageOf(ctx, last[2][0] + 40, last[2][1] + 30);
  mustHit(r, from[0], from[1], "ghost handle");
  await input.drag([from, to], 6);
  await r.model.flush();
  eq(runs(), [[G.roundMs(w[30]), G.roundMs(w[90])]], "after dragging a ghost handle past the last keyframe the area is in view up to this frame");
  const k90 = area().keyframes[2];
  eq(k90.t_ms, G.roundMs(w[90]), "new keyframe time");
  const [ex, ey] = sceneOf(ctx, to[0], to[1]);
  near(k90.points[2][0], ex, 0.06, "dragged ghost corner x");
  near(k90.points[2][1], ey, 0.06, "dragged ghost corner y");
  eq([k90.points[0], k90.points[1], k90.points[3]], [last[0], last[1], last[3]].map((p) => [G.roundPx(p[0]), G.roundPx(p[1])]), "the other corners are copies of the last keyframe");
  eq(r.overlay.state().present, true, "in view at frame 90 now");

  // 2. leave the picture after frame 60 (a keyframe is there): out of view between 60 and 90
  await showFrame(ctx, 60);
  let a = r.overlay.actions.leavesPicture();
  ok(a.ok, `leavesPicture: ${a.message}`);
  eq(runs(), [[G.roundMs(w[30]), G.roundMs(w[60])], [G.roundMs(w[90]), G.roundMs(w[90])]], "runs after the area leaves the picture after frame 60");
  eq(area().keyframes.map((k) => k.gap_after), [false, true, false], "gap_after marks");

  // 3. inside the gap: absent, canExtend; adding a keyframe makes it come back there (the gap stays in front of it)
  await showFrame(ctx, 70);
  st = r.overlay.state();
  eq([st.present, st.canExtend, st.canComeBack], [false, true, false], "state in the gap");
  a = r.overlay.actions.addKeyframeHere();
  ok(a.ok, `addKeyframeHere in the gap: ${a.message}`);
  eq(runs(), [[G.roundMs(w[30]), G.roundMs(w[60])], [G.roundMs(w[70]), G.roundMs(w[90])]], "runs after re-entering at frame 70");
  eq(area().keyframes.map((k) => [k.t_ms, k.gap_after]), [[G.roundMs(w[30]), false], [G.roundMs(w[60]), true], [G.roundMs(w[70]), false], [G.roundMs(w[90]), false]], "keyframes");

  // 4. the last keyframe cannot be marked "leaves"; the sentence says what to do
  await showFrame(ctx, 90);
  a = r.overlay.actions.leavesPicture();
  ok(!a.ok && /last keyframe/.test(a.message) && /go to the frame where it should be back/.test(a.message) && /Add keyframe here/.test(a.message)
    && /return to this frame/.test(a.message) && /Area leaves the picture after this frame/.test(a.message), `leavesPicture on the last keyframe must say what to do instead: ${a.message}`);

  // 5. "comes back here": out of view after the last keyframe, back at a later frame
  await showFrame(ctx, 120);
  a = r.overlay.actions.comesBackHere();
  ok(a.ok, `comesBackHere: ${a.message}`);
  eq(runs(), [[G.roundMs(w[30]), G.roundMs(w[60])], [G.roundMs(w[70]), G.roundMs(w[90])], [G.roundMs(w[120]), G.roundMs(w[120])]], "runs after the area comes back at frame 120");
  await r.model.flush();
  eq(r.server.areas[0].keyframes.map((k) => k.gap_after), [false, true, false, true, false], "saved gap marks");
  return "extend by dragging the ghost, leave at 60, re-enter at 70 (gap in front), refusal on the last keyframe says what to do, comes back at 120";
});

add("the six actions: same shape for the whole stretch, add keyframe here, remove keyframe, previous and next keyframe (seeking to the right frame)", async (env, rig) => {
  const { ctx } = env;
  const w = ctx.data.world;
  const base = square(100, 100, 300, 250);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: [kf(w[20], base), kf(w[40], shift(base, 40)), kf(w[80], shift(base, 80))] }], select: "area0001" });
  const area = () => r.model.areas.find((a) => a.id === "area0001");
  await showFrame(ctx, 50);

  // previous / next keyframe
  eq([r.overlay.state().canPrev, r.overlay.state().canNext], [true, true], "keyframes on both sides of frame 50");
  let a = r.overlay.actions.prevKeyframe();
  ok(a.ok, a.message);
  await until(() => ctx.scene.frameMs() === w[40], 8000, "the picture to show the previous keyframe's frame (40)");
  eq(r.overlay.state().hasKeyframeHere, true, "at frame 40 there is a keyframe");
  a = r.overlay.actions.prevKeyframe();
  await until(() => ctx.scene.frameMs() === w[20], 8000, "frame 20");
  eq([r.overlay.state().canPrev, r.overlay.state().canNext], [false, true], "at the first keyframe's frame");
  a = r.overlay.actions.prevKeyframe();
  ok(!a.ok && /before/.test(a.message), `no keyframe before the first: ${a.message}`);
  a = r.overlay.actions.nextKeyframe();
  await until(() => ctx.scene.frameMs() === w[40], 8000, "frame 40 again");
  a = r.overlay.actions.nextKeyframe();
  await until(() => ctx.scene.frameMs() === w[80], 8000, "frame 80");
  eq([r.overlay.state().canPrev, r.overlay.state().canNext], [true, false], "at the last keyframe's frame");
  a = r.overlay.actions.nextKeyframe();
  ok(!a.ok && /after/.test(a.message), `no keyframe after the last: ${a.message}`);

  // remove the keyframe at frame 40; at frame 50 there is none to remove
  await showFrame(ctx, 50);
  a = r.overlay.actions.removeKeyframe();
  ok(!a.ok && /no keyframe/i.test(a.message), `remove where there is none: ${a.message}`);
  await showFrame(ctx, 40);
  a = r.overlay.actions.removeKeyframe();
  ok(a.ok, `removeKeyframe: ${a.message}`);
  eq(area().keyframes.map((k) => k.t_ms), wire([w[20], w[80]]), "keyframes after removing frame 40's");
  eq(r.overlay.state().hasKeyframeHere, false, "no keyframe at frame 40 any more");

  // add a keyframe here: between keyframes the shape stays as it is; on a keyframe it is refused with a sentence
  a = r.overlay.actions.addKeyframeHere();
  ok(a.ok, a.message);
  const f = (w[40] - w[20]) / (w[80] - w[20]);
  near(area().keyframes[1].points[0][0], G.roundPx(100 + 80 * f), 0.051, "the new keyframe keeps the shape on screen");
  a = r.overlay.actions.addKeyframeHere();
  ok(!a.ok && /already/.test(a.message), `add on a keyframe: ${a.message}`);

  // same shape for the whole stretch: a stretch whose ends are between frames; the shape is the one on screen now (frame 40)
  const t0 = w[10] + 0.25;
  const t1 = w[100] + 0.4;
  a = r.overlay.actions.sameShapeForStretch({ t0_ms: t0, t1_ms: t1 });
  ok(a.ok, `sameShapeForStretch: ${a.message}`);
  const here = [[100 + 80 * f, 100], [300 + 80 * f, 100], [300 + 80 * f, 250], [100 + 80 * f, 250]].map((p) => p.map(G.roundPx));
  eq(area().keyframes.map((k) => k.t_ms), [G.roundMs(t0), G.roundMs(t1)], "keyframes at both ends of the stretch and none inside");
  eq(area().keyframes.map((k) => k.points), [here, here], "both ends have the shape that was on screen");
  eq(G.presenceRuns(area()), [[G.roundMs(t0), G.roundMs(t1)]], "presence = the whole stretch");
  // The ends of a stretch lie between frames (hand-computed): t0 = w[10] + 0.25, so frame 10 (stamp w[10]) is before the area (out of view), frame 11 is the first with
  // the outline. The keyframe at t0 belongs to frame 10 (the nearest), but it is not AT frame 10: "Add keyframe here" must work there, "Remove this keyframe" too.
  await showFrame(ctx, 10);
  let s10 = r.overlay.state();
  eq([s10.present, s10.canExtend, s10.hasKeyframeHere, s10.canRemoveKeyframe], [false, true, false, true], "frame 10: out of view, no keyframe exactly here, the start of the stretch belongs to this frame");
  await showFrame(ctx, 11);
  s10 = r.overlay.state();
  eq([s10.present, s10.hasKeyframeHere, s10.canRemoveKeyframe], [true, false, false], "frame 11: in view, nothing to remove here");
  await showFrame(ctx, 10);
  a = r.overlay.actions.addKeyframeHere();
  ok(a.ok && /starts at this frame/.test(a.message), `Add keyframe here where the area has not started yet: ${a.message}`);
  eq(area().keyframes.map((k) => k.t_ms), [G.roundMs(w[10]), G.roundMs(t0), G.roundMs(t1)], "a keyframe exactly at frame 10 besides the stretch's start");
  eq([r.overlay.state().hasKeyframeHere, r.overlay.state().canRemoveKeyframe], [true, true], "now there is a keyframe exactly here");
  a = r.overlay.actions.removeKeyframe();
  ok(a.ok, `remove: ${a.message}`);
  eq(area().keyframes.map((k) => k.t_ms), [G.roundMs(t0), G.roundMs(t1)], "the keyframe exactly at the frame was the one removed, the stretch's start stays");
  // the keyframes lie between frames: the Remove button must still find them from the nearest frame
  eq(r.overlay.state().canRemoveKeyframe, true, "the keyframe at the start of the stretch still belongs to the nearest frame");
  a = r.overlay.actions.removeKeyframe();
  ok(a.ok, `removeKeyframe at the nearest frame of a keyframe that lies between frames: ${a.message}`);
  eq(area().keyframes.map((k) => k.t_ms), [G.roundMs(t1)], "only the keyframe at the start of the stretch was removed");
  a = r.overlay.actions.nextKeyframe();
  await until(() => ctx.scene.frameMs() === w[100], 8000, "the frame nearest to the end of the stretch (100)");

  // without a stretch given: the whole recording, 0 to the duration
  a = r.overlay.actions.sameShapeForStretch();
  ok(a.ok || /already/.test(a.message), `sameShapeForStretch without a stretch: ${a.message}`);
  eq([area().keyframes[0].t_ms, area().keyframes[area().keyframes.length - 1].t_ms], [0, G.roundMs(ctx.clock.duration)], "default stretch = the whole recording");
  // the stretch the tab sets with setStretch is used
  r.overlay.setStretch({ t0_ms: w[30], t1_ms: w[60] });
  a = r.overlay.actions.sameShapeForStretch();
  ok(a.ok, a.message);
  eq(area().keyframes.map((k) => k.t_ms), wire([0, w[30], w[60], ctx.clock.duration]).sort((x, y) => x - y), "keyframes: the old ends stay outside the new stretch");
  return "prev/next seek to frames 40, 20, 40, 80; remove at 40; add at 40 keeps the shape; same shape for a stretch between frames, by argument, by setStretch and by default";
});

// ---------------------------------------------------------------------------------------------------------------------------------
// limits and refusals
// ---------------------------------------------------------------------------------------------------------------------------------
add("the 25th corner is refused with a plain sentence; Finish with two corners and with corners on a line are refused and the drawing goes on", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 30);
  const r = await rig();
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [200, 100]]);
  let a = r.overlay.finish();
  ok(!a.ok && /at least 3/.test(a.message), `finish with two corners: ${a.message}`);
  eq(r.overlay.state().mode, "drawing", "still drawing after the refusal");
  await clickCorners(r, [[300, 100]]);                              // three corners on one line
  a = r.overlay.finish();
  ok(!a.ok && /one line/.test(a.message), `finish with three corners on a line: ${a.message}`);
  eq(r.model.areas.length, 0, "nothing was added");
  await input.key("Backspace");
  eq(r.overlay.state().cornersDrawn, 2, "Backspace removed the last corner");
  let removed = r.overlay.removeLastCorner();                        // the button of the tab
  ok(removed.ok, `removeLastCorner: ${removed.message}`);
  eq(r.overlay.state().cornersDrawn, 1, "the button removed the last corner");
  removed = r.overlay.removeLastCorner();
  removed = r.overlay.removeLastCorner();
  ok(!removed.ok && /no corner/.test(removed.message), `removeLastCorner with none left: ${removed.message}`);
  r.overlay.cancel();
  removed = r.overlay.removeLastCorner();
  ok(!removed.ok && /No area is being drawn/.test(removed.message), `removeLastCorner while not drawing: ${removed.message}`);
  r.overlay.beginNewArea();
  const ring = [];
  for (let i = 0; i < 25; i++) {
    const ang = (i / 25) * 2 * Math.PI;
    ring.push([320 + 200 * Math.cos(ang), 240 + 150 * Math.sin(ang)]);
  }
  await clickCorners(r, ring);
  eq(r.overlay.state().cornersDrawn, 24, "the 25th corner is not added");
  ok(/at most 24/.test(r.overlay.state().message), `the sentence: ${r.overlay.state().message}`);
  a = r.overlay.finish();
  ok(a.ok, `finish with 24 corners: ${a.message}`);
  eq(r.model.selected.keyframes[0].points.length, 24, "24 corners saved");
  return "2 corners and a line refused with a sentence, 25th corner refused, 24 corners accepted";
});

add("at the most GazeWake keeps (30 areas) New area is refused with a plain sentence", async (env, rig) => {
  const { ctx } = env;
  const w = ctx.data.world;
  await showFrame(ctx, 30);
  const areas = Array.from({ length: 30 }, (_, i) => ({ id: `area${String(i).padStart(4, "0")}`, label: `Area ${i + 1}`, keyframes: [kf(w[10], square(10 + i * 10, 10, 40 + i * 10, 60))] }));
  const r = await rig({ areas });
  const a = r.overlay.beginNewArea();
  ok(!a.ok && /30 areas/.test(a.message) && /Delete one/.test(a.message), `New area with 30 areas: ${a.message}`);
  eq(r.overlay.state().mode, "idle", "no drawing was started");
  eq(layer(r).style.pointerEvents, "none", "the canvas takes nothing");
  return a.message;
});

add("before the areas are loaded the overlay says so and does not fail; once they are loaded it works", async (env) => {
  const { ctx } = env;
  const [W, H] = sceneSize(ctx);
  await showFrame(ctx, 30);
  const server = makeServer([W, H], [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }]);
  const model = createModel({ getJson: server.getJson, putJson: server.putJson, rid: "00112233445566ff" });
  const overlay = createOverlay({ ctx, model });
  try {
    overlay.setVisible(true);
    let a = overlay.beginNewArea();
    ok(!a.ok && /still loading/.test(a.message), `New area before the load: ${a.message}`);
    for (const f of ["addKeyframeHere", "leavesPicture", "removeKeyframe", "prevKeyframe", "nextKeyframe", "sameShapeForStretch"]) {
      const x = overlay.actions[f]();
      ok(!x.ok && /still loading/.test(x.message), `${f} before the load: ${x.message}`);
    }
    eq(overlay.state().mode, "idle", "idle before the load");
    ok(!overlay.canvas || overlay.canvas.hidden, "nothing is drawn before the areas are there");
    ok(await model.load(), "load");
    a = overlay.beginNewArea();
    ok(a.ok, `New area after the load: ${a.message}`);
    ok(!overlay.canvas.hidden, "the layer is shown once there are areas to draw on");
  } finally {
    overlay.destroy();
    model.destroy();
  }
  return "plain 'still loading' sentences, then it works";
});

add("a new area is defined at one moment only; the sentence says so and what to do", async (env, rig) => {
  const { ctx } = env;
  await showFrame(ctx, 30);
  const r = await rig();
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [300, 100], [200, 250]]);
  const a = r.overlay.finish();
  ok(a.ok && /one moment only/.test(a.message), `finish: ${a.message}`);
  let st = r.overlay.state();
  eq([st.mode, st.present, st.hasKeyframeHere, st.canExtend], ["editing", true, true, false], "state after Finish");
  ok(st.selectedId === a.id, "the new area is selected");
  await showFrame(ctx, 31);
  st = r.overlay.state();
  eq([st.present, st.canExtend, st.hasKeyframeHere], [false, true, false], "one frame later the single-instant area is absent");
  ok(/dashed|not in view/.test(st.message), `the ghost sentence: ${st.message}`);
  return "defined at one moment only after Finish; absent one frame later";
});

// ---------------------------------------------------------------------------------------------------------------------------------
// arming, the tab being hidden, the picture coming and going
// ---------------------------------------------------------------------------------------------------------------------------------
add("pointer-events and tab order follow the mode; a hidden tab draws nothing and takes nothing", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 40);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }] });
  const c = () => layer(r);
  const mode = () => [c().hidden, c().style.pointerEvents, c().tabIndex];
  eq(mode(), [false, "none", -1], "visible and idle");
  eq(r.overlay.state().mode, "idle", "idle");
  r.overlay.beginNewArea();
  eq(mode(), [false, "auto", 0], "drawing");
  r.overlay.cancel();
  eq(mode(), [false, "none", -1], "after Cancel");
  r.model.select("area0001");
  eq(mode(), [false, "auto", 0], "editing");
  eq(r.overlay.state().mode, "editing", "state: editing");
  r.overlay.setVisible(false);
  eq(mode()[0], true, "hidden when the tab is not shown");
  eq(mode()[1], "none", "no pointer while hidden");
  eq(r.overlay.state().mode, "idle", "state while hidden");
  const [x, y] = pageOf(ctx, 320, 240);
  ok(document.elementFromPoint(x, y) !== c(), "a hidden layer is not under the pointer");
  await input.click(x, y);
  await until(() => ctx.clock.playing, 3000, "a click on the picture to play while the tab is hidden");
  ctx.clock.pause();
  let called = r.overlay.beginNewArea();
  ok(!called.ok && /Areas tab/.test(called.message), `New area while hidden: ${called.message}`);
  r.overlay.setVisible(true);
  eq(mode(), [false, "auto", 0], "shown again with the area still selected");
  // drawing is cancelled when the tab is hidden
  r.model.select(null);
  r.overlay.beginNewArea();
  await clickCorners(r, [[100, 100], [200, 100]]);
  r.overlay.setVisible(false);
  r.overlay.setVisible(true);
  eq([r.overlay.state().mode, r.overlay.state().cornersDrawn], ["idle", 0], "a drawing does not survive hiding the tab");
  return "idle none/-1, drawing auto/0, editing auto/0, hidden: hidden/none, click plays";
});

add("a hidden tab leaves no pixels and the layer is re-placed and redrawn when the window changes (also a new display scaling alone)", async (env, rig) => {
  const { ctx, input } = env;
  await input.viewport(1093, 614, 1);
  await settle(ctx);
  await showFrame(ctx, 40);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }] });
  const c = layer(r);
  const f = (ctx.data.world[40] - ctx.data.world[20]) / (ctx.data.world[80] - ctx.data.world[20]);
  const topEdge = (x) => pixel(r, x, 100)[3];
  const probe = 200 + 120 * f;                                       // the middle of the top edge at frame 40
  ok(topEdge(probe) > 200, "the outline is drawn at frame 40 (window 1093 x 614 at 100 %)");
  // a bigger window: the picture and the canvas change, the outline stays on the same picture point
  await input.viewport(1366, 768, 1);
  await settle(ctx);
  const gaze = document.querySelector(".gaze-layer");
  for (const k of ["left", "top", "width", "height"]) eq(c.style[k], gaze.style[k], `canvas ${k} after the window grew`);
  ok(topEdge(probe) > 200, "the outline is on the same picture point after the window grew");
  // display scaling alone: the same CSS size, a finer pixel grid; nothing tells the video part, the overlay must look by itself
  const [cw, ch] = [c.width, c.height];
  await input.viewport(1366, 768, 2);
  await until(() => c.width === Math.round(parseFloat(c.style.width) * 2), 4000, "the canvas to follow the new display scaling");
  ok(c.width > cw && c.height > ch, "the canvas has more pixels at 200 %");
  ok(topEdge(probe) > 200, "the outline is drawn again after the display scaling changed");
  r.overlay.setVisible(false);
  ok(c.hidden, "hidden");
  return "re-placed on a window change and on a new display scaling alone, outline stays on its picture point";
});

add("the picture can come and go: no video -> plain state and sentence, no error; a new video part -> the overlay finds it", async (env, rig) => {
  const { ctx, app } = env;
  await showFrame(ctx, 40);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  ok(layer(r).isConnected, "the layer is inside the stage");
  ok(ctx.scene.stage.contains(layer(r)), "the layer lies in the .video-stage");
  layer(r).remove();                                                  // something took it out of the page: it is put back
  r.overlay.resize();
  ok(layer(r).isConnected && ctx.scene.stage.contains(layer(r)), "the layer was not put back into the stage");
  const mountVideo = (await import("../js/video.js")).mount;
  const host = document.getElementById("panel-video");
  app.panels.video.destroy();
  ok(!("scene" in ctx), "the video part is gone and so is ctx.scene");
  let st = r.overlay.state();
  eq([st.noVideo, st.mode], [true, "idle"], "state without a video");
  ok(/No video is shown/.test(st.message), `the sentence: ${st.message}`);
  const b = r.overlay.beginNewArea();
  ok(!b.ok && /No video is shown/.test(b.message), `New area without a video: ${b.message}`);
  for (const f of ["prevKeyframe", "nextKeyframe", "addKeyframeHere", "leavesPicture", "removeKeyframe", "sameShapeForStretch"]) {
    const x = r.overlay.actions[f]();
    ok(!x.ok && /No video is shown/.test(x.message), `${f} without a video: ${x.message}`);
  }
  r.overlay.resize();
  r.overlay.setVisible(true);
  await until(() => !layer(r).isConnected || layer(r).hidden, 2000, "the layer to be gone or hidden");
  // a new video part: the overlay must bind to the new stage by itself
  const handle = mountVideo(host, ctx);
  app.panels.video = handle;
  await until(() => ctx.scene && ctx.scene.rect(), 8000, "the new picture to have a size");
  await until(() => !r.overlay.state().noVideo, 3000, "the overlay to see the new picture");
  await until(() => ctx.scene.stage.contains(layer(r)) && !layer(r).hidden, 3000, "the layer to be inside the new stage");
  await until(() => ctx.scene.video.readyState >= 2, 8000, "the new video to load");
  await showFrame(ctx, 40);
  r.overlay.resize();
  ok(pixel(r, 200 + 120 * ((ctx.data.world[40] - ctx.data.world[20]) / (ctx.data.world[80] - ctx.data.world[20])), 100)[3] > 200, "the outline is drawn on the new picture");
  eq(r.overlay.state().mode, "editing", "the selected area is still being edited");
  return "no video: noVideo + plain sentence, every action refused without throwing; a new video part: layer in the new stage, outline drawn";
});

add("an overlay made while there is no video part waits for it", async (env, rig) => {
  const { ctx, app } = env;
  const mountVideo = (await import("../js/video.js")).mount;
  const host = document.getElementById("panel-video");
  app.panels.video.destroy();
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  eq(r.overlay.state().noVideo, true, "no video");
  eq(r.overlay.canvas, null, "no canvas is made without a picture");
  const handle = mountVideo(host, ctx);
  app.panels.video = handle;
  await until(() => ctx.scene && ctx.scene.rect(), 8000, "the picture");
  await until(() => !r.overlay.state().noVideo && r.overlay.canvas && r.overlay.canvas.isConnected, 3000, "the overlay to bind");
  return "the canvas was made when the picture appeared";
});

add("with the analysis drawer open (the stage shrinks without any window resize) the layer follows at once and real clicks and drags still land on the formula", async (env, rig) => {
  const { ctx, input } = env;
  ok(ctx.analysis && ctx.analysis.count > 0, "the viewer has an analysis drawer with tabs");
  await input.viewport(1093, 614, 1.25);
  await settle(ctx);
  await showFrame(ctx, 40);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }] });
  const c = layer(r);
  const gaze = document.querySelector(".gaze-layer");
  const sameAsGaze = (what) => { for (const k of ["left", "top", "width", "height"]) eq(c.style[k], gaze.style[k], `${what}: canvas ${k} against the gaze layer`); };
  const sizes = [];
  for (let round = 0; round < 3; round++) {
    const before = ctx.scene.rect();
    ctx.analysis.open();
    await until(() => { const now = ctx.scene.rect(); return now && (Math.abs(now.w - before.w) > 4 || Math.abs(now.x - before.x) > 4); }, 5000, "the picture to move or change its size when the drawer opens");
    await sleep(100);                                              // (the overlay's own look every half second has not come round yet: only onLayout can have placed it)
    sameAsGaze(`drawer open, round ${round + 1}`);
    sizes.push(Math.round(ctx.scene.rect().x));
    const reopened = ctx.scene.rect();
    ctx.analysis.close();
    await until(() => { const now = ctx.scene.rect(); return now && (Math.abs(now.w - reopened.w) > 4 || Math.abs(now.x - reopened.x) > 4); }, 5000, "the picture to move or change its size when the drawer closes");
    await sleep(100);
    sameAsGaze(`drawer closed, round ${round + 1}`);
  }
  // draw and drag with the drawer open
  ctx.analysis.open();
  await settle(ctx);
  await showFrame(ctx, 50);
  sameAsGaze("drawer open, settled");
  r.overlay.beginNewArea();
  const target = [[100, 100], [300, 100], [300, 250], [100, 250]];
  const clicks = target.map(([sx, sy]) => pageOf(ctx, sx, sy));
  for (const [x, y] of clicks) { mustHit(r, x, y, "drawer open"); await input.click(x, y); }
  ok(r.overlay.finish().ok, "finish");
  await r.model.flush();
  const saved = r.server.areas.find((a) => a.id !== "area0001");
  clicks.forEach(([x, y], i) => {
    const [ex, ey] = sceneOf(ctx, x, y);
    near(saved.keyframes[0].points[i][0], ex, 0.06, `drawer open: corner ${i + 1} x`);
    near(saved.keyframes[0].points[i][1], ey, 0.06, `drawer open: corner ${i + 1} y`);
  });
  const from = clicks[2];
  const to = pageOf(ctx, 340, 280);
  mustHit(r, from[0], from[1], "grab with the drawer open");
  await input.drag([from, to], 6);
  await r.model.flush();
  const moved = r.server.areas.find((a) => a.id === saved.id).keyframes.find((k) => k.t_ms === G.roundMs(ctx.data.world[50]));
  ok(moved, "the drag made a keyframe at frame 50");
  const [ex, ey] = sceneOf(ctx, to[0], to[1]);
  near(moved.points[2][0], ex, 0.06, "drawer open: dragged corner x");
  near(moved.points[2][1], ey, 0.06, "drawer open: dragged corner y");
  return `the picture started at x = ${sizes.join(", ")} px with the drawer open; the layer followed each change within 100 ms`;
});

add("the overlay keeps the contract the Areas tab checks (aoi.js: OVERLAY_MEMBERS, OVERLAY_ACTIONS, OVERLAY_OPTIONAL)", async (env, rig) => {
  const tab = await import("../js/aoi.js");
  for (const name of ["OVERLAY_MEMBERS", "OVERLAY_ACTIONS", "OVERLAY_OPTIONAL", "missingOverlayMembers"]) ok(tab[name] !== undefined, `aoi.js does not export ${name} any more`);
  const r = await rig();
  eq(tab.missingOverlayMembers(r.overlay), [], "members of the contract the overlay lacks");
  for (const path of tab.OVERLAY_OPTIONAL) {
    const [a, b] = path.split(".");
    ok(typeof (b ? r.overlay[a] && r.overlay[a][b] : r.overlay[a]) === "function", `the optional member ${path} is missing (the tab then hides its button)`);
  }
  const st = r.overlay.state();
  for (const key of ["mode", "selectedId", "cornersDrawn", "hasKeyframeHere", "present", "canExtend", "noVideo", "message", "canComeBack"]) ok(key in st, `state() has no ${key}`);
  ok(typeof st.message === "string" && st.message.length > 0, "state().message is a sentence");
  return "no member of the tab's contract is missing";
});

add("select another area by clicking its outline; onState fires on a change only, not at every frame", async (env, rig) => {
  const { ctx, input } = env;
  const w = ctx.data.world;
  await showFrame(ctx, 40);
  const A = square(60, 60, 200, 160);
  const B = square(300, 260, 520, 420);
  const r = await rig({ areas: [
    { id: "area0001", label: "One", keyframes: [kf(w[10], A), kf(w[200], A)] },
    { id: "area0002", label: "Two", keyframes: [kf(w[10], B), kf(w[200], B)] },
  ], select: "area0001" });
  eq(r.overlay.state().selectedId, "area0001", "area one is selected");
  const onB = pageOf(ctx, 410, 260);                                  // the middle of the top edge of B
  mustHit(r, onB[0], onB[1], "outline of the other area");
  await input.click(onB[0], onB[1]);
  eq(r.model.selectedId, "area0002", "a click on the other outline selects it");
  eq(r.overlay.state().selectedId, "area0002", "the state follows");
  const empty = pageOf(ctx, 600, 40);
  await input.click(empty[0], empty[1]);
  eq(r.model.selectedId, "area0002", "a click on an empty place keeps the selection");
  // onState: playing 30 frames does not change what the state says
  const n0 = r.states.length;
  const t0 = ctx.clock.t;
  ctx.clock.play();
  await sleep(900);
  ctx.clock.pause();
  ok(ctx.clock.t - t0 > 400, `the video played (the clock moved ${(ctx.clock.t - t0).toFixed(0)} ms)`);
  const during = r.states.length - n0;
  ok(during <= 1, `onState fired ${during} times while the video played with nothing changing`);
  await showFrame(ctx, 300);
  const afterSeek = r.states.length;
  ok(r.overlay.state().present === false, "absent at frame 300");
  await showFrame(ctx, 100);
  ok(r.states.length > afterSeek && r.states[r.states.length - 1].present === true, "onState fired when the area came into view");
  return `${during} state call(s) during playback; selection follows a click on an outline`;
});

add("destroy removes the layer and every listener; nothing breaks afterwards", async (env, rig) => {
  const { ctx, input } = env;
  await showFrame(ctx, 40);
  const r = await rig({ areas: [{ id: "area0001", label: "Shop window", keyframes: TWO(ctx) }], select: "area0001" });
  const c = layer(r);
  r.overlay.destroy();
  ok(!c.isConnected && !document.querySelector("canvas.aoi-layer"), "the layer is gone");
  let calls = 0;
  r.overlay.onState(() => { calls += 1; });
  r.model.select(null);
  r.model.select("area0001");
  const [x, y] = pageOf(ctx, 320, 240);
  await input.click(x, y);
  await until(() => ctx.clock.playing, 3000, "the click to play: nothing of the overlay is left in the way");
  ctx.clock.pause();
  r.overlay.setVisible(true);
  r.overlay.resize();
  eq(document.querySelectorAll("canvas.aoi-layer").length, 0, "setVisible after destroy makes no canvas");
  eq(calls, 0, "no state calls after destroy");
  return "layer removed, a click plays, calls after destroy are harmless";
});
