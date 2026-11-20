// The walk as the numbers see it (docs/INTERFACES.md section 7, the walk rule of the round-3 review).
//
// session.walk is the RAW walk window: it comes from the phone GPS route, the user may have shifted it (Alignment tab), and so it may start before
// the recording, end after it, or lie wholly outside it. Every number the program shows "for the walk" is computed over the COUNTED window: the raw
// walk cut to [0, duration]. gazewake/metrics.py walk_window() does the same cut on the server; the two must agree.
// When the cut window is empty (a wrong shift, for example one hour) there is no counted walk: where a default is needed the whole recording is used,
// and the person is told so in plain words (WALK_OUTSIDE_NOTE). Whole-recording numbers never appear under the label "The walk".

/** The note that goes with a default that fell back from the walk to the whole recording. */
export const WALK_OUTSIDE_NOTE = "The walk lies outside the recording (check the time shift of the phone GPS in the Alignment tab), so the whole recording is used.";
/** The detail of the list entry "The walk" when the walk lies outside the recording. */
export const WALK_OUTSIDE_DETAIL = "lies outside the recording - check the time shift of the phone GPS (Alignment tab)";

/** The raw walk as {start_ms, end_ms} when it is a usable window (finite, end after start), else null. */
export function rawWalk(session) {
  const w = session && session.walk;
  return w && Number.isFinite(w.start_ms) && Number.isFinite(w.end_ms) && w.end_ms > w.start_ms ? w : null;
}

/** The counted walk: the raw walk cut to the recording -> {t0_ms, t1_ms}, or null when there is no walk or nothing of it lies inside the recording. */
export function countedWalk(session) {
  const w = rawWalk(session);
  if (!w || !Number.isFinite(session.duration_ms)) return null;
  const t0 = Math.max(0, w.start_ms), t1 = Math.min(session.duration_ms, w.end_ms);
  return t1 > t0 ? { t0_ms: t0, t1_ms: t1 } : null;
}

/** True when the recording has a walk but none of it lies inside the recording. */
export function walkOutside(session) {
  return !!rawWalk(session) && !countedWalk(session);
}
