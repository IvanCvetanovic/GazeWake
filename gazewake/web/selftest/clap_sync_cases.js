// Cases for the "Clap" tab (gazewake/web/js/clap_sync.js, its sound arithmetic clap_sync_dsp.js, docs/FEATURES_SPEC.md, clap search part 1). They run in the browser, driven by
// a page of the harness that builds the viewer's skeleton (like aoi_tab.js does), and use a FAKE server (fakeServer below, the shapes of the routes of
// gazewake/api_clap_sync.py as the page uses them), so that every answer, delay and failure is under the case's control. Everything is made up. Every expected value is worked
// out by hand in the comment beside it or comes from an independent program (an exact closed form of the filter, a plain-Python filter), never from the code under test.
//
//   import { cases, runCases, collectedTexts, scenes, crossCheckFixture } from "./clap_sync_cases.js";
//   const results = await runCases("", onResult, env);        // [{name, ok, detail, ms}]   (runCases("calc") runs the cases whose name contains the text)
//
// env (all optional): { ctx, app } a viewer's shared context (not needed: the cases build their own small one); { real } for the cases that need the REAL server:
//   real = { rid, durationMs, burstTimesMs?: [nominal burst times of the sound track in ms] } (a clip made by tools/make_synthetic_video.py --burst-at ... without --audio-edit).
//   Without env.real those cases end with the word SKIPPED in their detail (they passed nothing: the driver must not count them as proof).
// The pure sound arithmetic is tested first and needs no page at all (the file can be imported in a plain JavaScript runtime for those: only the cases that name the page
// import its modules, and they do so inside the case).
import * as DSP from "../js/clap_sync_dsp.js";

export const cases = [];
const add = (name, run) => cases.push({ name, run });

// ---------------------------------------------------------------- small tools

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function check(cond, message) { if (!cond) throw new Error(message); }
function eq(actual, expected, what) {
  const a = JSON.stringify(actual), b = JSON.stringify(expected);
  if (a !== b) throw new Error(`${what}: expected ${b}, got ${a}`);
}
function near(actual, expected, tol, what) {
  if (!(Math.abs(actual - expected) <= tol)) throw new Error(`${what}: expected ${expected} (+-${tol}), got ${actual}`);
}
async function until(condition, ms, message) {
  const t0 = performance.now();
  for (;;) {
    const v = await condition();
    if (v) return v;
    if (performance.now() - t0 > ms) throw new Error(message);
    await sleep(8);
  }
}
const FS = 22050, HOP = 110;

// ---------------------------------------------------------------- the words that are collected for the wording lint of the driver (tests/contract.py)

const texts = new Map();
let currentCase = "";
/** Every piece of text a person can read or hear in `root`: text nodes and the aria-label / title / placeholder of every element (and the value of output boxes). */
function collect(root) {
  const seen = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n.nodeValue.replace(/\s+/g, " ").trim();
    if (t) seen.push(t);
  }
  for (const e of root.querySelectorAll("*")) {
    for (const a of ["aria-label", "title", "placeholder"]) {
      const v = e.getAttribute(a);
      if (v) seen.push(v.replace(/\s+/g, " ").trim());
    }
    if (e.tagName === "INPUT" && e.value) seen.push(e.value.replace(/\s+/g, " ").trim());
  }
  for (const t of seen) if (!texts.has(t)) texts.set(t, currentCase);
  return seen;
}
export const collectedTexts = () => [...texts.entries()].map(([text, where]) => ({ text, where }));

// ================================================================= A. the sound arithmetic (clap_sync_dsp.js), no page

// Independent oracles. (1) The exact magnitude of a 2nd-order Butterworth biquad made by the bilinear transform with the cutoff pre-warped (the RBJ cookbook filters are
// exactly that): |H|^2 = 1 / (1 + (tan(w0/2) / tan(w/2))^4) for the high-pass and 1 / (1 + (tan(w/2) / tan(w0/2))^4) for the low-pass, w = 2 pi f / fs. A sine of amplitude A whose
// frequency fits a whole number of periods into one block (f = k * 22050 / 110) has the mean square A^2 / 2 * |H|^2 in EVERY block once the start-up is over. (2) A plain
// Python filter loop (an independent program) gave the same numbers to 6 digits; the bytes below are its q values.
const tanHalf = (f) => Math.tan(Math.PI * f / FS);
const hpPower = (f, f0) => 1 / (1 + (tanHalf(f0) / tanHalf(f)) ** 4);
const lpPower = (f, f0) => 1 / (1 + (tanHalf(f) / tanHalf(f0)) ** 4);
const qOf = (ms) => Math.min(255, Math.max(0, Math.floor(2 * (10 * Math.log10(ms + 1e-10) + 100) + 0.5)));
const sine = (k, amplitude, n) => {
  const f = k * FS / HOP, out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = amplitude * Math.sin(2 * Math.PI * f * i / FS);
  return out;
};
const last = (a) => a[a.length - 1];

add("dsp: the fixed numbers of the envelope are the ones of the spec", () => {
  eq([DSP.SPEC.sampleRate, DSP.SPEC.hopSamples, DSP.SPEC.hiCutoffHz, DSP.SPEC.loCutoffHz, DSP.SPEC.q], [22050, 110, 2000, 400, 0.70711], "rate, hop, cutoffs, Q");
  eq([DSP.SPEC.powerFloor, DSP.SPEC.dbFloor, DSP.SPEC.stepsPerDb, DSP.SPEC.qMax], [1e-10, -100, 2, 255], "floor power, floor dB, steps per dB, largest byte");
  eq([DSP.SPEC.pieceMs, DSP.SPEC.overlapMs, DSP.SPEC.warmupMs, DSP.SPEC.mergeMs, DSP.SPEC.prerollFrames], [120000, 2500, 2000, 150, 2], "piece, overlap, warm-up, merge, pre-roll");
  near(1000 * DSP.SPEC.hopSamples / DSP.SPEC.sampleRate, 4.98866, 0.00001, "a block is about 5 ms (110 / 22050 s)");
  check(DSP.SPEC.overlapMs >= DSP.SPEC.warmupMs + 500, "the overlap must exceed the server's warm-up by room for the decay test");
  check(Object.isFrozen(DSP.SPEC), "the spec cannot be changed at run time");
});

add("dsp: the filter coefficients equal those of an independent program (16 digits) and have the textbook properties", () => {
  // RBJ cookbook, Q = 0.70711, divided by a0; worked out in plain Python (scratch oracle.py). hp = high-pass 2000 Hz, lp = low-pass 400 Hz at 22050 Hz.
  const hp = DSP.biquadCoefficients("highpass", 2000, 22050), lp = DSP.biquadCoefficients("lowpass", 400, 22050);
  near(hp.b0, 0.6666408787802122, 1e-12, "hp b0"); near(hp.b1, -1.3332817575604243, 1e-12, "hp b1"); near(hp.b2, 0.6666408787802122, 1e-12, "hp b2");
  near(hp.a1, -1.2188808686976451, 1e-12, "hp a1"); near(hp.a2, 0.4476826464232036, 1e-12, "hp a2");
  near(lp.b0, 0.003002886997681513, 1e-12, "lp b0"); near(lp.b1, 0.006005773995363026, 1e-12, "lp b1"); near(lp.b2, 0.003002886997681513, 1e-12, "lp b2");
  near(lp.a1, -1.8391174204862788, 1e-12, "lp a1"); near(lp.a2, 0.8511289684770049, 1e-12, "lp a2");
  near((hp.b0 + hp.b1 + hp.b2) / (1 + hp.a1 + hp.a2), 0, 1e-12, "the high-pass lets no constant level through");
  near((lp.b0 + lp.b1 + lp.b2) / (1 + lp.a1 + lp.a2), 1, 1e-10, "the low-pass lets a constant level through whole");
  near((hp.b0 - hp.b1 + hp.b2) / (1 - hp.a1 + hp.a2), 1, 1e-12, "the high-pass lets the highest frequency through whole");
  let refused = false;
  try { DSP.biquadCoefficients("bandpass", 1000, 22050); } catch (e) { refused = true; }
  check(refused, "an unknown filter kind is refused");
});

add("dsp: the byte of a level (0.5 dB steps, floor at -100 dB, 200 = full scale)", () => {
  // q = floor(2 * (10 log10(ms + 1e-10) + 100) + 0.5). ms 0 -> -100 dB -> 0. ms 1e-10 -> 10 log10(2e-10) = -96.99 dB -> 2 * 3.0103 = 6.02 + .5 -> 6.
  // ms 0.25 -> -6.0206 dB -> 2 * 93.9794 = 187.96 + .5 -> 188. ms 1 -> 0.0000000004 dB -> 200. ms 1000 -> 30 dB -> 260 -> clamped to 255. NaN, Infinity and negative count as silence.
  eq([DSP.quantiseLevel(0), DSP.quantiseLevel(1e-10), DSP.quantiseLevel(0.25), DSP.quantiseLevel(1), DSP.quantiseLevel(1000)], [0, 6, 188, 200, 255], "the bytes");
  eq([DSP.quantiseLevel(NaN), DSP.quantiseLevel(Infinity), DSP.quantiseLevel(-1), DSP.quantiseLevel(undefined)], [0, 0, 0, 0], "values that are not levels");
  // The byte goes from 100 to 101 where 2 * (dB + 100) + 0.5 = 101, that is at dB = -49.75, ms + 1e-10 = 10^(-4.975): exactly on the step it rounds UP (round half up, not Python's
  // round to even); a hair below it stays at 100.
  const ms = 10 ** (-4.975) - 1e-10;
  eq(DSP.quantiseLevel(ms * 1.0000001), 101, "a level a hair above the half step goes up");
  eq(DSP.quantiseLevel(ms * 0.9999999), 100, "a level a hair below the half step goes down");
});

add("dsp: silence gives byte 0 in every block of both bands, and one block is 110 samples", () => {
  const e = DSP.computeEnvelope(new Float32Array(FS));
  eq(e.blocks, 200, "22050 samples are 200 whole blocks (200.45)");
  check(e.hi.length === 200 && e.lo.length === 200, "one byte per block and band");
  check(e.hi.every((v) => v === 0) && e.lo.every((v) => v === 0), "silence is -100 dB: byte 0");
  eq([DSP.computeEnvelope(new Float32Array(109)).blocks, DSP.computeEnvelope(new Float32Array(110)).blocks, DSP.computeEnvelope(new Float32Array(329)).blocks, DSP.computeEnvelope(new Float32Array(330)).blocks, DSP.computeEnvelope(new Float32Array(0)).blocks],
    [0, 1, 2, 3, 0], "blocks = floor(samples / 110): the last incomplete block is dropped");
  check(DSP.computeEnvelope(new Float32Array(5)).hi instanceof Uint8Array, "bytes");
});

add("dsp: a constant level (full scale) ends at low band 200 and high band 0", () => {
  // The low-pass passes a constant whole (mean square 1 -> 0 dB -> 200); the high-pass removes it (its output dies away like 0.67^n: after 20000 samples it is 0 -> byte 0).
  const e = DSP.computeEnvelope(new Float32Array(20000).fill(1));
  eq([last(e.hi), last(e.lo)], [0, 200], "the last block");
  eq(e.blocks, 181, "20000 / 110 = 181.8");
  eq(e.lo[0] < 200 && e.lo[0] > 0, true, "the low-pass starts from zero (the first block is not at full level yet)");
});

add("dsp: levels placed just under a byte boundary (the mean square divides by the block length, not by one less): low band 188, high band 167", () => {
  // 20 * log10(0.5148) = -5.7667 dB; 2 * (100 - 5.7667) + 0.5 = 188.97 -> byte 188. (A mean square taken over 109 instead of 110 samples would add 0.0395 dB = 0.08 steps: 189.05 -> 189.)
  const e = DSP.computeEnvelope(new Float32Array(20000).fill(0.5148));
  eq([last(e.lo), last(e.hi)], [188, 0], "the last block");
  const f = DSP.computeEnvelope(new Float32Array(20000).fill(0.5148), { hop: 110 });
  eq(last(f.lo), 188, "the same with the hop given");
  // The high band: a sine of 2004.5 Hz (10 periods in a block) with amplitude 0.306: A^2 / 2 = 0.046818, times the high-pass gain 0.50235 (exact closed form) = 0.023519
  // -> -16.286 dB -> 2 * (100 - 16.286) + 0.5 = 167.93 -> byte 167. (Divided by 109 instead of 110 it is 168.01 -> 168.)
  const g = DSP.computeEnvelope(sine(10, 0.306, FS));
  eq(last(g.hi), 167, "the high band of a sine of amplitude 0.306");
});

add("dsp: a steady sine has the level the exact filter magnitude gives (four frequencies, both bands)", () => {
  // amplitude 0.5: A^2 / 2 = 0.125. k = 1 (200.45 Hz), 2 (400.91 Hz, at the low cutoff), 10 (2004.5 Hz, at the high cutoff), 25 (5011.4 Hz). The bytes worked out by the plain Python filter
  // and, to the last digit, by the closed form (hpPower / lpPower): hi 101, 125, 176, 182 and lo 181, 176, 125, 87.
  const want = { 1: [101, 181], 2: [125, 176], 10: [176, 125], 25: [182, 87] };
  for (const k of [1, 2, 10, 25]) {
    const f = k * FS / HOP;
    const e = DSP.computeEnvelope(sine(k, 0.5, FS));
    eq([last(e.hi), last(e.lo)], want[k], `bytes for ${f.toFixed(1)} Hz`);
    eq([last(e.hi), last(e.lo)], [qOf(0.125 * hpPower(f, 2000)), qOf(0.125 * lpPower(f, 400))], `bytes from the closed form for ${f.toFixed(1)} Hz`);
  }
  // the filters really separate: a 100 Hz-ish tone (k = 0.5 is not a whole period: use k = 1) is far below the high band, a 5 kHz tone far below the low band
  const low = DSP.computeEnvelope(sine(1, 0.5, FS)), high = DSP.computeEnvelope(sine(25, 0.5, FS));
  check(last(low.lo) - last(low.hi) >= 60, "a tone at 200 Hz is at least 30 dB louder in the low band");
  check(last(high.hi) - last(high.lo) >= 80, "a tone at 5 kHz is at least 40 dB louder in the high band");
});

add("dsp: an impulse lands in block floor(n / 110) and its level is the filter's own energy", () => {
  // The energy of the impulse response of the high-pass is 0.80472 (Parseval: the mean of |H|^2 over frequency); in one block of 110: ms = 0.0073156 -> -21.357 dB -> byte 157.
  // The low-pass: 131. (Both from the plain Python filter as well.) Blocks before the impulse are exactly 0 (the filter looks only backwards).
  for (const [n, block] of [[0, 0], [109, 0], [110, 1], [555, 5], [1099, 9]]) {
    const x = new Float32Array(1210);
    x[n] = 1;
    const e = DSP.computeEnvelope(x);
    eq(e.blocks, 11, "blocks");
    const peak = Array.from(e.hi).indexOf(Math.max(...e.hi));
    eq(peak, block, `the loudest high-band block for an impulse at sample ${n}`);
    for (let b = 0; b < block; b++) check(e.hi[b] === 0 && e.lo[b] === 0, `block ${b} is before the impulse and must be 0`);
  }
  const x = new Float32Array(2200);
  x[555] = 1;
  const e = DSP.computeEnvelope(x);
  eq([e.hi[5], e.lo[5]], [157, 131], "bytes of an impulse at the start of block 5");
  const y = new Float32Array(2200);
  y[109] = 1;                                                         // the last sample of block 0: its response spreads over blocks 0 and 1
  const f = DSP.computeEnvelope(y);
  eq([f.hi[0], f.hi[1], f.lo[0], f.lo[1]], [152, 150, 58, 131], "an impulse at the end of block 0 (plain Python filter)");
});

add("dsp: two channels are averaged, one channel passes through, none gives nothing", () => {
  eq(Array.from(DSP.mixToMono([Float32Array.of(1, 0.5, -1), Float32Array.of(0, 0.5, 1)])), [0.5, 0.5, 0], "(1 + 0) / 2, (0.5 + 0.5) / 2, (-1 + 1) / 2");
  eq(Array.from(DSP.mixToMono([Float32Array.of(0.25, -0.5)])), [0.25, -0.5], "one channel");
  eq(DSP.mixToMono([]).length, 0, "no channel");
  const one = Float32Array.of(1, 2);
  const out = DSP.mixToMono([one]);
  out[0] = 99;
  eq(one[0], 1, "the mix is a copy: the decoder's buffer is not changed");
});

add("dsp: base64 equals the RFC 4648 examples and a round trip of every byte", () => {
  const enc = (s) => DSP.toBase64(Uint8Array.from(s, (c) => c.charCodeAt(0)));
  eq(["", "f", "fo", "foo", "foob", "fooba", "foobar"].map(enc), ["", "Zg==", "Zm8=", "Zm9v", "Zm9vYg==", "Zm9vYmE=", "Zm9vYmFy"], "RFC 4648 section 10");
  const all = Uint8Array.from({ length: 256 }, (_, i) => i);
  const back = Uint8Array.from(atob(DSP.toBase64(all)), (c) => c.charCodeAt(0));
  eq(Array.from(back), Array.from(all), "every byte value, through the browser's own decoder");
  check(/^[A-Za-z0-9+/]*={0,2}$/.test(DSP.toBase64(Uint8Array.from({ length: 1001 }, (_, i) => (i * 37) % 256))), "only base64 characters");
});

add("dsp: times of samples and blocks (with and without the stretch), the pre-roll and the time the server worked out", () => {
  // sample 22050 of a piece that starts at 1000 ms is 1000 ms later (rate 22050): 2000. With the stretch 1.0008 it is 1000 * 1.0008 = 1000.8 ms later: 2000.8.
  near(DSP.sampleTimeMs(1000, 1, FS, FS), 2000, 1e-9, "sample 22050");
  near(DSP.sampleTimeMs(1000, 1.0008, FS, FS), 2000.8, 1e-9, "sample 22050 with the stretch");
  // block 200 starts at sample 22000: 22000 / 22050 * 1000 = 997.7324 ms -> 1997.7324 (stretch 1); times 1.0008 -> 1000 + 998.5307 = 1998.5307
  near(DSP.blockTimeMs(1000, 1, FS, HOP, 200), 1997.73243, 1e-5, "block 200");
  near(DSP.blockTimeMs(1000, 1.0008, FS, HOP, 200), 1998.53061, 1e-5, "block 200 with the stretch");
  // two frames of 1024 samples at 48 kHz are 42.6667 ms; a block is 4.98866 ms: 8.5527 blocks -> the first block that is not before the window is block 9
  eq(DSP.firstBlockAtOrAfter(1042.6666667, 1000, 1, FS, HOP, 5000), 9, "the pre-roll of two frames ends in block 9");
  eq(DSP.firstBlockAtOrAfter(1000, 1000, 1, FS, HOP, 5000), 0, "no pre-roll (the start of the file): block 0");
  eq(DSP.firstBlockAtOrAfter(1000 + 3 * 1000 * HOP / FS, 1000, 1, FS, HOP, 5000), 3, "a block that starts exactly at the window start is kept");
  eq(DSP.firstBlockAtOrAfter(99999, 1000, 1, FS, HOP, 50), 50, "a window after the end of the piece: no block (the count)");
  eq(DSP.firstBlockAtOrAfter(0, 1000, 1, FS, HOP, 50), 0, "a window before the piece: from the first block");
  near(DSP.fromServerTime(2000, 1000, 1.001), 2001, 1e-9, "a time the server worked out, with the stretch: 1000 + 1.001 * 1000");
  near(DSP.fromServerTime(5000, 1044.9428, 1), 5000, 1e-9, "no stretch: unchanged");
});

add("dsp: the pieces (120 s, overlapping by 2.5 s, the last one ends at the end)", () => {
  // 600 s: starts 0, 117.5, 235, 352.5, 470, 587.5 (each 117.5 s after the one before); the last one runs from 587.5 to 600.
  const p = DSP.splitPieces(0, 600000);
  eq(p.map((x) => [x.index, x.from_ms, x.to_ms]), [[0, 0, 120000], [1, 117500, 237500], [2, 235000, 355000], [3, 352500, 472500], [4, 470000, 590000], [5, 587500, 600000]], "10 minutes");
  eq(DSP.splitPieces(1000, 61000).map((x) => [x.from_ms, x.to_ms]), [[1000, 61000]], "60 s: one piece");
  eq(DSP.splitPieces(0, 120000).length, 1, "exactly 120 s: one piece");
  eq(DSP.splitPieces(0, 120001).map((x) => [x.from_ms, x.to_ms]), [[0, 120000], [117500, 120001]], "one millisecond more: a second piece that starts 2.5 s before the end of the first");
  // a 2 hour recording: (7200 - 2.5) / 117.5 -> 61.3 -> 62 pieces; the last one is the short rest
  const two = DSP.splitPieces(0, 7200000);
  eq([two.length, two[61].from_ms, two[61].to_ms], [62, 7167500, 7200000], "two hours");
  eq([DSP.splitPieces(5, 5), DSP.splitPieces(9, 3), DSP.splitPieces(NaN, 3), DSP.splitPieces(0, Infinity)], [[], [], [], []], "nothing to read");
  for (let i = 1; i < two.length; i++) check(two[i - 1].to_ms - two[i].from_ms === DSP.SPEC.overlapMs || two[i].to_ms === 7200000, "each piece starts one overlap before the end of the one before");
});

add("dsp: the request body has exactly the fields of the route, in plain base64", () => {
  const body = DSP.buildSoundBody({ startMs: 1044.5, piece: 3, hi: Uint8Array.of(102, 111, 111), lo: Uint8Array.of(0, 255) });
  eq(Object.keys(body).sort(), ["hi", "hop_samples", "lo", "piece", "sample_rate", "start_ms"], "the fields");
  eq(body, { start_ms: 1044.5, sample_rate: 22050, hop_samples: 110, hi: "Zm9v", lo: "AP8=", piece: 3 }, "the values");
});

add("dsp: candidates from an answer are put on the recording clock; bad entries are dropped", () => {
  // start 1000, stretch 1.001: a server time of 5000 is 1000 + 1.001 * 4000 = 5004
  const got = DSP.candidatesFromAnswer({ candidates: [{ t_ms: 5000, peak_ms: 5010, over_db: 24.4, decay_db: 12, low_rise_db: 3, strength: "clear", reason: "r", text: "x" }, { t_ms: "5", over_db: 1 }, null,
    { t_ms: NaN }, { t_ms: 6000, over_db: "a", strength: "odd" }] }, { startMs: 1000, stretch: 1.001, piece: 2 });
  eq(got.length, 2, "the two good entries");
  near(got[0].t_ms, 5004, 1e-9, "5000 with the stretch"); near(got[1].t_ms, 6005, 1e-9, "6000 with the stretch");
  eq(got.map((c) => [c.over_db, c.decay_db, c.low_rise_db, c.strength, c.reason, c.text, c.piece]), [[24.4, 12, 3, "clear", "r", "x", 2], [null, null, null, "weak", "", "", 2]],
    "kept and clean (a text instead of a number becomes null; a strength that is not 'clear' is 'weak')");
  near(got[0].peak_ms, 1000 + 1.001 * 4010, 1e-9, "the peak is put on the recording clock too");
  eq(got[1].peak_ms, null, "no peak given");
  eq(DSP.candidatesFromAnswer(null, { startMs: 0, stretch: 1, piece: 0 }), [], "no answer");
  eq(DSP.candidatesFromAnswer({ candidates: "no" }, { startMs: 0, stretch: 1, piece: 0 }), [], "not a list");
});

add("dsp: candidates of overlapping pieces merge: of two closer than 150 ms the one that stands out more stays (then the one that fades more, then the earlier)", () => {
  const c = (t, over, decay = 10) => ({ t_ms: t, over_db: over, decay_db: decay, strength: "clear", reason: "", text: "", piece: 0 });
  eq(DSP.mergeCandidates([c(1000, 20), c(1100, 30)]).map((x) => x.t_ms), [1100], "100 ms apart: the later one stands out more and stays");
  eq(DSP.mergeCandidates([c(1000, 30), c(1100, 20)]).map((x) => x.t_ms), [1000], "100 ms apart: the earlier one stands out more and stays");
  eq(DSP.mergeCandidates([c(1000, 20), c(1150, 30)]).map((x) => x.t_ms), [1000, 1150], "exactly 150 ms apart: both stay (strictly closer than the distance merges)");
  eq(DSP.mergeCandidates([c(1000, 20), c(1149.9, 30)]).map((x) => x.t_ms), [1149.9], "just under 150 ms: merged");
  eq(DSP.mergeCandidates([c(0, 20), c(100, 40), c(200, 20)]).map((x) => x.t_ms), [100], "a chain: the strongest one removes both neighbours");
  eq(DSP.mergeCandidates([c(300, 20), c(100, 20), c(500, 20)]).map((x) => x.t_ms), [100, 300, 500], "far apart: all stay, sorted by time");
  eq(DSP.mergeCandidates([c(1000, 25, 10), c(1050, 25, 30)]).map((x) => x.decay_db), [30], "equal levels: the one that fades more");
  eq(DSP.mergeCandidates([c(1050, 25, 10), c(1000, 25, 10)]).map((x) => x.t_ms), [1000], "equal in everything: the earlier one");
  eq(DSP.mergeCandidates([c(1000, null, 10), c(1050, 5, 5)]).map((x) => x.t_ms), [1050], "a level beats no level");
  eq(DSP.mergeCandidates([]), [], "nothing");
  const a = [c(1000, 20), c(1100, 30)];
  DSP.mergeCandidates(a);
  eq(a.map((x) => x.t_ms), [1000, 1100], "the list that was given is not changed");
});

/**
 * For the cross-check of the Python detector against this file: a made-up signal (a fixed seed), its envelope here and the same signal described so that an independent program
 * (tests/test_clap_sync.py, with its own filter loop and its own copy of mulberry32) can build it. -> {seed, samples, bursts: [{at, length, gain}], noiseGain, hi, lo} (hi, lo in base64).
 */
export function crossCheckFixture() {
  const seed = 12345, n = 3 * FS, noiseGain = 0.01, bursts = [{ at: 22050, length: 300, gain: 0.5 }];
  let a = seed >>> 0;
  const rand = () => { a = (a + 0x6D2B79F5) >>> 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  const x = new Float32Array(n);
  for (let i = 0; i < n; i++) x[i] = noiseGain * (2 * rand() - 1);
  for (const b of bursts) for (let i = 0; i < b.length; i++) x[b.at + i] += b.gain * (2 * rand() - 1) * Math.exp(-i / 60);
  const e = DSP.computeEnvelope(x);
  return { seed, samples: n, noiseGain, bursts, hi: DSP.toBase64(e.hi), lo: DSP.toBase64(e.lo), blocks: e.blocks };
}

add("dsp: a burst of noise shows in the high band at its block, and the cross-check fixture is stable", () => {
  const f = crossCheckFixture();
  const hi = Uint8Array.from(atob(f.hi), (c) => c.charCodeAt(0));
  eq(f.blocks, 601, "3 s are 601 blocks (66150 / 110)");
  const peak = hi.indexOf(Math.max(...hi));
  check(peak >= 200 && peak <= 202, `the loudest block ${peak} holds sample 22050 (block 200) or the next two`);
  check(Math.max(...hi) - hi[100] >= 40, "the burst stands out from the noise floor by at least 20 dB");
  eq(f.hi.length % 4, 0, "base64 length");
});

// ================================================================= B. the tab, against a fake server

/** A recording of the browser's own base64 decoder: -> Uint8Array, or null when the text is not valid base64 (an independent check of what the page sent). */
function base64Bytes(text) {
  if (typeof text !== "string" || text.length % 4 !== 0 || !/^[A-Za-z0-9+/]*={0,2}$/.test(text)) return null;
  try { return Uint8Array.from(atob(text), (c) => c.charCodeAt(0)); } catch (e) { return null; }
}

/** The body of a POST of the sound route, judged by a checker written apart from buildSoundBody: -> list of problems. */
function soundBodyProblems(body) {
  const out = [];
  const want = ["hi", "hop_samples", "lo", "piece", "sample_rate", "start_ms"];
  if (!body || typeof body !== "object") return ["the body is not an object"];
  const keys = Object.keys(body).sort();
  if (JSON.stringify(keys) !== JSON.stringify(want)) out.push(`fields ${keys.join(",")}`);
  if (!(typeof body.start_ms === "number" && Number.isFinite(body.start_ms))) out.push("start_ms is not a finite number");
  if (body.sample_rate !== 22050) out.push(`sample_rate ${body.sample_rate}`);
  if (body.hop_samples !== 110) out.push(`hop_samples ${body.hop_samples}`);
  if (!(Number.isInteger(body.piece) && body.piece >= 0)) out.push(`piece ${body.piece}`);
  const hi = base64Bytes(body.hi), lo = base64Bytes(body.lo);
  if (!hi || !lo) out.push("hi or lo is not base64");
  else {
    if (hi.length !== lo.length) out.push("hi and lo have different lengths");
    if (hi.length < 1 || hi.length > 150000) out.push(`${hi.length} blocks`);
  }
  return out;
}

const REASON = "Clear: it stands out by about 12 dB, fades by about 6 dB within a tenth of a second, and the low rumble does not rise more than the sharp part.";
const PLAN_PREROLL_MS = 2048 / 48;                      // two frames of 1024 samples at 48000 Hz: 42.6667 ms

/**
 * The fake of the routes the tab uses: api/rec/<rid>/clap/{setup, audio_plan, audio.aac, sound} and the read of api/rec/<rid>/alignment. Every request is recorded in `calls`.
 * Anything that would write (PUT, any POST but the sound route) is recorded as a violation. opts: setup, plan(from, to) -> plan, answers(body, k) -> answer, alignment, audio(k) -> ArrayBuffer.
 */
function fakeServer(api, rid, opts = {}) {
  const st = {
    calls: [], violations: [], posts: [], plans: [], held: new Map(), faults: new Map(), matches: [], matchFn: opts.match ?? null,       // matchFn: the answer to POST .../clap/match (part 2); without it that POST is a violation
    setup: opts.setup ?? { has_audio: true, reason: null, code: null, codec: "aac-lc", sample_rate: 48000, channels: 2, frame_samples: 1024, frame_count: 168750, start_ms: 0, end_ms: 3600000,
      regular_timing: true, max_window_s: 300, max_bytes: 8000000, preroll_frames: 2 },
    alignment: opts.alignment ?? { version: 1, revision: 0, offsets_s: {}, sources: [{ source: "wristband", label: "Wristband", tracks: 3, note: "" }, { source: "imported: acc", label: 'Imported file "acc"', tracks: 2, note: "" }] },
    answers: opts.answers ?? (() => ({ candidates: [], n_blocks: 0, note: "" })),
    audio: opts.audio ?? (() => Uint8Array.of(0xff, 0xf1, 0x4c, 0x40).buffer),
    plan: opts.plan ?? ((from, to) => ({ from_ms: from, to_ms: to, first_au: Math.max(0, Math.floor(from / (1024000 / 48000)) - 2), n_au: Math.ceil((to - from) / (1024000 / 48000)) + 2, preroll_au: 2,
      bytes: 1000, start_ms: from - PLAN_PREROLL_MS, window_start_ms: from, end_ms: to, ms_per_sample: 1000 / 48000, stretch: 1, sample_rate: 48000, channels: 2, clamped: false, outside: null,
      drift_ms: 0, timing_gap: false })),
  };
  const hold = async (k) => { const p = st.held.get(k); if (p) { st.calls.push({ m: "HELD", path: k }); await p; } };
  const fault = (k) => { const f = st.faults.get(k); if (f) { st.faults.delete(k); throw f; } };
  const isClap = (path, name) => path.startsWith(`api/rec/${rid}/clap/${name}`);
  const getJson = async (path) => {
    st.calls.push({ m: "GET", path });
    if (isClap(path, "setup")) { await hold("setup"); fault("setup"); return JSON.parse(JSON.stringify(st.setup)); }
    if (isClap(path, "audio_plan")) {
      const q = new URLSearchParams(path.split("?")[1]);
      const from = Number(q.get("from_ms")), to = Number(q.get("to_ms"));
      st.plans.push([from, to]);
      await hold("plan");
      fault("plan");
      fault(`plan#${st.plans.length - 1}`);
      return st.plan(from, to, st.plans.length - 1);
    }
    if (path === `api/rec/${rid}/alignment`) return JSON.parse(JSON.stringify(st.alignment));
    st.violations.push(`unexpected GET ${path}`);
    throw new api.ApiError("unexpected", 404);
  };
  const getBin = async (path) => {
    st.calls.push({ m: "BIN", path });
    if (!isClap(path, "audio.aac")) { st.violations.push(`unexpected BIN ${path}`); throw new api.ApiError("unexpected", 404); }
    const k = st.calls.filter((c) => c.m === "BIN").length - 1;
    await hold(`bin${k}`);
    await hold("bin");
    fault("bin");
    return st.audio(k, path);
  };
  const postJson = async (path, body) => {
    st.calls.push({ m: "POST", path, body: JSON.parse(JSON.stringify(body)) });
    if (st.matchFn && isClap(path, "match")) {
      const k = st.matches.length;
      st.matches.push(JSON.parse(JSON.stringify(body)));
      await hold("match");
      fault("match");
      return st.matchFn(body, k);
    }
    if (!isClap(path, "sound")) { st.violations.push(`unexpected POST ${path}`); throw new api.ApiError("unexpected", 404); }
    const problems = soundBodyProblems(body);
    if (problems.length) throw new api.ApiError(`The envelope was refused: ${problems.join("; ")}.`, 400, { error: problems.join("; "), code: "bad_envelope" });
    const k = st.posts.length;
    st.posts.push(body);
    await hold("post");
    fault("post");
    return st.answers(body, k);
  };
  const putJson = async (path, body) => { st.calls.push({ m: "PUT", path }); st.violations.push(`PUT ${path}`); throw new api.ApiError("this fake does not save", 400); };
  return { st, api: { getJson, getBin, postJson, putJson }, of: (m, re) => st.calls.filter((c) => c.m === m && re.test(c.path)) };
}

const T0_UTC_MS = Date.UTC(2026, 4, 28, 10, 0, 0);          // the made-up recording starts at 10:00:00 UTC on 28 May 2026 (the clock of the zone "UTC")
const RID = "0123456789abcdef";

/** A tab in a box of the width of the drawer, with a context of its own: the real Clock and the real formatter, a bus, a fake analysis drawer and a fake server. */
async function mountTab(sim, { features = ["clap_sync"], decode = null, selection = null, scene = null, durationMs = 3600000, yieldMs = 0, alignmentOffsets = null, rid = RID, tz = "UTC", t0Utc = T0_UTC_MS } = {}) {
  const [{ mount }, { Clock }, { makeFmt }] = await Promise.all([import("../js/clap_sync.js"), import("../js/clock.js"), import("../js/transport.js")]);
  const session = { rid, features, duration_ms: durationMs, tz, t0_ns: String(BigInt(t0Utc) * 1000000n), tracks: [], alignment: { revision: 0, offsets_s: alignmentOffsets || {} } };
  const clock = new Clock(durationMs);
  const seeks = [];
  const seek = clock.seek.bind(clock);
  clock.seek = (t, source) => { seeks.push([t, source]); return seek(t, source); };
  const bus = new EventTarget();
  const events = [];
  for (const type of ["status", "data:reload", "annotation:add", "select"]) bus.addEventListener(type, (ev) => events.push([type, ev.detail]));
  const opened = [];
  const ctx = { session, clock, bus, api: sim.api, fmt: makeFmt(session), analysis: { open: (id) => opened.push(id), isOpen: true }, selection: { get: () => selection, on() {}, off() {} } };
  if (scene) ctx.scene = scene;
  const host = document.createElement("div");
  host.className = "an-panel";
  host.style.width = "393px";
  document.body.append(host);
  const handle = mount(host, ctx, { decode, yieldMs });
  const q = (sel) => host.querySelector(sel);
  const tab = {
    ctx, host, handle, clock, seeks, events, opened, q,
    click: (sel) => { const b = q(sel); check(b, `no element ${sel}`); b.click(); },
    text: (sel) => { const e = q(sel); return e ? e.textContent.replace(/\s+/g, " ").trim() : null; },
    all: (sel) => [...host.querySelectorAll(sel)],
    idle: () => until(() => handle.state().running === false, 5000, "the search did not end"),
    done: () => { try { handle.destroy(); } catch (e) { /* already gone */ } host.remove(); },
  };
  collect(host);
  return tab;
}

const api = async () => import("../js/api.js");
async function withTab(sim, options, body) {
  const t = await mountTab(sim, options);
  try { return await body(t); } finally { t.done(); }
}
const clapCalls = (sim) => sim.st.calls.filter((c) => /\/clap\//.test(c.path));

/** The decoded sound of a fake piece: silence with one impulse `atSample` samples after the start of the piece (22050 Hz, mono). */
const impulsePiece = (atSample, n = 40 * FS) => async () => {
  const x = new Float32Array(n);
  x[atSample] = 1;
  return { channels: [x], sampleRate: FS };
};
const argmax = (bytes) => bytes.indexOf(Math.max(...bytes));

add("tab: without the feature the tab says so in one sentence and asks for nothing", async () => {
  const a = await api();
  for (const features of [[], ["metrics", "aoi"], null]) {
    const sim = fakeServer(a, RID);
    await withTab(sim, { features }, async (t) => {
      const { TEXT } = await import("../js/clap_sync.js");
      eq(t.text(".cs-unavailable"), TEXT.unavailable, "the sentence");
      eq(t.all("button, input, select").length, 0, "no control");
      eq(sim.st.calls.length, 0, "no request");
      eq(t.handle.state().available, false, "state");
    });
  }
});

add("tab: mounting, showing and hiding ask for no sound; the privacy sentence and the unmeasured offset are on the page", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  await withTab(sim, {}, async (t) => {
    t.handle.onShow(); t.handle.onHide(); t.handle.onShow(); t.handle.resize();
    await sleep(60);
    eq(clapCalls(sim).length, 0, "no clap request before a button press");
    eq(sim.st.violations, [], "nothing unexpected");
    const page = t.host.textContent.replace(/\s+/g, " ");
    check(/reads? the sound track/i.test(page) && /does not play the sound and does not store it/.test(page), "it says in plain words that it reads the sound track but does not play or store it");
    check(page.includes("audio-to-video offset of this recording: not measured"), "the offset is stated as not measured");
    check(!/give or take|\u00b1/.test(page), "no give-or-take figure");
    eq(t.text(".cs-start"), "Look for clap-like sounds", "the button");
    check(t.q(".cs-start").disabled === false, "the button can be pressed");
    eq(t.q(".cs-status").getAttribute("aria-live"), "polite", "the status line is announced");
    eq(t.all(".cs-list li").length, 0, "no list yet");
  });
});

add("tab: the search asks setup, plan, sound, envelope in that order, piece by piece (600 s = 6 pieces from 0, 117.5, 235, 352.5, 470, 587.5 s)", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.violations, [], "nothing unexpected");
    const clap = clapCalls(sim).map((c) => `${c.m} ${c.path.replace(`api/rec/${RID}/clap/`, "").replace(/\?.*/, "")}`);
    eq(clap.slice(0, 5), ["GET setup", "GET audio_plan", "BIN audio.aac", "POST sound", "GET audio_plan"], "the order of the first requests");
    eq(sim.st.plans, [[0, 120000], [117500, 237500], [235000, 355000], [352500, 472500], [470000, 590000], [587500, 600000]], "the windows asked for");
    eq(sim.st.posts.map((b) => b.piece), [0, 1, 2, 3, 4, 5], "the piece numbers");
    eq(clap.filter((c) => c === "POST sound").length, 6, "one envelope per piece");
    eq(t.handle.state().running, false, "finished");
    const bins = sim.of("BIN", /./).map((c) => new URLSearchParams(c.path.split("?")[1]).get("n_au"));
    check(bins.every((n) => Number(n) > 0), "the frames asked for follow the plan");
  });
});

add("tab: a piece that has fewer than 10 values after the pre-roll is not sent (the server would refuse it), and the page says so", async () => {
  const a = await api();
  // 9 pre-roll blocks are dropped; 18 blocks (1980 samples) leave 9, which is below the 10 the server accepts
  const sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 1000, end_ms: 61000 } });
  await withTab(sim, { decode: async () => ({ channels: [new Float32Array(18 * 110)], sampleRate: FS }), durationMs: 61000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.posts.length, 0, "nothing was sent");
    check(/too short to use/.test(t.text(".cs-notes")), t.text(".cs-notes"));
  });
  const sim2 = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 1000, end_ms: 61000 } });
  await withTab(sim2, { decode: async () => ({ channels: [new Float32Array(19 * 110)], sampleRate: FS }), durationMs: 61000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(sim2.st.posts.length, 1, "10 values are enough");
    eq(base64Bytes(sim2.st.posts[0].hi).length, 10, "exactly 10 values");
  });
});

add("tab: the envelope the page sends is that of the decoded sound, trimmed after the pre-roll (hand-worked block and start time)", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 1000, end_ms: 61000 } });
  // One piece [1000, 61000). The plan says the first decoded sample is at 1000 - 42.6667 = 957.3333 ms and the window starts at 1000 ms. A block is 4.98866 ms, so the window starts
  // in block 42.6667 / 4.98866 = 8.5527 -> block 9 is the first one sent; it starts at sample 990 -> 957.3333 + 44.89796 = 1002.2313 ms.
  // The impulse is at sample 22050 (one second into the piece: 957.3333 + 1000 = 1957.33 ms): its block is floor(22050 / 110) = 200, which is entry 200 - 9 = 191 of what is sent.
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 61000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.posts.length, 1, "one piece");
    const body = sim.st.posts[0];
    near(body.start_ms, 957.3333333 + 44.8979592, 1e-4, "start_ms of the first block sent");
    const hi = base64Bytes(body.hi), lo = base64Bytes(body.lo);
    eq(hi.length, Math.floor(40 * FS / 110) - 9, "800 - ... blocks: all blocks of 40 s minus the nine of the pre-roll");
    eq([argmax(hi), hi[191], lo[191]], [191, 157, 131], "the impulse is in entry 191, with the bytes of an impulse (157 high, 131 low)");
    eq(hi[190], 0, "and the block before it is silent");
    near(body.start_ms + 191 * 110 * 1000 / FS, 957.3333333 + 1000 - (22050 - 22000) * 1000 / FS, 1e-3, "the time of that entry is the block start: 50 samples (2.27 ms) before the impulse");
  });
});

add("tab: the stretch of the sound plan puts the answer's times on the recording clock (1.001: a server time of 5000 ms is 5003.9551 ms)", async () => {
  const a = await api();
  // plan: start 1000, window 1042.6667, stretch 1.001 -> msPerBlock 4.993655 -> 8.5445 -> first block 9 -> sent start = 1000 + 1.001 * 990000 / 22050 = 1044.942857.
  // The answer (made with start + 1000 * j * 110 / 22050) says 5000: 1044.942857 + 1.001 * (5000 - 1044.942857) = 1044.942857 + 3959.012... = 5003.955...
  const plan = (from, to) => ({ from_ms: from, to_ms: to, first_au: 5, n_au: 100, preroll_au: 2, bytes: 1000, start_ms: 1000, window_start_ms: 1000 + PLAN_PREROLL_MS, end_ms: to, ms_per_sample: 1.001 * 1000 / 48000,
    stretch: 1.001, sample_rate: 48000, channels: 2, clamped: false, outside: null, drift_ms: 0, timing_gap: false });
  const sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 1000, end_ms: 61000 }, plan, answers: () => ({ candidates: [{ t_ms: 5000, over_db: 24.4, decay_db: 14, strength: "clear", reason: REASON, text: "x" }] }) });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 61000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    near(sim.st.posts[0].start_ms, 1044.942857, 1e-5, "the start sent: 1000 + 1.001 * 44.89796");
    const c = t.handle.state().found;
    eq(c.length, 1, "one sound");
    near(c[0].t_ms, 5003.955057, 1e-3, "its time on the recording clock");
  });
});

add("tab: sounds found in the overlap of two pieces are listed once (the stronger one), sorted by time, each with Jump and Use this time", async () => {
  const a = await api();
  // piece 0 asks [0, 120 s) and piece 1 [117.5 s, ...): both hear a sound at about 119 s. Server times are relative to each start (from + 2.2313 ms).
  const answers = (body, k) => ({ candidates: k === 0
    ? [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }, { t_ms: 119000, over_db: 20, decay_db: 11, strength: "clear", reason: REASON, text: "" }]
    : k === 1 ? [{ t_ms: 119010, over_db: 28, decay_db: 13, strength: "clear", reason: REASON, text: "" }] : [] });
  const sim = fakeServer(a, RID, { answers });
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    const found = t.handle.state().found;
    eq(found.length, 2, "three answers, two sounds (the one in the overlap counted once)");
    near(found[1].t_ms, 119010, 1e-9, "the stronger one stays");
    eq(found[0].t_ms < found[1].t_ms, true, "sorted by time");
    const items = t.all(".cs-item");
    eq(items.length, 2, "two list entries");
    eq(items[0].querySelector(".cs-item-reason").textContent, REASON, "the server's reason for the sound is shown under it");
    eq(t.text(".cs-summary"), "2 sounds might be claps.", "the summary is hedged");
    const first = items[0];
    eq(first.querySelector(".cs-item-text").textContent, "Sound at 10:00:05 UTC (00:05.002 into the video): a short, sharp sound that stands out by about 24 dB and fades quickly, as a clap might. A knock or a door could sound much the same.", "entry text");
    eq([...first.querySelectorAll("button")].map((b) => b.textContent), ["Jump", "Use this time"], "the buttons");
    check([...items[1].querySelectorAll("button")].every((b) => b.getAttribute("aria-label")), "every button has a name that says which sound");
    check(/Press S|press S/.test(t.text(".cs-how")) && /never plays sound/.test(t.text(".cs-how")), "how to check by ear, and that this tab does not play");
    collect(t.host);
  });
});

add("tab: 'No clap-like sound found' is a result of its own, with a hedged second sentence and no list", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 0, end_ms: 90000 } });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 90000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(t.text(".cs-status"), "Finished.", "the status line");
    check(t.text(".cs-summary").startsWith("No clap-like sound found in the first 10 minutes."), "the result");
    check(/may lie outside this stretch/.test(t.text(".cs-summary")), "it does not claim there is no clap");
    eq(t.all(".cs-item").length, 0, "no entries");
    eq(t.q(".cs-start").disabled, false, "it can be started again");
    check(t.events.some(([ty, d]) => ty === "status" && /No clap-like sound found/.test(d.text)), "also said on the status line of the page");
    collect(t.host);
  });
});

add("tab: Jump moves the shared clock 1.5 s before the sound, plays nothing and opens no audio device", async () => {
  const a = await api();
  const answers = (body, k) => ({ candidates: k === 0 ? [{ t_ms: body.start_ms + 20000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] });
  const sim = fakeServer(a, RID, { answers, setup: { has_audio: true, start_ms: 0, end_ms: 60000 } });
  const plays = [];
  const realPlay = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (...args) { plays.push(this.tagName); return realPlay.apply(this, args); };
  const made = [];
  const wrap = (name) => { const Real = window[name]; if (!Real) return () => {}; window[name] = function (...args) { made.push(name); return new Real(...args); }; window[name].prototype = Real.prototype; return () => { window[name] = Real; }; };
  const restore = [wrap("AudioContext"), wrap("webkitAudioContext")];
  const stored = [];
  const realSet = Storage.prototype.setItem;
  Storage.prototype.setItem = function (k, v) { stored.push(k); return realSet.call(this, k, v); };
  try {
    await withTab(sim, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
      t.click(".cs-start");
      await t.idle();
      const c = t.handle.state().found[0];
      near(c.t_ms, sim.st.posts[0].start_ms + 20000, 1e-6, "the sound is where the answer says");
      t.click(".cs-jump");
      eq(t.seeks.length, 1, "one seek");
      near(t.seeks[0][0], c.t_ms - 1500, 1e-6, "1.5 s before the sound");
      eq(t.seeks[0][1], "clap", "the name this tab gives the clock");
      near(t.clock.t, c.t_ms - 1500, 1e-6, "the shared clock is there");
      eq(t.clock.playing, false, "and it does not play");
      eq(t.handle.state().moment, null, "Jump does not choose a moment for the calculator");
    });
  } finally {
    HTMLMediaElement.prototype.play = realPlay;
    Storage.prototype.setItem = realSet;
    for (const f of restore) f();
  }
  eq(plays, [], "no media element was played");
  eq(made, [], "no audio context for playing was made");
  eq(stored, [], "nothing was stored in the browser");
});

add("tab: Jump near the start of the recording stays at 0", async () => {
  const a = await api();
  const answers = (body, k) => ({ candidates: k === 0 ? [{ t_ms: 800, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] });
  const sim = fakeServer(a, RID, { answers, setup: { has_audio: true, start_ms: 0, end_ms: 60000 } });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    t.click(".cs-jump");
    eq(t.seeks[0][0], 0, "800 - 1500 is before the start: 0");
  });
});

add("tab: 'Use this time' puts the sound's time into the calculator and moves nothing", async () => {
  const a = await api();
  // the sound is at server time 20 s after the first block sent; the recording starts at 10:00:00 UTC, so a sound at 20 s + 2.2 ms is 10:00:20.002
  const answers = (body, k) => ({ candidates: k === 0 ? [{ t_ms: 20000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] });
  const sim = fakeServer(a, RID, { answers, setup: { has_audio: true, start_ms: 0, end_ms: 60000 } });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    t.click(".cs-use");
    eq(t.seeks.length, 0, "no seek");
    eq(t.handle.state().moment, { ms: 20000, how: "sound" }, "the moment");
    eq(t.text(".cs-moment"), "10:00:20.000 UTC (00:20.000 into the video)", "shown as a clock time and a video time");
  });
});

add("tab: Cancel stops the loop, a late answer is dropped, no 'nothing found' is claimed, and the button can start again", async () => {
  const a = await api();
  const answers = (body, k) => ({ candidates: [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] });
  const sim = fakeServer(a, RID, { answers });
  let release;
  sim.st.held.set("bin1", new Promise((r) => { release = r; }));
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await until(() => sim.st.calls.some((c) => c.m === "HELD"), 5000, "the second piece never reached the held request");
    eq(sim.st.posts.length, 1, "one piece is done");
    eq(t.q(".cs-cancel").hidden, false, "Cancel is shown while it runs");
    eq(t.q(".cs-start").disabled, true, "the start button is off while it runs");
    check(/Reading part 2 of 6/.test(t.text(".cs-status")), `progress: ${t.text(".cs-status")}`);
    t.click(".cs-cancel");
    eq(t.handle.state().running, false, "stopped");
    check(/^Stopped\./.test(t.text(".cs-status")), "it says so");
    const before = sim.st.calls.length;
    release();
    await sleep(120);
    eq(sim.st.calls.length, before, "no request after Cancel");
    eq(sim.st.posts.length, 1, "the late answer was not sent on");
    check(!/No clap-like sound found/.test(t.host.textContent), "a stopped search does not say 'nothing found'");
    check(/may be incomplete/.test(t.text(".cs-notes")), "the list says it may be incomplete");
    eq(t.all(".cs-item").length, 1, "what was found before stays");
    eq(t.q(".cs-start").disabled, false, "start again");
    eq(t.q(".cs-cancel").hidden, true, "Cancel is gone");
  });
});

add("tab: a search that is stopped before anything was found says so, and does not say that no clap exists", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);                                   // empty answers
  let release;
  sim.st.held.set("bin1", new Promise((r) => { release = r; }));
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await until(() => sim.st.calls.some((c) => c.m === "HELD"), 5000, "the second piece never reached the held request");
    t.click(".cs-cancel");
    release();
    await sleep(60);
    eq(t.q(".cs-results").hidden, false, "the result box is shown");
    eq(t.text(".cs-summary"), "Nothing that might be a clap was found before the search was stopped.", "the summary");
    check(!/No clap-like sound found/.test(t.host.textContent), "and it does not say 'No clap-like sound found'");
    check(/may be incomplete/.test(t.text(".cs-notes")), "and says the list may be incomplete");
    collect(t.host);
  });
  // stopped before the first piece was read: nothing to show at all
  const sim2 = fakeServer(a, RID);
  let release2;
  sim2.st.held.set("bin0", new Promise((r) => { release2 = r; }));
  await withTab(sim2, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await until(() => sim2.st.calls.some((c) => c.m === "HELD"), 5000, "no held request");
    t.click(".cs-cancel");
    release2();
    await sleep(60);
    eq(t.q(".cs-results").hidden, true, "no result box before a piece was read");
  });
});

add("tab: leaving the tab (onHide) cancels the same way and says why", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  let release;
  sim.st.held.set("plan", new Promise((r) => { release = r; }));
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await until(() => sim.st.calls.some((c) => c.m === "HELD"), 5000, "no plan request held");
    t.handle.onHide();
    eq(t.handle.state().running, false, "stopped");
    check(/left this tab/.test(t.text(".cs-status")), t.text(".cs-status"));
    const before = sim.st.calls.length;
    release();
    await sleep(100);
    eq(sim.st.calls.length, before, "nothing more was asked");
  });
});

add("tab: destroy() while a piece is on its way drops the answer without a trace", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  let release;
  sim.st.held.set("post", new Promise((r) => { release = r; }));
  const t = await mountTab(sim, { decode: impulsePiece(22050) });
  t.click(".cs-start");
  await until(() => sim.st.calls.some((c) => c.m === "HELD"), 5000, "no envelope request held");
  t.handle.destroy();
  eq(document.body.contains(t.host.querySelector(".cs-root")), false, "the page of the tab is gone");
  const before = sim.st.calls.length;
  release();
  await sleep(100);
  eq(sim.st.calls.length, before, "nothing more was asked");
  eq(t.handle.state().running, false, "not running");
  t.host.remove();
});

add("tab: a recording without sound says why in the server's words, asks for no sound, and the calculator still works", async () => {
  const a = await api();
  const reason = "This recording has no sound track.";
  const sim = fakeServer(a, RID, { setup: { has_audio: false, reason, code: "no_audio" } });
  await withTab(sim, {}, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(t.text(".cs-status"), reason, "the reason");
    eq(clapCalls(sim).map((c) => c.path.split("/clap/")[1]), ["setup"], "only the setup was asked");
    eq(t.q(".cs-start").disabled, false, "the button works again");
    t.q(".cs-time").value = "10:00:05";
    t.q(".cs-time").dispatchEvent(new Event("input"));
    t.q(".cs-use-screen").click();
    check(t.q(".cs-shift").value !== "", "the calculator still gives a number");
  });
});

add("tab: a refusal of the server (400 with its own sentence) is shown word for word and ends the search; earlier results stay", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { answers: (body, k) => ({ candidates: [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] }) });
  const sentence = "That stretch of sound is longer than GazeWake reads at one time.";
  sim.st.faults.set("plan#1", new a.ApiError(sentence, 400, { error: sentence, code: "window_too_long" }));          // the plan of the SECOND piece is refused
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(t.text(".cs-status"), sentence, "the server's sentence");
    eq(t.all(".cs-item").length, 1, "what was found before the refusal stays on the list");
    eq(t.q(".cs-start").disabled, false, "start again");
    eq(sim.st.posts.length, 1, "no more envelopes");
  });
});

add("tab: a lost connection during the envelope POST is worded as reading the sound, not as saving", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  sim.st.faults.set("post", new a.ApiError("GazeWake did not answer while saving the clap search. Check that the GazeWake window is still open.", 0));
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    const { TEXT } = await import("../js/clap_sync.js");
    eq(t.text(".cs-status"), TEXT.noAnswer, "the sentence");
    check(!/saving/.test(t.host.textContent), "nothing about saving");
  });
});

add("tab: a window that was closed (404) shows the page's own sentence", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  sim.st.faults.set("setup", new a.ApiError(`GazeWake could not find the clap search. ${a.STALE_TEXT}`, 404));
  await withTab(sim, {}, async (t) => {
    t.click(".cs-start");
    await t.idle();
    check(t.text(".cs-status").includes(a.STALE_TEXT), t.text(".cs-status"));
  });
});

add("tab: a sound the browser cannot decode gives one plain sentence, no crash and no list", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { audio: () => Uint8Array.from({ length: 4000 }, (_, i) => (i * 131 + 7) % 251).buffer });
  await withTab(sim, {}, async (t) => {                       // the REAL decoder, on bytes that are no sound
    t.click(".cs-start");
    await t.idle();
    const { TEXT } = await import("../js/clap_sync.js");
    eq(t.text(".cs-status"), TEXT.decodeFailed, "the sentence");
    eq(sim.st.posts.length, 0, "nothing was sent");
    eq(t.all(".cs-item").length, 0, "no list");
  });
  const sim2 = fakeServer(a, RID);
  await withTab(sim2, { decode: async () => { throw new Error("no"); } }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    const { TEXT } = await import("../js/clap_sync.js");
    eq(t.text(".cs-status"), TEXT.decodeFailed, "a decoder that throws: the same sentence");
  });
});

add("tab: a browser that decodes at another rate stops with a plain sentence", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  await withTab(sim, { decode: async () => ({ channels: [new Float32Array(44100)], sampleRate: 44100 }) }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    const { TEXT } = await import("../js/clap_sync.js");
    eq(t.text(".cs-status"), TEXT.rateWrong, "the sentence");
    eq(sim.st.posts.length, 0, "nothing was sent");
  });
});

add("tab: the real browser decoder reads a made-up sound (a 48 kHz stereo file with one burst), and the envelope of it reaches the server at the right block", async () => {
  const a = await api();
  // A .wav file is decoded by the same decodeAudioData as an AAC stream. Stereo, 48000 Hz, 2.5 s: seeded noise at -40 dB and, from 1.000 s, 2 ms of loud noise on the LEFT channel only.
  // The page resamples to 22050 Hz and averages the channels. The burst starts at sample 22050 of the resampled sound: block floor(22050 / 110) = 200 (the plan starts at 0: nothing is trimmed).
  const rate = 48000, n = Math.round(2.5 * rate);
  let s = 7;
  const rnd = () => { s = (s + 0x6D2B79F5) >>> 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  const left = new Float32Array(n), right = new Float32Array(n);
  for (let i = 0; i < n; i++) { left[i] = 0.01 * (2 * rnd() - 1); right[i] = 0.01 * (2 * rnd() - 1); }
  for (let i = 0; i < 96; i++) left[rate + i] += 0.9 * (2 * rnd() - 1);
  const wav = wavBytes([left, right], rate);
  const plan = (from, to) => ({ from_ms: from, to_ms: to, first_au: 0, n_au: 118, preroll_au: 0, bytes: wav.byteLength, start_ms: 0, window_start_ms: 0, end_ms: 2500, ms_per_sample: 1000 / rate, stretch: 1,
    sample_rate: rate, channels: 2, clamped: false, outside: null, drift_ms: 0, timing_gap: false });
  const sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 0, end_ms: 2500 }, plan, audio: () => wav.slice(0) });
  await withTab(sim, { durationMs: 2500 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.posts.length, 1, `one envelope (status: ${t.text(".cs-status")})`);
    const body = sim.st.posts[0];
    eq(body.start_ms, 0, "nothing trimmed at the start of the file");
    const hi = base64Bytes(body.hi);
    check(Math.abs(hi.length - Math.floor(2.5 * FS / 110)) <= 1, `${hi.length} blocks for 2.5 s (about 500)`);
    const peak = argmax(hi);
    check(peak >= 199 && peak <= 202, `the loudest high-band block is ${peak}; the burst is at block 200`);
    check(hi[peak] - hi[100] >= 40, `the burst stands out of the noise floor by at least 20 dB (${hi[peak]} against ${hi[100]})`);
  });
});

/** A 16-bit PCM .wav file (as an ArrayBuffer) of `channels` (arrays of -1..1) at `rate`. */
function wavBytes(channels, rate) {
  const nch = channels.length, n = channels[0].length, bytes = n * nch * 2;
  const buf = new ArrayBuffer(44 + bytes), v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + bytes, true); str(8, "WAVE"); str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, nch, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * nch * 2, true); v.setUint16(32, nch * 2, true); v.setUint16(34, 16, true); str(36, "data"); v.setUint32(40, bytes, true);
  let o = 44;
  for (let i = 0; i < n; i++) for (let c = 0; c < nch; c++) { v.setInt16(o, Math.max(-32768, Math.min(32767, Math.round(channels[c][i] * 32767))), true); o += 2; }
  return buf;
}

add("tab: nothing in a search is written: no PUT, no other POST, no reload of the data, no change of the shifts", async () => {
  const a = await api();
  const answers = (body, k) => ({ candidates: [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] });
  const sim = fakeServer(a, RID, { answers });
  await withTab(sim, { decode: impulsePiece(22050), alignmentOffsets: { wristband: 5 } }, async (t) => {
    const before = JSON.stringify(t.ctx.session.alignment);
    t.click(".cs-start");
    await t.idle();
    t.click(".cs-use");
    t.q(".cs-time").value = "10:00:03";
    t.q(".cs-time").dispatchEvent(new Event("input"));
    t.click(".cs-copy");
    t.click(".cs-open-alignment");
    eq(sim.st.violations, [], "no PUT and no POST but the envelope");
    eq(sim.st.calls.filter((c) => c.m === "POST").every((c) => /\/clap\/sound$/.test(c.path)), true, "the only POSTs go to the sound route");
    eq(t.events.filter(([ty]) => ty === "data:reload" || ty === "annotation:add" || ty === "select").length, 0, "no reload, no note, no selection");
    eq(JSON.stringify(t.ctx.session.alignment), before, "the saved shifts are unchanged");
    eq(t.opened, ["alignment"], "the only thing that happened to the drawer: the Alignment tab was opened on request");
  });
});

// ---------------------------------------------------------------- the calculator

/** Types the device time, picks the moment (ms on the recording clock) and returns what the calculator shows. */
function calc(t, deviceText, momentMs, device = "") {
  t.q(".cs-time").value = deviceText;
  t.q(".cs-time").dispatchEvent(new Event("input"));
  if (momentMs !== null) { t.ctx.clock.seek(momentMs, "test"); t.click(".cs-use-screen"); }
  if (device) { t.q(".cs-select[id$=device]").value = device; t.q(".cs-select[id$=device]").dispatchEvent(new Event("change")); }
  return { number: t.q(".cs-shift").value, sentence: t.text(".cs-sentence"), state: t.q(".cs-sentence").dataset.state, copyOff: t.q(".cs-copy").disabled };
}
const AT = (h, m, s, ms = 0) => Date.UTC(2026, 4, 28, h, m, s, ms) - T0_UTC_MS;       // the recording clock at that UTC clock time on 28 May 2026

add("calc: the example of the checklist, +19 s (video 10:04:31, other device 10:04:12), with its sentence and the number to copy", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  await withTab(sim, {}, async (t) => {
    const r = calc(t, "10:04:12", AT(10, 4, 31));
    eq(r.number, "19", "the number to type");
    eq(r.state, "ok", "state");
    check(r.sentence.includes("may be 19 seconds behind the video's clock") && r.sentence.includes("move 19 seconds later") && r.sentence.endsWith("Shift to type in the Alignment tab: +19 s."), r.sentence);
    eq(t.handle.state().copy, "19", "what the copy button copies");
    eq(t.q(".cs-copy").disabled, false, "the copy button is on");
    eq(t.text(".cs-moment"), "10:04:31.000 UTC (04:31.000 into the video)", "the moment is shown with its zone");
    check(t.text(".cs-sign").includes("A plus sign moves that device's data later"), "the sign rule is on the page");
    check(t.host.textContent.includes("audio-to-video offset of this recording: not measured"), "the unmeasured offset is stated beside the calculator too");
    collect(t.host);
  });
});

add("calc: the reverse sign (device 10:04:50, video 10:04:31 is -19 s, 'ahead' and 'earlier'), no shift, and fractions (+18.75)", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), {}, async (t) => {
    let r = calc(t, "10:04:50", AT(10, 4, 31));
    eq(r.number, "-19", "negative");
    check(r.sentence.includes("may be 19 seconds ahead of the video's clock") && r.sentence.includes("move 19 seconds earlier") && r.sentence.endsWith(": -19 s."), r.sentence);
    r = calc(t, "10:04:31", AT(10, 4, 31));
    eq(r.number, "0", "equal times");
    eq(r.sentence, "The two times are the same, so the other device may need no shift.", "the sentence");
    r = calc(t, "10:04:12.5", AT(10, 4, 31, 250));
    eq(r.number, "18.75", "video 10:04:31.250 minus device 10:04:12.5 is 18.75 s");
    check(r.sentence.includes("18.75 seconds behind") && r.sentence.endsWith(": +18.75 s."), r.sentence);
    r = calc(t, "10:04:30", AT(10, 4, 31));
    check(r.sentence.includes("1 second behind") && r.sentence.includes("move 1 second later"), `one second, singular: ${r.sentence}`);
  });
});

add("calc: times of day wrap the short way round (video 00:00:10, device 23:59:50 is +20 s; reversed -20 s)", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), { durationMs: 20 * 3600000 }, async (t) => {
    eq(calc(t, "23:59:50", AT(24, 0, 10)).number, "20", "after midnight on the video, before on the device: +20");
    eq(calc(t, "00:00:10", AT(23, 59, 50)).number, "-20", "the other way: -20");
  });
});

add("calc: a gap of more than an hour is refused in plain words, nothing to copy", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), {}, async (t) => {
    const r = calc(t, "08:04:12", AT(10, 4, 31));                         // 2 h 0 min 19 s = 7219 s: a device on UTC while the video is shown on UTC+2, for example
    eq(r.state, "error", "state");
    check(r.sentence.startsWith("The two times are 7219 seconds apart.") && r.sentence.includes("at most 3600 seconds (one hour)") && r.sentence.includes("same time zone"), r.sentence);
    eq([r.number, r.copyOff], ["", true], "no number");
    const edge = calc(t, "09:04:31", AT(10, 4, 31));                       // exactly 3600 s is allowed
    eq(edge.number, "3600", "exactly one hour");
    eq(calc(t, "09:04:30", AT(10, 4, 31)).state, "error", "3601 s is not");
  });
});

add("calc: an empty field is not zero; bad text, 12-hour clocks and impossible times get a plain sentence", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), {}, async (t) => {
    let r = calc(t, "", AT(10, 4, 31));
    eq([r.number, r.copyOff, r.sentence], ["", true, "Choose a moment in the video and type the clock time of the other device to get a number."], "empty: nothing, not 00:00:00");
    eq(r.state, "idle", "not shown as an error");
    for (const [text, part] of [["abc", "does not look like a clock time"], ["25:00:00", "does not look like a clock time"], ["10:61", "does not look like a clock time"], ["10:04:60", "does not look like a clock time"], ["10:04:12 pm", "24-hour clock"], ["10.04.12", "does not look like a clock time"]]) {
      r = calc(t, text, null);
      check(r.sentence.includes(part), `${text}: ${r.sentence}`);
      if (/pm$/.test(text)) eq(r.sentence, "Please use a 24-hour clock, for example 14:04:12 instead of 2:04:12 pm.", "the sentence for a 12-hour clock");
      eq([r.number, r.state], ["", "error"], `${text}: no number`);
    }
    // the moment (10:04:31) stays chosen from the line above
    for (const [text, want] of [["10:04", "31"], ["10:4:12", ""], [" 10:04:12 ", "19"], ["10:04:12,5", "18.5"], ["9:04:31", "3600"]]) eq(calc(t, text, null).number, want, `typed "${text}"`);
    eq(calc(t, "09:04:12", null).state, "error", "an hour and 19 s is too much");
  });
});

add("calc: while a time is being typed the page does not complain (it says 'keep typing', once); it complains at once when the text cannot become a time, and when the box is left", async () => {
  const a = await api();
  const m = await import("../js/clap_sync.js");
  await withTab(fakeServer(a, RID), {}, async (t) => {
    t.ctx.clock.seek(AT(10, 4, 31), "test");
    t.click(".cs-use-screen");
    const box = t.q(".cs-time"), line = t.q(".cs-sentence");
    const type = (text) => { box.value = text; box.dispatchEvent(new Event("input")); return { sentence: line.textContent, state: line.dataset.state, number: t.q(".cs-shift").value }; };
    // every step of typing "10:04:12" one key at a time: "1" "10" "10:" "10:0" are still on their way, "10:04" is already a time (the minute, no second), "10:04:" "10:04:1" are on their way again
    const hint = m.TEXT.keepTyping;
    for (const text of ["1", "10", "10:", "10:0", "10:04:", "10:04:1", "10:04:12."]) {
      const r = type(text);
      eq([r.sentence, r.state, r.number], [hint, "idle", ""], `"${text}" is still being typed`);
    }
    eq(type("10:04").number, "31", "10:04 is a time: the video clock is 10:04:31, the device 10:04:00");
    eq(type("10:04:12").number, "19", "the whole time");
    // the same words are not written into the live line again and again: one text node stays while the person types on
    type("1");
    const node = line.firstChild;
    for (const text of ["10", "10:", "10:0"]) type(text);
    check(line.firstChild === node && line.firstChild.nodeValue === hint, "the hint is written once, not at every key (a screen reader would read it again each time)");
    // a text that can no longer become a time is met at once
    for (const text of ["abc", "25", "2a", "10:61", "10:04:60", "10.04", "10:04:12 pm", "1:2:3:4"]) {
      const r = type(text);
      eq([r.state, r.sentence === hint], ["error", false], `"${text}" cannot become a time`);
    }
    // a text that could still become a time is complained about when the box is left or Enter is pressed (the 'change' event)
    type("10");
    box.dispatchEvent(new Event("change"));
    eq([line.dataset.state, line.textContent.includes("does not look like a clock time")], ["error", true], "left the box with 10: now it is said");
    eq(type("10:").sentence, hint, "and typing on is friendly again");
    // the pure test of the prefix
    eq(["", "1", "10", "10:", "10:04", "10:04:12", "10:04:12.", "10:04:12.5", "23", "9:", " 10:04 "].map((x) => m.couldBecomeClockTime(x)), [true, true, true, true, true, true, true, true, true, true, true], "possible");
    eq(["abc", "24", "30", "10:60", "10:04:60", "10.04", "1:2:3:4", "10:04:12.1234567", "-1", "10 04"].map((x) => m.couldBecomeClockTime(x)), [false, false, false, false, false, false, false, false, false, false], "impossible");
    collect(t.host);
  });
});

add("calc: seconds 60 is not a time and 59 is; a moment is rounded to the microsecond, so that 19999.999999999996 ms is 20 s", async () => {
  const a = await api();
  const m = await import("../js/clap_sync.js");
  eq(["ms" in m.parseClockTime("10:04:59"), "ms" in m.parseClockTime("10:04:60"), "ms" in m.parseClockTime("10:59:59"), "ms" in m.parseClockTime("10:60:00"), "ms" in m.parseClockTime("23:59:59"), "ms" in m.parseClockTime("24:00:00")],
    [true, false, true, false, true, false], "the largest second, minute and hour");
  await withTab(fakeServer(a, RID), {}, async (t) => {
    t.ctx.clock.seek(19999.999999999996, "test");                       // a time worked out in floating point: 20 s less a rounding error
    t.click(".cs-use-screen");
    eq(t.handle.state().moment.ms, 20000, "rounded: exactly 20 s");
    eq(t.text(".cs-moment"), "10:00:20.000 UTC (00:20.000 into the video)", "shown as 20.000, not 19.999");
    t.q(".cs-time").value = "10:00:01";
    t.q(".cs-time").dispatchEvent(new Event("input"));
    eq(t.q(".cs-shift").value, "19", "10:00:20 minus 10:00:01");
  });
});

add("page: the three plain statements are on the page in their words (reads and does not store, nothing changed, not measured)", async () => {
  const a = await api();
  const m = await import("../js/clap_sync.js");
  eq(m.TEXT.nothingChanged, "Nothing is changed from this tab: your time shifts and notes stay as they are.", "the words");
  await withTab(fakeServer(a, RID), {}, async (t) => {
    eq(t.text(".cs-unchanged"), m.TEXT.nothingChanged, "on the page");
    check(t.text(".cs-reads").includes("does not play the sound and does not store it") && t.text(".cs-reads").includes("not designed to be understood as speech"), "reads and does not store");
    check(t.text(".cs-limit").includes("audio-to-video offset of this recording: not measured"), "not measured");
  });
});

add("tab: the focus: the start button hands it to Cancel and takes it back; a person who is elsewhere is left alone; Jump gives it up so that Space plays the video", async () => {
  const a = await api();
  const answers = (body, k) => ({ candidates: k === 0 ? [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] });
  const setup = { has_audio: true, start_ms: 0, end_ms: 60000 };
  const sim = fakeServer(a, RID, { answers, setup });
  let release;
  sim.st.held.set("bin0", new Promise((r) => { release = r; }));
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.q(".cs-start").focus();
    eq(document.activeElement === t.q(".cs-start"), true, "the start button has the focus");
    t.click(".cs-start");
    eq(document.activeElement === t.q(".cs-cancel"), true, "while it runs the focus is on Cancel (a disabled button would have dropped it to the page, and Escape would not be heard)");
    release();
    await t.idle();
    eq(document.activeElement === t.q(".cs-start"), true, "when it has finished the focus is back on the start button");
    // Jump, pressed from the keyboard (the button has the focus), gives the focus up, so that Space reaches the player (main.js leaves Space on a focused button to the button)
    const jump = t.q(".cs-jump");
    jump.focus();
    eq(document.activeElement === jump, true, "Jump has the focus before it is pressed");
    jump.click();
    eq(document.activeElement === document.body, true, "after Jump the focus is on the page: Space and S belong to the player again");
  });
  // Cancel from the keyboard
  const sim2 = fakeServer(a, RID, { answers, setup });
  let release2;
  sim2.st.held.set("bin0", new Promise((r) => { release2 = r; }));
  await withTab(sim2, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.q(".cs-start").focus();
    t.click(".cs-start");
    await until(() => sim2.st.calls.some((c) => c.m === "HELD"), 5000, "nothing was held");
    eq(document.activeElement === t.q(".cs-cancel"), true, "Cancel has the focus");
    t.click(".cs-cancel");
    eq(document.activeElement === t.q(".cs-start"), true, "after Cancel the focus is on the start button, not lost");
    release2();
  });
  // a person who has gone elsewhere is not pulled back: the time box has the focus when the search ends
  await withTab(fakeServer(a, RID, { answers, setup }), { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.click(".cs-start");
    t.q(".cs-time").focus();
    await t.idle();
    eq(document.activeElement === t.q(".cs-time"), true, "the focus stayed where the person put it");
  });
});

add("tab: Cancel, leaving the tab and destroy() while the sound is being decoded drop the result: no summary is sent or listed", async () => {
  const a = await api();
  for (const how of ["cancel", "hide", "destroy"]) {
    const answers = (body) => ({ candidates: [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] });
    const sim = fakeServer(a, RID, { answers });
    let release;
    const gate = new Promise((r) => { release = r; });
    const asked = [];
    const decode = async () => { asked.push(1); await gate; return impulsePiece(22050)(); };            // the decoder is the longest wait of a piece: held here
    const t = await mountTab(sim, { decode });
    try {
      t.click(".cs-start");
      await until(() => asked.length === 1, 5000, `${how}: the decoder was not asked`);
      eq(sim.st.posts.length, 0, `${how}: nothing is sent while the sound is being decoded`);
      if (how === "cancel") t.click(".cs-cancel");
      else if (how === "hide") t.handle.onHide();
      else t.handle.destroy();
      const before = sim.st.calls.length;
      release();
      await sleep(150);
      eq(sim.st.posts.length, 0, `${how}: the result of the decoding was dropped: no summary was sent`);
      eq(sim.st.calls.length, before, `${how}: nothing more was asked`);
      eq(asked.length, 1, `${how}: no second piece was begun`);
      if (how !== "destroy") {
        eq(t.handle.state().found, [], `${how}: nothing was listed`);
        eq(t.handle.state().running, false, `${how}: not running`);
        check(/^Stopped/.test(t.text(".cs-status")), `${how}: ${t.text(".cs-status")}`);
        eq(t.all(".cs-item").length, 0, `${how}: no entry`);
      }
    } finally {
      t.done();
    }
  }
});

add("tab: every search says that the edges of the stretch are not searched (found or not)", async () => {
  const a = await api();
  const m = await import("../js/clap_sync.js");
  for (const found of [false, true]) {
    const answers = (body, k) => ({ candidates: found && k === 0 ? [{ t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] });
    await withTab(fakeServer(a, RID, { answers, setup: { has_audio: true, start_ms: 0, end_ms: 60000 } }), { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
      t.click(".cs-start");
      await t.idle();
      check(t.all(".cs-note").some((n) => n.textContent === m.TEXT.edges), `found ${found}: the note on the edges is shown`);
      check(/about a tenth of a second/.test(m.TEXT.edges) && /about a sixth of a second/.test(m.TEXT.edges) && /at an edge can be missed/.test(m.TEXT.edges), "and says which edges");
    });
  }
});

add("calc: no video moment chosen yet asks for one; the time on the screen is the frame that shows (ctx.scene.frameMs) before the clock", async () => {
  const a = await api();
  const scene = { frameMs: () => AT(10, 4, 31) };
  await withTab(fakeServer(a, RID), { scene }, async (t) => {
    t.q(".cs-time").value = "10:04:12";
    t.q(".cs-time").dispatchEvent(new Event("input"));
    eq(t.q(".cs-shift").value, "", "no moment: no number");
    eq(t.text(".cs-moment"), "Not chosen yet", "the moment");
    t.ctx.clock.seek(AT(10, 9, 0), "test");                              // the clock is elsewhere than the picture that shows
    t.click(".cs-use-screen");
    eq(t.q(".cs-shift").value, "19", "the picture that shows (10:04:31), not the clock (10:09:00)");
  });
  await withTab(fakeServer(a, RID), { scene: { frameMs: () => NaN } }, async (t) => {
    t.q(".cs-time").value = "10:04:12";
    t.q(".cs-time").dispatchEvent(new Event("input"));
    t.ctx.clock.seek(AT(10, 4, 31), "test");
    t.click(".cs-use-screen");
    eq(t.q(".cs-shift").value, "19", "no usable frame time: the clock");
  });
});

add("calc: the devices of the Alignment tab are offered; the sentence names the device and says what is saved now", async () => {
  const a = await api();
  const sim = fakeServer(a, RID);
  await withTab(sim, { alignmentOffsets: { wristband: 5 } }, async (t) => {
    await until(() => !t.q(".cs-select[id$=device]").closest(".cs-field").hidden, 3000, "the device list did not arrive");
    eq([...t.q(".cs-select[id$=device]").options].map((o) => o.textContent), ["(not chosen)", "Wristband", 'Imported file "acc"'], "the choices");
    sim.st.alignment = { ...sim.st.alignment, offsets_s: { wristband: 5 } };
    t.handle.onShow();                                                    // the saved shifts are read again when the tab is shown
    await sleep(60);
    const r = calc(t, "10:04:12", AT(10, 4, 31), "wristband");
    check(r.sentence.includes("the clock of Wristband may be 19 seconds behind"), r.sentence);
    check(t.text(".cs-saved").startsWith("Saved now for this device: +5 s.") && t.text(".cs-saved").includes("replaces the saved one"), t.text(".cs-saved"));
    eq(r.number, "19", "the number is the whole shift, not 19 - 5");
    t.q(".cs-select[id$=device]").value = "imported: acc";
    t.q(".cs-select[id$=device]").dispatchEvent(new Event("change"));
    eq(t.q(".cs-saved").hidden, true, "a device without a saved shift shows no 'saved now'");
    eq(sim.st.violations, [], "only reads");
  });
  const down = fakeServer(a, RID);
  down.st.faults = new Map();
  const broken = { ...down.api, getJson: async (p) => { if (/alignment$/.test(p)) throw new a.ApiError("no", 500); return down.api.getJson(p); } };
  await withTab({ st: down.st, api: broken }, {}, async (t) => {
    await sleep(60);
    eq(t.q(".cs-select[id$=device]").closest(".cs-field").hidden, true, "no device list: the choice is hidden");
    check(calc(t, "10:04:12", AT(10, 4, 31)).number === "19", "and the calculator works");
  });
});

add("calc: a device whose clock shows UTC while the video clock is shown in Vienna (+2 h in summer) is read as UTC when asked", async () => {
  const a = await api();
  const m = await import("../js/clap_sync.js");
  // The recording starts at 08:00:00 UTC = 10:00:00 in Vienna (CEST, UTC+2) on 28 May 2026. The moment 271000 ms is 10:04:31 in Vienna and 08:04:31 UTC.
  // A device that shows 08:04:12 and runs on UTC is 19 s behind: +19 s. Read in the video's zone the two times are 2 h 0 min 19 s = 7219 s apart: refused.
  eq(m.utcClockMs(String(BigInt(Date.UTC(2026, 4, 28, 8, 0, 0)) * 1000000n), 271000), 8 * 3600000 + 4 * 60000 + 31000, "utcClockMs");
  eq(m.utcClockMs(String(BigInt(Date.UTC(2026, 4, 28, 23, 59, 59)) * 1000000n), 2000), 1000, "past midnight UTC");
  eq(m.utcClockMs("x", 1), null, "unusable");
  await withTab(fakeServer(a, RID), { tz: "Europe/Vienna", t0Utc: Date.UTC(2026, 4, 28, 8, 0, 0) }, async (t) => {
    check(t.q(".cs-zone").options[0].textContent === "The same time zone as the video clock (Europe/Vienna)", "the first choice names the zone of the video clock");
    eq([...t.q(".cs-zone").options].map((o) => o.value), ["video", "utc"], "the choices");
    t.q(".cs-time").value = "08:04:12";
    t.q(".cs-time").dispatchEvent(new Event("input"));
    t.ctx.clock.seek(271000, "test");
    t.click(".cs-use-screen");
    eq(t.text(".cs-moment"), "10:04:31.000 CEST (04:31.000 into the video)", "the video clock is shown in Vienna time");
    eq([t.q(".cs-shift").value, t.q(".cs-sentence").dataset.state], ["", "error"], "read in the video's zone: 7219 s apart, refused");
    t.q(".cs-zone").value = "utc";
    t.q(".cs-zone").dispatchEvent(new Event("change"));
    eq(t.q(".cs-shift").value, "19", "read as UTC: +19 s");
    check(t.text(".cs-zone-note") === "The other device's time was read as UTC, the video's clock time is shown in Europe/Vienna.", t.text(".cs-zone-note"));
    eq(t.q(".cs-zone-note").hidden, false, "the note is shown");
    t.q(".cs-zone").value = "video";
    t.q(".cs-zone").dispatchEvent(new Event("change"));
    t.q(".cs-time").value = "10:04:12";                                  // (in the video's zone, 10:04:12 is 19 s before 10:04:31)
    t.q(".cs-time").dispatchEvent(new Event("input"));
    eq(t.q(".cs-shift").value, "19", "read in the video's zone: +19 s");
    eq(t.q(".cs-zone-note").hidden, true, "and the note is gone when the video's zone is chosen again");
  });
});

add("calc: the Alignment tab link opens that tab (and nothing else)", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), {}, async (t) => {
    t.click(".cs-open-alignment");
    eq(t.opened, ["alignment"], "ctx.analysis.open('alignment')");
    check(t.q(".cs-open-alignment").tagName === "BUTTON", "a real button");
  });
});

add("calc: the number can be copied; when the browser refuses, the number is selected and the page says what to do", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), {}, async (t) => {
    calc(t, "10:04:12", AT(10, 4, 31));
    const written = [];
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (x) => { written.push(x); } } });
    try {
      t.click(".cs-copy");
      await sleep(30);
      eq(written, ["19"], "what was copied");
      check(t.events.some(([ty, d]) => ty === "status" && d.text === "Copied: 19"), "said on the status line");
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async () => { throw new Error("denied"); } } });
      t.click(".cs-copy");
      await sleep(30);
      check(t.events.some(([ty, d]) => ty === "status" && /Select the number in the box and press Ctrl\+C/.test(d.text)), "the refusal is explained");
      eq(t.q(".cs-shift").readOnly, true, "the box can be selected by hand but not typed in");
    } finally {
      delete navigator.clipboard;
    }
  });
});

add("calc: the pure functions (parseClockTime, shiftBetween, clockOfDayMs, shiftSentence, chooseWindow)", async () => {
  const m = await import("../js/clap_sync.js");
  const H = 3600000;
  eq([m.parseClockTime("10:04:12").ms, m.parseClockTime("0:00").ms, m.parseClockTime("23:59:59.999").ms, m.parseClockTime("12:30:00,5").ms], [10 * H + 4 * 60000 + 12000, 0, 24 * H - 1, 12 * H + 30 * 60000 + 500], "milliseconds since midnight");
  eq([m.parseClockTime("").message === m.TEXT.emptyTime, "ms" in m.parseClockTime("24:00:00"), "ms" in m.parseClockTime("1:2:3")], [true, false, false], "refusals");
  eq([m.shiftBetween(10 * H + 4 * 60000 + 31000, 10 * H + 4 * 60000 + 12000), m.shiftBetween(10 * H, 10 * H + 5000), m.shiftBetween(10000, 24 * H - 10000), m.shiftBetween(24 * H - 10000, 10000)], [19, -5, 20, -20], "the shift (video minus device), the short way round");
  eq(m.shiftBetween(0.4, 0), 0, "less than half a millisecond is no shift");
  eq([m.clockOfDayMs("10:04:31.250"), m.clockOfDayMs("--:--:--.---")], [10 * H + 4 * 60000 + 31250, null], "the formatter's text");
  eq(m.shiftSentence(0), "The two times are the same, so the other device may need no shift.", "zero");
  check(m.shiftSentence(-2.5, "Wristband").startsWith("If both times belong to the same clap, the clock of Wristband may be 2.5 seconds ahead"), m.shiftSentence(-2.5, "Wristband"));
  const w = (scope, over = {}) => m.chooseWindow(scope, { startMs: 1000, endMs: 3601000, playheadMs: 2000000, selection: null, ...over });
  eq(w("first"), { from_ms: 1000, to_ms: 601000, label: "the first 10 minutes" }, "the first 10 minutes start at the start of the sound");
  eq(w("playhead"), { from_ms: 1700000, to_ms: 2300000, label: "the 10 minutes around the playhead" }, "5 minutes either side of 2000 s");
  eq(w("playhead", { playheadMs: 100000 }), { from_ms: 1000, to_ms: 400000, label: "the 10 minutes around the playhead" }, "cut at the start");
  eq(w("whole"), { from_ms: 1000, to_ms: 3601000, label: "the whole recording" }, "all of it");
  eq(w("selection", { selection: { t0_ms: 5000, t1_ms: 9000 } }), { from_ms: 5000, to_ms: 9000, label: "the marked stretch" }, "the marked stretch");
  eq([w("selection"), w("selection", { selection: { t0_ms: 5000, t1_ms: 5000 } }), w("selection", { selection: { t0_ms: 4e6, t1_ms: 5e6 } }), m.chooseWindow("first", { startMs: 5, endMs: 5 })], [null, null, null, null], "nothing to read");
  eq(m.clapAvailable({ features: ["clap_sync"] }) && !m.clapAvailable({ features: [] }) && !m.clapAvailable({}) && !m.clapAvailable(null), true, "the gate");
});

add("tab: a marked stretch is offered only while there is one", async () => {
  const a = await api();
  let sel = null;
  await withTab(fakeServer(a, RID), {}, async (t) => {
    const option = () => [...t.q(".cs-select").options].find((o) => o.value === "selection");
    eq(option().disabled, true, "no selection: the choice is off");
    t.ctx.selection.get = () => ({ t0_ms: 1000, t1_ms: 9000, source: "test" });
    t.handle.onShow();
    eq(option().disabled, false, "a stretch is marked: on");
    t.q(".cs-select").value = "selection";
    t.ctx.selection.get = () => sel;
    t.handle.onShow();
    eq([option().disabled, t.q(".cs-select").value], [true, "first"], "the mark is gone: back to the first 10 minutes");
  });
});

add("tab: the controls are real, named and reachable (buttons, labelled inputs, a live status, a labelled progress bar)", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { answers: (b, k) => ({ candidates: k === 0 ? [{ t_ms: b.start_ms + 3000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] }) });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    for (const b of t.all("button")) {
      eq(b.type, "button", `type of ${b.textContent}`);
      check((b.getAttribute("aria-label") || b.textContent).trim().length > 0, "a button without a name");
      check(b.tabIndex >= 0, "a button that cannot be reached");
    }
    for (const c of t.all("input, select")) {
      const named = c.labels && c.labels.length ? c.labels[0].textContent.trim() : c.getAttribute("aria-label");
      check(named && named.length > 3, `a control without a label: ${c.className}`);
    }
    for (const live of t.all("[role=status]")) eq(live.getAttribute("aria-live"), "polite", "live regions are polite");
    check(t.q(".cs-progress").getAttribute("aria-label"), "the progress bar has a name");
    check(t.q(".cs-list").getAttribute("aria-label"), "the list has a name");
    check(!t.all("[tabindex]").some((e) => Number(e.getAttribute("tabindex")) > 0), "no positive tabindex");
    eq(t.all("h3").map((h) => h.textContent), ["Sounds that might be claps", "Turn two clap times into a time shift"], "the headings");
    collect(t.host);
  });
});

add("tab: the words are plain and careful (no figure with give-or-take, no confirmed or exact claims, nothing about who or how a person felt)", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { answers: (b, k) => ({ candidates: k === 0 ? [{ t_ms: b.start_ms + 3000, over_db: 24.4, decay_db: 12, strength: "clear", reason: REASON, text: "" }] : [] }) });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 60000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    calc(t, "10:00:01", 5000);
    const all = collect(t.host).join(" | ");
    for (const bad of [/give or take/i, /\u00b1/, /\bconfirm/i, /\bexact/i, /\baccura/i, /\bproves?\b/i, /\bspeaker/i, /\bemotion/i, /\bidentif/i, /\btranscri/i, /\bsure\b/i]) {
      check(!bad.test(all), `the words ${bad} must not appear: ${all.match(bad) && all.match(bad)[0]}`);
    }
    check(/not designed to be understood as speech/.test(all), "the privacy sentence says what the summary is not designed for");
    check(!/\bvoice\b/i.test(all.replace(/other people's voices/g, "")), "voices are mentioned only as a warning that a sound track can hold other people's");
  });
});

add("tab: where to look (the playhead, the whole recording, the marked stretch) decides the windows that are asked for", async () => {
  const a = await api();
  // playhead at 2000 s: 5 minutes either side = 1700 s .. 2300 s = 600 s -> pieces from 1700, 1817.5, 1935, 2052.5, 2170, 2287.5 s (the last one ends at 2300 s)
  let sim = fakeServer(a, RID);
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 7200000 }, async (t) => {
    t.ctx.clock.seek(2000000, "test");
    t.q(".cs-select").value = "playhead";
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.plans[0], [1700000, 1820000], "the first piece");
    eq(sim.st.plans.length, 6, "six pieces");
    eq(sim.st.plans[5], [2287500, 2300000], "the last piece ends 5 minutes after the playhead");
  });
  // the whole of a 125 s sound track: [0, 120 s) and [117.5 s, 125 s)
  sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 0, end_ms: 125000 } });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 125000 }, async (t) => {
    t.q(".cs-select").value = "whole";
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.plans, [[0, 120000], [117500, 125000]], "the whole recording");
    check(t.text(".cs-summary").startsWith("No clap-like sound found in the whole recording."), t.text(".cs-summary"));
  });
  // the marked stretch 5 s .. 9 s: one piece
  sim = fakeServer(a, RID);
  await withTab(sim, { decode: impulsePiece(22050), selection: { t0_ms: 5000, t1_ms: 9000, source: "test" } }, async (t) => {
    t.handle.onShow();
    t.q(".cs-select").value = "selection";
    t.click(".cs-start");
    await t.idle();
    eq(sim.st.plans, [[5000, 9000]], "the marked stretch");
    check(t.text(".cs-summary").startsWith("No clap-like sound found in the marked stretch."), "and it is named in the result");
  });
  // a stretch that lies after the end of the sound track
  sim = fakeServer(a, RID, { setup: { has_audio: true, start_ms: 0, end_ms: 60000 } });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 600000, selection: { t0_ms: 100000, t1_ms: 200000, source: "test" } }, async (t) => {
    t.handle.onShow();
    t.q(".cs-select").value = "selection";
    const { TEXT } = await import("../js/clap_sync.js");
    t.click(".cs-start");
    await t.idle();
    eq(t.text(".cs-status"), TEXT.nothingToRead, "nothing to read");
    eq(sim.st.plans.length, 0, "no plan asked for");
  });
});

add("tab: a plan that says the stretch is outside the sound track is skipped with a note; an uneven time stamp is mentioned", async () => {
  const a = await api();
  const base = (from, to) => ({ from_ms: from, to_ms: to, first_au: 5, n_au: 100, preroll_au: 2, bytes: 1000, start_ms: from - PLAN_PREROLL_MS, window_start_ms: from, end_ms: to, ms_per_sample: 1000 / 48000, stretch: 1,
    sample_rate: 48000, channels: 2, clamped: false, outside: null, drift_ms: 0, timing_gap: false });
  const plan = (from, to, k) => (k === 0 ? { ...base(from, to), n_au: 0, first_au: 0, outside: "after", start_ms: null, window_start_ms: null, end_ms: null, ms_per_sample: null, stretch: null } : { ...base(from, to), timing_gap: true, drift_ms: 12 });
  const sim = fakeServer(a, RID, { plan });
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    const { TEXT } = await import("../js/clap_sync.js");
    eq(sim.st.posts.length, 5, "the first of six pieces was outside the sound track and not read");
    const notes = t.all(".cs-note").map((n) => n.textContent);
    check(notes.includes(TEXT.outsideParts) && notes.includes(TEXT.unevenTime), notes.join(" | "));
    check(notes.includes(TEXT.unevenSize(12)) && notes.some((n) => n.includes("up to 12 ms")), "the size of the stray is stated: " + notes.join(" | "));
    eq(notes.filter((n) => n.includes("stray from an even pace")).length, 1, "and stated once, not once per piece");
    eq(sim.of("BIN", /./).length, 5, "and its frames were not fetched");
  });
});

add("tab: a long list shows the 40 sounds that stand out most, in time order, and says so", async () => {
  const a = await api();
  // 50 sounds, 1 s apart, the one at second j standing out by 10 + j dB (j = 0 .. 49): the 40 strongest are j = 10 .. 49
  const answers = (b, k) => ({ candidates: k === 0 ? Array.from({ length: 50 }, (_, j) => ({ t_ms: 3000 + 1000 * j, peak_ms: 3010 + 1000 * j, over_db: 10 + j, decay_db: 12, low_rise_db: 1, strength: "weak", reason: "Weak: it stands out by only about 10 dB.", text: "" })) : [] });
  const sim = fakeServer(a, RID, { answers, setup: { has_audio: true, start_ms: 0, end_ms: 90000 } });
  await withTab(sim, { decode: impulsePiece(22050), durationMs: 90000 }, async (t) => {
    t.click(".cs-start");
    await t.idle();
    eq(t.handle.state().found.length, 50, "all fifty are kept");
    const rows = t.all(".cs-item");
    eq(rows.length, 40, "forty are listed");
    eq(rows.map((r) => Number(r.dataset.t)).slice(0, 2), [13000, 14000], "the first listed is j = 10 (13 s), the weakest ten are left out");
    eq(rows.map((r) => Number(r.dataset.t)).every((x, i, arr) => i === 0 || x > arr[i - 1]), true, "in time order");
    eq(t.text(".cs-summary"), "50 sounds might be claps. The list shows the 40 that stand out most.", "the summary");
  });
});

add("tab: Escape in the time box moves the focus out of the box and leaves the key to the drawer for the next press", async () => {
  const a = await api();
  await withTab(fakeServer(a, RID), {}, async (t) => {
    const input = t.q(".cs-time");
    input.focus();
    eq(document.activeElement, input, "focus");
    const ev = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    input.dispatchEvent(ev);
    eq(ev.defaultPrevented, true, "the key was used up here (the drawer ignores a key that has been used)");
    check(document.activeElement !== input, "the focus left the box");
    const other = new KeyboardEvent("keydown", { key: "Escape", ctrlKey: true, bubbles: true, cancelable: true });
    input.dispatchEvent(other);
    eq(other.defaultPrevented, false, "with Ctrl the key is not touched");
  });
});

add("api: the new nouns make the page's failure messages name what was being asked for", async () => {
  const a = await api();
  const real = window.fetch;
  window.fetch = async () => new Response("{}", { status: 404, headers: { "Content-Type": "application/json" } });
  try {
    for (const [path, noun] of [[`api/rec/${RID}/clap/setup`, "the clap search"], [`api/rec/${RID}/clap/audio_plan?from_ms=0&to_ms=1`, "the clap search"], [`api/rec/${RID}/clap/audio.aac?first_au=0&n_au=1`, "the sound of the recording"]]) {
      let message = "";
      try { await a.getJson(path); } catch (e) { message = e.message; }
      check(message.startsWith(`GazeWake could not find ${noun}.`), `${path}: ${message}`);
    }
    let message = "";
    try { await a.postJson(`api/rec/${RID}/clap/sound`, { x: 1 }); } catch (e) { message = e.message; }
    check(message.startsWith("GazeWake could not find the clap search."), message);
  } finally {
    window.fetch = real;
  }
});

add("drawer: the tab is shown only when the server has the feature; tab ids are unique", async () => {
  const [{ TABS }, { mount: mountAnalysis, visibleTabs }] = await Promise.all([import("../js/features.js"), import("../js/analysis.js")]);
  const entry = TABS.find((x) => x.id === "clap");
  eq(entry, { id: "clap", label: "Clap", module: "./clap_sync.js", feature: "clap_sync" }, "the entry of features.js");
  eq(TABS.filter((x) => x.feature === "clap_sync").length, 1, "one entry");
  eq(new Set(TABS.map((x) => x.id)).size, TABS.length, "unique ids");
  eq(visibleTabs(TABS, { features: ["metrics", "alignment", "aoi"] }).map((x) => x.id), ["metrics", "gaze", "alignment", "aoi"], "without the feature: no Clap tab");
  eq(visibleTabs(TABS, { features: ["metrics", "alignment", "aoi", "clap_sync"] }).map((x) => x.id), ["metrics", "gaze", "alignment", "aoi", "clap"], "with it");
  eq(visibleTabs(TABS, {}).map((x) => x.id).includes("clap"), true, "a session without a list shows every tab (the tab then explains itself)");
  check(TABS.length <= 11, "the drawer is built for at most eleven tabs");
});

add("drawer: the real drawer loads the tab when it is opened, makes no sound request, and the tab leaves cleanly", async () => {
  const a = await api();
  const [{ mount: mountAnalysis }, { TABS }, { Clock }, { makeFmt }] = await Promise.all([import("../js/analysis.js"), import("../js/features.js"), import("../js/clock.js"), import("../js/transport.js")]);
  const sim = fakeServer(a, RID);
  const session = { rid: RID, features: ["metrics", "alignment", "aoi", "clap_sync"], duration_ms: 60000, tz: "UTC", t0_ns: String(BigInt(T0_UTC_MS) * 1000000n), tracks: [], alignment: { revision: 0, offsets_s: {} } };
  const made = !document.getElementById("app");
  const app = document.getElementById("app") || Object.assign(document.createElement("div"), { id: "app" });
  const host = document.createElement("div");
  host.className = "analysis";
  app.append(host);
  if (made) document.body.append(app);
  const bus = new EventTarget();
  const ctx = { session, clock: new Clock(60000), bus, api: sim.api, fmt: makeFmt(session), selection: { get: () => null, on() {}, off() {} } };
  host.style.width = "393px";                                        // the drawer of a 1366 x 768 screen at 125 %
  const drawer = mountAnalysis(host, ctx, { tabs: TABS });           // the five real tabs; only the one that is opened is loaded
  try {
    eq([...host.querySelectorAll(".an-tab")].map((b) => b.textContent), ["Metrics", "Gaze", "Alignment", "Areas", "Clap"], "the tabs");
    ctx.analysis.open("clap");
    await until(() => host.querySelector(".cs-start"), 5000, "the tab did not load");
    const bar = host.querySelector(".an-tabs").getBoundingClientRect();
    const lines = new Set([...host.querySelectorAll(".an-tab")].map((x) => Math.round(x.getBoundingClientRect().top)));
    check(lines.size <= 2, `the five real tabs need ${lines.size} lines in a drawer ${Math.round(bar.width)} px wide`);
    check([...host.querySelectorAll(".an-tab")].every((x) => { const r = x.getBoundingClientRect(); return r.left >= bar.left - 1 && r.right <= bar.right + 1; }), "every tab lies inside the tab bar");
    await sleep(40);
    eq(clapCalls(sim).length, 0, "opening the drawer asks for no sound");
    drawer.destroy();
    eq(host.querySelector(".cs-root"), null, "destroy removes the tab");
  } finally {
    host.remove();
    if (made) app.remove();
    a.prefs.remove("analysis");
  }
});

add("layout: in a drawer 393 px wide nothing runs over the side, with a result list and an error showing", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { answers: (b, k) => ({ candidates: k < 3 ? [0, 1, 2, 3].map((j) => ({ t_ms: b.start_ms + 5000 + 20000 * j, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" })) : [] }) });
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    const link = [...document.querySelectorAll('link[rel~="stylesheet"]')].find((l) => /clap_sync\.css/.test(l.href));
    check(link, "the style sheet is linked");
    await until(() => link.sheet, 5000, "the style sheet did not load");
    t.click(".cs-start");
    await t.idle();
    calc(t, "xx", AT(10, 4, 31));
    const over = [t.host, ...t.all("*")].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === "visible");
    eq(over.map((e) => e.className || e.tagName), [], "elements wider than their box");
    check(t.host.scrollWidth <= 393, `the tab is ${t.host.scrollWidth} px wide`);
    const rows = t.all(".cs-item");
    check(rows.length >= 6, "a long list");
    check(rows.every((r) => r.getBoundingClientRect().height > 20), "the entries have a height");
    check(getComputedStyle(t.q(".cs-list")).overflowY !== "visible", "a long list scrolls inside its box");
  });
});

add("source: the files of the tab keep the promises (no pixels, no storage, no playing, no outside requests, no markup from text)", async () => {
  const names = ["clap_sync.js", "clap_sync_dsp.js"];
  const sources = {};
  for (const n of names) sources[n] = await (await fetch(new URL(`../js/${n}`, import.meta.url))).text();
  const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/(^|[^:"'\\])\/\/.*$/gm, "$1");       // comments out (strings stay: a word inside one is still a word)
  const banned = [
    ["pixels of the picture", /getImageData|createImageBitmap|drawImage|toDataURL|toBlob|captureStream|ImageCapture|grabFrame|readPixels|VideoFrame/],
    ["the browser's storage", /localStorage|sessionStorage|indexedDB|\bcaches\b|document\.cookie|prefs\./],
    ["playing sound", /new\s+(?:Audio|AudioContext|webkitAudioContext)\b|createBufferSource|createMediaElementSource|createOscillator|\.destination\b|\.play\(|createObjectURL|MediaRecorder|getUserMedia|SpeechRecognition|\bnew\s+Worker\b|Worklet/],
    ["a request of its own", /\bfetch\s*\(|XMLHttpRequest|sendBeacon|WebSocket|EventSource|\bnew\s+Image\b|https?:\/\//],
    ["markup made from text", /innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|DOMParser|srcdoc|\beval\s*\(|new\s+Function/],
  ];
  for (const [file, text] of Object.entries(sources)) {
    const code = strip(text);
    for (const [what, re] of banned) { const m = code.match(re); check(!m, `${file} uses ${what}: ${m && m[0]}`); }
    const imports = [...code.matchAll(/\bimport\s*(?:[^'"]*?from\s*)?["']([^"']+)["']/g)].map((m) => m[1]);
    check(imports.every((i) => i.startsWith("./") || i.startsWith("../")), `${file} imports only sibling files: ${imports}`);
  }
  eq([...sources["clap_sync_dsp.js"].matchAll(/^\s*import\b/gm)].length, 0, "the sound arithmetic imports nothing");
  check(/OfflineAudioContext/.test(sources["clap_sync.js"]), "the decoder is the offline one");
  check(!/ctx\.api\.(?:putJson)/.test(sources["clap_sync.js"]), "the tab never saves");
});

add("source: the style sheet has the colours of the theme in light, dark and forced colours", async () => {
  const css = await (await fetch(new URL("../css/clap_sync.css", import.meta.url))).text();
  check(css.includes("@media (forced-colors: active)"), "forced colours");
  check(!/#[0-9a-fA-F]{3,6}\b/.test(css), "no colour of its own: the variables of app.css carry light and dark");
  for (const v of ["--accent", "--border", "--muted", "--warn", "--error", "--focus"]) check(css.includes(`var(${v})`), `uses ${v}`);
  check(/:focus-visible/.test(css), "a visible focus");
});

// ================================================================= C. the real server (only with env.real)

function onsetOf(mono, threshold, from = 0, length = mono.length) {
  const end = Math.min(mono.length, from + length);
  let peak = 0;
  for (let i = from; i < end; i++) peak = Math.max(peak, Math.abs(mono[i]));
  const limit = peak * threshold;
  for (let i = from; i < end; i++) if (Math.abs(mono[i]) >= limit) return { n: i, peak };
  return { n: -1, peak };
}

add("real: the sound frames of the route and the whole file give the same burst moment (within 10 ms); the measured difference is printed", async (env) => {
  if (!env || !env.real) return "SKIPPED: needs the real server (env.real)";
  const a = await api();
  const { rid } = env.real;
  const Offline = window.OfflineAudioContext;
  const decode = async (bytes) => { const ctx = new Offline(1, 1, FS); const buf = await ctx.decodeAudioData(bytes); return DSP.mixToMono(Array.from({ length: buf.numberOfChannels }, (_, c) => buf.getChannelData(c))); };
  const setup = await a.getJson(`api/rec/${rid}/clap/setup`);
  check(setup.has_audio, `the recording has no readable sound: ${setup.reason}`);
  const to = Math.min(setup.end_ms, 20000);
  const plan = await a.getJson(`api/rec/${rid}/clap/audio_plan?from_ms=0&to_ms=${to}`);
  const adts = await a.getBin(`api/rec/${rid}/clap/audio.aac?first_au=${plan.first_au}&n_au=${plan.n_au}`);
  const piece = await decode(adts);
  const whole = await decode(await a.getBin(`video/${rid}.mp4`));
  const p = onsetOf(piece, 0.3), w = onsetOf(whole, 0.3);
  check(p.n >= 0 && w.n >= 0 && p.peak > 0.05, "no burst found in the decoded sound");
  const tp = DSP.sampleTimeMs(plan.start_ms, plan.stretch, FS, p.n), tw = DSP.sampleTimeMs(0, 1, FS, w.n);
  const d = tp - tw;
  // The same bytes should give the same samples: where the onset lies in the decoded samples (counted at the rate of the decoding context, from the start of the file for both),
  // apart from the part of the file that the route's piece leaves out in front. This is the plain "same-bytes" difference; `d` above also holds the stretch of the file's time stamps.
  const firstSample = Math.round(plan.first_au * 1024 * FS / plan.sample_rate);
  const dn = firstSample + p.n - w.n, dnMs = dn * 1000 / FS;
  let extra = "";
  if (env.real.burstTimesMs) {
    const nominal = env.real.burstTimesMs.reduce((best, x) => (Math.abs(x - tp) < Math.abs(best - tp) ? x : best), env.real.burstTimesMs[0]);
    extra = `; nominal burst time ${nominal} ms, the route's decode puts the onset ${(tp - nominal).toFixed(1)} ms from it`;
  }
  check(Math.abs(dnMs) <= 10, `the two decodes put the onset ${dn} samples (${dnMs.toFixed(2)} ms) apart`);
  check(Math.abs(d) <= 10, `the two decodes put the onset ${d.toFixed(2)} ms apart on the recording clock`);
  return `same bytes, same samples: the onset is at decoded sample ${p.n} (+${firstSample} in front) of the route's piece and ${w.n} of the whole file, ${dn} samples = ${dnMs.toFixed(2)} ms apart; `
    + `on the recording clock the route's decode puts it at ${tp.toFixed(2)} ms (through the file's time stamps, stretch ${plan.stretch.toFixed(6)}) and the whole file's samples at ${tw.toFixed(2)} ms: ${d.toFixed(2)} ms apart${extra}`;
});

add("real: the tab on the real server finds the bursts of the clip, near their nominal times, and the list shows them", async (env) => {
  if (!env || !env.real || !env.real.burstTimesMs) return "SKIPPED: needs the real server and the burst times of the clip (env.real.burstTimesMs)";
  const a = await api();
  const sim = { st: { calls: [], violations: [] }, api: { getJson: a.getJson, getBin: a.getBin, postJson: a.postJson, putJson: a.putJson } };
  const t = await mountTab(sim, { durationMs: env.real.durationMs, rid: env.real.rid });
  try {
    t.click(".cs-start");
    await until(() => t.handle.state().running === false, 120000, "the search did not end");
    const found = t.handle.state().found;
    check(found.length >= 1, `no sound found: ${t.text(".cs-status")}`);
    const rows = env.real.burstTimesMs.map((x) => { const nearest = found.reduce((b, c) => (Math.abs(c.t_ms - x) < Math.abs(b.t_ms - x) ? c : b), found[0]); return { x, d: nearest.t_ms - x }; });
    for (const r of rows) check(Math.abs(r.d) <= 100, `no sound within 100 ms of the burst at ${r.x} ms (the nearest is ${r.d.toFixed(1)} ms away)`);
    return `found ${found.length}; offsets from the nominal burst times (ms): ${rows.map((r) => r.d.toFixed(1)).join(", ")}`;
  } finally {
    t.done();
  }
});

/** The browser's own decoder, the one the tab uses: bytes -> mono samples at 22050 Hz. */
async function decodeMono(bytes) {
  const ctx = new window.OfflineAudioContext(1, 1, FS);
  const buf = await ctx.decodeAudioData(bytes);
  return DSP.mixToMono(Array.from({ length: buf.numberOfChannels }, (_, c) => buf.getChannelData(c)));
}

add("real: a piece that starts in the middle of the sound track (a first frame that is not frame 0, with the 2-frame pre-roll) decodes to the same samples as the whole file", async (env) => {
  if (!env || !env.real || !env.real.burstTimesMs) return "SKIPPED: needs the real server and the burst times of the clip (env.real.burstTimesMs)";
  const a = await api();
  const { rid } = env.real;
  const setup = await a.getJson(`api/rec/${rid}/clap/setup`);
  check(setup.has_audio, `the recording has no readable sound: ${setup.reason}`);
  const from = 5000, to = Math.min(setup.end_ms, 12000);                       // the bursts of the clip are at 2.0, 6.5, 14.0 and 18.0 s: this window holds the one at 6.5 s and starts after 5 s
  const nominal = env.real.burstTimesMs.filter((x) => x > from + 800 && x < to - 800);
  check(nominal.length === 1, `the window ${from}-${to} ms must hold exactly one burst of the clip, it holds ${nominal.length} (${env.real.burstTimesMs})`);
  const plan = await a.getJson(`api/rec/${rid}/clap/audio_plan?from_ms=${from}&to_ms=${to}`);
  check(plan.first_au >= 100 && plan.preroll_au === 2, `the piece must start deep in the file with its pre-roll: first_au ${plan.first_au}, pre-roll ${plan.preroll_au}`);
  const piece = await decodeMono(await a.getBin(`api/rec/${rid}/clap/audio.aac?first_au=${plan.first_au}&n_au=${plan.n_au}`));
  const whole = await decodeMono(await a.getBin(`video/${rid}.mp4`));
  // the burst lasts a fraction of a second; look for its onset in the two seconds around its nominal time, in each decode, counted from the start of that decode
  const tNominal = nominal[0];
  const pFrom = Math.max(0, Math.floor((tNominal - plan.start_ms - 1000) * FS / 1000));
  const p = onsetOf(piece, 0.3, pFrom, 2 * FS), w = onsetOf(whole, 0.3, Math.floor((tNominal - 1000) * FS / 1000), 2 * FS);
  check(p.n >= 0 && w.n >= 0 && p.peak > 0.05 && w.peak > 0.05, `no burst found in the decoded sound (piece ${p.peak}, whole ${w.peak})`);
  const firstSample = Math.round(plan.first_au * 1024 * FS / plan.sample_rate);
  const dn = firstSample + p.n - w.n, dnMs = dn * 1000 / FS;
  const tp = DSP.sampleTimeMs(plan.start_ms, plan.stretch, FS, p.n);
  check(Math.abs(dnMs) <= 10, `a piece that starts at frame ${plan.first_au}: the two decodes put the onset ${dn} samples (${dnMs.toFixed(2)} ms) apart`);
  check(Math.abs(tp - tNominal) <= 100, `the onset of the mid-file piece is at ${tp.toFixed(1)} ms on the recording clock, the burst was made at ${tNominal} ms`);
  return `a piece from frame ${plan.first_au} (pre-roll ${plan.preroll_au}): the onset is at decoded sample ${p.n} (+${firstSample} in front) and ${w.n} of the whole file: ${dn} samples = ${dnMs.toFixed(2)} ms apart; `
    + `on the recording clock ${tp.toFixed(2)} ms against the burst made at ${tNominal} ms (${(tp - tNominal).toFixed(1)} ms)`;
});

add("real: the tab on the real server, asked for a stretch that starts 5 s into the clip, finds the bursts inside it near their times and nothing before it", async (env) => {
  if (!env || !env.real || !env.real.burstTimesMs) return "SKIPPED: needs the real server and the burst times of the clip (env.real.burstTimesMs)";
  const a = await api();
  const sim = { st: { calls: [], violations: [] }, api: { getJson: a.getJson, getBin: a.getBin, postJson: a.postJson, putJson: a.putJson } };
  const from = 5000;
  const t = await mountTab(sim, { durationMs: env.real.durationMs, rid: env.real.rid, selection: { t0_ms: from, t1_ms: env.real.durationMs } });
  try {
    t.q(".cs-select").value = "selection";
    t.click(".cs-start");
    await until(() => t.handle.state().running === false, 120000, "the search did not end");
    const found = t.handle.state().found;
    const inside = env.real.burstTimesMs.filter((x) => x >= from + 800 && x <= env.real.durationMs - 1000);
    check(inside.length >= 2, `the clip must hold at least two bursts inside the stretch (${env.real.burstTimesMs})`);
    eq(found.length, inside.length, `one sound for each burst inside the stretch (found at ${found.map((c) => c.t_ms.toFixed(0))})`);
    const rows = inside.map((x) => { const nearest = found.reduce((b, c) => (Math.abs(c.t_ms - x) < Math.abs(b.t_ms - x) ? c : b), found[0]); return nearest.t_ms - x; });
    for (const d of rows) check(Math.abs(d) <= 100, `a sound is ${d.toFixed(1)} ms from its burst`);
    check(found.every((c) => c.t_ms >= from - 50), "nothing before the stretch");
    return `found ${found.length} inside the stretch from ${from} ms; offsets from the nominal burst times (ms): ${rows.map((d) => d.toFixed(1)).join(", ")}`;
  } finally {
    t.done();
  }
});

add("real: the page's rules (DSP.SPEC) are the server's (the setup answer), and the page's standing sentences carry the words of the server's", async (env) => {
  if (!env || !env.real) return "SKIPPED: needs the real server (env.real)";
  const a = await api();
  const m = await import("../js/clap_sync.js");
  const setup = await a.getJson(`api/rec/${env.real.rid}/clap/setup`);
  const S = DSP.SPEC, E = setup.envelope;
  eq([S.sampleRate, S.hopSamples, S.q, S.hiCutoffHz, S.loCutoffHz, S.dbFloor, S.stepsPerDb, S.powerFloor], [E.sample_rate, E.hop_samples, E.q, E.bands.hi.cutoff_hz, E.bands.lo.cutoff_hz, E.db_floor, E.steps_per_db, E.eps], "the envelope");
  eq([S.pieceMs, S.overlapMs, S.warmupMs, S.mergeMs, S.prerollFrames, S.minBlocks], [setup.piece_s * 1000, setup.overlap_s * 1000, setup.warmup_s * 1000, setup.merge_ms, setup.preroll_frames, setup.limits.min_blocks],
    "the pieces: length, overlap, warm-up, merge distance, pre-roll, fewest values");
  check(S.overlapMs >= setup.warmup_s * 1000 + setup.tail_s * 1000, "the overlap holds the warm-up and the tail");
  check(S.pieceMs <= setup.max_window_s * 1000 && setup.limits.max_blocks * 1000 * S.hopSamples / S.sampleRate >= S.pieceMs, "a piece of the page fits what the server accepts");
  // the sentences of the page are its own (the page speaks before it has asked anything), but they must keep the promises of the sentences of the server
  for (const phrase of ["does not play the sound and does not store it", "not designed to be understood as speech", "the sound track"]) {
    check(m.TEXT.reads.includes(phrase), `the page's sentence lacks "${phrase}"`);
    check(setup.statement.includes(phrase), `the server's sentence lacks "${phrase}"`);
  }
  const note = setup.offset_note.replace(/\.$/, "").toLowerCase();
  check(note === "audio-to-video offset of this recording: not measured" && m.TEXT.notMeasured.toLowerCase().includes(note), `the unmeasured offset: server "${setup.offset_note}", page "${m.TEXT.notMeasured}"`);
  return "same envelope, same piece rules, same promises";
});

// ================================================================= C. the movement match (clap search, part 2): the button, the answer, the hand-over

// The words are typed here by hand (not taken from the tab). The answer of the fake is the shape of gazewake/api_motion_match.py (which tests/test_motion_match_routes.py checks
// against the real route); every number the tab shows or passes on comes from it.
const MOTION_BUTTON = "Look for the matching movement on the other device";
const MOTION_FEATURES = ["clap_sync", "motion_match"];
const THREE_SOUNDS = (body, k) => ({ candidates: k === 0 ? [
  { t_ms: body.start_ms + 5000, over_db: 24, decay_db: 12, strength: "clear", reason: REASON, text: "" },
  { t_ms: body.start_ms + 9000, over_db: 31, decay_db: 14, strength: "clear", reason: REASON, text: "" },
  { t_ms: body.start_ms + 11000, over_db: 27, decay_db: 13, strength: "clear", reason: REASON, text: "" }] : [] });
const EVERY_TIME = (body) => THREE_SOUNDS(body, 0);                              // the same three sounds in every search (THREE_SOUNDS answers only the first)
const MATCH_SENTENCE = 'If these are the same claps, the clock of the imported file "acc" may be about 19 seconds behind the video\'s clock, so its data would move 19 seconds later. '
  + "Suggested shift: +19.0 s. The method can only tell times apart to about 0.04 seconds.";
const MATCH_REASON = "Clear: 3 sounds and 3 movements fit with the same shift, their shifts are within 0.02 seconds of each other, no other shift fits more sounds, and little else lies close to them. "
  + "It is still a guess that needs checking by eye.";
const matchAnswer = (extra = {}) => ({
  version: 1, source: "imported: acc", label: 'Imported file "acc"', status: "suggestion", shift_s: 19, current_shift_s: 5, alignment_revision: 3, confidence: "clear", confidence_reason: MATCH_REASON,
  text: MATCH_SENTENCE, resolution_s: 0.04, spread_s: 0.02, tolerance_s: 0.15, search_s: 180, rate_hz: 32,
  notes: ["Audio-to-video offset of this recording: not measured.", "This search was built and tested on made-up movement files; it has not yet seen a real one."], ...extra,
});
const noMatchAnswer = () => matchAnswer({ status: "none", shift_s: null, confidence: "none", confidence_reason: "No sharp movement was found in this file near the time of these sounds, so there is nothing to line the sounds up with.",
  text: "No sharp movement was found in this file near the time of these sounds, so there is nothing to line the sounds up with." });
const imported = (...names) => ({ version: 1, revision: 3, offsets_s: { "imported: acc": 5 }, sources: [{ source: "wristband", label: "Wristband", tracks: 3, note: "" },
  ...names.map((n) => ({ source: `imported: ${n}`, label: `Imported file "${n}"`, tracks: 2, note: "" }))] });
const waitForDevices = (t, n) => until(() => t.q(".cs-select[id$=device]").options.length > n, 3000, "the list of devices was not read");

add("motion: the block exists only with the feature, shows only with sounds AND an imported file, has the specified button, and asks for nothing before the press", async () => {
  const a = await api();
  // without the feature: no block at all, even with an imported file and sounds
  let sim = fakeServer(a, RID, { answers: THREE_SOUNDS, match: () => matchAnswer() });
  await withTab(sim, { decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 1);
    t.click(".cs-start");
    await t.idle();
    eq(t.all(".cs-motion").length + t.all(".cs-motion-go").length, 0, "no block without the feature");
    eq(t.all("button").map((b) => b.textContent).includes(MOTION_BUTTON), false, "no button");
  });
  // with the feature: hidden before a search, shown with sounds and an imported file
  sim = fakeServer(a, RID, { answers: THREE_SOUNDS, match: () => matchAnswer() });
  await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 1);
    eq(t.q(".cs-motion").hidden, true, "hidden before a search");
    eq(document.querySelector("link[href$='motion_match.css']"), null, "its style sheet is not asked for before the block is shown");
    eq(sim.st.calls.filter((c) => /\/clap\//.test(c.path)).length, 0, "and no request of the clap search is made by mounting");
    t.click(".cs-start");
    await t.idle();
    eq(t.q(".cs-motion").hidden, false, "shown with sounds and an imported file");
    eq(t.text(".cs-motion-go"), MOTION_BUTTON, "the words of the button");
    eq(t.q(".cs-motion-go").getAttribute("aria-disabled"), null, "it can be pressed");
    eq(t.q(".cs-motion").getAttribute("role"), "group", "a group with a name");
    check(t.q(".cs-motion").getAttribute("aria-labelledby") && document.getElementById(t.q(".cs-motion").getAttribute("aria-labelledby")).textContent === "The same clap on another device", "named by its heading");
    eq(t.q(".cs-motion-result").getAttribute("aria-live"), "polite", "the answer is announced");
    check(/made-up movement files; it has not yet seen a real one/.test(t.text(".cs-motion-built")), "it says that it was built on made-up files");
    eq(sim.st.matches.length, 0, "nothing was asked of the match route before the press");
    eq(t.q(".cs-motion-go").closest(".cs-results") !== null, true, "inside the results of the search");
    check(document.querySelector("link[href$='motion_match.css']"), "its style sheet is linked");
    collect(t.host);
  });
  // an imported file is needed: only the database sources -> hidden
  sim = fakeServer(a, RID, { answers: THREE_SOUNDS, match: () => matchAnswer(), alignment: { version: 1, revision: 0, offsets_s: {}, sources: [{ source: "wristband", label: "Wristband", tracks: 3, note: "" }] } });
  await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 0);
    t.click(".cs-start");
    await t.idle();
    eq(t.q(".cs-motion").hidden, true, "no imported file: nothing to compare with");
  });
  // sounds are needed: a search that finds none -> hidden
  sim = fakeServer(a, RID, { match: () => matchAnswer() });
  await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 1);
    t.click(".cs-start");
    await t.idle();
    eq(t.all(".cs-item").length, 0, "premise: no sound found");
    eq(t.q(".cs-motion").hidden, true, "no sound: nothing to compare");
    eq(sim.st.matches.length, 0, "and nothing asked");
  });
});

add("motion: pressing sends the sounds that stand out most (first) and the name of the file; the server's sentences are shown; the Alignment tab gets the suggestion only on its own button; nothing is written", async () => {
  const a = await api();
  const al = await import("../js/alignment.js");
  al.clearSuggestion();
  const sim = fakeServer(a, RID, { answers: THREE_SOUNDS, match: () => matchAnswer() });
  try {
    await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050), alignmentOffsets: { "imported: acc": 5 } }, async (t) => {
      await waitForDevices(t, 1);
      t.click(".cs-start");
      await t.idle();
      const found = t.handle.state().found;
      eq(found.length, 3, "premise: three sounds");
      t.click(".cs-motion-go");
      await until(() => t.q(".cs-motion-answer"), 2000, "no answer shown");
      eq(sim.st.matches.length, 1, "one request");
      const body = sim.st.matches[0];
      eq(Object.keys(body).sort(), ["sounds", "source"], "the fields of the request");
      eq(body.source, "imported: acc", "the file");
      eq(body.sounds.map((s) => s.over_db), [31, 27, 24], "the sounds that stand out most come first (31, 27, 24 dB)");
      eq(body.sounds.map((s) => s.t_ms), [found[1].t_ms, found[2].t_ms, found[0].t_ms], "with the times of the list");
      eq(body.sounds.every((s) => Object.keys(s).sort().join() === "over_db,t_ms"), true, "nothing else about a sound is sent");
      eq(t.text(".cs-motion-answer"), MATCH_SENTENCE, "the server's sentence, word for word");
      eq(t.text(".cs-motion-reason"), MATCH_REASON, "and its reason");
      eq(t.text(".cs-motion-compared"), "3 sounds from the list above were compared with the movement.", "how many sounds were used");
      eq(t.text(".cs-motion-saved"), "Saved now for this device: +5 s. The suggestion would replace it; it would not be added to it.", "the saved shift beside it");
      eq(t.all(".cs-motion-result .cs-note").map((n) => n.textContent), [matchAnswer().notes[0]], "the notes: the offset is not measured (that the search was built on made-up files is said once, under the answer)");
      check(/made-up movement files; it has not yet seen a real one/.test(t.text(".cs-motion-built")), "and that line is there");
      eq(al.pendingSuggestion(), null, "nothing was handed over by the answer alone");
      eq(t.opened, [], "the Alignment tab was not opened by itself");
      collect(t.host);
      t.click(".cs-motion-show");
      eq(al.pendingSuggestion(), { rid: RID, source: "imported: acc", shift: 19, confidence: "clear", resolution: 0.04, revision: 3 }, "the absolute shift, the revision of the answer");
      eq(t.opened, ["alignment"], "the Alignment tab is opened on that request");
      check(t.events.some(([ty, d]) => ty === "status" && /waiting in the Alignment tab/.test(d.text) && /Nothing is saved until you press Use this/.test(d.text)), "said on the status line of the page");
      eq(sim.st.violations, [], "no PUT and no other POST");
      eq(t.events.filter(([ty]) => ty === "data:reload" || ty === "annotation:add" || ty === "select").length, 0, "no reload, no note, no selection");
      eq(JSON.stringify(t.ctx.session.alignment.offsets_s), '{"imported: acc":5}', "the saved shifts are unchanged");
    });
  } finally {
    al.clearSuggestion();
  }
});

add("motion: the made-up-files sentence appears once; when the saved shifts change after an answer, the answer stops saying what is saved and stops offering the hand-over", async () => {
  const a = await api();
  const al = await import("../js/alignment.js");
  al.clearSuggestion();
  const BUILT = "This search was built and tested on made-up movement files; it has not yet seen a real one.";
  let revision = 3;
  const sim = fakeServer(a, RID, { answers: EVERY_TIME, match: () => matchAnswer({ alignment_revision: revision, current_shift_s: revision === 3 ? 5 : 19 }), alignment: imported("acc") });
  try {
    await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050), alignmentOffsets: { "imported: acc": 5 } }, async (t) => {
      await waitForDevices(t, 1);
      t.click(".cs-start");
      await t.idle();
      t.click(".cs-motion-go");
      await until(() => t.q(".cs-motion-answer"), 2000, "no answer shown");
      const times = (text) => [...t.host.querySelectorAll(".cs-motion *")].filter((e) => e.children.length === 0 && e.textContent.trim() === text).length;
      eq(times(BUILT), 1, "the sentence that the search was built on made-up files is on the screen once, not twice");
      eq(t.all(".cs-motion-result .cs-note").map((n) => n.textContent), [matchAnswer().notes[0]], "the answer's own notes are the offset note (the other one is the line under the answer)");
      eq(t.text(".cs-motion-saved"), "Saved now for this device: +5 s. The suggestion would replace it; it would not be added to it.", "premise: what is saved");
      check(t.q(".cs-motion-show"), "premise: the hand-over button");
      // the Alignment tab (or another window) saves +19 s: revision 4. The tab is shown again, the list of devices is read again.
      revision = 4;
      sim.st.alignment.revision = 4;
      sim.st.alignment.offsets_s["imported: acc"] = 19;
      t.handle.onShow();
      await until(() => !t.q(".cs-motion-show"), 3000, "the hand-over button is still there although the saved shifts changed");
      eq(t.text(".cs-motion-saved"), "The saved shifts have changed since this search, so the suggestion above is out of date. Run the search again if you still want a suggestion.", "it says so, instead of 'nothing saved'");
      eq(al.pendingSuggestion(), null, "nothing was handed over");
      // a new search is worked out for the new revision and offers the button again
      t.click(".cs-motion-go");
      await until(() => t.q(".cs-motion-show") && /Saved now for this device: \+19 s/.test(t.text(".cs-motion-saved")), 3000, "the new answer");
      eq(times(BUILT), 1, "still once");
      // the same revision again: nothing changes
      t.handle.onShow();
      await sleep(150);
      check(t.q(".cs-motion-show"), "an unchanged revision keeps the button");
      eq(sim.st.violations, [], "no PUT and no other POST");
    });
  } finally {
    al.clearSuggestion();
  }
});

add("motion: a 'nothing found' answer has no button for the Alignment tab; an unclear one says so; a shift beyond an hour is never handed over", async () => {
  const a = await api();
  const al = await import("../js/alignment.js");
  al.clearSuggestion();
  const answers = [noMatchAnswer(), matchAnswer({ confidence: "unclear", confidence_reason: "Unclear: only one sound and one movement fit, and a single pair can fit by coincidence. With two or three claps the fit can be clear (for example three claps with uneven gaps).", current_shift_s: 0 }),
    matchAnswer({ shift_s: 4000 })];
  const sim = fakeServer(a, RID, { answers: THREE_SOUNDS, match: (b, k) => answers[k] });
  try {
    await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
      await waitForDevices(t, 1);
      t.click(".cs-start");
      await t.idle();
      t.click(".cs-motion-go");
      await until(() => t.q(".cs-motion-answer"), 2000, "no answer");
      eq(t.all(".cs-motion-show").length, 0, "nothing found: no hand-over button");
      check(/No sharp movement was found/.test(t.text(".cs-motion-answer")), "the sentence");
      t.click(".cs-motion-go");
      await until(() => /Unclear:/.test(t.text(".cs-motion-reason") || ""), 2000, "the unclear answer");
      eq(t.text(".cs-motion-saved"), "Nothing is saved for this device yet.", "no shift saved: said so");
      t.click(".cs-motion-show");
      eq(al.pendingSuggestion().confidence, "unclear", "the confidence goes with it");
      al.clearSuggestion();
      t.click(".cs-motion-go");
      await until(() => /Suggested shift: \+19\.0 s/.test(t.text(".cs-motion-answer") || ""), 2000, "the third answer");
      eq(t.all(".cs-motion-show").length, 0, "a shift of 4000 s is beyond the Alignment tab's limit: no button");
      eq(sim.st.violations, [], "nothing written");
      collect(t.host);
    });
  } finally {
    al.clearSuggestion();
  }
});

add("motion: a refusal of the server is shown word for word, a lost connection in words of its own; a late answer after a new search or after leaving the tab is dropped", async () => {
  const a = await api();
  const al = await import("../js/alignment.js");
  al.clearSuggestion();
  const SLOW = "This file records about 4.0 values a second, which is too slow to show a clap. A movement file needs at least 8 values a second.";
  const sim = fakeServer(a, RID, { answers: EVERY_TIME, match: () => matchAnswer() });
  await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 1);
    t.click(".cs-start");
    await t.idle();
    sim.st.faults.set("match", new a.ApiError(SLOW, 400, { error: SLOW, code: "too_slow" }));
    t.click(".cs-motion-go");
    await until(() => t.q(".cs-motion-answer"), 2000, "the refusal");
    eq(t.text(".cs-motion-answer"), SLOW, "the server's sentence, word for word");
    eq(t.q(".cs-motion-answer").dataset.state, "refused", "marked as a refusal");
    eq(t.all(".cs-motion-show").length, 0, "no hand-over button");
    eq(t.q(".cs-motion-go").getAttribute("aria-disabled"), null, "the button works again");
    sim.st.faults.set("match", new a.ApiError("GazeWake did not answer while saving the clap search.", 0));
    t.click(".cs-motion-go");
    await until(() => /did not answer/.test(t.text(".cs-motion-answer") || ""), 2000, "the lost connection");
    eq(t.text(".cs-motion-answer"), "GazeWake did not answer. Check that the GazeWake window is still open, then press the button again.", "not worded as saving");
    collect(t.host);
    // a late answer after a new search
    let release;
    sim.st.held.set("match", new Promise((r) => { release = r; }));
    t.click(".cs-motion-go");
    await until(() => sim.st.calls.some((c) => c.m === "HELD" && c.path === "match"), 2000, "the request is held");
    eq(t.text(".cs-motion-working"), "Looking for the matching movement ...", "it says that it is working");
    eq(t.q(".cs-motion-go").getAttribute("aria-disabled"), "true", "and the button cannot be pressed twice");
    t.click(".cs-motion-go");
    eq(sim.st.matches.length, 3, "a second press while one request runs asks for nothing more");
    sim.st.held.delete("match");
    t.click(".cs-start");
    await t.idle();
    release();
    await sleep(60);
    eq(t.all(".cs-motion-answer").length, 0, "the late answer of the older search is not shown");
    eq(al.pendingSuggestion(), null, "and nothing was handed over");
    // leaving the tab
    let release2;
    sim.st.held.set("match", new Promise((r) => { release2 = r; }));
    t.click(".cs-motion-go");
    await until(() => sim.st.calls.filter((c) => c.m === "HELD" && c.path === "match").length >= 2, 2000, "held again");
    t.handle.onHide();
    release2();
    await sleep(60);
    eq(t.all(".cs-motion-answer").length, 0, "leaving the tab drops the answer");
    t.handle.onShow();
    await until(() => !t.q(".cs-motion").hidden, 2000, "the block is not shown again with the sounds");
    eq(sim.st.violations, [], "nothing written");
  });
});

add("motion: with two imported files the person chooses, and the chosen file is the one sent", async () => {
  const a = await api();
  const sim = fakeServer(a, RID, { answers: THREE_SOUNDS, match: (b) => matchAnswer({ source: b.source, label: `Imported file "${b.source.slice(10)}"` }), alignment: imported("acc", "gyro") });
  await withTab(sim, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 2);
    t.click(".cs-start");
    await t.idle();
    const which = t.q(".cs-motion .cs-select");
    eq(t.q(".cs-motion .cs-field").hidden, false, "the choice is offered");
    eq([...which.options].map((o) => [o.value, o.textContent]), [["imported: acc", 'Imported file "acc"'], ["imported: gyro", 'Imported file "gyro"']], "only the imported files, in the Alignment tab's words");
    eq(which.labels[0].textContent, "Which file holds the movement?", "labelled");
    which.value = "imported: gyro";
    which.dispatchEvent(new Event("change"));
    t.click(".cs-motion-go");
    await until(() => sim.st.matches.length === 1, 2000, "asked");
    eq(sim.st.matches[0].source, "imported: gyro", "the chosen file");
    collect(t.host);
  });
  // with one file the choice is not offered
  const one = fakeServer(a, RID, { answers: THREE_SOUNDS, match: () => matchAnswer(), alignment: imported("acc") });
  await withTab(one, { features: MOTION_FEATURES, decode: impulsePiece(22050) }, async (t) => {
    await waitForDevices(t, 1);
    t.click(".cs-start");
    await t.idle();
    eq(t.q(".cs-motion .cs-field").hidden, true, "no choice with one file");
    t.click(".cs-motion-go");
    await until(() => one.st.matches.length === 1, 2000, "asked");
    eq(one.st.matches[0].source, "imported: acc", "the one file");
  });
});

add("motion: the helpers: the sounds that stand out most go first, at most 200, only numbers; the feature is read from the session", async () => {
  const m = await import("../js/clap_sync.js");
  const many = Array.from({ length: 300 }, (_, i) => ({ t_ms: 1000 * i, over_db: 15 + (i % 40), decay_db: 12, strength: "weak", reason: "x" }));
  const sent = m.soundsForMatch(many);
  eq(sent.length, 200, "at most 200");
  eq(sent[0].over_db, 54, "the loudest first");
  eq(sent.every((s, i) => i === 0 || s.over_db < sent[i - 1].over_db || (s.over_db === sent[i - 1].over_db && s.t_ms > sent[i - 1].t_ms)), true, "in order of how far they stand out, then by time");
  eq(m.soundsForMatch([{ t_ms: 1, over_db: null }, { t_ms: NaN, over_db: 20 }, { t_ms: 5, over_db: -1 }, null, { t_ms: 7, over_db: 20 }]), [{ t_ms: 7, over_db: 20 }], "a sound without numbers is left out");
  eq([m.motionAvailable({ features: ["clap_sync", "motion_match"] }), m.motionAvailable({ features: ["clap_sync"] }), m.motionAvailable({}), m.motionAvailable(null)], [true, false, false, false], "the feature list");
  eq(m.MAX_SOUNDS_SENT, 200, "the limit of the server");
});

// ================================================================= the runner

export async function runCases(only = "", onResult = () => {}, env = {}) {
  const results = [];
  for (const c of cases) {
    if (only && !c.name.toLowerCase().includes(only.toLowerCase())) continue;
    const t0 = performance.now();
    let ok = true, detail = "";
    currentCase = c.name;
    try {
      detail = String((await c.run(env)) || "");
    } catch (e) {
      ok = false;
      detail = String((e && e.message) || e).slice(0, 500);
    }
    const r = { name: c.name, ok, detail, ms: Math.round(performance.now() - t0) };
    if (ok && /^SKIPPED/.test(detail)) r.skipped = true;                  // a case that did not run: it passed nothing and must not be counted as proof
    results.push(r);
    onResult(r);
  }
  return results;
}

// ================================================================= scenes (for a driver that looks at the tab or presses real keys in it)

export const scenes = {
  /** The tab with a list of four found sounds and a calculator, in a box of the width of the drawer: window.__clap = {t, sim} for the driver. */
  async results() {
    const a = await api();
    const sim = fakeServer(a, RID, { answers: (b, k) => ({ candidates: k === 0 ? [0, 1, 2, 3].map((j) => ({ t_ms: b.start_ms + 5000 + 20000 * j, over_db: 24 - j, decay_db: 12, strength: "clear", reason: REASON, text: "" })) : [] }),
      setup: { has_audio: true, start_ms: 0, end_ms: 90000 } });
    const t = await mountTab(sim, { decode: impulsePiece(22050), durationMs: 90000 });
    t.click(".cs-start");
    await t.idle();
    window.__clap = { t, sim };
  },
};
