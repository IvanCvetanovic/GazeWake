"""Statistics for comparing walks (docs/FEATURES_SPEC.md, Statistics tab): pure maths, no file, no network, no other gazewake module, standard library only.

THE UNIT IS THE WALK. Every function that compares takes ONE number per walk. Minutes or gaze samples of different walks are never pooled as if each
were a separate case (that gives p-values that are far too small, see the demonstration in tests/test_stats.py). What can be pooled is the set of
stretches INSIDE one walk, and only by the fixed rules of `pool`.

What is in here (public names; the shapes of the results are described at each function):

    describe(values)                         n, missing, coverage, mean, sd (n - 1), median, quartiles (R type 7 = Excel QUARTILE.INC), min, max
    pool(kind, parts)                        one walk's value from its stretches: rate = total count / total minutes, count-weighted and coverage-weighted means
    t_cdf, t_sf, t_ppf, t_isf, hedges_j      Student t and the small-sample factor of Hedges
    nct_cdf, nct_ci                          noncentral t (for the interval of an effect size)
    paired_summary, group_summary, welch_t   mean difference with interval, effect size with interval
    permutation_test_pairs/_groups           exact permutation p-values (no approximation ever), and their floors
    tier, tier_groups, tier_pairs            which of the three tiers a design reaches (effective_p_floor_max: the limit in force)
    holm, holm_adjust                        Holm step-down adjustment
    format_p                                 THE one way to write a p-value or a floor as text (plain decimal, 3 significant digits, monotone)
    compare_groups, compare_pairs            everything above for one measure, as one JSON-ready dictionary (what the route calls)

P-VALUES ARE OFF BY DEFAULT. `P_FLOOR_MAX = 0.0`. A p-value is only computed and shown when the SMALLEST p-value the exact test could possibly give for these
numbers of walks (the floor) is at most P_FLOOR_MAX. The recommended value for a study is `P_FLOOR_RECOMMENDED = 0.01` (8 pairs, or 5 v 5 walks); a value
above `P_FLOOR_CEILING = 0.05` is refused (StatsError). Tiers:

    values_only     fewer than 2 pairs, or fewer than 2 walks in a group: the values only, no interval, no p
    size_only       the floor is above P_FLOOR_MAX (always, while P_FLOOR_MAX = 0): difference, interval and effect size, no p
    exploratory_p   the floor is at most P_FLOOR_MAX: the exact permutation p is shown, labelled "p (exploratory)"

THE EXACT PERMUTATION TEST. Two groups: every way to give n_a of the n_a + n_b values to group A is counted (n_b of them to B); the statistic is the mean of
A minus the mean of B, which orders the splits exactly like the sum of one group does. Pairs: every way to flip the signs of the n differences
(2 ** n_nonzero patterns; a difference that is exactly 0 is left out). Two-sided p = min(1, 2 x the smaller of the two tails), where a tail counts the
splits at least as extreme as the observed one, the observed one included. Hence p >= 2 / (number of splits) = the floor, for EVERY group size:

    floor, two groups  =  min(1, 2 / C(n_a + n_b, n_a))        (4 v 4: 0.0286, 5 v 5: 0.0079, 3 v 2: 0.2)
    floor, n pairs     =  min(1, 2 / 2 ** n_nonzero)           (7 pairs: 0.0156, 8 pairs: 0.0078)

The count is exact: every number is read as the shortest decimal that gives the same float (so the values 0.1, 0.2 and 0.3 are exactly those decimals and
the sum of 0.1 and 0.2 ties with 0.3, as a person would expect), scaled to whole numbers, and the splits are counted by meeting in the middle (two halves of at most 2 ** 20 sums each for 40 walks), never by
sampling. A design whose work would exceed EXACT_MAX_WORK is NOT approximated: `permutation_test_*` says "feasible": False, and `compare_*` answers tier
size_only with a plain note. 40 walks in total (the limit MAX_WALKS) are always feasible.

ONE VARIANCE ASSUMPTION for two groups: both groups are assumed to vary equally (pooled, equal-variance Student). The interval of the difference, Hedges' g
and the interval of d (noncentral t) all use it. `welch_t` (unequal variances) is a documented function of its own; the Statistics tab does NOT use it.

Intervals are computed by GazeWake (continued fraction for the t distribution, quadrature in log space for the noncentral t) and are checked in
tests/test_stats.py against hand-computed values and an independent numerical integration, but NOT against R or SciPy: INTERVALS_CROSS_CHECKED says so
(False), and compare_* put INTERVALS_STATUS_SENTENCE into their notes (the page must show it) for as long as it is False. A person sets it to True after
numbers from a one-off R or SciPy run on made-up inputs have been pasted into the tests as plain numbers; the sentence is then left out.

Text rules: no sentence made here uses the word "significant", an effect-size label (small, medium, large), "proves", or words about how a person felt.
No normality test is offered (with 5 walks it cannot tell anything).

Missing and bad numbers. `describe` and `compare_*` leave out None, NaN, infinite numbers, booleans and non-numbers and say how many. The lower-level
functions (`paired_summary`, `group_summary`, `welch_t`, the t and noncentral t functions, `permutation_test_*`) raise StatsError for them.
Results contain only finite numbers, None, strings, lists and dictionaries (no NaN, no infinity), so they are JSON-ready.
"""
import math
from bisect import bisect_left, bisect_right
from decimal import Decimal
from fractions import Fraction

# ---------------------------------------------------------------------------------------------------------------- constants

P_FLOOR_MAX = 0.0               # p-values off. A study may set 0.01 (P_FLOOR_RECOMMENDED); never above P_FLOOR_CEILING (checked on every call)
P_FLOOR_RECOMMENDED = 0.01
P_FLOOR_CEILING = 0.05
CONFIDENCE = 0.95
MAX_WALKS = 40                  # walks in one comparison (both groups together; pairs)
EXACT_MAX_WORK = 1 << 21        # most half-sums a permutation test may build: exactly what 40 walks need (20 v 20, or 40 pairs): about 0.5 to 2 s, 150 to 200 MB at the peak
EXACT_TIME_CEILING_S = 10.0     # what an exact test at that cap is meant to stay within on a normal PC (measured 0.5 to 2 s). Not enforced by a clock: the cap on
                                # the WORK is what keeps the answer the same on every PC (a clock would turn a slow PC into a different p-value tier)
MIN_RATE_MINUTES = 5.0 / 60.0   # a rate needs at least 5 seconds in all (the same limit as the Metrics tab)
MAX_DF = 1e7                    # largest degrees of freedom accepted by the t functions

INTERVALS_CROSS_CHECKED = False
INTERVALS_STATUS_SENTENCE = "Intervals are computed by GazeWake and not cross-checked against R."

TIER_VALUES_ONLY = "values_only"
TIER_SIZE_ONLY = "size_only"
TIER_EXPLORATORY_P = "exploratory_p"
TIERS = (TIER_VALUES_ONLY, TIER_SIZE_ONLY, TIER_EXPLORATORY_P)

P_LABEL = "p (exploratory)"
UNIT_SENTENCE = "Every walk counts once: each walk gives one number, and the walks are compared with each other."
VARIANCE_SENTENCE = ("For two groups the interval of the difference, the effect size and its interval assume that both groups vary equally "
                     "(one pooled spread).")
INDEPENDENCE_SENTENCE = ("Walks of the same person are not independent of each other. If a person appears more than once, there are fewer "
                         "independent walks than the numbers above suggest.")
MANY_MEASURES_SENTENCE = ("The more measures are compared, the more likely it is that one of them differs by chance. When several p-values are shown "
                          "they are adjusted together (Holm); a measure picked after looking at many others is not covered by that.")
ZERO_SPREAD_SENTENCE = "Every walk gave the same value, so there is no spread to measure the difference against."
# "No spread" is three different facts, and each gets its own true sentence: all walks of both groups have one value (the sentence above), each group is flat but the
# two groups differ, and every pair has the same difference. In all three there is no interval (a range of width 0 would claim a certainty that a few walks cannot give).
ZERO_SPREAD_GROUPS_SENTENCE = "Within each group every walk gave the same value, so there is no spread to measure the difference against."
ZERO_SPREAD_PAIRS_SENTENCE = "Every pair gave the same difference, so there is no spread of the differences to measure it against."
NO_INTERVAL_SPREAD_NOTE = "No interval is given: without any spread it would claim a certainty that a few walks cannot give."
SPREAD_TOO_SMALL_NOTE = "The spread of the walks is so close to zero that GazeWake cannot work with it, so no interval and no effect size are given."
# The two sentences below define the sign of the difference; they are not a reading of the data and carry none of the cue words of tests/contract.py.
PAIRS_MEANING_SENTENCE = "A positive difference is one where condition A is higher than condition B."
GROUPS_MEANING_SENTENCE = "A positive difference is one where group A is higher than group B."
G_CORRECTION_NOTE = "Hedges' g is d with a correction for few walks; its interval is the interval of d with the same correction (approximate)."
NO_G_NOTE = "With 2 pairs there are too few degrees of freedom for the correction of Hedges' g, so only d is shown."
INTERVAL_TOO_FAR_NOTE = ("The interval of the effect size is not computed: the difference is extremely far out compared with the spread of the walks "
                         "(or the spread is almost zero).")
NOT_FEASIBLE_NOTE = "The exact test would take too long for this many walks, so no p-value is shown. GazeWake never replaces it by an approximation."
VALUES_ONLY_GROUPS_NOTE = "Each group needs at least 2 walks for an interval or a p-value; GazeWake shows the values only."
VALUES_ONLY_PAIRS_NOTE = "At least 2 walks with both conditions are needed for an interval or a p-value; GazeWake shows the values only."
TIES_NOTE = "Walks with exactly the same value in both conditions are left out of the p-value (they cannot change it)."

ALL_SENTENCES = (INTERVALS_STATUS_SENTENCE, UNIT_SENTENCE, VARIANCE_SENTENCE, INDEPENDENCE_SENTENCE, MANY_MEASURES_SENTENCE, ZERO_SPREAD_SENTENCE,
                 ZERO_SPREAD_GROUPS_SENTENCE, ZERO_SPREAD_PAIRS_SENTENCE, NO_INTERVAL_SPREAD_NOTE, SPREAD_TOO_SMALL_NOTE,
                 PAIRS_MEANING_SENTENCE, GROUPS_MEANING_SENTENCE, G_CORRECTION_NOTE, NO_G_NOTE, INTERVAL_TOO_FAR_NOTE, NOT_FEASIBLE_NOTE,
                 VALUES_ONLY_GROUPS_NOTE, VALUES_ONLY_PAIRS_NOTE, TIES_NOTE, P_LABEL)


class StatsError(ValueError):
    """A request the maths cannot answer (bad input, a limit). The message is a plain sentence that can be shown to the person."""


class NotPoolable(StatsError):
    """A variable that cannot be combined across stretches (median, spread ...). The message says so in a plain sentence."""


# ---------------------------------------------------------------------------------------------------------------- small helpers

def _as_float(x):
    """x as a finite float, or None for None, NaN, infinity, a bool, a text or anything that is not a number."""
    if isinstance(x, bool) or not isinstance(x, (int, float, Fraction, Decimal)):
        return None
    try:
        f = float(x)
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _finite_or_none(x):
    return x if x is not None and math.isfinite(x) else None


def _need_floats(values, what):
    """A list of finite floats, or StatsError (the lower-level functions do not guess what to do with missing numbers)."""
    out = []
    for v in values:
        f = _as_float(v)
        if f is None:
            raise StatsError(f"The numbers of {what} must all be finite numbers; one of them is missing or not a number.")
        out.append(f)
    return out


def _check_conf(conf):
    c = _as_float(conf)
    if c is None or not 0.0 < c < 1.0:
        raise StatsError("The confidence level must be a number between 0 and 1 (for example 0.95).")
    return c


def _mean(xs):
    return math.fsum(xs) / len(xs)


def _variance(xs, mean):
    """Sample variance (divide by n - 1); xs has at least 2 values."""
    return math.fsum([(x - mean) * (x - mean) for x in xs]) / (len(xs) - 1)


def _is_flat(xs):
    """True when all numbers are the same, up to rounding noise (spread below 1e-12 of the largest absolute value)."""
    top = max(abs(x) for x in xs)
    return max(xs) - min(xs) <= 1e-12 * top


def format_p(x):
    """A p-value, a floor or a limit as text: 3 significant digits in plain decimal notation, never with an 'e' (0.0625, 0.00794, 0.2, 1, and 2 / 2 ** 40 as
    0.00000000000182). Rounding to 3 digits never reverses the order of two numbers, so a p-value written with this function is never below the floor written
    with it (p >= floor). EVERY p, adjusted p and floor on a page or in a file must be written by this one function: other digits would break that."""
    return format(Decimal(f"{float(x):.3g}"), "f")        # float(): a Fraction has no format specs before Python 3.12


def _scrub(obj):
    """The same structure with every non-finite float replaced by None (results must be JSON-ready)."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_scrub(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------------------------------------------- descriptive statistics

def _quantile7(xs, p):
    """Quantile p of the sorted list xs by R's default (type 7), which is also Excel's QUARTILE.INC / PERCENTILE.INC: the value at position (n - 1) * p,
    between its two neighbours in proportion."""
    h = (len(xs) - 1) * p
    lo = int(h)
    if lo + 1 >= len(xs):
        return xs[-1]
    return xs[lo] + (h - lo) * (xs[lo + 1] - xs[lo])


def describe(values, expected=None):
    """Plain descriptive numbers of a list of values (one signal in one window, or one number per walk).

    Returns {"n", "missing", "coverage", "mean", "sd", "median", "q1", "q3", "min", "max"}.
      * Left out as missing: None, NaN, +-infinity, booleans, anything that is not a number. `n` counts the numbers used, `missing` the ones left out.
      * coverage = n / expected, where expected defaults to the length of `values` (so it is 1.0 when nothing is missing) and is at most 1.0;
        None when expected is 0. Pass `expected` when values that never arrived are not in the list.
      * sd is the SAMPLE standard deviation (divide by n - 1): None for n < 2.
      * q1 / q3 are the inclusive quartiles (R type 7 = Excel QUARTILE.INC); other programs may use another rule at small n.
      * n = 0: every number is None. n = 1: mean, median, quartiles, min and max are that value, sd is None.
      * A number that cannot be computed (an overflow) is None."""
    items = list(values)
    if expected is None:
        total = len(items)
    else:
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
            raise StatsError("The expected number of values must be a whole number, 0 or more.")
        total = expected
    xs = sorted(f for f in map(_as_float, items) if f is not None)
    n = len(xs)
    out = {"n": n, "missing": len(items) - n, "coverage": (min(1.0, n / total) if total > 0 else None),
           "mean": None, "sd": None, "median": None, "q1": None, "q3": None, "min": None, "max": None}
    if n == 0:
        return out
    try:
        mean = _mean(xs)
        out["mean"] = _finite_or_none(mean)
        if n >= 2 and out["mean"] is not None:
            out["sd"] = _finite_or_none(math.sqrt(_variance(xs, mean)))
    except OverflowError:
        pass
    out["median"] = xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0
    out["q1"], out["q3"] = _quantile7(xs, 0.25), _quantile7(xs, 0.75)
    out["min"], out["max"] = xs[0], xs[-1]
    return _scrub(out)


# ---------------------------------------------------------------------------------------------------------------- pooling of stretches

POOLABLE_KINDS = ("rate", "count_weighted_mean", "coverage_weighted_mean", "sum")
NON_POOLABLE_KINDS = ("median", "sd", "quartile", "min", "max", "first", "last", "position", "pupil")
_POOL_KEYS = {"rate": ("count", "minutes"), "count_weighted_mean": ("value", "count"), "coverage_weighted_mean": ("value", "coverage", "minutes"),
              "sum": ("value",)}
_WEIGHT_UNITS = {"rate": "minutes", "count_weighted_mean": "events", "coverage_weighted_mean": "minutes covered", "sum": None}


def poolable(kind):
    """True for the kinds `pool` can combine."""
    return kind in POOLABLE_KINDS


def _pool_number(part, key):
    """A part's number: a float, or None when it is missing (None, NaN, infinity, not a number). A negative number is a bug of the caller."""
    f = _as_float(part.get(key)) if hasattr(part, "get") else None
    if f is not None and f < 0.0 and key != "value":
        raise StatsError(f"A stretch cannot have a negative '{key}'.")
    return f


def pool(kind, parts, *, min_minutes=MIN_RATE_MINUTES):
    """One walk's value for one variable, from the numbers of its stretches (segments). `parts` is a list of dictionaries; the keys depend on `kind`:

      "rate"                    {"count", "minutes"}                   total count / total minutes. NOT the mean of the rates of the stretches:
                                                                       30 per minute for 1 minute plus 40 events in 2 minutes = 70 / 3 = 23.33, not 25.
      "count_weighted_mean"     {"value", "count"}                     each stretch's mean weighted by its number of events (a mean fixation duration,
                                                                       a mean saccade amplitude): sum(value x count) / sum(count) = the mean of all events together
      "coverage_weighted_mean"  {"value", "coverage", "minutes"}      each stretch's mean weighted by coverage x minutes (the time that really had data)
      "sum"                     {"value"}                              added up (a distance)

    A stretch whose numbers are missing (None, NaN ...) is left out of BOTH the numerator and the denominator and counted in "n_skipped"; it is never
    treated as 0 (a stretch without an event table is not a stretch with no events). Pool from counts and minutes, not from a rate field that may be null.

    Returns {"kind", "value", "n_parts", "n_used", "n_skipped", "weight", "weight_unit", "total", "note"}: `value` is None when nothing can be said (no
    stretch used, total weight 0, a rate over less than `min_minutes`) and `note` then says why. `weight` is the denominator, `total` the numerator.
    Raises NotPoolable (median, sd, quartile, min, max, first, last, position, pupil ...) with a plain sentence, and StatsError for an unknown kind."""
    if kind in NON_POOLABLE_KINDS:
        raise NotPoolable(f"A {kind} of several stretches cannot be worked out from the {kind} of each stretch, so GazeWake does not combine it. "
                          f"Use the stretches one by one.")
    if kind not in POOLABLE_KINDS:
        raise StatsError(f"GazeWake has no rule for combining '{kind}'.")
    keys = _POOL_KEYS[kind]
    parts = list(parts)
    used = []
    for part in parts:
        nums = [_pool_number(part, k) for k in keys]
        if any(x is None for x in nums):
            continue
        if kind == "coverage_weighted_mean" and nums[1] > 1.0 + 1e-9:
            raise StatsError("The coverage of a stretch cannot be above 1.")
        used.append(nums)
    out = {"kind": kind, "value": None, "n_parts": len(parts), "n_used": len(used), "n_skipped": len(parts) - len(used), "weight": None,
           "weight_unit": _WEIGHT_UNITS[kind], "total": None, "note": None}
    if not used:
        out["note"] = "No stretch has the numbers needed to work this out."
        return out
    if kind == "rate":
        total, weight = math.fsum(u[0] for u in used), math.fsum(u[1] for u in used)
        value = total / weight if weight >= max(min_minutes, 1e-300) else None
        if value is None:
            out["note"] = ("The stretches add up to less than 5 seconds, which is too short for a rate." if weight > 0
                           else "The stretches have no time, so there is no rate.")
    elif kind == "count_weighted_mean":
        total, weight = math.fsum(u[0] * u[1] for u in used), math.fsum(u[1] for u in used)
        value = total / weight if weight > 0 else None
        if value is None:
            out["note"] = "No event was counted in these stretches, so there is no mean."
    elif kind == "coverage_weighted_mean":
        weights = [u[1] * u[2] for u in used]
        total, weight = math.fsum(u[0] * w for u, w in zip(used, weights)), math.fsum(weights)
        value = total / weight if weight > 0 else None
        if value is None:
            out["note"] = "No stretch has data, so there is no mean."
    else:
        total = weight = math.fsum(u[0] for u in used)
        value = total
        weight = None
    out["value"], out["total"], out["weight"] = _finite_or_none(value), _finite_or_none(total), _finite_or_none(weight)
    return out


# ---------------------------------------------------------------------------------------------------------------- Student t

_BETA_MAXIT = 200000
_EPS = 1e-15


def _betacf(a, b, x):
    """Continued fraction of the regularised incomplete beta function (modified Lentz); needs x < (a + 1) / (a + b + 2) to converge quickly."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, _BETA_MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            return h
    raise StatsError("The t distribution could not be computed for these degrees of freedom.")


def _betai_pair(a, b, x, y):
    """(I, 1 - I) for the regularised incomplete beta I_x(a, b); y must be 1 - x (the caller gives it exactly). The smaller of the two keeps full
    relative accuracy, which is what the tails of the t distribution need."""
    if x <= 0.0:
        return 0.0, 1.0
    if y <= 0.0:
        return 1.0, 0.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(y))
    if x < (a + 1.0) / (a + b + 2.0):
        i = front * _betacf(a, b, x) / a
        return i, 1.0 - i
    j = front * _betacf(b, a, y) / b
    return 1.0 - j, j


def _check_df(df, low=0.0, strict=True):
    """df as a float: above `low` (strict) or at least `low`, and at most MAX_DF; StatsError otherwise."""
    f = _as_float(df)
    if f is None or (f <= low if strict else f < low) or f > MAX_DF:
        raise StatsError(f"The degrees of freedom must be a number {'above' if strict else 'of at least'} {low:g} and at most {MAX_DF:g}.")
    return f


def _t_tail(t_abs, df):
    """Upper tail P(T > t_abs) for t_abs >= 0."""
    if t_abs == 0.0:
        return 0.5
    t2 = t_abs * t_abs
    i, _ = _betai_pair(df / 2.0, 0.5, df / (df + t2), t2 / (df + t2))
    return 0.5 * i


def t_sf(t, df):
    """P(T > t) for Student's t with df degrees of freedom (the upper tail; accurate also far out in the tail)."""
    df = _check_df(df)
    t = _as_float(t)
    if t is None:
        raise StatsError("The t value must be a finite number.")
    q = _t_tail(abs(t), df)
    return q if t > 0 else (1.0 - q if t < 0 else 0.5)


def t_cdf(t, df):
    """P(T <= t) for Student's t with df degrees of freedom."""
    t = _as_float(t)
    if t is None:
        raise StatsError("The t value must be a finite number.")
    return t_sf(-t, df)


def t_isf(q, df):
    """The t value with upper tail probability q (0 < q < 1): t_isf(0.025, 4) = 2.7764451. Accurate for very small q (q is not turned into 1 - q)."""
    df = _check_df(df)
    q = _as_float(q)
    if q is None or not 0.0 < q < 1.0:
        raise StatsError("A probability must be between 0 and 1 (not including them).")
    if q == 0.5:
        return 0.0
    if q > 0.5:
        return -t_isf(1.0 - q, df)
    lo, hi = 0.0, 1.0
    while _t_tail(hi, df) > q:
        lo, hi = hi, hi * 2.0
        if hi > 1e300:
            raise StatsError("That probability is too small for these degrees of freedom.")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if _t_tail(mid, df) > q:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 4e-16 * hi:
            break
    return 0.5 * (lo + hi)


def t_ppf(p, df):
    """The t value with P(T <= t) = p (0 < p < 1): t_ppf(0.975, 4) = 2.7764451."""
    p = _as_float(p)
    if p is None or not 0.0 < p < 1.0:
        raise StatsError("A probability must be between 0 and 1 (not including them).")
    return t_isf(1.0 - p, df) if p >= 0.5 else -t_isf(p, df)


def hedges_j(df):
    """Hedges' small-sample factor J(df) = Gamma(df/2) / (sqrt(df/2) x Gamma((df - 1)/2)): J(4) = 0.797885, and it grows towards 1.
    Needs df > 1 (at df = 1 the factor is 0 and the correction means nothing): StatsError otherwise."""
    df = _check_df(df, 1.0)
    return math.exp(math.lgamma(df / 2.0) - math.lgamma((df - 1.0) / 2.0)) / math.sqrt(df / 2.0)


# ---------------------------------------------------------------------------------------------------------------- noncentral t

_NCT_L = 7.0           # the chi density is integrated over sqrt(df) +- 7 (its spread is below 0.71, so that is 9 spreads and more)
_NCT_H_MAX = 0.01      # node spacing at most
_NCT_H_MIN = 0.0002    # a finer spacing is refused (|t| above about 140 x sqrt(df), no interval)
_RT2 = math.sqrt(2.0)


def _nct_nodes(df, t):
    """Nodes and Simpson weights of the integral over the chi density (log space; w = 0 guarded for df = 1 where the density is not zero).
    The spacing shrinks for large |t|, where the normal-CDF factor changes quickly. Returns (z, weight) lists; independent of delta, so one set of
    nodes serves a whole inversion."""
    v = float(df)
    sv = math.sqrt(v)
    lo, hi = max(0.0, sv - _NCT_L), sv + _NCT_L
    slope = abs(t) / sv                           # the normal-CDF factor changes over a width of 1 / slope in w
    h = _NCT_H_MAX if t == 0.0 else min(_NCT_H_MAX, 1.0 / (3.0 * slope), 0.0146 / max(1.0, slope) ** 0.75)   # resolve that width; keep the end-point error of Simpson's rule near 1e-10
    if h < _NCT_H_MIN:
        raise StatsError("The noncentral t distribution is not computed for a t value so far from 0 compared with the degrees of freedom.")
    n = int(math.ceil((hi - lo) / h))
    n += n & 1
    h = (hi - lo) / n
    const = math.log(2.0) - (v / 2.0) * math.log(2.0) - math.lgamma(v / 2.0)
    zs, ws = [], []
    for i in range(n + 1):
        w = lo + i * h
        if w <= 0.0:
            if v != 1.0:
                continue                              # (v - 1) log w would be 0 x -infinity; for df > 1 the density is 0 there
            logf = const                              # df = 1: the density is the half-normal one, not zero, at w = 0
        else:
            logf = const + (v - 1.0) * math.log(w) - 0.5 * w * w
        f = math.exp(logf) if logf > -700.0 else 0.0
        if f == 0.0:
            continue
        c = 1 if i == 0 or i == n else (4 if i & 1 else 2)
        zs.append(w / sv)
        ws.append(f * c * h / 3.0)
    return zs, ws


def _nct_cdf_nodes(nodes, t, delta):
    zs, ws = nodes
    r = 1.0 / _RT2
    erfc = math.erfc
    s = 0.5 * sum([w * erfc((delta - t * z) * r) for z, w in zip(zs, ws)])
    return min(1.0, max(0.0, s))


def nct_cdf(t, df, delta):
    """P(T <= t) for the noncentral t distribution with df degrees of freedom and noncentrality delta: T = (Z + delta) / sqrt(chi2_df / df), computed as
    the integral over the chi density of the normal CDF at (t w / sqrt(df) - delta). Simpson's rule in log space; accurate to about 1e-9 for whole degrees of
    freedom (tests compare it with an independent integration; between 1 and 2 degrees of freedom the density is not smooth at 0 and the accuracy is lower). df >= 1. At delta = 0 it is the central t distribution. Raises StatsError for a |t| above about 140 x sqrt(df)."""
    df = _check_df(df, 1.0, strict=False)
    t, delta = _as_float(t), _as_float(delta)
    if t is None or delta is None:
        raise StatsError("The t value and the noncentrality must be finite numbers.")
    return _nct_cdf_nodes(_nct_nodes(df, t), t, delta)


def _illinois(g, lo, hi, glo, ghi, target):
    """Root of g(x) = target on [lo, hi] where g is decreasing, g(lo) >= target >= g(hi) (regula falsi with the Illinois correction; the bracket never
    loses the root)."""
    flo, fhi = glo - target, ghi - target
    side = 0
    x = 0.5 * (lo + hi)
    for _ in range(300):
        x = 0.5 * (lo + hi) if fhi == flo else (lo * fhi - hi * flo) / (fhi - flo)
        if not lo <= x <= hi:
            x = 0.5 * (lo + hi)
        fx = g(x) - target
        if abs(fx) <= 1e-13 or hi - lo <= 1e-12 * max(1.0, abs(x)):
            return x
        if fx > 0.0:
            lo, flo = x, fx
            if side == 1:
                fhi *= 0.5
            side = 1
        else:
            hi, fhi = x, fx
            if side == -1:
                flo *= 0.5
            side = -1
    return x


def _solve_decreasing(g, target, start):
    """The x with g(x) = target for a decreasing g: an expanding bracket from `start` (steps 1, 2, 4 ...), then _illinois."""
    ga = g(start)
    if ga == target:
        return start
    a, step = start, 1.0
    if ga > target:                                   # the root lies to the right
        for _ in range(60):
            b = a + step
            gb = g(b)
            if gb <= target:
                return _illinois(g, a, b, ga, gb, target)
            a, ga, step = b, gb, step * 2.0
    else:                                             # to the left
        for _ in range(60):
            b = a - step
            gb = g(b)
            if gb >= target:
                return _illinois(g, b, a, gb, ga, target)
            a, ga, step = b, gb, step * 2.0
    raise StatsError("The interval of the effect size could not be bracketed.")


def nct_ci(t, df, conf=CONFIDENCE):
    """Confidence interval (lower, upper) for the noncentrality delta behind an observed t (Cumming and Finch's inversion): the delta for which the
    observed t is the (1 + conf)/2 quantile is the lower limit, the delta for which it is the (1 - conf)/2 quantile the upper one. An effect size d is
    delta / sqrt(n_eff): n_eff = n for pairs, n_a n_b / (n_a + n_b) for two groups. Expanding bracket from t, then a safeguarded root finder; a
    large |t| still brackets; a few milliseconds (under 50 ms even for an extreme t). Raises StatsError for a |t| above about 140 x sqrt(df) (no interval)."""
    df = _check_df(df, 1.0, strict=False)
    t = _as_float(t)
    conf = _check_conf(conf)
    if t is None:
        raise StatsError("The t value must be a finite number.")
    nodes = _nct_nodes(df, t)

    def g(delta):
        return _nct_cdf_nodes(nodes, t, delta)

    alpha = 1.0 - conf
    return _solve_decreasing(g, 1.0 - alpha / 2.0, t), _solve_decreasing(g, alpha / 2.0, t)


# ---------------------------------------------------------------------------------------------------------------- mean differences and effect sizes

def _t_interval(estimate, se, df, conf):
    crit = t_isf((1.0 - conf) / 2.0, df)
    return [estimate - crit * se, estimate + crit * se]


def _effect_interval(t, df, n_eff, conf):
    """Interval of the effect size d from the observed t: the noncentral t interval of delta divided by sqrt(n_eff); None when it cannot be computed."""
    try:
        lo, hi = nct_ci(t, df, conf)
    except StatsError:
        return None
    root = math.sqrt(n_eff)
    return [lo / root, hi / root]


def _effect_block(d, df, interval, kind):
    """d, Hedges' correction and g with its interval. df < 2: no correction (J(1) = 0)."""
    block = {"kind": kind, "d": d, "j": None, "g": None, "d_ci": interval, "g_ci": None}
    if d is not None and df >= 2:
        j = hedges_j(df)
        block["j"], block["g"] = j, j * d
        block["g_ci"] = None if interval is None else [j * interval[0], j * interval[1]]
    return block


def paired_summary(a, b, conf=CONFIDENCE):
    """Paired design: a[i] and b[i] are the values of condition A and B of walk i. Needs at least 2 pairs (StatsError otherwise).

    Returns {"design": "paired", "n", "df", "conf", "mean_a", "mean_b", "mean_diff" (A minus B), "sd_diff" (n - 1), "se", "t", "ci" [lo, hi],
    "zero_spread", "effect": {"kind": "hedges_g_z", "d" (= d_z = mean / sd of the differences), "j", "g", "d_ci", "g_ci"}}.
    Interval of the mean: Student t, mean +- t(0.975, n - 1) x sd / sqrt(n). Interval of d: noncentral t. g = J(n - 1) x d (None for 2 pairs: J(1) = 0).
    All spread equal to zero (every difference the same, or all zero): t, d, g and the interval "ci" are None (a range of width 0 would claim a certainty
    that a few walks cannot give). A difference so large against its spread that the noncentral interval cannot be computed gives d_ci None."""
    xs, ys = _need_floats(a, "condition A"), _need_floats(b, "condition B")
    if len(xs) != len(ys):
        raise StatsError("Both conditions need the same number of walks.")
    n = len(xs)
    if n < 2:
        raise StatsError("At least 2 walks with both conditions are needed.")
    conf = _check_conf(conf)
    diffs = [x - y for x, y in zip(xs, ys)]
    mean = _mean(diffs)
    df = n - 1
    out = {"design": "paired", "n": n, "df": df, "conf": conf, "mean_a": _mean(xs), "mean_b": _mean(ys), "mean_diff": mean, "sd_diff": None, "se": None,
           "t": None, "ci": None, "zero_spread": False}
    if _is_flat(diffs) or all(d == 0.0 for d in diffs):
        out["zero_spread"], out["sd_diff"], out["se"] = True, 0.0, 0.0
        out["effect"] = _effect_block(None, df, None, "hedges_g_z")
        return _scrub(out)
    sd = math.sqrt(_variance(diffs, mean))
    if sd <= 0.0:
        out["zero_spread"], out["sd_diff"], out["se"] = True, 0.0, 0.0
        out["effect"] = _effect_block(None, df, None, "hedges_g_z")
        return _scrub(out)
    se = sd / math.sqrt(n)
    t = mean / se
    out.update(sd_diff=sd, se=se, t=t, ci=_t_interval(mean, se, df, conf))
    d = mean / sd
    out["effect"] = _effect_block(d, df, _effect_interval(t, df, n, conf), "hedges_g_z")
    return _scrub(out)


def group_summary(a, b, conf=CONFIDENCE):
    """Two groups of walks, ONE variance assumption: both groups vary equally (pooled, equal-variance Student). Needs at least 2 walks per group.

    Returns {"design": "groups", "n_a", "n_b", "df" (n_a + n_b - 2), "conf", "mean_a", "mean_b", "sd_a", "sd_b", "sd_pooled", "mean_diff" (A minus B),
    "se", "t", "ci", "zero_spread", "effect": {"kind": "hedges_g", "d" (= mean_diff / sd_pooled), "j", "g" (= J(df) x d), "d_ci", "g_ci"}}.
    sd_pooled = sqrt(((n_a - 1) sd_a^2 + (n_b - 1) sd_b^2) / df); se = sd_pooled sqrt(1/n_a + 1/n_b); the interval of d is the noncentral t interval
    of delta divided by sqrt(n_a n_b / (n_a + n_b)). Both groups flat (every walk of a group the same value): t, d, g and the interval "ci" are None."""
    xs, ys = _need_floats(a, "group A"), _need_floats(b, "group B")
    n1, n2 = len(xs), len(ys)
    if n1 < 2 or n2 < 2:
        raise StatsError("Each group needs at least 2 walks.")
    conf = _check_conf(conf)
    m1, m2 = _mean(xs), _mean(ys)
    v1, v2 = _variance(xs, m1), _variance(ys, m2)
    df = n1 + n2 - 2
    diff = m1 - m2
    out = {"design": "groups", "n_a": n1, "n_b": n2, "df": df, "conf": conf, "mean_a": m1, "mean_b": m2, "sd_a": math.sqrt(v1), "sd_b": math.sqrt(v2),
           "sd_pooled": None, "mean_diff": diff, "se": None, "t": None, "ci": None, "zero_spread": False}
    if _is_flat(xs) and _is_flat(ys):
        out["zero_spread"], out["sd_pooled"], out["se"] = True, 0.0, 0.0
        out["effect"] = _effect_block(None, df, None, "hedges_g")
        return _scrub(out)
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / df)
    if sp <= 0.0:
        out["zero_spread"], out["sd_pooled"], out["se"] = True, 0.0, 0.0
        out["effect"] = _effect_block(None, df, None, "hedges_g")
        return _scrub(out)
    se = sp * math.sqrt(1.0 / n1 + 1.0 / n2)
    t = diff / se
    out.update(sd_pooled=sp, se=se, t=t, ci=_t_interval(diff, se, df, conf))
    out["effect"] = _effect_block(diff / sp, df, _effect_interval(t, df, n1 * n2 / (n1 + n2), conf), "hedges_g")
    return _scrub(out)


def welch_t(a, b, conf=CONFIDENCE):
    """Welch's unequal-variance comparison of two groups (a documented function; the Statistics tab uses the POOLED form, see group_summary).

    se = sqrt(s_a^2/n_a + s_b^2/n_b); t = (mean_a - mean_b) / se; df by Welch-Satterthwaite = (v_a + v_b)^2 / (v_a^2/(n_a - 1) + v_b^2/(n_b - 1)) with
    v = s^2/n; interval = difference +- t(0.975, df) x se. Hand example: [1, 2, 3] against [4, 5, 6] gives difference -3, se 0.8165, t -3.674, df 4,
    interval (-5.267, -0.733). With unequal sizes and variances df is not a whole number: [2, 4, 6] against [1, 3, 5, 7, 9] gives df = 100/17.
    Returns {"design": "welch", "n_a", "n_b", "mean_a", "mean_b", "mean_diff", "se", "t", "df", "conf", "ci"}; both spreads 0: se, t, df and ci are None."""
    xs, ys = _need_floats(a, "group A"), _need_floats(b, "group B")
    n1, n2 = len(xs), len(ys)
    if n1 < 2 or n2 < 2:
        raise StatsError("Each group needs at least 2 walks.")
    conf = _check_conf(conf)
    m1, m2 = _mean(xs), _mean(ys)
    q1, q2 = _variance(xs, m1) / n1, _variance(ys, m2) / n2
    diff = m1 - m2
    out = {"design": "welch", "n_a": n1, "n_b": n2, "mean_a": m1, "mean_b": m2, "mean_diff": diff, "se": None, "t": None, "df": None, "conf": conf,
           "ci": None}
    if _is_flat(xs) and _is_flat(ys):
        return _scrub(out)
    if q1 + q2 <= 0.0:
        return _scrub(out)
    se = math.sqrt(q1 + q2)
    df = (q1 + q2) ** 2 / (q1 * q1 / (n1 - 1) + q2 * q2 / (n2 - 1))
    out.update(se=se, t=diff / se, df=df, ci=_t_interval(diff, se, df, conf))
    return _scrub(out)


# ---------------------------------------------------------------------------------------------------------------- exact permutation tests

def effective_p_floor_max(value=None):
    """The limit for showing a p-value, as an exact Fraction: `value`, or the module constant P_FLOOR_MAX read now (so a test or a study can change it).
    StatsError if it is not a number from 0 to P_FLOOR_CEILING (0.05)."""
    raw = P_FLOOR_MAX if value is None else value
    f = _as_float(raw)
    if f is None or not 0.0 <= f <= P_FLOOR_CEILING:
        raise StatsError(f"The limit for showing p-values must be a number from 0 to {P_FLOOR_CEILING}: a larger value would show p-values that the number "
                         f"of walks cannot support.")
    return Fraction(repr(f))


def _floor_fraction_groups(n_a, n_b):
    return min(Fraction(1), Fraction(2, math.comb(n_a + n_b, n_a)))


def _floor_fraction_pairs(n_nonzero):
    return min(Fraction(1), Fraction(2, 1 << n_nonzero))


def permutation_floor_groups(n_a, n_b):
    """The smallest two-sided p-value the exact test can give for groups of n_a and n_b walks: min(1, 2 / C(n_a + n_b, n_a)). A float."""
    return float(_floor_fraction_groups(n_a, n_b))


def permutation_floor_pairs(n_nonzero):
    """The smallest two-sided p-value the sign-flip test can give with n_nonzero differences that are not 0: min(1, 2 / 2 ** n_nonzero). A float."""
    return float(_floor_fraction_pairs(n_nonzero))


def _sum_count(k, m):
    return sum(math.comb(m, j) for j in range(0, min(k, m) + 1))


def exact_work_groups(n_a, n_b):
    """The number of half-sums the exact test of two groups builds (the cost; compared with EXACT_MAX_WORK before anything is built)."""
    n, k = n_a + n_b, min(n_a, n_b)
    h = n // 2
    return _sum_count(k, h) + _sum_count(k, n - h)


def exact_work_pairs(n_nonzero):
    """The number of half-sums the sign-flip test builds: 2 ** (n // 2) + 2 ** (n - n // 2)."""
    h = n_nonzero // 2
    return (1 << h) + (1 << (n_nonzero - h))


def _scaled_ints(values):
    """The values as whole numbers times one common power of ten: [ints, exponent]. Each float is read as its shortest decimal (repr), so 0.1, 0.2 and
    0.3 are exactly those numbers; the integers are exact. Raises StatsError when the values differ in size by more than 80 powers of ten."""
    parts = []
    for v in values:
        sign, digits, exp = Decimal(repr(float(v))).as_tuple()
        parts.append((-1 if sign else 1, int("".join(map(str, digits))), exp))
    low = min(p[2] for p in parts)
    if max(p[2] for p in parts) - low > 80:
        raise StatsError("The values differ too much in size for an exact test.")
    return [s * c * 10 ** (e - low) for s, c, e in parts], low


def _sorted_sums_by_size(items, k):
    """lists[j] = sorted sums of all j-element subsets of items, for j = 0..k (built by adding one item at a time; the two sorted runs merge in linear time)."""
    lists = [[0]] + [[] for _ in range(k)]
    for done, x in enumerate(items):
        for j in range(min(k - 1, done), -1, -1):
            src = lists[j]
            if src:
                dst = lists[j + 1]
                dst.extend([s + x for s in src])
                dst.sort()
    return lists


def _sorted_sums(items):
    """All 2 ** len(items) subset sums, sorted."""
    sums = [0]
    for x in items:
        sums.extend([s + x for s in sums])
        sums.sort()
    return sums


def _pairs_at_least_and_at_most(left, right, obs):
    """(number of (l, r) with l + r >= obs, number with l + r <= obs) for two sorted lists; bisection over the shorter one."""
    if len(left) > len(right):
        left, right = right, left
    m = len(right)
    ge = le = 0
    for l in left:
        need = obs - l
        ge += m - bisect_left(right, need)
        le += bisect_right(right, need)
    return ge, le


def _count_groups(ints, k, obs):
    """Among the C(len(ints), k) subsets of size k: how many have a sum >= obs, how many <= obs (observed subset included in both), and the total."""
    h = len(ints) // 2
    left, right = _sorted_sums_by_size(ints[:h], k), _sorted_sums_by_size(ints[h:], k)
    ge = le = seen = 0
    for j in range(0, k + 1):
        a, b = left[j], right[k - j]
        if a and b:
            seen += len(a) * len(b)
            g, l = _pairs_at_least_and_at_most(a, b, obs)
            ge, le = ge + g, le + l
    if seen != math.comb(len(ints), k):
        raise StatsError("Internal check failed: the splits were not counted completely.")
    return ge, le, seen


def _count_signs(ints, obs):
    """Among the 2 ** len(ints) subsets: how many have a sum >= obs, how many <= obs, and the total."""
    h = len(ints) // 2
    ge, le = _pairs_at_least_and_at_most(_sorted_sums(ints[:h]), _sorted_sums(ints[h:]), obs)
    return ge, le, 1 << len(ints)


def _permutation_result(ge, le, total, floor):
    smaller = min(ge, le)
    p = min(Fraction(1), Fraction(2 * smaller, total))
    if p < floor:                                    # cannot happen (the observed split is in both tails); a failed check is a bug, not a result
        raise StatsError("Internal check failed: the p-value is below its floor.")
    return {"feasible": True, "p": float(p), "p_exact": [p.numerator, p.denominator], "tail_ge": ge, "tail_le": le, "splits": total,
            "floor": float(floor), "note": None}


def _infeasible(floor, splits):
    return {"feasible": False, "p": None, "p_exact": None, "tail_ge": None, "tail_le": None, "splits": splits, "floor": float(floor), "note": NOT_FEASIBLE_NOTE}


def permutation_test_groups(a, b, *, max_work=EXACT_MAX_WORK):
    """Exact two-sided permutation test for two groups of walks (mean of A minus mean of B), whatever the tier: it always computes when it can.

    Returns {"feasible", "p", "p_exact" [numerator, denominator], "tail_ge", "tail_le", "splits" (= C(n_a + n_b, n_a)), "floor", "note"}.
    p = min(1, 2 x min(tail_ge, tail_le) / splits) where tail_ge counts the splits whose mean difference (A minus B) is at least the observed one and
    tail_le the ones at most the observed one (the observed split is in both, ties count in both). So p >= floor = min(1, 2 / splits) always.
    When exact_work_groups(n_a, n_b) is above `max_work` NOTHING is built and the result is {"feasible": False, "p": None, ... "note": <sentence>}; there is
    never an approximate p. StatsError for missing numbers or an empty group."""
    xs, ys = _need_floats(a, "group A"), _need_floats(b, "group B")
    n1, n2 = len(xs), len(ys)
    if n1 < 1 or n2 < 1:
        raise StatsError("Each group needs at least 1 walk.")
    floor, splits = _floor_fraction_groups(n1, n2), math.comb(n1 + n2, n1)
    if exact_work_groups(n1, n2) > max_work:
        return _infeasible(floor, splits)
    ints, _ = _scaled_ints(xs + ys)
    if n1 <= n2:                                     # the statistic only has to order the splits: the sum of the smaller group does, in the other direction
        k, obs = n1, sum(ints[:n1])
    else:
        k, obs = n2, sum(ints[n1:])
    ge, le, total = _count_groups(ints, k, obs)
    if n1 > n2:                                      # the sums were those of group B: a large sum of B is a small mean difference
        ge, le = le, ge
    return _permutation_result(ge, le, total, floor)


def permutation_test_pairs(a, b, *, max_work=EXACT_MAX_WORK):
    """Exact two-sided sign-flip test for pairs (a[i] is condition A, b[i] condition B of walk i), the statistic being the sum (so the mean) of the
    differences A minus B. A difference that is exactly 0 (as decimal numbers) is left out and lowers n_nonzero.

    Returns the same keys as permutation_test_groups plus "n_nonzero"; "splits" is 2 ** n_nonzero; floor = min(1, 2 / 2 ** n_nonzero). All differences
    positive gives p = floor. Not feasible (exact_work_pairs above `max_work`): "feasible": False, p None, never an approximation."""
    xs, ys = _need_floats(a, "condition A"), _need_floats(b, "condition B")
    if len(xs) != len(ys):
        raise StatsError("Both conditions need the same number of walks.")
    ints, _ = _scaled_ints(xs + ys) if xs else ([], 0)
    n = len(xs)
    diffs = [ints[i] - ints[n + i] for i in range(n)]
    nonzero = [d for d in diffs if d != 0]
    m = len(nonzero)
    floor = _floor_fraction_pairs(m)
    if exact_work_pairs(m) > max_work:
        out = _infeasible(floor, 1 << m)
    else:
        mags = [abs(d) for d in nonzero]
        obs = sum(d for d in nonzero if d > 0)       # sign pattern P (the positive set) has sum >= obs exactly when the signed total is >= the observed total
        ge, le, total = _count_signs(mags, obs)
        out = _permutation_result(ge, le, total, floor)
    out["n_nonzero"] = m
    return out


# ---------------------------------------------------------------------------------------------------------------- tiers and Holm

def tier_groups(n_a, n_b, p_floor_max=None):
    """Tier of a two-group design: values_only (a group has fewer than 2 walks), size_only (floor above the limit) or exploratory_p."""
    limit = effective_p_floor_max(p_floor_max)
    if n_a < 2 or n_b < 2:
        return TIER_VALUES_ONLY
    return TIER_EXPLORATORY_P if _floor_fraction_groups(n_a, n_b) <= limit else TIER_SIZE_ONLY


def tier_pairs(n_pairs, n_nonzero=None, p_floor_max=None):
    """Tier of a paired design. values_only: fewer than 2 pairs. Otherwise the floor of n_nonzero differences (default: all pairs) against the limit:
    pairs whose two values are exactly equal cannot change the p-value, so they do not lower the floor."""
    limit = effective_p_floor_max(p_floor_max)
    if n_pairs < 2:
        return TIER_VALUES_ONLY
    m = n_pairs if n_nonzero is None else n_nonzero
    return TIER_EXPLORATORY_P if _floor_fraction_pairs(m) <= limit else TIER_SIZE_ONLY


def tier(n_a, n_b=None, p_floor_max=None, *, n_nonzero=None):
    """One call for either design: tier(n_a, n_b) for two groups of n_a and n_b walks; tier(n_pairs) for n_pairs pairs (n_b left out), where n_nonzero
    (default: all of them) is the number of pairs whose two values differ. p_floor_max defaults to the module constant P_FLOOR_MAX read now.
    Returns TIER_VALUES_ONLY, TIER_SIZE_ONLY or TIER_EXPLORATORY_P (see the module text)."""
    if n_b is None:
        return tier_pairs(n_a, n_nonzero, p_floor_max)
    return tier_groups(n_a, n_b, p_floor_max)


def _as_fraction(p):
    return p if isinstance(p, Fraction) else Fraction(repr(float(p)))


def holm(ps, m=None):
    """Holm step-down adjusted p-values for a family of tests. `ps` is a list of p-values (floats or Fractions) with None for a test that has no
    p-value; a None stays None in the answer but still counts in the family size (it is ranked last, as p = 1) so that comparing many measures is paid for.
    `m` is the family size (default len(ps); pass a larger number when more measures were compared than are in the list). Adjusted p of the i-th smallest
    = max over the smaller ones of (m - rank) x p, at most 1: holm([0.01, 0.04, 0.03]) = [0.03, 0.06, 0.06]. Exact arithmetic; floats come back."""
    ps = list(ps)
    size = len(ps) if m is None else m
    if isinstance(size, bool) or not isinstance(size, int) or size < len(ps):
        raise StatsError("The family size must be a whole number, at least the number of tests.")
    present = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: _as_fraction(ps[i]))
    out = [None] * len(ps)
    running = Fraction(0)
    for rank, i in enumerate(present):
        running = max(running, (size - rank) * _as_fraction(ps[i]))
        out[i] = float(min(Fraction(1), running))
    return out


def holm_adjust(results):
    """A copy of a list of compare_groups / compare_pairs results (all the measures compared together) with "p_adjusted" filled in by Holm. A result
    without a p stays at None but counts in the family. p_adjusted >= p >= floor."""
    results = list(results)
    ps = [None if r.get("p_exact") is None else Fraction(r["p_exact"][0], r["p_exact"][1]) for r in results]
    adjusted = holm(ps)
    return [dict(r, p_adjusted=adj, p_adjusted_text=None if adj is None else format_p(adj)) for r, adj in zip(results, adjusted)]


# ---------------------------------------------------------------------------------------------------------------- one measure, one comparison

def _status_notes():
    """The sentence about the intervals, for as long as they are not cross-checked against R (read now, so a test can switch the flag)."""
    return [] if INTERVALS_CROSS_CHECKED else [INTERVALS_STATUS_SENTENCE]


def _tier_sentence(tier, design, n_text, floor, limit, feasible=True):
    f = format_p(floor)
    if tier == TIER_VALUES_ONLY:
        return VALUES_ONLY_GROUPS_NOTE if design == "groups" else VALUES_ONLY_PAIRS_NOTE
    if tier == TIER_SIZE_ONLY:
        if limit == 0:
            return (f"No p-value is shown: p-values are switched off. With {n_text} the smallest p-value this exact test could give is {f}. "
                    f"GazeWake shows how big the difference is and how uncertain it is.")
        return (f"With {n_text} the smallest p-value this exact test can give is {f}, which is above the limit of {format_p(float(limit))} that GazeWake uses "
                f"before it shows a p-value, so none is shown. GazeWake shows how big the difference is and how uncertain it is.")
    return (f"{P_LABEL}: exact permutation test with {n_text}; the smallest p-value possible here is {f}. Treat it as a rough guide only.")


def _split_groups(a, b):
    """(finite numbers of a, finite numbers of b, how many of a were left out, how many of b)."""
    a, b = list(a), list(b)
    xs = [f for f in map(_as_float, a) if f is not None]
    ys = [f for f in map(_as_float, b) if f is not None]
    return xs, ys, len(a) - len(xs), len(b) - len(ys)


def compare_groups(a, b, *, p_floor_max=None, conf=CONFIDENCE):
    """Everything for ONE measure compared between two groups of walks (a, b: one number per walk, None / NaN for a walk without a value).

    Returns a JSON-ready dictionary:
      "design": "groups", "unit": "walk", "n_a", "n_b" (walks used), "left_out_a", "left_out_b" (walks without a value),
      "a", "b": describe() of each group's numbers,
      "difference": {"label": "A minus B", "value", "se", "t", "df", "conf", "ci": [lo, hi] | None},
      "effect": {"kind": "hedges_g", "d", "j", "g", "d_ci", "g_ci"} (all None under values_only; see group_summary),
      "tier": one of TIERS, "floor" (smallest possible p, None under values_only), "p_floor_max",
      "p" (float | None: only under exploratory_p and when feasible), "p_exact" ([num, den] | None), "p_adjusted" (None; holm_adjust fills it), "p_label",
      "floor_text", "p_text", "p_adjusted_text" (the three written by format_p, None when the number is None: show THESE, so that p is never shown below the floor),
      "splits" (number of splits behind the p, or None), "flags" (machine keys: zero_spread, interval_not_computed, p_not_feasible),
      "notes" (plain sentences, most important first; the tier sentence is notes[0]).
    The permutation is only run when the tier is exploratory_p (so with P_FLOOR_MAX = 0 never). If the exact test is too large (EXACT_MAX_WORK) the
    tier becomes size_only with the flag p_not_feasible. StatsError: more than MAX_WALKS walks, or p_floor_max out of range."""
    limit = effective_p_floor_max(p_floor_max)
    xs, ys, out_a, out_b = _split_groups(a, b)
    n1, n2 = len(xs), len(ys)
    if n1 + n2 > MAX_WALKS:
        raise StatsError(f"GazeWake compares at most {MAX_WALKS} walks at a time.")
    tier = tier_groups(n1, n2, p_floor_max)
    out = {"design": "groups", "unit": "walk", "n_a": n1, "n_b": n2, "left_out_a": out_a, "left_out_b": out_b, "a": describe(xs), "b": describe(ys),
           "difference": {"label": "A minus B", "value": None, "se": None, "t": None, "df": None, "conf": None, "ci": None},
           "effect": {"kind": "hedges_g", "d": None, "j": None, "g": None, "d_ci": None, "g_ci": None},
           "tier": tier, "floor": None, "p_floor_max": float(limit), "p": None, "p_exact": None, "p_adjusted": None, "p_label": P_LABEL, "splits": None,
           "floor_text": None, "p_text": None, "p_adjusted_text": None,
           "flags": [], "notes": []}
    if tier == TIER_VALUES_ONLY:
        out["notes"].append(_tier_sentence(tier, "groups", "", 0, limit))
        return _scrub(out)
    floor = _floor_fraction_groups(n1, n2)
    out["floor"] = float(floor)
    out["floor_text"] = format_p(floor)
    s = group_summary(xs, ys, conf)
    out["difference"] = {"label": "A minus B", "value": s["mean_diff"], "se": s["se"], "t": s["t"], "df": s["df"], "conf": s["conf"], "ci": s["ci"]}
    out["effect"] = s["effect"]
    notes = []
    n_text = f"{n1} and {n2} walks"
    infeasible = False
    if tier == TIER_EXPLORATORY_P:
        try:
            test = permutation_test_groups(xs, ys)
        except StatsError:                                  # numbers that differ too much in size to be scaled to whole numbers
            test = {"feasible": False}
        if test["feasible"]:
            out.update(p=test["p"], p_exact=test["p_exact"], splits=test["splits"], p_text=format_p(test["p"]))
        else:
            tier = out["tier"] = TIER_SIZE_ONLY
            out["flags"].append("p_not_feasible")
            infeasible = True
    notes.insert(0, NOT_FEASIBLE_NOTE if infeasible else _tier_sentence(tier, "groups", n_text, floor, limit))
    if s["zero_spread"]:
        out["flags"].append("zero_spread")
        if _is_flat(xs) and _is_flat(ys):                    # (the other cause of zero_spread: a spread too small to square, see group_summary)
            notes += [ZERO_SPREAD_SENTENCE if _is_flat(xs + ys) else ZERO_SPREAD_GROUPS_SENTENCE, NO_INTERVAL_SPREAD_NOTE]
        else:
            notes.append(SPREAD_TOO_SMALL_NOTE)
    elif s["effect"]["d_ci"] is None:
        out["flags"].append("interval_not_computed")
        notes.append(INTERVAL_TOO_FAR_NOTE)
    notes += [GROUPS_MEANING_SENTENCE, VARIANCE_SENTENCE, G_CORRECTION_NOTE] + _status_notes()
    out["notes"] = notes
    return _scrub(out)


def compare_pairs(a, b, *, p_floor_max=None, conf=CONFIDENCE):
    """Everything for ONE measure compared between two conditions inside the same walks (a[i], b[i]: condition A and B of walk i; a pair with a missing
    number is left out). Same shape as compare_groups with "design": "paired", "n" (pairs used), "left_out" (pairs left out), "n_nonzero" (pairs whose
    two values differ), "a" / "b": describe() of each condition, "difference" = mean of A minus B, "effect" kind "hedges_g_z" (d_z). The floor and the tier
    use n_nonzero. StatsError: more than MAX_WALKS pairs, lists of different length, p_floor_max out of range."""
    limit = effective_p_floor_max(p_floor_max)
    la, lb = list(a), list(b)
    if len(la) != len(lb):
        raise StatsError("Both conditions need the same number of walks.")
    pairs = [(x, y) for x, y in ((_as_float(p), _as_float(q)) for p, q in zip(la, lb)) if x is not None and y is not None]
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    n = len(pairs)
    if n > MAX_WALKS:
        raise StatsError(f"GazeWake compares at most {MAX_WALKS} walks at a time.")
    try:
        ints, _ = _scaled_ints(xs + ys) if pairs else ([], 0)
        nonzero = sum(1 for i in range(n) if ints[i] != ints[n + i])
    except StatsError:                                      # cannot be scaled to whole numbers: count the differences as floats (the exact test is skipped later)
        nonzero = sum(1 for x, y in pairs if x != y)
    tier = tier_pairs(n, nonzero, p_floor_max)
    out = {"design": "paired", "unit": "walk", "n": n, "left_out": len(la) - n, "n_nonzero": nonzero, "a": describe(xs), "b": describe(ys),
           "difference": {"label": "A minus B", "value": None, "se": None, "t": None, "df": None, "conf": None, "ci": None},
           "effect": {"kind": "hedges_g_z", "d": None, "j": None, "g": None, "d_ci": None, "g_ci": None},
           "tier": tier, "floor": None, "p_floor_max": float(limit), "p": None, "p_exact": None, "p_adjusted": None, "p_label": P_LABEL, "splits": None,
           "floor_text": None, "p_text": None, "p_adjusted_text": None,
           "flags": [], "notes": []}
    if tier == TIER_VALUES_ONLY:
        out["notes"].append(_tier_sentence(tier, "paired", "", 0, limit))
        return _scrub(out)
    floor = _floor_fraction_pairs(nonzero)
    out["floor"] = float(floor)
    out["floor_text"] = format_p(floor)
    s = paired_summary(xs, ys, conf)
    out["difference"] = {"label": "A minus B", "value": s["mean_diff"], "se": s["se"], "t": s["t"], "df": s["df"], "conf": s["conf"], "ci": s["ci"]}
    out["effect"] = s["effect"]
    notes = []
    n_text = f"{nonzero} walks with a difference" if nonzero != n else f"{n} walks"
    infeasible = False
    if tier == TIER_EXPLORATORY_P:
        try:
            test = permutation_test_pairs(xs, ys)
        except StatsError:
            test = {"feasible": False}
        if test["feasible"]:
            out.update(p=test["p"], p_exact=test["p_exact"], splits=test["splits"], p_text=format_p(test["p"]))
        else:
            tier = out["tier"] = TIER_SIZE_ONLY
            out["flags"].append("p_not_feasible")
            infeasible = True
    notes.insert(0, NOT_FEASIBLE_NOTE if infeasible else _tier_sentence(tier, "paired", n_text, floor, limit))
    if nonzero != n:
        notes.append(TIES_NOTE)
    if s["zero_spread"]:
        out["flags"].append("zero_spread")
        diffs = [x - y for x, y in pairs]
        if _is_flat(diffs) or all(d == 0.0 for d in diffs):
            notes += [ZERO_SPREAD_PAIRS_SENTENCE, NO_INTERVAL_SPREAD_NOTE]
        else:                                                # a spread too small to square, see paired_summary
            notes.append(SPREAD_TOO_SMALL_NOTE)
    elif s["effect"]["d_ci"] is None:
        out["flags"].append("interval_not_computed")
        notes.append(INTERVAL_TOO_FAR_NOTE)
    if s["effect"]["g"] is None and not s["zero_spread"]:
        notes.append(NO_G_NOTE)
    notes += [PAIRS_MEANING_SENTENCE, G_CORRECTION_NOTE] + _status_notes()
    out["notes"] = notes
    return _scrub(out)
