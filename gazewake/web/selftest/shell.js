// Browser self-test of the front-end shell (clock, view, video overlay, transport, sidebar, keyboard, main).
// Runs on the MOCK session (made-up data, synthetic video). tools/selftest_shell.py starts the mock server and Edge, waits for the result
// that this page posts to api/selftest, and prints a PASS / FAIL table. By hand: open .../static/selftest/shell.html on the mock server.
import { start, toFloat64, decodeGaze, PANEL_MODULES } from "../js/main.js";
import * as api from "../js/api.js";
import { Clock, RATES, FRAME_EPS_MS, frameIndexAt } from "../js/clock.js";
import { View } from "../js/view.js";
import { makeFmt } from "../js/transport.js";
import { GAZE_STYLE, MAX_GAP_MS, gazeStateAt, pictureRect, nearestIndex } from "../js/video.js";
import { findTemperature, defaultVisible, hottestStep, shouldFold, mainWidthWithBoth, MIN_MAIN_PX } from "../js/sidebar.js";
import { mount as mountAnalysis, visibleTabs } from "../js/analysis.js";
import { TABS as REAL_TABS } from "../js/features.js";
import { WALK_OUTSIDE_NOTE, countedWalk, rawWalk, walkOutside } from "../js/walk.js";

// Anything the browser refuses (content security policy) or that nobody caught is collected and judged at the end.
// Errors thrown inside the files of other parts (tracks, lanes, annotations, map, Leaflet) are reported, but they are not the shell's to fix.
const incidents = [];
const SHELL_FILES = /\/static\/(js\/(main|api|clock|view|video|transport|sidebar)\.js|selftest\/)/;
document.addEventListener("securitypolicyviolation", (e) => incidents.push({ own: true, text: `blocked by the content security policy: ${e.violatedDirective} ${e.blockedURI}` }));
window.addEventListener("error", (e) => incidents.push({ own: SHELL_FILES.test(String(e.filename)), text: `${e.message} (${String(e.filename).split("/").slice(-2).join("/")}:${e.lineno})` }));
window.addEventListener("unhandledrejection", (e) => incidents.push({ own: true, text: `unhandled promise failure: ${e.reason && e.reason.message || e.reason}` }));

const logBox = document.getElementById("log");
const params = new URLSearchParams(location.search);
const only = (params.get("only") || "").toLowerCase();
const results = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (s) => { logBox.textContent += `\n${s}`; logBox.scrollTop = logBox.scrollHeight; };
const post = (payload) => fetch(`${api.base}api/selftest`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
const progress = (text) => { log(text); return post({ kind: "progress", text }).catch(() => {}); };

// ---------------------------------------------------------------- small helpers

function check(condition, message) {
  if (!condition) throw new Error(message);
}
const near = (a, b, tol) => Math.abs(a - b) <= tol;

async function until(condition, ms, message) {
  const t0 = performance.now();
  while (!condition()) {
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(15);
  }
}

function nextFrame(video, ms = 5000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`no video frame was presented within ${ms} ms`)), ms);
    video.requestVideoFrameCallback((now, meta) => { clearTimeout(timer); resolve(meta); });
  });
}

/**
 * Moves the clock to `t` and waits until the browser has PRESENTED that frame. The gaze overlay follows the picture that is showing (video.js), not the
 * clock, so a check of the overlay has to wait for the picture first. (When the frame is already showing nothing has to be waited for.)
 */
async function seekAndShow(app, t) {
  const { clock, data } = app.ctx;
  clock.seek(t);
  const want = frameIndexAt(data.world, t);
  await until(() => shownFrame(app) === want, 8000, `the picture to show frame ${want}`);
}

/** The test's own record of the frames the browser presents (its own frame callback, independent of the code under test): {ms: media time of the last one}. */
function trackFrames(video) {
  const t = { ms: null };
  const loop = () => video.requestVideoFrameCallback((now, md) => { t.ms = md.mediaTime * 1000; loop(); });
  loop();
  return t;
}
/** Index of the video frame the browser is showing (-1 before the first one), by the test's own tracker. */
const shownFrame = (app) => (app.shown.ms === null ? -1 : lastAtOrBefore(app.ctx.data.world, app.shown.ms + 0.5));

// own implementation (not the app's) of "last element <= x"
function lastAtOrBefore(arr, x) {
  let lo = 0;
  let hi = arr.length - 1;
  let answer = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] <= x) { answer = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return answer;
}

function randomRid() {
  return Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, "0")).join("");
}

const keydown = (key, init = {}, target = document.body) => {
  const ev = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(ev);
  return ev;
};

function listen(target, type) {
  const seen = [];
  const handler = (ev) => seen.push(ev.detail);
  target.addEventListener(type, handler);
  return { seen, stop: () => target.removeEventListener(type, handler) };
}

async function test(name, fn) {
  if (only && !name.toLowerCase().includes(only)) return;
  const t0 = performance.now();
  let ok = true;
  let detail = "";
  try {
    detail = (await fn()) || "";
  } catch (e) {
    ok = false;
    detail = e && e.message ? e.message : String(e);
  }
  results.push({ name, ok, detail, ms: Math.round(performance.now() - t0) });
  log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  - ${detail}` : ""}`);
}

// ---------------------------------------------------------------- page skeleton and the shared app

async function buildSkeleton() {
  const html = await (await fetch(api.base)).text();
  const doc = new DOMParser().parseFromString(html, "text/html");
  const nodes = [...doc.body.children].filter((n) => n.tagName !== "SCRIPT" && n.tagName !== "NOSCRIPT");
  for (const n of nodes.reverse()) document.body.prepend(document.importNode(n, true));
  check(document.getElementById("app") && document.getElementById("sidebar") && document.getElementById("transport"), "index.html lacks the page skeleton");
  return doc;
}

let shared = null;

async function openShared() {
  if (shared) return shared;
  for (const k of ["tracks", "sidebar", "gaze", "trail"]) api.prefs.remove(k);
  const app = await start({ search: "" });
  check(!app.error, `the viewer did not open: ${app.error}`);
  app.shown = trackFrames(app.panels.video.video);                  // from the start: before the first frame has been presented
  await until(() => app.panels.video.video.readyState >= 2, 30000, "the video did not load");
  shared = app;
  return app;
}

async function closeShared() {
  if (shared) { shared.destroy(); shared = null; }
}

/** The shared app in a known state: paused, speed 1, gaze and trail on, side panel open, at the start. */
async function calm() {
  const app = await openShared();
  const { clock } = app.ctx;
  clock.pause();
  clock.setRate(1);
  app.panels.video.setGaze(true);
  app.panels.video.setTrail(true);
  if (document.querySelector("#sidebar").dataset.collapsed === "true") app.panels.sidebar.setCollapsed(false);
  clock.seek(0);
  await sleep(30);
  return app;
}

// own implementation (not the app's) of "index of the element nearest to x" in a sorted array
function nearestSorted(arr, x) {
  const k = lastAtOrBefore(arr, x);
  if (k < 0) return 0;
  return k + 1 < arr.length && Math.abs(arr[k + 1] - x) < Math.abs(arr[k] - x) ? k + 1 : k;
}

function frameOf(world, mediaTimeSeconds) {
  const ms = mediaTimeSeconds * 1000;
  const i = nearestSorted(world, ms);
  return { i, error: Math.abs(world[i] - ms) };
}

// ---------------------------------------------------------------- 1. api.js

async function withFetch(stub, fn) {
  const original = window.fetch;
  window.fetch = stub;
  try { return await fn(); } finally { window.fetch = original; }
}
const jsonResponse = (body, status) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
async function failure(promise) {
  try { await promise; } catch (e) { return e; }
  throw new Error("the call should have failed");
}
function plain(e) {
  check(e instanceof Error && e.message, "no message");
  check(!/TypeError|SyntaxError|undefined|\[object|NetworkError|Failed to fetch/.test(e.message), `message is not plain: ${e.message}`);
  check(!e.message.includes(api.base) && !/\/t\/[^ ]/.test(e.message), `message leaks the secret address: ${e.message}`);
  check(/[.!]$/.test(e.message), `message is not a sentence: ${e.message}`);
  return e.message;
}

async function apiTests() {
  await test("api: base is taken from the path at any depth", () => {
    const expected = location.pathname.match(/^\/t\/[^/]+\//)[0];
    check(api.base === expected, `base ${api.base} is not ${expected}`);
    check(location.pathname.split("/").length > 4, "this page should lie deeper than the token folder");
    return `page at ${location.pathname.split("/").slice(3).join("/")}, base is the token folder`;
  });

  await test("api: no answer from the server gives a plain message", async () => {
    const e = await withFetch(() => Promise.reject(new TypeError("Failed to fetch")), () => failure(api.getJson(`api/rec/${randomRid()}/tracks`)));
    check(e.status === 0, "status should be 0");
    check(/did not answer/.test(e.message) && /signal tracks/.test(e.message), e.message);
    return plain(e);
  });

  await test("api: the server's own plain error text is used; status and body are kept", async () => {
    const e = await withFetch(async () => jsonResponse({ error: "The zip file is not readable. Check the file." }, 500), () => failure(api.getJson("api/library")));
    check(e.message === "The zip file is not readable. Check the file." && e.status === 500 && e.body.error, e.message);
    return plain(e);
  });

  await test("api: HTTP errors without a body are explained (404, 403, 500)", async () => {
    const out = [];
    for (const [status, word] of [[404, /could not find the signal tracks/], [403, /refused/], [500, /problem reading the signal tracks/]]) {
      const e = await withFetch(async () => new Response("Not Found", { status }), () => failure(api.getJson(`api/rec/${randomRid()}/tracks`)));
      check(word.test(e.message) && e.status === status, `${status}: ${e.message}`);
      if (status !== 500) {
        check(/Close this tab and open GazeWake again/.test(e.message) && !/reload/i.test(e.message), `${status} must say that this window was closed or restarted, and must not tell to reload: ${e.message}`);
        check(typeof api.isStale === "function" && api.isStale(e), `${status} is recognised as an out-of-date page`);
      } else check(!/closed or restarted/.test(e.message), "a 500 is not an out-of-date page");
      out.push(plain(e).length);
    }
    return "three plain sentences";
  });

  await test("api (U12): the requests of the analysis tools have plain names (your time shifts, the numbers, the gaze map, the comparison), never 'the data'", async () => {
    const asks = [["alignment", "your time shifts"], ["metrics?t0=1&t1=2", "the numbers"], ["gazemap?bins=32x24", "the gaze map"], ["compare", "the comparison"]];
    for (const [tail, name] of asks) {
      const e = await withFetch(async () => new Response("Not Found", { status: 404 }), () => failure(api.getJson(`api/rec/${randomRid()}/${tail}`)));
      check(e.message.startsWith(`GazeWake could not find ${name}. `) && /Close this tab and open GazeWake again/.test(e.message) && api.isStale(e), `${tail}: ${e.message}`);
      const down = await withFetch(() => Promise.reject(new TypeError("Failed to fetch")), () => failure(api.getJson(`api/rec/${randomRid()}/${tail}`)));
      check(down.message.includes(`while loading ${name}.`) && !/the data/.test(down.message), `${tail}: ${down.message}`);
      plain(e); plain(down);
    }
    const saving = await withFetch(async () => new Response("oops", { status: 500 }), () => failure(api.putJson(`api/rec/${randomRid()}/alignment`, { revision: 0, offsets_s: {} })));
    check(/problem saving your time shifts/.test(saving.message), saving.message);
    const csv = await withFetch(async () => new Response("Not Found", { status: 404 }), () => failure(api.getJson("api/compare.csv")));
    check(/could not find the comparison/.test(csv.message), csv.message);
    return "four names, saving and the comparison file";
  });

  await test("api: a 409 keeps its body so that the annotation saver can see the revision", async () => {
    const e = await withFetch(async () => jsonResponse({ revision: 7 }, 409), () => failure(api.putJson(`api/rec/${randomRid()}/annotations`, { revision: 3, items: [] })));
    check(e.status === 409 && e.body.revision === 7, "status/body lost");
    return plain(e);
  });

  await test("api: an answer that is not JSON gives a plain message", async () => {
    const e = await withFetch(async () => new Response("<html>oops", { status: 200 }), () => failure(api.getJson("api/library")));
    return plain(e);
  });

  await test("api: putJson sends JSON with the right header and returns the parsed answer", async () => {
    let seen = null;
    const answer = await withFetch(async (url, init) => { seen = { url, init }; return jsonResponse({ revision: 4 }, 200); },
      () => api.putJson("api/rec/x/annotations", { revision: 3, items: [{ id: "a" }] }));
    check(answer.revision === 4, "answer not parsed");
    check(seen.init.method === "PUT" && seen.init.headers["Content-Type"] === "application/json", "method or header wrong");
    check(JSON.parse(seen.init.body).items[0].id === "a", "body wrong");
    check(seen.url === `${api.base}api/rec/x/annotations`, `url wrong: ${seen.url}`);
    const e = await failure(api.putJson("api/rec/x/annotations", { self: (() => { const o = {}; o.o = o; return o; })() }));
    return plain(e);
  });

  await test("api (F08): a small save is sent with keepalive (it survives a reload of the page); a big one is not", async () => {
    const seen = [];
    await withFetch(async (url, init) => { seen.push(init); return jsonResponse({ revision: 1 }, 200); }, async () => {
      await api.putJson("api/rec/x/annotations", { revision: 0, items: [{ id: "a" }] });
      await api.putJson("api/rec/x/annotations", { revision: 0, items: [{ id: "a", note: "x".repeat(70000) }] });
      await api.putJson("api/rec/x/annotations", { revision: 0, items: [{ id: "a", note: "ä".repeat(35000) }] });
    });
    check(seen[0].keepalive === true, "a small body is sent with keepalive");
    check(!seen[1].keepalive, "a body over the limit of such requests (about 64 KB) is sent normally");
    check(!seen[2].keepalive, "the limit counts bytes, not characters (35 000 characters are 70 000 bytes)");
  });

  await test("api (F06): the words say 'saving' for a save and 'loading' for a read", async () => {
    const put = (stub) => withFetch(stub, () => failure(api.putJson(`api/rec/${randomRid()}/annotations`, { revision: 0, items: [] })));
    const get = (stub) => withFetch(stub, () => failure(api.getJson(`api/rec/${randomRid()}/annotations`)));
    const down = () => Promise.reject(new TypeError("Failed to fetch"));
    const e1 = await put(down);
    check(/while saving the annotations/.test(e1.message) && !/loading/.test(e1.message) && !/reload/i.test(e1.message), `no answer to a save: ${e1.message}`);
    const e2 = await get(down);
    check(/while loading the annotations/.test(e2.message), `no answer to a read: ${e2.message}`);
    const e3 = await put(async () => new Response("oops", { status: 500 }));
    check(/problem saving the annotations/.test(e3.message) && !/reading/.test(e3.message), `a 500 for a save: ${e3.message}`);
    const e4 = await get(async () => new Response("oops", { status: 500 }));
    check(/problem reading the annotations/.test(e4.message), `a 500 for a read: ${e4.message}`);
    const e5 = await put(async () => new Response("Not Found", { status: 404 }));
    check(/closed or restarted/.test(e5.message) && e5.status === 404, `a 404 for a save: ${e5.message}`);
    plain(e1); plain(e3); plain(e5);
  });

  await test("api (phase 0): postJson sends POST with a JSON body (always, even an empty one) and the JSON header, and returns the parsed answer", async () => {
    const seen = [];
    const answer = await withFetch(async (url, init) => { seen.push({ url, init }); return jsonResponse({ ok: true, n: seen.length }, 200); }, async () => {
      const a = await api.postJson("api/rec/x/feature/start", { mode: "test", list: [1, 2] });
      await api.postJson("api/rec/x/feature/cancel", {});
      await api.postJson("api/rec/x/feature/cancel");
      await api.postJson("api/rec/x/feature/cancel", null);
      return a;
    });
    check(answer.ok === true && answer.n === 1, "answer not parsed");
    check(seen[0].init.method === "POST" && seen[0].init.headers["Content-Type"] === "application/json", `method or header wrong: ${seen[0].init.method} / ${JSON.stringify(seen[0].init.headers)}`);
    check(JSON.stringify(JSON.parse(seen[0].init.body)) === '{"mode":"test","list":[1,2]}', `body wrong: ${seen[0].init.body}`);
    check(seen[0].url === `${api.base}api/rec/x/feature/start`, `url wrong: ${seen[0].url}`);
    for (const k of [1, 2, 3]) check(seen[k].init.body === "{}" && seen[k].init.method === "POST" && seen[k].init.headers["Content-Type"] === "application/json", `a POST without something to send must still carry the body {} (the server checks the Origin when it reads the body): ${seen[k].init.body}`);
    const none = await withFetch(async () => new Response(null, { status: 204 }), () => api.postJson("api/rec/x/feature/cancel", {}));
    check(none === null, "an empty answer (204) is null");
    const e = await failure(api.postJson("api/rec/x/feature/start", { self: (() => { const o = {}; o.o = o; return o; })() }));
    check(/could not be saved/.test(e.message), e.message);
    let sentCount = 0;
    const f = await withFetch(async () => { sentCount++; return jsonResponse({}, 200); }, () => failure(api.postJson("api/rec/x/feature/start", () => 1)));
    check(/could not be saved/.test(f.message) && sentCount === 0, "something that cannot be written down is refused in plain words and nothing is sent");
    return `${plain(e).length} + ${plain(f).length} characters of plain text`;
  });

  await test("api (phase 0): postJson uses keepalive only below the 60 KB cap (counted in bytes), exactly like putJson", async () => {
    check(api.KEEPALIVE_MAX_BYTES === 60000, `the cap is ${api.KEEPALIVE_MAX_BYTES}`);
    const sizes = [];
    const seen = [];
    const bytes = (n) => ({ a: "x".repeat(n - 8) });                                  // {"a":"..."} is 8 bytes longer than the text
    const sent = [{ a: "x" }, bytes(59999), bytes(60000), bytes(60001), { a: "x".repeat(70000) }, { a: "ä".repeat(35000) }, {}];
    await withFetch(async (url, init) => { seen.push(init); sizes.push(new TextEncoder().encode(init.body).length); return jsonResponse({}, 200); }, async () => {
      for (const body of sent) await api.postJson("api/rec/x/feature/start", body);
      await api.putJson("api/rec/x/annotations", bytes(60000));
    });
    check(sizes[1] === 59999 && sizes[2] === 60000 && sizes[3] === 60001, `the test bodies are ${sizes.slice(1, 4).join(", ")} bytes`);
    check(seen[0].keepalive === true && seen[6].keepalive === true, "a small POST is sent with keepalive");
    check(seen[1].keepalive === true, "59 999 bytes are below the cap");
    check(!seen[2].keepalive && !("keepalive" in seen[2]), "60 000 bytes are not below the cap: no keepalive");
    check(!seen[3].keepalive && !seen[4].keepalive, "a body above the cap is never sent with keepalive");
    check(!seen[5].keepalive, "the cap counts bytes, not characters (35 000 characters are 70 000 bytes)");
    check(!seen[7].keepalive, "putJson follows the same cap");
  });

  await test("api (phase 0): a POST counts as saving in the words of a failure, and 'this window was closed' appears only for 404 and 403", async () => {
    const post = (stub) => withFetch(stub, () => failure(api.postJson(`api/rec/${randomRid()}/annotations`, {})));
    const down = () => Promise.reject(new TypeError("Failed to fetch"));
    const e1 = await post(down);
    check(e1.status === 0 && /while saving the annotations/.test(e1.message) && !/loading/.test(e1.message) && !/reload/i.test(e1.message), `no answer to a POST: ${e1.message}`);
    const e2 = await post(async () => new Response("oops", { status: 500 }));
    check(/problem saving the annotations/.test(e2.message) && !/reading/.test(e2.message) && !api.isStale(e2), `a 500 for a POST: ${e2.message}`);
    const e3 = await post(async () => new Response("oops", { status: 503 }));
    check(/problem saving the annotations/.test(e3.message) && !/closed or restarted/.test(e3.message) && e3.status === 503, `a bare 503 for a POST: ${e3.message}`);
    // the two statuses that mean "this page belongs to a window that is gone" say so for a POST, exactly as for a PUT
    const e4 = await post(async () => new Response("Not Found", { status: 404 }));
    check(/could not find the annotations/.test(e4.message) && /Close this tab and open GazeWake again/.test(e4.message) && api.isStale(e4), `a 404 for a POST: ${e4.message}`);
    const e5 = await post(async () => new Response("Forbidden", { status: 403 }));
    check(/refused/.test(e5.message) && /Close this tab and open GazeWake again/.test(e5.message) && api.isStale(e5), `a 403 for a POST: ${e5.message}`);
    // a refusal of the gate (400, 409, 412 with {error, code}; 503 for "switched off") shows the server's own sentence and is never taken for a closed window
    const refusals = [[400, "bad_request"], [409, "busy"], [412, "not_ready"], [503, "switched_off"]];
    const out = [];
    for (const [status, code] of refusals) {
      const sentence = `This tool is not ready (made-up ${status}). Check the step before and try again.`;
      const e = await post(async () => jsonResponse({ error: sentence, code }, status));
      check(e.message === sentence && e.status === status && e.body && e.body.code === code, `${status} with a body: ${e.message}`);
      check(!api.isStale(e) && !/closed or restarted/.test(e.message) && !/Close this tab/.test(e.message), `${status} must not read as a closed window: ${e.message}`);
      out.push(plain(e).length);
    }
    for (const status of [400, 412]) {
      const e = await post(async () => new Response("", { status }));
      check(e.message.includes(`could not save the annotations (code ${status})`) && !api.isStale(e), `${status} without a body: ${e.message}`);
      plain(e);
    }
    const e6 = await post(async () => new Response("", { status: 413 }));
    check(/more data than GazeWake accepts/.test(e6.message), e6.message);
    plain(e1); plain(e2); plain(e3); plain(e4); plain(e5); plain(e6);
    return "no answer, 500, 503, 404, 403, 400, 409, 412, 413";
  });

  await test("api: getBin returns an ArrayBuffer; unknown address gives a plain 404 message", async () => {
    const library = await api.getJson("api/library");
    const rid = library[0].rid;
    const buffer = await api.getBin(`api/rec/${rid}/gaze.bin`);
    check(buffer instanceof ArrayBuffer && buffer.byteLength > 1000, "no bytes");
    const e = await failure(api.getBin(`api/rec/${randomRid()}/gaze.bin`));
    check(e.status === 404, `status ${e.status}`);
    return `${buffer.byteLength} bytes; ${plain(e).slice(0, 40)}...`;
  });

  await test("api: prefs work and survive blocked storage", () => {
    api.prefs.set("selftest", { a: [1, 2] });
    check(JSON.stringify(api.prefs.get("selftest")) === '{"a":[1,2]}', "get after set");
    const real = Object.getOwnPropertyDescriptor(Storage.prototype, "getItem");
    const realSet = Object.getOwnPropertyDescriptor(Storage.prototype, "setItem");
    Storage.prototype.getItem = () => { throw new Error("blocked"); };
    Storage.prototype.setItem = () => { throw new Error("blocked"); };
    try {
      api.prefs.set("selftest", "kept in memory");
      check(api.prefs.get("selftest") === "kept in memory", "memory fallback");
      check(api.prefs.get("never-set", 5) === 5, "fallback value");
    } finally {
      Object.defineProperty(Storage.prototype, "getItem", real);
      Object.defineProperty(Storage.prototype, "setItem", realSet);
    }
    api.prefs.remove("selftest");
    check(api.prefs.get("selftest", null) === null, "remove");
  });
}

// ---------------------------------------------------------------- 2. data loading (main.js)

async function dataTests() {
  await test("main: ctx has the documented shape; arrays are typed", async () => {
    const { ctx } = await calm();
    for (const k of ["session", "data", "clock", "view", "bus", "api", "visible", "fmt"]) check(k in ctx, `ctx.${k} missing`);
    check(ctx.bus instanceof EventTarget && ctx.clock instanceof Clock && ctx.view instanceof View, "bus / clock / view types");
    check(typeof ctx.api.getJson === "function" && typeof ctx.api.getBin === "function" && typeof ctx.api.putJson === "function" && typeof ctx.api.postJson === "function" && typeof ctx.api.base === "string", "ctx.api");
    check(typeof ctx.fmt.local === "function" && typeof ctx.fmt.localMs === "function" && typeof ctx.fmt.video === "function", "ctx.fmt");
    const { data, session } = ctx;
    check(data.world instanceof Float64Array && data.world.length === session.video.frames, `world length ${data.world.length} vs ${session.video.frames}`);
    const g = data.gaze;
    check(g.t_ms instanceof Float64Array && g.x instanceof Float32Array && g.y instanceof Float32Array && g.worn instanceof Uint8Array, "gaze types");
    check(g.t_ms.length === session.gaze.manifest.n && g.worn.length === g.x.length, "gaze lengths");
    for (const t of session.tracks) {
      const d = data.tracks[t.id];
      check(d && d.t_ms instanceof Float64Array && d.v instanceof Float64Array && d.t_ms.length === t.n && d.v.length === t.n, `track ${t.id}`);
    }
    for (const l of session.lanes) {
      const d = data.lanes[l.id];
      check(d && d.t0_ms instanceof Float64Array && d.t1_ms instanceof Float64Array && d.t0_ms.length === l.n, `lane ${l.id}`);
      for (const col of Object.values(d.extra)) check(col instanceof Float64Array && col.length === l.n, `lane ${l.id} extra`);
    }
    check(data.route && Object.values(data.route).every((a) => a instanceof Float64Array && a.length === session.route.n), "route");
    return `${data.world.length} frames, ${g.t_ms.length} gaze samples, ${session.tracks.length} tracks, ${session.lanes.length} lanes`;
  });

  await test("main: null becomes NaN, everything else is unchanged (compared with the raw JSON)", async () => {
    const { ctx } = await calm();
    const rid = ctx.session.rid;
    const raw = await api.getJson(`api/rec/${rid}/tracks`);
    let nulls = 0;
    for (const t of ctx.session.tracks) {
      raw[t.id].v.forEach((v, i) => {
        const got = ctx.data.tracks[t.id].v[i];
        if (v === null) { nulls++; check(Number.isNaN(got), `${t.id}[${i}] should be NaN`); } else check(got === v, `${t.id}[${i}]`);
      });
    }
    check(nulls > 0, "the mock has a hole that should have been seen");
    const route = await api.getJson(`api/rec/${rid}/route`);
    check(route.hacc_m.some((v) => v === null) && Number.isNaN(ctx.data.route.hacc_m[route.hacc_m.indexOf(null)]), "route null -> NaN");
    const world = await api.getJson(`api/rec/${rid}/world`);
    check(world.offsets_ns.every((ns, i) => near(ns / 1e6, ctx.data.world[i], 1e-9)), "world ns -> ms");
    const lanes = await api.getJson(`api/rec/${rid}/lanes`);
    check(lanes.fixations.t0_ms.every((v, i) => ctx.data.lanes.fixations.t0_ms[i] === v) && Object.keys(ctx.data.lanes.fixations.extra).join() === Object.keys(lanes.fixations.extra).join(), "lanes");
    return `${nulls} nulls in tracks became NaN`;
  });

  await test("main: gaze.bin typed arrays equal a byte-level read by the manifest", async () => {
    const { ctx } = await calm();
    const buffer = await api.getBin(ctx.session.gaze.url);
    const view = new DataView(buffer);
    const cols = Object.fromEntries(ctx.session.gaze.manifest.columns.map((c) => [c.name, c.offset]));
    const n = ctx.session.gaze.manifest.n;
    for (const i of [0, 1, 777, n - 1]) {
      check(view.getFloat64(cols.t_ms + 8 * i, true) === ctx.data.gaze.t_ms[i], `t_ms[${i}]`);
      check(view.getFloat32(cols.x + 4 * i, true) === ctx.data.gaze.x[i], `x[${i}]`);
      check(view.getFloat32(cols.y + 4 * i, true) === ctx.data.gaze.y[i], `y[${i}]`);
      check(view.getUint8(cols.worn + i) === ctx.data.gaze.worn[i], `worn[${i}]`);
    }
    return `n=${n}`;
  });

  await test("main: decodeGaze and toFloat64 refuse damaged input with plain messages", () => {
    check(toFloat64([1, null, 2.5]).join() === "1,NaN,2.5", "toFloat64");
    const manifest = { n: 10, columns: [{ name: "t_ms", dtype: "float64", offset: 0 }, { name: "x", dtype: "float32", offset: 80 }, { name: "y", dtype: "float32", offset: 120 }, { name: "worn", dtype: "uint8", offset: 160 }] };
    check(decodeGaze(manifest, new ArrayBuffer(176)).worn.length === 10, "good buffer");
    let message = "";
    try { decodeGaze(manifest, new ArrayBuffer(100)); } catch (e) { message = e.message; }
    check(/shorter than announced/.test(message), `short buffer: ${message}`);
    try { decodeGaze({ n: 1, columns: [{ name: "t_ms", dtype: "complex128", offset: 0 }] }, new ArrayBuffer(100)); message = ""; } catch (e) { message = e.message; }
    check(/format this page does not know/.test(message), `dtype: ${message}`);
    try { decodeGaze({ n: 1, columns: [{ name: "t_ms", dtype: "float64", offset: 0 }] }, new ArrayBuffer(100)); message = ""; } catch (e) { message = e.message; }
    check(/missing a column/.test(message), `missing column: ${message}`);
    return "three damaged inputs refused";
  });
}

// ---------------------------------------------------------------- 3. clock

async function clockTests() {
  await test("clock: seek clamps, ignores nonsense, emits seek then time at once", async () => {
    const { ctx } = await calm();
    const { clock } = ctx;
    const order = [];
    const a = () => order.push("seek:" + Math.round(clock.t));
    const b = () => order.push("time:" + Math.round(clock.t));
    clock.addEventListener("seek", a);
    clock.addEventListener("time", b);
    clock.seek(12345.6);
    check(order.join() === "seek:12346,time:12346", `order ${order.join()} (listeners must run synchronously)`);
    check(clock.seek(-50) === 0 && clock.t === 0, "negative");
    check(clock.seek(1e12) === clock.duration && clock.t === clock.duration, "beyond the end");
    order.length = 0;
    for (const bad of [NaN, Infinity, "5", null, undefined]) clock.seek(bad);
    check(order.length === 0, "nonsense must not emit anything");
    clock.removeEventListener("seek", a);
    clock.removeEventListener("time", b);
    check(clock.setRate(3) === false && clock.rate === 1 && clock.setRate("0.5") === true && clock.rate === 0.5 && clock.setRate(1), "setRate accepts only the listed speeds");
    const bare = new Clock(1000);
    check(bare.stepFrame(1) === -1 && bare.t === 0, "stepFrame without a video does nothing");
    await bare.play();
    check(bare.playing === false, "play without a video does nothing");
  });

  await test("clock: stepFrame visits every frame exactly once, forward and back (whole clip)", async () => {
    const { ctx, panels } = await calm();
    const { clock, data } = ctx;
    const video = panels.video.video;
    const w = data.world;
    const n = w.length;
    const times = listen(clock, "time");
    const seeks = listen(clock, "seek");
    // start on frame 1, step back to frame 0, then forward to the last frame and all the way back
    let p = nextFrame(video);
    clock.seek(w[1] + 1);
    let md = await p;
    check(frameOf(w, md.mediaTime).i === 1, "could not start on frame 1");
    const order = [];
    let worst = 0;
    let slowest = 0;
    const t0 = performance.now();
    async function step(direction, expected) {
      const started = performance.now();
      const frame = nextFrame(video, 4000);
      const shown = clock.stepFrame(direction);
      let meta;
      try { meta = await frame; } catch (e) { throw new Error(`step ${order.length}: expected frame ${expected}, ${e.message}`); }
      const { i, error } = frameOf(w, meta.mediaTime);
      worst = Math.max(worst, error);
      slowest = Math.max(slowest, performance.now() - started);
      check(shown === expected, `stepFrame returned ${shown}, expected ${expected}`);
      check(i === expected && error < 1, `step ${order.length}: the picture shows frame ${i} (off by ${error.toFixed(3)} ms), expected ${expected}`);
      check(clock.t === w[expected], `clock.t ${clock.t} is not the time stamp of frame ${expected}`);
      order.push(i);
      if (order.length % 600 === 0) await progress(`frame stepping: ${order.length} of ${2 * n - 1} steps done`);
    }
    await step(-1, 0);
    for (let i = 1; i < n; i++) await step(1, i);
    for (let i = n - 2; i >= 0; i--) await step(-1, i);
    await sleep(100);
    const total = 1 + (n - 1) + (n - 1);
    check(order.length === total, `${order.length} steps`);
    check(times.seen.length === total + 1 && seeks.seen.length === total + 1, `events: ${times.seen.length} time / ${seeks.seen.length} seek for ${total + 1} moves (one each, and no extra when the picture catches up)`);
    // the end stops: stepping beyond changes nothing
    const lastBefore = clock.t;
    clock.stepFrame(-1);
    check(clock.t === lastBefore, "stepping back from frame 0 must stay on frame 0");
    times.stop();
    seeks.stop();
    return `${total} steps, every frame once up and down; worst media-time error ${worst.toFixed(4)} ms; slowest step ${slowest.toFixed(0)} ms; ${((performance.now() - t0) / 1000).toFixed(0)} s`;
  });

  await test("clock: a seek to 0.1 or 0.3 ms before a frame's time stamp leaves the clock on the frame the picture shows", async () => {
    // (every 4th frame from 10 to 66, as a person would look around: the picture of a paused video presents ONE frame per seek, and for these targets that frame arrives while the
    // video still says "seeking"; the clock must not throw it away. Which targets do it depends on the clip's frame times: with the made-up clip and the old clock 6 of these 30 did.)
    const { ctx } = await calm();
    const { clock, data } = ctx;
    const w = data.world;
    const bad = [];
    let seeks = 0;
    for (const before of [0.3, 0.1]) {
      for (let k = 10; k <= 66; k += 4) {
        clock.seek(w[k] - before, "api");
        await sleep(600);                                              // the picture settles
        const shownAt = w.indexOf(ctx.scene.frameMs());
        seeks++;
        if (frameIndexAt(w, clock.t) !== shownAt) bad.push(`${(w[k] - before).toFixed(1)} ms: clock says frame ${frameIndexAt(w, clock.t)}, picture shows frame ${shownAt}`);
      }
    }
    check(!bad.length, `${bad.length} of ${seeks} seeks just before a frame's time stamp left the clock and the picture on different frames: ${bad.slice(0, 3).join("; ")}`);
    return `${seeks} seeks just before a time stamp, clock and picture always on the same frame`;
  });

  await test("clock: the picture after a seek is the frame the clock says (40 random places)", async () => {
    const { ctx, panels } = await calm();
    const { clock, data } = ctx;
    const video = panels.video.video;
    const w = data.world;
    let seed = 20260528;
    const random = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
    let previous = frameIndexAt(w, clock.t);
    let exact = 0;
    let resynced = 0;
    for (let k = 0; k < 40; k++) {
      let t;
      let want;
      do { t = random() * (clock.duration - 100); want = lastAtOrBefore(w, t + FRAME_EPS_MS); } while (Math.abs(want - previous) < 4);
      const timeEvents = listen(clock, "time");
      const frame = nextFrame(video, 8000);
      clock.seek(t);
      const meta = await frame;
      await sleep(40);
      const shown = frameOf(w, meta.mediaTime);
      check(shown.error < 1, `seek ${t.toFixed(1)}: media time ${(meta.mediaTime * 1000).toFixed(2)} is not a recorded frame time`);
      if (shown.i === want) exact++; else resynced++;
      check(frameIndexAt(w, clock.t) === shown.i, `after seeking to ${t.toFixed(1)} the clock says frame ${frameIndexAt(w, clock.t)} but the picture shows frame ${shown.i}`);
      check(timeEvents.seen.length <= 2, `${timeEvents.seen.length} time events for one seek`);
      timeEvents.stop();
      previous = shown.i;
    }
    return `${exact} seeks showed the frame at or before the time, ${resynced} were corrected by the clock afterwards`;
  });

  await test("clock: playing emits at most one time event per presented frame, in order, matching the picture", async () => {
    const { ctx, panels } = await calm();
    const { clock, data } = ctx;
    const video = panels.video.video;
    clock.seek(2000);
    await sleep(300);
    const events = [];
    const frames = [];
    const onTime = (ev) => events.push({ t: ev.detail.t, source: ev.detail.source });
    clock.addEventListener("time", onTime);
    let go = true;
    const onFrame = (now, meta) => { frames.push(meta.mediaTime * 1000); if (go) video.requestVideoFrameCallback(onFrame); };
    video.requestVideoFrameCallback(onFrame);
    const t0 = clock.t;
    const wall0 = performance.now();
    await clock.play();
    check(clock.playing, "not playing");
    await sleep(1500);
    clock.pause();
    const wall = performance.now() - wall0;
    go = false;
    await sleep(250);
    clock.removeEventListener("time", onTime);
    const videoEvents = events.filter((e) => e.source === "video");
    check(videoEvents.length >= 10, `only ${videoEvents.length} time events while playing`);
    check(Math.abs(videoEvents.length - frames.length) <= 1, `${videoEvents.length} time events for ${frames.length} presented frames`);
    for (let i = 1; i < videoEvents.length; i++) check(videoEvents[i].t > videoEvents[i - 1].t, "time went backwards or stood still");
    const known = new Set(frames.map((f) => f.toFixed(2)));
    check(videoEvents.every((e) => known.has(e.t.toFixed(2))), "an event time is not the media time of a presented frame");
    check(videoEvents.every((e) => frameOf(data.world, e.t / 1000).error < 1), "an event time is not a recorded frame time");
    const advanced = clock.t - t0;
    check(advanced > 0.6 * wall && advanced < 1.05 * wall, `clock advanced ${advanced.toFixed(0)} ms in ${wall.toFixed(0)} ms of real time`);
    const stillNow = events.length;
    await sleep(300);
    check(events.length === stillNow, "events kept coming after pause (polling?)");
    check(clock.playing === false, "still playing after pause");
    return `${videoEvents.length} events / ${frames.length} frames in ${(wall / 1000).toFixed(2)} s; clock advanced ${advanced.toFixed(0)} ms`;
  });

  await test("clock: speed 2 runs twice as fast, 0.5 half as fast; play at the end starts again", async () => {
    const { ctx } = await calm();
    const { clock } = ctx;
    const timing = {};
    for (const rate of [2, 0.5]) {
      clock.setRate(rate);
      clock.seek(10000);
      await sleep(300);
      const samples = [];
      const onTime = (ev) => { if (ev.detail.source === "video") samples.push([performance.now(), ev.detail.t]); };
      clock.addEventListener("time", onTime);
      await clock.play();
      await sleep(rate === 2 ? 1500 : 2200);
      clock.pause();
      clock.removeEventListener("time", onTime);
      check(samples.length >= 8, `only ${samples.length} frames at speed ${rate}`);
      const first = samples[0];
      const last = samples[samples.length - 1];
      timing[rate] = (last[1] - first[1]) / (last[0] - first[0]);       // media ms per real ms, between the first and the last presented frame
    }
    check(near(timing[2], 2, 0.25), `speed 2 ran at ${timing[2].toFixed(2)}x`);
    check(near(timing[0.5], 0.5, 0.08), `speed 0.5 ran at ${timing[0.5].toFixed(2)}x`);
    clock.setRate(1);
    clock.seek(clock.duration);
    await sleep(200);
    await clock.play();
    await sleep(300);
    const t = clock.t;
    clock.pause();
    check(t < 3000, `play at the end should start from the beginning, clock reads ${t.toFixed(0)}`);
    return `speed 2: ${timing[2].toFixed(2)}x, speed 0.5: ${timing[0.5].toFixed(2)}x`;
  });

  await test("clock: when something else moves the video while paused, the clock follows the picture (one time event)", async () => {
    const { ctx, panels } = await calm();
    const { clock, data } = ctx;
    const video = panels.video.video;
    const w = data.world;
    clock.seek(5000);
    await sleep(400);
    const want = lastAtOrBefore(w, 20000 + FRAME_EPS_MS);
    const events = listen(clock, "time");
    const frame = nextFrame(video, 8000);
    video.currentTime = 20;                                       // behind the clock's back
    await frame;
    await sleep(120);
    events.stop();
    check(events.seen.length === 1 && events.seen[0].source === "video", `${events.seen.length} time events: ${JSON.stringify(events.seen)}`);
    check(near(clock.t, w[want], 0.01) && frameIndexAt(w, clock.t) === want, `clock ${clock.t} but the picture shows frame ${want} (${w[want]})`);
    check(!clock.playing, "must stay paused");
  });

  await test("clock: playing to the natural end stops cleanly (one pause event, last frame, button says Play)", async () => {
    const { ctx, panels } = await calm();
    const { clock, data } = ctx;
    const w = data.world;
    clock.seek(clock.duration - 600);
    await sleep(400);
    const pauses = listen(clock, "pause");
    const times = listen(clock, "time");
    await clock.play();
    check(clock.playing, "not playing");
    await until(() => !clock.playing, 8000, "playing never stopped at the end of the video");
    await sleep(300);
    pauses.stop();
    times.stop();
    check(pauses.seen.length === 1, `${pauses.seen.length} pause events at the end`);
    check(times.seen.length >= 5 && times.seen.every((e, i) => i === 0 || e.t > times.seen[i - 1].t), `${times.seen.length} time events, in order`);
    check(near(clock.t, w[w.length - 1], 1), `the clock stopped at ${clock.t}, the last frame is at ${w[w.length - 1]}`);
    const button = document.querySelector('[data-act="play"]');
    check(button.getAttribute("aria-label") === "Play" && button.textContent.trim() === "Play", "the play button still says Pause");
    check(panels.video.video.ended || panels.video.video.paused, "the video element should have stopped");
    return `${times.seen.length} frames to the end, stopped at ${ctx.fmt.video(clock.t)}`;
  });

  await test("clock: toggling play/pause fires play and pause events once each", async () => {
    const { ctx } = await calm();
    const { clock } = ctx;
    const seen = [];
    const play = () => seen.push("play");
    const pause = () => seen.push("pause");
    clock.addEventListener("play", play);
    clock.addEventListener("pause", pause);
    clock.seek(1000);
    await clock.toggle();
    await clock.toggle();
    clock.pause();
    clock.removeEventListener("play", play);
    clock.removeEventListener("pause", pause);
    check(seen.join() === "play,pause", `events: ${seen.join()}`);
  });

  await test("clock: a refused play() is reported in plain words, not thrown", async () => {
    const { ctx, panels } = await calm();
    const { clock, bus } = ctx;
    const video = panels.video.video;
    const problems = listen(clock, "problem");
    const original = video.play;
    video.play = () => Promise.reject(Object.assign(new Error("denied"), { name: "NotAllowedError" }));
    try { await clock.play(); } finally { video.play = original; }
    check(clock.playing === false, "must not claim to be playing");
    check(problems.seen.length === 1 && /Click once on the page/.test(problems.seen[0].text), "problem text");
    problems.stop();
    const status = listen(bus, "status");
    clock.dispatchEvent(new CustomEvent("problem", { detail: { text: "Something to know." } }));
    check(status.seen.some((s) => s.level === "warn" && s.text === "Something to know."), "problem must reach the status area");
    status.stop();
  });
}

// ---------------------------------------------------------------- 4. view

async function viewTests() {
  await test("view: set clamps, keeps at least 1 s, slides at the edges, ignores nonsense", async () => {
    const clock = new Clock(60000);
    const view = new View(clock);
    const events = listen(view, "view");
    check(view.t0 === 0 && view.t1 === 60000 && view.follow === true, "initial window is the whole recording");
    check(view.set(10000, 20000) && view.t0 === 10000 && view.t1 === 20000, "plain set");
    check(events.seen.length === 1 && events.seen[0].t0 === 10000 && events.seen[0].t1 === 20000, "view event detail");
    check(view.set(10000, 20000) === false && events.seen.length === 1, "no event when nothing changed");
    view.set(-5000, 2000);
    check(view.t0 === 0 && view.t1 === 7000, `slides to the left edge: ${view.t0}..${view.t1}`);
    view.set(58000, 70000);
    check(view.t1 === 60000 && view.t1 - view.t0 === 12000, `slides to the right edge: ${view.t0}..${view.t1}`);
    view.set(30000, 30400);
    check(view.t1 - view.t0 === 1000 && near((view.t0 + view.t1) / 2, 30200, 1e-9), "minimum span of 1 s around the middle");
    view.set(40000, 30000);
    check(view.t0 === 30000 && view.t1 === 40000, "swapped arguments");
    view.set(-1e9, 1e9);
    check(view.t0 === 0 && view.t1 === 60000, "cannot be wider than the recording");
    const before = [view.t0, view.t1].join();
    check(view.set(NaN, 5) === false && view.set(1, Infinity) === false && [view.t0, view.t1].join() === before, "nonsense ignored");
    view.destroy();
    return "ok";
  });

  await test("view: follow moves the window when the playhead leaves it", async () => {
    const clock = new Clock(100000);
    const view = new View(clock);
    view.set(10000, 20000);
    clock.seek(15000);
    check(view.t0 === 10000, "inside: no move");
    clock.seek(25000);
    check(near(view.t0, 24000, 1e-9) && near(view.t1, 34000, 1e-9), `forward: ${view.t0}..${view.t1}`);
    clock.seek(5000);
    check(view.t0 === 0 && view.t1 === 10000, `backward, at the edge: ${view.t0}..${view.t1}`);
    view.follow = false;
    view.set(40000, 50000);
    clock.seek(90000);
    check(view.t0 === 40000, "follow off: no move");
    view.follow = true;
    view.set(0, 100000);
    clock.seek(50000);
    check(view.t0 === 0 && view.t1 === 100000, "whole recording: nothing to follow");
    view.destroy();
    clock.seek(1);
  });
}

// ---------------------------------------------------------------- 5. gaze overlay

function canvasBlank(canvas) {
  const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
  for (let i = 3; i < data.length; i += 4) if (data[i] !== 0) return false;
  return true;
}
function alphaAt(canvas, x, y) {
  const px = Math.round(x);
  const py = Math.round(y);
  if (px < 0 || py < 0 || px >= canvas.width || py >= canvas.height) throw new Error(`pixel ${px},${py} lies outside the ${canvas.width}x${canvas.height} overlay`);
  return canvas.getContext("2d").getImageData(px, py, 1, 1).data[3];
}

/** Up to `count` video frames, at least `spacing` frames apart, for which `wanted(expectation)` is true. */
function pickFrames(ctx, wanted, count, spacing, from = 100) {
  const picked = [];
  for (let frame = from; frame < ctx.data.world.length && picked.length < count; frame++) {
    if (picked.length && frame - picked[picked.length - 1].frame < spacing) continue;
    const e = expectation(ctx, frame);
    if (wanted(e)) picked.push({ frame, e });
  }
  return picked;
}

/** Everything a test needs to know about the overlay at the video frame `frame`, computed from the typed arrays with the test's own code. */
function expectation(ctx, frame) {
  const { data, session } = ctx;
  const tf = data.world[frame];
  const j = nearestSorted(data.gaze.t_ms, tf);
  const x = data.gaze.x[j];
  const y = data.gaze.y[j];
  const fix = data.lanes.fixations;
  let inFix = false;
  for (let k = 0; k < fix.t0_ms.length; k++) if (fix.t0_ms[k] <= tf && tf <= fix.t1_ms[k]) { inFix = true; break; }
  return { tf, j, x, y, worn: data.gaze.worn[j], inFix, fx: x / session.gaze.width_px, fy: y / session.gaze.height_px };
}

async function overlayTests() {
  await test("overlay: the canvas lies exactly over the picture (also after the side panel is hidden)", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const video = panels.video.video;
    const canvas = panels.video.canvas;
    const compare = (label) => {
      const vr = video.getBoundingClientRect();
      const s = Math.min(vr.width / video.videoWidth, vr.height / video.videoHeight);
      const w = video.videoWidth * s;
      const h = video.videoHeight * s;
      const left = vr.left + (vr.width - w) / 2;
      const top = vr.top + (vr.height - h) / 2;
      const cr = canvas.getBoundingClientRect();
      check(near(cr.left, left, 1) && near(cr.top, top, 1) && near(cr.width, w, 1) && near(cr.height, h, 1),
        `${label}: canvas ${cr.left.toFixed(1)},${cr.top.toFixed(1)} ${cr.width.toFixed(1)}x${cr.height.toFixed(1)} but the picture is ${left.toFixed(1)},${top.toFixed(1)} ${w.toFixed(1)}x${h.toFixed(1)}`);
      check(near(canvas.width / cr.width, window.devicePixelRatio, 0.02), `${label}: backing store ${canvas.width} px for ${cr.width} css px`);
      return cr.width;
    };
    check(video.videoWidth === ctx.session.video.width && video.videoHeight === ctx.session.video.height, "the browser sees another video size than the session says");
    check(document.querySelector(".video-msg").hidden, "the 'Loading the video' note must be gone once the video has data");
    const before = compare("normal");
    panels.sidebar.setCollapsed(true);
    await sleep(120);
    compare("side panel hidden");
    panels.sidebar.setCollapsed(false);
    await sleep(120);
    compare("side panel shown again");
    const panel = document.querySelector("#panel-video");
    const lower = Math.round(panel.getBoundingClientRect().height * 0.7);
    panel.style.alignSelf = "start";
    panel.style.height = `${lower}px`;                              // make the picture smaller: the overlay must follow
    await sleep(150);
    let smaller;
    try {
      smaller = compare("panel made lower");
      check(smaller < before - 20, `the picture should have become smaller (${before.toFixed(0)} -> ${smaller.toFixed(0)} px)`);
    } finally {
      panel.style.alignSelf = "";
      panel.style.height = "";
    }
    await sleep(150);
    compare("panel restored");
    const r = pictureRect(400, 300, 1600, 1200);
    check(r.x === 0 && r.y === 0 && r.w === 400 && r.h === 300, "pictureRect same shape");
    const wide = pictureRect(800, 300, 1600, 1200);
    check(near(wide.x, 200, 1e-9) && wide.w === 400 && pictureRect(0, 300, 1600, 1200) === null, "pictureRect bars and unknown sizes");
    return `picture width ${before.toFixed(0)} px, ${smaller.toFixed(0)} px in a lower panel; the canvas followed every change`;
  });

  await test("overlay: a dot is painted at the gaze position of the frame's nearest sample (pixel check)", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const { clock, data } = ctx;
    const canvas = panels.video.canvas;
    panels.video.setTrail(false);
    const k = canvas.width / canvas.getBoundingClientRect().width;
    let checked = 0;
    for (const { frame, e } of pickFrames(ctx, (x) => x.worn === 1 && !x.inFix, 8, 150)) {
      await seekAndShow(app, data.world[frame] + 0.3);
      const cx = e.fx * canvas.width;
      const cy = e.fy * canvas.height;
      check(alphaAt(canvas, cx, cy) > 0, `frame ${frame}: nothing painted at the gaze position ${cx.toFixed(1)},${cy.toFixed(1)}`);
      check(alphaAt(canvas, cx + 5 * k, cy) > 0, `frame ${frame}: the dot is not filled`);
      check(alphaAt(canvas, cx + (GAZE_STYLE.ringRadius + 1) * k, cy) === 0, `frame ${frame}: a ring was painted around a moving eye`);
      check(panels.video.state().mode === "dot" && panels.video.state().i === e.j, `frame ${frame}: state ${JSON.stringify(panels.video.state())}`);
      checked++;
    }
    check(checked >= 5, `only ${checked} suitable frames`);
    return `${checked} frames checked`;
  });

  await test("overlay: during a fixation the circle is a ring with a small centre dot", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const { clock, data } = ctx;
    const canvas = panels.video.canvas;
    panels.video.setTrail(false);
    const k = canvas.width / canvas.getBoundingClientRect().width;
    let checked = 0;
    for (const { frame, e } of pickFrames(ctx, (x) => x.worn === 1 && x.inFix, 6, 300)) {
      await seekAndShow(app, data.world[frame] + 0.3);
      const cx = e.fx * canvas.width;
      const cy = e.fy * canvas.height;
      check(alphaAt(canvas, cx, cy) > 0, `frame ${frame}: no centre dot`);
      check(alphaAt(canvas, cx + GAZE_STYLE.ringRadius * k, cy) > 0, `frame ${frame}: no ring at radius ${GAZE_STYLE.ringRadius}`);
      check(alphaAt(canvas, cx, cy - GAZE_STYLE.ringRadius * k) > 0, `frame ${frame}: ring not round`);
      check(alphaAt(canvas, cx + 9 * k, cy) === 0, `frame ${frame}: the ring is filled, it should be hollow`);
      check(panels.video.state().mode === "ring", `frame ${frame}: state ${panels.video.state().mode}`);
      checked++;
    }
    check(checked >= 4, `only ${checked} fixation frames`);
    return `${checked} frames checked`;
  });

  await test("overlay: nothing is drawn before the first gaze sample (hint instead), the canvas stays blank", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const { clock, session } = ctx;
    for (const t of [0, 500, session.gaze.first_ms - 80]) {
      await seekAndShow(app, t);
      check(canvasBlank(panels.video.canvas), `canvas not blank at ${t} ms`);
      check(!panels.video.hint.hidden && panels.video.hint.textContent === "No gaze yet", `hint at ${t} ms: "${panels.video.hint.textContent}"`);
      check(panels.video.state().reason === "before", `reason ${panels.video.state().reason}`);
    }
    await seekAndShow(app, session.gaze.first_ms + 400);
    check(panels.video.hint.hidden, "the hint should disappear once gaze starts");
  });

  await test("overlay: hidden when the eye tracker is not worn, when the sample is NaN, after the last sample, and in a data gap", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const { clock, data, session } = ctx;
    const canvas = panels.video.canvas;
    // not worn: the mock has windows of worn = 0 (find one in the data instead of assuming)
    const off = data.gaze.worn.indexOf(0);
    check(off > 0, "the mock has no 'not worn' stretch");
    let frame = lastAtOrBefore(data.world, data.gaze.t_ms[off] + 300);
    check(data.gaze.worn[nearestSorted(data.gaze.t_ms, data.world[frame])] === 0, "test setup: this frame should be in the not-worn stretch");
    await seekAndShow(app, data.world[frame] + 0.3);
    check(canvasBlank(canvas), "not worn: canvas not blank (the trail of the worn samples before must not show either)");
    check(panels.video.hint.textContent === "Eye tracker not worn" && panels.video.state().reason === "notworn", `not worn: ${panels.video.hint.textContent}`);
    // NaN: damage one sample (restored afterwards)
    frame = 700;
    const e = expectation(ctx, frame);
    check(e.worn === 1, "test setup: worn sample expected");
    const savedX = data.gaze.x[e.j];
    data.gaze.x[e.j] = NaN;
    try {
      await seekAndShow(app, data.world[frame] + 0.3);
      check(canvasBlank(canvas), "NaN: canvas not blank");
      check(panels.video.state().reason === "lost" && /lost/.test(panels.video.hint.textContent), `NaN: ${panels.video.hint.textContent}`);
    } finally { data.gaze.x[e.j] = savedX; }
    await seekAndShow(app, data.world[frame] + 0.3);
    panels.video.resize();                                         // the same picture is still showing: a redraw shows the restored data
    check(!canvasBlank(canvas), "restored sample should draw again");
    // after the last sample
    const savedLast = session.gaze.last_ms;
    session.gaze.last_ms = 40000;
    try {
      await seekAndShow(app, 50000);
      check(canvasBlank(canvas) && panels.video.state().reason === "after", `after: ${panels.video.state().reason}`);
    } finally { session.gaze.last_ms = savedLast; }
    // a hole in the data: the nearest sample is further away than MAX_GAP_MS
    const g = data.gaze;
    const mid = lastAtOrBefore(g.t_ms, 30000);
    const saved = g.t_ms.slice(mid - 40, mid + 40);
    for (let i = mid - 40; i < mid + 40; i++) g.t_ms[i] = g.t_ms[mid - 41] + (i - mid + 40) * 0.001;   // squeeze 80 samples into 0.08 ms: a gap of ~400 ms follows
    try {
      const probe = g.t_ms[mid - 41] + 250;
      const state = gazeStateAt(g, session.gaze, probe, null);
      check(state.mode === "hidden" && state.reason === "gap", `gap: ${JSON.stringify(state)}`);
    } finally { saved.forEach((v, i) => { g.t_ms[mid - 40 + i] = v; }); }
    return `no-gap limit is ${MAX_GAP_MS} ms`;
  });

  await test("overlay: gazeStateAt on hand-made arrays (edges, worn 0, NaN, gap, fixation)", () => {
    const gaze = { t_ms: Float64Array.of(1000, 1005, 1010, 1015, 1020, 2000), x: Float32Array.of(10, 20, NaN, 40, 50, 60), y: Float32Array.of(1, 2, 3, 4, NaN, 6), worn: Uint8Array.of(1, 1, 1, 0, 1, 1) };
    const meta = { first_ms: 1000, last_ms: 2000, width_px: 100, height_px: 100 };
    const fix = { t0_ms: Float64Array.of(1004, 1100), t1_ms: Float64Array.of(1007, 1200) };
    const at = (t, f = null) => gazeStateAt(gaze, meta, t, f);
    check(at(999).reason === "before" && at(2001).reason === "after", "outside the recording of gaze");
    check(at(1000).mode === "dot" && at(1000).i === 0, "first sample");
    check(at(1004, fix).mode === "ring" && at(1004, fix).i === 1, "nearest sample 1004 -> index 1, in a fixation");
    check(at(1008, fix).reason === "lost" && at(1008, fix).i === 2, "1008 is nearest to the sample at 1010 (NaN)");
    check(at(1010).reason === "lost", "NaN x");
    check(at(1015).reason === "notworn", "worn 0 wins over a valid position");
    check(at(1020).reason === "lost", "NaN y");
    check(at(1500).reason === "gap" && at(1500).mode === "hidden", "a hole in the data");
    check(at(2000).mode === "dot" && at(2000).x === 60, "last sample");
    check(gazeStateAt({ t_ms: new Float64Array(0), x: new Float32Array(0), y: new Float32Array(0), worn: new Uint8Array(0) }, meta, 1500, null).reason === "none", "no gaze at all");
    check(nearestIndex(Float64Array.of(0, 10, 20), 14) === 1 && nearestIndex(Float64Array.of(0, 10, 20), 16) === 2 && nearestIndex(Float64Array.of(5), -3) === 0, "nearestIndex");
  });

  await test("overlay: the trail shows the last 0.4 s (and can be switched off); the gaze toggle blanks everything", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const { clock, data, session } = ctx;
    const canvas = panels.video.canvas;
    // a frame where the eye moved a long way within 300 ms, so that the old position is far from the dot
    let chosen = null;
    for (let frame = 150; frame < data.world.length - 5 && !chosen; frame += 7) {
      const e = expectation(ctx, frame);
      if (e.worn !== 1) continue;
      const old = nearestSorted(data.gaze.t_ms, e.tf - 300);
      const between = data.gaze.worn.slice(old, e.j + 1).every((v) => v === 1);
      const dx = (data.gaze.x[old] - e.x) / session.gaze.width_px * canvas.width;
      const dy = (data.gaze.y[old] - e.y) / session.gaze.height_px * canvas.height;
      if (between && Math.hypot(dx, dy) > 32) chosen = { frame, e, old };
    }
    check(chosen, "no frame with enough eye movement in the mock data");
    const { frame, old } = chosen;
    const ox = data.gaze.x[old] / session.gaze.width_px * canvas.width;
    const oy = data.gaze.y[old] / session.gaze.height_px * canvas.height;
    panels.video.setTrail(true);
    await seekAndShow(app, data.world[frame] + 0.3);
    check(alphaAt(canvas, ox, oy) > 0, "trail on: nothing at the position 300 ms ago");
    const tooOld = nearestSorted(data.gaze.t_ms, chosen.e.tf - 700);
    const tx = data.gaze.x[tooOld] / session.gaze.width_px * canvas.width;
    const ty = data.gaze.y[tooOld] / session.gaze.height_px * canvas.height;
    const farFromOthers = Math.hypot(tx - ox, ty - oy) > 30 && Math.hypot(tx - chosen.e.fx * canvas.width, ty - chosen.e.fy * canvas.height) > 30;
    if (farFromOthers) check(alphaAt(canvas, tx, ty) === 0, "trail on: the position 700 ms ago is painted (trail too long)");
    panels.video.setTrail(false);
    check(alphaAt(canvas, ox, oy) === 0, "trail off: the old position is still painted");
    check(alphaAt(canvas, chosen.e.fx * canvas.width, chosen.e.fy * canvas.height) > 0, "trail off: the dot must remain");
    check(panels.video.hint.hidden, "no hint while the dot is drawn");
    panels.video.setGaze(false);
    check(canvasBlank(canvas) && panels.video.hint.hidden, "gaze off: canvas must be blank and the hint hidden");
    check(document.querySelector('[data-tool="trail"]').disabled, "the trail button is disabled while gaze is off");
    panels.video.setGaze(true);
    check(!canvasBlank(canvas), "gaze on again");
    // the buttons
    const gazeButton = document.querySelector('[data-tool="gaze"]');
    gazeButton.click();
    check(gazeButton.getAttribute("aria-pressed") === "false" && canvasBlank(canvas), "button switches gaze off");
    gazeButton.click();
    check(gazeButton.getAttribute("aria-pressed") === "true" && !canvasBlank(canvas), "button switches gaze on");
    check(api.prefs.get("gaze") === true, "the choice is remembered");
    return "trail 300 ms old visible, 700 ms old not";
  });

  await test("overlay: a click on the picture plays and pauses", async () => {
    const { ctx } = await calm();
    const stage = document.querySelector(".video-stage");
    ctx.clock.seek(3000);
    stage.click();
    await sleep(200);
    check(ctx.clock.playing, "click should start playing");
    stage.click();
    await sleep(100);
    check(!ctx.clock.playing, "second click should pause");
  });
}

// ---------------------------------------------------------------- 6. transport

const MS = (iso) => BigInt(Date.parse(iso)) * 1000000n;      // an instant as nanoseconds, computed at run time
const fakeSession = (iso, tz = "Europe/Vienna") => ({ tz, t0_ns: String(MS(iso)) });

async function transportTests() {
  await test("format: video time as mm:ss.mmm (hours only when needed, never 60.000)", () => {
    const f = makeFmt(fakeSession("2026-05-28T20:26:40Z"));   // synthetic-ok
    check(f.video(333120) === "05:33.120" && f.video(0) === "00:00.000" && f.video(59999.9996) === "00:59.999", "plain values");
    check(f.video(3723456) === "1:02:03.456" && f.video(3600000) === "1:00:00.000", "hours");
    check(f.video(NaN) === "--:--.---" && f.video(-5) === "00:00.000" && f.video(Infinity) === "--:--.---", "odd values");
  });

  await test("format: local time across the autumn clock change (the 02:xx hour happens twice)", () => {
    const f = makeFmt(fakeSession("2026-10-24T23:50:00Z"));   // synthetic-ok: made-up recording start, 01:50 CEST on the 25th
    const row = (min, ms = 0) => { const t = min * 60000 + ms; return `${f.localMs(t)} ${f.zone(t)} ${f.date(t)}`; };
    check(row(0) === "01:50:00.000 CEST 25 Oct 2026", row(0));
    check(row(10) === "02:00:00.000 CEST 25 Oct 2026", row(10));
    check(row(40) === "02:30:00.000 CEST 25 Oct 2026", row(40));
    check(row(69, 59999) === "02:59:59.999 CEST 25 Oct 2026", row(69, 59999));
    check(row(70) === "02:00:00.000 CET 25 Oct 2026", `${row(70)} (the clock went back one hour)`);
    check(row(100) === "02:30:00.000 CET 25 Oct 2026", row(100));
    check(row(130) === "03:00:00.000 CET 25 Oct 2026", row(130));
    check(f.local(40 * 60000) === f.local(100 * 60000) && f.zone(40 * 60000) !== f.zone(100 * 60000), "the same clock text twice, told apart by the zone");
    for (let t = 0; t < 7200000; t += 1000) {
      check(/^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$/.test(f.local(t)), `bad clock text ${f.local(t)} at ${t}`);
    }
  });

  await test("format: midnight (never 24:00) and the spring clock change (02:xx never happens)", () => {
    const m = makeFmt(fakeSession("2026-10-24T21:50:00Z"));   // synthetic-ok: 23:50 CEST on the 24th
    check(`${m.local(0)} ${m.date(0)}` === "23:50:00 24 Oct 2026", `${m.local(0)} ${m.date(0)}`);
    check(`${m.local(599999)} ${m.date(599999)}` === "23:59:59 24 Oct 2026", `${m.local(599999)} ${m.date(599999)}`);
    check(`${m.localMs(600000)} ${m.date(600000)}` === "00:00:00.000 25 Oct 2026", `${m.localMs(600000)} ${m.date(600000)}`);
    const s = makeFmt(fakeSession("2026-03-29T00:50:00Z"));   // synthetic-ok: 01:50 CET before the spring change
    check(`${s.local(599999)} ${s.zone(599999)}` === "01:59:59 CET", `${s.local(599999)} ${s.zone(599999)}`);
    check(`${s.local(600000)} ${s.zone(600000)} ${s.date(600000)}` === "03:00:00 CEST 29 Mar 2026", `${s.local(600000)} ${s.zone(600000)}`);
  });

  await test("format: sub-millisecond start is floored once; other zones; an unknown zone falls back to UTC", () => {
    const base = Date.parse("2026-05-28T12:00:00Z");           // synthetic-ok
    const f = makeFmt({ tz: "Europe/Vienna", t0_ns: String(BigInt(base) * 1000000n + 999999n) });
    check(f.localMs(0) === "14:00:00.000" && f.localMs(0.001) === "14:00:00.001" && f.localMs(998.5) === "14:00:00.999" && f.localMs(999.0011) === "14:00:01.000", `${f.localMs(0)} ${f.localMs(0.001)} ${f.localMs(998.5)} ${f.localMs(999.0011)}`);
    check(f.localMs(NaN) === "--:--:--.---" && f.local(Infinity) === "--:--:--" && f.date(NaN) === "-" && f.zone(NaN) === "", "nonsense in, placeholders out");
    const u = makeFmt({ tz: "UTC", t0_ns: String(BigInt(base) * 1000000n) });
    check(u.local(0) === "12:00:00" && u.zone(0) === "UTC", `${u.local(0)} ${u.zone(0)}`);
    const bad = makeFmt({ tz: "Mars/Olympus", t0_ns: String(BigInt(base) * 1000000n) });
    check(bad.tz === "UTC" && bad.local(0) === "12:00:00", "unknown zone");
    check(makeFmt({ t0_ns: String(BigInt(base) * 1000000n) }).tz === "Europe/Vienna", "default zone");
  });

  await test("transport: readouts follow the clock; the walk is shaded; the scrub bar reports its value", async () => {
    const { ctx } = await calm();
    const { clock, session, fmt } = ctx;
    clock.seek(41234);
    const text = (sel) => document.querySelector(sel).textContent;
    check(text(".tp-video") === fmt.video(clock.t), `video time ${text(".tp-video")}`);
    check(text(".tp-local") === `${fmt.local(clock.t)} ${fmt.zone(clock.t)}` && text(".tp-date") === fmt.date(clock.t), `clock ${text(".tp-local")} / ${text(".tp-date")}`);
    check(text(".tp-total") === `of ${fmt.video(session.duration_ms)}`, "total");
    const expectedFrame = lastAtOrBefore(ctx.data.world, clock.t + 0.5) + 1;
    check(text(".tp-frame") === String(expectedFrame), `frame ${text(".tp-frame")} vs ${expectedFrame}`);
    const scrub = document.querySelector(".scrub");
    check(scrub.getAttribute("role") === "slider" && scrub.tabIndex === 0 && scrub.getAttribute("aria-valuenow") === "41234" && /00:41\.234/.test(scrub.getAttribute("aria-valuetext")), "slider attributes");
    check(scrub.getAttribute("aria-valuemax") === String(Math.round(session.duration_ms)), "aria-valuemax");
    const rail = scrub.getBoundingClientRect();
    const walk = document.querySelector(".scrub-walk").getBoundingClientRect();
    check(near(walk.left - rail.left, rail.width * session.walk.start_ms / session.duration_ms, 2) && near(walk.width, rail.width * (session.walk.end_ms - session.walk.start_ms) / session.duration_ms, 3), "walk shading position");
    const thumb = document.querySelector(".scrub-thumb").getBoundingClientRect();
    check(near(thumb.left + thumb.width / 2 - rail.left, rail.width * clock.t / session.duration_ms, 2), "thumb position");
    return `${text(".tp-video")} / ${text(".tp-local")}, ${text(".tp-date")}`;
  });

  await test("transport (U1): the walk band and its tooltip follow session.walk after 'data:reloaded' (moved in place, cut at the recording, hidden when there is no walk)", async () => {
    const { ctx } = await calm();
    const { session, bus, fmt } = ctx;
    const D = session.duration_ms;
    const band = document.querySelector(".scrub-walk");
    const shown = () => ({ w0: Number(band.style.getPropertyValue("--w0")), w1: Number(band.style.getPropertyValue("--w1")), hidden: band.hidden, title: band.title });
    const rail = () => document.querySelector(".scrub").getBoundingClientRect();
    const original = session.walk;
    const keep = { ...original };
    const reload = () => bus.dispatchEvent(new CustomEvent("data:reloaded", { detail: { tracks: true, route: true } }));
    try {
      check(!shown().hidden && near(shown().w0, keep.start_ms / D, 1e-9), "the band is there at the start");
      // moved IN PLACE, as the Alignment tab does it after a shift of the phone GPS
      original.start_ms = 20000; original.end_ms = 70000;
      reload();
      let s = shown();
      check(!s.hidden && near(s.w0, 20000 / D, 1e-9) && near(s.w1, 70000 / D, 1e-9), `after a shift: ${JSON.stringify(s)}`);
      check(s.title.includes(fmt.video(20000)) && s.title.includes(fmt.video(70000)) && !s.title.includes(fmt.video(keep.start_ms)), `the tooltip says the new times: ${s.title}`);
      const box = band.getBoundingClientRect();
      check(near(box.left - rail().left, rail().width * 20000 / D, 2) && near(box.width, rail().width * 50000 / D, 3), "the band is drawn at the new place");
      // partly outside the recording: cut at the ends, and said so
      original.start_ms = -5000; original.end_ms = 30000;
      reload();
      s = shown();
      check(!s.hidden && s.w0 === 0 && near(s.w1, 30000 / D, 1e-9) && /starts before the recording/.test(s.title) && s.title.includes(fmt.video(0)), `a walk that starts before the recording: ${JSON.stringify(s)}`);
      original.start_ms = 60000; original.end_ms = D + 20000;
      reload();
      s = shown();
      check(!s.hidden && near(s.w0, 60000 / D, 1e-9) && s.w1 === 1 && /after the recording ends/.test(s.title), `a walk that ends after the recording: ${JSON.stringify(s)}`);
      // wholly outside the recording (a shift of an hour): nothing to draw, not a sliver at the edge
      original.start_ms = D + 3600000; original.end_ms = D + 3660000;
      reload();
      check(shown().hidden, "a walk wholly outside the recording is not drawn");
      original.start_ms = -7200000; original.end_ms = -7000000;
      reload();
      check(shown().hidden, "nor one wholly before it");
      // no walk at all, then a walk again
      session.walk = null;
      reload();
      check(shown().hidden, "no walk: the band is hidden");
      original.start_ms = keep.start_ms; original.end_ms = keep.end_ms;
      session.walk = original;
      reload();
      s = shown();
      check(!s.hidden && near(s.w0, keep.start_ms / D, 1e-9) && near(s.w1, keep.end_ms / D, 1e-9), `the walk is back: ${JSON.stringify(s)}`);
    } finally {
      original.start_ms = keep.start_ms; original.end_ms = keep.end_ms;
      session.walk = original;
      reload();
    }
  });

  await test("transport: scrub bar click and drag seek (pointer events), keys work on the focused bar", async () => {
    const { ctx } = await calm();
    const { clock, session } = ctx;
    const scrub = document.querySelector(".scrub");
    const r = scrub.getBoundingClientRect();
    const at = (p) => r.left + r.width * p;
    const fire = (type, p) => scrub.dispatchEvent(new PointerEvent(type, { clientX: at(p), clientY: r.top + 10, button: 0, pointerId: 41, bubbles: true }));
    fire("pointerdown", 0.25);
    check(near(clock.t, 0.25 * session.duration_ms, session.duration_ms / r.width * 1.5), `click seeks to ${clock.t}`);
    fire("pointermove", 0.5);
    fire("pointermove", 0.75);
    await sleep(80);
    check(near(clock.t, 0.75 * session.duration_ms, session.duration_ms / r.width * 1.5), `drag seeks to ${clock.t}`);
    fire("pointerup", 0.75);
    const stop = clock.t;
    fire("pointermove", 0.1);
    await sleep(60);
    check(clock.t === stop, "moving without a button must not seek");
    check(document.activeElement === scrub, "the bar takes the focus when clicked");
    const before = clock.t;
    keydown("ArrowRight", {}, scrub);
    check(clock.t > before, "ArrowRight on the focused bar steps a frame");
    const tip = document.querySelector(".scrub-tip");
    fire("pointermove", 0.3);
    check(!tip.hidden && /^\d\d:\d\d\.\d{3}/.test(tip.textContent), `hover tip: "${tip.textContent}"`);
    scrub.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false }));
    check(tip.hidden, "tip hides");
  });

  await test("transport: every button does what its label says", async () => {
    const { ctx } = await calm();
    const { clock, data } = ctx;
    const click = (act) => document.querySelector(`[data-act="${act}"]`).click();
    clock.seek(30000);
    const frame = () => frameIndexAt(data.world, clock.t);
    const f0 = frame();
    click("next");
    check(frame() === f0 + 1, "next frame");
    click("prev");
    click("prev");
    check(frame() === f0 - 1, "previous frame");
    const t = clock.t;
    click("fwd1s");
    check(near(clock.t, t + 1000, 1e-6), "+1 s");
    click("back1s");
    click("back1s");
    check(near(clock.t, t - 1000, 1e-6), "-1 s");
    click("end");
    check(clock.t === clock.duration, "end");
    click("start");
    check(clock.t === 0, "start");
    const playButton = document.querySelector('[data-act="play"]');
    click("play");
    await sleep(120);
    check(clock.playing && playButton.getAttribute("aria-label") === "Pause" && playButton.textContent.trim() === "Pause", "play button shows Pause");
    click("play");
    check(!clock.playing && playButton.getAttribute("aria-label") === "Play" && playButton.textContent.trim() === "Play", "play button shows Play");
    const rates = [...document.querySelectorAll("button[data-rate]")];
    check(rates.map((b) => Number(b.dataset.rate)).join() === RATES.join(), "one button per speed");
    rates.find((b) => b.dataset.rate === "0.25").click();
    check(clock.rate === 0.25 && rates.map((b) => b.getAttribute("aria-pressed")).join() === "true,false,false,false", "speed button sets the rate and shows it");
    clock.setRate(2);
    check(rates.map((b) => b.getAttribute("aria-pressed")).join() === "false,false,false,true", "speed buttons follow the clock");
    clock.setRate(1);
    check(document.querySelector('[data-act="start"]').getAttribute("aria-label").length > 5, "buttons carry names for screen readers");
  });
}

// ---------------------------------------------------------------- 7. keyboard

async function keyboardTests() {
  await test("keyboard: space, arrows, shift+arrows, up/down, home/end, g (dispatched events)", async () => {
    const { ctx, panels } = await calm();
    const { clock, data, bus } = ctx;
    const frame = () => frameIndexAt(data.world, clock.t);
    clock.seek(20000);
    const f0 = frame();
    let ev = keydown("ArrowRight");
    check(frame() === f0 + 1 && ev.defaultPrevented, "ArrowRight = one frame forward");
    keydown("ArrowLeft");
    keydown("ArrowLeft");
    check(frame() === f0 - 1, "ArrowLeft = one frame back");
    const t = clock.t;
    keydown("ArrowRight", { shiftKey: true });
    check(near(clock.t, t + 1000, 1e-6), "Shift+ArrowRight = +1 s");
    keydown("ArrowLeft", { shiftKey: true });
    keydown("ArrowLeft", { shiftKey: true });
    check(near(clock.t, t - 1000, 1e-6), "Shift+ArrowLeft = -1 s");
    keydown("ArrowUp");
    check(clock.rate === 2, "ArrowUp = faster");
    keydown("ArrowUp");
    check(clock.rate === 2, "no faster than the fastest");
    keydown("ArrowDown"); keydown("ArrowDown"); keydown("ArrowDown"); keydown("ArrowDown");
    check(clock.rate === 0.25, `ArrowDown x4 -> ${clock.rate}`);
    clock.setRate(1);
    keydown("End");
    check(clock.t === clock.duration, "End");
    keydown("Home");
    check(clock.t === 0, "Home");
    ev = keydown(" ");
    await sleep(150);
    check(clock.playing && ev.defaultPrevented, "Space starts playing (and does not scroll the page)");
    keydown(" ");
    check(!clock.playing, "Space pauses");
    keydown(" ", { repeat: true });
    check(!clock.playing, "a held-down Space must not flip it back and forth");
    check(panels.video.state().reason !== "off", "gaze on at the start");
    keydown("g");
    check(panels.video.state().reason === "off" && document.querySelector('[data-tool="gaze"]').getAttribute("aria-pressed") === "false", "g switches gaze off");
    keydown("G");
    check(document.querySelector('[data-tool="gaze"]').getAttribute("aria-pressed") === "true", "G switches it on");
    return "all keys handled";
  });

  await test("keyboard: A and a announce 'annotation:add' with the playhead time on the bus (unless a panel already took the key)", async () => {
    await closeShared();
    const quiet = () => ({ resize() {}, destroy() {} });
    const app = await start({ search: "", panels: { tracks: quiet, lanes: quiet, map: quiet } });     // no panel of its own that listens to keys
    const added = listen(app.ctx.bus, "annotation:add");
    app.ctx.clock.seek(33333);
    check(keydown("A", { shiftKey: true }).defaultPrevented && keydown("a").defaultPrevented, "the keys are taken");
    check(added.seen.length === 2 && added.seen.every((d) => d.t_ms === 33333), `annotation:add events: ${JSON.stringify(added.seen)}`);
    keydown("A", { repeat: true });
    check(added.seen.length === 2, "a held-down A must not add more");
    const taken = new Event("keydown", { cancelable: true, bubbles: true });
    Object.defineProperty(taken, "key", { value: "a" });
    document.addEventListener("keydown", (e) => { if (e.key === "a") e.preventDefault(); }, { once: true, capture: true });
    document.body.dispatchEvent(taken);
    check(added.seen.length === 2, "when another part has already taken the key, the shell must not announce it a second time");
    added.stop();
    app.destroy();
  });

  await test("keyboard: a mouse press on a button, link or check box takes no focus (Space keeps playing and pausing); text fields are not touched", async () => {
    await calm();
    const refused = (el) => {
      const ev = new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 });
      el.dispatchEvent(ev);
      return ev.defaultPrevented;
    };
    for (const sel of ['[data-act="next"]', '[data-act="play"]', '[data-rate="2"]', '[data-tool="gaze"]', ".sb-toggle", ".sb-hot", ".sb-track", ".sb-track input"]) {
      check(refused(document.querySelector(sel)), `${sel}: a mouse press must not leave the focus there`);
    }
    const text = Object.assign(document.createElement("input"), { type: "text" });
    document.body.append(text);
    try { check(!refused(text), "a text field must keep its normal mouse behaviour"); } finally { text.remove(); }
    check(!refused(document.querySelector(".scrub")), "the scrub bar takes the focus (it is not a control that reacts to Space)");
    const right = new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 2 });
    document.querySelector('[data-act="next"]').dispatchEvent(right);
    check(!right.defaultPrevented, "other mouse buttons are left alone");
  });

  await test("keyboard: a check box or list changed with the mouse gives up the focus; changed with the keyboard it keeps it", async () => {
    await calm();
    const box = Object.assign(document.createElement("input"), { type: "checkbox" });
    const list = document.createElement("select");
    list.innerHTML = "<option>a</option><option>b</option>";
    const text = Object.assign(document.createElement("input"), { type: "text" });
    document.body.append(box, list, text);
    try {
      for (const el of [box, list]) {
        el.focus();
        document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, pointerId: 5 }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        check(document.activeElement !== el, `a ${el.tagName.toLowerCase()} changed with the mouse must not keep the focus`);
        el.focus();
        keydown("ArrowDown", {}, el);
        el.dispatchEvent(new Event("change", { bubbles: true }));
        check(document.activeElement === el, `a ${el.tagName.toLowerCase()} changed with the keyboard must keep the focus`);
        el.blur();
      }
      text.focus();
      document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, pointerId: 5 }));
      text.dispatchEvent(new Event("change", { bubbles: true }));
      check(document.activeElement === text, "a text field keeps the focus (the person is typing)");
    } finally { for (const el of [box, list, text]) el.remove(); }
    // the sidebar's own check boxes, through a click on the whole row (the mouse way)
    const row = document.querySelector(".sb-track");
    document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, pointerId: 5 }));
    row.click();
    check(document.activeElement === document.body || !document.activeElement.matches("input"), "after a click on a sidebar row no check box keeps the focus");
    row.click();                                                  // put the box back
  });

  await test("keyboard: keys that are not ours are left alone; modifier keys and typing are respected", async () => {
    await closeShared();
    const quiet = () => ({ resize() {}, destroy() {} });
    const app = await start({ search: "", panels: { tracks: quiet, lanes: quiet, map: quiet } });     // the annotation lane would take 1..9 and Delete itself
    const { ctx } = app;
    const { clock } = ctx;
    clock.seek(15000);
    const t = clock.t;
    for (const key of ["1", "9", "Delete", "x", "Enter", "Tab"]) check(!keydown(key).defaultPrevented, `${key} must not be taken`);
    check(keydown("ArrowRight", { ctrlKey: true }).defaultPrevented === false && keydown("ArrowRight", { altKey: true }).defaultPrevented === false && keydown("ArrowRight", { metaKey: true }).defaultPrevented === false, "Ctrl/Alt/Meta combinations are not ours");
    check(clock.t === t, "nothing moved");
    const text = Object.assign(document.createElement("input"), { type: "text" });
    const area = document.createElement("textarea");
    const select = document.createElement("select");
    select.innerHTML = "<option>a</option><option>b</option>";
    const editable = Object.assign(document.createElement("div"), { contentEditable: "true" });
    const box = Object.assign(document.createElement("input"), { type: "checkbox" });
    const button = document.createElement("button");
    document.body.append(text, area, select, editable, box, button);
    try {
      for (const [name, el] of [["text input", text], ["textarea", area], ["select", select], ["editable", editable]]) {
        for (const key of [" ", "ArrowRight", "ArrowUp", "Home", "g", "a"]) {
          check(!keydown(key, {}, el).defaultPrevented, `${key} in a ${name} must be left to the control`);
        }
      }
      check(clock.t === t && clock.rate === 1, "typing moved the playhead");
      check(!keydown(" ", {}, box).defaultPrevented && !keydown(" ", {}, button).defaultPrevented && !keydown("Enter", {}, button).defaultPrevented, "Space/Enter belong to focused buttons and check boxes");
      check(keydown("ArrowRight", {}, box).defaultPrevented && clock.t > t, "arrow keys still work while a check box has the focus");
    } finally { for (const el of [text, area, select, editable, box, button]) el.remove(); }
    app.destroy();
  });

  await test("keyboard (U6): the arrow keys of a radio button belong to the radio group (they must not step the video or change the speed); Space too", async () => {
    await closeShared();
    const quiet = () => ({ resize() {}, destroy() {} });
    const app = await start({ search: "", panels: { tracks: quiet, lanes: quiet, map: quiet } });
    const radios = [0, 1].map((i) => Object.assign(document.createElement("input"), { type: "radio", name: "u6", value: String(i) }));
    document.body.append(...radios);
    try {
      const { clock } = app.ctx;
      clock.seek(15000);
      const t = clock.t, rate = clock.rate;
      for (const key of ["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"]) check(!keydown(key, {}, radios[0]).defaultPrevented, `${key} on a radio button belongs to the radio group`);
      check(clock.t === t && clock.rate === rate, "the arrow keys of a radio button moved the playhead or changed the speed");
      check(!keydown(" ", {}, radios[0]).defaultPrevented, "Space belongs to the radio button");
      const box = Object.assign(document.createElement("input"), { type: "checkbox" });
      document.body.append(box);
      try { check(keydown("ArrowRight", {}, box).defaultPrevented && clock.t > t, "a check box does not use the arrow keys: they stay the player's"); } finally { box.remove(); }
    } finally { for (const r of radios) r.remove(); app.destroy(); }
  });
}

// ---------------------------------------------------------------- 7b. sound (the Sound button, the volume slider, the key S)

async function soundTests() {
  const quiet = () => ({ resize() {}, destroy() {} });
  const forget = () => { api.prefs.remove("sound"); api.prefs.remove("volume"); };
  /** A viewer with its own video part and playback bar (and no tracks, lanes or map, whose keys would get in the way). */
  const openSound = async (panels = {}) => {
    await closeShared();
    const app = await start({ search: "", panels: { tracks: quiet, lanes: quiet, map: quiet, ...panels } });
    check(!app.error, `the viewer did not open: ${app.error}`);
    return app;
  };
  const q = (sel) => document.querySelector(sel);
  const pressed = () => q(".tp-sound-btn").getAttribute("aria-pressed");
  const statusText = () => q("#statusline").textContent;

  await test("sound (G1): the picture is silent at first; the button, the slider and the key help say how to change that", async () => {
    forget();
    const app = await openSound();
    try {
      const { video } = app.panels.video;
      const button = q(".tp-sound-btn"), slider = q(".tp-volume");
      check(button && slider, "no Sound button or no Volume slider in the playback bar");
      check(button.querySelector("span").textContent.trim() === "Sound" && button.querySelector("svg"), "the button reads Sound and carries a small loudspeaker picture");
      check(button.title === "Play the sound of the recording (S)", `title: ${button.title}`);
      check(/^Sound/.test(button.getAttribute("aria-label")) && button.getAttribute("aria-pressed") === "false", `aria-label '${button.getAttribute("aria-label")}', aria-pressed ${button.getAttribute("aria-pressed")}`);
      check(slider.type === "range" && slider.getAttribute("aria-label") === "Volume" && slider.min === "0" && slider.max === "100" && slider.value === "80", `slider ${slider.type} ${slider.min}..${slider.max} = ${slider.value}`);
      check(slider.disabled, "the volume slider must be off while the sound is off");
      check(video.muted === true && !app.ctx.sound.on && app.ctx.sound.volume === 80, `muted ${video.muted}, sound.on ${app.ctx.sound.on}, volume ${app.ctx.sound.volume}`);
      const keys = [...document.querySelectorAll(".tb-keys dt")].find((dt) => dt.textContent.trim() === "S");
      check(keys && /sound/i.test(keys.nextElementSibling.textContent), "the keyboard help in the top bar must say what S does");
      check(!api.prefs.get("sound", false), "nothing is stored before the person chooses");
    } finally { app.destroy(); }
  });

  await test("sound (G1): the button turns it on and off, the slider sets the loudness, and the choice is remembered (the volume once the slider is let go)", async () => {
    forget();
    const app = await openSound();
    try {
      const { video } = app.panels.video;
      const button = q(".tp-sound-btn"), slider = q(".tp-volume");
      const heard = listen(app.ctx.bus, "sound:changed");
      button.click();
      check(video.muted === false && Math.abs(video.volume - 0.8) < 1e-9 && pressed() === "true" && !slider.disabled, `on: muted ${video.muted}, volume ${video.volume}, pressed ${pressed()}, slider disabled ${slider.disabled}`);
      check(api.prefs.get("sound", false) === true, "the choice 'on' is saved");
      check(/stroke/.test(button.querySelector("svg").innerHTML), "the picture changes with the state (on: with sound waves)");
      const picOn = button.querySelector("svg").innerHTML;
      slider.value = "35";
      slider.dispatchEvent(new Event("input", { bubbles: true }));
      check(Math.abs(video.volume - 0.35) < 1e-9 && app.ctx.sound.volume === 35, `while dragging: volume ${video.volume}`);
      check(api.prefs.get("volume", null) === null, "the volume is saved when the slider is let go, not while it is dragged");
      slider.dispatchEvent(new Event("change", { bubbles: true }));
      check(api.prefs.get("volume", null) === 35, `saved volume ${api.prefs.get("volume", null)}`);
      check(slider.title.includes("35") && slider.getAttribute("aria-valuetext") === "35 percent", `slider title '${slider.title}'`);
      button.click();
      check(video.muted === true && pressed() === "false" && slider.disabled && api.prefs.get("sound", true) === false, `off: muted ${video.muted}, pressed ${pressed()}, slider disabled ${slider.disabled}`);
      check(button.querySelector("svg").innerHTML !== picOn, "the picture shows the sound is off by its shape (crossed out), not by colour only");
      check(Math.abs(video.volume - 0.35) < 1e-9 && slider.value === "35", "the volume is kept while the sound is off");
      const last = heard.seen[heard.seen.length - 1];
      check(heard.seen.length >= 4 && last.on === false && last.volume === 35, `'sound:changed' events: ${JSON.stringify(heard.seen)}`);
      heard.stop();
    } finally { app.destroy(); }
  });

  await test("sound (G1): the key S switches it (also on a Russian keyboard); a held key switches once; typing in a field and Ctrl+S are left alone", async () => {
    forget();
    const app = await openSound();
    try {
      const { video } = app.panels.video;
      let ev = keydown("s");
      check(ev.defaultPrevented && video.muted === false && pressed() === "true", "s turns the sound on");
      keydown("S", { shiftKey: true });
      check(video.muted === true && pressed() === "false", "S turns it off");
      keydown("ы", { code: "KeyS" });
      check(video.muted === false, "the key in the place of S on a Russian keyboard turns it on");
      ev = keydown("s", { repeat: true });
      check(video.muted === false && ev.defaultPrevented, "a held-down S must not flip it back and forth");
      const text = Object.assign(document.createElement("input"), { type: "text" });
      document.body.append(text);
      try {
        check(!keydown("s", {}, text).defaultPrevented && video.muted === false, "S typed in a text field is the person's letter");
        check(!keydown("s", { ctrlKey: true }).defaultPrevented && video.muted === false, "Ctrl+S is the browser's");
      } finally { text.remove(); }
      // the volume slider keeps the keys that move it; the letters and Space still belong to the player
      const slider = q(".tp-volume");
      slider.focus();
      check(!keydown("ArrowRight", {}, slider).defaultPrevented, "the arrow keys of a focused slider belong to the slider");
      ev = keydown("s", {}, slider);
      check(ev.defaultPrevented && video.muted === true, "S still works while the slider has the focus");
      keydown("s");                                                  // on again: the slider is enabled
      slider.focus();
      document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0, pointerId: 6 }));
      slider.dispatchEvent(new Event("change", { bubbles: true }));
      check(document.activeElement !== slider, "a slider moved with the mouse gives up the focus, so that Space and the letters go to the player again");
      slider.focus();
      keydown("ArrowRight", {}, slider);
      slider.dispatchEvent(new Event("change", { bubbles: true }));
      check(document.activeElement === slider, "a slider moved with the keyboard keeps the focus");
      slider.blur();
    } finally { app.destroy(); }
  });

  await test("sound (G1): on or off and the volume are restored when the page is opened again; damaged values fall back to off and 80 %", async () => {
    forget();
    const first = await openSound();
    q(".tp-sound-btn").click();
    const slider = q(".tp-volume");
    slider.value = "35";
    slider.dispatchEvent(new Event("input", { bubbles: true }));
    slider.dispatchEvent(new Event("change", { bubbles: true }));
    first.destroy();
    const again = await openSound();
    try {
      const { video } = again.panels.video;
      check(video.muted === false && Math.abs(video.volume - 0.35) < 1e-9 && pressed() === "true" && !q(".tp-volume").disabled && q(".tp-volume").value === "35", `restored: muted ${video.muted}, volume ${video.volume}, pressed ${pressed()}, slider ${q(".tp-volume").value}`);
    } finally { again.destroy(); }
    const volumeAfter = async (stored) => {
      api.prefs.set("volume", stored);
      const app = await openSound();
      try { return Math.round(app.panels.video.video.volume * 100); } finally { app.destroy(); }
    };
    check(await volumeAfter("loud") === 80 && await volumeAfter(null) === 80 && await volumeAfter(NaN) === 80, "a volume that is not a number falls back to 80");
    check(await volumeAfter(250) === 100 && await volumeAfter(-5) === 0 && await volumeAfter(12.6) === 13, "a volume outside 0..100 is cut to the range and rounded");
    api.prefs.set("sound", "yes");
    const damaged = await openSound();
    try { check(damaged.panels.video.video.muted === true && pressed() === "false", "only a stored true turns the sound on"); } finally { damaged.destroy(); }
    forget();
  });

  await test("sound (G1): when the browser refuses the sound the video plays silent and the status line says so; a browser that keeps the picture muted is said too", async () => {
    forget();
    const app = await openSound();
    try {
      const { video } = app.panels.video;
      const { clock, sound } = app.ctx;
      sound.set(true);
      const real = video.play.bind(video);
      let refusals = 0;
      video.play = () => (video.muted ? real() : (refusals++, Promise.reject(Object.assign(new Error("not allowed"), { name: "NotAllowedError" }))));
      try {
        await clock.play();
        await until(() => clock.playing && !video.paused, 5000, "the video did not play silent after the refusal");
        check(refusals === 1 && video.muted === true && !sound.on && pressed() === "false", `refusals ${refusals}, muted ${video.muted}, sound.on ${sound.on}, pressed ${pressed()}`);
        check(/did not allow sound/i.test(statusText()) && q("#statusline").dataset.level === "warn", `status line: '${statusText()}'`);
        check(api.prefs.get("sound", false) === true, "the person's choice stays remembered (a later visit tries again)");
        clock.pause();
      } finally { delete video.play; }
      sound.set(false);
      // a browser that does not let the element be unmuted at all
      Object.defineProperty(video, "muted", { configurable: true, get: () => true, set() {} });
      try {
        sound.set(true);
        check(!sound.on && pressed() === "false" && /did not allow sound/i.test(statusText()), `muted stays true: sound.on ${sound.on}, status '${statusText()}'`);
        check(api.prefs.get("sound", true) === false, "a refused choice is not saved as made");
      } finally { delete video.muted; }
    } finally { app.destroy(); forget(); }
  });

  await test("sound (G1): a recording without sound says so once (after 1.5 s of unmuted playing, never while muted)", async () => {
    forget();
    const app = await openSound();
    try {
      const { video } = app.panels.video;
      const { clock } = app.ctx;
      if (typeof video.webkitAudioDecodedByteCount !== "number") return "this browser cannot count decoded audio: nothing is guessed";
      const heard = listen(app.ctx.bus, "status");
      const said = () => heard.seen.filter((d) => /no sound/i.test(d.text)).length;
      clock.seek(1000);
      await clock.play();
      await sleep(2300);
      check(said() === 0, "a muted recording must not be judged: nobody listens");
      clock.pause();
      app.ctx.sound.set(true);
      clock.seek(1000);
      await clock.play();
      await sleep(1800);
      // the note needs 1.5 s of real, unmuted progress of the picture: on a busy machine it comes later, so wait for either the note or the audio (up to 10 s)
      await until(() => said() > 0 || video.webkitAudioDecodedByteCount > 0, 10000, "neither audio was decoded nor was the 'no sound' note made after 10 s of unmuted playing");
      const decoded = video.webkitAudioDecodedByteCount;
      clock.pause();
      if (decoded > 0) {
        check(said() === 0, "this clip has a sound track, but the page says it has none");
        heard.stop();
        return `the clip has sound (${decoded} bytes decoded): nothing is said`;
      }
      check(said() === 1 && /^This recording has no sound/.test(heard.seen.find((d) => /no sound/i.test(d.text)).text), `messages: ${JSON.stringify(heard.seen.map((d) => d.text))}`);
      clock.seek(1000);
      await clock.play();
      await sleep(2300);
      clock.pause();
      check(said() === 1, "the note is made once, not at every start");
      heard.stop();
      return "the clip has no sound track: the note came once";
    } finally { app.destroy(); forget(); }
  });

  await test("sound (G1): a page without a video part has no sound controls and S does nothing", async () => {
    forget();
    const app = await openSound({ video: quiet });
    try {
      check(!app.ctx.sound && !q(".tp-sound") && !q(".tp-sound-btn"), "no sound object and no controls without a video");
      check(!keydown("s").defaultPrevented, "S must not be taken when there is nothing to switch");
    } finally { app.destroy(); }
  });
}

async function layoutTests() {
  const q = (sel) => document.querySelector(sel);
  await test("layout (G2): the targets for small laptops are met in this window (map view, no scroll, nothing clipped, lane whole, compact bar)", async () => {
    await calm();
    const { measureLayout, judgeLayout } = await import("./layout.js");
    const rows = judgeLayout(measureLayout({ appOnly: true }));            // this test page carries harness elements of its own: only the app is judged
    const bad = rows.filter((r) => !r.ok);
    check(!bad.length, bad.map((r) => `${r.name}: ${r.got} (need ${r.need})`).join("; "));
    return `${rows.length} targets: ${rows.map((r) => r.id).join(", ")}`;
  });

  await test("layout (G2): a long message keeps the status line one line high (a warning may use two) and its tooltip holds the whole text", async () => {
    const { ctx } = await calm();
    const line = q("#statusline");
    const long = "This is a very long message about something that happened, and it goes on and on so that it would need several lines in a narrow window. ".repeat(4);
    ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info", text: long } }));
    await sleep(60);
    const one = line.getBoundingClientRect().height;
    check(one <= 24 && line.title === long, `an information is ${one.toFixed(0)} px high, title ${line.title.length} characters`);
    ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level: "warn", text: long } }));
    await sleep(60);
    const two = line.getBoundingClientRect().height;
    check(two <= 44 && two > one, `a warning is ${two.toFixed(0)} px high`);
    ctx.bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info", text: "Done." } }));
    await sleep(60);
    check(line.getBoundingClientRect().height <= 24, "short again");
  });
}

// ---------------------------------------------------------------- 8. sidebar

async function sidebarTests() {
  await test("sidebar: default tracks are heart rate and air temperature; groups and tooltips come from the session; the top bar holds the notes and the keyboard help", async () => {
    const { ctx } = await calm();
    const { session, visible } = ctx;
    check(visible.ids.join() === "emp_hr_bpm,atmo_temp_c", `default visible: ${visible.ids.join()}`);
    const boxes = [...document.querySelectorAll(".sb-track input")];
    check(boxes.length === session.tracks.length, "one check box per track");
    check(boxes.filter((b) => b.checked).map((b) => b.value).join() === visible.ids.join(), "ticked boxes match");
    const legends = [...document.querySelectorAll(".sb-group legend")].map((l) => l.textContent);
    check(legends.join("|") === [...new Set(session.tracks.map((t) => t.group))].join("|"), `groups: ${legends.join("|")}`);
    const hr = session.tracks.find((t) => t.id === "emp_hr_bpm");
    const label = boxes.find((b) => b.value === "emp_hr_bpm").closest("label");
    check(label.title.includes(hr.align) && label.title.includes(hr.description), `tooltip: ${label.title}`);
    check([...document.querySelectorAll(".tb-notes li")].map((li) => li.textContent).join("|") === session.notes.join("|"), "notes");
    check(document.querySelector(".tb-keys").textContent.includes("play or pause"), "keyboard help");
    return `${legends.length} groups`;
  });

  await test("sidebar: ticking a box emits tracks:visible, updates ctx.visible.ids in place and remembers only track ids", async () => {
    const { ctx } = await calm();
    const { visible, bus, session } = ctx;
    const ids = visible.ids;
    const events = listen(bus, "tracks:visible");
    const box = (id) => document.querySelector(`.sb-track input[value="${id}"]`);
    box("gps_speed_1hz").click();
    check(events.seen.length === 1 && events.seen[0].ids.join() === "emp_hr_bpm,atmo_temp_c,gps_speed_1hz", `event: ${JSON.stringify(events.seen)}`);
    check(visible.ids === ids && ids.join() === "emp_hr_bpm,atmo_temp_c,gps_speed_1hz", "ctx.visible.ids must stay the same array and be current");
    box("emp_hr_bpm").click();
    check(events.seen[1].ids.join() === "atmo_temp_c,gps_speed_1hz" && events.seen[1].ids !== ids, "second event carries a copy");
    events.stop();
    check(JSON.stringify(api.prefs.get("tracks")) === '["atmo_temp_c","gps_speed_1hz"]', "remembered ids");
    // nothing of the recording id may be stored
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      check(!k.includes(session.rid) && !localStorage.getItem(k).includes(session.rid), `localStorage entry ${k} contains the recording id`);
    }
    check(localStorage.getItem("gazewake.tracks") === '["atmo_temp_c","gps_speed_1hz"]', "one fixed key, ids only");
    // picking nothing is a choice too
    for (const id of ["atmo_temp_c", "gps_speed_1hz"]) box(id).click();
    check(ids.length === 0 && JSON.stringify(api.prefs.get("tracks")) === "[]", "empty selection");
    return "ok";
  });

  await test("sidebar: the remembered choice comes back after a reload; unknown ids fall back to the default", async () => {
    await closeShared();
    api.prefs.set("tracks", ["gps_speed_1hz", "no_such_track"]);
    let app = await start({ search: "" });
    check(app.ctx.visible.ids.join() === "gps_speed_1hz", `restored ${app.ctx.visible.ids.join()}`);
    app.destroy();
    api.prefs.set("tracks", ["x_only_in_another_recording"]);
    app = await start({ search: "" });
    check(app.ctx.visible.ids.join() === "emp_hr_bpm,atmo_temp_c", "unknown ids -> default");
    app.destroy();
    api.prefs.set("tracks", []);
    app = await start({ search: "" });
    check(app.ctx.visible.ids.length === 0, "an empty choice is respected");
    app.destroy();
    api.prefs.set("tracks", "garbage");
    app = await start({ search: "" });
    check(app.ctx.visible.ids.join() === "emp_hr_bpm,atmo_temp_c", "damaged setting -> default");
    app.destroy();
    api.prefs.remove("tracks");
  });

  await test("sidebar: default choice rules (heart rate + air temperature; skin temperature is not air; else the first four)", () => {
    const t = (id, label, group = "G") => ({ id, label, group });
    check(defaultVisible([t("a", "A"), t("b", "B"), t("c", "C"), t("d", "D"), t("e", "E")]).join() === "a,b,c,d", "first four");
    check(defaultVisible([t("x", "X"), t("emp_hr_bpm", "Heart rate"), t("y", "Y")]).join() === "emp_hr_bpm", "heart rate only");
    check(defaultVisible([t("emp_skin_temp", "Skin temperature", "Wristband (Empatica)"), t("emp_hr", "Heart rate", "Wristband (Empatica)"), t("atmo_t", "Air temperature", "Air sensor (Atmotube)")]).join() === "emp_hr,atmo_t", "skin temperature is not the air");
    check(findTemperature([t("emp_skin_temp", "Skin temperature", "Wristband")]).id === "emp_skin_temp", "a lone temperature track is used anyway");
    check(findTemperature([t("a", "A")]) === null && defaultVisible([]).length === 0, "nothing to find");
    check(defaultVisible([t("p", "Pulse"), t("q", "Q")]).join() === "p", "pulse counts as heart rate");
  });

  await test("sidebar: 'Jump to the hottest minute' seeks to the first maximum inside the walk and says so", async () => {
    const { ctx } = await calm();
    const { clock, session, data, bus } = ctx;
    const track = session.tracks.find((t) => /temp/i.test(`${t.id} ${t.label}`));       // the test's own rule: first temperature track
    const d = data.tracks[track.id];
    let best = -1;
    for (let i = 0; i < d.v.length; i++) {
      if (!Number.isFinite(d.v[i])) continue;
      if (d.t_ms[i] + track.dt_ms <= session.walk.start_ms || d.t_ms[i] > session.walk.end_ms) continue;
      if (best < 0 || d.v[i] > d.v[best]) best = i;
    }
    const expected = Math.max(d.t_ms[best], session.walk.start_ms);
    const selected = listen(bus, "select");
    const status = listen(bus, "status");
    clock.seek(0);
    document.querySelector(".sb-hot").click();
    check(clock.t === expected, `clock at ${clock.t}, expected the start of the hottest step ${expected}`);
    check(selected.seen.length === 1 && selected.seen[0].t0_ms === expected && selected.seen[0].t1_ms === d.t_ms[best] + track.dt_ms, `select: ${JSON.stringify(selected.seen)}`);
    const message = status.seen.find((s) => /Hottest minute/.test(s.text));
    check(message && message.level === "info" && message.text.includes(`${d.v[best].toFixed(1)} \u00b0C`) && message.text.includes(ctx.fmt.local(expected)), `status: ${JSON.stringify(message)}`);
    check(document.querySelector(".tb-status li").textContent === message.text && document.querySelector("#statusline").textContent === message.text, "message is shown in the Messages panel of the top bar and at the bottom");
    selected.stop(); status.stop();
    return `${d.v[best].toFixed(1)} at ${ctx.fmt.video(expected)} (${track.id})`;
  });

  await test("sidebar: hottestStep rules (NaN skipped, window overlap, tie = first, steps that start before the walk)", () => {
    const data = { t_ms: Float64Array.of(-20000, -10000, 0, 10000, 20000, 30000), v: Float64Array.of(40, 31, NaN, 35, 35, 20) };
    check(hottestStep(data, 10000, null, 40000).index === 3, "whole recording: the 40 at -20000 ends before 0 and is outside");
    const walk = hottestStep(data, 10000, { start_ms: 12000, end_ms: 25000 }, 40000);
    check(walk.index === 3 && walk.start_ms === 12000 && walk.end_ms === 20000, `step 10000..20000 overlaps the walk from 12000: ${JSON.stringify(walk)}`);
    check(hottestStep(data, 10000, { start_ms: 25000, end_ms: 40000 }, 40000).index === 4, "only steps overlapping the walk count");
    check(hottestStep({ t_ms: Float64Array.of(0), v: Float64Array.of(NaN) }, 10000, null, 1000) === null, "all NaN -> null");
    check(hottestStep({ t_ms: Float64Array.of(5000, 6000), v: Float64Array.of(1, 2) }, 0, { start_ms: 5500, end_ms: 9000 }, 9000).index === 1, "a line track needs the sample inside the walk");
    check(hottestStep({ t_ms: Float64Array.of(0), v: Float64Array.of(3) }, 10000, { start_ms: 20000, end_ms: 30000 }, 40000) === null, "no step in the walk -> null");
  });

  await test("walk (U3): the counted walk is the raw walk cut to [0, duration]; empty when nothing of it lies inside; the raw walk stays as it is", () => {
    const S = (start_ms, end_ms) => ({ duration_ms: 90000, walk: { start_ms, end_ms } });
    const c = (s) => JSON.stringify(countedWalk(s));
    check(c(S(12000, 80000)) === '{"t0_ms":12000,"t1_ms":80000}' && !walkOutside(S(12000, 80000)), "a walk inside the recording is itself");
    check(c(S(-5000, 30000)) === '{"t0_ms":0,"t1_ms":30000}' && c(S(60000, 95000)) === '{"t0_ms":60000,"t1_ms":90000}' && c(S(-1000, 99000)) === '{"t0_ms":0,"t1_ms":90000}', "cut at both ends");
    check(countedWalk(S(90000, 95000)) === null && countedWalk(S(-9000, 0)) === null && countedWalk(S(3613876, 3675876)) === null, "a walk that touches the recording only at an edge, or lies outside, has no counted part");
    check(walkOutside(S(3613876, 3675876)) && walkOutside(S(-9000, 0)), "outside is said so");
    check(countedWalk({ duration_ms: 90000, walk: null }) === null && !walkOutside({ duration_ms: 90000, walk: null }), "no walk is not 'outside'");
    check(rawWalk(S(5, 5)) === null && rawWalk(S(NaN, 7)) === null && rawWalk(S(9, 3)) === null, "a window that is not a window is no walk");
    const s = S(-5000, 30000);
    countedWalk(s);
    check(s.walk.start_ms === -5000 && s.walk.end_ms === 30000, "the raw walk is not changed");
    check(/lies outside the recording/.test(WALK_OUTSIDE_NOTE) && /time shift of the phone GPS/.test(WALK_OUTSIDE_NOTE) && /whole recording is used\.$/.test(WALK_OUTSIDE_NOTE), WALK_OUTSIDE_NOTE);
  });

  await test("sidebar (U3): with the walk wholly outside the recording the hottest minute is searched in the whole recording, and the message says so", async () => {
    const { ctx } = await calm();
    const { session, bus } = ctx;
    const original = session.walk, keep = { ...original };
    const D = session.duration_ms;
    const status = listen(bus, "status");
    try {
      original.start_ms = D + 3600000; original.end_ms = D + 3660000;
      document.querySelector(".sb-hot").click();
      const found = status.seen.find((x) => /Hottest minute/.test(x.text));
      check(found && found.level === "info" && found.text.startsWith(`${WALK_OUTSIDE_NOTE} Hottest minute: `), `the message: ${JSON.stringify(found)}`);
      original.start_ms = keep.start_ms; original.end_ms = keep.end_ms;
      status.seen.length = 0;
      document.querySelector(".sb-hot").click();
      const normal = status.seen.find((x) => /Hottest minute/.test(x.text));
      check(normal && !/outside the recording/.test(normal.text), `a walk inside the recording gets no such sentence: ${normal && normal.text}`);
    } finally {
      original.start_ms = keep.start_ms; original.end_ms = keep.end_ms;
      status.stop();
      bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: null, t1_ms: null } }));
    }
  });

  await test("sidebar (D5): a step that starts exactly when the walk ends does not overlap the walk and must not win", () => {
    // the last GPS fix of a walk on a whole minute: the minute AFTER the walk (value 40) used to be 'the hottest minute of the walk'
    const data = { t_ms: Float64Array.of(0, 60000, 120000), v: Float64Array.of(20, 21, 40) };
    const walk = { start_ms: 0, end_ms: 120000 };
    const best = hottestStep(data, 60000, walk, 240000);
    check(best && best.index === 1 && best.value === 21 && best.start_ms === 60000 && best.end_ms === 120000, `the step at 120000 starts when the walk ends: ${JSON.stringify(best)}`);
    check(hottestStep(data, 60000, { start_ms: 0, end_ms: 120000 }, Infinity).index === 1, "the same with an unlimited recording length (the comparison page asks like this, in minutes since the walk start)");
    check(hottestStep(data, 60000, null, 120000).index === 1, "a step that starts when the recording ends is outside it");
    check(hottestStep(data, 60000, { start_ms: 0, end_ms: 120001 }, 240000).index === 2, "one millisecond later the step does overlap the walk");
    check(hottestStep({ t_ms: Float64Array.of(120000), v: Float64Array.of(40) }, 60000, walk, 240000) === null, "only that step: there is no value inside the walk");
    // a step that ends exactly when the walk starts does not overlap it either
    check(hottestStep({ t_ms: Float64Array.of(0, 60000), v: Float64Array.of(50, 20) }, 60000, { start_ms: 60000, end_ms: 120000 }, 240000).index === 1, "a step that ends when the walk starts is outside it");
    // a line track: a sample exactly at the end belongs to [start, end) as little as in the server's numbers
    const line = { t_ms: Float64Array.of(0, 1000, 2000), v: Float64Array.of(1, 2, 9) };
    check(hottestStep(line, 0, { start_ms: 0, end_ms: 2000 }, 5000).index === 1, "a line sample at the walk end is not counted");
    check(hottestStep(line, 0, { start_ms: 0, end_ms: 2001 }, 5000).index === 2, "a line sample before the end is");
  });

  await test("sidebar: collapses and expands, tells the page layout, remembers it", async () => {
    const { panels } = await calm();
    const sidebar = document.querySelector("#sidebar");
    const toggle = sidebar.querySelector(".sb-toggle");
    const width = () => sidebar.getBoundingClientRect().width;
    const open = width();
    toggle.click();
    check(sidebar.dataset.collapsed === "true" && toggle.getAttribute("aria-expanded") === "false" && /Show/.test(toggle.getAttribute("aria-label")), "collapsed state");
    check(getComputedStyle(sidebar.querySelector(".sb-body")).display === "none" && width() < 80, `collapsed width ${width()}`);
    check(api.prefs.get("sidebar") === "collapsed", "remembered");
    toggle.click();
    check(sidebar.dataset.collapsed === "false" && toggle.getAttribute("aria-expanded") === "true" && near(width(), open, 1), "expanded again");
    check(typeof panels.sidebar.setCollapsed === "function", "api");
    return `${open.toFixed(0)} px open, narrow when collapsed`;
  });

  await test("sidebar: the analysis drawer folds it away on a narrow window and gives it back, without touching the saved choice", async () => {
    const app = await calm();
    const sidebar = document.querySelector("#sidebar");
    const toggle = sidebar.querySelector(".sb-toggle");
    const bus = app.ctx.bus;
    api.prefs.set("sidebar", "open");
    const narrow = mainWidthWithBoth(window.innerWidth) < MIN_MAIN_PX;      // the rule: the main column must keep its room (see the U5 check below)
    bus.dispatchEvent(new CustomEvent("analysis:open", { detail: {} }));
    check(sidebar.dataset.collapsed === String(narrow) && toggle.getAttribute("aria-expanded") === String(!narrow), `after opening, in a ${window.innerWidth} px window: ${sidebar.dataset.collapsed}`);
    check(api.prefs.get("sidebar") === "open", "the fold must not be saved");
    bus.dispatchEvent(new CustomEvent("analysis:close"));
    check(sidebar.dataset.collapsed === "false" && toggle.getAttribute("aria-expanded") === "true", "given back when the drawer closes");
    if (narrow) {
      bus.dispatchEvent(new CustomEvent("analysis:open", { detail: {} }));
      toggle.click();                                            // the person wants it open anyway
      check(sidebar.dataset.collapsed === "false" && api.prefs.get("sidebar") === "open", "the toggle opens it while folded");
      bus.dispatchEvent(new CustomEvent("analysis:close"));
      check(sidebar.dataset.collapsed === "false", "stays open after the drawer closes");
    }
    app.panels.sidebar.setCollapsed(true);                       // the person's own choice stays as it was
    bus.dispatchEvent(new CustomEvent("analysis:open", { detail: {} }));
    bus.dispatchEvent(new CustomEvent("analysis:close"));
    check(sidebar.dataset.collapsed === "true" && api.prefs.get("sidebar") === "collapsed", "a panel the person closed stays closed");
    app.panels.sidebar.setCollapsed(false);
    return narrow ? "folded and given back" : `window of ${window.innerWidth} px leaves the main column room: not folded`;
  });

  await test("topbar: the Messages panel shows messages from the bus (levels, no repeats, at most six), the bottom line shows the latest", async () => {
    const { ctx } = await calm();
    const { bus } = ctx;
    const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));
    say("warn", "First warning.");
    say("warn", "First warning.");
    say("error", "Second problem.");
    const items = () => [...document.querySelectorAll(".tb-status li")];
    check(items()[0].textContent === "Second problem." && items()[0].className === "level-error" && items()[1].className === "level-warn", "newest first, with levels");
    check(items().filter((li) => li.textContent === "First warning.").length === 1, "a repeated message is shown once");
    for (let i = 0; i < 9; i++) say("info", `Note ${i}.`);
    check(items().length === 6 && items()[0].textContent === "Note 8.", `${items().length} messages kept`);
    const line = document.querySelector("#statusline");
    check(line.textContent === "Note 8." && line.dataset.level === "info", "bottom line");
    say("error", "Something broke.");
    check(line.dataset.level === "error" && line.textContent === "Something broke.", "error on the bottom line");
    bus.dispatchEvent(new CustomEvent("status", { detail: { level: "info" } }));
    bus.dispatchEvent(new CustomEvent("status"));
    check(items()[0].textContent === "Something broke.", "malformed status events are ignored");
  });

  await test("topbar: About the alignment, Messages and Keyboard are buttons in the bar above the video; the side panel holds none of them, and its header lines up with the bar", async () => {
    const { ctx } = await calm();
    const bar = document.querySelector("#topbar"), side = document.querySelector("#sidebar");
    const buttons = [...bar.querySelectorAll(".tb-btn")];
    const names = buttons.map((b) => b.firstChild.textContent.trim());
    check(names.join("|") === "About the alignment|Messages|Keyboard", `buttons: ${names.join("|")}`);
    check(buttons.every((b) => b.getAttribute("aria-expanded") === "false" && document.getElementById(b.getAttribute("aria-controls")) && document.getElementById(b.getAttribute("aria-controls")).hidden), "every button names its panel, and the panels start closed");
    check(!/About the alignment|Keyboard|Messages/.test(side.textContent) && !side.querySelector(".tb-notes, .tb-keys, .tb-status"), "the side panel still holds one of the three");
    check(bar.querySelector(".tb-label").textContent === ctx.session.label && bar.querySelector(".tb-when").textContent.includes(ctx.fmt.date(0)), "the name and the date of the recording are in the bar");
    const r = bar.getBoundingClientRect(), head = side.querySelector(".sb-bar").getBoundingClientRect(), main = document.querySelector(".main").getBoundingClientRect();
    check(near(r.top, 0, 0.5) && r.height <= 30 && near(r.bottom, head.bottom, 0.5) && near(r.bottom, main.top, 1.5) && near(r.left, side.getBoundingClientRect().right, 1.5), `bar ${Math.round(r.top)}..${Math.round(r.bottom)} (${Math.round(r.height)} px), side header ends at ${Math.round(head.bottom)}, the video starts at ${Math.round(main.top)}`);
    const small = buttons.filter((b) => b.getBoundingClientRect().height < 23.5 || b.getBoundingClientRect().top < r.top || b.getBoundingClientRect().bottom > r.bottom + 0.5);
    check(!small.length, "a button is too small to hit (under 24 px) or sticks out of the bar");
    return `${names.length} buttons, bar ${Math.round(r.height)} px high`;
  });

  await test("topbar: a button opens its panel under the bar, one at a time; the button again, Escape or a press elsewhere closes it", async () => {
    const { ctx } = await calm();
    const bar = document.querySelector("#topbar");
    const [notes, messages, keys] = [...bar.querySelectorAll(".tb-btn")];
    const pop = (b) => document.getElementById(b.getAttribute("aria-controls"));
    const openOnes = () => [...bar.querySelectorAll(".tb-btn")].filter((b) => b.getAttribute("aria-expanded") === "true" && !pop(b).hidden);
    check(openOnes().length === 0, "nothing open at the start");
    notes.click();
    check(openOnes().length === 1 && openOnes()[0] === notes, "the notes open");
    const box = pop(notes).getBoundingClientRect(), barBox = bar.getBoundingClientRect();
    check(box.top >= barBox.bottom - 1 && box.right <= window.innerWidth + 0.5 && box.left >= -0.5 && box.bottom <= window.innerHeight + 0.5 && box.height > 20, `the panel is ${Math.round(box.left)},${Math.round(box.top)} .. ${Math.round(box.right)},${Math.round(box.bottom)} in a ${window.innerWidth} x ${window.innerHeight} window`);
    check(document.elementFromPoint(box.left + 20, box.top + 12).closest(".tb-pop") === pop(notes), "something covers the open panel");
    check([...pop(notes).querySelectorAll("li")].map((li) => li.textContent).join("|") === ctx.session.notes.join("|"), "the panel holds the notes");
    keys.click();
    check(openOnes().length === 1 && openOnes()[0] === keys && pop(keys).textContent.includes("play or pause"), "the keyboard help replaces the notes");
    keys.click();
    check(openOnes().length === 0, "the same button closes it");
    messages.click();
    const quiet = keydown("Escape");
    check(quiet.defaultPrevented && openOnes().length === 0, "Escape closes the messages (and is used up, so the annotation lane does not also react)");
    check(!keydown("Escape").defaultPrevented, "Escape with nothing open is left alone");
    keys.click();
    document.querySelector("#panel-video").dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    check(openOnes().length === 0, "a press on the video closes the panel");
    keys.click();
    pop(keys).dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    check(openOnes().length === 1, "a press inside the panel keeps it open");
    keys.click();
    const wasPlaying = ctx.clock.playing, at = ctx.clock.t;
    keys.click();                                                  // opened "with the keyboard" (detail 0): the panel takes the focus
    check(document.activeElement === pop(keys), "a panel opened with the keyboard takes the focus");
    const arrow = keydown("ArrowRight", {}, pop(keys)), space = keydown(" ", {}, pop(keys));
    check(!arrow.defaultPrevented && !space.defaultPrevented && ctx.clock.t === at && ctx.clock.playing === wasPlaying, "arrow keys and Space inside the open panel are left to the panel (they do not step or play the video)");
    keydown("Escape", {}, pop(keys));
    check(openOnes().length === 0 && document.activeElement === keys, "Escape inside the panel closes it and gives the focus back to its button");
    keys.blur();
    return "one at a time; button, Escape and an outside press close";
  });

  await test("topbar: a warning or an error that arrives while Messages is closed is counted on the button; opening the list clears the count", async () => {
    const { ctx } = await calm();
    const { bus } = ctx;
    const button = document.querySelector('#topbar .tb-btn[data-pop="messages"]');
    const badge = button.querySelector(".tb-badge");
    const say = (level, text) => bus.dispatchEvent(new CustomEvent("status", { detail: { level, text } }));
    const stamp = `T${Math.round(performance.now())}`;
    check(button.getAttribute("aria-expanded") === "false", "closed at the start");
    button.click(); button.click();                                 // (seen now: the count starts from zero)
    say("info", `${stamp} info.`);
    check(badge.hidden && !button.dataset.level, "an information is not counted");
    say("warn", `${stamp} warning.`);
    check(!badge.hidden && badge.textContent === "1" && button.dataset.level === "warn" && /1 new/.test(button.getAttribute("aria-label")), `one warning: '${badge.textContent}' ${button.dataset.level} ${button.getAttribute("aria-label")}`);
    say("warn", `${stamp} warning.`);
    check(badge.textContent === "1", "the same message again is not counted twice");
    say("error", `${stamp} error.`);
    check(badge.textContent === "2" && button.dataset.level === "error" && /2 new/.test(button.getAttribute("aria-label")), `a warning and an error: '${badge.textContent}' ${button.dataset.level}`);
    button.click();
    check(badge.hidden && !button.dataset.level && button.getAttribute("aria-label") === "Messages", "opening the list clears the count");
    check([...document.querySelectorAll(".tb-status li")].slice(0, 2).map((li) => li.textContent).join("|") === `${stamp} error.|${stamp} warning.`, "the list shows both, newest first");
    say("error", `${stamp} while open.`);
    check(badge.hidden, "nothing is counted while the list is open");
    button.click();
    return "counted while closed, cleared on opening";
  });

  await test("topbar: the notes follow a time shift (data:reloaded), and a recording without notes says so", async () => {
    const { ctx } = await calm();
    const { bus, session } = ctx;
    const items = () => [...document.querySelectorAll(".tb-notes li")].map((li) => li.textContent);
    const before = session.notes.slice();
    try {
      session.notes.push("A note added by the alignment tool.");
      bus.dispatchEvent(new CustomEvent("data:reloaded", { detail: { tracks: true } }));
      check(items().join("|") === session.notes.join("|") && items().at(-1) === "A note added by the alignment tool.", `after a shift: ${items().length} notes`);
      session.notes.splice(0, session.notes.length);
      bus.dispatchEvent(new CustomEvent("data:reloaded", { detail: { tracks: true } }));
      check(items().join("|") === "No notes for this recording.", `without notes: ${items().join("|")}`);
    } finally {
      session.notes.splice(0, session.notes.length, ...before);
      bus.dispatchEvent(new CustomEvent("data:reloaded", { detail: { tracks: true } }));
    }
    check(items().join("|") === before.join("|"), "the notes are back");
  });
}

// ---------------------------------------------------------------- 9. main: opening, errors, layout

/** An api whose answers can be replaced: handlers are [pattern, async (path, realAnswer) => answer] pairs. */
function fakeApi(handlers) {
  const wrap = (real) => async (path) => {
    for (const [pattern, fn] of handlers) if (pattern.test(path)) return fn(path, () => real(path));
    return real(path);
  };
  return { getJson: wrap(api.getJson), getBin: wrap(api.getBin) };
}

async function mainTests() {
  await test("main: several recordings and no ?rid= give a list to choose from", async () => {
    await closeShared();
    const [a, b] = [randomRid(), randomRid()];
    const app = await start({ search: "", api: fakeApi([[/^api\/library$/, async () => [{ rid: a, label: "First walk", has_db: true }, { rid: b, label: "Second walk", has_db: false }]]]) });
    check(app.ctx === null && app.error === null, "no viewer yet");
    const overlay = document.querySelector("#overlay");
    check(!overlay.hidden && document.querySelector("#overlay-title").textContent === "Choose a recording", "overlay title");
    const links = [...document.querySelectorAll("#overlay-list a")];
    check(links.length === 2 && links[0].getAttribute("href") === `?rid=${a}` && links[1].getAttribute("href") === `?rid=${b}` && links[0].textContent === "First walk", "links");
    check(document.querySelector("#overlay-list").textContent.includes("eye tracker only"), "says which has no sensor data");
    check(document.querySelector("#app").dataset.state === "choose", "state");
    app.destroy();
    check(overlay.hidden, "destroy closes the overlay");
  });

  await test("main: no recordings, a bad ?rid=, and a failing load each show a plain error with a Reload button", async () => {
    await closeShared();
    const reload = document.querySelector("#overlay-reload");
    const shows = (app, pattern, reloadOffered = true) => {
      check(app.ctx === null && pattern.test(app.error), `error text: ${app.error}`);
      check(!document.querySelector("#overlay").hidden && reload.hidden === !reloadOffered && document.querySelector("#overlay-text").textContent === app.error,
        `overlay shows the error ${reloadOffered ? "and the Reload button" : "and no Reload button (reloading cannot help)"}`);
      check(document.querySelector("#app").dataset.state === "error", "state");
      plain(new Error(app.error));
      app.destroy();
    };
    shows(await start({ search: "", api: fakeApi([[/^api\/library$/, async () => []]]) }), /no recording to show/);
    shows(await start({ search: "?rid=not-an-id" }), /recording code that does not look right/);
    shows(await start({ search: `?rid=${randomRid()}` }), /could not find the recording information.*Close this tab and open GazeWake again/, false);   // an unknown address: this window was closed or restarted
    shows(await start({ search: "", api: fakeApi([[/\/lanes$/, async () => { throw new api.ApiError("The lanes file is damaged. Restart GazeWake."); }]]) }), /^The lanes file is damaged\. Restart GazeWake\.$/);
    shows(await start({ search: "", api: fakeApi([[/\/tracks$/, async () => { throw new TypeError("x is undefined"); }]]) }), /Something unexpected went wrong/);
    shows(await start({ search: "", api: fakeApi([[/\/session$/, async (p, real) => ({ ...(await real()), t0_ns: 5 })]]) }), /does not understand/);
    shows(await start({ search: "", api: fakeApi([[/\/world$/, async (p, real) => { const w = await real(); w.offsets_ns[5] = w.offsets_ns[3]; return w; }]]) }), /not in order/);
    shows(await start({ search: "", api: fakeApi([[/gaze\.bin$/, async () => new ArrayBuffer(64)]]) }), /shorter than announced/);
    shows(await start({ search: "", api: fakeApi([[/\/session$/, async (p, real) => ({ ...(await real()), t0_ns: "not-a-number" })]]) }), /does not understand/);
    return "nine failures shown in plain words";
  });

  await test("main: progress text is shown while loading", async () => {
    await closeShared();
    const texts = new Set();
    const text = document.querySelector("#overlay-text");
    const watch = new MutationObserver((records) => { for (const r of records) for (const n of r.addedNodes) texts.add(n.textContent); });
    watch.observe(text, { childList: true });
    const app = await start({ search: "", api: fakeApi([[/\/tracks$/, async (p, real) => { await sleep(250); return real(); }]]) });
    watch.disconnect();
    check(!app.error, app.error);
    const seen = [...texts].join(" | ");
    check(/Reading the recording information/.test(seen) && /\(0 of 5 parts\)/.test(seen) && /\(5 of 5 parts\)/.test(seen), `texts seen: ${seen}`);
    check(document.querySelector("#overlay").hidden && document.querySelector("#app").dataset.state === "ready", "overlay gone when ready");
    app.destroy();
    return `${texts.size} different texts`;
  });

  await test("main: ?t= opens at that time; the title carries the recording's name", async () => {
    await closeShared();
    const app = await start({ search: "?t=12.5" });
    check(app.ctx.clock.t === 12500, `clock at ${app.ctx.clock.t}`);
    const video = app.panels.video.video;
    await until(() => video.readyState >= 2, 20000, "the video did not load");
    check(near(video.currentTime, 12.5, 0.1), `the video opened at ${video.currentTime} s, not at 12.5 s`);
    await until(() => app.panels.video.state().reason !== "before", 8000, "the overlay for the opening time (it follows the picture: the first frame shown may still be frame 0)");
    check(document.title === `${app.ctx.session.label} - GazeWake`, document.title);
    app.destroy();
    const again = await start({ search: "?t=oops" });
    check(again.ctx.clock.t === 0, "a bad t is ignored");
    again.destroy();
  });

  await test("main: a panel that cannot start leaves a plain note in its own box; everything else works", async () => {
    await closeShared();
    const app = await start({ search: "", panels: { tracks: () => { throw new Error("secret internal detail"); }, map: () => { throw new Error("boom"); } } });
    check(!app.error && app.ctx, "viewer must still open");
    const note = document.querySelector("#tracks-host .panel-error");
    check(note && /could not start/.test(note.textContent) && !/secret|boom|Error/.test(note.textContent), `note: ${note && note.textContent}`);
    check(document.querySelector("#panel-map .panel-error"), "map note");
    check(document.querySelector('[data-act="play"]') && document.querySelector(".sb-track input"), "transport and sidebar still there");
    check(/could not start/.test(document.querySelector("#statusline").textContent) || [...document.querySelectorAll(".tb-status li")].some((li) => /could not start/.test(li.textContent)), "reported in the status area");
    const t = app.ctx.clock.t;
    keydown("ArrowRight");
    check(app.ctx.clock.t > t, "keyboard still works");
    app.destroy();
  });

  await test("main: a panel file that is missing is reported in its own box, the rest works", async () => {
    await closeShared();
    const saved = PANEL_MODULES.lanes.file;
    PANEL_MODULES.lanes.file = "./no_such_panel.js";
    let app;
    try { app = await start({ search: "" }); } finally { PANEL_MODULES.lanes.file = saved; }
    check(!app.error && app.ctx, "viewer must still open");
    const note = document.querySelector("#lanes-host .panel-error");
    check(note && /eye-event lanes could not start/.test(note.textContent) && !/no_such_panel|import|module/i.test(note.textContent), `note: ${note && note.textContent}`);
    app.destroy();
  });

  await test("main: a video that cannot be loaded gives a plain message and a status entry; the rest keeps working", async () => {
    await closeShared();
    const app = await start({ search: "", api: fakeApi([[/\/session$/, async (p, real) => { const s = await real(); s.video.url = `video/${randomRid()}.mp4`; return s; }]]) });
    check(!app.error && app.ctx, "viewer must still open");
    const note = document.querySelector(".video-msg");
    await until(() => !note.hidden && note.classList.contains("is-error"), 15000, "no message about the video");
    check(/video/.test(note.textContent) && /[.]$/.test(note.textContent) && !/MEDIA_|Error/.test(note.textContent), `message: ${note.textContent}`);
    check([...document.querySelectorAll(".tb-status li.level-error")].some((li) => li.textContent === note.textContent), "also in the status area");
    app.ctx.clock.seek(5000);
    check(document.querySelector(".tp-video").textContent === "00:05.000" && document.querySelector('[data-act="play"]'), "the rest of the page still works");
    app.destroy();
  });

  await test("main: every panel gets mounted into its own box with (host, ctx) and resize() is called when the box changes size", async () => {
    await closeShared();
    const calls = {};
    const resizes = {};
    const panel = (name) => (host, ctx) => {
      calls[name] = { host: host.id, ok: !!(ctx.clock && ctx.view && ctx.bus && ctx.data && ctx.visible && ctx.fmt && ctx.api && ctx.session), size: host.getBoundingClientRect().width };
      resizes[name] = 0;
      return { resize() { resizes[name]++; }, destroy() { calls[name].destroyed = true; } };
    };
    const app = await start({ search: "", panels: { tracks: panel("tracks"), lanes: panel("lanes"), map: panel("map") } });
    await sleep(200);
    const hosts = Object.fromEntries(Object.entries(calls).map(([k, v]) => [k, v.host]));
    check(JSON.stringify(hosts) === '{"tracks":"tracks-host","lanes":"lanes-host","map":"panel-map"}', JSON.stringify(hosts));
    check(Object.values(calls).every((c) => c.ok && c.size > 100), "context incomplete or box has no width");
    check(app.ctx.visible.ids.length > 0, "visible ids set before the panels mount");
    const before = { ...resizes };
    app.panels.sidebar.setCollapsed(true);
    await sleep(250);
    check(resizes.tracks > before.tracks && resizes.map > before.map && resizes.lanes > before.lanes, `resize() must follow the box: ${JSON.stringify(before)} -> ${JSON.stringify(resizes)}`);
    app.destroy();
    check(Object.values(calls).every((c) => c.destroyed), "destroy() reaches every panel");
    return "ok";
  });

  await test("main: with no temperature track the hottest-minute button is disabled; with no values it explains", async () => {
    await closeShared();
    const noTemp = fakeApi([
      [/\/session$/, async (p, real) => { const s = await real(); s.tracks = s.tracks.filter((t) => !/temp/i.test(t.id + t.label)); return s; }],
    ]);
    let app = await start({ search: "", api: noTemp });
    const hot = document.querySelector(".sb-hot");
    check(hot.disabled && /no temperature track/.test(hot.title), "disabled with an explanation");
    check(app.ctx.visible.ids.join() === "emp_hr_bpm", `default without temperature: ${app.ctx.visible.ids.join()}`);
    app.destroy();
    const allNaN = fakeApi([[/\/tracks$/, async (p, real) => { const t = await real(); t.atmo_temp_c.v = t.atmo_temp_c.v.map(() => null); return t; }]]);
    app = await start({ search: "", api: allNaN });
    const status = listen(app.ctx.bus, "status");
    const t = app.ctx.clock.t;
    document.querySelector(".sb-hot").click();
    check(status.seen.some((s) => s.level === "warn" && /no hottest minute/.test(s.text)) && app.ctx.clock.t === t, "warning and no seek");
    status.stop();
    app.destroy();
  });

  await test("main: a recording without walk and route: no shading, no route request, hottest minute searches the whole recording", async () => {
    await closeShared();
    const asked = [];
    const bare = fakeApi([
      [/\/session$/, async (p, real) => ({ ...(await real()), walk: null, route: null })],
      [/\/route$/, async (p, real) => { asked.push(p); return real(); }],
    ]);
    const app = await start({ search: "", api: bare });
    check(!app.error && app.ctx.data.route === null && asked.length === 0, `route should be null and never requested (${asked.length} requests)`);
    check(document.querySelector(".scrub-walk").hidden, "no walk -> no shaded span");
    document.querySelector(".sb-hot").click();
    check(app.ctx.clock.t === 40000, `whole-recording search should start at the first maximum, clock at ${app.ctx.clock.t}`);
    app.destroy();
  });

  await test("layout: no page scroll, panels inside the window and not overlapping (current window size)", async () => {
    await calm();
    const w = window.innerWidth;
    const h = window.innerHeight;
    // the app container, not the whole document: this test page carries extra harness elements (the real page is checked by tools/e2e.py)
    const appBox = document.querySelector("#app");
    const minHeight = parseFloat(getComputedStyle(appBox).minHeight) || 0;        // below this the PAGE scrolls (by design): the app is never squeezed
    const scrolls = h < minHeight;
    check(appBox.scrollWidth <= w && (scrolls ? appBox.scrollHeight <= minHeight + 1 : appBox.scrollHeight <= h), `the app scrolls: ${appBox.scrollWidth}x${appBox.scrollHeight} in ${w}x${h} (minimum height ${minHeight})`);
    const bottomLimit = scrolls ? minHeight + 0.5 : h + 0.5;
    const boxes = ["#sidebar", "#panel-video", "#panel-map", "#panel-tracks", "#transport", "#statusline"].map((s) => [s, document.querySelector(s).getBoundingClientRect()]);
    for (const [name, r] of boxes) check(r.left >= -0.5 && r.top >= -0.5 && r.right <= w + 0.5 && r.bottom <= bottomLimit && r.width > 40 && r.height > 10, `${name} outside the window: ${JSON.stringify(r)}`);
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const [na, a] = boxes[i];
      const [nb, b] = boxes[j];
      const overlap = Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
      check(!overlap, `${na} overlaps ${nb}`);
    }
    const transport = document.querySelector("#transport").getBoundingClientRect();
    check(transport.height < 140, `transport bar is ${transport.height.toFixed(0)} px high`);
    const video = document.querySelector("#panel-video").getBoundingClientRect();
    check(video.width >= 300 && video.height >= 200, `video panel only ${video.width.toFixed(0)}x${video.height.toFixed(0)}`);
    check(document.querySelector("#tracks-host").getBoundingClientRect().height >= 100, "track area too small");
    return `window ${w}x${h}${scrolls ? " (lower than the page minimum: the page scrolls)" : ""}, transport ${transport.height.toFixed(0)} px, video panel ${video.width.toFixed(0)}x${video.height.toFixed(0)}`;
  });

  await test("layout: the colour scheme follows the system (variables switch)", async () => {
    await calm();
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const bg = getComputedStyle(document.body).backgroundColor;
    check(dark ? bg !== "rgb(255, 255, 255)" : bg === "rgb(255, 255, 255)", `scheme dark=${dark}, background ${bg}`);
    return `${dark ? "dark" : "light"} scheme, background ${bg}`;
  });
}

async function drawerTests() {
  const PROBE = "../selftest/drawer_probe.js";
  const TABS = [{ id: "probe", label: "Probe", module: PROBE }, { id: "bad", label: "Bad", module: "../selftest/no_such_tool.js" }];
  const withTabs = (extra = {}) => start({ search: "", panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs: TABS }) }, ...extra });
  const cols = () => getComputedStyle(document.querySelector("#app")).gridTemplateColumns.split(" ").length;
  const width = (sel) => document.querySelector(sel).getBoundingClientRect().width;
  const boxesDisjoint = () => {
    const names = ["#sidebar", "#panel-video", "#panel-map", "#panel-tracks", "#analysis", "#transport"];
    const rects = names.filter((n) => !document.querySelector(n).hidden).map((n) => [n, document.querySelector(n).getBoundingClientRect()]);
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
      const [na, a] = rects[i], [nb, b] = rects[j];
      check(!(Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1), `${na} overlaps ${nb}`);
    }
  };

  await test("analysis: with no tools installed the drawer stays closed, the side panel offers nothing and M does nothing", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    const app = await start({ search: "", panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs: [] }) } });          // an explicit empty list: the real page now has tools
    check(!app.error && app.ctx.analysis && app.ctx.analysis.count === 0 && !app.ctx.analysis.isOpen, "ctx.analysis must exist, empty and closed");
    check(document.querySelector("#analysis").hidden && document.querySelector("#app").dataset.analysis === "closed", "drawer hidden");
    check(document.querySelector(".sb-more").hidden, "nothing offered in the side panel");
    keydown("m");
    await sleep(60);
    check(!app.ctx.analysis.isOpen && document.querySelector("#analysis").hidden, "M must not open an empty drawer");
    app.destroy();
  });

  await test("analysis: opens and closes (button, M, close button, Escape), takes its own column, nothing overlaps, focus goes back", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    window.__probe = [];
    const app = await withTabs();
    const { analysis } = app.ctx;
    check(analysis.count === 2 && !analysis.isOpen, "two tabs, closed");
    const button = document.querySelector(".sb-analysis");
    check(!button.hidden && !document.querySelector(".sb-more").hidden, "the side panel offers the analysis tools");
    const mainBefore = width(".main");
    button.focus();
    button.click();
    await until(() => analysis.isOpen && window.__probe.includes("show"), 4000, "drawer did not open and show the first tab");
    check(document.querySelector("#app").dataset.analysis === "open" && !document.querySelector("#analysis").hidden, "open state");
    check(cols() === 3, `the page grid has ${cols()} columns, expected 3`);
    check(width("#analysis") >= 300 && width("#analysis") <= 560, `drawer ${width("#analysis").toFixed(0)} px wide`);
    check(width(".main") < mainBefore - 250, "the main area gives way to the drawer");
    boxesDisjoint();
    const tab = document.querySelector("#an-tab-probe");
    check(tab.getAttribute("role") === "tab" && tab.getAttribute("aria-selected") === "true" && document.querySelector("#an-panel-probe").getAttribute("role") === "tabpanel", "aria roles");
    check(document.querySelector("#an-panel-probe").textContent === "probe tab" && window.__probe.filter((x) => x === "mount").length === 1, "tab loaded once, on first show");
    keydown("Escape", {}, document.activeElement);
    await sleep(60);
    check(!analysis.isOpen && document.querySelector("#analysis").hidden && width("#analysis") === 0, "Escape closes (the column collapses)");
    check(window.__probe.includes("hide") && document.activeElement === button, "tab told to hide; focus back on the button");
    keydown("m");
    await until(() => analysis.isOpen, 2000, "M opens");
    keydown("m");
    await until(() => !analysis.isOpen, 2000, "M closes");
    analysis.open();
    document.querySelector(".an-close").click();
    check(!analysis.isOpen, "close button");
    check(window.__probe.filter((x) => x === "mount").length === 1, "the tab is not mounted again");
    app.destroy();
    check(window.__probe.includes("destroy"), "destroy reaches the tab");
  });

  await test("analysis: keys are ignored while typing; a tab that cannot be loaded leaves a plain note; arrow keys move between tabs", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    window.__probe = [];
    const app = await withTabs();
    const { analysis } = app.ctx;
    const input = document.createElement("input");
    input.type = "text";
    document.body.appendChild(input);
    input.focus();
    keydown("m", {}, input);
    await sleep(60);
    check(!analysis.isOpen, "typing an m in a text box must not toggle the drawer");
    input.remove();
    analysis.open("bad");
    await until(() => document.querySelector("#an-panel-bad .an-note-error"), 4000, "no plain note for the missing tool");
    const text = document.querySelector("#an-panel-bad").textContent;
    check(/could not start/.test(text) && !/no_such_tool|Error|import/i.test(text), `note: ${text}`);
    check([...document.querySelectorAll(".tb-status li")].some((li) => /could not start/.test(li.textContent)) || /could not start/.test(document.querySelector("#statusline").textContent), "reported in the status area");
    check(document.querySelector("#an-panel-probe").hidden && !document.querySelector("#an-panel-bad").hidden, "only the chosen tab is shown");
    document.querySelector("#an-tab-bad").focus();
    keydown("ArrowLeft", {}, document.activeElement);
    await until(() => document.querySelector("#an-tab-probe").getAttribute("aria-selected") === "true", 2000, "ArrowLeft selects the previous tab");
    keydown("ArrowRight", {}, document.activeElement);
    await until(() => document.querySelector("#an-tab-bad").getAttribute("aria-selected") === "true", 2000, "ArrowRight selects the next tab");
    check(document.querySelector("#an-tab-bad").tabIndex === 0 && document.querySelector("#an-tab-probe").tabIndex === -1, "roving tab index");
    app.destroy();
  });

  await test("analysis: the last tab and the open state are remembered (choices only), and the key repeat does not flip it", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    window.__probe = [];
    let app = await withTabs();
    app.ctx.analysis.open("bad");
    await until(() => app.ctx.analysis.tab === "bad", 2000, "tab");
    check(JSON.stringify(api.prefs.get("analysis", null)) === JSON.stringify({ open: true, tab: "bad" }), `stored ${JSON.stringify(api.prefs.get("analysis", null))}`);
    app.destroy();
    app = await withTabs();
    check(app.ctx.analysis.isOpen && app.ctx.analysis.tab === "bad", "opens again on the same tab");
    keydown("m", { repeat: true });
    keydown("m", { repeat: true });
    await sleep(60);
    check(app.ctx.analysis.isOpen, "repeated key events are ignored");
    app.ctx.analysis.close();
    check(JSON.stringify(api.prefs.get("analysis", null)) === JSON.stringify({ open: false, tab: "bad" }), "closed state stored");
    app.destroy();
    api.prefs.remove("analysis");
  });

  // ---- phase 0: the tab gate (a tab that names a feature is shown only when the session JSON lists it)
  const withFeatures = (features, tabs, extra = {}) => {
    const handlers = features === undefined
      ? [[/\/session$/, async (p, real) => { const { features: dropped, ...legacy } = await real(); return legacy; }]]      // a session without the list (the mock server has none; so has an older server)
      : [[/\/session$/, async (p, real) => ({ ...(await real()), features })]];
    return start({ search: "", api: fakeApi(handlers), ...(tabs ? { panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs }) } } : {}), ...extra });
  };
  const tabIds = () => [...document.querySelectorAll("#analysis .an-tab")].map((t) => t.id.replace("an-tab-", "")).join(",");
  const GATED = [{ id: "plain", label: "Plain", module: PROBE }, { id: "needs-x", label: "Needs X", module: PROBE, feature: "x_feature" }, { id: "needs-y", label: "Needs Y", module: PROBE, feature: "y_feature" }];

  await test("analysis (phase 0): a tab with a feature key is hidden when session.features lacks it and shown when it has it; a tab without the key is always shown", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    window.__probe = [];
    const cases = [[[], "plain"], [["x_feature"], "plain,needs-x"], [["y_feature"], "plain,needs-y"], [["other", "y_feature", "x_feature"], "plain,needs-x,needs-y"]];
    for (const [features, want] of cases) {
      const app = await withFeatures(features, GATED);
      check(!app.error && app.ctx.analysis.count === want.split(",").length, `features ${JSON.stringify(features)}: ${app.ctx.analysis.count} tabs`);
      check(app.ctx.analysis.tabs.join(",") === want && tabIds() === want, `features ${JSON.stringify(features)}: shown ${app.ctx.analysis.tabs.join(",")} / ${tabIds()}, expected ${want}`);
      for (const hidden of GATED.map((t) => t.id).filter((id) => !want.split(",").includes(id))) check(!document.querySelector(`#an-tab-${hidden}`) && !document.querySelector(`#an-panel-${hidden}`), `the hidden tab ${hidden} has left nothing in the page`);
      app.destroy();
    }
    return "4 lists";
  });

  await test("analysis (phase 0): a session without a features list (or with one that is not a list) shows the tabs as before", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    for (const features of [undefined, "x_feature", null, { x_feature: true }]) {
      const app = await withFeatures(features, GATED);
      check(!app.error && tabIds() === "plain,needs-x,needs-y", `features ${JSON.stringify(features)}: ${tabIds()}`);
      app.destroy();
    }
    const real = await withFeatures(undefined, null);                                       // the real tabs, a legacy session: every tab of today (the Areas tab too)
    check(!real.error && real.ctx.analysis.tabs.join(",") === "metrics,gaze,alignment,aoi,stats,clap,survey,stimulus,live,voice,face", `legacy session, real tabs: ${real.ctx.analysis.tabs.join(",")}`);
    real.destroy();
    check(visibleTabs(GATED, {}).length === 3 && visibleTabs(GATED, undefined).length === 3 && visibleTabs(GATED, { features: [] }).length === 1, "visibleTabs on its own");
    check(visibleTabs(GATED, { features: ["x_feature"] }) !== GATED && visibleTabs(GATED, {}) !== GATED, "visibleTabs never hands back the list it was given");
  });

  await test("analysis (phase 0): the real tabs name the features that the server lists (Metrics and Gaze: metrics, Alignment: alignment, Areas: aoi); a module that did not load leaves no tab", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    check(REAL_TABS.map((t) => `${t.id}:${t.feature}`).join(",") === "metrics:metrics,gaze:metrics,alignment:alignment,aoi:aoi,stats:stats,clap:clap_sync,survey:survey,stimulus:stimulus,live:live,voice:voice,face:face", `the tabs are ${REAL_TABS.map((t) => `${t.id}:${t.feature}`).join(",")}`);
    const cases = [[["alignment", "compare", "metrics"], "metrics,gaze,alignment"], [["alignment", "compare", "metrics", "aoi"], "metrics,gaze,alignment,aoi"], [["aoi"], "aoi"], [["compare", "metrics"], "metrics,gaze"], [["alignment", "compare"], "alignment"], [["compare"], ""], [[], ""]];
    for (const [features, want] of cases) {
      const app = await withFeatures(features, null);
      check(!app.error && app.ctx.analysis.tabs.join(",") === want && tabIds() === want, `server lists ${JSON.stringify(features)}: tabs ${app.ctx.analysis.tabs.join(",") || "none"}, expected ${want || "none"}`);
      check(document.querySelector(".sb-analysis").hidden === !want, `the side panel offers the analysis tools only when there is a tab (${want || "none"})`);
      app.destroy();
    }
    return "a failed Metrics module hides Metrics and Gaze, a failed Alignment module hides Alignment";
  });

  await test("analysis (phase 0): a hidden tab cannot be opened by name or by the remembered choice; with every tab hidden the drawer stays closed", async () => {
    await closeShared();
    api.prefs.set("analysis", { open: false, tab: "needs-x" });
    window.__probe = [];
    let app = await withFeatures([], GATED);
    check(app.ctx.analysis.tabs.join(",") === "plain", "only the plain tab");
    app.ctx.analysis.open("needs-x");
    await until(() => app.ctx.analysis.isOpen && app.ctx.analysis.tab === "plain" && window.__probe.includes("show"), 4000, "asking for a hidden tab opens the first tab that is shown");
    check(window.__probe.filter((x) => x === "mount").length === 1 && !document.querySelector("#an-panel-needs-x"), "only the shown tab was loaded");
    app.ctx.analysis.close();
    check(JSON.stringify(api.prefs.get("analysis", null)) === JSON.stringify({ open: false, tab: "plain" }), `remembered: ${JSON.stringify(api.prefs.get("analysis", null))}`);
    app.destroy();
    api.prefs.set("analysis", { open: true, tab: "needs-y" });                              // the drawer was left open on a tab that is no longer there
    app = await withFeatures([], GATED);
    await until(() => app.ctx.analysis.isOpen && app.ctx.analysis.tab === "plain", 4000, "the drawer comes back open on the first tab that is shown");
    app.destroy();
    api.prefs.remove("analysis");
    app = await withFeatures([], GATED.slice(1));                                           // every tab names a feature the server does not list
    check(!app.error && app.ctx.analysis.count === 0 && !app.ctx.analysis.isOpen && document.querySelector(".sb-more").hidden, "no tab: no button, drawer closed");
    check(/No analysis tools are installed/.test(document.querySelector("#analysis").textContent), "a plain note in the drawer");
    keydown("m");
    await sleep(60);
    check(!app.ctx.analysis.isOpen && document.querySelector("#analysis").hidden, "M does nothing");
    app.destroy();
  });

  await test("sidebar (U5): the rule folds the side panel when the main column would be cramped; no jump at 1500 px", async () => {
    // worked out here from the page grid: side panel 300 px, drawer clamp(360px, 36vw, 540px), the rest is the main column
    const main = (W) => W - 300 - Math.min(540, Math.max(360, 0.36 * W));
    for (const W of [1093, 1280, 1366, 1499, 1500, 1580, 1600, 1920, 2560]) check(near(mainWidthWithBoth(W), main(W), 1e-9), `mainWidthWithBoth(${W}) = ${mainWidthWithBoth(W)}, the grid says ${main(W)}`);
    check(Math.round(main(1500)) === 660 && Math.round(main(1499)) === 659, "the numbers of the review: only 660 px of main column at exactly 1500 px (913 px at 1499 px, where the panel was already folded)");
    for (const W of [1093, 1280, 1366, 1499, 1500, 1579]) check(shouldFold(W), `${W} px: the main column would have only ${Math.round(main(W))} px: fold`);
    for (const W of [1580, 1600, 1920, 2560]) check(!shouldFold(W), `${W} px: the main column keeps ${Math.round(main(W))} px: no fold`);
    check(MIN_MAIN_PX >= 700 && MIN_MAIN_PX <= 800, `the smallest main column ${MIN_MAIN_PX} px`);
    for (let W = 1000; W <= 2600; W++) {                                      // whenever the side panel stays open, the main column has its room
      if (!shouldFold(W)) check(main(W) >= MIN_MAIN_PX, `${W} px: not folded but only ${main(W)} px left`);
    }
  });

  await test("sidebar (U5, U11): a drawer that comes back open after a reload folds the side panel at once, the buttons say what they do, and closing gives the panel back", async () => {
    await closeShared();
    api.prefs.set("analysis", { open: true, tab: "probe" });
    api.prefs.remove("sidebar");
    window.__probe = [];
    const app = await withTabs();
    try {
      const sidebar = document.querySelector("#sidebar");
      const analysisButton = document.querySelector(".sb-analysis");
      const toggle = sidebar.querySelector(".sb-toggle");
      const narrow = window.innerWidth - 300 - Math.min(540, Math.max(360, 0.36 * window.innerWidth)) < MIN_MAIN_PX;     // from the grid, not from the code
      check(app.ctx.analysis.isOpen, "the drawer was restored open");
      check(sidebar.dataset.collapsed === String(narrow) && toggle.getAttribute("aria-expanded") === String(!narrow), `restored open in a ${window.innerWidth} px window: collapsed ${sidebar.dataset.collapsed}, expected ${narrow}`);
      check(api.prefs.get("sidebar") === "open", "the fold is not saved");
      check(analysisButton.getAttribute("aria-expanded") === "true" && analysisButton.textContent === "Close the analysis tools (M)", `the button while the drawer is open: ${analysisButton.getAttribute("aria-expanded")} / ${analysisButton.textContent}`);
      check(analysisButton.getAttribute("aria-controls") === "analysis", "the button names what it controls");
      app.ctx.analysis.close();
      check(sidebar.dataset.collapsed === "false" && analysisButton.getAttribute("aria-expanded") === "false" && analysisButton.textContent === "Open the analysis tools (M)", `closed: ${sidebar.dataset.collapsed} / ${analysisButton.textContent}`);
      app.ctx.analysis.open();
      check(sidebar.dataset.collapsed === String(narrow) && analysisButton.textContent === "Close the analysis tools (M)", "opened again");
      // the person opens the panel by hand while the drawer is open: a change of the window must not fold it again
      if (narrow) {
        toggle.click();
        check(sidebar.dataset.collapsed === "false", "opened by hand");
        window.dispatchEvent(new Event("resize"));
        check(sidebar.dataset.collapsed === "false", "a resize leaves a panel the person opened by hand alone");
        app.ctx.analysis.close();
        app.ctx.analysis.open();
        check(sidebar.dataset.collapsed === "true", "after closing and opening the drawer the rule applies again");
      }
    } finally { app.destroy(); api.prefs.remove("analysis"); api.prefs.remove("sidebar"); }
  });

  await test("analysis (U11): a click on a tab moves the focus to that tab (the page keeps a mouse press off buttons), so the focus ring and the selected tab agree", async () => {
    await closeShared();
    api.prefs.remove("analysis");
    window.__probe = [];
    const app = await withTabs();
    try {
      app.ctx.analysis.open("probe");
      await until(() => document.querySelector("#an-panel-probe").textContent === "probe tab", 3000, "probe tab");
      const probe = document.querySelector("#an-tab-probe"), bad = document.querySelector("#an-tab-bad");
      probe.focus();
      const mouse = (el) => { el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 })); el.click(); };        // as a real click: the page cancels the press, the click follows
      mouse(bad);
      await until(() => bad.getAttribute("aria-selected") === "true", 2000, "the clicked tab is selected");
      check(document.activeElement === bad, `the focus stays on ${document.activeElement && document.activeElement.id} although '${bad.id}' was clicked`);
      mouse(probe);
      await until(() => probe.getAttribute("aria-selected") === "true", 2000, "back to the first tab");
      check(document.activeElement === probe, "and back again");
    } finally { app.destroy(); api.prefs.remove("analysis"); }
  });

  await test("selection: ctx.selection follows the 'select' events (copy semantics, cleared by a null span, listeners)", async () => {
    await closeShared();
    const app = await start({ search: "" });
    const { bus, selection } = app.ctx;
    check(selection.get() === null, "nothing selected at the start");
    let fired = 0;
    const fn = () => { fired++; };
    selection.on(fn);
    bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 1000, t1_ms: 5000, source: "tracks" } }));
    const s = selection.get();
    check(s && s.t0_ms === 1000 && s.t1_ms === 5000 && s.source === "tracks" && fired === 1, `selection ${JSON.stringify(s)}, fired ${fired}`);
    s.t0_ms = -5;
    check(selection.get().t0_ms === 1000, "get() returns a copy");
    bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 2000, t1_ms: 2000, source: "annotations" } }));
    check(selection.get().t1_ms === 2000 && fired === 2, "a point annotation is a zero-length selection");
    bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: null, t1_ms: null } }));
    check(selection.get() === null && fired === 3, "a null span clears the selection");
    selection.off(fn);
    bus.dispatchEvent(new CustomEvent("select", { detail: { t0_ms: 1, t1_ms: 2 } }));
    check(fired === 3, "off() removes the listener");
    app.destroy();
  });

  await test("data:reload: tracks and route are fetched again and replaced IN PLACE; data:reloaded follows", async () => {
    await closeShared();
    let tracksCalls = 0, routeCalls = 0;
    const app = await start({ search: "", api: fakeApi([
      [/\/tracks$/, async (p, real) => { const d = await real(); if (++tracksCalls > 1) for (const k of Object.keys(d)) d[k].v = d[k].v.map((x) => (x === null ? null : x + 100)); return d; }],
      [/\/route$/, async (p, real) => { const d = await real(); if (++routeCalls > 1) d.lat = d.lat.map((x) => x + 0.01); return d; }],
    ]) });
    check(!app.error, "opened");
    const { bus, data, session } = app.ctx;
    const id = session.tracks[0].id;
    const objectBefore = data.tracks[id], routeBefore = data.route;
    const before = objectBefore.v.find((x) => Number.isFinite(x)), lat0 = routeBefore.lat[0];
    const seen = listen(bus, "data:reloaded");
    bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true, route: true } }));
    await until(() => seen.seen.length === 1, 4000, "data:reloaded did not come");
    check(data.tracks[id] === objectBefore && data.route === routeBefore, "the objects panels hold must stay the same ones");
    check(near(objectBefore.v.find((x) => Number.isFinite(x)), before + 100, 1e-6), "track values replaced");
    check(near(routeBefore.lat[0], lat0 + 0.01, 1e-9), "route replaced");
    check(seen.seen[0].tracks === true && seen.seen[0].route === true, "detail says what was reloaded");
    bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true } }));
    await until(() => seen.seen.length === 2, 4000, "second reload");
    check(routeCalls === 2 && tracksCalls === 3, `route fetched ${routeCalls}x, tracks ${tracksCalls}x: only what was asked for is fetched`);
    seen.stop();
    app.destroy();
  });

  await test("data:reload: a failure is a plain message and leaves the data as they were", async () => {
    await closeShared();
    let calls = 0;
    const app = await start({ search: "", api: fakeApi([[/\/tracks$/, async (p, real) => { if (++calls > 1) throw new api.ApiError("The signals could not be read. Try again."); return real(); }]]) });
    const { bus, data, session } = app.ctx;
    const id = session.tracks[0].id;
    const keep = Array.from(data.tracks[id].v);
    const status = listen(bus, "status");
    bus.dispatchEvent(new CustomEvent("data:reload", { detail: { tracks: true } }));
    await until(() => status.seen.some((s) => /could not be read/.test(s.text)), 4000, "plain message");
    check(JSON.stringify(Array.from(data.tracks[id].v)) === JSON.stringify(keep), "data unchanged after the failure");
    status.stop();
    app.destroy();
  });

  await test("features: the side panel shows the link to the comparison only when the server lists that feature", async () => {
    await closeShared();
    let app = await start({ search: "" });
    check(document.querySelector(".sb-compare").hidden, "hidden without the feature");
    app.destroy();
    app = await start({ search: "", api: fakeApi([[/\/session$/, async (p, real) => ({ ...(await real()), features: ["compare"] })]]) });
    const link = document.querySelector(".sb-compare");
    check(!link.hidden && link.getAttribute("href") === `compare?rid=${app.ctx.session.rid}` && !document.querySelector(".sb-more").hidden, `link shown and leading back to this recording: ${link.getAttribute("href")}`);
    app.destroy();
  });
}

async function incidentTests() {
  await test("main: no content-security-policy violations and no uncaught errors during the checks", async () => {
    await sleep(100);
    const mine = incidents.filter((i) => i.own);
    check(mine.length === 0, `${mine.length} incidents: ${[...new Set(mine.map((i) => i.text))].slice(0, 4).join(" | ")}`);
    const others = [...new Set(incidents.filter((i) => !i.own).map((i) => i.text))];
    return others.length ? `NOTE: ${others.length} uncaught error(s) inside other parts' files: ${others.slice(0, 2).join(" | ")}` : "none";
  });
}

// ---------------------------------------------------------------- 10. defects found by the review (each check fails on the version before the fix)

/** Makes the MOCK server misbehave (tools/serve_mock.py): {video: "500"}, {put: "404"}, {stale: true} ... */
async function mockControl(changes) {
  const r = await fetch(api.url("api/mock/control"), { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes) });
  if (!r.ok) throw new Error(`the mock server did not take ${JSON.stringify(changes)} (${r.status})`);
}

/** CSS rules written for Windows high contrast ("forced colors"): the selectors of every rule inside a forced-colors media block. */
function forcedColorSelectors() {
  const out = [];
  const walk = (rules) => {
    for (const r of rules) {
      if (r.cssRules && r.media && /forced-colors/.test(r.media.mediaText || r.conditionText || "")) for (const q of r.cssRules) out.push(q.selectorText || "");
      else if (r.cssRules) walk(r.cssRules);
    }
  };
  for (const sheet of document.styleSheets) { try { walk(sheet.cssRules); } catch { /* a sheet of another origin */ } }
  return out.join(" | ");
}

async function fixTests() {
  // ---------------------------------------------------------------- F01: the lanes and the annotation lane are never cut off
  await test("layout (F01): the annotation lane with its buttons is whole at window heights from 600 px; in a lower window the app keeps its minimum height (the page scrolls)", async () => {
    const { panels } = await calm();
    const app = document.querySelector("#app");
    const lanesHost = document.querySelector("#lanes-host");
    check(getComputedStyle(lanesHost).scrollbarWidth !== "none", "the lanes area must not hide a scroll bar that nobody can use");
    const problems = [];
    const seen = [];
    try {
      for (const [w, h] of [[1366, 600], [1280, 592], [1536, 740], [1280, 720], [1093, 614], [1470, 900]]) {
        app.style.height = `${h}px`;
        app.style.width = `${w}px`;
        await sleep(250);
        const panel = document.querySelector("#panel-tracks").getBoundingClientRect();
        const lane = document.querySelector(".gw-lane-ann");
        const head = lane.querySelector(".gw-ann-head").getBoundingClientRect();
        const buttons = [...lane.querySelectorAll("button")].filter((b) => !b.hidden);
        const labelOf = (b) => b.textContent.trim();
        for (const b of buttons) {
          const r = b.getBoundingClientRect();
          if (!(r.top >= panel.top - 0.5 && r.bottom <= panel.bottom + 0.5)) problems.push(`${w}x${h}: button "${labelOf(b)}" is cut off at the bottom (${Math.round(r.bottom)} > ${Math.round(panel.bottom)})`);
          if (!(r.left >= head.left - 0.5 && r.right <= head.right + 0.5)) problems.push(`${w}x${h}: button "${labelOf(b)}" sticks out of the lane header (${Math.round(r.right)} > ${Math.round(head.right)})`);
        }
        const l = lane.getBoundingClientRect();
        if (l.bottom > panel.bottom + 0.5) problems.push(`${w}x${h}: the annotation lane ends at ${Math.round(l.bottom)}, below its panel (${Math.round(panel.bottom)})`);
        if (lanesHost.scrollHeight > lanesHost.clientHeight + 1) problems.push(`${w}x${h}: the lanes area hides ${lanesHost.scrollHeight - lanesHost.clientHeight} px of its content`);
        const tracksCanvas = document.querySelector("#tracks-host canvas").getBoundingClientRect();
        const plot = document.querySelector(".gw-lane-plot").getBoundingClientRect();
        if (Math.abs(tracksCanvas.left - plot.left) > 1 || Math.abs(tracksCanvas.width - plot.width) > 1) problems.push(`${w}x${h}: the lanes and the signal tracks do not share one time axis (${plot.left}+${plot.width} vs ${tracksCanvas.left}+${tracksCanvas.width})`);
        const need = parseFloat(getComputedStyle(app).minHeight);
        const realHeight = app.getBoundingClientRect().height;
        if (Math.abs(realHeight - Math.max(h, need)) > 1) problems.push(`${w}x${h}: the app is ${Math.round(realHeight)} px high, expected ${Math.max(h, need)}`);
        seen.push(`${w}x${h}`);
      }
      // a window lower than the page's minimum: the page itself scrolls and nothing is cut
      app.style.height = "420px";
      app.style.width = "1300px";
      await sleep(250);
      const minHeight = parseFloat(getComputedStyle(app).minHeight);
      check(minHeight > 420 && app.getBoundingClientRect().height >= minHeight - 1, `in a very low window the app keeps its minimum height (${minHeight}), it is ${app.getBoundingClientRect().height}`);
      const lane = document.querySelector(".gw-lane-ann").getBoundingClientRect(), panel = document.querySelector("#panel-tracks").getBoundingClientRect();
      if (lane.bottom > panel.bottom + 0.5) problems.push(`420 px: the annotation lane is cut off (${Math.round(lane.bottom)} > ${Math.round(panel.bottom)})`);
    } finally {
      app.style.height = "";
      app.style.width = "";
      await sleep(150);
    }
    check(!problems.length, problems.slice(0, 4).join("; "));
    return `no cut-off at ${seen.join(", ")}; a 420 px window keeps the page's minimum height`;
  });

  await test("layout (F12): the stylesheets have rules for Windows high contrast (pressed buttons, scrub bar, annotations stay visible without colours)", () => {
    const rules = forcedColorSelectors();
    for (const need of ['.tool[aria-pressed="true"]', ".scrub-fill", ".scrub-thumb", ".gw-ann"]) check(rules.includes(need), `no forced-colors rule for ${need}`);
    return "rules for pressed buttons, scrub bar and annotations";
  });

  // ---------------------------------------------------------------- F03: the overlay follows the picture
  await test("overlay (F03): after a seek the dot stays with the picture that is showing until the browser shows the new frame", async () => {
    const app = await calm();
    const { ctx, panels } = app;
    const { clock, data } = ctx;
    const canvas = panels.video.canvas;
    panels.video.setTrail(false);
    const candidates = pickFrames(ctx, (x) => x.worn === 1 && !x.inFix, 14, 120);
    check(candidates.length >= 6, "not enough frames with a gaze dot");
    let best = null;
    for (const a of candidates) for (const b of candidates) {
      const d = Math.hypot((a.e.fx - b.e.fx) * canvas.width, (a.e.fy - b.e.fy) * canvas.height);
      if (!best || d > best.d) best = { a, b, d };
    }
    check(best.d > 60, `the two frames should have dots far apart (${best.d.toFixed(0)} px)`);
    const { a, b } = best;
    await seekAndShow(app, data.world[a.frame] + 0.3);
    check(shownFrame(app) === a.frame && alphaAt(canvas, a.e.fx * canvas.width, a.e.fy * canvas.height) > 0, "set-up: the dot of frame A is showing");
    clock.seek(data.world[b.frame] + 0.3);                                     // the clock is at B at once ...
    check(frameIndexAt(data.world, clock.t) === b.frame, "the clock moved to frame B");
    check(shownFrame(app) === a.frame, "set-up: the picture still shows A (the browser has not decoded B yet)");
    check(alphaAt(canvas, a.e.fx * canvas.width, a.e.fy * canvas.height) > 0 && panels.video.state().i === a.e.j,
      `the dot must still be the one of the picture that is showing (A), not the one for the clock (B): state ${JSON.stringify(panels.video.state())}`);
    check(alphaAt(canvas, b.e.fx * canvas.width, b.e.fy * canvas.height) === 0, "no dot at the position of B while the picture still shows A");
    await until(() => shownFrame(app) === b.frame, 8000, "the picture to show frame B");   // ... the picture follows
    check(alphaAt(canvas, b.e.fx * canvas.width, b.e.fy * canvas.height) > 0 && panels.video.state().i === b.e.j, "once B is showing, its dot is drawn");
    return `A and B ${best.d.toFixed(0)} px apart: the dot waited for the picture`;
  });

  // ---------------------------------------------------------------- F07: why the video cannot be played
  await test("video (F07): a recording file that cannot be read shows the server's own sentence, not advice about the browser", async () => {
    await closeShared();
    await mockControl({ video: "500" });
    let app = null;
    try {
      // (a new address for the same file: the browser has the real one in its cache from the earlier tests and would not ask the server again)
      app = await start({ search: "", api: fakeApi([[/\/session$/, async (p, real) => { const s = await real(); s.video.url += `?unreadable=${Date.now()}`; return s; }]]) });
      check(!app.error && app.ctx, "the viewer must still open");
      const note = document.querySelector(".video-msg");
      await until(() => !note.hidden && note.classList.contains("is-error"), 20000, "no message about the video");
      check(/drive still connected/.test(note.textContent) && !/Edge or Chrome/.test(note.textContent), `message: ${note.textContent}`);
      check([...document.querySelectorAll(".tb-status li.level-error")].some((li) => li.textContent === note.textContent), "also in the status area");
    } finally {
      await mockControl({ video: "ok" });
      if (app) app.destroy();
    }
  });

  await test("video (F07): when the server delivers the file fine but the browser cannot play it, the codec advice is shown", async () => {
    await closeShared();
    const app = await start({ search: "", api: fakeApi([[/\/session$/, async (p, real) => { const s = await real(); s.video.url = s.gaze.url; return s; }]]) });    // some bytes that are no video
    try {
      const note = document.querySelector(".video-msg");
      await until(() => !note.hidden && note.classList.contains("is-error"), 20000, "no message about the video");
      check(/cannot play this video/.test(note.textContent), `message: ${note.textContent}`);
    } finally { app.destroy(); }
  });

  await test("api (F07): whyNotDelivered asks the server once for the first byte and passes its sentence on", async () => {
    check(typeof api.whyNotDelivered === "function", "api.whyNotDelivered does not exist");
    let seen = null;
    const sentence = "GazeWake could not read this recording. Is the drive still connected and the file still there?";
    const a = await withFetch(async (url, init) => { seen = init; return jsonResponse({ error: sentence }, 500); }, () => api.whyNotDelivered("video/abc.mp4"));
    check(a === sentence && seen.headers.Range === "bytes=0-0", `answer ${a}, headers ${JSON.stringify(seen && seen.headers)}`);
    check(await withFetch(async () => new Response(new Uint8Array(1), { status: 206 }), () => api.whyNotDelivered("video/abc.mp4")) === null, "a delivered file gives null");
    const stale = await withFetch(async () => new Response("Not Found", { status: 404 }), () => api.whyNotDelivered("video/abc.mp4"));
    check(/Close this tab and open GazeWake again/.test(stale) && /the video/.test(stale), `404: ${stale}`);
    const down = await withFetch(() => Promise.reject(new TypeError("Failed to fetch")), () => api.whyNotDelivered("video/abc.mp4"));
    check(/did not answer/.test(down) && /the video/.test(down), `no answer: ${down}`);
  });

  // ---------------------------------------------------------------- F13: a stop in the picture is announced
  await test("video (F13): a stalled picture shows 'Loading this part of the video' after a moment and hides it again; a short stop shows nothing; an error note stays", async () => {
    const app = await calm();
    const video = app.panels.video.video;
    const msg = document.querySelector(".video-msg");
    check(msg.hidden, "set-up: no note while the video plays");
    const stalled = (on) => { if (on) Object.defineProperty(video, "seeking", { configurable: true, get: () => true }); else delete video.seeking; };
    let everShown = false;
    const watch = new MutationObserver(() => { if (!msg.hidden) everShown = true; });
    watch.observe(msg, { attributes: true, attributeFilter: ["hidden"] });
    try {
      stalled(true); video.dispatchEvent(new Event("seeking")); await sleep(120); stalled(false); video.dispatchEvent(new Event("seeked"));
      await sleep(600);
      check(!everShown && msg.hidden, "a stop that is over within 120 ms must not show a note");
      stalled(true); video.dispatchEvent(new Event("waiting"));
      await sleep(200);
      check(msg.hidden, "not yet after 200 ms");
      await until(() => !msg.hidden, 1500, "the note about the stalled picture");
      check(/Loading this part of the video/.test(msg.textContent) && !msg.classList.contains("is-error"), `note: ${msg.textContent}`);
      stalled(false); video.dispatchEvent(new Event("playing"));
      check(msg.hidden, "the note goes away when the picture moves again");
      // an error note must not be overwritten or hidden by a stall
      msg.textContent = "ERROR NOTE"; msg.classList.add("is-error"); msg.hidden = false;
      stalled(true); video.dispatchEvent(new Event("waiting")); await sleep(700); stalled(false); video.dispatchEvent(new Event("playing"));
      check(!msg.hidden && msg.textContent === "ERROR NOTE", `the error note was changed: ${msg.textContent}`);
    } finally {
      watch.disconnect(); stalled(false);
      msg.classList.remove("is-error"); msg.hidden = true;
      video.dispatchEvent(new Event("seeked"));
    }
  });

  // ---------------------------------------------------------------- F11: the browser starts the video by itself
  await test("clock (F11): a video started by the browser (not by the clock) makes the clock play; an old 'play' event after pause() changes nothing", async () => {
    const app = await calm();
    const { clock } = app.ctx;
    const video = app.panels.video.video;
    clock.seek(5000);
    await sleep(150);
    check(!clock.playing, "set-up: paused");
    const playButton = document.querySelector('[data-act="play"]');
    await video.play();                                                       // not through the clock: as the browser does when a hidden tab is shown again
    await until(() => clock.playing, 2000, "the clock to notice that the video plays");
    check(playButton.getAttribute("aria-label") === "Pause", "the button says Pause");
    keydown(" ");
    check(!clock.playing && video.paused, "one press of Space pauses it");
    video.dispatchEvent(new Event("play"));                                   // a late event about something that is over
    check(!clock.playing, "a 'play' event while the video is paused must not start the clock");
  });

  // ---------------------------------------------------------------- F04: the hottest-minute span is not an annotation span
  await test("sidebar (F04): 'Jump to the hottest minute' announces its span with source 'sidebar'", async () => {
    await closeShared();
    const quiet = () => ({ resize() {}, destroy() {} });
    const app = await start({ search: "", panels: { tracks: quiet, lanes: quiet, map: quiet } });
    try {
      const picked = listen(app.ctx.bus, "select");
      const b = document.querySelector(".sb-hot");
      check(!b.disabled, "the mock has a temperature signal");
      b.click();
      picked.stop();
      check(picked.seen.length === 1 && picked.seen[0].source === "sidebar" && Number.isFinite(picked.seen[0].t0_ms), `select events: ${JSON.stringify(picked.seen)}`);
    } finally { app.destroy(); }
  });

  // ---------------------------------------------------------------- F05 / F15: shortcuts per physical key, no repeats
  await test("keyboard (F15): the shortcut helper maps a letter key to its Latin letter only when the layout has no Latin letter there", async () => {
    const { shortcutKey } = await import("../js/keys.js");
    check(shortcutKey({ key: "a", code: "KeyA" }) === "a" && shortcutKey({ key: "A", code: "KeyA" }) === "a", "Latin letters");
    check(shortcutKey({ key: "ф", code: "KeyA" }) === "a" && shortcutKey({ key: "Ф", code: "KeyA" }) === "a" && shortcutKey({ key: "п", code: "KeyG" }) === "g", "Russian layout");
    check(shortcutKey({ key: "α", code: "KeyA" }) === "a", "Greek layout");
    check(shortcutKey({ key: "a", code: "KeyQ" }) === "a" && shortcutKey({ key: "q", code: "KeyA" }) === "q", "French AZERTY: the letter on the key counts, not its place");
    check(shortcutKey({ key: "é", code: "Digit2" }) === "é" && shortcutKey({ key: "1", code: "Digit1" }) === "1" && shortcutKey({ key: "Delete", code: "Delete" }) === "Delete", "other keys unchanged");
    check(shortcutKey({ key: "ж", code: "Semicolon" }) === "ж" && shortcutKey({ key: "Dead", code: "KeyA" }) === "Dead" && shortcutKey({ key: "ф", code: "KeyA", isComposing: true }) === "ф", "no mapping without a letter key, for a dead key or while composing");
  });

  await test("keyboard (F15): A and G also work on a keyboard layout without Latin letters; Latin layouts keep their letters", async () => {
    await closeShared();
    const quiet = () => ({ resize() {}, destroy() {} });
    const app = await start({ search: "", panels: { tracks: quiet, lanes: quiet, map: quiet } });
    try {
      const added = listen(app.ctx.bus, "annotation:add");
      app.ctx.clock.seek(21000);
      check(keydown("ф", { code: "KeyA" }).defaultPrevented && added.seen.length === 1 && added.seen[0].t_ms === 21000, `Russian A: ${JSON.stringify(added.seen)}`);
      await sleep(120);
      check(keydown("Ф", { code: "KeyA", shiftKey: true }).defaultPrevented && added.seen.length === 2, "Russian Shift+A");
      keydown("ф", { code: "KeyA", repeat: true });
      check(added.seen.length === 2, "a held-down Russian A adds nothing more");
      keydown("a", { code: "KeyQ" });
      check(added.seen.length === 3, "AZERTY A (on the Q key) adds");
      keydown("q", { code: "KeyA" });
      check(added.seen.length === 3, "AZERTY Q (on the A key) adds nothing");
      const gaze = document.querySelector('[data-tool="gaze"]');
      const before = gaze.getAttribute("aria-pressed");
      keydown("п", { code: "KeyG" });
      check(gaze.getAttribute("aria-pressed") !== before, "Russian G switches the gaze");
      keydown("п", { code: "KeyG" });
      check(gaze.getAttribute("aria-pressed") === before, "and back");
      const text = Object.assign(document.createElement("input"), { type: "text" });
      document.body.append(text);
      try { check(!keydown("ф", { code: "KeyA" }, text).defaultPrevented && added.seen.length === 3, "typing a Russian letter in a text field is left alone"); } finally { text.remove(); }
      added.stop();
    } finally { app.destroy(); }
  });

  // ---------------------------------------------------------------- F14
  await test("transport (F14): the spoken name of every button starts with its visible text", async () => {
    await calm();
    const bad = [];
    for (const b of document.querySelectorAll(".tp-btn")) {
      const visible = b.querySelector("span").textContent.trim();
      const name = b.getAttribute("aria-label") || "";
      if (!name.toLowerCase().startsWith(visible.toLowerCase())) bad.push(`"${visible}" is named "${name}"`);
    }
    check(!bad.length, bad.join("; "));
  });

  await test("main (F14): the skip link is hidden while the page asks or loads; the message has the focus; the link is back when the viewer is open", async () => {
    await closeShared();
    const skip = document.querySelector(".skip-link");
    const [a, b] = [randomRid(), randomRid()];
    const choose = await start({ search: "", api: fakeApi([[/^api\/library$/, async () => [{ rid: a, label: "First walk", has_db: true }, { rid: b, label: "Second walk", has_db: false }]]]) });
    check(skip.hidden, "the skip link must not be reachable while the list of recordings is shown");
    check(document.activeElement === document.querySelector("#overlay-title"), `the first Tab must start at the message: focus is on ${document.activeElement && document.activeElement.tagName}`);
    choose.destroy();
    const open = await start({ search: "" });
    check(!skip.hidden, "the skip link is there when the viewer is open");
    open.destroy();
  });

  await test("format (F14): the local time with its UTC offset, as the server writes it", () => {
    const f = makeFmt(fakeSession("2026-10-25T00:30:00Z"));
    check(f.iso(0) === "2026-10-25T02:30:00+02:00" && f.iso(3600000) === "2026-10-25T02:30:00+01:00", `${f.iso(0)} / ${f.iso(3600000)}`);
    check(f.iso(250) === "2026-10-25T02:30:00.250+02:00", f.iso(250));
    check(makeFmt({ tz: "UTC", t0_ns: String(MS("2026-05-28T20:26:40Z")) }).iso(0) === "2026-05-28T20:26:40+00:00", "UTC");
    check(f.iso(NaN) === "", "nothing for nonsense");
  });

  await test("units (F14): one table of unit names for every part: degC is written as the degree sign and C", async () => {
    const { unitLabel, UNITS } = await import("../js/units.js");
    check(unitLabel("degC") === "°C" && unitLabel("bpm") === "bpm" && unitLabel("") === "" && unitLabel(undefined) === "" && unitLabel("toString") === "toString", "unitLabel");
    check(Object.isFrozen(UNITS), "the table is read-only");
  });

  await test("units (F14): the side panel shows the unit as people write it", async () => {
    const { ctx } = await calm();
    const shown = [...document.querySelectorAll(".sb-track")].find((l) => /Air temperature/.test(l.textContent));
    check(shown && shown.querySelector("small").textContent === "°C", "side panel");
    check(ctx.session.tracks.some((t) => t.unit === "degC"), "the mock sends the raw unit");
  });
}

// ---------------------------------------------------------------- run

async function main() {
  const started = performance.now();
  let fatal = null;
  try {
    await buildSkeleton();
    await apiTests();
    await dataTests();
    await clockTests();
    await viewTests();
    await overlayTests();
    await transportTests();
    await keyboardTests();
    await soundTests();
    await layoutTests();
    await sidebarTests();
    await mainTests();
    await fixTests();
    await drawerTests();
    await incidentTests();
  } catch (e) {
    fatal = e && e.message ? e.message : String(e);
    log(`FATAL: ${fatal}`);
  }
  await closeShared();
  const failed = results.filter((r) => !r.ok);
  const payload = {
    kind: "result", final: true, ok: !fatal && failed.length === 0 && results.length > 0, fatal, userAgent: navigator.userAgent,
    window: `${window.innerWidth}x${window.innerHeight}`, dpr: window.devicePixelRatio, seconds: Math.round((performance.now() - started) / 1000), tests: results,
  };
  log(`done: ${results.length - failed.length} passed, ${failed.length} failed`);
  await post(payload);
}

main().catch(async (e) => { await post({ kind: "result", final: true, ok: false, fatal: String(e && e.message || e), tests: results }).catch(() => {}); });
