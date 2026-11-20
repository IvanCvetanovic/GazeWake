// Cases for gazewake/web/js/aoi_geometry.js and aoi_model.js (docs/FEATURES_SPEC.md, AOI). Everything here is made up, and every expected value is worked out by hand
// in the comment beside it (or comes from the Python store/engine, where a comment says so), never computed by the code under test.
//
//   import { cases, runCases } from "./aoi_geometry_cases.js";
//   const results = await runCases();                // [{name, ok, detail}]  (runCases("midpoint") runs the cases whose name contains the text)
//
// `cases` is a list of { name, run() }; run() throws on failure and may be async. Importing this file does nothing else. The model cases drive aoi_model.js with
// fake input/output (no server, no fetch) and a fake clock, so they need no waiting. Inputs are frozen deeply before an edit is applied, so an edit that changes
// its input in place throws (ES modules are strict). The mirrored vectors are those of tests/test_aoi.py (class Geometry), so the editor and the engine agree.
import * as G from "../js/aoi_geometry.js";
import { createModel } from "../js/aoi_model.js";

export const cases = [];
const add = (name, run) => cases.push({ name, run });

// ---------------------------------------------------------------------------------------------------------------------------------
// small tools
// ---------------------------------------------------------------------------------------------------------------------------------
const show = (v) => { try { return JSON.stringify(v, (k, x) => (Object.is(x, -0) ? "-0" : x)); } catch (e) { return String(v); } };

function same(a, b) {
  if (typeof a === "number" && typeof b === "number") return Object.is(a, b);
  if (Array.isArray(a)) return Array.isArray(b) && a.length === b.length && a.every((x, i) => same(x, b[i]));
  if (a && b && typeof a === "object" && typeof b === "object") {
    const ka = Object.keys(a);
    const kb = Object.keys(b);
    return ka.length === kb.length && ka.every((k, i) => k === kb[i] && same(a[k], b[k]));
  }
  return a === b;
}

function eq(actual, expected, what = "") {
  if (!same(actual, expected)) throw new Error(`${what ? `${what}: ` : ""}expected ${show(expected)}, got ${show(actual)}`);
}

function near(actual, expected, eps, what = "") {
  if (!(Math.abs(actual - expected) <= eps)) throw new Error(`${what ? `${what}: ` : ""}expected ${expected} (within ${eps}), got ${actual}`);
}

function ok(cond, what) {
  if (!cond) throw new Error(what);
}

/** The edit must be refused with this code (and, when given, a sentence that contains `part`). */
function refused(fn, code, part) {
  try {
    fn();
  } catch (e) {
    if (!(e instanceof G.AoiRefusal)) throw new Error(`expected a refusal '${code}', got another error: ${e && e.message}`);
    if (e.code !== code) throw new Error(`expected the code '${code}', got '${e.code}' (${e.message})`);
    if (part && !e.message.includes(part)) throw new Error(`the sentence '${e.message}' should contain '${part}'`);
    ok(/^[A-Z].*[.]$/.test(e.message), `a refusal is a plain sentence that starts with a capital and ends with a full stop, got '${e.message}'`);
    return;
  }
  throw new Error(`expected a refusal '${code}', but the edit was made`);
}

function deepFreeze(v) {
  if (v && typeof v === "object" && !Object.isFrozen(v)) {
    Object.freeze(v);
    for (const k of Object.keys(v)) deepFreeze(v[k]);
  }
  return v;
}

const clone = (v) => JSON.parse(JSON.stringify(v));

/** A seeded random source (mulberry32): the same numbers on every run. */
function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// the neighbour of a double one step (one ulp) up or down: JavaScript has no nextafter
const f64 = new DataView(new ArrayBuffer(8));
function step(x, up) {
  if (x === 0) return up ? Number.MIN_VALUE : -Number.MIN_VALUE;
  f64.setFloat64(0, x);
  const bits = f64.getBigInt64(0);
  f64.setBigInt64(0, (x > 0) === up ? bits + 1n : bits - 1n);
  return f64.getFloat64(0);
}
const nextUp = (x) => step(x, true);
const nextDown = (x) => step(x, false);

/** The rectangle x0 <= x < x1, y0 <= y < y1 as corner points. */
const S = (x0, y0, x1, y1) => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
const kf = (t, points, gap = false) => ({ t_ms: t, gap_after: gap, points: points.map((p) => [p[0], p[1]]) });
const area = (id, kfs, label) => ({ id, label: label ?? id.toUpperCase(), keyframes: kfs.map((k) => (Array.isArray(k) ? kf(k[0], k[1], k[2] === true) : k)) });
const still = (id, points, t0 = 0, t1 = 100000) => area(id, [[t0, points], [t1, points]]);
const docOf = (areas = [], scene = [1600, 1200], revision = 3) => ({ version: 1, revision, scene_px: scene, areas });
const frozenDoc = (...args) => deepFreeze(docOf(...args));
const areaIn = (doc, id) => doc.areas.find((a) => a.id === id);
const times = (a) => a.keyframes.map((k) => k.t_ms);
const flags = (a) => a.keyframes.map((k) => k.gap_after);
const at = (a, t) => G.shapeAt(a, t);

/** Of a pure edit: the result is valid, the last keyframes have no gap mark, and the input is untouched (it was frozen). */
function sound(doc) {
  eq(G.documentProblem(doc), null, "the edited document keeps every rule of the server");
  for (const a of doc.areas) eq(a.keyframes[a.keyframes.length - 1].gap_after, false, "the last keyframe has no gap mark");
  return doc;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// 1. the picture on the screen and the picture's own pixels
// ---------------------------------------------------------------------------------------------------------------------------------
add("mapping: a 4:3 picture in a wide stage (bands left and right), worked out by hand", () => {
  // stage 1000 x 600, picture 1600 x 1200: scale = min(1000 / 1600, 600 / 1200) = min(0.625, 0.5) = 0.5, so the picture is 800 x 600 at x = (1000 - 800) / 2 = 100, y = 0
  const rect = { x: 100, y: 0, w: 800, h: 600 };
  const scene = [1600, 1200];
  eq(G.toScene([500, 300], rect, scene), [800, 600], "the middle");          // x = (500 - 100) * 1600 / 800 = 800; y = (300 - 0) * 1200 / 600 = 600
  eq(G.toScene([100, 0], rect, scene), [0, 0], "top left");
  eq(G.toScene([900, 600], rect, scene), [1600, 1200], "bottom right");
  eq(G.toScene([50, 300], rect, scene), [-100, 600], "in the left band: outside the picture, not clamped");   // (50 - 100) * 2 = -100
  eq(G.fromScene([800, 600], rect, scene), [500, 300], "back");               // x = 100 + 800 * 800 / 1600 = 500; y = 0 + 600 * 600 / 1200 = 300
  eq(G.fromScene([1600, 1200], rect, scene), [900, 600], "bottom right back");
});

add("mapping: a 4:3 picture in a tall stage (bands above and below)", () => {
  // stage 1000 x 900: scale = min(1000 / 1600, 900 / 1200) = min(0.625, 0.75) = 0.625, so the picture is 1000 x 750 at x = 0, y = (900 - 750) / 2 = 75
  const rect = { x: 0, y: 75, w: 1000, h: 750 };
  const scene = [1600, 1200];
  eq(G.toScene([0, 75], rect, scene), [0, 0]);
  eq(G.toScene([1000, 825], rect, scene), [1600, 1200]);
  eq(G.toScene([500, 450], rect, scene), [800, 600]);                        // x = 500 * 1600 / 1000 = 800; y = (450 - 75) * 1200 / 750 = 600
  eq(G.toScene([500, 30], rect, scene), [800, -72], "in the upper band");   // (30 - 75) * 1.6 = -72
});

add("mapping: the same point at display scalings 1, 1.5 and 2 (the CSS rectangle shrinks as the scaling grows, the picture's pixels do not)", () => {
  // a 1920 x 1080 screen: CSS stage 1920 x 1080 at scaling 1, 1280 x 720 at 1.5, 960 x 540 at 2. Picture 1600 x 1200 (scale min(sw / 1600, sh / 1200)):
  //   1: min(1.2, 0.9) = 0.9 -> 1440 x 1080 at x = 240;  1.5: min(0.8, 0.6) = 0.6 -> 960 x 720 at x = 160;  2: min(0.6, 0.45) = 0.45 -> 720 x 540 at x = 120
  const rects = { 1: { x: 240, y: 0, w: 1440, h: 1080 }, 1.5: { x: 160, y: 0, w: 960, h: 720 }, 2: { x: 120, y: 0, w: 720, h: 540 } };
  for (const dpr of [1, 1.5, 2]) {
    const r = rects[dpr];
    // the middle of the stage is the middle of the picture at every scaling
    eq(G.toScene([r.x + r.w / 2, r.y + r.h / 2], r, [1600, 1200]), [800, 600], `scaling ${dpr}`);
    // one quarter across and three quarters down
    eq(G.toScene([r.x + r.w / 4, r.y + 3 * r.h / 4], r, [1600, 1200]), [400, 900], `scaling ${dpr}`);
    eq(G.fromScene([400, 900], r, [1600, 1200]), [r.x + r.w / 4, r.y + 3 * r.h / 4], `scaling ${dpr}, back`);
  }
});

add("mapping: a rectangle with fractional values (as at 125 % and 150 %) round-trips within a billionth of a pixel", () => {
  const rect = { x: 3.3333333333333335, y: 0.5, w: 640.6666666666667, h: 480.5 };
  const scene = [640, 480];
  for (let gx = 0; gx <= 640; gx += 80) {
    for (let gy = 0; gy <= 480; gy += 60) {
      const css = G.fromScene([gx, gy], rect, scene);
      const back = G.toScene(css, rect, scene);
      near(back[0], gx, 1e-9, `x ${gx},${gy}`);
      near(back[1], gy, 1e-9, `y ${gx},${gy}`);
    }
  }
  // the corner of the rectangle is (0, 0), and its far corner is (W, H)
  eq(G.toScene([rect.x, rect.y], rect, scene), [0, 0]);
  const far = G.toScene([rect.x + rect.w, rect.y + rect.h], rect, scene);
  near(far[0], 640, 1e-9);
  near(far[1], 480, 1e-9);
});

add("mapping: unusable inputs give null, a canvas-local point uses canvasRect, canvasSize follows video.js (round, at least 1)", () => {
  const rect = { x: 100, y: 0, w: 800, h: 600 };
  eq(G.toScene([1, 1], null, [1600, 1200]), null);
  eq(G.toScene([1, 1], { x: 0, y: 0, w: 0, h: 600 }, [1600, 1200]), null);
  eq(G.toScene([NaN, 1], rect, [1600, 1200]), null);
  eq(G.toScene([1, 1], rect, [0, 1200]), null);
  eq(G.fromScene([1], rect, [1600, 1200]), null);
  eq(G.canvasRect(rect), { x: 0, y: 0, w: 800, h: 600 });
  eq(G.toScene([400, 300], G.canvasRect(rect), [1600, 1200]), [800, 600], "a point local to the canvas");
  eq(G.canvasSize({ x: 0, y: 0, w: 720, h: 540 }, 1), { width: 720, height: 540 });
  eq(G.canvasSize({ x: 0, y: 0, w: 720, h: 540 }, 1.5), { width: 1080, height: 810 });
  eq(G.canvasSize({ x: 0, y: 0, w: 720, h: 540 }, 2), { width: 1440, height: 1080 });
  // 640.5 * 1.5 = 960.75 -> 961;  480.25 * 1.5 = 720.375 -> 720;  at 2: 1281 and 960.5 -> 961
  eq(G.canvasSize({ x: 0, y: 0, w: 640.5, h: 480.25 }, 1.5), { width: 961, height: 720 });
  eq(G.canvasSize({ x: 0, y: 0, w: 640.5, h: 480.25 }, 2), { width: 1281, height: 961 });
  eq(G.canvasSize({ x: 0, y: 0, w: 0.2, h: 0.2 }, 1), { width: 1, height: 1 }, "at least one pixel");
  eq(G.canvasSize({ x: 0, y: 0, w: 100, h: 100 }, NaN), { width: 100, height: 100 }, "no scaling given: 1");
  eq(G.canvasSize(null, 2), null);
});

add("rounding: points to 0.1 px, times to 0.001 ms, never -0, and clamped to what the server accepts", () => {
  eq(G.roundPx(10.04), 10);
  eq(G.roundPx(10.06), 10.1);
  eq(G.roundPx(-0.04), 0, "-0.04 rounds to 0, not -0");                      // Math.round(-0.4) is -0
  eq(G.roundPx(123.456), 123.5);
  eq(G.roundMs(33.33333333333333), 33.333);                                   // the stamp of frame 1 of a 30 fps clip: 1000 / 30
  eq(G.roundMs(66.66666666666667), 66.667);                                   // frame 2
  eq(G.roundMs(0.0004), 0);
  eq(G.roundMs(-0.0004), 0, "no -0");
  eq(G.roundMs(1000 / 30 * 3), 100, "frame 3: 100.00000000000001 -> 100");
  const rnd = seeded(5);
  for (let i = 0; i < 1000; i++) {
    const t = rnd() * 7200000;
    eq(G.roundMs(G.roundMs(t)), G.roundMs(t), "rounding twice is rounding once");
    const v = rnd() * 3000 - 700;
    eq(G.roundPx(G.roundPx(v)), G.roundPx(v), "rounding twice is rounding once");
  }
  // the picture is 1600 x 1200: x may range from -1600 to 3200 and y from -1200 to 2400
  eq(G.clampScene([1600.04, -0.04], [1600, 1200]), [1600, 0]);
  eq(G.clampScene([4000, -2000], [1600, 1200]), [3200, -1200]);
  eq(G.clampScene([-1700, 9000], [1600, 1200]), [-1600, 2400]);
  eq(G.clampScene([NaN, 1], [1600, 1200]), null);
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 2. the shape at a time (the vectors of tests/test_aoi.py, class Geometry)
// ---------------------------------------------------------------------------------------------------------------------------------
add("shape: the midpoint of two keyframes", () => {
  const a = deepFreeze(area("mid", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]]));
  // t = 500: f = 500 / 1000 = 0.5. Corner 0: x = 0 + 0.5 * (200 - 0) = 100, y = 0. Corner 1: x = 100 + 0.5 * (300 - 100) = 200. Corners 2 and 3 likewise.
  eq(at(a, 500).points, [[100, 0], [200, 0], [200, 100], [100, 100]]);
  // t = 250: f = 0.25: x0 = 0 + 0.25 * 200 = 50, x1 = 100 + 0.25 * 200 = 150
  eq(at(a, 250).points, [[50, 0], [150, 0], [150, 100], [50, 100]]);
  // top corners move in y too: 0 -> 40 over 1000 ms, so at 500 they are at y = 20
  const b = deepFreeze(area("tilt", [[0, [[0, 0], [100, 0], [100, 100], [0, 100]]], [1000, [[0, 40], [100, 40], [100, 100], [0, 100]]]]));
  eq(at(b, 500).points.slice(0, 2), [[0, 20], [100, 20]]);
  // at t = 500 the rectangle covers 100 <= x < 200: left edge inside, right edge outside
  for (const [x, want] of [[99, false], [100, true], [150, true], [199, true], [200, false]]) eq(G.contains(a, 500, x, 50), want, `x = ${x}`);
  eq(at(a, 500).exact, false);
  eq(at(a, 500).f, 0.5);
});

add("shape: by timestamp, not by frame number (uneven spacing)", () => {
  const a = deepFreeze(area("uneven", [[0, S(0, 0, 100, 100)], [100, S(100, 0, 200, 100)], [1100, S(300, 0, 400, 100)]]));
  // at 600: f = (600 - 100) / 1000 = 0.5 between K1 (x0 = 100) and K2 (x0 = 300): 100 + 0.5 * 200 = 200 (not "halfway through the list")
  eq(at(a, 600).points[0], [200, 0]);
  eq(at(a, 50).points[0], [50, 0], "f = 0.5 between K0 and K1");
});

add("shape: three keyframes with a turn", () => {
  const turn = deepFreeze(area("turn", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)], [3000, S(0, 0, 100, 100)]]));
  eq(at(turn, 500).points.slice(0, 2), [[100, 0], [200, 0]]);
  eq(at(turn, 1000).points.slice(0, 2), [[200, 0], [300, 0]]);
  // t = 2000: f = (2000 - 1000) / (3000 - 1000) = 0.5: x0 = 200 + 0.5 * (0 - 200) = 100, x1 = 300 + 0.5 * (100 - 300) = 200
  eq(at(turn, 2000).points.slice(0, 2), [[100, 0], [200, 0]]);
  // t = 2500: f = 0.75: x0 = 200 - 150 = 50, x1 = 300 - 150 = 150
  eq(at(turn, 2500).points.slice(0, 2), [[50, 0], [150, 0]]);
  // (150, 50) is inside at 500 and at 2000 (a straight line from K0 to K2 would have kept the shape at x 0..100 and missed it) and outside at 2500
  eq(G.contains(turn, 500, 150, 50), true);
  eq(G.contains(turn, 2000, 150, 50), true);
  eq(G.contains(turn, 2500, 150, 50), false);
  eq(G.contains(turn, 2500, 149, 50), true);
  eq(G.contains(turn, 1000, 250, 50), true);
  eq(G.contains(turn, 1000, 50, 50), false);
});

add("shape: before the first and after the last keyframe the area is absent; a keyframe's own instant counts", () => {
  const turn = deepFreeze(area("turn", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)], [3000, S(0, 0, 100, 100)]]));
  const want = [[-1000, false], [-0.001, false], [0, true], [0.001, true], [2999.999, true], [3000, true], [3000.001, false], [9000, false]];
  for (const [t, present] of want) {
    eq(G.presentAt(turn, t), present, `present at ${t}`);
    // (50, 50) is inside the shape at every instant the area is in view (worked out in tests/test_aoi.py for the two instants next to the ends)
    eq(G.contains(turn, t, 50, 50), present, `contains at ${t}`);
  }
  eq(at(turn, -0.001).where, "before");
  eq(at(turn, 3000.001).where, "after");
  eq(at(turn, -0.001).points, null);
  eq(at(turn, 3000).points[0], [0, 0], "the last keyframe itself, exactly");
  eq(at(turn, 3000).exact, true);
  eq(G.presenceRuns(turn), [[0, 3000]]);
  for (const bad of [NaN, Infinity, -Infinity]) {
    eq(G.presentAt(turn, bad), false, `time ${bad}`);
    eq(G.contains(turn, bad, 50, 50), false);
  }
  eq(at(turn, NaN).where, "none");
});

add("shape: gap_after splits the presence and nothing is mixed across the gap", () => {
  const sq = S(0, 0, 100, 100);
  const a = deepFreeze(area("gap", [[0, sq, true], [1000, S(200, 0, 300, 100)], [2000, S(200, 0, 300, 100)]]));
  eq(G.presenceRuns(a), [[0, 0], [1000, 2000]], "K0 alone (it carries gap_after), then K1..K2");
  for (const [t, present] of [[0, true], [0.001, false], [500, false], [999.999, false], [1000, true], [1500, true], [2000, true], [2000.001, false]]) eq(G.presentAt(a, t), present, `t = ${t}`);
  eq(G.contains(a, 0, 50, 50), true, "the keyframe's own instant has K0's shape, not a mix");
  eq(G.contains(a, 1000, 50, 50), false);
  eq(G.contains(a, 1000, 250, 50), true);
  // inside the gap: absent because it left the picture (gap), not because it is before or after
  eq(at(a, 500).gap, true);
  eq(at(a, 500).where, "gap");
  eq(at(a, 500).present, false);
  eq(at(a, 2500).gap, false);
  eq(at(a, 2500).where, "after");
  const b = deepFreeze(area("gaps", [[0, sq, true], [100, sq, true], [200, sq, false], [300, sq, true]]));
  eq(G.presenceRuns(b), [[0, 0], [100, 100], [200, 300]], "two marks in a row make a run of one keyframe each; a mark on the last keyframe changes nothing");
  eq(G.presenceRuns(area("one", [[5, sq]])), [[5, 5]]);
});

add("shape: defined at one moment only", () => {
  const sq = S(0, 0, 100, 100);
  eq(G.definedAtOneMomentOnly(area("one", [[5, sq]])), true);
  eq(G.definedAtOneMomentOnly(area("two", [[5, sq], [6, sq]])), false);
  eq(G.definedAtOneMomentOnly(area("gapped", [[0, sq, true], [1000, sq]])), true, "two single instants");
  eq(G.definedAtOneMomentOnly(area("gapped2", [[0, sq], [500, sq, true], [1000, sq]])), false, "a run of two keyframes");
});

add("shape: lerpShape, exactness, copies", () => {
  const a = kf(0, S(0, 0, 100, 100));
  const b = kf(1000, S(200, 0, 300, 100));
  eq(G.lerpShape(a, b, 0), S(0, 0, 100, 100));
  eq(G.lerpShape(a, b, 500)[1], [200, 0]);
  eq(G.lerpShape(a, b, 1000), S(200, 0, 300, 100), "f = 1 gives the second keyframe's corners");
  // two keyframes with identical corners: not a bit of difference at any time
  const c = kf(0, [[0.1, 0.3], [97.7, 3.3], [50.5, 99.9]]);
  const d = kf(777, [[0.1, 0.3], [97.7, 3.3], [50.5, 99.9]]);
  for (const t of [0, 1, 100.1, 333.3, 776.999, 777]) eq(G.lerpShape(c, d, t), c.points, `t = ${t}`);
  eq(G.lerpShape(a, kf(0, S(5, 5, 6, 6)), 0), S(0, 0, 100, 100), "two keyframes at one time: the first");
  const out = G.lerpShape(a, b, 0);
  out[0][0] = 99;
  eq(a.points[0][0], 0, "the result is a copy");
  // the arithmetic is the one of aoi.py: a + (b - a) * f, with f = (t - ta) / (tb - ta)
  const f = (333.333 - 0) / (1000 - 0);
  eq(G.lerpShape(a, b, 333.333)[1][0], 100 + (300 - 100) * f);
  const s = G.shapeAt(deepFreeze(area("x", [[0, S(0, 0, 10, 10)], [10, S(10, 0, 20, 10)]])), 0);
  s.points[0][0] = 77;                                              // (the area was frozen: the result must be a copy, or this throws)
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 3. the point in a shape (same half-open rule as aoi.py)
// ---------------------------------------------------------------------------------------------------------------------------------
add("point in shape: two neighbours that share an edge count a point on it exactly once", () => {
  const A = still("a", S(0, 0, 100, 100));
  const B = still("b", S(100, 0, 200, 100));
  // (100, y) lies on the right edge of A and the left edge of B: only B (left edge inside, right edge outside)
  for (const y of [0, 25, 50, 99]) {
    eq(G.contains(A, 500, 100, y), false);
    eq(G.contains(B, 500, 100, y), true);
  }
  // four squares around the corner (100, 100): the point belongs to exactly one, the lower right one
  const cells = { tl: S(0, 0, 100, 100), tr: S(100, 0, 200, 100), bl: S(0, 100, 100, 200), br: S(100, 100, 200, 200) };
  eq(Object.entries(cells).filter(([n, pts]) => G.contains(still(n, pts), 500, 100, 100)).map(([n]) => n), ["br"]);
  // two triangles that share the diagonal of a square: every point on the diagonal belongs to exactly one of them
  const T1 = still("t1", [[0, 0], [100, 0], [100, 100]]);
  const T2 = still("t2", [[0, 0], [100, 100], [0, 100]]);
  for (const d of [0, 1, 30, 50, 70, 99]) eq([T1, T2].filter((a) => G.contains(a, 500, d, d)).length, 1, `diagonal point ${d}`);
  // (50, 50) in T1: the edge (100,0)-(100,100) is crossed (0 <= 50 < 100 and 100 > 50); the diagonal gives x = 0 + 100 * 50 / 100 = 50 and 50 < 50 is false: one crossing, inside
  eq(G.contains(T1, 500, 50, 50), true);
  eq(G.contains(T2, 500, 50, 50), false);
});

add("point in shape: a point on a vertex or an edge follows the half-open rule", () => {
  const sq = still("sq", S(0, 0, 100, 100));
  // 0 <= x < 100, 0 <= y < 100: the corner (0, 0) is inside, the other three corners are outside; left and upper edge inside, right and lower edge outside
  const table = [[0, 0, true], [100, 0, false], [100, 100, false], [0, 100, false], [50, 0, true], [50, 100, false], [0, 50, true], [100, 50, false], [99.5, 99.5, true], [-0.5, 50, false]];
  for (const [x, y, want] of table) eq(G.contains(sq, 500, x, y), want, `(${x}, ${y})`);
  eq(G.pointInPolygon(S(0, 0, 100, 100), 0, 0), true);
  eq(G.pointInPolygon(S(0, 0, 100, 100), 100, 100), false);
});

add("point in shape: the corner order does not matter for a rectangle", () => {
  const cw = [[0, 0], [100, 0], [100, 100], [0, 100]];
  const ccw = [[0, 0], [0, 100], [100, 100], [100, 0]];
  for (const [x, y] of [[0, 0], [100, 0], [50, 100], [0, 50], [100, 50], [50, 50], [150, 50]]) eq(G.pointInPolygon(cw, x, y), G.pointInPolygon(ccw, x, y), `(${x}, ${y})`);
});

add("point in shape: a shape without area contains nothing (and does not crash), also while it grows", () => {
  const flat = [still("h", [[0, 0], [50, 0], [100, 0]]), still("v", [[0, 0], [0, 50], [0, 100]]), still("d", [[0, 0], [50, 50], [100, 100]]),
    still("p", [[5, 5], [5, 5], [5, 5]]), still("t", [[0, 0], [0, 0], [100, 100]])];
  for (const a of flat) {
    for (const [x, y] of [[50, 0], [50, 50], [30, 30], [20, 30], [0, 50], [5, 5], [75, 75], [100, 100], [60, 10]]) eq(G.contains(a, 500, x, y), false, `${a.id} (${x}, ${y})`);
  }
  // at t = 500 the shape is x 0..100, y 0..50 (the mix of the flat line y = 0 and the square)
  const grow = deepFreeze(area("grow", [[0, [[0, 0], [100, 0], [100, 0], [0, 0]]], [1000, S(0, 0, 100, 100)]]));
  eq(at(grow, 500).points, [[0, 0], [100, 0], [100, 50], [0, 50]]);
  eq(G.contains(grow, 500, 50, 25), true);
  eq(G.contains(grow, 500, 50, 75), false);
  // fewer than 3 corners, or a position that is not a number
  eq(G.pointInPolygon([[0, 0], [1, 1]], 0, 0), false);
  eq(G.pointInPolygon(S(0, 0, 10, 10), NaN, 5), false);
});

add("point in shape: concave shapes (an L and a U)", () => {
  // an L: the bar x 0..40 over the whole height 0..100 and the arm 40..100 x 0..40
  const L = still("L", [[0, 0], [100, 0], [100, 40], [40, 40], [40, 100], [0, 100]]);
  const cases1 = [[20, 70, true], [70, 70, false], [70, 20, true], [50, 40, false] /* on the lower edge of the arm */, [20, 40, true], [40, 70, false] /* on the bar's right edge */,
    [39.5, 70, true], [100, 20, false], [99.5, 20, true], [70, 39.5, true], [70, 99, false]];
  for (const [x, y, want] of cases1) eq(G.contains(L, 500, x, y), want, `L (${x}, ${y})`);
  // a U: two arms x 0..30 and 70..100 down to y 70, a base y 70..100
  const U = still("U", [[0, 0], [30, 0], [30, 70], [70, 70], [70, 0], [100, 0], [100, 100], [0, 100]]);
  for (const [x, y, want] of [[10, 30, true], [90, 30, true], [50, 30, false], [50, 85, true], [50, 69.5, false], [50, 70, true]]) eq(G.contains(U, 500, x, y), want, `U (${x}, ${y})`);
});

add("point in shape: self-intersecting shapes are read by the even-odd rule", () => {
  const bow = still("bow", [[0, 0], [100, 100], [100, 0], [0, 100]]);          // the two diagonals cross at (50, 50): two triangles, left and right
  // (10, 50): the ray towards +x meets the diagonal (x = 50), the right edge (x = 100) and the other diagonal (x = 50): 3 crossings, inside.
  // (50, 10): the first diagonal is at x = 10 (behind), the right edge counts, the second diagonal is at x = 90: 2 crossings, outside.
  for (const [x, y, want] of [[10, 50, true], [90, 50, true], [50, 10, false], [50, 90, false]]) eq(G.contains(bow, 500, x, y), want, `bow (${x}, ${y})`);
  // a five-pointed star drawn in one stroke: the points of the star are inside, the pentagon in the middle is crossed twice: outside
  const cx = 500;
  const cy = 500;
  const r = 300;
  const c = [0, 1, 2, 3, 4].map((k) => [cx + r * Math.sin(2 * Math.PI * k / 5), cy - r * Math.cos(2 * Math.PI * k / 5)]);
  const star = still("star", [c[0], c[2], c[4], c[1], c[3]]);
  eq(G.contains(star, 500, cx, cy), false, "the middle");
  eq(G.contains(star, 500, cx, cy - 0.9 * r), true, "near the top point");
  eq(G.contains(star, 500, cx + 0.9 * r * Math.sin(2 * Math.PI * 2 / 5), cy - 0.9 * r * Math.cos(2 * Math.PI * 2 / 5)), true, "near another point");
});

add("point in shape: neighbours that share a slanted edge never count a point twice or lose it (even one step either side of the edge)", () => {
  // triangle A runs along the edge P -> Q, triangle B along Q -> P, on opposite sides of it. A point exactly on the edge, or one ulp to either side, is in exactly one of
  // them, because both compute x = x_low + dx * (y - y_low) / dy from the LOWER end of the edge. The same trial as tests/test_aoi.py (600 edges, 3 points each).
  const rnd = seeded(10);
  const r1 = (v) => Math.round(v * 10) / 10;
  let trials = 0;
  for (let i = 0; i < 600; i++) {
    const P = [r1(rnd() * 50), r1(rnd() * 50)];
    const Q = [r1(50 + rnd() * 50), r1(50 + rnd() * 50)];
    const mid = [(P[0] + Q[0]) / 2, (P[1] + Q[1]) / 2];
    const len = Math.hypot(Q[0] - P[0], Q[1] - P[1]);
    const nx = -(Q[1] - P[1]) / len;
    const ny = (Q[0] - P[0]) / len;
    const A = [P, Q, [mid[0] + 40 * nx, mid[1] + 40 * ny]];
    const B = [Q, P, [mid[0] - 40 * nx, mid[1] - 40 * ny]];
    const [[x1, y1], [x2, y2]] = P[1] < Q[1] ? [P, Q] : [Q, P];
    const y = y1 + (0.1 + 0.8 * rnd()) * (y2 - y1);
    const x = x1 + (x2 - x1) * (y - y1) / (y2 - y1);
    for (const px of [x, nextDown(x), nextUp(x)]) {
      ok(G.pointInPolygon(A, px, y) !== G.pointInPolygon(B, px, y), `edge ${show(P)} -> ${show(Q)}, point ${px}: exactly one of the two triangles must hold it`);
      trials++;
    }
  }
  eq(trials, 1800);
});

add("point in shape: areasAt lists the areas that hold a point at a time, in document order", () => {
  const doc = deepFreeze(docOf([still("aaaa", S(0, 0, 100, 100)), still("bbbb", S(50, 50, 150, 150)), area("cccc", [[0, S(0, 0, 100, 100)], [100, S(0, 0, 100, 100)]])]));
  eq(G.areasAt(doc, 50, 75, 75), ["aaaa", "bbbb", "cccc"], "all three overlap there");
  eq(G.areasAt(doc, 50, 25, 25), ["aaaa", "cccc"]);
  eq(G.areasAt(doc, 500, 25, 25), ["aaaa"], "cccc ended at 100");
  eq(G.areasAt(doc, 50, 500, 500), []);
});

add("hit test of a corner: the nearest corner within the radius, the first of two equally near ones", () => {
  const shape = [[10, 10], [100, 10], [100, 100], [10, 100]];
  eq(G.hitTestVertex(shape, [12, 11], 6), 0);
  eq(G.hitTestVertex(shape, [50, 50], 6), -1);
  eq(G.hitTestVertex(shape, [97, 104], 6), 2);                      // distance 5: inside the radius 6
  eq(G.hitTestVertex(shape, [97, 108], 6), -1);                     // distance 8.54
  const close = [[0, 0], [4, 0], [10, 10]];
  eq(G.hitTestVertex(close, [3, 0], 5), 1, "distances 3 and 1: the nearer");
  eq(G.hitTestVertex(close, [6, 0], 2), 1, "distance 2 to corner 1");
  const spread = [[0, 0], [100, 100], [200, 0]];
  eq(G.hitTestVertex(spread, [6, 0], 6), 0, "a distance of exactly the radius counts");
  eq(G.hitTestVertex(spread, [6, 0], 5.99), -1, "and a little more does not");
  eq(G.hitTestVertex(close, [2, 0], 5), 0, "two equally near: the first");
  eq(G.hitTestVertex([], [0, 0], 5), -1);
  eq(G.hitTestVertex(close, [NaN, 0], 5), -1);
});

add("distance to the outline: perpendicular to an edge, or to the nearer end", () => {
  const sq = S(0, 0, 100, 100);
  eq(G.distanceToOutline(sq, [50, 10]), 10);
  eq(G.distanceToOutline(sq, [50, 0]), 0);
  eq(G.distanceToOutline(sq, [130, 140]), 50, "beyond a corner: the distance to the corner (30, 40 -> 50)");
  eq(G.distanceToOutline([[5, 5], [5, 5], [5, 5]], [8, 9]), 5, "a shape that is one point");
});

add("flat shapes are recognised: corners on one line, or on one point", () => {
  eq(G.isFlat([[0, 0], [50, 0], [100, 0]]), true);
  eq(G.isFlat([[0, 0], [50, 50], [100, 100]]), true);
  eq(G.isFlat([[5, 5], [5, 5], [5, 5]]), true);
  eq(G.isFlat([[0, 0], [100, 0], [100, 0.4]]), true, "all within half a pixel of the line");
  eq(G.isFlat([[0, 0], [100, 0], [100, 1]]), false);
  eq(G.isFlat(S(0, 0, 10, 10)), false);
  eq(G.isFlat([[0, 0], [10, 10]]), true, "fewer than 3 corners");
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 4. finding keyframes
// ---------------------------------------------------------------------------------------------------------------------------------
add("keyframes: nearest in time (ties to the earlier one), exact lookup by rounded time, previous and next", () => {
  const a = deepFreeze(area("n", [[0, S(0, 0, 10, 10)], [100, S(0, 0, 10, 10)], [1100, S(0, 0, 10, 10)]]));
  const idx = (t) => G.nearestKeyframe(a, t).index;
  eq(idx(40), 0);                                                   // |40 - 0| = 40 < |100 - 40| = 60
  eq(idx(60), 1);                                                   // 60 vs 40
  eq(idx(50), 0, "a tie goes to the earlier");
  eq(idx(-5), 0);
  eq(idx(5000), 2);
  eq(idx(600), 1, "|600 - 100| = |1100 - 600| = 500: the earlier");
  eq(G.nearestKeyframe(a, 40).dtMs, 40);
  eq(G.nearestKeyframe(a, 1300).dtMs, 200);
  eq(G.nearestKeyframe({ keyframes: [] }, 5), null);
  // a keyframe set at the showing frame 1 of a 30 fps clip is found again with that frame's stamp
  const b = deepFreeze(area("b", [[33.333, S(0, 0, 10, 10)], [66.667, S(0, 0, 10, 10)]]));
  eq(G.keyframeIndexAt(b, 1000 / 30), 0);
  eq(G.keyframeIndexAt(b, 2000 / 30), 1);
  eq(G.keyframeIndexAt(b, 50), -1);
  eq(G.prevKeyframeMs(b, 2000 / 30), 33.333);
  eq(G.prevKeyframeMs(b, 1000 / 30), null);
  eq(G.nextKeyframeMs(b, 1000 / 30), 66.667);
  eq(G.nextKeyframeMs(b, 2000 / 30), null);
  eq(G.nextKeyframeMs(b, 0), 33.333);
  // shapeAt itself does no rounding: at the raw stamp 33.3333... the area is not yet at its keyframe's own instant, so a caller passes roundMs(stamp)
  eq(at(b, 1000 / 30).exact, false, "unrounded");
  eq(at(b, G.roundMs(1000 / 30)).exact, true, "rounded");
});

add("keyframes: the frame to show for a keyframe time (at or after, at or before)", () => {
  const frames = [0, 33.333, 66.667, 100];
  eq(G.frameAtOrAfter(frames, 40), 2);
  eq(G.frameAtOrAfter(frames, 33.333), 1);
  eq(G.frameAtOrAfter(frames, 1000), 3, "none later: the last");
  eq(G.frameAtOrAfter(frames, -5), 0);
  eq(G.frameAtOrBefore(frames, 40), 1);
  eq(G.frameAtOrBefore(frames, -5), 0);
  eq(G.frameAtOrBefore(frames, 100), 3);
  eq(G.frameAtOrAfter([], 5), -1);
  eq(G.frameAtOrBefore([], 5), -1);
  eq(G.frameAtOrAfter(new Float64Array(frames), 40), 2, "typed arrays work");
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 5. the edits
// ---------------------------------------------------------------------------------------------------------------------------------
const rngDigits = () => {
  // floor(v * 16) for these values is 0, 1, 2, ... 15
  const v = [0.0, 0.07, 0.13, 0.2, 0.26, 0.32, 0.38, 0.45, 0.5, 0.57, 0.63, 0.7, 0.76, 0.82, 0.88, 0.95];
  let n = 0;
  return () => v[n++ % 16];
};

add("edit finishArea: rounds, drops a double click's repeated corner, makes id and label, one keyframe at the rounded time", () => {
  const d0 = frozenDoc();
  const d1 = sound(G.finishArea(d0, { t_ms: 33.33333333333333, points: [[100.04, 200.06], [300, 200], [300, 400], [300, 400], [100.04, 200.06]], rng: rngDigits() }));
  // 100.04 -> 100, 200.06 -> 200.1; the repeated (300, 400) and the closing copy of the first corner are dropped; the id is the digits 0..7
  eq(d1.areas, [{ id: "01234567", label: "Area 1", keyframes: [{ t_ms: 33.333, gap_after: false, points: [[100, 200.1], [300, 200], [300, 400]] }] }]);
  eq(d0.areas.length, 0, "the input is not changed");
  eq(d1.revision, 3);
  eq(d1.scene_px, [1600, 1200]);
  // corners far outside the picture are held at the limits the server accepts (x -1600..3200, y -1200..2400)
  const d2 = G.finishArea(d0, { id: "abcd", label: "Far", t_ms: 0, points: [[4000, -2000], [0, 0], [100, 2600]] });
  eq(d2.areas[0].keyframes[0].points, [[3200, -1200], [0, 0], [100, 2400]]);
  // given a label, the label is cleaned
  eq(G.finishArea(d0, { id: "abcd", label: "  Shop window  ", t_ms: 5, points: S(0, 0, 10, 10) }).areas[0].label, "Shop window");
});

add("edit finishArea: refuses what cannot be an area, in plain words", () => {
  const d0 = frozenDoc();
  refused(() => G.finishArea(d0, { t_ms: 0, points: [[0, 0], [10, 10]] }), "too_few_points", "at least 3 corners");
  refused(() => G.finishArea(d0, { t_ms: 0, points: [[0, 0], [10, 10], [10, 10], [0, 0]] }), "too_few_points", "at least 3 corners");   // 2 distinct after cleaning
  refused(() => G.finishArea(d0, { t_ms: 0, points: [] }), "too_few_points");
  const circle = (n) => Array.from({ length: n }, (_, k) => [800 + 300 * Math.cos(2 * Math.PI * k / n), 600 + 300 * Math.sin(2 * Math.PI * k / n)]);
  refused(() => G.finishArea(d0, { t_ms: 0, points: circle(25) }), "too_many_points", "at most 24");
  eq(G.finishArea(d0, { t_ms: 0, points: circle(24) }).areas[0].keyframes[0].points.length, 24, "24 corners are fine");
  eq(G.finishArea(d0, { t_ms: 0, points: circle(3) }).areas[0].keyframes[0].points.length, 3, "3 corners are fine");
  refused(() => G.finishArea(d0, { t_ms: 0, points: [[0, 0], [50, 0], [100, 0]] }), "flat", "on one line");
  refused(() => G.finishArea(d0, { t_ms: NaN, points: S(0, 0, 10, 10) }), "bad_time");
  refused(() => G.finishArea(d0, { t_ms: 0, points: [[0, 0], [NaN, 5], [10, 10]] }), "bad_point");
  refused(() => G.finishArea(frozenDoc([area("abcd", [[0, S(0, 0, 10, 10)]])]), { id: "abcd", t_ms: 0, points: S(0, 0, 10, 10) }), "duplicate_id");
  // the 31st area
  const thirty = frozenDoc(Array.from({ length: 30 }, (_, k) => area(`id${String(k).padStart(2, "0")}`, [[0, S(0, 0, 10, 10)]])));
  refused(() => G.finishArea(thirty, { t_ms: 0, points: S(0, 0, 10, 10) }), "too_many_areas", "30 areas");
});

add("edit: default labels are Area 1, Area 2, ... (the first number nobody uses)", () => {
  eq(G.defaultLabel(frozenDoc()), "Area 1");
  eq(G.defaultLabel(frozenDoc([area("aaaa", [[0, S(0, 0, 9, 9)]], "Area 1")])), "Area 2");
  eq(G.defaultLabel(frozenDoc([area("aaaa", [[0, S(0, 0, 9, 9)]], "Area 2")])), "Area 1");
  eq(G.defaultLabel(frozenDoc([area("aaaa", [[0, S(0, 0, 9, 9)]], "Area 1"), area("bbbb", [[0, S(0, 0, 9, 9)]], "Area 3")])), "Area 2");
});

add("edit: ids are 8 random hex characters, never taken, never UUID-shaped", () => {
  eq(G.newAreaId(rngDigits(), []), "01234567");
  eq(G.newAreaId(rngDigits(), ["01234567"]), "89abcdef", "the next draw when the first is taken");
  const rnd = seeded(77);
  const seen = new Set();
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  for (let i = 0; i < 2000; i++) {
    const id = G.newAreaId(rnd, []);
    ok(/^[0-9a-f]{8}$/.test(id) && G.ID_PATTERN.test(id), `shape of ${id}`);
    ok(!uuid.test(id) && !id.includes("-"), "not UUID-shaped");
    seen.add(id);
  }
  ok(seen.size > 1990, "random enough");
  let thrown = false;
  try { G.newAreaId(() => 0, ["00000000"]); } catch (e) { thrown = true; }
  ok(thrown, "an impossible request is an error, not an endless loop");
});

add("edit moveVertex: on an existing keyframe, only that corner of that keyframe changes", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]])]);
  const d = sound(G.moveVertex(base, "aaaa", 1000, 2, [350.04, 120.06]));
  const a = areaIn(d, "aaaa");
  eq(a.keyframes[1].points, [[200, 0], [300, 0], [350, 120.1], [200, 100]]);       // 350.04 -> 350, 120.06 -> 120.1
  ok(a.keyframes[0] === areaIn(base, "aaaa").keyframes[0], "the other keyframe is shared, not copied");
  eq(areaIn(base, "aaaa").keyframes[1].points[2], [300, 100], "the old document is unchanged");
  ok(G.moveVertex(base, "aaaa", 1000, 2, [300, 100]) === base, "moving a corner to where it is changes nothing: the same document");
});

add("edit moveVertex: between two keyframes a keyframe is made with the shape as it is, so the outline does not jump", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]])]);
  // at t = 500 the shape is x 100..200 (worked out above). Grabbing corner 0 and not moving it makes a keyframe with exactly that shape:
  const same = sound(G.moveVertex(base, "aaaa", 500, 0, [100, 0]));
  eq(times(areaIn(same, "aaaa")), [0, 500, 1000]);
  eq(areaIn(same, "aaaa").keyframes[1].points, [[100, 0], [200, 0], [200, 100], [100, 100]]);
  for (const t of [0, 100, 250, 499, 500, 501, 750, 1000]) eq(at(areaIn(same, "aaaa"), t).points, at(areaIn(base, "aaaa"), t).points, `the outline at ${t} is the same`);
  // now really move it: corner 0 to (90, 10)
  const moved = sound(G.moveVertex(base, "aaaa", 500, 0, [90, 10]));
  eq(areaIn(moved, "aaaa").keyframes[1], { t_ms: 500, gap_after: false, points: [[90, 10], [200, 0], [200, 100], [100, 100]] });
  // the frame stamp is rounded to the stored time: 500.0004 is the keyframe at 500
  eq(times(areaIn(G.moveVertex(base, "aaaa", 500.0004, 0, [90, 10]), "aaaa")), [0, 500, 1000]);
  // a second move at the same time changes that keyframe, it does not make another
  const again = G.moveVertex(moved, "aaaa", 500.0004, 1, [210, 5]);
  eq(times(areaIn(again, "aaaa")), [0, 500, 1000]);
  eq(areaIn(again, "aaaa").keyframes[1].points, [[90, 10], [210, 5], [200, 100], [100, 100]]);
  refused(() => G.moveVertex(base, "aaaa", 500, 4, [1, 1]), "bad_vertex");
  refused(() => G.moveVertex(base, "aaaa", 500, -1, [1, 1]), "bad_vertex");
  refused(() => G.moveVertex(base, "aaaa", 500, 0, [NaN, 1]), "bad_point");
  refused(() => G.moveVertex(base, "zzzz", 500, 0, [1, 1]), "unknown_area");
  // dragged far outside the picture: held at the limit
  eq(areaIn(G.moveVertex(base, "aaaa", 1000, 0, [99999, -99999]), "aaaa").keyframes[1].points[0], [3200, -1200]);
});

add("edit moveVertex: where the area is absent (before, after, in a gap) a keyframe is made from the NEAREST keyframe's shape", () => {
  const base = frozenDoc([area("aaaa", [[500, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]])]);
  // after the last keyframe: a new last keyframe at 2000 copying the shape of 1000, with corner 1 moved; the area now stretches from 1000 to 2000 (extended)
  const after = sound(G.moveVertex(base, "aaaa", 2000, 1, [310, 10]));
  eq(areaIn(after, "aaaa").keyframes[2], { t_ms: 2000, gap_after: false, points: [[200, 0], [310, 10], [300, 100], [200, 100]] });
  eq(flags(areaIn(after, "aaaa")), [false, false, false]);
  eq(at(areaIn(after, "aaaa"), 1500).present, true);
  // before the first keyframe: a new first keyframe at 100 copying the shape of 500
  const before = sound(G.moveVertex(base, "aaaa", 100, 3, [0, 90]));
  eq(times(areaIn(before, "aaaa")), [100, 500, 1000]);
  eq(areaIn(before, "aaaa").keyframes[0].points, [[0, 0], [100, 0], [100, 100], [0, 90]]);
  // in a gap: kf 0 (gap) ... kf 1000. At 400 the nearest is the keyframe at 0 (distance 400 against 600); at 700 it is the keyframe at 1000
  const gapped = frozenDoc([area("gggg", [[0, S(0, 0, 100, 100), true], [1000, S(200, 0, 300, 100)], [2000, S(200, 0, 300, 100)]])]);
  const near0 = sound(G.moveVertex(gapped, "gggg", 400, 0, [5, 5]));
  eq(areaIn(near0, "gggg").keyframes[1], { t_ms: 400, gap_after: false, points: [[5, 5], [100, 0], [100, 100], [0, 100]] });
  eq(flags(areaIn(near0, "gggg")), [true, false, false, false], "the mark on the first keyframe stays: the gap is only shorter now (0..400 stays out of view)");
  eq(G.presenceRuns(areaIn(near0, "gggg")), [[0, 0], [400, 2000]]);
  const near1 = sound(G.addKeyframe(gapped, "gggg", 700));
  eq(areaIn(near1, "gggg").keyframes[1].points, S(200, 0, 300, 100), "copied from the keyframe at 1000");
  eq(G.presenceRuns(areaIn(near1, "gggg")), [[0, 0], [700, 2000]]);
});

add("edit addKeyframe: inside the span the shape is kept exactly; an existing keyframe is not made twice", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)], [2000, S(0, 0, 100, 100)]])]);
  const d = sound(G.addKeyframe(base, "aaaa", 1500));
  // 1500 lies between 1000 (x0 = 200) and 2000 (x0 = 0): f = 0.5: x0 = 100, x1 = 200
  eq(areaIn(d, "aaaa").keyframes[2], { t_ms: 1500, gap_after: false, points: [[100, 0], [200, 0], [200, 100], [100, 100]] });
  for (const t of [0, 400, 1000, 1250, 1500, 1750, 2000]) eq(at(areaIn(d, "aaaa"), t).points, at(areaIn(base, "aaaa"), t).points, `the outline at ${t}`);
  ok(G.addKeyframe(base, "aaaa", 1000) === base, "a keyframe at that time exists: the same document");
  ok(G.addKeyframe(base, "aaaa", 1000.0004) === base, "also for a time that rounds to it");
});

add("edit addKeyframe: extend past the last keyframe, and come back after a gap", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]])]);
  // EXTEND: a keyframe at 3000 (copy of the nearest, the one at 1000): the area now stays in view until 3000, in the shape of 1000
  const ext = sound(G.addKeyframe(base, "aaaa", 3000));
  eq(times(areaIn(ext, "aaaa")), [0, 1000, 3000]);
  eq(G.presenceRuns(areaIn(ext, "aaaa")), [[0, 3000]]);
  eq(at(areaIn(ext, "aaaa"), 2000).points, S(200, 0, 300, 100));
  eq(at(areaIn(base, "aaaa"), 2000).present, false, "it was absent before");
  // COME BACK: the same with { afterGap: true }: the keyframe at 1000 now says the area left, and the new one at 3000 brings it back
  const back = sound(G.addKeyframe(base, "aaaa", 3000, { afterGap: true }));
  eq(times(areaIn(back, "aaaa")), [0, 1000, 3000]);
  eq(flags(areaIn(back, "aaaa")), [false, true, false]);
  eq(G.presenceRuns(areaIn(back, "aaaa")), [[0, 1000], [3000, 3000]]);
  eq(at(areaIn(back, "aaaa"), 2000).where, "gap");
  eq(at(areaIn(back, "aaaa"), 3000).present, true);
  eq(at(areaIn(back, "aaaa"), 3000).points, S(200, 0, 300, 100));
  // then a second keyframe makes the second run longer than one instant
  const second = sound(G.addKeyframe(back, "aaaa", 4000));
  eq(G.presenceRuns(areaIn(second, "aaaa")), [[0, 1000], [3000, 4000]]);
  // afterGap on a keyframe that is there already marks the one before it
  const marked = sound(G.addKeyframe(ext, "aaaa", 3000, { afterGap: true }));
  eq(flags(areaIn(marked, "aaaa")), [false, true, false]);
  ok(G.addKeyframe(marked, "aaaa", 3000, { afterGap: true }) === marked, "and a second time changes nothing");
  // afterGap with no keyframe before it (a new first keyframe) has nothing to mark
  eq(flags(areaIn(G.addKeyframe(base, "aaaa", -500, { afterGap: true }), "aaaa")), [false, false, false]);
});

add("edit sameShapeForStretch: the shape for the whole stretch, keyframes at both ends, the ones between removed", () => {
  const S1 = S(0, 0, 100, 100);
  const S2 = S(10, 10, 110, 110);
  const S3 = S(20, 20, 120, 120);
  const S4 = S(30, 30, 130, 130);
  const base = frozenDoc([area("aaaa", [[0, S1], [500, S2], [2000, S3], [4000, S4]])]);
  // the stretch 1000..3000, the shape of the frame at 2000 (the keyframe S3): keyframes 0 and 500 (before) and 4000 (after) stay, the one at 2000 goes
  const d = sound(G.sameShapeForStretch(base, "aaaa", 1000, 3000, 2000));
  eq(times(areaIn(d, "aaaa")), [0, 500, 1000, 3000, 4000]);
  eq(areaIn(d, "aaaa").keyframes[2].points, S3);
  eq(areaIn(d, "aaaa").keyframes[3].points, S3);
  for (const t of [1000, 1500, 2000, 2999, 3000]) eq(at(areaIn(d, "aaaa"), t).points, S3, `exactly that shape at ${t}`);
  // one keyframe made at the first click, then the button: keyframes at the ends of the stretch 0..10000
  const one = frozenDoc([area("bbbb", [[2000, S1]])]);
  const w = sound(G.sameShapeForStretch(one, "bbbb", 0, 10000, 2000));
  eq(times(areaIn(w, "bbbb")), [0, 10000]);
  eq(G.presenceRuns(areaIn(w, "bbbb")), [[0, 10000]]);
  eq(at(areaIn(w, "bbbb"), 5000).points, S1);
  eq(G.definedAtOneMomentOnly(areaIn(one, "bbbb")), true);
  eq(G.definedAtOneMomentOnly(areaIn(w, "bbbb")), false, "no longer 'defined at one moment only'");
  // where the area is absent at atMs, the NEAREST keyframe's shape is used (10000 is nearer to 4000 than to 0)
  eq(areaIn(G.sameShapeForStretch(base, "aaaa", 8000, 9000, 10000), "aaaa").keyframes.slice(-2).map((k) => k.points), [S4, S4]);
  // one moment: start and end are the same
  eq(times(areaIn(G.sameShapeForStretch(base, "aaaa", 1000, 1000.0004, 2000), "aaaa")), [0, 500, 1000, 2000, 4000], "one moment: only a keyframe at exactly that time would go");
  refused(() => G.sameShapeForStretch(base, "aaaa", 3000, 1000), "bad_stretch");
  refused(() => G.sameShapeForStretch(base, "aaaa", NaN, 1000), "bad_time");
  // the stretch ends are rounded like every time
  eq(times(areaIn(G.sameShapeForStretch(base, "aaaa", 1000.0003, 3000.0004, 2000), "aaaa")), [0, 500, 1000, 3000, 4000]);
});

add("edit setGapAfter: the area leaves the picture after this frame", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)], [2000, S(0, 0, 100, 100)]])]);
  const d = sound(G.setGapAfter(base, "aaaa", 1000, true));
  eq(flags(areaIn(d, "aaaa")), [false, true, false]);
  eq(G.presenceRuns(areaIn(d, "aaaa")), [[0, 1000], [2000, 2000]]);
  eq(at(areaIn(d, "aaaa"), 1500).where, "gap");
  ok(G.setGapAfter(d, "aaaa", 1000, true) === d, "already marked: the same document");
  // between two keyframes: a keyframe is made at 500 with the shape as it is (x 100..200 at t = 500), then marked
  const mid = sound(G.setGapAfter(base, "aaaa", 500, true));
  eq(times(areaIn(mid, "aaaa")), [0, 500, 1000, 2000]);
  eq(areaIn(mid, "aaaa").keyframes[1], { t_ms: 500, gap_after: true, points: [[100, 0], [200, 0], [200, 100], [100, 100]] });
  eq(G.presenceRuns(areaIn(mid, "aaaa")), [[0, 500], [1000, 2000]]);
  // clearing the mark
  const cleared = sound(G.setGapAfter(d, "aaaa", 1000, false));
  eq(flags(areaIn(cleared, "aaaa")), [false, false, false]);
  ok(G.setGapAfter(base, "aaaa", 1000, false) === base, "clearing a mark that is not there changes nothing");
  refused(() => G.setGapAfter(base, "aaaa", 700, false), "no_keyframe", "no keyframe");
  // the last keyframe: nothing follows it
  refused(() => G.setGapAfter(base, "aaaa", 2000, true), "last_keyframe", "last keyframe");
  // not in view at this frame
  refused(() => G.setGapAfter(base, "aaaa", 3000, true), "not_in_view", "not in view");
  refused(() => G.setGapAfter(base, "aaaa", -1, true), "not_in_view");
});

add("edit removeKeyframe: an area keeps one keyframe, and a gap does not close by itself", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100), true], [2000, S(0, 0, 100, 100)]])]);
  // removing the keyframe at 1000, which carried the mark: the mark moves to the keyframe before it, the gap stays
  const d = sound(G.removeKeyframe(base, "aaaa", 1000));
  eq(times(areaIn(d, "aaaa")), [0, 2000]);
  eq(flags(areaIn(d, "aaaa")), [true, false]);
  eq(G.presenceRuns(areaIn(d, "aaaa")), [[0, 0], [2000, 2000]]);
  // removing the first or an unmarked one is plain
  eq(times(areaIn(G.removeKeyframe(base, "aaaa", 0), "aaaa")), [1000, 2000]);
  eq(flags(areaIn(G.removeKeyframe(base, "aaaa", 0), "aaaa")), [true, false]);
  // removing the last one: the one before it becomes the last, and its mark goes (nothing follows)
  const last = sound(G.removeKeyframe(base, "aaaa", 2000));
  eq(times(areaIn(last, "aaaa")), [0, 1000]);
  eq(flags(areaIn(last, "aaaa")), [false, false]);
  // by the time of the showing frame, rounded
  eq(times(areaIn(G.removeKeyframe(base, "aaaa", 999.9996), "aaaa")), [0, 2000]);
  refused(() => G.removeKeyframe(base, "aaaa", 500), "no_keyframe");
  refused(() => G.removeKeyframe(frozenDoc([area("one1", [[0, S(0, 0, 9, 9)]])]), "one1", 0), "only_keyframe", "only keyframe");
});

add("edit renameArea: cleaned like the server cleans it, counted in code points", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 9, 9)]], "Old")]);
  const label = (text) => areaIn(G.renameArea(base, "aaaa", text), "aaaa").label;
  eq(label("  Shop window  "), "Shop window");
  eq(label("a\tb\nc"), "abc", "control characters go");
  eq(label(`x${String.fromCodePoint(0x202e)}y${String.fromCodePoint(0x200f)}z`), "xyz", "characters that change the direction of the text go");
  eq(label(`a${String.fromCodePoint(0x200d)}b`), `a${String.fromCodePoint(0x200d)}b`, "a zero-width joiner stays (emoji sequences need it)");
  eq(label("   "), "", "spaces only: no name");
  eq(label(String.fromCodePoint(0x200b, 0x200b)), "", "zero-width characters only: no name");
  eq(label(""), "");
  eq(label("a".repeat(61)), "a".repeat(60));
  const face = String.fromCodePoint(0x1f600);
  eq(label(face.repeat(60)), face.repeat(60), "60 emoji are 60 characters (120 units of text in JavaScript)");
  eq(label(face.repeat(61)), face.repeat(60));
  eq(label("ab" + String.fromCharCode(0xd800) + "cd"), "ab" + String.fromCodePoint(0xfffd) + "cd", "a lone half of a pair is replaced");
  ok(G.renameArea(base, "aaaa", "Old") === base, "the same label: the same document");
  ok(G.renameArea(base, "aaaa", "  Old ") === base, "also after cleaning");
  refused(() => G.renameArea(base, "zzzz", "x"), "unknown_area");
  eq(G.displayName(""), "(no label)");
  eq(G.displayName("   "), "(no label)");
  eq(G.displayName("Door"), "Door");
});

add("edit deleteArea and addArea", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 9, 9)]]), area("bbbb", [[0, S(0, 0, 9, 9)]])]);
  const d = G.deleteArea(base, "aaaa");
  eq(d.areas.map((a) => a.id), ["bbbb"]);
  ok(d.areas[0] === base.areas[1], "the other area is shared");
  eq(base.areas.length, 2, "the old document keeps both");
  refused(() => G.deleteArea(base, "zzzz"), "unknown_area");
  // addArea: a complete area; an unusable one is refused with the sentence of the server's rule
  const added = G.addArea(d, { id: "cccc", label: "C", keyframes: [kf(5, S(0, 0, 9, 9), true)] });
  eq(added.areas[1].keyframes[0].gap_after, false, "the last keyframe has no mark");
  refused(() => G.addArea(d, { id: "bbbb", label: "X", keyframes: [kf(5, S(0, 0, 9, 9))] }), "duplicate_id");
  refused(() => G.addArea(d, { id: "CCCC", label: "X", keyframes: [kf(5, S(0, 0, 9, 9))] }), "invalid", "no valid id");
  refused(() => G.addArea(d, { id: "dddd", label: "X", keyframes: [] }), "invalid", "no keyframes");
  refused(() => G.addArea(d, { id: "dddd", label: "X", keyframes: [kf(5, S(0, 0, 9, 9)), kf(5, S(0, 0, 9, 9))] }), "invalid", "time order");
  refused(() => G.addArea(d, { id: "dddd", label: "X", keyframes: [kf(5, S(0, 0, 9, 9)), kf(6, [[0, 0], [9, 0], [9, 9]])] }), "invalid", "same number of corners");
});

add("edit: every edit leaves the input untouched and shares what it did not change", () => {
  const base = frozenDoc([area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]]), area("bbbb", [[0, S(5, 5, 50, 50)]])]);
  const edits = [
    (d) => G.moveVertex(d, "aaaa", 500, 0, [1, 2]), (d) => G.addKeyframe(d, "aaaa", 3000, { afterGap: true }), (d) => G.sameShapeForStretch(d, "aaaa", 0, 5000, 0),
    (d) => G.setGapAfter(d, "aaaa", 0, true), (d) => G.removeKeyframe(d, "aaaa", 0), (d) => G.renameArea(d, "aaaa", "N"), (d) => G.deleteArea(d, "aaaa"),
    (d) => G.finishArea(d, { t_ms: 1, points: S(0, 0, 9, 9) }),
  ];
  for (const e of edits) {
    const out = e(base);                                          // would throw if it changed the frozen input
    ok(out !== base, "a new document");
    ok(areaIn(out, "bbbb") ? areaIn(out, "bbbb") === base.areas[1] : true, "the untouched area is shared");
    sound(out);
  }
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 6. colors (view state, never in the document)
// ---------------------------------------------------------------------------------------------------------------------------------
add("colors: a stable default per id, the next unused one, and a pure setColor on a map", () => {
  const keys = G.PALETTE.map((c) => c.key);
  eq(keys.length, 8);
  eq(new Set(keys).size, 8);
  for (const c of G.PALETTE) ok(/^#[0-9a-f]{6}$/.test(c.light) && /^#[0-9a-f]{6}$/.test(c.dark) && c.name, `palette entry ${c.key}`);
  ok(keys.includes(G.defaultColorKey("ab12cd34")));
  eq(G.defaultColorKey("ab12cd34"), G.defaultColorKey("ab12cd34"), "the same id, the same color");
  // the first areas get different colors, in the order of the palette; when all eight are used the least used one (the first) comes again
  eq(G.firstUnusedColor({}, []), "orange");
  eq(G.firstUnusedColor({ a: "orange" }, ["a"]), "sky");
  eq(G.firstUnusedColor({ a: "orange", b: "sky" }, ["a", "b"]), "green");
  const all = Object.fromEntries(keys.map((k, i) => [`id${i}`, k]));
  eq(G.firstUnusedColor(all, Object.keys(all)), "orange");
  eq(G.firstUnusedColor({ ...all, extra: "orange" }, [...Object.keys(all), "extra"]), "sky", "orange is used twice now");
  const map = deepFreeze({ a: "orange" });
  eq(G.setColor(map, "a", "red"), { a: "red" });
  eq(map, { a: "orange" }, "the old map is unchanged");
  refused(() => G.setColor(map, "a", "chartreuse"), "bad_color");
  eq(G.colorOf({ a: "red" }, "a"), "red");
  eq(G.colorOf({}, "a"), G.defaultColorKey("a"));
  eq(G.colorOf({ a: "nonsense" }, "a"), G.defaultColorKey("a"));
  eq(G.colorInfo("blue").name, "Blue");
  eq(G.colorInfo("nope"), null);
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 7. the document: limits, the way the server counts bytes, checks
// ---------------------------------------------------------------------------------------------------------------------------------
add("limits: the numbers of the server", () => {
  eq(G.LIMITS, { areas: 30, points_min: 3, points_max: 24, bytes: 900000, label_chars: 60 });
  eq([G.MAX_AREAS, G.MIN_POINTS, G.MAX_POINTS, G.MAX_BYTES, G.MAX_LABEL_CHARS], [30, 3, 24, 900000, 60]);
});

add("size: the bytes of the compact JSON are counted the way aoi_store.compact_json counts them (whole numbers as 100.0, UTF-8)", () => {
  // The three numbers come from aoi_store.compact_json of the same documents (run in Python):
  //   {"version":1,"scene_px":[1600,1200],"areas":[]}  = 47 bytes
  eq(G.documentBytes(docOf([])), 47);
  // one area "ab12cd34" / "Shop window", one keyframe at 1000.0 with the corners (10, 20.5) (100, 20.5) (100, 200) (10, 200): 197 bytes
  eq(G.documentBytes(docOf([area("ab12cd34", [[1000, [[10, 20.5], [100, 20.5], [100, 200], [10, 200]]]], "Shop window")])), 197);
  // a label with non-ASCII text (u-umlaut 2 bytes, two Chinese characters 3 each, an emoji 4, a quote and a backslash escaped), two keyframes, the first with the mark: 274 bytes
  const label = `B${String.fromCodePoint(0xfc)}ro ${String.fromCodePoint(0x4e2d, 0x6587)} ${String.fromCodePoint(0x1f600)} "q" back\\slash`;
  const tri = [[0, 0], [1.5, 0], [1.5, -2]];
  eq(G.documentBytes(docOf([area("ab12cd34", [[33.333, tri, true], [100, tri]], label)])), 274);
  // JSON.stringify would count fewer: the seven whole numbers of the second document (the time 1000, and 10, 100, 100, 200, 10, 200) have no ".0", 2 bytes each: 197 - 14 = 183
  const oneArea = { version: 1, scene_px: [1600, 1200], areas: G.toWire(docOf([area("ab12cd34", [[1000, [[10, 20.5], [100, 20.5], [100, 200], [10, 200]]]], "Shop window")])).areas };
  eq(new TextEncoder().encode(JSON.stringify(oneArea)).length, 183);
});

/** The document of the size test: one area "ab12cd34" / "Wall" with n quadrilateral keyframes, built from whole numbers divided by 10 / 1000, as the Python check builds it. */
function wall(n) {
  const kfs = [];
  for (let j = 0; j < n; j++) {
    const t = (1000000 + j * 33333) / 1000;
    const x0 = (1000 + (j % 500)) / 10;
    const y0 = (2000 + (j % 300)) / 10;
    const x1 = (3000 + (j % 400)) / 10;
    const y1 = (6000 + (j % 200)) / 10;
    kfs.push(kf(t, [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]));
  }
  return docOf([area("ab12cd34", kfs, "Wall")]);
}

add("size: the largest document under the cap passes, one keyframe more does not (the numbers are those of the Python store)", () => {
  // Python: aoi_store.compact_json of wall(1) = 194, wall(2) = 297, wall(100) = 10382; wall(8610) = 899,953 (accepted by validate_document), wall(8611) = 900,057 (refused: TooLarge)
  eq(G.documentBytes(wall(1)), 194);
  eq(G.documentBytes(wall(2)), 297);
  eq(G.documentBytes(wall(100)), 10382);
  const max = wall(8610);
  eq(G.documentBytes(max), 899953);
  eq(G.documentProblem(max), null);
  const b = G.budgetOf(max);
  eq([b.bytes, b.limit, b.over, b.sentence], [899953, 900000, false, null]);
  near(b.fraction, 0.99994, 0.00001);
  const over = wall(8611);
  eq(G.documentBytes(over), 900057);
  const p = G.documentProblem(over);
  eq(p, 'The areas are too large to save (the limit is 900,000 bytes in all, and the area "Wall" takes the most room), so remove keyframes you do not need.', "the sentence of the server's TooLarge");
  eq(G.budgetOf(over).over, true);
  // about how many keyframes of a given size fit
  ok(G.typicalKeyframeBytes(4) > 100 && G.typicalKeyframeBytes(4) < 140, `a typical quad keyframe is about 130 bytes, got ${G.typicalKeyframeBytes(4)}`);
  ok(G.keyframeCapacity(4) > 6000 && G.keyframeCapacity(4) < 9000, `about 7000 quad keyframes fit, got ${G.keyframeCapacity(4)}`);
  ok(G.keyframeCapacity(24) < G.keyframeCapacity(4), "more corners, fewer keyframes");
});

add("size: the time to count the largest document is short", () => {
  const max = wall(8610);
  const t0 = Date.now();
  for (let i = 0; i < 5; i++) G.documentProblem(max);
  const each = (Date.now() - t0) / 5;
  ok(each < 400, `a check of the largest document takes ${each} ms (it runs on every edit)`);
});

add("check: documentProblem names the first rule that is broken", () => {
  const A = (over = {}) => ({ ...area("aaaa", [[0, S(0, 0, 100, 100)], [1000, S(0, 0, 100, 100)]]), ...over });
  const D = (areas, scene = [1600, 1200]) => docOf(areas, scene);
  eq(G.documentProblem(D([A()])), null);
  eq(G.documentProblem(D([])), null);
  const thirty = D(Array.from({ length: 30 }, (_, k) => A({ id: `id${String(k).padStart(2, "0")}` })));
  eq(G.documentProblem(thirty), null, "30 areas are fine");
  ok(/31 areas/.test(G.documentProblem(D([...thirty.areas, A({ id: "extra" })]))), "31 areas");
  ok(/same id/.test(G.documentProblem(D([A(), A()]))), "two areas with one id");
  ok(/no valid id/.test(G.documentProblem(D([A({ id: "AB" })]))), "bad id");
  ok(/no valid id/.test(G.documentProblem(D([A({ id: "a".repeat(13) })]))), "id of 13");
  eq(G.documentProblem(D([A({ id: "a".repeat(12) })])), null, "id of 12");
  ok(/no keyframes/.test(G.documentProblem(D([A({ keyframes: [] })]))));
  ok(/time order/.test(G.documentProblem(D([A({ keyframes: [kf(5, S(0, 0, 9, 9)), kf(5, S(0, 0, 9, 9))] })]))), "equal times");
  ok(/time order/.test(G.documentProblem(D([A({ keyframes: [kf(6, S(0, 0, 9, 9)), kf(5, S(0, 0, 9, 9))] })]))), "falling times");
  ok(/same number of corners/.test(G.documentProblem(D([A({ keyframes: [kf(1, S(0, 0, 9, 9)), kf(2, [[0, 0], [9, 0], [9, 9]])] })]))));
  ok(/needs 3 to 24/.test(G.documentProblem(D([A({ keyframes: [kf(1, [[0, 0], [9, 0]])] })]))), "two corners");
  ok(/needs 3 to 24/.test(G.documentProblem(D([A({ keyframes: [kf(1, Array.from({ length: 25 }, (_, k) => [k, k]))] })]))), "25 corners");
  // coordinates: x from -W to 2W, y from -H to 2H
  eq(G.documentProblem(D([A({ keyframes: [kf(1, [[-1600, -1200], [3200, 2400], [0, 0]])] })])), null, "on the limits");
  ok(/too far/.test(G.documentProblem(D([A({ keyframes: [kf(1, [[3200.1, 0], [0, 0], [9, 9]])] })]))));
  ok(/too far/.test(G.documentProblem(D([A({ keyframes: [kf(1, [[0, -1200.1], [0, 0], [9, 9]])] })]))));
  ok(/not a usable number/.test(G.documentProblem(D([A({ keyframes: [kf(1, [[0.04, 0], [0, 0], [9, 9]])] })]))), "not rounded to 0.1");
  ok(/no usable time/.test(G.documentProblem(D([A({ keyframes: [kf(1.0004, S(0, 0, 9, 9))] })]))), "not rounded to 0.001");
  ok(/no usable time/.test(G.documentProblem(D([A({ keyframes: [kf(NaN, S(0, 0, 9, 9))] })]))));
  ok(/does not say whether/.test(G.documentProblem(D([A({ keyframes: [{ t_ms: 1, gap_after: "no", points: S(0, 0, 9, 9) }] })]))));
  ok(/label that is too long/.test(G.documentProblem(D([A({ label: "a".repeat(61) })]))));
  eq(G.documentProblem(D([A({ label: "a".repeat(60) })])), null);
  ok(/label that is too long/.test(G.documentProblem(D([A({ label: "a\nb" })]))), "a control character");
  ok(/picture is not known/.test(G.documentProblem(D([A()], [0, 1200]))), "no picture size");
  ok(/picture is not known/.test(G.documentProblem(D([A()], [1600.5, 1200]))), "not whole numbers");
  ok(/picture is not known/.test(G.documentProblem(null)));
});

add("wire: the body of a save has exactly the fields the server accepts, in order, with the numbers as stored", () => {
  const d = docOf([{ id: "ab12cd34", label: "Shop", keyframes: [{ t_ms: 1000, gap_after: false, points: [[10, 20.5], [100, 20.5], [100, 200]] }] }]);
  eq(JSON.stringify(G.toWire(d)), '{"revision":3,"scene_px":[1600,1200],"areas":[{"id":"ab12cd34","label":"Shop","keyframes":[{"t_ms":1000,"gap_after":false,"points":[[10,20.5],[100,20.5],[100,200]]}]}]}');
  // an extra field (a color, a note) never travels
  const dirty = docOf([{ id: "ab12cd34", label: "Shop", color: "red", note: "x", keyframes: [{ t_ms: 1000.00004, gap_after: false, extra: 1, points: [[10.04, 20.5], [100, 20.5], [100, 200]] }] }]);
  eq(JSON.stringify(G.toWire(dirty)), '{"revision":3,"scene_px":[1600,1200],"areas":[{"id":"ab12cd34","label":"Shop","keyframes":[{"t_ms":1000,"gap_after":false,"points":[[10,20.5],[100,20.5],[100,200]]}]}]}');
});

add("read: an answer of the server becomes a document (known fields only, no mark on the last keyframe); junk is a plain error", () => {
  const raw = { version: 1, revision: 7, scene_px: [640, 480], limits: {}, notes: [], areas: [{ id: "ab12cd34", label: "L", extra: 1, keyframes: [{ t_ms: 1, gap_after: true, points: [[0, 0], [9, 0], [9, 9]], x: 1 }] }] };
  const d = G.readDocument(raw);
  eq(d, { version: 1, revision: 7, scene_px: [640, 480], areas: [{ id: "ab12cd34", label: "L", keyframes: [{ t_ms: 1, gap_after: false, points: [[0, 0], [9, 0], [9, 9]] }] }] });
  for (const junk of [null, {}, { areas: 1, scene_px: [1, 1] }, { areas: [], scene_px: [0, 1] }, { areas: [{ id: 3, keyframes: [] }], scene_px: [1, 1] }, { areas: [{ id: "abcd", keyframes: [{ t_ms: "x", points: [] }] }], scene_px: [1, 1] }]) {
    let message = "";
    try { G.readDocument(junk); } catch (e) { message = e.message; }
    ok(/cannot read/.test(message) && !(e0(message)), `junk ${show(junk)} gives a plain error, got '${message}'`);
  }
});
const e0 = (m) => /undefined|TypeError|\[object/.test(m);

add("merge: my areas and the newer ones, area by area", () => {
  const a = (id, label) => area(id, [[0, S(0, 0, 9, 9)]], label);
  const base = [a("aaaa", "A"), a("bbbb", "B"), a("cccc", "C"), a("dddd", "D")];
  // I renamed A, deleted B, left C alone and added E. The other window renamed C, changed D and added F, and deleted nothing.
  const mine = [a("aaaa", "A mine"), a("cccc", "C"), a("dddd", "D"), a("eeee", "E")];
  const server = [a("aaaa", "A"), a("bbbb", "B"), a("cccc", "C theirs"), a("dddd", "D theirs"), a("ffff", "F")];
  const m = G.mergeAreas(deepFreeze(base), deepFreeze(mine), deepFreeze(server));
  // A: I changed it -> mine. B: I deleted it, they did not touch it -> gone. C: untouched by me -> theirs. D: untouched by me -> theirs. F: only they have it -> kept. E: mine, new -> at the end.
  eq(m.areas.map((x) => `${x.id}:${x.label}`), ["aaaa:A mine", "cccc:C theirs", "dddd:D theirs", "ffff:F", "eeee:E"]);
  eq([m.overridden, m.dropped], [0, 0]);
  // I deleted B but they changed it: it stays (and is counted)
  const server2 = [a("aaaa", "A"), a("bbbb", "B theirs"), a("cccc", "C"), a("dddd", "D")];
  const m2 = G.mergeAreas(base, mine, server2);
  eq(m2.areas.map((x) => x.id), ["aaaa", "bbbb", "cccc", "dddd", "eeee"]);
  eq(m2.overridden, 1);
  // they deleted C (I left it alone): gone. They deleted A, which I changed: mine stays.
  const m3 = G.mergeAreas(base, mine, [a("bbbb", "B"), a("dddd", "D")]);
  eq(m3.areas.map((x) => x.id), ["dddd", "aaaa", "eeee"], "B is gone because I deleted it too; A is kept because I changed it; C is gone");
  // too many: my new areas that do not fit are counted
  const crowd = Array.from({ length: 29 }, (_, k) => a(`s${String(k).padStart(3, "0")}`, "S"));
  const m4 = G.mergeAreas([], [a("xxx1", "1"), a("xxx2", "2"), a("xxx3", "3")], crowd);
  eq([m4.areas.length, m4.dropped], [30, 2]);
  eq(G.sameAreas([a("aaaa", "A")], [a("aaaa", "A")]), true);
  eq(G.sameAreas([a("aaaa", "A")], [a("aaaa", "B")]), false);
  eq(G.sameAreas([a("aaaa", "A")], []), false);
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 8. a long run of random edits: every document stays valid, nothing is changed in place
// ---------------------------------------------------------------------------------------------------------------------------------
add("fuzz: 600 random edits in a row keep the document valid, the last marks clear, and never change an earlier document", () => {
  const rnd = seeded(2024);
  const pick = (list) => list[Math.floor(rnd() * list.length)];
  const randomPoint = () => [rnd() * 2400 - 400, rnd() * 1800 - 300];
  let doc = deepFreeze(docOf());
  const history = [];
  let made = 0;
  let refusals = 0;
  for (let step1 = 0; step1 < 600; step1++) {
    const ids = doc.areas.map((a) => a.id);
    const id = ids.length ? pick(ids) : null;
    const a = id ? areaIn(doc, id) : null;
    const t = Math.round(rnd() * 20000) / 10 + (rnd() < 0.3 ? 0.0004 : 0);
    const kind = Math.floor(rnd() * 11);
    const poly = () => Array.from({ length: 3 + Math.floor(rnd() * 5) }, randomPoint);
    try {
      let next = doc;
      if (kind === 0 || !a) next = G.finishArea(doc, { t_ms: t, points: poly(), rng: rnd });
      else if (kind === 1 || kind === 2) next = G.moveVertex(doc, id, t, Math.floor(rnd() * a.keyframes[0].points.length), randomPoint());
      else if (kind === 3) next = G.addKeyframe(doc, id, t, { afterGap: rnd() < 0.5 });
      else if (kind === 4) next = G.setGapAfter(doc, id, t, rnd() < 0.7);
      else if (kind === 5) next = G.removeKeyframe(doc, id, pick(a.keyframes).t_ms);
      else if (kind === 6) next = G.sameShapeForStretch(doc, id, t, t + rnd() * 5000, rnd() < 0.5 ? t : undefined);
      else if (kind === 7) next = G.renameArea(doc, id, rnd() < 0.5 ? "Name " + step1 : "  ");
      else if (kind === 8 && rnd() < 0.3) next = G.deleteArea(doc, id);
      else next = G.moveVertex(doc, id, pick(a.keyframes).t_ms, 0, randomPoint());
      if (next !== doc) {
        made++;
        sound(next);
        // the shapes at some times are still defined by the same rules: the shape at a keyframe time is the keyframe's own
        for (const x of next.areas) for (const k of x.keyframes) eq(at(x, k.t_ms).points, k.points, "the shape at a keyframe is the keyframe");
        history.push(show(doc));
        deepFreeze(next);
        doc = next;
      }
    } catch (e) {
      if (!(e instanceof G.AoiRefusal)) throw e;
      refusals++;
    }
  }
  ok(made > 300, `enough edits were made (${made})`);
  ok(refusals > 20, `and enough were refused (${refusals})`);
  ok(doc.areas.length > 0, "some areas remain");
});

// ---------------------------------------------------------------------------------------------------------------------------------
// 9. the model, with fake input/output and a fake clock
// ---------------------------------------------------------------------------------------------------------------------------------
const settle = () => new Promise((r) => setTimeout(r, 0));

function fakeClock() {
  let t = 0;
  let next = 1;
  const timers = new Map();
  return {
    now: () => t,
    setTimeout: (fn, ms) => { const id = next++; timers.set(id, { at: t + ms, fn }); return id; },
    clearTimeout: (id) => { timers.delete(id); },
    pending: () => timers.size,
    /** Runs the timers that fall due within `ms`, without waiting for anything (no macrotask: nothing else of the page can run meanwhile). */
    advance(ms) {
      const end = t + ms;
      for (;;) {
        const due = [...timers].filter(([, v]) => v.at <= end).sort((p, q) => p[1].at - q[1].at || p[0] - q[0])[0];
        if (!due) break;
        timers.delete(due[0]);
        t = Math.max(t, due[1].at);
        due[1].fn();
      }
      t = end;
    },
    async tick(ms) {
      const end = t + ms;
      for (;;) {
        const due = [...timers].filter(([, v]) => v.at <= end).sort((p, q) => p[1].at - q[1].at || p[0] - q[0])[0];
        if (!due) break;
        timers.delete(due[0]);
        t = Math.max(t, due[1].at);
        due[1].fn();
        await settle();
      }
      t = end;
      await settle();
    },
  };
}

const apiError = (status, message, body) => Object.assign(new Error(message), { status, body: body ?? null });

/** A fake server: it holds one document, answers GET at once and PUT by the mode (ok | defer | fail). */
function fakeServer(areas = [], { revision = 3, scene = [1600, 1200] } = {}) {
  const s = {
    revision, areas: clone(areas), scene, gets: 0, puts: [], mode: "ok", pending: [], failWith: null, notes: [], limits: clone(G.LIMITS),
    answer() { return { version: 1, revision: s.revision, scene_px: s.scene, limits: s.limits, areas: clone(s.areas), notes: s.notes }; },
    getJson: async (path) => { s.gets++; s.lastGet = path; if (s.getFails) throw s.getFails; return s.answer(); },
    putJson: (path, body) => {
      s.puts.push({ path, body: clone(body) });
      if (s.mode === "fail") return Promise.reject(s.failWith);
      const accept = () => {
        if (body.revision !== s.revision) return Promise.reject(apiError(409, "The areas were changed somewhere else.", { code: "conflict", revision: s.revision }));
        s.revision++;
        s.areas = clone(body.areas);
        return Promise.resolve(s.answer());
      };
      if (s.mode === "defer") return new Promise((resolve, reject) => { s.pending.push({ body, resolve: () => accept().then(resolve, reject), reject }); });
      return accept();
    },
    /** Somebody else saved: the server's areas change and its revision rises. */
    elsewhere(areasNow) { s.revision++; s.areas = clone(areasNow); },
  };
  return s;
}

function makeModel(server, extra = {}) {
  const clock = fakeClock();
  const model = createModel({ getJson: (p) => server.getJson(p), putJson: (p, b) => server.putJson(p, b), rid: "0123456789abcdef", now: clock.now, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, random: seeded(1), ...extra });
  return { model, clock };
}

const A1 = () => area("aaaa1111", [[0, S(0, 0, 100, 100)], [1000, S(200, 0, 300, 100)]], "First");
const B1 = () => area("bbbb2222", [[500, S(10, 10, 60, 60)], [900, S(10, 10, 60, 60)]], "Second");

add("model: loads the answer, gives each area its own color, and says it is idle", async () => {
  const server = fakeServer([A1(), B1()]);
  server.notes = ["A note from the server."];
  const { model } = makeModel(server);
  eq(model.loaded, false);
  eq(model.edit(() => null).ok, false, "editing before loading is refused");
  eq(await model.load(), true);
  eq(server.lastGet, "api/rec/0123456789abcdef/aoi");
  eq(model.loaded, true);
  eq(model.revision, 3);
  eq(model.scenePx, [1600, 1200]);
  eq(model.areas.map((a) => a.id), ["aaaa1111", "bbbb2222"]);
  eq(model.notes, ["A note from the server."]);
  eq(model.limits, G.LIMITS);
  eq([model.colorOf("aaaa1111"), model.colorOf("bbbb2222")], ["orange", "sky"], "the first two colors of the palette, in the order of the areas");
  eq(model.status.state, "idle");
  ok(model.status.text.length > 10, "a plain sentence");
  eq(model.dirty, false);
  eq(model.canUndo, false);
  eq(model.selectedId, null);
});

add("model: the notes follow the server's last answer: a save that is answered without them clears them (and says 'notes'), one answered with the same notes says nothing", async () => {
  const server = fakeServer([A1()]);
  server.notes = ["The saved areas were drawn on a picture of another size, so they are not shown."];
  const { model } = makeModel(server);
  await model.load();
  eq(model.notes, ["The saved areas were drawn on a picture of another size, so they are not shown."], "the note of the first answer");
  const kinds = [];
  model.subscribe((k) => kinds.push(k));
  model.edit((d) => G.renameArea(d, "aaaa1111", "Renamed once"));
  await model.flush();
  eq(kinds.includes("notes"), false, "the same notes were told again");
  server.notes = [];                                       // the real server stops saying it once the file holds areas of this picture
  model.edit((d) => G.renameArea(d, "aaaa1111", "Renamed twice"));
  await model.flush();
  eq(model.notes, [], "the note stayed after the save that replaced the old areas");
  eq(kinds.filter((k) => k === "notes").length, 1, "'notes' is told once, when they change");
  server.notes = ["A new note."];
  model.edit((d) => G.renameArea(d, "aaaa1111", "Renamed thrice"));
  await model.flush();
  eq(model.notes, ["A new note."], "a note that appears with a save");
});

add("model: a failed load says so in words and the editor stays shut", async () => {
  const server = fakeServer([A1()]);
  server.getFails = apiError(500, "GazeWake had a problem reading the data. Check the file.");
  const { model } = makeModel(server);
  eq(await model.load(), false);
  eq(model.loaded, false);
  eq(model.status.state, "error");
  eq(model.loadError, "The areas could not be loaded: GazeWake had a problem reading the data. Check the file.");
  eq(model.createArea({ points: S(0, 0, 9, 9), tMs: 0 }).ok, false);
  server.getFails = null;
  eq(await model.load(), true, "and it works after the server is back");
  eq(model.loadError, null);
  eq(model.areas.length, 1);
});

add("model: never calls fetch", async () => {
  // fetch is replaced for a moment by a trap; only microtasks are awaited meanwhile (the fake clock is advanced by hand), so nothing else of the page runs in between
  const had = Object.getOwnPropertyDescriptor(globalThis, "fetch");
  let calls = 0;
  const micro = async () => { for (let i = 0; i < 60; i++) await null; };
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  Object.defineProperty(globalThis, "fetch", { value: () => { calls++; throw new Error("fetch must not be called"); }, configurable: true, writable: true });
  try {
    await model.load();
    model.createArea({ points: S(10, 10, 90, 90), tMs: 5 });
    clock.advance(1000);
    await micro();
    await model.flush();
    server.mode = "fail";
    server.failWith = apiError(500, "No room on the disk.");
    model.edit((d) => G.renameArea(d, "aaaa1111", "x"));
    clock.advance(400);
    await micro();
    clock.advance(6000);
    await micro();
  } finally {
    if (had) Object.defineProperty(globalThis, "fetch", had); else delete globalThis.fetch;
  }
  eq(server.puts.length >= 3, true, "saved, failed and retried through the given putJson");
  eq(calls, 0);
});

add("model: the save is debounced (400 ms, restarted by the next change), sends {revision, scene_px, areas} only, and ends saved", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  const made = model.createArea({ points: [[100, 100], [300, 100], [300, 300]], tMs: 33.3333333 });
  ok(made.ok && made.id, "created");
  eq(model.selectedId, made.id, "the new area is selected");
  eq(model.status.state, "saving");
  eq(model.status.short, "Saving ...");
  await clock.tick(300);
  eq(server.puts.length, 0, "nothing is sent within the first 300 ms");
  model.edit((d) => G.renameArea(d, made.id, "Door"), { label: "Rename" });          // restarts the 400 ms
  await clock.tick(399);
  eq(server.puts.length, 0, "399 ms after the second change: still nothing");
  await clock.tick(1);
  eq(server.puts.length, 1, "400 ms after the last change: one request");
  const body = server.puts[0].body;
  eq(Object.keys(body), ["revision", "scene_px", "areas"]);
  eq(body.revision, 3);
  eq(body.scene_px, [1600, 1200]);
  eq(body.areas.length, 2);
  eq(body.areas[1].label, "Door");
  eq(body.areas[1].keyframes[0].t_ms, 33.333, "rounded");
  eq(Object.keys(body.areas[1]), ["id", "label", "keyframes"], "no color, no other field");
  eq(Object.keys(body.areas[1].keyframes[0]), ["t_ms", "gap_after", "points"]);
  eq(server.puts[0].path, "api/rec/0123456789abcdef/aoi");
  eq(model.status.state, "saved");
  eq(model.status.short, "Saved");
  eq(model.revision, 4, "the revision of the answer");
  eq(model.dirty, false);
  eq(G.documentProblem({ ...body, version: 1 }), null, "and it is a document the server's rules accept");
});

add("model: a timer that cannot be cancelled (no clearTimeout given) still debounces: the old timer does nothing", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server, { clearTimeout: undefined });
  await model.load();
  model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
  await clock.tick(300);
  model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));               // the first timer (due at 400) is still waiting in the fake clock
  await clock.tick(150);                                                // t = 450: the first timer has run out
  eq(server.puts.length, 0, "the first timer must not save");
  await clock.tick(250);                                                // t = 700: 400 ms after the second change
  eq(server.puts.length, 1);
  eq(server.puts[0].body.areas[0].label, "Two");
  const wrapped = makeModel(fakeServer([A1()]), { clearTimeout: undefined });
  await wrapped.model.load();
  wrapped.model.edit((d) => G.renameArea(d, "aaaa1111", "x"));
  wrapped.model.destroy();
  await wrapped.clock.tick(5000);                                       // a destroyed model's timer does nothing either (nothing to assert but that it does not throw)
});

add("model: two changes while a request is out give exactly ONE more request, with the new revision", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  server.mode = "defer";
  model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
  await clock.tick(400);
  eq(server.puts.length, 1, "the first request is out");
  eq(model.status.state, "saving");
  model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));
  model.edit((d) => G.moveVertex(d, "aaaa1111", 1000, 0, [210, 5]));
  await clock.tick(2000);
  eq(server.puts.length, 1, "no second request while the first is out");
  server.pending[0].resolve();
  await settle();
  await clock.tick(500);
  eq(server.puts.length, 2, "one more request for the two changes");
  server.mode = "ok";
  server.pending[1]?.resolve();
  await settle();
  await clock.tick(500);
  eq(server.puts.length, 2);
  eq(server.puts[1].body.revision, 4, "with the revision the first answer brought");
  eq(server.puts[1].body.areas[0].label, "Two");
  eq(server.puts[1].body.areas[0].keyframes[1].points[0], [210, 5]);
  eq(model.revision, 5);
  eq(model.status.state, "saved");
  eq(model.dirty, false);
});

add("model: undo and redo, delete is undoable, a new edit clears redo, a drag is one step", async () => {
  const server = fakeServer([A1(), B1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  model.select("aaaa1111");
  const r = model.edit((d) => G.deleteArea(d, "aaaa1111"), { label: "Delete the area First" });
  eq(r, { ok: true, changed: true });
  eq(model.areas.map((a) => a.id), ["bbbb2222"]);
  eq(model.selectedId, null, "the deleted area is no longer selected");
  eq(model.canUndo, true);
  eq(model.undoLabel, "Delete the area First");
  eq(model.undo(), true);
  eq(model.areas.map((a) => a.id), ["aaaa1111", "bbbb2222"], "the area is back");
  eq(model.selectedId, "aaaa1111", "and selected again");
  eq(model.canRedo, true);
  eq(model.redoLabel, "Delete the area First");
  eq(model.redo(), true);
  eq(model.areas.map((a) => a.id), ["bbbb2222"]);
  eq(model.undo(), true);
  model.edit((d) => G.renameArea(d, "bbbb2222", "X"));
  eq(model.canRedo, false, "a new edit clears redo");
  eq(model.undo(), true);
  eq(model.undo(), false, "nothing more to undo");
  eq(model.canUndo, false);
  eq(model.areas.map((a) => a.label), ["First", "Second"]);
  // a drag: many moves with the same merge key within 1.5 s are one step
  await clock.tick(5000);                                              // (let the earlier saves finish)
  for (let i = 1; i <= 20; i++) { model.edit((d) => G.moveVertex(d, "aaaa1111", 500, 0, [100 - i, i]), { merge: "drag:aaaa1111:0", label: "Move a corner" }); await clock.tick(30); }
  eq(areaIn(model.doc, "aaaa1111").keyframes[1].points[0], [80, 20]);
  eq(model.undo(), true);
  eq(areaIn(model.doc, "aaaa1111").keyframes.length, 2, "one undo takes back the whole drag, including the keyframe it made");
  eq(model.canUndo, false);
  // a pause of more than 1.5 s ends the step
  model.edit((d) => G.moveVertex(d, "aaaa1111", 1000, 0, [1, 1]), { merge: "k" });
  await clock.tick(1600);
  model.edit((d) => G.moveVertex(d, "aaaa1111", 1000, 0, [2, 2]), { merge: "k" });
  model.undo();
  eq(areaIn(model.doc, "aaaa1111").keyframes[1].points[0], [1, 1], "the second move was its own step");
  // the undo steps are bounded
  const small = makeModel(fakeServer([A1()]), { maxUndo: 3 });
  await small.model.load();
  for (let i = 0; i < 6; i++) small.model.edit((d) => G.renameArea(d, "aaaa1111", `N${i}`));
  let n = 0;
  while (small.model.undo()) n++;
  eq(n, 3);
});

add("model: a refused edit changes nothing, leaves no undo step and sends nothing", async () => {
  const thirty = Array.from({ length: 30 }, (_, k) => area(`id${String(k).padStart(2, "0")}`, [[0, S(0, 0, 10, 10)], [1, S(0, 0, 10, 10)]]));
  const server = fakeServer(thirty);
  const { model, clock } = makeModel(server);
  await model.load();
  const r = model.createArea({ points: S(0, 0, 9, 9), tMs: 0 });
  eq(r.ok, false);
  eq(r.code, "too_many_areas");
  ok(/30 areas/.test(r.message), r.message);
  eq(model.areas.length, 30);
  eq(model.canUndo, false);
  eq(model.status.state, "idle");
  const r2 = model.edit((d) => G.moveVertex(d, "nope", 0, 0, [1, 1]));
  eq([r2.ok, r2.code], [false, "unknown_area"]);
  await clock.tick(5000);
  eq(server.puts.length, 0);
  // an edit that is valid in itself but would push the document over the size limit is refused with the sentence of the limit
  const big = makeModel(fakeServer([wall(8610).areas[0]]));
  await big.model.load();
  const over = big.model.edit((d) => G.addKeyframe(d, "ab12cd34", 9999999), { label: "Add" });
  eq(over.ok, false);
  eq(over.code, "invalid");
  ok(/too large to save/.test(over.message), over.message);
  eq(big.model.canUndo, false);
  eq(big.model.areas[0].keyframes.length, 8610);
  // a bug in an edit function is not hidden
  let thrown = null;
  try { model.edit(() => { throw new TypeError("a bug"); }); } catch (e) { thrown = e; }
  ok(thrown instanceof TypeError, "other errors pass through");
  // an edit that changes nothing answers ok and does not save
  eq(model.edit((d) => d), { ok: true, changed: false });
});

add("model: 'saved elsewhere' (409) keeps my changes aside, loads the newer areas, sends nothing by itself, and offers them back as one undoable edit", async () => {
  const server = fakeServer([A1(), B1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  // I rename A; meanwhile another window renamed B and added C
  model.edit((d) => G.renameArea(d, "aaaa1111", "A mine"), { label: "Rename" });
  server.elsewhere([A1(), { ...B1(), label: "B theirs" }, area("cccc3333", [[0, S(0, 0, 9, 9)]], "C theirs")]);
  await clock.tick(400);
  eq(server.puts.length, 1, "my request went out with the old revision");
  eq(server.puts[0].body.revision, 3);
  eq(model.status.state, "conflict");
  eq(model.status.short, "Saved elsewhere");
  ok(/changed somewhere else/.test(model.status.text) && /put them back/.test(model.status.text), model.status.text);
  eq(model.revision, 4, "the newer revision");
  eq(model.areas.map((a) => a.label), ["First", "B theirs", "C theirs"], "the newer areas are the document now");
  eq(model.yourChanges.areas.map((a) => a.label), ["A mine", "Second"], "mine are kept aside");
  eq(model.canUndo, false, "the undo steps of the old document are dropped");
  eq(model.dirty, false);
  await clock.tick(60000);
  eq(server.puts.length, 1, "nothing is sent by itself");
  // put them back: A (which I changed) is mine, B and C are theirs
  const r = model.applyYourChanges();
  eq(r.ok, true);
  eq(model.areas.map((a) => a.label), ["A mine", "B theirs", "C theirs"]);
  eq(model.yourChanges, null);
  eq(model.canUndo, true);
  eq(model.undoLabel, "Put my changes back");
  await clock.tick(400);
  eq(server.puts.length, 2);
  eq(server.puts[1].body.revision, 4, "it is saved on top of the newer revision");
  eq(model.status.state, "saved");
  eq(server.areas.map((a) => a.label), ["A mine", "B theirs", "C theirs"]);
  // one undo takes the whole put-back away again
  model.undo();
  eq(model.areas.map((a) => a.label), ["First", "B theirs", "C theirs"]);
  eq(model.applyYourChanges().ok, false, "nothing left to put back");
});

add("model: my changes made while the request was out are kept aside as well; leaving them out is a button too", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  server.mode = "defer";
  model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
  await clock.tick(400);
  model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));                // while the request is out
  server.elsewhere([{ ...A1(), label: "Theirs" }]);
  server.pending[0].resolve();                                          // the server answers 409
  await settle();
  await clock.tick(10);
  eq(model.status.state, "conflict");
  eq(model.yourChanges.areas[0].label, "Two", "the newest of my changes, including the one made while the request was out");
  eq(model.areas[0].label, "Theirs");
  model.dismissYourChanges();
  eq(model.yourChanges, null);
  ok(model.status.state !== "conflict", "the conflict is over");
  eq(model.areas[0].label, "Theirs", "and the newer areas stay");
  await clock.tick(60000);
  eq(server.puts.length, 1, "nothing was sent");
});

add("model: a 409 where the file already holds my areas (the answer was lost) is just 'saved'", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  // the first request reaches the file, but its answer is lost: the page sees an error, tries again with the old revision and gets a 409
  const real = server.putJson;
  let first = true;
  server.putJson = (path, body) => {
    if (!first) return real(path, body);
    first = false;
    return real(path, body).then(() => { throw apiError(0, "GazeWake did not answer while saving your areas."); });
  };
  model.edit((d) => G.renameArea(d, "aaaa1111", "Same"));
  await clock.tick(400);
  eq(model.status.state, "error", "the lost answer");
  eq(server.revision, 4, "(the file did get it)");
  await clock.tick(5000);
  eq(server.puts.length, 2);
  eq(model.status.state, "saved", "the retry found the file already holding these areas");
  eq(model.yourChanges, null);
  eq(model.revision, 4);
  eq(model.dirty, false);
  eq(model.areas[0].label, "Same");
});

add("model: a failure to save keeps the changes, says so, tries again by itself, and the retry sends everything", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  server.mode = "fail";
  server.failWith = apiError(500, "GazeWake had a problem saving your areas. Check that the disk has room.");
  model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
  await clock.tick(400);
  eq(model.status.state, "error");
  eq(model.status.short, "Could not save");
  ok(/could not be saved yet/.test(model.status.text) && /keeps trying/.test(model.status.text), model.status.text);
  ok(!/\.\.$/.test(model.status.text), "no doubled full stop");
  eq(model.dirty, true, "the change is kept");
  eq(model.areas[0].label, "One");
  model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));                // more work while it is failing
  await clock.tick(4000);
  const tries = server.puts.length;
  server.mode = "ok";
  await clock.tick(6000);
  ok(server.puts.length > tries, "it tried again by itself");
  eq(model.status.state, "saved");
  eq(server.areas[0].label, "Two", "with everything");
  eq(model.dirty, false);
  // a network failure (status 0) is a failure too
  server.mode = "fail";
  server.failWith = apiError(0, "GazeWake did not answer while saving your areas. Check that the GazeWake window is still open.");
  model.edit((d) => G.renameArea(d, "aaaa1111", "Three"));
  await clock.tick(400);
  eq(model.status.state, "error");
  // and the button
  server.mode = "ok";
  eq(await model.retry(), true);
  eq(model.status.state, "saved");
});

add("model: a refusal of the document (400) is not retried by itself; the next change tries again", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  server.mode = "fail";
  server.failWith = apiError(400, "The area First has a label that is too long.", { code: "invalid_areas" });
  model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
  await clock.tick(400);
  eq(model.status.state, "error");
  eq(model.status.text, "Your changes could not be saved: The area First has a label that is too long.");
  await clock.tick(120000);
  eq(server.puts.length, 1, "no endless retries of a document that was refused");
  eq(model.dirty, true);
  server.mode = "ok";
  model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));
  await clock.tick(400);
  eq(server.puts.length, 2);
  eq(model.status.state, "saved");
});

add("model: when the server no longer knows this page (404 or 403) it stops, keeps the changes, and says what to do", async () => {
  for (const code of [404, 403]) {
    const server = fakeServer([A1()]);
    const { model, clock } = makeModel(server);
    await model.load();
    server.mode = "fail";
    server.failWith = apiError(code, "GazeWake could not find your areas. This GazeWake window was closed or restarted, so this page is out of date.");
    model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
    await clock.tick(400);
    eq(model.status.state, "error", `status ${code}`);
    eq(model.stale, true);
    ok(/closed or restarted/.test(model.status.text), model.status.text);
    eq(model.dirty, true);
    model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));
    await clock.tick(120000);
    eq(server.puts.length, 1, "no further requests");
    eq(model.areas[0].label, "Two", "the work stays in the page");
    eq(await model.retry(), false);
  }
});

add("model: flush waits for the save and says whether everything is on the server", async () => {
  const server = fakeServer([A1()]);
  const { model } = makeModel(server);
  await model.load();
  eq(await model.flush(), true, "nothing to save");
  model.edit((d) => G.renameArea(d, "aaaa1111", "One"));
  eq(model.dirty, true);
  eq(await model.flush(), true);
  eq(server.puts.length, 1);
  eq(server.areas[0].label, "One");
  eq(model.dirty, false);
  server.mode = "fail";
  server.failWith = apiError(500, "No room on the disk.");
  model.edit((d) => G.renameArea(d, "aaaa1111", "Two"));
  eq(await model.flush(), false, "it cannot");
  eq(model.status.state, "error");
});

add("model: flush starts the request at once (before its first wait), so a page that is being left can send what is waiting", async () => {
  const server = fakeServer([A1()]);
  const { model } = makeModel(server);
  await model.load();
  model.edit((d) => G.renameArea(d, "aaaa1111", "Leaving"));
  eq(server.puts.length, 0, "the debounce has not run out");
  const done = model.flush();                                           // not awaited: as in a handler for the page being hidden
  eq(server.puts.length, 1, "the request is out before flush has waited for anything");
  eq(server.puts[0].body.areas[0].label, "Leaving");
  eq(await done, true);
  eq(model.dirty, false);
  // the same for the button 'try again'
  server.mode = "fail";
  server.failWith = apiError(500, "No room on the disk.");
  model.edit((d) => G.renameArea(d, "aaaa1111", "Again"));
  await model.flush();
  server.mode = "ok";
  const before = server.puts.length;
  const retried = model.retry();
  eq(server.puts.length, before + 1, "retry sends at once as well");
  eq(await retried, true);
});

add("model: what the server kept replaces what was sent only when nothing changed meanwhile", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  // the server trims the label differently than the page did (here: it keeps 'Door' where the page sent 'Door '? the page sends the cleaned text; so make the server change it)
  const real = server.putJson;
  server.putJson = async (path, body) => { const a = await real(path, body); a.areas[0].label = "Server's word"; return a; };
  model.edit((d) => G.renameArea(d, "aaaa1111", "Mine"));
  await clock.tick(400);
  eq(model.areas[0].label, "Server's word", "nothing changed meanwhile: the server's version is the truth");
  eq(model.status.state, "saved");
  eq(model.dirty, false);
  // with a change made while the request was out, the page keeps its own version
  server.mode = "defer";
  model.edit((d) => G.renameArea(d, "aaaa1111", "Mine 2"));
  await clock.tick(400);
  model.edit((d) => G.renameArea(d, "aaaa1111", "Mine 3"));
  server.pending[0].resolve();
  await settle();
  eq(model.areas[0].label, "Mine 3");
});

add("model: colors are chosen per area, are not an undo step and not saved to the server, and are remembered through the given store", async () => {
  const remembered = { current: { aaaa1111: "violet" } };
  const store = { load: () => remembered.current, save: (m) => { remembered.current = m; } };
  const server = fakeServer([A1(), B1()]);
  const { model, clock } = makeModel(server, { colors: store });
  await model.load();
  eq(model.colorOf("aaaa1111"), "violet", "remembered");
  eq(model.colorOf("bbbb2222"), "orange", "the first color the other areas do not use");
  eq(model.setColor("bbbb2222", "green"), { ok: true });
  eq(model.colorOf("bbbb2222"), "green");
  eq(remembered.current.bbbb2222, "green", "remembered through the store");
  eq(model.setColor("bbbb2222", "chartreuse").ok, false);
  eq(model.setColor("zzzz", "red").ok, false);
  eq(model.canUndo, false);
  await clock.tick(5000);
  eq(server.puts.length, 0, "a color is not sent");
  // a new area gets the first color no area uses; deleting and undoing keeps its color
  const r = model.createArea({ points: S(10, 10, 90, 90), tMs: 5 });
  eq(model.colorOf(r.id), "orange", "the area before it are violet and green: orange is the first color nobody uses");
  model.edit((d) => G.deleteArea(d, r.id));
  model.undo();
  eq(model.colorOf(r.id), "orange");
  await clock.tick(5000);
  ok(server.puts.every((p) => JSON.stringify(p.body).indexOf("orange") < 0 && JSON.stringify(p.body).indexOf("violet") < 0), "no color in any request");
  // a store that fails is not an error
  const broken = makeModel(fakeServer([A1()]), { colors: { load: () => { throw new Error("blocked"); }, save: () => { throw new Error("blocked"); } } });
  await broken.model.load();
  eq(broken.model.colorOf("aaaa1111"), "orange");
  eq(broken.model.setColor("aaaa1111", "red").ok, true);
});

add("model: selection, subscribe and unsubscribe, usage, destroy", async () => {
  const server = fakeServer([A1(), B1()]);
  const { model, clock } = makeModel(server);
  const seen = [];
  const off = model.subscribe((kind) => seen.push(kind));
  await model.load();
  ok(seen.includes("load") && seen.includes("doc"), `load notifies, got ${seen}`);
  seen.length = 0;
  model.select("bbbb2222");
  eq(seen, ["selection"]);
  eq(model.selected.label, "Second");
  model.select("bbbb2222");
  eq(seen, ["selection"], "no change, no message");
  model.select("nope");
  eq(model.selectedId, null, "an unknown id selects nothing");
  seen.length = 0;
  model.edit((d) => G.renameArea(d, "aaaa1111", "x"));
  ok(seen.includes("doc") && seen.includes("status"), `an edit notifies doc and status, got ${seen}`);
  off();
  seen.length = 0;
  model.edit((d) => G.renameArea(d, "aaaa1111", "y"));
  eq(seen, [], "after off() nothing arrives");
  const u = model.usage();
  eq([u.over, u.limit], [false, 900000]);
  ok(u.bytes > 100 && u.fraction < 0.01, `usage ${show(u)}`);
  eq(model.state().areas.length, 2);
  eq(model.state().canUndo, true);
  // destroy: the pending save does not happen
  model.edit((d) => G.renameArea(d, "aaaa1111", "z"));
  model.destroy();
  await clock.tick(5000);
  eq(server.puts.length, 0, "a destroyed model sends nothing");
});

add("model: an edit coalesced by merge key is saved once, after the debounce", async () => {
  const server = fakeServer([A1()]);
  const { model, clock } = makeModel(server);
  await model.load();
  for (let i = 0; i < 30; i++) { model.edit((d) => G.moveVertex(d, "aaaa1111", 0, 0, [i, i]), { merge: "drag" }); await clock.tick(20); }
  eq(server.puts.length, 0, "20 ms between moves: the timer keeps restarting");
  await clock.tick(400);
  eq(server.puts.length, 1);
  eq(server.puts[0].body.areas[0].keyframes[0].points[0], [29, 29]);
});

add("model: re-entry after a gap and extending past the last keyframe, end to end through the model", async () => {
  const server = fakeServer([]);
  const { model, clock } = makeModel(server);
  await model.load();
  const { id } = model.createArea({ points: [[100, 100], [400, 100], [400, 300], [100, 300]], tMs: G.roundMs(1000 / 30 * 30) });      // frame 30: 1000 ms
  eq(G.definedAtOneMomentOnly(model.selected), true);
  // extend: a second keyframe at the stamp of frame 90 (3000 ms) copies the shape and the area is in view in between
  model.edit((d) => G.addKeyframe(d, id, G.roundMs(1000 / 30 * 90)));
  eq(G.presenceRuns(model.selected), [[1000, 3000]]);
  eq(G.definedAtOneMomentOnly(model.selected), false);
  // drag a corner at frame 60 (2000 ms): a keyframe appears there
  model.edit((d) => G.moveVertex(d, id, G.roundMs(1000 / 30 * 60), 2, [450, 350]), { merge: "drag" });
  eq(times(model.selected), [1000, 2000, 3000]);
  // leave after frame 60, come back at frame 120 (4000 ms)
  model.edit((d) => G.setGapAfter(d, id, 2000, true));
  model.edit((d) => G.addKeyframe(d, id, 4000, { afterGap: false }));
  eq(G.presenceRuns(model.selected), [[1000, 2000], [3000, 4000]]);
  await clock.tick(400);
  eq(server.puts.length, 1);
  const saved = server.areas[0];
  eq(saved.keyframes.map((k) => [k.t_ms, k.gap_after]), [[1000, false], [2000, true], [3000, false], [4000, false]]);
  // and the saved version, read by the page again, is the same shape
  const again = G.readDocument({ ...server.answer() });
  eq(G.presenceRuns(again.areas[0]), [[1000, 2000], [3000, 4000]]);
});

// ---------------------------------------------------------------------------------------------------------------------------------
// running them
// ---------------------------------------------------------------------------------------------------------------------------------
/** Runs the cases (those whose name contains `only`, when given) one after the other. -> [{name, ok, detail}] */
export async function runCases(only = "") {
  const out = [];
  for (const c of cases) {
    if (only && !c.name.toLowerCase().includes(String(only).toLowerCase())) continue;
    try {
      await c.run();
      out.push({ name: c.name, ok: true, detail: "" });
    } catch (e) {
      out.push({ name: c.name, ok: false, detail: String((e && e.stack) || e).split("\n").slice(0, 4).join(" | ") });
    }
  }
  return out;
}
