// End-to-end check of the REAL viewer page (real server, real panels). Loaded by js/main.js only when the address has ?e2e=1 AND the server was started
// in self-test mode (GET api/selftest answers 204). Runs a fixed list of checks, posts the result to api/selftest and does not change anything that
// is not undone (the annotation it adds is removed again).
//
// The result holds ONLY check names, pass/fail, numbers and short plain texts: no recording id, no label, no picture of the video. With real recordings
// nothing identifying may leave this file; the driver (tools/e2e.py) prints what is posted.
import * as api from "../js/api.js";
import { frameIndexAt, bisectRight } from "../js/clock.js";
import { pictureRect } from "../js/video.js";
import { shouldFold } from "../js/sidebar.js";
import { measureLayout, judgeLayout, summary } from "./layout.js";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nextFrame = (video, ms = 3000) => new Promise((res, rej) => {
  const t = setTimeout(() => rej(new Error("no frame was presented")), ms);
  video.requestVideoFrameCallback((now, md) => { clearTimeout(t); res(md); });
});

export async function run(app) {
  const t0 = performance.now();
  const out = { checks: [], metrics: {}, errors: [], userAgent: navigator.userAgent, viewport: { w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio } };
  const errors = out.errors;
  window.addEventListener("error", (e) => errors.push(`uncaught: ${String(e.message).slice(0, 160)}`));
  window.addEventListener("unhandledrejection", (e) => errors.push(`unhandled rejection: ${String(e.reason && e.reason.message || e.reason).slice(0, 160)}`));
  document.addEventListener("securitypolicyviolation", (e) => errors.push(`CSP violation: ${e.violatedDirective} ${String(e.blockedURI).slice(0, 80)}`));
  const check = (name, ok, detail = "") => out.checks.push({ name, ok: !!ok, detail: String(detail).slice(0, 300) });
  const test = async (name, fn) => {
    try { const detail = await fn(); check(name, true, detail || ""); } catch (e) { check(name, false, e && e.message || e); }
  };
  const need = (cond, msg) => { if (!cond) throw new Error(msg); };

  const { ctx } = app;
  const { clock, session, data } = ctx;
  const video = document.querySelector("#panel-video video");
  const canvas = document.querySelector("#panel-video canvas");
  const world = data.world;
  const rid = session.rid;
  out.metrics.ready_ms = Math.round(t0);                      // time from the start of the page to "everything loaded and mounted"
  out.metrics.frames = world.length;
  out.metrics.gaze_samples = data.gaze.t_ms.length;
  out.metrics.tracks = session.tracks.length;
  out.metrics.lanes = session.lanes.length;
  out.metrics.route_fixes = session.route ? session.route.n : 0;
  if (performance.memory) out.metrics.js_heap_mb = +(performance.memory.usedJSHeapSize / 1048576).toFixed(1);
  const res = performance.getEntriesByType("resource").filter((r) => r.name.includes("/api/rec/"));
  out.metrics.api_calls = res.map((r) => ({ what: r.name.split("/").slice(-1)[0].split("?")[0], ms: Math.round(r.duration), kb: +(r.decodedBodySize / 1024).toFixed(0) }));

  const layout = () => {
    const w = window.innerWidth, h = window.innerHeight;
    const boxes = ["#sidebar", "#panel-video", "#panel-map", "#panel-tracks", "#transport", "#statusline"].map((s) => [s, document.querySelector(s).getBoundingClientRect()]);
    const problems = [];
    if (document.documentElement.scrollWidth > w || document.documentElement.scrollHeight > h) {
      const low = [...document.querySelectorAll("body *")].map((e) => [e, e.getBoundingClientRect()]).filter(([e, r]) => r.bottom > h + 1 && r.height > 0 && !(e.parentElement && e.parentElement.closest(".analysis, .an-body, [style*=\"overflow\"]") && getComputedStyle(e.parentElement.closest(".analysis, .an-body, [style*=\"overflow\"]")).overflow !== "visible")).sort((a, b) => b[1].bottom - a[1].bottom).slice(0, 3).map(([e, r]) => `${e.tagName.toLowerCase()}${e.id ? "#" + e.id : ""}${e.className && typeof e.className === "string" ? "." + e.className.split(" ")[0] : ""} bottom ${Math.round(r.bottom)}`);
      const esc = [...document.querySelectorAll("body *")].filter((e) => { const cs = getComputedStyle(e); return (cs.position === "absolute" || cs.position === "fixed") && e.getBoundingClientRect().bottom > h; }).slice(0, 3).map((e) => `${e.tagName.toLowerCase()}${e.id ? "#" + e.id : ""}.${typeof e.className === "string" ? e.className.split(" ")[0] : ""} ${Math.round(e.getBoundingClientRect().top)}`);
      const boxes2 = ["abs: " + esc.join(", ")].concat(["#analysis"].map((s) => { const e = document.querySelector(s); if (!e) return `${s} none`; const r = e.getBoundingClientRect(); return `${s} ${Math.round(r.top)}..${Math.round(r.bottom)}`; }));
      problems.push(`page scrolls: ${document.documentElement.scrollWidth}x${document.documentElement.scrollHeight} in ${w}x${h} [${boxes2.join("; ")}] (lowest: ${low.join(", ")})`);
    }
    for (const [n, r] of boxes) if (!(r.left >= -0.5 && r.top >= -0.5 && r.right <= w + 0.5 && r.bottom <= h + 0.5 && r.width > 40 && r.height > 10)) problems.push(`${n} outside or too small: ${Math.round(r.width)}x${Math.round(r.height)}`);
    // the map panel's toolbar and footer (with the privacy sentence of "Show map background") and the hint of the signal panel must be whole, not cut off by their panel
    const mp = document.querySelector("#panel-map").getBoundingClientRect();
    for (const [name, sel] of [["the map toolbar", ".gw-map-bar"], ["the map footer", ".gw-map-foot"], ["the label of 'Show map background'", ".gw-map-foot label"]]) {
      const e = document.querySelector(sel);
      if (!e) continue;                                                             // no route, no map
      const r = e.getBoundingClientRect();
      if (r.bottom > mp.bottom + 0.5 || r.top < mp.top - 0.5 || r.right > mp.right + 0.5 || r.left < mp.left - 0.5) problems.push(`${name} is cut off (${Math.round(r.top)}..${Math.round(r.bottom)} in a map panel of ${Math.round(mp.top)}..${Math.round(mp.bottom)})`);
    }
    const hint = document.querySelector(".gw-hint");
    if (hint && hint.offsetParent !== null && hint.scrollWidth > hint.clientWidth + 1) problems.push(`the hint of the signal panel is cut off (${hint.scrollWidth} > ${hint.clientWidth} px)`);
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i][1], b = boxes[j][1];
      if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) problems.push(`${boxes[i][0]} overlaps ${boxes[j][0]} (${Math.round(a.top)}..${Math.round(a.bottom)} and ${Math.round(b.top)}..${Math.round(b.bottom)}; main ${Math.round(document.querySelector(".main").getBoundingClientRect().width)} px wide)`);
    }
    return problems;
  };

  await test("layout: the page does not scroll, panels are inside the window and do not overlap", async () => {
    const p = layout();
    need(!p.length, p.join("; "));
    const v = document.querySelector("#panel-video").getBoundingClientRect();
    return `video panel ${Math.round(v.width)}x${Math.round(v.height)} in a ${window.innerWidth}x${window.innerHeight} window`;
  });

  // The targets for small laptops (map view at least 120 px high in a window of 614 px or more, no scroll bar, nothing clipped or overlapping, the annotation lane
  // whole, a compact playback bar): judged here for the window this run has; tools/selftest_shell.py runs the same judgement over a table of window sizes.
  const targets = (state) => {
    const m = measureLayout();
    const rows = judgeLayout(m);
    const s = summary(m);
    out.metrics[`layout_${state}`] = { window: `${m.window.w}x${m.window.h}`, map_view_px: s.mapView, map_panel_px: s.mapPanel, signals_px: s.tracks, playback_bar_px: s.transport, video_px: s.video, main_px: s.main, targets_met: rows.filter((r) => r.ok).length, targets: rows.length };
    const bad = rows.filter((r) => !r.ok);
    need(!bad.length, bad.map((r) => `${r.name}: ${r.got} (need ${r.need})`).join("; "));
    return `window ${m.window.w}x${m.window.h}: map view ${s.mapView} px, signals ${s.tracks} px, playback bar ${s.transport} px, video ${s.video} px; ${rows.length} targets met`;
  };
  await test("layout (small laptops): the map view is high enough, the page does not scroll, nothing is clipped, the lane is whole, the playback bar is compact", async () => targets("drawer_closed"));

  await test("video: the picture has the size of the recording and plays", async () => {
    for (let k = 0; k < 100 && video.readyState < 1 && !video.error; k++) await sleep(100);         // a big file needs a moment to deliver its index
    need(!video.error, `the browser could not play the video (error code ${video.error && video.error.code})`);
    need(video.videoWidth > 0 && video.videoHeight > 0, "the browser could not decode the video");
    need(Math.abs(video.duration * 1000 - session.duration_ms) < 100, `video duration ${video.duration * 1000} ms, session ${session.duration_ms} ms`);
    return `${video.videoWidth}x${video.videoHeight}, ${(video.duration).toFixed(1)} s`;
  });

  await test("gaze overlay: painted where the eye tracker looked (or blank when it must be), at 24 places", async () => {
    const g = data.gaze, meta = session.gaze;
    const dpr = window.devicePixelRatio || 1;
    const times = [];
    for (let k = 0; k < 24; k++) times.push(k < 4 ? 400 * k : (session.duration_ms - 1500) * (k - 4) / 19 + 1000);        // the first seconds have no gaze yet
    let painted = 0, blank = 0, wrong = [];
    const ringDist = [];
    for (const t of times) {
      clock.pause();
      const wait = nextFrame(video);
      clock.seek(t, "e2e");
      await wait.catch(() => null);
      await sleep(120);
      const i = frameIndexAt(world, clock.t);
      const tf = world[i];
      let j = bisectRight(g.t_ms, tf) - 1;
      if (j < 0) j = 0;
      if (j + 1 < g.t_ms.length && Math.abs(g.t_ms[j + 1] - tf) < Math.abs(g.t_ms[j] - tf)) j += 1;
      const valid = tf >= meta.first_ms && tf <= meta.last_ms && g.worn[j] === 1 && Number.isFinite(g.x[j]) && Number.isFinite(g.y[j]) && Math.abs(g.t_ms[j] - tf) <= 100;
      const ctx2 = canvas.getContext("2d");
      const cw = canvas.width, ch = canvas.height;
      const count = (x0, y0, w, h) => {
        x0 = Math.max(0, Math.min(cw - 1, Math.round(x0))); y0 = Math.max(0, Math.min(ch - 1, Math.round(y0)));
        w = Math.max(1, Math.min(cw - x0, Math.round(w))); h = Math.max(1, Math.min(ch - y0, Math.round(h)));
        const d = ctx2.getImageData(x0, y0, w, h).data;
        let n = 0;
        for (let p = 3; p < d.length; p += 4) if (d[p] > 20) n++;
        return n;
      };
      if (valid) {
        // during a fixation the viewer draws a ring at the fixation's own centre (not at the single sample); expect the mark where the viewer says it is
        // and, as a separate measurement, report how far that centre is from the raw sample (small on real data, unrelated on synthetic data)
        const st0 = app.panels && app.panels.video && app.panels.video.state ? app.panels.video.state() : {};
        let ex = g.x[j], ey = g.y[j];
        if (st0.mode === "ring" && Number.isFinite(st0.x) && Number.isFinite(st0.y)) { ringDist.push(Math.hypot(st0.x - ex, st0.y - ey)); ex = st0.x; ey = st0.y; }
        const px = ex / meta.width_px * cw, py = ey / meta.height_px * ch, r = 14 * dpr;
        const n = count(px - r, py - r, 2 * r, 2 * r);
        const all = count(0, 0, cw, ch);
        if (n > 6 && all > 0) painted++;
        else {
          const st = app.panels && app.panels.video && app.panels.video.state ? app.panels.video.state() : {};
          wrong.push(`t=${(t / 1000).toFixed(1)}s expected a mark near (${Math.round(ex)}, ${Math.round(ey)}) px of ${meta.width_px}x${meta.height_px}, found ${n} painted pixels (canvas ${cw}x${ch}, frame ${i}, ` +
                     `sample ${j} is ${(g.t_ms[j] - tf).toFixed(1)} ms from the frame; the viewer says ${st.mode}/${st.reason} at sample ${st.i}; clock ${clock.t.toFixed(1)} ms, frame time ${tf.toFixed(1)} ms)`);
        }
      } else {
        const all = count(0, 0, cw, ch);
        if (all === 0) blank++; else wrong.push(`t=${(t / 1000).toFixed(1)}s expected nothing drawn, found ${all} painted pixels`);
      }
    }
    need(!wrong.length, wrong.slice(0, 4).join("; "));
    if (ringDist.length) {
      ringDist.sort((a, b) => a - b);
      out.metrics.fixation_centre_vs_gaze_sample_px = { places: ringDist.length, median: +ringDist[ringDist.length >> 1].toFixed(1), max: +ringDist[ringDist.length - 1].toFixed(1) };
    }
    return `${painted} places with a gaze mark at the expected position, ${blank} places correctly blank`;
  });

  await test("frame stepping: 120 steps forward and 120 back each show exactly the next / previous frame", async () => {
    clock.pause();
    const start = Math.floor(world.length / 3);
    const w0 = nextFrame(video);
    clock.seek(world[start] + 1, "e2e");
    await w0.catch(() => null);
    await sleep(100);
    let idx = frameIndexAt(world, clock.t);
    let worst = 0;
    for (const dir of [1, -1]) {
      for (let k = 0; k < 120; k++) {
        const wait = nextFrame(video);
        const shown = clock.stepFrame(dir);
        const md = await wait;
        need(shown === idx + dir, `step ${dir > 0 ? "forward" : "back"} ${k}: expected frame ${idx + dir}, the clock says ${shown}`);
        idx = shown;
        const err = Math.abs(md.mediaTime * 1000 - world[idx]);
        worst = Math.max(worst, err);
        need(err < 0.5, `frame ${idx}: the picture's time stamp is ${err.toFixed(3)} ms away from the recorded one`);
      }
    }
    out.metrics.step_worst_error_ms = +worst.toFixed(4);
    return `240 steps, worst picture-time error ${worst.toFixed(4)} ms`;
  });

  await test("playback: 3 s at normal speed, no dropped frames, the clock keeps up with the picture", async () => {
    clock.pause();
    const w0 = nextFrame(video);
    clock.seek(Math.min(5000, session.duration_ms / 4), "e2e");
    await w0.catch(() => null);
    await sleep(200);
    const q0 = video.getVideoPlaybackQuality();
    const c0 = clock.t, wall0 = performance.now();
    let events = 0;
    const onTime = () => { events++; };
    clock.addEventListener("time", onTime);
    // how busy is the page's main thread while it plays? (animation-frame spacing and long tasks)
    const raf = [];
    let last = performance.now(), stop = false;
    const tick = (now) => { raf.push(now - last); last = now; if (!stop) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
    let longTasks = 0, longMs = 0;
    let po = null;
    try { po = new PerformanceObserver((l) => { for (const e of l.getEntries()) { longTasks++; longMs += e.duration; } }); po.observe({ entryTypes: ["longtask"] }); } catch (e) { po = null; }
    clock.play();
    await sleep(3000);
    clock.pause();
    stop = true;
    if (po) po.disconnect();
    clock.removeEventListener("time", onTime);
    raf.sort((a, b) => a - b);
    out.metrics.main_thread = { raf_median_ms: +raf[raf.length >> 1].toFixed(1), raf_p95_ms: +raf[Math.floor(raf.length * 0.95)].toFixed(1), raf_max_ms: +raf[raf.length - 1].toFixed(1), long_tasks: longTasks, long_task_ms: Math.round(longMs) };
    const q1 = video.getVideoPlaybackQuality();
    const wall = performance.now() - wall0, adv = clock.t - c0;
    const dropped = q1.droppedVideoFrames - q0.droppedVideoFrames;
    out.metrics.playback = { wall_ms: Math.round(wall), clock_ms: Math.round(adv), decoded: q1.totalVideoFrames - q0.totalVideoFrames, dropped, time_events: events };
    need(adv > wall * 0.9 && adv < wall * 1.1, `the clock advanced ${Math.round(adv)} ms in ${Math.round(wall)} ms of real time`);
    const mt = out.metrics.main_thread;
    need(mt.raf_p95_ms <= 25 && mt.long_tasks <= 2, `the page's own drawing keeps the main thread busy: frame spacing median ${mt.raf_median_ms} ms, p95 ${mt.raf_p95_ms} ms, ${mt.long_tasks} long tasks`);
    // dropped frames are reported, not demanded to be zero: the synthetic test clip has irregular frame times (about 28 fps, variable) that a 60 Hz screen cannot show
    // evenly; real recordings are the real figure (tools/e2e.py --real)
    need(dropped <= 0.25 * (q1.totalVideoFrames - q0.totalVideoFrames), `${dropped} dropped frames of ${q1.totalVideoFrames - q0.totalVideoFrames}`);
    return `clock ${Math.round(adv)} ms in ${Math.round(wall)} ms, ${events} time events, ${dropped} dropped frames, frame spacing p95 ${mt.raf_p95_ms} ms`;
  });

  // ---- sound: off at first; the button and the key S switch it; playing with the sound on keeps the clock, the dropped frames and the main thread as they were
  await test("sound: the Sound button and the key S switch it, and playing with the sound on is as smooth and as exact as without", async () => {
    need(ctx.sound, "the page has no sound controls");
    const button = document.querySelector(".tp-sound-btn"), slider = document.querySelector(".tp-volume");
    need(button && slider, "no Sound button or no Volume slider in the playback bar");
    need(video.muted === true && button.getAttribute("aria-pressed") === "false" && slider.disabled, `at first the picture must be silent: muted ${video.muted}, pressed ${button.getAttribute("aria-pressed")}`);
    button.click();
    need(video.muted === false && Math.abs(video.volume - 0.8) < 1e-9 && button.getAttribute("aria-pressed") === "true" && !slider.disabled, `after a click: muted ${video.muted}, volume ${video.volume}`);
    need(api.prefs.get("sound", false) === true, "the choice is not remembered");
    const said = [];
    const listener = (ev) => { if (/no sound/i.test(ev.detail && ev.detail.text || "")) said.push(ev.detail.text); };
    ctx.bus.addEventListener("status", listener);
    clock.pause();
    const w0 = nextFrame(video);
    clock.seek(Math.min(5000, session.duration_ms / 4), "e2e");
    await w0.catch(() => null);
    await sleep(200);
    const q0 = video.getVideoPlaybackQuality();
    const c0 = clock.t, wall0 = performance.now();
    const raf = [];
    let last = performance.now(), stop = false;
    const tick = (now) => { raf.push(now - last); last = now; if (!stop) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
    let longTasks = 0;
    let po = null;
    try { po = new PerformanceObserver((l) => { longTasks += l.getEntries().length; }); po.observe({ entryTypes: ["longtask"] }); } catch (e) { po = null; }
    clock.play();
    await sleep(3000);
    // what the 3 seconds show (taken before anything else): the picture, the clock and the main thread with the sound on
    stop = true;
    if (po) po.disconnect();
    raf.sort((a, b) => a - b);
    const q1 = video.getVideoPlaybackQuality();
    const wall = performance.now() - wall0, adv = clock.t - c0;
    // the "no sound" note needs 1.5 s of real, unmuted progress of the picture: on a busy machine it comes later; wait for the note or for decoded audio (up to 8 s more)
    for (let k = 0; k < 80 && typeof video.webkitAudioDecodedByteCount === "number" && video.webkitAudioDecodedByteCount === 0 && !said.length; k++) await sleep(100);
    const decoded = typeof video.webkitAudioDecodedByteCount === "number" ? video.webkitAudioDecodedByteCount : null;
    clock.pause();
    ctx.bus.removeEventListener("status", listener);
    const dropped = q1.droppedVideoFrames - q0.droppedVideoFrames, total = q1.totalVideoFrames - q0.totalVideoFrames;
    out.metrics.playback_sound = { wall_ms: Math.round(wall), clock_ms: Math.round(adv), decoded: total, dropped, raf_p95_ms: +raf[Math.floor(raf.length * 0.95)].toFixed(1), long_tasks: longTasks };
    out.metrics.sound = { audio_bytes_decoded: decoded, said_no_sound: said.length };
    need(adv > wall * 0.9 && adv < wall * 1.1, `with the sound on the clock advanced ${Math.round(adv)} ms in ${Math.round(wall)} ms of real time`);
    need(out.metrics.playback_sound.raf_p95_ms <= 25 && longTasks <= 2, `with the sound on the page's own drawing keeps the main thread busy: p95 ${out.metrics.playback_sound.raf_p95_ms} ms, ${longTasks} long tasks`);
    need(dropped <= 0.25 * total, `${dropped} dropped frames of ${total} with the sound on`);
    if (decoded === null) need(said.length === 0, "the page said 'no sound' without being able to count the audio");
    else if (decoded > 0) need(said.length === 0, `the recording has sound (${decoded} bytes decoded) but the page said it has none`);
    else need(said.length === 1, `the recording has no sound track: the page should say so once, it said it ${said.length} times`);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "s", code: "KeyS", bubbles: true, cancelable: true }));
    need(video.muted === true && button.getAttribute("aria-pressed") === "false" && slider.disabled && api.prefs.get("sound", true) === false, "the key S did not switch the sound off");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "s", code: "KeyS", repeat: true, bubbles: true, cancelable: true }));
    need(video.muted === true, "a held-down S switched it again");
    api.prefs.remove("sound");
    api.prefs.remove("volume");
    return `${decoded === null ? "audio not countable" : decoded > 0 ? `${decoded} bytes of audio decoded` : `no audio track: said so ${said.length} time`}; clock ${Math.round(adv)} ms in ${Math.round(wall)} ms, ${dropped} dropped frames, frame spacing p95 ${out.metrics.playback_sound.raf_p95_ms} ms`;
  });

  await test("hottest minute: the button moves the playhead into the walk", async () => {
    const b = document.querySelector("#sidebar .sb-hot");
    if (!b || b.disabled) return "button off (no temperature signal): nothing to test";
    const mid = session.duration_ms / 2;
    clock.seek(mid, "e2e");
    await sleep(300);
    b.click();
    await sleep(400);
    const walk = session.walk;
    const stat = [...document.querySelectorAll("#sidebar .sb-status li")].slice(0, 2).map((li) => li.textContent.trim()).join(" | ");       // the newest messages come first
    if (/no hottest minute to show/i.test(stat)) return "no usable temperature minute (for example all of them while the air sensor was warming up): the button says so in plain words";
    need(Math.abs(clock.t - mid) > 1, `the playhead did not move (button label '${b.textContent.trim()}', walk ${walk ? Math.round(walk.start_ms) + ".." + Math.round(walk.end_ms) : "none"} ms, status: ${stat})`);
    if (walk) need(clock.t >= Math.min(0, walk.start_ms) - 1 && clock.t <= Math.max(session.duration_ms, walk.end_ms) + 1, `moved to ${Math.round(clock.t)} ms, outside the walk ${Math.round(walk.start_ms)}..${Math.round(walk.end_ms)}`);
    return "playhead moved into the walk";
  });

  await test("tracks and lanes: something is drawn", async () => {
    const painted = (c) => {
      const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
      let n = 0;
      for (let p = 3; p < d.length; p += 4 * 7) if (d[p] > 20) n++;
      return n;
    };
    const cs = [...document.querySelectorAll("#tracks-host canvas, #lanes-host canvas")];
    need(cs.length > 0, "no canvas in the tracks or lanes area");
    const n = cs.map(painted);
    need(n.some((x) => x > 50), "all canvases are blank");
    return `${cs.length} canvases, painted samples ${n.join("/")}`;
  });

  await test("map: the route is on the map and the marker is there", async () => {
    if (!session.route) { need(/No GPS route/i.test(document.querySelector("#panel-map").textContent), "no route, but also no plain message"); return "no route for this recording: message shown"; }
    const m = document.querySelector("#panel-map");
    need(m.querySelector(".leaflet-container"), "no map");
    const shapes = m.querySelectorAll(".leaflet-overlay-pane path, .leaflet-overlay-pane canvas");
    need(shapes.length > 0, "the route is not drawn");
    return `${shapes.length} drawn route pieces`;
  });

  // ---- the analysis features (docs/FEATURES_SPEC.md): drawer, metrics, gaze, alignment, comparison
  const panelOf = (id) => document.querySelector(`#an-panel-${id}`);
  const until = async (cond, ms, message) => {
    const t = performance.now();
    while (!cond()) {
      if (performance.now() - t > ms) throw new Error(message);
      await sleep(40);
    }
  };
  const digits = (s) => String(s).replace(/[^0-9]/g, "");
  const rowCell = (panel, label) => {
    const tr = [...panel.querySelectorAll("tr")].find((r) => r.firstElementChild && r.firstElementChild.textContent.trim() === label);
    return tr ? tr.lastElementChild.textContent.trim() : null;
  };

  await test("analysis: M opens the drawer with the tools; at this window size nothing overlaps and the page does not scroll", async () => {
    need(ctx.analysis && ctx.analysis.count >= 3, `expected the metrics, gaze and alignment tools, found ${ctx.analysis && ctx.analysis.count}`);
    for (const id of ["metrics", "gaze", "alignment"]) need(ctx.analysis.tabs.includes(id), `the ${id} tab is not shown although the server lists its feature (session.features: ${JSON.stringify(session.features)}; tabs: ${ctx.analysis.tabs.join(", ")})`);       // the tab gate: the real server lists every feature that loaded
    document.body.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "m", code: "KeyM", bubbles: true, cancelable: true }));
    await until(() => ctx.analysis.isOpen, 3000, "M did not open the drawer");
    await sleep(300);
    const p = layout();
    need(!p.length, p.join("; "));
    const d = document.querySelector("#analysis").getBoundingClientRect();
    const button = document.querySelector(".sb-analysis");
    need(button && button.getAttribute("aria-expanded") === "true" && /^Close the analysis tools/.test(button.textContent), "the button in the side panel does not say that it will close the drawer");
    need(document.querySelector("#sidebar").dataset.collapsed === String(shouldFold(window.innerWidth)), `the side panel is ${document.querySelector("#sidebar").dataset.collapsed === "true" ? "folded" : "open"}: that is not what the width of the window asks for`);
    const t = targets("drawer_open");
    return `drawer ${Math.round(d.width)} px wide in a ${window.innerWidth} px window; ${t}`;
  });

  await test("metrics: the numbers on the screen are the numbers of the server for the same stretch", async () => {
    ctx.bus.dispatchEvent(new CustomEvent("select", { detail: null }));         // the hottest-minute button above may have left a selected span, which the tab (rightly) chooses first
    ctx.analysis.open("metrics");
    const panel = panelOf("metrics");
    const walkOption = () => [...panel.querySelectorAll('[role="option"]')].find((o) => /^The walk/.test(o.textContent.trim()));
    const chosen = () => [...panel.querySelectorAll('[role="option"]')].find((o) => o.getAttribute("aria-selected") === "true");
    await until(() => rowCell(panel, "Fixations") !== null, 15000, "the Metrics tab shows no numbers");
    const want = await api.getJson(`api/rec/${rid}/metrics`);                    // no t0 / t1: the server's own stretch, the walk
    const shown = () => Number(digits(rowCell(panel, "Fixations")));
    const settle = async (ms) => {                                               // the page fetches again after a change of stretch: wait for the new numbers
      const t = performance.now();
      while (performance.now() - t < ms) { if (shown() === want.eye.fixations.count) return true; await sleep(60); }
      return false;
    };
    if (session.walk) need(walkOption() && chosen() === walkOption(), `the walk should be the stretch chosen at first (chosen: ${chosen() ? chosen().textContent.trim().replace(/[0-9]/g, "#").slice(0, 30) : "none"})`);
    need(await settle(15000), `the page shows ${shown()} fixations, the server says ${want.eye.fixations.count}`);
    const shownBlinks = Number(digits(rowCell(panel, "Blinks")));
    need(shownBlinks === want.eye.blinks.count, `the page shows ${shownBlinks} blinks, the server says ${want.eye.blinks.count}`);
    if (session.route) {
      const dist = rowCell(panel, "Distance");
      need(dist && /\d/.test(dist), "no route distance shown although there is a route");
      need(want.route.distance_m === null || (want.route.distance_m >= 0 && want.route.distance_m < 20000), `route distance ${want.route.distance_m} m is not plausible`);
    }
    if (want.window.duration_s >= 60 && want.eye.fixations.per_minute !== null) need(want.eye.fixations.per_minute > 5 && want.eye.fixations.per_minute < 600, `fixations per minute ${want.eye.fixations.per_minute} is not plausible`);
    need(!/NaN|undefined|null/.test(panel.textContent), "'NaN', 'undefined' or 'null' on the screen");
    out.metrics.analysis_signals_rows = panel.querySelectorAll("tr").length;
    return "fixations, blinks and route agree with the server; no raw values on screen";
  });

  await test("gaze: the heat map is drawn and has a text alternative", async () => {
    ctx.analysis.open("gaze");
    const panel = panelOf("gaze");
    await until(() => { const c = panel.querySelector("canvas.gz-canvas"); return c && /Heat map of where the person looked in the camera picture/.test(c.getAttribute("aria-label") || ""); }, 15000, "the heat map was not drawn");
    const c = panel.querySelector("canvas.gz-canvas");
    const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    let painted = 0;
    for (let p = 3; p < d.length; p += 4 * 5) if (d[p] > 20) painted++;
    need(painted > 200, "the heat map canvas is blank");
    need(/camera/i.test(panel.textContent) && /head/i.test(panel.textContent), "the sentence about the camera turning with the head is missing");
    const map = await api.getJson(`api/rec/${rid}/gazemap?bins=32x24`);
    const words = panel.querySelector(".gz-summary").textContent;
    if (Number.isFinite(map.samples_total)) {                                          // newer servers say how many samples there are in all: the name means the same as in the Metrics tab
      need(words.startsWith(`${map.n} of ${map.samples_total} gaze samples could be placed in the picture`), "the sentence does not say how many of all the gaze samples could be placed");
      const all = await api.getJson(`api/rec/${rid}/metrics`);
      need(all.eye.gaze_samples === map.samples_total, `the map counts ${map.samples_total} gaze samples in all, the numbers ${all.eye.gaze_samples}`);
    } else need(words.startsWith(`${map.n} gaze samples could be placed in the picture`), "the sentence does not say that the samples were placed in the picture");
    need(panelOf("metrics").querySelector(".mt-window").textContent === panel.querySelector(".gz-window").textContent, "the Metrics tab and the Gaze tab word the same stretch differently");
    return "heat map drawn, summary and warning sentence present; same stretch words as the numbers";
  });

  await test("alignment: shifting one source moves exactly its signals (and the route only for the route) and is undone again", async () => {
    ctx.analysis.open("alignment");
    const panel = panelOf("alignment");
    const al = await api.getJson(`api/rec/${rid}/alignment`);
    if (!al.sources.length) return "this recording has nothing that can be shifted: nothing to test";
    need(!al.sources.some((s) => /eye/i.test(s.source)), "the eye tracker must not be offered for shifting");
    await until(() => panel.querySelector(".al-row"), 10000, "the Alignment tab lists no sources");
    need(panel.querySelectorAll(".al-row").length === al.sources.length, "the tab and the server list a different number of sources");
    const pick = al.sources.find((s) => s.tracks > 0) || al.sources[0];
    const row = [...panel.querySelectorAll(".al-row")].find((r) => r.dataset.source === pick.source);
    need(row, "no row for the first source");
    const firstOf = (a) => a.find((x) => Number.isFinite(x));
    const snapshot = () => ({ tracks: Object.fromEntries(session.tracks.map((t) => [t.id, firstOf(data.tracks[t.id].t_ms)])), route: data.route ? firstOf(data.route.t_ms) : null });
    const before = snapshot();
    const waitReload = () => new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error("the data were not reloaded")), 10000);
      ctx.bus.addEventListener("data:reloaded", () => { clearTimeout(t); res(); }, { once: true });
    });
    let reloaded = waitReload();
    row.querySelector('button[data-delta="10"]').click();
    await reloaded;
    await sleep(200);
    const after = snapshot();
    let moved = 0, strayed = 0;
    for (const t of session.tracks) {
      const d = after.tracks[t.id] - before.tracks[t.id];
      if (Number.isNaN(d)) continue;
      if (Math.abs(d - 10000) < 1) moved++; else if (Math.abs(d) > 1e-6) strayed++;
    }
    need(strayed === 0, `${strayed} signal(s) moved by something other than 10 s`);
    need(moved === pick.tracks, `${moved} signal(s) moved, the tab announced ${pick.tracks}`);
    if (before.route !== null) {
      const dr = after.route - before.route;
      if (pick.source === "route") need(Math.abs(dr - 10000) < 1, "the route did not move with its own shift");
      else need(Math.abs(dr) < 1e-6, "the route moved although it was not shifted");
    }
    const saved = await api.getJson(`api/rec/${rid}/alignment`);
    need(Math.abs((saved.offsets_s[pick.source] || 0) - 10) < 1e-6, "the shift was not saved on the server");
    reloaded = waitReload();
    row.querySelector(".al-reset").click();
    await reloaded;
    await sleep(200);
    const back = snapshot();
    for (const t of session.tracks) need(!(Math.abs(back.tracks[t.id] - before.tracks[t.id]) > 1e-6), `the reset did not bring ${t.id} back`);
    if (before.route !== null) need(Math.abs(back.route - before.route) < 1e-6, "the reset did not bring the route back");
    const clean = await api.getJson(`api/rec/${rid}/alignment`);
    need(Object.values(clean.offsets_s).every((x) => Math.abs(x) < 1e-9), "the server still holds a shift after the reset");
    return `${moved} signal(s) of one source moved by 10 s and back; the others stayed`;
  });

  await test("walk: a shift of the phone GPS route moves the band on the scrub bar and the stretch list; a wrong shift (an hour) is said in plain words", async () => {
    if (!session.walk || !data.route) return "this recording has no walk or no route: nothing to test";
    ctx.analysis.open("alignment");
    const panel = panelOf("alignment");
    await until(() => panel.querySelector('.al-row[data-source="route"]'), 10000, "the Alignment tab has no row for the route");
    const row = panel.querySelector('.al-row[data-source="route"]');
    const waitReload = () => new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error("the data were not reloaded")), 10000);
      ctx.bus.addEventListener("data:reloaded", () => { clearTimeout(t); res(); }, { once: true });
    });
    const D = session.duration_ms;
    const band = document.querySelector(".scrub-walk");
    const bandOk = () => {
      const w0 = Math.max(0, session.walk.start_ms) / D, w1 = Math.min(D, session.walk.end_ms) / D;
      return w1 > w0 ? !band.hidden && Math.abs(Number(band.style.getPropertyValue("--w0")) - w0) < 1e-6 && Math.abs(Number(band.style.getPropertyValue("--w1")) - w1) < 1e-6 : band.hidden;
    };
    need(bandOk(), "the band on the scrub bar does not show the walk to begin with");
    const start0 = session.walk.start_ms;
    let reloaded = waitReload();
    row.querySelector('button[data-delta="10"]').click();
    await reloaded;
    await sleep(300);
    need(Math.abs(session.walk.start_ms - start0 - 10000) < 1, "the walk did not move by 10 s with the route");
    need(bandOk(), "the band on the scrub bar did not follow the shifted walk");
    ctx.analysis.open("metrics");
    const metricsPanel = panelOf("metrics");
    await until(() => metricsPanel.querySelector(".mt-result table") && metricsPanel.querySelector(".mt-status").textContent === "", 15000, "the Metrics tab shows no numbers");
    const entry = [...metricsPanel.querySelectorAll('[role="option"]')].find((o) => /^The walk/.test(o.textContent.trim()));
    if (entry) {
      const c0 = Math.max(0, session.walk.start_ms), c1 = Math.min(D, session.walk.end_ms);
      need(c1 <= c0 || entry.querySelector(".sg-detail").textContent === `${ctx.fmt.local(c0)} - ${ctx.fmt.local(c1)}`, "the stretch list still shows the old walk");
    }
    ctx.analysis.open("alignment");
    // an hour off: the classic mistake of a phone clock
    reloaded = waitReload();
    const input = row.querySelector(".al-input");
    input.value = "3600";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await reloaded;
    await sleep(300);
    need(session.walk.start_ms >= D || session.walk.end_ms <= 0, "a shift of an hour should put the walk outside the recording");
    need(band.hidden, "the band is still drawn for a walk that lies outside the recording");
    ctx.analysis.open("metrics");
    await until(() => /outside the recording/.test(metricsPanel.querySelector(".mt-walknote").textContent) && !metricsPanel.querySelector(".mt-walknote").hidden, 15000, "the Metrics tab does not say that the walk lies outside the recording");
    await until(() => /^Whole recording/.test(metricsPanel.querySelector(".mt-window").textContent), 15000, "the numbers are not labelled as those of the whole recording");
    ctx.analysis.open("alignment");
    reloaded = waitReload();
    row.querySelector(".al-reset").click();
    await reloaded;
    await sleep(300);
    need(Math.abs(session.walk.start_ms - start0) < 1 && bandOk(), "the reset did not bring the walk back");
    return "the band and the list moved with the route; an hour off was said in words; reset brought everything back";
  });

  await test("compare: the page and its data answer for this recording", async () => {
    const page = await fetch(api.url("compare"));
    need(page.ok && /text\/html/.test(page.headers.get("content-type") || ""), `the comparison page answered ${page.status}`);
    need(page.headers.get("referrer-policy") === "origin", "the comparison page needs the app page's referrer policy");
    need((session.features || []).includes("compare"), "the session does not list the compare feature");
    const c = await api.getJson(`api/rec/${rid}/compare`);
    need(c.metrics && c.metrics.window && Array.isArray(c.tracks), "the comparison data have no metrics or tracks");
    if (session.route) {
      need(c.route && c.route.t_ms.length > 1, "the route is missing");
      const startsInside = !!session.walk && session.walk.start_ms >= 0;         // times are since the COUNTED walk start: a walk that began before the recording is cut to the recording start
      need(c.route.t_ms[0] >= -1e-6 && (!startsInside || c.route.t_ms[0] <= 1), "the route does not start at the counted walk start");
    }
    const csv = await fetch(api.url("api/compare.csv"));
    need(csv.ok, `compare.csv answered ${csv.status}`);
    const buf = new Uint8Array(await csv.arrayBuffer());
    need(buf[0] === 0xEF && buf[1] === 0xBB && buf[2] === 0xBF, "compare.csv has no byte-order mark");
    return "page, per-walk data and CSV answer";
  });

  await test("analysis: the drawer closes again and the page is as before", async () => {
    ctx.analysis.close();
    await sleep(300);
    need(!ctx.analysis.isOpen && document.querySelector("#analysis").hidden, "the drawer did not close");
    const p = layout();
    need(!p.length, p.join("; "));
  });

  await test("annotations: pressing A adds one, it is saved on the server, and it can be removed again", async () => {
    const path = `api/rec/${rid}/annotations`;
    const before = await api.getJson(path);
    document.body.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "A", code: "KeyA", bubbles: true, cancelable: true }));        // cancelable, like a real key press
    let after = before;
    for (let k = 0; k < 40 && after.items.length <= before.items.length; k++) { await sleep(150); after = await api.getJson(path); }
    need(after.items.length === before.items.length + 1, `${before.items.length} annotations before, ${after.items.length} after`);
    need(after.revision > before.revision, "the revision did not change");
    const r = await api.putJson(path, { revision: after.revision, items: before.items });                  // put things back as they were
    const final = await api.getJson(path);
    need(final.items.length === before.items.length, "could not restore the annotations");
    return `saved (revision ${before.revision} -> ${after.revision}) and removed again (revision ${r.revision})`;
  });

  await test("layout: the annotation lane with all its buttons is whole in this window, and the lanes share the time axis of the signal tracks", async () => {
    const panel = document.querySelector("#panel-tracks").getBoundingClientRect();
    const lane = document.querySelector(".gw-lane-ann");
    need(lane, "no annotation lane");
    const l = lane.getBoundingClientRect();
    need(l.top >= panel.top && l.bottom <= panel.bottom + 0.5, `the annotation lane (${Math.round(l.top)}..${Math.round(l.bottom)}) is cut off by its panel (${Math.round(panel.top)}..${Math.round(panel.bottom)})`);
    const head = lane.querySelector(".gw-ann-head").getBoundingClientRect();
    const buttons = [...lane.querySelectorAll("button")].filter((b) => !b.hidden);
    need(buttons.length >= 3, `only ${buttons.length} buttons in the annotation lane`);
    for (const b of buttons) {
      const r = b.getBoundingClientRect();
      need(r.bottom <= panel.bottom + 0.5 && r.right <= head.right + 0.5 && r.left >= head.left - 0.5, `button "${b.textContent}" is cut off or sticks out (${Math.round(r.left)}..${Math.round(r.right)} x ${Math.round(r.top)}..${Math.round(r.bottom)})`);
      need(r.height >= 23.5, `button "${b.textContent}" is only ${r.height} px high`);
    }
    const host = document.querySelector("#lanes-host");
    need(host.scrollHeight <= host.clientHeight + 1, `the lanes hide ${host.scrollHeight - host.clientHeight} px of their content`);
    const tc = document.querySelector("#tracks-host canvas").getBoundingClientRect(), lp = document.querySelector(".gw-lane-plot").getBoundingClientRect();
    need(Math.abs(tc.left - lp.left) <= 1 && Math.abs(tc.width - lp.width) <= 1, `the lanes (${lp.left}+${lp.width}) and the signal tracks (${tc.left}+${tc.width}) do not share one time axis`);
    return `window ${innerWidth}x${innerHeight}: annotation lane ${Math.round(l.top)}..${Math.round(l.bottom)} inside its panel (bottom ${Math.round(panel.bottom)}), ${buttons.length} buttons whole`;
  });

  await test("annotations with the keyboard only: A, Tab to the block, Enter opens its form, Escape closes it, Delete removes it; a held key makes one", async () => {
    const path = `api/rec/${rid}/annotations`;
    const before = await api.getJson(path);
    const plot = document.querySelector(".gw-ann-plot");
    const press = (key, init = {}, target = document.body) => { const e = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init }); target.dispatchEvent(e); return e; };
    document.body.focus();
    clock.pause();
    clock.seek(7000, "e2e");
    press("a"); for (let i = 0; i < 4; i++) { await sleep(100); press("a", { repeat: true }); }                  // one press, held
    await sleep(150);
    const blocks = [...plot.querySelectorAll(".gw-ann")];
    need(blocks.length === before.items.length + 1, `${blocks.length} blocks for ${before.items.length} annotations plus one held key`);
    const block = blocks.find((b) => b.getAttribute("aria-label").includes("00:07"));
    need(block, "no block at 00:07");
    block.focus();
    need(block.classList.contains("is-selected") || document.activeElement === block, "the block could not be reached");
    const e = press("Enter", {}, block);
    need(e.defaultPrevented && document.querySelector(".gw-pop"), "Enter on a block did not open its form");
    press("Escape", {}, document.querySelector(".gw-pop input[type=text]"));
    need(!document.querySelector(".gw-pop"), "Escape did not close the form");
    press(" ", {}, block);
    need(!clock.playing, "Space on a block started the video");
    need(document.querySelector(".gw-pop"), "Space on a block did not open its form");
    press("Escape", {}, document.querySelector(".gw-pop input[type=text]"));
    block.focus();
    press("Delete", {}, block);
    let after = before;
    for (let k = 0; k < 40 && (after.items.length !== before.items.length || after.revision === before.revision); k++) { await sleep(150); after = await api.getJson(path); }
    need(after.items.length === before.items.length, `the server holds ${after.items.length} annotations, expected ${before.items.length} again (the one that was made and removed)`);
    return "one annotation for a held key, reached with Tab-focus, form opened and closed by keys, removed by Delete";
  });

  await test("'hottest minute' then Home then A: the annotation is a point at the playhead, not at the hottest minute", async () => {
    const b = document.querySelector("#sidebar .sb-hot");
    if (!b || b.disabled) return "button off (no temperature signal): nothing to test";
    const path = `api/rec/${rid}/annotations`;
    const before = await api.getJson(path);
    document.body.focus();
    clock.pause();
    b.click();
    await sleep(300);
    if (/no hottest minute to show/i.test([...document.querySelectorAll("#sidebar .sb-status li")].slice(0, 2).map((li) => li.textContent).join(" "))) return "no usable temperature minute: the button says so in plain words";
    const hot = clock.t;
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true, cancelable: true }));
    need(clock.t === 0 && hot > 0, `the playhead should be at 0 after Home (it is ${clock.t}, the hottest minute was at ${hot})`);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "a", code: "KeyA", bubbles: true, cancelable: true }));
    let after = before;
    for (let k = 0; k < 40 && after.items.length <= before.items.length; k++) { await sleep(150); after = await api.getJson(path); }
    const added = after.items.find((x) => !before.items.some((y) => y.id === x.id));
    need(added, "no annotation was made");
    const isPoint = added.t0_ms === 0 && added.t1_ms === null;
    await api.putJson(path, { revision: after.revision, items: before.items });
    need(isPoint, `the annotation is ${added.t0_ms}..${added.t1_ms} ms, expected a point at 0 (the hottest minute is a stretch from ${Math.round(hot)} ms)`);
    return "a point at the playhead";
  });

  await test("units: no raw unit name such as 'degC' is shown anywhere on the page", async () => {
    const text = document.body.innerText + " " + [...document.querySelectorAll("#panel-map option")].map((o) => o.textContent).join(" ");
    need(!/degC/.test(text), "the page shows the raw unit 'degC'");
    const titles = [...document.querySelectorAll("[title]")].map((n) => n.title).join(" ");
    need(!/\(degC\)/.test(titles), "a tooltip shows the raw unit 'degC'");
  });

  await test("export: both CSV files download, with a byte-order mark and CRLF", async () => {
    const detail = [];
    for (const what of ["annotations", "table"]) {
      const r = await fetch(api.url(`api/rec/${rid}/export/${what}.csv`));
      need(r.ok, `${what}.csv answered ${r.status}`);
      const buf = new Uint8Array(await r.arrayBuffer());
      need(buf[0] === 0xEF && buf[1] === 0xBB && buf[2] === 0xBF, `${what}.csv has no byte-order mark`);
      const text = new TextDecoder().decode(buf.slice(3));
      need(/\r\n/.test(text), `${what}.csv has no CRLF line ends`);
      detail.push(`${what}: ${buf.length} bytes, ${text.split("\r\n").length - 1} lines, ${text.split("\r\n")[0].split(",").length} columns`);
    }
    return detail.join("; ");
  });

  await test("layout: still fine with every signal track switched on", async () => {
    const boxes = [...document.querySelectorAll("#sidebar .sb-groups input[type=checkbox]")];
    for (const b of boxes) if (!b.checked) { b.checked = true; b.dispatchEvent(new Event("change", { bubbles: true })); }
    await sleep(500);
    const p = layout();
    need(!p.length, p.join("; "));
    return `${boxes.length} tracks on`;
  });

  await test("layout: still fine with the side panel hidden, and back", async () => {
    const t = document.querySelector("#sidebar .sb-toggle");
    t.click(); await sleep(400);
    const p1 = layout();
    t.click(); await sleep(400);
    const p2 = layout();
    need(!p1.length && !p2.length, [...p1, ...p2].join("; "));
  });

  await test("no uncaught errors and no content-security-policy violations during all of this", async () => {
    need(!errors.length, errors.slice(0, 5).join(" | "));
  });

  out.metrics.e2e_ms = Math.round(performance.now() - t0);
  try {
    await fetch(api.url("api/selftest"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(out) });
  } catch (e) {
    document.title = "e2e: could not post the result";
  }
}
