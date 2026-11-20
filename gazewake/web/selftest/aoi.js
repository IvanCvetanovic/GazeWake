// Browser self-test of the Areas editor as a whole (docs/FEATURES_SPEC.md, Areas), the page of tools/selftest_aoi.py. It joins the four halves that were built apart:
// the geometry and the model (aoi_geometry.js, aoi_model.js), the tab (aoi.js), the drawing overlay (aoi_overlay.js) and the video hook (video.js: ctx.scene).
//
// ONE SUITE PER PAGE LOAD, chosen by the address (?suite=<name>), because the suites build and destroy viewers of their own:
//   geometry   the cases of aoi_geometry_cases.js (the pure geometry, every document edit and the model with fake input/output). No viewer.
//   tab        the cases of aoi_tab_cases.js (the Areas tab in the real analysis drawer, against the real routes of the areas).
//   overlay    the cases of aoi_overlay_cases.js: the REAL viewer, the REAL overlay, with real mouse and key input that the driver (tools/cdp.py) makes on request:
//              the page keeps the requests in window.__bridge (createInputBridge), the driver polls them and answers (see tools/selftest_aoi.py).
//   app        only opens the real viewer (all its parts, the real analysis drawer) and keeps it in window.__app; the driver then clicks, drags and presses keys with
//              real events and judges the page, the server's files and the requests the server saw. ?features=none removes "aoi" from the session's list of features
//              (a server that does not have the feature); ?tabs=eight puts two stand-in tabs beside the six real ones (the largest drawer GazeWake is built for).
//   scene      opens one of the scenes of aoi_tab_cases.js (?scene=drawer&n=5&eight=1&real=1 ...) for the driver to look at and drive.
// ?only=<part of a name> runs only the cases whose name contains the text. The result of the suites with cases is posted to api/selftest (the driver prints it).
// Whatever goes wrong behind the scenes (a content security policy violation, an uncaught error, an unhandled promise failure) is kept in window.__incidents and is a
// failed check of its own.
import * as api from "../js/api.js";

const incidents = [];
window.__incidents = incidents;
document.addEventListener("securitypolicyviolation", (e) => incidents.push(`blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}`));
window.addEventListener("error", (e) => incidents.push(`${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => incidents.push(`unhandled promise failure: ${(e.reason && e.reason.message) || e.reason}`));

const logBox = document.getElementById("log");
for (const [k, v] of Object.entries({ position: "fixed", left: "8px", bottom: "8px", zIndex: "1000", width: "30vw", maxHeight: "22vh", margin: "0", padding: "6px 8px", overflow: "auto",
  background: "rgba(0, 0, 0, 0.88)", color: "#8f8", font: "11px/1.3 Consolas, monospace", whiteSpace: "pre-wrap", pointerEvents: "none" })) logBox.style[k] = v;       // set by script: the page's policy forbids style text
const params = new URLSearchParams(location.search);
const suite = params.get("suite") || "";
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

const STAND_INS = ["Survey", "Stimulus"];                               // the real Clap tab (phase 2) and the real Statistics tab (phase 3) took the place of their stand-ins

/** The real viewer, as the driver wants it: the session with or without the feature "aoi" (?features=none), the drawer with two stand-in tabs (?tabs=eight).
 *  (main.js starts a viewer by itself when the skeleton is already on the page, so the parts are IMPORTED first and the skeleton built after that.) */
async function openApp(parts) {
  const { start, mountAnalysis, TABS } = parts;
  for (const k of ["tracks", "sidebar", "gaze", "trail", "analysis"]) api.prefs.remove(k);          // a clean browser: no drawer left open by an earlier run
  const override = {};
  if (params.get("features") === "none") {
    override.getJson = async (path) => {
      const r = await api.getJson(path);
      return /\/session$/.test(path) && r && Array.isArray(r.features) ? { ...r, features: r.features.filter((f) => f !== "aoi") } : r;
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

async function runSuite() {
  if (suite === "geometry") {
    const { runCases } = await import("./aoi_geometry_cases.js");
    return { results: (await runCases(only)).map((r) => ({ ...r, ms: 0 })), texts: [] };
  }
  if (suite === "tab") {
    const { collectedTexts, runCases } = await import("./aoi_tab_cases.js");
    await buildSkeleton();
    const results = await runCases(only, (r) => log(`${r.ok ? "PASS" : "FAIL"}  ${r.name}${r.detail ? `  - ${r.detail}` : ""}`));
    return { results, texts: collectedTexts() };
  }
  if (suite === "overlay") {
    const parts = await loadParts();
    const { cases, createInputBridge } = await import("./aoi_overlay_cases.js");
    await buildSkeleton();
    const app = await openApp(parts);
    const bridge = createInputBridge();
    window.__bridge = bridge;
    window.__caseNames = cases.map((c) => c.name);
    const results = [];
    for (const c of cases) {
      if (only && !c.name.toLowerCase().includes(only)) continue;
      const t0 = performance.now();
      let ok = true;
      let detail = "";
      try {
        detail = String((await c.run({ ctx: app.ctx, app, input: bridge.input })) || "");
      } catch (e) {
        ok = false;
        detail = String((e && e.stack) || e).split("\n").slice(0, 4).join(" | ");
      }
      results.push({ name: c.name, ok, detail, ms: Math.round(performance.now() - t0) });
      log(`${ok ? "PASS" : "FAIL"}  ${c.name}${detail ? `  - ${detail}` : ""}`);
    }
    return { results, texts: [] };
  }
  throw new Error(`there is no suite called '${suite}'`);
}

async function main() {
  const started = performance.now();
  if (suite === "app" || suite === "scene") {
    try {
      const parts = suite === "app" ? await loadParts() : null;
      const scenes = suite === "scene" ? (await import("./aoi_tab_cases.js")).scenes : null;
      await buildSkeleton();
      if (suite === "app") {
        await openApp(parts);
      } else {
        const name = params.get("scene") || "drawer";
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
    ({ results, texts } = await runSuite());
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
