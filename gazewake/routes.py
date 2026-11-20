"""Extra routes: a feature module registers its API routes here instead of editing server.py (docs/FEATURES_SPEC.md, section 0).

    from gazewake.routes import route, Request, Response, HttpError

    @route("GET", r"api/rec/(?P<rid>[0-9a-f]{16})/metrics")
    def metrics(req: Request) -> Response:
        session = req.session()                          # the opened Session (404 for an unknown id, a plain 500 sentence if it cannot be opened)
        t0 = req.num("t0", default=0.0, lo=-1e12, hi=1e12)
        return Response.json({...})

The pattern is matched against the part of the path after the secret token (`api/...`), as a whole (re.fullmatch); named groups become `req.params`.
Extra routes get exactly the checks of the built-in ones (loopback only, Host, secret token, Origin for writes, JSON-only bodies of at most 1 MB, plain
`{"error": "..."}` answers, security headers). They never see a file path, and they must not write into the data folders.
Built-in routes win: a pattern that matches a built-in route is never reached.
"""
from __future__ import annotations

import json
import math
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Callable

MAX_QUERY_CHARS = 2000
MAX_QUERY_KEYS = 20

MESSAGES = {400: "GazeWake could not understand this request.", 403: "This request is not allowed.", 404: "Not found.",
            405: "This kind of request is not allowed here.", 409: "The annotations were changed somewhere else.",
            411: "The request must say how long it is.", 412: "A condition for this request is not met yet.", 413: "The data sent is too large.",
            414: "The address is too long.",
            415: "Only JSON data is accepted here.", 416: "That part of the video does not exist.", 431: "The request headers are too large.",
            500: "GazeWake could not do this.", 501: "GazeWake does not support this kind of request.", 503: "This function is switched off at the moment.",
            505: "This HTTP version is not supported."}


class HttpError(Exception):
    """Raise from a handler to answer with a plain sentence. `message` is shown to the user: no paths, no ids."""

    def __init__(self, status: int, message: str | None = None, headers: dict | None = None, fields: dict | None = None):
        super().__init__(message or MESSAGES.get(status, ""))
        self.status, self.message, self.headers, self.fields = status, message, headers or {}, fields or {}


@dataclass
class Response:
    status: int = 200
    body: bytes = b""
    ctype: str = "application/json"
    headers: dict = field(default_factory=dict)

    @staticmethod
    def json(obj, status: int = 200) -> "Response":
        try:
            body = json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except ValueError:                                           # a NaN or infinity in the data: say so plainly instead of sending invalid JSON
            raise HttpError(500, "GazeWake produced a value that cannot be shown for this recording.") from None
        return Response(status, body, "application/json")

    @staticmethod
    def csv(data: str | bytes, filename: str) -> "Response":
        body = data.encode("utf-8") if isinstance(data, str) else data
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", filename)[:80] or "gazewake.csv"
        return Response(200, body, "text/csv; charset=utf-8", {"Content-Disposition": f'attachment; filename="{safe}"'})

    @staticmethod
    def bytes(data: bytes, ctype: str = "application/octet-stream") -> "Response":
        return Response(200, data, ctype)


class Request:
    """What a handler gets. Built by the server for one request; the helpers raise HttpError with plain sentences."""

    def __init__(self, handler, method: str, rest: str, params: dict[str, str], query: dict[str, str]):
        self._h = handler
        self.method, self.rest, self.params, self.query = method, rest, params, query

    @property
    def registry(self):
        return self._h.server.registry

    @property
    def entries(self) -> list:
        """The library entries (rid, label, zip_path, db_path). A handler must not show paths to the browser."""
        return list(self.registry.entries.values())

    def session(self, rid: str | None = None):
        """The opened Session of `rid` (default: the route's `rid` group)."""
        rid = rid or self.params.get("rid")
        if not rid:
            raise HttpError(400)
        return self._h._session(rid)

    def store(self, rid: str | None = None):
        rid = rid or self.params.get("rid")
        if not rid:
            raise HttpError(400)
        return self._h._store(rid)[1]

    def json(self):
        """The JSON body of a PUT/POST (Content-Type, Origin and the 1 MB limit are checked)."""
        self._h._check_json_request()
        return self._h._read_json_body()

    def num(self, key: str, default: float | None = None, lo: float = -math.inf, hi: float = math.inf) -> float | None:
        """A finite number from the query string, within [lo, hi]; `default` when the key is absent."""
        raw = self.query.get(key)
        if raw is None or raw == "":
            return default
        try:
            x = float(raw)
        except ValueError:
            x = math.nan
        if not math.isfinite(x) or x < lo or x > hi:
            raise HttpError(400, f"The value '{key}' must be a number" + (f" between {lo:g} and {hi:g}." if math.isfinite(lo) and math.isfinite(hi) else "."))
        return x

    def integer(self, key: str, default: int | None = None, lo: int = -(2 ** 31), hi: int = 2 ** 31) -> int | None:
        x = self.num(key, None if default is None else float(default), float(lo), float(hi))
        return None if x is None else int(x)


@dataclass(frozen=True)
class Route:
    methods: tuple[str, ...]
    regex: re.Pattern
    handler: Callable[[Request], Response]


_ROUTES: list[Route] = []
FEATURES: set[str] = set()                                           # names of the features that loaded; the session JSON lists them ("features")


def feature(name: str) -> None:
    """A feature module calls this once on import so that the page knows the feature exists (for example a link to the comparison page)."""
    FEATURES.add(name)


def checkpoint() -> Callable[[], None]:
    """Remember the route table and the feature names as they are now; the function returned puts both back. features.load() uses it to undo what a module
    registered before it failed half-way through its import (so a module that broke has neither its routes nor its name in the session's list of features)."""
    routes, names = list(_ROUTES), set(FEATURES)

    def restore() -> None:
        _ROUTES[:] = routes
        FEATURES.clear()
        FEATURES.update(names)
    return restore


def route(methods: str | tuple[str, ...], pattern: str):
    """Decorator: register `handler(req) -> Response` for the given method(s) and path pattern."""
    ms = (methods,) if isinstance(methods, str) else tuple(methods)
    if not ms or any(m not in ("GET", "PUT", "POST") for m in ms):
        raise ValueError("a route can answer GET, PUT or POST")
    rx = re.compile(pattern)

    def decorate(fn):
        _ROUTES.append(Route(ms, rx, fn))
        return fn
    return decorate


def methods_for(rest: str) -> tuple[str, ...]:
    """The methods some extra route answers for this path (HEAD wherever GET is)."""
    out: set[str] = set()
    for r in _ROUTES:
        if r.regex.fullmatch(rest):
            out.update(r.methods)
    if "GET" in out:
        out.add("HEAD")
    return tuple(sorted(out))


def parse_query(raw_path: str) -> dict[str, str]:
    """The first value of every key of the query string; refuses an unreasonably long or complicated one."""
    q = urllib.parse.urlsplit(raw_path).query
    if len(q) > MAX_QUERY_CHARS:
        raise HttpError(400, "The address is too long.")
    try:
        pairs = urllib.parse.parse_qsl(q, keep_blank_values=True, max_num_fields=MAX_QUERY_KEYS) if q else []
    except ValueError:                                               # more than MAX_QUERY_KEYS fields
        raise HttpError(400, "The address has too many parts.") from None
    out: dict[str, str] = {}
    for k, v in pairs:
        out.setdefault(k, v)
    return out


def dispatch(handler, method: str, rest: str) -> Response | None:
    """Run the extra route that matches, or return None if none does."""
    for r in _ROUTES:
        m = r.regex.fullmatch(rest)
        if not m:
            continue
        if method in r.methods or (method == "HEAD" and "GET" in r.methods):
            req = Request(handler, method, rest, m.groupdict(), parse_query(handler.path))
            out = r.handler(req)
            if not isinstance(out, Response):
                raise HttpError(500)
            return out
    return None


class Snapshot:
    """For tests: `with routes.Snapshot(): ...` restores the route table afterwards."""

    def __enter__(self):
        self._saved = list(_ROUTES)
        return self

    def __exit__(self, *exc):
        _ROUTES[:] = self._saved
        return False
