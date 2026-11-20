"""An INDEPENDENT oracle for the join of questionnaire answers to the per-minute table (gazewake/survey.py: join_table). Written on purpose in another way than the
code under test: no bisect, no sorting trick, no shared helper, exact fractions for the means. It looks at every row for every answer and decides each rule by
the plain sentence of the specification:

  * a row is the half-open minute [m, m + 60 s); an answer at t_ms belongs to the row that holds t0 + t_ms (an answer on the boundary: the next row);
  * "at" answers of a scale / number question: the mean of the minute's answers; of every other question: the one with the latest time (the later one in the
    list when the times are equal);
  * the count of answers in a minute (skipped, unfitting and gone-question answers are not counted); empty on a row outside the recording unless it holds answers;
  * "after" answers: one value per question (the last one in the list), on every row that overlaps the recording [0, duration) or the walk [start, end) when `repeat`,
    else on the first such row only; the marker is 1 on a repeat, 0 on the first row, empty elsewhere.

Used by tests/test_survey.py only. Standard library only.
"""
from fractions import Fraction

MINUTE_NS = 60 * 10 ** 9
FORMULA = "=+-@\t\r"


def guard(text):
    return "'" + text if text and text[0] in FORMULA else text


def overlaps(row_ns, lo, hi):
    """Does the minute [row, row + 60 s) share a moment with [lo, hi)? (A span of no length counts when its single moment lies in the minute.)"""
    if hi > lo:
        return row_ns < hi and row_ns + MINUTE_NS > lo
    return row_ns <= lo < row_ns + MINUTE_NS


def row_holding(ns, rows_ns):
    """The index of the row whose minute holds the instant ns, found by trying every row; None when no row does."""
    for i, m in enumerate(rows_ns):
        if m <= ns < m + MINUTE_NS:
            return i
    return None


def number_text(fr):
    """A Fraction as the module writes a number: a whole number plainly, else the shortest decimal of the float (compared numerically by the test)."""
    return fr


def expected(rows_ns, questions, records, *, t0_ns, duration_ms, walk, repeat):
    """-> (cells, outside): cells[row index] = list of the expected appended cells, in the order of the module's columns; the numbers of a mean are Fractions (the test
    compares them to the written number with a tolerance); `outside` is the number of valid "at" answers that no row holds.
    `questions`: list of dicts {id, type, when, ordered?, choices?} that are INCLUDED (no free text). `records`: list of (record, fits) where `fits` says whether the
    record is a good answer to its question (the generator knows it); a record of a question that is not in `questions` is ignored."""
    by_id = {q["id"]: q for q in questions}
    spans = [(t0_ns, t0_ns + round(duration_ms * 1e6))]
    if walk is not None:
        spans.append((t0_ns + round(walk[0] * 1e6), t0_ns + round(walk[1] * 1e6)))
    n = len(rows_ns)
    on_span = [any(overlaps(m, lo, hi) for lo, hi in spans) for m in rows_ns]
    in_rec = [overlaps(m, spans[0][0], spans[0][1]) for m in rows_ns]
    carriers = [i for i in range(n) if on_span[i]]
    first = carriers[0] if carriers else None
    at_answers = {}                                   # (row, qid) -> list of (t_ms, position, value)
    after = {}
    outside = 0
    for position, (rec, fits) in enumerate(records):
        q = by_id.get(rec["q"])
        if q is None or not fits or rec.get("skipped"):
            continue
        if q["when"] == "after":
            after[q["id"]] = rec["v"]
            continue
        ns = t0_ns + round(rec["t_ms"] * 1e6)
        i = row_holding(ns, rows_ns)
        if i is None:
            outside += 1
        else:
            at_answers.setdefault((i, q["id"]), []).append((rec["t_ms"], position, rec["v"]))
    cells = []
    for i in range(n):
        row = []
        count = 0
        for q in questions:
            value = code = ""
            if q["when"] == "at":
                got = at_answers.get((i, q["id"]), [])
                count += len(got)
                if got:
                    if q["type"] in ("scale", "number"):
                        value = sum(Fraction(g[2]) for g in got) / len(got)
                    else:
                        latest = sorted(got, key=lambda g: (g[0], g[1]))[-1][2]
                        value, code = describe(q, latest)
            elif q["id"] in after and on_span[i] and (repeat or i == first):
                value, code = describe(q, after[q["id"]])
            row.append(value)
            if q["type"] == "yesno" or (q["type"] == "choice" and q.get("ordered")):
                row.append(code)
        if any(q["when"] == "at" for q in questions):
            row.append(str(count) if (in_rec[i] or count) else "")
        if any(q["when"] == "after" for q in questions):
            carries = bool(after) and on_span[i] and (repeat or i == first)
            row.append("" if not carries else ("0" if i == first else "1"))
        cells.append(row)
    return cells, outside


def describe(q, value):
    """(cell, code) of a categorical value, for the table."""
    if q["type"] == "yesno":
        return ("yes" if value else "no"), ("1" if value else "0")
    if q["type"] == "choice":
        return guard(value), (str(q["choices"].index(value) + 1) if q.get("ordered") else "")
    if q["type"] == "multi":
        return guard("; ".join(value)), ""
    if q["type"] in ("scale", "number"):
        return Fraction(value), ""
    return guard(value), ""
