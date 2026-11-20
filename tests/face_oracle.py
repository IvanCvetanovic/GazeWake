"""INDEPENDENT oracles, wording lint, source guard and small fakes for the Face add-on (gazewake/face.py and the modules that build on it). Used by tests/test_face.py and by the tests of
the other face modules (the store, the folder reader, the runner, the routes, the page). Standard library only; seeded randomness only; no sleeps, no clock.

PART 1 (oracles: imports nothing from gazewake). Every rule is written the long way round from the plain specification, with exact fractions instead of floats, so that a mistake in the module is
not repeated here: the blocks that the fingerprint reads (`plan`), the 200 ms steps of a list of lines (`oracle_bins`: found = 0 lines and lines of low confidence are left out, a step with no
usable line is a gap, the scale tolerance and the moving of a value to the end of its scale), the 3-decimal rounding with `decimal`, a generator of tables in the style of the action-unit
tables of OpenFace with every column of positions and directions filled with a CANARY number (`openface_csv`), seeded signals of several classes (`signal_rows`).
PART 2 (wording lint and source guard: layered on tests/contract.py, imports nothing from gazewake). `wording_problems(texts)` is contract.BANNED_WORDS plus the face rules below; every rule matches
WHOLE WORDS only, so `client`, `believe` and `families` pass and `emotion`, `identity`, `recognition`, `personality`, `attractive` and `truth` do not. The single exemption is the sentence that the
operator confirmation and the first caveat have to say (STATIC_CAVEATS). `raw_problems(source)` applies the rules to the RAW text of a source file (comments and identifiers too).
`source_problems(source, name)` is the guard for the face modules: it fails on any import of a module that is not in the standard library, of a network module, of an engine or a
picture library (cv2, mediapipe, dlib, numpy ...) and, except in the one runner file, of a module that starts programs (subprocess, ctypes), on any MENTION of the words socket, urllib, http.client,
ssl, ftplib or smtplib and of the word that the interface may never use for what the operator does (consent); `face_module_files(root)` finds every face module by its name (gazewake/face*.py and
gazewake/api_face*.py), so a module that is added later is guarded without being listed anywhere.
PART 3 (small fakes: they import gazewake.face lazily, inside the functions; each takes an optional `module` so that a test can run them against a mutated copy of the module).
"""
import ast
import csv
import io
import math
import random
import re
import sys
from decimal import ROUND_HALF_EVEN, Context, Decimal
from fractions import Fraction

import contract

# ---------------------------------------------------------------------------------------------------------------------------------
# PART 1: oracles
# ---------------------------------------------------------------------------------------------------------------------------------
SPEC = {
    "bin_ms": 200,
    "min_confidence": Fraction(1, 2),
    "tolerance": Fraction(2, 100),                  # 2 % of the width of the scale
    "decimals": 3,
    "max_bins": 200_000,
    "max_columns": 40,
    "max_invalid_lines": 100,
    "max_line_bytes": 8192,
    "block_bytes": 4096,
    "interior_blocks": 8,
    "reference": (3, 80),
    "idle_s_max": 600,
    "timeout_s_max": 43200,
    "message_chars": 200,
}
CANARY_NUMBER = "7777.5"                            # the number in every cell of a column of positions or directions: it must reach no result
CANARY_NAME = "canary_zzz_name"                      # a column name that no pattern knows: it must reach no result and no note
CANARY_GEO_NAME = "canary_landmark_name"             # a column name of positions: the same
NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def plan(size: int) -> list:
    """The (offset, length) blocks of the fingerprint of a file of `size` bytes: a file of at most ten blocks is read whole; a bigger one gets the first block, eight blocks at the exact fractions
    i/9 of the way to the last block's offset (rounded down), and the last block."""
    block, interior = SPEC["block_bytes"], SPEC["interior_blocks"]
    if size <= (interior + 2) * block:
        out, offset = [], 0
        while offset < size:
            out.append((offset, min(block, size - offset)))
            offset += block
        return out
    last = size - block
    offsets = [0] + [math.floor(Fraction(last) * Fraction(i, interior + 1)) for i in range(1, interior + 1)] + [last]
    return [(o, block) for o in offsets]


def exact(text):
    """The exact value of a cell that is a plain decimal number, or None (ASCII digits only; not 1_0, nan, inf or a number in other digits)."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    if len(t) > 64 or NUMBER_RE.fullmatch(t) is None:
        return None
    return Fraction(t)


def time_us(text, unit="s"):
    """The time of a cell in whole microseconds, exact (half to even), or None."""
    x = exact(text)
    if x is None or abs(x) > 10 ** 12:
        return None
    return round(x * (10 ** 6 if unit == "s" else 10 ** 3))


def quantize(x: Fraction) -> float:
    """`x` rounded half to even to 3 decimals, worked out with `decimal` on the exact fraction."""
    ctx = Context(prec=60)
    d = ctx.divide(Decimal(x.numerator), Decimal(x.denominator))
    return float(d.quantize(Decimal("0.001"), rounding=ROUND_HALF_EVEN, context=ctx))


def oracle_bins(lines, scales, *, bin_us=SPEC["bin_ms"] * 1000, min_conf=SPEC["min_confidence"], tol=SPEC["tolerance"]):
    """The steps of a list of lines, worked out with exact fractions. `lines`: (t_us, found, confidence, values) with found True/False/None, confidence a Fraction or None, one value per column
    (a Fraction or None); times in whole microseconds, not going back. `scales`: (lo, hi) per column. Returns (first_step, [(means, share)]) from the first to the last step, `means` a list with a
    Fraction or None per column and `share` a Fraction (usable lines of the step over all its lines) or None when the step has no line; (None, []) for no line. A step is half open:
    [k * bin_us, (k + 1) * bin_us)."""
    if not lines:
        return None, []
    by_step: dict = {}
    for t, found, conf, values in lines:
        by_step.setdefault(t // bin_us, []).append((found, conf, values))
    first, last = min(by_step), max(by_step)
    out = []
    for k in range(first, last + 1):
        rows = by_step.get(k, [])
        usable = []
        for found, conf, values in rows:
            c = None if conf is None or conf < -tol or conf > 1 + tol else min(max(conf, Fraction(0)), Fraction(1))
            if found is True and c is not None and c >= min_conf:
                usable.append(values)
        means = []
        for i, (lo, hi) in enumerate(scales):
            lo, hi = Fraction(lo), Fraction(hi)
            span = hi - lo
            kept = [min(max(v[i], lo), hi) for v in usable if v[i] is not None and lo - tol * span <= v[i] <= hi + tol * span]
            means.append(sum(kept, Fraction(0)) / len(kept) if kept else None)
        out.append((means, Fraction(len(usable), len(rows)) if rows else None))
    return first, out


def expected_series(first, bins, n_columns):
    """The expected arrays: ([the step index of every step], [[value or nan per step] per column], [share or nan per step]), the values rounded to 3 decimals."""
    nan = float("nan")
    steps = [first + i for i in range(len(bins))] if first is not None else []
    cols = [[nan if b[0][c] is None else quantize(b[0][c]) for b in bins] for c in range(n_columns)]
    share = [nan if b[1] is None else quantize(b[1]) for b in bins]
    return steps, cols, share


def same_numbers(actual, expected, *, tol=0.0) -> bool:
    """Two lists of floats are the same when every pair is equal (two NaN are equal) or, with `tol`, within tol."""
    if len(actual) != len(expected):
        return False
    for a, e in zip(actual, expected):
        if (a != a) != (e != e):
            return False
        if a == a and abs(a - e) > tol:
            return False
    return True


# the AU sets: what the wiki prose of the usual table says (kept for the test that a header with another set still reads) and a header that differs from it
WIKI_STRENGTH = (1, 2, 4, 5, 6, 7, 9, 10, 12, 14, 15, 17, 20, 23, 25, 26, 45)
WIKI_PRESENCE = (1, 2, 4, 5, 6, 7, 9, 10, 12, 14, 15, 17, 20, 23, 25, 26, 28, 45)
OTHER_STRENGTH = (1, 2, 4, 6, 12, 25, 26)
OTHER_PRESENCE = (1, 2, 4, 6, 12, 25, 26, 28, 43)


def openface_header(strength, presence, *, geometry=True, spaces=True, time_name="timestamp"):
    """The header cells of a table in the style of the usual action-unit tables: frame, face_id, timestamp, confidence, success, then (when `geometry`) columns of gaze, head pose, outline
    points and shape numbers, then AU<nn>_r and AU<nn>_c. With `spaces` every cell but the first starts with a space, as in the real tables."""
    cells = ["frame", "face_id", time_name, "confidence", "success"]
    if geometry:
        cells += ["gaze_0_x", "gaze_0_y", "gaze_0_z", "gaze_1_x", "gaze_1_y", "gaze_1_z", "gaze_angle_x", "gaze_angle_y"]
        cells += [f"eye_lmk_x_{i}" for i in range(4)] + [f"eye_lmk_y_{i}" for i in range(4)]
        cells += ["pose_Tx", "pose_Ty", "pose_Tz", "pose_Rx", "pose_Ry", "pose_Rz"]
        cells += [f"x_{i}" for i in range(6)] + [f"y_{i}" for i in range(6)] + [f"X_{i}" for i in range(3)] + [f"Y_{i}" for i in range(3)] + [f"Z_{i}" for i in range(3)]
        cells += ["p_scale", "p_rx", "p_ry", "p_rz", "p_tx", "p_ty"] + [f"p_{i}" for i in range(4)]
    cells += [f"AU{n:02d}_r" for n in strength] + [f"AU{n:02d}_c" for n in presence]
    return [cells[0]] + [(" " + c) if spaces else c for c in cells[1:]]


def openface_csv(rows, strength, presence, *, geometry=True, spaces=True, sep=",", eol="\r\n", bom=False, header=None, time_name="timestamp", extra=()):
    """The text of a table. `rows`: dicts with 't' (the time cell, text), 'found' (cell text), 'conf' (cell text), 'r' (a cell text per strength column), 'c' (a cell text per presence column)
    and optionally 'frame', 'face_id'. Every cell of a geometry column is CANARY_NUMBER. Written with the csv module (so a quote in a cell is escaped)."""
    head = header if header is not None else openface_header(strength, presence, geometry=geometry, spaces=spaces, time_name=time_name)
    n_geo = len(head) - 5 - len(strength) - len(presence) if header is None else 0
    head = list(head) + [" " + name for name in extra]
    out = io.StringIO(newline="")
    w = csv.writer(out, delimiter=sep, lineterminator=eol)
    w.writerow(head)
    for i, row in enumerate(rows):
        w.writerow([row.get("frame", str(i + 1)), row.get("face_id", "0"), row["t"], row["conf"], row["found"], *([CANARY_NUMBER] * n_geo), *row["r"], *row["c"], *([CANARY_NUMBER] * len(extra))])
    return (chr(0xFEFF) if bom else "") + out.getvalue()


def signal_rows(kind: str, seed: int, n: int = 60, *, n_r: int = 2, n_c: int = 1) -> list:
    """Lines (as `openface_csv` takes them) of a seeded class of signal, at 25 frames a second unless the class says otherwise (times with 3 decimals, never going back). Classes: constant,
    ramp, spikes, dropout (found = 0 for stretches), all_nan (every value blank), one_row, duplicates (the same time twice), gappy (stretches with no line), vfr (frame spacing that
    varies), low_conf (stretches of confidence below one half), late (starts at 8.1 s: the time 8.2 s is on an edge), garbage (cells that are not numbers, out of scale values, NaN and infinity words)."""
    rnd = random.Random(seed)
    if kind == "one_row":
        n = 1
    rows, t_ms = [], rnd.choice([0, 0, 40, 1000])
    if kind == "late":
        t_ms = 8080                                                    # 8.2 s is on the edge of a step although 8.2 * 1e6 is 8199999.999999999
    for i in range(n):
        if kind == "vfr":
            t_ms += rnd.choice([20, 33, 40, 66, 100, 5])
        elif kind == "gappy" and i % 17 == 16:
            t_ms += rnd.choice([400, 900, 2500])
        elif kind == "duplicates" and i % 5 == 4:
            pass
        else:
            t_ms += 40
        found, conf = "1", f"{rnd.choice([0.5, 0.7, 0.875, 1.0, 0.99]):.3f}"
        if kind == "dropout" and (i // 7) % 3 == 1:
            found = "0"
        if kind == "low_conf" and (i // 6) % 3 == 2:
            conf = f"{rnd.choice([0.1, 0.499, 0.0]):.3f}"
        r, c = [], []
        for j in range(n_r):
            if kind == "constant":
                r.append("2.5")
            elif kind == "ramp":
                r.append(f"{(i * 0.125 + j) % 5:.3f}")
            elif kind == "spikes":
                r.append("5" if rnd.random() < 0.1 else "0.25")
            elif kind == "all_nan":
                r.append("")
            elif kind == "garbage":
                r.append(rnd.choice(["abc", "1_0", "nan", "inf", "-inf", "9999", "-3", "5.09", "5.11", "-0.09", "-0.11", "1e400", " 2.5 ", "\u0663", "", "0x10", "1.5.2"]))
            else:
                r.append(f"{rnd.randrange(0, 41) * 0.125:.3f}")
        for j in range(n_c):
            if kind == "all_nan":
                c.append("")
            elif kind == "garbage":
                c.append(rnd.choice(["0", "1", "x", "1.04", "1.03", "-0.03", "-0.01", "nan", ""]))
            else:
                c.append(rnd.choice(["0", "1"]))
        rows.append({"t": f"{t_ms / 1000:.3f}", "found": found, "conf": conf, "r": r, "c": c})
    return rows


def lines_for_oracle(rows, scales_r, n_r):
    """The (t_us, found, confidence, values) of `rows` for oracle_bins: the same cells, read by the oracle's own rules (exact numbers only; a time that is not a number, negative or earlier than
    the line before is not a line)."""
    out, last = [], None
    for row in rows:
        t = time_us(row["t"], "s")
        if t is None or t < 0 or t >= SPEC["max_bins"] * SPEC["bin_ms"] * 1000 or (last is not None and t < last):
            continue
        last = t
        found = {"1": True, "0": False}.get(row["found"].strip())
        conf = exact(row["conf"])
        values = [exact(x) for x in row["r"]] + [exact(x) for x in row["c"]]
        out.append((t, found, conf, values))
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: wording lint and source guard
# ---------------------------------------------------------------------------------------------------------------------------------
# The ONE sentence that the confirmation text and the first caveat have to say although the shared lint bans the word 'feelings': the results are estimates of facial movement, not feelings.
STATIC_CAVEATS = ("The results are estimates of facial movement, not feelings.",)

FACE_RULES = (
    contract.BannedRule("identity", r"identity|identities|identif(?:y|ies|ied|ying|ication)|recogni[sz]\w+|recognition\w*|biometric\w*|look-?alikes?",
                        "The add-on does not say who a person is and does not recognise a face."),
    contract.BannedRule("personality", r"personality|personalities|introver\w+|extrover\w+|extravert\w*|neurotic\w*|charism\w+|trustworth\w+|honest\w*|sincer\w+|shy|dominan\w+|aggressi\w+|"
                        r"hostile|friendly|polite\w*|sarcas\w+|sentiment|valence|empath\w+|enthusias\w+", "The add-on says nothing about a person's character."),
    contract.BannedRule("appearance", r"attractive\w*|beaut\w+|handsome|ugly|good-looking", "The add-on says nothing about how a person looks to others."),
    contract.BannedRule("truth", r"truths?|untrue|untruth\w*|veracity", "Nothing in a face recording can show whether a person told the truth."),
    contract.BannedRule("demographic", r"genders?|males?|females?|ethnic\w*|racial|races?|nationalit(?:y|ies)|sex(?:es)?", "The add-on says nothing about the sex, origin or age of a person."),
    contract.BannedRule("state of mind", r"calm(?:ly|ness)?|relaxed|tense|tension|surpris\w+|confus\w+|disgust\w*|contempt|tired|pleasant\w*|unpleasant\w*",
                        "A number of facial movement is not a state of mind."),
    contract.BannedRule("consent", r"consent\w*", "GazeWake cannot check that anybody agreed to anything: the add-on speaks of the operator's confirmation, never of consent."),
)
RULES = contract.BANNED_WORDS + FACE_RULES

KNOWN_GOOD = ("client", "believe", "families", "applies", "relies on it", "reliable", "lies outside the recording", "seamstress", "demotion", "intensity", "tensor", "sexton",
              "identical", "racecourse", "traces", "gendarme", "malevolent", "Estimated strength (scale 0 to 5)", "AU12 lip corner puller (estimated strength)",
              "AU16 lower lip depressor", "The program estimated these numbers from video.", "face_au12_r_est [estimated strength (scale 0 to 5)]", "Gaps are not filled in.",
              "The recording may also contain other people's faces.", "shyness", "enjoy", "unidentical")
KNOWN_BAD = {
    "emotion": ("emotion", "Emotional state", "emotions"),
    "feeling": ("feelings", "how the person felt", "feel"),
    "mood": ("mood", "MoodScore"),
    "stress": ("stressed out", "stress_level", "HRVStress"),
    "anxiety": ("nervous", "anxious"),
    "affect": ("happy", "angry", "sad", "AngerScore", "fear of heights"),
    "arousal": ("arousal",),
    "deception": ("a lie detector", "lying", "truthful"),
    "clinical": ("depression", "diagnosis"),
    "identity": ("identity", "face recognition", "recognised", "Recognition rate", "identify the person", "identification of faces", "identities", "identified", "identifying", "recognize", "recognition", "recognitions",
                 "biometric", "biometrics", "lookalike", "look-alikes"),
    "personality": ("personality", "an introvert", "friendly", "friendly face", "sentiment", "sentiment score", "personalities", "introverted", "extrovert", "extravert", "extraverted", "neurotic", "charisma", "charismatic",
                    "trustworthy", "honest", "honesty", "sincere", "sincerity", "shy", "dominant", "dominance", "aggressive", "aggression", "hostile", "polite", "politeness", "sarcasm",
                    "sarcastic", "valence", "empathy", "empathic", "enthusiasm", "enthusiastic"),
    "appearance": ("attractive", "attractiveness", "beautiful", "beauty", "handsome", "ugly", "good-looking"),
    "truth": ("truth", "the truth of it", "truths", "untrue", "untruthful", "veracity"),
    "demographic": ("gender", "a male face", "female", "ethnic group", "ethnicity", "racial", "race", "nationality", "nationalities", "sex", "sexes", "males", "females", "genders", "races"),
    "state of mind": ("a calm face", "calmly", "calmness", "relaxed", "tense", "tension", "surprise", "surprised", "confusion", "confused", "disgust", "disgusted", "contempt", "tired",
                      "pleasant", "unpleasant"),
    "consent": ("consent", "with consent", "consented", "consenting", "Consent given"),
}


def alternatives(pattern: str) -> list:
    """The alternatives of a rule's pattern: the pieces between the `|` that are outside every bracket, group and escape."""
    parts, depth, in_class, escaped, start = [], 0, False, False, 0
    for i, ch in enumerate(pattern):
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append(pattern[start:i])
            start = i + 1
    parts.append(pattern[start:])
    return parts


class _Denylist:
    """The add-on's ONE list of words that must not appear (the rules above plus the shared ones), shaped like a compiled regular expression: `.search(text)` is a problem found (a text) or None."""

    @staticmethod
    def search(text):
        found = wording_problems(text, exempt=())
        return found[0] if found else None


BANNED = _Denylist()


def wording_problems(texts, *, where: str = "text", exempt=STATIC_CAVEATS) -> list:
    """Problems for the strings in `texts` (one string or many; a JSON-like value is flattened with contract.strings_of): a banned word anywhere (whole words only), with the sentences in
    `exempt` (default: STATIC_CAVEATS) cut out first."""
    flat = contract.strings_of(texts) if not isinstance(texts, str) else [texts]
    return contract.check_banned_words(flat, where=where, exempt=exempt, rules=RULES)


def hedge_problems(texts, *, where: str = "text", exempt=STATIC_CAVEATS) -> list:
    """Problems for sentences that interpret the data (a cause, a meaning) without a hedge word in the same sentence (contract.check_hedged)."""
    flat = contract.strings_of(texts) if not isinstance(texts, str) else [texts]
    return contract.check_hedged(flat, where=where, exempt=exempt)


def raw_problems(source: str, *, exempt=STATIC_CAVEATS) -> list:
    """The wording lint over the RAW text of a source file, line by line: comments, identifiers and strings alike (a name such as stress_level or a word in a comment counts)."""
    return wording_problems(source.splitlines(), where="line", exempt=exempt)


def name_problems(names, *, hedge: bool = True) -> list:
    """The rule for the NAMES of tracks, ids, header cells and file stems: they start with face_ and carry the hedge `_est` (it survives the importer: the header cell becomes the label)."""
    problems = []
    for name in names:
        low = name.lower()
        if not low.startswith("face_"):
            problems.append(f"{name!r}: the name must start with face_")
        if hedge and "_est" not in low:
            problems.append(f"{name!r}: the name of a number needs the hedge '_est'")
    return problems


# What the face modules must not mention or import. A MENTION of a word counts, in code, string, docstring or comment.
TEXT_TOKENS = (("socket", re.compile(r"(?<![A-Za-z0-9])sockets?(?![A-Za-z0-9])", re.I)), ("urllib", re.compile(r"urllib", re.I)), ("http.client", re.compile(r"http\s*\.\s*client", re.I)),
               ("ssl", re.compile(r"(?<![A-Za-z0-9])ssl(?![A-Za-z0-9])", re.I)), ("ftplib", re.compile(r"ftplib", re.I)), ("smtplib", re.compile(r"smtplib", re.I)),
               ("consent", re.compile(r"consent", re.I)))
RUNNER_FILE = "gazewake/face_engine.py"                      # the ONE file that may start a program (subprocess) and use ctypes (the Windows job object)
NETWORK_MODULES = frozenset({"socket", "ssl", "urllib", "http", "ftplib", "smtplib", "poplib", "imaplib", "nntplib", "telnetlib", "xmlrpc", "socketserver", "asyncio", "selectors",
                             "webbrowser", "smtpd", "wsgiref", "cgi", "requests", "httpx", "aiohttp", "urllib3"})
PROGRAM_MODULES = frozenset({"subprocess", "ctypes", "multiprocessing", "pty", "os.system"})
ENGINE_MODULES = frozenset({"openface", "feat", "pyfeat", "py_feat", "hsemotion", "emotiefflib", "deepface", "mediapipe", "dlib", "cv2", "numpy", "scipy", "pandas", "torch", "torchvision",
                            "tensorflow", "keras", "onnxruntime", "onnx", "PIL", "skimage", "sklearn", "face_recognition", "retinaface", "insightface"})
DYNAMIC_CALLS = ("__import__", "import_module", "exec", "eval", "compile")
STDLIB = frozenset(sys.stdlib_module_names)


def _forbidden(root: str, dotted: str, allow) -> str | None:
    """Why importing `dotted` is not allowed (or None)."""
    if root in ENGINE_MODULES:
        return "an engine or a picture library"
    if root in NETWORK_MODULES or dotted == "http.client":
        return "a network module"
    if root in PROGRAM_MODULES and root not in allow:
        return "a module that starts programs"
    if root not in STDLIB and root != "gazewake":
        return "a module that is not part of the standard library"
    return None


def source_problems(source: str, name: str = "module", *, allow=()) -> list:
    """What is wrong with the SOURCE of a face module: every mention of a word of TEXT_TOKENS (found in the raw text, so comments and docstrings count), every import of a network module, of an
    engine or picture library or of anything outside the standard library and gazewake itself (also `from . import x`, `import cv2 as c`, an import inside a function), every import of
    subprocess or ctypes unless named in `allow` (only the runner file may), every import_module / __import__ of a forbidden module (a module named in plain text is judged like an import; a name
    that is computed cannot be judged and is a problem), and every run of code built at run time (exec, eval, compile). Returns [] for a clean file."""
    problems, seen = [], set()

    def add(line, what):
        if (line, what) not in seen:
            seen.add((line, what))
            problems.append(f"{name}:{line}: {what}")

    for number, text in enumerate(source.splitlines(), 1):
        for token, rx in TEXT_TOKENS:
            if rx.search(text):
                add(number, f"mentions {token}")
        if "subprocess" not in allow and re.search(r"(?<![A-Za-z0-9])subprocess(?![A-Za-z0-9])", text, re.I):
            add(number, "mentions subprocess")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return problems + [f"{name}: cannot be read as Python ({type(e).__name__})"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                why = _forbidden(alias.name.split(".")[0], alias.name, allow)
                if why:
                    add(node.lineno, f"imports {alias.name} ({why})")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 0:                                           # a relative import is a module of the program itself
                why = _forbidden(module.split(".")[0], module, allow)
                if why:
                    add(node.lineno, f"imports from {module} ({why})")
        elif isinstance(node, ast.Call):
            func = node.func                                              # `re.compile(...)` and `x.eval(...)` are other objects' methods: only the builtins and import_module count
            called = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) and func.attr == "import_module" else "")
            if called in ("__import__", "import_module"):
                arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), None)
                if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                    add(node.lineno, f"calls {called} with a name that is computed (it cannot be judged)")
                else:
                    why = _forbidden(arg.value.split(".")[0], arg.value, allow)
                    if why:
                        add(node.lineno, f"imports {arg.value} ({why})")
            elif called in DYNAMIC_CALLS:
                add(node.lineno, f"calls {called} (a piece of code that is built at run time cannot be judged)")
    return problems


def face_module_files(root) -> list:
    """The files of the add-on below `root` (the repository), as paths with /: every gazewake/face*.py and gazewake/api_face*.py. A module added later is found by its name."""
    base = root / "gazewake"
    return sorted(p.relative_to(root).as_posix() for pattern in ("face*.py", "api_face*.py") for p in base.glob(pattern))


def tree_problems(root) -> dict:
    """{file: problems} for every face module below `root` that has a problem; subprocess and ctypes are allowed in RUNNER_FILE only."""
    out = {}
    for rel in face_module_files(root):
        allow = ("subprocess", "ctypes") if rel == RUNNER_FILE else ()
        found = source_problems((root / rel).read_text(encoding="utf-8"), rel, allow=allow)
        if found:
            out[rel] = found
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 3: small fakes (tests only)
# ---------------------------------------------------------------------------------------------------------------------------------
KEY = "CANARY-KEY-0001"                                      # a recording key as the gate takes it
START_NS = 1_700_000_000_000_000_000                         # synthetic-ok: a made-up start of a recording


def _face(module=None):
    if module is not None:
        return module
    from gazewake import face
    return face


def fp(module=None, n=1, size=1000, mtime=5):
    """A Fingerprint with a made-up digest (64 hex characters made from n)."""
    return _face(module).Fingerprint(size, mtime, "%064x" % n)


def stamp(module=None, n=1, exe_size=500, exe_mtime=7, licence_class="permissive", files=None):
    return _face(module).EngineStamp("%064x" % (n + 10 ** 6), exe_size, exe_mtime, licence_class, "%064x" % (n + 2 * 10 ** 6) if files is None else files)


def binding(module=None, key=KEY, n=1, size=1000, mtime=5, engine=None):
    M = _face(module)
    return M.Binding(key, fp(M, n, size, mtime), engine)


def confirmed(module=None, gate=None, b=None, reference="Form 12", given_utc="2026-11-17T10:00:00Z", licence_checked=False):
    """(gate, binding, record): a confirmation as the operator gives it."""
    M = _face(module)
    gate = gate or M.Gate()
    b = b or binding(M)
    record = gate.confirm(b, M.CONFIRMATION_VERSION, reference, given_utc, licence_checked=licence_checked)
    return gate, b, record


def live_permit(module=None, gate=None, b=None, **kw):
    """(gate, permit, binding, record): a confirmation, an authorisation and a start, with nothing replaced in between."""
    M = _face(module)
    gate, b, record = confirmed(M, gate=gate, b=b, **kw)
    permit = gate.authorize(b.key, record, b)
    gate.start(permit, b)
    return gate, permit, b, record


class CountingLines:
    """An iterable of lines that counts how many were asked for (a reader that must not read before the gate says so leaves `.asked` at 0)."""

    def __init__(self, lines):
        self._lines = list(lines)
        self.asked = 0
        self.iterated = 0

    def __iter__(self):
        self.iterated += 1
        return self._gen()

    def _gen(self):
        for line in self._lines:
            self.asked += 1
            yield line


class FakeHandle:
    """A file object over bytes that records every read (offset, length) and the seeks."""

    def __init__(self, data: bytes, mtime_ns: int = 5):
        self.data, self.mtime_ns, self.reads, self.pos = data, mtime_ns, [], 0

    def seek(self, offset):
        self.pos = offset

    def read(self, length):
        self.reads.append((self.pos, length))
        return self.data[self.pos:self.pos + length]

    def fileno(self):
        return 3
