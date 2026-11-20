// Areas of interest: the pure geometry of the editor and the edits of the saved document (docs/FEATURES_SPEC.md, AOI).
//
// IMPORT-FREE and without any state: every function works on the values it is handed and returns new values; nothing here touches the page, the network
// or the clock, so the self-test of the editor can import this file on its own (gazewake/web/selftest/aoi_geometry_cases.js). The server decides the
// numbers (gazewake/aoi.py); this file only has to AGREE with it where the editor shows the same thing, and it does so by repeating the arithmetic of
// aoi.py operation for operation (the shape at a time, the presence rules, the even-odd test with its half-open edges), so that the outline the person
// sees and the area the server counts are the same shape.
//
// THE DOCUMENT (what api/rec/<rid>/aoi sends and receives):
//   { version: 1, revision, scene_px: [W, H], areas: [ { id, label, keyframes: [ { t_ms, gap_after, points: [[x, y], ...] } ] } ] }
// Coordinates are pixels of the scene camera's own picture (the same raw pixels as the gaze samples), (0, 0) = top left, y downwards. A keyframe time is
// the time stamp of the video frame that was SHOWING when the shape was set, in milliseconds since the recording start, rounded to 0.001 ms; points are
// rounded to 0.1 px. The server refuses any other field, so the document carries NO color: colors are view state (see the colors section below).
//
// THE RULES THAT THE SERVER SHARES (aoi.py, aoi_store.py):
//   * an area exists only from its first to its last keyframe (closed interval); before the first and after the last it is absent; a keyframe with
//     gap_after = true means: out of view from just after that keyframe until the next one (no shape is mixed across the gap);
//   * between two keyframes every corner moves in a straight line, by TIMESTAMP: p(t) = a + (b - a) * f with f = (t - t_a) / (t_b - t_a);
//   * the last keyframe has no next one, so the server stores (and answers) its gap_after as false: every edit here outputs it as false too, so that
//     the page's document equals what the server holds. "Out of view for a while, then back" is therefore made by adding the LATER keyframe with
//     { afterGap: true } (the keyframe before it then gets the mark); marking the final keyframe changes nothing and is refused;
//   * 3 to 24 corners, the same number in every keyframe of an area, 0 to 30 areas, a label of at most 60 characters (counted as Python counts them, in
//     code points), compact JSON of the whole document at most 900,000 bytes.
//
// TIMES. Frame stamps are fractional (a clip at 30 frames a second has i * 1000 / 30), keyframes are stored at 0.001 ms. A caller that WRITES or QUERIES
// with a frame stamp passes it through roundMs() first: shapeAt() itself does no rounding (it is the arithmetic of aoi.py), so the shape at the showing
// frame of a keyframe that was set there is found only with roundMs(stamp). Every edit rounds its times itself; one rounded time is one keyframe, never two.
//
// ERRORS. An edit that cannot be made throws an AoiRefusal whose message is a plain sentence for the person; the model catches it, applies nothing and
// shows the sentence. Anything else that is thrown is a mistake in the program and is not caught.

// ---------------------------------------------------------------------------------------------------------------------------------
// limits (equal to aoi_store.py; the server also sends them with every answer as `limits`)
// ---------------------------------------------------------------------------------------------------------------------------------
export const MAX_AREAS = 30;
export const MIN_POINTS = 3;
export const MAX_POINTS = 24;
export const MAX_BYTES = 900000;
export const MAX_LABEL_CHARS = 60;
export const MAX_T_MS = 1e10;
export const ID_PATTERN = /^[a-z0-9]{4,12}$/;
/** The limits in the words of the server's answer (`limits` of GET api/rec/<rid>/aoi). */
export const LIMITS = Object.freeze({ areas: MAX_AREAS, points_min: MIN_POINTS, points_max: MAX_POINTS, bytes: MAX_BYTES, label_chars: MAX_LABEL_CHARS });
/** A shape whose corners all lie within this distance (px) of one line contains nothing, and is not accepted as a new area. */
export const FLAT_PX = 0.5;

/** The sentence about keyframe density that the editor shows (no numbers: how fast a head turns is not something this file has measured). */
export const DENSITY_NOTE = ("Between two keyframes every corner moves in a straight line. A steady stretch needs only a few keyframes, "
  + "but a fast turn of the head needs many keyframes close together.");

const LABEL_BAD_SET = "[\u0000-\u001f\u007f-\u009f\u2028\u2029\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]";       // as aoi_store.LABEL_BAD_RE, written with escapes
const LABEL_BAD_ALL = new RegExp(LABEL_BAD_SET, "g");
const LABEL_BAD_ANY = new RegExp(LABEL_BAD_SET);
const NO_NAME = /^[\s\p{Cf}]*$/u;                                                                           // nothing a person can see

/** An edit that cannot be made. `message` is a plain sentence for the person; `code` is a short word for the program. */
export class AoiRefusal extends Error {
  constructor(message, code = "refused") {
    super(message);
    this.name = "AoiRefusal";
    this.code = code;
  }
}

function refuse(message, code) {
  throw new AoiRefusal(message, code);
}

const isNumber = (v) => typeof v === "number" && Number.isFinite(v);
const isPoint = (p) => Array.isArray(p) && p.length === 2 && isNumber(p[0]) && isNumber(p[1]);
const grouped = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

// ---------------------------------------------------------------------------------------------------------------------------------
// rounding
// ---------------------------------------------------------------------------------------------------------------------------------
/** A time in milliseconds rounded to 0.001 (what is stored); never -0. */
export const roundMs = (t) => Math.round(t * 1000) / 1000 + 0;
/** A coordinate in pixels rounded to 0.1 (what is stored); never -0. */
export const roundPx = (v) => Math.round(v * 10) / 10 + 0;

// ---------------------------------------------------------------------------------------------------------------------------------
// the picture on the screen <-> the picture's own pixels
// ---------------------------------------------------------------------------------------------------------------------------------
// `rect` is the picture rectangle {x, y, w, h} in CSS pixels (what video.js's pictureRect() and ctx.scene.rect() give: the picture fitted into the stage,
// possibly with bands left and right or above and below). `pt` is a point [x, y] in the SAME space as the rectangle: the stage's CSS pixels (clientX minus
// the stage's left edge), or, for a point that is already local to the canvas that sits on the picture, a rectangle with x = y = 0 (see canvasRect()).
// `scenePx` is [W, H], the camera picture's size in its own pixels. The device pixel ratio does not enter: it only decides how many device pixels a
// canvas needs (canvasSize()).

const usableRect = (r) => !!r && isNumber(r.x) && isNumber(r.y) && isNumber(r.w) && isNumber(r.h) && r.w > 0 && r.h > 0;
const usableScene = (s) => Array.isArray(s) && s.length === 2 && isNumber(s[0]) && isNumber(s[1]) && s[0] > 0 && s[1] > 0;

/** CSS pixels -> scene pixels, not rounded and not clamped (a point in a band beside the picture comes out below 0 or above W, H). null if any input is unusable. */
export function toScene(pt, rect, scenePx) {
  if (!isPoint(pt) || !usableRect(rect) || !usableScene(scenePx)) return null;
  return [(pt[0] - rect.x) * scenePx[0] / rect.w, (pt[1] - rect.y) * scenePx[1] / rect.h];
}

/** Scene pixels -> CSS pixels (the way video.js draws the gaze point: x * rect.w / W, moved by the rectangle's corner). null if any input is unusable. */
export function fromScene(pt, rect, scenePx) {
  if (!isPoint(pt) || !usableRect(rect) || !usableScene(scenePx)) return null;
  return [rect.x + pt[0] * rect.w / scenePx[0], rect.y + pt[1] * rect.h / scenePx[1]];
}

/** The same rectangle moved to the origin: the space of a canvas that is placed on the picture. */
export function canvasRect(rect) {
  return usableRect(rect) ? { x: 0, y: 0, w: rect.w, h: rect.h } : null;
}

/** The size in device pixels of a canvas that covers the picture rectangle (the rule of video.js: round, at least 1). */
export function canvasSize(rect, dpr) {
  if (!usableRect(rect)) return null;
  const k = isNumber(dpr) && dpr > 0 ? dpr : 1;
  return { width: Math.max(1, Math.round(rect.w * k)), height: Math.max(1, Math.round(rect.h * k)) };
}

/** A point rounded to 0.1 px and held inside what the server accepts: x in [-W, 2W], y in [-H, 2H] (an area may reach outside the picture, but not far). */
export function clampScene(pt, scenePx) {
  if (!isPoint(pt) || !usableScene(scenePx)) return null;
  const [w, h] = scenePx;
  return [Math.min(2 * w, Math.max(-w, roundPx(pt[0]))), Math.min(2 * h, Math.max(-h, roundPx(pt[1])))];
}

/** Every point of `points` through fromScene / toScene. */
export const mapPoints = (points, fn, rect, scenePx) => points.map((p) => fn(p, rect, scenePx));

// ---------------------------------------------------------------------------------------------------------------------------------
// sorted keyframe lists
// ---------------------------------------------------------------------------------------------------------------------------------
/** Index of the first keyframe later than t (the length when there is none): the bisect_right of aoi.py. */
function bisectRight(kfs, t) {
  let lo = 0;
  let hi = kfs.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (t < kfs[mid].t_ms) hi = mid; else lo = mid + 1;
  }
  return lo;
}

/** Index of the first keyframe at t or later. */
function bisectLeft(kfs, t) {
  let lo = 0;
  let hi = kfs.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (kfs[mid].t_ms < t) lo = mid + 1; else hi = mid;
  }
  return lo;
}

const copyPoints = (points) => points.map((p) => [p[0], p[1]]);

// ---------------------------------------------------------------------------------------------------------------------------------
// the shape at a time (aoi.py: _locate, _shape, shape_at, present_at)
// ---------------------------------------------------------------------------------------------------------------------------------
/** Where time t lies for an area: {where: "in" | "before" | "after" | "gap" | "none", index, f}. index = the keyframe at or before t (-1 before the first), f = how
 *  far to the next keyframe (0 at a keyframe). "none" = t is not a number. */
function locate(kfs, t) {
  if (!(t - t === 0.0) || !kfs.length) return { where: "none", index: -1, f: 0 };           // NaN and infinity: never in view
  const i = bisectRight(kfs, t) - 1;
  if (i < 0) return { where: "before", index: -1, f: 0 };
  if (kfs[i].t_ms === t) return { where: "in", index: i, f: 0 };
  if (i === kfs.length - 1) return { where: "after", index: i, f: 0 };
  if (kfs[i].gap_after) return { where: "gap", index: i, f: 0 };
  return { where: "in", index: i, f: (t - kfs[i].t_ms) / (kfs[i + 1].t_ms - kfs[i].t_ms) };
}

/** The corners between two keyframes at time tMs: every corner a + (b - a) * f with f = (tMs - t_a) / (t_b - t_a), exactly as aoi.py does it. At f = 0 the first
 *  keyframe's corners are returned as they are, and two keyframes with identical corners give identical corners at every time. Outside [t_a, t_b] it
 *  extrapolates (shapeAt never asks for that); two keyframes at the same time give the first one's corners. A new array. */
export function lerpShape(kfA, kfB, tMs) {
  const span = kfB.t_ms - kfA.t_ms;
  if (!(span > 0)) return copyPoints(kfA.points);
  const f = (tMs - kfA.t_ms) / span;
  if (f === 0) return copyPoints(kfA.points);
  const a = kfA.points;
  const b = kfB.points;
  const n = Math.min(a.length, b.length);
  const out = new Array(n);
  for (let k = 0; k < n; k++) out[k] = [a[k][0] + (b[k][0] - a[k][0]) * f, a[k][1] + (b[k][1] - a[k][1]) * f];
  return out;
}

/** The area's shape at time tMs: {present, points, gap, exact, where, index, f}.
 *   present  the area is in view at tMs;   points  its corners [[x, y], ...] (a new array), null when it is not in view;
 *   gap      absent because it left the picture (tMs lies after a keyframe that has gap_after, before the next one); false before the first and after the last keyframe;
 *   exact    tMs is the time of a keyframe, so the points are that keyframe's own;
 *   where    "in" | "before" | "after" | "gap" | "none";   index  the keyframe at or before tMs (-1 before the first);   f  the mix towards the next keyframe. */
export function shapeAt(area, tMs) {
  const kfs = area.keyframes;
  const loc = locate(kfs, tMs);
  if (loc.where !== "in") return { present: false, points: null, gap: loc.where === "gap", exact: false, where: loc.where, index: loc.index, f: 0 };
  const a = kfs[loc.index];
  const exact = loc.f === 0;
  return { present: true, points: exact ? copyPoints(a.points) : lerpShape(a, kfs[loc.index + 1], tMs), gap: false, exact, where: "in", index: loc.index, f: loc.f };
}

/** Whether the area is in view at tMs. */
export function presentAt(area, tMs) {
  return locate(area.keyframes, tMs).where === "in";
}

/** [[first time, last time], ...]: the spans in which the area is in view (closed intervals), as aoi.presence_runs. */
export function presenceRuns(area) {
  const kfs = area.keyframes;
  const runs = [];
  let start = 0;
  for (let i = 0; i < kfs.length; i++) {
    if (i === kfs.length - 1 || kfs[i].gap_after) {
      runs.push([kfs[start].t_ms, kfs[i].t_ms]);
      start = i + 1;
    }
  }
  return runs;
}

/** True when the area is in view only at single instants (every span is one keyframe), that is for 0 seconds: the numbers then say "defined at one moment only". */
export function definedAtOneMomentOnly(area) {
  return area.keyframes.length > 0 && presenceRuns(area).every(([a, b]) => a === b);
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the point in a shape (aoi.py: _pip, point_in_polygon, contains)
// ---------------------------------------------------------------------------------------------------------------------------------
/** Whether (px, py) is inside the polygon `points` [[x, y], ...] by the rule of aoi.py: even-odd; a ray runs towards +x; an edge with ends (x1, y1), (x2, y2) with
 *  y1 < y2 is crossed when y1 <= y < y2 and x < x1 + (x2 - x1) * (y - y1) / (y2 - y1). Every edge is evaluated from its LOWER end whatever the order of the
 *  corners, horizontal edges are never crossed. On the outline: the side with the interior to the right and the upper edge count, the left side and the lower
 *  edge do not (a rectangle holds x0 <= x < x1 and y0 <= y < y1; of the corners only the top left is inside). Fewer than 3 corners, or a position that is not a
 *  number, contain nothing. */
export function pointInPolygon(points, px, py) {
  const n = points.length;
  if (n < 3 || !(px - px === 0.0 && py - py === 0.0)) return false;
  let inside = false;
  let bx = points[n - 1][0];
  let by = points[n - 1][1];
  for (let k = 0; k < n; k++) {
    const x = points[k][0];
    const y = points[k][1];
    if ((y > py) !== (by > py)) {
      let x1;
      let y1;
      let dx;
      let dy;
      if (by < y) { x1 = bx; y1 = by; dx = x - bx; dy = y - by; } else { x1 = x; y1 = y; dx = bx - x; dy = by - y; }
      if (px < x1 + dx * (py - y1) / dy) inside = !inside;
    }
    bx = x;
    by = y;
  }
  return inside;
}

/** Whether the area is in view at tMs AND (x, y) lies inside its shape at that moment: aoi.contains. */
export function contains(area, tMs, x, y) {
  const s = shapeAt(area, tMs);
  return s.present && pointInPolygon(s.points, x, y);
}

/** The ids of the areas of the document that are in view at tMs and contain the scene point (x, y), in the order of the document. */
export function areasAt(doc, tMs, x, y) {
  return doc.areas.filter((a) => contains(a, tMs, x, y)).map((a) => a.id);
}

/** Index of the corner of `shape` [[x, y], ...] nearest to `pt` within radiusPx (same space as the shape), else -1. Of two equally near corners the first. */
export function hitTestVertex(shape, pt, radiusPx) {
  if (!Array.isArray(shape) || !isPoint(pt) || !(radiusPx >= 0)) return -1;
  let best = -1;
  let bestD = radiusPx * radiusPx;
  for (let k = 0; k < shape.length; k++) {
    const dx = shape[k][0] - pt[0];
    const dy = shape[k][1] - pt[1];
    const d = dx * dx + dy * dy;
    if (d <= bestD && (best < 0 || d < bestD)) { best = k; bestD = d; }
  }
  return best;
}

/** The distance in px of `pt` from the outline of `shape` (the nearest point of any edge). For choosing an area by clicking near its line. */
export function distanceToOutline(shape, pt) {
  let best = Infinity;
  for (let k = 0; k < shape.length; k++) {
    const a = shape[k];
    const b = shape[(k + 1) % shape.length];
    const vx = b[0] - a[0];
    const vy = b[1] - a[1];
    const len2 = vx * vx + vy * vy;
    const u = len2 === 0 ? 0 : Math.min(1, Math.max(0, ((pt[0] - a[0]) * vx + (pt[1] - a[1]) * vy) / len2));
    best = Math.min(best, Math.hypot(pt[0] - (a[0] + u * vx), pt[1] - (a[1] + u * vy)));
  }
  return best;
}

/** Whether all corners lie within FLAT_PX of one line (or one point): such a shape contains nothing. */
export function isFlat(points) {
  if (points.length < 3) return true;
  const p0 = points[0];
  let far = null;
  let farD = 0;
  for (const p of points) {
    const d = Math.hypot(p[0] - p0[0], p[1] - p0[1]);
    if (d > farD) { far = p; farD = d; }
  }
  if (!far || farD < FLAT_PX) return true;
  const ux = (far[0] - p0[0]) / farD;
  const uy = (far[1] - p0[1]) / farD;
  return points.every((p) => Math.abs((p[0] - p0[0]) * uy - (p[1] - p0[1]) * ux) < FLAT_PX);
}

// ---------------------------------------------------------------------------------------------------------------------------------
// keyframes: finding them
// ---------------------------------------------------------------------------------------------------------------------------------
/** The nearest keyframe in time to tMs: {index, keyframe, dtMs} (dtMs = the distance, never negative), null for an area without keyframes. Two equally near: the earlier. */
export function nearestKeyframe(area, tMs) {
  const kfs = area.keyframes;
  if (!kfs.length) return null;
  const hi = bisectRight(kfs, tMs);
  let index = hi - 1;
  if (index < 0) index = 0;
  else if (hi < kfs.length && kfs[hi].t_ms - tMs < tMs - kfs[index].t_ms) index = hi;
  return { index, keyframe: kfs[index], dtMs: Math.abs(kfs[index].t_ms - tMs) };
}

/** Index of the keyframe at the (rounded) time tMs, else -1. */
export function keyframeIndexAt(area, tMs) {
  const t = roundMs(tMs);
  const kfs = area.keyframes;
  const j = bisectLeft(kfs, t);
  return j < kfs.length && kfs[j].t_ms === t ? j : -1;
}

/** The time of the last keyframe before tMs (rounded), or null. */
export function prevKeyframeMs(area, tMs) {
  const j = bisectLeft(area.keyframes, roundMs(tMs)) - 1;
  return j >= 0 ? area.keyframes[j].t_ms : null;
}

/** The time of the first keyframe after tMs (rounded), or null. */
export function nextKeyframeMs(area, tMs) {
  const j = bisectRight(area.keyframes, roundMs(tMs));
  return j < area.keyframes.length ? area.keyframes[j].t_ms : null;
}

/** Index of the first frame at or after tMs in the sorted list of frame stamps `frames` (the last one if there is none; -1 for no frames). To show the first frame
 *  of a span that starts at a keyframe: the frame BEFORE the keyframe's time still has the area out of view. */
export function frameAtOrAfter(frames, tMs) {
  if (!frames.length) return -1;
  let lo = 0;
  let hi = frames.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (frames[mid] < tMs) lo = mid + 1; else hi = mid;
  }
  return Math.min(lo, frames.length - 1);
}

/** Index of the last frame at or before tMs (0 if tMs is before the first; -1 for no frames). To show the last frame of a span that ends at a keyframe. */
export function frameAtOrBefore(frames, tMs) {
  if (!frames.length) return -1;
  let lo = 0;
  let hi = frames.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (frames[mid] <= tMs) lo = mid + 1; else hi = mid;
  }
  return Math.max(0, lo - 1);
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the document: finding, cleaning, checking, measuring
// ---------------------------------------------------------------------------------------------------------------------------------
export const findArea = (doc, id) => doc.areas.find((a) => a.id === id);

/** A document without areas. */
export const emptyDocument = (scenePx, revision = 0) => ({ version: 1, revision, scene_px: [scenePx[0], scenePx[1]], areas: [] });

/** A label as the server will keep it: control characters and the characters that change the direction of the text removed, a lone half of a surrogate pair
 *  replaced, spaces at both ends removed, nothing a person can see = "", at most 60 characters counted as Python counts them (code points). */
export function cleanLabel(text) {
  let s = String(text ?? "").replace(LABEL_BAD_ALL, "");
  let out = "";
  for (const ch of s) out += ch.length === 1 && ch >= "\ud800" && ch <= "\udfff" ? "\ufffd" : ch;
  s = out.trim();
  if (NO_NAME.test(s)) return "";
  return Array.from(s).slice(0, MAX_LABEL_CHARS).join("");
}

/** How a sentence calls an area: its label, or "(no label)". */
export const displayName = (label) => (typeof label === "string" && !NO_NAME.test(label) ? label : "(no label)");

/** "Area 1", "Area 2", ...: the first number that no area uses as its label. */
export function defaultLabel(doc) {
  const used = new Set(doc.areas.map((a) => a.label));
  let n = 1;
  while (used.has(`Area ${n}`)) n++;
  return `Area ${n}`;
}

/** A new id: 8 random hexadecimal characters ([0-9a-f], so within the server's [a-z0-9]{4,12}), never one that is in `taken`. It has no dashes and is far shorter
 *  than the ids of recordings, so it is never shaped like a UUID. `rng` returns a number in [0, 1) (Math.random by default; a test passes its own). */
export function newAreaId(rng = Math.random, taken = []) {
  const used = new Set(taken);
  for (let attempt = 0; attempt < 1000; attempt++) {
    let id = "";
    for (let k = 0; k < 8; k++) id += "0123456789abcdef"[Math.min(15, Math.floor(rng() * 16))];
    if (!used.has(id)) return id;
  }
  throw new Error("No free area id could be made.");
}

/** The last keyframe of every area has gap_after false (the server stores it that way); returns the SAME document when that already holds. */
export function normalizeDocument(doc) {
  let changed = false;
  const areas = doc.areas.map((a) => {
    const n = normalizeArea(a);
    if (n !== a) changed = true;
    return n;
  });
  return changed ? { ...doc, areas } : doc;
}

function normalizeArea(area) {
  const kfs = area.keyframes;
  const last = kfs[kfs.length - 1];
  if (!last || last.gap_after === false) return area;
  return { ...area, keyframes: [...kfs.slice(0, -1), { ...last, gap_after: false }] };
}

/** An answer of the server (or any parsed JSON) as a document of this page: only the known fields, the right types, the last gap_after false. Throws an Error
 *  with a plain sentence when the answer is not a list of areas at all. */
export function readDocument(raw) {
  const bad = () => new Error("GazeWake sent the areas in a form this page cannot read. Reload this page; if it happens again, restart GazeWake.");
  if (!raw || typeof raw !== "object" || !Array.isArray(raw.areas) || !usableScene(raw.scene_px)) throw bad();
  const areas = raw.areas.map((a) => {
    if (!a || typeof a.id !== "string" || !Array.isArray(a.keyframes)) throw bad();
    const keyframes = a.keyframes.map((k) => {
      if (!k || !isNumber(k.t_ms) || !Array.isArray(k.points) || !k.points.every(isPoint)) throw bad();
      return { t_ms: k.t_ms, gap_after: k.gap_after === true, points: copyPoints(k.points) };
    });
    return normalizeArea({ id: a.id, label: typeof a.label === "string" ? a.label : "", keyframes });
  });
  const revision = Number.isInteger(raw.revision) && raw.revision >= 0 ? raw.revision : 0;
  return { version: 1, revision, scene_px: [raw.scene_px[0], raw.scene_px[1]], areas };
}

/** The body of a save: {revision, scene_px, areas} with exactly the fields the server accepts, numbers rounded as stored. */
export function toWire(doc) {
  return {
    revision: doc.revision,
    scene_px: [doc.scene_px[0], doc.scene_px[1]],
    areas: doc.areas.map((a) => ({
      id: a.id,
      label: a.label,
      keyframes: a.keyframes.map((k) => ({ t_ms: roundMs(k.t_ms), gap_after: k.gap_after === true, points: k.points.map((p) => [roundPx(p[0]), roundPx(p[1])]) })),
    })),
  };
}

// ---- the size of the document the way the server counts it: UTF-8 bytes of the compact JSON of {version, scene_px, areas} as Python writes it
// (separators "," and ":", a whole number as a float: 100 is written 100.0, so JSON.stringify would count 2 bytes too few for each one).
function utf8Length(s) {
  let n = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length && s.charCodeAt(i + 1) >= 0xdc00 && s.charCodeAt(i + 1) <= 0xdfff) { n += 4; i++; }
    else n += 3;
  }
  return n;
}

function jsonBytes(v) {
  if (typeof v === "number") return Number.isInteger(v) ? String(v).length + 2 : String(v).length;      // 100 -> "100.0"
  if (typeof v === "boolean") return v ? 4 : 5;
  if (v === null) return 4;
  if (typeof v === "string") return utf8Length(JSON.stringify(v));
  if (Array.isArray(v)) {
    let n = 2 + Math.max(0, v.length - 1);
    for (const e of v) n += jsonBytes(e);
    return n;
  }
  let n = 2;
  let first = true;
  for (const k of Object.keys(v)) {
    n += (first ? 0 : 1) + utf8Length(JSON.stringify(k)) + 1 + jsonBytes(v[k]);
    first = false;
  }
  return n;
}

/** The bytes of the compact JSON of {"version", "scene_px", "areas"} (without the revision), counted as aoi_store.compact_json counts them. */
export function documentBytes(doc) {
  const w = toWire(doc);
  // (the version and the picture size are whole numbers in the file, not floats: no ".0" there)
  return `{"version":1,"scene_px":[${w.scene_px[0]},${w.scene_px[1]}],"areas":`.length + jsonBytes(w.areas) + 1;
}

function whoIs(n, label) {
  return typeof label === "string" && !NO_NAME.test(label) ? `area "${Array.from(label).slice(0, 40).join("")}"` : `area number ${n} (no name)`;
}

/** How much of the space for areas the document uses: {bytes, limit, fraction, over, sentence}; `sentence` is a plain sentence when it is over the limit, else null. */
export function budgetOf(doc, limits = LIMITS) {
  const limit = limits && isNumber(limits.bytes) ? limits.bytes : MAX_BYTES;
  const bytes = documentBytes(doc);
  let sentence = null;
  if (bytes > limit) {
    let big = 0;
    let most = -1;
    doc.areas.forEach((a, k) => {
      const size = jsonBytes(toWire({ ...doc, areas: [a] }).areas[0]);
      if (size > most) { most = size; big = k; }
    });
    const named = doc.areas.length ? `, and the ${whoIs(big + 1, doc.areas[big].label)} takes the most room` : "";
    sentence = `The areas are too large to save (the limit is ${grouped(limit)} bytes in all${named}), so remove keyframes you do not need.`;
  }
  return { bytes, limit, fraction: bytes / limit, over: bytes > limit, sentence };
}

/** How many bytes a typical keyframe with n corners takes (a time in the second hour of a recording, corners with four digits before the point and one after). */
export function typicalKeyframeBytes(nPoints) {
  const p = [1234.5, 678.9];
  return jsonBytes({ t_ms: 1234567.891, gap_after: false, points: Array.from({ length: nPoints }, () => p) }) + 1;       // + the comma between two keyframes
}

/** About how many keyframes with n corners fit in the whole document. */
export const keyframeCapacity = (nPoints, limits = LIMITS) => Math.floor(((limits && limits.bytes) || MAX_BYTES) / typicalKeyframeBytes(nPoints));

/** null when the document keeps every rule of the server, else ONE plain sentence for the first rule it breaks. A safety net behind the edits (they cannot
 *  make a document that fails this) and the check of the model before it saves. */
export function documentProblem(doc, limits = LIMITS) {
  const lim = { ...LIMITS, ...(limits || {}) };
  if (!doc || !Array.isArray(doc.areas) || !usableScene(doc.scene_px) || !Number.isInteger(doc.scene_px[0]) || !Number.isInteger(doc.scene_px[1])) {
    return "The size of the picture is not known, so the areas cannot be checked.";
  }
  const [w, h] = doc.scene_px;
  if (doc.areas.length > lim.areas) return `There are ${doc.areas.length} areas; GazeWake keeps at most ${lim.areas} per recording.`;
  const ids = new Set();
  for (let n = 1; n <= doc.areas.length; n++) {
    const a = doc.areas[n - 1];
    const who = whoIs(n, a.label);
    if (typeof a.label !== "string" || Array.from(a.label).length > lim.label_chars || LABEL_BAD_ANY.test(a.label)) {
      return `The ${who} has a label that is too long (the most is ${lim.label_chars} characters) or has a character that is not allowed.`;
    }
    if (typeof a.id !== "string" || !ID_PATTERN.test(a.id)) return `The ${who} has no valid id (it must be 4 to 12 lowercase letters or digits).`;
    if (ids.has(a.id)) return `The ${who} has the same id as another area.`;
    ids.add(a.id);
    if (!Array.isArray(a.keyframes) || !a.keyframes.length) return `The ${who} has no keyframes; it needs at least one.`;
    let prev = -Infinity;
    const count = a.keyframes[0].points.length;
    for (const k of a.keyframes) {
      if (!isNumber(k.t_ms) || Math.abs(k.t_ms) > MAX_T_MS || roundMs(k.t_ms) !== k.t_ms) return `In the ${who}, a keyframe has no usable time.`;
      if (!(k.t_ms > prev)) return `In the ${who}, the keyframes are not in time order.`;
      prev = k.t_ms;
      if (typeof k.gap_after !== "boolean") return `In the ${who}, a keyframe does not say whether the area leaves the picture after it.`;
      if (!Array.isArray(k.points) || k.points.length < lim.points_min || k.points.length > lim.points_max) {
        return `In the ${who}, a shape has ${Array.isArray(k.points) ? k.points.length : 0} corners; it needs ${lim.points_min} to ${lim.points_max}.`;
      }
      if (k.points.length !== count) return `In the ${who}, the shapes do not all have the same number of corners.`;
      for (const p of k.points) {
        if (!isPoint(p) || roundPx(p[0]) !== p[0] || roundPx(p[1]) !== p[1]) return `In the ${who}, a corner is not a usable number.`;
        if (p[0] < -w || p[0] > 2 * w || p[1] < -h || p[1] > 2 * h) return `In the ${who}, a corner is too far outside the picture.`;
      }
    }
  }
  return budgetOf(doc, lim).sentence;
}

// ---------------------------------------------------------------------------------------------------------------------------------
// the edits (each returns a NEW document; areas that did not change are shared with the old one; nothing is ever changed in place)
// ---------------------------------------------------------------------------------------------------------------------------------
function areaIndex(doc, id) {
  const i = doc.areas.findIndex((a) => a.id === id);
  if (i < 0) refuse("That area does not exist any more.", "unknown_area");
  return i;
}

function withArea(doc, i, area) {
  const next = normalizeArea(area);
  if (next === doc.areas[i]) return doc;
  const areas = doc.areas.slice();
  areas[i] = next;
  return { ...doc, areas };
}

function usableTime(t) {
  if (!isNumber(t) || Math.abs(t) > MAX_T_MS) refuse("That moment is not a usable time.", "bad_time");
  return roundMs(t);
}

function pointOrRefuse(pt, scenePx) {
  const c = clampScene(pt, scenePx);
  if (!c) refuse("That position is not a usable number.", "bad_point");
  return c;
}

/** Rounds and clamps the clicked corners, drops a corner that repeats the one before it (a double click) and a last corner that repeats the first. */
export function cleanPolygon(points, scenePx) {
  const out = [];
  for (const p of points) {
    const c = pointOrRefuse(p, scenePx);
    const last = out[out.length - 1];
    if (!last || last[0] !== c[0] || last[1] !== c[1]) out.push(c);
  }
  if (out.length > 1 && out[0][0] === out[out.length - 1][0] && out[0][1] === out[out.length - 1][1]) out.pop();
  return out;
}

/** Adds a complete area {id, label, keyframes} (a new object is stored; the argument is not changed). Refuses at 30 areas, for an id that is used, and for anything the
 *  server would refuse. */
export function addArea(doc, area) {
  if (doc.areas.length >= MAX_AREAS) {
    refuse(`There are already ${MAX_AREAS} areas, which is the most GazeWake keeps for one recording. Delete one before adding another.`, "too_many_areas");
  }
  if (doc.areas.some((a) => a.id === area.id)) refuse("Another area already uses this internal id.", "duplicate_id");
  const clean = {
    id: area.id,
    label: cleanLabel(area.label),
    keyframes: area.keyframes.map((k) => ({ t_ms: roundMs(k.t_ms), gap_after: k.gap_after === true, points: k.points.map((p) => pointOrRefuse(p, doc.scene_px)) })),
  };
  const next = { ...doc, areas: [...doc.areas, normalizeArea(clean)] };
  const problem = documentProblem(next);
  if (problem) refuse(problem, "invalid");
  return next;
}

/** "Finish": a new area with its FIRST keyframe at time t_ms (the showing frame, rounded here) and the clicked corners (scene pixels). Refuses fewer than 3 or more
 *  than 24 corners (after a double click's repeated corner is dropped), corners on one line, and a 31st area. `id` and `label` are made when not given (`rng`
 *  is the random source for the id). */
export function finishArea(doc, { id, label, t_ms, points, rng } = {}) {
  const pts = cleanPolygon(points || [], doc.scene_px);
  if (pts.length < MIN_POINTS) refuse(`An area needs at least ${MIN_POINTS} corners. Click ${MIN_POINTS} or more points on the picture.`, "too_few_points");
  if (pts.length > MAX_POINTS) refuse(`An area can have at most ${MAX_POINTS} corners.`, "too_many_points");
  if (isFlat(pts)) refuse("These corners lie on one line, so the area would be empty. Click corners that enclose part of the picture.", "flat");
  const t = usableTime(t_ms);
  const newId = id ?? newAreaId(rng, doc.areas.map((a) => a.id));
  return addArea(doc, { id: newId, label: label == null ? defaultLabel(doc) : label, keyframes: [{ t_ms: t, gap_after: false, points: pts }] });
}

/** The corners for a new keyframe at (rounded) time t: the interpolated shape when the area is in view then (so grabbing a handle does not make the outline jump), else a
 *  copy of the nearest keyframe's shape (the dashed ghost of the editor). Rounded and clamped. */
function cornersFor(area, t, scenePx) {
  const s = shapeAt(area, t);
  const source = s.present ? s.points : nearestKeyframe(area, t).keyframe.points;
  return source.map((p) => clampScene(p, scenePx));
}

/** The keyframes of `area` with one at time t: the existing one, or a new one inserted in time order (gap_after false). -> {kfs, index, created}. */
function ensureKeyframe(area, t, scenePx) {
  const kfs = area.keyframes;
  const j = bisectLeft(kfs, t);
  if (j < kfs.length && kfs[j].t_ms === t) return { kfs, index: j, created: false };
  const fresh = { t_ms: t, gap_after: false, points: cornersFor(area, t, scenePx) };
  return { kfs: [...kfs.slice(0, j), fresh, ...kfs.slice(j)], index: j, created: true };
}

/** Makes sure there is a keyframe at time tMs (rounded). Where the area is in view the new keyframe keeps the shape exactly as it is; where it is absent (before the
 *  first keyframe, after the last, or in a gap) it is a copy of the NEAREST keyframe's shape and no existing mark changes. With { afterGap: true } the keyframe
 *  before it also gets gap_after: the area is out of view from there until this new keyframe ("comes back here"). With a keyframe at that time already, the
 *  document is returned as it is (but for the afterGap mark). */
export function addKeyframe(doc, areaId, tMs, { afterGap = false } = {}) {
  const i = areaIndex(doc, areaId);
  const area = doc.areas[i];
  const t = usableTime(tMs);
  const { kfs, index } = ensureKeyframe(area, t, doc.scene_px);
  let list = kfs;
  if (afterGap && index > 0 && !list[index - 1].gap_after) {
    list = list === area.keyframes ? list.slice() : list;
    list[index - 1] = { ...list[index - 1], gap_after: true };
  }
  if (list === area.keyframes) return doc;
  return withArea(doc, i, { ...area, keyframes: list });
}

/** Moves corner `vertex` of the area's shape at time tMs (rounded) to `pt` (scene pixels, rounded and clamped to what the server accepts). If the area has no keyframe at
 *  that time one is made first, as addKeyframe does it, so the person drags a corner at the frame that is showing and that frame becomes a keyframe. */
export function moveVertex(doc, areaId, tMs, vertex, pt) {
  const i = areaIndex(doc, areaId);
  const area = doc.areas[i];
  if (!Number.isInteger(vertex) || vertex < 0 || vertex >= area.keyframes[0].points.length) refuse("That corner does not exist.", "bad_vertex");
  const to = pointOrRefuse(pt, doc.scene_px);
  const { kfs, index } = ensureKeyframe(area, usableTime(tMs), doc.scene_px);
  const k = kfs[index];
  if (k.points[vertex][0] === to[0] && k.points[vertex][1] === to[1] && kfs === area.keyframes) return doc;
  const list = kfs.slice();
  list[index] = { ...k, points: k.points.map((p, n) => (n === vertex ? to : p)) };
  return withArea(doc, i, { ...area, keyframes: list });
}

/** "Same shape for the whole stretch": the shape the area has at atMs (or, where it is absent, the nearest keyframe's; atMs defaults to the start) becomes the shape
 *  of keyframes at BOTH ends t0Ms and t1Ms, and every keyframe between the two ends (and at them) is removed, so the area is exactly that shape from t0 to t1 and counts
 *  for the whole stretch. Keyframes before t0 and after t1 stay. Refuses an end before the start. */
export function sameShapeForStretch(doc, areaId, t0Ms, t1Ms, atMs) {
  const i = areaIndex(doc, areaId);
  const area = doc.areas[i];
  const t0 = usableTime(t0Ms);
  const t1 = usableTime(t1Ms);
  if (t1 < t0) refuse("The end of the stretch must come after its start.", "bad_stretch");
  const at = atMs == null ? t0 : usableTime(atMs);
  const points = cornersFor(area, at, doc.scene_px);
  const before = area.keyframes.filter((k) => k.t_ms < t0);
  const after = area.keyframes.filter((k) => k.t_ms > t1);
  const mid = [{ t_ms: t0, gap_after: false, points }];
  if (t1 > t0) mid.push({ t_ms: t1, gap_after: false, points: copyPoints(points) });
  return withArea(doc, i, { ...area, keyframes: [...before, ...mid, ...after] });
}

/** Sets "the area leaves the picture after this frame" (value true) or clears it (false) for the keyframe at tMs. With true the area must be in view at tMs; between two
 *  keyframes a keyframe is made there first (the shape stays as it is). Refused for the LAST keyframe (nothing follows it, the area ends there anyway; to bring the
 *  area back later add that later keyframe with { afterGap: true }). Clearing needs a keyframe at that time. */
export function setGapAfter(doc, areaId, tMs, value = true) {
  const i = areaIndex(doc, areaId);
  const area = doc.areas[i];
  const t = usableTime(tMs);
  const last = area.keyframes[area.keyframes.length - 1];
  const noLater = () => refuse("This is the last keyframe, so the area already ends here. To make it come back later, add a keyframe at that later frame.", "last_keyframe");
  if (value === false) {
    const j = keyframeIndexAt(area, t);
    if (j < 0) refuse("There is no keyframe at this frame.", "no_keyframe");
    if (!area.keyframes[j].gap_after) return doc;
    const list = area.keyframes.slice();
    list[j] = { ...list[j], gap_after: false };
    return withArea(doc, i, { ...area, keyframes: list });
  }
  if (!locateIn(area, t)) refuse("The area is not in view at this frame, so it cannot leave the picture after it.", "not_in_view");
  if (last.t_ms === t) noLater();
  const { kfs, index } = ensureKeyframe(area, t, doc.scene_px);
  if (kfs[index].gap_after) return doc;
  const list = kfs.slice();
  list[index] = { ...list[index], gap_after: true };
  return withArea(doc, i, { ...area, keyframes: list });
}

const locateIn = (area, t) => locate(area.keyframes, t).where === "in";

/** Removes the keyframe at tMs. An area keeps at least one keyframe (refused for the only one). When the removed keyframe carried gap_after the mark moves to the
 *  keyframe before it, so a gap does not close by itself. */
export function removeKeyframe(doc, areaId, tMs) {
  const i = areaIndex(doc, areaId);
  const area = doc.areas[i];
  const j = keyframeIndexAt(area, tMs);
  if (j < 0) refuse("There is no keyframe at this frame.", "no_keyframe");
  if (area.keyframes.length === 1) refuse("This is the only keyframe of the area. Delete the area instead, or add another keyframe first.", "only_keyframe");
  const list = area.keyframes.slice();
  const [gone] = list.splice(j, 1);
  if (gone.gap_after && j > 0) list[j - 1] = { ...list[j - 1], gap_after: true };
  return withArea(doc, i, { ...area, keyframes: list });
}

/** Gives the area a new label (cleaned by cleanLabel); the same document back when nothing changes. */
export function renameArea(doc, areaId, label) {
  const i = areaIndex(doc, areaId);
  const clean = cleanLabel(label);
  if (clean === doc.areas[i].label) return doc;
  return withArea(doc, i, { ...doc.areas[i], label: clean });
}

/** Removes the area (the model keeps the document it had, so the delete can be undone). */
export function deleteArea(doc, areaId) {
  const i = areaIndex(doc, areaId);
  return { ...doc, areas: doc.areas.filter((_, k) => k !== i) };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// colors: view state of this page, NOT part of the document (the server refuses a color field). A map {areaId: colorKey}.
// ---------------------------------------------------------------------------------------------------------------------------------
/** Eight colors that differ for people with weak color vision as far as eight can (a label is always shown beside the color), none of them the yellow of the
 *  gaze point. `light` and `dark` are the values for a light and a dark page. */
export const PALETTE = Object.freeze([
  { key: "orange", name: "Orange", light: "#d97706", dark: "#fbbf24" },
  { key: "sky", name: "Sky blue", light: "#0284c7", dark: "#38bdf8" },
  { key: "green", name: "Green", light: "#059669", dark: "#34d399" },
  { key: "red", name: "Red", light: "#dc2626", dark: "#f87171" },
  { key: "pink", name: "Pink", light: "#c026d3", dark: "#e879f9" },
  { key: "blue", name: "Blue", light: "#2563eb", dark: "#60a5fa" },
  { key: "violet", name: "Violet", light: "#7c3aed", dark: "#a78bfa" },
  { key: "lime", name: "Lime", light: "#65a30d", dark: "#a3e635" },
].map((c) => Object.freeze(c)));

export const colorKeys = () => PALETTE.map((c) => c.key);
export const colorInfo = (key) => PALETTE.find((c) => c.key === key) || null;

/** A color that depends only on the id (a stable guess when nothing was chosen). */
export function defaultColorKey(areaId) {
  let h = 2166136261;
  for (let k = 0; k < areaId.length; k++) h = Math.imul(h ^ areaId.charCodeAt(k), 16777619) >>> 0;
  return PALETTE[h % PALETTE.length].key;
}

/** The color key of an area: the chosen one, else the default of its id. */
export const colorOf = (colors, areaId) => (colors && colorInfo(colors[areaId]) ? colors[areaId] : defaultColorKey(areaId));

/** The first palette color that none of `ids` has (the first in the palette's order when all are used: the least used one). */
export function firstUnusedColor(colors, ids) {
  const count = new Map(PALETTE.map((c) => [c.key, 0]));
  for (const id of ids) count.set(colorOf(colors, id), count.get(colorOf(colors, id)) + 1);
  let best = PALETTE[0].key;
  for (const c of PALETTE) if (count.get(c.key) < count.get(best)) best = c.key;
  return best;
}

/** A new map with the area's color set; refuses an unknown color. */
export function setColor(colors, areaId, key) {
  if (!colorInfo(key)) refuse("That color is not one of the colors GazeWake offers.", "bad_color");
  return { ...colors, [areaId]: key };
}

// ---------------------------------------------------------------------------------------------------------------------------------
// after "saved somewhere else": my areas combined with the newer ones, area by area
// ---------------------------------------------------------------------------------------------------------------------------------
const sameArea = (a, b) => JSON.stringify(toWire({ scene_px: [1, 1], revision: 0, areas: [a] }).areas[0]) === JSON.stringify(toWire({ scene_px: [1, 1], revision: 0, areas: [b] }).areas[0]);

/** Whether two lists of areas hold the same areas in the same order, as they would be saved. */
export const sameAreas = (a, b) => a.length === b.length && a.every((x, k) => sameArea(x, b[k]));

/** Combines MY list with the SERVER's after somebody else saved in between. `base` = the list as the server last confirmed it to me. Nothing I did is lost: an area I added
 *  stays, an area I changed stays as I made it (my change wins over the other window's change of the same area), an area I deleted stays deleted unless the other window
 *  changed it meanwhile (counted in `overridden`), an area only the other window has stays. The order is the server's, then my new areas. At most `max` areas are kept
 *  (`dropped` = my new areas that no longer fit). -> {areas, overridden, dropped}. */
export function mergeAreas(base, mine, server, max = MAX_AREAS) {
  const by = (list) => new Map(list.map((a) => [a.id, a]));
  const B = by(base);
  const M = by(mine);
  const out = [];
  let overridden = 0;
  for (const s of server) {
    const b = B.get(s.id);
    const m = M.get(s.id);
    if (!m) {
      if (b && !sameArea(s, b)) { out.push(s); overridden++; } else if (!b) out.push(s);       // I deleted it: gone, unless the other window changed it
    } else if (!b) out.push(m);                                                                  // both added it: mine
    else out.push(sameArea(m, b) ? s : m);                                                      // untouched by me: theirs; changed by me: mine
  }
  const have = new Set(out.map((a) => a.id));
  const inServer = new Set(server.map((s) => s.id));
  let dropped = 0;
  for (const m of mine) {
    if (inServer.has(m.id) || have.has(m.id)) continue;
    const b = B.get(m.id);
    if (b && sameArea(m, b)) continue;                                                          // the other window deleted it and I left it alone: gone
    if (out.length >= max) { dropped++; continue; }                                            // (my new area, or one I changed that the other window deleted)
    out.push(m);
    have.add(m.id);
  }
  return { areas: out.slice(0, max), overridden, dropped };
}
