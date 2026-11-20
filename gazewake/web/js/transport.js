// The transport bar: play / pause, frame and one-second steps, speed, the scrub bar over the whole recording, and the time readouts
// (video time and the local clock time of the place where the recording was made).

import { RATES, frameIndexAt } from "./clock.js";

const pad = (n, width) => String(n).padStart(width, "0");

/**
 * Time formatters for one session (ms since t0 in, text out).
 *   video(ms)   "05:33.120"  (hours only when needed: "1:05:33.120")
 *   local(ms)   "14:05:33"   clock time in session.tz;  localMs(ms) adds ".120"
 *   date(ms)    "28 May 2026" calendar date in session.tz;  zone(ms) "CEST" / "CET" (tells the two 02:30 of the autumn clock change apart)
 */
export function makeFmt(session) {
  let tz = session.tz || "Europe/Vienna";
  const options = (extra) => ({ timeZone: tz, ...extra });
  let clockFormat;
  try {
    clockFormat = new Intl.DateTimeFormat("en-GB", options({ hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" }));
  } catch (e) {
    tz = "UTC";                                            // an unknown zone name: show UTC rather than nothing
    clockFormat = new Intl.DateTimeFormat("en-GB", options({ hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" }));
  }
  const dateFormat = new Intl.DateTimeFormat("en-GB", options({ day: "numeric", month: "short", year: "numeric" }));
  const zoneFormat = new Intl.DateTimeFormat("en-GB", options({ timeZoneName: "short" }));
  const numericFormat = new Intl.DateTimeFormat("en-GB", options({ hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }));
  const offsetFormat = new Intl.DateTimeFormat("en-GB", options({ timeZoneName: "longOffset" }));

  const ns = BigInt(session.t0_ns);
  // Whole milliseconds since 1970, from exact integer nanoseconds and floored once, so that 59.9996 s never reads "59.1000".
  const instant = (ms) => Number((ns + BigInt(Math.round(ms * 1e6))) / 1000000n);
  const partsOf = (formatter, ms) => (Number.isFinite(ms)
    ? Object.fromEntries(formatter.formatToParts(new Date(instant(ms))).map((x) => [x.type, x.value]))
    : null);

  const local = (ms) => {
    const p = partsOf(clockFormat, ms);
    return p ? `${p.hour}:${p.minute}:${p.second}` : "--:--:--";
  };
  return {
    tz,
    local,
    localMs: (ms) => (Number.isFinite(ms) ? `${local(ms)}.${pad(instant(ms) % 1000, 3)}` : "--:--:--.---"),
    date: (ms) => {
      const p = partsOf(dateFormat, ms);
      return p ? `${p.day} ${p.month} ${p.year}` : "-";
    },
    zone: (ms) => {
      const p = partsOf(zoneFormat, ms);
      return p ? p.timeZoneName : "";
    },
    /** "2026-10-25T02:30:00+01:00" (milliseconds only when not zero): the instant as local clock time with its UTC offset, as in the server's CSV files. */
    iso: (ms) => {
      const p = partsOf(numericFormat, ms);
      const o = partsOf(offsetFormat, ms);
      if (!p || !o) return "";
      const m = /GMT([+-])(\d{1,2})(?::(\d{2}))?/.exec(o.timeZoneName || "");
      const offset = m ? `${m[1]}${pad(m[2], 2)}:${m[3] || "00"}` : "+00:00";
      const milli = instant(ms) % 1000;
      return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}${milli ? `.${pad(milli, 3)}` : ""}${offset}`;
    },
    video: (ms) => {
      if (!Number.isFinite(ms)) return "--:--.---";
      const v = Math.max(0, Math.floor(ms));
      const h = Math.floor(v / 3600000);
      const m = Math.floor(v / 60000) % 60;
      const s = Math.floor(v / 1000) % 60;
      return `${h ? `${h}:${pad(m, 2)}` : pad(m, 2)}:${pad(s, 2)}.${pad(v % 1000, 3)}`;
    },
  };
}

const ICONS = {
  start: "M3 3h2v10H3zM13 3v10L6 8z",
  back1s: "M8 3v10L2 8zM14 3v10L8 8z",
  prev: "M11 3v10L4 8zM12 3h2v10h-2z",
  play: "M4 2v12l10-6z",
  pause: "M3 2h4v12H3zM9 2h4v12H9z",
  next: "M5 3v10l7-5zM2 3h2v10H2z",
  fwd1s: "M8 3v10l6-5zM2 3v10l6-5z",
  end: "M3 3v10l7-5zM11 3h2v10h-2z",
};
const icon = (name) => `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false"><path d="${ICONS[name]}"/></svg>`;
// The spoken name (aria-label) starts with the visible text, so that "click 1 s" or "click Frame" finds the button (voice control, screen readers); the tooltip has the keys.
const button = (act, title, text, name) => `<button type="button" class="tp-btn" data-act="${act}" aria-label="${name}" title="${title}">${icon(act)}<span>${text}</span></button>`;

// The sound button (key S) and the volume slider come from ctx.sound (video.js); a page built without a video part has neither.
// A loudspeaker; with sound off it is crossed out (a shape, not only a colour, tells the state).
const SOUND_ICONS = {
  on: '<path d="M1.5 6h3L8.5 2.5v11L4.5 10h-3z"/><path d="M10.8 5.4a3.6 3.6 0 0 1 0 5.2M12.7 3.5a6.3 6.3 0 0 1 0 9" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
  off: '<path d="M1.5 6h3L8.5 2.5v11L4.5 10h-3z"/><path d="M10.6 5.8l3.8 4.4M14.4 5.8l-3.8 4.4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
};
const SOUND_TEMPLATE = `
  <div class="tp-sound" role="group" aria-label="Sound">
    <button type="button" class="tp-btn tp-sound-btn" data-act="sound" aria-pressed="false" aria-label="Sound. Play the sound of the recording (S key)" title="Play the sound of the recording (S)"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">${SOUND_ICONS.off}</svg><span>Sound</span></button>
    <input type="range" class="tp-volume" min="0" max="100" step="1" value="80" aria-label="Volume" title="Volume" disabled>
  </div>`;

// One flex row that wraps: controls, then the readouts, then the scrub bar. Wide: the controls and readouts make one line and the scrub bar a second one.
// Narrow (css/app.css): the readouts share the second line with the scrub bar, so that the whole bar stays two lines high.
const template = (withSound) => `
<div class="tp-row">
  <div class="tp-group" role="group" aria-label="Playback">
    ${button("start", "Go to the start (Home)", "Start", "Start. Go to the start of the recording (Home key)")}
    ${button("back1s", "One second back (Shift + Left)", "1 s", "1 s back. One second back (Shift plus Left arrow)")}
    ${button("prev", "One frame back (Left)", "Frame", "Frame back. One frame back (Left arrow)")}
    <button type="button" class="tp-btn tp-play" data-act="play" aria-label="Play" title="Play or pause (Space)">${icon("play")}<span>Play</span></button>
    ${button("next", "One frame forward (Right)", "Frame", "Frame forward. One frame forward (Right arrow)")}
    ${button("fwd1s", "One second forward (Shift + Right)", "1 s", "1 s forward. One second forward (Shift plus Right arrow)")}
    ${button("end", "Go to the end (End)", "End", "End. Go to the end of the recording (End key)")}
  </div>
  <div class="tp-speed" role="group" aria-label="Playback speed">
    <span class="tp-speed-name">Speed</span>
    ${RATES.map((r) => `<button type="button" class="tool tp-rate" data-rate="${r}" aria-pressed="false" title="Play at ${r} times normal speed (Up and Down keys)">${r}×</button>`).join("")}
  </div>${withSound ? SOUND_TEMPLATE : ""}
  <dl class="tp-readout">
    <div><dt>Video time</dt><dd class="tp-video">00:00.000</dd><dd class="tp-sub tp-total"></dd></div>
    <div><dt>Clock time</dt><dd class="tp-local"></dd><dd class="tp-sub tp-date"></dd></div>
    <div><dt>Frame</dt><dd class="tp-frame"></dd><dd class="tp-sub tp-frames"></dd></div>
  </dl>
  <div class="scrub" role="slider" tabindex="0" aria-label="Position in the recording">
    <div class="scrub-rail"></div>
    <div class="scrub-walk"></div>
    <div class="scrub-fill"></div>
    <div class="scrub-thumb"></div>
    <div class="scrub-tip" hidden></div>
  </div>
</div>`;

export function mount(host, ctx) {
  const { clock, session, data, fmt } = ctx;
  const duration = session.duration_ms;
  const sound = ctx.sound || null;
  host.innerHTML = template(!!sound);
  const $ = (sel) => host.querySelector(sel);
  const playButton = $(".tp-play");
  const readVideo = $(".tp-video");
  const readLocal = $(".tp-local");
  const readDate = $(".tp-date");
  const readFrame = $(".tp-frame");
  const readFrames = $(".tp-frames");
  const scrub = $(".scrub");
  const tip = $(".scrub-tip");
  $(".tp-total").textContent = `of ${fmt.video(duration)}`;
  readFrames.textContent = `of ${data.world.length}`;

  scrub.setAttribute("aria-valuemin", "0");
  scrub.setAttribute("aria-valuemax", String(Math.round(duration)));

  // The band of the walk follows ctx.session.walk, which the Alignment tab moves IN PLACE when the phone GPS is shifted and announces with
  // 'data:reloaded' (or sets to null / a new object). The part of the walk outside the recording is cut off; a walk wholly outside is not drawn.
  const walkBand = $(".scrub-walk");
  function showWalk() {
    const w = session.walk;
    const ok = w && Number.isFinite(w.start_ms) && Number.isFinite(w.end_ms) && w.end_ms > w.start_ms && w.end_ms > 0 && w.start_ms < duration;
    walkBand.hidden = !ok;
    if (!ok) {
      walkBand.removeAttribute("title");
      return;
    }
    const t0 = Math.max(0, w.start_ms), t1 = Math.min(duration, w.end_ms);
    walkBand.style.setProperty("--w0", String(t0 / duration));
    walkBand.style.setProperty("--w1", String(t1 / duration));
    const beyond = w.start_ms < 0 ? " It starts before the recording." : w.end_ms > duration ? " It goes on after the recording ends." : "";
    walkBand.title = `The walk: ${fmt.video(t0)} to ${fmt.video(t1)} (from the GPS track).${beyond}`;
  }
  showWalk();
  const onReloaded = () => showWalk();
  if (ctx.bus) ctx.bus.addEventListener("data:reloaded", onReloaded);

  let ariaAt = -Infinity;
  function update() {
    const t = clock.t;
    readVideo.textContent = fmt.video(t);
    readLocal.textContent = `${fmt.local(t)} ${fmt.zone(t)}`;
    readDate.textContent = fmt.date(t);
    const fi = frameIndexAt(data.world, t);
    readFrame.textContent = fi >= 0 ? String(fi + 1) : "-";
    scrub.style.setProperty("--p", String(t / duration));
    if (!clock.playing || Math.abs(t - ariaAt) > 1000) {   // a screen reader should not be told 30 times a second
      ariaAt = t;
      scrub.setAttribute("aria-valuenow", String(Math.round(t)));
      scrub.setAttribute("aria-valuetext", `${fmt.video(t)}, ${fmt.local(t)} ${fmt.zone(t)}`);
    }
  }

  function updateButtons() {
    const playing = clock.playing;
    playButton.setAttribute("aria-label", playing ? "Pause" : "Play");
    playButton.querySelector("span").textContent = playing ? "Pause" : "Play";
    playButton.querySelector("svg").innerHTML = `<path d="${ICONS[playing ? "pause" : "play"]}"/>`;
    for (const b of host.querySelectorAll("button[data-rate]")) b.setAttribute("aria-pressed", String(Number(b.dataset.rate) === clock.rate));
  }

  const actions = {
    start: () => clock.seek(0, "transport"),
    back1s: () => clock.seek(clock.t - 1000, "transport"),
    prev: () => clock.stepFrame(-1),
    play: () => clock.toggle(),
    next: () => clock.stepFrame(1),
    fwd1s: () => clock.seek(clock.t + 1000, "transport"),
    end: () => clock.seek(duration, "transport"),
    sound: () => { if (sound) sound.toggle(); },
  };
  const onClick = (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.act) actions[b.dataset.act]();
    else if (b.dataset.rate) clock.setRate(b.dataset.rate);
  };
  host.addEventListener("click", onClick);

  // ---- sound: the button and the slider show the state of ctx.sound (the key S and the browser's refusal change it too)
  const soundButton = $(".tp-sound-btn");
  const volumeSlider = $(".tp-volume");
  function showSound() {
    if (!sound || !soundButton) return;
    soundButton.setAttribute("aria-pressed", String(sound.on));
    soundButton.querySelector("svg").innerHTML = SOUND_ICONS[sound.on ? "on" : "off"];
    volumeSlider.disabled = !sound.on;                      // the slider only works while the sound is on
    if (Number(volumeSlider.value) !== sound.volume) volumeSlider.value = String(sound.volume);
    volumeSlider.title = `Volume: ${sound.volume} %`;
    volumeSlider.setAttribute("aria-valuetext", `${sound.volume} percent`);
  }
  const onVolume = () => sound.setVolume(Number(volumeSlider.value), { persist: false });      // while dragging: only the loudness; the choice is saved when the slider is let go
  const onVolumeSet = () => sound.setVolume(Number(volumeSlider.value));
  if (sound) {
    volumeSlider.addEventListener("input", onVolume);
    volumeSlider.addEventListener("change", onVolumeSet);
    if (ctx.bus) ctx.bus.addEventListener("sound:changed", showSound);
    showSound();
  }

  // ---- scrub bar: click or drag; the seeks of a fast drag are merged to one per display frame
  const timeAt = (clientX) => {
    const r = scrub.getBoundingClientRect();
    return Math.min(1, Math.max(0, (clientX - r.left) / r.width)) * duration;
  };
  let dragging = false;
  let pendingX = null;
  let raf = 0;
  const flush = () => {
    raf = 0;
    if (pendingX !== null) { const x = pendingX; pendingX = null; clock.seek(timeAt(x), "scrub"); }
  };
  scrub.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    dragging = true;
    try { scrub.setPointerCapture(ev.pointerId); } catch (e) { /* a synthetic pointer cannot be captured: the drag still works inside the bar */ }
    scrub.focus({ preventScroll: true });
    pendingX = ev.clientX;
    flush();
  });
  scrub.addEventListener("pointermove", (ev) => {
    if (dragging) {
      pendingX = ev.clientX;
      if (!raf) raf = requestAnimationFrame(flush);
    } else {
      const r = scrub.getBoundingClientRect();
      const t = timeAt(ev.clientX);
      tip.textContent = `${fmt.video(t)}  ·  ${fmt.local(t)}`;
      tip.style.left = `${Math.min(r.width - 80, Math.max(80, ev.clientX - r.left))}px`;
      tip.hidden = false;
    }
  });
  scrub.addEventListener("pointerleave", () => { tip.hidden = true; });
  const endDrag = () => {
    if (!dragging) return;
    dragging = false;
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    flush();
  };
  scrub.addEventListener("pointerup", endDrag);
  scrub.addEventListener("pointercancel", endDrag);

  const onState = () => { updateButtons(); update(); };
  clock.addEventListener("time", update);
  for (const ev of ["play", "pause", "ratechange"]) clock.addEventListener(ev, onState);
  onState();

  return {
    resize() { /* the bar is fluid: nothing to measure */ },
    destroy() {
      if (raf) cancelAnimationFrame(raf);
      clock.removeEventListener("time", update);
      for (const ev of ["play", "pause", "ratechange"]) clock.removeEventListener(ev, onState);
      host.removeEventListener("click", onClick);
      if (ctx.bus) ctx.bus.removeEventListener("data:reloaded", onReloaded);
      if (sound && ctx.bus) ctx.bus.removeEventListener("sound:changed", showSound);
      host.textContent = "";
    },
  };
}
