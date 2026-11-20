// The shared playhead. All times are milliseconds since the start of the eye-tracker recording (t0).
//
// While the video plays, the <video> element is the master: every presented frame (requestVideoFrameCallback) moves the clock to
// that frame's media time and emits one 'time' event. While paused, every seek moves the clock at once and emits 'seek' then 'time'.
// Panels never poll: they listen to 'time' (and 'play' / 'pause' / 'ratechange' for the buttons) and read `clock.t`.
//
// Events (CustomEvent, detail in brackets):
//   seek [t, source]   the playhead was moved by a person or a panel
//   time [t, source]   the playhead changed (every seek, and every presented frame while playing)
//   play, pause [t]    the playing state changed (also when the video ends or the browser pauses it)
//   ratechange [rate]  the speed changed
//   problem [text]     something the person should know, in plain words (shown in the status area)

export const RATES = [0.25, 0.5, 1, 2];

// Frame time stamps and media times agree to about 0.005 ms; this much slack keeps "the frame that is showing" stable.
export const FRAME_EPS_MS = 0.5;

/** Index of the first element of the sorted array `a` that is greater than `x` (a.length when there is none). */
export function bisectRight(a, x) {
  let lo = 0;
  let hi = a.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (a[mid] <= x) lo = mid + 1; else hi = mid;
  }
  return lo;
}

/** The video frame showing at time `t`: the last frame whose time stamp is not after t (0 before the first frame, -1 without frames). */
export function frameIndexAt(world, t) {
  if (!world.length) return -1;
  return Math.max(0, bisectRight(world, t + FRAME_EPS_MS) - 1);
}

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

export class Clock extends EventTarget {
  constructor(durationMs) {
    super();
    this.duration = durationMs;
    this._t = 0;
    this._playing = false;
    this._rate = 1;
    this._video = null;
    this._world = new Float64Array(0);
    this._fps = 30;
    this._frameCb = 0;
    this._unhook = [];
    this.onSoundRefused = null;                            // set by the video part: called when play() was refused while the sound was on; true = it went silent, try again
  }

  get t() { return this._t; }
  get playing() { return this._playing; }
  get rate() { return this._rate; }

  _emit(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail }));
  }

  _problem(text) {
    this._emit("problem", { text });
  }

  /** Make `video` the master clock. `worldMs` = one time stamp per video frame (ms since t0), `fps` = nominal frame rate (for the last frame). */
  attachVideo(video, worldMs, fps) {
    this.detachVideo();
    this._video = video;
    this._world = worldMs;
    this._fps = fps > 0 ? fps : (worldMs.length > 1 ? 1000 * (worldMs.length - 1) / (worldMs[worldMs.length - 1] - worldMs[0]) : 30);
    video.playbackRate = this._rate;
    const stopped = () => this._setPlaying(false);
    for (const ev of ["pause", "ended"]) {
      video.addEventListener(ev, stopped);
      this._unhook.push(() => video.removeEventListener(ev, stopped));
    }
    // The browser may start the video by itself (for example when the tab is shown again after it paused the video while hidden): follow it.
    // A 'play' event that arrives after our own pause() already stopped the video is old news: the element's own state decides.
    const started = () => { if (!video.paused && !video.ended) this._setPlaying(true); };
    video.addEventListener("play", started);
    this._unhook.push(() => video.removeEventListener("play", started));
    if (typeof video.requestVideoFrameCallback !== "function") {
      this._problem("This browser cannot tell GazeWake which video frame is showing. Please use a current Microsoft Edge or Chrome.");
      return;
    }
    this._armFrameCallback();
  }

  detachVideo() {
    if (this._video && this._frameCb) this._video.cancelVideoFrameCallback(this._frameCb);
    this._frameCb = 0;
    for (const f of this._unhook) f();
    this._unhook = [];
    this._video = null;
  }

  destroy() {
    this.detachVideo();
    this._playing = false;
  }

  _armFrameCallback() {
    this._frameCb = this._video.requestVideoFrameCallback((now, meta) => {
      this._frameCb = 0;
      this._onFrame(meta);
      if (this._video) this._armFrameCallback();
    });
  }

  _onFrame(meta) {
    const shown = frameIndexAt(this._world, meta.mediaTime * 1000);
    // While a seek is under way a callback may still deliver a frame of the OLD position: only the frame at the seek target counts. The target's frame is worked out
    // WITHOUT the slack of frameIndexAt: a target 0.3 ms before a frame's stamp is shown by the frame BEFORE it, and that frame's callback is the only one there will be
    // (a paused video presents nothing more); with the slack it was thrown away as old and the clock stayed one frame ahead of the picture.
    const target = Math.max(0, bisectRight(this._world, this._video.currentTime * 1000) - 1);
    if (this._video.seeking && shown !== target) return;
    const t = clamp(meta.mediaTime * 1000, 0, this.duration);
    if (this._playing) {
      this._t = t;
      this._emit("time", { t, source: "video" });
    } else if (frameIndexAt(this._world, this._t) !== shown) {
      this._t = t;                                         // paused, but the picture is not the frame the clock says: believe the picture
      this._emit("time", { t, source: "video" });
    }
  }

  _setPlaying(on) {
    if (this._playing === on) return;
    this._playing = on;
    this._emit(on ? "play" : "pause", { t: this._t });
  }

  /** Move the playhead: `tState` is what the clock reads afterwards, `tVideo` where the video goes (they differ only for frame stepping). */
  _goto(tState, tVideo, source) {
    this._t = clamp(tState, 0, this.duration);
    if (this._video) this._video.currentTime = clamp(tVideo, 0, this.duration) / 1000;
    this._emit("seek", { t: this._t, source });
    this._emit("time", { t: this._t, source });
  }

  /** Move to `tMs` (clamped to the recording). Garbage (NaN) is ignored. Returns the time actually set. */
  seek(tMs, source = "api") {
    if (typeof tMs !== "number" || !Number.isFinite(tMs)) return this._t;
    const t = clamp(tMs, 0, this.duration);
    this._goto(t, t, source);
    return t;
  }

  play() {
    if (!this._video) return Promise.resolve();
    const last = this._world.length - 1;
    if (this._t >= this.duration - 1 || (last >= 0 && frameIndexAt(this._world, this._t) >= last)) this.seek(0, "play");
    this._setPlaying(true);
    return this._start(true);
  }

  /** video.play(); a refusal with the sound on (the browser lets a page play with sound only after a click or key press) is tried once more, silent. */
  _start(mayRetrySilent) {
    const video = this._video;
    return video.play().catch((e) => {
      if (e && e.name === "NotAllowedError" && mayRetrySilent && this._video === video && !video.muted && this.onSoundRefused && this.onSoundRefused()) return this._start(false);
      this._setPlaying(false);
      if (e && e.name === "AbortError") return;            // pause() came first: nothing wrong
      this._problem(e && e.name === "NotAllowedError"
        ? "The browser did not allow playback yet. Click once on the page, then press Play again."
        : "The video cannot be played. Check that the recording file is still where it was, then reload this page.");
    });
  }

  pause() {
    this._setPlaying(false);
    if (this._video) this._video.pause();
  }

  toggle() {
    if (this._playing) { this.pause(); return Promise.resolve(); }
    return this.play();
  }

  /** Only the speeds in RATES are accepted. Returns whether the speed was set. */
  setRate(rate) {
    const r = Number(rate);
    if (!RATES.includes(r)) return false;
    this._rate = r;
    if (this._video) this._video.playbackRate = r;
    this._emit("ratechange", { rate: r });
    return true;
  }

  /** Show the frame `n` frames after (before, when negative) the one showing now. Pauses first. Returns the frame index shown afterwards (-1: no video). */
  stepFrame(n) {
    const w = this._world;
    if (!w.length) return -1;
    this.pause();
    const now = frameIndexAt(w, this._t);
    const step = Number.isFinite(n) ? Math.trunc(n) : 0;
    if (step === 0) return now;
    const i = clamp(now + step, 0, w.length - 1);
    // Seek to the MIDDLE of the frame's interval: seeking to the time stamp itself can show the previous frame after rounding.
    const mid = i + 1 < w.length ? (w[i] + w[i + 1]) / 2 : w[i] + 500 / this._fps;
    this._goto(w[i], mid, "step");
    return i;
  }
}
