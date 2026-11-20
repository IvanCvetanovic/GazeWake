// Technical check: does the scene video, read straight from the zip, play and seek, and does the time of a presented frame
// (requestVideoFrameCallback mediaTime) match the recorded time stamp of that frame (world_timestamps.csv)?
// Add ?autotest=1 to the address to run the whole check without a person and post the numbers back to the local server.
"use strict";
(async function () {
  const base = location.pathname.replace(/[^/]*$/, "");
  const params = new URLSearchParams(location.search);
  const log = document.getElementById("log");
  const lines = [];
  const say = (s) => { lines.push(s); log.textContent = lines.join("\n"); };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const getJson = async (p) => { const r = await fetch(base + p); if (!r.ok) throw new Error(p + " -> " + r.status); return r.json(); };

  const recs = await getJson("api/recordings");
  const id = recs[0].id;
  const [meta, world] = await Promise.all([getJson(`api/rec/${id}/meta`), getJson(`api/rec/${id}/world`)]);
  const offsets = Float64Array.from(world.offsets_ns, (n) => n / 1e9);          // seconds since the recording start, one per video frame
  say(`video: ${meta.video.width}x${meta.video.height}, ${meta.video.frames} frames, ${meta.video.duration_s.toFixed(3)} s, index first: ${meta.video.index_before_data}`);
  say(`world time stamps: ${offsets.length} frames, last at ${offsets[offsets.length - 1].toFixed(3)} s`);

  const v = document.getElementById("video");
  v.muted = true;
  v.src = `${base}video/${id}.mp4`;

  function once(el, ev, ms) {
    return new Promise((res, rej) => {
      const h = () => { clearTimeout(t); res(); };
      const t = setTimeout(() => { el.removeEventListener(ev, h); rej(new Error("timeout waiting for " + ev)); }, ms);
      el.addEventListener(ev, h, { once: true });
    });
  }
  function nextFrame(ms) {
    return new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error("no frame was presented")), ms);
      v.requestVideoFrameCallback((now, md) => { clearTimeout(t); res(md); });
    });
  }
  function nearest(t) {                                                         // index of the world time stamp closest to t (binary search)
    let lo = 0, hi = offsets.length - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (offsets[mid] < t) lo = mid + 1; else hi = mid; }
    if (lo > 0 && Math.abs(offsets[lo - 1] - t) <= Math.abs(offsets[lo] - t)) lo -= 1;
    return lo;
  }

  if (!params.has("autotest")) { say("Use the player above. (Add ?autotest=1 for the automatic check.)"); return; }

  const result = { ok: false, errors: [], userAgent: navigator.userAgent, video: {}, seeks: [], playback: {} };
  try {
    await once(v, "loadedmetadata", 60000);
    result.video = { duration: v.duration, width: v.videoWidth, height: v.videoHeight, readyState: v.readyState };
    say(`browser sees: ${v.videoWidth}x${v.videoHeight}, duration ${v.duration.toFixed(3)} s`);

    const fps = meta.video.fps || 30;
    const targets = [0, 0.5, 1, v.duration / 3, v.duration / 2, v.duration - 2, v.duration - 0.2];
    let seed = 12345;
    for (let i = 0; i < 10; i++) { seed = (seed * 1103515245 + 12345) & 0x7fffffff; targets.push((seed / 0x7fffffff) * (v.duration - 1)); }
    for (const t of targets) {
      const t0 = performance.now();
      const framePromise = nextFrame(15000);
      v.currentTime = t;
      let md;
      try { md = await framePromise; } catch (e) { v.play().catch(() => {}); md = await nextFrame(15000); v.pause(); }
      const i = nearest(md.mediaTime);
      result.seeks.push({ requested: +t.toFixed(3), currentTime: +v.currentTime.toFixed(3), mediaTime: +md.mediaTime.toFixed(4), frame: i,
                          worldTime: +offsets[i].toFixed(4), delta_ms: +((md.mediaTime - offsets[i]) * 1000).toFixed(2), ms_to_frame: Math.round(performance.now() - t0) });
      say(`seek ${t.toFixed(2)} s -> frame ${i}, media time minus recorded time ${((md.mediaTime - offsets[i]) * 1000).toFixed(1)} ms, ${Math.round(performance.now() - t0)} ms`);
    }

    // play a few seconds and look at the stream of presented frames
    v.currentTime = Math.min(5, v.duration / 4);
    await once(v, "seeked", 15000);
    const frames = [];
    let stop = false;
    const onFrame = (now, md) => { frames.push(md.mediaTime); if (!stop) v.requestVideoFrameCallback(onFrame); };
    v.requestVideoFrameCallback(onFrame);
    const q0 = v.getVideoPlaybackQuality();
    const wall0 = performance.now(), media0 = v.currentTime;
    await v.play();
    await sleep(4000);
    v.pause(); stop = true;
    const q1 = v.getVideoPlaybackQuality();
    const idx = frames.map((m) => nearest(m));
    const steps = {};
    for (let k = 1; k < idx.length; k++) { const d = idx[k] - idx[k - 1]; steps[d] = (steps[d] || 0) + 1; }
    let nonMonotonic = 0;
    for (let k = 1; k < frames.length; k++) if (frames[k] <= frames[k - 1]) nonMonotonic++;
    result.playback = { wall_s: +((performance.now() - wall0) / 1000).toFixed(2), media_advanced_s: +(v.currentTime - media0).toFixed(2), frames_presented: frames.length,
                        dropped: q1.droppedVideoFrames - q0.droppedVideoFrames, decoded: q1.totalVideoFrames - q0.totalVideoFrames, index_steps: steps, non_monotonic: nonMonotonic,
                        max_abs_delta_ms: +Math.max(...frames.map((m, k) => Math.abs((m - offsets[idx[k]]) * 1000))).toFixed(2) };
    say("playback: " + JSON.stringify(result.playback));
    result.ok = true;
  } catch (e) {
    result.errors.push(String(e && e.message || e));
    say("ERROR: " + result.errors.join("; "));
  }
  await fetch(base + "api/selftest", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(result) });
})().catch((e) => { document.getElementById("log").textContent = "ERROR: " + e; });
