// Browser self-test of the "Face" tab (js/face.js, docs/FEATURES_SPEC.md, Face plug-in socket). The checks themselves are in face_cases.js; this page runs them, adds the check that nothing went wrong
// behind the scenes (content security policy, errors, unhandled promises) and posts the result to api/selftest. ?only=<part of a name> runs some checks; ?scene=<name> only opens the tab
// in a state to look at (a driver then clicks and presses keys with real events). The Face feature must be switched on in the server that serves this page (GAZEWAKE_FEATURES=face):
// otherwise js/face.js answers 404 and the case module does not load, which this page reports as a fatal problem instead of a pass.
import * as api from "../js/api.js";
import { collectedTexts, runCases, scenes } from "./face_cases.js";

const incidents = [];
document.addEventListener("securitypolicyviolation", (e) => incidents.push(`blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}`));
window.addEventListener("error", (e) => incidents.push(`${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => incidents.push(`unhandled promise failure: ${e.reason && e.reason.message || e.reason}`));

const logBox = document.getElementById("log");
for (const [k, v] of Object.entries({ position: "fixed", right: "8px", bottom: "8px", zIndex: "1000", width: "30vw", maxHeight: "22vh", margin: "0", padding: "6px 8px", overflow: "auto",
  background: "rgba(0, 0, 0, 0.88)", color: "#8f8", font: "11px/1.3 Consolas, monospace", whiteSpace: "pre-wrap", pointerEvents: "none" })) logBox.style[k] = v;       // set by script: the page's policy forbids style text
const params = new URLSearchParams(location.search);
const only = (params.get("only") || "").toLowerCase();
const scene = params.get("scene");
const log = (s) => { logBox.textContent += `\n${s}`; logBox.scrollTop = logBox.scrollHeight; };
const post = (payload) => fetch(`${api.base}api/selftest`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });

async function main() {
  const started = performance.now();
  let fatal = null;
  let results = [];
  try {
    if (scene) {
      if (!scenes[scene]) throw new Error(`there is no scene called ${scene}`);
      await scenes[scene]();
      window.__sceneReady = true;
      return;
    }
    results = await runCases(only, (r) => log(`${r.skipped ? "SKIP" : r.ok ? "PASS" : "FAIL"}  ${r.name}${r.detail ? `  - ${r.detail}` : ""}`), {});
    if (!only) {
      await new Promise((r) => setTimeout(r, 300));                  // anything that goes wrong late (a timer, a promise) has gone wrong by now
      const quiet = incidents.length === 0;
      results.push({ name: "page: no content security policy violation, uncaught error or unhandled promise failure during the whole run", ok: quiet, detail: quiet ? "" : incidents.slice(0, 5).join(" | ") });
    }
  } catch (e) {
    fatal = e && e.message ? e.message : String(e);
    window.__sceneError = fatal;
    log(`FATAL: ${fatal}`);
  }
  if (scene) return;                                                 // a scene only shows something; it reports nothing
  const failed = results.filter((r) => !r.ok);
  log(`done: ${results.length - failed.length} passed, ${failed.length} failed`);
  await post({ kind: "result", final: true, ok: !fatal && failed.length === 0 && results.length > 0, fatal, userAgent: navigator.userAgent, window: `${window.innerWidth}x${window.innerHeight}`,
    dpr: window.devicePixelRatio, scheme: matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light", seconds: Math.round((performance.now() - started) / 1000),
    tests: results, texts: collectedTexts() });
}

main().catch(async (e) => { await post({ kind: "result", final: true, ok: false, fatal: String(e && e.message || e), tests: [] }).catch(() => {}); });
