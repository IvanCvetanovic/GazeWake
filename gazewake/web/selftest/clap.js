// Browser self-test of the Clap tab as a whole (docs/FEATURES_SPEC.md, clap search part 1), the page of tools/selftest_clap.py. It joins the halves that were built apart:
// the sound arithmetic (clap_sync_dsp.js), the tab (clap_sync.js) and the routes of the program (gazewake/api_clap_sync.py, gazewake/audio_track.py).
//
// ONE SUITE PER PAGE LOAD, chosen by the address (?suite=<name>):
//   cases   the cases of clap_sync_cases.js: the sound arithmetic, the tab against a FAKE server, and (with ?real=<json>) the cases that need the REAL server. The real
//           server's facts come in the address: real={"rid": ..., "durationMs": ..., "burstTimesMs": [...]} for a clip made by
//           tools/make_synthetic_video.py --burst-at ... (without --audio-edit). Posts the result to api/selftest.
//   app     only opens the real viewer (all its parts, the real analysis drawer) and keeps it in window.__app; the driver then clicks and presses keys with REAL events
//           and judges the page, the requests the server saw and the server's files. ?without=<feature> removes that name from the session's list of features (a server
//           that does not have it); ?tabs=eight puts one stand-in tab beside the seven real ones (the largest drawer GazeWake is built for).
//   scene   opens one of the scenes of clap_sync_cases.js (?scene=results) for the driver to look at.
// ?only=<part of a name> runs only the cases whose name contains the text.
//
// WHAT THE PAGE WATCHES (window.__audioWatch), because "the tab never plays the sound and never stores it" is a promise about the browser, not about a request log: how
// many live audio contexts were made, how many offline ones, how many decodeAudioData calls, how many sound sources were started, how many media elements were told to
// play, and which keys were written to the browser's storage. The watch only counts; it changes nothing. A control makes it count on purpose (see the driver).
// Whatever goes wrong behind the scenes (a content security policy violation, an uncaught error, an unhandled promise failure) is kept in window.__incidents and is a
// failed check of its own.
import * as api from "../js/api.js";

const watch = {
  liveContexts: 0, offlineContexts: 0, decodes: 0, sourceStarts: 0, mediaPlays: 0, storageKeys: [],
};
window.__audioWatch = watch;
(function installWatch() {
  const construct = (name, key) => {
    const Real = window[name];
    if (typeof Real !== "function") return;
    window[name] = new Proxy(Real, { construct(target, args, newTarget) { watch[key] += 1; return Reflect.construct(target, args, newTarget); } });
  };
  construct("AudioContext", "liveContexts");
  construct("webkitAudioContext", "liveContexts");
  construct("OfflineAudioContext", "offlineContexts");
  construct("webkitOfflineAudioContext", "offlineContexts");
  const wrap = (proto, name, count) => {
    const real = proto && proto[name];
    if (typeof real !== "function") return;
    proto[name] = function (...args) { count(args); return real.apply(this, args); };
  };
  wrap(window.AudioBufferSourceNode && AudioBufferSourceNode.prototype, "start", () => { watch.sourceStarts += 1; });
  wrap(window.HTMLMediaElement && HTMLMediaElement.prototype, "play", () => { watch.mediaPlays += 1; });
  wrap(window.BaseAudioContext && BaseAudioContext.prototype, "decodeAudioData", () => { watch.decodes += 1; });
  wrap(window.Storage && Storage.prototype, "setItem", (args) => { watch.storageKeys.push(String(args[0])); });
}());

const incidents = [];
window.__incidents = incidents;
document.addEventListener("securitypolicyviolation", (e) => incidents.push(`blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}`));
window.addEventListener("error", (e) => incidents.push(`${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => incidents.push(`unhandled promise failure: ${(e.reason && e.reason.message) || e.reason}`));

const logBox = document.getElementById("log");
for (const [k, v] of Object.entries({ position: "fixed", left: "8px", bottom: "8px", zIndex: "1000", width: "30vw", maxHeight: "22vh", margin: "0", padding: "6px 8px", overflow: "auto",
  background: "rgba(0, 0, 0, 0.88)", color: "#8f8", font: "11px/1.3 Consolas, monospace", whiteSpace: "pre-wrap", pointerEvents: "none" })) logBox.style[k] = v;       // set by script: the page's policy forbids style text
const params = new URLSearchParams(location.search);
const suite = params.get("suite") || "cases";
const only = (params.get("only") || "").toLowerCase();
const log = (s) => { logBox.textContent += `\n${s}`; logBox.scrollTop = logBox.scrollHeight; };
const post = (payload) => fetch(`${api.base}api/selftest`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** The page of the viewer (index.html) built into this page: the real skeleton the real parts mount into. */
async function buildSkeleton() {
  const html = await (await fetch(api.base)).text();
  const doc = new DOMParser().parseFromString(html, "text/html");
  for (const n of [...doc.body.children].filter((x) => x.tagName !== "SCRIPT" && x.tagName !== "NOSCRIPT").reverse()) document.body.prepend(document.importNode(n, true));
  if (!(document.getElementById("app") && document.getElementById("analysis"))) throw new Error("index.html lacks the page skeleton or the analysis drawer");
}

const STAND_INS = ["Stimulus"];                                   // one tab that does not exist yet: with the seven real ones (Survey is the seventh) the drawer has the eight it is built for

/** The real viewer, as the driver wants it: the session without a feature (?without=clap_sync), the drawer with one stand-in tab (?tabs=eight).
 *  (main.js starts a viewer by itself when the skeleton is already on the page, so the parts are IMPORTED first and the skeleton built after that.) */
async function openApp(parts) {
  const { start, mountAnalysis, TABS } = parts;
  for (const k of ["tracks", "sidebar", "gaze", "trail", "analysis"]) api.prefs.remove(k);          // a clean browser: no drawer left open by an earlier run
  const override = {};
  const without = params.get("without");
  if (without) {
    override.getJson = async (path) => {
      const r = await api.getJson(path);
      return /\/session$/.test(path) && r && Array.isArray(r.features) ? { ...r, features: r.features.filter((f) => f !== without) } : r;
    };
  }
  const panels = {};
  if (params.get("tabs") === "eight") {
    const tabs = [...TABS, ...STAND_INS.map((label) => ({ id: label.toLowerCase(), label, module: "../selftest/drawer_probe.js" }))];
    panels.analysis = (host, ctx) => mountAnalysis(host, ctx, { tabs });
  }
  const app = await start({ search: location.search, api: override, panels });
  if (app.error) throw new Error(`the viewer did not open: ${app.error}`);
  window.__app = app;
  return app;
}

/** The modules of the viewer, loaded before the skeleton exists (see openApp). */
async function loadParts() {
  const [{ start }, { mount: mountAnalysis }, { TABS }] = await Promise.all([import("../js/main.js"), import("../js/analysis.js"), import("../js/features.js")]);
  return { start, mountAnalysis, TABS };
}

async function main() {
  const started = performance.now();
  if (suite === "app" || suite === "scene") {
    try {
      const parts = suite === "app" ? await loadParts() : null;
      const scenes = suite === "scene" ? (await import("./clap_sync_cases.js")).scenes : null;
      await buildSkeleton();
      if (suite === "app") {
        await openApp(parts);
      } else {
        const name = params.get("scene") || "results";
        if (!scenes[name]) throw new Error(`there is no scene called ${name}`);
        await scenes[name]();
      }
      window.__ready = true;
      log("ready");
    } catch (e) {
      window.__sceneError = e && e.message ? e.message : String(e);
      log(`FATAL: ${window.__sceneError}`);
    }
    return;
  }
  let fatal = null;
  let results = [];
  let texts = [];
  try {
    if (suite !== "cases") throw new Error(`there is no suite called '${suite}'`);
    const { collectedTexts, runCases } = await import("./clap_sync_cases.js");
    await buildSkeleton();
    const real = params.get("real") ? JSON.parse(params.get("real")) : null;
    results = await runCases(only, (r) => log(`${r.ok ? (r.skipped ? "SKIP" : "PASS") : "FAIL"}  ${r.name}${r.detail ? `  - ${r.detail}` : ""}`), { real });
    texts = collectedTexts();
    if (!only) {
      await sleep(300);                                               // anything that goes wrong late (a timer, a promise) has gone wrong by now
      results.push({ name: "page: no content security policy violation, uncaught error or unhandled promise failure during the whole run", ok: incidents.length === 0,
        detail: incidents.length ? incidents.slice(0, 5).join(" | ") : "", ms: 0 });
    }
  } catch (e) {
    fatal = e && e.message ? e.message : String(e);
    log(`FATAL: ${fatal}`);
  }
  const failed = results.filter((r) => !r.ok);
  log(`done: ${results.length - failed.length} passed, ${failed.length} failed`);
  await post({ kind: "result", final: true, suite, ok: !fatal && failed.length === 0 && results.length > 0, fatal, userAgent: navigator.userAgent, window: `${window.innerWidth}x${window.innerHeight}`,
    dpr: window.devicePixelRatio, scheme: matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light", seconds: Math.round((performance.now() - started) / 1000), tests: results, texts });
}

main().catch(async (e) => { await post({ kind: "result", final: true, ok: false, suite, fatal: String((e && e.message) || e), tests: [] }).catch(() => {}); });
