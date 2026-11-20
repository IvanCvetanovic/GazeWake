// The sound arithmetic of the "Clap" tab (js/clap_sync.js): PURE functions, no imports, no page, no network. The tab decodes a piece of the recording's sound track
// in the browser, hands the decoded samples to computeEnvelope() below and sends the result, a rough loudness summary of two frequency bands, to the GazeWake
// program on this PC. The summary is all that leaves this file: the samples themselves are never kept, played or sent.
//
// THE ENVELOPE. It is written ONCE, as constants and a docstring, in gazewake/clap_sync.py (SAMPLE_RATE, HOP, BLOCK_MS, BIQUAD_Q, HI_CUTOFF_HZ, LO_CUTOFF_HZ, EPS, PIECE_S,
// WARMUP_S, TAIL_S, OVERLAP_S, MERGE_MS, MIN_BLOCKS and the reference implementation reference_envelope()); this file mirrors it exactly. If a number below changes, change
// that file in the same step. The self-test proves that they agree end to end: the envelope computed here for a made-up signal (crossCheckFixture() in
// selftest/clap_sync_cases.js) equals reference_envelope() of an independent program, byte for byte.
//
//   input        mono samples at SAMPLE_RATE = 22050 Hz (the page decodes with an OfflineAudioContext of that rate; channels are averaged)
//   bands        'hi': 2nd-order Butterworth HIGH-PASS at 2000 Hz (the clap); 'lo': 2nd-order Butterworth LOW-PASS at 400 Hz (a veto for thumps, footfalls, wind)
//                RBJ cookbook biquads (bilinear transform, Q = 0.70711, a0-normalised), Direct Form I in doubles, state zero at the first sample of a piece
//   blocks       HOP_SAMPLES = 110 samples (4.99 ms, about 200 blocks a second), no overlap; the last incomplete block of a piece is dropped
//   level        mean square of the FILTERED samples in the block (full scale = 1.0, so a full-scale square wave is 1.0)
//   dB           10 * log10(meanSquare + 1e-10)           (so silence is -100 dB)
//   byte         q = clamp(floor(2 * (dB + 100) + 0.5), 0, 255)   0.5 dB steps, 0 = -100 dB or less, 200 = 0 dB, 255 = +27.5 dB. "Round half up": NOT Python's round()
//   time         block i starts at   start_ms + stretch * 1000 * i * HOP_SAMPLES / SAMPLE_RATE   (stretch from the sound plan, 1.0 for evenly timed sound). The POST does
//                not carry the stretch (the server accepts it as an optional field but the page works it out itself, never both): the times of the answer are
//                start_ms + 1000 * i * HOP_SAMPLES / SAMPLE_RATE and fromServerTime() puts them on the recording clock.
//   piece        PIECE_MS = 120 s asked from the server (its cap is 300 s and 8 MB), consecutive pieces overlap by OVERLAP_MS = 2.5 s = WARMUP_MS (2 s: the history the detector
//                needs; it ignores onsets in the first 2 s of every piece but the first) + 0.5 s (room to judge a sound just before the end of the earlier piece).
//                Candidates closer than MERGE_MS = 150 ms keep the stronger one (the server's rule and distance). The pre-roll (the two AAC frames before the asked
//                window, which the decoder needs to start) is decoded and filtered but NOT sent: blocks before plan.window_start_ms are dropped.
//   privacy      the envelope has two bands and about 200 values a second in 0.5 dB steps and carries no phase: it is not designed to be understood as speech.
//
// WHAT THE SERVER GETS (one request per piece, built by buildSoundBody() and nowhere else): {start_ms, sample_rate, hop_samples, hi: base64, lo: base64, piece}.

export const SPEC = Object.freeze({
  sampleRate: 22050,
  hopSamples: 110,
  hiCutoffHz: 2000,
  loCutoffHz: 400,
  q: 0.70711,
  powerFloor: 1e-10,
  dbFloor: -100,
  stepsPerDb: 2,
  qMax: 255,
  pieceMs: 120000,
  overlapMs: 2500,
  warmupMs: 2000,
  mergeMs: 150,
  prerollFrames: 2,
  minBlocks: 10,                  // the server refuses a piece with fewer values (gazewake/clap_sync.py MIN_BLOCKS)
});

// ---------------------------------------------------------------- the filters

/**
 * RBJ cookbook biquad, divided by a0: {b0, b1, b2, a1, a2}. kind is "lowpass" or "highpass". y[n] = b0 x[n] + b1 x[n-1] + b2 x[n-2] - a1 y[n-1] - a2 y[n-2].
 */
export function biquadCoefficients(kind, cutoffHz, sampleRate, q = SPEC.q) {
  if (kind !== "lowpass" && kind !== "highpass") throw new Error(`unknown filter kind ${kind}`);
  const w0 = 2 * Math.PI * cutoffHz / sampleRate;
  const cos = Math.cos(w0);
  const alpha = Math.sin(w0) / (2 * q);
  const a0 = 1 + alpha;
  const hp = kind === "highpass";
  const b0 = (hp ? 1 + cos : 1 - cos) / 2;
  const b1 = hp ? -(1 + cos) : 1 - cos;
  return { b0: b0 / a0, b1: b1 / a0, b2: b0 / a0, a1: (-2 * cos) / a0, a2: (1 - alpha) / a0 };
}

/** The byte for a block with mean square `ms` (see the table at the top). A value that is not a finite number counts as silence. */
export function quantiseLevel(ms) {
  const power = Number.isFinite(ms) && ms > 0 ? ms : 0;
  const db = 10 * Math.log10(power + SPEC.powerFloor);
  const q = Math.floor(SPEC.stepsPerDb * (db - SPEC.dbFloor) + 0.5);
  return Math.min(SPEC.qMax, Math.max(0, q));
}

/**
 * The two-band envelope of mono `samples` (Float32Array or any array of numbers): {hi: Uint8Array, lo: Uint8Array, blocks}. One byte per block and band.
 * Fewer samples than one block give no blocks. `hop` and `rate` exist for the self-test only; the program uses the SPEC values.
 */
export function computeEnvelope(samples, { hop = SPEC.hopSamples, rate = SPEC.sampleRate } = {}) {
  const blocks = Math.floor(samples.length / hop);
  const hi = new Uint8Array(blocks);
  const lo = new Uint8Array(blocks);
  const h = biquadCoefficients("highpass", SPEC.hiCutoffHz, rate);
  const l = biquadCoefficients("lowpass", SPEC.loCutoffHz, rate);
  let hx1 = 0, hx2 = 0, hy1 = 0, hy2 = 0;                       // Direct Form I: the last two inputs and outputs of each band
  let lx1 = 0, lx2 = 0, ly1 = 0, ly2 = 0;
  let n = 0;
  for (let b = 0; b < blocks; b++) {
    let sumHi = 0, sumLo = 0;
    for (let k = 0; k < hop; k++, n++) {
      const x = samples[n];
      const yh = h.b0 * x + h.b1 * hx1 + h.b2 * hx2 - h.a1 * hy1 - h.a2 * hy2;
      hx2 = hx1; hx1 = x; hy2 = hy1; hy1 = yh;
      const yl = l.b0 * x + l.b1 * lx1 + l.b2 * lx2 - l.a1 * ly1 - l.a2 * ly2;
      lx2 = lx1; lx1 = x; ly2 = ly1; ly1 = yl;
      sumHi += yh * yh;
      sumLo += yl * yl;
    }
    hi[b] = quantiseLevel(sumHi / hop);
    lo[b] = quantiseLevel(sumLo / hop);
  }
  return { hi, lo, blocks };
}

/** Mono samples from decoded channels (arrays of the same length): the average of the channels, as Float32Array. No channel at all gives an empty array. */
export function mixToMono(channels) {
  if (!channels || !channels.length) return new Float32Array(0);
  const n = channels[0].length;
  const out = new Float32Array(n);
  if (channels.length === 1) { out.set(channels[0]); return out; }
  const c = channels.length;
  for (let i = 0; i < n; i++) {
    let s = 0;
    for (let k = 0; k < c; k++) s += channels[k][i];
    out[i] = s / c;
  }
  return out;
}

// ---------------------------------------------------------------- time

/** The recording time (ms) at which decoded sample `n` of a piece is heard: plan.start_ms + stretch * 1000 * n / rate (rate = the rate the samples are counted at). */
export function sampleTimeMs(startMs, stretch, rate, n) {
  return startMs + stretch * 1000 * n / rate;
}

/** The time (ms) of envelope block `i`: it starts at sample i * hop. */
export function blockTimeMs(startMs, stretch, rate, hop, i) {
  return sampleTimeMs(startMs, stretch, rate, i * hop);
}

/**
 * The first block that belongs to the window the person asked for: the decoder's output for the pre-roll frames comes before plan.window_start_ms and is ignored.
 * -> the index of the first block whose time is not before windowStartMs (0 when the window starts with the piece, `blocks` when none is).
 */
export function firstBlockAtOrAfter(windowStartMs, startMs, stretch, rate, hop, blocks) {
  const msPerBlock = stretch * 1000 * hop / rate;
  if (!(msPerBlock > 0) || !Number.isFinite(windowStartMs)) return 0;
  const k = Math.ceil((windowStartMs - startMs) / msPerBlock - 1e-9);          // (1e-9: a block that starts exactly at the window start is kept)
  return Math.min(blocks, Math.max(0, k));
}

/**
 * A time that the server worked out as  start_ms + 1000 * j * hop / rate  (it does not know the stretch), put on the recording clock:
 * start_ms + stretch * (tServer - start_ms).
 */
export function fromServerTime(tServer, startMs, stretch) {
  if (stretch === 1) return tServer;                           // (exact: no rounding noise for evenly timed sound)
  return startMs + stretch * (tServer - startMs);
}

// ---------------------------------------------------------------- pieces

/**
 * The pieces of [fromMs, toMs): [{index, from_ms, to_ms}]. A piece is at most SPEC.pieceMs long; the next one starts SPEC.overlapMs before the end of the one
 * before. The last one ends at toMs. An empty or reversed window (or numbers that are not numbers) gives no pieces.
 */
export function splitPieces(fromMs, toMs, { pieceMs = SPEC.pieceMs, overlapMs = SPEC.overlapMs } = {}) {
  if (!Number.isFinite(fromMs) || !Number.isFinite(toMs) || !(toMs > fromMs) || !(pieceMs > overlapMs) || overlapMs < 0) return [];
  const pieces = [];
  let from = fromMs;
  for (;;) {
    const to = Math.min(toMs, from + pieceMs);
    pieces.push({ index: pieces.length, from_ms: from, to_ms: to });
    if (to >= toMs) break;
    from = to - overlapMs;
  }
  return pieces;
}

// ---------------------------------------------------------------- what goes over the wire

const B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/** Standard base64 (RFC 4648, with padding) of a Uint8Array. */
export function toBase64(bytes) {
  let out = "";
  const n = bytes.length;
  for (let i = 0; i < n; i += 3) {
    const a = bytes[i], b = i + 1 < n ? bytes[i + 1] : 0, c = i + 2 < n ? bytes[i + 2] : 0;
    out += B64[a >> 2] + B64[((a & 3) << 4) | (b >> 4)];
    out += i + 1 < n ? B64[((b & 15) << 2) | (c >> 6)] : "=";
    out += i + 2 < n ? B64[c & 63] : "=";
  }
  return out;
}

/**
 * The request body of POST api/rec/<rid>/clap/sound for one piece. The ONE place that knows the field names:
 *   start_ms     recording time (ms) of the first block sent (finite number)
 *   sample_rate  the rate the samples were counted at (SPEC.sampleRate), hop_samples  samples per block (SPEC.hopSamples)
 *   hi, lo       base64 of the bytes of the two bands, equally long
 *   piece        0 for the first piece of a search, 1, 2 ... for the later ones (the server ignores the first WARMUP_MS of every piece but the first)
 */
export function buildSoundBody({ startMs, piece, hi, lo, rate = SPEC.sampleRate, hop = SPEC.hopSamples }) {
  return { start_ms: startMs, sample_rate: rate, hop_samples: hop, hi: toBase64(hi), lo: toBase64(lo), piece };
}

// ---------------------------------------------------------------- candidates

/**
 * What the server answered for one piece, as a clean list for the page:
 *   [{t_ms, peak_ms, over_db, decay_db, low_rise_db, strength, reason, text, piece}]
 * t_ms is the moment the sound starts to rise, peak_ms the moment of its peak; both are put on the recording clock (fromServerTime). Entries without a finite t_ms are
 * dropped; the other numbers are kept when finite and are null otherwise; strength is "clear" or "weak" (the server's word for how the sound looks, not a probability).
 */
export function candidatesFromAnswer(answer, { startMs, stretch, piece }) {
  const list = answer && Array.isArray(answer.candidates) ? answer.candidates : [];
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  const text = (v) => (typeof v === "string" ? v : "");
  const out = [];
  for (const c of list) {
    if (!c || typeof c !== "object" || num(c.t_ms) === null) continue;
    const peak = num(c.peak_ms);
    out.push({
      t_ms: fromServerTime(c.t_ms, startMs, stretch), peak_ms: peak === null ? null : fromServerTime(peak, startMs, stretch), over_db: num(c.over_db), decay_db: num(c.decay_db),
      low_rise_db: num(c.low_rise_db), strength: c.strength === "clear" ? "clear" : "weak", reason: text(c.reason), text: text(c.text), piece,
    });
  }
  return out;
}

/**
 * One list from the lists of several pieces: of two candidates closer than `mergeMs` (strictly) only the stronger one stays: the one that stands out more (over_db), then
 * the one that fades more (decay_db), then the earlier one. This is the rule and the distance of the server (gazewake/clap_sync.py merge_candidates, SPEC.mergeMs), so a
 * sound is judged the same way inside a piece and between two pieces. The result is sorted by time.
 */
export function mergeCandidates(list, mergeMs = SPEC.mergeMs) {
  const level = (v) => (v === null || v === undefined ? -Infinity : v);
  const strongFirst = [...list].sort((a, b) => {
    const over = level(b.over_db) - level(a.over_db);
    if (over) return over;
    const decay = level(b.decay_db) - level(a.decay_db);
    return decay || a.t_ms - b.t_ms;
  });
  const kept = [];
  for (const c of strongFirst) if (!kept.some((k) => Math.abs(k.t_ms - c.t_ms) < mergeMs)) kept.push(c);
  return kept.sort((a, b) => a.t_ms - b.t_ms);
}
