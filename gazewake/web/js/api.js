// Talking to the local GazeWake server, and the few settings the page remembers.
// Every failure becomes an Error with a plain message (what went wrong, what to do). The Error also carries
// `status` (HTTP status, 0 = no answer) and `body` (the parsed JSON answer, if any) so that callers such as
// the annotation saver can react to a 409 (somebody saved in between) without parsing text.

// The page is always served below /t/<secret token>/ ; everything is addressed relative to that, at any path depth.
const found = location.pathname.match(/^\/t\/[^/]+\//);
export const base = found ? found[0] : null;

const WHAT = {
  library: "the list of recordings",
  session: "the recording information",
  world: "the video frame times",
  tracks: "the signal tracks",
  lanes: "the eye-event lanes",
  route: "the route",
  "gaze.bin": "the gaze data",
  annotations: "the annotations",
  alignment: "your time shifts",
  aoi: "your areas",
  "aoi.csv": "the area numbers",
  imported: "the imported areas",
  heatmap: "the area heat map",
  metrics: "the numbers",
  gazemap: "the gaze map",
  compare: "the comparison",
  "compare.csv": "the comparison",
  clap: "the clap search",
  "audio.aac": "the sound of the recording",
  stats: "the statistics",
  variables: "the list of measures",
  labels: "the labels of your marks",
  "tidy_long.csv": "the long table",
  "walks_wide.csv": "the wide table",
  "codebook.csv": "the codebook",
  "bundle.zip": "the zip file with the tables",
  physio: "the skin conductance and beat numbers",
  candidates: "the list of skin conductance and beat signals",
  eda: "the skin conductance numbers",
  ibi: "the beat-interval numbers",
  survey: "the survey",
  check: "the questionnaire check",
  "answers.csv": "the survey answers",
  "table_with_survey.csv": "the table with the survey answers",
  preview: "the import preview",
  commit: "the import",
  runs: "the stimulus runs",
  parts: "the log of the stimulus run",
  finish: "the end of the stimulus run",
  stimulus: "the stimulus settings of this recording",
  live: "the live input",
  poll: "the live values",
  sources: "the live source",
  record: "the live recording",
  sessions: "the recorded live sessions",
  rebuild: "the files of the recorded session",
  voice: "the voice add-on",
  face: "the face analysis",
  "face.csv": "the file of face estimates",
  "sound_estimates.csv": "the file of sound numbers",
};

export class ApiError extends Error {
  constructor(message, status = 0, body = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

/** The name of the thing a path fetches, for messages ("the signal tracks"). The path itself never appears in a message. */
function whatIs(path) {
  const parts = path.split("?")[0].split("/");
  if (/\.mp4$/i.test(parts[parts.length - 1])) return "the video";
  if (parts[parts.length - 1] === "preview" && parts[parts.length - 2] === "stimulus") return "the stimulus preview";      // (the "preview" of the area import and of the survey import is another thing)
  for (let i = parts.length - 1; i >= 0; i--) if (WHAT[parts[i]]) return WHAT[parts[i]];
  return "the data";
}

/** What a person must do when the server no longer knows this page: its secret address belongs to a GazeWake window that was closed or restarted. */
export const STALE_TEXT = "This GazeWake window was closed or restarted, so this page is out of date. Close this tab and open GazeWake again.";

/** True for an answer that means "this page is out of date" (404: unknown address, 403: refused). Reloading cannot help; only starting GazeWake again can. */
export function isStale(err) {
  return !!err && (err.status === 404 || err.status === 403);
}

export function url(path) {
  if (base === null) {
    throw new ApiError("This page was not opened from GazeWake's own address. Close it and start GazeWake again; it opens the right address by itself.");
  }
  return base + path;
}

function messageFor(status, body, what, saving) {
  if (status === 404) return `GazeWake could not find ${what}. ${STALE_TEXT}`;     // a 404 is worded here, where it is known what was asked for
  if (status === 403) return `GazeWake refused this request. ${STALE_TEXT}`;
  if (body && typeof body.error === "string" && body.error.trim()) return body.error.trim().slice(0, 400);
  if (status === 409) return "Someone saved a newer version in the meantime. Reload the page to see it.";
  if (status === 413) return "That is more data than GazeWake accepts in one go. Try again with less.";
  if (saving) {
    if (status >= 500) return `GazeWake had a problem saving ${what}. Check that the disk has room and the folder is still there, then try again.`;
    return `GazeWake could not save ${what} (code ${status}). Try again; if it happens again, restart GazeWake.`;
  }
  if (status >= 500) return `GazeWake had a problem reading ${what}. Check that the recording file is still where it was and not open in another program, then reload this page.`;
  return `GazeWake could not load ${what} (code ${status}). Reload this page; if it happens again, restart GazeWake.`;
}

async function request(path, init, kind) {
  const what = whatIs(path);
  const saving = !!init && (init.method === "PUT" || init.method === "POST");     // the words differ: "while saving" is not "while loading"
  const target = url(path);
  let r;
  try {
    r = await fetch(target, init);
  } catch (e) {
    throw new ApiError(saving
      ? `GazeWake did not answer while saving ${what}. Check that the GazeWake window is still open.`
      : `GazeWake did not answer while loading ${what}. Check that the GazeWake window is still open, then reload this page.`);
  }
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new ApiError(messageFor(r.status, body, what, saving), r.status, body);
  }
  try {
    if (kind === "bin") return await r.arrayBuffer();
    if (r.status === 204) return null;
    return await r.json();
  } catch (e) {
    throw new ApiError(`GazeWake sent ${what} in a form this page cannot read. Reload this page; if it happens again, restart GazeWake.`, r.status);
  }
}

export function getJson(path) {
  return request(path, undefined, "json");
}

/** Binary answer as an ArrayBuffer. */
export function getBin(path) {
  return request(path, undefined, "bin");
}

// A request that may outlive the page (keepalive) has a size limit of about 64 KB for all such requests together.
export const KEEPALIVE_MAX_BYTES = 60000;

// A request with a body: PUT (putJson) and POST (postJson) share the words of their failures ("saving") and the keepalive rule.
function sendJson(method, path, body) {
  let text;
  try {
    text = JSON.stringify(body);
  } catch (e) {
    return Promise.reject(new ApiError("This could not be saved because it contains something that cannot be written down."));
  }
  if (typeof text !== "string") return Promise.reject(new ApiError("This could not be saved because it contains something that cannot be written down."));
  const init = { method, headers: { "Content-Type": "application/json" }, body: text };
  if (new TextEncoder().encode(text).length < KEEPALIVE_MAX_BYTES) init.keepalive = true;
  return request(path, init, "json");
}

/**
 * Sends `body` as JSON with PUT; resolves to the parsed answer (null for an empty one). A small body is sent with `keepalive`, so that the browser
 * finishes the request even when the page is reloaded or closed right after (an annotation made a moment before must not be lost).
 */
export function putJson(path, body) {
  return sendJson("PUT", path, body);
}

/**
 * Sends `body` as JSON with POST, the same way (answer, keepalive below KEEPALIVE_MAX_BYTES and never above it, plain messages that say "saving").
 * There is ALWAYS a JSON body: without one (or with null) it is the empty object {}, because the server checks the Origin (and the Content-Type) of a
 * write only when its route reads the body, and a route reads it first. A refusal by the server should come as 400, 409 or 412 with {error, code}
 * (never 403 or 404: those two read as "this GazeWake window was closed"); 503 means "switched off".
 */
export function postJson(path, body) {
  return sendJson("POST", path, body === undefined || body === null ? {} : body);
}

/**
 * Asks the server once for the first byte of a file, to learn why the browser could not play it.
 * -> null when the server delivers the file (the problem is the video format, not the server), else the plain sentence the server (or this page) has for the failure.
 */
export async function whyNotDelivered(path) {
  try {
    await request(path, { headers: { Range: "bytes=0-0" } }, "bin");
    return null;
  } catch (e) {
    return e instanceof ApiError ? e.message : null;
  }
}

// ---- small per-viewer settings (never data about a recording). localStorage can be blocked: then they live only until reload.
const memory = new Map();
const PREFIX = "gazewake.";

export const prefs = {
  get(key, fallback = null) {
    try {
      const raw = localStorage.getItem(PREFIX + key);
      if (raw !== null) return JSON.parse(raw);
    } catch (e) { /* blocked or damaged: fall through to the in-memory copy */ }
    return memory.has(key) ? memory.get(key) : fallback;
  },
  set(key, value) {
    memory.set(key, value);
    try { localStorage.setItem(PREFIX + key, JSON.stringify(value)); } catch (e) { /* blocked: memory copy only */ }
  },
  remove(key) {
    memory.delete(key);
    try { localStorage.removeItem(PREFIX + key); } catch (e) { /* blocked */ }
  },
};
