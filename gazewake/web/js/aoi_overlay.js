// Areas of interest: the drawing overlay. It lays its own canvas over the picture of the scene video (ctx.scene of js/video.js), draws the outlines of the
// areas of the model (js/aoi_model.js) for the frame that is SHOWING, and turns clicks, drags and keys into the edits of js/aoi_geometry.js.
//
//   const overlay = createOverlay({ ctx, model });
//   overlay.setVisible(true);                 // the Areas tab is shown: outlines and handles are drawn; false: nothing is drawn, no pointer or key is taken
//   overlay.beginNewArea();                   // "New area": the canvas is armed, every click is a corner (3 to 24); Enter / Finish ends, Escape / Cancel stops
//   overlay.finish(); overlay.cancel();
//   overlay.actions.sameShapeForStretch() | addKeyframeHere() | leavesPicture() | removeKeyframe() | prevKeyframe() | nextKeyframe()     // -> { ok, message }
//   overlay.state();  overlay.onState(fn) -> off;  overlay.resize();  overlay.destroy();
//
// THE PICTURE. Everything is read from ctx.scene EVERY time it is needed and never kept without checking (the video part may be mounted after this one, may be
// absent, and goes away with its panel, taking the stage and this canvas with it). While there is no picture the state says noVideo and the message says so in
// plain words. The canvas (canvas.aoi-layer) is its OWN layer inside the stage, placed with the very rectangle and device-pixel ratio that layout() of video.js
// gives .gaze-layer (which video.js clears at every frame and which is never used here). It is created on first need and hidden whenever the tab is not shown.
// Coordinates of the areas are pixels of the camera picture; the canvas lies on the picture only, so a click is mapped with the canvas's own box:
// scene x = (clientX - canvas left) / canvas width * width_px (the same for y; toScene of aoi_geometry.js does it).
// TOLERANCE. The rectangle is the one video.js computes from the stage's whole-number clientWidth and clientHeight, as for the gaze layer, so that the gaze point and the
// outlines always agree with each other. The <video> element itself is laid out in the stage's fractional box, so the picture the person sees can lie up to about half a
// CSS pixel away from this rectangle (measured: 0.47 px at a 290 x 177 px stage; about 3 scene pixels of a 1600 px wide camera shown 236 px wide). That is small against the
// accuracy of the gaze and is accepted; changing it means moving the existing gaze overlay (video.js), which this part must not do.
//
// ARMING. pointer-events of the canvas are ON only while a drawing or an area is selected for editing (and the tab is shown); they are set from here, never
// by a style sheet. Then the canvas also stops click, dblclick, pointerdown and mousedown from reaching the stage, whose click plays and pauses the video; and because the
// canvas covers the PICTURE only, the same four events on the rest of the stage (the bars beside or above the picture) are taken in the capture phase on the stage while
// the canvas is armed (a click there says in a sentence that it was ignored). Idle, nothing is taken: a click on the picture plays and pauses as always. (An area that
// is selected is being edited, so while one is selected a click on the picture does not play; Space does, and Escape ends the editing.)
//
// KEYS (on the canvas, so while it has the focus; beginNewArea() gives it the focus). Drawing: Enter finishes, Escape cancels, Backspace removes the last corner.
// Editing: Escape ends the editing (the area is deselected), Enter and Backspace do nothing. These three keys call preventDefault and stopPropagation whenever they are
// taken, so the handlers on the document never see them: the annotation editor does not open on Enter although an annotation is selected (annotations.js), Escape does
// not close the analysis drawer or clear the selected annotation, Backspace does not go back. While an area is being DRAWN, Enter and Escape are taken wherever the focus
// is (the person may have clicked the scrub bar or a line of text; the page says "press Enter"), except in a control that uses the key itself (a text box, a list box,
// a button's Enter ...); Backspace needs the focused canvas. A held key does one thing: its auto-repeats are taken and ignored, even after the first press has disarmed
// the canvas. Every other key is left alone (Space and the arrows still play and step the video, digits and Delete still belong to the annotations, M to the drawer);
// Ctrl, Alt and Meta combinations too, so Ctrl+Z and Ctrl+Y remain the annotations' (the areas have the Undo and Redo buttons).
//
// ONE PICTURE. All corners of a new area are placed on the picture that showed when the first corner was clicked (the video may be moved on by the scrub bar, Space or
// the arrow keys). A corner clicked on another picture is refused with a sentence; Finish makes the first keyframe at the frame of the FIRST corner and says so.
//
// TIME. A keyframe is made at roundMs(ctx.scene.frameMs()), the stamp of the frame that is showing, never at clock.t; a gesture (a corner drag) takes that time ONCE,
// when the corner is grabbed. The outline of an area is drawn for the same time. Edits are the pure functions of aoi_geometry.js applied through model.edit(), so
// every refusal arrives as a plain sentence and leaves nothing changed.
//
// WHAT IS ADDED to the contract (nothing is removed from it):
//   overlay.setStretch({ t0_ms, t1_ms } | null)   the stretch that "Same shape for the whole stretch" uses (the tab's picker); also accepted as the argument of
//                                                 actions.sameShapeForStretch({ t0_ms, t1_ms }); without both, the whole recording (0 to the duration)
//   overlay.actions.comesBackHere()               "Area comes back here": a keyframe here, the area out of view between its last keyframe and this frame
//   overlay.state().canComeBack                   the area ends before this frame, so comesBackHere() is possible
//   overlay.state().canPrev, .canNext             the area has a keyframe before / after this frame (for the two buttons)
//   overlay.state().hasKeyframeHere               a keyframe EXACTLY at the showing frame's stamp ("Add keyframe here" is refused then)
//   overlay.state().canRemoveKeyframe             a keyframe that belongs to the showing frame (nearest to it; also one between frames, such as a stretch end), which "Remove
//                                                 this keyframe" removes; a stretch end can thus be removed from the frame next to it where the area is not drawn yet
//   overlay.state().notice, .noticeId             the sentence of the last thing that happened ("" when none stands for this frame) and a counter that grows with every new one,
//                                                 so that the tab can announce it once
//   overlay.removeLastCorner() -> { ok, message }  the "Remove last corner" button (the same as Backspace while drawing)
//   overlay.canvas, overlay.armed                 the element (null before it exists) and whether it takes pointer and keys now
//   finish() also answers { id } of the new area
// The corners of a polygon made here lie inside the picture (a drag past the edge stops at the edge); a document that already has corners outside is shown as it is.
import {
  MAX_POINTS, MIN_POINTS, canvasSize, colorInfo, definedAtOneMomentOnly, displayName, distanceToOutline, firstUnusedColor, fromScene, hitTestVertex,
  keyframeIndexAt, moveVertex, nearestKeyframe, pointInPolygon, removeKeyframe as removeKeyframeEdit, roundMs, sameShapeForStretch as sameShapeEdit,
  setGapAfter, shapeAt, toScene, addKeyframe as addKeyframeEdit,
} from "./aoi_geometry.js";

/** Sizes are CSS pixels of the canvas (the picture rectangle). */
export const STYLE = {
  lineWidth: 2.5,
  selectedWidth: 3.5,
  casing: 3,                       // extra width of the dark line under every line, so that an outline shows on a bright picture too
  casingColor: "rgba(0, 0, 0, 0.72)",
  fillAlpha: 0.1,
  selectedFillAlpha: 0.16,
  ghostDash: [8, 6],               // the shape of an area that is not in view here: a dashed line (the pattern, not only the colour, tells it)
  handleRadius: 6.5,
  hitRadius: 10,                   // a corner is grabbed within this distance of its centre
  minDrag: 3,                      // a press that moves less than this is a click, not a drag
  sameCorner: 2,                   // a click this near the one before is a double click: one corner
  font: "600 12px system-ui, -apple-system, 'Segoe UI', sans-serif",
};

export const TEXT = {
  noVideo: "No video is shown, so areas cannot be drawn. The numbers are still available.",
  notShown: "Open the Areas tab to draw or change areas.",
  loading: "The areas are still loading.",
  noArea: "Choose an area first (click its name in the list, or draw a new one).",
  idle: "Press New area, then click the corners of the shape on the picture.",
  draw: ("Click the corners of the area on the picture (3 to 24 corners; corners are placed with the mouse, a pen or a finger). "
    + "Press Finish or Enter when the shape is complete, Backspace to remove the last corner, Escape to stop."),
  outside: "That click was beside the picture, so it was ignored. Click on the picture itself.",
  tooMany: `An area can have at most ${MAX_POINTS} corners. Press Finish.`,
  oneMoment: ("This area is defined at one moment only. Step to another frame and drag a corner, or press \"Same shape for the whole stretch\" "
    + "or \"Add keyframe here\", so that it exists for more than this frame."),
  edit: ("Drag a corner to change the shape at this frame. A frame where you change it becomes a keyframe; between keyframes the corners move in a straight line. "
    + "While an area is selected a click on the picture does not play the video: use the Play button or the space bar, or press Escape to stop editing."),
};

const finite = (v) => typeof v === "number" && Number.isFinite(v);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const quote = (area) => `"${displayName(area.label)}"`;

/** "1:23.4": minutes, seconds and tenths. */
export function timeText(ms) {
  const tenths = Math.max(0, Math.round(ms / 100));
  const m = Math.floor(tenths / 600);
  const s = (tenths % 600) / 10;
  return `${m}:${s.toFixed(1).padStart(4, "0")}`;
}

/** Index of the frame stamp in the sorted `world` that is nearest to t (the earlier one of two equally near), -1 when there are no frames. */
export function nearestFrame(world, t) {
  const n = world.length;
  if (!n) return -1;
  let lo = 0;
  let hi = n;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (world[mid] <= t) lo = mid + 1; else hi = mid;
  }
  if (lo === 0) return 0;
  if (lo === n) return n - 1;
  return t - world[lo - 1] <= world[lo] - t ? lo - 1 : lo;
}

/** How many keyframes of `kfs` lie at or before x. */
function countUpTo(kfs, x) {
  let lo = 0;
  let hi = kfs.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (kfs[mid].t_ms <= x) lo = mid + 1; else hi = mid;
  }
  return lo;
}

/** The times between which frame i is the nearest one: (lo, hi]. */
function frameSpan(world, i) {
  return [i > 0 ? (world[i - 1] + world[i]) / 2 : -Infinity, i < world.length - 1 ? (world[i] + world[i + 1]) / 2 : Infinity];
}

/** Index of the keyframe of `area` that belongs to frame i (its time is nearer to this frame than to any other; a time before the first frame or after the last belongs to
 *  those), the nearest one to the frame's stamp when there are two; else -1. A keyframe made on a frame is exactly there; the ends of a stretch lie between frames. */
export function keyframeAtFrame(area, world, i) {
  if (i < 0) return -1;
  const kfs = area.keyframes;
  const [lo, hi] = frameSpan(world, i);
  const from = lo === -Infinity ? 0 : countUpTo(kfs, lo);
  const to = hi === Infinity ? kfs.length : countUpTo(kfs, hi);
  let best = -1;
  for (let j = from; j < to; j++) {
    if (best < 0 || Math.abs(kfs[j].t_ms - world[i]) < Math.abs(kfs[best].t_ms - world[i])) best = j;
  }
  return best;
}

export function createOverlay({ ctx, model } = {}) {
  if (!ctx || !model) throw new TypeError("createOverlay needs { ctx, model }.");

  let canvas = null;
  let g = null;
  let bound = null;                          // { scene, offFrame, offLayout }: the scene this overlay listens to
  let placed = null;                         // { x, y, w, h, dpr }: where the canvas is now (CSS pixels of the stage)
  let visible = false;
  let destroyed = false;
  let drawing = false;
  let corners = [];                          // scene pixels of the corners clicked so far
  let hover = null;                          // [x, y] of the pointer over the canvas (CSS pixels of the canvas), for the line from the last corner
  let drag = null;                           // a corner being dragged
  let pressed = null;                        // the id of the pointer the canvas holds (pressed on it and not yet released)
  let transient = null;                      // { text, stamp }: the sentence of the last thing that happened, and the frame it is about (it is shown while that frame shows)
  let stretch = null;                        // { t0_ms, t1_ms } set by setStretch
  let drawStamp = null;                      // the stamp of the frame the corners are placed on (set by the first corner; the video must not move on while an area is drawn)
  let heldKey = null;                        // a key the overlay has taken and that is still held down: its auto-repeats are the overlay's too (the canvas may be disarmed by then)
  let noticeSeq = 0;                         // counts the sentences of things that happened, so that a listener can tell a new one from an old one that is said again
  let keyDoc = null;                         // the document whose keys are watched (see onDocKeyDown)
  let lastKey = "";
  let timer = 0;
  const listeners = new Set();
  const win = () => (canvas && canvas.ownerDocument.defaultView) || window;

  // ------------------------------------------------------------------------------------------------------------------------------
  // the picture
  // ------------------------------------------------------------------------------------------------------------------------------
  const liveScene = () => ctx.scene || null;
  const worldOf = () => (ctx.data && ctx.data.world) || [];
  const scenePx = () => model.scenePx;
  /** The showing frame as { stamp, t, index } (t = the stamp rounded as a keyframe stores it), or null when there is no picture. */
  function showing() {
    const s = liveScene();
    if (!s || !s.rect()) return null;
    const stamp = s.frameMs();
    if (!finite(stamp)) return null;
    return { stamp, t: roundMs(stamp), index: nearestFrame(worldOf(), stamp) };
  }

  function ensureCanvas(stage) {
    if (!canvas) {
      canvas = stage.ownerDocument.createElement("canvas");
      canvas.className = "aoi-layer";
      canvas.hidden = true;
      canvas.tabIndex = -1;
      canvas.setAttribute("aria-hidden", "true");
      canvas.style.position = "absolute";
      canvas.style.pointerEvents = "none";
      canvas.style.touchAction = "none";
      canvas.style.userSelect = "none";
      g = canvas.getContext("2d");
      canvas.addEventListener("pointerdown", onPointerDown);
      canvas.addEventListener("pointermove", onPointerMove);
      canvas.addEventListener("pointerup", onPointerUp);
      canvas.addEventListener("pointercancel", onPointerCancel);
      canvas.addEventListener("lostpointercapture", onPointerCancel);
      canvas.addEventListener("pointerleave", onPointerLeave);
      canvas.addEventListener("mousedown", stop);
      canvas.addEventListener("click", stop);
      canvas.addEventListener("dblclick", stop);
      canvas.addEventListener("keydown", onKeyDown);
    }
    if (canvas.parentNode !== stage) {
      const gaze = stage.querySelector(".gaze-layer");
      if (gaze) gaze.after(canvas); else stage.append(canvas);
    }
    if (!keyDoc) {
      keyDoc = stage.ownerDocument;
      keyDoc.addEventListener("keydown", onDocKeyDown, true);
      keyDoc.addEventListener("keyup", onDocKeyUp, true);
      if (keyDoc.defaultView) keyDoc.defaultView.addEventListener("blur", onWindowBlur);
    }
  }

  // The stage's own click plays and pauses the video, and the canvas covers the PICTURE only: a click in a bar beside or above the picture would reach the stage. While
  // the canvas is armed such a click is taken here, in the capture phase, before the stage's own listener (video.js) sees it. Idle, nothing is taken.
  const STAGE_EVENTS = ["click", "dblclick", "pointerdown", "mousedown"];
  function onStageEvent(e) {
    if (!armed() || e.target === canvas) return;
    e.stopImmediatePropagation();
    if (e.type === "click") { note(TEXT.outside); refresh(); }
  }

  function bind(scene) {
    bound = { scene, stage: scene.stage, offFrame: scene.onFrame(onFrame), offLayout: scene.onLayout(onLayout) };
    for (const type of STAGE_EVENTS) bound.stage.addEventListener(type, onStageEvent, true);
    ensureCanvas(scene.stage);
  }

  function unbind() {
    if (!bound) return;
    bound.offFrame();
    bound.offLayout();
    for (const type of STAGE_EVENTS) bound.stage.removeEventListener(type, onStageEvent, true);
    bound = null;
    cancelDrag();
    drawing = false;
    drawStamp = null;
    corners = [];
    hover = null;
    placed = null;
    if (canvas) { canvas.hidden = true; canvas.remove(); }
  }

  /** Looks at ctx.scene again. -> true when the picture the overlay is bound to changed (appeared, went away, was replaced). */
  function sync() {
    if (destroyed) return false;
    const s = liveScene();
    let changed = false;
    if (bound && bound.scene !== s) { unbind(); changed = true; }
    if (visible && s && !bound) { bind(s); changed = true; }
    else if (bound && canvas && canvas.parentNode !== bound.scene.stage) { ensureCanvas(bound.scene.stage); changed = true; }
    return changed;
  }

  /** The canvas lies where the gaze layer lies, with the pixel grid of the current display scaling. */
  function place() {
    const r = visible && bound ? bound.scene.rect() : null;
    if (!r || !canvas || !scenePx()) {
      if (canvas) canvas.hidden = true;
      placed = null;
      return;
    }
    const dpr = win().devicePixelRatio || 1;
    const size = canvasSize(r, dpr);
    canvas.style.left = `${r.x}px`;
    canvas.style.top = `${r.y}px`;
    canvas.style.width = `${r.w}px`;
    canvas.style.height = `${r.h}px`;
    if (canvas.width !== size.width || canvas.height !== size.height) { canvas.width = size.width; canvas.height = size.height; }       // (this clears it)
    canvas.hidden = false;
    placed = { x: r.x, y: r.y, w: r.w, h: r.h, dpr };
  }

  // ------------------------------------------------------------------------------------------------------------------------------
  // what is going on
  // ------------------------------------------------------------------------------------------------------------------------------
  const selectedArea = () => (model.loaded ? model.selected : null);
  const modeNow = () => {
    if (!visible || !showing() || !model.loaded) return "idle";
    if (drawing) return "drawing";
    return selectedArea() ? "editing" : "idle";
  };
  const armed = () => !destroyed && !!canvas && !canvas.hidden && !!placed && modeNow() !== "idle";

  /** The selected area as it is drawn at the showing frame: { area, t, points (scene), ghost, where } or null. A ghost is the nearest keyframe's shape of an area that is not in view. */
  function displayedShape() {
    const area = selectedArea();
    const at = showing();
    if (!area || !at) return null;
    const s = shapeAt(area, at.t);
    if (s.present) return { area, t: at.t, points: s.points, ghost: false, where: s.where };
    const near = nearestKeyframe(area, at.t);
    if (!near) return null;
    return { area, t: at.t, points: near.keyframe.points.map((p) => [p[0], p[1]]), ghost: true, where: s.where };
  }

  function situation(mode, shape) {
    if (!showing()) return TEXT.noVideo;
    if (!model.loaded) return model.loadError || TEXT.loading;
    if (mode === "drawing") {
      const n = corners.length;
      if (!n) return TEXT.draw;
      return n < MIN_POINTS ? `${n} corner${n === 1 ? "" : "s"} so far. Click ${MIN_POINTS - n} more.` : `${n} corners so far. Press Finish when the shape is complete, or keep clicking.`;
    }
    if (mode === "editing" && shape) {
      const name = quote(shape.area);
      if (shape.ghost) {
        return (`${name} is not in view at this frame. The dashed shape is its nearest keyframe. Drag a corner, or press "Add keyframe here", to bring it back here.`);
      }
      if (definedAtOneMomentOnly(shape.area)) return TEXT.oneMoment;
      return TEXT.edit;
    }
    return TEXT.idle;
  }

  function computeState() {
    const at = showing();
    const mode = modeNow();
    const area = selectedArea();
    let present = false;
    let hasKeyframeHere = false;
    let canRemoveKeyframe = false;
    let canExtend = false;
    let canComeBack = false;
    let canPrev = false;
    let canNext = false;
    let shape = null;
    if (area && at) {
      const s = shapeAt(area, at.t);
      present = s.present;
      hasKeyframeHere = keyframeIndexAt(area, at.t) >= 0;                          // a keyframe exactly at this frame's stamp (what "Add keyframe here" looks at)
      canRemoveKeyframe = keyframeAtFrame(area, worldOf(), at.index) >= 0;       // a keyframe that belongs to this frame (what "Remove this keyframe" removes), also one between frames
      canExtend = !s.present;
      canComeBack = s.where === "after";
      shape = { area, ghost: !s.present };
      if (at.index >= 0) {
        const [lo, hi] = frameSpan(worldOf(), at.index);
        canPrev = countUpTo(area.keyframes, lo) > 0;
        canNext = countUpTo(area.keyframes, hi) < area.keyframes.length;
      }
    }
    const sentence = transient && (transient.stamp === null || (at && at.stamp === transient.stamp)) ? transient.text : "";
    return {
      mode,
      selectedId: model.selectedId ?? null,
      cornersDrawn: mode === "drawing" ? corners.length : 0,
      hasKeyframeHere,
      canRemoveKeyframe,
      present,
      canExtend,
      canComeBack,
      canPrev,
      canNext,
      noVideo: !at,
      message: sentence || situation(mode, shape),
      notice: sentence,
      noticeId: noticeSeq,
    };
  }

  function emitState() {
    if (!listeners.size) return;
    const next = JSON.stringify(computeState());
    if (next === lastKey) return;
    lastKey = next;
    const snapshot = JSON.parse(next);
    for (const fn of [...listeners]) {
      try { fn(snapshot); } catch (e) { queueMicrotask(() => { throw e; }); }          // a failing listener must not stop the overlay; the mistake still shows in the console
    }
  }

  function applyArming() {
    if (!canvas) return;
    const on = armed();
    const mode = modeNow();
    canvas.style.pointerEvents = on ? "auto" : "none";
    canvas.style.cursor = on && !drag ? (mode === "drawing" ? "crosshair" : "default") : (drag ? "grabbing" : "");
    canvas.tabIndex = on ? 0 : -1;
    if (on) {
      canvas.removeAttribute("aria-hidden");
      canvas.setAttribute("role", "application");
      canvas.setAttribute("aria-label", computeState().message);
    } else {
      canvas.setAttribute("aria-hidden", "true");
      canvas.removeAttribute("role");
      canvas.removeAttribute("aria-label");
      if (canvas.ownerDocument.activeElement === canvas) canvas.blur();
    }
  }

  /** Everything that follows a change: place the canvas, draw, arm or disarm it, tell the listeners. Synchronous. */
  function refresh() {
    if (destroyed) return;
    sync();
    place();
    applyArming();
    draw();
    emitState();
  }

  /** Remembers the sentence of what just happened; it stands for the frame that shows now (or for `stamp`, the frame an action is about to show) and goes when another frame shows. */
  function note(message, stamp) {
    if (!message) { transient = null; return; }
    noticeSeq++;
    const at = showing();
    transient = { text: message, stamp: stamp !== undefined ? stamp : at ? at.stamp : null };
  }
  function fail(message) { note(message); refresh(); return { ok: false, message }; }
  function done(message, extra, stamp) { note(message, stamp); refresh(); return { ok: true, message, ...extra }; }

  // ------------------------------------------------------------------------------------------------------------------------------
  // drawing
  // ------------------------------------------------------------------------------------------------------------------------------
  const colorOf = (id) => {
    const info = colorInfo(model.colorOf(id));
    return info ? info.dark : "#38bdf8";                  // (the bright values: the picture behind is a video)
  };
  const css = (p) => fromScene(p, { x: 0, y: 0, w: placed.w, h: placed.h }, scenePx());

  function tracePath(points) {
    g.beginPath();
    points.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1])));
    g.closePath();
  }

  function outline(points, color, width, dash, fillAlpha) {
    tracePath(points);
    if (fillAlpha) { g.globalAlpha = fillAlpha; g.fillStyle = color; g.fill("evenodd"); g.globalAlpha = 1; }
    g.lineJoin = "round";
    g.setLineDash(dash || []);
    g.lineWidth = width + STYLE.casing;
    g.strokeStyle = STYLE.casingColor;
    g.stroke();
    g.lineWidth = width;
    g.strokeStyle = color;
    g.stroke();
    g.setLineDash([]);
  }

  function disc(x, y, r, fill) {
    g.beginPath();
    g.arc(x, y, r, 0, 2 * Math.PI);
    g.fillStyle = fill;
    g.fill();
  }

  function handle(p, color) {
    disc(p[0], p[1], STYLE.handleRadius + 1.5, STYLE.casingColor);
    disc(p[0], p[1], STYLE.handleRadius, "#ffffff");
    disc(p[0], p[1], STYLE.handleRadius - 2.5, color);
  }

  function label(text, points, color) {
    let top = points[0];
    for (const p of points) if (p[1] < top[1] || (p[1] === top[1] && p[0] < top[0])) top = p;
    g.font = STYLE.font;
    g.textBaseline = "alphabetic";
    g.lineJoin = "round";
    const w = g.measureText(text).width;
    const x = clamp(top[0] + 6, 3, Math.max(3, placed.w - w - 3));
    const y = clamp(top[1] + 17, 14, placed.h - 4);
    g.lineWidth = 4;
    g.strokeStyle = STYLE.casingColor;
    g.strokeText(text, x, y);
    g.fillStyle = color;
    g.fillText(text, x, y);
  }

  function drawDrawing() {
    const ids = model.areas.map((a) => a.id);
    const color = (colorInfo(firstUnusedColor(model.colors, ids)) || colorInfo("sky")).dark;
    const pts = corners.map(css);
    if (pts.length >= 3) { tracePath(pts); g.globalAlpha = STYLE.selectedFillAlpha; g.fillStyle = color; g.fill("evenodd"); g.globalAlpha = 1; }
    const line = (a, b, dash) => {
      g.setLineDash(dash || []);
      g.lineCap = "round";
      g.beginPath();
      g.moveTo(a[0], a[1]);
      g.lineTo(b[0], b[1]);
      g.lineWidth = STYLE.selectedWidth + STYLE.casing;
      g.strokeStyle = STYLE.casingColor;
      g.stroke();
      g.lineWidth = STYLE.selectedWidth;
      g.strokeStyle = color;
      g.stroke();
      g.setLineDash([]);
    };
    for (let i = 1; i < pts.length; i++) line(pts[i - 1], pts[i]);
    if (pts.length >= 3) line(pts[pts.length - 1], pts[0], STYLE.ghostDash);
    if (pts.length && hover && corners.length < MAX_POINTS) line(pts[pts.length - 1], hover, STYLE.ghostDash);
    pts.forEach((p, i) => {
      handle(p, color);
      if (i === 0) { g.beginPath(); g.arc(p[0], p[1], STYLE.handleRadius + 4, 0, 2 * Math.PI); g.lineWidth = 2; g.strokeStyle = color; g.stroke(); }
    });
  }

  function draw() {
    if (!canvas || canvas.hidden || !placed || !g) return;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, canvas.width, canvas.height);
    const sc = scenePx();
    const at = showing();
    if (!sc || !at || !model.loaded) return;
    g.setTransform(canvas.width / placed.w, 0, 0, canvas.height / placed.h, 0, 0);
    const selectedId = model.selectedId;
    const shown = [];
    for (const area of model.areas) {
      const s = shapeAt(area, at.t);
      if (s.present && area.id !== selectedId) shown.push({ area, points: s.points.map(css) });
    }
    for (const { area, points } of shown) {
      const color = colorOf(area.id);
      outline(points, color, STYLE.lineWidth, null, STYLE.fillAlpha);
      label(displayName(area.label), points, color);
    }
    const sel = displayedShape();
    if (sel) {
      let points = sel.points;
      if (drag && drag.areaId === sel.area.id) points = drag.base.map((p, k) => (k === drag.vertex ? drag.point : p));
      const pts = points.map(css);
      const color = colorOf(sel.area.id);
      const ghost = sel.ghost && !(drag && drag.moved);
      outline(pts, color, STYLE.selectedWidth, ghost ? STYLE.ghostDash : null, ghost ? 0 : STYLE.selectedFillAlpha);
      label(ghost ? `${displayName(sel.area.label)} (not in view here)` : displayName(sel.area.label), pts, color);
      if (!drawing) pts.forEach((p) => handle(p, color));
    }
    if (drawing) drawDrawing();
  }

  // ------------------------------------------------------------------------------------------------------------------------------
  // events from the picture and from the model
  // ------------------------------------------------------------------------------------------------------------------------------
  function onFrame() {
    if (visible && !destroyed) refresh();
  }

  function onLayout() {
    if (visible && !destroyed) refresh();
  }

  const unsubscribe = model.subscribe((kind) => {
    if (destroyed) return;
    if (kind === "selection") { note(""); cancelDrag(); }
    if (drag && !model.areas.some((a) => a.id === drag.areaId)) cancelDrag();
    refresh();
  });

  const onWindowResize = () => { if (visible) refresh(); };
  const view = typeof window !== "undefined" ? window : null;
  if (view) view.addEventListener("resize", onWindowResize);
  // The video part can come and go while the tab stays shown (and the display scaling can change without a resize event): look again twice a second.
  timer = setInterval(() => { if (visible && !destroyed) { const changed = sync(); if (changed) refresh(); else if (placed && (win().devicePixelRatio || 1) !== placed.dpr) refresh(); } }, 500);

  // ------------------------------------------------------------------------------------------------------------------------------
  // the pointer
  // ------------------------------------------------------------------------------------------------------------------------------
  const stop = (e) => { e.stopPropagation(); };            // (click, dblclick, mousedown: the stage's click would play or pause the video)

  /** The pointer in the canvas's own box: CSS pixels from its top left corner, and the same point in scene pixels (not rounded). */
  function localPoint(e) {
    const b = canvas.getBoundingClientRect();
    const sc = scenePx();
    if (!(b.width > 0 && b.height > 0) || !sc) return null;
    const cx = e.clientX - b.left;
    const cy = e.clientY - b.top;
    const scene = toScene([cx, cy], { x: 0, y: 0, w: b.width, h: b.height }, sc);       // (the tested mapping of aoi_geometry.js: scene = local / canvas size * picture size)
    return scene ? { cx, cy, scene } : null;
  }

  const insidePicture = (p) => { const sc = scenePx(); return [clamp(p[0], 0, sc[0]), clamp(p[1], 0, sc[1])]; };

  /** The sentence for a click on another picture than the one the first corner was placed on. */
  const movedText = () => (`The video moved on while you were drawing: the corners so far lie on the picture at ${timeText(drawStamp)}. Go back to that frame to place more corners, `
    + `${corners.length >= MIN_POINTS ? "press Finish to keep the shape, " : ""}or press Cancel drawing and start again.`);

  function addCorner(pt) {
    if (corners.length >= MAX_POINTS) { note(TEXT.tooMany); refresh(); return; }
    const at = showing();
    if (corners.length) {
      // all corners of a new area are placed on ONE picture; the first keyframe is that picture's
      if (drawStamp !== null && !(at && at.stamp === drawStamp)) { note(movedText()); refresh(); return; }
      const last = css(corners[corners.length - 1]);
      if (Math.hypot(pt.cx - last[0], pt.cy - last[1]) < STYLE.sameCorner) return;      // the second click of a double click
    }
    corners.push(insidePicture(pt.scene));
    if (corners.length === 1) drawStamp = at ? at.stamp : null;
    note("");
    refresh();
  }

  /** The area under the pointer other than the selected one: nearest outline within 8 px, else the smallest shape that contains the point. */
  function pickAreaAt(pt) {
    const at = showing();
    if (!at) return null;
    let best = null;
    for (const area of model.areas) {
      if (area.id === model.selectedId) continue;
      const s = shapeAt(area, at.t);
      if (!s.present) continue;
      const shape = s.points.map(css);
      const d = distanceToOutline(shape, [pt.cx, pt.cy]);
      const inside = pointInPolygon(shape, pt.cx, pt.cy);
      if (d > 8 && !inside) continue;
      let size = 0;
      for (let k = 0; k < shape.length; k++) { const a = shape[k]; const b = shape[(k + 1) % shape.length]; size += a[0] * b[1] - b[0] * a[1]; }
      const rank = d <= 8 ? d : 8 + Math.abs(size) / 2 / 1e6;
      if (!best || rank < best.rank) best = { id: area.id, rank };
    }
    return best ? best.id : null;
  }

  function onPointerDown(e) {
    e.stopPropagation();
    if (!armed() || e.button !== 0 || drag) return;
    try { canvas.focus({ preventScroll: true }); } catch (err) { /* a canvas that cannot take the focus still draws */ }
    // The press is captured by the canvas, so that its release and the click that follows belong to the canvas even when the pointer has left it: a click whose press
    // and release have different targets goes to their common ancestor, the stage, and the stage's click plays or pauses the video.
    try { canvas.setPointerCapture(e.pointerId); pressed = e.pointerId; } catch (err) { /* without capture a release outside the canvas may play the video */ }
    const pt = localPoint(e);
    if (!pt) return;
    if (drawing) { addCorner(pt); return; }
    note("");
    const shape = displayedShape();
    if (shape) {
      const v = hitTestVertex(shape.points.map(css), [pt.cx, pt.cy], STYLE.hitRadius);
      if (v >= 0) {
        drag = {
          areaId: shape.area.id, vertex: v, t: shape.t, base: shape.points.map((p) => [p[0], p[1]]), point: [shape.points[v][0], shape.points[v][1]], ghost: shape.ghost,
          where: shape.where, hadKeyframe: keyframeIndexAt(shape.area, shape.t) >= 0, pointerId: e.pointerId, startX: pt.cx, startY: pt.cy, moved: false,
        };
        refresh();
        return;
      }
    }
    const other = pickAreaAt(pt);
    if (other) model.select(other);
  }

  function onPointerMove(e) {
    if (!armed()) return;
    const pt = localPoint(e);
    if (!pt) return;
    if (drag) {
      if (e.pointerId !== drag.pointerId) return;
      if (!drag.moved && Math.hypot(pt.cx - drag.startX, pt.cy - drag.startY) < STYLE.minDrag) return;
      drag.moved = true;
      drag.point = insidePicture(pt.scene);
      draw();
      return;
    }
    if (drawing) { hover = [pt.cx, pt.cy]; draw(); return; }
    const shape = displayedShape();
    const over = shape && hitTestVertex(shape.points.map(css), [pt.cx, pt.cy], STYLE.hitRadius) >= 0;
    canvas.style.cursor = over ? "grab" : "default";
  }

  function onPointerLeave() {
    if (hover) { hover = null; draw(); }
  }

  function onPointerUp(e) {
    if (pressed === e.pointerId) {
      pressed = null;
      try { canvas.releasePointerCapture(e.pointerId); } catch (err) { /* already released */ }
    }
    if (!drag || e.pointerId !== drag.pointerId) return;
    const d = drag;
    drag = null;
    const pt = armed() ? localPoint(e) : null;
    if (!d.moved || !pt) { refresh(); return; }
    d.point = insidePicture(pt.scene);
    commitDrag(d);
  }

  function onPointerCancel(e) {
    if (pressed === e.pointerId) pressed = null;
    if (drag && e.pointerId === drag.pointerId) { cancelDrag(); refresh(); }
  }

  function cancelDrag() {
    if (!drag) return false;
    drag = null;                                           // (the pointer stays captured until it is released: see onPointerUp)
    return true;
  }

  function commitDrag(d) {
    const r = model.edit((doc) => moveVertex(doc, d.areaId, d.t, d.vertex, d.point), { label: "Move a corner" });
    const area = model.areas.find((a) => a.id === d.areaId);
    if (!r.ok) { fail(r.message); return; }
    if (!area) { refresh(); return; }
    const name = quote(area);
    if (d.ghost) {
      const how = { before: "now starts at this frame", after: "now stays in view up to this frame", gap: "is now in view again from this frame" }[d.where] || "is now in view here";
      done(`Corner moved. ${name} ${how}: this frame is a new keyframe, made from the nearest shape.`);
    } else {
      done(d.hadKeyframe ? "Corner moved." : `Corner moved. This frame is now a keyframe of ${name}.`);
    }
  }

  // ------------------------------------------------------------------------------------------------------------------------------
  // the keys
  // ------------------------------------------------------------------------------------------------------------------------------
  /** True when the focused element uses this key itself: a text box, a list box or a text area keeps all of them, a button, link or summary keeps Enter. */
  function controlKeeps(e) {
    const el = e.target;
    if (!el || el.nodeType !== 1) return false;
    const tag = el.tagName;
    if (tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable) return true;
    if (tag === "INPUT") return el.type === "range" ? false : (!BUTTON_LIKE_INPUTS.has(el.type) || e.key === "Enter");
    return (tag === "BUTTON" || tag === "A" || tag === "SUMMARY") && e.key === "Enter";
  }
  const BUTTON_LIKE_INPUTS = new Set(["button", "checkbox", "radio", "submit", "reset", "image", "file", "color"]);

  /** Takes Enter, Escape or Backspace for the overlay (nothing else hears it). -> true when the key was one of the three. */
  function takeKey(e) {
    const k = e.key;
    if (k !== "Enter" && k !== "Escape" && k !== "Backspace") return false;
    e.preventDefault();
    e.stopPropagation();
    if (e.repeat) return true;                              // a held key does one thing, not many
    heldKey = k;
    if (k === "Escape") cancel();
    else if (k === "Enter") { if (drawing) finish(); }
    else if (drawing) removeLastCorner();
    return true;
  }

  /** On the canvas: only while it is armed and has the focus. */
  function onKeyDown(e) {
    if (!armed() || e.ctrlKey || e.altKey || e.metaKey) return;
    takeKey(e);
  }

  // The focus can leave the canvas while a shape is being drawn (a click on the scrub bar or on a line of text in the drawer; the buttons never take the focus from a
  // mouse click), and the page still shows "Press Finish or Enter ... Escape to stop". So while an area is DRAWN, Enter and Escape are also taken wherever the focus is,
  // before the handlers of the page (the annotation editor opens on Enter, Escape clears the selection or closes the drawer), unless a control uses the key itself.
  // Backspace stays with the focused canvas (a corner too many is a smaller loss than a character deleted elsewhere). The auto-repeats of a key the overlay has taken
  // are taken too, also after the first press has disarmed the canvas (Escape ends a drawing), so that a held key does not go on to the page.
  function onDocKeyDown(e) {
    if (destroyed) return;
    if (e.repeat && heldKey === e.key) { e.preventDefault(); e.stopPropagation(); return; }
    if (!drawing || !armed() || e.target === canvas || e.ctrlKey || e.altKey || e.metaKey) return;
    if ((e.key !== "Enter" && e.key !== "Escape") || controlKeeps(e)) return;
    takeKey(e);
  }
  function onDocKeyUp(e) { if (e.key === heldKey) heldKey = null; }
  function onWindowBlur() { heldKey = null; }

  function removeLastCorner() {
    if (!drawing) return fail("No area is being drawn, so there is no corner to remove.");
    if (!corners.length) return fail("There is no corner to remove.");
    corners.pop();
    if (!corners.length) drawStamp = null;
    note("");
    refresh();
    return { ok: true, message: situation("drawing", null) };
  }

  // ------------------------------------------------------------------------------------------------------------------------------
  // drawing a new area
  // ------------------------------------------------------------------------------------------------------------------------------
  function beginNewArea() {
    const s = liveScene();
    if (!s || !s.rect()) return fail(TEXT.noVideo);
    if (!model.loaded) return fail(model.loadError || TEXT.loading);
    if (!visible) return fail(TEXT.notShown);
    if (drawing) return done(TEXT.draw);
    if (model.areas.length >= model.limits.areas) {
      return fail(`There are already ${model.limits.areas} areas, which is the most GazeWake keeps for one recording. Delete one before adding another.`);
    }
    cancelDrag();
    if (ctx.clock && ctx.clock.playing) ctx.clock.pause();             // the shape is drawn on one picture: stop the video on it
    drawing = true;
    corners = [];
    drawStamp = null;
    hover = null;
    note(TEXT.draw);
    refresh();
    if (canvas && armed()) { try { canvas.focus({ preventScroll: true }); } catch (err) { /* see onPointerDown */ } }
    return { ok: true, message: TEXT.draw };
  }

  function finish() {
    if (!drawing) return fail("No area is being drawn. Press New area first.");
    if (corners.length < MIN_POINTS) {
      const more = MIN_POINTS - corners.length;
      return fail(`An area needs at least ${MIN_POINTS} corners. Click ${more} more point${more === 1 ? "" : "s"} on the picture.`);
    }
    const at = showing();
    if (!at) return fail(TEXT.noVideo);
    // The corners were placed on the picture of drawStamp. When the video has moved on since (the scrub bar, Space, the arrow keys), the first keyframe still belongs to
    // THAT picture, not to the one that shows now.
    const moved = drawStamp !== null && drawStamp !== at.stamp;
    const from = moved ? drawStamp : at.stamp;
    const r = model.createArea({ points: corners.map((p) => [p[0], p[1]]), tMs: roundMs(from) });
    if (!r.ok) return fail(r.message);                                  // stays in drawing mode: the person can fix the corners
    drawing = false;
    corners = [];
    drawStamp = null;
    hover = null;
    const area = model.areas.find((a) => a.id === r.id);
    const where = moved ? `at the frame where you clicked the first corner (${timeText(from)}), not at the frame that shows now` : "at this frame";
    return done(`The area ${area ? quote(area) : ""} was added ${where}. It is defined at one moment only so far: step to another frame and drag a corner, `
      + "or press \"Same shape for the whole stretch\".", { id: r.id });
  }

  function cancel() {
    if (drag) { cancelDrag(); return done("The move was cancelled."); }
    if (drawing) {
      drawing = false;
      corners = [];
      drawStamp = null;
      hover = null;
      return done("Drawing was cancelled.");
    }
    if (model.selectedId) { note(""); model.select(null); refresh(); return { ok: true, message: "Editing ended." }; }
    return { ok: false, message: "There is nothing to cancel." };
  }

  // ------------------------------------------------------------------------------------------------------------------------------
  // the actions on the selected area
  // ------------------------------------------------------------------------------------------------------------------------------
  /** The picture, the showing frame and the selected area, or { problem } with the sentence for the person. */
  function target() {
    const at = showing();
    if (!at) return { problem: TEXT.noVideo };
    if (!model.loaded) return { problem: model.loadError || TEXT.loading };
    const area = model.selected;
    if (!area) return { problem: TEXT.noArea };
    return { at, area, world: worldOf() };
  }

  function sameShapeForStretch(given) {
    const x = target();
    if (x.problem) return fail(x.problem);
    const pick = (o) => (o && finite(o.t0_ms ?? o.t0Ms) && finite(o.t1_ms ?? o.t1Ms) ? { t0: o.t0_ms ?? o.t0Ms, t1: o.t1_ms ?? o.t1Ms } : null);
    const span = pick(given) || pick(stretch) || { t0: 0, t1: finite(ctx.clock && ctx.clock.duration) ? ctx.clock.duration : worldOf()[worldOf().length - 1] };
    if (!(span.t1 >= span.t0)) return fail("The end of the stretch must come after its start.");
    const r = model.edit((doc) => sameShapeEdit(doc, x.area.id, span.t0, span.t1, x.at.t), { label: "Same shape for the whole stretch" });
    if (!r.ok) return fail(r.message);
    if (!r.changed) return fail(`${quote(x.area)} already has this shape for the whole stretch.`);
    return done(`${quote(x.area)} now has the shape you see here from ${timeText(span.t0)} to ${timeText(span.t1)}. Keyframes inside that stretch were replaced; you can undo this.`);
  }

  function addKeyframeHere() {
    const x = target();
    if (x.problem) return fail(x.problem);
    const name = quote(x.area);
    if (keyframeIndexAt(x.area, x.at.t) >= 0) return fail(`This frame already is a keyframe of ${name}.`);
    const where = shapeAt(x.area, x.at.t).where;
    const r = model.edit((doc) => addKeyframeEdit(doc, x.area.id, x.at.t), { label: "Add a keyframe" });
    if (!r.ok) return fail(r.message);
    if (where === "before") return done(`${name} now starts at this frame, with a copy of its first shape. Drag its corners to fit.`);
    if (where === "after") {
      return done(`${name} now stays in view up to this frame, with a copy of its last shape. Drag its corners to fit. To make it leave the picture in between instead, `
        + "go back to its last earlier keyframe and press \"Area leaves the picture after this frame\".");
    }
    if (where === "gap") return done(`${name} is now in view again from this frame until its next keyframe, with a copy of the nearest shape. Drag its corners to fit.`);
    return done(`This frame is now a keyframe of ${name}. The outline did not change; drag a corner to change it here.`);
  }

  function comesBackHere() {
    const x = target();
    if (x.problem) return fail(x.problem);
    const name = quote(x.area);
    const s = shapeAt(x.area, x.at.t);
    if (s.present) return fail(`${name} is in view at this frame already.`);
    if (s.where !== "after") return fail(`${name} comes back later than its last keyframe only. To bring it back here, press "Add keyframe here".`);
    const r = model.edit((doc) => addKeyframeEdit(doc, x.area.id, x.at.t, { afterGap: true }), { label: "Area comes back here" });
    if (!r.ok) return fail(r.message);
    return done(`${name} is out of the picture after its last keyframe and comes back at this frame, with a copy of its last shape. Drag its corners to fit.`);
  }

  function leavesPicture() {
    const x = target();
    if (x.problem) return fail(x.problem);
    const name = quote(x.area);
    const r = model.edit((doc) => setGapAfter(doc, x.area.id, x.at.t, true), { label: "Area leaves the picture" });
    if (!r.ok) {
      if (r.code === "last_keyframe") {
        return fail(`This is the last keyframe of ${name}, so the area already ends here. To make it leave the picture and come back, go to the frame where it should be back, `
          + "press \"Add keyframe here\", then return to this frame and press \"Area leaves the picture after this frame\" again.");
      }
      return fail(r.message);
    }
    if (!r.changed) return fail(`${name} already leaves the picture after this frame.`);
    return done(`${name} leaves the picture after this frame and stays out of view until its next keyframe.`);
  }

  function removeKeyframe() {
    const x = target();
    if (x.problem) return fail(x.problem);
    const name = quote(x.area);
    const j = keyframeAtFrame(x.area, x.world, x.at.index);
    if (j < 0) return fail(`There is no keyframe of ${name} at this frame. Use "Previous keyframe" or "Next keyframe" to find one.`);
    const t = x.area.keyframes[j].t_ms;
    const r = model.edit((doc) => removeKeyframeEdit(doc, x.area.id, t), { label: "Remove a keyframe" });
    if (!r.ok) return fail(r.message);
    return done(`The keyframe was removed. ${name} now moves in a straight line between the keyframes around it.`);
  }

  /** Shows frame i (paused): the clock is put in the middle of the frame's interval, as stepping does, because the very stamp can still show the frame before. */
  function showFrame(world, i) {
    const fps = ctx.session && ctx.session.video && ctx.session.video.fps > 0 ? ctx.session.video.fps : 30;
    const mid = i + 1 < world.length ? (world[i] + world[i + 1]) / 2 : world[i] + 500 / fps;
    ctx.clock.pause();
    ctx.clock.seek(mid, "api");
  }

  function jumpKeyframe(direction) {
    const x = target();
    if (x.problem) return fail(x.problem);
    const name = quote(x.area);
    const kfs = x.area.keyframes;
    const [lo, hi] = frameSpan(x.world, x.at.index);
    const j = direction < 0 ? countUpTo(kfs, lo) - 1 : countUpTo(kfs, hi);
    if (j < 0 || j >= kfs.length) return fail(direction < 0 ? `${name} has no keyframe before this frame.` : `${name} has no keyframe after this frame.`);
    const i = nearestFrame(x.world, kfs[j].t_ms);
    showFrame(x.world, i);
    return done(`${direction < 0 ? "Previous" : "Next"} keyframe of ${name}: ${timeText(kfs[j].t_ms)}.`, undefined, x.world[i]);
  }

  const actions = {
    sameShapeForStretch,
    addKeyframeHere,
    leavesPicture,
    removeKeyframe,
    prevKeyframe: () => jumpKeyframe(-1),
    nextKeyframe: () => jumpKeyframe(1),
    comesBackHere,
  };

  // ------------------------------------------------------------------------------------------------------------------------------
  // the public object
  // ------------------------------------------------------------------------------------------------------------------------------
  function setVisible(on) {
    if (destroyed) return;
    visible = !!on;
    if (!visible) { cancelDrag(); drawing = false; drawStamp = null; corners = []; hover = null; note(""); }
    refresh();
  }

  function setStretch(value) {
    stretch = value && finite(value.t0_ms ?? value.t0Ms) && finite(value.t1_ms ?? value.t1Ms) ? { t0_ms: value.t0_ms ?? value.t0Ms, t1_ms: value.t1_ms ?? value.t1Ms } : null;
  }

  function onState(fn) {
    if (typeof fn !== "function") return () => {};
    listeners.add(fn);
    if (listeners.size === 1) lastKey = JSON.stringify(computeState());
    return () => { listeners.delete(fn); };
  }

  function destroy() {
    if (destroyed) return;
    unsubscribe();
    if (view) view.removeEventListener("resize", onWindowResize);
    clearInterval(timer);
    if (keyDoc) {
      keyDoc.removeEventListener("keydown", onDocKeyDown, true);
      keyDoc.removeEventListener("keyup", onDocKeyUp, true);
      if (keyDoc.defaultView) keyDoc.defaultView.removeEventListener("blur", onWindowBlur);
      keyDoc = null;
    }
    cancelDrag();
    unbind();
    listeners.clear();
    destroyed = true;
    if (canvas) { canvas.remove(); canvas = null; g = null; }
  }

  return {
    setVisible,
    beginNewArea,
    finish,
    cancel,
    removeLastCorner,
    actions,
    state: computeState,
    onState,
    resize: refresh,
    destroy,
    setStretch,
    get canvas() { return canvas; },
    get armed() { return armed(); },
  };
}
