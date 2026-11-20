"""Imports every feature module so that each registers its routes (see routes.py). One line per feature; a module that fails to import must
never stop the program, so each import is guarded and the failure is reported once on the console in plain words.

Two kinds of feature:
  * FEATURE_MODULES: the built-in analysis features (Metrics, Compare, Alignment; later also Areas, Statistics, Clap and Survey). They are always on.
  * OPTIONAL_FEATURE_MODULES: the features that are off until someone switches them on: "stimulus", "live", "face" and "voice". ONE switch serves
    them all, and it is read in one place, enabled(). A name is on if it is listed in
      - the environment variable GAZEWAKE_FEATURES, or
      - the text file features.txt in GazeWake's own folder (%LOCALAPPDATA%\\GazeWake, or %GAZEWAKE_HOME%; see annotations.home_folder()).
    The names are separated by commas, semicolons, spaces, tabs or line breaks, in any upper or lower case; everything from a # to the end of a line is a comment. A name
    in either place switches the feature on. The file may be UTF-8 (with or without the BOM Notepad adds) or UTF-16. A file saved as ANSI (the old Windows
    code page) with an accented letter anywhere in it, even in a comment, is not valid UTF-8: it cannot be read and means "off". GazeWake itself never creates or
    changes features.txt: only the owner does. The switch is read once, when the program starts (to change it, close GazeWake and start it again).
    When a feature is off, its module is not even imported: no routes, no tab, no console line, no file or folder created. enabled() never raises: a
    missing LOCALAPPDATA, a folder on a network, an unreadable, oversized or oddly encoded file simply means "off".
"""
from __future__ import annotations

import importlib
import os
import re
import sys

from . import routes

FEATURE_MODULES: tuple[str, ...] = (
    "gazewake.api_metrics",
    "gazewake.api_compare",
    "gazewake.api_alignment",
    "gazewake.api_aoi",
    "gazewake.api_clap_sync",
    "gazewake.api_motion_match",
    "gazewake.api_stats",
    "gazewake.api_physio",
    "gazewake.api_survey",
)

OPTIONAL_FEATURES: tuple[str, ...] = ("stimulus", "live", "face", "voice")           # the only names the switch knows; built-in features are not behind it
# feature name -> the module (or a tuple of modules) that registers its routes. A key must be one of OPTIONAL_FEATURES; a feature that has no entry yet has nothing to load (Phase 6 added "stimulus").
OPTIONAL_FEATURE_MODULES: dict[str, str | tuple[str, ...]] = {"stimulus": "gazewake.api_stimulus", "live": "gazewake.api_live", "face": "gazewake.api_face", "voice": "gazewake.api_voice"}
# feature name -> the files of the front end that belong to it (paths below gazewake/web, in lower case; a name that ends in / is a whole folder). While the feature is not on, the
# static route answers 404 for them, as it does for a route that does not exist: no page, no script and no style sheet of a feature that is switched off.
OPTIONAL_FEATURE_STATIC: dict[str, tuple[str, ...]] = {"live": ("js/live.js", "css/live.css"), "voice": ("js/voice.js", "css/voice.css"), "face": ("js/face.js", "css/face.css"),
                                                         "stimulus": ("stimulus/", "js/stimulus.js", "css/stimulus.css", "css/stimulus_present.css")}

SWITCH_ENV = "GAZEWAKE_FEATURES"
SWITCH_FILE = "features.txt"
MAX_SWITCH_BYTES = 8192                                                               # a real features.txt has a few words; a bigger file is not one

_switch_cache: frozenset[str] | None = None                                          # filled by the first enabled(); tests reset it


def _decode(data: bytes) -> str:
    """The text of a features.txt: UTF-8 (BOM or not) or UTF-16 (with a BOM, or recognisably without). Raises ValueError for anything else."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):                                  # Notepad's "Unicode" and PowerShell 5's > write this; the codec drops the BOM
        return data.decode("utf-16")
    if b"\x00" in data:                                                              # UTF-16 without a BOM: plain letters have a zero byte beside each letter
        if len(data) % 2 == 0 and data[1::2].count(0) * 2 > len(data) // 2:
            return data.decode("utf-16-le")
        if len(data) % 2 == 0 and data[0::2].count(0) * 2 > len(data) // 2:
            return data.decode("utf-16-be")
        raise ValueError("not a text file")
    return data.decode("utf-8")


def parse_switch(text: str) -> frozenset[str]:
    """The optional feature names listed in `text` (a features.txt or the environment variable): lower case, comments and unknown words ignored."""
    names = set()
    for line in text.replace("\ufeff", "").splitlines():
        for word in re.split(r"[\s,;]+", line.split("#", 1)[0]):
            word = word.lower()
            if word in OPTIONAL_FEATURES:
                names.add(word)
    return frozenset(names)


def _file_text() -> str:
    """The text of features.txt in GazeWake's own folder; '' when there is none or it cannot be read. Opens the file for reading only."""
    from . import annotations, localpath                                          # imported here: a failure of the import means "off" as well
    path = annotations.home_folder() / SWITCH_FILE                                 # raises StoreError for a missing LOCALAPPDATA or a network folder
    localpath.require_local(path, "The switch file")                              # a features.txt that is a link to a network folder is not opened either
    with open(path, "rb") as f:
        data = f.read(MAX_SWITCH_BYTES + 1)
    return "" if len(data) > MAX_SWITCH_BYTES else _decode(data)


def _read_switch() -> frozenset[str]:
    """The names switched on by the environment variable and by features.txt. Never raises, writes nothing, prints nothing."""
    names: frozenset[str] = frozenset()
    try:
        names |= parse_switch(os.environ.get(SWITCH_ENV) or "")
    except Exception:                                                              # noqa: BLE001 - an odd value means off
        pass
    try:
        names |= parse_switch(_file_text())
    except Exception:                                                              # noqa: BLE001 - a missing, unreadable or odd file means off
        pass
    return names


def enabled(name) -> bool:
    """True if the optional feature `name` ("stimulus", "live", "face" or "voice") is switched on. Read once per run (a restart is needed to change it).
    Any other name is False, also a built-in feature: those are not behind this switch. Never raises."""
    global _switch_cache
    try:
        if _switch_cache is None:
            _switch_cache = _read_switch()
        return str(name).strip().lower() in _switch_cache
    except Exception:                                                              # noqa: BLE001
        return False


def static_off(rel_path, on) -> bool:
    """True when `rel_path` (a path below gazewake/web, in any letter case, written with / or with a backslash) is a file of an optional feature that is not in `on` (the names of the features that are on:
    routes.FEATURES). Pure: it reads nothing. The server asks it for the name in the address and again for the file it really found (NTFS ignores letter case)."""
    low = str(rel_path).replace("\\", "/").lstrip("/").lower()
    for feature, names in OPTIONAL_FEATURE_STATIC.items():
        if feature in on:
            continue
        if any(low == n or (n.endswith("/") and low.startswith(n)) for n in names):
            return True
    return False


def _optional_modules_on() -> list[str]:
    """The modules of the optional features that are switched on. With an empty OPTIONAL_FEATURE_MODULES the switch is not even read."""
    out: list[str] = []
    for feature, modules in OPTIONAL_FEATURE_MODULES.items():
        if enabled(feature):
            out.extend((modules,) if isinstance(modules, str) else modules)
    return out


def load() -> list[str]:
    """Import the feature modules (the built-in ones, then those optional ones that are switched on); returns the names that could not be imported.
    A module that fails part-way through its import is undone: what it registered before it broke (routes, its name in routes.FEATURES) is taken out
    again, so the page does not show a tab for a feature that is only half there. Known limits: the undo is per module (a feature with several modules keeps what
    its earlier modules registered), and a feature module that the failing one had imported successfully stays imported but loses its registrations."""
    failed = []
    for name in (*FEATURE_MODULES, *_optional_modules_on()):
        undo = routes.checkpoint()
        try:
            importlib.import_module(name)
        except Exception as e:                                      # noqa: BLE001 - a broken feature must not stop the viewer
            undo()
            failed.append(name)
            print(f"GazeWake: the feature '{name.rsplit('.', 1)[-1]}' could not be loaded ({type(e).__name__}); the rest works.", file=sys.stderr, flush=True)
    return failed
