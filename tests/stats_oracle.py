"""An INDEPENDENT oracle for tests/test_stats.py: slow, plain ways to get the same numbers as gazewake/stats.py, written from the definitions and sharing no code
with it (it imports nothing from gazewake). The test compares the program with these; where a hand-computed number exists, the test uses that instead.

    quantile7(xs, p)                                      the R type 7 / Excel QUARTILE.INC quantile, in exact fractions
    t_pdf, t_cdf(t, df)                                   the central t distribution by numerical integration of its density (no beta function)
    nct_cdf(t, df, delta)                                 the noncentral t distribution by a DIFFERENT formula than the program: integrated over the normal part,
                                                          with the chi tail from its own regularised incomplete gamma function
    perm_groups(a, b), perm_pairs(a, b)                   exact permutation tails by listing EVERY split (itertools), in exact fractions
    dp_group_tails(ints, k, obs), dp_sign_tails(ints, obs)  the same tails by counting subset sums with a table (for whole numbers; reaches 40 walks)
    holm(ps, m)                                           Holm adjustment straight from the definition, in exact fractions
    nct_monte_carlo(t, df, delta, n, seed)                share of simulated noncentral t values at or below t, with its standard error

Numbers are read like the program reads them (a float is taken as the shortest decimal that gives the same float, `Fraction(repr(x))`): that is the stated
rule of the exact test, not shared code.
"""
import itertools
import math
import random
from fractions import Fraction


def frac(x):
    """The decimal a person sees for a float, as an exact fraction (0.1 -> 1/10)."""
    return Fraction(repr(float(x)))


# ------------------------------------------------------------------------------------------------------------------------ quantiles

def quantile7(xs, p):
    """Quantile p (a Fraction or float) of a list: sort, position h = (n - 1) p, interpolate linearly between the two neighbours. Exact fractions."""
    v = sorted(frac(x) for x in xs)
    p = frac(p)
    h = (len(v) - 1) * p
    lo = h.numerator // h.denominator
    if lo + 1 >= len(v):
        return v[-1]
    return v[lo] + (h - lo) * (v[lo + 1] - v[lo])


# ------------------------------------------------------------------------------------------------------------------------ numerical integration

def _legendre_nodes(n):
    """Nodes and weights of n-point Gauss-Legendre on [-1, 1] (Newton iteration on the Legendre polynomial)."""
    nodes, weights = [], []
    for i in range(1, n + 1):
        x = math.cos(math.pi * (i - 0.25) / (n + 0.5))
        for _ in range(100):
            p0, p1 = 1.0, x
            for k in range(2, n + 1):
                p0, p1 = p1, ((2 * k - 1) * x * p1 - (k - 1) * p0) / k
            dp = n * (x * p1 - p0) / (x * x - 1.0)
            dx = p1 / dp
            x -= dx
            if abs(dx) < 1e-15:
                break
        p0, p1 = 1.0, x
        for k in range(2, n + 1):
            p0, p1 = p1, ((2 * k - 1) * x * p1 - (k - 1) * p0) / k
        dp = n * (x * p1 - p0) / (x * x - 1.0)
        nodes.append(x)
        weights.append(2.0 / ((1.0 - x * x) * dp * dp))
    return nodes, weights


_GL = _legendre_nodes(20)


def integrate(f, a, b, panels):
    """Composite 20-point Gauss-Legendre of f over [a, b] with equal panels."""
    xs, ws = _GL
    total = 0.0
    width = (b - a) / panels
    for k in range(panels):
        lo = a + k * width
        mid, half = lo + 0.5 * width, 0.5 * width
        total += half * sum(w * f(mid + half * x) for x, w in zip(xs, ws))
    return total


# ------------------------------------------------------------------------------------------------------------------------ central t

def t_pdf(t, df):
    c = math.exp(math.lgamma((df + 1) / 2.0) - math.lgamma(df / 2.0)) / math.sqrt(df * math.pi)
    return c * (1.0 + t * t / df) ** (-(df + 1) / 2.0)


def t_cdf(t, df):
    """P(T <= t): 0.5 plus the integral of the density from 0 to t (negative t by symmetry of the density)."""
    if t == 0:
        return 0.5
    panels = 60 + int(abs(t) * 4)
    area = integrate(lambda x: t_pdf(x, df), 0.0, abs(t), panels)
    return 0.5 + area if t > 0 else 0.5 - area


def t_cdf_df1(t):
    return 0.5 + math.atan(t) / math.pi


def t_cdf_df2(t):
    return 0.5 + t / (2.0 * math.sqrt(2.0 + t * t))


# ------------------------------------------------------------------------------------------------------------------------ noncentral t

def _gamma_q(a, x):
    """Regularised upper incomplete gamma function Q(a, x) (series for x < a + 1, continued fraction otherwise)."""
    if x <= 0:
        return 1.0
    ln_front = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1.0:
        term = total = 1.0 / a
        n = a
        for _ in range(100000):
            n += 1.0
            term *= x / n
            total += term
            if abs(term) < abs(total) * 1e-16:
                break
        return max(0.0, 1.0 - total * math.exp(ln_front))
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 100000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-16:
            break
    return min(1.0, math.exp(ln_front) * h)


def _phi_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def nct_cdf(t, df, delta):
    """P(T <= t) for T = (Z + delta) / sqrt(chi2_df / df). Another route than the program: with X = Z + delta (normal, mean delta, spread 1) and t > 0,
    T <= t means X <= 0, or X > 0 and chi_df >= sqrt(df) X / t. So F = Phi(-delta) + integral over x > 0 of the normal density at (x - delta) times the chi
    tail Q(df/2, df x^2 / (2 t^2)). A negative t uses F(t; df, delta) = 1 - F(-t; df, -delta). Valid for moderate df (the gamma function is evaluated by series)."""
    if t == 0:
        return _phi_cdf(-delta)
    if t < 0:
        return 1.0 - nct_cdf(-t, df, -delta)
    top = max(delta, 0.0) + 10.0
    width = 0.5 * t / math.sqrt(df)                        # the chi tail drops over about this much of x
    panels = max(40, min(3000, int(math.ceil(top / width))))
    norm = 1.0 / math.sqrt(2.0 * math.pi)

    def f(x):
        return norm * math.exp(-0.5 * (x - delta) ** 2) * _gamma_q(df / 2.0, df * x * x / (2.0 * t * t))

    return _phi_cdf(-delta) + integrate(f, 0.0, top, panels)


def nct_monte_carlo(t, df, delta, n, seed):
    """(share of n simulated noncentral t values that are <= t, its standard error)."""
    rng = random.Random(seed)
    hits = 0
    for _ in range(n):
        z = rng.gauss(delta, 1.0)
        chi2 = rng.gammavariate(df / 2.0, 2.0)
        if z <= t * math.sqrt(chi2 / df):
            hits += 1
    p = hits / n
    return p, math.sqrt(max(p * (1 - p), 1e-12) / n)


# ------------------------------------------------------------------------------------------------------------------------ exact permutation tails by listing every split

def perm_groups(a, b):
    """(tail_ge, tail_le, splits, p) for two groups: the statistic is mean(A) - mean(B) in exact fractions for EVERY choice of n_a of the n_a + n_b values
    for A; tail_ge counts the choices with a statistic at least the observed one, tail_le at most; p = min(1, 2 min(tail_ge, tail_le) / splits)."""
    vals = [frac(x) for x in list(a) + list(b)]
    n, n1 = len(vals), len(a)
    n2 = n - n1
    total_sum = sum(vals)

    def stat(idx):
        s = sum(vals[i] for i in idx)
        return s / n1 - (total_sum - s) / n2

    obs = stat(range(n1))
    ge = le = splits = 0
    for idx in itertools.combinations(range(n), n1):
        d = stat(idx)
        splits += 1
        ge += d >= obs
        le += d <= obs
    return ge, le, splits, min(Fraction(1), Fraction(2 * min(ge, le), splits))


def perm_pairs(a, b):
    """(tail_ge, tail_le, splits, p, n_nonzero) for pairs: every sign pattern of the differences that are not exactly 0; the statistic is their signed sum."""
    diffs = [d for d in (frac(x) - frac(y) for x, y in zip(a, b)) if d != 0]
    obs = sum(diffs)
    ge = le = splits = 0
    for signs in itertools.product((1, -1), repeat=len(diffs)):
        s = sum(g * d for g, d in zip(signs, diffs))
        splits += 1
        ge += s >= obs
        le += s <= obs
    return ge, le, splits, min(Fraction(1), Fraction(2 * min(ge, le), splits)), len(diffs)


# ------------------------------------------------------------------------------------------------------------------------ the same tails by counting subset sums (whole numbers)

def dp_group_tails(ints, k, obs):
    """(subsets of size k with sum >= obs, with sum <= obs, all subsets of size k) for a list of whole numbers: a table of (how many chosen, sum) -> count."""
    table = {(0, 0): 1}
    for x in ints:
        nxt = dict(table)
        for (j, s), c in table.items():
            if j < k:
                nxt[(j + 1, s + x)] = nxt.get((j + 1, s + x), 0) + c
        table = nxt
    ge = sum(c for (j, s), c in table.items() if j == k and s >= obs)
    le = sum(c for (j, s), c in table.items() if j == k and s <= obs)
    return ge, le, sum(c for (j, s), c in table.items() if j == k)


def dp_sign_tails(ints, obs):
    """(subsets with sum >= obs, with sum <= obs, all subsets) for a list of whole numbers (the 'positive set' of a sign pattern)."""
    table = {0: 1}
    for x in ints:
        nxt = dict(table)
        for s, c in table.items():
            nxt[s + x] = nxt.get(s + x, 0) + c
        table = nxt
    return (sum(c for s, c in table.items() if s >= obs), sum(c for s, c in table.items() if s <= obs), sum(table.values()))


# ------------------------------------------------------------------------------------------------------------------------ Holm

def holm(ps, m=None):
    """Holm step-down: sort ascending; the i-th smallest (i from 1) is multiplied by (m - i + 1); each adjusted value is the largest so far; at most 1.
    A None is a test without a p-value: it stays None, counts in m and comes last. Exact fractions in, floats out."""
    m = len(ps) if m is None else m
    order = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: frac(ps[i]))
    out = [None] * len(ps)
    best = Fraction(0)
    for rank, i in enumerate(order, start=1):
        best = max(best, (m - rank + 1) * frac(ps[i]))
        out[i] = float(min(Fraction(1), best))
    return out
