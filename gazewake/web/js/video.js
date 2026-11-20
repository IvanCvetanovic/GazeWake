// The scene video with the gaze point drawn over it. Registers itself as the clock's master (clock.attachVideo).
//
// The overlay <canvas> lies exactly over the picture the video element draws (object-fit: contain leaves bars at the sides; the canvas
// covers only the picture). For the frame that is SHOWING, the gaze sample nearest in time to that frame is drawn: a filled dot while the eye
// moves, a ring (with a small dot) during a fixation, plus a fading trail of the last 0.4 s. Nothing is drawn (and a short hint is shown) when
// there is no trustworthy gaze point.
//
// "The frame that is showing" is the one the browser has presented (requestVideoFrameCallback, media time), not the one the clock asks for: after a
// seek the picture changes only when the browser has decoded the new frame (a moment on a fast disk, seconds on a slow one), and a dot for the new
// time over the old picture would show the eyes somewhere they were not. Until the first frame has been presented (or when the video cannot be
// played at all) the frame is looked up from the clock.

import { bisectRight, frameIndexAt } from "./clock.js";
import { prefs, url, whyNotDelivered } from "./api.js";

// Sizes are CSS pixels; tests and the screenshots rely on them being fixed.
export const GAZE_STYLE = {
  dotRadius: 8,
  ringRadius: 17,
  centerRadius: 3,
  lineWidth: 3,
  trailMs: 400,
  color: "#ffdd33",
  casing: "rgba(0, 0, 0, 0.85)",
};

// A gaze sample further away in time than this is not used (a hole in the data would otherwise freeze the point).
export const MAX_GAP_MS = 100;

export const HINTS = {
  before: "No gaze yet",
  after: "No gaze data after this point",
  notworn: "Eye tracker not worn",
  lost: "Gaze point lost",
  gap: "No gaze data here",
  none: "This recording has no gaze data",
};

/** The rectangle (x, y, w, h) a picture of vw x vh takes when it is fitted ("contain") into a box of cw x ch; null while a size is unknown. */
export function pictureRect(cw, ch, vw, vh) {
  if (!(cw > 0 && ch > 0 && vw > 0 && vh > 0)) return null;
  const s = Math.min(cw / vw, ch / vh);
  const w = vw * s;
  const h = vh * s;
  return { x: (cw - w) / 2, y: (ch - h) / 2, w, h };
}

/** Index of the element of the sorted array `a` that is nearest to `x`. */
export function nearestIndex(a, x) {
  const hi = bisectRight(a, x);
  if (hi === 0) return 0;
  if (hi === a.length) return a.length - 1;
  return x - a[hi - 1] <= a[hi] - x ? hi - 1 : hi;
}

function inside(lane, t) {
  if (!lane || !lane.t0_ms.length) return false;
  const k = bisectRight(lane.t0_ms, t) - 1;
  return k >= 0 && t <= lane.t1_ms[k];
}

/**
 * What to draw for the video frame stamped `tf`.
 * -> {mode: "dot" | "ring" | "hidden", reason, i, x, y}; `reason` says why it is hidden: before | after | notworn | lost | gap | none.
 */
export function gazeStateAt(gaze, meta, tf, fixations) {
  const hidden = (reason, i = -1) => ({ mode: "hidden", reason, i, x: NaN, y: NaN });
  if (!gaze.t_ms.length) return hidden("none");
  if (tf < meta.first_ms) return hidden("before");
  if (tf > meta.last_ms) return hidden("after");
  const i = nearestIndex(gaze.t_ms, tf);
  if (Math.abs(gaze.t_ms[i] - tf) > MAX_GAP_MS) return hidden("gap", i);
  if (gaze.worn[i] === 0) return hidden("notworn", i);
  const x = gaze.x[i];
  const y = gaze.y[i];
  if (!Number.isFinite(x) || !Number.isFinite(y)) return hidden("lost", i);
  return { mode: inside(fixations, tf) ? "ring" : "dot", reason: null, i, x, y };
}

const TEMPLATE = `
<div class="panel-head">
  <h2>Scene video</h2>
  <div class="panel-tools" role="group" aria-label="Gaze display">
    <button type="button" class="tool" data-tool="gaze" aria-pressed="true" title="Show or hide the gaze point (key G)">Gaze</button>
    <button type="button" class="tool" data-tool="trail" aria-pressed="true" title="Show or hide the path of the last 0.4 seconds">Trail</button>
  </div>
</div>
<div class="video-stage">
  <video class="scene" muted playsinline preload="auto" disablepictureinpicture disableremoteplayback></video>
  <canvas class="gaze-layer" aria-hidden="true"></canvas>
  <p class="gaze-hint" hidden></p>
  <p class="video-msg" role="status">Loading the video ...</p>
</div>`;

// What the browser's error code means when the server delivers the file fine (a problem with the file itself). A failure of the server is
// worded by the server (see whyNotDelivered): for a file it cannot read the browser reports code 4 as well, which is no reason to blame the browser.
const VIDEO_ERRORS = {
  2: "The video could not be read from GazeWake. Check that the GazeWake window is still open and that the recording file has not been moved, then reload this page.",
  3: "The video could not be decoded. The recording file may be damaged.",
  4: "This browser cannot play this video. Please use a current Microsoft Edge or Chrome, and check that the recording file is complete.",
};
const STALL_MS = 400;                                      // a stop that lasts shorter than this is not worth a message

// Sound. The picture is muted until the person asks for sound (button or key S in the playback bar); the choice (on / off, volume in percent) is kept in the browser.
export const DEFAULT_VOLUME = 80;
export const SILENCE_CHECK_MS = 1600;                      // unmuted playback of this long without one decoded byte of audio: the recording has no sound
/** A volume in percent from whatever was stored: a whole number 0..100, else the default. */
export const cleanVolume = (v) => (typeof v === "number" && Number.isFinite(v) ? Math.min(100, Math.max(0, Math.round(v))) : DEFAULT_VOLUME);
const SOUND_REFUSED = "The browser did not allow sound yet, so the video plays without it. Click Sound to turn it on.";
const NO_SOUND = "This recording has no sound.";

export function mount(host, ctx) {
  const { clock, session, data, bus } = ctx;
  host.innerHTML = TEMPLATE;
  const stage = host.querySelector(".video-stage");
  const video = host.querySelector("video");
  const canvas = host.querySelector("canvas");
  const hint = host.querySelector(".gaze-hint");
  const message = host.querySelector(".video-msg");
  const buttons = { gaze: host.querySelector('[data-tool="gaze"]'), trail: host.querySelector('[data-tool="trail"]') };
  const g = canvas.getContext("2d");
  const meta = session.gaze;
  const fixations = data.lanes.fixations || null;

  let showGaze = prefs.get("gaze", true) !== false;
  let showTrail = prefs.get("trail", true) !== false;
  let rect = null;                                           // the picture inside the stage, CSS pixels
  let state = { mode: "hidden", reason: "none", i: -1, x: NaN, y: NaN };
  let shownMs = null;                                        // media time (ms) of the frame the browser presented last; null until the first one
  let frameCb = 0, destroyed = false;
  const canWatchFrames = typeof video.requestVideoFrameCallback === "function";
  /** True while the overlay follows the picture (a frame has been presented and the video works); else it follows the clock. */
  const followsPicture = () => canWatchFrames && shownMs !== null && !video.error;

  // ---- ctx.scene: the picture as a place that other parts can draw on and read from (the editor of areas of interest). Set here and deleted in destroy(),
  // exactly like ctx.sound. A reader looks at ctx.scene on EVERY use and never keeps it: this part may be mounted after the reader, may not be mounted at all
  // (a test page without a video), and goes away with the video. Nothing in this block draws; the gaze layer is not shared (a reader makes its own canvas).
  //
  //   ctx.scene = { stage, video, rect(), frameMs(), onFrame(fn), onLayout(fn) }
  //
  //   stage         the .video-stage element (position: relative; the picture and every overlay lie inside it). A reader puts its own canvas into it.
  //   video         the <video> element.
  //   rect()        the picture inside the stage as {x, y, w, h}, CSS pixels from the stage's top left corner: the very rectangle that layout() gives the gaze
  //                 layer (a copy, changing it changes nothing); null while the picture has no size (stage hidden, size of the video not known yet).
  //   frameMs()     the time stamp (ms since t0, an entry of data.world) of the video frame that is SHOWING, the frame the gaze point is drawn for. This is NOT
  //                 clock.t: after a seek (or a step) the clock is at the new time at once, the picture only when the browser has presented the new frame.
  //                 Before the first frame has been presented, or when the video cannot be played, it is the frame at clock.t (as for the gaze point).
  //                 null once the video part is destroyed.
  //   onFrame(fn)   fn(frameMs) is called after the overlay has been drawn for a newly presented frame (also while playing), or, when there is no picture to
  //                 follow, after each clock event. It can be called again with the same stamp (a seek to the frame that is showing): compare if you need a change.
  //   onLayout(fn)  fn(rect) is called after the picture rectangle or the display scaling (window.devicePixelRatio) has changed (window or stage resized, size of
  //                 the video known); rect is a copy as from rect(), or null. Not called when nothing changed, and not for a layout that happened before the call
  //                 of onLayout: read rect() once when you subscribe.
  //   Both return off(): off() ends that listener at once (also from inside a call) and may be called again. A listener that throws is reported (window
  //   'error') and does not stop the other listeners, the overlay or the frame callbacks.
  const frameListeners = new Set();
  const layoutListeners = new Set();
  let layoutKey = "";                                        // what the listeners were last told: "x|y|w|h|ratio" or "" (no picture)
  const copyOfRect = () => (rect ? { x: rect.x, y: rect.y, w: rect.w, h: rect.h } : null);
  /** The frame that is showing: the very expression draw() uses for the frame it draws the gaze point for. */
  function shownFrameMs() {
    const world = data.world;
    const at = followsPicture() ? shownMs : clock.t;
    const fi = frameIndexAt(world, at);
    return fi >= 0 ? world[fi] : at;
  }
  function tell(listeners, argument) {
    for (const entry of [...listeners]) {
      if (!listeners.has(entry)) continue;                   // switched off by an earlier listener of this very call
      try { entry.fn(argument); } catch (e) { if (typeof reportError === "function") reportError(e); else setTimeout(() => { throw e; }); }
    }
  }
  function emitFrame() {
    if (frameListeners.size) tell(frameListeners, shownFrameMs());
  }
  function emitLayout() {
    const key = rect ? `${rect.x}|${rect.y}|${rect.w}|${rect.h}|${window.devicePixelRatio || 1}` : "";
    if (key === layoutKey) return;
    layoutKey = key;
    if (layoutListeners.size) tell(layoutListeners, copyOfRect());
  }
  function subscribe(listeners, fn) {
    if (destroyed || typeof fn !== "function") return () => {};
    const entry = { fn };
    listeners.add(entry);
    return () => { listeners.delete(entry); };
  }
  ctx.scene = {
    stage,
    video,
    rect: () => (destroyed ? null : copyOfRect()),
    frameMs: () => (destroyed ? null : shownFrameMs()),
    onFrame: (fn) => subscribe(frameListeners, fn),
    onLayout: (fn) => subscribe(layoutListeners, fn),
  };

  function syncButtons() {
    buttons.gaze.setAttribute("aria-pressed", String(showGaze));
    buttons.trail.setAttribute("aria-pressed", String(showTrail));
    buttons.trail.disabled = !showGaze;
  }

  function layoutPicture() {
    const r = pictureRect(stage.clientWidth, stage.clientHeight, video.videoWidth || session.video.width, video.videoHeight || session.video.height);
    rect = r;
    canvas.hidden = !r;                                      // no picture area (yet): nothing to draw on
    if (!r) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.style.left = `${r.x}px`;
    canvas.style.top = `${r.y}px`;
    canvas.style.width = `${r.w}px`;
    canvas.style.height = `${r.h}px`;
    const w = Math.max(1, Math.round(r.w * dpr));
    const h = Math.max(1, Math.round(r.h * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  }

  /** Places the gaze layer over the picture (layoutPicture), then tells ctx.scene.onLayout listeners when the rectangle or the display scaling changed. */
  function layout() {
    layoutPicture();
    emitLayout();
  }

  function drawTrail(tf, toCss) {
    const t = data.gaze.t_ms;
    let prev = null;
    g.lineWidth = GAZE_STYLE.lineWidth;
    g.lineCap = "round";
    for (let j = bisectRight(t, tf - GAZE_STYLE.trailMs); j <= state.i; j++) {
      const x = data.gaze.x[j];
      const y = data.gaze.y[j];
      if (data.gaze.worn[j] === 0 || !Number.isFinite(x) || !Number.isFinite(y)) { prev = null; continue; }
      const p = toCss(x, y);
      if (prev) {
        const age = Math.min(1, Math.max(0, (tf - t[j]) / GAZE_STYLE.trailMs));
        g.strokeStyle = `rgba(255, 221, 51, ${(0.8 * (1 - age)).toFixed(3)})`;
        g.beginPath();
        g.moveTo(prev[0], prev[1]);
        g.lineTo(p[0], p[1]);
        g.stroke();
      }
      prev = p;
    }
  }

  function circle(cx, cy, r, fill, stroke, width) {
    g.beginPath();
    g.arc(cx, cy, r, 0, 2 * Math.PI);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.lineWidth = width; g.strokeStyle = stroke; g.stroke(); }
  }

  function draw() {
    if (!rect) return;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, canvas.width, canvas.height);
    if (!showGaze) { hint.hidden = true; state = { mode: "hidden", reason: "off", i: -1, x: NaN, y: NaN }; return; }
    const world = data.world;
    const at = followsPicture() ? shownMs : clock.t;
    const fi = frameIndexAt(world, at);
    const tf = fi >= 0 ? world[fi] : at;                     // the time stamp of the frame that is showing
    state = gazeStateAt(data.gaze, meta, tf, fixations);
    if (state.mode === "hidden") { hint.textContent = HINTS[state.reason]; hint.hidden = false; return; }
    hint.hidden = true;
    const k = canvas.width / rect.w;
    g.setTransform(k, 0, 0, k, 0, 0);
    const toCss = (x, y) => [x * rect.w / meta.width_px, y * rect.h / meta.height_px];
    if (showTrail) drawTrail(tf, toCss);
    const [cx, cy] = toCss(state.x, state.y);
    const S = GAZE_STYLE;
    if (state.mode === "dot") {
      circle(cx, cy, S.dotRadius + 2, S.casing);
      circle(cx, cy, S.dotRadius, S.color);
    } else {
      circle(cx, cy, S.ringRadius, null, S.casing, S.lineWidth + 3);
      circle(cx, cy, S.ringRadius, null, S.color, S.lineWidth);
      circle(cx, cy, S.centerRadius + 1.5, S.casing);
      circle(cx, cy, S.centerRadius, S.color);
    }
  }

  function setGaze(on) {
    showGaze = !!on;
    prefs.set("gaze", showGaze);
    syncButtons();
    draw();
  }

  function setTrail(on) {
    showTrail = !!on;
    prefs.set("trail", showTrail);
    syncButtons();
    draw();
  }

  // The picture decides. Every presented frame redraws (also while playing: the clock's own callback for the same frame does not need to draw as well);
  // a clock event only redraws when there is no picture to follow.
  const onTime = () => { if (!followsPicture()) draw(); };
  clock.addEventListener("time", onTime);
  const onTimeScene = () => { if (!followsPicture()) emitFrame(); };      // (ctx.scene.onFrame; after onTime, which has just drawn the frame the clock names)
  clock.addEventListener("time", onTimeScene);
  function armFrameCallback() {
    if (!canWatchFrames || destroyed) return;
    frameCb = video.requestVideoFrameCallback((now, md) => {
      frameCb = 0;
      shownMs = md.mediaTime * 1000;
      draw();
      armFrameCallback();
      emitFrame();                                           // (ctx.scene.onFrame; after the re-arm, so that nothing a listener does can end the chain)
    });
  }
  video.addEventListener("emptied", () => { shownMs = null; });
  buttons.gaze.addEventListener("click", () => setGaze(!showGaze));
  buttons.trail.addEventListener("click", () => setTrail(!showTrail));
  stage.addEventListener("click", () => { clock.toggle(); });

  video.addEventListener("loadedmetadata", () => { layout(); draw(); });
  video.addEventListener("loadeddata", () => { stallOver(); message.hidden = true; });       // (a note about a stall before the first data is over as well)

  // ---- a stop in the picture: after a seek or while playing the browser may have to wait for data (a recording on a slow drive or a network share).
  // The note appears only when it takes longer than STALL_MS and goes away by itself; an error note is never replaced by it.
  let stallTimer = 0, stallShown = false;
  function stallOver() {
    clearTimeout(stallTimer); stallTimer = 0;
    if (stallShown) { stallShown = false; if (!message.classList.contains("is-error")) message.hidden = true; }
  }
  function stallBegin() {
    if (stallShown || stallTimer || video.error || message.classList.contains("is-error")) return;
    stallTimer = setTimeout(() => {
      stallTimer = 0;
      if (video.error || message.classList.contains("is-error") || !(video.seeking || video.readyState < 3)) return;   // it was over in time
      stallShown = true;
      message.textContent = "Loading this part of the video ...";
      message.hidden = false;
    }, STALL_MS);
  }
  for (const ev of ["waiting", "seeking"]) video.addEventListener(ev, stallBegin);
  for (const ev of ["playing", "seeked", "canplay", "emptied"]) video.addEventListener(ev, stallOver);

  // ---- the browser could not play the video: say WHY. The browser reports "cannot be played" (code 4) also when the server could not read the file
  // (a drive that was unplugged); so ask the server once. Its own sentence wins; only when the file is delivered fine is it a format problem.
  let diagnosing = false;
  video.addEventListener("error", async () => {
    if (diagnosing) return;
    diagnosing = true;
    stallOver();
    const code = video.error && video.error.code;
    const text = (await whyNotDelivered(session.video.url))
      || VIDEO_ERRORS[code] || "The video could not be played. Reload this page; if it happens again, restart GazeWake.";
    if (destroyed) return;
    message.textContent = text;
    message.hidden = false;
    message.classList.add("is-error");
    bus.dispatchEvent(new CustomEvent("status", { detail: { level: "error", text } }));
  });

  // ---- sound (ctx.sound: the playback bar's button and slider and the key S use it; 'sound:changed' {on, volume} tells them what happened)
  // A browser lets a page unmute only on a click or key press, which the button and the key are; when it still refuses, the video plays silent and says so.
  let soundOn = prefs.get("sound", false) === true;
  let volume = cleanVolume(prefs.get("volume", DEFAULT_VOLUME));
  let silenceTimer = 0, silenceSaid = false;
  const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));
  const announce = () => bus.dispatchEvent(new CustomEvent("sound:changed", { detail: { on: soundOn, volume } }));
  function applySound() {
    video.volume = volume / 100;
    video.muted = !soundOn;
  }
  /** After 1.6 s of unmuted playing in which the picture really moved: no audio decoded at all means there is none to hear (Chromium's own counter; not guessed without it). */
  function watchForSilence() {
    clearTimeout(silenceTimer);
    silenceTimer = 0;
    if (destroyed || silenceSaid || !soundOn || video.muted || video.paused || video.ended || typeof video.webkitAudioDecodedByteCount !== "number") return;
    const t0 = video.currentTime, wall0 = performance.now();
    silenceTimer = setTimeout(() => {
      silenceTimer = 0;
      if (destroyed || silenceSaid || !soundOn || video.muted || video.paused || video.ended) return;
      const wall = (performance.now() - wall0) / 1000;
      if (video.seeking || video.currentTime - t0 < 0.6 * clock.rate * wall) { watchForSilence(); return; }      // the picture stalled or jumped: look again later
      if (video.webkitAudioDecodedByteCount === 0) { silenceSaid = true; say("info", NO_SOUND); }
    }, SILENCE_CHECK_MS);
  }
  function setSound(on, { persist = true } = {}) {
    soundOn = !!on;
    applySound();
    if (soundOn && video.muted) { soundOn = false; say("warn", SOUND_REFUSED); }       // the browser kept it muted
    else if (persist) prefs.set("sound", soundOn);
    announce();
    watchForSilence();
  }
  /** `persist: false` while a slider is dragged (the loudness follows, the choice is saved when it is let go). */
  function setVolume(percent, { persist = true } = {}) {
    volume = cleanVolume(Number(percent));
    applySound();
    if (persist) prefs.set("volume", volume);
    announce();
  }
  ctx.sound = { get on() { return soundOn; }, get volume() { return volume; }, set: setSound, toggle: () => setSound(!soundOn), setVolume };
  // The clock asks when play() was refused with the sound on: play silent instead (the saved choice stays, so that a later visit tries again).
  clock.onSoundRefused = () => {
    if (!soundOn) return false;
    soundOn = false;
    applySound();
    announce();
    say("warn", SOUND_REFUSED);
    return true;
  };
  for (const ev of ["playing", "pause", "seeked", "ratechange", "ended"]) video.addEventListener(ev, watchForSilence);

  const observer = new ResizeObserver(() => { layout(); draw(); });
  observer.observe(stage);

  syncButtons();
  layout();
  armFrameCallback();                                        // before the clock's own callback: this part draws, that one only moves the clock
  clock.attachVideo(video, data.world, session.video.fps);
  applySound();
  video.src = url(session.video.url);

  return {
    video,
    canvas,
    hint,
    state: () => state,
    sound: ctx.sound,
    scene: ctx.scene,
    setGaze,
    setTrail,
    toggleGaze: () => setGaze(!showGaze),
    resize() { layout(); draw(); },
    destroy() {
      destroyed = true;
      clearTimeout(silenceTimer);
      clock.onSoundRefused = null;
      delete ctx.sound;
      delete ctx.scene;
      frameListeners.clear();
      layoutListeners.clear();
      clock.removeEventListener("time", onTimeScene);
      if (frameCb) { try { video.cancelVideoFrameCallback(frameCb); } catch { /* the element is going away anyway */ } frameCb = 0; }
      clearTimeout(stallTimer);
      observer.disconnect();
      clock.removeEventListener("time", onTime);
      clock.detachVideo();
      video.removeAttribute("src");
      video.load();
      host.textContent = "";
    },
  };
}
