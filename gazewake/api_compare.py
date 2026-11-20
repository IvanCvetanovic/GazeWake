"""The routes of the comparison page (docs/FEATURES_SPEC.md section 2). Importing this module registers them (gazewake/features.py lists it).

    GET api/rec/<rid>/compare    the numbers, route and per-minute signals of ONE recording (gazewake.compare.summarise)
    GET api/compare.csv          one row per recording (at most 40), built by opening the recordings one after the other

The page `compare.html` itself is served by the server at `compare`.
"""
from __future__ import annotations

import os
import sys
import traceback

from . import compare, routes
from .routes import HttpError, Request, Response, route

CSV_NAME = "gazewake_comparison.csv"
FAILED = "GazeWake could not work out this walk for the comparison. The other walks are not affected."
NOT_OPENED = "GazeWake could not open this recording."


def _report(what: str, e: Exception) -> None:
    """One line on the console with the KIND of the problem only (its text could hold a path); the whole story with GAZEWAKE_DEBUG=1."""
    print(f"GazeWake: {what} ({type(e).__name__}). Set GAZEWAKE_DEBUG=1 and try again to see the details.", file=sys.stderr, flush=True)
    if os.environ.get("GAZEWAKE_DEBUG"):
        traceback.print_exception(e)


@route("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/compare")
def recording_summary(req: Request) -> Response:
    session = req.session()                                  # a recording that cannot be opened answers with its plain sentence (404 / 500)
    try:
        summary = compare.summarise(session)
    except Exception as e:                                   # noqa: BLE001 - say it plainly instead of a bare 500
        _report("a recording could not be prepared for the comparison", e)
        raise HttpError(500, FAILED) from None
    return Response.json(summary)


def _open_one(req: Request, entry):
    """(session, "") or (None, plain reason). Never raises: one recording that will not open must not stop the file."""
    from .server import RecordingUnavailable                 # imported late: server.py imports the feature modules while it loads
    try:
        return req.registry.session(entry.rid), ""
    except RecordingUnavailable as e:
        return None, str(e) or NOT_OPENED
    except Exception as e:                                   # noqa: BLE001
        _report("a recording could not be opened for the comparison file", e)
        return None, NOT_OPENED


@route("GET", r"api/compare\.csv")
def comparison_file(req: Request) -> Response:
    entries = req.entries
    items = []
    for entry in entries[:compare.MAX_RECORDINGS]:
        session, reason = _open_one(req, entry)
        if session is None:
            items.append((entry.label, None, reason))
            continue
        try:
            items.append((entry.label, compare.summarise(session), ""))
        except Exception as e:                               # noqa: BLE001
            _report("a recording could not be prepared for the comparison file", e)
            items.append((entry.label, None, FAILED))
    return Response.csv(compare.comparison_csv(items, left_out=max(0, len(entries) - compare.MAX_RECORDINGS)), CSV_NAME)


routes.feature("compare")
