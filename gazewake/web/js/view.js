// The visible time window (ms since t0) that the signal tracks and the event lanes share.
// Event 'view' [t0, t1] after every change. With `follow` on, the window moves along when the playhead leaves it.

export const MIN_SPAN_MS = 1000;

export class View extends EventTarget {
  constructor(clock) {
    super();
    this.clock = clock;
    this.duration = clock.duration;
    this.t0 = 0;
    this.t1 = this.duration;
    this.follow = true;
    this._onTime = (ev) => this._follow(ev.detail.t);
    clock.addEventListener("time", this._onTime);
  }

  /** Show [t0, t1]. The span is kept at least 1 s and at most the whole recording; at an edge the window slides instead of shrinking. Returns whether it changed. */
  set(t0, t1) {
    if (!Number.isFinite(t0) || !Number.isFinite(t1)) return false;
    let a = Math.min(t0, t1);
    let b = Math.max(t0, t1);
    const span = Math.min(Math.max(b - a, MIN_SPAN_MS), this.duration);
    const middle = (a + b) / 2;
    a = Math.min(Math.max(middle - span / 2, 0), this.duration - span);
    b = a + span;
    if (a === this.t0 && b === this.t1) return false;
    this.t0 = a;
    this.t1 = b;
    this.dispatchEvent(new CustomEvent("view", { detail: { t0: a, t1: b } }));
    return true;
  }

  _follow(t) {
    const span = this.t1 - this.t0;
    if (!this.follow || span >= this.duration || (t >= this.t0 && t <= this.t1)) return;
    // forward: the playhead enters at a tenth of the window; backward: at nine tenths
    const a = t > this.t1 ? t - 0.1 * span : t - 0.9 * span;
    this.set(a, a + span);
  }

  destroy() {
    this.clock.removeEventListener("time", this._onTime);
  }
}
