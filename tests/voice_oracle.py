"""INDEPENDENT oracles, wording lint, source guard and FAKE ENGINES for the Voice add-on (gazewake/voice.py and the modules that build on it). Used by tests/test_voice.py and
by the tests of the other voice modules (the reader, the baseline engine, the routes, the page). Standard library only; seeded randomness only; no sleeps, no clock.

PART 1 (oracles: imports nothing from gazewake). Every rule is written the long way round from the plain specification (docs and phase text), so that a mistake in the module is
not repeated here: the numbers of the specification as plain numbers (SPEC); the blocks that the fingerprint reads, worked out with exact fractions; a tone generator, a buzz
generator and seeded noise; the level of a signal in dBFS (by closed form for a sine and by plain summation); a brute-force pitch finder; the expected text of the signals file
(decimals through `decimal`, not through round) and its checker; the scripted numbers of FakeEngine.
PART 2 (wording lint and source guard: layered on tests/contract.py, imports nothing from gazewake). `wording_problems(texts, exempt=())` is contract.BANNED_WORDS (emotion, feeling,
mood, stress, anxiety, affect, arousal, deception, clinical) plus the voice rules below; every rule matches WHOLE WORDS only, so `client`, `loudspeaker`, `confidential` and `families`
pass and `transcript`, `speaker identity`, `emotion` and `calm` do not. The single exemption of the add-on is the sentence the operator confirmation has to say
(STATIC_CAVEATS). `name_problems(names)` is the rule for track names, ids, headers and file stems: no 'voice' and no 'activity' in them, and the hedge `_est` in every number's name.
`source_problems(source, name)` is the guard for the voice modules: it fails on any MENTION (in code, in a string, in a docstring or in a comment) of the scene video, of the zip reader,
of a network or a helper program; `voice_module_files(root)` finds every module of the add-on by its name (gazewake/voice*.py and gazewake/api_voice*.py), so a module that is added later is
guarded without being listed anywhere.
PART 3 (fakes: they import gazewake.voice lazily, inside the functions; each takes an optional `module` so that a test can run them against a mutated copy of the module). FakeAudio,
FakeEngine, `failing_engine(kind)` with FAILURE_CODES (the code that each failing engine must be refused with), BlockingEngine. These are for tests only: nothing of the shipped program
imports this file.
"""
import ast
import csv
import io
import math
import random
import re
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction

import contract

# ---------------------------------------------------------------------------------------------------------------------------------
# PART 1: oracles
# ---------------------------------------------------------------------------------------------------------------------------------
SPEC = {
    "max_audio_s": 5.5 * 60 * 60,            # 5.5 hours
    "max_audio_s_number": 19800,
    "max_frames": 200_000,
    "hop_ms": (100, 1000, 200),               # shortest, longest, default
    "rate_hz": (8000, 192_000),
    "max_channels": 8,
    "max_rate_times_channels": 192_000,
    "block_bytes": 4096,
    "interior_blocks": 8,
    "max_offset_s": 86_400,
    "level_dbfs": (-120.0, 0.0),
    "above_background": (0.0, 1.0),
    "pitch_hz": (50.0, 1000.0),
}
ORACLE_HEADER = "timestamp_ns,sound_level_est [dBFS],sound_above_background_est [0-1],pitch_est [Hz]"
ORACLE_IDS = ("sound_level_est", "sound_above_background_est", "pitch_est")
ORACLE_DECIMALS = (2, 3, 1)


def plan(size: int) -> list:
    """The (offset, length) blocks of the fingerprint of a file of `size` bytes: a file of at most ten blocks is read whole; a bigger one gets the first block, eight blocks at
    the exact fractions i/9 of the way to the last block's offset (rounded down), and the last block."""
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


def frames_needed(duration_s: Fraction, hop_ms: int) -> int:
    """Frames of hop_ms milliseconds over `duration_s` (an exact Fraction of seconds): the last one may be partial; at least one."""
    return max(1, math.ceil(Fraction(duration_s) * 1000 / hop_ms))


def sine(freq_hz: float, amp: float, seconds: float, rate: int, phase: float = 0.0) -> list:
    """`seconds` of a sine of amplitude `amp` (full scale = 1.0) as floats."""
    n = int(round(seconds * rate))
    return [amp * math.sin(2.0 * math.pi * freq_hz * i / rate + phase) for i in range(n)]


def buzz(f0_hz: float, amp: float, seconds: float, rate: int, harmonics: int = 8) -> list:
    """A buzz: the first `harmonics` harmonics of f0 with amplitudes 1/h, scaled so that the largest sample is exactly `amp` (a pulse train of known pitch, not a voice)."""
    n = int(round(seconds * rate))
    raw = [sum(math.sin(2.0 * math.pi * f0_hz * h * i / rate) / h for h in range(1, harmonics + 1) if f0_hz * h < rate / 2) for i in range(n)]
    peak = max((abs(x) for x in raw), default=0.0) or 1.0
    return [amp * x / peak for x in raw]


def noise(seed: int, n: int, amp: float) -> list:
    """`n` samples of seeded white noise with values in [-amp, amp)."""
    rng = random.Random(seed)
    return [amp * (2.0 * rng.random() - 1.0) for _ in range(n)]


def rms(samples) -> float:
    return math.sqrt(sum(x * x for x in samples) / len(samples))


def dbfs(samples, full_scale: float = 1.0, floor: float = -120.0) -> float:
    """The level of `samples` in dB below `full_scale`: 20 log10 of the root-mean-square, never below `floor`."""
    value = rms(samples) / full_scale
    return floor if value <= 0 else max(floor, 20.0 * math.log10(value))


def sine_dbfs(amp: float, full_scale: float = 1.0) -> float:
    """The closed form for a sine of amplitude `amp`: its root-mean-square is amp / sqrt(2)."""
    return 20.0 * math.log10(amp / math.sqrt(2.0) / full_scale)


def pitch_bruteforce(samples, rate: int, fmin: float, fmax: float):
    """(frequency, strength) of the normalised autocorrelation of `samples` over every whole lag from rate/fmax to rate/fmin: `strength` is the highest value, the frequency is that of the
    SMALLEST lag whose value is within 0.01 of it (a tone also correlates with itself one and two periods later: the first peak is the pitch), or (None, 0.0) for a silent window. Plain
    loops, no interpolation: the answer is a whole lag, so it is off by up to half a lag (a few percent at high pitch and low rate)."""
    n = len(samples)
    lo, hi = max(1, int(math.floor(rate / fmax))), min(n - 1, int(math.ceil(rate / fmin)))
    if sum(x * x for x in samples) <= 0:
        return None, 0.0
    values = {}
    for lag in range(lo, hi + 1):
        num = sum(samples[i] * samples[i + lag] for i in range(n - lag))
        den = math.sqrt(sum(x * x for x in samples[:n - lag]) * sum(x * x for x in samples[lag:]))
        values[lag] = num / den if den > 0 else 0.0
    best = max(values.values())
    lag = min(k for k, v in values.items() if v >= best - 0.01)
    return rate / lag, best


def scripted_values(n: int) -> tuple:
    """The numbers of FakeEngine, by plain arithmetic: level i is -90 + (i mod 91) dBFS, above-the-background i is (i mod 11) / 10, pitch i is missing when i is a multiple of 5 and
    100 + 10 (i mod 7) Hz otherwise."""
    level = [-90.0 + (i % 91) for i in range(n)]
    above = [(i % 11) / 10 for i in range(n)]
    pitch = [None if i % 5 == 0 else 100.0 + 10.0 * (i % 7) for i in range(n)]
    return level, above, pitch


def quantised(x, decimals: int) -> Decimal:
    """`x` rounded half-even to `decimals` places by exact decimal arithmetic on its binary value (the oracle for the text of a number)."""
    return Decimal(x).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_EVEN)


def csv_problems(text: str, *, columns, first_ns: int, hop_ms: int, decimals=ORACLE_DECIMALS) -> list:
    """What is wrong with the text of the signals file, judged with the csv module and exact decimals: the header, CRLF line ends and a final line end, one row per frame, the times
    first_ns + i * hop_ms * 1,000,000 as whole numbers, and every cell empty (None) or the number rounded to its decimals, in plain notation (no exponent, no nan or inf)."""
    problems = []
    if not text.endswith("\r\n") or "\n" in text.replace("\r\n", ""):
        problems.append("lines must end with CR LF, also the last one")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows or ",".join(rows[0]) != ORACLE_HEADER:
        return problems + ["the header row is not the one of the specification"]
    body = rows[1:]
    n = len(columns[0])
    if len(body) != n:
        return problems + [f"{len(body)} rows, expected {n}"]
    for i, row in enumerate(body):
        if len(row) != 4:
            problems.append(f"row {i}: {len(row)} cells")
            continue
        if not re.fullmatch(r"[0-9]+", row[0]) or int(row[0]) != first_ns + i * hop_ms * 1_000_000:
            problems.append(f"row {i}: time {row[0]!r}")
        for j, (cell, values, d) in enumerate(zip(row[1:], columns, decimals)):
            want = values[i]
            if want is None:
                if cell != "":
                    problems.append(f"row {i} column {j}: expected an empty cell, got {cell!r}")
            elif not re.fullmatch(r"-?[0-9]+\.[0-9]+", cell) or Decimal(cell) != quantised(want, d):
                problems.append(f"row {i} column {j}: {cell!r}, expected {quantised(want, d)}")
        if len(problems) > 10:
            break
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 2: wording lint and source guard
# ---------------------------------------------------------------------------------------------------------------------------------
# The ONE sentence that the add-on's operator confirmation must say although the shared lint bans the word 'feelings': the results are estimates, not feelings.
STATIC_CAVEATS = ("The results are estimates, not feelings.",)

VOICE_RULES = (
    contract.BannedRule("transcript", r"transcripts?|transcrib(?:e|es|ed|ing)|transcription|dictation|dictate[sd]?|speech[ -]to[ -]text|subtitles?|lyrics",
                        "The add-on returns numbers only: nothing in it writes down what is said."),
    contract.BannedRule("speaker identity", r"speakers?|speaking|spoken|talkers?|diari[sz]\w*|voice[ -]?prints?|identity|identities|identif(?:y|ies|ied|ying|ication)|"
                        r"who(?:\s+is|'s)\s+(?:speaking|talking)", "The add-on does not say who is speaking or who a voice belongs to."),
    contract.BannedRule("language", r"languages?|dialects?|accents?|nationalit(?:y|ies)|ethnic\w*|genders?|males?|females?",
                        "The add-on says nothing about the language, origin or sex of a person."),
    contract.BannedRule("personality", r"personality|personalities|introver\w+|extrover\w+|extravert\w*|neurotic\w*|charism\w+|trustworth\w+|honest\w*|sincer\w+|shy|confident|"
                        r"dominan\w+|aggressi\w+|hostile|friendly|polite\w*|sarcas\w+|sentiment|valence|empath\w+|enthusias\w+",
                        "The add-on says nothing about a person's character."),
    contract.BannedRule("calm", r"calm(?:ly|ness)?|relaxed|tense|tension|surpris\w+|confus\w+|disgust\w*|contempt",
                        "A sound level or a pitch is not a state of mind."),
    contract.BannedRule("consent", r"consent\w*", "GazeWake cannot check that anybody agreed to anything: the add-on speaks of the operator's confirmation, never of consent."),
)
RULES = contract.BANNED_WORDS + VOICE_RULES

KNOWN_GOOD = ("client", "loudspeaker", "loudspeakers", "confidential", "families", "applies", "believe", "relies on it", "reliable", "lies outside the recording", "seamstress",
              "accentuate", "accented", "dictatorship", "speakerphone", "shyness", "malevolent", "shared", "sharing", "tensor", "valenced", "lyricist", "polices", "consensus",
              "Sound level (estimate)", "It does not write down what is said and it does not tell people apart.", "The file is not the one that was confirmed.",
              "sound_above_background_est [0-1]", "timestamp_ns", "pitch_est [Hz]", "The recording may also contain other people's voices.")
KNOWN_BAD = {"transcript": ("transcript", "Transcript of the walk", "it was transcribed", "speech to text", "speech-to-text output",
                            "transcripts", "transcribe", "transcribes", "transcribing", "transcription", "dictation", "dictate", "dictates", "dictated", "subtitle", "subtitles", "lyrics"),
             "speaker identity": ("speaker identity", "the speaker", "Speakers 1 and 2", "speaker_id", "SpeakerLabel", "who is speaking", "voiceprint", "voice print", "diarisation",
                                  "identify the person", "an identity", "identification of voices",
                                  "identity", "speakers", "speaking", "spoken", "talker", "talkers", "diarization", "voice-prints", "identities", "identifies", "identified", "identifying", "who's talking"),
             "language": ("the language of the voice", "a male voice", "female",
                          "languages", "dialect", "dialects", "accent", "accents", "nationality", "nationalities", "ethnic", "ethnicity", "gender", "genders", "males", "females"),
             "personality": ("personality of the person", "an introvert", "a confident voice", "friendly tone", "sentiment score",
                             "personality", "confident", "friendly", "sentiment", "personalities", "introverted", "extrovert", "extravert", "extraverted", "neurotic", "neurotically", "charisma", "charismatic", "trustworthy", "honest", "honesty",
                             "sincere", "sincerity", "shy", "dominant", "dominance", "aggressive", "aggression", "hostile", "polite", "politeness", "sarcasm", "sarcastic", "valence", "empathy", "empathic",
                             "enthusiasm", "enthusiastic"),
             "calm": ("a calm voice", "tension in the sound", "relaxed",
                      "calmly", "calmness", "tension", "tense", "surprise", "surprised", "confusion", "confused", "disgust", "disgusted", "contempt"),
             "consent": ("consent", "with consent", "consented", "consenting", "Consent given"),
             "emotion": ("emotion", "Emotional state", "emotions"),
             "feeling": ("feelings", "how the person felt", "feel"),
             "mood": ("mood", "MoodScore"),
             "stress": ("stressed out", "stress_level", "HRVStress"),
             "anxiety": ("nervous", "anxious"),
             "arousal": ("arousal",),
             "deception": ("a lie detector", "lying", "truthful")}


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
    """Problems for the strings in `texts` (one string or many; a JSON-like value is flattened with contract.strings_of): a banned word anywhere (whole words only), with the
    sentences in `exempt` (default: STATIC_CAVEATS) cut out first."""
    flat = contract.strings_of(texts) if not isinstance(texts, str) else [texts]
    return contract.check_banned_words(flat, where=where, exempt=exempt, rules=RULES)


def hedge_problems(texts, *, where: str = "text", exempt=STATIC_CAVEATS) -> list:
    """Problems for sentences that interpret the data (a cause, a meaning) without a hedge word in the same sentence (contract.check_hedged)."""
    flat = contract.strings_of(texts) if not isinstance(texts, str) else [texts]
    return contract.check_hedged(flat, where=where, exempt=exempt)


def name_problems(names, *, hedge: bool = True) -> list:
    """The rule for the NAMES of tracks, ids, header cells and file stems: neither 'voice' nor 'activity' in them (an estimate of sound does not say that somebody spoke or was active),
    and, for a name that carries a number, the hedge `_est` (it survives the importer: the header cell becomes the label of the track)."""
    problems = []
    for name in names:
        low = name.lower()
        for word in ("voice", "activity"):
            if word in low:
                problems.append(f"{name!r}: the name must not contain {word!r}")
        if hedge and "_est" not in low:
            problems.append(f"{name!r}: the name of a number needs the hedge '_est'")
    return problems


# What the voice modules must not mention: the scene video, the zip reader, a network or a helper program. A MENTION counts, in code, string, docstring or comment.
TEXT_TOKENS = (("session.video", re.compile(r"session\s*\.\s*video", re.I)), ("neon.video", re.compile(r"neon\s*\.\s*video", re.I)), (".mp4", re.compile(r"\.mp4", re.I)),
               ("zipmember", re.compile(r"zipmember", re.I)), ("socket", re.compile(r"(?<![A-Za-z0-9])sockets?(?![A-Za-z0-9])", re.I)),
               ("http.client", re.compile(r"http\s*\.\s*client", re.I)), ("urllib", re.compile(r"urllib", re.I)),
               ("subprocess", re.compile(r"(?<![A-Za-z0-9])subprocess(?![A-Za-z0-9])", re.I)))
FORBIDDEN_IMPORTS = ("socket", "subprocess", "urllib", "zipmember", "http.client", "http")                # `http` alone: only `http.client` is the problem, but nothing here needs http
DYNAMIC_CALLS = ("__import__", "import_module", "exec", "eval", "compile")


def source_problems(source: str, name: str = "module") -> list:
    """What is wrong with the SOURCE of a voice module: every mention of a token of TEXT_TOKENS (found in the raw text, so comments and docstrings count), every import of a forbidden
    module (also `from . import zipmember`, `import socket as s`, `from http import client`), every attribute chain that ends in session.video or neon.video, every import_module / __import__ of a
    forbidden module (a module named in plain text is judged like an import; a name that is computed cannot be judged and is a problem), and every run of code built at run time (exec, eval,
    compile). Returns [] for a clean file."""
    problems, seen = [], set()

    def add(line, what):
        if (line, what) not in seen:
            seen.add((line, what))
            problems.append(f"{name}:{line}: {what}")

    for number, text in enumerate(source.splitlines(), 1):
        for token, rx in TEXT_TOKENS:
            if rx.search(text):
                add(number, f"mentions {token}")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return problems + [f"{name}: cannot be read as Python ({type(e).__name__})"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "http.client" or alias.name.split(".")[0] in FORBIDDEN_IMPORTS:
                    add(node.lineno, f"imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.split(".")[0] in FORBIDDEN_IMPORTS or any(a.name.split(".")[0] in FORBIDDEN_IMPORTS for a in node.names):
                add(node.lineno, f"imports from {'.' * node.level}{module}")
        elif isinstance(node, ast.Attribute):
            chain, cur = [node.attr], node.value
            while isinstance(cur, ast.Attribute):
                chain.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name):
                chain.append(cur.id)
            dotted = ".".join(reversed(chain)).lower()
            if dotted.endswith("session.video") or dotted.endswith("neon.video"):
                add(node.lineno, "reads the scene video")
        elif isinstance(node, ast.Call):
            func = node.func                                              # `re.compile(...)` and `x.eval(...)` are other objects' methods: only the builtins and import_module count
            called = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) and func.attr == "import_module" else "")
            if called in ("__import__", "import_module"):                 # a written-out module name is judged like an import; a computed one cannot be judged
                arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), None)
                if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                    add(node.lineno, f"calls {called} with a name that is computed (it cannot be judged)")
                elif arg.value.split(".")[0] in FORBIDDEN_IMPORTS:
                    add(node.lineno, f"imports {arg.value}")
            elif called in DYNAMIC_CALLS:
                add(node.lineno, f"calls {called} (a piece of code that is built at run time cannot be judged)")
    return problems


def voice_module_files(root) -> list:
    """The files of the add-on below `root` (the repository), as paths with /: every gazewake/voice*.py and gazewake/api_voice*.py. A module added later is found by its name."""
    base = root / "gazewake"
    return sorted(p.relative_to(root).as_posix() for pattern in ("voice*.py", "api_voice*.py") for p in base.glob(pattern))


def tree_problems(root) -> dict:
    """{file: problems} for every voice module below `root` that has a problem."""
    out = {}
    for rel in voice_module_files(root):
        found = source_problems((root / rel).read_text(encoding="utf-8"), rel)
        if found:
            out[rel] = found
    return out


# ---------------------------------------------------------------------------------------------------------------------------------
# PART 3: fakes (tests only)
# ---------------------------------------------------------------------------------------------------------------------------------
CANARY_TEXT = "CANARY-ENGINE-TEXT"                                      # appears in what the failing engines say; it must reach no answer, note, log or file


def _voice(module=None):
    """The module the fakes build their results with: the given one, else gazewake.voice."""
    if module is not None:
        return module
    from gazewake import voice
    return voice


class FakeAudio:
    """Stands for the object that the reader hands to an engine. decode_block() is what 'decodes sound': it counts (`decodes`), calls `hook("decode")` and, when a `permit` is given,
    calls voice.require(permit) first, as a reader that follows the protocol does. `seconds` is its length."""

    def __init__(self, seconds: float = 10.0, *, hook=None, permit=None, module=None):
        self.seconds, self.hook, self.permit, self.decodes, self.module = seconds, hook, permit, 0, module

    def decode_block(self):
        if self.permit is not None:
            _voice(self.module).require(self.permit)
        self.decodes += 1
        if self.hook is not None:
            self.hook("decode")


class FakeEngine:
    """An engine that returns the scripted numbers of scripted_values(n) without looking at any sound, in four steps (each step decodes one block of the audio it was given, if it has
    decode_block, and reports its progress; it stops with Cancelled when progress answers False). `calls` counts how often analyse() was called; `steps_done` the steps that ran."""
    name = "fake"
    label = "Scripted numbers (tests only)"

    def __init__(self, module=None):
        self.calls = 0
        self.steps_done = 0
        self.module = module

    def analyse(self, audio, request, progress):
        voice = _voice(self.module)
        self.calls += 1
        for step in range(1, 5):
            if audio is not None and hasattr(audio, "decode_block"):
                audio.decode_block()
            self.steps_done += 1
            if not progress(step / 4):
                raise voice.Cancelled()
        level, above, pitch = scripted_values(request.n_frames)
        return voice.EngineResult(request.hop_s, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch})


class BlockingEngine:
    """An engine that does not return until the test sets `release` (an Event): `started` is set as soon as analyse() runs. It does not look at progress(). When it is let go it
    returns a valid result, which a job that was cancelled or withdrawn in the meantime must throw away."""
    name = "blocker"
    label = "Blocks until released (tests only)"

    def __init__(self, started, release, module=None):
        self.started, self.release, self.calls, self.module = started, release, 0, module

    def analyse(self, audio, request, progress):
        voice = _voice(self.module)
        self.calls += 1
        self.started.set()
        self.release.wait()
        level, above, pitch = scripted_values(request.n_frames)
        return voice.EngineResult(request.hop_s, {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch})


def _scripted_tracks(n: int) -> dict:
    """The three series of scripted_values(n) as a result's tracks."""
    level, above, pitch = scripted_values(n)
    return {"sound_level_est": level, "sound_above_background_est": above, "pitch_est": pitch}


# kind -> the code that validate_result / run_engine must refuse it with
FAILURE_CODES = {
    "raise": "engine_failed", "raise_path": "engine_failed", "text_container": "text_rejected", "bytes_container": "text_rejected", "text_cells": "text_rejected",
    "bytes_cells": "text_rejected", "numeric_strings": "text_rejected", "bool_cells": "values_not_numbers", "dict_container": "values_not_numbers", "set_container": "values_not_numbers",
    "complex_cells": "values_not_numbers", "array_of_bytes": "values_not_numbers", "short": "length_mismatch", "long": "length_mismatch", "uneven": "length_mismatch",
    "empty": "length_mismatch", "nan": "not_finite", "inf": "not_finite", "neg_inf": "not_finite", "overflow_literal": "not_finite", "huge_int": "out_of_range",
    "level_too_high": "out_of_range", "level_too_low": "out_of_range", "above_negative": "out_of_range", "above_over_one": "out_of_range", "pitch_zero": "out_of_range",
    "pitch_low": "out_of_range", "pitch_high": "out_of_range", "unknown_id": "ids_unknown", "extra_id": "ids_unknown", "number_key": "ids_unknown", "surrogate_key": "ids_unknown",
    "old_names": "ids_unknown", "missing_id": "ids_missing", "tiny_hop": "hop_too_small", "huge_hop": "hop_too_large", "odd_hop": "hop_invalid", "text_hop": "hop_invalid",
    "nan_hop": "hop_invalid", "other_hop": "hop_mismatch", "flood": "too_many_frames", "not_a_result": "result_type", "none_result": "result_type", "tracks_not_a_dict": "result_type",
}


def failing_engine(kind: str, module=None):
    """An engine that does `kind` wrong (see FAILURE_CODES). Every one says CANARY_TEXT somewhere (in its exception, in a text it returns), which must never reach an answer."""
    return _Failing(kind, module)


class _Failing:
    name = "failing"
    label = "Does something wrong (tests only)"

    def __init__(self, kind: str, module=None):
        assert kind in FAILURE_CODES, kind
        self.kind, self.calls, self.module = kind, 0, module

    def analyse(self, audio, request, progress):
        import array
        voice = _voice(self.module)
        self.calls += 1
        k, n, hop = self.kind, request.n_frames, request.hop_s
        if k == "raise":
            raise RuntimeError(CANARY_TEXT)
        if k == "raise_path":
            raise FileNotFoundError(2, CANARY_TEXT, "C:" + "\\" + "Users" + "\\" + "someone" + "\\" + "voice" + "\\" + "walk.wav")          # synthetic-ok
        tracks = _scripted_tracks(n)
        level, above, pitch = tracks["sound_level_est"], tracks["sound_above_background_est"], tracks["pitch_est"]
        if k == "text_container":
            tracks["pitch_est"] = CANARY_TEXT
        elif k == "bytes_container":
            tracks["pitch_est"] = CANARY_TEXT.encode("ascii")
        elif k == "text_cells":
            tracks["pitch_est"] = [CANARY_TEXT] * n
        elif k == "bytes_cells":
            tracks["pitch_est"] = [CANARY_TEXT.encode("ascii")] * n
        elif k == "numeric_strings":
            tracks["sound_level_est"] = ["-60.0"] * n
        elif k == "bool_cells":
            tracks["sound_above_background_est"] = [True] * n
        elif k == "dict_container":
            tracks["pitch_est"] = {i: 100.0 for i in range(n)}
        elif k == "set_container":
            tracks["pitch_est"] = set(range(100, 100 + n))
        elif k == "complex_cells":
            tracks["pitch_est"] = [100 + 0j] * n
        elif k == "array_of_bytes":
            tracks["pitch_est"] = array.array("B", [100] * n)
        elif k == "short":
            tracks["sound_level_est"] = level[:-1]
            tracks["sound_above_background_est"] = above[:-1]
            tracks["pitch_est"] = pitch[:-1]
        elif k == "long":
            tracks["sound_level_est"] = level + [-60.0]
            tracks["sound_above_background_est"] = above + [0.5]
            tracks["pitch_est"] = pitch + [150.0]
        elif k == "uneven":
            tracks["pitch_est"] = pitch[:-1]
        elif k == "empty":
            tracks = {i: [] for i in voice.TRACK_IDS}
        elif k == "nan":
            level[3] = float("nan")
        elif k == "inf":
            above[0] = float("inf")
        elif k == "neg_inf":
            level[0] = float("-inf")
        elif k == "overflow_literal":
            pitch[1] = 1e400                                              # a float literal that is too big is infinity
        elif k == "huge_int":
            pitch[1] = 10 ** 400                                          # math.isfinite() of this raises OverflowError; the validator must not
        elif k == "level_too_high":
            level[2] = 0.001
        elif k == "level_too_low":
            level[2] = -120.001
        elif k == "above_negative":
            above[2] = -0.001
        elif k == "above_over_one":
            above[2] = 1.001
        elif k == "pitch_zero":
            pitch[1] = 0.0
        elif k == "pitch_low":
            pitch[1] = 49.99
        elif k == "pitch_high":
            pitch[1] = 1000.01
        elif k == "unknown_id":
            tracks["transcript"] = tracks.pop("pitch_est")
        elif k == "extra_id":
            tracks["words"] = [0.0] * n
        elif k == "number_key":
            tracks[5] = tracks.pop("pitch_est")
        elif k == "surrogate_key":
            tracks["\ud800"] = tracks.pop("pitch_est")
        elif k == "old_names":
            tracks = {"voice_level_db": level, "voice_activity": above, "voice_pitch_hz": pitch}
        elif k == "missing_id":
            del tracks["pitch_est"]
        elif k == "tiny_hop":
            hop = 0.01
        elif k == "huge_hop":
            hop = 5.0
        elif k == "odd_hop":
            hop = 0.1234
        elif k == "text_hop":
            hop = "0.2"
        elif k == "nan_hop":
            hop = float("nan")
        elif k == "other_hop":
            hop = 0.3
        elif k == "flood":
            m = voice.MAX_FRAMES + 1
            tracks = {"sound_level_est": [-60.0] * m, "sound_above_background_est": [0.5] * m, "pitch_est": [150.0] * m}
        elif k == "not_a_result":
            return {"hop_s": hop, "tracks": tracks}
        elif k == "none_result":
            return None
        elif k == "tracks_not_a_dict":
            return voice.EngineResult(hop, list(tracks.items()))
        return voice.EngineResult(hop, tracks)
